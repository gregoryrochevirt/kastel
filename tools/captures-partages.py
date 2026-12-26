#!/usr/bin/env python3
"""Captures de la sauvegarde de partages de fichiers (0.3.0) sur une appliance kastel réelle (Playwright, Chromium),
en thème clair et sombre, en français et en anglais : liste des partages, détail avec points, formulaire SMB et NFS,
essai d'accès, navigation d'un point, fenêtre de restauration, recherche globale, points de restauration, Ports.

Les partages et leurs points doivent déjà exister (tools/essais/partages.py). Compte sans double authentification.
Paramètres : KASTEL_URL, KASTEL_USER, KASTEL_PASSWORD, KASTEL_CAPTURES (défaut ~/captures/kastel/partages),
KASTEL_RECHERCHE (motif de la recherche globale, défaut bilan), KASTEL_INSECURE=1 (certificat autosigné épinglé).
Code de sortie 1 si un contrôle échoue ou si la console du navigateur a une erreur.
"""
import os
import sys

from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tlspin  # noqa: E402

URL = os.environ['KASTEL_URL'].rstrip('/')
USER = os.environ.get('KASTEL_USER', 'kastel-admin')
PASSWORD = os.environ.get('KASTEL_PASSWORD', '')
OUT = os.path.expanduser(os.environ.get('KASTEL_CAPTURES', '~/captures/kastel/partages'))
MOTIF = os.environ.get('KASTEL_RECHERCHE', 'bilan')
VARIANTES = [(l, t) for l in ('fr', 'en') for t in ('light', 'dark')]
erreurs, controles = [], []


def controle(nom, ok, detail=''):
    controles.append((nom, ok, detail))
    print(('OK   ' if ok else 'ÉCHEC') + f' {nom} {detail}', flush=True)


def cap(page, nom, lang, theme, full=False):
    page.wait_for_timeout(600)
    page.screenshot(path=os.path.join(OUT, f'{nom}-{"clair" if theme == "light" else "sombre"}-{lang}.png'), full_page=full)


def fermer_modale(page):
    page.keyboard.press('Escape')
    page.wait_for_timeout(300)


def variante(b, lang, theme):
    ctx = b.new_context(viewport={'width': 1440, 'height': 900}, color_scheme=theme, locale='fr-FR' if lang == 'fr' else 'en-GB',
                        accept_downloads=True)
    ctx.add_init_script(f"try {{ localStorage.setItem('kastel.lang', '{lang}'); localStorage.removeItem('kastel.theme'); }} catch (e) {{}}")
    page = ctx.new_page()
    page.on('console', lambda m: erreurs.append((lang, theme, m.text)) if m.type == 'error' and '401' not in m.text else None)
    page.on('pageerror', lambda e: erreurs.append((lang, theme, str(e))))
    page.goto(URL + '/#/login')
    page.wait_for_selector('.auth-card form')
    f = page.locator('.auth-card form input')
    f.nth(0).fill(USER)
    f.nth(1).fill(PASSWORD)
    page.locator('.auth-card form button[type=submit]').click()
    page.wait_for_selector('.sidenav .nav-item', timeout=15000)

    # liste + détail
    page.goto(URL + '/#/shares')
    page.wait_for_selector('.orow', timeout=15000)
    n = page.locator('.orow').count()
    controle(f'partages listés ({lang}/{theme})', n >= 2, str(n))
    cap(page, 'partages-liste', lang, theme)
    page.locator('.orow').first.click()
    page.wait_for_selector('.detail .detail-point', timeout=15000)
    controle(f'détail avec points ({lang}/{theme})', page.locator('.detail .detail-point').count() >= 1)
    cap(page, 'partages-detail', lang, theme)

    # formulaire (modifier le partage sélectionné) puis ajout NFS
    page.locator('.detail-foot button').nth(2).click()
    page.wait_for_selector('.modal', timeout=8000)
    cap(page, 'partages-formulaire', lang, theme)
    fermer_modale(page)

    # essai d'accès
    page.locator('.detail-foot button').nth(1).click()
    page.wait_for_selector('.modal .note', timeout=60000)
    ok = page.locator('.modal .note-ok').count() == 1
    controle(f'essai d\'accès réussi ({lang}/{theme})', ok)
    cap(page, 'partages-essai-acces', lang, theme)
    fermer_modale(page)

    # navigation d'un point + sélection + fenêtre de restauration
    page.locator('.detail .detail-point a.btn').first.click()
    page.wait_for_selector('.fx-path', timeout=20000)
    page.wait_for_timeout(500)
    controle(f'navigation du point ({lang}/{theme})', page.locator('table tbody tr').count() >= 1)
    cap(page, 'partages-navigation', lang, theme)
    dossier = page.locator('button.fx-name:not(.file)')
    if dossier.count():
        dossier.first.click()
        page.wait_for_timeout(1200)
    page.locator('table tbody tr input[type=checkbox]').first.check()
    page.wait_for_selector('.fx-sel:not([hidden])')
    cap(page, 'partages-selection', lang, theme)
    page.locator('.fx-sel .btn-primary').click()
    page.wait_for_selector('.modal', timeout=10000)
    cap(page, 'partages-restauration', lang, theme)
    fermer_modale(page)

    # recherche globale
    page.goto(URL + f'/#/files?q={MOTIF}')
    page.wait_for_selector('.res-path', timeout=20000)
    page.wait_for_timeout(500)
    controle(f'recherche « {MOTIF} » trouve un partage ({lang}/{theme})', page.locator('.res-path').count() >= 1)
    cap(page, 'partages-recherche', lang, theme)

    # points de restauration et ports
    page.goto(URL + '/#/points')
    page.wait_for_selector('.card', timeout=15000)
    cap(page, 'partages-points', lang, theme)
    page.goto(URL + '/#/ports')
    page.wait_for_selector('.card', timeout=15000)
    page.wait_for_timeout(800)
    txt = page.content()
    controle(f'ports 445 et 2049 affichés ({lang}/{theme})', '445' in txt and '2049' in txt)
    cap(page, 'partages-ports', lang, theme, full=True)
    ctx.close()


def main():
    os.makedirs(OUT, exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch(args=tlspin.chromium_args(URL) if os.environ.get('KASTEL_INSECURE') == '1' else [])
        for lang, theme in VARIANTES:
            variante(b, lang, theme)
        b.close()
    for e in erreurs:
        print('ERREUR console', *e, sep=' | ')
    return 1 if erreurs or not all(ok for _, ok, _ in controles) else 0


if __name__ == '__main__':
    sys.exit(main())
