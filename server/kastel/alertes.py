"""Alertes par e-mail (règle commune d'administration des applis locales, page « Alertes ») : serveur d'envoi SMTP
(relais, Gmail, Microsoft 365, Outlook.com : STARTTLS, TLS implicite ou sans chiffrement), compte et mot de passe
facultatifs (mot de passe chiffré en base), expéditeur, destinataires, niveau minimal. Chaque alerte nouvelle
(db.alert) est envoyée en tâche de fond ; un envoi en échec est inscrit au journal du service, jamais bloquant."""
from __future__ import annotations

import logging
import re
import smtplib
import socket
import ssl
import threading
import time
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from fastapi import HTTPException

from . import __version__, config, db

log = logging.getLogger('kastel.alertes')
DEFAULT = {'enabled': False, 'provider': 'relay', 'host': '', 'port': 587, 'security': 'starttls', 'username': '',
           'sender': '', 'recipients': [], 'min_level': 'warning'}
PRESETS = {'relay': None, 'gmail': ('smtp.gmail.com', 587, 'starttls'),
           'microsoft365': ('smtp.office365.com', 587, 'starttls'),
           'outlook': ('smtp-mail.outlook.com', 587, 'starttls')}
CLE_MDP = 'smtp-mdp'          # nom de l'entrée chiffrée (db.write_secret), pas une valeur
NIVEAUX = {'info': 0, 'warning': 1, 'error': 2}
EMAIL = re.compile(r'^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}$')
HOTE = re.compile(r'^[A-Za-z0-9.:\[\]-]{1,253}$')


def cfg() -> dict:
    return {**DEFAULT, **(db.get_setting('alerts_email', {}) or {})}


def public() -> dict:
    return {**cfg(), 'password_set': bool(db.read_secret(CLE_MDP)), 'presets': {k: v for k, v in PRESETS.items() if v}}


def save(b: dict) -> dict:
    c = cfg()
    for k in ('enabled',):
        if k in b and b[k] is not None:
            c[k] = bool(b[k])
    if b.get('provider') is not None:
        if b['provider'] not in PRESETS:
            raise HTTPException(400, 'serveur d\'envoi inconnu')
        c['provider'] = b['provider']
        if PRESETS[c['provider']]:
            c['host'], c['port'], c['security'] = PRESETS[c['provider']]
    if c['provider'] == 'relay':
        if b.get('host') is not None:
            if b['host'] and not HOTE.fullmatch(b['host'].strip()):
                raise HTTPException(400, 'serveur SMTP invalide')
            c['host'] = b['host'].strip()
        if b.get('port') is not None:
            if not 1 <= int(b['port']) <= 65535:
                raise HTTPException(400, 'port invalide')
            c['port'] = int(b['port'])
        if b.get('security') is not None:
            if b['security'] not in ('starttls', 'tls', 'none'):
                raise HTTPException(400, 'chiffrement : starttls, tls ou none')
            c['security'] = b['security']
    if b.get('username') is not None:
        c['username'] = b['username'].strip()[:320]
    if b.get('sender') is not None:
        if b['sender'] and not EMAIL.fullmatch(b['sender'].strip()):
            raise HTTPException(400, 'expéditeur : adresse e-mail attendue')
        c['sender'] = b['sender'].strip()
    if b.get('recipients') is not None:
        r = [x.strip() for x in b['recipients'] if x and x.strip()]
        for x in r:
            if not EMAIL.fullmatch(x):
                raise HTTPException(400, f'destinataire invalide : {x}')
        c['recipients'] = r[:20]
    if b.get('min_level') is not None:
        if b['min_level'] not in NIVEAUX:
            raise HTTPException(400, 'niveau : info, warning ou error')
        c['min_level'] = b['min_level']
    if b.get('password'):
        db.write_secret(CLE_MDP, b['password'])
    elif b.get('password') == '' and b.get('clear_password'):
        db.delete_secret(CLE_MDP)
    if c['enabled'] and (not c['host'] or not c['sender'] or not c['recipients']):
        raise HTTPException(400, 'serveur, expéditeur et au moins un destinataire obligatoires pour activer l\'envoi')
    db.set_setting('alerts_email', c)
    return c


def send(subject: str, body: str, c: dict | None = None) -> None:
    c = c or cfg()
    if not c['host'] or not c['sender'] or not c['recipients']:
        raise RuntimeError('serveur, expéditeur et destinataires à renseigner')
    m = EmailMessage()
    m['From'] = c['sender']
    m['To'] = ', '.join(c['recipients'])
    m['Subject'] = subject
    m['Date'] = formatdate(localtime=True)
    m['Message-ID'] = make_msgid(domain=socket.gethostname() or 'kastel')
    m.set_content(body)
    if config.SIMULATION:
        _envoyes.append(m)
        return
    ctx = ssl.create_default_context()
    try:
        if c['security'] == 'tls':
            s = smtplib.SMTP_SSL(c['host'], c['port'], timeout=20, context=ctx)
        else:
            s = smtplib.SMTP(c['host'], c['port'], timeout=20)
        with s:
            s.ehlo()
            if c['security'] == 'starttls':
                s.starttls(context=ctx)
                s.ehlo()
            pw = db.read_secret(CLE_MDP)
            if c['username'] and pw:
                s.login(c['username'], pw)
            s.send_message(m)
    except (OSError, smtplib.SMTPException) as e:
        raise RuntimeError(f'envoi refusé : {e}') from None


_envoyes: list = []          # tests (KASTEL_SIMULATION) : messages « envoyés »


def test(to: str | None = None) -> dict:
    c = cfg()
    if to:
        if not EMAIL.fullmatch(to):
            raise HTTPException(400, 'destinataire invalide')
        c = {**c, 'recipients': [to]}
    host = socket.gethostname()
    send(f'[kastel] Message d\'essai — {host}',
         f'Message d\'essai envoyé par kastel {__version__} ({host}) le {time.strftime("%Y-%m-%d %H:%M:%S %Z")}.\n'
         'Test message sent by kastel: alert e-mails are delivered.\n', c)
    return {'ok': True, 'recipients': c['recipients'], 'server': f'{c["host"]}:{c["port"]}'}


def notify(level: str, kind: str, target: str, message: str) -> None:
    """Appelé par db.alert pour chaque alerte nouvelle : envoi en tâche de fond si activé et au niveau voulu."""
    c = cfg()
    if not c['enabled'] or NIVEAUX.get(level, 1) < NIVEAUX.get(c['min_level'], 1):
        return

    def run():
        try:
            host = socket.gethostname()
            send(f'[kastel] {level.upper()} — {kind} {target}',
                 f'kastel {__version__} ({host})\n\nNiveau / level : {level}\nType : {kind}\nObjet / target : {target}\n'
                 f'\n{message}\n\nDate : {time.strftime("%Y-%m-%d %H:%M:%S %Z")}\n', c)
        except Exception as e:  # noqa: BLE001 - jamais bloquant ; trace dans le journal du service
            log.warning('alerte non envoyée par e-mail : %s', e)
    if config.SIMULATION:
        run()
    else:
        threading.Thread(target=run, name='kastel-alerte-mail', daemon=True).start()
