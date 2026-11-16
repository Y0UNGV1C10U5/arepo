#!/usr/bin/env python3
"""Cost watch, for a scheduled job that runs with no AI: one line when Hermes's spending passes a mark, nothing otherwise.

  - The month (the calendar month in Brisbane; every chat in this profile, scheduled runs included) passing each $50.
  - Any one chat passing each $15 (the size of turn Andy wants a warning before), whichever month it started in.

Each mark is said once. Figures are Hermes's own estimates (from its price list and the token counts each answer
reports) unless Anthropic's own figure came back. Reads the profile's state.db read-only; remembers what it has said,
and where each chat stood at its last look, in cache/cost_watch/said.json.

The month counts what was spent in it, not which chats started in it. Hermes keeps only a running total for each chat,
so a chat that runs on past the 1st counts what it has spent since the watch's last look before the 1st. What was spent
between that look and midnight counts in the new month. With no look in the month just ended (the first run, or the
watch was off), what an older chat spent before the watch's first look this month can't be split by month, so it counts
from that look.

  cost_watch.py [--profile DIR]
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import sqlite3
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Australia/Brisbane")
MONTH_STEP = 50.0
CHAT_STEP = 15.0
PROFILE = Path(__file__).resolve().parent.parent


def _when(ts: float) -> str:
    t = dt.datetime.fromtimestamp(ts, ZONE)
    hour = t.strftime("%I").lstrip("0") or "12"
    return f"{t:%A} {t.day} {t:%B}, {hour}:{t:%M} {t.strftime('%p').lower()} Brisbane"


def watch(profile: Path = PROFILE, now: dt.datetime | None = None) -> list[str]:
    now = (now or dt.datetime.now(ZONE)).astimezone(ZONE)
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    con = sqlite3.connect(f"file:{Path(profile, 'state.db')}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    cols = {r[1] for r in con.execute("PRAGMA table_info(sessions)")}
    title = "title" if "title" in cols else "NULL"
    rows = con.execute(f"SELECT id, started_at, estimated_cost_usd, actual_cost_usd, {title} AS title FROM sessions").fetchall()
    con.close()
    spent = {r["id"]: float(r["actual_cost_usd"] if r["actual_cost_usd"] is not None else (r["estimated_cost_usd"] or 0.0)) for r in rows}
    said_path = Path(profile, "cache", "cost_watch", "said.json")
    try:
        said = json.loads(said_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        said = {}
    this, last = f"{start:%Y-%m}", f"{start - dt.timedelta(days=1):%Y-%m}"
    if said.get("month") != this or "start" not in said:
        if said.get("month") == last and "seen" in said:
            stood = said["seen"]                    # each chat at the last look before the 1st; one not in it had spent nothing
        else:                                       # no look in the month just ended: an older chat counts from this look
            stood = {r["id"]: spent[r["id"]] for r in rows if r["started_at"] < start.timestamp() and spent[r["id"]]}
        step = said.get("month_step", 0) if said.get("month") == this else 0
        said = {"month": this, "month_step": step, "chats": said.get("chats", {}), "start": stood}
    this_month = {i: max(v - said["start"].get(i, 0.0), 0.0) for i, v in spent.items()}
    rows = [r for r in rows if this_month[r["id"]] > 0]
    kind = "actual" if any(r["actual_cost_usd"] is not None for r in rows) else "Hermes's estimate"
    lines = []
    month = sum(this_month.values())
    step = math.floor(month / MONTH_STEP)
    if step > said["month_step"]:
        lines.append(f"COST: {start:%B} so far ${month:.2f}, past ${step * MONTH_STEP:.0f} ({kind}).")
        said["month_step"] = step
    for r in sorted(rows, key=lambda r: r["started_at"]):
        s = math.floor(spent[r["id"]] / CHAT_STEP)
        if s >= 1 and s > said["chats"].get(r["id"], 0):
            name = f" \"{r['title']}\"" if r["title"] else ""
            lines.append(f"COST: one chat{name} is at ${spent[r['id']]:.2f}, past ${s * CHAT_STEP:.0f} "
                         f"(started {_when(r['started_at'])}; session {r['id'][:8]}).")
            said["chats"][r["id"]] = s
    said["seen"] = {i: v for i, v in spent.items() if v}
    said_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = said_path.with_suffix(f".{os.getpid()}")
    tmp.write_text(json.dumps(said), encoding="utf-8")
    os.replace(tmp, said_path)
    return lines


def main(argv: list[str]) -> int:
    profile = Path(argv[argv.index("--profile") + 1]) if "--profile" in argv else PROFILE
    out = watch(profile)
    if out:
        print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
