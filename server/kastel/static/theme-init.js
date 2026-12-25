/* kastel — chargé de façon synchrone dans <head>, avant la première peinture : pose le thème (choix mémorisé
   « kastel.theme », sinon celui du système) et la langue (choix mémorisé « kastel.lang », sinon celle du navigateur)
   pour qu'aucune page (connexion, assistant, interface) ne s'affiche d'abord dans le mauvais thème. app.js reprend
   ensuite la main (sélecteurs, suivi en direct du thème du système). Fichier séparé : la CSP interdit les scripts
   en ligne. */
(function () {
  'use strict';
  var r = document.documentElement, th = null, lg = null;
  try { th = localStorage.getItem('kastel.theme'); lg = localStorage.getItem('kastel.lang'); } catch (e) { /* stockage indisponible */ }
  if (th !== 'light' && th !== 'dark') {
    th = window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
  }
  if (lg !== 'fr' && lg !== 'en') {
    lg = /^fr\b/i.test((navigator.languages && navigator.languages[0]) || navigator.language || 'fr') ? 'fr' : 'en';
  }
  r.setAttribute('data-theme', th);
  r.setAttribute('lang', lg);
  var meta = document.querySelector('meta[name=color-scheme]');
  if (meta) meta.setAttribute('content', th);
})();
