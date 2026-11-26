import asyncio
import json
import os
import re
import sqlite3

import pytest

from arepo import record
from arepo.check import run_check
from arepo.db import ArepoError, connect, verify_audit
from arepo.importers.legacy_spine import extract_refs, parse_date
from arepo.search import NOT_A_READ, search


def test_import_counts_match_the_source(sample_db):
    db, rep = sample_db
    assert rep["facts"] == 4
    assert rep["correspondence"] == 2
    assert rep["contradictions"] == 2
    assert rep["clocks"] == 2
    assert rep["documents"] == 4
    assert rep["pages"] == 6          # 7 ledger rows, one of them a second look at the same page
    assert rep["page_reviews"] == 7
    assert rep["bank_pinpoints"] == 3
    assert rep["bank_blocks"] == 2
    con = connect(db)
    assert con.execute("SELECT count(*) FROM facts WHERE status = 'imported'").fetchone()[0] == 4
    stamps = [r[0] for r in con.execute("SELECT stamp FROM pages ORDER BY stamp")]
    assert stamps[0] == "SMP000001" and len(set(stamps)) == len(stamps)


def test_text_is_carried_word_for_word(sample_db):
    db, _ = sample_db
    con = connect(db)
    body = con.execute("SELECT body FROM facts WHERE fact_id = 'F0001'").fetchone()[0]
    assert body == "The tenant writes to the manager. [RECORD — §6.1; C1–C2]"
    pin = con.execute("SELECT text FROM bank WHERE bank_id = 'P6.2.1'").fetchone()[0]
    assert "More lease words that belong to 6.2.1." in pin and "pet clause" not in pin


def test_check_is_clean_and_reports_what_it_should(sample_db):
    db, _ = sample_db
    con = connect(db)
    text, blocking, s = run_check(con)
    assert blocking == 0, text
    assert s["pages_banked_outside"] == 1
    assert s["documents_with_missing_pages"] == 1 and s["missing_pages"] == 1
    assert s["pages_looked_at_more_than_once"] == 1
    assert s["correspondence_resolved"] == 1 and s["correspondence_register_only"] == 1
    assert s["facts_without_any_reference"] == 1
    assert "RECORD CHECK:" in text.splitlines()[-1]


def test_check_catches_a_broken_reference(sample_db):
    from conftest import force
    db, _ = sample_db
    con = connect(db)
    sql = "UPDATE fact_sources SET resolved = 0, target_id = '6.99' WHERE ref_kind = 'bank_section' AND fact_id = 'F0001'"
    with pytest.raises(sqlite3.DatabaseError, match="kept as it went into the record"):
        con.execute(sql)                                  # refused
    con.rollback()
    force(con, sql)                                       # and caught, when someone sets the triggers aside to do it
    text, blocking, _ = run_check(con)
    assert blocking >= 2 and "F0001" in text and "changed since the log vouched for them" in text


def test_search_returns_pointers_not_reads(sample_db):
    db, _ = sample_db
    con = connect(db)
    hits = search(con, "hot water")
    assert hits and all(h["note"] == NOT_A_READ for h in hits)
    assert all(set(h) == {"kind", "id", "title", "snippet", "note"} for h in hits)
    assert search(con, '"pet clause"')[0]["id"].startswith("S6.2")


def test_open_bank_in_parts_reads_the_whole_entry(sample_db):
    db, _ = sample_db
    con = connect(db)
    full = con.execute("SELECT text FROM bank WHERE bank_id = 'S6.1'").fetchone()[0]
    got, start = "", 0
    while start is not None:
        part = record.open_bank(con, "S6.1", start_char=start, max_chars=1000)
        got += part["text"]
        start = part["next_start"]
    assert got == full


def test_open_page_says_where_its_words_are(sample_db):
    db, _ = sample_db
    con = connect(db)
    p = record.open_page(con, "SMP000001")
    assert p["page"] == 1 and len(p["looks"]) == 2 and p["words_banked_in"]["id"] == "S6.1"
    outside = record.open_page(con, "photo.jpg page 1")
    assert outside["words_banked_in"] is None and "outside OCR bank" in outside["note"]


def test_a_proposal_changes_nothing_until_ticked(sample_db):
    db, _ = sample_db
    con = connect(db)
    before = con.execute("SELECT count(*) FROM facts").fetchone()[0]
    res = record.propose_fact(con, date_text="2024-04-01", title="A new fact", body="Something happened.", sources=["SMP000004"], proposed_by="a model")
    assert res["status"] == "pending"
    assert con.execute("SELECT count(*) FROM facts").fetchone()[0] == before
    msg = record.decide_proposal(con, res["proposal_id"], accept=True, who="Andy")
    con.commit()
    assert "It is now fact" in msg
    f = con.execute("SELECT status, created_by FROM facts ORDER BY fact_id DESC LIMIT 1").fetchone()
    assert (f["status"], f["created_by"]) == ("approved", "Andy")
    total, bad = verify_audit(con)
    assert bad is None and total == 3


def test_a_proposal_needs_a_real_source(sample_db):
    db, _ = sample_db
    con = connect(db)
    with pytest.raises(ArepoError):
        record.propose_fact(con, date_text="2024", title="t", body="b", sources=[], proposed_by="m")
    with pytest.raises(ArepoError):
        record.propose_fact(con, date_text="2024", title="t", body="b", sources=["NOPE123"], proposed_by="m")


def test_the_audit_log_refuses_edits_and_the_checker_catches_tampering(sample_db):
    db, _ = sample_db
    con = connect(db)
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("UPDATE audit SET actor = 'someone' WHERE seq = 1")
    con.execute("DROP TRIGGER audit_no_update")
    con.execute("UPDATE audit SET actor = 'someone' WHERE seq = 1")
    con.commit()
    total, bad = verify_audit(con)
    assert bad == 1
    _, blocking, _ = run_check(con)
    assert blocking >= 1


def test_dates_as_written():
    assert parse_date("2024-09-02") == ("2024-09-02", "2024-09-02", "day")
    assert parse_date("2024-02") == ("2024-02-01", "2024-02-29", "month")
    assert parse_date("2025") == ("2025-01-01", "2025-12-31", "year")
    assert parse_date("~2025-11-Late")[2] == "approximate"
    assert parse_date("sometime") == (None, None, "unknown")


def test_references_are_found_and_ranges_expanded():
    refs = extract_refs("See §6.13 and App. 6.120.2, C13–C15, D4 and [6.2.1]. Not §583.150 or Part 7 §7.4.")
    got = {(k, l) for _, k, l in refs}
    assert ("bank_section", "6.13") in got and ("bank_pinpoint", "6.120.2") in got and ("bank_pinpoint", "6.2.1") in got
    assert {("correspondence", "C13"), ("correspondence", "C14"), ("correspondence", "C15")} <= got
    assert ("contradiction", "D4") in got
    assert not any(l.startswith("583") or l.startswith("7.") for _, _, l in refs)


def test_the_plug_offers_the_right_tools_and_never_changes_the_record(sample_db):
    from arepo.plug import build_server
    db, _ = sample_db
    server = build_server(db)
    tools = asyncio.run(server.list_tools())
    names = {t.name for t in tools}
    assert names == {"case_info", "search", "open_fact", "open_bank", "open_page", "timeline", "clocks", "contradictions",
                     "correspondence", "check", "propose_fact", "list_proposals", "list_open_items",
                     "open_statement", "list_notes", "open_note", "add_note", "update_note", "merge_notes", "review",
                     "list_fronts", "open_front", "add_front", "update_front", "hang_on_front",
                     "list_evidence_wanted", "open_evidence", "add_evidence", "update_evidence",
                     "list_drafts", "open_draft", "add_draft", "update_draft",
                     "list_discovery", "open_discovery", "add_discovery", "update_discovery", "log_discovery_served", "propose_discovery_clock",
                     "intake_tray", "add_document", "intake_start", "render_page", "record_look", "read_mark", "resolve_mark",
                     "extract_page", "page_done", "intake_status", "intake_done",
                     "propose_clock", "propose_letter", "propose_contradiction", "propose_change", "progress", "open_register",
                     "add_arrival", "mark_candidates", "compare_marks", "session_start", "fronts_now", "open_by_number", "open_many", "brief",
                     "list_rulings", "add_ruling", "update_ruling", "list_decisions", "add_decision", "update_decision",
                     "add_dependency", "end_dependency", "list_dependencies", "record_channel_read",
                     "waiting_on_you", "report_to_file", "propose_changes", "add_rulings", "add_dependencies", "file_away", "inbox_left",
                     "list_docket", "open_docket_entry", "add_docket_entry", "add_docket_entries", "update_docket_entry",
                     "list_costs", "open_cost", "add_cost", "add_costs", "update_cost",
                     "list_authorities", "open_authority", "add_authority", "update_authority", "check_authority", "use_authority",
                     "email_headers", "email_thread", "court_docket",
                     "hand_over", "list_handovers", "close_handover",
                     "read_journal", "journal_start"}                       # R170: the case journal is read here and written by its job alone
    # It can propose facts, clocks, letters and contradictions (and changes to them), keep the workbench and its lanes, and take in new documents
    # page by page (looks and machine-read text, never facts). Nothing it offers ticks, settles, deletes or edits the record.
    assert {n for n in names if n.startswith(("add", "update", "propose", "merge", "hang"))} == {
        "propose_fact", "propose_clock", "propose_letter", "propose_contradiction", "propose_change", "add_note", "update_note",
        "merge_notes", "add_front", "update_front", "hang_on_front", "add_evidence", "update_evidence", "add_draft", "update_draft", "add_document",
        "add_arrival", "add_ruling", "update_ruling", "add_decision", "update_decision", "add_dependency",
        "propose_changes", "add_rulings", "add_dependencies", "add_docket_entry", "add_docket_entries", "update_docket_entry",
        "add_cost", "add_costs", "update_cost", "add_authority", "update_authority",
        "add_discovery", "update_discovery", "propose_discovery_clock"}
    assert not any(n.startswith(("delete", "edit", "write", "accept", "reject", "settle", "tick", "remove")) for n in names)
