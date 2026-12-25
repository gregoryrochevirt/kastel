#!/usr/bin/env python3
"""Construit server/kastel/static/i18n/en.json, le dictionnaire français → anglais de l'interface :
- tools/i18n/en.tsv : textes de l'interface (une ligne : français, tabulation, anglais) → entrées exactes ;
- tools/i18n/en-server.tsv : messages du serveur (erreurs, journaux de session, alertes, états), gabarits où {} note
  une valeur variable ; l'anglais reprend les valeurs dans l'ordre ({}) ou par rang ({1}, {2}…). Sans {} → entrée
  exacte ; avec {} → motif (expression régulière à groupes, les groupes sont traduits à leur tour par l'interface).
Le contrôle de couverture est tools/i18n-check.py."""
import json
import os
import re
import sys

R = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TSV = os.path.join(R, 'tools', 'i18n', 'en.tsv')
SERVEUR = os.path.join(R, 'tools', 'i18n', 'en-server.tsv')
OUT = os.path.join(R, 'server', 'kastel', 'static', 'i18n', 'en.json')
SPECIAUX = set('\\^$.|?*+()[]{}/')


def lire(chemin):
    for n, line in enumerate(open(chemin, encoding='utf-8'), 1):
        line = line.rstrip('\n')
        if not line:
            continue
        fr, sep, en = line.partition('\t')
        if not sep:
            sys.exit(f'{chemin}:{n} : tabulation absente')
        yield n, fr.strip(), (en if en.startswith(' ') else en.strip())


def motif(fr: str) -> str:
    """Gabarit « texte {} texte » → expression régulière JavaScript et Python (groupes non gourmands)."""
    parts = [''.join('\\' + c if c in SPECIAUX else c for c in part) for part in fr.split('{}')]
    g = '([\\s\\S]*?)'   # valeur variable : éventuellement vide, sur plusieurs lignes (trace d'exception vSphere)
    src = g.join(parts)
    # valeur finale vide : le texte affiché est rogné (« test en échec : » sans rien après)
    if fr.endswith(' {}') and len(parts) > 1:
        src = g.join(parts[:-2] + [parts[-2][:-1] + '(?: ' + g + ')?' + parts[-1]]) if parts[-2].endswith(' ') else src
    return src


def sortie(en: str) -> str:
    k = iter(range(1, 100))
    return re.sub(r'\{\}', lambda _: '{%d}' % next(k), en)


def construire():
    exact, patterns, conflits = {}, [], []
    for chemin in (TSV, SERVEUR):
        for n, fr, en in lire(chemin):
            if '{}' in fr:
                if fr.count('{}') < len(set(re.findall(r'\{(\d+)\}', sortie(en)))):
                    sys.exit(f'{chemin}:{n} : plus de valeurs en anglais qu\'en français')
                patterns.append((fr, [motif(fr), sortie(en)]))
            else:
                if fr in exact and exact[fr] != en:
                    conflits.append(f'{os.path.basename(chemin)}:{n} « {fr} » : « {exact[fr]} » / « {en} »')
                exact.setdefault(fr, en)
    # ligne de journal de session horodatée : « AAAA-MM-JJ HH:MM:SS message »
    patterns.append(('', [r'(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (.+)', '{1} {2}']))
    # les gabarits les plus précis d'abord (plus de texte fixe), pour qu'un gabarit générique ne les masque pas
    patterns.sort(key=lambda p: -len(p[0].replace('{}', '')))
    return exact, [p for _, p in patterns], conflits


if __name__ == '__main__':
    exact, patterns, conflits = construire()
    for c in conflits:
        print('traductions différentes :', c, file=sys.stderr)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump({'exact': exact, 'patterns': patterns}, f, ensure_ascii=False, indent=0, sort_keys=True)
        f.write('\n')
    print(f'{os.path.relpath(OUT, R)} : {len(exact)} textes, {len(patterns)} motifs')
    sys.exit(1 if conflits else 0)
