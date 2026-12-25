#!/usr/bin/env python3
"""Contrôle de la traduction anglaise de l'interface kastel (repris de kstore/tools/i18n-check.py).

Échoue (code retour 1) si l'un de ces contrôles trouve quelque chose :
1. un texte français des fichiers JS de l'interface (littéraux de chaîne de app.js et pages/*.js) sans traduction
   dans server/kastel/static/i18n/en.json (entrée exacte, motif ou fragment d'un motif) ;
2. un texte français en dur dans les fichiers HTML de static/ (index.html) : ils ne doivent porter aucun texte,
   tout passe par l'interface et son dictionnaire ;
3. un message du serveur (erreurs HTTP, exceptions, journaux de session, alertes, états ; relevé automatique par
   tools/i18n/server_strings.py) qu'aucune entrée de en.json ne traduit ;
4. un texte français ou anglais manquant dans un document HTML autonome de docs/ (architecture.html : attributs
   data-fr / data-en appariés) ;
5. en.json en retard sur tools/i18n/*.tsv (relancer tools/i18n/build-en.py).

Usage : python3 tools/i18n-check.py            liste ce qui manque (code retour 1 s'il en reste)
        python3 tools/i18n-check.py --json     idem, en JSON
        python3 tools/i18n-check.py --all      tous les textes français relevés, traduits ou non
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
STATIC = RACINE / 'server' / 'kastel' / 'static'
DICO = STATIC / 'i18n' / 'en.json'

# mots qui trahissent une phrase française (en plus des lettres accentuées)
MOTS_FR = set('''le la les un une des du de et ou à au aux pour avec sans sur sous dans est sont pas ne plus
ce cet cette ces son sa ses leur leurs qui que quoi dont par en été être avoir aucun aucune tout toute tous toutes
nouveau nouvelle ajouter supprimer modifier annuler fermer enregistrer appliquer créer choisir nom adresse
disque disques réseau partage partages utilisateur groupe groupes compte comptes mot passe jour mise oui non
lecture écriture taille état actif passif témoin nœud nœuds secours panne rien encore déjà ici selon puis'''.split())
# littéraux sans espace ni accent pris pour du code, sauf mots capitalisés (libellés d'un mot : « Fermer »)
CODE = re.compile(r'^[\w.\-:/#?=&%+*@!$\[\]{}()<>,;|^~\\]*$')
IGNORE = set(json.loads((RACINE / 'tools' / 'i18n' / 'ignore.json').read_text(encoding='utf-8'))) \
    if (RACINE / 'tools' / 'i18n' / 'ignore.json').exists() else set()


def litteraux(src: str):
    """Littéraux de chaîne d'un source JS (commentaires et expressions régulières sautés). Gabarits `…${x}…` :
    parties fixes seulement."""
    i, n, out = 0, len(src), []
    dernier = ''   # dernier caractère significatif (pour distinguer division et expression régulière)
    while i < n:
        c = src[i]
        if c in ' \t\r\n':
            i += 1
            continue
        if src.startswith('//', i):
            i = src.find('\n', i)
            i = n if i < 0 else i
            continue
        if src.startswith('/*', i):
            j = src.find('*/', i + 2)
            i = n if j < 0 else j + 2
            continue
        if c in '\'"`':
            j, buf, parts = i + 1, [], []
            while j < n and src[j] != c:
                if src[j] == '\\' and j + 1 < n:
                    e = src[j + 1]
                    buf.append({'n': '\n', 't': '\t', 'u': None}.get(e, e))
                    if e == 'u':
                        hx = src[j + 2:j + 6]
                        buf[-1] = chr(int(hx, 16)) if re.fullmatch(r'[0-9a-fA-F]{4}', hx) else ''
                        j += 4
                    j += 2
                    continue
                if c == '`' and src.startswith('${', j):
                    parts.append(''.join(buf)); buf = []
                    prof, j = 1, j + 2
                    while j < n and prof:
                        prof += {'{': 1, '}': -1}.get(src[j], 0)
                        j += 1
                    continue
                buf.append(src[j])
                j += 1
            parts.append(''.join(buf))
            out.extend(p for p in parts if p)
            i = j + 1
            dernier = 'x'
            continue
        if c == '/' and (dernier in '' '(,=:[!&|?{};+-*%<>~^' or re.search(r'(return|typeof|case)\s*$', src[max(0, i - 8):i])):
            j, cls = i + 1, False
            while j < n and src[j] != '\n':
                if src[j] == '\\':
                    j += 2
                    continue
                if src[j] == '[':
                    cls = True
                elif src[j] == ']':
                    cls = False
                elif src[j] == '/' and not cls:
                    break
                j += 1
            i = j + 1
            while i < n and src[i].isalpha():
                i += 1
            dernier = 'x'
            continue
        dernier = c if not (c.isalnum() or c in '_$') else 'x'
        i += 1
    return out


def textes_schema(src: str):
    """Textes de ha-schema.js : contenu des balises et aria-label du HTML embarqué, textes des situations."""
    out = []
    for m in re.finditer(r'const HTML = ("(?:[^"\\]|\\.)*");', src):
        html = json.loads(m.group(1))
        out += [t for t in re.findall(r'>([^<>]+)<', html)]
        out += re.findall(r'aria-label="([^"]+)"', html)
        out += re.findall(r'title="([^"]+)"', html)
    for m in re.finditer(r'var (?:S|SIM) = (\{.*?\})[,;]', src):
        try:
            d = json.loads(m.group(1))
        except ValueError:
            continue

        def walk(x):
            if isinstance(x, str):
                out.append(x)
            elif isinstance(x, dict):
                for v in x.values():
                    walk(v)
            elif isinstance(x, list):
                for v in x:
                    walk(v)
        walk(d)
    import html as _h
    return [_h.unescape(t) for t in out]


def francais(s: str) -> bool:
    t = s.strip()
    if len(t) < 2 or not re.search(r'[A-Za-zÀ-ÿœŒ]', t):
        return False
    if t in IGNORE:
        return False
    if re.search(r'[àâçéèêëîïôûùüÿœÀÂÇÉÈÊËÎÏÔÛÙÜŒ«»]', t):
        return True
    if re.match(r'^(https?:|/api/|/static/|#/|\.|--|[a-z-]+:)', t):
        return False
    if CODE.match(t):
        # un seul mot : libellé seulement s'il commence par une majuscule suivie de minuscules
        return bool(re.fullmatch(r"[A-Z][a-z]{2,}", t)) and t not in IGNORE
    mots = set(re.findall(r"[a-zà-ÿœ]+", t.lower()))
    return bool(mots & MOTS_FR)


def arg(nom):
    return sys.argv[sys.argv.index(nom) + 1] if nom in sys.argv else None


def charger():
    exact, pats, fragments = {}, [], []
    for f in [DICO] + ([Path(arg('--avec'))] if arg('--avec') else []):
        if not f.exists():
            continue
        d = json.loads(f.read_text(encoding='utf-8'))
        exact.update(d.get('exact', {}))
        pats += d.get('patterns', [])
        fragments += d.get('fragments', [])
    motifs = [re.compile(p) for p, _ in pats]
    return exact, motifs, [p for p, _ in pats], fragments


def couvert(t: str, exact, motifs, sources, fragments) -> bool:
    s = t.strip()
    if s in exact:
        return True
    if any(m.fullmatch(s) for m in motifs):
        return True
    return s in fragments


def releve():
    vus = {}
    fichiers = [STATIC / 'app.js'] + sorted((STATIC / 'pages').glob('*.js'))
    if arg('--fichiers'):
        garde = set(arg('--fichiers').split(','))
        fichiers = [f for f in fichiers if f.name in garde]
    for f in fichiers:
        src = f.read_text(encoding='utf-8')
        lits = textes_schema(src) if f.name == 'ha-schema.js' else litteraux(src)
        for s in lits:
            if francais(s):
                vus.setdefault(s.strip(), set()).add(f.name)
    return vus


def serveur_manquants(exact, motifs):
    """Gabarits de messages du serveur sans traduction : la valeur variable {} est remplacée par un échantillon."""
    sys.path.insert(0, str(RACINE / 'tools' / 'i18n'))
    import server_strings
    manque = {}
    for g, ou in server_strings.releve().items():
        ech = g.replace('{}', 'Zq7')
        if ech in exact or any(m.fullmatch(ech) for m in motifs):
            continue
        manque[g] = ou
    return manque


def html_manquants():
    """Textes en dur dans les fichiers HTML de l'interface (hors <script>, <style> et titre « kastel »)."""
    out = {}
    for f in sorted(STATIC.glob('*.html')):
        src = re.sub(r'<(script|style)\b.*?</\1>', '', f.read_text(encoding='utf-8'), flags=re.S | re.I)
        for t in re.findall(r'>([^<>]+)<', src) + re.findall(r'(?:title|aria-label|alt)="([^"]+)"', src):
            t = t.strip()
            if t and t != 'kastel' and re.search(r'[A-Za-zÀ-ÿ]', t):
                out.setdefault(t, []).append(f.name)
    return out


def docs_manquants():
    """Documents HTML autonomes de docs/ : chaque bloc français (lang-show="fr") a son pendant anglais, mêmes
    sections ; thème et langue posés dans <head> avant le premier rendu."""
    out = {}
    for f in sorted((RACINE / 'docs').glob('*.html')):
        src = f.read_text(encoding='utf-8')
        if 'lang-show=' not in src:
            out[f'{f.name} : pas de version anglaise (blocs lang-show)'] = [f.name]
            continue
        if src.count('lang-show="fr"') != src.count('lang-show="en"'):
            out[f'{f.name} : blocs lang-show fr/en en nombre différent'] = [f.name]
        fr = set(re.findall(r'id="([\w-]+)-fr"', src))
        en = set(re.findall(r'id="([\w-]+)-en"', src))
        for x in sorted(fr ^ en):
            out[f'{f.name} : section {x} dans une seule langue'] = [f.name]
        tete = src.split('</head>', 1)[0]
        if 'data-theme' not in tete or 'data-lang' not in tete:
            out[f'{f.name} : thème ou langue non posés dans <head> (flash au chargement)'] = [f.name]
    return out


def dico_a_jour():
    sys.path.insert(0, str(RACINE / 'tools' / 'i18n'))
    import importlib.util
    spec = importlib.util.spec_from_file_location('build_en', RACINE / 'tools' / 'i18n' / 'build-en.py')
    b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)
    exact, patterns, _ = b.construire()
    d = json.loads(DICO.read_text(encoding='utf-8'))
    return d.get('exact') == exact and d.get('patterns') == patterns


def erreurs_non_traduites() -> dict:
    """Messages d'erreur du serveur affichés tels quels : ApiError doit traduire le détail (app.js) et tout champ
    « error » d'une réponse de l'API inséré dans un texte doit passer par K.t."""
    out = {}
    st = RACINE / 'server' / 'kastel' / 'static'
    app = (st / 'app.js').read_text(encoding='utf-8')
    m = re.search(r'class ApiError[^\n]*', app)
    if not m or 'K.t(' not in m.group(0):
        out['ApiError ne traduit pas le détail des erreurs du serveur'] = ['app.js']
    for f in sorted(st.glob('pages/*.js')) + [st / 'app.js']:
        for n, l in enumerate(f.read_text(encoding='utf-8').splitlines(), 1):
            for v in re.finditer(r'\b\w+:\s*((?:\w+\.)+error)\b', l):
                avant = l[:v.start(1)]
                if not avant.rstrip().endswith('K.t('):
                    out[f'champ {v.group(1)} affiché sans K.t'] = [f'{f.name}:{n}']
    return out


def main():
    vus = releve()
    exact, motifs, sources, fragments = charger()
    manque = {s: sorted(f) for s, f in vus.items() if '--all' in sys.argv or not couvert(s, exact, motifs, sources, fragments)}
    groupes = [('interface (JS)', manque), ('HTML de l\'interface', html_manquants()),
               ('messages du serveur', serveur_manquants(exact, motifs)), ('documents docs/', docs_manquants()),
               ('erreurs affichées', erreurs_non_traduites())]
    if not dico_a_jour():
        groupes.append(('dictionnaire', {'en.json en retard sur tools/i18n/*.tsv : lancer tools/i18n/build-en.py': ['en.json']}))
    if '--json' in sys.argv:
        print(json.dumps({g: m for g, m in groupes}, ensure_ascii=False, indent=1))
    else:
        for g, m in groupes:
            for s, f in sorted(m.items(), key=lambda x: (x[1], x[0])):
                print(f'{g}\t{",".join(sorted(set(f)))}\t{s}')
        nserv = len(__import__('server_strings').releve())
        print(f'{len(manque)} texte(s) d\'interface non traduit(s) sur {len(vus)} relevé(s) ; '
              f'{len(groupes[2][1])} message(s) serveur non couvert(s) sur {nserv} ; '
              f'{sum(len(m) for _, m in groupes[1:2] + groupes[3:])} autre(s) défaut(s)', file=sys.stderr)
    total = sum(len(m) for _, m in groupes)
    return 1 if total and '--all' not in sys.argv else 0


if __name__ == '__main__':
    sys.exit(main())
