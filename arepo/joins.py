"""The joins (schema 8): rulings, decisions owed, what depends on what, and the brief that puts each front together with
its dates, steps, rulings, decisions and papers, then checks the order things are planned in.

Rulings and decisions owed are lanes on the workbench like fronts: thinking, never facts, changed only by adding a version,
every version kept. A dependency (X waits on Y, X follows Y) is kept as made; one that no longer holds is ended, not deleted.
The brief computes; it never stores anything."""
from __future__ import annotations

import datetime as dt
import sqlite3

from . import lanes, sight
from .db import ArepoError, audit, begin_write, next_id, now
from .hidden import not_hidden
from .clocks import shown_label

RULING_STATUSES = ("in force", "superseded", "waiting on Andy")
DECISION_STATUSES = ("open", "answered", "dropped")
DEPENDS = ("waits on", "follows")
RULING_LOOKS = "Rulings look like RU2; list_rulings lists them."
DECISION_LOOKS = "Decisions owed look like Q3; list_decisions lists them."
NOT_A_FACT = "On the workbench: thinking, not a fact and not evidence. Never cite it as a source."


def _clean(s):
    return " ".join(s.split()) if isinstance(s, str) and s.strip() else None


def _front_links(con, row_id: str, fronts, who: str) -> list:
    from .notes import what_is
    out = []
    for f in [f.strip() for f in fronts or [] if f and f.strip()]:
        if what_is(con, f) != "front":
            raise ArepoError(f"{f} isn't a front. Fronts look like FR2.")
        out.append(f)
    added = lanes.link(con, row_id, out, who)
    if added:
        audit(con, who, "lane-link", row_id, {"targets": added})
    return added


def _index(con, kind: str, rid: str, title: str, text: str) -> None:
    lanes.index(con, kind, rid, title, text)


# ------------------------------------------------------------------------------------------------------------- rulings
def _ruling_command(title, words, status, ruled_on, source, fronts, came_from) -> str:
    q = sight.quoted
    return (f"arepo ruling-add --title {q(title)} --words {q(words)}" + (f" --status {q(status)}" if status != "in force" else "")
            + (f" --ruled-on {q(ruled_on)}" if _clean(ruled_on) else "") + (f" --source {q(source)}" if _clean(source) else "")
            + "".join(f" --front {f.strip()}" for f in fronts or [] if f and f.strip())
            + (f" --came-from {q(came_from)}" if _clean(came_from) else "") + " --who \"Andy\"")


def add_ruling(con: sqlite3.Connection, *, title: str, words: str, who: str, status: str = "in force", ruled_on=None,
               source=None, fronts=None, came_from=None, ticked: bool = False, commit: bool = True) -> dict:
    """A ruling: one of Andy's standing decisions about how the case is run, with its status. Only 'waiting on Andy' (proposed,
    not yet his word) is filed without his yes (ticked): a ruling in force, or one that was, records his decision."""
    title, words, who = _clean(title), (words or "").strip(), _clean(who)
    if not (title and words and who):
        raise ArepoError("A ruling needs a title, its words and who is filing it.")
    if status not in RULING_STATUSES:
        raise ArepoError(f"A ruling's status is one of: {', '.join(RULING_STATUSES)}.")
    if status != "waiting on Andy" and not ticked:
        sight.not_his_yet(f"Filing a ruling as '{status}' records his standing decision (file it as 'waiting on Andy' to propose it)",
                          f"the ruling '{title}'", _ruling_command(title, words, status, ruled_on, source, fronts, came_from))
    begin_write(con)
    try:
        rid = next_id(con, "rulings", "ruling_id", "RU")
        lanes.insert(con, lanes.RULING, rid, {"title": title, "words": words, "ruled_on": _clean(ruled_on), "source": _clean(source),
                                             "status": status, "superseded_by": None, "came_from": _clean(came_from)},
                     who=who, why="filed")
        hung = _front_links(con, rid, fronts, who)
        _index(con, "ruling", rid, title, words)
        if commit:
            con.commit()
    except Exception:
        if commit:
            con.rollback()
        raise
    then = (f" It's proposed, not his word yet: once he says yes to its words, run `arepo ruling-edit {rid} --status \"in force\" "
            f"--who \"Andy\" --why \"his yes in chat\"`; the record guard asks him before it runs." if status == "waiting on Andy" else "")
    return {"ruling_id": rid, "status": status, "fronts": hung,
            "message": f"Filed {rid} ({status}).{then} {NOT_A_FACT} Tell the person in one line."}


def update_ruling(con: sqlite3.Connection, ruling_id: str, *, who: str, why: str, title=None, words=None, ruled_on=None, source=None,
                  status=None, superseded_by=None, add_fronts=None, ticked: bool = False, commit: bool = True) -> dict:
    who, why = lanes.who_why(who, why, "changing the ruling")
    if status is not None and status not in RULING_STATUSES:
        raise ArepoError(f"A ruling's status is one of: {', '.join(RULING_STATUSES)}.")
    begin_write(con)
    try:
        old = lanes.must_get(con, lanes.RULING, ruling_id, RULING_LOOKS)
        if superseded_by:
            lanes.must_get(con, lanes.RULING, superseded_by, RULING_LOOKS)
            status = status or "superseded"
        if status == "superseded" and old["status"] != "superseded" and not ticked:
            sight.refuse("Marking it superseded", ruling_id, f"arepo ruling-edit {ruling_id} --status superseded"
                         + (f" --superseded-by {superseded_by.strip()}" if (superseded_by or "").strip() else "")
                         + f" --who \"Andy\" --why {sight.quoted(why)}")
        if not ticked:
            q = sight.quoted
            said = {k: v for k, v in (("words", (words or "").strip() or None), ("ruled_on", _clean(ruled_on)), ("source", _clean(source)))
                    if v is not None and v != old[k]}
            flags = "".join(f" --{k.replace('_', '-')} {q(v)}" for k, v in said.items())
            if status == "in force" and old["status"] != "in force":
                sight.not_his_yet(f"Putting {ruling_id} in force records his standing decision", ruling_id,
                                  f"arepo ruling-edit {ruling_id} --status \"in force\"{flags} --who \"Andy\" --why {q(why)}")
            if old["status"] == "in force" and status == "waiting on Andy":
                sight.refuse("Taking it out of force", ruling_id,
                             f"arepo ruling-edit {ruling_id} --status \"waiting on Andy\" --who \"Andy\" --why {q(why)}",
                             f"takes {ruling_id} out of force")
            if said and old["status"] != "waiting on Andy":
                sight.not_his_yet(f"Changing what {ruling_id} says, or when or where it was made, changes his standing decision",
                                  ruling_id, f"arepo ruling-edit {ruling_id}{flags} --who \"Andy\" --why {q(why)}")
        v = lanes.update(con, lanes.RULING, ruling_id, {"title": _clean(title), "words": (words or "").strip() or None,
                                                        "ruled_on": _clean(ruled_on), "source": _clean(source), "status": status,
                                                        "superseded_by": _clean(superseded_by)}, who=who, why=why)
        hung = _front_links(con, ruling_id, add_fronts, who)
        r = lanes.get(con, lanes.RULING, ruling_id)
        _index(con, "ruling", ruling_id, r["title"], r["words"])
        if commit:
            con.commit()
    except Exception:
        if commit:
            con.rollback()
        raise
    if v is None and not hung:
        return {"ruling_id": ruling_id, "message": "Nothing changed."}
    return {"ruling_id": ruling_id, "version": v or r["version"], "status": r["status"], "fronts_added": hung,
            "message": f"{ruling_id} is now at version {r['version']} ({r['status']}). Every earlier version is kept."}


def open_ruling(con: sqlite3.Connection, ruling_id: str, history: bool = False) -> dict:
    r = lanes.must_get(con, lanes.RULING, ruling_id, RULING_LOOKS)
    return {**{k: r[k] for k in r.keys()}, "fronts": _fronts_of(con, ruling_id), "what_this_is": NOT_A_FACT,
            "versions": lanes.versions(con, lanes.RULING, ruling_id, history)}


def list_rulings(con: sqlite3.Connection, status: str = None) -> dict:
    if status is not None and status not in RULING_STATUSES:
        raise ArepoError(f"A ruling's status is one of: {', '.join(RULING_STATUSES)}.")
    rows = con.execute("SELECT ruling_id, title, status, ruled_on, superseded_by, changed_at FROM rulings WHERE " + not_hidden("ruling_id")
                       + (" AND status = ?" if status else "") + " ORDER BY CAST(substr(ruling_id, 3) AS INTEGER)",
                       (status,) if status else ()).fetchall()
    items = [{**dict(r), "fronts": _fronts_of(con, r["ruling_id"])} for r in rows]
    counts = {s: sum(1 for r in items if r["status"] == s) for s in RULING_STATUSES}
    return {"count": len(items), "by_status": counts, "items": items, "what_this_is": "The rulings register. " + NOT_A_FACT}


def add_rulings(con: sqlite3.Connection, *, rulings, who: str) -> dict:
    """Several rulings in one go, each filed as 'waiting on Andy' (proposed, not yet his word): all of them or none."""
    from .proposals import BATCH
    if not isinstance(rulings, list) or not rulings:
        raise ArepoError("Give the rulings as a list, each with its title and words. Nothing was filed.")
    if len(rulings) > BATCH:
        raise ArepoError(f"{len(rulings)} at once is more than {BATCH}: send them in parts. Nothing was filed.")
    made = []
    begin_write(con)
    try:
        for i, r in enumerate(rulings, start=1):
            if not isinstance(r, dict):
                raise ArepoError(f"Ruling {i} isn't a title with its words. None of the {len(rulings)} was filed.")
            try:
                made.append(add_ruling(con, title=r.get("title"), words=r.get("words"), who=who, status="waiting on Andy",
                                       ruled_on=r.get("ruled_on"), source=r.get("source"), fronts=r.get("fronts"),
                                       came_from=r.get("came_from"), commit=False))
            except ArepoError as e:
                raise ArepoError(f"Ruling {i} ({_clean(r.get('title')) or 'no title'}): {e} None of the {len(rulings)} was filed.") from None
        con.commit()
    except Exception:
        if con.in_transaction:
            con.rollback()
        raise
    ids = [m["ruling_id"] for m in made]
    return {"count": len(made), "rulings": ids,
            "message": f"Filed {len(made)} rulings, each waiting on Andy: proposed, not yet his word. Once he says yes to each one's "
                       f"words, `arepo ruling-edit ID --status \"in force\" --who \"Andy\" --why \"his yes in chat\"` puts it in "
                       f"force (the record guard asks him). {NOT_A_FACT}"}


# ---------------------------------------------------------------------------------------------------- decisions owed
def add_decision(con: sqlite3.Connection, *, question: str, who: str, blocks=None, asked_on=None, fronts=None, came_from=None) -> dict:
    """A decision waiting on Andy: the question, and what waits on his answer."""
    question, who = (question or "").strip(), _clean(who)
    if not (question and who):
        raise ArepoError("A decision owed needs the question and who is filing it.")
    begin_write(con)
    try:
        qid = next_id(con, "decisions", "decision_id", "Q")
        lanes.insert(con, lanes.DECISION, qid, {"question": question, "blocks": _clean(blocks), "status": "open", "answer": None,
                                                "asked_on": _clean(asked_on), "came_from": _clean(came_from)}, who=who, why="filed")
        hung = _front_links(con, qid, fronts, who)
        _index(con, "decision", qid, question[:120], question + "\n" + (blocks or ""))
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {"decision_id": qid, "fronts": hung, "message": f"Filed {qid}, waiting on Andy. {NOT_A_FACT} Tell the person in one line."}


def update_decision(con: sqlite3.Connection, decision_id: str, *, who: str, why: str, question=None, blocks=None, status=None,
                    answer=None, asked_on=None, add_fronts=None, ticked: bool = False) -> dict:
    who, why = lanes.who_why(who, why, "changing the decision owed")
    if status is not None and status not in DECISION_STATUSES:
        raise ArepoError(f"A decision owed's status is one of: {', '.join(DECISION_STATUSES)}.")
    if answer and status is None:
        status = "answered"
    if status == "answered" and not (answer or "").strip():
        r0 = lanes.get(con, lanes.DECISION, decision_id)
        if not (r0 and r0["answer"]):
            raise ArepoError("An answered decision carries Andy's answer, in his words.")
    begin_write(con)
    try:
        old = lanes.must_get(con, lanes.DECISION, decision_id, DECISION_LOOKS)
        if status == "dropped" and old["status"] != "dropped" and not ticked:
            sight.refuse("Dropping it", decision_id, f"arepo decision-edit {decision_id} --status dropped --who \"Andy\" --why {sight.quoted(why)}")
        said = (answer or "").strip() or None
        if not ticked and ((said is not None and said != old["answer"]) or (status == "answered" and old["status"] != "answered")):
            sight.not_his_yet(f"Recording an answer to {decision_id} records his answer", decision_id,
                              f"arepo decision-edit {decision_id} --answer {sight.quoted(said or old['answer'] or '')} --who \"Andy\" "
                              f"--why {sight.quoted(why)}")
        v = lanes.update(con, lanes.DECISION, decision_id, {"question": (question or "").strip() or None, "blocks": _clean(blocks),
                                                            "status": status, "answer": (answer or "").strip() or None,
                                                            "asked_on": _clean(asked_on)}, who=who, why=why)
        hung = _front_links(con, decision_id, add_fronts, who)
        r = lanes.get(con, lanes.DECISION, decision_id)
        _index(con, "decision", decision_id, r["question"][:120], r["question"] + "\n" + (r["blocks"] or ""))
        con.commit()
    except Exception:
        con.rollback()
        raise
    if v is None and not hung:
        return {"decision_id": decision_id, "message": "Nothing changed."}
    return {"decision_id": decision_id, "version": r["version"], "status": r["status"], "fronts_added": hung,
            "message": f"{decision_id} is now at version {r['version']} ({r['status']}). Every earlier version is kept."}


def open_decision(con: sqlite3.Connection, decision_id: str, history: bool = False) -> dict:
    r = lanes.must_get(con, lanes.DECISION, decision_id, DECISION_LOOKS)
    return {**{k: r[k] for k in r.keys()}, "fronts": _fronts_of(con, decision_id), "what_this_is": NOT_A_FACT,
            "versions": lanes.versions(con, lanes.DECISION, decision_id, history)}


def list_decisions(con: sqlite3.Connection, status: str = "open") -> dict:
    if status not in DECISION_STATUSES + ("all",):
        raise ArepoError(f"Status is one of: {', '.join(DECISION_STATUSES)}, or all.")
    rows = con.execute("SELECT decision_id, question, blocks, status, answer, asked_on, changed_at FROM decisions WHERE " + not_hidden("decision_id")
                       + ("" if status == "all" else " AND status = ?") + " ORDER BY CAST(substr(decision_id, 2) AS INTEGER)",
                       () if status == "all" else (status,)).fetchall()
    items = [{**dict(r), "fronts": _fronts_of(con, r["decision_id"])} for r in rows]
    return {"count": len(items), "status": status, "items": items, "what_this_is": "Decisions waiting on Andy. " + NOT_A_FACT}


def _fronts_of(con, row_id: str) -> list:
    return [r[0] for r in con.execute("SELECT l.target_id FROM lane_links_now l JOIN fronts f ON f.front_id = l.target_id "
                                      "WHERE l.from_id = ? AND " + not_hidden("l.target_id") + " ORDER BY l.target_id", (row_id,))]


# ------------------------------------------------------------------------------------------------------- dependencies
def add_dependency(con: sqlite3.Connection, *, from_id: str, kind: str, on_id: str, who: str, why: str, commit: bool = True,
                   loops: bool = True) -> dict:
    """X waits on Y (X can't happen until Y has) or X follows Y (X is planned to come after Y). Either can be a clock, a
    decision owed, a ruling, a note, a draft, a front or an open item."""
    from .notes import described, what_is
    a, b, who, why = (from_id or "").strip(), (on_id or "").strip(), _clean(who), _clean(why)
    if kind not in DEPENDS:
        raise ArepoError(f"How it depends is '{DEPENDS[0]}' or '{DEPENDS[1]}'.")
    if not (who and why):
        raise ArepoError("Say who is recording it and why it depends.")
    if a == b:
        raise ArepoError("A thing can't depend on itself.")
    for i in (a, b):
        if what_is(con, i) is None:
            raise ArepoError(f"{i} isn't in this record or workbench.")
    begin_write(con)
    try:
        row = con.execute("SELECT * FROM depends WHERE from_id = ? AND kind = ? AND on_id = ?", (a, kind, b)).fetchone()
        if row and row["ended_at"] is None:
            if commit:
                con.rollback()
            return {"from": a, "kind": kind, "on": b, "already": True, "message": f"Already recorded: {a} {kind} {b}."}
        if row:
            raise ArepoError(f"{a} {kind} {b} was recorded and later ended ({row['ended_why']}). Record it the other way, or "
                             "note why it holds again on the thing itself.")
        con.execute("INSERT INTO depends(from_id, kind, on_id, why, added_at, added_by) VALUES (?,?,?,?,?,?)", (a, kind, b, why, now(), who))
        audit(con, who, "depends-add", a, {"kind": kind, "on": b, "why": why})
        if commit:
            con.commit()
    except Exception:
        if commit:
            con.rollback()
        raise
    loop = _cycle(con, a) if loops else None
    return {"from": a, "kind": kind, "on": b,
            "message": f"Recorded: {a} ({described(what_is(con, a))}) {kind} {b} ({described(what_is(con, b))})."
                       + (f" Note: this closes a loop ({' → '.join(loop)}); nothing in it can come first." if loop else "")}


def add_dependencies(con: sqlite3.Connection, *, links, who: str) -> dict:
    """Several dependencies in one go (each from_id, kind, on_id and why): all of them or none. One already recorded is left
    as it is and counted apart."""
    from .proposals import BATCH
    if not isinstance(links, list) or not links:
        raise ArepoError("Give the dependencies as a list, each with from_id, kind, on_id and why. Nothing was recorded.")
    if len(links) > BATCH:
        raise ArepoError(f"{len(links)} at once is more than {BATCH}: send them in parts. Nothing was recorded.")
    made, already = [], []
    begin_write(con)
    try:
        for i, d in enumerate(links, start=1):
            if not isinstance(d, dict):
                raise ArepoError(f"Dependency {i} isn't a from_id, kind, on_id and why. None of the {len(links)} was recorded.")
            try:
                res = add_dependency(con, from_id=d.get("from_id"), kind=d.get("kind"), on_id=d.get("on_id"), who=who,
                                     why=d.get("why"), commit=False, loops=False)
            except ArepoError as e:
                raise ArepoError(f"Dependency {i} ({d.get('from_id')} {d.get('kind')} {d.get('on_id')}): {e} "
                                 f"None of the {len(links)} was recorded.") from None
            (already if res.get("already") else made).append(f"{res['from']} {res['kind']} {res['on']}")
        con.commit()
    except Exception:
        if con.in_transaction:
            con.rollback()
        raise
    loops = sorted({" → ".join(l) for a in {m.split(" ")[0] for m in made} for l in [_cycle(con, a)] if l})
    return {"count": len(made), "recorded": made, "already": already,
            "message": f"Recorded {len(made)} dependencies" + (f"; {len(already)} were already there" if already else "") + "."
                       + (f" Note: these close a loop ({'; '.join(loops)}); nothing in a loop can come first." if loops else "")}


def end_dependency(con: sqlite3.Connection, *, from_id: str, kind: str, on_id: str, who: str, why: str) -> dict:
    who, why = _clean(who), _clean(why)
    if not (who and why):
        raise ArepoError("Say who is ending it and why it no longer holds.")
    begin_write(con)
    try:
        n = con.execute("UPDATE depends SET ended_at = ?, ended_by = ?, ended_why = ? WHERE from_id = ? AND kind = ? AND on_id = ? "
                        "AND ended_at IS NULL", (now(), who, why, from_id, kind, on_id)).rowcount
        if not n:
            raise ArepoError(f"There's no live '{from_id} {kind} {on_id}' to end.")
        audit(con, who, "depends-end", from_id, {"kind": kind, "on": on_id, "why": why})
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {"message": f"Ended: {from_id} {kind} {on_id}. It's kept, marked as no longer holding."}


def dependencies(con: sqlite3.Connection, item_id: str = None) -> dict:
    sql = "SELECT * FROM depends WHERE ended_at IS NULL AND " + not_hidden("from_id") + " AND " + not_hidden("on_id")
    args = ()
    if item_id:
        sql += " AND (from_id = ? OR on_id = ?)"
        args = (item_id, item_id)
    rows = [dict(r) for r in con.execute(sql + " ORDER BY added_at", args)]
    return {"count": len(rows), "items": rows}


def _edges(con) -> dict:
    out = {}
    for r in con.execute("SELECT from_id, kind, on_id FROM depends WHERE ended_at IS NULL AND " + not_hidden("from_id") + " AND " + not_hidden("on_id")):
        out.setdefault(r["from_id"], []).append((r["kind"], r["on_id"]))
    return out


def _cycle(con, start: str):
    edges = _edges(con)
    path, seen = [], set()

    def walk(n):
        if n in path:
            return path[path.index(n):] + [n]
        if n in seen:
            return None
        seen.add(n)
        path.append(n)
        for _, m in edges.get(n, []):
            c = walk(m)
            if c:
                return c
        path.pop()
        return None
    return walk(start)


# --------------------------------------------------------------------------------------------- dates and the order check
def _span(con, item_id: str):
    """(earliest, latest) moment an item can happen at, or None if it has no date: a clock's day (at its time, when it has
    one; otherwise any time that day), a window's first day to its last. A condition, a note or a decision has no date of
    its own, and a clock that's no longer live (met, moved, vacated) is left out, so an old date can't raise a false
    alarm (the outside review's C22)."""
    from .clocks import LIVE
    r = con.execute(f"SELECT due_date, due_time, kind, starts_on, ends_on, ({LIVE}) AS live FROM clocks WHERE clock_id = ?",
                    (item_id,)).fetchone()
    if not r or not r["due_date"] or not r["live"]:
        return None
    if r["kind"] == "window" and r["starts_on"] and r["ends_on"]:
        return (dt.datetime.combine(dt.date.fromisoformat(r["starts_on"]), dt.time.min),
                dt.datetime.combine(dt.date.fromisoformat(r["ends_on"]), dt.time.max))
    d = dt.date.fromisoformat(r["due_date"])
    if r["due_time"]:
        at = dt.datetime.combine(d, dt.time.fromisoformat(r["due_time"]))
        return at, at
    return dt.datetime.combine(d, dt.time.min), dt.datetime.combine(d, dt.time.max)


def order_check(con: sqlite3.Connection) -> dict:
    """Wherever something is planned after something that comes later on the calendar. For every dated item, follow what it
    waits on and follows, through any number of undated steps, to every dated item behind it; if this one can only fall
    before that one, it says so ('falls before'); if their dates overlap, it says it may ('may fall before'). Loops are named."""
    from .clocks import say_day
    edges = _edges(con)
    found, loops, loop_sets = [], [], set()
    for start in sorted(edges):
        mine = _span(con, start)                       # loops are looked for from every item, dated or not (B27)
        stack, seen = [(start, [start])], set()
        while stack:
            node, path = stack.pop()
            for kind, nxt in edges.get(node, []):
                p = path + [f"{kind} {nxt}"]
                if nxt == start or nxt in path:
                    members = frozenset([start] + [x.rsplit(" ", 1)[-1] for x in p[1:]])
                    if members not in loop_sets:
                        loop_sets.add(members)
                        loops.append(" ".join(p))
                    continue
                if nxt in seen:
                    continue
                seen.add(nxt)
                theirs = _span(con, nxt) if mine else None
                if theirs:
                    if mine[1] < theirs[0]:
                        verdict = "falls before"
                    elif mine[0] < theirs[1]:
                        verdict = "may fall before"
                    else:
                        verdict = None
                    if verdict:
                        found.append({"item": start, "behind": nxt, "verdict": verdict, "chain": " ".join(p),
                                      "says": f"{start} ({_say(mine, say_day)}) {verdict} {nxt} ({_say(theirs, say_day)}), "
                                              f"though the plan has it come after: {' '.join(p)}."})
                stack.append((nxt, p))
    found.sort(key=lambda f: (f["verdict"] != "falls before", f["item"]))
    return {"collisions": found, "loops": loops,
            "what_this_is": ("Computed from the clocks' dates and the dependencies (waits on, follows), now. 'falls before' means "
                             "the dates can't fit the plan; 'may fall before' means the dates overlap. Nothing found means "
                             "nothing found among what's linked: an unlinked step can't be checked.")}


def _say(span, say_day) -> str:
    a, b = span
    day = lambda m: say_day(m.date()) + ("" if m.time() in (dt.time.min, dt.time.max) else m.strftime(", %H:%M"))
    if a.date() == b.date():
        return day(a) if a == b or (a.time() == dt.time.min and b.time() == dt.time.max) else f"{day(a)} to {b.strftime('%H:%M')}"
    return f"{day(a)} to {day(b)}"


# ------------------------------------------------------------------------------------------------------------ the brief
def brief(con: sqlite3.Connection, as_of=None) -> dict:
    """Each active or paused front put together: its aim, its dates in order with whose move, its live next steps, what it
    waits on, decisions owed on it, rulings governing it, its papers and its open contradictions. Then the decisions owed and
    rulings on no front, and the order check. Positions (where each front stands, in words) are in fronts_now."""
    from .clocks import LIVE, case_zones, both_zones, today_in
    today = today_in(con, as_of)
    zones = case_zones(con)
    fronts = []
    for f in con.execute("SELECT * FROM fronts WHERE kind = 'front' AND state IN ('active', 'paused') AND " + not_hidden("front_id") + " ORDER BY place"):
        fid = f["front_id"]
        on = [r[0] for r in con.execute("SELECT target_id FROM lane_links_now WHERE from_id = ? AND " + not_hidden("target_id"), (fid,))]
        clocks = []
        for cid in on:
            c = con.execute(f"SELECT * FROM clocks WHERE clock_id = ? AND {LIVE}", (cid,)).fetchone()
            if not c:
                continue
            item = {"clock_id": cid, "label": shown_label(con, c["label"]), "kind": c["kind"] or "date", "whose_move": c["owner"] or "not written"}
            if c["kind"] == "window" and c["starts_on"]:
                item["when"] = f"from {c['starts_on']} to {c['ends_on']}"
            elif c["due_date"]:
                item["when"] = both_zones(c["due_date"], c["due_time"], zones)["in_first_zone"]
            else:
                item["when"] = c["due_text"]
                if c["condition_text"]:
                    item["waits_for"] = c["condition_text"]
            item["sort"] = c["due_date"] or "9999"
            item["passed"] = bool(c["due_date"]) and (c["ends_on"] or c["due_date"]) < today.isoformat()
            clocks.append(item)
        clocks.sort(key=lambda x: (x.pop("sort"), x["clock_id"]))
        steps = [dict(r) for r in con.execute(
            "SELECT n.note_id, n.title, n.next_move, n.status FROM notes n JOIN note_links_now l ON l.note_id = n.note_id "
            "WHERE l.target_id = ? AND n.kind = 'next step' AND n.status IN ('open','working') AND " + not_hidden("n.note_id") + " ORDER BY n.note_id", (fid,))]
        owed = [dict(r) for r in con.execute(
            "SELECT d.decision_id, d.question, d.blocks FROM decisions d JOIN lane_links_now l ON l.from_id = d.decision_id "
            "WHERE l.target_id = ? AND d.status = 'open' AND " + not_hidden("d.decision_id") + " ORDER BY d.decision_id", (fid,))]
        rulings = [dict(r) for r in con.execute(
            "SELECT r.ruling_id, r.title, r.status FROM rulings r JOIN lane_links_now l ON l.from_id = r.ruling_id "
            "WHERE l.target_id = ? AND r.status != 'superseded' AND " + not_hidden("r.ruling_id") + " ORDER BY r.ruling_id", (fid,))]
        papers = [dict(r) for r in con.execute("SELECT draft_id, title, kind, status FROM drafts WHERE front_id = ? AND " + not_hidden("draft_id") + " ORDER BY draft_id", (fid,))]
        contra = [dict(r) for r in con.execute(
            "SELECT d_id, title, side FROM contradictions WHERE status = 'open' AND d_id IN (%s) ORDER BY d_id"
            % ",".join("?" * len(on)), on)] if on else []
        waits = []
        for subject in [fid] + [c["clock_id"] for c in clocks] + [o["decision_id"] for o in owed]:
            for r in con.execute("SELECT kind, on_id, why FROM depends WHERE from_id = ? AND ended_at IS NULL AND " + not_hidden("on_id"), (subject,)):
                waits.append({"item": subject, "kind": r["kind"], "on": r["on_id"], "why": r["why"]})
        missing = [w for k, w in (("aim", "its aim"), ("win_if", "what would win it"), ("lose_if", "what would lose it")) if not f[k]]
        fronts.append({"front_id": fid, "title": f["title"], "state": f["state"], "aim": f["aim"] or "not written",
                       "version": f["version"], "changed_at": f["changed_at"],
                       "dates": clocks, "next": next((c for c in clocks if not c["passed"]), None),
                       "live_next_steps": steps, "waits_on": waits, "decisions_owed": owed, "rulings": rulings,
                       "papers": papers, "open_contradictions": contra,
                       **({"not_written_yet": missing} if missing else {})})
    loose_q = [dict(r) for r in con.execute("SELECT decision_id, question, blocks FROM decisions WHERE status = 'open' AND " + not_hidden("decision_id") + " AND decision_id NOT IN "
                                            "(SELECT from_id FROM lane_links_now l JOIN fronts f ON f.front_id = l.target_id) ORDER BY decision_id")]
    loose_r = [dict(r) for r in con.execute("SELECT ruling_id, title, status FROM rulings WHERE status != 'superseded' AND " + not_hidden("ruling_id") + " AND ruling_id NOT IN "
                                            "(SELECT from_id FROM lane_links_now l JOIN fronts f ON f.front_id = l.target_id) ORDER BY ruling_id")]
    unhung = [r[0] for r in con.execute(f"SELECT clock_id FROM clocks WHERE {LIVE} AND {not_hidden('clock_id')} AND clock_id NOT IN "
                                        "(SELECT target_id FROM lane_links_now l JOIN fronts f ON f.front_id = l.from_id) ORDER BY clock_id")]
    # Each ruling's own words, once: a ruling governing three fronts is listed on each by name, and its words are here
    # (the outside review's B8: the words are what an answer has to follow).
    named = {r["ruling_id"] for f in fronts for r in f["rulings"]} | {r["ruling_id"] for r in loose_r}
    words = {r[0]: r[1] for r in con.execute(f"SELECT ruling_id, words FROM rulings WHERE ruling_id IN ({', '.join('?' * len(named))})",
                                              sorted(named))} if named else {}
    return {"today": today.isoformat(), "fronts": fronts, "rulings_in_their_own_words": words,
            "decisions_owed_on_no_front": loose_q, "rulings_on_no_front": loose_r,
            "live_clocks_on_no_front": {"count": len(unhung), "items": unhung}, "order": order_check(con),
            "what_this_is": ("The brief: each live front with its dates, steps, rulings, decisions owed and papers, computed from the "
                             "links between them now. What isn't linked to a front can't be shown on it: the lists of things on no "
                             "front say what's missing. Where each front stands, in words, is in fronts_now. Thinking, not facts.")}
