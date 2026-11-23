"""The hourly Inbox intake job (card 1io8qw2, item 3: Andy said yes on 23 November 2026): a scheduled job with no AI that takes in
whatever is new in the case folder's Inbox by running Arepo's own commands, and prints a short notice only when something was
taken in or something needs Andy. Made-up records, emails and files only.

The job runs 'arepo' as a program. Here the program is replaced by a call to Arepo's own command line in this process (so the
test's stand-in PDF maker is used and the tests stay fast); a few tests run the real program to prove the wiring."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import shlex
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

from arepo import cli, intake, machine_intake
from arepo.arrivals import arrive_inbox
from arepo.check import run_check
from arepo.db import connect
# the made-up emails and the stand-in PDF maker (an autouse fixture) the machine-intake tests use
from test_machine_intake import THREE, _mail, _text_pdf, stand_in      # noqa: F401

JOBS = Path(__file__).resolve().parent.parent / "hermes" / "jobs"
sys.path.insert(0, str(JOBS))
OLD = time.time() - 3600
DEFAULT_WHO = machine_intake.WHO


def _load():
    spec = importlib.util.spec_from_file_location("inbox_intake_under_test", JOBS / "inbox_intake.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def the_rule_as_it_is_live(monkeypatch):
    """Pictures inside emails stay beside the email unless the job is told otherwise (Andy, 18 November)."""
    from arepo import arrivals
    monkeypatch.setattr(arrivals, "PICTURES", False)


@pytest.fixture
def mod(monkeypatch):
    m = _load()
    monkeypatch.setattr(m, "now", lambda: CLOCK["t"])
    CLOCK["t"] = m.dt.datetime(2026, 11, 23, 9, 5, tzinfo=m.ZONE)
    return m


CLOCK = {}


def _later(mod, minutes=60):
    CLOCK["t"] = CLOCK["t"] + mod.dt.timedelta(minutes=minutes)


class Killed(BaseException):
    """A power cut, as far as the job can tell: nothing after it runs."""


@pytest.fixture
def calls(mod, monkeypatch):
    """Every arepo command the job runs, in order; each is run by Arepo's own command line, here in this process."""
    log = []

    def run(command, args, timeout):
        log.append(list(args))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(list(args))
            except SystemExit as e:
                code = e.code if isinstance(e.code, int) else 2
        return code, out.getvalue(), err.getvalue(), False
    monkeypatch.setattr(mod, "run_arepo", run)
    return log


@pytest.fixture
def case(lanes_db, tmp_path):
    folder = os.path.dirname(lanes_db)
    os.makedirs(os.path.join(folder, "Inbox"))
    return lanes_db, folder, tmp_path / "profile"


def _put(folder, rel, data, age=OLD):
    p = os.path.join(folder, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    os.utime(p, (age, age))
    return p


def _email(folder, n=0, name=None):
    subject, date, body, attach = THREE[n]
    return _put(folder, f"Inbox/{name or f'mail {n}.eml'}", _mail(subject, date, body, attach))


def _plain_email(folder, subject="A note about the gate", name="a note.eml"):
    return _put(folder, f"Inbox/{name}", _mail(subject, "Thu, 12 Nov 2026 07:05:00 -0800", "The gate was mended. Nothing here is real.", None))


def _tree(folder):
    out = {}
    for d, _, files in os.walk(folder):
        for fn in files:
            if fn.endswith(("-wal", "-shm")):
                continue
            p = os.path.join(d, fn)
            st = os.stat(p)
            out[os.path.relpath(p, folder)] = (st.st_size, st.st_mtime_ns)
    return out


def _db_sha(db):
    return hashlib.sha256(Path(db).read_bytes()).hexdigest()


def _audit(db):
    c = sqlite3.connect(db)
    try:
        return c.execute("SELECT count(*) FROM audit").fetchone()[0]
    finally:
        c.close()


def _state(db, folder):
    return _db_sha(db), _audit(db), _tree(folder)


def _run(mod, case, capsys, *extra):
    db, folder, profile = case
    rc = mod.main(["--db", db, "--profile", str(profile), *extra])
    return rc, capsys.readouterr().out


def _taken_in(db):
    con = connect(db)
    try:
        return con.execute("SELECT count(*) FROM intakes WHERE status = 'complete'").fetchone()[0]
    finally:
        con.close()


def _real_commands(calls):
    return [c[0] for c in calls if "--dry-run" not in c]


# ------------------------------------------------------------------------------------------------------ nothing to do
def test_nothing_new_is_silent_and_changes_nothing_at_all(mod, calls, case, capsys):
    db, folder, profile = case
    _email(folder, 2, "already waiting.eml")
    con = connect(db)
    arrive_inbox(con, who="Test", report=False)                  # something already in the tray and taken in by hand
    machine_intake.machine_intake(con, report=False)
    con.close()
    before = _state(db, folder)
    rc, out = _run(mod, case, capsys)
    assert rc == 0 and out == ""
    assert _state(db, folder) == before                          # the record byte for byte, no log line, no report, no backup
    assert not os.path.exists(os.path.join(folder, "Backups"))
    assert [c[0] for c in calls] == ["arrive-inbox", "intake-by-machine"] and all("--dry-run" in c for c in calls)
    assert not (profile / "cache" / "inbox_intake" / "said.json").exists()


def test_an_empty_inbox_is_silent_hour_after_hour(mod, calls, case, capsys):
    db, folder, profile = case
    before = _state(db, folder)
    for _ in range(3):
        assert _run(mod, case, capsys) == (0, "")
        _later(mod)
    assert _state(db, folder) == before


# ------------------------------------------------------------------------------------------------------- taking in
def test_a_new_email_with_a_pdf_is_taken_in_the_notice_counts_it_and_the_next_run_is_silent(mod, calls, case, capsys):
    db, folder, profile = case
    _email(folder, 0)
    rc, out = _run(mod, case, capsys)
    assert rc == 0
    lines = out.strip().split("\n")
    assert lines[0] == ("INBOX INTAKE, Monday 23 November, 9:05 am Brisbane: took in 1 email from the Inbox, which made 2 documents; "
                        "2 of the documents in the tray are now fully taken in.")
    assert len(lines) == 1                                       # nothing else to say
    con = connect(db)
    assert con.execute("SELECT count(*) FROM intakes WHERE status = 'complete'").fetchone()[0] == 2
    assert not intake.tray(con)["waiting"] and not intake.tray(con)["in_progress"]
    assert run_check(con)[1] == 0
    con.close()
    assert os.listdir(os.path.join(folder, "Backups", "arepo"))  # the backup was made before anything was taken in
    assert _real_commands(calls) == ["file-away", "arrive-inbox", "intake-by-machine"]      # a cut-short filing is put right first
    assert [c for c in calls if c[0] == "file-away"][0][-1] == "--finish-interrupted"
    first_real = next(i for i, c in enumerate(calls) if "--dry-run" not in c)
    assert [c[0] for c in calls[:first_real]] == ["arrive-inbox", "intake-by-machine"]      # the two looks come first
    before = _state(db, folder)
    _later(mod)
    assert _run(mod, case, capsys) == (0, "")                    # a second run right after: silent...
    assert _state(db, folder) == before                          # ...and nothing changed


def test_two_emails_and_a_text_file_are_counted_as_emails_and_other_files(mod, calls, case, capsys):
    db, folder, profile = case
    _email(folder, 0)
    _email(folder, 1)
    _put(folder, "Inbox/a note.txt", "A made-up note about the gate that was mended on Thursday afternoon.")
    rc, out = _run(mod, case, capsys)
    first = out.split("\n")[0]
    assert rc == 0 and "took in 2 emails and 1 other file from the Inbox, which made" in first
    assert not intake.tray(connect(db))["waiting"]


def test_the_who_names_the_job_for_arrivals_and_machine_intake_keeps_its_own_name(mod, calls, case, capsys):
    db, folder, profile = case
    _plain_email(folder)
    _run(mod, case, capsys)
    arrive = next(c for c in calls if c[0] == "arrive-inbox" and "--dry-run" not in c)
    machine = next(c for c in calls if c[0] == "intake-by-machine" and "--dry-run" not in c)
    assert arrive[arrive.index("--who") + 1] == "inbox intake job (no AI)"
    assert "--who" not in machine                                # so the default name, the one the hand-run step used
    con = connect(db)
    starters = {r[0] for r in con.execute("SELECT started_by FROM intakes")}
    assert starters == {DEFAULT_WHO}


def test_options_pictures_and_retry_are_off_unless_asked_and_folders_is_never_passed(mod, calls, case, capsys):
    db, folder, profile = case
    _plain_email(folder)
    _run(mod, case, capsys)
    assert all("--folders" not in c and "--pictures" not in c and "--retry" not in c for c in calls)
    assert all("--json" in c for c in calls if c[0] in ("arrive-inbox", "intake-by-machine"))
    calls.clear()
    _plain_email(folder, "Another gate note", "another.eml")
    _later(mod)
    _run(mod, case, capsys, "--pictures", "--retry")
    steps = [c for c in calls if c[0] in ("arrive-inbox", "intake-by-machine")]
    assert steps and all("--pictures" in c and "--retry" in c for c in steps) and all("--folders" not in c for c in calls)


# ------------------------------------------------------------------------------------------------------ needs Andy
def test_a_refused_file_is_named_once_not_again_and_again_after_it_changes(mod, calls, case, capsys):
    db, folder, profile = case
    _put(folder, "Inbox/rent sheet.xlsx", b"made up spreadsheet")
    before = _state(db, folder)
    rc, out = _run(mod, case, capsys)
    assert rc == 0
    assert "Needs you: Inbox/rent sheet.xlsx: an office file, which Arepo can't read; save it as a PDF and put that in the Inbox." in out
    assert _state(db, folder) == before                          # nothing to take in: no backup, no record line, no report
    assert _real_commands(calls) == []
    _later(mod)
    assert _run(mod, case, capsys) == (0, "")                    # said once
    _later(mod)
    _put(folder, "Inbox/rent sheet.xlsx", b"made up spreadsheet, changed")
    rc, out = _run(mod, case, capsys)
    assert "Needs you: Inbox/rent sheet.xlsx" in out             # the file changed: said again


def test_a_recording_and_an_unknown_kind_are_named_in_plain_words(mod, calls, case, capsys):
    db, folder, profile = case
    _put(folder, "Inbox/voice note.m4a", b"made up sound")
    _put(folder, "Inbox/mystery.zzz", b"made up")
    rc, out = _run(mod, case, capsys)
    assert "Needs you: Inbox/voice note.m4a: a recording; it can only go in with a typed transcript." in out
    assert "Needs you: Inbox/mystery.zzz: a kind of file Arepo can't read." in out


def test_a_file_that_fails_is_named_once_and_again_only_after_it_changes(mod, calls, case, capsys, monkeypatch):
    from arepo import arrivals
    db, folder, profile = case
    _plain_email(folder, "Good one", "good.eml")
    bad = _plain_email(folder, "Bad one", "bad.eml")
    real = arrivals.arrive

    def arrive(con, rel, **k):
        if rel.endswith("bad.eml"):
            raise RuntimeError("the maker blew up")
        return real(con, rel, **k)
    monkeypatch.setattr(arrivals, "arrive", arrive)
    rc, out = _run(mod, case, capsys)
    assert rc == 0 and "took in 1 email" in out
    assert "Needs you: Inbox/bad.eml: it failed to go in and was left where it is." in out
    assert "RuntimeError" not in out and "blew up" not in out    # no Python words
    assert os.path.exists(bad)
    _later(mod)
    before = _state(db, folder)
    assert _run(mod, case, capsys) == (0, "")                    # next hour: not tried again, not said again
    assert _state(db, folder) == before
    _later(mod)
    _plain_email(folder, "Bad one, changed", "bad.eml")
    rc, out = _run(mod, case, capsys)
    assert "Needs you: Inbox/bad.eml" in out                     # changed: tried again, said again


def test_an_email_with_the_same_message_id_and_other_content_is_flagged_for_andy(mod, calls, case, capsys):
    db, folder, profile = case

    def mail(body):
        return _mail("Gate", "Thu, 12 Nov 2026 07:05:00 -0800", body, None).replace(b"Subject: Gate", b"Subject: Gate\r\nMessage-ID: <same@example.com>")
    _put(folder, "Inbox/first.eml", mail("The gate was mended today. Nothing here is real."))
    _run(mod, case, capsys)
    _later(mod)
    _put(folder, "Inbox/second.eml", mail("The gate was NOT mended today after all. Nothing here is real."))
    rc, out = _run(mod, case, capsys)
    assert "Needs you: Inbox/second.eml: an email with the same Message-ID as one already on file but different content." in out
    assert "Message-ID" in out and not re.search(r"--|json|Traceback", out)
    _later(mod)
    assert _run(mod, case, capsys) == (0, "")                    # once


def test_an_intake_a_person_started_and_left_part_way_is_named_once(mod, calls, case, capsys):
    db, folder, profile = case
    _plain_email(folder, "Started by Andy", "started.eml")
    con = connect(db)
    arrive_inbox(con, who="Test", report=False)
    doc = intake.tray(con)["waiting"][0]["doc_id"]
    intake.start(con, doc, who="Andy")
    con.close()
    before = _state(db, folder)
    rc, out = _run(mod, case, capsys)
    assert rc == 0 and f"({doc}): its intake was started by a person or an AI and left part-way. It needs finishing in a chat." in out
    assert _state(db, folder) == before                          # left exactly as it was: no backup, nothing taken in
    _later(mod)
    assert _run(mod, case, capsys) == (0, "")


def test_at_most_twenty_names_the_rest_counted_and_named_next_time(mod, calls, case, capsys):
    db, folder, profile = case
    for n in range(25):
        _put(folder, f"Inbox/sheet {n:02d}.xlsx", b"made up")
    rc, out = _run(mod, case, capsys)
    assert out.count("Needs you:") == 20 and "…and 5 more need you; the next notice names them." in out
    _later(mod)
    rc, out = _run(mod, case, capsys)
    assert out.count("Needs you:") == 5 and "more need you" not in out
    named = set(re.findall(r"sheet \d\d\.xlsx", out))
    _later(mod)
    assert _run(mod, case, capsys) == (0, "") and len(named) == 5


# ------------------------------------------------------------------------------------------------------ left alone
def test_a_file_inside_a_folder_is_left_alone_and_counted_and_alone_it_is_silent(mod, calls, case, capsys):
    db, folder, profile = case
    inside = _put(folder, "Inbox/a delivery/inside.pdf", _text_pdf("A made-up page inside a folder."))
    _put(folder, "Inbox/a delivery/inside two.txt", "More made-up words inside the folder.")
    before = _state(db, folder)
    assert _run(mod, case, capsys) == (0, "")                    # only left-alone files: nothing to say
    assert _state(db, folder) == before
    _plain_email(folder)
    _later(mod)
    rc, out = _run(mod, case, capsys)
    assert "Left alone on purpose: 2 files in 1 folder in the Inbox." in out
    assert os.path.exists(inside) and "inside.pdf" not in out    # counted, not listed, not moved
    assert all("--folders" not in c for c in calls)


def test_a_file_still_arriving_is_not_tried_this_run_and_is_tried_next(mod, calls, case, capsys):
    db, folder, profile = case
    _plain_email(folder, "Settled", "settled.eml")
    fresh = _plain_email(folder, "Just arriving", "fresh.eml")
    os.utime(fresh, None)                                        # changed just now
    rc, out = _run(mod, case, capsys)
    assert "took in 1 email" in out and "Left alone on purpose: 1 file still arriving (tried next hour)." in out
    assert os.path.exists(fresh) and _taken_in(db) == 1
    os.utime(fresh, (OLD, OLD))                                  # it has settled
    _later(mod)
    rc, out = _run(mod, case, capsys)
    assert "took in 1 email" in out and "still arriving" not in out and _taken_in(db) == 2


# ------------------------------------------------------------------------------------------------------ cannot run
def test_a_busy_record_is_a_quiet_skip_and_nothing_changes(mod, calls, case, capsys, monkeypatch):
    db, folder, profile = case
    _plain_email(folder)
    before = _state(db, folder)
    real = sqlite3.connect
    monkeypatch.setattr(mod.sqlite3, "connect", lambda *a, **k: real(*a, **{**k, "timeout": 0.1}))       # don't wait five seconds
    holder = real(db, timeout=0.1)
    holder.execute("BEGIN EXCLUSIVE")
    try:
        rc, out = _run(mod, case, capsys)
    finally:
        holder.rollback()
        holder.close()
    assert (rc, out) == (0, "") and calls == []
    assert _state(db, folder) == before
    rc, out = _run(mod, case, capsys)                            # next hour the record is free
    assert "took in 1 email" in out


def test_open_ro_on_a_busy_record_gives_the_one_plain_line_the_other_jobs_give(mod, tmp_path, monkeypatch):
    p = str(tmp_path / "case.db")
    c = connect(p, create=True)
    c.commit()
    c.close()
    real = sqlite3.connect
    monkeypatch.setattr(mod.sqlite3, "connect", lambda *a, **k: real(*a, **{**k, "timeout": 0.1}))
    holder = real(p, timeout=0.1)
    holder.execute("BEGIN EXCLUSIVE")
    try:
        with pytest.raises(SystemExit) as e:
            mod.open_ro(p)
    finally:
        holder.rollback()
        holder.close()
    msg = str(e.value)
    assert msg.startswith("INBOX INTAKE:") and "busy" in msg and "schema None" not in msg and "Traceback" not in msg, msg


def test_no_record_is_a_failure_with_one_plain_sentence(mod, calls, case, capsys):
    db, folder, profile = case
    with pytest.raises(SystemExit) as e:
        mod.main(["--db", db + ".missing", "--profile", str(profile)])
    assert str(e.value).startswith("INBOX INTAKE: there's no case database at") and "Nothing was taken in" in str(e.value)


def test_two_runs_at_once_the_second_exits_quietly(mod, calls, case, capsys, monkeypatch):
    db, folder, profile = case
    _plain_email(folder)
    inner = {}
    real_run = mod.run_arepo

    def run(command, args, timeout):
        if "second" not in inner and "--dry-run" not in args and args[0] == "arrive-inbox":
            inner["second"] = True
            inner["rc"] = mod.main(["--db", db, "--profile", str(profile)])       # the next hour's run starts while this one is working
            inner["out"] = capsys.readouterr().out
        return real_run(command, args, timeout)
    monkeypatch.setattr(mod, "run_arepo", run)
    rc, out = _run(mod, case, capsys)
    assert inner["rc"] == 0 and inner["out"] == ""
    assert rc == 0 and "took in 1 email" in out and _taken_in(db) == 1
    assert [c[0] for c in calls].count("arrive-inbox") == 2        # one look and one real arrival: the second run did nothing at all
    assert _run(mod, case, capsys)[0] == 0                       # and the lock was let go


def test_a_backup_that_fails_stops_everything_before_anything_is_taken_in(mod, calls, case, capsys, monkeypatch):
    import nightly_check
    db, folder, profile = case
    mail = _plain_email(folder)
    monkeypatch.setattr(nightly_check, "backup", lambda *a, **k: ["BACKUP: not made; the copy failed SQLite's integrity check (made up)."])
    before = _state(db, folder)
    with pytest.raises(SystemExit) as e:
        _run(mod, case, capsys)
    msg = str(e.value)
    assert msg.startswith("INBOX INTAKE: the backup before taking anything in did not work, so nothing was taken in and nothing was changed.")
    assert not re.search(r"Traceback|Error\b|--", msg)
    assert capsys.readouterr().out == ""
    assert _state(db, folder) == before and os.path.exists(mail) and _real_commands(calls) == []


def test_a_command_that_crashes_before_anything_is_taken_in_is_a_failure_with_one_sentence(mod, calls, case, capsys, monkeypatch):
    db, folder, profile = case
    _plain_email(folder)
    monkeypatch.setattr(mod, "run_arepo", lambda c, a, t: (1, "", "Traceback: boom", False))
    with pytest.raises(SystemExit) as e:
        _run(mod, case, capsys)
    assert str(e.value) == "INBOX INTAKE: the look at the Inbox failed, so nothing was taken in and nothing was changed."


def test_the_second_step_crashing_says_what_was_taken_in_and_the_next_run_carries_on(mod, calls, case, capsys, monkeypatch):
    db, folder, profile = case
    _plain_email(folder)
    real = mod.run_arepo

    def run(command, args, timeout):
        if args[0] == "intake-by-machine" and "--dry-run" not in args:
            return 1, "", "Traceback (most recent call last): boom", False
        return real(command, args, timeout)
    monkeypatch.setattr(mod, "run_arepo", run)
    with pytest.raises(SystemExit) as e:
        _run(mod, case, capsys)
    out = capsys.readouterr().out
    assert "took in 1 email from the Inbox, which made 1 document" in out          # said before it failed
    assert "the intake step failed; what was taken in is listed above. The next run carries on from here." in str(e.value)
    assert len(intake.tray(connect(db))["waiting"]) == 1
    monkeypatch.setattr(mod, "run_arepo", real)
    _later(mod)
    rc, out = _run(mod, case, capsys)
    assert rc == 0 and "took in 1 document that was waiting in the tray" in out and _taken_in(db) == 1


# --------------------------------------------------------------------------------------------- cut short, put right
def test_a_run_killed_between_the_two_commands_is_completed_by_the_next_run(mod, calls, case, capsys, monkeypatch):
    db, folder, profile = case
    for n in range(3):
        _email(folder, n)
    real = mod.run_arepo

    def run(command, args, timeout):
        if args[0] == "intake-by-machine" and "--dry-run" not in args:
            raise Killed()
        return real(command, args, timeout)
    monkeypatch.setattr(mod, "run_arepo", run)
    with pytest.raises(Killed):
        _run(mod, case, capsys)
    capsys.readouterr()
    con = connect(db)
    assert len(intake.tray(con)["waiting"]) == 5 and not con.execute("SELECT count(*) FROM intakes").fetchone()[0]    # arrived, not taken in
    con.close()
    monkeypatch.setattr(mod, "run_arepo", real)
    _later(mod)
    rc, out = _run(mod, case, capsys)
    assert rc == 0 and "took in 5 documents that were waiting in the tray." in out
    con = connect(db)
    assert not intake.tray(con)["waiting"] and _taken_in(db) == 5 and run_check(con)[1] == 0
    assert not os.path.exists(db + ".arrive-inbox.lock") and not os.path.exists(db + ".intake-by-machine.lock")


def test_a_run_stopped_part_way_through_a_document_is_finished_by_the_next_run(mod, calls, case, capsys, monkeypatch):
    db, folder, profile = case
    for n in range(3):
        _email(folder, n)
    real = intake.page_done
    seen = []

    def stop_after_two_pages(*a, **k):
        out = real(*a, **k)
        seen.append(a[1])
        if len(seen) == 2:
            os.kill(os.getpid(), signal.SIGTERM)                 # as if the run were killed
        return out
    monkeypatch.setattr(intake, "page_done", stop_after_two_pages)
    rc, out = _run(mod, case, capsys)
    assert rc == 0 and "Carrying on next hour:" in out and "A step ran out of time or was stopped; the rest will be tried next hour." in out
    con = connect(db)
    assert con.execute("SELECT count(*) FROM intakes WHERE status = 'open'").fetchone()[0] == 1       # a document left part-way
    con.close()
    monkeypatch.setattr(intake, "page_done", real)
    _later(mod)
    rc, out = _run(mod, case, capsys)
    assert rc == 0 and "took in" in out
    con = connect(db)
    assert not intake.tray(con)["waiting"] and not intake.tray(con)["in_progress"] and _taken_in(db) == 5 and run_check(con)[1] == 0
    for n_looks, n_pics in con.execute("SELECT (SELECT count(*) FROM page_reviews r WHERE r.page_id = p.page_id), "
                                       "(SELECT count(*) FROM renders x WHERE x.page_id = p.page_id) FROM pages p WHERE p.doc_id IN (SELECT doc_id FROM intakes)"):
        assert (n_looks, n_pics) == (1, 1)                       # nothing was done twice
    assert _run(mod, case, capsys)[1] == ""


def test_an_intake_the_hand_run_machine_step_left_part_way_is_finished_by_the_job(mod, calls, case, capsys, monkeypatch):
    """The job keeps the machine step's own default name for exactly this: its part-way intakes are the ones started under that name."""
    db, folder, profile = case
    for n in range(3):
        _email(folder, n)
    con = connect(db)
    arrive_inbox(con, who="by hand", report=False)
    real = intake.page_done
    seen = []

    def stop(*a, **k):
        out = real(*a, **k)
        seen.append(1)
        if len(seen) == 2:
            os.kill(os.getpid(), signal.SIGTERM)
        return out
    monkeypatch.setattr(intake, "page_done", stop)
    machine_intake.machine_intake(con, report=False)             # the earlier, hand-run step, under its default name
    monkeypatch.setattr(intake, "page_done", real)
    assert con.execute("SELECT count(*) FROM intakes WHERE status = 'open'").fetchone()[0] == 1
    con.close()
    rc, out = _run(mod, case, capsys)
    assert rc == 0 and _taken_in(db) == 5
    assert "left alone" not in out.lower() and "Needs you" not in out        # it was finished, not left for Andy


def test_a_cut_short_filing_is_put_right_before_the_arrival_step(mod, calls, case, capsys):
    db, folder, profile = case
    _plain_email(folder)
    _run(mod, case, capsys)
    names = [c[0] + (" " + c[-1] if c[0] == "file-away" else "") for c in calls if "--dry-run" not in c]
    assert names == ["file-away --finish-interrupted", "arrive-inbox", "intake-by-machine"]


# --------------------------------------------------------------------------------------------------------- --dry-run
def test_the_job_s_own_dry_run_says_what_it_would_do_and_changes_nothing(mod, calls, case, capsys):
    db, folder, profile = case
    _email(folder, 0)
    _put(folder, "Inbox/rent sheet.xlsx", b"made up")
    before = _state(db, folder)
    rc, out = _run(mod, case, capsys, "--dry-run")
    assert rc == 0 and out.startswith("INBOX INTAKE (a look only; nothing was changed), Monday 23 November, 9:05 am Brisbane:")
    assert "It would take in 1 email and 0 other files" in out and "Needs you: Inbox/rent sheet.xlsx" in out
    assert _state(db, folder) == before and _real_commands(calls) == []
    assert not (profile / "cache").exists()                      # no lock, no memory, no backup
    rc, out = _run(mod, case, capsys)                            # and it did not use up the notice
    assert "Needs you: Inbox/rent sheet.xlsx" in out and "took in 1 email" in out


def test_the_dry_run_with_nothing_to_do_says_so(mod, calls, case, capsys):
    rc, out = _run(mod, case, capsys, "--dry-run")
    assert rc == 0 and "There is nothing to take in." in out


# --------------------------------------------------------------------------------------------------------- the words
def test_the_notice_holds_no_flag_names_table_names_or_python_words(mod, calls, case, capsys, monkeypatch):
    from arepo import arrivals
    db, folder, profile = case
    _email(folder, 0)
    _put(folder, "Inbox/rent sheet.xlsx", b"made up")
    _put(folder, "Inbox/voice note.m4a", b"made up")
    _put(folder, "Inbox/a delivery/inside.pdf", _text_pdf("A made-up page inside a folder."))
    bad = _plain_email(folder, "Bad one", "bad.eml")
    fresh = _plain_email(folder, "Fresh", "fresh.eml")
    os.utime(fresh, None)
    real = arrivals.arrive
    monkeypatch.setattr(arrivals, "arrive", lambda con, rel, **k: (_ for _ in ()).throw(RuntimeError("boom")) if rel.endswith("bad.eml") else real(con, rel, **k))
    rc, out = _run(mod, case, capsys)
    assert rc == 0 and out.count("Needs you:") == 3 and "Left alone on purpose:" in out
    for word in ("--", "arrive-inbox", "intake-by-machine", "inbox-left", "file-away", "json", "JSON", "Traceback", "Exception", "Error", "RuntimeError",
                 "None", "True", "False", "sqlite", "audit", "documents table", "page_reviews", "intakes", "dict", "KeyError", "_"):
        assert word not in out, (word, out)


# ----------------------------------------------------------------------------------- the real program, the real wiring
def _env(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parent.parent))
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")


def test_the_real_program_end_to_end_names_a_refused_file_and_is_silent_on_an_empty_inbox(mod, case, capsys, monkeypatch):
    _env(monkeypatch)
    db, folder, profile = case
    cmd = f"{shlex.quote(sys.executable)} -m arepo"
    assert mod.main(["--db", db, "--profile", str(profile), "--arepo-command", cmd]) == 0 and capsys.readouterr().out == ""
    _put(folder, "Inbox/rent sheet.xlsx", b"made up")
    before = _state(db, folder)
    t0 = time.time()
    assert mod.main(["--db", db, "--profile", str(profile), "--arepo-command", cmd]) == 0
    out = capsys.readouterr().out
    assert "Needs you: Inbox/rent sheet.xlsx: an office file" in out
    assert _state(db, folder) == before
    print(f"(two real looks as programs: {time.time() - t0:.1f} s)")


def test_the_arepo_command_comes_from_the_profile_settings(mod, tmp_path):
    for command, want in (("arepo", ["arepo"]), ("/venv/bin/python", ["/venv/bin/python", "-m", "arepo"]), ("/venv/bin/python3.14", ["/venv/bin/python3.14", "-m", "arepo"]),
                          ("/opt/arepo/bin/arepo", ["/opt/arepo/bin/arepo"])):
        (tmp_path / "config.yaml").write_text(f"mcp_servers:\n  arepo:\n    command: {command}\n    args:\n    - plug\n    - --db\n    - /x/case.db\n", encoding="utf-8")
        assert mod.arepo_command(tmp_path) == want
    (tmp_path / "config.yaml").write_text("model:\n  default: made-up\n", encoding="utf-8")
    assert mod.arepo_command(tmp_path) == [sys.executable, "-m", "arepo"]


def test_a_step_that_runs_out_of_time_is_asked_to_stop_and_then_killed(mod, monkeypatch):
    monkeypatch.setattr(mod, "GRACE", 1)
    slow = [sys.executable, "-c", "import time; time.sleep(60)"]
    t0 = time.time()
    code, out, err, late = mod.run_arepo(slow[:1], slow[1:], 1)
    assert late and code != 0 and time.time() - t0 < 20


# --------------------------------------------------------------------------- what the commands themselves now say (--json)
def test_arrive_inbox_json_is_one_object_with_a_row_for_each_file_and_nothing_else(case, capsys):
    db, folder, profile = case
    _plain_email(folder)
    _put(folder, "Inbox/rent sheet.xlsx", b"made up")
    assert cli.main(["arrive-inbox", "--db", db, "--who", "Test", "--dry-run", "--json"]) == 0
    res = json.loads(capsys.readouterr().out)
    rows = {r["file"]: r for r in res["rows"]}
    assert rows["Inbox/a note.eml"]["outcome"] == "would take" and rows["Inbox/rent sheet.xlsx"]["outcome"] == "would refuse"
    assert rows["Inbox/rent sheet.xlsx"]["group"] == "office_file" and res["counts"]["would_try"] == 1
    assert cli.main(["arrive-inbox", "--db", db, "--who", "Test", "--json"]) == 0           # a real run: rows too, and the report's name
    res = json.loads(capsys.readouterr().out)
    rows = {r["file"]: r for r in res["rows"]}
    assert rows["Inbox/a note.eml"]["outcome"] == "taken" and rows["Inbox/a note.eml"]["document_ids"].startswith("DOC")
    assert rows["Inbox/rent sheet.xlsx"]["outcome"] == "refused" and rows["Inbox/rent sheet.xlsx"]["group"] == "office_file"
    assert res["report"].startswith("Outputs/arrive-inbox ") and res["adds_up"] is True


def test_intake_by_machine_json_names_each_document_and_its_outcome(case, capsys):
    db, folder, profile = case
    _email(folder, 0)
    con = connect(db)
    arrive_inbox(con, who="Test", report=False)
    doc = intake.tray(con)["waiting"][0]["doc_id"]
    con.close()
    assert cli.main(["intake-by-machine", "--db", db, "--dry-run", "--json"]) == 0
    res = json.loads(capsys.readouterr().out)
    assert [r["outcome"] for r in res["rows"]] == ["would take in", "would take in"] and res["rows"][0]["file"].endswith(".pdf")
    assert res["rows"][0]["sha256"] and res["counts"]["documents_looked_at"] == 2
    assert cli.main(["intake-by-machine", "--db", db, "--json"]) == 0
    res = json.loads(capsys.readouterr().out)                    # nothing but the one object on the page
    assert [r["outcome"] for r in res["rows"]] == ["taken in", "taken in"] and doc in [r["document_id"] for r in res["rows"]]
    assert res["counts"]["taken_in"] == 2


def test_a_dry_run_of_the_machine_step_does_not_count_a_document_that_failed_before(case, capsys, monkeypatch):
    from arepo import intake as ik
    db, folder, profile = case
    _plain_email(folder)
    con = connect(db)
    arrive_inbox(con, who="Test", report=False)
    real = ik.start

    def boom(*a, **k):
        raise RuntimeError("made-up failure")
    monkeypatch.setattr(ik, "start", boom)
    res = machine_intake.machine_intake(con, report=False)
    assert res["counts"]["failed"] == 1
    monkeypatch.setattr(ik, "start", real)
    dry = machine_intake.machine_intake(con, dry_run=True)
    assert dry["counts"]["failed_before"] == 1 and [r["outcome"] for r in dry["rows"]] == ["failed before"]
    assert dry["counts"]["would_be_emails_own_pages"] == 0
    retry = machine_intake.machine_intake(con, dry_run=True, retry=True)
    assert [r["outcome"] for r in retry["rows"]] == ["would take in"]
