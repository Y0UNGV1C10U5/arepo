"""Proposals for new clocks, letters and contradictions, ticked in like facts (schema 6), and for changes to those already
in the record (schema 7).

A model or a person suggests one; it waits outside the record until a person ticks it in or out. Each must rest on
something already in the record: at least one thing for a clock or a letter, and two for a contradiction (two things that
don't agree). What it rests on is checked when it's proposed and again at the tick. Once ticked in, the row is kept as
written, with who ticked it in, when and from which proposal; its fingerprint goes in the log, so the checker can prove it
wasn't changed afterwards. A change to it is a new proposal, never an edit.

A change names the row (K3, C12, D4), the fields it changes with their new words, why, and what in the record it rests on.
Ticked, the row moves to its next version: the row as it stood is kept first (version 1, then each later one) in
row_versions, with the reason, who ticked it, when and what it rests on, and the new version's fingerprint goes in the
log. The database itself refuses any other change to the row, and any deletion."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sqlite3
import uuid

from .db import ArepoError, audit, begin_write, canonical, next_id, now

KINDS = {"clock": ("clocks", "clock_id", "K"), "letter": ("correspondence", "corr_id", "C"),
         "contradiction": ("contradictions", "d_id", "D")}
FIELDS = {"clock": ("label", "due_text", "due_second_zone", "source_status", "due_date", "due_time"),
          "letter": ("date_text", "channel", "parties", "content", "status", "bank_ref"),
          "contradiction": ("title", "evidence", "why", "status")}
NAMES = {"clock": "a clock", "letter": "a letter", "contradiction": "a contradiction", "change": "a change"}
# Columns added in schema 8. A row's fingerprints carry them only once they're filled, so every fingerprint made before
# schema 8 still holds; once filled, they're covered like the rest, and change only by a ticked change.
LATER = {"clock": ("kind", "starts_on", "ends_on", "condition_text", "owner"), "letter": (), "contradiction": ("side",)}
LATER_ALL = frozenset(f for fs in LATER.values() for f in fs)
CLOCK_KINDS = ("date", "window", "condition")
SIDES = ("our record", "their evidence", "the court's papers")
SIDE_MEANS = {"our record": "a defect in our own record, to fix",
              "their evidence": "the other side's own papers disagreeing with each other: an asset, not a defect",
              "the court's papers": "the court's own papers disagreeing (a minute order and the docket, say): not ours to fix and "
                                    "not theirs to use; a point to raise with the court"}
# What a ticked change may alter. A clock's status ('vacated', 'done', 'met') takes it off the live clocks; its words stay.
CHANGEABLE = {"clock": ("label", "due_text", "due_date", "due_time", "due_second_zone", "status") + LATER["clock"],
              "letter": ("date_text", "channel", "parties", "content", "status"),
              "contradiction": ("title", "evidence", "why", "status") + LATER["contradiction"]}


def _val(row, f):
    """A column of a row, or of a kept snapshot that was made before the column existed (then None)."""
    return row.get(f) if isinstance(row, dict) else (row[f] if f in row.keys() else None)


def _clock_shape(merged: dict, new: dict = None) -> None:
    """A clock's kind and the fields that go with it agree: a window has its first and last day, in order; a condition says
    what has to happen first. Raises with the reason; nothing is proposed."""
    from .clocks import check_date
    kind = merged.get("kind")
    if kind not in (None,) + CLOCK_KINDS:
        raise ArepoError(f"A clock's kind is one of {', '.join(CLOCK_KINDS)}, not '{kind}'. Nothing was proposed.")
    for f in ("starts_on", "ends_on"):
        if merged.get(f):
            # a day being put in now gets the full rule; one the clock already holds is only checked as a real day (an old record stays workable)
            merged[f] = check_date(merged[f], "A window's first and last day", stored=new is not None and f not in new)
    if kind == "window":
        if not (merged.get("starts_on") and merged.get("ends_on")):
            raise ArepoError("A window has a first day (starts_on) and a last day (ends_on). Nothing was proposed.")
        if merged["starts_on"] > merged["ends_on"]:
            raise ArepoError(f"The window starts on {merged['starts_on']}, after it ends on {merged['ends_on']}. Nothing was proposed.")
    elif merged.get("starts_on") or merged.get("ends_on"):
        raise ArepoError("Only a window has a first and last day (starts_on, ends_on). Make its kind 'window', or leave them empty. "
                         "Nothing was proposed.")
    if kind == "condition" and not merged.get("condition_text"):
        raise ArepoError("A condition says what has to happen first (condition_text). Nothing was proposed.")
BY_LETTER = {"K": "clock", "C": "letter", "D": "contradiction"}
SOURCES = ("a page stamp (HILL000123), banked entry (P6.13.2, O0012.3), letter (C12), fact (F0040), settled statement (ST3), "
           "clock (K4) or contradiction (D9)")


def source_kind(con: sqlite3.Connection, s: str):
    """What a cited source is in this record, or None if it isn't here (a retired fact doesn't count)."""
    s = (s or "").strip()
    b = con.execute("SELECT kind FROM bank WHERE bank_id = ?", (s,)).fetchone()
    if b:
        return "bank_pinpoint" if b["kind"] in ("pinpoint", "ocr_page") else "bank_section"
    for kind, sql in (("page", "SELECT 1 FROM pages WHERE stamp = ?"),
                      ("correspondence", "SELECT 1 FROM correspondence WHERE corr_id = ?"),
                      ("fact", "SELECT 1 FROM facts WHERE fact_id = ? AND status != 'retired'"),
                      ("statement", "SELECT 1 FROM statements WHERE statement_id = ?"),
                      ("clock", "SELECT 1 FROM clocks WHERE clock_id = ?"),
                      ("contradiction", "SELECT 1 FROM contradictions WHERE d_id = ?")):
        if con.execute(sql, (s,)).fetchone():
            return kind
    return None


def _words(value, what: str) -> str:
    v = re.sub(r"[ \t]+", " ", (value or "").strip())
    if not v:
        raise ArepoError(f"{what} can't be empty.")
    return v


# What a source may never be: thinking and work product, including the four tables (docket, discovery, authorities, costs).
WORKBENCH_KINDS = ("note", "front", "evidence wanted", "draft", "docket entry", "discovery item", "authority", "cost")


def _sources(con, sources, need: int) -> list:
    out = []
    for s in sources or []:
        s = (s or "").strip()
        if s and s not in out:
            out.append(s)
    if len(out) < need:
        raise ArepoError(("A contradiction is two things that don't agree, so it cites at least two things in the record, one for each side: "
                          if need > 1 else "It must rest on at least one thing in the record: ") + SOURCES + ". Nothing was proposed.")
    from .notes import described, what_is
    thinking = [f"{s} ({described(what_is(con, s))})" for s in out if what_is(con, s) in WORKBENCH_KINDS]
    if thinking:
        raise ArepoError(f"{', '.join(thinking)}: thinking and work product, not part of the record, so not a source. Cite the page, banked entry, "
                         "letter, fact or statement it rests on. Nothing was proposed.")
    missing = [s for s in out if source_kind(con, s) is None]
    if missing:
        raise ArepoError(f"These aren't in this record: {', '.join(missing)}. Cite {SOURCES}. Nothing was proposed.")
    return out


def payload_sha(payload_json: str) -> str:
    """The fingerprint of a proposal's words as stored, which its log entry carries."""
    import hashlib
    return hashlib.sha256((payload_json or "").encode("utf-8")).hexdigest()

def _propose(con, kind: str, payload: dict, proposed_by: str, title: str, commit: bool = True) -> dict:
    proposed_by = (proposed_by or "").strip()
    if not proposed_by:
        raise ArepoError("Say who is proposing it: a person's name, or the AI's.")
    begin_write(con)
    try:
        pid = "PR-" + uuid.uuid4().hex[:10]
        body = json.dumps(payload, ensure_ascii=False)
        con.execute("INSERT INTO proposals(proposal_id, kind, payload_json, proposed_by, proposed_at, status) VALUES (?,?,?,?,?,'pending')",
                    (pid, kind, body, proposed_by, now()))
        audit(con, proposed_by, "propose", pid, {"kind": kind, "title": title, "sources": payload["sources"], "sha256": payload_sha(body)})
        if commit:
            con.commit()
    except Exception:
        if commit:
            con.rollback()
        raise
    return {"proposal_id": pid, "kind": kind, "status": "pending", "payload": payload,
            "message": f"Proposed {NAMES[kind]}. It is not in the record. It waits for a person's tick."}


def propose_clock(con: sqlite3.Connection, *, label: str, due_date: str = None, sources, proposed_by: str, due_time=None, rule=None,
                  due_text=None, due_second_zone=None, kind=None, starts_on=None, ends_on=None, condition_text=None,
                  owner=None, commit: bool = True) -> dict:
    """A new live date: a deadline, a hearing, a response due. due_date is the day in the case's first time zone. One date
    per clock. kind 'window' (from starts_on to ends_on; due_date is its first day) or 'condition' (condition_text says what
    has to happen first; it may have no date yet). owner: whose move it is."""
    from .clocks import check_date, check_time, parse_due
    label = _words(label, "What falls due (the clock's label)")
    shape = {"kind": (kind or "").strip().lower() or None, "starts_on": (starts_on or "").strip() or None,
             "ends_on": (ends_on or "").strip() or None, "condition_text": re.sub(r"\s+", " ", (condition_text or "").strip()) or None}
    _clock_shape(shape)
    if shape["kind"] == "window":
        due_date = due_date or shape["starts_on"]
        if due_date != shape["starts_on"]:
            raise ArepoError(f"A window's day (due_date) is its first day, {shape['starts_on']}. Nothing was proposed.")
    if shape["kind"] == "condition" and not (due_date or "").strip():
        due_date = None
    else:
        due_date = check_date(due_date)
    due_time = check_time(due_time)
    due_text = re.sub(r"\s+", " ", (due_text or "").strip()) or None
    if due_text:
        _one_day(due_text, due_date)
        said_day, said_time = parse_due(due_text)
        if said_day and said_day != due_date:
            raise ArepoError(f"The words '{due_text}' name {said_day}, not {due_date}. Make them agree. Nothing was proposed.")
        if said_time and due_time and said_time != due_time:
            raise ArepoError(f"The words '{due_text}' give the time {said_time}, not {due_time}. Make them agree. Nothing was proposed.")
        due_time = due_time or said_time
    rule = re.sub(r"\s+", " ", (rule or "").strip()) or None
    src = _sources(con, sources, 1)
    payload = {"label": label, "due_date": due_date, "due_time": due_time, "due_text": due_text, "rule": rule,
               "due_second_zone": (due_second_zone or "").strip() or None, "sources": src,
               **{k: v for k, v in shape.items() if v}, **({"owner": owner.strip()} if (owner or "").strip() else {})}
    return _propose(con, "clock", payload, proposed_by, label, commit=commit)


def _one_day(words: str, due_date) -> None:
    """Words that name more than one day can't sit beside a single date: which day the calendar keeps would be a guess
    (the outside review's B7)."""
    from .clocks import days_named
    days = days_named(words)
    if due_date and len(days) > 1:
        raise ArepoError(f"The words '{words}' name more than one day ({', '.join(sorted(days))}), so a single date beside them "
                         "would be a guess. Leave the date out (it's kept as written, with no day), or make the words name one day. "
                         "Nothing was proposed.")

def propose_letter(con: sqlite3.Connection, *, date: str, channel: str, parties: str, content: str, status: str, sources,
                   proposed_by: str) -> dict:
    """A new row in the register of letters, emails and messages in and out."""
    from .clocks import check_date
    payload = {"date": check_date(date, "The letter's date"), "channel": _words(channel, "How it went (the channel: email, letter, text)"),
               "parties": _words(parties, "Who it was from and to"), "content": _words(content, "What it is, in a line"),
               "status": _words(status, "Its status (sent, received)"), "sources": _sources(con, sources, 1)}
    return _propose(con, "letter", payload, proposed_by, f"{payload['date']} {payload['parties']}")


def propose_contradiction(con: sqlite3.Connection, *, title: str, evidence: str, why: str, sources, proposed_by: str) -> dict:
    """Two things in the record that don't agree: a divergence, kept side by side until it's resolved."""
    payload = {"title": _words(title, "What doesn't agree (the title)"), "evidence": _words(evidence, "The two sides, each with where it is"),
               "why": _words(why, "Why it matters"), "sources": _sources(con, sources, 2)}
    return _propose(con, "contradiction", payload, proposed_by, payload["title"])


def row_sha(kind: str, row) -> str:
    """The fingerprint of a clock, letter or contradiction ticked in: its words, who ticked it in, when, and from which proposal."""
    table, idcol, _ = KINDS[kind]
    fields = [kind, _val(row, idcol)] + [_val(row, f) for f in FIELDS[kind]] + [_val(row, "added_at"), _val(row, "added_by"),
                                                                              _val(row, "from_proposal")]
    fields += [[f, _val(row, f)] for f in LATER[kind] if _val(row, f) is not None]
    return hashlib.sha256(canonical(fields).encode("utf-8")).hexdigest()


def accept(con: sqlite3.Connection, p, *, who: str, note: str, at: str) -> str:
    """Tick a clock, letter or contradiction into the record. Runs inside decide_proposal's transaction; doesn't commit."""
    from .clocks import both_zones, case_zones, say_day
    kind = p["kind"]
    payload = json.loads(p["payload_json"])
    gone = [s for s in payload.get("sources", []) if source_kind(con, s) is None]
    if gone:
        raise ArepoError(f"Proposal {p['proposal_id']} rests on things that aren't in the record now: {', '.join(gone)}. "
                         "It can't be ticked in as it stands; reject it, or have it proposed again with real sources.")
    table, idcol, prefix = KINDS[kind]
    rid = next_id(con, table, idcol, prefix)
    src = payload["sources"]
    if kind == "clock":
        zones = case_zones(con)
        if payload.get("due_date"):
            when = both_zones(payload["due_date"], payload.get("due_time"), zones)
            due_text = payload.get("due_text") or (when["in_first_zone"] if payload.get("due_time") else
                                                    say_day(dt.date.fromisoformat(payload["due_date"])))
            if payload.get("kind") == "window" and not payload.get("due_text"):
                due_text = (f"from {say_day(dt.date.fromisoformat(payload['starts_on']))} "
                            f"to {say_day(dt.date.fromisoformat(payload['ends_on']))}")
            second = payload.get("due_second_zone") or when.get("in_second_zone")
        else:
            due_text, second = payload.get("due_text") or f"when {payload['condition_text']}", payload.get("due_second_zone")
        status = "rests on " + ", ".join(src) + (f"; counted: {payload['rule']}" if payload.get("rule") else "")
        con.execute("INSERT INTO clocks(clock_id, label, due_text, due_second_zone, source_status, legacy_ref, due_date, due_time, added_at, "
                    "added_by, from_proposal, kind, starts_on, ends_on, condition_text, owner) VALUES (?,?,?,?,?,NULL,?,?,?,?,?,?,?,?,?,?)",
                    (rid, payload["label"], due_text, second, status, payload.get("due_date"), payload.get("due_time"), at, who,
                     p["proposal_id"], payload.get("kind"), payload.get("starts_on"), payload.get("ends_on"),
                     payload.get("condition_text"), payload.get("owner")))
    elif kind == "letter":
        con.execute("INSERT INTO correspondence(corr_id, date_text, channel, parties, content, status, bank_ref, legacy_ref, added_at, added_by, "
                    "from_proposal) VALUES (?,?,?,?,?,?,NULL,NULL,?,?,?)",
                    (rid, payload["date"], payload["channel"], payload["parties"], payload["content"], payload["status"], at, who, p["proposal_id"]))
        con.execute("INSERT INTO search_index(kind, object_id, title, text) VALUES ('correspondence', ?, ?, ?)", (rid, payload["parties"], payload["content"]))
    else:
        con.execute("INSERT INTO contradictions(d_id, title, evidence, why, status, legacy_ref, added_at, added_by, from_proposal) "
                    "VALUES (?,?,?,?,'open',NULL,?,?,?)", (rid, payload["title"], payload["evidence"], payload["why"], at, who, p["proposal_id"]))
        con.execute("INSERT INTO search_index(kind, object_id, title, text) VALUES ('contradiction', ?, ?, ?)",
                    (rid, payload["title"], f"{payload['evidence']} {payload['why']}"))
    for s in src:
        con.execute("INSERT INTO row_sources(row_id, target_id, ref_kind) VALUES (?,?,?)", (rid, s, source_kind(con, s)))
    row = con.execute(f"SELECT * FROM {table} WHERE {idcol} = ?", (rid,)).fetchone()
    audit(con, who, "accept", p["proposal_id"], {"kind": kind, "row_id": rid, "sha256": row_sha(kind, row), "sources": src, "note": note})
    return f"Accepted {p['proposal_id']}. It is now {NAMES[kind].split(' ', 1)[1]} {rid}, ticked by {who}."


def rests_on(con: sqlite3.Connection, row_id: str) -> list:
    return [{"id": r["target_id"], "kind": r["ref_kind"]} for r in
            con.execute("SELECT target_id, ref_kind FROM row_sources WHERE row_id = ? ORDER BY rowid", (row_id,))]


def ticked_rows(con: sqlite3.Connection):
    """(what doesn't match the log, counts) for every clock, letter and contradiction ticked in from a proposal: each as
    written, standing on what the log says it rests on, each of those still in the record, and none gone."""
    logged = {}
    for (detail,) in con.execute("SELECT detail_json FROM audit WHERE action = 'accept' ORDER BY seq"):
        d = json.loads(detail)
        if d.get("row_id") and d.get("kind") in KINDS:      # ticked in; a change to it is checked by changed_rows
            logged[d["row_id"]] = d
    problems, counts, seen = [], {k: 0 for k in KINDS}, set()
    for kind, (table, idcol, _) in KINDS.items():
        for r in con.execute(f"SELECT * FROM {table} WHERE from_proposal IS NOT NULL ORDER BY {idcol}"):
            rid = r[idcol]
            seen.add(rid)
            counts[kind] += 1
            lg = logged.get(rid)
            if not lg or lg.get("kind") != kind:
                problems.append(f"{rid} (not in the log)")
                continue
            as_ticked = r
            if r["version"] > 1:      # changed since: compare the version it was ticked in as
                first = con.execute("SELECT fields_json FROM row_versions WHERE row_id = ? AND version = 1", (rid,)).fetchone()
                as_ticked = json.loads(first[0]) if first else r
            if lg.get("sha256") != row_sha(kind, as_ticked):
                problems.append(f"{rid} (not as written)")
            have = [t for (t,) in con.execute("SELECT target_id FROM row_sources WHERE row_id = ? ORDER BY rowid", (rid,))]
            if set(have) != set(lg.get("sources") or []):
                problems.append(f"{rid} (what it rests on isn't as the log recorded)")
            gone = [t for t in have if source_kind(con, t) is None]
            if gone:
                problems.append(f"{rid} (rests on {', '.join(gone)}, which isn't in the record)")
    problems += [f"{rid} (gone)" for rid in logged if rid not in seen]
    stray = [r[0] for r in con.execute("SELECT DISTINCT row_id FROM row_sources") if r[0] not in seen and r[0] not in logged]
    problems += [f"{rid} (rests on things, but there's no such row ticked in)" for rid in stray]
    return problems, counts


# ---------------------------------------------------------------- changes to a row already in the record (schema 7)

def _row(con: sqlite3.Connection, row_id: str):
    rid = (row_id or "").strip().upper()
    m = re.fullmatch(r"([KCD])\d+", rid)
    if not m:
        raise ArepoError(f"'{row_id}' isn't a clock (K3), letter (C12) or contradiction (D4). Nothing was proposed.")
    kind = BY_LETTER[m.group(1)]
    table, idcol, _ = KINDS[kind]
    row = con.execute(f"SELECT * FROM {table} WHERE {idcol} = ?", (rid,)).fetchone()
    if not row:
        raise ArepoError(f"There's no {NAMES[kind].split(' ', 1)[1]} {rid} in the record. Nothing was proposed.")
    return kind, rid, row


def snapshot(row) -> dict:
    """The whole row, as kept in row_versions (its version number is the key, so it isn't in here). A schema-8 column
    that's still empty is left out, so a version kept before schema 8 still matches the row."""
    return {k: row[k] for k in row.keys() if k != "version" and not (k in LATER_ALL and row[k] is None)}


def snapshot_sha(snap: dict) -> str:
    return hashlib.sha256(canonical(snap).encode("utf-8")).hexdigest()


def propose_change(con: sqlite3.Connection, *, row_id: str, changes: dict, why: str, sources, proposed_by: str,
                   commit: bool = True) -> dict:
    """A change to a clock, letter or contradiction already in the record: the fields it changes and their new words,
    why, and what in the record it rests on. It waits for a person's tick, like any proposal."""
    from .clocks import check_date, check_time, parse_due
    kind, rid, row = _row(con, row_id)
    if not isinstance(changes, dict) or not changes:
        raise ArepoError("Say what changes: each field and its new words. Nothing was proposed.")
    bad = [f for f in changes if f not in CHANGEABLE[kind]]
    if bad:
        raise ArepoError(f"{', '.join(bad)} can't be changed on {NAMES[kind]}. What can: {', '.join(CHANGEABLE[kind])}. Nothing was proposed.")
    new = {f: (None if v is None else (re.sub(r"[ \t]+", " ", str(v).strip()) or None)) for f, v in changes.items()}
    if kind == "clock":
        if new.get("due_date") is not None:
            new["due_date"] = check_date(new["due_date"])
        if new.get("due_time") is not None:
            new["due_time"] = check_time(new["due_time"])
        if new.get("due_text") is not None:
            _one_day(new["due_text"], new.get("due_date", row["due_date"]))
            said_day, said_time = parse_due(new["due_text"])
            if said_day:
                if "due_date" in new and new["due_date"] != said_day:
                    raise ArepoError(f"The words '{new['due_text']}' name {said_day}, not {new['due_date']}. Make them agree. Nothing was proposed.")
                new["due_date"] = said_day
                if said_time:
                    if new.get("due_time") and new["due_time"] != said_time:
                        raise ArepoError(f"The words '{new['due_text']}' give the time {said_time}, not {new['due_time']}. Make them agree. "
                                         "Nothing was proposed.")
                    new["due_time"] = said_time
            elif "due_date" not in new:
                raise ArepoError(f"The words '{new['due_text']}' don't name a plain day. Say the day it now falls due (due_date), "
                                 "or that it has none (due_date empty). Nothing was proposed.")
    if kind == "clock" and any(f in new for f in LATER["clock"]):
        if new.get("kind") is not None:
            new["kind"] = new["kind"].lower()
        merged = {f: new.get(f, row[f]) for f in ("kind", "starts_on", "ends_on", "condition_text")}
        _clock_shape(merged, new)
        for f in ("starts_on", "ends_on"):
            if f in new:
                new[f] = merged[f]
        if merged.get("kind") == "window" and new.get("due_date", row["due_date"]) != merged["starts_on"]:
            new["due_date"] = merged["starts_on"]
    elif kind == "clock" and "due_date" in new and row["kind"] == "window" and new["due_date"] != row["starts_on"]:
        raise ArepoError(f"{rid} is a window: its day is its first day, {row['starts_on']}. To move it, change when the window "
                         "starts or ends (starts_on, ends_on). Nothing was proposed.")
    if kind == "contradiction" and new.get("side") is not None:
        new["side"] = new["side"].lower()
        if new["side"].replace("’", "'") in SIDES:
            new["side"] = new["side"].replace("’", "'")
        if new["side"] not in SIDES:
            raise ArepoError("A contradiction's side is " + "; ".join(f"'{k}' ({v})" for k, v in SIDE_MEANS.items())
                             + ". Nothing was proposed.")
    unchanged = [f for f, v in new.items() if row[f] == v]
    if len(unchanged) == len(new):
        raise ArepoError(f"{rid} already says that. Nothing was proposed.")
    why = _words(why, "Why it changes")
    src = _sources(con, sources, 1)
    if rid in src:
        raise ArepoError(f"A change to {rid} can't rest on {rid} itself: cite what shows it changed. Nothing was proposed.")
    payload = {"row_id": rid, "kind": kind, "changes": new, "why": why, "sources": src, "from_version": row["version"]}
    return _propose(con, "change", payload, proposed_by, f"{rid}: {why}", commit=commit)


BATCH = 100      # the most proposals, rulings or links made in one call


def propose_changes(con: sqlite3.Connection, *, changes, proposed_by: str) -> dict:
    """Several changes in one go (sorting many contradictions by side, say): each its own proposal, ticked in or rejected on
    its own, and all of them proposed or none."""
    if not isinstance(changes, list) or not changes:
        raise ArepoError("Give the changes as a list, each with row_id, changes, why and sources. Nothing was proposed.")
    if len(changes) > BATCH:
        raise ArepoError(f"{len(changes)} at once is more than {BATCH}: send them in parts. Nothing was proposed.")
    seen = {}
    for i, c in enumerate(changes, start=1):
        if not isinstance(c, dict):
            raise ArepoError(f"Change {i} isn't a row_id with its changes, why and sources. Nothing was proposed.")
        rid = str(c.get("row_id") or "").strip().upper()
        if rid in seen:
            raise ArepoError(f"Changes {seen[rid]} and {i} both change {rid}: give one change per row (it can change several "
                             "fields). Nothing was proposed.")
        seen[rid] = i
    made = []
    begin_write(con)
    try:
        for i, c in enumerate(changes, start=1):
            try:
                made.append(propose_change(con, row_id=c.get("row_id"), changes=c.get("changes"), why=c.get("why"),
                                           sources=c.get("sources"), proposed_by=proposed_by, commit=False))
            except ArepoError as e:
                raise ArepoError(f"Change {i} ({c.get('row_id')}): {str(e).replace(' Nothing was proposed.', '')} "
                                 f"None of the {len(changes)} was proposed.") from None
        con.commit()
    except Exception:
        if con.in_transaction:
            con.rollback()
        raise
    return {"count": len(made), "proposed": [{"proposal_id": m["proposal_id"], "row_id": m["payload"]["row_id"]} for m in made],
            "message": f"Proposed {len(made)} changes, each waiting for a person's tick on its own. None is in the record yet."}


def accept_change(con: sqlite3.Connection, p, *, who: str, note: str, at: str) -> str:
    """Tick a change in: keep the row as it stood, then move it to its next version. Inside decide_proposal's transaction."""
    from .clocks import both_zones, case_zones, say_day
    payload = json.loads(p["payload_json"])
    kind, rid, row = _row(con, payload["row_id"])
    if row["version"] != payload["from_version"]:
        raise ArepoError(f"{rid} has changed since this was proposed (it was version {payload['from_version']}, it's now version "
                         f"{row['version']}). Reject it, and have it proposed again against {rid} as it stands.")
    gone = [s for s in payload.get("sources", []) if source_kind(con, s) is None]
    if gone:
        raise ArepoError(f"Proposal {p['proposal_id']} rests on things that aren't in the record now: {', '.join(gone)}. "
                         "It can't be ticked in as it stands; reject it, or have it proposed again with real sources.")
    table, idcol, _ = KINDS[kind]
    v = row["version"]
    if not con.execute("SELECT 1 FROM row_versions WHERE row_id = ? AND version = ?", (rid, v)).fetchone():
        if v != 1:
            raise ArepoError(f"{rid} is at version {v}, but that version isn't kept. Run the check; nothing was changed.")
        first = snapshot(row)
        con.execute("INSERT INTO row_versions(row_id, version, fields_json, sha256, why, sources_json, made_at, made_by, from_proposal) "
                    "VALUES (?,1,?,?,NULL,NULL,?,?,?)",
                    (rid, canonical(first), snapshot_sha(first), row["added_at"] or at,
                     row["added_by"] or "carried over from the old record (kept as it stood at its first change)", row["from_proposal"]))
    new = dict(payload["changes"])
    if kind == "clock" and ("due_date" in new or "due_time" in new):
        day = new.get("due_date", row["due_date"])
        time = new.get("due_time", row["due_time"])
        if day and "due_text" not in new:
            when = both_zones(day, time, case_zones(con))
            new["due_text"] = when["in_first_zone"] if time else say_day(dt.date.fromisoformat(day))
        if day and "due_second_zone" not in new:
            new["due_second_zone"] = both_zones(day, time, case_zones(con)).get("in_second_zone")
    after = {**snapshot(row), **new}
    sha = snapshot_sha(after)
    src = payload["sources"]
    con.execute("INSERT INTO row_versions(row_id, version, fields_json, sha256, why, sources_json, made_at, made_by, from_proposal) "
                "VALUES (?,?,?,?,?,?,?,?,?)", (rid, v + 1, canonical(after), sha, payload["why"], json.dumps(src), at, who, p["proposal_id"]))
    sets = ", ".join(f"{f} = ?" for f in new) + ", version = ?"
    con.execute(f"UPDATE {table} SET {sets} WHERE {idcol} = ?", (*new.values(), v + 1, rid))
    if kind in ("letter", "contradiction"):
        r = con.execute(f"SELECT * FROM {table} WHERE {idcol} = ?", (rid,)).fetchone()
        ikind, title, text = (("correspondence", r["parties"], r["content"]) if kind == "letter"
                              else ("contradiction", r["title"], f"{r['evidence']} {r['why']}"))
        con.execute("DELETE FROM search_index WHERE kind = ? AND object_id = ?", (ikind, rid))
        con.execute("INSERT INTO search_index(kind, object_id, title, text) VALUES (?,?,?,?)", (ikind, rid, title, text))
    audit(con, who, "accept", p["proposal_id"], {"kind": "change", "row_id": rid, "version": v + 1, "sha256": sha,
                                                 "sources": src, "why": payload["why"], "note": note})
    return f"Accepted {p['proposal_id']}. {rid} is now at version {v + 1}, ticked by {who}; every earlier version is kept."


def versions(con: sqlite3.Connection, row_id: str) -> list:
    """Every kept version of a row, oldest first: what it said, why it changed, who ticked it, when, and what it rests on."""
    return [{"version": r["version"], "fields": json.loads(r["fields_json"]), "why": r["why"],
             "rests_on": json.loads(r["sources_json"]) if r["sources_json"] else [], "made_at": r["made_at"], "made_by": r["made_by"],
             "from_proposal": r["from_proposal"]}
            for r in con.execute("SELECT * FROM row_versions WHERE row_id = ? ORDER BY version", (row_id,))]


def changed_rows(con: sqlite3.Connection):
    """(what doesn't match, how many changes) for every clock, letter and contradiction changed by a tick: its versions run
    1, 2, 3 with none missing, each as made; the row is as its last version left it; each change is in the log as ticked,
    from an accepted change proposal, resting on things still in the record; and no row moved on without a version kept."""
    logged = {}
    for (detail,) in con.execute("SELECT detail_json FROM audit WHERE action = 'accept' ORDER BY seq"):
        d = json.loads(detail)
        if d.get("kind") == "change":
            logged[(d.get("row_id"), d.get("version"))] = d
    kept = {}
    for r in con.execute("SELECT * FROM row_versions ORDER BY row_id, version"):
        kept.setdefault(r["row_id"], []).append(r)
    rows = {}
    for kind, (table, idcol, _) in KINDS.items():
        for r in con.execute(f"SELECT * FROM {table}"):
            rows[r[idcol]] = r
    problems, changes = [], 0
    for rid, vs in kept.items():
        row = rows.get(rid)
        if row is None:
            problems.append(f"{rid} (has kept versions, but there's no such row)")
            continue
        nums = [v["version"] for v in vs]
        if nums != list(range(1, len(nums) + 1)):
            problems.append(f"{rid} (its kept versions aren't 1 to {len(nums)})")
        for v in vs:
            if snapshot_sha(json.loads(v["fields_json"])) != v["sha256"]:
                problems.append(f"{rid} version {v['version']} (not as made)")
        if row["version"] != nums[-1]:
            problems.append(f"{rid} (it's at version {row['version']}, but its last kept version is {nums[-1]})")
        elif snapshot_sha(snapshot(row)) != vs[-1]["sha256"]:
            problems.append(f"{rid} (not as its last ticked change left it)")
        for v in vs[1:]:
            changes += 1
            lg = logged.get((rid, v["version"]))
            if not lg or lg.get("sha256") != v["sha256"]:
                problems.append(f"{rid} version {v['version']} (not in the log as ticked)")
            pr = con.execute("SELECT status, kind, payload_json FROM proposals WHERE proposal_id = ?", (v["from_proposal"],)).fetchone()
            if not pr or pr["status"] != "accepted" or pr["kind"] != "change" or json.loads(pr["payload_json"]).get("row_id") != rid:
                problems.append(f"{rid} version {v['version']} (no ticked change proposal behind it)")
            gone = [s for s in json.loads(v["sources_json"] or "[]") if source_kind(con, s) is None]
            if gone:
                problems.append(f"{rid} version {v['version']} (rests on {', '.join(gone)}, which isn't in the record)")
    problems += [f"{rid} (it's at version {r['version']}, with no versions kept)" for rid, r in rows.items() if r["version"] > 1 and rid not in kept]
    problems += [f"{rid} version {ver} (in the log as ticked, but not kept)" for (rid, ver) in logged
                 if ver not in [v["version"] for v in kept.get(rid, [])]]
    return problems, changes
