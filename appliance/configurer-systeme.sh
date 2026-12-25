#!/bin/sh
# Configuration du système de l'appliance kastel, exécutée dans l'image par build-ova.sh (mmdebstrap).
# Usage : configurer-systeme.sh <version> <uuid de la racine>
set -e
V="$1"; ROOTUUID="$2"
chown -R root:root /opt/kastel /usr/lib/kastel /usr/bin/kastel /etc/nftables.conf /etc/systemd/system/kastel*
chmod -R u=rwX,go=rX /opt/kastel /usr/lib/kastel
chmod 755 /usr/bin/kastel /usr/lib/kastel/kastel-maj
chmod 644 /etc/nftables.conf /etc/systemd/system/kastel*
ln -sfn "/opt/kastel/versions/$V" /opt/kastel/courant
mkdir -p /etc/kastel /var/lib/kastel /srv/kastel/depots /srv/kastel/montages
chmod 700 /etc/kastel /var/lib/kastel
systemctl enable kastel.service kastel-premier.service kastel-maj.path systemd-networkd.service \
  systemd-resolved.service nftables.service open-vm-tools.service
# SSH de maintenance : actif seulement si une clé est donnée au déploiement (propriété kastel.ssh_key)
systemctl disable ssh.service ssh.socket 2>/dev/null || true
sed -i 's/^#\?PasswordAuthentication.*/PasswordAuthentication no/; s/^#\?PermitRootLogin.*/PermitRootLogin prohibit-password/' /etc/ssh/sshd_config
rm -f /etc/ssh/ssh_host_*
ln -sf /run/systemd/resolve/stub-resolv.conf /etc/resolv.conf
# copie du resolv.conf de la machine de construction gardée par systemd-resolved à son installation : jamais livrée
rm -f /etc/.resolv.conf.systemd-resolved.bak
# aucun service à l'écoute hors 443 (et 22 avec une clé) : NFS 4 seulement (pas de rpcbind), ni LLMNR ni mDNS
systemctl mask rpcbind.service rpcbind.socket
mkdir -p /etc/systemd/resolved.conf.d
printf '[Resolve]\nLLMNR=no\nMulticastDNS=no\n' > /etc/systemd/resolved.conf.d/kastel.conf
echo kastel > /etc/hostname
printf '127.0.0.1 localhost\n127.0.1.1 kastel\n' > /etc/hosts
printf 'UUID=%s / ext4 errors=remount-ro 0 1\n' "$ROOTUUID" > /etc/fstab
echo Europe/Paris > /etc/timezone
ln -sf /usr/share/zoneinfo/Europe/Paris /etc/localtime
passwd -l root
# première carte : management ; la seconde (réseau de test isolé) reste sans adresse, pilotée par kastel
printf '[Match]\nName=ens192\n\n[Network]\nDHCP=ipv4\n' > /etc/systemd/network/10-kastel.network
printf '[Match]\nName=ens224\n\n[Link]\nRequiredForOnline=no\n\n[Network]\nLinkLocalAddressing=ipv6\nIPv6AcceptRA=no\n' > /etc/systemd/network/20-kastel-test.network
printf '\nkastel %s\nAdministration : https://\\4/\n\n' "$V" > /etc/issue
# modules : nbd/loop pour les points, fuse pour le moteur
printf 'loop\nfuse\ndm_mod\n' > /etc/modules-load.d/kastel.conf
rm -f /var/lib/dbus/machine-id
: > /etc/machine-id
apt-get clean
rm -rf /var/lib/apt/lists/*
