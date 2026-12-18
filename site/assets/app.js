/* ES · Fenêtres de marché — affichage des fichiers JSON publiés par le pipeline.
   Rien n'est calculé ici : le navigateur ne fait que lire data/latest.json, performance.json
   et history.json (ou data/bundle.js quand la page est ouverte directement depuis un dossier). */
(() => {
  'use strict';

  const TZ = 'Europe/Paris';
  const SVG_NS = 'http://www.w3.org/2000/svg';
  const REFRESH_MS = 5 * 60 * 1000;
  const Lib = window.ESFLib;
  const NBSP = ' ';

  /* ------------------------------------------------------------------ DOM */
  const append = (node, kids) => {
    for (const k of kids.flat(Infinity)) {
      if (k == null || k === false) continue;
      node.append(k.nodeType ? k : document.createTextNode(String(k)));
    }
    return node;
  };
  const setProps = (node, props) => {
    for (const [k, v] of Object.entries(props || {})) {
      if (v == null || v === false) continue;
      if (k === 'class') node.setAttribute('class', v);
      else if (k === 'style') {
        for (const [sk, sv] of Object.entries(v)) {
          if (sk.startsWith('--')) node.style.setProperty(sk, sv); else node.style[sk] = sv;
        }
      } else if (k.startsWith('on') && typeof v === 'function') node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v === true ? '' : v);
    }
  };
  const h = (tag, props, ...kids) => { const n = document.createElement(tag); setProps(n, props); return append(n, kids); };
  const s = (tag, props, ...kids) => { const n = document.createElementNS(SVG_NS, tag); setProps(n, props); return append(n, kids); };

  /* ------------------------------------------------------------------ formats */
  const nfs = [0, 1, 2, 3, 4].map((d) => new Intl.NumberFormat('fr-FR', { minimumFractionDigits: d, maximumFractionDigits: d }));
  const num = (x, d = 0) => {
    if (x == null || Number.isNaN(x)) return '–';
    const r = Math.round(x * 10 ** d) / 10 ** d;
    return nfs[d].format(r === 0 ? 0 : r);
  };
  const signed = (x, d = 0) => {
    if (x == null || Number.isNaN(x)) return '–';
    const r = Math.round(x * 10 ** d) / 10 ** d;
    return (r > 0 ? '+' : '') + nfs[d].format(r === 0 ? 0 : r);
  };
  const pct = (x, d = 0) => (x == null ? '–' : num(x * 100, d) + NBSP + '%');

  const dtf = (o) => new Intl.DateTimeFormat('fr-FR', { timeZone: TZ, ...o });
  const fDay = dtf({ weekday: 'long', day: 'numeric', month: 'long' });
  const fDayShort = dtf({ weekday: 'short', day: 'numeric', month: 'short' });
  const fHour = dtf({ hour: '2-digit', minute: '2-digit' });
  const fDate = dtf({ day: '2-digit', month: '2-digit' });
  const when = (iso) => `${fDay.format(new Date(iso))}, ${fHour.format(new Date(iso))}`;
  const whenShort = (iso) => `${fDayShort.format(new Date(iso))} ${fHour.format(new Date(iso))}`;

  const dur = (ms) => {
    const m = Math.max(0, Math.round(ms / 60000));
    if (m < 1) return "moins d'une minute";
    if (m < 60) return `${m} min`;
    const hh = Math.floor(m / 60);
    if (hh < 48) return `${hh} h ${String(m % 60).padStart(2, '0')}`;
    return `${Math.round(hh / 24)} jours`;
  };
  const ago = (iso) => `il y a ${dur(Date.now() - new Date(iso).getTime())}`;
  const countdown = (w) => {
    const now = Date.now(), a = new Date(w.start).getTime(), b = new Date(w.end).getTime();
    if (now < a) return { text: `commence dans ${dur(a - now)}`, live: false };
    if (now < b) return { text: 'en cours', live: true };
    return { text: 'terminé', live: false };
  };

  /* ------------------------------------------------------------------ données */
  const REQUIRED = { latest: ['windows'], performance: ['metrics', 'gates'], history: ['rows'], market: [] };
  const OPTIONAL = ['direction'];   // fichiers facultatifs (v1.4.0) : absents, le reste du site fonctionne
  /* Chaque fichier est contrôlé seul : un fichier absent ou illisible n'empêche pas d'afficher les autres.
     Seul latest.json est indispensable ; pour les autres, la section concernée affiche un message clair. */
  function assemble(raw) {
    const data = {}, problems = {};
    for (const n of Object.keys(REQUIRED)) {
      const err = raw[n] === undefined ? `${n}.json : fichier absent` : Lib.checkFile(n, raw[n], { required: REQUIRED[n] });
      if (err && !(n === 'market' && raw[n] === undefined)) problems[n] = err;
      data[n] = err ? (n === 'market' ? {} : null) : raw[n];
    }
    if (problems.latest) throw new Error(problems.latest);
    for (const n of OPTIONAL) {
      const err = raw[n] === undefined ? null : Lib.checkFile(n, raw[n], { required: [] });
      if (err) problems[n] = err;
      data[n] = err ? null : (raw[n] === undefined ? null : raw[n]);
    }
    data.problems = problems;
    return data;
  }

  async function loadAll() {
    if (location.protocol === 'file:' && window.ESF) return assemble({ ...window.ESF }); // page ouverte depuis un dossier
    const raw = {};
    await Promise.all(Object.keys(REQUIRED).concat(OPTIONAL).map(async (n) => {
      try {
        const r = await fetch(`data/${n}.json?t=${Date.now()}`, { cache: 'no-store' });
        if (r.ok) raw[n] = await r.json();
      } catch (e) { /* fichier absent ou JSON mal formé : traité dans assemble */ }
    }));
    if (raw.latest === undefined && window.ESF) return assemble({ ...window.ESF });
    return assemble(raw);
  }

  /* ------------------------------------------------------------------ la règle en points */
  const NICE = [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500];
  const LEVELS = [
    ['vwap', 'VWAP', 'VWAP (24 dernières barres)'],
    ['poc', 'POC', 'POC : prix le plus échangé'],
    ['vah', 'VAH', 'VAH : haut de la zone de valeur (70 % du volume)'],
    ['val', 'VAL', 'VAL : bas de la zone de valeur (70 % du volume)'],
    ['pivot', 'Pivot', 'Pivot (24 dernières barres)'],
    ['r1', 'R1', 'Résistance R1'],
    ['s1', 'S1', 'Support S1'],
    ['gex_flip', 'Flip γ', 'Flip gamma des options (en niveau ES)'],
    ['gex_call_wall', 'Mur C', 'Mur de calls (en niveau ES)'],
    ['gex_put_wall', 'Mur P', 'Mur de puts (en niveau ES)'],
  ];

  function ruler(w) {
    const ref = w.price_ref;
    const lo = w.low80 - ref, hi = w.high80 - ref, med = w.median_target - ref;
    const ext = Math.max(Math.abs(lo), Math.abs(hi), w.expected_range_pts / 2, 4);
    const base = ext * 1.4;
    const step = NICE.find((n) => (2 * base) / n <= 8) || 1000;
    const half = Math.ceil(base / step) * step;
    const pos = (p) => ((p + half) / (2 * half)) * 100;
    const el = h('div', { class: 'ruler', role: 'img',
      'aria-label': `Fourchette à 80 % de ${signed(lo, 1)} à ${signed(hi, 1)} points autour de ${num(ref, 2)}, médiane ${signed(med, 1)}, amplitude attendue ${num(w.expected_range_pts, 0)} points.` });

    // graduation
    el.append(h('div', { class: 'r-axis' }));
    for (let p = -half; p <= half + 1e-9; p += step) {
      el.append(h('div', { class: 'r-tick', style: { left: pos(p) + '%' } }));
      el.append(h('div', { class: 'r-tick-lab', style: { left: pos(p) + '%' } }, p === 0 ? '0' : signed(p)));
    }
    // fourchette 80 %
    el.append(h('div', { class: 'r-band', style: { left: pos(lo) + '%', width: pos(hi) - pos(lo) + '%' },
      title: `80 % des cas : ${signed(lo, 1)} à ${signed(hi, 1)} pts (${num(w.low80, 2)} – ${num(w.high80, 2)})` },
      h('span', { class: 'e lo' }, signed(lo, 1)), h('span', { class: 'e hi' }, signed(hi, 1))));
    // référence et médiane
    el.append(h('div', { class: 'r-ref', style: { left: pos(0) + '%' } }));
    el.append(h('div', { class: 'r-ref-lab', style: { left: pos(0) + '%' } }, `Réf. ${num(ref, 2)}`));
    el.append(h('div', { class: 'r-med', style: { left: pos(med) + '%' } }));
    el.append(h('div', { class: 'r-med-lab', style: { left: pos(med) + '%' } }, `médiane ${signed(med, 1)}`));
    // niveaux clés : une piste sous la graduation ; les niveaux dont les libellés se chevaucheraient
    // sont regroupés en une colonne, ce qui évite tout trait traversant un chiffre
    const rulerPx = Math.max(240, Math.min(660, (document.getElementById('app')?.clientWidth || 360) - 80));
    const minGap = (76 / rulerPx) * 100; // largeur d'un libellé, en % de la règle
    const inView = LEVELS
      .map(([k, short, long]) => ({ k, short, long, v: w.levels?.[k] }))
      .filter((l) => l.v != null && Math.abs(l.v - ref) <= half)
      .sort((a, b) => a.v - b.v)
      .map((l) => ({ ...l, x: pos(l.v - ref) }));
    const clusters = [];
    inView.forEach((l) => {
      const last = clusters[clusters.length - 1];
      if (last && l.x - last[last.length - 1].x < minGap) last.push(l); else clusters.push([l]);
    });
    if (inView.length) el.append(h('div', { class: 'r-track' }));
    let tall = 0;
    clusters.forEach((c) => {
      tall = Math.max(tall, c.length);
      const flip = c[0].x > 62;
      c.forEach((l) => el.append(h('div', { class: 'r-lvl-dot', style: { left: l.x + '%' }, title: `${l.long} : ${num(l.v, 2)}` })));
      el.append(h('div', { class: 'r-lvl-col' + (flip ? ' flip' : ''),
        style: flip ? { right: 100 - c[c.length - 1].x + '%' } : { left: c[0].x + '%' } },
        c.map((l) => h('div', { title: `${l.long} : ${num(l.v, 2)}` }, `${l.short} ${num(l.v, 0)}`))));
    });
    // amplitude haut-bas : une largeur, pas une position
    const r = w.expected_range_pts;
    const ampTop = inView.length ? 140 + tall * 15 + 18 : 140;
    el.append(h('div', { class: 'r-amp', style: { top: ampTop + 'px', left: pos(-r / 2) + '%', width: pos(r / 2) - pos(-r / 2) + '%' } }));
    el.append(h('div', { class: 'r-amp-lab', style: { top: ampTop + 15 + 'px', left: pos(0) + '%' } }, `amplitude haut–bas attendue : ${num(r, 0)} pts`));
    el.style.height = ampTop + 40 + 'px';
    return el;
  }

  /* ------------------------------------------------------------------ blocs de page */
  function banners(latest) {
    const out = [];
    if (latest.is_demo) {
      out.push(h('div', { class: 'banner banner-demo', role: 'status' },
        h('span', { class: 'banner-ico', 'aria-hidden': 'true' }, '⚠'),
        h('div', null, h('b', null, 'Données synthétiques de démonstration. '),
          "Ces prévisions ne viennent d'aucune donnée de marché réelle et ne doivent servir à aucune décision. Lancez le pipeline en mode réel pour les remplacer.")));
    }
    if (!latest.is_demo && latest.stale) {
      out.push(h('div', { class: 'banner banner-stale', role: 'status' },
        h('span', { class: 'banner-ico', 'aria-hidden': 'true' }, '◔'),
        h('div', null, h('b', null, 'Données de marché anciennes. '),
          `Dernière barre reçue : ${whenShort(latest.data_through)}. Normal le week-end ou un jour férié ; sinon, vérifiez la planification.`)));
    }
    const genAge = Date.now() - new Date(latest.generated_at).getTime();
    if (!latest.is_demo && genAge > 12 * 3600 * 1000) {
      out.push(h('div', { class: 'banner banner-stale', role: 'status' },
        h('span', { class: 'banner-ico', 'aria-hidden': 'true' }, '◔'),
        h('div', null, h('b', null, 'Prévisions non actualisées. '),
          `Dernier calcul ${ago(latest.generated_at)}. Les créneaux affichés peuvent être dépassés.`)));
    }
    const rel = latest.reliability || {};
    out.push(h('div', { class: 'banner banner-verdict' + (rel.direction_reliable ? ' ok' : '') },
      h('span', { class: 'banner-ico', 'aria-hidden': 'true' }, rel.direction_reliable ? '▲' : '≈'),
      h('div', null, h('b', null, 'Verdict du modèle. '), rel.message || '')));
    return h('div', { class: 'banners' }, out);
  }

  function windowBlock(w, rel) {
    const reliable = !!w.p_up_is_model;
    const up = w.p_up, dn = w.p_down;
    const lo = w.low80 - w.price_ref, hi = w.high80 - w.price_ref, med = w.median_target - w.price_ref;
    const cd = countdown(w);

    let big, sub;
    if (reliable) {
      const bull = up >= 0.5;
      big = h('div', { class: 'dir-big' }, bull ? '▲ Biais haussier' : '▼ Biais baissier');
      sub = h('p', { class: 'dir-sub' }, `Le modèle donne ${pct(Math.max(up, dn))} de chances à ${bull ? 'la hausse' : 'la baisse'} sur ce créneau. À confirmer en démo avant tout usage.`);
    } else {
      big = h('div', { class: 'dir-big none' }, 'Pas de signal');
      sub = h('p', { class: 'dir-sub' }, "Les pourcentages ci-dessus sont le taux de base historique de ce créneau, pas une prévision : le modèle n'a pas montré d'avantage hors-échantillon.");
    }

    const left = h('div', null,
      h('div', { class: 'dir-label' }, 'Direction sur le créneau'),
      big,
      h('div', { class: 'split' + (reliable ? '' : ' faded'), role: 'img', 'aria-label': `Hausse ${pct(up)}, baisse ${pct(dn)}` },
        h('i', { class: 'u', style: { width: up * 100 + '%' } }), h('i', { class: 'd', style: { width: dn * 100 + '%' } })),
      h('div', { class: 'split-lab' }, h('span', { class: 'u' }, `▲ Hausse ${pct(up)}`), h('span', { class: 'd' }, `▼ Baisse ${pct(dn)}`)),
      sub);

    const ctx = w.context || {};
    const regime = w.p_highvol >= 0.5 ? 'agité' : 'calme';
    const facts = h('dl', { class: 'facts' },
      fact('Fourchette à 80 %', h('span', { class: 'big' }, `${signed(lo, 1)} / ${signed(hi, 1)}`), `points · ${num(w.low80, 2)} – ${num(w.high80, 2)}`),
      fact('Cible médiane', h('span', { class: 'big' }, `${signed(med, 1)}`), `points · ${num(w.median_target, 2)}`),
      fact('Amplitude haut–bas', h('span', { class: 'big' }, `${num(w.expected_range_pts, 0)} pts`), `écart attendu entre le plus haut et le plus bas · moteur ${ENGINE_LABEL[w.range_engine] || w.range_engine || '–'}`),
      w.excursions ? fact('Hausse / baisse maximales', h('span', { class: 'big' }, `+${num(w.excursions.up50, 0)} / −${num(w.excursions.dn50, 0)}`),
        `points depuis l’entrée (médiane) · prudent 80 % : +${num(w.excursions.up80, 0)} / −${num(w.excursions.dn80, 0)} · ${w.excursions.source}`) : null,
      fact('Régime de volatilité', regime, `${pct(w.p_highvol)} de probabilité de régime agité`),
      fact('VIX de la veille', num(ctx.vix, 1), `mouvement implicite ±${num(ctx.vix_move_pts, 0)} pts · réalisé ±${num(ctx.realized_vol_pts, 0)} pts${ctx.vix1d != null ? ` · VIX1D ${num(ctx.vix1d, 1)} (±${num(ctx.vix1d_move_pts, 0)} pts)` : ''}`),
      ctx.implied_move_pts != null ? fact('Mouvement implicite des options', `±${num(ctx.implied_move_pts, 0)} pts`, `prix du straddle à la monnaie, échéance dans ${num(ctx.implied_move_days, 1)} jour${ctx.implied_move_days >= 2 ? 's' : ''}`) : null,
      fact('Contexte', ctx.trend ? `tendance ${ctx.trend}` : '–', ctx.fomc_day ? 'jour de décision du FOMC (annonce à 20h)' : ctx.macro_in_window ? 'publication macro dans le créneau' : (ctx.macro_today ? 'publication macro ailleurs dans la journée' : 'pas de publication macro connue')),
      fact('Flux estimé (24 h)', ctx.flow_imbalance_24h == null ? '–' : (Math.abs(ctx.flow_imbalance_24h) < 0.03 ? 'équilibré' : ctx.flow_imbalance_24h > 0 ? 'acheteur' : 'vendeur'), ctx.flow_imbalance_24h == null ? 'indisponible' : `${signed(ctx.flow_imbalance_24h * 100, 1)} % du volume · estimé à partir des barres, pas le carnet d’ordres`),
      fact('Courbe du VIX', ctx.ts_3m == null ? '–' : (ctx.ts_3m > 0.02 ? 'contango' : ctx.ts_3m < -0.02 ? 'backwardation' : 'plate'), ctx.ts_3m == null ? 'indisponible' : `3 mois ${signed(ctx.ts_3m * 100, 1)} % au-dessus du VIX`));

    const lvRows = [['last', 'Dernier prix des barres'], ...LEVELS.map(([k, , long]) => [k, long])]
      .filter(([k]) => w.levels?.[k] != null)
      .sort((a, b) => w.levels[b[0]] - w.levels[a[0]])
      .map(([k, label]) => h('tr', null,
        h('td', null, label),
        h('td', { class: 'r num' }, num(w.levels[k], 2)),
        h('td', { class: 'r num' }, signed(w.levels[k] - w.price_ref, 1) + ' pts')));
    const levels = h('details', { class: 'levels' },
      h('summary', null, 'Tous les niveaux clés'),
      h('div', { class: 'tbl-wrap' }, h('table', null,
        h('thead', null, h('tr', null, h('th', null, 'Niveau'), h('th', { class: 'r' }, 'Prix'), h('th', { class: 'r' }, 'Écart à la référence'))),
        h('tbody', null, lvRows))));

    const status = h('span', { class: 'chip' + (cd.live ? ' live' : ''), 'data-start': w.start, 'data-end': w.end }, cd.text);
    return h('article', { class: 'win' },
      h('div', { class: 'win-title' },
        h('h3', null, `${w.id === 'EU' ? 'Ouverture Europe' : 'Ouverture États-Unis'} · ${w.label}`),
        h('span', { class: 'when' }, when(w.start)), status,
        (w.events || []).map((e) => h('span', { class: 'chip warn', title: e.name }, `${fHour.format(new Date(e.time))} · ${e.name}`))),
      h('div', { class: 'win-grid' }, left,
        h('div', null,
          h('div', { class: 'instrument' },
            h('div', { class: 'instrument-cap' }, 'Écart attendu par rapport au prix du début de créneau, en points'),
            ruler(w),
            h('div', { class: 'ruler-key' },
              h('span', null, h('b', null, 'Bande bleue'), ' : 80 % des créneaux comparables finissent là'),
              h('span', null, h('b', null, 'Pointillé'), ' : médiane'),
              h('span', null, h('b', null, 'Points'), ' : niveaux clés'))),
          facts, levels)));
  }
  const ENGINE_LABEL = { ml: 'modèle principal', vix: 'VIX calibré', vix1d: 'VIX1D calibré', har: 'HAR', blend: 'HAR + modèle' };
  const fact = (label, value, small) => h('div', { class: 'fact' }, h('dt', null, label), h('dd', null, value, small ? h('small', null, small) : null));

  function forecasts(latest) {
    return h('section', { id: 'previsions' },
      h('div', { class: 'sec-head' }, h('h2', null, 'Prochains créneaux'),
        h('span', { class: 'sub' }, 'Heure de Paris · points d’indice ES')),
      h('p', { class: 'lead', style: { marginBottom: '22px' } },
        "La fourchette dit jusqu'où le prix va probablement aller, pas dans quel sens. Appliquez-la au prix réel à l'ouverture du créneau."),
      latest.windows.filter((w) => state.win === 'ALL' || w.id === state.win).map((w) => windowBlock(view(w), latest.reliability)));
  }

  /* ------------------------------------------------------------------ fiabilité */
  const gateText = (g) => {
    switch (g.id) {
      case 'vol': return `Modèle ${num(g.value, 1)} bp contre ${num(g.threshold, 1)} bp pour le VIX seul`;
      case 'auc': return `AUC ${num(g.value, 3)} (seuil ${num(g.threshold, 2)})`;
      case 'auc_ci': return `Borne basse ${num(g.value, 3)} (doit dépasser ${num(g.threshold, 2)})`;
      case 'coverage': return `Couverture ${num(g.value, 2)} (cible ${String(g.threshold).replace(/\./g, ',')})`;
      case 'brier': return `Brier ${num(g.value, 4)} contre ${num(g.threshold, 4)} pour la prévision naïve`;
      default: return `${g.value} / ${g.threshold}`;
    }
  };

  function gatesList(gates) {
    return h('ul', { class: 'gates' }, gates.map((g) => h('li', null,
      h('span', { class: 'ico ' + (g.passed ? 'ok' : 'ko'), 'aria-label': g.passed ? 'validé' : 'non validé' }, g.passed ? '✓' : '✕'),
      h('span', null, g.label.replace(/(\d)\.(\d)/g, '$1,$2')),
      h('span', { class: 'val' }, gateText(g)))));
  }

  function benchmarkBars(m) {
    const rows = [
      ['Notre modèle', m.mae_range_bp, true],
      ['VIX seul', m.mae_range_vix_bp, false],
      ['Volatilité EWMA', m.mae_range_ewma_bp, false],
      ['Moyenne historique', m.mae_range_mean_bp, false],
    ].filter((r) => r[1] != null).sort((a, b) => a[1] - b[1]);
    const max = Math.max(...rows.map((r) => r[1]));
    return h('div', { class: 'bars', role: 'list' }, rows.map(([lab, v, me]) =>
      h('div', { class: 'bar-row' + (me ? ' me' : ''), role: 'listitem', title: `${lab} : ${num(v, 1)} bp` },
        h('span', { class: 'lab' }, lab),
        h('span', { class: 'track' }, h('span', { class: 'fill', style: { width: (v / max) * 100 + '%' } })),
        h('span', { class: 'v' }, `${num(v, 1)} bp`))));
  }

  function calibrationChart(cal) {
    const LO = 0.3, HI = 0.7, X = (p) => ((Math.min(HI, Math.max(LO, p)) - LO) / (HI - LO)) * 100;
    const svg = s('svg', { viewBox: '-6 -6 112 112', role: 'img', class: 'calib',
      'aria-label': 'Probabilité annoncée contre fréquence observée de hausse' });
    svg.append(s('rect', { x: 0, y: 0, width: 100, height: 100, fill: 'none', stroke: 'var(--line)', 'stroke-width': 1 }));
    [0.4, 0.5, 0.6].forEach((g) => {
      svg.append(s('line', { x1: X(g), x2: X(g), y1: 0, y2: 100, stroke: 'var(--grid)', 'stroke-width': 1 }));
      svg.append(s('line', { x1: 0, x2: 100, y1: 100 - X(g), y2: 100 - X(g), stroke: 'var(--grid)', 'stroke-width': 1 }));
    });
    svg.append(s('line', { x1: 0, y1: 100, x2: 100, y2: 0, stroke: 'var(--muted)', 'stroke-width': 1.2, 'stroke-dasharray': '3 3' }));
    cal.forEach((b) => {
      const r = 2.6 + Math.sqrt(b.n) * 0.28;
      svg.append(s('circle', { cx: X(b.p_mean), cy: 100 - X(b.freq_up), r, fill: 'var(--up)', 'fill-opacity': 0.9, stroke: 'var(--surface)', 'stroke-width': 1.5 },
        s('title', null, `Annoncé ${pct(b.p_mean, 1)} · observé ${pct(b.freq_up, 1)} · ${b.n} créneaux`)));
    });
    return h('div', null,
      h('div', { class: 'chart-box calib' }, svg),
      h('div', { class: 'ax-lab', style: { maxWidth: '300px' } }, h('span', null, '30 %'), h('span', null, 'probabilité annoncée de hausse'), h('span', null, '70 %')));
  }

  function equityChart(bt) {
    if (!bt || !bt.n_trades || !bt.equity?.length) {
      return h('p', { class: 'muted' }, 'Aucun signal au-dessus du seuil : pas de courbe à afficher.');
    }
    const pts = bt.equity;
    const ys = pts.map((p) => p.pts), lo = Math.min(0, ...ys), hi = Math.max(0, ...ys), span = hi - lo || 1;
    const X = (i) => (i / Math.max(1, pts.length - 1)) * 600, Y = (v) => 180 - ((v - lo) / span) * 170 - 5;
    const svg = s('svg', { viewBox: '0 0 600 180', preserveAspectRatio: 'none', role: 'img',
      'aria-label': `Courbe cumulée du backtest, ${num(bt.total_net_pts, 0)} points au total` });
    svg.style.height = '170px';
    svg.append(s('line', { x1: 0, x2: 600, y1: Y(0), y2: Y(0), stroke: 'var(--muted)', 'stroke-width': 1, 'stroke-dasharray': '4 4', 'vector-effect': 'non-scaling-stroke' }));
    svg.append(s('polyline', { points: pts.map((p, i) => `${X(i).toFixed(1)},${Y(p.pts).toFixed(1)}`).join(' '),
      fill: 'none', stroke: bt.total_net_pts >= 0 ? 'var(--up)' : 'var(--down)', 'stroke-width': 2, 'vector-effect': 'non-scaling-stroke', 'stroke-linejoin': 'round' }));
    return h('div', null, h('div', { class: 'chart-box' }, svg),
      h('div', { class: 'ax-lab' }, h('span', null, fDate.format(new Date(pts[0].t))), h('span', null, `plus bas ${signed(lo, 0)} · plus haut ${signed(hi, 0)} pts`), h('span', null, fDate.format(new Date(pts[pts.length - 1].t)))));
  }

  function phaseList(perf) {
    const g = Object.fromEntries((perf.gates || []).map((x) => [x.id, x.passed]));
    const hasExtras = (perf.features || []).some((f) => f.startsWith('x_'));
    const ok = (b) => (b ? ['validé', 'ok'] : ['critère non atteint', '']);
    const phase2 = ['auc', 'auc_ci', 'coverage', 'brier'].every((k) => g[k]);
    const rows = [
      [0, 'Audit de la première version', ['terminé', 'ok']],
      [1, 'Données et volatilité', ok(g.vol)],
      [2, 'Direction par machine learning', ok(phase2)],
      [3, 'Options et microstructure', hasExtras ? ['variables actives', 'ok'] : ['instantanés en cours de collecte', 'wait']],
      [4, 'Valorisation et facteurs', (perf.features || []).some((f) => /cape|pe|erp/.test(f)) ? ['variables actives', 'ok'] : ['données à brancher (extras.csv)', 'wait']],
      [5, 'Pipeline automatisé', ['actif', 'ok']],
      [6, 'Site web', ['actif', 'ok']],
    ];
    return h('ol', { class: 'phases' }, rows.map(([n, name, [st, cls]]) =>
      h('li', null, h('span', { class: 'n' }, n), h('span', null, name), h('span', { class: 'st ' + cls }, st))));
  }

  function reliability(perf) {
    const m = perf.metrics, bt = perf.backtest || {};
    const passed = (perf.gates || []).filter((g) => g.passed).length;
    const per = m.period ? `du ${fDate.format(new Date(m.period.start))} au ${fDate.format(new Date(m.period.end))}` : '';
    return h('section', { id: 'fiabilite' },
      h('div', { class: 'sec-head' }, h('h2', null, 'Peut-on s’y fier ?'),
        h('span', { class: 'sub' }, `${passed} critères sur ${perf.gates.length} validés · ${m.n} créneaux testés hors-échantillon ${per}`)),
      h('p', { class: 'lead', style: { marginBottom: '26px' } },
        'Chaque mesure vient de prévisions faites sur des créneaux que le modèle n’avait jamais vus, avec une pause entre entraînement et test pour éviter les fuites d’information.'),
      h('div', { class: 'cols two' },
        h('div', null, h('div', { class: 'card-title' }, 'Critères de passage'), h('p', { class: 'card-sub' }, 'Fixés avant les tests ; un critère manqué reste affiché.'), gatesList(perf.gates),
          perf.multiplicity ? h('p', { class: 'card-sub', style: { marginTop: '12px' } }, 'Tests multiples : ' + perf.multiplicity.message) : null),
        h('div', null, h('div', { class: 'card-title' }, 'Erreur sur l’amplitude, en points de base'), h('p', { class: 'card-sub' }, 'Écart moyen entre l’amplitude prévue et réelle d’un créneau. Plus bas, c’est mieux.'), benchmarkBars(m))),
      h('div', { class: 'cols two', style: { marginTop: '40px' } },
        h('div', null, h('div', { class: 'card-title' }, 'Les probabilités sont-elles justes ?'),
          h('p', { class: 'card-sub' }, 'Chaque point regroupe des créneaux de même probabilité annoncée. Sur la diagonale, la probabilité annoncée correspond à la fréquence réelle.'),
          calibrationChart(m.calibration || [])),
        h('div', null, h('div', { class: 'card-title' }, 'Règle simple, nets de coûts'),
          h('p', { class: 'card-sub' }, `Acheter ou vendre à l’ouverture selon la probabilité, sortir à la fin du créneau, ${num(bt.cost_pts ?? 0, 2)} point de coût aller-retour. À lire avec prudence : plus on essaie de réglages, plus le résultat paraît bon.`),
          equityChart(bt),
          bt.n_trades ? h('div', { class: 'stats' },
            stat('Transactions', num(bt.n_trades)),
            stat('Gain net moyen', signed(bt.mean_net_pts, 2) + ' pt', bt.mean_net_pts < 0),
            stat('Taux de réussite', pct(bt.win_rate)),
            stat('Statistique t', num(bt.t_stat, 2))) : null,
          bt.n_trades && Math.abs(bt.t_stat) < 2
            ? h('p', { class: 'notice' }, `Non significatif (t = ${num(bt.t_stat, 2)}, seuil usuel 2) : cette courbe ne se distingue pas du hasard, même si elle monte par moments.`)
            : null)),
      h('div', { style: { marginTop: '40px', maxWidth: '640px' } },
        h('div', { class: 'card-title' }, 'Avancement de la feuille de route'), phaseList(perf)));
  }
  const stat = (label, value, neg) => h('div', { class: 'stat' }, h('b', { class: neg ? 'neg' : '' }, value), h('span', null, label));

  /* ------------------------------------------------------------------ suivi en conditions réelles */
  /* Prévu contre réalisé : bande 80 % annoncée (grise) et mouvement réel (point), en points autour du prix de référence. */
  function trackChart(rows) {
    const pts = rows.slice(0, 40).reverse().map((r) => ({
      lo: r.q10 * r.price_ref, hi: r.q90 * r.price_ref, real: r.realized_ret * r.price_ref, t0: r.t0, w: r.window,
    }));
    if (pts.length < 2) return null;
    const W = 760, H = 230, L = 44, R = 12, T = 14, B = 26;
    const vals = pts.flatMap((p) => [p.lo, p.hi, p.real]);
    const m = Math.max(...vals.map(Math.abs)) * 1.1 || 1;
    const X = (i) => L + (i + 0.5) / pts.length * (W - L - R), Y = (v) => T + (1 - (v + m) / (2 * m)) * (H - T - B);
    const bw = Math.max(3, Math.min(14, (W - L - R) / pts.length * 0.6));
    const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, class: 'track-chart', role: 'img',
      'aria-label': `Prévu contre réalisé sur ${pts.length} créneaux : ${pts.filter((p) => Lib.bandPosition(p.real, p.lo, p.hi) === 'dans').length} résultats dans la fourchette à 80 %.` });
    [-m, 0, m].forEach((v) => {
      svg.append(s('line', { x1: L, x2: W - R, y1: Y(v), y2: Y(v), stroke: 'var(--line)', 'stroke-width': v === 0 ? 1.5 : 1 }));
      svg.append(s('text', { x: L - 6, y: Y(v) + 4, 'text-anchor': 'end', class: 'svg-t' }, signed(v, 0)));
    });
    pts.forEach((p, i) => {
      const pos = Lib.bandPosition(p.real, p.lo, p.hi);
      svg.append(s('rect', { x: X(i) - bw / 2, y: Y(p.hi), width: bw, height: Math.max(2, Y(p.lo) - Y(p.hi)), rx: 3, class: 'band' }));
      svg.append(s('circle', { cx: X(i), cy: Y(p.real), r: 5, class: pos === 'dans' ? 'dot-in' : 'dot-out' },
        s('title', null, `${fDayShort.format(new Date(p.t0))} ${p.w === 'EU' ? '08h–10h' : '14h–16h'} : fourchette ${signed(p.lo, 0)} à ${signed(p.hi, 0)} pts, réalisé ${signed(p.real, 1)} pts (${pos})`)));
    });
    return h('div', null,
      h('div', { class: 'card-title' }, 'Prévu contre réalisé'),
      h('p', { class: 'card-sub' }, 'Chaque colonne grise est la fourchette à 80 % annoncée avant le créneau ; le point est le mouvement réel (bleu : dans la fourchette, orange : en dehors). Environ 8 points sur 10 devraient être bleus.'),
      svg);
  }

  function tracking(history, latest) {
    if (!history) return h('section', { id: 'suivi' }, h('div', { class: 'sec-head' }, h('h2', null, 'Suivi des prévisions publiées')),
      h('div', { class: 'section-error' }, 'Le fichier de suivi (history.json) est absent ou illisible : relancez le calcul.'));
    const sm = history.summary || {};
    const rows = (history.rows || []).filter((r) => r.realized_ret != null);
    const pending = (history.rows || []).filter((r) => r.realized_ret == null).length;
    let body;
    if (!rows.length) {
      body = h('div', { class: 'empty' }, `Aucun créneau archivé n’est encore terminé (${pending} en attente). Les premiers résultats apparaissent dès la fin d’un créneau suivant une prévision ; c’est le seul test vraiment honnête, car ces prévisions ont été publiées avant le résultat.`);
    } else {
      const shown = rows.slice(0, 15);
      const tr = (r) => {
        const ref = r.price_ref, real = r.realized_ret * ref;
        const up = r.realized_up >= 0.5;
        return h('tr', null,
          h('td', null, `${fDayShort.format(new Date(r.t0))} · ${r.window === 'EU' ? '08h–10h' : '14h–16h'}`),
          h('td', { class: 'r num' }, pct(r.p_up)),
          h('td', { class: 'r num' }, h('span', { class: up ? 'pill-up' : 'pill-down' }, `${up ? '▲' : '▼'} ${signed(real, 1)} pts`)),
          h('td', { class: 'r num' }, r.in_band == null ? '–' : h('span', { class: r.in_band ? 'mark-ok' : 'mark-ko', 'aria-label': r.in_band ? 'dans la fourchette' : 'hors de la fourchette' }, r.in_band ? '✓' : '✕'),
            ` ${signed(r.q10 * ref, 0)} / ${signed(r.q90 * ref, 0)}`),
          h('td', { class: 'r num' }, `${num(r.range * ref, 0)} / ${num(r.realized_range * ref, 0)} pts`));
      };
      body = h('div', null,
        sm.n_resolved >= 30 && sm.n_resolved < 100 ? h('p', { class: 'notice', style: { marginBottom: '18px' } },
          `${sm.n_resolved} créneaux jugés : on peut commencer à regarder l’amplitude et la fourchette, mais pas encore conclure sur la direction (il faut au moins 100 créneaux).`) : null,
        sm.n_resolved < 30 ? h('p', { class: 'notice', style: { marginBottom: '18px' } },
          `Seulement ${sm.n_resolved} créneau${sm.n_resolved > 1 ? 'x' : ''} jugé${sm.n_resolved > 1 ? 's' : ''} : trop peu pour conclure. Attendez au moins 30 créneaux (environ deux semaines) avant de tirer une leçon de ces pourcentages.`) : null,
        h('div', { class: 'stats', style: { marginBottom: '22px' } },
          stat('Créneaux jugés', num(sm.n_resolved)), stat('Sens correct', pct(sm.hit_rate)),
          stat('Dans la fourchette (cible 80 %)', pct(sm.coverage_10_90)),
          stat('Erreur d’amplitude', num(sm.mean_abs_range_error_bp, 1) + ' bp')),
        trackChart(rows),
        h('div', { class: 'tbl-wrap' }, h('table', null,
          h('thead', null, h('tr', null, h('th', null, 'Créneau'), h('th', { class: 'r' }, 'Hausse annoncée'), h('th', { class: 'r' }, 'Résultat'),
            h('th', { class: 'r' }, 'Fourchette 80 %'), h('th', { class: 'r' }, 'Amplitude prévue / réelle'))),
          h('tbody', { id: 'hist-body' }, shown.map(tr)))),
        h('div', { class: 'row-tools' }, h('button', { class: 'btn', type: 'button', onclick: () => exportCsv(history) }, 'Exporter en CSV')),
        rows.length > shown.length ? h('button', { class: 'btn more', type: 'button', onclick: (e) => {
          document.getElementById('hist-body').append(...rows.slice(15).map(tr)); e.target.remove();
        } }, `Afficher les ${rows.length - shown.length} autres`) : null);
    }
    return h('section', { id: 'suivi' },
      h('div', { class: 'sec-head' }, h('h2', null, 'Suivi des prévisions publiées'),
        h('span', { class: 'sub' }, latest.is_demo ? 'démonstration' : 'prévisions archivées avant le créneau')),
      body);
  }

  /* ------------------------------------------------------------------ méthode */
  function method(latest) {
    return h('section', { id: 'methode' },
      h('div', { class: 'sec-head' }, h('h2', null, 'Méthode')),
      h('div', { class: 'prose' },
        h('p', null, 'Le pipeline télécharge les barres de l’ES (1 heure et 5 minutes), le VIX et sa structure par terme, le dollar, les taux, le Nasdaq, le calendrier économique et la chaîne d’options du S&P 500. Il construit des variables qui n’utilisent que des données antérieures au créneau, entraîne les modèles et publie ces pages. Rien n’est calculé dans votre navigateur, sauf le contrôle de budget et le recalage sur le prix saisi.'),
        h('h3', null, 'Ce que le modèle prédit'),
        h('ul', null,
          h('li', null, 'L’amplitude haut–bas du créneau : la partie la plus prévisible, comparée au VIX seul, à une volatilité lissée et à la moyenne historique.'),
          h('li', null, 'Une fourchette à 80 % du rendement, corrigée par prédiction conforme pour que la couverture reste proche de 80 %.'),
          h('li', null, 'La probabilité de hausse, recalibrée. Elle n’est publiée comme signal que si elle bat le hasard hors-échantillon ; sinon le site affiche le taux de base historique.')),
        h('h3', null, 'D’où viennent les données'),
        h('ul', null,
          h('li', null, 'Cours, VIX et calendrier : Yahoo Finance, avec repli sur CBOE et FRED pour le VIX, les taux et le dollar.'),
          h('li', null, 'Options : chaîne SPX de CBOE (différée de 15 minutes). Gamma, delta, vega, theta, rho, murs et flip sont calculés ici ; un instantané par jour s’accumule pour que l’historique d’options, payant ailleurs, se construise avec le temps.'),
          h('li', null, 'Flux : le carnet d’ordres et le vrai delta ne sont pas disponibles gratuitement. Le flux affiché est une estimation à partir du prix et du volume de chaque barre.')),
        h('h3', null, 'Limites à connaître'),
        h('ul', null,
          h('li', null, 'Les barres horaires de Yahoo Finance ne remontent qu’à 730 jours et celles de 5 minutes qu’à 60 jours ; le cache allonge l’historique au fil du temps.'),
          h('li', null, 'Le contrat continu ES=F change d’échéance chaque trimestre : le saut de prix est corrigé par une heuristique, à surveiller autour des roulements.'),
          h('li', null, 'Les créneaux sont fixés à l’heure de Paris. Environ quatre semaines par an, les changements d’heure décalent d’une heure l’ouverture de Wall Street par rapport au créneau 14h–16h.'),
          h('li', null, 'Les expositions gamma reposent sur une hypothèse de positionnement (teneurs de marché long calls, short puts) qu’aucune donnée publique ne confirme.'),
          h('li', null, 'Les dates d’emploi et de chômage de l’historique sont reconstituées par règle ; les publications à venir viennent de Yahoo.')),
        h('div', { class: 'disclaimer' }, latest.disclaimer)));
  }

  /* ------------------------------------------------------------------ état de la page (saisies du visiteur) */
  const state = { px: null, win: 'ALL', gex: 'net', data: null };
  const usd = (x, d = 0) => (x == null ? '–' : num(x, d) + NBSP + '$');
  const usdS = (x, d = 0) => (x == null ? '–' : signed(x, d) + NBSP + '$');

  /* Prix saisi par le visiteur : la fourchette, la cible et les niveaux de risque se décalent. */
  function view(w) {
    if (state.px == null || !Number.isFinite(state.px)) return w;
    const px = state.px, d = px - w.price_ref, p = w.plan;
    const plan = p ? { ...p, entry: px, template: {
      long: { stop: px - p.stop_pts, tp: px + p.tp_pts }, short: { stop: px + p.stop_pts, tp: px - p.tp_pts } } } : p;
    return { ...w, price_ref: px, low80: w.low80 + d, high80: w.high80 + d, median_target: w.median_target + d, plan };
  }

  /* Info-bulle et réticule communs aux courbes. */
  function lineChart(pts, o = {}) {
    const W = 600, H = o.h || 150;
    const vs = pts.map((p) => p.v).filter((v) => v != null);
    if (vs.length < 2) return h('p', { class: 'muted' }, 'Pas assez de points pour tracer la courbe.');
    let lo = Math.min(...vs), hi = Math.max(...vs);
    if (o.zero) { lo = Math.min(lo, 0); hi = Math.max(hi, 0); }
    const span = hi - lo || 1; lo -= span * 0.06; hi += span * 0.06;
    const X = (i) => (i / (pts.length - 1)) * W, Y = (v) => H - ((v - lo) / (hi - lo)) * H;
    const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: 'none', role: 'img', 'aria-label': o.label || 'Courbe' });
    svg.style.height = H + 'px';
    if (o.zero) svg.append(s('line', { x1: 0, x2: W, y1: Y(0), y2: Y(0), stroke: 'var(--muted)', 'stroke-width': 1, 'stroke-dasharray': '4 4', 'vector-effect': 'non-scaling-stroke' }));
    const line = pts.map((p, i) => (p.v == null ? null : `${X(i).toFixed(1)},${Y(p.v).toFixed(1)}`)).filter(Boolean).join(' ');
    svg.append(s('polyline', { points: line, fill: 'none', stroke: o.color || 'var(--up)', 'stroke-width': 2, 'vector-effect': 'non-scaling-stroke', 'stroke-linejoin': 'round' }));
    const cross = h('div', { class: 'xhair' }), tip = h('div', { class: 'tip' });
    const box = h('div', { class: 'chart-box hov', tabindex: 0 }, svg, cross, tip);
    const show = (clientX) => {
      const r = box.getBoundingClientRect();
      const i = Math.max(0, Math.min(pts.length - 1, Math.round(((clientX - r.left) / r.width) * (pts.length - 1))));
      const p = pts[i], xp = (i / (pts.length - 1)) * 100;
      cross.style.left = xp + '%'; cross.style.opacity = 1;
      tip.textContent = `${o.tfmt ? o.tfmt(p.t) : p.t} · ${o.fmt ? o.fmt(p.v) : num(p.v, 1)}`;
      tip.style.opacity = 1; tip.style.left = Math.min(Math.max(xp, 12), 88) + '%';
    };
    const hide = () => { cross.style.opacity = 0; tip.style.opacity = 0; };
    box.addEventListener('mousemove', (e) => show(e.clientX));
    box.addEventListener('touchmove', (e) => show(e.touches[0].clientX), { passive: true });
    box.addEventListener('mouseleave', hide);
    box.addEventListener('keydown', (e) => { if (e.key === 'Escape') hide(); });
    return h('div', null, box, h('div', { class: 'ax-lab' },
      h('span', null, o.tfmt ? o.tfmt(pts[0].t) : pts[0].t),
      h('span', null, o.range ? o.range(Math.min(...vs), Math.max(...vs)) : `${num(Math.min(...vs), 1)} → ${num(Math.max(...vs), 1)}`),
      h('span', null, o.tfmt ? o.tfmt(pts[pts.length - 1].t) : pts[pts.length - 1].t)));
  }

  /* ------------------------------------------------------------------ commandes + bandeau de marché */
  function controls(latest) {
    const ref = latest.ref || {};
    const input = h('input', { type: 'number', step: '0.25', inputmode: 'decimal', id: 'px-in', 'aria-label': "Prix de l'ES à l'ouverture du créneau",
      placeholder: num(latest.price_ref, 2).replace(/\s/g, ''), value: state.px ?? '' });
    const apply = () => { const v = parseFloat(String(input.value).replace(',', '.')); state.px = Number.isFinite(v) && v > 100 ? v : null; rerender(); };
    input.addEventListener('change', apply);
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') apply(); });
    const seg = (id, label) => h('button', { type: 'button', class: 'seg' + (state.win === id ? ' on' : ''), 'aria-pressed': state.win === id,
      onclick: () => { state.win = id; rerender(); } }, label);
    const gap = ref.gap_pts;
    const refTxt = ref.source ? `${ref.source}${ref.age_min != null && ref.age_min > 1 ? `, il y a ${dur(ref.age_min * 60000)}` : ''}` : 'dernière clôture';
    return h('div', { class: 'controls' },
      h('div', { class: 'ctl' },
        h('label', { for: 'px-in' }, "Prix de l'ES à l'ouverture"),
        h('div', { class: 'ctl-row' }, input,
          h('button', { type: 'button', class: 'btn', onclick: () => { state.px = null; rerender(); } }, 'Réinitialiser')),
        h('small', null, state.px != null
          ? `Fourchette, cible et niveaux de stop recalculés autour de ${num(state.px, 2)}.`
          : `Référence actuelle ${num(latest.price_ref, 2)} (${refTxt}${gap && Math.abs(gap) >= 0.5 ? `, ${signed(gap, 1)} pts depuis la dernière barre 1 h` : ''}). Saisissez le prix réel pour recaler.`)),
      h('div', { class: 'ctl' }, h('span', { class: 'lab' }, 'Créneau'),
        h('div', { class: 'segs', role: 'group', 'aria-label': 'Créneau affiché' },
          seg('ALL', 'Les deux'), seg('EU', 'Europe 08h-10h'), seg('US', 'États-Unis 14h-16h'))));
  }

  function strip(latest, market) {
    const o = market.options, t = market.term, tier = latest.model_tier;
    const nextEv = (market.events || []).find((e) => new Date(e.time).getTime() > Date.now() && e.impact === 'high')
      || (market.events || []).find((e) => new Date(e.time).getTime() > Date.now());
    const tile = (lab, val, sub, cls) => h('div', { class: 'tile ' + (cls || '') }, h('span', { class: 'lab' }, lab), h('b', null, val), h('small', null, sub));
    const w0 = latest.windows[0]?.context || {};
    return h('div', { class: 'strip', role: 'list' },
      tile('ES (référence)', num(latest.price_ref, 2), latest.ref ? latest.ref.source : ''),
      tile('VIX', num(w0.vix, 1), t?.shape || 'veille'),
      o ? tile('Gamma des options', `${signed(o.gex_bn, 1)} Md$`, o.gex_bn >= 0 ? 'positif : mouvements amortis' : 'négatif : mouvements amplifiés', o.gex_bn >= 0 ? 'pos' : 'neg') : tile('Gamma des options', '–', 'source indisponible'),
      nextEv ? tile('Prochaine publication', h('span', { class: 'until', 'data-t': nextEv.time }, `dans ${dur(new Date(nextEv.time).getTime() - Date.now())}`), nextEv.name) : tile('Prochaine publication', '–', 'aucune à 7 jours'),
      tile('Modèle', `Niveau ${tier?.active ?? '–'}`, tier?.name || ''));
  }

  /* ------------------------------------------------------------------ plan de trade et risque */
  function tradeSection(latest, perf) {
    const R = latest.risk || {};
    const br = perf.backtest_risk || {};
    const cards = latest.windows.filter((w) => state.win === 'ALL' || w.id === state.win).map((w0) => {
      const w = view(w0), p = w.plan;
      if (!p) return null;
      const go = p.action === 'TRADE';
      const row = (side, label) => {
        const t = p.template[side], isL = side === 'long';
        return h('tr', { class: go && p.side === side ? 'hl' : '' },
          h('td', null, label), h('td', { class: 'r num' }, num(p.entry, 2)),
          h('td', { class: 'r num' }, `${num(t.stop, 2)}`, h('small', null, ` ${isL ? '−' : '+'}${num(p.stop_pts, 2)} pts · ${usd(-p.risk_usd)}`)),
          h('td', { class: 'r num' }, `${num(t.tp, 2)}`, h('small', null, ` ${isL ? '+' : '−'}${num(p.tp_pts, 2)} pts · ${usdS(p.reward_usd)}`)));
      };
      return h('article', { class: 'plan' },
        h('div', { class: 'plan-head' },
          h('h3', null, `${w.id === 'EU' ? 'Europe' : 'États-Unis'} · ${w.label}`),
          h('span', { class: 'badge ' + (go ? 'go' : 'no') }, go ? (p.side === 'long' ? '▲ Achat possible' : '▼ Vente possible') : 'Pas de position')),
        h('p', { class: 'plan-reason' }, p.reason),
        h('div', { class: 'tbl-wrap' }, h('table', null,
          h('thead', null, h('tr', null, h('th', null, '1 contrat'), h('th', { class: 'r' }, 'Entrée'), h('th', { class: 'r' }, 'Stop loss'), h('th', { class: 'r' }, 'Objectif 2 pour 1'))),
          h('tbody', null, row('long', 'Achat'), row('short', 'Vente')))),
        p.passage ? h('p', { class: 'plan-note' }, `Simulation du créneau : ${pct(p.passage.p_tp, 0)} de chances de toucher l’objectif avant le stop, ${pct(p.passage.p_sl, 0)} de toucher le stop d’abord, ${pct(p.passage.p_time, 0)} qu’aucun ne soit touché. Espérance nette estimée : ${signed(p.passage.ev_pts, 2)} pt par transaction (${usdS(p.passage.ev_usd)})${p.passage.drift_used ? ', en tenant compte du biais de direction validé' : ' ; sans direction validée, elle est négative de l’ordre des coûts, ce qui est normal'}.`) : null,
        h('p', { class: 'plan-note' }, `Si le stop est touché : ${usd(p.risk_usd + p.cost_usd)} (stop ${usd(p.risk_usd)} + coûts ${usd(p.cost_usd)}). Si l’objectif est touché : ${usd(p.reward_usd - p.cost_usd)} net de coûts.`),
        h('p', { class: 'plan-note' }, go ? "Gabarit calculé à partir de l'amplitude attendue, plafonné à votre perte maximale par transaction. Posez stop et objectif au moment de l'entrée."
          : "Gabarit pour mémoire : tant que la direction n'a pas prouvé son avantage, il ne s'agit pas d'une recommandation de trade."),
        breakeven(p, br));
    });

    // suivi du budget du jour (calcul local, rien n'est envoyé)
    const inLoss = h('input', { type: 'number', min: '0', step: '10', value: '0', id: 'in-loss', 'aria-label': 'Perte déjà réalisée aujourd’hui, en dollars' });
    const inN = h('input', { type: 'number', min: '0', max: String(R.max_contracts_day ?? 2), step: '1', value: '0', id: 'in-n', 'aria-label': 'Transactions déjà prises aujourd’hui' });
    const inStop = h('input', { type: 'number', min: '0.25', step: '0.25', value: String(latest.windows[0]?.plan?.stop_pts ?? 8), id: 'in-stop', 'aria-label': 'Stop prévu en points' });
    const out = h('div', { class: 'budget-out', role: 'status', 'aria-live': 'polite' });
    const pv = R.point_value ?? 50, cost = R.cost_pts ?? 0.75, cap = R.max_daily_loss_usd ?? 1000, perTrade = R.max_loss_trade_usd ?? 500, maxN = R.max_contracts_day ?? 2;
    const calc = () => {
      const loss = Math.max(0, parseFloat(inLoss.value) || 0), n = Math.max(0, parseInt(inN.value, 10) || 0), stop = Math.max(0, parseFloat(inStop.value) || 0);
      const b = Lib.budgetStatus({ maxDayLoss: cap, lossToday: loss, maxTradeLoss: perTrade, pointValue: pv, costPts: cost, stopPts: stop });
      const left = b.left, allowed = b.perTrade, maxStop = b.maxStop, risk = b.stopLoss;
      const blocked = n >= maxN || b.exhausted, tooBig = b.tooBig;
      out.replaceChildren(
        h('div', { class: 'stats' },
          stat('Budget restant aujourd’hui', usd(left)),
          stat('Risque maximal de la prochaine transaction', usd(allowed)),
          stat('Stop maximal autorisé', `${num(maxStop, 2)} pts`),
          stat(`Risque de votre stop (${num(stop, 2)} pts + coûts)`, usd(risk), tooBig)),
        h('p', { class: 'verdict ' + (blocked || tooBig ? 'ko' : 'ok') },
          blocked ? (left <= 0 ? 'Limite de perte quotidienne atteinte : plus de transaction aujourd’hui.' : `Déjà ${n} transaction${n > 1 ? 's' : ''} : maximum de ${maxN} par jour atteint.`)
            : tooBig ? `Stop trop large : il dépasse votre budget (${usd(allowed)}). Réduisez-le à ${num(maxStop, 2)} pts ou moins.`
              : 'Dans vos limites : 1 contrat, stop et objectif posés à l’entrée.'));
    };
    [inLoss, inN, inStop].forEach((i) => i.addEventListener('input', calc));
    calc();
    const budget = h('div', { class: 'budget' },
      h('div', { class: 'card-title' }, 'Contrôle de votre budget du jour'),
      h('p', { class: 'card-sub' }, 'Calcul local dans votre navigateur ; rien n’est enregistré ni envoyé.'),
      h('div', { class: 'inputs' },
        h('label', null, 'Perte réalisée aujourd’hui ($)', inLoss), h('label', null, 'Transactions déjà prises', inN), h('label', null, 'Stop prévu (points)', inStop)),
      out);

    return h('section', { id: 'plan' },
      h('div', { class: 'sec-head' }, h('h2', null, 'Plan de trade et risque'),
        h('span', { class: 'sub' }, `${R.max_contracts_window ?? 1} contrat par créneau · ${maxN} par jour · 2 pour 1 · perte maximale ${usd(cap)} par jour`)),
      h('p', { class: 'lead', style: { marginBottom: '22px' } },
        'Les règles de risque sont celles que vous avez fixées. Un plan d’achat ou de vente n’apparaît que si la direction a prouvé son avantage hors-échantillon ; sinon, seul le gabarit de stop et d’objectif est donné.'),
      h('div', { class: 'plans' }, cards),
      budget,
      riskBacktest(br));
  }

  function breakeven(p, br) {
    const be = p.breakeven_win_rate, pure = 1 / 3, win = br && br.win_rate;
    const scale = 0.6, X = (v) => Math.min(100, (v / scale) * 100);
    return h('div', { class: 'be' },
      h('div', { class: 'be-title' }, 'Taux de réussite nécessaire pour ne pas perdre'),
      h('div', { class: 'be-bar', role: 'img', 'aria-label': `Seuil de rentabilité ${pct(be, 1)}${win != null ? `, réussite simulée ${pct(win, 1)}` : ''}` },
        h('i', { class: 'be-fill', style: { width: X(be) + '%' } }),
        h('i', { class: 'be-mk pure', style: { left: X(pure) + '%' }, title: '33,3 % : 2 pour 1 sans aucun coût' }),
        win != null ? h('i', { class: 'be-mk sim', style: { left: X(win) + '%' }, title: `Réussite simulée ${pct(win, 1)}` }) : null),
      h('div', { class: 'be-key' },
        h('span', null, h('b', null, pct(be, 1)), ' seuil avec coûts'),
        h('span', null, '33,3 % sans coûts'),
        win != null ? h('span', { class: win >= be ? 'ok' : 'ko' }, `${pct(win, 1)} réussite simulée`) : null));
  }

  function riskBacktest(br) {
    if (!br || !br.n_trades) return h('div', { class: 'risk-bt' }, h('div', { class: 'card-title' }, 'Simulation de la règle 2 pour 1'), h('p', { class: 'muted' }, 'Aucun créneau au-dessus du seuil de signal : rien à simuler.'));
    const pts = (br.equity || []).map((e) => ({ t: e.t, v: e.usd }));
    return h('div', { class: 'risk-bt' },
      h('div', { class: 'card-title' }, 'Simulation de la règle 2 pour 1, barre par barre'),
      h('p', { class: 'card-sub' }, `Rejouée sur les créneaux hors-échantillon avec vos limites (1 contrat, 2 par jour, perte maximale 1 000 $ par jour) et ${num(br.config?.cost_pts ?? 0, 2)} pt de coûts. Si le stop et l’objectif tombent dans la même barre, le stop est supposé touché en premier.`),
      lineChart(pts, { zero: true, color: br.total_usd >= 0 ? 'var(--up)' : 'var(--down)', fmt: (v) => usdS(v), tfmt: (t) => fDate.format(new Date(t)),
        label: `Gain cumulé simulé, ${usdS(br.total_usd)}`, range: (a, b) => `plus bas ${usdS(a)} · plus haut ${usdS(b)}` }),
      h('div', { class: 'stats' },
        stat('Transactions', num(br.n_trades)), stat('Taux de réussite', pct(br.win_rate)), stat('Seuil de rentabilité', pct(br.breakeven_win_rate)),
        stat('Gain moyen par transaction', signed(br.mean_net_pts, 2) + ' pt', br.mean_net_pts < 0), stat('Pire jour', usdS(br.worst_day_usd), br.worst_day_usd < -(br.config?.max_daily_loss_usd ?? 1000)),
        stat('Statistique t', num(br.t_stat, 2))),
      h('p', { class: 'notice' }, br.t_stat < -2
        ? `Cette règle perd de façon significative sur la période (t = ${num(br.t_stat, 2)}) : sans avantage directionnel, un 2 pour 1 gagne environ une fois sur trois avant coûts et perd après. C’est pourquoi le site n’émet un plan que lorsque la direction est validée.`
        : Math.abs(br.t_stat) < 2 ? `Résultat non significatif (t = ${num(br.t_stat, 2)}) : à ne pas distinguer du hasard.` : `Résultat significatif (t = ${num(br.t_stat, 2)}) : à confirmer en démo avant tout usage.`));
  }

  /* ------------------------------------------------------------------ marché : options, VIX, calendrier */
  function gexChart(o) {
    const prof = (o.profile || []).slice().sort((a, b) => a.strike - b.strike);
    if (prof.length < 3) return h('p', { class: 'muted' }, 'Profil par strike indisponible.');
    const W = 960, H = 300, L = 50, R = 10, T = 22, B = 30, bin = prof[1].strike - prof[0].strike;
    const net = state.gex === 'net';
    const maxAbs = Math.max(0.01, ...prof.flatMap((p) => (net ? [Math.abs(p.net)] : [Math.abs(p.call_gex), Math.abs(p.put_gex)])));
    const x0 = prof[0].strike - bin, x1 = prof[prof.length - 1].strike + bin;
    const X = (v) => L + ((v - x0) / (x1 - x0)) * (W - L - R), Y = (v) => T + (1 - (v + maxAbs) / (2 * maxAbs)) * (H - T - B);
    const bw = ((W - L - R) / (prof.length + 2)) * 0.72;
    const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', class: 'gex',
      'aria-label': `Exposition gamma par strike du SPX, régime ${o.gex_bn >= 0 ? 'positif' : 'négatif'}, total ${signed(o.gex_bn, 1)} milliards de dollars par 1 %` });
    [-maxAbs, 0, maxAbs].forEach((g) => {
      svg.append(s('line', { x1: L, x2: W - R, y1: Y(g), y2: Y(g), stroke: g === 0 ? 'var(--muted)' : 'var(--grid)', 'stroke-width': 1 }));
      svg.append(s('text', { x: L - 6, y: Y(g) + 4, 'text-anchor': 'end', class: 'svg-t' }, signed(g, g === 0 ? 0 : 1)));
    });
    const readout = h('div', { class: 'gex-read', 'aria-live': 'polite' }, 'Survolez une barre pour lire le détail du strike.');
    const basis = o.basis || 0;
    prof.forEach((p) => {
      const cx = X(p.strike);
      const bars = net ? [[p.net, p.net >= 0 ? 'var(--up)' : 'var(--down)', cx - bw / 2, bw]]
        : [[p.call_gex, 'var(--up)', cx - bw / 2 - 0.5, bw / 2], [p.put_gex, 'var(--down)', cx + 0.5, bw / 2]];
      bars.forEach(([v, col, bx, bwid]) => svg.append(s('rect', { x: bx, y: Math.min(Y(0), Y(v)), width: bwid, height: Math.max(1, Math.abs(Y(v) - Y(0))), fill: col, 'fill-opacity': 0.85, rx: 1.5 })));
      const hit = s('rect', { x: cx - (W - L - R) / (prof.length + 2) / 2, y: T - 4, width: (W - L - R) / (prof.length + 2), height: H - T - B + 8, fill: 'transparent', class: 'hit', tabindex: 0,
        'aria-label': `Strike ${num(p.strike, 0)}: net ${signed(p.net, 2)} milliards de dollars` });
      const say = () => { readout.textContent = `SPX ${num(p.strike, 0)} (ES ≈ ${num(p.strike + basis, 0)}) · calls ${signed(p.call_gex, 2)} · puts ${signed(p.put_gex, 2)} · net ${signed(p.net, 2)} Md$ par 1 % · intérêt ouvert ${num(p.oi_call, 0)} calls / ${num(p.oi_put, 0)} puts`; };
      hit.addEventListener('mouseenter', say); hit.addEventListener('focus', say);
      svg.append(hit);
    });
    const every = Math.ceil(prof.length / 9);
    prof.forEach((p, i) => { if (i % every === 0) svg.append(s('text', { x: X(p.strike), y: H - 10, 'text-anchor': 'middle', class: 'svg-t' }, num(p.strike, 0))); });
    const marks = [['spot', 'Spot', o.spot, 'var(--ink)', '0'], ['flip', 'Flip γ', o.flip, 'var(--ink-2)', '2 3'], ['cw', 'Mur calls', o.call_wall, 'var(--up)', '5 3'], ['pw', 'Mur puts', o.put_wall, 'var(--down)', '5 3']]
      .filter((m) => m[2] != null && m[2] >= x0 && m[2] <= x1).sort((a, b) => a[2] - b[2]);
    marks.forEach(([k, lab, v, col, dash]) => {
      const x = X(v);
      svg.append(s('line', { x1: x, x2: x, y1: T - 8, y2: H - B, stroke: col, 'stroke-width': 1.6, 'stroke-dasharray': dash }));
    });
    const legend = h('ul', { class: 'mk-leg' }, marks.map(([k, lab, v, col, dash]) => h('li', null,
      h('i', { style: { borderTopColor: col, borderTopStyle: dash === '0' ? 'solid' : 'dashed' } }),
      `${lab} ${num(v, 0)}`, h('small', null, ` (ES ${num(v + basis, 0)})`))));
    const seg = (id, label) => h('button', { type: 'button', class: 'seg' + (state.gex === id ? ' on' : ''), 'aria-pressed': state.gex === id, onclick: () => { state.gex = id; rerender(); } }, label);
    return h('div', null,
      h('div', { class: 'chart-tools' }, h('div', { class: 'segs', role: 'group', 'aria-label': 'Mode du graphique' }, seg('net', 'Net'), seg('split', 'Calls et puts')),
        h('span', { class: 'muted small' }, 'Md$ par mouvement de 1 % · axe en points du SPX (ES ≈ SPX + ' + num(basis, 0) + ')')),
      legend, h('div', { class: 'chart-box' }, svg), readout);
  }

  function greeksTable(o) {
    const g = o.greeks || {};
    const rows = [
      ['Delta', `${signed(g.delta_bn, 0)} Md$`, 'exposition directionnelle (notionnel)'],
      ['Gamma', `${signed(g.gamma_bn_per_1pct, 1)} Md$`, 'variation du delta pour 1 % de mouvement'],
      ['Vega', `${signed(g.vega_musd_per_volpt, 0)} M$`, 'pour 1 point de volatilité implicite'],
      ['Theta', `${signed(g.theta_musd_per_day, 0)} M$`, 'par jour (érosion du temps)'],
      ['Rho', `${signed(g.rho_musd_per_pct, 0)} M$`, 'pour 1 point de taux'],
    ];
    const k = o.check || {};
    const note = h('p', { class: 'card-sub', style: { marginTop: '10px' } },
      `Source : ${o.source || 'CBOE'}. Grecques : ${o.greeks_source || 'Black-Scholes'}.` +
      (k.gex_gap_pct != null ? ` Contrôle indépendant (${k.method}) : ${k.verdict}, écart sur l’exposition gamma ${num(k.gex_gap_pct, 1)} %` +
        (k.gamma_median_gap_pct != null ? `, écart médian du gamma ${num(k.gamma_median_gap_pct, 1)} %` : '') + '.' : ''));
    return h('div', null, h('div', { class: 'tbl-wrap' }, h('table', null,
      h('thead', null, h('tr', null, h('th', null, 'Grecque'), h('th', { class: 'r' }, 'Exposition agrégée'), h('th', null, 'Lecture'))),
      h('tbody', null, rows.map(([a, b, c]) => h('tr', null, h('td', null, a), h('td', { class: 'r num' }, b), h('td', { class: 'muted' }, c)))))), note);
  }

  function termCurve(t) {
    const pts = t.points || [];
    if (pts.length < 2) return h('p', { class: 'muted' }, 'Structure par terme indisponible.');
    const W = 420, H = 190, L = 30, R = 30, T = 30, B = 40;
    const vs = pts.map((p) => p.value), lo = Math.min(...vs) - 1, hi = Math.max(...vs) + 1;
    const X = (i) => L + (i / (pts.length - 1)) * (W - L - R), Y = (v) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
    const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', class: 'term', 'aria-label': `Structure par terme du VIX : ${pts.map((p) => `${p.label} ${num(p.value, 1)}`).join(', ')}` });
    svg.append(s('polyline', { points: pts.map((p, i) => `${X(i)},${Y(p.value)}`).join(' '), fill: 'none', stroke: 'var(--up)', 'stroke-width': 2.5, 'stroke-linejoin': 'round' }));
    pts.forEach((p, i) => {
      svg.append(s('circle', { cx: X(i), cy: Y(p.value), r: 5, fill: 'var(--up)', stroke: 'var(--surface)', 'stroke-width': 2 }, s('title', null, `${p.label} : ${num(p.value, 2)}`)));
      svg.append(s('text', { x: X(i), y: Y(p.value) - 12, 'text-anchor': 'middle', class: 'svg-t strong' }, num(p.value, 1)));
      svg.append(s('text', { x: X(i), y: H - 16, 'text-anchor': 'middle', class: 'svg-t' }, p.label.replace('VIX ', '')));
    });
    return h('div', { class: 'chart-box' }, svg);
  }

  function marketSection(m, latest) {
    const o = m.options, t = m.term;
    const left = o ? h('div', null,
      h('div', { class: 'card-title' }, 'Options sur le S&P 500 : où se logent les couvertures ?'),
      h('p', { class: 'card-sub' }, `Chaîne SPX du ${whenShort(o.asof)}. ${o.regime}. Convention : ${o.convention}. L’intérêt ouvert ne dit pas qui est acheteur : lecture de contexte, pas une mesure.`),
      h('div', { class: 'stats' },
        stat('Gamma net', `${signed(o.gex_bn, 1)} Md$`, o.gex_bn < 0), stat('Flip gamma (ES)', o.flip_es != null ? num(o.flip_es, 0) : '–'),
        stat('Mur de calls (ES)', o.call_wall_es != null ? num(o.call_wall_es, 0) : '–'), stat('Mur de puts (ES)', o.put_wall_es != null ? num(o.put_wall_es, 0) : '–'),
        stat('Volatilité ATM 30 j', pct(o.atm_iv, 1)), stat('Skew 25 delta', o.skew25 != null ? signed(o.skew25 * 100, 1) + ' pt' : '–'),
        stat('Put / call (intérêt ouvert)', num(o.pcr_oi, 2)), stat('Part des échéances du jour', pct(o.odte_share_oi, 0))),
      gexChart(o),
      h('div', { class: 'card-title', style: { marginTop: '26px' } }, 'Grecques agrégées'), greeksTable(o))
      : h('div', null, h('div', { class: 'card-title' }, 'Options sur le S&P 500'), h('div', { class: 'empty' }, 'Chaîne d’options indisponible pour ce calcul (source CBOE injoignable). Le modèle continue sans ces variables ; voir « Santé des données ».'));
    const right = h('div', null,
      h('div', { class: 'card-title' }, 'Volatilité implicite : structure par terme'),
      t ? h('div', null,
        h('p', { class: 'card-sub' }, `Clôture du ${t.asof}. ${t.shape ? 'Forme : ' + t.shape + '.' : ''} Une courbe inversée (court terme au-dessus du long terme) signale du stress.`),
        termCurve(t),
        h('div', { class: 'stats' }, stat('VVIX', t.vvix != null ? num(t.vvix, 1) : '–'), stat('SKEW', t.skew != null ? num(t.skew, 0) : '–'),
          stat('Pente 3 mois / 1 mois', t.slope_3m_1m != null ? signed(t.slope_3m_1m * 100, 1) + ' %' : '–', t.slope_3m_1m != null && t.slope_3m_1m < 0)),
        h('div', { class: 'card-title', style: { marginTop: '22px' } }, 'VIX sur 90 jours'),
        lineChart((t.history || []).map((r) => ({ t: r.d, v: r.vix })), { color: 'var(--down)', fmt: (v) => num(v, 1), tfmt: (d) => fDate.format(new Date(d)), label: 'VIX sur 90 jours', h: 120 }))
        : h('div', { class: 'empty' }, 'Séries de volatilité à terme indisponibles pour ce calcul.'));
    const evs = (m.events || []).filter((e) => new Date(e.time).getTime() > Date.now() - 3600000);
    const cal = h('div', null,
      h('div', { class: 'card-title' }, 'Calendrier : publications des 7 prochains jours'),
      h('p', { class: 'card-sub' }, 'Heure de Paris. Les publications à fort impact qui tombent dans un créneau sont signalées ; celles de 14h30 (8h30 à New York) tombent dans le créneau américain.'),
      evs.length ? h('ul', { class: 'cal' }, evs.map((e) => h('li', null,
        h('span', { class: 'cal-t num' }, whenShort(e.time)),
        h('span', { class: 'dot ' + e.impact, title: `impact ${e.impact === 'high' ? 'fort' : 'moyen'}` }),
        h('span', { class: 'cal-n' }, e.name),
        e.window ? h('span', { class: 'chip' }, `créneau ${e.window === 'EU' ? '08h-10h' : '14h-16h'}`) : null,
        h('span', { class: 'cal-s muted' }, e.source))))
        : h('div', { class: 'empty' }, 'Aucune publication à impact moyen ou fort dans les 7 prochains jours.'));
    return h('section', { id: 'marche' },
      h('div', { class: 'sec-head' }, h('h2', null, 'Le marché autour des créneaux'), h('span', { class: 'sub' }, 'options, volatilité implicite, publications')),
      left,
      h('div', { class: 'cols two', style: { marginTop: '44px' } }, right, cal));
  }

  /* ------------------------------------------------------------------ santé des données + relais des modèles */
  function dataSection(m, perf) {
    const labels = { ok: 'à jour', degraded: 'dégradé', missing: 'absent' };
    const health = (m.health || []).length ? h('ul', { class: 'health' }, m.health.map((i) => h('li', null,
      h('span', { class: 'pill ' + i.status }, labels[i.status] || i.status),
      h('div', null, h('b', null, i.label), h('small', null, [i.detail, i.rows != null ? `${num(i.rows)} lignes` : null, i.asof ? `jusqu’au ${i.asof}` : null, i.fallback ? `repli : ${i.fallback}` : null].filter(Boolean).join(' · ')))))) : h('p', { class: 'muted' }, 'Aucun journal de santé disponible.');
    const fs = (perf.feature_status || []).map((g) => {
      const need = g.needed, pctv = need ? Math.min(1, g.rows / need) : 1;
      return h('li', null, h('div', { class: 'fs-head' }, h('b', null, g.group), h('span', { class: 'muted' }, `${g.n_active}/${g.n_features} variables actives`)),
        need ? h('div', { class: 'prog', role: 'img', 'aria-label': `${g.rows} créneaux sur ${need} requis` }, h('i', { style: { width: pctv * 100 + '%' } })) : null,
        need && g.n_active === 0 ? h('small', { class: 'muted' }, `${num(g.rows)} créneaux renseignés sur ${num(need)} requis : s’activent d’elles-mêmes à mesure que l’historique se construit.`) : null);
    });
    const T = perf.tiers || {};
    const stepper = h('ol', { class: 'steps' }, (T.table || []).map((r) => h('li', { class: (r.active ? 'active ' : '') + (r.eligible ? 'elig' : '') },
      h('span', { class: 'dotn' }, r.tier), h('div', null, h('b', null, r.name), h('small', null, r.min_windows ? `dès ${num(r.min_windows)} créneaux` : 'toujours disponible'),
        h('small', { class: 'muted' }, r.desc)))));
    const tierRows = (T.table || []).map((r) => h('tr', { class: r.active ? 'hl' : '' },
      h('td', null, `${r.tier} · ${r.name}`, r.active ? h('span', { class: 'chip', style: { marginLeft: '8px' } }, 'en service') : null),
      h('td', { class: 'r num' }, r.eligible ? num(r.n_features) : '–'), h('td', { class: 'r num' }, r.brier != null ? num(r.brier, 4) : '–'),
      h('td', { class: 'r num' }, r.auc != null ? num(r.auc, 3) : '–'), h('td', { class: 'r num' }, r.mae_range_bp != null ? num(r.mae_range_bp, 1) + ' bp' : '–'),
      h('td', { class: 'r num' }, r.coverage != null ? num(r.coverage, 2) : '–')));
    const nextPct = T.next_min_windows ? Math.min(1, T.n_windows / T.next_min_windows) : 1;
    const hist = (T.history || []).length ? h('ul', { class: 'thist' }, T.history.slice().reverse().map((x) => h('li', null, h('span', { class: 'num' }, fDate.format(new Date(x.at))), ` niveau ${x.from ?? '–'} → ${x.to} : ${x.reason}`))) : null;
    return h('section', { id: 'donnees' },
      h('div', { class: 'sec-head' }, h('h2', null, 'Santé des données et relais des modèles'), h('span', { class: 'sub' }, `${num(T.n_windows ?? perf.n_samples)} créneaux d’historique`)),
      h('div', { class: 'cols two' },
        h('div', null, h('div', { class: 'card-title' }, 'État des sources'), h('p', { class: 'card-sub' }, 'Chaque source optionnelle a un repli ; une panne ne bloque jamais la publication.'), health),
        h('div', null, h('div', { class: 'card-title' }, 'Variables : activation progressive'), h('p', { class: 'card-sub' }, 'Les variables d’options et de 5 minutes n’entrent dans les modèles qu’une fois assez remplies.'), h('ul', { class: 'fsl' }, fs))),
      h('div', { style: { marginTop: '40px' } },
        h('div', { class: 'card-title' }, 'Trois modèles qui se relaient'),
        h('p', { class: 'card-sub', style: { maxWidth: '78ch' } }, `Un niveau supérieur ne prend la main que s’il a assez de créneaux et s’il fait mieux, avec marge, que le niveau en place sur la validation hors-échantillon. ${T.why ? 'Décision actuelle : ' + T.why + '.' : ''}`),
        stepper,
        T.next_tier ? h('div', { class: 'next' }, h('div', { class: 'prog big', role: 'img', 'aria-label': `${T.n_windows} créneaux sur ${T.next_min_windows}` }, h('i', { style: { width: nextPct * 100 + '%' } })),
          h('small', { class: 'muted' }, `Niveau ${T.next_tier} : ${num(T.n_windows)} / ${num(T.next_min_windows)} créneaux${T.eta_trading_days ? `, soit environ ${num(T.eta_trading_days, 0)} jours de bourse` : ''}.`)) : h('p', { class: 'notice' }, 'Niveau maximal éligible.'),
        h('div', { class: 'tbl-wrap', style: { marginTop: '18px' } }, h('table', null,
          h('thead', null, h('tr', null, h('th', null, 'Niveau'), h('th', { class: 'r' }, 'Variables'), h('th', { class: 'r' }, 'Brier'), h('th', { class: 'r' }, 'AUC'), h('th', { class: 'r' }, 'Erreur d’amplitude'), h('th', { class: 'r' }, 'Couverture'))),
          h('tbody', null, tierRows))),
        hist));
  }

  function improvement(perf) {
    const en = perf.engines || {}, ex = perf.excursion || {}, ps = perf.passage || {}, bre = perf.backtest_risk_ev || {};
    const rows = (en.table || []).map((r) => h('tr', { class: r.active ? 'hl' : '' },
      h('td', null, ENGINE_LABEL[r.engine] || r.engine), h('td', { class: 'r num' }, num(r.mae_bp, 1)),
      h('td', null, r.active ? 'en service' : (r.blocks_better_than_active ? `meilleur sur ${r.blocks_better_than_active}/${r.n_blocks} blocs, pas assez pour le remplacer` : 'challenger'))));
    if (en.vix_benchmark_bp != null) rows.push(h('tr', null, h('td', null, 'VIX brut (référence du critère)'), h('td', { class: 'r num' }, num(en.vix_benchmark_bp, 1)), h('td', { class: 'muted' }, 'sans apprentissage')));
    if (en.vix1d_benchmark_bp != null) rows.push(h('tr', null, h('td', null, 'VIX1D brut (information)'), h('td', { class: 'r num' }, num(en.vix1d_benchmark_bp, 1)), h('td', { class: 'muted' }, 'sans apprentissage')));
    const cov = ex.coverage || {};
    const touch = (ps.reliability || []).map((r) => h('tr', null,
      h('td', null, `${num(r.k, 1)} × la volatilité attendue`), h('td', { class: 'r num' }, pct(r.predicted, 0)), h('td', { class: 'r num' }, pct(r.observed, 0))));
    const hist = (en.history || []).slice().reverse().map((x) => h('li', null, `${fDate.format(new Date(x.at))} : ${x.reason}`));
    return h('section', { id: 'amelioration' },
      h('div', { class: 'sec-head' }, h('h2', null, 'Amélioration continue'), h('span', { class: 'sub' }, 'méthodes en concurrence, jamais de recul')),
      h('p', { class: 'lead', style: { marginBottom: '22px' } },
        'À chaque calcul, plusieurs méthodes sont comparées sur des créneaux jamais vus. Une nouvelle méthode ne remplace celle en service que si elle fait au moins 1 % mieux et gagne sur la majorité des blocs de test. Quand l’historique grandit, les variables rares (options, barres de 5 minutes) s’activent d’elles-mêmes, et restent écartées tant qu’elles n’apportent rien.'),
      h('div', { class: 'cols two' },
        h('div', null, h('div', { class: 'card-title' }, 'Amplitude : méthodes en concurrence'),
          h('p', { class: 'card-sub' }, 'Erreur moyenne sur l’amplitude, en points de base (plus bas = mieux).'),
          h('div', { class: 'tbl-wrap' }, h('table', null, h('thead', null, h('tr', null, h('th', null, 'Méthode'), h('th', { class: 'r' }, 'Erreur'), h('th', null, 'État'))), h('tbody', null, rows))),
          en.guard ? h('p', { class: 'card-sub', style: { marginTop: '10px' } }, 'Contrôle sur les prévisions publiées : ' + en.guard.message) : null,
          hist.length ? h('ul', { class: 'cal' }, hist) : null),
        h('div', null, h('div', { class: 'card-title' }, 'Hausse et baisse maximales'),
          h('p', { class: 'card-sub' }, `Méthode publiée : ${ex.use_model ? 'modèle' : 'référence historique'} (${ex.why || ''}). Les couvertures doivent être proches de 50 % et 80 %.`),
          h('div', { class: 'stats' }, stat('Hausse ≤ médiane', pct(cov.up_50, 0)), stat('Hausse ≤ prudent', pct(cov.up_80, 0)), stat('Baisse ≤ médiane', pct(cov.dn_50, 0)), stat('Baisse ≤ prudent', pct(cov.dn_80, 0))),
          ex.skill ? h('p', { class: 'card-sub', style: { marginTop: '10px' } }, `Gain de la perte de précision par rapport aux quantiles historiques : ${signed(ex.skill.all * 100, 1)} %.`) : null)),
      h('div', { class: 'cols two', style: { marginTop: '36px' } },
        h('div', null, h('div', { class: 'card-title' }, 'Probabilité de toucher un niveau'),
          h('p', { class: 'card-sub' }, `Prévue par le modèle contre observée sur ${num(ps.n || 0)} créneaux. Coefficient de volatilité appliqué : ${num(ps.sigma_scale ?? 1, 2)}${ps.applied ? '' : ' (échantillon trop petit, non appliqué)'}.`),
          h('div', { class: 'tbl-wrap' }, h('table', null, h('thead', null, h('tr', null, h('th', null, 'Niveau'), h('th', { class: 'r' }, 'Prévu'), h('th', { class: 'r' }, 'Observé'))), h('tbody', null, touch)))),
        h('div', null, h('div', { class: 'card-title' }, 'Règle avec filtre d’espérance'),
          h('p', { class: 'card-sub' }, 'Rejeu hypothétique : on ne prend le trade que si l’espérance simulée est positive. Ce n’est pas une preuve : plus on essaie de règles, plus l’une paraît bonne.'),
          bre.n_trades ? h('div', { class: 'stats' }, stat('Transactions', num(bre.n_trades)), stat('Réussite', pct(bre.win_rate, 1)), stat('Gain net moyen', signed(bre.mean_net_pts, 2) + ' pt', bre.mean_net_pts < 0), stat('Statistique t', num(bre.t_stat, 2)))
            : h('p', { class: 'muted' }, bre.note || 'Aucune transaction simulée.'),
          bre.n_trades && Math.abs(bre.t_stat) < 2 ? h('p', { class: 'notice' }, 'Non significatif (t inférieur à 2 en valeur absolue) : ce résultat ne se distingue pas du hasard.') : null)));
  }

  function exportCsv(history) {
    const rows = history.rows || [];
    const cols = ['t0', 'window', 'tier', 'action', 'price_ref', 'p_up', 'q10', 'q50', 'q90', 'range', 'realized_ret', 'realized_up', 'realized_range', 'in_band'];
    const csv = [cols.join(';'), ...rows.map((r) => cols.map((c) => (r[c] == null ? '' : String(r[c]).replace('.', ','))).join(';'))].join('\n');
    const a = h('a', { href: URL.createObjectURL(new Blob(['﻿' + csv], { type: 'text/csv;charset=utf-8' })), download: 'previsions-es.csv' });
    document.body.append(a); a.click(); a.remove();
  }

  /* ------------------------------------------------------------------ page */
  /* Une section qui échoue (fichier incomplet, champ absent) affiche un message au lieu de casser toute la page. */
  function safe(id, title, fn, deps) {
    const missing = (deps || []).filter(([, obj]) => !obj).map(([name]) => name);
    if (missing.length) {
      return h('section', { id }, h('div', { class: 'sec-head' }, h('h2', null, title)),
        h('div', { class: 'section-error', role: 'status' }, `Cette section a besoin de ${missing.join(' et ')}, absent ou illisible. Relancez le calcul (python -m esf run) ou le workflow GitHub.`));
    }
    try { return fn(); } catch (e) {
      return h('section', { id }, h('div', { class: 'sec-head' }, h('h2', null, title)),
        h('div', { class: 'section-error', role: 'status' }, `Cette section n’a pas pu s’afficher (${e.message}). Les données du calcul sont peut-être incomplètes : relancez le calcul.`));
    }
  }

  /* Ajoute une infobulle (clavier et souris) sur la première occurrence de chaque terme du glossaire, par bloc de texte. */
  function placeTips(root) {
    root.querySelectorAll('abbr.gl').forEach((a) => {
      const place = () => a.classList.toggle('edge', a.getBoundingClientRect().left > innerWidth * 0.5);
      a.addEventListener('mouseenter', place); a.addEventListener('focus', place);
    });
  }

  function annotate(root) {
    root.querySelectorAll('.card-sub, .lead, .gates li, .notice, .plan-note, .reliab-msg, .verdict, th, .stat span, .card-title').forEach((el) => {
      if (el.querySelector('abbr') || el.children.length > 2) return;
      [...el.childNodes].forEach((node) => {
        if (node.nodeType !== 3 || node.textContent.length < 4) return;
        const parts = Lib.glossarize(node.textContent);
        if (parts.length === 1 && !parts[0].term) return;
        node.replaceWith(...parts.map((p) => (p.term
          ? h('abbr', { class: 'gl', tabindex: '0', 'data-tip': p.tip, title: p.tip }, p.term)
          : document.createTextNode(p.text))));
      });
    });
  }

  function directionSection(d) {
    if (!d) {
      return h('section', { id: 'direction' }, h('div', { class: 'sec-head' }, h('h2', null, 'Direction : plus haut ou plus bas ?')),
        h('div', { class: 'section-error', role: 'status' }, 'direction.json est absent : le prochain calcul le publiera. Direction : « Pas de signal ».'));
    }
    return window.ESFDirection.build(h, d, { Lib });
  }

  function render(data) {
    state.data = data;
    const { latest, performance, history } = data;
    const market = data.market || {};
    const app = document.getElementById('app');
    app.replaceChildren(
      h('div', { class: 'hero' },
        h('h1', null, 'Où l’ES peut aller sur les deux prochaines fenêtres'),
        h('div', { class: 'meta' },
          h('span', null, `Calculé ${ago(latest.generated_at)}`),
          h('span', null, `Données jusqu’à ${whenShort(latest.data_through)}`),
          h('span', null, latest.model_tier ? latest.model_tier.label : `Modèle ${latest.model_version}`)),
        banners(latest),
        strip(latest, market),
        controls(latest)),
      forecasts(latest),
      h('hr', { class: 'rule' }),
      safe('plan', 'Plan de trade', () => tradeSection(latest, performance), [['performance.json', performance]]),
      h('hr', { class: 'rule' }),
      safe('marche', 'Le marché autour des créneaux', () => marketSection(market, latest)),
      h('hr', { class: 'rule' }),
      safe('fiabilite', 'Peut-on s’y fier ?', () => reliability(performance), [['performance.json', performance]]),
      h('hr', { class: 'rule' }),
      safe('amelioration', 'Amélioration continue', () => improvement(performance), [['performance.json', performance]]),
      h('hr', { class: 'rule' }),
      safe('direction', 'Direction', () => directionSection(data.direction), []),
      h('hr', { class: 'rule' }),
      safe('suivi', 'Suivi des prévisions publiées', () => tracking(history, latest)),
      h('hr', { class: 'rule' }),
      safe('donnees', 'Données', () => dataSection(market, performance || {}), []),
      h('hr', { class: 'rule' }),
      method(latest),
      h('footer', null, h('div', { class: 'wrap', style: { padding: 0 } },
        h('span', null, `Source : ${latest.source === 'synthetic' ? 'données synthétiques' : latest.source}`),
        h('span', null, `Modèle ${latest.model_version}`),
        h('span', null, 'Page statique : les chiffres viennent de fichiers JSON publiés par le pipeline'))));
    document.title = `${latest.is_demo ? '[DÉMO] ' : ''}ES · Fenêtres de marché`;
    annotate(app);
    placeTips(app);
    const probs = Object.values(data.problems || {});
    if (probs.length) app.prepend(h('div', { class: 'banner banner-warn', role: 'alert' }, h('div', null, h('b', null, 'Certaines données sont inutilisables : '), probs.join(' · '), '. Les autres sections restent affichées.')));
  }

  /* Redessine avec les mêmes données (saisie du prix, filtre de créneau) en gardant la position de lecture. */
  function rerender() {
    if (!state.data) return;
    const y = window.scrollY;
    render(state.data);
    window.scrollTo(0, y);
    const f = document.getElementById('px-in');
    if (f && state.px != null && document.activeElement === document.body) f.blur();
  }

  function tickCountdowns() {
    document.querySelectorAll('.chip[data-start]').forEach((c) => {
      const cd = countdown({ start: c.dataset.start, end: c.dataset.end });
      c.textContent = cd.text;
      c.classList.toggle('live', cd.live);
    });
    document.querySelectorAll('.until[data-t]').forEach((c) => {
      const ms = new Date(c.dataset.t).getTime() - Date.now();
      c.textContent = ms > 0 ? `dans ${dur(ms)}` : 'maintenant';
    });
  }

  /* ------------------------------------------------------------------ thème */
  function initTheme() {
    const root = document.documentElement;
    try { const t = localStorage.getItem('esf-theme'); if (t) root.dataset.theme = t; } catch (e) { /* stockage indisponible */ }
    document.getElementById('theme').addEventListener('click', () => {
      const dark = root.dataset.theme ? root.dataset.theme === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches;
      root.dataset.theme = dark ? 'light' : 'dark';
      try { localStorage.setItem('esf-theme', root.dataset.theme); } catch (e) { /* ignoré */ }
    });
  }

  async function start() {
    initTheme();
    try {
      render(await loadAll());
    } catch (err) {
      document.getElementById('app').replaceChildren(
        h('div', { class: 'banner banner-crit', role: 'alert', style: { marginTop: '40px' } },
          h('div', null, h('b', null, 'Impossible de charger les prévisions. '),
            `${err.message}. Générez les fichiers avec « python -m esf demo » ou « python -m esf run », puis servez le dossier site/ (python -m http.server -d site).`)));
      return;
    }
    setInterval(tickCountdowns, 30000);
    setInterval(async () => { if (document.activeElement && document.activeElement.closest && document.activeElement.closest('.dir-form')) return; try { render(await loadAll()); } catch (e) { /* on garde l'affichage actuel */ } }, REFRESH_MS);
  }
  start();
})();
