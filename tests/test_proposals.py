"""Stage D: new clocks, letters and contradictions are proposed and ticked in like facts (schema 6). Made-up data only."""
import asyncio
import json
import sqlite3

import pytest

from arepo import proposals, record
from arepo.check import run_check
from arepo.clocks import parse_due, upcoming
from arepo.db import ArepoError, connect, verify_audit


def _call(server, tool, **args):
    res = asyncio.run(server.call_tool(tool, args))
    return json.loads(res.content[0].text)


def test_a_clock_s_due_day_is_worked_out_only_when_its_words_are_plain():
    assert parse_due("Fri 1/10/2025") == ("2025-01-10", None)
    assert parse_due("Mon 2/3/2025") == ("2025-02-03", None)
    assert parse_due("Friday 10 January 2025, 8:30 am Pacific") == ("2025-01-10", "08:30")
    assert parse_due("December 3, 2026 at 1:45 p.m. in Dept. 32") == ("2026-12-03", "13:45")
    assert parse_due("2026-12-03 13:45") == ("2026-12-03", "13:45")
    assert parse_due("12/3/26") == ("2026-12-03", None)
    # Not plain: a weekday that doesn't match, two days, an approximate or pending date, a day that doesn't exist, no date.
    assert parse_due("Thu 1/10/2025") == (None, None)
    assert parse_due("1/10/2025 or 1/17/2025") == (None, None)
    assert parse_due("~1/10/2025") == (None, None)
    assert parse_due("TBD after the hearing") == (None, None)
    assert parse_due("vacated (was 1/10/2025)") == (None, None)
    assert parse_due("2/30/2025") == (None, None)
    assert parse_due("within 30 days of service") == (None, None)


def test_the_import_and_the_check_know_each_clock_s_due_day(sample_db):
    db, rep = sample_db
    con = connect(db)
    got = {r["clock_id"]: (r["due_date"], r["due_time"]) for r in con.execute("SELECT * FROM clocks")}
    assert got == {"K1": ("2025-01-10", None), "K2": ("2025-02-03", None)}
    assert any("2 of 2 clocks name a plain day" in n for n in rep["notes"])
    assert con.execute("SELECT due_text FROM clocks WHERE clock_id = 'K1'").fetchone()[0] == "Fri 1/10/2025"  # words as written
    soon = upcoming(con, within_days=21, as_of="2025-01-05T12:00:00+00:00")
    assert [c["clock_id"] for c in soon["clocks"]] == ["K1"] and soon["clocks"][0]["days_to_go"] == 5
    assert soon["clocks"][0]["in_first_zone"].startswith("Friday 10 January 2025")
    assert "Brisbane" not in soon["clocks"][0]["in_first_zone"]


def test_a_clock_proposal_changes_nothing_until_ticked_then_is_kept_as_written(sample_db):
    db, _ = sample_db
    con = connect(db)
    con.execute("UPDATE cases SET zones = ?", (json.dumps(["America/Los_Angeles", "Australia/Brisbane"]),))
    con.commit()
    res = proposals.propose_clock(con, label="Reply brief due", due_date="2026-12-03", due_time="13:45", rule="5 court days before the hearing",
                                  sources=["K2", "SMP000004"], proposed_by="Hermes")
    assert res["status"] == "pending"
    assert con.execute("SELECT count(*) FROM clocks").fetchone()[0] == 2
    msg = record.decide_proposal(con, res["proposal_id"], accept=True, who="Andy")
    con.commit()
    assert "clock K3" in msg
    k = con.execute("SELECT * FROM clocks WHERE clock_id = 'K3'").fetchone()
    assert (k["due_date"], k["due_time"], k["added_by"], k["from_proposal"]) == ("2026-12-03", "13:45", "Andy", res["proposal_id"])
    assert k["due_text"] == "Thursday 3 December 2026, 1:45 pm Pacific"
    assert k["due_second_zone"] == "Friday 4 December 2026, 7:45 am Brisbane"
    assert "counted: 5 court days before the hearing" in k["source_status"]
    assert [r["id"] for r in proposals.rests_on(con, "K3")] == ["K2", "SMP000004"]
    assert record.open_any(con, "K3")["rests_on"][1] == {"id": "SMP000004", "kind": "page"}
    text, blocking, s = run_check(con)
    assert blocking == 0, text
    assert s["ticked_in"]["clock"] == 1
    assert verify_audit(con)[1] is None
    # Kept as written: no change but a ticked one, no removal, no writing over its number.
    with pytest.raises(sqlite3.DatabaseError, match="changes only by a ticked change"):
        con.execute("UPDATE clocks SET due_date = '2026-12-04' WHERE clock_id = 'K3'")
    with pytest.raises(sqlite3.DatabaseError, match="never deleted"):
        con.execute("DELETE FROM clocks WHERE clock_id = 'K3'")
    with pytest.raises(sqlite3.DatabaseError, match="next number"):
        con.execute("INSERT OR REPLACE INTO clocks(clock_id, label) VALUES ('K3', 'something else')")
    with pytest.raises(sqlite3.DatabaseError, match="kept as made"):
        con.execute("DELETE FROM row_sources WHERE row_id = 'K3'")


def test_the_checker_catches_a_ticked_in_row_changed_outside_arepo(sample_db):
    db, _ = sample_db
    con = connect(db)
    pid = proposals.propose_letter(con, date="2026-11-10", channel="email", parties="Tenant → Manager", content="A follow-up",
                                   status="sent", sources=["C1"], proposed_by="Hermes")["proposal_id"]
    record.decide_proposal(con, pid, accept=True, who="Andy")
    con.commit()
    assert run_check(con)[1] == 0
    con.execute("DROP TRIGGER correspondence_changed_by_tick")
    con.execute("UPDATE correspondence SET content = 'Something else' WHERE corr_id = 'C3'")
    con.commit()
    text, blocking, _ = run_check(con)
    assert blocking >= 1 and "C3 (not as written)" in text
    con.execute("DROP TRIGGER row_sources_no_delete")
    con.execute("DELETE FROM row_sources WHERE row_id = 'C3'")
    con.commit()
    assert "C3 (what it rests on isn't as the log recorded)" in run_check(con)[0]


def test_a_letter_ticked_in_is_searchable_and_doesn_t_upset_the_register_check(sample_db):
    db, _ = sample_db
    con = connect(db)
    pid = proposals.propose_letter(con, date="2026-11-10", channel="email", parties="Manager → Tenant",
                                   content="Notice about the boiler inspection", status="received", sources=["SMP000001"],
                                   proposed_by="Hermes")["proposal_id"]
    assert "letter C3" in record.decide_proposal(con, pid, accept=True, who="Andy")
    con.commit()
    from arepo.search import search
    assert any(h["id"] == "C3" for h in search(con, "boiler inspection"))
    text, blocking, s = run_check(con)
    assert blocking == 0, text
    assert s["correspondence_resolved"] == 1 and s["correspondence_register_only"] == 1   # the carried-over rows, as before


def test_a_contradiction_needs_two_sides_in_the_record_and_never_a_note(sample_db):
    db, _ = sample_db
    con = connect(db)
    with pytest.raises(ArepoError, match="at least two"):
        proposals.propose_contradiction(con, title="Two dates", evidence="one side", why="matters", sources=["SMP000001"], proposed_by="m")
    from arepo.notes import add_note
    nid = add_note(con, kind="theory", title="A hunch", body="b", who="Andy")
    with pytest.raises(ArepoError, match="not a source"):
        proposals.propose_contradiction(con, title="t", evidence="e", why="w", sources=["SMP000001", nid], proposed_by="m")
    with pytest.raises(ArepoError, match="aren't in this record"):
        proposals.propose_contradiction(con, title="t", evidence="e", why="w", sources=["SMP000001", "SMP999999"], proposed_by="m")
    res = proposals.propose_contradiction(con, title="The notice date and the letter disagree", evidence="SMP000001 says one date; F0001 another",
                                          why="It decides which notice counts", sources=["SMP000001", "F0001"], proposed_by="Hermes")
    msg = record.decide_proposal(con, res["proposal_id"], accept=True, who="Andy")
    con.commit()
    d = con.execute("SELECT * FROM contradictions WHERE d_id = 'D3'").fetchone()
    assert "contradiction D3" in msg and d["status"] == "open" and d["from_proposal"] == res["proposal_id"]
    assert run_check(con)[1] == 0


def test_a_clock_s_words_and_its_date_must_agree(sample_db):
    db, _ = sample_db
    con = connect(db)
    with pytest.raises(ArepoError, match="name 2026-12-04"):
        proposals.propose_clock(con, label="Hearing", due_date="2026-12-03", due_text="Friday 4 December 2026", sources=["K1"], proposed_by="m")
    with pytest.raises(ArepoError, match="real calendar day"):
        proposals.propose_clock(con, label="Hearing", due_date="2026-02-30", sources=["K1"], proposed_by="m")
    with pytest.raises(ArepoError, match="24-hour"):
        proposals.propose_clock(con, label="Hearing", due_date="2026-12-03", due_time="8:30pm", sources=["K1"], proposed_by="m")


def test_a_proposal_whose_source_went_away_can_t_be_ticked(sample_db):
    db, _ = sample_db
    con = connect(db)
    pid = proposals.propose_letter(con, date="2026-11-10", channel="text", parties="a → b", content="c", status="sent", sources=["C2"],
                                   proposed_by="m")["proposal_id"]
    with pytest.raises(sqlite3.DatabaseError, match="never deleted"):       # schema 7: no row is ever deleted
        con.execute("DELETE FROM correspondence WHERE corr_id = 'C2'")
    con.execute("DROP TRIGGER correspondence_no_delete")                      # someone with the database file in hand
    con.execute("DELETE FROM correspondence WHERE corr_id = 'C2'")
    con.commit()
    with pytest.raises(ArepoError, match="aren't in the record now: C2"):
        record.decide_proposal(con, pid, accept=True, who="Andy")
    assert con.execute("SELECT status FROM proposals WHERE proposal_id = ?", (pid,)).fetchone()[0] == "pending"
    assert "Rejected" in record.decide_proposal(con, pid, accept=False, who="Andy", note="its letter is gone")


def test_the_plug_proposes_clocks_letters_and_contradictions_only_from_what_it_read(sample_db):
    from arepo.plug import build_server
    db, _ = sample_db
    srv = build_server(db)
    refused = _call(srv, "propose_clock", label="Hearing", due_date="2026-12-03", sources=["K1", "F0001"], proposed_by="Hermes")
    assert "Read these in full" in refused["error"] and "K1 (see it with clocks)" in refused["error"] and "F0001 (open it with open_fact)" in refused["error"]
    _call(srv, "clocks")
    _call(srv, "open_fact", fact_id="F0001")
    ok = _call(srv, "propose_clock", label="Hearing", due_date="2026-12-03", sources=["K1", "F0001"], proposed_by="Hermes")
    assert ok["result"]["status"] == "pending"
    _call(srv, "contradictions")
    assert _call(srv, "propose_contradiction", title="t", evidence="e", why="w", sources=["D1", "F0001"], proposed_by="Hermes")["result"]["kind"] == "contradiction"
    _call(srv, "correspondence")
    assert _call(srv, "propose_letter", date="2026-11-10", channel="email", parties="a → b", content="c", status="sent", sources=["C1"],
                 proposed_by="Hermes")["result"]["kind"] == "letter"
    waiting = _call(srv, "list_proposals", kind="clock")["result"]
    assert len(waiting) == 1 and waiting[0]["payload"]["label"] == "Hearing"
    con = connect(db)
    assert con.execute("SELECT count(*) FROM clocks").fetchone()[0] == 2          # nothing ticked in by the plug
    soon = _call(srv, "clocks", within_days=7)["result"]
    assert "clocks" in soon and "no_plain_date" in soon


def test_a_version_5_database_comes_up_to_6_with_its_clocks_dated(sample_db, tmp_path):
    from conftest import make_old_db
    from arepo.db import migrate
    db, _ = sample_db
    old = make_old_db(db, str(tmp_path / "v5.db"), "5")
    raw = sqlite3.connect(old)
    assert "due_date" not in {r[1] for r in raw.execute("PRAGMA table_info(clocks)")}
    raw.close()
    msg = migrate(old, who="test")
    assert "up to version 11" in msg and "2 clocks dated from their words" in msg
    con = connect(old)
    assert con.execute("SELECT due_date FROM clocks WHERE clock_id = 'K1'").fetchone()[0] == "2025-01-10"
    pid = proposals.propose_clock(con, label="New date", due_date="2026-12-03", sources=["K1"], proposed_by="m")["proposal_id"]
    record.decide_proposal(con, pid, accept=True, who="Andy")
    con.commit()
    assert run_check(con)[1] == 0
