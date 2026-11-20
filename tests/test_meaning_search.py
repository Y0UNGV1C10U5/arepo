"""Meaning search beside the record (R138): a LanceDB index that copies what word search already holds.

The record stays the truth. The index is a copy: it never writes to the record, it can be thrown away and rebuilt, and nothing
that has gone from search (taken out of view, erased) is ever returned from it or left in it.

These tests use a stand-in for the embedding model that only matches shared words (casesearch.PlumbingEmbedder), so they prove
the wiring, not the quality of meaning search. Quality was measured apart, with the real model, on made-up pages
(Temp/lancedb-trial/runs/004 and 005).
"""
import hashlib
import json
import os

import pytest

pytest.importorskip("lancedb")

from arepo import hidden, meaning, notes  # noqa: E402
from arepo.db import ArepoError, connect  # noqa: E402
from arepo.search import search  # noqa: E402
from arepo.casesearch import IndexError_, PlumbingEmbedder  # noqa: E402


@pytest.fixture
def plumbing(monkeypatch):
    """Every index in these tests uses the stand-in, whatever endpoint the case names."""
    monkeypatch.setattr(meaning, "_embedder", lambda cfg: PlumbingEmbedder())


@pytest.fixture
def on(sample_db, plumbing, tmp_path):
    """The made-up case with meaning search set up and its index built."""
    db, _ = sample_db
    con = connect(db)
    meaning.setup(con, who="Andy", base_url="http://127.0.0.1:1/v1", model="stand-in", index_dir=str(tmp_path / "index"))
    meaning.build(con)
    yield db, con
    con.close()


def _sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def _ids(hits):
    return [h["id"] for h in hits]


def _call(server, name, **args):
    import asyncio
    return json.loads(asyncio.run(server.call_tool(name, args)).content[0].text)


# ---- off by default: nothing changes ------------------------------------------------------------------------------------------

def test_off_by_default_search_is_exact_words_as_before(sample_db):
    db, _ = sample_db
    con = connect(db)
    state = {}
    assert _ids(search(con, "hot water", state=state)) == ["S6.1/B1"]
    assert search(con, "hot water plumber", state=state) == []          # every word must appear: 'plumber' is on no page
    assert state == {"mode": "exact words"}
    assert meaning.config(con) is None


def test_setup_names_who_and_is_in_the_log(sample_db, plumbing, tmp_path):
    db, _ = sample_db
    con = connect(db)
    with pytest.raises(ArepoError, match="who"):
        meaning.setup(con, who=" ", base_url="http://x/v1", model="m", index_dir=str(tmp_path / "i"))
    meaning.setup(con, who="Andy", base_url="http://x/v1", model="m", index_dir=str(tmp_path / "i"), query_prefix="Q: ")
    cfg = meaning.config(con)
    assert cfg["base_url"] == "http://x/v1" and cfg["model"] == "m" and cfg["query_prefix"] == "Q: " and cfg["dim"] == 256
    row = con.execute("SELECT actor, action FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
    assert (row["actor"], row["action"]) == ("Andy", "setting")
    meaning.switch_off(con, who="Andy")
    assert meaning.config(con) is None


# ---- the index is a copy of what word search holds --------------------------------------------------------------------------

def test_build_copies_everything_word_search_holds_and_nothing_else(on):
    db, con = on
    held = {f"{r['kind']}:{r['object_id']}" for r in con.execute("SELECT kind, object_id FROM search_index")}
    st = meaning.status(con)
    assert st["things_in_word_search"] == len(held) == st["things_in_index"] and st["behind"] == 0
    assert set(meaning._index(meaning.config(con)).groups()) == held


def test_building_and_searching_never_write_to_the_record(sample_db, plumbing, tmp_path):
    db, _ = sample_db
    con = connect(db)
    meaning.setup(con, who="Andy", base_url="http://x/v1", model="m", index_dir=str(tmp_path / "i"))
    con.close()
    before = _sha(db)
    con = connect(db)
    meaning.build(con)
    search(con, "hot water plumber")
    meaning.sync(con)
    con.close()
    assert _sha(db) == before


# ---- searching ----------------------------------------------------------------------------------------------------------------

def test_a_question_with_words_the_page_lacks_still_finds_the_page(on):
    db, con = on
    state = {}
    hits = search(con, "hot water plumber", state=state)
    assert "S6.1/B1" in _ids(hits)[:3]
    assert state["mode"] == "words and meaning"


def test_a_hit_is_a_pointer_in_the_shape_search_always_gave(on):
    db, con = on
    h = next(x for x in search(con, "hot water out since Tuesday") if x["id"] == "S6.1/B1")
    assert set(h) >= {"kind", "id", "title", "snippet", "note"}
    assert h["kind"] == "bank" and "hot water" in h["snippet"] and len(h["snippet"]) <= 400
    assert "open it" in h["note"]
    assert h["document"] == "letter_one.pdf"


def test_an_exact_number_still_comes_first(on):
    db, con = on
    hits = search(con, "F0002")
    assert hits[0]["id"] == "F0002" and hits[0]["note"].startswith("exact id")
    assert _ids(hits).count("F0002") == 1


def test_kinds_narrow_the_search(on):
    db, con = on
    hits = search(con, "the tenant writes about the lease", kinds=["fact"])
    assert hits and {h["kind"] for h in hits} == {"fact"}


@pytest.mark.parametrize("q", ['"hot water"', "what's (this)?", "a:b AND OR NOT", "100% -- ; DROP", "tenant's ~ ^ * [x]", "   "])
def test_odd_characters_in_a_question_never_break_search(on, q):
    db, con = on
    assert isinstance(search(con, q), list)


def test_a_long_thing_is_cut_into_parts_and_comes_back_once(on):
    db, con = on
    body = " ".join(f"Sentence {i} about the boiler inspection and the gas certificate." for i in range(120))
    n = notes.add_note(con, kind="theory", title="The boiler", body=body, who="Andy")
    meaning.sync(con)
    keys = [k for k in meaning._index(meaning.config(con))._table().search().select(["key", "group"]).limit(1000).to_list() if k["group"] == f"note:{n}"]
    assert len(keys) > 1
    hits = search(con, "gas certificate boiler inspection")
    assert _ids(hits).count(n) == 1


# ---- keeping up with the record -------------------------------------------------------------------------------------------------

def test_a_new_thing_is_found_on_the_next_search_without_anyone_syncing(on):
    db, con = on
    n = notes.add_note(con, kind="theory", title="Chimney", body="The chimney sweep never attended in winter.", who="Andy")
    state = {}
    assert n in _ids(search(con, "did the chimney sweep come", state=state))
    assert meaning.status(con)["behind"] == 0


def test_a_changed_thing_is_found_by_its_new_words_and_not_its_old(on):
    db, con = on
    n = notes.add_note(con, kind="theory", title="Gate", body="The zqoldword latch was broken.", who="Andy")
    search(con, "latch")
    con.execute("UPDATE search_index SET text = 'The zqnewword latch was broken.' WHERE object_id = ?", (n,))
    con.commit()
    assert n in _ids(search(con, "zqnewword"))
    rows = meaning._index(meaning.config(con))._table().search().select(["text", "group"]).limit(1000).to_list()
    assert not any("zqoldword" in r["text"] for r in rows)


def test_too_much_to_catch_up_on_inline_is_said_and_search_still_answers(on, monkeypatch):
    db, con = on
    monkeypatch.setattr(meaning, "INLINE_SYNC_MAX", 1)
    for i in range(3):
        notes.add_note(con, kind="theory", title=f"Late {i}", body=f"A late arrival number {i} about drainage.", who="Andy")
    state = {}
    hits = search(con, "hot water", state=state)
    assert "S6.1/B1" in _ids(hits)
    assert state["behind"] == 3 and "arepo meaning sync" in state["note"]
    assert meaning.sync(con)["added"] >= 3 and meaning.status(con)["behind"] == 0


def test_the_plug_catches_up_in_the_background_when_there_is_too_much_to_do_inline(on, monkeypatch):
    from arepo.plug import build_server
    db, con = on
    monkeypatch.setattr(meaning, "INLINE_SYNC_MAX", 1)
    made = [notes.add_note(con, kind="theory", title=f"Late {i}", body=f"A zqlate{i} arrival about drainage.", who="Andy") for i in range(3)]
    srv = build_server(db)
    out = _call(srv, "search", query="hot water plumber")
    assert out["search_mode"] == "words and meaning" and "still being read into meaning search" in out["search_note"]
    assert "S6.1/B1" in [h["id"] for h in out["result"]]
    meaning._catching_up[meaning.config(con)["dir"]].join(timeout=60)
    assert meaning.status(con)["behind"] == 0
    out = _call(srv, "search", query="zqlate2 drainage")
    assert made[2] in [h["id"] for h in out["result"]] and "search_note" not in out


# ---- what goes out of search goes out of the index ----------------------------------------------------------------------------

def test_a_thing_taken_out_of_view_is_never_returned_and_leaves_the_index(on):
    db, con = on
    n = notes.add_note(con, kind="theory", title="Cellar", body="The zqcellarword damp patch by the cellar door.", who="Andy")
    assert n in _ids(search(con, "zqcellarword"))
    hidden.take_out(con, [n], who="Andy", why="Out.", preview_sha256=hidden.preview(con, [n])["preview_sha256"])
    assert n not in _ids(search(con, "zqcellarword damp cellar"))
    ix = meaning._index(meaning.config(con))
    assert f"note:{n}" not in ix.groups()
    h = ix.health()
    assert (h["marked_removed"], h["removal_files"], h["versions"]) == (0, 0, 1)
    assert not any("zqcellarword" in r["text"] for r in ix._table().search().select(["text"]).limit(1000).to_list())


def test_a_stale_index_never_shows_what_word_search_no_longer_holds(on, monkeypatch):
    """Belt and braces: even if the index could not be brought up to date, a hit is shown only if word search holds it now."""
    db, con = on
    n = notes.add_note(con, kind="theory", title="Attic", body="The zqatticword insulation in the attic.", who="Andy")
    assert n in _ids(search(con, "zqatticword"))
    con.execute("DELETE FROM search_index WHERE object_id = ?", (n,))
    con.commit()
    monkeypatch.setattr(meaning, "sync", lambda *a, **k: (_ for _ in ()).throw(IndexError_("can't sync")))
    assert n not in _ids(search(con, "zqatticword insulation attic"))


def test_bringing_a_thing_back_puts_it_back(on):
    db, con = on
    n = notes.add_note(con, kind="theory", title="Shed", body="The zqshedword padlock on the shed.", who="Andy")
    hidden.take_out(con, [n], who="Andy", why="Out.", preview_sha256=hidden.preview(con, [n])["preview_sha256"])
    search(con, "padlock")
    hidden.bring_back(con, n, who="Andy", why="Back.")
    assert n in _ids(search(con, "zqshedword padlock shed"))


# ---- when it can't work, search still works and says so ----------------------------------------------------------------------

def test_when_the_model_does_not_answer_search_falls_back_to_exact_words_and_says_so(on, monkeypatch):
    db, con = on

    class Down(PlumbingEmbedder):
        def embed(self, texts):
            raise IndexError_("The embeddings endpoint at http://127.0.0.1:1/v1 didn't answer (URLError).")
    monkeypatch.setattr(meaning, "_embedder", lambda cfg: Down())
    state = {}
    assert _ids(search(con, "hot water", state=state)) == ["S6.1/B1"]
    assert state["mode"] == "exact words" and "didn't answer" in state["note"]


def test_when_the_index_was_never_built_search_falls_back_and_says_so(sample_db, plumbing, tmp_path):
    db, _ = sample_db
    con = connect(db)
    meaning.setup(con, who="Andy", base_url="http://x/v1", model="m", index_dir=str(tmp_path / "i"))
    state = {}
    assert _ids(search(con, "hot water", state=state)) == ["S6.1/B1"]
    assert state["mode"] == "exact words" and "arepo meaning build" in state["note"]


def test_when_lancedb_is_not_installed_search_falls_back_and_says_so(on, monkeypatch):
    db, con = on
    monkeypatch.setattr(meaning, "_casesearch", lambda: (_ for _ in ()).throw(ImportError("No module named 'lancedb'")))
    state = {}
    assert _ids(search(con, "hot water", state=state)) == ["S6.1/B1"]
    assert state["mode"] == "exact words" and "isn't installed" in state["note"]


def test_an_index_built_with_another_model_is_refused_not_searched(on, monkeypatch):
    db, con = on
    monkeypatch.setattr(meaning, "_embedder", lambda cfg: PlumbingEmbedder(dim=128))
    state = {}
    assert _ids(search(con, "hot water", state=state)) == ["S6.1/B1"]
    assert state["mode"] == "exact words" and "Rebuild" in state["note"]


# ---- the plug and the command line --------------------------------------------------------------------------------------------

def test_the_plug_search_tool_says_which_way_it_searched(on):
    from arepo.plug import build_server
    db, con = on
    out = _call(build_server(db), "search", query="hot water plumber")
    assert out["search_mode"] == "words and meaning"
    assert "S6.1/B1" in [h["id"] for h in out["result"]][:3]


def test_the_plug_search_tool_is_unchanged_when_meaning_search_is_off(sample_db):
    from arepo.plug import build_server
    db, _ = sample_db
    out = _call(build_server(db), "search", query="hot water")
    assert "search_mode" not in out and [h["id"] for h in out["result"]] == ["S6.1/B1"]


def test_command_line_setup_build_status_sync_off(sample_db, plumbing, tmp_path, capsys, monkeypatch):
    from arepo.cli import main
    db, _ = sample_db
    d = str(tmp_path / "idx")
    assert main(["meaning", "setup", "--db", db, "--base-url", "http://x/v1", "--model", "m", "--dir", d, "--who", "Andy"]) == 0
    assert main(["meaning", "build", "--db", db]) == 0
    assert "Built" in capsys.readouterr().out
    assert main(["meaning", "status", "--db", db]) == 0
    out = capsys.readouterr().out
    assert "on" in out and "behind: 0" in out
    assert main(["meaning", "sync", "--db", db]) == 0
    assert main(["search", "--db", db, "hot water plumber"]) == 0
    assert "S6.1/B1" in capsys.readouterr().out
    monkeypatch.setattr(meaning, "_casesearch", lambda: (_ for _ in ()).throw(ImportError("No module named 'lancedb'")))
    assert main(["search", "--db", db, "hot water"]) == 0               # as inside the case's box, which has no LanceDB
    out = capsys.readouterr().out
    assert "exact-word matches only" in out and "S6.1/B1" in out
    monkeypatch.undo()
    monkeypatch.setattr(meaning, "_embedder", lambda cfg: PlumbingEmbedder())
    assert main(["meaning", "off", "--db", db, "--who", "Andy"]) == 0
    assert main(["meaning", "status", "--db", db]) == 0
    assert "off" in capsys.readouterr().out
    assert os.path.isdir(d)                                             # switching off leaves the copy; nothing is deleted


def test_take_out_and_bring_back_on_the_command_line_bring_the_index_up_to_date_at_once(on, capsys):
    """No search has to happen first: the words leave the index (and its files) as the take-out finishes."""
    from arepo.cli import main
    db, con = on
    n = notes.add_note(con, kind="theory", title="Porch", body="The zqporchword tiles on the porch.", who="Andy")
    meaning.sync(con)
    sha = hidden.preview(con, [n])["preview_sha256"]
    assert main(["take-out", "--db", db, n, "--who", "Andy", "--why", "Out.", "--preview", sha]) == 0
    assert "Meaning search is up to date (1 taken out, 0 put in)." in capsys.readouterr().out
    ix = meaning._index(meaning.config(con))
    assert f"note:{n}" not in ix.groups() and ix.health()["marked_removed"] == 0
    assert main(["bring-back", "--db", db, n, "--who", "Andy", "--why", "Back."]) == 0
    assert "Meaning search is up to date (0 taken out, 1 put in)." in capsys.readouterr().out
    assert f"note:{n}" in meaning._index(meaning.config(con)).groups()


def test_take_out_on_the_command_line_says_nothing_about_meaning_search_when_it_is_off(sample_db, capsys):
    from arepo.cli import main
    db, _ = sample_db
    con = connect(db)
    n = notes.add_note(con, kind="theory", title="Porch", body="Tiles on the porch.", who="Andy")
    sha = hidden.preview(con, [n])["preview_sha256"]
    assert main(["take-out", "--db", db, n, "--who", "Andy", "--why", "Out.", "--preview", sha]) == 0
    assert "Meaning search" not in capsys.readouterr().out


def test_catch_up_never_raises_and_says_plainly_when_it_could_not(on, monkeypatch):
    db, con = on
    notes.add_note(con, kind="theory", title="Roof", body="A slate slipped.", who="Andy")
    monkeypatch.setattr(meaning, "sync", lambda *a, **k: (_ for _ in ()).throw(IndexError_("the model is down")))
    line = meaning.catch_up(con)
    assert "could NOT be brought up to date" in line and "arepo meaning sync" in line


def test_the_record_check_is_as_clean_after_setup_build_and_off_as_it_was_before(sample_db, plumbing, tmp_path):
    """Switching meaning search on writes one case setting and one line in the log; the record's own check must not mind."""
    from arepo.check import run_check
    db, _ = sample_db
    con = connect(db)
    before = run_check(con, files=False)[1]
    meaning.setup(con, who="Andy", base_url="http://x/v1", model="m", index_dir=str(tmp_path / "i"))
    meaning.build(con)
    search(con, "hot water plumber")
    assert run_check(con, files=False)[1] == before
    meaning.switch_off(con, who="Andy")
    assert run_check(con, files=False)[1] == before
