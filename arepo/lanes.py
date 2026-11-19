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
# The four tables of format 12. The order of each one's fields is part of the record format: it is frozen once shipped (a column added
# later goes at the end and counts only when set).
DOCKET = Lane("docket", "docket", "docket_versions", "docket_id",
              ("roa_no", "filed_on", "entry_text", "entry_kind", "party", "doc_id", "first_stamp", "last_stamp", "register_stamp", "state",
               "came_from"), "docket entry")
DISCOVERY = Lane("discovery", "discovery", "discovery_versions", "discovery_id",
                 ("role", "direction", "kind", "set_no", "title", "party", "in_reply_to", "draft_id", "paper_doc", "transcript_doc",
                  "proof_stamp", "served_on", "served_how", "due_on", "rule_text", "event_on", "clock_proposal", "status", "body",
                  "came_from"), "discovery item")
AUTHORITY = Lane("authority", "authorities", "authority_versions", "authority_id",
                 ("kind", "citation", "name", "pinpoint", "says", "quote", "copy_doc", "copy_stamp", "status", "good_law", "checked_by",
                  "checked_at", "how_checked", "good_law_note", "came_from"), "authority")
COST = Lane("cost", "costs", "cost_versions", "cost_id",
            ("direction", "category", "description", "amount_cents", "currency", "incurred_on", "payee", "proof_doc", "proof_stamp", "status",
             "allowed_cents", "ruling_stamp", "paid_on", "came_from"), "cost")
LANES = (FRONT, EVIDENCE, DRAFT, RULING, DECISION, DOCKET, DISCOVERY, AUTHORITY, COST)
BULK_ACTIONS = {"fronts-from-legacy": FRONT, "evidence-from-legacy": EVIDENCE, "drafts-seed": DRAFT, "docket-load": DOCKET}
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
    """The row, or a plain refusal: there's none, or it was taken out of view (and then only that is said)."""
    from .hidden import refuse_if_hidden
    refuse_if_hidden(con, row_id)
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


def update(con: sqlite3.Connection, lane: Lane, row_id: str, changes: dict, *, who: str, why: str, detail: dict = None):
    """Add a version with the changes (only the keys given; None means 'leave as it is', CLEAR means 'empty it').
    detail: more words for the log line (the discovery table names the proposal it made in the same step).
    Returns the new version number, or None when nothing would change."""
    from .hidden import refuse_if_hidden
    refuse_if_hidden(con, row_id)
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
    audit(con, who, f"{lane.name}-edit", row_id, {"version": version, "why": why, "sha256": version_sha(lane, row), "stamp": row_stamp(row),
                                                  **(detail or {})})
    return version


def versions(con: sqlite3.Connection, lane: Lane, row_id: str, history: bool = False) -> list:
    meta = ("version", "changed_at", "changed_by", "why")
    out = []
    for v in con.execute(f"SELECT * FROM {lane.versions} WHERE {lane.id_col} = ? ORDER BY version", (row_id,)):
        out.append({k: v[k] for k in v.keys() if k != lane.id_col} if history else {k: v[k] for k in meta})
    return out


def link(con: sqlite3.Connection, from_id: str, targets, who: str) -> list:
    """Add lane links (from a front, evidence item or draft to something). Returns the ones that are new, counting a link to a
    front that had been taken off it and is now hung back on."""
    added = []
    for t in targets:
        if con.execute("INSERT OR IGNORE INTO lane_links(from_id, target_id, added_at, added_by) VALUES (?,?,?,?)",
                       (from_id, t, now(), who)).rowcount or put_back(con, from_id, t, who):
            added.append(t)
    return added


# ------------------------------------------------------------------------------------- taking a thing off a front (schema 10)
# A link is kept as it was made. Taking a thing off a front, which only Andy's yes does, is a row of its own in front_changes,
# and so is hanging it back on; what hangs on a front now is every link less those whose latest change took them off.
def change_sha(row) -> str:
    """The fingerprint of one change to what hangs on a front: which, what, which way, when, on whose word and why."""
    return hashlib.sha256(canonical(["front change", row["seq"], row["front_id"], row["item_id"], row["change"], row["changed_at"],
                                     row["changed_by"], row["why"]]).encode("utf-8")).hexdigest()


def last_change(con: sqlite3.Connection, front_id: str, item_id: str):
    """The latest change to whether item_id hangs on front_id, or None if it has only ever been hung there."""
    return con.execute("SELECT * FROM front_changes WHERE front_id = ? AND item_id = ? ORDER BY seq DESC LIMIT 1",
                       (front_id, item_id)).fetchone()


def record_change(con: sqlite3.Connection, front_id: str, item_id: str, change: str, who: str, why: str):
    """Write one change ('taken off' or 'put back') and return its row. The caller logs it, with change_sha."""
    cur = con.execute("INSERT INTO front_changes(front_id, item_id, change, changed_at, changed_by, why) VALUES (?,?,?,?,?,?)",
                      (front_id, item_id, change, now(), who, why))
    return con.execute("SELECT * FROM front_changes WHERE seq = ?", (cur.lastrowid,)).fetchone()


def put_back(con: sqlite3.Connection, a: str, b: str, who: str) -> bool:
    """Two ids already linked, one of them a front: if the other was taken off that front, it's hung back on, recorded and
    logged. Bringing something back into play needs no yes. True when it was put back."""
    for front_id, item_id in ((b, a), (a, b)):
        if con.execute("SELECT 1 FROM fronts WHERE front_id = ? AND kind = 'front'", (front_id,)).fetchone():
            last = last_change(con, front_id, item_id)
            if not last or last["change"] != "taken off":
                return False
            row = record_change(con, front_id, item_id, "put back", who, f"hung back on {front_id}")
            audit(con, who, "front-back", front_id, {"put_back": [item_id], "changes": {str(row["seq"]): change_sha(row)}})
            return True
    return False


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
