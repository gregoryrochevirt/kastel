/* kastel — partages de fichiers (0.3.0) : partages NFS et SMB de NAS et de serveurs de fichiers Windows, leurs
   points (incrémental permanent, cohérence par cliché VSS ou snapshot du NAS), navigation d'un point, restauration
   vers l'origine ou un autre partage, téléchargement, vérification des empreintes. */
'use strict';
(function () {
  const { h } = K;
  const enc = encodeURIComponent;
  const PROTO = { nfs: 'NFS', smb: 'SMB' };
  const VERSIONS = { nfs: ['4.1', '4.2', '4', '3'], smb: ['3.1.1', '3.0', '2.1'] };
  const COH = [['auto', 'Automatique (VSS ou snapshot du NAS, sinon lecture directe)'], ['vss', 'Cliché VSS du serveur Windows (FSRVP), obligatoire'],
    ['nas', 'Snapshot du NAS, obligatoire'], ['direct', 'Lecture directe du partage vivant']];
  K.CONSIST['cliché VSS (FSRVP)'] = 'cliché VSS du serveur (FSRVP)';
  K.CONSIST['snapshot du NAS'] = 'snapshot du NAS';
  K.CONSIST['lecture directe'] = 'lecture directe (sans cliché)';
  Object.assign(K.KIND_LABEL, { partage: 'Sauvegarde de partage', 'partage-restauration': 'Restauration de partage', 'partage-verification': 'Vérification de partage' });
  Object.assign(K.KIND_ICON, { partage: 'save', 'partage-restauration': 'rotate-ccw', 'partage-verification': 'badge-check' });
  K.ALERT_KIND.partage = 'Partage de fichiers';
  const lignes = (t) => t.split('\n').map((x) => x.trim()).filter(Boolean);

  /* ------------------------------------------------------------------ formulaire d'un partage */
  K.shareForm = async function (s, after) {
    const slas = await K.get('/api/v1/slas');
    const nom = K.input({ value: s ? s.name : '', maxlength: 64 });
    const proto = K.select([['smb', 'SMB (Windows, NAS)'], ['nfs', 'NFS']], s ? s.protocol : 'smb');
    const serveur = K.input({ value: s ? s.server : '', maxlength: 253, spellcheck: 'false' });
    const chemin = K.input({ value: s ? s.path : '', maxlength: 1000, spellcheck: 'false' });
    const version = K.select([], '');
    const compte = K.input({ value: s ? s.username : '', autocomplete: 'off', maxlength: 104 });
    const domaine = K.input({ value: s ? s.domain : '', autocomplete: 'off', maxlength: 255 });
    const mdp = K.input({ type: 'password', autocomplete: 'new-password' });
    const coh = K.select(COH, s ? s.consistency : 'auto');
    const sla = K.select([['', K.t('Aucun (pas de sauvegarde planifiée)')]].concat(slas.map((x) => [x.id, x.name + ' · ' + K.t('toutes les {n} h', { n: x.frequency_hours })])), s ? s.sla_id || '' : '');
    const incl = h('textarea', { class: 'input', rows: 3, spellcheck: 'false' }, s ? s.include.join('\n') : '');
    const excl = h('textarea', { class: 'input', rows: 3, spellcheck: 'false' }, s ? s.exclude.join('\n') : '');
    const opts = K.input({ value: s ? s.options : '', maxlength: 300, spellcheck: 'false' });
    const smb = h('div', { class: 'form-grid' }, K.field('Compte', compte, 'Membre des Opérateurs de sauvegarde du serveur (lit tout, ACL comprises).'),
      K.field('Domaine', domaine, 'ex. EXEMPLE ou exemple.lan ; vide : compte local du serveur.'), K.field('Mot de passe', mdp, s && s.password_set ? 'Enregistré (chiffré, jamais réaffiché) : vide = inchangé.' : 'Chiffré sur l\'appliance, jamais réaffiché.'));
    const aide = h('p', { class: 'muted' });
    const exChemin = h('span');
    const maj = () => {
      const p = proto.value;
      K.add(K.clear(version), VERSIONS[p].map((v) => h('option', { value: v, selected: s && s.protocol === p ? s.version === v : v === VERSIONS[p][0] }, (p === 'nfs' ? 'NFS ' : 'SMB ') + v)));
      smb.hidden = p !== 'smb';
      exChemin.textContent = K.t(p === 'nfs' ? 'ex. /mnt/tank/donnees' : 'ex. Donnees ou Donnees/Compta');
      aide.textContent = K.t(p === 'nfs' ? 'NFS : l\'export doit autoriser l\'adresse de l\'appliance en lecture, sans « root squash » pour lire tous les fichiers (NFS 3 : ports 111 et mountd en plus de 2049).'
        : 'SMB : un serveur Windows membre d\'un domaine, désigné par son nom DNS, avec le rôle « Agent VSS du serveur de fichiers » permet un cliché VSS cohérent ; ACL NTFS et propriétaires sauvegardés (descripteur de sécurité : propriétaire, groupe, DACL).');
    };
    proto.addEventListener('change', maj); maj();
    K.modal(s ? K.t('Modifier le partage {n}', { n: s.name }) : 'Ajouter un partage', h('div', { class: 'form' },
      h('div', { class: 'form-grid' }, K.field('Nom', nom), K.field('Protocole', proto), K.field('Version', version)),
      h('div', { class: 'form-grid' }, K.field('Serveur', serveur, 'Nom DNS ou adresse IP du NAS ou du serveur de fichiers.'), K.field('Partage ou export', chemin, exChemin)), aide,
      smb,
      h('div', { class: 'form-grid' }, K.field('Cohérence', coh), K.field('SLA', sla, 'Fréquence, rétention, vérification et dépôt communs avec les VM.')),
      h('div', { class: 'form-grid' }, K.field('Chemins inclus (un par ligne)', incl, 'Vide : tout le partage. ex. Compta, RH/Contrats'),
        K.field('Motifs exclus (un par ligne)', excl, 'ex. *.tmp, ~$*, Thumbs.db ; snapshots et corbeilles toujours exclus.')),
      K.field('Options de montage (facultatif)', opts, 'ex. sec=krb5i, seal, port=1445 ; identifiants et rw refusés.')), [
      { label: 'Annuler', kind: 'btn-ghost' },
      { label: s ? 'Enregistrer' : 'Ajouter', kind: 'btn-primary', icon: 'save', action: async () => {
        const b = { name: nom.value.trim(), protocol: proto.value, server: serveur.value.trim(), path: chemin.value.trim(), version: version.value,
          username: proto.value === 'smb' ? compte.value.trim() : '', domain: proto.value === 'smb' ? domaine.value.trim() : '', password: mdp.value || null,
          include: lignes(incl.value), exclude: lignes(excl.value), consistency: coh.value, sla_id: sla.value || null, options: opts.value.trim() };
        if (s) await K.put('/api/v1/shares/' + enc(s.id), b); else await K.post('/api/v1/shares', b);
        K.toast(s ? 'Partage enregistré.' : 'Partage ajouté.', 'ok');
        if (after) after();
      } }], { wide: true, icon: 'folder-tree', tone: 'protect' });
  };

  K.shareTest = async function (s) {
    const m = K.modal(K.t('Essai de {n}', { n: s.name }), h('div', {}, K.loading('Montage en lecture seule, lecture de la racine…')), [{ label: 'Fermer' }], { icon: 'cable', tone: 'protect' });
    let r;
    try { r = await K.post('/api/v1/shares/' + enc(s.id) + '/test'); } catch (e) { r = { ok: false, error: e.detail || e.message }; }
    const body = m.box.querySelector('.modal-body');
    const out = h('div', { class: 'form' },
      r.ok ? K.note(K.t('Partage joint et lisible en {ms} ms.', { ms: r.ms }), 'ok') : K.note(K.t('Échec : {e}', { e: K.t(r.error || '') }), 'danger'),
      r.ok ? K.summary([['À la racine', (r.entries || []).slice(0, 12).join(', ') || '—'],
        ['Snapshot du NAS', r.nas_snapshot ? r.nas_snapshot.name + ' · ' + K.date(r.nas_snapshot.created) : K.t('aucun visible')],
        s.protocol === 'smb' ? ['ACL NTFS lisibles', r.acl ? K.pill('oui', 'ok') : K.pill('non', 'warn')] : null,
        r.vss ? ['Cliché VSS (FSRVP)', r.vss.ok ? K.pill('disponible', 'ok') : K.pill(K.t('indisponible'), 'warn')] : null,
        r.vss && !r.vss.ok && r.vss.detail ? ['Détail VSS', h('span', { class: 'mono-sm' }, r.vss.detail)] : null]) : null);
    if (body) K.clear(body).append(out); else { m.close(); K.modal(K.t('Essai de {n}', { n: s.name }), out, [{ label: 'Fermer' }], { icon: 'cable', tone: 'protect' }); }
  };

  /* ------------------------------------------------------------------ restauration */
  K.shareRestore = async function (p, paths, after) {
    const shares = await K.get('/api/v1/shares');
    const orig = shares.find((x) => x.id === p.vm_uuid);
    const cible = K.radios('cible', [['origine', K.t('Partage d\'origine') + (orig ? ' (' + orig.unc + ')' : '')], ['autre', K.t('Autre partage')]], 'origine');
    const autre = K.select(shares.filter((x) => x.id !== p.vm_uuid).map((x) => [x.id, x.name + ' · ' + x.unc]), '');
    const dest = K.input({ value: '', spellcheck: 'false' });
    const ecr = K.check('Écraser les fichiers existants', false, {}, 'Décoché : un fichier déjà présent est gardé tel quel (signalé dans le journal).');
    const ra = K.reauthField();
    const sensible = h('div', { class: 'form' }, h('div', { class: 'sep' }), ra.field);
    const maj = () => { autre.disabled = cible.val() !== 'autre'; sensible.hidden = !(ecr.input.checked || !paths.length) || !(K.me && (K.me.source === 'local' || K.me.source === 'ad')); };
    cible.addEventListener('change', maj); ecr.input.addEventListener('change', maj); maj();
    K.modal(paths.length ? 'Restaurer des fichiers' : 'Restaurer le partage complet', h('div', { class: 'form' },
      K.summary([['Point', p.id], ['Partage', p.vm_name], ['Créé le', K.date(p.created)], ['Cohérence', K.consist(p.consistency)],
        ['Éléments', paths.length ? paths.slice(0, 6).join(', ') + (paths.length > 6 ? ' +' + (paths.length - 6) : '') : K.t('tout le partage')]]),
      h('div', { class: 'label-upper' }, 'Destination'), cible, K.field('Partage cible', autre), K.field('Sous-dossier de destination', dest, 'Relatif à la racine du partage cible, créé au besoin ; vide : emplacement d\'origine.'),
      ecr.el, K.note('Droits, propriétaires, ACL (NTFS, POSIX, NFSv4), attributs étendus et dates sont réappliqués quand le partage cible le permet.', 'info'), sensible), [
      { label: 'Annuler', kind: 'btn-ghost' },
      { label: 'Restaurer', kind: 'btn-primary', icon: 'rotate-ccw', action: async () => {
        const r = await K.post('/api/v1/shares/points/' + enc(p.id) + '/restore', { paths, target: cible.val(), share_id: cible.val() === 'autre' ? autre.value : null,
          destination: dest.value.trim(), overwrite: ecr.input.checked, totp: sensible.hidden ? null : (K.me.totp === false ? ra.inp.value : ra.inp.value.trim()) });
        K.watchSession(r.session, K.t('Restauration de {n}', { n: p.vm_name }), { icon: 'rotate-ccw', onDone: after });
      } }], { wide: true, icon: 'rotate-ccw', tone: 'restore' });
  };

  const telecharger = async (pid, paths) => {
    const r = await K.post('/api/v1/shares/points/' + enc(pid) + '/download', { paths });
    const a = h('a', { href: r.url, download: '' }); document.body.append(a); a.click(); a.remove();
    K.toast(paths.length === 1 ? 'Téléchargement lancé.' : 'Archive tar.gz en préparation, le téléchargement démarre ensuite.', 'ok');
  };

  K.sharePointActions = function (p, after) {
    if (!K.can('operator')) return [];
    return [
      h('a', { class: 'btn btn-sm', href: '#/shares?point=' + enc(p.id) }, K.icon('folder-open'), K.t('Parcourir')),
      K.btn('Restaurer le partage…', () => K.shareRestore(p, [], after), 'btn-sm', {}, 'rotate-ccw'),
      K.btn('Vérifier les empreintes', async () => {
        const r = await K.post('/api/v1/points/' + enc(p.id) + '/test', {});
        K.watchSession(r.session, K.t('Vérification de {n}', { n: p.vm_name }), { icon: 'badge-check', onDone: after });
      }, 'btn-sm', {}, 'badge-check'),
      K.can('admin') ? K.btn('Supprimer', () => K.deletePoint(p, after), 'btn-sm btn-danger', {}, 'trash-2') : null,
    ];
  };

  /* ------------------------------------------------------------------ navigation d'un point de partage */
  async function explorer(el, q) {
    const pid = q.get('point');
    let p;
    try { p = await K.get('/api/v1/points/' + enc(pid)); } catch (e) { el.append(K.note(e.detail || e.message, 'danger')); return; }
    let path = (q.get('path') || '').replace(/^\/+|\/+$/g, '');
    const mark = q.get('mark');
    const sel = new Set();
    el.append(K.pageHead(K.t('{v} · point {p}', { v: p.vm_name, p: K.date(p.created) }), K.t('Contenu du point lu dans le dépôt (rien n\'est monté) ; cohérence : {c}.', { c: K.consist(p.consistency) }),
      [h('a', { class: 'btn', href: '#/shares' }, K.icon('chevron-left'), K.t('Partages')), K.btn('Restaurer le partage…', () => K.shareRestore(p, []), '', {}, 'rotate-ccw')], { crumbs: [K.t('Partages'), p.vm_name] }));
    const list = h('div');
    const bar = h('div', { class: 'fx-sel', hidden: true });
    el.append(K.card('Contenu', list, null, 'folder-open'), bar);
    const drawBar = () => {
      bar.hidden = !sel.size;
      if (!sel.size) return;
      K.clear(bar).append(h('span', { class: 'n' }, K.plural(sel.size, 'élément sélectionné', 'éléments sélectionnés')),
        K.btn('Télécharger', () => telecharger(p.id, [...sel]), 'btn-sm', {}, 'download'),
        K.btn('Restaurer…', () => K.shareRestore(p, [...sel]), 'btn-sm btn-primary', {}, 'rotate-ccw'),
        K.btn('Désélectionner', () => { sel.clear(); draw(); }, 'btn-sm btn-ghost', {}, 'x'));
    };
    const join = (a, b) => (a ? a + '/' : '') + b;
    async function draw() {
      K.setQuery({ point: pid, path });
      K.clear(list).append(K.loading());
      let r;
      try { r = await K.get('/api/v1/shares/points/' + enc(pid) + '/ls?path=' + enc(path)); } catch (e) { K.clear(list).append(K.note(e.detail || e.message, 'danger')); return; }
      const parts = path.split('/').filter(Boolean);
      const crumbs = h('div', { class: 'fx-path' }, K.icon('folder-tree', 'ico-sm'),
        h('button', { type: 'button', onclick: () => { path = ''; draw(); } }, p.share ? p.share.unc : p.vm_name),
        parts.map((x, i) => [K.icon('chevron-right', 'ico-sm'), i === parts.length - 1 ? h('span', { class: 'here' }, x)
          : h('button', { type: 'button', onclick: () => { path = parts.slice(0, i + 1).join('/'); draw(); } }, x)]));
      const all = h('input', { type: 'checkbox', 'aria-label': 'Tout sélectionner', onchange: () => { for (const e of r.entries) { if (all.checked) sel.add(e.p); else sel.delete(e.p); } draw(); } });
      all.checked = r.entries.length > 0 && r.entries.every((e) => sel.has(e.p));
      const tbl = K.table([
        { label: all, cls: 'chk', render: (e) => h('input', { type: 'checkbox', checked: sel.has(e.p), 'aria-label': e.name, onchange: (ev) => { if (ev.target.checked) sel.add(e.p); else sel.delete(e.p); drawBar(); } }) },
        { label: 'Nom', render: (e) => h('button', { type: 'button', class: 'fx-name' + (e.k === 'd' ? '' : ' file'), onclick: () => { if (e.k === 'd') { path = join(path, e.name); draw(); } else telecharger(p.id, [e.p]); } },
          K.icon(e.k === 'd' ? 'folder' : e.k === 'l' ? 'link' : 'file-text'), e.name, mark && e.name === mark ? K.pill('recherché', 'info', 'search') : null) },
        { label: 'Taille', cls: 'num', render: (e) => e.k === 'd' ? '—' : K.bytes(e.size) },
        { label: 'Modifié le', render: (e) => K.date(e.mtime) },
        { label: 'Droits', render: (e) => h('span', { class: 'mono-sm' }, (e.mode & 0o7777).toString(8).padStart(4, '0')) },
        { label: 'Propriétaire', cls: 'num', render: (e) => h('span', { class: 'mono-sm' }, e.uid + ':' + e.gid) },
        { label: 'ACL', render: (e) => e.acl ? K.pill('ACL', 'info', 'lock') : '' },
      ], r.entries, { empty: 'Dossier vide.', compact: true });
      K.clear(list).append(crumbs, tbl);
      drawBar();
    }
    draw();
  }

  /* ------------------------------------------------------------------ liste des partages */
  K.pages.shares = {
    title: 'Partages de fichiers',
    async render(el, q) {
      if (q.get('point')) return explorer(el, q);
      const shares = await K.get('/api/v1/shares');
      const slas = await K.get('/api/v1/slas');
      const slaN = {}; for (const s of slas) slaN[s.id] = s;
      const etat = (s) => s.session ? K.pill('en cours', 'info', 'activity') : s.last_error ? K.pill('échec', 'danger') : !s.sla_id ? K.pill('non protégé', 'off')
        : s.last_point ? K.pill('protégé', 'ok') : K.pill('en attente', 'info');
      const age = (s) => s.last_point ? Math.floor(Date.now() / 1000) - s.last_point.created : null;
      const row = (s) => ({ icon: 'folder-tree', tone: s.sla_id ? 'protect' : 'system', name: s.name, sub: s.unc + ' · ' + PROTO[s.protocol] + ' ' + s.version,
        cols: [['RPO', s.last_point ? K.rpo(age(s), slaN[s.sla_id] ? slaN[s.sla_id].frequency_hours : null) : '—'], ['Cohérence', s.last_point ? K.consist(s.last_point.consistency) : '—'], ['Points', String(s.points)]],
        end: [etat(s)] });
      K.master(el, {
        tools: [K.can('admin') ? K.btn('Ajouter un partage', () => K.shareForm(null, () => K.refresh()), 'btn-sm btn-primary', {}, 'plus') : null],
        groups: [{ key: 's', title: 'Partages', icon: 'folder-tree', items: shares, id: (s) => s.id, cols: 3, row,
          empty: K.empty('folder-tree', 'Aucun partage', 'Ajouter un partage NFS ou SMB d\'un NAS ou d\'un serveur de fichiers Windows, puis lui affecter un SLA.', K.can('admin') ? [K.btn('Ajouter un partage', () => K.shareForm(null, () => K.refresh()), 'btn-primary', {}, 'plus')] : null, true) }],
        detail(s) {
          const body = h('div', {}, K.loading());
          K.get('/api/v1/points?vm=' + enc(s.id)).then((pts) => {
            K.clear(body).append(
              K.summary([['Chemin', h('span', { class: 'mono-sm' }, s.unc)], ['Protocole', PROTO[s.protocol] + ' ' + s.version], s.protocol === 'smb' ? ['Compte', (s.domain ? s.domain + '\\' : '') + s.username] : null,
                ['SLA', slaN[s.sla_id] ? slaN[s.sla_id].name : K.pill('aucun', 'off')], ['Cohérence voulue', K.t((COH.find((c) => c[0] === s.consistency) || [0, s.consistency])[1])],
                ['Inclus', s.include.join(', ') || K.t('tout le partage')], ['Exclus', s.exclude.join(', ') || '—'],
                ['Dernier point', s.last_point ? K.date(s.last_point.created) : '—'], s.last_error ? ['Dernière erreur', h('span', { class: 'txt-danger' }, K.t(s.last_error))] : null]),
              K.dsection(K.t('Points de restauration ({n})', { n: pts.length }), 'history',
                pts.length ? pts.slice(0, 30).map((p) => h('div', { class: 'detail-point' },
                  h('div', { class: 'btn-row' }, h('b', {}, K.date(p.created)), K.pill(p.kind, p.kind === 'complet' ? 'info' : 'off', false), K.verifState(p.verified), h('span', { class: 'muted' }, K.consist(p.consistency))),
                  h('div', { class: 'muted' }, K.t('{f} fichiers · {t} au total · {r} relus · {s} stockés', { f: p.stats ? p.stats.files : p.files, t: K.bytes(p.provisioned), r: K.bytes(p.bytes_read), s: K.bytes(p.bytes_stored) })
                    + (p.warnings && p.warnings.changed_during_read ? ' · ' + K.t('{n} modifié(s) pendant la lecture', { n: p.warnings.changed_during_read }) : '')),
                  h('div', { class: 'btn-row' }, K.sharePointActions(p, () => K.refresh())))) : h('p', { class: 'muted' }, 'Aucun point.')));
          }).catch((e) => K.clear(body).append(K.note(e.detail || e.message, 'danger')));
          return { icon: 'folder-tree', tone: s.sla_id ? 'protect' : 'system', title: s.name, sub: s.unc, status: [etat(s)], body,
            actions: [
              K.can('operator') && s.sla_id ? K.btn('Sauvegarder maintenant', async () => {
                const r = await K.post('/api/v1/shares/' + enc(s.id) + '/backup');
                K.watchSession(r.session, K.t('Sauvegarde de {n}', { n: s.name }), { icon: 'save', onDone: () => K.refresh() });
              }, 'btn-primary', {}, 'save') : null,
              K.can('operator') ? K.btn('Tester l\'accès', () => K.shareTest(s), '', {}, 'cable') : null,
              K.can('admin') ? K.btn('Modifier', () => K.shareForm(s, () => K.refresh()), '', {}, 'pencil') : null,
              K.can('admin') ? K.btn('Supprimer', () => K.confirmDanger('Supprimer le partage', K.t('Le partage {n} ne sera plus sauvegardé ; ses points restent dans le dépôt jusqu\'à leur suppression.', { n: s.name }), s.name, async () => {
                await K.del('/api/v1/shares/' + enc(s.id)); K.toast('Partage supprimé.', 'ok'); K.refresh();
              }), 'btn-danger', {}, 'trash-2') : null].filter(Boolean) };
        },
      });
      const prot = shares.filter((s) => s.sla_id);
      el.prepend(K.pageHead(null, 'Partages NFS et SMB de NAS et de serveurs de fichiers Windows : incrémental permanent dédupliqué dans le dépôt, ACL et propriétaires conservés, cohérence par cliché VSS ou snapshot du NAS.', null,
        { stats: [[null, String(shares.length), 'partages'], [null, String(prot.length), 'protégés'], [null, String(shares.reduce((a, s) => a + s.points, 0)), 'points']] }));
    }
  };
})();
