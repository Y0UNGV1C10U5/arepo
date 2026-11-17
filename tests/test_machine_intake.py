"""R120: 'arepo intake-by-machine' takes in every document waiting in the tray with no AI and nobody looking, on Andy's rule of
18 November 2026 (text in the record, not images). It calls intake's own functions in their own order, so every rule and check
of intake still runs. Made-up data only: made-up people, subjects and words.

Only the PDF maker for an email's page is replaced (by one that makes a real, fast PDF with a text layer); Poppler and
Tesseract are the real programs."""
import csv
import email.message
import hashlib
import io
import json
import os
import re
import signal
import sqlite3
import subprocess
import tempfile
import time

import pytest

from arepo import arrivals, filing, intake, machine_intake
from arepo.arrivals import arrive_inbox
from arepo.check import run_check
from arepo.db import ArepoError, connect
from arepo.machine_intake import machine_intake as take_in

WHO = "Arepo by machine, no AI (Andy's rule, 18 November 2026)"
OLD = time.time() - 3600


# ------------------------------------------------------------------------------------------------------ made-up files
def _wrap(text, width=88):
    lines = []
    for para in text.split("\n"):
        line = ""
        for w in para.split():
            if len(line) + len(w) + 1 > width:
                lines.append(line)
                line = w
            else:
                line = (line + " " + w).strip()
        lines.append(line)
    return lines


def _text_pdf(*pages):
    """A real PDF with a text layer: one page for each text given."""
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    for text in pages:
        c.setFont("Helvetica", 12)
        y = 720
        for line in _wrap(text):
            c.drawString(60, y, line)
            y -= 18
        c.showPage()
    c.save()
    return buf.getvalue()


def _scanned_pdf(*pages):
    """A real PDF whose pages are only pictures (no text layer, no fonts): the text pages above, rendered and put back as pictures."""
    from PIL import Image
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "src.pdf")
        with open(src, "wb") as f:
            f.write(_text_pdf(*pages))
        subprocess.run(["pdftoppm", "-r", "150", "-png", src, os.path.join(tmp, "p")], check=True)
        ims = [Image.open(os.path.join(tmp, n)).convert("RGB") for n in sorted(os.listdir(tmp)) if n.startswith("p") and n.endswith(".png")]
        buf = io.BytesIO()
        ims[0].save(buf, "PDF", save_all=True, append_images=ims[1:], resolution=150)
        return buf.getvalue()


@pytest.fixture(autouse=True)
def stand_in(monkeypatch):
    """The email-page PDF maker: a real one-page PDF with the page's words in its text layer, made fast."""
    def make(markup, name):
        body = re.sub(r"(?is)<head>.*?</head>", "", markup)
        body = re.sub(r"(?is)\(fingerprint sha256 [0-9a-f]+\)", "", body)
        body = re.sub(r"(?s)<[^>]+>", " ", body.replace("</tr>", "\n").replace("</p>", "\n").replace("<br>", "\n"))
        import html
        return _text_pdf(html.unescape(body)), "test converter"
    monkeypatch.setattr(arrivals, "page_to_pdf", make)
    monkeypatch.setattr(machine_intake, "LOCK_WAIT", 0)
    monkeypatch.setattr(arrivals, "LOCK_WAIT", 0)


def _put(folder, rel, data, age=OLD):
    p = os.path.join(folder, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    os.utime(p, (age, age))
    return p


def _mail(subject, date, body, attach=None):
    m = email.message.EmailMessage()
    m["From"], m["To"], m["Date"], m["Subject"] = "Manager <manager@example.com>", "Tenant <tenant@example.com>", date, subject
    m.set_content(body)
    if attach:
        name, data, kind = attach
        m.add_attachment(data, maintype=kind[0], subtype=kind[1], filename=name)
    return bytes(m)


THREE = (("Boiler inspection", "Tue, 10 Nov 2026 09:15:00 -0800", "The inspector for the boiler comes on Thursday morning at nine. "
          "Please leave the cellar door unlocked and move the blue ladder away from the furnace.",
          ("inspection report.pdf", _text_pdf("A MADE-UP INSPECTION REPORT. The furnace was checked and the small valve was replaced on Thursday. "
                                              "The gauge now reads steady and the cellar is dry.",
                                              "PAGE TWO of the made-up report. The inspector recommends a visit again in the spring, before the "
                                              "first cold week arrives."), ("application", "pdf"))),
         ("Rent receipt", "Wed, 11 Nov 2026 18:40:00 -0800", "Here is the receipt for the month of November. The amount is the same as last month.",
          ("rent notes.txt", b"A made-up note about the rent. The tenant paid on the first of the month and the manager wrote the receipt by hand.",
           ("text", "plain"))),
         ("Garden gate repair", "Thu, 12 Nov 2026 07:05:00 -0800", "The gate at the end of the garden was mended today. The new hinge is painted green.", None))


def _inbox(db):
    """Three made-up emails (one with a PDF attachment of two pages, one with a text attachment) put in the tray by arrive_inbox.
    Five documents in all."""
    folder = os.path.dirname(db)
    for n, (subject, date, body, attach) in enumerate(THREE):
        _put(folder, f"Inbox/mail {n}.eml", _mail(subject, date, body, attach))
    con = connect(db)
    res = arrive_inbox(con, who="Test", report=False)
    assert res["counts"]["documents"] == 5, res["message"]
    assert len(intake.tray(con)["waiting"]) == 5
    return con, folder


def _snapshot(folder):
    out = {}
    for d, dirs, fs in os.walk(folder):
        for n in dirs + fs:
            if n.endswith(("-wal", "-shm")):
                continue
            p = os.path.join(d, n)
            out[os.path.relpath(p, folder)] = None if os.path.isdir(p) else os.stat(p).st_size
    return out


def _rows(folder, rel):
    with open(os.path.join(folder, *rel.split("/")), newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _lock(db):
    return db + ".intake-by-machine.lock"


def _memory(db):
    return db + ".intake-by-machine-failed.json"


def _docs(con):
    return [r["doc_id"] for r in con.execute("SELECT doc_id FROM documents ORDER BY doc_id")]


# ----------------------------------------------------------------------------------------------------------- the whole job
def test_the_whole_tray_is_taken_in_filed_and_checked(lanes_db):
    con, folder = _inbox(lanes_db)
    before_docs = con.execute("SELECT count(*) FROM documents WHERE status = 'in record'").fetchone()[0]
    res = take_in(con, who=WHO)
    c = res["counts"]
    assert not res["stopped_early"] and c["taken_in"] == 5 and c["documents_looked_at"] == 5 and c["pages"] == 6, res["message"]
    assert (c["filed"], c["not_filed"], c["failed"], c["left_part_way"], c["left_alone_started_by_someone_else"]) == (5, 0, 0, 0, 0)
    assert c["documents_complete_before"] == before_docs and c["documents_complete_after"] == before_docs + 5
    assert intake.tray(con) == {**intake.tray(con), "waiting": [], "in_progress": []}
    assert not con.in_transaction and run_check(con)[1] == 0
    # every document is complete, every page has a machine look, and intake's own check lines are all 0
    new = [r for r in con.execute("SELECT doc_id FROM intakes WHERE status = 'complete' AND started_by = ?", (WHO,))]
    assert len(new) == 5
    for (doc_id,) in new:
        assert con.execute("SELECT status FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()[0] == "in record"
        k = intake.checks(con, doc_id)
        assert k["counts"] == {"order": 0, "marks_unresolved": 0, "flags": {}, "unbanked": 0}
        assert k["order"].endswith("0 rows with text before eyes") and k["bank"].endswith("0 pages unbanked")
    looks = con.execute("SELECT * FROM page_reviews WHERE intake_doc IS NOT NULL").fetchall()
    assert len(looks) == 6
    for r in looks:
        assert "by machine" in r["eyes_on_note"] and "nobody looking" in r["eyes_on_note"] and len(r["eyes_on_note"]) < 400
        assert (r["marks_present"], r["contested_flag"], r["reviewer"], r["flag"]) == ("none", "no", WHO, "")
        assert r["page_type_seen"] == "native_text"
        assert r["disagreement_note"].startswith("By machine only: the OCR of the page picture and the page's own text share ")
        assert re.search(r"share \d+ of every 100 words\.$", r["disagreement_note"])
    # every step of intake and the filing is logged in the --who given
    acts = {a for (a,) in con.execute("SELECT DISTINCT action FROM audit WHERE actor = ?", (WHO,))}
    assert {"intake-start", "intake-render", "intake-look", "intake-extract", "intake-page-done", "intake-complete", "file-away"} <= acts
    steps = con.execute("SELECT actor FROM audit WHERE action LIKE 'intake-%' AND action != 'intake-add' OR action = 'file-away'").fetchall()
    assert steps and all(r["actor"] == WHO for r in steps)
    # the emails' pages are filed with their day and subject, their .eml with them; the attachments with subject and own name
    letters = os.path.join(folder, "Filed", "Letters and email")
    names = sorted(os.listdir(letters))
    assert any(re.fullmatch(r"2026-11-10 Boiler inspection \(DOC\d+\)\.pdf", n) for n in names), "\n".join(names)
    assert any(re.fullmatch(r"2026-11-10 Boiler inspection \(DOC\d+\)\.eml", n) for n in names), "\n".join(names)
    assert any(re.fullmatch(r"2026-11-11 Rent receipt \(DOC\d+\)\.pdf", n) for n in names), "\n".join(names)
    assert any(re.fullmatch(r"2026-11-12 Garden gate repair \(DOC\d+\)\.eml", n) for n in names), "\n".join(names)
    assert any(re.fullmatch(r"2026-11-10 Boiler inspection - inspection report \(DOC\d+\)\.pdf", n) for n in names), "\n".join(names)
    assert any(re.fullmatch(r"2026-11-11 Rent receipt - rent notes \(DOC\d+\)\.pdf", n) for n in names), "\n".join(names)
    assert not [n for n in os.listdir(os.path.join(folder, "Inbox")) if n.endswith((".eml", ".pdf"))]
    # the report
    assert res["report"].startswith("Outputs/intake-by-machine ") and res["report"].endswith(".csv")
    rows = _rows(folder, res["report"])
    assert len(rows) == 5 and list(rows[0]) == ["document id", "outcome", "pages", "lowest match", "filed as", "reason"]
    assert all(r["outcome"].startswith("taken in") and r["filed as"].startswith("Filed/Letters and email/") for r in rows)
    assert sum(int(r["pages"]) for r in rows) == 6


def test_the_counts_and_the_message_hold_no_name_subject_or_address(lanes_db):
    con, folder = _inbox(lanes_db)
    res = take_in(con, who=WHO)
    assert all(isinstance(v, (int, bool)) for v in res["counts"].values())
    for word in ("Boiler", "boiler", "Rent", "Garden", "example.com", "manager", "tenant", "inspection report", ".eml", ".pdf", "mail 0"):
        assert word not in res["message"], word
    assert "5" in res["message"] and "\n" not in res["message"]


def test_a_second_run_does_nothing_and_says_so(lanes_db):
    con, folder = _inbox(lanes_db)
    take_in(con, who=WHO)
    audit_rows = con.execute("SELECT count(*) FROM audit").fetchone()[0]
    again = take_in(con, who=WHO)
    assert again["counts"]["documents_looked_at"] == 0 and again["counts"]["taken_in"] == 0 and not again["stopped_early"]
    assert "nothing" in again["message"].lower() and "waiting" in again["message"].lower()
    assert con.execute("SELECT count(*) FROM audit").fetchone()[0] == audit_rows
    assert not os.path.exists(_lock(lanes_db))


def test_limit_takes_that_many_and_leaves_the_rest_waiting(lanes_db):
    con, folder = _inbox(lanes_db)
    res = take_in(con, who=WHO, limit=1)
    c = res["counts"]
    assert c["taken_in"] == 1 and c["not_tried"] == 4 and not res["stopped_early"]
    assert len(intake.tray(con)["waiting"]) == 4
    assert [r["outcome"] for r in _rows(folder, res["report"])].count("not tried") == 4
    assert run_check(con)[1] == 0
    res = take_in(con, who=WHO)          # and the rest, next time, oldest first
    assert res["counts"]["taken_in"] == 4 and not intake.tray(con)["waiting"]


def test_oldest_document_first(lanes_db):
    con, folder = _inbox(lanes_db)
    first = intake.tray(con)["waiting"][0]["doc_id"]
    take_in(con, who=WHO, limit=1)
    assert con.execute("SELECT status FROM intakes WHERE doc_id = ?", (first,)).fetchone()[0] == "complete"


# ------------------------------------------------------------------------------------------------- not the machine's to touch
def test_an_intake_a_person_started_is_left_exactly_as_it_was_and_counted(lanes_db):
    con, folder = _inbox(lanes_db)
    mine, theirs = [d["doc_id"] for d in intake.tray(con)["waiting"]][:2]
    intake.start(con, theirs, who="A person")
    snap = [tuple(con.execute(q, (theirs,)).fetchall()) for q in
            ("SELECT * FROM intakes WHERE doc_id = ?", "SELECT * FROM pages WHERE doc_id = ?", "SELECT * FROM documents WHERE doc_id = ?")]
    audits = con.execute("SELECT count(*) FROM audit WHERE object_id = ?", (theirs,)).fetchone()[0]
    res = take_in(con, who=WHO)
    c = res["counts"]
    assert c["left_alone_started_by_someone_else"] == 1 and c["taken_in"] == 4 and c["left_part_way"] == 0
    assert snap == [tuple(con.execute(q, (theirs,)).fetchall()) for q in
                    ("SELECT * FROM intakes WHERE doc_id = ?", "SELECT * FROM pages WHERE doc_id = ?", "SELECT * FROM documents WHERE doc_id = ?")]
    assert con.execute("SELECT count(*) FROM audit WHERE object_id = ?", (theirs,)).fetchone()[0] == audits
    assert con.execute("SELECT count(*) FROM renders r JOIN pages p USING(page_id) WHERE p.doc_id = ?", (theirs,)).fetchone()[0] == 0
    assert con.execute("SELECT status FROM intakes WHERE doc_id = ?", (theirs,)).fetchone()[0] == "open"
    rows = {r["document id"]: r for r in _rows(folder, res["report"])}
    assert rows[theirs]["outcome"] == "left alone" and "started by" in rows[theirs]["reason"] and "A person" not in rows[theirs]["reason"]


def test_an_intake_an_ai_started_is_left_alone_too_even_with_looks_in_it(lanes_db):
    con, folder = _inbox(lanes_db)
    theirs = intake.tray(con)["waiting"][0]["doc_id"]
    st = intake.start(con, theirs, who="Hermes (an AI)")
    intake.render(con, st["stamps"][0], who="Hermes (an AI)")
    res = take_in(con, who=WHO)
    assert res["counts"]["left_alone_started_by_someone_else"] == 1 and res["counts"]["taken_in"] == 4
    assert con.execute("SELECT count(*) FROM page_reviews WHERE intake_doc = ?", (theirs,)).fetchone()[0] == 0


def test_a_look_by_another_hand_in_an_intake_that_has_this_steps_name_is_not_taken_over(lanes_db):
    """Started under this step's name, but a person has since looked at a page: no longer this step's own."""
    con, folder = _inbox(lanes_db)
    theirs = intake.tray(con)["waiting"][0]["doc_id"]
    st = intake.start(con, theirs, who=WHO)
    intake.render(con, st["stamps"][0], who="A person")
    intake.look(con, st["stamps"][0], who="A person", page_type="native_text", marks=["none"], contested=False, note="A plain page.")
    res = take_in(con, who=WHO)
    assert res["counts"]["left_alone_started_by_someone_else"] == 1 and res["counts"]["taken_in"] == 4
    assert con.execute("SELECT status FROM intakes WHERE doc_id = ?", (theirs,)).fetchone()[0] == "open"


def test_a_part_way_intake_of_this_step_is_finished_by_the_next_run(lanes_db, monkeypatch):
    con, folder = _inbox(lanes_db)
    two_pages = con.execute("SELECT doc_id FROM documents WHERE file_name LIKE '%inspection report%'").fetchone()[0]
    real = intake.page_done
    seen = []

    def stop_after_one_page(*a, **k):
        out = real(*a, **k)
        seen.append(a[1])
        if len(seen) == 2:      # the first document's only page, then the first page of the two-page attachment
            os.kill(os.getpid(), signal.SIGTERM)       # as if someone stopped the run
        return out
    monkeypatch.setattr(intake, "page_done", stop_after_one_page)
    first = take_in(con, who=WHO)
    assert first["stopped_early"] and first["counts"]["pages"] == 2 and first["report"] and not os.path.exists(_lock(lanes_db))
    assert first["counts"]["taken_in"] == 1 and first["counts"]["left_part_way"] == 1 and first["counts"]["not_tried"] == 3
    monkeypatch.setattr(intake, "page_done", real)
    open_ones = [r["doc_id"] for r in con.execute("SELECT doc_id FROM intakes WHERE status = 'open'")]
    assert open_ones == [two_pages]
    part = two_pages
    second = take_in(con, who=WHO)
    assert not second["stopped_early"] and not intake.tray(con)["waiting"] and not intake.tray(con)["in_progress"]
    assert con.execute("SELECT status FROM intakes WHERE doc_id = ?", (part,)).fetchone()[0] == "complete"
    assert second["counts"]["documents_looked_at"] == 5 - first["counts"]["taken_in"]
    # each page has exactly one look and one picture: nothing was done twice
    for (n_looks, n_pics) in con.execute("SELECT (SELECT count(*) FROM page_reviews r WHERE r.page_id = p.page_id), "
                                         "(SELECT count(*) FROM renders x WHERE x.page_id = p.page_id) FROM pages p WHERE p.doc_id IN "
                                         "(SELECT doc_id FROM intakes WHERE started_by = ?)", (WHO,)):
        assert (n_looks, n_pics) == (1, 1)
    assert run_check(con)[1] == 0
    assert two_pages in [r["doc_id"] for r in con.execute("SELECT doc_id FROM intakes WHERE status = 'complete'")]


def test_a_page_read_but_not_finished_by_an_earlier_run_is_finished_with_its_match(lanes_db, monkeypatch):
    con, folder = _inbox(lanes_db)
    real = intake.page_done

    def die(*a, **k):
        raise RuntimeError("the run was killed here")
    monkeypatch.setattr(intake, "page_done", die)
    take_in(con, who=WHO, limit=1)
    assert con.execute("SELECT count(*) FROM page_reviews WHERE intake_doc IS NOT NULL AND disagreement_note IS NULL "
                       "AND extract_methods IS NOT NULL").fetchone()[0] == 1
    monkeypatch.setattr(intake, "page_done", real)
    res = take_in(con, who=WHO, retry=True)
    assert res["counts"]["taken_in"] == 5 and run_check(con)[1] == 0
    notes = [r[0] for r in con.execute("SELECT disagreement_note FROM page_reviews WHERE intake_doc IS NOT NULL")]
    assert len(notes) == 6 and all(re.search(r"share \d+ of every 100 words\.$", n) for n in notes)


# --------------------------------------------------------------------------------------------------------- when things fail
def _failing_start(monkeypatch, fail_for):
    real = intake.start

    def start(con, doc_id, **k):
        if fail_for(doc_id):
            con.execute("BEGIN IMMEDIATE")       # the failure comes with a write half done
            raise RuntimeError("something nobody expected")
        return real(con, doc_id, **k)
    monkeypatch.setattr(intake, "start", start)


def test_one_unexpected_failure_does_not_stop_the_rest_and_is_not_retried_unless_asked(lanes_db, monkeypatch):
    con, folder = _inbox(lanes_db)
    bad = intake.tray(con)["waiting"][1]["doc_id"]
    broken = {bad}
    _failing_start(monkeypatch, lambda d: d in broken)
    res = take_in(con, who=WHO)
    c = res["counts"]
    assert c["failed"] == 1 and c["taken_in"] == 4 and not res["stopped_early"] and c["not_tried"] == 0
    assert not con.in_transaction and run_check(con)[1] == 0
    assert {r["document id"]: r["outcome"] for r in _rows(folder, res["report"])}[bad] == "failed"
    assert "RuntimeError" in {r["document id"]: r["reason"] for r in _rows(folder, res["report"])}[bad]
    remembered = json.load(open(_memory(lanes_db)))
    assert [r["doc_id"] for r in remembered] == [bad]
    # next run: not tried again
    again = take_in(con, who=WHO)
    assert again["counts"]["failed_before"] == 1 and again["counts"]["taken_in"] == 0 and again["counts"]["failed"] == 0
    assert {r["document id"]: r["outcome"] for r in _rows(folder, again["report"])}[bad] == "failed before"
    # with retry, and the fault gone, it goes in and is forgotten
    broken.clear()
    fixed = take_in(con, who=WHO, retry=True)
    assert fixed["counts"]["taken_in"] == 1 and fixed["counts"]["failed"] == 0
    assert not os.path.exists(_memory(lanes_db)) or json.load(open(_memory(lanes_db))) == []


def test_three_unexpected_failures_stop_the_run(lanes_db, monkeypatch):
    con, folder = _inbox(lanes_db)
    _failing_start(monkeypatch, lambda d: True)
    res = take_in(con, who=WHO)
    c = res["counts"]
    assert c["failed"] == 3 and res["stopped_early"] and c["not_tried"] == 2 and c["taken_in"] == 0
    assert not con.in_transaction and not os.path.exists(_lock(lanes_db)) and "stopped" in res["message"].lower()


def test_a_locked_database_stops_the_run_cleanly_and_marks_nothing_failed(lanes_db, monkeypatch):
    con, folder = _inbox(lanes_db)
    calls = []

    def locked(*a, **k):
        calls.append(1)
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(intake, "start", locked)
    res = take_in(con, who=WHO)
    assert res["stopped_early"] and res["counts"]["failed"] == 0 and len(calls) == 1 + machine_intake.LOCK_RETRIES
    assert res["counts"]["not_tried"] == 5 and not os.path.exists(_memory(lanes_db)) and not os.path.exists(_lock(lanes_db))
    assert "locked" in res["message"] or "another program" in res["message"]
    assert not con.in_transaction


def test_a_lock_that_clears_is_waited_out(lanes_db, monkeypatch):
    con, folder = _inbox(lanes_db)
    real, calls = intake.render, []

    def sometimes_locked(*a, **k):
        calls.append(1)
        if len(calls) <= 2:
            raise sqlite3.OperationalError("database is busy")
        return real(*a, **k)
    monkeypatch.setattr(intake, "render", sometimes_locked)
    res = take_in(con, who=WHO)
    assert res["counts"]["taken_in"] == 5 and res["counts"]["failed"] == 0 and not res["stopped_early"]


def test_a_page_that_will_not_render_leaves_the_document_part_way_and_says_so(lanes_db, monkeypatch):
    con, folder = _inbox(lanes_db)
    real = intake.render
    bad = {}

    def render(con_, stamp, **k):
        if not bad:
            bad["stamp"] = stamp
        if stamp == bad["stamp"]:
            raise ArepoError("Page 1 of x won't render. Record that on the page (flag page_will_not_render); nothing is inferred.")
        return real(con_, stamp, **k)
    monkeypatch.setattr(intake, "render", render)
    res = take_in(con, who=WHO)
    c = res["counts"]
    assert c["left_part_way"] == 1 and c["taken_in"] == 4 and c["failed"] == 0 and not res["stopped_early"]
    rows = _rows(folder, res["report"])
    one = [r for r in rows if r["outcome"] == "left part-way"]
    assert len(one) == 1 and "will not render" in one[0]["reason"]
    assert con.execute("SELECT status FROM intakes WHERE doc_id = ?", (one[0]["document id"],)).fetchone()[0] == "open"
    assert not os.path.exists(_memory(lanes_db))


# --------------------------------------------------------------------------------------------------------------- dry run
def test_a_dry_run_changes_nothing_and_says_what_it_would_do(lanes_db):
    con, folder = _inbox(lanes_db)
    theirs = intake.tray(con)["waiting"][0]["doc_id"]
    intake.start(con, theirs, who="A person")
    con.commit()
    db_bytes = open(lanes_db, "rb").read()
    tree = _snapshot(folder)
    res = take_in(con, who=WHO, dry_run=True)
    assert open(lanes_db, "rb").read() == db_bytes and _snapshot(folder) == tree
    assert not os.path.exists(_lock(lanes_db)) and not os.path.exists(_memory(lanes_db))
    c = res["counts"]
    assert res["report"] is None and not res["stopped_early"]
    assert c["documents_looked_at"] == 4 and c["left_alone_started_by_someone_else"] == 1
    assert (c["would_be_emails_own_pages"], c["would_be_attachments"], c["would_be_other"]) == (2, 2, 0)
    assert "dry run" in res["message"].lower() and "nothing" in res["message"].lower()
    assert intake.tray(con)["waiting"] and len(intake.tray(con)["waiting"]) == 4


def test_other_files_that_arrived_on_their_own_are_filed_as_other_under_their_own_name(lanes_db):
    folder = os.path.dirname(lanes_db)
    _put(folder, "Inbox/a made-up letter.pdf", _text_pdf("A MADE-UP LETTER. It says only that the garden is green and the gate is shut."))
    con = connect(lanes_db)
    arrive_inbox(con, who="Test", report=False)
    res = take_in(con, who=WHO, dry_run=True)
    assert res["counts"]["would_be_other"] == 1
    res = take_in(con, who=WHO)
    assert res["counts"]["filed"] == 1
    rows = _rows(folder, res["report"])
    assert re.fullmatch(r"Filed/Other/\d{4}-\d{2}-\d{2} a made-up letter \(DOC\d+\)\.pdf", rows[0]["filed as"]), rows[0]["filed as"]
    assert not re.match(r"\d{4}-\d{2}-\d{2} ", os.path.basename(rows[0]["filed as"])) or True      # a day is the day it was added


# ------------------------------------------------------------------------------------------------------- the match and pages
def test_a_page_with_a_low_match_is_taken_in_and_listed(lanes_db, monkeypatch):
    con, folder = _inbox(lanes_db)
    monkeypatch.setattr(intake, "_ocr", lambda path, psm: "zebra quartz walnut velvet harbour lantern meadow cobalt sparrow ember")
    res = take_in(con, who=WHO)
    c = res["counts"]
    assert c["taken_in"] == 5 and c["low_match_pages"] == 6 and c["failed"] == 0
    rows = _rows(folder, res["report"])
    assert all("low match" in r["outcome"] and int(r["lowest match"]) < 80 for r in rows)
    notes = [r[0] for r in con.execute("SELECT disagreement_note FROM page_reviews WHERE intake_doc IS NOT NULL")]
    assert all(re.search(r"share \d+ of every 100 words\.$", n) and int(re.search(r"share (\d+) of", n).group(1)) < 80 for n in notes)
    assert run_check(con)[1] == 0
    assert "low match" in res["message"]


def test_a_scanned_pdf_is_a_scan_and_its_two_ocr_readings_are_compared(lanes_db):
    folder = os.path.dirname(lanes_db)
    _put(folder, "Inbox/scanned notice.pdf", _scanned_pdf("A MADE-UP SCANNED NOTICE. The tenant is asked to leave the bicycles in the shed and not in the hall. "
                                                         "The shed key is kept with the manager."))
    con = connect(lanes_db)
    arrive_inbox(con, who="Test", report=False)
    res = take_in(con, who=WHO)
    assert res["counts"]["taken_in"] == 1 and res["counts"]["pages"] == 1
    look = con.execute("SELECT * FROM page_reviews WHERE intake_doc IS NOT NULL").fetchone()
    assert look["page_type_seen"] == "scan" and int(look["text_bytes_layout"] or 0) == 0
    assert look["disagreement_note"].startswith("By machine only: the two OCR readings of the page picture")
    assert re.search(r"share \d+ of every 100 words\.$", look["disagreement_note"])


def test_a_picture_file_is_image_only(lanes_db):
    from PIL import Image, ImageDraw
    folder = os.path.dirname(lanes_db)
    im = Image.new("RGB", (1700, 2200), "white")
    d = ImageDraw.Draw(im)
    try:
        from PIL import ImageFont
        font = ImageFont.load_default(size=44)
    except TypeError:
        font = None
    for n, line in enumerate(_wrap("A MADE-UP PHOTOGRAPH OF A NOTICE. The notice says the bins go out on Monday and the gate stays shut all week long.", 40)):
        d.text((100, 100 + n * 80), line, fill="black", font=font)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    _put(folder, "Inbox/notice photo.png", buf.getvalue())
    con = connect(lanes_db)
    arrive_inbox(con, who="Test", report=False)
    res = take_in(con, who=WHO)
    assert res["counts"]["taken_in"] == 1
    assert con.execute("SELECT page_type_seen FROM page_reviews WHERE intake_doc IS NOT NULL").fetchone()[0] == "image_only"


# --------------------------------------------------------------------------------------------------------------- safety
def test_a_run_going_makes_a_second_refuse_and_a_dead_runs_lock_is_taken_over(lanes_db):
    con, folder = _inbox(lanes_db)
    with open(_lock(lanes_db), "w") as f:
        f.write(f"{os.getpid()} 2026-11-18T10:00:00+10:00\n")
    with pytest.raises(ArepoError, match="already running"):
        take_in(con, who=WHO)
    assert os.path.exists(_lock(lanes_db)) and len(intake.tray(con)["waiting"]) == 5
    dead = os.fork()
    if dead == 0:
        os._exit(0)
    os.waitpid(dead, 0)
    with open(_lock(lanes_db), "w") as f:
        f.write(f"{dead} 2026-11-18T10:00:00+10:00\n")
    res = take_in(con, who=WHO, limit=1)
    assert "taken over" in res["message"] and res["counts"]["taken_in"] == 1 and not os.path.exists(_lock(lanes_db))


def test_the_lock_is_let_go_when_the_run_blows_up(lanes_db, monkeypatch):
    con, folder = _inbox(lanes_db)
    monkeypatch.setattr(machine_intake, "_waiting_documents", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        take_in(con, who=WHO)
    assert not os.path.exists(_lock(lanes_db))


def test_a_dry_run_takes_no_lock(lanes_db):
    con, folder = _inbox(lanes_db)
    with open(_lock(lanes_db), "w") as f:
        f.write(f"{os.getpid()} 2026-11-18T10:00:00+10:00\n")
    assert take_in(con, who=WHO, dry_run=True)["counts"]["documents_looked_at"] == 5


def test_progress_is_called_every_25_documents(lanes_db, monkeypatch):
    con, folder = _inbox(lanes_db)
    monkeypatch.setattr(machine_intake, "PROGRESS_EVERY", 2)
    lines = []
    take_in(con, who=WHO, progress=lines.append)
    assert len(lines) == 3 and all(re.search(r"\d+ of 5", l) for l in lines[:2]) and not any("Boiler" in l for l in lines)
    assert machine_intake.__dict__["PROGRESS_EVERY"] == 2


def test_who_is_needed(lanes_db):
    con, folder = _inbox(lanes_db)
    with pytest.raises(ArepoError, match="Say who"):
        take_in(con, who="  ")


# ------------------------------------------------------------------------------------------------------------- the command
def test_the_command_prints_the_counts_and_exits_0(lanes_db, capsys):
    from arepo import cli
    con, folder = _inbox(lanes_db)
    assert cli.main(["intake-by-machine", "--db", lanes_db, "--who", WHO, "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "Dry run" in out and "Boiler" not in out
    assert cli.main(["intake-by-machine", "--db", lanes_db, "--who", WHO, "--limit", "2"]) == 0
    out = capsys.readouterr().out
    assert "Documents taken in: 2" in out and "Outputs/intake-by-machine " in out and "Boiler" not in out and "example.com" not in out
    assert cli.main(["intake-by-machine", "--db", lanes_db, "--who", WHO]) == 0
    out = capsys.readouterr().out
    assert "Documents taken in: 3" in out and "Filed: 3" in out and "Low match pages: 0" in out
    assert run_check(connect(lanes_db))[1] == 0


def test_the_command_exits_1_when_the_run_stopped_early(lanes_db, capsys, monkeypatch):
    from arepo import cli
    con, folder = _inbox(lanes_db)
    _failing_start(monkeypatch, lambda d: True)
    assert cli.main(["intake-by-machine", "--db", lanes_db, "--who", WHO]) == 1
    assert "Stopped early" in capsys.readouterr().out


# ---------------------------------------------------------------------------------------------- how it picks titles and days
def test_titles_and_days_for_what_the_email_gave():
    assert machine_intake._fit_title("Re: Boiler inspection!!", None) == "Re Boiler inspection"
    t = machine_intake._fit_title("A very long subject " * 10, "inspection report")
    assert t.endswith(" - inspection report") and len(t) <= 80
    assert machine_intake._fit_title("", None, fallback="the email file") == "the email file"
    assert machine_intake._fit_title("???", None, fallback="a mail 0") == "a mail 0"
    assert machine_intake._day_of("Tue, 10 Nov 2026 09:15:00 -0800") == "2026-11-10"
    assert machine_intake._day_of("not a date") is None and machine_intake._day_of(None) is None
    assert machine_intake._share("a b c d", "a b c d") == 100 and machine_intake._share("a b", "c d") == 0
    assert machine_intake._share("Alpha beta", "alpha BETA gamma delta") == 50


# ------------------------------------------------------------------------------------------ the builder's four additions
def test_one_fixed_name_is_the_default_on_every_step_and_the_command_needs_no_who(lanes_db, capsys):
    from arepo import cli
    assert machine_intake.WHO == "intake-by-machine (no AI, R120)"
    con, folder = _inbox(lanes_db)
    assert cli.main(["intake-by-machine", "--db", lanes_db, "--limit", "2"]) == 0
    capsys.readouterr()
    rows = con.execute("SELECT actor FROM audit WHERE (action LIKE 'intake-%' AND action != 'intake-add') OR action = 'file-away'").fetchall()
    assert rows and {r["actor"] for r in rows} == {machine_intake.WHO}
    res = take_in(con)                                     # and the function's default is the same name
    assert res["counts"]["taken_in"] == 3
    assert {r[0] for r in con.execute("SELECT DISTINCT started_by FROM intakes WHERE status = 'complete' AND started_by LIKE 'intake-by-machine%'")} == {machine_intake.WHO}
    assert con.execute("SELECT count(*) FROM intakes WHERE started_by = ?", (machine_intake.WHO,)).fetchone()[0] == 5


def test_its_own_part_way_intakes_come_before_anything_new(lanes_db):
    con, folder = _inbox(lanes_db)
    last = intake.tray(con)["waiting"][-1]["doc_id"]
    intake.start(con, last, who=machine_intake.WHO)
    found = machine_intake._waiting_documents(con, machine_intake.WHO)
    assert found["mine"][0] == last and found["own_open"] == [last] and last not in found["waiting"] and found["left_alone"] == []
    assert machine_intake._waiting_documents(con, "somebody else")["left_alone"] == [last]


@pytest.mark.parametrize("stop_after", ["look", "extract", "page_done"])
def test_a_run_stopped_after_a_step_of_page_one_is_carried_on_from_there(lanes_db, monkeypatch, stop_after):
    con, folder = _inbox(lanes_db)
    two_pages = con.execute("SELECT doc_id FROM documents WHERE file_name LIKE '%inspection report%'").fetchone()[0]
    real = getattr(intake, stop_after)
    calls = []

    def stopping(con_, stamp, **k):
        out = real(con_, stamp, **k)
        if con_.execute("SELECT doc_id FROM pages WHERE stamp = ?", (stamp,)).fetchone()[0] == two_pages and not calls:
            calls.append(stamp)
            raise KeyboardInterrupt
        return out
    monkeypatch.setattr(intake, stop_after, stopping)
    first = take_in(con, who=WHO)
    assert first["stopped_early"] and first["counts"]["taken_in"] == 1 and first["counts"]["left_part_way"] == 1 and not os.path.exists(_lock(lanes_db))
    assert intake._intake(con, two_pages)["status"] == "open" and not os.path.exists(_memory(lanes_db))
    monkeypatch.setattr(intake, stop_after, real)
    second = take_in(con, who=WHO, limit=1)           # its own first: the one limit is spent on the part-way one, not a new one
    assert second["counts"]["taken_in"] == 1 and len(intake.tray(con)["waiting"]) == 3
    assert intake._intake(con, two_pages)["status"] == "complete"
    for (n_looks, n_pics, n_done) in con.execute("SELECT (SELECT count(*) FROM page_reviews r WHERE r.page_id = p.page_id), "
                                                 "(SELECT count(*) FROM renders x WHERE x.page_id = p.page_id), "
                                                 "(SELECT count(*) FROM page_reviews r WHERE r.page_id = p.page_id AND r.disagreement_note IS NOT NULL) "
                                                 "FROM pages p WHERE p.doc_id = ?", (two_pages,)):
        assert (n_looks, n_pics, n_done) == (1, 1, 1)
    assert intake.checks(con, two_pages)["counts"] == {"order": 0, "marks_unresolved": 0, "flags": {}, "unbanked": 0}
    take_in(con, who=WHO)
    assert run_check(con)[1] == 0 and not intake.tray(con)["waiting"] and not intake.tray(con)["in_progress"]


def test_a_document_complete_in_the_record_but_still_in_the_inbox_is_filed_by_the_next_run(lanes_db, monkeypatch):
    con, folder = _inbox(lanes_db)
    real = filing.file_away

    def cannot(*a, **k):
        raise ArepoError("The disk it files onto is full (made-up reason). It stays in the Inbox.")
    monkeypatch.setattr(filing, "file_away", cannot)
    first = take_in(con, who=WHO)
    assert first["counts"]["taken_in"] == 5 and first["counts"]["not_filed"] == 5 and first["counts"]["filed"] == 0 and first["counts"]["failed"] == 0
    assert all(r["outcome"] == "taken in, not filed" and "made-up reason" in r["reason"] for r in _rows(folder, first["report"]))
    assert not os.path.isdir(os.path.join(folder, "Filed", "Letters and email"))
    # still failing: counted as not filed, with its reason, and not as a failure of the document
    monkeypatch.setattr(machine_intake, "file_away", cannot)
    again = take_in(con, who=WHO)
    assert again["counts"]["documents_looked_at"] == 0 and again["counts"]["complete_but_still_in_inbox_found"] == 5
    assert again["counts"]["not_filed"] == 5 and again["counts"]["failed"] == 0 and not os.path.exists(_memory(lanes_db))
    assert all(r["outcome"] == "complete, not filed" and "made-up reason" in r["reason"] for r in _rows(folder, again["report"]))
    # the fault gone: the next run files all five, with the same kind, title and day as a normal run
    monkeypatch.setattr(filing, "file_away", real)
    monkeypatch.setattr(machine_intake, "file_away", real)
    last = take_in(con, who=WHO)
    assert last["counts"]["filed"] == 5 and last["counts"]["filed_late"] == 5 and last["counts"]["not_filed"] == 0 and not last["stopped_early"]
    names = sorted(os.listdir(os.path.join(folder, "Filed", "Letters and email")))
    assert any(re.fullmatch(r"2026-11-10 Boiler inspection - inspection report \(DOC\d+\)\.pdf", n) for n in names), "\n".join(names)
    assert any(re.fullmatch(r"2026-11-12 Garden gate repair \(DOC\d+\)\.eml", n) for n in names), "\n".join(names)
    assert run_check(con)[1] == 0
    assert take_in(con, who=WHO)["counts"]["complete_but_still_in_inbox_found"] == 0


def test_an_intake_somebody_else_finished_is_not_filed_by_this_step(lanes_db, monkeypatch):
    con, folder = _inbox(lanes_db)
    monkeypatch.setattr(filing, "file_away", lambda *a, **k: (_ for _ in ()).throw(ArepoError("made-up refusal")))
    assert take_in(con, who="Another name", limit=1)["counts"]["not_filed"] == 1
    res = take_in(con, who=WHO, dry_run=True)
    assert res["counts"]["would_file_complete_but_in_inbox"] == 0


def test_a_date_that_is_no_day_is_filed_with_no_date_and_an_empty_subject_uses_the_file_stem(lanes_db):
    folder = os.path.dirname(lanes_db)
    _put(folder, "Inbox/mail zero.eml", _mail("!!!", "not a date at all", "A made-up note about nothing in particular, only some words here."))
    con = connect(lanes_db)
    arrive_inbox(con, who="Test", report=False)
    res = take_in(con, who=WHO)
    assert res["counts"]["filed"] == 1 and res["counts"]["not_filed"] == 0, res["message"]
    names = os.listdir(os.path.join(folder, "Filed", "Letters and email"))
    assert any(re.fullmatch(r"\d{4}-\d{2}-\d{2} mail zero \(DOC\d+\)\.pdf", n) for n in names), "\n".join(names)


def test_the_page_type_comes_from_the_kind_of_file_and_the_text_is_not_read_before_the_look(lanes_db, monkeypatch):
    folder = os.path.dirname(lanes_db)
    _put(folder, "Inbox/mail 0.eml", _mail(*THREE[2][:3]))
    _put(folder, "Inbox/typed letter.pdf", _text_pdf("A MADE-UP TYPED LETTER. It says the garden is green and the gate is shut for the winter months."))
    _put(folder, "Inbox/scanned notice.pdf", _scanned_pdf("A MADE-UP SCANNED NOTICE. The tenant is asked to leave the bicycles in the shed and not in the hall."))
    con = connect(lanes_db)
    arrive_inbox(con, who="Test", report=False)
    events = []
    real_run, real_look = intake._run, intake.look

    def run(args, *a, **k):
        events.append(args[0])
        return real_run(args, *a, **k)

    def look(con_, stamp, **k):
        since = events[len(events) - 1 - events[::-1].index("pdftoppm"):]
        assert "pdftotext" not in since and "tesseract" not in since, since          # no text was read for this page yet
        return real_look(con_, stamp, **k)
    monkeypatch.setattr(intake, "_run", run)
    monkeypatch.setattr(intake, "look", look)
    res = take_in(con, who=WHO)
    assert res["counts"]["taken_in"] == 3
    types = {r["file_name"]: r["page_type_seen"] for r in con.execute(
        "SELECT d.file_name, r.page_type_seen FROM page_reviews r JOIN pages p USING(page_id) JOIN documents d ON d.doc_id = p.doc_id "
        "WHERE r.intake_doc IS NOT NULL")}
    assert sorted(types.values()) == ["native_text", "native_text", "scan"]
    assert [n for n, t in types.items() if t == "scan"][0].startswith("scanned notice")


# ------------------------------------------------------------------------- pictures attached to emails (the builder's own test)
def _big_png(seed):
    import random
    from PIL import Image
    buf = io.BytesIO()
    Image.frombytes("RGB", (120, 120), random.Random(seed).randbytes(120 * 120 * 3)).save(buf, "PNG")
    return buf.getvalue()


def _with_a_picture_in_the_tray(db):
    """One made-up email whose picture attachment went into the tray as a document (as the tray step did before 18 November 2026),
    and one picture that arrived on its own."""
    folder = os.path.dirname(db)
    _put(folder, "Inbox/mail p.eml", _mail("Fence photo", "Fri, 13 Nov 2026 10:00:00 -0800", "The photo of the mended fence is attached to this note.",
                                           ("fence.png", _big_png("fence"), ("image", "png"))))
    _put(folder, "Inbox/own photo.png", _big_png("own"))
    con = connect(db)
    assert arrive_inbox(con, who="Test", report=False)["counts"]["documents"] == 3          # the email's page, its picture, the lone picture
    return con, folder


def test_a_picture_attached_to_an_email_is_left_in_the_tray_and_a_picture_on_its_own_is_taken_in(lanes_db, monkeypatch):
    con, folder = _with_a_picture_in_the_tray(lanes_db)
    monkeypatch.setattr(arrivals, "PICTURES", False)                                        # Andy's rule, as it is live
    dry = take_in(con, who=WHO, dry_run=True)["counts"]
    assert dry["documents_looked_at"] == 2 and dry["pictures_left_in_tray"] == 1
    res = take_in(con, who=WHO)
    c = res["counts"]
    assert (c["documents_looked_at"], c["taken_in"], c["pictures_left_in_tray"], c["failed"], c["not_tried"]) == (2, 2, 1, 0, 0), res["message"]
    assert "1 picture attached to an email left in the tray" in res["message"]
    waiting = intake.tray(con)["waiting"]
    assert len(waiting) == 1 and waiting[0]["file_name"].endswith("fence.png")                   # still waiting, never started
    assert intake._intake(con, waiting[0]["doc_id"]) is None
    left = [r for r in _rows(folder, res["report"]) if r["outcome"] == "left in the tray"]
    assert len(left) == 1 and "picture attached to an email" in left[0]["reason"]
    assert run_check(con)[1] == 0
    again = take_in(con, who=WHO)["counts"]
    assert again["documents_looked_at"] == 0 and again["pictures_left_in_tray"] == 1 and again["taken_in"] == 0


def test_with_the_pictures_switch_on_a_picture_attached_to_an_email_is_taken_in(lanes_db):
    con, folder = _with_a_picture_in_the_tray(lanes_db)                                     # the switch is on in these tests (conftest)
    c = take_in(con, who=WHO)["counts"]
    assert (c["taken_in"], c["pictures_left_in_tray"]) == (3, 0) and intake.tray(con)["waiting"] == []


# ------------------------------------------------------- out of view (R101): the machine step never touches what was taken out
WHY_OUT = "Andy asked for it to go out of view: it arrived by mistake."


def _take_out(con, doc_id):
    from arepo.hidden import preview, take_out
    take_out(con, [doc_id], who="Andy", why=WHY_OUT, preview_sha256=preview(con, [doc_id])["preview_sha256"])


def test_a_waiting_document_taken_out_of_view_is_not_taken_in_and_is_after_it_comes_back(lanes_db):
    from arepo.hidden import bring_back
    from arepo.movein import move_in
    con, folder = _inbox(lanes_db)
    move_in(con, who="Andy")
    out = sorted((w["doc_id"] for w in intake.tray(con)["waiting"]), key=lambda d: int(re.search(r"\d+", d).group()))[0]
    _take_out(con, out)
    res = take_in(con, who=WHO)
    c = res["counts"]
    assert (c["documents_looked_at"], c["taken_in"], c["failed"], c["refused"], c["left_part_way"]) == (4, 4, 0, 0, 0), res["message"]
    assert intake._intake(con, out) is None and run_check(con)[1] == 0
    bring_back(con, out, who="Andy", why="Andy changed his mind: it is needed after all.")
    c = take_in(con, who=WHO)["counts"]
    assert (c["documents_looked_at"], c["taken_in"]) == (1, 1) and intake._intake(con, out)["status"] == "complete"


def test_its_own_part_way_intake_taken_out_of_view_is_left_alone_and_counted(lanes_db, monkeypatch):
    from arepo.movein import move_in
    con, folder = _inbox(lanes_db)
    move_in(con, who="Andy")
    real = intake.page_done

    def stop_here(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(intake, "page_done", stop_here)
    first = take_in(con, who=WHO, limit=1)
    assert first["counts"]["left_part_way"] == 1
    monkeypatch.setattr(intake, "page_done", real)
    mine = con.execute("SELECT doc_id FROM intakes WHERE status = 'open'").fetchone()[0]
    _take_out(con, mine)
    res = take_in(con, who=WHO)
    c = res["counts"]
    assert (c["taken_in"], c["out_of_view_left_alone"], c["failed"], c["refused"], c["left_part_way"]) == (4, 1, 0, 0, 0), res["message"]
    assert intake._intake(con, mine)["status"] == "open" and run_check(con)[1] == 0
    assert "1 out of view, left alone" in res["message"]


def test_its_own_complete_document_still_in_the_inbox_and_out_of_view_is_not_filed(lanes_db, monkeypatch):
    from arepo.movein import move_in
    con, folder = _inbox(lanes_db)
    move_in(con, who="Andy")
    monkeypatch.setattr(filing, "file_away", lambda *a, **k: (_ for _ in ()).throw(ArepoError("made-up: could not be filed")))
    first = take_in(con, who=WHO, limit=1)["counts"]
    assert first["taken_in"] == 1 and first["not_filed"] == 1
    monkeypatch.undo()
    monkeypatch.setattr(machine_intake, "LOCK_WAIT", 0)
    done = con.execute("SELECT doc_id FROM intakes WHERE status = 'complete' AND started_by = ?", (WHO,)).fetchone()[0]
    _take_out(con, done)
    res = take_in(con, who=WHO)
    c = res["counts"]
    assert c["filed_late"] == 0 and c["out_of_view_left_alone"] == 1 and c["not_filed"] == 0 and c["taken_in"] == 4, res["message"]
    assert run_check(con)[1] == 0
