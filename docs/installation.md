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
3. Propriétés : `kastel.hostname`, `kastel.ip` (adresse/préfixe, vide = DHCP), `kastel.gateway`, `kastel.dns`,
   `kastel.domain`, `kastel.ntp`, `kastel.enroll_code` (facultatif, sinon généré), `kastel.ssh_key` (facultatif :
   clé publique qui ouvre l'accès SSH root de maintenance ; sans clé, SSH reste fermé).
4. Démarrer. La console affiche l'adresse d'administration, l'empreinte SHA-256 du certificat et le code
   d'enrôlement.

Sans aucune question : fournir un fichier `kastel-config` complet dans `guestinfo.kastel.config` (et la phrase de
passe dans `guestinfo.kastel.passphrase` si des secrets sont chiffrés) ; voir
[fichier-configuration.md](fichier-configuration.md).

## Premier démarrage

Ouvrir `https://<adresse>/`, vérifier l'empreinte du certificat, saisir le code d'enrôlement, choisir le compte
administrateur et son mot de passe (12 caractères au moins), scanner le QR code TOTP, confirmer avec un code. Le
code d'enrôlement est ensuite invalidé.

Console root, si besoin :

```sh
python3 -m kastel.cli enroll-code --new     # nouveau code tant qu'aucun administrateur n'existe
python3 -m kastel.cli reset-totp <compte>   # nouveau secret TOTP
python3 -m kastel.cli audit-verify          # contrôle de la chaîne du journal d'audit
```

(`PYTHONPATH=/opt/kastel/courant`.)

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

Administration › Système : téléverser `kastel-<version>.kastel`. L'empreinte de chaque fichier est contrôlée, la
version est installée à côté de la précédente (`/opt/kastel/versions/<v>`), le service redémarre et revient à la
version précédente s'il ne répond pas dans les 90 s. La mise à jour est refusée tant qu'une session est en cours.
