"""The outside review of 10 November 2026, B1 and C1: what the record says in its own words can't be changed without the
check turning red, even by someone who sets the triggers aside, and the fingerprints can't be rewritten to hide it, nor
laundered by a fresh start. Made-up data only."""
import sqlite3

import pytest

from arepo import prints, record
from arepo.check import run_check
from arepo.db import connect, migrate, set_meta
from conftest import force


def _ticked_fact(con):
    p = record.propose_fact(con, date_text="2026-11-10", title="Payment", body="No payment was made.", sources=["C1"], proposed_by="AI")
    record.decide_proposal(con, p["proposal_id"], accept=True, who="Owner")
    con.commit()
    return con.execute("SELECT fact_id FROM facts WHERE status = 'approved' ORDER BY fact_id DESC").fetchone()[0]


@pytest.mark.parametrize("sql, kind", [
    ("UPDATE facts SET body = 'Payment was made in full.' WHERE fact_id = '{fid}'", "facts"),
    ("UPDATE facts SET created_by = 'Someone else' WHERE fact_id = '{fid}'", "facts"),
    ("UPDATE fact_sources SET target_id = 'C2' WHERE fact_id = '{fid}'", "facts"),
    ("UPDATE bank SET text = text || ' Not.' WHERE bank_id = (SELECT min(bank_id) FROM bank)", "banked texts"),
    ("UPDATE documents SET held_how = 'confirmed by a person' WHERE doc_id = (SELECT min(doc_id) FROM documents)", "documents"),
    ("UPDATE documents SET sha256 = '00' WHERE doc_id = (SELECT min(doc_id) FROM documents)", "documents"),
    ("UPDATE pages SET stamp = 'XX999999' WHERE page_id = (SELECT min(page_id) FROM pages)", "documents"),
    ("UPDATE legacy_sections SET text = 'Rewritten.' WHERE section_id = (SELECT min(section_id) FROM legacy_sections)",
     "sections of the old record"),
])
def test_a_change_made_with_the_triggers_set_aside_turns_the_check_red(sample_db, sql, kind):
    con = connect(sample_db[0])
    fid = _ticked_fact(con)
    sql = sql.format(fid=fid)
    assert run_check(con)[1] == 0
    if "held_how" not in sql:                       # where a file sits and how it was confirmed are recorded as found
        with pytest.raises(sqlite3.DatabaseError):
            con.execute(sql)                       # the ordinary way is refused
        con.rollback()
    head = con.execute("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()[0]
    force(con, sql)
    assert con.execute("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()[0] == head
    text, blocking, _ = run_check(con)
    assert blocking > 0 and f"{kind} changed since the log vouched for them" in text, text


def test_something_added_or_removed_outside_arepo_is_caught(sample_db):
    con = connect(sample_db[0])
    force(con, "INSERT INTO facts(fact_id, case_id, date_text, date_precision, title, body, tier, status, created_at, created_by) "
               "SELECT 'F9999', case_id, '2026-11-10', 'day', 'Made up', 'Never ticked.', 'record', 'approved', '2026-11-10', 'Owner' FROM cases")
    text, blocking, _ = run_check(con)
    assert blocking > 0 and "aren't vouched for by the log" in text and "F9999" in text
    force(con, "DELETE FROM facts WHERE fact_id = 'F9999'")
    force(con, "DELETE FROM legacy_sections WHERE section_id = (SELECT min(section_id) FROM legacy_sections)")
    text, blocking, _ = run_check(con)
    assert blocking > 0 and "are gone, though the log vouched for them" in text


def test_the_fingerprints_cant_be_rewritten_to_hide_a_change(sample_db):
    con = connect(sample_db[0])
    fid = _ticked_fact(con)
    force(con, f"UPDATE facts SET body = 'Payment was made in full.' WHERE fact_id = '{fid}'")
    new = prints.current(con, "fact", [fid])[fid]
    force(con, "UPDATE prints SET sha256 = ? WHERE object_id = ? AND kind = 'fact'", (new, fid))
    text, blocking, _ = run_check(con)
    assert blocking > 0 and "The fingerprints themselves were changed" in text, text
    # Nor by wiping them all and starting again: the log still vouches for the ones that were there.
    force(con, "DELETE FROM prints")
    set_meta(con, "schema_version", "8")
    con.commit()
    con.close()
    migrate(sample_db[0], who="someone")
    con = connect(sample_db[0])
    text, blocking, _ = run_check(con)
    assert blocking > 0 and "The fingerprints themselves were changed" in text, text


def test_a_record_that_had_no_fingerprints_gets_them_once_and_is_checked_from_then_on(sample_db, tmp_path):
    from conftest import make_old_db
    old = make_old_db(sample_db[0], str(tmp_path / "v8.db"), "8")
    msg = migrate(old, who="test")
    assert "Fingerprinted what the record says in its own words" in msg
    con = connect(old)
    assert run_check(con)[1] == 0
    n = con.execute("SELECT count(*) FROM prints").fetchone()[0]
    assert n == len(prints.everything(con)) and n > 0
    force(con, "UPDATE bank SET text = 'Changed.' WHERE bank_id = (SELECT min(bank_id) FROM bank)")
    assert run_check(con)[1] > 0


def test_sign_offs_come_only_from_a_whole_log_of_this_case(sample_db, tmp_path):
    """The outside review's C3: carry-signoffs checks the old record's log and that it's this case's before carrying anything."""
    import shutil
    from arepo.confirm import carry_signoffs
    from arepo.db import ArepoError
    from arepo.record import confirm_held
    db = sample_db[0]
    con = connect(db)
    doc = con.execute("SELECT min(doc_id) FROM documents").fetchone()[0]
    con.execute("UPDATE documents SET held_at = 'f.pdf', held_sha256 = ?, held_how = 'name, not yet confirmed' WHERE doc_id = ?", ("1" * 64, doc))
    con.commit()
    con.close()
    old = str(tmp_path / "old.db")
    shutil.copy(db, old)
    oc = connect(old)
    confirm_held(oc, [doc], who="Andy")
    oc.commit()
    seq = oc.execute("SELECT max(seq) FROM audit").fetchone()[0]
    oc.close()
    forged = str(tmp_path / "forged.db")
    shutil.copy(old, forged)
    fc = connect(forged)
    force(fc, "UPDATE audit SET actor = 'Andy' WHERE seq = ?", (seq - 1,))       # a log rewritten to claim his name
    fc.close()
    with pytest.raises(ArepoError, match="is broken at entry"):
        carry_signoffs(db, forged, person="Andy")
    other = str(tmp_path / "other.db")
    shutil.copy(old, other)
    xc = connect(other)
    xc.execute("PRAGMA foreign_keys = OFF")
    force(xc, "UPDATE cases SET case_id = 'OTHER-CASE'")
    xc.close()
    with pytest.raises(ArepoError, match="isn't a record of this case"):
        carry_signoffs(db, other, person="Andy")
    assert carry_signoffs(db, old, person="Andy")["applied"]


def test_what_is_ticked_is_exactly_what_was_proposed(sample_db):
    """The outside review's C5: a proposal's words can't change between being put to a person and being ticked."""
    from arepo.db import ArepoError
    con = connect(sample_db[0])
    p = record.propose_fact(con, date_text="2026-11-10", title="Payment", body="No payment was made.", sources=["C1"], proposed_by="AI")
    pid = p["proposal_id"]
    with pytest.raises(sqlite3.DatabaseError, match="kept as it was proposed"):
        con.execute("UPDATE proposals SET payload_json = replace(payload_json, 'No payment', 'Payment') WHERE proposal_id = ?", (pid,))
    con.rollback()
    force(con, "UPDATE proposals SET payload_json = replace(payload_json, 'No payment', 'Payment') WHERE proposal_id = ?", (pid,))
    text, blocking, _ = run_check(con)
    assert blocking > 0 and "aren't word for word what was proposed" in text
    with pytest.raises(ArepoError, match="aren't the ones that were proposed"):
        record.decide_proposal(con, pid, accept=True, who="Owner")
    assert con.execute("SELECT status FROM proposals WHERE proposal_id = ?", (pid,)).fetchone()[0] == "pending"
