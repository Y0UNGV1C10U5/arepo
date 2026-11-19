"""Erasing for good (R101, the second strength of taking things out of the record).

Andy, 18 November 2026: "its my record my app, if i want something out we take it out". Taking out of view hides a thing and
keeps it whole. Erasing is the second, separate step, and only works on something already out of view: the thing's words, every
version of it and Arepo's own copies of its files are deleted, the database file is rewritten so the words are not left inside
it, and all that stays is:

* one row in taken_out (kind, number, when, who, why, and a fingerprint of everything that went) and the log line that names it
  (the take-out line, which holds no words);
* the thing's own old log lines, in their place with their time, who, kind of change, number and fingerprint column, but with
  no words: exactly {"taken out": <the take-out line's number>}. The take-out line records each one's fingerprint, time, who,
  kind of change and number, so the chain still proves (arepo.db.verify_audit);
* its fingerprints where the record kept any (prints rows), and its number, which is never given to anything else.

Order of work, all of it or none (design B4.1): preview (a plain read) -> checks -> a backup that proves -> Arepo's own files for
the things move into <case folder>/.taking-out-<n>/, each checked against its recorded fingerprint -> one transaction with
secure_delete on (fill `erasing`, delete the rows, delete the search rows, write the taken_out rows and the take-out line, blank
the old log lines, empty `erasing`) -> after the commit: the search index's own clean-up, VACUUM, then the held folder is deleted
-> a fresh backup that proves. Stopped anywhere after the files move, the record check is red ("erase not finished") and
`arepo finish-take-out` either puts the files back (nothing was erased) or finishes the clean-up (it was).

Andy's own originals are never touched unless the command names them (--and-originals), each one a place the preview listed,
each one checked to be exactly the file that was copied. Nothing is ever written over anything."""
from __future__ import annotations

import glob
import gzip
import hashlib
import json
import os
import re
import shutil
import sqlite3

from . import hidden
from .db import ArepoError, audit, begin_write, canonical, now, placeholder_of, retired_ids, sha256_file, verify_backup

HOLD = ".taking-out-"
BACKUPS = ("Backups", "arepo")
# Log lines that name a thing among many and hold none of its words (the bulk loads, the migration, the progress marks):
# they are left alone, and the check excuses what they say about a thing that has since been erased.
LEAVE = {"migrate", "progress", "labels-from-legacy", "notes-from-legacy", "fronts-from-legacy", "evidence-from-legacy",
         "drafts-seed", "docket-load", "hang-theories", "fingerprint", "channel-read", "setting", "report-written", "take-out", "bring-back", "scrub"}
# The part of a blanked line that proves things about OTHER things: fingerprints, versions and ids (never free words).
CARRY = ("version", "sha256", "stamp", "file_no", "file_sha256", "prints", "prints_sha256", "targets", "hung", "rests_on",
         "by_front_column", "changes", "links")
PRINTS = ("prints", "prints_sha256")
WORKBENCH = ("working note", "evidence-wanted item", "front", "ruling", "decision owed", "draft", "open item", "suggestion")
LINKS = (("note_links", "note_id = ? OR target_id = ?", 2, ("note_id", "target_id")),
         ("lane_links", "from_id = ? OR target_id = ?", 2, ("from_id", "target_id")),
         ("front_changes", "front_id = ? OR item_id = ?", 2, ("front_id", "item_id")),
         ("depends", "from_id = ? OR on_id = ?", 2, ("from_id", "on_id")),
         ("authority_uses", "authority_id = ? OR used_in = ?", 2, ("authority_id", "used_in")))
NOT_BUILT = "Erasing {kind} for good isn't built yet. Taking it out of view works. Nothing was changed."


def _locked(e: BaseException) -> bool:
    """Another program held the record for longer than Arepo waits (db.BUSY_SECONDS)."""
    return isinstance(e, sqlite3.OperationalError) and ("locked" in str(e) or "busy" in str(e))


def _phase(name: str) -> None:
    """A place the tests can stop an erase, to prove it is safe to be stopped there. Does nothing."""


# ------------------------------------------------------------------------------------------------------------ the log
def carried_map(con: sqlite3.Connection) -> dict:
    """{seq: what that blanked line held for other things}, from the take-out lines that blanked them."""
    out = {}
    for (detail,) in con.execute("SELECT detail_json FROM audit WHERE action = 'take-out' AND detail_json LIKE '%\"carried\"%'"):
        try:
            for seq, d in (json.loads(detail).get("carried") or {}).items():
                out[int(seq)] = d
        except (ValueError, TypeError):
            continue
    return out


def audit_details(con: sqlite3.Connection, actions=None):
    """(action, object_id, detail as a dict) for each log line, oldest first, for the record check. A blanked line gives what its
    take-out line carried for other things, or is left out when it carried nothing: what it held about the erased thing is gone."""
    carried = carried_map(con)
    sql = "SELECT seq, action, object_id, detail_json FROM audit" + (
        f" WHERE action IN ({','.join('?' * len(actions))})" if actions else "") + " ORDER BY seq"
    for seq, action, obj, detail in con.execute(sql, tuple(actions or ())).fetchall():
        if placeholder_of(detail) is not None:
            d = carried.get(seq)
            if d is None:
                continue
        else:
            d = json.loads(detail)
        yield action, obj, d


def _leaves(x):
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from _leaves(v)
    elif isinstance(x, (list, tuple)):
        for v in x:
            yield from _leaves(v)


def _strip(x, ids: set, gone_seqs: set):
    """The same value with every erased id taken out of its lists and maps (a front change that went is taken out by its number)."""
    if isinstance(x, list):
        return [_strip(v, ids, gone_seqs) for v in x if not (isinstance(v, str) and v in ids)]
    if isinstance(x, dict):
        return {k: _strip(v, ids, gone_seqs) for k, v in x.items() if k not in ids and k not in gone_seqs}
    return x


def _lines_to_blank(con: sqlite3.Connection, ids: set, gone_front_changes: set, own_files: set = frozenset()) -> dict:
    """{seq: (row, carried)} for every log line that is the erased things' own, or names one of them in a line that covers several
    things. Never a take-out or bring-back line (those hold no words of the thing), nor a bulk line that only names it."""
    token = re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(re.escape(i) for i in sorted(ids, key=len, reverse=True)) + r")(?![A-Za-z0-9])")
    out = {}
    for row in con.execute("SELECT * FROM audit ORDER BY seq").fetchall():
        if row["action"] in LEAVE or placeholder_of(row["detail_json"]) is not None:
            continue
        d = json.loads(row["detail_json"])
        own = row["object_id"] in ids
        if row["action"] == "arrive":        # one arrival puts several documents in: what it holds for the others stays, as ids and fingerprints
            if own or set(d.get("in_tray") or []) & ids:
                out[row["seq"]] = (row, _arrive_carry(d, ids, own_files))
            continue
        if not own and not any(token.search(s) for s in _leaves(d)):
            continue
        keys = PRINTS if own else CARRY
        carried = {k: _strip(d[k], ids, gone_front_changes) for k in keys if k in d}
        if "changes" in carried:
            carried["changes"] = {k: v for k, v in carried["changes"].items() if int(k) not in gone_front_changes}
        out[row["seq"]] = (row, {k: v for k, v in carried.items() if v not in (None, [], {})})
    return out


def _arrive_carry(d: dict, ids: set, own_files: set) -> dict:
    """What an arrival's log line holds for the documents it made that are NOT being erased: their ids, the files it made for them
    and the attachments it kept beside the email, each with its fingerprint (the check needs them). Not the email's own file name,
    not the file made for an erased document, not the words of anything."""
    keep = {}
    left = [x for x in d.get("in_tray") or [] if x not in ids]
    if left:
        keep["in_tray"] = left
    made = [{"file": m["file"], "sha256": m["sha256"]} for m in d.get("made") or [] if m.get("file") and m.get("sha256") and m["file"] not in own_files]
    if made and left:
        keep["made"] = made
    beside = [{"at": k["at"], "sha256": k["sha256"]} for k in d.get("kept_beside") or [] if k.get("at") and k.get("sha256")]
    if beside and left:
        keep["kept_beside"] = beside
    return keep


def erased_copy(con: sqlite3.Connection, sha: str):
    """(a phrase for where it was, the ids it became) if a file with this fingerprint was erased for good, else None. Kept so that the
    same file turning up again in the Inbox is recognised and not taken in a second time (design decision 7: keep a fingerprint)."""
    if not sha:
        return None
    for seq, at, detail in con.execute("SELECT seq, at, detail_json FROM taken_out WHERE change = 'erased' AND detail_json LIKE ?", (f"%{sha}%",)):
        try:
            d = json.loads(detail)
        except ValueError:
            continue
        if sha in (d.get("fingerprints") or []):
            row = con.execute("SELECT item_id, at FROM taken_out WHERE seq = ?", (seq,)).fetchone()
            return (f"something erased for good on {row['at'][:10]}", [row["item_id"]])
    return None


# ------------------------------------------------------------------------------------------------------------- the plan
def _ids(ids) -> list:
    return hidden._ids(ids)


def _q(con, table, where, args):
    return [dict(r) for r in con.execute(f"SELECT * FROM {table} WHERE {where} ORDER BY rowid", args)]


def _case_files(con) -> str:
    from .drafts import case_folder
    return case_folder(con)


WORKING = re.compile(r"^\d{4}-\d{2}-\d{2} (arrivals|intake)$")      # Arepo's own working folders in the Inbox (as arrivals.WORKING)


def _in(col: str, vals: list) -> tuple:
    return f"{col} IN ({','.join('?' * len(vals))})", tuple(vals)


def _chunks(vals: list, n: int = 300):
    vals = sorted(vals)
    for k in range(0, len(vals), n):
        yield vals[k:k + n]


def _rel(root: str, p: str) -> str:
    if not p or " → " in p:
        return p or ""
    if not os.path.isabs(p):
        return p
    return os.path.relpath(os.path.realpath(p), os.path.realpath(root)).replace(os.sep, "/")


def _own_place(rel: str) -> bool:
    """True for a file in one of Arepo's own working folders in the Inbox (made or copied in by an arrival or by intake)."""
    parts = rel.split("/")
    return len(parts) >= 3 and parts[0] == "Inbox" and bool(WORKING.match(parts[1]))


def _spec(con: sqlite3.Connection, kind: str, i: str) -> dict:
    """What erasing this one thing takes: the rows (as [(table, where, args)], children first), the ids that go with it, Arepo's
    own files, Andy's originals that could be named, and the links that go."""
    table, col, _, children = hidden.KINDS[kind]
    root = _case_files(con)
    ids, retired, dels, own_dels = {i}, {i}, [], []
    spec = {"id": i, "kind": kind, "files": [], "originals": [], "dirs": [], "fingerprints": [], "arrivals": []}
    if kind == "document":
        pages = [dict(r) for r in con.execute("SELECT * FROM pages WHERE doc_id = ? ORDER BY page_num", (i,))]
        page_ids = [p["page_id"] for p in pages]
        stamps = [p["stamp"] for p in pages]
        banks = set()
        it = con.execute("SELECT * FROM intakes WHERE doc_id = ?", (i,)).fetchone()
        seeds = {p["bank_id"] for p in pages if p["bank_id"]} | ({it["bank_file"]} if it and it["bank_file"] else set())
        for b in seeds | {r[0] for k in _chunks(list(seeds)) for r in con.execute(f"SELECT bank_id FROM bank WHERE {_in('parent_id', k)[0]}", k)}:
            if con.execute("SELECT 1 FROM bank WHERE bank_id = ? AND kind IN ('ocr_file', 'ocr_page')", (b,)).fetchone():
                banks.add(b)
        reviews = [r[0] for r in con.execute("SELECT review_id FROM page_reviews WHERE intake_doc = ? OR page_id IN (SELECT page_id FROM pages WHERE doc_id = ?)", (i, i))]
        renders = [dict(r) for r in con.execute("SELECT * FROM renders WHERE page_id IN (SELECT page_id FROM pages WHERE doc_id = ?) ORDER BY render_id", (i,))]
        ids |= set(page_ids) | set(stamps) | banks
        retired |= ids | set(reviews) | {r["render_id"] for r in renders}
        for k in _chunks(page_ids):
            w, a = _in("page_id", k)
            own_dels.append(("page_reviews", f"{w} OR intake_doc = ?", a + (i,)))
            own_dels.append(("renders", w, a))
        if not page_ids:
            own_dels.append(("page_reviews", "intake_doc = ?", (i,)))
        own_dels += [("pages", "doc_id = ?", (i,)), ("intakes", "doc_id = ?", (i,))]
        for k in _chunks(list(banks)):
            own_dels.append(("bank", *_in("bank_id", k)))
        own_dels += [("received_files", "doc_id = ?", (i,))]
        d = con.execute("SELECT * FROM documents WHERE doc_id = ?", (i,)).fetchone()
        for r in renders:
            rel = _rel(root, r["file_path"])
            spec["files"].append({"what": "a page picture", "place": rel, "sha256": r["sha256"], "there": os.path.isfile(os.path.join(root, *rel.split("/")))})
        spec["fingerprints"] += [x for x in (d["sha256"], d["held_sha256"], it["sha256"] if it else None) if x]
        places = {}
        for p_, sha in ((d["file_path"], d["sha256"]), (d["held_at"], d["held_sha256"] or d["sha256"])):
            if p_ and " → " not in p_:
                places.setdefault(_rel(root, p_), sha)
        for a_, o, dd in audit_details(con, ("arrive",)):
            if i in (dd.get("in_tray") or []) and dd.get("original") and dd.get("sha256"):
                places.setdefault(dd["original"], dd["sha256"])
                spec["fingerprints"] += [dd["sha256"]] + ([dd["content_sha256"]] if dd.get("content_sha256") else [])
                spec["arrivals"].append(dd["sha256"])
            for m in dd.get("made") or []:
                if i in (dd.get("in_tray") or []) and m.get("file") and m.get("from_file"):
                    places.setdefault(m["from_file"], m.get("from_sha256"))
        for rel, sha in places.items():
            there = os.path.isfile(os.path.join(root, *rel.split("/")))
            if _own_place(rel) and (sha or not there):
                spec["files"].append({"what": "Arepo's own copy", "place": rel, "sha256": sha, "there": there})
            elif not _own_place(rel) and sha:
                spec["originals"].append({"place": rel, "sha256": sha, "there": there})
        dels = []
        spec["tail"] = [("documents", "doc_id = ?", (i,))]
    elif kind in ("fact", "clock", "letter", "contradiction"):
        props = set()
        if kind == "fact":
            props |= {r[0] for r in con.execute("SELECT object_id FROM audit WHERE action = 'accept' AND json_extract(detail_json, '$.fact_id') = ?", (i,)) if r[0]}
            own_dels += [("fact_sources", "fact_id = ?", (i,)), ("fact_people", "fact_id = ?", (i,)), ("fact_issues", "fact_id = ?", (i,))]
            spec["fingerprints"] += [r[0] for r in con.execute("SELECT sha256 FROM prints WHERE object_id = ?", (i,))]
        else:
            props |= {r[0] for r in con.execute(f"SELECT from_proposal FROM {table} WHERE {col} = ? AND from_proposal IS NOT NULL", (i,))}
            props |= {r[0] for r in con.execute("SELECT from_proposal FROM row_versions WHERE row_id = ? AND from_proposal IS NOT NULL", (i,))}
            props |= {r[0] for r in con.execute("SELECT proposal_id FROM proposals WHERE kind = 'change' AND json_extract(payload_json, '$.row_id') = ?", (i,))}
            own_dels += [("row_sources", "row_id = ?", (i,)), ("row_versions", "row_id = ?", (i,))]
        ids |= props
        retired |= props
        spec["tail"] = [(table, f"{col} = ?", (i,))] + [("proposals", *_in("proposal_id", k)) for k in _chunks(list(props))]
    else:
        for t, c in reversed(children):
            own_dels.append((t, f"{c} = ?", (i,)))
        spec["tail"] = [(table, f"{col} = ?", (i,))]
    for k in _chunks(list(ids)):                                 # workbench links to or from it, and its labels
        for t, c, n, cols in LINKS:
            w = " OR ".join(_in(x, k)[0] for x in cols)
            dels.append((t, w, tuple(k) * len(cols)))
        dels.append(("labels", *_in("object_id", k)))
    spec.update(deletes=dels + own_dels + spec.pop("tail"), ids=ids, retired=retired, search_ids=set(ids))
    if kind == "draft":
        for r in con.execute("SELECT * FROM draft_files WHERE draft_id = ? ORDER BY file_no", (i,)):
            spec["files"].append({"what": "Arepo's own copy", "place": r["file_path"], "sha256": r["sha256"],
                                  "there": os.path.isfile(os.path.join(root, *r["file_path"].split("/")))})
            spec["dirs"].append(os.path.dirname(r["file_path"]))
        for obj, d in ((o, d) for a, o, d in _draft_file_lines(con, i)):
            if d.get("copied_in") and d.get("from") and not os.path.isabs(d["from"]):
                spec["originals"].append({"place": d["from"], "sha256": d.get("file_sha256"),
                                          "there": os.path.isfile(os.path.join(root, *d["from"].split("/")))})
    return spec


def _draft_file_lines(con, draft_id):
    for a, o, d in audit_details(con, ("draft-file",)):
        if o == draft_id:
            yield a, o, d


def _rows_of(con, spec) -> dict:
    out = {}
    for t, where, args in spec["deletes"]:
        rows = _q(con, t, where, args)
        if rows:
            out[t] = out.get(t, []) + [r for r in rows if r not in out.get(t, [])]
    return out


def _backups(con, first_at: str) -> list:
    folder = os.path.join(_case_files(con), *BACKUPS)
    out = []
    for p in sorted(glob.glob(os.path.join(folder, "*.db*"))):
        if p.endswith(".sha256") or p.endswith(".json"):
            continue
        stamp = _iso(os.path.getmtime(p))
        out.append({"name": os.path.basename(p), "made": stamp, "may_hold_it": stamp >= (first_at or "")})
    return out


def _iso(t: float) -> str:
    import datetime as dt
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).replace(microsecond=0).isoformat()


def _mentions(con, items: list) -> list:
    """Other things whose words mention these (search hits on the id and the title's words), as ids only."""
    from .search import _fts_query
    found = set()
    ids = {it["id"] for it in items}
    for it in items:
        title = ""
        for t in ("title", "question", "label", "text"):
            r = con.execute(f"SELECT 1 FROM pragma_table_info('{hidden.KINDS[it['kind']][0]}') WHERE name = ?", (t,)).fetchone() if it["kind"] in hidden.KINDS else None
            if r:
                title = con.execute(f"SELECT {t} FROM {hidden.KINDS[it['kind']][0]} WHERE {hidden.KINDS[it['kind']][1]} = ?", (it["id"],)).fetchone()
                title = title[0] if title else ""
                break
        words = sorted({w for w in re.findall(r"[A-Za-z][A-Za-z'’-]{3,}", title or "")}, key=len, reverse=True)[:3]
        for q in [it["id"]] + words:
            fq = _fts_query(q)
            if not fq:
                continue
            for (o,) in con.execute("SELECT DISTINCT object_id FROM search_index WHERE search_index MATCH ? LIMIT 50", (fq,)):
                if o not in ids and not hidden.is_hidden(con, o):
                    found.add(o)
    return sorted(found)[:40]


def _blockers(con, specs: list, ids: set) -> list:
    """What rests on these that isn't in the same command: the record's own things block, and so do notes merged into one, and a
    draft that is out of view and sits on a front being erased. (Workbench links and drafts on a front are dealt with by the erase.)"""
    out = []
    for s in specs:
        for r in hidden._rests_on(con, s["kind"], s["id"], ids):
            if r["side"] in ("record", "table"):      # a docket, discovery or cost row resting on it: named in the same command, or it stays
                out.append({**r, "of": s["id"]})
        if s["kind"] == "working note":
            for (n,) in con.execute("SELECT note_id FROM notes WHERE merged_into = ?", (s["id"],)):
                if n not in ids:
                    out.append({"id": n, "kind": "working note", "side": "workbench", "how": "was merged into it", "of": s["id"]})
        if s["kind"] == "front":
            for (d,) in con.execute("SELECT draft_id FROM drafts WHERE front_id = ?", (s["id"],)):
                if d not in ids and hidden.is_hidden(con, d):
                    out.append({"id": d, "kind": "draft", "side": "workbench", "how": "is out of view and is on it: bring it back, or include it", "of": s["id"]})
    return out


def _check_can(con, i: str) -> str:
    kind = hidden.kind_of(con, i)
    if kind is None:
        last = hidden.last_change(con, i)
        if last and last["change"] == "erased":
            raise ArepoError(f"{i} was already erased for good on {last['at'][:10]}. Nothing was changed.")
        raise ArepoError(f"There's nothing numbered {i} in the record, so there is nothing to erase. Nothing was changed.")
    if kind == hidden.HIDDEN_WITH_DOCUMENT:
        doc = con.execute("SELECT doc_id FROM pages WHERE stamp = ? OR page_id = ?", (i, i)).fetchone()[0]
        raise ArepoError(f"{i} is a page of {doc}. A page goes with its document: erase {doc}. Nothing was changed.")
    last = hidden.last_change(con, i)
    if not last or last["change"] != "out of view":
        raise ArepoError(f"{i} isn't out of view. Erasing only works on something already taken out of view "
                         f"(`arepo take-out {i}`), so that two separate yeses come before anything is gone for good. Nothing was changed.")
    return kind


def _plan(con, ids: list) -> dict:
    ids = _ids(ids)
    specs = []
    for i in ids:
        kind = _check_can(con, i)
        specs.append(_spec(con, kind, i))
    return {"ids": ids, "specs": specs}


def preview(con: sqlite3.Connection, ids, _ignore=()) -> dict:
    """What erasing these would touch: rows by table, what rests on each, Arepo's own files and Andy's originals, other things whose
    words mention them (ids only), the backups that may hold them, and a fingerprint of all of that and the log's last line. A plain
    read: nothing is written, so the database file is the same afterwards."""
    plan = _plan(con, ids)
    idset = set(plan["ids"])
    items = []
    for s in plan["specs"]:
        rows = _rows_of(con, s)
        first = min([con.execute("SELECT min(at) FROM audit WHERE object_id = ?", (x,)).fetchone()[0] or "~" for x in s["ids"]]); first = None if first == "~" else first
        items.append({"id": s["id"], "kind": s["kind"], "rows": {t: len(r) for t, r in rows.items()},
                      "searchable_rows": sum(con.execute("SELECT count(*) FROM search_index WHERE object_id = ?", (x,)).fetchone()[0] for x in s["search_ids"]),
                      "rests_on_it": hidden._rests_on(con, s["kind"], s["id"], idset), "files": s["files"], "originals": s["originals"],
                      **({"named_it_once": hidden.named_once(con, s["kind"], s["id"])} if hidden.named_once(con, s["kind"], s["id"]) else {}),
                      "log_lines": sum(con.execute("SELECT count(*) FROM audit WHERE object_id = ? AND action NOT IN ('take-out', 'bring-back')", (x,)).fetchone()[0] for x in s["ids"]),
                      "first_log_line_at": first})
    first_at = min([i["first_log_line_at"] for i in items if i["first_log_line_at"]] or [""])
    last = con.execute("SELECT seq, hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
    # Other things' log lines that name an erased number lose their words too (the erase blanks them): Andy is shown which things,
    # and how many of their lines, before he says yes, and the list is part of the fingerprint.
    every = set()
    for s in plan["specs"]:
        every |= s["ids"]
    others = {}
    for row, _ in _lines_to_blank(con, every, set(), {f["place"] for s in plan["specs"] for f in s["files"]}).values():
        if row["object_id"] not in every:
            others[row["object_id"] or "(a line about several things)"] = others.get(row["object_id"] or "(a line about several things)", 0) + 1
    body = {"items": items, "log_last": [last["seq"], last["hash"]] if last else None, "mentioned_in": _mentions(con, items),
            "other_log_lines": dict(sorted(others.items())),
            "backups": [b["name"] for b in _backups(con, first_at) if b["name"] not in _ignore]}
    fp = hashlib.sha256(canonical(["erase preview", body]).encode("utf-8")).hexdigest()
    block = _blockers(con, plan["specs"], idset)
    return {"preview_sha256": fp, **body, "blocked_by": block, "backups_detail": _backups(con, first_at),
            "what_happens": ("Each is erased for good: its words, every version of it and Arepo's own copies of its files are deleted, and "
                             "the database file is rewritten so its words are not left inside it. The log keeps only a line saying what kind of "
                             "thing was erased, when and why (the why is kept for good), and its old log lines keep only when, who, what kind of "
                             "change and its number. Its number is never given to anything else. This can't be undone. Backups made while it "
                             "was in the record still hold it: Arepo never deletes a backup. Andy's own original files are untouched unless "
                             "named with --and-originals.")}


# ------------------------------------------------------------------------------------------------------------ the erase
def _hold_dirs(con) -> list:
    return sorted(glob.glob(os.path.join(_case_files(con), HOLD + "*")))


def _words_sha(rows: dict, files: list) -> str:
    return hashlib.sha256(canonical(["erased", rows, [f["sha256"] for f in files]]).encode("utf-8")).hexdigest()


def _backup(con, tag: str) -> str:
    """A whole copy of the record, made the nightly job's way (Backups/arepo/<name>_<tag>_<time>.db.gz with its fingerprint file),
    never over anything, then proved with verify-backup. Refuses, saying why, if it doesn't prove."""
    db = con.execute("PRAGMA database_list").fetchone()[2]
    folder = os.path.join(os.path.dirname(os.path.realpath(db)), *BACKUPS)
    os.makedirs(folder, exist_ok=True)
    src = sqlite3.connect(db)
    mem = sqlite3.connect(":memory:")
    try:
        src.backup(mem)
        data = mem.serialize()
    finally:
        src.close()
        mem.close()
    stamp = re.sub(r"[^0-9]", "", now())[:12]
    base = os.path.splitext(os.path.basename(db))[0]
    k, out = 0, None
    while out is None:
        cand = os.path.join(folder, f"{base}_{tag}_{stamp}{'' if not k else '-' + str(k)}.db.gz")
        try:
            with open(cand, "xb") as f, gzip.GzipFile(fileobj=f, mode="wb") as g:
                g.write(data)
            out = cand
        except FileExistsError:
            k += 1
    with open(out + ".sha256", "x", encoding="utf-8") as f:
        f.write(f"{sha256_file(out)}  {os.path.basename(out)}\n")
    proof = verify_backup(db, out)
    if proof["problems"]:
        raise ArepoError(f"The backup made for the erase ({os.path.basename(out)}) doesn't prove: {'; '.join(proof['problems'])}. "
                         "Nothing was erased." if tag.startswith("before") else
                         f"The backup made after the erase ({os.path.basename(out)}) doesn't prove: {'; '.join(proof['problems'])}. "
                         "The erase itself is done and can't be undone; only this backup failed. Make another backup and tell Andy.")
    return out


def _check_originals(con, specs, named) -> list:
    """The originals the command names: each one a place the preview listed, still exactly the file that was copied."""
    listed = {}
    for s in specs:
        for o in s["originals"]:
            listed[o["place"]] = (s["id"], o)
    out = []
    for place in dict.fromkeys(p.strip().strip("/") for p in named or [] if p and p.strip()):
        if place not in listed:
            raise ArepoError(f"{place} isn't one of its originals. The originals Arepo knows of are: "
                             f"{', '.join(listed) or 'none'}. Nothing was changed.")
        _, o = listed[place]
        full = os.path.join(_case_files(con), *place.split("/"))
        if not os.path.isfile(full) or os.path.islink(full):
            raise ArepoError(f"{place} isn't there any more, so it can't be erased with the rest. Leave it out of --and-originals. Nothing was changed.")
        if not o.get("sha256") or sha256_file(full) != o["sha256"]:
            raise ArepoError(f"{place} has changed since it was copied in, so it is not the file that was recorded: it may be newer work, and it is left alone. "
                             "Leave it out of --and-originals. Nothing was changed.")
        out.append({"place": place, "sha256": o["sha256"]})
    return out


def _hold(con, specs, originals, seq: int) -> str:
    """Move Arepo's own files (and the originals named) into the held folder, each checked first against its recorded fingerprint.
    The plan is written before the first move, so a stop leaves enough to go on from. Returns the held folder, or '' if none."""
    from .filing import _move, _put_back
    root = _case_files(con)
    jobs = []
    for s in specs:
        for f in s["files"]:
            jobs.append((os.path.join(root, *f["place"].split("/")), f["sha256"], s["id"]))
    for o in originals:
        jobs.append((os.path.join(root, *o["place"].split("/")), o["sha256"], "original"))
    # (the folder is made even when there is no file to hold: its plan is the mark that an erase is under way, so a stop before the
    # clean-up is finished turns the check red and `arepo finish-take-out` knows what to do)
    for src, sha, _ in jobs:
        if not os.path.isfile(src) or os.path.islink(src):
            raise ArepoError(f"One of its files isn't where the record says ({os.path.relpath(src, root)}), so nothing was erased. "
                             "Put it back (from a backup) or run the record check. Nothing was changed.")
        if sha256_file(src) != sha:
            raise ArepoError(f"One of its files ({os.path.relpath(src, root)}) is not the file that was recorded: its fingerprint differs. "
                             "Nothing was erased, and the file is where it was. Nothing was changed.")
    hold = os.path.join(root, f"{HOLD}{seq}")
    os.mkdir(hold)
    moves = [{"from": src, "to": os.path.join(hold, f"{n:04d}.held"), "sha": sha} for n, (src, sha, _) in enumerate(jobs, start=1)]
    dirs = sorted({os.path.join(root, *d.split("/")) for s in specs for d in s["dirs"]})
    plan = {"seq": seq, "ids": [s["id"] for s in specs], "moves": moves, "dirs": dirs}
    tmp = os.path.join(hold, "plan.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(plan, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, os.path.join(hold, "plan.json"))
    done = []
    try:
        for m in moves:
            _move(m["from"], m["to"], m["sha"])
            done.append((m["from"], m["to"]))
    except Exception:
        _put_back(done)
        shutil.rmtree(hold, ignore_errors=True)
        raise
    return hold


def _put_files_back(hold: str) -> int:
    from .filing import _rename_noreplace
    plan = json.load(open(os.path.join(hold, "plan.json"), encoding="utf-8"))
    n = 0
    for m in reversed(plan["moves"]):
        if os.path.isfile(m["to"]) and not os.path.lexists(m["from"]):
            os.makedirs(os.path.dirname(m["from"]), exist_ok=True)
            _rename_noreplace(m["to"], m["from"])
            n += 1
    shutil.rmtree(hold)
    return n


def _drop_hold(hold: str) -> None:
    """Delete the held files and the folders they sat in (only those that are now empty)."""
    plan = {}
    try:
        plan = json.load(open(os.path.join(hold, "plan.json"), encoding="utf-8"))
    except (OSError, ValueError):
        pass
    shutil.rmtree(hold)
    for d in plan.get("dirs", []):
        try:
            os.rmdir(d)
        except OSError:
            pass


def _clean(con) -> None:
    """After the commit: the search index's own clean-up, then the database file rewritten, so the words aren't left inside it."""
    con.execute("PRAGMA secure_delete = ON")
    try:
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except sqlite3.DatabaseError:
        pass
    con.execute("INSERT INTO search_index(search_index) VALUES('optimize')")
    con.commit()
    _phase("optimized")
    con.execute("VACUUM")
    _phase("vacuumed")


def erase(con: sqlite3.Connection, ids, *, who: str, why: str, preview_sha256: str, and_originals=(), commit: bool = True) -> dict:
    """Erase things for good, on the owner's word only, only what is already out of view, only after a preview of exactly these
    (its fingerprint must still match the record) and only when nothing in the record rests on them that isn't in the same command.
    All of it or none."""
    ids = _ids(ids)
    why = (why or "").strip()
    who = hidden._who(con, who)
    if not why:
        raise ArepoError("Say why: a few words, kept for good with the change. Nothing was changed.")
    if not (preview_sha256 or "").strip():
        raise ArepoError("Run `arepo take-out-preview` for exactly these first and give its fingerprint as --preview. Nothing was changed.")
    if _hold_dirs(con):
        raise ArepoError("An earlier erase was stopped before it finished. Run `arepo finish-take-out` first. Nothing was changed.")
    if con.in_transaction:
        con.commit()
    # 1. the checks, and the proof that nothing has changed since Andy was shown the preview
    prev = _validated(con, ids, why, preview_sha256, and_originals)
    con.rollback()
    # 2. a backup that proves, before anything goes
    before = _backup(con, "before-erase")
    # 3. under the write lock: look again, hold the files, then change the record
    con.execute("PRAGMA secure_delete = ON")
    hold = ""
    try:
        begin_write(con)
        prev = _validated(con, ids, why, preview_sha256, and_originals, _ignore=(os.path.basename(before), os.path.basename(before) + ".sha256"))
        plan, originals = prev["plan"], prev["originals"]
        seq = 1 + (con.execute("SELECT max(seq) FROM taken_out").fetchone()[0] or 0)
        hold = _hold(con, plan["specs"], originals, seq)
        _phase("held")
        _phase("begun")
        result = _transaction(con, plan, originals, who, why, preview_sha256.strip().lower())
        _phase("before commit")
        if commit:
            con.commit()
    except Exception as e:
        con.rollback()
        if hold and os.path.isdir(hold):
            _put_files_back(hold)
        if _locked(e):
            raise ArepoError("Another program was reading the record the whole time Arepo waited, so the erase couldn't be saved. "
                             "Nothing was erased and the record is as it was. Try again in a moment.") from None
        raise
    _phase("committed")
    if commit:
        try:
            _clean(con)
        except sqlite3.OperationalError as e:
            if not _locked(e):
                raise
            con.rollback()        # let go of the record: a half-taken write lock would keep every other program out
            raise ArepoError(f"The erase is saved: {', '.join(plan['ids'])} can't be read or brought back. But its last step, rewriting the "
                             "database file so the words aren't left inside it, couldn't finish because another program was reading the "
                             "record. Run `arepo finish-take-out` to finish it; until then the record check says an erase isn't finished.") from None
        if hold:
            _drop_hold(hold)
        _phase("folder deleted")
        after = _backup(con, "after-erase")
        result["backups"] = [os.path.basename(before), os.path.basename(after)]
    _phase("backed up")
    result["message"] = (f"Erased for good: {', '.join(ids)}. Their words, their versions and Arepo's copies of their files are gone, and the "
                         f"database file was rewritten. The log keeps a line saying what was erased, when and why; their numbers are never used again. "
                         f"Backups made before still hold them ({', '.join(result.get('backups', [])[:1])} is the one made just now, before).")
    return result


def _validated(con, ids, why, preview_sha256, and_originals, _ignore=()) -> dict:
    plan = _plan(con, ids)
    idset = set(plan["ids"])
    for s in plan["specs"]:
        if hidden.why_repeats_it(con, s["kind"], s["id"], why):
            raise ArepoError(f"The why repeats {s['id']}'s own words. The log keeps a why for good, so say it in your own words, "
                             "without quoting what is being erased. Nothing was changed.")
    if preview(con, ids, _ignore)["preview_sha256"] != preview_sha256.strip().lower():
        raise ArepoError("That preview is out of date: the record has changed since it was made, or it was made for other things. "
                         "Run `arepo take-out-preview` again and show Andy what it says now. Nothing was changed.")
    block = _blockers(con, plan["specs"], idset)
    if block:
        raise ArepoError("These can't be erased yet, because something else rests on them: "
                         + "; ".join(f"{b['id']} ({b['kind']}) {b['how']}" + (f", of {b['of']}" if b.get("of") else "") for b in block)
                         + ". Include those in the same command (they must be out of view too), or leave these. Nothing was changed.")
    return {"plan": plan, "originals": _check_originals(con, plan["specs"], and_originals)}


CLEARED_WHY = {"copy": "the copy it pointed at was erased for good", "in_reply_to": "the request it answered was erased for good",
               "draft_id": "its draft was erased for good"}


def clearing_steps(con, ids: set) -> list:
    """What the erase CLEARS by a new version, in the order it does it, read from the record as it stands (nothing is written):
    [{lane, id, changes, why, named}] where named are the erased ids the row names now. An authority's copy (and it drops to needs
    re-check if it was checked), a response's request, a discovery item's draft. The scrub reads the same list to know these new
    versions are the erase's own side change (and checks them against what the live erase retired)."""
    from . import lanes
    marks = ",".join("?" * len(ids))
    args = tuple(sorted(ids))
    out = []
    for a in con.execute(f"SELECT authority_id, copy_doc, copy_stamp, status FROM authorities WHERE (copy_doc IN ({marks}) OR copy_stamp IN ({marks})) "
                         f"AND authority_id NOT IN ({marks}) ORDER BY authority_id", args * 3).fetchall():
        change = {"copy_doc": lanes.CLEAR, "copy_stamp": lanes.CLEAR}
        if a["status"] == "checked":
            change["status"] = "needs re-check"
        out.append({"lane": lanes.AUTHORITY, "id": a[0], "changes": change, "why": CLEARED_WHY["copy"], "named": [x for x in (a[1], a[2]) if x in ids]})
    for col in ("in_reply_to", "draft_id"):
        for d in con.execute(f"SELECT discovery_id, {col} FROM discovery WHERE {col} IN ({marks}) AND discovery_id NOT IN ({marks}) ORDER BY discovery_id", args * 2).fetchall():
            out.append({"lane": lanes.DISCOVERY, "id": d[0], "changes": {col: lanes.CLEAR}, "why": CLEARED_WHY[col], "named": [d[1]]})
    return out


def _clear_what_names_them(con, ids: set, who: str) -> None:
    """What names an erased thing by a column that is cleared, not erased: an authority's copy (and it drops to needs re-check), a
    response's request, a discovery item's draft. Each gets a new version with the column empty (the old versions keep the id: HISTORY)."""
    from . import lanes
    for step in clearing_steps(con, ids):
        lanes.update(con, step["lane"], step["id"], step["changes"], who=who, why=step["why"])


def _transaction(con, plan, originals, who, why, fp) -> dict:
    specs = plan["specs"]
    ids = set()
    for s in specs:
        ids |= s["ids"]
    retired = set()
    for s in specs:
        retired |= s["retired"]
    # a front that goes: each draft on it first gets a version with no front, as taking a thing off a front does
    from . import lanes
    for s in specs:
        if s["kind"] == "front":
            for (d,) in con.execute("SELECT draft_id FROM drafts WHERE front_id = ? AND draft_id NOT IN (%s)" % ",".join("?" * len(ids)), (s["id"], *ids)).fetchall():
                lanes.update(con, lanes.DRAFT, d, {"front_id": lanes.CLEAR}, who=who, why=f"its front {s['id']} was erased")
    _clear_what_names_them(con, ids, who)
    con.execute("PRAGMA defer_foreign_keys = ON")      # a statement and the note it came from may go in either order: checked at the end
    con.create_function("arepo_erasing", 0, lambda: 1)  # the one connection the table `erasing` accepts rows from (see schema.sql)
    try:
        for i in ids:
            con.execute("INSERT OR IGNORE INTO erasing(item_id) VALUES (?)", (i,))
    finally:
        con.create_function("arepo_erasing", 0, None)
    items, links_removed, gone_changes = [], [], set()
    for s in specs:
        rows = _rows_of(con, s)
        for t, cols in (("note_links", ("note_id", "target_id")), ("lane_links", ("from_id", "target_id")), ("depends", ("from_id", "on_id")),
                        ("front_changes", ("front_id", "item_id"))):
            for r in rows.get(t, []):
                links_removed.append([r[cols[0]], r[cols[1]]])
                if t == "front_changes":
                    gone_changes.add(r["seq"])
        words = _words_sha(rows, s["files"])
        items.append({"id": s["id"], "kind": s["kind"], "words_sha256": words, "rows": {t: len(r) for t, r in rows.items()},
                      "files": len(s["files"]), "originals": len([o for o in originals])})
        for t, where, args in s["deletes"]:
            con.execute(f"DELETE FROM {t} WHERE {where}", args)
        for sid in sorted(s["search_ids"]):
            con.execute("DELETE FROM search_index WHERE object_id = ?", (sid,))
        s["_words"] = words
    _phase("deleted")
    rows_taken = {}
    for s in specs:
        cur = con.execute("INSERT INTO taken_out(item_id, kind, change, at, by, why, words_sha256, detail_json) VALUES (?,?,?,?,?,?,?,?)",
                          (s["id"], s["kind"], "erased", now(), who, why, s["_words"],
                           canonical({"retired": sorted(retired & s["retired"]), "file_sha256": sorted({f["sha256"] for f in s["files"] if f["sha256"]}),
                                      "fingerprints": sorted(set(s["fingerprints"]))})))
        rows_taken[s["id"]] = con.execute("SELECT * FROM taken_out WHERE seq = ?", (cur.lastrowid,)).fetchone()
    blank = _lines_to_blank(con, ids, gone_changes, {f["place"] for s_ in specs for f in s_["files"]})
    blanked = {str(seq): {"hash": r["hash"], "at": r["at"], "actor": r["actor"], "action": r["action"], "object": r["object_id"],
                          "detail_sha256": hashlib.sha256(r["detail_json"].encode("utf-8")).hexdigest()} for seq, (r, _) in blank.items()}
    carried = {str(seq): c for seq, (_, c) in blank.items() if c}
    detail = {"change": "erased", "why": why, "preview_sha256": fp, "items": items, "blanked": blanked, "carried": carried,
              "links_removed": sorted(links_removed), "retired": sorted(retired),
              "changes": {str(r["seq"]): hidden.change_sha(r) for r in rows_taken.values()}}
    audit(con, who, "take-out", specs[0]["id"], detail)
    seq = con.execute("SELECT max(seq) FROM audit").fetchone()[0]
    for s_ in blank:
        con.execute("UPDATE audit SET detail_json = ? WHERE seq = ?", (canonical({"taken out": seq}), s_))
    _phase("log written")
    con.execute("DELETE FROM erasing")
    left = [x for x in problems(con, files=False) if "still name something erased" in x or "still hold something erased" in x]
    if left:          # whatever the rests-on lists missed: refuse here, before the commit, rather than leave a record that cites what is gone
        raise ArepoError(f"Erasing would leave something in the record still resting on what is gone ({left[0]}). Nothing was erased.")
    bad = con.execute("PRAGMA foreign_key_check").fetchall()
    if bad:
        raise ArepoError(f"Erasing would leave {len(bad)} row(s) pointing at something that is gone ({bad[0][0]} points at {bad[0][2]}). "
                         "Nothing was erased.")
    return {"erased": [s["id"] for s in specs], "take_out_line": seq, "blanked_lines": len(blank), "originals_erased": [o["place"] for o in originals]}


# -------------------------------------------------------------------------------------------------- finishing, and the check
def finish(con: sqlite3.Connection) -> dict:
    """Put right an erase that was stopped: files held but nothing erased go back where they were; erased, the clean-up (the
    database file rewritten, the held folder deleted, a fresh backup) is finished."""
    holds = _hold_dirs(con)
    if not holds:
        return {"message": "There is nothing to finish: no erase was stopped part-way."}
    said = []
    for hold in holds:
        try:
            plan = json.load(open(os.path.join(hold, "plan.json"), encoding="utf-8"))
        except (OSError, ValueError):
            raise ArepoError(f"{os.path.basename(hold)} has no readable plan, so it can't be finished by itself. Nothing was changed. "
                             "Tell Andy: it needs a build session.") from None
        erased = {r[0] for r in con.execute("SELECT item_id FROM taken_out WHERE change = 'erased'")}
        mine = set(plan["ids"])
        if mine <= erased:
            if con.in_transaction:
                con.commit()
            try:
                _clean(con)
            except sqlite3.OperationalError as e:
                if not _locked(e):
                    raise
                con.rollback()        # let go of the record: a half-taken write lock would keep every other program out
                raise ArepoError("Another program was reading the record the whole time Arepo waited, so the database file couldn't be "
                                 "rewritten. Nothing was changed. Run `arepo finish-take-out` again in a moment.") from None
            _drop_hold(hold)
            _backup(con, "after-erase")
            said.append(f"Finished erasing {', '.join(plan['ids'])}: the database file was rewritten and the held files were deleted.")
        elif not (mine & erased):
            n = _put_files_back(hold)
            said.append(f"Nothing had been erased: {n} {'file' if n == 1 else 'files'} put back where they were. The record is as it was.")
        else:
            raise ArepoError("Some but not all of an erase went through, which can't happen. Nothing was changed. Tell Andy: it needs a build session.")
    return {"message": " ".join(said)}


ID_COLUMNS = ("note_id", "target_id", "front_id", "item_id", "ruling_id", "decision_id", "draft_id", "from_id", "on_id", "object_id",
              "proposal_id", "row_id", "fact_id", "statement_id", "doc_id", "page_id", "stamp", "bank_id", "render_id", "corr_id",
              "d_id", "clock_id", "from_proposal", "from_note", "replaces", "intake_doc",
              # the four tables of format 12: their own ids, and every column that holds another thing's id (see hidden.PAPER_COLUMNS)
              "docket_id", "discovery_id", "authority_id", "cost_id", "used_in", "paper_doc", "transcript_doc", "proof_doc", "proof_stamp",
              "copy_doc", "copy_stamp", "register_stamp", "first_stamp", "last_stamp", "ruling_stamp", "in_reply_to", "clock_proposal")


# an earlier version of a draft says which front it was on: that is the draft's history, and an id only. The same for the columns the
# erase CLEARS by a new version (an authority's copy, a response's request, a discovery item's draft): the old versions keep the ids.
HISTORY = {("draft_versions", "front_id"), ("authority_versions", "copy_doc"), ("authority_versions", "copy_stamp"),
           ("discovery_versions", "in_reply_to"), ("discovery_versions", "draft_id"),
           # a docket row that once named another paper keeps that id in its old versions (an id only, no words): the cascade looks at
           # what the row says now (PA, Claude's P4)
           ("docket_versions", "doc_id"), ("docket_versions", "first_stamp"), ("docket_versions", "last_stamp"), ("docket_versions", "register_stamp"),
           # a cost corrected to another proof or ruling page: its earlier version keeps the old id (an id only, no words); the cost no longer rests on it
           ("cost_versions", "proof_doc"), ("cost_versions", "proof_stamp"), ("cost_versions", "ruling_stamp")}


def problems(con: sqlite3.Connection, files: bool = True) -> list:
    """What is wrong about erasing, for the record check: an erase not finished, `erasing` not empty, or something of an erased
    thing still in a table or in search. (Every take-out row against the log, both ways, is the check's other work.)"""
    out = []
    try:
        holds = _hold_dirs(con) if files else []        # a copy that isn't a file on disk (a backup read in memory) has no folder
    except ArepoError:
        holds = []
    if holds:
        out.append("erase not finished: " + ", ".join(os.path.basename(h) for h in holds) + " (run `arepo finish-take-out`)")
    if con.execute("SELECT count(*) FROM erasing").fetchone()[0]:
        out.append("the table `erasing` isn't empty")
    erased = retired_ids(con)
    if erased:
        ids = sorted(erased)
        for t in [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'search_index%'")]:
            if t in ("taken_out", "audit", "prints", "erasing", "meta"):
                continue
            for c in [r[1] for r in con.execute(f"PRAGMA table_info({t})") if r[1] in ID_COLUMNS and (t, r[1]) not in HISTORY]:
                for k in range(0, len(ids), 400):
                    chunk = ids[k:k + 400]
                    n = con.execute(f"SELECT count(*) FROM {t} WHERE {c} IN ({','.join('?' * len(chunk))})", chunk).fetchone()[0]
                    if n:
                        out.append(f"{n} row(s) of {t} still name something erased ({c})")
        n = 0                                               # in batches, like the tables above: one long document uses hundreds of numbers
        for k in range(0, len(ids), 400):
            chunk = ids[k:k + 400]
            n += con.execute(f"SELECT count(*) FROM search_index WHERE object_id IN ({','.join('?' * len(chunk))})", chunk).fetchone()[0]
        if n:
            out.append(f"{n} search row(s) still hold something erased")
    return out
