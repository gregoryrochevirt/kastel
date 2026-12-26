"""Accès administrateur (règle commune des appliances, 0.2.0) : propriétés OVF, compte de l'OVF avec ou sans double
authentification, code d'enrôlement, connexion, ré-authentification, bannière de la console, reset-admin."""
import importlib.util
import os
import re
import time
import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from kastel import auth, cli, config, premier

RACINE = os.path.join(os.path.dirname(__file__), '..', '..')
PW = 'motdepasse-essai-12'


@pytest.fixture()
def env(fresh_db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'ISSUE', str(tmp_path / 'kastel.issue'))
    monkeypatch.setattr(config, 'VAR', str(tmp_path))
    auth._fails.clear()
    auth._used_codes.clear()
    from kastel.app import app
    return TestClient(app, base_url='https://testserver')


def code(sec):
    return auth.totp_at(sec, int(time.time()))


def banniere():
    return open(config.ISSUE, encoding='utf-8').read()


# ------------------------------------------------------------------------------------------------ OVF
def test_ovf_proprietes_communes_et_traduction():
    spec = importlib.util.spec_from_file_location('ovf', os.path.join(RACINE, 'appliance', 'ovf.py'))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    txt = m.ovf('0.2.0', __file__, 10, 100)
    ns = {'o': 'http://schemas.dmtf.org/ovf/envelope/1'}
    o = '{http://schemas.dmtf.org/ovf/envelope/1}'
    racine = ET.fromstring(txt)
    assert racine.get('{http://www.w3.org/XML/1998/namespace}lang') == 'fr-FR'
    ps = racine.find('.//o:ProductSection', ns)
    ordre, cats = [], []
    for e in ps:
        if e.tag == o + 'Category':
            cats.append(e.text)
        elif e.tag == o + 'Property':
            ordre.append(e.get(o + 'key'))
    assert ordre == ['kastel.hostname', 'kastel.ntp', 'kastel.ip', 'kastel.gateway', 'kastel.dns', 'kastel.domain',
                     'kastel.admin_user', 'kastel.admin_password', 'kastel.admin_totp', 'kastel.ssh_key']
    assert cats == ['Système', 'Réseau', 'Compte administrateur', 'Maintenance']
    props = {p.get(o + 'key'): p for p in ps.iter(o + 'Property')}
    assert props['kastel.admin_totp'].get(o + 'type') == 'boolean'
    assert props['kastel.admin_totp'].get(o + 'value') == 'false'
    assert props['kastel.admin_user'].get(o + 'value') == 'kastel-admin'
    assert props['kastel.admin_password'].get(o + 'password') == 'true'
    assert 'MinLen' not in (props['kastel.admin_password'].get(o + 'qualifiers') or '')
    ids = {e.get(o + 'msgid') for e in ps.iter() if e.get(o + 'msgid')}
    en = racine.find('o:Strings', ns)
    assert en.get('{http://www.w3.org/XML/1998/namespace}lang') == 'en-US'
    assert ids == {m.get(o + 'msgid') for m in en}
    assert any(m.text == 'Enable two-factor authentication (TOTP)' for m in en)


# ------------------------------------------------------------------------------------------------ compte de l'OVF
def test_ovf_sans_totp_connexion_par_mot_de_passe(env):
    r = premier.admin_ovf({'kastel.admin_user': 'kastel-admin', 'kastel.admin_password': PW,
                           'kastel.admin_totp': 'false'}, console=False)
    assert 'sans double authentification' in r
    assert env.get('/api/v1/setup').json()['needs_enrollment'] is False
    assert env.post('/auth/login', json={'username': 'kastel-admin', 'password': 'faux-mot-de-passe'}).json()[
        'detail'] == 'Identifiant, mot de passe ou code refusé.'
    assert env.post('/auth/login', json={'username': 'kastel-admin', 'password': PW}).status_code == 200
    me = env.get('/api/v1/me').json()
    assert me['totp'] is False and me['role'] == 'admin'
    # opération destructive : mot de passe du compte à la place du code
    h = {'x-csrf-token': me['csrf']}
    assert env.post('/api/v1/points/inconnu/delete', json={'totp': 'mauvais'}, headers=h).status_code == 401
    assert env.post('/api/v1/points/inconnu/delete', json={'totp': PW}, headers=h).status_code != 401
    cli.ecrire_issue()
    b = banniere()
    assert 'Compte administrateur / administrator account : kastel-admin' in b
    assert 'enrolment code' not in b
    assert 'sudo kastel-ctl reset-admin' in b and 'kastel-ops' in b


def test_ovf_avec_totp_qr_puis_code_exige(env):
    premier.admin_ovf({'kastel.admin_user': 'adm-essai', 'kastel.admin_password': PW, 'kastel.admin_totp': 'True'},
                      console=False)
    s = env.get('/api/v1/setup').json()
    assert s['needs_enrollment'] is True and s['pending_admin'] == 'adm-essai'
    # pas de connexion tant que la double authentification n'est pas enrôlée
    assert env.post('/auth/login', json={'username': 'adm-essai', 'password': PW}).status_code == 401
    assert env.post('/api/v1/setup', json={'username': 'adm-essai', 'password': 'pas-le-bon-mdp'}).status_code == 401
    r = env.post('/api/v1/setup', json={'username': 'adm-essai', 'password': PW}).json()
    assert r['qr_svg'].startswith('<svg') and r['uri'].startswith('otpauth://totp/kastel')
    assert env.post('/api/v1/setup/confirm', json={'username': 'adm-essai', 'totp': '000000'}).json()[
        'detail'] == 'Code incorrect : vérifier l\'heure du téléphone, puis réessayer.'
    ok = env.post('/api/v1/setup/confirm', json={'username': 'adm-essai', 'totp': code(r['secret'])})
    assert ok.json() == {'ok': True, 'totp': True}
    assert env.get('/api/v1/me').json()['totp'] is True
    env.cookies.clear()
    auth._used_codes.clear()
    d = env.post('/auth/login', json={'username': 'adm-essai', 'password': PW})
    assert d.status_code == 401 and d.json()['detail'] == auth.MSG_TOTP_REQUIS
    assert env.post('/auth/login', json={'username': 'adm-essai', 'password': PW, 'totp': '123456'}).json()[
        'detail'] == auth.MSG_TOTP_FAUX
    assert env.post('/auth/login', json={'username': 'adm-essai', 'password': PW,
                                         'totp': code(r['secret'])}).status_code == 200


def test_ovf_mot_de_passe_refuse_code_d_enrolement(env):
    r = premier.admin_ovf({'kastel.admin_password': 'court'}, console=False)
    assert r.startswith('Mot de passe de l\'OVF refusé (moins de 12 caractères)')
    assert premier.admin_ovf({'kastel.admin_user': 'adm.point', 'kastel.admin_password': PW}, console=False) \
        .startswith('Mot de passe de l\'OVF refusé (identifiant adm.point invalide)')
    assert premier.admin_ovf({}, console=False) is None
    assert env.get('/api/v1/setup').json()['needs_enrollment'] is True
    txt = cli.issue_texte('192.0.2.20', 'AA:BB', [], 'ABCD-0123-4567-89EF', None, 'moins de 12 caractères')
    assert 'OVF password rejected (less than 12 characters)' in txt
    assert 'Code d\'enrôlement / enrolment code : ABCD-0123-4567-89EF' in txt
    assert 'https://192.0.2.20/' in txt and 'AA:BB' in txt


# ------------------------------------------------------------------------------------------------ code d'enrôlement
def test_enrolement_sans_totp(env):
    c = cli.enroll_code(new=True)
    assert re.fullmatch(r'[0-9A-F]{4}(-[0-9A-F]{4}){3}', c)
    assert env.post('/api/v1/setup', json={'code': c, 'username': 'adm.essai', 'password': PW}).status_code == 400
    assert env.post('/api/v1/setup', json={'code': 'FFFF-FFFF-FFFF-FFFF', 'username': 'kastel-admin',
                                           'password': PW}).json()['detail'] == \
        'Code d\'enrôlement incorrect (affiché sur la console de la VM).'
    r = env.post('/api/v1/setup', json={'code': c, 'username': 'kastel-admin', 'password': PW,
                                        'totp_enabled': False})
    assert r.json() == {'ok': True, 'totp': False}
    assert env.get('/api/v1/me').json()['totp'] is False
    assert env.post('/api/v1/setup', json={'code': c, 'username': 'x-y-z', 'password': PW}).json()['detail'] == \
        'Le compte administrateur existe déjà.'


def test_enrolement_avec_totp(env):
    c = cli.enroll_code(new=True)
    r = env.post('/api/v1/setup', json={'code': c, 'username': 'kastel-admin', 'password': PW}).json()
    assert r['qr_svg'].startswith('<svg')
    assert env.post('/api/v1/setup/confirm', json={'username': 'kastel-admin',
                                                   'totp': code(r['secret'])}).json()['totp'] is True


# ------------------------------------------------------------------------------------------------ secours
def test_reset_admin(env):
    premier.admin_ovf({'kastel.admin_password': PW}, console=False)
    assert env.post('/auth/login', json={'username': 'kastel-admin', 'password': PW}).status_code == 200
    assert env.get('/api/v1/me').status_code == 200
    nouveau = cli.reset_admin()
    assert re.fullmatch(r'[0-9A-F]{4}(-[0-9A-F]{4}){3}', nouveau)
    assert env.get('/api/v1/me').status_code == 401                 # sessions fermées
    assert env.post('/auth/login', json={'username': 'kastel-admin', 'password': PW}).status_code == 401
    s = env.get('/api/v1/setup').json()
    assert s['needs_enrollment'] is True and s['pending_admin'] is None
    assert f'Code d\'enrôlement / enrolment code : {nouveau}' in banniere()
    assert auth.sans_totp('kastel-admin') is False
    from kastel import db
    assert db.q("SELECT action, actor FROM audit WHERE action='admin.reset'")[0]['actor'] == 'console'
    r = env.post('/api/v1/setup', json={'code': nouveau, 'username': 'kastel-admin', 'password': PW,
                                        'totp_enabled': False})
    assert r.json()['ok'] is True
    assert 'enrolment code' not in banniere()
