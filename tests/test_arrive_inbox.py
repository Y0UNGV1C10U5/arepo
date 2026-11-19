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


@pytest.fixture(autouse=True)
def _a_slow_machine_does_not_age_the_fresh_file(monkeypatch):
    """R126: arrive-inbox leaves a file changed in the last 2 minutes alone ('still arriving'). _mixed() writes fresh.txt 'now' and
    expects it to be left alone by every run in the test; on a loaded machine a test can take more than 2 minutes, fresh.txt
    ages past the window, and a later run takes it. The window here is 30 minutes: fresh.txt (just now) is inside it, and the
    other files (an hour old) are outside it, however slow the run. The real window (120 s) is untouched."""
    monkeypatch.setattr(arrivals, "STILL_ARRIVING", 1800)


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
    res = arrive_inbox(con, folders=True, who="Hermes")
    took = time.perf_counter() - t0
    print(f"\nARRIVE-INBOX: {took:.1f} s for 6 arrivals ({took / 6:.1f} s each)")
    c = res["counts"]
    assert c["looked_at"] == 11 and c["taken"] == 6 and c["documents"] == 6
    assert (c["copies"], c["office_file"], c["recording"], c["unreadable_kind"], c["name_used"], c["no_maker"], c["other"]) == (1, 1, 1, 0, 0, 0, 0)
    assert (c["documents_before"], c["documents_after"], res["adds_up"]) == (docs_before, docs_before + 6, True)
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
    assert sorted(r["outcome"] for r in rows).count("refused") == 2 and [r["outcome"] for r in rows].count("copy") == 1
    assert os.path.exists(lock_of(lanes_db)) is False
    assert [r["file"] for r in rows] == sorted(r["file"] for r in rows)
    # nothing that was there is changed or gone; the delivery and the working folder are as they were
    after = _snapshot(folder)
    assert all(after.get(k) == v for k, v in before.items())
    assert os.listdir(os.path.join(folder, "Inbox", "2026-11-01 arrivals")) == ["old.txt"]
    assert sorted(os.listdir(os.path.join(folder, "Inbox", "MADE-UP DELIVERY"))) == before_names(before, "Inbox/MADE-UP DELIVERY")
    assert os.path.isfile(os.path.join(folder, "Inbox", "mail A.eml"))      # originals are kept


def _why(res, folder):
    """What a failing assertion should print: the run's counts and every report row (R126)."""
    rows = _rows(folder, res["report"]) if res.get("report") else []
    return f"counts={res['counts']}\n" + "\n".join(f"  {r['file']} | {r['outcome']} | {r['reason']}" for r in rows)


def lock_of(db):
    return db + ".arrive-inbox.lock"


def before_names(before, prefix):
    return sorted(os.path.basename(k) for k in before if k.startswith(prefix + "/"))


@needs_a_maker
def test_running_it_again_takes_nothing_new(lanes_db, tmp_path):
    folder = _mixed(lanes_db, tmp_path)
    con = connect(lanes_db)
    first = arrive_inbox(con, folders=True, who="Hermes")
    docs = con.execute("SELECT count(*) FROM documents").fetchone()[0]
    again = arrive_inbox(con, folders=True, who="Hermes")
    c = again["counts"]
    why = "second run: " + _why(again, folder) + "\nfirst run: " + _why(first, folder)
    assert c["taken"] == 0 and c["documents"] == 0 and con.execute("SELECT count(*) FROM documents").fetchone()[0] == docs, why
    # the refused ones are refused again. The same email's copy was written down as a copy by the first run (the arrival fixes,
    # R116), so the Inbox listing no longer calls it a file the record doesn't know and this run doesn't look at it again.
    assert c["office_file"] == 1 and c["recording"] == 1 and c["copies"] == 0 and c["failed"] == 0, why
    from arepo.filing import inbox_left
    assert inbox_left(con, look_for_missing=False)["counts"].get("copies") == 1
    assert run_check(con)[1] == 0
    assert len(os.listdir(os.path.join(folder, "Outputs"))) == 2             # a new report each time, never over the first


@needs_a_maker
def test_a_dry_run_changes_nothing(lanes_db, tmp_path):
    folder = _mixed(lanes_db, tmp_path)
    con = connect(lanes_db)
    before = _snapshot(folder)
    audit_before = con.execute("SELECT count(*) FROM audit").fetchone()[0]
    docs_before = con.execute("SELECT count(*) FROM documents").fetchone()[0]
    res = arrive_inbox(con, folders=True, who="Hermes", dry_run=True)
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
    res = arrive_inbox(con, folders=True, who="Hermes", limit=2)
    c = res["counts"]
    # 9 files are tried in name order ("My sorted/thing.txt", then "a made-up letter.pdf"... are first); two are tried, seven wait
    assert c["taken"] + c["copies"] + c["office_file"] + c["recording"] == 2 and c["not_tried"] == 7 and c["stopped_early"] is False, _why(res, folder)
    rows = _rows(folder, res["report"])
    assert sum(r["outcome"] == "not tried" for r in rows) == 7
    more = arrive_inbox(con, folders=True, who="Hermes")                                  # carrying on later finishes the job
    why = "first: " + _why(res, folder) + "\ncarry-on: " + _why(more, folder)
    assert more["counts"]["not_tried"] == 0 and run_check(con)[1] == 0, why
    assert more["counts"]["taken"] + c["taken"] == 6, why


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
    res = arrive_inbox(con, folders=True, who="Hermes")
    c = res["counts"]
    assert c["failed"] == 1 and c["taken"] == 5 and c["stopped_early"] is False and c["not_tried"] == 0
    rows = {r["file"]: r for r in _rows(folder, res["report"])}
    assert rows["Inbox/note.txt"]["outcome"] == "failed" and "RuntimeError" in rows["Inbox/note.txt"]["reason"]
    assert not con.in_transaction and run_check(con)[1] == 0
    # three failures stop the run
    for i in range(5):
        _put(folder, f"Inbox/z{i}.txt", f"made-up words number {i}")
    monkeypatch.setattr(arrivals, "page_to_pdf", lambda markup, name: (_ for _ in ()).throw(RuntimeError("fell over")))
    res = arrive_inbox(con, folders=True, who="Hermes")
    c = res["counts"]
    assert c["failed"] == 3 and c["stopped_early"] is True and c["not_tried"] == 2 and c["failed_before"] == 1 and res["report"]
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


# ------------------------------------------------------------------------------------------------ the design review's additions
@needs_a_maker
def test_only_one_run_at_a_time_and_a_dead_runs_lock_is_taken_over(lanes_db):
    from arepo.db import ArepoError
    folder = os.path.dirname(lanes_db)
    _put(folder, "Inbox/one.txt", "made-up words")
    con = connect(lanes_db)
    with open(lock_of(lanes_db), "w") as f:
        f.write(f"{os.getpid()} 2026-11-17T10:00:00+00:00\n")                   # a run that is going (this very process)
    with pytest.raises(ArepoError, match="already running"):
        arrive_inbox(con, who="Hermes")
    assert os.path.exists(lock_of(lanes_db)) and not any(w["file_name"].startswith("one") for w in tray(con)["waiting"])   # nothing was done
    dead = os.fork() if hasattr(os, "fork") else 0
    if dead == 0:
        os._exit(0)
    os.waitpid(dead, 0)
    with open(lock_of(lanes_db), "w") as f:
        f.write(f"{dead} 2026-11-17T10:00:00+00:00\n")                           # a run that is gone
    res = arrive_inbox(con, who="Hermes")
    assert "taken over" in res["note"] and res["counts"]["taken"] == 1 and not os.path.exists(lock_of(lanes_db))
    assert any(r["outcome"] == "note" and "taken over" in r["reason"] for r in _rows(folder, res["report"]))


@needs_a_maker
def test_the_lock_is_let_go_when_the_run_blows_up(lanes_db, monkeypatch):
    folder = os.path.dirname(lanes_db)
    _put(folder, "Inbox/one.txt", "made-up words")
    monkeypatch.setattr(arrivals, "_new_file", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        arrive_inbox(connect(lanes_db), who="Hermes")
    assert not os.path.exists(lock_of(lanes_db))


@needs_a_maker
def test_a_failed_file_is_remembered_and_left_until_retry(lanes_db, monkeypatch):
    folder = os.path.dirname(lanes_db)
    _put(folder, "Inbox/bad.txt", "made-up words")
    con = connect(lanes_db)
    real = arrivals.page_to_pdf
    monkeypatch.setattr(arrivals, "page_to_pdf", lambda m, n: (_ for _ in ()).throw(RuntimeError("fell over")))
    assert arrive_inbox(con, who="Hermes")["counts"]["failed"] == 1
    assert os.path.isfile(lanes_db + ".arrive-inbox-failed.json")
    monkeypatch.setattr(arrivals, "page_to_pdf", real)                          # fixed, but the file hasn't changed: still left
    res = arrive_inbox(con, who="Hermes")
    assert res["counts"]["failed_before"] == 1 and res["counts"]["taken"] == 0 and res["counts"]["failed"] == 0
    assert _rows(folder, res["report"])[0]["outcome"] == "failed before"
    res = arrive_inbox(con, who="Hermes", retry=True)
    assert res["counts"]["taken"] == 1 and res["counts"]["failed_before"] == 0
    import json
    assert json.load(open(lanes_db + ".arrive-inbox-failed.json")) == []


@needs_a_maker
def test_a_refusal_in_plain_words_is_not_remembered_as_a_failure(lanes_db):
    folder = os.path.dirname(lanes_db)
    _put(folder, "Inbox/letter.docx", b"PK\x03\x04 made up")
    con = connect(lanes_db)
    for _ in range(2):
        assert arrive_inbox(con, who="Hermes")["counts"]["office_file"] == 1
    assert not os.path.exists(lanes_db + ".arrive-inbox-failed.json")


def test_a_result_that_says_copy_of_or_puts_nothing_in_is_counted_as_it_should_be(lanes_db, monkeypatch):
    folder = os.path.dirname(lanes_db)
    for n in ("a", "b", "c", "d"):
        _put(folder, f"Inbox/{n}.txt", f"made-up words {n}")
    answers = {"Inbox/a.txt": {"in_tray": [], "not_taken": [], "copy_of": {"original": "Inbox/x.eml"}},
               "Inbox/b.txt": {"in_tray": [], "not_taken": [{"file": "b", "why": "Stop: that's the same file as DOC0001 (x), by fingerprint."}]},
               "Inbox/c.txt": {"in_tray": [], "not_taken": [{"file": "c", "why": "something odd"}]}}

    def fake(con, rel, **k):
        if rel == "Inbox/d.txt":
            raise arrivals.ArepoError("Stop: d.txt is the same file, by fingerprint, as one that already arrived.")
        return answers[rel]
    monkeypatch.setattr(arrivals, "arrive", fake)
    res = arrive_inbox(connect(lanes_db), who="Hermes")
    c = res["counts"]
    assert (c["copies"], c["other"], c["failed"], c["taken"]) == (3, 1, 0, 0)
    rows = {r["file"]: r for r in _rows(folder, res["report"])}
    assert rows["Inbox/a.txt"]["outcome"] == "copy" and rows["Inbox/d.txt"]["outcome"] == "copy"
    assert rows["Inbox/c.txt"]["outcome"] == "refused" and "nothing could go in" in rows["Inbox/c.txt"]["reason"] and "something odd" in rows["Inbox/c.txt"]["reason"]


def test_ctrl_c_and_sigterm_stop_between_files_with_the_report_written_and_the_lock_gone(lanes_db, monkeypatch):
    import signal
    folder = os.path.dirname(lanes_db)
    for n in range(4):
        _put(folder, f"Inbox/f{n}.txt", f"made-up words {n}")
    seen = []

    def interrupted(con, rel, **k):
        seen.append(rel)
        raise KeyboardInterrupt
    monkeypatch.setattr(arrivals, "arrive", interrupted)
    res = arrive_inbox(connect(lanes_db), who="Hermes")
    assert res["stopped_early"] and len(seen) == 1 and res["counts"]["not_tried"] == 4 and not os.path.exists(lock_of(lanes_db))
    assert [r["outcome"] for r in _rows(folder, res["report"])] == ["not tried"] * 4

    def termed(con, rel, **k):
        seen.append(rel)
        os.kill(os.getpid(), signal.SIGTERM)
        return {"in_tray": [], "not_taken": [], "copy_of": {"original": "x"}}
    seen.clear()
    monkeypatch.setattr(arrivals, "arrive", termed)
    res = arrive_inbox(connect(lanes_db), who="Hermes")
    assert res["stopped_early"] and len(seen) == 1 and res["counts"]["copies"] == 1 and res["counts"]["not_tried"] == 3
    assert not os.path.exists(lock_of(lanes_db)) and signal.getsignal(signal.SIGTERM) is not None


def test_documents_that_do_not_add_up_are_said_loudly_and_the_command_exits_1(lanes_db, monkeypatch, capsys):
    from arepo import cli
    folder = os.path.dirname(lanes_db)
    _put(folder, "Inbox/a.txt", "made-up words")

    def liar(con, rel, **k):
        con.execute("BEGIN IMMEDIATE")
        con.execute("UPDATE documents SET file_name = file_name")
        con.commit()
        return {"in_tray": [{"doc_id": "DOC9999", "file": "x"}], "not_taken": []}
    monkeypatch.setattr(arrivals, "arrive", liar)
    assert cli.main(["arrive-inbox", "--db", lanes_db, "--who", "Hermes"]) == 1
    assert "DO NOT ADD UP" in capsys.readouterr().out


@needs_a_maker
def test_fifty_emails_in_batches_the_counts_add_up_and_the_record_is_clean(lanes_db, capsys):
    from arepo import cli
    folder = os.path.dirname(lanes_db)
    for i in range(46):
        _put(folder, f"Inbox/mail {i:02d}.eml", _mail(f"Made-up message number {i}"))
    _put(folder, "Inbox/mail 46 same as 00.eml", _mail("Made-up message number 0"))                 # byte-identical to mail 00
    _put(folder, "Inbox/mail 47 with photo.eml", _mail_with(_png("red"), "photo.png", "image", "png"))
    _put(folder, "Inbox/mail 48 with email.eml", _mail_with(_mail("An email attached to an email"), "inner.eml", "message", "rfc822"))
    _put(folder, "Inbox/mail 49 with note.eml", _mail_with(b"made-up notes", "notes.txt", "text", "plain"))
    _put(folder, "Inbox/zz letter.docx", b"PK\x03\x04 made up")
    _put(folder, "Inbox/zz clip.mov", b"made up")
    con = connect(lanes_db)
    before = con.execute("SELECT count(*) FROM documents").fetchone()[0]
    lines = []
    res = arrive_inbox(con, who="Hermes", progress=lines.append)
    c = res["counts"]
    after = con.execute("SELECT count(*) FROM documents").fetchone()[0]
    assert c["looked_at"] == 52 and c["copies"] == 1 and c["office_file"] == 1 and c["recording"] == 1 and c["failed"] == 0
    assert c["taken"] == 49 and c["documents"] >= 49 + 2 and after - before == c["documents"] and res["adds_up"]
    assert len(lines) == 2 and lines[0].startswith("Batch 1: 50 of 52") and lines[1].startswith("Batch 2: 52 of 52")
    assert "mail" not in " ".join(lines)
    assert run_check(con)[1] == 0
    again = arrive_inbox(con, who="Hermes")["counts"]
    assert again["taken"] == 0 and again["documents"] == 0 and run_check(con)[1] == 0


def _mail_with(data, filename, maintype, subtype):
    m = email.message.EmailMessage()
    m["From"], m["To"], m["Subject"] = "Manager <manager@example.com>", "Tenant <tenant@example.com>", f"Made-up message with {filename}"
    m.set_content("See the attachment. Nothing here is real.")
    m.add_attachment(data, maintype=maintype, subtype=subtype, **({"filename": filename} if maintype != "message" else {}),
                     **({} if maintype != "message" else {}))
    return bytes(m)



# ------------------------------------------------------- folders inside the Inbox are left alone unless asked for (Hermes)
@needs_a_maker
def test_files_in_a_folder_inside_the_inbox_are_left_alone_unless_folders_is_asked_for(lanes_db, tmp_path, capsys):
    """Andy, 17 November 2026 (card fjq0qr): the one-go step leaves the folders in the Inbox alone. Whether the record knows a
    folder as a delivery or not, a file inside any folder in the Inbox isn't taken; only files loose at the top are."""
    from arepo import cli
    folder = _mixed(lanes_db, tmp_path)
    _put(folder, "Inbox/MADE-UP BACKUP/deeper/old mail.eml", _mail("An old made-up email"))
    con = connect(lanes_db)
    dry = arrive_inbox(con, who="Hermes", dry_run=True)["counts"]
    assert (dry["in_a_folder"], dry["folders_left_alone"]) == (2, 2)
    res = arrive_inbox(con, who="Hermes")
    c = res["counts"]
    assert (c["in_a_folder"], c["folders_left_alone"], c["taken"], c["adds_up"]) == (2, 2, 5, True)
    assert "2 files in 2 folders inside the Inbox left alone" in res["message"] and "My sorted" not in res["message"]
    by = {r["file"]: r for r in _rows(folder, res["report"])}
    for rel in ("Inbox/My sorted/thing.txt", "Inbox/MADE-UP BACKUP/deeper/old mail.eml"):
        assert by[rel]["outcome"] == "left alone" and "folder inside the Inbox" in by[rel]["reason"] and "--folders" in by[rel]["reason"]
        assert os.path.isfile(os.path.join(folder, *rel.split("/")))
    assert not any("old mail" in w["file_name"] or "thing" in w["file_name"] for w in tray(con)["waiting"])
    assert cli.main(["arrive-inbox", "--db", lanes_db, "--who", "Hermes", "--folders"]) == 0       # asked for: they go in
    out = capsys.readouterr().out
    assert "Taken: 2 arrivals" in out and "In folders inside the Inbox, left alone: 0" in out
    assert run_check(connect(lanes_db))[1] == 0


class _SlowClock:
    """arrivals' view of `time`, running 'late' by `late` seconds once switched on: stands in for a loaded machine where the
    tests above take more than two minutes between one run and the next (R126)."""
    late = 0

    def __getattr__(self, name):
        return getattr(time, name)

    def time(self):
        return time.time() + self.late


@needs_a_maker
def test_the_two_run_tests_do_not_depend_on_how_fast_the_machine_is(lanes_db, tmp_path, monkeypatch):
    """R126: a file written 'just now' is 'still arriving' for two minutes. The tests that run arrive-inbox twice on _mixed()
    must give the same answer however long the machine takes between the runs (here: 3 minutes)."""
    clock = _SlowClock()
    monkeypatch.setattr(arrivals, "time", clock)
    folder = _mixed(lanes_db, tmp_path)
    con = connect(lanes_db)
    first = arrive_inbox(con, folders=True, who="Hermes", limit=2)
    clock.late = 180
    again = arrive_inbox(con, folders=True, who="Hermes")
    assert again["counts"]["still_arriving"] == 1, _why(again, folder)
    assert first["counts"]["still_arriving"] == 1, _why(first, folder)
