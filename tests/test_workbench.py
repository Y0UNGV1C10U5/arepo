"""The workbench: working notes (every version kept, never facts) and settled statements (a person's own account, in the record)."""
import asyncio
import json
import os
import shutil
import sqlite3

import pytest

from arepo import notes as wb
from arepo import record
from arepo.check import run_check
from arepo.cli import main
from arepo.db import ArepoError, connect, migrate, set_meta
from arepo.search import search


def _call(server, tool, **args):
    res = asyncio.run(server.call_tool(tool, args))
    return json.loads(res.content[0].text)


def test_a_note_is_filed_with_its_first_version_and_found_as_a_working_note(sample_db):
    db, _ = sample_db
    con = connect(db)
    nid = wb.add_note(con, kind="theory", title="The manager knew about the leak", body="He was told twice before the notice went out.",
                      who="Andy", came_from="chat, 9 Nov", links=["SMP000001", "C1"])
    assert nid == "N1"
    assert [tuple(r) for r in con.execute("SELECT version, body FROM note_versions WHERE note_id = 'N1'")] == [(1, "He was told twice before the notice went out.")]
    assert tuple(con.execute("SELECT action, object_id FROM audit ORDER BY seq DESC LIMIT 1").fetchone()) == ("note-add", "N1")
    [hit] = search(con, "told twice")
    assert hit["kind"] == "note" and hit["id"] == "N1" and "not a fact" in hit["note"]
    n = record.open_any(con, "N1")
    assert n["what_this_is"] == wb.NOT_A_FACT and {l["id"]: l["is"] for l in n["links"]} == {"SMP000001": "page", "C1": "letter"}
    assert record.case_info(con)["counts"]["working_notes"] == 1


def test_changing_a_note_adds_a_version_and_keeps_the_old_one(sample_db):
    db, _ = sample_db
    con = connect(db)
    wb.add_note(con, kind="lead", title="Ask about the plumber", body="Who did the manager call?", who="Andy")
    res = wb.update_note(con, "N1", who="Hermes", why="more came back", body="Who did the manager call, and when?")
    assert res["version"] == 2
    with pytest.raises(ArepoError, match="Nothing to change"):
        wb.update_note(con, "N1", who="Andy", why="no reason", body="Who did the manager call, and when?")
    with pytest.raises(ArepoError, match="why"):
        wb.update_note(con, "N1", who="Andy", why="", status="parked")
    wb.update_note(con, "N1", who="Andy", why="nothing in the letters", status="dead end", ticked=True)
    n = wb.open_note(con, "N1", history=True)
    assert n["status"] == "dead end" and [v["version"] for v in n["versions"]] == [1, 2, 3]
    assert n["versions"][0]["body"] == "Who did the manager call?" and n["versions"][1]["changed_by"] == "Hermes"
    assert [r[0] for r in con.execute("SELECT why FROM note_versions WHERE note_id = 'N1' ORDER BY version")] == ["filed", "more came back", "nothing in the letters"]


def test_notes_and_their_versions_cant_be_deleted_or_quietly_overwritten(sample_db):
    db, _ = sample_db
    con = connect(db)
    wb.add_note(con, kind="idea", title="An idea", body="First words.", who="Andy")
    for sql in ("DELETE FROM notes WHERE note_id = 'N1'",
                "UPDATE notes SET body = 'Rewritten.' WHERE note_id = 'N1'",             # no new version
                "UPDATE note_versions SET body = 'Rewritten.' WHERE note_id = 'N1'",
                "DELETE FROM note_versions WHERE note_id = 'N1'"):
        with pytest.raises(sqlite3.DatabaseError):
            con.execute(sql)
    con.rollback()
    assert wb.open_note(con, "N1")["body"] == "First words."


def test_a_link_must_point_at_something_real(sample_db):
    db, _ = sample_db
    con = connect(db)
    with pytest.raises(ArepoError, match="can't link"):
        wb.add_note(con, kind="lead", title="A lead", body="Words.", who="Andy", links=["SMP999999"])
    assert con.execute("SELECT count(*) FROM notes").fetchone()[0] == 0
    with pytest.raises(ArepoError, match="kind must be"):
        wb.add_note(con, kind="hunch", title="A hunch", body="Words.", who="Andy")


def test_a_working_note_is_never_a_fact_source(sample_db):
    db, _ = sample_db
    con = connect(db)
    wb.add_note(con, kind="observation", title="Seen in the lease", body="The pet clause is odd.", who="Andy")
    with pytest.raises(ArepoError, match="working note"):
        record.propose_fact(con, date_text="2024-02-01", title="t", body="b", sources=["N1"], proposed_by="a model")


def test_settling_a_memory_puts_it_in_the_record_and_a_fact_can_stand_on_it(sample_db):
    db, _ = sample_db
    con = connect(db)
    wb.add_note(con, kind="memory", title="The call about the water", body="I rang the office about the hot water.", who="Andy",
                jogged_by="SMP000001")
    wb.update_note(con, "N1", who="Andy", why="more came back reading the letter", body="I rang the office about the hot water on the Tuesday, and Tom answered.")
    with pytest.raises(ArepoError, match="Only a memory or an observation"):
        wb.add_note(con, kind="theory", title="A theory", body="Words.", who="Andy")
        wb.settle(con, "N2", who="Andy")
    con.rollback()
    sid = wb.settle(con, "N1", who="Andy")
    con.commit()
    s = wb.open_statement(con, sid)
    assert sid == "ST1" and s["from_version"] == 2 and s["given_by"] == "Andy" and s["text"].endswith("Tom answered.")
    n = wb.open_note(con, "N1")
    assert n["status"] == "in record" and n["version"] == 3 and {"id": "ST1", "is": "statement"} in n["links"] and n["settled_as"] == ["ST1"]
    p = record.propose_fact(con, date_text="2024-01-02", title="Andy rang about the hot water", body="Andy rang the office; Tom answered.",
                            sources=["ST1"], proposed_by="a model")
    assert p["tier"] == "testimony" and "testimony" in p["message"]
    record.decide_proposal(con, p["proposal_id"], accept=True, who="Andy")
    con.commit()
    fact = record.open_any(con, "F0005")
    assert fact["tier"] == "testimony" and fact["sources"][0]["kind"] == "statement" and fact["sources"][0]["target"]["id"] == "ST1"
    assert wb.open_statement(con, "ST1")["cited_by_facts"] == ["F0005"]
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("UPDATE statements SET text = 'Something else.' WHERE statement_id = 'ST1'")
    con.rollback()
    later = wb.settle(con, "N1", who="Andy", text="I rang the office on the Wednesday, not the Tuesday; Tom answered.", replaces="ST1")
    con.commit()
    assert later == "ST2" and wb.open_statement(con, "ST1")["replaced_by"] == "ST2"
    _, blocking, summ = run_check(con)
    assert blocking == 0 and summ["settled_statements"] == 2


def test_the_check_catches_a_note_or_statement_changed_outside_arepo(sample_db):
    db, _ = sample_db
    con = connect(db)
    wb.add_note(con, kind="memory", title="A memory", body="What I remember.", who="Andy")
    wb.settle(con, "N1", who="Andy")
    con.commit()
    assert run_check(con)[1] == 0
    for trig in ("note_versions_no_update", "statements_no_update"):
        con.execute(f"DROP TRIGGER {trig}")
    con.execute("UPDATE note_versions SET body = 'Something I never said.' WHERE note_id = 'N1' AND version = 1")
    con.execute("UPDATE statements SET text = 'Something I never said.' WHERE statement_id = 'ST1'")
    con.commit()
    text, blocking, _ = run_check(con)
    assert blocking == 2 and "N1 version 1" in text and "ST1" in text and "changed outside Arepo" in text


def test_the_plug_keeps_notes_and_follows_the_filing_setting(sample_db, capsys):
    from arepo.plug import build_server, instructions
    db, _ = sample_db
    srv = build_server(db)
    assert "ask the person in one line" in srv.instructions and "Watch the conversation" in srv.instructions
    out = _call(srv, "add_note", kind="Theory", title="The notice was retaliation", body="It came two days after the complaint.",
                filed_by="Hermes", came_from="chat, 9 Nov", links=["C1"])
    assert out["result"]["note_id"] == "N1"
    upd = _call(srv, "update_note", note_id="N1", why="Andy firmed it up", filed_by="Hermes", status="working")
    assert upd["result"]["version"] == 2
    assert _call(srv, "list_notes", kind="theory")["result"]["total"] == 1
    assert _call(srv, "open_note", note_id="N1", history=True)["result"]["versions"][0]["status"] == "open"
    assert main(["setting", "--db", db, "--name", "notes_filing", "--value", "file and tell", "--who", "Andy"]) == 0
    assert "File notes as you go" in build_server(db).instructions
    assert main(["setting", "--db", db, "--name", "notes_filing", "--value", "whenever", "--who", "Andy"]) == 2
    # A settled statement must be opened before a fact can stand on it.
    con = connect(db)
    wb.add_note(con, kind="memory", title="m", body="I saw the leak.", who="Andy")
    wb.settle(con, "N2", who="Andy")
    con.commit()
    fact = dict(date_text="2024-01-03", title="t", body="b", proposed_by="Hermes")
    assert "open_statement" in _call(srv, "propose_fact", sources=["ST1"], **fact)["error"]
    _call(srv, "open_statement", statement_id="ST1")
    assert _call(srv, "propose_fact", sources=["ST1"], **fact)["result"]["tier"] == "testimony"


PART_4 = """## PART 4 — OPEN ITEMS & CLOCKS
### 4A — LIVE CLOCKS (deadline order)
| Clock | Date (PT) | Brisbane | Source / status |
|---|---|---|---|
| Responses due | Fri 1/10/2025 | Sat 1/11 | C1 |
### 4B — NEXT ACTIONS, ranked
Ranked by urgency.
1. Chase the plumber's invoice.
2. Draft the reply to the manager,
   keeping it short.
3. Re-read the lease pet clause.
### 4C — STANDING / CARRIED
| # | Item | Since |
|---|---|---|
| S1 | Keep every text from the manager | BUILD3 |
| S2 | Never call the office | BUILD5 |
| S3 | Log every repair visit | BUILD6 |
Carried since the first build.
### 4D — STRATEGY BY FRONT
The fronts as they stand.
#### Front 1 — Repairs
- Push on the hot water.
- Use the invoices.
#### Front 2 — Notices
- The notice timing matters.
### 4E — THEORY BANK (work product)
| T | Theory | Status |
|---|---|---|
| T1 | The notice was retaliation | open |
| T2 | The ledger was backdated | parked |
"""


@pytest.fixture
def rich_db(tmp_path, legacy_dir):
    """The made-up case, with a fuller Part 4: next actions, standing items, strategy by front and a theory bank."""
    from arepo.importers.legacy_spine import import_legacy_spine
    d = tmp_path / "rich"
    shutil.copytree(legacy_dir, d)
    tl = d / "SAMPLE_MASTER_TIMELINE_BUILD7.md"
    text = tl.read_text(encoding="utf-8")
    start, end = text.index("## PART 4"), text.index("## PART 5")
    tl.write_text(text[:start] + PART_4 + "\n" + text[end:], encoding="utf-8")
    db = str(tmp_path / "rich.db")
    import_legacy_spine(db, str(d), tag="SAMPLE", case_id="sample", title="Sample v. Example", stamp_prefix="SMP",
                        zones=["America/Los_Angeles"], actor="test", settings={"correspondence_section": "6.3"})
    return db


def test_the_old_timeline_sections_move_onto_the_workbench_word_for_word(rich_db):
    # Strategy by front is its own lane now (tests/test_lanes.py), so the workbench takes next actions, standing items and theories.
    con = connect(rich_db)
    dry = wb.notes_from_legacy(con, who="Andy", dry_run=True)
    assert {s["kind"]: s["notes"] for s in dry["sections"].values()} == {"next step": 4, "standing": 4, "theory": 2}
    assert con.execute("SELECT count(*) FROM notes").fetchone()[0] == 0
    rep = wb.notes_from_legacy(con, who="Andy")
    assert rep["notes"] == 10
    rows = {r["title"]: r for r in con.execute("SELECT * FROM notes")}
    assert rows["Draft the reply to the manager,"]["body"] == "2. Draft the reply to the manager,\n   keeping it short."
    assert rows["S2 — Never call the office"]["body"] == "#: S2\nItem: Never call the office\nSince: BUILD5"
    assert rows["T2 — The ledger was backdated"]["kind"] == "theory" and "Status: parked" in rows["T2 — The ledger was backdated"]["body"]
    assert not any("Front 1" in t for t in rows)
    assert any(t.endswith(": introduction") and "Ranked by urgency." in r["body"] for t, r in rows.items())
    assert "Carried since the first build." in {r["body"] for r in rows.values()}
    assert all(r["came_from"].startswith("the old timeline, BUILD7:") for r in rows.values())
    moved = {r[0] for r in con.execute("SELECT section_id FROM legacy_sections WHERE converted_to = 'notes'")}
    assert moved == {"part-4-4b", "part-4-4c", "part-4-4e"}
    assert {h["kind"] for h in search(con, "backdated")} == {"note"}
    with pytest.raises(ArepoError, match="already been moved"):
        wb.notes_from_legacy(con, who="Andy", sections=["part-4-4e"])
    assert run_check(con)[1] == 0


def test_a_version_3_database_is_brought_up_to_4_with_nothing_lost(sample_db):
    db, _ = sample_db
    con = connect(db)
    n_sources = con.execute("SELECT count(*) FROM fact_sources").fetchone()[0]
    for v in ("note_links_now", "lane_links_now"):              # a version 3 database had none of version 10's views either
        con.execute(f"DROP VIEW {v}")
    for t in ("note_versions", "note_links", "statements", "notes"):
        con.execute(f"DROP TABLE {t}")
    con.executescript("""
CREATE TABLE fs3 (source_id TEXT PRIMARY KEY, fact_id TEXT NOT NULL REFERENCES facts(fact_id), ref_text TEXT NOT NULL,
  ref_kind TEXT NOT NULL CHECK (ref_kind IN ('bank_section','bank_pinpoint','correspondence','contradiction','page','external')),
  target_id TEXT, resolved INTEGER NOT NULL DEFAULT 0, note TEXT);
INSERT INTO fs3 SELECT * FROM fact_sources; DROP TABLE fact_sources; ALTER TABLE fs3 RENAME TO fact_sources;""")
    set_meta(con, "schema_version", "3")
    con.commit()
    con.close()
    with pytest.raises(ArepoError, match="arepo migrate"):
        connect(db)
    assert "version 12" in migrate(db, who="test")
    con = connect(db)
    assert con.execute("SELECT count(*) FROM fact_sources").fetchone()[0] == n_sources
    assert "'statement'" in con.execute("SELECT sql FROM sqlite_master WHERE name = 'fact_sources'").fetchone()[0]
    wb.add_note(con, kind="memory", title="m", body="Words.", who="Andy")
    wb.settle(con, "N1", who="Andy")
    con.commit()
    assert run_check(con)[1] == 0
    assert "Nothing to do" in migrate(db)
