/* kastel — page « Architecture » : schéma vivant de l'installation, dessiné à partir des valeurs réelles
   (GET /api/v1/schema) : vCenter et VM protégées, appliance (adresses, carte de test), dépôts (espace, points),
   réseau de test isolé, SLA, dernière sauvegarde et dernier test. Couleurs du thème (clair / sombre), texte ≥ 12 px. */
'use strict';
(function () {
  const { h } = K;
  const NS = 'http://www.w3.org/2000/svg';

  function el(tag, attrs, ...kids) {
    const e = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v !== null && v !== undefined && v !== false) e.setAttribute(k, String(v));
    for (const c of kids.flat(Infinity)) { if (c === null || c === undefined || c === false) continue; e.append(c instanceof Node ? c : document.createTextNode(String(c))); }
    return e;
  }
  const txt = (x, y, cls, s, anchor) => el('text', { x, y, class: cls, 'text-anchor': anchor || 'start' }, K.t(String(s)));
  const raw = (x, y, cls, s, anchor) => el('text', { x, y, class: cls, 'text-anchor': anchor || 'start' }, String(s));
  const icon = (name, x, y, size, cls) => el('svg', { x, y, width: size, height: size, viewBox: '0 0 24 24', class: 'sico ' + (cls || '') },
    el('use', { href: '/static/icons.svg#i-' + name }));
  const cut = (s, n) => (s && s.length > n ? s.slice(0, n - 1) + '…' : (s || ''));
  const stateCls = (st) => st === 'réussie' ? 'ok' : st === 'échec' ? 'ko' : st === 'en cours' || st === 'en attente' ? 'warn' : 'off';

  /* Serveur en baie (appliance) : façade, baies de disques, voyants. */
  function rackServer(x, y, w) {
    const g = el('g');
    for (let i = 0; i < 2; i++) {
      const yy = y + i * 26;
      g.append(el('rect', { x, y: yy, width: w, height: 22, rx: 2, class: 'disk' }));
      for (let d = 0; d < 6; d++) g.append(el('rect', { x: x + 10 + d * 22, y: yy + 5, width: 18, height: 12, rx: 1.5, class: 'bx' }));
      g.append(el('circle', { cx: x + w - 14, cy: yy + 11, r: 3.5, class: 'led' }));
      g.append(el('circle', { cx: x + w - 26, cy: yy + 11, r: 3.5, class: i ? 'off' : 'led' }));
    }
    return g;
  }
  /* Pile de disques (dépôt). */
  function diskStack(x, y) {
    const g = el('g');
    for (let i = 2; i >= 0; i--) {
      const yy = y + i * 14;
      g.append(el('path', { d: `M${x},${yy + 6} v10 a22,6 0 0 0 44,0 v-10`, class: 'disk' }));
      g.append(el('ellipse', { cx: x + 22, cy: yy + 6, rx: 22, ry: 6, class: 'disk' }));
    }
    return g;
  }
  /* Hôte ESXi avec ses VM (petits carrés). */
  function hostVms(x, y, n) {
    const g = el('g');
    g.append(el('rect', { x, y, width: 132, height: 54, rx: 3, class: 'disk' }));
    const shown = Math.min(n, 10);
    for (let i = 0; i < 10; i++) g.append(el('rect', { x: x + 8 + (i % 5) * 24, y: y + 8 + Math.floor(i / 5) * 21, width: 19, height: 16, rx: 2, class: i < shown ? 'bx-app' : 'bx' }));
    return g;
  }

  K.liveSchema = function (d) {
    const W = 1240, H = 660;
    const svg = el('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': K.t('Schéma de l\'installation kastel') });
    const app = d.appliance;
    const mgmt = (app.addresses || [])[0];
    const LX = 10, AX = 460, RX = 910, ZW = 320;      // colonnes : production, appliance, stockage (140 px entre elles)
    // ---------------------------------------------------------------- zones
    svg.append(el('rect', { x: LX, y: 10, width: ZW, height: 360, rx: 4, class: 'bx-zone' }), txt(LX + 14, 32, 'z', 'Production vSphere'));
    svg.append(el('rect', { x: RX, y: 10, width: ZW, height: 360, rx: 4, class: 'bx-zone' }), txt(RX + 14, 32, 'z', 'Stockage des sauvegardes'));
    svg.append(el('rect', { x: AX - 20, y: 420, width: ZW + 40, height: 230, rx: 4, class: 'bx-iso' }), txt(AX + ZW + 14, 442, 'z', 'Réseau de test isolé (sans uplink)', 'end'));

    // ---------------------------------------------------------------- vCenter
    const vcs = d.vcenters.length ? d.vcenters : [{ host: K.t('aucun vCenter'), scope: [] }];
    vcs.slice(0, 2).forEach((vc, i) => {
      const y = 48 + i * 160;
      svg.append(el('rect', { x: LX + 16, y, width: ZW - 32, height: 148, rx: 3, class: 'bx', 'data-boite': i ? 'vcenter-' + i : 'vcenter' }), icon('server', LX + 30, y + 14, 24, 'ico-i'),
        raw(LX + 64, y + 32, 'nom', 'vCenter'), raw(LX + 64, y + 50, 'ip', cut(vc.host, 28)),
        txt(LX + 30, y + 74, 't', vc.scope && vc.scope.length ? K.t('périmètre : {s}', { s: cut(vc.scope.join(', '), 24) }) : 'périmètre : tout le vCenter'));
      if (i === 0) {
        svg.append(hostVms(LX + 30, y + 86, d.protected), txt(LX + 176, y + 106, 't', K.plural(d.protected, 'VM protégée', 'VM protégées')),
          txt(LX + 176, y + 124, 't', 'snapshot + CBT'));
      }
    });

    // ---------------------------------------------------------------- appliance
    const ay = 48;
    svg.append(el('rect', { x: AX, y: ay, width: ZW, height: 322, rx: 4, class: 'bx-app', 'data-boite': 'appliance' }),
      el('image', { href: '/static/logo.svg', x: AX + 16, y: ay + 16, width: 32, height: 32 }),
      raw(AX + 58, ay + 32, 'nom', cut(app.hostname || 'kastel', 26)), raw(AX + 58, ay + 50, 't', 'kastel ' + app.version),
      rackServer(AX + 16, ay + 66, ZW - 32),
      icon('layout-dashboard', AX + 18, ay + 128, 18, 'ico'), txt(AX + 44, ay + 142, 't', 'Interface web HTTPS, API, planificateur'),
      icon('cpu', AX + 18, ay + 154, 18, 'ico'), txt(AX + 44, ay + 168, 't', 'Moteur : dédup, zstd, chiffrement'),
      icon('hard-drive', AX + 18, ay + 180, 18, 'ico'), txt(AX + 44, ay + 194, 't', 'Lecture des disques gelés (hot-add)'),
      icon('ethernet-port', AX + 18, ay + 212, 18, 'ico'), raw(AX + 44, ay + 226, 'ip', mgmt ? cut(mgmt.iface + ' · ' + mgmt.address, 32) : K.t('adresse inconnue')),
      txt(AX + 44, ay + 244, 't', 'management : vCenter, dépôts, navigateur'),
      icon('ethernet-port', AX + 18, ay + 262, 18, 'ico-i'), raw(AX + 44, ay + 276, 'ip', app.lab_iface + ' · ' + K.t('carte de test')),
      txt(AX + 44, ay + 294, 't', 'sans adresse au repos'));

    // ---------------------------------------------------------------- dépôts
    const rs = d.repositories.length ? d.repositories : [null];
    rs.slice(0, 2).forEach((r, i) => {
      const y = 48 + i * 160;
      const bx = RX + 16, tx = RX + 80, bw = ZW - 112;
      svg.append(el('rect', { x: bx, y, width: ZW - 32, height: 148, rx: 3, class: 'bx', 'data-boite': i ? 'depot-' + i : 'depot' }), diskStack(bx + 12, y + 18));
      if (!r) { svg.append(txt(tx, y + 40, 'nom', 'Aucun dépôt'), txt(tx, y + 60, 't', 'export NFS à ajouter')); return; }
      const used = r.total ? r.total - r.free : 0, pct = r.total ? used / r.total : 0;
      svg.append(raw(tx, y + 32, 'nom', cut(r.name, 22)), raw(tx, y + 50, 'ip', cut(r.server, 26)), raw(tx, y + 68, 'ip', cut(r.export, 26)),
        el('rect', { x: tx, y: y + 80, width: bw, height: 8, rx: 1, class: 'bar-bg' }), el('rect', { x: tx, y: y + 80, width: Math.max(2, bw * pct), height: 8, rx: 1, class: 'bar-fg' }),
        raw(tx, y + 108, 't', r.mounted ? K.t('{f} libres sur {t}', { f: K.bytes(r.free), t: K.bytes(r.total) }) : K.t('non monté')),
        el('circle', { cx: tx + 5, cy: y + 126, r: 4, class: r.mounted ? 'ok' : 'ko' }),
        raw(tx + 16, y + 131, 't', K.plural(r.points, 'point de restauration', 'points de restauration')));
    });

    // ---------------------------------------------------------------- réseau isolé
    const lt = d.last_test;
    svg.append(el('rect', { x: AX, y: 460, width: 150, height: 86, rx: 3, class: 'bx', 'data-boite': 'vm-test' }), icon('monitor', AX + 14, 472, 22, 'ico-a'),
      txt(AX + 44, 488, 'nom', 'VM de test'), txt(AX + 14, 514, 't', 'restaurée du point,'), txt(AX + 14, 532, 't', 'puis détruite'),
      el('rect', { x: AX + 170, y: 460, width: 150, height: 86, rx: 3, class: 'bx' }), icon('badge-check', AX + 184, 472, 22, 'ico-a'),
      txt(AX + 214, 488, 'nom', 'Vérifications'), txt(AX + 184, 514, 't', 'démarrage, Tools,'), raw(AX + 184, 532, 't', K.t('ping sur {i}', { i: app.lab_iface })),
      el('circle', { cx: AX + 6, cy: 574, r: 5, class: lt ? stateCls(lt.state) : 'off' }),
      raw(AX + 18, 579, 't', lt ? K.t('Dernier test : {v} · {s}', { v: cut(lt.target_name, 20), s: K.t(lt.state) }) : K.t('Aucun test encore')),
      lt ? raw(AX + 18, 598, 't', K.date(lt.ended || lt.created)) : null,
      txt(AX + 18, 628, 't', 'Point vérifié = RPO prouvé'));

    // ---------------------------------------------------------------- flux (libellés sur deux lignes, entre les colonnes)
    // Chaque lien part du bord d'une boîte et finit, pointe comprise, sur le bord de la boîte cible (data-de / data-vers :
    // contrôlé par server/tests/test_schemas.py). Liens 1-2 au tiers haut des boîtes, 3-4 au tiers bas.
    const defs = el('defs');
    for (const c of ['s', 'r', 'v']) {
      defs.append(el('marker', { id: 'kfl-' + c, viewBox: '0 0 10 10', refX: 10, refY: 5, markerWidth: 10, markerHeight: 10,
        markerUnits: 'userSpaceOnUse', orient: 'auto' }, el('path', { d: 'M0,0 L10,5 L0,10 z', class: 'pointe ' + c })));
    }
    svg.prepend ? svg.prepend(defs) : svg.append(defs);
    const flow = (n, de, vers, dd, cls, lx, ly, l1, l2, anchor) => [
      el('path', { d: dd, class: 'l', 'data-lien': n, 'data-de': de, 'data-vers': vers, 'marker-end': `url(#kfl-${cls || 's'})` }),
      el('path', { d: dd, class: 'flux ' + (cls || '') }),
      txt(lx, ly, 'lab', l1, anchor || 'middle'), l2 ? txt(lx, ly + 16, 'lab', l2, anchor || 'middle') : null];
    const g1 = (LX + ZW + AX) / 2, g2 = (AX + ZW + RX) / 2;
    const yh = 100, yb = 164;                       // boîtes vCenter / dépôt : y 48 à 196
    svg.append(...flow(1, 'vcenter', 'appliance', `M${LX + ZW - 16},${yh} H${AX}`, '', g1, yh - 28, '1. blocs modifiés', '(snapshot, CBT)'));
    svg.append(...flow(2, 'appliance', 'depot', `M${AX + ZW},${yh} H${RX + 16}`, '', g2, yh - 28, '2. blocs chiffrés', '(NFS)'));
    svg.append(...flow(3, 'depot', 'appliance', `M${RX + 16},${yb} H${AX + ZW}`, 'r', g2, yb + 22, '3. lecture', 'd\'un point'));
    svg.append(...flow(4, 'appliance', 'vcenter', `M${AX},${yb} H${LX + ZW - 16}`, 'r', g1, yb + 22, '4. restauration', '(import NFC)'));
    svg.append(...flow(5, 'appliance', 'vm-test', `M${AX + 40},${ay + 322} V460`, 'v', AX + 52, 400, '5. test de restaurabilité', null, 'start'));

    // ---------------------------------------------------------------- SLA et dernière sauvegarde
    const lb = d.last_backup;
    const sx = LX, sy = 420;
    svg.append(el('rect', { x: sx, y: sy, width: ZW, height: 230, rx: 3, class: 'bx' }), icon('calendar-clock', sx + 14, sy + 14, 22, 'ico-p'), txt(sx + 44, sy + 31, 'nom', 'SLA'));
    if (!d.slas.length) svg.append(txt(sx + 14, sy + 62, 't', 'Aucun SLA défini'));
    d.slas.slice(0, 5).forEach((s, i) => svg.append(raw(sx + 14, sy + 62 + i * 22, 't', cut(s.name, 18)),
      raw(sx + ZW - 14, sy + 62 + i * 22, 'ip', K.t('{f} h · {r} points', { f: s.frequency_hours, r: s.retention_points }), 'end')));
    svg.append(el('circle', { cx: sx + 20, cy: sy + 190, r: 5, class: lb ? stateCls(lb.state) : 'off' }),
      raw(sx + 32, sy + 195, 't', lb ? K.t('Dernière sauvegarde : {v}', { v: cut(lb.target_name, 22) }) : K.t('Aucune sauvegarde encore')),
      lb ? raw(sx + 32, sy + 214, 't', K.t(lb.state) + ' · ' + K.date(lb.ended || lb.created)) : null);

    // outil autonome (aucun lien : il lit le dépôt sans l'appliance)
    svg.append(el('rect', { x: RX, y: 420, width: ZW, height: 230, rx: 4, class: 'bx-zone' }), txt(RX + 14, 442, 'z', 'Outil de restauration autonome'),
      icon('terminal', RX + 16, 460, 22, 'ico-r'), txt(RX + 48, 476, 'nom', 'kastel (binaire seul)'),
      txt(RX + 16, 504, 't', 'Lit un dépôt sans l\'appliance :'), raw(RX + 16, 528, 'ip', 'kastel points list'), raw(RX + 16, 550, 'ip', 'kastel export-ovf'),
      raw(RX + 16, 572, 'ip', 'kastel restore-disk'), raw(RX + 16, 594, 'ip', 'kastel mount (FUSE)'), txt(RX + 16, 624, 't', 'clé exportée ou phrase de passe'));
    return h('div', { class: 'live-schema' }, svg);
  };

  K.pages.architecture = {
    title: 'Architecture',
    async render(e) {
      const d = await K.get('/api/v1/schema');
      e.append(K.pageHead(null, 'Schéma de l\'installation avec ses valeurs réelles : d\'où viennent les sauvegardes, où elles sont gardées, comment elles sont testées et restaurées.'));
      e.append(K.liveSchema(d), h('div', { class: 'schema-legend' },
        h('span', {}, h('i', { style: 'border-color: var(--cyan)' }), K.t('sauvegarde')),
        h('span', {}, h('i', { style: 'border-color: var(--c-snapshots)' }), K.t('restauration')),
        h('span', {}, h('i', { style: 'border-color: var(--c-volumes)' }), K.t('test de restaurabilité'))));
      K.autoRefresh(30000);
    }
  };
})();
