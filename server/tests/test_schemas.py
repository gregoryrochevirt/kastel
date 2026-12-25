"""Schémas : chaque lien (flèche, câble) part du bord d'une boîte et arrive sur le bord d'une boîte.

- schéma vivant de l'interface (static/pages/schema.js), rendu hors navigateur par tools/docs/rendu-schema-ui.js :
  chaque lien porte data-de / data-vers, ses extrémités doivent être sur le bord de ces boîtes (data-boite), avec
  une pointe (marker-end) ;
- schémas de la documentation (docs/images/*.svg, générés par tools/docs/schema-kastel.py) : chaque trait de liaison
  (classe « l » ou « cable », hors légende) a ses deux extrémités sur le bord d'un rectangle dessiné.
"""
import json
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[2]
NS = '{http://www.w3.org/2000/svg}'
TOL = 3.0

EXEMPLE = {
    'appliance': {'hostname': 'kastel-01a', 'version': '0.1.0', 'addresses': [{'iface': 'ens192', 'address': '192.0.2.30/24'}],
                  'lab_iface': 'ens224'},
    'vcenters': [{'host': '192.0.2.10', 'scope': ['dc1']}],
    'repositories': [{'name': 'depot', 'server': '192.0.2.40', 'export': '/srv/depot', 'mounted': True,
                      'free': 10, 'total': 20, 'points': 3}],
    'slas': [{'name': 'or', 'frequency_hours': 24, 'retention_points': 7, 'test_network': 'isole'}],
    'protected': 2,
    'last_backup': {'target_name': 'vm1', 'state': 'réussie', 'created': 1, 'ended': 2},
    'last_test': {'target_name': 'vm1', 'state': 'réussie', 'created': 1, 'ended': 2},
}


def extremites(d: str) -> tuple[tuple[float, float], tuple[float, float]]:
    """Premier et dernier point d'un chemin SVG fait de M/L/H/V (absolus ou relatifs)."""
    toks = re.findall(r'[MLHVmlhv]|-?\d+(?:\.\d+)?', d)
    x = y = 0.0
    debut = None
    cmd = None
    i = 0
    while i < len(toks):
        if toks[i].isalpha():
            cmd = toks[i]
            i += 1
            continue
        if cmd in ('M', 'L', 'm', 'l'):
            a, b = float(toks[i]), float(toks[i + 1])
            i += 2
            x, y = (x + a, y + b) if cmd.islower() else (a, b)
        elif cmd in ('H', 'h'):
            a = float(toks[i])
            i += 1
            x = x + a if cmd == 'h' else a
        elif cmd in ('V', 'v'):
            a = float(toks[i])
            i += 1
            y = y + a if cmd == 'v' else a
        else:
            raise ValueError(f'commande non prise en charge dans {d!r}')
        if debut is None:
            debut = (x, y)
    return debut, (x, y)


def sur_bord(p, r) -> bool:
    x, y = p
    x0, y0, x1, y1 = r
    dedans = x0 - TOL <= x <= x1 + TOL and y0 - TOL <= y <= y1 + TOL
    pres = min(abs(x - x0), abs(x - x1)) <= TOL or min(abs(y - y0), abs(y - y1)) <= TOL
    return dedans and pres


def boite(e) -> tuple[float, float, float, float]:
    x, y = float(e.get('x', 0)), float(e.get('y', 0))
    return x, y, x + float(e.get('width')), y + float(e.get('height'))


def svg_ui() -> ET.Element:
    if not shutil.which('node'):
        pytest.skip('node absent')
    r = subprocess.run(['node', str(RACINE / 'tools' / 'docs' / 'rendu-schema-ui.js')], input=json.dumps(EXEMPLE),
                       capture_output=True, text=True, check=True)
    return ET.fromstring(r.stdout.replace('<svg ', '<svg xmlns="http://www.w3.org/2000/svg" ', 1))


def test_schema_interface_liens_relies():
    s = svg_ui()
    boites = {e.get('data-boite'): boite(e) for e in s.iter(NS + 'rect') if e.get('data-boite')}
    liens = [e for e in s.iter(NS + 'path') if e.get('data-lien')]
    assert sorted(int(e.get('data-lien')) for e in liens) == [1, 2, 3, 4, 5]
    for e in liens:
        a, b = extremites(e.get('d'))
        n = e.get('data-lien')
        assert e.get('data-de') in boites and e.get('data-vers') in boites, n
        assert sur_bord(a, boites[e.get('data-de')]), f'lien {n} : départ {a} hors de « {e.get("data-de")} »'
        assert sur_bord(b, boites[e.get('data-vers')]), f'lien {n} : arrivée {b} hors de « {e.get("data-vers")} »'
        assert (e.get('marker-end') or '').startswith('url(#kfl-'), f'lien {n} sans pointe'
    ids = {m.get('id') for m in s.iter(NS + 'marker')}
    assert {'kfl-s', 'kfl-r', 'kfl-v'} <= ids


def svgs_doc():
    """SVG des schémas de la doc : fichiers docs/images/*.svg et schémas inclus dans la page autonome
    docs/architecture.html et docs/ports.html."""
    out = [(p.name, p.read_text(encoding='utf-8')) for p in sorted((RACINE / 'docs' / 'images').glob('kastel-*.svg'))]
    for nom in ('architecture.html', 'ports.html'):
        page = (RACINE / 'docs' / nom).read_text(encoding='utf-8')
        for i, m in enumerate(re.finditer(r'<svg\b.*?</svg>', page, re.S)):
            if 'viewBox' in m.group(0)[:400] and ('class="l' in m.group(0) or 'class="cable' in m.group(0)):
                out.append((f'{nom}#{i}', m.group(0)))
    return out


@pytest.mark.parametrize('nom,texte', svgs_doc(), ids=[n for n, _ in svgs_doc()])
def test_schemas_doc_liens_relies(nom, texte):
    if 'xmlns=' not in texte[:300]:
        texte = texte.replace('<svg ', '<svg xmlns="http://www.w3.org/2000/svg" ', 1)
    s = ET.fromstring(texte)
    vb = [float(v) for v in s.get('viewBox').split()]
    rects = [boite(e) for e in s.iter(NS + 'rect') if e.get('width') and e.get('height')
             and not (float(e.get('width')) >= vb[2] - 1 and float(e.get('height')) >= vb[3] - 1)]
    defauts = []
    for e in list(s.iter(NS + 'path')) + list(s.iter(NS + 'line')):
        cls = (e.get('class') or '').split()
        if not ({'l', 'cable'} & set(cls)) or 'legende' in cls:
            continue
        if e.tag == NS + 'line':
            a = (float(e.get('x1')), float(e.get('y1')))
            b = (float(e.get('x2')), float(e.get('y2')))
        else:
            a, b = extremites(e.get('d'))
        for nom, p in (('départ', a), ('arrivée', b)):
            if not any(sur_bord(p, r) for r in rects):
                defauts.append(f'{" ".join(cls)} {e.get("d") or (a, b)} : {nom} {p} sur aucune boîte')
    assert not defauts, '\n'.join(defauts)


MARGE = 4.0
MESURE_JS = """() => {
  const svg = document.querySelector('.live-schema > svg');
  const cadres = [...svg.children].filter((e) => e.tagName === 'rect' && /\\b(bx|bx-app|bx-iso|bx-zone)\\b/.test(e.getAttribute('class') || ''))
    .map((e) => ({ x: +e.getAttribute('x'), y: +e.getAttribute('y'), w: +e.getAttribute('width'), h: +e.getAttribute('height') }));
  const out = [];
  for (const t of svg.querySelectorAll(':scope > text, :scope > g > text')) {
    const b = t.getBBox(), ax = +t.getAttribute('x'), ay = +t.getAttribute('y');
    const c = cadres.filter((r) => ax >= r.x && ax <= r.x + r.w && ay >= r.y && ay <= r.y + r.h).sort((a, z) => a.w * a.h - z.w * z.h)[0];
    if (c) out.push({ texte: t.textContent, b: [b.x, b.y, b.x + b.width, b.y + b.height], r: [c.x, c.y, c.x + c.w, c.y + c.h] });
  }
  return out;
}"""


@pytest.mark.parametrize('lang', ['fr', 'en'])
def test_schema_interface_textes_dans_leur_boite(lang):
    """Chaque texte du schéma vivant tient entièrement dans la boîte qui le contient, avec une marge, en français
    comme en anglais (mesure réelle par Chromium : polices et tailles de kastel.css)."""
    if not shutil.which('node'):
        pytest.skip('node absent')
    sync_playwright = pytest.importorskip('playwright.sync_api').sync_playwright
    r = subprocess.run(['node', str(RACINE / 'tools' / 'docs' / 'rendu-schema-ui.js'), lang], input=json.dumps(EXEMPLE),
                       capture_output=True, text=True, check=True)
    st = RACINE / 'server' / 'kastel' / 'static'
    page_html = (f'<!DOCTYPE html><html lang="{lang}"><head><link rel="stylesheet" href="{(st / "styles.css").as_uri()}">'
                 f'<link rel="stylesheet" href="{(st / "kastel.css").as_uri()}"></head><body>'
                 f'<div class="live-schema">{r.stdout}</div></body></html>')
    f = Path(os.environ.get('KASTEL_TEST_DIR', '/var/tmp')) / f'schema-{lang}.html'
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(page_html, encoding='utf-8')
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={'width': 1440, 'height': 900})
        pg.goto(f.as_uri())
        mesures = pg.evaluate(MESURE_JS)
        b.close()
    assert len(mesures) > 30
    defauts = [f"« {m['texte']} » {[round(v) for v in m['b']]} déborde de {m['r']}" for m in mesures
               if m['b'][0] < m['r'][0] + MARGE or m['b'][2] > m['r'][2] - MARGE
               or m['b'][1] < m['r'][1] + 2 or m['b'][3] > m['r'][3] - 2]
    assert not defauts, '\n'.join(defauts)
