# Utilisation de kastel

## Langue et thème

L'interface s'ouvre dans la langue du navigateur (français, sinon anglais) et dans le thème du système ; les
sélecteurs de la barre du haut (langue, thème Auto / Clair / Sombre) gardent le choix dans le navigateur. En thème
Auto, l'interface suit en direct le passage clair / sombre du système. Les messages produits par l'appliance
(erreurs, journaux de session, alertes) sont écrits en français et affichés en anglais quand l'interface est en
anglais. La page des schémas (`docs/architecture.html`) suit les mêmes règles.

## Tableau de bord

- **État des VM protégées** : protégée, en attente (pas encore de point), RPO dépassé (dernier point plus vieux que
  deux périodes du SLA), échec (dernière session en échec).
- **RPO nominal** : âge du dernier point. **RPO prouvé** : âge du dernier point *vérifié* (démarré et joint sur le
  réseau isolé). Un point non testé ne compte pas pour le RPO prouvé.
- Sessions en cours, alertes non acquittées, dépôts (espace libre, points, volume stocké).

## Sauvegarde

Le planificateur lance chaque VM selon son SLA (fréquence, début de fenêtre). « Sauvegarder maintenant » lance une
session hors planning. Déroulement d'une session :

1. snapshots `kastel-*` résiduels supprimés ; une VM qui porte d'autres snapshots est refusée (CBT et rattachement
   à chaud sur une chaîne de snapshots tierce ne sont pas pris en charge en 0.1) ;
2. CBT activé si besoin (cycle de snapshot sur une VM allumée) ;
3. snapshot avec quiescence VMware Tools ; si elle échoue, snapshot sans quiescence (cohérence « brute ») et
   alerte ; VM éteinte : cohérence « arrêt » ;
4. point complet (zones allouées) pour la première fois ou après un CBT invalide, sinon incrémental (zones
   modifiées depuis le point parent) : chaque point reste autonome dans le dépôt (incrémental permanent, pas de
   chaîne à reconstruire) ;
5. index des fichiers du point (si le SLA le demande) ; rétention appliquée, puis nettoyage du dépôt.

Mesures du banc d'essai (VM Rocky Linux 9, 40 + 8 Gio) : point complet 101 s (2,8 Gio lus, 1,8 Gio stockés),
incrémental suivant 30 s (72 Mio lus).

## Restauration de VM

Points › Restaurer : nom de la nouvelle VM, hôte, datastore, réseau, démarrage. Les adresses MAC sont régénérées
sauf demande contraire ; les cartes réseau sont déconnectées au démarrage si la VM d'origine existe encore (éviter
les conflits d'adresse). La VM porte en annotation le point d'origine.

## Test de restaurabilité

Selon le SLA (tous les N jours) ou à la demande : le point le plus récent est restauré sur l'hôte de l'appliance,
sur le groupe de ports isolé, et démarré. kastel attend VMware Tools au vert, lit les adresses de l'invité, prend
sur sa carte de test l'adresse de la passerelle d'origine de la VM puis pinge l'invité (repli : adresse IPv6 locale
au lien). La VM de test est ensuite arrêtée et supprimée ; le point passe à « vérifié » avec la preuve (durées,
adresse, temps de réponse). Le dernier point vérifié n'est jamais supprimé par la rétention.

Une VM de test laissée par une session interrompue (redémarrage du service) est supprimée au démarrage suivant :
seules les VM nommées `…-kastel-test-<point>` ET portant l'annotation de restauration kastel sont concernées.

## Restauration de fichiers

- **Recherche globale** : par nom (mots, préfixes, ou motif à jokers `*` `?`), filtrée par VM, date de modification,
  taille, date du point, type. Chaque résultat liste ses versions dans les points.
- **Parcourir un point** : le point est présenté en lecture seule (aucune restauration de VM) ; les volumes
  reconnus sont listés (partitions MBR / GPT, volumes logiques LVM linéaires ou répartis, ext2/3/4, XFS, NTFS,
  FAT). Aperçu des fichiers texte. La session de navigation se ferme seule après 2 h d'inactivité.
- **Télécharger** : zip (modes, dates ; descripteurs de sécurité NTFS dans `.kastel-acl.json`) ou tar.gz
  (propriétaires numériques, modes, attributs étendus, ACL POSIX).
- **Restaurer dans une VM** par VMware Tools (aucun flux réseau direct vers la VM) : vers l'emplacement d'origine
  ou un autre dossier, dans la VM d'origine ou une autre ; mode *garder* (le fichier restauré prend un suffixe daté
  si le fichier existe), *écraser* ou *ignorer*. Linux : archive tar extraite avec propriétaires, modes, attributs
  étendus et ACL ; Windows : archive zip extraite par PowerShell, descripteurs de sécurité NTFS et dates réappliqués.
  Les identifiants de l'invité ne sont gardés qu'en mémoire le temps de la session.

## Partages de fichiers (NFS, SMB)

*Protection › Partages de fichiers* : partages NFS (4.1, 4.2, 4, 3) et SMB (3.1.1, 3.0, 2.1) de NAS (QNAP, Synology,
TrueNAS, NetApp…) et de serveurs de fichiers Windows, sauvegardés dans le même dépôt que les VM.

- **Ajouter un partage** (administrateur) : nom, protocole et version, serveur, nom du partage SMB (sous-dossier
  facultatif, `Donnees/Compta`) ou export NFS (`/mnt/tank/donnees`), compte SMB (domaine facultatif ; de préférence
  membre des *Opérateurs de sauvegarde* du serveur pour lire tous les fichiers et leurs ACL), mot de passe chiffré
  sur l'appliance et jamais réaffiché, chemins inclus et motifs exclus (un par ligne, jokers `*` `?`), options de
  montage (identifiants et `rw` refusés), cohérence, SLA. Dossiers de snapshots et corbeilles (`.zfs`, `.snapshot`,
  `~snapshot`, `#snapshot`, `@Recently-Snapshot`, `@Recycle`, `#recycle`, `$RECYCLE.BIN`, `System Volume
  Information`) toujours exclus. NFS : l'export doit autoriser l'adresse de l'appliance, sans *root squash* pour lire
  tous les fichiers.
- **Tester l'accès** : montage en lecture seule, éléments de la racine, snapshot du NAS visible, ACL NTFS lisibles,
  disponibilité du cliché VSS.
- **Cohérence** : *automatique* = cliché VSS du serveur Windows par FSRVP (rôle « Agent VSS du serveur de fichiers »
  requis sur le serveur ; exigences Microsoft : serveur membre d'un domaine Active Directory, compte du domaine membre
  des *Opérateurs de sauvegarde* ou des *Administrateurs* du serveur, serveur désigné par son nom DNS — un serveur en
  groupe de travail refuse la demande et la sauvegarde passe en lecture directe), sinon snapshot du NAS le plus récent visible dans le partage, sinon lecture directe du
  partage vivant (un fichier modifié pendant sa lecture est signalé par une alerte) ; *VSS* et *snapshot du NAS*
  rendent la méthode obligatoire (échec sinon). La méthode utilisée est affichée sur chaque point.
- **Sauvegarde** : planifiée par le SLA (fréquence, fenêtre, rétention, vérification, dépôt communs avec les VM) ou
  *Sauvegarder maintenant*. Incrémental permanent : un fichier de même taille et mêmes dates que dans le point
  précédent n'est pas relu ; blocs dédoublonnés avec tout le dépôt. Conservés : droits, propriétaires,
  horodatages, liens symboliques, attributs étendus, ACL POSIX et NFSv4, descripteur de sécurité NTFS
  (propriétaire, groupe, DACL ; l'indicateur « hérité automatiquement » du descripteur n'est pas réappliqué).
- **Parcourir** un point (lu dans le dépôt, rien n'est monté), **télécharger** (fichier seul tel quel, sinon
  archive tar.gz), **restaurer** des fichiers ou dossiers, ou **le partage complet**, vers l'origine ou un autre
  partage enregistré (sous-dossier au choix ; fichiers existants gardés sauf *Écraser*). Partage complet ou
  écrasement : ré-authentification. La recherche globale trouve aussi les fichiers des partages.
- **Vérifier les empreintes** : chaque bloc de chaque fichier relu et contrôlé ; planifié comme le test de
  restaurabilité des VM (*point vérifié*).

## Outil de restauration autonome

Le dépôt se lit sans l'appliance, avec le binaire `kastel` (dans l'OVA : `/usr/bin/kastel`) et la phrase de passe
(ou la clé exportée par Dépôts › Exporter la clé). Un dépôt monté en lecture seule suffit.

```sh
kastel --repo /mnt/depot --passphrase-file phrase.txt points list
kastel --repo /mnt/depot --passphrase-file phrase.txt check
kastel --repo /mnt/depot --passphrase-file phrase.txt export-ovf --vm <uuid> --point <id> --out ./export
kastel --repo /mnt/depot --passphrase-file phrase.txt mount --vm <uuid> --point <id> --mountpoint /mnt/point
```

`export-ovf` produit un OVF, les VMDK streamOptimized et le manifeste `.mf`, importables par le vSphere Client ou
ovftool. Format du dépôt : [format-depot.md](format-depot.md).

## Comptes et rôles

| Rôle | Droits |
|---|---|
| Lecture | tableau de bord, VM, points, sessions, alertes, recherche de fichiers, système, mises à jour, audit, ports |
| Opérateur | + sauvegarder, restaurer (VM et fichiers), tester, parcourir un point, affecter un SLA |
| Administrateur | + vCenter, dépôts, SLA, comptes, jetons, OIDC, Active Directory, alertes par e-mail, syslog, système (nom d'hôte, NTP, réseau, certificat, alimentation), plugin, fichier de configuration, mise à jour, suppression de points |

Comptes locaux : mot de passe, et double authentification TOTP (QR code) pour tout compte créé dans
Administration › Accès. Le compte administrateur du premier démarrage l'active ou non (propriété OVF
`kastel.admin_totp`, case « Activer la double authentification (TOTP) » de l'assistant, cochée d'office). OIDC
(groupes du jeton → rôle) ; jetons d'API nominatifs à durée limitée (`Authorization: Bearer kt_…`). Les opérations
destructives (suppression d'un point, export de la clé d'un dépôt, application d'un fichier de configuration)
demandent un code TOTP frais — le mot de passe du compte pour un compte sans double authentification — ou une
authentification OIDC de moins de 10 minutes. Toute action est inscrite au journal d'audit, chaîné par SHA-256 et envoyé au syslog s'il est réglé.

**Active Directory** (Administration › Accès & sécurité › Active Directory (LDAPS)) : serveurs `ldaps://dc01…:636`
(plusieurs : le premier qui répond), base de recherche, compte de liaison en lecture seule et son mot de passe
(chiffré, jamais relu), certificat de l'autorité (PEM ; vide : magasin du système), groupes → rôles (groupes
imbriqués compris). « Tester » vérifie la liaison et, avec un identifiant d'essai, affiche ses groupes et son rôle.
L'utilisateur se connecte avec son identifiant (`jdupont`, `EXEMPLE\jdupont` ou `jdupont@exemple.lan`) et son mot
de passe AD ; un compte local de même nom reste prioritaire (secours). Les opérations destructives se confirment par
le mot de passe AD. Une session AD tombe dès que l'AD est désactivé ou que ses groupes ne donnent plus de rôle.

**Mon compte** (menu utilisateur, en haut à droite) : identifiant, rôle, méthode de connexion ; pour un compte local,
changer le mot de passe et activer (QR code, code de confirmation) ou désactiver (code actuel) la double
authentification.

## Administration

Menu « Administration », dans l'ordre commun aux appliances :

| Page | Contenu |
|---|---|
| Accès & sécurité | méthodes d'accès, Keycloak (OIDC), Active Directory, comptes locaux (TOTP oui/non, réinitialiser le TOTP), jetons d'API, accès SSH de maintenance (clé de l'OVF), plugin du vSphere Client |
| Réglages | étiquettes vCenter (reflet des SLA), adresse du code source (AGPL § 13) |
| Système | machine (système, version, en service depuis, charge, mémoire, heure, fuseau, NTP) ; nom d'hôte, fuseau et NTP ; réseau de management ; certificat HTTPS (import PEM + clé sans phrase de passe, régénération de l'autosigné : le service redémarre) ; redémarrer / éteindre (ré-authentification, refusé pendant une session) |
| Mises à jour | version installée, dernière version publiée, dépôt du fichier `.kastel` |
| Configuration | export / import du fichier `kastel-config` avec aperçu des différences |
| Alertes | problèmes en cours (acquitter : opérateur), historique ; alertes par e-mail (relais SMTP, Gmail, Microsoft 365, Outlook.com ; STARTTLS, TLS ou sans chiffrement ; compte et mot de passe facultatifs ; expéditeur, destinataires, niveau minimal ; e-mail d'essai) |
| Journaux | serveur syslog distant (RFC 5424, UDP ou TCP), message d'essai, paquet de logs pour le support (journaux 7 jours, réglages sans secret, chaîne d'audit, réseau, disques) |
| Journal d'audit | toutes les actions, vérification de la chaîne |
| Ports | flux réseau, schémas, règles de pare-feu |
| À propos | version, auteurs, licence, code source |

Le nom d'hôte, le NTP et le réseau posés dans Système (ou par le fichier de configuration) priment sur les
propriétés OVF au démarrage suivant. Alertes par e-mail : chaque alerte nouvelle au niveau choisi part en tâche de
fond ; un envoi en échec est inscrit au journal du service (`journalctl -u kastel`) sans bloquer l'alerte.

## API

OpenAPI : `https://<adresse>/api/docs`. Exemple :

```sh
curl -H "Authorization: Bearer $JETON" https://kastel.exemple/api/v1/dashboard
```

## À propos, auteurs et licence

La page **À propos** (lien en pied du menu de gauche, à côté de la version, et dans le menu utilisateur ; accessible à tous les rôles) et le panneau
**À propos** du plugin du vSphere Client affichent : les versions de l'application, de l'appliance (OVA), du moteur
de données et du plugin, les auteurs, la licence et l'adresse du code source.

- Auteurs : Gregory Roche et Claude Code.
- Licence : **AGPL-3.0-or-later** ; texte complet servi par l'appliance à l'adresse `https://<adresse>/LICENSE`.
- Code source : <https://github.com/gregoryrochevirt/kastel>. La licence AGPL (article 13) donne à tout utilisateur
  de l'appliance par le réseau le droit d'obtenir le code source correspondant : si vous exploitez une version
  modifiée, indiquez son adresse dans **Administration › Réglages › Code source** (API :
  `PUT /api/v1/settings/about`).

> L'intelligence artificielle est formidable, ne lui faites pas confiance.
>
> kastel a été écrit avec l'aide d'une IA : malgré tous ses talents, elle se trompe parfois, exactement comme les humains. Vérifiez vos sauvegardes 😊
