#!/usr/bin/env python3
"""Descripteur OVF de l'appliance kastel : 4 vCPU, 8 Gio, EFI, deux contrôleurs SCSI paravirtuels (le second reçoit
les disques des points lus par « hot-add » pendant les sauvegardes), deux cartes vmxnet3 (management ; réseau de
test isolé), propriétés de déploiement lues au premier démarrage par kastel.premier.
Usage : ovf.py --version <v> --vmdk <fichier> --capacite <octets> --sortie <fichier.ovf>"""
import argparse
import os
from xml.sax.saxutils import escape

PROPS = [  # clé, qualificatifs, mot de passe, libellé, description, catégorie
    ('kastel.hostname', 'MaxLen(253)', False, 'Nom d\'hôte',
     'Nom d\'hôte (FQDN conseillé) ; il figure aussi dans le certificat du serveur.', 'Réseau'),
    ('kastel.ip', 'MaxLen(43)', False, 'Adresse IPv4 / préfixe', 'Exemple : 198.51.100.20/24. Vide : DHCP.',
     'Réseau'),
    ('kastel.gateway', 'MaxLen(39)', False, 'Passerelle', 'Passerelle par défaut (adresse statique).', 'Réseau'),
    ('kastel.dns', 'MaxLen(255)', False, 'Serveurs DNS', 'Adresses séparées par des virgules.', 'Réseau'),
    ('kastel.domain', 'MaxLen(253)', False, 'Domaine de recherche', 'Domaine DNS de recherche.', 'Réseau'),
    ('kastel.ntp', 'MaxLen(255)', False, 'Serveurs NTP', 'Noms ou adresses séparés par des virgules.', 'Réseau'),
    ('kastel.enroll_code', 'MaxLen(64)', True, 'Code d\'enrôlement (facultatif)',
     'Code demandé par l\'assistant de premier démarrage (création du compte administrateur). Vide : un code est '
     'tiré au hasard et affiché sur la console de la VM.', 'Appliance'),
    ('kastel.ssh_key', 'MaxLen(2000)', False, 'Clé SSH de maintenance (facultatif)',
     'Clé publique autorisée pour root (SSH par clé uniquement). Vide : SSH fermé.', 'Appliance'),
]


def ovf(v: str, vmdk: str, taille: int, cap: int) -> str:
    props, cat = [], None
    for cle, qual, mdp, lib, desc, c in PROPS:
        if c != cat:
            props.append(f'      <Category>{escape(c)}</Category>')
            cat = c
        q = f' ovf:qualifiers="{qual}"' if qual else ''
        pw = ' ovf:password="true"' if mdp else ''
        props.append(f'      <Property ovf:key="{cle}" ovf:type="string" ovf:userConfigurable="true" ovf:value=""{q}{pw}>\n'
                     f'        <Label>{escape(lib)}</Label>\n        <Description>{escape(desc)}</Description>\n'
                     '      </Property>')
    p = '\n'.join(props)
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<Envelope xmlns="http://schemas.dmtf.org/ovf/envelope/1" xmlns:ovf="http://schemas.dmtf.org/ovf/envelope/1"
 xmlns:rasd="http://schemas.dmtf.org/wbem/wscim/1/cim-schema/2/CIM_ResourceAllocationSettingData"
 xmlns:vssd="http://schemas.dmtf.org/wbem/wscim/1/cim-schema/2/CIM_VirtualSystemSettingData"
 xmlns:vmw="http://www.vmware.com/schema/ovf" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <References><File ovf:id="disque1" ovf:href="{os.path.basename(vmdk)}" ovf:size="{taille}"/></References>
  <DiskSection><Info>Disque virtuel</Info>
    <Disk ovf:diskId="vmdisk1" ovf:fileRef="disque1" ovf:capacity="{cap}" ovf:capacityAllocationUnits="byte"
     ovf:format="http://www.vmware.com/interfaces/specifications/vmdk.html#streamOptimized"/>
  </DiskSection>
  <NetworkSection><Info>Réseaux</Info>
    <Network ovf:name="VM Network"><Description>Réseau d'administration (vCenter, hôtes ESXi, dépôts, navigateurs)</Description></Network>
    <Network ovf:name="Test isolé"><Description>Groupe de ports isolé (sans uplink) des tests de restaurabilité</Description></Network>
  </NetworkSection>
  <VirtualSystem ovf:id="kastel">
    <Info>kastel {v}</Info>
    <Name>kastel</Name>
    <ProductSection ovf:required="false">
      <Info>Propriétés de déploiement</Info>
      <Product>kastel</Product>
      <Vendor>kastel</Vendor>
      <Version>{v}</Version>
      <FullVersion>{v}</FullVersion>
      <ProductUrl>https://github.com/gregoryrochevirt/kastel</ProductUrl>
{p}
    </ProductSection>
    <AnnotationSection ovf:required="false"><Info>Description</Info>
      <Annotation>kastel {v} : sauvegarde et restauration de VM vSphere. Administration : https://&lt;adresse&gt;/</Annotation>
    </AnnotationSection>
    <OperatingSystemSection ovf:id="96" ovf:version="11" vmw:osType="debian11_64Guest"><Info>Debian 13 (type invité Debian 11 64 bits, compatible vmx-19)</Info></OperatingSystemSection>
    <VirtualHardwareSection ovf:transport="com.vmware.guestInfo"><Info>Matériel virtuel</Info>
      <System><vssd:ElementName>Virtual Hardware Family</vssd:ElementName><vssd:InstanceID>0</vssd:InstanceID>
        <vssd:VirtualSystemIdentifier>kastel</vssd:VirtualSystemIdentifier><vssd:VirtualSystemType>vmx-19</vssd:VirtualSystemType></System>
      <Item><rasd:AllocationUnits>hertz * 10^6</rasd:AllocationUnits><rasd:Description>Processeurs virtuels</rasd:Description>
        <rasd:ElementName>4 processeurs virtuels</rasd:ElementName><rasd:InstanceID>1</rasd:InstanceID>
        <rasd:ResourceType>3</rasd:ResourceType><rasd:VirtualQuantity>4</rasd:VirtualQuantity></Item>
      <Item><rasd:AllocationUnits>byte * 2^20</rasd:AllocationUnits><rasd:Description>Mémoire</rasd:Description>
        <rasd:ElementName>8192 Mo de mémoire</rasd:ElementName><rasd:InstanceID>2</rasd:InstanceID>
        <rasd:ResourceType>4</rasd:ResourceType><rasd:VirtualQuantity>8192</rasd:VirtualQuantity></Item>
      <Item><rasd:Address>0</rasd:Address><rasd:ElementName>SCSI 0</rasd:ElementName><rasd:InstanceID>3</rasd:InstanceID>
        <rasd:ResourceSubType>VirtualSCSI</rasd:ResourceSubType><rasd:ResourceType>6</rasd:ResourceType></Item>
      <Item><rasd:Address>1</rasd:Address><rasd:ElementName>SCSI 1 (lecture des points)</rasd:ElementName><rasd:InstanceID>6</rasd:InstanceID>
        <rasd:ResourceSubType>VirtualSCSI</rasd:ResourceSubType><rasd:ResourceType>6</rasd:ResourceType></Item>
      <Item><rasd:AddressOnParent>0</rasd:AddressOnParent><rasd:ElementName>Disque 1</rasd:ElementName>
        <rasd:HostResource>ovf:/disk/vmdisk1</rasd:HostResource><rasd:InstanceID>4</rasd:InstanceID>
        <rasd:Parent>3</rasd:Parent><rasd:ResourceType>17</rasd:ResourceType></Item>
      <Item><rasd:AddressOnParent>7</rasd:AddressOnParent><rasd:AutomaticAllocation>true</rasd:AutomaticAllocation>
        <rasd:Connection>VM Network</rasd:Connection><rasd:ElementName>Carte réseau 1 (management)</rasd:ElementName>
        <rasd:InstanceID>5</rasd:InstanceID><rasd:ResourceSubType>VmxNet3</rasd:ResourceSubType>
        <rasd:ResourceType>10</rasd:ResourceType></Item>
      <Item><rasd:AddressOnParent>8</rasd:AddressOnParent><rasd:AutomaticAllocation>true</rasd:AutomaticAllocation>
        <rasd:Connection>Test isolé</rasd:Connection><rasd:ElementName>Carte réseau 2 (test isolé)</rasd:ElementName>
        <rasd:InstanceID>7</rasd:InstanceID><rasd:ResourceSubType>VmxNet3</rasd:ResourceSubType>
        <rasd:ResourceType>10</rasd:ResourceType></Item>
      <vmw:Config ovf:required="false" vmw:key="firmware" vmw:value="efi"/>
      <vmw:Config ovf:required="false" vmw:key="bootOptions.efiSecureBootEnabled" vmw:value="false"/>
      <vmw:ExtraConfig ovf:required="false" vmw:key="disk.EnableUUID" vmw:value="TRUE"/>
    </VirtualHardwareSection>
  </VirtualSystem>
</Envelope>
'''


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--version', required=True)
    ap.add_argument('--vmdk', required=True)
    ap.add_argument('--capacite', type=int, required=True)
    ap.add_argument('--sortie', required=True)
    a = ap.parse_args()
    with open(a.sortie, 'w', encoding='utf-8') as f:
        f.write(ovf(a.version, a.vmdk, os.path.getsize(a.vmdk), a.capacite))
