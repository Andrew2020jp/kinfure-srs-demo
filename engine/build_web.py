#!/usr/bin/env python3
"""テンプレート + 単語データ → HTML

  python3 build_web.py            ローカルの単語データ → artifacts/kinfure.html
  python3 build_web.py --sample   公開デモ: 自作 10 語 → index.html

テンプレートは同じ。差し替えるのは単語データとブランド表記だけ。
"""
import argparse
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

ap = argparse.ArgumentParser()
ap.add_argument("--sample", action="store_true", help="公開デモ版を作る")
a = ap.parse_args()

if a.sample:
    root = pathlib.Path(__file__).resolve().parents[1]
    TPL = root / "template/_template.html"
    deck = (root / "sample/sample_deck.json").read_text(encoding="utf-8").strip()
    out = root / "index.html"
    test = root / "engine/regression_web.cjs"
else:
    HERE = pathlib.Path(os.path.expanduser("~/EnglishLearning"))
    TPL = HERE / "artifacts/_template.html"
    CLI = HERE / "srs/toeic.py"
    test = HERE / "srs/regression_web.cjs"
    deck = subprocess.run([sys.executable, str(CLI), "export-web"],
                          capture_output=True, text=True, check=True).stdout.strip()
    out  = HERE/"artifacts/kinfure.html"

n = len(json.loads(deck)["items"])
brand = {"__TITLE__": "Cloze SRS Demo" if a.sample else "Cloze SRS",
         "__BRAND__": "Cloze SRS", "__BADGE__": "DEMO" if a.sample else "SRS",
         "__BOOK_TOTAL__": str(n)}
tpl = TPL.read_text(encoding="utf-8")
if "__DECK__" not in tpl:
    sys.exit(f"{TPL} に __DECK__ プレースホルダがありません")
html = tpl.replace("__DECK__", deck)
for k, v in brand.items():
    html = html.replace(k, v)
left = [k for k in brand if k in html]
if left:
    sys.exit(f"未置換のプレースホルダ: {left}")
# Artifact は platform が head/body で包んでくれるが、GitHub Pages は生の HTML を
# そのまま配る。デモ版だけ自前で完全な文書に仕立てる。
if a.sample:
    cut = html.index("</style>") + len("</style>")
    head, body = html[:cut], html[cut:]
    html = (
        '<!doctype html>\n<html lang="ja">\n<head>\n'
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="color-scheme" content="light dark">\n'
        '<meta name="description" content="穴埋め四択と想起の2モードを持つ間隔反復(SM-2)学習アプリのデモ。10問収録。">\n'
        + head + '\n</head>\n<body>\n' + body + '\n</body>\n</html>\n'
    )

out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(html, encoding="utf-8")

h = out.read_text(encoding="utf-8")
hosts = set(re.findall(r"https?://([a-z0-9.-]+)", h))
checks = {
    "<title> あり":            "<title>" in h[:8192],
    # Artifact は platform が包むので doctype を書いてはいけない。
    # GitHub Pages は生配信なので逆に完全な文書でなければならない。
    ("完全な HTML 文書" if a.sample else "doctype/html/body なし"):
        (h.lower().startswith("<!doctype html>") and '<meta charset="utf-8">' in h
         and "viewport" in h and h.rstrip().endswith("</html>"))
        if a.sample else not re.search(r"<!doctype|<html|<body", h, re.I),
    "テーマ3状態":             all(x in h for x in ['@media (prefers-color-scheme:dark)',
                                                     ':root:not([data-theme="light"])',
                                                     ':root[data-theme="dark"]']),
    "body に背景":             "background:var(--paper)" in h,
    "外部は Google Fonts のみ": hosts <= {"fonts.googleapis.com", "fonts.gstatic.com"},
}

def _body(name):
    i = h.find(f"function {name}(")
    if i < 0:
        return None
    d, j, started = 0, i, False
    while j < len(h):
        if h[j] == "{":
            d += 1
            started = True
        elif h[j] == "}":
            d -= 1
            if started and d == 0:
                return h[i:j+1]
        j += 1
    return None

# 解答直後にカードを描き直すと解説が消えて次の問題へ飛ぶ(既知のバグ)。
for fn in ("answer", "commit", "revealAnswer"):
    body = _body(fn)
    checks[f"{fn}() が drawMain を呼ばない"] = body is not None and "drawMain(" not in body
checks["nextQ() は drawMain を呼ぶ"] = "drawMain(" in (_body("nextQ") or "")
checks["キュー再構築は resetQueue/addExtra 経由"] = "function resetQueue()" in h and "function addExtra(" in h

print(f"{out}  {len(h)//1024} KB  /  {n} 語")
for k, v in checks.items():
    print(("  \u2713 " if v else "  \u2717 ") + k)
if not all(checks.values()):
    sys.exit("チェックに失敗しました")

node = shutil.which("node") if a.sample else os.path.expanduser("~/.local/node/bin/node")
if node and pathlib.Path(node).is_file() and test.is_file():
    r = subprocess.run([str(node), str(test)], capture_output=True, text=True)
    print(r.stdout.rstrip())
    if r.returncode != 0:
        print(r.stderr.rstrip()[:1500])
        sys.exit("回帰テストに失敗しました")
else:
    if a.sample and os.environ.get("CI"):
        sys.exit("CI では Node.js と regression_web.cjs が必要です")
    print("  ! 回帰テストをスキップ (node または regression_web.cjs が無い)")
