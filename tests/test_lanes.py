"""The lanes beside the workbench (schema 5): fronts, evidence wanted, drafts and filings; moving the old sections in; merging
duplicate notes; and bringing a version 4 database up to date. All on a small made-up case."""
import asyncio
import csv
import json
import os
import sqlite3

import pytest

from arepo import drafts as dr
from arepo import evidence as ev
from arepo import fronts as fr
from arepo import notes as wb
from arepo import record
from arepo.check import run_check
from arepo.db import ArepoError, audit, connect, migrate
from arepo.movein import move_in
from arepo.search import search

from conftest import make_old_db


def _call(server, tool, **args):
    res = asyncio.run(server.call_tool(tool, args))
    return json.loads(res.content[0].text)


def _blocking(con):
    return run_check(con)[1]


# ------------------------------------------------------------------------------------------------ moving the old sections in
def test_move_in_brings_every_section_across_word_for_word(lanes_db):
    con = connect(lanes_db)
    dry = move_in(con, who="Andy", dry_run=True)
    assert dry["fronts"]["fronts"] == ["REPAIRS", "NOTICES"] and con.execute("SELECT count(*) FROM fronts").fetchone()[0] == 0
    rep = move_in(con, who="Andy")

    # Strategy by front: the fronts take the first ids, the rest sits at the top of the lane, in the old order, word for word.
    lane = list(con.execute("SELECT front_id, kind, title, position, state, aim, win_if, lose_if FROM fronts ORDER BY place"))
    assert [(r["front_id"], r["kind"], r["title"]) for r in lane] == [
        ("FR3", "top of lane", "Strategy by front: how the lane works"),
        ("FR4", "top of lane", "4D.0 — ORIENTATION (verify before reciting)"),
        ("FR1", "front", "REPAIRS"), ("FR2", "front", "NOTICES"),
        ("FR5", "top of lane", "4D.3 — DOCTRINES IN FORCE")]
    repairs = record.open_any(con, "FR1")
    assert repairs["position"] == ("#### 4D.1 — FRONT: REPAIRS\nPosition: push on the hot water.\nGuardrails: use the invoices.\n"
                                   "**[BUILD7 OVERLAY] The plumber came once.**")
    assert repairs["state"] == "active" and repairs["not_written_yet"] == ["its aim", "what would win it", "what would lose it"]
    assert lane[0]["position"].startswith("### 4D — STRATEGY BY FRONT") and "only home for strategy" in lane[0]["position"]
    section = con.execute("SELECT text FROM legacy_sections WHERE section_id = 'part-4-4d'").fetchone()[0]
    everything = "\n".join(r["position"] for r in lane)
    assert all(l.strip() in everything for l in section.split("\n") if l.strip())

    # The theory bank: next moves from 'What changes it', states from the Status cell, hung on fronts by the Front column.
    t = {r["title"].split(" — ")[0]: r for r in con.execute("SELECT * FROM notes WHERE kind = 'theory'")}
    assert t["T1"]["next_move"] == "The manager's calendar" and t["T1"]["status"] == "open"
    assert t["T2"]["status"] == "dead end" and t["T2"]["next_move"] is None and "REJECTED" in t["T2"]["why"]
    assert t["T3"]["status"] == "parked" and t["T4"]["status"] == "open"
    on = lambda nid: sorted(r[0] for r in con.execute("SELECT target_id FROM note_links WHERE note_id = ?", (nid,)))
    assert on(t["T1"]["note_id"]) == ["FR2"] and on(t["T2"]["note_id"]) == ["FR1", "FR2"] and on(t["T3"]["note_id"]) == ["FR1", "FR2"]
    assert on(t["T4"]["note_id"]) == [] and rep["theories_hung_on_fronts"] == {"hung": 3, "unmatched": [t["T4"]["note_id"]]}
    # A section's own words around its list are standing notes, not steps or theories.
    intro = con.execute("SELECT kind FROM notes WHERE body = 'Every theory, indexed once and never deleted.'").fetchone()[0]
    assert intro == "standing"
    assert con.execute("SELECT kind FROM notes WHERE body = 'Nothing here is sent without the tenant''s word.'").fetchone()[0] == "standing"

    # Held vs not held: one item per row, the row's own number kept, the state read only from plain status words.
    items = {r["item_id"]: r for r in con.execute("SELECT * FROM evidence_wanted")}
    # The ledger has no status column, so the move never marks an item held on a word it finds (Andy, 11 November 2026): L1 says
    # HELD and L3 LOCATED, and both stay in play; each row's own words are its label.
    assert {k: v["state"] for k, v in items.items()} == {"L1": "not sorted", "L2": "not held", "L3": "not sorted", "L4–L5": "not sorted",
                                                         "L6": "not sorted", "LN1": "standing"}
    assert "its row says LOCATED, but the old ledger has no status column" in items["L3"]["why"]   # the struck-through NOT HELD doesn't count
    labels = dict(con.execute("SELECT object_id, words FROM labels"))
    assert {k: labels.get(k) for k in items} == {"L1": "HELD", "L2": "NOT HELD", "L3": "LOCATED", "L4–L5": None, "L6": "NOT HELD · HELD", "LN1": None}
    assert {t["T1"]["note_id"]: "ADOPTED 4D.2", t["T2"]["note_id"]: "REJECTED 1/3", t["T3"]["note_id"]: "SUPERSEDED by T1",
            t["T4"]["note_id"]: "HELD"} == {t[k]["note_id"]: labels[t[k]["note_id"]] for k in ("T1", "T2", "T3", "T4")}
    assert "says both NOT HELD and HELD" in items["L6"]["why"]
    assert items["L2"]["coming_from"] == "NOT HELD — ask the plumber" and items["L2"]["body"].startswith("L: L2\nItem: The plumber's invoice")
    assert items["LN1"]["body"] == "## PART 5 — HELD vs NOT-HELD LEDGER\nWork product held (registered, not transcribed): a case brief."

    moved = dict(con.execute("SELECT section_id, converted_to FROM legacy_sections WHERE converted_to IS NOT NULL AND converted_to NOT IN "
                             "('clocks','correspondence','contradictions')"))
    assert moved == {"part-4-4b": "notes", "part-4-4c": "notes", "part-4-4d": "fronts", "part-4-4e": "notes", "part-5": "evidence wanted"}
    assert {h["kind"] for h in search(con, "plumber came once")} == {"front"}
    assert {h["kind"] for h in search(con, "plumber's invoice")} >= {"evidence", "note"}
    assert _blocking(con) == 0
    with pytest.raises(ArepoError, match="Nothing is left to move in"):
        move_in(con, who="Andy")


def test_an_earlier_strategy_move_into_notes_is_refused_plainly(lanes_db):
    con = connect(lanes_db)
    con.execute("UPDATE legacy_sections SET converted_to = 'notes' WHERE section_id = 'part-4-4d'")
    con.commit()
    with pytest.raises(ArepoError, match="moved in as working notes by an earlier Arepo"):
        fr.fronts_from_legacy(con, who="Andy")


# ------------------------------------------------------------------------------------------------------------- fronts
def test_a_front_keeps_every_version_and_shows_what_hangs_off_it(lanes_db):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    res = fr.update_front(con, "FR1", who="Andy", why="the plumber's report came in", position="The plumber's report backs the leak.",
                          aim="Get the hot water fixed and on the record", win_if="A repair order", lose_if="No proof of notice", ticked=True)
    assert res["version"] == 2
    fr.update_front(con, "FR1", who="Andy", why="dropped the loser line for now", lose_if="")
    assert record.open_any(con, "FR1")["lose_if"] is None
    fr.update_front(con, "FR2", who="Andy", why="parked until the calendar arrives", state="paused", ticked=True)
    with pytest.raises(ArepoError, match="no state"):
        fr.update_front(con, "FR3", who="Andy", why="x", state="won")
    with pytest.raises(ArepoError, match="Nothing to change"):
        fr.update_front(con, "FR1", who="Andy", why="same again", aim="Get the hot water fixed and on the record")

    lead = wb.add_note(con, kind="lead", title="Who did the manager call?", body="The plumber's number.", who="Andy",
                       next_move="The phone bill", links=["FR1"])
    step = wb.add_note(con, kind="next step", title="Ask for the plumber's invoice", body="By email.", who="Andy")
    d = dr.add_draft(con, title="Letter to the manager", kind="letter", who="Andy")["draft_id"]
    out = fr.hang_on_front(con, "FR1", [step, "L2", d, "SMP000001", "F0001"], who="Andy")
    assert out["hung"] == [step, "L2", d] and out["rests_on"] == ["SMP000001", "F0001"]
    assert fr.hang_on_front(con, "FR1", [step], who="Andy")["already"] == [step]
    with pytest.raises(ArepoError, match="front itself"):
        fr.hang_on_front(con, "FR1", ["FR2"], who="Andy")
    with pytest.raises(ArepoError, match="top of the lane"):
        fr.hang_on_front(con, "FR3", [step], who="Andy")

    f = fr.open_front(con, "FR1", history=True)
    on = f["on_this_front"]
    assert {n["note_id"] for n in on["notes"]} >= {lead, step} and f["live_next_steps"] == 1
    assert [e["item_id"] for e in on["evidence_wanted"]] == ["L2"] and [x["draft_id"] for x in on["drafts"]] == [d]
    assert {r["id"]: r["is"] for r in on["rests_on"]} == {"SMP000001": "page", "F0001": "fact"}
    assert [v["version"] for v in f["versions"]] == [1, 2, 3] and f["versions"][0]["position"].startswith("#### 4D.1")
    assert "not_written_yet" not in f or f["not_written_yet"] == ["what would lose it"]
    assert dr.open_draft(con, d)["front_id"] == "FR1"
    listing = {x["front_id"]: x for x in fr.list_fronts(con)["fronts"]}
    assert listing["FR1"]["live_next_steps"] == 1 and listing["FR2"]["state"] == "paused"

    for sql in ("DELETE FROM fronts WHERE front_id = 'FR1'", "UPDATE fronts SET position = 'quietly' WHERE front_id = 'FR1'",
                "UPDATE front_versions SET position = 'quietly' WHERE front_id = 'FR1'", "DELETE FROM front_versions"):
        with pytest.raises(sqlite3.DatabaseError):
            con.execute(sql)
    con.rollback()
    assert _blocking(con) == 0
    con.execute("DROP TRIGGER front_versions_no_update")
    con.execute("UPDATE front_versions SET position = 'Something never written.' WHERE front_id = 'FR1' AND version = 1")
    con.commit()
    text, blocking, _ = run_check(con)
    assert blocking == 1 and "FR1 version 1" in text and "changed outside Arepo" in text


# ---------------------------------------------------------------------------------------------------- evidence wanted
def test_evidence_items_track_their_state_and_what_settles_them(lanes_db):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    iid = ev.add_evidence(con, title="The manager's phone records", who="Andy", state="asked for", coming_from="Set Three, request 4", links=["FR1"])
    assert iid == "L7"                                   # after every number the old ledger used; 'L4–L5' doesn't confuse it
    with pytest.raises(ArepoError, match="not in the record|is a working note"):
        ev.update_evidence(con, "L2", who="Andy", why="arrived", state="held", settled_by="N1")
    res = ev.update_evidence(con, "L2", who="Andy", why="the plumber emailed it", state="held", settled_by="SMP000004", ticked=True)
    assert res["state"] == "held" and "settled by SMP000004" in res["message"]
    assert "isn't recorded yet" in ev.update_evidence(con, "L4–L5", who="Andy", why="sorted", state="held", ticked=True)["message"]
    live = {e["item_id"] for e in ev.list_evidence(con, "live")["items"]}
    assert "L2" not in live and {"L6", iid} <= live
    e = ev.open_evidence(con, iid, history=True)
    assert e["on_fronts"] == ["FR1"] and e["state"] == "asked for" and e["versions"][0]["coming_from"] == "Set Three, request 4"
    with pytest.raises(ArepoError, match="no state"):
        ev.update_evidence(con, "LN1", who="Andy", why="x", state="held")
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("DELETE FROM evidence_wanted WHERE item_id = 'L1'")
    con.rollback()
    assert _blocking(con) == 0


# ------------------------------------------------------------------------------------------------- drafts and filings
def test_a_draft_keeps_every_file_and_its_status_history(lanes_db, tmp_path):
    con = connect(lanes_db)
    folder = dr.case_folder(con)
    v1 = os.path.join(folder, "Drafts", "letter v1.txt")
    os.makedirs(os.path.dirname(v1))
    open(v1, "w").write("Dear manager, version one.")
    res = dr.add_draft(con, title="Letter to the manager", kind="letter", who="Andy", file_path=v1, label="v1")
    did = res["draft_id"]
    assert res["file"] == f"{dr.FOLDER}/{did} Letter to the manager/letter v1.txt"   # kept as its own copy; the working file stays put
    outside = tmp_path / "elsewhere" / "letter v1.txt"
    outside.parent.mkdir()
    outside.write_text("Dear manager, version two.")
    with pytest.raises(ArepoError, match="isn't in the case folder"):
        dr.add_draft_file(con, did, file_path=str(outside), who="Hermes", why="v2")
    out = dr.add_draft_file(con, did, file_path=str(outside), who="Andy", why="tightened", label="v2", allow_outside=True)
    assert out["file"].startswith(f"{dr.FOLDER}/{did} Letter to the manager/") and out["file_no"] == 2
    outside.write_text("Dear manager, version three.")               # same name again: copied beside it, never over it
    third = dr.add_draft_file(con, did, file_path=str(outside), who="Andy", why="final", label="v3", allow_outside=True)
    assert third["file"].endswith("letter v1 (3).txt") and open(dr.on_disk(con, out["file"])).read() == "Dear manager, version two."
    with pytest.raises(ArepoError, match="already recorded"):
        dr.add_draft_file(con, did, file_path=third["file"], who="Andy", why="again")
    with pytest.raises(ArepoError, match="isn't a front"):
        dr.update_draft(con, did, who="Andy", why="x", front_id="FR1")      # no fronts in this case yet
    with pytest.raises(ArepoError, match="nothing is recorded as his without his yes") as e:      # what he did: his yes first
        dr.update_draft(con, did, who="Hermes", why="sent by email 2026-09-28", status="sent")
    assert f'arepo draft-edit {did} --status "sent" --who "Andy" --why "sent by email 2026-09-28"' in str(e.value)
    dr.update_draft(con, did, who="Andy", why="sent by email 2026-09-28", status="sent", ticked=True)
    d = dr.open_draft(con, did, history=True)
    assert [f["label"] for f in d["files"]] == ["v1", "v2", "v3"] and d["status"] == "sent" and d["current_file"] == 3
    assert [v["status"] for v in d["versions"]] == ["draft", "draft", "draft", "sent"] and d["versions"][-1]["why"] == "sent by email 2026-09-28"
    for sql in ("UPDATE draft_files SET sha256 = 'x'", "DELETE FROM draft_files", "DELETE FROM drafts"):
        with pytest.raises(sqlite3.DatabaseError):
            con.execute(sql)
    con.rollback()
    assert _blocking(con) == 0
    open(dr.on_disk(con, out["file"]), "w").write("overwritten in place")
    text, blocking, _ = run_check(con)
    assert blocking == 1 and f"{did} file 2 (changed" in text and "A new version is a new file" in text
    os.remove(dr.on_disk(con, out["file"]))
    assert "missing" in run_check(con)[0] and run_check(con, files=False)[1] == 0


def test_editing_the_working_file_never_loses_a_recorded_version(lanes_db):
    con = connect(lanes_db)
    work = os.path.join(dr.case_folder(con), "Drafts", "reply.txt")
    os.makedirs(os.path.dirname(work), exist_ok=True)
    open(work, "w").write("First go.")
    did = dr.add_draft(con, title="Reply", kind="letter", who="Andy", file_path=work, label="v1")["draft_id"]
    open(work, "w").write("Second go, saved over the first.")
    assert _blocking(con) == 0                                         # the recorded copy is untouched
    second = dr.add_draft_file(con, did, file_path=work, who="Andy", why="edited", label="v2")
    files = dr.open_draft(con, did)["files"]
    assert [open(f["on_disk"]).read() for f in files] == ["First go.", "Second go, saved over the first."] and second["file_no"] == 2
    assert all(f["file_path"].startswith(f"{dr.FOLDER}/{did} Reply/") for f in files)
    with pytest.raises(ArepoError, match="already recorded as file 2"):
        dr.add_draft_file(con, did, file_path=work, who="Andy", why="again")    # the same words again: nothing added
    text, _, summ = run_check(con, files=False)                        # the check ends with the log's fingerprint
    last = con.execute("SELECT seq, hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
    assert f"The log's latest fingerprint: {last[1]} (entry {last[0]}," in text and summ["log_fingerprint"]["hash"] == last[1]


def test_drafts_are_seeded_from_a_plan_a_person_fills_in(lanes_db, tmp_path):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    src = tmp_path / "old drafts"
    src.mkdir()
    (src / "STIP_v6A_2026-09-25.txt").write_text("stipulation A")
    (src / "STIP_v6B_2026-09-27.txt").write_text("stipulation B")
    (src / "Letter_to_Counsel_2026-09-28.html").write_text("<p>letter</p>")
    (src / "photo.jpg").write_bytes(b"not a paper")
    plan = tmp_path / "plan.csv"
    rep = dr.plan_from_folder(str(src), str(plan))
    assert rep == {"files": 3, "drafts": 2, "plan": str(plan)}
    with open(plan) as f:
        rows = list(csv.DictReader(f))
    assert [(r["draft"], r["label"]) for r in rows] == [("letter to counsel", "2026-09-28"), ("stip", "v6A 2026-09-25"), ("stip", "v6B 2026-09-27")]
    def write(rows):
        with open(plan, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    rows[0].update(kind="letter", status="sent", front="REPAIRS", why="sent 2026-09-28")
    rows[2].update(kind="stipulation", status="bogus")
    write(rows)
    with pytest.raises(ArepoError, match="status 'bogus'"):
        dr.seed_from_plan(con, str(plan), who="Andy")
    assert con.execute("SELECT count(*) FROM drafts").fetchone()[0] == 0
    rows[2]["status"] = "sent"
    write(rows)
    assert dr.seed_from_plan(con, str(plan), who="Andy", dry_run=True)["drafts"] == 2
    with pytest.raises(ArepoError, match="nothing is recorded as his without his yes") as e:     # papers marked sent: his yes first
        dr.seed_from_plan(con, str(plan), who="Hermes")
    assert f'arepo drafts-seed --plan "{plan}" --who "Andy"' in str(e.value)
    assert con.execute("SELECT count(*) FROM drafts").fetchone()[0] == 0
    made = dr.seed_from_plan(con, str(plan), who="Andy", ticked=True)
    assert made["made"] == ["DR1", "DR2"]
    letter, stip = dr.open_draft(con, "DR1"), dr.open_draft(con, "DR2")
    assert (letter["kind"], letter["status"], letter["front_id"]) == ("letter", "sent", "FR1")
    assert stip["kind"] == "not sorted" and [f["label"] for f in stip["files"]] == ["v6A 2026-09-25", "v6B 2026-09-27"] and stip["status"] == "sent"
    assert all(f["file_path"].startswith(dr.FOLDER + "/") for f in stip["files"])
    assert _blocking(con) == 0
    with pytest.raises(ArepoError, match="already exists"):
        dr.plan_from_folder(str(src), str(plan))


# ------------------------------------------------------------------------------------------------- merging duplicates
def test_a_duplicate_note_is_folded_in_never_deleted(lanes_db):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    a = wb.add_note(con, kind="lead", title="The plumber's invoice", body="Ask the plumber for it.", who="Andy", links=["FR1", "C1"])
    b = wb.add_note(con, kind="lead", title="Plumber invoice", body="Get the invoice from the plumber.", who="Hermes", links=["L2"])
    with pytest.raises(ArepoError, match="merge_notes"):
        wb.update_note(con, a, who="Andy", why="dup", status="merged")
    res = wb.merge_notes(con, a, b, who="Andy", why="same lead twice", ticked=True)
    assert set(res["links_carried"]) == {"FR1", "C1"}
    spare = wb.open_note(con, a)
    assert spare["status"] == "merged" and spare["merged_into"] == b and "Merged into" in spare["note"]
    assert {l["id"] for l in wb.open_note(con, b)["links"]} >= {"FR1", "C1", "L2"}
    with pytest.raises(ArepoError, match="was merged into"):
        wb.update_note(con, a, who="Andy", why="more", body="New words.")
    c = wb.add_note(con, kind="lead", title="Third", body="Another.", who="Andy")
    with pytest.raises(ArepoError, match="itself merged"):
        wb.merge_notes(con, c, a, who="Andy", why="x")
    assert a not in {n["note_id"] for n in wb.list_notes(con, status="live")["notes"]} and a in {n["note_id"] for n in wb.list_notes(con)["notes"]}
    assert _blocking(con) == 0


# ------------------------------------------------------------------------------------------------------------ the plug
def test_the_plug_keeps_the_lanes(lanes_db):
    from arepo.plug import build_server
    con = connect(lanes_db)
    move_in(con, who="Andy")
    folder = dr.case_folder(con)
    con.close()
    srv = build_server(lanes_db)
    assert "call review" in srv.instructions and "hang_on_front" in srv.instructions
    assert [f["title"] for f in _call(srv, "list_fronts")["result"]["fronts"]] == ["REPAIRS", "NOTICES"]
    n = _call(srv, "add_note", kind="lead", title="Ask about the boiler", body="The boiler was old.", filed_by="Hermes",
              next_move="The service log", links=["FR1"])["result"]["note_id"]
    assert _call(srv, "open_note", note_id=n)["result"]["on_fronts"] == ["FR1"]
    assert _call(srv, "list_notes", front="FR1")["result"]["total"] >= 1
    new = _call(srv, "add_front", title="Deposit", position="Not started.", filed_by="Hermes", aim="Get the deposit back")["result"]
    assert new["front_id"] == "FR6"
    assert _call(srv, "update_front", front_id="FR6", why="opened", filed_by="Hermes", win_if="The deposit returned")["result"]["version"] == 2
    assert _call(srv, "hang_on_front", front_id="FR6", ids=["L1"], filed_by="Hermes")["result"]["hung"] == ["L1"]
    assert _call(srv, "open_front", front_id="FR6")["result"]["on_this_front"]["evidence_wanted"][0]["item_id"] == "L1"
    item = _call(srv, "add_evidence", title="The deposit receipt", filed_by="Hermes", links=["FR6"])["result"]["item_id"]
    assert _call(srv, "update_evidence", item_id=item, why="asked by email", filed_by="Hermes", state="asked for")["result"]["state"] == "asked for"
    assert item in {e["item_id"] for e in _call(srv, "list_evidence_wanted")["result"]["items"]}
    path = os.path.join(folder, "deposit letter v1.txt")
    open(path, "w").write("v1")
    did = _call(srv, "add_draft", title="Deposit letter", kind="letter", filed_by="Hermes", front_id="FR6", file_path=path, label="v1")["result"]["draft_id"]
    outside = os.path.join(os.path.dirname(folder), "outside.txt")
    open(outside, "w").write("v2")
    assert "isn't in the case folder" in _call(srv, "update_draft", draft_id=did, why="v2", filed_by="Hermes", file_path=outside)["error"]
    path2 = os.path.join(folder, "deposit letter v2.txt")
    open(path2, "w").write("v2")
    refused = _call(srv, "update_draft", draft_id=did, why="v2, sent 2026-11-10", filed_by="Hermes", file_path=path2, label="v2",
                    status="sent")["error"]                                  # what he did with it is his to say
    assert "nothing is recorded as his" in refused and f'arepo draft-file {did} --status "sent" --file "{path2}" --label "v2"' in refused
    assert [f["label"] for f in _call(srv, "open_draft", draft_id=did)["result"]["files"]] == ["v1"]       # nothing was recorded
    assert _call(srv, "update_draft", draft_id=did, why="v2", filed_by="Hermes", file_path=path2, label="v2")["result"]["status"] == "draft"
    assert [f["label"] for f in _call(srv, "open_draft", draft_id=did)["result"]["files"]] == ["v1", "v2"]
    assert _call(srv, "list_drafts", front="FR6")["result"]["drafts"][0]["draft_id"] == did
    dup = _call(srv, "add_note", kind="lead", title="Boiler question", body="Ask about the old boiler.", filed_by="Hermes")["result"]["note_id"]
    refused = _call(srv, "merge_notes", spare=dup, into=n, why="same lead", filed_by="Hermes")["error"]   # the plug can't take it out of play
    assert "nothing leaves his sight" in refused and f"arepo note-merge {dup} {n}" in refused
    assert wb.merge_notes(connect(lanes_db), dup, n, who="Andy", why="same lead", ticked=True)["into"] == n   # the command line, on his yes
    r = _call(srv, "review")["result"]
    assert {f["front_id"] for f in r["fronts"]} == {"FR1", "FR2", "FR6"} and isinstance(r["memories"], str)
    assert run_check(connect(lanes_db))[1] == 0


# ------------------------------------------------------------------------------------------------------- bringing up to date
# The old databases are built from the schemas those versions shipped (frozen in tests/fixtures), not imitated.
def _v4_note(con, nid, kind, title, body, at, status="open"):
    """A working note filed the way Arepo did at schema 4: the row (its triggers keep version 1) and its log entry."""
    con.execute("INSERT INTO notes(note_id, kind, title, body, status, version, changed_at, changed_by, why) VALUES (?,?,?,?,?,1,?,'Andy','filed')",
                (nid, kind, title, body, status, at))
    audit(con, "Andy", "note-add", nid, {"version": 1, "kind": kind, "status": status, "links": [],
                                         "sha256": wb.version_sha(kind, title, body, status, None, None)})


def _v4_edit(con, nid, version, why, **new):
    sets = ", ".join(f"{k} = ?" for k in new)
    con.execute(f"UPDATE notes SET {sets}, version = ?, changed_at = '2026-10-02T00:00:00+00:00', changed_by = 'Andy', why = ? WHERE note_id = ?",
                [*new.values(), version, why, nid])
    n = con.execute("SELECT * FROM notes WHERE note_id = ?", (nid,)).fetchone()
    audit(con, "Andy", "note-edit", nid, {"version": version, "status": n["status"], "why": why,
                                          "sha256": wb.version_sha(n["kind"], n["title"], n["body"], n["status"], None, None)})


def _same_as_fresh(path, tmp_path):
    """A migrated database ends up with exactly the tables, triggers and indexes a new one has."""
    fresh = connect(str(tmp_path / "fresh.db"), create=True)
    names = lambda c: {(r[0], r[1]) for r in c.execute("SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}
    return names(connect(path)) == names(fresh)


def test_a_version_4_database_is_brought_up_to_5_with_every_note_version_kept(sample_db, tmp_path):
    db, _ = sample_db
    old = make_old_db(db, str(tmp_path / "v4.db"), "4")
    con = sqlite3.connect(old)
    con.row_factory = sqlite3.Row
    _v4_note(con, "N1", "lead", "A lead", "First words.", "2026-10-01T00:00:00+00:00")
    _v4_edit(con, "N1", 2, "more came back", body="More words.", status="working")
    _v4_note(con, "N2", "memory", "m", "I saw the leak.", "2026-10-01T00:00:00+00:00")
    con.execute("INSERT INTO statements(statement_id, text, given_by, settled_at, settled_by, from_note, from_version) "
                "VALUES ('ST1', 'I saw the leak.', 'Andy', '2026-10-02T00:00:00+00:00', 'Andy', 'N2', 1)")
    audit(con, "Andy", "settle", "ST1", {"from_note": "N2", "from_version": 1, "given_by": "Andy", "replaces": None,
                                         "sha256": wb.statement_sha("I saw the leak.", "Andy")})
    _v4_edit(con, "N2", 2, "settled as ST1", status="in record")
    con.execute("INSERT INTO note_links(note_id, target_id, added_at, added_by) VALUES ('N2', 'ST1', '2026-10-02T00:00:00+00:00', 'Andy')")
    audit(con, "Andy", "note-link", "N2", {"targets": ["ST1"]})
    con.commit()
    con.close()
    with pytest.raises(ArepoError, match="arepo migrate"):
        connect(old)
    assert "version 12" in migrate(old, who="test")
    assert _same_as_fresh(old, tmp_path)
    con = connect(old)
    assert _blocking(con) == 0
    assert [tuple(r) for r in con.execute("SELECT note_id, version, status FROM notes ORDER BY note_id")] == [("N1", 2, "working"), ("N2", 2, "in record")]
    assert con.execute("SELECT count(*) FROM note_versions").fetchone()[0] == 4
    assert "'merged'" in con.execute("SELECT sql FROM sqlite_master WHERE name = 'notes'").fetchone()[0]
    for sql in ("DELETE FROM notes WHERE note_id = 'N1'", "INSERT OR REPLACE INTO notes(note_id, kind, title, body, status, version, changed_at, "
                "changed_by) VALUES ('N1','lead','A lead','Other words.','open',1,'x','y')", "DELETE FROM note_links"):
        with pytest.raises(sqlite3.DatabaseError):
            con.execute(sql)      # the guards are there, the notes table's with its new columns
    con.rollback()
    wb.update_note(con, "N1", who="Andy", why="a next move", next_move="Ask the plumber")
    wb.add_note(con, kind="lead", title="Spare", body="Words.", who="Andy")
    wb.merge_notes(con, "N3", "N1", who="Andy", why="duplicate", ticked=True)
    fr.add_front(con, title="Repairs", position="Starting.", who="Andy")
    assert _blocking(con) == 0
    assert "Nothing to do" in migrate(old)


def test_a_version_3_database_like_sonics_is_brought_up_to_5_and_moved_in(lanes_db, tmp_path):
    old = make_old_db(lanes_db, str(tmp_path / "v3.db"), "3")
    assert "version 12" in migrate(old, who="test")
    assert _same_as_fresh(old, tmp_path)
    con = connect(old)
    assert _blocking(con) == 0
    rep = move_in(con, who="Andy")
    assert rep["fronts"]["fronts"] == ["REPAIRS", "NOTICES"] and rep["evidence_wanted"]["items"] == 5
    assert _blocking(con) == 0


def test_session_start_is_one_call_and_matches_the_tools_it_replaces(lanes_db):
    """One round trip instead of seven: each part is exactly what its own tool gives, and mark=False leaves the bookmark."""
    from arepo.plug import build_server
    con = connect(lanes_db)
    move_in(con, who="Andy")
    con.close()
    srv = build_server(lanes_db)
    one = _call(srv, "session_start", given_to="Andy", mark=False)["result"]
    assert one["case_info"] == _call(srv, "case_info")["result"]
    assert one["check"] == _call(srv, "check")["result"]
    assert one["clocks"] == _call(srv, "clocks")["result"]
    assert one["clocks_within_21_days"] == _call(srv, "clocks", within_days=21)["result"]
    assert one["fronts"] == _call(srv, "list_fronts")["result"]
    assert one["open_register"] == _call(srv, "open_register")["result"]
    assert one["review"].keys() == _call(srv, "review")["result"].keys()
    assert one["progress"].keys() == _call(srv, "progress", given_to="Andy", mark=False)["result"].keys()
    con = connect(lanes_db)
    marks = lambda: con.execute("SELECT count(*) FROM audit").fetchone()[0]
    before = marks()
    _call(srv, "session_start", given_to="Andy", mark=False)
    assert marks() == before                                   # a review or a scheduled job moves nothing
    _call(srv, "session_start", given_to="Andy")
    assert marks() == before                                   # no mark given: opening a chat never moves the bookmark
    _call(srv, "progress", given_to="Andy")
    assert marks() == before                                   # nor does progress, unless it is asked to
    _call(srv, "session_start", given_to="Andy", mark=True)
    assert marks() > before                                    # a person who chooses to mark signs the bookmark
    con.close()
    assert "error" in _call(srv, "session_start", given_to="", mark=True)   # a bookmark that is moved must be signed


def test_session_start_with_no_mark_leaves_bookmark_and_audit_unchanged(lanes_db):
    """The outside review's finding: opening a chat (session_start with no mark) used to move the bookmark and write an audit event."""
    from arepo import progress as prog
    from arepo.plug import build_server
    con = connect(lanes_db)
    move_in(con, who="Andy")
    con.close()
    srv = build_server(lanes_db)
    con = connect(lanes_db)
    state = lambda: (con.execute("SELECT count(*), max(seq) FROM audit").fetchone()[:], prog._since(con))
    before = state()
    _call(srv, "session_start", given_to="Andy")
    _call(srv, "session_start", given_to="")
    _call(srv, "progress", given_to="Andy")
    assert state() == before
    _call(srv, "progress", given_to="Andy", mark=True)
    assert state() != before                                   # asking for 'progress' by name moves it
    con.close()


def test_fronts_now_gives_every_live_fronts_words_in_one_read(lanes_db):
    from arepo.plug import build_server
    con = connect(lanes_db)
    move_in(con, who="Andy")
    con.close()
    srv = build_server(lanes_db)
    _call(srv, "add_front", title="Deposit", position="Not started.", filed_by="Hermes", aim="Get the deposit back")
    _call(srv, "add_front", title="Old point", position="Given up.", filed_by="Hermes", state="dropped")
    now = _call(srv, "fronts_now")["result"]
    for f in now["fronts"] + now["top_of_lane"]:
        whole = _call(srv, "open_front", front_id=f["front_id"])["result"]
        assert f["position"] == whole["position"] and f["version"] == whole["version"]      # the same words, uncut
    titles = [f["title"] for f in now["fronts"]]
    assert "Deposit" in titles and "Old point" not in titles and "Old point" not in json.dumps(now["top_of_lane"])
    assert "dropped" in now["left_out"]
    deposit = next(f for f in now["fronts"] if f["title"] == "Deposit")
    assert deposit["aim"] == "Get the deposit back" and deposit["not_written_yet"] == ["what would win it", "what would lose it"]
    assert "Old point" in [f["title"] for f in _call(srv, "fronts_now", include_closed=True)["result"]["fronts"]]
