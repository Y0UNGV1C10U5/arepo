"""What's waiting on the person, in one list, in plain words (Andy, 11 November 2026: a code tells him nothing, and anything
he never sees again is gone).

Everything that waits on his yes, his no or his words, numbered once across the whole list so he can answer by number:
proposals waiting for his tick (sorting contradictions by side, changes to clocks and the rest, new clocks, facts, letters,
contradictions), questions waiting on his answer, rulings waiting on his word, marks waiting for his reading, open items,
evidence that names what settles it, and evidence whose state was never sorted. Each item says what it is in its own words,
what it rests on in plain words, and what a yes would do. No record numbers appear in the words: those stay with the item
for whoever acts on his answer. The list is computed from the record each time; it stores nothing."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3

from .clocks import shown_label
from .hidden import is_hidden, not_hidden
from .proposals import SIDE_MEANS as SIDE_WORDS   # what each side means, in the words the person reads
from .proposals import payload_sha

FIELD_WORDS = {
    "clock": {"label": "what falls due", "due_text": "the date as written", "due_date": "the day", "due_time": "the time",
              "due_second_zone": "the time in the second zone", "status": "status", "source_status": "status as written",
              "kind": "kind (a date, a window or a condition)", "starts_on": "first day", "ends_on": "last day",
              "condition_text": "what has to happen first", "owner": "whose move"},
    "letter": {"date_text": "date", "channel": "how it went", "parties": "between", "content": "what it says", "status": "status"},
    "contradiction": {"title": "what doesn't agree", "evidence": "the two sides", "why": "why it matters", "status": "status",
                      "side": "which side"},
}
ROWS = {"clock": ("clocks", "clock_id"), "letter": ("correspondence", "corr_id"), "contradiction": ("contradictions", "d_id")}
GROUPS = (
    ("sides", "Sorting contradictions by side", "yes or no"),
    ("changes", "Changes to what's in the record", "yes or no"),
    ("new clocks", "New clocks", "yes or no"),
    ("new facts", "New facts", "yes or no"),
    ("new letters", "New letters", "yes or no"),
    ("new contradictions", "New contradictions", "yes or no"),
    ("questions", "Questions waiting on your answer", "in your words"),
    ("rulings", "Rulings waiting on your word", "yes, or in your words"),
    ("marks", "Marks waiting for your reading", "with your reading"),
    ("open items", "Open items", "in your words"),
    ("evidence settled", "Evidence that names what settles it", "yes, or in your words"),
    ("evidence unsorted", "Evidence wanted whose state was never sorted", "in your words"),
)


def _q(s) -> str:
    return f'"{" ".join(str(s).split())}"' if s else '""'


def _short_day(stamp: str) -> str:
    try:
        d = dt.datetime.fromisoformat(stamp)
        return f"{d.day} {d.strftime('%b')}"
    except (TypeError, ValueError):
        return ""


def plain(con: sqlite3.Connection, ref: str) -> str:
    """Something in the record or on the workbench, named in words a person knows, never by its number."""
    r = (ref or "").strip()
    if is_hidden(con, r):
        return "something taken out of view"
    one = lambda sql: con.execute(sql, (r,)).fetchone()
    row = one("SELECT p.page_num, d.file_name FROM pages p JOIN documents d USING(doc_id) WHERE p.stamp = ?")
    if row:
        return f"page {row[0]} of {row[1]}"
    for sql, say in (
            ("SELECT title FROM facts WHERE fact_id = ?", lambda x: f"the fact {_q(x[0])}"),
            ("SELECT channel, date_text, parties FROM correspondence WHERE corr_id = ?",
             lambda x: f"the {x[0] or 'letter'} of {x[1] or 'no date'}" + (f" ({x[2]})" if x[2] else "")),
            ("SELECT given_by, settled_at FROM statements WHERE statement_id = ?",
             lambda x: f"{x[0] or 'a'}'s settled statement" + (f" of {_short_day(x[1])}" if _short_day(x[1]) else "")),
            ("SELECT label FROM clocks WHERE clock_id = ?", lambda x: f"the clock {_q(shown_label(con, x[0]))}"),
            ("SELECT title FROM contradictions WHERE d_id = ?", lambda x: f"the contradiction {_q(x[0])}"),
            ("SELECT title, label FROM bank WHERE bank_id = ?", lambda x: f"the old record's {_q(x[0] or x[1])}"),
            ("SELECT file_name FROM documents WHERE doc_id = ?", lambda x: f"the document {x[0]}"),
            ("SELECT title FROM notes WHERE note_id = ?", lambda x: f"the note {_q(x[0])}"),
            ("SELECT title FROM fronts WHERE front_id = ?", lambda x: f"the workstream {_q(x[0])}"),
            ("SELECT title FROM evidence_wanted WHERE item_id = ?", lambda x: f"the evidence wanted {_q(x[0])}"),
            ("SELECT title FROM drafts WHERE draft_id = ?", lambda x: f"the paper {_q(x[0])}"),
            ("SELECT title FROM rulings WHERE ruling_id = ?", lambda x: f"the ruling {_q(x[0])}"),
            ("SELECT question FROM decisions WHERE decision_id = ?", lambda x: f"the question {_q(x[0])}"),
            ("SELECT text FROM open_items WHERE item_id = ?", lambda x: f"the open item {_q(x[0])}")):
        row = one(sql)
        if row:
            return say(row)
    return "something no longer in the record"


def _rests(con, sources) -> str:
    return "; ".join(plain(con, s) for s in sources or []) or "nothing named"


def _when(con, due_date, due_time) -> str:
    from .clocks import both_zones, case_zones
    try:
        z = both_zones(due_date, due_time, case_zones(con))
    except Exception:
        return due_date
    return z["in_first_zone"] + (f" ({z['in_second_zone']})" if z.get("in_second_zone") else "")


def _falls_due(con, p: dict) -> str:
    from .clocks import say_day
    if p.get("kind") == "window" and p.get("starts_on") and p.get("ends_on"):
        a, b = (say_day(dt.date.fromisoformat(p[k])) for k in ("starts_on", "ends_on"))
        return f"a window, {a} to {b}"
    if p.get("kind") == "condition":
        return f"once this happens: {p.get('condition_text')}" + (f" (expected {_when(con, p['due_date'], p.get('due_time'))})"
                                                                  if p.get("due_date") else "")
    if p.get("due_date"):
        return _when(con, p["due_date"], p.get("due_time"))
    return p.get("due_text") or "no plain day"


def _item(group: str, kind: str, ident: str, fp, lines: list, since: str = None, by: str = None, yes=None, stale=None) -> dict:
    return {"group": group, "kind": kind, "id": ident, "fp": fp, "lines": [l for l in lines if l], "since": since, "by": by,
            "yes": yes, "stale": stale}


def _proposals(con) -> list:
    out = []
    for p in con.execute("SELECT * FROM proposals WHERE status = 'pending' AND " + not_hidden("proposal_id") + " ORDER BY proposed_at, rowid"):
        d = json.loads(p["payload_json"])
        fp, since, by = payload_sha(p["payload_json"]), p["proposed_at"], p["proposed_by"]
        if p["kind"] == "change":
            kind = d.get("kind")
            table, key = ROWS.get(kind, (None, None))
            row = con.execute(f"SELECT * FROM {table} WHERE {key} = ?", (d.get("row_id"),)).fetchone() if table else None
            if row is None:
                out.append(_item("changes", "proposal", p["proposal_id"], fp, ["A change to something no longer in the record.",
                                 f"Why: {d.get('why')}"], since, by, stale="what it changes isn't in the record now: it can only be rejected"))
                continue
            stale = (None if row["version"] == d.get("from_version") else
                     "it was proposed against an earlier version, which has changed since: it can only be rejected")
            ch = d.get("changes") or {}
            if kind == "contradiction" and set(ch) == {"side"}:
                lines = [f"Sort the contradiction {_q(row['title'])} as {SIDE_WORDS.get(ch['side'], ch['side'])}.",
                         f"What doesn't agree: {row['evidence']}", f"Why it matters: {row['why']}",
                         f"Why this side: {d.get('why')}", f"Rests on: {_rests(con, d.get('sources'))}"]
                out.append(_item("sides", "proposal", p["proposal_id"], fp, lines, since, by, "it's sorted that way", stale))
                continue
            if kind == "clock":
                what = f"the clock {_q(shown_label(con, row['label']))}" + (f", which falls due {_falls_due(con, dict(row))}" if row["due_date"] or row["kind"] else "")
            elif kind == "letter":
                what = f"the {row['channel'] or 'letter'} of {row['date_text']} ({row['parties']})"
            else:
                what = f"the contradiction {_q(row['title'])}"
            names = FIELD_WORDS.get(kind, {})
            lines = [f"Change {what}"]
            for f, v in ch.items():
                was = row[f] if f in row.keys() else None
                say = SIDE_WORDS.get(v, v) if f == "side" else v
                lines.append(f"{names.get(f, f)}: {_q(was) if was else '(nothing)'} becomes {_q(say) if say else '(nothing)'}")
            lines += [f"Why: {d.get('why')}", f"Rests on: {_rests(con, d.get('sources'))}"]
            out.append(_item("changes", "proposal", p["proposal_id"], fp, lines, since, by, "the change goes into the record (the old words are kept)", stale))
        elif p["kind"] == "clock":
            lines = [f"A new clock: {_q(shown_label(con, d.get('label')))}, falling due {_falls_due(con, d)}.",
                     f"As written: {d['due_text']}" if d.get("due_text") else None, f"Counted: {d['rule']}" if d.get("rule") else None,
                     f"Whose move: {d['owner']}" if d.get("owner") else None, f"Rests on: {_rests(con, d.get('sources'))}"]
            out.append(_item("new clocks", "proposal", p["proposal_id"], fp, lines, since, by, "it goes onto the live clocks"))
        elif p["kind"] == "fact":
            lines = [f"A new fact ({d.get('tier') or 'record'}): {d.get('date_text') or 'no date'}: {d.get('title')}", d.get("body"),
                     f"Rests on: {_rests(con, d.get('sources'))}"]
            out.append(_item("new facts", "proposal", p["proposal_id"], fp, lines, since, by, "it goes into the record as a fact"))
        elif p["kind"] == "letter":
            lines = [f"A new letter: the {d.get('channel')} of {d.get('date')} ({d.get('parties')}), {d.get('status')}.",
                     f"What it says: {d.get('content')}", f"Rests on: {_rests(con, d.get('sources'))}"]
            out.append(_item("new letters", "proposal", p["proposal_id"], fp, lines, since, by, "it goes onto the register of letters"))
        elif p["kind"] == "contradiction":
            lines = [f"A new contradiction: {d.get('title')}", f"What doesn't agree: {d.get('evidence')}", f"Why it matters: {d.get('why')}",
                     f"Rests on: {_rests(con, d.get('sources'))}"]
            out.append(_item("new contradictions", "proposal", p["proposal_id"], fp, lines, since, by, "it goes into the record"))
        else:
            out.append(_item("changes", "proposal", p["proposal_id"], fp, [f"A proposal of a kind this Arepo can't show ({p['kind']})."],
                             since, by, stale="this Arepo can't tick it in: it can only be rejected"))
    return out


def _fronts_titles(con, row_id: str) -> str:
    rows = con.execute("SELECT f.title FROM lane_links_now l JOIN fronts f ON f.front_id = l.target_id WHERE l.from_id = ? AND " + not_hidden("f.front_id") + " "
                       "ORDER BY f.front_id", (row_id,)).fetchall()
    return "; ".join(r[0] for r in rows)


def _lanes(con) -> list:
    out = []
    for r in con.execute("SELECT * FROM decisions WHERE status = 'open' AND " + not_hidden("decision_id") + " ORDER BY changed_at, decision_id"):
        on = _fronts_titles(con, r["decision_id"])
        out.append(_item("questions", "decision", r["decision_id"], r["version"],
                         [f"{r['question']}", f"It holds up: {r['blocks']}" if r["blocks"] else None,
                          f"First asked: {r['asked_on']}" if r["asked_on"] else None, f"On: {on}" if on else None],
                         r["changed_at"], r["changed_by"]))
    for r in con.execute("SELECT * FROM rulings WHERE status = 'waiting on Andy' AND " + not_hidden("ruling_id") + " ORDER BY changed_at, ruling_id"):
        made = ", ".join(x for x in (r["ruled_on"], r["source"]) if x)
        out.append(_item("rulings", "ruling", r["ruling_id"], r["version"],
                         [f"{_q(r['title'])}: {r['words']}", f"Made: {made}" if made else None],
                         r["changed_at"], r["changed_by"], "it goes in force as your ruling"))
    for r in con.execute(
            "SELECT p.stamp, p.page_num, d.file_name, r.review_id, r.mark_read_primary, r.mark_read_independent, r.mark_status "
            "FROM page_reviews r JOIN pages p USING(page_id) JOIN documents d ON d.doc_id = p.doc_id "
            "WHERE r.intake_doc IS NOT NULL AND r.contested_flag = 'yes' "
            "AND (r.mark_status = 'awaiting a second read' OR r.mark_status LIKE 'UNRESOLVED%') "
            "AND r.review_id = (SELECT max(x.review_id) FROM page_reviews x WHERE x.page_id = r.page_id AND x.intake_doc IS NOT NULL) "
            "AND " + not_hidden("p.stamp") + " ORDER BY p.stamp"):
        where = f"page {r['page_num']} of {r['file_name']}"
        lines = ([f"A mark on {where}, first read as {_q(r['mark_read_primary'])}: it needs your own reading, from its close-up."]
                 if r["mark_status"].startswith("awaiting") else
                 [f"A mark on {where} was read two ways, {_q(r['mark_read_primary'])} and {_q(r['mark_read_independent'])}: "
                  "which stands is your call, after comparing it with another instance of the same mark."])
        out.append(_item("marks", "mark", r["stamp"], r["review_id"], lines))
    from .handovers import NOT_HANDOVER_SQL          # R143: a hand-over waits for a lane, not for the person
    for r in con.execute("SELECT * FROM open_items WHERE status = 'open' AND " + NOT_HANDOVER_SQL + " AND " + not_hidden("item_id") + " ORDER BY raised_at, item_id"):
        out.append(_item("open items", "open item", r["item_id"], None,
                         [f"{r['text']}" + (f" ({r['area']})" if r["area"] else "")], r["raised_at"], r["raised_by"]))
    from .labels import label_of
    for r in con.execute("SELECT * FROM evidence_wanted WHERE state NOT IN ('held', 'not sorted') AND settled_by IS NOT NULL "
                         "AND " + not_hidden("item_id") + " ORDER BY changed_at, item_id"):
        out.append(_item("evidence settled", "evidence", r["item_id"], r["version"],
                         [_q(r["title"]), r["body"], f"Settled by: {plain(con, r['settled_by'])}"],
                         r["changed_at"], r["changed_by"], "it's marked held"))
    for r in con.execute("SELECT * FROM evidence_wanted WHERE state = 'not sorted' AND " + not_hidden("item_id") + " ORDER BY place, item_id"):
        label = label_of(con, r["item_id"])
        out.append(_item("evidence unsorted", "evidence", r["item_id"], r["version"],
                         [_q(r["title"]), r["body"],
                          f"The old record said: {label}" if label else "The old record gave no state for it.",
                          f"Coming from: {r['coming_from']}" if r["coming_from"] else None,
                          f"Settled by: {plain(con, r['settled_by'])}" if r["settled_by"] else None],
                         r["changed_at"], r["changed_by"]))
    return out


def waiting_on_you(con: sqlite3.Connection) -> dict:
    """Everything waiting on the person, numbered once across the whole list, in group order."""
    items = _proposals(con) + _lanes(con)
    order = {g: i for i, (g, _, _) in enumerate(GROUPS)}
    items.sort(key=lambda x: order[x["group"]])          # stable: each group keeps its oldest-first order
    for n, it in enumerate(items, start=1):
        it["n"] = n
    groups = []
    for g, title, answer in GROUPS:
        ns = [it["n"] for it in items if it["group"] == g]
        if ns:
            groups.append({"group": g, "title": title, "answer": answer, "count": len(ns), "first": ns[0], "last": ns[-1]})
    carried = con.execute("SELECT count(*) FROM facts WHERE status = 'imported' AND " + not_hidden("fact_id")).fetchone()[0]
    return {"count": len(items), "groups": groups, "items": items, "facts_not_reticked": carried,
            "what_this_is": ("Everything waiting on the person, in plain words, numbered once. Yes or no answers a proposal (it's "
                             "ticked in or rejected), a ruling waiting on his word (yes puts it in force) and evidence that names "
                             "what settles it (yes marks it held); questions, marks, open items and unsorted evidence need his "
                             "words. Computed from the record now: the numbers move as things are decided, so answers by number "
                             "go against a list written to a file (report_to_file), never against this one.")}


def _range(g) -> str:
    return f"{g['first']}" if g["first"] == g["last"] else f"{g['first']} to {g['last']}"


def render(con: sqlite3.Connection, w: dict, title: str, written_at: str) -> str:
    """The list as a page to read: plain words, numbered, no record numbers."""
    L = [f"# {title}", "", f"Written {written_at}, from the record as it stood then. {w['count']} things wait on you."]
    if w["groups"]:
        L += ["", "Answer by number, in a line, whenever you choose: \"yes to 1 to 40, no to 41\". A yes or no counts only for "
                  "the things marked yes or no; the rest need your words.", ""]
        L += [f"- {g['title']}: {g['count']} ({_range(g)}), answered {g['answer']}" for g in w["groups"]]
    by_group = {}
    for it in w["items"]:
        by_group.setdefault(it["group"], []).append(it)
    for g in w["groups"]:
        L += ["", f"## {g['title']} ({_range(g)})", ""]
        for it in by_group[g["group"]]:
            first, *rest = "\n".join(it["lines"]).split("\n")       # an item's own words may run to several lines
            tail = ", ".join(x for x in (it.get("by"), _short_day(it["since"]) if it.get("since") else None) if x)
            L.append(f"{it['n']}. {first}" + (f" ({tail})" if tail else ""))
            L += [f"    {x}".rstrip() for x in rest]
            if it.get("stale"):
                L.append(f"    Out of date: {it['stale']}.")
            elif it.get("yes"):
                L.append(f"    Yes: {it['yes']}.")
            L.append("")
    if w["facts_not_reticked"]:
        L += ["", f"Not listed: {w['facts_not_reticked']} facts carried over from the old record, not re-ticked yet."]
    return "\n".join(L).rstrip() + "\n"
