# Format du dépôt kastel (version 1)

Ce document décrit le format sur disque d'un dépôt kastel, assez précisément pour qu'un tiers écrive un lecteur
sans le code de kastel. Le format est ouvert, publié sous la même licence que le projet (AGPL-3.0-or-later pour le
code ; le format lui-même peut être réimplémenté librement).

Toutes les valeurs entières binaires sont en **petit-boutiste** (little endian). Les identifiants sont affichés en
hexadécimal minuscule.

## 1. Arborescence

```
<dépôt>/
  kastel-repo.json                  description du dépôt, clé maîtresse enveloppée (en clair, JSON)
  chunks/<aa>/<bb>/<id>             blocs chiffrés ; <id> = 64 caractères hexadécimaux, <aa><bb> = ses 4 premiers
  points/<vm>/<point>/
      disk-<clé>.kidx               index chiffré d'un disque
      blob-<nom>.kblb               objet chiffré libre (configuration de la VM, index des fichiers…)
      manifest.kpt                  manifeste chiffré, écrit en dernier : un point sans manifeste n'existe pas
  locks/
      repo.lock                     fichier de verrou (flock)
      shared-<pid>.json, exclusive-<pid>.json   informations sur les détenteurs (indicatives)
```

Noms de VM, de point et de blob : caractères `[A-Za-z0-9._-]`, 1 à 128, sans point initial. `<clé>` est un entier
décimal non signé de 32 bits (clé du périphérique disque côté hyperviseur, par exemple `2000`).

Les fichiers dont le nom commence par `.tmp-` sont des écritures en cours ou interrompues : un lecteur les ignore.

## 2. `kastel-repo.json`

```json
{
  "format": "kastel-repo",
  "version": 1,
  "id": "9f2c…(32 hex)",
  "created": "2026-12-25T10:00:00Z",
  "chunk_size": 1048576,
  "kdf": { "algorithm": "argon2id", "version": 19, "m_cost_kib": 65536, "t_cost": 3, "p_cost": 1,
           "salt": "<base64, 16 octets>" },
  "key": { "algorithm": "xchacha20poly1305", "nonce": "<base64, 24 octets>",
           "ciphertext": "<base64, 32 + 16 octets>" }
}
```

- `chunk_size` : taille des blocs (puissance de 2, de 64 Kio à 16 Mio ; 1 Mio par défaut).
- **Clé d'enveloppe** = Argon2id (version 0x13) de la phrase secrète (octets UTF-8, sans fin de ligne), avec `salt`,
  `m_cost_kib`, `t_cost`, `p_cost`, sortie de 32 octets.
- **Clé maîtresse** (32 octets) = déchiffrement XChaCha20-Poly1305 de `ciphertext` (texte chiffré suivi de
  l'étiquette de 16 octets) avec la clé d'enveloppe, le nonce `nonce` et les données associées (AAD)
  `"kastel-repo-key:" + id` (octets ASCII).

### Fichier de clé exporté

`kastel repo export-key` écrit (droits 0600) :

```json
{ "format": "kastel-key", "version": 1, "repo_id": "<id>", "master_key": "<base64, 32 octets>" }
```

Il ouvre le dépôt sans phrase secrète. À conserver hors du dépôt, comme la phrase secrète.

## 3. Sous-clés

Dérivées de la clé maîtresse `M` par la fonction `derive_key` de BLAKE3 (mode « derive key », contexte en ASCII) :

| Sous-clé | Contexte | Usage |
|---|---|---|
| `K_id` | `kastel 2026-12 chunk-id v1` | identifiant des blocs |
| `K_enc` | `kastel 2026-12 encryption v1` | chiffrement des blocs et des objets |

## 4. Blocs

Un disque est découpé en blocs de `chunk_size` octets alignés sur le début du disque ; le dernier bloc peut être
plus court (`capacité - i × chunk_size`).

- **Identifiant** d'un bloc non nul : `BLAKE3-keyed(K_id, clair)` (32 octets). Si le résultat valait 32 octets nuls,
  son dernier octet est mis à 1 (cas sans probabilité pratique, prévu pour que l'identifiant nul reste réservé).
- **Bloc nul** (tous les octets à zéro) : identifiant réservé de 32 octets nuls ; il n'est **jamais stocké**.
- Déduplication : deux blocs de même contenu ont le même identifiant et ne sont stockés qu'une fois, dans tout le
  dépôt (toutes VM et tous points confondus).

Fichier `chunks/<aa>/<bb>/<id>` :

| Octets | Contenu |
|---|---|
| 0–7 | magique `KSTLCHK1` |
| 8–31 | nonce aléatoire (24 octets) |
| 32–fin | XChaCha20-Poly1305(`K_enc`, nonce, AAD = `"kastel-chunk:"` + id brut (32 octets)) de la charge, étiquette de 16 octets à la fin |

Charge déchiffrée : 1 octet d'algorithme de compression puis les données :
- `0` : données brutes ;
- `1` : trame zstd (niveau 3 à l'écriture), utilisée seulement si elle est plus courte que le clair.

Contrôle : après déchiffrement et décompression, la longueur doit être celle du bloc et
`BLAKE3-keyed(K_id, clair)` doit redonner l'identifiant.

## 5. Objets chiffrés (index, blobs, manifeste)

Même enveloppe que les blocs, avec le magique `KSTLOBJ1` et l'AAD `"kastel-object:"` + chemin relatif de l'objet
dans le dépôt, séparateur `/` (par exemple `kastel-object:points/vm-42/20261225T100000Z/manifest.kpt`). Un objet
déplacé ou renommé est donc refusé. Même octet de compression en tête de la charge.

### Index de disque `disk-<clé>.kidx`

Charge (après déchiffrement / décompression) :

| Octets | Contenu |
|---|---|
| 0–3 | magique `KIDX` |
| 4–7 | version u32 = 1 |
| 8–15 | capacité du disque en octets (u64) |
| 16–19 | taille de bloc (u32) |
| 20–27 | nombre de blocs `n` (u64) = ⌈capacité / taille de bloc⌉ |
| 28–… | `n` identifiants de 32 octets, dans l'ordre du disque |

Chaque point contient l'index **complet** de chaque disque : un point incrémental reprend les identifiants du
point parent pour les blocs non modifiés. Restaurer un point ne demande donc que son index et les blocs.

### Manifeste `manifest.kpt`

Charge : document JSON (objet) fourni par le contrôleur au moment de la validation du point. kastel y place
notamment un objet `vm` utilisé par l'export autonome :

```json
{
  "vm": {
    "name": "app-lin-01", "guest_id": "debian12_64Guest", "num_cpu": 2, "memory_mb": 2048,
    "firmware": "efi", "hw_version": "vmx-19",
    "disks": [ { "key": 2000, "label": "Hard disk 1", "capacity": 21474836480, "controller": "pvscsi",
                 "bus": 0, "unit": 0 } ],
    "nics":  [ { "label": "Network adapter 1", "network": "VM Network", "type": "vmxnet3",
                 "mac": "00:50:56:aa:bb:cc" } ]
  }
}
```

Valeurs de `controller` : `pvscsi`, `lsilogic`, `lsilogicsas`, `buslogic`, `sata`, `nvme`, `ide`. Valeurs de
`type` : `vmxnet3`, `e1000e`, `e1000`. Les autres champs du manifeste (date, SLA, cohérence, statistiques, état
de vérification…) sont propres au contrôleur et décrits dans sa documentation.

### Blobs `blob-<nom>.kblb`

Contenu libre, chiffré comme les autres objets (par exemple l'index des fichiers du point, reconstructible).

### Points de partage de fichiers (depuis 0.3.0)

Un partage NFS ou SMB est rangé comme une VM à un seul disque : `points/share-<id>/<point>/` contient
`disk-0.kidx`, le blob `blob-tree.jsonl.zst.kblb` et `manifest.kpt` (`"type": "fichiers"`, objet `share` à la place
de `vm`).

- **Disque 0 = contenu des fichiers bout à bout, alignés sur les blocs** : chaque fichier commence sur un bloc
  neuf, son dernier bloc est complété par des zéros. Un fichier inchangé redonne donc les mêmes blocs (même
  identifiant, aucune écriture) ; un fichier de moins d'un bloc occupe un bloc entier dans l'index, mais pas dans
  `chunks/` (bloc compressé). Capacité de l'index = nombre total de blocs × `chunk_size` (au moins un bloc).
- **Arborescence** `tree.jsonl.zst` : une ligne JSON par élément, triée par chemin, compressée zstd :

```json
{"p":"Compta/2026/bilan.xlsx","k":"f","mode":33188,"uid":0,"gid":0,"size":300000,
 "mtime":1798300000123456789,"ctime":1798300000123456789,"atime":1798300000123456789,
 "x":[["system.cifs_ntsd","AQAEjBQAAAAwAAAA…"]],"c":12,"n":1}
```

| Champ | Sens |
|---|---|
| `p` | chemin relatif à la racine du partage, `/` comme séparateur, vide pour la racine ; nom non UTF-8 : `pb` en base64 |
| `k` | `f` fichier, `d` dossier, `l` lien symbolique (`link` = cible) |
| `mode`, `uid`, `gid` | `st_mode` complet, propriétaire et groupe numériques |
| `size` | taille en octets (fichiers) |
| `mtime`, `ctime`, `atime` | nanosecondes depuis l'époque Unix |
| `x` | attributs étendus `[nom, valeur base64]` : ACL POSIX (`system.posix_acl_*`), ACL NFSv4 (`system.nfs4_acl`), descripteur de sécurité NTFS d'un partage SMB (`system.cifs_ntsd` : propriétaire, groupe et DACL ; pas la SACL d'audit), `user.*` |
| `c`, `n` | premier bloc du fichier dans `disk-0.kidx` et nombre de blocs |

Lecture d'un fichier par un tiers : blocs `c` à `c + n − 1` de l'index, concaténés, tronqués à `size`.

## 6. Cycle d'écriture d'un point

1. pour chaque disque : écriture des blocs nouveaux (fichier temporaire `.tmp-…` dans le dossier final, puis
   renommage : l'écriture est atomique et idempotente), puis de `disk-<clé>.kidx` ;
2. blobs éventuels ;
3. `manifest.kpt` en dernier (écriture atomique). Avant cette étape le point n'existe pas pour les lecteurs.

Retrait d'un point : suppression du manifeste d'abord, puis du dossier.

## 7. Verrous et nettoyage

- Sauvegarde, restauration, validation, retrait et contrôle prennent un verrou **partagé** (`flock(LOCK_SH)` sur
  `locks/repo.lock`) ; le nettoyage (`gc`) prend un verrou **exclusif** et échoue si un verrou partagé est détenu.
- Nettoyage : marque tous les identifiants cités par tous les index présents (points validés **et** points en
  cours d'écriture), supprime les blocs non marqués, puis les fichiers `.tmp-…` de plus de 24 heures.

## 8. Lecture d'un disque par un tiers (résumé)

1. lire `kastel-repo.json`, dériver la clé d'enveloppe (Argon2id), déchiffrer la clé maîtresse ;
2. dériver `K_id` et `K_enc` (BLAKE3 `derive_key`) ;
3. déchiffrer `points/<vm>/<point>/manifest.kpt` (le point existe) et `disk-<clé>.kidx` ;
4. pour chaque identifiant `i` de l'index : zéros si l'identifiant est nul, sinon lire
   `chunks/<id[0:2]>/<id[2:4]>/<id>`, déchiffrer, décompresser, vérifier ; écrire à l'offset `i × chunk_size`.

## 9. Formats produits à la restauration

- **Image brute** : octets du disque, creuse en sortie fichier (blocs nuls non écrits).
- **VMDK streamOptimized** (spécification *VMware Virtual Disk Format 5.0*) : en-tête de 512 octets (magique
  `KDMV`, version 3, drapeaux `0x30001` = détection des fins de ligne + grains compressés + marqueurs, grains de
  128 secteurs, 512 entrées par table, `gdOffset` = `0xFFFFFFFFFFFFFFFF` au début), descripteur texte
  `createType="streamOptimized"`, zone de grains alignée sur 128 secteurs ; chaque grain non nul est écrit avec
  son marqueur (LBA u64 en secteurs, taille u32) suivi des données compressées zlib (RFC 1950), complété au
  secteur ; après chaque groupe de 512 grains : marqueur GT (type 1) et table de 512 entrées u32 (secteur du
  marqueur de grain, 0 = grain nul) ; puis marqueur GD (type 2) et répertoire, marqueur de pied (type 3) suivi
  d'une copie de l'en-tête portant le vrai `gdOffset`, et marqueur de fin de flux (512 octets nuls). Contrôlé avec
  `qemu-img check` / `qemu-img convert` (identité bit à bit) dans les tests du moteur.
- **Export OVF** (`kastel export-ovf`) : `<vm>.ovf` (OVF 1.0, contrôleurs, disques, cartes réseau, microcode
  EFI/BIOS, version matérielle), `<vm>-disk<clé>.vmdk` (streamOptimized) et `<vm>.mf` (`SHA256(fichier)= …`),
  importable dans vSphere sans kastel.
