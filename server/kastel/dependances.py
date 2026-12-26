"""Paquets Debian et fichiers système apportés par le fichier de mise à jour (.kastel), installés hors ligne.

Une appliance déployée depuis une OVA ancienne n'a pas les paquets ajoutés à l'image depuis (0.1.0 : ni `login`, ni
`sudo`, ni `python3-ldap3`, ni `cifs-utils` / `smbclient`). Le fichier .kastel embarque donc, dans `kastel/deps/`,
les paquets .deb de l'image de la version qui ne sont pas dans l'image 0.1.0 ou n'y ont pas la même version
(`appliance/paquets-0.1.0.txt`), avec leur liste `kastel/deps/paquets.txt` (« nom version fichier » par ligne), et
dans `kastel/systeme/` le script d'installation des mises à jour (`kastel-maj`).

`installer()` (root, hors du bac à sable du service) :
- installe en une fois, par `apt-get install` sans aucune source (aucun accès réseau, dépendances résolues entre les
  paquets fournis et ceux déjà installés, rien n'est modifié si elles ne sont pas satisfaites), les paquets absents
  ou installés dans une version plus ancienne que celle fournie ;
- prépare le compte console kastel-ops (commande kastel-ctl, droit sudo limité, refus en SSH) ;
- remplace /usr/lib/kastel/kastel-maj par celui de la version (les mises à jour suivantes installent alors les
  paquets avant de redémarrer le service).

Appelé par kastel-maj (versions ≥ 0.3.1) avant le redémarrage du service, par kastel-premier à chaque démarrage, et
par le service lui-même quand la mise à jour a été installée par un kastel-maj plus ancien : il lance alors
`python3 -m kastel.dependances` dans une unité systemd transitoire (`systemd-run`), hors de son bac à sable."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time

from . import __version__, config

ICI = os.path.dirname(os.path.abspath(__file__))
DEPS = os.path.join(ICI, 'deps')
SYSTEME = os.path.join(ICI, 'systeme')
KASTEL_MAJ = '/usr/lib/kastel/kastel-maj'
SSHD = '/etc/ssh/sshd_config'
ISSUE_SYSTEME = '/etc/issue'
RESULTAT = 'dependances.json'
UNITE = 'kastel-dependances'


def journal(m: str) -> None:
    print(f'kastel-dependances: {m}', flush=True)


def fournis(deps: str = DEPS) -> list[tuple[str, str, str]]:
    """(nom, version, fichier) des paquets embarqués."""
    try:
        with open(os.path.join(deps, 'paquets.txt')) as f:
            lignes = f.read().splitlines()
    except OSError:
        return []
    out = []
    for l in lignes:
        c = l.split()
        if len(c) == 3 and '/' not in c[2] and c[2].endswith('.deb') and not set(c[2]) & set('%:'):
            out.append((c[0], c[1], c[2]))
    return out


def installes() -> dict[str, str]:
    """Paquets installés : nom → version (états « ii » seulement)."""
    r = subprocess.run(['dpkg-query', '-W', '-f', '${Package} ${Version} ${db:Status-Abbrev}\n'],
                       capture_output=True, text=True, check=False)
    out = {}
    for l in r.stdout.splitlines():
        c = l.split()
        if len(c) >= 3 and c[2] == 'ii':
            out[c[0]] = c[1]
    return out


def plus_ancienne(a: str, b: str) -> bool:
    return subprocess.run(['dpkg', '--compare-versions', a, 'lt', b], check=False).returncode == 0


def manquants(deps: str = DEPS, inst: dict[str, str] | None = None) -> list[tuple[str, str, str]]:
    """Paquets embarqués à installer : absents, ou installés dans une version plus ancienne."""
    if inst is None:
        inst = installes()
    out = []
    for nom, v, f in fournis(deps):
        if nom not in inst or (inst[nom] != v and plus_ancienne(inst[nom], v)):
            out.append((nom, v, f))
    return out


def systeme_a_jour() -> bool:
    """Compte console prêt et script de mise à jour identique à celui de la version."""
    from . import premier
    if not (os.path.exists(premier.CTL) and os.path.exists(premier.SUDOERS)):
        return False
    src = os.path.join(SYSTEME, 'kastel-maj')
    if os.path.exists(src):
        try:
            if open(src, 'rb').read() != open(KASTEL_MAJ, 'rb').read():
                return False
        except OSError:
            return False
    return True


def besoin(deps: str = DEPS) -> bool:
    return bool(manquants(deps)) or not systeme_a_jour()


def installer_paquets(liste: list[tuple[str, str, str]], deps: str = DEPS) -> str:
    if not liste:
        return 'paquets : rien à installer'
    fichiers = [os.path.join(deps, f) for _, _, f in liste]
    env = {**os.environ, 'DEBIAN_FRONTEND': 'noninteractive', 'PATH': '/usr/sbin:/usr/bin:/sbin:/bin'}
    # hors ligne : aucune source (« --no-download » n'est pas utilisable : avec des .deb locaux, apt-get 3.0 cherche
    # alors l'archive dans son cache et échoue, « Pathname to install is not absolute », essai réel)
    r = subprocess.run(['apt-get', 'install', '-y', '--no-install-recommends',
                        '-o', 'Dir::Etc::SourceList=/dev/null', '-o', 'Dir::Etc::SourceParts=/dev/null',
                        '-o', 'Dpkg::Options::=--force-confold', '-o', 'Dpkg::Options::=--force-confdef',
                        *fichiers], capture_output=True, text=True, env=env, timeout=1800)
    if r.returncode != 0:
        raise RuntimeError('apt-get install : ' + (r.stderr or r.stdout).strip()[-1500:])
    return 'paquets installés : ' + ', '.join(n for n, _, _ in liste)


def sshd_refuse_console() -> bool:
    """« DenyUsers kastel-ops » dans sshd_config (absent des images 0.1.0)."""
    try:
        txt = open(SSHD).read()
    except OSError:
        return False
    if any(l.split()[:2] == ['DenyUsers', 'kastel-ops'] for l in txt.splitlines()):
        return False
    with open(SSHD, 'a') as f:
        f.write('\n# compte console kastel-ops : console de la VM seulement\nDenyUsers kastel-ops\n')
    subprocess.run(['systemctl', 'try-reload-or-restart', 'ssh.service'], check=False, capture_output=True)
    return True


def installer(deps: str = DEPS) -> dict:
    """Paquets manquants, compte console, script de mise à jour. Exceptions : le paquet n'est pas installé."""
    from . import premier
    fait = []
    if sshd_refuse_console():
        fait.append('SSH refusé à kastel-ops')
    src = os.path.join(SYSTEME, 'kastel-maj')
    if os.path.exists(src) and (not os.path.exists(KASTEL_MAJ) or
                                open(src, 'rb').read() != open(KASTEL_MAJ, 'rb').read()):
        os.makedirs(os.path.dirname(KASTEL_MAJ), exist_ok=True)
        shutil.copy2(src, KASTEL_MAJ + '.part')
        os.chmod(KASTEL_MAJ + '.part', 0o755)
        os.replace(KASTEL_MAJ + '.part', KASTEL_MAJ)
        fait.append('script de mise à jour remplacé')
    fait.insert(0, installer_paquets(manquants(deps), deps))
    premier.console_prete()
    try:   # bannière de la console : version installée (sinon celle d'avant la mise à jour jusqu'au redémarrage)
        from . import cli
        if os.path.exists(ISSUE_SYSTEME) and open(ISSUE_SYSTEME).read() != '\n':
            with open(ISSUE_SYSTEME, 'w') as f:      # texte de 0.1.0 : tout est dans /etc/issue.d/kastel.issue
                f.write('\n')
        cli.ecrire_issue()
        fait.append('bannière de la console réécrite')
    except Exception as e:  # noqa: BLE001 - la bannière est refaite au prochain démarrage
        fait.append(f'bannière de la console non réécrite : {e}')
    reste = [n for n, _, _ in manquants(deps)]
    if reste:
        raise RuntimeError('paquets toujours absents après l\'installation : ' + ', '.join(reste))
    return {'version': __version__, 'etat': 'termine', 'fait': fait}


def ecrire_resultat(d: dict) -> None:
    d['fin'] = time.time()
    os.makedirs(config.VAR, exist_ok=True)
    with open(os.path.join(config.VAR, RESULTAT), 'w') as f:
        json.dump(d, f, ensure_ascii=False)


def resultat() -> dict | None:
    try:
        with open(os.path.join(config.VAR, RESULTAT)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def lancer_si_besoin() -> str | None:
    """Service (au démarrage, en tâche de fond) : installation dans une unité transitoire si quelque chose manque.
    Le service lui-même ne le peut pas : /home est masqué (ProtectHome) et il ne doit pas se redémarrer."""
    if not os.path.isdir(DEPS) and not os.path.isdir(SYSTEME):
        return None
    if not besoin():
        return None
    r = subprocess.run(['systemd-run', f'--unit={UNITE}', '--collect', '--quiet',
                        f'--setenv=PYTHONPATH={os.path.dirname(ICI)}', '/usr/bin/python3', '-m', 'kastel.dependances'],
                       capture_output=True, text=True, check=False, timeout=60)
    if r.returncode != 0:
        return 'systemd-run : ' + (r.stderr or r.stdout).strip()
    return 'lancé'


def main() -> int:
    try:
        d = installer()
        journal('; '.join(d['fait']))
    except Exception as e:  # noqa: BLE001 - rendu dans le journal, le résultat et une alerte
        d = {'version': __version__, 'etat': 'echec', 'erreur': str(e)[:2000]}
        journal(f'échec : {e}')
        try:
            from . import db
            db.init()
            db.alert('error', 'systeme', 'dependances', f'paquets de la version {__version__} non installés : {str(e)[:400]}')
        except Exception:  # noqa: BLE001
            pass
    ecrire_resultat(d)
    return 0 if d['etat'] == 'termine' else 1


if __name__ == '__main__':
    sys.exit(main())
