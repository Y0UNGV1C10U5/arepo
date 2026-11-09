"""Opening a case database, the audit chain, and small shared helpers."""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import sqlite3
from importlib import resources

SCHEMA_VERSION = "2"
GENESIS = "0" * 64


class ArepoError(Exception):
    """An error with a plain-English message meant for a person."""


def now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def connect(path: str, create: bool = False) -> sqlite3.Connection:
    """Open a case database. With create=True a new one is made if it doesn't exist."""
    if not create and not os.path.exists(path):
        raise ArepoError(f"There's no case database at {path}. Check the path, or create one first with 'arepo init'.")
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    if create:
        schema = resources.files("arepo").joinpath("schema.sql").read_text(encoding="utf-8")
        con.executescript(schema)
        set_meta(con, "schema_version", SCHEMA_VERSION)
        con.commit()
    else:
        version = get_meta(con, "schema_version")
        if version is None:
            raise ArepoError(f"{path} isn't an Arepo case database (it has no schema version).")
        if version != SCHEMA_VERSION:
            raise ArepoError(f"{path} was made by an older Arepo (schema {version}; this one reads schema {SCHEMA_VERSION}). "
                             "While the old files are the master, rebuild it with 'arepo import-legacy' into a new file.")
    return con


def next_id(con: sqlite3.Connection, table: str, column: str, prefix: str, width: int = 0) -> str:
    """The next free id like OI7 or DOC0379: one more than the highest number already used with that prefix."""
    best = 0
    for (v,) in con.execute(f"SELECT {column} FROM {table} WHERE {column} LIKE ?", (prefix + "%",)):
        tail = v[len(prefix):]
        if tail.isdigit():
            best = max(best, int(tail))
    return f"{prefix}{best + 1:0{width}d}" if width else f"{prefix}{best + 1}"


def get_meta(con: sqlite3.Connection, key: str):
    try:
        row = con.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    except sqlite3.OperationalError:
        return None
    return row["value"] if row else None


def set_meta(con: sqlite3.Connection, key: str, value: str) -> None:
    con.execute("INSERT INTO meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _row_hash(prev_hash: str, at: str, actor: str, action: str, object_id, detail_json: str) -> str:
    payload = canonical({"prev": prev_hash, "at": at, "actor": actor, "action": action, "object": object_id, "detail": detail_json})
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def audit(con: sqlite3.Connection, actor: str, action: str, object_id=None, detail=None) -> str:
    """Add one row to the audit log and return its hash."""
    last = con.execute("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
    prev = last["hash"] if last else GENESIS
    at = now()
    detail_json = canonical(detail or {})
    h = _row_hash(prev, at, actor, action, object_id, detail_json)
    con.execute(
        "INSERT INTO audit(at, actor, action, object_id, detail_json, prev_hash, hash) VALUES (?,?,?,?,?,?,?)",
        (at, actor, action, object_id, detail_json, prev, h),
    )
    return h


def verify_audit(con: sqlite3.Connection):
    """Walk the audit chain. Returns (total_rows, first_bad_seq or None)."""
    total = con.execute("SELECT count(*) FROM audit").fetchone()[0]
    prev = GENESIS
    for row in con.execute("SELECT * FROM audit ORDER BY seq"):
        expected = _row_hash(prev, row["at"], row["actor"], row["action"], row["object_id"], row["detail_json"])
        if row["prev_hash"] != prev or row["hash"] != expected:
            return total, row["seq"]
        prev = row["hash"]
    return total, None


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
