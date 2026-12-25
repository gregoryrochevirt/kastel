"""Page « Ports » (flux complets, bilingues, cohérents avec le pare-feu de l'appliance) et état du plugin lisible
quand vCenter est sans identifiants (la page Réglages ne doit pas échouer)."""
import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kastel import auth, ports

RACINE = Path(__file__).resolve().parents[2]


@pytest.fixture()
def client(fresh_db, monkeypatch):
    from kastel.app import app

    def current(request, response):
        return auth.User(sub='t', name='essai', role='admin', source='local')
    monkeypatch.setattr(auth, 'current', current)
    yield TestClient(app)


def test_ports_api(client):
    d = client.get('/api/v1/ports').json()
    assert {s['id'] for s in d['schemas']} == {'meme-reseau', 'reseau-sauvegarde', 'pare-feu', 'reseau-test'}
    for f in d['flux']:
        assert f['proto'] in ('TCP', 'UDP', 'ICMP', 'UDP ou TCP', 'UDP et TCP'), f['id']
        assert f['sens'] in ('entrant', 'sortant', 'hors appliance'), f['id']
        for k in ('src', 'dst', 'service', 'chiffre', 'defaut'):
            assert len(f[k]) == 2 and all(f[k]), (f['id'], k)
    assert len(d['regles_nft']) == 2 and 'forward chain' in d['regles_nft'][1] and 'é' not in d['regles_nft'][1]
    ids = {f['id'] for f in d['flux']}
    assert {'ui', 'vcenter', 'esxi', 'nfs', 'test', 'dns', 'ntp'} <= ids


def test_ports_entrants_egaux_au_pare_feu():
    """Les ports TCP entrants déclarés sont exactement ceux qu'ouvre appliance/nftables.conf."""
    nft = (RACINE / 'appliance' / 'nftables.conf').read_text(encoding='utf-8')
    ouverts = {int(p) for p in re.search(r'tcp dport \{([^}]*)\}', nft).group(1).replace(' ', '').split(',')}
    declares = {int(f['port']) for f in ports.FLUX if f['sens'] == 'entrant' and f['proto'] == 'TCP'}
    assert declares == ouverts
    assert {int(e['adresse'].rsplit(':', 1)[1]) for e in ports.ECOUTE} == ouverts


def test_schemas_ports_servis():
    for d, _ in ports.DEPLOIEMENTS:
        for lg in ('fr', 'en'):
            p = RACINE / 'server' / 'kastel' / 'static' / 'ports' / f'kastel-ports-{d}-{lg}.svg'
            assert p.read_bytes() == (RACINE / 'docs' / 'images' / p.name).read_bytes(), p.name


def test_plugin_etat_sans_mot_de_passe(client, fresh_db):
    fresh_db.x('INSERT INTO vcenter(id,host,username,thumbprint,created) VALUES(?,?,?,?,?)',
                     ('vc1', 'vcenter.demo', 'svc', 'AA', int(time.time())))
    r = client.get('/api/v1/plugin?vcenter_id=vc1')
    assert r.status_code == 200
    j = r.json()
    assert j['registered'] is None and j['vcenter'] == 'vcenter.demo'
    assert j['error'] == 'mot de passe du vCenter vcenter.demo absent'
