/* kastel — SLA déclaratifs (fréquence, rétention, dépôt, test de restaurabilité) et leurs affectations à un dossier
   ou centre de données, une étiquette vCenter ou une VM. Les nouvelles VM d'un dossier ou d'une étiquette héritent du
   SLA sans action ; l'étiquette « kastel-sla » reflète le SLA effectif dans vCenter. */
'use strict';
(function () {
  const { h } = K;
  const enc = encodeURIComponent;
  const KIND = { folder: ['Dossier ou centre de données', 'folder'], tag: ['Étiquette vCenter', 'tag'], vm: ['VM', 'monitor'] };

  async function editSla(s) {
    const repos = await K.get('/api/v1/repositories');
    if (!repos.length) { K.toast('Ajouter d\'abord un dépôt.', 'warn'); K.go('repositories'); return; }
    const v = Object.assign({ name: '', frequency_hours: 24, retention_points: 14, retention_days: 0, repository_id: repos[0].id, window_start: '',
      verify_every_days: 1, test_network: '', quiesce: 1, index_files: 1, enabled: 1 }, s || {});
    const name = K.input({ value: v.name, maxlength: 63 });
    const freq = K.input({ type: 'number', min: 1, max: 744, value: v.frequency_hours });
    const win = K.input({ type: 'time', value: v.window_start || '' });
    const rp = K.input({ type: 'number', min: 1, max: 10000, value: v.retention_points });
    const rd = K.input({ type: 'number', min: 0, max: 3650, value: v.retention_days });
    const repo = K.select(repos.map((r) => [r.id, r.name + ' · ' + r.server + ':' + r.export]), v.repository_id);
    const ver = K.input({ type: 'number', min: 0, max: 365, value: v.verify_every_days });
    const net = K.input({ value: v.test_network || '', maxlength: 80 });
    const qu = K.check('Cohérence applicative (quiescence par VMware Tools)', !!v.quiesce, {}, 'Repli automatique en cohérence brute, signalé par une alerte, si la quiescence échoue.');
    const ix = K.check('Indexer les fichiers de chaque point (recherche globale)', !!v.index_files);
    const en = K.check('SLA actif (planification des sauvegardes et des tests)', !!v.enabled);
    K.modal(s ? K.t('Modifier le SLA {n}', { n: s.name }) : 'Nouveau SLA', h('div', { class: 'form' },
      K.field('Nom', name, 'Aussi le nom de l\'étiquette vCenter de la catégorie kastel-sla.'),
      h('div', { class: 'label-upper' }, 'Fréquence'),
      h('div', { class: 'form-grid' }, K.field('Toutes les (heures)', freq), K.field('Heure de départ (facultatif)', win, 'Vide : dès que la période est écoulée.')),
      h('div', { class: 'label-upper' }, 'Rétention'),
      h('div', { class: 'form-grid' }, K.field('Derniers points gardés', rp), K.field('ou points de moins de (jours)', rd, '0 : seulement le nombre de points. Le dernier point vérifié est toujours gardé.')),
      h('div', { class: 'label-upper' }, 'Cible'),
      K.field('Dépôt', repo),
      h('div', { class: 'label-upper' }, 'Test de restaurabilité (RPO prouvé)'),
      h('div', { class: 'form-grid' }, K.field('Tester tous les (jours)', ver, '0 : pas de test automatique.'),
        K.field('Groupe de ports isolé', net, 'Sans uplink (refusé sinon). Vide : celui de la seconde carte de l\'appliance.')),
      qu.el, ix.el, en.el), [
      { label: 'Annuler', kind: 'btn-ghost' },
      { label: s ? 'Enregistrer' : 'Créer', kind: 'btn-primary', icon: 'save', action: async () => {
        const body = { name: name.value.trim(), frequency_hours: +freq.value, retention_points: +rp.value, retention_days: +rd.value, repository_id: repo.value,
          window_start: win.value || null, verify_every_days: +ver.value, test_network: net.value.trim() || null, quiesce: qu.input.checked, index_files: ix.input.checked, enabled: en.input.checked };
        if (s) await K.put('/api/v1/slas/' + enc(s.id), body); else await K.post('/api/v1/slas', body);
        K.toast(s ? 'SLA enregistré.' : 'SLA créé.', 'ok'); K.refresh();
      } }], { wide: true, icon: 'calendar-clock', tone: 'protect' });
  }

  async function assign(slas, preset) {
    const vcs = await K.get('/api/v1/vcenters');
    if (!vcs.length) { K.toast('Ajouter d\'abord un vCenter.', 'warn'); K.go('vcenters'); return; }
    const vc = K.select(vcs.map((v) => [v.id, v.host]), vcs[0].id);
    const sla = K.select(slas.map((s) => [s.id, s.name]), preset || (slas[0] || {}).id);
    let kind = 'folder';
    const kinds = K.choices(Object.entries(KIND).map(([k, [t, i]]) => ({ value: k, icon: i, title: K.t(t), tone: 'protect' })), kind, (x) => { kind = x; load(); });
    const filt = K.input({ type: 'search', 'aria-label': 'Filtrer la liste' });
    const pick = h('div', { class: 'pick' });
    let items = [];
    const draw = () => {
      const f = filt.value.trim().toLowerCase();
      K.add(K.clear(pick), items.filter((x) => !f || x.label.toLowerCase().includes(f)).slice(0, 400).map((x) => h('label', {},
        h('input', { type: 'radio', name: 'obj', value: x.ref, dataset: { label: x.label } }), K.icon(KIND[kind][1], 'ico-sm'), x.label, x.sub ? h('span', { class: 'sub' }, x.sub) : null)));
      if (!items.length) pick.append(h('p', { class: 'muted' }, 'Aucun objet.'));
    };
    const load = async () => {
      K.clear(pick).append(K.loading());
      try {
        if (kind === 'folder') items = (await K.get('/api/v1/vcenters/' + enc(vc.value) + '/folders')).map((x) => ({ ref: x.moid, label: x.path, sub: K.t(x.kind === 'datacenter' ? 'centre de données' : 'dossier') }));
        else if (kind === 'tag') items = (await K.get('/api/v1/vcenters/' + enc(vc.value) + '/tags')).filter((t) => t.category !== 'kastel-sla').map((x) => ({ ref: x.id, label: x.category + ' / ' + x.name, sub: '' }));
        else items = (await K.get('/api/v1/vms')).filter((x) => x.vcenter_id === vc.value).map((x) => ({ ref: x.moid, label: x.name, sub: x.sla_name ? 'SLA ' + x.sla_name : '' }));
      } catch (e) { items = []; K.clear(pick).append(K.note(e.detail || e.message, 'danger')); return; }
      draw();
    };
    filt.addEventListener('input', draw);
    vc.addEventListener('change', load);
    K.modal('Affecter un SLA', h('div', { class: 'form' },
      h('div', { class: 'form-grid' }, K.field('SLA', sla), K.field('vCenter', vc)),
      kinds, h('div', { class: 'search' }, K.icon('search'), filt), pick,
      K.note('Priorité : affectation directe à la VM, puis étiquette, puis dossier le plus proche (jusqu\'au centre de données).', 'info')), [
      { label: 'Annuler', kind: 'btn-ghost' },
      { label: 'Affecter', kind: 'btn-primary', icon: 'check', action: async () => {
        const r = pick.querySelector('input:checked');
        if (!r) { K.toast('Choisir un objet.', 'error'); return true; }
        const res = await K.post('/api/v1/assignments', { sla_id: sla.value, vcenter_id: vc.value, kind, ref: r.value, label: r.dataset.label });
        K.toast(K.t('SLA affecté : {p} VM protégées, {t} étiquette(s) mise(s) à jour.', { p: res.sync.protected, t: res.sync.tags_changed }), 'ok');
        K.refresh();
      } }], { wide: true, icon: 'calendar-clock', tone: 'protect' });
    load();
  }

  async function unassign(a) {
    const r = await K.post('/api/v1/assignments', { sla_id: null, vcenter_id: a.vcenter_id, kind: a.kind, ref: a.ref, label: a.label });
    K.toast(K.t('Affectation retirée ({p} VM protégées).', { p: r.sync.protected }), 'ok');
    K.refresh();
  }

  K.pages.slas = {
    title: 'SLA',
    async render(el) {
      const [slas, repos] = await Promise.all([K.get('/api/v1/slas'), K.get('/api/v1/repositories')]);
      const repoName = (id) => (repos.find((r) => r.id === id) || {}).name || id;
      el.append(K.pageHead(null, 'Une politique déclarative : la fréquence, la rétention, le dépôt et le test de restaurabilité. Affectée à un dossier, une étiquette ou une VM, elle protège aussi les VM créées ensuite.',
        [K.can('admin') ? K.btn('Nouveau SLA', () => editSla(null), 'btn-primary', {}, 'plus') : null,
          K.can('operator') && slas.length ? K.btn('Affecter un SLA…', () => assign(slas), '', {}, 'calendar-clock') : null]));
      K.master(el, {
        search: true,
        groups: [{ key: 's', title: 'SLA', icon: 'calendar-clock', items: slas, id: (s) => s.id, cols: 3,
          empty: K.empty('calendar-clock', 'Aucun SLA', 'Créer un SLA (un dépôt est nécessaire), puis l\'affecter.', K.can('admin') ? [K.btn('Nouveau SLA', () => editSla(null), 'btn-primary', {}, 'plus')] : null, true),
          row: (s) => ({ icon: 'calendar-clock', tone: 'protect', name: s.name, sub: K.t('toutes les {f} h', { f: s.frequency_hours }) + (s.window_start ? ' · ' + K.t('départ {w}', { w: s.window_start }) : ''),
            cols: [['Rétention', K.plural(s.retention_points, 'point') + (s.retention_days ? ' · ' + s.retention_days + (K.lang === 'fr' ? ' j' : ' d') : '')],
              ['Test', s.verify_every_days ? K.t('tous les {d} j', { d: s.verify_every_days }) : K.t('aucun')], ['VM', String(s.vms)]],
            end: [s.enabled ? K.pill('actif', 'ok') : K.pill('suspendu', 'off')] }) }],
        detail(s) {
          return { icon: 'calendar-clock', tone: 'protect', title: s.name, sub: K.t('toutes les {f} h', { f: s.frequency_hours }), status: [s.enabled ? K.pill('actif', 'ok') : K.pill('suspendu', 'off')],
            body: h('div', {}, K.summary([['Fréquence', K.t('toutes les {f} h', { f: s.frequency_hours })], ['Heure de départ', s.window_start || '—'],
              ['Rétention', K.plural(s.retention_points, 'point') + (s.retention_days ? K.t(' ou {d} jours', { d: s.retention_days }) : '')],
              ['Dépôt', repoName(s.repository_id)], ['Test de restaurabilité', s.verify_every_days ? K.t('tous les {d} j', { d: s.verify_every_days }) : 'aucun'],
              ['Réseau de test', s.test_network || K.t('seconde carte de l\'appliance')], ['Cohérence', s.quiesce ? 'applicative' : 'brute'], ['Index des fichiers', s.index_files ? 'oui' : 'non'],
              ['VM protégées', String(s.vms)]]),
            K.dsection('Affectations', 'link', s.assignments.length ? K.table([
              { label: 'Objet', render: (a) => h('span', { class: 'btn-row' }, K.icon(KIND[a.kind][1], 'ico-sm'), a.label) },
              { label: 'Type', render: (a) => K.t(KIND[a.kind][0]) },
              { label: '', render: (a) => K.can('operator') ? K.btn('Retirer', () => unassign(a), 'btn-sm btn-ghost', {}, 'unlink') : null },
            ], s.assignments, { compact: true }) : h('p', { class: 'muted' }, 'Aucune affectation.'))),
            actions: [K.can('operator') ? K.btn('Affecter…', () => assign(slas, s.id), '', {}, 'link') : null,
              K.can('admin') ? K.btn('Modifier', () => editSla(s), '', {}, 'pencil') : null,
              K.can('admin') ? K.btn('Supprimer', () => K.confirmDanger('Supprimer le SLA', K.t('Les VM couvertes par {n} ne seront plus sauvegardées ; leurs points restent dans le dépôt.', { n: s.name }), s.name, async () => {
                await K.del('/api/v1/slas/' + enc(s.id)); K.toast('SLA supprimé.', 'ok'); K.refresh();
              }), 'btn-danger', {}, 'trash-2') : null] };
        },
      });
    }
  };
})();
