#!/usr/bin/env node
/* Rend le schéma vivant de l'interface (server/kastel/static/pages/schema.js, K.liveSchema) en SVG texte, hors
   navigateur, avec un DOM minimal : utilisé par les tests (server/tests/test_schemas.py) pour vérifier que chaque
   lien relie deux boîtes. Argument : fr (défaut) ou en. Données d'exemple en entrée standard (JSON, forme de GET /api/v1/schema), SVG en sortie. */
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');

class Node {}
class Text extends Node {
  constructor(s) { super(); this.s = s; }
  toString() { return this.s.replace(/&/g, '&amp;').replace(/</g, '&lt;'); }
}
class Element extends Node {
  constructor(tag) { super(); this.tag = tag; this.attrs = {}; this.kids = []; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  append(...c) { for (const x of c) if (x !== null && x !== undefined && x !== false) this.kids.push(x instanceof Node ? x : new Text(String(x))); }
  toString() {
    const a = Object.entries(this.attrs).map(([k, v]) => ` ${k}="${v.replace(/&/g, '&amp;').replace(/"/g, '&quot;')}"`).join('');
    return `<${this.tag}${a}>${this.kids.join('')}</${this.tag}>`;
  }
}
const document = { createElementNS: (_ns, tag) => new Element(tag), createTextNode: (s) => new Text(s) };
// langue : argument « en » → dictionnaire de l'interface (static/i18n/en.json), même algorithme que app.js
const LANG = process.argv[2] === 'en' ? 'en' : 'fr';
let DICO = {}, MOTIFS = [];
if (LANG === 'en') {
  const d = JSON.parse(fs.readFileSync(path.join(__dirname, '..', '..', 'server', 'kastel', 'static', 'i18n', 'en.json'), 'utf8'));
  DICO = d.exact || {};
  MOTIFS = (d.patterns || []).map(([src, out]) => [new RegExp('^(?:' + src + ')$'), out]);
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
const tr = (s) => { if (LANG === 'fr' || !s) return s; const c = String(s).trim(); const t = c ? traduit(c, 0) : null; return t === null ? s : String(s).replace(c, () => t); };
const K = {
  pages: {},
  t: (s, v) => { const r = tr(s); return v ? String(r).replace(/\{(\w+)\}/g, (m, k) => (v[k] === undefined ? m : String(v[k]))) : r; },
  plural: (n, a, b) => `${n} ${tr(n > 1 ? b : a)}`,
  bytes: (n) => `${n} o`,
  date: (n) => String(n),
  h: (tag, attrs, ...kids) => { const e = new Element(tag); for (const [k, v] of Object.entries(attrs || {})) e.setAttribute(k, v); e.append(...kids.flat(Infinity)); return e; },
};
const ctx = { K, document, Node, console };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(path.join(__dirname, '..', '..', 'server', 'kastel', 'static', 'pages', 'schema.js'), 'utf8'), ctx);
const data = JSON.parse(fs.readFileSync(0, 'utf8'));
const div = K.liveSchema(data);
process.stdout.write(String(div.kids[0]));
