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
    assert "up to version 10" in migrate(old, who="test")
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


def _call(server, tool, **args):
    import asyncio
    import json
    res = asyncio.run(server.call_tool(tool, args))
    return json.loads(res.content[0].text)


def _front(con, title="SETTLEMENT"):
    from arepo import fronts as fr
    con.execute("BEGIN IMMEDIATE")
    fid = fr.add_front(con, title=title, position="Made up: the offer comes first, then mediation if it lapses.", who="m",
                       aim="A made-up aim")
    con.commit()
    return fid


def test_the_brief_catches_mediation_planned_before_the_hearing_the_offer_waits_on(sample_db):
    """Today's real miss, made up: the offer waits on a hearing on 15 January; mediation is planned to follow the offer;
    the mediation dates offered (6 to 13 January) all fall before the hearing. Nothing joined them, so a sound-looking
    answer left mediation out. Linked, the order check says it before anyone has to notice."""
    from arepo import joins
    db, _ = sample_db
    con = connect(db)
    fid = _front(con)
    ticks = [proposals.propose_clock(con, label="Hearing on the amendment", due_date="2027-01-15", owner="the court", sources=["C1"],
                                     proposed_by="m"),
             proposals.propose_clock(con, label="Serve the offer", kind="condition", condition_text="the amended complaint is file-stamped",
                                     owner="Andy", sources=["C1"], proposed_by="m"),
             proposals.propose_clock(con, label="Mediation", kind="window", starts_on="2027-01-06", ends_on="2027-01-13", owner="both",
                                     sources=["C1"], proposed_by="m")]
    ids = []
    for t in ticks:
        _tick(con, t["proposal_id"])
        ids.append(con.execute("SELECT clock_id FROM clocks ORDER BY rowid DESC LIMIT 1").fetchone()[0])
    hearing, offer, mediation = ids
    from arepo import fronts as fr
    fr.hang_on_front(con, fid, ids, who="m")
    assert joins.order_check(con)["collisions"] == []                  # not linked yet: nothing to check, and it says why
    joins.add_dependency(con, from_id=offer, kind="waits on", on_id=hearing, who="m", why="made up: the offer serves after the file-stamp")
    joins.add_dependency(con, from_id=mediation, kind="follows", on_id=offer, who="m", why="made up: mediation if the offer lapses")
    col = joins.order_check(con)["collisions"]
    assert len(col) == 1 and col[0]["item"] == mediation and col[0]["behind"] == hearing and col[0]["verdict"] == "falls before"
    assert "Wednesday 6 January 2027 to Wednesday 13 January 2027" in col[0]["says"] and "Friday 15 January 2027" in col[0]["says"]
    b = joins.brief(con, as_of="2026-11-10T12:00:00+00:00")
    front = next(f for f in b["fronts"] if f["front_id"] == fid)
    assert [d["clock_id"] for d in front["dates"]] == [mediation, hearing, offer]      # windows by first day; a condition last
    assert front["next"]["clock_id"] == mediation and front["dates"][1]["whose_move"] == "the court"
    assert {w["item"] for w in front["waits_on"]} == {offer, mediation}
    assert b["order"]["collisions"][0]["item"] == mediation
    # Fix the plan: mediation moved after the hearing (a ticked change), and the check goes quiet.
    _tick(con, proposals.propose_change(con, row_id=mediation, changes={"starts_on": "2027-01-18", "ends_on": "2027-01-22"},
                                        why="made up: new dates", sources=["C1"], proposed_by="m")["proposal_id"])
    assert joins.order_check(con)["collisions"] == []
    assert run_check(con)[1] == 0


def test_overlapping_dates_may_fall_before_and_a_loop_is_named(sample_db):
    from arepo import joins
    db, _ = sample_db
    con = connect(db)
    a = proposals.propose_clock(con, label="A", kind="window", starts_on="2027-02-01", ends_on="2027-02-10", sources=["C1"], proposed_by="m")
    b = proposals.propose_clock(con, label="B", due_date="2027-02-05", sources=["C1"], proposed_by="m")
    ids = []
    for t in (a, b):
        _tick(con, t["proposal_id"])
        ids.append(con.execute("SELECT clock_id FROM clocks ORDER BY rowid DESC LIMIT 1").fetchone()[0])
    joins.add_dependency(con, from_id=ids[0], kind="follows", on_id=ids[1], who="m", why="w")
    assert joins.order_check(con)["collisions"][0]["verdict"] == "may fall before"
    msg = joins.add_dependency(con, from_id=ids[1], kind="waits on", on_id=ids[0], who="m", why="w")["message"]
    assert "closes a loop" in msg and joins.order_check(con)["loops"]
    joins.end_dependency(con, from_id=ids[1], kind="waits on", on_id=ids[0], who="m", why="made up: no longer holds")
    assert joins.order_check(con)["loops"] == []
    with pytest.raises(sqlite3.DatabaseError, match="kept as it was made"):
        con.execute("DELETE FROM depends")
    con.rollback()


def test_rulings_and_decisions_owed_are_versioned_lanes_the_check_covers(sample_db):
    from arepo import joins
    db, _ = sample_db
    con = connect(db)
    fid = _front(con)
    r1 = joins.add_ruling(con, title="Offer after the file-stamp", words="Made up: the offer serves only after the amended complaint is file-stamped.",
                          who="Andy", status="waiting on Andy", fronts=[fid])["ruling_id"]
    q1 = joins.add_decision(con, question="Made up: hold mediation before the hearing, or ask to move it?", who="Hermes",
                            blocks="the mediation date", fronts=[fid])["decision_id"]
    assert (r1, q1) == ("RU1", "Q1")
    joins.update_ruling(con, r1, who="Andy", why="made up: his word in chat", status="in force", ticked=True)
    r2 = joins.add_ruling(con, title="Offer after the hearing", words="Made up: replaced.", who="Andy", ticked=True)["ruling_id"]
    joins.update_ruling(con, r1, who="Andy", why="made up: replaced by RU2", superseded_by=r2, ticked=True)
    assert joins.open_ruling(con, r1)["status"] == "superseded" and len(joins.open_ruling(con, r1)["versions"]) == 3
    with pytest.raises(ArepoError, match="his words"):
        joins.update_decision(con, q1, who="Hermes", why="w", status="answered")
    joins.update_decision(con, q1, who="Hermes", why="made up: Andy answered in chat", answer="Ask to move it.", ticked=True)
    assert joins.list_decisions(con)["count"] == 0 and joins.list_decisions(con, "answered")["items"][0]["answer"] == "Ask to move it."
    from arepo import fronts as fr
    assert fr.hang_on_front(con, fid, [r2, q1], who="m")["hung"] == [r2]          # Q1 was already on it
    assert fid in joins.open_ruling(con, r2)["fronts"]
    text, blocking, _ = run_check(con)
    assert blocking == 0, text                                      # the new lanes' versions are in the log, checked like fronts
    with pytest.raises(sqlite3.DatabaseError, match="adding a new version"):
        con.execute("UPDATE rulings SET words = 'x' WHERE ruling_id = 'RU1'")
    con.rollback()
    with pytest.raises(sqlite3.DatabaseError, match="kept"):
        con.execute("DELETE FROM decisions WHERE decision_id = 'Q1'")
    con.rollback()


def test_the_plug_opens_by_number_finds_ids_and_records_channel_reads(sample_db):
    from arepo.plug import build_server
    db, _ = sample_db
    srv = build_server(db)
    k = _call(srv, "open_by_number", item_id="K2")["result"]
    assert k["clock_id"] == "K2"
    refused = _call(srv, "propose_change", row_id="K2", changes={"owner": "the court"}, why="made up", sources=["C1"], proposed_by="m")
    assert "C1" in refused["error"]                                   # the source must be read first; the clock was, by its number
    _call(srv, "open_by_number", item_id="C1")
    assert _call(srv, "propose_change", row_id="K2", changes={"owner": "the court"}, why="made up", sources=["C1"],
                 proposed_by="m")["result"]["kind"] == "change"
    assert _call(srv, "open_by_number", item_id="D1")["result"]["d_id"] == "D1"
    hits = _call(srv, "search", query="D1")["result"]
    assert hits[0]["id"] == "D1" and "exact id" in hits[0]["note"]
    q = _call(srv, "add_decision", question="Made up: which date?", filed_by="Hermes")["result"]["decision_id"]
    assert _call(srv, "search", query=q)["result"][0]["id"] == q
    assert _call(srv, "open_by_number", item_id=q)["result"]["question"] == "Made up: which date?"
    reg = _call(srv, "open_register")["result"]
    assert reg["last_read"]["channels"][0] == {"channel": "Gmail", "last_read": None, "note": "never recorded"}
    _call(srv, "record_channel_read", channel="gmail", read_by="Hermes", how="Gmail search, whole inbox")
    gm = _call(srv, "open_register")["result"]["last_read"]["channels"][0]
    assert gm["channel"] == "Gmail" and gm["by"] == "Hermes" and gm["last_read"]
    one = _call(srv, "session_start", given_to="Andy", mark=False)["result"]
    assert "order" in one["brief"] and "fronts" in one["brief"]


def test_every_document_read_carries_a_source_card(sample_db, tmp_path):
    """Gate 2 asks where the original is, what kind of file it is and how its words were read before the first claim about
    it. The reads now say so themselves (the outside review's H11)."""
    import hashlib
    db, _ = sample_db
    con = connect(db)
    page = con.execute("SELECT stamp, doc_id FROM pages ORDER BY stamp LIMIT 1").fetchone()
    card = record.open_page(con, page["stamp"])["source_card"]
    assert card["doc_id"] == page["doc_id"] and card["held"] in ("not held on this computer", "held, the same file")
    f = tmp_path / "original.pdf"
    f.write_bytes(b"%PDF made up")
    sha = hashlib.sha256(f.read_bytes()).hexdigest()
    con.execute("UPDATE documents SET held_at = ?, held_sha256 = ?, held_how = 'fingerprint' WHERE doc_id = ?", (str(f), sha, page["doc_id"]))
    assert record.source_card(con, page["doc_id"])["held"] == "held, the same file"
    f.write_bytes(b"%PDF made up, then changed")
    assert record.source_card(con, page["doc_id"])["held"] == "held, but the file has changed since it was located"
    f.unlink()
    assert record.source_card(con, page["doc_id"])["held"] == "not held on this computer"
    assert "how_read" in record.open_page(con, page["stamp"])
    fact = con.execute("SELECT fact_id FROM facts ORDER BY fact_id LIMIT 1").fetchone()[0]
    assert "source_cards" in record.open_fact(con, fact)
    bank = con.execute("SELECT bank_id FROM bank WHERE kind = 'section' LIMIT 1").fetchone()[0]
    b = record.open_bank(con, bank)
    assert b["how_read"].startswith(("word for word", "machine-read")) and "documents" in b["source_cards"]
    con.rollback()


def test_one_tick_can_cover_a_list_all_or_none(sample_db, capsys):
    """The tidy-up means many proposals; one tick (one approval card) can cover a list Hermes has shown Andy. All go in,
    or none: if one can't be ticked, the ones before it are undone too."""
    from arepo.cli import main
    db, _ = sample_db
    con = connect(db)
    pids = [proposals.propose_change(con, row_id=r, changes={"side": "their evidence"}, why="made up", sources=["C1"],
                                     proposed_by="m")["proposal_id"] for r in ("D1", "D2")]
    con.close()
    assert main(["accept", "--db", db, *pids, "--who", "Andy"]) == 0
    assert "Accepted 2 proposals in one tick" in capsys.readouterr().out
    con = connect(db)
    assert [r[0] for r in con.execute("SELECT side FROM contradictions WHERE d_id IN ('D1','D2') ORDER BY d_id")] == ["their evidence"] * 2
    fresh = proposals.propose_change(con, row_id="K1", changes={"owner": "Andy"}, why="made up", sources=["C1"], proposed_by="m")["proposal_id"]
    con.close()
    with pytest.raises(ArepoError, match="already accepted.*undone too|undone too"):
        from arepo.cli import cmd_decide
        import argparse
        cmd_decide(argparse.Namespace(db=db, proposal_id=[fresh, pids[0]], who="Andy", note=""), True)
    con = connect(db)
    assert con.execute("SELECT owner FROM clocks WHERE clock_id = 'K1'").fetchone()[0] is None       # the good one didn't go in alone
    assert con.execute("SELECT status FROM proposals WHERE proposal_id = ?", (fresh,)).fetchone()[0] == "pending"
    assert run_check(con)[1] == 0


def test_in_the_box_arepo_opens_the_record_the_plug_reads(sample_db, tmp_path, monkeypatch, capsys):
    """Arepo isn't installed in Hermes's box. The box mounts the code read-only, runs it through a small launcher
    (hermes/box/arepo, mounted as /usr/local/bin/arepo) and sets AREPO_DB to the record the plug reads, so
    'arepo accept P1 P2 --who Andy' needs no --db. A brand-new database is always named in full."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    from arepo.cli import main
    db, _ = sample_db
    con = connect(db)
    pids = [proposals.propose_change(con, row_id=r, changes={"side": "their evidence"}, why="made up", sources=["C1"],
                                     proposed_by="m")["proposal_id"] for r in ("D1", "D2")]
    con.close()
    monkeypatch.setenv("AREPO_DB", db)
    assert main(["accept", pids[0], "--who", "Andy"]) == 0
    assert "Accepted" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(["import-legacy", "--src", "x", "--tag", "T", "--case", "c", "--title", "t", "--prefix", "P"])  # needs --db
    assert "--db" in capsys.readouterr().err
    monkeypatch.delenv("AREPO_DB")
    with pytest.raises(SystemExit):
        main(["accept", pids[1], "--who", "Andy"])                   # nothing names a record: arepo asks which
    capsys.readouterr()
    # The launcher itself, run the way the box runs it: the box's own python3, the code on PYTHONPATH.
    repo = Path(__file__).resolve().parent.parent
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "python3").symlink_to(sys.executable)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "PYTHONPATH": str(repo), "AREPO_DB": db, "PYTHONDONTWRITEBYTECODE": "1",
           "HOME": str(tmp_path)}
    r = subprocess.run([str(repo / "hermes" / "box" / "arepo"), "accept", pids[1], "--who", "Andy"], env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    con = connect(db)
    assert [x[0] for x in con.execute("SELECT side FROM contradictions WHERE d_id IN ('D1','D2') ORDER BY d_id")] == ["their evidence"] * 2
    assert run_check(con)[1] == 0
    assert os.access(repo / "hermes" / "box" / "arepo", os.X_OK)


def test_the_order_check_reads_times_and_leaves_out_what_is_no_longer_live(sample_db):
    """The outside review's C22: an 8 am step 'following' a 4 pm hearing that day raised nothing, and a vacated date could."""
    from arepo import joins
    con = connect(sample_db[0])
    for label, day, time in (("Hearing", "2026-12-04", "16:00"), ("File the notes", "2026-12-04", "08:00"),
                             ("Old date, vacated", "2026-12-01", None)):
        p = proposals.propose_clock(con, label=label, due_date=day, due_time=time, sources=["C1"], proposed_by="m")
        record.decide_proposal(con, p["proposal_id"], accept=True, who="Andy")
        con.commit()
    ids = {r["label"]: r["clock_id"] for r in con.execute("SELECT clock_id, label FROM clocks")}
    joins.add_dependency(con, from_id=ids["File the notes"], kind="follows", on_id=ids["Hearing"], who="Andy", why="after it")
    col = joins.order_check(con)["collisions"]
    assert len(col) == 1 and col[0]["verdict"] == "falls before" and "08:00" in col[0]["says"] and "16:00" in col[0]["says"]
    joins.add_dependency(con, from_id=ids["Hearing"], kind="follows", on_id=ids["Old date, vacated"], who="Andy", why="after it")
    p = proposals.propose_change(con, row_id=ids["Old date, vacated"], changes={"status": "vacated"}, why="vacated", sources=["C1"],
                                 proposed_by="m")
    record.decide_proposal(con, p["proposal_id"], accept=True, who="Andy")
    con.commit()
    assert [c["behind"] for c in joins.order_check(con)["collisions"]] == [ids["Hearing"]]
