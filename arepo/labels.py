"""The old record's own words, kept as each moved-in item's label (Andy, 11 November 2026: "keep the original labels").

The move from the old record put Arepo's own words on things: a theory whose Status cell said REJECTED became a 'dead end',
SUPERSEDED became 'parked', and a row of the held vs not-held ledger, which has no status column, was called 'held' whenever one
of six words turned up anywhere in it (LOCATED, CLOSED, FILLED and PROCESSED among them). Those translations lost meaning, and
with lists showing only what was 'live' they hid things. Now each moved-in item carries the old record's own words as its label,
kept in the labels table: set once, never changed or removed (triggers refuse), and shown wherever the item is listed or opened.
Arepo's own status stays underneath for sorting; the label is what a person reads."""
import hashlib
import json
import re
import sqlite3

from .db import ArepoError, audit, begin_write, now

_CELL = re.compile(r"^([^:\n]{1,60}): (.*)$")
MOVED_EVIDENCE = "moved in word for word from the old held vs not-held ledger"
BACK_IN_PLAY = ("the move guessed 'held' from a word in this row, but the old ledger has no status column, so it's back in play "
                "until Andy says (his rule: nothing leaves his sight without his yes)")


def label_of(con: sqlite3.Connection, object_id: str):
    r = con.execute("SELECT words FROM labels WHERE object_id = ?", (object_id,)).fetchone()
    return r[0] if r else None


def labels_for(con: sqlite3.Connection, ids) -> dict:
    ids = [i for i in dict.fromkeys(ids or []) if i]
    out = {}
    for k in range(0, len(ids), 500):
        chunk = ids[k:k + 500]
        out.update({r[0]: r[1] for r in con.execute(
            f"SELECT object_id, words FROM labels WHERE object_id IN ({', '.join('?' * len(chunk))})", chunk)})
    return out


def with_labels(con: sqlite3.Connection, rows: list, id_key: str) -> list:
    """Each row (a dict) gains 'label': the old record's own words, or None for anything filed since the move."""
    found = labels_for(con, [r[id_key] for r in rows])
    for r in rows:
        r["label"] = found.get(r[id_key])
    return rows


def add_label(con: sqlite3.Connection, object_id: str, words, *, who: str, came_from: str) -> bool:
    """Record an item's label, once. One that already has a label keeps it (a trigger refuses any change). Returns whether one
    was added. The caller holds the write and commits."""
    words = (words or "").strip()
    if not words or label_of(con, object_id) is not None:
        return False
    con.execute("INSERT INTO labels(object_id, words, came_from, added_at, added_by) VALUES (?, ?, ?, ?, ?)",
                (object_id, words, came_from, now(), who))
    return True


def row_part(body: str) -> dict:
    """A moved-in table row back into its cells, from its words as the move wrote them (one 'Column: cell' line per cell)."""
    by_column, cells = {}, []
    for line in (body or "").splitlines():
        m = _CELL.match(line)
        if m:
            by_column.setdefault(m.group(1).strip(), m.group(2))
            cells.append(m.group(2))
        elif line.strip():
            cells.append(line)
    return {"by_column": by_column, "cells": cells}


def labels_from_legacy(con: sqlite3.Connection, *, who: str, dry_run: bool = False) -> dict:
    """For a record moved in before labels existed: give each moved-in theory and evidence row its old record's own words as its
    label, read from the words it was moved in with (its first version), and bring back into play each evidence row the move
    marked 'held' on a guess and nobody has changed since, with a new version saying why. Labels already there stay as they
    are. All or nothing."""
    from . import lanes
    from .evidence import _index, has_status_column, row_label
    from .notes import column
    who = (who or "").strip()
    if not who:
        raise ArepoError("Say who is adding the labels.")
    plan, back = [], []
    for r in con.execute("SELECT n.note_id, v.body FROM notes n JOIN note_versions v ON v.note_id = n.note_id AND v.version = 1 "
                         "WHERE n.kind = 'theory' AND n.legacy_ref IS NOT NULL ORDER BY CAST(substr(n.note_id, 2) AS INTEGER)"):
        words = column(row_part(r["body"]), "status")
        if words and label_of(con, r["note_id"]) is None:
            plan.append((r["note_id"], words, "its Status cell in the old theory bank"))
    for r in con.execute("SELECT e.item_id, e.state, e.why, v.body FROM evidence_wanted e JOIN evidence_versions v "
                         "ON v.item_id = e.item_id AND v.version = 1 WHERE e.kind = 'item' AND e.legacy_ref IS NOT NULL ORDER BY e.place"):
        part = row_part(r["body"])
        own_column = has_status_column(part)
        words = row_label(part)
        if words and label_of(con, r["item_id"]) is None:
            plan.append((r["item_id"], words, "its status column in the old held vs not-held ledger" if own_column else
                         "the status words in its row of the old held vs not-held ledger, which has no status column"))
        why = r["why"] or ""
        if r["state"] == "held" and not own_column and why.startswith(MOVED_EVIDENCE) and "; marked held because the row says " in why:
            back.append(r["item_id"])
    report = {"labels": len(plan), "theories": sum(1 for p in plan if p[0].startswith("N")),
              "evidence": sum(1 for p in plan if not p[0].startswith("N")), "back_in_play": back, "dry_run": dry_run}
    if dry_run:
        return report
    begin_write(con)
    try:
        for object_id, words, came_from in plan:
            add_label(con, object_id, words, who=who, came_from=came_from)
        for iid in back:
            lanes.update(con, lanes.EVIDENCE, iid, {"state": "not sorted"}, who=who, why=BACK_IN_PLAY)
            _index(con, lanes.get(con, lanes.EVIDENCE, iid))
        digest = hashlib.sha256(json.dumps(sorted([o, w] for o, w, _ in plan), ensure_ascii=False).encode("utf-8")).hexdigest()
        audit(con, who, "labels-from-legacy", None, {"labels": len(plan), "back_in_play": back, "sha256": digest})
        con.commit()
    except Exception:
        con.rollback()
        raise
    return report
