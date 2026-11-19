"""Fronts: the strategy lane.

Each front has an aim, where it stands now, what would win or lose it, and a state (active, paused, won, lost or dropped).
When a front's position changes, the change is a new version with its reason; every version is kept. Theories, leads,
next steps, decisions, evidence wanted and drafts hang off a front, so a front's page shows everything about it in one
place. The top of the lane holds what applies to every front: the ground rules, the orientation, carried lists.
A front is never a fact and never evidence.

Nothing comes off a front by itself (Andy, 11 November 2026: "why would we unfile anything"). When he decides something no
longer belongs on one, take_off_front records it as its own change, only on his yes; the link it hung by is kept, so the
history still shows it was there. Hanging it back on needs no yes."""
from __future__ import annotations

import re
import sqlite3

from . import lanes, sight
from .db import ArepoError, audit, begin_write, get_meta, next_id
from .hidden import is_hidden, not_hidden
from .labels import with_labels
from .lanes import FRONT, clean

STATES = ("active", "paused", "won", "lost", "dropped")
KINDS = ("front", "top of lane")
NOT_A_FACT = "A front: strategy on the workbench. Thinking, not a fact and not evidence. Never cite it as a source."
LOOKS_LIKE = "Fronts look like FR2; 'arepo fronts' lists them."
# The four tables of format 12: a row is hung on a front from the FRONT's side (the link runs from the front to the row, DESIGN 8 point 12),
# so a lane that hangs a docket row never writes a link the docket's own check counts as a docket link.
TABLE_KINDS = ("docket entry", "discovery item", "authority", "cost")
RESTS_ON = ("fact", "page", "banked entry", "letter", "contradiction", "clock", "document", "statement", "open item")


def _index(con, row) -> None:
    text = "\n".join(x for x in (row["aim"], row["position"], row["win_if"], row["lose_if"]) if x)
    lanes.index(con, "front", row["front_id"], row["title"], text)


def _check(kind=None, state=None):
    if kind is not None and kind not in KINDS:
        raise ArepoError(f"A lane entry is a front or sits at the top of the lane ({', '.join(KINDS)}).")
    if state is not None and state not in STATES:
        raise ArepoError(f"A front's state must be one of: {', '.join(STATES)}.")


def add_front(con: sqlite3.Connection, *, title: str, position: str, who: str, aim=None, win_if=None, lose_if=None,
              state: str = "active", kind: str = "front", came_from=None, why: str = "filed", links=(), legacy_ref=None,
              place: int = None, commit: bool = True, log: bool = True) -> str:
    """Open a front (or an entry at the top of the lane). Returns its id (FR1, FR2, ...). Never touches the record."""
    from .notes import _clean_links
    kind = (kind or "front").strip().lower()
    state = "standing" if kind == "top of lane" else (state or "active").strip().lower()
    _check(kind, None if kind == "top of lane" else state)
    title, position, who = (title or "").strip(), (position or "").strip(), (who or "").strip()
    if not title or not position:
        raise ArepoError("A front needs a title and where it stands now (its position).")
    if not who:
        raise ArepoError("Say who is opening the front: a person's name, or the AI's.")
    if kind == "top of lane" and [t for t in links or [] if t and t.strip()]:
        raise ArepoError("Nothing hangs on an entry at the top of the lane: it applies to every front. Hang things on a front instead.")
    begin_write(con)
    try:
        links = _clean_links(con, links)
        fid = next_id(con, "fronts", "front_id", "FR")
        place = place if place is not None else 1 + (con.execute("SELECT max(place) FROM fronts").fetchone()[0] or 0)
        lanes.insert(con, FRONT, fid, {"kind": kind, "title": title, "aim": clean(aim), "position": position, "win_if": clean(win_if),
                                       "lose_if": clean(lose_if), "state": state, "came_from": clean(came_from)},
                     who=who, why=(why or "").strip() or "filed", extra={"place": place, "legacy_ref": legacy_ref}, log=log)
        _hang(con, fid, links, who)
        _index(con, lanes.get(con, FRONT, fid))
        if commit:
            con.commit()
        return fid
    except Exception:
        if commit:
            con.rollback()
        raise


def update_front(con: sqlite3.Connection, front_id: str, *, who: str, why: str, title=None, aim=None, position=None,
                 win_if=None, lose_if=None, state=None, add_links=(), commit: bool = True, ticked: bool = False) -> dict:
    """Change a front by adding a version: a new position, aim, what would win or lose it, or state. Every version is kept.
    An empty string clears aim, win_if or lose_if; None leaves a field as it is."""
    who, why = lanes.who_why(who, why, "changing the front")
    state = state.strip().lower() if state else None
    begin_write(con)
    try:
        f = lanes.must_get(con, FRONT, front_id, LOOKS_LIKE)
        if state and f["kind"] == "top of lane":
            raise ArepoError(f"{front_id} sits at the top of the lane; it has no state. Change its words instead.")
        if f["kind"] == "top of lane" and [t for t in add_links or [] if t and t.strip()]:
            raise ArepoError(f"{front_id} sits at the top of the lane, not a front. Things hang on fronts.")
        _check(None, state)
        # A front's aim and its state (active, paused, won, lost, dropped) change only on Andy's yes, through the guard.
        new_aim = None if aim is None else (clean(aim) or None)
        if not ticked and f["kind"] == "front" and ((aim is not None and new_aim != f["aim"]) or (state and state != f["state"])):
            aim_changes = aim is not None and new_aim != f["aim"]
            what = "Changing its aim" if aim_changes else f"Marking it {state}"
            effect = f"changes what {front_id} is for, which is Andy's call" if aim_changes else (
                f"takes {front_id} out of play" if state in ("paused", "won", "lost", "dropped") else f"changes where {front_id} stands, which is Andy's call")
            flags = (f" --aim {sight.quoted(aim)}" if aim is not None else "") + (f" --state {sight.quoted(state)}" if state else "")
            sight.refuse(what, front_id, f"arepo front-edit {front_id}{flags} --who \"Andy\" --why {sight.quoted(why)}", effect)
        changes = {"title": clean(title), "position": clean(position), "state": state}
        for k, v in (("aim", aim), ("win_if", win_if), ("lose_if", lose_if)):
            if v is not None:
                changes[k] = clean(v) or lanes.CLEAR
        version = lanes.update(con, FRONT, front_id, changes, who=who, why=why)
        if version:
            _index(con, lanes.get(con, FRONT, front_id))
        res = _hang(con, front_id, add_links, who, ticked) if add_links else {"hung": [], "rests_on": [], "already": []}
        if not version and not res["hung"] and not res["rests_on"]:
            raise ArepoError(f"Nothing to change in {front_id}: give a new position, aim, what would win or lose it, state, or links.")
        if commit:
            con.commit()
        v = version or f["version"]
        parts = [f"now version {v}" if version else "no new version"]
        if res["hung"]:
            parts.append("now carries " + ", ".join(res["hung"]))
        if res["rests_on"]:
            parts.append("rests on " + ", ".join(res["rests_on"]))
        return {"front_id": front_id, "version": v, **res, "message": f"{front_id} changed: " + "; ".join(parts) + ". Every earlier version is kept."}
    except Exception:
        if commit:
            con.rollback()
        raise


def _hang(con, front_id: str, ids, who: str, ticked: bool = False) -> dict:
    """Hang notes, evidence-wanted items, drafts, rulings, decisions owed and rows of the docket, discovery, authorities and costs on a front; anything from the record (a clock, a
    letter, a contradiction, a fact, a page) becomes something the front rests on, and the brief shows it on that front.
    A draft has one front, so hanging it on another would take it off the one it's on: that needs Andy's yes (ticked)."""
    from .notes import _add_links, what_is
    hung, rests, already = [], [], []
    for t in [t.strip() for t in ids or [] if t and t.strip()]:
        kind = what_is(con, t)
        if kind is None:
            raise ArepoError(f"{t} isn't in this record or workbench, so it can't go on {front_id}.")
        if kind == "front":
            raise ArepoError(f"{t} is a front itself. Fronts sit side by side; link the notes, evidence or drafts instead.")
        if kind == "note":
            new = _add_links(con, t, [front_id], who)
        elif kind in ("evidence wanted", "ruling", "decision owed"):
            new = lanes.link(con, t, [front_id], who)
        elif kind == "draft":
            d = con.execute("SELECT front_id FROM drafts WHERE draft_id = ?", (t,)).fetchone()
            new = [front_id] if d["front_id"] != front_id else []
            if new:
                why = f"put on {front_id}" + (f" (it was on {d['front_id']})" if d["front_id"] else "")
                if d["front_id"] and not ticked:
                    sight.refuse(f"Moving it to {front_id}", t, f"arepo draft-edit {t} --front {front_id} --who \"Andy\" --why {sight.quoted(why)}",
                                 f"takes {t} off {d['front_id']}")
                lanes.update(con, lanes.DRAFT, t, {"front_id": front_id}, who=who, why=why)
        elif kind in TABLE_KINDS:
            new = lanes.link(con, front_id, [t], who)
        elif kind in RESTS_ON:
            if lanes.link(con, front_id, [t], who):
                rests.append(t)
            else:
                already.append(t)
            continue
        else:
            raise ArepoError(f"{t} is a {kind}; it can't go on a front.")
        (hung if new else already).append(t)
    if hung or rests:
        audit(con, who, "front-link", front_id, {"hung": hung, "rests_on": rests})
    return {"hung": hung, "rests_on": rests, "already": already}


def hang_on_front(con: sqlite3.Connection, front_id: str, ids, *, who: str, commit: bool = True) -> dict:
    """Hang notes, evidence-wanted items and drafts on a front in one go (and record what the front rests on)."""
    who = (who or "").strip()
    if not who:
        raise ArepoError("Say who is doing it.")
    begin_write(con)
    try:
        f = lanes.must_get(con, FRONT, front_id, LOOKS_LIKE)
        if f["kind"] != "front":
            raise ArepoError(f"{front_id} sits at the top of the lane, not a front. Things hang on fronts.")
        res = _hang(con, front_id, ids, who)
        if commit:
            con.commit()
        bits = []
        if res["hung"]:
            bits.append(f"{len(res['hung'])} now on {front_id}: {', '.join(res['hung'])}")
        if res["rests_on"]:
            bits.append(f"{front_id} now rests on {', '.join(res['rests_on'])}")
        if res["already"]:
            bits.append(f"already there: {', '.join(res['already'])}")
        return {**res, "message": "; ".join(bits) + "." if bits else "Nothing new."}
    except Exception:
        if commit:
            con.rollback()
        raise


def _on_front(con, front_id: str) -> dict:
    """Everything hanging off a front now (what was taken off it is listed apart, by _taken_off)."""
    notes = with_labels(con, [dict(r) for r in con.execute(
        "SELECT n.note_id, n.kind, n.status, n.title, n.next_move, n.changed_at FROM notes n JOIN note_links_now l ON l.note_id = n.note_id "
        "WHERE l.target_id = ? AND " + not_hidden("n.note_id") + " ORDER BY n.kind, CAST(substr(n.note_id, 2) AS INTEGER)", (front_id,))], "note_id")
    evidence = with_labels(con, [dict(r) for r in con.execute(
        "SELECT e.item_id, e.state, e.title, e.settled_by FROM evidence_wanted e JOIN lane_links_now l ON l.from_id = e.item_id "
        "WHERE l.target_id = ? AND " + not_hidden("e.item_id") + " ORDER BY e.place", (front_id,))], "item_id")
    drafts = [dict(r) for r in con.execute("SELECT draft_id, kind, status, title FROM drafts WHERE front_id = ? AND " + not_hidden("draft_id")
                                           + " ORDER BY draft_id", (front_id,))]
    from .notes import what_is
    rests = [{"id": r[0], "is": "(taken out of view)" if is_hidden(con, r[0]) else what_is(con, r[0]) or "missing"}
             for r in con.execute("SELECT target_id FROM lane_links_now WHERE from_id = ? ORDER BY added_at, target_id", (front_id,))]
    return {"notes": notes, "evidence_wanted": evidence, "drafts": drafts, "rests_on": rests}


def _hung_now(con, front_id: str) -> dict:
    """What hangs on a front now and could come off it, id: what it is. Rulings and decisions owed included."""
    from .notes import what_is
    out = {r[0]: "note" for r in con.execute("SELECT note_id FROM note_links_now WHERE target_id = ?", (front_id,))}
    out.update({r[0]: "draft" for r in con.execute("SELECT draft_id FROM drafts WHERE front_id = ?", (front_id,))})
    for sql in ("SELECT from_id FROM lane_links_now WHERE target_id = ?", "SELECT target_id FROM lane_links_now WHERE from_id = ?"):
        out.update({r[0]: what_is(con, r[0]) or "missing" for r in con.execute(sql, (front_id,))})
    return out


def _taken_off(con, front_id: str) -> list:
    """What was on a front and was taken off it on Andy's word, and hasn't been hung back on: when, by whom and why. A draft
    taken off (or moved to another front) is told by the version of the draft that did it."""
    from .notes import what_is
    out = [{"id": r["item_id"], "is": what_is(con, r["item_id"]) or "missing", "at": r["changed_at"], "by": r["changed_by"], "why": r["why"]}
           for r in con.execute("SELECT * FROM front_changes c WHERE front_id = ? AND change = 'taken off' AND " + not_hidden("item_id") + " AND seq = "
                                "(SELECT max(seq) FROM front_changes WHERE front_id = c.front_id AND item_id = c.item_id) ORDER BY seq",
                                (front_id,))]
    for d in con.execute("SELECT draft_id, front_id FROM drafts WHERE (front_id IS NULL OR front_id != ?) AND draft_id IN "
                         "(SELECT draft_id FROM draft_versions WHERE front_id = ?) AND " + not_hidden("draft_id") + " ORDER BY draft_id", (front_id, front_id)):
        v = con.execute("SELECT * FROM draft_versions WHERE draft_id = ? AND version > (SELECT max(version) FROM draft_versions "
                        "WHERE draft_id = ? AND front_id = ?) ORDER BY version LIMIT 1", (d[0], d[0], front_id)).fetchone()
        out.append({"id": d[0], "is": "draft", "at": v["changed_at"], "by": v["changed_by"], "why": v["why"],
                    **({"now_on": d[1]} if d[1] else {})})
    return sorted(out, key=lambda t: (t["at"], t["id"]))


def take_off_front(con: sqlite3.Connection, front_id: str, ids, *, who: str, why: str, ticked: bool = False,
                   commit: bool = True) -> dict:
    """Take things off a front: notes, evidence-wanted items, drafts, rulings or decisions owed hung on it, or things it rests
    on. Only on Andy's yes (ticked), because the front then stops showing them. Each is recorded as its own change, with who
    decided, when and why, and the link it hung by is kept, so the history still shows it was there; a draft gets a new
    version with no front. All of it or none: if one of them isn't on the front, nothing comes off."""
    who, why = lanes.who_why(who, why, "taking it off")
    ids = list(dict.fromkeys(t.strip() for t in ids or [] if t and t.strip()))
    if not ids:
        raise ArepoError(f"Say what to take off {front_id}.")
    begin_write(con)
    try:
        f = lanes.must_get(con, FRONT, front_id, LOOKS_LIKE)
        if f["kind"] != "front":
            raise ArepoError(f"{front_id} sits at the top of the lane, not a front: nothing hangs on it, so nothing comes off it.")
        on = _hung_now(con, front_id)
        problems = []
        for t in ids:
            if t in on:
                continue
            last = lanes.last_change(con, front_id, t)
            problems.append(f"{t} was taken off {front_id} on {last['changed_at']} by {last['changed_by']}" if last and last["change"] == "taken off"
                            else f"{t} isn't on {front_id}")
        if problems:
            raise ArepoError("; ".join(problems) + ". Nothing was changed.")
        if not ticked:
            them = ", ".join(ids)
            sight.refuse(f"Taking {them} off {front_id}", them,
                         f"arepo take-off {front_id} {' '.join(ids)} --who \"Andy\" --why {sight.quoted(why)}",
                         f"means {front_id} no longer shows {'it' if len(ids) == 1 else 'them'}")
        changes, drafts = {}, []
        for t in ids:
            if on[t] == "draft":
                lanes.update(con, lanes.DRAFT, t, {"front_id": lanes.CLEAR}, who=who, why=f"taken off {front_id}: {why}")
                drafts.append(t)
            else:
                row = lanes.record_change(con, front_id, t, "taken off", who, why)
                changes[str(row["seq"])] = lanes.change_sha(row)
        audit(con, who, "take-off", front_id, {"taken_off": ids, "drafts": drafts, "why": why, "changes": changes})
        if commit:
            con.commit()
        return {"front_id": front_id, "taken_off": ids,
                "message": f"Taken off {front_id}: {', '.join(ids)}. Each is kept, and {front_id}'s page lists what was taken off, "
                           "when, on whose word and why. Hanging one back on needs no yes."}
    except Exception:
        if commit:
            con.rollback()
        raise


def open_front(con: sqlite3.Connection, front_id: str, history: bool = False) -> dict:
    f = lanes.must_get(con, FRONT, front_id, LOOKS_LIKE)
    out = {k: f[k] for k in f.keys()}
    out["what_this_is"] = NOT_A_FACT if f["kind"] == "front" else (
        "At the top of the strategy lane: it applies to every front. Thinking, not a fact and not evidence.")
    if f["kind"] == "front":
        on = _on_front(con, front_id)
        out["on_this_front"] = on
        taken = _taken_off(con, front_id)
        if taken:
            out["taken_off"] = taken
        live_steps = [n for n in on["notes"] if n["kind"] == "next step" and n["status"] in ("open", "working")]
        out["live_next_steps"] = len(live_steps)
        missing = [w for k, w in (("aim", "its aim"), ("win_if", "what would win it"), ("lose_if", "what would lose it")) if not f[k]]
        if missing:
            out["not_written_yet"] = missing
    out["versions"] = lanes.versions(con, FRONT, front_id, history)
    return out


def list_fronts(con: sqlite3.Connection) -> dict:
    top, fronts = [], []
    for f in con.execute("SELECT * FROM fronts WHERE " + not_hidden("front_id") + " ORDER BY kind = 'front', place"):
        if f["kind"] == "top of lane":
            top.append({"front_id": f["front_id"], "title": f["title"], "version": f["version"], "changed_at": f["changed_at"]})
            continue
        fid = f["front_id"]
        q = lambda sql: con.execute(sql, (fid,)).fetchone()[0]
        fronts.append({"front_id": fid, "title": f["title"], "state": f["state"], "aim": f["aim"], "version": f["version"],
                       "changed_at": f["changed_at"],
                       "live_notes": q("SELECT count(*) FROM notes n JOIN note_links_now l ON l.note_id = n.note_id WHERE l.target_id = ? AND n.status IN ('open','working') AND " + not_hidden("n.note_id")),
                       "live_next_steps": q("SELECT count(*) FROM notes n JOIN note_links_now l ON l.note_id = n.note_id WHERE l.target_id = ? "
                                            "AND n.kind = 'next step' AND n.status IN ('open','working') AND " + not_hidden("n.note_id")),
                       "evidence_still_wanted": q("SELECT count(*) FROM evidence_wanted e JOIN lane_links_now l ON l.from_id = e.item_id "
                                                  "WHERE l.target_id = ? AND e.state IN ('not held','asked for','not sorted') AND " + not_hidden("e.item_id")),
                       "drafts": q("SELECT count(*) FROM drafts WHERE front_id = ? AND " + not_hidden("draft_id"))})
    return {"top_of_lane": top, "fronts": fronts,
            "note": "The strategy lane. The top of the lane applies to every front. Open a front to read it and see what hangs off it."}


def fronts_now(con: sqlite3.Connection, include_closed: bool = False) -> dict:
    """Every front's words as they stand now, in one read: the top of the lane, then each front that's active or paused
    (include_closed adds the won, lost and dropped). What hangs off each front is counted, not listed: open_front lists it."""
    listed = list_fronts(con)
    counts = {f["front_id"]: f for f in listed["fronts"]}
    top, fronts, left_out = [], [], []
    for f in con.execute("SELECT * FROM fronts WHERE " + not_hidden("front_id") + " ORDER BY kind = 'front', place"):
        row = {"front_id": f["front_id"], "title": f["title"], "version": f["version"], "changed_at": f["changed_at"],
               "position": f["position"]}
        if f["kind"] == "top of lane":
            top.append(row)
            continue
        if f["state"] not in ("active", "paused") and not include_closed:
            left_out.append(f"{f['front_id']} ({f['state']})")
            continue
        c = counts[f["front_id"]]
        row.update({"state": f["state"], "aim": f["aim"], "win_if": f["win_if"], "lose_if": f["lose_if"],
                    "live_notes": c["live_notes"], "live_next_steps": c["live_next_steps"],
                    "evidence_still_wanted": c["evidence_still_wanted"], "drafts": c["drafts"]})
        missing = [w for k, w in (("aim", "its aim"), ("win_if", "what would win it"), ("lose_if", "what would lose it")) if not f[k]]
        if missing:
            row["not_written_yet"] = missing
        fronts.append(row)
    out = {"top_of_lane": top, "fronts": fronts,
           "what_this_is": "Every front's words in full, as they stand now. Strategy on the workbench: thinking, not facts and not "
                           "evidence. Where a front's later lines disagree with its earlier ones, the later govern. What hangs off a "
                           "front (its notes, evidence wanted, drafts) is counted here; open_front lists it."}
    if left_out:
        out["left_out"] = "Closed fronts not shown: " + ", ".join(left_out) + ". Pass include_closed=True to read them."
    return out


# --------------------------------------------------------------------------- moving the old timeline's strategy by front in
STRATEGY_WORDS = ("STRATEGY BY FRONT",)


def front_name(heading: str) -> str:
    """'4D.1 — FRONT: SAC' -> 'SAC'; '4D.7 — FRONT: DAMAGES (opened …)' -> 'DAMAGES'; 'Front 1 — Repairs' -> 'Front 1 — Repairs'."""
    h = re.sub(r"[*_`]+", "", heading).strip()
    m = re.search(r"\bFRONT\s*:\s*(.+)$", h, re.I)
    if m:
        name = re.split(r"\s+\(", m.group(1), maxsplit=1)[0].strip(" —-")
        return name or h
    return re.sub(r"^\d+[A-Z]?(\.\d+)*\s*[—-]\s*", "", h).strip() or h


def is_front(heading: str) -> bool:
    """A block is a front when its heading, after any section number, starts 'FRONT:' or 'Front 1': '4D.1 — FRONT: SAC' is a
    front; '4D.3 — DOCTRINES FOR EVERY FRONT' is not."""
    h = re.sub(r"[*_`]+", "", heading or "").strip()
    h = re.sub(r"^\d+[A-Z]?(?:\.\d+)*\s*[—–-]\s*", "", h)
    return bool(re.match(r"FRONT\b\s*(?::|\d)", h, re.I))


def fronts_from_legacy(con: sqlite3.Connection, *, who: str, dry_run: bool = False, commit: bool = True) -> dict:
    """Move the old timeline's strategy by front into the fronts lane, word for word. Each '#### … FRONT …' block becomes a
    front whose first version is the block exactly as written; the other blocks (orientation, revisit list, doctrines) and the
    section's opening words go to the top of the lane. Aim and what would win or lose each front are left to be written: the
    old blocks don't separate them, and nothing is made up. Before writing, it proves every line reached the lane."""
    from .notes import _covers_everything, _short, legacy_sections_to_move, split_section
    who = (who or "").strip()
    if not who:
        raise ArepoError("Say who is moving the strategy in.")
    build = get_meta(con, "legacy_build") or "?"
    done = con.execute("SELECT section_id, converted_to FROM legacy_sections WHERE upper(heading) LIKE '%STRATEGY BY FRONT%' AND converted_to IS NOT NULL").fetchone()
    chosen = legacy_sections_to_move(con, STRATEGY_WORDS)
    if not chosen:
        if done and done["converted_to"] == "notes":
            raise ArepoError(f"Strategy by front ({done['section_id']}) was moved in as working notes by an earlier Arepo. "
                             "Rebuild the database from the old files to get the fronts lane.")
        raise ArepoError("There's no strategy-by-front section left to move in.")
    r = chosen[0]
    lines = r["text"].split("\n")
    parts = split_section(r["text"])
    problems = _covers_everything(r["text"], parts)
    if problems:
        raise ArepoError(f"Splitting {r['section_id']} would drop words ({'; '.join(problems[:5])}). Nothing was changed.")
    head = lines[0].lstrip("#").strip() if lines and lines[0].lstrip().startswith("#") else ""
    plan = []
    intro = next((p for p in parts if p["title"] == "Introduction"), None)
    if head or intro:
        words = "\n".join(x for x in (lines[0].strip() if head else "", intro["body"] if intro else "") if x)
        plan.append({"kind": "top of lane", "title": "Strategy by front: how the lane works", "position": words,
                     "line": (r["line_start"] or 1) + (intro["first_line"] if intro else 0)})
    for p in parts:
        if p is intro:
            continue
        heading = p.get("heading") or p["title"]
        front = is_front(heading)
        plan.append({"kind": "front" if front else "top of lane", "title": front_name(heading) if front else _short(heading, 90),
                     "position": p["body"], "line": (r["line_start"] or 1) + p["first_line"]})
    report = {"build": build, "section": r["section_id"], "fronts": [p["title"] for p in plan if p["kind"] == "front"],
              "top_of_lane": [p["title"] for p in plan if p["kind"] == "top of lane"], "dry_run": dry_run}
    if not report["fronts"]:
        report["note"] = "No block in this section is headed as a front; everything went to the top of the lane."
    if dry_run:
        return report
    begin_write(con)
    try:
        hashes, stamps = {}, {}
        base = con.execute("SELECT coalesce(max(place), 0) FROM fronts").fetchone()[0]
        for k, p in enumerate(plan, start=1):
            p["place"] = base + k            # the lane keeps the old order; the fronts take the first ids
        for p in sorted(plan, key=lambda p: (p["kind"] != "front", p["place"])):
            why = ("moved in word for word from the old timeline's strategy by front"
                   + ("; its aim and what would win or lose it are not written yet" if p["kind"] == "front" else ""))
            fid = add_front(con, title=p["title"], position=p["position"], who=who, kind=p["kind"], state="active",
                            came_from=f"the old timeline, BUILD{build}: strategy by front, line {p['line']}", why=why,
                            legacy_ref=f"{r['source_file']} line {p['line']}", place=p["place"], commit=False, log=False)
            row = lanes.get(con, FRONT, fid)
            hashes[fid], stamps[fid] = lanes.version_sha(FRONT, row), lanes.row_stamp(row)
        con.execute("UPDATE legacy_sections SET converted_to = 'fronts' WHERE section_id = ?", (r["section_id"],))
        con.execute("DELETE FROM search_index WHERE kind = 'legacy' AND object_id = ?", (r["section_id"],))
        audit(con, who, "fronts-from-legacy", None, {"build": build, "section": r["section_id"], "sha256": hashes, "stamps": stamps})
        report["theories_hung_on_fronts"] = hang_theories_by_front_column(con, who=who)
        if commit:
            con.commit()
    except Exception:
        if commit:
            con.rollback()
        raise
    return report


def _names(title: str) -> set:
    t = re.sub(r"[*_`]+", "", title).strip().lower()
    out = {t}
    for sep in (" — ", " - ", ":"):
        if sep in t:
            out.add(t.rsplit(sep, 1)[-1].strip())
    return out


def hang_theories_by_front_column(con: sqlite3.Connection, *, who: str) -> dict:
    """Hang the theories moved in from the old theory bank on the fronts their 'Front' column names ('SAC / Discovery' goes on
    both; 'All' on every front). Theories already on a front, and theories filed since, are left alone."""
    fronts = [(r["front_id"], _names(r["title"])) for r in con.execute("SELECT front_id, title FROM fronts WHERE kind = 'front' ORDER BY place")]
    out = {"hung": 0, "unmatched": []}
    if not fronts:
        return out
    links = {}
    for n in con.execute("SELECT note_id, body FROM notes WHERE kind = 'theory' AND came_from LIKE 'the old timeline%' AND note_id NOT IN "
                         "(SELECT l.note_id FROM note_links l JOIN fronts f ON f.front_id = l.target_id)"):
        m = re.search(r"^Front:\s*(.+)$", n["body"], re.M)
        if not m:
            continue
        targets = []
        for tok in re.split(r"\s*(?:/|,|&|\band\b)\s*", m.group(1).strip()):
            tok = tok.strip().lower()
            if not tok:
                continue
            if tok == "all":
                targets += [fid for fid, _ in fronts]
            else:
                targets += [fid for fid, names in fronts if tok in names]
        targets = list(dict.fromkeys(targets))
        if not targets:
            out["unmatched"].append(n["note_id"])
            continue
        from .notes import _add_links
        if _add_links(con, n["note_id"], targets, who):
            links[n["note_id"]] = targets
    if links:
        audit(con, who, "hang-theories", None, {"by_front_column": links})
    out["hung"] = len(links)
    return out
