/* kastel — tableau de bord : protection des VM (états, RPO nominal et RPO prouvé), sessions en cours et des
   dernières 24 h, alertes, dépôts. Une lecture : GET /api/v1/dashboard (rafraîchie toutes les 10 s). */
'use strict';
(function () {
  const { h } = K;

  K.dtile = function (sec, icon, title, link, body, cls) {
    const t = h('section', { class: 'tile ' + (cls || 'w-6') },
      h('div', { class: 'tile-head' }, h('span', { class: 't-ico' }, K.icon(icon)), h('h3', {}, title),
        link ? h('a', { href: link[0] }, link[1], K.icon('chevron-right', 'ico-sm')) : null),
      h('div', { class: 'tile-body' }, body));
    K.tone(t, sec, '--tc');
    return t;
  };
  K.kpi = function (sec, icon, val, lbl, href) {
    const k = h(href ? 'a' : 'div', { class: 'kpi', href }, K.tile(icon, sec), h('div', {}, h('div', { class: 'k-val' }, val), h('div', { class: 'k-lbl' }, lbl)));
    K.tone(k, sec, '--tc');
    return k;
  };

  /* Répartition des états en barre empilée (lisible en clair et en sombre : couleurs d'état + libellés). */
  function stateBar(states, total) {
    const order = [['protégée', 'ok'], ['en attente', 'info'], ['RPO dépassé', 'warn'], ['échec', 'danger']];
    const bar = h('div', { class: 'stack-bar', role: 'img', 'aria-label': 'Répartition des états' });
    for (const [k, c] of order) {
      const n = states[k] || 0;
      if (!n) continue;
      const seg = h('span', { class: 'seg seg-' + c, title: K.t(k) + ' : ' + n });
      seg.style.flexGrow = String(n);
      bar.append(seg);
    }
    if (!total) bar.append(h('span', { class: 'seg seg-off' }));
    return h('div', {}, bar, h('div', { class: 'stack-legend' }, order.map(([k, c]) => h('span', {}, h('i', { class: 'seg-' + c }), K.t(k), ' ', h('b', {}, String(states[k] || 0))))));
  }

  K.pages.dashboard = {
    title: 'Tableau de bord',
    async render(el) {
      const d = await K.get('/api/v1/dashboard');
      const st = d.states || {};
      const bad = (st['échec'] || 0) + (st['RPO dépassé'] || 0);
      el.append(h('header', { class: 'hero' }, h('img', { src: '/static/logo.svg', alt: '' }),
        h('div', { class: 'h-txt' },
          h('nav', { class: 'crumbs', 'aria-label': 'Fil d\'Ariane' }, h('span', {}, 'kastel'), K.icon('chevron-right'), h('span', { class: 'here' }, 'Tableau de bord')),
          h('h1', {}, K.setup.hostname || 'kastel'),
          h('div', { class: 'h-sub' }, ['kastel ' + d.version, K.plural(d.vcenters.length, 'vCenter', 'vCenter'), K.plural(d.repositories.length, 'dépôt'), K.plural(d.slas, 'SLA', 'SLA')].join(' · '))),
        h('div', { class: 'btn-row' },
          !d.vms_protected ? K.pill('Aucune VM protégée', 'off') : bad ? K.pill(K.t('VM à surveiller : {n}', { n: bad }), st['échec'] ? 'danger' : 'warn') : K.pill('Toutes les VM sont protégées', 'ok'),
          d.running.length ? K.pill(K.plural(d.running.length, 'session en cours', 'sessions en cours'), 'info', 'activity') : null)));

      const dedup = d.bytes_read ? d.bytes_read / Math.max(1, d.bytes_stored) : null;
      el.append(h('div', { class: 'kpis' },
        K.kpi('protect', 'shield-check', d.vms_protected + ' / ' + d.vms_total, 'VM protégées / inventoriées', '#/vms'),
        K.kpi('activity', 'badge-check', String(d.verified), 'VM au RPO prouvé (point testé)', '#/vms'),
        K.kpi('dashboard', 'clock', K.span(d.worst_rpo_s), 'pire RPO nominal', '#/vms'),
        K.kpi('activity', 'badge-check', K.span(d.worst_proven_rpo_s), 'pire RPO prouvé', '#/vms'),
        K.kpi('protect', 'history', String(d.points), 'points de restauration', '#/points'),
        K.kpi('infra', 'database', K.bytes(d.bytes_stored), dedup ? K.t('stockés · réduction ×{x}', { x: K.num(dedup, 1) }) : 'stockés', '#/repositories')));

      const grid = h('div', { class: 'dash' });
      el.append(h('div', { class: 'sep' }), grid);

      // ------------------------------------------------------------------ protection
      const worst = d.vms.slice().sort((a, b) => (b.rpo_s === null ? 1e12 : b.rpo_s) - (a.rpo_s === null ? 1e12 : a.rpo_s)).slice(0, 8);
      grid.append(K.dtile('protect', 'shield-check', 'Protection des VM', ['#/vms', 'Machines virtuelles'], d.vms.length ? h('div', {},
        stateBar(st, d.vms_protected),
        K.table([
          { label: 'VM', render: (v) => h('a', { href: '#/vms?sel=vm:' + encodeURIComponent(v.uuid) }, v.name) },
          { label: 'SLA', key: 'sla_name' },
          { label: 'État', render: (v) => K.vmState(v.state) },
          { label: 'RPO', render: (v) => K.rpo(v.rpo_s, v.frequency_hours) },
          { label: 'RPO prouvé', render: (v) => v.proven_rpo_s === null ? K.pill('non testé', 'off') : K.rpo(v.proven_rpo_s, v.frequency_hours + 24) },
        ], worst, { compact: true })) : K.empty('shield', 'Aucune VM protégée', 'Créer un SLA puis l\'affecter à un dossier, une étiquette vCenter ou une VM.',
        [h('a', { class: 'btn btn-primary', href: '#/slas' }, K.icon('calendar-clock'), 'SLA')], true), 'w-7'));

      // ------------------------------------------------------------------ sessions
      const s24 = d.sessions_24h || {};
      grid.append(K.dtile('activity', 'activity', 'Sessions', ['#/sessions', 'Toutes les sessions'], h('div', {},
        h('div', { class: 'btn-row' }, ['réussie', 'échec', 'annulée', 'en attente'].map((k) => K.pill(K.t(k) + ' : ' + (s24[k] || 0), k === 'réussie' ? 'ok' : k === 'échec' ? (s24[k] ? 'danger' : 'off') : 'off')),
          h('span', { class: 'muted' }, 'sur 24 h')),
        d.running.length ? h('div', { class: 'feed' }, d.running.map((r) => h('div', { class: 'feed-item' }, h('span', { class: 'f-ico' }, K.icon(K.KIND_ICON[r.kind] || 'activity')),
          h('div', { class: 'f-main' }, h('a', { href: '#/sessions?sel=s:' + r.id }, K.t(K.KIND_LABEL[r.kind] || r.kind), ' · ', r.target_name),
            h('div', {}, K.bar((r.progress || 0) * 100, 'ok'), h('span', { class: 'muted' }, Math.round((r.progress || 0) * 100) + ' %'))),
          h('span', { class: 'muted' }, K.ago(r.started)))))
          : h('p', { class: 'muted' }, 'Aucune session en cours.')), 'w-5'));

      // ------------------------------------------------------------------ alertes
      grid.append(K.dtile('activity', 'bell', 'Alertes', ['#/alerts', 'Alertes'], d.alerts.length ? h('div', { class: 'alert-list' },
        d.alerts.slice(0, 6).map((a) => h('a', { class: 'alert alert-' + (a.level === 'error' ? 'danger' : a.level === 'warning' ? 'warn' : 'info'), href: '#/alerts' },
          K.icon(a.level === 'error' ? 'circle-x' : a.level === 'warning' ? 'triangle-alert' : 'info'),
          h('span', { class: 'clamp3', title: a.message }, h('b', {}, a.target), ' — ', a.message), h('span', { class: 'a-go muted' }, K.ago(a.ts)))))
        : h('div', { class: 'allgood' }, K.icon('circle-check'), 'Aucune alerte en cours.'), 'w-7'));

      // ------------------------------------------------------------------ dépôts
      grid.append(K.dtile('infra', 'database', 'Dépôts', ['#/repositories', 'Dépôts'], d.repositories.length ? h('div', { class: 'cap-vols' },
        d.repositories.map((r) => {
          const used = r.total ? r.total - r.free : 0;
          return h('div', { class: 'cap-vol' }, h('span', { class: 'nm', title: r.server + ':' + r.export }, r.name),
            r.mounted ? K.bar(K.pct(used, r.total)) : K.pill('non monté', 'danger'),
            h('span', { class: 'val' }, r.mounted ? K.pct(used, r.total) + ' % · ' + K.bytes(r.free) + ' ' + K.t('libres') : '—'));
        }))
        : K.empty('database', 'Aucun dépôt', 'Ajouter un export NFS pour recevoir les sauvegardes.', [h('a', { class: 'btn', href: '#/repositories' }, K.icon('plus'), 'Ajouter')], true), 'w-5'));

      K.autoRefresh(10000);
    }
  };
})();
