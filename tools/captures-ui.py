#!/usr/bin/env python3
"""Captures de l'interface web de kastel (Playwright, Chromium) : chaque page en thème clair et sombre, en français et
en anglais, avec contrôle des erreurs de la console du navigateur.

Paramètres (environnement, rien en dur) :
  KASTEL_URL           adresse de l'interface (ex. https://kastel.example.org)
  KASTEL_USER          compte local
  KASTEL_PASSWORD      mot de passe
  KASTEL_TOTP_SECRET   secret TOTP du compte (base32) ; le code est calculé à chaque connexion (vide : compte sans
                       double authentification)
  KASTEL_CAPTURES      dossier de sortie (défaut : ~/captures/kastel)
  KASTEL_PREFIX        préfixe des fichiers (défaut : ui)
  KASTEL_THEMES        thèmes (défaut : dark,light)   KASTEL_LANGS  langues (défaut : fr,en)
  KASTEL_SEARCH        motif de la page de recherche de fichiers (défaut : facture*)
  (pages sans session : connexion ; assistant seulement si demandé, sur une appliance non enrôlée)
  KASTEL_PAGES         pages à capturer, séparées par des virgules (défaut : toutes)
  KASTEL_INSECURE=1    fait confiance au certificat autosigné de l'appliance (clé épinglée, tools/tlspin.py) (son empreinte est affichée sur la console de
                       la VM : à contrôler avant). Sans cette variable, le certificat doit être reconnu par le système.
Code de sortie 1 si une page a produit une erreur de console ou une exception JavaScript.
"""
import base64
import hashlib
import hmac
import os
import urllib.parse
import struct
import sys
import time

from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tlspin  # noqa: E402

URL = os.environ['KASTEL_URL'].rstrip('/')
USER = os.environ.get('KASTEL_USER', '')   # identifiants : inutiles pour les seules pages sans session
PASSWORD = os.environ.get('KASTEL_PASSWORD', '')
SECRET = os.environ.get('KASTEL_TOTP_SECRET', '')
OUT = os.path.expanduser(os.environ.get('KASTEL_CAPTURES', '~/captures/kastel'))
PREFIX = os.environ.get('KASTEL_PREFIX', 'ui')
THEMES = os.environ.get('KASTEL_THEMES', 'dark,light').split(',')
LANGS = os.environ.get('KASTEL_LANGS', 'fr,en').split(',')
ONLY = [p for p in os.environ.get('KASTEL_PAGES', '').split(',') if p]


def totp(secret: str, t: float | None = None) -> str:
    key = base64.b32decode(secret + '=' * (-len(secret) % 8), casefold=True)
    msg = struct.pack('>Q', int((t or time.time()) // 30))
    d = hmac.new(key, msg, hashlib.sha1).digest()
    o = d[-1] & 15
    return '%06d' % ((struct.unpack('>I', d[o:o + 4])[0] & 0x7FFFFFFF) % 1000000)


def click(text):
    def run(page):
        page.get_by_role('button', name=text).first.click()
        page.wait_for_timeout(900)
    return run


def first_row(page):
    page.locator('.orow').first.click()
    page.wait_for_timeout(1200)


def first_journal(page):
    page.get_by_role('button', name='Journal').first.click() if page.get_by_role('button', name='Journal').count() else \
        page.get_by_role('button', name='Log').first.click()
    page.wait_for_timeout(1500)


def wait_search(page):
    """La recherche globale peut prendre quelques secondes sur un gros index : attendre la fin du chargement."""
    page.wait_for_function("() => !document.querySelector('.spin')", timeout=60000)   # fonction, pas expression : pas d'eval bloqué par la CSP
    page.wait_for_timeout(300)


def open_browse(page):
    """Première session de navigation ouverte : volume racine, dossier etc, un fichier sélectionné."""
    link = page.locator('a.btn[href*="explore?mid="]')
    if not link.count():
        raise RuntimeError('aucune session de navigation ouverte')
    link.first.click()
    page.wait_for_selector('.fx-vol')
    page.wait_for_timeout(800)
    vols = page.locator('.fx-vol:not([disabled])')
    for i in range(vols.count()):
        first = vols.nth(i).inner_text().split('\n')[0].strip()
        if first.endswith('→ /') or first.endswith('→ C:\\'):
            vols.nth(i).click()
            break
    page.wait_for_timeout(800)
    etc = page.locator('button.fx-name', has_text='etc')
    if etc.count():
        etc.first.click()
        page.wait_for_timeout(800)
    page.locator('.tbl tbody input[type=checkbox]').nth(0).check()
    page.wait_for_timeout(400)


# (nom, route, action après chargement, page pleine hauteur)
PAGES = [
    ('tableau-de-bord', 'dashboard', None, True),
    ('architecture', 'architecture', None, True),
    ('vms', 'vms', None, True),
    ('vm-detail', 'vms', first_row, True),
    ('points', 'points', None, False),
    ('slas', 'slas', first_row, True),
    ('recherche', 'files?q=' + urllib.parse.quote(os.environ.get('KASTEL_SEARCH', 'facture*')), wait_search, True),
    ('navigation', 'explore', None, True),
    ('navigation-point', 'explore', open_browse, False),
    ('vcenter', 'vcenters', first_row, False),
    ('depots', 'repositories', first_row, False),
    ('sessions', 'sessions', None, False),
    ('session-journal', 'sessions', first_journal, False),
    ('alertes', 'alerts', None, False),
    ('audit', 'audit', None, False),
    ('acces', 'access', None, True),
    ('reglages', 'settings', None, True),
    ('systeme', 'system', None, False),
    ('configuration', 'config', None, False),
    ('a-propos', 'about', None, False),
    ('ports', 'ports', None, True),
]


def main():
    os.makedirs(OUT, exist_ok=True)
    errors = []
    with sync_playwright() as p:
        insecure = os.environ.get('KASTEL_INSECURE') == '1'
        # certificat autosigné : clé épinglée dans Chromium (voir tools/tlspin.py), pas ignore_https_errors
        b = p.chromium.launch(args=tlspin.chromium_args(URL) if insecure else [])
        state = None   # session ouverte une fois (un code TOTP n'est accepté qu'une fois), cookies repris ensuite
        sans_session = bool(ONLY) and set(ONLY) <= {'connexion', 'assistant'}
        for lang in ([] if sans_session else LANGS):
            for theme in THEMES:
                ctx = b.new_context(viewport={'width': 1440, 'height': 900}, color_scheme=theme, locale='fr-FR' if lang == 'fr' else 'en-GB',
                                    device_scale_factor=1,
                                    storage_state=state)
                ctx.add_init_script(f"try {{ localStorage.setItem('kastel.lang', '{lang}'); localStorage.removeItem('kastel.theme'); }} catch (e) {{}}")
                # violation de la politique de sécurité du contenu : détail complet (directive, ressource, source)
                ctx.add_init_script("document.addEventListener('securitypolicyviolation', (e) => console.error('CSP ' + e.violatedDirective + ' ' + e.blockedURI + ' ' + e.sourceFile + ':' + e.lineNumber + ' ' + (e.sample || '')))")
                page = ctx.new_page()
                cur = {'name': 'connexion'}
                page.on('console', lambda m, c=cur, l=lang, t=theme: errors.append((l, t, c['name'], m.text, m.location.get('url', ''))) if m.type == 'error' else None)
                page.on('pageerror', lambda e, c=cur, l=lang, t=theme: errors.append((l, t, c['name'], str(e))))
                if state is None:
                    page.goto(URL + '/#/login')
                    page.wait_for_selector('.auth-card form')
                    page.wait_for_timeout(400)
                    inputs = page.locator('.auth-card form input')
                    for essai in range(2):
                        inputs.nth(0).fill(USER)
                        inputs.nth(1).fill(PASSWORD)
                        page.locator('.auth-card form button[type=submit]').click()
                        if SECRET:   # compte avec double authentification : le champ du code apparaît ensuite
                            inputs.nth(2).wait_for(state='visible', timeout=8000)
                            inputs.nth(2).fill(totp(SECRET))
                            page.locator('.auth-card form button[type=submit]').click()
                        try:
                            page.wait_for_selector('.sidenav .nav-item', timeout=8000)
                            break
                        except Exception:  # noqa: BLE001 - code TOTP déjà utilisé dans cette fenêtre (anti-rejeu)
                            if essai:
                                raise
                            errors.clear()   # le refus 401 de la première tentative est attendu
                            page.wait_for_timeout(int((31 - time.time() % 30) * 1000))   # fenêtre TOTP suivante
                    state = ctx.storage_state()
                for name, route, action, full in PAGES:
                    if ONLY and name not in ONLY:
                        continue
                    cur['name'] = name
                    page.goto(URL + '/#/' + route)
                    page.wait_for_load_state('networkidle')
                    page.wait_for_timeout(900)
                    if action:
                        try:
                            action(page)
                        except Exception as e:  # noqa: BLE001 - page sans élément à ouvrir : capture telle quelle
                            print(f'{name} : action impossible ({e})', file=sys.stderr)
                    page.screenshot(path=os.path.join(OUT, f'{PREFIX}-{name}-{theme}-{lang}.png'), full_page=full)
                    page.keyboard.press('Escape')
                ctx.close()
        # pages sans session : connexion, et assistant de premier démarrage (appliance neuve, sans compte : KASTEL_URL
        # doit alors viser une appliance non enrôlée, avec KASTEL_PAGES=assistant)
        for nom, route, sel in (('connexion', '/#/login', '.auth-card form'), ('assistant', '/#/setup', '.setup-card')):
            if (ONLY and nom not in ONLY) or (not ONLY and nom == 'assistant'):
                continue
            for lang in LANGS:
                for theme in THEMES:
                    ctx = b.new_context(viewport={'width': 1440, 'height': 900}, color_scheme=theme, locale='fr-FR' if lang == 'fr' else 'en-GB')
                    ctx.add_init_script(f"try {{ localStorage.setItem('kastel.lang', '{lang}'); }} catch (e) {{}}")
                    page = ctx.new_page()
                    page.on('console', lambda m, n=nom, l=lang, t=theme: errors.append((l, t, n, m.text, m.location.get('url', ''))) if m.type == 'error' else None)
                    page.on('pageerror', lambda e, n=nom, l=lang, t=theme: errors.append((l, t, n, str(e))))
                    page.goto(URL + route)
                    page.wait_for_selector(sel)
                    page.wait_for_timeout(500)
                    page.screenshot(path=os.path.join(OUT, f'{PREFIX}-{nom}-{theme}-{lang}.png'))
                    ctx.close()
        b.close()
    for e in errors:
        print('ERREUR console', *e, sep=' | ')
    print(f'{len(errors)} erreur(s) ; captures dans {OUT}')
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
