/* kastel — infrastructure : vCenter (empreinte du certificat vérifiée puis épinglée, périmètre de centres de
   données) et dépôts NFS (format ouvert, chiffré ; vérification, export de la clé pour l'outil autonome). */
'use strict';
(function () {
  const { h } = K;
  const enc = encodeURIComponent;

  async function addVc() {
    const host = K.input({ autocomplete: 'off' });
    const user = K.input({ autocomplete: 'off', value: '' });
    const pw = K.input({ type: 'password', autocomplete: 'new-password' });
    const scope = K.input({ autocomplete: 'off' });
    const fpBox = h('div');
    let fp = null;
    const probe = async () => {
      fp = null;
      K.clear(fpBox).append(K.loading('Lecture du certificat…'));
      try {
        const r = await K.get('/api/v1/vcenters/probe?host=' + enc(host.value.trim()));
        fp = r.thumbprint;
        K.clear(fpBox).append(K.note(h('span', {}, K.t('Empreinte SHA-256 présentée par {h} : ', { h: host.value.trim() }), h('div', { class: 'fp' }, fp),
          K.t('Comparer avec celle du vCenter (vSphere Client › Administration › Certificats) avant de continuer : elle est épinglée et vérifiée à chaque connexion.')), 'warn'));
      } catch (e) { K.clear(fpBox).append(K.note(e.detail || e.message, 'danger')); }
    };
    K.modal('Ajouter un vCenter', h('div', { class: 'form' },
      h('div', { class: 'search-hero' }, K.field('Adresse du vCenter', host, 'Nom DNS ou adresse IP'), K.btn('Lire l\'empreinte', probe, '', {}, 'fingerprint')),
      fpBox,
      h('div', { class: 'form-grid' }, K.field('Compte de service', user, 'ex. kastel@vsphere.local (privilèges : voir la documentation)'), K.field('Mot de passe', pw)),
      K.field('Périmètre (centres de données, séparés par des virgules)', scope, 'Vide : tout le vCenter. Les VM hors périmètre ne sont ni inventoriées ni sauvegardées.')), [
      { label: 'Annuler', kind: 'btn-ghost' },
      { label: 'Ajouter', kind: 'btn-primary', icon: 'check', action: async () => {
        if (!fp) { K.toast('Lire et vérifier l\'empreinte d\'abord.', 'error'); return true; }
        const r = await K.post('/api/v1/vcenters', { host: host.value.trim(), username: user.value.trim(), password: pw.value, thumbprint: fp, scope: K.lines(scope.value) });
        K.toast(K.t('vCenter ajouté : {n} VM inventoriées.', { n: r.sync.vms }), 'ok');
        K.refresh();
      } }], { wide: true, icon: 'server', tone: 'infra' });
  }

  function editScope(v) {
    const scope = K.input({ value: v.scope.join(', ') });
    K.modal(K.t('Périmètre de {h}', { h: v.host }), h('div', { class: 'form' }, K.field('Centres de données', scope, 'Vide : tout le vCenter.')), [
      { label: 'Annuler', kind: 'btn-ghost' },
      { label: 'Enregistrer', kind: 'btn-primary', icon: 'save', action: async () => {
        const r = await K.put('/api/v1/vcenters/' + enc(v.id) + '/scope', { scope: K.lines(scope.value) });
        K.toast(K.t('Périmètre enregistré : {n} VM inventoriées.', { n: r.sync.vms }), 'ok'); K.refresh();
      } }], { icon: 'server', tone: 'infra' });
  }

  K.pages.vcenters = {
    title: 'vCenter',
    async render(el) {
      const vcs = await K.get('/api/v1/vcenters');
      el.append(K.pageHead(null, 'Les vCenter dont kastel sauvegarde les VM. La connexion vérifie l\'empreinte épinglée du certificat ; le mot de passe est chiffré sur l\'appliance.',
        [K.can('admin') ? K.btn('Ajouter un vCenter', addVc, 'btn-primary', {}, 'plus') : null]));
      K.master(el, {
        search: false,
        groups: [{ key: 'v', title: 'vCenter', icon: 'server', items: vcs, id: (v) => v.id, cols: 3,
          empty: K.empty('server', 'Aucun vCenter', 'Ajouter le vCenter dont les VM sont à protéger.', K.can('admin') ? [K.btn('Ajouter un vCenter', addVc, 'btn-primary', {}, 'plus')] : null, true),
          row: (v) => ({ icon: 'server', tone: 'infra', name: v.host, sub: v.username,
            cols: [['Périmètre', v.scope.length ? v.scope.join(', ') : K.t('tout le vCenter')], ['VM inventoriées', String(v.vms)], ['Ajouté le', K.date(v.created)]] }) }],
        detail(v) {
          return { icon: 'server', tone: 'infra', title: v.host, sub: v.username,
            body: K.summary([['Compte', v.username], ['Empreinte SHA-256', h('span', { class: 'fp' }, v.thumbprint)], ['UUID d\'instance', h('span', { class: 'mono-sm' }, v.instance_uuid)],
              ['Périmètre', v.scope.length ? v.scope.join(', ') : K.t('tout le vCenter')], ['VM inventoriées', String(v.vms)]]),
            actions: [K.can('operator') ? K.btn('Actualiser l\'inventaire', async () => { const r = await K.post('/api/v1/vcenters/' + enc(v.id) + '/sync');
              K.toast(K.t('{n} VM, {p} protégées.', { n: r.vms, p: r.protected }), 'ok'); K.refresh(); }, '', {}, 'refresh-cw') : null,
            K.can('admin') ? K.btn('Périmètre…', () => editScope(v), '', {}, 'pencil') : null,
            K.can('admin') ? K.btn('Retirer', () => K.confirmDanger('Retirer le vCenter', 'Ses affectations de SLA et son inventaire sont oubliés ; les points déjà sauvegardés restent dans les dépôts.', v.host, async () => {
              await K.del('/api/v1/vcenters/' + enc(v.id)); K.toast('vCenter retiré.', 'ok'); K.refresh();
            }), 'btn-danger', {}, 'trash-2') : null] };
        },
      });
    }
  };

  /* ------------------------------------------------------------------ dépôts */
  function addRepo() {
    const name = K.input({ maxlength: 63 });
    const server = K.input({ autocomplete: 'off' });
    const exp = K.input({ autocomplete: 'off' });
    const pass = K.input({ type: 'password', autocomplete: 'new-password' });
    const pass2 = K.input({ type: 'password', autocomplete: 'new-password' });
    const opts = K.input({ autocomplete: 'off' });
    K.modal('Ajouter un dépôt', h('div', { class: 'form' },
      K.note('Un export NFS (kstore, ZFS, NAS). S\'il est vide, le dépôt y est créé ; s\'il contient déjà un dépôt kastel, il est rattaché (la phrase de passe doit être la sienne).', 'info'),
      K.field('Nom', name),
      h('div', { class: 'form-grid' }, K.field('Serveur NFS', server, 'ex. 198.51.100.20'), K.field('Export', exp, 'ex. /srv/kstore/depot')),
      h('div', { class: 'form-grid' }, K.field('Phrase de passe du dépôt', pass, 'Chiffre la clé du dépôt (Argon2id). Sans elle, les sauvegardes sont illisibles : la conserver hors de l\'appliance.'), K.field('Confirmation', pass2)),
      K.advanced('Options de montage', K.field('Options NFS supplémentaires', opts, 'ex. nconnect=4'))), [
      { label: 'Annuler', kind: 'btn-ghost' },
      { label: 'Ajouter', kind: 'btn-primary', icon: 'check', action: async () => {
        if (pass.value !== pass2.value) { K.toast('Les phrases de passe diffèrent.', 'error'); return true; }
        await K.post('/api/v1/repositories', { name: name.value.trim(), server: server.value.trim(), export: exp.value.trim(), passphrase: pass.value || null, options: opts.value.trim() });
        K.toast('Dépôt ajouté.', 'ok'); K.refresh();
      } }], { wide: true, icon: 'database', tone: 'infra' });
  }

  async function checkRepo(r, readData) {
    const wait = K.modal(K.t('Vérification de {n}', { n: r.name }), K.loading(readData ? 'Relecture et déchiffrement de tous les blocs…' : 'Contrôle de la structure (index, points, références)…'), [], { icon: 'clipboard-check', tone: 'infra' });
    try {
      const res = await K.post('/api/v1/repositories/' + enc(r.id) + '/check?read_data=' + (readData ? 'true' : 'false'), {});
      wait.close();
      K.modal(K.t('Vérification de {n}', { n: r.name }), h('div', {}, res.ok ? K.note('Dépôt cohérent.', 'ok') : K.note('Dépôt incohérent : voir le détail.', 'danger'),
        h('pre', { class: 'pre' }, JSON.stringify(res.result, null, 2))), [{ label: 'Fermer', kind: 'btn-ghost' }], { wide: true, icon: 'clipboard-check', tone: 'infra' });
    } catch (e) { wait.close(); K.err(e); }
  }

  async function exportKey(r) {
    const totp = await K.askTotp('Exporter la clé du dépôt', 'La clé brute permet de lire toutes les sauvegardes du dépôt sans phrase de passe (outil de restauration autonome). À conserver hors ligne.');
    if (totp === null) return;
    const res = await fetch('/api/v1/repositories/' + enc(r.id) + '/key', { method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': K.me.csrf }, body: JSON.stringify({ totp: totp || null }) });
    if (!res.ok) { let d = 'HTTP ' + res.status; try { d = (await res.json()).detail || d; } catch (_) { /* corps non JSON */ } throw new K.ApiError(res.status, d); }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = h('a', { href: url, download: 'kastel-' + r.name + '.key' }); document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
    K.toast('Clé exportée.', 'ok');
  }

  K.pages.repositories = {
    title: 'Dépôts',
    async render(el) {
      const rs = await K.get('/api/v1/repositories');
      el.append(K.pageHead(null, 'Dépôts au format ouvert et documenté : blocs adressés par leur contenu, compressés, chiffrés et dédupliqués. Lisibles sans l\'appliance par l\'outil autonome « kastel ».',
        [K.can('admin') ? K.btn('Ajouter un dépôt', addRepo, 'btn-primary', {}, 'plus') : null]));
      K.master(el, {
        search: false,
        groups: [{ key: 'r', title: 'Dépôts', icon: 'database', items: rs, id: (r) => r.id, cols: 3,
          empty: K.empty('database', 'Aucun dépôt', 'Ajouter un export NFS pour recevoir les sauvegardes.', K.can('admin') ? [K.btn('Ajouter un dépôt', addRepo, 'btn-primary', {}, 'plus')] : null, true),
          row: (r) => ({ icon: 'database', tone: 'infra', name: r.name, sub: r.server + ':' + r.export,
            cols: [['Occupation', r.mounted ? h('span', {}, K.bar(K.pct(r.total - r.free, r.total)), K.pct(r.total - r.free, r.total) + ' %') : '—'], ['Libre', r.mounted ? K.bytes(r.free) : '—'], ['Points', String(r.points)]],
            end: [r.mounted ? K.pill('monté', 'ok') : K.pill('non monté', 'danger')] }) }],
        detail(r) {
          return { icon: 'database', tone: 'infra', title: r.name, sub: r.server + ':' + r.export, status: [r.mounted ? K.pill('monté', 'ok') : K.pill('non monté', 'danger')],
            body: K.summary([['Serveur', r.server], ['Export', h('span', { class: 'mono-sm' }, r.export)], ['Type', r.kind], ['UUID du dépôt', h('span', { class: 'mono-sm' }, r.repo_uuid)],
              ['Capacité', r.mounted ? K.bytes(r.total) : '—'], ['Libre', r.mounted ? K.bytes(r.free) : '—'], ['Points', String(r.points)], ['Stocké par les points', K.bytes(r.stored)],
              ['Options de montage', r.options || '—'], ['Ajouté le', K.date(r.created)]]),
            actions: [K.can('operator') ? K.btn('Vérifier', () => checkRepo(r, false), '', {}, 'clipboard-check') : null,
              K.can('operator') ? K.btn('Vérifier en relisant les données', () => checkRepo(r, true), '', {}, 'database-zap') : null,
              K.can('admin') ? K.btn('Exporter la clé…', () => exportKey(r), '', {}, 'key-round') : null] };
        },
      });
    }
  };
})();
