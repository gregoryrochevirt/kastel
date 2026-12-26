# Fichier de configuration kastel (`kastel-config`)

Un seul fichier, en YAML ou en JSON, décrit une appliance kastel entière. Il sert à trois choses :

- **sauvegarder la configuration** de l'appliance, ou la reproduire sur une autre ;
- **installer sans aucune question** : le fichier est lu au premier démarrage de l'OVA ;
- **modifier en masse** (SLA, affectations, comptes) après avoir vu l'aperçu des différences.

| Ressource | Chemin |
|---|---|
| Schéma JSON (draft 2020-12) | [`docs/kastel-config.schema.json`](kastel-config.schema.json) |
| Exemple complet | [`docs/exemples/kastel-config-exemple.yaml`](exemples/kastel-config-exemple.yaml) |
| Modèle de validation (référence) | `server/kastel/configfile.py` |

Le schéma est généré à partir du modèle de validation par `tools/docs/gen-config-schema.py`. Avec `--check`, le script échoue si le schéma publié n'est plus à jour. Les règles de cohérence entre sections (doublons, SLA qui vise un dépôt inconnu…) ne s'expriment pas en JSON Schema : seule l'appliance les contrôle.

## Structure

```yaml
format: kastel-config      # obligatoire
version: 1                 # obligatoire
meta: {...}                # informatif (date, appliance d'origine, version, commentaire)
system: {...}              # nom d'hôte, fuseau, NTP, syslog de l'audit
network: {...}             # carte de management (DHCP ou IP fixe), carte de test
admin: {...}               # premier compte administrateur local
users: [...]               # autres comptes locaux (admin, operator, reader)
oidc: {...}                # fournisseur OIDC (Keycloak ou autre), groupes → rôles
vcenters: [...]            # vCenter : hôte, compte, empreinte SHA-256, périmètre
repositories: [...]        # dépôts NFS (kstore ou autre serveur NFS)
slas: [...]                # SLA : fréquence, rétention, dépôt, test de restaurabilité
assignments: [...]         # SLA affectés à un dossier, un centre de données, une étiquette ou une VM
plugin: {...}              # plugin du vSphere Client : enregistré ou non
options: {tag_sync: true}  # étiquette vCenter « kastel-sla » tenue à jour
secrets: {...}             # secrets chiffrés (facultatif)
```

Toutes les sections sont facultatives, sauf `format` et `version`. Une section absente du fichier n'est pas touchée.

### `system`

| Champ | Contenu |
|---|---|
| `hostname` | nom court en minuscules (`kastel-01a`) |
| `timezone` | fuseau IANA (`Europe/Paris`) |
| `ntp` | liste de serveurs NTP |
| `syslog` | `host`, `port` (514), `protocol` (`udp` ou `tcp`) : copie du journal d'audit au format RFC 5424 |

### `network`

`management` décrit la carte 1 de l'appliance, celle qui parle à vCenter, aux ESXi et aux dépôts, et qui porte l'interface web :

- `mode: dhcp` ;
- ou `mode: static` avec `address` (IPv4/préfixe), `gateway`, `dns` et `domain`.

`test.enabled` concerne la carte 2, branchée sur le groupe de ports isolé des tests de restaurabilité. Elle n'a jamais d'adresse fixe : le temps d'un test, kastel lui donne l'adresse de la passerelle d'origine de la VM testée.

### `admin` et `users`

Un compte se décrit par `username`, `role` (pour `users`) et `password_hash`. Ce dernier est un hash scrypt au format `scrypt$15$8$1$<sel>$<hash>`, le même que kstore : jamais de mot de passe en clair.

Le TOTP d'un compte se place dans les secrets chiffrés (`totp.<compte>`). Un compte `admin` sans TOTP est créé désactivé et enrôlé à la première connexion : l'assistant demande son identifiant et son mot de passe, puis affiche le QR code (la console l'annonce, sans code d'enrôlement). Un compte de `users` sans TOTP reste désactivé. Un compte déjà configuré sans double authentification (assistant ou propriétés OVF) garde ce réglage quand le fichier est réappliqué.

Identifiant : `^[a-z][a-z0-9_-]{2,31}$` (le point n'est plus admis depuis 0.2.0).

### `vcenters`

| Champ | Contenu |
|---|---|
| `host` | adresse du vCenter |
| `username` | compte de service |
| `thumbprint` | empreinte SHA-256 du certificat, épinglée : la connexion est refusée si elle change |
| `scope` | centres de données protégés ; une liste vide protège tous les centres de données |

Le mot de passe se place dans `secrets.vcenter_passwords.<hôte>`. Pour un vCenter que l'appliance ne connaît pas encore, il est obligatoire.

### `repositories`

`name`, `server` et `export` (NFS), plus `options` de montage en option. La phrase de passe du dépôt se place dans `secrets.repository_passphrases.<nom>`.

Si elle est absente, kastel en génère une à la création. Il faut alors exporter aussitôt la configuration avec une phrase de passe : **sans elle, le dépôt est illisible**, y compris pour l'outil de restauration autonome.

Si le dossier exporté contient déjà un dépôt kastel, celui-ci est rattaché, et non réinitialisé.

### `slas`

| Champ | Défaut | Contenu |
|---|---|---|
| `name` | | nom du SLA (aussi nom de l'étiquette vCenter) |
| `repository` | | nom du dépôt cible |
| `frequency_hours` | 24 | intervalle entre deux sauvegardes |
| `retention_points` | 14 | nombre de points gardés |
| `retention_days` | 0 | garde aussi les points de moins de N jours |
| `window_start` | | heure de départ `HH:MM` |
| `verify_every_days` | 1 | test de restaurabilité automatique, 0 = jamais |
| `test_network` | | groupe de ports isolé des tests |
| `quiesce` | true | cohérence par VMware Tools |
| `index_files` | true | index des fichiers pour la recherche globale |
| `enabled` | true | SLA actif |

### `assignments`

Chaque affectation donne `sla`, `vcenter`, `kind` et `target` :

| `kind` | `target` |
|---|---|
| `datacenter` | nom du centre de données |
| `folder` | chemin `centre/dossier/sous-dossier` |
| `tag` | `catégorie/étiquette` (ou `étiquette` seule si elle n'est pas ambiguë) |
| `vm` | nom de la VM |

L'export ajoute `ref`, l'identifiant vCenter (moid ou id d'étiquette). Il sert quand le chemin ne se résout plus, par exemple après le renommage d'un dossier.

La résolution d'un SLA pour une VM suit cet ordre : **VM, puis étiquette, puis dossier le plus proche**, en remontant jusqu'au centre de données.

### `plugin`

`enabled: true` et `vcenter: <hôte>` enregistrent dans ce vCenter le plugin du vSphere Client que sert l'appliance. `public_url` est facultatif : c'est l'adresse vue par vCenter, et par défaut celle de l'appliance. `enabled: false` retire le plugin.

## Secrets

Les secrets ne figurent jamais en clair dans le fichier. Ils sont soit absents, soit chiffrés ensemble dans la section `secrets` :

```yaml
secrets:
  kdf: scrypt-n15-r8-p1        # scrypt N=2^15 r=8 p=1, sel 16 octets
  cipher: AES-256-GCM          # nonce 12 octets, données associées « kastel-config-file-1 »
  salt: <base64>
  nonce: <base64>
  ct: <base64>                 # JSON : totp, oidc_client_secret, vcenter_passwords, repository_passphrases
```

La phrase de passe fait au moins 12 caractères. Une phrase incorrecte et un contenu altéré produisent la même erreur (« phrase de passe incorrecte ou secrets altérés »). La construction est celle du fichier `kstore-config`.

## Export, aperçu, application

API (rôle admin), reprise par la page de configuration de l'interface :

| Requête | Effet |
|---|---|
| `GET /api/v1/config/export?format=yaml\|json` | état courant, sans secrets |
| `POST /api/v1/config/export` `{passphrase, comment, format}` | état courant, secrets chiffrés par la phrase |
| `POST /api/v1/config/diff` `{text, passphrase}` | différences par section, et liste des secrets présents (noms seulement) |
| `POST /api/v1/config/apply` `{text, passphrase, totp}` | application ; code TOTP exigé pour un compte local |
| `GET /api/v1/config/schema` | schéma JSON |

L'application suit cet ordre : système → réseau → comptes → OIDC → vCenter → dépôts → SLA → affectations → plugin → options.

- **Le fichier ajoute et modifie ; il ne supprime jamais** de vCenter, de dépôt, de SLA ni de point. Un objet absent du fichier n'apparaît donc pas comme retiré dans l'aperçu.
- À la première erreur, l'application s'arrête. Les étapes déjà faites restent en place : la réponse les liste, et le journal d'audit les consigne (`config.appliquer`, avec le détail des étapes et l'erreur).
- Réappliquer le même fichier ne change rien : l'aperçu est vide.

## Premier démarrage de l'OVA

Au déploiement, deux paramètres avancés de la VM transmettent le fichier :

- `guestinfo.kastel.config` porte le contenu, en YAML, en JSON ou encodé en base64 ;
- `guestinfo.kastel.passphrase` porte la phrase de passe, s'il y a des secrets.

L'unité `kastel-premier` applique alors le fichier une fois, après le réseau donné par les propriétés OVF.

Le fichier est **complet** s'il contient `admin` avec son TOTP dans les secrets. Dans ce cas, le compte administrateur est actif, le code d'enrôlement est supprimé et **aucune question n'est posée**. Sinon, le fichier est appliqué quand même et l'assistant de premier démarrage reste ouvert : enrôlement du TOTP par identifiant et mot de passe si `admin` est présent, code d'enrôlement affiché sur la console sinon.

Pour ne pas laisser la phrase de passe dans la configuration de la VM, il faut retirer ce paramètre après le premier démarrage (vSphere Client › Modifier les paramètres › Paramètres avancés).
