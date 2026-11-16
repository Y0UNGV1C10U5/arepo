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


def _put(folder, rel, data=b"made up"):
    p = os.path.join(folder, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)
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
        return mod.watch(con, seen, when)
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
