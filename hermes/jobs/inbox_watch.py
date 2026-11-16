#!/usr/bin/env python3
"""Inbox watch, for a scheduled job that runs with no AI: a few lines when new files have arrived in the case folder's
Inbox and aren't in the record yet, nothing otherwise. Each arrival is said once.

It reads the case database read-only and lists the Inbox by name (Arepo's own inbox_left). It opens no file, takes
nothing in, and changes nothing in the case folder. What it has already said it remembers in the profile's own cache
(cache/inbox_watch/seen.json), outside the case folder. A delivery folder kept in the Inbox is left alone.

Run it with the Python that has Arepo installed (the job's --interpreter). The database is the one the profile's
Arepo plug opens (config.yaml: mcp_servers → arepo → --db), unless AREPO_DB names another.

  inbox_watch.py [--db PATH] [--profile DIR]
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from clock_alarms import PROFILE, case_db  # noqa: E402  (the same database lookup)

ZONE = ZoneInfo("Australia/Brisbane")
NAMES = 20                                  # at most this many names in one notice; the rest are counted, never dropped
HOW = ("To take them in: open a chat from the Hillside project 'Intake (Sonnet 5.5)', say \"load intake\", "
       "then \"take in the Inbox\".")


def open_ro(path: str) -> sqlite3.Connection:
    """The case database, read-only, after checking it's the schema this Arepo reads."""
    from arepo import db
    if not os.path.exists(path):
        raise SystemExit(f"INBOX WATCH: there's no case database at {path}.")
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    version = db.get_meta(con, "schema_version")
    if version != db.SCHEMA_VERSION:
        raise SystemExit(f"INBOX WATCH: the case database is schema {version}; this job needs schema {db.SCHEMA_VERSION}. "
                         "Nothing was looked at.")
    return con


def _when(t: dt.datetime) -> str:
    t = t.astimezone(ZONE)
    hour = t.strftime("%I").lstrip("0") or "12"
    return f"{t:%A} {t.day} {t:%B}, {hour}:{t:%M} {t.strftime('%p').lower()} Brisbane"


def _n(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def watch(con: sqlite3.Connection, seen_path: Path, now: dt.datetime | None = None) -> list[str]:
    """The notice, as lines: empty when nothing new has arrived since the last look."""
    from arepo.drafts import case_folder
    from arepo.filing import inbox_left
    now = (now or dt.datetime.now(ZONE)).astimezone(ZONE)
    left, root = inbox_left(con), case_folder(con)
    unknown = {}
    for r in left["items"]:
        if r["what"] != "not in the record":
            continue
        try:
            size = os.path.getsize(os.path.join(root, *r["file"].split("/")))
        except OSError:                     # gone between the listing and now: it isn't waiting
            continue
        unknown[r["file"]] = size
    seen_path = Path(seen_path)
    try:
        seen = json.loads(seen_path.read_text(encoding="utf-8"))
        first = not isinstance(seen.get("files"), dict)
    except (OSError, ValueError):
        seen, first = {}, True
    before = {} if first else seen["files"]
    new = sorted(f for f, size in unknown.items() if before.get(f) != size)
    lines = []
    if new:
        docs = [r for r in left["items"] if r["what"] == "document"]
        tray = sum(1 for r in docs if r["intake"] == "not started")
        going = sum(1 for r in docs if r["intake"] == "in progress")
        if first:
            lines.append(f"INBOX WATCH: {_n(len(new), 'file', 'files')} in the Inbox the record doesn't know (the watch's first look):")
        else:
            lines.append(f"INBOX WATCH: {_n(len(new), 'new file', 'new files')} in the Inbox since the last look "
                         f"({_when(dt.datetime.fromisoformat(seen['looked_at']))}):")
        lines += [f"  {f}" for f in new[:NAMES]]
        if len(new) > NAMES:
            lines.append(f"  … and {len(new) - NAMES} more (inbox_left lists them all).")
        lines.append(f"Waiting in the Inbox now: {_n(len(unknown), 'file', 'files')} the record doesn't know, {tray} in the tray, not "
                     f"started, {going} part-way through intake.")
        lines.append(HOW)
    seen_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = seen_path.with_suffix(f".{os.getpid()}")
    tmp.write_text(json.dumps({"looked_at": now.isoformat(), "files": unknown}), encoding="utf-8")
    os.replace(tmp, seen_path)
    return lines


def main(argv: list[str]) -> int:
    profile = Path(argv[argv.index("--profile") + 1]) if "--profile" in argv else PROFILE
    path = argv[argv.index("--db") + 1] if "--db" in argv else case_db(profile)
    con = open_ro(path)
    try:
        out = watch(con, profile / "cache" / "inbox_watch" / "seen.json")
    finally:
        con.close()
    if out:
        print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
