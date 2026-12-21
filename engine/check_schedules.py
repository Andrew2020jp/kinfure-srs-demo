"""Replay the same answer histories in the web app and the Python sync engine."""

import itertools
import json
from pathlib import Path
import sqlite3
import subprocess

from toeic import SCHEMA, _grade_one

START = "2026-09-06"
WEB = Path(__file__).resolve().parents[1] / "tests" / "demo.cjs"


def replay(db, grades):
    db.execute("DELETE FROM reviews")
    db.execute("DELETE FROM srs")
    db.execute("INSERT INTO srs(word_id) VALUES (1)")
    day = START
    for grade in grades:
        result = _grade_one(db, 1, grade, day)
        day = result["due"]
        yield [result["ivl"], day]


def compare(db, histories, label):
    payload = json.dumps({"startDate": START, "histories": histories})
    output = subprocess.check_output(["node", WEB], input=payload, text=True)
    failures = 0
    for grades, web in zip(histories, json.loads(output), strict=True):
        for step, (js, py) in enumerate(zip(web, replay(db, grades), strict=True), 1):
            if js != py or (step == 6 and grades == (2, 3, 3, 4, 5, 3)):
                print(f"Grades {grades[:step]} | Web {js} | Python {py}")
            if js != py:
                failures += 1
                break
    print(f"{len(histories) - failures}/{len(histories)} {label} match")
    return failures


def main():
    # One multiple-choice answer (wrong, slow, fast), then five recall ratings.
    recall = (1, 3, 4, 5)
    histories = list(itertools.product((2, 4, 5), *([recall] * 5)))
    longer = [(2, 1, 1, 4, 4, 5, 5, 4), (5, 4, 5, 1, 3, 1) * 10]
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    db.execute("INSERT INTO words(id, word, added_on) VALUES (1, 'reimburse', ?)", (START,))
    failures = compare(db, histories, "six-answer histories")
    failures += compare(db, longer, "longer histories")
    db.close()
    if failures:
        raise SystemExit("The review schedules disagree")


if __name__ == "__main__":
    main()
