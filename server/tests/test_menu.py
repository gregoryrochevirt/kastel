"""Menu de gauche de l'interface : toutes les entrées et le pied (version, « À propos ») visibles sans défilement aux
résolutions d'écran courantes, pour un administrateur (menu le plus long), en français et en anglais."""
import socket
import threading
import time

import pytest

from kastel import auth

TAILLES = [(1366, 768), (1440, 900)]


@pytest.fixture()
def serveur(fresh_db, monkeypatch):
    uvicorn = pytest.importorskip('uvicorn')
    from kastel import app as appmod
    app = appmod.app
    monkeypatch.setattr(appmod, '_needs_enrollment', lambda: False)   # appliance déjà enrôlée

    def current(request, response):
        return auth.User(sub='t', name='essai', role='admin', source='local')
    monkeypatch.setattr(auth, 'current', current)
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    srv = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='warning'))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield f'http://127.0.0.1:{port}'
    srv.should_exit = True
    t.join(5)


@pytest.mark.parametrize('lang', ['fr', 'en'])
def test_menu_tient_sans_defilement(serveur, lang):
    sync_playwright = pytest.importorskip('playwright.sync_api').sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch()
        for w, hh in TAILLES:
            pg = b.new_page(viewport={'width': w, 'height': hh}, locale='fr-FR' if lang == 'fr' else 'en-GB')
            pg.add_init_script(f"localStorage.setItem('kastel.lang','{lang}')")
            pg.goto(serveur + '/#/ports')
            try:
                pg.wait_for_selector('#sidenav .nav-item', timeout=15000)
            except Exception:
                raise AssertionError(pg.inner_text('body')[:400])
            pg.wait_for_selector('#sidenav .nav-foot a', timeout=15000)
            m = pg.evaluate("""() => {
              const n = document.getElementById('sidenav');
              const el = [...n.querySelectorAll('.nav-item, .nav-foot')];
              return { deborde: n.scrollHeight - n.clientHeight, bas: Math.max(...el.map(e => e.getBoundingClientRect().bottom)),
                       items: el.length, attendu: K.SECTIONS.filter((s) => K.visible(s) && !s.pied).length + 1, textes: [...n.querySelectorAll('.nav-item')].map(e => e.textContent.trim()) };
            }""")
            assert m['items'] == m['attendu'] >= 18, m
            assert m['deborde'] <= 0, (w, hh, m)
            assert m['bas'] <= hh, (w, hh, m)
            assert ('Ports' in m['textes']), m
            pg.close()
        b.close()
