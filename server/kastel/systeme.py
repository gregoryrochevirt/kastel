"""Page « Système » et « Journaux » (règle commune d'administration des applis locales) : état de la machine, nom
d'hôte / fuseau / NTP, réseau de management, certificat HTTPS (import, régénération), alimentation, message syslog
d'essai, paquet de logs pour le support. Le service tourne en root sur l'appliance ; KASTEL_SIMULATION=1 (tests)
n'exécute aucune commande système.

Les valeurs posées ici sont gardées en base (config_system, config_network) et reprises par kastel-premier à chaque
démarrage à la place des propriétés OVF."""
from __future__ import annotations

import datetime
import hashlib
import io
import ipaddress
import json
import os
import re
import socket
import subprocess
import tarfile
import time

from fastapi import HTTPException

from . import __version__, config, db

HOSTNAME = re.compile(r'^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$')
TZ = re.compile(r'^[A-Za-z_]+(/[A-Za-z0-9_+-]+){0,2}$|^UTC$')
NTP = re.compile(r'^[A-Za-z0-9.:-]{1,253}$')


def _sortie(cmd: list[str]) -> str:
    if config.SIMULATION:
        return ''
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ''


def _lire(p: str) -> str:
    try:
        with open(p) as f:
            return f.read()
    except OSError:
        return ''


def certificat() -> dict:
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    try:
        cert = x509.load_pem_x509_certificate(open(config.TLS_CERT, 'rb').read())
    except (OSError, ValueError):
        return {}
    h = hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest().upper()
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        noms = [str(v) for v in san.get_values_for_type(x509.DNSName)] + \
            [str(v) for v in san.get_values_for_type(x509.IPAddress)]
    except x509.ExtensionNotFound:
        noms = []
    return {'subject': cert.subject.rfc4514_string(), 'issuer': cert.issuer.rfc4514_string(),
            'not_before': int(cert.not_valid_before_utc.timestamp()), 'not_after': int(cert.not_valid_after_utc.timestamp()),
            'self_signed': cert.subject == cert.issuer, 'names': noms,
            'sha256': ':'.join(h[i:i + 2] for i in range(0, 64, 2))}


def cles_ssh() -> dict:
    """Clés SSH de maintenance (propriété OVF kastel.ssh_key, compte root) : type, empreinte SHA256, commentaire."""
    import base64
    cles = []
    for l in _lire('/root/.ssh/authorized_keys').splitlines():
        p = l.split(None, 2)
        if len(p) < 2 or not p[0].startswith(('ssh-', 'ecdsa-')):
            continue
        try:
            emp = base64.b64encode(hashlib.sha256(base64.b64decode(p[1])).digest()).decode().rstrip('=')
        except ValueError:
            continue
        cles.append({'type': p[0], 'fingerprint': 'SHA256:' + emp, 'comment': p[2] if len(p) > 2 else ''})
    actif = _sortie(['systemctl', 'is-active', 'ssh.service']).strip() == 'active'
    return {'account': 'root', 'enabled': actif, 'keys': cles}


def reseau_courant() -> dict:
    out = {'address': None, 'gateway': None, 'dns': [], 'domain': None}
    m = re.search(r'inet (\d+\.\d+\.\d+\.\d+/\d+)', _sortie(['ip', '-4', '-o', 'addr', 'show', 'scope', 'global']))
    if m:
        out['address'] = m.group(1)
    m = re.search(r'default via (\S+)', _sortie(['ip', '-4', 'route', 'show', 'default']))
    if m:
        out['gateway'] = m.group(1)
    rc = _lire('/run/systemd/resolve/resolv.conf')
    out['dns'] = re.findall(r'^nameserver\s+(\S+)', rc, re.M)
    m = re.search(r'^search\s+(\S+)', rc, re.M)
    out['domain'] = m.group(1) if m else None
    return out


def info() -> dict:
    from . import maj
    osr = dict(re.findall(r'^(\w+)="?([^"\n]*)"?$', _lire('/etc/os-release'), re.M))
    td = dict(l.split('=', 1) for l in _sortie(['timedatectl', 'show']).splitlines() if '=' in l)
    mem = dict(re.findall(r'^(\w+):\s+(\d+) kB', _lire('/proc/meminfo'), re.M))
    try:
        up = float(_lire('/proc/uptime').split()[0])
    except (IndexError, ValueError):
        up = None
    cs = db.get_setting('config_system', None) or {}
    cn = (db.get_setting('config_network', None) or {}).get('management')
    return {
        'version': __version__, 'hostname': socket.gethostname(), 'os': osr.get('PRETTY_NAME') or '—',
        'uptime_s': int(up) if up else None, 'load': os.getloadavg() if hasattr(os, 'getloadavg') else None,
        'mem_total': int(mem.get('MemTotal', 0)) * 1024, 'mem_available': int(mem.get('MemAvailable', 0)) * 1024,
        'time': int(time.time()), 'timezone': td.get('Timezone') or _lire('/etc/timezone').strip() or None,
        'ntp_synchronized': td.get('NTPSynchronized') == 'yes' if td else None,
        'ntp': cs.get('ntp', []), 'network': reseau_courant(), 'network_config': cn,
        'certificate': certificat(), 'update': maj.etat(), 'appliance': not config.SIMULATION and os.path.exists(
            '/opt/kastel/courant'),
    }


def _run(cmd: list[str]) -> None:
    if config.SIMULATION:
        return
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise HTTPException(500, f'{" ".join(cmd)} : {r.stderr.strip() or r.returncode}')


def poser_machine(hostname: str | None, timezone: str | None, ntp: list[str] | None, acteur: str) -> dict:
    cs = db.get_setting('config_system', None) or {}
    fait = []
    if hostname:
        hostname = hostname.strip().lower()
        if not HOSTNAME.fullmatch(hostname):
            raise HTTPException(400, 'nom d\'hôte : minuscules, chiffres et « - », 63 caractères au plus')
        if hostname != socket.gethostname().split('.')[0]:
            _run(['hostnamectl', 'set-hostname', hostname])
            fait.append(f'nom d\'hôte : {hostname}')
        cs['hostname'] = hostname
    if timezone:
        if not TZ.fullmatch(timezone) or not (config.SIMULATION or os.path.exists(f'/usr/share/zoneinfo/{timezone}')):
            raise HTTPException(400, f'fuseau horaire inconnu : {timezone}')
        _run(['timedatectl', 'set-timezone', timezone])
        cs['timezone'] = timezone
        fait.append(f'fuseau : {timezone}')
    if ntp is not None:
        ntp = [n.strip() for n in ntp if n.strip()]
        for n in ntp:
            if not NTP.fullmatch(n):
                raise HTTPException(400, f'serveur NTP invalide : {n}')
        cs['ntp'] = ntp[:8]
        if not config.SIMULATION:
            from .configfile import NTP_CONF
            os.makedirs(os.path.dirname(NTP_CONF), exist_ok=True)
            with open(NTP_CONF, 'w') as f:
                f.write('[Time]\nNTP=' + ' '.join(ntp) + '\n')
            _reseau_appliquer(cs, None)
            _run(['systemctl', 'restart', 'systemd-timesyncd.service'])
        fait.append('NTP : ' + (', '.join(ntp) or 'serveurs du DHCP'))
    db.set_setting('config_system', cs)
    db.audit(acteur, '-', 'system.host', cs.get('hostname') or '-', {k: cs.get(k) for k in ('hostname', 'timezone', 'ntp')})
    return {'ok': True, 'changes': fait}


def _reseau_appliquer(cs: dict, mgmt: dict | None) -> None:
    """Fichier systemd-networkd de la carte de management depuis les valeurs gardées (sinon propriétés OVF)."""
    from . import premier
    p = premier.proprietes_effectives(premier.proprietes(), cs, mgmt)
    premier.reseau(p)


def poser_reseau(b: dict, acteur: str) -> dict:
    mode = b.get('mode', 'dhcp')
    if mode not in ('dhcp', 'static'):
        raise HTTPException(400, 'mode : dhcp ou static')
    m = {'mode': mode, 'dns': [], 'domain': None, 'address': None, 'gateway': None}
    try:
        if mode == 'static':
            m['address'] = ipaddress.ip_interface(b.get('address') or '').with_prefixlen
            if '/' not in (b.get('address') or ''):
                raise ValueError('préfixe manquant (ex. 192.0.2.20/24)')
            if b.get('gateway'):
                m['gateway'] = str(ipaddress.ip_address(b['gateway']))
        m['dns'] = [str(ipaddress.ip_address(x)) for x in (b.get('dns') or []) if x][:4]
    except ValueError as e:
        raise HTTPException(400, f'adresse invalide : {e}')
    if b.get('domain'):
        if not re.fullmatch(r'^[a-z0-9.-]{1,200}$', b['domain'].lower()):
            raise HTTPException(400, 'domaine invalide')
        m['domain'] = b['domain'].lower()
    n = db.get_setting('config_network', None) or {}
    n['management'] = m
    db.set_setting('config_network', n)
    if not config.SIMULATION:
        _reseau_appliquer(db.get_setting('config_system', None) or {}, m)
    db.audit(acteur, '-', 'system.network', m['address'] or 'dhcp', m)
    return {'ok': True, 'network': m}


def _redemarrer_service() -> None:
    _run(['systemd-run', '--on-active=2', '--unit=kastel-relance', 'systemctl', 'restart', 'kastel.service'])


def importer_certificat(cert_pem: str, key_pem: str, acteur: str) -> dict:
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    try:
        certs = x509.load_pem_x509_certificates(cert_pem.encode())
        cle = serialization.load_pem_private_key(key_pem.encode(), password=None)
    except ValueError as e:
        raise HTTPException(400, f'certificat ou clé illisible (PEM attendu, clé sans phrase de passe) : {e}')
    pub = lambda k: k.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)  # noqa: E731
    if pub(certs[0].public_key()) != pub(cle.public_key()):
        raise HTTPException(400, 'la clé privée ne correspond pas au certificat')
    if certs[0].not_valid_after_utc < datetime.datetime.now(datetime.timezone.utc):
        raise HTTPException(400, 'certificat expiré')
    fd = os.open(config.TLS_KEY + '.tmp', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'wb') as f:
        f.write(cle.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()))
    with open(config.TLS_CERT + '.tmp', 'wb') as f:
        f.write(b''.join(c.public_bytes(serialization.Encoding.PEM) for c in certs))
    os.replace(config.TLS_KEY + '.tmp', config.TLS_KEY)
    os.replace(config.TLS_CERT + '.tmp', config.TLS_CERT)
    c = certificat()
    db.audit(acteur, '-', 'system.tls', c.get('subject', '-'), {'sha256': c.get('sha256'), 'importe': True})
    _maj_banniere(c)
    _redemarrer_service()
    return {'ok': True, 'certificate': c}


def regenerer_certificat(acteur: str) -> dict:
    from . import cli
    adr = reseau_courant()['address']
    adresse = adr.split('/')[0] if adr else (cli.etat_premier().get('adresse') or '127.0.0.1')
    h = socket.gethostname()
    cli.certificat(adresse, [x for x in dict.fromkeys([h, socket.getfqdn()]) if x and x != 'localhost'])
    c = certificat()
    db.audit(acteur, '-', 'system.tls', c.get('subject', '-'), {'sha256': c.get('sha256'), 'autosigne': True})
    _maj_banniere(c)
    _redemarrer_service()
    return {'ok': True, 'certificate': c}


def _maj_banniere(c: dict) -> None:
    """Empreinte du nouveau certificat dans l'état du premier démarrage et sur la console."""
    from . import cli
    p = os.path.join(config.VAR, 'premier.json')
    e = cli.etat_premier()
    e['empreinte'] = c.get('sha256')
    try:
        with open(p, 'w') as f:
            json.dump(e, f)
    except OSError:
        pass
    cli.ecrire_issue()


def alimentation(action: str, acteur: str) -> dict:
    if action not in ('reboot', 'poweroff'):
        raise HTTPException(400, 'action : reboot ou poweroff')
    if db.one("SELECT 1 FROM session WHERE state IN ('en cours', 'en attente')"):
        raise HTTPException(409, 'sessions en cours : arrêt refusé')
    db.audit(acteur, '-', 'system.power', action)
    _run(['systemd-run', '--on-active=3', '--unit=kastel-alimentation', 'systemctl', action])
    return {'ok': True, 'action': action}


# ---------------------------------------------------------------------------------------------- journaux
def syslog_essai(acteur: str) -> dict:
    from . import syslogout
    c = db.get_setting('syslog', None)
    if not c or not c.get('host'):
        raise HTTPException(400, 'aucun serveur syslog réglé')
    syslogout.invalidate()
    db.audit(acteur, '-', 'logs.syslog.test', c['host'], {'message': 'message d\'essai / test message'})
    return {'ok': True, 'server': f'{c["host"]}:{c.get("port", 514)}/{c.get("protocol", "udp")}'}


def paquet_support() -> tuple[bytes, str]:
    """tar.gz : journaux des unités kastel (7 jours), état du premier démarrage, version, réglages sans secret,
    contrôle de la chaîne d'audit, état réseau et disques. Aucun secret (mots de passe, clés, jetons)."""
    buf = io.BytesIO()
    nom = f'kastel-support-{socket.gethostname()}-{time.strftime("%Y%m%d-%H%M%S")}'

    def ajouter(t, chemin, contenu: str):
        d = contenu.encode()
        ti = tarfile.TarInfo(f'{nom}/{chemin}')
        ti.size, ti.mtime, ti.mode = len(d), int(time.time()), 0o644
        t.addfile(ti, io.BytesIO(d))
    cles_secretes = ('secret', 'password', 'mdp', 'token', 'key')
    reglages = {r['k']: r['v'] for r in db.q('SELECT k, v FROM setting')
                if not any(s in r['k'].lower() for s in cles_secretes)}
    with tarfile.open(fileobj=buf, mode='w:gz') as t:
        ajouter(t, 'version.txt', f'kastel {__version__}\n')
        ajouter(t, 'reglages.json', json.dumps(reglages, ensure_ascii=False, indent=1))
        ajouter(t, 'premier.json', _lire(os.path.join(config.VAR, 'premier.json')))
        ajouter(t, 'audit-verify.json', json.dumps(db.audit_verify(), ensure_ascii=False))
        ajouter(t, 'certificat.json', json.dumps(certificat(), ensure_ascii=False, indent=1))
        for u in ('kastel', 'kastel-premier', 'kastel-maj'):
            ajouter(t, f'journal-{u}.txt', _sortie(['journalctl', '-u', f'{u}.service', '--since', '-7d',
                                                     '--no-pager', '-o', 'short-iso']))
        ajouter(t, 'reseau.txt', _sortie(['ip', 'addr']) + _sortie(['ip', 'route']) +
                _lire('/run/systemd/resolve/resolv.conf'))
        ajouter(t, 'disques.txt', _sortie(['df', '-h']) + _sortie(['lsblk']))
        ajouter(t, 'heure.txt', _sortie(['timedatectl']))
    return buf.getvalue(), nom + '.tar.gz'
