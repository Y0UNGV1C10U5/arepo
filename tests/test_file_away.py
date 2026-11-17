"""Filing away (R109): once intake has read a document, it leaves the case folder's Inbox for Filed/<kind>/ under a clear
name, moved never copied, its fingerprint checked at the new place, and the record's 'where it sits now' changed with a
log entry in one go. Made-up records and documents only."""
import asyncio
import json
import os
import shutil

import pytest

from arepo import intake as ik
from arepo.check import run_check
from arepo.db import ArepoError, connect, sha256_file

pytestmark = pytest.mark.skipif(not all(shutil.which(t) for t in ik.TOOLS), reason="needs Poppler and Tesseract")


def _pdf(path, lines=("A MADE-UP NOTICE", "The hearing is moved to a later date.", "Nothing here is real.")):
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
    os.makedirs(os.path.dirname(path), exist_ok=True)
    c = canvas.Canvas(str(path), pagesize=letter)
    y = 700
    for line in lines:
        c.setFont("Helvetica", 14)
        c.drawString(72, y, line)
        y -= 26
    c.showPage()
    c.save()
    return str(path)


def _take_in(con, doc_id, who="Hermes", **done):
    """Every step of intake for a document, page by page, eyes first; then intake_done (with done's arguments)."""
    stamps = ik.start(con, doc_id, who=who)["stamps"]
    for s in stamps:
        ik.render(con, s, who=who)
        ik.look(con, s, who=who, page_type="native_text", marks=["none"], contested=False, note="A typed page with a heading.")
        ik.extract(con, s, who=who)
        ik.page_done(con, s, who=who, disagreement="none", flags=[])
    return ik.finish(con, doc_id, who=who, **done)


def _log(con):
    return con.execute("SELECT seq, action, object_id, detail_json FROM audit ORDER BY seq DESC LIMIT 1").fetchone()


def _call(server, tool, **args):
    res = asyncio.run(server.call_tool(tool, args))
    return json.loads(res.content[0].text)


@pytest.fixture
def case(lanes_db):
    """A made-up case with one PDF that arrived in the Inbox under a useless name, put in the tray as it is."""
    from arepo.arrivals import arrive
    folder = os.path.dirname(lanes_db)
    _pdf(os.path.join(folder, "Inbox", "unnamed.pdf"))
    con = connect(lanes_db)
    doc = arrive(con, "Inbox/unnamed.pdf", who="Hermes", source="emailed by the court")["in_tray"][0]["doc_id"]
    return con, folder, doc


def test_a_document_taken_in_is_filed_out_of_the_inbox_under_a_clear_name(case):
    from arepo.filing import file_away
    con, folder, doc = case
    _take_in(con, doc)
    old = os.path.join(folder, "Inbox", "unnamed.pdf")
    sha = sha256_file(old)
    before = dict(con.execute("SELECT * FROM documents WHERE doc_id = ?", (doc,)).fetchone())
    res = file_away(con, doc, kind="court", title="Notice of hearing: 3 Nov / room 5 — moved!", date="2026-11-03", who="Hermes")
    want = f"Filed/Court/2026-11-03 Notice of hearing 3 Nov room 5 moved ({doc}).pdf"
    assert res["to"] == want and res["from"] == "Inbox/unnamed.pdf" and res["sha256"] == sha
    new = os.path.join(folder, *want.split("/"))
    assert not os.path.exists(old) and sha256_file(new) == sha                # moved, never copied, the very same file
    after = con.execute("SELECT * FROM documents WHERE doc_id = ?", (doc,)).fetchone()
    assert after["held_at"] == new and after["held_sha256"] == sha
    for frozen in ("file_name", "file_path", "sha256", "added_at", "source_location"):
        assert after[frozen] == before[frozen], frozen                     # what went into the record never changes
    seq, action, obj, detail = _log(con)
    d = json.loads(detail)
    assert action == "file-away" and obj == doc
    assert d["from"] == "Inbox/unnamed.pdf" and d["to"] == want and d["sha256"] == sha
    assert set(d) <= {"from", "to", "sha256", "kind", "companions", "prints", "prints_sha256", "left", "moved_by"}     # no document words
    assert d["moved_by"] in ("renameat2", "link")                           # how it was moved, never what it says
    text, blocking, _ = run_check(con)
    assert blocking == 0, text


def test_the_name_is_plain_and_the_date_is_the_day_it_was_added_unless_given(case):
    from arepo.filing import file_away
    con, folder, doc = case
    _take_in(con, doc)
    added = con.execute("SELECT added_at FROM documents WHERE doc_id = ?", (doc,)).fetchone()[0][:10]
    title = "Order after hearing on the motion to compel further responses, with the clerk's notes & a proof of service"
    res = file_away(con, doc, kind="other", title=title, who="Hermes")
    name = res["to"].split("/")[-1]
    assert res["to"].startswith(f"Filed/Other/{added} Order after hearing") and name.endswith(f" ({doc}).pdf")
    plain = name[len(added) + 1:-len(f" ({doc}).pdf")]
    assert len(plain) <= 80 and not plain.endswith(" ") and "clerk's" in plain and "&" not in plain
    assert run_check(con)[1] == 0


def test_it_refuses_and_moves_nothing(case, tmp_path):
    from arepo.filing import file_away
    con, folder, doc = case
    old = os.path.join(folder, "Inbox", "unnamed.pdf")
    n = con.execute("SELECT count(*) FROM audit").fetchone()[0]

    def refused(match, **kw):
        args = dict(kind="court", title="Notice of hearing", date="2026-11-03", who="Hermes")
        args.update(kw)
        with pytest.raises(ArepoError, match=match):
            file_away(con, args.pop("doc", doc), **args)
        assert con.execute("SELECT count(*) FROM audit").fetchone()[0] == n
        assert not os.path.exists(os.path.join(folder, "Filed", "Court", f"2026-11-03 Notice of hearing ({doc}).pdf"))

    refused("isn't taken in")                                              # still in the tray
    ik.start(con, doc, who="Hermes")
    n = con.execute("SELECT count(*) FROM audit").fetchone()[0]
    refused("isn't taken in")                                              # started, not finished
    _take_in_rest(con, doc)
    n = con.execute("SELECT count(*) FROM audit").fetchone()[0]
    refused("There's no document", doc="DOC9999")
    refused("kind is one of", kind="letters to the editor")
    refused("plain title", title="!!! ///")
    refused("YYYY-MM-DD", date="3 Nov 2026")
    refused("YYYY-MM-DD", date="2026-02-30")
    target = os.path.join(folder, "Filed", "Court", f"2026-11-03 Notice of hearing ({doc}).pdf")
    os.makedirs(os.path.dirname(target))
    with open(target, "wb") as f:
        f.write(b"something already here")
    with pytest.raises(ArepoError, match="already a file"):
        file_away(con, doc, kind="court", title="Notice of hearing", date="2026-11-03", who="Hermes")
    with open(target, "rb") as f:
        assert f.read() == b"something already here"                     # never written over
    assert os.path.exists(old)
    os.remove(target)                                                      # (the test's own stand-in, out of the way again)
    good = open(old, "rb").read()
    with open(old, "ab") as f:
        f.write(b"\n% changed")
    refused("fingerprint", kind="evidence")                                # the file has changed since it was taken in
    with open(old, "wb") as f:
        f.write(good)
    os.rename(old, old + ".away")
    refused("isn't there", kind="evidence")                                # the file isn't where the record says
    os.rename(old + ".away", old)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    shutil.rmtree(os.path.join(folder, "Filed"))
    os.symlink(outside, os.path.join(folder, "Filed"))
    refused("outside the case folder", kind="evidence")                    # a link on the way leads out of the case folder
    assert os.listdir(outside) == []
    os.remove(os.path.join(folder, "Filed"))
    assert os.path.exists(old) and run_check(con)[1] == 0


def _take_in_rest(con, doc_id, who="Hermes"):
    for s in [r[0] for r in con.execute("SELECT stamp FROM pages WHERE doc_id = ? ORDER BY page_num", (doc_id,))]:
        ik.render(con, s, who=who)
        ik.look(con, s, who=who, page_type="native_text", marks=["none"], contested=False, note="A typed page with a heading.")
        ik.extract(con, s, who=who)
        ik.page_done(con, s, who=who, disagreement="none", flags=[])
    return ik.finish(con, doc_id, who=who)


def test_only_a_file_in_the_inbox_is_filed_away(lanes_db):
    from arepo.filing import file_away
    folder = os.path.dirname(lanes_db)
    paper = _pdf(os.path.join(folder, "Correspondence", "kept here.pdf"))
    con = connect(lanes_db)
    doc = ik.add_document(con, paper, who="Hermes")["doc_id"]
    _take_in(con, doc)
    with pytest.raises(ArepoError, match="isn't in the Inbox"):
        file_away(con, doc, kind="letters", title="A letter", who="Hermes")
    assert os.path.exists(paper) and run_check(con)[1] == 0


def test_if_the_record_cant_be_written_the_file_goes_back(case, monkeypatch):
    from arepo import filing
    con, folder, doc = case
    _take_in(con, doc)
    old = os.path.join(folder, "Inbox", "unnamed.pdf")
    held = con.execute("SELECT held_at FROM documents WHERE doc_id = ?", (doc,)).fetchone()[0]

    def broken(*a, **k):
        raise RuntimeError("the disk filled up")

    monkeypatch.setattr(filing, "vouch", broken)
    with pytest.raises(RuntimeError):
        filing.file_away(con, doc, kind="court", title="Notice of hearing", date="2026-11-03", who="Hermes")
    assert os.path.exists(old) and os.listdir(os.path.join(folder, "Filed", "Court")) == []
    assert con.execute("SELECT held_at FROM documents WHERE doc_id = ?", (doc,)).fetchone()[0] == held
    assert not con.execute("SELECT 1 FROM audit WHERE action = 'file-away'").fetchone()
    assert run_check(con)[1] == 0


def test_the_command_line_and_the_plug_file_away(case, capsys):
    from arepo.cli import main
    from arepo.plug import build_server
    con, folder, doc = case
    _take_in(con, doc)
    db = con.execute("PRAGMA database_list").fetchone()[2]
    assert main(["file-away", doc, "--kind", "court", "--title", "Notice of hearing", "--date", "2026-11-03", "--who", "Andy",
                 "--db", db]) == 0
    out = capsys.readouterr().out
    assert f"Filed/Court/2026-11-03 Notice of hearing ({doc}).pdf" in out
    other = _pdf(os.path.join(folder, "Inbox", "scan0001.pdf"), lines=("ANOTHER MADE-UP PAGE", "A receipt for nothing at all."))
    doc2 = ik.add_document(con, other, who="Hermes")["doc_id"]
    _take_in(con, doc2)
    con.close()
    srv = build_server(db)
    res = _call(srv, "file_away", doc_id=doc2, kind="evidence", title="Receipt", date="2026-10-01", filed_by="Hermes")
    assert res["result"]["to"] == f"Filed/Evidence/2026-10-01 Receipt ({doc2}).pdf"
    con = connect(db)
    doc3 = ik.add_document(con, _pdf(os.path.join(folder, "Inbox", "later.pdf"), lines=("A THIRD MADE-UP PAGE",)), who="Hermes")["doc_id"]
    con.close()
    assert "isn't taken in" in _call(srv, "file_away", doc_id=doc3, kind="other", title="Later", filed_by="Hermes")["error"]
    assert run_check(connect(db))[1] == 0


# ------------------------------------------------------------------------------------------- what goes with it
MAKERS = ("soffice", "libreoffice", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "wkhtmltopdf")
needs_a_maker = pytest.mark.skipif(not any(shutil.which(m) for m in MAKERS),
                                   reason="needs a program that makes PDFs (LibreOffice, Chrome or wkhtmltopdf)")


def _email(folder, subject="Boiler inspection"):
    import email.message
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(buf, "PNG")
    m = email.message.EmailMessage()
    m["From"], m["To"] = "Manager <manager@example.com>", "Tenant <tenant@example.com>"
    m["Date"], m["Subject"] = "Tue, 10 Nov 2026 09:15:00 -0800", subject
    m.set_content("The inspector comes Thursday at 9. Nothing here is real.")
    m.add_attachment(buf.getvalue(), maintype="image", subtype="png", filename="photo.png")
    m.add_attachment(b"Notes about the boiler.\n", maintype="text", subtype="plain", filename="notes.txt")
    m.add_attachment(b"PK\x03\x04 not really a word file", maintype="application",
                     subtype="vnd.openxmlformats-officedocument.wordprocessingml.document", filename="letter.docx")
    p = os.path.join(folder, "Inbox", "boiler.eml")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(bytes(m))
    return p


def _files_in(folder):
    return sorted(os.path.relpath(os.path.join(d, f), folder).replace(os.sep, "/") for d, _, fs in os.walk(folder) for f in fs)


@needs_a_maker
def test_an_email_is_filed_with_its_original_and_the_attachments_left_beside_it(lanes_db):
    from arepo.arrivals import arrive
    from arepo.filing import file_away
    folder = os.path.dirname(lanes_db)
    eml = _email(folder)
    con = connect(lanes_db)
    res = arrive(con, "Inbox/boiler.eml", who="Hermes", source="emailed by the manager")
    mail, photo, notes = [d["doc_id"] for d in res["in_tray"]]
    arrivals = os.path.dirname(res["made"][0]["file"])                     # Inbox/<day> arrivals
    log = json.loads(con.execute("SELECT detail_json FROM audit WHERE action = 'arrive'").fetchone()[0])
    # A new arrival's log says which file each PDF was made from, with its fingerprint.
    assert [m["from_file"] for m in log["made"]] == ["Inbox/boiler.eml", f"{arrivals}/boiler attachment notes.txt"]
    assert log["made"][0]["from_sha256"] == sha256_file(eml)
    for d in (mail, photo, notes):
        _take_in(con, d)

    r = file_away(con, mail, kind="letters", title="Email about the boiler inspection", date="2026-11-10", who="Hermes")
    stem = f"Filed/Letters and email/2026-11-10 Email about the boiler inspection ({mail})"
    assert r["to"] == stem + ".pdf"
    assert [(c["from"], c["to"]) for c in r["companions"]] == [
        ("Inbox/boiler.eml", stem + ".eml"),                                                   # the original it was made from
        (f"{arrivals}/boiler attachment letter.docx", stem + " attachment letter.docx")]     # an attachment intake can't read
    d = json.loads(_log(con)[3])
    assert [c["sha256"] for c in d["companions"]] == [sha256_file(os.path.join(folder, *c["to"].split("/"))) for c in r["companions"]]
    assert run_check(con)[1] == 0

    assert file_away(con, photo, kind="evidence", title="Photo of the cupboard", date="2026-11-10", who="Hermes")["companions"] == []
    r = file_away(con, notes, kind="letters", title="Notes about the boiler", date="2026-11-10", who="Hermes")
    assert [(c["from"], c["to"]) for c in r["companions"]] == [
        (f"{arrivals}/boiler attachment notes.txt", f"Filed/Letters and email/2026-11-10 Notes about the boiler ({notes}).txt")]
    assert _files_in(os.path.join(folder, "Inbox")) == []                 # the Inbox holds only what's waiting: nothing
    text, blocking, _ = run_check(con)
    assert blocking == 0, text


@needs_a_maker
def test_a_file_made_into_a_pdf_goes_with_it_and_a_changed_or_blocked_one_stops_the_move(lanes_db):
    from arepo.arrivals import arrive
    from arepo.filing import file_away
    folder = os.path.dirname(lanes_db)
    os.makedirs(os.path.join(folder, "Inbox"))
    with open(os.path.join(folder, "Inbox", "portal read.json"), "w", encoding="utf-8") as f:
        json.dump({"events": [{"date": "2026-11-09", "what": "Hearing set"}]}, f)
    con = connect(lanes_db)
    res = arrive(con, "Inbox/portal read.json", who="Hermes", source="read of the court's portal")
    doc = res["in_tray"][0]["doc_id"]
    made = res["made"][0]["file"]
    _take_in(con, doc)
    n = con.execute("SELECT count(*) FROM audit").fetchone()[0]
    original = os.path.join(folder, "Inbox", "portal read.json")
    with open(original, "a", encoding="utf-8") as f:
        f.write(" ")
    with pytest.raises(ArepoError, match="portal read.json.*changed"):
        file_away(con, doc, kind="court", title="Portal read", date="2026-11-09", who="Hermes")
    assert os.path.exists(os.path.join(folder, *made.split("/"))) and con.execute("SELECT count(*) FROM audit").fetchone()[0] == n
    with open(original, "rb+") as f:
        f.truncate(os.path.getsize(original) - 1)
    stem = os.path.join(folder, "Filed", "Court", f"2026-11-09 Portal read ({doc})")
    os.makedirs(os.path.dirname(stem))
    with open(stem + ".json", "w") as f:
        f.write("in the way")
    with pytest.raises(ArepoError, match="already a file"):
        file_away(con, doc, kind="court", title="Portal read", date="2026-11-09", who="Hermes")
    assert os.path.exists(os.path.join(folder, *made.split("/"))) and os.path.exists(original)    # neither moved
    os.remove(stem + ".json")
    r = file_away(con, doc, kind="court", title="Portal read", date="2026-11-09", who="Hermes")
    assert [(c["from"], c["to"]) for c in r["companions"]] == [("Inbox/portal read.json", f"Filed/Court/2026-11-09 Portal read ({doc}).json")]
    assert run_check(con)[1] == 0


def test_a_recording_goes_with_its_transcript(lanes_db, monkeypatch):
    from arepo import arrivals
    from arepo.filing import file_away
    folder = os.path.dirname(lanes_db)
    os.makedirs(os.path.join(folder, "Inbox"))
    with open(os.path.join(folder, "Inbox", "call.m4a"), "wb") as f:
        f.write(b"\x00\x00\x00\x20ftypM4A made up")
    with open(os.path.join(folder, "Inbox", "call.txt"), "w", encoding="utf-8") as f:
        f.write("Speaker 1: Nothing here is real.\n")
    page = _pdf(os.path.join(str(folder), "..", "made.pdf"), lines=("TRANSCRIPT OF A MADE-UP CALL", "Speaker 1: Nothing here is real."))
    monkeypatch.setattr(arrivals, "page_to_pdf", lambda *a: (open(page, "rb").read(), "test converter"))
    con = connect(lanes_db)
    res = arrivals.arrive(con, "Inbox/call.m4a", who="Hermes", transcript="Inbox/call.txt", transcribed_by="a made-up program")
    doc = res["in_tray"][0]["doc_id"]
    _take_in(con, doc)
    r = file_away(con, doc, kind="evidence", title="Call with the office", date="2026-11-01", who="Hermes")
    stem = f"Filed/Evidence/2026-11-01 Call with the office ({doc})"
    assert [(c["from"], c["to"]) for c in r["companions"]] == [("Inbox/call.m4a", stem + ".m4a"), ("Inbox/call.txt", stem + " transcript.txt")]
    assert _files_in(os.path.join(folder, "Inbox")) == [] and run_check(con)[1] == 0


# ------------------------------------------------------------------------------- filed at intake (Andy's steer)
def test_intake_done_files_the_document_in_the_same_step(case):
    con, folder, doc = case
    done = _take_in(con, doc, kind="court", title="Order after hearing", date="2026-11-04")
    to = f"Filed/Court/2026-11-04 Order after hearing ({doc}).pdf"
    assert any(line.startswith("INTAKE COMPLETE: unnamed.pdf") for line in done["lines"])
    assert done["filed"]["to"] == to and done["filing"] == f"FILED: Inbox/unnamed.pdf → {to}"
    assert done["lines"][-1].startswith("INTAKE COMPLETE")                 # the module's last check line, as before
    assert not os.path.exists(os.path.join(folder, "Inbox", "unnamed.pdf")) and os.path.exists(os.path.join(folder, *to.split("/")))
    actions = [r[0] for r in con.execute("SELECT action FROM audit ORDER BY seq DESC LIMIT 2")]
    assert actions == ["file-away", "intake-complete"]
    assert con.execute("SELECT status FROM intakes WHERE doc_id = ?", (doc,)).fetchone()[0] == "complete"
    assert run_check(con)[1] == 0


def test_if_it_cant_be_filed_intake_still_completes_and_says_why(case, lanes_db):
    con, folder, doc = case
    blocker = os.path.join(folder, "Filed", "Court", f"2026-11-04 Order after hearing ({doc}).pdf")
    os.makedirs(os.path.dirname(blocker))
    with open(blocker, "wb") as f:
        f.write(b"in the way")
    done = _take_in(con, doc, kind="court", title="Order after hearing", date="2026-11-04")
    assert done["filed"] is None and "already a file" in done["not_filed"] and "stays in the Inbox" in done["not_filed"]
    assert done["filing"].startswith("NOT FILED: ") and done["lines"][-1].startswith("INTAKE COMPLETE")
    assert con.execute("SELECT status FROM intakes WHERE doc_id = ?", (doc,)).fetchone()[0] == "complete"
    assert con.execute("SELECT status FROM documents WHERE doc_id = ?", (doc,)).fetchone()[0] == "in record"
    assert os.path.exists(os.path.join(folder, "Inbox", "unnamed.pdf")) and open(blocker, "rb").read() == b"in the way"
    assert run_check(con)[1] == 0
    other = _pdf(os.path.join(folder, "Inbox", "scan0002.pdf"), lines=("A SECOND MADE-UP PAGE",))
    doc2 = ik.add_document(con, other, who="Hermes")["doc_id"]
    done = _take_in(con, doc2)                                             # no kind or title: taken in, left in the Inbox
    assert done["filed"] is None and "file_away" in done["not_filed"] and os.path.exists(other)
    doc3 = ik.add_document(con, _pdf(os.path.join(folder, "Inbox", "scan0003.pdf"), lines=("A THIRD MADE-UP PAGE",)), who="Hermes")["doc_id"]
    done = _take_in(con, doc3, kind="letter to the editor", title="x")
    assert done["filed"] is None and "kind is one of" in done["not_filed"]
    assert run_check(con)[1] == 0


def test_the_plug_and_the_command_line_file_at_intake(case, capsys):
    import asyncio as _asyncio
    from arepo.cli import main
    from arepo.plug import build_server
    con, folder, doc = case
    db = con.execute("PRAGMA database_list").fetchone()[2]
    other = _pdf(os.path.join(folder, "Inbox", "scan0004.pdf"), lines=("ANOTHER MADE-UP PAGE",))
    doc2 = ik.add_document(con, other, who="Hermes")["doc_id"]
    for d in (doc, doc2):
        stamps = ik.start(con, d, who="Hermes")["stamps"]
        for s in stamps:
            ik.render(con, s, who="Hermes")
            ik.look(con, s, who="Hermes", page_type="native_text", marks=["none"], contested=False, note="A typed page.")
            ik.extract(con, s, who="Hermes")
            ik.page_done(con, s, who="Hermes", disagreement="none", flags=[])
    con.close()
    srv = build_server(db)
    assert "file_away" in srv.instructions and "kind" in srv.instructions
    schema = {t.name: t.input_schema for t in _asyncio.run(srv.list_tools())}["intake_done"]
    assert {"doc_id", "filed_by", "kind", "title"} <= set(schema["required"]) and "date" in schema["properties"]
    res = _call(srv, "intake_done", doc_id=doc, kind="court", title="Minute order", date="2026-11-05", filed_by="Hermes")
    assert res["result"]["filed"]["to"] == f"Filed/Court/2026-11-05 Minute order ({doc}).pdf"
    assert main(["intake-done", doc2, "--kind", "evidence", "--title", "Receipt", "--date", "2026-10-02", "--who", "Hermes", "--db", db]) == 0
    out = capsys.readouterr().out
    assert f"FILED: Inbox/scan0004.pdf → Filed/Evidence/2026-10-02 Receipt ({doc2}).pdf" in out
    assert run_check(connect(db))[1] == 0


# ------------------------------------------------------------------------- filed again when it's corrected
def _recording(lanes_db, monkeypatch):
    """A made-up recording and its transcript, put in the tray as one document; returns (con, folder, doc)."""
    from arepo import arrivals
    folder = os.path.dirname(lanes_db)
    os.makedirs(os.path.join(folder, "Inbox"), exist_ok=True)
    with open(os.path.join(folder, "Inbox", "call.m4a"), "wb") as f:
        f.write(b"\x00\x00\x00\x20ftypM4A made up")
    with open(os.path.join(folder, "Inbox", "call.txt"), "w", encoding="utf-8") as f:
        f.write("Speaker 1: Nothing here is real.\n")
    page = _pdf(os.path.join(str(folder), "..", "made.pdf"), lines=("TRANSCRIPT OF A MADE-UP CALL", "Speaker 1: Nothing here is real."))
    monkeypatch.setattr(arrivals, "page_to_pdf", lambda *a: (open(page, "rb").read(), "test converter"))
    con = connect(lanes_db)
    res = arrivals.arrive(con, "Inbox/call.m4a", who="Hermes", transcript="Inbox/call.txt", transcribed_by="a made-up program")
    return con, folder, res["in_tray"][0]["doc_id"]


def test_a_filed_document_is_filed_again_when_its_kind_title_or_date_is_corrected(lanes_db, monkeypatch):
    from arepo.filing import file_away
    con, folder, doc = _recording(lanes_db, monkeypatch)
    _take_in(con, doc, kind="evidence", title="Call with the office", date="2026-11-01")
    one = f"Filed/Evidence/2026-11-01 Call with the office ({doc})"
    two = f"Filed/Letters and email/2026-11-02 Call with the landlord's office ({doc})"
    r = file_away(con, doc, kind="letters", title="Call with the landlord’s office", date="2026-11-02", who="Hermes")
    assert (r["from"], r["to"]) == (one + ".pdf", two + ".pdf")
    assert [(c["from"], c["to"]) for c in r["companions"]] == [(one + ".m4a", two + ".m4a"), (one + " transcript.txt", two + " transcript.txt")]
    assert _files_in(os.path.join(folder, "Filed", "Evidence")) == []
    held = con.execute("SELECT held_at FROM documents WHERE doc_id = ?", (doc,)).fetchone()[0]
    assert held == os.path.join(folder, *(two + ".pdf").split("/"))
    seq, action, obj, detail = _log(con)
    assert action == "file-away" and json.loads(detail)["from"] == one + ".pdf"
    assert run_check(con)[1] == 0
    three = f"Filed/Letters and email/2026-11-03 Call with the landlord's office ({doc})"
    r = file_away(con, doc, kind="letters", title="Call with the landlord's office", date="2026-11-03", who="Hermes")   # renamed in place
    assert r["to"] == three + ".pdf" and [c["to"] for c in r["companions"]] == [three + ".m4a", three + " transcript.txt"]
    n = con.execute("SELECT count(*) FROM audit").fetchone()[0]
    with pytest.raises(ArepoError, match="already filed as"):
        file_away(con, doc, kind="letters", title="Call with the landlord's office", date="2026-11-03", who="Hermes")
    t = os.path.join(folder, *(three + " transcript.txt").split("/"))
    with open(t, "a", encoding="utf-8") as f:
        f.write("added later\n")
    with pytest.raises(ArepoError, match="transcript.txt.*changed"):        # the same checks for what goes with it
        file_away(con, doc, kind="other", title="Call", who="Hermes")
    assert con.execute("SELECT count(*) FROM audit").fetchone()[0] == n and os.path.exists(os.path.join(folder, *(three + ".pdf").split("/")))
    with open(t, "rb+") as f:
        f.truncate(os.path.getsize(t) - len("added later\n"))
    main = os.path.join(folder, *(three + ".pdf").split("/"))
    with open(main, "ab") as f:
        f.write(b"\n% changed")
    with pytest.raises(ArepoError, match="fingerprint"):
        file_away(con, doc, kind="other", title="Call", who="Hermes")
    with open(main, "rb+") as f:
        f.truncate(os.path.getsize(main) - len(b"\n% changed"))
    assert con.execute("SELECT count(*) FROM audit").fetchone()[0] == n
    text, blocking, _ = run_check(con)
    assert blocking == 0, text


# ------------------------------------------------------------------------------------- what's left in the Inbox
def test_inbox_left_lists_what_is_waiting_by_document_and_what_the_record_does_not_know(case, tmp_path, capsys):
    from arepo.cli import main
    from arepo.filing import file_away, inbox_left
    from arepo.plug import build_server
    from arepo.receive import receive
    con, folder, doc = case
    db = con.execute("PRAGMA database_list").fetchone()[2]
    _take_in(con, doc)                                                     # taken in, not filed: still in the Inbox
    waiting = ik.add_document(con, _pdf(os.path.join(folder, "Inbox", "scan0005.pdf"), lines=("A WAITING PAGE",)), who="Hermes")["doc_id"]
    going = ik.add_document(con, _pdf(os.path.join(folder, "Inbox", "scan0006.pdf"), lines=("A PAGE BEING READ",)), who="Hermes")["doc_id"]
    ik.start(con, going, who="Hermes")
    gone = ik.add_document(con, _pdf(os.path.join(folder, "Inbox", "scan0007.pdf"), lines=("A FILED PAGE",)), who="Hermes")["doc_id"]
    _take_in(con, gone, kind="other", title="Filed page", date="2026-11-01")
    with open(os.path.join(folder, "Inbox", "stray note.pdf"), "wb") as f:
        f.write(b"%PDF made up, never put in the tray")
    os.makedirs(os.path.join(folder, "Inbox", "sub"))
    with open(os.path.join(folder, "Inbox", "sub", "odd.txt"), "w") as f:
        f.write("made up")
    delivery = tmp_path / "a delivery"
    delivery.mkdir()
    _pdf(str(delivery / "kept copy.pdf"), lines=("A PAGE FROM A MADE-UP BACKUP",))
    con.close()
    receive(db, str(delivery), folder, batch="MADE-UP BACKUP", keep_in="Inbox/MADE-UP BACKUP", who="test")
    con = connect(db)
    in_delivery = con.execute("SELECT doc_id FROM documents WHERE held_at LIKE ?", ("%MADE-UP BACKUP%",)).fetchone()[0]

    res = inbox_left(con)
    rows = {(r.get("doc_id") or r.get("file") or r.get("folder")): r for r in res["items"]}
    assert rows[doc] == {"what": "document", "doc_id": doc, "file": "Inbox/unnamed.pdf", "intake": "done"}
    assert rows[waiting]["intake"] == "not started" and rows[going]["intake"] == "in progress"
    assert rows["Inbox/stray note.pdf"]["what"] == rows["Inbox/sub/odd.txt"]["what"] == "not in the record"
    assert rows["Inbox/MADE-UP BACKUP"] == {"what": "delivery folder, left alone", "folder": "Inbox/MADE-UP BACKUP",
                                            "batch": "MADE-UP BACKUP",
                                            "files": len(_files_in(os.path.join(folder, "Inbox", "MADE-UP BACKUP")))}   # the copy and its manifest
    assert gone not in rows and in_delivery not in rows and len(res["items"]) == 6
    assert res["counts"] == {"documents": 3, "taken_in_not_filed": 1, "not_in_the_record": 2, "delivery_folders": 1}
    assert "Nothing here is real" not in json.dumps(res) and "A WAITING PAGE" not in json.dumps(res)   # names only

    _take_in(con, in_delivery)
    with pytest.raises(ArepoError, match="delivery"):                      # a delivery folder Andy keeps there stays whole
        file_away(con, in_delivery, kind="other", title="Backup page", who="Hermes")
    assert os.path.exists(os.path.join(folder, "Inbox", "MADE-UP BACKUP", "kept copy.pdf"))
    assert main(["inbox-left", "--db", db]) == 0
    out = capsys.readouterr().out
    assert f"{doc}  Inbox/unnamed.pdf" in out and "Inbox/stray note.pdf" in out and "Inbox/MADE-UP BACKUP" in out
    con.close()
    got = _call(build_server(db), "inbox_left")["result"]
    assert {r.get("doc_id") for r in got["items"]} >= {doc, waiting, going}
    assert run_check(connect(db))[1] == 0


def test_a_file_moved_by_hand_is_found_by_its_fingerprint_and_only_reported(case):
    from arepo.filing import inbox_left
    con, folder, doc = case
    _take_in(con, doc)
    os.makedirs(os.path.join(folder, "Filed", "Other"))
    os.rename(os.path.join(folder, "Inbox", "unnamed.pdf"), os.path.join(folder, "Filed", "Other", "moved by hand.pdf"))
    n = con.execute("SELECT count(*) FROM audit").fetchone()[0]
    held = con.execute("SELECT held_at FROM documents WHERE doc_id = ?", (doc,)).fetchone()[0]
    text, blocking, summ = run_check(con)
    assert blocking >= 1 and "the same file (by fingerprint) is at Filed/Other/moved by hand.pdf" in text
    assert summ["missing_found_elsewhere"] == 1
    row = [r for r in inbox_left(con)["items"] if r.get("doc_id") == doc][0]
    assert row["missing"] is True and row["same_file_at"] == ["Filed/Other/moved by hand.pdf"]
    assert con.execute("SELECT held_at FROM documents WHERE doc_id = ?", (doc,)).fetchone()[0] == held      # report only
    assert con.execute("SELECT count(*) FROM audit").fetchone()[0] == n


# ------------------------------------------------------------- the record check covers every file filed with a document (R114)
def _filed_recording(lanes_db, monkeypatch):
    from arepo.filing import file_away
    con, folder, doc = _recording(lanes_db, monkeypatch)
    _take_in(con, doc)
    r = file_away(con, doc, kind="evidence", title="Call with the office", date="2026-11-01", who="Hermes")
    return con, folder, doc


def _damage(path, how):
    if how == "deleted":
        os.remove(path)
    else:
        with open(path, "ab") as f:
            f.write(b" changed after filing")


@pytest.mark.parametrize("how", ["deleted", "changed"])
def test_the_check_goes_red_when_a_filed_transcript_text_is_deleted_or_changed(lanes_db, monkeypatch, how):
    con, folder, _ = _filed_recording(lanes_db, monkeypatch)
    assert run_check(con)[1] == 0
    path = [p for p in _files_in(os.path.join(folder, "Filed")) if p.endswith(" transcript.txt")]
    assert len(path) == 1
    _damage(os.path.join(folder, "Filed", path[0]), how)
    text, blocking, summ = run_check(con)
    assert blocking >= 1 and path[0].rsplit("/", 1)[-1] in text, text


@needs_a_maker
@pytest.mark.parametrize("how", ["deleted", "changed"])
def test_the_check_goes_red_when_a_filed_skipped_attachment_is_deleted_or_changed(lanes_db, how):
    from arepo.arrivals import arrive
    from arepo.filing import file_away
    folder = os.path.dirname(lanes_db)
    _email(folder)
    con = connect(lanes_db)
    mail, photo, notes = [d["doc_id"] for d in arrive(con, "Inbox/boiler.eml", who="Hermes", source="emailed by the manager")["in_tray"]]
    _take_in(con, mail)
    file_away(con, mail, kind="letters", title="Email about the boiler", date="2026-11-10", who="Hermes")
    assert run_check(con)[1] == 0
    path = [p for p in _files_in(os.path.join(folder, "Filed")) if p.endswith(" attachment letter.docx")]
    assert len(path) == 1
    _damage(os.path.join(folder, "Filed", path[0]), how)
    text, blocking, summ = run_check(con)
    assert blocking >= 1 and path[0].rsplit("/", 1)[-1] in text, text


def test_a_refiled_documents_companions_are_checked_at_their_newest_place_only(lanes_db, monkeypatch):
    from arepo.filing import file_away
    con, folder, doc = _filed_recording(lanes_db, monkeypatch)
    file_away(con, doc, kind="letters", title="Call with the landlord", date="2026-11-02", who="Hermes")
    text, blocking, summ = run_check(con)
    assert blocking == 0, text
    path = [p for p in _files_in(os.path.join(folder, "Filed")) if p.endswith(" transcript.txt")]
    os.remove(os.path.join(folder, "Filed", path[0]))
    text, blocking, summ = run_check(con)
    assert blocking == 1 and summ["filed_companions_missing_or_changed"] == 1, text


# ------------------------------------------------------------- a delivery folder stays whole, companions too (R114)
def _recording_with_transcript_in_a_delivery(lanes_db, monkeypatch, tmp_path):
    from arepo import arrivals
    from arepo.receive import receive
    folder = os.path.dirname(lanes_db)
    os.makedirs(os.path.join(folder, "Inbox"), exist_ok=True)
    delivery = tmp_path / "a delivery"
    delivery.mkdir()
    (delivery / "call.txt").write_text("Speaker 1: Nothing here is real.\n", encoding="utf-8")
    receive(lanes_db, str(delivery), folder, batch="MADE-UP BACKUP", keep_in="Inbox/MADE-UP BACKUP", who="test")
    with open(os.path.join(folder, "Inbox", "call.m4a"), "wb") as f:
        f.write(b"\x00\x00\x00\x20ftypM4A made up")
    page = _pdf(os.path.join(str(folder), "..", "made.pdf"), lines=("TRANSCRIPT OF A MADE-UP CALL", "Speaker 1: Nothing here is real."))
    monkeypatch.setattr(arrivals, "page_to_pdf", lambda *a: (open(page, "rb").read(), "test converter"))
    con = connect(lanes_db)
    res = arrivals.arrive(con, "Inbox/call.m4a", who="Hermes", transcript="Inbox/MADE-UP BACKUP/call.txt", transcribed_by="a made-up program")
    return con, folder, res["in_tray"][0]["doc_id"]


def test_a_transcript_inside_a_delivery_folder_stays_there_when_the_recording_is_filed(lanes_db, monkeypatch, tmp_path):
    from arepo.filing import file_away
    con, folder, doc = _recording_with_transcript_in_a_delivery(lanes_db, monkeypatch, tmp_path)
    inside = os.path.join(folder, "Inbox", "MADE-UP BACKUP", "call.txt")
    before = sha256_file(inside)
    assert json.loads(con.execute("SELECT detail_json FROM audit WHERE action = 'arrive'").fetchone()[0])["transcript"]["file"] == "Inbox/MADE-UP BACKUP/call.txt"
    _take_in(con, doc)
    r = file_away(con, doc, kind="evidence", title="Call with the office", date="2026-11-01", who="Hermes")
    stem = f"Filed/Evidence/2026-11-01 Call with the office ({doc})"
    assert os.path.isfile(inside) and sha256_file(inside) == before                      # the delivery folder is still whole
    assert [(c["from"], c["to"]) for c in r["companions"]] == [("Inbox/call.m4a", stem + ".m4a")]
    assert r["left_in_delivery"] == ["Inbox/MADE-UP BACKUP/call.txt"]
    assert "Inbox/MADE-UP BACKUP/call.txt" in r["message"] and "stay whole until Andy says" in r["message"]
    assert [c["from"] for c in json.loads(_log(con)[3])["companions"]] == ["Inbox/call.m4a"]
    assert _files_in(os.path.join(folder, "Filed", "Evidence")) == [f"{stem[len('Filed/Evidence/'):]}.m4a", f"{stem[len('Filed/Evidence/'):]}.pdf"]
    text, blocking, _ = run_check(con)
    assert blocking == 0, text
    os.remove(inside)                                                                    # the file left in place is still checked there
    assert run_check(con)[1] >= 1


@needs_a_maker
def test_an_email_original_and_attachments_inside_a_delivery_folder_stay_there_too(lanes_db, tmp_path):
    from arepo.arrivals import arrive
    from arepo.filing import file_away
    from arepo.receive import receive
    folder = os.path.dirname(lanes_db)
    eml = _email(folder)
    delivery = tmp_path / "a delivery"
    delivery.mkdir()
    shutil.move(eml, str(delivery / "boiler.eml"))
    receive(lanes_db, str(delivery), folder, batch="MADE-UP BACKUP", keep_in="Inbox/MADE-UP BACKUP", who="test")
    con = connect(lanes_db)
    res = arrive(con, "Inbox/MADE-UP BACKUP/boiler.eml", who="Hermes", source="emailed by the manager")
    mail = res["in_tray"][0]["doc_id"]
    _take_in(con, mail)
    r = file_away(con, mail, kind="letters", title="Email about the boiler", date="2026-11-10", who="Hermes")
    assert os.path.isfile(os.path.join(folder, "Inbox", "MADE-UP BACKUP", "boiler.eml"))
    assert r["left_in_delivery"] == ["Inbox/MADE-UP BACKUP/boiler.eml"]
    assert [c["from"] for c in r["companions"]] == [c["from"] for c in r["companions"] if "MADE-UP BACKUP" not in c["from"]]
    text, blocking, _ = run_check(con)
    assert blocking == 0, text


# --------------------------------------------- a name used before, and the same file again (R115; Claude's review, point 6)
@needs_a_maker
def test_the_same_email_arriving_again_is_recorded_as_a_copy_and_nothing_is_made(lanes_db):
    """The very same email delivered twice (the same bytes, under any name) would become a second copy of the same
    documents. The second makes nothing and adds nothing; it is written down once as a copy of the first (R116: it used to
    be refused with nothing written, which left the file in the Inbox as work that wasn't there)."""
    from arepo.arrivals import arrive
    folder = os.path.dirname(lanes_db)
    eml = _email(folder)
    con = connect(lanes_db)
    first = [d["doc_id"] for d in arrive(con, "Inbox/boiler.eml", who="Hermes", source="emailed by the manager")["in_tray"]]
    shutil.copyfile(eml, os.path.join(folder, "Inbox", "boiler again.eml"))
    before = _files_in(folder)
    docs = con.execute("SELECT count(*) FROM documents").fetchone()[0]
    logs = con.execute("SELECT count(*) FROM audit WHERE action = 'arrive'").fetchone()[0]
    res = arrive(con, "Inbox/boiler again.eml", who="Hermes", source="emailed again")
    assert res["in_tray"] == [] and res["made"] == [] and res["not_taken"] == []
    assert res["copy_of"] == {"docs": first, "original": "Inbox/boiler.eml"} and "nothing was added" in res["message"] and first[0] in res["message"]
    assert _files_in(folder) == before and con.execute("SELECT count(*) FROM documents").fetchone()[0] == docs
    assert con.execute("SELECT count(*) FROM audit WHERE action = 'arrive'").fetchone()[0] == logs + 1       # written down, once
    last = json.loads(con.execute("SELECT detail_json FROM audit WHERE action = 'arrive' ORDER BY seq DESC LIMIT 1").fetchone()[0])
    assert last["original"] == "Inbox/boiler again.eml" and last["same_as"] == "Inbox/boiler.eml" and last["copy_of"] == first and last["in_tray"] == []
    assert arrive(con, "Inbox/boiler again.eml", who="Hermes", source="emailed again") == res                 # asking again adds nothing
    assert con.execute("SELECT count(*) FROM audit WHERE action = 'arrive'").fetchone()[0] == logs + 1


@needs_a_maker
def test_a_new_email_under_a_name_used_before_goes_in_and_is_filed_with_nothing_left_behind(lanes_db):
    """Filing away empties the Inbox, so a later file can land under a name an earlier one had. The record keeps each
    document's first place for good, so what is made from the new one takes a name no document has had."""
    from arepo.arrivals import arrive
    from arepo.filing import file_away, inbox_left
    folder = os.path.dirname(lanes_db)
    _email(folder)
    con = connect(lanes_db)
    first = [d["doc_id"] for d in arrive(con, "Inbox/boiler.eml", who="Hermes", source="emailed by the manager")["in_tray"]]
    for n, d in enumerate(first):
        _take_in(con, d)
        file_away(con, d, kind="letters", title=f"First email part {n}", date="2026-11-10", who="Hermes")
    assert _files_in(os.path.join(folder, "Inbox")) == []
    _email(folder, subject="Boiler inspection, the follow-up")              # a different email, the same file name
    res = arrive(con, "Inbox/boiler.eml", who="Hermes", source="emailed by the manager")
    again = [d["doc_id"] for d in res["in_tray"]]
    # the photo attached is the very picture the first email carried, so it is refused by its fingerprint and kept beside the
    # email; the email and its notes are new documents
    assert len(again) == 2 and sorted(n["file"] for n in res["not_taken"]) == ["boiler attachment letter.docx", "boiler attachment photo (2).png"]
    paths = [r[0] for r in con.execute("SELECT file_path FROM documents")]
    assert len(paths) == len(set(paths))
    for n, d in enumerate(again):
        _take_in(con, d)
        file_away(con, d, kind="letters", title=f"Second email part {n}", date="2026-11-10", who="Hermes")
    assert [r for r in inbox_left(con)["items"]] == []
    text, blocking, _ = run_check(con)
    assert blocking == 0, text


def test_a_different_pdf_under_a_name_used_before_is_refused_in_plain_words(case):
    """A PDF stays where it arrived, so a different one under the earlier one's name can't take that first place: a
    plain refusal that says what to do, never a database error."""
    from arepo.arrivals import arrive
    from arepo.filing import file_away
    con, folder, doc = case
    _take_in(con, doc)
    file_away(con, doc, kind="court", title="Notice of hearing", date="2026-11-03", who="Hermes")
    docs = con.execute("SELECT count(*) FROM documents").fetchone()[0]
    _pdf(os.path.join(folder, "Inbox", "unnamed.pdf"), lines=("A DIFFERENT MADE-UP NOTICE", "Nothing here is real either."))
    res = None
    try:
        res = arrive(con, "Inbox/unnamed.pdf", who="Hermes", source="emailed by the court")
    except ArepoError as e:
        why = str(e)
    else:
        assert res["in_tray"] == [] and len(res["not_taken"]) == 1
        why = res["not_taken"][0]["why"]
    assert doc in why and "rename" in why.lower() and "Nothing was added" in why
    assert con.execute("SELECT count(*) FROM documents").fetchone()[0] == docs and not con.in_transaction
    assert run_check(con)[1] == 0


# ------------------------------------------------------------- R114 finding 4: never over anything, even in a race
def _bytes(path):
    with open(path, "rb") as f:
        return f.read()


def _record(con):
    return ([tuple(r) for r in con.execute("SELECT doc_id, held_at, held_sha256 FROM documents ORDER BY doc_id")],
            con.execute("SELECT count(*) FROM audit").fetchone()[0])


def _appear_after_the_check(monkeypatch, filing, where, content=b"made by another program", on_call=1):
    """Make a different file appear at 'where' right after the n-th existence check of that very place says it isn't there."""
    real, seen = os.path.lexists, [0]

    def lexists(p):
        r = real(p)
        if os.fspath(p) == where:
            seen[0] += 1
            if seen[0] == on_call and not r:
                with open(where, "wb") as f:
                    f.write(content)
        return r

    monkeypatch.setattr(filing.os.path, "lexists", lexists)


def test_a_file_that_appears_at_the_new_place_after_the_check_is_never_written_over(case, monkeypatch):
    from arepo import filing
    con, folder, doc = case
    _take_in(con, doc)
    old = os.path.join(folder, "Inbox", "unnamed.pdf")
    dest = os.path.join(folder, "Filed", "Court", f"2026-11-03 Notice of hearing ({doc}).pdf")
    before, mine = _record(con), _bytes(old)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    _appear_after_the_check(monkeypatch, filing, dest, on_call=2)            # the 2nd look is the mover's own, just before it moves
    with pytest.raises(ArepoError, match="already a file"):
        filing.file_away(con, doc, kind="court", title="Notice of hearing", date="2026-11-03", who="Hermes")
    assert _bytes(dest) == b"made by another program" and _bytes(old) == mine
    assert _record(con) == before and run_check(con)[1] == 0


def test_a_companion_place_taken_after_the_check_puts_the_first_file_back_and_keeps_the_newcomer(lanes_db, monkeypatch):
    from arepo import filing
    con, folder, doc = _recording(lanes_db, monkeypatch)
    _take_in(con, doc)
    pdf, m4a = (os.path.join(folder, "Filed", "Evidence", f"2026-11-01 Call ({doc}){e}") for e in (".pdf", ".m4a"))
    os.makedirs(os.path.dirname(pdf), exist_ok=True)
    held = con.execute("SELECT held_at FROM documents WHERE doc_id = ?", (doc,)).fetchone()[0]
    before = _record(con)
    inbox_before = _files_in(os.path.join(folder, "Inbox"))
    _appear_after_the_check(monkeypatch, filing, m4a, on_call=2)
    with pytest.raises(ArepoError, match="already a file"):
        filing.file_away(con, doc, kind="evidence", title="Call", date="2026-11-01", who="Hermes")
    assert _bytes(m4a) == b"made by another program" and os.path.exists(held) and not os.path.exists(pdf)
    assert _files_in(os.path.join(folder, "Inbox")) == inbox_before
    assert _record(con) == before and run_check(con)[1] == 0


def test_a_file_made_at_the_old_place_while_the_new_one_is_being_checked_is_never_written_over(case, monkeypatch):
    from arepo import filing
    con, folder, doc = case
    _take_in(con, doc)
    old = os.path.join(folder, "Inbox", "unnamed.pdf")
    dest = os.path.join(folder, "Filed", "Court", f"2026-11-03 Notice of hearing ({doc}).pdf")
    real = filing.sha256_file

    def reads_wrong_and_the_old_place_is_taken(p):
        if p == dest:
            with open(old, "wb") as f:
                f.write(b"a newcomer at the old place")
            return "0" * 64
        return real(p)

    monkeypatch.setattr(filing, "sha256_file", reads_wrong_and_the_old_place_is_taken)
    with pytest.raises(ArepoError) as err:
        filing.file_away(con, doc, kind="court", title="Notice of hearing", date="2026-11-03", who="Hermes")
    assert _bytes(old) == b"a newcomer at the old place" and os.path.exists(dest)         # both survive
    assert old in str(err.value) and dest in str(err.value)               # it names both places


def test_the_put_back_never_goes_over_a_file_made_at_the_old_place(case, monkeypatch):
    from arepo import filing
    con, folder, doc = case
    _take_in(con, doc)
    old = os.path.join(folder, "Inbox", "unnamed.pdf")
    dest = os.path.join(folder, "Filed", "Court", f"2026-11-03 Notice of hearing ({doc}).pdf")
    mine = _bytes(old)
    before = _record(con)

    def broken(*a, **k):                                    # the record can't be written, and meanwhile the old place is taken
        with open(old, "wb") as f:
            f.write(b"a newcomer at the old place")
        raise RuntimeError("the disk filled up")

    monkeypatch.setattr(filing, "vouch", broken)
    real = os.path.lexists
    monkeypatch.setattr(filing.os.path, "lexists", lambda p: False if os.fspath(p) == old else real(p))   # the look finds nothing
    with pytest.raises(ArepoError) as err:
        filing.file_away(con, doc, kind="court", title="Notice of hearing", date="2026-11-03", who="Hermes")
    assert _bytes(old) == b"a newcomer at the old place" and _bytes(dest) == mine
    assert old in str(err.value) and dest in str(err.value)
    assert _record(con) == before


def test_without_the_kernels_no_replace_move_the_fallback_still_never_replaces(case, monkeypatch):
    import errno
    from arepo import filing
    con, folder, doc = case
    _take_in(con, doc)

    def no_such_call(src, dest):
        raise OSError(errno.ENOSYS, "not here")

    monkeypatch.setattr(filing, "_renameat2", no_such_call)
    a, b = os.path.join(folder, "a.bin"), os.path.join(folder, "b.bin")
    with open(a, "wb") as f:
        f.write(b"A")
    with open(b, "wb") as f:
        f.write(b"B")
    with pytest.raises(FileExistsError):
        filing._rename_noreplace(a, b)
    assert _bytes(a) == b"A" and _bytes(b) == b"B"
    c = os.path.join(folder, "c.bin")
    filing._rename_noreplace(a, c)
    assert _bytes(c) == b"A" and not os.path.lexists(a)
    res = filing.file_away(con, doc, kind="court", title="Notice of hearing", date="2026-11-03", who="Hermes")   # and a whole filing works
    assert os.path.exists(os.path.join(folder, *res["to"].split("/"))) and run_check(con)[1] == 0


def test_the_kernels_no_replace_move_refuses_an_existing_place(tmp_path):
    from arepo import filing
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_bytes(b"A")
    b.write_bytes(b"B")
    with pytest.raises(FileExistsError):
        filing._rename_noreplace(str(a), str(b))
    assert a.read_bytes() == b"A" and b.read_bytes() == b"B"


# ------------------------------------------- R114 finding 3: a move whose new place can't be read is put back
def _unreadable_at(monkeypatch, filing, where, also=None):
    """Reading the fingerprint of 'where' fails (the disk, a permission), after the file moved there; also() runs just then."""
    real = filing.sha256_file

    def read(p):
        if p == where:
            if also:
                also()
            raise OSError(5, "Input/output error")
        return real(p)

    monkeypatch.setattr(filing, "sha256_file", read)


def test_a_move_whose_new_place_cant_be_read_is_put_back_and_the_record_stays(case, monkeypatch):
    from arepo import filing
    con, folder, doc = case
    _take_in(con, doc)
    old = os.path.join(folder, "Inbox", "unnamed.pdf")
    dest = os.path.join(folder, "Filed", "Court", f"2026-11-03 Notice of hearing ({doc}).pdf")
    before, mine = _record(con), _bytes(old)
    _unreadable_at(monkeypatch, filing, dest)
    with pytest.raises(ArepoError, match="put back") as err:
        filing.file_away(con, doc, kind="court", title="Notice of hearing", date="2026-11-03", who="Hermes")
    assert "couldn't be put back" not in str(err.value) and "Nothing was moved" in str(err.value)
    assert _bytes(old) == mine and not os.path.lexists(dest)
    assert _record(con) == before and run_check(con)[1] == 0


def test_a_companion_that_cant_be_read_at_its_new_place_puts_every_file_back(lanes_db, monkeypatch):
    from arepo import filing
    con, folder, doc = _recording(lanes_db, monkeypatch)
    _take_in(con, doc)
    m4a = os.path.join(folder, "Filed", "Evidence", f"2026-11-01 Call ({doc}).m4a")
    inbox_before = {f: _bytes(os.path.join(folder, f)) for f in _files_in(folder) if f.startswith("Inbox/")}
    before = _record(con)
    _unreadable_at(monkeypatch, filing, m4a)
    with pytest.raises(ArepoError, match="put back"):
        filing.file_away(con, doc, kind="evidence", title="Call", date="2026-11-01", who="Hermes")
    assert {f: _bytes(os.path.join(folder, f)) for f in _files_in(folder) if f.startswith("Inbox/")} == inbox_before
    assert _files_in(os.path.join(folder, "Filed")) == [] and _record(con) == before and run_check(con)[1] == 0


def test_a_file_that_cant_be_read_or_put_back_is_named_with_both_places(case, monkeypatch):
    from arepo import filing
    con, folder, doc = case
    _take_in(con, doc)
    old = os.path.join(folder, "Inbox", "unnamed.pdf")
    dest = os.path.join(folder, "Filed", "Court", f"2026-11-03 Notice of hearing ({doc}).pdf")

    def old_place_taken():
        with open(old, "wb") as f:
            f.write(b"a newcomer at the old place")

    _unreadable_at(monkeypatch, filing, dest, also=old_place_taken)
    with pytest.raises(ArepoError) as err:
        filing.file_away(con, doc, kind="court", title="Notice of hearing", date="2026-11-03", who="Hermes")
    assert old in str(err.value) and dest in str(err.value) and _bytes(old) == b"a newcomer at the old place" and os.path.exists(dest)
    # intake's own report must not say it stays in the Inbox when it doesn't
    from arepo.db import ArepoError as AE
    assert isinstance(err.value, AE) and getattr(err.value, "stuck", None)


def test_intake_says_it_stays_in_the_inbox_only_when_it_does(case, monkeypatch):
    from arepo import filing
    con, folder, doc = case
    old = os.path.join(folder, "Inbox", "unnamed.pdf")
    dest = os.path.join(folder, "Filed", "Court", f"2026-11-04 Order after hearing ({doc}).pdf")
    _unreadable_at(monkeypatch, filing, dest)
    done = _take_in(con, doc, kind="court", title="Order after hearing", date="2026-11-04")
    assert done["filed"] is None and "put back" in done["not_filed"] and "stays in the Inbox" in done["not_filed"] and os.path.exists(old)
    assert run_check(con)[1] == 0
    monkeypatch.undo()
    other = _pdf(os.path.join(folder, "Inbox", "scan0009.pdf"), lines=("A SECOND MADE-UP PAGE",))
    doc2 = ik.add_document(con, other, who="Hermes")["doc_id"]
    dest2 = os.path.join(folder, "Filed", "Court", f"2026-11-04 Second order ({doc2}).pdf")

    def taken():
        with open(other, "wb") as f:
            f.write(b"a newcomer at the old place")

    _unreadable_at(monkeypatch, filing, dest2, also=taken)
    done = _take_in(con, doc2, kind="court", title="Second order", date="2026-11-04")
    assert done["filed"] is None and "stays in the Inbox" not in done["not_filed"] and "move them back by hand" in done["not_filed"]
    assert dest2 in done["not_filed"] and other in done["not_filed"] and os.path.exists(dest2)
    assert con.execute("SELECT status FROM intakes WHERE doc_id = ?", (doc2,)).fetchone()[0] == "complete"


# ------------------------------------------------ R114 finding 2: a kill in the middle leaves a plan to finish or undo from
KILLER = r'''
import os, sys
from arepo import filing
from arepo.db import connect
mode, db, doc = sys.argv[1:4]
if mode == "between":                     # dead after the second file has moved (the document and its first companion)
    real, n = filing._rename_noreplace, [0]
    def mover(s, d):
        real(s, d)
        n[0] += 1
        if n[0] == 2:
            os._exit(9)
    filing._rename_noreplace = mover
elif mode == "before-commit":             # dead with every file moved and the record written but not committed
    real_vouch = filing.vouch
    def vouch(*a, **k):
        real_vouch(*a, **k)
        os._exit(9)
    filing.vouch = vouch
elif mode == "link-kill":                 # the fallback forced on; dead between the link and the removal of the old name
    import errno
    def no_renameat2(s, d):
        raise OSError(errno.ENOSYS, "not here")
    filing._renameat2 = no_renameat2
    real_unlink = os.unlink
    def unlink(p, *a, **k):
        if "/Inbox/" in str(p):
            os._exit(9)
        real_unlink(p, *a, **k)
    os.unlink = unlink
elif mode == "after-commit":              # dead after the commit, before the plan is removed
    filing._drop_plan = lambda p: os._exit(9)
filing.file_away(connect(db), doc, kind="evidence", title="Call with the office", date="2026-11-01", who="Hermes")
os._exit(0)
'''


def _killed(db, doc, mode):
    import subprocess
    import sys
    code_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    r = subprocess.run([sys.executable, "-c", KILLER, mode, db, doc], cwd=code_dir, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 9, (r.returncode, r.stderr[-2000:])


def _plan_file(db):
    return db + ".filing-plan.json"


def _age_plan(db, minutes=20):
    import time
    t = time.time() - minutes * 60
    os.utime(_plan_file(db), (t, t))


def _db_of(con):
    return con.execute("PRAGMA database_list").fetchone()[2]


STEM = "Filed/Evidence/2026-11-01 Call with the office ({doc})"


def _all_filed(con, folder, doc):
    stem = STEM.format(doc=doc)
    assert _files_in(os.path.join(folder, "Inbox")) == []
    assert _files_in(os.path.join(folder, "Filed")) == sorted(f[len("Filed/"):] for f in (stem + ".m4a", stem + ".pdf", stem + " transcript.txt"))
    assert con.execute("SELECT held_at FROM documents WHERE doc_id = ?", (doc,)).fetchone()[0] == os.path.join(folder, *(stem + ".pdf").split("/"))
    assert not os.path.exists(_plan_file(_db_of(con)))
    text, blocking, _ = run_check(con)
    assert blocking == 0, text


@pytest.mark.parametrize("mode", ["between", "before-commit"])
def test_after_a_kill_mid_filing_the_check_is_red_and_the_next_filing_puts_the_files_back_and_finishes(lanes_db, monkeypatch, mode):
    from arepo import filing
    con, folder, doc = _recording(lanes_db, monkeypatch)
    _take_in(con, doc)
    db = _db_of(con)
    before = _record(con)
    inbox_before = {f: _bytes(os.path.join(folder, f)) for f in _files_in(folder) if f.startswith("Inbox/")}
    con.close()
    _killed(db, doc, mode)
    assert os.path.exists(_plan_file(db))
    con = connect(db)
    assert _files_in(os.path.join(folder, "Filed"))                          # files really are moved
    assert _record(con) == before                                            # and the record isn't
    plan = filing.pending_plan(con)
    assert plan["doc_id"] == doc and len(plan["moves"]) >= 2 and all(m["from"].startswith("Inbox/") for m in plan["moves"])
    assert filing.inbox_left(con)["interrupted_filing"]["doc_id"] == doc
    _age_plan(db)
    text, blocking, summ = run_check(con)
    assert blocking >= 1 and "filing was interrupted" in text and doc in text and summ["filing_interrupted"] == 1
    r = filing.file_away(con, doc, kind="evidence", title="Call with the office", date="2026-11-01", who="Hermes")
    assert r["to"] == STEM.format(doc=doc) + ".pdf"
    assert {f: _bytes(os.path.join(folder, "Filed", *f.split("/")[1:])) for f in []} == {}
    _all_filed(con, folder, doc)
    assert "interrupted_filing" not in filing.inbox_left(con) and filing.pending_plan(con) is None
    for f, content in inbox_before.items():                                  # every file is the very same one as before
        stem = STEM.format(doc=doc)
        suffix = {".m4a": ".m4a", ".txt": " transcript.txt", ".pdf": ".pdf"}[os.path.splitext(f)[1]]
        assert _bytes(os.path.join(folder, *(stem + suffix).split("/"))) == content


def test_a_kill_after_the_commit_leaves_only_a_plan_and_the_next_filing_just_clears_it(lanes_db, monkeypatch):
    from arepo import filing
    con, folder, doc = _recording(lanes_db, monkeypatch)
    _take_in(con, doc)
    db = _db_of(con)
    con.close()
    _killed(db, doc, "after-commit")
    con = connect(db)
    assert os.path.exists(_plan_file(db)) and _files_in(os.path.join(folder, "Inbox")) == []
    n = con.execute("SELECT count(*) FROM audit").fetchone()[0]
    with pytest.raises(ArepoError, match="already filed as"):               # nothing to put back: it is filed; the plan is just cleared
        filing.file_away(con, doc, kind="evidence", title="Call with the office", date="2026-11-01", who="Hermes")
    assert con.execute("SELECT count(*) FROM audit").fetchone()[0] == n
    _all_filed(con, folder, doc)


def test_a_file_in_the_way_after_a_kill_stops_the_recovery_and_changes_nothing(lanes_db, monkeypatch):
    from arepo import filing
    con, folder, doc = _recording(lanes_db, monkeypatch)
    _take_in(con, doc)
    db = _db_of(con)
    before = _record(con)
    con.close()
    _killed(db, doc, "between")
    other = os.path.join(folder, "Inbox", "call.m4a")                        # the companion's old place, taken by a different file
    with open(other, "wb") as f:
        f.write(b"a newcomer")
    con = connect(db)
    state = {f: _bytes(os.path.join(folder, f)) for f in _files_in(folder)}
    plan_text = _bytes(_plan_file(db))
    with pytest.raises(ArepoError) as err:
        filing.file_away(con, doc, kind="evidence", title="Call with the office", date="2026-11-01", who="Hermes")
    msg = str(err.value)
    assert other in msg and "Nothing was changed in the record" in msg
    assert {f: _bytes(os.path.join(folder, f)) for f in _files_in(folder)} == state       # no file moved at all
    assert _bytes(_plan_file(db)) == plan_text and _record(con) == before                 # the plan is kept
    _age_plan(db)
    assert filing.pending_plan(con)["doc_id"] == doc and run_check(con)[1] >= 1
    os.remove(other)                                                         # put right by hand: the next filing finishes
    filing.file_away(con, doc, kind="evidence", title="Call with the office", date="2026-11-01", who="Hermes")
    _all_filed(con, folder, doc)


def test_a_half_made_link_after_a_kill_is_tidied_and_an_unreadable_plan_is_refused(lanes_db, monkeypatch):
    from arepo import filing
    con, folder, doc = _recording(lanes_db, monkeypatch)
    _take_in(con, doc)
    db = _db_of(con)
    con.execute("PRAGMA wal_checkpoint")
    before = _record(con)
    plan_path = _plan_file(db)
    with open(plan_path, "w") as f:
        f.write("{ this is not a plan")
    state = {f: _bytes(os.path.join(folder, f)) for f in _files_in(folder)}
    with pytest.raises(ArepoError, match="plan.*(read|understand)"):
        filing.file_away(con, doc, kind="evidence", title="Call with the office", date="2026-11-01", who="Hermes")
    assert {f: _bytes(os.path.join(folder, f)) for f in _files_in(folder)} == state and _record(con) == before
    assert _bytes(plan_path) == b"{ this is not a plan"
    _age_plan(db)
    assert run_check(con)[1] >= 1 and filing.pending_plan(con)["unreadable"]
    os.remove(plan_path)
    # a kill in the middle of the link-then-unlink fallback leaves both names for the one file: recovery removes the new name
    src = os.path.join(folder, "Inbox", "call.m4a")
    dest = os.path.join(folder, "Filed", "Evidence", "x.m4a")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    os.link(src, dest)
    sha = sha256_file(src)
    held = os.path.join(folder, "Filed", "Evidence", f"2026-11-01 Call with the office ({doc}).pdf")
    with open(plan_path, "w") as f:
        json.dump({"doc_id": doc, "main": held, "moves": [[src, dest, sha]]}, f)
    filing.file_away(con, doc, kind="evidence", title="Call with the office", date="2026-11-01", who="Hermes")
    assert not os.path.exists(os.path.join(folder, "Filed", "Evidence", "x.m4a"))
    _all_filed(con, folder, doc)


def test_the_plan_is_beside_the_database_while_files_move_and_gone_after_every_ending(case, monkeypatch):
    from arepo import filing
    con, folder, doc = case
    _take_in(con, doc)
    db = _db_of(con)
    seen = {}
    real = filing._rename_noreplace

    def peek(s, d):
        if os.path.exists(_plan_file(db)) and "plan" not in seen:
            seen["plan"] = json.load(open(_plan_file(db)))
        real(s, d)

    monkeypatch.setattr(filing, "_rename_noreplace", peek)
    dest = os.path.join(folder, "Filed", "Court", f"2026-11-03 Notice of hearing ({doc}).pdf")
    filing.file_away(con, doc, kind="court", title="Notice of hearing", date="2026-11-03", who="Hermes")
    src = os.path.join(folder, "Inbox", "unnamed.pdf")
    assert seen["plan"] == {"doc_id": doc, "main": dest, "moves": [[src, dest, sha256_file(dest)]]}
    assert not os.path.exists(_plan_file(db)) and not os.path.exists(_plan_file(db) + ".tmp")


def test_when_the_record_cant_be_written_the_file_goes_back_and_no_plan_is_left(case, monkeypatch):
    from arepo import filing
    con, folder, doc = case
    _take_in(con, doc)
    db = _db_of(con)
    monkeypatch.setattr(filing, "vouch", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("the disk filled up")))
    with pytest.raises(RuntimeError):
        filing.file_away(con, doc, kind="court", title="Notice of hearing", date="2026-11-03", who="Hermes")
    assert os.path.exists(os.path.join(folder, "Inbox", "unnamed.pdf")) and not os.path.exists(_plan_file(db))
    assert run_check(con)[1] == 0


def test_a_file_that_cant_be_put_back_keeps_the_plan(case, monkeypatch):
    from arepo import filing
    con, folder, doc = case
    _take_in(con, doc)
    db = _db_of(con)
    old = os.path.join(folder, "Inbox", "unnamed.pdf")

    def broken(*a, **k):
        with open(old, "wb") as f:
            f.write(b"a newcomer")
        raise RuntimeError("the disk filled up")

    monkeypatch.setattr(filing, "vouch", broken)
    with pytest.raises(ArepoError, match="put back"):
        filing.file_away(con, doc, kind="court", title="Notice of hearing", date="2026-11-03", who="Hermes")
    assert os.path.exists(_plan_file(db)) and filing.pending_plan(con)["doc_id"] == doc
    _age_plan(db)
    assert run_check(con)[1] >= 1


# ------------------------------------------------------------------------------- R114 design review additions
def test_a_kill_between_the_link_and_the_removal_of_the_old_name_is_undone_by_removing_the_new_name(lanes_db, monkeypatch):
    from arepo import filing
    con, folder, doc = _recording(lanes_db, monkeypatch)
    _take_in(con, doc)
    db = _db_of(con)
    before = _record(con)
    inbox_before = {f: _bytes(os.path.join(folder, f)) for f in _files_in(folder) if f.startswith("Inbox/")}
    con.close()
    _killed(db, doc, "link-kill")
    first = os.path.join(folder, "Inbox", "call.pdf")
    assert any(os.path.exists(os.path.join(folder, f)) for f in inbox_before)                 # old names still there
    assert any(os.path.samefile(os.path.join(folder, f), os.path.join(folder, "Filed", "Evidence", g))
               for f in inbox_before for g in os.listdir(os.path.join(folder, "Filed", "Evidence"))
               if os.path.getsize(os.path.join(folder, f)) == os.path.getsize(os.path.join(folder, "Filed", "Evidence", g))
               and os.path.samefile(os.path.join(folder, f), os.path.join(folder, "Filed", "Evidence", g)))   # one file, two names
    con = connect(db)
    assert _record(con) == before
    filing.file_away(con, doc, kind="evidence", title="Call with the office", date="2026-11-01", who="Hermes")
    _all_filed(con, folder, doc)
    assert not os.path.exists(first)


def test_a_filing_says_which_way_it_moved_and_only_a_missing_or_unsupported_renameat2_falls_back(tmp_path, monkeypatch):
    import errno
    from arepo import filing
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_bytes(b"A")
    filing._rename_noreplace(str(a), str(b))
    assert filing.last_move_path == "renameat2" and b.read_bytes() == b"A"                    # the kernel's own no-replace move ran
    for how in (errno.EINVAL, errno.ENOSYS, errno.EOPNOTSUPP):
        src, dst = tmp_path / f"s{how}", tmp_path / f"d{how}"
        src.write_bytes(b"S")
        monkeypatch.setattr(filing, "_renameat2", lambda s, d, how=how: (_ for _ in ()).throw(OSError(how, "no")))
        filing._rename_noreplace(str(src), str(dst))
        assert filing.last_move_path == "link" and dst.read_bytes() == b"S" and not src.exists()

    def gone(s, d):
        raise AttributeError("no renameat2 in this libc")

    monkeypatch.setattr(filing, "_renameat2", gone)
    src, dst = tmp_path / "s", tmp_path / "d"
    src.write_bytes(b"S")
    filing._rename_noreplace(str(src), str(dst))
    assert filing.last_move_path == "link" and dst.read_bytes() == b"S"
    # EEXIST and any other trouble is never a reason to try the fallback
    for e in (FileExistsError(errno.EEXIST, "there"), OSError(errno.EXDEV, "other disk"), OSError(errno.EPERM, "no")):
        src, dst = tmp_path / "x", tmp_path / "y"
        src.write_bytes(b"X")
        dst.unlink(missing_ok=True)
        monkeypatch.setattr(filing, "_renameat2", lambda s, d, e=e: (_ for _ in ()).throw(e))
        monkeypatch.setattr(filing.os, "link", lambda *a, **k: pytest.fail("the fallback must not run"))
        with pytest.raises(type(e)):
            filing._rename_noreplace(str(src), str(dst))
        assert src.read_bytes() == b"X" and not dst.exists()
        monkeypatch.undo()
        src.unlink()


def test_the_folders_are_fsynced_for_a_power_cut_in_the_right_order(case, monkeypatch):
    from arepo import filing
    con, folder, doc = case
    _take_in(con, doc)
    db = _db_of(con)
    events = []
    real_sync, real_vouch, real_drop = filing._fsync_dir, filing.vouch, filing._drop_plan
    monkeypatch.setattr(filing, "_fsync_dir", lambda d: (events.append(("sync", os.path.abspath(d))), real_sync(d))[1])
    monkeypatch.setattr(filing, "vouch", lambda *a, **k: (events.append(("vouch",)), real_vouch(*a, **k))[1])
    monkeypatch.setattr(filing, "_drop_plan", lambda p: (events.append(("drop",)), real_drop(p))[1])
    filing.file_away(con, doc, kind="court", title="Notice of hearing", date="2026-11-03", who="Hermes")
    here = os.path.dirname(os.path.abspath(db))
    inbox, court = os.path.join(folder, "Inbox"), os.path.join(folder, "Filed", "Court")
    kinds = [e[0] if e[0] != "sync" else e[1] for e in events]
    assert kinds[0] == here                                                                  # the plan's folder, once the plan is in place
    assert kinds.index(inbox) < kinds.index("vouch") and kinds.index(court) < kinds.index("vouch")   # moves made durable before the record
    assert kinds[-2:] == ["drop", here]                                                      # and the plan's folder once it is removed


def test_a_young_plan_is_a_filing_in_progress_not_a_red_line_and_the_file_less_check_never_looks(case, monkeypatch):
    from arepo import filing
    con, folder, doc = case
    _take_in(con, doc)
    db = _db_of(con)
    with open(_plan_file(db), "w") as f:
        json.dump({"doc_id": doc, "main": "/x/y.pdf", "moves": [["/x/a", "/x/y.pdf", "0" * 64]]}, f)
    text, blocking, summ = run_check(con)
    assert blocking == 0 and "filing is in progress" in text and summ["filing_interrupted"] == 0 and summ["filing_in_progress"] == 1
    _age_plan(db, minutes=9)
    assert run_check(con)[1] == 0
    _age_plan(db, minutes=11)
    text, blocking, summ = run_check(con)
    assert blocking == 1 and "filing was interrupted" in text and summ["filing_interrupted"] == 1
    monkeypatch.setattr(filing, "pending_plan", lambda c: pytest.fail("the check without files looked for a plan"))
    monkeypatch.setattr(filing, "_plan_path", lambda c: pytest.fail("the check without files looked for a plan"))
    text, blocking, summ = run_check(con, files=False)
    assert "filing was interrupted" not in text and "filing_interrupted" not in summ
    import sqlite3
    mem = sqlite3.connect(":memory:")                                                         # a copy with no folder beside it
    mem.row_factory = sqlite3.Row
    con.backup(mem)
    run_check(mem, files=False)


def test_a_stuck_filing_has_its_own_error_that_intake_reports_without_saying_it_stays_in_the_inbox(lanes_db, monkeypatch):
    from arepo import filing
    con, folder, doc = _recording(lanes_db, monkeypatch)
    db = _db_of(con)
    ik_args = dict(kind="evidence", title="Call with the office", date="2026-11-01")
    ik.start(con, doc, who="Hermes")
    _take_in_rest(con, doc)                                                                  # taken in, not filed
    con.close()
    _killed(db, doc, "between")
    with open(os.path.join(folder, "Inbox", "call.m4a"), "wb") as f:
        f.write(b"a newcomer")
    con = connect(db)
    with pytest.raises(filing.FilingInterrupted) as err:
        filing.file_away(con, doc, who="Hermes", **ik_args)
    assert isinstance(err.value, ArepoError) and str(err.value).endswith("Tell Andy: it needs a build session.")
    other = _pdf(os.path.join(folder, "Inbox", "scan0010.pdf"), lines=("A SECOND MADE-UP PAGE",))        # another document, finished meanwhile
    doc2 = ik.add_document(con, other, who="Hermes")["doc_id"]
    for s in ik.start(con, doc2, who="Hermes")["stamps"]:
        ik.render(con, s, who="Hermes")
        ik.look(con, s, who="Hermes", page_type="native_text", marks=["none"], contested=False, note="A typed page with a heading.")
        ik.extract(con, s, who="Hermes")
        ik.page_done(con, s, who="Hermes", disagreement="none", flags=[])
    done = ik.finish(con, doc2, who="Hermes", kind="other", title="Second page")
    assert done["filed"] is None and "stays in the Inbox" not in done["not_filed"] and os.path.exists(other)
    assert "interrupted" in done["not_filed"] and "tell Andy" in done["not_filed"] and done["not_filed"].count("Tell Andy") <= 1


def test_the_command_line_finishes_an_interrupted_filing_without_a_document(lanes_db, monkeypatch, capsys):
    from arepo import filing
    from arepo.cli import main
    con, folder, doc = _recording(lanes_db, monkeypatch)
    _take_in(con, doc)
    db = _db_of(con)
    con.close()
    assert main(["file-away", "--finish-interrupted", "--db", db]) == 0
    assert "no interrupted filing" in capsys.readouterr().out.lower()
    _killed(db, doc, "between")
    before = {f: _bytes(os.path.join(folder, f)) for f in _files_in(folder)}
    assert main(["file-away", "--finish-interrupted", "--db", db]) == 0
    out = capsys.readouterr().out
    assert doc in out and "put back" in out and not os.path.exists(_plan_file(db))
    assert _files_in(os.path.join(folder, "Filed")) == [] and len(_files_in(os.path.join(folder, "Inbox"))) == 3
    con = connect(db)
    assert run_check(con)[1] == 0
    from arepo.plug import build_server
    assert "finish_interrupted" not in {t.name for t in asyncio.run(build_server(db).list_tools())}     # not offered to the AI


# ------------------------------------- the record remembers a file left in a delivery folder (Claude's second review, P7)
def test_a_file_left_in_a_delivery_folder_is_in_the_log_and_stays_there_when_the_document_is_filed_again(lanes_db, monkeypatch, tmp_path):
    from arepo import filing
    con, folder, doc = _recording_with_transcript_in_a_delivery(lanes_db, monkeypatch, tmp_path)
    inside = os.path.join(folder, "Inbox", "MADE-UP BACKUP", "call.txt")
    want = [{"at": "Inbox/MADE-UP BACKUP/call.txt", "sha256": sha256_file(inside), "in": "Inbox/MADE-UP BACKUP"}]
    _take_in(con, doc)
    filing.file_away(con, doc, kind="evidence", title="Call with the office", date="2026-11-01", who="Hermes")
    first = json.loads(_log(con)[3])
    assert first["left"] == want and first["moved_by"] in ("renameat2", "link")      # which move ran is on the record too
    r = filing.file_away(con, doc, kind="evidence", title="Call with the manager's office", date="2026-11-01", who="Hermes")
    again = json.loads(_log(con)[3])
    assert again["to"] != first["to"] and again["left"] == want                   # carried forward to the newest entry
    assert r["left_in_delivery"] == ["Inbox/MADE-UP BACKUP/call.txt"] and "Inbox/MADE-UP BACKUP/call.txt" in r["message"]
    assert os.path.isfile(inside) and run_check(con)[1] == 0


def test_a_filing_with_nothing_left_behind_has_no_left_list(case):
    from arepo.filing import file_away
    con, folder, doc = case
    _take_in(con, doc)
    file_away(con, doc, kind="court", title="Notice of hearing", date="2026-11-03", who="Hermes")
    assert "left" not in json.loads(_log(con)[3])


# --------------------------------------------------- filed names fit the off-Sonic copy (Claude's read of the second go, P2)
def test_every_name_filing_away_makes_fits_in_140_bytes():
    """The off-Sonic copy can't take a name much over 140 bytes (17 November 2026: the longest name it ever copied is 136
    bytes, and the names that fail are 149 and 154). A file that goes with a document could reach about 165."""
    from arepo.filing import NAME_BYTES, _companion_name
    assert NAME_BYTES == 140
    stem = "2026-11-10 " + "T" * 80 + " (DOC0412)"
    used = set()
    names = [_companion_name(stem, "Inbox/2026-11-10 arrivals/" + "a" * 100 + ".docx", "beside", None, used) for _ in range(3)]
    names.append(_companion_name(stem, "Inbox/call.txt", "transcript", None, used))
    names.append(_companion_name(stem, "Inbox/" + "b" * 120 + ".eml", "original", None, used))
    # a filed document's own name is never over MAIN_BYTES (110), so that is the longest stem there is (the next test)
    names.append(_companion_name("2026-11-10 " + "é" * 40 + " (DOC0412)", "Inbox/x/" + "ü" * 90 + ".docx", "beside", None, used))
    assert len(set(names)) == len(names)                                    # still never the same name twice
    for n in names:
        assert len(n.encode("utf-8")) <= 140, (len(n.encode("utf-8")), n)
        assert n.startswith("2026-11-10 ") and "(DOC0412)" in n and os.path.splitext(n)[1] in (".docx", ".txt", ".eml")
    assert names[0].startswith(stem + " aaaa") and names[1].endswith(" (2).docx") and names[3] == stem + " transcript.txt"
    # a short one is named exactly as before
    assert _companion_name("2026-11-10 A notice (DOC0001)", "Inbox/x/boiler attachment letter.docx", "beside", "Inbox/boiler.eml", set()) \
        == "2026-11-10 A notice (DOC0001) attachment letter.docx"


def test_a_title_in_letters_that_take_two_bytes_still_makes_a_name_that_fits(case):
    from arepo.filing import file_away
    con, folder, doc = case
    _take_in(con, doc)
    r = file_away(con, doc, kind="court", title="é" * 80, date="2026-11-03", who="Hermes")
    name = os.path.basename(r["to"])
    assert len(name.encode("utf-8")) <= 110 and name.startswith("2026-11-03 ééé") and name.endswith(f"({doc}).pdf")
    assert os.path.isfile(os.path.join(folder, *r["to"].split("/"))) and run_check(con)[1] == 0
