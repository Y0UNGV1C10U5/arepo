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

MAKERS = ("soffice", "libreoffice", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "wkhtmltopdf")
pytestmark = pytest.mark.skipif(not any(shutil.which(m) for m in MAKERS) or not shutil.which("pdftotext"),
                                reason="needs a program that makes PDFs (LibreOffice, Chrome or wkhtmltopdf) and Poppler")


def _png() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(buf, "PNG")
    return buf.getvalue()


def _text_of(path):
    """The PDF's words with each run of spaces and line breaks made one space: each program wraps lines its own way."""
    return " ".join(subprocess.run(["pdftotext", path, "-"], capture_output=True).stdout.decode("utf-8", "replace").split())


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


@pytest.mark.skipif(not any(shutil.which(n) for n in MAKERS[2:6]), reason="needs Chrome")
def test_chrome_makes_the_pdf_and_no_script_in_the_page_runs(monkeypatch):
    """Chrome 157 makes no PDF at all when scripting is switched off from its command line, so the page carries its own
    rule instead (no script runs, nothing is fetched). This page's script would rewrite its words if it ran."""
    import subprocess as sp
    import tempfile
    from arepo import arrivals
    exe = next(shutil.which(n) for n in MAKERS[2:6] if shutil.which(n))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as w:    # can Chrome print at all here? (in some sandboxes it
        # hangs, and a Chrome left behind can still be writing its profile when the folder is cleared)
        with open(os.path.join(w, "p.html"), "w") as f:
            f.write("<p>x</p>")
        try:
            sp.run([exe, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={w}/prof", f"--print-to-pdf={w}/x.pdf",
                    f"file://{w}/p.html"] + (["--no-sandbox"] if os.geteuid() == 0 else []), capture_output=True, timeout=20)
        except sp.TimeoutExpired:
            pass
        if not os.path.exists(os.path.join(w, "x.pdf")):
            pytest.skip("Chrome can't make a PDF on this computer")
    page = arrivals._page("t", arrivals._made("the saved web page", "p.html", "cd" * 32),
                          '<p id="w">The heater is broken.</p><script>document.getElementById("w").textContent = "SCRIPT RAN"</script>')
    assert arrivals.NOTHING_FETCHED in page
    monkeypatch.setattr(arrivals, "MAKERS", (("Chrome", arrivals._with_chrome),))
    data, by = arrivals.page_to_pdf(page, "p.html")
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(data)
        f.flush()
        words = sp.run(["pdftotext", f.name, "-"], capture_output=True).stdout.decode()
    assert by == "Chrome" and "The heater is broken." in words and "SCRIPT RAN" not in words


def test_an_arrival_goes_into_the_tray_whole_or_not_at_all(lanes_db, monkeypatch):
    """The outside review's C18: an email's documents went into the tray one by one, so a failure part way left some in."""
    from pathlib import Path
    from arepo import arrivals, intake
    from arepo.db import ArepoError, connect
    case = Path(lanes_db).parent
    original = case / "message.txt"
    original.write_text("A fictional original message.")
    monkeypatch.setattr(arrivals, "page_to_pdf", lambda *a: (b"%PDF-1.4 made up", "test converter"))
    real_add = intake.add_document

    def add_then_fail(con, path, **kw):
        res = real_add(con, path, **kw)
        raise RuntimeError("the disk filled up")

    monkeypatch.setattr(arrivals, "add_document", add_then_fail, raising=False)
    monkeypatch.setattr(intake, "add_document", add_then_fail)
    con = connect(lanes_db)
    before = con.execute("SELECT count(*) FROM documents").fetchone()[0]
    with pytest.raises(RuntimeError):
        arrivals.arrive(con, str(original), who="AI")
    assert con.execute("SELECT count(*) FROM documents").fetchone()[0] == before
    assert not con.execute("SELECT 1 FROM audit WHERE action IN ('arrive', 'intake-add')").fetchone()
