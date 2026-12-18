// Tests Node sans dépendance : node tests/js/test_lib.js
const assert = require('assert');
const L = require('../../site/assets/lib.js');
let n = 0;
const t = (name, fn) => { fn(); n++; console.log('ok  ' + name); };

t('glossarize annote un terme une seule fois', () => {
  const parts = L.glossarize('La fourchette est large, la fourchette change.');
  assert.strictEqual(parts.filter((p) => p.term).length, 1);
  assert.strictEqual(parts.map((p) => p.text || p.term).join(''), 'La fourchette est large, la fourchette change.');
});
t('glossarize ignore la casse et les mots partiels', () => {
  assert.strictEqual(L.glossarize('AUC moyen').find((p) => p.term).term, 'AUC');
  assert.strictEqual(L.glossarize('Amplitude du créneau').find((p) => p.term).term, 'Amplitude');
  assert.ok(!L.glossarize('un gammaxyz').some((p) => p.term));
  assert.ok(!L.glossarize('stoppé').some((p) => p.term));
});
t('glossarize : expression longue prioritaire et texte inchangé', () => {
  const txt = 'Règle 2 pour 1 avec stop serré.';
  const parts = L.glossarize(txt);
  assert.deepStrictEqual(parts.filter((p) => p.term).map((p) => p.term), ['2 pour 1', 'stop']);
  assert.strictEqual(parts.map((p) => p.text || p.term).join(''), txt);
});
t('glossarize : entrées vides ou non texte', () => {
  assert.deepStrictEqual(L.glossarize(''), [{ text: '' }]);
  assert.deepStrictEqual(L.glossarize(null), [{ text: '' }]);
  assert.deepStrictEqual(L.glossarize(12), [{ text: '12' }]);
});
t('chaque terme du glossaire a une explication non vide', () => {
  for (const [k, v] of L.GLOSSARY) assert.ok(k && v.length > 20, k);
  for (const k of ['amplitude', 'fourchette', 'AUC', 'Brier', '2 pour 1']) assert.ok(L.GLOSSARY.some(([a]) => a === k), k);
});
t('checkFile : fichier valide, absent, mauvaise version', () => {
  assert.strictEqual(L.checkFile('latest', { schema_version: 2, windows: [] }, { required: ['windows'] }), null);
  assert.match(L.checkFile('latest', null), /illisible/);
  assert.match(L.checkFile('latest', []), /illisible/);
  assert.match(L.checkFile('latest', { schema_version: 1 }), /version 1/);
  assert.match(L.checkFile('latest', { schema_version: 2 }, { required: ['windows'] }), /windows/);
  assert.strictEqual(L.checkFile('x', { schema: 2 }), null);     // ancien nom du champ
});
t('budgetStatus : plafond de stop et dépassement', () => {
  const b = L.budgetStatus({ maxDayLoss: 1000, lossToday: 0, maxTradeLoss: 500, pointValue: 50, costPts: 0.75, stopPts: 5 });
  assert.strictEqual(b.perTrade, 500);
  assert.ok(Math.abs(b.maxStop - 9.25) < 1e-9);
  assert.ok(!b.tooBig);
  assert.ok(L.budgetStatus({ maxDayLoss: 1000, lossToday: 0, maxTradeLoss: 500, pointValue: 50, costPts: 0.75, stopPts: 12 }).tooBig);
  const e = L.budgetStatus({ maxDayLoss: 1000, lossToday: 1000, pointValue: 50, stopPts: 3 });
  assert.ok(e.exhausted && e.maxStop === 0);
});
t('bandPosition', () => {
  assert.strictEqual(L.bandPosition(3, -10, 10), 'dans');
  assert.strictEqual(L.bandPosition(11, -10, 10), 'au-dessus');
  assert.strictEqual(L.bandPosition(-11, -10, 10), 'au-dessous');
  assert.strictEqual(L.bandPosition(null, -10, 10), null);
});
t('tradeResult : même formule que le Python (coût 0,75 pt, 50 $ le point)', () => {
  const r = L.tradeResult({ side: 'buy', entry: 6000, exit: 6003, contracts: 1 });
  assert.strictEqual(r.netPts, 2.25); assert.strictEqual(r.netUsd, 112.5); assert.strictEqual(r.success, true);
  const s = L.tradeResult({ side: 'sell', entry: 6000, exit: 6000.5, contracts: 1 });
  assert.strictEqual(s.netPts, -1.25); assert.strictEqual(s.success, false);
  assert.strictEqual(L.tradeResult({ side: 'buy', entry: 'x', exit: 1 }), null);
});
t('checkRules signale créneau, jour et perte', () => {
  const m = L.checkRules([{ date: 'd', window: 'EU', contracts: 1, netUsd: -700 }, { date: 'd', window: 'EU', contracts: 1, netUsd: -400 },
    { date: 'd', window: 'US', contracts: 1, netUsd: 0 }]).join(' | ');
  assert.ok(m.includes('par créneau') && m.includes('par jour') && m.includes('limite'));
});
t('toCsv protège virgules et guillemets', () => {
  assert.strictEqual(L.toCsv(['a', 'b'], [{ a: 'x,y', b: 'dit "ok"' }]), 'a,b\n"x,y","dit ""ok"""\n');
});
console.log(`\n${n} tests réussis`);
