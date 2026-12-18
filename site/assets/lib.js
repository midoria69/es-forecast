/* Fonctions pures du site (aucun accès au navigateur) : testables avec Node, utilisables dans la page.
   Chargé avant app.js ; exposé dans window.ESFLib, ou via module.exports sous Node. */
(function (root, factory) {
  const lib = factory();
  if (typeof module === 'object' && module.exports) module.exports = lib;
  else root.ESFLib = lib;
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  /* Version attendue des fichiers JSON (écrite par le pipeline dans « schema_version »). */
  const SCHEMA_VERSION = 2;

  /* Vocabulaire expliqué en une phrase, pour les débutants. L'ordre compte : les expressions longues d'abord. */
  const GLOSSARY = [
    ['2 pour 1', 'Objectif deux fois plus loin que le stop : pour 1 $ risqué, 2 $ visés. Il faut gagner environ 1 fois sur 3 pour ne pas perdre, frais compris.'],
    ['Pas de signal', 'Le modèle n’a pas prouvé, sur des créneaux jamais vus, qu’il devine le sens mieux que le hasard. On affiche donc 50 % au lieu d’une fausse précision.'],
    ['fourchette', 'Zone où le prix a 80 % de chances de finir : 10 % de risque d’aller plus bas, 10 % plus haut.'],
    ['amplitude', 'Distance entre le point le plus haut et le plus bas du créneau, en points. Elle mesure l’agitation, pas le sens.'],
    ['AUC', 'Mesure de 0,5 à 1 : 0,5 = le modèle ne fait pas mieux qu’une pièce de monnaie, 1 = parfait.'],
    ['Brier', 'Note des probabilités annoncées : plus elle est basse, mieux c’est. On la compare à la prévision naïve (toujours la fréquence moyenne).'],
    ['calibration', 'Quand le modèle annonce 60 %, la hausse arrive-t-elle environ 6 fois sur 10 ? C’est ce que vérifie la calibration.'],
    ['gamma', 'Sensibilité des options au prix. Gamma positif : les banques amortissent les mouvements. Négatif : elles les amplifient.'],
    ['flip', 'Niveau de prix où le gamma des options change de signe : au-dessus le marché est plus calme, en dessous plus nerveux.'],
    ['VIX', 'Indice de volatilité attendue du S&P 500 sur 30 jours. Plus il est haut, plus le marché s’attend à bouger.'],
    ['excursion', 'Distance maximale parcourue depuis le prix d’entrée dans un sens (vers le haut ou vers le bas) pendant le créneau.'],
    ['espérance', 'Gain moyen par transaction si la même situation se répétait très souvent, coûts compris. Négative : on perd en moyenne.'],
    ['straddle', 'Achat d’un call et d’un put au même prix. Son prix indique le mouvement que le marché des options attend.'],
    ['VIX1D', 'Volatilité implicite à 1 jour du S&P 500 : le mouvement que le marché attend pour la séance du jour.'],
    ['hors-échantillon', 'Testé sur des données que le modèle n’a jamais vues pendant son apprentissage.'],
    ['stop', 'Ordre qui coupe la perte si le prix va contre vous.'],
  ];

  const esc = (t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

  /* Découpe un texte en morceaux {text} / {term, tip} ; chaque terme n'est annoté qu'une fois par texte.
     Les mots sont reconnus entiers (« amplitude » oui, « amplitudes » oui, « gammas » non) et sans tenir compte de la casse. */
  function glossarize(text, glossary) {
    const gl = glossary || GLOSSARY;
    if (typeof text !== 'string' || !text) return [{ text: text == null ? '' : String(text) }];
    const used = new Set();
    const hits = [];
    for (const [term, tip] of gl) {
      const re = new RegExp('(^|[^\\p{L}\\p{N}])(' + esc(term) + ')(s?)(?![\\p{L}\\p{N}])', 'iu');
      const m = re.exec(text);
      if (!m || used.has(term)) continue;
      const start = m.index + m[1].length;
      const end = start + m[2].length + m[3].length;
      if (hits.some((h) => start < h.end && end > h.start)) continue;     // chevauchement avec un terme déjà pris
      used.add(term);
      hits.push({ start, end, term: text.slice(start, end), tip });
    }
    hits.sort((a, b) => a.start - b.start);
    const out = [];
    let pos = 0;
    for (const h of hits) {
      if (h.start > pos) out.push({ text: text.slice(pos, h.start) });
      out.push({ term: h.term, tip: h.tip });
      pos = h.end;
    }
    if (pos < text.length) out.push({ text: text.slice(pos) });
    return out;
  }

  /* Contrôle d'un fichier publié : objet, version de schéma compatible. Retourne null si tout va bien, sinon un message. */
  function checkFile(name, obj, opts) {
    const need = (opts && opts.required) || [];
    if (obj == null || typeof obj !== 'object' || Array.isArray(obj)) return `${name}.json : contenu illisible`;
    const v = obj.schema_version != null ? obj.schema_version : obj.schema;
    if (v != null && Number(v) !== SCHEMA_VERSION) {
      return `${name}.json : version ${v} au lieu de ${SCHEMA_VERSION} (le site et le calcul ne sont pas à la même version : relancez le calcul)`;
    }
    const missing = need.filter((k) => obj[k] === undefined);
    if (missing.length) return `${name}.json : champ(s) manquant(s) ${missing.join(', ')}`;
    return null;
  }

  /* Budget du jour : stop maximal autorisé (en points) pour une perte maximale en dollars. */
  function budgetStatus(o) {
    const pv = o.pointValue || 50, cost = o.costPts || 0;
    const left = Math.max(0, o.maxDayLoss - (o.lossToday || 0));
    const perTrade = Math.min(left, o.maxTradeLoss == null ? left : o.maxTradeLoss);
    const maxStop = Math.max(0, perTrade / pv - cost);
    const stopLoss = (o.stopPts + cost) * pv;
    return { left, perTrade, maxStop, stopLoss, tooBig: stopLoss > perTrade + 1e-9, exhausted: left <= 0 };
  }

  /* Position d'un résultat par rapport à sa fourchette 80 % : 'dans', 'au-dessus', 'au-dessous'. */
  function bandPosition(realized, q10, q90) {
    if (realized == null || q10 == null || q90 == null) return null;
    return realized > q90 ? 'au-dessus' : realized < q10 ? 'au-dessous' : 'dans';
  }

  /* Résultat d'un trade de l'utilisateur. MÊME formule que esf/direction/trades.py (result) :
     brut = ±(sortie − entrée) en points, net = brut − coût (par contrat), dollars = net × 50 × contrats, réussi si net > 0. */
  function tradeResult(t, cfg) {
    const c = Object.assign({ costPts: 0.75, pointValue: 50 }, cfg || {});
    const side = String(t.side).toLowerCase();
    const s = side === 'buy' || side === 'achat' || side === 'long' ? 1 : -1;
    const entry = Number(t.entry), exit = Number(t.exit), n = Number(t.contracts == null ? 1 : t.contracts);
    if (![entry, exit, n].every(Number.isFinite) || n < 1) return null;
    const gross = s * (exit - entry), net = gross - c.costPts;
    return { grossPts: gross, netPts: net, netUsd: net * c.pointValue * n, success: net > 0 };
  }

  /* Règles de risque sur [{date, window, contracts, netUsd}] : retourne les messages d'avertissement. */
  function checkRules(trades, cfg) {
    const c = Object.assign({ maxWindow: 1, maxDay: 2, maxLossDay: 1000 }, cfg || {});
    const byW = {}, byD = {}, loss = {}, out = [];
    for (const t of trades) {
      const n = Number(t.contracts == null ? 1 : t.contracts), kw = t.date + ' ' + t.window;
      byW[kw] = (byW[kw] || 0) + n;
      byD[t.date] = (byD[t.date] || 0) + n;
      loss[t.date] = (loss[t.date] || 0) + (Number(t.netUsd) || 0);
    }
    for (const k of Object.keys(byW)) if (byW[k] > c.maxWindow) out.push(`${k} : ${byW[k]} contrats (maximum ${c.maxWindow} par créneau)`);
    for (const k of Object.keys(byD)) if (byD[k] > c.maxDay) out.push(`${k} : ${byD[k]} contrats (maximum ${c.maxDay} par jour)`);
    for (const k of Object.keys(loss)) if (loss[k] < -c.maxLossDay) out.push(`${k} : perte de ${Math.round(-loss[k])} $ (limite ${c.maxLossDay} $ par jour)`);
    return out;
  }

  /* CSV : une valeur contenant virgule, point-virgule, guillemet ou saut de ligne est entourée de guillemets. */
  function toCsv(cols, rows) {
    const q = (v) => { const t = v == null ? '' : String(v); return /[",;\n]/.test(t) ? '"' + t.replace(/"/g, '""') + '"' : t; };
    return [cols.join(',')].concat(rows.map((r) => cols.map((c) => q(r[c])).join(','))).join('\n') + '\n';
  }

  return { SCHEMA_VERSION, GLOSSARY, glossarize, checkFile, budgetStatus, bandPosition, tradeResult, checkRules, toCsv };
});
