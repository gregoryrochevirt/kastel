"""API REST (/api/v1, documentée en OpenAPI sur /api/docs) et interface web de kastel."""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import threading
import time

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import (__version__, auth, backup, config, db, engine, fileindex, filerestore, jobs, maj, mounts, partages,
               repos, restore, retention, scheduler, sla, syslogout, verify, vsphere)

STATIC = os.path.join(os.path.dirname(__file__), 'static')
app = FastAPI(title='kastel', version=__version__, docs_url='/api/docs', redoc_url=None,
              openapi_url='/api/openapi.json')

READER = Depends(auth.need('reader'))
OPERATOR = Depends(auth.need('operator'))
ADMIN = Depends(auth.need('admin'))


def ip_of(r: Request) -> str:
    return r.client.host if r.client else '?'


@app.exception_handler(RuntimeError)
async def runtime_error(_: Request, e: RuntimeError):
    return JSONResponse({'detail': str(e)}, status_code=400)


@app.exception_handler(ValueError)
async def value_error(_: Request, e: ValueError):
    return JSONResponse({'detail': str(e)}, status_code=400)


@app.middleware('http')
async def headers(request: Request, call_next):
    r = await call_next(request)
    r.headers.setdefault('X-Content-Type-Options', 'nosniff')
    r.headers.setdefault('Referrer-Policy', 'same-origin')
    if not request.url.path.startswith('/plugin'):
        r.headers.setdefault('X-Frame-Options', 'DENY')
        r.headers.setdefault('Content-Security-Policy', "default-src 'self'; img-src 'self' data:; "
                                                        "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
    r.headers.setdefault('Strict-Transport-Security', 'max-age=31536000')
    return r


@app.on_event('startup')
def startup():
    db.init()
    if os.environ.get('KASTEL_NO_WORKERS') == '1':
        return
    # dépôts et vCenter joints en tâche de fond : un dépôt NFS ou un vCenter injoignable (montage jusqu'à 2 × 120 s)
    # ne doit pas bloquer l'interface ; les sessions démarrent une fois ce préalable fait
    threading.Thread(target=_demarrage_fond, name='kastel-demarrage', daemon=True).start()
    threading.Thread(target=mounts.reaper, daemon=True).start()


def _demarrage_fond():
    try:   # mise à jour installée par un kastel-maj antérieur à 0.3.1 : paquets et compte console posés ici
        from . import dependances
        r = dependances.lancer_si_besoin()
        if r and r != 'lancé':
            db.alert('error', 'systeme', 'dependances', r[:500])
    except Exception as e:  # noqa: BLE001 - jamais bloquant pour le service
        db.alert('error', 'systeme', 'dependances', f'installation des paquets non lancée : {str(e)[:400]}')
    repos.mount_all()
    for vc in db.q('SELECT * FROM vcenter'):
        try:
            c = vsphere.Conn(vc)
            try:
                from . import hotadd
                hotadd.cleanup_leftovers(c)
                verify.cleanup_orphans(c)
            finally:
                c.close()
        except Exception as e:  # noqa: BLE001 - vCenter injoignable au démarrage : nettoyage au prochain essai
            db.alert('warning', 'vcenter', vc['host'], f'nettoyage au démarrage impossible : {e}')
    jobs.start()
    scheduler.start()


@app.get('/health')
def health():
    return {'status': 'ok', 'version': __version__}


# ============================================================================================== enrôlement
class SetupIn(BaseModel):
    code: str = Field('', max_length=64)
    username: str = Field(max_length=64)
    password: str = Field(max_length=200)
    totp_enabled: bool = True


class SetupConfirm(BaseModel):
    username: str
    totp: str


MSG_ENROL_FAUX = 'Code d\'enrôlement incorrect (affiché sur la console de la VM).'
MSG_ENROL_FAIT = 'Le compte administrateur existe déjà.'
MSG_ENROL_EXPIRE = 'Session d\'enrôlement expirée : recommencer.'
MSG_IDENTIFIANT = ('Identifiant : 3 à 32 caractères, minuscule en tête, puis minuscules, chiffres, « _ » ou « - ».')
MSG_MDP_COURT = 'Mot de passe : 12 caractères minimum.'


def _needs_enrollment() -> bool:
    return not db.q("SELECT 1 FROM local_user WHERE role='admin' AND disabled=0")


def _pending_admin() -> str | None:
    """Compte administrateur préparé (propriétés OVF avec TOTP, fichier de configuration sans TOTP) : la première
    connexion par identifiant + mot de passe affiche le QR code."""
    u = db.get_setting('pending-admin')
    return u if u and db.one("SELECT 1 FROM local_user WHERE username=? AND role='admin' AND disabled=1", (u,)) \
        else None


def _console(pw: str, si_sans_mot_de_passe: bool = False, qui: str = '-', ip: str = '-') -> None:
    """Compte console kastel-ops (règle commune des appliances, comme kstore-ops) : il prend le mot de passe saisi dans
    l'assistant et celui d'un administrateur local qui change le sien ; à la connexion d'un administrateur local,
    seulement s'il n'a encore aucun mot de passe (appliance mise à jour depuis 0.1.0, administrateur créé par le
    fichier de configuration). Jamais bloquant : un échec est journalisé dans l'audit."""
    from . import premier
    try:
        import pwd
        pwd.getpwnam(premier.CONSOLE)
    except (ImportError, KeyError):
        return                                   # poste de développement : pas de compte console
    if si_sans_mot_de_passe and not premier.console_sans_mot_de_passe():
        return
    r = premier.mot_de_passe_console(pw)
    db.audit(qui, ip, 'console.mot_de_passe', premier.CONSOLE, {'resultat': r},
             result='ok' if 'même mot de passe' in r else 'échec')


@app.get('/api/v1/setup')
def setup_state():
    besoin = _needs_enrollment()
    return {'needs_enrollment': besoin, 'pending_admin': _pending_admin() if besoin else None,
            'default_user': auth.ADMIN_DEFAUT, 'version': __version__, 'hostname': socket.gethostname()}


def _qr(sec: str, username: str, request: Request) -> dict:
    uri = auth.otpauth_uri(sec, username, socket.gethostname())
    return {'secret': sec, 'uri': uri, 'qr_svg': auth.qr_svg(uri), 'username': username}


@app.post('/api/v1/setup')
def setup(b: SetupIn, request: Request, response: Response):
    """Création du compte administrateur : code d'enrôlement (console) + identifiant + mot de passe, ou compte
    préparé (identifiant + mot de passe de l'OVF). TOTP : QR code puis /setup/confirm ; sans TOTP
    (totp_enabled = false, code d'enrôlement seulement) : compte actif et session ouverte tout de suite."""
    if not _needs_enrollment():
        raise HTTPException(409, MSG_ENROL_FAIT)
    auth.throttle(ip_of(request))
    import hmac
    attente = _pending_admin()
    if attente and not b.code.strip():
        u = db.one('SELECT * FROM local_user WHERE username=? AND disabled=1', (b.username,))
        if b.username != attente or not u or not auth.check_password(b.password, u['pw_hash']):
            auth.fail(ip_of(request))
            db.audit(b.username or '?', ip_of(request), 'enrolement', b.username, result='refusé')
            raise HTTPException(401, auth.MSG_REFUS)
        sec = auth.totp_new()
        db.write_secret(f'totp-{b.username}', sec)
        return {**_qr(sec, b.username, request), 'pending': True}
    if not re.fullmatch(auth.USER_RE, b.username):
        raise HTTPException(400, MSG_IDENTIFIANT)
    if len(b.password) < 12:
        raise HTTPException(400, MSG_MDP_COURT)
    code = db.read_secret('enroll-code')
    if not code or not hmac.compare_digest(code.strip().upper(), b.code.strip().upper()):
        auth.fail(ip_of(request))
        db.audit('?', ip_of(request), 'enrolement', b.username, result='refusé')
        raise HTTPException(401, MSG_ENROL_FAUX)
    db.x('DELETE FROM local_user WHERE disabled=1 AND role=\'admin\'')
    db.x("DELETE FROM setting WHERE k='pending-admin'")
    if db.one('SELECT 1 FROM local_user WHERE username=?', (b.username,)):
        raise HTTPException(409, 'compte existant')
    _console(b.password, qui=b.username, ip=ip_of(request))     # code d'enrôlement juste : console déverrouillée
    if not b.totp_enabled:
        db.x('INSERT INTO local_user(username, pw_hash, role, created, disabled) VALUES(?,?,?,?,0)',
             (b.username, auth.hash_password(b.password), 'admin', int(time.time())))
        auth.marquer_sans_totp(b.username, True)
        return _enrolement_fini(b.username, request, response, totp=False)
    db.x('INSERT INTO local_user(username, pw_hash, role, created, disabled) VALUES(?,?,?,?,1)',
         (b.username, auth.hash_password(b.password), 'admin', int(time.time())))
    auth.marquer_sans_totp(b.username, False)
    sec = auth.totp_new()
    db.write_secret(f'totp-{b.username}', sec)
    return _qr(sec, b.username, request)


def _enrolement_fini(username: str, request: Request, response: Response, totp: bool) -> dict:
    db.x('UPDATE local_user SET disabled=0 WHERE username=?', (username,))
    db.delete_secret('enroll-code')
    db.x("DELETE FROM setting WHERE k='pending-admin'")
    db.audit(username, ip_of(request), 'enrolement', username, {'role': 'admin', 'totp': totp})
    user = auth.User(sub=f'local:{username}', name=username, role='admin', source='local',
                     auth_time=int(time.time()))
    auth.set_session(response, user)
    from . import cli
    cli.ecrire_issue()
    return {'ok': True, 'totp': totp}


@app.post('/api/v1/setup/confirm')
def setup_confirm(b: SetupConfirm, request: Request, response: Response):
    if not _needs_enrollment():
        raise HTTPException(409, MSG_ENROL_FAIT)
    auth.throttle(ip_of(request))
    u = db.one('SELECT * FROM local_user WHERE username=? AND disabled=1', (b.username,))
    sec = db.read_secret(f'totp-{b.username}') if u else None
    if not u or not sec:
        raise HTTPException(400, MSG_ENROL_EXPIRE)
    if not auth.totp_check(sec, b.totp, b.username):
        auth.fail(ip_of(request))
        raise HTTPException(401, auth.MSG_TOTP_FAUX)
    return _enrolement_fini(b.username, request, response, totp=True)


# ============================================================================================== connexion
class LoginIn(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=200)
    totp: str = Field('', max_length=10)


@app.post('/auth/login')
@app.post('/api/v1/auth/login')
def login(b: LoginIn, request: Request, response: Response):
    """Compte local (code TOTP s'il en a un) ou, à défaut, Active Directory s'il est activé."""
    u = auth.login(b.username.strip(), b.password, b.totp, ip_of(request))
    auth.set_session(response, u)
    if u.source == 'local' and u.role == 'admin':
        _console(b.password, si_sans_mot_de_passe=True, qui=u.name, ip=ip_of(request))
    return {'ok': True, 'source': u.source}


@app.get('/auth/oidc')
def oidc_start(request: Request, next: str = '/'):
    return RedirectResponse(auth.authorize_url(request, next))


@app.get('/auth/callback')
def oidc_callback(request: Request, code: str = '', state: str = ''):
    u, nxt = auth.oidc_callback(request, code, state)
    r = RedirectResponse(nxt or '/')
    auth.set_session(r, u)
    return r


@app.post('/auth/logout')
@app.post('/api/v1/auth/logout')
def logout(request: Request, response: Response):
    auth.clear_session(response)
    return {'redirect': auth.logout_url(request)}


@app.get('/api/v1/me')
def me(u: auth.User = READER):
    cfg = auth.oidc_cfg()
    return {**u.as_dict(), 'oidc': bool(cfg['enabled'] and cfg['issuer']),
            'totp': u.source == 'local' and not auth.sans_totp(u.name)}


@app.get('/api/v1/auth/methods')
def auth_methods():
    from . import ad
    cfg = auth.oidc_cfg()
    return {'oidc': bool(cfg['enabled'] and cfg['issuer']), 'ad': ad.enabled(), 'local': True}


# ============================================================================================== tableau de bord
def _vm_summary(v: dict, slas: dict) -> dict:
    r = scheduler.rpo(v['uuid'])
    s = slas.get(v['sla_id'])
    pts = db.one('SELECT COUNT(*) n, COALESCE(SUM(bytes_stored),0) st FROM point WHERE vm_uuid=? AND '
                 'forgotten IS NULL', (v['uuid'],))
    act = jobs.active_for(v['uuid'])
    state = 'non protégée'
    if s:
        lim = s['frequency_hours'] * 3600 * 2
        if v['last_error']:
            state = 'échec'
        elif r['rpo_s'] is None:
            state = 'en attente'
        elif r['rpo_s'] > lim:
            state = 'RPO dépassé'
        else:
            state = 'protégée'
    return {**v, 'sla_name': s['name'] if s else None, 'frequency_hours': s['frequency_hours'] if s else None,
            **r, 'points': pts['n'], 'stored': pts['st'], 'state': state,
            'active_session': act['id'] if act else None, 'active_kind': act['kind'] if act else None}


@app.get('/api/v1/dashboard')
def dashboard(_: auth.User = READER):
    slas = {s['id']: s for s in db.q('SELECT * FROM sla')}
    vms = [_vm_summary(v, slas) for v in db.q('SELECT * FROM vm WHERE sla_id IS NOT NULL ORDER BY name')]
    now = time.time()
    day = db.q('SELECT state, COUNT(*) n FROM session WHERE created > ? GROUP BY state', (now - 86400,))
    return {
        'version': __version__,
        'vms_total': db.one('SELECT COUNT(*) n FROM vm')['n'],
        'vms_protected': len(vms),
        'states': {k: sum(1 for v in vms if v['state'] == k) for k in
                   ('protégée', 'en attente', 'RPO dépassé', 'échec')},
        'verified': sum(1 for v in vms if v['proven_point']),
        'worst_rpo_s': max((v['rpo_s'] for v in vms if v['rpo_s'] is not None), default=None),
        'worst_proven_rpo_s': max((v['proven_rpo_s'] for v in vms if v['proven_rpo_s'] is not None),
                                  default=None),
        'points': db.one('SELECT COUNT(*) n FROM point WHERE forgotten IS NULL')['n'],
        'bytes_read': db.one('SELECT COALESCE(SUM(bytes_read),0) n FROM point WHERE forgotten IS NULL')['n'],
        'bytes_stored': db.one('SELECT COALESCE(SUM(bytes_stored),0) n FROM point WHERE forgotten IS NULL')['n'],
        'provisioned': db.one('SELECT COALESCE(SUM(provisioned),0) n FROM point WHERE forgotten IS NULL')['n'],
        'sessions_24h': {r['state']: r['n'] for r in day},
        'running': db.q("SELECT id, kind, target_name, progress, started FROM session WHERE state='en cours'"),
        'alerts': db.q('SELECT * FROM alert WHERE acked=0 ORDER BY ts DESC LIMIT 20'),
        'repositories': repos.all_repos(),
        'vms': vms,
        'vcenters': [{k: v[k] for k in ('id', 'host')} for v in db.q('SELECT * FROM vcenter')],
        'slas': len(slas),
    }


@app.get('/api/v1/schema')
def schema(_: auth.User = READER):
    """Valeurs réelles pour le schéma vivant de l'interface (appliance, vCenter, dépôts, réseau de test)."""
    lab = config.LAB_IFACE
    addrs = subprocess.run(['ip', '-4', '-o', 'addr', 'show', 'scope', 'global'], capture_output=True,
                           text=True).stdout
    mgmt = re.findall(r'^\d+: (\S+)\s+inet (\S+)', addrs, re.M)
    last = db.one('SELECT * FROM session WHERE kind=\'sauvegarde\' ORDER BY created DESC LIMIT 1')
    lastt = db.one('SELECT * FROM session WHERE kind=\'test\' ORDER BY created DESC LIMIT 1')
    return {'appliance': {'hostname': socket.gethostname(), 'version': __version__,
                          'addresses': [{'iface': i, 'address': a} for i, a in mgmt if i != lab],
                          'lab_iface': lab},
            'vcenters': [{'host': v['host'], 'scope': json.loads(v['scope'] or '[]')}
                         for v in db.q('SELECT * FROM vcenter')],
            'repositories': [{'name': r['name'], 'server': r['server'], 'export': r['export'],
                              'mounted': r['mounted'], 'free': r['free'], 'total': r['total'],
                              'points': r['points']} for r in repos.all_repos()],
            'slas': db.q('SELECT name, frequency_hours, retention_points, test_network FROM sla'),
            'protected': db.one('SELECT COUNT(*) n FROM vm WHERE sla_id IS NOT NULL')['n'],
            'last_backup': last and {k: last[k] for k in ('target_name', 'state', 'created', 'ended')},
            'last_test': lastt and {k: lastt[k] for k in ('target_name', 'state', 'created', 'ended')}}


# ============================================================================================== VM et points
@app.get('/api/v1/vms')
def vms(protected: bool | None = None, q: str = '', _: auth.User = READER):
    slas = {s['id']: s for s in db.q('SELECT * FROM sla')}
    rows = db.q('SELECT * FROM vm ORDER BY name')
    if protected is not None:
        rows = [r for r in rows if bool(r['sla_id']) == protected]
    if q:
        rows = [r for r in rows if q.lower() in r['name'].lower()]
    return [_vm_summary(r, slas) for r in rows[:2000]]


def _vm(uuid: str) -> dict:
    v = db.one('SELECT * FROM vm WHERE uuid=?', (uuid,))
    if not v:
        raise HTTPException(404, 'VM inconnue')
    return v


@app.get('/api/v1/vms/by-moid/{moid}')
def vm_by_moid(moid: str, _: auth.User = READER):
    v = db.one('SELECT * FROM vm WHERE moid=?', (moid,))
    if not v:
        raise HTTPException(404, 'VM inconnue de kastel (hors périmètre ou inventaire à actualiser)')
    return vm_detail(v['uuid'])


def vm_detail(uuid: str) -> dict:
    v = _vm(uuid)
    slas = {s['id']: s for s in db.q('SELECT * FROM sla')}
    out = _vm_summary(v, slas)
    out['points_list'] = [_point_public(p) for p in db.q('SELECT * FROM point WHERE vm_uuid=? AND forgotten IS NULL '
                                                         'ORDER BY created DESC', (uuid,))]
    out['sessions'] = db.q('SELECT id, kind, state, created, started, ended, progress, error, actor FROM session '
                           "WHERE target IN (?, ?) OR (kind='fichiers' AND target=?) ORDER BY created DESC LIMIT 50",
                           (uuid, f'test:{uuid}', f'fichiers:{uuid}'))
    return out


@app.get('/api/v1/vms/{uuid}')
def vm_get(uuid: str, _: auth.User = READER):
    return vm_detail(uuid)


@app.post('/api/v1/vms/{uuid}/backup')
def vm_backup(uuid: str, request: Request, u: auth.User = OPERATOR):
    v = _vm(uuid)
    if not v['sla_id']:
        raise HTTPException(400, 'VM sans SLA : affecter un SLA d\'abord')
    sid = backup.submit_backup(uuid, u.name, 'manuel')
    db.audit(u.name, ip_of(request), 'vm.sauvegarder', v['name'], {'session': sid})
    return {'session': sid}


def _point_public(p: dict) -> dict:
    m = json.loads(p['manifest'])
    return {k: p[k] for k in ('id', 'vm_uuid', 'vm_name', 'repository_id', 'created', 'kind', 'parent',
                              'consistency', 'bytes_read', 'bytes_stored', 'provisioned', 'verified', 'verified_at',
                              'indexed', 'files', 'session_id')} | {
        'verify_detail': json.loads(p['verify_detail']) if p['verify_detail'] else None,
        'disks': m.get('disks', []), 'vm': {k: (m.get('vm') or {}).get(k) for k in (
            'name', 'guest_id', 'guest_full_name', 'num_cpu', 'memory_mb', 'firmware', 'host', 'datastore', 'nics')},
        'sla': m.get('sla'), 'type': m.get('type', 'vm'), 'share': m.get('share'), 'stats': m.get('stats'),
        'warnings': m.get('warnings'), 'consistency_detail': m.get('consistency_detail')}


@app.get('/api/v1/points')
def points(vm: str | None = None, limit: int = 500, _: auth.User = READER):
    if vm:
        rows = db.q('SELECT * FROM point WHERE vm_uuid=? AND forgotten IS NULL ORDER BY created DESC LIMIT ?',
                    (vm, limit))
    else:
        rows = db.q('SELECT * FROM point WHERE forgotten IS NULL ORDER BY created DESC LIMIT ?', (limit,))
    return [_point_public(p) for p in rows]


def _point(pid: str) -> dict:
    p = db.one('SELECT * FROM point WHERE id=? AND forgotten IS NULL', (pid,))
    if not p:
        raise HTTPException(404, 'point inconnu')
    return p


def _pas_partage(p: dict) -> None:
    if p['vm_uuid'].startswith('share-'):
        raise HTTPException(400, 'point d\'un partage de fichiers : restauration par /api/v1/shares/points/{id}/…')


@app.get('/api/v1/points/{pid}')
def point_get(pid: str, _: auth.User = READER):
    return _point_public(_point(pid))


class RestoreIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    host: str | None = None
    datastore: str | None = None
    network: str | None = None
    power_on: bool = False
    keep_mac: bool = False
    connect_nics: bool | None = None   # None : déconnectées si la VM d'origine existe encore


@app.post('/api/v1/points/{pid}/restore')
def point_restore(pid: str, b: RestoreIn, request: Request, u: auth.User = OPERATOR):
    p = _point(pid)
    _pas_partage(p)
    sid = restore.submit(pid, b.name, u.name, b.host, b.datastore, b.network, b.power_on, b.keep_mac,
                         b.connect_nics)
    db.audit(u.name, ip_of(request), 'vm.restaurer.demande', p['vm_name'], {'point': pid, 'vers': b.name,
                                                                           'session': sid})
    return {'session': sid}


class TestIn(BaseModel):
    network: str | None = None


@app.post('/api/v1/points/{pid}/test')
def point_test(pid: str, request: Request, b: TestIn | None = None, u: auth.User = OPERATOR):
    p = _point(pid)
    if p['vm_uuid'].startswith('share-'):
        sid = partages.submit_verify(pid, u.name)
    else:
        sid = verify.submit(pid, u.name, b.network if b else None)
    db.audit(u.name, ip_of(request), 'point.tester.demande', p['vm_name'], {'point': pid, 'session': sid})
    return {'session': sid}


class ReauthIn(BaseModel):
    totp: str | None = None


@app.post('/api/v1/points/{pid}/delete')
def point_delete(pid: str, b: ReauthIn, u: auth.User = ADMIN):
    auth.require_reauth(u, b.totp)
    retention.forget_point(pid, u.name)
    return {'ok': True}


# ============================================================================================== fichiers
@app.post('/api/v1/points/{pid}/mount')
def point_mount(pid: str, u: auth.User = OPERATOR):
    _pas_partage(_point(pid))
    try:
        s = mounts.open_point(pid, u.name)
    except mounts.MountError as e:
        raise HTTPException(400, str(e))
    return mounts.public(s)


@app.get('/api/v1/mounts')
def mounts_list(_: auth.User = OPERATOR):
    return mounts.list_sessions()


@app.get('/api/v1/mounts/{mid}')
def mount_get(mid: str, _: auth.User = OPERATOR):
    try:
        s = mounts.get(mid)
        out = mounts.public(s)
        out['guest_roots'] = filerestore.guest_roots(s)
        return out
    except mounts.MountError as e:
        raise HTTPException(404, str(e))


@app.delete('/api/v1/mounts/{mid}')
def mount_close(mid: str, _: auth.User = OPERATOR):
    mounts.close(mid)
    return {'ok': True}


@app.get('/api/v1/mounts/{mid}/ls')
def mount_ls(mid: str, vol: str, path: str = '/', _: auth.User = OPERATOR):
    try:
        return filerestore.list_dir(mid, vol, path)
    except mounts.MountError as e:
        raise HTTPException(404, str(e))


@app.get('/api/v1/mounts/{mid}/preview')
def mount_preview(mid: str, vol: str, path: str, _: auth.User = OPERATOR):
    try:
        return filerestore.preview(mid, vol, path)
    except mounts.MountError as e:
        raise HTTPException(404, str(e))


class DownloadIn(BaseModel):
    volume: str
    paths: list[str] = Field(min_length=1, max_length=1000)
    format: str = 'zip'


@app.post('/api/v1/mounts/{mid}/download')
def mount_download(mid: str, b: DownloadIn, u: auth.User = OPERATOR):
    tok = filerestore.create_link(mid, b.volume, b.paths, b.format, u.name)
    return {'url': f'/dl/{tok}', 'expires_in': filerestore.LINK_TTL}


@app.get('/dl/{tok}')
def download(tok: str):
    try:
        l = filerestore.link(tok)
        s = mounts.get(l['mid'])
    except mounts.MountError as e:
        raise HTTPException(404, str(e))
    import queue
    q: queue.Queue = queue.Queue(maxsize=16)

    class W:
        def write(self, b):
            q.put(bytes(b))
            return len(b)

        def flush(self):
            pass

        def tell(self):
            raise OSError

    def produce():
        try:
            if l['fmt'] == 'zip':
                filerestore.build_zip(s, l['vol'], l['paths'], W())
            else:
                filerestore.build_tar(s, l['vol'], l['paths'], W())
        finally:
            q.put(None)
    threading.Thread(target=produce, daemon=True).start()

    def gen():
        while True:
            b = q.get()
            if b is None:
                return
            yield b
    base = re.sub(r'[^A-Za-z0-9._-]', '_', f'{s["vm_name"]}-{s["point_id"]}')
    ext = 'zip' if l['fmt'] == 'zip' else 'tar.gz'
    return StreamingResponse(gen(), media_type='application/zip' if ext == 'zip' else 'application/gzip',
                             headers={'Content-Disposition': f'attachment; filename="{base}.{ext}"'})


class FileRestoreIn(BaseModel):
    volume: str
    paths: list[str] = Field(min_length=1, max_length=1000)
    target_vm: str | None = None
    destination: str | None = None
    mode: str = 'garder'
    guest_user: str = Field(min_length=1, max_length=200)
    guest_password: str = Field(min_length=1, max_length=500)


@app.post('/api/v1/mounts/{mid}/restore')
def mount_restore(mid: str, b: FileRestoreIn, request: Request, u: auth.User = OPERATOR):
    sid = filerestore.submit_to_vm(mid, b.volume, b.paths, b.target_vm, b.destination, b.mode, b.guest_user,
                                   b.guest_password, u.name)
    db.audit(u.name, ip_of(request), 'fichiers.restaurer.demande', mid, {'session': sid, 'chemins': b.paths[:50]})
    return {'session': sid}


@app.get('/api/v1/search')
def search(q: str, vm: str | None = None, mtime_from: int | None = None, mtime_to: int | None = None,
           size_min: int | None = None, size_max: int | None = None, point_from: int | None = None,
           point_to: int | None = None, kind: str | None = None, limit: int = Query(200, le=1000),
           _: auth.User = READER):
    return fileindex.search(q, vm, mtime_from, mtime_to, size_min, size_max, point_from, point_to, kind, limit)


@app.post('/api/v1/points/{pid}/reindex')
def point_reindex(pid: str, u: auth.User = OPERATOR):
    p = _point(pid)
    n = partages.indexer(pid) if p['vm_uuid'].startswith('share-') else fileindex.index_point(pid)
    db.audit(u.name, '-', 'point.indexer', pid, {'entrees': n})
    return {'files': n}


# ============================================================================================== partages de fichiers
class ShareIn(BaseModel):
    name: str | None = Field(None, max_length=64)
    protocol: str | None = None
    server: str | None = Field(None, max_length=253)
    path: str | None = Field(None, max_length=1000)
    version: str | None = None
    username: str | None = Field(None, max_length=104)
    domain: str | None = Field(None, max_length=255)
    password: str | None = Field(None, max_length=500)
    include: list[str] | None = Field(None, max_length=100)
    exclude: list[str] | None = Field(None, max_length=100)
    consistency: str | None = None
    sla_id: str | None = None
    options: str | None = Field(None, max_length=300)


def _share_err(fn, *a):
    try:
        return fn(*a)
    except partages.ShareError as e:
        raise HTTPException(400, str(e))


@app.get('/api/v1/shares')
def shares_list(_: auth.User = READER):
    return partages.liste()


@app.post('/api/v1/shares')
def share_add(b: ShareIn, u: auth.User = ADMIN):
    return _share_err(partages.creer, b.model_dump(), u.name)


@app.get('/api/v1/shares/{sid}')
def share_get(sid: str, _: auth.User = READER):
    return _share_err(lambda: partages.public(partages.get(sid)))


@app.put('/api/v1/shares/{sid}')
def share_update(sid: str, b: ShareIn, u: auth.User = ADMIN):
    return _share_err(partages.modifier, sid, b.model_dump(), u.name)


@app.delete('/api/v1/shares/{sid}')
def share_delete(sid: str, u: auth.User = ADMIN):
    _share_err(partages.supprimer, sid, u.name)
    return {'ok': True}


@app.post('/api/v1/shares/{sid}/test')
def share_test(sid: str, u: auth.User = OPERATOR):
    try:
        out = partages.tester(sid)
    except (partages.ShareError, OSError, subprocess.SubprocessError) as e:
        out = {'ok': False, 'error': str(e)}
    db.audit(u.name, '-', 'share.test', sid, {'ok': out['ok']}, result='ok' if out['ok'] else 'échec')
    return out


@app.post('/api/v1/shares/{sid}/backup')
def share_backup(sid: str, request: Request, u: auth.User = OPERATOR):
    r = _share_err(partages.get, sid)
    s = _share_err(partages.submit_backup, sid, u.name, 'manuel')
    db.audit(u.name, ip_of(request), 'share.backup', r['name'], {'session': s})
    return {'session': s}


@app.get('/api/v1/shares/points/{pid}/ls')
def share_ls(pid: str, path: str = '', _: auth.User = OPERATOR):
    try:
        return partages.parcourir(pid, path)
    except (partages.ShareError, engine.EngineError) as e:
        raise HTTPException(400, str(e))


class ShareRestoreIn(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=1000)   # vide : partage complet
    target: str = 'origine'                                            # origine | autre
    share_id: str | None = None
    destination: str = Field('', max_length=1000)
    overwrite: bool = False
    totp: str | None = None


@app.post('/api/v1/shares/points/{pid}/restore')
def share_restore(pid: str, b: ShareRestoreIn, request: Request, u: auth.User = OPERATOR):
    if not b.paths or b.overwrite:
        auth.require_reauth(u, b.totp)       # partage complet ou écrasement : ré-authentification
    s = _share_err(partages.submit_restore, pid, b.paths, b.target, b.share_id, b.destination, b.overwrite, u.name)
    db.audit(u.name, ip_of(request), 'share.restore.demande', pid,
             {'paths': b.paths[:20], 'target': b.target, 'share': b.share_id, 'overwrite': b.overwrite, 'session': s})
    return {'session': s}


class ShareDownloadIn(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=1000)


@app.post('/api/v1/shares/points/{pid}/download')
def share_download(pid: str, b: ShareDownloadIn, u: auth.User = OPERATOR):
    tok = _share_err(partages.creer_lien, pid, b.paths, u.name)
    return {'url': f'/dl/partage/{tok}', 'expires_in': partages.LIEN_TTL}


@app.get('/dl/partage/{tok}')
def share_dl(tok: str):
    from starlette.background import BackgroundTask
    import shutil
    try:
        f, nom, mime, tmp = partages.preparer(tok)
    except (partages.ShareError, engine.EngineError) as e:
        raise HTTPException(404, str(e))
    return FileResponse(f, media_type=mime, filename=nom,
                        background=BackgroundTask(shutil.rmtree, tmp, ignore_errors=True))


# ============================================================================================== sessions, alertes
@app.get('/api/v1/sessions')
def sessions(kind: str | None = None, state: str | None = None, limit: int = Query(200, le=2000),
             _: auth.User = READER):
    where, args = [], []
    if kind:
        where.append('kind=?')
        args.append(kind)
    if state:
        where.append('state=?')
        args.append(state)
    w = ('WHERE ' + ' AND '.join(where)) if where else ''
    return db.q(f'SELECT id, kind, target, target_name, actor, state, progress, created, started, ended, error, '
                f'result FROM session {w} ORDER BY created DESC LIMIT ?', args + [limit])


@app.get('/api/v1/sessions/{sid}')
def session_get(sid: str, _: auth.User = READER):
    s = db.one('SELECT * FROM session WHERE id=?', (sid,))
    if not s:
        raise HTTPException(404, 'session inconnue')
    s['params'] = {k: v for k, v in json.loads(s['params']).items() if k != 'guest_password'}
    s['result'] = json.loads(s['result'] or '{}')
    return s


@app.post('/api/v1/sessions/{sid}/cancel')
def session_cancel(sid: str, request: Request, u: auth.User = OPERATOR):
    ok = jobs.cancel(sid)
    db.audit(u.name, ip_of(request), 'session.annuler', sid, result='ok' if ok else 'sans effet')
    return {'ok': ok}


@app.get('/api/v1/alerts')
def alerts(all: bool = False, _: auth.User = READER):
    return db.q('SELECT * FROM alert ' + ('' if all else 'WHERE acked=0 ') + 'ORDER BY ts DESC LIMIT 500')


@app.post('/api/v1/alerts/{aid}/ack')
def alert_ack(aid: int, u: auth.User = OPERATOR):
    db.x('UPDATE alert SET acked=1 WHERE id=?', (aid,))
    db.audit(u.name, '-', 'alerte.acquitter', str(aid))
    return {'ok': True}


@app.get('/api/v1/audit')
def audit_list(limit: int = Query(500, le=5000), _: auth.User = READER):
    return db.q('SELECT * FROM audit ORDER BY id DESC LIMIT ?', (limit,))


@app.get('/api/v1/audit/verify')
def audit_verify(_: auth.User = READER):
    return db.audit_verify()


# ============================================================================================== SLA
class SlaIn(BaseModel):
    name: str
    frequency_hours: int = 24
    retention_points: int = 14
    retention_days: int = 0
    repository_id: str
    window_start: str | None = None
    verify_every_days: int = 1
    test_network: str | None = None
    quiesce: bool = True
    index_files: bool = True
    enabled: bool = True


@app.get('/api/v1/slas')
def slas(_: auth.User = READER):
    out = []
    for s in db.q('SELECT * FROM sla ORDER BY name'):
        s['assignments'] = db.q('SELECT * FROM sla_assignment WHERE sla_id=?', (s['id'],))
        s['vms'] = db.one('SELECT COUNT(*) n FROM vm WHERE sla_id=?', (s['id'],))['n']
        out.append(s)
    return out


@app.post('/api/v1/slas')
def sla_create(b: SlaIn, u: auth.User = ADMIN):
    return {'id': sla.create(b.model_dump(), u.name)}


@app.put('/api/v1/slas/{sid}')
def sla_update(sid: str, b: SlaIn, u: auth.User = ADMIN):
    sla.update(sid, b.model_dump(), u.name)
    return {'ok': True}


@app.delete('/api/v1/slas/{sid}')
def sla_delete(sid: str, u: auth.User = ADMIN):
    sla.delete(sid, u.name)
    return {'ok': True}


class AssignIn(BaseModel):
    sla_id: str | None
    vcenter_id: str
    kind: str
    ref: str
    label: str = ''


@app.post('/api/v1/assignments')
def assign(b: AssignIn, u: auth.User = OPERATOR):
    if not db.one('SELECT 1 FROM vcenter WHERE id=?', (b.vcenter_id,)):
        raise HTTPException(404, 'vCenter inconnu')
    sla.assign(b.sla_id, b.vcenter_id, b.kind, b.ref, b.label or b.ref, u.name)
    vc = db.one('SELECT * FROM vcenter WHERE id=?', (b.vcenter_id,))
    r = sla.sync(vc)
    return {'ok': True, 'sync': r}


@app.get('/api/v1/assignments')
def assignments(_: auth.User = READER):
    return db.q('SELECT a.*, s.name AS sla_name FROM sla_assignment a JOIN sla s ON s.id = a.sla_id ORDER BY label')


# ============================================================================================== vCenter
class VcIn(BaseModel):
    host: str = Field(pattern=r'^[A-Za-z0-9.:-]{1,253}$')
    username: str = Field(max_length=200)
    password: str = Field(max_length=500)
    thumbprint: str = Field(pattern=r'^([0-9A-Fa-f]{2}:){31}[0-9A-Fa-f]{2}$')
    scope: list[str] = Field(default_factory=list, max_length=100)


@app.get('/api/v1/vcenters/probe')
def vc_probe(host: str, _: auth.User = ADMIN):
    if not re.fullmatch(r'^[A-Za-z0-9.:-]{1,253}$', host):
        raise HTTPException(400, 'adresse invalide')
    try:
        fp, pem = vsphere.fetch_thumbprint(host)
    except OSError as e:
        raise HTTPException(400, f'{host} injoignable : {e}')
    return {'thumbprint': fp, 'pem': pem}


@app.get('/api/v1/vcenters')
def vcenters(_: auth.User = READER):
    out = []
    for v in db.q('SELECT * FROM vcenter ORDER BY host'):
        v['scope'] = json.loads(v['scope'] or '[]')
        v['vms'] = db.one('SELECT COUNT(*) n FROM vm WHERE vcenter_id=?', (v['id'],))['n']
        out.append(v)
    return out


@app.post('/api/v1/vcenters')
def vc_add(b: VcIn, u: auth.User = ADMIN):
    if db.one('SELECT 1 FROM vcenter WHERE host=?', (b.host,)):
        raise HTTPException(409, 'vCenter déjà enregistré')
    vid = db.new_id('v')
    tp = b.thumbprint.upper()
    db.write_secret(f'vcenter-{vid}', b.password)
    vc = {'id': vid, 'host': b.host, 'username': b.username, 'thumbprint': tp, 'scope': json.dumps(b.scope)}
    try:
        c = vsphere.Conn(vc)
        try:
            iu = c.content.about.instanceUuid
            dcs = {dc.name for dc in c.view(vsphere.vim.Datacenter)}
        finally:
            c.close()
    except vsphere.VsphereError as e:
        db.delete_secret(f'vcenter-{vid}')
        raise HTTPException(400, str(e))
    unknown = set(b.scope) - dcs
    if unknown:
        db.delete_secret(f'vcenter-{vid}')
        raise HTTPException(400, f'centre(s) de données inconnu(s) : {", ".join(sorted(unknown))}')
    db.x('INSERT INTO vcenter(id, host, username, thumbprint, instance_uuid, scope, created) VALUES(?,?,?,?,?,?,?)',
         (vid, b.host, b.username, tp, iu, json.dumps(b.scope), int(time.time())))
    db.audit(u.name, '-', 'vcenter.ajouter', b.host, {'compte': b.username, 'perimetre': b.scope})
    vc = db.one('SELECT * FROM vcenter WHERE id=?', (vid,))
    return {'id': vid, 'sync': sla.sync(vc)}


class VcScopeIn(BaseModel):
    scope: list[str] = Field(default_factory=list, max_length=100)


@app.put('/api/v1/vcenters/{vid}/scope')
def vc_scope(vid: str, b: VcScopeIn, u: auth.User = ADMIN):
    vc = db.one('SELECT * FROM vcenter WHERE id=?', (vid,))
    if not vc:
        raise HTTPException(404, 'vCenter inconnu')
    db.x('UPDATE vcenter SET scope=? WHERE id=?', (json.dumps(b.scope), vid))
    db.audit(u.name, '-', 'vcenter.perimetre', vc['host'], {'perimetre': b.scope})
    return {'sync': sla.sync(db.one('SELECT * FROM vcenter WHERE id=?', (vid,)))}


@app.delete('/api/v1/vcenters/{vid}')
def vc_delete(vid: str, u: auth.User = ADMIN):
    vc = db.one('SELECT * FROM vcenter WHERE id=?', (vid,))
    if not vc:
        raise HTTPException(404, 'vCenter inconnu')
    db.x('DELETE FROM sla_assignment WHERE vcenter_id=?', (vid,))
    db.x('DELETE FROM vm WHERE vcenter_id=?', (vid,))
    db.x('DELETE FROM vcenter WHERE id=?', (vid,))
    db.delete_secret(f'vcenter-{vid}')
    db.audit(u.name, '-', 'vcenter.retirer', vc['host'])
    return {'ok': True}


@app.post('/api/v1/vcenters/{vid}/sync')
def vc_sync(vid: str, _: auth.User = OPERATOR):
    vc = db.one('SELECT * FROM vcenter WHERE id=?', (vid,))
    if not vc:
        raise HTTPException(404, 'vCenter inconnu')
    return sla.sync(vc)


def _with_vc(vid: str, fn):
    vc = db.one('SELECT * FROM vcenter WHERE id=?', (vid,))
    if not vc:
        raise HTTPException(404, 'vCenter inconnu')
    c = vsphere.Conn(vc)
    try:
        return fn(c, vc)
    finally:
        c.close()


@app.get('/api/v1/vcenters/{vid}/folders')
def vc_folders(vid: str, _: auth.User = READER):
    def f(c, vc):
        scope = set(json.loads(vc['scope'] or '[]'))
        return [x for x in c.folders() if not scope or x['path'].split('/')[0] in scope]
    return _with_vc(vid, f)


@app.get('/api/v1/vcenters/{vid}/tags')
def vc_tags(vid: str, _: auth.User = READER):
    return _with_vc(vid, lambda c, vc: c.tags())


@app.get('/api/v1/vcenters/{vid}/hosts')
def vc_hosts(vid: str, _: auth.User = READER):
    def f(c, vc):
        scope = set(json.loads(vc['scope'] or '[]'))
        out = []
        for dc in c.view(vsphere.vim.Datacenter):
            if scope and dc.name not in scope:
                continue
            for h in c.view(vsphere.vim.HostSystem, dc.hostFolder):
                if h.runtime.connectionState != 'connected':
                    continue
                out.append({'name': h.name, 'datacenter': dc.name,
                            'datastores': [{'name': d.name, 'free': d.summary.freeSpace,
                                            'capacity': d.summary.capacity} for d in h.datastore
                                           if d.summary.accessible],
                            'networks': sorted({n.name for n in h.network})})
        return out
    return _with_vc(vid, f)


# ============================================================================================== dépôts
class RepoIn(BaseModel):
    name: str
    server: str
    export: str
    passphrase: str | None = None
    options: str = ''


@app.get('/api/v1/repositories')
def repositories(_: auth.User = READER):
    return repos.all_repos()


@app.post('/api/v1/repositories')
def repo_add(b: RepoIn, u: auth.User = ADMIN):
    try:
        return repos.create(b.name, b.server, b.export, b.passphrase, b.options, u.name)
    except (repos.RepoError, engine.EngineError) as e:
        raise HTTPException(400, str(e))


@app.post('/api/v1/repositories/{rid}/check')
def repo_check(rid: str, read_data: bool = False, u: auth.User = OPERATOR):
    r = repos.get(rid)
    repos.mount(r)
    args = ['check'] + (['--read-data'] if read_data else [])
    try:
        out = engine.run(r, args)
        ok = True
    except engine.EngineError as e:
        out, ok = {'error': str(e)}, False
    db.audit(u.name, '-', 'depot.verifier', r['name'], {'lecture': read_data}, result='ok' if ok else 'incohérent')
    return {'ok': ok, 'result': out}


@app.post('/api/v1/repositories/{rid}/key')
def repo_key(rid: str, b: ReauthIn, u: auth.User = ADMIN):
    """Clé brute du dépôt (outil de restauration autonome) ; ré-authentification exigée, audité."""
    auth.require_reauth(u, b.totp)
    r = repos.get(rid)
    from .backup import _tmpfile
    out = _tmpfile('')
    try:
        os.unlink(out)
        engine.run(r, ['repo', 'export-key', '--out', out])
        key = open(out).read()
    finally:
        if os.path.exists(out):
            os.unlink(out)
    db.audit(u.name, '-', 'depot.exporter_cle', r['name'])
    return Response(key, media_type='application/octet-stream',
                    headers={'Content-Disposition': f'attachment; filename="kastel-{r["name"]}.key"'})


# ============================================================================================== comptes, jetons
class UserIn(BaseModel):
    username: str = Field(pattern=auth.USER_RE)
    password: str = Field(min_length=12, max_length=200)
    role: str = Field(pattern=r'^(admin|operator|reader)$')


@app.get('/api/v1/users')
@app.get('/api/v1/access/local')
def users(_: auth.User = ADMIN):
    return [{**r, 'totp': not auth.sans_totp(r['username'])} for r in
            db.q('SELECT username, role, created, last_login, disabled FROM local_user ORDER BY username')]


@app.post('/api/v1/users')
@app.post('/api/v1/access/local')
def user_add(b: UserIn, request: Request, u: auth.User = ADMIN):
    if db.one('SELECT 1 FROM local_user WHERE username=?', (b.username,)):
        raise HTTPException(409, 'compte existant')
    db.x('INSERT INTO local_user(username, pw_hash, role, created) VALUES(?,?,?,?)',
         (b.username, auth.hash_password(b.password), b.role, int(time.time())))
    sec = auth.totp_new()
    db.write_secret(f'totp-{b.username}', sec)
    db.audit(u.name, ip_of(request), 'compte.creer', b.username, {'role': b.role})
    uri = auth.otpauth_uri(sec, b.username, request.url.hostname or 'kastel')
    return {'secret': sec, 'uri': uri, 'qr_svg': auth.qr_svg(uri)}


@app.delete('/api/v1/users/{name}')
@app.delete('/api/v1/access/local/{name}')
def user_del(name: str, request: Request, u: auth.User = ADMIN):
    if name == u.name:
        raise HTTPException(400, 'impossible de supprimer son propre compte')
    if db.one("SELECT role FROM local_user WHERE username=?", (name,)) == {'role': 'admin'} and \
            db.one("SELECT COUNT(*) n FROM local_user WHERE role='admin' AND disabled=0")['n'] <= 1:
        raise HTTPException(400, 'dernier compte administrateur')
    db.x('DELETE FROM local_user WHERE username=?', (name,))
    db.delete_secret(f'totp-{name}')
    db.x('DELETE FROM setting WHERE k=?', (f'totp-off:{name}',))
    db.audit(u.name, ip_of(request), 'compte.supprimer', name)
    return {'ok': True}


class TokenIn(BaseModel):
    name: str = Field(pattern=r'^[A-Za-z0-9 _.-]{1,64}$')
    role: str = Field(pattern=r'^(admin|operator|reader)$')
    days: int = Field(90, ge=1, le=730)


@app.get('/api/v1/tokens')
@app.get('/api/v1/access/tokens')
def tokens(_: auth.User = ADMIN):
    return db.q('SELECT id, name, role, created, expires, actor, last_used FROM api_token ORDER BY created DESC')


@app.post('/api/v1/tokens')
@app.post('/api/v1/access/tokens')
def token_add(b: TokenIn, u: auth.User = ADMIN):
    tok = auth.token_create(b.name, b.role, b.days, u.name)
    db.audit(u.name, '-', 'jeton.creer', b.name, {'role': b.role, 'jours': b.days})
    return {'token': tok}


@app.delete('/api/v1/tokens/{tid}')
@app.delete('/api/v1/access/tokens/{tid}')
def token_del(tid: str, u: auth.User = ADMIN):
    db.x('DELETE FROM api_token WHERE id=?', (tid,))
    db.audit(u.name, '-', 'jeton.supprimer', tid)
    return {'ok': True}


# ============================================================================================== réglages
class OidcIn(BaseModel):
    enabled: bool
    issuer: str = Field('', max_length=300)
    client_id: str = Field('kastel', max_length=200)
    client_secret: str | None = Field(None, max_length=500)
    groups_claim: str = 'groups'
    username_claim: str = 'preferred_username'
    scopes: str = 'openid profile email'
    roles: dict[str, list[str]] = Field(default_factory=dict)
    public_url: str = ''


@app.get('/api/v1/settings')
def settings(_: auth.User = ADMIN):
    cfg = auth.oidc_cfg()
    return {'oidc': cfg, 'oidc_secret_set': bool(db.read_secret('oidc-client-secret')),
            'syslog': db.get_setting('syslog', None), 'tag_sync': db.get_setting('tag_sync', True)}


@app.put('/api/v1/settings/oidc')
@app.put('/api/v1/access/oidc')
def settings_oidc(b: OidcIn, u: auth.User = ADMIN):
    if b.issuer and not re.fullmatch(r'^https://[A-Za-z0-9.:-]+(/[A-Za-z0-9._~%/-]*)?$', b.issuer):
        raise HTTPException(400, 'émetteur : URL https attendue')
    if b.public_url and not re.fullmatch(r'^https://[A-Za-z0-9.:\[\]-]+$', b.public_url):
        raise HTTPException(400, 'URL publique : https://nom[:port]')
    d = b.model_dump(exclude={'client_secret'})
    d['roles'] = {k: [g for g in v if re.fullmatch(r'^[A-Za-z0-9 _./-]{1,128}$', g)]
                  for k, v in b.roles.items() if k in auth.ROLES}
    db.set_setting('oidc', d)
    if b.client_secret:
        db.write_secret('oidc-client-secret', b.client_secret)
    db.audit(u.name, '-', 'reglages.oidc', b.issuer, {'actif': b.enabled})
    return {'ok': True}


class SyslogIn(BaseModel):
    host: str = Field('', pattern=r'^[A-Za-z0-9.:-]{0,253}$')
    port: int = Field(514, ge=1, le=65535)
    protocol: str = Field('udp', pattern=r'^(udp|tcp)$')


@app.put('/api/v1/settings/syslog')
def settings_syslog(b: SyslogIn, u: auth.User = ADMIN):
    db.set_setting('syslog', b.model_dump() if b.host else None)
    syslogout.invalidate()
    db.audit(u.name, '-', 'reglages.syslog', b.host or '-')
    return {'ok': True}


class TagSyncIn(BaseModel):
    enabled: bool


@app.put('/api/v1/settings/tag-sync')
def settings_tags(b: TagSyncIn, u: auth.User = ADMIN):
    db.set_setting('tag_sync', b.enabled)
    db.audit(u.name, '-', 'reglages.etiquettes', str(b.enabled))
    return {'ok': True}


# ============================================================================================== système
@app.get('/api/v1/system')
def system(_: auth.User = READER):
    from . import about, systeme
    return {**systeme.info(), 'engine': about.engine_version()}


@app.post('/api/v1/system/update')
async def system_update(request: Request, filename: str = Query(max_length=100), u: auth.User = ADMIN):
    """Corps de la requête = le fichier .kastel brut (application/octet-stream) ; ?filename=kastel-<v>.kastel."""
    if db.one("SELECT 1 FROM session WHERE state IN ('en cours', 'en attente')"):
        raise HTTPException(409, 'sessions en cours : mise à jour refusée (le service redémarre)')
    data = await request.body()
    try:
        dem = maj.deposer(data, os.path.basename(filename))
    except maj.ErreurMaj as e:
        raise HTTPException(400, str(e))
    db.audit(u.name, '-', 'systeme.mettre_a_jour', dem['version'], {'sha256': dem['sha256']})
    return dem


# ============================================================================================== mon compte
class PasswordIn(BaseModel):
    current: str = Field(max_length=200)
    new: str = Field(max_length=200)


class CodeIn(BaseModel):
    code: str = Field(max_length=10)


def _compte_local(u: auth.User) -> dict:
    if u.source != 'local':
        raise HTTPException(400, 'réservé aux comptes locaux (le mot de passe d\'un compte OIDC ou AD se change dans '
                                 'l\'annuaire)')
    r = db.one('SELECT * FROM local_user WHERE username=? AND disabled=0', (u.name,))
    if not r:
        raise HTTPException(401, 'compte local supprimé ou désactivé')
    return r


@app.post('/api/v1/me/password')
def me_password(b: PasswordIn, request: Request, u: auth.User = READER):
    r = _compte_local(u)
    auth.throttle(ip_of(request))
    if not auth.check_password(b.current, r['pw_hash']):
        auth.fail(ip_of(request))
        raise HTTPException(400, 'Mot de passe actuel incorrect.')
    if len(b.new) < 12:
        raise HTTPException(400, MSG_MDP_COURT)
    db.x('UPDATE local_user SET pw_hash=? WHERE username=?', (auth.hash_password(b.new), u.name))
    db.audit(u.name, ip_of(request), 'account.password', u.name)
    if u.role == 'admin':
        _console(b.new, qui=u.name, ip=ip_of(request))
    return {'ok': True}


@app.post('/api/v1/me/totp/start')
def me_totp_start(request: Request, u: auth.User = READER):
    _compte_local(u)
    if not auth.sans_totp(u.name) and db.read_secret(f'totp-{u.name}'):
        raise HTTPException(409, 'double authentification déjà active')
    sec = auth.totp_new()
    db.write_secret(f'totp-attente-{u.name}', sec)
    return _qr(sec, u.name, request)


@app.post('/api/v1/me/totp/enable')
def me_totp_enable(b: CodeIn, request: Request, u: auth.User = READER):
    _compte_local(u)
    sec = db.read_secret(f'totp-attente-{u.name}')
    if not sec:
        raise HTTPException(400, MSG_ENROL_EXPIRE)
    if not auth.totp_check(sec, b.code, u.name):
        auth.fail(ip_of(request))
        raise HTTPException(400, auth.MSG_TOTP_FAUX)
    db.write_secret(f'totp-{u.name}', sec)
    db.delete_secret(f'totp-attente-{u.name}')
    auth.marquer_sans_totp(u.name, False)
    db.audit(u.name, ip_of(request), 'account.totp', u.name, {'actif': True})
    return {'ok': True, 'totp': True}


@app.post('/api/v1/me/totp/disable')
def me_totp_disable(b: CodeIn, request: Request, u: auth.User = READER):
    _compte_local(u)
    sec = db.read_secret(f'totp-{u.name}')
    if auth.sans_totp(u.name) or not sec:
        raise HTTPException(409, 'double authentification déjà inactive')
    if not auth.totp_check(sec, b.code, u.name):
        auth.fail(ip_of(request))
        raise HTTPException(400, auth.MSG_TOTP_FAUX)
    auth.marquer_sans_totp(u.name, True)
    db.audit(u.name, ip_of(request), 'account.totp', u.name, {'actif': False})
    return {'ok': True, 'totp': False}


# ============================================================================================== accès & sécurité
@app.get('/api/v1/access')
def access_get(_: auth.User = ADMIN):
    from . import ad, systeme
    cfg = auth.oidc_cfg()
    return {'methods': {'oidc': bool(cfg['enabled'] and cfg['issuer']), 'ad': ad.enabled(), 'local': True},
            'oidc': cfg, 'oidc_secret_set': bool(db.read_secret('oidc-client-secret')), 'ad': ad.public(),
            'local': users(_), 'tokens': tokens(_), 'ssh': systeme.cles_ssh()}


class AdIn(BaseModel):
    enabled: bool | None = None
    servers: list[str] | None = None
    starttls: bool | None = None
    verify_tls: bool | None = None
    ca_pem: str | None = Field(None, max_length=20000)
    base_dn: str | None = Field(None, max_length=500)
    bind_dn: str | None = Field(None, max_length=500)
    bind_password: str | None = Field(None, max_length=500)
    user_attr: str | None = None
    roles: dict[str, list[str]] | None = None


class AdTestIn(BaseModel):
    username: str | None = Field(None, max_length=256)
    password: str | None = Field(None, max_length=500)


@app.put('/api/v1/access/ad')
def access_ad(b: AdIn, u: auth.User = ADMIN):
    from . import ad
    c = ad.save(b.model_dump())
    db.audit(u.name, '-', 'access.ad', ','.join(c['servers']) or '-', {'actif': c['enabled'], 'base': c['base_dn']})
    return {'ok': True, 'ad': ad.public()}


@app.post('/api/v1/access/ad/test')
def access_ad_test(b: AdTestIn, u: auth.User = ADMIN):
    from . import ad
    r = ad.test(b.username, b.password)
    db.audit(u.name, '-', 'access.ad.test', b.username or '-', {'role': r.get('role')})
    return r


@app.post('/api/v1/access/oidc/test')
def access_oidc_test(_: auth.User = ADMIN):
    cfg = auth.oidc_cfg()
    if not cfg['issuer']:
        raise HTTPException(400, 'émetteur OIDC non renseigné')
    m = auth.discovery(cfg)
    return {'ok': True, 'issuer': m.get('issuer'), 'authorization_endpoint': m.get('authorization_endpoint')}


@app.post('/api/v1/access/local/{name}/totp')
def access_local_totp(name: str, request: Request, u: auth.User = ADMIN):
    """Réinitialise le TOTP d'un compte local : nouveau secret, affiché une fois (QR code)."""
    if not db.one('SELECT 1 FROM local_user WHERE username=?', (name,)):
        raise HTTPException(404, 'compte inconnu')
    sec = auth.totp_new()
    db.write_secret(f'totp-{name}', sec)
    auth.marquer_sans_totp(name, False)
    db.audit(u.name, ip_of(request), 'account.totp.reset', name)
    return _qr(sec, name, request)


# ============================================================================================== alertes (e-mail)
class AlertsMailIn(BaseModel):
    enabled: bool | None = None
    provider: str | None = None
    host: str | None = Field(None, max_length=253)
    port: int | None = None
    security: str | None = None
    username: str | None = Field(None, max_length=320)
    password: str | None = Field(None, max_length=500)
    sender: str | None = Field(None, max_length=320)
    recipients: list[str] | None = None
    min_level: str | None = None


class AlertsTestIn(BaseModel):
    to: str | None = Field(None, max_length=320)


@app.get('/api/v1/alerts/email')
def alerts_email(_: auth.User = ADMIN):
    from . import alertes
    return alertes.public()


@app.put('/api/v1/alerts')
@app.put('/api/v1/alerts/email')
def alerts_email_set(b: AlertsMailIn, u: auth.User = ADMIN):
    from . import alertes
    c = alertes.save(b.model_dump())
    db.audit(u.name, '-', 'config.alerts', c['host'] or '-', {'actif': c['enabled'], 'destinataires': c['recipients']})
    return {'ok': True, 'email': alertes.public()}


@app.post('/api/v1/alerts/test')
def alerts_test(b: AlertsTestIn, u: auth.User = ADMIN):
    from . import alertes
    try:
        r = alertes.test(b.to)
    except RuntimeError as e:
        db.audit(u.name, '-', 'alerts.test', b.to or '-', result='échec')
        raise HTTPException(502, str(e))
    db.audit(u.name, '-', 'alerts.test', ','.join(r['recipients']))
    return r


# ============================================================================================== journaux
@app.get('/api/v1/logs/syslog')
def logs_syslog(_: auth.User = ADMIN):
    return db.get_setting('syslog', None) or {'host': '', 'port': 514, 'protocol': 'udp'}


@app.put('/api/v1/logs/syslog')
def logs_syslog_set(b: SyslogIn, u: auth.User = ADMIN):
    return settings_syslog(b, u)


@app.post('/api/v1/logs/syslog/test')
def logs_syslog_test(u: auth.User = ADMIN):
    from . import systeme
    return systeme.syslog_essai(u.name)


@app.get('/api/v1/logs/bundle')
def logs_bundle(u: auth.User = ADMIN):
    from . import systeme
    data, nom = systeme.paquet_support()
    db.audit(u.name, '-', 'logs.bundle', nom)
    return Response(data, media_type='application/gzip', headers={'Content-Disposition': f'attachment; filename="{nom}"'})


# ============================================================================================== système (suite)
class HostIn(BaseModel):
    hostname: str | None = Field(None, max_length=63)
    timezone: str | None = Field(None, max_length=64)
    ntp: list[str] | None = None


class NetworkIn(BaseModel):
    mode: str = 'dhcp'
    address: str | None = Field(None, max_length=43)
    gateway: str | None = Field(None, max_length=39)
    dns: list[str] = Field(default_factory=list)
    domain: str | None = Field(None, max_length=200)


class TlsIn(BaseModel):
    certificate: str = Field(max_length=100000)
    key: str = Field(max_length=20000)


class PowerIn(BaseModel):
    action: str
    totp: str | None = None


@app.put('/api/v1/system/host')
def system_host(b: HostIn, u: auth.User = ADMIN):
    from . import systeme
    return systeme.poser_machine(b.hostname, b.timezone, b.ntp, u.name)


@app.put('/api/v1/system/network')
def system_network(b: NetworkIn, u: auth.User = ADMIN):
    from . import systeme
    return systeme.poser_reseau(b.model_dump(), u.name)


@app.get('/api/v1/system/tls')
def system_tls(_: auth.User = READER):
    from . import systeme
    return systeme.certificat()


@app.put('/api/v1/system/tls')
def system_tls_set(b: TlsIn, u: auth.User = ADMIN):
    from . import systeme
    return systeme.importer_certificat(b.certificate, b.key, u.name)


@app.post('/api/v1/system/tls/selfsigned')
def system_tls_selfsigned(u: auth.User = ADMIN):
    from . import systeme
    return systeme.regenerer_certificat(u.name)


@app.post('/api/v1/system/power')
def system_power(b: PowerIn, u: auth.User = ADMIN):
    from . import systeme
    auth.require_reauth(u, b.totp)
    return systeme.alimentation(b.action, u.name)


# ============================================================================================== mises à jour
@app.get('/api/v1/updates')
def updates(_: auth.User = READER):
    from . import about
    return {'version': __version__, 'engine': about.engine_version(), 'update': maj.etat(),
            'sources': ['file'], 'releases': about.SOURCE_DEFAUT + '/releases'}


@app.post('/api/v1/updates/check')
def updates_check(_: auth.User = READER):
    """Dernière version publiée (releases GitHub publiques) ; l'appliance sans accès Internet le dit, sans erreur."""
    import json as _json
    import urllib.request
    from . import about
    m = re.match(r'^https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/?$', about.SOURCE_DEFAUT)
    try:
        req = urllib.request.Request(f'https://api.github.com/repos/{m.group(1)}/releases/latest',
                                     headers={'Accept': 'application/vnd.github+json', 'User-Agent': 'kastel'})
        with urllib.request.urlopen(req, timeout=6) as r:
            tag = str(_json.load(r).get('tag_name') or '').lstrip('v')
    except (OSError, ValueError) as e:
        return {'latest': None, 'error': f'releases injoignables : {e}'}
    cle = lambda v: [int(x) if x.isdigit() else 0 for x in re.split(r'[.-]', v)[:3]]  # noqa: E731
    return {'latest': tag, 'newer': bool(tag) and cle(tag) > cle(__version__), 'current': __version__}


@app.post('/api/v1/updates/upload')
async def updates_upload(request: Request, filename: str = Query(max_length=100), u: auth.User = ADMIN):
    return await system_update(request, filename, u)


# ============================================================================================== modules
# (routeurs des modules : fichier de configuration, plugin du vSphere Client)
# routeurs-modules
from . import configfile  # noqa: E402
app.include_router(configfile.router)
from . import plugin  # noqa: E402
app.include_router(plugin.router)
from . import ports  # noqa: E402


@app.get('/api/v1/ports')
def ports_get(_: auth.User = READER):
    """Flux réseau, ports à l'écoute, règles de pare-feu et schémas de déploiement (page « Ports »)."""
    return ports.public()
from . import about  # noqa: E402
app.include_router(about.router)


# ============================================================================================== interface
if os.path.isdir(STATIC):
    app.mount('/static', StaticFiles(directory=STATIC), name='static')


@app.get('/', response_class=HTMLResponse)
def index():
    p = os.path.join(STATIC, 'index.html')
    if not os.path.exists(p):
        raise HTTPException(404, 'interface absente')
    return FileResponse(p, headers={'Cache-Control': 'no-cache'})
