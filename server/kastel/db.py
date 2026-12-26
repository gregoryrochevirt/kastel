"""Base locale du contrôleur kastel (SQLite, WAL) : réglages, secrets chiffrés, comptes, jetons, journal d'audit
chaîné, vCenter, dépôts, SLA, points de restauration, sessions, index des fichiers (FTS5), alertes.

Les secrets (mots de passe vCenter, phrases de passe des dépôts, TOTP, secret OIDC) sont chiffrés en AES-256-GCM
avec la clé locale de l'appliance (config.SECRET_KEY, 0600, créée au premier démarrage)."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import threading
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS setting(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS secret(k TEXT PRIMARY KEY, v BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS local_user(
  username TEXT PRIMARY KEY, pw_hash TEXT NOT NULL, role TEXT NOT NULL, created INTEGER NOT NULL,
  last_login INTEGER, disabled INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS api_token(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL, hash TEXT NOT NULL, created INTEGER NOT NULL,
  expires INTEGER NOT NULL, actor TEXT NOT NULL, last_used INTEGER);
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, actor TEXT NOT NULL, ip TEXT NOT NULL,
  action TEXT NOT NULL, target TEXT NOT NULL, details TEXT NOT NULL, result TEXT NOT NULL, prev TEXT NOT NULL,
  hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS vcenter(
  id TEXT PRIMARY KEY, host TEXT NOT NULL UNIQUE, username TEXT NOT NULL, thumbprint TEXT NOT NULL,
  instance_uuid TEXT, scope TEXT NOT NULL DEFAULT '[]', created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS repository(
  id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, server TEXT NOT NULL, export TEXT NOT NULL,
  options TEXT NOT NULL DEFAULT '', repo_uuid TEXT, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sla(
  id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, frequency_hours INTEGER NOT NULL, retention_points INTEGER NOT NULL,
  retention_days INTEGER NOT NULL, repository_id TEXT NOT NULL REFERENCES repository(id), window_start TEXT,
  verify_every_days INTEGER NOT NULL DEFAULT 1, test_network TEXT, quiesce INTEGER NOT NULL DEFAULT 1,
  index_files INTEGER NOT NULL DEFAULT 1, enabled INTEGER NOT NULL DEFAULT 1, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sla_assignment(
  id TEXT PRIMARY KEY, sla_id TEXT NOT NULL REFERENCES sla(id) ON DELETE CASCADE, vcenter_id TEXT NOT NULL,
  kind TEXT NOT NULL, ref TEXT NOT NULL, label TEXT NOT NULL, created INTEGER NOT NULL, UNIQUE(vcenter_id, kind, ref));
CREATE TABLE IF NOT EXISTS vm(
  uuid TEXT PRIMARY KEY, vcenter_id TEXT NOT NULL, moid TEXT NOT NULL, name TEXT NOT NULL, sla_id TEXT,
  sla_source TEXT, guest_os TEXT, power TEXT, tools TEXT, host TEXT, folder TEXT, seen INTEGER NOT NULL,
  last_attempt INTEGER, last_error TEXT);
CREATE TABLE IF NOT EXISTS point(
  id TEXT PRIMARY KEY, vm_uuid TEXT NOT NULL, vm_name TEXT NOT NULL, repository_id TEXT NOT NULL, created INTEGER NOT NULL,
  kind TEXT NOT NULL, parent TEXT, sla_id TEXT, consistency TEXT NOT NULL, bytes_read INTEGER NOT NULL DEFAULT 0,
  bytes_stored INTEGER NOT NULL DEFAULT 0, provisioned INTEGER NOT NULL DEFAULT 0, session_id TEXT,
  verified TEXT NOT NULL DEFAULT 'non vérifié', verified_at INTEGER, verify_session TEXT, verify_detail TEXT,
  indexed INTEGER NOT NULL DEFAULT 0, files INTEGER NOT NULL DEFAULT 0, manifest TEXT NOT NULL, forgotten INTEGER);
CREATE INDEX IF NOT EXISTS point_vm ON point(vm_uuid, created);
CREATE TABLE IF NOT EXISTS share(
  id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, protocol TEXT NOT NULL, server TEXT NOT NULL, path TEXT NOT NULL,
  version TEXT NOT NULL, username TEXT NOT NULL DEFAULT '', domain TEXT NOT NULL DEFAULT '',
  include TEXT NOT NULL DEFAULT '[]', exclude TEXT NOT NULL DEFAULT '[]', consistency TEXT NOT NULL DEFAULT 'auto',
  sla_id TEXT, options TEXT NOT NULL DEFAULT '', created INTEGER NOT NULL, last_attempt INTEGER, last_error TEXT);
CREATE TABLE IF NOT EXISTS session(
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, target TEXT NOT NULL, target_name TEXT NOT NULL, actor TEXT NOT NULL,
  state TEXT NOT NULL, progress REAL NOT NULL DEFAULT 0, created INTEGER NOT NULL, started INTEGER, ended INTEGER,
  params TEXT NOT NULL DEFAULT '{}', result TEXT NOT NULL DEFAULT '{}', error TEXT, log TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS session_created ON session(created);
CREATE TABLE IF NOT EXISTS alert(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, level TEXT NOT NULL, kind TEXT NOT NULL,
  target TEXT NOT NULL, message TEXT NOT NULL, acked INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS file_entry(
  id INTEGER PRIMARY KEY, point_id TEXT NOT NULL, vm_uuid TEXT NOT NULL, volume TEXT NOT NULL, path TEXT NOT NULL,
  name TEXT NOT NULL, size INTEGER NOT NULL, mtime INTEGER NOT NULL, mode INTEGER NOT NULL, uid INTEGER NOT NULL,
  gid INTEGER NOT NULL, is_dir INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS file_point ON file_entry(point_id, volume, path);
CREATE VIRTUAL TABLE IF NOT EXISTS file_fts USING fts5(name, content='file_entry', content_rowid='id',
  tokenize='unicode61 remove_diacritics 2');
CREATE TRIGGER IF NOT EXISTS file_ai AFTER INSERT ON file_entry BEGIN
  INSERT INTO file_fts(rowid, name) VALUES (new.id, new.name); END;
CREATE TRIGGER IF NOT EXISTS file_ad AFTER DELETE ON file_entry BEGIN
  INSERT INTO file_fts(file_fts, rowid, name) VALUES('delete', old.id, old.name); END;
"""

_local = threading.local()
_wlock = threading.RLock()


def conn() -> sqlite3.Connection:
    c = getattr(_local, 'c', None)
    if c is None or getattr(_local, 'path', None) != config.DB:
        os.makedirs(os.path.dirname(config.DB), exist_ok=True)
        c = sqlite3.connect(config.DB, timeout=30, isolation_level=None, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute('PRAGMA journal_mode=WAL')
        c.execute('PRAGMA foreign_keys=ON')
        c.execute('PRAGMA busy_timeout=30000')
        _local.c, _local.path = c, config.DB
    return c


def init():
    with _wlock:
        conn().executescript(SCHEMA)


def q(sql: str, args=()) -> list[dict]:
    return [dict(r) for r in conn().execute(sql, args).fetchall()]


def one(sql: str, args=()) -> dict | None:
    r = conn().execute(sql, args).fetchone()
    return dict(r) if r else None


def x(sql: str, args=()) -> int:
    with _wlock:
        cur = conn().execute(sql, args)
        return cur.rowcount


def many(sql: str, rows) -> None:
    with _wlock:
        c = conn()
        c.execute('BEGIN')
        try:
            c.executemany(sql, rows)
            c.execute('COMMIT')
        except BaseException:
            c.execute('ROLLBACK')
            raise


def new_id(prefix: str = '') -> str:
    return prefix + secrets.token_hex(8)


# ---------------------------------------------------------------------------------------------- réglages
def get_setting(k: str, default=None):
    r = one('SELECT v FROM setting WHERE k=?', (k,))
    return json.loads(r['v']) if r else default


def set_setting(k: str, v) -> None:
    x('INSERT INTO setting(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v', (k, json.dumps(v)))


# ---------------------------------------------------------------------------------------------- secrets
def _key() -> bytes:
    p = config.SECRET_KEY
    if not os.path.exists(p):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'wb') as f:
            f.write(secrets.token_bytes(32))
    with open(p, 'rb') as f:
        k = f.read()
    if len(k) != 32:
        raise RuntimeError(f'clé locale {p} invalide')
    return k


def write_secret(k: str, v: str) -> None:
    nonce = secrets.token_bytes(12)
    ct = AESGCM(_key()).encrypt(nonce, v.encode(), k.encode())
    x('INSERT INTO secret(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v', (k, nonce + ct))


def read_secret(k: str) -> str | None:
    r = one('SELECT v FROM secret WHERE k=?', (k,))
    if not r:
        return None
    b = bytes(r['v'])
    return AESGCM(_key()).decrypt(b[:12], b[12:], k.encode()).decode()


def delete_secret(k: str) -> None:
    x('DELETE FROM secret WHERE k=?', (k,))


# ---------------------------------------------------------------------------------------------- audit chaîné
def _audit_hash(prev: str, ts: int, actor: str, ip: str, action: str, target: str, details: str, result: str) -> str:
    h = hashlib.sha256()
    for part in (prev, str(ts), actor, ip, action, target, details, result):
        h.update(part.encode())
        h.update(b'\x1f')
    return h.hexdigest()


def audit(actor: str, ip: str, action: str, target: str = '', details: dict | None = None, result: str = 'ok'):
    """Inscrit une action ; chaque ligne porte le hachage de la précédente (une modification après coup se voit)."""
    d = json.dumps(details or {}, ensure_ascii=False, sort_keys=True)
    with _wlock:
        last = one('SELECT hash FROM audit ORDER BY id DESC LIMIT 1')
        prev = last['hash'] if last else '0' * 64
        ts = int(time.time())
        h = _audit_hash(prev, ts, actor, ip, action, target, d, result)
        x('INSERT INTO audit(ts, actor, ip, action, target, details, result, prev, hash) VALUES(?,?,?,?,?,?,?,?,?)',
          (ts, actor, ip, action, target, d, result, prev, h))
    from . import syslogout
    syslogout.send_audit(ts, actor, ip, action, target, d, result, h)


def audit_verify() -> dict:
    prev = '0' * 64
    n = 0
    for r in q('SELECT * FROM audit ORDER BY id'):
        if r['prev'] != prev or _audit_hash(prev, r['ts'], r['actor'], r['ip'], r['action'], r['target'],
                                            r['details'], r['result']) != r['hash']:
            return {'ok': False, 'lines': n, 'broken_at': r['id']}
        prev = r['hash']
        n += 1
    return {'ok': True, 'lines': n, 'last': prev}


# ---------------------------------------------------------------------------------------------- alertes
def alert(level: str, kind: str, target: str, message: str):
    if one('SELECT 1 FROM alert WHERE kind=? AND target=? AND message=? AND acked=0', (kind, target, message)):
        return
    x('INSERT INTO alert(ts, level, kind, target, message) VALUES(?,?,?,?,?)',
      (int(time.time()), level, kind, target, message))
    try:
        from . import alertes
        alertes.notify(level, kind, target, message)
    except Exception:  # noqa: BLE001 - l'envoi par e-mail ne doit jamais empêcher l'enregistrement de l'alerte
        pass
