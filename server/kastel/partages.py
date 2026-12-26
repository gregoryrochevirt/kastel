"""Partages de fichiers (0.3.0) : sauvegarde de partages NFS (v3, v4.1) et SMB (2.1, 3.0, 3.1.1) de NAS (QNAP,
Synology, TrueNAS, NetApp…) et de serveurs de fichiers Windows, dans le dépôt existant.

- Montage en lecture seule sur l'appliance (`mount -t nfs|cifs`, identifiants SMB dans un fichier 0600 éphémère).
- Cohérence, du meilleur au plus simple :
  * `vss` : cliché instantané VSS du serveur Windows demandé à distance par le protocole FSRVP (« VSS for SMB File
    Shares », rôle « File Server VSS Agent Service » sur le serveur ; `rpcclient fss_create_expose`), partage du
    cliché monté, sauvegardé puis supprimé ;
  * `nas` : snapshot le plus récent du NAS visible dans le partage (`.zfs/snapshot/<nom>` de TrueNAS/OpenZFS,
    `#snapshot` de Synology, `@Recently-Snapshot` de QNAP, `.snapshot` / `~snapshot` de NetApp), avec son âge ;
  * `direct` : lecture du partage vivant ; un fichier modifié pendant sa lecture est signalé (avertissement).
  `auto` essaie vss (SMB) ou nas, sinon direct, et le dit dans le journal et la cohérence du point.
- Sauvegarde par le moteur (`kastel files backup`) : blocs alignés par fichier, dédupliqués, incrémental permanent
  (fichier de même taille / dates repris sans relecture), ACL (descripteur NTFS `system.cifs_ntsd`, ACL POSIX et NFSv4),
  propriétaires, attributs étendus, horodatages en ns.
- Restauration : vers l'origine, vers un autre partage ou en téléchargement ; fichiers, dossiers ou partage complet.
- Vérification : relecture et contrôle de l'empreinte de chaque bloc (`kastel files verify`).

Les points d'un partage sont des points ordinaires du dépôt (objet `share-<id>`), avec la même rétention, le même
nettoyage et la même recherche globale de fichiers que les VM."""
from __future__ import annotations

import ipaddress
import json
import os
import re
import secrets
import shutil
import subprocess
import tarfile
import tempfile
import time

from . import config, db, engine, jobs, repos

PROTOCOLES = {'nfs': ('4.1', '4.2', '4', '3'), 'smb': ('3.1.1', '3.0', '2.1')}
COHERENCES = ('auto', 'vss', 'nas', 'direct')
HOTE = re.compile(r'^[A-Za-z0-9]([A-Za-z0-9.-]{0,252})$')
CHEMIN_NFS = re.compile(r'^/[A-Za-z0-9._/@#~ +-]{0,1000}$')
PARTAGE_SMB = re.compile(r'^[^\\/:*?"<>|\x00-\x1f]{1,80}(/[^\\:*?"<>|\x00-\x1f]{1,255})*$')
COMPTE = re.compile(r'^[A-Za-z0-9._@$-]{1,104}$')
DOMAINE = re.compile(r'^[A-Za-z0-9.-]{1,255}$')
NOM = re.compile(r'^[A-Za-z0-9][A-Za-z0-9 ._-]{0,63}$')
MOTIF = re.compile(r'^[^\x00-\x1f]{1,300}$')
# dossiers de snapshots et de système : jamais sauvegardés comme des données
EXCLUS_DEFAUT = ['.zfs', '.snapshot', '~snapshot', '#snapshot', '@Recently-Snapshot', '@Recycle', '#recycle',
                 '$RECYCLE.BIN', 'System Volume Information', '.kastel-*']
DOSSIERS_SNAP = ('.zfs/snapshot', '#snapshot', '@Recently-Snapshot', '.snapshot', '~snapshot')

class ShareError(RuntimeError):
    pass


def _cle(sid: str) -> str:
    return f'share-pw-{sid}'


def public(r: dict) -> dict:
    d = dict(r)
    d['include'] = json.loads(r['include'] or '[]')
    d['exclude'] = json.loads(r['exclude'] or '[]')
    d['password_set'] = bool(db.read_secret(_cle(r['id'])))
    d['unc'] = unc(r)
    last = db.one('SELECT * FROM point WHERE vm_uuid=? AND forgotten IS NULL ORDER BY created DESC LIMIT 1', (r['id'],))
    d['last_point'] = {k: last[k] for k in ('id', 'created', 'consistency', 'bytes_read', 'bytes_stored', 'files',
                                             'verified')} if last else None
    d['points'] = db.one('SELECT COUNT(*) n FROM point WHERE vm_uuid=? AND forgotten IS NULL', (r['id'],))['n']
    a = jobs.active_for(r['id'])
    d['session'] = a['id'] if a else None
    return d


def unc(r: dict) -> str:
    return f'\\\\{r["server"]}\\{r["path"].replace("/", chr(92))}' if r['protocol'] == 'smb' \
        else f'{r["server"]}:{r["path"]}'


def get(sid: str) -> dict:
    r = db.one('SELECT * FROM share WHERE id=?', (sid,))
    if not r:
        raise ShareError('partage inconnu')
    return r


def liste() -> list[dict]:
    return [public(r) for r in db.q('SELECT * FROM share ORDER BY name')]


def valider(b: dict, ancien: dict | None = None) -> dict:
    v = {**(ancien or {}), **{k: x for k, x in b.items() if x is not None}}
    if not NOM.fullmatch(v.get('name') or ''):
        raise ShareError('nom : lettres, chiffres, espace . _ - (64 au plus)')
    if v.get('protocol') not in PROTOCOLES:
        raise ShareError('protocole : nfs ou smb')
    serveur = (v.get('server') or '').strip()
    try:
        ipaddress.ip_address(serveur)
    except ValueError:
        if not HOTE.fullmatch(serveur):
            raise ShareError('serveur : nom DNS ou adresse IP') from None
    v['server'] = serveur
    chemin = (v.get('path') or '').strip()
    if v['protocol'] == 'nfs':
        if not CHEMIN_NFS.fullmatch(chemin) or '..' in chemin.split('/'):
            raise ShareError('export NFS : chemin absolu (ex. /mnt/tank/donnees)')
    else:
        chemin = chemin.replace('\\', '/').strip('/')
        if not PARTAGE_SMB.fullmatch(chemin) or '..' in chemin.split('/'):
            raise ShareError('partage SMB : nom du partage, sous-dossier facultatif (ex. Donnees ou Donnees/Compta)')
    v['path'] = chemin
    v['version'] = v.get('version') or PROTOCOLES[v['protocol']][0]
    if v['version'] not in PROTOCOLES[v['protocol']]:
        raise ShareError(f'version {v["protocol"].upper()} : ' + ', '.join(PROTOCOLES[v['protocol']]))
    for k, rx in (('username', COMPTE), ('domain', DOMAINE)):
        x = (v.get(k) or '').strip()
        if x and not rx.fullmatch(x):
            raise ShareError(f'{"compte" if k == "username" else "domaine"} invalide')
        v[k] = x
    if v['protocol'] == 'smb' and not v['username']:
        raise ShareError('partage SMB : compte obligatoire (membre de « Opérateurs de sauvegarde » de préférence)')
    for k in ('include', 'exclude'):
        lst = v.get(k) or []
        if isinstance(lst, str):
            lst = json.loads(lst)
        lst = [x.strip() for x in lst if x and x.strip()]
        if len(lst) > 100 or any(not MOTIF.fullmatch(x) or '..' in x.split('/') for x in lst):
            raise ShareError(f'{"chemins inclus" if k == "include" else "motifs exclus"} invalides')
        v[k] = lst
    if v.get('consistency', 'auto') not in COHERENCES:
        raise ShareError('cohérence : auto, vss, nas ou direct')
    if v.get('consistency') == 'vss' and v['protocol'] != 'smb':
        raise ShareError('VSS : partages SMB d\'un serveur Windows seulement')
    if v.get('sla_id') and not db.one('SELECT 1 FROM sla WHERE id=?', (v['sla_id'],)):
        raise ShareError('SLA inconnu')
    opts = (v.get('options') or '').strip()
    if opts and not re.fullmatch(r'[A-Za-z0-9_.=,-]{1,300}', opts):
        raise ShareError('options de montage : liste « clé=valeur » séparée par des virgules')
    bannis = {'credentials', 'username', 'password', 'pass', 'user', 'rw', 'remount', 'uid', 'gid', 'setuids'}
    if any(o.split('=')[0].lower() in bannis for o in opts.split(',') if o):
        raise ShareError('options de montage : identifiants et rw interdits ici')
    v['options'] = opts
    return v


def creer(b: dict, actor: str) -> dict:
    v = valider(b)
    if db.one('SELECT 1 FROM share WHERE name=?', (v['name'],)):
        raise ShareError('un partage porte déjà ce nom')
    sid = 'share-' + secrets.token_hex(6)
    db.x('INSERT INTO share(id, name, protocol, server, path, version, username, domain, include, exclude, '
         'consistency, sla_id, options, created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
         (sid, v['name'], v['protocol'], v['server'], v['path'], v['version'], v['username'], v['domain'],
          json.dumps(v['include']), json.dumps(v['exclude']), v.get('consistency', 'auto'), v.get('sla_id'),
          v['options'], int(time.time())))
    if b.get('password'):
        db.write_secret(_cle(sid), b['password'])
    db.audit(actor, '-', 'share.add', v['name'], {'unc': unc(v), 'sla': v.get('sla_id')})
    return public(get(sid))


def modifier(sid: str, b: dict, actor: str) -> dict:
    r = get(sid)
    v = valider(b, {**r, 'include': json.loads(r['include']), 'exclude': json.loads(r['exclude'])})
    db.x('UPDATE share SET name=?, protocol=?, server=?, path=?, version=?, username=?, domain=?, include=?, '
         'exclude=?, consistency=?, sla_id=?, options=? WHERE id=?',
         (v['name'], v['protocol'], v['server'], v['path'], v['version'], v['username'], v['domain'],
          json.dumps(v['include']), json.dumps(v['exclude']), v.get('consistency', 'auto'), v.get('sla_id'),
          v['options'], sid))
    if b.get('password'):
        db.write_secret(_cle(sid), b['password'])
    db.audit(actor, '-', 'share.update', v['name'], {'unc': unc(v), 'sla': v.get('sla_id')})
    return public(get(sid))


def supprimer(sid: str, actor: str) -> None:
    r = get(sid)
    if jobs.active_for(sid):
        raise ShareError('session en cours sur ce partage')
    db.x('DELETE FROM share WHERE id=?', (sid,))
    db.delete_secret(_cle(sid))
    db.audit(actor, '-', 'share.delete', r['name'], {'points_gardes': True})


# ---------------------------------------------------------------------------------------------- montage
def _run(cmd: list[str], timeout=60, env=None, check=True) -> subprocess.CompletedProcess:
    if config.SIMULATION:
        return subprocess.CompletedProcess(cmd, 0, '', '')
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
    if check and p.returncode:
        raise ShareError(f'{os.path.basename(cmd[0])} : {(p.stderr or p.stdout).strip()[-400:] or p.returncode}')
    return p


def _cred_file(r: dict) -> str:
    os.makedirs(config.TRAVAIL, exist_ok=True)
    fd, p = tempfile.mkstemp(dir=config.TRAVAIL, prefix='.cred-')
    with os.fdopen(fd, 'w') as f:
        # format du fichier credentials= de mount.cifs(8) et de rpcclient -A : une ligne « clé=valeur » par champ
        champs = [('username', r['username']), ('password', db.read_secret(_cle(r['id'])) or '')]
        if r['domain']:
            champs.append(('domain', r['domain']))
        f.writelines(f'{k}={v}\n' for k, v in champs)
    os.chmod(p, 0o600)
    return p


def monter(r: dict, point: str, rw: bool = False, partage: str | None = None) -> str:
    """Monte le partage (ou, pour SMB, un autre nom de partage du même serveur : cliché VSS exposé) ; renvoie le
    dossier de montage."""
    d = os.path.join(config.MONTAGES, 'partages', r['id'], point)
    os.makedirs(d, mode=0o700, exist_ok=True)
    mode = 'rw' if rw else 'ro'
    if r['protocol'] == 'nfs':
        opts = [mode, f'vers={r["version"]}', 'soft', 'timeo=150', 'retrans=3', 'noatime']
        if r['version'] == '3':
            opts.append('nolock')          # pas de rpc.statd sur l'appliance : verrous NLM inutiles en lecture
        if r['options']:
            opts.append(r['options'])
        _run(['mount', '-t', 'nfs', '-o', ','.join(opts), f'{r["server"]}:{r["path"]}', d], timeout=90)
    else:
        cred = _cred_file(r)
        try:
            share = partage or r['path']
            opts = [mode, f'vers={r["version"]}', f'credentials={cred}', 'noperm', 'cache=strict', 'actimeo=1',
                    'nobrl', 'serverino']
            if r['options']:
                opts.append(r['options'])
            _run(['mount', '-t', 'cifs', '-o', ','.join(opts), f'//{r["server"]}/{share}', d], timeout=90)
        finally:
            os.unlink(cred)
    return d


def demonter(d: str) -> None:
    if config.SIMULATION:
        return
    if os.path.ismount(d):
        _run(['umount', d], check=False)
        if os.path.ismount(d):
            _run(['umount', '-l', d], check=False)
    try:
        os.rmdir(d)
    except OSError:
        pass


# ---------------------------------------------------------------------------------------------- cohérence
def snapshot_nas(racine: str) -> tuple[str, str, int] | None:
    """Snapshot le plus récent exposé par le NAS dans le partage : (dossier, nom, date)."""
    best = None
    for sd in DOSSIERS_SNAP:
        base = os.path.join(racine, sd)
        try:
            noms = os.listdir(base)
        except OSError:
            continue
        for n in noms:
            p = os.path.join(base, n)
            try:
                st = os.stat(p)
            except OSError:
                continue
            if os.path.isdir(p) and (best is None or st.st_mtime > best[2]):
                best = (p, f'{sd}/{n}', int(st.st_mtime))
    return best


FSS_PARTAGE = re.compile(r'(\S+@\{[0-9A-Fa-f-]{36}\})')
FSS_ID = re.compile(r'\{([0-9A-Fa-f-]{36})\}')


def vss_creer(r: dict, log) -> tuple[str, str]:
    """Cliché VSS du partage SMB par FSRVP (rpcclient fss_create_expose) ; renvoie (nom du partage exposé, ensemble
    de clichés). Le serveur Windows doit avoir le rôle « File Server VSS Agent Service » ; le compte doit être membre
    des Opérateurs de sauvegarde ou des Administrateurs du serveur."""
    if not shutil.which('rpcclient') and not config.SIMULATION:
        raise ShareError('rpcclient absent de l\'appliance')
    cred = _cred_file(r)
    racine = r['path'].split('/')[0]
    try:
        p = _run(['rpcclient', '-A', cred, '-c', f'fss_create_expose backup ro {racine}', r['server']], timeout=180,
                 check=False)
    finally:
        os.unlink(cred)
    sortie = (p.stdout or '') + (p.stderr or '')
    m = FSS_PARTAGE.search(sortie)
    if p.returncode or not m:
        raise ShareError('cliché VSS refusé (FSRVP) : ' + (sortie.strip().splitlines() or ['?'])[-1][:300])
    ens = FSS_ID.findall(sortie)
    log(f'cliché VSS créé et exposé : {m.group(1)}')
    return m.group(1), (ens[0] if ens else '')


def vss_supprimer(r: dict, expose: str, log) -> None:
    cred = _cred_file(r)
    try:
        p = _run(['rpcclient', '-A', cred, '-c', f'fss_delete {r["path"].split("/")[0]} {expose}', r['server']],
                 timeout=120, check=False)
    finally:
        os.unlink(cred)
    log('cliché VSS supprimé' if p.returncode == 0 else f'cliché VSS non supprimé : {(p.stderr or p.stdout).strip()[-200:]}')


def tester(sid: str) -> dict:
    """Montage d'essai : identifiants, droits de lecture, nombre d'éléments à la racine, snapshots du NAS, VSS."""
    r = get(sid)
    t0 = time.time()
    d = monter(r, 'essai')
    try:
        noms = sorted(os.listdir(d))[:50] if not config.SIMULATION else []
        snap = snapshot_nas(d) if not config.SIMULATION else None
        acl = None
        if r['protocol'] == 'smb' and not config.SIMULATION:
            acl = _a_acl(d)
        out = {'ok': True, 'ms': round((time.time() - t0) * 1000), 'entries': noms,
               'nas_snapshot': {'name': snap[1], 'created': snap[2]} if snap else None, 'acl': acl}
    finally:
        demonter(d)
    if r['protocol'] == 'smb' and r['consistency'] in ('auto', 'vss') and shutil.which('rpcclient'):
        cred = _cred_file(r)
        try:
            p = _run(['rpcclient', '-A', cred, '-c', f'fss_is_path_sup {r["path"].split("/")[0]}', r['server']],
                     timeout=60, check=False)
        finally:
            os.unlink(cred)
        txt = ((p.stdout or '') + (p.stderr or '')).strip()
        out['vss'] = {'ok': p.returncode == 0 and 'not supported' not in txt.lower() and 'error' not in txt.lower(),
                      'detail': txt.splitlines()[-1][:300] if txt else ''}
    return out


def _a_acl(d: str) -> bool:
    try:
        os.getxattr(d, 'system.cifs_ntsd')
        return True
    except OSError:
        return False


# ---------------------------------------------------------------------------------------------- sauvegarde
def dernier_point(sid: str, repo_id: str) -> dict | None:
    return db.one('SELECT * FROM point WHERE vm_uuid=? AND repository_id=? AND forgotten IS NULL '
                  'ORDER BY created DESC LIMIT 1', (sid, repo_id))


def submit_backup(sid: str, actor: str, reason: str = 'manuel') -> str:
    r = get(sid)
    if not r['sla_id']:
        raise ShareError('aucun SLA affecté au partage')
    a = jobs.active_for(sid)
    if a:
        return a['id']
    return jobs.submit('partage', sid, r['name'], actor, {'reason': reason})


@jobs.register('partage')
def run_backup(ctx: jobs.Ctx) -> dict:
    from .backup import _tmpfile, point_id_now
    sid = ctx.session['target']
    r = get(sid)
    sla = db.one('SELECT * FROM sla WHERE id=?', (r['sla_id'],))
    if not sla:
        raise RuntimeError('aucun SLA affecté au partage')
    repo = repos.get(sla['repository_id'])
    repos.mount(repo)
    db.x('UPDATE share SET last_attempt=? WHERE id=?', (int(time.time()), sid))
    pid = point_id_now()
    montages: list[str] = []
    expose = None
    tmp: list[str] = []
    try:
        ctx.log(f'partage {r["name"]} ({unc(r)}, {r["protocol"].upper()} {r["version"]}), SLA {sla["name"]}, '
                f'dépôt {repo["name"]}')
        voulu = r['consistency']
        coherence, source, detail = 'lecture directe', None, None
        if r['protocol'] == 'smb' and voulu in ('auto', 'vss'):
            try:
                expose, _ens = vss_creer(r, ctx.log)
                sous = '/'.join(r['path'].split('/')[1:])
                d = monter(r, pid + '-vss', partage=expose)
                montages.append(d)
                source = os.path.join(d, sous) if sous else d
                coherence, detail = 'cliché VSS (FSRVP)', expose
            except ShareError as e:
                if voulu == 'vss':
                    raise
                ctx.log(f'cliché VSS indisponible ({e}) : autre méthode')
        if source is None:
            d = monter(r, pid)
            montages.append(d)
            source = d
            if voulu in ('auto', 'nas'):
                snap = snapshot_nas(d)
                if snap:
                    age = int(time.time()) - snap[2]
                    source, coherence = snap[0], 'snapshot du NAS'
                    detail = f'{snap[1]} (âge {age // 3600} h {age % 3600 // 60:02d})'
                    ctx.log(f'snapshot du NAS utilisé : {detail}')
                    if age > sla['frequency_hours'] * 3600:
                        db.alert('warning', 'partage', r['name'],
                                 f'snapshot du NAS plus ancien que la fréquence du SLA : {detail}')
                elif voulu == 'nas':
                    raise RuntimeError('aucun snapshot du NAS visible dans le partage (.zfs/snapshot, #snapshot, '
                                       '@Recently-Snapshot, .snapshot)')
        if coherence == 'lecture directe':
            ctx.log('lecture directe du partage vivant : un fichier modifié pendant sa lecture sera signalé')
        parent = dernier_point(sid, repo['id'])
        args = ['files', 'backup', '--vm', sid, '--point', pid, '--source', source, '--threads', '4']
        if parent:
            args += ['--parent', parent['id']]
        for i in r['include'] and json.loads(r['include']) or []:
            args += ['--include', i]
        for x in EXCLUS_DEFAUT + json.loads(r['exclude'] or '[]'):
            args += ['--exclude', x]
        ctx.progress(0.02)
        st = engine.run(repo, args, progress=lambda p, o: ctx.progress(0.02 + p * 0.85), cancel=ctx.cancel)
        kind = 'incrémental' if parent else 'complet'
        ctx.log(f'{st.get("files")} fichiers, {st.get("dirs")} dossiers, {int(st.get("bytes_total", 0)) >> 20} Mio ; '
                f'relus {st.get("files_read")}, repris {st.get("files_reused")}, nouveaux blocs {st.get("chunks_new")}, '
                f'stockés {int(st.get("bytes_stored", 0)) >> 20} Mio en {st.get("seconds")} s')
        for e in st.get('errors') or []:
            ctx.log(f'illisible : {e}')
        bouges = st.get('changed_during_read') or []
        if bouges:
            ctx.log(f'{len(bouges)} fichier(s) modifié(s) pendant la lecture : ' + ', '.join(bouges[:20]))
            db.alert('warning', 'partage', r['name'], f'{len(bouges)} fichier(s) modifié(s) pendant la lecture '
                     f'(cohérence {coherence}) : {", ".join(bouges[:5])}')
        if st.get('errors'):
            db.alert('warning', 'partage', r['name'], f'{len(st["errors"])} élément(s) illisible(s) : '
                     f'{st["errors"][0]}')
        manifest = {'format': 'kastel-point', 'version': 1, 'point': pid, 'created': int(time.time()),
                    'kind': kind, 'type': 'fichiers', 'parent': parent['id'] if parent else None,
                    'consistency': coherence, 'consistency_detail': detail, 'sla': sla['name'],
                    'share': {'id': sid, 'name': r['name'], 'protocol': r['protocol'], 'version': r['version'],
                              'server': r['server'], 'path': r['path'], 'unc': unc(r)},
                    'stats': {k: st.get(k) for k in ('files', 'dirs', 'links', 'bytes_total', 'bytes_read',
                                                     'bytes_stored', 'chunks_new', 'files_read', 'files_reused')},
                    'warnings': {'changed_during_read': len(bouges), 'errors': len(st.get('errors') or [])}}
        mf = _tmpfile(json.dumps(manifest))
        tmp.append(mf)
        engine.run(repo, ['point', 'commit', '--vm', sid, '--point', pid, '--manifest-file', mf])
        db.x('INSERT INTO point(id, vm_uuid, vm_name, repository_id, created, kind, parent, sla_id, consistency, '
             'bytes_read, bytes_stored, provisioned, session_id, manifest) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
             (pid, sid, r['name'], repo['id'], manifest['created'], kind, manifest['parent'], sla['id'], coherence,
              int(st.get('bytes_read') or 0), int(st.get('bytes_stored') or 0), int(st.get('bytes_total') or 0),
              ctx.id, json.dumps(manifest)))
        db.x('UPDATE share SET last_error=NULL WHERE id=?', (sid,))
        ctx.log(f'point {pid} enregistré ({kind}, {coherence})')
        result = {'point': pid, 'kind': kind, 'consistency': coherence, **{k: st.get(k) for k in (
            'files', 'bytes_read', 'bytes_stored', 'chunks_new')}}
    except BaseException as e:
        db.x('UPDATE share SET last_error=? WHERE id=?', (str(e)[:500], sid))
        raise
    finally:
        for d in montages:
            demonter(d)
        if expose:
            try:
                vss_supprimer(r, expose, ctx.log)
            except Exception as e:  # noqa: BLE001 - signalé ; le serveur supprime les clichés exposés à l'expiration
                ctx.log(f'cliché VSS non supprimé : {e}')
        for p in tmp:
            if os.path.exists(p):
                os.unlink(p)
    if sla['index_files']:
        try:
            n = indexer(pid)
            result['indexed'] = n
            ctx.log(f'{n} entrées indexées pour la recherche')
        except Exception as e:  # noqa: BLE001 - l'index manquant n'invalide pas le point
            ctx.log(f'index des fichiers impossible : {e}')
    ctx.progress(0.97)
    from . import retention
    retention.apply_vm(sid, sla, ctx)
    return result


def _lister(repo: dict, sid: str, pid: str, prefixes: list[str] | None = None) -> list[dict]:
    args = ['files', 'list', '--vm', sid, '--point', pid]
    for p in prefixes or []:
        args += ['--path', p]
    out = engine.run(repo, args, raw=True)
    return [json.loads(l) for l in out.splitlines() if l.strip()]


def indexer(pid: str) -> int:
    p = db.one('SELECT * FROM point WHERE id=?', (pid,))
    repo = repos.get(p['repository_id'])
    rows = []
    n_fichiers = 0
    for e in _lister(repo, p['vm_uuid'], pid):
        if not e['p']:
            continue
        n_fichiers += e['k'] == 'f'
        rows.append((pid, p['vm_uuid'], '', '/' + e['p'], e['p'].rsplit('/', 1)[-1], e['size'], e['mtime'],
                     e['mode'] | (0o040000 if e['k'] == 'd' else 0o120000 if e['k'] == 'l' else 0o100000),
                     e['uid'], e['gid'], 1 if e['k'] == 'd' else 0))
    db.x('DELETE FROM file_entry WHERE point_id=?', (pid,))
    db.many('INSERT INTO file_entry(point_id, vm_uuid, volume, path, name, size, mtime, mode, uid, gid, is_dir) '
            'VALUES(?,?,?,?,?,?,?,?,?,?,?)', rows)
    db.x('UPDATE point SET indexed=1, files=? WHERE id=?', (n_fichiers, pid))
    return len(rows)


# ---------------------------------------------------------------------------------------------- navigation
def point_de(pid: str) -> dict:
    p = db.one('SELECT * FROM point WHERE id=? AND forgotten IS NULL', (pid,))
    if not p or not p['vm_uuid'].startswith('share-'):
        raise ShareError('point de partage inconnu')
    return p


def parcourir(pid: str, rel: str) -> dict:
    p = point_de(pid)
    rel = rel.strip('/')
    if '..' in rel.split('/'):
        raise ShareError('chemin invalide')
    repo = repos.get(p['repository_id'])
    tout = _lister(repo, p['vm_uuid'], pid, [rel] if rel else None)
    prof = rel.count('/') + 1 if rel else 0
    enfants = [e for e in tout if e['p'] and e['p'].count('/') == prof and (not rel or e['p'].startswith(rel + '/'))]
    enfants.sort(key=lambda e: (e['k'] != 'd', e['p'].lower()))
    return {'point': pid, 'path': rel, 'entries': [{**e, 'name': e['p'].rsplit('/', 1)[-1]} for e in enfants]}


# ---------------------------------------------------------------------------------------------- restauration
def submit_restore(pid: str, paths: list[str], cible: str, dest_share: str | None, dest_path: str, overwrite: bool,
                   actor: str) -> str:
    p = point_de(pid)
    paths = [x.strip('/') for x in paths if x is not None]
    if any('..' in x.split('/') for x in paths):
        raise ShareError('chemin invalide')
    if cible not in ('origine', 'autre'):
        raise ShareError('cible : origine ou autre')
    dest_path = (dest_path or '').strip('/')
    if '..' in dest_path.split('/'):
        raise ShareError('dossier de destination invalide')
    sid = p['vm_uuid'] if cible == 'origine' else dest_share
    r = get(sid or '')
    return jobs.submit('partage-restauration', f'restore:{r["id"]}', r['name'], actor,
                       {'point': pid, 'paths': paths, 'share': r['id'], 'dest': dest_path, 'overwrite': overwrite,
                        'cible': cible})


@jobs.register('partage-restauration')
def run_restore(ctx: jobs.Ctx) -> dict:
    pr = ctx.params
    p = point_de(pr['point'])
    r = get(pr['share'])
    repo = repos.get(p['repository_id'])
    repos.mount(repo)
    d = monter(r, 'restauration-' + ctx.id, rw=True)
    try:
        dest = os.path.join(d, pr['dest']) if pr['dest'] else d
        quoi = f'{len(pr["paths"])} élément(s)' if pr['paths'] else 'tout le partage'
        mode = 'écraser' if pr['overwrite'] else 'garder l’existant'
        ctx.log(f'point {p["id"]} de {p["vm_name"]} → {unc(r)}' + (f'/{pr["dest"]}' if pr['dest'] else '') +
                f' ({quoi}, {mode})')
        args = ['files', 'restore', '--vm', p['vm_uuid'], '--point', p['id'], '--dest', dest]
        for x in pr['paths']:
            args += ['--path', x]
        if pr['overwrite']:
            args.append('--overwrite')
        if r['protocol'] == 'smb':
            args.append('--no-owner')        # propriétaire porté par le descripteur NTFS (system.cifs_ntsd)
        st = engine.run(repo, args, cancel=ctx.cancel)
        ctx.log(f'{st.get("files")} fichier(s), {st.get("dirs")} dossier(s), {int(st.get("bytes", 0)) >> 20} Mio, '
                f'{st.get("skipped_existing")} existant(s) gardé(s), en {st.get("seconds")} s')
        for w in (st.get('warnings') or [])[:50]:
            ctx.log(f'avertissement : {w}')
        db.audit(ctx.session['actor'], '-', 'share.restore', r['name'],
                 {'point': p['id'], 'paths': pr['paths'][:20], 'dest': pr['dest'], 'overwrite': pr['overwrite']})
        return {k: st.get(k) for k in ('files', 'dirs', 'bytes', 'skipped_existing')} | \
            {'warnings': len(st.get('warnings') or [])}
    finally:
        demonter(d)


LIEN_TTL = 600
_liens: dict[str, dict] = {}


def creer_lien(pid: str, paths: list[str], actor: str) -> str:
    p = point_de(pid)
    paths = [x.strip('/') for x in paths]
    if not paths or any(not x or '..' in x.split('/') for x in paths):
        raise ShareError('chemins invalides')
    now = time.time()
    for k, v in list(_liens.items()):
        if v['exp'] < now:
            _liens.pop(k, None)
    tok = secrets.token_urlsafe(24)
    _liens[tok] = {'point': pid, 'paths': paths, 'exp': now + LIEN_TTL, 'actor': actor}
    db.audit(actor, '-', 'share.download', p['vm_name'], {'point': pid, 'paths': paths[:50]})
    return tok


def preparer(tok: str) -> tuple[str, str, str, str]:
    """Téléchargement : un fichier seul tel quel, sinon archive tar.gz (droits, dates, propriétaires numériques,
    attributs étendus en en-têtes PAX). Renvoie (fichier, nom proposé, type MIME, dossier temporaire à supprimer)."""
    l = _liens.get(tok)
    if not l or l['exp'] < time.time():
        raise ShareError('lien expiré')
    p = point_de(l['point'])
    repo = repos.get(p['repository_id'])
    repos.mount(repo)
    os.makedirs(config.TRAVAIL, exist_ok=True)
    tmp = tempfile.mkdtemp(dir=config.TRAVAIL, prefix='.partage-')
    try:
        dest = os.path.join(tmp, 'f')
        os.makedirs(dest)
        args = ['files', 'restore', '--vm', p['vm_uuid'], '--point', p['id'], '--dest', dest, '--no-owner']
        for x in l['paths']:
            args += ['--path', x]
        engine.run(repo, args)
        seul = os.path.join(dest, l['paths'][0])
        if len(l['paths']) == 1 and os.path.isfile(seul) and not os.path.islink(seul):
            return seul, os.path.basename(seul), 'application/octet-stream', tmp
        base = re.sub(r'[^A-Za-z0-9._-]', '_', f'{p["vm_name"]}-{p["id"]}')
        arc = os.path.join(tmp, base + '.tar.gz')
        with tarfile.open(arc, 'w:gz', format=tarfile.PAX_FORMAT) as t:
            for x in l['paths']:
                t.add(os.path.join(dest, x), arcname=x)
        return arc, base + '.tar.gz', 'application/gzip', tmp
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


def submit_verify(pid: str, actor: str) -> str:
    p = point_de(pid)
    return jobs.submit('partage-verification', f'test:{p["vm_uuid"]}', p['vm_name'], actor, {'point': pid})


@jobs.register('partage-verification')
def run_verify(ctx: jobs.Ctx) -> dict:
    p = point_de(ctx.params['point'])
    repo = repos.get(p['repository_id'])
    repos.mount(repo)
    db.x("UPDATE point SET verified='test en cours', verify_session=? WHERE id=?", (ctx.id, p['id']))
    try:
        v = engine.run(repo, ['files', 'verify', '--vm', p['vm_uuid'], '--point', p['id']], cancel=ctx.cancel,
                       ok_codes=(0, 2))
    except BaseException:
        db.x("UPDATE point SET verified='échec du test', verified_at=? WHERE id=?", (int(time.time()), p['id']))
        raise
    ok = bool(v.get('ok'))
    detail = {'files': v.get('files'), 'bytes': v.get('bytes'), 'chunks': v.get('chunks'), 'errors': v.get('errors')}
    db.x('UPDATE point SET verified=?, verified_at=?, verify_detail=? WHERE id=?',
         ('vérifié' if ok else 'échec du test', int(time.time()), json.dumps(detail), p['id']))
    ctx.log(f'{v.get("files")} fichiers et {v.get("chunks")} blocs relus et contrôlés : '
            + ('empreintes conformes' if ok else f'{len(v.get("errors") or [])} erreur(s)'))
    if not ok:
        db.alert('error', 'partage', p['vm_name'], f'vérification du point {p["id"]} en échec : '
                 f'{(v.get("errors") or ["?"])[0]}')
        raise RuntimeError('vérification en échec')
    return detail
