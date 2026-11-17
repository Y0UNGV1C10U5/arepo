"""Taking things out of view, and bringing them back (R101, the first strength of taking things out of the record).

Andy, 16 November 2026: "its my record my app, if i want something out we take it out". Out of view is the gentle strength: the
thing goes out of every list, page, search and session start, and out of the AI's sight, but it is still kept whole and checked,
and it can be brought back. Nothing is deleted, and no file is moved. (Erasing for good is a later, separate step.)

Each change is a row of its own in taken_out and its own line in the log; the latest change for a thing decides whether it is out
of view. Every reader goes through this one filter: hidden_ids(con), or the view hidden_now that SQL reads use. Opening a hidden
thing by its number says only that it was taken out of view, when, and on whose word. A page, its pictures and its machine-read
words go out of view with the document they belong to."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3

from .db import ArepoError, audit, begin_write, canonical, get_meta, now

# Where each kind of thing lives: (table, its id column, extra condition, [(table, column) holding the rest of its own words]).
KINDS = {
    "working note": ("notes", "note_id", "", [("note_versions", "note_id")]),
    "evidence-wanted item": ("evidence_wanted", "item_id", "", [("evidence_versions", "item_id")]),
    "front": ("fronts", "front_id", "", [("front_versions", "front_id")]),
    "ruling": ("rulings", "ruling_id", "", [("ruling_versions", "ruling_id")]),
    "decision owed": ("decisions", "decision_id", "", [("decision_versions", "decision_id")]),
    "draft": ("drafts", "draft_id", "", [("draft_versions", "draft_id"), ("draft_files", "draft_id")]),
    "open item": ("open_items", "item_id", "", []),
    "suggestion": ("proposals", "proposal_id", "", []),
    "clock": ("clocks", "clock_id", "", [("row_versions", "row_id")]),
    "letter": ("correspondence", "corr_id", "", [("row_versions", "row_id")]),
    "contradiction": ("contradictions", "d_id", "", [("row_versions", "row_id")]),
    "fact": ("facts", "fact_id", "", [("fact_sources", "fact_id")]),
    "settled statement": ("statements", "statement_id", "", []),
    "document": ("documents", "doc_id", "", [("pages", "doc_id")]),
}
# What a thing takes out of view with it: a document's pages (by stamp and page id), the banked words of those pages and the
# machine-read file entry. They are in the view hidden_now, so every reader that filters by it hides them too.
HIDDEN_WITH_DOCUMENT = "page"

NOTICE = ("{id} was taken out of view on {day}, on {who}'s word. Its words aren't shown here. Only {owner} can bring it back "
          "(`arepo bring-back {id}`), and Arepo asks him first.")
EIGHT = 8          # a why that repeats this many words in a row of the item's own text is refused: the log keeps a why for good


def not_hidden(column: str) -> str:
    """An SQL condition for a read: this column's id is not out of view. Every list reads through it."""
    return f"{column} NOT IN (SELECT item_id FROM hidden_now)"


def hidden_ids(con: sqlite3.Connection) -> set:
    """Every id that is out of view now: what was taken out and not brought back, and a document's pages and banked words."""
    return {r[0] for r in con.execute("SELECT item_id FROM hidden_now")}


def is_hidden(con: sqlite3.Connection, item_id: str) -> bool:
    return bool(con.execute("SELECT 1 FROM hidden_now WHERE item_id = ?", ((item_id or "").strip(),)).fetchone())


def owner(con: sqlite3.Connection) -> str:
    """Whose record this is: the case's own 'owner' setting, or Andy. Only the owner's word takes anything out."""
    row = con.execute("SELECT settings_json FROM cases LIMIT 1").fetchone()
    try:
        return (json.loads(row[0] or "{}").get("owner") or "Andy") if row else "Andy"
    except ValueError:
        return "Andy"


def last_change(con: sqlite3.Connection, item_id: str):
    return con.execute("SELECT * FROM taken_out WHERE item_id = ? ORDER BY seq DESC LIMIT 1", (item_id,)).fetchone()


def _root(con: sqlite3.Connection, item_id: str):
    """The thing that was taken out, for an id that is out of view with it (a page of a taken-out document)."""
    r = last_change(con, item_id)
    if r:
        return r
    for sql in ("SELECT doc_id FROM pages WHERE stamp = ? OR page_id = ?", "SELECT p.doc_id FROM pages p WHERE p.bank_id = ?",
                "SELECT doc_id FROM intakes WHERE bank_file = ?",
                "SELECT p.doc_id FROM pages p JOIN bank b ON b.parent_id = p.bank_id WHERE b.bank_id = ?",
                "SELECT i.doc_id FROM intakes i JOIN bank b ON b.parent_id = i.bank_file WHERE b.bank_id = ?"):
        for (doc,) in con.execute(sql, (item_id,) * sql.count("?")):
            if is_hidden(con, doc):
                return last_change(con, doc)
    return None


def notice(con: sqlite3.Connection, item_id: str) -> str:
    """What opening a thing that is out of view says: that it was, when, and on whose word. None of its words."""
    r = _root(con, item_id)
    if not r:
        return f"{item_id} was taken out of view. Its words aren't shown here."
    text = NOTICE.format(id=item_id, day=r["at"][:10], who=r["by"], owner=owner(con))
    if r["item_id"] != item_id:
        text = text.replace(" was taken out of view", f" was taken out of view with {r['item_id']}", 1)
    return text


def refuse_if_hidden(con: sqlite3.Connection, item_id: str) -> None:
    """Stop, saying only that this thing was taken out of view, if it is."""
    if item_id and is_hidden(con, str(item_id).strip()):
        raise ArepoError(notice(con, str(item_id).strip()))


def kind_of(con: sqlite3.Connection, item_id: str):
    """What kind of thing this id names (a key of KINDS), or 'page' for a page, or None."""
    i = (item_id or "").strip()
    for kind, (table, col, _, _) in KINDS.items():
        if con.execute(f"SELECT 1 FROM {table} WHERE {col} = ?", (i,)).fetchone():
            return kind
    if con.execute("SELECT 1 FROM pages WHERE stamp = ? OR page_id = ?", (i, i)).fetchone():
        return HIDDEN_WITH_DOCUMENT
    return None


# ------------------------------------------------------------------------------------------------------- what a thing is made of
def _rows(con: sqlite3.Connection, kind: str, item_id: str) -> dict:
    """Every row that is this thing's own, by table: its row, its versions, its files, its sources (not links to it)."""
    table, col, _, children = KINDS[kind]
    out = {}
    for t, c in [(table, col)] + children:
        rows = [dict(r) for r in con.execute(f"SELECT * FROM {t} WHERE {c} = ? ORDER BY rowid", (item_id,))]
        if rows:
            out[t] = rows
    if kind == "document":                      # its pages' own looks and pictures are the document's too
        pages = [r["page_id"] for r in out.get("pages", [])]
        for t in ("page_reviews", "renders"):
            rows = [dict(r) for p in pages for r in con.execute(f"SELECT * FROM {t} WHERE page_id = ? ORDER BY rowid", (p,))]
            if rows:
                out[t] = rows
        rows = [dict(r) for r in con.execute("SELECT * FROM intakes WHERE doc_id = ?", (item_id,))]
        if rows:
            out["intakes"] = rows
    return out


def words_sha(con: sqlite3.Connection, kind: str, item_id: str) -> str:
    """The fingerprint of everything that is this thing's own, as it stands. Taken when it goes out of view and again when it is
    brought back, so the check can show it was kept whole while it was out of sight."""
    return hashlib.sha256(canonical(["taken out", item_id, _rows(con, kind, item_id)]).encode("utf-8")).hexdigest()


def own_words(con: sqlite3.Connection, kind: str, item_id: str) -> list:
    """The thing's own text, one string per field, for telling whether a why repeats it."""
    out = []
    for rows in _rows(con, kind, item_id).values():
        for r in rows:
            out += [v for v in r.values() if isinstance(v, str) and len(v) > 2]
    return out


def _tokens(text: str) -> list:
    return re.findall(r"[\w'’]+", (text or "").lower())


def why_repeats_it(con: sqlite3.Connection, kind: str, item_id: str, why: str) -> bool:
    """True when the why repeats the thing's own words: a run of EIGHT words from it, or a whole title or other field of three
    or more words. The log keeps a why for good, so it must not carry what was taken out."""
    said = _tokens(why)
    grams = {tuple(said[i:i + EIGHT]) for i in range(max(0, len(said) - EIGHT + 1))}
    for field in own_words(con, kind, item_id):
        t = _tokens(field)
        if any(tuple(t[i:i + EIGHT]) in grams for i in range(max(0, len(t) - EIGHT + 1))):
            return True
        if len(t) >= 3 and any(said[i:i + len(t)] == t for i in range(len(said) - len(t) + 1)):
            return True
    return False


# ------------------------------------------------------------------------------------------------------------ the preview
def _rests_on(con: sqlite3.Connection, kind: str, item_id: str, ids: set) -> list:
    """Other things that point at this one (ids and kinds only, never their words), split into the record and the workbench.
    Taking it out of view leaves them all as they are; the preview says what they are so Andy can see what would lose its
    source in view."""
    own = {item_id}
    if kind == "document":
        for sql in ("SELECT stamp FROM pages WHERE doc_id = ?", "SELECT page_id FROM pages WHERE doc_id = ?",
                    "SELECT bank_id FROM pages WHERE doc_id = ? AND bank_id IS NOT NULL"):
            own |= {r[0] for r in con.execute(sql, (item_id,))}
    out = []
    marks = ",".join("?" * len(own))
    args = tuple(sorted(own))
    queries = (("record", "a fact cites it", f"SELECT fact_id FROM fact_sources WHERE target_id IN ({marks})"),
               ("record", "a clock, letter or contradiction rests on it", f"SELECT row_id FROM row_sources WHERE target_id IN ({marks})"),
               ("record", "a statement was settled from it", f"SELECT statement_id FROM statements WHERE from_note IN ({marks})"),
               ("record", "a statement replaces it", f"SELECT statement_id FROM statements WHERE replaces IN ({marks})"),
               ("workbench", "a note is linked to it", f"SELECT note_id FROM note_links WHERE target_id IN ({marks})"),
               ("workbench", "something is hung on it", f"SELECT from_id FROM lane_links WHERE target_id IN ({marks})"),
               ("workbench", "something waits on it or follows it", f"SELECT from_id FROM depends WHERE on_id IN ({marks}) AND ended_at IS NULL"),
               ("workbench", "a draft is on it", f"SELECT draft_id FROM drafts WHERE front_id IN ({marks})"))
    for side, how, sql in queries:
        for (other,) in con.execute(sql, args):
            if other not in ids and other not in own:
                out.append({"id": other, "kind": kind_of(con, other) or "something", "side": side, "how": how})
    for r in con.execute("SELECT proposal_id, payload_json FROM proposals WHERE status = 'pending'"):
        if r[0] not in ids and any(f'"{o}"' in r[1] for o in own):
            out.append({"id": r[0], "kind": "suggestion", "side": "workbench", "how": "a suggestion cites it"})
    return sorted({(o["id"], o["side"], o["how"]): o for o in out}.values(), key=lambda o: (o["side"], o["id"], o["how"]))


def _files(con: sqlite3.Connection, kind: str, item_id: str) -> list:
    """The files that belong to it. A take-out of view moves and deletes none of them; they are listed so Andy knows."""
    from .drafts import case_folder
    root = case_folder(con)
    paths = []
    if kind == "draft":
        paths = [("Arepo's own copy", r["file_path"]) for r in con.execute("SELECT file_path FROM draft_files WHERE draft_id = ? ORDER BY file_no", (item_id,))]
    elif kind == "document":
        d = con.execute("SELECT file_path, held_at FROM documents WHERE doc_id = ?", (item_id,)).fetchone()
        paths = [("the document's file", d["file_path"])] + ([("where it is held", d["held_at"])] if d["held_at"] and d["held_at"] != d["file_path"] else [])
        paths += [("a page picture", r["file_path"]) for r in con.execute(
            "SELECT r.file_path FROM renders r JOIN pages p USING(page_id) WHERE p.doc_id = ? ORDER BY r.render_id", (item_id,))]
    out = []
    for what, p in paths:
        full = p if os.path.isabs(p) or " → " in p else os.path.join(root, p)
        out.append({"what": what, "path": p, "there": os.path.isfile(full) if " → " not in full else True})
    return out


def _check_can(con: sqlite3.Connection, item_id: str) -> str:
    """The kind of this thing if it can be taken out of view; else a refusal saying why."""
    kind = kind_of(con, item_id)
    if kind is None:
        raise ArepoError(f"There's nothing numbered {item_id} in the record. Nothing was changed.")
    if kind == HIDDEN_WITH_DOCUMENT:
        doc = con.execute("SELECT doc_id FROM pages WHERE stamp = ? OR page_id = ?", (item_id, item_id)).fetchone()[0]
        raise ArepoError(f"{item_id} is a page of {doc}. A page goes out of view with its document: take {doc} out. Nothing was changed.")
    if is_hidden(con, item_id):
        raise ArepoError(notice(con, item_id) + " Nothing was changed.")
    if kind == "suggestion" and con.execute("SELECT status FROM proposals WHERE proposal_id = ?", (item_id,)).fetchone()[0] != "pending":
        raise ArepoError(f"{item_id} was already ticked or turned down, which is part of the record's own history. Only a suggestion "
                         "nobody has ticked yet can be taken out. Nothing was changed.")
    return kind


def _ids(ids) -> list:
    out = list(dict.fromkeys(str(i).strip() for i in ids or [] if str(i).strip()))
    if not out:
        raise ArepoError("Say what to take out of view, for example `arepo take-out-preview N12`.")
    return sorted(out)


def preview(con: sqlite3.Connection, ids) -> dict:
    """What taking these out of view would touch, and a fingerprint of all of it and the log's last line. A plain read: nothing
    is written, so the database file is the same afterwards. take_out refuses a fingerprint that doesn't match the record now."""
    ids = _ids(ids)
    items = []
    for i in ids:
        kind = _check_can(con, i)
        rows = _rows(con, kind, i)
        items.append({"id": i, "kind": kind, "rows": {t: len(r) for t, r in rows.items()},
                      "searchable_rows": con.execute("SELECT count(*) FROM search_index WHERE object_id = ?", (i,)).fetchone()[0],
                      "rests_on_it": _rests_on(con, kind, i, set(ids)), "files": _files(con, kind, i),
                      "words_sha256": words_sha(con, kind, i)})
    last = con.execute("SELECT seq, hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
    body = {"items": items, "log_last": [last["seq"], last["hash"]] if last else None}
    fp = hashlib.sha256(canonical(["take-out preview", body]).encode("utf-8")).hexdigest()
    return {"preview_sha256": fp, **body,
            "what_happens": ("Each goes out of every list, page, search and session start, and out of the AI's sight. Each stays whole and "
                             "checked, no row is deleted and no file is moved, and it can be brought back. Opening it by its number "
                             "says only that it was taken out of view. Nothing is changed until the take-out command is run with "
                             "this fingerprint.")}
