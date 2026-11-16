"""The scripts Hermes's scheduled jobs run with no AI: clock alarms, the nightly check and backup, the cost watch.
Made-up records and made-up figures only."""
import datetime as dt
import gzip
import importlib.util
import json
import sqlite3
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from arepo import db

JOBS = Path(__file__).resolve().parent.parent / "hermes" / "jobs"
sys.path.insert(0, str(JOBS))


def _load(name):
    spec = importlib.util.spec_from_file_location(name, JOBS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


alarms_mod, nightly_mod, cost_mod = _load("clock_alarms"), _load("nightly_check"), _load("cost_watch")
BNE = ZoneInfo("Australia/Brisbane")


@pytest.fixture
def case(tmp_path):
    path = tmp_path / "Made Up Matter" / "CASE.db"
    path.parent.mkdir()
    con = db.connect(str(path), create=True)
    con.execute("INSERT INTO cases(case_id, title, stamp_prefix, zones, created_at) VALUES ('X1', 'Sample v. Example', 'SMP', ?, '2026-01-01')",
                (json.dumps(["America/Los_Angeles", "Australia/Brisbane"]),))
    for cid, label, day, time, status in (("K1", "Reply brief due", "2026-11-10", "16:00", None),
                                          ("K2", "Hearing", "2026-11-11", "08:30", "open"),
                                          ("K3", "Opposition due", "2026-11-13", None, None),
                                          ("K4", "Status conference", "2026-11-12", "09:00", None),
                                          ("K5", "Vacated hearing", "2026-11-11", "10:00", "vacated"),
                                          ("K6", "Trial", "2026-11-17", "08:30", None)):
        con.execute("INSERT INTO clocks(clock_id, label, due_text, due_date, due_time, status) VALUES (?,?,?,?,?,?)",
                    (cid, label, day, day, time, status))
    con.commit()
    con.close()
    return path


def test_clock_alarms_say_today_tomorrow_three_and_seven_days_and_nothing_else(case):
    con = alarms_mod.open_ro(str(case))
    lines = alarms_mod.alarms(con, as_of="2026-11-10T20:00:00+00:00")       # noon on Tuesday 10 November in Los Angeles
    con.close()
    assert lines[0].startswith("CLOCK ALARMS (")
    body = "\n".join(lines[1:])
    assert "K1 TODAY: Reply brief due" in body and "K2 TOMORROW: Hearing" in body and "K3 in 3 days" in body and "K6 in 7 days" in body
    assert "K4" not in body                     # two days off: not an alarm day
    assert "K5" not in body                     # vacated: off the live clocks
    assert "Brisbane" in body                   # both time zones
    con = alarms_mod.open_ro(str(case))
    assert alarms_mod.alarms(con, as_of="2026-12-20T20:00:00+00:00") == []   # nothing due: silent
    con.close()


def test_clock_alarms_find_the_database_the_plug_opens_and_refuse_an_old_one(tmp_path, case):
    (tmp_path / "config.yaml").write_text(f"mcp_servers:\n  arepo:\n    command: arepo\n    args:\n    - plug\n    - --db\n    - {case}\n", encoding="utf-8")
    assert alarms_mod.case_db(tmp_path) == str(case)
    old = tmp_path / "old.db"
    con = sqlite3.connect(old)
    con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    con.execute("INSERT INTO meta VALUES ('schema_version', '3')")
    con.commit()
    con.close()
    with pytest.raises(SystemExit, match="schema 3"):
        alarms_mod.open_ro(str(old))


def test_the_nightly_backup_is_made_only_when_the_record_changed_and_is_never_overwritten(tmp_path, case):
    state = tmp_path / "state" / "last.json"
    when = dt.datetime(2026, 11, 10, 2, 0, tzinfo=BNE)
    assert nightly_mod.backup(str(case), state, when) == []
    folder = case.parent / "Backups" / "arepo"
    made = sorted(folder.glob("*.db.gz"))
    assert [p.name for p in made] == ["CASE_2026-11-10_0200.db.gz"]
    assert (folder / "CASE_2026-11-10_0200.db.gz.sha256").read_text().split()[0] == db.sha256_file(str(made[0]))
    copy = tmp_path / "copy.db"
    copy.write_bytes(gzip.decompress(made[0].read_bytes()))
    assert sqlite3.connect(copy).execute("SELECT count(*) FROM clocks").fetchone()[0] == 6
    assert nightly_mod.backup(str(case), state, when + dt.timedelta(days=1)) == []      # unchanged: no new copy
    assert len(list(folder.glob("*.db.gz"))) == 1
    con = db.connect(str(case))
    db.audit(con, "test", "note", "x", {})
    con.commit()
    con.close()
    assert nightly_mod.backup(str(case), state, when + dt.timedelta(days=1)) == []      # changed: a second copy
    assert len(list(folder.glob("*.db.gz"))) == 2
    state.unlink()
    assert "already exists" in nightly_mod.backup(str(case), state, when)[0]            # never overwritten


def test_every_backup_is_proved_by_its_fingerprint_and_its_log(tmp_path, case, capsys):
    """A backup proves out when its bytes match the fingerprint written beside it, it opens whole, it checks clean, and its
    log is the live record's own beginning. A changed byte, or a copy of another record, doesn't."""
    from arepo.cli import main
    con = db.connect(str(case))
    db.audit(con, "test", "note", "w", {})                  # a record's log is never empty
    con.commit()
    con.close()
    state = tmp_path / "state" / "last.json"
    when = dt.datetime(2026, 11, 10, 2, 0, tzinfo=BNE)
    assert nightly_mod.backup(str(case), state, when) == []
    nightly = str(next((case.parent / "Backups" / "arepo").glob("*.db.gz")))
    plain = str(tmp_path / "plain.db")
    db.backup(str(case), plain)
    con = db.connect(str(case))
    db.audit(con, "test", "note", "x", {})                  # the live record moves on: its backups are still its beginning
    con.commit()
    con.close()
    for b in (nightly, plain):
        r = db.verify_backup(str(case), b)
        assert r["problems"] == [] and r["in_live_log"] is True, r
    assert "no fingerprint file" in db.verify_backup(str(case), plain)["notes"][0]
    assert main(["verify-backup", "--db", str(case), nightly, plain]) == 0
    assert capsys.readouterr().out.count("OK ") == 2
    bent = tmp_path / "bent.db.gz"                           # one changed byte, its fingerprint file copied with it
    data = bytearray(Path(nightly).read_bytes())
    data[len(data) // 2] ^= 0xFF
    bent.write_bytes(bytes(data))
    Path(str(bent) + ".sha256").write_text(Path(nightly + ".sha256").read_text())
    assert any("don't match the fingerprint" in p for p in db.verify_backup(str(case), str(bent))["problems"])
    other = tmp_path / "Other Matter" / "CASE.db"            # another record's backup, shown as this one's
    other.parent.mkdir()
    oc = db.connect(str(other), create=True)
    db.audit(oc, "someone", "note", "y", {"other": True})
    oc.commit()
    oc.close()
    r = db.verify_backup(str(case), str(other))
    assert any("isn't in the live record's log" in p for p in r["problems"])
    assert main(["verify-backup", "--db", str(case), str(other)]) == 2


def test_the_nightly_check_is_silent_on_a_clean_record(case):
    con = alarms_mod.open_ro(str(case))
    assert nightly_mod.check(con, files=False) == []
    con.close()


def test_the_cost_watch_says_each_mark_once(tmp_path):
    con = sqlite3.connect(tmp_path / "state.db")
    con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, started_at REAL, estimated_cost_usd REAL, actual_cost_usd REAL, title TEXT)")
    t = lambda *a: dt.datetime(*a, tzinfo=BNE).timestamp()
    con.executemany("INSERT INTO sessions VALUES (?,?,?,?,?)", [
        ("old-session", t(2026, 10, 31, 22, 0), 80.0, None, "October"),
        ("aaaa1111", t(2026, 11, 2, 9, 5), 16.5, None, "Big chat"),
        ("bbbb2222", t(2026, 11, 3, 14, 0), 40.0, None, None)])
    con.commit()
    now = dt.datetime(2026, 11, 10, 7, 0, tzinfo=BNE)
    first = cost_mod.watch(tmp_path, now)
    assert first[0] == "COST: November so far $56.50, past $50 (Hermes's estimate)."
    assert 'one chat "Big chat" is at $16.50, past $15 (started Monday 2 November, 9:05 am Brisbane; session aaaa1111)' in first[1]
    assert any("bbbb2222" in line and "past $30" in line for line in first)
    assert cost_mod.watch(tmp_path, now) == []                                          # said once
    con.execute("UPDATE sessions SET estimated_cost_usd = 31.0 WHERE id = 'aaaa1111'")
    con.commit()
    second = cost_mod.watch(tmp_path, now)
    assert any("aaaa1111" in line and "past $30" in line for line in second)
    assert not any("so far" in line for line in second)                                 # still under $100


def _costs(profile, rows):
    """Made-up chats and running totals in a made-up profile's state.db (a chat already there gets its new total)."""
    con = sqlite3.connect(profile / "state.db")
    con.execute("CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, started_at REAL, estimated_cost_usd REAL, actual_cost_usd REAL, title TEXT)")
    con.executemany("INSERT OR REPLACE INTO sessions VALUES (?,?,?,?,?)", rows)
    con.commit()
    con.close()


def test_a_chat_that_runs_on_past_the_1st_counts_what_it_spent_in_the_new_month(tmp_path):
    """R90: the month counted only chats started in it, so a chat that ran on past the 1st dropped out of the new month's
    total and its $15 alarms. Spend counts in the month it happened."""
    t = lambda *a: dt.datetime(*a, tzinfo=BNE).timestamp()
    _costs(tmp_path, [("october1", t(2026, 10, 5, 10, 0), 70.0, None, "Early October"),
                      ("runs-on1", t(2026, 10, 31, 18, 0), 16.0, None, "Runs on")])
    october = cost_mod.watch(tmp_path, dt.datetime(2026, 10, 31, 21, 11, tzinfo=BNE))      # the last look before the 1st
    assert october[0] == "COST: October so far $86.00, past $50 (Hermes's estimate)."
    assert any("runs-on1" in line and "past $15" in line for line in october)
    _costs(tmp_path, [("runs-on1", t(2026, 10, 31, 18, 0), 58.0, None, "Runs on"),         # $42 of it spent in November
                      ("november", t(2026, 11, 2, 9, 0), 10.0, None, None)])
    november = cost_mod.watch(tmp_path, dt.datetime(2026, 11, 3, 21, 11, tzinfo=BNE))
    assert november == ["COST: November so far $52.00, past $50 (Hermes's estimate).",
                        'COST: one chat "Runs on" is at $58.00, past $45 '
                        "(started Saturday 31 October, 6:00 pm Brisbane; session runs-on1)."]   # no mark said twice
    assert cost_mod.watch(tmp_path, dt.datetime(2026, 11, 3, 22, 0, tzinfo=BNE)) == []


def test_with_no_look_before_the_1st_an_older_chat_counts_from_the_watch_s_first_look(tmp_path):
    """What an older chat spent before the watch first looked can't be split by month, so none of it is this month's."""
    t = lambda *a: dt.datetime(*a, tzinfo=BNE).timestamp()
    _costs(tmp_path, [("october1", t(2026, 10, 31, 22, 0), 80.0, None, "October"),
                      ("november", t(2026, 11, 2, 9, 0), 48.0, None, None)])
    first = cost_mod.watch(tmp_path, dt.datetime(2026, 11, 10, 21, 11, tzinfo=BNE))
    assert first == ["COST: one chat is at $48.00, past $45 (started Monday 2 November, 9:00 am Brisbane; session november)."]
    _costs(tmp_path, [("october1", t(2026, 10, 31, 22, 0), 85.0, None, "October")])      # $5 more, in November
    assert cost_mod.watch(tmp_path, dt.datetime(2026, 11, 11, 21, 11, tzinfo=BNE)) == [
        "COST: November so far $53.00, past $50 (Hermes's estimate).",
        'COST: one chat "October" is at $85.00, past $75 (started Saturday 31 October, 10:00 pm Brisbane; session october1).']


def test_a_look_from_before_last_month_is_not_a_look_before_the_1st(tmp_path):
    """The watch was off all October: what a September chat spent since September's look may be October's, so it isn't
    put on November."""
    t = lambda *a: dt.datetime(*a, tzinfo=BNE).timestamp()
    _costs(tmp_path, [("long-one", t(2026, 9, 20, 10, 0), 10.0, None, "Long one")])
    assert cost_mod.watch(tmp_path, dt.datetime(2026, 9, 30, 21, 11, tzinfo=BNE)) == []
    _costs(tmp_path, [("long-one", t(2026, 9, 20, 10, 0), 70.0, None, "Long one")])
    assert cost_mod.watch(tmp_path, dt.datetime(2026, 11, 10, 21, 11, tzinfo=BNE)) == []


def test_a_missed_clock_stays_in_sight_as_overdue(case):
    """The outside review's C21: a live clock whose day passed with no tick dropped off the list, the alarms and the footer."""
    from arepo.clocks import upcoming
    from arepo.progress import open_register
    con = alarms_mod.open_ro(str(case))
    lines = alarms_mod.alarms(con, as_of="2026-11-11T20:00:00+00:00")        # the day after K1 fell due
    up = upcoming(con, as_of="2026-11-11T20:00:00+00:00")
    reg = open_register(con, as_of="2026-11-11T20:00:00+00:00")
    con.close()
    assert "K1 OVERDUE by 1 day: Reply brief due" in "\n".join(lines)
    assert [c["clock_id"] for c in up["overdue"]["items"]] == ["K1"] and "K5" not in str(up["overdue"])   # vacated: not overdue
    assert "1 overdue" in reg["footer"] and reg["overdue_clocks"]["items"][0]["clock_id"] == "K1"
