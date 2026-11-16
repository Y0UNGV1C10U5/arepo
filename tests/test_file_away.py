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
    assert set(d) <= {"from", "to", "sha256", "kind", "companions", "prints", "prints_sha256"}     # no document words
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
