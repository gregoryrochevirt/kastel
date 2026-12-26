"""Connexion par Active Directory (LDAPS ou LDAP + StartTLS, bibliothèque ldap3), règle commune d'administration des
applis locales : compte de liaison, recherche de l'utilisateur, liaison avec son mot de passe, groupes (imbrication
comprise, règle LDAP_MATCHING_RULE_IN_CHAIN) → rôle. Adapté du module d'accès de kyslog / kisk (même auteur,
AGPL-3.0-or-later). Les comptes locaux restent toujours disponibles (secours)."""
from __future__ import annotations

import re
import ssl
import time

from fastapi import HTTPException

from . import db

DEFAULT = {'enabled': False, 'servers': [], 'starttls': False, 'verify_tls': True, 'ca_pem': '', 'base_dn': '',
           'bind_dn': '', 'user_attr': 'sAMAccountName',
           'roles': {'admin': ['dl-kastel-fc'], 'operator': ['dl-kastel-rw'], 'reader': ['dl-kastel-ro']}}
CLE_LIAISON = 'ad-liaison'   # nom de l'entrée chiffrée (db.write_secret), pas une valeur
SERVEUR = re.compile(r'^ldaps?://[A-Za-z0-9.\-\[\]:]+(:\d{1,5})?/?$')
GROUPE = re.compile(r'^[A-Za-z0-9 _./$-]{1,128}$')
ATTRS = ('sAMAccountName', 'userPrincipalName', 'uid', 'mail')


def cfg() -> dict:
    c = {**DEFAULT, **(db.get_setting('ad', {}) or {})}
    c['roles'] = {k: list((c.get('roles') or {}).get(k, [])) for k in ('admin', 'operator', 'reader')}
    return c


def public() -> dict:
    return {**cfg(), 'bind_password_set': bool(db.read_secret(CLE_LIAISON))}


def enabled() -> bool:
    c = cfg()
    return bool(c['enabled'] and c['servers'])


def save(b: dict) -> dict:
    c = cfg()
    if 'servers' in b:
        sv = []
        for u in b['servers'] or []:
            u = str(u).strip().rstrip('/')
            if not SERVEUR.fullmatch(u):
                raise HTTPException(400, f'serveur invalide : {u} (ldaps://dc01.exemple.lan:636)')
            sv.append(u)
        if len(sv) > 10:
            raise HTTPException(400, 'serveurs : 10 au plus')
        c['servers'] = sv
    for k in ('base_dn', 'bind_dn', 'ca_pem', 'user_attr'):
        if k in b and b[k] is not None:
            v = str(b[k]).strip()
            if len(v) > (20000 if k == 'ca_pem' else 500):
                raise HTTPException(400, f'{k} : trop long')
            c[k] = v
    if c['user_attr'] not in ATTRS:
        raise HTTPException(400, 'attribut de l\'identifiant : sAMAccountName, userPrincipalName, uid ou mail')
    if c['ca_pem'] and '-----BEGIN CERTIFICATE-----' not in c['ca_pem']:
        raise HTTPException(400, 'certificat de l\'autorité : PEM attendu')
    for k in ('enabled', 'starttls', 'verify_tls'):
        if k in b and b[k] is not None:
            c[k] = bool(b[k])
    if 'roles' in b and b['roles'] is not None:
        c['roles'] = {k: [g.strip() for g in (b['roles'].get(k) or []) if GROUPE.fullmatch(g.strip())]
                      for k in ('admin', 'operator', 'reader')}
    if b.get('bind_password'):
        db.write_secret(CLE_LIAISON, b['bind_password'])
    if c['enabled']:
        if not c['servers'] or not c['base_dn'] or not c['bind_dn']:
            raise HTTPException(400, 'serveur, base de recherche et compte de liaison obligatoires pour activer l\'AD')
        if not db.read_secret(CLE_LIAISON):
            raise HTTPException(400, 'mot de passe du compte de liaison manquant')
        if not any(c['roles'].values()):
            raise HTTPException(400, 'au moins un groupe autorisé')
    db.set_setting('ad', c)
    return c


def _pool(c: dict):
    from ldap3 import FIRST, Server, ServerPool, Tls
    tls = Tls(validate=ssl.CERT_REQUIRED, ca_certs_data=c['ca_pem'] or None) if c['verify_tls'] \
        else Tls(validate=ssl.CERT_NONE)
    return ServerPool([Server(u, use_ssl=u.startswith('ldaps://'), tls=tls, connect_timeout=5) for u in c['servers']],
                      FIRST, active=1, exhaust=60)


def _bind(c: dict, pool, who: str, pw: str):
    from ldap3 import AUTO_BIND_NO_TLS, AUTO_BIND_TLS_BEFORE_BIND, Connection
    from ldap3.core.exceptions import LDAPBindError, LDAPException
    try:
        return Connection(pool, user=who, password=pw, read_only=True, receive_timeout=10,
                          auto_bind=AUTO_BIND_TLS_BEFORE_BIND if c['starttls'] else AUTO_BIND_NO_TLS)
    except LDAPBindError:
        return None
    except LDAPException as e:
        raise HTTPException(503, f'annuaire injoignable : {e}')


def authenticate(username: str, password: str, c: dict | None = None) -> tuple[str, list[str]]:
    """(identifiant, groupes) ; HTTP 401 si l'utilisateur ou son mot de passe est refusé."""
    from ldap3 import SUBTREE
    from ldap3.utils.conv import escape_filter_chars
    c = c or cfg()
    if not password:
        raise HTTPException(401, 'Identifiant, mot de passe ou code refusé.')   # liaison anonyme : jamais
    liaison = db.read_secret(CLE_LIAISON)
    if not liaison:
        raise HTTPException(503, 'mot de passe du compte de liaison AD absent')
    pool = _pool(c)
    svc = _bind(c, pool, c['bind_dn'], liaison)
    if svc is None:
        raise HTTPException(503, 'compte de liaison AD refusé par l\'annuaire')
    try:
        nom = username.split('\\', 1)[-1]
        attr = 'userPrincipalName' if '@' in nom and c['user_attr'] == 'sAMAccountName' else c['user_attr']
        svc.search(c['base_dn'], f'(&(objectClass=user)(objectCategory=person)({attr}={escape_filter_chars(nom)})'
                   f'(!(userAccountControl:1.2.840.113556.1.4.803:=2)))', SUBTREE,
                   attributes=['sAMAccountName'], size_limit=2)
        trouves = [e for e in svc.entries if e.entry_dn]
        if len(trouves) != 1:
            raise HTTPException(401, 'Identifiant, mot de passe ou code refusé.')
        dn = trouves[0].entry_dn
        sam = (trouves[0].entry_attributes_as_dict.get('sAMAccountName') or [nom])[0]
        moi = _bind(c, pool, dn, password)
        if moi is None:
            raise HTTPException(401, 'Identifiant, mot de passe ou code refusé.')
        moi.unbind()
        svc.search(c['base_dn'], f'(&(objectClass=group)(member:1.2.840.113556.1.4.1941:={escape_filter_chars(dn)}))',
                   SUBTREE, attributes=['cn', 'sAMAccountName'])
        groupes = {str(v) for e in svc.entries for a in ('cn', 'sAMAccountName')
                   for v in e.entry_attributes_as_dict.get(a) or []}
        return str(sam).lower(), sorted(groupes)
    finally:
        svc.unbind()


def test(username: str | None, password: str | None) -> dict:
    from . import auth
    c = cfg()
    if not c['servers'] or not c['base_dn'] or not c['bind_dn']:
        raise HTTPException(400, 'renseigner serveur, base de recherche et compte de liaison puis enregistrer')
    liaison = db.read_secret(CLE_LIAISON)
    if not liaison:
        raise HTTPException(400, 'mot de passe du compte de liaison non enregistré')
    t0 = time.time()
    pool = _pool(c)
    svc = _bind(c, pool, c['bind_dn'], liaison)
    if svc is None:
        raise HTTPException(400, 'compte de liaison refusé par l\'annuaire (DN/UPN ou mot de passe)')
    serveur = str(svc.server.host) if svc.server else None
    svc.unbind()
    out = {'ok': True, 'server': serveur, 'bind_dn': c['bind_dn'], 'ms': round((time.time() - t0) * 1000)}
    if username:
        nom, groupes = authenticate(username, password or '', c)
        out.update({'user': nom, 'groups': groupes, 'role': auth.role_from_groups(groupes, c)})
    return out
