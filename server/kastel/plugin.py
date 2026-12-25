"""Plugin du vSphere Client (remote plugin, SDK vSphere Client 8.0) servi par l'appliance kastel.

- /plugin/plugin.json : manifeste (vues « kastel » des VM, dossiers, clusters et centres de données, carte de
  résumé de la VM, actions de menu, vue globale) ;
- /plugin/ui/… : interface Angular / Clarity (construite depuis plugin/ vers static/plugin/) ;
- /plugin/api/… : API du plugin. Chaque appel porte la session de l'utilisateur du vSphere Client (en-têtes
  X-Kastel-Session et X-Kastel-Vc) ; le serveur demande un ticket de clonage à vCenter
  (POST /api/ui/vcenter/session/clone-ticket) puis ouvre une session SOAP à son nom (SessionManager.CloneSession).
  Le vCenter n'est joint que s'il est enregistré dans kastel (GUID connu, empreinte TLS épinglée) ;
- /api/v1/plugin : état, enregistrement et retrait de l'extension dans vCenter (ExtensionManager), réservés aux
  administrateurs de kastel, audités.

Droits : l'extension déclare trois privilèges vCenter (groupe « Kastel »). Le rôle kastel de l'utilisateur est le
plus haut privilège qu'il détient sur la racine de l'inventaire :
  Kastel.Admin → admin, Kastel.Operate → operator, Kastel.View → reader ; aucun → accès refusé.
Chaque action vérifie en plus les privilèges de l'utilisateur sur l'objet visé (Kastel.Operate sur la VM, le
dossier ou le cluster ; pour une restauration de VM, VirtualMachine.Inventory.Create sur le dossier de VM du centre
de données cible, Resource.AssignVMToPool sur le pool de ressources de l'hôte cible et Datastore.AllocateSpace sur
le datastore cible ; pour une restauration de fichiers vers une VM, VirtualMachine.GuestOperations.Modify et
.Execute sur la VM cible). Les opérations sont ensuite exécutées par le compte de service de kastel."""
from __future__ import annotations

import datetime
import hashlib
import http.client
import json
import os
import re
import socket
import threading
import time

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field
from pyVmomi import SoapStubAdapter, vim, vmodl

from . import (__version__, auth, backup, config, db, fileindex, filerestore, mounts, restore, scheduler, sla,
               verify, vsphere)

BASE = '/plugin'
UI = os.path.join(os.path.dirname(__file__), 'static', 'plugin')
EXTENSION_KEY = 'io.github.gregoryrochevirt.kastel'
COMPANY = 'kastel'

PRIV_VIEW = 'Kastel.View'
PRIV_OPERATE = 'Kastel.Operate'
PRIV_ADMIN = 'Kastel.Admin'
PRIVILEGES = {  # id → (libellé en, résumé en, libellé fr, résumé fr)
    PRIV_VIEW: ('View kastel protection', 'View SLAs, restore points, sessions and alerts in the kastel plug-in',
                'Consulter la protection kastel',
                'Voir les SLA, points de restauration, sessions et alertes dans le plugin kastel'),
    PRIV_OPERATE: ('Operate kastel', 'Assign SLAs, back up, restore VMs and files, run restore tests',
                   'Exploiter kastel',
                   'Affecter des SLA, sauvegarder, restaurer des VM et des fichiers, tester la restauration'),
    PRIV_ADMIN: ('Administer kastel', 'All kastel operations from the vSphere Client',
                 'Administrer kastel', 'Toutes les opérations kastel depuis le vSphere Client'),
}
URN = re.compile(r'^urn:vmomi:(VirtualMachine|Folder|ClusterComputeResource|Datacenter|HostSystem):'
                 r'([A-Za-z0-9_-]{1,64}):([0-9A-Fa-f-]{36})$')
GUID = re.compile(r'^[0-9A-Fa-f-]{36}$')


class PluginError(HTTPException):
    """Refus ou erreur du plugin : réponse JSON {detail} avec le statut HTTP."""

    def __init__(self, status: int, detail: str):
        super().__init__(status, detail)
        self.status = status


class _Route(APIRoute):
    """Fautes vCenter (session clonée de l'utilisateur) rendues en JSON : NoPermission → 403, autres → 400."""

    def get_route_handler(self):
        h = super().get_route_handler()

        async def handler(request: Request):
            try:
                return await h(request)
            except vim.fault.NoPermission as e:
                return JSONResponse({'detail': f'vCenter : privilège manquant ({e.privilegeId})'}, 403)
            except vmodl.MethodFault as e:
                return JSONResponse({'detail': f'vCenter : {e.msg or type(e).__name__}'}, 400)
        return handler


router = APIRouter(route_class=_Route)


def role_from_privileges(privs: dict[str, bool]) -> str | None:
    """Rôle kastel d'après les privilèges de l'extension détenus sur la racine de l'inventaire."""
    if privs.get(PRIV_ADMIN):
        return 'admin'
    if privs.get(PRIV_OPERATE):
        return 'operator'
    if privs.get(PRIV_VIEW):
        return 'reader'
    return None


def parse_urn(urn: str) -> tuple[str, str, str]:
    m = URN.fullmatch(urn or '')
    if not m:
        raise PluginError(400, 'identifiant d\'objet vSphere invalide')
    return m.group(1), m.group(2), m.group(3).lower()


# ============================================================================================== manifeste
UI_URI = 'ui/index.html#/'
T = {  # clé → (en-US, fr-FR)
    'plugin.name': ('kastel', 'kastel'),
    'global.label': ('kastel', 'kastel'),
    'card.title': ('kastel', 'kastel'),
    'view.kastel': ('kastel', 'kastel'),
    'action.sla': ('Assign kastel SLA…', 'Affecter un SLA kastel…'),
    'action.sla.title': ('Assign kastel SLA', 'Affecter un SLA kastel'),
    'action.backup': ('Back Up Now (kastel)', 'Sauvegarder maintenant (kastel)'),
    'action.backup.title': ('Back Up Now', 'Sauvegarder maintenant'),
    'action.restore': ('Restore VM (kastel)…', 'Restaurer la VM (kastel)…'),
    'action.restore.title': ('Restore VM', 'Restaurer la VM'),
    'action.files': ('Restore Files (kastel)…', 'Restaurer des fichiers (kastel)…'),
    'action.files.title': ('Restore Files', 'Restaurer des fichiers'),
    'action.test': ('Test Restore (kastel)', 'Tester la restauration (kastel)'),
    'action.test.title': ('Test Restore', 'Tester la restauration'),
}
LOCALES = ['en-US', 'fr-FR']


def _i18n() -> dict:
    return {'locales': LOCALES, 'definitions': {k: {'en-US': v[0], 'fr-FR': v[1]} for k, v in T.items()}}


def _modal(id_: str, key: str, view: str, w: int, h: int) -> dict:
    return {'id': id_, 'labelKey': f'action.{key}', 'icon': {'name': 'main'},
            'trigger': {'type': 'modal', 'uri': UI_URI + view, 'titleKey': f'action.{key}.title',
                        'accessibilityTitleKey': f'action.{key}.title', 'size': {'width': w, 'height': h}}}


def _monitor(pfx: str) -> dict:
    return {'views': [{'navigationId': f'kastel.{pfx}.monitor', 'labelKey': 'view.kastel',
                       'uri': UI_URI + 'objet'}]}


def manifest() -> dict:
    """Manifeste 1.2.0 (valeur acceptée par la validation du vSphere Client 8.0.3).

    Le type d'objet « Folder » n'est pas accepté par le vSphere Client 8.0.3 dans un manifeste de remote plugin
    (déploiement du plugin en échec, essai du 2026-12-25) : les dossiers de VM sont traités dans la vue globale
    (onglet SLA, « SLA par dossier ») et dans la vue du centre de données."""
    vm_actions = [_modal('kastel.vm.sla', 'sla', 'action/sla', 640, 460),
                  _modal('kastel.vm.backup', 'backup', 'action/backup', 560, 340),
                  {'type': 'separator'},
                  _modal('kastel.vm.restore', 'restore', 'action/restore', 900, 640),
                  _modal('kastel.vm.files', 'files', 'action/files', 1000, 680),
                  _modal('kastel.vm.test', 'test', 'action/test', 640, 420)]

    def container(pfx: str, with_sla: bool) -> dict:
        actions = ([_modal(f'kastel.{pfx}.sla', 'sla', 'action/sla', 640, 460)] if with_sla else []) + \
            [_modal(f'kastel.{pfx}.backup', 'backup', 'action/backup', 560, 340)]
        return {'monitor': _monitor(pfx), 'menu': {'actions': actions}}

    return {
        'manifestVersion': '1.2.0',
        'requirements': {'plugin.api.version': '1.2.0'},
        'configuration': {'nameKey': 'plugin.name', 'icon': {'name': 'main'}},
        'global': {'view': {'navigationId': 'kastel.global', 'uri': UI_URI + 'global', 'navigationVisible': True}},
        'objects': {
            'VirtualMachine': {
                'summary': {'views': [{'id': 'kastel.vm.card', 'titleKey': 'card.title', 'icon': {'name': 'main'},
                                       'size': {'width': 'medium'}, 'uri': UI_URI + 'carte'}]},
                'monitor': _monitor('vm'), 'menu': {'actions': vm_actions}},
            'Datacenter': container('dc', True),
            'ClusterComputeResource': container('cluster', False),
        },
        'definitions': {'iconSpriteSheet': {'uri': 'assets/sprite.png', 'definitions': {'main': {'x': 0, 'y': 0}}},
                        'i18n': _i18n()},
    }


# ============================================================================================== session clonée
SESSION_TTL = 600
_cache: dict[str, tuple[float, object, str]] = {}
_lock = threading.Lock()


def _vcenter(guid: str) -> dict:
    vc = db.one('SELECT * FROM vcenter WHERE lower(instance_uuid)=lower(?)', (guid,))
    if not vc:
        raise PluginError(403, f'vCenter {guid} non enregistré dans kastel')
    return vc


def _pinned_https(host: str, thumbprint: str, timeout: int = 20) -> http.client.HTTPSConnection:
    """Connexion HTTPS dont le certificat présenté est comparé à l'empreinte SHA-256 épinglée AVANT tout envoi."""
    c = http.client.HTTPSConnection(host, 443, context=vsphere._ctx(), timeout=timeout)
    c.connect()
    der = c.sock.getpeercert(binary_form=True)
    if vsphere.fmt_fp(hashlib.sha256(der).hexdigest()) != thumbprint.upper():
        c.close()
        raise PluginError(502, f'certificat de {host} différent de l\'empreinte épinglée : connexion refusée')
    return c


def _clone_ticket(vc: dict, token: str) -> str:
    c = _pinned_https(vc['host'], vc['thumbprint'])
    try:
        c.request('POST', '/api/ui/vcenter/session/clone-ticket', body=json.dumps({'vc_guid': vc['instance_uuid']}),
                  headers={'Content-Type': 'application/json', 'Accept': 'application/json',
                           'vmware-api-session-id': token})
        r = c.getresponse()
        raw = r.read()
    finally:
        c.close()
    if r.status not in (200, 201):
        raise PluginError(401 if r.status == 401 else 403,
                          f'clone-ticket refusé par vCenter ({r.status}) : {raw[:200].decode(errors="replace")}')
    return json.loads(raw)['session_clone_ticket']


def _open_clone(vc: dict, ticket: str):
    stub = SoapStubAdapter(host=vc['host'], port=443, version='vim.version.v8_0_3_0', sslContext=vsphere._ctx(),
                           thumbprint=vc['thumbprint'].replace(':', '').lower())
    si = vim.ServiceInstance('ServiceInstance', stub)
    si.content.sessionManager.CloneSession(ticket)
    return si


def user_session(token: str, guid: str):
    """(ServiceInstance au nom de l'utilisateur, nom d'utilisateur, vCenter de kastel)."""
    if not token:
        raise PluginError(401, 'session vSphere Client absente')
    vc = _vcenter(guid)
    key = hashlib.sha256(f'{guid.lower()}|{token}'.encode()).hexdigest()
    with _lock:
        e = _cache.get(key)
        if e and e[0] > time.time():
            try:
                if e[1].content.sessionManager.currentSession:
                    return e[1], e[2], vc
            except Exception:  # noqa: BLE001 - session clonée expirée : un nouveau ticket est demandé
                pass
            _cache.pop(key, None)
    si = _open_clone(vc, _clone_ticket(vc, token))
    name = si.content.sessionManager.currentSession.userName
    with _lock:
        for k in [k for k, v in _cache.items() if v[0] < time.time()]:
            _cache.pop(k, None)
        _cache[key] = (time.time() + SESSION_TTL, si, name)
    return si, name, vc


def privileges(si, entity, privs: list[str]) -> dict[str, bool]:
    am = si.content.authorizationManager
    sk = si.content.sessionManager.currentSession.key
    return dict(zip(privs, am.HasPrivilegeOnEntity(entity, sk, privs)))


class Ctx:
    def __init__(self, si, username: str, vc: dict, role: str, ip: str):
        self.si, self.username, self.vc, self.role, self.ip = si, username, vc, role, ip

    @property
    def actor(self) -> str:
        return f'vsphere:{self.username}'

    def entity(self, urn: str):
        typ, moid, guid = parse_urn(urn)
        if guid != (self.vc['instance_uuid'] or '').lower():
            raise PluginError(400, 'objet d\'un autre vCenter que celui de la session')
        o = getattr(vim, typ)(moid, self.si._stub)
        try:
            o.name  # noqa: B018 - lève ManagedObjectNotFound (ou NoPermission) si l'objet n'est pas visible
        except vmodl.fault.ManagedObjectNotFound:
            raise PluginError(404, f'objet {moid} introuvable dans vCenter') from None
        return typ, moid, o

    def require(self, entity, privs: list[str]):
        missing = [p for p, ok in privileges(self.si, entity, privs).items() if not ok]
        if missing:
            raise PluginError(403, f'privilèges vCenter manquants sur {entity.name} : {", ".join(missing)}')

    def need_role(self, role: str):
        if auth.ROLES[self.role] < auth.ROLES[role]:
            raise PluginError(403, f'droit kastel insuffisant (requis : {auth.LIBELLES[role]})')


def ctx(request: Request, x_kastel_session: str = Header(default=''), x_kastel_vc: str = Header(default='')) -> Ctx:
    if not GUID.fullmatch(x_kastel_vc or ''):
        raise PluginError(400, 'GUID du vCenter absent')
    si, name, vc = user_session(x_kastel_session, x_kastel_vc)
    role = role_from_privileges(privileges(si, si.content.rootFolder, [PRIV_VIEW, PRIV_OPERATE, PRIV_ADMIN]))
    if not role:
        raise PluginError(403, f'{name} n\'a aucun privilège kastel (Kastel.View, Kastel.Operate ou Kastel.Admin)')
    return Ctx(si, name, vc, role, request.client.host if request.client else '?')


# ============================================================================================== manifeste et UI
def _frame_headers() -> dict:
    """Le vSphere Client affiche le plugin dans des iframes servies par son proxy (même origine que le client) :
    les cadres ne sont autorisés que depuis cette origine et depuis les vCenter enregistrés dans kastel."""
    hosts = ' '.join(f'https://{v["host"]}' for v in db.q('SELECT host FROM vcenter'))
    return {'Content-Security-Policy': f"frame-ancestors 'self' {hosts}".strip()}


@router.get(BASE + '/plugin.json', include_in_schema=False)
def plugin_json():
    return JSONResponse(manifest(), headers={'Cache-Control': 'no-cache'})


@router.get(BASE + '/ui/{path:path}', include_in_schema=False)
def ui(path: str):
    root = os.path.realpath(UI)
    p = os.path.realpath(os.path.join(UI, path or 'index.html'))
    if not p.startswith(root + os.sep) or not os.path.isfile(p):
        p = os.path.join(UI, 'index.html')
    if not os.path.isfile(p):
        raise HTTPException(404, 'interface du plugin non construite')
    h = {'Cache-Control': 'no-cache'} if p.endswith('.html') else {'Cache-Control': 'public, max-age=3600'}
    return FileResponse(p, headers=h | _frame_headers())


@router.get(BASE + '/assets/{name}', include_in_schema=False)
def assets(name: str):
    p = os.path.join(UI, 'assets', os.path.basename(name))
    if not os.path.isfile(p):
        raise HTTPException(404)
    return FileResponse(p, headers={'Cache-Control': 'public, max-age=3600'})


# ============================================================================================== API du plugin
def _app():
    """Fonctions de l'API principale (résumés de VM et de points, tableau de bord, sessions) : importées à l'appel,
    app.py important ce module."""
    from . import app
    return app


def _vm_row(c: Ctx, moid: str) -> dict | None:
    return db.one('SELECT * FROM vm WHERE vcenter_id=? AND moid=?', (c.vc['id'], moid))


def _vm_row_required(c: Ctx, moid: str) -> dict:
    v = _vm_row(c, moid)
    if not v:
        raise PluginError(404, 'VM inconnue de kastel (hors périmètre ou inventaire à actualiser)')
    return v


def _vms_under(c: Ctx, entity) -> list[str]:
    """moid des VM contenues dans un dossier, un cluster ou un centre de données (vues avec la session de
    l'utilisateur : seules les VM qu'il voit)."""
    root = entity.vmFolder if isinstance(entity, vim.Datacenter) else entity
    v = c.si.content.viewManager.CreateContainerView(root, [vim.VirtualMachine], True)
    try:
        return [m._moId for m in v.view]
    finally:
        v.Destroy()


def _assignment(c: Ctx, kind: str, ref: str) -> dict | None:
    return db.one('SELECT a.*, s.name AS sla_name FROM sla_assignment a JOIN sla s ON s.id=a.sla_id '
                  'WHERE a.vcenter_id=? AND a.kind=? AND a.ref=?', (c.vc['id'], kind, ref))


@router.get(BASE + '/api/about')
def api_about(c: Ctx = Depends(ctx)):
    """Panneau « À propos » du plugin : mêmes informations que l'interface de l'appliance."""
    from . import about
    return about.info()


@router.get(BASE + '/api/ports')
def api_ports(c: Ctx = Depends(ctx)):
    """Onglet « Ports » du plugin : flux réseau, ports à l'écoute, schémas et règles (server/kastel/ports.py)."""
    from . import ports
    return ports.public()


@router.get(BASE + '/api/context')
def api_context(c: Ctx = Depends(ctx)):
    privs = privileges(c.si, c.si.content.rootFolder, [PRIV_VIEW, PRIV_OPERATE, PRIV_ADMIN])
    return {'user': c.username, 'role': c.role, 'role_label': auth.LIBELLES.get(c.role), 'privileges': privs,
            'vcenter': c.vc['host'], 'version': __version__}


@router.get(BASE + '/api/object')
def api_object(urn: str, c: Ctx = Depends(ctx)):
    """Vue « kastel » d'un objet : VM (détail complet) ; dossier, cluster, centre de données (VM contenues)."""
    typ, moid, ent = c.entity(urn)
    a = _app()
    if typ == 'VirtualMachine':
        v = _vm_row(c, moid)
        if not v:
            return {'type': typ, 'name': ent.name, 'known': False}
        d = a.vm_detail(v['uuid'])
        d['assignment'] = _assignment(c, 'vm', moid)
        return {'type': typ, 'name': ent.name, 'known': True, 'vm': d}
    if typ == 'Folder' and 'VirtualMachine' not in list(ent.childType or []):
        raise PluginError(400, 'dossier sans VM (dossier d\'hôtes, de réseaux ou de datastores)')
    moids = _vms_under(c, ent)
    slas = {s['id']: s for s in db.q('SELECT * FROM sla')}
    rows = []
    for m in moids:
        v = _vm_row(c, m)
        if v:
            rows.append(a._vm_summary(v, slas))
    uuids = [r['uuid'] for r in rows]
    hist = []
    if uuids:
        ph = ','.join('?' * len(uuids))
        targets = uuids + [f'test:{u}' for u in uuids] + [f'fichiers:{u}' for u in uuids]
        ph2 = ','.join('?' * len(targets))
        hist = db.q(f'SELECT id, kind, target_name, state, created, started, ended, progress, error, actor FROM session '
                    f'WHERE target IN ({ph2}) ORDER BY created DESC LIMIT 100', targets)
        points = db.one(f'SELECT COUNT(*) n, COALESCE(SUM(bytes_stored),0) s FROM point WHERE vm_uuid IN ({ph}) '
                        'AND forgotten IS NULL', uuids)
    else:
        points = {'n': 0, 's': 0}
    kind_ref = None if typ == 'ClusterComputeResource' else ('folder', moid)
    return {'type': typ, 'name': ent.name, 'known': True, 'vms': rows, 'vm_count': len(moids),
            'protected': sum(1 for r in rows if r['sla_id']),
            'verified': sum(1 for r in rows if r['proven_point']), 'points': points['n'], 'stored': points['s'],
            'sessions': hist, 'assignment': _assignment(c, *kind_ref) if kind_ref else None,
            'assignable': kind_ref is not None}


@router.get(BASE + '/api/slas')
def api_slas(c: Ctx = Depends(ctx)):
    out = []
    for s in db.q('SELECT * FROM sla ORDER BY name'):
        s['vms'] = db.one('SELECT COUNT(*) n FROM vm WHERE sla_id=?', (s['id'],))['n']
        s['assignments'] = db.q('SELECT kind, ref, label FROM sla_assignment WHERE sla_id=? AND vcenter_id=?',
                                (s['id'], c.vc['id']))
        r = db.one('SELECT name FROM repository WHERE id=?', (s['repository_id'],))
        s['repository'] = r['name'] if r else None
        out.append(s)
    return out


class AssignIn(BaseModel):
    urn: str
    sla_id: str | None = None


@router.post(BASE + '/api/assign')
def api_assign(b: AssignIn, c: Ctx = Depends(ctx)):
    c.need_role('operator')
    typ, moid, ent = c.entity(b.urn)
    if typ == 'VirtualMachine':
        kind = 'vm'
    elif typ in ('Folder', 'Datacenter'):
        if typ == 'Folder' and 'VirtualMachine' not in list(ent.childType or []):
            raise PluginError(400, 'un SLA s\'affecte à un dossier de VM')
        kind = 'folder'
    else:
        raise PluginError(400, 'un SLA s\'affecte à une VM, un dossier de VM ou un centre de données')
    c.require(ent, [PRIV_OPERATE])
    sla.assign(b.sla_id, c.vc['id'], kind, moid, ent.name, c.actor)
    return {'ok': True, 'sync': sla.sync(c.vc)}


@router.get(BASE + '/api/tags')
def api_tags(c: Ctx = Depends(ctx)):
    """Étiquettes vCenter (hors catégorie kastel-sla, gérée par kastel) et SLA affecté à chacune."""
    conn = vsphere.Conn(c.vc)
    try:
        tags = conn.tags()
        members = conn.tagged_objects([t['id'] for t in tags if t['category'] != 'kastel-sla'])
    finally:
        conn.close()
    out = []
    for t in tags:
        if t['category'] == 'kastel-sla':
            continue
        a = _assignment(c, 'tag', t['id'])
        out.append({**t, 'vms': len(members.get(t['id'], [])), 'sla_id': a['sla_id'] if a else None,
                    'sla_name': a['sla_name'] if a else None})
    return sorted(out, key=lambda t: (t['category'], t['name']))


class TagAssignIn(BaseModel):
    tag_id: str = Field(pattern=r'^[A-Za-z0-9:_.-]{1,200}$')
    label: str = Field('', max_length=200)
    sla_id: str | None = None


@router.get(BASE + '/api/folders')
def api_folders(c: Ctx = Depends(ctx)):
    """Centres de données du périmètre et leurs dossiers de VM (vus avec la session de l'utilisateur), SLA affecté
    à chacun et nombre de VM qu'ils contiennent directement."""
    scope = set(json.loads(c.vc.get('scope') or '[]'))
    v = c.si.content.viewManager.CreateContainerView(c.si.content.rootFolder, [vim.Datacenter], True)
    try:
        dcs = list(v.view)
    finally:
        v.Destroy()
    out = []

    def add(moid, name, kind, path, depth):
        a = _assignment(c, 'folder', moid)
        n = db.one('SELECT COUNT(*) n FROM vm WHERE vcenter_id=? AND folder=?', (c.vc['id'], moid))['n']
        out.append({'moid': moid, 'name': name, 'kind': kind, 'path': path, 'depth': depth, 'vms': n,
                    'urn': f'urn:vmomi:{"Datacenter" if kind == "datacenter" else "Folder"}:{moid}:'
                           f'{c.vc["instance_uuid"]}',
                    'sla_id': a['sla_id'] if a else None, 'sla_name': a['sla_name'] if a else None})

    def walk(f, path, depth):
        for ch in f.childEntity:
            if isinstance(ch, vim.Folder):
                p = f'{path}/{ch.name}'
                add(ch._moId, ch.name, 'folder', p, depth)
                walk(ch, p, depth + 1)

    for dc in dcs:
        if scope and dc.name not in scope:
            continue
        add(dc._moId, dc.name, 'datacenter', dc.name, 0)
        walk(dc.vmFolder, dc.name, 1)
    return out


@router.post(BASE + '/api/tags/assign')
def api_tag_assign(b: TagAssignIn, c: Ctx = Depends(ctx)):
    c.need_role('operator')
    c.require(c.si.content.rootFolder, [PRIV_OPERATE])
    sla.assign(b.sla_id, c.vc['id'], 'tag', b.tag_id, b.label or b.tag_id, c.actor)
    return {'ok': True, 'sync': sla.sync(c.vc)}


class UrnIn(BaseModel):
    urn: str


@router.post(BASE + '/api/backup')
def api_backup(b: UrnIn, c: Ctx = Depends(ctx)):
    """Sauvegarde immédiate d'une VM, ou de toutes les VM protégées d'un dossier, cluster ou centre de données."""
    c.need_role('operator')
    typ, moid, ent = c.entity(b.urn)
    c.require(ent, [PRIV_OPERATE])
    moids = [moid] if typ == 'VirtualMachine' else _vms_under(c, ent)
    sessions, skipped = [], []
    for m in moids:
        v = _vm_row(c, m)
        if not v or not v['sla_id']:
            skipped.append(v['name'] if v else m)
            continue
        sid = backup.submit_backup(v['uuid'], c.actor, 'manuel')
        db.audit(c.actor, c.ip, 'vm.sauvegarder', v['name'], {'session': sid, 'origine': 'plugin'})
        sessions.append({'session': sid, 'vm': v['name']})
    if typ == 'VirtualMachine' and not sessions:
        raise PluginError(400, 'VM sans SLA : affecter un SLA d\'abord')
    return {'sessions': sessions, 'skipped': skipped}


def _vm_point(c: Ctx, point_id: str) -> tuple[dict, dict]:
    p = db.one('SELECT * FROM point WHERE id=? AND forgotten IS NULL', (point_id,))
    if not p:
        raise PluginError(404, 'point inconnu')
    v = db.one('SELECT * FROM vm WHERE uuid=?', (p['vm_uuid'],))
    return p, v


def _require_on_source(c: Ctx, v: dict | None, privs: list[str]):
    """Privilèges sur la VM d'origine si elle existe encore dans vCenter (sinon sur la racine)."""
    ent = None
    if v and v['vcenter_id'] == c.vc['id']:
        o = vim.VirtualMachine(v['moid'], c.si._stub)
        try:
            o.name  # noqa: B018
            ent = o
        except vmodl.fault.ManagedObjectNotFound:
            ent = None
    c.require(ent or c.si.content.rootFolder, privs)


@router.get(BASE + '/api/points')
def api_points(urn: str, c: Ctx = Depends(ctx)):
    typ, moid, ent = c.entity(urn)
    if typ != 'VirtualMachine':
        raise PluginError(400, 'VM attendue')
    v = _vm_row(c, moid)
    if not v:
        return []
    return _app().points(vm=v['uuid'], limit=500)


@router.get(BASE + '/api/restore-targets')
def api_restore_targets(c: Ctx = Depends(ctx)):
    """Hôtes, datastores et réseaux visibles par l'utilisateur (session clonée) dans le périmètre de kastel."""
    scope = set(json.loads(c.vc.get('scope') or '[]'))
    v = c.si.content.viewManager.CreateContainerView(c.si.content.rootFolder, [vim.Datacenter], True)
    try:
        dcs = list(v.view)
    finally:
        v.Destroy()
    out = []
    for dc in dcs:
        if scope and dc.name not in scope:
            continue
        hv = c.si.content.viewManager.CreateContainerView(dc.hostFolder, [vim.HostSystem], True)
        try:
            for h in hv.view:
                if h.runtime.connectionState != 'connected':
                    continue
                out.append({'name': h.name, 'datacenter': dc.name,
                            'datastores': [{'name': d.name, 'free': d.summary.freeSpace,
                                            'capacity': d.summary.capacity} for d in h.datastore
                                           if d.summary.accessible],
                            'networks': sorted({n.name for n in h.network})})
        finally:
            hv.Destroy()
    return out


class RestoreIn(BaseModel):
    point_id: str
    name: str = Field(min_length=1, max_length=80)
    host: str
    datastore: str
    network: str | None = None
    power_on: bool = False
    keep_mac: bool = False


def _host_objects(c: Ctx, host_name: str, ds_name: str):
    v = c.si.content.viewManager.CreateContainerView(c.si.content.rootFolder, [vim.HostSystem], True)
    try:
        h = next((x for x in v.view if x.name == host_name), None)
    finally:
        v.Destroy()
    if not h:
        raise PluginError(404, f'hôte {host_name} introuvable ou non visible')
    ds = next((d for d in h.datastore if d.name == ds_name), None)
    if not ds:
        raise PluginError(404, f'datastore {ds_name} absent de {host_name}')
    dc = h.parent
    while dc is not None and not isinstance(dc, vim.Datacenter):
        dc = dc.parent
    return h, ds, dc


@router.post(BASE + '/api/restore')
def api_restore(b: RestoreIn, c: Ctx = Depends(ctx)):
    c.need_role('operator')
    p, v = _vm_point(c, b.point_id)
    _require_on_source(c, v, [PRIV_OPERATE])
    h, ds, dc = _host_objects(c, b.host, b.datastore)
    c.require(dc.vmFolder, ['VirtualMachine.Inventory.Create'])
    c.require(h.parent.resourcePool, ['Resource.AssignVMToPool'])
    c.require(ds, ['Datastore.AllocateSpace'])
    sid = restore.submit(b.point_id, b.name, c.actor, b.host, b.datastore, b.network, b.power_on, b.keep_mac)
    db.audit(c.actor, c.ip, 'vm.restaurer.demande', p['vm_name'],
             {'point': b.point_id, 'vers': b.name, 'session': sid, 'origine': 'plugin'})
    return {'session': sid}


class PointIn(BaseModel):
    point_id: str


@router.post(BASE + '/api/test')
def api_test(b: PointIn, c: Ctx = Depends(ctx)):
    c.need_role('operator')
    p, v = _vm_point(c, b.point_id)
    _require_on_source(c, v, [PRIV_OPERATE])
    sid = verify.submit(b.point_id, c.actor)
    db.audit(c.actor, c.ip, 'point.tester.demande', p['vm_name'],
             {'point': b.point_id, 'session': sid, 'origine': 'plugin'})
    return {'session': sid}


@router.post(BASE + '/api/mount')
def api_mount(b: PointIn, c: Ctx = Depends(ctx)):
    c.need_role('operator')
    p, v = _vm_point(c, b.point_id)
    _require_on_source(c, v, [PRIV_OPERATE])
    try:
        s = mounts.open_point(b.point_id, c.actor)
    except mounts.MountError as e:
        raise PluginError(400, str(e)) from None
    out = mounts.public(s)
    out['guest_roots'] = filerestore.guest_roots(s)
    return out


def _mount(mid: str) -> dict:
    try:
        return mounts.get(mid)
    except mounts.MountError as e:
        raise PluginError(404, str(e)) from None


@router.get(BASE + '/api/mounts/{mid}')
def api_mount_get(mid: str, c: Ctx = Depends(ctx)):
    c.need_role('operator')
    s = _mount(mid)
    out = mounts.public(s)
    out['guest_roots'] = filerestore.guest_roots(s)
    return out


@router.get(BASE + '/api/mounts/{mid}/ls')
def api_ls(mid: str, vol: str, path: str = '/', c: Ctx = Depends(ctx)):
    c.need_role('operator')
    _mount(mid)
    try:
        return filerestore.list_dir(mid, vol, path)
    except mounts.MountError as e:
        raise PluginError(404, str(e)) from None


@router.delete(BASE + '/api/mounts/{mid}')
def api_unmount(mid: str, c: Ctx = Depends(ctx)):
    c.need_role('operator')
    mounts.close(mid)
    return {'ok': True}


class DownloadIn(BaseModel):
    volume: str
    paths: list[str] = Field(min_length=1, max_length=1000)
    format: str = Field('zip', pattern=r'^(zip|tar)$')


@router.post(BASE + '/api/mounts/{mid}/download')
def api_download(mid: str, b: DownloadIn, c: Ctx = Depends(ctx)):
    c.need_role('operator')
    _mount(mid)
    tok = filerestore.create_link(mid, b.volume, b.paths, b.format, c.actor)
    # lien relatif à …/plugin/api/ : servi par le proxy du vSphere Client comme le reste de l'API du plugin
    return {'url': f'dl/{tok}', 'expires_in': filerestore.LINK_TTL}


@router.get(BASE + '/api/dl/{tok}', include_in_schema=False)
def api_dl(tok: str):
    """Téléchargement d'une archive : le jeton à usage limité (256 bits, 15 min) créé par une session autorisée
    tient lieu d'authentification, comme /dl/{tok} de l'interface principale."""
    if not re.fullmatch(r'[A-Za-z0-9_-]{20,128}', tok):
        raise HTTPException(404)
    return _app().download(tok)


class FilesToVmIn(BaseModel):
    volume: str
    paths: list[str] = Field(min_length=1, max_length=1000)
    target_urn: str | None = None
    destination: str | None = None
    mode: str = 'garder'
    guest_user: str = Field(min_length=1, max_length=200)
    guest_password: str = Field(min_length=1, max_length=500)


@router.post(BASE + '/api/mounts/{mid}/restore')
def api_files_to_vm(mid: str, b: FilesToVmIn, c: Ctx = Depends(ctx)):
    c.need_role('operator')
    s = _mount(mid)
    if b.target_urn:
        typ, moid, ent = c.entity(b.target_urn)
        if typ != 'VirtualMachine':
            raise PluginError(400, 'VM cible attendue')
        target = _vm_row_required(c, moid)
    else:
        target = db.one('SELECT * FROM vm WHERE uuid=?', (s['vm_uuid'],))
        if not target or target['vcenter_id'] != c.vc['id']:
            raise PluginError(404, 'VM d\'origine absente de ce vCenter : choisir une VM cible')
        ent = vim.VirtualMachine(target['moid'], c.si._stub)
    c.require(ent, ['VirtualMachine.GuestOperations.Modify', 'VirtualMachine.GuestOperations.Execute'])
    sid = filerestore.submit_to_vm(mid, b.volume, b.paths, target['uuid'], b.destination, b.mode, b.guest_user,
                                   b.guest_password, c.actor)
    db.audit(c.actor, c.ip, 'fichiers.restaurer.demande', target['name'],
             {'session': sid, 'chemins': b.paths[:50], 'origine': 'plugin'})
    return {'session': sid}


@router.get(BASE + '/api/search')
def api_search(q: str, urn: str | None = None, c: Ctx = Depends(ctx)):
    vm = None
    if urn:
        typ, moid, _ = c.entity(urn)
        v = _vm_row(c, moid) if typ == 'VirtualMachine' else None
        vm = v['uuid'] if v else None
    return fileindex.search(q, vm, None, None, None, None, None, None, None, 200)


@router.get(BASE + '/api/dashboard')
def api_dashboard(c: Ctx = Depends(ctx)):
    return _app().dashboard()


@router.get(BASE + '/api/sessions')
def api_sessions(kind: str | None = None, c: Ctx = Depends(ctx)):
    return _app().sessions(kind=kind, state=None, limit=300)


@router.get(BASE + '/api/sessions/{sid}')
def api_session(sid: str, c: Ctx = Depends(ctx)):
    return _app().session_get(sid)


@router.get(BASE + '/api/alerts')
def api_alerts(c: Ctx = Depends(ctx)):
    return db.q('SELECT * FROM alert WHERE acked=0 ORDER BY ts DESC LIMIT 500')


@router.post(BASE + '/api/alerts/{aid}/ack')
def api_alert_ack(aid: int, c: Ctx = Depends(ctx)):
    c.need_role('operator')
    db.x('UPDATE alert SET acked=1 WHERE id=?', (aid,))
    db.audit(c.actor, c.ip, 'alerte.acquitter', str(aid), {'origine': 'plugin'})
    return {'ok': True}


@router.get(BASE + '/api/rpo')
def api_rpo(urn: str, c: Ctx = Depends(ctx)):
    typ, moid, _ = c.entity(urn)
    v = _vm_row(c, moid) if typ == 'VirtualMachine' else None
    return scheduler.rpo(v['uuid']) if v else {}


# ============================================================================================== enregistrement
def manifest_url(address: str, port: int) -> str:
    host = f'[{address}]' if ':' in address else address
    return f'https://{host}:{port}{BASE}/plugin.json'


def extension(address: str, port: int, thumbprint: str, pem: str | None) -> vim.Extension:
    url = manifest_url(address, port)
    desc = vim.Description(label='kastel', summary='Backup, restore and recovery testing of vSphere VMs (kastel).')
    srv = vim.Extension.ServerInfo(url=url, description=desc, company=COMPANY, type='MANIFEST_SERVER',
                                   adminEmail=['kastel@users.noreply.github.com'], serverThumbprint=thumbprint)
    if pem and 'serverCertificate' in [p.name for p in vim.Extension.ServerInfo._GetPropertyList()]:
        srv.serverCertificate = pem
    cli = vim.Extension.ClientInfo(version=__version__, description=desc, company=COMPANY,
                                   type='vsphere-client-remote', url=url)
    res = []
    for loc, i in (('en', 0), ('fr', 2)):
        data = [vim.KeyValue(key='Kastel.label', value='kastel'),
                vim.KeyValue(key='Kastel.summary', value='kastel')]
        for pid, t in PRIVILEGES.items():
            data += [vim.KeyValue(key=f'{pid}.label', value=t[i]), vim.KeyValue(key=f'{pid}.summary', value=t[i + 1])]
        res.append(vim.Extension.ResourceInfo(locale=loc, module='privilege', data=data))
    return vim.Extension(key=EXTENSION_KEY, version=__version__, company=COMPANY, description=desc,
                         server=[srv], client=[cli], shownInSolutionManager=False,
                         lastHeartbeatTime=datetime.datetime.now(datetime.timezone.utc),
                         privilegeList=[vim.Extension.PrivilegeInfo(privID=p, privGroupName='Kastel')
                                        for p in PRIVILEGES],
                         resourceList=res)


def _served_cert(address: str, port: int) -> str:
    ctxt = vsphere._ctx()
    with socket.create_connection((address, port), timeout=10) as s, \
            ctxt.wrap_socket(s, server_hostname=address) as t:
        der = t.getpeercert(binary_form=True)
    return vsphere.fmt_fp(hashlib.sha256(der).hexdigest())


def _vc(vid: str | None) -> dict:
    vc = db.one('SELECT * FROM vcenter WHERE id=?', (vid,)) if vid else db.one('SELECT * FROM vcenter LIMIT 1')
    if not vc:
        raise PluginError(404, 'aucun vCenter enregistré dans kastel')
    return vc


def state(vid: str | None = None) -> dict:
    vc = _vc(vid)
    conn = vsphere.Conn(vc)
    try:
        e = conn.content.extensionManager.FindExtension(EXTENSION_KEY)
    finally:
        conn.close()
    cfg = db.get_setting('plugin', {}) or {}
    if bool(cfg.get('registered')) != bool(e):
        _save(registered=bool(e))
        cfg['registered'] = bool(e)
    if not e:
        return {'vcenter': vc['host'], 'vcenter_id': vc['id'], 'registered': False, 'settings': cfg}
    return {'vcenter': vc['host'], 'vcenter_id': vc['id'], 'registered': True, 'version': e.version,
            'url': e.client[0].url if e.client else None,
            'thumbprint': e.server[0].serverThumbprint if e.server else None,
            'certificate': bool(getattr(e.server[0], 'serverCertificate', None)) if e.server else False,
            'current': e.version == __version__, 'settings': cfg}


def _cert_address() -> str:
    """Adresse portée par le certificat de l'appliance (nom commun posé au premier démarrage)."""
    from cryptography import x509
    with open(config.TLS_CERT, 'rb') as f:
        cert = x509.load_pem_x509_certificate(f.read())
    return cert.subject.get_attributes_for_oid(x509.oid.NameOID.COMMON_NAME)[0].value


def split_public_url(public_url: str | None) -> tuple[str, int]:
    """« https://nom[:port] » → (nom, port) ; vide → adresse du certificat de l'appliance, port 443."""
    if not public_url:
        return _cert_address(), 443
    m = re.fullmatch(r'https://(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+)(?::(\d{1,5}))?/?', public_url)
    if not m:
        raise PluginError(400, 'URL publique : https://nom[:port]')
    port = int(m.group(2) or 443)
    if not 1 <= port <= 65535:
        raise PluginError(400, 'port invalide')
    return m.group(1).strip('[]'), port


def _save(**kw):
    cur = db.get_setting('plugin', None) or {}
    db.set_setting('plugin', {**cur, **kw})


def register(vc_id: str | None, public_url: str | None, actor: str) -> dict:
    """Enregistre (ou met à jour) l'extension dans le vCenter vc_id avec le certificat présenté à l'URL publique de
    l'appliance (par défaut l'adresse de son certificat), qui doit être celui de cette appliance."""
    vc = _vc(vc_id)
    address, port = split_public_url(public_url)
    if not re.fullmatch(r'^[A-Za-z0-9.:-]{1,253}$', address or ''):
        raise PluginError(400, 'adresse de l\'appliance invalide')
    with open(config.TLS_CERT) as f:
        pem = f.read()
    own = vsphere.pem_thumbprint(pem)
    try:
        served = _served_cert(address, port)
    except OSError as e:
        raise PluginError(400, f'{address}:{port} injoignable : {e}') from None
    if served != own:
        raise PluginError(400, f'{address}:{port} ne présente pas le certificat de cette appliance ({served})')
    conn = vsphere.Conn(vc)
    try:
        em = conn.content.extensionManager
        ext = extension(address, port, own, pem)
        if em.FindExtension(EXTENSION_KEY):
            em.UpdateExtension(ext)
            action = 'mis à jour'
        else:
            em.RegisterExtension(ext)
            action = 'enregistré'
    finally:
        conn.close()
    url = manifest_url(address, port)
    _save(enabled=True, registered=True, vcenter=vc['host'], vcenter_id=vc['id'], public_url=public_url,
          manifest_url=url, registered_at=int(time.time()), version=__version__)
    db.audit(actor, '-', 'plugin.enregistrer', vc['host'], {'url': url, 'action': action, 'empreinte': own})
    return {'action': action, 'vcenter': vc['host'], 'url': url, 'thumbprint': own}


def unregister(actor: str, vc_id: str | None = None) -> dict:
    """Retire l'extension du vCenter où elle a été enregistrée (réglage « plugin »), sinon du vCenter donné ou du
    premier vCenter de kastel."""
    cur = db.get_setting('plugin', None) or {}
    vc = _vc(vc_id or cur.get('vcenter_id'))
    conn = vsphere.Conn(vc)
    try:
        em = conn.content.extensionManager
        present = bool(em.FindExtension(EXTENSION_KEY))
        if present:
            em.UnregisterExtension(EXTENSION_KEY)
    finally:
        conn.close()
    _save(enabled=False, registered=False, vcenter=vc['host'], vcenter_id=vc['id'], registered_at=None)
    db.audit(actor, '-', 'plugin.retirer', vc['host'], result='ok' if present else 'absent')
    return {'removed': present, 'vcenter': vc['host']}


class RegisterIn(BaseModel):
    public_url: str | None = Field(None, max_length=300)
    vcenter_id: str | None = None


class UnregisterIn(BaseModel):
    vcenter_id: str | None = None


@router.get('/api/v1/plugin')
def plugin_state(vcenter_id: str | None = None, _: auth.User = Depends(auth.need('admin'))):
    """État de l'extension dans vCenter. vCenter injoignable ou sans identifiants : réponse 200 avec « error » (la
    page Réglages reste lisible), pas une erreur HTTP."""
    try:
        return state(vcenter_id)
    except vsphere.VsphereError as e:
        vc = _vc(vcenter_id)
        return {'vcenter': vc['host'], 'vcenter_id': vc['id'], 'registered': None, 'error': str(e),
                'settings': db.get_setting('plugin', None) or {}}


@router.post('/api/v1/plugin/register')
def plugin_register(b: RegisterIn, request: Request, u: auth.User = Depends(auth.need('admin'))):
    url = b.public_url or (db.get_setting('plugin', None) or {}).get('public_url')
    if not url and request.url.hostname:
        url = f'https://{request.url.hostname}' + (f':{request.url.port}' if request.url.port not in (None, 443) else '')
    return register(b.vcenter_id, url, u.name)


@router.post('/api/v1/plugin/unregister')
def plugin_unregister(b: UnregisterIn | None = Body(None), u: auth.User = Depends(auth.need('admin'))):
    return unregister(u.name, b.vcenter_id if b else None)
