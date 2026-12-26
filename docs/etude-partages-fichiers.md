# Étude rapide : sauvegarde de partages NFS et SMB (kastel 0.3.0)

Étude du 2026-12-26 avant la fonction « Partage de fichiers ». Sources officielles citées ; ce qui n'a pas pu être lu
est marqué « non vérifié ».

## 1. Ce que font les solutions existantes

| Solution | Principe | Cohérence | Métadonnées | Sources |
|---|---|---|---|---|
| Veeam B&R (« File share backup », NAS backup) | Un proxy lit le partage (SMB, NFS, ou serveur de fichiers géré), index des fichiers dans un cache, incrémental par comparaison avec l'état précédent, restauration de fichiers, de dossiers ou du partage entier, vers l'origine ou ailleurs | snapshot du partage quand le NAS / Windows le permet (VSS, snapshot du stockage), sinon lecture directe | ACL, attributs, horodatages | helpcenter.veeam.com (pages non joignables par l'outil le 2026-12-26 ; référence de l'étude générale [V27]) |
| Rubrik (filesets NAS) | Fileset = chemins inclus, exclus et exceptions ; index à l'ingestion ; restauration vers l'origine, export ailleurs ou téléchargement | snapshot du NAS si intégré | ACL | https://docs.rubrik.com/en-us/saas/saas/fs_filesystems.html |
| restic / borg | Dédoublonnage par blocs de contenu, chiffrement, incrémental permanent ; lecture d'un chemin local (partage monté) | aucune : à l'utilisateur de fournir un snapshot | xattrs et ACL POSIX selon la plateforme | documentation des projets |
| rsync | Copie différentielle fichier à fichier, pas de versions sans outil autour | aucune | `-A -X` | rsync(1) |

## 2. Cohérence côté source

- **Windows : VSS à distance par FSRVP** (MS-FSRVP, « File Server Remote VSS Protocol »). Le serveur doit avoir le
  rôle « File Server VSS Agent Service » ; le client crée un cliché du volume portant le partage et le fait exposer
  comme un nouveau partage (`nom@{GUID}`), lit ce partage, puis le supprime. Samba fournit le client :
  `rpcclient … fss_is_path_sup`, `fss_create_expose`, `fss_delete`, `fss_get_mapping` (transport sur canal nommé,
  port 445). Exigences Microsoft : serveur de fichiers membre d'un domaine Active Directory, compte avec le privilège
  de sauvegarde (Opérateurs de sauvegarde ou Administrateurs), partage désigné par son nom (une adresse IP exige la
  résolution inverse). Essai du 2026-12-26 sur un Windows Server 2025 en groupe de travail : `fss_is_path_sup`
  refusé (`NT_STATUS_ACCESS_DENIED`), conforme à ces exigences.
  https://learn.microsoft.com/en-us/archive/blogs/clausjor/vss-for-smb-file-shares ,
  https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-fsrvp/ ,
  https://www.samba.org/samba/docs/current/man-html/rpcclient.1.html
- **TrueNAS / OpenZFS** : snapshots visibles dans le partage sous `.zfs/snapshot/<nom>` si la propriété `snapdir`
  (« Snapshot Directory ») est visible ; les clichés VSS côté SMB en sont dérivés.
  https://www.truenas.com/docs/scale/27/shares/smb/addsmbshadowcopies/
- **NetApp** : `.snapshot` (NFS) / `~snapshot` (SMB) selon la configuration du volume.
- **Synology** (`#snapshot`) et **QNAP** (`@Recently-Snapshot`) : dossiers de snapshots exposés dans le partage —
  non vérifié dans la documentation éditeur.

## 3. Métadonnées côté client Linux

- `mount.cifs` : attribut étendu `system.cifs_ntsd` = descripteur de sécurité NTFS (propriétaire, groupe, DACL),
  lu et réécrit tel quel ; `system.cifs_acl` ne porte que la DACL, `system.cifs_ntsd_full` ajoute la SACL (droit
  d'audit requis) (noyau Linux, `fs/smb/client/xattr.c`). Options `backupuid` / `backupgid` (intention de
  sauvegarde) pour lire malgré les ACL. https://www.man7.org/linux/man-pages/man8/mount.cifs.8.html
- NFS 4 : `system.nfs4_acl` ; NFS 3 : ACL POSIX éventuelles (`system.posix_acl_access`), propriétaires numériques.
  Sans `no_root_squash`, root du client devient `nobody` : certains fichiers peuvent être illisibles.

## 4. Choix pour kastel 0.3.0

1. **Partage monté en lecture seule sur l'appliance** (comme Veeam/Rubrik avec un proxy), pas d'agent sur le NAS.
2. **Cohérence, du meilleur au plus simple** : `auto` = VSS par FSRVP pour SMB, sinon snapshot du NAS le plus
   récent visible dans le partage, sinon lecture directe avec contrôle « modifié pendant la lecture » (taille, mtime,
   ctime relus après la lecture) ; `vss` et `nas` rendent la méthode obligatoire. La méthode retenue est écrite dans
   le point et le journal.
3. **Même dépôt, même format** que les VM : contenu des fichiers bout à bout aligné sur les blocs de 1 Mio (un
   fichier inchangé redonne les mêmes blocs : dédoublonnage gratuit entre points, entre partages et avec les VM),
   arborescence chiffrée à part (`docs/format-depot.md`). Incrémental permanent : un fichier de même taille, mtime
   et ctime que dans le point précédent n'est pas relu.
4. **Métadonnées** : mode, propriétaires numériques, horodatages en ns, liens symboliques, attributs étendus
   (`user.*`, ACL POSIX, `system.nfs4_acl`, `system.cifs_ntsd`).
5. **Restauration** : fichiers, dossiers ou partage complet, vers l'origine ou un autre partage enregistré (sous-
   dossier au choix, écrasement facultatif, ré-authentification pour le partage complet ou l'écrasement), ou
   téléchargement (fichier seul tel quel, sinon tar.gz PAX).
6. **Vérification** : relecture de chaque bloc de chaque fichier et contrôle de l'empreinte (planifiée par le SLA,
   comme le test de restaurabilité des VM).
7. **Recherche globale** : les entrées du point alimentent l'index commun (`/api/v1/search`).
8. **Bandes** : kastel ne gère pas encore de copie sur bandes ; rien à ajouter ici.

Non retenu pour 0.3.0 : API propriétaires des NAS pour déclencher un snapshot (NetApp ONTAP, TrueNAS, Synology,
QNAP), « changed file tracking » des NAS, NDMP.
