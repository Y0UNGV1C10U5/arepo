"""Taking things out of view (R101, Andy, 16 November 2026: "its my record my app, if i want something out we take it out").

Steps (b) and (c): the preview, which is a plain read, and the two changes, take-out and bring-back, each its own row in
taken_out and its own line in the log. Only the case's owner can do either; take-out needs the preview's fingerprint, still
matching the record; a why that repeats the thing's own words is refused (the log keeps a why for good). Made-up data only."""
import hashlib
import json
import os

import pytest

from arepo import drafts as dr
from arepo import fronts as fr
from arepo import notes as wb
from arepo.check import run_check
from arepo.cli import main
from arepo.db import ArepoError, connect
from arepo.movein import move_in

WHY = "Andy asked for it to go out of view: it was filed by mistake."


@pytest.fixture
def kept(lanes_db, monkeypatch):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    monkeypatch.setenv("AREPO_DB", lanes_db)
    return con, lanes_db


def _file_sha(path) -> str:
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def _note(con, title="Quokka ferry theory", body="The zorblax ferry schedule was altered after the tenant's complaint was received.", **kw):
    return wb.add_note(con, kind="lead", title=title, body=body, who="Hermes", **kw)


def _out(con, ids, why=WHY, who="Andy"):
    from arepo.hidden import preview, take_out
    ids = [ids] if isinstance(ids, str) else ids
    return take_out(con, ids, who=who, why=why, preview_sha256=preview(con, ids)["preview_sha256"])


# --------------------------------------------------------------------------------------------------------------- (c) the changes
def test_a_take_out_needs_the_preview_and_only_the_owner_and_not_the_things_own_words(kept):
    from arepo.hidden import hidden_ids, preview, take_out
    con, db = kept
    n = _note(con)
    fp = preview(con, [n])["preview_sha256"]
    with pytest.raises(ArepoError, match="preview"):                                    # none given
        take_out(con, [n], who="Andy", why=WHY, preview_sha256="")
    with pytest.raises(ArepoError, match="out of date"):                                # one for something else
        take_out(con, [n], who="Andy", why=WHY, preview_sha256="0" * 64)
    with pytest.raises(ArepoError, match="Only Andy"):                                  # not the owner
        take_out(con, [n], who="Hermes", why=WHY, preview_sha256=fp)
    with pytest.raises(ArepoError, match="repeats"):                                    # eight of its own words in a row
        take_out(con, [n], who="Andy", why="Remove it: the zorblax ferry schedule was altered after the tenant's complaint", preview_sha256=fp)
    with pytest.raises(ArepoError, match="repeats"):                                    # its whole title
        take_out(con, [n], who="Andy", why="Remove the quokka ferry theory note", preview_sha256=fp)
    with pytest.raises(ArepoError, match="Say why"):
        take_out(con, [n], who="Andy", why="  ", preview_sha256=fp)
    assert hidden_ids(con) == set() and con.execute("SELECT count(*) FROM taken_out").fetchone()[0] == 0
    take_out(con, [n], who="andy", why=WHY, preview_sha256=fp)                          # the owner, however he spells it
    assert hidden_ids(con) == {n}


def test_a_stale_preview_is_refused(kept):
    from arepo.hidden import preview, take_out
    con, db = kept
    n = _note(con)
    fp = preview(con, [n])["preview_sha256"]
    _note(con, title="Another", body="Anything written to the record after the preview makes it stale.")
    with pytest.raises(ArepoError, match="out of date"):
        take_out(con, [n], who="Andy", why=WHY, preview_sha256=fp)
    take_out(con, [n], who="Andy", why=WHY, preview_sha256=preview(con, [n])["preview_sha256"])


def test_each_change_is_its_own_row_and_its_own_log_line(kept):
    from arepo.hidden import bring_back, hidden_ids
    con, db = kept
    a, b = _note(con), _note(con, title="Second", body="A second made-up thought.")
    log0 = con.execute("SELECT count(*) FROM audit").fetchone()[0]
    _out(con, [a, b])
    rows = con.execute("SELECT * FROM taken_out ORDER BY seq").fetchall()
    assert [(r["item_id"], r["change"], r["kind"], r["by"], r["why"]) for r in rows] == \
        [(a, "out of view", "working note", "Andy", WHY), (b, "out of view", "working note", "Andy", WHY)]
    lines = con.execute("SELECT action, object_id FROM audit WHERE seq > ? ORDER BY seq", (log0,)).fetchall()
    assert [tuple(r) for r in lines] == [("take-out", a), ("take-out", b)]
    assert hidden_ids(con) == {a, b}
    words_then = rows[0]["words_sha256"]
    bring_back(con, a, who="Andy", why="It belongs after all.")
    assert hidden_ids(con) == {b}
    back = con.execute("SELECT * FROM taken_out WHERE item_id = ? ORDER BY seq", (a,)).fetchall()
    assert [r["change"] for r in back] == ["out of view", "brought back"] and back[1]["words_sha256"] == words_then   # kept whole
    assert con.execute("SELECT action, object_id FROM audit ORDER BY seq DESC LIMIT 1").fetchone()[0] == "bring-back"
    _out(con, a)                                                                       # and out again: a third row
    assert [r["change"] for r in con.execute("SELECT change FROM taken_out WHERE item_id = ? ORDER BY seq", (a,))] == \
        ["out of view", "brought back", "out of view"]


def test_bring_back_needs_the_owner_and_something_out(kept):
    from arepo.hidden import bring_back
    con, db = kept
    n = _note(con)
    with pytest.raises(ArepoError, match="isn't out of view"):
        bring_back(con, n, who="Andy", why="Nothing to bring back.")
    _out(con, n)
    with pytest.raises(ArepoError, match="Only Andy"):
        bring_back(con, n, who="Hermes", why="Trying.")
    with pytest.raises(ArepoError, match="Say why"):
        bring_back(con, n, who="Andy", why="")
    with pytest.raises(ArepoError, match="was taken out of view"):                      # taking out what is already out
        _out(con, n)


def test_only_an_untaken_suggestion_can_be_taken_out(kept):
    from arepo.hidden import preview
    con, db = kept
    from arepo import record
    p = record.propose_fact(con, date_text="2025-01-05", title="A made-up fact", body="Made up body.", sources=["C1"], proposed_by="Hermes")["proposal_id"]
    assert preview(con, [p])["items"][0]["kind"] == "suggestion"
    record.decide_proposal(con, p, accept=False, who="Andy", note="not right")
    with pytest.raises(ArepoError, match="already ticked or turned down"):
        preview(con, [p])


def test_the_command_line_does_it_end_to_end_and_the_check_stays_clean(kept, capsys):
    from arepo.hidden import hidden_ids
    con, db = kept
    n = _note(con)
    con.close()
    main(["take-out-preview", n])
    fp = [w for w in capsys.readouterr().out.split() if len(w) == 64][0]
    assert main(["take-out", n, "--who", "Andy", "--why", WHY, "--preview", fp]) == 0
    con = connect(db)
    assert hidden_ids(con) == {n}
    assert "out of view" in capsys.readouterr().out
    assert main(["bring-back", n, "--who", "Andy", "--why", "It belongs after all."]) == 0
    assert hidden_ids(connect(db)) == set()
    assert main(["take-out", n, "--who", "Hermes", "--why", WHY, "--preview", fp]) == 2
    assert "Only Andy" in capsys.readouterr().err
