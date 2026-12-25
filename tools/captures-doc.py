#!/usr/bin/env python3
"""Captures de la page docs/architecture.html (schémas) en clair / sombre et français / anglais, choix posés comme
le ferait le lecteur (thème et langue mémorisés). Contrôle aussi l'absence d'erreur JavaScript.

Environnement : KASTEL_CAPTURES (défaut ~/captures/kastel), KASTEL_THEMES (dark,light), KASTEL_LANGS (fr,en).
Usage : python3 tools/captures-doc.py"""
import os
import pathlib
import sys

from playwright.sync_api import sync_playwright

RACINE = pathlib.Path(__file__).resolve().parents[1]
PAGE = (RACINE / 'docs' / 'architecture.html').as_uri()
OUT = os.path.expanduser(os.environ.get('KASTEL_CAPTURES', '~/captures/kastel'))
THEMES = os.environ.get('KASTEL_THEMES', 'dark,light').split(',')
LANGS = os.environ.get('KASTEL_LANGS', 'fr,en').split(',')


def main():
    os.makedirs(OUT, exist_ok=True)
    erreurs = []
    with sync_playwright() as p:
        b = p.chromium.launch()
        for lang in LANGS:
            for theme in THEMES:
                ctx = b.new_context(viewport={'width': 1440, 'height': 900}, color_scheme=theme,
                                    locale='fr-FR' if lang == 'fr' else 'en-GB')
                ctx.add_init_script(f"try {{ localStorage.setItem('kastel-doc-lang', '{lang}'); "
                                    f"localStorage.setItem('kastel-doc-theme', '{theme}'); }} catch (e) {{}}")
                page = ctx.new_page()
                page.on('pageerror', lambda e, l=lang, t=theme: erreurs.append((l, t, str(e))))
                page.goto(PAGE)
                page.wait_for_load_state('load')
                page.screenshot(path=os.path.join(OUT, f'doc-architecture-{theme}-{lang}.png'), full_page=True)
                ctx.close()
        b.close()
    for e in erreurs:
        print('ERREUR', *e, sep=' | ')
    print(f'{len(erreurs)} erreur(s) ; captures dans {OUT}')
    return 1 if erreurs else 0


if __name__ == '__main__':
    sys.exit(main())
