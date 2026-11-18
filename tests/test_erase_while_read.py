"""Erase for good while another program has the record open and is part-way through reading it (Hillside's plug and the record
view both read the live record). Arepo waits 15 seconds for a reader; one that stays longer must get a plain answer and leave the
record whole. Made-up data only."""
import shutil
import sqlite3

import pytest

from arepo import db as adb
from arepo import erase
from arepo import intake as ik
from arepo.check import run_check
from arepo.db import ArepoError, connect
from erase_helpers import WHY, hide
from test_take_out_hidden import planted  # noqa: F401

pytestmark = pytest.mark.skipif(not all(shutil.which(t) for t in ik.TOOLS), reason="needs Poppler and Tesseract")


@pytest.fixture
def short_wait(monkeypatch):
    monkeypatch.setattr(adb, "BUSY_SECONDS", 1)


def _reader(db):
    r = sqlite3.connect(db, timeout=0.2)
    r.execute("BEGIN")
    r.execute("SELECT count(*) FROM audit").fetchone()          # a read left open, as a reader mid-page has
    return r


def _ready(planted):
    _, db, ids, words = planted
    con = connect(db)                                            # opened after short_wait, so it waits one second, not fifteen
    target = ids["working note"]
    hide(con, target)
    return con, db, target, erase.preview(con, [target])["preview_sha256"]


def _whole(db):
    con = connect(db)
    assert con.execute("SELECT count(*) FROM erasing").fetchone()[0] == 0
    assert not erase.problems(con)
    text, blocking, _ = run_check(con)
    assert blocking == 0, text
    return con


def test_a_reader_that_stays_through_the_save_gets_a_plain_no_and_nothing_is_erased(short_wait, planted):
    con, db, target, fp = _ready(planted)
    r = _reader(db)
    try:
        with pytest.raises(ArepoError) as e:
            erase.erase(con, [target], who="Andy", why=WHY, preview_sha256=fp)
    finally:
        r.rollback()
        r.close()
    assert "Another program was reading the record" in str(e.value) and "Nothing was erased" in str(e.value), str(e.value)
    con = _whole(db)
    assert con.execute("SELECT 1 FROM notes WHERE note_id = ?", (target,)).fetchone()
    assert not con.execute("SELECT 1 FROM taken_out WHERE item_id = ? AND change = 'erased'", (target,)).fetchone()
    # and the same erase then goes through once the reader has gone
    erase.erase(con, [target], who="Andy", why=WHY, preview_sha256=erase.preview(con, [target])["preview_sha256"])
    assert not _whole(db).execute("SELECT 1 FROM notes WHERE note_id = ?", (target,)).fetchone()


def test_a_reader_that_arrives_after_the_save_stops_the_rewrite_plainly_and_finish_completes_it(short_wait, planted, monkeypatch):
    con, db, target, fp = _ready(planted)
    held = []

    def phase(name):
        if name == "committed":
            held.append(_reader(db))
    monkeypatch.setattr(erase, "_phase", phase)
    try:
        with pytest.raises(ArepoError) as e:
            erase.erase(con, [target], who="Andy", why=WHY, preview_sha256=fp)
    finally:
        for r in held:
            r.rollback()
            r.close()
    msg = str(e.value)
    assert "The erase is saved" in msg and "arepo finish-take-out" in msg and "Nothing was erased" not in msg, msg
    con = connect(db)
    assert con.execute("SELECT 1 FROM taken_out WHERE item_id = ? AND change = 'erased'", (target,)).fetchone()
    assert any("erase not finished" in p for p in erase.problems(con))
    monkeypatch.setattr(erase, "_phase", lambda name: None)
    assert "Finished erasing" in erase.finish(con)["message"]
    _whole(db)
