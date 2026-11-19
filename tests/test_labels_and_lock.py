"""Andy, 11 November 2026, on the record's tidy-up: "unfilled means gone", and "keep the original labels".

The lock: nothing done through the plug can take an item out of play. Marking a note parked, a dead end, done, in the record or
merged; marking evidence held; changing a front's aim or state; superseding a ruling; dropping a decision. Each is refused with
the command that does it, and only the command line does it, which the record guard puts to him first.

The labels: each moved-in note and evidence item carries the old record's own words for where it stands, set once and never
changed, and every list shows everything by default. A record moved in before labels existed gets them from its own words, and
the evidence rows the move marked held on a guess (the old ledger has no status column) come back into play. Made-up data only."""
import asyncio
import json
import sqlite3

import pytest

from arepo import evidence as ev
from arepo import fronts as fr
from arepo import joins
from arepo import labels as lb
from arepo import notes as wb
from arepo.check import run_check
from arepo.cli import main
from arepo.db import ArepoError, connect, migrate
from arepo.movein import move_in
from conftest import make_old_db

RULE = "nothing leaves his sight without his yes"


def _call(server, tool, **args):
    res = asyncio.run(server.call_tool(tool, args))
    return json.loads(res.content[0].text)


def _version(con, table, key, ident):
    return con.execute(f"SELECT version FROM {table} WHERE {key} = ?", (ident,)).fetchone()[0]


# ---------------------------------------------------------------------------------------------------------------- the lock
def test_a_note_leaves_play_only_on_andys_yes(lanes_db):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    n = wb.add_note(con, kind="lead", title="Ask the plumber", body="Did he see the heater?", who="Hermes")
    for status in ("parked", "dead end", "done", "in record"):
        with pytest.raises(ArepoError, match=RULE) as e:
            wb.update_note(con, n, who="Hermes", why="went nowhere", status=status)
        assert f'arepo note-edit {n} --status "{status}"' in str(e.value)
        assert _version(con, "notes", "note_id", n) == 1 and wb.open_note(con, n)["status"] == "open"   # nothing changed
    wb.update_note(con, n, who="Hermes", why="working it", status="working")                          # in play stays free
    wb.update_note(con, n, who="Andy", why="his yes: nothing came of it", status="dead end", ticked=True)
    wb.update_note(con, n, who="Hermes", why="a new letter mentions it", status="open")                # back into play is free
    other = wb.add_note(con, kind="lead", title="Ask the plumber again", body="Same lead.", who="Hermes")
    with pytest.raises(ArepoError, match=RULE) as e:
        wb.merge_notes(con, other, n, who="Hermes", why="duplicate")
    assert f"arepo note-merge {other} {n}" in str(e.value) and wb.open_note(con, other)["status"] == "open"


def test_evidence_fronts_rulings_and_decisions_leave_play_only_on_andys_yes(lanes_db):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    with pytest.raises(ArepoError, match=RULE) as e:
        ev.update_evidence(con, "L2", who="Hermes", why="the invoice came", state="held", settled_by="SMP000004")
    assert 'arepo evidence-edit L2 --state held' in str(e.value) and "--settled-by SMP000004" in str(e.value)
    assert ev.open_evidence(con, "L2")["state"] == "not held"
    ev.update_evidence(con, "L2", who="Hermes", why="asked again", state="asked for")                 # in play: free
    ev.update_evidence(con, "L2", who="Hermes", why="settled by the invoice", settled_by="SMP000004")  # naming what settles it: free

    with pytest.raises(ArepoError, match="changes what FR1 is for"):
        fr.update_front(con, "FR1", who="Hermes", why="sharper", aim="Get the hot water fixed")
    with pytest.raises(ArepoError, match="takes FR2 out of play"):
        fr.update_front(con, "FR2", who="Hermes", why="waiting", state="paused")
    v = _version(con, "fronts", "front_id", "FR1")
    fr.update_front(con, "FR1", who="Hermes", why="the plumber came", position="The plumber came once.", win_if="A repair order")
    assert _version(con, "fronts", "front_id", "FR1") == v + 1                                        # where it stands: free
    fr.update_front(con, "FR1", who="Andy", why="his words", aim="Get the hot water fixed", ticked=True)

    r1 = joins.add_ruling(con, title="No numbers first", words="Never name a number first.", who="Andy", ticked=True)["ruling_id"]
    r2 = joins.add_ruling(con, title="Numbers after the hearing", words="Made up: replaced.", who="Andy", ticked=True)["ruling_id"]
    with pytest.raises(ArepoError, match=RULE) as e:
        joins.update_ruling(con, r1, who="Hermes", why="replaced", superseded_by=r2)
    assert f"arepo ruling-edit {r1} --status superseded --superseded-by {r2}" in str(e.value)
    assert joins.open_ruling(con, r1)["status"] == "in force"
    q = joins.add_decision(con, question="Move the hearing?", who="Hermes")["decision_id"]
    with pytest.raises(ArepoError, match=RULE):
        joins.update_decision(con, q, who="Hermes", why="moot", status="dropped")
    assert run_check(con)[1] == 0


def test_the_command_line_does_it_and_the_plug_does_not(lanes_db):
    from arepo.plug import build_server
    con = connect(lanes_db)
    move_in(con, who="Andy")
    n = wb.add_note(con, kind="lead", title="Ask the plumber", body="Did he see the heater?", who="Hermes")
    con.close()
    srv = build_server(lanes_db)
    for tool, args in (("update_note", {"note_id": n, "status": "dead end"}), ("update_evidence", {"item_id": "L2", "state": "held"}),
                       ("update_front", {"front_id": "FR1", "aim": "Something else"})):
        out = _call(srv, tool, why="x", filed_by="Hermes", **args)
        assert "result" not in out and RULE in out["error"], tool
    from arepo.plug import INSTRUCTIONS
    assert "30. Nothing leaves the person's sight without their yes." in INSTRUCTIONS and "31. A moved-in note" in INSTRUCTIONS
    main(["note-edit", n, "--db", lanes_db, "--status", "dead end", "--who", "Andy", "--why", "his yes in chat"])
    main(["evidence-edit", "L2", "--db", lanes_db, "--state", "held", "--who", "Andy", "--why", "his yes in chat"])
    main(["front-edit", "FR2", "--db", lanes_db, "--state", "paused", "--who", "Andy", "--why", "his yes in chat"])
    con = connect(lanes_db)
    assert wb.open_note(con, n)["status"] == "dead end" and ev.open_evidence(con, "L2")["state"] == "held"
    assert fr.open_front(con, "FR2")["state"] == "paused" and run_check(con)[1] == 0


# -------------------------------------------------------------------------------------------------------------- the labels
def test_lists_show_everything_with_the_old_records_own_words(lanes_db, capsys):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    main(["notes", "--db", lanes_db, "--kind", "theory"])
    main(["evidence", "--db", lanes_db])
    shown = capsys.readouterr().out
    assert "(old record: REJECTED 1/3)" in shown and "(old record: LOCATED)" in shown and "L4–L5" in shown
    notes = {n["title"].split(" — ")[0]: n for n in wb.list_notes(con, kind="theory")["notes"]}
    assert notes["T2"]["status"] == "dead end" and notes["T2"]["label"] == "REJECTED 1/3"     # listed by default, with his words
    assert notes["T3"]["status"] == "parked" and notes["T3"]["label"] == "SUPERSEDED by T1"
    assert wb.open_note(con, notes["T2"]["note_id"])["label"] == "REJECTED 1/3"
    items = {e["item_id"]: e for e in ev.list_evidence(con)["items"]}
    assert set(items) == {"LN1", "L1", "L2", "L3", "L4–L5", "L6"}
    assert items["L3"]["label"] == "LOCATED" and items["L3"]["state"] == "not sorted" and items["L4–L5"]["label"] is None
    assert ev.open_evidence(con, "L1")["label"] == "HELD"
    wb.update_note(con, notes["T1"]["note_id"], who="Hermes", why="reworded", body="New words.")
    assert wb.open_note(con, notes["T1"]["note_id"])["label"] == "ADOPTED 4D.2"                 # a new version keeps its label
    for sql in ("UPDATE labels SET words = 'x'", "DELETE FROM labels",
                f"INSERT OR REPLACE INTO labels VALUES ('L1', 'x', 'y', 'z', 'w')"):
        with pytest.raises(sqlite3.DatabaseError):
            con.execute(sql)
    con.rollback()
    assert lb.label_of(con, "L1") == "HELD" and run_check(con)[1] == 0


def test_a_record_moved_in_before_labels_gets_them_and_its_guesses_back_in_play(lanes_db, monkeypatch):
    # Move in the way the earlier Arepo did: a found word made a row held, and nothing kept the old words as labels.
    with monkeypatch.context() as m:
        m.setattr(ev, "has_status_column", lambda part: True)
        m.setattr(ev, "add_label", lambda *a, **k: False)
        m.setattr(wb, "add_label", lambda *a, **k: False)
        con = connect(lanes_db)
        move_in(con, who="Andy")
    assert {e: ev.open_evidence(con, e)["state"] for e in ("L1", "L3")} == {"L1": "held", "L3": "held"}
    assert con.execute("SELECT count(*) FROM labels").fetchone()[0] == 0
    dry = lb.labels_from_legacy(con, who="Claude (build session)", dry_run=True)
    assert dry["back_in_play"] == ["L1", "L3"] and dry["evidence"] == 4 and dry["theories"] == 4
    assert con.execute("SELECT count(*) FROM labels").fetchone()[0] == 0 and ev.open_evidence(con, "L1")["state"] == "held"
    done = lb.labels_from_legacy(con, who="Claude (build session)")
    assert done["labels"] == 8 and done["back_in_play"] == ["L1", "L3"]
    l1 = ev.open_evidence(con, "L1", history=True)
    assert l1["state"] == "not sorted" and l1["label"] == "HELD" and l1["version"] == 2 and "back in play" in l1["why"]
    assert l1["versions"][0]["state"] == "held"                                                   # the move's guess is kept, as history
    assert ev.open_evidence(con, "L6")["label"] == "NOT HELD · HELD" and ev.open_evidence(con, "L2")["state"] == "not held"
    again = lb.labels_from_legacy(con, who="Claude (build session)")
    assert again["labels"] == 0 and again["back_in_play"] == []                                   # running it twice changes nothing
    assert run_check(con)[1] == 0


def test_a_version_8_record_comes_up_to_9_and_takes_its_labels(lanes_db, tmp_path):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    con.close()
    old = make_old_db(lanes_db, str(tmp_path / "v8.db"), "8")
    raw = sqlite3.connect(old)
    assert not raw.execute("SELECT 1 FROM sqlite_master WHERE name = 'labels'").fetchone()
    raw.close()
    assert "up to version 12" in migrate(old, who="test")
    con = connect(old)
    names = lambda c: {(r[0], r[1]) for r in c.execute("SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}
    assert names(con) == names(connect(str(tmp_path / "fresh.db"), create=True))   # exactly what a new record has, triggers too
    assert con.execute("SELECT count(*) FROM labels").fetchone()[0] == 0
    rep = lb.labels_from_legacy(con, who="test")
    assert rep["labels"] == 8 and lb.label_of(con, "L3") == "LOCATED" and run_check(con)[1] == 0
