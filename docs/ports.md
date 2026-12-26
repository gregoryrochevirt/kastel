# Ports et façons de déployer kastel

Tous les flux réseau de kastel, relevés sur le code et sur une appliance en service (`ss -tulpn`). La même liste
est affichée dans l'interface (**Administration › Ports**) et servie par l'API (`GET /api/v1/ports`). Source
unique : `server/kastel/ports.py` ; tableau ci-dessous, schémas et [ports.html](ports.html) générés par
`tools/docs/schema-ports.py`.

Sens : *entrant* = connexion ouverte vers l'appliance, *sortant* = ouverte par l'appliance. Les flèches des schémas
vont du client (qui ouvre la connexion) vers le serveur ; les réponses suivent la connexion établie.

## Flux

<!-- flux -->
| Source | Destination | Port | Protocole | Sens | Service | Obligatoire | Chiffrement | Défaut / où le changer |
|---|---|---|---|---|---|---|---|---|
| Navigateur des administrateurs | Appliance | 443 | TCP | entrant | Interface web, API REST, téléchargement des archives de fichiers, fichiers .kastel de mise à jour | oui | TLS (certificat de l'appliance) | 443, fixé par le service kastel (kastel.service : --port 443) |
| vCenter (service vsphere-ui) | Appliance | 443 | TCP | entrant | Plugin du vSphere Client : vCenter télécharge le manifeste et le paquet du plugin | non | TLS, empreinte du certificat enregistrée dans l'extension | 443 ; URL publique du plugin dans Accès & sécurité › Plugin du vSphere Client |
| Navigateur (vSphere Client) | Appliance | 443 | TCP | entrant | Vues du plugin affichées dans le vSphere Client (cadre servi par l'appliance) | non | TLS | 443, comme l'interface |
| Poste d'administration | Appliance | 22 | TCP | entrant | SSH de maintenance, par clé seulement ; sshd n'est démarré que si une clé est fournie au déploiement | non | SSH | 22 ; propriété OVF kastel.ssh_key |
| Supervision | Appliance | — | ICMP | entrant | Ping de l'appliance (écho, inaccessible, délai dépassé ; ICMPv6) | non | non | accepté par le pare-feu de l'appliance |
| Appliance | vCenter | 443 | TCP | sortant | API vSphere (SOAP) et API REST : inventaire, snapshots, CBT, rattachement à chaud, import OVF, étiquettes, opérations dans l'invité (VMware Tools), session du plugin | oui | TLS, empreinte du certificat vCenter épinglée | 443 (non modifiable) ; vCenter dans Infrastructure › vCenter |
| Appliance | Hôtes ESXi | 443 | TCP | sortant | Envoi des disques à la restauration (bail NFC de l'import OVF) et transfert de fichiers vers / depuis l'invité (restauration de fichiers par VMware Tools) | oui | TLS | 443 (adresses données par vCenter : nom de l'hôte dans l'inventaire) |
| Appliance | Dépôt NFS (kstore) | 2049 | TCP | sortant | Dépôt de sauvegarde, NFS 4.2 (repli 4.1) ; NFS 4 seulement : ni rpcbind (111) ni mountd | oui | transport en clair ; blocs et manifestes chiffrés par kastel (XChaCha20-Poly1305) | 2049 ; options de montage du dépôt (Infrastructure › Dépôts, champ options, ex. port=) |
| Appliance | NAS / serveur de fichiers Windows | 445 | TCP | sortant | Partages de fichiers SMB 2.1 / 3.x : sauvegarde (lecture seule), restauration (écriture), cliché VSS du serveur Windows par FSRVP (canal nommé FssagentRpc sur le même port) | non | SMB 3 : signature, chiffrement si le partage l'exige (option seal) | 445 ; options de montage du partage (Protection › Partages de fichiers, ex. port=) |
| Appliance | NAS (export NFS) | 2049 | TCP | sortant | Partages de fichiers NFS 4.x / 3 : sauvegarde (lecture seule), restauration (écriture) | non | en clair, ou Kerberos (option sec=krb5p) | 2049 ; options de montage du partage |
| Appliance | NAS (export NFS 3) | 111 + mountd | UDP et TCP | sortant | NFS 3 seulement : rpcbind (111) puis mountd (port annoncé par le NAS, souvent 20048 ou 635) ; verrous NLM désactivés (nolock) | non | non | version NFS du partage ; options mountport= et port= pour fixer les ports |
| Appliance (carte de test) | VM de test restaurée | — | ICMP | sortant | Test de restaurabilité : ping IPv4 depuis l'adresse de la passerelle d'origine de la VM, repli ICMPv6 lien local, sur le groupe de ports isolé | oui | non (réseau isolé, sans uplink) | groupe de ports de test du SLA (SLA › réseau de test) |
| Appliance | Fournisseur OIDC | 443 | TCP | sortant | Découverte, clés (JWKS) et échange du code d'autorisation ; le navigateur joint aussi le fournisseur | non | TLS | port de l'URL de l'émetteur (Accès & sécurité › Keycloak) |
| Appliance | Serveur syslog | 514 | UDP ou TCP | sortant | Copie du journal d'audit (RFC 5424) | non | non | 514/UDP ; serveur, port et protocole dans Journaux › Serveur syslog distant |
| Appliance | Contrôleurs de domaine (AD) | 636 (389) | TCP | sortant | Connexion Active Directory : liaison, recherche de l'utilisateur et de ses groupes | non | TLS (LDAPS, ou StartTLS sur 389) | 636 ; serveurs ldaps:// dans Accès & sécurité › Active Directory |
| Appliance | Serveur SMTP | 587 (465, 25) | TCP | sortant | Alertes par e-mail et e-mail d'essai | non | STARTTLS ou TLS (au choix ; sans chiffrement possible pour un relais interne) | 587/STARTTLS ; serveur, port et chiffrement dans Alertes › Alertes par e-mail |
| Appliance | api.github.com | 443 | TCP | sortant | Bouton « Vérifier » des Mises à jour : dernière version publiée | non | TLS | 443 (non modifiable) ; seulement à la demande |
| Appliance | Serveurs NTP | 123 | UDP | sortant | Heure système (systemd-timesyncd) : planification, TOTP, horodatage des points | oui | non | propriété OVF kastel.ntp ou fichier de configuration (system.ntp) |
| Appliance | Serveurs DNS | 53 | UDP et TCP | sortant | Résolution des noms (systemd-resolved) : vCenter, hôtes ESXi, dépôt, OIDC, syslog | oui | non | propriété OVF kastel.dns ou fichier de configuration (network.management.dns) |
| Appliance | Serveur DHCP | 67 → 68 | UDP | sortant | Adresse de la carte de management si le déploiement est en DHCP | non | non | adresse fixe si kastel.ip est donnée au déploiement |
| Poste de reprise (outil autonome) | Dépôt NFS (kstore) | 2049 | TCP | hors appliance | Lecture du dépôt sans l'appliance (export OVF, restauration de disque, montage) | non | transport en clair ; données chiffrées | montage NFS en lecture seule sur le poste |
<!-- /flux -->

## Ports à l'écoute sur l'appliance

| Adresse | Protocole | Processus |
|---|---|---|
| `0.0.0.0:443` | TCP | python3 (uvicorn) : kastel — interface, API, plugin |
| `0.0.0.0:22`, `[::]:22` | TCP | sshd, seulement si une clé SSH est fournie au déploiement |

Le résolveur local de systemd-resolved (`127.0.0.53`, `127.0.0.54`) n'écoute que sur la boucle locale. rpcbind est
masqué (le dépôt est monté en NFS 4 seulement, sans port 111) et LLMNR / mDNS sont coupés (pas de 5355 ni de
5353). Le pare-feu de l'appliance (`appliance/nftables.conf`) refuse toute autre connexion entrante et n'accepte que
443/TCP, 22/TCP, ICMP et les réponses DHCP.

## Schémas par façon de déployer

### Appliance et dépôt sur le réseau de management

![Même réseau](images/kastel-ports-meme-reseau-fr.svg)

Le plus simple : appliance, vCenter, hôtes ESXi et dépôt kstore sur le même réseau. Aucun pare-feu intermédiaire à
régler, seul celui de l'appliance s'applique.

### Dépôt sur un réseau de sauvegarde dédié

![Réseau de sauvegarde](images/kastel-ports-reseau-sauvegarde-fr.svg)

Le dépôt kstore est sur un réseau à part ; le routeur (ou l'ACL du switch) ne laisse passer que 2049/TCP depuis
l'adresse de l'appliance. L'appliance peut aussi avoir sa seconde carte directement sur ce réseau.

### Pare-feu entre production et sauvegarde

![Pare-feu](images/kastel-ports-pare-feu-fr.svg)

L'appliance et le dépôt sont dans une zone de sauvegarde ; vCenter, les hôtes ESXi, les postes d'administration et
les services d'infrastructure restent en production. Règles prêtes à copier ci-dessous.

### Réseau de test isolé

![Réseau de test](images/kastel-ports-reseau-test-fr.svg)

Le test de restaurabilité démarre la VM restaurée sur un groupe de ports sans uplink ; la seconde carte de
l'appliance y est raccordée pour la durée du test et envoie un ping (ICMP) à la VM. Aucun flux ne sort de l'hôte.

## Règles de pare-feu (nftables)

Pour un pare-feu Linux placé entre la production et la zone de sauvegarde (chaîne `forward`). Remplacer les
adresses des `define` par celles du site ; la même logique se transpose à tout pare-feu.

```
# kastel : flux entre la production et la zone de sauvegarde (nftables, chaîne forward)
define KASTEL   = 192.0.2.30           # appliance kastel (carte de management)
define DEPOT    = 192.0.2.40           # dépôt NFS (kstore)
define VCENTER  = 198.51.100.10        # vCenter
define ESXI     = { 198.51.100.21-198.51.100.29 }   # hôtes ESXi
define ADMINS   = 198.51.100.0/26      # postes d'administration
define OIDC     = 198.51.100.50        # fournisseur OIDC (optionnel)
define SYSLOG   = 198.51.100.60        # serveur syslog (optionnel)
define INFRA    = { 198.51.100.53, 198.51.100.123 }  # DNS, NTP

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
    ip saddr $KASTEL ip daddr $OIDC    tcp dport 443 accept comment "OIDC (optionnel)"
    ip saddr $KASTEL ip daddr $SYSLOG  udp dport 514 accept comment "syslog (optionnel ; tcp dport 514 si TCP)"
    ip saddr $KASTEL ip daddr $INFRA   udp dport { 53, 123 } accept comment "DNS, NTP"
    ip saddr $KASTEL ip daddr $INFRA   tcp dport 53 accept comment "DNS (réponses longues)"
  }
}
```
