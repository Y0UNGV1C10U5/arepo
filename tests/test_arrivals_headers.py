"""R119 part 2: the intake hook. An email's arrival keeps its raw bytes, asks part 1's reader for the line, and writes ONE
`email-headers` log line (object: the email page's document id) inside the arrival's own transaction. Made-up emails only."""
import asyncio
import hashlib
import inspect
import json
import os
import shutil
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import email_world as ew                                                       # noqa: E402

from arepo import arrivals, emailheaders                                       # noqa: E402
from arepo.arrivals import arrive, arrive_inbox                                # noqa: E402
from arepo.check import run_check                                              # noqa: E402
from arepo.db import ArepoError, connect                                       # noqa: E402

MAKERS = ("soffice", "libreoffice", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "wkhtmltopdf")
pytestmark = pytest.mark.skipif(not any(shutil.which(m) for m in MAKERS) or not shutil.which("pdftotext"),
                                reason="needs a program that makes PDFs (LibreOffice, Chrome or wkhtmltopdf) and Poppler")
MARK = "zzmarkerwordzz"
OLD = time.time() - 3600


@pytest.fixture(autouse=True)
def _slow_machine(monkeypatch):
    monkeypatch.setattr(arrivals, "STILL_ARRIVING", 1800)


def _mail(case, n=1, name=None, attach=False, extra=(), received_by="mx.example.net"):
    """A made-up email in the case's Inbox. attach=True puts a text attachment in it (it becomes a second document)."""
    heads = [("Received", ew.received(by=received_by)), ("Authentication-Results", ew.auth_results(by=received_by)),
             ("Return-Path", f"<s{n}@example.org>"), ("From", f"Pat Example <pat{n}@example.org>"), ("To", "Sam <sam@example.net>"),
             ("Subject", f"Topic {n}"), ("Date", ew.EXAMPLE_DATE), ("Message-ID", ew.mid(n))] + list(extra)
    if attach:
        heads += [("MIME-Version", "1.0"), ("Content-Type", 'multipart/mixed; boundary="BB"')]
        body = (b'--BB\r\nContent-Type: text/plain\r\n\r\nthe words of the email\r\n--BB\r\n'
                b'Content-Type: text/plain; name="notes.txt"\r\nContent-Disposition: attachment; filename="notes.txt"\r\n\r\n'
                b'Some notes.\r\n--BB--\r\n')
        raw = ew.make_email(heads, body=body)
    else:
        raw = ew.make_email(heads)
    rel = name or f"mail{n}.eml"
    p = os.path.join(case, "Inbox", rel)
    rel = "Inbox/" + rel
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(raw)
    os.utime(p, (OLD, OLD))
    return rel, raw


def _case(db):
    return os.path.dirname(db)


def _lines(con, action="email-headers"):
    return [dict(r) for r in con.execute("SELECT * FROM audit WHERE action = ? ORDER BY seq", (action,))]


def _page_doc(con, res):
    """The document id of the email's own page, found the way the design says: from the arrival's made[] entry for the .eml."""
    first = res["made"][0]
    return [d["doc_id"] for d in res["in_tray"] if os.path.basename(first["file"]) in
            con.execute("SELECT file_path FROM documents WHERE doc_id = ?", (d["doc_id"],)).fetchone()[0]][0]


def _everything(db):
    """Every audit row and search row, as one text."""
    con = connect(db)
    a = [tuple(r) for r in con.execute("SELECT action, object_id, detail_json FROM audit ORDER BY seq")]
    s = [tuple(r) for r in con.execute("SELECT kind, object_id, title, text FROM search_index")]
    return json.dumps([a, s], default=str)


# ------------------------------------------------------------------------------------------------ the line, its place and its owner
def test_one_header_line_for_the_emails_own_page_after_the_arrive_line(lanes_db):
    rel, raw = _mail(_case(lanes_db), 1)
    con = connect(lanes_db)
    res = arrive(con, rel, who="Hermes")
    lines = _lines(con)
    assert len(lines) == 1
    assert lines[0]["object_id"] == _page_doc(con, res)
    arrive_line = _lines(con, "arrive")[0]
    assert lines[0]["seq"] == arrive_line["seq"] + 1                              # straight after the arrival's own line
    assert lines[0]["actor"] == "Hermes"
    want = emailheaders.build_line(raw, source="intake")
    assert json.loads(lines[0]["detail_json"]) == want
    assert want["eml_sha256"] == json.loads(arrive_line["detail_json"])["sha256"]  # read from the file that arrived


def test_the_line_belongs_to_the_email_not_to_an_attachment(lanes_db):
    rel, raw = _mail(_case(lanes_db), 2, attach=True)
    con = connect(lanes_db)
    res = arrive(con, rel, who="Hermes")
    assert len(res["in_tray"]) == 2                                               # the email's page and its attachment
    lines = _lines(con)
    assert len(lines) == 1 and lines[0]["object_id"] == res["in_tray"][0]["doc_id"]
    att = res["in_tray"][1]["doc_id"]
    assert lines[0]["object_id"] != att
    assert "notes" in con.execute("SELECT file_path FROM documents WHERE doc_id = ?", (att,)).fetchone()[0]


def test_no_line_when_the_email_page_did_not_go_in_even_if_an_attachment_did(lanes_db, monkeypatch):
    import arepo.intake as intake
    real = intake.add_document

    def refuse_the_page(con, file_path, **kw):
        if file_path.endswith(" email.pdf"):
            raise ArepoError("refused for this test")
        return real(con, file_path, **kw)
    monkeypatch.setattr(intake, "add_document", refuse_the_page)
    rel, raw = _mail(_case(lanes_db), 3, attach=True)
    con = connect(lanes_db)
    res = arrive(con, rel, who="Hermes")
    assert len(res["in_tray"]) == 1
    assert [n for n in res["not_taken"] if n["file"].endswith("email.pdf")]       # the page is the one that failed
    assert _lines(con) == []
    assert con.execute("SELECT count(*) FROM search_index WHERE kind = 'email'").fetchone()[0] == 0
    assert res["headers"] == "not recorded" and res["headers_why"] == "no_page"
    assert MARK not in json.dumps(res)


def test_a_file_that_is_not_an_email_gets_no_header_line_and_no_header_word(lanes_db):
    p = os.path.join(_case(lanes_db), "Inbox", "plain.txt")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write("Some notes, not an email.\n")
    con = connect(lanes_db)
    res = arrive(con, "Inbox/plain.txt", who="Hermes")
    assert len(res["in_tray"]) == 1 and _lines(con) == []
    assert "headers" not in res and "eaders" not in res["message"]


# ------------------------------------------------------------------------------------------------ all or nothing
def test_a_failure_after_the_header_line_leaves_nothing_behind(lanes_db, monkeypatch):
    rel, raw = _mail(_case(lanes_db), 4)
    con = connect(lanes_db)
    before = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("documents", "audit", "search_index")}
    real = arrivals.audit

    def audit_then_fail(c, who, action, *a, **kw):
        out = real(c, who, action, *a, **kw)
        if action == "email-headers":
            assert c.execute("SELECT count(*) FROM audit WHERE action = 'email-headers'").fetchone()[0] == 1   # it was written ...
            raise RuntimeError("forced failure after the header line")
        return out
    monkeypatch.setattr(arrivals, "audit", audit_then_fail)
    with pytest.raises(RuntimeError, match="forced failure"):
        arrive(con, rel, who="Hermes")
    con2 = connect(lanes_db)
    after = {t: con2.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in before}
    assert after == before                                                         # ... and nothing stayed
    assert _lines(con2) == [] and _lines(con2, "arrive") == []


def test_a_failure_making_the_search_text_does_not_fail_the_arrival(lanes_db, monkeypatch):
    rel, raw = _mail(_case(lanes_db), 5)
    con = connect(lanes_db)
    # the search text is made before the transaction opens, so a failure there is a reader-side failure: the arrival still goes in
    monkeypatch.setattr(arrivals, "_search_text", lambda line: 1 / 0, raising=False)
    res = arrive(con, rel, who="Hermes")
    assert res["headers"] == "not recorded" and res["headers_why"] == "header_unreadable"
    assert len(res["in_tray"]) == 1 and _lines(con) == []


# ------------------------------------------------------------------------------------------------ a reader failure never fails the arrival
@pytest.mark.parametrize("how", ["kind", "other"])
def test_a_reader_failure_does_not_fail_the_arrival_and_leaks_no_words(lanes_db, monkeypatch, capsys, caplog, how):
    rel, raw = _mail(_case(lanes_db), 6, extra=[("X-Note", MARK)])

    def broken(raw, **kw):
        if how == "kind":
            raise emailheaders.HeadersNotRecorded("header_unreadable")
        raise ValueError(f"Invalid msg-id: {MARK} found '<bad'")
    monkeypatch.setattr(emailheaders, "build_line", broken)
    con = connect(lanes_db)
    res = arrive(con, rel, who="Hermes")
    assert len(res["in_tray"]) == 1 and _lines(con) == []                         # the arrival went in
    assert _lines(con, "arrive")
    assert res["headers"] == "not recorded" and res["headers_why"] == "header_unreadable"
    assert "not recorded" in res["message"] and "header_unreadable" in res["message"]
    assert MARK not in json.dumps(res) and MARK not in _everything(lanes_db)
    out = capsys.readouterr()
    assert MARK not in out.out + out.err + caplog.text


def test_an_email_with_no_headers_goes_in_and_says_so_with_a_fixed_word(lanes_db):
    p = os.path.join(_case(lanes_db), "Inbox", "empty.eml")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(b"\r\nJust a body, no headers at all.\r\n")
    con = connect(lanes_db)
    res = arrive(con, "Inbox/empty.eml", who="Hermes")
    assert len(res["in_tray"]) == 1 and _lines(con) == []
    assert res["headers"] == "not recorded" and res["headers_why"] == "no_headers"


def test_the_answer_says_headers_were_recorded(lanes_db):
    rel, raw = _mail(_case(lanes_db), 7)
    res = arrive(connect(lanes_db), rel, who="Hermes")
    assert res["headers"] == "recorded" and "headers_why" not in res
    assert "Headers recorded" in res["message"] and "not recorded" not in res["message"]


# ------------------------------------------------------------------------------------------------ a second copy
def test_a_second_copy_of_the_same_email_writes_no_second_line(lanes_db):
    case = _case(lanes_db)
    rel, raw = _mail(case, 8)
    con = connect(lanes_db)
    first = arrive(con, rel, who="Hermes")
    assert len(_lines(con)) == 1
    # another mailbox's copy: same message (same Message-ID and what it says), other delivery headers, so other bytes
    rel2, raw2 = _mail(case, 8, name="second copy.eml", received_by="other.example.net", extra=[("Delivered-To", "me@example.net")])
    assert raw2 != raw
    second = arrive(con, rel2, who="Hermes")
    assert not second["in_tray"] or second.get("copy_of")
    assert _lines(con_ := connect(lanes_db)) and len(_lines(con_)) == 1
    assert len(_lines(con_, "arrive")) == 2                                       # the copy was noted as an arrival line
    # the very same file again
    rel3, raw3 = _mail(case, 8, name="third.eml")
    third = arrive(con_, rel3, who="Hermes")
    assert len(_lines(connect(lanes_db))) == 1
    assert "headers" not in third or third["headers"] == "not recorded"
    assert json.loads(_lines(con_)[0]["detail_json"])["eml_sha256"] == hashlib.sha256(raw).hexdigest()


# ------------------------------------------------------------------------------------------------ the fingerprint and the page are untouched
# sha256 of each function's source, as at f561803 (before this part). A change to either one fails here.
PINNED = {"_content_sha": "bf904ce97dcd85411789d8c374c5513074e9fe9cb2170ebc480e9f914f11385f",
          "mail_page": "262c78f92027d75d895f23dbee451a9c6426c95bdf64f4b5d648817ba5944bef"}


def _src_sha(fn):
    return hashlib.sha256(inspect.getsource(fn).encode("utf-8")).hexdigest()


def test_content_sha_and_mail_page_source_are_what_they_were():
    assert _src_sha(arrivals._content_sha) == PINNED["_content_sha"]
    assert _src_sha(arrivals.mail_page) == PINNED["mail_page"]


def test_an_emails_fingerprint_and_page_are_exactly_what_the_unchanged_functions_give(lanes_db):
    import email as _email
    import email.policy as _policy
    case = _case(lanes_db)
    rel, raw = _mail(case, 9, attach=True)
    con = connect(lanes_db)
    res = arrive(con, rel, who="Hermes")
    msg = _email.message_from_bytes(raw, policy=_policy.default)
    atts = arrivals._attachments(msg)
    logged = json.loads(_lines(con, "arrive")[0]["detail_json"])
    assert logged["content_sha256"] == arrivals._content_sha(msg, atts)           # the fingerprint is what it was
    assert logged["message_id"] == ew.mid(9)
    sha = hashlib.sha256(raw).hexdigest()
    markup = arrivals.mail_page(msg, os.path.basename(rel), sha, atts)
    for words in ("Message-ID", "Subject", "Topic 9", "Pat Example", "notes.txt"):
        assert words in markup
    # no header-line word reaches the page: the delivery details are not on it
    assert "mx.example.net" not in markup and "203.0.113" not in markup and "dkim" not in markup.lower()
    page_pdf = res["made"][0]["file"]
    import subprocess
    got = " ".join(subprocess.run(["pdftotext", os.path.join(case, page_pdf), "-"], capture_output=True).stdout.decode("utf-8", "replace").split())
    assert "mx.example.net" not in got and "203.0.113" not in got
    assert "Topic 9" in got and ew.mid(9) in got


def test_two_emails_that_differ_only_in_their_delivery_headers_share_a_fingerprint(lanes_db):
    case = _case(lanes_db)
    rel1, _ = _mail(case, 10)
    rel2, _ = _mail(case, 10, name="b.eml", received_by="other.example.net", extra=[("Delivered-To", "x@example.net")])
    import email as _email
    import email.policy as _policy
    shas = []
    for rel in (rel1, rel2):
        with open(os.path.join(case, *rel.split("/")), "rb") as f:
            m = _email.message_from_bytes(f.read(), policy=_policy.default)
        shas.append(arrivals._content_sha(m, arrivals._attachments(m)))
    assert shas[0] == shas[1]


# ------------------------------------------------------------------------------------------------ the three ways in
def test_arrive_inbox_writes_the_line(lanes_db):
    case = _case(lanes_db)
    _mail(case, 11)
    _mail(case, 12, attach=True)
    con = connect(lanes_db)
    out = arrive_inbox(con, who="Hermes", report=False)["counts"]
    assert out["taken"] == 2
    lines = _lines(con)
    assert len(lines) == 2
    for ln in lines:
        d = con.execute("SELECT file_name FROM documents WHERE doc_id = ?", (ln["object_id"],)).fetchone()
        assert d["file_name"].endswith(" email.pdf")                               # each line is on an email's own page


def test_the_plugs_add_arrival_writes_the_line(lanes_db):
    from arepo.plug import build_server
    rel, raw = _mail(_case(lanes_db), 13)
    srv = build_server(lanes_db)
    out = json.loads(asyncio.run(srv.call_tool("add_arrival", {"file_path": rel, "filed_by": "Hermes"})).content[0].text)
    assert "error" not in out
    assert out["result"]["headers"] == "recorded"
    con = connect(lanes_db)
    assert len(_lines(con)) == 1


# ------------------------------------------------------------------------------------------------ the dry run
def test_the_dry_run_counts_how_many_emails_would_record_headers(lanes_db):
    case = _case(lanes_db)
    _mail(case, 14)
    _mail(case, 15, attach=True)
    p = os.path.join(case, "Inbox", "plain.txt")
    with open(p, "w") as f:
        f.write("not an email\n")
    os.utime(p, (OLD, OLD))
    bad = os.path.join(case, "Inbox", "nothing.eml")                              # an email with no headers
    with open(bad, "wb") as f:
        f.write(b"\r\njust a body\r\n")
    os.utime(bad, (OLD, OLD))
    con = connect(lanes_db)
    before = [tuple(r) for r in con.execute("SELECT * FROM audit")]
    dry = arrive_inbox(con, who="Hermes", dry_run=True, report=False)["counts"]
    assert dry["would_record_headers"] == 2
    assert [tuple(r) for r in con.execute("SELECT * FROM audit")] == before        # nothing written
    real = arrive_inbox(con, who="Hermes", report=False)["counts"]
    assert len(_lines(con)) == dry["would_record_headers"]                          # the dry run and the real run agree
    assert real["taken"] == dry["taken"]


def test_a_copy_is_not_counted_by_the_dry_run(lanes_db):
    case = _case(lanes_db)
    rel, raw = _mail(case, 16)
    arrive(connect(lanes_db), rel, who="Hermes")
    _mail(case, 16, name="again.eml", received_by="other.example.net")
    _mail(case, 17)
    con = connect(lanes_db)
    dry = arrive_inbox(con, who="Hermes", dry_run=True, report=False)["counts"]
    assert dry["would_record_headers"] == 1 and dry["copies"] >= 1


def test_a_dry_run_whose_reader_fails_does_not_count_it_and_leaks_nothing(lanes_db, monkeypatch):
    _mail(_case(lanes_db), 18, extra=[("X-Note", MARK)])

    def broken(raw, **kw):
        raise ValueError(f"quote: {MARK}")
    monkeypatch.setattr(emailheaders, "build_line", broken)
    con = connect(lanes_db)
    dry = arrive_inbox(con, who="Hermes", dry_run=True, report=False)["counts"]
    assert dry["would_record_headers"] == 0 and dry["failed"] == 0
    assert MARK not in json.dumps(dry, default=str)


# ------------------------------------------------------------------------------------------------ privacy, the search entry, the check
def test_nothing_but_ids_and_counts_is_printed_or_logged(lanes_db, capsys, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    rel, raw = _mail(_case(lanes_db), 19, extra=[("Received", ew.received(frm=f"{MARK}.example.org", by="mx.example.net"))])
    con = connect(lanes_db)
    res = arrive(con, rel, who="Hermes")
    out = capsys.readouterr()
    assert out.out == "" and out.err == "" and caplog.text == ""
    assert MARK not in json.dumps(res)
    con = connect(lanes_db)
    holders = [r["action"] for r in con.execute("SELECT action, detail_json FROM audit") if MARK in r["detail_json"]]
    assert holders == ["email-headers"]                                            # only in the one line ...
    in_search = [r["kind"] for r in con.execute("SELECT kind, text FROM search_index") if MARK in r["text"]]
    assert in_search == ["email"]                                                  # ... and its search entry


def test_the_search_entry_is_written_with_the_line_for_the_same_document(lanes_db):
    rel, raw = _mail(_case(lanes_db), 20)
    con = connect(lanes_db)
    res = arrive(con, rel, who="Hermes")
    doc = _page_doc(con, res)
    rows = [dict(r) for r in con.execute("SELECT * FROM search_index WHERE kind = 'email'")]
    assert len(rows) == 1 and rows[0]["object_id"] == doc and rows[0]["title"] == f"Email headers of {doc}"
    for word in (ew.mid(20), "s20@example.org", "mx.example.net", "203.0.113.5", "dmarc=pass"):
        assert word in rows[0]["text"]
    line = json.loads(_lines(con)[0]["detail_json"])
    for stamp in line["answers"] + line["thread"]:
        assert stamp not in rows[0]["text"]
    assert line["hops"][0]["text"] not in rows[0]["text"]                          # not the long header texts
    from arepo.search import search
    assert [h["id"] for h in search(con, "203.0.113.5", kinds=["email"])] == [doc]


def test_the_record_check_stays_clean_with_header_lines_present(lanes_db):
    case = _case(lanes_db)
    for n in (21, 22):
        _mail(case, n, attach=(n == 22))
    con = connect(lanes_db)
    arrive_inbox(con, who="Hermes", report=False)
    assert len(_lines(con)) == 2
    text, blocking, summary = run_check(con)
    assert blocking == 0, text
    from arepo.db import verify_audit
    assert verify_audit(con)[1] is None
