#!/usr/bin/env python3
"""Captures et contrôle de l'accès administrateur (règle commune des appliances) sur une appliance kastel réelle
(Playwright, Chromium), en thème clair et sombre, en français et en anglais.

Scénarios (KASTEL_SCENARIO) :
  totp        compte de l'OVF avec double authentification, pas encore enrôlé : écran du compte préparé, écran
              « Activer la double authentification » (QR code, secret, URI) dans les 4 variantes, enrôlement par un
              code calculé depuis le secret affiché, étapes Machine et Accès centralisé passées, puis connexion : le code est exigé (capture du champ), refusé
              s'il est faux, accepté s'il est juste. Le secret enrôlé est écrit dans KASTEL_SECRET_OUT.
  motdepasse  compte de l'OVF sans double authentification : connexion par identifiant + mot de passe seuls,
              champ du code jamais affiché, tableau de bord.
  enrolement  aucun compte (après « kastel-ctl reset-admin ») : assistant du code d'enrôlement avec la case
              « Activer la double authentification (TOTP) » cochée d'office.
  admin       compte sans double authentification : ordre du menu Administration, pages Accès & sécurité, Système,
              Mises à jour, Alertes, Journaux, Journal d'audit et fenêtre « Mon compte » (captures admin-*).

Paramètres : KASTEL_URL, KASTEL_USER, KASTEL_PASSWORD, KASTEL_CAPTURES (défaut ~/captures/kastel/acces-admin),
KASTEL_INSECURE=1 (clé du certificat autosigné épinglée, tools/tlspin.py). Code de sortie 1 si un contrôle échoue ou
si la console du navigateur a une erreur (hors refus 401 attendus).
"""
import base64
import hashlib
import hmac
import os
import struct
import sys
import time

from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tlspin  # noqa: E402

URL = os.environ['KASTEL_URL'].rstrip('/')
USER = os.environ.get('KASTEL_USER', 'kastel-admin')
PASSWORD = os.environ.get('KASTEL_PASSWORD', '')
OUT = os.path.expanduser(os.environ.get('KASTEL_CAPTURES', '~/captures/kastel/acces-admin'))
SCENARIO = os.environ.get('KASTEL_SCENARIO', 'motdepasse')
VARIANTES = [(l, t) for l in ('fr', 'en') for t in ('light', 'dark')]
erreurs, controles = [], []


def totp(secret: str, t: float | None = None) -> str:
    key = base64.b32decode(secret + '=' * (-len(secret) % 8), casefold=True)
    d = hmac.new(key, struct.pack('>Q', int((t or time.time()) // 30)), hashlib.sha1).digest()
    o = d[-1] & 15
    return '%06d' % ((struct.unpack('>I', d[o:o + 4])[0] & 0x7FFFFFFF) % 1000000)


def controle(nom: str, ok: bool, detail: str = ''):
    controles.append((nom, ok, detail))
    print(('OK   ' if ok else 'ÉCHEC') + f' {nom} {detail}', flush=True)


def contexte(b, lang, theme):
    ctx = b.new_context(viewport={'width': 1440, 'height': 900}, color_scheme=theme,
                        locale='fr-FR' if lang == 'fr' else 'en-GB')
    ctx.add_init_script(f"try {{ localStorage.setItem('kastel.lang', '{lang}'); localStorage.removeItem('kastel.theme'); }} catch (e) {{}}")
    page = ctx.new_page()
    page.on('console', lambda m: erreurs.append((lang, theme, m.text)) if m.type == 'error' and '401' not in m.text else None)
    page.on('pageerror', lambda e: erreurs.append((lang, theme, str(e))))
    return ctx, page


def cap(page, nom, lang, theme, full=False):
    page.wait_for_timeout(500)
    page.screenshot(path=os.path.join(OUT, f'{nom}-{"clair" if theme == "light" else "sombre"}-{lang}.png'),
                    full_page=full)


def connexion(page, user, pw):
    page.goto(URL + '/#/login')
    page.wait_for_selector('.auth-card form')
    page.wait_for_timeout(300)
    f = page.locator('.auth-card form input')
    f.nth(0).fill(user)
    f.nth(1).fill(pw)
    page.locator('.auth-card form button[type=submit]').click()
    return f


def scenario_totp(b):
    secret = None
    for i, (lang, theme) in enumerate(VARIANTES):
        ctx, page = contexte(b, lang, theme)
        page.goto(URL + '/#/setup')
        page.wait_for_selector('.setup-card form')
        champs = page.locator('.setup-card form input')
        controle(f'compte préparé prérempli ({lang})', champs.nth(0).input_value() == USER, champs.nth(0).input_value())
        cap(page, 'assistant-compte-ovf', lang, theme)
        champs.nth(1).fill(PASSWORD)
        page.locator('.setup-card form button[type=submit]').click()
        page.wait_for_selector('.qr svg')
        secret = page.locator('.qr-secret').inner_text().replace(' ', '')
        controle(f'QR code + secret affichés ({lang}/{theme})', len(secret) >= 32, f'{len(secret)} caractères')
        if page.locator('.setup-card summary').count():
            page.locator('.setup-card summary').first.click()     # URI otpauth dépliée pour la capture
        cap(page, 'activer-double-authentification', lang, theme, full=True)
        if i == len(VARIANTES) - 1:
            champs = page.locator('.setup-card form input')
            champs.last.fill('000000')
            page.locator('.setup-card form button[type=submit]').click()
            page.wait_for_timeout(1200)
            controle('code faux refusé à l\'enrôlement', page.locator('.qr svg').count() == 1)
            champs.last.fill(totp(secret))
            page.locator('.setup-card form button[type=submit]').click()
            page.wait_for_selector('.setup-card form button.btn-ghost', timeout=15000)
            controle('double authentification activée, étape Machine', True)
            cap(page, 'assistant-machine', lang, theme)
            page.locator('.setup-card form button.btn-ghost').click()
            page.wait_for_selector('.setup-card a.rel[href="#/access"]', timeout=8000)
            cap(page, 'assistant-acces-centralise', lang, theme)
            page.locator('.setup-card .btn-row button.btn-primary').click()
            page.wait_for_selector('a[href="#/dashboard"].btn', timeout=15000)
            cap(page, 'assistant-fini', lang, theme)
        ctx.close()
    if os.environ.get('KASTEL_SECRET_OUT'):
        with open(os.environ['KASTEL_SECRET_OUT'], 'w') as f:
            f.write(secret + '\n')
    for i, (lang, theme) in enumerate(VARIANTES):
        ctx, page = contexte(b, lang, theme)
        f = connexion(page, USER, PASSWORD)
        f.nth(2).wait_for(state='visible', timeout=8000)
        controle(f'mot de passe juste : code exigé ({lang}/{theme})', f.nth(2).is_visible())
        cap(page, 'connexion-code-exige', lang, theme)
        if i == 0:
            f.nth(2).fill('000000')
            page.locator('.auth-card form button[type=submit]').click()
            page.wait_for_timeout(1500)
            controle('code faux refusé à la connexion', page.locator('.sidenav .nav-item').count() == 0 and '#/login' in page.url)
            cap(page, 'connexion-code-refuse', lang, theme)
            # code de la fenêtre suivante (celui de l'enrôlement ne serait pas accepté deux fois : anti-rejeu)
            f.nth(2).fill(totp(secret, time.time() + 30))
            page.locator('.auth-card form button[type=submit]').click()
            page.wait_for_selector('.sidenav .nav-item', timeout=15000)
            controle('code juste : connecté', True)
            cap(page, 'connecte-totp', lang, theme)
        ctx.close()


def scenario_motdepasse(b):
    for lang, theme in VARIANTES:
        ctx, page = contexte(b, lang, theme)
        page.goto(URL + '/#/login')
        page.wait_for_selector('.auth-card form')
        f = page.locator('.auth-card form input')
        controle(f'champ du code masqué ({lang}/{theme})', not f.nth(2).is_visible())
        f.nth(0).fill(USER)
        f.nth(1).fill(PASSWORD)
        cap(page, 'connexion-mot-de-passe', lang, theme)
        page.locator('.auth-card form button[type=submit]').click()
        page.wait_for_selector('.sidenav .nav-item', timeout=15000)
        me = page.evaluate("() => fetch('/api/v1/me').then(r => r.json())")
        controle(f'connecté sans code, totp faux ({lang}/{theme})', me.get('totp') is False, str(me.get('name')))
        cap(page, 'connecte-mot-de-passe', lang, theme)
        ctx.close()


def scenario_enrolement(b):
    for lang, theme in VARIANTES:
        ctx, page = contexte(b, lang, theme)
        page.goto(URL + '/#/setup')
        page.wait_for_selector('.setup-card form')
        case = page.locator('.setup-card form input[type=checkbox]')
        controle(f'case TOTP cochée d\'office ({lang}/{theme})', case.count() == 1 and case.is_checked())
        cap(page, 'assistant-code-enrolement', lang, theme, full=True)
        ctx.close()


def scenario_admin(b):
    """Pages d'administration communes (règle docs/socle-administration-applis.md) : compte sans TOTP (OVF)."""
    pages = [('access', 'admin-acces-securite'), ('system', 'admin-systeme'), ('updates', 'admin-mises-a-jour'),
             ('alerts', 'admin-alertes'), ('logs', 'admin-journaux'), ('audit', 'admin-journal-audit')]
    for lang, theme in VARIANTES:
        ctx, page = contexte(b, lang, theme)
        connexion(page, USER, PASSWORD)
        page.wait_for_selector('.sidenav .nav-item', timeout=15000)
        menu = page.evaluate("() => K.SECTIONS.filter((s) => s.group === 'Administration').map((s) => s.key)")
        controle(f'ordre du menu Administration ({lang}/{theme})',
                 menu == ['access', 'settings', 'system', 'updates', 'config', 'alerts', 'logs', 'audit', 'ports', 'about'],
                 ','.join(menu))
        for route, nom in pages:
            page.goto(URL + '/#/' + route)
            page.wait_for_selector('.card', timeout=15000)
            page.wait_for_timeout(800)
            controle(f'page {route} ({lang}/{theme})', page.locator('.card').count() >= 1)
            cap(page, nom, lang, theme, full=True)
        page.locator('.tb-user').click()
        page.locator('.tb-menu-item').first.click()
        page.wait_for_selector('.modal', timeout=8000)
        cap(page, 'admin-mon-compte', lang, theme)
        ctx.close()


def main():
    os.makedirs(OUT, exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch(args=tlspin.chromium_args(URL) if os.environ.get('KASTEL_INSECURE') == '1' else [])
        {'totp': scenario_totp, 'motdepasse': scenario_motdepasse, 'enrolement': scenario_enrolement,
         'admin': scenario_admin}[SCENARIO](b)
        b.close()
    for e in erreurs:
        print('ERREUR console', *e, sep=' | ')
    return 1 if erreurs or not all(ok for _, ok, _ in controles) else 0


if __name__ == '__main__':
    sys.exit(main())
