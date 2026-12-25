"""À propos de kastel : nom, versions (application, appliance OVA, moteur, plugin du vSphere Client), auteurs, licence
AGPL-3.0-or-later et adresse du code source (AGPL §13 : tout utilisateur qui interagit avec le logiciel par le réseau
doit pouvoir en obtenir le code source correspondant).

Routes :
  GET /LICENSE                 texte de la licence (public, servi par l'appliance)
  GET /api/v1/about            informations « À propos » (tout rôle connecté)
  PUT /api/v1/settings/about   adresse du code source affichée (administrateur, audité)
Le panneau du plugin lit les mêmes informations par GET /plugin/api/about (plugin.py).
"""
from __future__ import annotations

import json
import os
import re
import subprocess

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import __version__, auth, config, db

router = APIRouter()
READER = Depends(auth.need('reader'))
ADMIN = Depends(auth.need('admin'))

AUTHORS = 'Gregory Roche, Claude Code'
LICENSE_ID = 'AGPL-3.0-or-later'
SOURCE_DEFAUT = 'https://github.com/gregoryrochevirt/kastel'
ICI = os.path.dirname(os.path.abspath(__file__))
# paquet installé : kastel/LICENSE (copié par appliance/build-ova.sh et tools/deploy-dev.sh) ; dépôt : LICENSE à la racine
LICENCES = (os.path.join(ICI, 'LICENSE'), os.path.join(ICI, '..', '..', 'LICENSE'))


def source_url() -> str:
    return db.get_setting('source_url', None) or SOURCE_DEFAUT


def engine_version() -> str | None:
    """Version lisible du moteur : « 0.1.0 (format 1) » (identique en français et en anglais) à partir de `kastel version` (JSON)."""
    try:
        out = subprocess.run([config.ENGINE, 'version'], capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    try:
        v = json.loads(out)
        return f'{v["version"]} (format {v["format_version"]})'
    except (ValueError, KeyError, TypeError):
        return out or None


def ova_version() -> str:
    """Version de l'appliance installée (fichier VERSION posé par la construction de l'OVA ou la mise à jour)."""
    try:
        return open(os.path.join(ICI, 'VERSION')).read().strip() or __version__
    except OSError:
        return __version__


def info() -> dict:
    plug = db.get_setting('plugin', None) or {}
    return {
        'name': 'kastel',
        'version': __version__,
        'appliance': ova_version(),
        'engine': engine_version(),
        'plugin': {'version': __version__, 'registered': bool(plug.get('registered'))},
        'authors': AUTHORS,
        'license': LICENSE_ID,
        'license_url': '/LICENSE',
        'source_url': source_url(),
    }


@router.get('/LICENSE', include_in_schema=False)
def licence():
    for p in LICENCES:
        if os.path.isfile(p):
            return FileResponse(p, media_type='text/plain; charset=utf-8')
    raise HTTPException(404, 'texte de la licence absent')


@router.get('/api/v1/about')
def about(_: auth.User = READER):
    return info()


class AboutIn(BaseModel):
    source_url: str = Field('', max_length=300)


@router.put('/api/v1/settings/about')
def about_set(b: AboutIn, u: auth.User = ADMIN):
    url = b.source_url.strip()
    if url and not re.fullmatch(r'^https://[A-Za-z0-9.:\[\]-]+(/[A-Za-z0-9._~%/+-]*)?$', url):
        raise HTTPException(400, 'adresse du code source : URL https attendue')
    db.set_setting('source_url', url or None)
    db.audit(u.name, '-', 'reglages.code_source', url or SOURCE_DEFAUT)
    return {'ok': True, 'source_url': source_url()}
