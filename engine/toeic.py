#!/usr/bin/env python3
"""TOEIC 単語 SRS engine — SQLite + SM-2. stdlib only."""
import argparse
import json
import math
import os
import random
import re
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))
DB = os.path.expanduser("~/EnglishLearning/srs/toeic.db")
DAILY_NEW = 20          # 保底ノルマ:1日の新出語数

SCHEMA = """
CREATE TABLE IF NOT EXISTS words (
  id INTEGER PRIMARY KEY,
  word TEXT NOT NULL,
  pos TEXT, meaning_zh TEXT, meaning_ja TEXT,
  example TEXT, example_zh TEXT,
  part TEXT, tag TEXT, freq_rank INTEGER,
  phrase TEXT, phrase_ja TEXT, phrase_zh TEXT, phrase_masked TEXT, pron TEXT, level TEXT,
  book_order INTEGER, source TEXT NOT NULL DEFAULT 'extra',
  notion_page_id TEXT,
  added_on TEXT NOT NULL,
  UNIQUE(word, source)
);
CREATE TABLE IF NOT EXISTS srs (
  word_id INTEGER PRIMARY KEY REFERENCES words(id) ON DELETE CASCADE,
  reps INTEGER NOT NULL DEFAULT 0,
  lapses INTEGER NOT NULL DEFAULT 0,
  ease REAL NOT NULL DEFAULT 2.5,
  interval_days INTEGER NOT NULL DEFAULT 0,
  due_date TEXT,
  last_reviewed TEXT,
  last_quality INTEGER,
  status TEXT NOT NULL DEFAULT 'new'
);
CREATE TABLE IF NOT EXISTS reviews (
  id INTEGER PRIMARY KEY,
  word_id INTEGER NOT NULL REFERENCES words(id),
  ts TEXT NOT NULL, quality INTEGER NOT NULL,
  interval_before INTEGER, interval_after INTEGER, ease_after REAL
);
CREATE INDEX IF NOT EXISTS idx_due ON srs(due_date);
CREATE TABLE IF NOT EXISTS sync_log (
  id INTEGER PRIMARY KEY, code_date TEXT NOT NULL, word_id INTEGER NOT NULL,
  quality INTEGER NOT NULL, applied_at TEXT NOT NULL,
  UNIQUE(code_date, word_id)
);
"""

def today():   return datetime.now(JST).date()
def now_iso(): return datetime.now(JST).isoformat(timespec="seconds")

def conn():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    return c

MIGRATIONS = [
    ("phrase",        "ALTER TABLE words ADD COLUMN phrase TEXT"),
    ("phrase_zh",     "ALTER TABLE words ADD COLUMN phrase_zh TEXT"),
    ("phrase_masked", "ALTER TABLE words ADD COLUMN phrase_masked TEXT"),
    ("pron",          "ALTER TABLE words ADD COLUMN pron TEXT"),
    ("phrase_ja",  "ALTER TABLE words ADD COLUMN phrase_ja TEXT"),
    ("level",      "ALTER TABLE words ADD COLUMN level TEXT"),
    ("book_order", "ALTER TABLE words ADD COLUMN book_order INTEGER"),
    ("source",     "ALTER TABLE words ADD COLUMN source TEXT NOT NULL DEFAULT 'extra'"),
]

def cmd_migrate(a):
    c = conn()
    have = {r[1] for r in c.execute("PRAGMA table_info(words)")}
    done = []
    for col, ddl in MIGRATIONS:
        if col not in have:
            c.execute(ddl)
            done.append(col)
    # word の UNIQUE を (word, source) に張り替える。
    ddl = c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='words'").fetchone()[0]
    if "UNIQUE(word, source)" not in ddl:
        cols = [r[1] for r in c.execute("PRAGMA table_info(words)")]
        cl = ",".join(cols)
        # ALTER TABLE ... RENAME は他テーブルの外部キー参照まで書き換えてしまう
        # (srs の FK が words_old を指してしまい、DROP 後に壊れた)。
        # legacy_alter_table=ON で伝播を止め、srs の FK は文字列 "words" のまま保つ。
        c.execute("PRAGMA foreign_keys=OFF")
        c.execute("PRAGMA legacy_alter_table=ON")
        c.execute(SCHEMA[SCHEMA.index("CREATE TABLE IF NOT EXISTS words"):SCHEMA.index("CREATE TABLE IF NOT EXISTS srs")]
                  .replace("IF NOT EXISTS words", "words_new", 1))
        c.execute(f"INSERT INTO words_new({cl}) SELECT {cl} FROM words")
        c.execute("DROP TABLE words")
        c.execute("ALTER TABLE words_new RENAME TO words")
        c.execute("PRAGMA legacy_alter_table=OFF")
        c.execute("PRAGMA foreign_keys=ON")
        bad = c.execute("PRAGMA foreign_key_check").fetchall()
        if bad:
            raise SystemExit(f"外部キー整合性チェック失敗: {bad[:5]}")
        print("  words の UNIQUE を (word, source) に張り替えました")
    c.execute("CREATE INDEX IF NOT EXISTS idx_book ON words(source, book_order)")
    c.execute("""CREATE TABLE IF NOT EXISTS sync_log (
      id INTEGER PRIMARY KEY, code_date TEXT NOT NULL, word_id INTEGER NOT NULL,
      quality INTEGER NOT NULL, applied_at TEXT NOT NULL, UNIQUE(code_date, word_id))""")
    c.commit()
    print("added columns: " + (", ".join(done) if done else "(none, already current)"))

def cmd_init(a):
    c = conn()
    c.executescript(SCHEMA)
    c.commit()
    print(f"initialized {DB}")

def cmd_seed(a):
    rows = json.load(open(a.file, encoding="utf-8"))
    c = conn()
    n = skip = 0
    for w in rows:
        try:
            cur = c.execute(
                "INSERT INTO words(word,pos,meaning_zh,meaning_ja,example,example_zh,part,tag,"
                "freq_rank,phrase,phrase_ja,phrase_zh,phrase_masked,pron,level,book_order,source,added_on)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (w["word"], w.get("pos"), w.get("meaning_zh"), w.get("meaning_ja"),
                 w.get("example"), w.get("example_zh"), w.get("part"), w.get("tag"),
                 w.get("freq_rank"), w.get("phrase"), w.get("phrase_ja"), w.get("phrase_zh"),
                 w.get("phrase_masked"), w.get("pron"), w.get("level"),
                 w.get("book_order"), w.get("source", "extra"), today().isoformat()))
            c.execute("INSERT INTO srs(word_id,due_date,status) VALUES(?,?, 'new')",
                      (cur.lastrowid, today().isoformat()))
            n += 1
        except sqlite3.IntegrityError:
            skip += 1
    c.commit()
    print(f"seeded {n}, skipped {skip} (dup)")

def _pick(c, limit_review, limit_new, include_extra=False):
    """主線は教材 (source='book') のみ。自作の extra は明示的に指定しない限り出さない。"""
    t = today().isoformat()
    flt = "" if include_extra else " AND w.source='book'"
    rev = c.execute(
        "SELECT w.*, s.reps,s.ease,s.interval_days,s.due_date,s.status,s.lapses"
        " FROM words w JOIN srs s ON s.word_id=w.id"
        f" WHERE s.status!='new' AND s.due_date<=?{flt} ORDER BY s.due_date, s.ease LIMIT ?",
        (t, limit_review)).fetchall()
    new = c.execute(
        "SELECT w.*, s.reps,s.ease,s.interval_days,s.due_date,s.status,s.lapses"
        " FROM words w JOIN srs s ON s.word_id=w.id"
        f" WHERE s.status='new'{flt} ORDER BY (w.source!='book'), w.book_order, w.freq_rank, w.id"
        " LIMIT ?", (limit_new,)).fetchall()
    return rev, new

def learned_today(c):
    """今日『初めて』採点した語数 = 今日消化した新出語"""
    t = today().isoformat()
    return c.execute(
        "SELECT count(*) FROM (SELECT word_id, min(ts) AS ft FROM reviews GROUP BY word_id)"
        " WHERE substr(ft,1,10)=?", (t,)).fetchone()[0]

def cmd_session(a):
    """今日のセッション。ノルマ残 + 任意の追加分(--extra)。"""
    c = conn()
    done  = learned_today(c)
    quota = max(0, DAILY_NEW - done)
    n_new = quota + a.extra
    rev, new = _pick(c, a.review, n_new, a.include_extra)
    stock = c.execute("SELECT count(*) FROM srs WHERE status='new'").fetchone()[0]
    out = {
        "date": today().isoformat(),
        "meta": {"daily_quota": DAILY_NEW, "learned_today": done, "quota_left": quota,
                 "extra_requested": a.extra, "new_served": len(new),
                 "quota_met": done >= DAILY_NEW, "stock_left": stock},
        "review": [dict(r) for r in rev],
        "new":    [dict(r) for r in new],
    }
    print(json.dumps(out, ensure_ascii=False, indent=None if a.compact else 2))

def cmd_progress(a):
    c = conn()

    def g(q, *p):
        return c.execute(q, p).fetchone()[0]

    total   = g("SELECT count(*) FROM words WHERE source='book'")
    studied = g("SELECT count(*) FROM words w JOIN srs s ON s.word_id=w.id"
                " WHERE w.source='book' AND s.status!='new'")
    at      = g("SELECT coalesce(max(w.book_order),0) FROM words w JOIN srs s ON s.word_id=w.id"
                " WHERE w.source='book' AND s.status!='new'")
    done    = learned_today(c)
    left    = total - studied
    days    = -(-left // DAILY_NEW) if DAILY_NEW else None
    print(json.dumps({
        "book_total": total, "studied": studied, "at_word_no": at, "remaining": left,
        "daily_quota": DAILY_NEW, "learned_today": done,
        "quota_met_today": done >= DAILY_NEW,
        "est_days_left": days,
        "pct": round(studied / total * 100, 1) if total else 0.0,
    }, ensure_ascii=False, indent=2))

# ---------- 出題エンジン ----------

MASK_RE  = re.compile(r"-{3,}")
# 連字符・アポストロフィ・アクセント付き字も 1 トークンに含める
TOKEN_RE = re.compile(r"[A-Za-z\u00C0-\u024F'\u2019-]+")

def cloze_from(phrase, masked, word):
    """書籍の伏せ字位置から穴埋め文を作る。戻り: (cloze, surface, suffix_kept)

    masked と phrase は同じ文で、伏せ字は語数を変えない。よって
    **トークン列を突き合わせて伏せられた位置を特定する**のが正解。
    以前は「頭文字 + 接尾辞」で phrase 側を検索していたが、条件を満たす
    別のより手前の短い語に当たってしまい、`a rental agreement` を
    `(____) rental agreement` と誤って抜くバグがあった。
    """
    if not phrase or not masked:
        return None, None, None
    pt = list(TOKEN_RE.finditer(phrase))
    mt = list(TOKEN_RE.finditer(masked))
    if len(pt) != len(mt):
        return None, None, None                      # 語数が合わない → 推測せず失敗させる
    hit = [i for i, m in enumerate(mt) if MASK_RE.search(m.group())]
    if len(hit) != 1:
        return None, None, None                      # 伏せ字が0個/複数 → 同上
    i = hit[0]
    surface = pt[i].group()
    mtok    = mt[i].group()
    if not surface or MASK_RE.search(surface):
        return None, None, None

    # 伏せ字トークンを prefix + 頭文字 + 伏せ字 + tail に分解する。
    # 例: "Seattle-b-------" → prefix="Seattle-", 頭="b", tail=""
    #     "s-------s"        → prefix="",         頭="s", tail="s"
    #     "t-------ing"      → prefix="",         頭="t", tail="ing"
    m = MASK_RE.search(mtok)
    if m.start() == 0:
        return None, None, None                      # 頭文字がない
    prefix, head, tail = mtok[: m.start() - 1], mtok[m.start() - 1], mtok[m.end():]
    if MASK_RE.search(tail):
        return None, None, None                      # 伏せ字が2箇所 → 扱わない

    sl = surface.lower()
    if not sl.startswith(prefix.lower()) or not sl.endswith(tail.lower()):
        return None, None, None
    if len(surface) <= len(prefix) or surface[len(prefix)].lower() != head.lower():
        return None, None, None

    # prefix + 見出し語 + tail で機械的に作れるなら書籍と同じ形を保つ。
    # 作れない不規則形 (supply→supplies, duty→duties) は語全体を伏せる。
    regular = (prefix + word + tail).lower() == sl
    if regular:
        blank  = prefix + "(______)" + tail
        answer = word                                # 空所に入れる文字列
        kept   = tail
    else:
        blank  = "(________)"
        answer = surface
        kept   = ""
    cloze = phrase[: pt[i].start()] + blank + phrase[pt[i].end():]
    return cloze, answer, kept

def _pos_head(pos):
    return (pos or "").split("/")[0].strip()

def cmd_quiz(a):
    c = conn()
    done  = learned_today(c)
    quota = max(0, DAILY_NEW - done)
    rev, new = _pick(c, a.review, quota + a.extra, a.include_extra)
    pool = [dict(r) for r in c.execute(
        "SELECT word,pos,meaning_ja,meaning_zh FROM words WHERE source='book'").fetchall()]

    items, skipped = [], []
    for r in [dict(x) for x in list(new) + list(rev)][: a.n or None]:
        cloze, surface, kept = cloze_from(r["phrase"] or "", r["phrase_masked"] or "", r["word"])
        if not cloze:
            skipped.append(r["word"])
            continue
        rnd = random.Random(f"{r['word']}:{today()}")
        same = [w for w in pool if w["word"] != r["word"] and _pos_head(w["pos"]) == _pos_head(r["pos"])]
        other = [w for w in pool if w["word"] != r["word"] and _pos_head(w["pos"]) != _pos_head(r["pos"])]
        rnd.shuffle(same)
        rnd.shuffle(other)
        distract = (same + other)[:3]
        opts = distract + [{"word": r["word"], "pos": r["pos"],
                            "meaning_ja": r["meaning_ja"], "meaning_zh": r["meaning_zh"]}]
        rnd.shuffle(opts)
        keys = "ABCD"
        items.append({
            "book_order": r["book_order"], "word": r["word"],
            "is_new": r["status"] == "new",
            "prompt_ja": r["phrase_ja"], "prompt_zh": r["phrase_zh"],
            "cloze": cloze, "suffix_hint": kept,
            "choices": [{"key": keys[i], "word": o["word"]} for i, o in enumerate(opts)],
            "answer": keys[[o["word"] for o in opts].index(r["word"])],
            "answer_surface": surface,
            "explain": {
                "pos": r["pos"], "pron": r["pron"], "ja": r["meaning_ja"], "zh": r["meaning_zh"],
                "full": r["phrase"], "book_masked": r["phrase_masked"],
                "others": [{"word": o["word"], "pos": o["pos"],
                            "ja": o["meaning_ja"], "zh": o["meaning_zh"]}
                           for o in opts if o["word"] != r["word"]],
            },
        })
    out = {"date": today().isoformat(),
           "meta": {"count": len(items), "quota_left": quota, "extra": a.extra,
                    "skipped_no_cloze": skipped},
           "questions": items}
    print(json.dumps(out, ensure_ascii=False, indent=None if a.compact else 2))

def cmd_export_web(a):
    """Web 版(手機/PC 共用)へ渡す語彙データ。選択肢はページ側で毎回抽選する。"""
    c = conn()
    rows = c.execute(
        "SELECT book_order,word,pos,pron,meaning_ja,meaning_zh,phrase,phrase_masked,"
        "phrase_ja,phrase_zh,level FROM words WHERE source='book' ORDER BY book_order").fetchall()
    out = []
    for r in rows:
        cl, sur, kept = cloze_from(r["phrase"] or "", r["phrase_masked"] or "", r["word"])
        out.append({"n": r["book_order"], "w": r["word"], "p": r["pos"], "ipa": r["pron"],
                    "ja": r["meaning_ja"], "zh": r["meaning_zh"],
                    "cloze": cl, "sfx": kept or "", "ans": sur,
                    "pja": r["phrase_ja"], "pzh": r["phrase_zh"], "full": r["phrase"],
                    "lv": r["level"]})
    print(json.dumps({"quota": DAILY_NEW, "items": out}, ensure_ascii=False, separators=(",", ":")))

def cmd_today(a):
    c = conn()
    rev, new = _pick(c, a.review, a.new)
    out = {"date": today().isoformat(),
           "review": [dict(r) for r in rev], "new": [dict(r) for r in new]}
    print(json.dumps(out, ensure_ascii=False, indent=2 if not a.compact else None))

def cmd_due(a):
    c = conn()
    t = today().isoformat()
    rows = c.execute("SELECT w.word,s.due_date,s.status,s.interval_days,s.ease FROM words w JOIN srs s ON s.word_id=w.id"
                     " WHERE s.due_date<=? ORDER BY s.due_date LIMIT ?", (t, a.limit)).fetchall()
    for r in rows:
        print(f"{r['word']:<16} due={r['due_date']} status={r['status']:<8} ivl={r['interval_days']}d ease={r['ease']:.2f}")
    print(f"-- {len(rows)} due")

def sm2(reps, ease, interval, q):
    """SuperMemo-2. q in 0..5; <3 = fail."""
    if q < 3:
        return 0, round(max(1.3, ease - 0.20), 3), 1, "relearning"
    ease = max(1.3, ease + (0.1 - (5 - q) * (0.08 + (5 - q) * 0.02)))
    reps += 1
    if reps == 1:
        interval = 1
    elif reps == 2:
        interval = 6
    else:
        # Match the web app's Math.round for positive intervals, including .5.
        interval = max(1, math.floor(interval * ease + 0.5))
    # The web app stores ease to three decimals between reviews.
    return reps, round(ease, 3), interval, ("learning" if reps < 3 else "review")

def cmd_grade(a):
    c = conn()
    r = c.execute("SELECT w.id,w.word,s.reps,s.ease,s.interval_days,s.lapses FROM words w JOIN srs s ON s.word_id=w.id"
                  " WHERE lower(w.word)=lower(?)", (a.word,)).fetchone()
    if not r:
        sys.exit(f"unknown word: {a.word}")
    before = r["interval_days"]
    reps, ease, ivl, status = sm2(r["reps"], r["ease"], r["interval_days"], a.quality)
    lapses = r["lapses"] + (1 if a.quality < 3 else 0)
    due = (today() + timedelta(days=ivl)).isoformat()
    c.execute("UPDATE srs SET reps=?,ease=?,interval_days=?,due_date=?,last_reviewed=?,last_quality=?,status=?,lapses=?"
              " WHERE word_id=?", (reps, ease, ivl, due, now_iso(), a.quality, status, lapses, r["id"]))
    c.execute("INSERT INTO reviews(word_id,ts,quality,interval_before,interval_after,ease_after) VALUES(?,?,?,?,?,?)",
              (r["id"], now_iso(), a.quality, before, ivl, ease))
    c.commit()
    print(json.dumps({"word": r["word"], "quality": a.quality, "reps": reps, "ease": round(ease, 2),
                      "interval_days": ivl, "next_due": due, "status": status, "lapses": lapses}, ensure_ascii=False))

CODE_RE = re.compile(r"^KF1\|(\d{4}-\d{2}-\d{2})\|(.*)$")

def _grade_one(c, word_id, q, on_date):
    r = c.execute("SELECT reps,ease,interval_days,lapses FROM srs WHERE word_id=?", (word_id,)).fetchone()
    reps, ease, ivl, status = sm2(r["reps"], r["ease"], r["interval_days"], q)
    lapses = r["lapses"] + (1 if q < 3 else 0)
    due = (date.fromisoformat(on_date) + timedelta(days=ivl)).isoformat()
    c.execute("UPDATE srs SET reps=?,ease=?,interval_days=?,due_date=?,last_reviewed=?,"
              "last_quality=?,status=?,lapses=? WHERE word_id=?",
              (reps, ease, ivl, due, on_date + "T00:00:00+09:00", q, status, lapses, word_id))
    c.execute("INSERT INTO reviews(word_id,ts,quality,interval_before,interval_after,ease_after)"
              " VALUES(?,?,?,?,?,?)",
              (word_id, on_date + "T00:00:00+09:00", q, r["interval_days"], ivl, ease))
    return {"reps": reps, "ease": round(ease, 2), "ivl": ivl, "due": due, "status": status}

def cmd_sync(a):
    """Web 版の同期コードを取り込む。 KF1|YYYY-MM-DD|n:q,n:q,..."""
    code = a.code.strip()
    m = CODE_RE.match(code)
    if not m:
        sys.exit("同期コードの形式が違います。KF1|YYYY-MM-DD|1:5,2:4,... の形で貼ってください。")
    on_date, payload = m.group(1), m.group(2)
    pairs = []
    for chunk in filter(None, (x.strip() for x in payload.split(","))):
        try:
            n, q = chunk.split(":")[:2]
            n, q = int(n), int(q)
        except ValueError:
            sys.exit(f"読めない項目: {chunk!r}")
        if not 0 <= q <= 5:
            sys.exit(f"quality が範囲外: {chunk!r}")
        pairs.append((n, q))
    if not pairs:
        sys.exit("コードに項目がありません。")

    c = conn()
    applied, dup, unknown = [], [], []
    for n, q in pairs:
        row = c.execute("SELECT id,word FROM words WHERE source='book' AND book_order=?", (n,)).fetchone()
        if not row:
            unknown.append(n)
            continue
        if c.execute("SELECT 1 FROM sync_log WHERE code_date=? AND word_id=?", (on_date, row["id"])).fetchone():
            dup.append(row["word"])
            continue
        res = _grade_one(c, row["id"], q, on_date)
        c.execute("INSERT INTO sync_log(code_date,word_id,quality,applied_at) VALUES(?,?,?,?)",
                  (on_date, row["id"], q, now_iso()))
        applied.append({"n": n, "word": row["word"], "q": q, **res})
    c.commit()
    print(json.dumps({"date": on_date, "applied": len(applied), "skipped_duplicate": dup,
                      "unknown_no": unknown, "detail": applied}, ensure_ascii=False, indent=2))

def cmd_export_state(a):
    """端末間で進捗を持ち運ぶ状態コード。 KFS1|基準日|n.reps.ease.ivl.due差.初回差;..."""
    c = conn()
    base = today()
    rows = c.execute(
        "SELECT w.book_order,s.reps,s.ease,s.interval_days,s.due_date,s.status,"
        "       (SELECT substr(min(ts),1,10) FROM reviews r WHERE r.word_id=w.id) AS first_d"
        "  FROM words w JOIN srs s ON s.word_id=w.id"
        " WHERE w.source='book' AND s.status!='new' ORDER BY w.book_order").fetchall()
    parts = []
    for r in rows:
        due = (date.fromisoformat(r["due_date"]) - base).days if r["due_date"] else 0
        fst = (date.fromisoformat(r["first_d"]) - base).days if r["first_d"] else 0
        parts.append(f'{r["book_order"]}.{r["reps"]}.{round(r["ease"]*100)}.{r["interval_days"]}.{due}.{fst}')
    code = f"KFS1|{base.isoformat()}|" + ";".join(parts)
    if a.json:
        print(json.dumps({"code": code, "words": len(parts), "chars": len(code)}, ensure_ascii=False))
    else:
        print(code)

def cmd_stats(a):
    c = conn()
    t = today().isoformat()

    def g(q, *p):
        return c.execute(q, p).fetchone()[0]

    print(json.dumps({
        "total": g("SELECT count(*) FROM words"),
        "new": g("SELECT count(*) FROM srs WHERE status='new'"),
        "learning": g("SELECT count(*) FROM srs WHERE status IN('learning','relearning')"),
        "review": g("SELECT count(*) FROM srs WHERE status='review'"),
        "due_today": g("SELECT count(*) FROM srs WHERE due_date<=? AND status!='new'", t),
        "reviews_logged": g("SELECT count(*) FROM reviews"),
        "accuracy": round((g("SELECT count(*) FROM reviews WHERE quality>=3") /
                           max(1, g("SELECT count(*) FROM reviews"))) * 100, 1),
    }, ensure_ascii=False, indent=2))

def cmd_add(a):
    c = conn()
    cur = c.execute("INSERT INTO words(word,pos,meaning_zh,meaning_ja,example,example_zh,part,tag,added_on)"
                    " VALUES(?,?,?,?,?,?,?,?,?)",
                    (a.word, a.pos, a.zh, a.ja, a.example, a.example_zh, a.part, a.tag, today().isoformat()))
    c.execute("INSERT INTO srs(word_id,due_date,status) VALUES(?,?,'new')", (cur.lastrowid, today().isoformat()))
    c.commit()
    print(f"added {a.word}")

def cmd_set_notion(a):
    c = conn()
    c.execute("UPDATE words SET notion_page_id=? WHERE lower(word)=lower(?)", (a.page_id, a.word))
    c.commit()
    print(f"{a.word} -> {a.page_id}")

def cmd_pending_sync(a):
    c = conn()
    rows = c.execute("SELECT w.word,w.pos,w.meaning_zh,w.meaning_ja,w.example,w.part,w.tag,s.due_date,s.status,"
                     "s.reps,s.ease,s.interval_days FROM words w JOIN srs s ON s.word_id=w.id"
                     " WHERE w.notion_page_id IS NULL ORDER BY w.freq_rank LIMIT ?", (a.limit,)).fetchall()
    print(json.dumps([dict(r) for r in rows], ensure_ascii=False))

p = argparse.ArgumentParser(prog="toeic")
sub = p.add_subparsers(required=True)
def add(name, fn, **kw):
    s = sub.add_parser(name)
    s.set_defaults(func=fn)
    return s
add("init", cmd_init)
add("migrate", cmd_migrate)
s = add("seed", cmd_seed)
s.add_argument("file")
s = add("today", cmd_today)
s.add_argument("--review", type=int, default=10)
s.add_argument("--new", type=int, default=5)
s.add_argument("--compact", action="store_true")
s = add("session", cmd_session)
s.add_argument("--review", type=int, default=20)
s.add_argument("--extra", type=int, default=0, help="ノルマを超えて追加で出す新出語数")
s.add_argument("--include-extra", dest="include_extra", action="store_true",
               help="自作の source=extra 語も混ぜる(既定は教材のみ)")
s.add_argument("--compact", action="store_true")
add("progress", cmd_progress)
add("export-web", cmd_export_web)
s = add("sync", cmd_sync)
s.add_argument("code")
s = add("export-state", cmd_export_state)
s.add_argument("--json", action="store_true")
s = add("quiz", cmd_quiz)
s.add_argument("--n", type=int, default=0, help="出題数上限 (0=ノルマ全部)")
s.add_argument("--review", type=int, default=20)
s.add_argument("--extra", type=int, default=0)
s.add_argument("--include-extra", dest="include_extra", action="store_true")
s.add_argument("--compact", action="store_true")
s = add("due", cmd_due)
s.add_argument("--limit", type=int, default=50)
s = add("grade", cmd_grade)
s.add_argument("word")
s.add_argument("quality", type=int, choices=range(6))
add("stats", cmd_stats)
s = add("add", cmd_add)
for f in ("pos", "zh", "ja", "example", "example_zh", "part", "tag"):
    s.add_argument("--" + f.replace("_", "-"), dest=f)
s.add_argument("word")
s = add("set-notion-id", cmd_set_notion)
s.add_argument("word")
s.add_argument("page_id")
s = add("pending-sync", cmd_pending_sync)
s.add_argument("--limit", type=int, default=100)
if __name__ == "__main__":
    a = p.parse_args()
    a.func(a)
