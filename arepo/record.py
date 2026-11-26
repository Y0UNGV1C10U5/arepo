"""Reading the record and proposing changes to it. Shared by the command line and the plug.
Reads return full text. Proposals never touch the record until a person ticks them."""
from __future__ import annotations

import json
import re
import sqlite3
import uuid

from .db import ArepoError, audit, begin_write, now, retired_ids
from .prints import vouch

IMPORTED_NOTE = "Carried over from the old record. Not yet re-ticked in Arepo, so treat it as provisional."
DEFAULT_MAX_CHARS = 20000


from .hidden import is_hidden, not_hidden, refuse_if_hidden


def _row(r):
    return {k: r[k] for k in r.keys()} if r else None


def case_info(con: sqlite3.Connection) -> dict:
    from . import tables
    from .handovers import HANDOVER_SQL, NOT_HANDOVER_SQL          # R143: hand-overs wait for a lane, so open_items counts only the ones with the person
    c = con.execute("SELECT * FROM cases LIMIT 1").fetchone()
    q = lambda sql: con.execute(sql).fetchone()[0]
    out_of_view = q("SELECT count(*) FROM taken_out_now")
    meta = {r["key"]: r["value"] for r in con.execute("SELECT key, value FROM meta")}
    return {
        "case_id": c["case_id"], "title": c["title"], "page_stamp_prefix": c["stamp_prefix"],
        "time_zones": json.loads(c["zones"] or "[]"), "schema_version": meta.get("schema_version"),
        "imported_from_build": meta.get("legacy_build"), "imported_at": meta.get("imported_at"),
        "counts": {
            "facts": q(f"SELECT count(*) FROM facts WHERE status != 'retired' AND {not_hidden('fact_id')}"),
            "facts_imported_not_reticked": q(f"SELECT count(*) FROM facts WHERE status = 'imported' AND {not_hidden('fact_id')}"),
            "documents": q(f"SELECT count(*) FROM documents WHERE {not_hidden('doc_id')}"),
            "pages": q(f"SELECT count(*) FROM pages WHERE {not_hidden('stamp')}"),
            "bank_entries": q(f"SELECT count(*) FROM bank WHERE {not_hidden('bank_id')}"),
            "correspondence": q(f"SELECT count(*) FROM correspondence WHERE {not_hidden('corr_id')}"),
            "contradictions": q(f"SELECT count(*) FROM contradictions WHERE {not_hidden('d_id')}"),
            "clocks": q(f"SELECT count(*) FROM clocks WHERE {not_hidden('clock_id')}"),
            "pending_proposals": q(f"SELECT count(*) FROM proposals WHERE status = 'pending' AND {not_hidden('proposal_id')}"),
            "pending_proposals_by_kind": {r[0]: r[1] for r in con.execute(f"SELECT kind, count(*) FROM proposals WHERE status = 'pending' AND {not_hidden('proposal_id')} GROUP BY kind")},
            "ocr_pages_machine_read": q(f"SELECT count(*) FROM bank WHERE kind = 'ocr_page' AND {not_hidden('bank_id')}"),
            "documents_received_not_yet_looked_at": q(f"SELECT count(*) FROM documents WHERE status = 'received' AND {not_hidden('doc_id')}"),
            "open_items": q(f"SELECT count(*) FROM open_items WHERE status = 'open' AND {NOT_HANDOVER_SQL} AND {not_hidden('item_id')}"),
            "handovers_waiting": q(f"SELECT count(*) FROM open_items WHERE status = 'open' AND {HANDOVER_SQL} AND {not_hidden('item_id')}"),
            "settled_statements": q(f"SELECT count(*) FROM statements WHERE {not_hidden('statement_id')}"),
            "working_notes": q(f"SELECT count(*) FROM notes WHERE {not_hidden('note_id')}"),
            "working_notes_open": q(f"SELECT count(*) FROM notes WHERE status IN ('open','working') AND {not_hidden('note_id')}"),
            "fronts": q(f"SELECT count(*) FROM fronts WHERE kind = 'front' AND {not_hidden('front_id')}"),
            "fronts_active": q(f"SELECT count(*) FROM fronts WHERE kind = 'front' AND state = 'active' AND {not_hidden('front_id')}"),
            "evidence_wanted_still_to_come": q(f"SELECT count(*) FROM evidence_wanted WHERE kind = 'item' AND state IN ('not held','asked for','not sorted') AND {not_hidden('item_id')}"),
            "drafts_and_filings": q(f"SELECT count(*) FROM drafts WHERE {not_hidden('draft_id')}"),
            **tables.case_counts(con),
        },
        **({"out_of_view": f"{out_of_view} thing{'s' if out_of_view != 1 else ''} out of view on Andy's word: not counted, listed or searched here"}
           if out_of_view else {}),
        "workbench": ("Working notes (N1, N2, ...) hold theories, leads, memories, decisions and next steps; fronts (FR1, ...) hold the strategy; "
                      "evidence wanted (L1, ...) lists what's still to come in; drafts and filings (DR1, ...) keep every version of every paper. "
                      "None of them is part of the record."),
    }


def _target_summary(con, kind, target_id):
    if not target_id:
        return None
    if is_hidden(con, target_id):
        return {"open_with": "open_by_number", "id": target_id, "title": "(taken out of view)"}
    if kind in ("bank_section", "bank_pinpoint"):
        r = con.execute("SELECT bank_id, kind, title FROM bank WHERE bank_id = ?", (target_id,)).fetchone()
        return {"open_with": "open_bank", "id": r["bank_id"], "title": r["title"]} if r else None
    if kind == "correspondence":
        r = con.execute("SELECT corr_id, date_text, parties, content FROM correspondence WHERE corr_id = ?", (target_id,)).fetchone()
        return {"open_with": "correspondence", "id": r["corr_id"], "title": f"{r['date_text']} {r['parties']}: {r['content'][:120]}"} if r else None
    if kind == "contradiction":
        r = con.execute("SELECT d_id, title, status FROM contradictions WHERE d_id = ?", (target_id,)).fetchone()
        return {"open_with": "contradictions", "id": r["d_id"], "title": r["title"], "status": r["status"]} if r else None
    if kind == "statement":
        r = con.execute("SELECT statement_id, given_by, settled_at FROM statements WHERE statement_id = ?", (target_id,)).fetchone()
        return {"open_with": "open_statement", "id": r["statement_id"],
                "title": f"Settled statement of {r['given_by']}, {r['settled_at'][:10]}"} if r else None
    if kind == "page":
        return {"open_with": "open_page", "id": target_id}
    return None


def source_card(con: sqlite3.Connection, doc_id: str) -> dict:
    """Where a document's original is and whether it's the same file: what Gate 2 asks before the first claim about it.
    held: 'held, the same file' (its fingerprint matches), 'held, but the file has changed' (it doesn't), 'located by name
    only, not confirmed', or 'not held on this computer'."""
    import os
    from .db import held_file_sha
    if is_hidden(con, doc_id):
        return {"doc_id": doc_id, "held": "taken out of view"}
    d = con.execute("SELECT * FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
    if not d:
        return {"doc_id": doc_id, "held": "no such document in the record"}
    want = d["held_sha256"] or d["sha256"]
    now_sha = held_file_sha(d["held_at"]) if d["held_at"] else None
    if not d["held_at"] or now_sha is None:
        held = "not held on this computer"
    elif want and now_sha != want:
        held = "held, but the file has changed since it was located"
    elif (d["held_how"] or "").startswith("name"):
        held = "located by name only, not confirmed"
    else:
        held = "held, the same file"
    ext = os.path.splitext(d["file_name"] or "")[1].lstrip(".").lower() or None
    return {"doc_id": d["doc_id"], "file": d["file_name"], "held": held, "held_at": d["held_at"] if now_sha else None,
            "file_type": d["container_type"] or ext, "pages": d["page_total"], "fingerprint": (d["sha256"] or "")[:16] or None}


def _cards_for(con, doc_ids, limit: int = 10) -> dict:
    ids = list(dict.fromkeys(i for i in doc_ids if i))
    out = {"documents": [source_card(con, i) for i in ids[:limit]]}
    if len(ids) > limit:
        out["more"] = f"{len(ids) - limit} more documents not shown"
    return out


def open_fact(con: sqlite3.Connection, fact_id: str) -> dict:
    refuse_if_hidden(con, fact_id)
    f = con.execute("SELECT * FROM facts WHERE fact_id = ?", (fact_id,)).fetchone()
    if not f:
        raise ArepoError(f"There's no fact {fact_id} in this record.")
    out = _row(f)
    out["sources"] = []
    for s in con.execute("SELECT * FROM fact_sources WHERE fact_id = ? ORDER BY source_id", (fact_id,)):
        out["sources"].append({"as_written": s["ref_text"], "kind": s["ref_kind"], "resolves": bool(s["resolved"]),
                               "target": _target_summary(con, s["ref_kind"], s["target_id"]) if s["resolved"] else None,
                               "wanted": None if s["resolved"] else s["target_id"]})
    docs = []
    for s_ in out["sources"]:
        t = s_["target"] or {}
        if t.get("open_with") == "open_page":
            r = con.execute("SELECT doc_id FROM pages WHERE stamp = ?", (t["id"],)).fetchone()
            docs += [r[0]] if r else []
        elif t.get("open_with") == "open_bank":
            docs += [r[0] for r in con.execute("SELECT DISTINCT doc_id FROM pages WHERE bank_id = ?", (t["id"],))]
    out["source_cards"] = {**_cards_for(con, docs),
                           "how_read": "The fact's words are the record's; each source is opened with its own tool. A source "
                                       "card says where the original is and whether it's the same file."}
    if not out["sources"]:
        out["source_cards"]["note"] = "This fact cites nothing in the record."
    if f["status"] == "imported":
        out["note"] = IMPORTED_NOTE
    return out


def open_bank(con: sqlite3.Connection, bank_id: str, start_char: int = 0, max_chars: int = DEFAULT_MAX_CHARS) -> dict:
    refuse_if_hidden(con, bank_id)
    b = con.execute("SELECT * FROM bank WHERE bank_id = ?", (bank_id,)).fetchone()
    if not b:
        raise ArepoError(f"There's no banked entry {bank_id}. Banked sections look like S6.13, pinpoints like P6.13.2, machine-read OCR like O0012 or O0012.3.")
    text = b["text"]
    start = max(0, int(start_char))
    end = min(len(text), start + max(1000, int(max_chars)))
    out = {k: b[k] for k in ("bank_id", "kind", "label", "title", "parent_id", "legacy_ref", "grade", "page_num")}
    out.update(text=text[start:end], start_char=start, end_char=end, total_chars=len(text),
               complete=(start == 0 and end == len(text)),
               next_start=(end if end < len(text) else None))
    notes = []
    if b["grade"] == "machine-read":
        notes.append("Machine-read text (OCR). A finding aid: look at the page itself before relying on the exact words.")
    if end < len(text):
        notes.insert(0, f"PARTIAL READ: this is only part of the entry. Don't quote it or rely on it until you've read to the end: "
                        f"call open_bank again with start_char={end}, and keep going until next_start is empty.")
    if notes:
        out["note"] = " ".join(notes)
    out["inside"] = [{"id": r["bank_id"], "kind": r["kind"], "title": r["title"]}
                     for r in con.execute("SELECT bank_id, kind, title FROM bank WHERE parent_id = ? AND " + not_hidden("bank_id") + " ORDER BY line_start", (bank_id,))]
    out["pages_banked_here"] = [r[0] for r in con.execute("SELECT stamp FROM pages WHERE bank_id = ? AND " + not_hidden("stamp") + " ORDER BY stamp", (bank_id,))]
    out["how_read"] = ("machine-read (OCR): a finding aid, not the page's exact words" if b["grade"] == "machine-read"
                       else "word for word, as banked from the old appendix")
    out["source_cards"] = _cards_for(con, [r[0] for r in con.execute(
        "SELECT DISTINCT doc_id FROM pages WHERE (bank_id = ? OR bank_id IN (SELECT bank_id FROM bank WHERE parent_id = ?)) AND " + not_hidden("doc_id") + " ORDER BY doc_id",
        (bank_id, bank_id))])
    return out


def _find_page(con, ref: str):
    r = con.execute("SELECT * FROM pages WHERE stamp = ? OR page_id = ?", (ref, ref)).fetchone()
    if r:
        return r
    m = re.match(r"^(.+?)\s*(?:#|page|p)\s*(\d+)$", ref.strip(), re.I)
    if m:
        return con.execute("SELECT p.* FROM pages p JOIN documents d USING(doc_id) WHERE (d.file_name = ? OR d.doc_id = ?) AND p.page_num = ?",
                           (m.group(1).strip(), m.group(1).strip(), int(m.group(2)))).fetchone()
    return None


def open_page(con: sqlite3.Connection, ref: str) -> dict:
    p = _find_page(con, ref)
    if not p:
        raise ArepoError(f"I can't find the page '{ref}'. Use its stamp (like HILL000123), or the file name and page number ('file.pdf page 3').")
    refuse_if_hidden(con, p["stamp"])
    d = con.execute("SELECT * FROM documents WHERE doc_id = ?", (p["doc_id"],)).fetchone()
    out = {"stamp": p["stamp"], "page_id": p["page_id"], "document": d["file_name"], "doc_id": d["doc_id"],
           "page": p["page_num"], "of": d["page_total"], "document_sha256": d["sha256"], "legacy_ref": p["legacy_ref"],
           "source_card": source_card(con, d["doc_id"])}
    out["looks"] = []
    from .intake import replaced_looks
    replaced = replaced_looks(con, p["page_id"])
    for r in con.execute("SELECT * FROM page_reviews WHERE page_id = ? ORDER BY review_id", (p["page_id"],)):
        out["looks"].append({**{k: r[k] for k in ("review_id", "eyes_on_date", "eyes_on_note", "page_type_seen", "marks_present", "mark_status",
                                                  "flag", "tool_limitation", "disagreement_note", "bank_ref", "bank_ref_kind", "reviewer")},
                             "replaced_by": replaced.get(r["review_id"])})      # a machine look a person's or an AI's look replaced (R120): kept, and says so
    def entry(bank_id):
        b = con.execute("SELECT bank_id, kind, title, grade FROM bank WHERE bank_id = ?", (bank_id,)).fetchone()
        return {"open_with": "open_bank", "id": b["bank_id"], "kind": b["kind"], "title": b["title"],
                "grade": b["grade"] or "word for word"} if b else None
    ids = [p["bank_id"]] if p["bank_id"] else []
    ids += [r[0] for r in con.execute("SELECT DISTINCT bank_id FROM page_reviews WHERE page_id = ? AND bank_id IS NOT NULL", (p["page_id"],))
            if r[0] not in ids]
    if ids:
        out["words_banked_in"] = entry(ids[0])
        if len(ids) > 1:
            out["also_banked_in"] = [entry(i) for i in ids[1:]]
        if out["words_banked_in"] and out["words_banked_in"]["grade"] == "machine-read":
            out["note"] = "This page's words here are machine-read (OCR): a finding aid. Look at the page itself before relying on the exact words."
    looks = out["looks"]
    out["how_read"] = {"looks": len(looks), "eyes_on": sum(1 for x in looks if x.get("eyes_on_date")),
                       "made_at_intake_here": con.execute("SELECT count(*) FROM page_reviews WHERE page_id = ? AND intake_doc IS NOT NULL",
                                                          (p["page_id"],)).fetchone()[0],
                       "note": ("Looks carried over from the old record are kept as they were made; a look made at intake here is "
                                "counted apart. Where looks disagree, each says so.")}
    if not ids:
        kinds = {r["bank_ref_kind"] for r in con.execute("SELECT bank_ref_kind FROM page_reviews WHERE page_id = ?", (p["page_id"],))}
        out["words_banked_in"] = None
        out["note"] = ("This page's words are in an outside OCR bank that isn't loaded into this record yet."
                       if "outside_ocr" in kinds else "This page's words aren't banked yet.")
    return out


def timeline(con: sqlite3.Connection, date_from=None, date_to=None, category=None, tier=None, status=None, limit=100, offset=0) -> dict:
    sql = "SELECT fact_id, date_text, date_start, category, title, tier, status, (SELECT count(*) FROM fact_sources s WHERE s.fact_id = f.fact_id) AS n_sources FROM facts f WHERE status != 'retired' AND " + not_hidden("fact_id")
    args = []
    if date_from:
        sql += " AND coalesce(date_end, date_start) >= ?"; args.append(date_from)
    if date_to:
        sql += " AND date_start <= ?"; args.append(date_to)
    if category:
        sql += " AND category LIKE ?"; args.append(f"%{category}%")
    if tier:
        sql += " AND tier = ?"; args.append(tier)
    if status:
        sql += " AND status = ?"; args.append(status)
    total = con.execute(f"SELECT count(*) FROM ({sql})", args).fetchone()[0]
    sql += " ORDER BY date_start IS NULL, date_start, line_start LIMIT ? OFFSET ?"
    args += [max(1, min(int(limit), 500)), max(0, int(offset))]
    rows = [_row(r) for r in con.execute(sql, args)]
    return {"total": total, "offset": offset, "facts": rows,
            "note": "These are titles only. Open a fact to read it and see the pages it cites."}


def clocks(con: sqlite3.Connection) -> list:
    from .clocks import shown_label
    return [{**_row(r), "label": shown_label(con, r["label"])} for r in con.execute(f"SELECT * FROM clocks WHERE {not_hidden('clock_id')} ORDER BY CAST(substr(clock_id, 2) AS INTEGER)")]


def contradictions(con: sqlite3.Connection, status=None) -> list:
    if status:
        rows = con.execute(f"SELECT * FROM contradictions WHERE status = ? AND {not_hidden('d_id')} ORDER BY CAST(substr(d_id, 2) AS INTEGER)", (status,))
    else:
        rows = con.execute(f"SELECT * FROM contradictions WHERE {not_hidden('d_id')} ORDER BY CAST(substr(d_id, 2) AS INTEGER)")
    return [_row(r) for r in rows]


def correspondence(con: sqlite3.Connection, date_from=None, date_to=None) -> list:
    sql = "SELECT * FROM correspondence WHERE " + not_hidden("corr_id")
    args = []
    if date_from:
        sql += " AND date_text >= ?"; args.append(date_from)
    if date_to:
        sql += " AND date_text <= ?"; args.append(date_to)
    sql += " ORDER BY CAST(substr(corr_id, 2) AS INTEGER)"
    return [_row(r) for r in con.execute(sql, args)]


def to_confirm(con: sqlite3.Connection) -> list:
    """Documents located by name only, waiting for a person to check they're the right files."""
    return [_row(r) for r in con.execute("SELECT doc_id, file_name, held_at FROM documents WHERE held_how = 'name, not yet confirmed' AND " + not_hidden("doc_id") + " ORDER BY doc_id")]


def confirm_held(con: sqlite3.Connection, doc_ids, *, who: str, note: str = "") -> str:
    """A person signs off that the file the record holds for each document is the right one. Doesn't commit."""
    if not who.strip():
        raise ArepoError("Say who is confirming; every confirmation is signed.")
    for d in doc_ids:
        refuse_if_hidden(con, d)               # R101: nothing is signed off on a document that is out of view
    begin_write(con)
    done, skipped, files = [], [], {}
    for d in doc_ids:
        r = con.execute("SELECT held_at, held_sha256 FROM documents WHERE doc_id = ?", (d,)).fetchone()
        if not r or not r["held_at"]:
            skipped.append(d)
            continue
        con.execute("UPDATE documents SET held_how = 'confirmed by a person' WHERE doc_id = ?", (d,))
        done.append(d)
        files[d] = r["held_sha256"]      # the very file signed off, so a sign-off can never travel to another
    if not done:
        con.rollback()
        raise ArepoError(f"None of these documents have a file in the record to confirm: {', '.join(skipped)}.")
    vouch(con, [("document", d) for d in done], who, "confirm-held", None, {"documents": done, "files": files, "note": note})
    return f"Confirmed {len(done)} document{'s' if len(done) != 1 else ''}, signed by {who}." + (
        f" Skipped (no file held): {', '.join(skipped)}." if skipped else "")


def open_items(con: sqlite3.Connection, status: str = "open") -> list:
    from .journal import NOT_JOURNAL_SQL          # R170: a journal entry is its own kind of row here, never an open item with the person
    rows = con.execute(f"SELECT * FROM open_items WHERE (? = 'all' OR status = ?) AND {NOT_JOURNAL_SQL} AND {not_hidden('item_id')} ORDER BY CAST(substr(item_id, 3) AS INTEGER)", (status, status))
    return [_row(r) for r in rows]


def raise_item(con: sqlite3.Connection, text: str, *, who: str, area: str = "", note: str = "") -> str:
    """Add an open item. Returns its id. Doesn't commit."""
    from .db import next_id
    if not text.strip():
        raise ArepoError("An open item needs words saying what needs dealing with.")
    begin_write(con)
    iid = next_id(con, "open_items", "item_id", "OI")
    con.execute("INSERT INTO open_items(item_id, raised_at, raised_by, area, text, status, note) VALUES (?,?,?,?,?, 'open', ?)",
                (iid, now(), who, area or None, text.strip(), note or None))
    audit(con, who, "raise-item", iid, {"area": area, "text": text.strip()})
    return iid


def close_item(con: sqlite3.Connection, item_id: str, *, who: str, note: str = "") -> str:
    begin_write(con)
    refuse_if_hidden(con, item_id)
    r = con.execute("SELECT status FROM open_items WHERE item_id = ?", (item_id,)).fetchone()
    if not r:
        raise ArepoError(f"There's no open item {item_id}.")
    if r["status"] == "closed":
        raise ArepoError(f"{item_id} is already closed.")
    con.execute("UPDATE open_items SET status = 'closed', closed_at = ?, closed_by = ?, note = coalesce(note || ' | ', '') || ? WHERE item_id = ?",
                (now(), who, note, item_id))
    audit(con, who, "close-item", item_id, {"note": note})
    return f"Closed {item_id}."


def bank_id_for_label(con: sqlite3.Connection, ident: str) -> str | None:
    """The banked entry a reference means when it is written by its label and not its id. The registers carry a letter's bank
    reference as "6.139.2" or "§6.139.2"; the entry's id is P6.139.2 (a pinpoint) or S6.139 (a section). Also the right label
    behind the wrong letter ("S6.139.2"). None unless exactly one section or pinpoint has that label."""
    t = (ident or "").strip().strip("[]()").replace("§", "").strip()
    if not re.search(r"\d", t):
        return None
    for label in (t, t[1:] if t[:1] in ("S", "P") else ""):
        if not label:
            continue
        rows = con.execute("SELECT bank_id FROM bank WHERE label = ? AND kind IN ('section', 'pinpoint')", (label,)).fetchall()
        if len(rows) == 1:
            return rows[0][0]
    return None


def open_any(con: sqlite3.Connection, ident: str, history: bool = False) -> dict:
    from .notes import open_note, open_statement
    i = ident.strip()
    refuse_if_hidden(con, i)
    if re.match(r"^F\d+$", i):
        return open_fact(con, i)
    if re.match(r"^FR\d+$", i):
        from .fronts import open_front
        return open_front(con, i, history=history)
    if re.match(r"^DR\d+$", i):
        from .drafts import open_draft
        return open_draft(con, i, history=history)
    if re.match(r"^LN?\d+(?:\s*[–-]\s*L?\d+)?$", i):
        from .evidence import LOOKS_LIKE, open_evidence
        if con.execute("SELECT 1 FROM evidence_wanted WHERE item_id = ?", (i,)).fetchone():
            return open_evidence(con, i, history=history)
        if not con.execute("SELECT 1 FROM pages WHERE stamp = ?", (i,)).fetchone():
            raise ArepoError(f"There's no evidence-wanted item {i}. {LOOKS_LIKE}")
    if re.match(r"^N\d+$", i):
        return open_note(con, i, history=history)
    if re.match(r"^RU\d+$", i):
        from .joins import open_ruling
        return open_ruling(con, i, history=history)
    if re.match(r"^Q\d+$", i):
        from .joins import open_decision
        return open_decision(con, i, history=history)
    if re.match(r"^ST\d+$", i):
        return open_statement(con, i)
    if re.match(r"^[SPO]\S+$", i) and con.execute("SELECT 1 FROM bank WHERE bank_id = ?", (i,)).fetchone():
        return open_bank(con, i)
    by_label = bank_id_for_label(con, i)       # a bank reference as the registers write it: "6.139.2", "§6.139.2", or "S6.139.2"
    if by_label:
        return open_bank(con, by_label)        # open_bank refuses a thing taken out of view, as for any id
    if re.match(r"^JE\d+$", i):                   # R170: a journal entry (its own kind of open-items row)
        from .journal import open_entry
        return open_entry(con, i)
    if re.match(r"^OI\d+$", i):
        r = con.execute("SELECT * FROM open_items WHERE item_id = ?", (i,)).fetchone()
        if r:
            return _row(r)
    for pattern, table, idcol in ((r"^C\d+$", "correspondence", "corr_id"), (r"^D\d+$", "contradictions", "d_id"), (r"^K\d+$", "clocks", "clock_id")):
        if re.match(pattern, i):
            r = con.execute(f"SELECT * FROM {table} WHERE {idcol} = ?", (i,)).fetchone()
            if r:
                out = _row(r)
                if r["from_proposal"]:
                    from .proposals import rests_on
                    out["rests_on"] = rests_on(con, i)
                if r["version"] > 1:
                    from .proposals import versions
                    out["versions"] = versions(con, i)
                    out["note"] = (f"{i} has changed by ticked changes; it's at version {r['version']}. Every earlier version is "
                                   "kept, with why it changed, who ticked it and what it rests on.")
                return out
    from .tables import open_by_id        # DK (docket), DV (discovery), AU (authorities), CT (costs): before the fall-through to a page
    page = open_by_id(con, i, history)
    if page is not None:
        return page
    if re.match(r"^DOC\d+$", i):
        d = con.execute("SELECT * FROM documents WHERE doc_id = ?", (i,)).fetchone()
        if d:
            out = _row(d)
            out["pages"] = [r[0] for r in con.execute("SELECT stamp FROM pages WHERE doc_id = ? ORDER BY page_num", (i,))]
            return out
    return open_page(con, i)


# ------------------------------------------------------------------------------------------------- proposals
def propose_fact(con: sqlite3.Connection, *, date_text: str, title: str, body: str, sources, proposed_by: str, tier: str = "record") -> dict:
    if not (date_text and title and body):
        raise ArepoError("A proposed fact needs a date, a one-line title and the words of the fact.")
    if tier not in ("record", "testimony", "inference", "analysis", "computed", "fact", "untagged"):
        raise ArepoError("The tier must be one of: record, testimony, inference, analysis, computed, fact, untagged.")
    sources = [s.strip() for s in (sources or []) if s and s.strip()]
    if not sources:
        raise ArepoError("A proposed fact must cite at least one page stamp, banked entry, letter or settled statement. Facts without a source don't go in the record.")
    begin_write(con)
    notes = [s for s in sources if con.execute("SELECT 1 FROM notes WHERE note_id = ?", (s,)).fetchone()]
    if notes:
        con.rollback()
        raise ArepoError(f"{', '.join(notes)} {'is a working note' if len(notes) == 1 else 'are working notes'}. A note is thinking, not a source: "
                         "cite the page, banked entry, letter or settled statement it rests on. Nothing was proposed.")
    checked = [{"source": s, "found": _source_kind(con, s) is not None} for s in sources]
    missing = [c["source"] for c in checked if not c["found"]]
    if missing:
        con.rollback()
        raise ArepoError(f"These cited sources aren't in this record: {', '.join(missing)}. Every source must be a real page stamp (HILL000123), "
                         "banked entry (S6.13, P6.13.2, O0012.3), letter (C12) or settled statement (ST3). Nothing was proposed.")
    retagged = ""
    if all(_source_kind(con, s) == "statement" for s in sources) and tier in ("record", "fact"):
        tier = "testimony"
        retagged = " Tagged testimony: it rests only on a settled statement, not on a page."
    pid = "PR-" + uuid.uuid4().hex[:10]
    payload = {"date_text": date_text, "title": title, "body": body, "sources": sources, "tier": tier}
    from .proposals import payload_sha
    stored = json.dumps(payload, ensure_ascii=False)
    con.execute("INSERT INTO proposals(proposal_id, kind, payload_json, proposed_by, proposed_at, status) VALUES (?,?,?,?,?,'pending')",
                (pid, "fact", stored, proposed_by, now()))
    audit(con, proposed_by, "propose", pid, {"kind": "fact", "title": title, "sources": sources, "sha256": payload_sha(stored)})
    con.commit()
    return {"proposal_id": pid, "status": "pending", "sources_checked": checked, "tier": tier,
            "message": "Proposed. It is not in the record. It waits for a person's tick." + retagged}


def _source_kind(con: sqlite3.Connection, s: str):
    """What a cited source is in this record: (fact_sources ref_kind) or None if it isn't here."""
    b = con.execute("SELECT kind, parent_id FROM bank WHERE bank_id = ?", (s,)).fetchone()
    if b:
        # Machine text read at an intake that hasn't finished isn't in the record yet (the outside review's B16).
        if con.execute("SELECT 1 FROM intakes WHERE status = 'open' AND bank_file IN (?, ?)", (s, b["parent_id"])).fetchone():
            return None
        return "bank_pinpoint" if b["kind"] in ("pinpoint", "ocr_page") else "bank_section"
    if con.execute("SELECT 1 FROM pages p JOIN documents d ON d.doc_id = p.doc_id WHERE p.stamp = ? AND d.status = 'in record'",
                   (s,)).fetchone():
        return "page"
    if con.execute("SELECT 1 FROM correspondence WHERE corr_id = ?", (s,)).fetchone():
        return "correspondence"
    if con.execute("SELECT 1 FROM statements WHERE statement_id = ?", (s,)).fetchone():
        return "statement"
    return None


def decide_proposal(con: sqlite3.Connection, proposal_id: str, *, accept: bool, who: str, note: str = "") -> str:
    from .importers.legacy_spine import parse_date
    if not who.strip():
        raise ArepoError("Say who is deciding; every tick is signed.")
    begin_write(con)
    p = con.execute("SELECT * FROM proposals WHERE proposal_id = ?", (proposal_id,)).fetchone()
    if not p:
        con.rollback()
        raise ArepoError(f"There's no proposal {proposal_id}.")
    if p["status"] != "pending":
        con.rollback()
        raise ArepoError(f"Proposal {proposal_id} was already {p['status']}.")
    if accept:
        # What's ticked is exactly what was proposed: its words still match the fingerprint its log entry carries (C5).
        from .proposals import payload_sha
        logged = con.execute("SELECT detail_json FROM audit WHERE action = 'propose' AND object_id = ? ORDER BY seq DESC LIMIT 1",
                             (proposal_id,)).fetchone()
        said = json.loads(logged[0]).get("sha256") if logged else None
        if said and said != payload_sha(p["payload_json"]):
            con.rollback()
            raise ArepoError(f"Proposal {proposal_id}'s words aren't the ones that were proposed, so it can't be ticked in. Nothing changed. "
                             "Reject it, and have it proposed again.")
    if accept and p["kind"] != "fact":
        from .proposals import KINDS, accept as accept_row, accept_change
        if p["kind"] not in KINDS and p["kind"] != "change":
            con.rollback()
            raise ArepoError(f"Proposal {proposal_id} is a kind this Arepo can't tick in ({p['kind']}). Reject it, or update Arepo.")
        t = now()
        try:
            msg = (accept_change if p["kind"] == "change" else accept_row)(con, p, who=who, note=note, at=t)
            con.execute("UPDATE proposals SET status='accepted', decided_by=?, decided_at=?, decision_note=? WHERE proposal_id=?", (who, t, note, proposal_id))
        except Exception:
            con.rollback()
            raise
        return msg
    if accept:
        gone = [s for s in json.loads(p["payload_json"]).get("sources", []) if _source_kind(con, s) is None]
        if gone:
            con.rollback()
            raise ArepoError(f"Proposal {proposal_id} cites sources that aren't in the record now: {', '.join(gone)}. "
                             "It can't be ticked in as it stands; reject it, or have it proposed again with real sources.")
    t = now()
    if not accept:
        con.execute("UPDATE proposals SET status='rejected', decided_by=?, decided_at=?, decision_note=? WHERE proposal_id=?", (who, t, note, proposal_id))
        audit(con, who, "reject", proposal_id, {"note": note})
        from .tables import discovery as _discovery
        _discovery.after_reject(con, proposal_id, who)
        return f"Rejected {proposal_id}. Nothing changed in the record."
    payload = json.loads(p["payload_json"])
    n = con.execute("SELECT count(*) FROM facts").fetchone()[0]
    fid = f"F{n + 1:04d}"
    gone = retired_ids(con)         # a number that was erased for good is never given out again (R101)
    while fid in gone or con.execute("SELECT 1 FROM facts WHERE fact_id = ?", (fid,)).fetchone():
        n += 1
        fid = f"F{n + 1:04d}"
    start, end, prec = parse_date(payload["date_text"])
    case_id = con.execute("SELECT case_id FROM cases LIMIT 1").fetchone()[0]
    con.execute("INSERT INTO facts(fact_id, case_id, date_text, date_start, date_end, date_precision, category, title, body, tier, status, created_at, created_by, legacy_ref, line_start) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                (fid, case_id, payload["date_text"], start, end, prec, payload.get("category"), payload["title"], payload["body"],
                 payload.get("tier", "record"), "approved", t, who, f"proposal {proposal_id} by {p['proposed_by']}"))
    for k, s in enumerate(payload["sources"], start=1):
        con.execute("INSERT INTO fact_sources(source_id, fact_id, ref_text, ref_kind, target_id, resolved) VALUES (?,?,?,?,?,1)",
                    (f"{fid}.{k}", fid, s, _source_kind(con, s), s))
    con.execute("INSERT INTO search_index(kind, object_id, title, text) VALUES ('fact', ?, ?, ?)", (fid, payload["title"], payload["body"]))
    con.execute("UPDATE proposals SET status='accepted', decided_by=?, decided_at=?, decision_note=? WHERE proposal_id=?", (who, t, note, proposal_id))
    vouch(con, [("fact", fid)], who, "accept", proposal_id, {"fact_id": fid, "note": note})
    return f"Accepted {proposal_id}. It is now fact {fid}, ticked by {who}."
