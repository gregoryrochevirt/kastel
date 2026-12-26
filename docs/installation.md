# Installation de l'appliance kastel

## Prérequis

- vSphere 7 ou 8 (essais réels : vCenter 8.0.3, ESXi 8) et un compte vCenter (privilèges ci-dessous).
- Un hôte ESXi qui **voit les datastores des VM à protéger** : l'appliance y lit les disques par rattachement à chaud
  (voir [decision-vddk.md](decision-vddk.md)). Dans un cluster à datastores partagés, n'importe quel hôte convient.
- Un **groupe de ports isolé** (vSwitch standard sans uplink, ou groupe de ports distribué sans uplink actif ni de
  secours) pour les tests de restaurabilité. kastel refuse de tester sur un groupe de ports qui a un uplink.
- Un dépôt NFS 4.2 ou 4.1 (kstore avec un volume ZFS, ou tout serveur NFS 4) exporté en lecture-écriture vers
  l'adresse de l'appliance, `no_root_squash`. NFS 3 n'est pas utilisé : seul 2049/TCP est nécessaire.
- VMware Tools dans les VM protégées (quiescence, test de restaurabilité, restauration de fichiers dans la VM).

Ressources de l'OVA : 4 vCPU, 8 Gio de mémoire, disque système de 20 Gio, 2 cartes vmxnet3, 2 contrôleurs PVSCSI
(le second reçoit les disques lus à chaud).

## Ports et pare-feu

Flux à autoriser (appliance → vCenter et ESXi 443/TCP, → dépôt 2049/TCP, → DNS, NTP ; postes et vCenter →
appliance 443/TCP), schémas par façon de déployer et règles de pare-feu prêtes à copier :
[ports.md](ports.md) (version illustrée : [ports.html](ports.html), et **Administration › Ports** dans
l'interface).

## Déploiement

1. Déployer `kastel-<version>.ova` (« Déployer un modèle OVF » du vSphere Client).
2. Réseaux : « VM Network » = réseau d'administration (vCenter, hôtes, dépôt, navigateurs) ; « Test isolé » = le
   groupe de ports isolé.
3. Propriétés (libellés en français ou en anglais selon la langue du vSphere Client) :

   | Catégorie | Clé | Contenu | Défaut |
   |---|---|---|---|
   | Système | `kastel.hostname` | nom d'hôte (FQDN conseillé), repris dans le certificat | vide (nom de l'appliance) |
   | | `kastel.ntp` | serveurs NTP, séparés par des virgules | vide (DHCP, sinon Debian) |
   | Réseau | `kastel.ip` | adresse IPv4 / préfixe, ex. 192.0.2.20/24 | vide (DHCP) |
   | | `kastel.gateway`, `kastel.dns`, `kastel.domain` | passerelle, serveurs DNS, domaine de recherche | vide |
   | Compte administrateur | `kastel.admin_user` | identifiant : minuscules, 3 à 32 caractères, lettre en tête, puis lettres, chiffres, « _ » ou « - » | `kastel-admin` |
   | | `kastel.admin_password` | 12 caractères minimum ; vide : code d'enrôlement sur la console | vide |
   | | `kastel.admin_totp` | Activer la double authentification (TOTP) | décochée |
   | Maintenance | `kastel.ssh_key` | clé publique qui ouvre le SSH root de maintenance (par clé seulement) | vide (SSH fermé) |

4. Démarrer. La console affiche la version, l'adresse d'administration, l'empreinte SHA-256 du certificat, le compte
   administrateur ou le code d'enrôlement, et la procédure de mot de passe oublié.

Sans aucune question : fournir un fichier `kastel-config` complet dans `guestinfo.kastel.config` (et la phrase de
passe dans `guestinfo.kastel.passphrase` si des secrets sont chiffrés) ; voir
[fichier-configuration.md](fichier-configuration.md).

## Premier accès

Ouvrir `https://<adresse>/` et vérifier l'empreinte du certificat (celle de la console).

- **Mot de passe fourni, double authentification décochée** : connexion avec l'identifiant et le mot de passe de
  l'OVF, sans code.
- **Mot de passe fourni, double authentification cochée** : l'assistant demande l'identifiant et le mot de passe,
  puis l'écran « Activer la double authentification » affiche le QR code, le secret en clair (groupes de 4
  caractères, à saisir si le QR code ne peut pas être scanné) et l'URI `otpauth://` repliée ; saisir le code à
  6 chiffres de l'application. Chaque connexion demande ensuite ce code.
- **Mot de passe vide** (ou refusé : moins de 12 caractères, identifiant invalide — la console le signale) : saisir
  le code d'enrôlement `XXXX-XXXX-XXXX-XXXX` de la console, choisir l'identifiant et le mot de passe ; la case
  « Activer la double authentification (TOTP) » est cochée d'office et décochable. Le code est effacé à la création
  du compte et retiré de la console.

Le mot de passe de l'OVF reste lisible dans les options vApp de la VM : l'appliance n'en garde qu'une empreinte
scrypt. Le modifier ensuite dans les options vApp ne change plus rien : le compte n'est créé qu'une fois.

Cinq échecs en cinq minutes depuis une adresse : refus temporaire (HTTP 429).

Après le compte, l'assistant propose deux étapes facultatives (« Passer ») : **Machine** (nom d'hôte, fuseau, NTP,
repris de l'OVF) et **Accès centralisé** (Keycloak ou Active Directory, réglés dans Administration › Accès &
sécurité).

## Console et mot de passe oublié

Compte console : `kastel-ops`. Il prend le mot de passe administrateur de l'OVF au premier démarrage, ou celui saisi
dans l'assistant avec le code d'enrôlement (mot de passe vide dans l'OVF), puis celui d'un administrateur local qui
change le sien (Mon compte). Sur une appliance mise à jour depuis 0.1.0 (sans compte console à l'origine), il prend le
mot de passe du premier administrateur local qui se connecte après la mise à jour. Il ne peut pas se connecter par
SSH et n'a le droit `sudo` que sur `/usr/sbin/kastel-ctl`. Root reste verrouillé. Chaque changement est inscrit au
journal d'audit (`console.mot_de_passe`).

1. Ouvrir la console de la VM, se connecter avec le **compte console** `kastel-ops`.
2. `sudo kastel-ctl reset-admin` : supprime le mot de passe et le secret TOTP du compte administrateur, ferme les
   sessions ouvertes, écrit un nouveau code d'enrôlement, réécrit la bannière et affiche le code ; entrée d'audit
   `admin.reset` (acteur `console`).
3. Ouvrir `https://<adresse>/` et reprendre le premier accès avec le code d'enrôlement.

Autres commandes (`sudo kastel-ctl …`) :

```sh
kastel-ctl enroll-code [--new]     # affiche (ou renouvelle) le code tant qu'aucun administrateur n'existe
kastel-ctl reset-totp <compte>     # nouveau secret TOTP d'un compte local
kastel-ctl audit-verify            # contrôle de la chaîne du journal d'audit
kastel-ctl version
```

## Raccorder vCenter, le dépôt et les SLA

1. **vCenter** (Administration › vCenter) : adresse, compte, empreinte du certificat lue puis épinglée ; périmètre
   facultatif = liste de centres de données (vide = tout le vCenter).
2. **Dépôt** (Dépôts) : serveur NFS, export, phrase de passe du dépôt. Un dépôt vide est initialisé ; un dépôt
   kastel existant est rattaché (mêmes points, même phrase). **Conserver la phrase de passe hors de l'appliance** :
   sans elle, rien n'est restaurable.
3. **SLA** : fréquence (heures), début de fenêtre facultatif, rétention (N derniers points, D jours), dépôt cible,
   test tous les N jours (0 = jamais), groupe de ports de test, quiescence, index des fichiers.
4. **Affectation** : à une VM, un dossier de VM ou un centre de données, ou à une étiquette vCenter. Priorité :
   VM > étiquette > dossier le plus proche. Le SLA effectif de chaque VM est reflété par une étiquette de la
   catégorie `kastel-sla` (désactivable dans Administration › Réglages).

## Privilèges vCenter

Le compte de service doit pouvoir, sur le périmètre protégé et sur l'appliance :

- VM : snapshots (créer, supprimer), configuration (ajouter / retirer un disque existant, suivi des modifications
  de disques, réglages avancés, annotation), interaction (mise sous tension / hors tension), inventaire (créer
  depuis un OVF, supprimer — VM de test uniquement), opérations dans l'invité (exécution, modification, requêtes),
  provisionnement (accès aux disques en lecture) ;
- vApp : importation ; ressources : affecter une VM au pool ; datastore : allouer de l'espace, parcourir ;
  réseau : affecter ;
- étiquetage vSphere : créer / supprimer des étiquettes et catégories, affecter / retirer ;
- extension : enregistrer / mettre à jour / retirer (plugin du vSphere Client).

Les essais de la v0.1 ont été faits avec un compte administrateur du vCenter ; un rôle minimal n'a pas encore été
validé de bout en bout.

## Mise à jour

Administration › Mises à jour : le bouton « Vérifier » lit la dernière version publiée (releases GitHub, accès
Internet de l'appliance nécessaire), puis téléverser `kastel-<version>.kastel`. L'empreinte de chaque fichier est contrôlée, la
version est installée à côté de la précédente (`/opt/kastel/versions/<v>`), le service redémarre et revient à la
version précédente s'il ne répond pas dans les 90 s. La mise à jour est refusée tant qu'une session est en cours.

Le fichier `.kastel` embarque (`kastel/deps/`) les paquets Debian ajoutés à l'image depuis 0.1.0 (`login`, `sudo`,
`python3-ldap3`, `cifs-utils`, `smbclient` et leurs dépendances) : ceux qui manquent sont installés **hors ligne**
(`apt-get install` sans aucune source, rien n'est modifié si une dépendance n'est pas satisfaite) avant le redémarrage du
service. Le compte console `kastel-ops`, la commande `kastel-ctl` et le script de mise à jour sont posés au même
moment. Depuis une appliance 0.1.0 à 0.3.0, dont le script de mise à jour est plus ancien, c'est la nouvelle version
qui lance cette installation dès son démarrage (unité transitoire `kastel-dependances`, résultat dans
`/var/lib/kastel/dependances.json`, alerte en cas d'échec) ; elle est refaite à chaque démarrage tant qu'un paquet
manque.
