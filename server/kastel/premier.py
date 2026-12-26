"""Premier démarrage et démarrages suivants de l'appliance (root, unité kastel-premier) : propriétés OVF → nom
d'hôte, réseau de management (carte 1), carte de test isolée (carte 2, sans adresse), certificat TLS, code
d'enrôlement ou compte administrateur, compte console kastel-ops, clé SSH de maintenance, bannière de la console ;
puis fichier de configuration kastel s'il est fourni (guestinfo.kastel.config).

Propriétés (transport com.vmware.guestInfo, « vmware-rpctool info-get guestinfo.ovfEnv ») : kastel.hostname,
kastel.ntp, kastel.ip (adresse/préfixe, vide = DHCP), kastel.gateway, kastel.dns, kastel.domain,
kastel.admin_user, kastel.admin_password, kastel.admin_totp, kastel.ssh_key (règle commune des appliances).

Compte de l'OVF (une seule fois, tant qu'aucun administrateur n'existe) : mot de passe de 12 caractères au moins ;
sans TOTP → compte actif, connexion par mot de passe ; avec TOTP → compte en attente, la première connexion
(identifiant + mot de passe) affiche le QR code. Le compte console kastel-ops prend le même mot de passe. Mot de
passe vide ou refusé → code d'enrôlement affiché sur la console. Changer la propriété ensuite ne change plus rien :
le secours passe par la console (sudo kastel-ctl reset-admin)."""
from __future__ import annotations

import ipaddress
import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

from . import auth, cli, config, db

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


def proprietes_effectives(p: dict, cs: dict | None, mgmt: dict | None) -> dict:
    """Propriétés OVF recouvertes par les valeurs posées ensuite dans l'interface ou par le fichier de configuration
    (réglages config_system et config_network) : un redémarrage ne revient pas aux valeurs du déploiement."""
    p = dict(p)
    cs = cs or {}
    if cs.get('hostname'):
        p['kastel.hostname'] = cs['hostname']
    if 'ntp' in cs:
        p['kastel.ntp'] = ' '.join(cs.get('ntp') or [])
    if mgmt:
        p['kastel.ip'] = mgmt.get('address') or '' if mgmt.get('mode') == 'static' else ''
        p['kastel.gateway'] = mgmt.get('gateway') or ''
        p['kastel.dns'] = ' '.join(mgmt.get('dns') or [])
        p['kastel.domain'] = mgmt.get('domain') or ''
    return p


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


def vrai(v) -> bool:
    return str(v or '').strip().lower() == 'true'


CONSOLE = 'kastel-ops'
SUDOERS = '/etc/sudoers.d/kastel-ops'
CTL = '/usr/sbin/kastel-ctl'
CTL_TEXTE = ('#!/bin/sh\n# kastel-ctl : commandes d\'administration de l\'appliance (console : sudo kastel-ctl ...)\n'
             'PYTHONPATH=/opt/kastel/courant exec /usr/bin/python3 -m kastel.cli "$@"\n')


def console_prete() -> None:
    """Commande /usr/sbin/kastel-ctl, compte console kastel-ops (verrouillé tant qu'il n'a pas de mot de passe) et
    droit sudo limité à kastel-ctl. Fait par l'OVA ; refait ici pour une appliance mise à jour depuis 0.1.0."""
    if _ecrire(CTL, CTL_TEXTE):
        os.chmod(CTL, 0o755)
    if subprocess.run(['id', CONSOLE], capture_output=True).returncode != 0:
        subprocess.run(['useradd', '-m', '-s', '/bin/bash', '-c', 'kastel console', CONSOLE], check=False,
                       capture_output=True)
        subprocess.run(['passwd', '-l', CONSOLE], check=False, capture_output=True)
    if os.path.isdir('/etc/sudoers.d') and _ecrire(SUDOERS, f'{CONSOLE} ALL=(root) {CTL}\n'):
        os.chmod(SUDOERS, 0o440)


def console_sans_mot_de_passe() -> bool:
    """Vrai si kastel-ops existe et n'a pas de mot de passe utilisable (verrouillé ou vide) : « passwd -S » donne
    L (locked), NP (no password) ou P (password)."""
    try:
        r = subprocess.run(['passwd', '-S', CONSOLE], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return False
    champs = r.stdout.split()
    return r.returncode == 0 and len(champs) > 1 and champs[1] in ('L', 'NP')


def mot_de_passe_console(pw: str) -> str:
    try:
        subprocess.run(['chpasswd'], input=f'{CONSOLE}:{pw}\n', text=True, check=True, capture_output=True)
        subprocess.run(['usermod', '-U', CONSOLE], check=False, capture_output=True)
        return f'compte console {CONSOLE} : même mot de passe'
    except (OSError, subprocess.CalledProcessError):
        return f'compte console {CONSOLE} absent : mot de passe console inchangé'


def admin_ovf(p: dict, console: bool = True) -> str | None:
    """Compte administrateur des propriétés OVF ; None sans mot de passe (code d'enrôlement). Texte du journal."""
    pw = p.get('kastel.admin_password') or ''
    if not pw:
        return None
    user = (p.get('kastel.admin_user') or auth.ADMIN_DEFAUT).strip()
    if not re.fullmatch(auth.USER_RE, user):
        return f'Mot de passe de l\'OVF refusé (identifiant {user} invalide) : code d\'enrôlement affiché ci-dessous.'
    if len(pw) < 12:
        return 'Mot de passe de l\'OVF refusé (moins de 12 caractères) : code d\'enrôlement affiché ci-dessous.'
    if db.q("SELECT 1 FROM local_user WHERE role='admin'"):
        return 'un compte administrateur existe déjà : propriétés du compte ignorées'
    avec = vrai(p.get('kastel.admin_totp'))
    db.x('INSERT INTO local_user(username, pw_hash, role, created, disabled) VALUES(?,?,?,?,?)',
         (user, auth.hash_password(pw), 'admin', int(time.time()), 1 if avec else 0))
    if avec:
        db.set_setting('pending-admin', user)
        out = [f'compte {user} : double authentification à enrôler à la première connexion (QR code)']
    else:
        auth.marquer_sans_totp(user, True)
        db.delete_secret('enroll-code')
        out = [f'compte {user} créé, sans double authentification (connexion par mot de passe)']
    db.audit('ovf', 'console', 'compte.ovf', user, {'totp': avec})
    if console:
        out.append(mot_de_passe_console(pw))
    return ' ; '.join(out)


def main() -> int:
    os.makedirs(config.VAR, exist_ok=True)
    os.makedirs(config.ETC, exist_ok=True)
    try:
        etat = json.load(open(ETAT))
    except (OSError, ValueError):
        etat = {}
    p_ovf = proprietes()
    db.init()
    p = proprietes_effectives(p_ovf, db.get_setting('config_system', None),
                              (db.get_setting('config_network', None) or {}).get('management'))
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
    if adresse and (etat.get('adresse') != adresse or not os.path.exists(config.TLS_CERT)):
        noms = [x for x in (h, h.split('.')[0] if h else '') if x]
        fp = cli.certificat(adresse, noms)
        journal(f'certificat TLS pour {adresse} : {fp}')
        etat['adresse'] = adresse
        etat['empreinte'] = fp
    ssh(p.get('kastel.ssh_key', ''))
    try:
        from . import dependances
        if dependances.besoin():         # mise à jour depuis une OVA plus ancienne (paquets du fichier .kastel)
            journal('; '.join(dependances.installer()['fait']))
    except Exception as e:  # noqa: BLE001 - le démarrage continue ; le service relance l'installation
        journal(f'paquets embarqués : {e}')
    try:
        console_prete()
    except OSError as e:
        journal(f'compte console : {e}')
    if not etat.get('compte_ovf'):
        r = admin_ovf(p_ovf)
        if r:
            journal(r)
            if r.startswith('Mot de passe de l\'OVF refusé'):
                etat['ovf_refus'] = r[r.index('(') + 1:r.index(')')]
        etat['compte_ovf'] = int(time.time())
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
    _ecrire('/etc/issue', '\n')          # tout le texte est dans /etc/issue.d/kastel.issue
    cli.ecrire_issue()
    return 0


if __name__ == '__main__':
    sys.exit(main())
