/* kastel — page « Ports » (Administration) : flux réseau (source → destination, port, TCP/UDP/ICMP, sens, service,
   obligatoire, chiffrement, défaut et où le changer), ports à l'écoute sur l'appliance, un schéma par façon de
   déployer (SVG générés par tools/docs/schema-ports.py, thème de l'interface) et règles de pare-feu à copier.
   Données : GET /api/v1/ports (server/kastel/ports.py, chaque texte en français et en anglais). */
'use strict';
(function () {
  const { h } = K;
  const i = () => (K.lang === 'en' ? 1 : 0);
  const SENS = { 'entrant': ['entrant', 'inbound'], 'sortant': ['sortant', 'outbound'], 'hors appliance': ['hors appliance', 'outside the appliance'] };
  const PROTO_EN = { 'UDP ou TCP': 'UDP or TCP', 'UDP et TCP': 'UDP and TCP' };

  async function schema(id) {
    const box = h('div', { class: 'ports-schema' }, K.loading('Chargement du schéma…'));
    try {
      const r = await fetch(`/static/ports/kastel-ports-${id}-${K.lang === 'en' ? 'en' : 'fr'}.svg`, { credentials: 'same-origin' });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      const doc = new DOMParser().parseFromString(await r.text(), 'image/svg+xml');
      const svg = doc.documentElement;
      if (svg.nodeName !== 'svg') throw new Error('SVG');
      box.replaceChildren(document.importNode(svg, true));
    } catch (e) {
      box.replaceChildren(K.note(K.t('Schéma indisponible : {e}', { e: e.message }), 'warn'));
    }
    return box;
  }

  K.pages.ports = {
    title: 'Ports',
    async render(el) {
      const d = await K.get('/api/v1/ports');
      el.append(K.pageHead(null, 'Tous les flux réseau de kastel, relevés sur le code et sur une appliance en service : à ouvrir dans les pare-feu entre l\'appliance, vCenter, les hôtes ESXi, le dépôt et les services d\'infrastructure. Flèche des schémas : du client vers le serveur.'));
      const n = i();
      el.append(K.card('Flux', K.table([
        { label: K.t('Source'), render: (f) => f.src[n] },
        { label: K.t('Destination'), render: (f) => f.dst[n] },
        { label: K.t('Port'), render: (f) => h('code', {}, f.port) },
        { label: K.t('Protocole'), render: (f) => K.badge(n ? (PROTO_EN[f.proto] || f.proto) : f.proto, f.proto === 'TCP' ? 'info' : f.proto === 'ICMP' ? 'acc' : 'warn') },
        { label: K.t('Sens'), render: (f) => (SENS[f.sens] || [f.sens, f.sens])[n] },
        { label: K.t('Service'), render: (f) => f.service[n] },
        { label: K.t('Obligatoire'), render: (f) => (f.obligatoire ? K.badge(K.t('oui'), 'ok') : K.badge(K.t('non'))) },
        { label: K.t('Chiffrement'), render: (f) => f.chiffre[n] },
        { label: K.t('Défaut / où le changer'), render: (f) => f.defaut[n] },
      ], d.flux, { compact: true }), null, 'network'));
      el.append(K.card('Ports à l\'écoute sur l\'appliance', h('ul', { class: 'ports-ecoute' },
        d.ecoute.map((e) => h('li', {}, h('code', {}, e.adresse), ' ', e.proto, ' — ', e.processus[n]))), null, 'ethernet-port'));
      for (const s of d.schemas) el.append(K.card(s.titre[n], await schema(s.id), null, 'cable'));
      const regles = d.regles_nft[n];
      const pre = h('pre', { class: 'pre ports-regles' }, regles);
      el.append(K.card('Règles de pare-feu (nftables)', h('div', {},
        K.note('Pare-feu placé entre la production et la zone de sauvegarde : adresses à remplacer par celles du site.', 'info'), pre),
        [K.btn('Copier', async () => {
          try { await navigator.clipboard.writeText(regles); K.toast('Copié.', 'ok'); } catch (_) { K.toast('Copie impossible : sélectionner le texte.', 'warn'); }
        }, 'btn-ghost', {}, 'copy')], 'shield'));
    }
  };
})();
