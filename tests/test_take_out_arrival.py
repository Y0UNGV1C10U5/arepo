"""R101, the use that must work: a document an email's arrival put in the intake tray, unread, can be taken out of view by its
document id, and everything about the tray and the Inbox then behaves as if it weren't waiting, without a file moving.
Made-up files only."""
import email.message
import hashlib
import os
import shutil
import time

import pytest

from arepo import arrivals
from arepo.arrivals import arrive_inbox
from arepo.check import run_check
from arepo.cli import main
from arepo.db import ArepoError, connect
from arepo.filing import inbox_left
from arepo.hidden import hidden_ids, preview, take_out, bring_back
from arepo.intake import start, tray
from arepo.movein import move_in
from arepo.search import search

MAKERS = ("soffice", "libreoffice", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "wkhtmltopdf")
pytestmark = pytest.mark.skipif(not any(shutil.which(m) for m in MAKERS) or not shutil.which("pdftotext"),
                                reason="needs a program that makes PDFs (LibreOffice, Chrome or wkhtmltopdf) and Poppler")
WHY = "Andy asked for it to go out of view: it arrived by mistake."


def _tree(folder) -> dict:
    out = {}
    for d, _, fs in os.walk(folder):
        for f in fs:
            p = os.path.join(d, f)
            if not f.endswith(".db") and "-wal" not in f and "-shm" not in f:
                out[os.path.relpath(p, folder)] = hashlib.sha256(open(p, "rb").read()).hexdigest()
    return out


def test_an_arrived_unread_document_goes_out_of_view_and_comes_back_as_it_was(lanes_db, monkeypatch):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    monkeypatch.setenv("AREPO_DB", lanes_db)
    folder = os.path.dirname(lanes_db)
    m = email.message.EmailMessage()
    m["From"], m["To"], m["Date"], m["Subject"] = ("Harbour Office <office@example.com>", "Tenant <tenant@example.com>",
                                                    "Tue, 10 Nov 2026 09:15:00 -0800", "Zqquay mooring notice")
    m.set_content("The zqquay mooring fee changes on Friday. Nothing here is real.")
    os.makedirs(os.path.join(folder, "Inbox"), exist_ok=True)
    eml = os.path.join(folder, "Inbox", "zqquay notice.eml")
    with open(eml, "wb") as f:
        f.write(bytes(m))
    os.utime(eml, (time.time() - 3600,) * 2)
    arrive_inbox(con, who="Hermes")
    doc = tray(con)["waiting"]
    assert len(doc) == 1
    doc_id = doc[0]["doc_id"]
    left_before, tray_before = inbox_left(con, look_for_missing=False), tray(con)
    assert any(d.get("doc_id") == doc_id for d in left_before["items"])
    files = _tree(folder)

    # out of view, by its document id
    fp = preview(con, [doc_id])["preview_sha256"]
    take_out(con, [doc_id], who="Andy", why=WHY, preview_sha256=fp)
    assert doc_id in hidden_ids(con)
    assert tray(con) == {**tray_before, "waiting": []}
    left = inbox_left(con, look_for_missing=False)
    assert all(d.get("doc_id") != doc_id for d in left["items"])
    assert "zqquay" not in str(left).lower() and left["counts"]["not_in_the_record"] == 0      # its file isn't called unknown either
    assert search(con, "zqquay") == []
    with pytest.raises(ArepoError, match="taken out of view"):
        start(con, doc_id, who="Hermes")
    assert run_check(connect(lanes_db))[1] == 0
    assert _tree(folder) == files                                                              # nothing on disk moved or changed

    # a later run does not put the same file in again: it is still known by its fingerprint, as a copy
    docs = con.execute("SELECT count(*) FROM documents").fetchone()[0]
    again = arrive_inbox(con, who="Hermes")
    assert again["counts"]["documents"] == 0 and con.execute("SELECT count(*) FROM documents").fetchone()[0] == docs
    assert tray(con)["waiting"] == []
    assert run_check(connect(lanes_db))[1] == 0

    # and bringing it back puts it in the tray as it was
    bring_back(con, doc_id, who="Andy", why="Andy changed his mind: it is needed after all.")
    assert doc_id not in hidden_ids(con)
    assert tray(con) == tray_before
    assert any(d.get("doc_id") == doc_id for d in inbox_left(con, look_for_missing=False)["items"])
    assert run_check(connect(lanes_db))[1] == 0
    assert _tree(folder) == {**files, **{k: v for k, v in _tree(folder).items() if k not in files}}  # only reports may be new
