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
    # the four tables of format 12 (workbench-class: every version kept)
    "docket entry": ("docket", "docket_id", "", [("docket_versions", "docket_id")]),
    "discovery item": ("discovery", "discovery_id", "", [("discovery_versions", "discovery_id")]),
    "authority": ("authorities", "authority_id", "", [("authority_versions", "authority_id"), ("authority_uses", "authority_id")]),
    "cost": ("costs", "cost_id", "", [("cost_versions", "cost_id")]),
}
# Rows of these kinds REST on a document or a page of it (a paper column names it): they go out of view with it, and come back with it.
# What each id-holding column of the four tables does when what it names goes (decided column by column):
#   goes out of view with it, and blocks an erase until named: docket doc_id, first_stamp, last_stamp, register_stamp;
#       discovery paper_doc, transcript_doc, proof_stamp, and clock_proposal (a proposal); costs proof_doc, proof_stamp, ruling_stamp
#   cleared by a new version when it is erased (its old versions are in erase.HISTORY): authorities copy_doc, copy_stamp (and the
#       authority drops to needs re-check); discovery in_reply_to, draft_id
#   deleted with it: authority_uses.used_in (arepo.erase.LINKS)
GOES_WITH_DOCUMENT = ("docket entry", "discovery item", "cost")
PAPER_COLUMNS = (("docket", "docket_id", ("doc_id", "first_stamp", "last_stamp", "register_stamp"), "a docket entry rests on it"),
                 ("discovery", "discovery_id", ("paper_doc", "transcript_doc", "proof_stamp"), "a discovery item rests on it"),
                 ("costs", "cost_id", ("proof_doc", "proof_stamp", "ruling_stamp"), "a cost rests on it"))
CLEARED_COLUMNS = (("authorities", "authority_id", ("copy_doc", "copy_stamp"), "an authority's copy is it (the link is cleared and the authority needs re-checking if it goes)"),
                   ("discovery", "discovery_id", ("in_reply_to",), "a response names it as its request (cleared if it goes)"),
                   ("discovery", "discovery_id", ("draft_id",), "a discovery item names it as its draft (cleared if it goes)"))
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
    if r["change"] == "erased":
        return (f"{item_id} was erased from the record for good on {r['at'][:10]}, on {r['by']}'s word. Nothing of it is kept, and its number "
                "is never used again.")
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
def _own_ids(con: sqlite3.Connection, kind: str, item_id: str) -> set:
    """The ids that are this thing: itself and, for a document, its pages' stamps and ids and its banked words."""
    own = {item_id}
    if kind == "document":
        for sql in ("SELECT stamp FROM pages WHERE doc_id = ?", "SELECT page_id FROM pages WHERE doc_id = ?",
                    "SELECT bank_id FROM pages WHERE doc_id = ? AND bank_id IS NOT NULL",
                    # the document's own banked words too: the file-level entry (intakes.bank_file) and every entry under either
                    "SELECT bank_file FROM intakes WHERE doc_id = ? AND bank_file IS NOT NULL",
                    "SELECT b.bank_id FROM bank b WHERE b.parent_id IN (SELECT bank_id FROM pages WHERE doc_id = ? AND bank_id IS NOT NULL "
                    "UNION SELECT bank_file FROM intakes WHERE doc_id = ? AND bank_file IS NOT NULL)"):
            own |= {r[0] for r in con.execute(sql, (item_id,) * sql.count("?"))}
    return own


NAMED_ONCE = "named it once, in an older version; it rests on other paper now"
VERSIONS = {"docket": "docket_versions", "discovery": "discovery_versions", "authorities": "authority_versions", "costs": "cost_versions"}


def named_once(con: sqlite3.Connection, kind: str, item_id: str) -> list:
    """Rows of the four tables that named this document (or a page of it) only in an OLDER version, and rest on other paper now
    (Claude's P4). Ids and kinds only. Their old versions keep the id (erase.HISTORY); the rows stay as they are."""
    if kind != "document":
        return []
    own = _own_ids(con, kind, item_id)
    marks = ",".join("?" * len(own))
    args = tuple(sorted(own))
    now_resting = {o["id"] for o in _rests_on(con, kind, item_id, set()) if o["side"] in ("table", "workbench")}
    out = {}
    for table, idc, cols, _ in PAPER_COLUMNS + CLEARED_COLUMNS[:1]:
        where = " OR ".join(f"{c} IN ({marks})" for c in cols)
        for (other,) in con.execute(f"SELECT DISTINCT {idc} FROM {VERSIONS[table]} WHERE {where}", args * len(cols)):
            if other not in now_resting and other not in own:
                out[other] = {"id": other, "kind": kind_of(con, other) or "something", "how": NAMED_ONCE}
    return [out[k] for k in sorted(out)]


def _rests_on(con: sqlite3.Connection, kind: str, item_id: str, ids: set) -> list:
    """Other things that point at this one (ids and kinds only, never their words), split into the record and the workbench.
    Taking it out of view leaves them all as they are; the preview says what they are so Andy can see what would lose its
    source in view."""
    own = _own_ids(con, kind, item_id)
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
    for side, groups in (("table", PAPER_COLUMNS), ("workbench", CLEARED_COLUMNS)):
        for table, idc, cols, how in groups:
            where = " OR ".join(f"{c} IN ({marks})" for c in cols)
            for (other,) in con.execute(f"SELECT {idc} FROM {table} WHERE {where}", args * len(cols)):
                if other not in ids and other not in own:
                    out.append({"id": other, "kind": kind_of(con, other) or "something", "side": side, "how": how})
    for (other,) in con.execute(f"SELECT authority_id FROM authority_uses WHERE used_in IN ({marks})", args):
        if other not in ids and other not in own:
            out.append({"id": other, "kind": "authority", "side": "workbench", "how": "an authority is used in it (the use goes with it)"})
    for (other,) in con.execute(f"SELECT discovery_id FROM discovery WHERE clock_proposal IN ({marks})", args):
        if other not in ids and other not in own:
            out.append({"id": other, "kind": "discovery item", "side": "table", "how": "a discovery item rests on this clock proposal"})
    if kind == "discovery item":                 # DESIGN 3.2: a request with a ticked clock: the clock is record and is not touched
        row = con.execute("SELECT clock_proposal FROM discovery WHERE discovery_id = ?", (item_id,)).fetchone()
        if row and row[0]:
            for (k, st) in con.execute("SELECT clock_id, status FROM clocks WHERE from_proposal = ?", (row[0],)).fetchall():
                n = con.execute("SELECT count(*) FROM discovery WHERE in_reply_to = ?", (item_id,)).fetchone()[0]
                out.append({"id": k, "kind": "clock", "side": "warning",
                            "how": "a clock was ticked from this request and stays as it is (a clock is record)"
                                   + (f"; {n} response{'s' if n != 1 else ''} answer{'s' if n == 1 else ''} this request" if n else "")})
    from .journal import naming                  # R170: a journal entry that names it holds words about it, so an erase waits for it too
    for other in naming(con, own):
        if other not in ids and other not in own:
            out.append({"id": other, "kind": "open item", "side": "table", "how": "a journal entry names it"})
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


def cascade(con: sqlite3.Connection, ids) -> dict:
    """{row id: the document it rests on}: the docket, discovery and cost rows that go out of view with a document being taken out, as
    each says NOW (a paper column naming the document or one of its pages). Rows already out of view, or in the same command, are left."""
    ids = list(ids)
    out = {}
    for i in ids:
        if kind_of(con, i) != "document":
            continue
        for r in _rests_on(con, "document", i, set(ids)):
            if r["side"] == "table" and r["kind"] in GOES_WITH_DOCUMENT and r["id"] not in out and not is_hidden(con, r["id"]):
                out[r["id"]] = i
    return out


def _item(con, i: str, kind: str, idset: set) -> dict:
    rows = _rows(con, kind, i)
    once = named_once(con, kind, i)
    return {"id": i, "kind": kind, "rows": {t: len(r) for t, r in rows.items()},
            "searchable_rows": con.execute("SELECT count(*) FROM search_index WHERE object_id = ?", (i,)).fetchone()[0],
            "rests_on_it": _rests_on(con, kind, i, idset), "files": _files(con, kind, i), "words_sha256": words_sha(con, kind, i),
            **({"named_it_once": once} if once else {})}


def preview(con: sqlite3.Connection, ids) -> dict:
    """What taking these out of view would touch, and a fingerprint of all of it and the log's last line. A plain read: nothing
    is written, so the database file is the same afterwards. take_out refuses a fingerprint that doesn't match the record now."""
    ids = _ids(ids)
    items = []
    goes = cascade(con, ids)                    # rows that go out of view with a document: listed, counted in the fingerprint
    idset = set(ids) | set(goes)
    for i in ids:
        kind = _check_can(con, i)
        item = _item(con, i, kind, idset)
        mine = [{"id": r, "kind": kind_of(con, r)} for r, d in sorted(goes.items()) if d == i]
        if mine:
            item["with_it"] = mine
        items.append(item)
    for r, d in sorted(goes.items()):
        items.append({**_item(con, r, kind_of(con, r), idset), "with": d})
    last = con.execute("SELECT seq, hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
    body = {"items": items, "log_last": [last["seq"], last["hash"]] if last else None}
    fp = hashlib.sha256(canonical(["take-out preview", body]).encode("utf-8")).hexdigest()
    return {"preview_sha256": fp, **body,
            "what_happens": ("Each goes out of every list, page, search and session start, and out of the AI's sight. Each stays whole and "
                             "checked, no row is deleted and no file is moved, and it can be brought back. Opening it by its number "
                             "says only that it was taken out of view. Nothing is changed until the take-out command is run with "
                             "this fingerprint.")}


# ------------------------------------------------------------------------------------------------------- the two changes
def change_sha(row) -> str:
    """The fingerprint of one change: which thing, which way, when, on whose word and why, and its words as they stood."""
    return hashlib.sha256(canonical(["taken out", row["seq"], row["item_id"], row["kind"], row["change"], row["at"], row["by"],
                                     row["why"], row["words_sha256"]]).encode("utf-8")).hexdigest()


def _who(con: sqlite3.Connection, who: str) -> str:
    who = (who or "").strip()
    if who.casefold() != owner(con).casefold():
        raise ArepoError(f"Only {owner(con)}, whose record this is, can take something out of view or bring it back. "
                         f"`--who {who or '(nothing)'}` isn't him. Nothing was changed.")
    return owner(con)


def _write(con: sqlite3.Connection, item_id: str, kind: str, change: str, who: str, why: str, extra: dict) -> sqlite3.Row:
    cur = con.execute("INSERT INTO taken_out(item_id, kind, change, at, by, why, words_sha256, detail_json) VALUES (?,?,?,?,?,?,?,?)",
                      (item_id, kind, change, now(), who, why, words_sha(con, kind, item_id), canonical(extra)))
    row = con.execute("SELECT * FROM taken_out WHERE seq = ?", (cur.lastrowid,)).fetchone()
    action = "take-out" if change == "out of view" else "bring-back"
    audit(con, who, action, item_id, {"change": change, "kind": kind, "why": why, "changes": {str(row["seq"]): change_sha(row)}, **extra})
    return row


def _withdraw(con: sqlite3.Connection, item_id: str) -> int:
    """Take the thing's rows out of search (they come back with it). Returns how many were taken out."""
    from .search import unindex
    return unindex(con, item_id)


def take_out(con: sqlite3.Connection, ids, *, who: str, why: str, preview_sha256: str, commit: bool = True) -> dict:
    """Take things out of view, on the owner's word only, and only after a preview of exactly these things (its fingerprint must
    still match the record). All of it or none. Each goes in as its own row and its own log line."""
    ids = _ids(ids)
    why = (why or "").strip()
    if not why:
        raise ArepoError("Say why: a few words, kept with the change for good. Nothing was changed.")
    begin_write(con)
    try:
        who = _who(con, who)
        if not preview_sha256:
            raise ArepoError("Run `arepo take-out-preview` for exactly these first and give its fingerprint as --preview. Nothing was changed.")
        goes = cascade(con, ids)
        for i in list(ids) + sorted(goes):
            kind = _check_can(con, i) if i in ids else kind_of(con, i)
            if why_repeats_it(con, kind, i, why):
                raise ArepoError(f"The why repeats {i}'s own words. The log keeps a why for good, so say it in your own words, "
                                 "without quoting what is being taken out. Nothing was changed.")
        if preview(con, ids)["preview_sha256"] != preview_sha256.strip().lower():
            raise ArepoError("That preview is out of date: the record has changed since it was made, or it was made for other things. "
                             "Run `arepo take-out-preview` again and show Andy what it says now. Nothing was changed.")
        done = []
        fp = preview_sha256.strip().lower()
        for i in ids:
            kind = kind_of(con, i)
            with_it = sorted(r for r, d in goes.items() if d == i)
            row = _write(con, i, kind, "out of view", who, why, {"preview_sha256": fp, **({"with_it": with_it} if with_it else {})})
            _withdraw(con, i)
            done.append({"id": i, "kind": kind, "seq": row["seq"]})
        for r, d in sorted(goes.items()):          # each row that went with a document is its own take-out row and its own log line
            kind = kind_of(con, r)
            row = _write(con, r, kind, "out of view", who, why, {"preview_sha256": fp, "with": d})
            _withdraw(con, r)
            done.append({"id": r, "kind": kind, "seq": row["seq"], "with": d})
        if commit:
            con.commit()
        also = [d["id"] for d in done if d.get("with")]
        return {"taken_out": done, "message": f"Taken out of view: {', '.join(ids)}"
                                             + (f", and with them the rows resting on them: {', '.join(also)}" if also else "")
                                             + ". Each is kept whole and can be brought back "
                                             "(`arepo bring-back`); no file was moved and nothing was deleted."}
    except Exception:
        if commit:
            con.rollback()
        raise


def bring_back(con: sqlite3.Connection, item_id: str, *, who: str, why: str, commit: bool = True) -> dict:
    """Bring one thing that is out of view back into view, on the owner's word only, as its own change."""
    item_id = (item_id or "").strip()
    why = (why or "").strip()
    if not why:
        raise ArepoError("Say why: a few words, kept with the change. Nothing was changed.")
    begin_write(con)
    try:
        who = _who(con, who)
        r = last_change(con, item_id)
        if r and r["change"] == "erased":
            raise ArepoError(f"{item_id} was erased for good on {r['at'][:10]}: it can't be brought back. Nothing was changed.")
        if not r or r["change"] != "out of view":
            raise ArepoError(f"{item_id} isn't out of view" + (" (it is part of a document taken out: bring that back)" if is_hidden(con, item_id) else "")
                             + ". Nothing was changed.")
        if r["kind"] in GOES_WITH_DOCUMENT:           # a row on a paper that is still out of view can't come back alone (DESIGN 3.4: proof out of view)
            for table, idc, cols, _ in PAPER_COLUMNS:
                row_now = con.execute(f"SELECT {', '.join(cols)} FROM {table} WHERE {idc} = ?", (item_id,)).fetchone()
                for paper in dict.fromkeys(v for v in (row_now or ()) if v):
                    if is_hidden(con, paper):
                        doc = con.execute("SELECT doc_id FROM pages WHERE stamp = ?", (paper,)).fetchone()
                        raise ArepoError(f"{item_id} rests on {paper}" + (f" (a page of {doc[0]})" if doc else "") + ", which is still out of view. "
                                         f"Bring {doc[0] if doc else paper} back first (it brings {item_id} back with it), or leave {item_id} out. Nothing was changed.")
        row = _write(con, item_id, r["kind"], "brought back", who, why, {})
        from .search import reindex
        reindex(con, item_id)
        # the rows that went out of view WITH this thing (named in its take-out line) come back with it, each as its own change;
        # one that was brought back and taken out again since, or taken out on its own, has another latest change and stays out
        mine = json.loads(r["detail_json"] or "{}")
        back = []
        for rid in mine.get("with_it") or []:
            last = last_change(con, rid)
            d = json.loads(last["detail_json"] or "{}") if last else {}
            if last and last["change"] == "out of view" and d.get("with") == item_id and d.get("preview_sha256") == mine.get("preview_sha256"):
                _write(con, rid, last["kind"], "brought back", who, why, {})
                reindex(con, rid)
                back.append(rid)
        if commit:
            con.commit()
        return {"brought_back": item_id, "seq": row["seq"], **({"brought_back_with": back} if back else {}),
                "message": f"{item_id} is back in view, as it was" + (f", and with it {', '.join(back)}" if back else "") + "."}
    except Exception:
        if commit:
            con.rollback()
        raise


# ------------------------------------------------------------------------------------------------------------ the list
def taken_out_list(con: sqlite3.Connection) -> dict:
    """What is out of view now: kind, id, when, who and why. No words of any of it."""
    rows = [{"kind": r["kind"], "id": r["item_id"], "when": r["at"], "who": r["by"], "why": r["why"]}
            for r in con.execute("SELECT t.* FROM taken_out t WHERE t.change = 'out of view' AND t.seq = "
                                 "(SELECT max(seq) FROM taken_out WHERE item_id = t.item_id) ORDER BY t.seq")]
    erased = [{"kind": r["kind"], "id": r["item_id"], "when": r["at"], "who": r["by"], "why": r["why"]}
              for r in con.execute("SELECT * FROM taken_out WHERE change = 'erased' ORDER BY seq")]
    return {"count": len(rows), "out_of_view": rows, **({"erased": erased} if erased else {}),
            "note": "Kind, number, when, on whose word and why: none of their words. `arepo taken-out --show ID` prints a thing's words."}


def show(con: sqlite3.Connection, item_id: str) -> dict:
    """A thing that is out of view, in its own words, for Andy. It brings the words back into the AI's sight, so the guard asks first."""
    item_id = (item_id or "").strip()
    r = last_change(con, item_id)
    if r and r["change"] == "erased":
        raise ArepoError(notice(con, item_id))
    if not r or r["change"] == "brought back":
        raise ArepoError(f"{item_id} isn't out of view.")
    out = {"id": item_id, "kind": r["kind"], "taken_out": {"when": r["at"], "who": r["by"], "why": r["why"]},
           "its_words": _rows(con, r["kind"], item_id)}
    try:          # R101 erase: where its files are (the places carry words, so only here, asked first): a place to name with --and-originals
        from .erase import _spec
        spec = _spec(con, r["kind"], item_id)
        out["its_files"] = {"arepos_own_copies": [f["place"] for f in spec["files"]], "your_originals": [o["place"] for o in spec["originals"]]}
    except Exception:
        pass
    return out
