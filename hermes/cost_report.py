#!/usr/bin/env python3
"""What Hermes has spent: the last turn, this chat, and the month so far. One line, for the next-steps panel.

Hermes keeps a running cost estimate for every chat in its own database (state.db, from the token counts each
answer reports and its price list). It only reads that database. To work out the last turn it keeps one small file per chat in the profile's cache
(cache/cost_report/), so it does write that, and nothing else. The "last turn" is what the chat has spent
since the last time this was run in that chat, so run it once a turn, when the panel is shown. The month is the
calendar month in Brisbane, and counts every chat in this Hermes profile.

  cost_report.py [--profile DIR] [--session ID] [--json]

The session comes from HERMES_SESSION_ID, which Hermes sets for the commands it runs. Figures are Hermes's
estimates unless Anthropic's own figure came back (then "actual").
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Australia/Brisbane")


def _spent(row) -> float:
    actual, estimated = row["actual_cost_usd"], row["estimated_cost_usd"]
    return float(actual if actual is not None else (estimated or 0.0))


def report(profile: str, session: str | None, now: dt.datetime | None = None) -> dict:
    now = now or dt.datetime.now(ZONE)
    start = now.astimezone(ZONE).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    con = sqlite3.connect(f"file:{Path(profile, 'state.db')}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT id, started_at, estimated_cost_usd, actual_cost_usd, cost_status FROM sessions "
                       "WHERE started_at >= ?", (start.timestamp(),)).fetchall()
    month = sum(_spent(r) for r in rows)
    actual = any(r["actual_cost_usd"] is not None for r in rows)
    out = {"month": round(month, 2), "month_name": start.strftime("%B"), "kind": "actual" if actual else "Hermes's estimate"}
    if session:
        r = con.execute("SELECT id, estimated_cost_usd, actual_cost_usd FROM sessions WHERE id = ?", (session,)).fetchone()
        if r:
            chat = _spent(r)
            seen_path = Path(profile, "cache", "cost_report", f"{session}.json")
            try:
                before = json.loads(seen_path.read_text(encoding="utf-8")).get("chat", 0.0)
            except (OSError, ValueError):
                before = 0.0
            out.update(chat=round(chat, 2), last_turn=round(max(chat - before, 0.0), 2))
            seen_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = seen_path.with_suffix(f".{os.getpid()}")
            tmp.write_text(json.dumps({"chat": chat, "at": now.isoformat()}), encoding="utf-8")
            os.replace(tmp, seen_path)
    con.close()
    return out


def line(r: dict) -> str:
    parts = []
    if "last_turn" in r:
        parts.append(f"last turn ${r['last_turn']:.2f}")
        parts.append(f"this chat ${r['chat']:.2f}")
    parts.append(f"{r['month_name']} so far ${r['month']:.2f}")
    return "cost: " + " · ".join(parts) + f" ({r['kind']})"


def main(argv: list[str]) -> int:
    profile = os.environ.get("HERMES_HOME") or str(Path(__file__).resolve().parent.parent)
    session = os.environ.get("HERMES_SESSION_ID")
    if "--profile" in argv:
        profile = argv[argv.index("--profile") + 1]
    if "--session" in argv:
        session = argv[argv.index("--session") + 1]
    r = report(profile, session)
    print(json.dumps(r) if "--json" in argv else line(r))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
