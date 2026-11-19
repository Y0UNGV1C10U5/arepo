"""The docket: one row per entry in the court's register of actions (format 12, part PA).

A docket row is workbench-class, built like evidence wanted on arepo.lanes: it changes only by adding a version, every version is kept
and its fingerprint is in the log, and nothing in the record may cite it as proof. It POINTS at the record and is not a fact:

  doc_id          the paper the entry is about: a document in the record (never one still in the intake tray)
  first/last_stamp  pages of that paper where the entry starts and ends: each must be a page of doc_id
  register_stamp  the page of a register copy (a portal read taken in through `arepo arrive`) that shows this line
  state           worked out on write: a paper in the record -> 'paper held'; none -> 'paper not held', unless the person says
                  'no paper'. 'set aside' (out of play) is Andy's: only the command line, which the guard puts to him, writes it.

Every entry needs doc_id or register_stamp; a 'no paper' entry still needs its register page (the schema says so too). The court's own
entry number (roa_no) is unique when set. The module writes nothing in the record and never touches a clock.

Taking a row out of view, and an erase, are registered in arepo.hidden and arepo.erase (P0). The docket-load log line carries only ids
and fingerprints: never an entry's words, so an erase leaves nothing of them in the log."""
from __future__ import annotations

import csv
import hashlib
import io
import os
import sqlite3
from typing import Optional

from .. import lanes, sight
from ..db import ArepoError, audit, begin_write, next_id
from ..hidden import is_hidden, not_hidden, refuse_if_hidden
from ..lanes import CLEAR, DOCKET

LANE = DOCKET
KINDS = ("filing", "order", "minute order", "notice", "hearing set", "judgment", "proof of service", "other", "not sorted")
STATES = ("paper held", "paper not held", "no paper", "set aside")
FIELDS = LANE.fields
REQUIRED = ("filed_on", "entry_text")
BATCH = 100                  # the most entries one plug call adds (the same limit as proposals.BATCH)
LOOKS_LIKE = "Docket entries look like DK12; 'arepo docket' lists them."
LINKABLE = ("clock", "letter", "front", "draft", "note", "evidence wanted", "ruling", "decision owed", "contradiction",
            "discovery item", "authority", "cost")
NOT_A_FACT = "The docket: a working record: kept and checked, not a fact. Nothing in the record may cite it as proof."
NEED_PAPER = ("A docket entry needs the paper it is about (doc_id: a document in the record) or the register page that shows it "
              "(register_stamp). An entry marked 'no paper' still needs its register_stamp.")


# --------------------------------------------------------------------------------------------------------- the rules
def _s(v):
    """A cell as text: stripped, and None when empty."""
    v = lanes.clean(v)
    return v if v is None or isinstance(v, str) else str(v)


def _norm(roa) -> str:
    return " ".join((roa or "").split()).casefold()


def _page(con, stamp: str):
    r = con.execute("SELECT p.stamp, p.doc_id, p.page_num, d.status FROM pages p JOIN documents d ON d.doc_id = p.doc_id WHERE p.stamp = ?", (stamp,)).fetchone()
    if not r:
        raise ArepoError(f"{stamp} isn't a page stamp in the record.")
    refuse_if_hidden(con, stamp)
    return r


def _paper(con, doc_id: str):
    d = con.execute("SELECT doc_id, status FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
    if not d:
        raise ArepoError(f"{doc_id} isn't a document in this record.")
    refuse_if_hidden(con, doc_id)
    if d["status"] != "in record":
        raise ArepoError(f"{doc_id} is still in the intake tray, unread: nothing can rest on it until intake finishes.")
    return d


def _resolve(con, v: dict, *, own_id=None, requested=None, previous=None, allow_aside=False) -> dict:
    """The row's final words for the versioned fields, or a plain refusal. v holds the fields as they would stand; requested is the
    state the person asked for (None: work it out); previous is the state it has now (None for a new entry)."""
    for k in FIELDS:        # words are text: not a list, a number or a dict (Python's text of it would be stored as the court's words), and no lone surrogate
        x = v.get(k)
        if x is not None and not isinstance(x, str):
            raise ArepoError(f"{k} must be text (the register's own words), not {type(x).__name__}.")
        if isinstance(x, str):
            try:
                x.encode("utf-8")
            except UnicodeEncodeError:
                raise ArepoError(f"{k} holds a character that can't be written down (a broken half of a pair). Take it out or re-copy the words.") from None
    f = {k: _s(v.get(k)) for k in FIELDS}
    f["entry_kind"] = f["entry_kind"] or "not sorted"
    if v.get("entry_text") is not None:
        f["entry_text"] = str(v["entry_text"]).strip() or None
    if not f["entry_text"]:
        raise ArepoError("Give the register's words for the entry, exactly as the register has them.")
    from ..clocks import check_date
    f["filed_on"] = check_date(f["filed_on"] or "", "The filed-on date")
    if f["entry_kind"] not in KINDS:
        raise ArepoError(f"An entry's kind is one of: {', '.join(KINDS)}.")
    if not (f["doc_id"] or f["register_stamp"]):
        raise ArepoError(NEED_PAPER)
    if f["roa_no"]:
        for rid, roa in con.execute("SELECT docket_id, roa_no FROM docket WHERE roa_no IS NOT NULL"):
            if rid != own_id and _norm(roa) == _norm(f["roa_no"]):
                raise ArepoError(f"The court's entry number {f['roa_no']} is already "
                                 + ("used by an entry that was taken out of view." if is_hidden(con, rid) else f"{rid}."))
    paper = _paper(con, f["doc_id"]) if f["doc_id"] else None
    first = last = None
    for col in ("first_stamp", "last_stamp"):
        if f[col]:
            page = _page(con, f[col])
            if not f["doc_id"]:
                raise ArepoError(f"{f[col]} is a page of {page['doc_id']}: give the doc_id it belongs to.")
            if page["doc_id"] != f["doc_id"]:
                raise ArepoError(f"{f[col]} is a page of {page['doc_id']}, not of {f['doc_id']}.")
            first, last = (page, last) if col == "first_stamp" else (first, page)
    if first and last and first["page_num"] > last["page_num"]:
        raise ArepoError(f"{f['first_stamp']} starts after {f['last_stamp']}: the first page comes first.")
    if f["register_stamp"]:
        page = _page(con, f["register_stamp"])
        if page["status"] != "in record":
            raise ArepoError(f"{f['register_stamp']} is a page of {page['doc_id']}, which is still in the intake tray, unread.")
    f["state"] = _state(paper, requested, previous, allow_aside)
    return f


def _state(paper, requested, previous, allow_aside) -> str:
    if requested is not None and requested not in STATES:
        raise ArepoError(f"A docket entry's state is one of: {', '.join(STATES)}.")
    if requested == "set aside":
        if not allow_aside:
            raise ArepoError("A new entry can't start set aside: it is added as held or not held, and only Andy's yes sets one aside.")
        return "set aside"
    if requested is None and previous == "set aside":
        return "set aside"
    if paper:
        if requested not in (None, "paper held"):
            raise ArepoError(f"This entry has a paper in the record ({paper['doc_id']}), so it is 'paper held'; it can't be '{requested}'.")
        return "paper held"
    if requested == "paper held":
        raise ArepoError("The entry names no document, so it can't be 'paper held'. Name the document (doc_id) first.")
    return requested or ("no paper" if previous == "no paper" else "paper not held")


def _link(con, rid: str, links, who: str) -> list:
    """Hang the entry on things it relates to (a clock it sets, a letter, a front, a draft it answers, a discovery row)."""
    from ..notes import what_is
    targets = [t.strip() for t in links or [] if t and t.strip()]
    for t in targets:
        if t == rid:
            raise ArepoError("An entry can't be linked to itself.")
        kind = what_is(con, t)
        if kind == "docket entry":
            raise ArepoError(f"Can't link {t}: another docket entry.")
        if kind not in LINKABLE:
            raise ArepoError(f"Can't link {t}: it isn't something a docket entry hangs on (a clock, letter, front, draft, discovery item or the like). "
                             "Its paper goes in doc_id, first_stamp, last_stamp or register_stamp.")
        refuse_if_hidden(con, t)
    added = lanes.link(con, rid, targets, who)
    if added:
        audit(con, who, "docket-link", rid, {"targets": added})
    return added


def _index(con, rid: str) -> None:
    from .. import search
    search.reindex(con, rid)


# ------------------------------------------------------------------------------------------------------ add and update
def add_entry(con: sqlite3.Connection, *, entry_text: str, filed_on: str, who: str, roa_no=None, entry_kind=None, party=None, doc_id=None,
              first_stamp=None, last_stamp=None, register_stamp=None, state=None, came_from=None, links=(), why: str = "filed",
              commit: bool = True) -> str:
    """Add one entry to the docket. Returns its id (DK#). Every refusal leaves nothing behind."""
    who = (who or "").strip()
    if not who:
        raise ArepoError("Say who is adding the entry: a person's name, or the AI's.")
    begin_write(con)
    try:
        f = _resolve(con, dict(entry_text=entry_text, filed_on=filed_on, roa_no=roa_no, entry_kind=entry_kind, party=party, doc_id=doc_id,
                               first_stamp=first_stamp, last_stamp=last_stamp, register_stamp=register_stamp, came_from=came_from),
                     requested=_s(state))
        rid = next_id(con, "docket", "docket_id", "DK")
        lanes.insert(con, LANE, rid, f, who=who, why=(why or "").strip() or "filed")
        _link(con, rid, links, who)
        _index(con, rid)
        if commit:
            con.commit()
        return rid
    except Exception:
        if commit:
            con.rollback()
        raise


def update_entry(con: sqlite3.Connection, docket_id: str, *, who: str, why: str, entry_text=None, filed_on=None, roa_no=None, entry_kind=None,
                 party=None, doc_id=None, first_stamp=None, last_stamp=None, register_stamp=None, state=None, came_from=None, add_links=(),
                 commit: bool = True, ticked: bool = False) -> dict:
    """Change an entry by adding a version. A field left out stays; an empty string empties an optional one. Setting an entry aside is
    Andy's yes (ticked=True is the command line, which the guard puts to him); bringing one back into play is not held up."""
    who, why = lanes.who_why(who, why, "changing the entry")
    state = _s(state)
    begin_write(con)
    try:
        old = lanes.must_get(con, LANE, docket_id, LOOKS_LIKE)
        if state == "set aside" and old["state"] != "set aside" and not ticked:
            sight.refuse("Setting an entry aside", docket_id,
                         f"arepo docket-edit {docket_id} --state \"set aside\" --who \"Andy\" --why {sight.quoted(why)}")
        given = dict(entry_text=entry_text, filed_on=filed_on, roa_no=roa_no, entry_kind=entry_kind, party=party, doc_id=doc_id,
                     first_stamp=first_stamp, last_stamp=last_stamp, register_stamp=register_stamp, came_from=came_from)
        merged = {k: old[k] for k in FIELDS}
        for k, val in given.items():
            if val is None:
                continue
            if isinstance(val, str) and not val.strip():
                if k in REQUIRED or k == "entry_kind":
                    raise ArepoError("The register's words and the filed-on date can't be emptied." if k in REQUIRED else "An entry always has a kind.")
                merged[k] = None
            else:
                merged[k] = val
        f = _resolve(con, merged, own_id=docket_id, requested=state, previous=old["state"], allow_aside=ticked)
        changes = {k: (CLEAR if f[k] is None else f[k]) for k in FIELDS if f[k] != old[k]}
        version = lanes.update(con, LANE, docket_id, changes, who=who, why=why) if changes else None
        if version:
            _index(con, docket_id)
        added = _link(con, docket_id, add_links, who) if add_links else []
        if not version and not added:
            raise ArepoError(f"Nothing to change in {docket_id}: give new words, a new paper, a new state, or a link.")
        if commit:
            con.commit()
        row = lanes.get(con, LANE, docket_id)
        return {"docket_id": docket_id, "version": row["version"], "state": row["state"], "links_added": added,
                "message": f"{docket_id} is now {row['state']}. Every earlier version is kept. A working record, not a fact."}
    except Exception:
        if commit:
            con.rollback()
        raise


# ----------------------------------------------------------------------------------------------------------- bulk, CSV
def _prepare(con, rows: list, noun: str, *, line_of=lambda i: i + 1) -> list:
    """Check every row (the same checks as a single add, plus the court number against the rest of the batch) and give back each one's
    final words, or refuse naming every row that is wrong. Nothing is written."""
    final, errors, seen = [], [], {}
    for i, r in enumerate(rows):
        unknown = [k for k in r if k not in FIELDS]
        try:
            if unknown:
                raise ArepoError(f"unknown field {', '.join(unknown)}. The fields are: {', '.join(FIELDS)}.")
            roa = _s(r.get("roa_no"))
            if roa and _norm(roa) in seen:
                raise ArepoError(f"the court's entry number {roa} is already {noun.lower()} {line_of(seen[_norm(roa)])} of this batch.")
            if roa:
                seen[_norm(roa)] = i
            final.append(_resolve(con, r, requested=_s(r.get("state"))))
        except ArepoError as e:
            errors.append(f"{noun} {line_of(i)}: {e}")
    if errors:
        raise ArepoError(" ".join(errors))
    return final


def _write_many(con, final: list, who: str, why: str, extra: dict) -> dict:
    ids, shas, stamps, states = [], {}, {}, {}
    for f in final:
        rid = next_id(con, "docket", "docket_id", "DK")
        lanes.insert(con, LANE, rid, f, who=who, why=why, log=False)
        row = lanes.get(con, LANE, rid)
        shas[rid], stamps[rid] = lanes.version_sha(LANE, row), lanes.row_stamp(row)
        states[f["state"]] = states.get(f["state"], 0) + 1
        ids.append(rid)
    for rid in ids:
        _index(con, rid)
    # only ids and fingerprints: the log keeps this line for good, so no entry's words may be in it
    audit(con, who, "docket-load", None, {"count": len(ids), **extra, "sha256": shas, "stamps": stamps})
    return {"added": ids, "states": states}


def add_entries(con: sqlite3.Connection, entries: list, *, who: str, why: str = "added with others in one call", commit: bool = True) -> dict:
    """Add several entries: all of them or none, at most 100. Every wrong entry is named in the one refusal."""
    who = (who or "").strip()
    if not who:
        raise ArepoError("Say who is adding the entries: a person's name, or the AI's.")
    if not entries:
        raise ArepoError("Nothing to add: give at least one entry.")
    if len(entries) > BATCH:
        raise ArepoError(f"{len(entries)} at once is more than {BATCH}: send them in parts. Nothing was added.")
    begin_write(con)
    try:
        try:
            final = _prepare(con, [dict(e) for e in entries], "Entry")
        except ArepoError as e:
            raise ArepoError(f"{e} Nothing was added.") from None
        out = _write_many(con, final, who, why, {})
        if commit:
            con.commit()
        return out
    except Exception:
        if commit:
            con.rollback()
        raise


def _read_csv(path: str) -> tuple:
    if not os.path.isfile(path):
        raise ArepoError(f"The file {path} isn't there.")
    raw = open(path, "rb").read()
    try:
        rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline="")))
    except (UnicodeDecodeError, csv.Error) as e:
        raise ArepoError(f"The file can't be read as a UTF-8 CSV ({e}). Nothing was recorded.") from None
    if not rows:
        raise ArepoError("The CSV file is empty: it needs a header line naming the columns, then one line per entry. Nothing was recorded.")
    header = [h.strip().lower() for h in rows[0]]
    dup = sorted({h for h in header if header.count(h) > 1})
    if dup:
        raise ArepoError(f"The CSV names the column {', '.join(dup)} twice. Nothing was recorded.")
    bad = [h for h in header if h not in FIELDS]
    if bad:
        raise ArepoError(f"The CSV has columns that aren't docket fields: {', '.join(bad)}. The columns are: {', '.join(FIELDS)}. Nothing was recorded.")
    missing = [h for h in REQUIRED if h not in header]
    if missing:
        raise ArepoError(f"The CSV has no {', '.join(missing)} column. Every entry needs {' and '.join(REQUIRED)}. Nothing was recorded.")
    lines = [(n, r) for n, r in enumerate(rows[1:], start=2) if any(c.strip() for c in r)]
    if not lines:
        raise ArepoError("The CSV has no entries under its header. Nothing was recorded.")
    for n, r in lines:          # a comma inside the court's words, unquoted, would cut them and slide the rest along: refuse, never guess
        if len(r) != len(header):
            raise ArepoError(f"Line {n} of the CSV has {len(r)} cells but the header names {len(header)} columns. A comma inside the "
                             "court's words needs the words in double quotes. Nothing was recorded.")
    entries = [{h: (c.strip() or None) for h, c in zip(header, r)} for _, r in lines]
    return entries, [n for n, _ in lines], hashlib.sha256(raw).hexdigest()


def load_csv(con: sqlite3.Connection, path: str, *, who: str, dry_run: bool = False, commit: bool = True) -> dict:
    """Load the court's register from a CSV (a header naming the fields, one line per entry): all of it or none. The dry run goes
    through exactly the same steps as the real run (every check, every write, the same numbers) and then puts it all back, so the two
    answers are the same."""
    who = (who or "").strip()
    if not who:
        raise ArepoError("Say who is loading the register: a person's name, or the AI's.")
    entries, lines, csv_sha = _read_csv(path)
    started = not con.in_transaction
    begin_write(con)
    try:
        con.execute("SAVEPOINT docket_load")
        try:
            final = _prepare(con, entries, "Line", line_of=lambda i: lines[i])
        except ArepoError as e:
            raise ArepoError(f"{e} Nothing was recorded.") from None
        out = _write_many(con, final, who, "loaded from the court's register (a CSV file)", {"csv_sha256": csv_sha})
        report = {"dry_run": bool(dry_run), "entries": len(final), "added": out["added"], "states": out["states"], "csv_sha256": csv_sha}
        if dry_run:
            con.execute("ROLLBACK TO docket_load")
        con.execute("RELEASE docket_load")
        if started:
            con.rollback() if dry_run else (con.commit() if commit else None)
        return report
    except Exception:
        if started:
            con.rollback()
        elif con.in_transaction:
            try:
                con.execute("ROLLBACK TO docket_load")
                con.execute("RELEASE docket_load")
            except sqlite3.Error:
                pass
        raise


# ------------------------------------------------------------------------------------------------------------- reading
def list_docket(con: sqlite3.Connection, state: str = "all", from_date: Optional[str] = None, to_date: Optional[str] = None) -> dict:
    """The entries in date order. state: all (the default: nothing is left out), live (all but set aside), or one state."""
    from ..clocks import check_date
    state = (state or "all").strip().lower()
    if state not in ("all", "live") + STATES:
        raise ArepoError(f"A docket entry's state is one of: {', '.join(STATES)} (or live, or all).")
    sql = ("SELECT docket_id, roa_no, filed_on, entry_kind, entry_text, party, state, doc_id, first_stamp, last_stamp, register_stamp, version "
           "FROM docket WHERE " + not_hidden("docket_id"))
    args = []
    if state == "live":
        sql += " AND state != 'set aside'"
    elif state != "all":
        sql += " AND state = ?"
        args.append(state)
    if from_date:
        sql += " AND filed_on >= ?"
        args.append(check_date(from_date, "The from date"))
    if to_date:
        sql += " AND filed_on <= ?"
        args.append(check_date(to_date, "The to date"))
    rows = [dict(r) for r in con.execute(sql + " ORDER BY filed_on, CAST(roa_no AS INTEGER), roa_no, docket_id", args)]
    counts = {s: c for s, c in con.execute("SELECT state, count(*) FROM docket WHERE " + not_hidden("docket_id") + " GROUP BY state")}
    return {"shown": state, "counts": counts, "entries": rows,
            "note": "The court's register of actions as kept here: a working record, kept and checked, not a fact. Every entry shows the paper it points at; "
                    "open one to read it. What it rests on in the record is what proves anything."}


def open_one(con: sqlite3.Connection, row_id: str, history: bool = False) -> dict:
    from ..notes import what_is
    row = lanes.must_get(con, LANE, row_id, LOOKS_LIKE)
    out = {k: row[k] for k in row.keys()}
    out["paper"] = None
    if row["doc_id"]:
        d = con.execute("SELECT file_name, status FROM documents WHERE doc_id = ?", (row["doc_id"],)).fetchone()
        out["paper"] = {"doc_id": row["doc_id"], "in_the_record": bool(d and d["status"] == "in record"), "file_name": d["file_name"] if d else None}
    out["links"] = [{"id": r[0], "is": "(taken out of view)" if is_hidden(con, r[0]) else what_is(con, r[0]) or "missing"}
                    for r in con.execute("SELECT target_id FROM lane_links_now WHERE from_id = ? ORDER BY added_at, target_id", (row_id,))]
    out["versions"] = lanes.versions(con, LANE, row_id, history=history)
    out["note"] = NOT_A_FACT
    return out


# -------------------------------------------------------------------------------------------------- the four-tables hooks
def problems(con: sqlite3.Connection) -> list:
    """What is wrong with the docket, for the check (blocking). The versions and the log are compared by the check itself (it loops lanes)."""
    from ..clocks import check_date
    out = []
    docs = {r[0]: r[1] for r in con.execute("SELECT doc_id, status FROM documents")}
    pages = {r[0]: (r[1], r[2]) for r in con.execute("SELECT stamp, doc_id, page_num FROM pages")}
    roas = {}
    for r in con.execute("SELECT * FROM docket ORDER BY docket_id"):
        i = r["docket_id"]
        if not (r["doc_id"] or r["register_stamp"]):
            out.append(f"{i} names neither a paper (doc_id) nor a register page (register_stamp): each docket entry must point at the record.")
        resolves = False
        if r["doc_id"]:
            if r["doc_id"] not in docs:
                out.append(f"{i} names {r['doc_id']}, which isn't a document in the record.")
            elif docs[r["doc_id"]] != "in record":
                out.append(f"{i} names {r['doc_id']}, which is still in the intake tray (not a document in the record yet).")
            else:
                resolves = True
        found = {}
        for col in ("first_stamp", "last_stamp", "register_stamp"):
            s = r[col]
            if not s:
                continue
            if s not in pages:
                out.append(f"{i}: {col} {s} isn't a page in the record.")
                continue
            found[col] = pages[s]
            if col != "register_stamp":
                if not r["doc_id"]:
                    out.append(f"{i}: {col} {s} is given with no doc_id.")
                elif pages[s][0] != r["doc_id"]:
                    out.append(f"{i}: {col} {s} is a page of {pages[s][0]}, not of {r['doc_id']}.")
            elif docs.get(pages[s][0]) != "in record":
                out.append(f"{i}: register_stamp {s} is a page of {pages[s][0]}, which isn't a document in the record.")
        a, b = found.get("first_stamp"), found.get("last_stamp")
        if a and b and a[0] == b[0] and a[1] > b[1]:
            out.append(f"{i}: first_stamp {r['first_stamp']} starts after last_stamp {r['last_stamp']}.")
        if r["state"] != "set aside":
            if resolves and r["state"] != "paper held":
                out.append(f"{i} is marked {r['state']}, but it names {r['doc_id']}, a document in the record: it should be paper held.")
            elif not resolves and r["state"] == "paper held":
                out.append(f"{i} is marked paper held, but it names no document in the record: it should be paper not held or no paper.")
        try:
            check_date(r["filed_on"], "filed_on", stored=True)
        except ArepoError:
            out.append(f"{i}: filed_on {r['filed_on']} isn't a real calendar day.")
        if r["roa_no"]:
            roas.setdefault(_norm(r["roa_no"]), []).append((i, r["roa_no"].strip()))
    for rows in roas.values():
        if len(rows) > 1:
            out.append(f"{' and '.join(x[0] for x in rows)} both carry the court's entry number {rows[0][1]}: the number is unique.")
    return out


def counts(con: sqlite3.Connection) -> dict:
    """Things to know for the check: entries, those whose paper isn't held, hearings set with no clock linked. {} for an empty docket."""
    n = con.execute("SELECT count(*) FROM docket WHERE " + not_hidden("docket_id")).fetchone()[0]
    if not n:
        return {}
    out = {"entries": n}
    for key, sql in (("paper not held", "SELECT count(*) FROM docket WHERE state = 'paper not held'"),
                     ("set aside", "SELECT count(*) FROM docket WHERE state = 'set aside'"),
                     ("hearing set with no clock linked",
                      "SELECT count(*) FROM docket WHERE entry_kind = 'hearing set' AND state != 'set aside' AND NOT EXISTS "
                      "(SELECT 1 FROM lane_links_now l JOIN clocks c ON c.clock_id = l.target_id WHERE l.from_id = docket.docket_id)")):
        c = con.execute(sql + " AND " + not_hidden("docket_id")).fetchone()[0]
        if c:
            out[key] = c
    return out


def summary(con: sqlite3.Connection) -> dict:
    """For session start: how many entries, how many whose paper isn't held, and the latest filed date."""
    r = con.execute("SELECT count(*), sum(state = 'paper not held'), max(filed_on) FROM docket WHERE " + not_hidden("docket_id")).fetchone()
    return {"entries": r[0], "paper_not_held": r[1] or 0, "latest_filed_on": r[2]}


def moved(con, rows) -> dict:
    ids = []
    for action, obj, d in rows:
        if action in ("docket-add", "docket-edit", "docket-link"):
            ids.append(obj)
        elif action == "docket-load":
            ids += list((d.get("sha256") or {}).keys())
    return {"docket": ids} if ids else {}


def workbench(con, moved_by_bucket, listing, pick) -> dict:
    ids = (moved_by_bucket or {}).get("docket")
    if not ids:
        return {}
    return {"docket_changed": listing(pick("docket", "docket_id", "entry_kind, state, filed_on, roa_no, why", ids))}


# ----------------------------------------------------------------------------------------------------------- the plug
_list, _add, _add_many, _update, _open = list_docket, add_entry, add_entries, update_entry, open_one      # the plug's tools reuse these names


def register_tools(server, tool, run, log) -> None:
    from ..plug import PAGED, _page as _paged

    @tool(description="The docket: the court's register of actions, one entry per line, in date order. state: all (the default: nothing is left out), live (all but set aside), paper held, paper not held, no paper or set aside. from_date, to_date: YYYY-MM-DD. Each entry shows the paper it points at in the record. A working record, kept and checked: not a fact." + PAGED)
    def list_docket(state: str = "all", from_date: Optional[str] = None, to_date: Optional[str] = None, offset: int = 0) -> dict:
        return _paged(run(lambda con: _list(con, state, from_date, to_date)), offset, "list_docket", "entries")

    @tool(description="Read one docket entry (DK12) in full: the register's words, the paper it points at and whether it is in the record, its links and its versions. history=True gives the words of every earlier version.")
    def open_docket_entry(docket_id: str, history: bool = False) -> dict:
        return run(lambda con: _open(con, docket_id, history))

    @tool(description="Add one entry to the docket (only the Record and court lane does). entry_text: the register's words, exactly as written. filed_on: YYYY-MM-DD. Each entry needs doc_id (the paper it is about: a document already in the record, not one in the intake tray) or register_stamp (the page of a register copy that shows the line); an entry with no paper still needs register_stamp. first_stamp and last_stamp: pages of doc_id where it starts and ends. roa_no: the court's own entry number, unique. entry_kind: filing, order, minute order, notice, hearing set, judgment, proof of service, other, not sorted (the default). party: who filed it, as the register says. state: worked out for you (paper held when doc_id is in the record, else paper not held); say 'no paper' if the court put none behind it. Setting an entry aside is Andy's yes and is refused here. links: clocks, letters, fronts, drafts or discovery rows it relates to. filed_by: your name.")
    def add_docket_entry(entry_text: str, filed_on: str, filed_by: str, roa_no: Optional[str] = None, entry_kind: str = "not sorted",
                         party: Optional[str] = None, doc_id: Optional[str] = None, first_stamp: Optional[str] = None, last_stamp: Optional[str] = None,
                         register_stamp: Optional[str] = None, state: Optional[str] = None, came_from: Optional[str] = None,
                         links: Optional[list[str]] = None) -> dict:
        def _a(con):
            rid = _add(con, entry_text=entry_text, filed_on=filed_on, who=filed_by, roa_no=roa_no, entry_kind=entry_kind, party=party, doc_id=doc_id,
                       first_stamp=first_stamp, last_stamp=last_stamp, register_stamp=register_stamp, state=state, came_from=came_from, links=links or [])
            return {"docket_id": rid, "state": con.execute("SELECT state FROM docket WHERE docket_id = ?", (rid,)).fetchone()[0],
                    "message": f"Added {rid} to the docket. It's a working record, kept and checked, not a fact. Tell the person in one line."}
        return run(_a)

    @tool(description="Add several entries to the docket at once: entries is a list, each {entry_text, filed_on, roa_no, entry_kind, party, doc_id, first_stamp, last_stamp, register_stamp, state, came_from} as add_docket_entry takes them, at most 100. All are added or none, and the refusal names every entry that is wrong. filed_by: your name.")
    def add_docket_entries(entries: list[dict], filed_by: str) -> dict:
        def _a(con):
            out = _add_many(con, entries, who=filed_by)
            return {**out, "message": f"Added {len(out['added'])} entries to the docket. A working record, not a fact. Tell the person in one line."}
        return run(_a)

    @tool(description="Change a docket entry by adding a version: any of its fields (an empty string empties an optional one), or add_links. Naming a new doc_id works out its state again; a stamp must be a page of its doc_id. Setting an entry aside takes it out of play, so it is refused here and done only with the person's yes (rule 30); the refusal gives the command. why: what changed. Every earlier version is kept. filed_by: your name.")
    def update_docket_entry(docket_id: str, why: str, filed_by: str, entry_text: Optional[str] = None, filed_on: Optional[str] = None,
                            roa_no: Optional[str] = None, entry_kind: Optional[str] = None, party: Optional[str] = None, doc_id: Optional[str] = None,
                            first_stamp: Optional[str] = None, last_stamp: Optional[str] = None, register_stamp: Optional[str] = None,
                            state: Optional[str] = None, came_from: Optional[str] = None, add_links: Optional[list[str]] = None) -> dict:
        return run(lambda con: _update(con, docket_id, who=filed_by, why=why, entry_text=entry_text, filed_on=filed_on, roa_no=roa_no,
                                       entry_kind=entry_kind, party=party, doc_id=doc_id, first_stamp=first_stamp, last_stamp=last_stamp,
                                       register_stamp=register_stamp, state=state, came_from=came_from, add_links=add_links or []))


# ------------------------------------------------------------------------------------------------------- the command line
def _cmd_docket(a):
    from ..db import connect
    res = list_docket(connect(a.db), a.state, a.from_date, a.to_date)
    for e in res["entries"]:
        paper = e["doc_id"] or (f"register {e['register_stamp']}" if e["register_stamp"] else "")
        roa = f"no. {e['roa_no']}" if e["roa_no"] else ""
        print(f"{e['docket_id']:>6}  {e['filed_on']}  {roa:<8} [{e['state']}]  {e['entry_kind']}  {e['entry_text'][:90]}  {paper}")
    counts = ", ".join(f"{v} {k}" for k, v in sorted(res["counts"].items()))
    print(f"({counts + '. ' if counts else 'Nothing in the docket yet. '}A working record, kept and checked: not a fact. 'arepo open DK12' reads one.)")
    return 0


def _cmd_docket_add(a):
    from ..db import connect
    rid = add_entry(connect(a.db), entry_text=a.entry_text, filed_on=a.filed_on, who=a.who, roa_no=a.roa_no, entry_kind=a.kind, party=a.party,
                    doc_id=a.doc, first_stamp=a.first_stamp, last_stamp=a.last_stamp, register_stamp=a.register_stamp, state=a.state,
                    came_from=a.came_from, links=a.link or [])
    print(f"Added {rid} to the docket.")
    return 0


def _cmd_docket_load(a):
    from ..db import connect
    rep = load_csv(connect(a.db), a.csv, who=a.who, dry_run=a.dry_run)
    states = ", ".join(f"{v} {k}" for k, v in rep["states"].items())
    print((f"Dry run, nothing recorded. The file is sound: it would add {rep['entries']} entries ({states}), {rep['added'][0]} to {rep['added'][-1]}."
           if a.dry_run else f"Recorded {rep['entries']} entries ({states}), {rep['added'][0]} to {rep['added'][-1]}. Run 'arepo check' next."))
    return 0


def _cmd_docket_edit(a):
    from ..db import connect
    print(update_entry(connect(a.db), a.docket_id, who=a.who, why=a.why, entry_text=a.entry_text, filed_on=a.filed_on, roa_no=a.roa_no, entry_kind=a.kind,
                       party=a.party, doc_id=a.doc, first_stamp=a.first_stamp, last_stamp=a.last_stamp, register_stamp=a.register_stamp, state=a.state,
                       came_from=a.came_from, add_links=a.link or [], ticked=True)["message"])
    return 0


def add_parsers(sub, db_arg) -> None:
    s = sub.add_parser("docket", help="The docket: the court's register of actions, in date order (a working record, not a fact).")
    db_arg(s)
    s.add_argument("--state", default="all", choices=("all", "live") + STATES)
    s.add_argument("--from", dest="from_date", default=None, help="Only entries filed on or after this day (YYYY-MM-DD).")
    s.add_argument("--to", dest="to_date", default=None, help="Only entries filed on or before this day (YYYY-MM-DD).")
    s.set_defaults(fn=_cmd_docket)

    def fields(s, edit):
        s.add_argument("--entry-text", default=None, required=not edit, help="The register's words, exactly as written.")
        s.add_argument("--filed-on", default=None, required=not edit, help="YYYY-MM-DD.")
        s.add_argument("--roa-no", default=None, help="The court's own entry number (unique).")
        s.add_argument("--kind", default=None, help=f"One of: {', '.join(KINDS)}.")
        s.add_argument("--party", default=None)
        s.add_argument("--doc", default=None, help="The paper: a document in the record (DOC0007).")
        s.add_argument("--first-stamp", default=None)
        s.add_argument("--last-stamp", default=None)
        s.add_argument("--register-stamp", default=None, help="The page of a register copy that shows the line.")
        s.add_argument("--state", default=None, help="Worked out unless given: paper held, paper not held, no paper" + (" or set aside (Andy's yes)." if edit else "."))
        s.add_argument("--came-from", default=None)
        s.add_argument("--link", action="append", help="A clock, letter, front, draft or discovery row it relates to.")
        s.add_argument("--who", required=True)

    s = sub.add_parser("docket-add", help="Add one entry to the docket. It needs a paper (--doc) or a register page (--register-stamp).")
    db_arg(s)
    fields(s, edit=False)
    s.set_defaults(fn=_cmd_docket_add)

    s = sub.add_parser("docket-load", help="Load the court's register from a CSV file (a header naming the fields, one line per entry). All or nothing; --dry-run checks everything and records nothing.")
    db_arg(s)
    s.add_argument("--csv", required=True)
    s.add_argument("--who", required=True)
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=_cmd_docket_load)

    s = sub.add_parser("docket-edit", help="Change a docket entry (a new version; every earlier one is kept). Setting one aside takes it out of play: only with Andy's yes.")
    db_arg(s)
    s.add_argument("docket_id")
    s.add_argument("--why", required=True)
    fields(s, edit=True)
    s.set_defaults(fn=_cmd_docket_edit)
