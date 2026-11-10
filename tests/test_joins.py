"""Schema 8, the joins (sitting 12): a clock's kind (a date, a window or a condition) and whose move it is, a contradiction's
side, the rulings, the decisions owed, dependencies and channel reads. Both reviews of 10 November 2026 asked for them.
Made-up data only."""
import sqlite3

import pytest

from arepo import proposals, record
from arepo.check import run_check
from arepo.db import ArepoError, connect, migrate


def _tick(con, pid, who="Andy"):
    msg = record.decide_proposal(con, pid, accept=True, who=who)
    con.commit()
    return msg


def test_a_version_7_record_comes_up_to_8_with_every_fingerprint_still_holding(sample_db, tmp_path):
    from conftest import make_old_db
    db, _ = sample_db
    con = connect(db)
    # Before the update: a ticked change (so a version is kept), a ticked-in contradiction and a ticked-in clock.
    _tick(con, proposals.propose_change(con, row_id="K2", changes={"status": "vacated"}, why="made up", sources=["C1"],
                                        proposed_by="m")["proposal_id"])
    _tick(con, proposals.propose_contradiction(con, title="t", evidence="e", why="w", sources=["C1", "C2"], proposed_by="m")["proposal_id"])
    _tick(con, proposals.propose_clock(con, label="A made-up reply", due_date="2027-01-20", sources=["C1"], proposed_by="m")["proposal_id"])
    con.close()
    old = make_old_db(db, str(tmp_path / "v7.db"), "7")
    assert "up to version 8" in migrate(old, who="test")
    con = connect(old)
    text, blocking, _ = run_check(con)
    assert blocking == 0, text                                     # nothing made before schema 8 reads as altered
    cols = {r[1] for r in con.execute("PRAGMA table_info(clocks)")}
    assert {"kind", "starts_on", "ends_on", "condition_text", "owner"} <= cols
    assert "side" in {r[1] for r in con.execute("PRAGMA table_info(contradictions)")}
    with pytest.raises(sqlite3.DatabaseError, match="ticked change"):
        con.execute("UPDATE clocks SET owner = 'Andy' WHERE clock_id = 'K1'")      # the new columns change only by a tick
    pid = proposals.propose_change(con, row_id="K2", changes={"kind": "window", "starts_on": "2027-01-06", "ends_on": "2027-01-13",
                                                              "owner": "both"}, why="made up: dates offered", sources=["C1"],
                                   proposed_by="m")["proposal_id"]
    assert "version 3" in _tick(con, pid)
    k2 = con.execute("SELECT * FROM clocks WHERE clock_id = 'K2'").fetchone()
    assert (k2["kind"], k2["starts_on"], k2["ends_on"], k2["owner"], k2["due_date"]) == ("window", "2027-01-06", "2027-01-13", "both", "2027-01-06")
    assert run_check(con)[1] == 0
    assert "kind" not in proposals.versions(con, "K2")[1]["fields"]  # version 2, kept before schema 8, is as it was


def test_a_window_and_a_condition_tick_in_whole_and_a_bad_shape_is_refused(sample_db):
    db, _ = sample_db
    con = connect(db)
    w = proposals.propose_clock(con, label="Mediation, a made-up day from the dates offered", kind="window", starts_on="2027-01-06",
                                ends_on="2027-01-13", owner="both", sources=["C1"], proposed_by="m")
    _tick(con, w["proposal_id"])
    k = con.execute("SELECT * FROM clocks ORDER BY rowid DESC LIMIT 1").fetchone()
    assert (k["kind"], k["due_date"], k["ends_on"], k["owner"]) == ("window", "2027-01-06", "2027-01-13", "both")
    assert k["due_text"] == "from Wednesday 6 January 2027 to Wednesday 13 January 2027"
    c = proposals.propose_clock(con, label="Serve the offer", kind="condition", condition_text="the amended complaint is file-stamped",
                                owner="Andy", sources=["C1"], proposed_by="m")
    _tick(con, c["proposal_id"])
    k = con.execute("SELECT * FROM clocks ORDER BY rowid DESC LIMIT 1").fetchone()
    assert k["due_date"] is None and k["kind"] == "condition" and k["due_text"] == "when the amended complaint is file-stamped"
    assert run_check(con)[1] == 0
    for bad, why in (({"kind": "window", "starts_on": "2027-01-06"}, "last day"),
                     ({"kind": "window", "starts_on": "2027-01-13", "ends_on": "2027-01-06"}, "after it ends"),
                     ({"kind": "date", "due_date": "2027-01-06", "starts_on": "2027-01-06"}, "Only a window"),
                     ({"kind": "condition"}, "has to happen first"),
                     ({"kind": "someday", "due_date": "2027-01-06"}, "is one of")):
        with pytest.raises(ArepoError, match=why):
            proposals.propose_clock(con, label="x", sources=["C1"], proposed_by="m", **bad)


def test_a_contradiction_is_sorted_by_side_only_by_a_tick(sample_db):
    db, _ = sample_db
    con = connect(db)
    with pytest.raises(ArepoError, match="their evidence"):
        proposals.propose_change(con, row_id="D1", changes={"side": "theirs"}, why="w", sources=["C1"], proposed_by="m")
    with pytest.raises(sqlite3.DatabaseError, match="ticked change"):
        con.execute("UPDATE contradictions SET side = 'their evidence' WHERE d_id = 'D1'")
    con.rollback()
    pid = proposals.propose_change(con, row_id="D1", changes={"side": "Their evidence"}, why="made up: their two letters disagree",
                                   sources=["C1"], proposed_by="m")["proposal_id"]
    _tick(con, pid)
    assert con.execute("SELECT side FROM contradictions WHERE d_id = 'D1'").fetchone()[0] == "their evidence"
    assert run_check(con)[1] == 0
