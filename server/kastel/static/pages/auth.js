/* kastel — connexion (comptes locaux, double authentification TOTP facultative, OIDC) et assistant de premier démarrage. */
'use strict';
(function () {
  const { h } = K;

  /* QR code SVG produit par le serveur : analysé puis importé sans script ni objet étranger. */
  K.qr = function (svgText) {
    const box = h('div', { class: 'qr' });
    if (!svgText) return box;
    const svg = new DOMParser().parseFromString(svgText, 'image/svg+xml').documentElement;
    if (svg && svg.nodeName.toLowerCase() === 'svg') {
      svg.querySelectorAll('script, foreignObject').forEach((n) => n.remove());
      box.append(document.importNode(svg, true));
    }
    return box;
  };

  function brandSide() {
    const feat = (icon, sec, txt) => h('div', { class: 'auth-feat' }, K.tile(icon, sec), txt);
    return h('aside', { class: 'auth-side' },
      h('div', {},
        h('div', { class: 'brand-lg' }, h('img', { src: '/static/logo.svg', alt: '' }), h('span', { class: 'word' }, h('b', {}, 'k'), 'astel')),
        h('p', { class: 'tagline' }, 'Sauvegarde des machines virtuelles vSphere dans un dépôt ouvert, chiffré et dédupliqué : chaque point est restauré et testé automatiquement pour prouver le RPO.'),
        h('div', { class: 'auth-feats' },
          feat('save', 'protect', 'Incrémental permanent (CBT)'), feat('lock', 'infra', 'Dépôt chiffré et dédupliqué'),
          feat('badge-check', 'activity', 'Tests de restauration, RPO prouvé'), feat('search', 'restore', 'Recherche globale de fichiers'),
          feat('rotate-ccw', 'restore', 'Restauration de VM et de fichiers'), feat('calendar-clock', 'protect', 'SLA par dossier ou étiquette'))),
      h('div', { class: 'auth-host' }, K.icon('server', 'ico-sm'), (K.setup && K.setup.hostname) || '', ' · ', 'Debian 13 · kastel ' + ((K.setup && K.setup.version) || '')),
      h('img', { class: 'auth-deco', src: '/static/logo.svg', alt: '' }));
  }

  K.pages.login = {
    title: 'Connexion',
    async render(el, q) {
      const methods = await K.get('/api/v1/auth/methods').catch(() => ({ oidc: false, local: true }));
      const nxt = (q.get('next') || 'dashboard').replace(/^\/+/, '');
      const user = K.input({ autocomplete: 'username' });
      const pw = K.input({ type: 'password', autocomplete: 'current-password' });
      const totp = K.input({ inputmode: 'numeric', autocomplete: 'one-time-code', maxlength: 6, class: 'input mono' });
      // champ du code affiché seulement quand le serveur le demande (compte avec double authentification)
      const champTotp = K.field('Code à 6 chiffres affiché par l\'application', totp);
      champTotp.style.display = 'none';
      const go = h('button', { class: 'btn btn-primary btn-big btn-block', type: 'submit' }, K.icon('log-in'), 'Se connecter');
      const form = h('form', { class: 'form', onsubmit: async (e) => {
        e.preventDefault(); go.disabled = true;
        try {
          await K.api('POST', '/auth/login', { username: user.value.trim(), password: pw.value, totp: totp.value.trim() }, { noAuthRedirect: true });
          K.me = await K.get('/api/v1/me');
          K.loadAlerts();
          location.hash = '#/' + nxt;
        } catch (er) {
          if (er.status === 401 && er.message === K.t('Saisir le code à 6 chiffres de l\'application d\'authentification.') && champTotp.style.display === 'none') {
            champTotp.style.display = ''; totp.focus(); K.toast(er.message, 'info');
          } else K.err(er);
        } finally { go.disabled = false; }
      } },
      K.field('Identifiant', user), K.field('Mot de passe', pw), champTotp, go);
      el.append(h('div', { class: 'auth-wrap' }, brandSide(), h('div', { class: 'auth-main' }, h('div', { class: 'auth-card login-card' },
        h('div', { class: 'login-lang' }, K.themeSelect(), K.langSelect()),
        h('h1', {}, 'Connexion'),
        h('p', { class: 'lead' }, 'Administration de ', h('b', { class: 'txt' }, K.setup.hostname || 'kastel'), '.'),
        methods.oidc ? [h('a', { class: 'btn btn-primary btn-big btn-block', href: '/auth/oidc?next=' + encodeURIComponent('/#/' + nxt) }, K.icon('key-round'), 'Se connecter avec l\'annuaire (OIDC)'),
          h('div', { class: 'or' }, 'ou compte local')] : null,
        form))));
    }
  };

  /* ------------------------------------------------------------------ premier démarrage */
  K.pages.setup = {
    title: 'Premier démarrage',
    async render(el) {
      K.setup = await K.get('/api/v1/setup');
      let etape = K.setup.needs_enrollment ? 0 : (K.me ? 4 : -1);
      if (etape === -1) { location.hash = '#/login'; return; }
      const titres = [['Compte administrateur', 'key-round'], ['Double authentification', 'shield-check'], ['Machine', 'server-cog'], ['Accès centralisé', 'building-2'], ['Étapes suivantes', 'rocket']];
      let session = null, username = '';
      const steps = h('ol', { class: 'wiz-steps' });
      const main = h('div', { class: 'wiz-main' });
      el.append(h('div', { class: 'setup-wrap' },
        h('div', { class: 'setup-brand' }, h('img', { src: '/static/logo.svg', alt: '' }), h('span', { class: 'word' }, h('b', {}, 'k'), 'astel'),
          h('span', { class: 'host-chip' }, K.icon('server', 'ico-sm'), K.setup.hostname || '')),
        h('section', { class: 'card setup-card' }, h('div', { class: 'card-head' }, K.icon('wand-sparkles'), h('h2', { class: 'card-title' }, 'Assistant de premier démarrage'),
          h('div', { class: 'login-lang-head' }, K.themeSelect(), K.langSelect())),
        h('div', { class: 'wiz' }, steps, main))));

      function cadre(titre, lead, body) {
        K.add(K.clear(steps), titres.map(([t], i) => h('li', { class: 'wiz-step' + (i === etape ? ' cur' : i < etape ? ' done' : '') },
          h('span', { class: 'n' }, i < etape ? K.icon('check') : String(i + 1)), h('span', { class: 't' }, t))));
        K.add(K.clear(main), h('h3', {}, titre), lead ? h('p', { class: 'wiz-lead' }, lead) : null, body);
        const f = main.querySelector('input:not([disabled])'); if (f) setTimeout(() => f.focus(), 30);
      }

      /* Bloc du QR code (règle commune des appliances) : QR SVG du serveur, secret par groupes de 4, URI repliée. */
      function blocQr(sess) {
        return h('div', { class: 'form-row' }, h('div', {}, K.qr(sess.qr_svg)),
          h('div', { class: 'form' }, h('div', { class: 'label-upper' }, '1. Scanner le QR code'),
            K.field('Secret TOTP', h('code', { class: 'mono qr-secret' }, sess.secret.replace(/(.{4})(?=.)/g, '$1 ')), 'À saisir dans l\'application si le QR code ne peut pas être scanné.'),
            K.advanced('URI otpauth', h('code', { class: 'mono wrap' }, sess.uri))));
      }

      function fini() {
        return (async () => { K.setup = await K.get('/api/v1/setup'); K.me = await K.get('/api/v1/me'); etape = 2; eMachine(); })();
      }

      function e0() {
        if (K.setup.pending_admin) return e0attente();
        const code = K.input({ autocomplete: 'off', spellcheck: 'false', class: 'input code-input', 'aria-label': 'Code d\'enrôlement' });
        const user = K.input({ value: K.setup.default_user || 'kastel-admin', autocomplete: 'username', pattern: '[a-z][a-z0-9_\\-]{2,31}' });
        const pw = K.input({ type: 'password', autocomplete: 'new-password' });
        const pw2 = K.input({ type: 'password', autocomplete: 'new-password' });
        // double authentification facultative : cochée d'office ici (le QR code suit), décochable
        const avec = K.check('Activer la double authentification (TOTP)', true, {}, 'Recommandé : code à 6 chiffres de l\'application d\'authentification à chaque connexion.');
        cadre('Compte administrateur', 'Le code d\'enrôlement prouve l\'accès à la console de l\'appliance ; il est ensuite effacé.', h('form', { class: 'form', onsubmit: async (e) => {
          e.preventDefault();
          if (pw.value !== pw2.value) { K.toast('Les deux mots de passe diffèrent.', 'error'); return; }
          try {
            session = await K.api('POST', '/api/v1/setup', { code: code.value.trim(), username: user.value.trim(), password: pw.value, totp_enabled: avec.input.checked }, { noAuthRedirect: true });
            username = user.value.trim();
            if (session.ok) { await fini(); return; }
            etape = 1; e1();
          } catch (er) { K.err(er); }
        } },
        K.note(h('span', {}, 'Le code est affiché sur la console de la VM. Pour en tirer un nouveau, en console (compte kastel-ops) : ', h('code', {}, 'sudo kastel-ctl enroll-code --new'), '.')),
        K.field('Code d\'enrôlement', code, 'Format XXXX-XXXX-XXXX-XXXX'),
        K.row(K.field('Identifiant', user, 'minuscules, chiffres, _ -'), h('span')),
        K.row(K.field('Mot de passe', pw, '12 caractères minimum'), K.field('Confirmation', pw2)),
        avec.el,
        h('div', { class: 'btn-row' }, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Continuer', K.icon('chevron-right')))));
      }

      /* Compte préparé au déploiement (propriétés OVF avec double authentification, fichier de configuration) */
      function e0attente() {
        const user = K.input({ value: K.setup.pending_admin, autocomplete: 'username' });
        const pw = K.input({ type: 'password', autocomplete: 'current-password' });
        cadre('Compte administrateur', 'Compte défini au déploiement : saisir son identifiant et son mot de passe, puis activer la double authentification.', h('form', { class: 'form', onsubmit: async (e) => {
          e.preventDefault();
          try {
            session = await K.api('POST', '/api/v1/setup', { username: user.value.trim(), password: pw.value }, { noAuthRedirect: true });
            username = session.username; etape = 1; e1();
          } catch (er) { K.err(er); }
        } },
        K.row(K.field('Identifiant', user), h('span')),
        K.row(K.field('Mot de passe', pw), h('span')),
        h('div', { class: 'btn-row' }, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Continuer', K.icon('chevron-right')))));
      }

      function e1() {
        const totp = K.input({ inputmode: 'numeric', maxlength: 6, autocomplete: 'one-time-code', class: 'input code-input', 'aria-label': 'Code à 6 chiffres affiché par l\'application' });
        cadre('Activer la double authentification', 'Le code à 6 chiffres est demandé à chaque connexion et pour les opérations sensibles.', h('form', { class: 'form', onsubmit: async (e) => {
          e.preventDefault();
          try {
            await K.api('POST', '/api/v1/setup/confirm', { username, totp: totp.value.trim() }, { noAuthRedirect: true });
            await fini();
          } catch (er) { K.err(er); }
        } },
        blocQr(session),
        h('div', { class: 'label-upper' }, '2. Saisir le code affiché'),
        K.field('Code à 6 chiffres affiché par l\'application', totp),
        h('div', { class: 'btn-row' }, h('button', { class: 'btn btn-primary', type: 'submit' }, K.icon('shield-check'), 'Activer'))));
      }

      /* Machine (règle commune § 2.3) : nom d'hôte, fuseau, NTP ; « Passer » garde les valeurs de l'OVF. */
      async function eMachine() {
        let s = {};
        try { s = await K.get('/api/v1/system'); } catch (_) { s = {}; }
        const hn = K.input({ value: s.hostname || '', maxlength: 63 });
        const tz = K.input({ value: s.timezone || 'Europe/Paris', maxlength: 64 });
        const ntp = K.input({ value: (s.ntp || []).join(', ') });
        const suite = () => { etape = 3; eAcces(); };
        cadre('Machine', 'Valeurs reprises du déploiement, modifiables ici ou plus tard dans Administration > Système.', h('form', { class: 'form', onsubmit: async (e) => {
          e.preventDefault();
          try { await K.put('/api/v1/system/host', { hostname: hn.value.trim(), timezone: tz.value.trim(), ntp: K.lines(ntp.value) }); suite(); } catch (er) { K.err(er); }
        } },
        K.row(K.field('Nom d\'hôte', hn, 'minuscules, chiffres et -'), K.field('Fuseau horaire', tz, 'ex. Europe/Paris, UTC')),
        K.field('Serveurs NTP', ntp, 'Séparés par des virgules ; vide : serveurs du DHCP.'),
        h('div', { class: 'btn-row' }, h('button', { class: 'btn btn-ghost', type: 'button', onclick: suite }, 'Passer'),
          h('button', { class: 'btn btn-primary', type: 'submit' }, 'Continuer', K.icon('chevron-right')))));
      }

      /* Accès centralisé (facultatif) : Keycloak (OIDC) ou Active Directory (LDAPS), réglés dans Accès & sécurité. */
      function eAcces() {
        const step = (icon, t, txt, href) => h('a', { class: 'rel', href }, K.tile(icon, 'system'), h('div', { class: 'r-main' }, h('b', {}, t), h('div', { class: 'r-sub' }, txt)), K.icon('chevron-right', 'ico-sm'));
        cadre('Accès centralisé', 'Facultatif : connexion des administrateurs par l\'annuaire de l\'entreprise. Le compte local reste toujours disponible (secours).', h('div', { class: 'form' },
          step('key-round', 'Keycloak (OIDC)', 'Émetteur, client, groupes → rôles.', '#/access'),
          step('building-2', 'Active Directory (LDAPS)', 'Serveurs ldaps://, base de recherche, compte de liaison, groupes → rôles.', '#/access'),
          h('div', { class: 'btn-row' }, h('button', { class: 'btn btn-primary', type: 'button', onclick: () => { etape = 4; e2(); } }, 'Passer', K.icon('chevron-right')))));
      }

      function e2() {
        const step = (icon, sec, t, txt, href) => h('a', { class: 'rel', href }, K.tile(icon, sec), h('div', { class: 'r-main' }, h('b', {}, t), h('div', { class: 'r-sub' }, txt)), K.icon('chevron-right', 'ico-sm'));
        cadre('Étapes suivantes', 'Le compte est actif. Pour protéger les premières VM :', h('div', { class: 'form' },
          step('server', 'infra', '1. Ajouter le vCenter', 'Empreinte du certificat vérifiée, périmètre de centres de données.', '#/vcenters'),
          step('database', 'infra', '2. Ajouter un dépôt', 'Export NFS (kstore ou autre), chiffré par phrase de passe.', '#/repositories'),
          step('calendar-clock', 'protect', '3. Créer un SLA et l\'affecter', 'Fréquence, rétention, test de restauration ; à un dossier, une étiquette ou une VM.', '#/slas'),
          h('div', { class: 'btn-row' }, h('a', { class: 'btn btn-primary', href: '#/dashboard' }, K.icon('layout-dashboard'), 'Ouvrir le tableau de bord'))));
      }

      if (etape === 0) e0(); else e2();
    }
  };
})();
