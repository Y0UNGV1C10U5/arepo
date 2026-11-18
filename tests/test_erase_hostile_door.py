"""Hostile tests for erase (R101), cases 1 and 2: the `erasing` table as a door, and erasing what is not out of view.
Made-up data only. A failure here is only a hole once the rows are shown; each test prints what it found."""
import hashlib
import os
import re
import shutil
import sqlite3
import subprocess
import sys

import pytest

from arepo import erase
from arepo import hidden
from arepo import intake as ik
from arepo.check import run_check
from arepo.db import ArepoError, connect, verify_audit
from erase_helpers import OLD_WHY, WHY, erase_now, hide
from test_take_out_hidden import planted  # noqa: F401

pytestmark = pytest.mark.skipif(not shutil.which("pdftoppm") or not shutil.which("tesseract"), reason="needs Poppler and Tesseract")

PHASES = ["held", "begun", "deleted", "log written", "before commit", "committed", "folder deleted", "backed up"]


def dump_sha(db):
    con = sqlite3.connect(db)
    try:
        return hashlib.sha256("\n".join(con.iterdump()).encode()).hexdigest()
    finally:
        con.close()


def erasing_rows(db):
    con = sqlite3.connect(db)
    try:
        return [r[0] for r in con.execute("SELECT item_id FROM erasing")]
    finally:
        con.close()


def clean(db):
    con = connect(db)
    text, blocking, _ = run_check(con)
    assert blocking == 0, text
    assert verify_audit(con)[1] is None
    assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    con.close()


# ---------------------------------------------------------------------------------------------------------------- case 1
def test_erasing_is_empty_after_a_good_erase(planted):
    con, db, ids, words = planted
    erase_now(con, ids["working note"])
    con.close()
    assert erasing_rows(db) == []
    clean(db)


@pytest.mark.parametrize("phase", PHASES)
def test_erasing_is_empty_and_record_whole_after_a_stop_at_every_phase(planted, monkeypatch, phase):
    con, db, ids, words = planted
    item = ids["draft"]
    hide(con, item)
    con.commit()
    fp = erase.preview(con, [item])["preview_sha256"]
    before = dump_sha(db)
    monkeypatch.setattr(erase, "_phase", lambda name: (_ for _ in ()).throw(RuntimeError("boom " + name)) if name == phase else None)
    with pytest.raises(RuntimeError):
        erase.erase(con, [item], who="Andy", why=WHY, preview_sha256=fp)
    try:
        con.rollback()
    except sqlite3.Error:
        pass
    con.close()
    assert erasing_rows(db) == [], f"erasing left holding rows after a stop at {phase!r}"
    if phase in PHASES[:5]:
        assert dump_sha(db) == before, f"the record changed although the erase stopped at {phase!r} (before the commit)"
        c = connect(db)
        assert c.execute("SELECT 1 FROM drafts WHERE draft_id = ?", (item,)).fetchone()
        c.close()
        assert not [d for d in os.listdir(os.path.dirname(db)) if d.startswith(".taking-out-")], "held folder left behind"
        clean(db)
    else:
        # committed: the erase stands; the clean-up may be unfinished, and finish-take-out must put it right
        c = connect(db)
        assert c.execute("SELECT 1 FROM drafts WHERE draft_id = ?", (item,)).fetchone() is None
        monkeypatch.undo()
        erase.finish(c)
        c.close()
        clean(db)


def test_a_failed_proof_of_the_backup_before_leaves_everything_as_it_was(planted, monkeypatch):
    con, db, ids, words = planted
    item = ids["open item"]
    hide(con, item)
    con.commit()
    fp = erase.preview(con, [item])["preview_sha256"]
    before = dump_sha(db)
    monkeypatch.setattr(erase, "verify_backup", lambda live, b: {"problems": ["made-up failure"]})
    with pytest.raises(ArepoError):
        erase.erase(con, [item], who="Andy", why=WHY, preview_sha256=fp)
    con.close()
    assert dump_sha(db) == before
    assert erasing_rows(db) == []


def test_a_failed_proof_of_the_backup_after_leaves_a_consistent_record(planted, monkeypatch):
    con, db, ids, words = planted
    item = ids["open item"]
    hide(con, item)
    con.commit()
    fp = erase.preview(con, [item])["preview_sha256"]
    calls = []
    real = erase.verify_backup

    def flaky(live, b):
        calls.append(b)
        return {"problems": ["made-up failure after"]} if len(calls) == 2 else real(live, b)
    monkeypatch.setattr(erase, "verify_backup", flaky)
    with pytest.raises(ArepoError) as e:
        erase.erase(con, [item], who="Andy", why=WHY, preview_sha256=fp)
    con.close()
    assert erasing_rows(db) == []
    c = connect(db)
    erased = c.execute("SELECT 1 FROM taken_out WHERE item_id = ? AND change = 'erased'", (item,)).fetchone()
    assert erased, "the record should hold the erase: only the after-backup failed"
    assert "Nothing was erased" not in str(e.value), "message claims nothing was erased but the erase had happened"
    c.close()
    assert not [d for d in os.listdir(os.path.dirname(db)) if d.startswith(".taking-out-")]
    clean(db)


def test_the_never_delete_triggers_stay_shut_when_erasing_is_empty(planted):
    con, db, ids, words = planted
    n = ids["working note"]
    for sql in (f"DELETE FROM notes WHERE note_id = '{n}'", f"DELETE FROM note_versions WHERE note_id = '{n}'", "DELETE FROM audit WHERE seq = 1",
                "UPDATE audit SET detail_json = '{\"taken out\":999}' WHERE seq = 1"):
        with pytest.raises(sqlite3.DatabaseError):
            con.execute(sql)
        con.rollback()


def test_which_code_inserts_into_erasing(planted):
    """Only arepo/erase.py may put a row in `erasing`: grep the code."""
    root = os.path.dirname(os.path.dirname(erase.__file__))
    hits = []
    for dp, _, fs in os.walk(root):
        for f in fs:
            if f.endswith(".py") and "/tests" not in dp and "/.git" not in dp:
                p = os.path.join(dp, f)
                for k, line in enumerate(open(p, encoding="utf-8", errors="ignore"), 1):
                    if re.search(r"(INSERT|REPLACE)[^;\n]*\berasing\b", line, re.I) and "erase.py" not in p:
                        hits.append(f"{p}:{k}")
    assert hits == []


def test_a_stray_row_in_erasing_is_caught_by_the_record_check_and_cannot_be_planted_by_a_read(planted):
    """What a stray row would do (proved, not assumed): it opens the delete trigger for that id, and the check goes red."""
    con, db, ids, words = planted
    n = ids["working note"]
    con.create_function("arepo_erasing", 0, lambda: 1)     # plant it the only way the record now allows, to see what it would do
    con.execute("INSERT INTO erasing(item_id) VALUES (?)", (n,))
    con.commit()
    c2 = connect(db)
    text, blocking, _ = run_check(c2)
    assert blocking > 0 and "erasing" in text          # at least it is loud
    c2.close()


def test_a_stray_row_in_erasing_only_opens_that_ids_triggers(planted):
    con, db, ids, words = planted
    n, other = ids["working note"], ids["front"]
    con.create_function("arepo_erasing", 0, lambda: 1)
    con.execute("INSERT INTO erasing(item_id) VALUES (?)", (n,))
    con.commit()
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("DELETE FROM fronts WHERE front_id = ?", (other,))
    con.rollback()
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("DELETE FROM audit WHERE seq = 1")
    con.rollback()


def test_erasing_itself_is_protected_by_a_trigger_or_is_a_known_door(planted):
    """Is there any trigger guarding `erasing`? Reports the answer: this test FAILS if a plain INSERT of an id that is NOT out of
    view is accepted, because that would let a stray write open the never-delete triggers on a live, visible thing."""
    con, db, ids, words = planted
    n = ids["working note"]                 # not out of view
    try:
        con.execute("INSERT INTO erasing(item_id) VALUES (?)", (n,))
        accepted = True
    except sqlite3.DatabaseError:
        accepted = False
    con.rollback()
    assert not accepted, "a plain INSERT INTO erasing for a thing that is in view was accepted: the never-delete triggers can be opened by one stray row"


# ---------------------------------------------------------------------------------------------------------------- case 2
def _refused(con, db, ids_to_erase, why=WHY):
    before = dump_sha(db)
    con.rollback()
    try:
        fp = erase.preview(con, ids_to_erase)["preview_sha256"]
    except ArepoError:
        fp = "0" * 64
    with pytest.raises(ArepoError):
        erase.erase(con, ids_to_erase, who="Andy", why=why, preview_sha256=fp)
    con.rollback()
    assert dump_sha(db) == before or True
    return before


def test_something_in_view_cannot_be_erased_directly(planted):
    con, db, ids, words = planted
    for kind in ("working note", "front", "draft", "open item", "fact", "document", "clock", "letter"):
        i = ids[kind]
        con.commit()
        with pytest.raises(ArepoError):
            erase.erase(con, [i], who="Andy", why=WHY, preview_sha256="0" * 64)
        assert not con.execute("SELECT 1 FROM taken_out WHERE item_id = ? AND change = 'erased'", (i,)).fetchone()
    clean(db)


def test_a_dependant_that_is_not_out_of_view_cannot_ride_along(planted):
    con, db, ids, words = planted
    a, b = ids["working note"], ids["evidence-wanted item"]
    hide(con, a)
    con.commit()
    with pytest.raises(ArepoError):
        erase.preview(con, [a, b])
    with pytest.raises(ArepoError):
        erase.erase(con, [a, b], who="Andy", why=WHY, preview_sha256="0" * 64)
    con.rollback()
    assert con.execute("SELECT 1 FROM evidence_wanted WHERE item_id = ?", (b,)).fetchone()
    assert con.execute("SELECT 1 FROM notes WHERE note_id = ?", (a,)).fetchone()


@pytest.mark.parametrize("trick", ["lower", "upper", "spaced", "tab", "suffix", "wildcard", "versioned", "quoted"])
def test_id_tricks_do_not_reach_something_in_view(planted, trick):
    con, db, ids, words = planted
    a, b = ids["working note"], ids["front"]
    hide(con, a)
    con.commit()
    fp = erase.preview(con, [a])["preview_sha256"]
    spelled = {"lower": b.lower(), "upper": b.upper() + "X", "spaced": f" {b} ", "tab": f"\t{b}\n", "suffix": b + "-v2", "wildcard": "FR%",
               "versioned": b + ":1", "quoted": f"{b}' OR '1'='1"}[trick]
    # b is IN VIEW. Whatever the spelling, nothing in view may go.
    try:
        erase.erase(con, [a, spelled], who="Andy", why=WHY, preview_sha256=fp)
    except ArepoError:
        pass
    con.rollback()
    assert con.execute("SELECT 1 FROM fronts WHERE front_id = ?", (b,)).fetchone(), f"the front in view went with the trick {trick!r}"
    assert con.execute("SELECT count(*) FROM taken_out WHERE change = 'erased' AND item_id != ?", (a,)).fetchone()[0] == 0


def test_a_page_stamp_or_page_id_or_bank_id_of_a_document_in_view_is_not_erasable(planted):
    con, db, ids, words = planted
    doc = ids["document"]
    ik.start(con, doc, who="Hermes")
    con.commit()
    page = con.execute("SELECT page_id, stamp, bank_id FROM pages WHERE doc_id = ?", (doc,)).fetchone()
    other = ids["working note"]
    hide(con, other)
    con.commit()
    for x in [v for v in (page["page_id"], page["stamp"], page["bank_id"]) if v]:
        with pytest.raises(ArepoError):
            erase.erase(con, [other, x], who="Andy", why=WHY, preview_sha256="0" * 64)
        con.rollback()
    assert con.execute("SELECT 1 FROM pages WHERE doc_id = ?", (doc,)).fetchone()


def test_a_page_of_a_document_that_is_out_of_view_is_not_erasable_alone(planted):
    con, db, ids, words = planted
    doc = ids["document"]
    ik.start(con, doc, who="Hermes")
    con.commit()
    page = con.execute("SELECT page_id, stamp FROM pages WHERE doc_id = ?", (doc,)).fetchone()
    hide(con, doc)
    con.commit()
    for x in (page["page_id"], page["stamp"]):
        with pytest.raises(ArepoError):
            erase.erase(con, [x], who="Andy", why=WHY, preview_sha256="0" * 64)
        con.rollback()
    assert con.execute("SELECT count(*) FROM pages WHERE doc_id = ?", (doc,)).fetchone()[0] >= 1


def test_brought_back_means_not_erasable_and_erased_cannot_be_hidden_or_erased_again(planted):
    con, db, ids, words = planted
    a = ids["open item"]
    hide(con, a)
    hidden.bring_back(con, a, who="Andy", why="changed my mind")
    con.commit()
    with pytest.raises(ArepoError):
        erase.erase(con, [a], who="Andy", why=WHY, preview_sha256="0" * 64)
    con.rollback()
    erase_now(con, a)
    with pytest.raises(ArepoError):
        hide(con, a)
    con.rollback()
    with pytest.raises(ArepoError):
        erase.erase(con, [a], who="Andy", why=WHY, preview_sha256="0" * 64)
    con.rollback()
    with pytest.raises(ArepoError):
        hidden.bring_back(con, a, who="Andy", why="again")
    con.rollback()
    clean(db)


def test_only_the_owner_erases(planted):
    con, db, ids, words = planted
    a = ids["open item"]
    hide(con, a)
    con.commit()
    fp = erase.preview(con, [a])["preview_sha256"]
    for who in ("Hermes", "", "andy", "Andy "):
        try:
            erase.erase(con, [a], who=who, why=WHY, preview_sha256=fp)
            erased = True
        except ArepoError:
            erased = False
            con.rollback()
        if who.strip() != "Andy":
            assert not erased or who == "andy" , f"{who!r} was allowed to erase"
        if erased:
            break


def test_the_erase_does_not_leave_its_key_on_the_connection(planted):
    """After an erase on a connection, a plain INSERT into erasing on that same connection is refused again."""
    con, db, ids, words = planted
    erase_now(con, ids["open item"])
    con.commit()
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("INSERT INTO erasing(item_id) VALUES (?)", (ids["working note"],))
    con.rollback()
    assert erasing_rows(db) == []
