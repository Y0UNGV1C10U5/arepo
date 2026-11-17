"""R120 fix: a stop (or a reading program that dies) while the machine step reads a page never saves an empty reading.

The reading programs are replaced, on PATH, by a tiny stand-in program of this test's own: it counts its calls and, on the call
the test names, sends a stop to the test's process, exits with an error, or kills itself with a signal; every other call runs the
real program. Made-up data only."""
import os
import re
import stat
import shutil
import signal

import pytest

from arepo import intake, machine_intake
from arepo.arrivals import arrive_inbox
from arepo.check import run_check
from arepo.db import connect
from arepo.machine_intake import NO_WORDS, machine_intake as take_in
from test_machine_intake import (WHO, _lock, _memory, _put, _scanned_pdf, _text_pdf, _rows, stand_in)  # noqa: F401  (stand_in is an autouse fixture)

SCRIPT = """#!/bin/sh
# stand-in for {name}: call number $n does what ctl/{name}.$n says (stop | error | signal); anything else runs the real program
d="{ctl}"
n=$(cat "$d/{name}.count" 2>/dev/null || echo 0)
n=$((n + 1))
echo "$n" > "$d/{name}.count"
mode=$(cat "$d/{name}.$n" 2>/dev/null)
case "$mode" in
  stop) kill -TERM {pid}; exit 0 ;;
  error) echo "made-up trouble" >&2; exit 1 ;;
  signal) kill -9 $$ ;;
esac
exec {real} "$@"
"""

TEXT = ("A MADE-UP NOTICE FROM THE BUILDING. The tenant is asked to leave the bicycles in the shed and not in the hall. "
        "The shed key is kept with the manager and the hall is swept on Fridays.")


def _stand_ins(tmp_path, monkeypatch):
    """pdftotext and tesseract replaced on PATH. Returns arm(name, call_no, what)."""
    bindir, ctl = tmp_path / "standin-bin", tmp_path / "standin-ctl"
    bindir.mkdir(), ctl.mkdir()
    for name in ("pdftotext", "tesseract"):
        p = bindir / name
        p.write_text(SCRIPT.format(name=name, ctl=ctl, pid=os.getpid(), real=shutil.which(name)))
        p.chmod(p.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")

    def arm(name, call_no, what):
        (ctl / f"{name}.{call_no}").write_text(what)

    def disarm():
        for f in ctl.iterdir():
            f.unlink()
    return arm, disarm


def _one_page(db, pdf):
    _put(os.path.dirname(db), "Inbox/notice.pdf", pdf)
    con = connect(db)
    arrive_inbox(con, who="Test", report=False)
    return con


def _page_untouched_by_reading(con, db, res, *, stopped):
    c = res["counts"]
    assert (c["taken_in"], c["failed"], c["failed_before"], c["left_part_way"]) == (0, 0, 0, 1), res["message"]
    assert bool(res["stopped_early"]) is stopped
    assert not os.path.exists(_memory(db)), "the failed-before memory must not be written"
    assert not os.path.exists(_lock(db)) and not con.in_transaction
    assert con.execute("SELECT count(*) FROM bank WHERE kind = 'ocr_page'").fetchone()[0] == 0
    assert con.execute("SELECT count(*) FROM search_index WHERE kind = 'ocr'").fetchone()[0] == 0
    assert con.execute("SELECT count(*) FROM audit WHERE action = 'intake-extract'").fetchone()[0] == 0
    look = con.execute("SELECT * FROM page_reviews WHERE intake_doc IS NOT NULL").fetchone()
    assert look is not None and look["extract_methods"] is None and look["bank_id"] is None
    assert look["text_bytes_layout"] is None and look["text_bytes_tess"] is None and look["disagreement_note"] is None
    assert con.execute("SELECT bank_id FROM pages").fetchall() and all(r[0] is None for r in con.execute("SELECT bank_id FROM pages WHERE doc_id IN (SELECT doc_id FROM intakes)"))
    doc = con.execute("SELECT doc_id FROM intakes").fetchone()[0]
    assert [p["step"] for p in intake.status(con, doc)["pages"]] == ["looked at, machine text not read"]
    assert intake._intake(con, doc)["status"] == "open"
    row = _rows(os.path.dirname(db), res["report"])[0]
    assert row["outcome"] == "left part-way" and row["reason"] and "Traceback" not in row["reason"]
    return doc, row


def _next_run_finishes_it(con, db, doc):
    res = take_in(con, who=WHO)
    assert res["counts"]["taken_in"] == 1 and res["counts"]["failed"] == 0 and not res["stopped_early"], res["message"]
    assert intake._intake(con, doc)["status"] == "complete"
    words = con.execute("SELECT text FROM bank WHERE kind = 'ocr_page'").fetchone()[0]
    assert "bicycles" in words.lower()
    assert run_check(con)[1] == 0
    assert intake.checks(con, doc)["counts"] == {"order": 0, "marks_unresolved": 0, "flags": {}, "unbanked": 0}
    assert not os.path.exists(_memory(db))


CASES = [
    ("a stop during the text-layer read", _text_pdf, "pdftotext", 1, "stop", True),
    ("a stop during the first OCR", _scanned_pdf, "tesseract", 1, "stop", True),
    ("a stop during the second OCR", _scanned_pdf, "tesseract", 2, "stop", True),
    ("a text-layer program that exits with an error", _text_pdf, "pdftotext", 1, "error", False),
    ("an OCR program that exits with an error", _scanned_pdf, "tesseract", 1, "error", False),
    ("an OCR program killed by a signal", _scanned_pdf, "tesseract", 2, "signal", False),
    ("a text-layer program killed by a signal", _text_pdf, "pdftotext", 1, "signal", False),
]


@pytest.mark.parametrize("label,maker,prog,call_no,what,stopped", CASES, ids=[c[0] for c in CASES])
def test_a_reading_cut_short_is_never_saved_and_the_next_run_reads_the_page(lanes_db, tmp_path, monkeypatch, label, maker, prog, call_no, what, stopped):
    arm, disarm = _stand_ins(tmp_path, monkeypatch)
    con = _one_page(lanes_db, maker(TEXT))
    arm(prog, call_no, what)
    res = take_in(con, who=WHO)
    doc, row = _page_untouched_by_reading(con, lanes_db, res, stopped=stopped)
    if stopped:
        assert "stop" in row["reason"].lower()
    assert re.search(r"page 1", row["reason"])
    disarm()
    _next_run_finishes_it(con, lanes_db, doc)
    # nothing was read, looked at or pictured twice
    assert con.execute("SELECT count(*) FROM page_reviews WHERE intake_doc IS NOT NULL").fetchone()[0] == 1
    assert con.execute("SELECT count(*) FROM renders").fetchone()[0] == 1


def test_a_stop_in_the_middle_of_one_document_leaves_the_others_for_the_next_run(lanes_db, tmp_path, monkeypatch):
    arm, disarm = _stand_ins(tmp_path, monkeypatch)
    folder = os.path.dirname(lanes_db)
    _put(folder, "Inbox/a notice.pdf", _text_pdf(TEXT))
    _put(folder, "Inbox/b notice.pdf", _text_pdf(TEXT.replace("bicycles", "ladders")))
    con = connect(lanes_db)
    arrive_inbox(con, who="Test", report=False)
    arm("tesseract", 1, "stop")
    res = take_in(con, who=WHO)
    c = res["counts"]
    assert res["stopped_early"] and c["taken_in"] == 0 and c["left_part_way"] == 1 and c["not_tried"] == 1 and c["failed"] == 0
    assert con.execute("SELECT count(*) FROM bank WHERE kind = 'ocr_page'").fetchone()[0] == 0 and not os.path.exists(_memory(lanes_db))
    disarm()
    res = take_in(con, who=WHO)
    assert res["counts"]["taken_in"] == 2 and run_check(con)[1] == 0


def test_a_stop_asked_for_after_the_last_reading_began_still_throws_that_reading_away(lanes_db, tmp_path, monkeypatch):
    """Even when the program itself finished well, a reading that comes back after a stop was asked for is not kept."""
    arm, disarm = _stand_ins(tmp_path, monkeypatch)
    con = _one_page(lanes_db, _text_pdf(TEXT))
    real = intake._ocr

    def ocr_then_stop(path, psm):
        out = real(path, psm)
        os.kill(os.getpid(), signal.SIGTERM)
        return out
    monkeypatch.setattr(intake, "_ocr", ocr_then_stop)
    res = take_in(con, who=WHO)
    _page_untouched_by_reading(con, lanes_db, res, stopped=True)


def test_an_honestly_blank_page_is_still_saved_with_the_no_words_sentence(lanes_db, tmp_path, monkeypatch):
    _stand_ins(tmp_path, monkeypatch)               # the programs run fine (the stand-ins pass every call through)
    con = _one_page(lanes_db, _scanned_pdf(""))
    res = take_in(con, who=WHO)
    assert res["counts"]["taken_in"] == 1 and res["counts"]["left_part_way"] == 0 and res["counts"]["failed"] == 0, res["message"]
    look = con.execute("SELECT * FROM page_reviews WHERE intake_doc IS NOT NULL").fetchone()
    assert look["extract_methods"] and look["disagreement_note"] == NO_WORDS
    assert con.execute("SELECT count(*) FROM bank WHERE kind = 'ocr_page'").fetchone()[0] == 1
    assert run_check(con)[1] == 0 and not os.path.exists(_memory(lanes_db))


def test_a_page_read_but_not_finished_is_not_finished_from_a_reading_cut_short(lanes_db, tmp_path, monkeypatch):
    """The comparison of a page an earlier run read but did not finish is made again from the page: a cut-short reading there
    would write a false 'no words' comparison, so it is thrown away the same way."""
    arm, disarm = _stand_ins(tmp_path, monkeypatch)
    con = _one_page(lanes_db, _scanned_pdf(TEXT))
    real = intake.page_done

    def die(*a, **k):
        raise RuntimeError("the run was killed here")
    monkeypatch.setattr(intake, "page_done", die)
    take_in(con, who=WHO)
    monkeypatch.setattr(intake, "page_done", real)
    doc = con.execute("SELECT doc_id FROM intakes").fetchone()[0]
    assert [p["step"] for p in intake.status(con, doc)["pages"]] == ["read, not finished"]
    arm("tesseract", 3, "signal")                   # calls 1 and 2 were the first run's readings
    res = take_in(con, who=WHO, retry=True)
    assert res["counts"]["taken_in"] == 0 and res["counts"]["left_part_way"] == 1
    assert con.execute("SELECT disagreement_note FROM page_reviews WHERE intake_doc IS NOT NULL").fetchone()[0] is None
    disarm()
    res = take_in(con, who=WHO, retry=True)
    assert res["counts"]["taken_in"] == 1 and run_check(con)[1] == 0
    assert "NO_WORDS" not in res["message"] and con.execute("SELECT disagreement_note FROM page_reviews").fetchone()[0] != NO_WORDS


def test_the_ai_page_by_page_intake_is_unchanged_by_a_failing_program(lanes_db, tmp_path, monkeypatch):
    """intake.extract on its own (the AI's own page-by-page intake) behaves exactly as before: it does not look at exit status."""
    arm, disarm = _stand_ins(tmp_path, monkeypatch)
    con = _one_page(lanes_db, _scanned_pdf(TEXT))
    doc = intake.tray(con)["waiting"][0]["doc_id"]
    stamp = intake.start(con, doc, who="An AI")["stamps"][0]
    intake.render(con, stamp, who="An AI")
    intake.look(con, stamp, who="An AI", page_type="scan", marks=["none"], contested=False, note="A made-up page of text.")
    for n in range(1, 6):                           # both first readings and the three enlarged ones
        arm("tesseract", n, "error")
    out = intake.extract(con, stamp, who="An AI")
    assert out["bank_id"] and not intake._words(out["text"])         # today's behaviour, kept: a failed program reads as no words
