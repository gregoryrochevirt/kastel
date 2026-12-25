"""Index des fichiers des points (calculé à la sauvegarde) et recherche globale sur tous les points et toutes les VM.

À la fin d'une sauvegarde, le point est monté en lecture seule (mounts.py) et chaque volume parcouru ; chaque
entrée (volume, chemin, nom, taille, date de modification, mode, propriétaire) est enregistrée dans la base
(table file_entry + index plein texte FTS5 sur le nom) et, compressée, dans le dépôt avec le point (blob
« files.jsonl.gz », chiffré par le moteur) : l'index se reconstruit depuis le dépôt seul."""
from __future__ import annotations

import gzip
import json
import os
import stat
import time

from . import db, engine, mounts, repos

SKIP_DIRS = {'proc', 'sys', 'dev', 'run'}
BATCH = 5000


def walk_volume(root: str):
    """(chemin relatif, nom, lstat) de chaque entrée, sans suivre les liens ni changer de système de fichiers."""
    dev = os.lstat(root).st_dev
    stack = ['']
    while stack:
        rel = stack.pop()
        full = os.path.join(root, rel) if rel else root
        try:
            it = os.scandir(full)
        except OSError:
            continue
        with it:
            for e in it:
                r = f'{rel}/{e.name}' if rel else e.name
                try:
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                yield r, e.name, st
                if stat.S_ISDIR(st.st_mode) and st.st_dev == dev and not (rel == '' and e.name in SKIP_DIRS):
                    stack.append(r)


def index_point(point_id: str, ctx=None) -> int:
    p = db.one('SELECT * FROM point WHERE id=?', (point_id,))
    s = mounts.open_point(point_id, 'indexation')
    n = 0
    lines = []
    try:
        db.x('DELETE FROM file_entry WHERE point_id=?', (point_id,))
        for vol in s['volumes']:
            if not vol['mount']:
                if ctx:
                    ctx.log(f'volume {vol["name"]} ({vol["fstype"]}) non indexé'
                            + (f' : {vol["error"]}' if vol.get('error') else ''))
                continue
            label = vol['key']
            rows = []
            for rel, name, st in walk_volume(vol['mount']):
                is_dir = 1 if stat.S_ISDIR(st.st_mode) else 0
                rows.append((point_id, p['vm_uuid'], label, '/' + rel, name, 0 if is_dir else st.st_size,
                             int(st.st_mtime), st.st_mode, st.st_uid, st.st_gid, is_dir))
                if len(rows) >= BATCH:
                    _flush(rows, lines)
                    n += len(rows)
                    rows = []
                    if ctx:
                        ctx.check()
            _flush(rows, lines)
            n += len(rows)
            if ctx:
                ctx.log(f'volume {label} ({vol["fstype"]}) indexé')
        db.x('UPDATE point SET indexed=1, files=? WHERE id=?', (n, point_id))
    finally:
        mounts.close(s['id'])
    repo = repos.get(p['repository_id'])
    blob = gzip.compress(('\n'.join(lines) + '\n').encode(), 6)
    from .backup import _tmpfile
    os_path = _tmpfile('')
    try:
        with open(os_path, 'wb') as f:
            f.write(blob)
        engine.run(repo, ['put-blob', '--vm', p['vm_uuid'], '--point', point_id, '--name', 'files.jsonl.gz',
                          '--in', os_path])
    finally:
        os.unlink(os_path)
    return n


def _flush(rows, lines):
    if not rows:
        return
    db.many('INSERT INTO file_entry(point_id, vm_uuid, volume, path, name, size, mtime, mode, uid, gid, is_dir) '
            'VALUES(?,?,?,?,?,?,?,?,?,?,?)', rows)
    for r in rows:
        lines.append(json.dumps({'v': r[2], 'p': r[3], 's': r[5], 'm': r[6], 'mode': r[7], 'u': r[8], 'g': r[9]},
                                ensure_ascii=False))


def rebuild_from_repo(point_id: str) -> int:
    """Reconstruit l'index d'un point depuis le blob du dépôt (nouveau contrôleur, base perdue)."""
    p = db.one('SELECT * FROM point WHERE id=?', (point_id,))
    repo = repos.get(p['repository_id'])
    from .backup import _tmpfile
    out = _tmpfile('')
    try:
        engine.run(repo, ['get-blob', '--vm', p['vm_uuid'], '--point', point_id, '--name', 'files.jsonl.gz',
                          '--out', out])
        data = gzip.decompress(open(out, 'rb').read()).decode()
    finally:
        os.unlink(out)
    db.x('DELETE FROM file_entry WHERE point_id=?', (point_id,))
    rows = []
    for l in data.splitlines():
        if not l.strip():
            continue
        o = json.loads(l)
        rows.append((point_id, p['vm_uuid'], o['v'], o['p'], o['p'].rsplit('/', 1)[-1], o['s'], o['m'], o['mode'],
                     o['u'], o['g'], 1 if stat.S_ISDIR(o['mode']) else 0))
    db.many('INSERT INTO file_entry(point_id, vm_uuid, volume, path, name, size, mtime, mode, uid, gid, is_dir) '
            'VALUES(?,?,?,?,?,?,?,?,?,?,?)', rows)
    db.x('UPDATE point SET indexed=1, files=? WHERE id=?', (len(rows), point_id))
    return len(rows)


def _fts_query(text: str) -> str:
    terms = [t for t in ''.join(ch if ch.isalnum() else ' ' for ch in text).split() if t]
    return ' '.join(f'"{t}"*' for t in terms)


def search(q: str, vm: str | None = None, mtime_from: int | None = None, mtime_to: int | None = None,
           size_min: int | None = None, size_max: int | None = None, point_from: int | None = None,
           point_to: int | None = None, kind: str | None = None, limit: int = 200) -> dict:
    """Recherche par nom (jokers * et ? : motif sur le nom entier ; sinon mots, préfixes) sur tous les points
    indexés. Résultats regroupés par fichier (VM, volume, chemin) avec ses versions dans les points."""
    q = (q or '').strip()
    if not q:
        raise ValueError('motif de recherche vide')
    where, args = ['p.forgotten IS NULL'], []
    if '*' in q or '?' in q:
        where.append('lower(f.name) GLOB ?')
        args.append(q.lower())
        src = 'file_entry f'
    else:
        src = 'file_fts JOIN file_entry f ON f.id = file_fts.rowid'
        where.append('file_fts MATCH ?')
        args.append(_fts_query(q))
    for cond, val in (('f.vm_uuid = ?', vm), ('f.mtime >= ?', mtime_from), ('f.mtime <= ?', mtime_to),
                      ('f.size >= ?', size_min), ('f.size <= ?', size_max), ('p.created >= ?', point_from),
                      ('p.created <= ?', point_to)):
        if val not in (None, ''):
            where.append(cond)
            args.append(val)
    if kind == 'file':
        where.append('f.is_dir = 0')
    elif kind == 'dir':
        where.append('f.is_dir = 1')
    t0 = time.time()
    rows = db.q(f'SELECT f.*, p.created AS point_created, p.vm_name FROM {src} JOIN point p ON p.id = f.point_id '
                f'WHERE {" AND ".join(where)} ORDER BY f.vm_uuid, f.volume, f.path, p.created DESC LIMIT ?',
                args + [limit * 20])
    groups: dict[tuple, dict] = {}
    for r in rows:
        k = (r['vm_uuid'], r['volume'], r['path'])
        g = groups.get(k)
        if not g:
            if len(groups) >= limit:
                continue
            g = groups[k] = {'vm_uuid': r['vm_uuid'], 'vm_name': r['vm_name'], 'volume': r['volume'],
                             'path': r['path'], 'name': r['name'], 'is_dir': bool(r['is_dir']), 'versions': []}
        g['versions'].append({'point_id': r['point_id'], 'point_created': r['point_created'], 'size': r['size'],
                              'mtime': r['mtime'], 'mode': r['mode'], 'uid': r['uid'], 'gid': r['gid']})
    return {'results': list(groups.values()), 'count': len(groups), 'truncated': len(groups) >= limit,
            'ms': round((time.time() - t0) * 1000, 1)}
