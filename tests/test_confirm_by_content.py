"""Confirming documents by content: the held file's words against the record's own text for that document."""
import shutil
import subprocess
import textwrap

import pytest

from arepo import record
from arepo.check import run_check
from arepo.db import connect
from arepo.importers.ocr_bank import import_ocr_bank
from arepo.receive import receive

pytestmark = pytest.mark.skipif(not all(shutil.which(t) for t in ("pdfinfo", "pdftotext", "pdftoppm", "tesseract")),
                                reason="needs Poppler and Tesseract")
canvas_mod = pytest.importorskip("reportlab.pdfgen.canvas")

LEASE = ("This residential lease agreement is made between the landlord and the tenant for the apartment in the building. "
         "The tenant agrees to pay the rent on the first day of each month and to keep the premises clean and in good repair.")
LETTER = ["Dear manager, I am writing about the hot water which has been out since Tuesday morning and still has not been repaired by anyone.",
          "Please arrange for a plumber to attend this week. I can be reached by email at any time. Yours faithfully, the tenant of the apartment."]
NOTICE = ["Notice to perform covenant or quit served on the tenant regarding the dog and the laundry room rules of the building, page one.",
          "The tenant must comply within three days of service of this notice or surrender possession of the premises, page two of the notice.",
          "Dated and signed by the agent for the owner of the building, with proof of service attached on the third page of this notice."]
OTHER = ["Weather gardens bicycles music recipes travelling mountains oceans galaxies telescopes painting sculpture violins harbours lanterns",
         "Volcanoes orchards penguins carnivals libraries submarines meteors waterfalls glaciers windmills parrots castles tapestries bridges",
         "Hedgehogs observatories gondolas rainforests chandeliers lighthouses marathons mosaics fireworks dunes canyons archipelagos pavilions"]


def make_pdf(path, pages):
    from reportlab.lib.pagesizes import letter
    c = canvas_mod.Canvas(str(path), pagesize=letter)
    for text in pages:
        t = c.beginText(72, 720)
        t.setFont("Helvetica", 12)
        for line in textwrap.wrap(text, 70):
            t.textLine(line)
        c.drawText(t)
        c.showPage()
    c.save()


def make_scanned_pdf(path, pages, tmp):
    """A PDF that is only pictures of pages, with no text layer, like a scan."""
    from reportlab.lib.pagesizes import letter
    src = tmp / "text_version.pdf"
    make_pdf(src, pages)
    c = canvas_mod.Canvas(str(path), pagesize=letter)
    for i in range(1, len(pages) + 1):
        prefix = tmp / f"page{i}"
        subprocess.run(["pdftoppm", "-r", "150", "-png", "-f", str(i), "-l", str(i), "-singlefile", str(src), str(prefix)], check=True)
        c.drawImage(str(prefix) + ".png", 0, 0, width=letter[0], height=letter[1])
        c.showPage()
    c.save()


def bank_md(files):
    out = ["# OCR TEXT BANK — TEST", "Finding aid only.", ""]
    for name, pages in files.items():
        out += [f"## FILE: {name} ({len(pages)} pages)", ""]
        for i, t in enumerate(pages, start=1):
            out += [f"### {name} — PAGE {i} ({len(t)}B)", "```", t, "```", ""]
    return "\n".join(out)


@pytest.fixture
def located(sample_db, tmp_path):
    """The made-up case with an OCR bank, and a case folder whose files the record finds by name only."""
    db, _ = sample_db
    bank = tmp_path / "OCR_TEXT_BANK_TEST.md"
    bank.write_text(bank_md({"lease.pdf": [LEASE], "letter_one.pdf": LETTER, "notice.pdf": NOTICE}), encoding="utf-8")
    import_ocr_bank(db, str(bank))
    case, dl, work = tmp_path / "case", tmp_path / "dl", tmp_path / "work"
    for d in (case, dl, work):
        d.mkdir()
    make_pdf(case / "Lease.pdf", [LEASE])                       # a text PDF with the same words
    make_scanned_pdf(case / "letter one.pdf", LETTER, work)      # a scan with the same words: has to be machine-read
    make_pdf(case / "Notice.pdf", OTHER)                         # same name, different document
    receive(db, str(dl), str(case), batch="LOCATE", keep_in="Inbox/LOCATE", who="test")
    assert {r["file_name"] for r in record.to_confirm(connect(db))} == {"lease.pdf", "letter_one.pdf", "notice.pdf"}
    return db


def test_a_dry_run_changes_nothing(located):
    from arepo.confirm import confirm_by_content
    results = confirm_by_content(located, who="test", apply=False)
    assert {r["file_name"]: r["matches"] for r in results} == {"lease.pdf": True, "letter_one.pdf": True, "notice.pdf": False}
    assert len(record.to_confirm(connect(located))) == 3


def test_clear_matches_are_confirmed_and_the_rest_left_for_a_person(located):
    from arepo.confirm import confirm_by_content
    results = {r["file_name"]: r for r in confirm_by_content(located, who="test")}
    assert results["letter_one.pdf"]["evidence"]["file_read_by"] == "machine-read"
    assert "read differently" in results["notice.pdf"]["reason"]
    con = connect(located)
    assert [r["file_name"] for r in record.to_confirm(con)] == ["notice.pdf"]
    hows = dict(con.execute("SELECT file_name, held_how FROM documents WHERE file_name IN ('lease.pdf', 'letter_one.pdf')").fetchall())
    assert set(hows.values()) == {"confirmed by content"}
    action, detail = con.execute("SELECT action, detail_json FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
    assert action == "confirm-by-content" and "notice.pdf" not in detail and "left_for_a_person" in detail
    text, blocking, _ = run_check(con)
    assert blocking == 0 and "(1 file to confirm)" in text.splitlines()[-1]


def test_a_misleading_text_layer_gets_a_second_look(sample_db, tmp_path):
    """A scanned page whose hidden text layer says something else: the first reading fails, the second (as a picture) matches."""
    from reportlab.lib.pagesizes import letter
    from arepo.confirm import confirm_by_content
    db, _ = sample_db
    bank = tmp_path / "OCR_TEXT_BANK_TEST.md"
    bank.write_text(bank_md({"lease.pdf": [LEASE]}), encoding="utf-8")
    import_ocr_bank(db, str(bank))
    case, dl, work = tmp_path / "case", tmp_path / "dl", tmp_path / "work"
    for d in (case, dl, work):
        d.mkdir()
    make_scanned_pdf(work / "scan.pdf", [LEASE], work)
    subprocess.run(["pdftoppm", "-r", "150", "-png", "-singlefile", str(work / "scan.pdf"), str(work / "img")], check=True)
    c = canvas_mod.Canvas(str(case / "Lease.pdf"), pagesize=letter)
    c.drawImage(str(work / "img.png"), 0, 0, width=letter[0], height=letter[1])
    t = c.beginText(72, 100)
    t.setTextRenderMode(3)                                   # invisible text, like a bad scanner's text layer
    for line in textwrap.wrap(OTHER[0], 70):
        t.textLine(line)
    c.drawText(t)
    c.showPage()
    c.save()
    receive(db, str(dl), str(case), batch="L", keep_in="Inbox/L", who="test")
    [r] = confirm_by_content(db, who="test", apply=False)
    assert r["matches"] and "read a second time" in r["reason"] and r["evidence"]["read_a_second_time"] == [1]


def test_a_different_page_count_is_never_a_match(located, tmp_path):
    from arepo.confirm import confirm_by_content
    con = connect(located)
    held = con.execute("SELECT held_at FROM documents WHERE file_name = 'lease.pdf'").fetchone()[0]
    make_pdf(held, [LEASE, LEASE])
    con.execute("UPDATE documents SET held_sha256 = NULL WHERE file_name = 'lease.pdf'")
    con.commit()
    results = {r["file_name"]: r for r in confirm_by_content(located, who="test", apply=False)}
    assert not results["lease.pdf"]["matches"] and "2 pages" in results["lease.pdf"]["reason"]


def test_sign_offs_carry_over_only_to_the_very_same_file(sample_db, tmp_path):
    """The rebuild: a person's sign-off in the old database reaches the new one only where the new one is waiting on a
    file with exactly the same fingerprint. Made-up records."""
    import shutil
    from arepo.confirm import carry_signoffs
    from arepo.db import connect
    from arepo.record import confirm_held
    db, _ = sample_db
    con = connect(db)
    docs = [r[0] for r in con.execute("SELECT doc_id FROM documents ORDER BY doc_id LIMIT 3")]
    for i, d in enumerate(docs):
        con.execute("UPDATE documents SET held_at = ?, held_sha256 = ?, held_how = 'name, not yet confirmed' WHERE doc_id = ?",
                    (f"file{i}.pdf", f"{i:064x}", d))
    con.commit()
    con.close()
    old = str(tmp_path / "old.db")
    shutil.copy(db, old)
    oc = connect(old)
    confirm_held(oc, docs[:2], who="Andy", note="He knows these.")
    oc.execute("UPDATE documents SET held_sha256 = ? WHERE doc_id = ?", ("e" * 64, docs[0]))   # later changes there don't matter:
    oc.commit()                                                                                # the sign-off names its file
    oc.close()
    con = connect(db)
    con.execute("UPDATE documents SET held_sha256 = ? WHERE doc_id = ?", ("f" * 64, docs[1]))  # here, the second file differs
    con.commit()
    con.close()
    r = carry_signoffs(db, old, person="Andy")
    assert [c["new_docs"] for c in r["carried"]] == [[docs[0]]] and [c["old_doc"] for c in r["left_for_the_person"]] == [docs[1]]
    con = connect(db)
    how = dict(con.execute("SELECT doc_id, held_how FROM documents WHERE doc_id IN (?,?,?)", docs).fetchall())
    assert how == {docs[0]: "confirmed by a person", docs[1]: "name, not yet confirmed", docs[2]: "name, not yet confirmed"}
    last = con.execute("SELECT actor, detail_json FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
    assert last[0] == "Andy (carried over from old.db)" and "He knows these." in last[1] and "log entry" in last[1]
