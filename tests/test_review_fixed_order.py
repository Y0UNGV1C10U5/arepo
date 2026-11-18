"""The review's 'shares the words ...' line, and which words it weighs, must not change from one run to the next.

Found at go-live v8 (18 November 2026): equal-weight words came out of a Python set in an order that follows the hash seed,
so the same record gave different answers on two runs of the same code. Each case here runs the real function in fresh
Pythons under different seeds, on made-up words that all weigh the same."""
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PROBE = r'''
import json, sqlite3, sys
from arepo import db, review
con = db.connect(":memory:", create=True)
words = "alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike november oscar papa quebec romeo sierra tango".split()
more = ["w%03d" % i for i in range(60)]                      # 60 more equal-weight words: the [:40] cut has ties to break
class Corpus:
    n = 10
    def rare(self, toks): return set(toks)
    def idf(self, t): return 1.0
watch = {"id": "N1", "what": "lead", "title": "t", "at": "2026-01-01", "text": " ".join(words + more), "anchors": set()}
item = {"id": "B1", "what": "banked text", "title": "x", "at": "2026-01-02", "text": " ".join(words + more), "anchors": set()}
review._watchers = lambda con: [dict(watch)]
review._since_items = lambda con, since: [dict(item)]
out = review.new_in_record(con, Corpus(), 10)
print(json.dumps(out, sort_keys=True))
'''


def run(seed):
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHONPATH": ROOT, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": str(seed)}
    r = subprocess.run([sys.executable, "-c", PROBE], env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout)


def test_new_in_the_record_says_the_same_thing_under_every_hash_seed():
    answers = [run(s) for s in (1, 2, 3, 4)]
    assert answers[0]["count"] == 1
    assert all(a == answers[0] for a in answers), [a["matches"][0]["why"] for a in answers]


def test_ties_are_broken_by_the_word_itself():
    why = run(7)["matches"][0]["why"]
    assert why == "shares the words alpha, bravo, charlie, delta, echo", why


def test_no_other_place_in_review_sorts_words_by_weight_alone():
    """Every sort of words by weight in review.py carries the word as a tie-break."""
    src = open(os.path.join(ROOT, "arepo", "review.py"), encoding="utf-8").read()
    assert "key=lambda t: -corpus.idf(t))" not in src
