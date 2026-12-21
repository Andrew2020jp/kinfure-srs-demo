// Run the same scheduler and option generator as the demo, without a browser.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const deck = require('../sample/sample_deck.json');

process.env.TZ = 'Asia/Tokyo';
const html = fs.readFileSync(path.join(__dirname, '../template/_template.html'), 'utf8');
const start = html.indexOf('const DECK =');
const end = html.indexOf('/* ---------- 描画 ---------- */', start);
assert.ok(start >= 0 && end > start, 'Cannot find the study logic in the template');
const core = html.slice(start, end).replace('__BOOK_TOTAL__', String(deck.items.length));
const app = vm.runInNewContext(core + '\n({sm2, choicesFor, setDay(day) { TODAY = day; }})', {
  document: { getElementById: () => ({ textContent: JSON.stringify(deck) }) },
});

module.exports = { app, items: deck.items };

// check_schedules.py sends all histories in a single call to Node.
if (require.main === module) {
  const { startDate, histories } = JSON.parse(fs.readFileSync(0, 'utf8'));
  const results = histories.map(history => {
    let state;
    return history.map(grade => {
      app.setDay(state?.due ?? startDate);
      state = app.sm2(state, grade);
      return [state.ivl, state.due];
    });
  });
  process.stdout.write(JSON.stringify(results));
}
