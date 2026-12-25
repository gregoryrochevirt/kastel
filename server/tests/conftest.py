"""Base et répertoires de test isolés (jamais /etc/kastel ni /var/lib/kastel)."""
import os
import shutil
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
_BASE = tempfile.mkdtemp(prefix='kastel-tests-', dir=os.environ.get('KASTEL_TEST_DIR'))
os.environ.setdefault('KASTEL_VAR', os.path.join(_BASE, 'var'))
os.environ.setdefault('KASTEL_ETC', os.path.join(_BASE, 'etc'))
os.environ['KASTEL_NO_WORKERS'] = '1'


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    from kastel import config, db
    monkeypatch.setattr(config, 'DB', str(tmp_path / 'kastel.db'))
    monkeypatch.setattr(config, 'SECRET_KEY', str(tmp_path / 'secret.key'))
    db.init()
    yield db


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_BASE, ignore_errors=True)
