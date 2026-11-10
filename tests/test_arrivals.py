"""Stage D: anything that arrives goes into the tray as a PDF, made offline, with its original kept. Made-up data only."""
import email.message
import io
import json
import os
import shutil
import subprocess

import pytest

from arepo.arrivals import arrive, offline
from arepo.check import run_check
from arepo.db import ArepoError, connect, sha256_file

pytestmark = pytest.mark.skipif(not (shutil.which("soffice") or shutil.which("wkhtmltopdf")) or not shutil.which("pdftotext"),
                                reason="needs a program that makes PDFs (LibreOffice or wkhtmltopdf) and Poppler")


def _png() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(buf, "PNG")
    return buf.getvalue()


def _text_of(path):
    return subprocess.run(["pdftotext", path, "-"], capture_output=True).stdout.decode("utf-8", "replace")


def _email(case, html_body=None):
    m = email.message.EmailMessage()
    m["From"] = "Manager <manager@example.com>"
    m["To"] = "Tenant <tenant@example.com>"
    m["Date"] = "Tue, 10 Nov 2026 09:15:00 -0800"
    m["Subject"] = "Boiler inspection – Thursday"
    m.set_content("The inspector comes Thursday at 9.\nPlease leave the cupboard clear — thanks.")
    if html_body:
        m.add_alternative(html_body, subtype="html")
    m.add_attachment(_png(), maintype="image", subtype="png", filename="photo.png")
    m.add_attachment(b"Notes about the boiler.\n", maintype="text", subtype="plain", filename="notes.txt")
    m.add_attachment(b"PK\x03\x04 not really a word file", maintype="application",
                     subtype="vnd.openxmlformats-officedocument.wordprocessingml.document", filename="letter.docx")
    p = case / "Inbox" / "boiler.eml"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(bytes(m))
    return p


def test_an_email_goes_in_as_a_pdf_with_each_attachment_on_its_own(lanes_db):
    db = lanes_db
    case = os.path.dirname(db)
    from pathlib import Path
    eml = _email(Path(case))
    before = sha256_file(str(eml))
    res = arrive(connect(db), "Inbox/boiler.eml", who="Hermes", source="emailed by the manager")
    assert sha256_file(str(eml)) == before                                 # the original is untouched
    assert len(res["in_tray"]) == 3                                          # the email, the photo, the notes
    assert [n["file"] for n in res["not_taken"]] == ["boiler attachment letter.docx"] and "office file" in res["not_taken"][0]["why"]
    con = connect(db)
    docs = {d["doc_id"]: d for d in (dict(r) for r in con.execute("SELECT * FROM documents WHERE status = 'received'"))}
    first = docs[res["in_tray"][0]["doc_id"]]
    assert first["file_name"].endswith(".pdf") and "email 'Boiler inspection – Thursday' from Manager" in first["source_location"]
    words = _text_of(first["file_path"])
    assert "Boiler inspection – Thursday" in words and "Please leave the cupboard clear — thanks." in words
    assert "Made into a PDF for intake by Arepo" in words and "photo.png" in words
    assert any(d["file_name"].endswith("photo.png") for d in docs.values())   # a picture goes in as it is
    log = json.loads(con.execute("SELECT detail_json FROM audit WHERE action = 'arrive'").fetchone()[0])
    assert log["sha256"] == before and len(log["made"]) == 2 and log["not_taken"] == ["boiler attachment letter.docx"]
    from arepo.intake import start
    assert start(con, first["doc_id"], who="Hermes")["pages"] >= 1        # intake can read what was made
    assert run_check(connect(db))[1] == 0


def test_a_page_is_made_offline_and_names_what_it_left_out():
    page, left = offline('<p>Hi</p><img src="https://track.example.com/open.gif?id=9"><script>alert(1)</script>'
                         '<div style="background:url(https://x.example.com/a.png)" onload="go()">x</div>')
    assert left == ["https://track.example.com/open.gif?id=9"]
    assert "track.example.com/open.gif" in page and "<img" not in page and "<script" not in page
    assert "x.example.com" not in page and "onload" not in page


def test_an_html_only_email_is_made_offline(lanes_db):
    from pathlib import Path
    case = Path(os.path.dirname(lanes_db))
    m = email.message.EmailMessage()
    m["From"], m["Subject"] = "Office <o@example.com>", "Rent statement"
    m.set_content('<html><body><p>Your statement is ready.</p><img src="https://track.example.com/px.gif"></body></html>', subtype="html")
    (case / "Inbox").mkdir(exist_ok=True)
    (case / "Inbox" / "rent.eml").write_bytes(bytes(m))
    res = arrive(connect(lanes_db), "Inbox/rent.eml", who="Hermes")
    words = _text_of(os.path.join(str(case), res["made"][0]["file"]))
    assert "Your statement is ready." in words and "picture from the internet not loaded" in words and "1 picture it would have fetched" in words


def test_a_recording_goes_in_as_its_transcript_and_office_files_are_refused(lanes_db):
    from pathlib import Path
    case = Path(os.path.dirname(lanes_db))
    (case / "Inbox").mkdir(exist_ok=True)
    (case / "Inbox" / "call.m4a").write_bytes(b"\x00\x00\x00\x20ftypM4A made up")
    with pytest.raises(ArepoError, match="goes in as its transcript"):
        arrive(connect(lanes_db), "Inbox/call.m4a", who="Hermes")
    (case / "Inbox" / "call.txt").write_text("Speaker 1: The heater is broken.\n", encoding="utf-8")
    with pytest.raises(ArepoError, match="who or what made the transcript"):
        arrive(connect(lanes_db), "Inbox/call.m4a", who="Hermes", transcript="Inbox/call.txt")
    res = arrive(connect(lanes_db), "Inbox/call.m4a", who="Hermes", transcript="Inbox/call.txt", transcribed_by="a speech-to-text program")
    words = _text_of(os.path.join(str(case), res["made"][0]["file"]))
    assert "Transcript of the recording call.m4a" in words and "The recording is the evidence" in words and "The heater is broken." in words
    (case / "Inbox" / "memo.docx").write_bytes(b"PK made up")
    with pytest.raises(ArepoError, match="save it as a PDF"):
        arrive(connect(lanes_db), "Inbox/memo.docx", who="Hermes")


def test_a_portal_read_saved_as_data_and_a_pdf_as_it_is(lanes_db):
    from pathlib import Path
    case = Path(os.path.dirname(lanes_db))
    (case / "Inbox").mkdir(exist_ok=True)
    (case / "Inbox" / "portal read.json").write_text(json.dumps({"events": [{"date": "2026-11-09", "what": "Hearing set"}]}), encoding="utf-8")
    res = arrive(connect(lanes_db), "Inbox/portal read.json", who="Hermes", source="read of the court's portal, 10 Nov 2026")
    words = _text_of(os.path.join(str(case), res["made"][0]["file"]))
    assert '"what": "Hearing set"' in words and "the data file" in words
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(str(case / "Inbox" / "served.pdf"))
    c.drawString(72, 720, "A made-up page.")
    c.save()
    res = arrive(connect(lanes_db), "Inbox/served.pdf", who="Hermes")
    assert res["made"] == [] and len(res["in_tray"]) == 1


def test_a_pdf_that_lost_its_made_lines_is_not_kept(monkeypatch):
    """LibreOffice 7.4 (Debian 12's, the sandbox box's) opened a page as a web page and made a PDF with a blank first page
    and its first lines gone: the lines saying what the PDF was made from and its fingerprint. A PDF is kept only if a
    reader can find those lines in it; otherwise the next program is tried, and with none left nothing is added."""
    import re
    from reportlab.pdfgen import canvas
    from arepo import arrivals
    sha = "ab" * 32
    markup = arrivals._page("t", arrivals._made("the email", "boiler.eml", sha), "<p>The inspector comes Thursday at 9.</p>")
    day = re.search(r"on (\d{4}-\d{2}-\d{2})", markup).group(1)
    full = [f"Made into a PDF for intake by Arepo on {day}", "from the email boiler.eml (fingerprint sha256",
            f"{sha}). The original is kept", "beside this file.", "The inspector comes Thursday at 9."]

    def maker(lines):
        def make(src, work):
            out = os.path.join(work, f"made-{len(lines)}.pdf")
            c = canvas.Canvas(out)
            c.setFont("Helvetica", 9)
            for i, line in enumerate(lines):
                c.drawString(40, 800 - 14 * i, line)
            c.showPage()
            c.save()
            return out
        return make

    monkeypatch.setattr(arrivals, "MAKERS", (("Lossy", maker(full[2:])), ("Whole", maker(full))))
    data, by = arrivals.page_to_pdf(markup, "boiler.eml")
    assert by == "Whole" and data.startswith(b"%PDF")
    monkeypatch.setattr(arrivals, "MAKERS", (("Lossy", maker(full[2:])),))
    with pytest.raises(ArepoError, match="lost the lines saying what it was made from"):
        arrivals.page_to_pdf(markup, "boiler.eml")
    # This computer's own programs keep them.
    monkeypatch.undo()
    data, by = arrivals.page_to_pdf(markup, "boiler.eml")
    assert by in ("LibreOffice", "Chrome", "wkhtmltopdf")
