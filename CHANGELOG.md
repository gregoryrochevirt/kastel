# Journal des versions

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
