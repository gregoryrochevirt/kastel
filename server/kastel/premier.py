"""Premier démarrage et démarrages suivants de l'appliance (root, unité kastel-premier) : propriétés OVF → nom
d'hôte, réseau de management (carte 1), carte de test isolée (carte 2, sans adresse), certificat TLS, code
d'enrôlement, clé SSH de maintenance ; puis fichier de configuration kastel s'il est fourni (guestinfo.kastel.config).

Propriétés (transport com.vmware.guestInfo, « vmware-rpctool info-get guestinfo.ovfEnv ») : kastel.hostname,
kastel.ip (adresse/préfixe, vide = DHCP), kastel.gateway, kastel.dns, kastel.domain, kastel.ntp,
kastel.enroll_code, kastel.ssh_key."""
from __future__ import annotations

import ipaddress
import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

from . import cli, config, db

ETAT = os.path.join(config.VAR, 'premier.json')
NET_MGMT = '/etc/systemd/network/10-kastel.network'
NET_TEST = '/etc/systemd/network/20-kastel-test.network'
HOSTNAME = re.compile(r'^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$')
NS = '{http://schemas.dmtf.org/ovf/environment/1}'
SSH_KEY = re.compile(r'^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521)) [A-Za-z0-9+/]+={0,3}( [ -~]{0,200})?$')


def journal(m: str) -> None:
    print(f'kastel-premier: {m}', flush=True)


def rpctool(key: str) -> str:
    try:
        return subprocess.run(['vmware-rpctool', f'info-get {key}'], capture_output=True, text=True,
                              timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ''


def proprietes() -> dict:
    xml = rpctool('guestinfo.ovfEnv')
    if not xml.strip():
        return {}
    return {p.get(NS + 'key'): (p.get(NS + 'value') or '').strip() for p in ET.fromstring(xml).iter(NS + 'Property')}


def _liste(s: str) -> list[str]:
    return [x for x in re.split(r'[\s,;]+', s or '') if x]


def cartes() -> list[tuple[str, str]]:
    """(nom, MAC) des cartes Ethernet, dans l'ordre des emplacements PCI (carte 1 = management)."""
    out = []
    for n in sorted(os.listdir('/sys/class/net')):
        dev = f'/sys/class/net/{n}/device'
        if n == 'lo' or not os.path.exists(dev):
            continue
        out.append((os.path.basename(os.path.realpath(dev)), n, open(f'/sys/class/net/{n}/address').read().strip()))
    out.sort()
    return [(n, mac) for _, n, mac in out]


def _ecrire(chemin: str, contenu: str) -> bool:
    try:
        if open(chemin).read() == contenu:
            return False
    except OSError:
        pass
    with open(chemin, 'w') as f:
        f.write(contenu)
    return True


def reseau(p: dict) -> str | None:
    cs = cartes()
    if not cs:
        return None
    mgmt_mac = cs[0][1]
    l = ['[Match]', f'MACAddress={mgmt_mac}', '', '[Network]']
    ip = p.get('kastel.ip', '')
    adresse = None
    if ip:
        itf = ipaddress.ip_interface(ip if '/' in ip else ip + '/24')
        adresse = str(itf.ip)
        l.append(f'Address={itf.with_prefixlen}')
        if p.get('kastel.gateway'):
            l.append(f'Gateway={ipaddress.ip_address(p["kastel.gateway"])}')
    else:
        l.append('DHCP=ipv4')
    for d in _liste(p.get('kastel.dns', '')):
        l.append(f'DNS={ipaddress.ip_address(d)}')
    if p.get('kastel.domain') and HOSTNAME.fullmatch(p['kastel.domain']):
        l.append(f'Domains={p["kastel.domain"]}')
    for n in _liste(p.get('kastel.ntp', '')):
        if HOSTNAME.fullmatch(n) or re.fullmatch(r'[0-9.:a-f]+', n):
            l.append(f'NTP={n}')
    ch = _ecrire(NET_MGMT, '\n'.join(l) + '\n')
    if len(cs) > 1:
        test = (f'[Match]\nMACAddress={cs[1][1]}\n\n[Link]\nRequiredForOnline=no\n\n[Network]\n'
                'LinkLocalAddressing=ipv6\nIPv6AcceptRA=no\nKeepConfiguration=static\n')
        ch = _ecrire(NET_TEST, test) or ch
        with open(os.path.join(config.ETC, 'lab-iface'), 'w') as f:
            f.write(cs[1][0])
    if ch:
        subprocess.run(['networkctl', 'reload'], check=False)
        journal('réseau : ' + (ip or 'DHCP') + f' sur {cs[0][0]}' + (f', carte de test {cs[1][0]}' if len(cs) > 1
                                                                      else ''))
    return adresse


def adresse_courante(statique: str | None, delai: float = 90) -> str | None:
    if statique:
        return statique
    fin = time.time() + delai
    while time.time() < fin:
        r = subprocess.run(['ip', '-4', '-o', 'addr', 'show', 'scope', 'global'], capture_output=True, text=True)
        m = re.search(r'inet (\d+\.\d+\.\d+\.\d+)/', r.stdout)
        if m:
            return m.group(1)
        time.sleep(3)
    return None


def ssh(cle: str) -> None:
    os.makedirs('/root/.ssh', mode=0o700, exist_ok=True)
    if cle and SSH_KEY.fullmatch(cle):
        _ecrire('/root/.ssh/authorized_keys', cle + '\n')
        os.chmod('/root/.ssh/authorized_keys', 0o600)
        subprocess.run(['ssh-keygen', '-A'], check=False, capture_output=True)
        subprocess.run(['systemctl', 'enable', '--now', 'ssh.service'], check=False, capture_output=True)
        journal('SSH de maintenance ouvert (clé fournie)')
    else:
        if os.path.exists('/root/.ssh/authorized_keys'):
            os.unlink('/root/.ssh/authorized_keys')
        subprocess.run(['systemctl', 'disable', '--now', 'ssh.service'], check=False, capture_output=True)


def main() -> int:
    os.makedirs(config.VAR, exist_ok=True)
    os.makedirs(config.ETC, exist_ok=True)
    try:
        etat = json.load(open(ETAT))
    except (OSError, ValueError):
        etat = {}
    p = proprietes()
    h = p.get('kastel.hostname', '').lower()
    if h and HOSTNAME.fullmatch(h):
        court = h.split('.')[0]
        if open('/etc/hostname').read().strip() != court:
            subprocess.run(['hostnamectl', 'set-hostname', court], check=False)
            journal(f'nom d\'hôte : {court}')
    try:
        statique = reseau(p)
    except ValueError as e:
        journal(f'propriétés réseau invalides ({e}) : DHCP')
        statique = None
    adresse = adresse_courante(statique)
    db.init()
    if adresse and (etat.get('adresse') != adresse or not os.path.exists(config.TLS_CERT)):
        noms = [x for x in (h, h.split('.')[0] if h else '') if x]
        fp = cli.certificat(adresse, noms)
        journal(f'certificat TLS pour {adresse} : {fp}')
        etat['adresse'] = adresse
        etat['empreinte'] = fp
    ssh(p.get('kastel.ssh_key', ''))
    if not db.q("SELECT 1 FROM local_user WHERE role='admin' AND disabled=0"):
        code = cli.enroll_code(value=p.get('kastel.enroll_code') or None)
        issue = (f'\nkastel\nAdministration : https://{adresse or chr(92) + "4"}/\n'
                 f'Empreinte du certificat : {etat.get("empreinte", "?")}\n'
                 f'Code d\'enrôlement (assistant de premier démarrage) : {code}\n\n')
    else:
        issue = (f'\nkastel\nAdministration : https://{adresse or chr(92) + "4"}/\n'
                 f'Empreinte du certificat : {etat.get("empreinte", "?")}\n\n')
    _ecrire('/etc/issue', issue)
    cfg = rpctool('guestinfo.kastel.config').strip()
    if cfg and not etat.get('config_appliquee'):
        try:
            from . import configfile
            phrase = rpctool('guestinfo.kastel.passphrase').strip() or None
            r = configfile.firstboot(cfg, phrase)
            etat['config_appliquee'] = int(time.time())
            journal(f'fichier de configuration appliqué : {r}')
        except Exception as e:  # noqa: BLE001 - affiché dans le journal ; l'assistant reste disponible
            journal(f'fichier de configuration refusé : {e}')
    with open(ETAT, 'w') as f:
        json.dump(etat, f)
    return 0


if __name__ == '__main__':
    sys.exit(main())
