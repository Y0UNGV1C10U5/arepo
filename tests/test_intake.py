"""Intake (stage B): a new document taken in page by page, eyes first, with the order held by the software and the
database. All on made-up documents."""
import asyncio
import json
import os
import shutil
import sqlite3
import subprocess
import zipfile

import pytest

from arepo import evidence as ev
from arepo import intake as ik
from arepo import notes as wb
from arepo import record
from arepo.check import run_check
from arepo.db import ArepoError, connect
from arepo.search import search

pytestmark = pytest.mark.skipif(not all(shutil.which(t) for t in ik.TOOLS), reason="needs Poppler and Tesseract")


def _pdf(path, pages, scribble_on=None):
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(str(path), pagesize=letter)
    for n, lines in enumerate(pages, start=1):
        y = 700
        for line in lines:
            c.setFont("Helvetica", 14)
            c.drawString(72, y, line)
            y -= 26
        if n == scribble_on:
            c.setLineWidth(2)
            c.bezier(90, 300, 140, 360, 180, 250, 240, 320)
            c.line(72, 290, 300, 290)
        c.showPage()
    c.save()
    return str(path)


def _scan(pdf, page, out, dpi=150):
    subprocess.run(["pdftoppm", "-r", str(dpi), "-png", "-f", str(page), "-l", str(page), "-singlefile", pdf, str(out)[:-4]], check=True)
    return str(out)


def _call(server, tool, **args):
    res = asyncio.run(server.call_tool(tool, args))
    return json.loads(res.content[0].text), res.content


@pytest.fixture
def case(lanes_db, tmp_path):
    con = connect(lanes_db)
    folder = os.path.dirname(lanes_db)
    inbox = os.path.join(folder, "Inbox", "new")
    os.makedirs(inbox)
    notice = _pdf(os.path.join(inbox, "Boiler notice.pdf"),
                  [["NOTICE TO THE TENANT", "The boiler service log shows the annual check was skipped.",
                    "The quartermaster kept the marmalade ledger for the building."],
                   ["Signed by the manager on the line below.", "Date: 2025-01-12"]], scribble_on=2)
    return con, folder, inbox, notice


def _read_page(con, stamp, who="Hermes", contested=False, note="A typed letter page with a heading and short paragraphs."):
    ik.render(con, stamp, who=who)
    ik.look(con, stamp, who=who, page_type="native_text", marks=["signature_ink"] if contested else ["none"], contested=contested, note=note)


def test_a_new_document_is_taken_in_eyes_first_and_joins_the_record(case):
    con, folder, inbox, notice = case
    lead = wb.add_note(con, kind="lead", title="The boiler service log", body="The quartermaster's marmalade ledger may show the skipped boiler check.",
                       who="Andy", next_move="Get the service log")
    wanted = ev.add_evidence(con, title="The boiler service log", body="The boiler service log for the building, with the annual check.", who="Andy")
    doc = ik.add_document(con, notice, who="Hermes", source="emailed by the manager")["doc_id"]
    assert [d["doc_id"] for d in ik.tray(con)["waiting"]] == [doc]
    with pytest.raises(ArepoError, match="same file"):
        ik.add_document(con, notice, who="Hermes")

    started = ik.start(con, doc, who="Hermes")
    assert started["container_line"].startswith("CONTAINER: Boiler notice.pdf | PDF document") and started["pages"] == 2
    one, two = started["stamps"]
    assert one == "SMP000007" and two == "SMP000008"                      # the next stamps after the record's six pages

    # Eyes first, enforced: no machine text before the look, no look before the picture.
    with pytest.raises(ArepoError, match="Look at SMP000007 first"):
        ik.extract(con, one, who="Hermes")
    with pytest.raises(ArepoError, match="Render SMP000007 first"):
        ik.look(con, one, who="Hermes", page_type="native_text", marks="none", contested=False, note="A letter.")
    pic = ik.render(con, one, who="Hermes")
    assert os.path.exists(pic["on_disk"]) and pic["dpi"] == 200 and pic["file"].startswith("Record/Page pictures/") and pic["file"].split("/")[-1].startswith("SMP000007 page")
    with pytest.raises(ArepoError, match="page type"):
        ik.look(con, one, who="Hermes", page_type="letter", marks="none", contested=False, note="A letter.")
    ik.look(con, one, who="Hermes", page_type="native_text", marks="none", contested="no", note="A typed one-page notice with a heading.")
    row = con.execute("SELECT * FROM page_reviews WHERE intake_doc = ?", (doc,)).fetchone()
    for sql in ("UPDATE page_reviews SET eyes_on_note = 'changed to fit' WHERE review_id = ?", "DELETE FROM page_reviews WHERE review_id = ?",
                "UPDATE page_reviews SET disagreement_note = 'too early' WHERE review_id = ?"):
        with pytest.raises(sqlite3.DatabaseError):
            con.execute(sql, (row["review_id"],))
    with pytest.raises(sqlite3.DatabaseError):            # the database refuses machine text on a look without its note
        con.execute("INSERT INTO page_reviews(review_id, page_id, extract_methods, text_bytes_tess, intake_doc) VALUES ('R999999', ?, 'x', '10', ?)",
                    (row["page_id"], doc))
    con.rollback()

    text = ik.extract(con, one, who="Hermes")
    assert "boiler service log" in text["text"].lower() and text["bank_id"].endswith(".1") and "finding aid" in text["grade"]
    with pytest.raises(ArepoError, match="RE-SCAN TRIPPED"):
        ik.extract(con, one, who="Hermes")
    with pytest.raises(ArepoError, match="RE-SCAN TRIPPED"):
        ik.render(con, one, who="Hermes")
    with pytest.raises(ArepoError, match="on the list"):
        ik.page_done(con, one, who="Hermes", disagreement="none", flags=["defective_service"])
    with pytest.raises(ArepoError, match="empty isn't"):
        ik.page_done(con, one, who="Hermes", disagreement=" ", flags=[])
    assert ik.page_done(con, one, who="Hermes", disagreement="none", flags=[])["pages_left"] == [two]
    assert {h["id"] for h in search(con, "quartermaster marmalade", kinds=["ocr"])} == {text["bank_id"]}

    # A contested mark: read from a close-up before the machine text; a load-bearing one read again by someone else.
    _read_page(con, two, contested=True, note="A short typed page with a handwritten signature over a line.")
    with pytest.raises(ArepoError, match="close-up"):
        ik.extract(con, two, who="Hermes")
    with pytest.raises(ArepoError, match="close-up of the mark first"):
        ik.read_mark(con, two, who="Hermes", reading="a signature")
    crop = ik.render(con, two, who="Hermes", box=[0.05, 0.55, 0.6, 0.75])
    assert crop["dpi"] == 400 and "close-up" in crop["how"]
    assert ik.read_mark(con, two, who="Hermes", reading="An ink signature", load_bearing=True)["mark_status"] == "awaiting a second read"
    with pytest.raises(ArepoError, match="finish|isn't complete"):
        ik.finish(con, doc, who="Hermes")
    ik.extract(con, two, who="Hermes")
    with pytest.raises(ArepoError, match="someone other than Hermes"):
        ik.read_mark(con, two, who="Hermes", reading="An ink signature", independent=True)
    ik.page_done(con, two, who="Hermes", disagreement="The text layer has no signature; the page shows one.", flags=[])
    with pytest.raises(ArepoError, match="MARK CHECK: 1 contested"):
        ik.finish(con, doc, who="Hermes")
    with pytest.raises(ArepoError, match="nothing is recorded as his without his yes") as e:      # his reading: his yes first
        ik.read_mark(con, two, who="Andy", reading="an ink signature.", independent=True)
    assert f'arepo mark-read {two} --independent --reading "an ink signature." --who "Andy"' in str(e.value)
    assert ik.read_mark(con, two, who="Andy", reading="an ink signature.", independent=True, ticked=True)["mark_status"] == "resolved"

    done = ik.finish(con, doc, who="Hermes")
    assert done["lines"][-1].startswith("INTAKE COMPLETE: Boiler notice.pdf — 2 pages, 2 eyes-on, 2 extracted, ORDER CHECK 0, MARK CHECK 0")
    assert {m["open_item"] for m in done["bears_on"]["matches"]} >= {lead, wanted}
    assert con.execute("SELECT status FROM documents WHERE doc_id = ?", (doc,)).fetchone()[0] == "in record"
    page = record.open_page(con, one)
    assert page["words_banked_in"]["grade"] == "machine-read" and page["looks"][0]["eyes_on_note"].startswith("A typed one-page notice")
    text, blocking, s = run_check(con)
    assert blocking == 0 and "ORDER CHECK 0" in text and s["intakes_in_progress"] == 0, text
    # The close-up after the page was read is allowed, and still says the page was gone back to.
    assert ik.render(con, two, who="Hermes", box=[0.1, 0.6, 0.5, 0.7])["re_scan_tripped"].startswith("RE-SCAN TRIPPED")


def test_the_check_catches_a_look_changed_or_text_read_first(case):
    con, folder, inbox, notice = case
    doc = ik.add_document(con, notice, who="Hermes")["doc_id"]
    one, two = ik.start(con, doc, who="Hermes")["stamps"]
    _read_page(con, one)
    ik.extract(con, one, who="Hermes")
    assert run_check(con)[1] == 0
    con.execute("DROP TRIGGER intake_look_kept")
    con.execute("UPDATE page_reviews SET eyes_on_note = 'A note written after reading the text.' WHERE intake_doc = ?", (doc,))
    con.execute("DROP TRIGGER intake_eyes_first_insert")
    con.execute("INSERT INTO page_reviews(review_id, page_id, text_bytes_tess) SELECT 'R888888', page_id, '120' FROM pages WHERE stamp = ?", (two,))
    con.commit()
    text, blocking, _ = run_check(con)
    assert "the look isn't as written" in text and "ORDER CHECK: 1 looks" in text and blocking >= 2


def test_extensions_lie_and_pictures_are_read_too(case, tmp_path):
    con, folder, inbox, notice = case
    scan = _scan(notice, 1, os.path.join(inbox, "phone photo.png"), dpi=110)
    doc = ik.add_document(con, scan, who="Hermes")["doc_id"]
    st = ik.start(con, doc, who="Hermes")
    assert st["container"] == "image" and st["pages"] == 1
    pic = ik.render(con, st["stamps"][0], who="Hermes")
    assert "read at 2x" in pic["how"]
    ik.look(con, st["stamps"][0], who="Hermes", page_type="scan", marks="none", contested=False, note="A photographed typed notice.")
    assert "boiler" in ik.extract(con, st["stamps"][0], who="Hermes")["text"].lower()

    fake = os.path.join(inbox, "Production part 9.pdf")             # a .pdf that's really a zip of page pictures
    with zipfile.ZipFile(fake, "w") as z:
        z.write(_scan(notice, 1, tmp_path / "p1.png"), "page-001.png")
        z.write(_scan(notice, 2, tmp_path / "p2.png"), "page-002.png")
    d2 = ik.add_document(con, fake, who="Hermes")["doc_id"]
    st2 = ik.start(con, d2, who="Hermes")
    assert st2["container"] == "zip of images" and st2["pages"] == 2 and "Zip archive" in st2["container_line"]

    office = os.path.join(inbox, "letter.docx")
    with zipfile.ZipFile(office, "w") as z:
        z.writestr("word/document.xml", "<w:document/>")
    d3 = ik.add_document(con, office, who="Hermes")["doc_id"]
    with pytest.raises(ArepoError, match="Office file"):
        ik.start(con, d3, who="Hermes")
    assert con.execute("SELECT count(*) FROM pages WHERE doc_id = ?", (d3,)).fetchone()[0] == 0      # nothing was started

    moved = os.path.join(inbox, "changed.pdf")
    _pdf(moved, [["One version."]])
    d4 = ik.add_document(con, moved, who="Hermes")["doc_id"]
    _pdf(moved, [["Another version, saved over it."]])
    with pytest.raises(ArepoError, match="isn't the one that arrived"):
        ik.start(con, d4, who="Hermes")


def test_a_migrated_database_takes_in_documents_too(lanes_db, tmp_path):
    from conftest import make_old_db
    from arepo.db import migrate
    old = make_old_db(lanes_db, str(tmp_path / "case" / "v3.db"), "3")
    migrate(old, who="test")
    con = connect(old)
    pdf = _pdf(tmp_path / "case" / "letter.pdf", [["A short letter about the boiler."]])
    doc = ik.add_document(con, pdf, who="Hermes")["doc_id"]
    stamp = ik.start(con, doc, who="Hermes")["stamps"][0]
    _read_page(con, stamp)
    ik.extract(con, stamp, who="Hermes")
    ik.page_done(con, stamp, who="Hermes", disagreement="none")
    assert ik.finish(con, doc, who="Hermes")["lines"][-1].startswith("INTAKE COMPLETE")
    assert run_check(con)[1] == 0


def test_the_plug_shows_the_page_and_holds_the_order(case):
    from arepo.plug import build_server
    con, folder, inbox, notice = case
    db = con.execute("PRAGMA database_list").fetchone()[2]
    con.close()
    srv = build_server(db)
    assert "Intake is silent" in srv.instructions and "render_page" in srv.instructions
    doc = _call(srv, "add_document", file_path="Inbox/new/Boiler notice.pdf", filed_by="Hermes")[0]["result"]["doc_id"]
    assert _call(srv, "intake_tray")[0]["result"]["waiting"][0]["doc_id"] == doc
    stamps = _call(srv, "intake_start", doc_id=doc, filed_by="Hermes")[0]["result"]["stamps"]
    assert "Look at" in _call(srv, "extract_page", stamp=stamps[0], filed_by="Hermes")[0]["error"]
    info, content = _call(srv, "render_page", stamp=stamps[0], filed_by="Hermes")
    assert [c.type for c in content] == ["text", "image"] and "text" not in info["result"]
    _call(srv, "record_look", stamp=stamps[0], page_type="native_text", marks=["none"], contested=False,
          note="A typed notice with a heading.", filed_by="Hermes")
    out = _call(srv, "extract_page", stamp=stamps[0], filed_by="Hermes")[0]["result"]
    assert "boiler" in out["text"].lower()
    assert _call(srv, "page_done", stamp=stamps[0], disagreement="none", filed_by="Hermes")[0]["result"]["pages_left"] == [stamps[1]]
    st = _call(srv, "intake_status", doc_id=doc)[0]["result"]
    assert st["pages"][1]["step"] == "not rendered" and st["lines"]["order"] == "ORDER CHECK: 0 rows with text before eyes"
    assert "isn't in the case folder" in _call(srv, "add_document", file_path="/etc/hostname", filed_by="Hermes")[0]["error"]


def test_two_readings_that_differ_are_resolved_by_a_third_source_and_the_loser_withdrawn(case, capsys):
    from arepo.cli import main
    con, folder, inbox, notice = case
    doc = ik.add_document(con, notice, who="Hermes")["doc_id"]
    one, two = ik.start(con, doc, who="Hermes")["stamps"]
    for stamp in (one, two):
        _read_page(con, stamp, contested=(stamp == two))
    ik.render(con, two, who="Hermes", box=[0.05, 0.55, 0.6, 0.75])
    ik.read_mark(con, two, who="Hermes", reading="served by mail", load_bearing=True)
    db = con.execute("PRAGMA database_list").fetchone()[2]
    main(["mark-read", "--db", db, two, "--reading", "served by hand", "--who", "Andy", "--independent"])
    assert "UNRESOLVED" in capsys.readouterr().out
    for stamp in (one, two):
        ik.extract(con, stamp, who="Hermes")
        ik.page_done(con, stamp, who="Hermes", disagreement="none")
    with pytest.raises(ArepoError, match="MARK CHECK: 1"):
        ik.finish(con, doc, who="Hermes")
    how = "the same initials on the proof of service, compared by overlap 0.97"
    with pytest.raises(ArepoError, match="nothing is recorded as his without his yes") as e:
        ik.resolve_mark(con, two, who="Hermes", keep="independent", how=how)
    assert f'arepo mark-resolve {two} --keep independent --how "{how}" --who "Andy"' in str(e.value)
    assert con.execute("SELECT mark_status FROM page_reviews WHERE intake_doc = ? ORDER BY review_id DESC LIMIT 1",
                       (doc,)).fetchone()[0].startswith("UNRESOLVED")                                  # nothing changed
    main(["mark-resolve", "--db", db, two, "--keep", "independent", "--how", how, "--who", "Andy"])
    r = con.execute("SELECT * FROM page_reviews WHERE intake_doc = ? ORDER BY review_id DESC LIMIT 1", (doc,)).fetchone()
    assert r["mark_read_primary"] == "WITHDRAWN: served by mail" and r["mark_read_independent"] == "served by hand"
    assert r["mark_status"].startswith("resolved by a third source")
    ik.finish(con, doc, who="Hermes")
    main(["tray", "--db", db])
    assert "The tray is empty" in capsys.readouterr().out
    assert run_check(con)[1] == 0
    con.execute("DROP TRIGGER intake_look_kept")
    con.execute("UPDATE page_reviews SET mark_read_independent = 'served by post' WHERE review_id = ?", (r["review_id"],))
    con.commit()
    assert "its independent reading of the mark isn't as read" in run_check(con)[0]
