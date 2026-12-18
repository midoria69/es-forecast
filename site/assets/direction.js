/* Section « Direction » : quatre modèles, vote, bilan, statistiques, saisie du prix de référence et des trades.
   Aucune dépendance externe. Reçoit les données de direction.json ; les saisies de l'utilisateur sont gardées
   dans le navigateur (localStorage) et exportées en CSV, à déposer dans le dépôt GitHub (dossier data/). */
(function () {
  'use strict';
  const Lib = window.ESFLib;
  const KEY_REF = 'esf-dir-refs', KEY_TR = 'esf-dir-trades';
  const MODEL_IDS = ['m1', 'm2', 'm3', 'm4'];
  const draft = { ref: {}, tr: {} };      // brouillons : conservés quand la page se redessine

  const store = {
    get(k) { try { return JSON.parse(localStorage.getItem(k) || '[]'); } catch (e) { return []; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); return true; } catch (e) { return false; } },
  };
  const fr = (x, d = 0) => (x == null || Number.isNaN(x) ? '–' : Number(x).toLocaleString('fr-FR', { minimumFractionDigits: d, maximumFractionDigits: d }));
  const pct = (p) => (p == null ? '–' : fr(p * 100, 1) + ' %');

  function build(h, d, ctx) {
    const wrap = h('section', { id: 'direction', class: 'dir' });
    wrap.append(h('div', { class: 'sec-head' }, h('h2', null, 'Direction : plus haut ou plus bas ?'),
      h('span', { class: 'sub' }, 'Quatre modèles, testés sur des créneaux jamais vus. Tant qu’ils ne battent pas le hasard, le verdict est « Pas de signal ».')));
    wrap.append(h('div', { class: 'banner banner-crit dir-warn', role: 'note' },
      h('div', null, h('b', null, 'Information et éducation uniquement. '),
        'Ce n’est pas un conseil en investissement. Les prévisions peuvent être fausses : un taux de réussite passé n’est jamais une garantie.')));
    if (d.error) {
      wrap.append(h('div', { class: 'section-error', role: 'alert' }, `Le calcul de direction a échoué : ${d.error}. Les autres sections ne sont pas touchées ; relancez le calcul.`));
      return wrap;
    }
    if (d.is_demo) wrap.append(h('div', { class: 'banner banner-demo', role: 'note' }, h('div', null, h('b', null, 'Données de démonstration : '), 'ces chiffres ne décrivent pas le marché réel.')));
    for (const m of (d.status.messages || [])) wrap.append(h('div', { class: 'banner banner-stale', role: 'status' }, h('div', null, m)));

    wrap.append(todayBlock(h, d), recordBlock(h, d), statsBlock(h, d), inputsBlock(h, d, ctx));
    return wrap;
  }

  /* ------------------------------------------------------------------ créneaux du jour */
  function todayBlock(h, d) {
    const grid = h('div', { class: 'cols two' });
    for (const w of d.today) {
      const v = w.vote;
      const nosig = v.decision == null;
      const rows = MODEL_IDS.map((k) => {
        const m = w.models[k];
        const p = m.p_up;
        const state = p == null ? m.status : (m.retained ? 'retenu' : (k === 'm4' ? 'référence' : 'non retenu'));
        return h('tr', null,
          h('td', null, h('b', null, d.model_names[k])),
          h('td', { class: 'num r' }, p == null ? '–' : pct(p),
            p == null ? null : h('div', { class: 'pbar', role: 'img', 'aria-label': `probabilité de hausse ${pct(p)}` }, h('i', { style: { width: `${Math.round(p * 100)}%` } }))),
          h('td', null, m.decision == null ? '–' : (m.decision ? '↑ hausse' : '↓ baisse')),
          h('td', { class: m.retained ? 'dir-ok' : 'dir-no' }, state, m.reason ? h('small', null, m.reason) : null));
      });
      grid.append(h('div', { class: 'card dir-card' },
        h('div', { class: 'card-title' }, `Créneau ${w.label}`),
        h('div', { class: 'card-sub' }, `Prix de référence ${fr(w.ref_price, 2)} (${w.ref_source}). Sortie à ${w.exit_hour_paris}h00 (Paris).`),
        h('div', { class: 'dir-verdict' + (nosig ? ' none' : ''), role: 'status' },
          h('b', null, nosig ? 'Pas de signal' : (v.decision ? '↑ Signal haussier' : '↓ Signal baissier')),
          h('span', null, v.reason)),
        h('div', { class: 'tbl-wrap' }, h('table', null,
          h('thead', null, h('tr', null, h('th', null, 'Modèle'), h('th', { class: 'r' }, 'P(hausse)'), h('th', null, 'Décision'), h('th', null, 'Statut'))),
          h('tbody', null, rows)))));
    }
    const note = h('p', { class: 'card-sub' }, d.reference_doc,
      ' Un modèle est « retenu » seulement s’il franchit tous les critères hors-échantillon (tableau plus bas). Les quatre probabilités restent affichées même sans signal.');
    return h('div', null, grid, note);
  }

  /* ------------------------------------------------------------------ bilan jour par jour */
  function mark(v) { return v === 'succès' ? '✓' : v === 'échec' ? '✗' : v === 'exclu' ? '=' : '–'; }
  function recordBlock(h, d) {
    const arch = d.record.rows.filter((r) => r.exit_price != null);
    const recon = d.record.reconstructed || [];
    const src = arch.length ? d.record.source : (recon.length ? d.record.reconstructed_source : null);
    const rows = arch.length ? arch : recon;
    const head = h('div', { class: 'sec-head' }, h('h3', null, 'Bilan jour par jour'),
      h('span', { class: 'sub' }, src ? `Source : ${src}.` : 'Aucun créneau jugé pour le moment.'));
    if (!rows.length) return h('div', { class: 'dir-block' }, head, h('p', { class: 'card-sub' }, 'Dès qu’un créneau archivé est terminé, son résultat apparaît ici, réussi ou raté.'));
    const trs = rows.slice(0, 40).map((r) => h('tr', null,
      h('td', null, r.date), h('td', null, r.window),
      h('td', { class: 'num r' }, fr(r.ref_price, 2), ' → ', fr(r.exit_price, 2)),
      h('td', null, r.result),
      ...MODEL_IDS.map((k) => { const v = r['v_' + k]; return h('td', { class: 'dir-v ' + (v === 'succès' ? 'dir-ok' : v === 'échec' ? 'dir-no' : ''), title: v || '' }, r['p_' + k] == null ? '–' : `${fr(r['p_' + k] * 100, 0)} % ${mark(v)}`); }),
      h('td', { class: 'dir-v ' + (r.v_vote === 'succès' ? 'dir-ok' : r.v_vote === 'échec' ? 'dir-no' : '') }, r.v_vote ? `${r.vote || ''} ${mark(r.v_vote)}` : '–')));
    return h('div', { class: 'dir-block' }, head,
      h('div', { class: 'tbl-wrap' }, h('table', null,
        h('thead', null, h('tr', null, h('th', null, 'Date'), h('th', null, 'Créneau'), h('th', { class: 'r' }, 'Référence → sortie'), h('th', null, 'Résultat'),
          ...MODEL_IDS.map((k) => h('th', null, d.model_names[k].split(' ')[0] + ' ' + k.slice(1))), h('th', null, 'Vote'))),
        h('tbody', null, trs))),
      h('p', { class: 'card-sub' }, '✓ réussi · ✗ raté · = égalité (exclue) · – ne vote pas ou pas de signal. Un résultat raté reste affiché.'));
  }

  /* ------------------------------------------------------------------ statistiques */
  function statsBlock(h, d) {
    const trs = [];
    for (const k of MODEL_IDS) {
      const s = d.stats[k];
      const passed = (s.criteria || []).filter((c) => c.passed).length, total = (s.criteria || []).length;
      const calib = (s.calibration || []).map((c) => `${fr(c.p_mean * 100, 0)} % → ${fr(c.freq_up * 100, 0)} %`).join(' · ');
      trs.push(h('tr', null,
        h('td', null, h('b', null, d.model_names[k])),
        h('td', { class: 'num r' }, s.n),
        h('td', { class: 'num r' }, s.hit_rate == null ? '–' : pct(s.hit_rate)),
        h('td', { class: 'num r' }, s.auc == null ? '–' : `${fr(s.auc, 3)} [${fr(s.auc_ci_low, 2)} ; ${fr(s.auc_ci_high, 2)}]`),
        h('td', { class: 'num r' }, s.brier == null ? '–' : `${fr(s.brier, 4)} (réf. ${fr(s.brier_ref, 4)})`),
        h('td', { class: 'num r' }, s.mean_net_pts == null ? '–' : `${fr(s.mean_net_pts, 2)} pt (t = ${fr(s.t_net, 1)})`),
        h('td', { class: s.retained ? 'dir-ok' : 'dir-no' }, s.retained ? 'Retenu' : 'Non retenu', h('small', null, `${passed}/${total} critères · ${s.reason}`))));
      trs.push(h('tr', { class: 'dir-sub' }, h('td', { colspan: '7' },
        h('details', null, h('summary', null, 'Détail des critères et calibration'),
          s.criteria && s.criteria.length ? h('ul', { class: 'gates' }, s.criteria.map((c) => h('li', null,
            h('span', { class: 'ico ' + (c.passed ? 'ok' : 'ko') }, c.passed ? '✓' : '✗'),
            h('div', null, c.label, h('small', { class: 'dir-small' }, ` valeur ${fr(c.value, 3)} · seuil ${fr(c.threshold, 3)}`))))) : h('p', { class: 'card-sub' }, s.reason),
          calib ? h('p', { class: 'card-sub' }, `Calibration (annoncé → observé) : ${calib}`) : null))));
    }
    const ev = d.status.evidence || {};
    return h('div', { class: 'dir-block' },
      h('div', { class: 'sec-head' }, h('h3', null, 'Statistiques par modèle'),
        h('span', { class: 'sub' }, `${d.status.n_history} créneaux d’historique (${d.status.n_ties_excluded} égalités exclues) · preuves : ${ev.n_history_oos || 0} hors-échantillon + ${ev.n_live || 0} archivés avant leur déroulement.`)),
      h('div', { class: 'tbl-wrap' }, h('table', { class: 'dir-stats' },
        h('thead', null, h('tr', null, h('th', null, 'Modèle'), h('th', { class: 'r' }, 'Créneaux'), h('th', { class: 'r' }, 'Taux de réussite'), h('th', { class: 'r' }, 'AUC [IC 95 %]'),
          h('th', { class: 'r' }, 'Brier'), h('th', { class: 'r' }, 'Gain net moyen'), h('th', null, 'Critères'))),
        h('tbody', null, trs))),
      h('p', { class: 'card-sub' }, `Critères fixés avant les tests : AUC > ${d.config.gate_auc}, borne basse de l’IC > ${d.config.gate_auc_ci_low}, calibration à ${fr(d.config.gate_ece * 100, 0)} points près, Brier meilleur que le modèle 4, gain net positif avec t > ${d.config.gate_t} sur au moins ${d.config.min_windows} créneaux. `,
        d.status.note_m4, ' Quatre modèles et six critères font beaucoup de comparaisons : un critère franchi une seule fois peut être dû au hasard.'),
      d.status.retrain ? h('p', { class: 'card-sub' }, `Apprentissage : ${d.status.retrain}.`) : null);
  }

  /* ------------------------------------------------------------------ saisies et journal de trades */
  function download(name, text) {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob(['﻿' + text], { type: 'text/csv;charset=utf-8' }));
    a.download = name; document.body.append(a); a.click(); a.remove();
  }

  function field(h, label, input) { return h('label', { class: 'dir-f' }, h('span', null, label), input); }

  function inputsBlock(h, d, ctx) {
    const today = new Date().toLocaleDateString('sv-SE', { timeZone: 'Europe/Paris' });
    const root = h('div', { class: 'dir-block dir-form' });
    const cfg = { costPts: d.config.cost_pts, pointValue: d.config.point_value };
    const rules = { maxWindow: d.config.max_contracts_window, maxDay: d.config.max_contracts_day, maxLossDay: d.config.max_loss_day_usd };
    const msg = h('p', { class: 'dir-msg', role: 'status' });

    const mk = (kind, name, type, ph, opts) => {
      const el = opts ? h('select', { name }, opts.map(([v, t]) => h('option', { value: v }, t))) : h('input', { name, type, placeholder: ph || '', step: type === 'number' ? 'any' : null });
      const dv = draft[kind][name];
      el.value = dv != null ? dv : (name === 'date' ? today : (name === 'contracts' ? '1' : el.value));
      el.addEventListener('input', () => { draft[kind][name] = el.value; });
      return el;
    };
    const val = (form, n) => form.querySelector(`[name=${n}]`).value.trim();

    /* --- prix de référence */
    const fRef = h('form', { class: 'dir-grid' },
      field(h, 'Date', mk('ref', 'date', 'date')), field(h, 'Créneau', mk('ref', 'window', null, null, [['EU', '08h-10h'], ['US', '14h-16h']])),
      field(h, 'Prix de référence (ES)', mk('ref', 'price', 'number', '6012.25')), h('button', { class: 'btn', type: 'submit' }, 'Ajouter le prix'));
    const refList = h('div', { class: 'dir-list' });
    fRef.addEventListener('submit', (e) => {
      e.preventDefault();
      const r = { date: val(fRef, 'date'), window: val(fRef, 'window'), price: val(fRef, 'price') };
      if (!r.date || !Number.isFinite(Number(r.price)) || Number(r.price) <= 0) { msg.textContent = 'Prix de référence invalide.'; return; }
      const all = store.get(KEY_REF).filter((x) => !(x.date === r.date && x.window === r.window)).concat([r]);
      msg.textContent = store.set(KEY_REF, all) ? 'Prix ajouté (stocké dans ce navigateur). Pensez à exporter.' : 'Stockage du navigateur indisponible : exportez tout de suite.';
      draft.ref.price = ''; fRef.querySelector('[name=price]').value = ''; drawRefs();
    });
    function drawRefs() {
      const all = store.get(KEY_REF);
      refList.replaceChildren(all.length ? h('ul', null, all.map((r, i) => h('li', null, `${r.date} · ${r.window === 'EU' ? '08h-10h' : '14h-16h'} · ${r.price} `,
        h('button', { class: 'btn btn-s', type: 'button', onclick: () => { store.set(KEY_REF, all.filter((_, j) => j !== i)); drawRefs(); } }, 'Retirer')))) : h('p', { class: 'card-sub' }, 'Aucun prix saisi.'));
    }

    /* --- trades */
    const fTr = h('form', { class: 'dir-grid' },
      field(h, 'Date', mk('tr', 'date', 'date')), field(h, 'Créneau', mk('tr', 'window', null, null, [['EU', '08h-10h'], ['US', '14h-16h']])),
      field(h, 'Sens', mk('tr', 'side', null, null, [['buy', 'Achat'], ['sell', 'Vente']])),
      field(h, 'Heure d’entrée', mk('tr', 'entry_time', 'time')), field(h, 'Prix d’entrée', mk('tr', 'entry_price', 'number')),
      field(h, 'Heure de sortie', mk('tr', 'exit_time', 'time')), field(h, 'Prix de sortie', mk('tr', 'exit_price', 'number')),
      field(h, 'Contrats (max 1 par créneau)', mk('tr', 'contracts', 'number')),
      field(h, 'Stop (facultatif)', mk('tr', 'stop', 'number')), field(h, 'Objectif (facultatif, 2 pour 1)', mk('tr', 'target', 'number')),
      h('button', { class: 'btn', type: 'submit' }, 'Ajouter le trade'));
    const preview = h('p', { class: 'dir-msg', role: 'status' });
    const calc = () => {
      const r = Lib.tradeResult({ side: val(fTr, 'side'), entry: val(fTr, 'entry_price'), exit: val(fTr, 'exit_price'), contracts: val(fTr, 'contracts') || 1 }, cfg);
      preview.textContent = r ? `Résultat : ${fr(r.grossPts, 2)} pt brut, ${fr(r.netPts, 2)} pt net de coûts (${fr(cfg.costPts, 2)} pt), ${fr(r.netUsd, 2)} $ · trade ${r.success ? 'réussi' : 'raté'}.` : '';
    };
    fTr.addEventListener('input', calc);
    const trList = h('div', { class: 'dir-list' });
    fTr.addEventListener('submit', (e) => {
      e.preventDefault();
      const t = {}; for (const n of ['date', 'window', 'side', 'entry_time', 'entry_price', 'exit_time', 'exit_price', 'contracts', 'stop', 'target']) t[n] = val(fTr, n);
      t.contracts = t.contracts || '1';
      const r = Lib.tradeResult({ side: t.side, entry: t.entry_price, exit: t.exit_price, contracts: t.contracts }, cfg);
      if (!t.date || !r) { msg.textContent = 'Trade incomplet : date, prix d’entrée, prix de sortie et contrats sont obligatoires.'; return; }
      const all = store.get(KEY_TR).concat([t]);
      store.set(KEY_TR, all);
      const warns = Lib.checkRules(all.map((x) => ({ date: x.date, window: x.window, contracts: x.contracts, netUsd: (Lib.tradeResult({ side: x.side, entry: x.entry_price, exit: x.exit_price, contracts: x.contracts }, cfg) || {}).netUsd })), rules);
      msg.textContent = warns.length ? 'Trade ajouté. Règles de risque dépassées : ' + warns.join(' ; ') : 'Trade ajouté (stocké dans ce navigateur). Pensez à exporter.';
      drawTr();
    });
    function drawTr() {
      const all = store.get(KEY_TR);
      trList.replaceChildren(all.length ? h('ul', null, all.map((t, i) => {
        const r = Lib.tradeResult({ side: t.side, entry: t.entry_price, exit: t.exit_price, contracts: t.contracts }, cfg);
        return h('li', null, `${t.date} · ${t.window === 'EU' ? '08h-10h' : '14h-16h'} · ${t.side === 'buy' ? 'achat' : 'vente'} ${t.entry_price} → ${t.exit_price} · ${r ? `${fr(r.netUsd, 2)} $ (${r.success ? 'réussi' : 'raté'})` : 'illisible'} `,
          h('button', { class: 'btn btn-s', type: 'button', onclick: () => { store.set(KEY_TR, all.filter((_, j) => j !== i)); drawTr(); } }, 'Retirer'));
      })) : h('p', { class: 'card-sub' }, 'Aucun trade saisi.'));
    }

    drawRefs(); drawTr(); calc();
    root.append(
      h('div', { class: 'sec-head' }, h('h3', null, 'Vos saisies'), h('span', { class: 'sub' }, 'Prix de référence et journal de trades : gardés dans ce navigateur, exportés en fichier CSV.')),
      h('div', { class: 'cols two' },
        h('div', { class: 'card' }, h('div', { class: 'card-title' }, 'Prix de référence du créneau'),
          h('div', { class: 'card-sub' }, 'Sans prix saisi, le calcul utilise la dernière cotation avant le créneau. Un prix saisi est marqué « saisi » dans le journal.'), fRef, refList,
          h('button', { class: 'btn', type: 'button', onclick: () => download('user_ref_prices.csv', Lib.toCsv(['date', 'window', 'price'], store.get(KEY_REF))) }, 'Exporter user_ref_prices.csv')),
        h('div', { class: 'card' }, h('div', { class: 'card-title' }, 'Journal de trades'),
          h('div', { class: 'card-sub' }, `1 contrat par créneau, 2 par jour, perte maximale ${fr(rules.maxLossDay, 0)} $ par jour. Coût ${fr(cfg.costPts, 2)} pt par aller-retour, 1 point = ${cfg.pointValue} $.`), fTr, preview, trList,
          h('button', { class: 'btn', type: 'button', onclick: () => download('user_trades.csv', Lib.toCsv(['date', 'window', 'side', 'entry_time', 'entry_price', 'exit_time', 'exit_price', 'contracts', 'stop', 'target'], store.get(KEY_TR))) }, 'Exporter user_trades.csv'))),
      msg,
      h('div', { class: 'card dir-how' }, h('div', { class: 'card-title' }, 'Comment vos saisies arrivent dans le calcul'),
        h('ol', null,
          h('li', null, 'Cliquez sur « Exporter » : un fichier CSV est téléchargé.'),
          h('li', null, 'Sur GitHub, ouvrez le dossier ', h('a', { href: `${d.repo_url}/tree/main/data`, target: '_blank', rel: 'noopener' }, 'data/'), ' du dépôt, puis « Add file » → « Upload files ». Gardez exactement le nom du fichier (il remplace l’ancien) et validez (« Commit changes »).'),
          h('li', null, 'Au prochain passage du calcul (ou après « Run workflow »), le prix saisi devient la référence du créneau et vos trades apparaissent ci-dessous.')),
        h('p', { class: 'card-sub' }, 'Le site est statique : il n’envoie rien tout seul. Vos saisies ne quittent pas votre navigateur tant que vous ne déposez pas le fichier.')),
      tradesResult(h, d));
    return root;
  }

  function tradesResult(h, d) {
    const t = d.trades || { rows: [], summary: { n: 0 }, warnings: [] };
    const box = h('div', { class: 'dir-block' }, h('div', { class: 'sec-head' }, h('h3', null, 'Vos trades (fichier du dépôt)'),
      h('span', { class: 'sub' }, 'La réussite d’un trade (gain net après coûts > 0) n’est pas la justesse d’un modèle : les deux sont comptés séparément.')));
    if (!t.rows.length) { box.append(h('p', { class: 'card-sub' }, 'Aucun trade dans data/user_trades.csv pour le moment.')); return box; }
    for (const w of t.warnings) box.append(h('div', { class: 'banner banner-stale', role: 'status' }, h('div', null, w)));
    box.append(h('p', { class: 'card-sub' }, `${t.summary.n} trades · réussis ${pct(t.summary.success_rate)} · gain net ${fr(t.summary.net_usd, 0)} $ · moyenne ${fr(t.summary.mean_net_pts, 2)} pt par trade.`),
      h('div', { class: 'tbl-wrap' }, h('table', null,
        h('thead', null, h('tr', null, ['Date', 'Créneau', 'Sens', 'Entrée', 'Sortie', 'Net (pt)', 'Net ($)', 'Trade'].map((c) => h('th', null, c)))),
        h('tbody', null, t.rows.slice().reverse().slice(0, 40).map((r) => h('tr', null, h('td', null, r.date), h('td', null, r.window), h('td', null, r.side),
          h('td', { class: 'num' }, fr(r.entry_price, 2)), h('td', { class: 'num' }, fr(r.exit_price, 2)), h('td', { class: 'num' }, fr(r.net_pts, 2)), h('td', { class: 'num' }, fr(r.net_usd, 0)),
          h('td', { class: r.success ? 'dir-ok' : 'dir-no' }, r.success ? '✓ réussi' : '✗ raté')))))));
    return box;
  }

  window.ESFDirection = { build, fr };
})();
