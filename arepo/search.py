"""Full-text search over the record. A search result is a pointer, never a read."""
from __future__ import annotations

import re
import sqlite3

NOT_A_READ = "not a read — open it to read it"
LABELS = {"note": "a working note: thinking, not a fact — open it to read it",
          "statement": "a settled statement: someone's own account — open it to read it",
          "front": "a front: strategy, not a fact — open it to read it",
          "evidence": "evidence wanted: a list item, not evidence — open it to read it",
          "draft": "a draft or filing: work product, not a fact — open it to see its files",
          "ruling": "a ruling: one of Andy's standing decisions, on the workbench — open it to read it",
          "decision": "a decision owed: a question waiting on Andy — open it to read it"}
KINDS = ("fact", "bank", "ocr", "correspondence", "contradiction", "legacy", "note", "statement", "front", "evidence", "draft",
         "ruling", "decision")


def rebuild(con: sqlite3.Connection) -> int:
    """Rebuild the search index from the record. Returns the number of entries indexed.
    Blocks are indexed in full; a section only for its own words before its first block, so a hit isn't counted twice."""
    con.execute("DELETE FROM search_index")
    con.execute("INSERT INTO search_index(kind, object_id, title, text) SELECT 'fact', fact_id, title, body FROM facts WHERE status != 'retired'")
    con.execute("INSERT INTO search_index(kind, object_id, title, text) SELECT 'bank', bank_id, title, text FROM bank WHERE kind = 'block'")
    for row in con.execute("SELECT bank_id, title, text FROM bank WHERE kind = 'section'").fetchall():
        intro = row["text"].split("\n### ", 1)[0]
        con.execute("INSERT INTO search_index(kind, object_id, title, text) VALUES ('bank', ?, ?, ?)", (row["bank_id"], row["title"], intro))
    con.execute("INSERT INTO search_index(kind, object_id, title, text) SELECT 'ocr', bank_id, title, text FROM bank WHERE kind = 'ocr_page'")
    con.execute("INSERT INTO search_index(kind, object_id, title, text) SELECT 'correspondence', corr_id, coalesce(parties,''), coalesce(content,'') FROM correspondence")
    con.execute("INSERT INTO search_index(kind, object_id, title, text) SELECT 'contradiction', d_id, title, coalesce(evidence,'') || ' ' || coalesce(why,'') FROM contradictions")
    con.execute("INSERT INTO search_index(kind, object_id, title, text) SELECT 'legacy', section_id, heading, text FROM legacy_sections WHERE converted_to IS NULL")
    con.execute("INSERT INTO search_index(kind, object_id, title, text) SELECT 'note', note_id, title, body FROM notes")
    con.execute("INSERT INTO search_index(kind, object_id, title, text) SELECT 'statement', statement_id, 'Statement of ' || given_by, text FROM statements")
    con.execute("INSERT INTO search_index(kind, object_id, title, text) SELECT 'front', front_id, title, "
                "coalesce(aim || char(10), '') || position || coalesce(char(10) || win_if, '') || coalesce(char(10) || lose_if, '') FROM fronts")
    con.execute("INSERT INTO search_index(kind, object_id, title, text) SELECT 'evidence', item_id, title, body || coalesce(char(10) || coming_from, '') FROM evidence_wanted")
    con.execute("INSERT INTO search_index(kind, object_id, title, text) SELECT 'draft', d.draft_id, d.title, d.kind || ' ' || d.status || ' ' || "
                "coalesce((SELECT group_concat(coalesce(f.label, '') || ' ' || f.file_path, ' ') FROM draft_files f WHERE f.draft_id = d.draft_id), '') FROM drafts d")
    con.execute("INSERT INTO search_index(kind, object_id, title, text) SELECT 'ruling', ruling_id, title, words FROM rulings")
    con.execute("INSERT INTO search_index(kind, object_id, title, text) SELECT 'decision', decision_id, substr(question, 1, 120), "
                "question || coalesce(char(10) || blocks, '') FROM decisions")
    return con.execute("SELECT count(*) FROM search_index").fetchone()[0]


def _fts_query(q: str) -> str:
    """Turn what a person types into a safe search: every word must appear; quotes keep phrases together."""
    phrases = re.findall(r'"([^"]+)"', q)
    rest = re.sub(r'"[^"]+"', " ", q)
    words = [w for w in re.findall(r"[\w'’-]+", rest) if w.strip("-'’")]
    parts = ['"' + p.replace('"', "") + '"' for p in phrases] + ['"' + w.replace('"', "") + '"' for w in words]
    return " AND ".join(parts)


def search(con: sqlite3.Connection, query: str, kinds=None, limit: int = 20):
    """Return hits as dicts: kind, id, title, snippet, note. Never the full text. A query that is exactly an id (K6, D71,
    C108, FR3, RU2, Q4, F0112, N27) comes first, as an exact hit, whatever its kind."""
    from .notes import described, what_is
    exact = []
    q = (query or "").strip()
    if re.fullmatch(r"[A-Za-z]{1,4}\d[\w.\-]*", q):
        for cand in dict.fromkeys((q, q.upper())):
            kind = what_is(con, cand)
            if kind:
                exact = [{"kind": kind, "id": cand, "title": f"{described(kind)} with this number", "snippet": "",
                          "note": "exact id: open it with open_by_number to read it"}]
                break
    fq = _fts_query(query)
    if not fq:
        return exact
    sql = ("SELECT kind, object_id, title, snippet(search_index, 3, '[', ']', ' … ', 18) AS snip, bm25(search_index) AS score "
           "FROM search_index WHERE search_index MATCH ?")
    args = [fq]
    if kinds:
        sql += " AND kind IN (%s)" % ",".join("?" * len(kinds))
        args += list(kinds)
    sql += " ORDER BY score LIMIT ?"
    args.append(max(1, min(int(limit), 100)))
    out = []
    for r in con.execute(sql, args):
        if exact and r["object_id"] == exact[0]["id"]:
            continue
        out.append({"kind": r["kind"], "id": r["object_id"], "title": r["title"], "snippet": r["snip"], "note": LABELS.get(r["kind"], NOT_A_READ)})
    return exact + out
