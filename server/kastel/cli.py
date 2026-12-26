"""kastel-ctl (/usr/sbin/kastel-ctl, ou python3 -m kastel.cli) : service HTTPS, certificat, code d'enrôlement,
bannière de la console, réinitialisation du compte administrateur (secours : console kastel-ops puis
« sudo kastel-ctl reset-admin »), vérification d'audit."""
from __future__ import annotations

import argparse
import datetime
import hashlib
import ipaddress
import json
import os
import secrets
import subprocess
import sys

from . import __version__, config, db


def certificat(adresse: str, noms: list[str]) -> str:
    """Certificat autosigné (RSA 3072, 5 ans), SAN = adresse et noms ; renvoie l'empreinte SHA-256."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    cle = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    san = []
    for n in dict.fromkeys([adresse, *noms]):
        try:
            san.append(x509.IPAddress(ipaddress.ip_address(n)))
        except ValueError:
            san.append(x509.DNSName(n))
    nom = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, adresse),
                     x509.NameAttribute(NameOID.ORGANIZATION_NAME, 'kastel')])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(nom).issuer_name(nom).public_key(cle.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=5 * 365))
            .add_extension(x509.SubjectAlternativeName(san), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(cle, hashes.SHA256()))
    os.makedirs(os.path.dirname(config.TLS_CERT), exist_ok=True)
    fd = os.open(config.TLS_KEY + '.tmp', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'wb') as f:
        f.write(cle.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()))
    with open(config.TLS_CERT + '.tmp', 'wb') as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    os.replace(config.TLS_KEY + '.tmp', config.TLS_KEY)
    os.replace(config.TLS_CERT + '.tmp', config.TLS_CERT)
    h = hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest().upper()
    return ':'.join(h[i:i + 2] for i in range(0, 64, 2))


def servir(hote: str, port: int) -> None:
    import uvicorn
    if not os.path.exists(config.TLS_CERT):
        sys.exit(f'{config.TLS_CERT} absent : kastel-ctl tls <adresse>')
    uvicorn.run('kastel.app:app', host=hote, port=port, ssl_certfile=config.TLS_CERT, ssl_keyfile=config.TLS_KEY,
                proxy_headers=False, server_header=False, log_level='info', timeout_keep_alive=30)


def enroll_code(new: bool = False) -> str:
    """Code demandé par l'assistant de premier démarrage tant qu'aucun compte administrateur n'existe :
    XXXX-XXXX-XXXX-XXXX (16 caractères hexadécimaux majuscules, règle commune des appliances)."""
    db.init()
    c = db.read_secret('enroll-code')
    if new or not c:
        c = '-'.join(secrets.token_hex(2).upper() for _ in range(4))
        db.write_secret('enroll-code', c)
    return c


def admins_actifs() -> list[str]:
    return [r['username'] for r in db.q("SELECT username FROM local_user WHERE role='admin' AND disabled=0 "
                                        "ORDER BY username")]


def issue_texte(adresse: str | None, empreinte: str | None, comptes: list[str], code: str | None,
                attente: str | None = None, refus: str | None = None) -> str:
    """Bannière de la console, français et anglais (règle commune des appliances, § 3.1)."""
    l = ['', f'kastel {__version__}',
         f'Administration : https://{adresse or chr(92) + "4"}/',
         f'Empreinte du certificat / certificate fingerprint : {empreinte or "?"}']
    if comptes:
        l.append(f'Compte administrateur / administrator account : {", ".join(comptes)}')
    elif attente:
        l += [f'Compte administrateur / administrator account : {attente}',
              '  Première connexion : identifiant + mot de passe, puis double authentification (QR code).',
              '  First sign-in: username + password, then two-factor authentication (QR code).']
    if refus and not comptes and not attente:
        l += [f'Mot de passe de l\'OVF refusé ({refus}) : code d\'enrôlement affiché ci-dessous.',
              f'OVF password rejected ({refus_en(refus)}): enrolment code shown below.']
    if code and not comptes:
        l.append(f'Code d\'enrôlement / enrolment code : {code}')
    l += ['Mot de passe oublié / forgotten password : connexion console kastel-ops, puis / then',
          '    sudo kastel-ctl reset-admin', '']
    return '\n'.join(l) + '\n'


def refus_en(r: str) -> str:
    if r == 'moins de 12 caractères':
        return 'less than 12 characters'
    m = r.split(' ')
    if len(m) == 3 and m[0] == 'identifiant' and m[2] == 'invalide':
        return f'invalid user name {m[1]}'
    return r


def etat_premier() -> dict:
    try:
        with open(os.path.join(config.VAR, 'premier.json')) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def ecrire_issue(adresse: str | None = None, empreinte: str | None = None) -> str:
    """Réécrit /etc/issue.d/kastel.issue depuis l'état réel (adresse et empreinte du premier démarrage, comptes,
    code d'enrôlement), puis « agetty --reload ». Renvoie le texte écrit."""
    db.init()
    e = etat_premier()
    comptes = admins_actifs()
    attente = (db.get_setting('pending-admin') or None) if not comptes else None
    code = None if comptes or attente else enroll_code()
    txt = issue_texte(adresse or e.get('adresse'), empreinte or e.get('empreinte'), comptes, code, attente,
                      e.get('ovf_refus'))
    try:
        os.makedirs(os.path.dirname(config.ISSUE), exist_ok=True)
        with open(config.ISSUE, 'w', encoding='utf-8') as f:
            f.write(txt)
        if not config.SIMULATION and config.ISSUE.startswith('/etc/'):
            subprocess.run(['agetty', '--reload'], check=False, capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return txt


def reset_admin(acteur: str = 'console') -> str:
    """Secours : supprime les comptes administrateurs locaux (mot de passe, secret TOTP, réglage sans TOTP), ferme
    toutes les sessions (nouvelle clé de session), écrit un nouveau code d'enrôlement et la bannière. Les comptes
    opérateur / lecture, les jetons d'API et l'OIDC restent en place."""
    db.init()
    admins = [r['username'] for r in db.q("SELECT username FROM local_user WHERE role='admin'")]
    for a in admins:
        db.delete_secret(f'totp-{a}')
        db.x('DELETE FROM setting WHERE k=?', (f'totp-off:{a}',))
    db.x("DELETE FROM local_user WHERE role='admin'")
    db.x("DELETE FROM setting WHERE k='pending-admin'")
    db.delete_secret('session.key')
    code = enroll_code(new=True)
    db.audit(acteur, 'console', 'admin.reset', ','.join(admins) or '-')
    ecrire_issue()
    return code


def main(argv=None):
    p = argparse.ArgumentParser(prog='kastel-ctl', description=f'kastel {__version__}')
    s = p.add_subparsers(dest='cmd', required=True)
    x = s.add_parser('serve')
    x.add_argument('--host', default='0.0.0.0')
    x.add_argument('--port', type=int, default=443)
    x = s.add_parser('tls')
    x.add_argument('adresse')
    x.add_argument('noms', nargs='*')
    x = s.add_parser('enroll-code', help='affiche (ou renouvelle) le code d\'enrôlement')
    x.add_argument('--new', action='store_true')
    s.add_parser('reset-admin', help='réinitialise le compte administrateur (nouveau code d\'enrôlement)')
    s.add_parser('issue', help='réécrit la bannière de la console')
    x = s.add_parser('reset-totp', help='nouveau secret TOTP pour un compte local')
    x.add_argument('username')
    s.add_parser('audit-verify', help='vérifie la chaîne de hachage du journal d\'audit')
    s.add_parser('version')
    a = p.parse_args(argv)
    if a.cmd == 'serve':
        servir(a.host, a.port)
    elif a.cmd == 'tls':
        print('empreinte SHA-256 :', certificat(a.adresse, a.noms))
    elif a.cmd == 'enroll-code':
        if db.q('SELECT 1 FROM local_user WHERE role=\'admin\' AND disabled=0') if os.path.exists(config.DB) else []:
            print('un compte administrateur existe : enrôlement terminé')
            return 1
        print(enroll_code(a.new))
        ecrire_issue()
    elif a.cmd == 'reset-admin':
        code = reset_admin()
        print(f'Compte administrateur réinitialisé ; nouveau code d\'enrôlement : {code}')
        print(f'Administrator account reset; new enrolment code: {code}')
        print(f'https://{etat_premier().get("adresse") or "<adresse>"}/')
    elif a.cmd == 'issue':
        print(ecrire_issue(), end='')
    elif a.cmd == 'reset-totp':
        from . import auth
        db.init()
        if not db.one('SELECT 1 FROM local_user WHERE username=?', (a.username,)):
            sys.exit('compte inconnu')
        sec = auth.totp_new()
        db.write_secret(f'totp-{a.username}', sec)
        auth.marquer_sans_totp(a.username, False)
        db.audit('console', 'console', 'compte.totp', a.username)
        print(auth.otpauth_uri(sec, a.username, os.uname().nodename))
    elif a.cmd == 'audit-verify':
        db.init()
        print(db.audit_verify())
    elif a.cmd == 'version':
        print(__version__)
    return 0


if __name__ == '__main__':
    sys.exit(main())
