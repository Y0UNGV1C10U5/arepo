"""Review round 3 (9 November 2026): an independent review of the lanes and the review (stage A).
Each test reproduces a finding on the code as it was, then proves the fix. The finding numbers are the reviewer's."""
import asyncio
import csv
import json
import os
import shutil
import sqlite3

import pytest

from arepo import drafts as dr
from arepo import evidence as ev
from arepo import fronts as fr
from arepo import lanes
from arepo import notes as wb
from arepo import record
from arepo.check import run_check
from arepo.cli import main
from arepo.db import ArepoError, connect, migrate
from arepo.movein import move_in
from arepo.review import review

from conftest import force, make_old_db


def _call(server, tool, **args):
    res = asyncio.run(server.call_tool(tool, args))
    return json.loads(res.content[0].text)


def _section(con, section_id, text):
    force(con, "UPDATE legacy_sections SET text = ? WHERE section_id = ?", (text, section_id), revouch=[("legacy_section", section_id)])


def _write_plan(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["file", "draft", "kind", "front", "label", "status", "why"])
        w.writeheader()
        w.writerows(rows)


def _files_under(folder):
    return sorted(os.path.join(dp, fn) for dp, _, fns in os.walk(folder) for fn in fns)


# Finding 1: a seed that stops partway removed every file in any 'DR<n> …' folder, a person's own included; and two
# byte-identical versions passed the dry run, then stopped the real run.
def test_a_seed_that_stops_partway_removes_only_the_copies_it_made(lanes_db, tmp_path, monkeypatch):
    con = connect(lanes_db)
    case = dr.case_folder(con)
    mine = os.path.join(case, dr.FOLDER, "DR1 Motion for leave")      # left by an earlier build of the database, say
    os.makedirs(mine)
    own = os.path.join(mine, "motion v1.docx")
    open(own, "w").write("the only copy of the motion")
    src = tmp_path / "old"
    src.mkdir()
    (src / "LETTER_v1.txt").write_text("a letter")
    (src / "STIP_v6A.txt").write_text("stipulation A")
    (src / "STIP_v6B.txt").write_text("stipulation A")                 # the same bytes as v6A
    plan = tmp_path / "plan.csv"
    rows = [{"file": own, "draft": "motion for leave", "label": "v1"},
            {"file": str(src / "LETTER_v1.txt"), "draft": "letter", "label": "v1"},
            {"file": str(src / "STIP_v6A.txt"), "draft": "stip", "label": "v6A"},
            {"file": str(src / "STIP_v6B.txt"), "draft": "stip", "label": "v6B"}]
    _write_plan(plan, rows)
    with pytest.raises(ArepoError, match="identical"):               # the dry run makes every check the real run makes
        dr.seed_from_plan(con, str(plan), who="Andy", dry_run=True)

    (src / "STIP_v6B.txt").write_text("stipulation B")
    assert dr.seed_from_plan(con, str(plan), who="Andy", dry_run=True)["drafts"] == 3
    calls = []
    real_audit = dr.audit

    def fails_on_the_third_file(*args, **kw):
        calls.append(args[2])
        if len(calls) == 3:
            raise OSError("the disk filled up")
        return real_audit(*args, **kw)
    monkeypatch.setattr(dr, "audit", fails_on_the_third_file)
    with pytest.raises(OSError):
        dr.seed_from_plan(con, str(plan), who="Andy")
    monkeypatch.undo()
    assert open(own).read() == "the only copy of the motion"         # recorded where it sat, so never removed
    assert _files_under(os.path.join(case, dr.FOLDER)) == [own]       # the two copies this run made are gone, and only those
    assert con.execute("SELECT count(*) FROM drafts").fetchone()[0] == 0
    assert dr.seed_from_plan(con, str(plan), who="Andy")["made"] == ["DR1", "DR2", "DR3"]
    assert run_check(con)[1] == 0


# Finding 2: INSERT OR REPLACE got past every 'kept' trigger without dropping one, history and log included.
def test_insert_or_replace_cannot_write_over_anything_kept(lanes_db):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    m = wb.add_note(con, kind="memory", title="The van", body="I am sure the van was white.", who="Andy")
    sid = wb.settle(con, m, who="Andy")
    con.commit()
    lead = wb.add_note(con, kind="lead", title="Ask the plumber", body="Ask.", who="Andy", next_move="Email", links=["FR1"])
    p = os.path.join(dr.case_folder(con), "letter v1.txt")
    open(p, "w").write("v1")
    did = dr.add_draft(con, title="Letter", kind="letter", who="Andy", file_path=p)["draft_id"]
    fr.hang_on_front(con, "FR1", ["L2"], who="Andy")
    at, who = "2026-01-01T00:00:00+00:00", "someone"
    attempts = [
        ("INSERT OR REPLACE INTO notes(note_id, kind, title, body, status, version, changed_at, changed_by) VALUES (?,?,?,?,?,1,?,?)",
         (m, "memory", "The van", "I am sure the van was red.", "open", at, who)),
        ("INSERT OR REPLACE INTO note_versions(note_id, version, kind, title, body, status, changed_at, changed_by) VALUES (?,1,?,?,?,?,?,?)",
         (m, "memory", "The van", "I am sure the van was red.", "open", at, who)),
        ("INSERT OR REPLACE INTO statements(statement_id, text, given_by, settled_at, settled_by) VALUES (?,?,?,?,?)",
         (sid, "I am certain the van was red.", "Andy", at, who)),
        ("INSERT OR REPLACE INTO fronts(front_id, kind, title, position, state, place, version, changed_at, changed_by) "
         "VALUES ('FR1','front','REPAIRS','Quietly changed.','active',3,1,?,?)", (at, who)),
        ("INSERT OR REPLACE INTO front_versions(front_id, version, kind, title, position, state, changed_at, changed_by) "
         "VALUES ('FR1',1,'front','REPAIRS','Quietly changed.','active',?,?)", (at, who)),
        ("INSERT OR REPLACE INTO evidence_wanted(item_id, kind, title, body, state, place, version, changed_at, changed_by) "
         "VALUES ('L1','item','The lease','Gone.','not held',1,1,?,?)", (at, who)),
        ("INSERT OR REPLACE INTO evidence_versions(item_id, version, kind, title, body, state, changed_at, changed_by) "
         "VALUES ('L1',1,'item','The lease','Gone.','not held',?,?)", (at, who)),
        ("INSERT OR REPLACE INTO drafts(draft_id, title, kind, status, version, changed_at, changed_by) VALUES (?,'Letter','letter','filed',1,?,?)",
         (did, at, who)),
        ("INSERT OR REPLACE INTO draft_versions(draft_id, version, title, kind, status, changed_at, changed_by) "
         "VALUES (?,1,'Letter','letter','filed',?,?)", (did, at, who)),
        ("INSERT OR REPLACE INTO draft_files(draft_id, file_no, file_path, sha256, bytes, added_at, added_by) VALUES (?,1,'elsewhere.txt','0',0,?,?)",
         (did, at, who)),
        ("REPLACE INTO audit(seq, at, actor, action, object_id, detail_json, prev_hash, hash) VALUES (1,?,?,'x',NULL,'{}','0','0')", (at, who)),
    ]
    for sql, args in attempts:
        with pytest.raises(sqlite3.DatabaseError):
            con.execute(sql, args)
    # A link that's already there stays exactly as it was made; links can't be changed or removed either.
    con.execute("INSERT OR REPLACE INTO note_links(note_id, target_id, added_at, added_by) VALUES (?, 'FR1', ?, ?)", (lead, at, who))
    con.execute("INSERT OR REPLACE INTO lane_links(from_id, target_id, added_at, added_by) VALUES ('L2', 'FR1', ?, ?)", (at, who))
    assert con.execute("SELECT added_by FROM note_links WHERE note_id = ? AND target_id = 'FR1'", (lead,)).fetchone()[0] == "Andy"
    assert con.execute("SELECT added_by FROM lane_links WHERE from_id = 'L2' AND target_id = 'FR1'").fetchone()[0] == "Andy"
    for sql in ("DELETE FROM note_links", "DELETE FROM lane_links", "UPDATE note_links SET added_by = 'x'", "UPDATE lane_links SET added_by = 'x'"):
        with pytest.raises(sqlite3.DatabaseError):
            con.execute(sql)
    con.rollback()
    assert run_check(con)[1] == 0


# Finding 3: the check never proved that nothing was missing, that a note's current row was its latest version, or that
# who changed something, when and why still read as written. Each case below drops a guard first, as tampering would.
def _lead(con):
    return wb.add_note(con, kind="lead", title="The van", body="I am sure the van was white.", who="Andy", next_move="Ask")


def _t_note_current_words(con):
    n = _lead(con)
    for t in ("notes_one_version_at_a_time", "notes_keep_each"):
        con.execute(f"DROP TRIGGER {t}")
    con.execute("UPDATE notes SET body = 'Words nobody wrote.' WHERE note_id = ?", (n,))
    return f"{n} (current"


def _t_front_row_deleted(con):
    con.commit()
    con.execute("PRAGMA foreign_keys = OFF")
    con.execute("DROP TRIGGER fronts_no_delete")
    con.execute("DELETE FROM fronts WHERE front_id = 'FR1'")
    return "FR1 (gone"


def _t_note_nobody_filed(con):
    con.execute("DROP TRIGGER notes_keep_first")
    con.execute("INSERT INTO notes(note_id, kind, title, body, status, version, changed_at, changed_by) "
                "VALUES ('N999','memory','Nobody filed this','Words.','open',1,'2026-01-01T00:00:00+00:00','someone')")
    return "N999 ("


def _t_links_deleted(con):
    a, b = con.execute("SELECT note_id, target_id FROM note_links ORDER BY note_id LIMIT 1").fetchone()
    con.execute("DROP TRIGGER IF EXISTS note_links_no_delete")
    con.execute("DELETE FROM note_links")
    return f"link {a} → {b} (gone"


def _t_note_version_who(con):
    n = _lead(con)
    con.execute("DROP TRIGGER note_versions_no_update")
    con.execute("UPDATE note_versions SET changed_by = 'someone else' WHERE note_id = ?", (n,))
    return f"{n} version 1 (who, when or why"


def _t_statement_who(con):
    m = wb.add_note(con, kind="memory", title="The van", body="I saw a white van.", who="Andy")
    sid = wb.settle(con, m, who="Andy")
    con.commit()
    con.execute("DROP TRIGGER statements_no_update")
    con.execute("UPDATE statements SET settled_by = 'someone else' WHERE statement_id = ?", (sid,))
    return f"{sid} (who, when or why"


def _t_front_version_why(con):
    con.execute("DROP TRIGGER front_versions_no_update")
    con.execute("UPDATE front_versions SET why = 'a reason nobody gave', changed_by = 'someone else' WHERE front_id = 'FR1' AND version = 1")
    return "FR1 version 1 (who, when or why"


def _t_draft_file_who(con):
    p = os.path.join(dr.case_folder(con), "letter v1.txt")
    open(p, "w").write("v1")
    did = dr.add_draft(con, title="Letter", kind="letter", who="Andy", file_path=p)["draft_id"]
    con.execute("DROP TRIGGER draft_files_no_update")
    con.execute("UPDATE draft_files SET added_by = 'someone else'")
    return f"{did} file 1 (who, when or why"


@pytest.mark.parametrize("tamper", [_t_note_current_words, _t_front_row_deleted, _t_note_nobody_filed, _t_links_deleted,
                                    _t_note_version_who, _t_statement_who, _t_front_version_why, _t_draft_file_who],
                         ids=lambda f: f.__name__[3:])
def test_the_check_proves_nothing_kept_is_missing_or_rewritten(lanes_db, tamper):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    assert run_check(con)[1] == 0
    want = tamper(con)
    con.commit()
    text, blocking, _ = run_check(con)
    assert blocking >= 1 and want in text, text


# Finding 4: false red alarms that could never be cleared: a name with an arrow in it read as a file inside a zip, a moved
# case folder, and one path recorded twice after it was edited in place.
def test_recorded_draft_files_raise_no_false_alarms(lanes_db):
    con = connect(lanes_db)
    folder = dr.case_folder(con)
    p = os.path.join(folder, "Reply → Manager v1.txt")
    open(p, "w").write("Dear manager.")
    did = dr.add_draft(con, title="Reply to the manager", kind="letter", who="Andy", file_path=p, label="v1")["draft_id"]
    text, blocking, _ = run_check(con)
    assert blocking == 0, text                                        # an arrow in a name doesn't make it a zip
    open(p, "w").write("Dear manager, edited in place.")
    assert run_check(con)[1] == 0                                     # the record holds its own copy: editing the working file loses nothing
    second = dr.add_draft_file(con, did, file_path=p, who="Andy", why="edited")  # since 10 Nov 2026 the edited file is simply the next version
    assert second["file_no"] == 2 and second["file"] != dr.open_draft(con, did)["files"][0]["file_path"]
    con.close()
    moved = folder + " moved"
    shutil.move(folder, moved)
    con = connect(os.path.join(moved, "lanes.db"))
    text, blocking, _ = run_check(con)
    assert blocking == 0, text                                        # moving the whole case folder breaks nothing


# Finding 5: the plug could record the case database itself, and its answers told the AI whether any file on the machine
# existed. A relative path was read from wherever the plug happened to run. Finding 11: a new file with an unchanged kind
# came back 'Nothing to change' and the file wasn't recorded. Finding 12: a shortcut was 'no file'.
def test_the_plug_records_only_real_files_inside_the_case_folder(lanes_db):
    from arepo.plug import build_server
    con = connect(lanes_db)
    folder = dr.case_folder(con)
    con.close()
    srv = build_server(lanes_db)
    add = lambda path: _call(srv, "add_draft", title="x", kind="other", filed_by="Hermes", file_path=path)
    assert "case database" in add(lanes_db).get("error", "")
    e1, e2 = add("/etc/passwd")["error"], add("/etc/no-such-file")["error"]
    assert e1.replace("/etc/passwd", "X") == e2.replace("/etc/no-such-file", "X")
    open(os.path.join(folder, "letter v1.txt"), "w").write("v1")
    os.symlink(os.path.join(folder, "letter v1.txt"), os.path.join(folder, "shortcut.txt"))
    assert "shortcut" in add("shortcut.txt").get("error", "")
    did = _call(srv, "add_draft", title="Letter", kind="letter", filed_by="Hermes", file_path="letter v1.txt", label="v1")["result"]["draft_id"]
    open(os.path.join(folder, "letter v2.txt"), "w").write("v2")
    out = _call(srv, "update_draft", draft_id=did, why="v2", filed_by="Hermes", file_path="letter v2.txt", label="v2", kind="letter")
    assert out.get("result", {}).get("file_no") == 2, out
    assert run_check(connect(lanes_db))[1] == 0


# Findings 6 and 8: the ledger's state was read from any cell, NOT-HELD, NOT YET HELD and NO LONGER HELD read as held; new
# numbers ignored the end of a range, and an item added before the move-in took L1 and pushed the ledger's L1 aside.
# Finding 9: an escaped pipe shifted the columns.
LEDGER = """## PART 5 — HELD vs NOT-HELD LEDGER
| L | Item | Proof | Route |
|---|---|---|---|
| L1 | The lease | ROA | NOT-HELD — ask the agent |
| L2 | The invoice \\| the receipt | C1 | NOT YET HELD |
| L3 | The photos | C2 | NO LONGER HELD — the phone was lost |
| L4 | Proof the bank account was CLOSED | ROA | Copies |
| L5 | The calendar | C1 | ~~NOT HELD~~ LOCATED in the mailbox |
| L1 | A second row the old ledger also numbered L1 | ROA | HELD |
|  | A row with no number of its own | ROA | HELD — in the project |
| L6–L8 | Three notices | ROA | Copies |
"""


def test_the_ledger_is_read_from_its_status_words_and_keeps_its_numbers(lanes_db):
    con = connect(lanes_db)
    _section(con, "part-5", LEDGER)
    assert ev.add_evidence(con, title="Added by hand before the move", who="Hermes") == "L9"   # past every number the ledger uses
    move_in(con, who="Andy")
    items = {r["item_id"]: r for r in con.execute("SELECT * FROM evidence_wanted")}
    assert items["L1"]["title"] == "The lease"                        # the ledger's own numbers are never taken or moved
    # No status column: a word like LOCATED or HELD doesn't make an item held; it stays in play with the row's words as its label.
    assert {k: items[k]["state"] for k in ("L1", "L2", "L3", "L4", "L5", "L6–L8")} == {
        "L1": "not held", "L2": "not held", "L3": "not held", "L4": "not sorted", "L5": "not sorted", "L6–L8": "not sorted"}
    labels = dict(con.execute("SELECT object_id, words FROM labels"))
    assert {k: labels.get(k) for k in ("L1", "L2", "L3", "L4", "L5", "L6–L8")} == {
        "L1": "NOT-HELD", "L2": "NOT YET HELD", "L3": "NO LONGER HELD", "L4": None, "L5": "LOCATED", "L6–L8": None}
    assert items["L2"]["title"] == "The invoice \\| the receipt" and items["L2"]["coming_from"] == "NOT YET HELD"
    assert items["L10"]["title"].startswith("A second row") and "L1" in items["L10"]["why"]
    assert items["L11"]["title"].startswith("A row with no number") and items["L11"]["state"] == "not sorted" and labels["L11"] == "HELD"
    assert ev.add_evidence(con, title="Later", who="Andy") == "L12"
    assert run_check(con)[1] == 0


def test_a_row_with_more_cells_than_its_table_stops_the_move(lanes_db):
    con = connect(lanes_db)
    text = con.execute("SELECT text FROM legacy_sections WHERE section_id = 'part-5'").fetchone()[0]
    _section(con, "part-5", text.replace("| L6 | The calendar | Their production |", "| L6 | The calendar | Their | production |"))
    with pytest.raises(ArepoError, match="cells but the table has"):
        move_in(con, who="Andy")
    assert con.execute("SELECT count(*) FROM fronts").fetchone()[0] == 0          # all or nothing
    rows = [p for p in wb.split_section("## X\n| a | b |\n|---|---|\n| 1 | 2 | |\n| 3 | 4 | five |\n") if "cells" in p]
    assert "ragged" not in rows[0] and rows[0]["by_column"] == {"a": "1", "b": "2"}    # an empty extra cell holds no words
    assert rows[1]["ragged"] == (3, 2)


# Finding 7: the Status cell was upper-cased before matching, so ordinary prose decided a theory's state.
THEORIES = """### 4E — THEORY BANK (work product)
| T | Theory / tool | Front | Status | Rating (value·conf, date) | What changes it |
|---|---|---|---|---|---|
| T1 | The notice was retaliation | Notices | ADOPTED (the defence theory was rejected) | 8·9 (1/2) | The calendar |
| T2 | The ledger was backdated | Repairs | **REJECTED** 1/3 | 5·5 (1/3) | — |
| T3 | The pet clause came later | All | ~~ADOPTED~~ SUPERSEDED by T1 | 3·3 (1/4) | The lease |
| T4 | A pattern in the building | Repairs | ADOPTED; T9's REJECTED reading is beside the point | 6·4 (1/5) | — |
"""


def test_a_theory_state_comes_from_the_word_its_status_cell_starts_with(lanes_db):
    con = connect(lanes_db)
    _section(con, "part-4-4e", THEORIES)
    move_in(con, who="Andy")
    st = {r["title"].split(" — ")[0]: r["status"] for r in con.execute("SELECT title, status FROM notes WHERE kind = 'theory'")}
    assert st == {"T1": "open", "T2": "dead end", "T3": "parked", "T4": "open"}


# Finding 9: a block titled 'DOCTRINES FOR EVERY FRONT' became a front; the help text's own example moved strategy in as notes.
def test_only_a_block_headed_as_a_front_becomes_one(lanes_db):
    con = connect(lanes_db)
    text = con.execute("SELECT text FROM legacy_sections WHERE section_id = 'part-4-4d'").fetchone()[0]
    _section(con, "part-4-4d", text.replace("4D.3 — DOCTRINES IN FORCE", "4D.3 — DOCTRINES FOR EVERY FRONT"))
    move_in(con, who="Andy")
    assert [r[0] for r in con.execute("SELECT title FROM fronts WHERE kind = 'front' ORDER BY place")] == ["REPAIRS", "NOTICES"]


def test_notes_from_legacy_leaves_the_lane_sections_to_move_in(lanes_db, capsys):
    con = connect(lanes_db)
    for section in ("part-4-4d", "part-5"):
        with pytest.raises(ArepoError, match="move-in"):
            wb.notes_from_legacy(con, who="Andy", sections=[section])
    assert con.execute("SELECT count(*) FROM notes").fetchone()[0] == 0
    with pytest.raises(SystemExit):
        main(["notes-from-legacy", "--help"])
    assert "part-4-4d" not in capsys.readouterr().out


# Finding 10: a front's 'last moved' ignored its evidence and drafts; a huge stalled_days crashed the review.
def test_a_front_has_moved_when_its_evidence_or_drafts_have(lanes_db, monkeypatch):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    fr.hang_on_front(con, "FR1", ["L2"], who="Andy")
    d = dr.add_draft(con, title="Letter", kind="letter", who="Andy", front_id="FR2")["draft_id"]
    as_of = "2027-03-02T00:00:00+00:00"
    stalled = lambda r, fid: [x for x in {f["front_id"]: f for f in r["fronts"]}[fid]["flags"] if "has moved" in x]
    r = review(con, as_of=as_of)
    assert stalled(r, "FR1") and stalled(r, "FR2")
    monkeypatch.setattr(lanes, "now", lambda: "2027-03-01T00:00:00+00:00")
    ev.update_evidence(con, "L2", who="Andy", why="asked again", state="asked for")
    dr.update_draft(con, d, who="Andy", why="sent", status="sent", ticked=True)
    monkeypatch.undo()
    r = review(con, as_of=as_of)
    assert not stalled(r, "FR1") and not stalled(r, "FR2")
    f = {x["front_id"]: x for x in r["fronts"]}
    assert "L2" in f["FR1"]["moved_recently"] and d in f["FR2"]["moved_recently"]
    with pytest.raises(ArepoError, match="days"):
        review(con, stalled_days=1000000)
    from arepo.plug import build_server
    con.close()
    assert "days" in _call(build_server(lanes_db), "review", stalled_days=1000000).get("error", "")


# Finding 11: update_front's links could hang notes and drafts on an entry at the top of the lane.
def test_nothing_hangs_on_the_top_of_the_lane(lanes_db):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    n = wb.add_note(con, kind="lead", title="A lead", body="Words.", who="Andy", next_move="Ask")
    with pytest.raises(ArepoError, match="top of the lane"):
        fr.update_front(con, "FR3", who="Andy", why="x", add_links=[n])
    with pytest.raises(ArepoError, match="top of the lane"):
        fr.add_front(con, title="A ground rule", position="Always.", who="Andy", kind="top of lane", links=[n])
    assert not con.execute("SELECT 1 FROM note_links WHERE note_id = ?", (n,)).fetchone()


# Finding 12: plain English.
def test_messages_read_as_plain_english(lanes_db, capsys):
    main(["evidence", "--db", lanes_db])
    out = capsys.readouterr().out
    assert "(." not in out and "Nothing" in out
    con = connect(lanes_db)
    move_in(con, who="Andy")
    with pytest.raises(ArepoError, match="L1 is an evidence-wanted item"):
        ev.update_evidence(con, "L2", who="Andy", why="x", state="held", settled_by="L1")
    with pytest.raises(ArepoError, match="no evidence-wanted item L99"):
        record.open_any(con, "L99")


def test_a_refused_migration_changes_nothing_and_says_the_link_was_broken_before(sample_db, tmp_path):
    db, _ = sample_db
    old = make_old_db(db, str(tmp_path / "v4.db"), "4")
    raw = sqlite3.connect(old)
    raw.execute("INSERT INTO note_links(note_id, target_id, added_at, added_by) VALUES ('N404', 'F0001', '2026-01-01', 'someone')")
    raw.commit()
    raw.close()
    with pytest.raises(ArepoError, match="already"):
        migrate(old, who="test")
    raw = sqlite3.connect(old)
    assert raw.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0] == "4"
    assert not raw.execute("SELECT 1 FROM sqlite_master WHERE name = 'fronts'").fetchone()
