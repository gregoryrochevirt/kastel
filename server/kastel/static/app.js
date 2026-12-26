/* kastel — SPA (JS vanilla, aucune dépendance externe), servie par l'appliance (CSP 'self').
   Socle repris de l'interface de kstore (même charte) : DOM, icônes (sprite Lucide embarqué), traduction FR → EN par
   dictionnaire, client API (jeton CSRF), gabarit (barre du haut, onglets, navigation latérale), liste d'objets +
   panneau de détail, assistants pas à pas, confirmations destructives ; propre à kastel : thème clair / sombre,
   suivi des sessions de l'appliance, navigation des sauvegardes. */
'use strict';

const K = window.K = { pages: {}, me: null, setup: null, server: null, draft: null, host: null, upd: null };

/* ================================================================== langue (français / anglais, 2026-12-20)
   Méthode : les textes restent écrits en français dans le code ; K.t() les traduit à l'affichage avec le dictionnaire
   static/i18n/en.json indexé par le texte français (« exact ») et des motifs pour les phrases construites
   (« patterns », groupes repassés dans K.t). K.h l'applique à tous les textes et attributs lisibles : aucune page n'a
   à appeler K.t sauf pour textContent direct ou une phrase à variables (K.t('… {n} …', { n })). */
K.LANGS = [['fr', 'Français'], ['en', 'English']];
K.lang = 'fr';
let DICO = null, MOTIFS = [], CACHE = new Map();
K.locale = () => (K.lang === 'en' ? 'en-GB' : 'fr-FR');
function langInitiale() {
  try { const l = localStorage.getItem('kastel.lang'); if (l === 'fr' || l === 'en') return l; } catch (_) { /* stockage indisponible */ }
  const nav = (navigator.languages && navigator.languages[0]) || navigator.language || 'fr';
  return /^fr\b/i.test(nav) ? 'fr' : 'en';
}
async function chargeDico() {
  if (DICO) return;
  const r = await fetch('/static/i18n/en.json', { credentials: 'same-origin' });
  const d = await r.json();
  DICO = d.exact || {};
  MOTIFS = (d.patterns || []).map(([src, out]) => { try { return [new RegExp('^(?:' + src + ')$'), out]; } catch (_) { return null; } }).filter(Boolean);
}
function traduit(c, prof) {
  if (Object.prototype.hasOwnProperty.call(DICO, c)) return DICO[c];
  if (prof > 3 || !/[A-Za-zÀ-ÿ]/.test(c)) return null;
  for (const [re, out] of MOTIFS) {
    const m = re.exec(c);
    if (m) return out.replace(/\{(\d+)\}/g, (_, i) => { const g = m[+i]; if (g === undefined) return ''; const t = traduit(g.trim(), prof + 1); return t === null ? g : g.replace(g.trim(), t); });
  }
  return null;
}
/* K.t(texte[, variables]) : traduction du texte français (inchangé en français ou si absent du dictionnaire). */
K.t = function (s, vars) {
  if (typeof s !== 'string') return s;
  let r = s;
  if (K.lang !== 'fr' && DICO && s) {
    if (CACHE.has(s)) r = CACHE.get(s);
    else {
      const c = s.trim();
      const t = c ? traduit(c, 0) : null;
      r = t === null ? s : s.replace(c, () => t);
      if (CACHE.size > 5000) CACHE.clear();
      CACHE.set(s, r);
    }
  }
  if (vars) r = r.replace(/\{(\w+)\}/g, (m, k) => (vars[k] === undefined ? m : String(vars[k])));
  return r;
};
/* Change la langue : dictionnaire chargé, préférence gardée (navigateur + profil de l'utilisateur), page redessinée
   sans la quitter. */
K.setLang = async function (l, opts = {}) {
  if (l !== 'fr' && l !== 'en') return;
  if (l === 'en') { try { await chargeDico(); } catch (_) { l = 'fr'; } }
  K.lang = l; CACHE = new Map();
  document.documentElement.lang = l;
  try { localStorage.setItem('kastel.lang', l); } catch (_) { /* stockage indisponible */ }
  if (opts.redraw !== false) {
    document.querySelectorAll('.modal-back:not(.sticky)').forEach((m) => m.remove());
    K.route(true);
  }
};
/* Sélecteur de langue (barre du haut, page de connexion). */
K.langSelect = function (cls) {
  const s = K.h('select', { class: 'input lang-select' + (cls ? ' ' + cls : ''), 'aria-label': 'Langue', title: 'Langue' },
    K.LANGS.map(([v, l]) => K.h('option', { value: v, selected: v === K.lang, lang: v }, l)));
  s.addEventListener('change', () => K.setLang(s.value));
  return s;
};

/* ================================================================== DOM */
const SVGNS = 'http://www.w3.org/2000/svg';
K.h = function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v === undefined || v === null || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k === 'text') el.textContent = K.t(v);
      else if (k === 'title' || k === 'aria-label' || k === 'placeholder' || k === 'alt') el.setAttribute(k, K.t(String(v)));
      else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
      else if (k === 'value') el.value = v;
      else if (k === 'checked') el.checked = !!v;
      else if (k === 'dataset') Object.assign(el.dataset, v);
      else if (k === 'vars') for (const [n, x] of Object.entries(v)) el.style.setProperty(n, x);
      else if (v === true) el.setAttribute(k, '');
      else el.setAttribute(k, String(v));
    }
  }
  for (const c of kids.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(typeof c === 'string' ? K.t(c) : String(c)));
  }
  return el;
};
const h = K.h;
K.clear = (el) => { while (el.firstChild) el.removeChild(el.firstChild); return el; };
/* Ajout d'enfants sans piège : tableaux aplatis, null/undefined/false ignorés (Element.append écrirait « null »). */
K.add = (el, ...kids) => { for (const c of kids.flat(Infinity)) if (c !== null && c !== undefined && c !== false) el.append(c instanceof Node ? c : document.createTextNode(typeof c === 'string' ? K.t(c) : String(c))); return el; };

/* Icône du sprite local : K.icon('hard-drive', 'ico-lg'). */
K.icon = function (name, cls) {
  const s = document.createElementNS(SVGNS, 'svg');
  s.setAttribute('class', 'ico' + (cls ? ' ' + cls : ''));
  s.setAttribute('aria-hidden', 'true');
  const u = document.createElementNS(SVGNS, 'use');
  u.setAttribute('href', '/static/icons.svg#i-' + name);
  s.append(u);
  return s;
};

/* ================================================================== sections : icône, couleur, groupe */
/* Couleurs des icônes de section (palette NSX en sombre ; valeurs foncées en clair, lues dans les variables CSS). */
K.SEC_VAR = { dashboard: '--c-dashboard', protect: '--c-shares', restore: '--c-snapshots', infra: '--c-disks',
  activity: '--c-volumes', system: '--c-system', danger: '--c-block' };
K.secHex = (sec) => getComputedStyle(document.documentElement).getPropertyValue(K.SEC_VAR[sec] || K.SEC_VAR.dashboard).trim() || '#49afd9';
K.hexRgb = (hx) => { const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hx); return m ? [1, 2, 3].map((i) => parseInt(m[i], 16)).join(', ') : '73, 175, 217'; };
K.SECTIONS = [
  { key: 'dashboard', label: 'Tableau de bord', icon: 'layout-dashboard', group: 'Vue d\'ensemble', sec: 'dashboard' },
  { key: 'architecture', label: 'Architecture', icon: 'waypoints', group: 'Vue d\'ensemble', sec: 'dashboard' },
  { key: 'sessions', label: 'Sessions', icon: 'activity', group: 'Vue d\'ensemble', sec: 'activity' },
  { key: 'vms', label: 'Machines virtuelles', icon: 'monitor', group: 'Protection', sec: 'protect' },
  { key: 'shares', label: 'Partages de fichiers', icon: 'folder-tree', group: 'Protection', sec: 'protect' },
  { key: 'points', label: 'Points de restauration', icon: 'history', group: 'Protection', sec: 'protect' },
  { key: 'slas', label: 'SLA', icon: 'calendar-clock', group: 'Protection', sec: 'protect' },
  { key: 'files', label: 'Recherche de fichiers', icon: 'search', group: 'Restauration', sec: 'restore' },
  { key: 'explore', label: 'Navigation des points', icon: 'folder-open', group: 'Restauration', sec: 'restore', operator: true },
  { key: 'vcenters', label: 'vCenter', icon: 'server', group: 'Infrastructure', sec: 'infra' },
  { key: 'repositories', label: 'Dépôts', icon: 'database', group: 'Infrastructure', sec: 'infra' },
  // Administration : ordre et libellés de la règle commune (docs/socle-administration-applis.md § 3.2)
  { key: 'access', label: 'Accès & sécurité', icon: 'shield-check', group: 'Administration', sec: 'system', admin: true },
  { key: 'settings', label: 'Réglages', icon: 'settings', group: 'Administration', sec: 'system', admin: true },
  { key: 'system', label: 'Système', icon: 'server-cog', group: 'Administration', sec: 'system' },
  { key: 'updates', label: 'Mises à jour', icon: 'circle-arrow-up', group: 'Administration', sec: 'system' },
  { key: 'config', label: 'Configuration', icon: 'archive', group: 'Administration', sec: 'system', admin: true },
  { key: 'alerts', label: 'Alertes', icon: 'bell', group: 'Administration', sec: 'system' },   // liste : tout rôle (acquitter : opérateur) ; e-mail : admin
  { key: 'logs', label: 'Journaux', icon: 'file-text', group: 'Administration', sec: 'system', admin: true },
  { key: 'audit', label: 'Journal d\'audit', icon: 'scroll-text', group: 'Administration', sec: 'system' },
  { key: 'ports', label: 'Ports', icon: 'ethernet-port', group: 'Administration', sec: 'system' },
  { key: 'about', label: 'À propos', icon: 'info', group: 'Administration', sec: 'system', pied: true },   // pied du menu + menu utilisateur
];
K.section = (key) => K.SECTIONS.find((s) => s.key === key) || K.SECTIONS[0];
K.visible = (s) => !((s.admin && !K.can('admin')) || (s.operator && !K.can('operator')));
/* Couleur d'un élément (tuile d'objet, élément de menu) = couleur d'une section. */
K.tone = function (el, sec, prefix = '--t') {
  const hx = K.secHex(sec);
  el.style.setProperty(prefix, hx);
  el.style.setProperty(prefix + '-rgb', K.hexRgb(hx));
  return el;
};
K.tile = (icon, sec, cls) => { const t = h('span', { class: 'otile' + (cls ? ' ' + cls : '') }, K.icon(icon)); if (sec) K.tone(t, sec); return t; };

/* ================================================================== thème clair / sombre
   « auto » suit prefers-color-scheme (mise à jour en direct) ; « light » / « dark » forcent le thème (préférence du
   navigateur). */
K.THEMES = [['auto', 'Thème du système'], ['light', 'Clair'], ['dark', 'Sombre']];
K.themePref = () => { try { const t = localStorage.getItem('kastel.theme'); if (t === 'light' || t === 'dark') return t; } catch (_) { /* ignoré */ } return 'auto'; };
const MQ = window.matchMedia ? window.matchMedia('(prefers-color-scheme: light)') : null;
K.applyTheme = function () {
  const p = K.themePref();
  const t = p === 'auto' ? (MQ && MQ.matches ? 'light' : 'dark') : p;
  document.documentElement.dataset.theme = t;
  const meta = document.querySelector('meta[name=color-scheme]');
  if (meta) meta.content = t;
  return t;
};
K.setTheme = function (p) {
  try { if (p === 'auto') localStorage.removeItem('kastel.theme'); else localStorage.setItem('kastel.theme', p); } catch (_) { /* ignoré */ }
  K.applyTheme();
  K.route(true);
};
if (MQ) MQ.addEventListener('change', () => { if (K.themePref() === 'auto') { K.applyTheme(); K.route(true); } });
K.applyTheme();
K.themeSelect = function (cls) {
  const s = K.h('select', { class: 'input lang-select' + (cls ? ' ' + cls : ''), 'aria-label': 'Thème', title: 'Thème' },
    K.THEMES.map(([v, l]) => K.h('option', { value: v, selected: v === K.themePref() }, l)));
  s.addEventListener('change', () => K.setTheme(s.value));
  return s;
};
/* ================================================================== formats */
/* Nombre décimal selon la langue (virgule en français, point en anglais). */
K.num = (n, d = 0) => Number(n).toFixed(d).replace('.', K.lang === 'fr' ? ',' : '.');
K.UNITS = { fr: ['o', 'Kio', 'Mio', 'Gio', 'Tio', 'Pio'], en: ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB'] };
K.bytes = function (n) {
  if (n === null || n === undefined || isNaN(n)) return '—';
  const u = K.UNITS[K.lang] || K.UNITS.fr; let i = 0; n = Number(n);
  while (Math.abs(n) >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return K.num(n, i ? (n < 10 ? 2 : 1) : 0) + ' ' + u[i];
};
K.gib = (n) => (n === null || n === undefined) ? '—' : K.num(n / 2 ** 30, 1) + ' ' + K.UNITS[K.lang === 'en' ? 'en' : 'fr'][3];
K.date = function (ts) {
  if (!ts) return '—';
  const d = typeof ts === 'number' ? new Date(ts * 1000) : new Date(ts);
  if (isNaN(d)) return String(ts);
  return d.toLocaleString(K.locale(), { timeZone: 'Europe/Paris', dateStyle: 'short', timeStyle: 'medium' });
};
K.ago = function (ts) {
  if (!ts) return '—';
  const t = typeof ts === 'number' ? ts * 1000 : Date.parse(ts);
  const s = Math.round((Date.now() - t) / 1000);
  if (isNaN(s)) return '—';
  const rtf = new Intl.RelativeTimeFormat(K.lang, { numeric: 'auto', style: 'short' });
  if (s < 60) return K.lang === 'fr' ? 'à l\'instant' : 'just now';
  if (s < 3600) return rtf.format(-Math.floor(s / 60), 'minute');
  if (s < 86400) return rtf.format(-Math.floor(s / 3600), 'hour');
  return rtf.format(-Math.floor(s / 86400), 'day');
};
K.gmtTs = function (stamp) {
  const m = /^(\d{4})\.(\d{2})\.(\d{2})-(\d{2})\.(\d{2})\.(\d{2})$/.exec(stamp || '');
  return m ? Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +m[6]) / 1000 : null;
};
K.gmt = (stamp) => { const t = K.gmtTs(stamp); return t ? K.date(t) : (stamp || '—'); };
K.duree = function (s) {
  s = Math.floor(s || 0); const j = Math.floor(s / 86400), hh = Math.floor((s % 86400) / 3600), mm = Math.floor((s % 3600) / 60);
  return (j ? j + (K.lang === 'fr' ? ' j ' : ' d ') : '') + hh + ' h ' + String(mm).padStart(2, '0');
};
K.pct = (a, b) => (b ? Math.round((a / b) * 100) : 0);
/* « 3 changements » : règles de pluriel de la langue (Intl.PluralRules : 0 et 1 au singulier en français, 1 seul en
   anglais) ; en anglais le nom est traduit (pluriel irrégulier pris dans le dictionnaire, sinon + s). */
K.plural = function (n, one, many) {
  const un = new Intl.PluralRules(K.lang).select(n) === 'one';
  if (K.lang === 'fr') return n + ' ' + (un ? one : (many || one + 's'));
  const frPl = many || one + 's';
  const pl = DICO && Object.prototype.hasOwnProperty.call(DICO, frPl) ? DICO[frPl] : K.t(one) + 's';
  return n + ' ' + (un ? K.t(one) : pl);
};
K.short = (byid) => (byid || '').replace('/dev/disk/by-id/', '');

/* ================================================================== API */
/* Erreur d'API : le détail renvoyé par le serveur (français) est traduit à la construction (dictionnaire des
   messages serveur, tools/i18n/en-server.tsv) ; contrôlé par tools/i18n-check.py. */
class ApiError extends Error { constructor(status, detail) { const t = typeof detail === 'string' ? K.t(detail) : detail; super(t); this.status = status; this.detail = t; } }
K.ApiError = ApiError;
function detailText(d) {
  if (d === null || d === undefined) return '';
  if (typeof d === 'string') return d;
  if (Array.isArray(d)) return d.map((x) => (x.loc ? x.loc.join('.') + ' : ' : '') + (x.msg || JSON.stringify(x))).join(' ; ');
  if (typeof d === 'object') return d.message || JSON.stringify(d);
  return String(d);
}
K.api = async function api(method, url, body, opts = {}) {
  const headers = { Accept: 'application/json' };
  const init = { method, credentials: 'same-origin', headers };
  if (method !== 'GET' && method !== 'HEAD') {
    headers['X-CSRF-Token'] = (K.me && K.me.csrf) || '';
    if (body !== undefined) { headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(body); }
  }
  let r;
  try { r = await fetch(url, init); } catch (e) { throw new ApiError(0, 'serveur injoignable : ' + e.message); }
  let data = null;
  const ct = r.headers.get('content-type') || '';
  if (ct.includes('json')) { try { data = await r.json(); } catch (_) { data = null; } } else if (opts.text) { data = await r.text(); }
  if (!r.ok) {
    const d = detailText(data && data.detail !== undefined ? data.detail : data) || ('HTTP ' + r.status);
    if (r.status === 401 && !opts.noAuthRedirect) {
      if (/OIDC requise/i.test(d)) {
        location.href = '/auth/oidc?next=' + encodeURIComponent('/' + location.hash);
        throw new ApiError(401, d);
      }
      if (!/TOTP|mot de passe du compte/.test(d)) { K.me = null; K.go('login'); }
    }
    throw new ApiError(r.status, d);
  }
  return data;
};
K.get = (u) => K.api('GET', u);
K.post = (u, b) => K.api('POST', u, b === undefined ? {} : b);
K.put = (u, b) => K.api('PUT', u, b);
K.del = (u) => K.api('DELETE', u);
K.can = function (role) {
  const rang = { reader: 1, operator: 2, admin: 3 };
  return !!K.me && (rang[K.me.role] || 0) >= rang[role];
};

/* ================================================================== toasts */
K.toast = function (msg, kind = 'info', ms = 5000, action) {
  let box = document.getElementById('toasts');
  if (!box) { box = h('div', { id: 'toasts', class: 'toasts', 'aria-live': 'polite' }); document.body.append(box); }
  const ico = { ok: 'circle-check', error: 'circle-x', warn: 'triangle-alert', info: 'info' }[kind] || 'info';
  const t = h('div', { class: 'toast toast-' + kind, role: 'status' }, K.icon(ico),
    h('div', { class: 't-body' }, msg, action ? h('div', { class: 't-act' }, h('button', { class: 'btn btn-sm', type: 'button',
      onclick: () => { t.remove(); action.run(); } }, action.label)) : null));
  box.append(t);
  setTimeout(() => t.classList.add('out'), ms);
  setTimeout(() => t.remove(), ms + 400);
};
K.err = (e) => K.toast(e && (e.detail || e.message) ? (e.detail || e.message) : String(e), 'error', 9000);

/* ================================================================== modale */
K.modal = function (title, body, buttons = [], opts = {}) {
  const back = h('div', { class: 'modal-back' + (opts.sticky ? ' sticky' : '') });
  const close = () => { back.remove(); document.removeEventListener('keydown', onKey); if (opts.onClose) opts.onClose(); };
  const onKey = (e) => { if (e.key === 'Escape' && !opts.sticky) close(); };
  const foot = h('div', { class: 'modal-foot' });
  for (const b of buttons) {
    foot.append(h('button', {
      class: 'btn ' + (b.kind || '') + (b.left ? ' left' : ''), type: 'button', onclick: async (ev) => {
        if (b.action) {
          const btn = ev.currentTarget; btn.disabled = true;
          try { const keep = await b.action(close, btn); if (keep !== true && b.close !== false) close(); } catch (e) { K.err(e); } finally { btn.disabled = false; }
        } else close();
      }
    }, b.icon ? K.icon(b.icon) : null, b.label));
  }
  const icon = opts.icon ? K.tile(opts.icon, opts.tone || document.body.dataset.section) : null;
  const box = h('div', { class: 'modal ' + (opts.wide ? 'modal-wide' : ''), role: 'dialog', 'aria-modal': 'true', 'aria-label': title },
    h('div', { class: 'modal-head' }, icon, h('h2', { text: title }),
      opts.sticky ? null : h('button', { class: 'modal-x', type: 'button', 'aria-label': 'Fermer', onclick: close }, K.icon('x'))),
    opts.raw ? body : h('div', { class: 'modal-body' }, body), buttons.length ? foot : null);
  back.append(box);
  back.addEventListener('mousedown', (e) => { if (e.target === back && !opts.sticky) close(); });
  document.body.append(back);
  document.addEventListener('keydown', onKey);
  const first = box.querySelector('.modal-body input:not([type=checkbox]):not([type=radio]):not([disabled]), .modal-body select, .modal-body textarea, .wiz-main input:not([type=checkbox]):not([type=radio]):not([disabled])');
  if (first && !opts.noFocus) setTimeout(() => first.focus(), 40);
  return { close, box, foot };
};

/* ================================================================== formulaires */
K.field = function (label, input, hint) {
  return h('label', { class: 'field' }, h('span', { class: 'field-label' }, label), input, hint ? h('span', { class: 'field-hint' }, hint) : null);
};
K.input = (attrs = {}) => h('input', Object.assign({ type: 'text', class: 'input' }, attrs));
K.select = function (options, value, attrs = {}) {
  const s = h('select', Object.assign({ class: 'input' }, attrs));
  for (const o of options) {
    const [v, l] = Array.isArray(o) ? o : [o, o];
    s.append(h('option', { value: v, selected: String(v) === String(value) }, l));
  }
  return s;
};
K.check = (label, checked, attrs = {}, hint) => {
  const i = h('input', Object.assign({ type: 'checkbox', checked }, attrs));
  return { el: h('label', { class: 'check' }, i, h('span', {}, label, hint ? h('span', { class: 'hint' }, hint) : null)), input: i };
};
K.radios = function (name, options, value) {
  const wrap = h('div', { class: 'radios' });
  for (const [v, l] of options) {
    wrap.append(h('label', { class: 'check' }, h('input', { type: 'radio', name, value: v, checked: v === value }), h('span', {}, l)));
  }
  wrap.val = () => { const c = wrap.querySelector('input:checked'); return c ? c.value : null; };
  return wrap;
};
/* Choix en cartes : [{value, icon, title, text, tone, disabled}] → élément avec .val() et onchange. */
K.choices = function (items, value, onchange) {
  const wrap = h('div', { class: 'choices', role: 'radiogroup' });
  let cur = value;
  const draw = () => wrap.querySelectorAll('.choice').forEach((b) => { b.classList.toggle('on', b.dataset.v === String(cur)); b.setAttribute('aria-checked', b.dataset.v === String(cur)); });
  for (const it of items) {
    wrap.append(h('button', { type: 'button', class: 'choice', role: 'radio', dataset: { v: it.value }, disabled: !!it.disabled,
      onclick: () => { cur = it.value; draw(); if (onchange) onchange(cur); } },
    it.icon ? K.tile(it.icon, it.tone) : null, h('div', {}, h('b', {}, it.title), it.text ? h('span', {}, it.text) : null)));
  }
  draw();
  wrap.val = () => cur;
  return wrap;
};
/* Options avancées repliées par défaut. */
K.advanced = (title, ...kids) => h('details', { class: 'adv' }, h('summary', {}, K.icon('chevron-right', 'chev'), K.icon('sliders-horizontal'), title || 'Options avancées'),
  h('div', { class: 'adv-body' }, kids));
K.lines = (txt) => String(txt || '').split(/[\n,;]+/).map((s) => s.trim()).filter(Boolean);
K.form = (...rows) => h('div', { class: 'form' }, rows);
K.row = (...cells) => h('div', { class: 'form-row' }, cells);
K.note = (txt, kind = 'info') => h('div', { class: 'note note-' + kind },
  K.icon({ warn: 'triangle-alert', ok: 'circle-check', danger: 'circle-x' }[kind] || 'info'), h('div', { class: 'note-body' }, txt));

/* ================================================================== éléments d'affichage */
K.table = function (cols, rows, opts = {}) {
  const t = h('table', { class: 'tbl' + (opts.compact ? ' tbl-compact' : '') });
  t.append(h('thead', {}, h('tr', {}, cols.map((c) => h('th', { class: c.cls || '' }, c.label)))));
  const tb = h('tbody');
  if (!rows.length) tb.append(h('tr', {}, h('td', { colspan: cols.length, class: 'vide' }, opts.empty || 'Aucun élément.')));
  for (const r of rows) {
    const tr = h('tr');
    for (const c of cols) {
      const v = c.render ? c.render(r) : r[c.key];
      tr.append(h('td', { class: c.cls || '' }, v === undefined || v === null || v === '' ? '—' : v));
    }
    tb.append(tr);
  }
  t.append(tb);
  return h('div', { class: 'tbl-wrap' }, t);
};
K.card = (title, body, actions, icon) => h('section', { class: 'card' },
  h('div', { class: 'card-head' }, icon ? K.icon(icon) : null, h('h3', { class: 'card-title' }, title), actions ? h('div', { class: 'card-actions' }, actions) : null),
  h('div', { class: 'card-body' }, body));
/* Bouton : K.btn(libellé, action, classes, attributs, icône). L'action asynchrone désactive le bouton pendant son exécution. */
K.btn = (label, onclick, kind = '', attrs = {}, icon) => h('button', Object.assign({ class: 'btn ' + kind, type: 'button', onclick: async (e) => {
  const b = e.currentTarget; b.disabled = true; try { await onclick(e); } catch (er) { K.err(er); } finally { b.disabled = false; }
} }, attrs), icon ? K.icon(icon) : null, label);
K.dot = (state) => h('span', { class: 'dot dot-' + (state === 'ok' || state === 'active' || state === true ? 'ok' : state === 'warn' ? 'warn' : state === 'info' ? 'info' : state === 'off' || state === 'inactive' ? 'off' : 'ko') });
K.badge = (txt, kind = '') => h('span', { class: 'badge ' + (kind ? 'badge-' + kind : '') }, txt);
/* Pastille d'état avec icône : kind = ok | warn | danger | info | off | acc | pending. */
K.pill = function (txt, kind = 'off', icon) {
  const ico = icon === false ? null : (icon || { ok: 'circle-check', warn: 'triangle-alert', danger: 'circle-x', info: 'info', off: 'circle-minus', pending: 'clock', acc: 'circle-dot' }[kind]);
  return h('span', { class: 'pill pill-' + kind }, ico ? K.icon(ico) : null, txt);
};
K.bar = function (p, kind) {
  p = Math.max(0, Math.min(100, Math.round(p || 0)));
  const k = kind || (p >= 90 ? 'danger' : p >= 80 ? 'warn' : 'ok');
  const fill = h('span', { class: 'bar-fill bar-' + k }); fill.style.width = p + '%';
  return h('span', { class: 'bar', role: 'meter', 'aria-valuenow': p, 'aria-valuemin': 0, 'aria-valuemax': 100 }, fill);
};
/* Jauge circulaire SVG (capacité). */
K.gauge = function (p, label, sub, opts = {}) {
  p = Math.max(0, Math.min(100, Math.round(p || 0)));
  const r = 52, c = 2 * Math.PI * r;
  const svg = document.createElementNS(SVGNS, 'svg'); svg.setAttribute('viewBox', '0 0 132 132');
  const tr = document.createElementNS(SVGNS, 'circle'); tr.setAttribute('class', 'g-track');
  const v = document.createElementNS(SVGNS, 'circle'); v.setAttribute('class', 'g-val');
  for (const x of [tr, v]) { x.setAttribute('cx', 66); x.setAttribute('cy', 66); x.setAttribute('r', r); }
  v.setAttribute('stroke', p >= 90 ? '#c9705f' : p >= 80 ? '#e8b04f' : (opts.color || '#4fc0a7'));
  v.setAttribute('stroke-dasharray', c.toFixed(1));
  v.setAttribute('stroke-dashoffset', c.toFixed(1));
  requestAnimationFrame(() => requestAnimationFrame(() => v.setAttribute('stroke-dashoffset', (c * (1 - p / 100)).toFixed(1))));
  svg.append(tr, v);
  return h('div', { class: 'gauge' + (opts.small ? ' gauge-sm' : ''), role: 'meter', 'aria-valuenow': p, 'aria-label': label || 'occupation' },
    svg, h('div', { class: 'g-lbl' }, h('span', { class: 'g-pct' }, label !== undefined ? label : p + ' %'), sub ? h('span', { class: 'g-sub' }, sub) : null));
};
K.loading = (txt) => h('div', { class: 'loading' }, h('span', { class: 'spin' }), txt || 'Chargement…');
K.kv = (pairs) => h('dl', { class: 'kv' }, pairs.filter(Boolean).map(([k, v]) => [h('dt', {}, k), h('dd', {}, v === null || v === undefined || v === '' ? '—' : v)]));
/* État vide soigné : icône, titre, texte, actions. */
K.empty = (icon, title, text, actions, small) => h('div', { class: 'empty' + (small ? ' empty-sm' : '') },
  h('div', { class: 'empty-ico' }, K.icon(icon)), h('h3', {}, title), text ? h('p', {}, text) : null,
  actions && [].concat(actions).filter(Boolean).length ? h('div', { class: 'btn-row' }, actions) : null);
K.summary = (rows) => h('dl', { class: 'summary' }, rows.filter(Boolean).map(([k, v]) => h('div', { class: 'sum-row' }, h('dt', {}, k), h('dd', {}, v === null || v === undefined || v === '' ? '—' : v))));
K.rel = (icon, main, sub, href) => h(href ? 'a' : 'div', { class: 'rel', href }, K.icon(icon), h('div', { class: 'r-main' }, main, sub ? h('div', { class: 'r-sub' }, sub) : null),
  href ? K.icon('chevron-right', 'ico-sm') : null);
K.dsection = (title, icon, ...kids) => h('div', { class: 'detail-section' }, h('h4', {}, icon ? K.icon(icon) : null, title), kids);

/* ================================================================== en-tête de page (identité de la section) */
K.pageHead = function (title, sub, actions, opts = {}) {
  const s = K.section(K.cur);
  const head = h('header', { class: 'ph' },
    h('div', { class: 'ph-icon' }, K.icon(opts.icon || s.icon)),
    h('div', { class: 'ph-txt' },
      h('nav', { class: 'crumbs', 'aria-label': 'Fil d\'Ariane' }, h('a', { href: '#/dashboard' }, 'kastel'), K.icon('chevron-right'),
        h('span', {}, s.group), K.icon('chevron-right'), h('span', { class: 'here' }, s.label),
        (opts.crumbs || []).map((c) => [K.icon('chevron-right'), h('span', {}, c)])),
      h('h1', {}, title || s.label), sub ? h('div', { class: 'sub' }, sub) : null),
    actions && [].concat(actions).filter(Boolean).length ? h('div', { class: 'ph-actions' }, actions) : null,
    // bandeau de chiffres clés à la NSX : libellé au-dessus, valeur en dessous (l'icône n'est plus affichée)
    opts.stats && opts.stats.length ? h('div', { class: 'ph-stats' }, opts.stats.filter(Boolean).map(([, val, lbl]) =>
      h('span', { class: 'stat-chip' }, h('span', { class: 's-lbl' }, lbl), h('b', {}, val)))) : null);
  return head;
};

/* ================================================================== liste d'objets + panneau de détail
   K.master(el, { groups: [{ key, title, icon, items, cols, id(item), row(item) → { icon, tone, name, sub, cols: [[k, v]], end: [..],
   deleted }, empty: node, actions: [..] }], detail(item, group) → { icon, tone, title, sub, status, body, actions },
   search: true, filters: [{ key, label, icon, test(item, group) }], tools: [..] })
   La sélection est gardée dans l'URL (« sel=<groupe>:<id> »). */
K.master = function (el, o) {
  const q = K.params().q;
  let filtre = q.get('f') || 'all', texte = '';
  let sel = q.get('sel') || '';
  const split = h('div', { class: 'split' });
  const list = h('div', { class: 'olist' });
  const pane = h('aside', { class: 'detail-wrap' });
  split.append(list, pane);
  const setUrl = () => {
    const { path, q: qq } = K.params();
    if (sel) qq.set('sel', sel); else qq.delete('sel');
    if (filtre !== 'all') qq.set('f', filtre); else qq.delete('f');
    const s = qq.toString();
    history.replaceState(null, '', '#/' + path + (s ? '?' + s : ''));
  };
  const findSel = () => {
    if (!sel) return null;
    const i = sel.indexOf(':'); const gk = sel.slice(0, i), id = sel.slice(i + 1);
    const g = o.groups.find((x) => x.key === gk);
    const it = g && g.items.find((x) => String(g.id(x)) === id);
    return it ? { g, it } : null;
  };
  const drawDetail = () => {
    K.clear(pane);
    const f = findSel();
    split.classList.toggle('has-detail', !!f);
    list.querySelectorAll('.orow').forEach((r) => r.classList.toggle('sel', r.dataset.sel === sel));
    if (!f) return;
    const d = o.detail(f.it, f.g);
    const tile = K.tile(d.icon, d.tone, 'otile-lg');
    pane.append(h('section', { class: 'detail', 'aria-label': 'Détail' },
      h('div', { class: 'detail-head' }, tile, h('div', { class: 'dh-txt' }, h('h2', {}, d.title), d.sub ? h('div', { class: 'dh-sub' }, d.sub) : null,
        d.status ? h('div', { class: 'btn-row' }, d.status) : null),
      h('button', { class: 'modal-x', type: 'button', 'aria-label': 'Fermer le détail', onclick: () => { sel = ''; setUrl(); drawDetail(); } }, K.icon('x'))),
      h('div', { class: 'detail-body' }, d.body),
      d.actions && [].concat(d.actions).filter(Boolean).length ? h('div', { class: 'detail-foot' }, d.actions) : null));
  };
  const match = (it, g) => {
    if (filtre !== 'all') { const f = (o.filters || []).find((x) => x.key === filtre); if (f && !f.test(it, g)) return false; }
    if (texte) return JSON.stringify(it).toLowerCase().includes(texte);
    return true;
  };
  const drawList = () => {
    K.clear(list);
    for (const g of o.groups) {
      const items = g.items.filter((it) => match(it, g));
      if (g.hideIfEmpty && !g.items.length) continue;
      const box = h('section', { class: 'ogroup' });
      box.append(h('div', { class: 'ogroup-head' }, K.icon(g.icon), h('h3', {}, g.title, h('span', { class: 'count' }, '(' + items.length + (items.length !== g.items.length ? '/' + g.items.length : '') + ')')),
        g.actions ? h('div', { class: 'btn-row' }, g.actions) : null));
      if (!g.items.length) box.append(g.empty || K.empty(g.icon, 'Aucun élément', '', null, true));
      else if (!items.length) box.append(K.empty('search', 'Aucun résultat', 'Aucun élément ne correspond au filtre.', null, true));
      for (const it of items) {
        const r = g.row(it);
        const key = g.key + ':' + g.id(it);
        const row = h('div', { class: 'orow' + (r.deleted ? ' deleted' : ''), tabindex: 0, role: 'button', dataset: { sel: key },
          vars: { '--cols': String(g.cols || (r.cols || []).length) },
          onclick: () => { sel = sel === key ? '' : key; setUrl(); drawDetail(); },
          onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); row.click(); } } },
        K.tile(r.icon, r.tone),
        h('div', { class: 'o-main' }, h('div', { class: 'o-name', title: r.name }, r.name), r.sub ? h('div', { class: 'o-sub', title: typeof r.sub === 'string' ? r.sub : '' }, r.sub) : null),
        (r.cols || []).map(([k, v]) => h('div', { class: 'o-col' }, h('span', { class: 'k' }, k), h('span', { class: 'v' }, v === null || v === undefined || v === '' ? '—' : v))),
        h('div', { class: 'o-end' }, r.end || []), K.icon('chevron-right', 'chev'));
        box.append(row);
      }
      list.append(box);
    }
    drawDetail();
  };
  if (o.search !== false || (o.filters && o.filters.length) || o.tools) {
    const tb = h('div', { class: 'toolbar' });
    if (o.search !== false) {
      const inp = K.input({ type: 'search', 'aria-label': 'Filtrer la liste', title: 'Filtrer la liste' });
      inp.addEventListener('input', () => { texte = inp.value.trim().toLowerCase(); drawList(); });
      tb.append(h('div', { class: 'search' }, K.icon('search'), inp));
    }
    if (o.filters && o.filters.length) {
      const all = [{ key: 'all', label: 'Tout', icon: 'list' }].concat(o.filters);
      const chips = h('div', { class: 'chips' }, all.map((f) => {
        const n = f.key === 'all' ? o.groups.reduce((a, g) => a + g.items.length, 0) : o.groups.reduce((a, g) => a + g.items.filter((it) => f.test(it, g)).length, 0);
        return h('button', { type: 'button', class: 'chip' + (filtre === f.key ? ' on' : ''), dataset: { k: f.key },
          onclick: (e) => { filtre = f.key; chips.querySelectorAll('.chip').forEach((c) => c.classList.toggle('on', c === e.currentTarget)); setUrl(); drawList(); } },
        f.icon ? K.icon(f.icon) : null, f.label, h('span', { class: 'n' }, String(n)));
      }));
      tb.append(chips);
    }
    K.add(tb, h('div', { class: 'tb-spacer' }), o.tools || []);
    el.append(tb);
  }
  el.append(split);
  drawList();
  return { redraw: drawList };
};

/* ================================================================== assistant pas à pas
   K.wizard({ title, icon, tone, steps: [{ title, lead, render(ctx) → node, collect(ctx) → message d'erreur | undefined }],
   finish: [{ label, kind, icon, action(ctx) }] }) — le dernier pas est en général un récapitulatif. */
K.wizard = function (o) {
  const ctx = o.ctx || {};
  let i = 0;
  // pas sautés selon le contexte (skip(ctx) vrai) : ex. assistant HA, rôle « témoin » sans réseau ni disque
  const vis = () => o.steps.filter((s) => !s.skip || !s.skip(ctx));
  const steps = h('ol', { class: 'wiz-steps' });
  const main = h('div', { class: 'wiz-main' });
  const body = h('div', { class: 'wiz' }, steps, main);
  const btnPrev = h('button', { class: 'btn', type: 'button' }, K.icon('chevron-left'), 'Précédent');
  const btnNext = h('button', { class: 'btn btn-primary', type: 'button' }, 'Suivant', K.icon('chevron-right'));
  const finBtns = (o.finish || []).map((f) => h('button', { class: 'btn ' + (f.kind || 'btn-primary'), type: 'button' }, f.icon ? K.icon(f.icon) : null, f.label));
  const m = K.modal(o.title, body, [], { wide: true, raw: true, icon: o.icon, tone: o.tone, noFocus: true });
  const foot = h('div', { class: 'modal-foot' }, h('button', { class: 'btn btn-ghost left', type: 'button', onclick: () => m.close() }, 'Annuler'), btnPrev, btnNext, finBtns);
  m.box.append(foot);
  const draw = () => {
    K.add(K.clear(steps), vis().map((s, k) => h('li', { class: 'wiz-step' + (k === i ? ' cur' : k < i ? ' done' : '') },
      h('span', { class: 'n' }, k < i ? K.icon('check') : String(k + 1)), h('span', { class: 't' }, s.title))));
    const s = vis()[i];
    K.add(K.clear(main), h('h3', {}, s.title), s.lead ? h('p', { class: 'wiz-lead' }, s.lead) : null, s.render(ctx));
    btnPrev.hidden = i === 0;
    const last = i === vis().length - 1;
    btnNext.hidden = last;
    finBtns.forEach((b) => { b.hidden = !last; });
    const first = main.querySelector('input:not([type=checkbox]):not([type=radio]):not([disabled]), select, textarea');
    if (first) setTimeout(() => first.focus(), 30);
  };
  const collect = async () => {
    const s = vis()[i];
    if (!s.collect) return true;
    try {
      const err = await s.collect(ctx);
      if (err) { K.toast(err, 'error'); return false; }
    } catch (e) { K.err(e); return false; }
    return true;
  };
  btnPrev.addEventListener('click', () => { if (vis()[i].collect) { try { vis()[i].collect(ctx, true); } catch (_) { /* retour sans contrôle */ } } i--; draw(); });
  btnNext.addEventListener('click', async () => { if (await collect()) { i++; draw(); } });
  finBtns.forEach((b, k) => b.addEventListener('click', async () => {
    if (!(await collect())) return;
    b.disabled = true;
    try { const keep = await o.finish[k].action(ctx); if (keep !== true) m.close(); } catch (e) { K.err(e); } finally { b.disabled = false; }
  }));
  draw();
  return m;
};

/* ================================================================== confirmation destructive */
/* Ré-authentification d'un compte local : code TOTP, ou mot de passe du compte s'il n'a pas de double
   authentification (K.me.totp faux). */
K.reauthField = function () {
  const sansTotp = K.me && ((K.me.source === 'local' && K.me.totp === false) || K.me.source === 'ad');
  const inp = sansTotp ? K.input({ type: 'password', autocomplete: 'current-password', class: 'input', 'aria-label': 'Mot de passe du compte' })
    : K.input({ inputmode: 'numeric', autocomplete: 'one-time-code', maxlength: 6, class: 'input code-input', 'aria-label': 'Code TOTP à 6 chiffres' });
  return { inp, field: K.field(sansTotp ? 'Mot de passe du compte (ré-authentification)' : 'Code TOTP (ré-authentification)', inp) };
};

K.confirmDanger = function (title, message, name, onok) {
  const inp = K.input({ autocomplete: 'off', spellcheck: 'false' });
  const ra = K.reauthField();
  const body = h('div', {}, K.note(message, 'danger'),
    K.field(h('span', {}, 'Saisir ', h('code', {}, name), ' pour confirmer'), inp),
    K.me && (K.me.source === 'local' || K.me.source === 'ad') ? h('div', { class: 'form' }, h('div', { class: 'sep' }), ra.field) : null);
  K.modal(title, body, [{ label: 'Annuler', kind: 'btn-ghost' }, { label: 'Confirmer', kind: 'btn-danger-fill', icon: 'triangle-alert', action: async () => {
    if (inp.value !== name) { K.toast('Le nom saisi ne correspond pas.', 'error'); return true; }
    await onok(inp.value, K.me && K.me.totp === false ? ra.inp.value : ra.inp.value.trim());
  } }], { icon: 'triangle-alert', tone: 'danger' });
};


/* ================================================================== libellés et états propres à kastel */
K.ROLE_LABEL = { admin: 'administrateur', operator: 'opérateur', reader: 'lecture seule' };
/* Durée lisible (RPO, âge d'un point) : « 3 h 12 », « 2 j 4 h », « 45 s ». */
K.span = function (s) {
  if (s === null || s === undefined) return '—';
  s = Math.max(0, Math.floor(s));
  const j = K.lang === 'fr' ? ' j' : ' d';
  if (s < 60) return s + ' s';
  if (s < 3600) return Math.floor(s / 60) + ' min';
  if (s < 86400) return Math.floor(s / 3600) + ' h ' + String(Math.floor((s % 3600) / 60)).padStart(2, '0');
  return Math.floor(s / 86400) + j + ' ' + Math.floor((s % 86400) / 3600) + ' h';
};
K.secs = (s) => (s === null || s === undefined) ? '—' : K.num(s, s < 10 ? 1 : 0) + ' s';
const VM_STATE = { 'protégée': 'ok', 'en attente': 'info', 'RPO dépassé': 'warn', 'échec': 'danger', 'non protégée': 'off' };
K.vmState = (st) => K.pill(st, VM_STATE[st] || 'off');
const SESS_STATE = { 'en attente': ['pending', 'clock'], 'en cours': ['info', 'activity'], 'réussie': ['ok'], 'échec': ['danger'], 'annulée': ['off'] };
K.sessState = (st) => { const [k, i] = SESS_STATE[st] || ['off']; return K.pill(st, k, i); };
const VERIF = { 'vérifié': ['ok', 'badge-check'], 'non vérifié': ['off', 'circle-minus'], 'test en cours': ['info', 'activity'], 'échec du test': ['danger', 'circle-x'] };
K.verifState = (st) => { const [k, i] = VERIF[st] || ['off']; return K.pill(st, k, i); };
/* Catégorie d'une alerte (db.alert côté serveur) : types de session et contrôles du planificateur. */
K.ALERT_KIND = { sauvegarde: 'Sauvegarde', test: 'Test de restaurabilité', fichiers: 'Restauration de fichiers', restauration: 'Restauration de VM',
  nettoyage: 'Nettoyage du dépôt', depot: 'Dépôt', vcenter: 'vCenter', index: 'Index des fichiers', rpo: 'RPO', 'rpo-prouve': 'RPO prouvé',
  planificateur: 'Planificateur' };
K.KIND_LABEL = { sauvegarde: 'Sauvegarde', restauration: 'Restauration de VM', test: 'Test de restaurabilité', fichiers: 'Restauration de fichiers', nettoyage: 'Nettoyage du dépôt' };
K.KIND_ICON = { sauvegarde: 'save', restauration: 'rotate-ccw', test: 'badge-check', fichiers: 'file-down', nettoyage: 'trash-2' };
K.CONSIST = { applicative: 'cohérence applicative (VMware Tools)', brute: 'cohérence brute (sans quiescence)', 'arrêt': 'VM éteinte (cohérence d\'arrêt)' };
K.consist = (c) => K.CONSIST[c] || c || '—';
K.levelPill = (lvl) => K.pill(lvl === 'error' ? 'erreur' : lvl === 'warning' ? 'avertissement' : 'information', lvl === 'error' ? 'danger' : lvl === 'warning' ? 'warn' : 'info');
/* RPO coloré par rapport à la fréquence du SLA (vert ≤ 1 période, orange ≤ 2, rouge au-delà). */
K.rpo = function (s, freqH) {
  if (s === null || s === undefined) return K.pill('aucun point', 'off');
  const p = freqH ? s / (freqH * 3600) : 0;
  return K.pill(K.span(s), !freqH || p <= 1.05 ? 'ok' : p <= 2 ? 'warn' : 'danger', 'clock');
};
/* Ré-authentification TOTP (opérations sensibles) : renvoie le code saisi, ou null si annulé. Comptes OIDC : la
   vérification se fait côté serveur (redirection vers le fournisseur si l'authentification date de plus de 10 min). */
K.askTotp = function (title, message) {
  if (!K.me || (K.me.source !== 'local' && K.me.source !== 'ad')) return Promise.resolve('');
  return new Promise((resolve) => {
    const ra = K.reauthField();
    let done = false;
    K.modal(title, h('div', { class: 'form' }, message ? K.note(message, 'warn') : null, ra.field), [
      { label: 'Annuler', kind: 'btn-ghost' },
      { label: 'Valider', kind: 'btn-primary', icon: 'shield-check', action: () => { done = true; resolve(K.me.totp === false ? ra.inp.value : ra.inp.value.trim()); } },
    ], { icon: 'shield-check', onClose: () => { if (!done) resolve(null); } });
  });
};

/* Texte de plusieurs lignes venu du serveur (journal de session) : chaque ligne traduite à part (horodatage gardé). */
K.tLines = (txt) => String(txt).split('\n').map((l) => K.t(l)).join('\n');

/* ================================================================== suivi d'une session de l'appliance
   (GET /api/v1/sessions/{id} une fois par seconde : état, progression, journal) */
K.watchSession = function (sid, title, opts = {}) {
  return new Promise((resolve) => {
    const log = h('pre', { class: 'joblog' });
    const status = h('div', { class: 'jobstatus' }, h('span', { class: 'spin' }), ' ', K.t('En attente…'));
    const prog = h('div', { class: 'sess-prog' });
    const extra = h('div');
    let fini = false, timer = null, vu = 0;
    const m = K.modal(title, h('div', {}, status, prog, log, extra), [
      K.can('operator') ? { label: 'Annuler la session', kind: 'btn-danger left', icon: 'circle-slash', close: false, action: async () => {
        await K.post('/api/v1/sessions/' + encodeURIComponent(sid) + '/cancel'); K.toast('Annulation demandée.', 'info'); return true;
      } } : null,
      { label: 'Fermer', action: () => { if (!fini) K.toast('La session continue en arrière-plan (page Sessions).'); } },
    ].filter(Boolean), { wide: true, icon: opts.icon || 'activity', onClose: () => { clearTimeout(timer); if (!fini) resolve(null); } });
    async function tick() {
      let s;
      try { s = await K.get('/api/v1/sessions/' + encodeURIComponent(sid)); } catch (e) {
        K.clear(status).append(K.pill(K.t('Suivi impossible : ') + (e.detail || e.message), 'danger')); return;
      }
      const txt = s.log || '';
      if (txt.length !== vu) { log.textContent = K.tLines(txt); vu = txt.length; log.scrollTop = log.scrollHeight; }
      K.clear(prog).append(K.bar((s.progress || 0) * 100, 'ok'), h('span', { class: 'muted' }, Math.round((s.progress || 0) * 100) + ' %'));
      if (s.state === 'en attente' || s.state === 'en cours') {
        K.clear(status).append(h('span', { class: 'spin' }), ' ', K.sessState(s.state));
        timer = setTimeout(tick, 1000); return;
      }
      fini = true;
      const ann = m.foot.querySelector('.btn-danger'); if (ann) ann.remove();   // session terminée : plus rien à annuler
      K.clear(status).append(K.sessState(s.state), s.ended && s.started ? h('span', { class: 'muted' }, ' ', K.t('en {d}', { d: K.span(s.ended - s.started) })) : null);
      if (s.error) extra.append(K.note(s.error, 'danger'));
      if (opts.onDone) { try { opts.onDone(s, extra, m); } catch (_) { /* affichage seulement */ } }
      resolve(s);
    }
    tick();
  });
};

/* ================================================================== gabarit : barre du haut et navigation */
K.go = (route) => { if (location.hash !== '#/' + route) location.hash = '#/' + route; else K.route(); };
K.params = function () {
  const hsh = location.hash.replace(/^#\/?/, '');
  const [path, qs] = hsh.split('?');
  return { path: path || '', q: new URLSearchParams(qs || '') };
};
K.setQuery = function (kv) {
  const { path, q } = K.params();
  for (const [k, v] of Object.entries(kv)) { if (v === null || v === undefined || v === '') q.delete(k); else q.set(k, v); }
  const s = q.toString();
  history.replaceState(null, '', '#/' + path + (s ? '?' + s : ''));
};

function shell(bare) {
  const app = document.getElementById('app');
  let sh = app.querySelector('.shell');
  if (!sh) {
    sh = h('div', { class: 'shell' }, h('header', { class: 'topbar', id: 'topbar' }),
      h('nav', { class: 'subnav', id: 'subnav', 'aria-label': 'Rubriques' }), h('nav', { class: 'sidenav', id: 'sidenav', 'aria-label': 'Navigation principale' }),
      h('main', { class: 'main', id: 'main' }));
    app.append(sh);
  }
  sh.classList.toggle('bare', !!bare);
  return sh;
}

function topbar() {
  const tb = document.getElementById('topbar');
  K.clear(tb);
  const host = (K.setup && K.setup.hostname) || '';
  K.add(tb, K.me ? h('button', { class: 'tb-btn btn-icon nav-toggle', type: 'button', 'aria-label': 'Menu', onclick: () => document.body.classList.toggle('nav-open') }, K.icon('menu')) : null,
    h('a', { class: 'brand', href: '#/dashboard', 'aria-label': 'kastel — tableau de bord' }, h('img', { src: '/static/logo.svg', alt: '' }),
      h('span', { class: 'word' }, h('b', {}, 'k'), 'astel')),
    host ? h('span', { class: 'host-chip', title: 'Nom de la machine' }, K.icon('server', 'ico-sm'), host) : null,
    h('div', { class: 'topbar-spacer' }));
  if (K.me && K.alertCount) {
    tb.append(h('a', { class: 'tb-btn tb-update', href: '#/alerts', title: 'Alertes non acquittées' }, K.icon('bell'), String(K.alertCount)));
  }
  K.add(tb, K.me ? h('button', { class: 'tb-btn', type: 'button', title: 'Rafraîchir', 'aria-label': 'Rafraîchir', onclick: () => K.refresh() }, K.icon('refresh-cw')) : null,
    h('span', { class: 'tb-lang' }, K.icon('sparkles', 'ico-sm'), K.themeSelect('tb-lang-sel')),
    h('span', { class: 'tb-lang' }, K.icon('globe', 'ico-sm'), K.langSelect('tb-lang-sel')));
  if (!K.me) return;
  tb.append(userMenu(), h('button', { class: 'tb-btn', type: 'button', title: 'Déconnexion', onclick: async () => {
    try { const r = await K.api('POST', '/auth/logout', {}); location.href = (r && r.redirect) || '/'; } catch (e) { K.err(e); }
  } }, K.icon('log-out'), h('span', { class: 'txt' }, 'Déconnexion')));
}

/* Mon compte (menu utilisateur, règle commune § 3.2) : identifiant, rôle, méthode ; compte local : mot de passe et
   double authentification (TOTP). */
K.monCompte = function () {
  const me = K.me;
  const corps = h('div', { class: 'form' }, K.summary([['Identifiant', me.name], ['Rôle', K.t(K.ROLE_LABEL[me.role] || me.role)],
    ['Méthode de connexion', K.t({ local: 'compte local', oidc: 'Keycloak (OIDC)', ad: 'Active Directory', token: 'jeton d\'API' }[me.source] || me.source)],
    me.source === 'local' ? ['Double authentification (TOTP)', me.totp ? K.pill('active', 'ok', 'shield-check') : K.pill('inactive', 'off')] : null]));
  if (me.source !== 'local') {
    corps.append(K.note('Le mot de passe et la double authentification de ce compte se gèrent dans l\'annuaire.', 'info'));
    K.modal('Mon compte', corps, [{ label: 'Fermer', kind: 'btn-primary' }], { icon: 'user-cog', tone: 'system' });
    return;
  }
  const cur = K.input({ type: 'password', autocomplete: 'current-password' });
  const n1 = K.input({ type: 'password', autocomplete: 'new-password' });
  const n2 = K.input({ type: 'password', autocomplete: 'new-password' });
  corps.append(h('div', { class: 'sep' }), h('div', { class: 'label-upper' }, 'Changer le mot de passe'),
    h('div', { class: 'form-grid' }, K.field('Mot de passe actuel', cur), K.field('Nouveau mot de passe', n1, '12 caractères minimum'), K.field('Confirmation', n2)),
    h('div', { class: 'btn-row' }, K.btn('Changer le mot de passe', async () => {
      if (n1.value !== n2.value) { K.toast('Les mots de passe diffèrent.', 'error'); return; }
      await K.post('/api/v1/me/password', { current: cur.value, new: n1.value });
      cur.value = n1.value = n2.value = '';
      K.toast('Mot de passe changé.', 'ok');
    }, '', {}, 'key-round')),
    h('div', { class: 'sep' }), h('div', { class: 'label-upper' }, 'Double authentification (TOTP)'));
  const zone = h('div', { class: 'form' });
  corps.append(zone);
  const code = K.input({ inputmode: 'numeric', autocomplete: 'one-time-code', maxlength: 6, class: 'input code-input', 'aria-label': 'Code TOTP à 6 chiffres' });
  if (me.totp) {
    zone.append(K.field('Code actuel de l\'application', code), h('div', { class: 'btn-row' }, K.btn('Désactiver la double authentification', async () => {
      await K.post('/api/v1/me/totp/disable', { code: code.value.trim() });
      K.me.totp = false; K.toast('Double authentification désactivée.', 'ok'); m.close(); K.monCompte();
    }, 'btn-danger', {}, 'shield-off')));
  } else {
    zone.append(h('div', { class: 'btn-row' }, K.btn('Activer la double authentification', async () => {
      const r = await K.post('/api/v1/me/totp/start', {});
      K.clear(zone).append(h('div', { class: 'form-row' }, K.qr(r.qr_svg), h('div', { class: 'form' },
        K.field('Secret TOTP', h('code', { class: 'mono qr-secret' }, r.secret.replace(/(.{4})(?=.)/g, '$1 '))),
        K.advanced('URI otpauth', h('code', { class: 'mono wrap' }, r.uri)),
        K.field('Code à 6 chiffres', code),
        h('div', { class: 'btn-row' }, K.btn('Activer', async () => {
          await K.post('/api/v1/me/totp/enable', { code: code.value.trim() });
          K.me.totp = true; K.toast('Double authentification activée.', 'ok'); m.close(); K.monCompte();
        }, 'btn-primary', {}, 'shield-check')))));
    }, 'btn-primary', {}, 'shield-check')));
  }
  const m = K.modal('Mon compte', corps, [{ label: 'Fermer', kind: 'btn-ghost' }], { wide: true, icon: 'user-cog', tone: 'system' });
};

K.SOURCE_LABEL = { local: ' · compte local', oidc: ' · OIDC', ad: ' · Active Directory', token: ' · jeton d\'API' };

function userMenu() {
  const menu = h('div', { class: 'tb-menu', role: 'menu', hidden: true },
    h('button', { class: 'tb-menu-item', type: 'button', role: 'menuitem', onclick: () => { fermer(); K.monCompte(); } }, K.icon('user-cog'), 'Mon compte'),
    h('button', { class: 'tb-menu-item', type: 'button', role: 'menuitem', onclick: () => { fermer(); K.about(); } }, K.icon('info'), 'À propos de kastel'),
    h('a', { class: 'tb-menu-item', role: 'menuitem', href: '/api/docs', target: '_blank', rel: 'noopener' }, K.icon('file-json'), 'API (OpenAPI)'));
  const btn = h('button', { class: 'tb-user', type: 'button', 'aria-haspopup': 'menu', 'aria-expanded': 'false', title: 'Menu utilisateur',
    onclick: (e) => { e.stopPropagation(); if (menu.hidden) ouvrir(); else fermer(); } },
  h('span', { class: 'avatar' }, (K.me.name || '?').slice(0, 1).toUpperCase()),
  h('span', { class: 'txt' }, h('span', { class: 'nm' }, K.me.name), h('span', { class: 'role' }, K.t(K.ROLE_LABEL[K.me.role] || K.me.role) + K.t(K.SOURCE_LABEL[K.me.source] || ' · jeton d\'API'))),
  K.icon('chevron-down', 'ico-sm'));
  const ailleurs = (e) => { if (!menu.contains(e.target)) fermer(); };
  function ouvrir() { menu.hidden = false; btn.setAttribute('aria-expanded', 'true'); document.addEventListener('click', ailleurs); }
  function fermer() { menu.hidden = true; btn.setAttribute('aria-expanded', 'false'); document.removeEventListener('click', ailleurs); }
  return h('span', { class: 'tb-user-wrap' }, btn, menu);
}

/* À propos : nom, versions, auteurs, licence et code source (AGPL §13), slogan. Page #/about (tout rôle) ; le
   menu utilisateur y mène. */
K.aboutBody = function (a) {
  const lien = (href, txt) => h('a', { href, target: '_blank', rel: 'noopener' }, txt);
  return h('div', { class: 'about' },
    h('div', { class: 'about-head' }, h('img', { src: '/static/logo.svg', alt: '' }),
      h('div', {}, h('div', { class: 'about-nom' }, h('b', {}, 'k'), 'astel'),
        h('div', { class: 'about-ver' }, K.t('Version {v}', { v: a.version }), ' · ', K.t('Sauvegarde et reprise des VM vSphere')))),
    h('blockquote', { class: 'about-slogan' },
      h('p', {}, K.t('L\'intelligence artificielle est formidable, ne lui faites pas confiance.')),
      h('p', { class: 'about-slogan-2' }, K.t('kastel a été écrit avec l\'aide d\'une IA : malgré tous ses talents, elle se trompe parfois, exactement comme les humains. Vérifiez vos sauvegardes 😊'))),
    K.kv([
      ['Auteurs', K.t('Gregory Roche et Claude Code')],
      ['Licence', h('span', {}, a.license, ' · ', lien(a.license_url, K.t('texte de la licence')))],
      ['Code source', lien(a.source_url, a.source_url)],
      ['Application', a.version],
      ['Appliance (OVA)', a.appliance],
      ['Moteur de données', a.engine || '—'],
      ['Plugin du vSphere Client', h('span', {}, a.plugin.version, ' · ', K.t(a.plugin.registered ? 'enregistré' : 'non enregistré'))],
      ['API', lien('/api/docs', '/api/docs')],
    ]),
    h('p', { class: 'about-ts' }, K.t('Logiciel libre : vous pouvez le redistribuer et le modifier selon les termes de la licence GNU Affero GPL, version 3 ou ultérieure. Tout utilisateur de l\'appliance par le réseau peut obtenir le code source correspondant à l\'adresse ci-dessus.')));
};
K.about = function () { location.hash = '#/about'; };
K.pages.about = {
  title: 'À propos',
  async render(e) {
    const a = await K.get('/api/v1/about');
    e.append(K.pageHead(null, 'Version, auteurs, licence et code source de kastel.'), h('div', { class: 'card about-page' }, K.aboutBody(a)));
  }
};

function subnav(active) {
  const sn = document.getElementById('subnav');
  if (!sn) return;
  K.clear(sn);
  const cur = K.section(active).group;
  const vus = new Set();
  for (const s of K.SECTIONS) {
    if (!K.visible(s) || vus.has(s.group)) continue;
    vus.add(s.group);
    sn.append(h('a', { class: 'subnav-item' + (s.group === cur ? ' active' : ''), href: '#/' + s.key, 'aria-current': s.group === cur ? 'true' : null }, s.group));
  }
}

function sidenav(active) {
  subnav(active);
  const nav = document.getElementById('sidenav');
  K.clear(nav);
  let group = null, box = null;
  for (const s of K.SECTIONS) {
    if (!K.visible(s) || s.pied) continue;
    if (s.group !== group) { group = s.group; box = h('div', { class: 'nav-group' }, h('div', { class: 'nav-group-title' }, group)); nav.append(box); }
    const a = h('a', { class: 'nav-item' + (s.key === active ? ' active' : ''), href: '#/' + s.key, 'aria-current': s.key === active ? 'page' : null,
      onclick: () => document.body.classList.remove('nav-open') }, K.icon(s.icon), h('span', {}, s.label));
    K.tone(a, s.sec, '--nav-c'); a.style.setProperty('--nav-rgb', K.hexRgb(K.secHex(s.sec)));
    box.append(a);
  }
  /* pied : version et lien « À propos » sur une ligne (le menu tient sans défilement à 1366×768) */
  nav.append(h('div', { class: 'nav-foot' }, h('b', {}, 'kastel ' + ((K.setup && K.setup.version) || '')), ' · ',
    h('a', { href: '#/about', class: 'nav-foot-link' + (active === 'about' ? ' active' : ''), 'aria-current': active === 'about' ? 'page' : null,
      title: K.t('Sauvegarde et restauration de VM vSphere') }, K.t('À propos'))));
}

K.refresh = function () { K.route(true); };
K.loadAlerts = async function () {
  try { const a = await K.get('/api/v1/alerts'); K.alertCount = a.length; } catch (_) { K.alertCount = 0; }
  topbar();
};

let routeSeq = 0;
K.route = async function (soft) {
  const seq = ++routeSeq;
  const { path: raw, q } = K.params();
  const path = raw.split('/')[0];
  if (!K.setup) { try { K.setup = await K.get('/api/v1/setup'); } catch (e) { K.setup = { needs_enrollment: false, hostname: '' }; } }
  if (K.setup.needs_enrollment && path !== 'setup') { location.hash = '#/setup'; return; }
  if (!K.me && path !== 'login' && path !== 'setup') {
    try { K.me = await K.api('GET', '/api/v1/me', undefined, { noAuthRedirect: true }); } catch (_) { K.me = null; }
    if (!K.me) { location.hash = '#/login' + (path ? '?next=' + encodeURIComponent(raw) : ''); return; }
    K.loadAlerts();
  }
  const name = path || (K.me ? 'dashboard' : 'login');
  const page = K.pages[name] || K.pages.dashboard;
  const bare = name === 'login' || name === 'setup';
  shell(bare);
  K.cur = K.pages[name] ? name : 'dashboard';
  document.body.dataset.section = bare ? 'dashboard' : K.section(K.cur).sec;
  topbar();
  if (!bare) sidenav(K.cur);
  const main = document.getElementById('main');
  if (!soft) { K.clear(main).append(K.loading()); window.scrollTo(0, 0); }
  try {
    const content = h('div', { class: bare ? 'page-bare' : 'page' });
    await page.render(content, q);
    if (seq !== routeSeq) return;
    const top = window.scrollY;
    if (soft) main.style.minHeight = main.offsetHeight + 'px';
    K.clear(main).append(content);
    if (soft) {
      window.scrollTo({ top, behavior: 'instant' });
      requestAnimationFrame(() => { main.style.minHeight = ''; if (window.scrollY !== top) window.scrollTo({ top, behavior: 'instant' }); });
    }
    document.title = K.t(bare ? (page.title || 'kastel') : K.section(K.cur).label) + ' · kastel' + (K.setup.hostname ? ' · ' + K.setup.hostname : '');
  } catch (e) {
    if (seq !== routeSeq) return;
    if (e.status === 401) return;
    K.clear(main).append(h('div', { class: 'page' }, K.pageHead(null, null), K.note(K.t('Erreur : ') + (e.detail || e.message), 'danger')));
  }
};
/* Rafraîchissement périodique d'une page (tableau de bord, sessions) : arrêté au changement de page. */
K.autoRefresh = function (ms) {
  const cur = K.cur;
  clearTimeout(K._auto);
  K._auto = setTimeout(() => { if (K.cur === cur && !document.querySelector('.modal-back') && !document.hidden) K.route(true); else if (K.cur === cur) K.autoRefresh(ms); }, ms);
};

window.addEventListener('hashchange', () => {
  clearTimeout(K._auto);
  document.querySelectorAll('.modal-back:not(.sticky)').forEach((m) => m.remove());
  K.route();
});
window.addEventListener('DOMContentLoaded', async () => {
  await K.setLang(langInitiale(), { save: false, redraw: false });
  K.route();
});
