"""Meaning search ranking upgrade (22 November 2026): rank fusion as the blend, same-words collapse, the optional reranker.

Made-up text only. The embedder is the stand-in that matches shared words (casesearch.PlumbingEmbedder); the reranker is a fake
HTTP server on 127.0.0.1 that this file starts itself.
"""
import http.server
import json
import threading
import time

import pytest

pytest.importorskip("lancedb")

from arepo import hidden, meaning, notes  # noqa: E402
from arepo.db import ArepoError, connect  # noqa: E402
from arepo.casesearch import IndexError_, PlumbingEmbedder  # noqa: E402


@pytest.fixture
def plumbing(monkeypatch):
    monkeypatch.setattr(meaning, "_embedder", lambda cfg: PlumbingEmbedder())


@pytest.fixture
def on(sample_db, plumbing, tmp_path):
    db, _ = sample_db
    con = connect(db)
    meaning.setup(con, who="Andy", base_url="http://127.0.0.1:1/v1", model="stand-in", index_dir=str(tmp_path / "index"))
    meaning.build(con)
    yield db, con
    con.close()


def _ids(hits):
    return [h["id"] for h in hits]


def _find(con, q="zqrr", limit=10, state=None):
    state = {} if state is None else state
    return meaning.find(con, q, None, limit, state, {}, "x"), state


def _set_rerank(con, **kw):
    raw = meaning._settings(con)[1][meaning.SETTING]
    meaning._write_setting(con, "Andy", {**raw, "rerank": {"model": "bge-reranker-v2-m3", "top": 30, "chars": 2000, **kw}})


# ---- the fake reranker ----------------------------------------------------------------------------------------------------------

class Fake:
    """A reranker on 127.0.0.1. `behave(body, handler)` answers; every request body is kept in `.seen`."""

    def __init__(self, behave):
        fake = self
        self.seen, self.paths = [], []

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(n) or b"{}")
                fake.seen.append(body)
                fake.paths.append(self.path)
                behave(body, self)

            do_GET = do_POST

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.httpd.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/v1"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def _send(h, payload, code=200, raw=None):
    data = raw if raw is not None else json.dumps(payload).encode()
    h.send_response(code)
    h.send_header("Content-Type", "application/json")
    h.send_header("Content-Length", str(len(data)))
    h.end_headers()
    h.wfile.write(data)


def scoring(fn):
    """A well-behaved reranker: fn(query, docs) -> list of scores. Results arrive in REVERSED order, to prove we sort."""
    def behave(body, h):
        sc = fn(body["query"], body["documents"])
        _send(h, {"results": [{"index": i, "relevance_score": sc[i]} for i in reversed(range(len(sc)))]})
    return behave


@pytest.fixture
def fake():
    made = []

    def make(behave):
        f = Fake(behave)
        made.append(f)
        return f
    yield make
    for f in made:
        f.close()


def _six_notes(con, long_tail=""):
    ids = [notes.add_note(con, kind="theory", title=f"Gauge {i}", body=f"The zqrr reading zqn{i} on the gauge. {long_tail}", who="Andy")
           for i in range(6)]
    meaning.sync(con)
    return ids


# ---- 1. rank fusion is the blend --------------------------------------------------------------------------------------------------

def test_the_blend_is_rank_fusion_by_default_and_linear_is_still_reachable(on, monkeypatch):
    import lancedb.rerankers as rr
    from arepo import casesearch as cs
    db, con = on
    calls = []
    for name in ("RRFReranker", "LinearCombinationReranker"):
        monkeypatch.setattr(rr, name, (lambda n, real: (lambda *a, **k: (calls.append(n), real(*a, **k))[1]))(name, getattr(rr, name)))
    ix = meaning._index(meaning.config(con))
    assert ix.s.blend == "rrf"
    assert ix.search("hot water plumber", limit=5, mode="blend")
    assert calls == ["RRFReranker"]
    lin = cs.Index(cs.Settings(index_dir=ix.s.index_dir, blend="linear"), PlumbingEmbedder())
    assert lin.search("hot water plumber", limit=5, mode="blend")
    assert calls == ["RRFReranker", "LinearCombinationReranker"]
    with pytest.raises(IndexError_):
        cs.Index(cs.Settings(index_dir=ix.s.index_dir, blend="nonsense"), PlumbingEmbedder()).search("hot water", mode="blend")


def test_the_blend_can_be_set_from_the_environment(monkeypatch, tmp_path):
    from arepo import casesearch as cs
    monkeypatch.setenv("CASESEARCH_INDEX_DIR", str(tmp_path))
    assert cs.Settings.from_env().blend == "rrf"
    monkeypatch.setenv("CASESEARCH_BLEND", "linear")
    assert cs.Settings.from_env().blend == "linear"


# ---- 2. the same words come back once ---------------------------------------------------------------------------------------------

def _copies(con, n=3):
    same = [notes.add_note(con, kind="theory", title=f"Copy {i}", body="The zqdup sluice gate was jammed shut all night.", who="Andy")
            for i in range(n)]
    other = notes.add_note(con, kind="theory", title="Other", body="A zqdup sluice valve was oiled on Monday afternoon.", who="Andy")
    return same, other


def test_three_copies_and_one_other_the_other_is_not_crowded_out(on, monkeypatch):
    db, con = on
    monkeypatch.setattr(meaning, "_where", lambda c, kind, oid: (f"doc_{oid}.pdf", 1, "") if kind == "note" else ("", None, ""))
    same, other = _copies(con)
    meaning.sync(con)
    hits, _ = _find(con, "zqdup sluice gate", limit=2)
    assert len(hits) == 2 and other in _ids(hits)
    kept = next(h for h in hits if h["id"] in same)
    listed = kept["same_words_in"]
    assert {x["id"] for x in listed} == set(same) - {kept["id"]}
    assert all(x["document"] == f"doc_{x['id']}.pdf" for x in listed)
    assert "same_words_in" not in next(h for h in hits if h["id"] == other)


def test_same_words_in_is_capped_at_five_and_leaves_out_document_when_unknown(on):
    db, con = on
    same, other = _copies(con, n=8)
    meaning.sync(con)
    hits, _ = _find(con, "zqdup sluice gate", limit=3)
    kept = next(h for h in hits if h["id"] in same)
    assert len(kept["same_words_in"]) == 5 and all("document" not in x for x in kept["same_words_in"])


def test_a_hidden_copy_and_a_stale_copy_are_neither_kept_nor_listed(on, monkeypatch):
    db, con = on
    same, other = _copies(con, n=4)
    meaning.sync(con)
    monkeypatch.setattr(meaning, "sync", lambda *a, **k: (_ for _ in ()).throw(IndexError_("can't sync")))   # the index stays behind
    hidden.take_out(con, [same[0]], who="Andy", why="Out.", preview_sha256=hidden.preview(con, [same[0]])["preview_sha256"])
    con.execute("UPDATE search_index SET text = 'The zqdup sluice gate was changed entirely.' WHERE object_id = ?", (same[1],))
    con.commit()
    hits, _ = _find(con, "zqdup sluice gate", limit=10)
    shown = set(_ids(hits)) | {x["id"] for h in hits for x in h.get("same_words_in", [])}
    assert same[0] not in shown and same[1] not in shown
    assert {same[2], same[3]} <= shown


def test_a_collapsed_copy_does_not_count_toward_the_number_asked_for(on):
    db, con = on
    same, other = _copies(con, n=3)
    extra = notes.add_note(con, kind="theory", title="More", body="The zqdup sluice chain was rusty and loose.", who="Andy")
    meaning.sync(con)
    hits, _ = _find(con, "zqdup sluice", limit=3)
    assert len(hits) == 3 and set(_ids(hits)) >= {other, extra}


# ---- 3. the reranker --------------------------------------------------------------------------------------------------------------

def test_the_reranker_puts_its_favourite_first_and_gets_the_question_and_cut_passages(on, fake):
    db, con = on
    _six_notes(con, long_tail="filler " * 300)
    fused = _ids(_find(con, "zqrr", limit=100)[0])
    base, st0 = _find(con, "zqrr", limit=6)
    assert "rerank" not in st0 and len(base) == 6 and len(fused) > 6
    favourite = fused[min(30, len(fused)) - 1]                  # the one the reranker will see last, and like best
    f = fake(scoring(lambda q, docs: [5.0 if i == len(docs) - 1 else -3.0 - i for i in range(len(docs))]))
    _set_rerank(con, base_url=f.url, chars=300)
    hits, st = _find(con, "zqrr", limit=6)
    assert _ids(hits)[0] == favourite and favourite not in _ids(base)
    assert _ids(hits)[1:] == _ids(base)[:5]
    assert st["rerank"] == "used" and st["mode"] == "words and meaning"
    body = f.seen[0]
    assert f.paths == ["/v1/rerank"] and body["model"] == "bge-reranker-v2-m3" and body["query"] == "zqrr"
    assert body["documents"] and all(0 < len(d) <= 300 for d in body["documents"]) and any(len(d) == 300 for d in body["documents"])


def test_negative_scores_sort_correctly_and_candidates_beyond_top_keep_fused_order(on, fake):
    db, con = on
    _six_notes(con)
    base = _ids(_find(con, "zqrr", limit=6)[0])
    f = fake(scoring(lambda q, docs: [-1.0 - i for i in range(len(docs))]))          # the reranker prefers the LAST of those it sees
    _set_rerank(con, base_url=f.url, top=3)
    hits, st = _find(con, "zqrr", limit=6)
    assert len(f.seen[0]["documents"]) == 3
    assert _ids(hits)[:3] == base[:3] and _ids(hits)[3:] == base[3:]            # scores fall with position: the fused order stands
    f2 = fake(scoring(lambda q, docs: [float(i) for i in range(len(docs))]))        # prefers the last of the three
    _set_rerank(con, base_url=f2.url, top=3)
    hits, st = _find(con, "zqrr", limit=6)
    assert _ids(hits) == [base[2], base[1], base[0]] + base[3:] and st["rerank"] == "used"


def test_no_reranker_set_means_no_rerank_key(on):
    db, con = on
    _six_notes(con)
    _, st = _find(con, "zqrr")
    assert "rerank" not in st


def _bad(behave_name):
    def redirect(body, h):
        h.send_response(302)
        h.send_header("Location", "/v1/rerank-elsewhere")
        h.send_header("Content-Length", "0")
        h.end_headers()

    def slow(body, h):
        time.sleep(1.0)
        try:
            _send(h, {"results": []})
        except OSError:
            pass
    return {
        "http500": lambda b, h: _send(h, {"error": "no"}, code=500),
        "invalid_json": lambda b, h: _send(h, None, raw=b"not json {"),
        "not_a_dict": lambda b, h: _send(h, [1, 2]),
        "results_not_list": lambda b, h: _send(h, {"results": {"0": 1}}),
        "index_out_of_range": lambda b, h: _send(h, {"results": [{"index": 99 + i, "relevance_score": 1.0} for i in range(len(b["documents"]))]}),
        "score_not_number": lambda b, h: _send(h, {"results": [{"index": i, "relevance_score": "high"} for i in range(len(b["documents"]))]}),
        "score_missing": lambda b, h: _send(h, {"results": [{"index": i} for i in range(len(b["documents"]))]}),
        "fewer_results": lambda b, h: _send(h, {"results": [{"index": 0, "relevance_score": 1.0}]}),
        "repeated_index": lambda b, h: _send(h, {"results": [{"index": 0, "relevance_score": 1.0} for _ in b["documents"]]}),
        "redirect": redirect,
        "slow": slow,
    }[behave_name]


@pytest.mark.parametrize("name", ["http500", "invalid_json", "not_a_dict", "results_not_list", "index_out_of_range", "score_not_number",
                                  "score_missing", "fewer_results", "repeated_index", "redirect", "slow"])
def test_every_kind_of_reranker_failure_falls_back_to_the_fused_order(on, fake, monkeypatch, name):
    db, con = on
    _six_notes(con)
    base = _ids(_find(con, "zqrr", limit=6)[0])
    monkeypatch.setattr(meaning, "RERANK_TIMEOUT", 0.3)
    f = fake(_bad(name))
    _set_rerank(con, base_url=f.url)
    t = time.time()
    hits, st = _find(con, "zqrr", limit=6)
    assert time.time() - t < 2
    assert _ids(hits) == base and st["rerank"] == "failed" and "reranker didn't answer" in st["note"] and st["mode"] == "words and meaning"
    if name == "redirect":
        assert len(f.seen) == 1                                       # the redirect was refused, not followed


def test_connection_refused_falls_back(on):
    import socket
    db, con = on
    _six_notes(con)
    base = _ids(_find(con, "zqrr", limit=6)[0])
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    _set_rerank(con, base_url=f"http://127.0.0.1:{port}/v1")
    hits, st = _find(con, "zqrr", limit=6)
    assert _ids(hits) == base and st["rerank"] == "failed"


@pytest.mark.parametrize("bad", [{"base_url": "ftp://127.0.0.1/v1"}, {"base_url": "not a url"}, {"base_url": 5}, {"model": ""}, {"top": 0},
                                 {"top": "30"}, {"top": 101}, {"chars": 50}, {"chars": 9000}])
def test_a_malformed_rerank_block_falls_back_and_never_raises(on, bad):
    db, con = on
    _six_notes(con)
    base = _ids(_find(con, "zqrr", limit=6)[0])
    _set_rerank(con, **{"base_url": "http://127.0.0.1:1/v1", **bad})
    hits, st = _find(con, "zqrr", limit=6)
    assert _ids(hits) == base and st["rerank"] == "failed"


def test_the_failure_sentence_is_added_to_an_existing_note_not_over_it(on, monkeypatch):
    db, con = on
    _six_notes(con)
    _set_rerank(con, base_url="http://127.0.0.1:1/v1")
    notes.add_note(con, kind="theory", title="Late", body="A zqrr late one.", who="Andy")
    monkeypatch.setattr(meaning, "INLINE_SYNC_MAX", 0)
    state = {}
    _find(con, "zqrr", state=state)
    assert state["note"].count("reranker didn't answer") == 1 and "behind the record" in state["note"]


def test_proxy_settings_in_the_environment_are_ignored(on, fake, monkeypatch):
    for k in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(k, "http://127.0.0.1:9")
    for k in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(k, raising=False)
    db, con = on
    _six_notes(con)
    f = fake(scoring(lambda q, docs: [float(i) for i in range(len(docs))]))
    _set_rerank(con, base_url=f.url)
    _, st = _find(con, "zqrr")
    assert st["rerank"] == "used" and len(f.seen) == 1


def test_a_search_argument_can_never_name_the_reranker(on, fake):
    """find() has no parameter for it: the address comes from the case setting alone."""
    import inspect
    assert "rerank" not in " ".join(inspect.signature(meaning.find).parameters)


# ---- 4. the command line ----------------------------------------------------------------------------------------------------------

def _audit_count(con):
    return con.execute("SELECT COUNT(*) FROM audit").fetchone()[0]


def test_command_line_rerank_set_status_off_keeps_other_keys_and_is_audited(on, fake, capsys):
    from arepo.cli import main
    db, con = on
    f = fake(scoring(lambda q, docs: [1.0, 0.5]))
    before = dict(meaning._settings(con)[1][meaning.SETTING])
    n = _audit_count(con)
    assert main(["meaning", "rerank", "--db", db, "--who", "Andy", "--base-url", f.url + "/", "--model", "m1", "--top", "20", "--chars", "1500"]) == 0
    assert "reranker is set" in capsys.readouterr().out
    assert len(f.seen) == 1 and len(f.seen[0]["documents"]) == 2
    after = meaning._settings(connect(db))[1][meaning.SETTING]
    assert after["rerank"] == {"base_url": f.url, "model": "m1", "top": 20, "chars": 1500}
    assert {k: v for k, v in after.items() if k != "rerank"} == before
    assert _audit_count(connect(db)) == n + 1
    row = connect(db).execute("SELECT actor, action FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
    assert (row["actor"], row["action"]) == ("Andy", "setting")
    assert main(["meaning", "status", "--db", db]) == 0
    assert f"reranker: model m1 at {f.url}, top 20" in capsys.readouterr().out
    assert main(["meaning", "rerank", "--db", db, "--who", "Andy", "--off"]) == 0
    assert "reranker is off" in capsys.readouterr().out
    assert meaning._settings(connect(db))[1][meaning.SETTING] == before
    assert main(["meaning", "status", "--db", db]) == 0
    assert "reranker: none set" in capsys.readouterr().out
    assert _audit_count(connect(db)) == n + 2


def test_command_line_rerank_refuses_and_changes_nothing_when_the_probe_fails(on, fake, capsys):
    from arepo.cli import main
    db, con = on
    before, n = meaning._settings(con)[1], _audit_count(con)
    for behave in (lambda b, h: _send(h, {"results": [{"index": 0, "relevance_score": 1.0}]}), lambda b, h: _send(h, {}, code=500)):
        f = fake(behave)
        rc = main(["meaning", "rerank", "--db", db, "--who", "Andy", "--base-url", f.url, "--model", "m"])
        assert rc != 0
        assert "nothing was changed" in capsys.readouterr().err
    assert meaning._settings(connect(db))[1] == before and _audit_count(connect(db)) == n


def test_command_line_rerank_refuses_when_meaning_search_is_not_set_up(sample_db, fake, capsys):
    from arepo.cli import main
    db, _ = sample_db
    f = fake(scoring(lambda q, docs: [1.0, 0.5]))
    con = connect(db)
    before, n = meaning._settings(con)[1], _audit_count(con)
    assert main(["meaning", "rerank", "--db", db, "--who", "Andy", "--base-url", f.url, "--model", "m"]) != 0
    assert "isn't set up" in capsys.readouterr().err and f.seen == []
    assert main(["meaning", "rerank", "--db", db, "--who", "Andy", "--off"]) != 0
    assert meaning._settings(connect(db))[1] == before and _audit_count(connect(db)) == n


@pytest.mark.parametrize("extra", [["--top", "0"], ["--top", "101"], ["--chars", "199"], ["--chars", "8001"], ["--base-url", "ftp://x/v1"]])
def test_command_line_rerank_checks_top_and_chars_and_address(on, fake, capsys, extra):
    from arepo.cli import main
    db, con = on
    f = fake(scoring(lambda q, docs: [1.0, 0.5]))
    args = ["meaning", "rerank", "--db", db, "--who", "Andy", "--base-url", f.url, "--model", "m"]
    if extra[0] == "--base-url":
        args[args.index(f.url)] = extra[1]
    else:
        args += extra
    assert main(args) != 0
    assert "rerank" not in meaning._settings(connect(db))[1][meaning.SETTING] and f.seen == []


def test_command_line_rerank_needs_who(on, fake):
    from arepo.cli import main
    db, con = on
    f = fake(scoring(lambda q, docs: [1.0, 0.5]))
    assert main(["meaning", "rerank", "--db", db, "--base-url", f.url, "--model", "m"]) != 0
    assert f.seen == []
