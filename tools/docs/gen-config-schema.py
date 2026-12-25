#!/usr/bin/env python3
"""Génère docs/kastel-config.schema.json depuis le modèle de validation (server/kastel/configfile.py).
Usage : tools/docs/gen-config-schema.py [--check]  (--check : code 1 si le fichier publié n'est pas à jour)."""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'server'))
os.environ.setdefault('KASTEL_NO_WORKERS', '1')

from kastel import configfile  # noqa: E402

OUT = os.path.join(ROOT, 'docs', 'kastel-config.schema.json')
txt = json.dumps(configfile.json_schema(), ensure_ascii=False, indent=2) + '\n'
if '--check' in sys.argv:
    cur = open(OUT).read() if os.path.exists(OUT) else ''
    sys.exit(0 if cur == txt else 1)
with open(OUT, 'w') as f:
    f.write(txt)
print(OUT, len(txt), 'octets')
