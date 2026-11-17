"""Fingerprints the log vouches for (the outside review of 10 November 2026, B1 and C1).

What the record says in its own words is fingerprinted when Arepo writes it: every fact with its sources, every banked text,
every document with its pages, every section carried over from the old record. The log entry made in the same transaction
vouches for those fingerprints: it carries how many there are and one fingerprint of the whole set. The record check works
each one out again from what's there now, so anything changed or added outside Arepo, anything gone, and any fingerprint
rewritten to hide a change turns the check red. Triggers refuse the ordinary ways of making those changes as well; the
fingerprints catch the rest, and the log is a chain, so rewriting it to match breaks the chain or its last fingerprint.

Where something may legitimately change later (a document's file being found or confirmed, an OCR file's words filled in at
the end of intake), the code that changes it vouches for it again in its own log entry; the newest print is the one checked."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import defaultdict

from .db import ArepoError, audit, canonical

FACT = ("fact_id", "case_id", "date_text", "date_start", "date_end", "date_precision", "category", "title", "body", "tier",
        "status", "created_at", "created_by", "legacy_ref", "line_start")
SOURCE = ("source_id", "fact_id", "ref_text", "ref_kind", "target_id", "resolved", "note")
BANK = ("bank_id", "kind", "label", "title", "text", "parent_id", "line_start", "line_end", "legacy_ref", "grade", "page_num",
        "added_at")
DOCUMENT = ("doc_id", "case_id", "file_name", "file_path", "sha256", "container_type", "source_location", "page_total",
            "added_at", "legacy_ref", "status", "held_at", "held_sha256", "held_how")
PAGE = ("page_id", "page_num", "stamp", "legacy_ref")
SECTION = ("section_id", "heading", "text", "line_start", "line_end", "source_file")
KINDS = ("fact", "bank", "document", "legacy_section")
WORDS = {"fact": "facts", "bank": "banked texts", "document": "documents", "legacy_section": "sections of the old record"}


def _sha(obj) -> str:
    return hashlib.sha256(canonical(obj).encode("utf-8")).hexdigest()


def _cols(row, cols) -> list:
    return [row[c] for c in cols]


def current(con: sqlite3.Connection, kind: str, ids=None) -> dict:
    """{id: fingerprint} for every object of a kind as it stands now (or only those named)."""
    want = None if ids is None else set(ids)
    keep = (lambda i: True) if want is None else (lambda i: i in want)
    out = {}
    if kind == "fact":
        sources = defaultdict(list)
        for r in con.execute(f"SELECT {', '.join(SOURCE)} FROM fact_sources ORDER BY source_id"):
            if keep(r["fact_id"]):
                sources[r["fact_id"]].append(_cols(r, SOURCE))
        for r in con.execute(f"SELECT {', '.join(FACT)} FROM facts"):
            if keep(r["fact_id"]):
                out[r["fact_id"]] = _sha({"fact": _cols(r, FACT), "sources": sources.get(r["fact_id"], [])})
    elif kind == "bank":
        for r in con.execute(f"SELECT {', '.join(BANK)} FROM bank"):
            if keep(r["bank_id"]):
                out[r["bank_id"]] = _sha(_cols(r, BANK))
    elif kind == "document":
        pages = defaultdict(list)
        for r in con.execute(f"SELECT doc_id, {', '.join(PAGE)} FROM pages ORDER BY page_id"):
            if keep(r["doc_id"]):
                pages[r["doc_id"]].append(_cols(r, PAGE))
        for r in con.execute(f"SELECT {', '.join(DOCUMENT)} FROM documents"):
            if keep(r["doc_id"]):
                out[r["doc_id"]] = _sha({"document": _cols(r, DOCUMENT), "pages": pages.get(r["doc_id"], [])})
    elif kind == "legacy_section":
        for r in con.execute(f"SELECT {', '.join(SECTION)} FROM legacy_sections"):
            if keep(r["section_id"]):
                out[r["section_id"]] = _sha(_cols(r, SECTION))
    else:
        raise ArepoError(f"There's no kind of fingerprint called {kind}.")
    return out


def everything(con: sqlite3.Connection) -> list:
    """Every object that carries a fingerprint, as (kind, id)."""
    return [(k, i) for k in KINDS for i in current(con, k)]


def vouch(con: sqlite3.Connection, objects, who: str, action: str, object_id=None, detail=None) -> str:
    """Fingerprint each (kind, id) as it stands now and write the one log entry for this change, vouching for them all.
    Returns the log entry's hash. The caller holds the write and commits."""
    wanted = defaultdict(set)
    for kind, oid in objects:
        wanted[kind].add(oid)
    rows = []
    for kind in sorted(wanted):
        found = current(con, kind, wanted[kind])
        gone = sorted(wanted[kind] - set(found))
        if gone:
            raise ArepoError(f"Can't fingerprint {', '.join(gone[:5])}: not in the record. Nothing was changed.")
        rows += [[kind, oid, sha] for oid, sha in found.items()]
    rows.sort()
    h = audit(con, who, action, object_id, {**(detail or {}), "prints": len(rows), "prints_sha256": _sha(rows)})
    seq = con.execute("SELECT max(seq) FROM audit").fetchone()[0]
    con.executemany("INSERT INTO prints(object_id, kind, sha256, seq) VALUES (?, ?, ?, ?)", [(o, k, s, seq) for k, o, s in rows])
    return h


def problems(con: sqlite3.Connection) -> dict:
    """What doesn't match what the log vouched for: {'changed', 'unvouched', 'gone', 'prints'} -> lists of plain lines."""
    out = {"changed": [], "unvouched": [], "gone": [], "prints": []}
    latest, by_seq = {}, defaultdict(list)
    for oid, kind, sha, seq in con.execute("SELECT object_id, kind, sha256, seq FROM prints ORDER BY seq, object_id"):
        latest[(kind, oid)] = sha
        by_seq[seq].append([kind, oid, sha])
    vouched = {}
    from .db import placeholder_of, retired_ids
    from .erase import carried_map
    carried = carried_map(con)
    for seq, detail in con.execute("SELECT seq, detail_json FROM audit WHERE detail_json LIKE '%\"prints_sha256\"%' OR detail_json LIKE '{\"taken out\":%'"):
        d = carried.get(seq, {}) if placeholder_of(detail) is not None else json.loads(detail)    # a blanked line still vouches
        if "prints_sha256" in d:
            vouched[seq] = (d.get("prints"), d["prints_sha256"])
    for seq in sorted(set(by_seq) | set(vouched)):
        rows = sorted(by_seq.get(seq, []))
        if seq not in vouched:
            out["prints"].append(f"{len(rows)} fingerprints claim log entry {seq}, which vouches for none")
        elif vouched[seq] != (len(rows), _sha(rows)):
            out["prints"].append(f"the fingerprints log entry {seq} vouches for ({vouched[seq][0]}) aren't the ones kept ({len(rows)})")
    erased = retired_ids(con)
    for kind in KINDS:
        now_ = current(con, kind)
        for oid, sha in sorted(now_.items()):
            was = latest.get((kind, oid))
            if was is None:
                out["unvouched"].append(f"{kind} {oid}")
            elif was != sha:
                out["changed"].append(f"{kind} {oid}")
        out["gone"] += [f"{k} {o}" for (k, o) in sorted(latest) if k == kind and o not in now_ and o not in erased]   # erased on Andy's word
    return out
