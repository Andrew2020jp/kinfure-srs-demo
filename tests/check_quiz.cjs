const assert = require('node:assert/strict');
const { app, items } = require('./demo.cjs');
const source = require('../sample/sample_source.json');

function problem({ w, ans, cloze, full }, choices) {
  const blanks = cloze.match(/\(_+\)/g) ?? [];
  if (!ans.trim() || blanks.length !== 1 || cloze.replace(blanks[0], ans) !== full) {
    return 'sentence mismatch';
  }
  for (const word of new Set([w, ans])) {
    const pattern = String.raw`(?<![\p{L}\p{N}])${RegExp.escape(word)}(?![\p{L}\p{N}])`;
    if (new RegExp(pattern, 'iu').test(cloze)) return 'visible answer';
  }
  const labels = choices.map(word => word.trim().toLowerCase());
  if (labels.length !== 4 || labels.includes('')) return 'expected four choices';
  if (new Set(labels).size !== 4) return 'duplicate choices';
  // The app marks answers by exact equality with the headword.
  if (!choices.includes(w)) return 'missing answer';
  return null;
}

assert.ok(items.length > 0, 'Empty demo deck');
assert.equal(items.length, source.length);
const originals = new Map(source.map(row => [row.book_order, row]));
assert.equal(new Set(items.map(item => item.n)).size, items.length, 'Duplicate card ID');
for (const item of items) {
  const original = originals.get(item.n);
  assert.equal(item.w, original.word);
  assert.equal(item.full, original.phrase);
}

// The app shuffles by word and date. Cover the full span of the browser tests.
let checked = 0;
for (let day = 6; day <= 13; day++) {
  const date = '2026-09-' + String(day).padStart(2, '0');
  app.setDay(date);
  for (const item of items) {
    const choices = app.choicesFor(item).map(option => option.w);
    const error = problem(item, choices);
    assert.equal(error, null, [date, item.w, error, choices.join(', ')].join(' | '));
    checked++;
  }
}
console.log(items.length + ' questions, ' + checked + ' option sets passed');

// Introduce one defect at a time, only in memory. Each must fail for its own reason.
const caught = new Map();
function reject(reason, item, choices) {
  assert.equal(problem(item, choices), reason, item.w + ' should flag ' + reason);
  caught.set(reason, (caught.get(reason) ?? 0) + 1);
}
for (const item of items) {
  const choices = app.choicesFor(item).map(option => option.w);
  const [a, b, c] = choices.filter(word => word !== item.w);
  const other = items.find(candidate => !choices.includes(candidate.w))?.w ?? 'none of these';
  const hint = 'Hint ' + item.w.toUpperCase() + '. ';
  reject('sentence mismatch', { ...item, ans: a }, choices);
  reject('visible answer', { ...item, cloze: hint + item.cloze, full: hint + item.full }, choices);
  reject('duplicate choices', item, [item.w, a, b, a]);
  reject('missing answer', item, [a, b, c, other]);
}
for (const [reason, count] of caught) console.log(reason + ' | ' + count + ' caught');
const total = [...caught.values()].reduce((sum, n) => sum + n, 0);
assert.equal(total, items.length * 4);
console.log(total + '/' + (items.length * 4) + ' damaged copies rejected');
