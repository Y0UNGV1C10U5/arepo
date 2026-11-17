"""Taking a thing off a front (Fable's feedback, version 4; the register's R82).

Andy, 11 November 2026, when a take-off was first put to him: "why would we unfile anything". So nothing comes off a front by
itself: the link a thing hangs by is kept as it was made. When he does decide that something no longer belongs on a front,
that is his decision, and it is recorded as its own change. The plug can't do it; the command line does (`arepo take-off`), and
the record guard puts it to him first. The link stays, so the history still shows it was there, and the take-off says when, on
whose word and why. Hanging it back on needs no yes.

Before this, nothing could come off a front, except a draft: the plug could move a draft to another front, taking it off the
one it was on, without asking. Made-up data only."""
import asyncio
import json
import shlex
import sqlite3

import pytest

from arepo import drafts as dr
from arepo import evidence as ev
from arepo import fronts as fr
from arepo import joins
from arepo import notes as wb
from arepo.check import run_check
from arepo.cli import main
from arepo.db import ArepoError, connect, migrate
from arepo.movein import move_in
from arepo.review import review
from conftest import make_old_db

RULE = "nothing leaves his sight without his yes"


def _call(server, tool, **args):
    res = asyncio.run(server.call_tool(tool, args))
    return json.loads(res.content[0].text)


def _command(err) -> list:
    """The command a refusal gives, as words for main()."""
    text = str(err.value) if hasattr(err, "value") else str(err)
    words = shlex.split(text.split("run `", 1)[1].split("`", 1)[0])
    assert words[0] == "arepo"
    return words[1:]


@pytest.fixture
def moved(lanes_db, monkeypatch):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    monkeypatch.setenv("AREPO_DB", lanes_db)        # as in Hermes's box: the command line finds the record the plug reads
    return con, lanes_db


def _on(con, front_id) -> set:
    """Everything a front's page shows as on it."""
    on = fr.open_front(con, front_id)["on_this_front"]
    return ({n["note_id"] for n in on["notes"]} | {e["item_id"] for e in on["evidence_wanted"]}
            | {d["draft_id"] for d in on["drafts"]} | {r["id"] for r in on["rests_on"]})


# ---------------------------------------------------------------------------------------------------- drafts, as they were
def test_a_draft_comes_off_its_front_only_on_andys_yes(moved):
    con, db = moved
    d = dr.add_draft(con, title="Letter to the manager", kind="letter", who="Hermes", front_id="FR1")["draft_id"]
    for attempt in (lambda: dr.update_draft(con, d, who="Hermes", why="belongs with the notices", front_id="FR2"),
                    lambda: fr.hang_on_front(con, "FR2", [d], who="Hermes")):
        with pytest.raises(ArepoError, match=RULE) as e:
            attempt()
        assert f"takes {d} off FR1" in str(e.value) and f"arepo draft-edit {d} --front FR2" in str(e.value)
        row = dr.open_draft(con, d)
        assert (row["front_id"], row["version"]) == ("FR1", 1)                    # nothing changed
    main(_command(e))                                                             # the command it gives runs as given
    d1 = dr.open_draft(con, d, history=True)
    assert d1["front_id"] == "FR2" and [v["front_id"] for v in d1["versions"]] == ["FR1", "FR2"]
    gone = {t["id"]: t for t in fr.open_front(con, "FR1")["taken_off"]}
    assert gone[d]["by"] == "Andy" and gone[d]["now_on"] == "FR2"                 # FR1's page says where it went, and on whose word

    loose = dr.add_draft(con, title="Notes for the hearing", kind="other", who="Hermes")["draft_id"]
    fr.hang_on_front(con, "FR1", [loose], who="Hermes")                           # a draft on no front goes on one freely
    dr.update_draft(con, loose, who="Hermes", why="a motion after all", kind="motion", front_id="FR1")   # its own front: free
    assert dr.open_draft(con, loose)["front_id"] == "FR1" and run_check(con)[1] == 0


# --------------------------------------------------------------------------------------------------------- the take-off
def test_andy_takes_a_thing_off_a_front_and_it_is_recorded_as_its_own_change(moved):
    con, db = moved
    lead = wb.add_note(con, kind="lead", title="Ask the plumber", body="Made up: did he see the heater?", who="Hermes",
                       next_move="Call him", links=["FR1"])
    d = dr.add_draft(con, title="Letter to the manager", kind="letter", who="Hermes", front_id="FR1")["draft_id"]
    q = joins.add_decision(con, question="Made up: move the hearing?", who="Hermes", fronts=["FR1"])["decision_id"]
    fr.hang_on_front(con, "FR1", ["L2", "F0001"], who="Hermes")
    things = [lead, "L2", d, q, "F0001"]
    before = _on(con, "FR1")
    assert set(things) - {q} <= before and joins.open_decision(con, q)["fronts"] == ["FR1"]   # a decision shows in the brief
    why = "Made up: they belong with the notices, not the repairs"

    with pytest.raises(ArepoError, match=RULE) as e:                              # the plug's way in: refused, nothing changed
        fr.take_off_front(con, "FR1", things, who="Hermes", why=why)
    assert f'arepo take-off FR1 {" ".join(things)} --who "Andy" --why "{why}"' in str(e.value)
    assert _on(con, "FR1") == before and con.execute("SELECT count(*) FROM front_changes").fetchone()[0] == 0
    main(_command(e))                                                             # on his yes, the command line does it

    assert not set(things) & _on(con, "FR1")
    f = fr.open_front(con, "FR1")
    gone = {t["id"]: t for t in f["taken_off"]}
    assert set(gone) == set(things) and {(t["by"], t["why"] if t["is"] != "draft" else why) for t in gone.values()} == {("Andy", why)}
    assert gone[lead]["is"] == "note" and gone["F0001"]["is"] == "fact"
    # The links are kept as they were made, so the history still shows each was there.
    assert con.execute("SELECT 1 FROM note_links WHERE note_id = ? AND target_id = 'FR1'", (lead,)).fetchone()
    assert con.execute("SELECT 1 FROM lane_links WHERE from_id = 'FR1' AND target_id = 'F0001'").fetchone()
    for sql in ("DELETE FROM note_links", "UPDATE front_changes SET why = 'x'", "DELETE FROM front_changes",
                "INSERT OR REPLACE INTO front_changes(seq, front_id, item_id, change, changed_at, changed_by, why) "
                "SELECT seq, front_id, item_id, 'put back', changed_at, changed_by, why FROM front_changes"):
        with pytest.raises(sqlite3.DatabaseError):
            con.execute(sql)
    con.rollback()
    assert dr.open_draft(con, d, history=True)["versions"][0]["front_id"] == "FR1"

    # Every place that says what's on a front agrees.
    n = wb.open_note(con, lead)
    assert n["on_fronts"] == [] and [t["front"] for t in n["taken_off"]] == ["FR1"]
    assert lead not in {x["note_id"] for x in wb.list_notes(con, front="FR1")["notes"]}
    assert ev.open_evidence(con, "L2")["on_fronts"] == [] and joins.open_decision(con, q)["fronts"] == []
    assert next(x for x in ev.list_evidence(con)["items"] if x["item_id"] == "L2")["on_fronts"] == []
    counted = next(x for x in fr.list_fronts(con)["fronts"] if x["front_id"] == "FR1")
    assert counted["drafts"] == 0 and counted["live_notes"] == len([x for x in fr.open_front(con, "FR1")["on_this_front"]["notes"]
                                                                    if x["status"] in ("open", "working")])
    loose = review(con, limit=100)["not_on_a_front"]
    assert lead in {x["note_id"] for x in loose["notes"]["items"]} and d in {x["draft_id"] for x in loose["drafts"]["items"]}
    assert "L2" in {x["item_id"] for x in loose["evidence_wanted"]["items"]}
    assert q in {x["decision_id"] for x in joins.brief(con)["decisions_owed_on_no_front"]}
    assert run_check(con)[1] == 0

    # Hanging one back on needs no yes, and is recorded too.
    assert fr.hang_on_front(con, "FR1", [lead, "F0001"], who="Hermes")["hung"] == [lead]
    assert {lead, "F0001"} <= _on(con, "FR1") and lead not in {t["id"] for t in fr.open_front(con, "FR1")["taken_off"]}
    assert [r["change"] for r in con.execute("SELECT change FROM front_changes WHERE item_id = ? ORDER BY seq", (lead,))] == \
        ["taken off", "put back"]
    assert run_check(con)[1] == 0


def test_only_what_is_on_the_front_comes_off_and_all_of_it_or_none(moved):
    con, db = moved
    lead = wb.add_note(con, kind="lead", title="Ask the plumber", body="Made up.", who="Hermes", links=["FR1"])
    fr.hang_on_front(con, "FR1", ["L2"], who="Hermes")
    with pytest.raises(ArepoError, match="L3 isn't on FR1") as e:                  # L3 never hung there: nothing comes off
        fr.take_off_front(con, "FR1", [lead, "L3"], who="Andy", why="Made up.", ticked=True)
    assert "Nothing was changed" in str(e.value) and {lead, "L2"} <= _on(con, "FR1")
    with pytest.raises(ArepoError, match="top of the lane"):
        fr.take_off_front(con, "FR3", [lead], who="Andy", why="Made up.", ticked=True)
    with pytest.raises(ArepoError, match="why"):
        fr.take_off_front(con, "FR1", [lead], who="Andy", why=" ", ticked=True)
    fr.take_off_front(con, "FR1", ["L2"], who="Andy", why="Made up: wrong front.", ticked=True)
    with pytest.raises(ArepoError, match=r"L2 was taken off FR1 .* by Andy"):        # once off, it says so
        fr.take_off_front(con, "FR1", ["L2"], who="Andy", why="Made up.", ticked=True)
    assert run_check(con)[1] == 0


def test_a_take_off_written_outside_arepo_is_caught_by_the_check(moved):
    con, db = moved
    fr.hang_on_front(con, "FR1", ["L2"], who="Hermes")
    con.execute("INSERT INTO front_changes(front_id, item_id, change, changed_at, changed_by, why) "
                "VALUES ('FR1', 'L2', 'taken off', '2026-11-16T00:00:00+00:00', 'Andy', 'Made up: not through Arepo')")
    con.commit()
    report, blocking, _ = run_check(con)
    assert blocking and "L2 taken off FR1" in report and "not in the log" in report


# ---------------------------------------------------------------------------------------------------- the plug and the CLI
def test_the_plug_cannot_take_anything_off_a_front(moved):
    from arepo.plug import INSTRUCTIONS, build_server
    con, db = moved
    lead = wb.add_note(con, kind="lead", title="Ask the plumber", body="Made up.", who="Hermes", links=["FR1"])
    d = dr.add_draft(con, title="Letter", kind="letter", who="Hermes", front_id="FR1")["draft_id"]
    con.close()
    srv = build_server(db)
    for tool, args in (("update_draft", {"draft_id": d, "why": "x", "front_id": "FR2"}),
                       ("hang_on_front", {"front_id": "FR2", "ids": [d]})):
        out = _call(srv, tool, filed_by="Hermes", **args)
        assert "result" not in out and RULE in out["error"] and "run `arepo " in out["error"], tool
    assert "arepo take-off" in INSTRUCTIONS and "taking anything off a front" in INSTRUCTIONS
    main(["take-off", "FR1", lead, "--db", db, "--who", "Andy", "--why", "Made up: his yes in chat"])
    con = connect(db)
    assert lead not in _on(con, "FR1") and run_check(con)[1] == 0


def test_a_version_9_record_comes_up_to_10_with_nothing_taken_off(lanes_db, tmp_path):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    wb.add_note(con, kind="lead", title="Ask the plumber", body="Made up.", who="Hermes", links=["FR1"])
    con.close()
    old = make_old_db(lanes_db, str(tmp_path / "v9.db"), "9")
    raw = sqlite3.connect(old)
    assert not raw.execute("SELECT 1 FROM sqlite_master WHERE name = 'front_changes'").fetchone()
    raw.close()
    assert "up to version 11" in migrate(old, who="test")
    con = connect(old)
    names = lambda c: {(r[0], r[1]) for r in c.execute("SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}
    assert names(con) == names(connect(str(tmp_path / "fresh.db"), create=True))   # exactly what a new record has
    assert con.execute("SELECT count(*) FROM front_changes").fetchone()[0] == 0
    assert len(fr.open_front(con, "FR1")["on_this_front"]["notes"]) >= 1 and run_check(con)[1] == 0
