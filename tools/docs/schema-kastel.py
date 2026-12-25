#!/usr/bin/env python3
"""Génère les schémas de kastel : docs/images/kastel-<schéma>-<langue>.svg et la page docs/architecture.html.

Trois schémas, en français et en anglais :
  architecture : l'appliance (interface et API, contrôleur Python, base SQLite, moteur Rust, montage FUSE,
                 rattachement à chaud) et ce qui l'entoure (vCenter / ESXi, dépôt kstore NFS, navigateur) ;
  flux         : sauvegarde → dépôt → test de restaurabilité → restauration (VM, fichiers, outil autonome) ;
  reseau       : réseau de management, carte de test sur un groupe de ports sans uplink, ports utilisés.

Chaque SVG est autonome : il porte sa feuille de style, avec les deux thèmes (clair, sombre) choisis par
prefers-color-scheme ; la page HTML force un thème par data-theme. Le SVG est dessiné à l'échelle 1:1 (largeur =
viewBox) : les tailles de police écrites ici sont les tailles réelles, 12 px au moins. Les textes qui portent une
valeur du lab ont un attribut data-k : l'interface y écrit les valeurs réelles (schéma vivant).

Usage : python3 tools/docs/schema-kastel.py
"""
from html import escape
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
IMAGES = RACINE / 'docs' / 'images'
PAGE = RACINE / 'docs' / 'architecture.html'
LOGO_FICHIER = RACINE / 'server' / 'kastel' / 'static' / 'logo.svg'
LANGUES = ('fr', 'en')

# ------------------------------------------------------------------------------------------------ thèmes
# Sombre : charte vSphere / NSX (fond ardoise, textes clairs, jamais de gris sur noir). Clair : charte Clarity claire.
SOMBRE = {
    'fond': '#1c2a33', 'cadre': '#22333d', 'cadre-bord': '#4c6170', 'boite': '#2b3a45', 'boite-bord': '#7d8f9b',
    'chassis': '#33444f', 'chassis-bord': '#93a4af', 'baie': '#1e2b33', 'baie-bord': '#6f808b', 'face': '#3d505c',
    'titre': '#eef1f3', 'texte': '#d3dce1', 'sous': '#b3c0c8', 'lien': '#8a9aa5', 'cable': '#5f7280',
    'cable-int': '#2a3740', 'on': '#49afd9', 'ok': '#6cbf3b', 'ko': '#f35e44', 'warn': '#e8922f', 'violet': '#b39cf0',
    'rose': '#f476c4', 'bloc1': '#49afd9', 'bloc2': '#6cbf3b', 'bloc3': '#b39cf0', 'bloc4': '#e8922f',
    'bulle': '#263a2a', 'bulle-bord': '#6cbf3b', 'zone': '#1f303a', 'puce': '#0e1a20', 'ombre': 'rgba(0,0,0,.35)',
}
CLAIR = {
    'fond': '#f5f7f9', 'cadre': '#ffffff', 'cadre-bord': '#9fb0bb', 'boite': '#ffffff', 'boite-bord': '#6f8592',
    'chassis': '#e3e9ed', 'chassis-bord': '#5d717e', 'baie': '#ffffff', 'baie-bord': '#7b8f9b', 'face': '#cfd8de',
    'titre': '#0f1d25', 'texte': '#22343f', 'sous': '#3c505c', 'lien': '#5d717e', 'cable': '#4f6573',
    'cable-int': '#d8e0e5', 'on': '#0072a3', 'ok': '#2e7d0b', 'ko': '#c92100', 'warn': '#b25e00', 'violet': '#6c4fc4',
    'rose': '#b8298a', 'bloc1': '#0079b8', 'bloc2': '#3c8500', 'bloc3': '#7a5dd1', 'bloc4': '#c26b00',
    'bulle': '#eaf6e1', 'bulle-bord': '#2e7d0b', 'zone': '#eef3f6', 'puce': '#ffffff', 'ombre': 'rgba(0,0,0,.12)',
}


def vars_css(t):
    return ' '.join(f'--{k}: {v};' for k, v in t.items())


CSS = """
svg.k { font-family: 'Metropolis', 'Inter', 'Segoe UI', Roboto, system-ui, sans-serif; }
.k .fond { fill: var(--fond); }
.k .cadre { fill: var(--cadre); stroke: var(--cadre-bord); stroke-width: 1.25; }
.k .cadre-t { fill: var(--on); font-size: 13px; font-weight: 600; letter-spacing: .6px; text-transform: uppercase; }
.k .boite { fill: var(--boite); stroke: var(--boite-bord); stroke-width: 1.2; }
.k .boite.on { stroke: var(--on); stroke-width: 1.6; }
.k .boite.ok { stroke: var(--ok); stroke-width: 1.6; }
.k .boite.violet { stroke: var(--violet); stroke-width: 1.6; }
.k .boite.warn { stroke: var(--warn); stroke-width: 1.6; }
.k .chassis { fill: var(--chassis); stroke: var(--chassis-bord); stroke-width: 1.2; }
.k .face { fill: var(--face); }
.k .baie { fill: var(--baie); stroke: var(--baie-bord); stroke-width: 1; }
.k .led-ok { fill: var(--ok); } .k .led-on { fill: var(--on); } .k .led-warn { fill: var(--warn); }
.k .grille { stroke: var(--baie-bord); stroke-width: 1; }
.k .zone { fill: var(--zone); stroke: var(--cadre-bord); stroke-width: 1; stroke-dasharray: 5 4; }
.k .bulle { fill: var(--bulle); stroke: var(--bulle-bord); stroke-width: 1.5; stroke-dasharray: 6 4; }
.k .titre { fill: var(--titre); font-size: 15px; font-weight: 600; }
.k .nom { fill: var(--titre); font-size: 13.5px; font-weight: 600; }
.k .txt { fill: var(--texte); font-size: 13px; }
.k .sous { fill: var(--sous); font-size: 12px; }
.k .mono { fill: var(--texte); font-size: 12px; font-family: 'Roboto Mono', 'DejaVu Sans Mono', Consolas, monospace; }
.k .val { fill: var(--on); font-size: 12.5px; font-weight: 600; }
.k .val.ok { fill: var(--ok); }
.k .num { fill: var(--puce); font-size: 13px; font-weight: 700; }
.k .pastille { fill: var(--on); }
.k .pastille.ok { fill: var(--ok); } .k .pastille.violet { fill: var(--violet); } .k .pastille.warn { fill: var(--warn); }
.k .cable { fill: none; stroke: var(--cable); stroke-width: 6; stroke-linecap: round; stroke-linejoin: round; }
.k .cable-int { fill: none; stroke: var(--cable-int); stroke-width: 2.5; stroke-linecap: round; stroke-linejoin: round; }
.k .cable.on { stroke: var(--on); } .k .cable.ok { stroke: var(--ok); } .k .cable.violet { stroke: var(--violet); }
.k .cable.rose { stroke: var(--rose); } .k .cable.warn { stroke: var(--warn); }
.k .fiche { fill: var(--chassis-bord); }
.k .l { fill: none; stroke: var(--lien); stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; }
.k .l.on { stroke: var(--on); stroke-width: 2; } .k .l.ok { stroke: var(--ok); stroke-width: 2; }
.k .l.violet { stroke: var(--violet); stroke-width: 2; } .k .l.warn { stroke: var(--warn); stroke-width: 2; }
.k .l.tir { stroke-dasharray: 6 5; }
.k .fl { fill: var(--lien); } .k .fl.on { fill: var(--on); } .k .fl.ok { fill: var(--ok); }
.k .fl.violet { fill: var(--violet); } .k .fl.warn { fill: var(--warn); }
.k .coupe { stroke: var(--ko); stroke-width: 3; stroke-linecap: round; }
.k .ko-t { fill: var(--ko); font-size: 12.5px; font-weight: 600; }
.k .bloc1 { fill: var(--bloc1); } .k .bloc2 { fill: var(--bloc2); } .k .bloc3 { fill: var(--bloc3); }
.k .bloc4 { fill: var(--bloc4); } .k .bloc0 { fill: none; stroke: var(--baie-bord); stroke-dasharray: 2 2; }
.k .et { paint-order: stroke; stroke: var(--fond); stroke-width: 6px; stroke-linejoin: round; }
"""


def style_svg():
    return (f'<style>svg.k {{ {vars_css(SOMBRE)} }}\n'
            f'@media (prefers-color-scheme: light) {{ svg.k {{ {vars_css(CLAIR)} }} }}\n'
            f':root[data-theme="dark"] svg.k {{ {vars_css(SOMBRE)} }}\n'
            f':root[data-theme="light"] svg.k {{ {vars_css(CLAIR)} }}\n{CSS}</style>')


# ------------------------------------------------------------------------------------------------ primitives
def t(x, y, s, cls='txt', ancre='start', k=None):
    dk = f' data-k="{k}"' if k else ''
    return f'<text class="{cls}" x="{x}" y="{y}" text-anchor="{ancre}"{dk}>{escape(s)}</text>'


def lignes(x, y, items, cls='txt', pas=18, ancre='start'):
    return ''.join(t(x, y + i * pas, s, cls, ancre) for i, s in enumerate(items))


def rect(x, y, w, h, cls='boite', rx=4):
    return f'<rect class="{cls}" x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}"/>'


def fleche(d, cls='', bout=None):
    """Trait avec pointe : bout = (x, y, direction) ; direction ∈ r, l, d, u."""
    s = f'<path class="l {cls}" d="{d}"/>'
    if bout:
        x, y, dr = bout
        p = {'r': f'{x},{y} {x - 10},{y - 5.5} {x - 10},{y + 5.5}', 'l': f'{x},{y} {x + 10},{y - 5.5} {x + 10},{y + 5.5}',
             'd': f'{x},{y} {x - 5.5},{y - 10} {x + 5.5},{y - 10}', 'u': f'{x},{y} {x - 5.5},{y + 10} {x + 5.5},{y + 10}'}[dr]
        s += f'<polygon class="fl {cls}" points="{p}"/>'
    return s


def cable(d, cls='', ends=()):
    """Câble réseau : gaine épaisse, fiches RJ45 aux extrémités données."""
    s = f'<path class="cable {cls}" d="{d}"/>'
    for (x, y, o) in ends:
        if o in ('h',):
            s += f'<rect class="fiche" x="{x - 8}" y="{y - 6}" width="16" height="12" rx="2"/>'
        else:
            s += f'<rect class="fiche" x="{x - 6}" y="{y - 8}" width="12" height="16" rx="2"/>'
    return s


def pastille(x, y, n, cls=''):
    return f'<circle class="pastille {cls}" cx="{x}" cy="{y}" r="12"/>' + t(x, y + 4.5, str(n), 'num', 'middle')


def serveur_rack(x, y, w, unites=2, baies=8, leds=('ok', 'on')):
    """Serveur en rack vu de face : châssis, baies de disques, voyants, grille d'aération."""
    h = 26 * unites
    s = [rect(x, y, w, h, 'chassis', 3)]
    bw = 22
    for i in range(baies):
        bx = x + 12 + i * (bw + 4)
        s.append(rect(bx, y + 6, bw, h - 12, 'baie', 1.5))
        s.append(f'<circle class="led-ok" cx="{bx + bw / 2}" cy="{y + h - 11}" r="1.8"/>')
    gx = x + 12 + baies * (bw + 4) + 8
    for i in range(int((x + w - 40 - gx) / 7)):
        s.append(f'<line class="grille" x1="{gx + i * 7}" y1="{y + 8}" x2="{gx + i * 7}" y2="{y + h - 8}"/>')
    for i, c in enumerate(leds):
        s.append(f'<circle class="led-{c}" cx="{x + w - 16}" cy="{y + 12 + i * 10}" r="3"/>')
    return ''.join(s)


def baie_stockage(x, y, w, rangees=3, colonnes=8):
    """Baie de stockage (kstore) : châssis à tiroirs de disques en grille, voyants d'activité."""
    h = rangees * 24 + 12
    s = [rect(x, y, w, h, 'chassis', 3)]
    cw = (w - 44) / colonnes
    for r in range(rangees):
        for c in range(colonnes):
            bx, by = x + 10 + c * cw, y + 6 + r * 24
            s.append(rect(bx + 1, by, cw - 3, 20, 'baie', 1.5))
            s.append(f'<line class="grille" x1="{bx + 5}" y1="{by + 10}" x2="{bx + cw - 12}" y2="{by + 10}"/>')
            s.append(f'<circle class="led-{"on" if (r + c) % 3 else "ok"}" cx="{bx + cw - 7}" cy="{by + 10}" r="1.8"/>')
    s.append(f'<circle class="led-ok" cx="{x + w - 16}" cy="{y + 14}" r="3"/>')
    s.append(f'<circle class="led-on" cx="{x + w - 16}" cy="{y + 26}" r="3"/>')
    return ''.join(s)


def commutateur(x, y, w, ports=16):
    s = [rect(x, y, w, 30, 'chassis', 3)]
    pw = (w - 40) / ports
    for i in range(ports):
        px = x + 10 + i * pw
        s.append(rect(px + 1, y + 8, pw - 4, 14, 'baie', 1))
        s.append(f'<circle class="led-{"ok" if i % 4 else "on"}" cx="{px + pw / 2 - 1}" cy="{y + 5}" r="1.4"/>')
    s.append(f'<circle class="led-ok" cx="{x + w - 14}" cy="{y + 15}" r="3"/>')
    return ''.join(s)


def disque_cyl(x, y, w=46, h=56, cls='baie'):
    rx, ry = w / 2, 7
    return (f'<path class="{cls}" d="M{x},{y + ry} v{h - 2 * ry} a{rx},{ry} 0 0 0 {w},0 v{-(h - 2 * ry)}"/>'
            f'<ellipse class="{cls}" cx="{x + rx}" cy="{y + ry}" rx="{rx}" ry="{ry}"/>'
            f'<path class="grille" fill="none" d="M{x},{y + h / 2} a{rx},{ry} 0 0 0 {w},0"/>')


def ecran(x, y, w, h):
    """Poste d'administration : écran et pied."""
    return (rect(x, y, w, h, 'chassis', 4) + rect(x + 6, y + 6, w - 12, h - 16, 'baie', 2) +
            f'<rect class="face" x="{x + w / 2 - 10}" y="{y + h}" width="20" height="10"/>'
            f'<rect class="chassis" x="{x + w / 2 - 34}" y="{y + h + 10}" width="68" height="6" rx="3"/>')


def vm_icone(x, y, w=88, h=58, cls='boite'):
    """VM : fenêtre avec barre de titre et lignes de contenu."""
    return (rect(x, y, w, h, cls, 4) + f'<line class="grille" x1="{x}" y1="{y + 14}" x2="{x + w}" y2="{y + 14}"/>'
            f'<circle class="led-ok" cx="{x + 9}" cy="{y + 7}" r="2.5"/><circle class="led-on" cx="{x + 18}" cy="{y + 7}" r="2.5"/>'
            f'<rect class="face" x="{x + 10}" y="{y + 24}" width="{w * .6}" height="6" rx="2"/>'
            f'<rect class="face" x="{x + 10}" y="{y + 36}" width="{w * .45}" height="6" rx="2"/>')


def blocs(x, y, motif, taille=16, pas=20, par_ligne=8):
    s = []
    for i, c in enumerate(motif):
        bx, by = x + (i % par_ligne) * pas, y + (i // par_ligne) * pas
        s.append(f'<rect class="bloc{c}" x="{bx}" y="{by}" width="{taille}" height="{taille}" rx="2.5"/>')
    return ''.join(s)


def svg(nom, w, h, corps, titre):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" class="k k-{nom}" width="{w}" height="{h}" '
            f'viewBox="0 0 {w} {h}" role="img" aria-label="{escape(titre)}">{style_svg()}'
            f'<rect class="fond" x="0" y="0" width="{w}" height="{h}"/>{corps}</svg>')


# ------------------------------------------------------------------------------------------------ textes
TX = {
    'archi': ('Architecture de l\'appliance kastel', 'kastel appliance architecture'),
    'appliance': ('Appliance kastel — VM Debian 13', 'kastel appliance — Debian 13 VM'),
    'web': ('Interface web et API', 'Web interface and API'),
    'web1': ('HTTPS 443 · FR / EN · clair / sombre', 'HTTPS 443 · FR / EN · light / dark'),
    'web2': ('OIDC, comptes locaux + TOTP', 'OIDC, local accounts + TOTP'),
    'web3': ('plugin du vSphere Client', 'vSphere Client plugin'),
    'ctrl': ('Contrôleur (Python)', 'Controller (Python)'),
    'ctrl1': ('sessions et planificateur', 'sessions and scheduler'),
    'ctrl2': ('SLA, étiquettes vCenter', 'SLAs, vCenter tags'),
    'ctrl3': ('tests de restaurabilité', 'recoverability tests'),
    'ctrl4': ('RBAC 3 rôles, audit chaîné', '3-role RBAC, chained audit'),
    'base': ('Base SQLite', 'SQLite database'),
    'base1': ('catalogue des points', 'restore point catalog'),
    'base2': ('index de fichiers (FTS5)', 'file index (FTS5)'),
    'base3': ('journal d\'audit, secrets chiffrés', 'audit log, encrypted secrets'),
    'moteur': ('Moteur de données (Rust)', 'Data engine (Rust)'),
    'moteur1': ('blocs de 1 Mio adressés par contenu', '1 MiB content-addressed chunks'),
    'moteur2': ('BLAKE3 · zstd · XChaCha20-Poly1305', 'BLAKE3 · zstd · XChaCha20-Poly1305'),
    'moteur3': ('déduplication, incrémental permanent', 'deduplication, forever incremental'),
    'fuse': ('Montage d\'un point (FUSE)', 'Restore point mount (FUSE)'),
    'fuse1': ('disques du point en lecture seule', 'point disks, read-only'),
    'fuse2': ('loop → LVM → ext4 / XFS / NTFS', 'loop → LVM → ext4 / XFS / NTFS'),
    'hot': ('Rattachement à chaud', 'Hot-add'),
    'hot1': ('disque gelé du snapshot', 'frozen snapshot disk'),
    'hot2': ('PVSCSI bus 1, non persistant', 'PVSCSI bus 1, non-persistent'),
    'vc': ('vCenter', 'vCenter'),
    'vc1': ('inventaire, snapshots, CBT', 'inventory, snapshots, CBT'),
    'vc2': ('import OVF (NFC), étiquettes', 'OVF import (NFC), tags'),
    'esxi': ('Hôtes ESXi', 'ESXi hosts'),
    'esxi1': ('VM protégées et leurs disques', 'protected VMs and their disks'),
    'depot': ('Dépôt kstore (NFS, ZFS)', 'kstore repository (NFS, ZFS)'),
    'depot1': ('format ouvert, documenté', 'open, documented format'),
    'depot2': ('lisible par l\'outil autonome', 'readable by the standalone tool'),
    'admin': ('Administrateur', 'Administrator'),
    'admin1': ('navigateur ou vSphere Client', 'browser or vSphere Client'),
    'lecture': ('lecture des blocs modifiés', 'changed blocks read'),
    'ecriture': ('blocs chiffrés', 'encrypted chunks'),
    'api': ('API vSphere', 'vSphere API'),
    'nfs': ('NFS', 'NFS'),
    'test': ('Carte de test → groupe de ports isolé', 'Test NIC → isolated port group'),
    # flux
    'flux': ('Le cycle d\'un point de restauration', 'The life of a restore point'),
    'e1': ('Sauvegarde', 'Backup'),
    'e1a': ('snapshot avec VMware Tools', 'snapshot with VMware Tools'),
    'e1b': ('CBT : zones modifiées', 'CBT: changed areas'),
    'e1c': ('disque gelé rattaché à chaud', 'frozen disk hot-added'),
    'e1d': ('lecture des seuls blocs changés', 'only changed blocks read'),
    'e2': ('Dépôt', 'Repository'),
    'e2a': ('blocs de 1 Mio, BLAKE3', '1 MiB chunks, BLAKE3'),
    'e2b': ('déjà présent : jamais réécrit', 'already stored: never rewritten'),
    'e2c': ('compressé zstd, chiffré', 'zstd-compressed, encrypted'),
    'e2d': ('point = manifeste chiffré', 'point = encrypted manifest'),
    'e3': ('Test de restaurabilité', 'Recoverability test'),
    'e3a': ('VM restaurée sur le réseau isolé', 'VM restored on isolated network'),
    'e3b': ('démarrage, VMware Tools au vert', 'boot, VMware Tools running'),
    'e3c': ('réponse au ping', 'answers ping'),
    'e3d': ('point « vérifié » : RPO prouvé', 'point "verified": proven RPO'),
    'e4': ('Restauration', 'Restore'),
    'e4a': ('VM complète (import OVF)', 'full VM (OVF import)'),
    'e4b': ('fichiers : navigation, recherche', 'files: browse, search'),
    'e4c': ('vers l\'origine (VMware Tools)', 'to origin (VMware Tools)'),
    'e4d': ('ou zip / tar, droits conservés', 'or zip / tar, permissions kept'),
    'nouveaux': ('nouveaux blocs', 'new chunks'),
    'dedup': ('déjà dans le dépôt', 'already in repository'),
    'nul': ('bloc nul : non stocké', 'zero block: not stored'),
    'vm': ('VM protégée', 'Protected VM'),
    'iso': ('réseau isolé, jetable', 'isolated, disposable network'),
    'auto': ('Outil de restauration autonome', 'Standalone restore tool'),
    'auto1': ('kastel export-ovf : lit le dépôt sans l\'appliance', 'kastel export-ovf: reads the repository without the appliance'),
    'sla': ('selon le SLA : fréquence, rétention, test tous les N jours', 'driven by the SLA: frequency, retention, test every N days'),
    # réseau
    'reseau': ('Réseau', 'Network'),
    'mgmt': ('Réseau de management', 'Management network'),
    'mgmt1': ('groupe de ports de l\'appliance', 'appliance port group'),
    'isole': ('Groupe de ports isolé', 'Isolated port group'),
    'isole1': ('vSwitch sans uplink', 'vSwitch without uplink'),
    'isole2': ('les VM de test ne sortent jamais', 'test VMs never get out'),
    'nic1': ('carte 1 (management)', 'NIC 1 (management)'),
    'nic2': ('carte 2 (test)', 'NIC 2 (test)'),
    'nic2a': ('sans adresse hors test', 'no address outside tests'),
    'nic2b': ('pendant un test : adresse de la', 'during a test: takes the address'),
    'nic2c': ('passerelle d\'origine de la VM', 'of the VM original gateway'),
    'switch': ('Commutateur physique', 'Physical switch'),
    'uplink': ('pas d\'uplink', 'no uplink'),
    'vmtest': ('VM de test', 'Test VM'),
    'vmtest1': ('détruite après le test', 'destroyed after the test'),
    'hote': ('Hôte ESXi', 'ESXi host'),
    'ports': ('Ports', 'Ports'),
    'p443': ('443 HTTPS : interface, API, plugin', '443 HTTPS: interface, API, plugin'),
    'p443v': ('443 : API vSphere et NFC (vCenter, ESXi)', '443: vSphere API and NFC (vCenter, ESXi)'),
    'p2049': ('2049 : NFS vers le dépôt', '2049: NFS to the repository'),
    'p53': ('53, 123 UDP : DNS, NTP', '53, 123 UDP: DNS, NTP'),
    'ping': ('ping (ICMP / ICMPv6)', 'ping (ICMP / ICMPv6)'),
    'vcenter_plugin': ('charge le plugin', 'loads the plugin'),
}


def T(cle, lg):
    return TX[cle][0 if lg == 'fr' else 1]


# ------------------------------------------------------------------------------------------------ 1. architecture
def schema_architecture(lg):
    W, H = 1240, 700
    s = []
    # cadre de l'appliance
    ax, ay, aw, ah = 330, 90, 620, 500
    s.append(rect(ax, ay, aw, ah, 'cadre', 6))
    s.append(t(ax + 20, ay + 30, T('appliance', lg), 'cadre-t'))
    s.append(t(ax + aw - 20, ay + 30, 'kastel-01a · 192.0.2.30', 'mono', 'end', k='appliance'))

    def comp(x, y, w, h, cls, n, cle, items, pcls=''):
        g = [rect(x, y, w, h, f'boite {cls}', 5), pastille(x + 22, y + 24, n, pcls), t(x + 42, y + 29, T(cle, lg), 'nom')]
        g.append(lignes(x + 18, y + 54, [T(i, lg) for i in items], 'txt', 19))
        return ''.join(g)
    # interface (haut), contrôleur et base (milieu), moteur, fuse, hot-add (bas)
    s.append(comp(ax + 20, ay + 50, aw - 40, 90, 'on', 1, 'web', ('web1', 'web2')))
    s.append(t(ax + aw - 40, ay + 79, T('web3', lg), 'sous', 'end'))
    s.append(comp(ax + 20, ay + 160, 300, 128, 'on', 2, 'ctrl', ('ctrl1', 'ctrl2', 'ctrl3', 'ctrl4')))
    # base SQLite : cylindre
    bx, by = ax + 340, ay + 160
    s.append(rect(bx, by, aw - 360, 128, 'boite', 5))
    s.append(disque_cyl(bx + 14, by + 16, 40, 52))
    s.append(t(bx + 66, by + 29, T('base', lg), 'nom'))
    s.append(lignes(bx + 66, by + 54, [T('base1', lg), T('base2', lg), T('base3', lg)], 'txt', 19))
    s.append(comp(ax + 20, ay + 308, 300, 112, 'ok', 3, 'moteur', ('moteur1', 'moteur2', 'moteur3'), 'ok'))
    s.append(comp(ax + 340, ay + 308, aw - 360, 112, 'violet', 4, 'fuse', ('fuse1', 'fuse2'), 'violet'))
    s.append(comp(ax + 20, ay + 436, aw - 40, 50, 'warn', 5, 'hot', (), 'warn'))
    s.append(t(ax + 250, ay + 465, T('hot1', lg) + ' · ' + T('hot2', lg), 'txt'))
    # liaisons internes
    s.append(fleche(f'M{ax + 170},{ay + 140} V{ay + 158}', 'on', (ax + 170, ay + 158, 'd')))
    s.append(fleche(f'M{ax + 320},{ay + 224} H{bx - 2}', '', (bx - 2, ay + 224, 'r')))
    s.append(fleche(f'M{ax + 170},{ay + 288} V{ay + 306}', 'ok', (ax + 170, ay + 306, 'd')))
    s.append(fleche(f'M{ax + 170},{ay + 434} V{ay + 422}', 'warn', (ax + 170, ay + 422, 'u')))

    # gauche : vCenter + ESXi
    lx = 30
    s.append(serveur_rack(lx, 110, 250, 2, 6))
    s.append(t(lx, 186, T('vc', lg), 'titre'))
    s.append(t(lx, 206, '192.0.2.10', 'mono', k='vcenter'))
    s.append(lignes(lx, 226, [T('vc1', lg), T('vc2', lg)], 'sous', 17))
    for i in range(3):
        s.append(serveur_rack(lx, 300 + i * 60, 250, 2, 6))
    s.append(t(lx, 496, T('esxi', lg), 'titre'))
    s.append(t(lx, 516, T('esxi1', lg), 'sous'))
    # câbles gauche → appliance
    s.append(cable(f'M280,136 H305 V{ay + 224} H{ax - 2}', 'on', ((ax - 2, ay + 224, 'h'),)))
    s.append(t(296, 278, T('api', lg), 'sous', 'end'))
    s.append(cable(f'M280,386 H300 V{ay + 461} H{ax - 2}', 'warn', ((ax - 2, ay + 461, 'h'),)))
    s.append(t(296, 600, T('lecture', lg), 'sous', 'middle'))

    # droite : dépôt kstore
    rx = 985
    s.append(baie_stockage(rx, 370, 230, 3, 7))
    s.append(t(rx, 476, T('depot', lg), 'titre'))
    s.append(t(rx, 496, '192.0.2.40:/srv/kstore/depot', 'mono', k='depot'))
    s.append(lignes(rx, 516, [T('depot1', lg), T('depot2', lg)], 'sous', 17))
    s.append(cable(f'M{ax + aw + 2},{ay + 364} H{ax + aw + 18} V412 H{rx}', 'ok', ((ax + aw + 2, ay + 364, 'h'),)))
    s.append(t(rx, 356, T('ecriture', lg) + ' · NFS 2049', 'sous'))
    # droite haut : administrateur
    s.append(ecran(rx + 45, 100, 140, 86))
    s.append(t(rx + 115, 230, T('admin', lg), 'titre', 'middle'))
    s.append(t(rx + 115, 250, T('admin1', lg), 'sous', 'middle'))
    s.append(cable(f'M{rx + 45},143 H{ax + aw + 2}', 'on', ((ax + aw + 2, 143, 'h'),)))
    s.append(t(ax + aw + 14, 166, 'HTTPS 443', 'sous'))
    # bas : carte de test
    s.append(cable(f'M{ax + aw / 2},{ay + ah + 2} V636', 'violet', ((ax + aw / 2, ay + ah + 2, 'v'),)))
    s.append(rect(ax + aw / 2 - 190, 636, 380, 44, 'boite violet', 5))
    s.append(t(ax + aw / 2, 664, T('test', lg) + ' (kastel-test-isole)', 'txt', 'middle', k='reseau-test'))
    s.insert(0, t(30, 50, T('archi', lg), 'titre'))
    return svg('architecture', W, H, ''.join(s), T('archi', lg))


# ------------------------------------------------------------------------------------------------ 2. flux
def schema_flux(lg):
    W, H = 1240, 660
    s = [t(30, 50, T('flux', lg), 'titre'), t(30, 74, T('sla', lg), 'sous')]
    cw, ch, cy, gap = 278, 420, 100, 26
    xs = [30 + i * (cw + gap) for i in range(4)]
    cls = ('on', 'ok', 'warn', 'violet')
    for i, (x, c, e) in enumerate(zip(xs, cls, ('e1', 'e2', 'e3', 'e4'))):
        s.append(rect(x, cy, cw, ch, f'boite {c}', 6))
        s.append(pastille(x + 26, cy + 28, i + 1, c if c != 'on' else ''))
        s.append(t(x + 48, cy + 33, T(e, lg), 'titre'))
        s.append(lignes(x + 20, cy + 300, [T(e + k, lg) for k in 'abcd'], 'txt', 21))
        if i < 3:
            xa = x + cw + 2
            s.append(fleche(f'M{xa},{cy + 150} H{xa + gap - 4}', c, (xa + gap - 2, cy + 150, 'r')))
    # 1 : VM + disque + snapshot + zones modifiées
    x = xs[0]
    s.append(vm_icone(x + 20, cy + 60, 96, 62))
    s.append(t(x + 68, cy + 140, T('vm', lg), 'sous', 'middle'))
    s.append(t(x + 68, cy + 158, 'srv-erp-01', 'mono', 'middle', k='vm'))
    s.append(disque_cyl(x + 160, cy + 58, 54, 66))
    s.append(f'<rect class="bloc1" x="{x + 168}" y="{cy + 84}" width="12" height="9" rx="2"/>'
             f'<rect class="bloc1" x="{x + 192}" y="{cy + 98}" width="14" height="9" rx="2"/>')
    s.append(t(x + 187, cy + 146, 'CBT', 'val', 'middle'))
    s.append(blocs(x + 26, cy + 190, '00100010' + '01000100', 18, 24, 8))
    s.append(t(x + 26, cy + 252, T('lecture', lg), 'sous'))
    # 2 : blocs nouveaux, dédupliqués, nul
    x = xs[1]
    s.append(baie_stockage(x + 20, cy + 60, cw - 40, 2, 7))
    s.append(blocs(x + 26, cy + 136, '1212121' + '3434341', 18, 24, 7))
    s.append(f'<rect class="bloc0" x="{x + 26 + 7 * 24}" y="{cy + 136}" width="18" height="18" rx="2.5"/>')
    s.append(f'<rect class="bloc1" x="{x + 26}" y="{cy + 196}" width="14" height="14" rx="2"/>' + t(x + 48, cy + 208, T('nouveaux', lg), 'sous'))
    s.append(f'<rect class="bloc3" x="{x + 26}" y="{cy + 218}" width="14" height="14" rx="2"/>' + t(x + 48, cy + 230, T('dedup', lg), 'sous'))
    s.append(f'<rect class="bloc0" x="{x + 26}" y="{cy + 240}" width="14" height="14" rx="2"/>' + t(x + 48, cy + 252, T('nul', lg), 'sous'))
    # 3 : VM de test dans une bulle isolée
    x = xs[2]
    s.append(f'<rect class="bulle" x="{x + 18}" y="{cy + 56}" width="{cw - 36}" height="150" rx="18"/>')
    s.append(vm_icone(x + 40, cy + 80, 96, 62, 'boite ok'))
    s.append(t(x + 88, cy + 162, 'VMware Tools', 'val ok', 'middle'))
    s.append(t(x + 88, cy + 180, 'ping 192.0.2.81', 'mono', 'middle', k='ping'))
    s.append(f'<circle class="pastille ok" cx="{x + 210}" cy="{cy + 110}" r="26"/>'
             f'<path d="M{x + 197},{cy + 110} l9,9 l17,-19" fill="none" stroke="var(--puce)" stroke-width="4" '
             f'stroke-linecap="round" stroke-linejoin="round"/>')
    s.append(t(x + 30, cy + 228, T('iso', lg), 'sous'))
    s.append(t(x + 30, cy + 246, 'kastel-test-isole', 'mono', k='reseau-test'))
    # 4 : VM restaurée + dossier/fichiers
    x = xs[3]
    s.append(vm_icone(x + 20, cy + 60, 96, 62, 'boite violet'))
    s.append(t(x + 68, cy + 140, 'OVF · NFC', 'sous', 'middle'))
    fx, fy = x + 150, cy + 62
    s.append(f'<path class="chassis" d="M{fx},{fy + 8} h30 l8,8 h68 v58 h-106 z"/>')
    for i in range(3):
        s.append(f'<rect class="baie" x="{fx + 12 + i * 30}" y="{fy + 28}" width="22" height="30" rx="2"/>'
                 f'<line class="grille" x1="{fx + 16 + i * 30}" y1="{fy + 38}" x2="{fx + 30 + i * 30}" y2="{fy + 38}"/>'
                 f'<line class="grille" x1="{fx + 16 + i * 30}" y1="{fy + 46}" x2="{fx + 28 + i * 30}" y2="{fy + 46}"/>')
    s.append(t(fx + 53, cy + 158, 'NTFS · ext4 · XFS · LVM', 'sous', 'middle'))
    s.append(t(x + 20, cy + 200, '.zip · .tar.gz', 'mono'))
    s.append(t(x + 20, cy + 222, '/etc/fstab · C:\\Windows', 'mono'))
    # outil autonome
    oy = cy + ch + 30
    s.append(rect(30, oy, W - 60, 76, 'zone', 6))
    s.append(serveur_rack(50, oy + 12, 170, 2, 4, ('on',)))
    s.append(t(240, oy + 32, T('auto', lg), 'nom'))
    s.append(t(240, oy + 54, T('auto1', lg), 'txt'))
    s.append(t(W - 50, oy + 44, 'kastel restore-disk · mount · check', 'mono', 'end'))
    s.append(fleche(f'M{xs[1] + cw / 2},{cy + ch + 2} V{oy - 2}', 'ok tir', (xs[1] + cw / 2, oy - 2, 'd')))
    return svg('flux', W, H, ''.join(s), T('flux', lg))


# ------------------------------------------------------------------------------------------------ 3. réseau
def schema_reseau(lg):
    W, H = 1240, 720
    s = [t(30, 50, T('reseau', lg), 'titre')]
    # commutateur physique en haut
    s.append(commutateur(330, 80, 580, 24))
    s.append(t(620, 132, T('switch', lg) + ' — ' + T('mgmt', lg), 'nom', 'middle'))
    s.append(t(620, 152, '192.0.2.0/24 · passerelle 192.0.2.254' if lg == 'fr' else '192.0.2.0/24 · gateway 192.0.2.254',
               'mono', 'middle', k='mgmt'))
    # administrateur, vCenter, kstore reliés au switch
    s.append(ecran(40, 70, 130, 80))
    s.append(t(105, 186, T('admin', lg), 'nom', 'middle'))
    s.append(cable('M170,100 H330', 'on', ((330, 100, 'h'),)))
    s.append(serveur_rack(960, 70, 240, 2, 6))
    s.append(t(960, 146, 'vCenter · 192.0.2.10', 'nom', k='vcenter'))
    s.append(cable('M910,96 H960', 'on'))
    s.append(baie_stockage(960, 176, 240, 2, 8))
    s.append(t(960, 256, T('depot', lg), 'nom'))
    s.append(t(960, 274, '192.0.2.40 · NFS 2049', 'mono', k='depot'))
    s.append(cable('M890,110 V140 H935 V210 H960', 'ok'))
    # hôte ESXi : grand cadre
    hx, hy, hw, hh = 40, 300, 860, 380
    s.append(rect(hx, hy, hw, hh, 'cadre', 6))
    s.append(t(hx + 20, hy + 30, T('hote', lg) + ' · 192.0.2.21', 'cadre-t', k='esxi'))
    # uplink : vmnic vers switch
    s.append(cable(f'M{hx + 200},{hy} V170 H400 V110', 'on', ((hx + 200, hy, 'v'),)))
    s.append(t(hx + 212, hy - 12, 'vmnic0', 'mono'))
    # vSwitch0 / VM Network
    vx, vy, vw = hx + 30, hy + 60, 360
    s.append(rect(vx, vy, vw, 50, 'boite on', 5))
    s.append(t(vx + 16, vy + 22, 'vSwitch0 — VM Network', 'nom'))
    s.append(t(vx + 16, vy + 40, T('mgmt1', lg), 'sous'))
    s.append(f'<line class="l on" x1="{hx + 200}" y1="{hy + 2}" x2="{hx + 200}" y2="{vy}"/>')
    # vSwitch isolé
    ix, iy, iw = hx + 460, hy + 60, 370
    s.append(rect(ix, iy, iw, 50, 'boite violet', 5))
    s.append(t(ix + 16, iy + 22, T('isole', lg) + ' — kastel-test-isole', 'nom', k='reseau-test'))
    s.append(t(ix + 16, iy + 40, T('isole1', lg), 'sous'))
    # pas d'uplink : trait coupé
    ux = ix + iw - 60
    s.append(f'<path class="l tir" d="M{ux},{iy} V{hy}"/>')   # jusqu'au bord de l'hôte : aucune carte physique
    s.append(f'<line class="coupe" x1="{ux - 10}" y1="{hy + 18}" x2="{ux + 10}" y2="{hy + 38}"/>'
             f'<line class="coupe" x1="{ux + 10}" y1="{hy + 18}" x2="{ux - 10}" y2="{hy + 38}"/>')
    s.append(t(ux - 18, hy + 33, T('uplink', lg), 'ko-t', 'end'))
    # appliance : VM avec deux cartes
    ax, ay, aw, ah = hx + 250, hy + 170, 340, 110
    s.append(rect(ax, ay, aw, ah, 'boite on', 6))
    s.append(t(ax + aw / 2, ay + 30, 'kastel-01a', 'titre', 'middle', k='appliance'))
    s.append(t(ax + aw / 2, ay + 52, 'Debian 13 · 4 vCPU · 8 Gio', 'sous', 'middle'))
    # carte 1
    n1x, n2x = ax + 70, ax + aw - 70
    s.append(rect(n1x - 46, ay + ah - 34, 92, 26, 'chassis', 3))
    s.append(t(n1x, ay + ah - 16, 'ens192', 'mono', 'middle'))
    s.append(rect(n2x - 46, ay + ah - 34, 92, 26, 'chassis', 3))
    s.append(t(n2x, ay + ah - 16, 'ens224', 'mono', 'middle'))
    s.append(cable(f'M{n1x},{ay + ah - 34} V{ay - 20} H{vx + 180} V{vy + 50}', 'on'))
    s.append(t(n1x - 52, ay - 30, T('nic1', lg) + ' · 192.0.2.30', 'sous', k='appliance-ip'))
    s.append(cable(f'M{n2x},{ay + ah - 34} V{ay - 20} H{ix + 120} V{iy + 50}', 'violet'))
    s.append(t(ix + 110, ay - 30, T('nic2', lg), 'sous', 'end'))
    # VM protégées sur VM Network
    for i in range(2):
        px = vx + 10 + i * 110
        s.append(vm_icone(px, hy + 300, 90, 58))
        s.append(cable(f'M{px + 45},{hy + 300} V{hy + 150} H{px + 45} V{vy + 50}', 'on'))
    s.append(t(vx + 10, hy + 372, T('vm', lg) + 's' if lg == 'fr' else T('vm', lg) + 's', 'sous'))
    # VM de test dans la bulle isolée
    bx, by = ix + 200, hy + 160
    s.append(f'<rect class="bulle" x="{bx - 14}" y="{by - 14}" width="186" height="190" rx="16"/>')
    s.append(vm_icone(bx + 20, by + 30, 110, 66, 'boite ok'))
    s.append(t(bx + 75, by + 122, T('vmtest', lg), 'nom', 'middle'))
    s.append(t(bx + 75, by + 140, T('vmtest1', lg), 'sous', 'middle'))
    s.append(cable(f'M{bx + 75},{by + 30} V{iy + 50}', 'violet'))
    s.append(t(bx + 75, by + 162, T('ping', lg), 'val ok', 'middle'))
    # légende des ports
    lx, ly = 925, 310
    s.append(rect(lx, ly, 295, 330, 'boite', 6))
    s.append(t(lx + 18, ly + 30, T('ports', lg), 'nom'))
    items = [('on', 'p443'), ('on', 'p443v'), ('ok', 'p2049'), ('', 'p53')]
    yy = ly + 58
    for c, k in items:
        s.append(f'<line class="l legende {c}" x1="{lx + 18}" y1="{yy - 4}" x2="{lx + 44}" y2="{yy - 4}" stroke-width="4"/>')
        mots = T(k, lg).split(' : ' if lg == 'fr' else ': ')
        s.append(t(lx + 54, yy, mots[0], 'val' if c else 'txt'))
        s.append(t(lx + 54, yy + 18, mots[1] if len(mots) > 1 else '', 'sous'))
        yy += 50
    s.append(f'<line class="l legende violet" x1="{lx + 18}" y1="{yy - 4}" x2="{lx + 44}" y2="{yy - 4}" stroke-width="4"/>')
    s.append(t(lx + 54, yy, T('nic2', lg), 'val'))
    s.append(t(lx + 54, yy + 18, T('nic2a', lg), 'sous'))
    s.append(t(lx + 54, yy + 36, T('nic2b', lg), 'sous'))
    s.append(t(lx + 54, yy + 54, T('nic2c', lg), 'sous'))
    return svg('reseau', W, H, ''.join(s), T('reseau', lg))


SCHEMAS = (('architecture', schema_architecture), ('flux', schema_flux), ('reseau', schema_reseau))


# ------------------------------------------------------------------------------------------------ page HTML
PAGE_CSS = f"""
:root {{ color-scheme: light dark; {vars_css(SOMBRE)} --page: #17242b; --carte: #21333b; --texte-page: #d3dce1; }}
@media (prefers-color-scheme: light) {{ :root {{ {vars_css(CLAIR)} --page: #e8edf0; --carte: #ffffff; --texte-page: #22343f; }} }}
:root[data-theme="dark"] {{ {vars_css(SOMBRE)} --page: #17242b; --carte: #21333b; --texte-page: #d3dce1; color-scheme: dark; }}
:root[data-theme="light"] {{ {vars_css(CLAIR)} --page: #e8edf0; --carte: #ffffff; --texte-page: #22343f; color-scheme: light; }}
* {{ box-sizing: border-box; }}
html, body {{ margin: 0; }}
body {{ background: var(--page); color: var(--texte-page); font: 14px/1.55 'Metropolis', 'Inter', 'Segoe UI', Roboto, system-ui, sans-serif; }}
.topbar {{ height: 48px; background: #000; display: flex; align-items: center; gap: 12px; padding: 0 22px; color: #fff; }}
.topbar svg {{ width: 28px; height: 28px; }}
.topbar .produit {{ font-size: 16px; }}
.topbar .doc {{ color: #c5ccd1; }}
.topbar .outils {{ margin-left: auto; display: flex; gap: 8px; }}
.topbar button {{ font: 500 12px/1 inherit; font-family: inherit; text-transform: uppercase; letter-spacing: 1px; height: 30px;
  padding: 0 14px; border-radius: 3px; border: 1px solid #49afd9; background: transparent; color: #8fd0ec; cursor: pointer; }}
.topbar button[aria-pressed="true"] {{ background: #49afd9; color: #0e1a20; }}
main {{ max-width: 1340px; margin: 0 auto; padding: 26px 24px 48px; }}
h1 {{ font-weight: 300; font-size: 24px; margin: 0 0 6px; color: var(--titre); }}
.chapo {{ margin: 0 0 24px; max-width: 900px; }}
.carte {{ background: var(--carte); border-radius: 3px; box-shadow: 0 1px 3px var(--ombre); margin-bottom: 24px; padding: 18px 24px 24px; }}
.carte h2 {{ margin: 0 0 12px; font-size: 14px; font-weight: 600; text-transform: uppercase; letter-spacing: .4px; color: var(--titre); }}
.carte p {{ margin: 12px 0 0; max-width: 1000px; }}
.panneau {{ overflow-x: auto; border: 1px solid var(--cadre-bord); border-radius: 3px; }}
.panneau svg {{ display: block; margin: 0 auto; }}
[lang-show] {{ display: none; }}
:root[data-lang="fr"] [lang-show="fr"], :root[data-lang="en"] [lang-show="en"] {{ display: block; }}
footer {{ text-align: center; font-size: 12px; color: var(--sous); }}
"""

TEXTE_PAGE = {
    'fr': {'titre': 'kastel — architecture', 'h1': 'Architecture de kastel',
           'chapo': 'kastel sauvegarde les VM vSphere dans un dépôt ouvert (blocs adressés par contenu, chiffrés, '
                    'compressés, dédupliqués), prouve qu\'elles redémarrent par des tests automatiques sur un réseau '
                    'isolé, et restaure une VM entière ou quelques fichiers.',
           'architecture': ('L\'appliance', 'Une seule VM Debian 13 : le contrôleur Python sert l\'interface, l\'API et '
                            'le plugin du vSphere Client, tient le catalogue et planifie les sessions ; le moteur Rust lit '
                            'les disques et écrit le dépôt. Les disques à sauvegarder sont lus par rattachement à chaud du '
                            'disque gelé du snapshot, sans VDDK.'),
           'flux': ('Le cycle d\'un point', 'Chaque sauvegarde ne lit que les zones modifiées (CBT) et n\'écrit que les '
                    'blocs absents du dépôt. Un point n\'est « vérifié » qu\'après un démarrage réel de la VM restaurée : '
                    'c\'est le RPO prouvé. L\'outil autonome lit le dépôt sans l\'appliance.'),
           'reseau': ('Le réseau', 'La carte 1 parle au vCenter, aux ESXi et au dépôt. La carte 2 est branchée sur un '
                      'groupe de ports sans uplink : la VM de test n\'atteint jamais le réseau de production, et kastel '
                      'y prend, le temps du test, l\'adresse de la passerelle d\'origine de la VM pour la pinguer.'),
           'pied': 'kastel — AGPL-3.0-or-later. Schémas générés par tools/docs/schema-kastel.py.'},
    'en': {'titre': 'kastel — architecture', 'h1': 'kastel architecture',
           'chapo': 'kastel backs up vSphere VMs into an open repository (content-addressed, encrypted, compressed, '
                    'deduplicated chunks), proves they boot with automatic tests on an isolated network, and restores '
                    'a whole VM or a few files.',
           'architecture': ('The appliance', 'A single Debian 13 VM: the Python controller serves the interface, the '
                            'API and the vSphere Client plugin, keeps the catalog and schedules sessions; the Rust engine '
                            'reads disks and writes the repository. Disks are read by hot-adding the frozen snapshot '
                            'disk, without VDDK.'),
           'flux': ('The life of a point', 'Each backup reads only changed areas (CBT) and writes only chunks missing '
                    'from the repository. A point is "verified" only after the restored VM really booted: that is the '
                    'proven RPO. The standalone tool reads the repository without the appliance.'),
           'reseau': ('The network', 'NIC 1 talks to vCenter, ESXi hosts and the repository. NIC 2 sits on a port '
                      'group without uplink: the test VM never reaches production, and kastel takes the VM\'s original '
                      'gateway address on it for the duration of the test, to ping it.'),
           'pied': 'kastel — AGPL-3.0-or-later. Diagrams generated by tools/docs/schema-kastel.py.'},
}


def page(svgs):
    logo = ''
    if LOGO_FICHIER.exists():
        logo = LOGO_FICHIER.read_text(encoding='utf-8')
        logo = logo[logo.index('<svg'):]
    blocs_lg = []
    for lg in LANGUES:
        tp = TEXTE_PAGE[lg]
        b = [f'<div lang-show="{lg}" lang="{lg}"><h1>{escape(tp["h1"])}</h1><p class="chapo">{escape(tp["chapo"])}</p>']
        for nom, _ in SCHEMAS:
            h2, p = tp[nom]
            corps = svgs[(nom, lg)].replace('<svg xmlns="http://www.w3.org/2000/svg" ', '<svg ')
            b.append(f'<section class="carte" id="{nom}-{lg}"><h2>{escape(h2)}</h2><div class="panneau">{corps}</div>'
                     f'<p>{escape(p)}</p></section>')
        b.append(f'<footer>{escape(tp["pied"])}</footer></div>')
        blocs_lg.append(''.join(b))
    # tête : langue et thème posés avant le premier rendu (pas de flash) ; choix mémorisés, sinon navigateur / système
    tete = """
(function () {
  var r = document.documentElement, lg, th;
  try { lg = localStorage.getItem('kastel-doc-lang'); th = localStorage.getItem('kastel-doc-theme'); } catch (e) {}
  if (lg !== 'fr' && lg !== 'en') lg = /^fr\\b/i.test(navigator.language || 'fr') ? 'fr' : 'en';
  r.setAttribute('data-lang', lg); r.setAttribute('lang', lg);
  if (th === 'light' || th === 'dark') r.setAttribute('data-theme', th);
})();
"""
    # fin de page : boutons (le thème « Auto » suit le système en direct par la règle CSS prefers-color-scheme)
    js = """
(function () {
  var r = document.documentElement;
  var T = { fr: { titre: 'kastel — architecture', auto: 'Thème du système', light: 'Thème clair', dark: 'Thème sombre',
                  fr: 'Français', en: 'Anglais' },
            en: { titre: 'kastel — architecture', auto: 'System theme', light: 'Light theme', dark: 'Dark theme',
                  fr: 'French', en: 'English' } };
  function etiquettes(l) {
    document.title = T[l].titre;
    document.querySelectorAll('[data-set-theme],[data-set-lang]').forEach(function (b) {
      var k = b.getAttribute('data-set-theme') || b.getAttribute('data-set-lang');
      b.setAttribute('aria-label', T[l][k]); b.setAttribute('title', T[l][k]); }); }
  function langue(l) { r.setAttribute('data-lang', l); r.setAttribute('lang', l); etiquettes(l);
    document.querySelectorAll('[data-set-lang]').forEach(function (b) {
      b.setAttribute('aria-pressed', String(b.getAttribute('data-set-lang') === l)); });
    try { localStorage.setItem('kastel-doc-lang', l); } catch (e) {} }
  function theme(t) { if (t === 'auto') r.removeAttribute('data-theme'); else r.setAttribute('data-theme', t);
    document.querySelectorAll('[data-set-theme]').forEach(function (b) {
      b.setAttribute('aria-pressed', String(b.getAttribute('data-set-theme') === t)); });
    try { if (t === 'auto') localStorage.removeItem('kastel-doc-theme'); else localStorage.setItem('kastel-doc-theme', t); } catch (e) {} }
  document.querySelectorAll('[data-set-lang]').forEach(function (b) {
    b.addEventListener('click', function () { langue(b.getAttribute('data-set-lang')); }); });
  document.querySelectorAll('[data-set-theme]').forEach(function (b) {
    b.addEventListener('click', function () { theme(b.getAttribute('data-set-theme')); }); });
  langue(r.getAttribute('data-lang')); theme(r.getAttribute('data-theme') || 'auto');
})();
"""
    return f"""<!DOCTYPE html>
<html lang="fr" data-lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>kastel — architecture</title>
<script>{tete}</script>
<style>{PAGE_CSS}</style>
</head>
<body>
<div class="topbar">{logo}<span class="produit">kastel</span><span class="doc">Architecture</span>
<div class="outils"><button type="button" data-set-lang="fr">FR</button><button type="button" data-set-lang="en">EN</button>
<button type="button" data-set-theme="auto">Auto</button><button type="button" data-set-theme="light">☀</button>
<button type="button" data-set-theme="dark">☾</button></div></div>
<main>{''.join(blocs_lg)}</main>
<script>{js}</script>
</body>
</html>
"""


def main():
    IMAGES.mkdir(parents=True, exist_ok=True)
    svgs = {}
    for nom, f in SCHEMAS:
        for lg in LANGUES:
            svgs[(nom, lg)] = f(lg)
            p = IMAGES / f'kastel-{nom}-{lg}.svg'
            p.write_text(svgs[(nom, lg)] + '\n', encoding='utf-8')
            print(p.relative_to(RACINE))
    PAGE.write_text(page(svgs), encoding='utf-8')
    print(PAGE.relative_to(RACINE))


if __name__ == '__main__':
    main()
