// template/_template.html のロジックを隔離実行する回帰テスト。
// codex が見つけた4件の欠陥が修正済みであることを確認する。
// 由来: logs/app_review_20260906/reproduce_web.cjs (欠陥の存在を主張していたもの)
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const path = require('node:path');
process.env.TZ = 'Asia/Tokyo';

const root = path.resolve(__dirname, '..');
// テンプレートはブランド部分がプレースホルダのまま。JS を評価する前に埋める。
const html = fs.readFileSync(path.join(root, 'template/_template.html'), 'utf8')
  .replace(/__BOOK_TOTAL__/g, '1000')
  .replace(/__TITLE__|__BRAND__|__BADGE__/g, 'x');
const cut = (from, to) => {
  const a = html.indexOf(from), b = html.indexOf(to);
  assert.ok(a >= 0, `テンプレートに見つからない: ${from}`);
  assert.ok(b > a,  `テンプレートに見つからない: ${to}`);
  return html.slice(a, b);
};
const core = cut('const DECK =', '/* ---------- 描画 ---------- */');
const sync = cut('function todaysAnswers(){', 'function drawDone(m){');

const items = [{n:1,w:'one'},{n:2,w:'two'},{n:3,w:'three'}];
let timestamp = '2026-09-06T23:59:00+09:00';
class FakeDate extends Date {
  constructor(...args){ super(...(args.length ? args : [timestamp])); }
  static now(){ return new Date(timestamp).getTime(); }
}
const store = {};
const sandbox = {
  Date: FakeDate,
  document: {
    getElementById: () => ({ textContent: JSON.stringify({items, quota: 20}) }),
    querySelector: () => null,          // setBadge は要素が無ければ何もしない
    addEventListener: () => {},
  },
  localStorage: { getItem: k => (k in store ? store[k] : null), setItem: (k,v) => { store[k]=v; } },
  performance: { now: () => 0 },
  setInterval: () => 0,
  setTimeout: (fn) => { fn(); return 0; },   // 保存の debounce を即時実行にする
  clearTimeout: () => {},
  console,
  window: {},                          // connectDb はここから claude.use を探す
};
const context = vm.createContext(sandbox);
vm.runInContext(
  core +
  '\nlet Q=[],idx=0,session=[],practiceOnly=false,screen="start";' +
  '\nfunction render(){} function drawMain(){} function renderChrome(){}' +
  '\nfunction $(){ return null; }' +   // $ は描画セクションで定義されるので stub
  '\nfunction resetQueue(){ Q=[]; idx=0; session=[]; extra=0; }' +
  '\nfunction rng(seed){let h=2166136261;for(const c of seed)h=Math.imul(h^c.charCodeAt(0),16777619);' +
  ' return()=>{h=Math.imul(h^(h>>>15),2246822507);h=Math.imul(h^(h>>>13),3266489909);' +
  ' return((h^(h>>>16))>>>0)/4294967296;};}\n' + sync,
  context);
const run  = code => vm.runInContext(code, context);
const runJ = code => JSON.parse(vm.runInContext(`JSON.stringify(${code})`, context));
const results = {};
let pass = 0;
const queue = [];
const check = (name, fn) => queue.push([name, fn]);

// ── 欠陥1: メニューへ戻ると本日の提出コードが消えていた ──
check('メニューへ戻っても提出コードが残る', () => {
  run('S={srs:{},log:[]}; session=[{n:1,q:5,practice:false}]; S.log=[{d:TODAY,n:1,q:5,ok:true}];');
  assert.equal(run('syncCode()'), 'KF1|2026-09-06|1:5');
  run('goStart()');                                  // session はここで空になる
  assert.equal(run('syncCode()'), 'KF1|2026-09-06|1:5', 'goStart 後も本日の解答を保持すべき');
  assert.equal(run('hasSubmittable()'), true);
});

check('同じ語を解き直したら最後の評価を採る', () => {
  run('S={srs:{},log:[{d:TODAY,n:1,q:2,ok:false},{d:TODAY,n:1,q:5,ok:true},{d:TODAY,n:2,q:4,ok:true}]};');
  assert.equal(run('syncCode()'), 'KF1|2026-09-06|1:5,2:4');
});

check('別日の解答は本日の提出コードに混ざらない', () => {
  run('S={srs:{},log:[{d:"2026-09-05",n:3,q:5,ok:true},{d:TODAY,n:1,q:4,ok:true}]};');
  assert.equal(run('syncCode()'), 'KF1|2026-09-06|1:4');
});

// ── 欠陥2: 総復習中に加練すると SRS 未記録の新出語が出題された ──
check('総復習中は加練で新出語を足さない', () => {
  run('S={srs:{1:{reps:1,ease:2.5,ivl:1,due:"2026-09-07",first:TODAY}},log:[]}; startSession("all");');
  assert.equal(run('practiceOnly'), true);
  assert.equal(run('addExtra(10)'), 0, '総復習では 0 語追加であるべき');
  assert.deepEqual(runJ('Q.filter(i=>!S.srs[i.n]).map(i=>i.n)'), [], '未学習語が混ざってはいけない');
});

check('通常コースでは加練が効く', () => {
  run('S={srs:{},log:[]}; startSession("new"); practiceOnly=false; Q=[];');
  assert.equal(run('addExtra(2)'), 2);
  assert.deepEqual(runJ('Q.map(i=>i.n)'), [1,2]);
});

// ── 欠陥3: importState が不正値を受け入れていた ──
check('不正な進捗コードを弾く', () => {
  const bad = {
    '存在しない日付':   'KFS1|2026-02-31|1.1.250.1.1.0',
    '負の reps':        'KFS1|2026-09-06|1.-1.250.1.1.0',
    '負の間隔':         'KFS1|2026-09-06|1.1.250.-2.1.0',
    'ease 範囲外':      'KFS1|2026-09-06|1.1.9999.1.1.0',
    '小数':             'KFS1|2026-09-06|1.1.5.250.1.1.0',
    '未収録の番号':     'KFS1|2026-09-06|99.1.250.1.1.0',
    '書式違い':         'nonsense',
  };
  for (const [why, code] of Object.entries(bad)) {
    run('S={srs:{},log:[]};');
    const r = JSON.parse(run(`JSON.stringify(importState(${JSON.stringify(code)}))`));
    assert.equal(r.ok, false, `${why} は拒否されるべき: ${code}`);
    assert.deepEqual(runJ('S.srs'), {}, `${why} で状態が汚染された`);
  }
});

check('正しい進捗コードは読み込める', () => {
  run('S={srs:{},log:[]};');
  const r = JSON.parse(run('JSON.stringify(importState("KFS1|2026-09-06|1.2.260.6.6.-1;2.1.250.1.1.0"))'));
  assert.equal(r.ok, true, r.msg);
  const st = JSON.parse(run('JSON.stringify(S.srs)'));
  assert.equal(st[1].reps, 2);
  assert.equal(st[1].ease, 2.6);
  assert.equal(st[1].due, '2026-09-12');
  assert.equal(st[1].first, '2026-09-05');
  assert.equal(st[2].due, '2026-09-07');
});

check('進捗コードは往復して一致する', () => {
  run('S={srs:{},log:[]}; importState("KFS1|2026-09-06|1.2.260.6.6.-1;2.1.250.1.1.0");');
  assert.equal(run('stateCode()'), 'KFS1|2026-09-06|1.2.260.6.6.-1;2.1.250.1.1.0');
});

// ── 欠陥4: 日付が変わっても TODAY が更新されなかった ──
check('日付が変われば TODAY を更新する', () => {
  assert.equal(run('TODAY'), '2026-09-06');
  assert.equal(run('refreshDay()'), false);
  timestamp = '2026-09-07T00:01:00+09:00';
  assert.equal(run('refreshDay()'), true, '日付変化を検出すべき');
  assert.equal(run('TODAY'), '2026-09-07');
  assert.equal(run('refreshDay()'), false, '2回目は false');
  timestamp = '2026-09-06T23:59:00+09:00';
  run('refreshDay()');
});

// ── SM-2 の健全性 ──
check('SM-2 が仕様どおり動く', () => {
  const a = JSON.parse(run('JSON.stringify(sm2(null,5))'));
  assert.equal(a.reps, 1); assert.equal(a.ivl, 1);
  const bb = JSON.parse(run('JSON.stringify(sm2({reps:1,ease:2.5,ivl:1,lapses:0,first:TODAY},4))'));
  assert.equal(bb.reps, 2); assert.equal(bb.ivl, 6);
  const c = JSON.parse(run('JSON.stringify(sm2({reps:5,ease:2.5,ivl:30,lapses:0,first:TODAY},1))'));
  assert.equal(c.reps, 0); assert.equal(c.ivl, 1); assert.equal(c.lapses, 1);
  assert.ok(c.ease < 2.5, '失敗で ease が下がる');
  const d = JSON.parse(run('JSON.stringify(sm2({reps:9,ease:1.3,ivl:1,lapses:9,first:TODAY},0))'));
  assert.ok(d.ease >= 1.3, 'ease は 1.3 未満にならない');
});

// ── アカウント同期 (db capability) ──
// 進捗の取り違えは「やった分が消える」事故なので、合流のすべての向きを確かめる。
function makeDb(initial){
  let doc = initial;                      // null = ドキュメント未作成
  const calls = { get: 0, set: [] };
  const ref = {
    get: async () => { calls.get++; return { exists: doc !== null, data: () => doc }; },
    set: async (body) => { calls.set.push(JSON.parse(JSON.stringify(body))); doc = body; },
    onSnapshot: () => () => {},
  };
  return { doc: () => ref, _calls: calls, _read: () => doc };
}
function withDb(db){
  sandbox.window.claude = db ? { use: async n => (n === "db" ? db : null) } : {};
}
const resetState = js => run(`DB=null; saveTimer=null; screen="start"; locked=false; ${js}`);

check('db が空なら この端末の進捗をアカウントへ移行する', async () => {
  const db = makeDb(null); withDb(db);
  resetState('S={srs:{1:{reps:1,ease:2.5,ivl:1,lapses:0,due:"2026-09-07",last:TODAY,first:TODAY}},log:[{d:TODAY,n:1,q:5,ok:true}],rev:3};');
  await run('connectDb()');
  assert.equal(db._calls.set.length, 1, '1 回だけ書くべき');
  assert.deepEqual(Object.keys(db._read().srs), ['1'], '移行された進捗が入っているべき');
  assert.ok(db._read().rev > 3, 'rev は進むべき');
  assert.deepEqual(Object.keys(runJ('S.srs')), ['1'], 'ローカルの進捗を消してはいけない');
  assert.equal(run('DB !== null'), true);
});

check('アカウント側が新しければ そちらを採用する', async () => {
  const db = makeDb({ srs: { 2: {reps:4,ease:2.7,ivl:15,lapses:0,due:"2026-09-20",last:"2026-09-05",first:"2026-09-01"} }, log: [], rev: 99 });
  withDb(db);
  resetState('S={srs:{1:{reps:1,ease:2.5,ivl:1,lapses:0,due:"2026-09-07",last:TODAY,first:TODAY}},log:[],rev:3};');
  await run('connectDb()');
  assert.deepEqual(Object.keys(runJ('S.srs')), ['2'], 'アカウント側で置き換わるべき');
  assert.equal(run('S.rev'), 99);
  assert.equal(db._calls.set.length, 0, '取り込むだけで書き戻さない');
});

check('この端末が新しければ アカウントへ書き戻す', async () => {
  const db = makeDb({ srs: { 2: {reps:1,ease:2.5,ivl:1,lapses:0,due:"2026-09-08",last:"2026-09-06",first:"2026-09-06"} }, log: [], rev: 2 });
  withDb(db);
  resetState('S={srs:{1:{reps:9,ease:2.9,ivl:60,lapses:0,due:"2026-11-01",last:TODAY,first:TODAY}},log:[],rev:50};');
  await run('connectDb()');
  assert.equal(db._calls.set.length, 1);
  assert.deepEqual(Object.keys(db._read().srs), ['1'], 'この端末の進捗が上がるべき');
  assert.deepEqual(Object.keys(runJ('S.srs')), ['1'], 'ローカルはそのまま');
});

check('db が使えなくてもローカルで動き続ける', async () => {
  withDb(null);
  resetState('S={srs:{1:{reps:1,ease:2.5,ivl:1,lapses:0,due:"2026-09-07",last:TODAY,first:TODAY}},log:[],rev:1};');
  await run('connectDb()');
  assert.equal(run('DB === null'), true, 'DB は null のまま');
  assert.deepEqual(Object.keys(runJ('S.srs')), ['1'], '進捗は保持される');
  run('save()');                                    // 落ちないこと
  assert.equal(run('S.rev'), 2);
});

check('save は debounce してアカウントへ1回書く', async () => {
  const db = makeDb({ srs: {}, log: [], rev: 1 });
  withDb(db);
  resetState('S={srs:{},log:[],rev:1};');
  await run('connectDb()');
  const before = db._calls.set.length;
  run('S.srs[1]={reps:1,ease:2.5,ivl:1,lapses:0,due:"2026-09-08",last:TODAY,first:TODAY}; save();');
  assert.equal(db._calls.set.length, before + 1, '保存で1回書く');
  assert.deepEqual(Object.keys(db._read().srs), ['1']);
});

check('db の書き込みが失敗したらローカルへ退避する', async () => {
  const db = makeDb({ srs: {}, log: [], rev: 1 });
  withDb(db);
  resetState('S={srs:{},log:[],rev:1};');
  await run('connectDb()');
  assert.equal(run('DB !== null'), true);
  db.doc().set = async () => { throw { code: "revoked", message: "gone" }; };
  run('save()');
  await new Promise(r => setImmediate(r));
  assert.equal(run('DB === null'), true, '失敗後は端末のみモードへ落ちる');
  assert.equal(run('S.rev'), 2, 'ローカルの保存は生きている');
});

(async () => {
  for (const [name, fn] of queue) {
    await fn();
    results[name] = 'PASS'; pass++;
    console.log(`  ✓ ${name}`);
  }
  fs.mkdirSync(path.join(root, 'logs'), { recursive: true });
  fs.writeFileSync(path.join(root, 'logs/regression_web.json'),
                   JSON.stringify(results, null, 2) + '\n');
  console.log(`\n${pass} 件すべて合格 (SQLite / ブラウザ状態は変更していません)`);
})().catch(e => { console.error(e); process.exit(1); });
