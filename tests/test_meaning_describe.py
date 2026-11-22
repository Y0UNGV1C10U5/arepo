"""Page descriptions (contextual retrieval) in the meaning-search index.

A passage may carry a short description, written by an AI, that is searched together with its words so a question in other words
finds the page. It is never shown as the page, never a source, and it belongs only to the exact words it described. Made-up text
only; the embedder is the stand-in that matches shared words (casesearch.PlumbingEmbedder).
"""
import json
import os
import subprocess
import sys
import textwrap

import pytest

pytest.importorskip("lancedb")

from arepo import hidden, meaning, notes  # noqa: E402
from arepo.cli import main  # noqa: E402
from arepo.db import ArepoError, connect  # noqa: E402
from arepo.casesearch import PlumbingEmbedder, Passage, words_sha1  # noqa: E402
from arepo.search import search  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OLD_COMMIT = "1e125b7"      # the code before descriptions existed


class Counting(PlumbingEmbedder):
    def __init__(self):
        super().__init__()
        self.calls, self.texts, self.fail_on_call = 0, [], None

    def embed(self, texts):
        self.calls += 1
        if self.fail_on_call == self.calls:
            raise RuntimeError("the model stopped")
        self.texts += list(texts)
        return super().embed(texts)


@pytest.fixture
def emb(monkeypatch):
    e = Counting()
    monkeypatch.setattr(meaning, "_embedder", lambda cfg: e)
    return e


@pytest.fixture
def on(sample_db, emb, tmp_path):
    db, _ = sample_db
    con = connect(db)
    meaning.setup(con, who="Andy", base_url="http://127.0.0.1:1/v1", model="stand-in", index_dir=str(tmp_path / "index"))
    meaning.build(con)
    yield db, con
    con.close()


def _ix(con):
    return meaning._index(meaning.config(con))


def _ids(hits):
    return [h["id"] for h in hits]


def _note(con, word, title="Pipe", body=None):
    return notes.add_note(con, kind="theory", title=title, body=body or f"The {word} fitting under the sink was loose.", who="Andy")


def _line(ix_or_con, key, ctx, sha=None):
    ix = ix_or_con if hasattr(ix_or_con, "contexts") else _ix(ix_or_con)
    return json.dumps({"key": key, "ctx": ctx, "sha1": sha or ix.contexts()[key][0]})


def _file(tmp_path, lines, name="d.jsonl"):
    p = tmp_path / name
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(p)


def _row(con, key):
    return next(r for r in _ix(con).passages() if r["key"] == key)


# ---- a description finds a page the page's own words don't -------------------------------------------------------------------------

@pytest.mark.parametrize("q", ["zqleakword", "zqleakword under sink"])
def test_a_description_finds_a_page_by_words_and_by_blend_and_is_never_shown(on, q):
    db, con = on
    n = _note(con, "zqseepword")
    meaning.sync(con)
    assert not _ix(con).search(q.split()[0], limit=5, mode="words")        # its own words don't contain the question's
    meaning.describe_import(con, _write(con, [_line(con, f"note:{n}", "The page says a zqleakword happened below the sink.")]))
    for mode in ("words", "blend"):
        rows = _ix(con).search(q.split()[0], limit=5, mode=mode)
        assert rows and rows[0]["group"] == f"note:{n}"
        assert "zqleakword" not in rows[0]["passage"]                      # the passage is still the original text
    hits = search(con, q)
    h = next(x for x in hits if x["id"] == n)
    assert "zqleakword" not in json.dumps(h)                               # nor the snippet, nor anything in the hit
    assert "zqseepword" in h["snippet"]


def test_a_found_by_description_hit_has_no_description_in_find_either(on):
    db, con = on
    n = _note(con, "zqdripword")
    meaning.sync(con)
    meaning.describe_import(con, _write(con, [_line(con, f"note:{n}", "A zqmoistword trouble.")]))
    hits = meaning.find(con, "zqmoistword", None, 10, {}, {}, "x")
    assert n in _ids(hits) and "zqmoistword" not in json.dumps(hits)


def _write(con, lines):
    d = os.path.join(os.path.dirname(meaning.config(con)["dir"]), "lines-%d.jsonl" % len(os.listdir(os.path.dirname(meaning.config(con)["dir"]))))
    with open(d, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return d


# ---- the import ---------------------------------------------------------------------------------------------------------------------

def test_import_counts_applied_already_there_gone_changed_and_malformed(on, emb, tmp_path):
    db, con = on
    a, b, c = (_note(con, f"zqw{i}") for i in range(3))
    meaning.sync(con)
    ix = _ix(con)
    lines = [_line(ix, f"note:{a}", "About a."),
             _line(ix, f"note:{b}", "About b.", sha=words_sha1("some other words")),          # words changed
             _line(ix, f"note:{c}", "About c."),
             json.dumps({"key": "note:N-gone", "ctx": "x", "sha1": "0" * 40}),                  # passage gone
             "this is not json", "[1, 2]", json.dumps({"key": "note:x"}),
             json.dumps({"key": f"note:{a}", "ctx": 7, "sha1": "0" * 40}),
             json.dumps({"key": f"note:{a}", "ctx": "   \t ", "sha1": "0" * 40}),
             json.dumps({"key": f"note:{a}", "ctx": "\u200b\x00", "sha1": ix.contexts()[f"note:{a}"][0]}),
             "", "   "]
    p = _file(tmp_path, lines)
    assert meaning.describe_import(con, p) == {"applied": 2, "already_there": 0, "gone": 1, "words_changed": 1, "malformed": 6}
    assert _row(con, f"note:{a}")["context"] == "About a." and _row(con, f"note:{b}")["context"] == ""
    before = emb.calls
    assert meaning.describe_import(con, p) == {"applied": 0, "already_there": 2, "gone": 1, "words_changed": 1, "malformed": 6}
    assert emb.calls == before                                         # a second run re-embeds nothing


def test_the_embedding_input_has_the_description_and_the_old_input_without_one(on, emb):
    db, con = on
    n = _note(con, "zqembword", title="Fitting")
    meaning.sync(con)
    emb.texts.clear()
    meaning.describe_import(con, _write(con, [_line(con, f"note:{n}", "Says a thing.")]))
    assert emb.texts == [f"Fitting\nSays a thing.\n\n{_row(con, f'note:{n}')['text']}"]
    emb.texts.clear()
    _note(con, "zqplainword", title="Plain")
    meaning.sync(con)
    assert emb.texts == ["Plain\nThe zqplainword fitting under the sink was loose."]       # no description: exactly as before


def test_descriptions_are_cleaned_and_capped(on):
    db, con = on
    n = _note(con, "zqcleanword")
    meaning.sync(con)
    messy = "A\x00 page\u202e about\u200b   a\n\ttap\x07." + " x" * 400
    meaning.describe_import(con, _write(con, [_line(con, f"note:{n}", messy)]))
    got = _row(con, f"note:{n}")["context"]
    assert got.startswith("A page about a tap.") and len(got) <= 600 and got == got.strip()
    assert "\x00" not in got and "\u202e" not in got and "\u200b" not in got and "  " not in got and "\n" not in got
    assert len(got) == 600 or got.endswith("x")
    assert meaning.clean_description("y" * 900) == "y" * 600


def test_an_interrupted_import_keeps_the_first_batch_and_a_rerun_finishes(on, emb, monkeypatch, tmp_path):
    db, con = on
    ids = [_note(con, f"zqb{i}") for i in range(5)]
    meaning.sync(con)
    monkeypatch.setattr(meaning, "DESCRIBE_BATCH", 2)
    ix = _ix(con)
    p = _file(tmp_path, [_line(ix, f"note:{i}", f"Describes number {k}.") for k, i in enumerate(ids)])
    emb.fail_on_call = emb.calls + 2                                    # first batch embeds, the second raises
    with pytest.raises(RuntimeError):
        meaning.describe_import(con, p)
    done = [i for i in ids if _row(con, f"note:{i}")["context"]]
    assert done == ids[:2]
    h = _ix(con).health()
    assert (h["marked_removed"], h["removal_files"], h["versions"]) == (0, 0, 1)      # tidied even after the stop
    emb.fail_on_call = None
    assert meaning.describe_import(con, p) == {"applied": 3, "already_there": 2, "gone": 0, "words_changed": 0, "malformed": 0}
    assert all(_row(con, f"note:{i}")["context"] for i in ids)


def test_a_batch_is_never_more_than_256(on, emb, monkeypatch, tmp_path):
    db, con = on
    monkeypatch.setattr(meaning, "DESCRIBE_BATCH", 100000)
    ids = [_note(con, f"zqm{i}") for i in range(3)]
    meaning.sync(con)
    emb.calls = 0
    meaning.describe_import(con, _file(tmp_path, [_line(con, f"note:{i}", "d") for i in ids]))
    assert emb.calls == 1                                               # three at once is fine; the cap is applied in the code
    import inspect
    assert "min(int(DESCRIBE_BATCH), 256)" in inspect.getsource(meaning.describe_import)


def test_import_changes_the_index_and_never_the_record(on, tmp_path):
    import hashlib
    db, con = on
    n = _note(con, "zqrecword")
    meaning.sync(con)
    con.close()
    sha = lambda: hashlib.sha256(open(db, "rb").read()).hexdigest()
    before = sha()
    con = connect(db)
    meaning.describe_import(con, _write(con, [_line(con, f"note:{n}", "Something.")]))
    con.close()
    assert sha() == before


# ---- an index made before descriptions existed --------------------------------------------------------------------------------------

@pytest.fixture
def old_format(sample_db, emb, tmp_path):
    """An index made by the REAL previous code (git archive of the commit before this change, run in a subprocess)."""
    db, _ = sample_db
    con = connect(db)
    meaning.setup(con, who="Andy", base_url="http://127.0.0.1:1/v1", model="stand-in", index_dir=str(tmp_path / "oldindex"))
    src = tmp_path / "oldcode"
    src.mkdir()
    arch = subprocess.run(["git", "archive", OLD_COMMIT, "arepo"], cwd=REPO, capture_output=True, check=True).stdout
    subprocess.run(["tar", "-x", "-C", str(src)], input=arch, check=True)
    code = textwrap.dedent("""
        import sys
        from arepo import meaning
        from arepo.casesearch import PlumbingEmbedder
        from arepo.db import connect
        meaning._embedder = lambda cfg: PlumbingEmbedder()
        assert meaning.__file__.startswith(sys.argv[2]), meaning.__file__
        meaning.build(connect(sys.argv[1]))
    """)
    env = {**os.environ, "PYTHONPATH": str(src), "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, "-c", code, db, str(src)], cwd=str(src), env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    yield db, con
    con.close()


def test_the_old_format_index_really_is_old(old_format):
    db, con = old_format
    tbl = _ix(con)._table()
    assert "context" not in tbl.schema.names and "stext" not in tbl.schema.names
    assert [list(i.columns) for i in tbl.list_indices()] == [["text"]]


def test_an_old_format_index_works_for_search_sync_remove_status_groups_and_build(old_format, emb):
    db, con = old_format
    for mode in ("words", "meaning", "blend"):
        assert _ix(con).search("hot water", limit=5, mode=mode)[0]["passage"]
    state = {}
    assert "S6.1/B1" in _ids(search(con, "hot water plumber", state=state)) and state["mode"] == "words and meaning"
    st = meaning.status(con)
    assert st["behind"] == 0 and st["descriptions"] is None
    # one changed and one new thing
    keep = _note(con, "zqoldkeep", title="Keeps")
    meaning.sync(con)
    con.execute("UPDATE search_index SET text = 'The zqnewwords latch.' WHERE object_id = ?", (keep,))
    new = _note(con, "zqbrandnew", title="New")
    con.commit()
    assert meaning.sync(con) == {"added": 2, "removed": 1}
    assert not _ix(con).has_context()                                   # sync on an old index writes the old format
    assert {keep, new} <= set(_ids(search(con, "zqnewwords zqbrandnew")))
    assert set(_ix(con).groups()) >= {f"note:{keep}", f"note:{new}"}
    h = _ix(con).health()
    assert (h["marked_removed"], h["removal_files"], h["versions"]) == (0, 0, 1)
    hidden.take_out(con, [new], who="Andy", why="Out.", preview_sha256=hidden.preview(con, [new])["preview_sha256"])
    assert new not in _ids(search(con, "zqbrandnew")) and f"note:{new}" not in _ix(con).groups()
    assert _ix(con).remove([f"note:{keep}"]) == 1
    meaning.build(con)                                                  # a full rebuild of an old index makes the new format
    assert _ix(con).has_context() and meaning.status(con)["behind"] == 0


def test_importing_into_an_old_format_index_upgrades_it_in_place_and_search_finds_by_description(old_format, emb):
    db, con = old_format
    n = _note(con, "zqseepold")
    meaning.sync(con)
    before = {r["key"]: r for r in _ix(con).passages()}
    r = meaning.describe_import(con, _write(con, [_line(con, f"note:{n}", "A zqleakold problem.")]))
    assert r["applied"] == 1
    tbl = _ix(con)._table()
    assert {"context", "stext"} <= set(tbl.schema.names) and [list(i.columns) for i in tbl.list_indices()] == [["stext"]]
    assert n in _ids(search(con, "zqleakold"))
    assert _ix(con).search("zqleakold", mode="words")[0]["group"] == f"note:{n}"
    after = {r["key"]: r for r in _ix(con).passages()}
    assert set(after) == set(before) and all(after[k]["text"] == before[k]["text"] for k in before)
    assert sum(1 for r in after.values() if r["context"]) == 1
    h = _ix(con).health()
    assert (h["marked_removed"], h["removal_files"], h["versions"]) == (0, 0, 1)


# ---- descriptions survive upkeep and never outlive their words --------------------------------------------------------------------

def test_sync_drops_the_description_of_a_changed_group_and_keeps_the_others(on):
    db, con = on
    a, b = _note(con, "zqsyncaw"), _note(con, "zqsyncbw")
    meaning.sync(con)
    meaning.describe_import(con, _write(con, [_line(con, f"note:{a}", "About a zqdescaw."), _line(con, f"note:{b}", "About b zqdescbw.")]))
    con.execute("UPDATE search_index SET text = 'The zqchangedw fitting.' WHERE object_id = ?", (a,))
    con.commit()
    meaning.sync(con)
    assert _row(con, f"note:{a}")["context"] == "" and _row(con, f"note:{b}")["context"] == "About b zqdescbw."
    assert a not in _ids(search(con, "zqdescaw")) and b in _ids(search(con, "zqdescbw"))


def test_sync_keeps_the_description_when_only_the_title_changed(on, emb):
    db, con = on
    a = _note(con, "zqtitleaw")
    meaning.sync(con)
    meaning.describe_import(con, _write(con, [_line(con, f"note:{a}", "About a zqtitledescw.")]))
    con.execute("UPDATE search_index SET title = 'A new zqnewtitlew name' WHERE object_id = ?", (a,))
    con.commit()
    emb.texts.clear()
    assert meaning.sync(con)["added"] == 1
    row = _row(con, f"note:{a}")
    assert row["context"] == "About a zqtitledescw." and "zqnewtitlew" in row["title"]
    assert any("zqnewtitlew" in t and "About a zqtitledescw.\n\n" in t for t in emb.texts)      # embedded again with the description
    assert a in _ids(search(con, "zqtitledescw"))                                              # and word search still finds it by it


def test_build_carries_descriptions_for_identical_text_and_drops_them_for_changed_text(on):
    db, con = on
    a, b = _note(con, "zqbuildaw"), _note(con, "zqbuildbw")
    meaning.sync(con)
    meaning.describe_import(con, _write(con, [_line(con, f"note:{a}", "About a zqkeepaw."), _line(con, f"note:{b}", "About b zqlosebw.")]))
    con.execute("UPDATE search_index SET text = 'The zqrewrittenw fitting.' WHERE object_id = ?", (b,))
    con.commit()
    meaning.build(con)
    assert _row(con, f"note:{a}")["context"] == "About a zqkeepaw." and _row(con, f"note:{b}")["context"] == ""
    assert a in _ids(search(con, "zqkeepaw"))
    assert "zqlosebw" not in b"".join(open(os.path.join(d, f), "rb").read() for d, _, fs in os.walk(_ix(con).s.index_dir) for f in fs).decode("latin-1")


def _all_bytes(folder):
    out = b""
    for d, _, fs in os.walk(folder):
        for f in fs:
            out += open(os.path.join(d, f), "rb").read()
    return out


def test_a_removed_groups_description_is_left_in_no_file_of_the_index(on):
    """Like the passage-text check: marked-as-removed rows still hold their words in the files; descriptions must not linger either."""
    db, con = on
    n = _note(con, "zqremovalbody")
    keep = _note(con, "zqotherbody")
    meaning.sync(con)
    meaning.describe_import(con, _write(con, [_line(con, f"note:{n}", "A zqplantedword leak."), _line(con, f"note:{keep}", "A zqstayword story.")]))
    folder = _ix(con).s.index_dir
    assert b"zqplantedword" in _all_bytes(folder)                       # the scan can see it while it is there
    hidden.take_out(con, [n], who="Andy", why="Out.", preview_sha256=hidden.preview(con, [n])["preview_sha256"])
    meaning.sync(con)                                                   # what the take-out command does at once
    assert f"note:{n}" not in _ix(con).groups()
    blob = _all_bytes(folder)
    assert b"zqplantedword" not in blob and b"zqremovalbody" not in blob
    assert b"zqstayword" in blob                                        # the neighbour's description is untouched
    h = _ix(con).health()
    assert (h["marked_removed"], h["removal_files"], h["versions"]) == (0, 0, 1)
    assert n not in _ids(search(con, "zqplantedword"))


def test_a_changed_groups_old_description_is_gone_from_every_file_after_sync(on):
    db, con = on
    n = _note(con, "zqwasbody")
    meaning.sync(con)
    meaning.describe_import(con, _write(con, [_line(con, f"note:{n}", "A zqoldplanted leak.")]))
    con.execute("UPDATE search_index SET text = 'The zqnowbody fitting.' WHERE object_id = ?", (n,))
    con.commit()
    meaning.sync(con)
    assert b"zqoldplanted" not in _all_bytes(_ix(con).s.index_dir)


# ---- export, todo, status -----------------------------------------------------------------------------------------------------------

def test_export_then_import_into_a_fresh_index_reproduces_the_descriptions(on, emb, tmp_path):
    db, con = on
    a, b = _note(con, "zqexpaw"), _note(con, "zqexpbw")
    meaning.sync(con)
    meaning.describe_import(con, _write(con, [_line(con, f"note:{a}", "Alpha zqexpdesc."), _line(con, f"note:{b}", "Beta.")]))
    out = str(tmp_path / "exp.jsonl")
    assert meaning.describe_export(con, out) == 2
    rows = [json.loads(x) for x in open(out, encoding="utf-8")]
    assert {r["key"] for r in rows} == {f"note:{a}", f"note:{b}"} and all(set(r) == {"key", "ctx", "sha1"} for r in rows)
    meaning.setup(con, who="Andy", base_url="http://127.0.0.1:1/v1", model="stand-in", index_dir=str(tmp_path / "fresh"))
    meaning.build(con)
    assert _ix(con).description_counts("ocr") is None and all(not r["context"] for r in _ix(con).passages())
    assert meaning.describe_import(con, out)["applied"] == 2
    assert _row(con, f"note:{a}")["context"] == "Alpha zqexpdesc." and _row(con, f"note:{b}")["context"] == "Beta."
    assert a in _ids(search(con, "zqexpdesc"))


def test_export_and_todo_refuse_to_overwrite(on, tmp_path):
    db, con = on
    p = tmp_path / "there.jsonl"
    p.write_text("keep me")
    with pytest.raises(ArepoError, match="already exists"):
        meaning.describe_export(con, str(p))
    with pytest.raises(ArepoError, match="already exists"):
        meaning.describe_todo(con, str(p))
    assert p.read_text() == "keep me"


def test_todo_lists_only_passages_of_the_kind_without_a_description_in_key_order(on, tmp_path):
    db, con = on
    for oid, text in (("O0002.2", "Second page words."), ("O0001.1", "First page words."), ("O0003.3", "Third page words.")):
        con.execute("INSERT INTO search_index(kind, object_id, title, text) VALUES ('ocr', ?, ?, ?)", (oid, "Read page " + oid, text))
    con.commit()
    meaning.sync(con)
    meaning.describe_import(con, _write(con, [_line(con, "ocr:O0002.2", "A second page.")]))
    out = str(tmp_path / "todo.jsonl")
    assert meaning.describe_todo(con, out) == 2
    rows = [json.loads(x) for x in open(out, encoding="utf-8")]
    assert [r["key"] for r in rows] == ["ocr:O0001.1", "ocr:O0003.3"]
    assert set(rows[0]) == {"key", "kind", "document", "page", "title", "text", "sha1"}
    assert rows[0]["sha1"] == words_sha1("First page words.") and rows[0]["kind"] == "ocr"
    other = str(tmp_path / "todo-fact.jsonl")
    n = meaning.describe_todo(con, other, "fact")
    assert n > 0 and {json.loads(x)["kind"] for x in open(other, encoding="utf-8")} == {"fact"}


def test_status_line_without_and_with_descriptions(on, capsys):
    db, con = on
    for i in range(3):
        con.execute("INSERT INTO search_index(kind, object_id, title, text) VALUES ('ocr', ?, 'Read page', ?)", (f"O{i}", f"Words of page {i}."))
    con.commit()
    meaning.sync(con)
    assert meaning.status(con)["descriptions"] is None
    assert main(["meaning", "status", "--db", db]) == 0
    assert "descriptions: the index has none yet" in capsys.readouterr().out
    meaning.describe_import(con, _write(con, [_line(con, "ocr:O1", "Page one.")]))
    assert meaning.status(con)["descriptions"] == {"described": 1, "of": 3}
    assert main(["meaning", "status", "--db", db]) == 0
    assert "descriptions: 1 of 3 machine-read pages" in capsys.readouterr().out


def test_the_command_line_import_export_todo(on, capsys, tmp_path):
    db, con = on
    n = _note(con, "zqcliword")
    meaning.sync(con)
    p = _file(tmp_path, [_line(con, f"note:{n}", "Cli description."), "garbage"])
    assert main(["meaning", "describe", "--db", db, "--import", p]) == 0
    assert "1 put in, 0 already there, 0 skipped because the passage is gone, 0 skipped because its words changed, 1 skipped as malformed" in capsys.readouterr().out
    out = str(tmp_path / "e.jsonl")
    assert main(["meaning", "describe", "--db", db, "--export", out]) == 0
    assert "Wrote 1 descriptions" in capsys.readouterr().out
    assert main(["meaning", "describe", "--db", db, "--todo", str(tmp_path / "t.jsonl"), "--kind", "theory"]) == 0
    capsys.readouterr()
    assert main(["meaning", "describe", "--db", db]) != 0
    assert "exactly one of" in capsys.readouterr().err
    assert main(["meaning", "describe", "--db", db, "--export", out]) != 0
    assert "already exists" in capsys.readouterr().err


# ---- find: collapse on the original words, the reranker reads description + words ---------------------------------------------------

def test_the_collapse_stays_on_the_original_words_and_the_reranker_reads_description_and_words(on, emb):
    from test_meaning_rerank import _set_rerank, scoring, Fake
    db, con = on
    same = "The zqcopyword gauge reading is high at the boiler."
    ids = [notes.add_note(con, kind="theory", title=f"Copy {i}", body=same, who="Andy") for i in range(2)]
    other = notes.add_note(con, kind="theory", title="Other", body="A zqcopyword different note about taps.", who="Andy")
    meaning.sync(con)
    # different descriptions, same words: still ONE hit, the other copy listed
    meaning.describe_import(con, _write(con, [_line(con, f"note:{ids[0]}", "First copy zqdescone."), _line(con, f"note:{ids[1]}", "Second copy zqdesctwo.")]))
    hits = meaning.find(con, "zqcopyword gauge", None, 10, {}, {}, "x")
    assert sum(1 for h in hits if h["id"] in ids) == 1
    kept = next(h for h in hits if h["id"] in ids)
    assert [o["id"] for o in kept["same_words_in"]] == [i for i in ids if i != kept["id"]]
    f = Fake(scoring(lambda q, docs: [1.0] * len(docs)))
    try:
        _set_rerank(con, base_url=f.url)
        st = {}
        meaning.find(con, "zqcopyword gauge", None, 10, st, {}, "x")
        assert st["rerank"] == "used"
        docs = f.seen[0]["documents"]
        described = [d for d in docs if "zqdescone" in d or "zqdesctwo" in d]
        assert len(described) == 1 and described[0].endswith("\n\n" + same)
        assert described[0].startswith({ids[0]: "First copy zqdescone.", ids[1]: "Second copy zqdesctwo."}[kept["id"]])      # the kept copy's own
        assert any(d == "A zqcopyword different note about taps." for d in docs)      # no description: just the words
    finally:
        f.close()
