"""R119 part 5: what the record check says about email header lines (DESIGN section 10, checks C1 to C7).

ONE function, `check_email_headers(con, files=True)`, for the integration part to call from one hook in `check.run_check`. It
returns {"problems": [...], "notes": [...], "counts": {...}}:

  problems  each one turns the check red (blocking). One text per document and rule, `DOC0007 · C2 · what is wrong`.
            At most MAX_LISTED are listed (the last says how many more); counts["problems"] is the true total.
  notes     do not turn anything red: counts, and the one re-read in another parser version.
  counts    plain numbers for the report's summary dictionary: with_lines, without_lines, ambiguous_ids, loops, cut_lines,
            out_of_view, problems, reread, not_reread.

Privacy (DESIGN section 12): every text is made of a document id, a rule tag, a field's NAME from this module's own fixed list,
and counts. Never a header's value, and never a key name found in a line (a hostile line could put words there).

NOT BUILT, on purpose (R119 part 8, DESIGN 10 row C5): the "rotating tenth" fallback. The design said that if the real check ran over its
time, C5 would read only a tenth of the emails each run and say so. This check reads EVERY current line's kept original once, with files
on, and has no such fallback; if the real record's check ever takes too long, that is the place to add it (and to say so in the report).

The kept original (.eml) is opened ONLY by C5, only with files=True, only for a document in view, once per line, and only to
read the one file the line says it was read from (and only when its fingerprint is still the line's `eml_sha256`).
"""
from __future__ import annotations

import hashlib
import json
import os
import re

from .db import ArepoError, placeholder_of
from .emailheaders import FLAGS, LINE_CAP, PARSER, _CONTROL, _WELL_FORMED_ID, build_line, HeadersNotRecorded, key_of, line_sha, line_size

MAX_LISTED = 100
_HEX64 = re.compile(r"[0-9a-f]{64}")
_SOURCE = re.compile(r"[a-z][a-z0-9-]{0,15}")
_CTRL = re.compile(_CONTROL.pattern[:-1] + r"\t\r\n]")
_WORDS = re.compile(r"[<>@\s]")
_EMAIL_EXT = (".eml",)


# ----------------------------------------------------------------------------------------------------------- C1, C2: the line
def _isint(x, low=0):
    return isinstance(x, int) and not isinstance(x, bool) and x >= low


def _hex(x):
    return isinstance(x, str) and bool(_HEX64.fullmatch(x))


def _opt_str(x, cap):
    return x is None or (isinstance(x, str) and len(x) <= cap)


def _stamps(d, name, cap, bad):
    """A list of stamps (sha256 in lower-case hex, never an id as words)."""
    v = d.get(name)
    if not isinstance(v, list) or len(v) > cap:
        bad.append(f"`{name}` is not a list of at most {cap}")
        return
    words = sum(1 for s in v if isinstance(s, str) and _WORDS.search(s))
    other = sum(1 for s in v if not _hex(s)) - words
    if words:
        bad.append(f"`{name}` holds {words} id{'s' if words != 1 else ''} as words, not as stamps")
    if other:
        bad.append(f"`{name}` holds {other} stamp{'s' if other != 1 else ''} that {'are' if other != 1 else 'is'} not a sha256")


def _rows(d, name, cap, need, bad, sub_caps=()):
    v = d.get(name)
    if not isinstance(v, list) or len(v) > cap:
        bad.append(f"`{name}` is not a list of at most {cap}")
        return
    for row in v:
        if not isinstance(row, dict) or any(k not in row for k in need):
            bad.append(f"a row of `{name}` is missing a field or is not a row")
            return
        for k, c in sub_caps:
            if k in row and not _opt_str(row[k], c):
                bad.append(f"a row of `{name}` has `{k}` over its cap or not text")
                return


def _strings(x):
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from _strings(v)
    elif isinstance(x, list):
        for v in x:
            yield from _strings(v)


def _shape(d):
    """What is wrong with the shape of one line: a list of short fixed phrases (no value, no foreign key name)."""
    bad = []
    required = ("v", "source", "parser", "eml_sha256", "head_sha256", "message_id", "message_id_key", "message_id_n", "message_id_other",
                "answers", "answers_n", "thread", "thread_n", "return_path", "date", "date_utc", "hops", "hops_n", "hops_kept",
                "auth", "auth_n", "auth_top_trusted", "dkim_signed_by", "flags", "sha256")
    missing = [k for k in required if k not in d]
    if missing:
        return [f"{len(missing)} required field{'s are' if len(missing) != 1 else ' is'} missing (first: `{missing[0]}`)"]
    if d["v"] != 1 or isinstance(d["v"], bool):
        bad.append("`v` (the line's version) is not 1")
    if not (isinstance(d["source"], str) and _SOURCE.fullmatch(d["source"])):
        bad.append("`source` is not a short lower-case word")
    if not _isint(d["parser"], 1):
        bad.append("`parser` is not a whole number")
    for k in ("eml_sha256", "head_sha256", "sha256"):
        if not _hex(d[k]):
            bad.append(f"`{k}` is not a sha256")
    if not (_opt_str(d["message_id"], 512)):
        bad.append("`message_id` is over its cap or not text")
    if d["message_id_key"] is not None and not _hex(d["message_id_key"]):
        bad.append("`message_id_key` is not a sha256")
    _stamps(d, "message_id_other", 5, bad)
    _stamps(d, "answers", 8, bad)
    _stamps(d, "thread", 50, bad)
    for k in ("message_id_n", "answers_n", "thread_n", "hops_n", "hops_kept", "auth_n"):
        if not _isint(d[k]):
            bad.append(f"`{k}` is not a whole number")
    for k, c in (("return_path", 256), ("date", 100), ("date_utc", 40)):
        if not _opt_str(d[k], c):
            bad.append(f"`{k}` is over its cap or not text")
    if isinstance(d["answers"], list) and _isint(d["answers_n"]) and d["answers_n"] < len(d["answers"]):
        bad.append("`answers_n` is less than the stamps held")
    if isinstance(d["thread"], list) and _isint(d["thread_n"]) and d["thread_n"] < len(d["thread"]):
        bad.append("`thread_n` is less than the stamps held")
    _rows(d, "hops", 40, ("i", "from", "by", "with", "at_utc", "text"), bad, (("from", 255), ("by", 255), ("with", 40), ("text", 400)))
    _rows(d, "auth", 10, ("i", "by", "dkim", "spf", "dmarc", "other", "text"), bad, (("by", 255), ("text", 400)))
    _rows(d, "dkim_signed_by", 5, ("d", "s"), bad, (("d", 255), ("s", 64)))
    if isinstance(d["hops"], list) and _isint(d["hops_kept"]) and _isint(d["hops_n"]):
        if d["hops_kept"] != len(d["hops"]):
            bad.append("`hops_kept` is not the length of the hop list")
        if d["hops_kept"] > d["hops_n"]:
            bad.append("`hops_kept` is more than `hops_n`")
    if isinstance(d["auth"], list) and _isint(d["auth_n"]) and d["auth_n"] < len(d["auth"]):
        bad.append("`auth_n` is less than the sender checks held")
    if not isinstance(d["auth_top_trusted"], bool):
        bad.append("`auth_top_trusted` is not true or false")
    fl = d["flags"]
    if not isinstance(fl, list) or len(fl) > 16 or any(f not in FLAGS for f in fl):
        bad.append("`flags` holds a word that is not one of the allowed flags")
    if any(_CTRL.search(s) for s in _strings({k: v for k, v in d.items() if k != "source"})):
        bad.append("a value holds a control character")
    try:
        if line_size(d) > LINE_CAP:
            bad.append("the line is over its 16 KiB cap")
    except Exception:
        bad.append("the line cannot be measured")
    return bad


def _fingerprints(d):
    """What is wrong with the line's own fingerprints (C2)."""
    bad = []
    mid, key = d.get("message_id"), d.get("message_id_key")
    if isinstance(mid, str) and _WELL_FORMED_ID.fullmatch(mid):
        if key != key_of(mid):
            bad.append("`message_id_key` is not the sha256 of the message id held")
    elif key is not None:
        bad.append("`message_id_key` is set but no well-formed message id is held")
    try:
        if d.get("sha256") != line_sha(d):
            bad.append("the line's own fingerprint (`sha256`) does not match its contents")
    except Exception:
        bad.append("the line's own fingerprint cannot be worked out")
    return bad


# ------------------------------------------------------------------------------------------------ the arrivals: email pages
def _rel_of(root, path):
    if root is None:
        return path or ""
    try:
        return os.path.relpath(path, root).replace(os.sep, "/") if os.path.isabs(path or "") else (path or "")
    except ValueError:
        return path or ""


def _email_pages(con, docs, root):
    """{doc_id: (arrival's log detail, the .eml's place as logged)} for every document that is an email's own page: named by an
    `arrive` line whose original is an .eml, as the page made from that very file (not an attachment, not a PDF that came alone)."""
    from .erase import audit_details
    out = {}
    for _a, _obj, d in audit_details(con, ["arrive"]):
        orig = d.get("original") or ""
        if not orig.lower().endswith(_EMAIL_EXT):
            continue
        pages = [m.get("file") for m in d.get("made") or [] if m.get("from_file") == orig and m.get("file")]
        for doc in d.get("in_tray") or []:
            path = docs.get(doc)
            if path is None:
                continue
            mine = _rel_of(root, path)
            if any(p == mine or os.path.basename(p) == os.path.basename(mine) for p in pages):
                out[doc] = (d, orig)
    return out


def _eml_path(con, root, orig):
    here = os.path.join(root, *orig.split("/"))
    if os.path.isfile(here):
        return here
    try:
        from .machine_intake import _mail_file
        return _mail_file(con, root, orig)
    except Exception:
        return here


# -------------------------------------------------------------------------------------------------------------- the check
def check_email_headers(con, files: bool = True) -> dict:
    from .drafts import case_folder
    problems, notes = {}, []

    def bad(doc, rule, what):
        problems.setdefault((doc, rule), []).append(what)

    try:
        root = case_folder(con)
    except ArepoError:                  # a copy of the record opened with no folder beside it (a backup being proved): no files to find
        root = None
    docs = {r[0]: r[1] for r in con.execute("SELECT doc_id, file_path FROM documents")}
    out_of_view = {r[0] for r in con.execute("SELECT item_id FROM taken_out_now")}
    pages = _email_pages(con, docs, root)

    lines = {}                                  # doc -> [(seq, detail dict or None)], oldest first
    for seq, doc, detail in con.execute("SELECT seq, object_id, detail_json FROM audit WHERE action = 'email-headers' ORDER BY seq"):
        if placeholder_of(detail) is not None:          # blanked when its document was erased for good: nothing to check
            continue
        try:
            d = json.loads(detail)
        except ValueError:
            d = None
        lines.setdefault(doc, []).append((seq, d if isinstance(d, dict) else None))

    current = {}
    cut = reread = not_reread = 0
    for doc in sorted(lines, key=lambda x: (x is None, x or "")):
        seq, d = lines[doc][-1]
        name = doc if isinstance(doc, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", doc) else "(a line with an odd document id)"
        # C6: no two lines for one document name different original files
        shas = {x["eml_sha256"] for _s, x in lines[doc] if x and _hex(x.get("eml_sha256"))}
        if len(shas) > 1:
            bad(name, "C6", f"{len(shas)} different original-file fingerprints are named by {len(lines[doc])} lines for this document")
        if d is None:
            bad(name, "C1", f"log entry {seq} is not a line (it is not a JSON object)")
            continue
        for w in _shape(d):
            bad(name, "C1", w)
        for w in _fingerprints(d):
            bad(name, "C2", w)
        # C3: the document is there and is an email's own page
        page = pages.get(doc)
        if doc not in docs:
            bad(name, "C3", "the document is not in the record")
        elif page is None:
            bad(name, "C3", "the document is not an email's page (no arrival of an .eml made it from that file)")
        else:
            # C4: the line was read from the file that arrived
            arrival, orig = page
            if _hex(d.get("eml_sha256")) and d["eml_sha256"] != arrival.get("sha256"):
                bad(name, "C4", "the line's original-file fingerprint is not the one the arrival logged")
        if isinstance(d.get("flags"), list) and set(d["flags"]) & {"hops_cut", "thread_cut", "shrunk", "answers_cut", "auth_cut", "head_cut", "thread_scan_cut", "answers_scan_cut"}:
            cut += 1
        current[doc] = d

        # C5: read the kept original again (only here is a file opened; only with files=True; never one that is out of view)
        if files and page is not None and doc in docs and root is None:
            not_reread += 1                      # no folder, so no kept original to find
            continue
        if files and page is not None and doc in docs:
            if doc in out_of_view:
                not_reread += 1
                continue
            path = _eml_path(con, root, page[1])
            try:
                with open(path, "rb") as f:
                    raw = f.read()
            except OSError:
                not_reread += 1                  # missing: the file check's own business, not repeated here
                continue
            if hashlib.sha256(raw).hexdigest() != d.get("eml_sha256"):
                not_reread += 1                  # changed: likewise
                continue
            reread += 1
            keep = any("ip" in h for h in d["hops"] if isinstance(h, dict)) if isinstance(d.get("hops"), list) and d["hops"] else True
            try:
                fresh = build_line(raw, source=d.get("source") if isinstance(d.get("source"), str) and _SOURCE.fullmatch(d["source"]) else "intake",
                                   keep_addresses=keep)["sha256"]
            except HeadersNotRecorded:
                fresh = None
            except Exception:
                fresh = None
            if fresh != d.get("sha256") and d.get("parser") == PARSER:
                bad(name, "C5", "read again from the kept original, the line is not what the same reader makes of it")
            elif fresh != d.get("sha256") and _isint(d.get("parser")):
                notes.append(f"{name} · C5 · read again, the kept original gives another line than the one recorded, "
                             f"but the line was made by another version of the reader (version {d['parser']}, now {PARSER}); not a problem")

    # C7: counts (never words)
    visible = {doc: d for doc, d in current.items() if doc not in out_of_view and doc in docs}
    by_key = {}
    for doc, d in visible.items():
        if _hex(d.get("message_id_key")):
            by_key.setdefault(d["message_id_key"], []).append(doc)
    ambiguous = sum(1 for v in by_key.values() if len(v) > 1)
    parent = {}
    for doc, d in visible.items():
        ids = (d.get("answers") if isinstance(d.get("answers"), list) and d.get("answers") else d.get("thread")) or []
        if isinstance(ids, list) and ids and _hex(ids[-1]) and len(by_key.get(ids[-1], ())) == 1:
            parent[doc] = by_key[ids[-1]][0]
    on_loop, done = set(), set()                # each email is walked once, so a reply chain of any length costs one pass
    for start in parent:
        if start in done:
            continue
        path, index, x = [], {}, start
        while x in parent and x not in done and x not in index:
            index[x] = len(path)
            path.append(x)
            x = parent[x]
        if x in index:
            on_loop |= set(path[index[x]:])
        done.update(path)
    without = [doc for doc in pages if doc in docs and doc not in out_of_view and doc not in lines]
    counts = {"with_lines": len(current), "without_lines": len(without), "ambiguous_ids": ambiguous, "loops": len(on_loop),
              "cut_lines": cut, "out_of_view": sum(1 for doc in current if doc in out_of_view), "reread": reread, "not_reread": not_reread}
    if without:
        n = len(without)
        notes.insert(0, f"{n} email{'s have' if n != 1 else ' has'} no header line yet (they are recorded when the header backfill runs).")
    if ambiguous:
        notes.append(f"{ambiguous} message id{'s are' if ambiguous != 1 else ' is'} held by more than one email, so a reply to {'them' if ambiguous != 1 else 'it'} joins none.")
    if on_loop:
        notes.append(f"{len(on_loop)} emails answer each other in a loop.")
    if cut:
        notes.append(f"{cut} header line{'s were' if cut != 1 else ' was'} cut by a cap.")
    if counts["out_of_view"]:
        notes.append(f"{counts['out_of_view']} email{'s' if counts['out_of_view'] != 1 else ''} with a header line {'are' if counts['out_of_view'] != 1 else 'is'} out of view; "
                     "the check does not read the kept original of an email that is out of view.")

    texts = [f"{doc} · {rule} · " + "; ".join(whats) + "." for (doc, rule), whats in sorted(problems.items())]
    counts["problems"] = len(texts)
    if len(texts) > MAX_LISTED:
        texts = texts[:MAX_LISTED] + [f"… and {len(texts) - MAX_LISTED} more problems with email header lines."]
    return {"problems": texts, "notes": notes, "counts": counts}
