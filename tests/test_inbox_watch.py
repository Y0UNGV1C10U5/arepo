"""The Inbox watch (R113): a scheduled job with no AI that says when new files have arrived in the case folder's Inbox
and aren't in the record yet. It says each arrival once, names only, reads the record and the folder, changes nothing in
the case folder, and takes nothing in. Made-up records and files only."""
import datetime as dt
import importlib.util
import json
import os
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from arepo import intake as ik
from arepo.db import connect

JOBS = Path(__file__).resolve().parent.parent / "hermes" / "jobs"
sys.path.insert(0, str(JOBS))
BNE = ZoneInfo("Australia/Brisbane")


def _load(name):
    spec = importlib.util.spec_from_file_location(name, JOBS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def mod():
    return _load("inbox_watch")


SETTLED = dt.datetime(2026, 11, 17, 8, 0, tzinfo=BNE)       # when files made by _put were last changed, unless a test says otherwise


def _put(folder, rel, data=b"made up", mtime=SETTLED):
    """Make a file. Its modification time is set by hand (default: long settled before the tests' made-up 'now'), because
    the watch treats a file changed within the last two minutes as still arriving."""
    p = os.path.join(folder, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)
    ns = int(mtime.timestamp() * 1_000_000_000)
    os.utime(p, ns=(ns, ns))
    return p


def _tree(folder):
    """Every file under the case folder with its size and time, so a test can prove the watch changed nothing there."""
    out = {}
    for d, _, files in os.walk(folder):
        for fn in files:
            p = os.path.join(d, fn)
            if fn.endswith(("-wal", "-shm")):
                continue
            st = os.stat(p)
            out[os.path.relpath(p, folder)] = (st.st_size, st.st_mtime_ns)
    return out


@pytest.fixture
def case(lanes_db, tmp_path):
    folder = os.path.dirname(lanes_db)
    os.makedirs(os.path.join(folder, "Inbox"))
    return lanes_db, folder, tmp_path / "profile" / "cache" / "inbox_watch" / "seen.json"


def _look(mod, db, seen, when):
    con = mod.open_ro(db)
    try:
        lines, memory = mod.watch(con, seen, when)
        mod.remember(seen, memory)              # the job does this after printing; the tests that don't care about the order do it at once
        return lines
    finally:
        con.close()


def test_it_says_each_new_arrival_once_and_is_silent_otherwise(mod, case):
    db, folder, seen = case
    t = dt.datetime(2026, 11, 17, 9, 5, tzinfo=BNE)
    assert _look(mod, db, seen, t) == []                                     # an empty Inbox: silent, and it remembers the look
    assert json.loads(seen.read_text())["files"] == {}
    _put(folder, "Inbox/letter from the council.eml")
    _put(folder, "Inbox/2026-11-17/scan0001.pdf", b"%PDF made up")
    before = _tree(folder)
    out = _look(mod, db, seen, t + dt.timedelta(hours=1))
    assert out[0] == "INBOX WATCH: 2 new files in the Inbox since the last look (Tuesday 17 November, 9:05 am Brisbane):"
    assert out[1:3] == ["  Inbox/2026-11-17/scan0001.pdf", "  Inbox/letter from the council.eml"]
    assert "2 files the record doesn't know" in out[3] and "load intake" in out[-1] and "take in the Inbox" in out[-1]
    assert "made up" not in "\n".join(out)                                   # names only, never what's in a file
    assert _tree(folder) == before                                           # nothing in the case folder changed
    assert _look(mod, db, seen, t + dt.timedelta(hours=2)) == []             # said once
    _put(folder, "Inbox/second.eml")
    again = _look(mod, db, seen, t + dt.timedelta(hours=3))
    assert again[0].startswith("INBOX WATCH: 1 new file in the Inbox since the last look (Tuesday 17 November, 11:05 am Brisbane)")
    assert again[1] == "  Inbox/second.eml" and "3 files the record doesn't know" in again[2]


def test_the_first_look_says_what_is_already_waiting(mod, case):
    db, folder, seen = case
    _put(folder, "Inbox/already here.pdf", b"%PDF made up")
    out = _look(mod, db, seen, dt.datetime(2026, 11, 17, 9, 5, tzinfo=BNE))
    assert out[0] == "INBOX WATCH: 1 file in the Inbox the record doesn't know (the watch's first look):"
    assert out[1] == "  Inbox/already here.pdf"


def test_a_file_put_in_the_tray_or_taken_in_is_not_an_arrival_any_more(mod, case):
    """Once a file is in the record (the tray) it isn't new; the count line still says what waits for intake."""
    db, folder, seen = case
    t = dt.datetime(2026, 11, 17, 9, 5, tzinfo=BNE)
    p = _put(folder, "Inbox/in the tray.pdf", b"%PDF-1.4 made up")
    assert len(_look(mod, db, seen, t)) >= 2
    con = connect(db)
    con.execute("INSERT INTO documents(doc_id, case_id, file_name, file_path, sha256, added_at, status, held_at, held_how) "
                "SELECT 'DOC9001', case_id, 'in the tray.pdf', ?, ?, '2026-11-17', 'received', ?, 'copied in' FROM cases LIMIT 1",
                (p, "0" * 64, p))
    con.commit()
    con.close()
    _put(folder, "Inbox/new one.eml")
    out = _look(mod, db, seen, t + dt.timedelta(hours=1))
    assert [l for l in out if l.startswith("  ")] == ["  Inbox/new one.eml"]
    assert "1 file the record doesn't know" in out[2] and "1 in the tray, not started" in out[2]


def test_a_long_list_is_cut_and_says_so(mod, case):
    db, folder, seen = case
    for i in range(mod.NAMES + 7):
        _put(folder, f"Inbox/file {i:03d}.eml")
    out = _look(mod, db, seen, dt.datetime(2026, 11, 17, 9, 5, tzinfo=BNE))
    names = [l for l in out if l.startswith("  Inbox/")]
    assert len(names) == mod.NAMES
    assert any("and 7 more" in l and "inbox_left" in l for l in out)         # never cut short without saying so


def test_a_delivery_folder_kept_in_the_inbox_is_left_alone(mod, case, tmp_path):
    from arepo.receive import receive
    db, folder, seen = case
    delivery = tmp_path / "a delivery"
    delivery.mkdir()
    (delivery / "kept copy.txt").write_text("made up")
    receive(db, str(delivery), folder, batch="MADE-UP BACKUP", keep_in="Inbox/MADE-UP BACKUP", who="test")
    assert _look(mod, db, seen, dt.datetime(2026, 11, 17, 9, 5, tzinfo=BNE)) == []


def test_it_finds_the_record_the_plug_opens_and_runs_as_the_job_does(mod, case, tmp_path, capsys):
    db, folder, seen = case
    profile = tmp_path / "profile"
    profile.mkdir(exist_ok=True)
    (profile / "config.yaml").write_text(f"mcp_servers:\n  arepo:\n    command: arepo\n    args:\n    - plug\n    - --db\n    - {db}\n",
                                         encoding="utf-8")
    _put(folder, "Inbox/one.eml")
    assert mod.main(["--profile", str(profile)]) == 0
    said = capsys.readouterr().out
    assert said.startswith("INBOX WATCH: 1 file in the Inbox") and "Inbox/one.eml" in said
    assert (profile / "cache" / "inbox_watch" / "seen.json").exists()
    assert mod.main(["--profile", str(profile)]) == 0 and capsys.readouterr().out == ""      # nothing new: silent


# ------------------------------------------------------------------------- finding 7: telling arrivals apart
T0 = dt.datetime(2026, 11, 17, 9, 5, tzinfo=BNE)


def test_a_different_file_under_the_same_name_and_size_is_announced_again(mod, case):
    db, folder, seen = case
    _put(folder, "Inbox/letter.eml", b"aaaaaaa", mtime=SETTLED)
    assert len(_look(mod, db, seen, T0)) > 1
    assert _look(mod, db, seen, T0 + dt.timedelta(hours=1)) == []
    _put(folder, "Inbox/letter.eml", b"bbbbbbb", mtime=SETTLED + dt.timedelta(minutes=30))    # same size, a different file
    out = _look(mod, db, seen, T0 + dt.timedelta(hours=2))
    assert "  Inbox/letter.eml" in out


def test_a_file_still_being_copied_in_is_announced_once_after_it_settles(mod, case):
    db, folder, seen = case
    _put(folder, "Inbox/old.eml")
    _put(folder, "Inbox/big.pdf", b"x" * 10, mtime=T0 - dt.timedelta(seconds=30))
    out = _look(mod, db, seen, T0)
    assert "  Inbox/old.eml" in out and "  Inbox/big.pdf" not in out
    assert any("1 file the record doesn't know" in l and "1 still arriving, not listed yet" in l for l in out)   # arriving files aren't in the count
    assert "Inbox/big.pdf" not in json.loads(seen.read_text())["files"]                      # not remembered either
    _put(folder, "Inbox/big.pdf", b"x" * 20, mtime=T0 + dt.timedelta(seconds=50))            # it grew; still arriving
    assert _look(mod, db, seen, T0 + dt.timedelta(minutes=1)) == []                          # silent, not 'new' again
    _put(folder, "Inbox/big.pdf", b"x" * 30, mtime=T0 + dt.timedelta(minutes=1))             # grew again, then stopped
    out = _look(mod, db, seen, T0 + dt.timedelta(minutes=10))
    assert [l for l in out if l.startswith("  ")] == ["  Inbox/big.pdf"] and not any("still arriving" in l for l in out)
    assert _look(mod, db, seen, T0 + dt.timedelta(minutes=70)) == []                         # said once


def test_a_notice_with_nothing_else_new_stays_silent_while_a_file_is_arriving(mod, case):
    db, folder, seen = case
    _put(folder, "Inbox/big.pdf", mtime=T0 - dt.timedelta(seconds=5))
    assert _look(mod, db, seen, T0) == []


def test_a_file_stamped_with_a_future_time_is_not_held_back(mod, case):
    """A file whose own time is ahead of the clock (a camera or a phone set wrong) isn't 'still arriving' until that time
    comes: it is said now, once."""
    db, folder, seen = case
    _put(folder, "Inbox/from a camera.jpg", mtime=T0 + dt.timedelta(days=3))
    out = _look(mod, db, seen, T0)
    assert "  Inbox/from a camera.jpg" in out and not any("still arriving" in l for l in out)
    assert _look(mod, db, seen, T0 + dt.timedelta(hours=1)) == []


def test_an_old_seen_file_of_plain_sizes_is_read_without_repeat_notices(mod, case):
    db, folder, seen = case
    _put(folder, "Inbox/said.eml", b"1234567")
    seen.parent.mkdir(parents=True)
    seen.write_text(json.dumps({"looked_at": T0.isoformat(), "files": {"Inbox/said.eml": 7}}))
    assert _look(mod, db, seen, T0 + dt.timedelta(hours=1)) == []                             # same name, same size: already said
    kept = json.loads(seen.read_text())["files"]["Inbox/said.eml"]
    assert isinstance(kept, list) and kept[0] == 7 and isinstance(kept[1], int)             # the new shape from now on
    _put(folder, "Inbox/said.eml", b"12345678901")                                            # a different size is still news
    assert "  Inbox/said.eml" in _look(mod, db, seen, T0 + dt.timedelta(hours=2))


# ------------------------------------------------------------------------------ finding 8: print first, then remember
def _profile(case, tmp_path):
    db, folder, seen = case
    profile = tmp_path / "profile"
    profile.mkdir(exist_ok=True)
    (profile / "config.yaml").write_text(f"mcp_servers:\n  arepo:\n    command: arepo\n    args:\n    - plug\n    - --db\n    - {db}\n", encoding="utf-8")
    return profile


def test_a_crash_while_printing_leaves_the_notice_for_the_next_look(mod, case, tmp_path, capsys, monkeypatch):
    db, folder, seen = case
    profile = _profile(case, tmp_path)
    _put(folder, "Inbox/one.eml")

    def broken(*a, **k):
        raise BrokenPipeError("the Tasks panel went away")
    monkeypatch.setattr(mod, "print", broken, raising=False)
    with pytest.raises(BrokenPipeError):
        mod.main(["--profile", str(profile)])
    assert not seen.exists()                                                  # nothing remembered: the notice isn't lost
    monkeypatch.undo()
    capsys.readouterr()
    assert mod.main(["--profile", str(profile)]) == 0
    assert "Inbox/one.eml" in capsys.readouterr().out                          # said again, the safe side
    assert mod.main(["--profile", str(profile)]) == 0 and capsys.readouterr().out == ""      # and once only after that


def test_a_crash_at_the_flush_also_leaves_the_notice(mod, case, tmp_path, capsys, monkeypatch):
    db, folder, seen = case
    profile = _profile(case, tmp_path)
    _put(folder, "Inbox/one.eml")

    class Out:
        def write(self, s): return len(s)
        def flush(self): raise OSError("broken pipe")
    monkeypatch.setattr(sys, "stdout", Out())
    with pytest.raises(OSError):
        mod.main(["--profile", str(profile)])
    assert not seen.exists()


def test_watch_itself_changes_nothing_on_disk_until_remember(mod, case):
    db, folder, seen = case
    _put(folder, "Inbox/one.eml")
    con = mod.open_ro(db)
    try:
        lines, memory = mod.watch(con, seen, T0)
    finally:
        con.close()
    assert lines and not seen.exists()
    mod.remember(seen, memory)
    assert json.loads(seen.read_text())["files"].keys() == {"Inbox/one.eml"}


# ------------------------------------------------------------------- finding 9: the watch opens no case file at all
def _record_lost(db, folder, name="lost.pdf", moved_to="Inbox/moved copy.pdf"):
    """A recorded document held in the Inbox whose file is gone from there, with a file of the same bytes sitting elsewhere."""
    import hashlib
    data = b"%PDF made up"
    held = os.path.join(folder, "Inbox", name)                              # recorded here; no file is made here
    _put(folder, moved_to, data)
    con = connect(db)
    con.execute("INSERT INTO documents(doc_id, case_id, file_name, file_path, sha256, added_at, status, held_at, held_how) "
                "SELECT 'DOC9002', case_id, ?, ?, ?, '2026-11-17', 'received', ?, 'copied in' FROM cases LIMIT 1",
                (name, held, hashlib.sha256(data).hexdigest(), held))
    con.commit()
    con.close()


def _spy(monkeypatch, folder):
    """Record every fingerprinting and every open() of a path under the case folder."""
    import builtins
    from arepo import filing
    calls, real_open, real_sha = [], builtins.open, filing.sha256_file

    def sha(p, *a, **k):
        calls.append(("fingerprint", str(p)))
        return real_sha(p, *a, **k)

    def opened(p, *a, **k):
        if isinstance(p, (str, bytes, os.PathLike)) and os.fspath(p) and str(os.fspath(p)).startswith(folder):
            calls.append(("open", str(os.fspath(p))))
        return real_open(p, *a, **k)
    monkeypatch.setattr(filing, "sha256_file", sha)
    monkeypatch.setattr(builtins, "open", opened)
    return calls


def test_inbox_left_still_looks_for_a_missing_document_unless_told_not_to(case, monkeypatch):
    from arepo.filing import inbox_left
    db, folder, seen = case
    _record_lost(db, folder)
    calls = _spy(monkeypatch, folder)
    con = connect(db)
    try:
        row = next(r for r in inbox_left(con)["items"] if r.get("doc_id") == "DOC9002")
        assert row["missing"] and row["same_file_at"] == ["Inbox/moved copy.pdf"] and calls          # today's behaviour, kept as the default
        del calls[:]
        quiet = inbox_left(con, look_for_missing=False)
        row = next(r for r in quiet["items"] if r.get("doc_id") == "DOC9002")
        assert row["missing"] and "same_file_at" not in row and calls == []                         # still reported missing; nothing read
        assert "looked for" not in quiet["note"] or "not looked for" in quiet["note"]
    finally:
        con.close()


def test_the_watch_reads_no_case_file_even_when_a_recorded_document_is_missing(mod, case, monkeypatch):
    db, folder, seen = case
    _record_lost(db, folder)
    _put(folder, "Inbox/new one.eml")
    calls = _spy(monkeypatch, folder)
    out = _look(mod, db, seen, T0)
    assert calls == []                                                          # nothing fingerprinted, nothing opened under the case folder
    assert "  Inbox/new one.eml" in out and not any("DOC9002" in l for l in out)


# ------------------------------------------- an interrupted filing is said, once (Claude's second review, problem 8)
def _plan(db, folder, minutes_old, doc="DOC0412"):
    p = db + ".filing-plan.json"
    src, dest = os.path.join(folder, "Inbox", "x.pdf"), os.path.join(folder, "Filed", "Court", f"2026-11-17 A notice ({doc}).pdf")
    with open(p, "w", encoding="utf-8") as f:
        json.dump({"doc_id": doc, "main": dest, "moves": [[src, dest, "0" * 64]]}, f)
    import time
    t = time.time() - minutes_old * 60
    os.utime(p, (t, t))
    return p


def test_an_interrupted_filing_is_said_once_and_a_filing_in_progress_is_not(mod, case):
    db, folder, seen = case
    plan = _plan(db, folder, minutes_old=2)                                 # a filing running now: nothing to say
    assert _look(mod, db, seen, T0) == []
    _plan(db, folder, minutes_old=25)
    out = _look(mod, db, seen, T0 + dt.timedelta(hours=1))
    assert len(out) == 1 and out[0].startswith("INBOX WATCH: a filing was interrupted (DOC0412)")
    assert "nothing can be filed away" in out[0] and "tell Hermes" in out[0]
    assert _look(mod, db, seen, T0 + dt.timedelta(hours=2)) == []           # said once
    _put(folder, "Inbox/new.eml")
    out = _look(mod, db, seen, T0 + dt.timedelta(hours=3))                  # a new arrival's notice doesn't repeat it
    assert out[0].startswith("INBOX WATCH: 1 new file") and not any("interrupted" in l for l in out)
    os.remove(plan)
    assert _look(mod, db, seen, T0 + dt.timedelta(hours=4)) == []
    _plan(db, folder, minutes_old=25, doc="DOC0500")                        # another one, later: said
    assert "DOC0500" in _look(mod, db, seen, T0 + dt.timedelta(hours=5))[0]


def test_a_copy_of_a_file_already_in_the_record_is_not_waiting_work(mod, case):
    """R116: a byte-identical copy is written down as a copy once; the watch doesn't announce it or count it as unknown."""
    from arepo.arrivals import arrive
    db, folder, seen = case
    _put(folder, "Inbox/served.pdf", b"%PDF-1.4 made up, one")
    _put(folder, "Inbox/served again.pdf", b"%PDF-1.4 made up, one")
    con = connect(db)
    arrive(con, "Inbox/served.pdf", who="Hermes")
    arrive(con, "Inbox/served again.pdf", who="Hermes")
    con.close()
    assert _look(mod, db, seen, dt.datetime(2026, 11, 17, 9, 5, tzinfo=BNE)) == []
    _put(folder, "Inbox/new one.eml")
    out = _look(mod, db, seen, dt.datetime(2026, 11, 17, 10, 5, tzinfo=BNE))
    assert [l for l in out if l.startswith("  ")] == ["  Inbox/new one.eml"] and "1 file the record doesn't know" in out[2]
