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


# ------------------------------------------------------------------------------- item 2: a dry run that reads
def _noisy_png_att(name):
    def add(m):
        import io
        from PIL import Image
        buf = io.BytesIO()
        Image.frombytes("RGB", (120, 120), os.urandom(120 * 120 * 3)).save(buf, "PNG")
        assert buf.tell() > 20000
        m.add_attachment(buf.getvalue(), maintype="image", subtype="png", filename=name)
    return add


def _office_att(name):
    return lambda m: m.add_attachment(b"PK made-up office bytes " + name.encode(), maintype="application",
                                      subtype="octet-stream", filename=name)


def _dry_inbox(folder, tmp_path):
    """A made-up Inbox with one of everything the dry run must predict. Returns the folder."""
    inner = _mail(tmp_path, name="inner.eml", subject="The forwarded inner subject", body="Inner words.", folder="elsewhere")
    fwd = lambda m: m.add_attachment(email.message_from_bytes(inner.read_bytes(), policy=email.policy.default))
    for name, kw in [
        ("a1.eml", dict(subject="Boiler news", mid="<one@example.com>", extra={"Received": "from box-a by mail-a"})),
        ("a2.eml", dict(subject="Boiler news", mid="<one@example.com>", extra={"Received": "from box-b by mail-b"})),   # another mailbox's copy
        ("b1.eml", dict(subject="Rent news", mid="<two@example.com>", body="First words.")),
        ("b2.eml", dict(subject="Rent news", mid="<two@example.com>", body="Other words, same Message-ID.")),
        ("office.eml", dict(subject="A plan", attachments=[_office_att("plan.docx")])),
        ("fwd.eml", dict(subject="Fwd: something", attachments=[fwd])),
        ("pics.eml", dict(subject="Two pictures", attachments=[_png_att("logo.png", "red"), _noisy_png_att("big.png")])),
        ("text.eml", dict(subject="With notes", attachments=[_text_att("notes.txt", "Made-up notes.\n")])),
        ("known.eml", dict(subject="Already here", body="Words already in the record.")),
    ]:
        _aged(_mail(folder, name=name, **kw))
    con = connect(os.path.join(folder, "lanes.db"))
    arrive(con, "Inbox/known.eml", who="earlier")                                                    # in the record now
    con.close()
    _aged(Path(folder) / "Inbox" / "known.eml")
    (Path(folder) / "Inbox" / "known again.eml").write_bytes((Path(folder) / "Inbox" / "known.eml").read_bytes())    # same bytes, other name
    _aged(Path(folder) / "Inbox" / "known again.eml")
    _aged(_put_pdf(folder, "Inbox/plain.pdf"))
    _aged(_put_pdf(folder, "Inbox/letter.docx", b"PK a made-up word file"))
    return folder


def _file_hash(path):
    import hashlib
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def test_a_dry_run_reads_the_emails_and_changes_nothing(lanes_db, stand_in, tmp_path):
    from arepo.arrivals import arrive_inbox
    folder = _dry_inbox(os.path.dirname(lanes_db), tmp_path)
    con = connect(lanes_db)
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db_before, tree_before = _file_hash(lanes_db), _tree(folder)
    audit_before = con.execute("SELECT count(*) FROM audit").fetchone()[0]
    res = arrive_inbox(con, who="Hermes", dry_run=True)
    c = res["counts"]
    assert _file_hash(lanes_db) == db_before and _tree(folder) == tree_before                       # nothing written anywhere
    assert con.execute("SELECT count(*) FROM audit").fetchone()[0] == audit_before and res["report"] is None
    assert (c["emails"], c["other_files"], c["would_try"]) == (9, 1, 10)
    assert (c["copies"], c["copies_by_fingerprint"], c["copies_by_message_id"], c["flagged"], c["no_message_id"]) == (2, 1, 1, 1, 5)
    assert c["attachments"] == {"document": 1, "small_picture": 1, "made_into_pdf": 1, "office_file": 1, "forwarded_email": 1, "other_kind": 0}
    assert (c["small_pictures"], c["taken"], c["documents"], c["office_file"]) == (1, 8, 10, 1)      # the small picture is no document
    assert c["kept_beside"] == {"forwarded_email": 1, "office_file": 1, "small_picture": 1, "other_kind": 0, "no_pdf": 0, "not_added": 0}
    assert 20 < c["longest_name_bytes"] <= 140
    rows = {r["file"]: r for r in res["rows"]}
    assert set(res["rows"][0]) == {"file", "outcome", "reason"} and len(rows) == c["looked_at"]
    assert rows["Inbox/a2.eml"]["outcome"] == "would be a copy" and "Message-ID" in rows["Inbox/a2.eml"]["reason"]
    assert rows["Inbox/b2.eml"]["outcome"] == "would take, flagged" and "Inbox/b1.eml" in rows["Inbox/b2.eml"]["reason"]
    assert rows["Inbox/known again.eml"]["outcome"] == "would be a copy" and "fingerprint" in rows["Inbox/known again.eml"]["reason"] and "Inbox/known.eml" in rows["Inbox/known again.eml"]["reason"]
    assert rows["Inbox/letter.docx"]["outcome"] == "would refuse" and rows["Inbox/plain.pdf"]["outcome"] == "would take"
    for word in ("a1.eml", "b2.eml", "plan.docx", "known.eml", "known again", "pics.eml", "notes.txt", "logo.png", "Inbox/"):
        assert word not in res["message"]                                                           # the counts hold no names


def test_what_the_dry_run_says_is_what_the_real_run_does(lanes_db, stand_in, tmp_path):
    from arepo.arrivals import arrive_inbox
    from arepo.check import run_check
    folder = _dry_inbox(os.path.dirname(lanes_db), tmp_path)
    con = connect(lanes_db)
    dry = arrive_inbox(con, who="Hermes", dry_run=True)["counts"]
    made_before = set(_made_here(folder))
    real = arrive_inbox(con, who="Hermes")["counts"]
    for key in ("taken", "documents", "copies", "flagged", "kept_beside", "office_file", "recording", "unreadable_kind", "name_used",
                "no_maker", "other", "failed", "looked_at"):
        assert dry[key] == real[key], key
    new_names = set(_made_here(folder)) - made_before
    assert dry["longest_name_bytes"] == max(len(n.encode("utf-8")) for n in new_names)
    assert real["flagged"] == 1 and real["kept_beside"]["forwarded_email"] == 1 and run_check(con)[1] == 0


def test_the_dry_run_command_prints_the_counts_one_per_line(lanes_db, stand_in, tmp_path, capsys):
    from arepo import cli
    _dry_inbox(os.path.dirname(lanes_db), tmp_path)
    assert cli.main(["arrive-inbox", "--db", lanes_db, "--who", "Hermes", "--dry-run"]) == 0
    out = capsys.readouterr().out.splitlines()
    for line in ("Emails: 9.", "Other files it would try: 1.", "Copies by fingerprint: 1.", "Copies by Message-ID and content: 1.",
                 "Same Message-ID, different content (would be flagged): 1.", "Emails with no Message-ID: 5.",
                 "Expected new documents: 10.",
                 "Small pictures (under 20,000 bytes, usually signature logos), kept beside their email and not made documents: 1."):
        assert line in out, line
    assert any(l.startswith("Longest file name it would make: ") and l.endswith(" bytes.") for l in out)
    assert any(l.startswith("Attachments by kind:") and "forwarded email 1" in l and "office file 1" in l for l in out)


# ------------------------------------------------------------------------------- item 3: the flag shows in the report
def _report_rows(folder, rel):
    import csv
    with open(os.path.join(folder, *rel.split("/")), newline="", encoding="utf-8") as f:
        return {r["file"]: r for r in csv.DictReader(f)}


def test_a_same_message_id_other_content_arrival_is_reported_as_taken_flagged_and_names_the_earlier_file(lanes_db, stand_in, tmp_path):
    from arepo.arrivals import arrive_inbox
    folder = _dry_inbox(os.path.dirname(lanes_db), tmp_path)
    con = connect(lanes_db)
    res = arrive_inbox(con, who="Hermes")
    c = res["counts"]
    assert c["flagged"] == 1 and c["taken"] == 8
    rows = _report_rows(folder, res["report"])
    assert rows["Inbox/b2.eml"]["outcome"] == "taken, flagged" and "Inbox/b1.eml" in rows["Inbox/b2.eml"]["reason"]
    assert rows["Inbox/b2.eml"]["document ids"].startswith("DOC")
    assert rows["Inbox/b1.eml"]["outcome"] == "taken" and [r["outcome"] for r in rows.values()].count("taken, flagged") == 1
    assert c["kept_beside"] == {"forwarded_email": 1, "office_file": 1, "other_kind": 0, "no_pdf": 0, "not_added": 0}
    assert "1 taken but flagged" in res["message"] and "2 attachments kept beside their email" in res["message"]
    assert "forwarded email 1" in res["message"] and "Inbox/b1.eml" not in res["message"] and "plan.docx" not in res["message"]


def test_the_command_prints_the_flagged_count_and_the_attachments_kept_beside(lanes_db, stand_in, tmp_path, capsys):
    from arepo import cli
    _dry_inbox(os.path.dirname(lanes_db), tmp_path)
    assert cli.main(["arrive-inbox", "--db", lanes_db, "--who", "Hermes"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert "Flagged (taken, but the same Message-ID as an earlier arrival with other content): 1." in out
    assert any(l.startswith("Attachments kept beside their email: ") and "forwarded email 1" in l and "office file 1" in l for l in out)


# ------------------------------------------------------------------------------- item 4: hold back listed files
def _hold_file(folder, rows, name="match.csv", header=("file", "grade", "candidate documents")):
    import csv
    p = Path(folder).parent / name
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    return str(p)


def test_files_the_hold_list_grades_strong_are_not_tried_and_the_rest_are(lanes_db, stand_in, tmp_path):
    from arepo.arrivals import arrive_inbox
    from arepo.check import run_check
    folder = _dry_inbox(os.path.dirname(lanes_db), tmp_path)
    hold = _hold_file(folder, [["Inbox/b1.eml", "strong", "DOC0001"], ["Inbox/text.eml", "weak", "DOC0002"], ["Inbox/plain.pdf", "", ""],
                               ["Inbox/not there.eml", "strong", "DOC0003"]])
    con = connect(lanes_db)
    res = arrive_inbox(con, who="Hermes", hold=hold)
    c = res["counts"]
    assert c["held_back"] == 1 and c["taken"] == 7 and c["flagged"] == 0          # b1 held back, so b2 is no longer the odd one out
    rows = _report_rows(folder, res["report"])
    assert rows["Inbox/b1.eml"]["outcome"] == "held back" and rows["Inbox/b1.eml"]["document ids"] == ""
    assert rows["Inbox/b1.eml"]["reason"] == ("may already be in the record in another form (see the match report); "
                                              "left in the Inbox for Andy to settle")
    assert rows["Inbox/text.eml"]["outcome"] == "taken" and "match grade: weak" in rows["Inbox/text.eml"]["reason"]
    assert rows["Inbox/plain.pdf"]["outcome"] == "taken" and "match grade" not in rows["Inbox/plain.pdf"]["reason"]
    assert os.path.isfile(os.path.join(folder, "Inbox", "b1.eml")) and "b1" not in " ".join(os.listdir(os.path.join(folder, "Inbox", f"{arrivals.now()[:10]} arrivals")))
    assert "1 held back" in res["message"] and "b1" not in res["message"] and run_check(con)[1] == 0
    again = arrive_inbox(con, who="Hermes", hold=hold)["counts"]                     # still held on the next run, never tried
    assert again["held_back"] == 1 and again["taken"] == 0


def test_the_dry_run_honours_the_hold_list(lanes_db, stand_in, tmp_path):
    from arepo.arrivals import arrive_inbox
    folder = _dry_inbox(os.path.dirname(lanes_db), tmp_path)
    hold = _hold_file(folder, [["Inbox/b1.eml", "strong", ""], ["Inbox/office.eml", "possible", ""]])
    con = connect(lanes_db)
    dry = arrive_inbox(con, who="Hermes", dry_run=True, hold=hold)
    real = arrive_inbox(con, who="Hermes", hold=hold)["counts"]
    for key in ("held_back", "taken", "documents", "copies", "flagged", "kept_beside"):
        assert dry["counts"][key] == real[key], key
    rows = {r["file"]: r for r in dry["rows"]}
    assert dry["counts"]["held_back"] == 1 and rows["Inbox/b1.eml"]["outcome"] == "held back"
    assert "match grade: possible" in rows["Inbox/office.eml"]["reason"]


@pytest.mark.parametrize("what", ["missing", "no_file_column", "no_grade_column", "empty"])
def test_a_hold_list_that_cannot_be_used_stops_the_run_before_anything_is_done(lanes_db, stand_in, tmp_path, what):
    from arepo.arrivals import arrive_inbox
    folder = _dry_inbox(os.path.dirname(lanes_db), tmp_path)
    hold = {"missing": str(Path(folder).parent / "no such list.csv"),
            "no_file_column": _hold_file(folder, [["strong", "x"]], header=("grade", "candidate documents")),
            "no_grade_column": _hold_file(folder, [["Inbox/b1.eml", "x"]], header=("file", "candidate documents")),
            "empty": _hold_file(folder, [], header=())}[what]
    con = connect(lanes_db)
    before, docs = _tree(folder), con.execute("SELECT count(*) FROM documents").fetchone()[0]
    with pytest.raises(ArepoError, match="hold list.*Nothing was done"):
        arrive_inbox(con, who="Hermes", hold=hold)
    assert _tree(folder) == before and con.execute("SELECT count(*) FROM documents").fetchone()[0] == docs
    assert not os.path.exists(lanes_db + ".arrive-inbox.lock")


def test_the_command_takes_a_hold_list_and_says_how_many_were_held_back(lanes_db, stand_in, tmp_path, capsys):
    from arepo import cli
    folder = _dry_inbox(os.path.dirname(lanes_db), tmp_path)
    hold = _hold_file(folder, [["Inbox/b1.eml", "strong", ""]])
    assert cli.main(["arrive-inbox", "--db", lanes_db, "--who", "Hermes", "--dry-run", "--hold", hold]) == 0
    assert "Held back (listed as strong matches): 1." in capsys.readouterr().out.splitlines()
    assert cli.main(["arrive-inbox", "--db", lanes_db, "--who", "Hermes", "--hold", hold]) == 0
    assert "Held back (listed as strong matches), left in the Inbox: 1." in capsys.readouterr().out.splitlines()
    assert cli.main(["arrive-inbox", "--db", lanes_db, "--who", "Hermes", "--hold", hold + ".nope"]) != 0


# ------------------------------------------------------------------------------- item 5: two safety points
def test_a_different_file_saved_under_the_name_of_a_logged_copy_is_tried_not_passed_over(lanes_db):
    from arepo.arrivals import arrive_inbox
    from arepo.check import run_check
    folder = os.path.dirname(lanes_db)
    con = connect(lanes_db)
    _aged(_put_pdf(folder, "Inbox/served.pdf"))
    arrive(con, "Inbox/served.pdf", who="Hermes")
    for name in ("copy one.pdf", "copy two.pdf"):
        _aged(_put_pdf(folder, f"Inbox/{name}"))
    first = arrive_inbox(con, who="Hermes")["counts"]
    assert (first["copies"], first["taken"], first["looked_at"]) == (2, 0, 2)
    quiet = arrive_inbox(con, who="Hermes")["counts"]                                  # a real copy stays passed over
    assert (quiet["looked_at"], quiet["taken"], quiet["copies"]) == (0, 0, 0)
    _aged(_put_pdf(folder, "Inbox/copy two.pdf", b"%PDF-1.4 made up, quite a different file"))      # another file, under a copy's name
    again = arrive_inbox(con, who="Hermes")["counts"]
    assert (again["looked_at"], again["taken"], again["documents"], again["copies"]) == (1, 1, 1, 0)
    assert con.execute("SELECT count(*) FROM documents WHERE file_name = 'copy two.pdf'").fetchone()[0] == 1
    assert arrive_inbox(con, who="Hermes")["counts"]["looked_at"] == 0 and run_check(con)[1] == 0


def _two_files(folder):
    for n in ("a", "b", "c"):
        _aged(_put_pdf(folder, f"Inbox/{n}.pdf", f"%PDF-1.4 made up {n}".encode()))


def test_a_locked_record_is_retried_and_not_counted_as_the_files_failure(lanes_db, monkeypatch):
    import sqlite3
    from arepo.arrivals import arrive_inbox
    folder = os.path.dirname(lanes_db)
    _two_files(folder)
    monkeypatch.setattr(arrivals, "LOCK_WAIT", 0)
    real, calls = arrivals.arrive, []

    def sometimes_locked(con, rel, **k):
        calls.append(rel)
        if rel == "Inbox/b.pdf" and calls.count(rel) <= 2:
            raise sqlite3.OperationalError("database is locked")
        return real(con, rel, **k)
    monkeypatch.setattr(arrivals, "arrive", sometimes_locked)
    res = arrive_inbox(connect(lanes_db), who="Hermes")
    c = res["counts"]
    assert (c["taken"], c["failed"], c["stopped_early"]) == (3, 0, False) and calls.count("Inbox/b.pdf") == 3
    assert not os.path.exists(lanes_db + ".arrive-inbox-failed.json")


@pytest.mark.parametrize("words", ["database is locked", "database table is busy", "The Database Is LOCKED"])
def test_a_record_that_stays_locked_stops_the_run_at_once_and_says_why(lanes_db, monkeypatch, words):
    import sqlite3
    from arepo.arrivals import arrive_inbox
    folder = os.path.dirname(lanes_db)
    _two_files(folder)
    monkeypatch.setattr(arrivals, "LOCK_WAIT", 0)
    calls = []

    def always_locked(con, rel, **k):
        calls.append(rel)
        raise sqlite3.OperationalError(words)
    monkeypatch.setattr(arrivals, "arrive", always_locked)
    con = connect(lanes_db)
    res = arrive_inbox(con, who="Hermes")
    c = res["counts"]
    assert res["stopped_early"] is True and c["stopped_early"] is True and (c["failed"], c["taken"], c["not_tried"]) == (0, 0, 3)
    assert calls == ["Inbox/a.pdf"] * 4                                  # the first try and 3 more, on that one file only
    assert "another program is writing to the record" in res["message"] and "no Hillside chat is working" in res["message"]
    assert not con.in_transaction and not os.path.exists(lanes_db + ".arrive-inbox-failed.json")      # no file is remembered as having failed
    assert not os.path.exists(lanes_db + ".arrive-inbox.lock")
    rows = _report_rows(folder, res["report"])
    assert {r["outcome"] for r in rows.values()} == {"not tried"} and "locked" in rows["Inbox/a.pdf"]["reason"]


def test_another_database_error_is_still_that_files_failure(lanes_db, monkeypatch):
    import sqlite3
    from arepo.arrivals import arrive_inbox
    folder = os.path.dirname(lanes_db)
    _two_files(folder)
    monkeypatch.setattr(arrivals, "LOCK_WAIT", 0)

    def broken(con, rel, **k):
        raise sqlite3.OperationalError("no such table: nothing")
    monkeypatch.setattr(arrivals, "arrive", broken)
    c = arrive_inbox(connect(lanes_db), who="Hermes")["counts"]
    assert c["failed"] == 3 and c["stopped_early"] is True


# ------------------------------------------- the two halves together: the match report is the hold list (the builder's own test)
def test_the_match_report_feeds_the_hold_list_end_to_end(lanes_db, stand_in):
    """match-inbox-mail's report, given as it is to arrive-inbox --hold: the email the record may already hold stays in the
    Inbox, the other goes in, and the record is clean."""
    from test_mailmatch import SUBJECT, _doc, _mail as old_mail, _page, _put as put_old
    from arepo.arrivals import arrive_inbox
    from arepo.check import run_check
    from arepo.mailmatch import match_inbox_mail
    folder = os.path.dirname(lanes_db)
    con = connect(lanes_db)
    d = _doc(con, 1)
    _page(con, 1, d, "a printout.pdf", f"Subject: {SUBJECT}\nSent: 10 November 2026\nNothing here is real.", link="name")
    red_made_up = run_check(con)[1]            # the made-up printout and its text were put in outside Arepo: that red is the test's own
    assert red_made_up == 3
    put_old(folder, "Inbox/seen before.eml", old_mail(SUBJECT))
    put_old(folder, "Inbox/brand new.eml", old_mail("Stairwell lighting schedule for winter"))
    report = match_inbox_mail(con)["report"]
    hold = os.path.join(folder, *report.split("/"))
    had = con.execute("SELECT count(*) FROM documents").fetchone()[0]
    dry = arrive_inbox(con, who="Hermes", dry_run=True, hold=hold)["counts"]
    assert dry["held_back"] == 1 and dry["taken"] == 1
    c = arrive_inbox(con, who="Hermes", hold=hold)["counts"]
    assert c["held_back"] == 1 and c["taken"] == 1 and c["failed"] == 0
    assert os.path.isfile(os.path.join(folder, "Inbox", "seen before.eml"))
    assert con.execute("SELECT count(*) FROM documents").fetchone()[0] == had + 1      # the one new email, and nothing else
    assert run_check(con)[1] == red_made_up    # the run itself added nothing wrong


# ------------------------------------------- small pictures stay beside their email (Andy, 18 November 2026: "i dont really want
# the small pictures in")
def test_a_small_picture_in_an_email_is_kept_beside_it_and_is_not_made_a_document(lanes_db, stand_in):
    from arepo.arrivals import arrive, arrive_inbox
    from arepo.check import run_check
    from arepo.filing import inbox_left
    folder = os.path.dirname(lanes_db)
    _mail(folder, name="pics.eml", subject="Two pictures", mid="<pics@example.com>",
          attachments=[_png_att("logo.png", "red"), _noisy_png_att("big.png")])
    con = connect(lanes_db)
    had = con.execute("SELECT count(*) FROM documents").fetchone()[0]
    res = arrive(con, "Inbox/pics.eml", who="Hermes")
    assert len(res["in_tray"]) == 2 and con.execute("SELECT count(*) FROM documents").fetchone()[0] == had + 2      # the email and the big picture
    assert not any("logo" in d["file"] for d in res["in_tray"]) and any("big" in d["file"] for d in res["in_tray"])
    (n,) = res["not_taken"]
    assert n["file"] == "pics attachment logo.png" and "small picture" in n["why"] and "kept beside the email" in n["why"]
    assert res["kept_beside"] == [{"file": "pics attachment logo.png", "group": "small_picture"}]
    (kept,) = [l for l in _logs(con) if l.get("kept_beside")][-1]["kept_beside"]
    assert kept["at"].endswith("pics attachment logo.png") and os.path.isfile(os.path.join(folder, *kept["at"].split("/")))   # still on disk, logged
    assert run_check(con)[1] == 0
    assert not [r for r in inbox_left(con)["items"] if "logo" in r["file"] and r["what"] == "not in the record"]     # known, not nagged about
    # a small picture that arrives on its own (not inside an email) is still taken: Andy put it there himself
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), "blue").save(buf, "PNG")
    p = Path(folder) / "Inbox" / "on its own.png"
    p.write_bytes(buf.getvalue())
    assert len(arrive(con, "Inbox/on its own.png", who="Hermes")["in_tray"]) == 1
    # and the whole-Inbox run counts it
    _mail(folder, name="pics2.eml", subject="Another small picture", mid="<pics2@example.com>", attachments=[_png_att("badge.png", "green")])
    os.utime(Path(folder) / "Inbox" / "pics2.eml", (time.time() - 3600,) * 2)
    c = arrive_inbox(con, who="Hermes")["counts"]
    assert c["kept_beside"]["small_picture"] == 1 and c["documents"] == 1 and c["failed"] == 0
