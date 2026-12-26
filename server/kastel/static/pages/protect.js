/* kastel — protection : machines virtuelles (protégées ou non, détail avec points et sessions), points de
   restauration, actions sur un point (restaurer la VM, tester la restauration, parcourir les fichiers, supprimer). */
'use strict';
(function () {
  const { h } = K;
  const enc = encodeURIComponent;

  /* ------------------------------------------------------------------ résultat d'un test de restaurabilité */
  K.verifDetail = function (d) {
    if (!d) return null;
    const row = (ok, txt, val) => h('li', { class: ok === null ? 'off' : ok ? 'ok' : 'ko' }, K.icon(ok === null ? 'circle-minus' : ok ? 'circle-check' : 'circle-x'), h('span', {}, txt), h('span', { class: 'muted' }, val || ''));
    const ping = d.ping || null;
    return h('ul', { class: 'verif-steps' },
      row(d.restore_s !== undefined, 'VM de test restaurée sur le réseau isolé', d.restore_s !== undefined ? K.secs(d.restore_s) : ''),
      row(d.tools_s !== undefined ? true : d.restore_s !== undefined && d.ok === false ? false : null, 'Démarrage et VMware Tools au vert', d.tools_s !== undefined ? K.secs(d.tools_s) : ''),
      row(ping ? !!ping.ok : (d.tools_s !== undefined && d.ok === false ? false : null), ping ? K.t('Ping de {a}', { a: ping.address }) : 'Ping sur le réseau isolé', ping && ping.ok ? ping.rtt_ms + ' ms' : ''),
      d.error ? h('li', { class: 'ko' }, K.icon('triangle-alert'), h('span', {}, d.error), h('span')) : null,
      d.total_s !== undefined ? h('li', { class: 'ok' }, K.icon('timer'), h('span', {}, 'Durée totale du test'), h('span', { class: 'muted' }, K.secs(d.total_s))) : null);
  };

  /* ------------------------------------------------------------------ restauration de VM (formulaire) */
  K.restoreVm = async function (p, vcId) {
    const hosts = vcId ? await K.get('/api/v1/vcenters/' + enc(vcId) + '/hosts') : [];
    const origHost = p.vm.host, origDs = p.vm.datastore;
    const name = K.input({ value: (p.vm_name || 'vm') + '-restauree', maxlength: 80 });
    const host = K.select([['', K.t('Hôte d\'origine') + (origHost ? ' (' + origHost + ')' : '')]].concat(hosts.map((x) => [x.name, x.name + ' · ' + x.datacenter])), '');
    const ds = K.select([], '');
    const net = K.select([], '');
    const fill = () => {
      const hh = hosts.find((x) => x.name === (host.value || origHost));
      K.clear(ds).append(h('option', { value: '' }, K.t('Datastore d\'origine') + (origDs ? ' (' + origDs + ')' : '')),
        ...(hh ? hh.datastores : []).map((d) => h('option', { value: d.name }, d.name + ' · ' + K.bytes(d.free) + ' ' + K.t('libres'))));
      K.clear(net).append(h('option', { value: '' }, K.t('Réseaux d\'origine')),
        ...(hh ? hh.networks : []).map((n) => h('option', { value: n }, n)));
    };
    host.addEventListener('change', fill); fill();
    const pw = K.check('Démarrer la VM après la restauration', false);
    const mac = K.check('Garder les adresses MAC d\'origine', false, {}, 'Seulement si la VM d\'origine n\'existe plus (sinon conflit d\'adresse).');
    const disks = (p.disks || []).reduce((a, d) => a + (d.capacity || 0), 0);
    K.modal('Restaurer la VM', h('div', { class: 'form' },
      K.summary([['Point', p.id], ['VM', p.vm_name], ['Créé le', K.date(p.created)], ['Disques', K.plural((p.disks || []).length, 'disque') + ' · ' + K.bytes(disks)],
        ['Vérification', K.verifState(p.verified)]]),
      K.field('Nom de la nouvelle VM', name, 'La VM d\'origine n\'est jamais écrasée.'),
      h('div', { class: 'form-grid' }, K.field('Hôte', host), K.field('Datastore', ds), K.field('Réseau des cartes', net)),
      pw.el, mac.el), [
      { label: 'Annuler', kind: 'btn-ghost' },
      { label: 'Restaurer', kind: 'btn-primary', icon: 'rotate-ccw', action: async () => {
        const r = await K.post('/api/v1/points/' + enc(p.id) + '/restore', { name: name.value.trim(), host: host.value || null, datastore: ds.value || null,
          network: net.value || null, power_on: pw.input.checked, keep_mac: mac.input.checked });
        K.watchSession(r.session, K.t('Restauration de {n}', { n: name.value.trim() }), { icon: 'rotate-ccw' });
      } }], { wide: true, icon: 'rotate-ccw', tone: 'restore' });
  };

  K.testPoint = async function (p, after) {
    const r = await K.post('/api/v1/points/' + enc(p.id) + '/test', {});
    await K.watchSession(r.session, K.t('Test de restaurabilité de {n}', { n: p.vm_name }), { icon: 'badge-check' });
    if (after) after();
  };

  K.openPoint = async function (p) {
    const back = K.modal('Ouverture du point', h('div', {}, K.loading('Montage du point en lecture seule (disques, partitions, LVM)…')), [], { icon: 'folder-open', tone: 'restore' });
    try {
      const m = await K.post('/api/v1/points/' + enc(p.id) + '/mount', {});
      back.close();
      K.go('explore?mid=' + enc(m.id));
    } catch (e) { back.close(); K.err(e); }
  };

  K.deletePoint = function (p, after) {
    K.confirmDanger('Supprimer le point', K.t('Le point {p} de {v} sera oublié ; ses blocs non partagés seront libérés au prochain nettoyage du dépôt.', { p: p.id, v: p.vm_name }), p.id, async (_, totp) => {
      await K.post('/api/v1/points/' + enc(p.id) + '/delete', { totp: totp || null });
      K.toast('Point supprimé.', 'ok');
      if (after) after();
    });
  };

  K.pointActions = function (p, vcId, after) {
    if (p.type === 'fichiers' && K.sharePointActions) return K.sharePointActions(p, after);
    if (!K.can('operator')) return [];
    return [
      K.btn('Restaurer la VM…', () => K.restoreVm(p, vcId), 'btn-sm', {}, 'rotate-ccw'),
      K.btn('Parcourir les fichiers', () => K.openPoint(p), 'btn-sm', {}, 'folder-open'),
      K.btn('Tester la restauration', () => K.testPoint(p, after), 'btn-sm', {}, 'badge-check'),
      K.can('admin') ? K.btn('Supprimer', () => K.deletePoint(p, after), 'btn-sm btn-danger', {}, 'trash-2') : null,
    ];
  };

  K.pointsTable = function (pts, vcId, after) {
    return K.table([
      { label: 'Point', render: (p) => h('span', { class: 'mono-sm' }, p.id) },
      { label: 'Date', render: (p) => K.date(p.created) },
      { label: 'Type', render: (p) => K.pill(p.kind, p.kind === 'complet' ? 'info' : 'off', false) },
      { label: 'Cohérence', render: (p) => K.consist(p.consistency) },
      { label: 'Lus', cls: 'num', render: (p) => K.bytes(p.bytes_read) },
      { label: 'Stockés', cls: 'num', render: (p) => K.bytes(p.bytes_stored) },
      { label: 'Fichiers indexés', cls: 'num', render: (p) => p.indexed ? String(p.files) : '—' },
      { label: 'Vérification', render: (p) => K.verifState(p.verified) },
      { label: '', render: (p) => h('div', { class: 'btn-row' }, K.pointActions(p, vcId, after)) },
    ], pts, { empty: 'Aucun point de restauration.' });
  };

  K.sessionsTable = (rows) => K.table([
    { label: 'Type', render: (s) => h('span', { class: 'kind-cell' }, K.icon(K.KIND_ICON[s.kind] || 'activity'), K.t(K.KIND_LABEL[s.kind] || s.kind)) },
    { label: 'Créée', render: (s) => K.date(s.created) },
    { label: 'Durée', render: (s) => s.ended && s.started ? K.span(s.ended - s.started) : '—' },
    { label: 'État', render: (s) => K.sessState(s.state) },
    { label: 'Par', key: 'actor' },
    { label: '', render: (s) => K.btn('Journal', () => K.watchSession(s.id, K.t(K.KIND_LABEL[s.kind] || s.kind)), 'btn-sm btn-ghost', {}, 'file-text') },
  ], rows, { compact: true, empty: 'Aucune session.' });

  /* ------------------------------------------------------------------ machines virtuelles */
  K.pages.vms = {
    title: 'Machines virtuelles',
    async render(el) {
      const vms = await K.get('/api/v1/vms');
      const prot = vms.filter((v) => v.sla_id), unprot = vms.filter((v) => !v.sla_id);
      const row = (v) => ({ icon: 'monitor', tone: v.sla_id ? 'protect' : 'system', name: v.name, sub: v.sla_name ? K.t('SLA {s}', { s: v.sla_name }) + (v.sla_source ? ' · ' + K.t('par {x}', { x: v.sla_source }) : '') : (v.guest_os || ''),
        cols: v.sla_id ? [['RPO', K.rpo(v.rpo_s, v.frequency_hours)], ['RPO prouvé', v.proven_rpo_s === null ? K.pill('non testé', 'off') : K.span(v.proven_rpo_s)], ['Points', String(v.points)]]
          : [['Alimentation', v.power === 'poweredOn' ? K.pill('allumée', 'ok', 'power') : K.pill('éteinte', 'off', 'power')], ['Hôte', v.host || '—'], ['VMware Tools', v.tools || '—']],
        end: [v.active_session ? K.pill(K.t(K.KIND_LABEL[v.active_kind] || v.active_kind), 'info', 'activity') : null, K.vmState(v.state)] });
      const ref = K.master(el, {
        filters: [{ key: 'ok', label: 'Protégées', icon: 'shield-check', test: (v) => v.state === 'protégée' },
          { key: 'bad', label: 'À surveiller', icon: 'triangle-alert', test: (v) => v.state === 'échec' || v.state === 'RPO dépassé' },
          { key: 'unverified', label: 'Sans point vérifié', icon: 'circle-minus', test: (v) => !!v.sla_id && !v.proven_point }],
        tools: [K.can('operator') ? K.btn('Actualiser l\'inventaire', async () => {
          const vcs = await K.get('/api/v1/vcenters');
          for (const vc of vcs) await K.post('/api/v1/vcenters/' + enc(vc.id) + '/sync');
          K.toast('Inventaire actualisé.', 'ok'); K.refresh();
        }, 'btn-sm', {}, 'refresh-cw') : null],
        groups: [
          { key: 'vm', title: 'VM protégées', icon: 'shield-check', items: prot, id: (v) => v.uuid, cols: 3, row,
            empty: K.empty('shield', 'Aucune VM protégée', 'Un SLA affecté à un dossier, une étiquette ou une VM protège ses VM, y compris les nouvelles.', [h('a', { class: 'btn', href: '#/slas' }, 'SLA')], true) },
          { key: 'u', title: 'VM non protégées', icon: 'monitor', items: unprot, id: (v) => v.uuid, cols: 3, row, hideIfEmpty: true },
        ],
        detail(v) {
          const body = h('div', {}, K.loading());
          K.get('/api/v1/vms/' + enc(v.uuid)).then((d) => {
            K.clear(body).append(
              K.summary([['SLA', d.sla_name ? d.sla_name + ' (' + K.t('par {x}', { x: d.sla_source || '—' }) + ')' : K.pill('aucun', 'off')], ['Système invité', d.guest_os],
                ['Alimentation', d.power === 'poweredOn' ? 'allumée' : 'éteinte'], ['VMware Tools', d.tools], ['Hôte', d.host], ['UUID', h('span', { class: 'mono-sm' }, d.uuid)],
                ['Dernier point', d.last_created ? K.date(d.last_created) : '—'], ['RPO', K.rpo(d.rpo_s, d.frequency_hours)],
                ['Dernier point vérifié', d.proven_created ? K.date(d.proven_created) : K.pill('aucun', 'off')], ['RPO prouvé', d.proven_rpo_s === null ? '—' : K.span(d.proven_rpo_s)],
                ['Stocké', K.bytes(d.stored)], d.last_error ? ['Dernière erreur', h('span', { class: 'txt-danger' }, d.last_error)] : null]),
              K.dsection(K.t('Points de restauration ({n})', { n: d.points_list.length }), 'history',
                d.points_list.length ? d.points_list.slice(0, 30).map((p) => h('div', { class: 'detail-point' },
                  h('div', { class: 'btn-row' }, h('b', {}, K.date(p.created)), K.verifState(p.verified), h('span', { class: 'muted' }, K.consist(p.consistency))),
                  p.verify_detail ? K.verifDetail(p.verify_detail) : null,
                  h('div', { class: 'btn-row' }, K.pointActions(p, d.vcenter_id, () => K.refresh())))) : h('p', { class: 'muted' }, 'Aucun point.')),
              K.dsection('Sessions récentes', 'activity', K.sessionsTable(d.sessions.slice(0, 15))));
          }).catch((e) => K.clear(body).append(K.note(e.detail || e.message, 'danger')));
          return { icon: 'monitor', tone: v.sla_id ? 'protect' : 'system', title: v.name, sub: v.sla_name ? 'SLA ' + v.sla_name : 'non protégée', status: [K.vmState(v.state)], body,
            actions: K.can('operator') && v.sla_id ? [K.btn('Sauvegarder maintenant', async () => {
              const r = await K.post('/api/v1/vms/' + enc(v.uuid) + '/backup');
              K.watchSession(r.session, K.t('Sauvegarde de {n}', { n: v.name }), { icon: 'save', onDone: () => K.refresh() });
            }, 'btn-primary', {}, 'save')] : null };
        },
      });
      void ref;
      el.prepend(K.pageHead(null, 'Les VM de l\'inventaire vCenter, leur SLA (affecté directement, par étiquette ou par dossier) et leur RPO nominal et prouvé.', null,
        { stats: [[null, String(prot.length), 'protégées'], [null, String(unprot.length), 'non protégées'], [null, String(prot.filter((v) => v.proven_point).length), 'RPO prouvé']] }));
    }
  };

  /* ------------------------------------------------------------------ points de restauration */
  K.pages.points = {
    title: 'Points de restauration',
    async render(el) {
      const [pts, vms] = await Promise.all([K.get('/api/v1/points'), K.get('/api/v1/vms')]);
      const vc = {}; for (const v of vms) vc[v.uuid] = v.vcenter_id;
      const verified = pts.filter((p) => p.verified === 'vérifié').length;
      el.append(K.pageHead(null, 'Chaque point est une image complète de la VM ou du partage dans le dépôt (blocs adressés par leur contenu) : toute restauration part directement du point voulu.', null,
        { stats: [[null, String(pts.length), 'points'], [null, String(verified), 'vérifiés'], [null, K.bytes(pts.reduce((a, p) => a + p.bytes_stored, 0)), 'stockés']] }));
      const byVm = {};
      for (const p of pts) (byVm[p.vm_name] = byVm[p.vm_name] || []).push(p);
      const names = Object.keys(byVm).sort();
      if (!names.length) { el.append(K.empty('history', 'Aucun point de restauration', 'Les points apparaissent après la première sauvegarde d\'une VM protégée.')); return; }
      for (const n of names) {
        el.append(K.card(n, K.pointsTable(byVm[n], vc[byVm[n][0].vm_uuid], () => K.refresh()), null, byVm[n][0].type === 'fichiers' ? 'folder-tree' : 'monitor'));
      }
    }
  };
})();
