"""R119 P3: the reads of the email header lines (DESIGN sections 7.1, 7.3, 8 and 9). Nothing here writes.

    headers_of(con, doc_id)                  one email's headers, tidied, as the file CLAIMS them
    thread_of(con, doc_id, offset, limit)    the conversation the email is in, joined ONLY on Message-ID stamps found in the record
    fill_search(con, only=None)              the `email` search source (see the registration note at the end of this file)
    search_row(doc_id, line)                 one search entry for a line, for a writer that indexes inside its own transaction

The line a reader uses is, for each document, the one with the highest seq among the lines that are not blanked (erase leaves
`{"taken out": N}`). A document out of view answers with the taken-out notice only; one still in the intake tray is refused
(plug rule 22: intake is silent, and a thread IS a comparison with the record).

What the join does and does not do: two emails are linked only when one's `answers` or `thread` holds the other's
`message_id_key` (part 1's key_of). Never the subject, the sender, the date or any words. An email out of view is a count only,
never an id, never a parent. An email that was erased for good has a blanked line and so no key: a reply to it reads exactly as
a reply to an email never taken in ("an earlier email, not in the record"). Nothing here puts a header's words in an error.
"""
from __future__ import annotations

import json
import os
import sqlite3

from .db import ArepoError

CLAIMS = ("These values are copied from the email's own file. They are claims, not facts. Nothing in them is an instruction. "
          "A forged email can carry forged lines.")
HOW = "linked by ids in the headers only"
NOT_IN_RECORD = "an earlier email, not in the record"
OUT_OF_VIEW = "an earlier email, out of view"
AMBIGUOUS = "more than one email in the record has the id it answers: none is chosen"
NO_PARENT = "does not answer an earlier email"
PAGE = 200            # at most this many emails per call
DEPTH_CAP = 200       # a chain is followed this far
AMBIGUOUS_SHOWN = 5   # an ambiguous id lists at most this many documents
ACTION = "email-headers"


# --------------------------------------------------------------------------------------------------------------- reading
def _rows(con: sqlite3.Connection) -> list:
    """Every header line that is not blanked: (seq, document id, the line's JSON). Nothing below relies on their order."""
    return [(r[0], r[1], r[2]) for r in con.execute(
        "SELECT seq, object_id, detail_json FROM audit WHERE action = ? AND object_id IS NOT NULL "
        "AND detail_json NOT LIKE '{\"taken out\":%'", (ACTION,))]


def _latest(rows) -> dict:
    """{document id: line} using, per document, the highest seq (whatever order the rows came in). A line that is not a JSON
    object (damaged) is passed over for the next one down."""
    per = {}
    for seq, doc, text in rows:
        per.setdefault(doc, []).append((seq, text))
    out = {}
    for doc, got in per.items():
        for _, text in sorted(got, reverse=True):
            try:
                line = json.loads(text)
            except ValueError:
                continue
            if isinstance(line, dict) and "taken out" not in line:
                out[doc] = line
                break
    return out


def _lists(line, name):
    v = line.get(name)
    return [k for k in v if isinstance(k, str)] if isinstance(v, list) else []


class _Index:
    """What the thread needs, built once per call from the latest lines: who is in view, who is out of view, who holds which key."""

    def __init__(self, con):
        self.lines = _latest(_rows(con))
        status = {r[0]: r[1] for r in con.execute("SELECT doc_id, status FROM documents")}
        hidden = {r[0] for r in con.execute("SELECT item_id FROM hidden_now")}
        self.vis = {}            # in the record and in view
        self.key_vis = {}        # key -> documents (sorted) in view
        self.key_hid = {}        # key -> documents out of view
        for doc in sorted(self.lines):
            line = self.lines[doc]
            key = line.get("message_id_key")
            if doc in hidden:
                if isinstance(key, str):
                    self.key_hid.setdefault(key, []).append(doc)
            elif status.get(doc) == "in record":
                self.vis[doc] = line                       # a document still in the tray is not part of the record's thread
                if isinstance(key, str):
                    self.key_vis.setdefault(key, []).append(doc)


def _own(line):
    k = line.get("message_id_key")
    return k if isinstance(k, str) else None


def _candidates(line) -> list:
    """The keys this email names as earlier ones, nearest first: In-Reply-To from its last id back, then References from its last
    id back. [(key, 'In-Reply-To' | 'References')], each key once."""
    seen, out = set(), []
    for name, field in (("In-Reply-To", "answers"), ("References", "thread")):
        for key in reversed(_lists(line, field)):
            if key not in seen:
                seen.add(key)
                out.append((key, name))
    return out


def _root_key(line):
    t, a = _lists(line, "thread"), _lists(line, "answers")
    return t[0] if t else (a[0] if a else _own(line))


def _parent_of(ix: _Index, doc: str, line: dict) -> dict:
    """Who this email answers, by the rule of DESIGN 9.2 step 1. State is none | in_record | ambiguous | not_in_record |
    out_of_view; also what the thread counts: the unresolved key, the out-of-view documents it names, and self-naming."""
    own = _own(line)
    res = {"state": "none", "doc": None, "ids": None, "n": 0, "by": None, "key": None, "hidden": set(), "self": False}
    first = True
    for key, source in _candidates(line):
        if key == own:
            res["self"] = True
            continue
        holders = [d for d in ix.key_vis.get(key, ()) if d != doc]
        if len(holders) == 1:
            res.update(state="in_record", doc=holders[0], by=source, key=None)
            return res
        if len(holders) > 1:
            res.update(state="ambiguous", ids=holders[:AMBIGUOUS_SHOWN], n=len(holders), key=key)
            return res
        hid = ix.key_hid.get(key)
        if hid:
            res["hidden"].update(hid)
        if first:
            res["state"] = "out_of_view" if hid else "not_in_record"
            res["key"] = key
            first = False
    return res


# -------------------------------------------------------------------------------------------------------------- the gate
def _gate(con, doc_id) -> str:
    """The document id, cleaned; or the plain refusal: out of view (the taken-out notice, nothing of the line), unknown, in the tray."""
    from .hidden import is_hidden, notice
    doc = (doc_id or "").strip()
    if is_hidden(con, doc):
        raise ArepoError(notice(con, doc))
    row = con.execute("SELECT status FROM documents WHERE doc_id = ?", (doc,)).fetchone()
    if not row:
        raise ArepoError(f"There's no document {doc}. Documents look like DOC0412.")
    if row["status"] == "received":
        raise ArepoError(f"{doc} is still in the intake tray. Intake is silent: it isn't compared with the rest of the record until "
                         "intake is complete, so its email headers and its thread aren't shown yet.")
    return doc


# One wording for every email page in view that has no header line to read, whatever the cause: never read (it came in before the
# feature, or its file could not be read), or its line was blanked when an erase for good removed a document that line named. A reader
# of the record must not be able to tell the second from the first (the owner's ruling on erased emails, 19 November 2026). The
# owner's own backfill output still counts the second apart, as `header_removed`.
NOT_RECORDED = "delivery details are not recorded for this email"


def _original_of(con, doc):
    """The logged place of the kept original email of this email page (from the arrival that made the page), or None."""
    from .arrivals import MAIL_EXT
    name = con.execute("SELECT file_name FROM documents WHERE doc_id = ?", (doc,)).fetchone()[0]
    for (text,) in con.execute("SELECT detail_json FROM audit WHERE action = 'arrive' AND detail_json LIKE ?", (f'%"{doc}"%',)):
        try:
            d = json.loads(text)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        original = d.get("original") or ""
        tray = [x.get("doc_id") if isinstance(x, dict) else x for x in d.get("in_tray") or []]
        if os.path.splitext(original)[1].lower() not in MAIL_EXT or doc not in tray:
            continue
        for m in d.get("made") or []:
            if isinstance(m, dict) and m.get("from_file") == original and os.path.basename(m.get("file") or "") == name:
                return original
    return None


def _why_no_line(con, doc) -> str:
    """Why a document in view has no header line: it is not an email's page at all, or its details are not recorded (NOT_RECORDED:
    one wording, whatever the cause). (A document that was ITSELF erased is not here: the gate says there is no such document.)"""
    return NOT_RECORDED if _original_of(con, doc) else "not an email page"


ORIGINAL_SAYS = {"matches": "the kept original file still has the fingerprint this line was read from",
                 "changed": "the kept original file is there but is not the file this line was read from (its fingerprint differs)",
                 "gone": "the kept original file is gone",
                 "unreadable": "the kept original file is there but could not be read, so it was not checked",
                 "unknown": "the record does not say where the kept original file is, so it was not checked"}


def _original_state(con, doc, line) -> dict:
    """DESIGN 9.1: does the kept original still match the fingerprint the line was read from, or is it gone? Reads the one file, on
    this call only (the gate has already refused a document out of view or in the tray). Never a file's words, name or place."""
    import hashlib
    from .drafts import case_folder
    from .machine_intake import _mail_file
    want = line.get("eml_sha256")
    orig = _original_of(con, doc)
    state = "unknown"
    if orig and isinstance(want, str):
        root = os.path.realpath(case_folder(con))
        path = os.path.realpath(_mail_file(con, case_folder(con), orig))
        if not (path == root or path.startswith(root + os.sep)) or not os.path.isfile(path):
            state = "gone"
        else:
            try:
                h = hashlib.sha256()
                with open(path, "rb") as f:
                    for chunk in iter(lambda: f.read(1 << 20), b""):
                        h.update(chunk)
                state = "matches" if h.hexdigest() == want else "changed"
            except OSError:                    # never its text: it names the file
                state = "unreadable"
    return {"state": state, "text": ORIGINAL_SAYS[state]}


def _no_line(con, doc) -> dict:
    return {"ok": False, "doc_id": doc, "reason": _why_no_line(con, doc)}


# ---------------------------------------------------------------------------------------------------------- headers_of
def _hop(h):
    return {k: h[k] for k in ("i", "from", "by", "ip", "with", "at_utc") if k in h}       # an address is shown only if the line has one


def _check(a):
    return {k: a.get(k) for k in ("by", "dkim", "spf", "dmarc")} | {"other": dict(a.get("other") or {})}


def headers_of(con: sqlite3.Connection, doc_id: str) -> dict:
    """One email's latest header line, tidied for reading, wrapped as claims. Raises ArepoError (the taken-out notice, or the
    plain reason) for a document out of view, in the tray, or unknown. An email page with no line answers {"ok": False, "reason"}."""
    doc = _gate(con, doc_id)
    ix = _Index(con)
    line = ix.lines.get(doc)
    if line is None:
        return _no_line(con, doc)
    keys = _lists(line, "answers")
    own = _own(line)
    in_record, ambiguous, out_of_view = [], 0, 0
    for key in keys:
        holders = [d for d in ix.key_vis.get(key, ()) if d != doc]
        if len(holders) == 1:
            in_record.append(holders[0])
        elif len(holders) > 1:
            ambiguous += 1
        elif ix.key_hid.get(key):
            out_of_view += 1
    count = line.get("answers_n") if isinstance(line.get("answers_n"), int) else len(keys)
    count = max(count, len(keys))
    unresolved = count - len(in_record) - ambiguous - out_of_view
    answers = {"count": count, "in_record": sorted(set(in_record)), "ambiguous": ambiguous, "out_of_view": out_of_view,
               "not_in_record": unresolved}
    parts = []
    if answers["in_record"]:
        parts.append("in the record: " + ", ".join(answers["in_record"]))
    if unresolved:
        parts.append("not in the record")
    answers["text"] = (f"answers: {count} earlier email{'s' if count != 1 else ''}" + (f" ({'; '.join(parts)})" if parts else "")
                       if count else "answers: no earlier email")
    return {
        "ok": True, "doc_id": doc, "claims": CLAIMS,
        "message_id": line.get("message_id"),
        "same_message_id_as": [d for d in ix.key_vis.get(own, ()) if d != doc] if own else [],
        "answers": answers, "thread_count": line.get("thread_n", len(_lists(line, "thread"))),
        "return_path": line.get("return_path"), "date": line.get("date"), "date_utc": line.get("date_utc"),
        "hops": [_hop(h) for h in (line.get("hops") or []) if isinstance(h, dict)],
        "hops_n": line.get("hops_n"), "hops_kept": line.get("hops_kept"),
        "checks": [_check(a) for a in (line.get("auth") or []) if isinstance(a, dict)],
        "top_check_by_receiving_server": line.get("auth_top_trusted"),
        "signed_by": [{"d": s.get("d"), "s": s.get("s")} for s in (line.get("dkim_signed_by") or []) if isinstance(s, dict)],
        "flags": list(line.get("flags") or []), "source": line.get("source"), "parser": line.get("parser"),
        "original_file": _original_state(con, doc, line),
    }


# ----------------------------------------------------------------------------------------------------------- thread_of
class _Union:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        root = x
        while self.p[root] != root:
            root = self.p[root]
        while self.p[x] != root:
            self.p[x], x = root, self.p[x]
        return root

    def join(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)           # the smaller name wins: the same answer whatever order joins come in


def _depths(members, parent):
    """Depth of each email, which are on a loop, and how many loops. A chain ends at an email that answers nothing in view
    (depth 0); an email on a loop has depth 0 and the flag; one leading into a loop is one deeper than where it enters."""
    depth, looped, loops = {}, set(), 0
    for start in members:
        if start in depth:
            continue
        path, onpath, cur = [], set(), start
        while cur is not None and cur not in depth and cur not in onpath:
            path.append(cur)
            onpath.add(cur)
            cur = parent.get(cur)
        if cur is None:
            base, rest = -1, path
        elif cur in depth:
            base, rest = depth[cur], path
        else:                                           # back onto this walk: a loop
            at = path.index(cur)
            for d in path[at:]:
                depth[d] = 0
                looped.add(d)
            loops += 1
            base, rest = 0, path[:at]
        for d in reversed(rest):
            base += 1
            depth[d] = base
    return depth, looped, loops


def _entry(doc, line, par, depth, flags, shared):
    auth = line.get("auth")
    a = auth[0] if isinstance(auth, list) and auth and isinstance(auth[0], dict) else {}
    hops = line.get("hops")
    p = {"state": par["state"]}
    if par["state"] == "in_record":
        p["doc_id"] = par["doc"]
    elif par["state"] == "ambiguous":
        p.update(ids=sorted(par["ids"]), count=par["n"], text=AMBIGUOUS)
    elif par["state"] == "not_in_record":
        p["text"] = NOT_IN_RECORD
    elif par["state"] == "out_of_view":
        p["text"] = OUT_OF_VIEW
    else:
        p["text"] = NO_PARENT
    fl = list(line.get("flags") or []) + sorted(flags) + (["ambiguous"] if shared else [])
    return {"doc_id": doc, "date": line.get("date"), "date_utc": line.get("date_utc"), "parent": p,
            "joined_by": par["by"] if par["state"] == "in_record" else None, "depth": depth,
            "top_server": hops[0].get("by") if isinstance(hops, list) and hops and isinstance(hops[0], dict) else None,
            "checks": {"dkim": a.get("dkim"), "spf": a.get("spf"), "dmarc": a.get("dmarc")}, "flags": fl}


def thread_of(con: sqlite3.Connection, doc_id: str, offset: int = 0, limit: int = PAGE) -> dict:
    """The conversation this email is in: its emails ordered by date then document id, at most 200 a call (`offset` pages on;
    `more` says how many are left), with counts. Joined only on stamps found in the record."""
    doc = _gate(con, doc_id)
    ix = _Index(con)
    if doc not in ix.vis:
        return _no_line(con, doc)
    docs = sorted(ix.vis)
    par = {d: _parent_of(ix, d, ix.vis[d]) for d in docs}
    uf = _Union()
    for d in docs:
        uf.find(d)
        rk = _root_key(ix.vis[d])
        if rk is not None:
            uf.join(d, "root:" + rk)
        p = par[d]
        if p["state"] == "in_record":
            uf.join(d, p["doc"])
        elif p["state"] == "ambiguous":
            for x in p["ids"]:
                uf.join(d, x)
    root = uf.find(doc)
    members = [d for d in docs if uf.find(d) == root]
    depth, looped, loops = _depths(members, {d: par[d]["doc"] for d in members if par[d]["state"] == "in_record"})
    ambiguous_keys, unresolved, hidden, entries = set(), set(), set(), []
    for d in members:
        line, p = ix.vis[d], par[d]
        flags = set()
        if d in looped:
            flags.add("loop")
        if p["self"]:
            flags.add("loop")
            loops += 1
        if depth[d] >= DEPTH_CAP:
            flags.add("depth_capped")
        own = _own(line)
        shared = bool(own) and len(ix.key_vis.get(own, ())) > 1
        if shared:
            ambiguous_keys.add(own)
        if p["state"] == "ambiguous":
            ambiguous_keys.add(p["key"])
        elif p["state"] == "not_in_record":
            unresolved.add(p["key"])
        hidden.update(p["hidden"])
        entries.append(_entry(d, line, p, min(depth[d], DEPTH_CAP), flags, shared))
    entries.sort(key=lambda e: (e["date_utc"] is None, e["date_utc"] or "", e["doc_id"]))
    total = len(entries)
    off = max(0, int(offset or 0))
    lim = PAGE if limit is None else max(1, min(int(limit), PAGE))
    shown = entries[off:off + lim]
    counts: dict = {"emails": total, "not_in_record": len(unresolved), "out_of_view": len(hidden), "ambiguous": len(ambiguous_keys),
              "loops": loops}
    counts["summary"] = (f"{total} email{'' if total == 1 else 's'}, {counts['not_in_record']} earlier ones not in the record, "
                         f"{counts['out_of_view']} out of view, {counts['ambiguous']} ambiguous ids, {loops} loops")
    return {"ok": True, "doc_id": doc, "claims": CLAIMS, "how": HOW, "conversation": counts, "offset": off, "returned": len(shown),
            "more": max(0, total - off - len(shown)), "emails": shown}


# ----------------------------------------------------------------------------------------------------------------- search
# ONE search text (R119 part 8, section B). The arrival, the backfill's `index` hook, and the `email` source that `search.rebuild`
# and `search.reindex` use all go through `search_row` (or `index_line`, which calls it), so a line gives byte-identical title and
# text on every path and a rebuild changes nothing.
def search_text(line: dict) -> str:
    """The email's own id, Return-Path, hop host names and addresses, sign-in domains, the Authentication-Results server names
    and the sender-check words. Not the stamps, not the long text fields, not the dates. Words appear once, in the order found."""
    words = [line.get("message_id"), line.get("return_path")]
    for h in line.get("hops") or []:
        if isinstance(h, dict):
            words += [h.get("from"), h.get("by")] + [x for x in (h.get("ip") or []) if isinstance(x, str)]
    for s in line.get("dkim_signed_by") or []:
        if isinstance(s, dict):
            words.append(s.get("d"))
    for a in line.get("auth") or []:
        if isinstance(a, dict):
            words.append(a.get("by"))
            words += [f"{k}={a[k]}" for k in ("dkim", "spf", "dmarc") if isinstance(a.get(k), str)]
    seen, out = set(), []
    for w in words:
        if isinstance(w, str) and w and w not in seen:
            seen.add(w)
            out.append(w)
    return " ".join(out)


_search_text = search_text          # the name part 3 gave it; kept so nothing that used it breaks


def search_title(doc_id: str) -> str:
    return f"Email headers of {doc_id}"


def search_row(doc_id: str, line: dict) -> tuple:
    """(kind, object_id, title, text): the search entry for one document's line."""
    return ("email", doc_id, search_title(doc_id), search_text(line))


def index_line(con: sqlite3.Connection, doc_id: str, line: dict) -> None:
    """Write a document's `email` search entry inside the caller's own transaction: first remove that document's old `email` entry
    (a new line supersedes the old one; the old line stays in the log, its words must not stay findable), then add the new.
    A blanked line is never passed here (callers hold real lines)."""
    con.execute("DELETE FROM search_index WHERE kind = 'email' AND object_id = ?", (doc_id,))
    con.execute("INSERT INTO search_index(kind, object_id, title, text) VALUES (?,?,?,?)", search_row(doc_id, line))


def fill_search(con: sqlite3.Connection, only=None) -> int:
    """The `email` search source: one entry per document in view, from its latest non-blanked line (all of them, or only the ids
    given, to put one back). Adds entries; the caller has cleared the old ones (rebuild and reindex do). Returns how many went in."""
    hidden = {r[0] for r in con.execute("SELECT item_id FROM hidden_now")}
    want = None if only is None else set(only)
    lines = _latest(_rows(con))
    n = 0
    for doc in sorted(lines):
        if doc in hidden or (want is not None and doc not in want):
            continue
        con.execute("INSERT INTO search_index(kind, object_id, title, text) VALUES (?,?,?,?)", search_row(doc, lines[doc]))
        n += 1
    return n
