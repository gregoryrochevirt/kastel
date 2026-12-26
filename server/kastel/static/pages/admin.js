/* kastel — administration (règle commune docs/socle-administration-applis.md) : Accès & sécurité (OIDC, Active
   Directory, comptes locaux, jetons d'API, SSH, plugin), Réglages, Système, Mises à jour, Configuration, Journaux. */
'use strict';
(function () {
  const { h } = K;
  const enc = encodeURIComponent;
  const ROLES = [['reader', 'lecture seule'], ['operator', 'opérateur'], ['admin', 'administrateur']];
  const roleOpts = () => ROLES.map(([v, l]) => [v, K.t(l)]);

  function showSecret(title, r, user) {
    K.modal(title, h('div', { class: 'form' },
      K.note(K.t('Le compte {u} se connecte avec son mot de passe et le code TOTP de cette application d\'authentification. Ce secret n\'est affiché qu\'une fois.', { u: user }), 'warn'),
      h('div', { class: 'form-row' }, K.qr(r.qr_svg), h('div', { class: 'form' }, K.field('Secret TOTP', h('code', { class: 'mono qr-secret' }, r.secret.replace(/(.{4})(?=.)/g, '$1 '))), K.advanced('URI otpauth', h('code', { class: 'mono wrap' }, r.uri))))),
    [{ label: 'Fermer', kind: 'btn-primary' }], { wide: true, icon: 'shield-check', tone: 'system' });
  }

  function addUser() {
    const user = K.input({ autocomplete: 'off' });
    const pw = K.input({ type: 'password', autocomplete: 'new-password' });
    const role = K.select(roleOpts(), 'operator');
    K.modal('Nouveau compte local', h('div', { class: 'form' },
      h('div', { class: 'form-grid' }, K.field('Identifiant', user, 'minuscules, chiffres, _ - (3 à 32)'), K.field('Rôle', role)),
      K.field('Mot de passe', pw, '12 caractères minimum'),
      K.note('Lecture seule : consultation. Opérateur : sauvegardes, restaurations, tests, affectation des SLA. Administrateur : tout (vCenter, dépôts, SLA, comptes, réglages).', 'info')), [
      { label: 'Annuler', kind: 'btn-ghost' },
      { label: 'Créer', kind: 'btn-primary', icon: 'user-plus', action: async () => {
        const r = await K.post('/api/v1/access/local', { username: user.value.trim(), password: pw.value, role: role.value });
        K.refresh(); showSecret('Double authentification du compte', r, user.value.trim());
      } }], { icon: 'user-plus', tone: 'system' });
  }

  function addToken() {
    const name = K.input({ maxlength: 64 });
    const role = K.select(roleOpts(), 'reader');
    const days = K.input({ type: 'number', min: 1, max: 730, value: 90 });
    K.modal('Nouveau jeton d\'API', h('div', { class: 'form' },
      h('div', { class: 'form-grid' }, K.field('Nom', name, 'ex. supervision, ansible'), K.field('Rôle', role), K.field('Validité (jours)', days)),
      K.note(h('span', {}, 'En-tête à envoyer : ', h('code', {}, 'Authorization: Bearer <jeton>'), '. Le jeton n\'est affiché qu\'une fois.'), 'info')), [
      { label: 'Annuler', kind: 'btn-ghost' },
      { label: 'Créer', kind: 'btn-primary', icon: 'key-round', action: async () => {
        const r = await K.post('/api/v1/access/tokens', { name: name.value.trim(), role: role.value, days: +days.value });
        K.refresh();
        const code = h('code', { class: 'mono wrap' }, r.token);
        K.modal('Jeton créé', h('div', { class: 'form' }, K.note('Copier le jeton maintenant : il ne sera plus affiché.', 'warn'), code), [
          { label: 'Copier', kind: '', icon: 'copy', close: false, action: async () => { try { await navigator.clipboard.writeText(r.token); K.toast('Copié.', 'ok'); } catch (_) { K.toast('Copie impossible : sélectionner le texte.', 'warn'); } return true; } },
          { label: 'Fermer', kind: 'btn-primary' }], { icon: 'key-round', tone: 'system' });
      } }], { icon: 'key-round', tone: 'system' });
  }

  function oidcForm(s) {
    const c = s.oidc;
    const en = K.check('Connexion OIDC active', !!c.enabled);
    const iss = K.input({ value: c.issuer || '' });
    const cid = K.input({ value: c.client_id || 'kastel' });
    const sec = K.input({ type: 'password', autocomplete: 'new-password' });
    const gc = K.input({ value: c.groups_claim || 'groups' });
    const uc = K.input({ value: c.username_claim || 'preferred_username' });
    const sc = K.input({ value: c.scopes || 'openid profile email' });
    const pub = K.input({ value: c.public_url || '' });
    const r = c.roles || {};
    const ra = K.input({ value: (r.admin || []).join(', ') }), ro = K.input({ value: (r.operator || []).join(', ') }), rr = K.input({ value: (r.reader || []).join(', ') });
    return K.card('Fournisseur OIDC (Keycloak, Entra ID, Authentik…)', h('form', { class: 'form', onsubmit: async (e) => {
      e.preventDefault();
      await K.put('/api/v1/access/oidc', { enabled: en.input.checked, issuer: iss.value.trim(), client_id: cid.value.trim(), client_secret: sec.value || null,
        groups_claim: gc.value.trim(), username_claim: uc.value.trim(), scopes: sc.value.trim(), public_url: pub.value.trim(),
        roles: { admin: K.lines(ra.value), operator: K.lines(ro.value), reader: K.lines(rr.value) } });
      K.toast('Réglages OIDC enregistrés.', 'ok'); K.refresh();
    } }, en.el,
    h('div', { class: 'form-grid' }, K.field('Émetteur (issuer)', iss, 'https://sso.exemple.fr/realms/infra'), K.field('Identifiant du client', cid),
      K.field('Secret du client', sec, s.oidc_secret_set ? K.t('Enregistré (laisser vide pour le garder)') : K.t('Absent')), K.field('URL publique de kastel', pub, 'https://kastel.exemple.fr (adresse de retour)')),
    K.advanced('Revendications', h('div', { class: 'form-grid' }, K.field('Revendication des groupes', gc), K.field('Revendication de l\'identifiant', uc), K.field('Portées', sc))),
    h('div', { class: 'label-upper' }, 'Groupes → rôles (séparés par des virgules)'),
    h('div', { class: 'form-grid' }, K.field('Administrateurs', ra), K.field('Opérateurs', ro), K.field('Lecture seule', rr)),
    h('div', { class: 'btn-row' }, h('button', { class: 'btn btn-primary', type: 'submit' }, K.icon('save'), 'Enregistrer'),
      K.btn('Tester', async () => { const t = await K.post('/api/v1/access/oidc/test', {}); K.toast(K.t('Fournisseur joint : {i}', { i: t.issuer }), 'ok'); }, '', {}, 'cable'))), null, 'key-round');
  }

  /* Active Directory (LDAPS) : serveurs, base, compte de liaison, autorité, groupes → rôles, essai. */
  function adForm(c) {
    const en = K.check('Connexion Active Directory active', !!c.enabled);
    const srv = K.input({ value: (c.servers || []).join(', '), placeholder: 'ldaps://dc01.exemple.lan:636' });
    const base = K.input({ value: c.base_dn || '', placeholder: 'DC=exemple,DC=lan' });
    const bind = K.input({ value: c.bind_dn || '', placeholder: 'svc-kastel@exemple.lan' });
    const bpw = K.input({ type: 'password', autocomplete: 'new-password' });
    const attr = K.select([['sAMAccountName', 'sAMAccountName'], ['userPrincipalName', 'userPrincipalName'], ['uid', 'uid'], ['mail', 'mail']], c.user_attr || 'sAMAccountName');
    const stls = K.check('StartTLS (serveurs ldap://)', !!c.starttls);
    const vtls = K.check('Vérifier le certificat de l\'annuaire', c.verify_tls !== false);
    const ca = h('textarea', { class: 'input mono-sm', rows: 4, spellcheck: 'false', 'aria-label': 'Certificat de l\'autorité (PEM)' }, c.ca_pem || '');
    const r = c.roles || {};
    const ra = K.input({ value: (r.admin || []).join(', ') }), ro = K.input({ value: (r.operator || []).join(', ') }), rr = K.input({ value: (r.reader || []).join(', ') });
    const tu = K.input({ autocomplete: 'off' }), tp = K.input({ type: 'password', autocomplete: 'off' });
    const res = h('div');
    const corps = () => ({ enabled: en.input.checked, servers: K.lines(srv.value), base_dn: base.value.trim(), bind_dn: bind.value.trim(),
      bind_password: bpw.value || null, user_attr: attr.value, starttls: stls.input.checked, verify_tls: vtls.input.checked, ca_pem: ca.value.trim(),
      roles: { admin: K.lines(ra.value), operator: K.lines(ro.value), reader: K.lines(rr.value) } });
    return K.card('Active Directory (LDAPS)', h('form', { class: 'form', onsubmit: async (e) => {
      e.preventDefault();
      await K.put('/api/v1/access/ad', corps());
      K.toast('Réglages Active Directory enregistrés.', 'ok'); K.refresh();
    } }, en.el,
    h('div', { class: 'form-grid' }, K.field('Serveurs', srv, 'ldaps://dc01.exemple.lan:636, plusieurs séparés par des virgules (le premier qui répond).'),
      K.field('Base de recherche', base), K.field('Compte de liaison', bind, 'DN ou UPN d\'un compte de service en lecture seule.'),
      K.field('Mot de passe du compte de liaison', bpw, c.bind_password_set ? K.t('Enregistré (laisser vide pour le garder)') : K.t('Absent'))),
    K.advanced('Connexion et certificat', h('div', { class: 'form' }, h('div', { class: 'form-grid' }, K.field('Attribut de l\'identifiant', attr)), stls.el, vtls.el,
      K.field('Certificat de l\'autorité (PEM)', ca, 'Vide : magasin de certificats du système.'))),
    h('div', { class: 'label-upper' }, 'Groupes → rôles (séparés par des virgules ; groupes imbriqués compris)'),
    h('div', { class: 'form-grid' }, K.field('Administrateurs', ra), K.field('Opérateurs', ro), K.field('Lecture seule', rr)),
    h('div', { class: 'btn-row' }, h('button', { class: 'btn btn-primary', type: 'submit' }, K.icon('save'), 'Enregistrer')),
    h('div', { class: 'sep' }), h('div', { class: 'label-upper' }, 'Tester'),
    h('div', { class: 'form-grid' }, K.field('Identifiant d\'essai (facultatif)', tu), K.field('Mot de passe d\'essai', tp)),
    h('div', { class: 'btn-row' }, K.btn('Tester', async () => {
      K.clear(res).append(K.loading('Liaison à l\'annuaire…'));
      try {
        const t = await K.post('/api/v1/access/ad/test', { username: tu.value.trim() || null, password: tp.value || null });
        K.clear(res).append(K.note(K.t('Annuaire joint : {s} ({ms} ms), compte de liaison accepté.', { s: t.server || '?', ms: t.ms }), 'ok'),
          t.user ? K.summary([['Utilisateur', t.user], ['Rôle', t.role ? K.t(K.ROLE_LABEL[t.role]) : K.pill('aucun groupe autorisé', 'warn')], ['Groupes', (t.groups || []).join(', ') || '—']]) : null);
      } catch (e) { K.clear(res).append(K.note(e.detail || e.message, 'danger')); }
    }, '', {}, 'cable')), res), null, 'building-2');
  }

  K.pages.access = {
    title: 'Accès & sécurité',
    async render(el) {
      const a = await K.get('/api/v1/access');
      const s = { oidc: a.oidc, oidc_secret_set: a.oidc_secret_set };
      el.append(K.pageHead(null, 'Connexion par Keycloak (OIDC), Active Directory (LDAPS) ou comptes locaux de secours (mot de passe, TOTP facultatif), jetons d\'API nominatifs ; trois rôles.'));
      const ligne = (nom, actif, txt, toujours) => h('div', { class: 'sum-row' }, h('dt', {}, nom),
        h('dd', {}, toujours ? K.pill('toujours actif', 'ok', 'lock') : actif ? K.pill('actif', 'ok') : K.pill('inactif', 'off'), ' ', h('span', { class: 'hint' }, txt)));
      el.append(K.card('Méthodes d\'accès', h('dl', { class: 'summary' },
        ligne('Keycloak (OIDC)', a.methods.oidc, K.t('réglage ci-dessous')),
        ligne('Active Directory (LDAPS)', a.methods.ad, K.t('réglage ci-dessous')),
        ligne('Comptes locaux', true, K.t('secours, non désactivable'), true)), null, 'shield-check'));
      el.append(oidcForm(s));
      el.append(adForm(a.ad));
      el.append(K.card('Comptes locaux', h('div', {}, K.table([
        { label: 'Identifiant', render: (u) => h('span', { class: 'btn-row' }, K.icon('user', 'ico-sm'), h('b', {}, u.username)) },
        { label: 'Rôle', render: (u) => K.t(K.ROLE_LABEL[u.role] || u.role) },
        { label: 'TOTP', render: (u) => u.totp ? K.pill('oui', 'ok', 'shield-check') : K.pill('non', 'off') },
        { label: 'Dernière connexion', render: (u) => K.date(u.last_login) },
        { label: 'État', render: (u) => u.disabled ? K.pill('inactif', 'off') : K.pill('actif', 'ok') },
        { label: '', render: (u) => h('span', { class: 'btn-row' },
          K.btn('Réinitialiser le TOTP', () => K.confirmDanger('Réinitialiser le TOTP', K.t('Un nouveau secret est créé pour {u} : l\'ancienne application d\'authentification ne fonctionnera plus.', { u: u.username }), u.username, async () => {
            const r = await K.post('/api/v1/access/local/' + enc(u.username) + '/totp', {}); K.refresh(); showSecret('Double authentification du compte', r, u.username);
          }), 'btn-sm', {}, 'rotate-ccw'),
          u.username === K.me.name ? K.pill('vous', 'info', 'user') : K.btn('Supprimer', () => K.confirmDanger('Supprimer le compte', K.t('Le compte {u} ne pourra plus se connecter.', { u: u.username }), u.username, async () => {
            await K.del('/api/v1/access/local/' + enc(u.username)); K.toast('Compte supprimé.', 'ok'); K.refresh();
          }), 'btn-sm btn-danger', {}, 'trash-2')) },
      ], a.local)), [K.btn('Nouveau compte', addUser, 'btn-sm', {}, 'user-plus')], 'users'));
      el.append(K.card('Jetons d\'API', K.table([
        { label: 'Nom', render: (t) => h('b', {}, t.name) },
        { label: 'Rôle', render: (t) => K.t(K.ROLE_LABEL[t.role] || t.role) },
        { label: 'Expire le', render: (t) => t.expires < Date.now() / 1000 ? K.pill(K.t('expiré le {d}', { d: K.date(t.expires) }), 'warn') : K.date(t.expires) },
        { label: 'Dernier usage', render: (t) => K.date(t.last_used) },
        { label: 'Créé par', key: 'actor' },
        { label: '', render: (t) => K.btn('Révoquer', async () => { await K.del('/api/v1/access/tokens/' + enc(t.id)); K.toast('Jeton révoqué.', 'ok'); K.refresh(); }, 'btn-sm btn-danger', {}, 'trash-2') },
      ], a.tokens, { empty: 'Aucun jeton.' }), [K.btn('Nouveau jeton', addToken, 'btn-sm', {}, 'key-round')], 'key-round'));
      const ssh = a.ssh || { keys: [] };
      el.append(K.card('Accès SSH de maintenance', h('div', { class: 'form' },
        K.note(ssh.keys.length ? K.t('Service SSH {e}, compte {c} ; clé posée par la propriété OVF kastel.ssh_key (redéploiement ou fichier authorized_keys pour la changer).', { e: K.t(ssh.enabled ? 'actif' : 'arrêté'), c: ssh.account })
          : K.t('Aucune clé : service SSH fermé. La propriété OVF kastel.ssh_key l\'ouvre au démarrage.'), 'info'),
        ssh.keys.length ? K.table([{ label: 'Type', key: 'type' }, { label: 'Empreinte', render: (k) => h('span', { class: 'mono-sm' }, k.fingerprint) }, { label: 'Commentaire', key: 'comment' }], ssh.keys, { compact: true }) : null), null, 'terminal'));
      el.append(await pluginCard());
    }
  };

  /* ------------------------------------------------------------------ plugin du vSphere Client (extension vCenter) */
  async function pluginCard() {
    const body = h('div', { class: 'form' });
    const card = K.card('Plugin du vSphere Client', body, null, 'puzzle');
    const vcs = await K.get('/api/v1/vcenters');
    if (!vcs.length) { body.append(K.empty('server', 'Aucun vCenter', 'Ajouter d\'abord un vCenter.', null, true)); return card; }
    const vcSel = K.select(vcs.map((v) => [v.id, v.name || v.host]), vcs[0].id);
    const url = K.input({ autocomplete: 'off' });
    const etat = h('div');
    const charger = async () => {
      K.clear(etat).append(K.loading('Lecture de l\'état dans vCenter…'));
      let st;
      try { st = await K.get('/api/v1/plugin?vcenter_id=' + encodeURIComponent(vcSel.value)); } catch (e) {
        K.clear(etat).append(K.note(K.t('État illisible : {e}', { e: e.detail || e.message }), 'danger')); return;
      }
      if (!url.value && st.settings && st.settings.public_url) url.value = st.settings.public_url;
      if (st.error) { K.clear(etat).append(K.note(K.t('État illisible : {e}', { e: K.t(st.error) }), 'warn')); return; }
      K.clear(etat).append(K.summary([
        ['vCenter', st.vcenter],
        ['État', st.registered ? K.pill('enregistré', 'ok') : K.pill('non enregistré', 'off')],
        ['Version', st.registered ? (st.version + (st.current ? '' : ' ' + K.t('(différente de l\'appliance : réenregistrer)'))) : '—'],
        ['URL du manifeste', st.url ? h('span', { class: 'mono-sm wrap' }, st.url) : '—'],
        ['Empreinte du certificat', st.thumbprint ? h('span', { class: 'mono-sm wrap' }, st.thumbprint) : '—'],
      ]), h('div', { class: 'btn-row' },
        K.btn(st.registered ? 'Réenregistrer' : 'Enregistrer dans vCenter', async () => {
          const r = await K.post('/api/v1/plugin/register', { vcenter_id: vcSel.value, public_url: url.value.trim() || null });
          K.toast(K.t('Plugin {a} dans {v} : les sessions du vSphere Client le chargent à la prochaine connexion.', { a: K.t(r.action), v: r.vcenter }), 'ok');
          await charger();
        }, 'btn-primary', {}, 'cable'),
        st.registered ? K.btn('Retirer de vCenter', () => {
          K.confirmDanger('Retirer le plugin', K.t('Le plugin kastel disparaîtra du vSphere Client de {v}. Les SLA et les sauvegardes ne changent pas.', { v: st.vcenter }), st.vcenter, async () => {
            await K.post('/api/v1/plugin/unregister', { vcenter_id: vcSel.value });
            K.toast('Plugin retiré.', 'ok');
            await charger();
          });
        }, 'btn-danger', {}, 'unplug') : null));
    };
    vcSel.addEventListener('change', charger);
    body.append(K.note('Ajoute au vSphere Client un onglet kastel (VM, dossiers, centres de données) : SLA effectif, points, sauvegarde et restauration, selon les privilèges vCenter de l\'utilisateur.', 'info'),
      h('div', { class: 'form-grid' }, K.field('vCenter', vcSel),
        K.field('URL publique de kastel', url, 'Adresse où le vSphere Client joint l\'appliance (https://nom[:port]). Vide : adresse du certificat de l\'appliance.')),
      etat);
    charger();
    return card;
  }

  K.pages.settings = {
    title: 'Réglages',
    async render(el) {
      const s = await K.get('/api/v1/settings');
      el.append(K.pageHead(null, 'Réglages propres à kastel : reflet des SLA dans vCenter par étiquettes et adresse du code source.'));
      const tags = K.check('Étiqueter chaque VM protégée dans vCenter (catégorie kastel-sla, une étiquette par SLA)', !!s.tag_sync, {},
        'Le SLA effectif de chaque VM est ainsi visible dans le vSphere Client et le plugin kastel.');
      tags.input.addEventListener('change', async () => {
        try { await K.put('/api/v1/settings/tag-sync', { enabled: tags.input.checked }); K.toast('Réglage enregistré.', 'ok'); } catch (e) { K.err(e); }
      });
      el.append(K.card('Étiquettes vCenter', h('div', { class: 'form' }, tags.el), null, 'tag'));
      const ab = await K.get('/api/v1/about');
      const src = K.input({ value: ab.source_url, autocomplete: 'off' });
      el.append(K.card('Code source (AGPL §13)', h('form', { class: 'form', onsubmit: async (e) => {
        e.preventDefault();
        await K.put('/api/v1/settings/about', { source_url: src.value.trim() });
        K.toast('Adresse du code source enregistrée.', 'ok'); K.refresh();
      } }, K.note('Adresse affichée dans « À propos » : la licence AGPL-3.0-or-later donne à tout utilisateur de l\'appliance par le réseau le droit d\'obtenir le code source correspondant, modifications comprises.', 'info'),
      h('div', { class: 'form-grid' }, K.field('Adresse du code source', src, 'URL https ; vide : dépôt public de kastel.')),
      h('div', { class: 'btn-row' }, h('button', { class: 'btn btn-primary', type: 'submit' }, K.icon('save'), 'Enregistrer'))), null, 'scroll-text'));
    }
  };

  /* ------------------------------------------------------------------ système (règle commune § 3.3) */
  const octets = (n) => n ? K.num(n / 1073741824, 1) + ' Gio' : '—';
  K.pages.system = {
    title: 'Système',
    async render(el) {
      const s = await K.get('/api/v1/system');
      const net = s.network || {}, cert = s.certificate || {};
      el.append(K.pageHead(null, 'Machine, nom d\'hôte, heure et NTP, réseau de management, certificat HTTPS et alimentation de l\'appliance.'));
      el.append(K.card('Machine', K.summary([['Nom d\'hôte', s.hostname], ['Système', s.os], ['Version', 'kastel ' + s.version], ['Moteur de données', s.engine || '—'],
        ['En service depuis', s.uptime_s ? K.span(s.uptime_s) : '—'], ['Charge', s.load ? s.load.map((x) => K.num(x, 2)).join(' · ') : '—'],
        ['Mémoire', s.mem_total ? K.t('{l} libres sur {t}', { l: octets(s.mem_available), t: octets(s.mem_total) }) : '—'],
        ['Heure', h('span', {}, K.date(s.time), ' ', s.ntp_synchronized === true ? K.pill('synchronisée', 'ok') : s.ntp_synchronized === false ? K.pill('non synchronisée', 'warn') : null)],
        ['Fuseau', s.timezone || '—'], ['Serveurs NTP', (s.ntp || []).join(', ') || K.t('serveurs du DHCP')]]), null, 'server-cog'));
      if (!K.can('admin')) return;
      // ---------------------------------------------------------- réglages de la machine
      const hn = K.input({ value: s.hostname || '', maxlength: 63 });
      const tz = K.input({ value: s.timezone || 'Europe/Paris', maxlength: 64 });
      const ntp = K.input({ value: (s.ntp || []).join(', ') });
      el.append(K.card('Réglages de la machine', h('form', { class: 'form', onsubmit: async (e) => {
        e.preventDefault();
        await K.put('/api/v1/system/host', { hostname: hn.value.trim(), timezone: tz.value.trim(), ntp: K.lines(ntp.value) });
        K.toast('Réglages de la machine enregistrés.', 'ok'); K.refresh();
      } }, h('div', { class: 'form-grid' }, K.field('Nom d\'hôte', hn, 'minuscules, chiffres et -'), K.field('Fuseau horaire', tz, 'ex. Europe/Paris, UTC'),
        K.field('Serveurs NTP', ntp, 'Séparés par des virgules ; vide : serveurs du DHCP.')),
      h('div', { class: 'btn-row' }, h('button', { class: 'btn btn-primary', type: 'submit' }, K.icon('save'), 'Enregistrer'))), null, 'settings'));
      // ---------------------------------------------------------- réseau
      const nc = s.network_config || {};
      const mode = K.select([['dhcp', 'DHCP'], ['static', K.t('Adresse fixe')]], nc.mode || (net.address && !nc.mode ? 'dhcp' : 'dhcp'));
      const ip = K.input({ value: nc.address || net.address || '', placeholder: '192.0.2.20/24' });
      const gw = K.input({ value: nc.gateway || net.gateway || '' });
      const dns = K.input({ value: (nc.dns || net.dns || []).join(', ') });
      const dom = K.input({ value: nc.domain || net.domain || '' });
      el.append(K.card('Réseau', h('form', { class: 'form', onsubmit: (e) => {
        e.preventDefault();
        K.confirmDanger('Changer le réseau', 'La carte de management est reconfigurée tout de suite : si l\'adresse change, rouvrir l\'interface à la nouvelle adresse.', 'reseau', async () => {
          await K.put('/api/v1/system/network', { mode: mode.value, address: ip.value.trim() || null, gateway: gw.value.trim() || null, dns: K.lines(dns.value), domain: dom.value.trim() || null });
          K.toast('Réseau enregistré.', 'ok');
        });
      } }, K.summary([['Adresse actuelle', net.address], ['Passerelle', net.gateway], ['DNS', (net.dns || []).join(', ')], ['Domaine', net.domain]]),
      h('div', { class: 'form-grid' }, K.field('Mode', mode), K.field('Adresse/préfixe', ip), K.field('Passerelle', gw), K.field('DNS', dns, 'Séparés par des virgules.'), K.field('Domaine de recherche', dom)),
      h('div', { class: 'btn-row' }, h('button', { class: 'btn btn-primary', type: 'submit' }, K.icon('save'), 'Enregistrer'))), null, 'network'));
      // ---------------------------------------------------------- certificat HTTPS
      const crt = h('textarea', { class: 'input mono-sm', rows: 5, spellcheck: 'false', 'aria-label': 'Certificat (PEM)' });
      const key = h('textarea', { class: 'input mono-sm', rows: 5, spellcheck: 'false', 'aria-label': 'Clé privée (PEM)' });
      el.append(K.card('Certificat HTTPS', h('div', { class: 'form' },
        K.summary([['Sujet', cert.subject], ['Émetteur', cert.self_signed ? h('span', {}, cert.issuer, ' ', K.pill('autosigné', 'off')) : cert.issuer],
          ['Validité', cert.not_after ? K.t('du {a} au {b}', { a: K.date(cert.not_before), b: K.date(cert.not_after) }) : '—'],
          ['Noms', (cert.names || []).join(', ')], ['Empreinte SHA-256', h('span', { class: 'mono-sm wrap' }, cert.sha256 || '—')]]),
        K.advanced('Importer un certificat', h('div', { class: 'form' }, K.field('Certificat et chaîne (PEM)', crt), K.field('Clé privée (PEM, sans phrase de passe)', key),
          h('div', { class: 'btn-row' }, K.btn('Importer', async () => {
            await K.put('/api/v1/system/tls', { certificate: crt.value, key: key.value });
            K.toast('Certificat importé : le service redémarre, recharger la page.', 'ok', 9000);
          }, 'btn-primary', {}, 'upload')))),
        h('div', { class: 'btn-row' }, K.btn('Régénérer l\'autosigné', () => K.confirmDanger('Régénérer le certificat', 'Un nouveau certificat autosigné remplace le certificat actuel ; le navigateur et le plugin du vSphere Client devront accepter la nouvelle empreinte.', 'certificat', async () => {
          await K.post('/api/v1/system/tls/selfsigned', {});
          K.toast('Certificat régénéré : le service redémarre, recharger la page.', 'ok', 9000);
        }), '', {}, 'rotate-ccw'))), null, 'lock-keyhole'));
      // ---------------------------------------------------------- alimentation
      const power = (action, titre, msg) => () => K.confirmDanger(titre, msg, s.hostname, async (_n, totp) => {
        await K.post('/api/v1/system/power', { action, totp: totp || null });
        K.toast(action === 'reboot' ? 'Redémarrage dans quelques secondes.' : 'Arrêt dans quelques secondes.', 'ok', 9000);
      });
      el.append(K.card('Alimentation', h('div', { class: 'form' }, K.note('Refusé pendant une session en cours (sauvegarde, restauration, test).', 'info'),
        h('div', { class: 'btn-row' }, K.btn('Redémarrer', power('reboot', 'Redémarrer l\'appliance', 'L\'interface et les sauvegardes planifiées sont indisponibles pendant le redémarrage.'), '', {}, 'rotate-ccw'),
          K.btn('Éteindre', power('poweroff', 'Éteindre l\'appliance', 'Plus aucune sauvegarde ne tourne tant que la VM n\'est pas rallumée.'), 'btn-danger', {}, 'power'))), null, 'power'));
    }
  };

  /* ------------------------------------------------------------------ mises à jour */
  K.pages.updates = {
    title: 'Mises à jour',
    async render(el) {
      const s = await K.get('/api/v1/updates');
      el.append(K.pageHead(null, 'Mise à jour par fichier kastel-<version>.kastel (empreintes contrôlées, retour automatique à la version précédente en cas d\'échec).'));
      const dem = s.update && s.update.demande;
      const dispo = h('span', {}, '—');
      el.append(K.card('Version', h('div', { class: 'form' }, K.summary([['Version installée', 'kastel ' + s.version], ['Moteur de données', s.engine || '—'], ['Disponible', dispo],
        ['Notes de version', h('a', { href: s.releases, target: '_blank', rel: 'noopener' }, s.releases)]]),
      h('div', { class: 'btn-row' }, K.btn('Vérifier', async () => {
        const r = await K.post('/api/v1/updates/check', {});
        K.clear(dispo).append(r.latest ? (r.newer ? K.pill(K.t('version {v} disponible', { v: r.latest }), 'warn', 'circle-arrow-up') : K.pill(K.t('à jour ({v})', { v: r.latest }), 'ok')) : K.t(r.error || 'inconnue'));
      }, '', {}, 'refresh-cw'))), null, 'circle-arrow-up'));
      if (!K.can('admin')) return;
      const file = h('input', { type: 'file', class: 'input', accept: '.kastel', 'aria-label': 'Fichier de mise à jour' });
      el.append(K.card('Appliquer une mise à jour', h('div', { class: 'form' },
        dem ? (dem.erreur ? K.note(K.t('Dernière mise à jour ({v}) en échec : {e}', { v: dem.version || '?', e: dem.erreur }), 'danger')
          : dem.etat === 'termine' ? K.note(K.t('Dernière mise à jour : version {v} installée le {d} (précédente : {p}).', { v: dem.version || '?', d: K.date(dem.fin), p: dem.precedente || '—' }), 'ok')
            : K.note(K.t('Mise à jour vers {v} en cours.', { v: dem.version || '?' }), 'info')) : null,
        K.summary([['Source', K.t('Fichier déposé (.kastel téléchargé depuis les releases)')]]),
        K.field('Fichier kastel-<version>.kastel', file),
        h('div', { class: 'btn-row' }, K.btn('Envoyer et installer', async () => {
          const f = file.files && file.files[0];
          if (!f) { K.toast('Choisir le fichier .kastel.', 'error'); return; }
          const res = await fetch('/api/v1/updates/upload?filename=' + enc(f.name), { method: 'POST', credentials: 'same-origin',
            headers: { 'Content-Type': 'application/octet-stream', 'X-CSRF-Token': K.me.csrf }, body: f });
          let d = null; try { d = await res.json(); } catch (_) { d = null; }
          if (!res.ok) throw new K.ApiError(res.status, (d && d.detail) || 'HTTP ' + res.status);
          K.toast(K.t('Version {v} déposée : installation et redémarrage du service en cours.', { v: d.version }), 'ok', 9000);
        }, 'btn-primary', {}, 'upload'))), null, 'upload'));
    }
  };

  /* ------------------------------------------------------------------ journaux : syslog distant, paquet support */
  K.pages.logs = {
    title: 'Journaux',
    async render(el) {
      const sl = await K.get('/api/v1/logs/syslog');
      el.append(K.pageHead(null, 'Envoi du journal d\'audit vers un serveur syslog distant et paquet de logs pour le support.'));
      const host = K.input({ value: sl.host || '' });
      const port = K.input({ type: 'number', min: 1, max: 65535, value: sl.port || 514 });
      const proto = K.select([['udp', 'UDP'], ['tcp', 'TCP']], sl.protocol || 'udp');
      el.append(K.card('Serveur syslog distant (RFC 5424)', h('form', { class: 'form', onsubmit: async (e) => {
        e.preventDefault();
        await K.put('/api/v1/logs/syslog', { host: host.value.trim(), port: +port.value, protocol: proto.value });
        K.toast(host.value.trim() ? 'Envoi syslog enregistré.' : 'Envoi syslog désactivé.', 'ok'); K.refresh();
      } }, h('div', { class: 'form-grid' }, K.field('Serveur', host, 'Vide : pas d\'envoi.'), K.field('Port', port), K.field('Protocole', proto)),
      h('div', { class: 'btn-row' }, h('button', { class: 'btn btn-primary', type: 'submit' }, K.icon('save'), 'Enregistrer'),
        K.btn('Message d\'essai', async () => { const r = await K.post('/api/v1/logs/syslog/test', {}); K.toast(K.t('Message d\'essai envoyé à {s}.', { s: r.server }), 'ok'); }, '', {}, 'send'))), null, 'scroll-text'));
      el.append(K.card('Paquet de logs pour le support', h('div', { class: 'form' },
        K.note('Archive tar.gz : journaux des services kastel (7 jours), état du premier démarrage, réglages sans aucun secret, contrôle de la chaîne d\'audit, réseau, disques, heure.', 'info'),
        h('div', { class: 'btn-row' }, K.btn('Télécharger', async () => { await download('/api/v1/logs/bundle', null, 'kastel-support.tar.gz'); K.toast('Paquet téléchargé.', 'ok'); }, 'btn-primary', {}, 'download'))), null, 'file-text'));
    }
  };

  /* ------------------------------------------------------------------ fichier de configuration (kastel-config) */
  async function download(url, init, fallbackName) {
    const res = await fetch(url, Object.assign({ credentials: 'same-origin' }, init || {}));
    if (!res.ok) { let d = 'HTTP ' + res.status; try { d = (await res.json()).detail || d; } catch (_) { /* corps non JSON */ } throw new K.ApiError(res.status, d); }
    const cd = res.headers.get('content-disposition') || '';
    const m = /filename="([^"]+)"/.exec(cd);
    const blob = await res.blob();
    const u = URL.createObjectURL(blob);
    const a = h('a', { href: u, download: m ? m[1] : fallbackName }); document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(u), 5000);
  }
  const fmtVal = (v) => v === null || v === undefined ? '—' : typeof v === 'object' ? JSON.stringify(v) : String(v);

  K.pages.config = {
    title: 'Configuration',
    async render(el) {
      el.append(K.pageHead(null, 'Un seul fichier YAML ou JSON (format kastel-config, version 1) décrit toute l\'appliance : système, réseau, comptes, OIDC, vCenter, dépôts, SLA, affectations, plugin. Les secrets sont absents ou chiffrés par une phrase de passe.',
        [h('a', { class: 'btn', href: '/api/v1/config/schema', target: '_blank', rel: 'noopener' }, K.icon('file-json'), 'Schéma JSON')]));
      // ---------------------------------------------------------- export
      const fmt = K.select([['yaml', 'YAML'], ['json', 'JSON']], 'yaml');
      const pass = K.input({ type: 'password', autocomplete: 'new-password' });
      const pass2 = K.input({ type: 'password', autocomplete: 'new-password' });
      const comment = K.input({ maxlength: 500 });
      el.append(K.card('Exporter la configuration', h('div', { class: 'form' },
        h('div', { class: 'form-grid' }, K.field('Format', fmt), K.field('Commentaire (facultatif)', comment)),
        h('div', { class: 'form-grid' }, K.field('Phrase de passe des secrets (facultatif)', pass, 'Vide : fichier sans aucun secret. Sinon (12 caractères minimum) : mots de passe vCenter, phrases des dépôts, secrets TOTP et OIDC chiffrés (scrypt → AES-256-GCM).'),
          K.field('Confirmation', pass2)),
        h('div', { class: 'btn-row' }, K.btn('Exporter', async () => {
          if (pass.value !== pass2.value) { K.toast('Les phrases de passe diffèrent.', 'error'); return; }
          if (!pass.value && !comment.value.trim()) await download('/api/v1/config/export?format=' + fmt.value, null, 'kastel-config.' + fmt.value);
          else await download('/api/v1/config/export', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': K.me.csrf },
            body: JSON.stringify({ passphrase: pass.value || null, comment: comment.value.trim() || null, format: fmt.value }) }, 'kastel-config.' + fmt.value);
          K.toast('Configuration exportée.', 'ok');
        }, 'btn-primary', {}, 'download'))), null, 'download'));
      // ---------------------------------------------------------- import : aperçu puis application
      const file = h('input', { type: 'file', class: 'input', accept: '.yaml,.yml,.json', 'aria-label': 'Fichier de configuration' });
      const text = h('textarea', { class: 'input mono-sm', rows: 12, spellcheck: 'false', 'aria-label': 'Contenu du fichier' });
      const ipass = K.input({ type: 'password', autocomplete: 'off' });
      const out = h('div');
      file.addEventListener('change', async () => { const f = file.files && file.files[0]; if (f) text.value = await f.text(); });
      const body = () => ({ text: text.value, passphrase: ipass.value || null });
      const preview = async () => {
        if (!text.value.trim()) { K.toast('Choisir un fichier ou coller son contenu.', 'error'); return; }
        K.clear(out).append(K.loading('Validation et calcul des différences…'));
        let r;
        try { r = await K.post('/api/v1/config/diff', body()); } catch (e) { K.clear(out).append(K.note(e.detail || e.message, 'danger')); return; }
        const sec = r.secrets || {};
        const secTxt = [sec.vcenters && sec.vcenters.length ? K.t('mots de passe vCenter : {l}', { l: sec.vcenters.join(', ') }) : null,
          sec.repositories && sec.repositories.length ? K.t('phrases de dépôt : {l}', { l: sec.repositories.join(', ') }) : null,
          sec.totp && sec.totp.length ? K.t('secrets TOTP : {l}', { l: sec.totp.join(', ') }) : null, sec.oidc ? K.t('secret du client OIDC') : null].filter(Boolean);
        K.clear(out).append(
          r.changes.length ? K.note(K.t('{n} changement(s). Une section absente du fichier n\'est pas touchée et aucun objet absent n\'est supprimé.', { n: r.changes.length }), 'info')
            : K.note('Aucun changement : l\'appliance correspond déjà au fichier.', 'ok'),
          secTxt.length ? K.note(K.t('Secrets déchiffrés : {l}', { l: secTxt.join(' ; ') }), 'info') : null,
          r.changes.length ? K.table([
            { label: 'Élément', render: (c) => h('span', { class: 'mono-sm' }, c.path) },
            { label: 'Actuel', render: (c) => h('span', { class: 'mono-sm wrap' }, fmtVal(c.before)) },
            { label: 'Après application', render: (c) => h('span', { class: 'mono-sm wrap' }, fmtVal(c.after)) },
          ], r.changes, { compact: true }) : null,
          r.changes.length ? h('div', { class: 'btn-row' }, K.btn('Appliquer…', apply, 'btn-primary', {}, 'play')) : null);
      };
      const apply = async () => {
        const totp = await K.askTotp('Appliquer la configuration', 'Les changements listés sont appliqués dans l\'ordre système → réseau → comptes → OIDC → vCenter → dépôts → SLA → affectations → plugin ; arrêt à la première erreur.');
        if (totp === null) return;
        const r = await K.post('/api/v1/config/apply', Object.assign(body(), { totp: totp || null }));
        K.clear(out).append(K.note(K.t('Configuration appliquée ({n} étape(s)).', { n: r.applied.length }), 'ok'),
          r.applied.length ? h('ul', { class: 'verif-steps' }, r.applied.map((x) => h('li', { class: 'ok' }, K.icon('circle-check'), h('span', {}, x), h('span')))) : null);
        K.toast('Configuration appliquée.', 'ok');
      };
      el.append(K.card('Importer un fichier', h('div', { class: 'form' },
        K.field('Fichier YAML ou JSON', file), K.field('ou contenu collé', text),
        K.field('Phrase de passe des secrets', ipass, 'Seulement si le fichier contient une section secrets.'),
        h('div', { class: 'btn-row' }, K.btn('Aperçu des différences', preview, '', {}, 'diff')), out), null, 'upload'));
    }
  };
})();
