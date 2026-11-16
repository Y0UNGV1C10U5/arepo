"""The cost line for the next-steps panel: the last turn, this chat, and the month so far. Made-up figures only."""
import datetime as dt
import importlib.util
import sqlite3
from pathlib import Path
from zoneinfo import ZoneInfo

SCRIPT = Path(__file__).resolve().parent.parent / "hermes" / "cost_report.py"
spec = importlib.util.spec_from_file_location("cost_report", SCRIPT)
cost = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cost)
BNE = ZoneInfo("Australia/Brisbane")


def _profile(tmp_path):
    con = sqlite3.connect(tmp_path / "state.db")
    con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, started_at REAL, estimated_cost_usd REAL, actual_cost_usd REAL, cost_status TEXT)")
    t = lambda *a: dt.datetime(*a, tzinfo=BNE).timestamp()
    con.executemany("INSERT INTO sessions VALUES (?,?,?,?,?)", [
        ("old", t(2026, 10, 31, 23, 0), 9.0, None, "estimated"),          # October in Brisbane: not this month
        ("a", t(2026, 11, 1, 0, 30), 1.25, None, "estimated"),
        ("b", t(2026, 11, 9, 20, 0), 0.40, None, "estimated"),
    ])
    con.commit()
    return con


def test_the_month_counts_brisbane_s_calendar_month_and_the_last_turn_is_since_the_last_look(tmp_path):
    con = _profile(tmp_path)
    now = dt.datetime(2026, 11, 10, 9, 0, tzinfo=BNE)
    first = cost.report(str(tmp_path), "b", now)
    assert first == {"month": 1.65, "month_name": "November", "kind": "Hermes's estimate", "chat": 0.4, "last_turn": 0.4}
    con.execute("UPDATE sessions SET estimated_cost_usd = 0.55 WHERE id = 'b'")
    con.commit()
    second = cost.report(str(tmp_path), "b", now)
    assert second["last_turn"] == 0.15 and second["chat"] == 0.55 and second["month"] == 1.8
    assert cost.line(second) == "cost: last turn $0.15 · this chat $0.55 · November so far $1.80 (Hermes's estimate)"
    assert cost.line(cost.report(str(tmp_path), None, now)) == "cost: November so far $1.80 (Hermes's estimate)"


def test_an_actual_figure_beats_the_estimate(tmp_path):
    con = _profile(tmp_path)
    con.execute("UPDATE sessions SET actual_cost_usd = 2.0 WHERE id = 'a'")
    con.commit()
    r = cost.report(str(tmp_path), None, dt.datetime(2026, 11, 10, 9, 0, tzinfo=BNE))
    assert r["month"] == 2.4 and r["kind"] == "actual"


def test_it_writes_only_one_small_file_per_chat_and_its_description_says_so(tmp_path):
    _profile(tmp_path).close()
    db_before = (tmp_path / "state.db").read_bytes()
    before = {p for p in tmp_path.rglob("*")}
    now = dt.datetime(2026, 11, 10, 9, 0, tzinfo=BNE)
    cost.report(str(tmp_path), "b", now)
    cost.report(str(tmp_path), None, now)
    assert (tmp_path / "state.db").read_bytes() == db_before
    new_files = sorted(p.relative_to(tmp_path).as_posix() for p in set(tmp_path.rglob("*")) - before if p.is_file())
    assert new_files == ["cache/cost_report/b.json"]
    doc = cost.__doc__ or ""
    assert "never writes" not in doc and "cache/cost_report/" in doc
