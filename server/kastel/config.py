"""Chemins et réglages de l'appliance (surchargeables par variables d'environnement pour les tests)."""
import os

ETC = os.environ.get('KASTEL_ETC', '/etc/kastel')
VAR = os.environ.get('KASTEL_VAR', '/var/lib/kastel')
DB = os.environ.get('KASTEL_DB', os.path.join(VAR, 'kastel.db'))
SECRET_KEY = os.environ.get('KASTEL_SECRET_KEY', os.path.join(ETC, 'secret.key'))
TLS_CERT = os.environ.get('KASTEL_TLS_CERT', os.path.join(ETC, 'tls.crt'))
TLS_KEY = os.environ.get('KASTEL_TLS_KEY', os.path.join(ETC, 'tls.key'))
# Montages : dépôts NFS (/srv/kastel/depots/<id>), points montés pour la restauration de fichiers
DEPOTS = os.environ.get('KASTEL_DEPOTS', '/srv/kastel/depots')
MONTAGES = os.environ.get('KASTEL_MONTAGES', '/srv/kastel/montages')
TRAVAIL = os.environ.get('KASTEL_TRAVAIL', os.path.join(VAR, 'travail'))
ENGINE = os.environ.get('KASTEL_ENGINE', '/usr/bin/kastel')
MAJ = os.path.join(VAR, 'maj')
# Bannière de la console (agetty ajoute /etc/issue.d/*.issue à /etc/issue)
ISSUE = os.environ.get('KASTEL_ISSUE', '/etc/issue.d/kastel.issue')
# Carte réseau de l'appliance branchée sur le groupe de ports isolé des tests de restaurabilité
def _lab_iface() -> str:
    try:
        with open(os.path.join(ETC, 'lab-iface')) as f:
            return f.read().strip() or 'ens224'
    except OSError:
        return 'ens224'


LAB_IFACE = os.environ.get('KASTEL_LAB_IFACE') or _lab_iface()
SIMULATION = os.environ.get('KASTEL_SIMULATION') == '1'      # tests unitaires : aucune commande système réelle
