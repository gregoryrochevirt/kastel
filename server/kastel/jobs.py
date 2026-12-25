"""Sessions (sauvegarde, restauration, test, restauration de fichiers, nettoyage) : file d'attente persistante,
exécutée par un petit groupe de fils ; journal horodaté, progression, annulation. Une seule session active par
objet (VM)."""
from __future__ import annotations

import json
import threading
import time
import traceback

from . import db

KINDS = {}            # nom → fonction(session, ctx)
_cancel: dict[str, threading.Event] = {}
_lock = threading.Lock()
_running: set[str] = set()
_stop = threading.Event()
WORKERS = 2


class Ctx:
    def __init__(self, s: dict):
        self.id = s['id']
        self.session = s
        self.params = json.loads(s['params'] or '{}')
        self.cancel = _cancel.setdefault(s['id'], threading.Event())
        self._last = 0.0

    def log(self, msg: str):
        line = time.strftime('%Y-%m-%d %H:%M:%S') + ' ' + msg + '\n'
        db.x("UPDATE session SET log = log || ? WHERE id=?", (line, self.id))

    def progress(self, p: float):
        now = time.time()
        if now - self._last >= 1 or p >= 1:
            self._last = now
            db.x('UPDATE session SET progress=? WHERE id=?', (round(max(0.0, min(1.0, p)), 4), self.id))

    def check(self):
        if self.cancel.is_set():
            raise Cancelled()


class Cancelled(Exception):
    pass


def register(kind: str):
    def deco(fn):
        KINDS[kind] = fn
        return fn
    return deco


def submit(kind: str, target: str, target_name: str, actor: str, params: dict | None = None) -> str:
    if kind not in KINDS:
        raise ValueError(f'type de session inconnu : {kind}')
    sid = db.new_id('s')
    db.x('INSERT INTO session(id, kind, target, target_name, actor, state, created, params) VALUES(?,?,?,?,?,?,?,?)',
         (sid, kind, target, target_name, actor, 'en attente', int(time.time()), json.dumps(params or {})))
    return sid


def active_for(target: str) -> dict | None:
    return db.one("SELECT * FROM session WHERE target=? AND state IN ('en attente','en cours') ORDER BY created "
                  "LIMIT 1", (target,))


def cancel(sid: str) -> bool:
    s = db.one('SELECT state FROM session WHERE id=?', (sid,))
    if not s:
        return False
    if s['state'] == 'en attente':
        db.x("UPDATE session SET state='annulée', ended=? WHERE id=?", (int(time.time()), sid))
        return True
    if s['state'] == 'en cours':
        _cancel.setdefault(sid, threading.Event()).set()
        return True
    return False


def _pick() -> dict | None:
    with _lock:
        busy = {db.one('SELECT target FROM session WHERE id=?', (i,))['target'] for i in _running}
        for s in db.q("SELECT * FROM session WHERE state='en attente' ORDER BY created"):
            if s['target'] in busy:
                continue
            db.x("UPDATE session SET state='en cours', started=? WHERE id=? AND state='en attente'",
                 (int(time.time()), s['id']))
            _running.add(s['id'])
            return s
    return None


def _run(s: dict):
    ctx = Ctx(s)
    try:
        result = KINDS[s['kind']](ctx) or {}
        db.x("UPDATE session SET state='réussie', progress=1, ended=?, result=? WHERE id=?",
             (int(time.time()), json.dumps(result, default=str), s['id']))
    except Cancelled:
        ctx.log('session annulée')
        db.x("UPDATE session SET state='annulée', ended=? WHERE id=?", (int(time.time()), s['id']))
    except Exception as e:  # noqa: BLE001 - toute erreur termine la session en échec, avec son message
        ctx.log(f'ERREUR : {e}')
        db.x("UPDATE session SET state='échec', ended=?, error=? WHERE id=?", (int(time.time()), str(e), s['id']))
        db.alert('error', s['kind'], s['target_name'], f'{s["kind"]} en échec : {e}')
        if not isinstance(e, RuntimeError):
            ctx.log(traceback.format_exc()[-2000:])
    finally:
        with _lock:
            _running.discard(s['id'])
        _cancel.pop(s['id'], None)


def _worker():
    while not _stop.is_set():
        s = _pick()
        if not s:
            _stop.wait(2)
            continue
        _run(s)


def start():
    # sessions interrompues par un redémarrage du service
    db.x("UPDATE session SET state='échec', error='service redémarré pendant la session', ended=? "
         "WHERE state='en cours'", (int(time.time()),))
    for _ in range(WORKERS):
        threading.Thread(target=_worker, daemon=True, name='kastel-session').start()


def stop():
    _stop.set()


def run_inline(kind: str, target: str, name: str, actor: str, params: dict | None = None) -> dict:
    """Exécution synchrone (tests, outils) : même chemin que la file."""
    sid = submit(kind, target, name, actor, params)
    s = db.one('SELECT * FROM session WHERE id=?', (sid,))
    db.x("UPDATE session SET state='en cours', started=? WHERE id=?", (int(time.time()), sid))
    _run(s)
    return db.one('SELECT * FROM session WHERE id=?', (sid,))
