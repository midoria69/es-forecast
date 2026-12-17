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
console.log(`\n${n} tests réussis`);
