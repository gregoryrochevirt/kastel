"""Planificateur : toutes les minutes, inventaire et résolution des SLA (toutes les 10 min), sauvegardes dues
(fréquence du SLA, fenêtre de départ facultative), tests de restaurabilité dus (dernier point non vérifié, au plus
une fois tous les N jours), et calcul des alertes de RPO (nominal et prouvé)."""
from __future__ import annotations

import threading
import time

from . import backup, db, jobs, sla, verify

INVENTORY_EVERY = 600
_stop = threading.Event()
_last_inv = {'t': 0.0}


def due_backup(vm: dict, s: dict, last: dict | None, now: float) -> bool:
    if not s or not s['enabled']:
        return False
    if s['window_start']:
        hh, mm = map(int, s['window_start'].split(':'))
        lt = time.localtime(now)
        start = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hh, mm, 0, 0, 0, -1))
        if now < start:
            start -= 86400
        # dans la fenêtre : la sauvegarde part à l'heure de départ, puis toutes les N heures
        if last and last['created'] >= start:
            return now - last['created'] >= s['frequency_hours'] * 3600
        return True
    if not last:
        return True
    return now - last['created'] >= s['frequency_hours'] * 3600 - 60


def due_test(s: dict, points: list[dict], now: float) -> dict | None:
    if not s or not s['enabled'] or not s['verify_every_days']:
        return None
    if not points:
        return None
    newest = points[0]
    if newest['verified'] in ('vérifié', 'test en cours', 'échec du test'):
        return None
    last_test = max((p['verified_at'] or 0 for p in points), default=0)
    if now - last_test < s['verify_every_days'] * 86400 - 600:
        return None
    return newest


def tick(now: float | None = None):
    now = now or time.time()
    if now - _last_inv['t'] >= INVENTORY_EVERY:
        _last_inv['t'] = now
        for vc in db.q('SELECT * FROM vcenter'):
            try:
                sla.sync(vc)
            except Exception as e:  # noqa: BLE001 - vCenter injoignable : alerte, nouvel essai au prochain tour
                db.alert('error', 'vcenter', vc['host'], f'inventaire impossible : {e}')
    slas = {s['id']: s for s in db.q('SELECT * FROM sla')}
    for vm in db.q('SELECT * FROM vm WHERE sla_id IS NOT NULL'):
        s = slas.get(vm['sla_id'])
        if not s:
            continue
        pts = db.q('SELECT * FROM point WHERE vm_uuid=? AND repository_id=? AND forgotten IS NULL '
                   'ORDER BY created DESC', (vm['uuid'], s['repository_id']))
        if jobs.active_for(vm['uuid']) is None and due_backup(vm, s, pts[0] if pts else None, now):
            # échec récent : nouvel essai au plus toutes les 30 min
            if not (vm['last_error'] and vm['last_attempt'] and now - vm['last_attempt'] < 1800):
                backup.submit_backup(vm['uuid'], 'planificateur', 'SLA')
        t = due_test(s, pts, now)
        if t and jobs.active_for(f'test:{vm["uuid"]}') is None and jobs.active_for(vm['uuid']) is None:
            verify.submit(t['id'], 'planificateur')
        # alertes de RPO : point nominal et point prouvé plus vieux que deux périodes
        lim = 2 * s['frequency_hours'] * 3600
        if pts and now - pts[0]['created'] > lim:
            db.alert('warning', 'rpo', vm['name'], f'RPO dépassé : dernier point il y a '
                     f'{int((now - pts[0]["created"]) // 3600)} h (SLA {s["name"]} : {s["frequency_hours"]} h)')
        proven = next((p for p in pts if p['verified'] == 'vérifié'), None)
        if s['verify_every_days'] and pts:
            marge = lim + s['verify_every_days'] * 86400
            ref = proven['created'] if proven else pts[-1]['created']
            if now - ref > marge:
                db.alert('warning', 'rpo-prouve', vm['name'], 'RPO prouvé dépassé : aucun point vérifié récent')
    tick_partages(slas, now)


def tick_partages(slas: dict, now: float):
    """Partages de fichiers : même fréquence, fenêtre, vérification (relecture des empreintes) et RPO que les VM."""
    from . import partages
    for sh in db.q('SELECT * FROM share WHERE sla_id IS NOT NULL'):
        s = slas.get(sh['sla_id'])
        if not s:
            continue
        pts = db.q('SELECT * FROM point WHERE vm_uuid=? AND repository_id=? AND forgotten IS NULL '
                   'ORDER BY created DESC', (sh['id'], s['repository_id']))
        if jobs.active_for(sh['id']) is None and due_backup(sh, s, pts[0] if pts else None, now):
            if not (sh['last_error'] and sh['last_attempt'] and now - sh['last_attempt'] < 1800):
                partages.submit_backup(sh['id'], 'planificateur', 'SLA')
        t = due_test(s, pts, now)
        if t and jobs.active_for(f'test:{sh["id"]}') is None and jobs.active_for(sh['id']) is None:
            partages.submit_verify(t['id'], 'planificateur')
        if pts and now - pts[0]['created'] > 2 * s['frequency_hours'] * 3600:
            db.alert('warning', 'rpo', sh['name'], f'RPO dépassé : dernier point il y a '
                     f'{int((now - pts[0]["created"]) // 3600)} h (SLA {s["name"]} : {s["frequency_hours"]} h)')


def loop():
    while not _stop.wait(5):
        try:
            tick()
        except Exception as e:  # noqa: BLE001 - le planificateur ne doit jamais s'arrêter
            db.alert('error', 'planificateur', 'kastel', f'tour du planificateur en erreur : {e}')
        _stop.wait(55)


def start():
    threading.Thread(target=loop, daemon=True, name='kastel-planificateur').start()


def stop():
    _stop.set()


def rpo(vm_uuid: str) -> dict:
    """RPO nominal (dernier point) et RPO prouvé (dernier point vérifié), en secondes depuis maintenant."""
    now = time.time()
    last = db.one('SELECT * FROM point WHERE vm_uuid=? AND forgotten IS NULL ORDER BY created DESC LIMIT 1',
                  (vm_uuid,))
    proven = db.one("SELECT * FROM point WHERE vm_uuid=? AND forgotten IS NULL AND verified='vérifié' "
                    'ORDER BY created DESC LIMIT 1', (vm_uuid,))
    return {'last_point': last['id'] if last else None, 'last_created': last['created'] if last else None,
            'rpo_s': int(now - last['created']) if last else None,
            'proven_point': proven['id'] if proven else None, 'proven_created': proven['created'] if proven else None,
            'proven_rpo_s': int(now - proven['created']) if proven else None}
