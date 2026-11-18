#!/usr/bin/env python3
"""Clock alarms, for a scheduled job that runs with no AI: the live clocks falling due today, tomorrow, in 3 days or in
7 days (counted in the case's first time zone), each with its record number and both time zones. Prints nothing when
there's nothing to say, so the job stays silent. Reads the case database read-only and changes nothing.

Run it with the Python that has Arepo installed (the job's --interpreter). The database is the one the profile's
Arepo plug opens (config.yaml: mcp_servers → arepo → --db), unless AREPO_DB names another.

  clock_alarms.py [--db PATH] [--as-of YYYY-MM-DDTHH:MM+00:00]
"""
from __future__ import annotations

import os
import re
import sqlite3
import sys
from pathlib import Path

THRESHOLDS = (0, 1, 3, 7)
OVERDUE_ALARMS = (1, 3, 7)
PROFILE = Path(__file__).resolve().parent.parent


def _yaml(text: str):
    """The settings, read with whichever YAML reader this Python has (as the record guard reads them); None with none."""
    for load in (lambda t: __import__("yaml").safe_load(t), lambda t: __import__("hermes_yaml").safe_load(t),
                 lambda t: __import__("ruamel.yaml", fromlist=["YAML"]).YAML(typ="safe", pure=True).load(t)):
        try:
            return load(text)
        except ImportError:
            continue
    return None


def case_db(profile: Path = PROFILE) -> str:
    """The case database the profile's Arepo plug opens: the last --db in mcp_servers → arepo → args, however the YAML is
    laid out (a list down the page or inline). A Python with no YAML reader falls back to the list-down-the-page form, with a long path folded onto several lines or not."""
    if os.environ.get("AREPO_DB"):
        return os.environ["AREPO_DB"]
    text = (Path(profile) / "config.yaml").read_text(encoding="utf-8")
    cfg = _yaml(text)
    if isinstance(cfg, dict):
        args = [str(a) for a in (((cfg.get("mcp_servers") or {}).get("arepo") or {}).get("args") or [])]
        named = [args[i + 1] for i, a in enumerate(args[:-1]) if a == "--db"] + [a[5:] for a in args if a.startswith("--db=")]
        if named:
            return named[-1]
    else:
        # No YAML reader in this Python. Hermes folds a long path (spaces in it) onto further, deeper-indented lines, which
        # YAML reads as one value with a space at each fold: every deeper-indented line after the item is part of the path.
        found = list(re.finditer(r"^([ \t]*)-[ \t]*--db[ \t]*\n\1-[ \t]*(.+(?:\n\1[ \t]+\S.*)*)", text, re.M))
        if found:
            v = " ".join(part.strip() for part in found[-1].group(2).split("\n")).strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
                v = v[1:-1]
            return v
    raise SystemExit("CLOCK ALARMS: can't find the case database in config.yaml (mcp_servers → arepo → --db).")


def open_ro(path: str) -> sqlite3.Connection:
    """The case database, read-only, after checking it's the schema this Arepo reads."""
    from arepo import db
    if not os.path.exists(path):
        raise SystemExit(f"CLOCK ALARMS: there's no case database at {path}.")
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        version = db.get_meta(con, "schema_version")
    except db.ArepoError as e:          # R124: another program holds the record; say so in one line, no traceback
        con.close()
        raise SystemExit(f"CLOCK ALARMS: {e} Nothing was checked.") from None
    if version != db.SCHEMA_VERSION:
        raise SystemExit(f"CLOCK ALARMS: the case database is schema {version}; this job needs schema {db.SCHEMA_VERSION} "
                         "(the rebuilt Arepo). Nothing was checked.")
    return con


def alarms(con: sqlite3.Connection, as_of=None) -> list[str]:
    from arepo import clocks
    up = clocks.upcoming(con, within_days=max(THRESHOLDS), as_of=as_of)
    lines = []
    for c in up["clocks"]:
        if c["days_to_go"] not in THRESHOLDS:
            continue
        when = {0: "TODAY", 1: "TOMORROW"}.get(c["days_to_go"], f"in {c['days_to_go']} days")
        second = f" · {c['in_second_zone']}" if c.get("in_second_zone") else ""
        lines.append(f"{c['clock_id']} {when}: {c['label']} — {c['in_first_zone']}{second}")
    for c in up.get("overdue", {}).get("items", []):
        if c["days_overdue"] not in OVERDUE_ALARMS:     # said on the first, third and seventh day after, not every day
            continue
        lines.append(f"{c['clock_id']} OVERDUE by {c['days_overdue']} day{'s' if c['days_overdue'] != 1 else ''}: {c['label']} — "
                     f"{c['in_first_zone']} (no tick yet saying it was met, moved or vacated)")
    if lines:
        lines.insert(0, f"CLOCK ALARMS ({up['today']}, {up['first_zone']}):")
    return lines


def main(argv: list[str]) -> int:
    path = argv[argv.index("--db") + 1] if "--db" in argv else case_db()
    as_of = argv[argv.index("--as-of") + 1] if "--as-of" in argv else None
    con = open_ro(path)
    try:
        out = alarms(con, as_of)
    finally:
        con.close()
    if out:
        print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
