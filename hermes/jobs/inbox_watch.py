#!/usr/bin/env python3
"""Inbox watch, for a scheduled job that runs with no AI: a few lines when new files have arrived in the case folder's
Inbox and aren't in the record yet, nothing otherwise. Each arrival is said once.

It reads the case database read-only and lists the Inbox by name (Arepo's own inbox_left, told not to look for
missing documents, which is the one thing in it that reads files). Arrivals are told apart by name, size and
modification time (os.stat). It opens no case file and reads no file contents; a recorded document that has gone
missing is reported as missing but not searched for. A file changed in the last two minutes is still arriving: it
isn't said or remembered yet, and is said once on the first look after it has settled. It takes nothing in and changes
nothing in the case folder. What it has already said it remembers in the profile's own cache
(cache/inbox_watch/seen.json), outside the case folder, saved only after the notice is printed. It also says, once, when
a filing was cut short and hasn't been put right (Arepo's plan file, read through inbox_left). A delivery folder kept
in the Inbox is left alone.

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
STUCK = 600                                 # a filing plan older than this many seconds is an interrupted filing, not one running now
SETTLE = 120                                # a file changed within this many seconds of now is still arriving: not said yet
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
    try:
        version = db.get_meta(con, "schema_version")
    except db.ArepoError as e:          # R124: another program holds the record; say so in one line, no traceback
        con.close()
        raise SystemExit(f"INBOX WATCH: {e} Nothing was looked at.") from None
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


def _same(before, now) -> bool:
    """Is this the file said before? Same size and same modification time; a remembered time of None (from an old
    memory of plain sizes) matches on size alone, so an upgrade doesn't repeat old notices."""
    return before is not None and before[0] == now[0] and (before[1] is None or before[1] == now[1])


def watch(con: sqlite3.Connection, seen_path: Path, now: dt.datetime | None = None) -> tuple[list[str], dict]:
    """(the notice as lines, what to remember). The lines are empty when nothing new has arrived since the last look.
    Nothing is written here: the caller prints the notice, and only then passes the memory to remember(). So a crash
    between the two repeats the notice next hour, never loses it."""
    from arepo.drafts import case_folder
    from arepo.filing import inbox_left
    now = (now or dt.datetime.now(ZONE)).astimezone(ZONE)
    left, root = inbox_left(con, look_for_missing=False), case_folder(con)
    unknown, arriving = {}, 0
    for r in left["items"]:
        if r["what"] != "not in the record":
            continue
        try:
            st = os.stat(os.path.join(root, *r["file"].split("/")))     # name, size and time only; the file is never opened
        except OSError:                     # gone between the listing and now: it isn't waiting
            continue
        if 0 <= now.timestamp() - st.st_mtime_ns / 1e9 < SETTLE:     # a time ahead of the clock isn't "just changed"
            arriving += 1                   # still being put there: not said, not remembered; said once on the first look after it settles
            continue
        unknown[r["file"]] = [st.st_size, st.st_mtime_ns]
    seen_path = Path(seen_path)
    try:
        seen = json.loads(seen_path.read_text(encoding="utf-8"))
        first = not isinstance(seen.get("files"), dict)
    except (OSError, ValueError):
        seen, first = {}, True
    before = {} if first else {f: (v if isinstance(v, list) else [v, None]) for f, v in seen["files"].items()}   # an old file holds plain sizes
    new = sorted(f for f, v in unknown.items() if not _same(before.get(f), v))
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
        wait = f"Waiting in the Inbox now: {_n(len(unknown), 'file', 'files')} the record doesn't know"
        if arriving:                        # files still arriving aren't counted above; say so
            wait += f" ({arriving} still arriving, not listed yet)"
        lines.append(f"{wait}, {tray} in the tray, not started, {going} part-way through intake.")
        lines.append(HOW)
    # A filing cut short more than ten minutes ago (a kill, a power cut) stops every later filing until it is put right:
    # said once for each such filing. A younger plan is a filing running now.
    plan = left.get("interrupted_filing") or {}
    stuck = f"{plan.get('doc_id') or 'its plan can not be read'}|{plan.get('to') or ''}" if plan and plan.get("age_seconds", 0) > STUCK else None
    if stuck and stuck != (None if first else seen.get("interrupted")):
        lines.append(f"{'' if lines else 'INBOX WATCH: '}{'A' if lines else 'a'} filing was interrupted ({plan.get('doc_id') or 'its plan can not be read'}) "
                     "and hasn't been put right. Until it is, nothing can be filed away. The next filing in Hillside puts the files "
                     "back first; if Hillside says it can't, tell Hermes in the build chat.")
    return lines, {"looked_at": now.isoformat(), "files": unknown, **({"interrupted": stuck} if stuck else {})}


def remember(seen_path: Path, memory: dict) -> None:
    """Replace the profile's memory of what has been said. Run only after the notice has been printed and flushed."""
    seen_path = Path(seen_path)
    seen_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = seen_path.with_suffix(f".{os.getpid()}")
    tmp.write_text(json.dumps(memory), encoding="utf-8")
    os.replace(tmp, seen_path)


def main(argv: list[str]) -> int:
    profile = Path(argv[argv.index("--profile") + 1]) if "--profile" in argv else PROFILE
    path = argv[argv.index("--db") + 1] if "--db" in argv else case_db(profile)
    con = open_ro(path)
    try:
        seen = profile / "cache" / "inbox_watch" / "seen.json"
        out, memory = watch(con, seen)
    finally:
        con.close()
    if out:
        print("\n".join(out))
    sys.stdout.flush()                      # said first; only then remembered. A crash in between repeats the notice next hour
    remember(seen, memory)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
