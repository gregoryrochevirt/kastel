# Journal des versions

## 0.3.1 — 2026-12-26

Corrections.

- Compte console `kastel-ops` resté verrouillé quand le compte administrateur est créé avec le code d'enrôlement (mot
  de passe vide dans l'OVF) : il prend désormais le mot de passe saisi dans l'assistant (code d'enrôlement juste,
  avec ou sans double authentification, y compris après `kastel-ctl reset-admin`), puis celui d'un administrateur
  local qui change le sien (Mon compte), comme `kstore-ops`. Un compte console encore sans mot de passe (appliance
  mise à jour depuis 0.1.0) prend celui du premier administrateur local qui se connecte. Entrée d'audit
  `console.mot_de_passe`.
- Mise à jour par fichier `.kastel` depuis une OVA plus ancienne : les paquets ajoutés à l'image depuis 0.1.0
  manquaient (`login` — la console refusait toute connexion —, `sudo`, `python3-ldap3`, `cifs-utils`, `smbclient`).
  Le fichier embarque maintenant (`kastel/deps/`) les paquets .deb de l'image absents de l'image 0.1.0 ou dans une
  autre version (`appliance/paquets-0.1.0.txt`), installés hors ligne (`apt-get install` sans aucune source) quand ils
  manquent, avec le compte console, la commande `kastel-ctl`, le refus SSH de `kastel-ops` et le nouveau script de
  mise à jour (`server/kastel/dependances.py`). Depuis 0.3.1, `kastel-maj` les installe avant de redémarrer le
  service ; depuis 0.1.0 à 0.3.0 (script plus ancien), la nouvelle version lance l'installation à son démarrage dans
  une unité transitoire `kastel-dependances`, et `kastel-premier` la refait à chaque démarrage tant qu'un paquet
  manque. Un fichier de 0.3.1 est accepté par le contrôle de 0.1.0 (test). La bannière de la console est réécrite
  au même moment (elle affichait la version d'avant la mise à jour jusqu'au redémarrage, et le texte de 0.1.0 restait
  dans `/etc/issue`).
- Restauration de partages SMB : l'indicateur « DACL héritée automatiquement » (SE_DACL_AUTO_INHERITED) du
  descripteur NTFS n'était pas réappliqué (le serveur l'efface sans la demande SE_DACL_AUTO_INHERIT_REQ) : le moteur
  ajoute la demande à l'écriture de `system.cifs_ntsd`.
- README : version affichée (0.2.0) et commande de construction mises à jour.

## 0.3.0 — 2026-12-26

Sauvegarde de partages de fichiers NFS et SMB (NAS, serveurs de fichiers Windows). Étude préalable :
`docs/etude-partages-fichiers.md`.

- Nouveau type de source *Protection › Partages de fichiers* : NFS 4.1 / 4.2 / 4 / 3 et SMB 3.1.1 / 3.0 / 2.1,
  serveur, partage ou export, compte et domaine SMB, mot de passe chiffré (jamais réaffiché), chemins inclus et
  motifs exclus, options de montage contrôlées (identifiants et `rw` refusés), SLA. API `/api/v1/shares` (liste,
  ajout, modification, suppression, essai d'accès, sauvegarde) et `/api/v1/shares/points/{id}/…` (navigation,
  restauration, téléchargement).
- Cohérence : cliché VSS du serveur Windows demandé par FSRVP (`rpcclient fss_create_expose`, supprimé après la
  lecture), snapshot du NAS le plus récent visible dans le partage (`.zfs/snapshot`, `.snapshot`, `~snapshot`,
  `#snapshot`, `@Recently-Snapshot`, alerte s'il est plus vieux que la fréquence du SLA), sinon lecture directe avec
  alerte sur les fichiers modifiés pendant la lecture ; méthode imposable (`vss`, `nas`). VSS : serveur membre d'un
  domaine AD, désigné par son nom DNS (exigence Microsoft de « VSS for SMB File Shares »).
- Moteur : commande `kastel files backup | list | cat | restore | verify` ; contenu des fichiers aligné sur les
  blocs (dédoublonnage entre points, partages et VM), arborescence chiffrée `tree.jsonl.zst` (mode, propriétaires,
  horodatages en ns, liens, attributs étendus dont `system.cifs_ntsd`, `system.nfs4_acl`, ACL POSIX), incrémental
  permanent (fichier de même taille, mtime et ctime repris sans relecture), lecture parallèle. Format décrit dans
  `docs/format-depot.md`.
- Restauration de fichiers, de dossiers ou du partage complet vers l'origine ou un autre partage (sous-dossier,
  écrasement facultatif, ré-authentification pour le partage complet ou l'écrasement), téléchargement (fichier seul
  tel quel, sinon tar.gz PAX), vérification des empreintes (bouton et planification du SLA), recherche globale
  commune avec les VM, rétention et nettoyage communs.
- Planificateur : sauvegardes, vérifications et alertes de RPO des partages comme pour les VM.
- Interface FR/EN, thème clair et sombre : page *Partages de fichiers*, navigation d'un point de partage, actions
  propres aux points de partage dans *Points de restauration*, recherche « VM ou partage ».
- Ports : 445/TCP (SMB, FSRVP), 2049/TCP (NFS), 111 + mountd (NFS 3) ; règles nftables d'exemple mises à jour.
- OVA : paquets `cifs-utils` et `smbclient` (rpcclient).
- Menu : hauteur des éléments 25 px (le menu tient sans défilement en 1366 × 768 avec la nouvelle page).


## 0.2.0 — 2026-12-26

Accès administrateur aligné sur la règle commune des appliances (kstore 1.7.4 pour référence).

- Propriétés OVF en français et en anglais (`ovf:msgid` + `<Strings xml:lang="en-US">`), catégories Système
  (`kastel.hostname`, `kastel.ntp`), Réseau (`kastel.ip`, `gateway`, `dns`, `domain`), Compte administrateur
  (`kastel.admin_user`, défaut `kastel-admin` ; `kastel.admin_password`, masqué ; `kastel.admin_totp`, booléen,
  décoché), Maintenance (`kastel.ssh_key`). `kastel.enroll_code` est retiré : mot de passe vide = code d'enrôlement.
- Compte de l'OVF créé une seule fois au premier démarrage : sans double authentification, connexion par mot de
  passe seul ; avec, la première connexion (identifiant + mot de passe) affiche le QR code. Mot de passe de moins de
  12 caractères ou identifiant invalide : refus affiché sur la console, code d'enrôlement à la place.
- Double authentification facultative : case « Activer la double authentification (TOTP) » dans l'assistant (cochée
  d'office), `totp_enabled` à `POST /api/v1/setup`, `totp` dans `GET /api/v1/me` et `GET /api/v1/users` ; un compte
  sans double authentification confirme les opérations destructives par son mot de passe. Connexion en deux temps :
  le champ du code n'apparaît que si le compte en a un.
- Écran « Activer la double authentification » : QR code SVG du serveur (obligatoire, plus de retour sans QR), secret
  par groupes de 4, URI repliée.
- Identifiant `^[a-z][a-z0-9_-]{2,31}$` partout (assistant, comptes, fichier de configuration) : le point n'est plus
  admis. Code d'enrôlement au format `XXXX-XXXX-XXXX-XXXX`.
- Messages communs (identifiant ou code refusé, code à saisir, code incorrect, trop d'échecs, code d'enrôlement
  incorrect, compte existant, session d'enrôlement expirée), traduits.
- Console : bannière FR/EN `/etc/issue.d/kastel.issue` (version, adresse, empreinte du certificat, compte, code
  d'enrôlement, procédure de mot de passe oublié), réécrite au démarrage, à l'enrôlement et par `reset-admin`.
- Compte console `kastel-ops` (mot de passe administrateur de l'OVF, pas de SSH, `sudo` limité à
  `/usr/sbin/kastel-ctl`), commande `/usr/sbin/kastel-ctl` ; `kastel-ctl reset-admin` (comptes administrateurs
  supprimés, sessions fermées, nouveau code, audit `admin.reset`) et `kastel-ctl issue`. Paquets `sudo` et `login`
  ajoutés à l'OVA (`/bin/login` n'est plus « Essential » en Debian 13 : la console 0.1.0 refusait toute connexion).
- Fichier de configuration : un `admin` sans TOTP est enrôlé à la première connexion (identifiant + mot de passe,
  QR code) ; un compte déjà sans double authentification le reste quand le fichier est réappliqué.
- Mise à jour depuis 0.1.0 par fichier `.kastel` : les comptes existants (avec TOTP) ne changent pas ; la commande
  `kastel-ctl` et le compte `kastel-ops` sont créés au redémarrage suivant, mais l'image 0.1.0 n'a pas `sudo` et le
  compte reste verrouillé : le secours par la console demande l'OVA 0.2.0.

Administration alignée sur la règle commune des applis locales (`docs/socle-administration-applis.md`) :

- Menu « Administration » dans l'ordre commun : Accès & sécurité, Réglages, Système, Mises à jour, Configuration,
  Alertes, Journaux, Journal d'audit, Ports, À propos. Alertes et Journal d'audit quittent le groupe « Suivi » ;
  Sessions rejoint « Vue d'ensemble ». La liste des alertes reste lisible par tout rôle (acquitter : opérateur), le
  réglage des e-mails est réservé aux administrateurs.
- Connexion Active Directory (LDAPS ou LDAP + StartTLS, `ldap3`, plusieurs serveurs, certificat d'autorité PEM,
  compte de liaison chiffré en base, groupes imbriqués → rôles, bouton Tester). Un compte local de même nom reste
  prioritaire (secours) ; une session AD tombe si l'AD est désactivé ou si les groupes ne donnent plus de rôle ;
  les opérations destructives se confirment par le mot de passe AD. Paquet `python3-ldap3` ajouté à l'OVA.
- Accès & sécurité : cartes Méthodes d'accès, Keycloak (OIDC) avec Tester, Active Directory, Comptes locaux (colonne
  TOTP, Réinitialiser le TOTP), Jetons d'API, Accès SSH de maintenance (clés posées par l'OVF : type, empreinte,
  commentaire), puis le plugin du vSphere Client (déplacé depuis Réglages).
- Alertes par e-mail : relais SMTP, Gmail, Microsoft 365, Outlook.com (STARTTLS, TLS implicite ou sans
  chiffrement), compte et mot de passe chiffré, expéditeur, destinataires, niveau minimal, e-mail d'essai ; chaque
  alerte nouvelle est envoyée en tâche de fond. OAuth 2.0 et rapport programmé : pas dans cette version.
- Page Système : machine (système, version, en service depuis, charge, mémoire, heure synchronisée ou non, fuseau,
  NTP), réglages de la machine (nom d'hôte, fuseau, NTP), réseau de management, certificat HTTPS (sujet, émetteur,
  validité, empreinte ; import PEM + clé, régénération de l'autosigné), alimentation (redémarrer, éteindre, avec
  ré-authentification, refusé pendant une session). Les valeurs posées dans l'interface ou par le fichier de
  configuration priment désormais sur les propriétés OVF au démarrage suivant.
- Page Mises à jour à part : version installée, dernière version publiée (bouton Vérifier, releases GitHub),
  dépôt du fichier `.kastel`.
- Page Journaux : serveur syslog distant (déplacé depuis Réglages), message d'essai, paquet de logs pour le support
  (tar.gz sans aucun secret).
- Mon compte (menu utilisateur) : identifiant, rôle, méthode ; compte local : changer le mot de passe, activer ou
  désactiver la double authentification (QR code).
- Assistant de premier démarrage : étapes Machine (nom d'hôte, fuseau, NTP) et Accès centralisé (Keycloak / AD),
  toutes deux facultatives (« Passer »).
- API `/api/v1` commune : `GET /api/v1/access`, `PUT /access/oidc`, `POST /access/oidc/test`, `PUT /access/ad`,
  `POST /access/ad/test`, `GET|POST /access/local`, `DELETE /access/local/{user}`, `POST /access/local/{user}/totp`,
  `GET|POST /access/tokens`, `DELETE /access/tokens/{id}`, `POST /api/v1/auth/login|logout`, `/api/v1/me/password`,
  `/api/v1/me/totp/start|enable|disable`, `PUT /system/host|network|tls`, `POST /system/tls/selfsigned`,
  `POST /system/power`, `GET /api/v1/updates`, `POST /updates/check|upload`, `GET|PUT /api/v1/alerts/email`,
  `PUT /api/v1/alerts`, `POST /alerts/test`, `GET|PUT /api/v1/logs/syslog`, `POST /logs/syslog/test`,
  `GET /logs/bundle`. Les anciens chemins (`/api/v1/users`, `/tokens`, `/settings/oidc`, `/settings/syslog`,
  `/system/update`, `/auth/login`) restent servis.
- Mise à jour depuis 0.1.0 par fichier `.kastel` : l'image 0.1.0 n'a pas `python3-ldap3` ; la connexion AD demande
  l'OVA 0.2.0 (le reste fonctionne).

## 0.1.0 — 2026-12-25

Première version (MVP de l'étude, section 6).

- Moteur Rust `kastel` : dépôt au format ouvert (blocs de 1 Mio adressés par contenu, déduplication, zstd,
  XChaCha20-Poly1305, Argon2id), sauvegarde d'un disque par zones CBT, restauration brute / VMDK streamOptimized /
  envoi HTTP, descripteur OVF, export OVF autonome, montage FUSE, rétention (forget), nettoyage (gc), contrôle
  (check, lecture des données en option) ; lecture possible sur un dépôt monté en lecture seule.
- Sauvegarde des VM vSphere sans VDDK : snapshot avec quiescence VMware Tools, CBT, incrémental permanent, disque
  gelé rattaché à chaud à l'appliance en lecture seule.
- SLA déclaratifs (fréquence, fenêtre, rétention, dépôt, tests) affectés à une VM, un dossier / centre de données ou
  une étiquette vCenter ; étiquettes `kastel-sla` tenues à jour dans vCenter.
- Restauration de VM complète par import OVF (bail NFC) ; cartes réseau déconnectées au démarrage quand la VM
  d'origine existe encore.
- Test de restaurabilité automatique sur groupe de ports isolé (démarrage, VMware Tools, ping), RPO prouvé ;
  nettoyage des VM de test orphelines au démarrage du service.
- Restauration de fichiers : navigation dans un point (LVM2 linéaire / réparti, ext4, XFS, NTFS, FAT), index et
  recherche globale, téléchargement zip / tar.gz, restauration dans une VM par VMware Tools (Linux et Windows,
  droits conservés).
- Interface web FR/EN (langue du navigateur à l'ouverture, choix mémorisé), thème Auto/Clair/Sombre (système suivi
  en direct, choix mémorisé, appliqué avant le premier rendu : pas de flash), messages du serveur (erreurs, journaux
  de session, alertes, états) traduits par motifs, contrôle `tools/i18n-check.py` ; schéma vivant ; API REST (OpenAPI) ; comptes locaux + TOTP, OIDC,
  jetons d'API, trois rôles ; journal d'audit chaîné + syslog.
- Fichier de configuration unique `kastel-config` (export, différences, application, premier démarrage sans
  question) et son schéma JSON.
- Plugin du vSphere Client servi par l'appliance.
- Page « À propos » (interface et panneau du plugin) : versions de l'application, de l'appliance, du moteur et du
  plugin, auteurs, licence AGPL-3.0-or-later (texte servi en `/LICENSE`), adresse du code source réglable (AGPL §13).
- Page « Ports » (Administration, API `GET /api/v1/ports`, `docs/ports.md`, `docs/ports.html`) : tous les flux
  (source, destination, port, TCP/UDP/ICMP, sens, service, obligatoire, chiffrement, défaut et où le changer),
  ports à l'écoute, un schéma par façon de déployer (même réseau, réseau de sauvegarde, pare-feu, réseau de test) et
  règles nftables prêtes à copier ; cohérence avec le pare-feu de l'appliance contrôlée par les tests. Onglet
  « Ports » aussi dans la vue globale du plugin.
- Menu de gauche compact : toutes les entrées visibles sans défilement à 1366×768 et 1440×900 (test Chromium
  `test_menu.py`) ; « À propos » en pied de menu, à côté de la version, et dans le menu utilisateur.
- Appliance réduite à 443/TCP et 22/TCP à l'écoute : dépôt monté en NFS 4 seulement (rpcbind masqué, plus de port
  111), LLMNR et mDNS coupés dans systemd-resolved (plus de 5355).
- Erreurs du serveur traduites dans l'interface anglaise (détail des erreurs d'API, champs « error » des réponses ;
  contrôle ajouté à `tools/i18n-check.py`) ; état du plugin lisible dans Réglages quand vCenter est injoignable ou
  sans identifiants (plus d'erreur 400).
- Appliance OVA Debian 13 ; mise à jour par fichier `.kastel` avec retour arrière.
- Démarrage du service sans attendre les dépôts ni les vCenter (montage en tâche de fond).
- Schéma vivant : chaque lien relie deux boîtes, avec pointe ; contrôle automatique des schémas (interface et docs).
- Valeurs d'énumération affichées (modes, états) traduites et contrôlées par `tools/i18n-check.py`.
