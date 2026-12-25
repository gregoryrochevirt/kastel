"""Montage d'un point de restauration en lecture seule, sans restaurer la VM.

Chaîne : moteur « kastel mount » (FUSE : disk-<clé>.img reconstitués à la demande depuis les blocs du dépôt) →
losetup --read-only --partscan → partitions MBR / GPT → volumes LVM2 (tables device-mapper en lecture seule,
lvmmeta) → systèmes de fichiers montés en lecture seule : NTFS (ntfs-3g, ACL lisibles par l'attribut étendu
system.ntfs_acl), ext2/3/4 (noload : pas de rejeu du journal), XFS (norecovery, nouuid), FAT.

Chaque montage est une « session de navigation » : identifiant, volumes, expiration après 2 h sans accès."""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time

from . import config, db, engine, lvmmeta

IDLE = 2 * 3600
_sessions: dict[str, dict] = {}
_lock = threading.RLock()
FS_OK = {'ntfs', 'ext2', 'ext3', 'ext4', 'xfs', 'vfat'}


class MountError(RuntimeError):
    pass


def _run(cmd: list[str], timeout=120, check=True) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise MountError(f'{cmd[0]} : {(r.stderr or r.stdout).strip()[:300]}')
    return r.stdout


def blkid(dev: str) -> dict:
    out = _run(['blkid', '-p', '-o', 'export', dev], check=False)
    d = {}
    for l in out.splitlines():
        if '=' in l:
            k, v = l.split('=', 1)
            d[k] = v
    return d


def _devsize(dev: str) -> int:
    try:
        return int(_run(['blockdev', '--getsize64', dev]).strip())
    except (MountError, ValueError):
        return 0


def _reader(dev: str):
    f = open(dev, 'rb')

    def read(off, n):
        f.seek(off)
        return f.read(n)
    return f, read


def open_point(point_id: str, actor: str) -> dict:
    """Monte toutes les partitions et volumes d'un point ; renvoie la session de navigation."""
    with _lock:
        for s in _sessions.values():
            if s['point_id'] == point_id and s['state'] == 'prêt':
                s['seen'] = time.time()
                return s
    p = db.one('SELECT * FROM point WHERE id=? AND forgotten IS NULL', (point_id,))
    if not p:
        raise MountError('point inconnu ou supprimé')
    repo = db.one('SELECT * FROM repository WHERE id=?', (p['repository_id'],))
    from . import repos
    repos.mount(repo)
    mid = db.new_id('m')
    base = os.path.join(config.MONTAGES, mid)
    disks_dir = os.path.join(base, 'disques')
    os.makedirs(disks_dir, exist_ok=True)
    s = {'id': mid, 'point_id': point_id, 'vm_uuid': p['vm_uuid'], 'vm_name': p['vm_name'], 'base': base,
         'state': 'montage', 'volumes': [], 'loops': [], 'dm': [], 'mounts': [], 'proc': None, 'passfile': None,
         'created': time.time(), 'seen': time.time(), 'actor': actor, 'errors': []}
    with _lock:
        _sessions[mid] = s
    try:
        proc, pf = engine.spawn(repo, ['mount', '--vm', p['vm_uuid'], '--point', point_id, '--mountpoint', disks_dir])
        s['proc'], s['passfile'] = proc, pf
        manifest = __import__('json').loads(p['manifest'])
        want = [f'disk-{d["key"]}.img' for d in manifest['vm']['disks']]
        t0 = time.time()
        while not all(os.path.exists(os.path.join(disks_dir, w)) for w in want):
            if proc.poll() is not None:
                raise MountError('montage du point refusé par le moteur : ' +
                                 proc.stderr.read().decode(errors='replace')[-300:])
            if time.time() - t0 > 60:
                raise MountError('montage du point : délai dépassé')
            time.sleep(0.3)
        devices = []
        for d in manifest['vm']['disks']:
            img = os.path.join(disks_dir, f'disk-{d["key"]}.img')
            loop = _run(['losetup', '--find', '--show', '--read-only', '--partscan', img]).strip()
            s['loops'].append(loop)
            _run(['udevadm', 'settle', '--timeout=10'], check=False)
            parts = sorted(x for x in os.listdir('/dev') if x.startswith(os.path.basename(loop) + 'p'))
            for i, part in enumerate(parts or [None]):
                dev = f'/dev/{part}' if part else loop
                devices.append((d, dev, part[len(os.path.basename(loop)) + 1:] if part else '0'))
        lvm_pvs = {}
        for d, dev, pn in devices:
            info = blkid(dev)
            if info.get('TYPE') == 'LVM2_member':
                f, rd = _reader(dev)
                try:
                    pv = lvmmeta.read_pv(rd)
                finally:
                    f.close()
                if pv:
                    lvm_pvs[pv['uuid']] = (dev, pv, d)
                continue
            _add_volume(s, dev, info, f'{d["label"]} – partition {pn}', d['key'])
        # groupes LVM : regroupés par nom de groupe (métadonnées identiques sur chaque PV)
        groups: dict[str, tuple[dict, dict[str, str], dict]] = {}
        for uid, (dev, pv, d) in lvm_pvs.items():
            name, vg = lvmmeta.volume_group(pv['text'])
            g = groups.setdefault(name, (vg, {}, d))
            g[1][uid] = dev
        for name, (vg, pvdev, d) in groups.items():
            try:
                tables = lvmmeta.dm_tables(vg, pvdev)
            except lvmmeta.LvmError as e:
                s['errors'].append(str(e))
                continue
            for lv, table in tables.items():
                dm = f'kastel-{mid}-{name}-{lv}'.replace('/', '_')
                r = subprocess.run(['dmsetup', 'create', '--readonly', dm], input=table + '\n', text=True,
                                   capture_output=True, timeout=60)
                if r.returncode != 0:
                    s['errors'].append(f'LVM {name}/{lv} : {r.stderr.strip()}')
                    continue
                s['dm'].append(dm)
                dev = f'/dev/mapper/{dm}'
                _run(['udevadm', 'settle', '--timeout=10'], check=False)
                _add_volume(s, dev, blkid(dev), f'LVM {name}/{lv}', d['key'])
        s['state'] = 'prêt'
        db.audit(actor, '-', 'fichiers.monter', p['vm_name'], {'point': point_id, 'volumes': len(s['volumes'])})
        return s
    except BaseException as e:
        s['state'] = 'échec'
        s['errors'].append(str(e))
        close(mid)
        raise


def _add_volume(s: dict, dev: str, info: dict, label: str, disk_key):
    fstype = info.get('TYPE', '')
    vol = {'id': str(len(s['volumes'])), 'device': dev, 'fstype': fstype or 'inconnu', 'label': info.get('LABEL', ''),
           'name': label, 'size': _devsize(dev), 'disk_key': disk_key, 'mount': None}
    # clé stable du volume, celle de l'index des fichiers (fileindex) : la recherche renvoie cette clé
    vol['key'] = label + (f' ({vol["label"]})' if vol['label'] else '')
    if fstype in FS_OK:
        mp = os.path.join(s['base'], 'volumes', vol['id'])
        os.makedirs(mp, exist_ok=True)
        try:
            if fstype == 'ntfs':
                _run(['ntfs-3g', '-o', 'ro', dev, mp])
            elif fstype == 'xfs':
                _run(['mount', '-t', 'xfs', '-o', 'ro,norecovery,nouuid', dev, mp])
            elif fstype.startswith('ext'):
                _run(['mount', '-t', fstype, '-o', 'ro,noload', dev, mp])
            else:
                _run(['mount', '-t', fstype, '-o', 'ro', dev, mp])
            vol['mount'] = mp
            s['mounts'].append(mp)
        except MountError as e:
            vol['error'] = str(e)
    s['volumes'].append(vol)


def get(mid: str) -> dict:
    with _lock:
        s = _sessions.get(mid)
    if not s or s['state'] != 'prêt':
        raise MountError('session de navigation inconnue ou fermée')
    s['seen'] = time.time()
    return s


def public(s: dict) -> dict:
    return {'id': s['id'], 'point_id': s['point_id'], 'vm_uuid': s['vm_uuid'], 'vm_name': s['vm_name'],
            'state': s['state'], 'errors': s['errors'], 'created': int(s['created']),
            'volumes': [{k: v[k] for k in ('id', 'key', 'fstype', 'label', 'name', 'size', 'disk_key')} |
                        {'browsable': bool(v['mount']), 'error': v.get('error')} for v in s['volumes']]}


def close(mid: str):
    with _lock:
        s = _sessions.pop(mid, None)
    if not s:
        return
    for mp in reversed(s['mounts']):
        subprocess.run(['umount', '-l', mp], capture_output=True, timeout=60)
    for dm in reversed(s['dm']):
        subprocess.run(['dmsetup', 'remove', '--retry', dm], capture_output=True, timeout=60)
    for loop in reversed(s['loops']):
        subprocess.run(['losetup', '-d', loop], capture_output=True, timeout=60)
    p = s.get('proc')
    if p and p.poll() is None:
        subprocess.run(['fusermount3', '-u', os.path.join(s['base'], 'disques')], capture_output=True, timeout=60)
        try:
            p.wait(15)
        except subprocess.TimeoutExpired:
            p.kill()
    if s.get('passfile') and os.path.exists(s['passfile']):
        os.unlink(s['passfile'])
    shutil.rmtree(s['base'], ignore_errors=True)


def list_sessions() -> list[dict]:
    with _lock:
        return [public(s) for s in _sessions.values()]


def reaper():
    while True:
        time.sleep(60)
        with _lock:
            old = [k for k, s in _sessions.items() if time.time() - s['seen'] > IDLE]
        for k in old:
            close(k)


def resolve(s: dict, vol_id: str, rel: str) -> str:
    """Chemin réel d'un fichier du point ; refuse toute sortie du volume (.., liens absolus)."""
    vol = next((v for v in s['volumes'] if vol_id in (v['id'], v['key']) and v['mount']), None)
    if not vol:
        raise MountError('volume non navigable')
    root = os.path.realpath(vol['mount'])
    p = os.path.normpath(os.path.join(root, rel.lstrip('/')))
    if p != root and not p.startswith(root + os.sep):
        raise MountError('chemin hors du volume')
    return p
