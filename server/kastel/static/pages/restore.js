/* kastel — restauration de fichiers : recherche globale dans les index des points, navigation d'un point monté en
   lecture seule (volumes NTFS / ext4 / XFS / LVM), aperçu, téléchargement zip ou tar (droits conservés) et
   restauration vers la VM d'origine ou une autre VM par VMware Tools. */
'use strict';
(function () {
  const { h } = K;
  const enc = encodeURIComponent;
  const joinPath = (a, b) => ('/' + [a, b].join('/')).replace(/\/+/g, '/');

  /* ------------------------------------------------------------------ recherche globale */
  K.pages.files = {
    title: 'Recherche de fichiers',
    async render(el, q) {
      el.append(K.pageHead(null, 'Recherche dans l\'index de tous les points, VM et partages de fichiers (nom de fichier, jokers * et ?) : chaque résultat liste ses versions, d\'un clic on ouvre le point au bon dossier.'));
      const [vms0, shares] = await Promise.all([K.get('/api/v1/vms?protected=true'), K.get('/api/v1/shares')]);
      const vms = vms0.concat(shares.map((x) => ({ uuid: x.id, name: x.name + ' (' + K.t('partage') + ')' })));
      const motif = K.input({ type: 'search', class: 'input big', value: q.get('q') || '' });
      const vm = K.select([['', K.t('Toutes les VM et tous les partages')]].concat(vms.map((v) => [v.uuid, v.name])), q.get('vm') || '');
      const kind = K.select([['', K.t('Fichiers et dossiers')], ['file', K.t('Fichiers')], ['dir', K.t('Dossiers')]], q.get('kind') || '');
      const dfrom = K.input({ type: 'date', value: q.get('from') || '' });
      const dto = K.input({ type: 'date', value: q.get('to') || '' });
      const smin = K.input({ type: 'number', min: 0, value: q.get('smin') || '' });
      const res = h('div');
      const ts = (d, end) => d ? Math.floor(new Date(d + (end ? 'T23:59:59' : 'T00:00:00')).getTime() / 1000) : null;
      const run = async () => {
        if (!motif.value.trim()) { K.clear(res); return; }
        K.setQuery({ q: motif.value.trim(), vm: vm.value, kind: kind.value, from: dfrom.value, to: dto.value, smin: smin.value });
        K.clear(res).append(K.loading('Recherche…'));
        const p = new URLSearchParams({ q: motif.value.trim(), limit: '300' });
        if (vm.value) p.set('vm', vm.value);
        if (kind.value) p.set('kind', kind.value);
        if (dfrom.value) p.set('mtime_from', ts(dfrom.value));
        if (dto.value) p.set('mtime_to', ts(dto.value, true));
        if (smin.value) p.set('size_min', String(Math.round(Number(smin.value) * 1048576)));
        try {
          const r = await K.get('/api/v1/search?' + p.toString());
          K.clear(res).append(h('p', { class: 'muted' }, K.t('{n} résultat(s) en {ms} ms', { n: r.count, ms: K.num(r.ms, 1) }) + (r.truncated ? ' · ' + K.t('liste tronquée : préciser la recherche') : '')),
            r.results.length ? K.table([
              { label: 'Nom', render: (x) => h('span', { class: 'btn-row' }, K.icon(x.is_dir ? 'folder' : 'file-text'), h('b', {}, x.name)) },
              { label: 'Chemin', render: (x) => h('span', { class: 'res-path' }, x.path) },
              { label: 'VM ou partage', render: (x) => h('span', { class: 'btn-row' }, K.icon(x.vm_uuid.startsWith('share-') ? 'folder-tree' : 'monitor', 'ico-sm'), x.vm_name) },
              { label: 'Versions (point · taille · modifié le)', render: (x) => h('div', { class: 'versions' }, x.versions.slice(0, 8).map((v) =>
                h('button', { class: 'ver', type: 'button', title: K.t('Ouvrir le point {p} à ce dossier', { p: v.point_id }), onclick: () => openAt(v.point_id, x) },
                  K.icon('history', 'ico-sm'), K.date(v.point_created), h('span', { class: 'muted' }, x.is_dir ? '' : K.bytes(v.size)), h('span', { class: 'muted' }, K.date(v.mtime)))),
              x.versions.length > 8 ? h('span', { class: 'muted' }, '+' + (x.versions.length - 8)) : null) },
            ], r.results) : K.empty('search', 'Aucun résultat', 'Aucun fichier indexé ne correspond (seuls les points des SLA avec indexation sont indexés).', null, true));
        } catch (e) { K.clear(res).append(K.note(e.detail || e.message, 'danger')); }
      };
      const openAt = async (pid, x) => {
        if (!K.can('operator')) { K.toast('Navigation réservée aux opérateurs.', 'warn'); return; }
        if (x.vm_uuid.startsWith('share-')) {
          const dir = x.is_dir ? x.path : x.path.split('/').slice(0, -1).join('/');
          K.go('shares?point=' + enc(pid) + '&path=' + enc(dir.replace(/^\/+/, '')) + '&mark=' + enc(x.name));
          return;
        }
        const wait = K.modal('Ouverture du point', K.loading('Montage du point en lecture seule…'), [], { icon: 'folder-open', tone: 'restore' });
        try {
          const m = await K.post('/api/v1/points/' + enc(pid) + '/mount', {});
          wait.close();
          // le volume indexé porte le nom du volume de la session (même ordre de découverte) ; dossier parent du fichier
          const vol = (m.volumes.find((v) => v.name === x.volume) || m.volumes.find((v) => v.browsable) || {}).id;
          const dir = x.is_dir ? x.path : x.path.split('/').slice(0, -1).join('/') || '/';
          K.go('explore?mid=' + enc(m.id) + (vol !== undefined ? '&vol=' + enc(vol) : '') + '&path=' + enc(dir) + '&mark=' + enc(x.name));
        } catch (e) { wait.close(); K.err(e); }
      };
      const form = h('form', { class: 'card', onsubmit: (e) => { e.preventDefault(); run(); } }, h('div', { class: 'card-body' },
        h('div', { class: 'search-hero' }, K.field('Motif', motif, 'ex. facture*.pdf, hosts, web.config'), h('button', { class: 'btn btn-primary', type: 'submit' }, K.icon('search'), 'Rechercher')),
        h('div', { class: 'form-grid' }, K.field('VM ou partage', vm), K.field('Type', kind), K.field('Modifié à partir du', dfrom), K.field('Modifié jusqu\'au', dto), K.field('Taille minimale (Mio)', smin))));
      el.append(form, res);
      if (motif.value) run();
    }
  };

  /* ------------------------------------------------------------------ navigation d'un point */
  async function pickPoint(el) {
    const sess = K.can('operator') ? await K.get('/api/v1/mounts') : [];
    el.append(K.pageHead(null, 'Un point ouvert est monté en lecture seule sur l\'appliance (rien n\'est restauré) ; la session se ferme seule après 2 h sans activité.'));
    el.append(K.card(K.t('Sessions de navigation ouvertes ({n})', { n: sess.length }), sess.length ? K.table([
      { label: 'VM', key: 'vm_name' }, { label: 'Point', render: (s) => h('span', { class: 'mono-sm' }, s.point_id) },
      { label: 'Volumes', render: (s) => s.volumes.map((v) => v.name).join(', ') }, { label: 'Ouverte', render: (s) => K.ago(s.created) },
      { label: '', render: (s) => h('div', { class: 'btn-row' }, h('a', { class: 'btn btn-sm', href: '#/explore?mid=' + enc(s.id) }, K.icon('folder-open'), 'Ouvrir'),
        K.btn('Fermer', async () => { await K.del('/api/v1/mounts/' + enc(s.id)); K.refresh(); }, 'btn-sm btn-ghost', {}, 'x')) },
    ], sess) : h('p', { class: 'muted' }, 'Aucune session ouverte.'), null, 'folder-open'));
    const pts = await K.get('/api/v1/points?limit=300');
    const vmSel = K.select([...new Set(pts.map((p) => p.vm_name))].sort().map((n) => [n, n]), '');
    const ptSel = K.select([], '');
    const fill = () => K.add(K.clear(ptSel), pts.filter((p) => p.vm_name === vmSel.value).map((p) => h('option', { value: p.id }, K.date(p.created) + ' · ' + K.t(p.verified))));
    vmSel.addEventListener('change', fill); fill();
    el.append(K.card('Ouvrir un point', pts.length ? h('div', { class: 'form' }, h('div', { class: 'form-grid' }, K.field('VM', vmSel), K.field('Point', ptSel)),
      h('div', { class: 'btn-row' }, K.btn('Ouvrir le point', () => { const p = pts.find((x) => x.id === ptSel.value); if (p) return K.openPoint(p); return null; }, 'btn-primary', {}, 'folder-open')))
      : h('p', { class: 'muted' }, 'Aucun point de restauration.'), null, 'history'));
  }

  /* Chemin vu depuis l'invité : racine du volume dans l'invité (/, /boot, C:\) + chemin relatif au volume. */
  function guestPath(root, path) {
    if (root.endsWith('\\')) return root + path.replace(/^\//, '').replace(/\//g, '\\');
    if (path === '/') return root;
    return root.replace(/\/$/, '') + path;
  }

  K.pages.explore = {
    title: 'Navigation des points',
    async render(el, q) {
      const mid = q.get('mid');
      if (!mid) return pickPoint(el);
      let m;
      try { m = await K.get('/api/v1/mounts/' + enc(mid)); } catch (e) {
        el.append(K.pageHead(null, null), K.note(K.t('Session de navigation fermée ou expirée : rouvrir le point.'), 'warn'), h('a', { class: 'btn', href: '#/explore' }, 'Sessions de navigation'));
        return;
      }
      const roots = m.guest_roots || {};
      let vol = q.get('vol') || ((m.volumes.find((v) => v.browsable) || {}).id);
      let path = q.get('path') || '/';
      const mark = q.get('mark');
      const sel = new Set();
      el.append(K.pageHead(K.t('{v} · point {p}', { v: m.vm_name, p: m.point_id }), 'Point monté en lecture seule : naviguer, prévisualiser, télécharger ou restaurer des fichiers vers une VM.',
        [K.btn('Fermer la session', async () => { await K.del('/api/v1/mounts/' + enc(mid)); K.go('explore'); }, '', {}, 'x')], { crumbs: [m.vm_name] }));
      if ((m.errors || []).length) el.append(K.note(m.errors.map((x) => K.t(x)).join(' ; '), 'warn'));
      const vols = h('div', { class: 'fx-vols' });
      const list = h('div');
      const bar = h('div', { class: 'fx-sel', hidden: true });
      el.append(h('div', { class: 'fx' }, K.card('Volumes', vols, null, 'hard-drive'), h('div', {}, K.card('Contenu', list, null, 'folder-open'), bar)));

      const drawVols = () => K.add(K.clear(vols), m.volumes.map((v) => h('button', { class: 'fx-vol' + (v.id === vol ? ' on' : ''), type: 'button', disabled: !v.browsable,
        title: K.t(v.error || ''), onclick: () => { vol = v.id; path = '/'; sel.clear(); K.setQuery({ vol, path }); drawVols(); drawList(); } },
      K.icon(v.browsable ? 'hard-drive' : 'circle-slash'), h('span', {}, v.name + (roots[v.id] ? ' → ' + roots[v.id] : ''),
        h('span', { class: 'sub' }, [v.fstype, v.label, K.bytes(v.size)].filter(Boolean).join(' · ') + (v.error ? ' · ' + K.t('non montable') : ''))))));

      const drawBar = () => {
        bar.hidden = !sel.size;
        if (!sel.size) return;
        K.clear(bar).append(h('span', { class: 'n' }, K.plural(sel.size, 'élément sélectionné', 'éléments sélectionnés')),
          K.btn('Télécharger (zip)', () => download('zip'), 'btn-sm', {}, 'download'),
          K.btn('Télécharger (tar.gz, droits Linux)', () => download('tar'), 'btn-sm', {}, 'download'),
          K.btn('Restaurer vers une VM…', () => restoreTo(), 'btn-sm btn-primary', {}, 'rotate-ccw'),
          K.btn('Désélectionner', () => { sel.clear(); drawList(); }, 'btn-sm btn-ghost', {}, 'x'));
      };

      const download = async (fmt) => {
        const r = await K.post('/api/v1/mounts/' + enc(mid) + '/download', { volume: vol, paths: [...sel], format: fmt });
        const a = h('a', { href: r.url, download: '' }); document.body.append(a); a.click(); a.remove();
        K.toast('Téléchargement lancé (lien valable 15 min).', 'ok');
      };

      const restoreTo = async () => {
        const vms = await K.get('/api/v1/vms');
        const target = K.select(vms.map((v) => [v.uuid, v.name + (v.uuid === m.vm_uuid ? ' ' + K.t('(VM d\'origine)') : '')]), m.vm_uuid);
        const dest = K.input({ value: roots[vol] || '' });
        const mode = K.radios('mode', [['garder', K.t('Garder les deux (le fichier restauré reçoit un suffixe daté)')], ['ecraser', K.t('Écraser le fichier existant')], ['ignorer', K.t('Ignorer les fichiers déjà présents')]], 'garder');
        const user = K.input({ autocomplete: 'off', value: '' });
        const pw = K.input({ type: 'password', autocomplete: 'new-password' });
        K.modal('Restaurer des fichiers vers une VM', h('div', { class: 'form' },
          K.note(K.t('{n} élément(s) du volume {v} : copie dans l\'invité par VMware Tools (la VM doit être allumée, Tools en marche). Droits, propriétaires et dates conservés ; ACL NTFS réappliquées sous Windows.', { n: sel.size, v: (m.volumes.find((x) => x.id === vol) || {}).name || vol }), 'info'),
          K.field('VM cible', target), K.field('Dossier de destination dans l\'invité', dest, roots[vol] ? K.t('Emplacement d\'origine : {r}', { r: roots[vol] }) : 'Emplacement d\'origine inconnu pour ce volume : indiquer un dossier (/srv/restaure, C:\\Restaure).'),
          h('div', { class: 'label-upper' }, 'Fichier déjà présent'), mode,
          h('div', { class: 'label-upper' }, 'Compte de l\'invité (gardé en mémoire le temps de la session, jamais enregistré)'),
          h('div', { class: 'form-grid' }, K.field('Utilisateur', user), K.field('Mot de passe', pw))), [
          { label: 'Annuler', kind: 'btn-ghost' },
          { label: 'Restaurer', kind: 'btn-primary', icon: 'rotate-ccw', action: async () => {
            const r = await K.post('/api/v1/mounts/' + enc(mid) + '/restore', { volume: vol, paths: [...sel], target_vm: target.value, destination: dest.value.trim() || null,
              mode: mode.val(), guest_user: user.value, guest_password: pw.value });
            K.watchSession(r.session, 'Restauration de fichiers', { icon: 'file-down' });
          } }], { wide: true, icon: 'rotate-ccw', tone: 'restore' });
      };

      const preview = async (name) => {
        const p = joinPath(path, name);
        const r = await K.get('/api/v1/mounts/' + enc(mid) + '/preview?vol=' + enc(vol) + '&path=' + enc(p));
        K.modal(name, h('div', {}, h('p', { class: 'muted' }, K.bytes(r.size) + (r.truncated ? ' · ' + K.t('aperçu des 256 premiers Kio') : '')),
          r.text !== null ? h('pre', { class: 'pre fx-preview' }, r.text) : K.note('Fichier binaire : pas d\'aperçu.', 'info')), [
          { label: 'Fermer', kind: 'btn-ghost' },
          { label: 'Télécharger', kind: 'btn-primary', icon: 'download', action: async () => {
            const d = await K.post('/api/v1/mounts/' + enc(mid) + '/download', { volume: vol, paths: [p], format: 'zip' });
            const a = h('a', { href: d.url, download: '' }); document.body.append(a); a.click(); a.remove();
          } }], { wide: true, icon: 'file-text', tone: 'restore' });
      };

      async function drawList() {
        K.setQuery({ vol, path });
        if (vol === undefined) { K.clear(list).append(K.note('Aucun volume navigable dans ce point.', 'warn')); return; }
        K.clear(list).append(K.loading());
        let r;
        try { r = await K.get('/api/v1/mounts/' + enc(mid) + '/ls?vol=' + enc(vol) + '&path=' + enc(path)); } catch (e) { K.clear(list).append(K.note(e.detail || e.message, 'danger')); return; }
        const parts = path.split('/').filter(Boolean);
        const crumbs = h('div', { class: 'fx-path' }, K.icon('hard-drive', 'ico-sm'),
          h('button', { type: 'button', onclick: () => { path = '/'; drawList(); } }, (m.volumes.find((v) => v.id === vol) || {}).name || vol),
          parts.map((p, i) => [K.icon('chevron-right', 'ico-sm'), i === parts.length - 1 ? h('span', { class: 'here' }, p)
            : h('button', { type: 'button', onclick: () => { path = '/' + parts.slice(0, i + 1).join('/'); drawList(); } }, p)]));
        const all = h('input', { type: 'checkbox', 'aria-label': 'Tout sélectionner', onchange: () => { for (const e of r.entries) { const p = joinPath(path, e.name); if (all.checked) sel.add(p); else sel.delete(p); } drawList(); } });
        all.checked = r.entries.length > 0 && r.entries.every((e) => sel.has(joinPath(path, e.name)));
        const tbl = K.table([
          { label: all, cls: 'chk', render: (e) => { const p = joinPath(path, e.name); return h('input', { type: 'checkbox', checked: sel.has(p), 'aria-label': e.name, onchange: (ev) => { if (ev.target.checked) sel.add(p); else sel.delete(p); drawBar(); } }); } },
          { label: 'Nom', render: (e) => h('button', { type: 'button', class: 'fx-name' + (e.dir ? '' : ' file'), onclick: () => { if (e.dir) { path = joinPath(path, e.name); drawList(); } else preview(e.name); } },
            K.icon(e.dir ? 'folder' : e.link ? 'link' : 'file-text'), e.name, mark && e.name === mark ? K.pill('recherché', 'info', 'search') : null) },
          { label: 'Taille', cls: 'num', render: (e) => e.dir ? '—' : K.bytes(e.size) },
          { label: 'Modifié le', render: (e) => K.date(e.mtime) },
          { label: 'Droits', render: (e) => h('span', { class: 'mono-sm' }, e.mode) },
          { label: 'Propriétaire', cls: 'num', render: (e) => h('span', { class: 'mono-sm' }, e.uid + ':' + e.gid) },
        ], r.entries, { empty: 'Dossier vide.', compact: true });
        K.clear(list).append(crumbs, r.guest_root ? h('p', { class: 'muted' }, K.t('Dans l\'invité : {p}', { p: guestPath(r.guest_root, path) })) : null, tbl);
        drawBar();
      }
      drawVols();
      drawList();
    }
  };
})();
