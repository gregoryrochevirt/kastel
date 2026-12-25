"""Mise à jour de l'appliance par fichier « kastel-<version>.kastel » (archive tar.gz : kastel/ — contrôleur,
interface, plugin, moteur kastel/kastel-engine, kastel/VERSION — et SHA256SUMS). Le service contrôle le fichier,
le dépose avec une demande dans /var/lib/kastel/maj ; l'unité kastel-maj.path déclenche l'installation
(appliance/kastel-maj) : nouvelle version dans /opt/kastel/versions/<v>, moteur copié dans /usr/bin/kastel, lien
« courant » basculé, service redémarré, retour à la version précédente si /health ne répond pas en 90 s."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import tarfile
import time

from . import __version__, config

NOM = re.compile(r'^kastel-(\d+\.\d+\.\d+)\.kastel$')
TAILLE_MAX = 300 << 20


class ErreurMaj(Exception):
    pass


def _cle(v: str) -> tuple:
    return tuple(int(x) for x in v.split('.'))


def etat() -> dict:
    out = {'version': __version__, 'demande': None}
    try:
        with open(os.path.join(config.MAJ, 'resultat.json')) as f:
            out['demande'] = json.load(f)
    except (OSError, ValueError):
        pass
    return out


def controler(donnees: bytes, nom: str) -> str:
    m = NOM.fullmatch(nom)
    if not m:
        raise ErreurMaj('nom attendu : kastel-<version>.kastel')
    try:
        t = tarfile.open(fileobj=io.BytesIO(donnees), mode='r:gz')
    except tarfile.TarError as e:
        raise ErreurMaj(f'archive illisible : {e}') from None
    with t:
        membres = {x.name: x for x in t.getmembers()}
        for n, x in membres.items():
            if n.startswith('/') or '..' in n.split('/') or not (n in ('SHA256SUMS', 'kastel') or
                                                                n.startswith('kastel/')):
                raise ErreurMaj(f'chemin interdit dans l\'archive : {n}')
            if not (x.isfile() or x.isdir()):
                raise ErreurMaj(f'type de fichier interdit dans l\'archive : {n}')
        if 'SHA256SUMS' not in membres or 'kastel/VERSION' not in membres:
            raise ErreurMaj('archive incomplète (SHA256SUMS ou kastel/VERSION absent)')
        sums = {}
        for l in t.extractfile('SHA256SUMS').read().decode().splitlines():
            h, _, f = l.partition('  ')
            sums[f] = h
        fichiers = [n for n, x in membres.items() if x.isfile() and n != 'SHA256SUMS']
        if set(fichiers) != set(sums):
            raise ErreurMaj('liste des fichiers différente de SHA256SUMS')
        for f in fichiers:
            if hashlib.sha256(t.extractfile(f).read()).hexdigest() != sums[f]:
                raise ErreurMaj(f'empreinte de {f} incorrecte')
        v = t.extractfile('kastel/VERSION').read().decode().strip()
    if v != m.group(1):
        raise ErreurMaj(f'version du contenu ({v}) différente du nom du fichier')
    return v


def deposer(donnees: bytes, nom: str) -> dict:
    if len(donnees) > TAILLE_MAX:
        raise ErreurMaj('fichier trop gros')
    v = controler(donnees, nom)
    os.makedirs(config.MAJ, exist_ok=True)
    with open(os.path.join(config.MAJ, nom), 'wb') as f:
        f.write(donnees)
    dem = {'version': v, 'fichier': nom, 'sha256': hashlib.sha256(donnees).hexdigest(), 'depose': time.time()}
    tmp = os.path.join(config.MAJ, 'demande.json.part')
    with open(tmp, 'w') as f:
        json.dump(dem, f)
    os.replace(tmp, os.path.join(config.MAJ, 'demande.json'))
    return dem
