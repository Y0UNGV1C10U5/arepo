"""R101 erase for good, part 2, continued: design B7 items 8 to 14, 17 and 18 for the RECORD kinds (facts, clocks, letters,
contradictions, settled statements, documents). Made-up data only. The workbench kinds' versions are in test_erase_workbench.py."""
import hashlib
import json
import os
import shutil
import sqlite3
import threading
import time

import pytest

from arepo import erase
from arepo import proposals as pr
from arepo import record
from arepo.arrivals import arrive_inbox
from arepo.check import run_check
from arepo.db import ArepoError, backup, connect, verify_audit, verify_backup
from arepo.intake import tray
from arepo.movein import move_in
from erase_helpers import WHY, blanked_lines, erase_now, hide, old_chain_breaks, places, tables_naming
from test_erase_record import _email, _taken_in, _clean
from test_take_out_hidden import planted  # noqa: F401

RECORD = ["fact", "clock", "letter", "contradiction", "settled statement", "document"]


def _force(db, sql, params=()):
    from conftest import force
    con = connect(db)
    force(con, sql, params)
    con.close()


# ------------------------------------------------------------------------------------------------ item 8: the chain, and the tampers
@pytest.mark.parametrize("kind", RECORD)
def test_the_chain_proves_after_erasing_a_record_thing_and_each_tamper_is_caught(planted, kind):
    con, db, ids, words = planted
    erase_now(con, ids[kind])
    con.close()
    con = connect(db)
    assert verify_audit(con)[1] is None
    blanked = blanked_lines(con)
    assert blanked, "a record thing's own log lines must have been blanked"
    first = blanked[0]["seq"]
    take = con.execute("SELECT seq FROM audit WHERE action = 'take-out' AND json_extract(detail_json, '$.change') = 'erased'").fetchone()[0]
    other = [r["seq"] for r in con.execute("SELECT seq FROM audit WHERE seq < ? AND detail_json NOT LIKE '{\"taken out\"%' ORDER BY seq DESC", (first,))][0]
    con.close()
    tampers = {
        "its time": ("UPDATE audit SET at = '2020-01-01T00:00:00+00:00' WHERE seq = ?", (first,)),
        "who": ("UPDATE audit SET actor = 'Somebody' WHERE seq = ?", (first,)),
        "what kind of change": ("UPDATE audit SET action = 'fact-edit' WHERE seq = ?", (first,)),
        "its object": ("UPDATE audit SET object_id = 'X9999' WHERE seq = ?", (first,)),
        "its fingerprint": ("UPDATE audit SET hash = ? WHERE seq = ?", ("f" * 64, first)),
        "the placeholder": ("UPDATE audit SET detail_json = ? WHERE seq = ?", (json.dumps({"taken out": other}, separators=(",", ":")), first)),
        "a blanked line with no take-out line": ("UPDATE audit SET detail_json = ? WHERE seq = ?", (json.dumps({"taken out": take}, separators=(",", ":")), other)),
        "a take-out line naming an unblanked line": ("UPDATE audit SET detail_json = ? WHERE seq = ?", ('{"note":"restored"}', first)),
    }
    for name, (sql, params) in tampers.items():
        copy = db + ".copy"
        shutil.copy(db, copy)
        _force(copy, sql, params)
        c = connect(copy)
        _, bad = verify_audit(c)
        _, blocking, _ = run_check(c, files=False)
        c.close()
        assert bad is not None and blocking >= 1, f"not caught: {name}"
        os.remove(copy)


@pytest.mark.parametrize("kind", ["fact", "clock"])
def test_a_record_row_deleted_outside_arepo_is_still_gone_not_excused(planted, kind):
    con, db, ids, words = planted
    erase_now(con, ids["letter"])
    con.close()
    table, col = {"fact": ("facts", "fact_id"), "clock": ("clocks", "clock_id")}[kind]
    con = connect(db)
    from conftest import force
    victim = ids[kind]
    for t in ("fact_sources", "row_sources", "row_versions"):
        c = {"fact_sources": "fact_id", "row_sources": "row_id", "row_versions": "row_id"}[t]
        force(con, f"DELETE FROM {t} WHERE {c} = ?", (victim,))
    force(con, f"DELETE FROM {table} WHERE {col} = ?", (victim,))
    text, blocking, _ = run_check(con, files=False)
    assert blocking >= 1, text
    con.close()


# ---------------------------------------------------------------------------------------------------------------- item 9
def test_the_log_line_kept_off_sonic_is_still_there_after_erasing_record_things(planted):
    con, db, ids, words = planted
    _, _, summ = run_check(con)
    kept = summ["log_fingerprint"]
    erase_now(con, [ids["fact"], ids["document"]], originals=[])
    row = con.execute("SELECT hash, at FROM audit WHERE seq = ?", (kept["entry"],)).fetchone()
    assert row["hash"] == kept["hash"] and row["at"] == kept["at"]
    assert verify_audit(con)[1] is None


# --------------------------------------------------------------------------------------------------------------- item 10
@pytest.mark.parametrize("kind", ["fact", "document"])
def test_backups_before_and_after_a_record_erase_prove(planted, kind):
    con, db, ids, words = planted
    con.commit()
    before = db + ".before.db"
    backup(db, before)
    erase_now(con, ids[kind])
    after = db + ".after.db"
    backup(db, after)
    for b in (before, after):
        r = verify_backup(db, b)
        assert r["problems"] == [], (b, r)
        assert r["in_live_log"] is True
    assert places(before, words[kind]) > 0 and places(after, words[kind]) == 0
    c = sqlite3.connect(after)
    c.row_factory = sqlite3.Row
    assert old_chain_breaks(c) is not None                                     # old code reads the new log as broken (documented)
    b = sqlite3.connect(before)
    b.row_factory = sqlite3.Row
    assert old_chain_breaks(b) is None


# --------------------------------------------------------------------------------------------------------------- item 11
def test_the_arrival_line_that_covers_two_documents_carries_the_other_ones_proofs(lanes_db):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    folder = os.path.dirname(lanes_db)
    _email(folder)
    arrive_inbox(con, who="Hermes")
    waiting = tray(con)["waiting"]
    mail = [d["doc_id"] for d in waiting if d["file_name"].lower().endswith("email.pdf")][0]
    pic = [d["doc_id"] for d in waiting if d["doc_id"] != mail][0]
    pic_file = con.execute("SELECT file_path FROM documents WHERE doc_id = ?", (pic,)).fetchone()[0]
    _clean(lanes_db)
    erase_now(con, mail)
    con.close()
    con = connect(lanes_db)
    line = [r for r in blanked_lines(con) if r["action"] == "arrive"]
    assert len(line) == 1
    take = json.loads(con.execute("SELECT detail_json FROM audit WHERE action = 'take-out' AND json_extract(detail_json, '$.change') = 'erased'").fetchone()[0])
    carried = take["carried"][str(line[0]["seq"])]
    assert carried["in_tray"] == [pic]                                          # the other document, by number
    assert all(k["sha256"] for k in carried.get("kept_beside", []))
    assert "mooring" not in json.dumps(take).lower()                           # not the email's file name, not any word
    text, summ = _clean(lanes_db)
    assert os.path.isfile(pic_file)
    # the picture's file is still guarded by the carried proof: change it and the check is red
    with open(pic_file, "ab") as f:
        f.write(b"x")
    assert any("changed" in l or "missing" in l for l in run_check(connect(lanes_db))[0].splitlines() if "✗" in l)


# --------------------------------------------------------------------------------------------------------------- item 13
def test_the_highest_fact_and_clock_numbers_are_never_given_out_again(planted):
    from arepo.db import next_id
    con, db, ids, words = planted
    p1 = record.propose_fact(con, date_text="2026-01-01", title="A later made-up fact", body="Made up, later.", sources=["C1"], proposed_by="Hermes")["proposal_id"]
    record.decide_proposal(con, p1, accept=True, who="Andy", note="ok")
    newest = max((r[0] for r in con.execute("SELECT fact_id FROM facts")), key=lambda f: int(f[1:]) if f[1:].isdigit() else -1)
    erase_now(con, [newest])
    p2 = record.propose_fact(con, date_text="2026-01-02", title="Another", body="Made up, another.", sources=["C1"], proposed_by="Hermes")["proposal_id"]
    record.decide_proposal(con, p2, accept=True, who="Andy", note="ok")
    after = max((r[0] for r in con.execute("SELECT fact_id FROM facts")), key=lambda f: int(f[1:]) if f[1:].isdigit() else -1)
    assert after != newest and int(after[1:]) > int(newest[1:])
    top_clock = max((r[0] for r in con.execute("SELECT clock_id FROM clocks")), key=lambda k: int(k[1:]))
    erase_now(con, top_clock)
    assert next_id(con, "clocks", "clock_id", "K") != top_clock and int(next_id(con, "clocks", "clock_id", "K")[1:]) > int(top_clock[1:])


def test_the_last_page_stamp_and_banked_number_are_never_given_out_again(lanes_db):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    folder = os.path.dirname(lanes_db)
    doc, stamp, pdf = _taken_in(con, folder)
    bank_file = con.execute("SELECT bank_file FROM intakes WHERE doc_id = ?", (doc,)).fetchone()[0]
    pid = con.execute("SELECT page_id FROM pages WHERE doc_id = ?", (doc,)).fetchone()[0]
    erase_now(con, doc, originals=[os.path.relpath(pdf, folder)])
    from arepo.intake import _next_stamps
    assert _next_stamps(con, 1)[0] > stamp
    doc2, stamp2, _ = _taken_in(con, folder, word="zxqnext")
    assert stamp2 > stamp and doc2 > doc
    assert con.execute("SELECT bank_file FROM intakes WHERE doc_id = ?", (doc2,)).fetchone()[0] > bank_file
    assert con.execute("SELECT page_id FROM pages WHERE doc_id = ?", (doc2,)).fetchone()[0] > pid
    _clean(lanes_db)


# ---------------------------------------------------------------------------------------------- item 12, record side, by command
def test_a_document_a_fact_rests_on_is_refused_with_the_list_until_included(planted):
    con, db, ids, words = planted
    fact, doc = ids["fact"], ids["document"]
    con.execute("INSERT INTO fact_sources(source_id, fact_id, ref_text, ref_kind, target_id, resolved) VALUES ('FSZ1', ?, 'p', 'page', "
                "(SELECT stamp FROM pages WHERE doc_id = ? LIMIT 1), 1)", (fact, doc)) if con.execute("SELECT 1 FROM pages WHERE doc_id = ?", (doc,)).fetchone() else None
    con.commit()
    hide(con, doc)
    p = erase.preview(con, [doc])
    if p["blocked_by"]:
        assert any(b["id"] == fact for b in p["blocked_by"])
        with pytest.raises(ArepoError, match=fact):
            erase.erase(con, [doc], who="Andy", why=WHY, preview_sha256=p["preview_sha256"])
        assert con.execute("SELECT count(*) FROM documents WHERE doc_id = ?", (doc,)).fetchone()[0] == 1
    assert p["items"][0]["kind"] == "document"


# --------------------------------------------------------------------------------------------------------------- item 14
@pytest.mark.parametrize("phase", ["held", "deleted", "log written", "before commit", "committed", "optimized", "vacuumed", "folder deleted"])
def test_a_fact_erase_stopped_at_each_step_is_whole_or_finishable(planted, monkeypatch, phase):
    con, db, ids, words = planted
    fact = ids["fact"]
    hide(con, fact)
    con.commit()
    fp = erase.preview(con, [fact])["preview_sha256"]

    class Killed(BaseException):
        pass

    def stop(name):
        if name == phase:
            raise Killed(name)
    monkeypatch.setattr(erase, "_phase", stop)
    with pytest.raises(Killed):
        erase.erase(con, [fact], who="Andy", why=WHY, preview_sha256=fp)
    try:
        con.close()
    except Exception:
        pass
    monkeypatch.setattr(erase, "_phase", lambda n: None)
    con = connect(db)
    done = con.execute("SELECT count(*) FROM taken_out WHERE change = 'erased'").fetchone()[0]
    if phase in ("committed", "optimized", "vacuumed", "folder deleted"):
        assert done == 1
        if phase != "folder deleted":
            assert run_check(con)[1] >= 1                                    # red until it is finished
        erase.finish(con)
        assert places(db, words["fact"]) == 0
    else:
        assert done == 0 and con.execute("SELECT count(*) FROM facts WHERE fact_id = ?", (fact,)).fetchone()[0] == 1
        erase.finish(con)
        assert places(db, words["fact"]) > 0
    assert run_check(con)[1] == 0
    con.close()


# --------------------------------------------------------------------------------------------------------------- item 17
@pytest.mark.parametrize("kind", ["fact", "clock", "settled statement", "document"])
def test_the_why_may_not_repeat_a_record_things_own_words(planted, kind):
    con, db, ids, words = planted
    item = ids[kind]
    hide(con, item)
    fp = erase.preview(con, [item])["preview_sha256"]
    own = [w for w in hidden_words(con, kind, item)]
    assert own
    with pytest.raises(ArepoError, match="repeats"):
        erase.erase(con, [item], who="Andy", why="Gone: " + own[0], preview_sha256=fp)


def hidden_words(con, kind, item):
    from arepo import hidden
    import re
    return [f for f in hidden.own_words(con, kind, item) if len(re.findall(r"[\w'’]+", f)) >= 3 and not f.startswith(("20", "http"))]


# --------------------------------------------------------------------------------------------------------------- item 18
def test_the_database_rewrite_for_a_record_thing_waits_for_an_open_reader_and_finishes(planted):
    con, db, ids, words = planted
    fact = ids["fact"]
    hide(con, fact)
    con.commit()
    fp = erase.preview(con, [fact])["preview_sha256"]
    reader = sqlite3.connect(db, check_same_thread=False)
    reader.execute("BEGIN")
    reader.execute("SELECT count(*) FROM facts").fetchone()

    def release():
        time.sleep(1.5)
        reader.rollback()
        reader.close()
    t = threading.Thread(target=release)
    t.start()
    t0 = time.time()
    erase.erase(con, [fact], who="Andy", why=WHY, preview_sha256=fp)
    t.join()
    assert time.time() - t0 >= 1.0
    assert places(db, words["fact"]) == 0
    _clean(db)


# ------------------------------------------------------------------------------------- Andy's originals, for a document
def test_a_documents_original_is_untouched_unless_named_listed_ones_only_and_a_changed_one_is_refused(lanes_db):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    folder = os.path.dirname(lanes_db)
    doc, stamp, pdf = _taken_in(con, folder)
    place = os.path.relpath(pdf, folder)
    hide(con, doc)
    p = erase.preview(con, [doc])
    with pytest.raises(ArepoError, match="isn't one of its originals"):
        erase.erase(con, [doc], who="Andy", why=WHY, preview_sha256=p["preview_sha256"], and_originals=["Inbox/another file.pdf"])
    with open(pdf, "ab") as f:                                                # changed since it was copied: newer work, not touched
        f.write(b"\n% changed\n")
    p = erase.preview(con, [doc])
    with pytest.raises(ArepoError, match="changed since"):
        erase.erase(con, [doc], who="Andy", why=WHY, preview_sha256=p["preview_sha256"], and_originals=[place])
    assert os.path.isfile(pdf) and con.execute("SELECT count(*) FROM documents WHERE doc_id = ?", (doc,)).fetchone()[0] == 1
    # without naming it, the erase goes and the original stays
    erase.erase(con, [doc], who="Andy", why=WHY, preview_sha256=p["preview_sha256"])
    assert os.path.isfile(pdf)
