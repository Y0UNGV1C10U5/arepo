"""What's waiting, what's open, and what's moved since last time: computed from the record, never remembered.

- Record behind: what's waiting to get into the record. Documents in the intake tray (unread until intake reads them) and
  proposals waiting for a person's tick. It shows on any reply where something waits, and is empty when nothing does.
- The open register (the "open" command) and its one-line footer: arrivals not yet taken in, papers drafted and not sent,
  live defects (open contradictions), the next clock in both time zones, and what's with the person (open items, and marks
  waiting for their reading). Empty fields are dropped, so a clean record says "open: none".
- The progress update, given at the start of each chat and on "progress": what entered the record since the last update,
  what's pending, which fronts moved, which workbench items are new, changed or stalled, and the clocks coming up. Giving it
  moves the bookmark to now, so the next one starts there. Memories are counted, never listed unless asked.
No AI is involved here: the code counts, the AI says it in a few lines, the person decides."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3

from .clocks import OVERDUE_DAYS, say_day, shown_label, upcoming
from .db import ArepoError, audit, begin_write, get_meta, now, set_meta
from .hidden import is_hidden, not_hidden

BOOKMARK = "progress_bookmark"
KIND_PLURAL = {"fact": "facts", "clock": "clocks", "letter": "letters", "contradiction": "contradictions"}


def _n(n: int, one: str, many: str = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def behind(con: sqlite3.Connection) -> dict:
    """What's waiting to get into the record: the intake tray and the proposals waiting for a tick."""
    waiting = con.execute("SELECT count(*) FROM documents d WHERE status = 'received' AND NOT EXISTS "
                          "(SELECT 1 FROM intakes i WHERE i.doc_id = d.doc_id) AND " + not_hidden("d.doc_id")).fetchone()[0]
    going = con.execute("SELECT count(*) FROM intakes WHERE status = 'open' AND " + not_hidden("doc_id")).fetchone()[0]
    by_kind = {k: n for k, n in con.execute("SELECT kind, count(*) FROM proposals WHERE status = 'pending' AND " + not_hidden("proposal_id")
                                            + " GROUP BY kind ORDER BY kind")}
    parts = []
    if waiting + going:
        parts.append(f"{waiting + going} in the tray" + (f" ({going} being taken in)" if going else ""))
    ticks = sum(by_kind.values())
    if ticks:
        kinds = ", ".join(f"{n} {k if n == 1 else KIND_PLURAL.get(k, k + 's')}" for k, n in by_kind.items())
        parts.append(f"{ticks} waiting for your tick ({kinds})")
    return {"in_tray": waiting, "being_taken_in": going, "proposals_waiting": by_kind,
            "line": ("record behind: " + " · ".join(parts)) if parts else None}


def _marks_waiting(con) -> list:
    """Load-bearing marks waiting for their second, independent reading (the person's), and marks left unresolved."""
    return [dict(r) for r in con.execute(
        "SELECT p.stamp, r.mark_read_primary AS first_reading, r.mark_status FROM page_reviews r JOIN pages p USING(page_id) "
        "WHERE r.intake_doc IS NOT NULL AND r.contested_flag = 'yes' AND (r.mark_status = 'awaiting a second read' OR r.mark_status LIKE 'UNRESOLVED%') "
        "AND r.review_id = (SELECT max(x.review_id) FROM page_reviews x WHERE x.page_id = r.page_id AND x.intake_doc IS NOT NULL) AND " + not_hidden("p.stamp") + " ORDER BY p.stamp")]


def open_register(con: sqlite3.Connection, *, as_of=None, clock_days: int = 14, limit: int = 20) -> dict:
    """The open register: arrived and not taken in; drafted and not sent; live defects; clocks inside fourteen days; and
    what's with the person. Every part names where it comes from. Mail drafts live in the mailbox, outside the record:
    whoever shows this adds them to 'unsent'."""
    from .intake import tray
    t = tray(con)
    arrivals = [{"doc_id": d["doc_id"], "file": d["file_name"], "source": d["source_location"], "state": "waiting"} for d in t["waiting"]]
    arrivals += [{"doc_id": d["doc_id"], "file": d["file"], "state": f"being taken in: {d['pages_done']} of {d['pages']} pages done"}
                 for d in t["in_progress"]]
    unsent = [dict(r) for r in con.execute("SELECT draft_id, title, kind, changed_at FROM drafts WHERE status = 'draft' AND " + not_hidden("draft_id") + " ORDER BY draft_id")]
    # A defect is an open contradiction in our own record. One not sorted yet is counted apart, so the footer never calls it
    # a defect before anyone has looked (Fable, 11 November 2026); one inside the other side's evidence (their two papers
    # disagreeing) is an asset, and one inside the court's own papers is a point to raise with the court: both listed apart.
    def open_by_side(where: str, cols: str = "d_id, title") -> list:
        return [dict(r) for r in con.execute(f"SELECT {cols} FROM contradictions WHERE status = 'open' AND {where} AND {not_hidden('d_id')} "
                                             "ORDER BY CAST(substr(d_id, 2) AS INTEGER)")]
    defects = open_by_side("side = 'our record'", "d_id, title, why, side")
    unsorted = open_by_side("(side IS NULL OR side NOT IN ('our record', 'their evidence', 'the court''s papers'))", "d_id, title, side")
    theirs = open_by_side("side = 'their evidence'")
    courts = open_by_side("side = 'the court''s papers'")
    soon = upcoming(con, within_days=clock_days, as_of=as_of)
    nxt = upcoming(con, as_of=as_of)["clocks"][:1]
    from . import handovers as ho          # R143: hand-overs wait for a lane, so they are not among the things with the person
    _NOT_HANDOVER = ho.NOT_HANDOVER_SQL
    items = [dict(r) for r in con.execute("SELECT item_id, area, text FROM open_items WHERE status = 'open' AND " + _NOT_HANDOVER + " AND " + not_hidden("item_id") + " ORDER BY CAST(substr(item_id, 3) AS INTEGER)")]
    marks = _marks_waiting(con)
    with_you = len(items) + len(marks)
    fields = []
    if arrivals:
        fields.append(_n(len(arrivals), "arrival"))
    if unsent:
        fields.append(f"{len(unsent)} unsent")
    if defects:
        fields.append(_n(len(defects), "defect"))
    if unsorted:
        fields.append(_n(len(unsorted), "contradiction") + " to sort")
    late = soon["overdue"]
    if late["count"]:
        fields.append(f"{late['count']} overdue")
    if nxt:
        c = nxt[0]
        fields.append(f"next clock {c['clock_id']} {c['label']}: {c['in_first_zone']}"
                      + (f" / {c['in_second_zone']}" if c.get("in_second_zone") else "") + f" ({_n(c['days_to_go'], 'day')})")
    if with_you:
        fields.append(f"{with_you} with you")
    from . import tables
    fields += tables.footer_fields(con)          # discovery served with no clock; authorities not checked in a filed paper
    def cut(xs, how):
        """Every list says how much of it is shown, and how to get the rest: a list cut short is never read as whole."""
        return {"count": len(xs), "shown": min(len(xs), limit), "items": xs[:limit],
                **({"more": f"{len(xs) - limit} more not shown: {how}"} if len(xs) > limit else {})}
    return {
        "footer": "open: " + (" · ".join(fields) if fields else "none"),
        "arrived_not_taken_in": {**cut(arrivals, "intake_tray lists them all"), "from": "the intake tray"},
        "drafted_not_sent": {**cut(unsent, "list_drafts lists them all"),
                             "from": "drafts and filings still at draft; the mailbox's own drafts live outside the record and are added by whoever shows this"},
        "live_defects": {**cut(defects, "contradictions(status='open') lists them all"),
                         "from": "open contradictions in our own record: defects to fix"},
        "contradictions_to_sort": {**cut(unsorted, "contradictions(status='open') lists them all"),
                                   "from": "open contradictions nobody has sorted by side yet: not counted as defects until they are"},
        "contradictions_in_their_evidence": {**cut(theirs, "contradictions(status='open') lists them all"),
                                             "from": "open contradictions inside the other side's evidence: assets, not defects"},
        "contradictions_in_the_courts_papers": {**cut(courts, "contradictions(status='open') lists them all"),
                                                "from": "open contradictions inside the court's own papers: points to raise with the court"},
        "tables": tables.session(con),
        "last_read": channels_last_read(con),
        "next_clock": nxt[0] if nxt else None,
        f"clocks_inside_{clock_days}_days": {"count": len(soon["clocks"]), "items": soon["clocks"], "from": "the clocks, nearest first"},
        "clocks_with_no_plain_date": soon["no_plain_date"]["count"],
        "overdue_clocks": {**cut(late["items"], "clocks lists them all"), "older_still_open": late["older_still_open"],
                           "from": f"live clocks whose day passed in the last {OVERDUE_DAYS} days with no tick saying met, moved or vacated"},
        "with_you": {"count": with_you, "open_items": cut(items, "list_open_items lists them all"),
                     "marks_waiting_for_your_reading": cut(marks, "mark_candidates lists them"),
                     "from": "open items, and marks waiting for your reading (hand-overs wait for a lane, not for you: they are counted beside this)"},
        "handovers_waiting": ho.waiting_by_lane(con),
        "what_this_is": ("The open register, counted from the record now. It states the state: no instructions, no deadline pressure, "
                         "no pressure to send. The footer is its one-line summary."),
    }


CHANNELS = ("Gmail", "court portal", "e-filing", "paper mail", "Proton")


def channels_last_read(con: sqlite3.Connection) -> dict:
    """When each outside channel was last read in full, by whom and how (or 'never recorded'): how fresh the record's view
    of the world is. Andy's five channels first, then any other channel a read was recorded for."""
    rows = {}
    for r in sorted(con.execute("SELECT channel, read_at, read_by, how, read_no FROM channel_reads").fetchall(),
                    key=lambda r: (_instant(r["read_at"]), r["read_no"])):
        rows[r["channel"]] = {k: r[k] for k in ("channel", "read_at", "read_by", "how")}
    out = []
    for ch in list(CHANNELS) + [c for c in rows if c not in CHANNELS]:
        r = rows.get(ch)
        out.append({"channel": ch, "last_read": r["read_at"] if r else None, "by": r["read_by"] if r else None,
                    "how": r["how"] if r else None} if r else {"channel": ch, "last_read": None, "note": "never recorded"})
    return {"channels": out, "from": "channel reads recorded with record_channel_read; a channel read but not recorded shows as never"}


def _instant(when: str):
    """A moment written with its zone, as one point in time (a time with no zone is taken as UTC)."""
    t = dt.datetime.fromisoformat(when)
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def record_channel_read(con: sqlite3.Connection, *, channel: str, read_by: str, how: str = None, read_at: str = None,
                        note: str = None) -> dict:
    """Record that an outside channel was read in full: when (now, unless read_at says otherwise), by whom and how."""
    import datetime as _dt
    from .db import audit, begin_write, now
    channel = " ".join((channel or "").split())
    read_by = (read_by or "").strip()
    if not channel or not read_by:
        raise ArepoError("Say which channel was read (Gmail, court portal, e-filing, paper mail, Proton) and who read it.")
    match = next((c for c in CHANNELS if c.lower() == channel.lower()), None)
    channel = match or channel
    when = (read_at or "").strip() or now()
    try:
        moment = _instant(when)
    except ValueError:
        raise ArepoError("When it was read is written like 2026-11-10T18:30:00+10:00.") from None
    if moment > _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(minutes=5):
        raise ArepoError(f"{when} hasn't happened yet: a read is recorded once it's done. Nothing was recorded.")
    begin_write(con)
    try:
        cur = con.execute("INSERT INTO channel_reads(channel, read_at, read_by, how, note, recorded_at) VALUES (?,?,?,?,?,?)",
                          (channel, when, read_by, (how or "").strip() or None, (note or "").strip() or None, now()))
        audit(con, read_by, "channel-read", channel, {"read_at": when, "how": how, "read_no": cur.lastrowid})
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {"channel": channel, "read_at": when, "message": f"Recorded: {channel} read in full, {when}, by {read_by}."
            + ("" if match else " (Not one of the five usual channels; recorded as written.)")}


def _since(con) -> tuple:
    """(the log entry the last progress update ended at, when it was given, who it was given to). Before the first update it
    starts after the import, so what came in with the old record isn't counted as new."""
    raw = get_meta(con, BOOKMARK)
    if raw:
        b = json.loads(raw)
        return int(b.get("seq") or 0), b["at"], b.get("by")
    first = con.execute("SELECT seq, at FROM audit WHERE action = 'import' ORDER BY seq LIMIT 1").fetchone()
    if not first:
        first = con.execute("SELECT min(seq), min(at) FROM audit").fetchone()
    return int(first[0] or 0), first[1] or "1970-01-01T00:00:00+00:00", None


def _what_moved(con, seq: int) -> dict:
    """Everything the log has written after entry seq, sorted by what it is. The log, not the clock, decides what's new:
    it's exact even when two things happen in the same second."""
    m = {"facts": [], "letter": [], "clock": [], "contradiction": [], "changes": [], "statements": [], "taken_in": [], "arrived": [], "rejected": 0,
         "notes_new": [], "notes_changed": [], "fronts": set(), "evidence": [], "drafts": [], "raised": [], "closed": []}
    keys = lambda d: list((d.get("sha256") or {}).keys())
    for e in con.execute("SELECT action, object_id, detail_json FROM audit WHERE seq > ? ORDER BY seq", (seq,)):
        a, obj, d = e["action"], e["object_id"], json.loads(e["detail_json"] or "{}")
        if a == "accept":
            if d.get("fact_id"):
                m["facts"].append(d["fact_id"])
            elif d.get("row_id") and d.get("kind") in ("letter", "clock", "contradiction"):
                m[d["kind"]].append(d["row_id"])
            elif d.get("row_id") and d.get("kind") == "change":
                m["changes"].append({"row_id": d["row_id"], "version": d.get("version"), "why": d.get("why", "")})
        elif a == "reject":
            m["rejected"] += 1
        elif a == "settle":
            m["statements"].append(obj)
        elif a == "intake-complete":
            m["taken_in"].append(obj)
        elif a == "intake-add":
            m["arrived"].append(obj)
        elif a == "note-add":
            m["notes_new"].append(obj)
        elif a == "notes-from-legacy":
            m["notes_new"] += keys(d)
        elif a in ("note-edit", "note-link"):
            m["notes_changed"].append(obj)
            m["fronts"] |= {t for t in d.get("targets") or [] if str(t).startswith("FR")}
        elif a in ("front-add", "front-edit", "front-link", "take-off", "front-back"):
            m["fronts"].add(obj)
        elif a == "fronts-from-legacy":
            m["fronts"] |= set(keys(d))
        elif a == "hang-theories":
            for nid, targets in (d.get("by_front_column") or {}).items():
                m["notes_changed"].append(nid)
                m["fronts"] |= set(targets)
        elif a in ("evidence-add", "evidence-edit", "evidence-link"):
            m["evidence"].append(obj)
            m["fronts"] |= {t for t in d.get("targets") or [] if str(t).startswith("FR")}
        elif a == "evidence-from-legacy":
            m["evidence"] += keys(d)
        elif a in ("draft-add", "draft-edit", "draft-file"):
            m["drafts"].append(obj)
        elif a == "drafts-seed":
            m["drafts"] += keys(d)
        elif a == "raise-item":
            m["raised"].append(obj)
        elif a == "close-item":
            m["closed"].append(obj)
    from . import tables
    rows = [(e["action"], e["object_id"], json.loads(e["detail_json"] or "{}")) for e in
            con.execute("SELECT action, object_id, detail_json FROM audit WHERE seq > ? ORDER BY seq", (seq,))]
    by_table = tables.moved(con, rows)       # what the four tables say moved (empty until their parts land)
    if by_table:
        m["tables"] = {k: list(dict.fromkeys(x for x in v if x)) for k, v in by_table.items()}
    for k, v in m.items():
        if isinstance(v, list) and k != "changes":       # each ticked change is its own entry, never folded together
            m[k] = list(dict.fromkeys(x for x in v if x))
    new = set(m["notes_new"])
    m["notes_changed"] = [n for n in m["notes_changed"] if n not in new]
    return m


def progress(con: sqlite3.Connection, *, who: str, mark: bool = True, as_of=None, stalled_days: int = 21, clock_days: int = 21,
             limit: int = 10, include_memories: bool = False) -> dict:
    """What's moved since the last progress update, what's pending, and the clocks coming up. With mark=True (the default)
    the bookmark moves to the end of the log and the update is logged, so the next one starts here."""
    from .review import STALL_KINDS
    who = (who or "").strip()
    if mark and not who:
        raise ArepoError("Say who the progress update is for (or given by), so the bookmark is signed.")
    try:
        stalled_days, clock_days, limit = int(stalled_days), int(clock_days), max(1, min(int(limit), 100))
    except (TypeError, ValueError):
        raise ArepoError("Stalled days, clock days and the list length are whole numbers.") from None
    if not 1 <= stalled_days <= 3650 or not 0 <= clock_days <= 3650:
        raise ArepoError("Stalled days run from 1 to 3650, and clock days from 0 to 3650.")
    seq, since, last_by = _since(con)
    head = con.execute("SELECT max(seq) FROM audit").fetchone()[0] or 0      # what this update reads up to
    at = as_of or now()
    cutoff = (dt.datetime.fromisoformat(at) - dt.timedelta(days=stalled_days)).isoformat()
    m = _what_moved(con, seq)

    def pick(table, idcol, cols, ids):
        out = []
        for i in ids:
            if is_hidden(con, i):
                continue
            r = con.execute(f"SELECT {idcol}, {cols} FROM {table} WHERE {idcol} = ?", (i,)).fetchone()
            if r:
                out.append(dict(r))
        return out

    def listing(items):
        return {"count": len(items), "items": items[:limit]}

    entered = {
        "facts_ticked": listing(pick("facts", "fact_id", "date_text, title, tier", m["facts"])),
        "statements_settled": listing(pick("statements", "statement_id", "given_by, settled_at", m["statements"])),
        "documents_taken_in": listing(pick("documents", "doc_id", "file_name, page_total AS pages", m["taken_in"])),
        "letters_ticked_in": listing(pick("correspondence", "corr_id", "date_text, parties, content", m["letter"])),
        "clocks_ticked_in": listing([{**c, "label": shown_label(con, c["label"])} for c in pick("clocks", "clock_id", "label, due_text", m["clock"])]),
        "contradictions_ticked_in": listing(pick("contradictions", "d_id", "title", m["contradiction"])),
        "changes_ticked": listing([c for c in m["changes"] if not is_hidden(con, c["row_id"])]),
    }
    entered["total"] = sum(v["count"] for v in entered.values())

    b = behind(con)
    arrived = [d for d in pick("documents", "doc_id", "file_name, source_location, status", m["arrived"]) if d["status"] == "received"]
    from .handovers import NOT_HANDOVER_SQL as _NOT_HANDOVER
    pending = {
        "record_behind": b["line"], "in_tray": b["in_tray"], "being_taken_in": b["being_taken_in"], "proposals_waiting": b["proposals_waiting"],
        "proposals_rejected_since": m["rejected"],
        "arrived_since": listing(arrived),
        "open_items": con.execute("SELECT count(*) FROM open_items WHERE status = 'open' AND " + _NOT_HANDOVER + " AND " + not_hidden("item_id")).fetchone()[0],
        "open_items_raised_since": listing(pick("open_items", "item_id", "text, status", m["raised"])),
        "open_items_closed_since": listing(pick("open_items", "item_id", "text", m["closed"])),
        "marks_waiting_for_your_reading": listing(_marks_waiting(con)),
    }

    from . import tables
    pending.update(tables.pending(con))            # discovery clocks the lane proposed that wait for the person's tick
    notes_new = pick("notes", "note_id", "kind, title", m["notes_new"])
    notes_changed = pick("notes", "note_id", "kind, status, title, why", m["notes_changed"])
    memories_new = sum(1 for n in notes_new if n["kind"] == "memory")
    if not include_memories:
        notes_new = [n for n in notes_new if n["kind"] != "memory"]
        notes_changed = [n for n in notes_changed if n["kind"] != "memory"]
    evidence = [e for e in pick("evidence_wanted", "item_id", "kind, state, title, why", m["evidence"]) if e["kind"] == "item"]
    drafts = pick("drafts", "draft_id", "status, title, why, front_id", m["drafts"])

    fronts = []
    moved_ids = set(m["notes_new"]) | set(m["notes_changed"]) | set(m["evidence"]) | set(m["drafts"])
    for f in con.execute("SELECT front_id, title, state FROM fronts WHERE kind = 'front' AND " + not_hidden("front_id") + " ORDER BY place"):
        fid = f["front_id"]
        on = {r[0] for r in con.execute("SELECT note_id FROM note_links_now WHERE target_id = ?", (fid,))}
        on |= {r[0] for r in con.execute("SELECT from_id FROM lane_links_now WHERE target_id = ?", (fid,))}
        on |= {d["draft_id"] for d in drafts if d["front_id"] == fid}
        what = [i for i in list(m["notes_new"]) + list(m["notes_changed"]) + list(m["evidence"]) + list(m["drafts"])
                if i in on and i in moved_ids and not is_hidden(con, i)]
        if not include_memories:
            what = [i for i in what if not con.execute("SELECT 1 FROM notes WHERE note_id = ? AND kind = 'memory'", (i,)).fetchone()]
        if (fid in m["fronts"] and not is_hidden(con, fid)) or what:
            fronts.append({"front_id": fid, "title": f["title"], "state": f["state"], "front_itself_changed": fid in m["fronts"],
                           "what_moved": list(dict.fromkeys(what))[:limit]})

    k = ",".join("'" + x + "'" for x in STALL_KINDS)
    stalled = [dict(r) for r in con.execute(f"SELECT note_id, kind, title, changed_at FROM notes WHERE status IN ('open','working') AND kind IN ({k}) "
                                            "AND changed_at <= ? AND " + not_hidden("note_id") + " ORDER BY changed_at", (cutoff,))]
    workbench = {
        "new_notes": listing(notes_new), "changed_notes": listing(notes_changed),
        "stalled": {**listing(stalled), "call": "For each: push it forward, park it, or call it a dead end?"},
        "evidence_wanted_changed": listing(evidence),
        "drafts_changed": listing([{k: v for k, v in d.items() if k != "front_id"} for d in drafts]),
    }
    from . import tables
    workbench.update(tables.workbench(con, m.get("tables", {}), listing, pick))
    if not include_memories:
        workbench["memories"] = (f"{_n(memories_new, 'new memory', 'new memories')} since last time; not listed. Ask to see them."
                                 if memories_new else "Not listed: memories come back when something read touches them.")

    soon = upcoming(con, within_days=clock_days, as_of=at)
    out = {"since": since, "since_said": say_day(dt.datetime.fromisoformat(since).date()), "last_given_to": last_by, "as_of": at,
           "entered_the_record": entered, "pending": pending, "fronts_moved": fronts, "workbench": workbench,
           "clocks": {"within_days": clock_days, "count": len(soon["clocks"]), "items": soon["clocks"],
                      "overdue": soon["overdue"], "no_plain_date": soon["no_plain_date"]["count"]},
           "what_this_is": ("The progress update since last time. The code counted these; say it in a few lines: what entered the record, "
                            "what's waiting, which fronts moved, what's new or stalled on the workbench (a one-line call for each stalled "
                            "note), and the clocks inside the window in both time zones. Memories are never listed unless asked.")}
    if mark:
        begin_write(con)
        try:
            audit(con, who, "progress", None, {"from_seq": seq, "from": since, "to": at, "to_seq": head})
            # Only as far as what was read: anything written while this update was being put together comes next time
            # (the outside review's B5).
            set_meta(con, BOOKMARK, json.dumps({"at": at, "seq": head, "by": who}))
            con.commit()
        except Exception:
            con.rollback()
            raise
        out["bookmark"] = "Moved to now; the next progress update starts here."
    else:
        out["bookmark"] = "Not moved: this was a look only."
    return out


def render_progress(p: dict) -> str:
    L = [f"Progress since {p['since_said']}" + (f" (the last update, given to {p['last_given_to']})" if p.get("last_given_to") else "") + "."]
    e = p["entered_the_record"]
    L.append("")
    L.append(f"Entered the record: {e['total']}")
    for key, one, many, fmt in (("facts_ticked", "fact ticked", "facts ticked", lambda x: f"{x['fact_id']} {x['title'][:90]}"),
                                ("statements_settled", "statement settled", "statements settled", lambda x: f"{x['statement_id']} of {x['given_by']}"),
                                ("documents_taken_in", "document taken in", "documents taken in", lambda x: f"{x['doc_id']} {x['file_name'][:80]} ({x['pages']} pages)"),
                                ("letters_ticked_in", "letter ticked in", "letters ticked in", lambda x: f"{x['corr_id']} {x['date_text']} {x['parties'][:60]}"),
                                ("clocks_ticked_in", "clock ticked in", "clocks ticked in", lambda x: f"{x['clock_id']} {x['label'][:70]}: {x['due_text']}"),
                                ("contradictions_ticked_in", "contradiction ticked in", "contradictions ticked in", lambda x: f"{x['d_id']} {x['title'][:90]}"),
                                ("changes_ticked", "change ticked", "changes ticked",
                                 lambda x: f"{x['row_id']} is now version {x['version']}: {x['why'][:90]}")):
        if e[key]["count"]:
            L.append(f"  {_n(e[key]['count'], one, many)}:")
            L += [f"    {fmt(x)}" for x in e[key]["items"]]
    pe = p["pending"]
    L.append("")
    L.append(pe["record_behind"] or "Nothing waiting: the tray is empty and no proposals wait for a tick.")
    if pe["arrived_since"]["count"]:
        L.append(f"  Arrived since: " + ", ".join(f"{x['doc_id']} {x['file_name'][:50]}" for x in pe["arrived_since"]["items"]))
    if pe["marks_waiting_for_your_reading"]["count"]:
        L.append(f"  Marks waiting for your reading: " + ", ".join(x["stamp"] for x in pe["marks_waiting_for_your_reading"]["items"]))
    L.append(f"  Open items: {pe['open_items']}" + (f" ({pe['open_items_raised_since']['count']} raised since, {pe['open_items_closed_since']['count']} closed)"
                                                     if pe["open_items_raised_since"]["count"] or pe["open_items_closed_since"]["count"] else ""))
    L.append("")
    L.append(f"Fronts that moved: {len(p['fronts_moved'])}")
    for f in p["fronts_moved"]:
        L.append(f"  {f['front_id']} {f['title']} [{f['state']}]" + (" (the front itself changed)" if f["front_itself_changed"] else "")
                 + (f": {', '.join(f['what_moved'][:8])}" if f["what_moved"] else ""))
    w = p["workbench"]
    L.append("")
    L.append(f"Workbench: {w['new_notes']['count']} new notes, {w['changed_notes']['count']} changed, {w['stalled']['count']} stalled"
             + (f"; {w['evidence_wanted_changed']['count']} evidence items changed" if w["evidence_wanted_changed"]["count"] else "")
             + (f"; {w['drafts_changed']['count']} drafts changed" if w["drafts_changed"]["count"] else "") + ".")
    for key, one, many, idcol in (("docket_changed", "docket entry", "docket entries", "docket_id"), ("discovery_changed", "discovery item", "discovery items", "discovery_id"),
                                  ("authorities_changed", "authority", "authorities", "authority_id")):
        if w.get(key, {}).get("count"):
            L.append(f"  {_n(w[key]['count'], one, many)} changed: " + ", ".join(x[idcol] for x in w[key]["items"][:8]))
    if w.get("costs_changed", {}).get("count"):
        L.append(f"  {_n(w['costs_changed']['count'], 'cost', 'costs')} changed")
    if pe.get("discovery_clocks_proposed"):
        L.append(f"  {_n(pe['discovery_clocks_proposed'], 'discovery clock')} proposed, waiting for your tick")
    for x in w["new_notes"]["items"]:
        L.append(f"  new {x['note_id']} [{x['kind']}] {x['title'][:80]}")
    for x in w["stalled"]["items"]:
        L.append(f"  stalled {x['note_id']} [{x['kind']}] {x['title'][:70]} (last changed {x['changed_at'][:10]})")
    if isinstance(w.get("memories"), str):
        L.append(f"  {w['memories']}")
    c = p["clocks"]
    L.append("")
    L.append(f"Clocks inside {c['within_days']} days: {c['count']}" + (f" ({c['no_plain_date']} more have no plain date: read them as written)" if c["no_plain_date"] else ""))
    for x in c["items"]:
        L.append(f"  {x['clock_id']} {x['label'][:60]}: {x['in_first_zone']}" + (f" / {x['in_second_zone']}" if x.get("in_second_zone") else "")
                 + f" ({_n(x['days_to_go'], 'day')})")
    L.append("")
    L.append(p["bookmark"])
    return "\n".join(L)


def render_register(r: dict) -> str:
    """The open register as plain lines. Every list says when it's cut short (the outside review's C27: this crashed once
    the lists began saying so)."""
    more = lambda part: [f"  ({part['more']})"] if part.get("more") else []
    L = [r["footer"], ""]
    a = r["arrived_not_taken_in"]
    L.append(f"Arrived, not taken in ({a['from']}): {a['count']}")
    L += [f"  {x['doc_id']} {x['file'][:80]} ({x['state']})" for x in a["items"]] + more(a)
    u = r["drafted_not_sent"]
    L.append(f"Drafted, not sent ({u['from']}): {u['count']}")
    L += [f"  {x['draft_id']} [{x['kind']}] {x['title'][:80]}" for x in u["items"]] + more(u)
    d = r["live_defects"]
    L.append(f"Live defects ({d['from']}): {d['count']}")
    L += [f"  {x['d_id']} {x['title'][:90]}" for x in d["items"]] + more(d)
    for key, name in (("contradictions_to_sort", "Contradictions to sort"), ("contradictions_in_their_evidence", "Contradictions in their evidence"),
                      ("contradictions_in_the_courts_papers", "Contradictions in the court's papers")):
        t = r.get(key)
        if t:
            L.append(f"{name} ({t['from']}): {t['count']}")
            L += [f"  {x['d_id']} {x['title'][:90]}" for x in t["items"]] + more(t)
    key = next(k for k in r if k.startswith("clocks_inside_"))
    c = r[key]
    L.append(f"Clocks inside {key.split('_')[2]} days ({c['from']}): {c['count']}")
    L += [f"  {x['clock_id']} {x['label'][:60]}: {x['in_first_zone']}" + (f" / {x['in_second_zone']}" if x.get("in_second_zone") else "")
          for x in c["items"]]
    o = r.get("overdue_clocks")
    if o and (o["count"] or o["older_still_open"]):
        L.append(f"Overdue ({o['from']}): {o['count']}" + (f"; {o['older_still_open']} older still open" if o["older_still_open"] else ""))
        L += [f"  {x['clock_id']} {x['label'][:60]}: {x['in_first_zone']} ({_n(x['days_overdue'], 'day')} ago)" for x in o["items"]] + more(o)
    if r["clocks_with_no_plain_date"]:
        L.append(f"  ({r['clocks_with_no_plain_date']} clocks have no plain date: read them as written with 'arepo open K…'.)")
    w = r["with_you"]
    L.append(f"With you ({w['from']}): {w['count']}")
    L += [f"  {x['item_id']} {x['text'][:90]}" for x in w["open_items"]["items"]] + more(w["open_items"])
    L += [f"  mark on {x['stamp']}: {x['mark_status']}" for x in w["marks_waiting_for_your_reading"]["items"]]
    L += more(w["marks_waiting_for_your_reading"])
    return "\n".join(L)
