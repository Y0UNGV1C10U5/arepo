"""Owner-side review, made-up data only. Expected failures are defects, not fixes."""
import json
import sqlite3

import pytest

from arepo import proposals, record
from arepo.check import run_check
from arepo.db import connect


def tick(con, proposal):
    record.decide_proposal(con, proposal["proposal_id"], accept=True, who="Owner")
    con.commit()


def test_approved_fact_rewrite_must_be_refused_or_detected(sample_db):
    con = connect(sample_db[0])
    tick(con, record.propose_fact(con, date_text="2026-11-10", title="Payment", body="No payment was made.",
                                  sources=["C1"], proposed_by="AI"))
    head = con.execute("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()[0]
    try:
        con.execute("UPDATE facts SET body = 'Payment was made in full.', created_by = 'Someone else' WHERE status = 'approved'")
        con.commit()
    except sqlite3.DatabaseError:
        con.rollback()
        return
    assert con.execute("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()[0] == head
    assert run_check(con)[1] > 0, "CLEAN after rewriting an approved fact, with all triggers intact and the same log head"


def test_deleted_fact_source_must_break_the_check(sample_db):
    # Changed after the review (11 November 2026): the entry is banked the way Arepo banks one, vouched for by the log, and
    # deleting it is now refused; set the triggers aside to delete it anyway, and the check must still catch it.
    from conftest import force
    con = connect(sample_db[0])
    force(con, "INSERT INTO bank(bank_id,kind,label,title,text) VALUES ('S9.9','section','9.9','Extra letter','No consent was given.')",
          revouch=[("bank", "S9.9")])
    tick(con, record.propose_fact(con, date_text="2026-11-10", title="Consent", body="No consent was given.",
                                  sources=["S9.9"], proposed_by="AI"))
    assert run_check(con)[1] == 0
    try:
        con.execute("DELETE FROM bank WHERE bank_id = 'S9.9'")
        raise AssertionError("deleting banked text a fact rests on wasn't refused")
    except sqlite3.DatabaseError:
        con.rollback()
    force(con, "DELETE FROM bank WHERE bank_id = 'S9.9'")
    text, blocking, _ = run_check(con)
    assert blocking > 0 and "point at things that aren't in the record" in text, text


@pytest.mark.parametrize("table", ["depends", "channel_reads"])
def test_schema8_kept_rows_cannot_be_replaced(sample_db, table):
    from arepo.joins import add_dependency
    from arepo.progress import record_channel_read
    con = connect(sample_db[0])
    if table == "depends":
        add_dependency(con, from_id="K1", kind="waits on", on_id="K2", who="Owner", why="Court order")
        sql = ("INSERT OR REPLACE INTO depends(from_id,kind,on_id,why,added_at,added_by,ended_at) "
               "VALUES ('K1','waits on','K2','No longer matters','2026-11-10','AI','2026-11-10')")
    else:
        record_channel_read(con, channel="Gmail", read_by="Owner", read_at="2026-11-01T00:00:00+00:00")
        sql = ("INSERT OR REPLACE INTO channel_reads(read_no,channel,read_at,read_by,recorded_at) "
               "VALUES (1,'Gmail','2099-01-01T00:00:00+00:00','AI','2026-11-10')")
    head = con.execute("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()[0]
    try:
        con.execute(sql)
        con.commit()
    except sqlite3.DatabaseError:
        con.rollback()
        return
    assert con.execute("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()[0] == head
    assert run_check(con)[1] > 0, f"CLEAN after replacing kept {table} without dropping any trigger"


def test_change_version_provenance_cannot_be_replaced(sample_db):
    con = connect(sample_db[0])
    tick(con, proposals.propose_change(con, row_id="K1", changes={"owner": "Owner"}, why="Order received",
                                      sources=["C1"], proposed_by="AI"))
    row = dict(con.execute("SELECT * FROM row_versions WHERE row_id='K1' AND version=2").fetchone())
    row.update(made_by="Impostor", made_at="1999-01-01", why="Invented reason", sources_json=json.dumps(["C2"]))
    try:
        con.execute(f"INSERT OR REPLACE INTO row_versions({','.join(row)}) VALUES ({','.join('?' for _ in row)})", tuple(row.values()))
        con.commit()
    except sqlite3.DatabaseError:
        con.rollback()
        return
    assert run_check(con)[1] > 0, "CLEAN after changing the tick's identity, time, reason and sources with the log unchanged"


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="B5: a progress bookmark advances over a concurrent write it never reported")
def test_progress_cannot_skip_a_concurrent_note(sample_db, monkeypatch):
    from arepo import progress, notes
    db = sample_db[0]
    con = connect(db)
    progress.progress(con, who="Owner")
    original = progress._what_moved
    added = []

    def interleave(connection, seq):
        result = original(connection, seq)
        other = connect(db)
        try:
            added.append(notes.add_note(other, kind="lead", title="New witness", body="Ask about the delivery.",
                                        next_move="Call witness", who="Owner"))
        finally:
            other.close()
        return result

    monkeypatch.setattr(progress, "_what_moved", interleave)
    first = progress.progress(con, who="Owner")
    monkeypatch.setattr(progress, "_what_moved", original)
    second = progress.progress(con, who="Owner", mark=False)
    shown = first["workbench"]["new_notes"]["items"] + second["workbench"]["new_notes"]["items"]
    assert added[0] in {r["note_id"] for r in shown}, "The concurrent note appeared in neither progress update"
