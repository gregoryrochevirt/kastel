/* kastel — connexion (comptes locaux avec TOTP, OIDC) et assistant de premier démarrage. */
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
      const go = h('button', { class: 'btn btn-primary btn-big btn-block', type: 'submit' }, K.icon('log-in'), 'Se connecter');
      const form = h('form', { class: 'form', onsubmit: async (e) => {
        e.preventDefault(); go.disabled = true;
        try {
          await K.api('POST', '/auth/login', { username: user.value.trim(), password: pw.value, totp: totp.value.trim() }, { noAuthRedirect: true });
          K.me = await K.get('/api/v1/me');
          K.loadAlerts();
          location.hash = '#/' + nxt;
        } catch (er) { K.err(er); } finally { go.disabled = false; }
      } },
      K.field('Identifiant', user), K.field('Mot de passe', pw), K.field('Code TOTP', totp, 'Les 6 chiffres affichés par l\'application d\'authentification.'), go);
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
      let etape = K.setup.needs_enrollment ? 0 : (K.me ? 2 : -1);
      if (etape === -1) { location.hash = '#/login'; return; }
      const titres = [['Compte administrateur', 'key-round'], ['Double authentification', 'shield-check'], ['Étapes suivantes', 'rocket']];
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

      function e0() {
        const code = K.input({ autocomplete: 'off', spellcheck: 'false', class: 'input code-input', 'aria-label': 'Code d\'enrôlement' });
        const user = K.input({ value: 'admin', autocomplete: 'username', pattern: '[a-z][a-z0-9_.\\-]{2,31}' });
        const pw = K.input({ type: 'password', autocomplete: 'new-password' });
        const pw2 = K.input({ type: 'password', autocomplete: 'new-password' });
        cadre('Compte administrateur', 'Le code d\'enrôlement prouve l\'accès à la console de l\'appliance ; il est ensuite effacé.', h('form', { class: 'form', onsubmit: async (e) => {
          e.preventDefault();
          if (pw.value !== pw2.value) { K.toast('Les mots de passe diffèrent.', 'error'); return; }
          try {
            session = await K.api('POST', '/api/v1/setup', { code: code.value.trim(), username: user.value.trim(), password: pw.value }, { noAuthRedirect: true });
            username = user.value.trim(); etape = 1; e1();
          } catch (er) { K.err(er); }
        } },
        K.note(h('span', {}, 'Le code est affiché sur la console de la VM (et dans /etc/issue). En console root : ', h('code', {}, 'python3 -m kastel.cli enroll-code'), '.')),
        K.field('Code d\'enrôlement', code, 'Format XXXX-XXXX-XXXX'),
        K.row(K.field('Identifiant', user, 'minuscules, chiffres, . _ -'), h('span')),
        K.row(K.field('Mot de passe', pw, '12 caractères minimum'), K.field('Confirmation', pw2)),
        h('div', { class: 'btn-row' }, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Continuer', K.icon('chevron-right')))));
      }

      function e1() {
        const totp = K.input({ inputmode: 'numeric', maxlength: 6, autocomplete: 'one-time-code', class: 'input code-input', 'aria-label': 'Code TOTP à 6 chiffres' });
        cadre('Double authentification', 'Le code TOTP est demandé à chaque connexion et pour les opérations sensibles.', h('form', { class: 'form', onsubmit: async (e) => {
          e.preventDefault();
          try {
            await K.api('POST', '/api/v1/setup/confirm', { username, totp: totp.value.trim() }, { noAuthRedirect: true });
            K.setup = await K.get('/api/v1/setup');
            K.me = await K.get('/api/v1/me');
            etape = 2; e2();
          } catch (er) { K.err(er); }
        } },
        h('div', { class: 'form-row' }, h('div', {}, K.qr(session.qr_svg)),
          h('div', { class: 'form' }, h('div', { class: 'label-upper' }, '1. Scanner le QR code'),
            K.field('Secret TOTP', h('code', {}, session.secret), 'À saisir dans l\'application si le QR code ne peut pas être scanné.'),
            K.advanced('URI otpauth', h('code', { class: 'mono wrap' }, session.uri)))),
        h('div', { class: 'label-upper' }, '2. Saisir le code affiché'),
        K.field('Code TOTP', totp),
        h('div', { class: 'btn-row' }, h('button', { class: 'btn btn-primary', type: 'submit' }, K.icon('shield-check'), 'Activer le compte'))));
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
