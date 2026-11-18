#!/usr/bin/env python3
"""The nightly record check and backup, for a scheduled job that runs with no AI.

1. Runs Arepo's record check (no AI involved) on the case database, read-only, fingerprinting every file the record
   holds again. Prints the check's report only when something must be fixed.
2. When the record has changed since the last backup (its audit log has grown), saves a copy of the database:
   Backups/arepo/{database name}_{YYYY-MM-DD_HHMM}.db.gz beside the database, made with SQLite's own backup (safe while
   the plug has the database open) and checked whole before it is compressed, with its fingerprint written beside it
   (NAME.sha256) and then proved (arepo verify-backup: whole, checks clean, its log the live record's own beginning).
   Old backups are never deleted.

Silent when all is well. Run it with the Python that has Arepo installed (the job's --interpreter). The database is the
one the profile's Arepo plug opens, unless AREPO_DB or --db names another.

  nightly_check.py [--db PATH] [--no-files]
"""
from __future__ import annotations

import datetime as dt
import gzip
import json
import os
import sqlite3
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from clock_alarms import PROFILE, case_db  # noqa: E402  (the same database lookup)

ZONE = ZoneInfo("Australia/Brisbane")
REPORT_LINES = 60


def _sha256(path) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check(con: sqlite3.Connection, files: bool = True) -> list[str]:
    from arepo.check import run_check
    report, blocking, _ = run_check(con, files=files)
    if not blocking:
        return []
    lines = report.splitlines()
    more = len(lines) - REPORT_LINES
    return [f"RECORD CHECK: {blocking} thing(s) must be fixed."] + lines[:REPORT_LINES] + (
        [f"… and {more} more lines: run the record check in a chat to see them all."] if more > 0 else [])


def backup(db_path: str, state_file: Path, now: dt.datetime | None = None) -> list[str]:
    now = (now or dt.datetime.now(ZONE)).astimezone(ZONE)
    src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        audit = src.execute("SELECT coalesce(max(rowid), 0) FROM audit").fetchone()[0]
        try:
            last = json.loads(state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            last = {}
        if last.get("audit") == audit and last.get("db") == db_path and last.get("file") and Path(last["file"]).exists():
            return []
        folder = Path(db_path).parent / "Backups" / "arepo"
        stem = f"{Path(db_path).stem}_{now:%Y-%m-%d_%H%M}"
        out = folder / f"{stem}.db.gz"
        if out.exists():
            return [f"BACKUP: not made, {out.name} already exists."]
        mem = sqlite3.connect(":memory:")          # copied in memory, so no loose temporary file is left anywhere
        try:
            src.backup(mem)
            ok = mem.execute("PRAGMA integrity_check").fetchone()[0]
            data = mem.serialize() if ok == "ok" else b""
        finally:
            mem.close()
    finally:
        src.close()
    if ok != "ok":
        return [f"BACKUP: not made; the copy failed SQLite's integrity check ({ok})."]
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / f".{stem}.db.gz.part"
    with gzip.open(part, "xb") as g:
        g.write(data)
    os.replace(part, out)                          # the finished file takes its name in one step
    with open(f"{out}.sha256", "x", encoding="utf-8") as f:     # its fingerprint, for arepo verify-backup
        f.write(f"{_sha256(out)}  {out.name}\n")
    from arepo.db import verify_backup
    proof = verify_backup(db_path, str(out))
    if proof.get("busy"):      # busy is only ever the proof's one and only problem: nothing is proved, nothing is found wrong
        return [f"BACKUP: {out.name} was made, but is not proved this time: the record is busy (another program is using it). "
                f"Nothing is marked as done, so the next night makes and proves a fresh backup; or run `arepo verify-backup` on it in a moment."]
    if proof["problems"]:
        return [f"BACKUP: {out.name} was made but doesn't prove out: " + "; ".join(proof["problems"]) + "."]
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({"audit": audit, "db": db_path, "file": str(out), "at": now.isoformat()}), encoding="utf-8")
    return []


def main(argv: list[str]) -> int:
    path = argv[argv.index("--db") + 1] if "--db" in argv else case_db()
    from clock_alarms import open_ro
    con = open_ro(path)
    try:
        out = check(con, files="--no-files" not in argv)
    finally:
        con.close()
    out += backup(path, PROFILE / "cache" / "nightly_check" / "last_backup.json")
    if out:
        print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
