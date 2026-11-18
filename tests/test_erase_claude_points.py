"""Claude's three points on erase for good (18 November 2026), before format 11 goes live. Made-up data only.

D / B1: an erase blanks the log words of OTHER things' lines that mention the erased number. The preview said those things were
        "not changed" and did not count the lines: Andy said yes without seeing it. The preview now names them, counts their
        lines and carries the list in its fingerprint.
A1:     blanking a log line's words needed only a later take-out line naming it, never the erase itself. The log's never-changed
        rule now also needs the table `erasing` to hold something, which only happens inside an erase.
A2:     when the backup made AFTER an erase doesn't prove, the message now says the erase itself is done."""
import json
import shutil
import sqlite3

import pytest

from arepo import erase
from arepo import intake as ik
from arepo import notes as wb
from arepo.cli import main
from arepo.db import ArepoError, connect
from erase_helpers import WHY, blanked_lines, erase_now, hide
from test_take_out_hidden import planted  # noqa: F401  (the made-up case with one thing of every kind)

pytestmark = pytest.mark.skipif(not all(shutil.which(t) for t in ik.TOOLS), reason="needs Poppler and Tesseract")


def _other_note_that_mentions(con, target):
    """A second note, in view, with two log lines whose words name the target's number (an edit's why, twice)."""
    other = wb.add_note(con, kind="lead", title="Zqother made-up lead", body="made up", who="Andy")
    other = other["note_id"] if isinstance(other, dict) else other
    wb.update_note(con, other, who="Andy", why=f"reworded after reading {target}", body="made up, reworded")
    wb.update_note(con, other, who="Andy", why=f"see {target} again", body="made up, reworded twice")
    con.commit()
    return other


def test_the_preview_names_the_other_things_whose_log_lines_lose_their_words(planted, capsys):
    con, db, ids, words = planted
    target = ids["working note"]
    other = _other_note_that_mentions(con, target)
    hide(con, target)
    p = erase.preview(con, [target])
    assert p["other_log_lines"] == {other: 2}, p.get("other_log_lines")
    capsys.readouterr()
    assert main(["take-out-preview", target, "--db", db]) == 0
    out = capsys.readouterr().out
    assert f"{other} (2 lines)" in out and "other things' own log lines that name it lose their words" in out and "(not changed)" not in out, out
    # and that is what then happens: exactly those two lines of the other note are blanked, and the note itself is whole
    before = con.execute("SELECT title, body FROM notes WHERE note_id = ?", (other,)).fetchone()
    erase.erase(con, [target], who="Andy", why=WHY, preview_sha256=p["preview_sha256"])
    con = connect(db)
    assert len([r for r in blanked_lines(con) if r["object_id"] == other]) == 2
    assert tuple(con.execute("SELECT title, body FROM notes WHERE note_id = ?", (other,)).fetchone()) == tuple(before)


def test_a_new_mention_after_the_preview_makes_it_out_of_date(planted):
    con, db, ids, words = planted
    target = ids["working note"]
    hide(con, target)
    fp = erase.preview(con, [target])["preview_sha256"]
    assert erase.preview(con, [target])["other_log_lines"] == {}
    _other_note_that_mentions(con, target)
    assert erase.preview(con, [target])["preview_sha256"] != fp


def test_nothing_else_is_named_when_nothing_else_mentions_it(planted, capsys):
    con, db, ids, words = planted
    target = ids["working note"]
    hide(con, target)
    capsys.readouterr()
    assert main(["take-out-preview", target, "--db", db]) == 0
    assert "other things' own log lines" not in capsys.readouterr().out


def test_a_log_line_cannot_be_blanked_outside_an_erase_even_with_a_take_out_line_naming_it(planted):
    """A1. By hand: add a take-out line that names an untouched line's fingerprint, then blank that line. Refused."""
    from arepo.db import audit
    con, db, ids, words = planted
    victim = con.execute("SELECT seq, hash, at, actor, action, object_id, detail_json FROM audit WHERE action NOT IN ('take-out', 'bring-back', 'migrate') "
                         "ORDER BY seq DESC LIMIT 1").fetchone()
    audit(con, "Somebody", "take-out", victim["object_id"], {"change": "erased", "why": "made up", "blanked": {str(victim["seq"]): {"hash": victim["hash"]}}})
    con.commit()
    take = con.execute("SELECT max(seq) FROM audit").fetchone()[0]
    with pytest.raises(sqlite3.DatabaseError) as e:
        con.execute("UPDATE audit SET detail_json = ? WHERE seq = ?", (json.dumps({"taken out": take}, separators=(",", ":")), victim["seq"]))
    assert "only be added to" in str(e.value)
    con.rollback()
    assert con.execute("SELECT detail_json FROM audit WHERE seq = ?", (victim["seq"],)).fetchone()[0] == victim["detail_json"]


def test_a_real_erase_still_blanks_its_lines(planted):
    con, db, ids, words = planted
    erase_now(con, ids["working note"])
    assert blanked_lines(connect(db))


def test_a_failed_backup_after_the_erase_says_the_erase_is_done(planted, monkeypatch):
    con, db, ids, words = planted
    target = ids["working note"]
    hide(con, target)
    fp = erase.preview(con, [target])["preview_sha256"]
    real = erase.verify_backup
    calls = []

    def proof(db_path, backup):
        calls.append(backup)
        out = real(db_path, backup)
        return out if "before-erase" in backup else {**out, "problems": ["made-up fault"]}
    monkeypatch.setattr(erase, "verify_backup", proof)
    with pytest.raises(ArepoError) as e:
        erase.erase(con, [target], who="Andy", why=WHY, preview_sha256=fp)
    msg = str(e.value)
    assert "after the erase" in msg and "The erase itself is done and can't be undone" in msg and "only this backup failed" in msg
    assert "Nothing was erased" not in msg
    assert connect(db).execute("SELECT 1 FROM taken_out WHERE item_id = ? AND change = 'erased'", (target,)).fetchone()
