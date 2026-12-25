#!/usr/bin/env python3
"""Relève les messages que le serveur kastel peut renvoyer à l'interface : détail des erreurs HTTP, exceptions
(RuntimeError, ValueError, erreurs propres aux modules), lignes de journal de session (log, wait), alertes,
journal d'application de la configuration, erreurs écrites en SQL. Chaque message devient un gabarit où les valeurs
variables (f-string, concaténation) sont notées {} ; tools/i18n-check.py vérifie que chaque gabarit est couvert par
une entrée de tools/i18n/en-server.tsv.

Usage : python3 tools/i18n/server_strings.py   (liste les gabarits, un par ligne, avec fichier:ligne)"""
from __future__ import annotations

import ast
import re
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
SERVEUR = RACINE / 'server' / 'kastel'
# appels dont les arguments texte partent vers l'interface
APPELS = re.compile(r'^(HTTPException|\w+Error|\w+Exception|ErreurMaj|log|wait|alert|journal|append)$')
# appels « append » hors du journal d'application de la configuration : listes internes (requêtes SQL, chemins)
TEXTE = re.compile(r'[A-Za-zÀ-ÿ]{2}')
# valeurs renvoyées telles quelles par l'API et affichées : états (sessions, points, montages, VM), cohérence,
# source du SLA effectif (sla.py), nom d'un jeton d'API (auth.py)
EXTRA = {
    'en attente': 'jobs.py', 'en cours': 'jobs.py', 'réussie': 'jobs.py', 'échec': 'jobs.py', 'annulée': 'jobs.py',
    'vérifié': 'verify.py', 'non vérifié': 'verify.py', 'test en cours': 'verify.py', 'échec du test': 'verify.py',
    'applicative': 'backup.py', 'brute': 'backup.py', 'arrêt': 'backup.py', 'complet': 'backup.py',
    'incrémental': 'backup.py', 'montage': 'mounts.py', 'prêt': 'mounts.py', 'protégée': 'app.py',
    'non protégée': 'app.py', 'RPO dépassé': 'app.py', 'étiquette {}': 'sla.py', 'dossier {}': 'sla.py',
    'jeton {}': 'auth.py',
}
# valeurs d'énumération affichées par l'interface : relevées automatiquement (voir enumerations())
CHAMPS_ENUM = {'state', 'verified', 'kind', 'consistency', 'mode', 'protection', 'status', 'type', 'level'}
LISTES_ENUM = re.compile(r'^(MODES|\w+_(MODES|ETATS|STATES|KINDS|TYPES))$')
# identifiants techniques (anglais, protocole, API vSphere/OVF) : l'interface les affiche par ses propres libellés
CODES = {'ok', 'after', 'json', 'dhcp', 'static', 'vm', 'folder', 'datacenter', 'tag', 'file', 'dir', 'striped',
         'modal', 'separator', 'vsphere-client-remote', 'nfs', 'VirtualMachine'}
VALEUR_ENUM = re.compile(r'^[a-zà-ÿA-Z][a-zà-ÿA-Z -]{1,40}$')
# fichiers de commande en ligne et outillage : messages pour la console, pas pour l'interface
EXCLUS = {'cli.py', 'premier.py'}


def gabarit(n: ast.AST) -> str | None:
    """Texte d'un argument : littéral, f-string ou concaténation ; valeurs variables → {}."""
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        return n.value
    if isinstance(n, ast.JoinedStr):
        return ''.join(v.value if isinstance(v, ast.Constant) else '{}' for v in n.values)
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
        a, b = gabarit(n.left), gabarit(n.right)
        if a is None and b is None:
            return None
        return (a if a is not None else '{}') + (b if b is not None else '{}')
    return None


def branches(args: list[ast.AST]) -> list[ast.AST]:
    """Textes des expressions conditionnelles d'une f-string ({"a " + x if c else "b"}) : messages à part entière."""
    out = []
    for a in args:
        for v in ast.walk(a):
            if isinstance(v, ast.FormattedValue) and isinstance(v.value, ast.IfExp):
                out += [v.value.body, v.value.orelse]
            if isinstance(v, ast.IfExp) and not isinstance(a, ast.JoinedStr):
                out += [v.body, v.orelse]
    return out


def nom_appel(c: ast.Call) -> str:
    return c.func.attr if isinstance(c.func, ast.Attribute) else getattr(c.func, 'id', '')


def _cles(n: ast.AST) -> str | None:
    """Nom du champ visé : p['state'], p.state, state=…, {'state': …}."""
    if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) and isinstance(n.slice.value, str):
        return n.slice.value
    if isinstance(n, ast.Attribute):
        return n.attr
    if isinstance(n, ast.Name):
        return n.id
    return None


def _textes(n: ast.AST) -> list[str]:
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        return [n.value]
    if isinstance(n, (ast.Tuple, ast.List, ast.Set)):
        return [e.value for e in n.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
    if isinstance(n, ast.IfExp):
        return _textes(n.body) + _textes(n.orelse)
    return []


def enumerations(f: Path, arbre: ast.AST) -> dict[str, list[str]]:
    """Valeurs d'énumération qui partent vers l'interface : listes MODES / *_ETATS…, valeurs affectées ou comparées
    aux champs d'état (state, verified, kind, mode…) en Python (dict, mot-clé, comparaison) et en SQL (state='…')."""
    out: dict[str, list[str]] = {}

    def ajoute(v, ligne):
        if v not in CODES and VALEUR_ENUM.match(v) and not re.fullmatch(r'[a-z]+(_[a-z]+)+', v):
            out.setdefault(v, []).append(f'{f.name}:{ligne}')
    for n in ast.walk(arbre):
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name) \
                and LISTES_ENUM.match(n.targets[0].id):
            for v in _textes(n.value):
                ajoute(v, n.lineno)
        elif isinstance(n, ast.Dict):
            for k, v in zip(n.keys, n.values):
                if isinstance(k, ast.Constant) and k.value in CHAMPS_ENUM:
                    for t in _textes(v):
                        ajoute(t, n.lineno)
        elif isinstance(n, ast.keyword) and n.arg in CHAMPS_ENUM:
            for t in _textes(n.value):
                ajoute(t, getattr(n, 'lineno', 0))
        elif isinstance(n, ast.Compare) and _cles(n.left) in CHAMPS_ENUM:
            for c in n.comparators:
                for t in _textes(c):
                    ajoute(t, n.lineno)
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and re.search(r'\b(SELECT|UPDATE|INSERT)\b', n.value):
            for m in re.finditer(r"\b(%s)\s*(?:=|!=|<>|IN\s*\()\s*'([^']+)'" % '|'.join(CHAMPS_ENUM), n.value):
                ajoute(m.group(2), n.lineno)
    return out


def releve() -> dict[str, list[str]]:
    vus: dict[str, list[str]] = {}
    for f in sorted(SERVEUR.glob('*.py')):
        if f.name in EXCLUS:
            continue
        arbre = ast.parse(f.read_text(encoding='utf-8'))
        for v, ou in enumerations(f, arbre).items():
            vus.setdefault(v, []).extend(ou)
        for n in ast.walk(arbre):
            # types de session (@jobs.register('…')) et catégories d'alerte (db.alert(niveau, 'catégorie', …)) :
            # identifiants repris dans les messages (« sauvegarde en échec : … »)
            if isinstance(n, ast.Call) and nom_appel(n) in ('register', 'alert') and len(n.args) >= (1 if nom_appel(n) == 'register' else 2):
                a = n.args[0] if nom_appel(n) == 'register' else n.args[1]
                if isinstance(a, ast.Constant) and isinstance(a.value, str) and re.fullmatch(r'[a-z][a-z-]+', a.value):
                    vus.setdefault(a.value, []).append(f'{f.name}:{n.lineno}')
            if isinstance(n, ast.Call) and APPELS.match(nom_appel(n)):
                nom = nom_appel(n)
                args = list(n.args) + [k.value for k in n.keywords if k.arg in (None, 'detail', 'msg', 'message', 'text')]
                if nom == 'alert':   # db.alert(niveau, type, cible, message)
                    args = args[3:4] + [k.value for k in n.keywords if k.arg == 'message']
                if nom == 'append' and f.name != 'configfile.py':
                    continue      # ailleurs, append remplit des listes internes (table LVM, requêtes)
                if nom == 'HTTPException':
                    args = args[1:2] + [k.value for k in n.keywords if k.arg == 'detail']
                for a in args + branches(args):
                    g = gabarit(a)
                    if g is None or not TEXTE.search(g.replace('{}', '')):
                        continue
                    if nom == 'append' and not re.search(r'[a-zà-ÿ]{3,} ', g):
                        continue
                    if re.match(r'^\s*(SELECT|UPDATE|INSERT|DELETE)\b', g):
                        continue
                    vus.setdefault(g.strip(), []).append(f'{f.name}:{n.lineno}')
            # messages d'erreur posés en SQL (sessions marquées en échec au redémarrage)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and re.match(r'^\s*UPDATE\b', n.value):
                for m in re.finditer(r"error\s*=\s*'([^']+)'", n.value):
                    vus.setdefault(m.group(1), []).append(f'{f.name}:{n.lineno}')
    for g, f in EXTRA.items():
        vus.setdefault(g, []).append(f)
    return vus


if __name__ == '__main__':
    for g, ou in sorted(releve().items()):
        print(f'{g}\t{ou[0]}')
