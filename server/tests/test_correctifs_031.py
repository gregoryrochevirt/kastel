"""Non-régression des défauts corrigés en 0.3.1 :
- compte console kastel-ops resté verrouillé quand l'administrateur est créé avec le code d'enrôlement ;
- mise à jour depuis 0.1.0 par fichier .kastel sans les paquets ajoutés depuis à l'image (login, sudo, python3-ldap3,
  cifs-utils, smbclient)."""
import hashlib
import importlib.util
import io
import os
import subprocess
import tarfile
import time

import pytest
from fastapi.testclient import TestClient

from kastel import auth, cli, config, dependances, premier

RACINE = os.path.join(os.path.dirname(__file__), '..', '..')
PW = 'motdepasse-essai-12'


@pytest.fixture()
def env(fresh_db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'ISSUE', str(tmp_path / 'kastel.issue'))
    monkeypatch.setattr(config, 'VAR', str(tmp_path))
    auth._fails.clear()
    auth._used_codes.clear()
    import pwd
    vrai = pwd.getpwnam
    monkeypatch.setattr(pwd, 'getpwnam', lambda n: object() if n == premier.CONSOLE else vrai(n))
    appels = []
    monkeypatch.setattr(premier, 'mot_de_passe_console', lambda pw: appels.append(pw) or
                        f'compte console {premier.CONSOLE} : même mot de passe')
    etat = {'verrouille': True}
    monkeypatch.setattr(premier, 'console_sans_mot_de_passe', lambda: etat['verrouille'])
    from kastel.app import app
    c = TestClient(app, base_url='https://testserver')
    c.appels, c.etat = appels, etat
    return c


def code(sec):
    return auth.totp_at(sec, int(time.time()))


# ------------------------------------------------------------------------------------------- compte console
def test_console_prend_le_mot_de_passe_de_l_assistant_sans_totp(env):
    c = cli.enroll_code(new=True)
    env.post('/api/v1/setup', json={'code': 'FFFF-FFFF-FFFF-FFFF', 'username': 'kastel-admin', 'password': PW})
    assert env.appels == []                                  # code faux : console inchangée
    r = env.post('/api/v1/setup', json={'code': c, 'username': 'kastel-admin', 'password': PW,
                                        'totp_enabled': False})
    assert r.json()['ok'] is True
    assert env.appels == [PW]
    from kastel import db
    assert db.q("SELECT result FROM audit WHERE action='console.mot_de_passe'")[0]['result'] == 'ok'


def test_console_prend_le_mot_de_passe_de_l_assistant_avec_totp(env):
    c = cli.enroll_code(new=True)
    r = env.post('/api/v1/setup', json={'code': c, 'username': 'kastel-admin', 'password': PW}).json()
    assert env.appels == [PW]
    assert env.post('/api/v1/setup/confirm', json={'username': 'kastel-admin',
                                                   'totp': code(r['secret'])}).json()['totp'] is True


def test_console_apres_reset_admin_prend_le_nouveau_mot_de_passe(env):
    premier.admin_ovf({'kastel.admin_password': PW}, console=False)
    nouveau = cli.reset_admin()
    env.post('/api/v1/setup', json={'code': nouveau, 'username': 'kastel-admin', 'password': PW + '-b',
                                    'totp_enabled': False})
    assert env.appels == [PW + '-b']


def test_console_verrouillee_prend_le_mot_de_passe_du_premier_admin_connecte(env):
    # appliance mise à jour depuis 0.1.0 : administrateur enrôlé par code, kastel-ops créé verrouillé ensuite
    premier.admin_ovf({'kastel.admin_password': PW}, console=False)
    assert env.post('/auth/login', json={'username': 'kastel-admin', 'password': PW}).status_code == 200
    assert env.appels == [PW]
    env.etat['verrouille'] = False                           # déjà un mot de passe : la connexion n'y touche plus
    assert env.post('/auth/login', json={'username': 'kastel-admin', 'password': PW}).status_code == 200
    assert env.appels == [PW]


def test_console_jamais_par_un_compte_non_administrateur(env):
    from kastel import db
    db.x('INSERT INTO local_user(username, pw_hash, role, created, disabled) VALUES(?,?,?,?,0)',
         ('lecteur', auth.hash_password(PW), 'reader', int(time.time())))
    auth.marquer_sans_totp('lecteur', True)
    assert env.post('/auth/login', json={'username': 'lecteur', 'password': PW}).status_code == 200
    assert env.appels == []


def test_console_suit_le_changement_de_mot_de_passe_admin(env):
    premier.admin_ovf({'kastel.admin_password': PW}, console=False)
    env.etat['verrouille'] = False
    env.post('/auth/login', json={'username': 'kastel-admin', 'password': PW})
    env.headers['x-csrf-token'] = env.get('/api/v1/me').json()['csrf']
    r = env.post('/api/v1/me/password', json={'current': PW, 'new': PW + '-nouveau'})
    assert r.status_code == 200, r.text
    assert env.appels == [PW + '-nouveau']


def test_console_sans_mot_de_passe_lit_passwd_s(monkeypatch):
    sorties = iter(['kastel-ops L 2026-12-26 0 99999 7 -1\n', 'kastel-ops NP 2026-12-26 0 99999 7 -1\n',
                    'kastel-ops P 2026-12-26 0 99999 7 -1\n'])
    monkeypatch.setattr(premier.subprocess, 'run', lambda *a, **k: subprocess.CompletedProcess(a, 0, next(sorties), ''))
    assert [premier.console_sans_mot_de_passe() for _ in range(3)] == [True, True, False]


# ------------------------------------------------------------------------------------------- paquets embarqués
def _deps(tmp_path, lignes):
    d = tmp_path / 'deps'
    d.mkdir()
    (d / 'paquets.txt').write_text(''.join(f'{n} {v} {n}.deb\n' for n, v in lignes))
    for n, v in lignes:
        (d / f'{n}.deb').write_bytes(b'!<arch>\n')
    return str(d)


def test_image_010_sans_les_paquets_ajoutes_depuis():
    noms = {l.split()[0] for l in open(os.path.join(RACINE, 'appliance', 'paquets-0.1.0.txt'))}
    assert 'python3-fastapi' in noms and 'nfs-common' in noms
    for p in ('login', 'sudo', 'python3-ldap3', 'cifs-utils', 'smbclient'):
        assert p not in noms


def test_manquants_absents_ou_plus_anciens(tmp_path):
    d = _deps(tmp_path, [('sudo', '1.9.16p2-3'), ('login', '1:4.17.4-2'), ('python3-ldap3', '2.9.1-2'),
                         ('libc6', '2.41-12')])
    inst = {'login': '1:4.17.4-2', 'libc6': '2.41-11', 'python3-ldap3': '2.9.1-3'}
    assert [n for n, _, _ in dependances.manquants(d, inst)] == ['sudo', 'libc6']


def test_fournis_ignore_les_lignes_douteuses(tmp_path):
    d = tmp_path / 'deps'
    d.mkdir()
    (d / 'paquets.txt').write_text('sudo 1 ../../etc/x.deb\nsudo 1 sudo.deb\nmal\nlogin 2 login.txt\n'
                                   'login 1:4 login_1%3a4_amd64.deb\n')
    assert dependances.fournis(str(d)) == [('sudo', '1', 'sudo.deb')]


def test_installer_hors_ligne_console_ssh_et_script(tmp_path, monkeypatch):
    d = _deps(tmp_path, [('sudo', '1.9.16p2-3'), ('login', '1:4.17.4-2')])
    sysd = tmp_path / 'systeme'
    sysd.mkdir()
    (sysd / 'kastel-maj').write_text('#!/usr/bin/python3\n# nouveau\n')
    monkeypatch.setattr(dependances, 'SYSTEME', str(sysd))
    monkeypatch.setattr(dependances, 'KASTEL_MAJ', str(tmp_path / 'usr-lib' / 'kastel-maj'))
    sshd = tmp_path / 'sshd_config'
    sshd.write_text('PasswordAuthentication no\n')
    monkeypatch.setattr(dependances, 'SSHD', str(sshd))
    issue = tmp_path / 'issue'
    issue.write_text('\nkastel\nAdministration : https://\\4/\n\n')      # /etc/issue d'une image 0.1.0
    monkeypatch.setattr(dependances, 'ISSUE_SYSTEME', str(issue))
    inst = {}
    cmds = []

    def run(cmd, **k):
        cmds.append(cmd)
        if cmd[0] == 'apt-get':
            assert 'Dir::Etc::SourceList=/dev/null' in cmd and 'Dir::Etc::SourceParts=/dev/null' in cmd
            assert '--no-download' not in cmd       # apt-get 3.0 + .deb locaux : « Pathname to install is not absolute »
            assert k['env']['DEBIAN_FRONTEND'] == 'noninteractive'
            inst.update({'sudo': '1.9.16p2-3', 'login': '1:4.17.4-2'})
        return subprocess.CompletedProcess(cmd, 0, '', '')
    monkeypatch.setattr(dependances.subprocess, 'run', run)
    monkeypatch.setattr(dependances, 'installes', lambda: dict(inst))
    console = []
    monkeypatch.setattr(premier, 'console_prete', lambda: console.append(1))
    from kastel import cli
    monkeypatch.setattr(cli, 'ecrire_issue', lambda: console.append('bannière'))
    r = dependances.installer(d)
    apt = [c for c in cmds if c[0] == 'apt-get']
    assert len(apt) == 1 and apt[0][-2:] == [os.path.join(d, 'sudo.deb'), os.path.join(d, 'login.deb')]
    assert console == [1, 'bannière']           # bannière « kastel 0.1.0 » restée après la mise à jour (essai réel)
    assert 'DenyUsers kastel-ops' in sshd.read_text()
    assert issue.read_text() == '\n'                         # ancienne bannière 0.1.0 retirée (essai réel)
    assert open(dependances.KASTEL_MAJ).read().endswith('# nouveau\n')
    assert os.stat(dependances.KASTEL_MAJ).st_mode & 0o777 == 0o755
    assert r['etat'] == 'termine'
    # deuxième passage : rien à refaire
    cmds.clear()
    r = dependances.installer(d)
    assert not [c for c in cmds if c[0] == 'apt-get']
    assert r['fait'] == ['paquets : rien à installer', 'bannière de la console réécrite']
    assert sshd.read_text().count('DenyUsers kastel-ops') == 1


def test_installer_echec_apt_rapporte(tmp_path, monkeypatch):
    d = _deps(tmp_path, [('sudo', '1.9.16p2-3')])
    monkeypatch.setattr(dependances, 'SSHD', str(tmp_path / 'absent'))
    monkeypatch.setattr(dependances, 'SYSTEME', str(tmp_path / 'absent'))
    monkeypatch.setattr(dependances, 'installes', lambda: {})
    monkeypatch.setattr(dependances.subprocess, 'run', lambda cmd, **k: subprocess.CompletedProcess(
        cmd, 100, '', 'E: Unmet dependencies'))
    with pytest.raises(RuntimeError, match='Unmet dependencies'):
        dependances.installer(d)


def test_service_lance_l_installation_dans_une_unite_transitoire(tmp_path, monkeypatch):
    monkeypatch.setattr(dependances, 'DEPS', _deps(tmp_path, [('sudo', '1.9.16p2-3')]))
    monkeypatch.setattr(dependances, 'besoin', lambda deps=None: True)
    cmds = []
    monkeypatch.setattr(dependances.subprocess, 'run', lambda cmd, **k: cmds.append(cmd) or
                        subprocess.CompletedProcess(cmd, 0, '', ''))
    assert dependances.lancer_si_besoin() == 'lancé'
    assert cmds[0][0] == 'systemd-run' and '--unit=kastel-dependances' in cmds[0]
    assert cmds[0][-2:] == ['-m', 'kastel.dependances']
    monkeypatch.setattr(dependances, 'besoin', lambda deps=None: False)
    cmds.clear()
    assert dependances.lancer_si_besoin() is None and cmds == []


def _archive(v, extra):
    fichiers = {'kastel/VERSION': v.encode() + b'\n', 'kastel/__init__.py': b'', **extra}
    sums = ''.join(f'{hashlib.sha256(b).hexdigest()}  {n}\n' for n, b in sorted(fichiers.items()))
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as t:
        for n, b in [('SHA256SUMS', sums.encode()), *sorted(fichiers.items())]:
            i = tarfile.TarInfo(n)
            i.size = len(b)
            t.addfile(i, io.BytesIO(b))
    return buf.getvalue()


def test_fichier_avec_paquets_accepte_par_le_controle_de_0_1_0():
    """Le contrôle qui s'applique est celui de la version installée : celui de 0.1.0 doit accepter kastel/deps."""
    src = subprocess.run(['git', '-C', RACINE, 'show', 'v0.1.0:server/kastel/maj.py'], capture_output=True,
                         text=True).stdout
    if not src:
        pytest.skip('historique git absent')
    src = src.replace('from . import __version__, config', '__version__, config = "0.1.0", None')
    spec = importlib.util.spec_from_loader('maj010', loader=None)
    maj010 = importlib.util.module_from_spec(spec)
    exec(compile(src, 'maj-0.1.0.py', 'exec'), maj010.__dict__)
    data = _archive('0.3.1', {'kastel/deps/paquets.txt': b'sudo 1 sudo_1_amd64.deb\n',
                              'kastel/deps/sudo_1_amd64.deb': b'!<arch>\n',
                              'kastel/systeme/kastel-maj': b'#!/usr/bin/python3\n'})
    assert maj010.controler(data, 'kastel-0.3.1.kastel') == '0.3.1'
    from kastel import maj
    assert maj.controler(data, 'kastel-0.3.1.kastel') == '0.3.1'


def test_construction_embarque_les_paquets_et_kastel_maj_les_installe():
    b = open(os.path.join(RACINE, 'appliance', 'build-ova.sh')).read()
    assert '--skip=essential/unlink' in b and 'sync-out /var/cache/apt/archives' in b
    assert b.index('sync-out /var/cache/apt/archives') < b.index('configurer-systeme.sh $V')   # avant apt-get clean
    assert 'for p in login sudo python3-ldap3 cifs-utils smbclient' in b
    assert b.index('kastel/deps') < b.index('PAQ="kastel-$V.kastel"')
    assert 'f="$n.deb"' in b           # « login_1%3a4…deb » : apt-get refusait le chemin (essai réel 0.1.0 → 0.3.1)
    m = open(os.path.join(RACINE, 'appliance', 'kastel-maj')).read()
    assert "'-m', 'kastel.dependances'" in m
    assert m.index('kastel.dependances') < m.index("systemctl', 'restart'")
    p = open(os.path.join(RACINE, 'server', 'kastel', 'premier.py')).read()
    assert 'dependances.besoin()' in p
