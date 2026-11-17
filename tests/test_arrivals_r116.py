"""R116: what an arrival does when something goes wrong, and when what arrives is a copy. Made-up data only.

The PDF maker is replaced by a stand-in that makes a different made-up PDF for each page, so these run fast and need no
LibreOffice or Chrome."""
import email.message
import email.policy
import json
import os
import signal
import stat
import time
from pathlib import Path

import pytest

from arepo import arrivals, intake
from arepo.arrivals import arrive
from arepo.db import ArepoError, connect, sha256_file


@pytest.fixture
def stand_in(monkeypatch):
    """A PDF maker that never fails, unless a test says a page must fail ('fail' holds words that mark such a page)."""
    fail = []

    def make(markup, name):
        if any(w in markup for w in fail):
            raise ArepoError("None of the programs that make PDFs worked on this computer (made-up failure). Nothing was added.")
        return b"%PDF-1.4 made up " + markup.encode("utf-8"), "test converter"

    monkeypatch.setattr(arrivals, "page_to_pdf", make)
    return fail


def _mail(case, name="msg.eml", subject="Boiler inspection", body="The inspector comes Thursday at 9.", mid=None, extra=None,
          attachments=(), folder="Inbox"):
    m = email.message.EmailMessage()
    m["From"], m["To"], m["Date"], m["Subject"] = "Manager <manager@example.com>", "Tenant <tenant@example.com>", "Tue, 10 Nov 2026 09:15:00 -0800", subject
    if mid:
        m["Message-ID"] = mid
    for k, v in (extra or {}).items():
        m[k] = v
    m.set_content(body)
    for a in attachments:
        a(m)
    p = Path(case) / folder / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(bytes(m))
    return p


def _text_att(name, text):
    return lambda m: m.add_attachment(text.encode(), maintype="text", subtype="plain", filename=name)


def _png_att(name, shade):
    def add(m):
        import io
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (40, 30), shade).save(buf, "PNG")
        m.add_attachment(buf.getvalue(), maintype="image", subtype="png", filename=name)
    return add


def _tree(folder):
    """Every file and folder under the case folder, except the database's own files."""
    out = set()
    for d, dirs, fs in os.walk(folder):
        out |= {os.path.relpath(os.path.join(d, n), folder) for n in dirs + fs if not n.endswith(("-wal", "-shm"))}
    return out


def _logs(con):
    return [json.loads(r[0]) for r in con.execute("SELECT detail_json FROM audit WHERE action = 'arrive' ORDER BY seq")]


# --------------------------------------------------------------------------------------------------------- P1
def test_one_attachment_that_cannot_be_made_into_a_pdf_does_not_sink_the_email(lanes_db, stand_in):
    folder = os.path.dirname(lanes_db)
    _mail(folder, attachments=[_text_att("notes.txt", "Notes about the boiler.\n"), _png_att("photo.png", "white")])
    stand_in.append("from the attachment")           # the maker fails for any attachment made into a PDF
    con = connect(lanes_db)
    res = arrive(con, "Inbox/msg.eml", who="Hermes")
    assert len(res["in_tray"]) == 2                  # the email's own PDF and the photo
    assert [n["file"] for n in res["not_taken"]] == ["msg attachment notes.txt"] and "None of the programs" in res["not_taken"][0]["why"]
    assert "couldn't go in" in res["message"]
    log = _logs(con)[0]
    docs = {os.path.relpath(r[0], folder).replace(os.sep, "/") for r in con.execute("SELECT file_path FROM documents")}
    named = {log["original"]} | {m["file"] for m in log["made"]}
    arrivals_dir = [d for d in os.listdir(os.path.join(folder, "Inbox")) if d.endswith(" arrivals")][0]
    for fn in os.listdir(os.path.join(folder, "Inbox", arrivals_dir)):
        rel = f"Inbox/{arrivals_dir}/{fn}"
        assert rel in docs or rel in named or fn in log["not_taken"], rel


@pytest.mark.parametrize("from_outside", [False, True])
def test_a_whole_arrival_that_fails_leaves_the_case_folder_as_it_was(lanes_db, stand_in, monkeypatch, tmp_path, from_outside):
    folder = os.path.dirname(lanes_db)
    where = tmp_path / "outside" if from_outside else folder
    p = _mail(where, attachments=[_text_att("notes.txt", "Notes.\n"), _png_att("photo.png", "white")])
    before = _tree(folder)
    real = intake.add_document
    calls = []

    def second_fails(con, path, **kw):
        calls.append(path)
        if len(calls) == 2:
            raise RuntimeError("the disk filled up")
        return real(con, path, **kw)

    monkeypatch.setattr(intake, "add_document", second_fails)
    con = connect(lanes_db)
    docs, logs = con.execute("SELECT count(*) FROM documents").fetchone()[0], con.execute("SELECT count(*) FROM audit").fetchone()[0]
    with pytest.raises(RuntimeError, match="disk filled"):
        arrive(con, str(p) if from_outside else "Inbox/msg.eml", who="Hermes", allow_outside=from_outside)
    assert _tree(folder) == before and p.exists()                    # the original (inside or out) is untouched, nothing else is left
    assert con.execute("SELECT count(*) FROM documents").fetchone()[0] == docs and con.execute("SELECT count(*) FROM audit").fetchone()[0] == logs


def test_a_failed_arrival_says_the_files_it_made_were_removed(lanes_db, stand_in, monkeypatch):
    folder = os.path.dirname(lanes_db)
    _mail(folder, attachments=[_text_att("notes.txt", "Notes.\n")])
    before = _tree(folder)
    monkeypatch.setattr(arrivals, "audit", lambda *a, **k: (_ for _ in ()).throw(ArepoError("The log can't be written. Nothing was added.")))
    with pytest.raises(ArepoError, match=r"(?s)made were removed again, and nothing was added"):
        arrive(connect(lanes_db), "Inbox/msg.eml", who="Hermes")
    assert _tree(folder) == before


def test_a_file_that_was_there_before_the_failed_arrival_is_never_removed(lanes_db, stand_in, monkeypatch):
    folder = os.path.dirname(lanes_db)
    _mail(folder)
    day = arrivals.now()[:10]
    mine = Path(folder) / "Inbox" / f"{day} arrivals" / "an earlier file.pdf"
    mine.parent.mkdir(parents=True)
    mine.write_bytes(b"%PDF made up, here before")
    monkeypatch.setattr(intake, "add_document", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    before = _tree(folder)
    with pytest.raises(RuntimeError):
        arrive(connect(lanes_db), "Inbox/msg.eml", who="Hermes")
    assert _tree(folder) == before and mine.read_bytes() == b"%PDF made up, here before"



# --------------------------------------------------------------------------------------------------------- P2
def test_an_email_attached_to_an_email_is_kept_whole_beside_it(lanes_db, stand_in):
    folder = os.path.dirname(lanes_db)
    inner = _mail(folder, name="inner.eml", subject="The forwarded inner subject", body="Inner words.", folder="elsewhere")

    def fwd(m):
        m.add_attachment(email.message_from_bytes(inner.read_bytes(), policy=email.policy.default))

    _mail(folder, name="fwd.eml", subject="Fwd: something", attachments=[fwd])
    con = connect(lanes_db)
    res = arrive(con, "Inbox/fwd.eml", who="Hermes")
    assert len(res["in_tray"]) == 1
    n, = res["not_taken"]
    assert n["file"].endswith(".eml") and "a forwarded email, kept beside the email; take it in as an arrival of its own if it matters" in n["why"]
    kept = Path(folder) / "Inbox" / f"{arrivals.now()[:10]} arrivals" / n["file"]
    assert kept.stat().st_size > 0
    parsed = email.message_from_bytes(kept.read_bytes(), policy=email.policy.default)
    assert parsed["Subject"] == "The forwarded inner subject" and "Inner words." in parsed.get_content()
    log = _logs(con)[0]
    assert sha256_file(str(kept)) in json.dumps(log) and sha256_file(str(kept)) != "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"



# --------------------------------------------------------------------------------------------------------- P5
def test_a_maker_that_hangs_leaves_no_process_behind(tmp_path, monkeypatch):
    """LibreOffice's launcher starts a second process. The stand-in starts a sleeping child and then hangs itself."""
    pidfile = tmp_path / "child.pid"
    script = tmp_path / "soffice"
    script.write_text(f"#!/bin/sh\nsleep 300 &\necho $! > '{pidfile}'\nsleep 300\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(arrivals, "TIMEOUT", 2)
    import subprocess
    src = tmp_path / "p.html"
    src.write_text("<p>x</p>")
    child = None
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            arrivals._libreoffice(str(script), str(src), str(tmp_path))
        child = int(pidfile.read_text())
        for _ in range(50):                                   # a killed process is gone, or at most waiting to be reaped
            try:
                state = open(f"/proc/{child}/stat").read().rsplit(")", 1)[1].split()[0]
            except OSError:
                break
            if state == "Z":
                break
            time.sleep(0.1)
        else:
            pytest.fail(f"the maker's child {child} is still running")
    finally:
        if pidfile.exists():
            try:
                os.kill(int(pidfile.read_text()), signal.SIGKILL)
            except OSError:
                pass


# --------------------------------------------------------------------------------------------------------- P6
def _put_pdf(folder, rel, data=b"%PDF-1.4 made up, one"):
    p = Path(folder) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


def test_a_pdf_that_is_a_copy_is_recorded_once_and_adds_nothing(lanes_db):
    folder = os.path.dirname(lanes_db)
    _put_pdf(folder, "Inbox/served.pdf")
    con = connect(lanes_db)
    first = arrive(con, "Inbox/served.pdf", who="Hermes")["in_tray"][0]["doc_id"]
    _put_pdf(folder, "Inbox/served again.pdf")
    before, docs = _tree(folder), con.execute("SELECT count(*) FROM documents").fetchone()[0]
    res = arrive(con, "Inbox/served again.pdf", who="Hermes")
    assert res["in_tray"] == [] and res["not_taken"] == [] and res["made"] == []
    assert res["copy_of"] == {"docs": [first], "original": "Inbox/served.pdf"} and "a copy, by fingerprint, of Inbox/served.pdf" in res["message"]
    assert _tree(folder) == before and con.execute("SELECT count(*) FROM documents").fetchone()[0] == docs
    entries = [l for l in _logs(con) if l.get("copy_of")]
    assert len(entries) == 1 and entries[0]["same_as"] == "Inbox/served.pdf" and entries[0]["in_tray"] == [] and entries[0]["copy_of"] == [first]
    assert arrive(con, "Inbox/served again.pdf", who="Hermes") == res          # the same copy again: said once, nothing more written
    assert len([l for l in _logs(con) if l.get("copy_of")]) == 1


def test_a_copy_from_outside_the_case_folder_is_not_copied_in(lanes_db, tmp_path):
    folder = os.path.dirname(lanes_db)
    _put_pdf(folder, "Inbox/served.pdf")
    con = connect(lanes_db)
    arrive(con, "Inbox/served.pdf", who="Hermes")
    outside = _put_pdf(tmp_path, "somewhere/served.pdf")
    before = _tree(folder)
    res = arrive(con, str(outside), who="Hermes", allow_outside=True)
    assert res["in_tray"] == [] and _tree(folder) == before and res["copy_of"]["original"] == "Inbox/served.pdf"
    assert len([l for l in _logs(con) if l.get("copy_of")]) == 1
    arrive(con, str(outside), who="Hermes", allow_outside=True)
    assert len([l for l in _logs(con) if l.get("copy_of")]) == 1


def test_inbox_left_lists_a_copy_under_its_own_count_not_as_unknown(lanes_db):
    from arepo.filing import inbox_left
    folder = os.path.dirname(lanes_db)
    _put_pdf(folder, "Inbox/served.pdf")
    con = connect(lanes_db)
    first = arrive(con, "Inbox/served.pdf", who="Hermes")["in_tray"][0]["doc_id"]
    _put_pdf(folder, "Inbox/served again.pdf")
    _put_pdf(folder, "Inbox/something new.pdf", b"%PDF-1.4 made up, two")
    arrive(con, "Inbox/served again.pdf", who="Hermes")
    for look in (True, False):
        left = inbox_left(con, look_for_missing=look)
        assert {"what": "a copy of a file already in the record", "file": "Inbox/served again.pdf", "copy_of": [first]} in left["items"]
        assert [r["file"] for r in left["items"] if r["what"] == "not in the record"] == ["Inbox/something new.pdf"]
        assert left["counts"]["copies"] == 1 and left["counts"]["not_in_the_record"] == 1 and left["counts"]["documents"] == 1
        assert "goes_with" not in [r for r in left["items"] if r["what"] == "document"][0]       # filing the first takes no copy with it


def test_the_check_does_not_go_red_when_a_copy_is_moved_or_removed(lanes_db):
    from arepo.check import run_check
    folder = os.path.dirname(lanes_db)
    _put_pdf(folder, "Inbox/served.pdf")
    con = connect(lanes_db)
    arrive(con, "Inbox/served.pdf", who="Hermes")
    _put_pdf(folder, "Inbox/served again.pdf")
    arrive(con, "Inbox/served again.pdf", who="Hermes")
    assert run_check(con)[1] == 0
    os.remove(os.path.join(folder, "Inbox", "served again.pdf"))
    text, blocking, _ = run_check(con)
    assert blocking == 0, text


# --------------------------------------------------------------------------------------------------------- P4
MID = "<made-up-id-1@example.com>"


def _same_message_twice(folder, mid=MID):
    """Two mailboxes' copies of one message: the same words, different delivery headers (so different bytes)."""
    atts = [_text_att("notes.txt", "Notes.\n"), _png_att("photo.png", "white")]
    a = _mail(folder, name="first.eml", mid=mid, attachments=atts, extra={"Received": "from mx1.example.com", "Delivered-To": "tenant@example.com"})
    b = _mail(folder, name="second.eml", mid=mid, attachments=atts, extra={"Received": "from mx2.example.com by other", "Delivered-To": "roxy@example.com",
                                                                            "X-Spam-Score": "0.1"})
    assert a.read_bytes() != b.read_bytes()
    return a, b


def test_two_mailboxes_copies_of_one_message_go_in_once(lanes_db, stand_in):
    folder = os.path.dirname(lanes_db)
    _same_message_twice(folder)
    con = connect(lanes_db)
    first = arrive(con, "Inbox/first.eml", who="Hermes")
    assert len(first["in_tray"]) == 3 and "same_message_id_as" not in first
    before, docs = _tree(folder), con.execute("SELECT count(*) FROM documents").fetchone()[0]
    res = arrive(con, "Inbox/second.eml", who="Hermes")
    assert res["in_tray"] == [] and res["made"] == [] and res["copy_of"]["original"] == "Inbox/first.eml"
    assert res["copy_of"]["docs"] == [d["doc_id"] for d in first["in_tray"]]
    assert _tree(folder) == before and con.execute("SELECT count(*) FROM documents").fetchone()[0] == docs
    logs = _logs(con)
    assert len(logs) == 2 and logs[1]["why"] == "the same message, by its Message-ID and content" and logs[1]["in_tray"] == []
    assert logs[0]["message_id"] == MID == logs[1]["message_id"] and logs[0]["content_sha256"] == logs[1]["content_sha256"]
    assert logs[1]["same_as"] == "Inbox/first.eml" and logs[1]["copy_of"] == [d["doc_id"] for d in first["in_tray"]]
    assert arrive(con, "Inbox/second.eml", who="Hermes") == res and len(_logs(con)) == 2


def test_the_same_message_id_with_a_changed_body_goes_in_and_is_flagged(lanes_db, stand_in):
    folder = os.path.dirname(lanes_db)
    _mail(folder, name="first.eml", mid=MID, body="The inspector comes Thursday at 9.")
    _mail(folder, name="second.eml", mid=MID, body="The inspector now comes Friday at 9.")
    con = connect(lanes_db)
    first = arrive(con, "Inbox/first.eml", who="Hermes")
    second = arrive(con, "Inbox/second.eml", who="Hermes")
    assert len(first["in_tray"]) == 1 and len(second["in_tray"]) == 1 and "same_message_id_as" not in first
    assert second["same_message_id_as"] == "Inbox/first.eml" and "flagged" in second["message"]
    logs = _logs(con)
    assert logs[1]["same_message_id_as"] == "Inbox/first.eml" and "same_message_id_as" not in logs[0]
    assert logs[0]["content_sha256"] != logs[1]["content_sha256"]


def test_an_email_with_no_message_id_is_never_matched_that_way(lanes_db, stand_in):
    folder = os.path.dirname(lanes_db)
    _same_message_twice(folder, mid=None)
    con = connect(lanes_db)
    first, second = arrive(con, "Inbox/first.eml", who="Hermes"), arrive(con, "Inbox/second.eml", who="Hermes")
    assert len(first["in_tray"]) == 3
    assert len(second["in_tray"]) >= 1 and "copy_of" not in second            # its photo is refused by fingerprint, but the email goes in
    logs = _logs(con)
    assert logs[0]["message_id"] is None and logs[1]["message_id"] is None and "same_message_id_as" not in logs[1]


def test_delivery_headers_and_line_endings_do_not_change_the_content_fingerprint(lanes_db):
    def fingerprint(raw):
        msg = email.message_from_bytes(raw, policy=email.policy.default)
        return arrivals._content_sha(msg, arrivals._attachments(msg))
    base = b"From: a@example.com\nTo: b@example.com\nDate: Tue, 10 Nov 2026 09:15:00 -0800\nSubject: Hi\nMessage-ID: <x@e>\n\nLine one\nLine two\n"
    other = base.replace(b"Subject", b"Received: from elsewhere\nDelivered-To: c@example.com\nX-Anything: 1\nSubject")
    crlf = base.replace(b"\n", b"\r\n")
    assert fingerprint(base) == fingerprint(other) == fingerprint(crlf)
    assert fingerprint(base) != fingerprint(base.replace(b"Hi", b"Ho"))


# ------------------------------------------------------------------------- loose ends the helper named (Hermes, 17 November)
def test_the_inbox_left_command_prints_a_copy_row(lanes_db, capsys):
    from arepo import cli
    folder = os.path.dirname(lanes_db)
    _put_pdf(folder, "Inbox/served.pdf")
    con = connect(lanes_db)
    first = arrive(con, "Inbox/served.pdf", who="Hermes")["in_tray"][0]["doc_id"]
    _put_pdf(folder, "Inbox/served again.pdf")
    arrive(con, "Inbox/served again.pdf", who="Hermes")
    con.close()
    assert cli.main(["inbox-left", "--db", lanes_db]) == 0
    out = capsys.readouterr().out
    assert f"Inbox/served again.pdf  (a copy of a file already in the record: {first})" in out and "1 copies" in out


def test_an_attachment_kept_beside_an_email_is_logged_with_where_it_is_checked_and_known(lanes_db, stand_in):
    """A forwarded email or an office file saved beside its email: the log says where it is, the record check notices if it
    is changed or gone, and the Inbox listing doesn't call it a file the record doesn't know."""
    from arepo.check import run_check
    from arepo.filing import inbox_left
    folder = os.path.dirname(lanes_db)
    inner = email.message.EmailMessage()
    inner["Subject"], inner["From"], inner["To"] = "The inner made-up message", "a@example.com", "b@example.com"
    inner.set_content("Inner words.")
    _mail(folder, attachments=[lambda m: m.add_attachment(inner)])
    con = connect(lanes_db)
    res = arrive(con, "Inbox/msg.eml", who="Hermes")
    (kept,) = [l for l in _logs(con) if l.get("kept_beside")][-1]["kept_beside"]
    assert kept["at"].startswith("Inbox/") and kept["at"].endswith(kept["file"]) and len(kept["sha256"]) == 64
    full = os.path.join(folder, *kept["at"].split("/"))
    assert sha256_file(full) == kept["sha256"] and run_check(con)[1] == 0
    left = inbox_left(con)
    assert kept["at"] not in [r["file"] for r in left["items"] if r["what"] == "not in the record"]
    doc = next(r for r in left["items"] if r.get("doc_id") == res["in_tray"][0]["doc_id"])
    assert kept["at"] in doc.get("goes_with", [])
    os.chmod(full, 0o644)
    with open(full, "ab") as f:
        f.write(b"changed")
    text, blocking, _ = run_check(con)
    assert blocking >= 1 and kept["at"] in text


def test_an_attachment_made_into_a_pdf_gets_a_short_name_of_its_own(lanes_db, stand_in):
    folder = os.path.dirname(lanes_db)
    _mail(folder, attachments=[_text_att("notes.txt", "Made-up words in a text file.")])
    con = connect(lanes_db)
    arrive(con, "Inbox/msg.eml", who="Hermes")
    made = [os.path.basename(m["file"]) for l in _logs(con) for m in l.get("made") or []]
    assert any(n.endswith("notes.pdf") for n in made), made
    assert not any("home" in n or "scratch" in n or len(n) > 80 for n in made), made


# ------------------------------------------------------------------------------- item 1: no made name over 140 bytes
def _aged(path, seconds=3600):
    t = time.time() - seconds
    os.utime(path, (t, t))
    return path


def _made_here(folder):
    """The names of every file an arrival made in the day's arrivals folder in the Inbox."""
    out = []
    for d, _, fs in os.walk(os.path.join(folder, "Inbox")):
        if d.endswith(" arrivals"):
            out += fs
    return out


def test_every_file_a_long_named_email_makes_is_at_most_140_bytes(lanes_db, stand_in):
    from arepo.arrivals import arrive_inbox
    from arepo.check import run_check
    folder = os.path.dirname(lanes_db)
    plain = "q" * 100
    accented = "é" * 70                                         # 2 bytes each
    for n, (stem, att) in enumerate([("L" * 196, plain), ("é" * 100, accented), ("M" * 196, "é" * 40 + "z" * 60)]):
        _aged(_mail(folder, name=f"{stem}.eml", subject=f"Made-up subject {n}", mid=f"<long{n}@example.com>",
                    attachments=[_text_att(f"{att}.txt", f"made-up words {n}\n"), _png_att(f"{att}.png", ("white", "red", "blue")[n]),
                                 _text_att(f"{att}.docx", "pretend office")]))
    (Path(folder) / "Inbox" / (("N" * 200) + ".txt")).write_text("made-up words in a long-named text file\n")
    _aged(os.path.join(folder, "Inbox", "N" * 200 + ".txt"))
    con = connect(lanes_db)
    res = arrive_inbox(con, who="Hermes")
    assert res["counts"]["taken"] == 4 and res["counts"]["failed"] == 0 and res["counts"]["stopped_early"] is False
    names = _made_here(folder)
    assert len(names) >= 4 * 3 and all(len(n.encode("utf-8")) <= 140 for n in names), max(names, key=lambda n: len(n.encode()))
    assert any(n.endswith(" email.pdf") for n in names) and any(n.endswith(".png") for n in names)      # the endings are kept
    assert run_check(con)[1] == 0


def test_two_long_named_emails_that_share_their_first_80_characters_do_not_collide(lanes_db, stand_in):
    from arepo.arrivals import arrive_inbox
    from arepo.check import run_check
    folder = os.path.dirname(lanes_db)
    for tail, subject in (("one", "First made-up subject"), ("two", "Second made-up subject")):
        _aged(_mail(folder, name="S" * 80 + tail * 40 + ".eml", subject=subject, mid=f"<{tail}@example.com>",
                    attachments=[_text_att("t" * 90 + ".txt", f"words {tail}\n")]))
    con = connect(lanes_db)
    res = arrive_inbox(con, who="Hermes")
    names = _made_here(folder)
    assert res["counts"]["taken"] == 2 and res["counts"]["failed"] == 0
    assert len(names) == len(set(names)) == 6 and all(len(n.encode("utf-8")) <= 140 for n in names)       # 2 x (email, attachment, its PDF)
    assert run_check(con)[1] == 0


def test_the_copy_of_a_long_named_original_brought_in_from_outside_fits_too(lanes_db, stand_in, tmp_path):
    folder = os.path.dirname(lanes_db)
    p = _mail(tmp_path / "away", name="é" * 100 + ".eml", subject="Made-up outside email")
    con = connect(lanes_db)
    res = arrive(con, str(p), who="Hermes", allow_outside=True)
    assert res["in_tray"] and all(len(n.encode("utf-8")) <= 140 for n in _made_here(folder))
