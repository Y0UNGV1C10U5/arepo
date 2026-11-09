"""Proposals for new clocks, letters and contradictions, ticked in like facts (schema 6).

A model or a person suggests one; it waits outside the record until a person ticks it in or out. Each must rest on
something already in the record: at least one thing for a clock or a letter, and two for a contradiction (two things that
don't agree). What it rests on is checked when it's proposed and again at the tick. Once ticked in, the row is kept as
written, with who ticked it in, when and from which proposal; its fingerprint goes in the log, so the checker can prove it
wasn't changed afterwards. A change to it is a new proposal, never an edit."""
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
NAMES = {"clock": "a clock", "letter": "a letter", "contradiction": "a contradiction"}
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
    thinking = [f"{s} ({described(what_is(con, s))})" for s in out if what_is(con, s) in ("note", "front", "evidence wanted", "draft")]
    if thinking:
        raise ArepoError(f"{', '.join(thinking)}: thinking and work product, not part of the record, so not a source. Cite the page, banked entry, "
                         "letter, fact or statement it rests on. Nothing was proposed.")
    missing = [s for s in out if source_kind(con, s) is None]
    if missing:
        raise ArepoError(f"These aren't in this record: {', '.join(missing)}. Cite {SOURCES}. Nothing was proposed.")
    return out


def _propose(con, kind: str, payload: dict, proposed_by: str, title: str) -> dict:
    proposed_by = (proposed_by or "").strip()
    if not proposed_by:
        raise ArepoError("Say who is proposing it: a person's name, or the AI's.")
    begin_write(con)
    try:
        pid = "PR-" + uuid.uuid4().hex[:10]
        con.execute("INSERT INTO proposals(proposal_id, kind, payload_json, proposed_by, proposed_at, status) VALUES (?,?,?,?,?,'pending')",
                    (pid, kind, json.dumps(payload, ensure_ascii=False), proposed_by, now()))
        audit(con, proposed_by, "propose", pid, {"kind": kind, "title": title, "sources": payload["sources"]})
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {"proposal_id": pid, "kind": kind, "status": "pending", "payload": payload,
            "message": f"Proposed {NAMES[kind]}. It is not in the record. It waits for a person's tick."}


def propose_clock(con: sqlite3.Connection, *, label: str, due_date: str, sources, proposed_by: str, due_time=None, rule=None,
                  due_text=None, due_second_zone=None) -> dict:
    """A new live date: a deadline, a hearing, a response due. due_date is the day in the case's first time zone."""
    from .clocks import check_date, check_time, parse_due
    label = _words(label, "What falls due (the clock's label)")
    due_date = check_date(due_date)
    due_time = check_time(due_time)
    due_text = re.sub(r"\s+", " ", (due_text or "").strip()) or None
    if due_text:
        said_day, said_time = parse_due(due_text)
        if said_day and said_day != due_date:
            raise ArepoError(f"The words '{due_text}' name {said_day}, not {due_date}. Make them agree. Nothing was proposed.")
        if said_time and due_time and said_time != due_time:
            raise ArepoError(f"The words '{due_text}' give the time {said_time}, not {due_time}. Make them agree. Nothing was proposed.")
        due_time = due_time or said_time
    rule = re.sub(r"\s+", " ", (rule or "").strip()) or None
    src = _sources(con, sources, 1)
    payload = {"label": label, "due_date": due_date, "due_time": due_time, "due_text": due_text, "rule": rule,
               "due_second_zone": (due_second_zone or "").strip() or None, "sources": src}
    return _propose(con, "clock", payload, proposed_by, label)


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
    fields = [kind, row[idcol]] + [row[f] for f in FIELDS[kind]] + [row["added_at"], row["added_by"], row["from_proposal"]]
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
        when = both_zones(payload["due_date"], payload.get("due_time"), zones)
        due_text = payload.get("due_text") or (when["in_first_zone"] if payload.get("due_time") else
                                                say_day(dt.date.fromisoformat(payload["due_date"])))
        second = payload.get("due_second_zone") or when.get("in_second_zone")
        status = "rests on " + ", ".join(src) + (f"; counted: {payload['rule']}" if payload.get("rule") else "")
        con.execute("INSERT INTO clocks(clock_id, label, due_text, due_second_zone, source_status, legacy_ref, due_date, due_time, added_at, "
                    "added_by, from_proposal) VALUES (?,?,?,?,?,NULL,?,?,?,?,?)",
                    (rid, payload["label"], due_text, second, status, payload["due_date"], payload.get("due_time"), at, who, p["proposal_id"]))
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
        if d.get("row_id"):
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
            if lg.get("sha256") != row_sha(kind, r):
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
