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
          "decision": "a decision owed: a question waiting on Andy — open it to read it",
          "docket": "a docket entry: a working record: kept and checked, not a fact — open it to read it",
          "discovery": "a discovery item: a working record: kept and checked, not a fact — open it to read it",
          "authority": "an authority: a working record: kept and checked, not a fact — open it to read it",
          "cost": "a cost: a working record: kept and checked, not a fact — open it to read it",
          "email": "email headers: what the file says about its delivery, not a fact: open it with email_headers"}
KINDS = ("fact", "bank", "ocr", "correspondence", "contradiction", "legacy", "note", "statement", "front", "evidence", "draft",
         "ruling", "decision", "docket", "discovery", "authority", "cost", "email")


# What goes in search, by kind: the SELECT that fills it and the column that holds each thing's id. Out-of-view things are left
# out of every one (taking something out of view takes it out of search; bringing it back puts it back).
_SOURCES = (
    ("SELECT 'fact', fact_id, title, body FROM facts WHERE status != 'retired'", "fact_id"),
    ("SELECT 'bank', bank_id, title, text FROM bank WHERE kind = 'block'", "bank_id"),
    ("SELECT 'ocr', bank_id, title, text FROM bank WHERE kind = 'ocr_page'", "bank_id"),
    ("SELECT 'correspondence', corr_id, coalesce(parties,''), coalesce(content,'') FROM correspondence WHERE 1=1", "corr_id"),
    ("SELECT 'contradiction', d_id, title, coalesce(evidence,'') || ' ' || coalesce(why,'') FROM contradictions WHERE 1=1", "d_id"),
    ("SELECT 'legacy', section_id, heading, text FROM legacy_sections WHERE converted_to IS NULL", "section_id"),
    ("SELECT 'note', note_id, title, body FROM notes WHERE 1=1", "note_id"),
    ("SELECT 'statement', statement_id, 'Statement of ' || given_by, text FROM statements WHERE 1=1", "statement_id"),
    ("SELECT 'front', front_id, title, coalesce(aim || char(10), '') || position || coalesce(char(10) || win_if, '') || "
     "coalesce(char(10) || lose_if, '') FROM fronts WHERE 1=1", "front_id"),
    ("SELECT 'evidence', item_id, title, body || coalesce(char(10) || coming_from, '') FROM evidence_wanted WHERE 1=1", "item_id"),
    ("SELECT 'draft', d.draft_id, d.title, d.kind || ' ' || d.status || ' ' || coalesce((SELECT group_concat(coalesce(f.label, '') || ' ' || "
     "f.file_path, ' ') FROM draft_files f WHERE f.draft_id = d.draft_id), '') FROM drafts d WHERE 1=1", "d.draft_id"),
    ("SELECT 'ruling', ruling_id, title, words FROM rulings WHERE 1=1", "ruling_id"),
    ("SELECT 'decision', decision_id, substr(question, 1, 120), question || coalesce(char(10) || blocks, '') FROM decisions WHERE 1=1", "decision_id"),
    # the four tables of format 12 (a working record, never a fact); no money goes in search
    ("SELECT 'docket', docket_id, 'Docket ' || coalesce(roa_no || ' ', '') || filed_on, entry_text || coalesce(char(10) || party, '') FROM docket WHERE 1=1", "docket_id"),
    ("SELECT 'discovery', discovery_id, title, kind || ' ' || coalesce(set_no || ' ', '') || coalesce(party || ' ', '') || coalesce(body, '') FROM discovery WHERE 1=1", "discovery_id"),
    ("SELECT 'authority', authority_id, citation, coalesce(name || ' ', '') || coalesce(pinpoint || ' ', '') || coalesce(says || ' ', '') || coalesce(quote, '') FROM authorities WHERE 1=1", "authority_id"),
    ("SELECT 'cost', cost_id, description, category || coalesce(' ' || payee, '') FROM costs WHERE 1=1", "cost_id"),
)


def _fill(con: sqlite3.Connection, only=None) -> None:
    """Put things in search: all of them (but what is out of view), or only the ids given (to put one back)."""
    for sql, col in _SOURCES:
        sql += f" AND {col} NOT IN (SELECT item_id FROM hidden_now)"
        if only is not None:
            sql += f" AND {col} IN ({','.join('?' * len(only))})"
        con.execute("INSERT INTO search_index(kind, object_id, title, text) " + sql, tuple(only or ()))
    # A banked section is searched for its own words before its first block only, so a hit isn't counted twice.
    sql = "SELECT bank_id, title, text FROM bank WHERE kind = 'section' AND bank_id NOT IN (SELECT item_id FROM hidden_now)"
    args = ()
    if only is not None:
        sql += f" AND bank_id IN ({','.join('?' * len(only))})"
        args = tuple(only)
    for row in con.execute(sql, args).fetchall():
        intro = row["text"].split("\n### ", 1)[0]
        con.execute("INSERT INTO search_index(kind, object_id, title, text) VALUES ('bank', ?, ?, ?)", (row["bank_id"], row["title"], intro))
    # The delivery details of each email (R119): from its latest header line that is not blanked, for emails in view. One search text,
    # made by emailreads.search_text for the arrival, the backfill and this source alike.
    from .emailreads import fill_search
    fill_search(con, only)


def rebuild(con: sqlite3.Connection) -> int:
    """Rebuild the search index from the record, leaving out what is out of view. Returns the number of entries indexed.
    Blocks are indexed in full; a section only for its own words before its first block, so a hit isn't counted twice."""
    con.execute("DELETE FROM search_index")
    _fill(con)
    return con.execute("SELECT count(*) FROM search_index").fetchone()[0]


def unindex(con: sqlite3.Connection, object_id: str) -> int:
    """Take one thing out of search (it went out of view). Returns how many entries went."""
    return con.execute("DELETE FROM search_index WHERE object_id = ?", (object_id,)).rowcount


def reindex(con: sqlite3.Connection, object_id: str) -> int:
    """Put one thing back in search (it was brought back), as the record has it now."""
    unindex(con, object_id)
    _fill(con, only=[object_id])
    return con.execute("SELECT count(*) FROM search_index WHERE object_id = ?", (object_id,)).fetchone()[0]


def _fts_query(q: str) -> str:
    """Turn what a person types into a safe search: every word must appear; quotes keep phrases together."""
    phrases = re.findall(r'"([^"]+)"', q)
    rest = re.sub(r'"[^"]+"', " ", q)
    words = [w for w in re.findall(r"[\w'’-]+", rest) if w.strip("-'’")]
    parts = ['"' + p.replace('"', "") + '"' for p in phrases] + ['"' + w.replace('"', "") + '"' for w in words]
    return " AND ".join(parts)


def search(con: sqlite3.Connection, query: str, kinds=None, limit: int = 20, state=None):
    """Return hits as dicts: kind, id, title, snippet, note. Never the full text. A query that is exactly an id (K6, D71,
    C108, FR3, RU2, Q4, F0112, N27) comes first, as an exact hit, whatever its kind.

    Where the case has meaning search set up (meaning.py, R138), hits are found by words and meaning together, and a hit from
    a page also says its document and page. Where it is off, or can't answer, this is exact-word search as it always was.
    state, when given, is filled with how the search was done: mode ('words and meaning' or 'exact words') and a note if any."""
    state = {} if state is None else state
    state["mode"] = "exact words"
    from .hidden import is_hidden
    from .notes import described, what_is
    exact = []
    q = (query or "").strip()
    if re.fullmatch(r"[A-Za-z]{1,4}\d[\w.\-]*", q):
        for cand in dict.fromkeys((q, q.upper())):
            kind = None if is_hidden(con, cand) else what_is(con, cand)
            if kind:
                exact = [{"kind": kind, "id": cand, "title": f"{described(kind)} with this number", "snippet": "",
                          "note": "exact id: open it with open_by_number to read it"}]
                break
    if q:
        from . import meaning
        found = meaning.find(con, q, kinds, limit, state, LABELS, NOT_A_READ)
        if found is not None:
            return exact + [h for h in found if not (exact and h["id"] == exact[0]["id"])]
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
        if exact and r["object_id"] == exact[0]["id"] or is_hidden(con, r["object_id"]):
            continue
        out.append({"kind": r["kind"], "id": r["object_id"], "title": r["title"], "snippet": r["snip"], "note": LABELS.get(r["kind"], NOT_A_READ)})
    return exact + out
