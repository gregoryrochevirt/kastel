# Plugin du vSphere Client

kastel s'intègre au vSphere Client sous la forme d'un *remote plugin* (SDK vSphere Client 8.0, manifeste 1.2.0).
Le plugin est servi par l'appliance kastel elle-même : aucun serveur supplémentaire, aucun composant installé sur
vCenter. L'interface reprend les composants Clarity et la typographie du vSphere Client, suit son thème clair ou
sombre en direct et s'affiche en français ou en anglais selon la langue du client.

## Prérequis

| Élément | Valeur |
|---|---|
| vCenter Server | 8.0 U3 (testé : 8.0.3) |
| vCenter enregistré dans kastel | **Administration › vCenter** (adresse, compte de service, empreinte du certificat) |
| Compte de service kastel | privilège **Extension › Enregistrer l'extension / Mettre à jour / Annuler l'enregistrement** pour enregistrer et retirer le plugin |
| Réseau | le vCenter joint l'appliance en HTTPS (443 par défaut) ; le navigateur ne joint que vCenter (le client sert le plugin par son proxy) |

## Enregistrement

1. Par l'API (rôle administrateur de kastel) : `POST /api/v1/plugin/register`, corps facultatif
   `{"public_url": "https://kastel.exemple.org", "vcenter_id": "…"}` ; état par `GET /api/v1/plugin`.
   L'URL publique de l'appliance (par défaut celle par laquelle l'API est appelée, sinon l'adresse de son
   certificat) doit présenter le certificat de l'appliance : kastel le vérifie avant d'enregistrer et transmet à
   vCenter son empreinte SHA-256 et le certificat complet.
2. Par le fichier de configuration : section `plugin` (`enabled: true`, `vcenter`, `public_url`), voir
   [fichier de configuration](kastel-config.md).

Après l'enregistrement, se déconnecter puis se reconnecter au vSphere Client : le client télécharge le plugin à
l'ouverture de session (**Administration › Plug-ins client** indique son état). Une mise à jour de kastel qui
change le plugin demande un nouvel **Enregistrer** (l'extension est mise à jour, pas dupliquée).

L'extension porte la clé `io.github.gregoryrochevirt.kastel`. Chaque enregistrement, mise à jour et retrait est
inscrit au journal d'audit de kastel.

## Droits

L'extension déclare trois privilèges vCenter, dans le groupe **kastel** (rôles vCenter, **Administration › Rôles**) :

| Privilège | Rôle kastel accordé | Permet |
|---|---|---|
| `Kastel.View` — Consulter la protection kastel | Lecture | vues kastel, tableau de bord, sessions, alertes, recherche de fichiers |
| `Kastel.Operate` — Exploiter kastel | Opérateur | en plus : affecter un SLA, sauvegarder, restaurer une VM ou des fichiers, tester la restauration, acquitter une alerte |
| `Kastel.Admin` — Administrer kastel | Administrateur | toutes les opérations du plugin |

- Le rôle kastel de l'utilisateur est le plus haut de ces privilèges qu'il détient **sur la racine de l'inventaire**
  de vCenter. Sans aucun des trois, le plugin affiche « aucun privilège kastel ». Le rôle système Administrateur de
  vCenter contient automatiquement les privilèges des extensions.
- Chaque action contrôle en plus les droits de l'utilisateur **sur l'objet visé**, avec sa propre session :
  - affecter un SLA, sauvegarder, tester, parcourir un point : `Kastel.Operate` sur la VM, le dossier, le cluster ou
    le centre de données ;
  - restaurer une VM : `Kastel.Operate` sur la VM d'origine, `VirtualMachine.Inventory.Create` sur le dossier de VM
    du centre de données cible, `Resource.AssignVMToPool` sur le pool de ressources de l'hôte cible,
    `Datastore.AllocateSpace` sur le datastore cible ;
  - restaurer des fichiers dans une VM : `VirtualMachine.GuestOperations.Modify` et `.Execute` sur la VM cible, plus
    le compte et le mot de passe de l'invité (gardés en mémoire le temps de la session, jamais enregistrés).
- Les opérations elles-mêmes (snapshot, lecture des disques, import de la VM, opérations invitées) sont exécutées par
  le compte de service de kastel ; le journal d'audit les attribue à l'utilisateur du vSphere Client
  (`vsphere:<utilisateur>`).
- Seuls les centres de données du périmètre du vCenter dans kastel sont proposés comme cibles de restauration.

### Authentification

Le plugin n'a pas de mot de passe propre. À chaque appel, l'interface transmet le jeton de session du vSphere Client
(`htmlClientSdk.app.getSessionInfo`) ; l'appliance demande à vCenter un ticket de clonage
(`POST /api/ui/vcenter/session/clone-ticket`) et ouvre une session au nom de l'utilisateur
(`SessionManager.CloneSession`), gardée 10 minutes au plus. Le vCenter n'est joint que s'il est enregistré dans
kastel, et seulement si son certificat correspond à l'empreinte épinglée.

## Vues

| Où | Contenu |
|---|---|
| VM › **Surveiller › kastel** | état de protection, SLA effectif et sa source (VM, étiquette ou dossier), fréquence, dernier point, RPO, RPO prouvé (dernier point vérifié par un test de restauration), points de restauration (type, cohérence, test, données lues et stockées, fichiers indexés, détail par disque), historique des sauvegardes, restaurations, tests et restaurations de fichiers avec leur journal |
| VM › **Résumé**, carte **kastel** | état de protection, SLA, dernier point, RPO prouvé |
| Cluster, centre de données › **Surveiller › kastel** | nombre de VM, protégées, avec un point vérifié, SLA affecté au dossier ou au centre de données, liste des VM (état, SLA, source, dernier point, RPO, RPO prouvé), historique |
| Menu du vSphere Client › **kastel** (vue globale) | tableau de bord (VM protégées, dans le RPO, RPO dépassé, en échec, pire RPO prouvé, volumes, dépôts, VM protégées) ; **Sessions** (toutes, avec progression et journal) ; **Alertes** (acquittement) ; **SLA** (paramètres et affectations), **SLA par dossier de VM** et **SLA par étiquette vCenter** ; **Ports** (flux réseau, schémas par façon de déployer, règles de pare-feu) ; **À propos** (versions, auteurs, licence, code source) |

**Dossiers de VM.** Le vSphere Client 8.0.3 refuse le type d'objet `Folder` dans le manifeste d'un remote plugin
(le plugin passe à l'état « Échec » dans **Administration › Plug-ins client**) : il n'y a donc ni onglet ni menu
kastel sur un dossier. Le SLA d'un dossier s'affecte dans la vue globale, onglet **SLA**, grille **SLA par dossier
de VM** (arborescence des dossiers de chaque centre de données du périmètre) ; l'onglet kastel du centre de
données liste toutes ses VM avec la source de leur SLA.

Les SLA eux-mêmes (fréquence, rétention, dépôt, test) se créent dans l'interface de kastel ; le plugin les affecte.

## Actions

Clic droit sur l'objet (menu **Actions**) :

| Objet | Actions |
|---|---|
| VM | **Affecter un SLA kastel…**, **Sauvegarder maintenant (kastel)**, **Restaurer la VM (kastel)…**, **Restaurer des fichiers (kastel)…**, **Tester la restauration (kastel)** |
| Centre de données | **Affecter un SLA kastel…**, **Sauvegarder maintenant (kastel)** (toutes les VM protégées qu'il contient) |
| Cluster | **Sauvegarder maintenant (kastel)** (un SLA ne s'affecte pas à un cluster : l'affecter au dossier, au centre de données, à une étiquette ou à la VM) |

- **Affecter un SLA** : choisir un SLA, ou « Aucun » pour retirer l'affectation directe. Ordre de priorité pour une
  VM : affectation à la VM, puis étiquette, puis dossier le plus proche, puis centre de données. Les nouvelles VM
  créées dans un dossier ou étiquetées reçoivent le SLA sans autre action. kastel pose sur chaque VM protégée
  l'étiquette de la catégorie `kastel-sla` portant le nom de son SLA (visible dans le résumé natif de la VM).
- **SLA par étiquette** (vue globale, onglet SLA) : choisir le SLA de chaque étiquette vCenter.
- **Restaurer la VM** : point, nom de la nouvelle VM (différent de celui d'origine), hôte, datastore, réseau
  (d'origine ou un autre), démarrage, conservation des adresses MAC. La VM d'origine n'est jamais écrasée.
- **Restaurer des fichiers** : recherche dans l'index de tous les points de la VM (jokers `*` et `?`), ou
  navigation dans un point monté en lecture seule (NTFS, ext4, XFS, LVM) ; sélection de fichiers et dossiers puis
  téléchargement zip ou tar.gz (lien de 15 minutes), ou restauration dans la VM par VMware Tools (destination
  d'origine proposée, fichier existant gardé avec suffixe daté, écrasé ou ignoré si identique ; propriétaires,
  droits et ACL conservés).
- **Tester la restauration** : le point est restauré dans une VM de test reliée au seul groupe de ports isolé de
  kastel, démarré, VMware Tools et ping contrôlés, puis la VM de test est supprimée ; un succès fait passer le point
  à « vérifié » et met à jour le RPO prouvé.

Chaque action lance une session kastel suivie en direct dans la fenêtre (progression, journal) puis dans
**kastel › Sessions**.

## Retrait

1. `POST /api/v1/plugin/unregister` (rôle administrateur), ou `plugin.enabled: false` dans le fichier de
   configuration.
2. Se reconnecter au vSphere Client : le plugin n'apparaît plus. Les privilèges `Kastel.*` sont retirés des rôles
   avec l'extension. Les SLA, affectations, étiquettes `kastel-sla` et points de restauration restent dans kastel.

## En-têtes de sécurité

Les pages du plugin sont affichées par le vSphere Client dans des cadres servis par son proxy (même origine que le
client). Elles n'envoient pas `X-Frame-Options` ; elles portent `Content-Security-Policy: frame-ancestors 'self'
https://<vCenter enregistrés>`. Le reste de l'interface de kastel interdit tout cadre (`frame-ancestors 'none'`).
