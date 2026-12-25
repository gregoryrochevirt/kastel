"""À propos : versions, auteurs, licence servie en /LICENSE, adresse du code source réglable et validée (AGPL §13)."""
import pytest
from fastapi.testclient import TestClient

from kastel import __version__, about, auth


@pytest.fixture()
def client(fresh_db, monkeypatch):
    from kastel.app import app
    role = {'v': 'reader'}

    def current(request, response):
        return auth.User(sub='t', name='essai', role=role['v'], source='local')
    monkeypatch.setattr(auth, 'current', current)
    c = TestClient(app)
    c.role = role
    yield c


def test_about_lecteur(client):
    r = client.get('/api/v1/about')
    assert r.status_code == 200
    a = r.json()
    assert a['name'] == 'kastel' and a['version'] == __version__ and a['plugin']['version'] == __version__
    assert a['authors'] == 'Gregory Roche, Claude Code'
    assert a['license'] == 'AGPL-3.0-or-later' and a['license_url'] == '/LICENSE'
    assert a['source_url'] == 'https://github.com/gregoryrochevirt/kastel'


def test_licence_publique(client):
    r = client.get('/LICENSE')
    assert r.status_code == 200
    assert 'GNU AFFERO GENERAL PUBLIC LICENSE' in r.text
    assert r.headers['content-type'].startswith('text/plain')


def test_code_source_reglable(client):
    assert client.put('/api/v1/settings/about', json={'source_url': 'https://git.exemple/kastel'}).status_code == 403
    client.role['v'] = 'admin'
    for bad in ('http://git.exemple/kastel', 'javascript:alert(1)', 'https://x/<script>', 'https://x y'):
        assert client.put('/api/v1/settings/about', json={'source_url': bad}).status_code == 400, bad
    r = client.put('/api/v1/settings/about', json={'source_url': 'https://git.exemple/equipe/kastel'})
    assert r.status_code == 200 and r.json()['source_url'] == 'https://git.exemple/equipe/kastel'
    assert client.get('/api/v1/about').json()['source_url'] == 'https://git.exemple/equipe/kastel'
    assert client.put('/api/v1/settings/about', json={'source_url': ''}).json()['source_url'] == about.SOURCE_DEFAUT
