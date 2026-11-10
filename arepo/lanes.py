"""What the three lanes beside the workbench have in common: fronts, evidence wanted, and drafts and filings.

Like working notes, a lane row is never part of the record, changes only by adding a version, and keeps every version
(the database enforces both). Each version's fingerprint goes in the audit log, so the checker can prove none was altered."""
from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass

from .db import ArepoError, audit, canonical, now, stamp_sha


@dataclass(frozen=True)
class Lane:
    name: str            # 'front', 'evidence', 'draft': the audit actions are '<name>-add' and '<name>-edit'
    table: str
    versions: str
    id_col: str
    fields: tuple        # the columns every version keeps, in fingerprint order
    what: str            # how a person would say it: 'front', 'evidence-wanted item', 'draft'


FRONT = Lane("front", "fronts", "front_versions", "front_id",
             ("kind", "title", "aim", "position", "win_if", "lose_if", "state", "came_from"), "front")
EVIDENCE = Lane("evidence", "evidence_wanted", "evidence_versions", "item_id",
                ("kind", "title", "body", "state", "coming_from", "settled_by", "came_from"), "evidence-wanted item")
DRAFT = Lane("draft", "drafts", "draft_versions", "draft_id",
             ("title", "kind", "front_id", "status", "current_file", "came_from"), "draft")
RULING = Lane("ruling", "rulings", "ruling_versions", "ruling_id",
              ("title", "words", "ruled_on", "source", "status", "superseded_by", "came_from"), "ruling")
DECISION = Lane("decision", "decisions", "decision_versions", "decision_id",
                ("question", "blocks", "status", "answer", "asked_on", "came_from"), "decision owed")
LANES = (FRONT, EVIDENCE, DRAFT, RULING, DECISION)
BULK_ACTIONS = {"fronts-from-legacy": FRONT, "evidence-from-legacy": EVIDENCE, "drafts-seed": DRAFT}
CLEAR = object()     # in update(): empty this field


def clean(s):
    s = (s or "").strip() if isinstance(s, str) else s
    return s if s not in ("",) else None


def version_sha(lane: Lane, row) -> str:
    """The fingerprint of one version of a lane row (a row of the table or of its versions table)."""
    return hashlib.sha256(canonical([lane.name] + [row[f] for f in lane.fields]).encode("utf-8")).hexdigest()


def row_stamp(row) -> str:
    """Who wrote this version of a note or lane row, when, and why, as a fingerprint for the log."""
    return stamp_sha(row["changed_at"], row["changed_by"], row["why"])


def file_sha(row) -> str:
    """The fingerprint of a recorded draft file's row: what it is, where it sits, and the file's own fingerprint."""
    return hashlib.sha256(canonical(["draft file", row["draft_id"], row["file_no"], row["label"], row["file_path"],
                                     row["sha256"], row["bytes"]]).encode("utf-8")).hexdigest()


def file_stamp(row) -> str:
    """Who recorded a draft file, when, and the note they left with it."""
    return stamp_sha(row["added_at"], row["added_by"], row["note"])


def get(con: sqlite3.Connection, lane: Lane, row_id: str):
    return con.execute(f"SELECT * FROM {lane.table} WHERE {lane.id_col} = ?", (row_id,)).fetchone()


def must_get(con, lane: Lane, row_id: str, looks_like: str):
    r = get(con, lane, row_id)
    if not r:
        raise ArepoError(f"There's no {lane.what} {row_id}. {looks_like}")
    return r


def insert(con: sqlite3.Connection, lane: Lane, row_id: str, values: dict, *, who: str, why: str, extra: dict = None,
           log: bool = True) -> str:
    """Write version 1 of a lane row. extra holds the columns that aren't versioned (place, legacy_ref)."""
    cols = {lane.id_col: row_id, **{f: values.get(f) for f in lane.fields}, "version": 1, "changed_at": now(),
            "changed_by": who, "why": why, **(extra or {})}
    con.execute(f"INSERT INTO {lane.table}({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", list(cols.values()))
    row = get(con, lane, row_id)
    if log:
        audit(con, who, f"{lane.name}-add", row_id, {"version": 1, "why": why, "sha256": version_sha(lane, row), "stamp": row_stamp(row)})
    return row_id


def update(con: sqlite3.Connection, lane: Lane, row_id: str, changes: dict, *, who: str, why: str):
    """Add a version with the changes (only the keys given; None means 'leave as it is', CLEAR means 'empty it').
    Returns the new version number, or None when nothing would change."""
    old = get(con, lane, row_id)
    new = {f: old[f] for f in lane.fields}
    for k, v in changes.items():
        if k not in lane.fields:
            raise ValueError(k)
        if v is CLEAR:
            new[k] = None
        elif v is not None:
            new[k] = v
    if all(new[f] == old[f] for f in lane.fields):
        return None
    version = old["version"] + 1
    sets = ", ".join(f"{f} = ?" for f in lane.fields)
    con.execute(f"UPDATE {lane.table} SET {sets}, version = ?, changed_at = ?, changed_by = ?, why = ? WHERE {lane.id_col} = ?",
                [new[f] for f in lane.fields] + [version, now(), who, why, row_id])
    row = get(con, lane, row_id)
    audit(con, who, f"{lane.name}-edit", row_id, {"version": version, "why": why, "sha256": version_sha(lane, row), "stamp": row_stamp(row)})
    return version


def versions(con: sqlite3.Connection, lane: Lane, row_id: str, history: bool = False) -> list:
    meta = ("version", "changed_at", "changed_by", "why")
    out = []
    for v in con.execute(f"SELECT * FROM {lane.versions} WHERE {lane.id_col} = ? ORDER BY version", (row_id,)):
        out.append({k: v[k] for k in v.keys() if k != lane.id_col} if history else {k: v[k] for k in meta})
    return out


def link(con: sqlite3.Connection, from_id: str, targets, who: str) -> list:
    """Add lane links (from a front, evidence item or draft to something). Returns the ones that are new."""
    added = []
    for t in targets:
        if con.execute("INSERT OR IGNORE INTO lane_links(from_id, target_id, added_at, added_by) VALUES (?,?,?,?)",
                       (from_id, t, now(), who)).rowcount:
            added.append(t)
    return added


def index(con: sqlite3.Connection, kind: str, object_id: str, title: str, text: str) -> None:
    con.execute("DELETE FROM search_index WHERE kind = ? AND object_id = ?", (kind, object_id))
    con.execute("INSERT INTO search_index(kind, object_id, title, text) VALUES (?, ?, ?, ?)", (kind, object_id, title, text or ""))


def who_why(who: str, why: str, doing: str) -> tuple:
    who, why = (who or "").strip(), (why or "").strip()
    if not who:
        raise ArepoError(f"Say who is {doing}: a person's name, or the AI's.")
    if not why:
        raise ArepoError("Say in a few words why it's changing; every version is kept with its reason.")
    return who, why
