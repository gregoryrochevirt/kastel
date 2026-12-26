"""Appel du moteur de données kastel (binaire Rust) : sous-processus, progression JSON sur stderr, résultat JSON sur
stdout. La phrase de passe du dépôt passe par un fichier temporaire 0600 (jamais sur la ligne de commande)."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import tempfile
import threading
from contextlib import contextmanager

from . import config, db


class EngineError(RuntimeError):
    pass


def repo_path(repo: dict) -> str:
    return os.path.join(config.DEPOTS, repo['id'])


@contextmanager
def passfile(repo: dict):
    pw = db.read_secret(f'repo-{repo["id"]}')
    if not pw:
        raise EngineError(f'phrase de passe du dépôt {repo["name"]} absente')
    os.makedirs(config.TRAVAIL, exist_ok=True)
    fd, p = tempfile.mkstemp(dir=config.TRAVAIL, prefix='.pass-')
    try:
        with os.fdopen(fd, 'w') as f:
            f.write(pw)
        yield p
    finally:
        os.unlink(p)


def run(repo: dict, args: list[str], progress=None, cancel: threading.Event | None = None, timeout: int | None = None,
        stdin_data: bytes | None = None, raw: bool = False, ok_codes: tuple = (0,)):
    """Lance le moteur ; renvoie sa sortie JSON (ou le texte brut si raw : listes en lignes JSON). Un code de
    sortie de ok_codes autre que 0 (ex. 2 = vérification en échec, résultat détaillé sur stdout) n'est pas une
    erreur."""
    with passfile(repo) as pf:
        cmd = [config.ENGINE] + args[:1] + (args[1:2] if args[0] in ('repo', 'point', 'points') else []) + \
              ['--repo', repo_path(repo), '--passphrase-file', pf] + \
              (args[2:] if args[0] in ('repo', 'point', 'points') else args[1:])
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             stdin=subprocess.PIPE if stdin_data is not None else subprocess.DEVNULL)
        err_lines: list[str] = []

        def read_err():
            for raw in p.stderr:
                line = raw.decode(errors='replace').strip()
                if not line:
                    continue
                try:
                    o = json.loads(line)
                except ValueError:
                    err_lines.append(line)
                    continue
                if 'progress' in o and progress:
                    progress(float(o['progress']), o)
                elif 'error' in o:
                    err_lines.append(o['error'])
                else:
                    err_lines.append(line)
        th = threading.Thread(target=read_err, daemon=True)
        th.start()
        if stdin_data is not None:
            p.stdin.write(stdin_data)
            p.stdin.close()

        def watch():
            while p.poll() is None:
                if cancel is not None and cancel.wait(1):
                    p.send_signal(signal.SIGTERM)
                    return
        if cancel is not None:
            threading.Thread(target=watch, daemon=True).start()
        try:
            out = p.stdout.read()
            p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            p.kill()
            raise EngineError(f'moteur : délai dépassé ({" ".join(args[:2])})') from None
        th.join(5)
        if p.returncode not in ok_codes:
            raise EngineError('; '.join(err_lines[-3:]) or f'moteur : code {p.returncode}')
        txt = out.decode(errors='replace').strip()
        if raw:
            return txt
        if not txt:
            return {}
        try:
            return json.loads(txt)
        except ValueError:
            return {'raw': txt}


def spawn(repo: dict, args: list[str]) -> tuple[subprocess.Popen, str]:
    """Processus de longue durée (montage FUSE) ; renvoie le processus et le fichier de phrase de passe, à supprimer
    par l'appelant après l'arrêt."""
    pw = db.read_secret(f'repo-{repo["id"]}')
    os.makedirs(config.TRAVAIL, exist_ok=True)
    fd, pf = tempfile.mkstemp(dir=config.TRAVAIL, prefix='.pass-')
    with os.fdopen(fd, 'w') as f:
        f.write(pw)
    cmd = [config.ENGINE] + args[:1] + ['--repo', repo_path(repo), '--passphrase-file', pf] + args[1:]
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
    return p, pf
