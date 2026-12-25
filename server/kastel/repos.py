"""Dépôts de sauvegarde : export NFS (kstore ZFS en référence) monté par l'appliance, format ouvert du moteur."""
from __future__ import annotations

import os
import re
import secrets
import subprocess
import time

from . import config, db, engine

NFS_SERVER = re.compile(r'^[A-Za-z0-9.:-]{1,253}$')
NFS_EXPORT = re.compile(r'^/[A-Za-z0-9._/-]{0,250}$')
NOM = re.compile(r'^[a-z0-9][a-z0-9_-]{0,62}$')


class RepoError(RuntimeError):
    pass


def mounted(path: str) -> bool:
    try:
        with open('/proc/self/mounts') as f:
            return any(l.split()[1] == path for l in f)
    except OSError:
        return False


def mount(repo: dict):
    """Monte l'export NFS du dépôt (NFS 4.2, repli 4.1) sous /srv/kastel/depots/<id>. NFS 4 seulement : un seul port
    (2049/TCP), ni rpcbind ni mountd (voir docs/ports.md)."""
    p = engine.repo_path(repo)
    if config.SIMULATION:
        os.makedirs(p, exist_ok=True)
        return p
    if mounted(p):
        return p
    os.makedirs(p, exist_ok=True)
    src = f'{repo["server"]}:{repo["export"]}'
    errs = []
    for opts in ('vers=4.2,hard,timeo=600', 'vers=4.1,hard,timeo=600'):
        r = subprocess.run(['mount', '-t', 'nfs', '-o', opts + (',' + repo['options'] if repo['options'] else ''),
                            src, p], capture_output=True, text=True, timeout=120)
        if r.returncode == 0:
            return p
        errs.append(r.stderr.strip())
    raise RepoError(f'montage de {src} impossible : {errs[-1]}')


def umount(repo: dict):
    p = engine.repo_path(repo)
    if not config.SIMULATION and mounted(p):
        subprocess.run(['umount', p], capture_output=True, timeout=120)


def usage(repo: dict) -> dict:
    p = engine.repo_path(repo)
    try:
        st = os.statvfs(p)
        return {'total': st.f_blocks * st.f_frsize, 'free': st.f_bavail * st.f_frsize}
    except OSError:
        return {'total': 0, 'free': 0}


def create(name: str, server: str, export: str, passphrase: str | None, options: str, actor: str) -> dict:
    """Enregistre un dépôt : montage, puis initialisation du format si le dossier est vide, ou rattachement d'un
    dépôt existant (phrase de passe vérifiée par le moteur)."""
    if not NOM.fullmatch(name):
        raise RepoError('nom : minuscules, chiffres, tirets (63 caractères)')
    if not NFS_SERVER.fullmatch(server) or not NFS_EXPORT.fullmatch(export):
        raise RepoError('serveur ou export NFS invalide')
    if options and not re.fullmatch(r'^[a-z0-9=,._-]{1,200}$', options):
        raise RepoError('options de montage invalides')
    if db.one('SELECT 1 FROM repository WHERE name=?', (name,)):
        raise RepoError(f'le dépôt {name} existe déjà')
    rid = db.new_id('r')
    repo = {'id': rid, 'name': name, 'kind': 'nfs', 'server': server, 'export': export, 'options': options}
    generated = not passphrase
    pw = passphrase or secrets.token_urlsafe(32)
    if len(pw) < 12:
        raise RepoError('phrase de passe : 12 caractères minimum')
    db.write_secret(f'repo-{rid}', pw)
    try:
        p = mount(repo)
        if os.path.exists(os.path.join(p, 'kastel-repo.json')):
            info = engine.run(repo, ['repo', 'info'])
        else:
            if os.listdir(p) and set(os.listdir(p)) - {'.zfs', 'lost+found'}:
                raise RepoError('le dossier exporté n\'est ni vide ni un dépôt kastel')
            engine.run(repo, ['repo', 'init'])
            info = engine.run(repo, ['repo', 'info'])
    except BaseException:
        db.delete_secret(f'repo-{rid}')
        umount(repo)
        raise
    db.x('INSERT INTO repository(id, name, kind, server, export, options, repo_uuid, created) VALUES(?,?,?,?,?,?,?,?)',
         (rid, name, 'nfs', server, export, options, info.get('id'), int(time.time())))
    db.audit(actor, '-', 'depot.creer', name, {'server': server, 'export': export, 'phrase_generee': generated})
    return {'id': rid, 'info': info, 'passphrase': pw if generated else None}


def get(rid: str) -> dict:
    r = db.one('SELECT * FROM repository WHERE id=?', (rid,))
    if not r:
        raise RepoError('dépôt inconnu')
    return r


def all_repos() -> list[dict]:
    out = []
    for r in db.q('SELECT * FROM repository ORDER BY name'):
        r['mounted'] = mounted(engine.repo_path(r)) or config.SIMULATION
        r.update(usage(r) if r['mounted'] else {'total': 0, 'free': 0})
        st = db.one('SELECT COUNT(*) n, COALESCE(SUM(bytes_stored),0) s FROM point WHERE repository_id=? '
                    'AND forgotten IS NULL', (r['id'],))
        r['points'], r['stored'] = st['n'], st['s']
        out.append(r)
    return out


def mount_all():
    for r in db.q('SELECT * FROM repository'):
        try:
            mount(r)
        except (RepoError, OSError, subprocess.SubprocessError) as e:
            db.alert('error', 'depot', r['name'], f'dépôt non monté : {e}')
