"""Flux réseau de kastel : source unique de la page « Ports » de l'interface (GET /api/v1/ports), de docs/ports.md
et des schémas de déploiement (tools/docs/schema-ports.py).

Relevé sur le code et sur une appliance en service (ss -tulpn, ss -tnp, nft list ruleset) : chaque ligne cite où
le flux est ouvert dans le code. Sens : « entrant » = vers l'appliance, « sortant » = initié par l'appliance.
Chaque texte est donné en français puis en anglais. Module de données seul (aucune dépendance) : la route est
dans app.py.
"""
from __future__ import annotations


# id, source, destination, port, protocole, sens, service, obligatoire, chiffrement, défaut / où le changer, code
FLUX: list[dict] = [
    {'id': 'ui', 'src': ('Navigateur des administrateurs', 'Administrators\' browser'), 'dst': ('Appliance', 'Appliance'),
     'port': '443', 'proto': 'TCP', 'sens': 'entrant',
     'service': ('Interface web, API REST, téléchargement des archives de fichiers, fichiers .kastel de mise à jour',
                 'Web interface, REST API, file archive downloads, .kastel update files'),
     'obligatoire': True, 'chiffre': ('TLS (certificat de l\'appliance)', 'TLS (appliance certificate)'),
     'defaut': ('443, fixé par le service kastel (kastel.service : --port 443)',
                '443, set by the kastel service (kastel.service: --port 443)'),
     'code': 'appliance/systemd/kastel.service'},
    {'id': 'plugin-vc', 'src': ('vCenter (service vsphere-ui)', 'vCenter (vsphere-ui service)'), 'dst': ('Appliance', 'Appliance'),
     'port': '443', 'proto': 'TCP', 'sens': 'entrant',
     'service': ('Plugin du vSphere Client : vCenter télécharge le manifeste et le paquet du plugin',
                 'vSphere Client plugin: vCenter downloads the plugin manifest and bundle'),
     'obligatoire': False, 'chiffre': ('TLS, empreinte du certificat enregistrée dans l\'extension',
                                       'TLS, certificate thumbprint stored in the extension'),
     'defaut': ('443 ; URL publique du plugin dans Accès & sécurité › Plugin du vSphere Client',
                '443; plugin public URL in Access & security › vSphere Client plugin'),
     'code': 'server/kastel/plugin.py'},
    {'id': 'plugin-nav', 'src': ('Navigateur (vSphere Client)', 'Browser (vSphere Client)'), 'dst': ('Appliance', 'Appliance'),
     'port': '443', 'proto': 'TCP', 'sens': 'entrant',
     'service': ('Vues du plugin affichées dans le vSphere Client (cadre servi par l\'appliance)',
                 'Plugin views shown in the vSphere Client (frame served by the appliance)'),
     'obligatoire': False, 'chiffre': ('TLS', 'TLS'),
     'defaut': ('443, comme l\'interface', '443, like the interface'), 'code': 'server/kastel/plugin.py'},
    {'id': 'ssh', 'src': ('Poste d\'administration', 'Admin workstation'), 'dst': ('Appliance', 'Appliance'),
     'port': '22', 'proto': 'TCP', 'sens': 'entrant',
     'service': ('SSH de maintenance, par clé seulement ; sshd n\'est démarré que si une clé est fournie au déploiement',
                 'Maintenance SSH, key only; sshd only runs when a key is given at deployment'),
     'obligatoire': False, 'chiffre': ('SSH', 'SSH'),
     'defaut': ('22 ; propriété OVF kastel.ssh_key', '22; OVF property kastel.ssh_key'),
     'code': 'server/kastel/premier.py'},
    {'id': 'icmp-in', 'src': ('Supervision', 'Monitoring'), 'dst': ('Appliance', 'Appliance'),
     'port': '—', 'proto': 'ICMP', 'sens': 'entrant',
     'service': ('Ping de l\'appliance (écho, inaccessible, délai dépassé ; ICMPv6)',
                 'Appliance ping (echo, unreachable, time exceeded; ICMPv6)'),
     'obligatoire': False, 'chiffre': ('non', 'no'), 'defaut': ('accepté par le pare-feu de l\'appliance',
                                                               'accepted by the appliance firewall'),
     'code': 'appliance/nftables.conf'},
    {'id': 'vcenter', 'src': ('Appliance', 'Appliance'), 'dst': ('vCenter', 'vCenter'),
     'port': '443', 'proto': 'TCP', 'sens': 'sortant',
     'service': ('API vSphere (SOAP) et API REST : inventaire, snapshots, CBT, rattachement à chaud, import OVF, '
                 'étiquettes, opérations dans l\'invité (VMware Tools), session du plugin',
                 'vSphere API (SOAP) and REST API: inventory, snapshots, CBT, hot-add, OVF import, tags, '
                 'guest operations (VMware Tools), plugin session'),
     'obligatoire': True, 'chiffre': ('TLS, empreinte du certificat vCenter épinglée', 'TLS, pinned vCenter certificate thumbprint'),
     'defaut': ('443 (non modifiable) ; vCenter dans Infrastructure › vCenter', '443 (fixed); vCenter in Infrastructure › vCenter'),
     'code': 'server/kastel/vsphere.py'},
    {'id': 'esxi', 'src': ('Appliance', 'Appliance'), 'dst': ('Hôtes ESXi', 'ESXi hosts'),
     'port': '443', 'proto': 'TCP', 'sens': 'sortant',
     'service': ('Envoi des disques à la restauration (bail NFC de l\'import OVF) et transfert de fichiers vers / depuis '
                 'l\'invité (restauration de fichiers par VMware Tools)',
                 'Disk upload on restore (OVF import NFC lease) and file transfer to / from the guest (file restore '
                 'through VMware Tools)'),
     'obligatoire': True, 'chiffre': ('TLS', 'TLS'),
     'defaut': ('443 (adresses données par vCenter : nom de l\'hôte dans l\'inventaire)',
                '443 (URLs given by vCenter: host name in the inventory)'),
     'code': 'server/kastel/restore.py, server/kastel/vsphere.py'},
    {'id': 'nfs', 'src': ('Appliance', 'Appliance'), 'dst': ('Dépôt NFS (kstore)', 'NFS repository (kstore)'),
     'port': '2049', 'proto': 'TCP', 'sens': 'sortant',
     'service': ('Dépôt de sauvegarde, NFS 4.2 (repli 4.1) ; NFS 4 seulement : ni rpcbind (111) ni mountd',
                 'Backup repository, NFS 4.2 (4.1 fallback); NFS 4 only: no rpcbind (111), no mountd'),
     'obligatoire': True,
     'chiffre': ('transport en clair ; blocs et manifestes chiffrés par kastel (XChaCha20-Poly1305)',
                 'cleartext transport; chunks and manifests encrypted by kastel (XChaCha20-Poly1305)'),
     'defaut': ('2049 ; options de montage du dépôt (Infrastructure › Dépôts, champ options, ex. port=)',
                '2049; repository mount options (Infrastructure › Repositories, options field, e.g. port=)'),
     'code': 'server/kastel/repos.py'},
    {'id': 'smb-partage', 'src': ('Appliance', 'Appliance'), 'dst': ('NAS / serveur de fichiers Windows', 'NAS / Windows file server'),
     'port': '445', 'proto': 'TCP', 'sens': 'sortant',
     'service': ('Partages de fichiers SMB 2.1 / 3.x : sauvegarde (lecture seule), restauration (écriture), cliché VSS '
                 'du serveur Windows par FSRVP (canal nommé FssagentRpc sur le même port)',
                 'SMB 2.1 / 3.x file shares: backup (read-only), restore (write), Windows server VSS shadow copy through '
                 'FSRVP (FssagentRpc named pipe on the same port)'),
     'obligatoire': False, 'chiffre': ('SMB 3 : signature, chiffrement si le partage l\'exige (option seal)',
                                       'SMB 3: signing, encryption when the share requires it (seal option)'),
     'defaut': ('445 ; options de montage du partage (Protection › Partages de fichiers, ex. port=)',
                '445; share mount options (Protection › File shares, e.g. port=)'),
     'code': 'server/kastel/partages.py'},
    {'id': 'nfs-partage', 'src': ('Appliance', 'Appliance'), 'dst': ('NAS (export NFS)', 'NAS (NFS export)'),
     'port': '2049', 'proto': 'TCP', 'sens': 'sortant',
     'service': ('Partages de fichiers NFS 4.x / 3 : sauvegarde (lecture seule), restauration (écriture)',
                 'NFS 4.x / 3 file shares: backup (read-only), restore (write)'),
     'obligatoire': False, 'chiffre': ('en clair, ou Kerberos (option sec=krb5p)', 'cleartext, or Kerberos (sec=krb5p option)'),
     'defaut': ('2049 ; options de montage du partage', '2049; share mount options'),
     'code': 'server/kastel/partages.py'},
    {'id': 'nfs3-partage', 'src': ('Appliance', 'Appliance'), 'dst': ('NAS (export NFS 3)', 'NAS (NFS 3 export)'),
     'port': '111 + mountd', 'proto': 'UDP et TCP', 'sens': 'sortant',
     'service': ('NFS 3 seulement : rpcbind (111) puis mountd (port annoncé par le NAS, souvent 20048 ou 635) ; '
                 'verrous NLM désactivés (nolock)',
                 'NFS 3 only: rpcbind (111) then mountd (port announced by the NAS, often 20048 or 635); NLM locks '
                 'disabled (nolock)'),
     'obligatoire': False, 'chiffre': ('non', 'no'),
     'defaut': ('version NFS du partage ; options mountport= et port= pour fixer les ports', 'share NFS version; mountport= and port= options to pin ports'),
     'code': 'server/kastel/partages.py'},
    {'id': 'test', 'src': ('Appliance (carte de test)', 'Appliance (test NIC)'), 'dst': ('VM de test restaurée', 'Restored test VM'),
     'port': '—', 'proto': 'ICMP', 'sens': 'sortant',
     'service': ('Test de restaurabilité : ping IPv4 depuis l\'adresse de la passerelle d\'origine de la VM, repli ICMPv6 '
                 'lien local, sur le groupe de ports isolé',
                 'Recoverability test: IPv4 ping from the VM\'s original gateway address, link-local ICMPv6 fallback, '
                 'on the isolated port group'),
     'obligatoire': True, 'chiffre': ('non (réseau isolé, sans uplink)', 'no (isolated network, no uplink)'),
     'defaut': ('groupe de ports de test du SLA (SLA › réseau de test)', 'SLA test port group (SLA › test network)'),
     'code': 'server/kastel/verify.py'},
    {'id': 'oidc', 'src': ('Appliance', 'Appliance'), 'dst': ('Fournisseur OIDC', 'OIDC provider'),
     'port': '443', 'proto': 'TCP', 'sens': 'sortant',
     'service': ('Découverte, clés (JWKS) et échange du code d\'autorisation ; le navigateur joint aussi le fournisseur',
                 'Discovery, keys (JWKS) and authorization code exchange; the browser also reaches the provider'),
     'obligatoire': False, 'chiffre': ('TLS', 'TLS'),
     'defaut': ('port de l\'URL de l\'émetteur (Accès & sécurité › Keycloak)', 'port of the issuer URL (Access & security › Keycloak)'),
     'code': 'server/kastel/auth.py'},
    {'id': 'syslog', 'src': ('Appliance', 'Appliance'), 'dst': ('Serveur syslog', 'Syslog server'),
     'port': '514', 'proto': 'UDP ou TCP', 'sens': 'sortant',
     'service': ('Copie du journal d\'audit (RFC 5424)', 'Audit log copy (RFC 5424)'),
     'obligatoire': False, 'chiffre': ('non', 'no'),
     'defaut': ('514/UDP ; serveur, port et protocole dans Journaux › Serveur syslog distant',
                 '514/UDP; server, port and protocol in Logs › Remote syslog server'),
     'code': 'server/kastel/syslogout.py'},
    {'id': 'ldaps', 'src': ('Appliance', 'Appliance'), 'dst': ('Contrôleurs de domaine (AD)', 'Domain controllers (AD)'),
     'port': '636 (389)', 'proto': 'TCP', 'sens': 'sortant',
     'service': ('Connexion Active Directory : liaison, recherche de l\'utilisateur et de ses groupes',
                 'Active Directory sign-in: bind, user and group lookup'),
     'obligatoire': False, 'chiffre': ('TLS (LDAPS, ou StartTLS sur 389)', 'TLS (LDAPS, or StartTLS on 389)'),
     'defaut': ('636 ; serveurs ldaps:// dans Accès & sécurité › Active Directory', '636; ldaps:// servers in Access & security › Active Directory'),
     'code': 'server/kastel/ad.py'},
    {'id': 'smtp', 'src': ('Appliance', 'Appliance'), 'dst': ('Serveur SMTP', 'SMTP server'),
     'port': '587 (465, 25)', 'proto': 'TCP', 'sens': 'sortant',
     'service': ('Alertes par e-mail et e-mail d\'essai', 'Alert e-mails and test e-mail'),
     'obligatoire': False, 'chiffre': ('STARTTLS ou TLS (au choix ; sans chiffrement possible pour un relais interne)',
                                       'STARTTLS or TLS (selectable; no encryption possible for an internal relay)'),
     'defaut': ('587/STARTTLS ; serveur, port et chiffrement dans Alertes › Alertes par e-mail', '587/STARTTLS; server, port and encryption in Alerts › Alert e-mails'),
     'code': 'server/kastel/alertes.py'},
    {'id': 'releases', 'src': ('Appliance', 'Appliance'), 'dst': ('api.github.com', 'api.github.com'),
     'port': '443', 'proto': 'TCP', 'sens': 'sortant',
     'service': ('Bouton « Vérifier » des Mises à jour : dernière version publiée', '« Check » button in Updates: latest published version'),
     'obligatoire': False, 'chiffre': ('TLS', 'TLS'),
     'defaut': ('443 (non modifiable) ; seulement à la demande', '443 (fixed); on demand only'),
     'code': 'server/kastel/app.py'},
    {'id': 'ntp', 'src': ('Appliance', 'Appliance'), 'dst': ('Serveurs NTP', 'NTP servers'),
     'port': '123', 'proto': 'UDP', 'sens': 'sortant',
     'service': ('Heure système (systemd-timesyncd) : planification, TOTP, horodatage des points',
                 'System time (systemd-timesyncd): scheduling, TOTP, point timestamps'),
     'obligatoire': True, 'chiffre': ('non', 'no'),
     'defaut': ('propriété OVF kastel.ntp ou fichier de configuration (system.ntp)', 'OVF property kastel.ntp or configuration file (system.ntp)'),
     'code': 'server/kastel/premier.py, server/kastel/configfile.py'},
    {'id': 'dns', 'src': ('Appliance', 'Appliance'), 'dst': ('Serveurs DNS', 'DNS servers'),
     'port': '53', 'proto': 'UDP et TCP', 'sens': 'sortant',
     'service': ('Résolution des noms (systemd-resolved) : vCenter, hôtes ESXi, dépôt, OIDC, syslog',
                 'Name resolution (systemd-resolved): vCenter, ESXi hosts, repository, OIDC, syslog'),
     'obligatoire': True, 'chiffre': ('non', 'no'),
     'defaut': ('propriété OVF kastel.dns ou fichier de configuration (network.management.dns)',
                'OVF property kastel.dns or configuration file (network.management.dns)'),
     'code': 'server/kastel/premier.py, server/kastel/configfile.py'},
    {'id': 'dhcp', 'src': ('Appliance', 'Appliance'), 'dst': ('Serveur DHCP', 'DHCP server'),
     'port': '67 → 68', 'proto': 'UDP', 'sens': 'sortant',
     'service': ('Adresse de la carte de management si le déploiement est en DHCP', 'Management NIC address when deployed with DHCP'),
     'obligatoire': False, 'chiffre': ('non', 'no'),
     'defaut': ('adresse fixe si kastel.ip est donnée au déploiement', 'static address when kastel.ip is given at deployment'),
     'code': 'server/kastel/premier.py, appliance/nftables.conf'},
    {'id': 'autonome', 'src': ('Poste de reprise (outil autonome)', 'Recovery workstation (standalone tool)'),
     'dst': ('Dépôt NFS (kstore)', 'NFS repository (kstore)'), 'port': '2049', 'proto': 'TCP', 'sens': 'hors appliance',
     'service': ('Lecture du dépôt sans l\'appliance (export OVF, restauration de disque, montage)',
                 'Repository read without the appliance (OVF export, disk restore, mount)'),
     'obligatoire': False, 'chiffre': ('transport en clair ; données chiffrées', 'cleartext transport; encrypted data'),
     'defaut': ('montage NFS en lecture seule sur le poste', 'read-only NFS mount on the workstation'),
     'code': 'engine/'},
]

# Ports à l'écoute sur l'appliance (ss -tulpn), relevé du 2026-12-25 : voir docs/ports.md.
# Hors boucle locale (127.0.0.53 / 127.0.0.54 : résolveur local systemd-resolved, non joignable du réseau).
ECOUTE = [
    {'adresse': '0.0.0.0:443', 'proto': 'TCP', 'processus': ('python3 (uvicorn) : kastel', 'python3 (uvicorn): kastel')},
    {'adresse': '0.0.0.0:22, [::]:22', 'proto': 'TCP',
     'processus': ('sshd, seulement si une clé est fournie au déploiement', 'sshd, only when a key is given at deployment')},
]

# Règles d'un pare-feu placé entre la production et la zone de sauvegarde (déploiement « pare-feu »), syntaxe
# nftables, chaîne de transfert ; adresses à remplacer par celles du site.
REGLES_NFT = '''# kastel : flux entre la production et la zone de sauvegarde (nftables, chaîne forward)
define KASTEL   = 192.0.2.30           # appliance kastel (carte de management)
define DEPOT    = 192.0.2.40           # dépôt NFS (kstore)
define VCENTER  = 198.51.100.10        # vCenter
define ESXI     = { 198.51.100.21-198.51.100.29 }   # hôtes ESXi
define ADMINS   = 198.51.100.0/26      # postes d'administration
define OIDC     = 198.51.100.50        # fournisseur OIDC (optionnel)
define SYSLOG   = 198.51.100.60        # serveur syslog (optionnel)
define INFRA    = { 198.51.100.53, 198.51.100.123 }  # DNS, NTP
define FICHIERS = { 198.51.100.70, 198.51.100.71 }  # NAS et serveurs de fichiers sauvegardés (optionnel)

table inet kastel {
  chain forward {
    type filter hook forward priority 0; policy drop;
    ct state established,related accept
    ct state invalid drop
    # vers l'appliance
    ip saddr $ADMINS  ip daddr $KASTEL tcp dport 443 accept comment "interface, API, plugin (navigateur)"
    ip saddr $ADMINS  ip daddr $KASTEL tcp dport 22  accept comment "SSH de maintenance (optionnel)"
    ip saddr $VCENTER ip daddr $KASTEL tcp dport 443 accept comment "plugin du vSphere Client (optionnel)"
    # depuis l'appliance
    ip saddr $KASTEL ip daddr $VCENTER tcp dport 443 accept comment "API vSphere"
    ip saddr $KASTEL ip daddr $ESXI    tcp dport 443 accept comment "NFC (restauration), fichiers de l'invité"
    ip saddr $KASTEL ip daddr $DEPOT   tcp dport 2049 accept comment "NFS 4 (si le dépôt est derrière le pare-feu)"
    ip saddr $KASTEL ip daddr $FICHIERS tcp dport { 445, 2049 } accept comment "partages SMB et NFS 4 (optionnel)"
    ip saddr $KASTEL ip daddr $OIDC    tcp dport 443 accept comment "OIDC (optionnel)"
    ip saddr $KASTEL ip daddr $SYSLOG  udp dport 514 accept comment "syslog (optionnel ; tcp dport 514 si TCP)"
    ip saddr $KASTEL ip daddr $INFRA   udp dport { 53, 123 } accept comment "DNS, NTP"
    ip saddr $KASTEL ip daddr $INFRA   tcp dport 53 accept comment "DNS (réponses longues)"
  }
}
'''

REGLES_NFT_EN = REGLES_NFT
for _fr, _en in [('# kastel : flux entre la production et la zone de sauvegarde (nftables, chaîne forward)', '# kastel: flows between production and the backup zone (nftables, forward chain)'), ('# appliance kastel (carte de management)', '# kastel appliance (management NIC)'), ('# dépôt NFS (kstore)', '# NFS repository (kstore)'), ('# hôtes ESXi', '# ESXi hosts'), ("# postes d'administration", '# admin workstations'), ('# fournisseur OIDC (optionnel)', '# OIDC provider (optional)'), ('# serveur syslog (optionnel)', '# syslog server (optional)'), ("# vers l'appliance", '# to the appliance'), ('"interface, API, plugin (navigateur)"', '"web UI, API, plugin (browser)"'), ('"SSH de maintenance (optionnel)"', '"maintenance SSH (optional)"'), ('"plugin du vSphere Client (optionnel)"', '"vSphere Client plugin (optional)"'), ("# depuis l'appliance", '# from the appliance'), ('"NFC (restauration), fichiers de l\'invité"', '"NFC (restore), guest files"'), ('"NFS 4 (si le dépôt est derrière le pare-feu)"', '"NFS 4 (if the repository is behind the firewall)"'), ('"OIDC (optionnel)"', '"OIDC (optional)"'), ('# NAS et serveurs de fichiers sauvegardés (optionnel)', '# backed-up NAS and file servers (optional)'), ('"partages SMB et NFS 4 (optionnel)"', '"SMB and NFS 4 shares (optional)"'), ('"syslog (optionnel ; tcp dport 514 si TCP)"', '"syslog (optional; tcp dport 514 for TCP)"'), ('"DNS (réponses longues)"', '"DNS (large answers)"')]:
    assert _fr in REGLES_NFT, _fr
    REGLES_NFT_EN = REGLES_NFT_EN.replace(_fr, _en)

# façons de déployer : un schéma chacune (tools/docs/schema-ports.py → static/ports/kastel-ports-<id>-<langue>.svg)
DEPLOIEMENTS = [
    ('meme-reseau', ('Appliance et dépôt sur le réseau de management', 'Appliance and repository on the management network')),
    ('reseau-sauvegarde', ('Dépôt sur un réseau de sauvegarde dédié', 'Repository on a dedicated backup network')),
    ('pare-feu', ('Pare-feu entre production et sauvegarde', 'Firewall between production and backup')),
    ('reseau-test', ('Réseau de test isolé', 'Isolated test network')),
]


def public() -> dict:
    return {'flux': FLUX, 'ecoute': ECOUTE, 'regles_nft': [REGLES_NFT, REGLES_NFT_EN],
            'schemas': [{'id': d, 'titre': t} for d, t in DEPLOIEMENTS]}
