"""Partages de fichiers (0.3.0) : validation, sauvegarde incrémentale par le moteur réel, cohérence (snapshot du NAS,
lecture directe), index et recherche, navigation, restauration (origine, autre partage, téléchargement),
vérification, planification, API et droits."""
import json
import os
import secrets
import shutil
import tarfile
import time

import pytest

MOTEUR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'engine', 'target', 'release', 'kastel'))
pytestmark = pytest.mark.skipif(not os.access(MOTEUR, os.X_OK), reason='moteur non construit (cargo build --release)')


@pytest.fixture()
def banc(fresh_db, tmp_path, monkeypatch):
    from kastel import config, db, jobs, partages, repos
    monkeypatch.setattr(config, 'SIMULATION', True)
    monkeypatch.setattr(config, 'ENGINE', MOTEUR)
    monkeypatch.setattr(config, 'DEPOTS', str(tmp_path / 'depots'))
    monkeypatch.setattr(config, 'MONTAGES', str(tmp_path / 'montages'))
    monkeypatch.setattr(config, 'TRAVAIL', str(tmp_path / 'travail'))
    r = repos.create('depot-essai', 'nas.example', '/export/kastel', 'phrase-de-passe-essai-01', '', 'essai')
    db.x("INSERT INTO sla(id, name, frequency_hours, retention_points, retention_days, repository_id, "
         "verify_every_days, created) VALUES('sla1','Or',24,3,0,?,1,?)", (r['id'], int(time.time())))
    src = tmp_path / 'nas'           # contenu du partage « monté »
    (src / 'Compta' / '2026').mkdir(parents=True)
    (src / 'Compta' / '2026' / 'bilan.xlsx').write_bytes(os.urandom(300_000))
    (src / 'Compta' / 'notes.txt').write_text('notes de compta\n')
    (src / 'RH').mkdir()
    (src / 'RH' / 'contrats.pdf').write_bytes(b'%PDF' + os.urandom(2_500_000))
    (src / '~$verrou.docx').write_text('x')
    (src / '#recycle').mkdir()
    (src / '#recycle' / 'vieux.txt').write_text('corbeille')
    os.symlink('Compta/notes.txt', src / 'lien-notes')
    dest = tmp_path / 'autre'
    dest.mkdir()
    sh = partages.creer({'name': 'Fichiers compta', 'protocol': 'smb', 'server': 'files01.example', 'path': 'Donnees',
                         'username': 'svc-kastel', 'domain': 'example', 'password': 'mdp-essai-partage',
                         'exclude': ['~$*'], 'sla_id': 'sla1'}, 'essai')

    def monter(rr, point, rw=False, partage=None):
        return str(src) if rr['id'] == sh['id'] else str(dest)
    monkeypatch.setattr(partages, 'monter', monter)
    monkeypatch.setattr(partages, 'demonter', lambda d: None)
    autre = partages.creer({'name': 'Autre', 'protocol': 'nfs', 'server': '192.0.2.10', 'path': '/mnt/tank/autre',
                            'version': '4.1'}, 'essai')

    def lancer(kind, target, params):
        sid = jobs.submit(kind, target, 'essai', 'essai', params)
        s = db.one('SELECT * FROM session WHERE id=?', (sid,))
        return jobs.KINDS[kind](jobs.Ctx(s))
    return {'sid': sh['id'], 'src': src, 'dest': dest, 'autre': autre, 'run': lancer, 'db': db, 'p': partages}


def test_validation(fresh_db):
    from kastel import partages
    ok = partages.valider({'name': 'NAS', 'protocol': 'nfs', 'server': 'nas01.example', 'path': '/volume1/data'})
    assert ok['version'] == '4.1'
    for mauvais, msg in (
            ({'protocol': 'ftp'}, 'protocole'), ({'server': 'a b'}, 'serveur'), ({'path': 'relatif'}, 'export'),
            ({'path': '/a/../etc'}, 'export'), ({'version': '2'}, 'version'),
            ({'options': 'rw'}, 'interdits'), ({'options': 'credentials=x'}, 'interdits'), ({'options': 'sec=/x'}, 'options de montage'),
            ({'consistency': 'vss'}, 'VSS'), ({'exclude': ['../x']}, 'exclus')):
        with pytest.raises(partages.ShareError, match=msg):
            partages.valider({'name': 'NAS', 'protocol': 'nfs', 'server': 'nas01.example', 'path': '/data',
                              **mauvais})
    with pytest.raises(partages.ShareError, match='compte obligatoire'):
        partages.valider({'name': 'W', 'protocol': 'smb', 'server': 'files01', 'path': 'Donnees'})
    s = partages.valider({'name': 'W', 'protocol': 'smb', 'server': 'files01', 'path': '\\Donnees\\Compta\\',
                          'username': 'svc'})
    assert s['path'] == 'Donnees/Compta' and s['version'] == '3.1.1'


def test_identifiants_chiffres(fresh_db):
    from kastel import db, partages
    from kastel import config
    mdp = secrets.token_hex(12)
    sh = partages.creer({'name': 'W', 'protocol': 'smb', 'server': 'files01', 'path': 'D', 'username': 'svc',
                         'password': mdp}, 'essai')
    assert sh['password_set'] and 'password' not in sh
    assert mdp.encode() not in open(config.DB, 'rb').read()
    assert partages.public(partages.get(sh['id']))['unc'] == '\\\\files01\\D'
    p = partages._cred_file(partages.get(sh['id']))
    try:
        assert oct(os.stat(p).st_mode & 0o777) == '0o600'
        champs = dict(l.split('=', 1) for l in open(p).read().splitlines())
        assert champs == {'username': 'svc', 'password': mdp}
    finally:
        os.unlink(p)


def test_snapshot_nas(tmp_path):
    from kastel import partages
    assert partages.snapshot_nas(str(tmp_path)) is None
    for i, n in enumerate(('auto-2026-12-25', 'auto-2026-12-26')):
        d = tmp_path / '.zfs' / 'snapshot' / n
        d.mkdir(parents=True)
        os.utime(d, (1_800_000_000 + i * 3600,) * 2)
    p, nom, date = partages.snapshot_nas(str(tmp_path))
    assert nom == '.zfs/snapshot/auto-2026-12-26' and p.endswith('auto-2026-12-26') and date == 1_800_003_600


def test_sauvegarde_restauration_verification(banc):
    db, P, src, dest = banc['db'], banc['p'], banc['src'], banc['dest']
    r1 = banc['run']('partage', banc['sid'], {})
    assert r1['kind'] == 'complet' and r1['consistency'] == 'lecture directe'
    p1 = db.one('SELECT * FROM point WHERE id=?', (r1['point'],))
    m = json.loads(p1['manifest'])
    assert m['type'] == 'fichiers' and m['share']['unc'] == '\\\\files01.example\\Donnees'
    assert p1['indexed'] == 1 and p1['files'] == 3          # exclus : ~$*, #recycle ; lien compté à part
    noms = {e['name'] for e in P.parcourir(r1['point'], '')['entries']}
    assert noms == {'Compta', 'RH', 'lien-notes'}
    assert [e['name'] for e in P.parcourir(r1['point'], 'Compta')['entries']] == ['2026', 'notes.txt']
    # incrémental : seul le fichier modifié est relu
    (src / 'Compta' / 'notes.txt').write_text('notes de compta, version 2\n')
    r2 = banc['run']('partage', banc['sid'], {})
    assert r2['kind'] == 'incrémental' and r2['chunks_new'] <= 2
    p2 = db.one('SELECT * FROM point WHERE id=?', (r2['point'],))
    assert p2['parent'] == r1['point'] and p2['bytes_read'] < 1000
    # recherche globale
    from kastel import fileindex
    res = fileindex.search('bilan')
    assert res['count'] == 1 and res['results'][0]['vm_uuid'] == banc['sid']
    assert len(res['results'][0]['versions']) == 2
    # restauration d'un dossier vers un autre partage, sous-dossier
    rr = banc['run']('partage-restauration', 'restore:x', {
        'point': r1['point'], 'paths': ['Compta'], 'share': banc['autre']['id'], 'dest': 'retour', 'overwrite': False,
        'cible': 'autre'})
    assert rr['files'] == 2
    assert (dest / 'retour' / 'Compta' / 'notes.txt').read_text() == 'notes de compta\n'
    assert (dest / 'retour' / 'Compta' / '2026' / 'bilan.xlsx').read_bytes() == \
        (src / 'Compta' / '2026' / 'bilan.xlsx').read_bytes()
    st = os.stat(src / 'Compta' / '2026' / 'bilan.xlsx')
    assert int(os.stat(dest / 'retour' / 'Compta' / '2026' / 'bilan.xlsx').st_mtime) == int(st.st_mtime)
    # sans écrasement : l'existant est gardé
    rr = banc['run']('partage-restauration', 'restore:x', {
        'point': r1['point'], 'paths': ['Compta/notes.txt'], 'share': banc['autre']['id'], 'dest': 'retour',
        'overwrite': False, 'cible': 'autre'})
    assert rr['skipped_existing'] == 1
    # partage complet vers l'origine (dossier vidé), le lien symbolique compris
    shutil.rmtree(src)
    src.mkdir()
    rr = banc['run']('partage-restauration', 'restore:y', {
        'point': r2['point'], 'paths': [], 'share': banc['sid'], 'dest': '', 'overwrite': True, 'cible': 'origine'})
    assert (src / 'Compta' / 'notes.txt').read_text() == 'notes de compta, version 2\n'
    assert os.readlink(src / 'lien-notes') == 'Compta/notes.txt'
    assert not (src / '#recycle').exists()
    # téléchargement : fichier seul tel quel, plusieurs = tar.gz
    tok = P.creer_lien(r1['point'], ['RH/contrats.pdf'], 'essai')
    f, nom, mime, tmp = P.preparer(tok)
    assert nom == 'contrats.pdf' and open(f, 'rb').read()[:4] == b'%PDF'
    shutil.rmtree(tmp)
    tok = P.creer_lien(r1['point'], ['Compta', 'RH/contrats.pdf'], 'essai')
    f, nom, mime, tmp = P.preparer(tok)
    assert nom.endswith('.tar.gz') and mime == 'application/gzip'
    with tarfile.open(f) as t:
        assert {'Compta/notes.txt', 'Compta/2026/bilan.xlsx', 'RH/contrats.pdf'} <= set(t.getnames())
    shutil.rmtree(tmp)
    with pytest.raises(P.ShareError):
        P.creer_lien(r1['point'], ['../etc/passwd'], 'essai')
    # vérification des empreintes
    v = banc['run']('partage-verification', 'test:' + banc['sid'], {'point': r2['point']})
    assert v['files'] == 3 and not v['errors']
    assert db.one('SELECT verified FROM point WHERE id=?', (r2['point'],))['verified'] == 'vérifié'


def test_coherence_snapshot_nas(banc):
    src = banc['src']
    snap = src / '.zfs' / 'snapshot' / 'auto-1'
    (snap / 'Figé').mkdir(parents=True)
    (snap / 'Figé' / 'a.txt').write_text('contenu du snapshot')
    banc['db'].x("UPDATE share SET consistency='nas' WHERE id=?", (banc['sid'],))
    r = banc['run']('partage', banc['sid'], {})
    assert r['consistency'] == 'snapshot du NAS'
    noms = {e['name'] for e in banc['p'].parcourir(r['point'], '')['entries']}
    assert noms == {'Figé'}
    shutil.rmtree(src / '.zfs')
    with pytest.raises(RuntimeError, match='aucun snapshot'):
        banc['run']('partage', banc['sid'], {})
    assert 'aucun snapshot' in banc['db'].one('SELECT last_error FROM share WHERE id=?', (banc['sid'],))['last_error']


def test_vss_obligatoire_sans_fsrvp(banc, monkeypatch):
    P = banc['p']

    def refus(r, log):
        raise P.ShareError('cliché VSS refusé (FSRVP) : NT_STATUS_OBJECT_NAME_NOT_FOUND')
    monkeypatch.setattr(P, 'vss_creer', refus)
    banc['db'].x("UPDATE share SET consistency='vss' WHERE id=?", (banc['sid'],))
    with pytest.raises(P.ShareError, match='FSRVP'):
        banc['run']('partage', banc['sid'], {})
    banc['db'].x("UPDATE share SET consistency='auto' WHERE id=?", (banc['sid'],))
    r = banc['run']('partage', banc['sid'], {})            # auto : repli sur la lecture directe
    assert r['consistency'] == 'lecture directe'


def test_planification(banc, monkeypatch):
    from kastel import jobs, scheduler
    db = banc['db']
    slas = {s['id']: s for s in db.q('SELECT * FROM sla')}
    soumis = []
    monkeypatch.setattr(banc['p'], 'submit_backup', lambda sid, a, r='': soumis.append(sid))
    scheduler.tick_partages(slas, time.time())
    assert soumis == [banc['sid']]
    assert jobs.active_for(banc['sid']) is None


def test_api_partages(banc, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from kastel import auth, config, premier
    from kastel.app import app, _pas_partage, _point_public
    db = banc['db']
    monkeypatch.setattr(config, 'ISSUE', str(tmp_path / 'kastel.issue'))
    monkeypatch.setattr(config, 'VAR', str(tmp_path))
    auth._fails.clear()
    pw = 'motdepasse-essai-12'
    premier.admin_ovf({'kastel.admin_user': 'kastel-admin', 'kastel.admin_password': pw, 'kastel.admin_totp': 'false'},
                      console=False)
    anonyme = TestClient(app, base_url='https://testserver')
    assert anonyme.get('/api/v1/shares').status_code == 401
    c = TestClient(app, base_url='https://testserver')
    assert c.post('/api/v1/auth/login', json={'username': 'kastel-admin', 'password': pw}).status_code == 200
    c.headers['x-csrf-token'] = c.get('/api/v1/me').json()['csrf']
    lst = c.get('/api/v1/shares').json()
    assert {s['name'] for s in lst} == {'Fichiers compta', 'Autre'}
    assert all('password' not in s for s in lst)
    r = c.post('/api/v1/shares', json={'name': 'NAS', 'protocol': 'nfs', 'server': 'nas01.example', 'path': 'x'})
    assert r.status_code == 400 and 'export' in r.json()['detail']
    r = c.post('/api/v1/shares', json={'name': 'NAS', 'protocol': 'nfs', 'server': 'nas01.example',
                                       'path': '/volume1/data', 'version': '3', 'sla_id': 'sla1'})
    assert r.status_code == 200 and r.json()['version'] == '3'
    nid = r.json()['id']
    assert c.put(f'/api/v1/shares/{nid}', json={'exclude': ['*.tmp']}).json()['exclude'] == ['*.tmp']
    s = c.post(f'/api/v1/shares/{banc["sid"]}/backup').json()['session']
    sess = db.one('SELECT * FROM session WHERE id=?', (s,))
    assert sess['kind'] == 'partage' and sess['target'] == banc['sid']
    rp = banc['run']('partage', banc['sid'], {})
    ls = c.get(f'/api/v1/shares/points/{rp["point"]}/ls', params={'path': 'Compta'}).json()
    assert [e['name'] for e in ls['entries']] == ['2026', 'notes.txt']
    # partage complet ou écrasement : mot de passe exigé (compte local sans TOTP)
    r = c.post(f'/api/v1/shares/points/{rp["point"]}/restore', json={'paths': [], 'target': 'origine'})
    assert r.status_code in (401, 403)
    r = c.post(f'/api/v1/shares/points/{rp["point"]}/restore',
               json={'paths': ['Compta'], 'target': 'autre', 'share_id': banc['autre']['id']})
    assert r.status_code == 200
    d = c.post(f'/api/v1/shares/points/{rp["point"]}/download', json={'paths': ['RH/contrats.pdf']}).json()
    f = c.get(d['url'])
    assert f.status_code == 200 and f.content[:4] == b'%PDF'
    assert anonyme.get('/dl/partage/inconnu').status_code == 404
    assert c.post(f'/api/v1/points/{rp["point"]}/mount').status_code == 400
    t = c.post(f'/api/v1/points/{rp["point"]}/test').json()['session']
    assert db.one('SELECT kind FROM session WHERE id=?', (t,))['kind'] == 'partage-verification'
    pub = c.get(f'/api/v1/points/{rp["point"]}').json()
    assert pub['type'] == 'fichiers' and pub['share']['name'] == 'Fichiers compta' and pub['vm']['name'] is None
    with pytest.raises(Exception, match='partage de fichiers'):
        _pas_partage(db.one('SELECT * FROM point WHERE id=?', (rp['point'],)))
    assert _point_public(db.one('SELECT * FROM point WHERE id=?', (rp['point'],)))['stats']['files'] == 3
    assert c.delete(f'/api/v1/shares/{nid}').json() == {'ok': True}
