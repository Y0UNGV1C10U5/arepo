"""Intake/arrival safety proofs, using generated images instead of case files."""
from pathlib import Path
import shutil

import pytest
from PIL import Image

from arepo import intake as ik, record
from arepo.check import run_check
from arepo.db import ArepoError, connect


def image_intake(lanes_db, *, contested=False):
    con = connect(lanes_db)
    path = Path(lanes_db).parent / "notice.png"
    Image.new("RGB", (100, 100), "white").save(path)
    doc = ik.add_document(con, str(path), who="AI")["doc_id"]
    stamp = ik.start(con, doc, who="AI")["stamps"][0]
    render = ik.render(con, stamp, who="AI")
    ik.look(con, stamp, who="AI", page_type="image_only", marks=["checkbox"] if contested else ["none"],
            contested=contested, note="A form with a box.")
    return con, doc, stamp, render


def fake_text(monkeypatch):
    monkeypatch.setattr(ik, "_read_text", lambda *a: {"layout": "", "ocr": "A made up notice giving an inspection date.",
                                                   "methods": ["test OCR"], "ocr_mode": "6"})


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="B15: a second look erases a contested mark from the intake completion checks")
def test_relooking_must_not_bypass_a_contested_mark(lanes_db, monkeypatch):
    con, doc, stamp, _ = image_intake(lanes_db, contested=True)
    fake_text(monkeypatch)
    try:
        ik.look(con, stamp, who="AI", page_type="image_only", marks=["none"], contested=False, note="A form.")
    except ArepoError:
        return
    ik.extract(con, stamp, who="AI")
    ik.page_done(con, stamp, who="AI", disagreement="none")
    try:
        ik.finish(con, doc, who="AI")
    except ArepoError:
        return
    assert run_check(con)[1] > 0, "INTAKE COMPLETE and CLEAN despite an earlier contested look with no reading at all"


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="B16: an unfinished unread intake page is accepted as a fact's source")
def test_unfinished_intake_page_cannot_support_an_approved_fact(lanes_db):
    con, doc, stamp, _ = image_intake(lanes_db)
    try:
        p = record.propose_fact(con, date_text="2026-11-10", title="All pages considered", body="Inspection was refused.",
                                sources=[stamp], proposed_by="AI")
        record.decide_proposal(con, p["proposal_id"], accept=True, who="Owner")
        con.commit()
    except ArepoError:
        return
    assert con.execute("SELECT status FROM intakes WHERE doc_id=?", (doc,)).fetchone()[0] == "open"
    assert run_check(con)[1] > 0, "Approved fact on an unfinished unread intake page, with CLEAN"


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="B17: kept intake pictures are never re-fingerprinted by the record check")
def test_altered_kept_render_must_be_detected(lanes_db, monkeypatch):
    con, doc, stamp, render = image_intake(lanes_db)
    fake_text(monkeypatch)
    ik.extract(con, stamp, who="AI")
    ik.page_done(con, stamp, who="AI", disagreement="none")
    ik.finish(con, doc, who="AI")
    assert run_check(con)[1] == 0
    Path(render["on_disk"]).write_bytes(b"Changed or corrupted page picture")
    assert run_check(con)[1] > 0, "CLEAN after destroying the exact picture used for the eyes-first look"


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="B18: plug output folders follow symlinks into folders outside the case on the host")
def test_draft_copy_output_cannot_escape_the_case(lanes_db, tmp_path):
    from arepo import drafts
    con = connect(lanes_db)
    case = Path(lanes_db).parent
    outside = tmp_path / "not-mounted-in-the-box"
    outside.mkdir()
    (case / drafts.FOLDER).symlink_to(outside, target_is_directory=True)
    source = case / "new-paper.txt"
    source.write_text("A new fictional paper")
    try:
        drafts.add_draft(con, title="Motion", kind="motion", file_path=str(source), who="AI")
    except ArepoError:
        return
    assert not list(outside.rglob("*")), "The host-side plug wrote through a symlink outside the mounted case"


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="B19: original arrival files are not checked after their converted PDFs enter the tray")
def test_arrival_original_cannot_disappear_under_a_clean_check(lanes_db, monkeypatch):
    from arepo import arrivals
    import io
    from reportlab.pdfgen import canvas
    case = Path(lanes_db).parent
    original = case / "message.txt"
    original.write_text("A fictional original message.")
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer)
    c.drawString(72, 720, "A fictional conversion")
    c.save()
    monkeypatch.setattr(arrivals, "page_to_pdf", lambda *a: (buffer.getvalue(), "test converter"))
    con = connect(lanes_db)
    result = arrivals.arrive(con, str(original), who="AI")
    assert result["in_tray"]
    original.unlink()
    assert run_check(con)[1] > 0, "CLEAN although the original promised beside the converted PDF is gone"


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="B20: PDF provenance verification fails open when pdftotext cannot run")
def test_provenance_banner_check_must_fail_closed(monkeypatch):
    from arepo import arrivals
    markup = arrivals._page("x", arrivals._made("text", "original.txt", "ab" * 32), "<p>words</p>")

    def unavailable(*a, **kw):
        raise FileNotFoundError("pdftotext unavailable")

    monkeypatch.setattr(arrivals.subprocess, "run", unavailable)
    assert arrivals._faithful("anything.pdf", markup) is False, "An unverified PDF is declared faithful"


@pytest.mark.skipif(not all(shutil.which(t) for t in ("pdfinfo", "pdftotext", "pdftoppm")), reason="requires Poppler")
@pytest.mark.xfail(strict=True, raises=AssertionError, reason="B28: PDF extraction reopens unchecked source bytes after the eyes-first render")
def test_extracted_text_must_come_from_the_file_that_was_looked_at(lanes_db, monkeypatch):
    from reportlab.pdfgen import canvas
    con = connect(lanes_db)
    source = Path(lanes_db).parent / "notice.pdf"

    def make(words):
        c = canvas.Canvas(str(source))
        c.drawString(30, 700, words)
        c.save()

    original_words = "The original notice says access was allowed and the tenant agreed to every proposed inspection of the property in writing"
    replacement_words = "SUBSTITUTED The changed notice says access was refused and the tenant rejected every proposed inspection of the property in writing"
    make(original_words)
    original_bytes = source.read_bytes()
    doc = ik.add_document(con, str(source), who="AI")["doc_id"]
    stamp = ik.start(con, doc, who="AI")["stamps"][0]
    ik.render(con, stamp, who="AI")
    ik.look(con, stamp, who="AI", page_type="native_text", marks=["none"], contested=False, note="A typed notice.")
    # Keep OCR deterministic: it reads the original cached picture. The real PDF text reader reopens the source.
    monkeypatch.setattr(ik, "_ocr", lambda *a: original_words)
    make(replacement_words)
    try:
        result = ik.extract(con, stamp, who="AI")
    except ArepoError:
        return
    finally:
        source.write_bytes(original_bytes)
    ik.page_done(con, stamp, who="AI", disagreement="none")
    ik.finish(con, doc, who="AI")
    assert run_check(con)[1] == 0
    assert "SUBSTITUTED" not in result["text"], "CLEAN, but a different PDF supplied the banked words after the original was looked at"
