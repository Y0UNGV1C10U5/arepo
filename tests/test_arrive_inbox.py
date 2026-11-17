"""R116: 'arepo arrive-inbox' puts everything waiting in the Inbox into the tray in one go, with no AI. Made-up files only."""
import csv
import email.message
import io
import os
import shutil
import time

import pytest

from arepo import arrivals
from arepo.arrivals import arrive_inbox
from arepo.check import run_check
from arepo.db import connect
from arepo.intake import tray

MAKERS = ("soffice", "libreoffice", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "wkhtmltopdf")
needs_a_maker = pytest.mark.skipif(not any(shutil.which(m) for m in MAKERS) or not shutil.which("pdftotext"),
                                   reason="needs a program that makes PDFs (LibreOffice, Chrome or wkhtmltopdf) and Poppler")
OLD = time.time() - 3600


def _put(folder, rel, data, age=OLD):
    p = os.path.join(folder, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    os.utime(p, (age, age))
    return p


def _mail(subject):
    m = email.message.EmailMessage()
    m["From"], m["To"], m["Date"], m["Subject"] = "Manager <manager@example.com>", "Tenant <tenant@example.com>", "Tue, 10 Nov 2026 09:15:00 -0800", subject
    m.set_content(f"{subject}. Nothing here is real.")
    return bytes(m)


def _png(shade="white"):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), shade).save(buf, "PNG")
    return buf.getvalue()


def _pdf_bytes():
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.drawString(72, 700, "A MADE-UP NOTICE. Nothing here is real.")
    c.showPage()
    c.save()
    return buf.getvalue()


def _snapshot(folder):
    """(size, mtime) of every file in the case folder except the record itself."""
    out = {}
    for d, _, fs in os.walk(folder):
        for f in fs:
            if f.startswith("lanes.db"):
                continue
            p = os.path.join(d, f)
            st = os.stat(p)
            out[os.path.relpath(p, folder)] = (st.st_size, st.st_mtime_ns)
    return out


def _mixed(db, tmp_path):
    folder = os.path.dirname(db)
    _put(folder, "Inbox/mail A.eml", _mail("Boiler inspection"))
    _put(folder, "Inbox/mail A copy.eml", _mail("Boiler inspection"))        # the same email under a second name
    _put(folder, "Inbox/mail B.eml", _mail("Rent receipt"))
    _put(folder, "Inbox/a made-up letter.pdf", _pdf_bytes())
    _put(folder, "Inbox/photo.png", _png())
    _put(folder, "Inbox/letter.docx", b"PK\x03\x04 not really a word file")
    _put(folder, "Inbox/clip.mov", b"not really a recording")
    _put(folder, "Inbox/note.txt", "A made-up note.")
    _put(folder, "Inbox/fresh.txt", "Still being written.", age=time.time())
    _put(folder, "Inbox/2026-11-01 arrivals/old.txt", "left over from an arrival that failed")
    _put(folder, "Inbox/My sorted/thing.txt", "A made-up thing the owner put in a folder.")
    delivery = tmp_path / "a delivery"
    _put(str(delivery), "from them.txt", "Made-up delivered words.")
    from arepo.receive import receive
    receive(db, str(delivery), folder, batch="MADE-UP DELIVERY", keep_in="Inbox/MADE-UP DELIVERY", who="test")
    return folder


def _rows(folder, rel):
    with open(os.path.join(folder, *rel.split("/")), newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


@needs_a_maker
def test_a_mixed_inbox_goes_in_the_tray_in_one_go(lanes_db, tmp_path):
    folder = _mixed(lanes_db, tmp_path)
    con = connect(lanes_db)
    docs_before = con.execute("SELECT count(*) FROM documents").fetchone()[0]
    waiting_before = len(tray(con)["waiting"])
    before = _snapshot(folder)
    t0 = time.perf_counter()
    res = arrive_inbox(con, who="Hermes")
    took = time.perf_counter() - t0
    print(f"\nARRIVE-INBOX: {took:.1f} s for 6 arrivals ({took / 6:.1f} s each)")
    c = res["counts"]
    assert c["looked_at"] == 11 and c["taken"] == 6 and c["documents"] == 6
    assert (c["same_file"], c["office_file"], c["recording"], c["unreadable_kind"], c["name_used"], c["no_maker"], c["other"]) == (1, 1, 1, 0, 0, 0, 0)
    assert (c["left_alone"], c["still_arriving"], c["failed"], c["not_tried"], c["stopped_early"]) == (1, 1, 0, 0, False)
    assert not any(n in res["message"] for n in ("mail A", "made-up letter", "letter.docx", "old.txt")) and not any(isinstance(v, str) for v in c.values())
    # the tray holds the six new documents, and the record's own check is clean
    waiting = tray(con)["waiting"]
    assert len(waiting) - waiting_before == 6 and con.execute("SELECT count(*) FROM documents").fetchone()[0] - docs_before == 6
    assert "email 'Boiler inspection'" in " ".join(w["source_location"] for w in waiting)
    assert run_check(con)[1] == 0
    # the report: one row per file
    assert res["report"].startswith("Outputs/arrive-inbox ") and res["report"].endswith(".csv")
    rows = _rows(folder, res["report"])
    assert len(rows) == 11 and set(rows[0]) == {"file", "outcome", "document ids", "reason"}
    by = {r["file"]: r for r in rows}
    assert by["Inbox/mail B.eml"]["outcome"] == "taken" and by["Inbox/mail B.eml"]["document ids"].startswith("DOC")
    assert by["Inbox/letter.docx"]["outcome"] == "refused" and "office file" in by["Inbox/letter.docx"]["reason"]
    assert by["Inbox/clip.mov"]["outcome"] == "refused" and "recording" in by["Inbox/clip.mov"]["reason"]
    assert by["Inbox/2026-11-01 arrivals/old.txt"]["outcome"] == "left alone"
    assert by["Inbox/fresh.txt"]["outcome"] == "still arriving"
    assert sorted(r["outcome"] for r in rows).count("refused") == 3
    assert [r["file"] for r in rows] == sorted(r["file"] for r in rows)
    # nothing that was there is changed or gone; the delivery and the working folder are as they were
    after = _snapshot(folder)
    assert all(after.get(k) == v for k, v in before.items())
    assert os.listdir(os.path.join(folder, "Inbox", "2026-11-01 arrivals")) == ["old.txt"]
    assert sorted(os.listdir(os.path.join(folder, "Inbox", "MADE-UP DELIVERY"))) == before_names(before, "Inbox/MADE-UP DELIVERY")
    assert os.path.isfile(os.path.join(folder, "Inbox", "mail A.eml"))      # originals are kept


def before_names(before, prefix):
    return sorted(os.path.basename(k) for k in before if k.startswith(prefix + "/"))


@needs_a_maker
def test_running_it_again_takes_nothing_new(lanes_db, tmp_path):
    folder = _mixed(lanes_db, tmp_path)
    con = connect(lanes_db)
    arrive_inbox(con, who="Hermes")
    docs = con.execute("SELECT count(*) FROM documents").fetchone()[0]
    again = arrive_inbox(con, who="Hermes")
    c = again["counts"]
    assert c["taken"] == 0 and c["documents"] == 0 and con.execute("SELECT count(*) FROM documents").fetchone()[0] == docs
    # the refused ones are refused again; the same email's copy is still the same file
    assert c["office_file"] == 1 and c["recording"] == 1 and c["same_file"] == 1 and c["failed"] == 0
    assert run_check(con)[1] == 0
    assert len(os.listdir(os.path.join(folder, "Outputs"))) == 2             # a new report each time, never over the first


@needs_a_maker
def test_a_dry_run_changes_nothing(lanes_db, tmp_path):
    folder = _mixed(lanes_db, tmp_path)
    con = connect(lanes_db)
    before = _snapshot(folder)
    audit_before = con.execute("SELECT count(*) FROM audit").fetchone()[0]
    docs_before = con.execute("SELECT count(*) FROM documents").fetchone()[0]
    res = arrive_inbox(con, who="Hermes", dry_run=True)
    c = res["counts"]
    assert c["looked_at"] == 11 and c["would_try"] == 7 and c["office_file"] == 1 and c["recording"] == 1
    assert c["left_alone"] == 1 and c["still_arriving"] == 1 and res["report"] is None and res["dry_run"] is True
    assert _snapshot(folder) == before and not os.path.exists(os.path.join(folder, "Outputs"))
    assert con.execute("SELECT count(*) FROM audit").fetchone()[0] == audit_before
    assert con.execute("SELECT count(*) FROM documents").fetchone()[0] == docs_before


@needs_a_maker
def test_limit_stops_after_that_many_and_the_rest_are_not_tried(lanes_db, tmp_path):
    folder = _mixed(lanes_db, tmp_path)
    con = connect(lanes_db)
    res = arrive_inbox(con, who="Hermes", limit=2)
    c = res["counts"]
    # 9 files are tried in name order ("My sorted/thing.txt", then "a made-up letter.pdf"... are first); two are tried, seven wait
    assert c["taken"] + c["same_file"] + c["office_file"] + c["recording"] == 2 and c["not_tried"] == 7 and c["stopped_early"] is False
    rows = _rows(folder, res["report"])
    assert sum(r["outcome"] == "not tried" for r in rows) == 7
    more = arrive_inbox(con, who="Hermes")                                  # carrying on later finishes the job
    assert more["counts"]["not_tried"] == 0 and run_check(con)[1] == 0
    assert more["counts"]["taken"] + c["taken"] == 6


@needs_a_maker
def test_one_unexpected_failure_does_not_stop_the_rest_and_three_do(lanes_db, tmp_path, monkeypatch):
    folder = _mixed(lanes_db, tmp_path)
    con = connect(lanes_db)
    real = arrivals.page_to_pdf

    def boom(markup, name):
        if name.startswith("note"):
            raise RuntimeError("the PDF program fell over")
        return real(markup, name)
    monkeypatch.setattr(arrivals, "page_to_pdf", boom)
    res = arrive_inbox(con, who="Hermes")
    c = res["counts"]
    assert c["failed"] == 1 and c["taken"] == 5 and c["stopped_early"] is False and c["not_tried"] == 0
    rows = {r["file"]: r for r in _rows(folder, res["report"])}
    assert rows["Inbox/note.txt"]["outcome"] == "failed" and "RuntimeError" in rows["Inbox/note.txt"]["reason"]
    assert not con.in_transaction and run_check(con)[1] == 0
    # three failures stop the run
    for i in range(5):
        _put(folder, f"Inbox/z{i}.txt", f"made-up words number {i}")
    monkeypatch.setattr(arrivals, "page_to_pdf", lambda markup, name: (_ for _ in ()).throw(RuntimeError("fell over")))
    res = arrive_inbox(con, who="Hermes")
    c = res["counts"]
    assert c["failed"] == 3 and c["stopped_early"] is True and c["not_tried"] == 3 and res["report"]
    assert _rows(folder, res["report"])[-1]["outcome"] == "not tried"
    assert run_check(con)[1] == 0


@needs_a_maker
def test_what_the_source_says_and_who_did_it(lanes_db, tmp_path):
    folder = os.path.dirname(lanes_db)
    _put(folder, "Inbox/one.txt", "made-up words")
    con = connect(lanes_db)
    arrive_inbox(con, who="Hermes")
    src = tray(con)["waiting"][-1]["source_location"]
    assert "found in the case folder's Inbox" in src and "arepo arrive-inbox" in src
    _put(folder, "Inbox/two.txt", "more made-up words")
    arrive_inbox(con, who="Hermes", source="from the owner's old mail folder")
    assert "from the owner's old mail folder" in tray(con)["waiting"][-1]["source_location"]
    with pytest.raises(Exception, match="who"):
        arrive_inbox(con, who=" ")


def test_the_command_is_there_and_exits_1_when_it_stopped_early(lanes_db, capsys, monkeypatch):
    from arepo import cli
    folder = os.path.dirname(lanes_db)
    _put(folder, "Inbox/one.txt", "made-up words")
    assert cli.main(["arrive-inbox", "--db", lanes_db, "--who", "Hermes", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "Would try 1" in out and "one.txt" not in out
    monkeypatch.setattr(arrivals, "page_to_pdf", lambda markup, name: (_ for _ in ()).throw(RuntimeError("fell over")))
    for i in range(4):
        _put(folder, f"Inbox/z{i}.txt", f"made-up words number {i}")
    assert cli.main(["arrive-inbox", "--db", lanes_db, "--who", "Hermes"]) == 1
    assert "Outputs/arrive-inbox " in capsys.readouterr().out
