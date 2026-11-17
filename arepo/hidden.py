"""Taking things out of view, and bringing them back (R101, the first strength of taking things out of the record).

Andy, 16 November 2026: "its my record my app, if i want something out we take it out". Out of view is the gentle strength: the
thing goes out of every list, page, search and session start, and out of the AI's sight, but it is still kept whole and checked,
and it can be brought back. Nothing is deleted, and no file is moved. (Erasing for good is a later, separate step.)

Each change is a row of its own in taken_out and its own line in the log; the latest change for a thing decides whether it is out
of view. Every reader goes through this one filter: hidden_ids(con), or the view hidden_now that SQL reads use."""
from __future__ import annotations

import sqlite3


def not_hidden(column: str) -> str:
    """An SQL condition for a read: this column's id is not out of view. Every list reads through it."""
    return f"{column} NOT IN (SELECT item_id FROM hidden_now)"


def hidden_ids(con: sqlite3.Connection) -> set:
    """Every id that is out of view now: what was taken out and not brought back, and a document's pages and banked words."""
    return {r[0] for r in con.execute("SELECT item_id FROM hidden_now")}


def is_hidden(con: sqlite3.Connection, item_id: str) -> bool:
    return bool(con.execute("SELECT 1 FROM hidden_now WHERE item_id = ?", ((item_id or "").strip(),)).fetchone())
