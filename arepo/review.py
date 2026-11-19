"""The workbench review: keeps the live pile small and moving. The code finds things, the AI judges them, the person decides.

It goes front by front (what moved, what's stalled, what has no next step), then lists: anything new in the record since a
lead, theory, strategy note, front or evidence item last changed; stalled notes, each a one-line call (push it forward, park
it, or call it a dead end); notes with no next move; anything not on a front; likely duplicates; the top theories to work
against the record; and what's waiting on the evidence-wanted list and the drafts. Memories are never listed unless asked:
they come back when something read touches them, and nothing pushes the person to settle one. No AI is involved here."""
from __future__ import annotations

import datetime as _dt
import math
import re
import sqlite3
from collections import Counter

from .db import ArepoError
from .hidden import is_hidden, not_hidden, refuse_if_hidden
from .clocks import shown_label
from .notes import LIVE, NEEDS_NEXT_MOVE

STALLED_DAYS = 21
WATCHED_NOTE_KINDS = ("lead", "theory", "strategy", "idea")          # checked against what's new in the record
STALL_KINDS = ("strategy", "theory", "idea", "lead", "next step", "general")
ON_A_FRONT_KINDS = ("strategy", "theory", "idea", "lead", "decision", "next step", "general")
DUPLICATE_SKIP = ("memory", "summary")
STOP = set("""the and for that with this from have has had was were are been being but not you your his her its their our they them
there here what when where which who whom why how all any each few more most other some such only own same than too very can will
just should would could may might must shall into onto upon about above below after before again further once under over off out
also per via etc one two three four five six seven eight nine ten said says say page pages see per ref refs line lines note notes
row rows item items new old now then yes yet both either neither every within without between through during until while because
does did doing done get got make made use used using like""".split())


def _ts(s):
    try:
        return _dt.datetime.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def tokens(text: str) -> set:
    """Plain words worth comparing: letters (and digits mixed in), three or more characters, common words left out."""
    out = set()
    for w in re.findall(r"[a-z][a-z0-9'’-]*[a-z0-9]|[a-z]{3,}", (text or "").lower()):
        w = w.replace("’", "'").split("'")[0].strip("-")
        if len(w) < 3 or w in STOP:
            continue
        if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.add(w)
    return out


class Corpus:
    """How rare each word is across everything searchable in the case, so shared rare words count for more than common ones."""

    def __init__(self, con):
        df = Counter()
        n = 0
        for title, text in con.execute("SELECT title, text FROM search_index"):
            n += 1
            df.update(tokens(f"{title} {text}"))
        self.n, self.df = max(n, 1), df
        self.rare_cut = max(3, int(0.02 * self.n))

    def idf(self, t) -> float:
        return math.log((self.n + 1) / (self.df.get(t, 0) + 1)) + 1

    def rare(self, toks) -> set:
        return {t for t in toks if self.df.get(t, 0) <= self.rare_cut}


def _since_items(con, since: str) -> list:
    """Things added to the record after a moment: facts ticked, statements settled, documents, letters, contradictions and
    clocks ticked in, banked words."""
    out = []
    for f in con.execute("SELECT fact_id, title, body, created_at FROM facts WHERE status = 'approved' AND created_at > ?", (since,)):
        anchors = {f["fact_id"]} | {r[0] for r in con.execute("SELECT target_id FROM fact_sources WHERE fact_id = ? AND target_id IS NOT NULL", (f["fact_id"],))}
        anchors |= {r[0] for r in con.execute("SELECT p.doc_id FROM pages p JOIN fact_sources s ON s.target_id = p.stamp WHERE s.fact_id = ?", (f["fact_id"],))}
        out.append({"id": f["fact_id"], "what": "fact", "at": f["created_at"], "title": f["title"], "text": f"{f['title']} {f['body']}", "anchors": anchors})
    for s in con.execute("SELECT statement_id, text, given_by, settled_at, replaces FROM statements WHERE settled_at > ?", (since,)):
        out.append({"id": s["statement_id"], "what": "settled statement", "at": s["settled_at"], "title": f"Statement of {s['given_by']}",
                    "text": s["text"], "anchors": {s["statement_id"], s["replaces"]} - {None}})
    for d in con.execute("SELECT doc_id, file_name, source_location, added_at FROM documents WHERE added_at > ?", (since,)):
        stamps = {r[0] for r in con.execute("SELECT stamp FROM pages WHERE doc_id = ?", (d["doc_id"],))}
        out.append({"id": d["doc_id"], "what": "document", "at": d["added_at"], "title": d["file_name"],
                    "text": f"{d['file_name']} {d['source_location'] or ''}", "anchors": {d["doc_id"]} | stamps})
    for what, sql in (("letter", "SELECT corr_id AS id, added_at, parties AS title, coalesce(content, '') AS text FROM correspondence WHERE added_at > ?"),
                      ("contradiction", "SELECT d_id AS id, added_at, title, coalesce(evidence, '') || ' ' || coalesce(why, '') AS text FROM contradictions WHERE added_at > ?"),
                      ("clock", "SELECT clock_id AS id, added_at, label AS title, coalesce(due_text, '') AS text FROM clocks WHERE added_at > ?")):
        for r in con.execute(sql, (since,)):
            anchors = {r["id"]} | {t[0] for t in con.execute("SELECT target_id FROM row_sources WHERE row_id = ?", (r["id"],))}
            anchors |= {t[0] for t in con.execute("SELECT p.doc_id FROM pages p JOIN row_sources s ON s.target_id = p.stamp WHERE s.row_id = ?", (r["id"],))}
            title = shown_label(con, r["title"]) if what == "clock" else r["title"]
            out.append({"id": r["id"], "what": what, "at": r["added_at"], "title": title, "text": f"{title} {r['text']}", "anchors": anchors})
    # A ticked change to a clock, letter or contradiction is news too: a hearing vacated, a date moved, a divergence resolved.
    import json as _json
    for v in con.execute("SELECT row_id, version, fields_json, why, sources_json, made_at FROM row_versions WHERE version > 1 AND made_at > ?",
                         (since,)):
        f = _json.loads(v["fields_json"])
        what = {"K": "clock", "C": "letter", "D": "contradiction"}.get(v["row_id"][:1], "row")
        title = shown_label(con, f.get("label")) if f.get("label") else (f.get("title") or f.get("parties") or v["row_id"])
        src = set(_json.loads(v["sources_json"] or "[]"))
        anchors = {v["row_id"]} | src
        anchors |= {t[0] for t in con.execute(f"SELECT doc_id FROM pages WHERE stamp IN ({','.join('?' * len(src)) or 'NULL'})", tuple(src))}
        out.append({"id": v["row_id"], "what": f"{what} changed (version {v['version']})", "at": v["made_at"], "title": title,
                    "text": f"{title} {v['why'] or ''}", "anchors": anchors})
    for b in con.execute("SELECT bank_id, kind, title, text, parent_id, added_at FROM bank WHERE added_at > ? AND kind != 'section'", (since,)):
        pages = con.execute("SELECT stamp, doc_id FROM pages WHERE bank_id = ?", (b["bank_id"],)).fetchall()
        anchors = {b["bank_id"], b["parent_id"]} - {None}
        anchors |= {p["stamp"] for p in pages} | {p["doc_id"] for p in pages}
        out.append({"id": b["bank_id"], "what": "machine-read page" if b["kind"] == "ocr_page" else "banked text", "at": b["added_at"],
                    "title": b["title"], "text": f"{b['title']} {b['text'][:20000]}", "anchors": anchors})
    return [x for x in out if not is_hidden(con, x["id"])]          # what is out of view is not news


def _anchors(con, ids) -> set:
    """What a set of links points at, widened to the documents of any linked pages."""
    ids = set(ids)
    for stamp in list(ids):
        r = con.execute("SELECT doc_id FROM pages WHERE stamp = ?", (stamp,)).fetchone()
        if r:
            ids.add(r[0])
    return ids


def _watchers(con) -> list:
    """Everything that should hear about new arrivals: live leads, theories, strategy notes and ideas; active fronts; and
    evidence-wanted items still not held."""
    out = []
    marks = ",".join("?" * len(WATCHED_NOTE_KINDS))
    for n in con.execute(f"SELECT note_id, kind, title, body, next_move, changed_at FROM notes WHERE status IN ('open','working') AND kind IN ({marks}) AND {not_hidden('note_id')}",
                         WATCHED_NOTE_KINDS):
        links = [r[0] for r in con.execute("SELECT target_id FROM note_links_now WHERE note_id = ?", (n["note_id"],))]
        out.append({"id": n["note_id"], "what": n["kind"], "title": n["title"], "at": n["changed_at"],
                    "text": f"{n['title']} {n['body']} {n['next_move'] or ''}", "anchors": _anchors(con, links)})
    for f in con.execute("SELECT front_id, title, aim, position, win_if, lose_if, changed_at FROM fronts WHERE kind = 'front' AND state = 'active' AND " + not_hidden("front_id")):
        links = [r[0] for r in con.execute("SELECT target_id FROM lane_links_now WHERE from_id = ?", (f["front_id"],))]
        out.append({"id": f["front_id"], "what": "front", "title": f["title"], "at": f["changed_at"],
                    "text": " ".join(x or "" for x in (f["title"], f["aim"], f["position"], f["win_if"], f["lose_if"])), "anchors": _anchors(con, links)})
    for e in con.execute("SELECT item_id, title, body, coming_from, changed_at FROM evidence_wanted WHERE kind = 'item' AND state IN ('not held','asked for','not sorted') AND " + not_hidden("item_id")):
        links = [r[0] for r in con.execute("SELECT target_id FROM lane_links_now WHERE from_id = ?", (e["item_id"],))]
        out.append({"id": e["item_id"], "what": "evidence wanted", "title": e["title"], "at": e["changed_at"],
                    "text": f"{e['title']} {e['body']} {e['coming_from'] or ''}", "anchors": _anchors(con, links)})
    return out


def new_in_record(con, corpus: Corpus, limit: int = 10) -> dict:
    watchers = _watchers(con)
    if not watchers:
        return {"count": 0, "matches": []}
    items = _since_items(con, min(w["at"] for w in watchers))
    if not items:
        return {"count": 0, "matches": []}
    for it in items:
        it["toks"] = tokens(it["text"])
    matches = []
    for w in watchers:
        wt = sorted(corpus.rare(tokens(w["text"])), key=lambda t: (-corpus.idf(t), t))[:40]      # the word breaks a tie: a set has no order of its own
        mass = sum(corpus.idf(t) for t in wt) or 1.0
        for it in items:
            if it["at"] <= w["at"]:
                continue
            shared_anchor = sorted((w["anchors"] & it["anchors"]) - {w["id"]})
            if shared_anchor:
                matches.append({"watcher": w["id"], "watcher_is": w["what"], "watcher_title": w["title"], "new": it["id"], "new_is": it["what"],
                                "new_title": it["title"], "score": 100.0, "why": f"points at {', '.join(shared_anchor[:3])}, which {w['id']} links to"})
                continue
            shared = [t for t in wt if t in it["toks"]]
            share = sum(corpus.idf(t) for t in shared) / mass
            if len(shared) >= 3 and share >= 0.15:
                matches.append({"watcher": w["id"], "watcher_is": w["what"], "watcher_title": w["title"], "new": it["id"], "new_is": it["what"],
                                "new_title": it["title"], "score": round(share * 10, 2),
                                "why": "shares the words " + ", ".join(shared[:5])})
    matches.sort(key=lambda m: (-m["score"], m["watcher"], m["new"]))      # a tie is settled by the numbers, never by the order the rows came in
    return {"count": len(matches), "matches": matches[:limit]}


def bears_on_document(con, doc_id: str, limit: int = 10) -> dict:
    """What a newly taken-in document may bear on: live leads, theories, strategy notes and ideas, active fronts, and evidence
    still wanted, matched with its pages' banked words the way the review matches anything new (they point at the same thing,
    or share at least three of the open item's rarer words carrying 15% of its word weight). A match is a pointer for the
    person and the AI to judge, never a finding."""
    refuse_if_hidden(con, doc_id)
    corpus = Corpus(con)
    pages = con.execute("SELECT p.stamp, b.text FROM pages p JOIN bank b ON b.bank_id = p.bank_id WHERE p.doc_id = ? ORDER BY p.page_num",
                        (doc_id,)).fetchall()
    toks = set().union(*(tokens(p["text"]) for p in pages)) if pages else set()
    anchors = {doc_id} | {p["stamp"] for p in pages}
    matches = []
    for w in _watchers(con):
        shared_anchor = sorted(w["anchors"] & anchors)
        if shared_anchor:
            matches.append({"open_item": w["id"], "is": w["what"], "title": w["title"], "score": 100.0,
                            "why": f"it points at {', '.join(shared_anchor[:3])}"})
            continue
        wt = sorted(corpus.rare(tokens(w["text"])), key=lambda t: (-corpus.idf(t), t))[:40]      # the word breaks a tie: a set has no order of its own
        mass = sum(corpus.idf(t) for t in wt) or 1.0
        shared = [t for t in wt if t in toks]
        share = sum(corpus.idf(t) for t in shared) / mass
        if len(shared) >= 3 and share >= 0.15:
            matches.append({"open_item": w["id"], "is": w["what"], "title": w["title"], "score": round(share * 10, 2),
                            "why": "shares the words " + ", ".join(shared[:5])})
    matches.sort(key=lambda m: (-m["score"], m["open_item"]))
    return {"count": len(matches), "matches": matches[:limit],
            "what_this_is": "Open work this document may bear on, found by the code. Judge each one by opening the page; it's a pointer, not a finding."}


def duplicates(con, corpus: Corpus, limit: int = 10) -> dict:
    """Pairs of live notes that say much the same thing (word weights compared; 0.6 and up)."""
    marks = ",".join("?" * len(DUPLICATE_SKIP))
    notes = [(r["note_id"], r["kind"], r["title"], tokens(f"{r['title']} {r['body']}")) for r in
             con.execute(f"SELECT note_id, kind, title, body FROM notes WHERE status IN ('open','working','parked') AND kind NOT IN ({marks}) AND {not_hidden('note_id')}", DUPLICATE_SKIP)]
    common = max(5, int(0.2 * corpus.n))
    vecs = []
    for nid, kind, title, toks in notes:
        v = {t: corpus.idf(t) for t in sorted(toks) if corpus.df.get(t, 0) <= common}      # sorted: a set's order follows the hash seed
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        vecs.append((nid, kind, title, v, norm))
    by_word = {}
    for i, (_, _, _, v, _) in enumerate(vecs):
        for t in v:
            by_word.setdefault(t, []).append(i)
    pairs = {}
    for idxs in by_word.values():
        if len(idxs) > 200:
            continue
        for a in range(len(idxs)):
            for b in range(a + 1, len(idxs)):
                pairs[(idxs[a], idxs[b])] = True
    found = []
    for a, b in pairs:
        A, B = vecs[a], vecs[b]
        dot = sum(w * B[3][t] for t, w in A[3].items() if t in B[3])
        cos = dot / (A[4] * B[4])
        if cos >= 0.6:
            shared = sorted((t for t in A[3] if t in B[3]), key=lambda t: (-corpus.idf(t), t))[:5]
            found.append({"notes": [A[0], B[0]], "kinds": [A[1], B[1]], "titles": [A[2], B[2]], "alike": round(cos, 2),
                          "shared_words": shared})
    found.sort(key=lambda f: (-f["alike"], f["notes"]))
    return {"count": len(found), "pairs": found[:limit]}


def _rating(body: str):
    m = re.search(r"^Rating[^:]*:\s*(\d+)\s*[·x×*.]\s*(\d+)", body or "", re.M)
    return int(m.group(1)) * int(m.group(2)) if m else None


def _moved_on_front(con, fid: str) -> list:
    """(when, what) for everything that hangs on a front and has changed or been hung there: its notes, its evidence-wanted
    items, its drafts, and what it rests on; and anything taken off it or hung back on."""
    out = [(r[0], r[1]) for r in con.execute("SELECT n.changed_at, n.note_id FROM notes n JOIN note_links_now l ON l.note_id = n.note_id "
                                             "WHERE l.target_id = ?", (fid,))]
    out += [(r[0], r[1]) for r in con.execute("SELECT l.added_at, l.note_id FROM note_links_now l WHERE l.target_id = ?", (fid,))]
    out += [(r[0], r[1]) for r in con.execute("SELECT e.changed_at, e.item_id FROM evidence_wanted e JOIN lane_links_now l ON l.from_id = e.item_id "
                                              "WHERE l.target_id = ?", (fid,))]
    out += [(r[0], r[1]) for r in con.execute("SELECT added_at, from_id FROM lane_links_now WHERE target_id = ?", (fid,))]
    out += [(r[0], r[1]) for r in con.execute("SELECT changed_at, draft_id FROM drafts WHERE front_id = ?", (fid,))]
    out += [(r[0], fid) for r in con.execute("SELECT added_at FROM lane_links_now WHERE from_id = ?", (fid,))]
    out += [(r[0], r[1]) for r in con.execute("SELECT changed_at, item_id FROM front_changes WHERE front_id = ?", (fid,))]
    return [(at, what) for at, what in out if not is_hidden(con, what)]


def review(con: sqlite3.Connection, *, stalled_days: int = STALLED_DAYS, limit: int = 10, include_memories: bool = False,
           as_of: str = None) -> dict:
    try:
        days, limit = int(stalled_days), int(limit)
    except (TypeError, ValueError):
        raise ArepoError("Stalled days and the list length are whole numbers.") from None
    if not 1 <= days <= 3650:
        raise ArepoError("Stalled means nothing has moved for a number of days: give a whole number of days from 1 to 3650.")
    now = _ts(as_of) if as_of else _dt.datetime.now(_dt.timezone.utc)
    if now is None:
        raise ArepoError(f"'{as_of}' isn't a date and time Arepo can read; use the form 2026-11-09T09:00:00+00:00.")
    stalled_days = days
    cutoff = (now - _dt.timedelta(days=days)).isoformat()
    limit = max(1, min(limit, 100))
    out = {"as_of": now.replace(microsecond=0).isoformat(), "stalled_after_days": int(stalled_days)}

    # Front by front: what moved, what's stalled, what has no next step.
    fronts = []
    for f in con.execute("SELECT * FROM fronts WHERE kind = 'front' AND " + not_hidden("front_id") + " ORDER BY place"):
        fid = f["front_id"]
        hanging = con.execute("SELECT n.note_id, n.kind, n.status, n.changed_at FROM notes n JOIN note_links_now l ON l.note_id = n.note_id "
                              "WHERE l.target_id = ? AND " + not_hidden("n.note_id"), (fid,)).fetchall()
        live = [h for h in hanging if h["status"] in LIVE]
        steps = [h for h in live if h["kind"] == "next step"]
        moves = _moved_on_front(con, fid)
        last = max([f["changed_at"]] + [at for at, _ in moves])
        moved_recently = list(dict.fromkeys(what for at, what in sorted(moves, reverse=True) if at > cutoff and what != fid))
        flags = []
        if f["state"] == "active" and not steps:
            flags.append("no live next step")
        if f["state"] == "active" and last <= cutoff:
            flags.append(f"nothing on it has moved in {stalled_days} days")
        missing = [w for k, w in (("aim", "aim"), ("win_if", "what would win it"), ("lose_if", "what would lose it")) if not f[k]]
        if missing:
            flags.append("not written yet: " + ", ".join(missing))
        fronts.append({"front_id": fid, "title": f["title"], "state": f["state"], "last_moved": last, "live_notes": len(live),
                       "live_next_steps": len(steps), "moved_recently": moved_recently[:limit], "flags": flags})
    out["fronts"] = fronts
    out["top_of_lane"] = con.execute("SELECT count(*) FROM fronts WHERE kind = 'top of lane' AND " + not_hidden("front_id")).fetchone()[0]

    corpus = Corpus(con)
    out["new_in_the_record"] = new_in_record(con, corpus, limit)

    def listing(sql, args=(), rest="call review with a larger limit, or list_notes, list_evidence_wanted or list_drafts"):
        """Every list says how much of it is shown and how to get the rest: a list cut short is never read as whole."""
        rows = [dict(r) for r in con.execute(sql, args)]
        out_ = {"count": len(rows), "shown": min(len(rows), limit), "items": rows[:limit]}
        if len(rows) > limit:
            out_["more"] = f"{len(rows) - limit} more not shown: {rest}"
        return out_

    k = lambda kinds: ",".join("'" + x + "'" for x in kinds)
    out["stalled"] = listing(f"SELECT note_id, kind, title, changed_at FROM notes WHERE status IN ('open','working') AND kind IN ({k(STALL_KINDS)}) "
                             f"AND changed_at <= ? AND {not_hidden('note_id')} ORDER BY changed_at", (cutoff,))
    out["stalled"]["call"] = "For each: push it forward, park it, or call it a dead end?"
    out["no_next_move"] = listing(f"SELECT note_id, kind, title FROM notes WHERE status IN ('open','working') AND kind IN ({k(NEEDS_NEXT_MOVE)}) "
                                  f"AND (next_move IS NULL OR trim(next_move) = '') AND {not_hidden('note_id')} ORDER BY changed_at DESC")
    out["not_on_a_front"] = {
        "notes": listing(f"SELECT note_id, kind, title FROM notes WHERE status IN ('open','working') AND kind IN ({k(ON_A_FRONT_KINDS)}) AND {not_hidden('note_id')} AND note_id NOT IN "
                         "(SELECT l.note_id FROM note_links_now l JOIN fronts f ON f.front_id = l.target_id AND f.kind = 'front') ORDER BY kind, changed_at DESC"),
        "evidence_wanted": listing("SELECT item_id, state, title FROM evidence_wanted WHERE kind = 'item' AND state IN ('not held','asked for','not sorted') "
                                   "AND " + not_hidden("item_id") + " AND item_id NOT IN (SELECT l.from_id FROM lane_links_now l JOIN fronts f ON f.front_id = l.target_id AND f.kind = 'front') ORDER BY place"),
        "drafts": listing("SELECT draft_id, kind, status, title FROM drafts WHERE front_id IS NULL AND " + not_hidden("draft_id") + " ORDER BY draft_id"),
        # Standing notes (rulings, trackers, housekeeping) are counted apart: many belong in the rulings register now.
        "standing_notes": listing("SELECT note_id, title FROM notes WHERE status IN ('open','working') AND kind = 'standing' AND " + not_hidden("note_id") + " AND note_id NOT IN "
                                  "(SELECT l.note_id FROM note_links_now l JOIN fronts f ON f.front_id = l.target_id AND f.kind = 'front') "
                                  "ORDER BY CAST(substr(note_id, 2) AS INTEGER)", rest="list_notes(kind='standing')")}
    out["likely_duplicates"] = duplicates(con, corpus, limit)

    theories = []
    for t in con.execute("SELECT note_id, title, body, next_move, changed_at FROM notes WHERE kind = 'theory' AND status IN ('open','working') AND " + not_hidden("note_id")):
        theories.append({"note_id": t["note_id"], "title": t["title"], "next_move": t["next_move"], "rating": _rating(t["body"]), "changed_at": t["changed_at"]})
    theories.sort(key=lambda t: (t["rating"] is None, -(t["rating"] or 0), t["changed_at"]))
    shown = min(limit, 5)
    out["theories_to_work"] = {"count": len(theories), "shown": min(len(theories), shown), "items": theories[:shown],
                               **({"more": f"{len(theories) - shown} more not shown: list_notes(kind='theory')"} if len(theories) > shown else {}),
                               "how": "Work each against the record: search and open what bears on it, then update the theory with a page that backs it or a problem."}

    q = lambda sql: con.execute(sql).fetchone()[0]
    out["evidence_wanted"] = {
        "counts": {s: c for s, c in con.execute("SELECT state, count(*) FROM evidence_wanted WHERE kind = 'item' AND " + not_hidden("item_id") + " GROUP BY state")},
        "not_sorted": listing("SELECT item_id, title FROM evidence_wanted WHERE kind = 'item' AND state = 'not sorted' AND " + not_hidden("item_id") + " ORDER BY place"),
        "asked_for": listing("SELECT item_id, title, changed_at FROM evidence_wanted WHERE kind = 'item' AND state = 'asked for' AND " + not_hidden("item_id") + " ORDER BY changed_at"),
        "held_without_what_settles_it": q("SELECT count(*) FROM evidence_wanted WHERE kind = 'item' AND state = 'held' AND settled_by IS NULL AND " + not_hidden("item_id"))}
    out["drafts"] = {"counts": {s: c for s, c in con.execute("SELECT status, count(*) FROM drafts WHERE " + not_hidden("draft_id") + " GROUP BY status")},
                     "not_sorted": listing("SELECT draft_id, title, kind, status FROM drafts WHERE (status = 'not sorted' OR kind = 'not sorted') AND " + not_hidden("draft_id") + " ORDER BY draft_id")}
    if include_memories:
        out["memories"] = listing("SELECT note_id, title, jogged_by, changed_at FROM notes WHERE kind = 'memory' AND status IN ('open','working') AND " + not_hidden("note_id") + " ORDER BY changed_at DESC")
    else:
        out["memories"] = "Not listed: memories come back when something read touches them. Ask to see them."
    out["what_this_is"] = ("The workbench review. The code found these; the AI judges them; the person decides. "
                           "Keep it short: a few lines, and a one-line call for each stalled note.")
    return out


def render(r: dict) -> str:
    """The review as plain English for the command line."""
    L = [f"Workbench review, {r['as_of'][:10]} (stalled means nothing moved in {r['stalled_after_days']} days)."]
    L.append("")
    L.append(f"Fronts ({len(r['fronts'])}; plus {r['top_of_lane']} entries at the top of the lane that apply to every front):")
    for f in r["fronts"]:
        L.append(f"  {f['front_id']} {f['title']} [{f['state']}] — {f['live_notes']} live notes, {f['live_next_steps']} live next steps, last moved {f['last_moved'][:10]}"
                 + (f"; {'; '.join(f['flags'])}" if f["flags"] else ""))
    if not r["fronts"]:
        L.append("  No fronts yet.")

    def block(title, d, fmt, extra=""):
        L.append("")
        L.append(f"{title}: {d['count']}{extra}")
        for x in d["items"]:
            L.append("  " + fmt(x))
        if d["count"] > len(d["items"]):
            L.append(f"  … and {d['count'] - len(d['items'])} more.")

    n = r["new_in_the_record"]
    L.append("")
    L.append(f"New in the record since a note, front or evidence item last changed: {n['count']}")
    for m in n["matches"]:
        L.append(f"  {m['watcher']} ({m['watcher_is']}) ← {m['new']} ({m['new_is']}): {m['why']}")
    block("Stalled", r["stalled"], lambda x: f"{x['note_id']} [{x['kind']}] {x['title'][:80]} (last changed {x['changed_at'][:10]})",
          " — for each: push it forward, park it, or call it a dead end")
    block("No next move", r["no_next_move"], lambda x: f"{x['note_id']} [{x['kind']}] {x['title'][:90]}")
    nf = r["not_on_a_front"]
    block("Notes not on any front", nf["notes"], lambda x: f"{x['note_id']} [{x['kind']}] {x['title'][:90]}")
    block("Evidence wanted not on any front", nf["evidence_wanted"], lambda x: f"{x['item_id']} [{x['state']}] {x['title'][:90]}")
    block("Drafts not on any front", nf["drafts"], lambda x: f"{x['draft_id']} [{x['kind']}, {x['status']}] {x['title'][:80]}")
    d = r["likely_duplicates"]
    L.append("")
    L.append(f"Likely duplicates: {d['count']}")
    for p in d["pairs"]:
        L.append(f"  {p['notes'][0]} and {p['notes'][1]} ({p['alike']:.0%} alike; shared words {', '.join(p['shared_words'])})")
    t = r["theories_to_work"]
    L.append("")
    L.append(f"Theories to work against the record (top {len(t['items'])} of {t['count']} live):")
    for x in t["items"]:
        L.append(f"  {x['note_id']} {x['title'][:90]}" + (f" (rating {x['rating']})" if x["rating"] else ""))
    e = r["evidence_wanted"]
    L.append("")
    L.append("Evidence wanted: " + (", ".join(f"{v} {k}" for k, v in sorted(e["counts"].items())) or "nothing listed")
             + (f"; {e['held_without_what_settles_it']} held with no settling document recorded" if e["held_without_what_settles_it"] else ""))
    if e["not_sorted"]["count"]:
        L.append(f"  {e['not_sorted']['count']} carried over from the old ledger and not sorted yet (held, not held or asked for?).")
    dr = r["drafts"]
    L.append("Drafts and filings: " + (", ".join(f"{v} {k}" for k, v in sorted(dr["counts"].items())) or "none recorded"))
    L.append("")
    L.append(r["memories"] if isinstance(r["memories"], str) else f"Open memories: {r['memories']['count']}")
    return "\n".join(L)
