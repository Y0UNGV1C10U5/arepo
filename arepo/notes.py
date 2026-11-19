"""The workbench: working notes, and settled statements.

Working notes hold strategy, theories, loose ideas, leads to chase, memories as they come back, observations, decisions and
their reasons, next steps, standing items, and summaries of what moved in a session. They are not part of the record: a note is never a fact, and a fact never cites a note. A note changes only by
adding a version, and every version is kept; the database enforces both.

A settled statement is a person's own account in their own words, as of the day they settle it. Only a person settles one, from
the command line; the plug can't. Statements are part of the record, and a fact tagged testimony can cite one."""
from __future__ import annotations

import hashlib
import re
import sqlite3

from .db import ArepoError, audit, begin_write, canonical, get_meta, next_id, now, stamp_sha
from . import lanes, sight
from .hidden import is_hidden, not_hidden, refuse_if_hidden
from .labels import add_label, label_of, with_labels

KINDS = ("strategy", "theory", "idea", "lead", "memory", "observation", "decision", "next step", "standing", "summary", "general")
STATUSES = ("open", "working", "parked", "dead end", "done", "in record", "merged")
LIVE = ("open", "working")               # the live view; parked, dead-end, done, in-record and merged notes are kept and searchable
NEEDS_NEXT_MOVE = ("strategy", "theory", "idea", "lead", "general")   # memories, observations, decisions, standing items,
                                         # summaries and next steps (each one a move in itself) don't need one
SETTLEABLE = ("memory", "observation")   # a person's own account; the other kinds are thinking, not testimony
NOT_A_FACT = "A working note: thinking, not a fact and not evidence. Never cite it as a source."
LINKABLE = ("a page stamp, fact (F0001), banked entry, letter (C12), contradiction (D4), clock (K1), document (DOC0001), "
            "statement (ST1), proposal, front (FR2), evidence-wanted item (L22), draft (DR3) or another note (N3)")


def version_sha(kind, title, body, status, came_from, jogged_by, next_move=None, merged_into=None) -> str:
    """The fingerprint of one version of a note, kept in the audit log so the checker can prove no version was altered.
    A next move or a merge is only part of the fingerprint when there is one, so versions written before schema 5 keep theirs."""
    fields = [kind, title, body, status, came_from, jogged_by]
    if next_move is not None or merged_into is not None:
        fields += [next_move, merged_into]
    return hashlib.sha256(canonical(fields).encode("utf-8")).hexdigest()


def row_sha(n) -> str:
    """version_sha for a notes or note_versions row."""
    keys = n.keys()
    return version_sha(n["kind"], n["title"], n["body"], n["status"], n["came_from"], n["jogged_by"],
                       n["next_move"] if "next_move" in keys else None, n["merged_into"] if "merged_into" in keys else None)


def statement_sha(text, given_by) -> str:
    return hashlib.sha256(canonical([text, given_by]).encode("utf-8")).hexdigest()


def row_stamp(n) -> str:
    """Who wrote this version of a note, when, and why, as a fingerprint for the log."""
    return stamp_sha(n["changed_at"], n["changed_by"], n["why"])


def statement_stamp(s) -> str:
    """Who settled a statement, when, from which note and version, what it replaces, and the note left with it."""
    return stamp_sha(s["settled_at"], s["settled_by"], s["from_note"], s["from_version"], s["replaces"], s["note"])


KIND_NAMES = {"note": "a working note", "statement": "a settled statement", "fact": "a fact", "page": "a page",
              "banked entry": "a banked entry", "letter": "a letter", "contradiction": "a contradiction", "clock": "a clock",
              "document": "a document", "open item": "an open item", "proposal": "a proposal", "front": "a front",
              "evidence wanted": "an evidence-wanted item", "draft": "a draft", "ruling": "a ruling", "decision owed": "a decision owed",
              "docket entry": "a docket entry", "discovery item": "a discovery item", "authority": "an authority", "cost": "a cost"}


def described(kind: str) -> str:
    """'an evidence-wanted item', 'a front': what what_is() found, as a person would say it."""
    return KIND_NAMES.get(kind, f"a {kind}")


def what_is(con: sqlite3.Connection, ident: str):
    """What an id names in this database, or None: note, statement, fact, page, banked entry, letter, contradiction, clock,
    document, open item or proposal."""
    i = (ident or "").strip()
    for name, sql in (("note", "SELECT 1 FROM notes WHERE note_id = ?"),
                      ("statement", "SELECT 1 FROM statements WHERE statement_id = ?"),
                      ("fact", "SELECT 1 FROM facts WHERE fact_id = ?"),
                      ("page", "SELECT 1 FROM pages WHERE stamp = ?"),
                      ("banked entry", "SELECT 1 FROM bank WHERE bank_id = ?"),
                      ("letter", "SELECT 1 FROM correspondence WHERE corr_id = ?"),
                      ("contradiction", "SELECT 1 FROM contradictions WHERE d_id = ?"),
                      ("clock", "SELECT 1 FROM clocks WHERE clock_id = ?"),
                      ("document", "SELECT 1 FROM documents WHERE doc_id = ?"),
                      ("open item", "SELECT 1 FROM open_items WHERE item_id = ?"),
                      ("proposal", "SELECT 1 FROM proposals WHERE proposal_id = ?"),
                      ("front", "SELECT 1 FROM fronts WHERE front_id = ?"),
                      ("evidence wanted", "SELECT 1 FROM evidence_wanted WHERE item_id = ?"),
                      ("draft", "SELECT 1 FROM drafts WHERE draft_id = ?"),
                      ("ruling", "SELECT 1 FROM rulings WHERE ruling_id = ?"),
                      ("decision owed", "SELECT 1 FROM decisions WHERE decision_id = ?"),
                      ("docket entry", "SELECT 1 FROM docket WHERE docket_id = ?"),
                      ("discovery item", "SELECT 1 FROM discovery WHERE discovery_id = ?"),
                      ("authority", "SELECT 1 FROM authorities WHERE authority_id = ?"),
                      ("cost", "SELECT 1 FROM costs WHERE cost_id = ?")):
        if con.execute(sql, (i,)).fetchone():
            return name
    return None


def _check_words(kind=None, status=None):
    if kind is not None and kind not in KINDS:
        raise ArepoError(f"A note's kind must be one of: {', '.join(KINDS)}.")
    if status is not None and status not in STATUSES:
        raise ArepoError(f"A note's status must be one of: {', '.join(STATUSES)}.")


def _clean_links(con, links, note_id=None) -> list:
    out = []
    for t in links or []:
        t = (t or "").strip()
        if t and t not in out:
            out.append(t)
    if note_id and note_id in out:
        raise ArepoError("A note can't link to itself.")
    bad = [t for t in out if what_is(con, t) is None]
    if bad:
        raise ArepoError(f"Not in this record or workbench, so the note can't link to {', '.join(bad)}. Link to {LINKABLE}.")
    return out


def _add_links(con, note_id, links, who) -> list:
    """Link a note to each target. Returns the links that are new, counting a front the note had been taken off and is now
    hung back on (that needs no yes, and is recorded)."""
    added = []
    for t in links:
        cur = con.execute("INSERT OR IGNORE INTO note_links(note_id, target_id, added_at, added_by) VALUES (?,?,?,?)", (note_id, t, now(), who))
        if cur.rowcount or lanes.put_back(con, note_id, t, who):
            added.append(t)
    return added


def taken_off_fronts(con, item_id: str) -> list:
    """The fronts item_id was taken off on Andy's word and hasn't been hung back on: which, when, by whom and why."""
    return [{"front": r["front_id"], "at": r["changed_at"], "by": r["changed_by"], "why": r["why"]} for r in con.execute(
        "SELECT * FROM front_changes c WHERE item_id = ? AND change = 'taken off' AND seq = "
        "(SELECT max(seq) FROM front_changes WHERE front_id = c.front_id AND item_id = c.item_id) ORDER BY seq", (item_id,))]


def _index_note(con, note_id, title, body):
    con.execute("DELETE FROM search_index WHERE kind = 'note' AND object_id = ?", (note_id,))
    con.execute("INSERT INTO search_index(kind, object_id, title, text) VALUES ('note', ?, ?, ?)", (note_id, title, body))


def _clean(s):
    return (s or "").strip() or None


def add_note(con: sqlite3.Connection, *, kind: str, title: str, body: str, who: str, came_from=None, jogged_by=None,
             links=(), status: str = "open", why: str = "", legacy_ref=None, next_move=None, commit: bool = True, log: bool = True,
             label=None, label_came_from=None) -> str:
    """File a working note. Returns its id (N1, N2, ...). Never touches the record. label: for a note moved in from the old
    record, its own words for where the note stands (a theory's Status cell), kept as its label."""
    kind = (kind or "").strip().lower()
    status = (status or "open").strip().lower()
    _check_words(kind, status)
    title, body, who = (title or "").strip(), (body or "").strip(), (who or "").strip()
    if not title or not body:
        raise ArepoError("A working note needs a one-line title and the words of the note.")
    if not who:
        raise ArepoError("Say who is filing the note: a person's name, or the AI's.")
    if status in ("in record", "merged"):
        raise ArepoError(f"A new note can't start as '{status}'. File it first, then change it.")
    came_from, jogged_by, next_move = _clean(came_from), _clean(jogged_by), _clean(next_move)
    begin_write(con)
    try:
        links = _clean_links(con, links)
        nid = next_id(con, "notes", "note_id", "N")
        why = (why or "").strip() or "filed"
        con.execute("INSERT INTO notes(note_id, kind, title, body, status, came_from, jogged_by, next_move, version, changed_at, changed_by, why, legacy_ref) "
                    "VALUES (?,?,?,?,?,?,?,?,1,?,?,?,?)",
                    (nid, kind, title, body, status, came_from, jogged_by, next_move, now(), who, why, legacy_ref))
        _add_links(con, nid, links, who)
        _index_note(con, nid, title, body)
        if label:
            add_label(con, nid, label, who=who, came_from=label_came_from or "the old record")
        if log:
            row = con.execute("SELECT * FROM notes WHERE note_id = ?", (nid,)).fetchone()
            audit(con, who, "note-add", nid, {"version": 1, "kind": kind, "status": status, "links": links, "why": why,
                                              "sha256": version_sha(kind, title, body, status, came_from, jogged_by, next_move),
                                              "stamp": row_stamp(row)})
        if commit:
            con.commit()
        return nid
    except Exception:
        if commit:
            con.rollback()
        raise


def update_note(con: sqlite3.Connection, note_id: str, *, who: str, why: str, title=None, body=None, status=None, kind=None,
                came_from=None, jogged_by=None, next_move=None, add_links=(), commit: bool = True, _merged_into=None,
                ticked: bool = False) -> dict:
    """Change a working note by adding a version; the earlier versions stay as they were. Links can be added without a new version.
    next_move: None leaves it as it is; an empty string clears it."""
    who, why = (who or "").strip(), (why or "").strip()
    if not who:
        raise ArepoError("Say who is changing the note.")
    if not why:
        raise ArepoError("Say in a few words why the note is changing; every version is kept with its reason.")
    refuse_if_hidden(con, note_id)
    kind = kind.strip().lower() if kind else None
    status = status.strip().lower() if status else None
    _check_words(kind, status)
    if status == "merged" and not _merged_into:
        raise ArepoError("To mark a note merged, fold it into the note it duplicates with merge_notes (arepo note-merge); "
                         "that records which note it went into.")
    begin_write(con)
    try:
        n = con.execute("SELECT * FROM notes WHERE note_id = ?", (note_id,)).fetchone()
        if not n:
            raise ArepoError(f"There's no working note {note_id}. Notes look like N12.")
        if n["status"] == "merged" and not _merged_into:
            raise ArepoError(f"{note_id} was merged into {n['merged_into']}. Change that note instead.")
        if status and status not in LIVE and status != n["status"] and not ticked:
            sight.refuse(f"Marking it {status}", note_id, f"arepo note-edit {note_id} --status {sight.quoted(status)} --who \"Andy\" --why {sight.quoted(why)}")
        links = _clean_links(con, add_links, note_id)
        new = {"kind": kind or n["kind"], "title": (title or "").strip() or n["title"], "body": (body or "").strip() or n["body"],
               "status": status or n["status"],
               "came_from": n["came_from"] if came_from is None else _clean(came_from),
               "jogged_by": n["jogged_by"] if jogged_by is None else _clean(jogged_by),
               "next_move": n["next_move"] if next_move is None else _clean(next_move),
               "merged_into": _merged_into or n["merged_into"]}
        changed = any(new[k] != n[k] for k in new)
        if not changed and not [t for t in links if not con.execute("SELECT 1 FROM note_links_now WHERE note_id = ? AND target_id = ?", (note_id, t)).fetchone()]:
            raise ArepoError(f"Nothing to change in {note_id}: give new words, a new title, status, kind or next move, or a new link.")
        version = n["version"]
        if changed:
            version += 1
            con.execute("UPDATE notes SET kind=?, title=?, body=?, status=?, came_from=?, jogged_by=?, next_move=?, merged_into=?, version=?, "
                        "changed_at=?, changed_by=?, why=? WHERE note_id=?",
                        (new["kind"], new["title"], new["body"], new["status"], new["came_from"], new["jogged_by"], new["next_move"],
                         new["merged_into"], version, now(), who, why, note_id))
            _index_note(con, note_id, new["title"], new["body"])
            row = con.execute("SELECT * FROM notes WHERE note_id = ?", (note_id,)).fetchone()
            audit(con, who, "note-edit", note_id, {"version": version, "status": new["status"], "why": why,
                                                    "sha256": version_sha(new["kind"], new["title"], new["body"], new["status"], new["came_from"],
                                                                          new["jogged_by"], new["next_move"], new["merged_into"]),
                                                    "stamp": row_stamp(row)})
        added = _add_links(con, note_id, links, who)
        if added:
            audit(con, who, "note-link", note_id, {"targets": added})
        if commit:
            con.commit()
        parts = [f"now version {version}" if changed else "no new version", f"status {new['status']}"]
        if added:
            parts.append("linked to " + ", ".join(added))
        return {"note_id": note_id, "version": version, "status": new["status"], "links_added": added,
                "message": f"{note_id} changed: " + "; ".join(parts) + ". Every earlier version is kept."}
    except Exception:
        if commit:
            con.rollback()
        raise


def merge_notes(con: sqlite3.Connection, spare: str, into: str, *, who: str, why: str, commit: bool = True, ticked: bool = False) -> dict:
    """Fold a duplicate into the note it repeats. The spare is marked 'merged' (never deleted) and everything it was linked to,
    including the fronts it hung on, is linked to the note it went into. Folding in any words the spare has that the other lacks
    is a separate update_note, so it carries its own reason."""
    who, why = (who or "").strip(), (why or "").strip()
    if not who or not why:
        raise ArepoError("Say who is merging the notes and why.")
    if spare == into:
        raise ArepoError("A note can't be merged into itself.")
    refuse_if_hidden(con, spare)
    refuse_if_hidden(con, into)
    begin_write(con)
    try:
        rows = {r["note_id"]: r for r in con.execute("SELECT * FROM notes WHERE note_id IN (?, ?)", (spare, into))}
        for nid in (spare, into):
            if nid not in rows:
                raise ArepoError(f"There's no working note {nid}.")
        if rows[spare]["status"] == "merged":
            raise ArepoError(f"{spare} was already merged into {rows[spare]['merged_into']}.")
        if rows[into]["status"] == "merged":
            raise ArepoError(f"{into} was itself merged into {rows[into]['merged_into']}. Merge into that note instead.")
        if not ticked:
            sight.refuse(f"Folding it into {into}", spare, f"arepo note-merge {spare} {into} --who \"Andy\" --why {sight.quoted(why)}")
        carried = [r[0] for r in con.execute("SELECT target_id FROM note_links_now WHERE note_id = ? AND target_id != ?", (spare, into))]
        res = update_note(con, spare, who=who, why=why, status="merged", add_links=[into], commit=False, _merged_into=into, ticked=True)
        moved = _add_links(con, into, [t for t in carried if t != into], who)
        if moved:
            audit(con, who, "note-link", into, {"targets": moved, "carried_from": spare})
        if commit:
            con.commit()
        return {"spare": spare, "into": into, "version": res["version"], "links_carried": moved,
                "message": f"{spare} is marked merged into {into} (kept, and still searchable)"
                           + (f"; {into} now also links to {', '.join(moved)}" if moved else "") + "."}
    except Exception:
        if commit:
            con.rollback()
        raise


def open_note(con: sqlite3.Connection, note_id: str, history: bool = False) -> dict:
    refuse_if_hidden(con, note_id)
    n = con.execute("SELECT * FROM notes WHERE note_id = ?", (note_id,)).fetchone()
    if not n:
        raise ArepoError(f"There's no working note {note_id}. Notes look like N12.")
    out = {k: n[k] for k in n.keys()}
    out["what_this_is"] = NOT_A_FACT
    out["links"] = [{"id": r[0], "is": "(taken out of view)" if is_hidden(con, r[0]) else what_is(con, r[0]) or "missing"}
                    for r in con.execute("SELECT target_id FROM note_links_now WHERE note_id = ? ORDER BY added_at, target_id", (note_id,))]
    out["on_fronts"] = [l["id"] for l in out["links"] if l["is"] == "front"]
    taken = taken_off_fronts(con, note_id)
    if taken:
        out["taken_off"] = taken
    out["linked_from_notes"] = [r[0] for r in con.execute("SELECT note_id FROM note_links_now WHERE target_id = ? AND " + not_hidden("note_id") + " ORDER BY note_id", (note_id,))]
    settled = [r[0] for r in con.execute("SELECT statement_id FROM statements WHERE from_note = ? AND " + not_hidden("statement_id") + " ORDER BY settled_at", (note_id,))]
    if settled:
        out["settled_as"] = settled
    if n["status"] == "merged":
        out["note"] = f"Merged into {n['merged_into']}: read that one."
    out["label"] = label_of(con, note_id)
    meta = ("version", "changed_at", "changed_by", "why", "status")
    out["versions"] = [({k: v[k] for k in v.keys() if k != "note_id"} if history else {k: v[k] for k in meta})
                       for v in con.execute("SELECT * FROM note_versions WHERE note_id = ? ORDER BY version", (note_id,))]
    return out


def list_notes(con: sqlite3.Connection, kind=None, status="all", limit: int = 100, offset: int = 0, front=None) -> dict:
    """status: 'all' (the default: nothing is left out), 'live' (open or working), or one status. front: only notes hung on
    that front. Each note carries its label: the old record's own words, for anything moved in."""
    kind = kind.strip().lower() if kind else None
    status = (status or "all").strip().lower()
    _check_words(kind, None if status in ("live", "all") else status)
    sql = "SELECT note_id, kind, status, title, next_move, version, changed_at, changed_by FROM notes WHERE " + not_hidden("note_id")
    args = []
    if kind:
        sql += " AND kind = ?"; args.append(kind)
    if status == "live":
        sql += " AND status IN ('open','working')"
    elif status != "all":
        sql += " AND status = ?"; args.append(status)
    if front:
        sql += " AND note_id IN (SELECT note_id FROM note_links_now WHERE target_id = ?)"; args.append(front)
    total = con.execute(f"SELECT count(*) FROM ({sql})", args).fetchone()[0]
    sql += " ORDER BY changed_at DESC, CAST(substr(note_id, 2) AS INTEGER) LIMIT ? OFFSET ?"
    args += [max(1, min(int(limit), 500)), max(0, int(offset))]
    rows = with_labels(con, [{k: r[k] for k in r.keys()} for r in con.execute(sql, args)], "note_id")
    return {"total": total, "offset": offset, "status_shown": status, "notes": rows,
            "note": "Working notes: thinking, not facts. Most recently changed first. Titles only; open one to read it. Every note "
                    "unless a status was asked for. Where a note has a label, that is the old record's own words for where it stands "
                    "(REJECTED, SUPERSEDED ...): show Andy the label, not Arepo's status."}


# ---------------------------------------------------------------------------------------------- settled statements
def settle(con: sqlite3.Connection, note_id: str, *, who: str, given_by=None, text=None, replaces=None, note: str = "") -> str:
    """A person settles an account from a memory or observation note: their words, as of today, become part of the record.
    The note is marked 'in record' and linked to the statement. Doesn't commit."""
    who = (who or "").strip()
    if not who:
        raise ArepoError("Say who is settling the statement; it's signed.")
    begin_write(con)
    refuse_if_hidden(con, note_id)
    n = con.execute("SELECT * FROM notes WHERE note_id = ?", (note_id,)).fetchone()
    if not n:
        raise ArepoError(f"There's no working note {note_id}.")
    if n["kind"] not in SETTLEABLE:
        raise ArepoError(f"{note_id} is a {n['kind']} note. Only a memory or an observation is someone's own account, so only those can be settled as a statement.")
    words = (text or n["body"]).strip()
    if not words:
        raise ArepoError("A settled statement needs words.")
    if replaces and not con.execute("SELECT 1 FROM statements WHERE statement_id = ?", (replaces,)).fetchone():
        raise ArepoError(f"There's no statement {replaces} to replace.")
    gb = (given_by or who).strip()
    sid = next_id(con, "statements", "statement_id", "ST")
    con.execute("INSERT INTO statements(statement_id, text, given_by, settled_at, settled_by, from_note, from_version, replaces, note) VALUES (?,?,?,?,?,?,?,?,?)",
                (sid, words, gb, now(), who, note_id, n["version"], replaces or None, note or None))
    con.execute("INSERT INTO search_index(kind, object_id, title, text) VALUES ('statement', ?, ?, ?)", (sid, f"Statement of {gb}", words))
    row = con.execute("SELECT * FROM statements WHERE statement_id = ?", (sid,)).fetchone()
    audit(con, who, "settle", sid, {"from_note": note_id, "from_version": n["version"], "given_by": gb, "replaces": replaces,
                                    "sha256": statement_sha(words, gb), "stamp": statement_stamp(row)})
    update_note(con, note_id, who=who, why=f"settled as {sid}", status="in record", add_links=[sid], commit=False, ticked=True)
    return sid


def open_statement(con: sqlite3.Connection, statement_id: str) -> dict:
    refuse_if_hidden(con, statement_id)
    s = con.execute("SELECT * FROM statements WHERE statement_id = ?", (statement_id,)).fetchone()
    if not s:
        raise ArepoError(f"There's no settled statement {statement_id}. Statements look like ST3.")
    out = {k: s[k] for k in s.keys()}
    later = con.execute("SELECT statement_id FROM statements WHERE replaces = ? AND " + not_hidden("statement_id") + " ORDER BY settled_at DESC", (statement_id,)).fetchone()
    out["replaced_by"] = later[0] if later else None
    out["cited_by_facts"] = [r[0] for r in con.execute(
        "SELECT DISTINCT fact_id FROM fact_sources WHERE ref_kind = 'statement' AND target_id = ? AND " + not_hidden("fact_id") + " ORDER BY fact_id", (statement_id,))]
    out["what_this_is"] = (f"A settled statement: {s['given_by']}'s own account, in their words as of {s['settled_at'][:10]}. "
                           "Part of the record. A fact resting only on it is testimony, not something a page proves.")
    if later:
        out["note"] = f"Replaced by {later[0]}. Rely on that one."
    return out


# --------------------------------------------------------------------------- moving the old timeline's sections in
# Strategy by front no longer becomes notes: it is its own lane (arepo.fronts). The held vs not-held ledger becomes evidence wanted.
SECTION_KINDS = (("NEXT ACTION", "next step"), ("STANDING", "standing"), ("THEORY", "theory"))
_TABLE_SEP = re.compile(r"^\s*\|\s*:?-{2,}")
_ITEM = re.compile(r"^(\d+[.)]|[-*•])\s+")
_STRUCK = re.compile(r"~~.*?~~", re.S)
# A theory's row says what it is now. Only these clear words change the note's state; everything else stays open.
THEORY_STATUS_WORDS = (("REJECTED", "dead end"), ("SUPERSEDED", "parked"))


def _plain(s: str) -> str:
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    s = re.sub(r"[*_`]+", "", s)
    return re.sub(r"\s+", " ", s).strip(" -—:|#")


def _short(s: str, n: int = 110) -> str:
    s = _plain(s)
    if len(s) <= n:
        return s
    cut = s[:n].rsplit(" ", 1)[0]
    return (cut or s[:n]) + "…"


def _cells(line: str) -> list:
    """A table row's cells. A pipe written '\\|' is part of a cell's words, not a column break, and stays as written."""
    s = line.strip()
    s = s[1:] if s.startswith("|") else s
    s = s[:-1] if s.endswith("|") and not s.endswith("\\|") else s
    return [c.strip() for c in re.split(r"(?<!\\)\|", s)]


def split_section(text: str) -> list:
    """Split one kept section of the old timeline into parts, word for word.
    '####' headings give one part per block; otherwise tables give one part per row (each cell labelled with its column),
    and numbered or bulleted lists one part per item. Anything else stays one part. Text outside the rows or items becomes
    a part of its own. Each part says which lines of the section it holds, so the caller can prove nothing was dropped.
    A table row also carries its cells by column name ('by_column'), so a converter can read a column such as 'Front'."""
    lines = text.split("\n")
    start = 1 if lines and lines[0].lstrip().startswith("#") else 0
    idx = list(range(start, len(lines)))
    parts = []

    def block(ixs, title=None, heading=None):
        ixs = [i for i in ixs if lines[i].strip()]
        if ixs:
            body = "\n".join(lines[ixs[0]:ixs[-1] + 1]).strip()
            part = {"title": title or _short(_ITEM.sub("", lines[ixs[0]].strip())), "body": body, "first_line": ixs[0],
                    "lines": list(range(ixs[0], ixs[-1] + 1))}
            if heading is not None:
                part["heading"] = heading
            parts.append(part)

    h4 = [i for i in idx if lines[i].startswith("#### ")]
    tables = [i for i in idx if lines[i].lstrip().startswith("|")]
    items = [i for i in idx if _ITEM.match(lines[i])]
    if h4:
        block(range(start, h4[0]), "Introduction")
        for j, i in enumerate(h4):
            block(range(i, h4[j + 1] if j + 1 < len(h4) else len(lines)), _short(lines[i][5:]), heading=lines[i][5:].strip())
    elif len(tables) >= 2:
        headers, loose = None, []
        for i in idx:
            l = lines[i]
            if l.lstrip().startswith("|"):
                if loose:
                    block(loose)
                    loose = []
                nxt = lines[i + 1] if i + 1 < len(lines) else ""
                if _TABLE_SEP.match(nxt):
                    headers = _cells(l)
                    parts.append({"header": True, "lines": [i]})
                elif _TABLE_SEP.match(l):
                    parts.append({"header": True, "lines": [i]})
                else:
                    cells = _cells(l)
                    # More cells than columns: if the extra ones hold words, there's no telling which column they belong to.
                    ragged = bool(headers) and any(cells[len(headers):])
                    if headers and not ragged:
                        cells = cells[:len(headers)]
                    labels = headers if headers and not ragged else [""] * len(cells)
                    body = "\n".join(f"{h}: {c}" if h else c for h, c in zip(labels, cells) if c)
                    parts.append({"title": _short(" — ".join(c for c in cells[:2] if c)) or "Row", "body": body,
                                  "first_line": i, "lines": [i], "cells": [c for c in cells if c],
                                  "by_column": {h: c for h, c in zip(labels, cells) if h}})
                    if ragged:
                        parts[-1]["ragged"] = (len(cells), len(headers))
            elif l.strip():
                loose.append(i)
            elif loose:
                block(loose)
                loose = []
        block(loose)
    elif len(items) >= 2:
        block(range(start, items[0]), "Introduction")
        for j, i in enumerate(items):
            block(range(i, items[j + 1] if j + 1 < len(items) else len(lines)))
            parts[-1]["item"] = True
    else:
        block(idx, "Whole section")
    return parts


def _covers_everything(text: str, parts: list) -> list:
    """Lines of the section that no part holds (should be none), and rows whose cells didn't all reach the part."""
    lines = text.split("\n")
    start = 1 if lines and lines[0].lstrip().startswith("#") else 0
    held = set()
    problems = []
    for p in parts:
        held.update(p["lines"])
        for c in p.get("cells", []):
            if c not in p["body"]:
                problems.append(f"row at line {p['first_line'] + 1} lost '{c[:40]}'")
        if p.get("ragged"):
            problems.append(f"the row at line {p['first_line'] + 1} has {p['ragged'][0]} cells but the table has {p['ragged'][1]} columns, "
                            "so its words can't be put under the right headings")
    problems += [f"line {i + 1} not carried" for i in range(start, len(lines)) if lines[i].strip() and i not in held]
    return problems


def column(part: dict, *names):
    """A table row's cell under the first column whose name starts with one of names (case ignored); None if blank or a dash."""
    for h, c in (part.get("by_column") or {}).items():
        if any(h.strip().lower().startswith(n) for n in names):
            v = c.strip()
            return None if v in ("", "—", "-", "–") else v
    return None


def theory_status(part: dict):
    """(note status, the word that decided it) from a theory row's Status cell. Only the capitalised word the cell starts
    with counts (after any struck-through words, which never count): 'REJECTED 1/3' is a dead end, but 'ADOPTED (the other
    theory was rejected)' stays open."""
    cell = re.sub(r"[*_`]+", "", _STRUCK.sub(" ", column(part, "status") or "")).strip()
    lead = re.match(r"[A-Z][A-Z-]*\b", cell)
    for word, status in THEORY_STATUS_WORDS:
        if lead and lead.group(0) == word:
            return status, word
    return "open", None


def heading_key(heading: str) -> str:
    """The part of a heading that names the section, before any bracketed remarks: '4D — STRATEGY BY FRONT (… every theory …)'
    is a strategy section, not a theory section."""
    return (heading or "").upper().split("(", 1)[0]


def legacy_sections_to_move(con, words, sections=None):
    """The kept sections whose heading names one of words (before any bracketed remarks), not yet moved (or exactly those named)."""
    rows = con.execute("SELECT section_id, heading, text, line_start, source_file, converted_to FROM legacy_sections ORDER BY line_start").fetchall()
    if sections:
        wanted = {s.strip() for s in sections}
        chosen = [r for r in rows if r["section_id"] in wanted]
        missing = wanted - {r["section_id"] for r in chosen}
        if missing:
            raise ArepoError(f"No kept section called {', '.join(sorted(missing))}. The ids look like part-4-4d.")
        done = [r["section_id"] for r in chosen if r["converted_to"]]
        if done:
            raise ArepoError(f"{', '.join(done)} {'has' if len(done) == 1 else 'have'} already been moved. Nothing was changed.")
        return chosen
    return [r for r in rows if not r["converted_to"] and any(w in heading_key(r["heading"]) for w in words)]


def notes_from_legacy(con: sqlite3.Connection, *, who: str, sections=None, dry_run: bool = False, commit: bool = True) -> dict:
    """Move the old timeline's next actions, standing items and theory bank into the workbench as notes, word for word.
    A theory's 'What changes it' becomes its next move, and its Status cell marks it a dead end (REJECTED) or parked
    (SUPERSEDED); every other note starts open. The sections themselves stay word for word (marked as moved, and out of
    search so nothing shows twice). Theories are hung on their fronts by their Front column once the fronts are in."""
    who = (who or "").strip()
    if not who:
        raise ArepoError("Say who is moving the sections in.")
    build = get_meta(con, "legacy_build") or "?"
    chosen = legacy_sections_to_move(con, [w for w, _ in SECTION_KINDS], sections)
    from .evidence import LEDGER_HEADING
    for r in chosen:
        lane = ("strategy by front: it moves into the fronts lane" if "STRATEGY BY FRONT" in heading_key(r["heading"]) else
                "the held vs not-held ledger: it moves into evidence wanted" if LEDGER_HEADING.search(r["heading"]) else None)
        if lane:
            raise ArepoError(f"{r['section_id']} is {lane}, with 'arepo move-in'. Nothing was changed.")
    plan, report = [], {"build": build, "sections": {}, "notes": 0, "dry_run": dry_run}
    for r in chosen:
        kind = next((k for w, k in SECTION_KINDS if w in heading_key(r["heading"])), "general")
        parts = [p for p in split_section(r["text"]) if not p.get("header")]
        problems = _covers_everything(r["text"], split_section(r["text"]))
        if problems:
            raise ArepoError(f"Splitting {r['section_id']} would drop words ({'; '.join(problems[:5])}). Nothing was changed.")
        plan.append((r, kind, parts))
        states = {}
        for p in parts:
            st = theory_status(p)[0] if kind == "theory" else "open"
            if kind in ("next step", "theory") and not (p.get("cells") or p.get("item") or p.get("heading")):
                st = "standing note"
            states[st] = states.get(st, 0) + 1
        report["sections"][r["section_id"]] = {"heading": r["heading"], "kind": kind, "notes": len(parts), "states": states,
                                               "with_next_move": sum(1 for p in parts if column(p, "what changes"))}
        report["notes"] += len(parts)
    if not plan:
        raise ArepoError("There are no next-actions, standing or theory sections left to move in.")
    if dry_run:
        return report
    begin_write(con)
    try:
        hashes, stamps = {}, {}
        for r, kind, parts in plan:
            label = _short(r["heading"], 60)
            for p in parts:
                line_no = (r["line_start"] or 1) + p["first_line"]
                title = f"{label}: {p['title'].lower()}" if p["title"] in ("Introduction", "Whole section") else p["title"]
                status, word = theory_status(p) if kind == "theory" else ("open", None)
                why = "moved in from the old timeline" + (f"; marked {status} because its Status cell says {word}" if word else "")
                kind_here = kind
                if kind in ("next step", "theory") and not (p.get("cells") or p.get("item") or p.get("heading")):
                    kind_here = "standing"      # the section's own opening or loose words: carried as a standing note, not a step or a theory
                    why += "; the section's own words around its list, kept as a standing note"
                nid = add_note(con, kind=kind_here, title=title, body=p["body"], who=who, status=status,
                               came_from=f"the old timeline, BUILD{build}: {label}, line {line_no}",
                               why=why, legacy_ref=f"{r['source_file']} line {line_no}",
                               next_move=column(p, "what changes"), commit=False, log=False,
                               label=column(p, "status") if kind_here == "theory" else None,
                               label_came_from="its Status cell in the old theory bank")
                row = con.execute("SELECT * FROM notes WHERE note_id = ?", (nid,)).fetchone()
                hashes[nid], stamps[nid] = row_sha(row), row_stamp(row)
            con.execute("UPDATE legacy_sections SET converted_to = 'notes' WHERE section_id = ?", (r["section_id"],))
            con.execute("DELETE FROM search_index WHERE kind = 'legacy' AND object_id = ?", (r["section_id"],))
        audit(con, who, "notes-from-legacy", None, {"build": build, "sections": report["sections"], "sha256": hashes, "stamps": stamps})
        from .fronts import hang_theories_by_front_column
        report["theories_hung_on_fronts"] = hang_theories_by_front_column(con, who=who)
        if commit:
            con.commit()
    except Exception:
        if commit:
            con.rollback()
        raise
    return report
