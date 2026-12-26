"""Administration commune des applis locales (docs/socle-administration-applis.md, kastel 0.2.0) : Active Directory
(LDAPS), alertes par e-mail, Système (machine, réseau, certificat, alimentation), Mises à jour, Journaux, Mon compte,
ordre des menus. Aucune commande système réelle (config.SIMULATION) ni annuaire réel (ad.authenticate simulé)."""
import os
import re
import tarfile
import io
import time

import pytest
from fastapi.testclient import TestClient

from kastel import ad, alertes, auth, config, db, premier

PW = 'motdepasse-essai-12'
RACINE = os.path.join(os.path.dirname(__file__), '..', '..')


@pytest.fixture()
def env(fresh_db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'SIMULATION', True)
    monkeypatch.setattr(config, 'ISSUE', str(tmp_path / 'kastel.issue'))
    monkeypatch.setattr(config, 'VAR', str(tmp_path))
    auth._fails.clear()
    auth._used_codes.clear()
    alertes._envoyes.clear()
    premier.admin_ovf({'kastel.admin_user': 'kastel-admin', 'kastel.admin_password': PW, 'kastel.admin_totp': 'false'},
                      console=False)
    from kastel.app import app
    c = TestClient(app, base_url='https://testserver')
    assert c.post('/api/v1/auth/login', json={'username': 'kastel-admin', 'password': PW}).status_code == 200
    c.headers['x-csrf-token'] = c.get('/api/v1/me').json()['csrf']
    return c


AD = {'enabled': True, 'servers': ['ldaps://dc01.exemple.lan:636', 'ldaps://dc02.exemple.lan'], 'base_dn': 'DC=exemple,DC=lan',
      'bind_dn': 'svc-kastel@exemple.lan', 'bind_password': 'liaison-essai',
      'roles': {'admin': ['dl-kastel-fc'], 'operator': ['dl-kastel-rw'], 'reader': ['dl-kastel-ro']}}


# ------------------------------------------------------------------------------------------------ Active Directory
def test_ad_reglage_valide_et_secret_jamais_relu(env):
    assert env.put('/api/v1/access/ad', json={**AD, 'servers': ['http://dc01']}).status_code == 400
    assert env.put('/api/v1/access/ad', json={**AD, 'ca_pem': 'pas un certificat'}).status_code == 400
    sans = {**AD, 'bind_password': None}
    assert env.put('/api/v1/access/ad', json=sans).json()['detail'].startswith('mot de passe du compte de liaison')
    r = env.put('/api/v1/access/ad', json=AD)
    assert r.status_code == 200, r.text
    a = env.get('/api/v1/access').json()
    assert a['methods'] == {'oidc': False, 'ad': True, 'local': True}
    assert a['ad']['bind_password_set'] is True and 'liaison-essai' not in str(a)
    assert a['ad']['servers'] == ['ldaps://dc01.exemple.lan:636', 'ldaps://dc02.exemple.lan']
    assert {'local', 'tokens', 'ssh', 'oidc'} <= set(a)
    assert env.get('/api/v1/auth/methods').json()['ad'] is True


def test_ad_connexion_groupes_roles_et_reauth(env, monkeypatch):
    env.put('/api/v1/access/ad', json=AD)

    def faux(username, password, c=None):
        if password != 'mdp-ad-juste':
            from fastapi import HTTPException
            raise HTTPException(401, 'Identifiant, mot de passe ou code refusé.')
        return username.lower(), {'jdupont': ['Domain Users', 'dl-kastel-fc'], 'lecteur': ['dl-kastel-ro'],
                                   'invite': ['Domain Users']}[username.lower()]
    monkeypatch.setattr(ad, 'authenticate', faux)
    c = TestClient(env.app, base_url='https://testserver')
    assert c.post('/api/v1/auth/login', json={'username': 'jdupont', 'password': 'faux'}).status_code == 401
    assert c.post('/api/v1/auth/login', json={'username': 'invite', 'password': 'mdp-ad-juste'}).status_code == 403
    r = c.post('/api/v1/auth/login', json={'username': 'JDupont', 'password': 'mdp-ad-juste'})
    assert r.status_code == 200 and r.json()['source'] == 'ad'
    me = c.get('/api/v1/me').json()
    assert (me['name'], me['role'], me['source'], me['totp']) == ('jdupont', 'admin', 'ad', False)
    assert me['groups'] == ['dl-kastel-fc']          # seuls les groupes qui donnent un rôle restent en session
    lec = TestClient(env.app, base_url='https://testserver')
    assert lec.post('/api/v1/auth/login', json={'username': 'lecteur', 'password': 'mdp-ad-juste'}).status_code == 200
    assert lec.get('/api/v1/me').json()['role'] == 'reader'
    assert lec.get('/api/v1/access').status_code == 403  # lecture seule : pas d'administration
    # opération destructive : mot de passe AD à la place du code
    h = {'x-csrf-token': me['csrf']}
    assert c.post('/api/v1/points/inconnu/delete', json={'totp': 'faux'}, headers=h).status_code == 401
    assert c.post('/api/v1/points/inconnu/delete', json={'totp': 'mdp-ad-juste'}, headers=h).status_code != 401
    # le compte local reste prioritaire (secours) même AD actif
    assert TestClient(env.app, base_url='https://testserver').post(
        '/api/v1/auth/login', json={'username': 'kastel-admin', 'password': PW}).status_code == 200
    # AD désactivé : la session AD tombe
    env.put('/api/v1/access/ad', json={'enabled': False})
    assert c.get('/api/v1/me').status_code in (401, 403)
    actions = [r['action'] for r in db.q('SELECT action FROM audit')]
    assert 'login.ad' in actions and 'access.ad' in actions


def test_ad_test_sans_reglage(env):
    assert env.post('/api/v1/access/ad/test', json={}).status_code == 400


# ------------------------------------------------------------------------------------------------ alertes e-mail
def test_alertes_email_reglage_essai_et_envoi(env):
    assert env.put('/api/v1/alerts', json={'enabled': True, 'host': 'smtp.exemple.lan'}).status_code == 400
    assert env.put('/api/v1/alerts', json={'recipients': ['pas-une-adresse']}).status_code == 400
    r = env.put('/api/v1/alerts', json={'enabled': True, 'provider': 'relay', 'host': 'smtp.exemple.lan', 'port': 25,
                                        'security': 'none', 'sender': 'kastel@exemple.lan', 'password': 'smtp-secret',
                                        'recipients': ['exploitation@exemple.lan'], 'min_level': 'warning'})
    assert r.status_code == 200, r.text
    pub = env.get('/api/v1/alerts/email').json()
    assert pub['password_set'] is True and 'smtp-secret' not in str(pub)
    t = env.post('/api/v1/alerts/test', json={'to': 'essai@exemple.lan'}).json()
    assert t['recipients'] == ['essai@exemple.lan'] and t['server'] == 'smtp.exemple.lan:25'
    assert 'essai' in alertes._envoyes[-1]['Subject'].lower()
    n = len(alertes._envoyes)
    db.alert('info', 'sauvegarde', 'vm-a', 'information sans envoi')
    assert len(alertes._envoyes) == n
    db.alert('error', 'sauvegarde', 'vm-a', 'échec de la sauvegarde')
    assert len(alertes._envoyes) == n + 1 and 'vm-a' in alertes._envoyes[-1]['Subject']
    db.alert('error', 'sauvegarde', 'vm-a', 'échec de la sauvegarde')   # alerte déjà ouverte : pas de second e-mail
    assert len(alertes._envoyes) == n + 1
    # préréglage Microsoft 365
    env.put('/api/v1/alerts', json={'provider': 'microsoft365'})
    assert env.get('/api/v1/alerts/email').json()['host'] == 'smtp.office365.com'
    assert isinstance(env.get('/api/v1/alerts').json(), list)       # liste des alertes inchangée


# ------------------------------------------------------------------------------------------------ système
def test_systeme_machine_reseau_certificat(env, tmp_path, monkeypatch):
    s = env.get('/api/v1/system').json()
    assert {'hostname', 'os', 'version', 'network', 'certificate', 'update', 'ntp'} <= set(s)
    assert env.put('/api/v1/system/host', json={'hostname': 'Pas_Valide'}).status_code == 400
    assert env.put('/api/v1/system/host', json={'ntp': ['ntp ; rm']}).status_code == 400
    r = env.put('/api/v1/system/host', json={'hostname': 'kastel-02', 'timezone': 'Europe/Paris',
                                             'ntp': ['192.0.2.123', 'pool.ntp.org']})
    assert r.status_code == 200, r.text
    assert db.get_setting('config_system')['ntp'] == ['192.0.2.123', 'pool.ntp.org']
    assert env.put('/api/v1/system/network', json={'mode': 'static', 'address': '192.0.2.20'}).status_code == 400
    assert env.put('/api/v1/system/network', json={'mode': 'static', 'address': '192.0.2.20/24',
                                                   'gateway': '192.0.2.254', 'dns': ['192.0.2.1']}).status_code == 200
    # les valeurs posées dans l'interface priment sur l'OVF au démarrage suivant
    p = premier.proprietes_effectives({'kastel.hostname': 'ovf', 'kastel.ip': '', 'kastel.ntp': 'ovf.ntp'},
                                      db.get_setting('config_system'),
                                      db.get_setting('config_network')['management'])
    assert (p['kastel.hostname'], p['kastel.ip'], p['kastel.gateway'], p['kastel.ntp']) == \
        ('kastel-02', '192.0.2.20/24', '192.0.2.254', '192.0.2.123 pool.ntp.org')
    # certificat : régénération puis import d'une paire valide ; clé qui ne correspond pas refusée
    monkeypatch.setattr(config, 'TLS_CERT', str(tmp_path / 'tls.crt'))
    monkeypatch.setattr(config, 'TLS_KEY', str(tmp_path / 'tls.key'))
    c = env.post('/api/v1/system/tls/selfsigned').json()['certificate']
    assert c['self_signed'] is True and re.fullmatch(r'([0-9A-F]{2}:){31}[0-9A-F]{2}', c['sha256'])
    crt, key = open(config.TLS_CERT).read(), open(config.TLS_KEY).read()
    assert env.put('/api/v1/system/tls', json={'certificate': crt, 'key': key}).status_code == 200
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    autre = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    assert env.put('/api/v1/system/tls', json={'certificate': crt, 'key': autre}).status_code == 400
    assert env.get('/api/v1/system/tls').json()['sha256'] == c['sha256']


def test_alimentation_reauth_et_sessions(env):
    assert env.post('/api/v1/system/power', json={'action': 'reboot', 'totp': 'faux'}).status_code == 401
    assert env.post('/api/v1/system/power', json={'action': 'formater', 'totp': PW}).status_code == 400
    assert env.post('/api/v1/system/power', json={'action': 'reboot', 'totp': PW}).json() == {'ok': True, 'action': 'reboot'}


# ------------------------------------------------------------------------------------------------ journaux, MAJ
def test_journaux_syslog_et_paquet_support(env):
    assert env.post('/api/v1/logs/syslog/test').status_code == 400
    assert env.put('/api/v1/logs/syslog', json={'host': '192.0.2.5', 'port': 514, 'protocol': 'udp'}).status_code == 200
    assert env.get('/api/v1/logs/syslog').json()['host'] == '192.0.2.5'
    assert env.post('/api/v1/logs/syslog/test').json()['server'] == '192.0.2.5:514/udp'
    env.put('/api/v1/alerts', json={'password': 'smtp-secret-paquet'})
    r = env.get('/api/v1/logs/bundle')
    assert r.status_code == 200 and r.headers['content-type'] == 'application/gzip'
    t = tarfile.open(fileobj=io.BytesIO(r.content))
    noms = [os.path.basename(n) for n in t.getnames()]
    assert {'version.txt', 'reglages.json', 'audit-verify.json'} <= set(noms)
    tout = b''.join(t.extractfile(m).read() for m in t.getmembers())
    assert b'smtp-secret-paquet' not in tout and PW.encode() not in tout


def test_mises_a_jour(env):
    u = env.get('/api/v1/updates').json()
    assert u['version'] and u['releases'].endswith('/releases')
    assert env.post('/api/v1/updates/upload?filename=x.txt', content=b'x').status_code == 400


# ------------------------------------------------------------------------------------------------ mon compte
def test_mon_compte_mot_de_passe_et_totp(env):
    assert env.post('/api/v1/me/password', json={'current': 'faux', 'new': 'nouveau-mdp-1234'}).status_code == 400
    assert env.post('/api/v1/me/password', json={'current': PW, 'new': 'court'}).status_code == 400
    assert env.post('/api/v1/me/password', json={'current': PW, 'new': 'nouveau-mdp-1234'}).status_code == 200
    s = env.post('/api/v1/me/totp/start').json()
    assert s['qr_svg'].startswith('<svg')
    assert env.post('/api/v1/me/totp/enable', json={'code': '000000'}).status_code == 400
    assert env.post('/api/v1/me/totp/enable', json={'code': auth.totp_at(s['secret'], int(time.time()))}).json()['totp']
    assert env.get('/api/v1/me').json()['totp'] is True
    c = TestClient(env.app, base_url='https://testserver')
    assert c.post('/api/v1/auth/login', json={'username': 'kastel-admin', 'password': 'nouveau-mdp-1234'}).json()[
        'detail'] == auth.MSG_TOTP_REQUIS
    auth._used_codes.clear()
    assert env.post('/api/v1/me/totp/disable', json={'code': auth.totp_at(s['secret'], int(time.time()) + 30)}).json() == \
        {'ok': True, 'totp': False}
    assert c.post('/api/v1/auth/login', json={'username': 'kastel-admin', 'password': 'nouveau-mdp-1234'}).status_code == 200


# ------------------------------------------------------------------------------------------------ menus
def test_ordre_des_menus_administration():
    js = open(os.path.join(RACINE, 'server', 'kastel', 'static', 'app.js'), encoding='utf-8').read()
    bloc = js[js.index('K.SECTIONS = ['):js.index('];\nK.section')]
    adm = re.findall(r"key: '([a-z]+)'[^\n]*group: 'Administration'", bloc)
    assert adm == ['access', 'settings', 'system', 'updates', 'config', 'alerts', 'logs', 'audit', 'ports', 'about']
    icones = dict(re.findall(r"key: '([a-z]+)'[^\n]*icon: '([a-z-]+)'[^\n]*group: 'Administration'", bloc))
    assert icones == {'access': 'shield-check', 'settings': 'settings', 'system': 'server-cog', 'updates': 'circle-arrow-up',
                      'config': 'archive', 'alerts': 'bell', 'logs': 'file-text', 'audit': 'scroll-text',
                      'ports': 'ethernet-port', 'about': 'info'}
    svg = open(os.path.join(RACINE, 'server', 'kastel', 'static', 'icons.svg'), encoding='utf-8').read()
    for i in set(icones.values()) | {'mail', 'send', 'shield-off', 'user-cog'}:
        assert f'id="i-{i}"' in svg, i
