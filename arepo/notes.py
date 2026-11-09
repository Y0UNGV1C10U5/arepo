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

from .db import ArepoError, audit, begin_write, canonical, get_meta, next_id, now

KINDS = ("strategy", "theory", "idea", "lead", "memory", "observation", "decision", "next step", "standing", "summary", "general")
STATUSES = ("open", "working", "parked", "dead end", "done", "in record")
SETTLEABLE = ("memory", "observation")   # a person's own account; the other kinds are thinking, not testimony
NOT_A_FACT = "A working note: thinking, not a fact and not evidence. Never cite it as a source."
LINKABLE = ("a page stamp, fact (F0001), banked entry, letter (C12), contradiction (D4), clock (K1), document (DOC0001), "
            "statement (ST1), proposal or another note (N3)")


def version_sha(kind, title, body, status, came_from, jogged_by) -> str:
    """The fingerprint of one version of a note, kept in the audit log so the checker can prove no version was altered."""
    return hashlib.sha256(canonical([kind, title, body, status, came_from, jogged_by]).encode("utf-8")).hexdigest()


def statement_sha(text, given_by) -> str:
    return hashlib.sha256(canonical([text, given_by]).encode("utf-8")).hexdigest()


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
                      ("proposal", "SELECT 1 FROM proposals WHERE proposal_id = ?")):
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
    added = []
    for t in links:
        cur = con.execute("INSERT OR IGNORE INTO note_links(note_id, target_id, added_at, added_by) VALUES (?,?,?,?)", (note_id, t, now(), who))
        if cur.rowcount:
            added.append(t)
    return added


def _index_note(con, note_id, title, body):
    con.execute("DELETE FROM search_index WHERE kind = 'note' AND object_id = ?", (note_id,))
    con.execute("INSERT INTO search_index(kind, object_id, title, text) VALUES ('note', ?, ?, ?)", (note_id, title, body))


def add_note(con: sqlite3.Connection, *, kind: str, title: str, body: str, who: str, came_from=None, jogged_by=None,
             links=(), status: str = "open", why: str = "", legacy_ref=None, commit: bool = True, log: bool = True) -> str:
    """File a working note. Returns its id (N1, N2, ...). Never touches the record."""
    kind = (kind or "").strip().lower()
    status = (status or "open").strip().lower()
    _check_words(kind, status)
    title, body, who = (title or "").strip(), (body or "").strip(), (who or "").strip()
    if not title or not body:
        raise ArepoError("A working note needs a one-line title and the words of the note.")
    if not who:
        raise ArepoError("Say who is filing the note: a person's name, or the AI's.")
    if status == "in record":
        raise ArepoError("A new note can't start as 'in record'. File it, then mark it 'in record' once the record holds it.")
    came_from, jogged_by = (came_from or "").strip() or None, (jogged_by or "").strip() or None
    begin_write(con)
    try:
        links = _clean_links(con, links)
        nid = next_id(con, "notes", "note_id", "N")
        con.execute("INSERT INTO notes(note_id, kind, title, body, status, came_from, jogged_by, version, changed_at, changed_by, why, legacy_ref) "
                    "VALUES (?,?,?,?,?,?,?,1,?,?,?,?)",
                    (nid, kind, title, body, status, came_from, jogged_by, now(), who, (why or "").strip() or "filed", legacy_ref))
        _add_links(con, nid, links, who)
        _index_note(con, nid, title, body)
        if log:
            audit(con, who, "note-add", nid, {"version": 1, "kind": kind, "status": status, "links": links,
                                              "sha256": version_sha(kind, title, body, status, came_from, jogged_by)})
        if commit:
            con.commit()
        return nid
    except Exception:
        if commit:
            con.rollback()
        raise


def update_note(con: sqlite3.Connection, note_id: str, *, who: str, why: str, title=None, body=None, status=None, kind=None,
                came_from=None, jogged_by=None, add_links=(), commit: bool = True) -> dict:
    """Change a working note by adding a version; the earlier versions stay as they were. Links can be added without a new version."""
    who, why = (who or "").strip(), (why or "").strip()
    if not who:
        raise ArepoError("Say who is changing the note.")
    if not why:
        raise ArepoError("Say in a few words why the note is changing; every version is kept with its reason.")
    kind = kind.strip().lower() if kind else None
    status = status.strip().lower() if status else None
    _check_words(kind, status)
    begin_write(con)
    try:
        n = con.execute("SELECT * FROM notes WHERE note_id = ?", (note_id,)).fetchone()
        if not n:
            raise ArepoError(f"There's no working note {note_id}. Notes look like N12.")
        links = _clean_links(con, add_links, note_id)
        new = {"kind": kind or n["kind"], "title": (title or "").strip() or n["title"], "body": (body or "").strip() or n["body"],
               "status": status or n["status"],
               "came_from": n["came_from"] if came_from is None else ((came_from or "").strip() or None),
               "jogged_by": n["jogged_by"] if jogged_by is None else ((jogged_by or "").strip() or None)}
        changed = any(new[k] != n[k] for k in new)
        if not changed and not [t for t in links if not con.execute("SELECT 1 FROM note_links WHERE note_id = ? AND target_id = ?", (note_id, t)).fetchone()]:
            raise ArepoError(f"Nothing to change in {note_id}: give new words, a new title, status or kind, or a new link.")
        version = n["version"]
        if changed:
            version += 1
            con.execute("UPDATE notes SET kind=?, title=?, body=?, status=?, came_from=?, jogged_by=?, version=?, changed_at=?, changed_by=?, why=? WHERE note_id=?",
                        (new["kind"], new["title"], new["body"], new["status"], new["came_from"], new["jogged_by"], version, now(), who, why, note_id))
            _index_note(con, note_id, new["title"], new["body"])
            audit(con, who, "note-edit", note_id, {"version": version, "status": new["status"], "why": why,
                                                    "sha256": version_sha(new["kind"], new["title"], new["body"], new["status"], new["came_from"], new["jogged_by"])})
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


def open_note(con: sqlite3.Connection, note_id: str, history: bool = False) -> dict:
    n = con.execute("SELECT * FROM notes WHERE note_id = ?", (note_id,)).fetchone()
    if not n:
        raise ArepoError(f"There's no working note {note_id}. Notes look like N12.")
    out = {k: n[k] for k in n.keys()}
    out["what_this_is"] = NOT_A_FACT
    out["links"] = [{"id": r[0], "is": what_is(con, r[0]) or "missing"}
                    for r in con.execute("SELECT target_id FROM note_links WHERE note_id = ? ORDER BY added_at, target_id", (note_id,))]
    out["linked_from_notes"] = [r[0] for r in con.execute("SELECT note_id FROM note_links WHERE target_id = ? ORDER BY note_id", (note_id,))]
    settled = [r[0] for r in con.execute("SELECT statement_id FROM statements WHERE from_note = ? ORDER BY settled_at", (note_id,))]
    if settled:
        out["settled_as"] = settled
    meta = ("version", "changed_at", "changed_by", "why", "status")
    out["versions"] = [({k: v[k] for k in v.keys() if k != "note_id"} if history else {k: v[k] for k in meta})
                       for v in con.execute("SELECT * FROM note_versions WHERE note_id = ? ORDER BY version", (note_id,))]
    return out


def list_notes(con: sqlite3.Connection, kind=None, status=None, limit: int = 100, offset: int = 0) -> dict:
    kind = kind.strip().lower() if kind else None
    status = status.strip().lower() if status else None
    _check_words(kind, status)
    sql = "SELECT note_id, kind, status, title, version, changed_at, changed_by FROM notes WHERE 1=1"
    args = []
    if kind:
        sql += " AND kind = ?"; args.append(kind)
    if status:
        sql += " AND status = ?"; args.append(status)
    total = con.execute(f"SELECT count(*) FROM ({sql})", args).fetchone()[0]
    sql += " ORDER BY changed_at DESC, CAST(substr(note_id, 2) AS INTEGER) LIMIT ? OFFSET ?"
    args += [max(1, min(int(limit), 500)), max(0, int(offset))]
    rows = [{k: r[k] for k in r.keys()} for r in con.execute(sql, args)]
    return {"total": total, "offset": offset, "notes": rows,
            "note": "Working notes: thinking, not facts. Most recently changed first. Titles only; open one to read it."}


# ---------------------------------------------------------------------------------------------- settled statements
def settle(con: sqlite3.Connection, note_id: str, *, who: str, given_by=None, text=None, replaces=None, note: str = "") -> str:
    """A person settles an account from a memory or observation note: their words, as of today, become part of the record.
    The note is marked 'in record' and linked to the statement. Doesn't commit."""
    who = (who or "").strip()
    if not who:
        raise ArepoError("Say who is settling the statement; it's signed.")
    begin_write(con)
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
    audit(con, who, "settle", sid, {"from_note": note_id, "from_version": n["version"], "given_by": gb, "replaces": replaces,
                                    "sha256": statement_sha(words, gb)})
    update_note(con, note_id, who=who, why=f"settled as {sid}", status="in record", add_links=[sid], commit=False)
    return sid


def open_statement(con: sqlite3.Connection, statement_id: str) -> dict:
    s = con.execute("SELECT * FROM statements WHERE statement_id = ?", (statement_id,)).fetchone()
    if not s:
        raise ArepoError(f"There's no settled statement {statement_id}. Statements look like ST3.")
    out = {k: s[k] for k in s.keys()}
    later = con.execute("SELECT statement_id FROM statements WHERE replaces = ? ORDER BY settled_at DESC", (statement_id,)).fetchone()
    out["replaced_by"] = later[0] if later else None
    out["cited_by_facts"] = [r[0] for r in con.execute(
        "SELECT DISTINCT fact_id FROM fact_sources WHERE ref_kind = 'statement' AND target_id = ? ORDER BY fact_id", (statement_id,))]
    out["what_this_is"] = (f"A settled statement: {s['given_by']}'s own account, in their words as of {s['settled_at'][:10]}. "
                           "Part of the record. A fact resting only on it is testimony, not something a page proves.")
    if later:
        out["note"] = f"Replaced by {later[0]}. Rely on that one."
    return out


# --------------------------------------------------------------------------- moving the old timeline's sections in
SECTION_KINDS = (("NEXT ACTION", "next step"), ("STANDING", "standing"), ("STRATEGY", "strategy"), ("THEORY", "theory"))
_TABLE_SEP = re.compile(r"^\s*\|\s*:?-{2,}")
_ITEM = re.compile(r"^(\d+[.)]|[-*•])\s+")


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
    return [c.strip() for c in line.strip().strip("|").split("|")]


def split_section(text: str) -> list:
    """Split one kept section of the old timeline into notes, word for word.
    '####' headings give one note per block; otherwise tables give one note per row (each cell labelled with its column),
    and numbered or bulleted lists one note per item. Anything else stays one note. Text outside the rows or items becomes
    a note of its own. Each part says which lines of the section it holds, so the caller can prove nothing was dropped."""
    lines = text.split("\n")
    start = 1 if lines and lines[0].lstrip().startswith("#") else 0
    idx = list(range(start, len(lines)))
    parts = []

    def block(ixs, title=None):
        ixs = [i for i in ixs if lines[i].strip()]
        if ixs:
            body = "\n".join(lines[ixs[0]:ixs[-1] + 1]).strip()
            parts.append({"title": title or _short(_ITEM.sub("", lines[ixs[0]].strip())), "body": body, "first_line": ixs[0],
                          "lines": list(range(ixs[0], ixs[-1] + 1))})

    h4 = [i for i in idx if lines[i].startswith("#### ")]
    tables = [i for i in idx if lines[i].lstrip().startswith("|")]
    items = [i for i in idx if _ITEM.match(lines[i])]
    if h4:
        block(range(start, h4[0]), "Introduction")
        for j, i in enumerate(h4):
            block(range(i, h4[j + 1] if j + 1 < len(h4) else len(lines)), _short(lines[i][5:]))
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
                    if headers and len(cells) > len(headers):
                        cells = cells[:len(headers) - 1] + [" | ".join(cells[len(headers) - 1:])]
                    labels = headers or [""] * len(cells)
                    body = "\n".join(f"{h}: {c}" if h else c for h, c in zip(labels, cells) if c)
                    parts.append({"title": _short(" — ".join(c for c in cells[:2] if c)) or "Row", "body": body,
                                  "first_line": i, "lines": [i], "cells": [c for c in cells if c]})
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
    else:
        block(idx, "Whole section")
    return parts


def _covers_everything(text: str, parts: list) -> list:
    """Lines of the section that no part holds (should be none), and rows whose cells didn't all reach the note."""
    lines = text.split("\n")
    start = 1 if lines and lines[0].lstrip().startswith("#") else 0
    held = set()
    problems = []
    for p in parts:
        held.update(p["lines"])
        for c in p.get("cells", []):
            if c not in p["body"]:
                problems.append(f"row at line {p['first_line'] + 1} lost '{c[:40]}'")
    problems += [f"line {i + 1} not carried" for i in range(start, len(lines)) if lines[i].strip() and i not in held]
    return problems


def notes_from_legacy(con: sqlite3.Connection, *, who: str, sections=None, dry_run: bool = False) -> dict:
    """Move the old timeline's next actions, standing items, strategy and theory bank into the workbench as notes.
    The sections themselves stay word for word (marked as moved, and out of search so nothing shows twice)."""
    who = (who or "").strip()
    if not who:
        raise ArepoError("Say who is moving the sections in.")
    build = get_meta(con, "legacy_build") or "?"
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
    else:
        chosen = [r for r in rows if not r["converted_to"] and any(w in r["heading"].upper() for w, _ in SECTION_KINDS)]
    plan, report = [], {"build": build, "sections": {}, "notes": 0, "dry_run": dry_run}
    for r in chosen:
        kind = next((k for w, k in SECTION_KINDS if w in r["heading"].upper()), "general")
        parts = [p for p in split_section(r["text"]) if not p.get("header")]
        problems = _covers_everything(r["text"], split_section(r["text"]))
        if problems:
            raise ArepoError(f"Splitting {r['section_id']} would drop words ({'; '.join(problems[:5])}). Nothing was changed.")
        plan.append((r, kind, parts))
        report["sections"][r["section_id"]] = {"heading": r["heading"], "kind": kind, "notes": len(parts)}
        report["notes"] += len(parts)
    if not plan:
        raise ArepoError("There are no next-actions, standing, strategy or theory sections left to move in.")
    if dry_run:
        return report
    begin_write(con)
    try:
        hashes = {}
        for r, kind, parts in plan:
            label = _short(r["heading"], 60)
            for p in parts:
                line_no = (r["line_start"] or 1) + p["first_line"]
                title = f"{label}: {p['title'].lower()}" if p["title"] in ("Introduction", "Whole section") else p["title"]
                nid = add_note(con, kind=kind, title=title, body=p["body"], who=who,
                               came_from=f"the old timeline, BUILD{build}: {label}, line {line_no}",
                               why="moved in from the old timeline", legacy_ref=f"{r['source_file']} line {line_no}",
                               commit=False, log=False)
                n = con.execute("SELECT * FROM notes WHERE note_id = ?", (nid,)).fetchone()
                hashes[nid] = version_sha(n["kind"], n["title"], n["body"], n["status"], n["came_from"], n["jogged_by"])
            con.execute("UPDATE legacy_sections SET converted_to = 'notes' WHERE section_id = ?", (r["section_id"],))
            con.execute("DELETE FROM search_index WHERE kind = 'legacy' AND object_id = ?", (r["section_id"],))
        audit(con, who, "notes-from-legacy", None, {"build": build, "sections": report["sections"], "sha256": hashes})
        con.commit()
    except Exception:
        con.rollback()
        raise
    return report
