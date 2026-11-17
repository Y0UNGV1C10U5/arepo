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
