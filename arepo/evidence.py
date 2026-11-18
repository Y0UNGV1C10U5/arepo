"""Evidence wanted: the live list of evidence still to come into the record (the old held vs not-held ledger, made live).

Each item is held, not held or asked for, says where it's coming from, and names the document, page or banked entry that
settles it once that arrives. Items carried over from the old ledger keep their old numbers (L1, L2, ...); when the old row's
own words don't say plainly whether it's held, it's marked 'not sorted' rather than guessed. Every version is kept.
An item is a wish list entry, never evidence itself."""
from __future__ import annotations

import re
import sqlite3

from . import lanes, sight
from .db import ArepoError, audit, begin_write, get_meta, retired_ids
from .hidden import is_hidden, not_hidden
from .labels import add_label, label_of, with_labels
from .lanes import EVIDENCE, clean

STATES = ("held", "not held", "asked for", "not sorted")
LIVE = ("not held", "asked for", "not sorted")
NOT_EVIDENCE = "Evidence wanted: an item on the list of evidence still to come in. Not evidence itself, and never a source."
LOOKS_LIKE = "Items look like L22; 'arepo evidence' lists them."
SETTLES = ("document", "page", "banked entry", "fact", "letter", "statement")
_STRUCK = re.compile(r"~~.*?~~", re.S)
_NOT_HELD = re.compile(r"\b(?:NOT[\s-]+(?:YET[\s-]+)?(?:HELD|FOUND|LOCATED|IN[\s-]+(?:THE[\s-]+)?PROJECT)|"
                       r"NO[\s-]+LONGER[\s-]+(?:HELD|IN[\s-]+(?:THE[\s-]+)?PROJECT)|GONE)\b")
_HELD = re.compile(r"\b(?:HELD|LOCATED|FILLED|PROCESSED|CLOSED|IN THE PROJECT)\b")


def legacy_state(text: str):
    """(state, the words that decided it) from an old ledger row's status words. Only plain capitalised status words count,
    and struck-through words never do: NOT HELD (or NOT-HELD, NOT YET HELD), NO LONGER HELD, NOT FOUND, NOT LOCATED,
    NOT IN PROJECT or GONE mean not held; HELD, LOCATED, FILLED, PROCESSED, CLOSED or IN THE PROJECT mean held. Both, or
    neither, means 'not sorted'."""
    t = _STRUCK.sub(" ", text or "")
    nots = _NOT_HELD.findall(t)
    held = _HELD.findall(_NOT_HELD.sub(" ", t))
    if nots and held:
        return "not sorted", f"says both {nots[0]} and {held[0]}"
    if nots:
        return "not held", nots[0]
    if held:
        return "held", held[0]
    return "not sorted", None


_STATUS_COLUMN = re.compile(r"\s*(?:status|held)\b", re.I)
_ITEM_COLUMN = re.compile(r"\s*(?:item|what)\b", re.I)
_ANY_WORD = re.compile(f"(?:{_NOT_HELD.pattern})|(?:{_HELD.pattern})")


def has_status_column(part: dict) -> bool:
    """Whether the row's table has a Status or Held column of its own. The old held vs not-held ledger has none."""
    return any(_STATUS_COLUMN.match(h) for h in (part.get("by_column") or {}))


def _status_text(part: dict) -> str:
    """The cells that say where an item stands: a Status or Held column if the table has one, otherwise every cell but the
    row's number and the Item column. What an item is ('Proof the account was CLOSED') never decides whether it's held."""
    cols = part.get("by_column") or {}
    if not cols:
        return " | ".join(part.get("cells", [])[1:])
    status = [c for h, c in cols.items() if _STATUS_COLUMN.match(h)]
    if status:
        return " | ".join(status)
    return " | ".join(c for h, c in list(cols.items())[1:] if not _ITEM_COLUMN.match(h))


def row_state(part: dict):
    """legacy_state for one ledger row, read only from the cells that say where the item stands (_status_text)."""
    return legacy_state(_status_text(part))


def row_label(part: dict):
    """The row's own status words, as the old ledger wrote them: its status column's words where the table has one; otherwise
    each plain capitalised status word in the row (HELD, NOT HELD, LOCATED, CLOSED and the like), in the order written, struck
    through ones left out. None when the row has none. This is the label a person reads (Andy: "keep the original labels")."""
    cols = part.get("by_column") or {}
    own = [c.strip() for h, c in cols.items() if _STATUS_COLUMN.match(h) and c.strip()]
    if own:
        return " | ".join(own)
    words = []
    for m in _ANY_WORD.finditer(_STRUCK.sub(" ", _status_text(part))):
        if m.group(0) not in words:
            words.append(m.group(0))
    return " · ".join(words) or None


_NUMBER = re.compile(r"^L(\d+)(?:\s*[–-]\s*L?(\d+))?$")


def numbers(ident: str) -> list:
    """The item numbers an id uses: 'L12' is [12]; 'L5–L8' is [5, 8]; 'LN1' (a note at the top of the list) none."""
    m = _NUMBER.match((ident or "").strip())
    return [int(x) for x in m.groups() if x] if m else []


def _ledger_labels(con) -> list:
    """The numbers the old ledger's rows carry while it waits to be moved in, so nothing added by hand takes one."""
    from .notes import split_section
    out = []
    for r in con.execute("SELECT heading, text FROM legacy_sections WHERE converted_to IS NULL"):
        if LEDGER_HEADING.search(r["heading"]):
            out += [_label(p) for p in split_section(r["text"]) if "cells" in p]
    return out


def _label(part: dict) -> str:
    """A ledger row's own number: its first cell, even when that cell is empty."""
    cols = part.get("by_column") or {}
    return (next(iter(cols.values()), "") if cols else (part.get("cells") or [""])[0]).strip()


def next_item_id(con) -> str:
    """One past every number in use: by items on the list (the far end of a range like L5–L8 included) and by the old ledger
    while it waits to be moved in."""
    used = [n for (i,) in con.execute("SELECT item_id FROM evidence_wanted") for n in numbers(i)]
    used += [n for label in _ledger_labels(con) for n in numbers(label)]
    used += [n for gone in retired_ids(con) for n in numbers(gone)]       # an L number erased for good is never given out again (R101)
    return f"L{max(used or [0]) + 1}"


def _index(con, row) -> None:
    lanes.index(con, "evidence", row["item_id"], row["title"], "\n".join(x for x in (row["body"], row["coming_from"]) if x))


def _check_state(state):
    if state is not None and state not in STATES:
        raise ArepoError(f"An evidence-wanted item is one of: {', '.join(STATES)}.")


def _check_settles(con, settled_by):
    from .notes import described, what_is
    if settled_by:
        kind = what_is(con, settled_by)
        if kind not in SETTLES:
            raise ArepoError(f"{settled_by} {'is ' + described(kind) if kind else 'is not in the record'}. What settles an item is a document, "
                             "page stamp, banked entry, fact, letter or settled statement in the record.")


def add_evidence(con: sqlite3.Connection, *, title: str, who: str, body=None, state: str = "not held", coming_from=None,
                 settled_by=None, links=(), came_from=None, why: str = "filed", commit: bool = True) -> str:
    """Put an item on the evidence-wanted list. Returns its id (the next free L number)."""
    state = (state or "not held").strip().lower()
    _check_state(state)
    title, who = (title or "").strip(), (who or "").strip()
    if not title:
        raise ArepoError("Say what the evidence is, in a line.")
    if not who:
        raise ArepoError("Say who is adding the item: a person's name, or the AI's.")
    begin_write(con)
    try:
        _check_settles(con, clean(settled_by))
        iid = next_item_id(con)
        place = 1 + (con.execute("SELECT max(place) FROM evidence_wanted").fetchone()[0] or 0)
        lanes.insert(con, EVIDENCE, iid, {"kind": "item", "title": title, "body": clean(body) or title, "state": state,
                                          "coming_from": clean(coming_from), "settled_by": clean(settled_by), "came_from": clean(came_from)},
                     who=who, why=(why or "").strip() or "filed", extra={"place": place})
        _link(con, iid, links, who)
        _index(con, lanes.get(con, EVIDENCE, iid))
        if commit:
            con.commit()
        return iid
    except Exception:
        if commit:
            con.rollback()
        raise


def _link(con, item_id, links, who) -> list:
    """Hang an item on fronts (or note what it relates to). Fronts are the usual target."""
    from .notes import what_is
    targets = [t.strip() for t in links or [] if t and t.strip()]
    bad = [t for t in targets if what_is(con, t) in (None, "evidence wanted")]
    if bad:
        raise ArepoError(f"Can't link {', '.join(bad)}: not in the record or workbench, or another evidence item.")
    added = lanes.link(con, item_id, targets, who)
    if added:
        audit(con, who, "evidence-link", item_id, {"targets": added})
    return added


def update_evidence(con: sqlite3.Connection, item_id: str, *, who: str, why: str, title=None, body=None, state=None,
                    coming_from=None, settled_by=None, add_links=(), commit: bool = True, ticked: bool = False) -> dict:
    """Change an item by adding a version: its state, where it's coming from, or what settles it. Every version is kept."""
    who, why = lanes.who_why(who, why, "changing the item")
    state = state.strip().lower() if state else None
    _check_state(state)
    begin_write(con)
    try:
        e = lanes.must_get(con, EVIDENCE, item_id, LOOKS_LIKE)
        if state and e["kind"] != "item":
            raise ArepoError(f"{item_id} is a note at the top of the list, not an item; it has no state.")
        _check_settles(con, clean(settled_by))
        if state == "held" and e["state"] != "held" and not ticked:
            sight.refuse("Marking it held", item_id, f"arepo evidence-edit {item_id} --state held --who \"Andy\" --why {sight.quoted(why)}"
                         + (f" --settled-by {settled_by.strip()}" if (settled_by or "").strip() else ""))
        changes = {"title": clean(title), "body": clean(body), "state": state, "coming_from": clean(coming_from), "settled_by": clean(settled_by)}
        version = lanes.update(con, EVIDENCE, item_id, changes, who=who, why=why)
        if version:
            _index(con, lanes.get(con, EVIDENCE, item_id))
        added = _link(con, item_id, add_links, who) if add_links else []
        if not version and not added:
            raise ArepoError(f"Nothing to change in {item_id}: give a new state, where it's coming from, what settles it, or a link.")
        if commit:
            con.commit()
        row = lanes.get(con, EVIDENCE, item_id)
        msg = f"{item_id} is now {row['state']}" + (f", settled by {row['settled_by']}" if row["settled_by"] else "")
        if row["state"] == "held" and not row["settled_by"]:
            msg += " (which document settles it isn't recorded yet)"
        return {"item_id": item_id, "version": row["version"], "state": row["state"], "links_added": added,
                "message": msg + ". Every earlier version is kept."}
    except Exception:
        if commit:
            con.rollback()
        raise


def open_evidence(con: sqlite3.Connection, item_id: str, history: bool = False) -> dict:
    from .notes import what_is
    e = lanes.must_get(con, EVIDENCE, item_id, LOOKS_LIKE)
    out = {k: e[k] for k in e.keys()}
    out["what_this_is"] = NOT_EVIDENCE
    from .notes import taken_off_fronts
    out["links"] = [{"id": r[0], "is": "(taken out of view)" if is_hidden(con, r[0]) else what_is(con, r[0]) or "missing"}
                    for r in con.execute("SELECT target_id FROM lane_links_now WHERE from_id = ? ORDER BY added_at, target_id", (item_id,))]
    out["on_fronts"] = [l["id"] for l in out["links"] if l["is"] == "front"]
    taken = taken_off_fronts(con, item_id)
    if taken:
        out["taken_off"] = taken
    out["notes_linking_here"] = [r[0] for r in con.execute("SELECT note_id FROM note_links_now WHERE target_id = ? AND " + not_hidden("note_id") + " ORDER BY note_id", (item_id,))]
    out["versions"] = lanes.versions(con, EVIDENCE, item_id, history)
    out["label"] = label_of(con, item_id)
    return out


def list_evidence(con: sqlite3.Connection, state: str = "all") -> dict:
    """state: 'all' (the default: nothing is left out), 'live' (not held, asked for or not sorted), or one state. Each item
    carries its label: the old record's own words, for anything moved in."""
    state = (state or "all").strip().lower()
    if state not in ("live", "all"):
        _check_state(state)
    sql = "SELECT item_id, kind, state, title, coming_from, settled_by, version, changed_at FROM evidence_wanted WHERE " + not_hidden("item_id")
    args = []
    if state == "live":
        sql += " AND state IN ('not held','asked for','not sorted')"
    elif state != "all":
        sql += " AND state = ?"; args.append(state)
    rows = with_labels(con, [dict(r) for r in con.execute(sql + " ORDER BY kind = 'item', place", args)], "item_id")
    for r in rows:
        r["on_fronts"] = [x[0] for x in con.execute("SELECT l.target_id FROM lane_links_now l JOIN fronts f ON f.front_id = l.target_id "
                                                    "WHERE l.from_id = ? AND " + not_hidden("l.target_id"), (r["item_id"],))]
    counts = {s: c for s, c in con.execute("SELECT state, count(*) FROM evidence_wanted WHERE kind = 'item' AND " + not_hidden("item_id") + " GROUP BY state")}
    return {"shown": state, "counts": counts, "items": rows,
            "note": "Evidence still to come into the record, every item unless a state was asked for. Where an item has a label, "
                    "that is the old record's own words for where it stands: show Andy the label, not Arepo's state. Open an item to read it."}


# --------------------------------------------------------------------------- moving the old held vs not-held ledger in
LEDGER_HEADING = re.compile(r"HELD\s+VS\.?\s+NOT[- ]HELD", re.I)
LEGACY_ID = re.compile(r"^L\d+(?:\s*[–-]\s*L?\d+)?$")


def evidence_from_legacy(con: sqlite3.Connection, *, who: str, dry_run: bool = False, commit: bool = True) -> dict:
    """Move the old timeline's held vs not-held ledger into evidence wanted, word for word: one item per row, keeping the row's
    own number as its id, every cell in its words, and the Route column as where it's coming from. The state is read only from
    plain status words in the row; anything less plain is 'not sorted', for a person to sort. Text outside the table goes to the
    top of the list. Before writing, it proves every line arrived."""
    from .notes import _covers_everything, _short, column, split_section
    who = (who or "").strip()
    if not who:
        raise ArepoError("Say who is moving the ledger in.")
    build = get_meta(con, "legacy_build") or "?"
    rows = [r for r in con.execute("SELECT section_id, heading, text, line_start, source_file, converted_to FROM legacy_sections ORDER BY line_start")
            if LEDGER_HEADING.search(r["heading"])]
    pending = [r for r in rows if not r["converted_to"]]
    if not pending:
        raise ArepoError("There's no held vs not-held section left to move in." if not rows else
                         f"The held vs not-held section ({rows[0]['section_id']}) has already been moved. Nothing was changed.")
    r = pending[0]
    parts = split_section(r["text"])
    problems = _covers_everything(r["text"], parts)
    if problems:
        raise ArepoError(f"Splitting {r['section_id']} would drop words ({'; '.join(problems[:5])}). Nothing was changed.")
    existing = {x[0] for x in con.execute("SELECT item_id FROM evidence_wanted")}
    taken, used = set(existing), [n for i in existing for n in numbers(i)]
    plan, counts = [], {}
    for p in parts:
        if p.get("header"):
            continue
        line = (r["line_start"] or 1) + p["first_line"]
        if "cells" in p:
            label = _label(p)
            used += numbers(label)
            iid, why_new = None, "the row has no number of its own"
            if LEGACY_ID.match(label):
                if label in existing:
                    raise ArepoError(f"{label} is already an item on the list, added before the ledger was moved in. The ledger keeps its own "
                                     "numbers, so nothing was moved. Rebuild the database from the old files, then move in before adding items.")
                if label in taken:
                    why_new = f"the old ledger numbers another row {label} too"
                else:
                    iid = label
                    taken.add(iid)
            state, word = row_state(p)
            # Without a status column, the move can't know an item is held: a word like LOCATED or CLOSED somewhere in the row
            # doesn't say so. It stays in play, with the row's own words as its label (Andy: nothing leaves his sight without his yes).
            guessed = state == "held" and not has_status_column(p)
            if guessed:
                state = "not sorted"
            item = column(p, "item", "what")
            plan.append({"id": iid, "why_new": why_new, "kind": "item", "title": _short(item or label or p["title"], 140), "body": p["body"],
                         "state": state, "word": word, "guessed": guessed, "coming_from": column(p, "route", "where", "how"), "line": line,
                         "label": row_label(p), "own_column": has_status_column(p)})
            counts[state] = counts.get(state, 0) + 1
        else:
            plan.append({"id": None, "kind": "top of lane", "title": "Held vs not held: " + _short(p["body"], 80), "body": p["body"],
                         "state": "standing", "word": None, "coming_from": None, "line": line, "label": None})
    head = r["text"].split("\n", 1)[0].strip()
    first_note = next((p for p in plan if p["kind"] == "top of lane"), None)
    if first_note and head.startswith("#"):
        first_note["body"] = head + "\n" + first_note["body"]      # the section's own heading travels with the list, as with the fronts
    report = {"build": build, "section": r["section_id"], "items": sum(1 for p in plan if p["kind"] == "item"),
              "top_of_list": sum(1 for p in plan if p["kind"] == "top of lane"), "states": counts, "dry_run": dry_run}
    if dry_run:
        return report
    # Rows without a usable number of their own take the next one after every number in use (the far end of a range like
    # L5–L8 included), and say so; notes at the top of the list take LN1, LN2, ... so they never look like items.
    n_item, n_note = max(used or [0]), 0
    for p in plan:
        if p["id"] is None and p["kind"] == "item":
            n_item += 1
            p["id"] = f"L{n_item}"
            p["renumbered"] = f"{p['why_new']}, so it took L{n_item}"
        elif p["id"] is None:
            n_note += 1
            while f"LN{n_note}" in taken:
                n_note += 1
            p["id"] = f"LN{n_note}"
    begin_write(con)
    try:
        hashes, stamps, labels = {}, {}, {}
        for k, p in enumerate(plan, start=1):
            iid = p["id"]
            why = "moved in word for word from the old held vs not-held ledger"
            if p.get("renumbered"):
                why += f"; {p['renumbered']}"
            if p["kind"] == "item" and p.get("guessed"):
                why += (f"; its row says {p['word']}, but the old ledger has no status column, so it stays in play until Andy says"
                        "; the row's own words are its label")
            elif p["kind"] == "item":
                why += f"; marked {p['state']} because the row says {p['word']}" if p["word"] else "; its words don't say plainly whether it's held, so it waits to be sorted"
            lanes.insert(con, EVIDENCE, iid, {"kind": p["kind"], "title": p["title"], "body": p["body"], "state": p["state"],
                                              "coming_from": p["coming_from"], "settled_by": None,
                                              "came_from": f"the old timeline, BUILD{build}: held vs not held, line {p['line']}"},
                         who=who, why=why, extra={"place": k, "legacy_ref": f"{r['source_file']} line {p['line']}"}, log=False)
            row = lanes.get(con, EVIDENCE, iid)
            _index(con, row)
            hashes[iid], stamps[iid] = lanes.version_sha(EVIDENCE, row), lanes.row_stamp(row)
            if add_label(con, iid, p.get("label"), who=who, came_from="its status column in the old held vs not-held ledger" if p.get("own_column")
                         else "the status words in its row of the old held vs not-held ledger, which has no status column"):
                labels[iid] = p["label"]
        con.execute("UPDATE legacy_sections SET converted_to = 'evidence wanted' WHERE section_id = ?", (r["section_id"],))
        con.execute("DELETE FROM search_index WHERE kind = 'legacy' AND object_id = ?", (r["section_id"],))
        audit(con, who, "evidence-from-legacy", None, {"build": build, "section": r["section_id"], "states": counts, "sha256": hashes,
                                                       "stamps": stamps, "labels": labels})
        if commit:
            con.commit()
    except Exception:
        if commit:
            con.rollback()
        raise
    return report
