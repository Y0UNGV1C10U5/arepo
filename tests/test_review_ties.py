"""Ties in the review never decide what is shown (Claude's B1 and B2, 18 November 2026, after go-live v8).

B1: 'likely duplicates' built its pairs in the order of a Python set, sorted them by a score rounded to two places and cut the
    list: with a tie at the cut, the hash seed chose WHICH pairs appeared.
B2: matches with the same score (every shared link scores 100.0) stayed in the order the database happened to return the rows,
    then the list was cut: a changed query could change which were shown.
Made-up words and notes only."""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DUPES = r'''
import json
from arepo import review
class Corpus:
    n = 100
    df = {}
    def idf(self, t): return 1.0
A = ["a%02d" % i for i in range(20)]
B = ["b%02d" % i for i in range(20)]
# N01 holds both word groups; N02 holds one and N03 the other. N01 is equally like each (0.71): a tie.
# Which pair is met first follows the order N01's words come out of a set.
rows = [{"note_id": "N01", "kind": "lead", "title": "hub", "body": " ".join(A + B)},
        {"note_id": "N02", "kind": "lead", "title": "one", "body": " ".join(A)},
        {"note_id": "N03", "kind": "lead", "title": "two", "body": " ".join(B)}]
class Con:
    def execute(self, sql, args=()): return list(rows)
review.not_hidden = lambda col: "1"
print(json.dumps(review.duplicates(Con(), Corpus(), 1), sort_keys=True))
'''


def run(code, seed):
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHONPATH": ROOT, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": str(seed)}
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout)


def test_likely_duplicates_show_the_same_pair_under_every_hash_seed():
    answers = [run(DUPES, s) for s in range(1, 9)]
    assert answers[0]["count"] == 2 and len(answers[0]["pairs"]) == 1
    assert all(a == answers[0] for a in answers), [a["pairs"][0]["notes"] for a in answers]


def test_tied_duplicates_come_in_the_order_of_their_numbers():
    for seed in (3, 9):
        p = run(DUPES, seed)["pairs"][0]
        assert p["notes"] == ["N01", "N02"] and p["shared_words"] == ["a00", "a01", "a02", "a03", "a04"], p


def _matches(order):
    from arepo import review

    class Corpus:
        def rare(self, toks): return set(toks)
        def idf(self, t): return 1.0
    watchers = [{"id": f"N{i}", "what": "lead", "title": f"w{i}", "at": "2026-01-01", "text": "nothing shared here", "anchors": {"DOC0001"}} for i in order]
    items = [{"id": f"B{i}", "what": "banked text", "title": f"b{i}", "at": "2026-01-02", "text": "other words entirely", "anchors": {"DOC0001"}} for i in order]
    saved = review._watchers, review._since_items
    review._watchers, review._since_items = (lambda con: [dict(w) for w in watchers]), (lambda con, since: [dict(i) for i in items])
    try:
        return review.new_in_record(None, Corpus(), 5)
    finally:
        review._watchers, review._since_items = saved


def test_new_in_the_record_shows_the_same_tied_matches_whatever_order_the_rows_came_in():
    a, b = _matches([1, 2, 3, 4]), _matches([4, 3, 2, 1])
    assert a["count"] == 16 and a == b, ([(m["watcher"], m["new"]) for m in a["matches"]], [(m["watcher"], m["new"]) for m in b["matches"]])
    assert [(m["watcher"], m["new"]) for m in a["matches"]] == [("N1", "B1"), ("N1", "B2"), ("N1", "B3"), ("N1", "B4"), ("N2", "B1")]


def test_bears_on_shows_the_same_tied_matches_whatever_order_the_rows_came_in():
    from arepo import review

    class Corpus:
        def __init__(self, con): pass
        def rare(self, toks): return set(toks)
        def idf(self, t): return 1.0

    class Con:
        def execute(self, sql, args=()):
            class R(list):
                def fetchall(self): return self
            return R([{"stamp": "SMP000001", "text": "words"}])
    saved = review._watchers, review.Corpus, review.refuse_if_hidden
    out = []
    try:
        review.Corpus, review.refuse_if_hidden = Corpus, (lambda con, doc_id: None)
        for order in ([1, 2, 3, 4], [4, 3, 2, 1]):
            ws = [{"id": f"N{i}", "what": "lead", "title": f"w{i}", "at": "x", "text": "none", "anchors": {"DOC0001"}} for i in order]
            review._watchers = lambda con, ws=ws: [dict(w) for w in ws]
            out.append(review.bears_on_document(Con(), "DOC0001", limit=2))
    finally:
        review._watchers, review.Corpus, review.refuse_if_hidden = saved
    assert out[0] == out[1] and [m["open_item"] for m in out[0]["matches"]] == ["N1", "N2"], [[m["open_item"] for m in o["matches"]] for o in out]
