# Lecture et écriture des disques vSphere sans VDDK

Décision de la version 0.1 (2026-12-25) : **kastel n'embarque pas VDDK et ne l'utilise pas.** Les disques sont lus
par rattachement à chaud (« hot-add ») à l'appliance et écrits par bail NFC (import OVF). Ce document explique
pourquoi et comment.

## Le problème

VDDK (Virtual Disk Development Kit) est la bibliothèque de Broadcom utilisée par la plupart des logiciels de
sauvegarde vSphere pour lire et écrire les disques (transports NBD/NBDSSL, hot-add, SAN). Sa licence ne permet pas
de la redistribuer librement :

- le guide de programmation VDDK indique que la redistribution exige l'adhésion au programme partenaires Broadcom
  (TAP, niveau Standard ou supérieur) et un accord de redistribution :
  <https://docs.vmware.com/en/VMware-vSphere/8.0/vsphere-vddk-programming-guide/GUID-282C600E-D986-4592-9206-70BF60DBF684.html> ;
- Debian, qui distribue le greffon VDDK de nbdkit sans VDDK, décrit la licence comme très restrictive et laisse à
  l'utilisateur le téléchargement de la bibliothèque :
  <https://sources.debian.org/src/nbdkit/1.46.2-1/plugins/vddk/README.VDDK>,
  <https://manpages.ubuntu.com/manpages/questing/man1/nbdkit-vddk-plugin.1.html> ;
- la page de téléchargement exige un compte Broadcom :
  <https://developer.broadcom.com/sdks/vmware-virtual-disk-development-kit-vddk/7.0>.

kastel est publié sous AGPL-3.0-or-later avec une OVA prête à l'emploi : y mettre VDDK est exclu.

## Options étudiées

| Option | Verdict |
|---|---|
| Embarquer VDDK dans l'OVA | Refusé : redistribution interdite sans accord Broadcom. |
| VDDK téléchargé par l'utilisateur, chargé à l'exécution (nbdkit, `dlopen`) | Possible plus tard comme option ; ne peut pas être la voie par défaut d'une appliance prête à l'emploi. |
| Lecture HTTP des fichiers du datastore (`/folder`, comme l'import ESXi de Proxmox) | Écarté après essai : le `-flat.vmdk` d'une VM allumée reste verrouillé (HTTP 500), le ticket de service est à usage unique (401 à la deuxième requête) ; débit annoncé autour de 30 Mo/s. |
| **Rattachement à chaud du disque gelé à l'appliance + CBT** | **Retenu** pour la lecture. |
| **Import OVF par bail NFC (VMDK streamOptimized)** | **Retenu** pour la restauration. |

## Fonctionnement retenu

Sauvegarde :

1. snapshot de la VM (quiescence VMware Tools si possible) ;
2. zones à lire données par `QueryChangedDiskAreas` (CBT) : zones allouées pour un point complet, zones modifiées
   depuis le `changeId` du point parent pour un incrémental ;
3. le disque de base gelé par le snapshot est rattaché à l'appliance (qui tourne sur le même hôte ou voit le même
   datastore) sur un second contrôleur PVSCSI, en mode `independent_nonpersistent` : l'appliance ne peut pas
   écrire dans le disque de la VM ; il apparaît sous `/dev/disk/by-id/wwn-0x<uuid>` (`disk.EnableUUID`) ;
4. le moteur Rust lit seulement les zones utiles, découpe en blocs de 1 Mio, déduplique, compresse, chiffre ;
5. retrait du disque de l'appliance, suppression du snapshot.

Restauration : le moteur produit le descripteur OVF et un flux VMDK streamOptimized par disque, envoyé directement
dans le bail NFC de `ImportVApp` (aucun fichier intermédiaire).

## Conséquences

- L'appliance doit voir le datastore des VM protégées (même hôte, ou datastore partagé dans le cluster). Une VM sur
  un datastore local d'un autre hôte n'est pas sauvegardable en 0.1 (la session échoue avec un message explicite).
- Pas de transport NBD réseau en 0.1 : c'est la contrepartie de l'absence de VDDK.
- Option future : greffon nbdkit-vddk si l'utilisateur fournit lui-même VDDK.
