"""kastel-ctl (python3 -m kastel.cli) : service HTTPS, certificat, code d'enrôlement, comptes, vérification d'audit."""
from __future__ import annotations

import argparse
import datetime
import hashlib
import ipaddress
import os
import secrets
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
        sys.exit(f'{config.TLS_CERT} absent : python3 -m kastel.cli tls <adresse>')
    uvicorn.run('kastel.app:app', host=hote, port=port, ssl_certfile=config.TLS_CERT, ssl_keyfile=config.TLS_KEY,
                proxy_headers=False, server_header=False, log_level='info', timeout_keep_alive=30)


def enroll_code(new: bool = False, value: str | None = None) -> str:
    """Code demandé par l'assistant de premier démarrage tant qu'aucun compte administrateur n'existe."""
    db.init()
    c = db.read_secret('enroll-code')
    if value:
        c = value
        db.write_secret('enroll-code', c)
    elif new or not c:
        c = '-'.join(secrets.token_hex(2).upper() for _ in range(3))
        db.write_secret('enroll-code', c)
    return c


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
    x = s.add_parser('reset-totp', help='nouveau secret TOTP pour un compte local (console root)')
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
    elif a.cmd == 'reset-totp':
        from . import auth
        db.init()
        if not db.one('SELECT 1 FROM local_user WHERE username=?', (a.username,)):
            sys.exit('compte inconnu')
        sec = auth.totp_new()
        db.write_secret(f'totp-{a.username}', sec)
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
