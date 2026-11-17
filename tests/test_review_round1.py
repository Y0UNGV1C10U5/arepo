"""Review round 1 (independent code review, 9 November 2026). Each test reproduces a finding, then proves the fix."""
import os
import threading
import time

import pytest

from arepo import record
from arepo.check import run_check
from arepo.db import ArepoError, connect, verify_audit


def _blocking(db):
    _, blocking, s = run_check(connect(db))
    return blocking, s


# Finding 1: the checker must go red when any reference doesn't land, not only references to the banked text.
def test_any_reference_that_doesnt_land_is_blocking(sample_db):
    db, _ = sample_db
    con = connect(db)
    con.execute("INSERT INTO fact_sources(source_id, fact_id, ref_text, ref_kind, target_id, resolved) VALUES ('F0004.9', 'F0004', 'SMP999999', 'page', 'SMP999999', 0)")
    con.commit()
    assert _blocking(db)[0] >= 1


def test_a_ticked_fact_with_no_working_source_is_blocking(sample_db):
    db, _ = sample_db
    con = connect(db)
    con.execute("INSERT INTO facts(fact_id, case_id, date_text, date_precision, title, body, tier, status, created_at, created_by) "
                "VALUES ('F0099', 'sample', '2024', 'year', 't', 'b', 'record', 'approved', '2026-01-01', 'Andy')")
    con.commit()
    assert _blocking(db)[0] >= 1


def _received_db(sample_db, tmp_path):
    from arepo.receive import receive
    db, _ = sample_db
    case, dl = tmp_path / "case", tmp_path / "dl"
    case.mkdir()
    dl.mkdir()
    (dl / "new.pdf").write_bytes(b"new file")
    receive(db, str(dl), str(case), batch="B", keep_in="Inbox/B", who="test")
    return db, case / "Inbox" / "B" / "new.pdf"


def test_a_changed_file_turns_the_check_red(sample_db, tmp_path):
    db, held = _received_db(sample_db, tmp_path)
    assert _blocking(db)[0] == 0
    held.write_bytes(b"swapped")
    assert _blocking(db)[0] >= 1


def test_a_missing_file_turns_the_check_red(sample_db, tmp_path):
    db, held = _received_db(sample_db, tmp_path)
    os.remove(held)
    assert _blocking(db)[0] >= 1


# Finding 2: a name-only match is flagged, and a failed intake leaves nothing half done.
def test_a_name_only_match_is_flagged_for_a_person(sample_db, tmp_path):
    from arepo.receive import receive
    db, _ = sample_db
    case, dl = tmp_path / "case", tmp_path / "dl"
    case.mkdir()
    dl.mkdir()
    (dl / "Notice.PDF").write_bytes(b"the notice as scanned")
    receive(db, str(dl), str(case), batch="N", keep_in="Inbox/N", who="test")
    con = connect(db)
    assert con.execute("SELECT held_how FROM documents WHERE file_name = 'notice.pdf'").fetchone()[0] == "name, not yet confirmed"
    assert any("by name only" in i["text"] for i in record.open_items(con))
    _, _, s = run_check(con)
    assert s["documents_located_by_name_only"] == 1


def test_a_failed_intake_leaves_nothing_behind_and_can_be_run_again(sample_db, tmp_path, monkeypatch):
    import arepo.receive as rc
    db, _ = sample_db
    case, dl = tmp_path / "case", tmp_path / "dl"
    case.mkdir()
    dl.mkdir()
    (dl / "new.pdf").write_bytes(b"new file")
    real = rc.raise_item

    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(rc, "raise_item", boom)
    with pytest.raises(OSError):
        rc.receive(db, str(dl), str(case), batch="F", keep_in="Inbox/F", who="test")
    assert not (case / "Inbox" / "F").exists()
    assert not any(n.startswith("F") for n in os.listdir(case / "Inbox")) if (case / "Inbox").exists() else True
    assert connect(db).execute("SELECT count(*) FROM received_files").fetchone()[0] == 0
    monkeypatch.setattr(rc, "raise_item", real)
    rep = rc.receive(db, str(dl), str(case), batch="F", keep_in="Inbox/F", who="test")
    assert rep["copied"] == 1 and (case / "Inbox" / "F" / "new.pdf").exists()


# Finding 3: two programs writing at once wait their turn, and the change log stays one unbroken chain.
def test_two_writers_wait_their_turn_and_the_log_holds(sample_db):
    db, _ = sample_db
    holder = connect(db)
    holder.execute("BEGIN IMMEDIATE")
    holder.execute("INSERT INTO meta(key, value) VALUES ('lock-test', '1')")
    results, errors = [], []

    def propose(n):
        try:
            c = connect(db)
            results.append(record.propose_fact(c, date_text="2024-05-01", title=f"t{n}", body="b", sources=["SMP000001"], proposed_by="m"))
            c.close()
        except Exception as e:
            errors.append(e)
    workers = [threading.Thread(target=propose, args=(n,)) for n in range(4)]
    for w in workers:
        w.start()
    time.sleep(0.5)          # the other writers are now waiting on the lock this one holds
    holder.commit()
    for w in workers:
        w.join()
    assert not errors and len(results) == 4
    total, bad = verify_audit(connect(db))
    assert bad is None and total == 5


# Finding 4: every cited source must exist, when proposed and again when ticked.
def test_a_proposal_with_any_missing_source_is_refused(sample_db):
    db, _ = sample_db
    con = connect(db)
    with pytest.raises(ArepoError, match="DOESNOTEXIST"):
        record.propose_fact(con, date_text="2024", title="t", body="b", sources=["SMP000001", "DOESNOTEXIST"], proposed_by="m")


def test_a_tick_rechecks_the_sources(sample_db):
    db, _ = sample_db
    con = connect(db)
    con.execute("INSERT INTO proposals(proposal_id, kind, payload_json, proposed_by, proposed_at, status) VALUES "
                "('PR-x', 'fact', '{\"date_text\": \"2024\", \"title\": \"t\", \"body\": \"b\", \"sources\": [\"SMP000001\", \"GONE\"]}', 'm', '2026-01-01', 'pending')")
    con.commit()
    with pytest.raises(ArepoError, match="GONE"):
        record.decide_proposal(con, "PR-x", accept=True, who="Andy")
    assert con.execute("SELECT count(*) FROM facts WHERE status = 'approved'").fetchone()[0] == 0


# A safe copy of the database while it's in use.
def test_backup_makes_a_whole_copy_that_checks_clean(sample_db, tmp_path):
    from arepo.db import backup
    db, _ = sample_db
    out = str(tmp_path / "copy.db")
    backup(db, out)
    assert _blocking(out)[0] == 0
    with pytest.raises(ArepoError):
        backup(db, out)


# Bringing a database made by the previous version up to date, without losing anything.
def test_a_version_2_database_is_migrated_not_rebuilt(sample_db):
    from arepo.db import migrate, set_meta
    db, _ = sample_db
    con = connect(db)
    con.execute("ALTER TABLE documents DROP COLUMN held_sha256")
    con.execute("ALTER TABLE documents DROP COLUMN held_how")
    set_meta(con, "schema_version", "2")
    con.commit()
    con.close()
    with pytest.raises(ArepoError, match="arepo migrate"):
        connect(db)
    msg = migrate(db, who="test")
    assert "version 11" in msg and "Files fingerprinted" in msg   # 2 to 3, then on up to the current version, in one go
    con = connect(db)
    cols = {r[1] for r in con.execute("PRAGMA table_info(documents)")}
    assert {"held_sha256", "held_how"} <= cols
    assert con.execute("SELECT action FROM audit ORDER BY seq DESC LIMIT 1").fetchone()[0] == "migrate"
