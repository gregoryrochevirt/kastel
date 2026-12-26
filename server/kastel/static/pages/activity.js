/* kastel — suivi : sessions (sauvegardes, restaurations, tests, fichiers, nettoyage ; journal en direct), alertes,
   journal d'audit chaîné (SHA-256) et sa vérification. */
'use strict';
(function () {
  const { h } = K;
  const enc = encodeURIComponent;

  K.pages.sessions = {
    title: 'Sessions',
    async render(el, q) {
      const kind = q.get('kind') || '', state = q.get('state') || '';
      const p = new URLSearchParams({ limit: '300' });
      if (kind) p.set('kind', kind);
      if (state) p.set('state', state);
      const rows = await K.get('/api/v1/sessions?' + p.toString());
      const kSel = K.select([['', K.t('Tous les types')]].concat(Object.entries(K.KIND_LABEL).map(([k, l]) => [k, K.t(l)])), kind);
      const sSel = K.select([['', K.t('Tous les états')], ...['en attente', 'en cours', 'réussie', 'échec', 'annulée'].map((s) => [s, K.t(s)])], state);
      const apply = () => K.go('sessions?' + new URLSearchParams(Object.entries({ kind: kSel.value, state: sSel.value }).filter(([, v]) => v)).toString());
      kSel.addEventListener('change', apply); sSel.addEventListener('change', apply);
      const running = rows.filter((r) => r.state === 'en cours' || r.state === 'en attente').length;
      el.append(K.pageHead(null, 'Chaque opération de l\'appliance est une session : état, progression et journal, gardés après la fin.', null,
        { stats: [[null, String(rows.length), 'sessions affichées'], [null, String(running), 'en cours ou en attente'], [null, String(rows.filter((r) => r.state === 'échec').length), 'en échec']] }));
      el.append(h('div', { class: 'toolbar' }, K.field('Type', kSel), K.field('État', sSel)));
      el.append(K.card('Sessions', K.table([
        { label: 'Type', render: (s) => h('span', { class: 'kind-cell' }, K.icon(K.KIND_ICON[s.kind] || 'activity'), K.t(K.KIND_LABEL[s.kind] || s.kind)) },
        { label: 'Cible', key: 'target_name' },
        { label: 'Créée', render: (s) => K.date(s.created) },
        { label: 'Durée', render: (s) => s.started ? K.span((s.ended || Date.now() / 1000) - s.started) : '—' },
        { label: 'Progression', render: (s) => s.state === 'en cours' ? h('span', {}, K.bar((s.progress || 0) * 100, 'ok'), Math.round((s.progress || 0) * 100) + ' %') : '—' },
        { label: 'État', render: (s) => K.sessState(s.state) },
        { label: 'Par', key: 'actor' },
        { label: 'Erreur', render: (s) => s.error ? h('span', { class: 'txt-danger clamp3', title: K.t(s.error) }, K.t(s.error)) : null },
        { label: '', render: (s) => K.btn('Journal', () => K.watchSession(s.id, K.t(K.KIND_LABEL[s.kind] || s.kind) + ' · ' + s.target_name), 'btn-sm btn-ghost', {}, 'file-text') },
      ], rows, { empty: 'Aucune session.' }), null, 'activity'));
      const sel = (q.get('sel') || '').replace(/^s:/, '');
      if (sel) { const s = rows.find((r) => r.id === sel); K.watchSession(sel, s ? K.t(K.KIND_LABEL[s.kind] || s.kind) + ' · ' + s.target_name : 'Session'); }
      if (running) K.autoRefresh(5000);
    }
  };

  K.pages.alerts = {
    title: 'Alertes',
    async render(el, q) {
      const all = q.get('all') === '1';
      const rows = await K.get('/api/v1/alerts' + (all ? '?all=true' : ''));
      el.append(K.pageHead(null, 'Échecs de sauvegarde ou de test, RPO dépassé, dépôt ou vCenter injoignable. Une alerte acquittée réapparaît si le problème revient.',
        [h('a', { class: 'btn', href: all ? '#/alerts' : '#/alerts?all=1' }, K.icon('list'), all ? 'Problèmes en cours' : 'Historique complet')]));
      el.append(K.card(all ? 'Toutes les alertes' : 'Problèmes en cours', K.table([
        { label: 'Niveau', render: (a) => K.levelPill(a.level) },
        { label: 'Date', render: (a) => K.date(a.ts) },
        { label: 'Catégorie', render: (a) => K.ALERT_KIND[a.kind] || a.kind },
        { label: 'Objet', key: 'target' },
        { label: 'Message', key: 'message' },
        { label: '', render: (a) => a.acked ? K.pill('acquittée', 'off') : K.can('operator') ? K.btn('Acquitter', async () => {
          await K.post('/api/v1/alerts/' + a.id + '/ack'); K.loadAlerts(); K.refresh();
        }, 'btn-sm btn-ghost', {}, 'check') : null },
      ], rows, { empty: 'Aucune alerte.' }), null, 'bell'));
      if (K.can('admin')) el.append(mailCard(await K.get('/api/v1/alerts/email')));
    }
  };

  /* Alertes par e-mail (règle commune § 3.3) : serveur d'envoi, compte, destinataires, niveau, e-mail d'essai. */
  function mailCard(c) {
    const en = K.check('Envoyer chaque alerte nouvelle par e-mail', !!c.enabled);
    const prov = K.select([['relay', K.t('Relais SMTP')], ['gmail', 'Gmail'], ['microsoft365', 'Microsoft 365'], ['outlook', 'Outlook.com']], c.provider || 'relay');
    const host = K.input({ value: c.host || '', placeholder: 'smtp.exemple.lan' });
    const port = K.input({ type: 'number', min: 1, max: 65535, value: c.port || 587 });
    const secu = K.select([['starttls', 'STARTTLS'], ['tls', K.t('TLS implicite (465)')], ['none', K.t('Aucun chiffrement')]], c.security || 'starttls');
    const user = K.input({ value: c.username || '', autocomplete: 'off' });
    const pw = K.input({ type: 'password', autocomplete: 'new-password' });
    const from = K.input({ value: c.sender || '', placeholder: 'kastel@exemple.lan' });
    const to = K.input({ value: (c.recipients || []).join(', ') });
    const lvl = K.select([['warning', K.t('avertissements et erreurs')], ['error', K.t('erreurs seulement')], ['info', K.t('toutes')]], c.min_level || 'warning');
    const relais = h('div', { class: 'form-grid' }, K.field('Serveur SMTP', host), K.field('Port', port), K.field('Chiffrement', secu));
    const maj = () => { relais.hidden = prov.value !== 'relay'; };
    prov.addEventListener('change', maj); maj();
    const essai = K.input({ placeholder: K.t('destinataires enregistrés') });
    return K.card('Alertes par e-mail', h('form', { class: 'form', onsubmit: async (e) => {
      e.preventDefault();
      await K.put('/api/v1/alerts', { enabled: en.input.checked, provider: prov.value, host: host.value.trim(), port: +port.value, security: secu.value,
        username: user.value.trim(), password: pw.value || null, sender: from.value.trim(), recipients: K.lines(to.value), min_level: lvl.value });
      K.toast('Envoi des alertes enregistré.', 'ok'); K.refresh();
    } }, en.el,
    h('div', { class: 'form-grid' }, K.field('Serveur d\'envoi', prov), K.field('Niveau minimal', lvl)), relais,
    h('div', { class: 'form-grid' }, K.field('Compte SMTP', user, 'Vide : relais sans authentification.'),
      K.field('Mot de passe SMTP', pw, c.password_set ? K.t('Enregistré (laisser vide pour le garder)') : K.t('Absent')),
      K.field('Expéditeur', from), K.field('Destinataires', to, 'Séparés par des virgules (20 au plus).')),
    c.provider === 'gmail' || c.provider === 'microsoft365' || c.provider === 'outlook' ? K.note('Gmail, Microsoft 365, Outlook.com : mot de passe d\'application (compte avec double authentification) ; OAuth 2.0 non pris en charge dans cette version.', 'info') : null,
    h('div', { class: 'btn-row' }, h('button', { class: 'btn btn-primary', type: 'submit' }, K.icon('save'), 'Enregistrer')),
    h('div', { class: 'sep' }),
    h('div', { class: 'form-grid' }, K.field('E-mail d\'essai à', essai, 'Vide : destinataires enregistrés.')),
    h('div', { class: 'btn-row' }, K.btn('Envoyer un e-mail d\'essai', async () => {
      const r = await K.post('/api/v1/alerts/test', { to: essai.value.trim() || null });
      K.toast(K.t('E-mail d\'essai envoyé à {d} par {s}.', { d: r.recipients.join(', '), s: r.server }), 'ok', 7000);
    }, '', {}, 'send'))), null, 'mail');
  }

  K.pages.audit = {
    title: 'Journal d\'audit',
    async render(el) {
      const rows = await K.get('/api/v1/audit?limit=1000');
      const res = h('div');
      el.append(K.pageHead(null, 'Toute action (connexion, sauvegarde, restauration, téléchargement, réglage) est consignée ; chaque ligne porte l\'empreinte SHA-256 de la précédente.',
        [K.btn('Vérifier la chaîne', async () => {
          const r = await K.get('/api/v1/audit/verify');
          K.clear(res).append(r.ok ? K.note(K.t('Chaîne intacte : {n} entrées vérifiées.', { n: r.lines }), 'ok')
            : K.note(K.t('Chaîne rompue à l\'entrée n° {i} ({n} entrées lues).', { i: r.broken_at, n: r.lines }), 'danger'));
        }, '', {}, 'shield-check')]), res);
      el.append(K.card(K.t('Dernières entrées ({n})', { n: rows.length }), K.table([
        { label: 'Date', render: (a) => K.date(a.ts) },
        { label: 'Acteur', key: 'actor' },
        { label: 'Adresse', render: (a) => h('span', { class: 'mono-sm' }, a.ip) },
        { label: 'Action', render: (a) => h('span', { class: 'mono-sm' }, a.action) },
        { label: 'Objet', key: 'target' },
        { label: 'Résultat', render: (a) => K.pill(a.result, a.result === 'ok' ? 'ok' : a.result === 'refusé' ? 'danger' : 'warn', false) },
        { label: 'Détails', render: (a) => a.details && a.details !== '{}' ? h('span', { class: 'mono-sm wrap' }, a.details.length > 160 ? a.details.slice(0, 160) + '…' : a.details) : null },
      ], rows, { compact: true, empty: 'Aucune entrée.' }), null, 'scroll-text'));
    }
  };
})();
