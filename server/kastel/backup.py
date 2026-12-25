"""Session de sauvegarde d'une VM vSphere : snapshot cohérent (VMware Tools), CBT, lecture des zones modifiées,
point incrémental permanent (chaque point est complet), index des fichiers, rétention."""
from __future__ import annotations

import json
import os
import tempfile
import time

from pyVmomi import vmodl

from . import config, db, engine, hotadd, jobs, repos, vsphere

SNAP_PREFIX = 'kastel-'


def point_id_now() -> str:
    return time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())


def _tmpfile(data: str) -> str:
    os.makedirs(config.TRAVAIL, exist_ok=True)
    fd, p = tempfile.mkstemp(dir=config.TRAVAIL, prefix='.k-')
    with os.fdopen(fd, 'w') as f:
        f.write(data)
    return p


def last_point(vm_uuid: str, repo_id: str) -> dict | None:
    return db.one('SELECT * FROM point WHERE vm_uuid=? AND repository_id=? AND forgotten IS NULL '
                  'ORDER BY created DESC LIMIT 1', (vm_uuid, repo_id))


@jobs.register('sauvegarde')
def run_backup(ctx: jobs.Ctx) -> dict:
    vm_uuid = ctx.session['target']
    row = db.one('SELECT * FROM vm WHERE uuid=?', (vm_uuid,))
    if not row:
        raise RuntimeError('VM inconnue de kastel (inventaire)')
    sla = db.one('SELECT * FROM sla WHERE id=?', (ctx.params.get('sla_id') or row['sla_id'],))
    if not sla:
        raise RuntimeError('aucun SLA affecté à la VM')
    repo = repos.get(sla['repository_id'])
    repos.mount(repo)
    db.x('UPDATE vm SET last_attempt=? WHERE uuid=?', (int(time.time()), vm_uuid))
    c = vsphere.open_vc(row['vcenter_id'])
    snap = None
    tmp: list[str] = []
    attached: list[dict] = []
    appliance = None
    try:
        vm = c.vm_by_uuid(vm_uuid)
        appliance = hotadd.self_vm(c)
        ctx.log(f'VM {vm.name} ({vm._moId}) sur {vm.runtime.host.name}, SLA {sla["name"]}, dépôt {repo["name"]}')
        # snapshots laissés par une session interrompue
        for s in _walk_snaps(vm.snapshot.rootSnapshotList if vm.snapshot else []):
            if s.name.startswith(SNAP_PREFIX):
                ctx.log(f'snapshot résiduel {s.name} supprimé')
                c.remove_snapshot(s.snapshot)
        vm = c.vm_by_uuid(vm_uuid)
        if vm.snapshot:
            raise RuntimeError('la VM a des snapshots existants : en v0.1 kastel lit les disques sans VDDK et exige '
                               'une VM sans snapshot (supprimer ou consolider les snapshots)')
        if c.ensure_cbt(vm, ctx.log):
            vm = c.vm_by_uuid(vm_uuid)
        ctx.check()
        pid = point_id_now()
        quiesce = bool(sla['quiesce']) and vm.runtime.powerState == 'poweredOn' and \
            vm.guest.toolsRunningStatus == 'guestToolsRunning'
        consistency = 'applicative' if quiesce else ('arrêt' if vm.runtime.powerState == 'poweredOff' else 'brute')
        try:
            snap = c.snapshot(vm, SNAP_PREFIX + pid, quiesce)
        except vsphere.VsphereError as e:
            if not quiesce:
                raise
            ctx.log(f'snapshot avec quiescence refusé ({e}) : nouvel essai sans quiescence (cohérence brute)')
            db.alert('warning', 'sauvegarde', vm.name, f'quiescence VMware Tools impossible : {e}')
            snap = c.snapshot(vm, SNAP_PREFIX + pid, False)
            consistency = 'brute'
        ctx.log(f'snapshot {SNAP_PREFIX}{pid} créé (cohérence {consistency})')
        cfg = c.vm_config(vm)
        disks = c.snapshot_disks(snap)
        parent = last_point(vm_uuid, repo['id'])
        pman = json.loads(parent['manifest']) if parent else None
        pdisks = {d['key']: d for d in (pman or {}).get('disks', [])}
        total = sum(d['capacity'] for d in disks) or 1
        done = 0
        out_disks = []
        stats = {'bytes_read': 0, 'bytes_stored': 0, 'chunks_new': 0, 'chunks_reused': 0, 'chunks_zero': 0}
        kind = 'incrémental' if parent else 'complet'
        for d in disks:
            ctx.check()
            prev = pdisks.get(d['key'])
            use_parent = bool(prev and prev.get('change_id') and prev['capacity'] == d['capacity'] and d['change_id'])
            cid = prev['change_id'] if use_parent else '*'
            try:
                areas = c.changed_areas(vm, snap, d['key'], d['capacity'], cid)
            except vmodl.MethodFault as e:
                if cid == '*':
                    raise RuntimeError(f'{d["label"]} : zones allouées illisibles ({e.msg})') from None
                ctx.log(f'{d["label"]} : CBT invalide depuis le point parent ({e.msg}) : lecture complète')
                db.alert('warning', 'sauvegarde', vm.name, f'CBT réinitialisé sur {d["label"]} : lecture complète')
                use_parent, cid = False, '*'
                areas = c.changed_areas(vm, snap, d['key'], d['capacity'], '*')
            changed = sum(a[1] for a in areas)
            ha = hotadd.attach(c, appliance, d, ctx.log)
            attached.append(ha)
            ctx.log(f'{d["label"]} : {d["capacity"] >> 30} Gio, {changed >> 20} Mio '
                    f'{"modifiés depuis le point " + parent["id"] if use_parent else "alloués"}')
            af = _tmpfile(json.dumps(areas))
            tmp.append(af)
            base = done

            def prog(p, o, base=base, cap=d['capacity']):
                ctx.progress((base + p * cap) / total * 0.9)
            args = ['backup-disk', '--vm', vm_uuid, '--point', pid, '--disk-key', str(d['key']),
                    '--capacity', str(d['capacity']), '--source', 'file:' + ha['device'], '--areas-file', af,
                    '--threads', '4']
            if use_parent:
                args += ['--parent', parent['id']]
            try:
                r = engine.run(repo, args, progress=prog, cancel=ctx.cancel)
            finally:
                hotadd.detach(c, appliance, ha, ctx.log)
                attached.remove(ha)
            for k in stats:
                stats[k] += int(r.get(k, 0))
            ctx.log(f'{d["label"]} : lus {int(r.get("bytes_read", 0)) >> 20} Mio, nouveaux blocs '
                    f'{r.get("chunks_new")}, repris {r.get("chunks_reused")}, nuls {r.get("chunks_zero")}, '
                    f'stockés {int(r.get("bytes_stored", 0)) >> 20} Mio en {r.get("seconds")} s')
            out_disks.append({'key': d['key'], 'label': d['label'], 'capacity': d['capacity'],
                              'change_id': d['change_id'], 'changed_bytes': changed, 'parent_used': use_parent})
            done += d['capacity']
        manifest = {'format': 'kastel-point', 'version': 1, 'point': pid, 'created': int(time.time()),
                    'kind': kind, 'parent': parent['id'] if parent else None, 'consistency': consistency,
                    'vcenter': c.vc['host'], 'sla': sla['name'], 'vm': cfg, 'disks': out_disks, 'stats': stats}
        mf = _tmpfile(json.dumps(manifest))
        tmp.append(mf)
        engine.run(repo, ['point', 'commit', '--vm', vm_uuid, '--point', pid, '--manifest-file', mf])
        ctx.log(f'point {pid} enregistré dans le dépôt ({kind})')
        c.remove_snapshot(snap)
        snap = None
        ctx.log('snapshot supprimé')
        db.x('INSERT INTO point(id, vm_uuid, vm_name, repository_id, created, kind, parent, sla_id, consistency, '
             'bytes_read, bytes_stored, provisioned, session_id, manifest) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
             (pid, vm_uuid, vm.name, repo['id'], manifest['created'], kind, manifest['parent'], sla['id'],
              consistency, stats['bytes_read'], stats['bytes_stored'], sum(d['capacity'] for d in disks), ctx.id,
              json.dumps(manifest)))
        db.x('UPDATE vm SET last_error=NULL WHERE uuid=?', (vm_uuid,))
        result = {'point': pid, 'kind': kind, 'consistency': consistency, **stats}
    except BaseException as e:
        db.x('UPDATE vm SET last_error=? WHERE uuid=?', (str(e)[:500], vm_uuid))
        raise
    finally:
        for ha in list(attached):
            try:
                hotadd.detach(c, appliance, ha, ctx.log)
            except Exception as e:  # noqa: BLE001 - signalé ; nettoyé au prochain démarrage
                ctx.log(f'détachement impossible : {e}')
        for p in tmp:
            if os.path.exists(p):
                os.unlink(p)
        if snap is not None:
            try:
                c.remove_snapshot(snap)
                ctx.log('snapshot supprimé (fin en erreur)')
            except Exception as e:  # noqa: BLE001 - signalé, nettoyé à la session suivante
                ctx.log(f'snapshot non supprimé : {e}')
        c.close()
    if sla['index_files']:
        from . import fileindex
        try:
            ctx.log('index des fichiers du point…')
            n = fileindex.index_point(pid, ctx)
            result['files'] = n
            ctx.log(f'{n} entrées indexées')
        except Exception as e:  # noqa: BLE001 - l'index manquant n'invalide pas le point
            ctx.log(f'index des fichiers impossible : {e}')
            db.alert('warning', 'index', row['name'], f'index des fichiers du point {pid} impossible : {e}')
    ctx.progress(0.97)
    from . import retention
    retention.apply_vm(vm_uuid, sla, ctx)
    return result


def _walk_snaps(lst):
    for s in lst or []:
        yield s
        yield from _walk_snaps(s.childSnapshotList)


def submit_backup(vm_uuid: str, actor: str, reason: str = 'manuel') -> str:
    row = db.one('SELECT * FROM vm WHERE uuid=?', (vm_uuid,))
    if not row:
        raise RuntimeError('VM inconnue')
    a = jobs.active_for(vm_uuid)
    if a:
        return a['id']
    return jobs.submit('sauvegarde', vm_uuid, row['name'], actor, {'reason': reason})

