#!/usr/bin/env python3
"""Génère les schémas de déploiement et des ports de kastel, la page docs/ports.html et le tableau de docs/ports.md,
à partir de la source unique server/kastel/ports.py (flux relevés sur le code et sur une appliance en service).

Sorties :
  docs/images/kastel-ports-<déploiement>-<langue>.svg   un schéma par façon de déployer, FR et EN
  server/kastel/static/ports/…                          copie servie à la page « Ports » de l'interface
  docs/ports.html                                       page autonome (FR/EN, clair/sombre, règles de pare-feu)
  docs/ports.md                                         tableau des flux (entre les marqueurs <!-- flux -->)

Chaque flux est une flèche du client (qui ouvre la connexion) vers le serveur, étiquetée port/protocole ; TCP en
trait plein, UDP en tirets, ICMP en pointillés. Les extrémités sont sur le bord des boîtes : contrôlé par
server/tests/test_schemas.py.

Usage : python3 tools/docs/schema-ports.py
"""
import importlib.util
import re
import shutil
import sys
from html import escape
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location('schema_kastel', RACINE / 'tools' / 'docs' / 'schema-kastel.py')
SK = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(SK)

_spec2 = importlib.util.spec_from_file_location('kastel_ports', RACINE / 'server' / 'kastel' / 'ports.py')
P = importlib.util.module_from_spec(_spec2)
_spec2.loader.exec_module(P)

IMAGES = RACINE / 'docs' / 'images'
STATIQUE = RACINE / 'server' / 'kastel' / 'static' / 'ports'
PAGE = RACINE / 'docs' / 'ports.html'
MD = RACINE / 'docs' / 'ports.md'
LANGUES = ('fr', 'en')

CSS_PORTS = """
.k .tcp { fill: none; stroke: var(--on); stroke-width: 2.2; }
.k .udp { fill: none; stroke: var(--warn); stroke-width: 2.2; stroke-dasharray: 8 5; }
.k .icmp { fill: none; stroke: var(--violet); stroke-width: 2.4; stroke-dasharray: 2 5; stroke-linecap: round; }
.k .fl.tcp { fill: var(--on); stroke: none; } .k .fl.udp { fill: var(--warn); stroke: none; }
.k .fl.icmp { fill: var(--violet); stroke: none; }
.k .pf { fill: var(--ko); fill-opacity: .14; stroke: var(--ko); stroke-width: 1.6; }
.k .pf-t { fill: var(--ko); font-size: 13px; font-weight: 700; }
.k .et-p { fill: var(--titre); font-size: 12.5px; font-weight: 600; paint-order: stroke; stroke: var(--fond);
           stroke-width: 5px; stroke-linejoin: round; }
.k .et-s { fill: var(--sous); font-size: 12px; paint-order: stroke; stroke: var(--fond); stroke-width: 5px;
           stroke-linejoin: round; }
"""

TX = {
    'admin': ('Administrateurs', 'Administrators'), 'admin1': ('navigateur, vSphere Client', 'browser, vSphere Client'),
    'vc': ('vCenter', 'vCenter'), 'vc1': ('API vSphere, plugin', 'vSphere API, plugin'),
    'esxi': ('Hôtes ESXi', 'ESXi hosts'), 'esxi1': ('VM protégées', 'protected VMs'),
    'app': ('Appliance kastel', 'kastel appliance'), 'app1': ('carte 1 : management', 'NIC 1: management'),
    'app2': ('à l\'écoute : 443/TCP', 'listening: 443/TCP'), 'app3': ('22/TCP si clé SSH fournie', '22/TCP if an SSH key is given'),
    'depot': ('Dépôt kstore', 'kstore repository'), 'depot1': ('NFS 4.2, ZFS', 'NFS 4.2, ZFS'),
    'svc': ('Services d\'infrastructure', 'Infrastructure services'), 'svc1': ('DNS, NTP, syslog, OIDC', 'DNS, NTP, syslog, OIDC'),
    'mgmt': ('Réseau de management', 'Management network'),
    'sauv': ('Réseau de sauvegarde', 'Backup network'),
    'prod': ('Zone production', 'Production zone'), 'zsauv': ('Zone sauvegarde', 'Backup zone'),
    'routeur': ('Routeur', 'Router'), 'acl': ('ACL : 2049/TCP', 'ACL: 2049/TCP'), 'acl2': ('depuis kastel seul', 'from kastel only'),
    'pf': ('Pare-feu', 'Firewall'),
    'regles': ('Règles du pare-feu', 'Firewall rules'),
    'hote': ('Hôte ESXi', 'ESXi host'), 'pgm': ('Groupe de ports de management', 'Management port group'),
    'pgi': ('Groupe de ports isolé (sans uplink)', 'Isolated port group (no uplink)'),
    'nic2': ('carte 2 : test', 'NIC 2: test'), 'vmt': ('VM de test restaurée', 'Restored test VM'),
    'vmt1': ('détruite après le test', 'destroyed after the test'),
    'uplink': ('pas d\'uplink', 'no uplink'),
    'leg': ('Légende', 'Legend'), 'l-tcp': ('TCP (trait plein)', 'TCP (solid)'), 'l-udp': ('UDP (tirets)', 'UDP (dashed)'),
    'l-icmp': ('ICMP (pointillés)', 'ICMP (dotted)'), 'l-sens': ('flèche : client → serveur', 'arrow: client → server'),
    'ui': ('interface, API', 'web UI, API'), 'plugin': ('plugin (manifeste)', 'plugin (manifest)'),
    'api': ('API vSphere', 'vSphere API'), 'nfc': ('NFC, fichiers invité', 'NFC, guest files'),
    'nfs': ('NFS 4', 'NFS 4'), 'dnsntp': ('DNS, NTP, syslog', 'DNS, NTP, syslog'), 'oidc': ('OIDC, DNS, syslog', 'OIDC, DNS, syslog'),
    'ping': ('ping (écho)', 'ping (echo)'), 'opt': ('optionnel', 'optional'),
    'r1': ('admins → kastel 443, 22/TCP', 'admins → kastel 443, 22/TCP'),
    'r2': ('vCenter → kastel 443/TCP', 'vCenter → kastel 443/TCP'),
    'r3': ('kastel → vCenter 443/TCP', 'kastel → vCenter 443/TCP'),
    'r4': ('kastel → ESXi 443/TCP', 'kastel → ESXi 443/TCP'),
    'r5': ('kastel → DNS 53/UDP+TCP', 'kastel → DNS 53/UDP+TCP'),
    'r6': ('kastel → NTP 123/UDP', 'kastel → NTP 123/UDP'),
    'r7': ('kastel → syslog 514/UDP', 'kastel → syslog 514/UDP'),
    'r8': ('kastel → OIDC 443/TCP', 'kastel → OIDC 443/TCP'),
    'r9': ('le reste : refusé', 'everything else: denied'),
}


def T(k, lg):
    return TX[k][0 if lg == 'fr' else 1]


def boite(x, y, w, h, titre, lignes=(), cls='boite'):
    s = [SK.rect(x, y, w, h, cls, 5), SK.t(x + 14, y + 24, titre, 'nom')]
    for i, l in enumerate(lignes):
        s.append(SK.t(x + 14, y + 44 + i * 17, l, 'sous'))
    return ''.join(s)


def flux(points, proto, etiquette, ex, ey, sous=None, ancre='start'):
    """Flèche orthogonale le long des points [(x, y), …], pointe au dernier point ; étiquette port/protocole."""
    d = 'M' + ' L'.join(f'{x},{y}' for x, y in points)
    (x1, y1), (x2, y2) = points[-2], points[-1]
    dr = 'r' if x2 > x1 else 'l' if x2 < x1 else 'd' if y2 > y1 else 'u'
    x, y = x2, y2
    pt = {'r': f'{x},{y} {x - 11},{y - 6} {x - 11},{y + 6}', 'l': f'{x},{y} {x + 11},{y - 6} {x + 11},{y + 6}',
          'd': f'{x},{y} {x - 6},{y - 11} {x + 6},{y - 11}', 'u': f'{x},{y} {x - 6},{y + 11} {x + 6},{y + 11}'}[dr]
    c = proto.lower()
    s = [f'<path class="l {c}" d="{d}"/>', f'<polygon class="fl {c}" points="{pt}"/>',
         SK.t(ex, ey, etiquette, 'et-p', ancre)]
    if sous:
        s.append(SK.t(ex, ey + 22, sous, 'et-s', ancre))   # sous le trait quand l'étiquette est au-dessus
    return ''.join(s)


def legende(x, y, lg, w=300):
    s = [SK.rect(x, y, w, 128, 'boite', 5), SK.t(x + 14, y + 24, T('leg', lg), 'nom')]
    for i, (c, k) in enumerate((('tcp', 'l-tcp'), ('udp', 'l-udp'), ('icmp', 'l-icmp'))):
        yy = y + 46 + i * 20
        s.append(f'<line class="l legende {c}" x1="{x + 14}" y1="{yy - 4}" x2="{x + 54}" y2="{yy - 4}"/>')
        s.append(SK.t(x + 64, yy, T(k, lg), 'txt'))
    s.append(SK.t(x + 14, y + 112, T('l-sens', lg), 'sous'))
    return ''.join(s)


def svg(nom, w, h, corps, titre):
    s = SK.svg(f'ports-{nom}', w, h, corps, titre)
    return s.replace('</style>', CSS_PORTS + '</style>', 1)


# ------------------------------------------------------------------------------------------------ 1. même réseau
def d_meme_reseau(lg):
    W, H = 1240, 640
    s = [SK.t(30, 40, P.DEPLOIEMENTS[0][1][0 if lg == 'fr' else 1], 'titre'),
         SK.rect(20, 60, 1200, 440, 'zone', 6), SK.t(36, 84, T('mgmt', lg), 'cadre-t')]
    s.append(boite(40, 110, 220, 80, T('admin', lg), [T('admin1', lg)]))
    s.append(boite(40, 250, 220, 90, T('vc', lg), [T('vc1', lg)]))
    s.append(boite(40, 390, 220, 90, T('esxi', lg), [T('esxi1', lg)]))
    s.append(boite(500, 220, 260, 150, T('app', lg), [T('app1', lg), T('app2', lg), T('app3', lg)], 'boite on'))
    s.append(boite(960, 220, 240, 90, T('depot', lg), [T('depot1', lg)]))
    s.append(boite(960, 380, 240, 100, T('svc', lg), [T('svc1', lg)]))
    s.append(flux([(260, 150), (420, 150), (420, 245), (500, 245)], 'TCP', '443/TCP · 22/TCP', 272, 142, T('ui', lg)))
    s.append(flux([(260, 280), (500, 280)], 'TCP', '443/TCP', 272, 272, T('plugin', lg)))
    s.append(flux([(500, 320), (260, 320)], 'TCP', '443/TCP', 488, 342, T('api', lg), 'end'))
    s.append(flux([(540, 370), (540, 440), (260, 440)], 'TCP', '443/TCP', 272, 432, T('nfc', lg)))
    s.append(flux([(760, 265), (960, 265)], 'TCP', '2049/TCP', 772, 257, T('nfs', lg)))
    s.append(flux([(700, 370), (700, 410), (960, 410)], 'UDP', '53, 123, 514/UDP', 772, 402, T('dnsntp', lg)))
    s.append(flux([(740, 370), (740, 455), (960, 455)], 'TCP', '443, 53, 514/TCP', 772, 447, T('oidc', lg)))
    s.append(legende(40, 512, lg))
    return svg('meme-reseau', W, H, ''.join(s), P.DEPLOIEMENTS[0][1][0 if lg == 'fr' else 1])


# ------------------------------------------------------------------------------------------------ 2. réseau de sauvegarde
def d_reseau_sauvegarde(lg):
    W, H = 1240, 640
    s = [SK.t(30, 40, P.DEPLOIEMENTS[1][1][0 if lg == 'fr' else 1], 'titre'),
         SK.rect(20, 60, 760, 440, 'zone', 6), SK.t(36, 84, T('mgmt', lg), 'cadre-t'),
         SK.rect(940, 60, 280, 440, 'zone', 6), SK.t(956, 84, T('sauv', lg), 'cadre-t')]
    s.append(boite(40, 110, 200, 80, T('admin', lg), [T('admin1', lg)]))
    s.append(boite(40, 250, 200, 90, T('vc', lg), [T('vc1', lg)]))
    s.append(boite(40, 390, 200, 90, T('esxi', lg), [T('esxi1', lg)]))
    s.append(boite(440, 220, 240, 150, T('app', lg), [T('app1', lg), T('app2', lg), T('app3', lg)], 'boite on'))
    s.append(boite(800, 230, 130, 70, T('routeur', lg), [T('acl', lg)]))
    s.append(SK.t(865, 320, T('acl2', lg), 'sous', 'middle'))
    s.append(boite(960, 220, 240, 90, T('depot', lg), [T('depot1', lg)]))
    s.append(boite(440, 410, 240, 80, T('svc', lg), [T('svc1', lg)]))
    s.append(flux([(240, 150), (360, 150), (360, 245), (440, 245)], 'TCP', '443/TCP · 22/TCP', 252, 142, T('ui', lg)))
    s.append(flux([(240, 280), (440, 280)], 'TCP', '443/TCP', 252, 272, T('plugin', lg)))
    s.append(flux([(440, 320), (240, 320)], 'TCP', '443/TCP', 428, 342, T('api', lg), 'end'))
    s.append(flux([(470, 370), (470, 395), (320, 395), (320, 440), (240, 440)], 'TCP', '443/TCP', 252, 466, T('nfc', lg)))
    s.append(flux([(680, 255), (800, 255)], 'TCP', '2049/TCP', 690, 247, T('nfs', lg)))
    s.append(flux([(930, 255), (960, 255)], 'TCP', '', 945, 247))
    s.append(flux([(600, 370), (600, 410)], 'UDP', '53, 123, 514/UDP', 590, 394, None, 'end'))
    s.append(flux([(650, 370), (650, 410)], 'TCP', '443, 53/TCP', 662, 394, None))
    s.append(legende(40, 512, lg))
    return svg('reseau-sauvegarde', W, H, ''.join(s), P.DEPLOIEMENTS[1][1][0 if lg == 'fr' else 1])


# ------------------------------------------------------------------------------------------------ 3. pare-feu
def d_pare_feu(lg):
    W, H = 1240, 700
    s = [SK.t(30, 40, P.DEPLOIEMENTS[2][1][0 if lg == 'fr' else 1], 'titre'),
         SK.rect(20, 60, 470, 600, 'zone', 6), SK.t(36, 84, T('prod', lg), 'cadre-t'),
         SK.rect(740, 60, 260, 600, 'zone', 6), SK.t(756, 84, T('zsauv', lg), 'cadre-t')]
    s.append(boite(40, 100, 220, 80, T('admin', lg), [T('admin1', lg)]))
    s.append(boite(40, 220, 220, 90, T('vc', lg), [T('vc1', lg)]))
    s.append(boite(40, 350, 220, 90, T('esxi', lg), [T('esxi1', lg)]))
    s.append(boite(40, 490, 220, 120, T('svc', lg), [T('svc1', lg)]))
    s.append(boite(760, 140, 220, 210, T('app', lg), [T('app1', lg), T('app2', lg), T('app3', lg)], 'boite on'))
    s.append(boite(760, 460, 220, 90, T('depot', lg), [T('depot1', lg)]))
    # flux d'abord, pare-feu dessiné par-dessus (les flux le traversent)
    s.append(flux([(260, 125), (700, 125), (700, 165), (760, 165)], 'TCP', '443/TCP · 22/TCP', 272, 117, T('ui', lg)))
    s.append(flux([(260, 250), (760, 250)], 'TCP', '443/TCP', 272, 242, T('plugin', lg)))
    s.append(flux([(760, 290), (260, 290)], 'TCP', '443/TCP', 272, 282, T('api', lg)))
    s.append(flux([(760, 330), (690, 330), (690, 400), (260, 400)], 'TCP', '443/TCP', 272, 392, T('nfc', lg)))
    s.append(flux([(790, 350), (790, 420), (660, 420), (660, 530), (260, 530)], 'UDP', '53, 123, 514/UDP', 272, 522, T('dnsntp', lg)))
    s.append(flux([(820, 350), (820, 440), (640, 440), (640, 580), (260, 580)], 'TCP', '443, 53, 514/TCP', 272, 572, T('oidc', lg)))
    s.append(flux([(900, 350), (900, 460)], 'TCP', '2049/TCP', 912, 400, T('nfs', lg)))
    s.append(f'<rect class="pf" x="520" y="100" width="56" height="540" rx="4"/>')
    s.append(f'<text class="pf-t" x="548" y="92" text-anchor="middle">{escape(T("pf", lg))}</text>')
    # règles
    s.append(SK.rect(1020, 100, 200, 300, 'boite warn', 5))
    s.append(SK.t(1034, 124, T('regles', lg), 'nom'))
    for i in range(1, 10):
        s.append(SK.t(1034, 150 + (i - 1) * 27, T(f'r{i}', lg), 'sous'))
    s.append(legende(1010, 420, lg, 210))
    return svg('pare-feu', W, H, ''.join(s), P.DEPLOIEMENTS[2][1][0 if lg == 'fr' else 1])


# ------------------------------------------------------------------------------------------------ 4. réseau de test
def d_reseau_test(lg):
    W, H = 1240, 670
    s = [SK.t(30, 40, P.DEPLOIEMENTS[3][1][0 if lg == 'fr' else 1], 'titre')]
    s.append(boite(40, 110, 220, 90, T('vc', lg), [T('vc1', lg)]))
    s.append(SK.rect(330, 70, 870, 440, 'cadre', 6))
    s.append(SK.t(350, 96, T('hote', lg), 'cadre-t'))
    s.append(boite(360, 120, 360, 60, T('pgm', lg), []))
    s.append(boite(360, 240, 300, 150, T('app', lg), [T('app1', lg), T('nic2', lg)], 'boite on'))
    s.append(boite(800, 120, 370, 60, T('pgi', lg), [], 'boite violet'))
    s.append(boite(900, 290, 240, 90, T('vmt', lg), [T('vmt1', lg)], 'boite ok'))
    s.append('<path class="l tir" d="M1110,120 V70"/>')   # vers l'extérieur de l'hôte : aucun uplink
    s.append('<line class="coupe" x1="1102" y1="87" x2="1118" y2="103"/><line class="coupe" x1="1118" y1="87" x2="1102" y2="103"/>')
    s.append(SK.t(1094, 100, T('uplink', lg), 'ko-t', 'end'))
    s.append(flux([(360, 290), (260, 290), (260, 200)], 'TCP', '443/TCP', 250, 240, T('api', lg), 'end'))
    s.append(flux([(460, 240), (460, 180)], 'TCP', '443/TCP', 472, 214, T('app1', lg)))
    s.append(flux([(600, 240), (600, 210), (840, 210), (840, 180)], 'ICMP', 'ICMP · ' + T('nic2', lg), 720, 202, None, 'middle'))
    s.append(flux([(1000, 180), (1000, 290)], 'ICMP', 'ICMP', 1012, 232, T('ping', lg)))
    s.append(legende(40, 524, lg))
    return svg('reseau-test', W, H, ''.join(s), P.DEPLOIEMENTS[3][1][0 if lg == 'fr' else 1])


SCHEMAS = {'meme-reseau': d_meme_reseau, 'reseau-sauvegarde': d_reseau_sauvegarde, 'pare-feu': d_pare_feu,
           'reseau-test': d_reseau_test}


# ------------------------------------------------------------------------------------------------ tableau
EN_TETES = {'fr': ('Source', 'Destination', 'Port', 'Protocole', 'Sens', 'Service', 'Obligatoire', 'Chiffrement',
                   'Défaut / où le changer'),
            'en': ('Source', 'Destination', 'Port', 'Protocol', 'Direction', 'Service', 'Required', 'Encryption',
                   'Default / where to change it')}
SENS = {'entrant': ('entrant', 'inbound'), 'sortant': ('sortant', 'outbound'), 'hors appliance': ('hors appliance', 'outside the appliance')}
PROTO_EN = {'UDP ou TCP': 'UDP or TCP', 'UDP et TCP': 'UDP and TCP'}


def ligne(f, lg):
    i = 0 if lg == 'fr' else 1
    return (f['src'][i], f['dst'][i], f['port'], f['proto'] if lg == 'fr' else PROTO_EN.get(f['proto'], f['proto']),
            SENS[f['sens']][i], f['service'][i], ('oui', 'yes')[i] if f['obligatoire'] else ('non', 'no')[i],
            f['chiffre'][i], f['defaut'][i])


def tableau_md():
    out = ['| ' + ' | '.join(EN_TETES['fr']) + ' |', '|' + '---|' * len(EN_TETES['fr'])]
    for f in P.FLUX:
        out.append('| ' + ' | '.join(c.replace('|', '\\|') for c in ligne(f, 'fr')) + ' |')
    return '\n'.join(out)


def page(svgs):
    blocs = []
    for lg in LANGUES:
        i = 0 if lg == 'fr' else 1
        b = [f'<div lang-show="{lg}" lang="{lg}">',
             f'<h1>{escape(("Ports et façons de déployer kastel", "kastel ports and deployment options")[i])}</h1>',
             '<p class="chapo">' + escape(('Tous les flux réseau de kastel, relevés sur le code et sur une appliance '
                                          'en service. Flèche : du client vers le serveur.',
                                          'Every kastel network flow, taken from the code and from a running '
                                          'appliance. Arrow: from client to server.')[i]) + '</p>']
        b.append('<section class="carte"><h2>' + escape(('Flux', 'Flows')[i]) + '</h2><div class="tab"><table><thead><tr>'
                 + ''.join(f'<th>{escape(h)}</th>' for h in EN_TETES[lg]) + '</tr></thead><tbody>')
        for f in P.FLUX:
            b.append('<tr>' + ''.join(f'<td>{escape(c)}</td>' for c in ligne(f, lg)) + '</tr>')
        b.append('</tbody></table></div></section>')
        b.append('<section class="carte"><h2>' + escape(('Ports à l\'écoute sur l\'appliance', 'Ports listening on the appliance')[i])
                 + '</h2><ul>' + ''.join(f'<li><code>{escape(e["adresse"])}</code> {escape(e["proto"])} — '
                                         f'{escape(e["processus"][i])}</li>' for e in P.ECOUTE) + '</ul></section>')
        for d, titre in P.DEPLOIEMENTS:
            corps = svgs[(d, lg)].replace('<svg xmlns="http://www.w3.org/2000/svg" ', '<svg ')
            b.append(f'<section class="carte" id="{d}-{lg}"><h2>{escape(titre[i])}</h2><div class="panneau">{corps}</div></section>')
        b.append('<section class="carte"><h2>' + escape(('Règles de pare-feu (nftables)', 'Firewall rules (nftables)')[i])
                 + f'</h2><pre>{escape((P.REGLES_NFT, P.REGLES_NFT_EN)[i])}</pre></section>')
        b.append('<footer>kastel — AGPL-3.0-or-later. ' + escape(('Schémas générés par tools/docs/schema-ports.py.',
                                                                  'Diagrams generated by tools/docs/schema-ports.py.')[i])
                 + '</footer></div>')
        blocs.append(''.join(b))
    html = SK.page({(n, lg): '' for n, _ in SK.SCHEMAS for lg in LANGUES})
    debut = html.index('<main>') + len('<main>')
    fin = html.index('</main>')
    html = html[:debut] + ''.join(blocs) + html[fin:]
    html = html.replace('<title>kastel — architecture</title>', '<title>kastel — ports</title>')
    html = html.replace("titre: 'kastel — architecture'", "titre: 'kastel — ports'")
    html = html.replace('<span class="doc">Architecture</span>', '<span class="doc">Ports</span>')
    extra = ('table{border-collapse:collapse;width:100%;font-size:13px}th,td{border:1px solid var(--bord,#7d8f9b);'
             'padding:6px 8px;text-align:left;vertical-align:top}.tab{overflow-x:auto}pre{white-space:pre;overflow-x:auto;'
             'font-size:12.5px;padding:12px;border:1px solid var(--bord,#7d8f9b);border-radius:4px}')
    return html.replace('</style>', extra + '</style>', 1)


def main():
    IMAGES.mkdir(parents=True, exist_ok=True)
    STATIQUE.mkdir(parents=True, exist_ok=True)
    svgs = {}
    for d, f in SCHEMAS.items():
        for lg in LANGUES:
            svgs[(d, lg)] = f(lg)
            p = IMAGES / f'kastel-ports-{d}-{lg}.svg'
            p.write_text(svgs[(d, lg)] + '\n', encoding='utf-8')
            shutil.copyfile(p, STATIQUE / p.name)
            print(p.relative_to(RACINE))
    PAGE.write_text(page(svgs), encoding='utf-8')
    print(PAGE.relative_to(RACINE))
    if MD.exists():
        txt = MD.read_text(encoding='utf-8')
        txt = re.sub(r'(<!-- flux -->\n).*?(\n<!-- /flux -->)', lambda m: m.group(1) + tableau_md() + m.group(2), txt, flags=re.S)
        MD.write_text(txt, encoding='utf-8')
        print(MD.relative_to(RACINE))


if __name__ == '__main__':
    main()
