"""Discovery: every request set and response (in both directions) and every deposition, one row each. A working record on the workbench:
every version kept and fingerprinted in the log, never a fact's source. The row points at papers in the record; it is not itself a fact.

The one thing that crosses into the record is a clock, and only as a PROPOSAL: log_discovery_served and propose_discovery_clock write a
proposal and the row's new version together (one transaction, all or nothing), and the clock exists only when Andy ticks it
(arepo accept / answer). Nothing in this package creates, changes or deletes a clock; a test reads the package to prove it.

due_on, rule_text and clock_proposal are written only by the two clock tools. Days are counted here only as calendar days; a rule that
counts court days is the caller's own date and reason (the tool shows no arithmetic it did not do). Andy's tick is the legal check.

There are no command-line verbs that propose (DESIGN section 8, point 5): the plug tools carry the rule that the proof page was opened
this session and the lane's right to propose; a terminal verb would skip both."""
from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
import sys
from typing import Optional

from .. import lanes, search, sight
from ..db import ArepoError, audit, begin_write, next_id
from ..hidden import is_hidden, not_hidden
from ..hidden import owner as case_owner
from ..lanes import CLEAR, DISCOVERY, clean

LANE = DISCOVERY

ROLES = ("request", "response", "deposition")
DIRECTIONS = ("ours to them", "theirs to us")
KINDS = ("interrogatories", "requests for production", "requests for admission", "requests for inspection", "deposition notice", "subpoena", "other")
STATUSES = ("planned", "served", "noticed", "responded", "in dispute", "taken", "transcript held", "done", "cancelled", "withdrawn")
CARD_ONLY = ("done", "cancelled", "withdrawn")            # out of play: only Andy's yes (arepo discovery-edit)
SERVED_CLASS = ("served", "noticed", "responded", "in dispute", "taken", "transcript held")      # each says it was served: it needs the proof
OPEN_FOR_SERVICE = ("planned", "served", "noticed")       # a row in one of these can have its service logged
AWAITING = ("served", "noticed")
WHICH = ("response", "deposition", "met")
EXTRA_KINDS = ("calendar", "court")
LOOKS_LIKE = "Numbers run DV1, DV2 ...; 'arepo discovery' lists them."
NOT_A_FACT = "A working record: kept and checked, not a fact. Nothing in the record may cite it as proof."
CLOCK_WORDS = ("A discovery row's due_on, rule_text and clock_proposal are written only by log_discovery_served and propose_discovery_clock, "
               "which propose the clock for Andy's tick. Nothing was changed.")
ROW_ORDER = "CAST(substr(discovery_id, 3) AS INTEGER)"


DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def _name(d: dt.date) -> str:
    """The day's name in English, whatever the machine's locale."""
    return DAYS[d.weekday()]


def _today() -> dt.date:
    return dt.date.today()


# -------------------------------------------------------------------------------------------------------------- the arithmetic (P8)
def _whole(n, what: str) -> int:
    if isinstance(n, bool) or not isinstance(n, int) or n < 0 or n > 36500:
        raise ArepoError(f"{what} is a whole number of calendar days, 0 to 36500 (not {n!r}). Nothing was proposed.")
    return n


def _day(s, what: str) -> dt.date:
    from ..clocks import check_date
    return dt.date.fromisoformat(check_date(s, what))


def count_due(*args, **kw) -> dict:
    """See _count_due. A sum that runs off the calendar is refused in plain words, not left as a Python error."""
    try:
        out = _count_due(*args, **kw)
        if int(out["due_date"][:4]) > 2999:
            raise OverflowError
        return out
    except OverflowError:
        raise ArepoError("That count runs past the last day Arepo can hold (the year 2999). Check the day it was served and the days counted. Nothing was proposed.") from None


def _count_due(served_on: str, days, extra_days=0, extra_days_kind: str = "calendar", due_date=None, rolled_reason=None) -> dict:
    """The day a response falls due, with the working shown. Only plain calendar days are added here; Arepo has no court-day or
    holiday table. A counted Saturday or Sunday moves to the Monday after it, exactly; any other later day needs rolled_reason in words;
    an earlier day is refused. extra_days_kind 'court' with extra days is not worked out: the caller gives due_date and rolled_reason
    (how it was counted) and that date is taken as given. Returns {counted, due_date, rolled, words}."""
    served = _day(served_on, "The day it was served")
    days, extra = _whole(days, "Days"), _whole(extra_days if extra_days is not None else 0, "Extra days")
    kind = (extra_days_kind or "calendar").strip().lower()
    if kind not in EXTRA_KINDS:
        raise ArepoError(f"extra_days_kind is 'calendar' or 'court', not '{extra_days_kind}'. Nothing was proposed.")
    reason = re.sub(r"\s+", " ", (rolled_reason or "").strip())
    given = _day(due_date, "The due date") if (due_date or "").strip() else None
    if kind == "court" and extra:
        if not given or not reason:
            raise ArepoError(f"{extra} extra days are court days, and this tool counts calendar days only: it does no court-day or holiday "
                             "arithmetic. Give the date you counted (due_date) and say how you counted it (rolled_reason). Nothing was proposed.")
        floor = served + dt.timedelta(days=days)
        if given < floor:
            raise ArepoError(f"{given.isoformat()} is before service on {served_on} plus {days} days ({floor.isoformat()}); court days can't "
                             "make it earlier. Nothing was proposed.")
        return {"counted": None, "due_date": given.isoformat(), "rolled": False,
                "words": (f"counted from service on {served_on}: {days} days + {extra} court days, counted by the caller ({reason}), "
                          f"so due {given.isoformat()} ({_name(given)})")}
    counted = served + dt.timedelta(days=days + extra)
    shown = f"{days} days + {extra} days = {counted.isoformat()} ({_name(counted)})"
    base = f"counted from service on {served_on}: {shown}"
    monday = counted + dt.timedelta(days=7 - counted.weekday()) if counted.weekday() >= 5 else None
    rolled_words = f"{base}; that is a {_name(counted)}, so it moves to Monday {monday.isoformat() if monday else ''}"
    if given is None:
        if monday:
            return {"counted": counted.isoformat(), "due_date": monday.isoformat(), "rolled": True, "words": rolled_words}
        return {"counted": counted.isoformat(), "due_date": counted.isoformat(), "rolled": False, "words": f"{base}; no roll-over"}
    if given == counted and not monday:
        return {"counted": counted.isoformat(), "due_date": given.isoformat(), "rolled": False, "words": f"{base}; no roll-over"}
    if monday and given == monday:
        return {"counted": counted.isoformat(), "due_date": given.isoformat(), "rolled": True, "words": rolled_words}
    if given < counted:
        raise ArepoError(f"Served {served_on} + {shown}, so {given.isoformat()} is earlier than the count. Nothing was proposed.")
    if not reason:
        what = f"a {_name(counted)}, which moves to Monday {monday.isoformat()} and no other day, " if monday else ""
        raise ArepoError(f"Served {served_on} + {shown}: {what}so {given.isoformat()} ({_name(given)}) needs rolled_reason: say in words why "
                         "it is later (a named holiday, say). Nothing was proposed.")
    return {"counted": counted.isoformat(), "due_date": given.isoformat(), "rolled": True,
            "words": f"{base}; moved to {given.isoformat()} ({_name(given)}): {reason}"}


# ------------------------------------------------------------------------------------------------------------------- small checks
def _choice(value, allowed, what: str):
    v = value.strip().lower() if isinstance(value, str) else value
    if v not in allowed:
        raise ArepoError(f"A discovery row's {what} is one of: {', '.join(allowed)}.")
    return v


def _paper(con, doc_id, what: str):
    """A document in the record (not one still in the tray, not one taken out of view)."""
    d = clean(doc_id)
    if not d:
        return None
    row = con.execute("SELECT status FROM documents WHERE doc_id = ?", (d,)).fetchone()
    if not row:
        raise ArepoError(f"{what} {d} isn't a document in this record.")
    if row["status"] != "in record":
        raise ArepoError(f"{what} {d} is still in the intake tray, unread: nothing may rely on it until intake finishes.")
    if is_hidden(con, d):
        raise ArepoError(f"{what} {d} was taken out of view.")
    return d


def _proof_page(con, stamp, what: str = "The proof page"):
    """A page stamp that belongs to a document in the record. Returns the stamp."""
    s = clean(stamp)
    if not s:
        return None
    row = con.execute("SELECT p.doc_id, d.status FROM pages p JOIN documents d ON d.doc_id = p.doc_id WHERE p.stamp = ?", (s,)).fetchone()
    if not row:
        raise ArepoError(f"{what} {s} isn't a page in this record.")
    if row["status"] != "in record":
        raise ArepoError(f"{what} {s} is a page of a paper still in the intake tray, unread: it can't prove anything yet.")
    if is_hidden(con, s) or is_hidden(con, row["doc_id"]):
        raise ArepoError(f"{what} {s} was taken out of view.")
    return s


def _draft(con, draft_id):
    d = clean(draft_id)
    if d and not con.execute("SELECT 1 FROM drafts WHERE draft_id = ?", (d,)).fetchone():
        raise ArepoError(f"{d} isn't a draft in this record (drafts look like DR3).")
    return d


def _request_for(con, reply_to, direction: str):
    """The request a response answers: it exists, is a request, and runs the other way."""
    from ..hidden import refuse_if_hidden
    r = clean(reply_to)
    refuse_if_hidden(con, r)
    req = lanes.get(con, LANE, r) if r else None
    if not req:
        raise ArepoError(f"A response names the request it answers, a discovery row that is there. {LOOKS_LIKE}")
    if req["role"] != "request":
        raise ArepoError(f"{r} is a {req['role']}, not a request: a response answers a request.")
    if req["direction"] == direction:
        raise ArepoError(f"{r} runs '{req['direction']}', so its response runs the other way: the response's direction can't be '{direction}'.")
    return req


def _served_draft(con, draft_id) -> bool:
    return bool(draft_id) and bool(con.execute("SELECT 1 FROM drafts WHERE draft_id = ? AND status = 'served'", (draft_id,)).fetchone())


def _link(con, did: str, links, who: str) -> list:
    """Hang a row on other things (fronts, a docket entry, a clock) and log the links."""
    from ..notes import what_is
    targets = [t.strip() for t in links or [] if t and t.strip()]
    bad = [t for t in targets if what_is(con, t) is None or t == did]
    if bad:
        raise ArepoError(f"Can't link {', '.join(bad)}: not in the record or workbench, or the row itself.")
    added = lanes.link(con, did, targets, who)
    if added:
        audit(con, who, "discovery-link", did, {"targets": added})
    return added


def _finish(con, commit: bool) -> None:
    if commit:
        con.commit()


def _undo(con, commit: bool) -> None:
    if commit:
        con.rollback()


# ------------------------------------------------------------------------------------------------------------- the clock, as it reads
def _proposal(con, pid):
    return con.execute("SELECT * FROM proposals WHERE proposal_id = ?", (pid,)).fetchone() if pid else None


def _live(status) -> bool:
    return (status or "").strip().lower() in ("", "open", "live")


def clock_state(con, row) -> dict:
    """What became of the clock the row proposed, worked out from the proposal and the clocks (never stored, so it can't go stale):
    none / proposed / rejected / ticked (with the clock's id, day and status)."""
    pid = row["clock_proposal"]
    if not pid:
        return {"state": "none"}
    p = _proposal(con, pid)
    if not p:
        return {"state": "missing", "proposal_id": pid}
    if p["status"] == "pending":
        return {"state": "proposed", "proposal_id": pid}
    if p["status"] != "accepted" and p["kind"] != "change":
        return {"state": "rejected", "proposal_id": pid}
    if p["status"] != "accepted":       # a replacement of the clock's day was turned down: the clock it would have changed is still the row's clock
        k = con.execute("SELECT * FROM clocks WHERE clock_id = ?", (json.loads(p["payload_json"]).get("row_id"),)).fetchone()
        return ({"state": "ticked", "clock_id": k["clock_id"], "proposal_id": pid, "due_date": k["due_date"], "clock_status": k["status"]} if k
                else {"state": "rejected", "proposal_id": pid})
    if p["kind"] == "change":
        k = con.execute("SELECT * FROM clocks WHERE clock_id = ?", (json.loads(p["payload_json"]).get("row_id"),)).fetchone()
    else:
        k = con.execute("SELECT * FROM clocks WHERE from_proposal = ?", (pid,)).fetchone()
    if not k:
        return {"state": "missing", "proposal_id": pid}
    return {"state": "ticked", "clock_id": k["clock_id"], "proposal_id": pid, "due_date": k["due_date"], "clock_status": k["status"]}


def after_reject(con, proposal_id: str, who: str) -> None:
    """Called by the tick when a proposal is rejected (inside its transaction). A rejected REPLACEMENT of a ticked clock's day puts the row's
    clock fields (due day, rule words, proposal, proof page, event day) back as they were before it was proposed, so the row shows its live
    clock and its real due day. Nothing else is written, and the clock itself is not touched."""
    p = _proposal(con, proposal_id)
    if not p or p["kind"] != "change":
        return
    m = re.match(r"(DV\d+):", str(json.loads(p["payload_json"]).get("why") or ""))
    if not m or _from_row(p, m.group(1)) != "change":
        return
    did = m.group(1)
    from ..hidden import is_hidden
    row = lanes.get(con, LANE, did)
    if not row or is_hidden(con, did) or row["clock_proposal"] != proposal_id:
        return
    made = con.execute("SELECT min(version) FROM discovery_versions WHERE discovery_id = ? AND clock_proposal = ?", (did, proposal_id)).fetchone()[0]
    before = con.execute("SELECT * FROM discovery_versions WHERE discovery_id = ? AND version = ?", (did, (made or 1) - 1)).fetchone()
    if not before:
        return
    back = {f: (before[f] if before[f] is not None else lanes.CLEAR) for f in ("due_on", "rule_text", "clock_proposal", "proof_stamp", "event_on")}
    lanes.update(con, LANE, did, back, who=who, why=f"the change of its clock ({proposal_id}) was rejected: the clock is as it was",
                 detail={"proposal": proposal_id})
    search.reindex(con, did)


def _has_response(con, did: str) -> bool:
    return bool(con.execute("SELECT 1 FROM discovery WHERE in_reply_to = ? AND " + not_hidden("discovery_id"), (did,)).fetchone())


def _overdue(con, row, cs=None) -> bool:
    cs = cs or clock_state(con, row)
    return (row["role"] != "response" and cs["state"] == "ticked" and _live(cs["clock_status"]) and bool(cs["due_date"])
            and cs["due_date"] < _today().isoformat() and not _has_response(con, row["discovery_id"]))


def _from_row(p, did: str):
    """What a clock or change proposal is for this row: 'clock' (a clock proposed from it), 'change' (a replacement of its day),
    'met' (marking its clock met), or None (it isn't about this row)."""
    payload = json.loads(p["payload_json"])
    if p["kind"] == "clock":
        return "clock" if f"[{did}]" in (payload.get("label") or "") else None
    if p["kind"] == "change" and str(payload.get("why") or "").startswith(f"{did}:"):
        changes = payload.get("changes") or {}
        return "change" if "due_date" in changes else "met" if "status" in changes else None
    return None


def _waiting(con, row) -> list:
    """The clock proposals made from this row that still wait for a tick (new clocks and replacements, not the 'met' ones); the row's
    own latest proposal first."""
    did, out = row["discovery_id"], []
    for p in con.execute("SELECT * FROM proposals WHERE status = 'pending' AND kind IN ('clock', 'change') ORDER BY proposed_at, proposal_id"):
        if _from_row(p, did) in ("clock", "change"):
            out.append(p["proposal_id"])
    mine = row["clock_proposal"]
    return sorted(out, key=lambda x: x != mine)


def _refuse_if_waiting(con, row) -> None:
    waiting = _waiting(con, row)
    if waiting:
        raise ArepoError(f"{waiting[0]} is already waiting for a tick; reject it or tick it first. Nothing was proposed.")


def _refuse_if_waiting_or_live(con, row, replaces=None) -> None:
    """P7, one live proposal per row: refused while a proposal waits, and while a ticked clock is live unless this replaces it."""
    _refuse_if_waiting(con, row)
    cs = clock_state(con, row)
    if cs["state"] == "ticked" and _live(cs["clock_status"]) and replaces != cs["clock_id"]:
        raise ArepoError(f"{row['discovery_id']} already has a live clock, {cs['clock_id']} (ticked from {cs['proposal_id']}). A second proposal would make "
                         f"two clocks for one deadline: change that one with propose_discovery_clock(..., replaces_clock=\"{cs['clock_id']}\"). "
                         "Nothing was proposed.")


# ------------------------------------------------------------------------------------------------------------------------ writing
def add_discovery(con: sqlite3.Connection, *, role: str, kind: str, direction: str, title: str, who: str, set_no=None, party=None,
                  in_reply_to=None, draft_id=None, paper_doc=None, transcript_doc=None, body=None, came_from=None, links=(),
                  met_sources=None, why: str = "filed", commit: bool = True) -> dict:
    """Put a request set, a response or a deposition on the list. A request or deposition starts `planned`. A response names its
    request; with its paper in the record it is `responded`, and its request (if it was served) moves to `responded` in the same
    step. If that request has a ticked live clock, the clock is proposed `met` when met_sources (pages of the response) are given;
    otherwise the answer says so. All or nothing."""
    who = (who or "").strip()
    if not who:
        raise ArepoError("Say who is adding the row: a person's name, or the AI's.")
    role, direction, kind = _choice(role, ROLES, "role"), _choice(direction, DIRECTIONS, "direction"), _choice(kind, KINDS, "kind")
    title = clean(title)
    if not title:
        raise ArepoError("Say what it is, in a line (title).")
    if role != "response" and clean(in_reply_to):
        raise ArepoError("Only a response answers a request: leave in_reply_to out.")
    begin_write(con)
    try:
        req = _request_for(con, in_reply_to, direction) if role == "response" else None
        paper, transcript = _paper(con, paper_doc, "The paper"), _paper(con, transcript_doc, "The transcript")
        draft = _draft(con, draft_id)
        status = "responded" if req and paper else "planned"
        did = next_id(con, "discovery", "discovery_id", "DV")
        lanes.insert(con, LANE, did, {"role": role, "direction": direction, "kind": kind, "set_no": clean(set_no), "title": title,
                                      "party": clean(party), "in_reply_to": req["discovery_id"] if req else None, "draft_id": draft,
                                      "paper_doc": paper, "transcript_doc": transcript, "status": status, "body": clean(body),
                                      "came_from": clean(came_from)}, who=who, why=(why or "").strip() or "filed")
        _link(con, did, links, who)
        out = {"discovery_id": did, "version": 1}
        notes = []
        if req and status == "responded":
            extra, notes = _response_arrived(con, req, did, who, met_sources)
            out.update(extra)
        search.reindex(con, did)
        out["message"] = " ".join([f"Added {did} ({role}, {direction}, {status}). It's a working record on the workbench, not a fact."] + notes)
        _finish(con, commit)
        return out
    except Exception:
        _undo(con, commit)
        raise


def _response_arrived(con, req, resp_id: str, who: str, met_sources):
    """The request's status moves to responded; a live ticked clock is proposed met when pages of the response are given."""
    rid, notes, out = req["discovery_id"], [], {}
    if req["status"] in AWAITING + ("in dispute",):
        lanes.update(con, LANE, rid, {"status": "responded"}, who=who, why=f"{resp_id} arrived: its response")
        search.reindex(con, rid)
        notes.append(f"{rid} is now responded.")
    elif req["status"] == "planned":
        notes.append(f"{rid} wasn't logged as served, so its status was left as planned; log the service with its proof page.")
    cs = clock_state(con, lanes.get(con, LANE, rid))
    if cs["state"] == "ticked" and _live(cs["clock_status"]):
        if met_sources:
            from ..proposals import propose_change
            p = propose_change(con, row_id=cs["clock_id"], changes={"status": "met"}, sources=list(met_sources), proposed_by=who, commit=False,
                               why=f"{rid}: {resp_id} arrived, so the response is no longer owed")
            out["met_proposal"] = p["proposal_id"]
            notes.append(f"{cs['clock_id']} is proposed met ({p['proposal_id']}); it stays live until Andy ticks it.")
        else:
            notes.append(f"{cs['clock_id']} is still live. No page of the response was open to rest on, so it was not proposed met: open a page of "
                         f"{resp_id}'s paper, then call propose_discovery_clock(\"{rid}\", which=\"met\", ...).")
    elif cs["state"] == "proposed":
        notes.append(f"{cs['proposal_id']} (the clock for {rid}) is still waiting for a tick; once it is ticked, mark that clock met with "
                     "propose_discovery_clock(which=\"met\").")
    return out, notes


def _text_or_clear(v):
    if v is None:
        return None
    s = v.strip() if isinstance(v, str) else v
    return CLEAR if s == "" else s


def _iso_day(what: str):
    return lambda v: _day(v, what).isoformat()


def update_discovery(con: sqlite3.Connection, did: str, *, who: str, why: str, title=None, kind=None, set_no=None, party=None, in_reply_to=None,
                     draft_id=None, paper_doc=None, transcript_doc=None, proof_stamp=None, served_on=None, served_how=None, event_on=None,
                     body=None, status=None, add_links=(), due_on=None, rule_text=None, clock_proposal=None, ticked: bool = False,
                     commit: bool = True) -> dict:
    """Change a row by adding a version. The clock fields (due_on, rule_text, clock_proposal) are never written here. A status of done,
    cancelled or withdrawn takes the row out of play, and `served` (or any status that says it was served) with no proof page and no
    served draft records something as Andy's: both are refused here and done only with his yes (arepo discovery-edit; ticked=True)."""
    who, why = lanes.who_why(who, why, "changing the row")
    if any(v is not None for v in (due_on, rule_text, clock_proposal)):
        raise ArepoError(CLOCK_WORDS)
    status = _choice(status, STATUSES, "status") if status else None
    kind = _choice(kind, KINDS, "kind") if kind else None
    begin_write(con)
    try:
        row = lanes.must_get(con, LANE, did, LOOKS_LIKE)
        if title is not None and not clean(title):
            raise ArepoError("A row's title can't be empty.")
        cs = clock_state(con, row)
        if cs["state"] in ("proposed", "ticked"):
            held = [f for f, v in (("served_on", served_on), ("proof_stamp", proof_stamp)) if v is not None and (clean(v) or None) != row[f]]
            if held:
                raise ArepoError(f"{did}'s clock {cs['proposal_id']} rests on its {' and '.join(held)}, so {'it' if len(held) == 1 else 'they'} can't be edited "
                                 "away from it. To correct them, propose the corrected day with propose_discovery_clock "
                                 "(replaces_clock when it is ticked), or reject the proposal first. Nothing was changed.")
        changes = {"title": clean(title), "kind": kind, "set_no": _text_or_clear(set_no), "party": _text_or_clear(party), "body": _text_or_clear(body),
                   "served_how": _text_or_clear(served_how), "status": status}
        for col, val, check in (("paper_doc", paper_doc, lambda v: _paper(con, v, "The paper")),
                                ("transcript_doc", transcript_doc, lambda v: _paper(con, v, "The transcript")),
                                ("draft_id", draft_id, lambda v: _draft(con, v)),
                                ("proof_stamp", proof_stamp, lambda v: _proof_page(con, v)),
                                ("served_on", served_on, _iso_day("The day it was served")),
                                ("event_on", event_on, _iso_day("The day of the event"))):
            if val is not None:
                changes[col] = CLEAR if not str(val).strip() else check(val)
        if in_reply_to is not None:
            if row["role"] != "response":
                raise ArepoError("Only a response answers a request: in_reply_to is for a response.")
            changes["in_reply_to"] = _request_for(con, in_reply_to, row["direction"])["discovery_id"] if str(in_reply_to).strip() else CLEAR
        new = {**{f: row[f] for f in LANE.fields}, **{k: (None if v is CLEAR else v) for k, v in changes.items() if v is not None}}
        if status in CARD_ONLY and row["status"] != status and not ticked:
            sight.refuse(f"Marking it {status}", did, f"arepo discovery-edit {did} --status {status} --who \"Andy\" --why {sight.quoted(why)}")
        if status in SERVED_CLASS and row["status"] not in SERVED_CLASS and row["role"] != "response":
            if not new["served_on"]:
                raise ArepoError(f"Say the day it was served (served_on) before marking {did} {status}. Nothing was changed.")
            if not new["proof_stamp"] and not _served_draft(con, new["draft_id"]) and not ticked:
                sight.not_his_yet(f"Marking {did} {status} with no proof-of-service page in the record and no served draft records that it was served",
                                  did, f"arepo discovery-edit {did} --status {status} --served-on {new['served_on']} --who \"Andy\" --why {sight.quoted(why)}")
        version = lanes.update(con, LANE, did, changes, who=who, why=why)
        if version:
            search.reindex(con, did)
        added = _link(con, did, add_links, who) if add_links else []
        if not version and not added:
            raise ArepoError(f"Nothing to change in {did}: give a new status, words, paper, proof page or a link.")
        _finish(con, commit)
        row = lanes.get(con, LANE, did)
        return {"discovery_id": did, "version": row["version"], "status": row["status"], "links_added": added,
                "message": f"{did} is now {row['status']} (version {row['version']}). Every earlier version is kept."}
    except Exception:
        _undo(con, commit)
        raise


# ---------------------------------------------------------------------------------------------------------------- the clock tools
def _write_clock_fields(con, did: str, extra: dict, *, who: str, why: str, proposal_id: str, due_on: str, rule: str) -> int:
    """The row's new version for a proposal just made: the only place the three clock fields are written."""
    version = lanes.update(con, LANE, did, {**extra, "due_on": due_on, "rule_text": rule, "clock_proposal": proposal_id}, who=who, why=why,
                           detail={"proposal": proposal_id})
    search.reindex(con, did)
    return version


def _clock_label(row) -> str:
    """The words a clock proposed from a row carries for good. They hold the row's NUMBER and direction, never its title: a clock is
    record, and a title put into it could not be taken out of view or erased with the row. `clocks.shown_label` puts the title back
    when it is read, while the row is in view."""
    what = "Deposition notice, response or objections due" if row["role"] == "deposition" else "Response due"
    return f"{what}: ({row['direction']}) [{row['discovery_id']}]"


def _owner_of(row, owner) -> str:
    return (owner or "").strip() or ("the other side" if row["direction"] == "ours to them" else "Andy")


def log_discovery_served(con: sqlite3.Connection, did: str, *, served_on: str, served_how: str, proof_stamp: str, who: str, rule_text: str,
                         days, extra_days=0, extra_days_kind: str = "calendar", due_date=None, rolled_reason=None, owner: Optional[str] = None,
                         commit: bool = True) -> dict:
    """Log a request (or a deposition notice) as served and PROPOSE the clock it starts: the day, the rule words and the working
    shown, resting on the proof-of-service page. One transaction: the proposal and the row's new version go in together or not at all.
    The clock is live only when Andy ticks it."""
    who = (who or "").strip()
    rule_words = re.sub(r"\s+", " ", (rule_text or "").strip())
    how = re.sub(r"\s+", " ", (served_how or "").strip())
    if not who:
        raise ArepoError("Say who is logging it: a person's name, or the AI's.")
    if not rule_words:
        raise ArepoError("Say the rule and how it counts, in words (rule_text): Andy checks it at the tick. Nothing was proposed.")
    if not how:
        raise ArepoError("Say how it was served (served_how): personal, mail, e-service or as written. Nothing was proposed.")
    begin_write(con)
    try:
        row = lanes.must_get(con, LANE, did, LOOKS_LIKE)
        if row["role"] == "response":
            raise ArepoError(f"{did} is a response: a response is not served, its request is. Nothing was proposed.")
        if row["status"] not in OPEN_FOR_SERVICE:
            raise ArepoError(f"{did} is {row['status']}: its service can't be logged now. Nothing was proposed.")
        _refuse_if_waiting_or_live(con, row)
        served = _day(served_on, "The day it was served").isoformat()
        proof = _proof_page(con, proof_stamp)
        if not proof:
            raise ArepoError("Name the page that proves service (proof_stamp): a page of the proof of service, in the record. Nothing was proposed.")
        sums = count_due(served, days, extra_days, extra_days_kind, due_date, rolled_reason)
        from ..proposals import propose_clock
        p = propose_clock(con, label=_clock_label(row), due_date=sums["due_date"], rule=f"{rule_words}; {sums['words']}", owner=_owner_of(row, owner),
                          kind="date", sources=[proof], proposed_by=who, commit=False)
        pid = p["proposal_id"]
        status = row["status"] if row["status"] in AWAITING else ("noticed" if row["role"] == "deposition" else "served")
        version = _write_clock_fields(con, did, {"status": status, "served_on": served, "served_how": how, "proof_stamp": proof}, who=who,
                                      why=f"served {served} by {how}; clock {pid} proposed for {sums['due_date']}", proposal_id=pid,
                                      due_on=sums["due_date"], rule=p["payload"]["rule"])
        _finish(con, commit)
        return {"discovery_id": did, "version": version, "proposal_id": pid, "due_date": sums["due_date"], "working": sums["words"],
                "message": f"Served logged; clock {pid} proposed for {sums['due_date']} ({sums['words']}). It is not live until Andy ticks it "
                           "(arepo accept)."}
    except Exception:
        _undo(con, commit)
        raise


def propose_discovery_clock(con: sqlite3.Connection, did: str, *, which: str, who: str, sources, rule_text: str, due_date=None, days=None,
                            extra_days=None, extra_days_kind: str = "calendar", rolled_reason=None, event_on=None, due_time=None,
                            replaces_clock=None, owner: Optional[str] = None, commit: bool = True) -> dict:
    """Propose another clock from a row. which='response': a response day (a new clock, or with replaces_clock the change of that
    clock's day; with days the calendar sum is checked as in log_discovery_served, otherwise the date is the caller's, as for a day
    set by court order); 'deposition': the event day, owner both; 'met': mark the row's ticked clock met (the response has come)."""
    who = (who or "").strip()
    which = (which or "").strip().lower()
    rule_words = re.sub(r"\s+", " ", (rule_text or "").strip())
    replaces = (replaces_clock or "").strip().upper() or None
    if not who:
        raise ArepoError("Say who is proposing it: a person's name, or the AI's.")
    begin_write(con)
    try:
        row = lanes.must_get(con, LANE, did, LOOKS_LIKE)
        if which == "met":
            _refuse_if_waiting(con, row)
        else:
            _refuse_if_waiting_or_live(con, row, replaces=replaces)
        if which not in WHICH:
            raise ArepoError(f"which is one of: {', '.join(WHICH)}. Nothing was proposed.")
        if not rule_words:
            raise ArepoError("Say the rule or the reason, in words (rule_text): Andy checks it at the tick. Nothing was proposed.")
        srcs = [s.strip() for s in (sources or []) if s and s.strip()]
        if not srcs:
            raise ArepoError("Name what it rests on in the record (sources): a page of the notice, order or proof. Nothing was proposed.")
        from ..proposals import propose_change, propose_clock
        cs = clock_state(con, row)
        if which == "met":
            if cs["state"] != "ticked" or not _live(cs["clock_status"]):
                raise ArepoError(f"{did} has no ticked clock that is still live, so there is nothing to mark met. Nothing was proposed.")
            p = propose_change(con, row_id=cs["clock_id"], changes={"status": "met"}, sources=srcs, proposed_by=who, commit=False,
                               why=f"{did}: {rule_words}")
            _finish(con, commit)
            return {"discovery_id": did, "version": row["version"], "proposal_id": p["proposal_id"],
                    "message": f"{cs['clock_id']} is proposed met ({p['proposal_id']}). It stays live until Andy ticks it."}
        if replaces and (cs["state"] != "ticked" or cs["clock_id"] != replaces or not _live(cs["clock_status"])):
            raise ArepoError(f"{replaces} isn't {did}'s live clock" + (f" (its clock is {cs['clock_id']})" if cs["state"] == "ticked" else " (it has no ticked clock)")
                             + ". Nothing was proposed.")
        event = None
        if which == "deposition":
            if row["role"] != "deposition":
                raise ArepoError(f"{did} is a {row['role']}, not a deposition: a deposition clock is for a deposition row. Nothing was proposed.")
            if not (event_on or "").strip():
                raise ArepoError("Give the day of the deposition (event_on, YYYY-MM-DD). Nothing was proposed.")
            event = day = _day(event_on, "The day of the deposition").isoformat()
            if (due_date or "").strip() and _day(due_date, "The due date").isoformat() != event:
                raise ArepoError(f"A deposition's clock is its day, {event}, not {due_date}. Nothing was proposed.")
            rule, label, who_owns = rule_words, f"Deposition: ({row['direction']}) [{did}]", (owner or "").strip() or "both"
        else:
            if days is not None:
                if not row["served_on"]:
                    raise ArepoError(f"{did} has no served-on day to count from: log its service first. Nothing was proposed.")
                sums = count_due(row["served_on"], days, extra_days or 0, extra_days_kind, due_date, rolled_reason)
                day, rule = sums["due_date"], f"{rule_words}; {sums['words']}"
            else:
                if not (due_date or "").strip():
                    raise ArepoError("Give the day it falls due (due_date, YYYY-MM-DD). Nothing was proposed.")
                day, rule = _day(due_date, "The due date").isoformat(), rule_words
            label, who_owns = _clock_label(row), _owner_of(row, owner)
        pages = [s for s in srcs if con.execute("SELECT 1 FROM pages WHERE stamp = ?", (s,)).fetchone()]
        if row["proof_stamp"] and not pages:
            raise ArepoError(f"{did} rests on its proof page {row['proof_stamp']}: name a page of the proof, or of the new proof, among the sources. "
                             "Nothing was proposed.")
        if replaces:
            p = propose_change(con, row_id=replaces, changes={"due_date": day, **({"due_time": due_time} if due_time else {})}, sources=srcs,
                               proposed_by=who, commit=False, why=f"{did}: {rule}")
        else:
            p = propose_clock(con, label=label, due_date=day, due_time=due_time, rule=rule, owner=who_owns, kind="date", sources=srcs, proposed_by=who,
                              commit=False)
        extra = {"event_on": event} if event else {}
        if pages and row["proof_stamp"] not in pages:
            extra["proof_stamp"] = _proof_page(con, pages[0])
        version = _write_clock_fields(con, did, extra, who=who, why=f"{'change of the clock' if replaces else 'clock'} proposed ({p['proposal_id']}) for {day}",
                                      proposal_id=p["proposal_id"], due_on=day, rule=rule)
        _finish(con, commit)
        return {"discovery_id": did, "version": version, "proposal_id": p["proposal_id"], "due_date": day,
                "message": f"{'Change to ' + replaces if replaces else 'Clock'} proposed ({p['proposal_id']}) for {day}. It is not live until Andy ticks it (arepo accept)."}
    except Exception:
        _undo(con, commit)
        raise


# --------------------------------------------------------------------------------------------------------------------------- reads
def _item(con, r) -> dict:
    cs = clock_state(con, r)
    return {"discovery_id": r["discovery_id"], "role": r["role"], "direction": r["direction"], "kind": r["kind"], "set_no": r["set_no"],
            "title": r["title"], "status": r["status"], "served_on": r["served_on"], "due_on": r["due_on"], "in_reply_to": r["in_reply_to"],
            "clock": cs["state"] + (f" {cs['clock_id']}" if cs.get("clock_id") else ""), "overdue": _overdue(con, r, cs), "version": r["version"]}


def list_discovery(con: sqlite3.Connection, direction=None, status: str = "live") -> dict:
    """status: 'live' (everything not done, cancelled or withdrawn), 'all', or one status."""
    status = (status or "live").strip().lower()
    if status not in ("live", "all") + STATUSES:
        raise ArepoError(f"status is live, all, or one of: {', '.join(STATUSES)}.")
    sql, args = "SELECT * FROM discovery WHERE " + not_hidden("discovery_id"), []
    if direction:
        sql += " AND direction = ?"
        args.append(_choice(direction, DIRECTIONS, "direction"))
    if status == "live":
        sql += " AND status NOT IN ('done','cancelled','withdrawn')"
    elif status != "all":
        sql += " AND status = ?"
        args.append(status)
    rows = [_item(con, r) for r in con.execute(sql + " ORDER BY " + ROW_ORDER, args)]
    counts = dict(con.execute("SELECT status, count(*) FROM discovery WHERE " + not_hidden("discovery_id") + " GROUP BY status").fetchall())
    return {"shown": status, "counts": counts, "items": rows,
            "note": "Discovery requests, responses and depositions, both directions. " + NOT_A_FACT + " A clock named here counts only once it is ticked in."}


def open_discovery(con: sqlite3.Connection, did: str, history: bool = False) -> dict:
    from ..notes import what_is
    r = lanes.must_get(con, LANE, did, LOOKS_LIKE)
    out = {k: r[k] for k in r.keys()}
    cs = clock_state(con, r)
    out["clock"] = cs
    out["overdue"] = _overdue(con, r, cs)
    out["responses"] = [{"discovery_id": x["discovery_id"], "title": x["title"], "status": x["status"], "paper_doc": x["paper_doc"]}
                        for x in con.execute("SELECT * FROM discovery WHERE in_reply_to = ? AND " + not_hidden("discovery_id") + " ORDER BY " + ROW_ORDER, (did,))]
    q = lanes.get(con, LANE, r["in_reply_to"]) if r["in_reply_to"] else None
    if q and not is_hidden(con, q["discovery_id"]):
        out["request"] = {"discovery_id": q["discovery_id"], "title": q["title"], "status": q["status"]}
    out["links"] = [{"id": x[0], "is": "(taken out of view)" if is_hidden(con, x[0]) else what_is(con, x[0]) or "missing"}
                    for x in con.execute("SELECT target_id FROM lane_links_now WHERE from_id = ? ORDER BY added_at, target_id", (did,))]
    out["versions"] = lanes.versions(con, LANE, did, history)
    out["note"] = NOT_A_FACT
    return out


def open_one(con, row_id: str, history: bool = False) -> dict:
    return open_discovery(con, row_id, history)


# --------------------------------------------------------------------------------------------------------- the checker's part
def _real_day(s) -> bool:
    try:
        return bool(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", s or "")) and bool(dt.date.fromisoformat(s))
    except ValueError:
        return False


def _first_served_by_owner(con, did: str) -> bool:
    """Whether the version that first said it was served was written by the record's owner: Andy's own yes, the one way a served row
    stands with no proof page and no served draft (the plug can't write it; the guard puts arepo discovery-edit to him on a card)."""
    v = con.execute(f"SELECT changed_by FROM discovery_versions WHERE discovery_id = ? AND status IN ({','.join('?' * len(SERVED_CLASS))}) "
                    "ORDER BY version LIMIT 1", (did,) + SERVED_CLASS).fetchone()
    return bool(v) and v["changed_by"].strip().lower() == case_owner(con).strip().lower()


def problems(con: sqlite3.Connection) -> list:
    """What is wrong with a discovery row, for `arepo check` (every one blocks). Ids only; no row's words."""
    out = []
    for r in con.execute("SELECT * FROM discovery ORDER BY " + ROW_ORDER).fetchall():
        did = r["discovery_id"]
        for col in ("paper_doc", "transcript_doc"):
            if r[col]:
                d = con.execute("SELECT status FROM documents WHERE doc_id = ?", (r[col],)).fetchone()
                if not d or d["status"] != "in record":
                    out.append(f"{did} ({col} {r[col]} isn't a document in the record)")
        if r["proof_stamp"]:
            pg = con.execute("SELECT d.status FROM pages p JOIN documents d ON d.doc_id = p.doc_id WHERE p.stamp = ?", (r["proof_stamp"],)).fetchone()
            if not pg or pg["status"] != "in record":
                out.append(f"{did} (proof page {r['proof_stamp']} isn't a page of a paper in the record)")
        for col in ("served_on", "due_on", "event_on"):
            if r[col] and not _real_day(r[col]):
                out.append(f"{did} ({col} '{r[col]}' isn't a real day)")
        if r["draft_id"] and not con.execute("SELECT 1 FROM drafts WHERE draft_id = ?", (r["draft_id"],)).fetchone():
            out.append(f"{did} (draft {r['draft_id']} isn't there)")
        if r["in_reply_to"]:
            q = lanes.get(con, LANE, r["in_reply_to"])
            if r["role"] != "response":
                out.append(f"{did} (a {r['role']} names a request it replies to, {r['in_reply_to']})")
            elif not q:
                out.append(f"{did} (replies to {r['in_reply_to']}, which isn't a discovery row)")
            elif q["role"] != "request":
                out.append(f"{did} (replies to {r['in_reply_to']}, which isn't a request)")
            elif q["direction"] == r["direction"]:
                out.append(f"{did} (its direction '{r['direction']}' is the same as its request {r['in_reply_to']}'s: a response runs the other way)")
        if r["status"] in SERVED_CLASS and r["role"] != "response":
            if not r["served_on"]:
                out.append(f"{did} (marked {r['status']} but no day served is recorded)")
            elif not r["proof_stamp"] and not _served_draft(con, r["draft_id"]) and not _first_served_by_owner(con, did):
                out.append(f"{did} (marked {r['status']} with no proof-of-service page in the record, no served draft, and not on Andy's word)")
        out += _clock_problems(con, r)
        out += _two_clocks(con, did)
    return out


def _clock_problems(con, r) -> list:
    """The row's clock fields are the proposal's: it is a real proposal made for this row, resting on its proof page, with its day and words."""
    did, pid, out = r["discovery_id"], r["clock_proposal"], []
    if not pid:
        if r["due_on"] or r["rule_text"]:
            out.append(f"{did} (has a due day or rule words but names no clock proposal: only the clock tools write them)")
        return out
    p = _proposal(con, pid)
    if not p:
        return [f"{did} (names the clock proposal {pid}, which isn't there)"]
    what = _from_row(p, did)
    if what not in ("clock", "change"):
        return [f"{did} (names {pid}, but its label doesn't name {did}: that proposal was made for something else)"]
    payload = json.loads(p["payload_json"])
    if r["proof_stamp"] and r["proof_stamp"] not in (payload.get("sources") or []):
        out.append(f"{did} ({pid} doesn't cite the row's proof page {r['proof_stamp']})")
    day = payload.get("due_date") if what == "clock" else (payload.get("changes") or {}).get("due_date")
    if r["due_on"] != day:
        out.append(f"{did} (due_on {r['due_on']} isn't the day in {pid}, {day})")
    same = r["rule_text"] == payload.get("rule") if what == "clock" else bool(r["rule_text"]) and r["rule_text"] in str(payload.get("why"))
    if not same:
        out.append(f"{did} (rule_text isn't the words that went with {pid})")
    return out


def _two_clocks(con, did: str) -> list:
    """P7: one deadline, one clock. A row behind two live clocks, or with two clock proposals waiting, is reported."""
    live, waiting = [], []
    for p in con.execute("SELECT * FROM proposals WHERE kind IN ('clock', 'change') ORDER BY proposed_at, proposal_id"):
        what = _from_row(p, did)
        if what == "clock" and p["status"] == "accepted":
            k = con.execute("SELECT clock_id, status FROM clocks WHERE from_proposal = ?", (p["proposal_id"],)).fetchone()
            if k and _live(k["status"]):
                live.append(k["clock_id"])
        if what in ("clock", "change") and p["status"] == "pending":
            waiting.append(p["proposal_id"])
    out = []
    if len(live) > 1:
        out.append(f"{did} (is behind {len(live)} live clocks, {', '.join(live)}: one deadline, one clock; vacate the extra with a change)")
    if len(waiting) > 1:
        out.append(f"{did} (has {len(waiting)} clock proposals waiting for a tick, {', '.join(waiting)}: reject all but one)")
    return out


def counts(con: sqlite3.Connection) -> dict:
    """Things to know and session start's numbers: nothing when there are no rows; live, awaiting_response, overdue and
    clocks_waiting_for_tick always when there are; the rest only when not zero. served_no_clock: served, and no clock proposed or ticked
    (none made, or the last one rejected)."""
    rows = con.execute("SELECT * FROM discovery WHERE " + not_hidden("discovery_id")).fetchall()
    if not rows:
        return {}
    live = [r for r in rows if r["status"] not in CARD_ONLY]
    states = {r["discovery_id"]: clock_state(con, r) for r in rows}
    served = [r for r in live if r["status"] in AWAITING and r["role"] != "response"]
    out = {"live": len(live),
           "awaiting_response": sum(1 for r in served if not _has_response(con, r["discovery_id"])),
           "overdue": sum(1 for r in live if _overdue(con, r, states[r["discovery_id"]])),
           "clocks_waiting_for_tick": sum(1 for r in live if states[r["discovery_id"]]["state"] == "proposed")}
    more = {"served_no_clock": sum(1 for r in served if states[r["discovery_id"]]["state"] in ("none", "rejected")),
            "clock_proposals_rejected": sum(1 for r in live if states[r["discovery_id"]]["state"] == "rejected"),
            "responses_without_request": sum(1 for r in rows if r["role"] == "response" and not r["in_reply_to"])}
    return {**out, **{k: v for k, v in more.items() if v}}


def moved(con, rows) -> dict:
    ids = [obj for action, obj, _ in rows if action in ("discovery-add", "discovery-edit", "discovery-link") and obj]
    return {"discovery": list(dict.fromkeys(ids))} if ids else {}


def workbench(con, moved_by_bucket, listing, pick) -> dict:
    ids = (moved_by_bucket or {}).get("discovery") or []
    return {"discovery_changed": listing(pick("discovery", "discovery_id", "title, direction, status", ids))} if ids else {}


# --------------------------------------------------------------------------------------------------------------------- the plug
def register_tools(server, tool, run, log) -> None:
    from ..plug import PAGED, _page
    me = sys.modules[__name__]

    def read_first(con, sources):
        unread = log.unread(con, sources or [])
        if unread:
            raise ArepoError("Read these in full before proposing from them: " + "; ".join(unread) + ". Nothing was proposed.")

    @tool(description="Discovery: every request set, response and deposition, both directions (ours to them, theirs to us), each with its status, the day it "
                      "was served, the response day as last proposed, and what became of that clock (none, proposed, rejected, or ticked as K#). "
                      "direction: ours to them or theirs to us (default both). status: live (default: not done, cancelled or withdrawn), all, or one status. "
                      "A working record: kept and checked, not a fact." + PAGED)
    def list_discovery(direction: Optional[str] = None, status: str = "live", offset: int = 0) -> dict:
        return _page(run(lambda con: me.list_discovery(con, direction, status)), offset, "list_discovery", "items")

    @tool(description="Read one discovery row (DV3) in full: its papers, its proof page, the clock it proposed and what became of it, its response rows, "
                      "links and versions. history=True gives every earlier version's words. A working record, not a fact.")
    def open_discovery(discovery_id: str, history: bool = False) -> dict:
        return run(lambda con: me.open_discovery(con, discovery_id, history))

    @tool(description="Put a discovery request set, response or deposition on the list. role: request, response or deposition. direction: ours to them or "
                      "theirs to us. kind: interrogatories, requests for production, requests for admission, requests for inspection, deposition notice, "
                      "subpoena or other. A request or deposition starts planned. A response names its request (in_reply_to, a request of the other "
                      "direction); with its paper in the record (paper_doc, a document in the record, never one still in the tray) its request moves to "
                      "responded, and if that request has a live ticked clock the clock is proposed MET for Andy's tick, resting on a page of the "
                      "response you have opened this session. links: fronts, a docket entry. filed_by: your name.")
    def add_discovery(role: str, kind: str, direction: str, title: str, filed_by: str, set_no: Optional[str] = None, party: Optional[str] = None,
                      in_reply_to: Optional[str] = None, draft_id: Optional[str] = None, paper_doc: Optional[str] = None,
                      transcript_doc: Optional[str] = None, body: Optional[str] = None, links: Optional[list[str]] = None) -> dict:
        def _a(con):
            met = []
            if in_reply_to and paper_doc:
                pages = {r[0] for r in con.execute("SELECT stamp FROM pages WHERE doc_id = ?", (paper_doc.strip(),))}
                met = sorted(pages & log.pages)[:3]
            return me.add_discovery(con, role=role, kind=kind, direction=direction, title=title, who=filed_by, set_no=set_no, party=party,
                                    in_reply_to=in_reply_to, draft_id=draft_id, paper_doc=paper_doc, transcript_doc=transcript_doc, body=body,
                                    links=links or [], met_sources=met)
        return run(_a)

    @tool(description="Change a discovery row by adding a version: words (title, set_no, party, body), its papers (paper_doc, transcript_doc), its draft, "
                      "the day of a deposition (event_on), or its status: planned, served or noticed (with served_on and a proof_stamp, a page in the record, "
                      "or its draft already served), responded, in dispute, taken, transcript held. done, cancelled and withdrawn take it out of play, and "
                      "served with no proof records something as Andy's: both are refused here and done only with his yes (rule 30). due_on, rule_text and "
                      "clock_proposal are never written here: log_discovery_served and propose_discovery_clock write them. why: what changed. filed_by: your name.")
    def update_discovery(discovery_id: str, why: str, filed_by: str, title: Optional[str] = None, kind: Optional[str] = None, set_no: Optional[str] = None,
                         party: Optional[str] = None, in_reply_to: Optional[str] = None, draft_id: Optional[str] = None, paper_doc: Optional[str] = None,
                         transcript_doc: Optional[str] = None, proof_stamp: Optional[str] = None, served_on: Optional[str] = None,
                         served_how: Optional[str] = None, event_on: Optional[str] = None, body: Optional[str] = None, status: Optional[str] = None,
                         add_links: Optional[list[str]] = None, due_on: Optional[str] = None, rule_text: Optional[str] = None,
                         clock_proposal: Optional[str] = None) -> dict:
        return run(lambda con: me.update_discovery(con, discovery_id, who=filed_by, why=why, title=title, kind=kind, set_no=set_no, party=party,
                                                   in_reply_to=in_reply_to, draft_id=draft_id, paper_doc=paper_doc, transcript_doc=transcript_doc,
                                                   proof_stamp=proof_stamp, served_on=served_on, served_how=served_how, event_on=event_on, body=body,
                                                   status=status, add_links=add_links or [], due_on=due_on, rule_text=rule_text,
                                                   clock_proposal=clock_proposal))

    @tool(description="Log a discovery request (or a deposition notice) as SERVED, and PROPOSE the response clock it starts. It does not make a clock: a person "
                      "ticks it in or out (arepo accept). In one step it writes the row's new version and the proposal, resting on proof_stamp, a page of the "
                      "proof of service in the record, which you must have opened this session (open_page). served_on: YYYY-MM-DD. served_how: personal, mail, "
                      "e-service or as written. rule_text: the rule and how it counts, in words (Andy checks it at the tick). days: calendar days. extra_days: "
                      "extra calendar days (mail, say); extra_days_kind 'court' means court days, which this tool does not count: give due_date and "
                      "rolled_reason yourself. due_date: left out, the tool adds the calendar days and moves a Saturday or Sunday to the Monday; given, it must "
                      "match: a later day needs rolled_reason in words, an earlier one is refused. Refused while an earlier proposal for the row waits for a tick, "
                      "or its clock is live (then propose_discovery_clock with replaces_clock). owner: whose move (default: the other side for ours to them, "
                      "Andy for theirs to us). filed_by: your name.")
    def log_discovery_served(discovery_id: str, served_on: str, served_how: str, proof_stamp: str, filed_by: str, rule_text: str, days: int,
                             extra_days: int = 0, extra_days_kind: str = "calendar", due_date: Optional[str] = None, rolled_reason: Optional[str] = None,
                             owner: Optional[str] = None) -> dict:
        def _s(con):
            read_first(con, [proof_stamp])
            return me.log_discovery_served(con, discovery_id, served_on=served_on, served_how=served_how, proof_stamp=proof_stamp, who=filed_by,
                                           rule_text=rule_text, days=days, extra_days=extra_days, extra_days_kind=extra_days_kind, due_date=due_date,
                                           rolled_reason=rolled_reason, owner=owner)
        return run(_s)

    @tool(description="Propose another clock from a discovery row; it does not make one, a person ticks it in or out. which: 'response' (a response day set by "
                      "an order, or a corrected day: with replaces_clock='K12' it proposes the change of that clock's day, otherwise a new clock; with days "
                      "the calendar sum is checked as in log_discovery_served, otherwise due_date is yours and rule_text says why), 'deposition' (event_on, and "
                      "due_time if there is one; owner both) or 'met' (the response has come: marks the row's live ticked clock met). sources: what it rests "
                      "on in the record, read this session. rule_text: the rule or the reason in words. Refused while an earlier proposal for the row waits "
                      "for a tick, and while the row has a live clock you are not replacing. filed_by: your name.")
    def propose_discovery_clock(discovery_id: str, which: str, filed_by: str, sources: list[str], rule_text: str, due_date: Optional[str] = None,
                                days: Optional[int] = None, extra_days: Optional[int] = None, extra_days_kind: str = "calendar",
                                rolled_reason: Optional[str] = None, event_on: Optional[str] = None, due_time: Optional[str] = None,
                                replaces_clock: Optional[str] = None, owner: Optional[str] = None) -> dict:
        def _c(con):
            read_first(con, sources)
            return me.propose_discovery_clock(con, discovery_id, which=which, who=filed_by, sources=sources, rule_text=rule_text, due_date=due_date,
                                              days=days, extra_days=extra_days, extra_days_kind=extra_days_kind, rolled_reason=rolled_reason,
                                              event_on=event_on, due_time=due_time, replaces_clock=replaces_clock, owner=owner)
        return run(_c)


# --------------------------------------------------------------------------------------------------------------- the command line
def _cmd_list(a):
    from ..db import connect
    res = list_discovery(connect(a.db), a.direction, a.status)
    for r in res["items"]:
        clock = f"  clock: {r['clock']}" if r["clock"] != "none" else ""
        print(f"{r['discovery_id']:>6}  [{r['status']}]  {r['direction']}  {r['kind']}  {r['title'][:70]}{clock}{'  OVERDUE' if r['overdue'] else ''}")
    counts = ", ".join(f"{v} {k}" for k, v in sorted(res["counts"].items()))
    print(f"({counts + '. ' if counts else 'Nothing in discovery yet. '}A working record: kept and checked, not a fact. 'arepo open DV3' reads one.)")
    return 0


def _cmd_add(a):
    from ..db import connect
    r = add_discovery(connect(a.db), role=a.role, kind=a.kind, direction=a.direction, title=a.title, who=a.who, set_no=a.set_no, party=a.party,
                      in_reply_to=a.in_reply_to, draft_id=a.draft, paper_doc=a.paper_doc, transcript_doc=a.transcript_doc, body=a.body, links=a.link or [])
    print(r["message"])
    return 0


def _cmd_edit(a):
    from ..db import connect
    r = update_discovery(connect(a.db), a.discovery_id, who=a.who, why=a.why, title=a.title, kind=a.kind, set_no=a.set_no, party=a.party,
                         in_reply_to=a.in_reply_to, draft_id=a.draft, paper_doc=a.paper_doc, transcript_doc=a.transcript_doc, proof_stamp=a.proof_stamp,
                         served_on=a.served_on, served_how=a.served_how, event_on=a.event_on, body=a.body, status=a.status, add_links=a.link or [],
                         ticked=True)
    print(r["message"])
    return 0


def add_parsers(sub, db_arg) -> None:
    """discovery, discovery-add, discovery-edit. No verb here proposes a clock (DESIGN section 8, point 5): that is the plug's alone."""
    s = sub.add_parser("discovery", help="Discovery: every request, response and deposition, both directions (a working record, not a fact).")
    db_arg(s)
    s.add_argument("--direction", default=None, choices=DIRECTIONS)
    s.add_argument("--status", default="live", choices=("live", "all") + STATUSES)
    s.set_defaults(fn=_cmd_list)

    s = sub.add_parser("discovery-add", help="Put a discovery request set, response or deposition on the list.")
    db_arg(s)
    s.add_argument("--role", required=True, choices=ROLES)
    s.add_argument("--kind", required=True, choices=KINDS)
    s.add_argument("--direction", required=True, choices=DIRECTIONS)
    s.add_argument("--title", required=True)
    s.add_argument("--set-no", default=None)
    s.add_argument("--party", default=None)
    s.add_argument("--in-reply-to", default=None, help="For a response: the DV number of its request.")
    s.add_argument("--draft", default=None, help="Our own draft of it (DR3).")
    s.add_argument("--paper-doc", default=None, help="The paper itself: a document in the record.")
    s.add_argument("--transcript-doc", default=None)
    s.add_argument("--body", default=None)
    s.add_argument("--link", action="append", help="Fronts, a docket entry or a clock to link it to.")
    s.add_argument("--who", required=True)
    s.set_defaults(fn=_cmd_add)

    s = sub.add_parser("discovery-edit", help="Change a discovery row: its words, papers or status (done, cancelled, withdrawn, or served with no proof page, on Andy's word).")
    db_arg(s)
    s.add_argument("discovery_id")
    s.add_argument("--who", required=True)
    s.add_argument("--why", required=True)
    s.add_argument("--status", default=None, choices=STATUSES)
    s.add_argument("--title", default=None)
    s.add_argument("--kind", default=None, choices=KINDS)
    s.add_argument("--set-no", default=None)
    s.add_argument("--party", default=None)
    s.add_argument("--in-reply-to", default=None)
    s.add_argument("--draft", default=None)
    s.add_argument("--paper-doc", default=None)
    s.add_argument("--transcript-doc", default=None)
    s.add_argument("--proof-stamp", default=None)
    s.add_argument("--served-on", default=None)
    s.add_argument("--served-how", default=None)
    s.add_argument("--event-on", default=None)
    s.add_argument("--body", default=None)
    s.add_argument("--link", action="append")
    s.set_defaults(fn=_cmd_edit)
