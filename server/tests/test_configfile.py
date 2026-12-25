"""Fichier de configuration kastel-config : validation, chiffrement, aller-retour export → application → export."""
import json
import os

import pytest


from kastel import auth, config, configfile as cf

ROOT = os.path.join(os.path.dirname(__file__), '..', '..')
EXEMPLE = os.path.join(ROOT, 'docs', 'exemples', 'kastel-config-exemple.yaml')
PHRASE = 'phrase-de-passe-exemple'


@pytest.fixture(autouse=True)
def simulation(monkeypatch):
    monkeypatch.setattr(config, 'SIMULATION', True)


def _minimal(**extra):
    d = {'format': 'kastel-config', 'version': 1}
    d.update(extra)
    return d


def test_exemple_valide_et_dechiffrable(fresh_db):
    cfg = cf.load(open(EXEMPLE).read())
    sec = cf.decrypt_secrets(cfg.secrets, PHRASE)
    assert sec.totp['kastel-admin'] == 'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP'
    assert sec.vcenter_passwords == {'vcenter.exemple.lan': 'motdepasse-vcenter-exemple'}
    assert cfg.complete(sec) == []
    assert auth.check_password('motdepasse-exemple', cfg.admin.password_hash)


def test_mauvaise_phrase_et_alteration(fresh_db):
    cfg = cf.load(open(EXEMPLE).read())
    with pytest.raises(cf.ConfigError, match='phrase de passe incorrecte'):
        cf.decrypt_secrets(cfg.secrets, 'une-autre-phrase-longue')
    with pytest.raises(cf.ConfigError, match='phrase de passe requise'):
        cf.decrypt_secrets(cfg.secrets, None)
    alt = cfg.secrets.model_copy(update={'ct': cfg.secrets.ct[:-8] + 'AAAAAAA='})
    with pytest.raises(cf.ConfigError):
        cf.decrypt_secrets(alt, PHRASE)


@pytest.mark.parametrize('doc, msg', [
    ({'format': 'kstore-config', 'version': 1}, 'non reconnu'),
    ({'format': 'kastel-config', 'version': 2}, 'version 2'),
    (_minimal(inconnu=1), 'Extra inputs'),
    (_minimal(network={'management': {'mode': 'static'}}), 'address requise'),
    (_minimal(network={'management': {'mode': 'static', 'address': '192.0.2.1'}}), 'préfixe'),
    (_minimal(slas=[{'name': 'Or', 'repository': 'absent'}]), 'dépôt absent inconnu'),
    (_minimal(repositories=[{'name': 'a', 'server': 's', 'export': '/x'}] * 2), 'en double'),
    (_minimal(plugin={'enabled': True}), 'vcenter requis'),
    (_minimal(oidc={'enabled': True}), 'issuer requis'),
    (_minimal(admin={'username': 'kastel-admin', 'password_hash': 'clair'}), 'password_hash'),
])
def test_refus(fresh_db, doc, msg):
    with pytest.raises(cf.ConfigError, match=msg):
        cf.validate(doc)


def test_cles_en_double_refusees():
    with pytest.raises(cf.ConfigError, match='clé en double'):
        cf.parse_text('format: kastel-config\nversion: 1\nversion: 1\n')
    with pytest.raises(cf.ConfigError, match='clé en double'):
        cf.parse_text('{"format": "kastel-config", "format": "x"}')


def test_base64_accepte():
    import base64
    t = base64.b64encode(open(EXEMPLE, 'rb').read()).decode()
    assert cf.parse_text(t)['format'] == 'kastel-config'


def _seed(db):
    """État d'une appliance en service : sans vCenter joignable (affectations par identifiant)."""
    db.x("INSERT INTO repository(id, name, kind, server, export, options, created) VALUES('r1','depot-a','nfs',"
         "'192.0.2.40','/srv/kstore/depot','',1)")
    db.write_secret('repo-r1', 'phrase-du-depot-a-tres-longue')
    db.x("INSERT INTO vcenter(id, host, username, thumbprint, scope, created) VALUES('v1','vc.exemple.lan',"
         "'svc@vsphere.local','" + ':'.join(['AB'] * 32) + "','[\"Site-A\"]',1)")
    db.write_secret('vcenter-v1', 'motdepasse-vc')
    db.x("INSERT INTO sla(id, name, frequency_hours, retention_points, retention_days, repository_id, window_start,"
         " verify_every_days, test_network, quiesce, index_files, enabled, created) VALUES('l1','Or',4,42,7,'r1',"
         "NULL,1,'kastel-test-isole',1,1,1,1)")
    db.x("INSERT INTO sla_assignment(id, sla_id, vcenter_id, kind, ref, label, created) VALUES('a1','l1','v1',"
         "'folder','group-v42','Site-A/Production',1)")
    db.x("INSERT INTO local_user(username, pw_hash, role, created) VALUES('kastel-admin',?, 'admin', 1)",
         (auth.hash_password('motdepasse-admin'),))
    db.write_secret('totp-kastel-admin', 'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP')
    db.x("INSERT INTO local_user(username, pw_hash, role, created) VALUES('lecteur',?, 'reader', 2)",
         (auth.hash_password('motdepasse-lecteur'),))
    db.write_secret('totp-lecteur', 'KRSXG5CTMVRXEZLUKRSXG5CTMVRXEZLU')
    db.set_setting('oidc', {'enabled': True, 'issuer': 'https://sso.exemple.lan/realms/x', 'client_id': 'kastel',
                            'roles': {'admin': ['g-admin'], 'operator': [], 'reader': ['g-ro']}})
    db.write_secret('oidc-client-secret', 'secret-oidc')
    db.set_setting('config_system', {'hostname': 'kastel-01a', 'timezone': 'Europe/Paris', 'ntp': ['ntp.exemple.lan']})
    db.set_setting('syslog', {'host': 'syslog.exemple.lan', 'port': 514, 'protocol': 'tcp'})
    db.set_setting('config_network', {'management': {'mode': 'static', 'address': '192.0.2.30/24',
                                                     'gateway': '192.0.2.254', 'dns': ['192.0.2.53']},
                                      'test': {'enabled': True}})
    db.set_setting('tag_sync', False)


def _sans_meta(d):
    return {k: v for k, v in d.items() if k not in ('meta', 'secrets')}


def test_export_sans_secret(fresh_db):
    _seed(fresh_db)
    d = cf.export_dict()
    assert 'secrets' not in d
    txt = cf.dump_yaml(d)
    for s in ('motdepasse', 'JBSWY3DP', 'secret-oidc', 'phrase-du-depot'):
        assert s not in txt
    assert d['assignments'] == [{'sla': 'Or', 'vcenter': 'vc.exemple.lan', 'kind': 'folder',
                                 'target': 'Site-A/Production', 'ref': 'group-v42'}]
    assert d['admin']['username'] == 'kastel-admin' and d['users'][0]['username'] == 'lecteur'


def test_aller_retour_complet(fresh_db, tmp_path, monkeypatch):
    """export (secrets chiffrés) → base neuve → application → export identique, secrets compris."""
    _seed(fresh_db)
    avant = cf.export_dict(PHRASE)
    txt = cf.dump_yaml(avant)
    from kastel import db
    monkeypatch.setattr(config, 'DB', str(tmp_path / 'neuve.db'))
    monkeypatch.setattr(config, 'SECRET_KEY', str(tmp_path / 'neuve.key'))
    db.init()
    # dépôt : création réelle hors du test (montage NFS) ; ici présent avec le même serveur, phrase reprise du fichier
    db.x("INSERT INTO repository(id, name, kind, server, export, options, created) VALUES('rX','depot-a','nfs',"
         "'192.0.2.40','/srv/kstore/depot','',1)")
    cfg = cf.load(txt)
    sec = cf.decrypt_secrets(cfg.secrets, PHRASE)
    assert sec.repository_passphrases == {'depot-a': 'phrase-du-depot-a-tres-longue'}
    r = cf.apply(cfg, PHRASE, 'test')
    assert any('SLA Or créé' in x for x in r['applied'])
    apres = cf.export_dict(PHRASE)
    assert _sans_meta(apres) == _sans_meta(avant)
    assert cf.decrypt_secrets(cf.EncryptedSecrets(**apres['secrets']), PHRASE).model_dump() == \
        cf.decrypt_secrets(cf.EncryptedSecrets(**avant['secrets']), PHRASE).model_dump() | \
        {'repository_passphrases': {}}
    assert db.read_secret('vcenter-' + db.one("SELECT id FROM vcenter")['id']) == 'motdepasse-vc'
    assert db.read_secret('oidc-client-secret') == 'secret-oidc'
    # seconde application : rien ne change
    assert cf.preview(cf.load(txt)) == []
    acts = [a['action'] for a in db.q('SELECT action FROM audit')]
    assert 'config.appliquer' in acts and 'config.vcenter' in acts
    assert db.audit_verify()['ok']


def test_apercu_des_differences(fresh_db):
    _seed(fresh_db)
    d = cf.export_dict()
    d['slas'][0]['frequency_hours'] = 8
    d['system']['ntp'] = ['ntp2.exemple.lan']
    d['repositories'] = [r for r in d['repositories']]
    d['options']['tag_sync'] = True
    ch = {c['path']: (c['before'], c['after']) for c in cf.preview(cf.validate(d))}
    assert ch == {'slas.Or.frequency_hours': (4, 8), 'system.ntp': (['ntp.exemple.lan'], ['ntp2.exemple.lan']),
                  'options.tag_sync': (False, True)}
    # objet absent du fichier : jamais présenté comme supprimé
    d2 = cf.export_dict()
    d2.pop('slas')
    d2.pop('assignments')
    assert cf.preview(cf.validate(d2)) == []


def test_premier_demarrage_sans_question(fresh_db):
    fresh_db.write_secret('enroll-code', 'AAAA-BBBB-CCCC')
    txt = open(EXEMPLE).read()
    # vCenter, dépôt et plugin demandent le lab réel : premier démarrage limité aux sections locales ici
    d = cf.parse_text(txt)
    for k in ('vcenters', 'repositories', 'slas', 'assignments', 'plugin'):
        d.pop(k)
    r = cf.firstboot(json.dumps(d), PHRASE)
    assert r['missing'] == []
    assert fresh_db.read_secret('enroll-code') is None
    u = fresh_db.one("SELECT * FROM local_user WHERE username='kastel-admin'")
    assert u['role'] == 'admin' and u['disabled'] == 0
    assert fresh_db.read_secret('totp-kastel-admin') == 'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP'
    assert fresh_db.one("SELECT role FROM local_user WHERE username='operateur'")['role'] == 'operator'


def test_premier_demarrage_sans_totp_garde_l_assistant(fresh_db):
    fresh_db.write_secret('enroll-code', 'AAAA-BBBB-CCCC')
    d = cf.parse_text(open(EXEMPLE).read())
    d = {k: d[k] for k in ('format', 'version', 'system', 'admin')}
    r = cf.firstboot(json.dumps(d), None)
    assert r['missing'] == ['admin_totp']
    assert fresh_db.read_secret('enroll-code') == 'AAAA-BBBB-CCCC'
    assert fresh_db.one("SELECT disabled FROM local_user WHERE username='kastel-admin'")['disabled'] == 1


def test_resolution_des_cibles():
    folders = [{'moid': 'datacenter-1', 'kind': 'datacenter', 'path': 'Site-A'},
               {'moid': 'group-v9', 'kind': 'folder', 'path': 'Site-A/Production'}]
    tags = [{'id': 'urn:t:1', 'name': 'haute', 'category': 'criticite'},
            {'id': 'urn:t:2', 'name': 'haute', 'category': 'autre'}]
    vms = [{'moid': 'vm-7', 'name': 'srv-01'}]

    def a(kind, target, ref=None):
        return cf.Assignment(sla='Or', vcenter='vc', kind=kind, target=target, ref=ref)
    assert cf.resolve_target(a('datacenter', 'Site-A'), folders, tags, vms) == ('folder', 'datacenter-1')
    assert cf.resolve_target(a('folder', '/Site-A/Production/'), folders, tags, vms) == ('folder', 'group-v9')
    assert cf.resolve_target(a('tag', 'criticite/haute'), folders, tags, vms) == ('tag', 'urn:t:1')
    assert cf.resolve_target(a('vm', 'srv-01'), folders, tags, vms) == ('vm', 'vm-7')
    with pytest.raises(cf.ConfigError, match='ambiguë'):
        cf.resolve_target(a('tag', 'haute'), folders, tags, vms)
    with pytest.raises(cf.ConfigError, match='introuvable'):
        cf.resolve_target(a('folder', 'Site-B'), folders, tags, vms)
    assert cf.resolve_target(a('folder', 'Ancien/Chemin', 'group-v3'), folders, tags, vms) == ('folder', 'group-v3')


def test_schema_publie_a_jour():
    pub = json.load(open(os.path.join(ROOT, 'docs', 'kastel-config.schema.json')))
    assert pub == json.loads(json.dumps(cf.json_schema()))
    jsonschema = pytest.importorskip('jsonschema')
    import yaml
    jsonschema.validate(yaml.safe_load(open(EXEMPLE)), pub)
