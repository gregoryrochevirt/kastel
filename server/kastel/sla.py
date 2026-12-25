"""SLA déclaratifs : fréquence, rétention, dépôt cible, test de restaurabilité ; affectés à une VM, un dossier (ou
un centre de données) ou une étiquette vCenter. Les nouvelles VM héritent du SLA sans action.

Résolution, par VM : affectation directe > étiquette > dossier le plus proche (puis ses parents, jusqu'au centre de
données). L'état est reflété dans vCenter par l'étiquette de la catégorie « kastel-sla » (une par VM), visible dans
le vSphere Client et le plugin kastel."""
from __future__ import annotations

import json
import re
import time

from pyVmomi import vim

from . import db, vsphere

NOM = re.compile(r'^[A-Za-z0-9][A-Za-z0-9 _.-]{0,62}$')


class SlaError(ValueError):
    pass


def validate(d: dict) -> dict:
    out = {}
    if not NOM.fullmatch(d.get('name') or ''):
        raise SlaError('nom : lettres, chiffres, espace, . _ - (63 caractères)')
    out['name'] = d['name']
    for k, lo, hi in (('frequency_hours', 1, 24 * 31), ('retention_points', 1, 10000), ('retention_days', 0, 3650),
                      ('verify_every_days', 0, 365)):
        try:
            v = int(d.get(k, {'frequency_hours': 24, 'retention_points': 14, 'retention_days': 0,
                              'verify_every_days': 1}[k]))
        except (TypeError, ValueError):
            raise SlaError(f'{k} : entier attendu') from None
        if not lo <= v <= hi:
            raise SlaError(f'{k} : entre {lo} et {hi}')
        out[k] = v
    if not db.one('SELECT 1 FROM repository WHERE id=?', (d.get('repository_id'),)):
        raise SlaError('dépôt cible inconnu')
    out['repository_id'] = d['repository_id']
    w = d.get('window_start') or None
    if w and not re.fullmatch(r'^([01]\d|2[0-3]):[0-5]\d$', w):
        raise SlaError('début de fenêtre : HH:MM')
    out['window_start'] = w
    tn = d.get('test_network') or None
    if tn and not re.fullmatch(r'^[A-Za-z0-9 _.()-]{1,80}$', tn):
        raise SlaError('réseau de test invalide')
    out['test_network'] = tn
    out['quiesce'] = 1 if d.get('quiesce', True) else 0
    out['index_files'] = 1 if d.get('index_files', True) else 0
    out['enabled'] = 1 if d.get('enabled', True) else 0
    return out


def create(d: dict, actor: str) -> str:
    v = validate(d)
    if db.one('SELECT 1 FROM sla WHERE name=?', (v['name'],)):
        raise SlaError('un SLA de ce nom existe')
    sid = db.new_id('l')
    db.x('INSERT INTO sla(id, name, frequency_hours, retention_points, retention_days, repository_id, window_start, '
         'verify_every_days, test_network, quiesce, index_files, enabled, created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
         (sid, v['name'], v['frequency_hours'], v['retention_points'], v['retention_days'], v['repository_id'],
          v['window_start'], v['verify_every_days'], v['test_network'], v['quiesce'], v['index_files'],
          v['enabled'], int(time.time())))
    db.audit(actor, '-', 'sla.creer', v['name'], v)
    return sid


def update(sid: str, d: dict, actor: str):
    old = db.one('SELECT * FROM sla WHERE id=?', (sid,))
    if not old:
        raise SlaError('SLA inconnu')
    v = validate({**old, **d})
    if v['name'] != old['name'] and db.one('SELECT 1 FROM sla WHERE name=?', (v['name'],)):
        raise SlaError('un SLA de ce nom existe')
    db.x('UPDATE sla SET name=?, frequency_hours=?, retention_points=?, retention_days=?, repository_id=?, '
         'window_start=?, verify_every_days=?, test_network=?, quiesce=?, index_files=?, enabled=? WHERE id=?',
         (v['name'], v['frequency_hours'], v['retention_points'], v['retention_days'], v['repository_id'],
          v['window_start'], v['verify_every_days'], v['test_network'], v['quiesce'], v['index_files'],
          v['enabled'], sid))
    db.audit(actor, '-', 'sla.modifier', v['name'], {k: v[k] for k in v if v[k] != old.get(k)})


def delete(sid: str, actor: str):
    old = db.one('SELECT * FROM sla WHERE id=?', (sid,))
    if not old:
        raise SlaError('SLA inconnu')
    db.x('DELETE FROM sla WHERE id=?', (sid,))
    db.x('UPDATE vm SET sla_id=NULL, sla_source=NULL WHERE sla_id=?', (sid,))
    db.audit(actor, '-', 'sla.supprimer', old['name'])


def assign(sla_id: str | None, vcenter_id: str, kind: str, ref: str, label: str, actor: str):
    """kind : vm (moid), folder (moid de dossier ou de centre de données), tag (id d'étiquette). sla_id None :
    retire l'affectation."""
    if kind not in ('vm', 'folder', 'tag'):
        raise SlaError('affectation : vm, folder ou tag')
    if not re.fullmatch(r'^[A-Za-z0-9:_.-]{1,200}$', ref or ''):
        raise SlaError('référence d\'objet invalide')
    db.x('DELETE FROM sla_assignment WHERE vcenter_id=? AND kind=? AND ref=?', (vcenter_id, kind, ref))
    if sla_id:
        s = db.one('SELECT name FROM sla WHERE id=?', (sla_id,))
        if not s:
            raise SlaError('SLA inconnu')
        db.x('INSERT INTO sla_assignment(id, sla_id, vcenter_id, kind, ref, label, created) VALUES(?,?,?,?,?,?,?)',
             (db.new_id('a'), sla_id, vcenter_id, kind, ref, label[:200], int(time.time())))
    db.audit(actor, '-', 'sla.affecter', label, {'sla': sla_id, 'objet': kind, 'ref': ref})


def resolve(inv: list[dict], parents: dict, tag_members: dict[str, list[str]], assignments: list[dict]) \
        -> dict[str, tuple[str, str]]:
    """moid de VM → (sla_id, source lisible). Fonction pure (testée sans vCenter)."""
    direct = {a['ref']: a for a in assignments if a['kind'] == 'vm'}
    folders = {a['ref']: a for a in assignments if a['kind'] == 'folder'}
    by_tag: dict[str, dict] = {}
    for a in assignments:
        if a['kind'] == 'tag':
            for m in tag_members.get(a['ref'], []):
                by_tag.setdefault(m, a)
    out = {}
    for vm in inv:
        a = direct.get(vm['moid'])
        if a:
            out[vm['moid']] = (a['sla_id'], 'VM')
            continue
        a = by_tag.get(vm['moid'])
        if a:
            out[vm['moid']] = (a['sla_id'], f'étiquette {a["label"]}')
            continue
        p = vm['parent']
        seen = 0
        while p and seen < 64:
            if p in folders:
                out[vm['moid']] = (folders[p]['sla_id'], f'dossier {folders[p]["label"]}')
                break
            p = parents.get(p)
            seen += 1
    return out


def datacenter_of(moid: str | None, parents: dict) -> str | None:
    """Centre de données (moid « datacenter-N ») qui contient l'objet, en remontant les parents."""
    n = 0
    while moid and n < 64:
        if moid.startswith('datacenter-'):
            return moid
        moid = parents.get(moid)
        n += 1
    return None


def sync(vc: dict, log=lambda m: None) -> dict:
    """Inventaire de vCenter → table vm ; résolution des SLA ; étiquettes kastel-sla mises en accord."""
    c = vsphere.Conn(vc)
    try:
        # VM système du cluster vSphere (vCLS) : jamais protégées
        inv = [vm for vm in c.inventory() if not vm['name'].startswith('vCLS-')]
        parents = c.parent_map()
        for dc in c.view(vim.Datacenter):
            parents[dc.vmFolder._moId] = dc._moId
        assigns = db.q('SELECT * FROM sla_assignment WHERE vcenter_id=?', (vc['id'],))
        tag_ids = [a['ref'] for a in assigns if a['kind'] == 'tag']
        members = c.tagged_objects(tag_ids) if tag_ids else {}
        scope = set(json.loads(vc.get('scope') or '[]'))
        if scope:
            dcs = {dc._moId: dc.name for dc in c.view(vim.Datacenter)}
            inv = [vm for vm in inv if dcs.get(datacenter_of(vm['parent'], parents)) in scope]
        res = resolve(inv, parents, members, assigns)
        now = int(time.time())
        seen = set()
        for vm in inv:
            sid, src = res.get(vm['moid'], (None, None))
            seen.add(vm['uuid'])
            db.x('INSERT INTO vm(uuid, vcenter_id, moid, name, sla_id, sla_source, guest_os, power, tools, host, folder, '
                 'seen) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(uuid) DO UPDATE SET moid=excluded.moid, '
                 'name=excluded.name, sla_id=excluded.sla_id, sla_source=excluded.sla_source, '
                 'guest_os=excluded.guest_os, power=excluded.power, tools=excluded.tools, host=excluded.host, '
                 'folder=excluded.folder, seen=excluded.seen',
                 (vm['uuid'], vc['id'], vm['moid'], vm['name'], sid, src, vm['guest_os'], vm['power'], vm['tools'],
                  vm['host'], vm['parent'], now))
        # étiquettes kastel-sla : l'étiquette de chaque VM suit son SLA effectif
        tagged = 0
        if db.get_setting('tag_sync', True):
            slas = {s['id']: s['name'] for s in db.q('SELECT id, name FROM sla')}
            want = {vm['moid']: slas.get(res.get(vm['moid'], (None,))[0]) for vm in inv}
            existing = c.sla_tags()
            cur_members = c.tagged_objects(list(existing)) if existing else {}
            current: dict[str, str] = {}
            for tid, vms in cur_members.items():
                for m in vms:
                    current[m] = existing[tid]
            tag_of: dict[str, str] = {}
            for moid, name in want.items():
                if current.get(moid) == name:
                    continue
                if moid in current:
                    tid = next(t for t, n in existing.items() if n == current[moid])
                    c.detach_tag(tid, moid)
                if name:
                    if name not in tag_of:
                        tag_of[name] = c.ensure_sla_tag(name)
                    c.attach_tag(tag_of[name], moid)
                    tagged += 1
        return {'vms': len(inv), 'protected': sum(1 for v in inv if v['moid'] in res), 'tags_changed': tagged}
    finally:
        c.close()
