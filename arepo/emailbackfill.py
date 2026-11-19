"""The backfill (R119 part 4, DESIGN sections 11 to 13): the header line an arrival writes for a new email, written for the emails
already in the record, read from the original email file kept beside each one.

One planner decides everything (`_plan`): which emails, whether each is skipped and why, and the line it would write. The preview
and the run both walk that one planner, so they cannot drift apart. The preview writes nothing (the connection is made read-only
while it works). The run writes one log line per email, in one transaction per email, and never changes any other row.

Privacy (DESIGN section 12): everything this module returns, prints or logs is counts, reason words and document ids. A header's
words exist only inside the line that is written to the log (and what the search hook is given). The reader's failure is a kind
word; no exception text is ever passed on.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time

from . import emailheaders, erase
from .db import audit, begin_write, placeholder_of
from .drafts import case_folder
from .hidden import hidden_ids
from .machine_intake import _mail_file

ACTION = "email-headers"                 # the log action the line goes under (DESIGN section 4)
SUMMARY_ACTION = "email-headers-backfill"      # the one summary line a run that did something writes: counts only, no ids
DEFAULT_WHO = "email-headers-backfill"   # the actor name when none is given; the setting is `who`
SOURCE = "backfill"                      # the line's `source`: who wrote it (not part of its fingerprint)
DEFAULT_BATCH = 200                      # arrival lines read, planned and written at a time
MAX_FAILURES = 3                         # this many emails failing in a row stop the run (as the inbox run does)
LOCK_RETRIES = 3                         # a record locked by another program: tried again this many times ...
LOCK_WAIT = 5                            # ... this many seconds apart (a test sets this to 0)
LOCKED_SAID = (f"Stopped: another program is writing to the record (it was locked, and still was after {{n}} more tries). Nothing was "
               "lost and no email was half done. Run it again when no Hillside chat is working.")
IDS_CAP = 1000                           # document ids listed per reason
REASONS = ("copy", "not_email_page", "document_gone", "out_of_view", "in_tray", "original_not_logged",
           "file_missing", "file_changed", "file_refused", "header_removed")
# header_removed: the document's latest header line was blanked by an erase for good (it named an erased document's number as a word).
# Never written again: a new line from the kept original would carry that number back into the record.
KIND_WORDS = ("no_headers", "header_unreadable")        # what the reader says when it refuses (never a header's words)
CUT_FLAGS = ("hops_cut", "thread_cut", "shrunk")

# What the preview's time estimate is made of (measured on 1,000 made-up emails: runs/009-timing-1000.txt). Seconds.
PER_FILE_SECONDS = 0.0003
BYTES_PER_SECOND = 400e6
PER_WRITE_SECONDS = 0.005                 # one commit per email: this is the disk's sync time, so it varies most between machines


def _phase(name: str, doc_id: str) -> None:
    """A place the tests can stop a run, to prove one email is all or none. Does nothing."""


class _Busy(Exception):
    pass


def _settings(batch_size, stop_after, after_seq, who=None):
    def whole(x, least):
        return isinstance(x, int) and not isinstance(x, bool) and x >= least
    if not whole(batch_size, 1):
        raise ValueError("batch_size must be a whole number, 1 or more")
    if stop_after is not None and not whole(stop_after, 1):
        raise ValueError("stop_after must be a whole number, 1 or more, or None")
    if not whole(after_seq, 0):
        raise ValueError("after_seq must be a whole number, 0 or more")


class _Snapshot:
    """The latest header line already written for each document: {doc id: (seq, fingerprint)}, and the last log number it covers."""

    def __init__(self, con):
        self.latest = {}
        self.blanked = set()                         # documents whose LATEST header line was blanked by an erase
        self.upto = 0
        for seq, obj, sha, gone in con.execute("SELECT seq, object_id, json_extract(detail_json, '$.sha256'), "
                                                "detail_json LIKE '{\"taken out\":%' FROM audit WHERE action = ? ORDER BY seq", (ACTION,)):
            if sha:                                  # a blanked line (erased) has no fingerprint: nothing to compare with
                self.latest[obj] = (seq, sha)
                self.blanked.discard(obj)
            elif gone:
                self.blanked.add(obj)
        row = con.execute("SELECT max(seq) FROM audit").fetchone()
        self.upto = row[0] or 0

    def catch_up(self, con, doc_id):
        """Lines another program added since the snapshot, for this one document (read from the log's end, so it is cheap)."""
        for seq, sha, gone in con.execute("SELECT seq, json_extract(detail_json, '$.sha256'), detail_json LIKE '{\"taken out\":%' FROM audit "
                                          "WHERE seq > ? AND action = ? AND object_id = ? ORDER BY seq", (self.upto, ACTION, doc_id)):
            if sha:
                self.latest[doc_id] = (seq, sha)
                self.blanked.discard(doc_id)
            elif gone:
                self.blanked.add(doc_id)


def _skip(seq, reason, doc_id=None):
    return {"kind": "skip", "seq": seq, "doc_id": doc_id, "reason": reason}


def _is_email_page(d, rel_page):
    orig = d.get("original") or ""
    return orig.lower().endswith(".eml") and any(m.get("file") == rel_page and m.get("from_file") == orig for m in d.get("made") or [])


def _read_original(con, root, d):
    """(bytes, None) of the original email, or (None, reason). The file is read once; its fingerprint is checked on those very bytes."""
    orig = d.get("original")
    if not isinstance(orig, str) or not orig:
        return None, "original_not_logged"
    path = _mail_file(con, root, orig)
    real = os.path.realpath(path)
    if not (real == root or real.startswith(root + os.sep)) or not os.path.isfile(real):
        return None, "file_missing"
    try:
        with open(real, "rb") as f:
            raw = f.read()
    except OSError:
        return None, "file_missing"
    if not d.get("sha256") or hashlib.sha256(raw).hexdigest() != d["sha256"]:
        return None, "file_changed"                  # never read a file that is not the one that arrived
    return raw, None


def _plan(con, *, snap, after_seq=0, batch_size=DEFAULT_BATCH, keep_addresses=True, source=SOURCE):
    """Every arrival, oldest first, as a stream of decisions: {'kind': 'none'|'skip'|'already'|'record', 'seq', 'doc_id', 'reason',
    'line', 'replaces', 'bytes'}. It reads and decides; it writes nothing. The preview and the run both walk it."""
    root = case_folder(con)
    carried = erase.carried_map(con)
    cursor = after_seq
    while True:
        rows = con.execute("SELECT seq, detail_json FROM audit WHERE action = 'arrive' AND seq > ? ORDER BY seq LIMIT ?",
                           (cursor, batch_size)).fetchall()
        if not rows:
            return
        hidden = hidden_ids(con)
        for seq, detail in rows:
            cursor = seq
            blanked = placeholder_of(detail) is not None
            try:
                d = carried.get(seq) if blanked else json.loads(detail)
            except ValueError:
                d = None
            if not isinstance(d, dict):
                continue                              # a blanked line that carried nothing: its documents are gone with it
            docs = [x for x in d.get("in_tray") or [] if isinstance(x, str)]
            if not docs:
                if d.get("copy_of") is not None:
                    yield _skip(seq, "copy")          # the same email again: its delivery trail is not kept (the owner's answer)
                else:
                    yield {"kind": "none", "seq": seq, "doc_id": None}
                continue
            for doc in docs:
                row = con.execute("SELECT file_path, status FROM documents WHERE doc_id = ?", (doc,)).fetchone()
                if row is None:
                    yield _skip(seq, "document_gone", doc)
                    continue
                if blanked:
                    yield _skip(seq, "original_not_logged", doc)
                    continue
                page = row["file_path"]
                rel = os.path.relpath(page, root).replace(os.sep, "/") if os.path.isabs(page) else page
                if not _is_email_page(d, rel):
                    yield _skip(seq, "not_email_page", doc)
                    continue
                if doc in hidden:
                    yield _skip(seq, "out_of_view", doc)
                    continue
                if row["status"] == "received":
                    yield _skip(seq, "in_tray", doc)
                    continue
                if doc in snap.blanked:                  # an erase blanked its header line: it is not written again (and the file is not read)
                    yield _skip(seq, "header_removed", doc)
                    continue
                raw, why = _read_original(con, root, d)
                if raw is None:
                    yield _skip(seq, why, doc)
                    continue
                try:
                    line = emailheaders.build_line(raw, source=source, keep_addresses=keep_addresses)
                except emailheaders.HeadersNotRecorded as e:
                    yield {**_skip(seq, "file_refused", doc), "refused_by": e.kind if e.kind in KIND_WORDS else "header_unreadable"}
                    continue
                except Exception:                     # noqa: BLE001  (its text could quote a header: only the class of failure is kept)
                    yield {**_skip(seq, "file_refused", doc), "refused_by": "header_unreadable"}
                    continue
                have = snap.latest.get(doc)
                if have and have[1] == line["sha256"]:
                    yield {"kind": "already", "seq": seq, "doc_id": doc, "bytes": len(raw), "line": line}
                else:
                    yield {"kind": "record", "seq": seq, "doc_id": doc, "line": line, "replaces": have is not None, "bytes": len(raw)}


# ------------------------------------------------------------------------------------------------------------- the driver
class _Tally:
    def __init__(self, mode, who=None):
        self.out = {"mode": mode, "arrivals_seen": 0, "documents_seen": 0, "emails_considered": 0, "already_have_line": 0, "replacing": 0,
                    "skipped": {r: 0 for r in REASONS}, "refused_by": {}, "failed": 0, "stopped": None, "done": False,
                    "next_after_seq": 0, "ids": {}, "ids_cut": False}
        if who is not None:
            self.out["who"] = who
        self.seen_seq = None

    def ids(self, key, doc_id):
        if doc_id is None:
            return
        lst = self.out["ids"].setdefault(key, [])
        if len(lst) < IDS_CAP:
            lst.append(doc_id)
        else:
            self.out["ids_cut"] = True

    def note(self, item):
        if item["seq"] != self.seen_seq:
            self.seen_seq = item["seq"]
            self.out["arrivals_seen"] += 1
        if item["doc_id"] is not None:
            self.out["documents_seen"] += 1


def _walk(con, mode, *, batch_size, stop_after, after_seq, keep_addresses, write=None, who=None, extras=None):
    """The one loop behind the preview and the run. `write(item)` is None for the preview; for the run it writes the email and
    returns 'written', 'already' or 'failed' (and raises _Busy when the record stays locked)."""
    _settings(batch_size, stop_after, after_seq)
    t = _Tally(mode, who)
    out = t.out
    snap = _Snapshot(con)
    done_key = "recorded" if mode == "run" else "would_record"
    out[done_key] = 0
    out["next_after_seq"] = after_seq
    in_a_row = 0
    stopped = None
    for item in _plan(con, snap=snap, after_seq=after_seq, batch_size=batch_size, keep_addresses=keep_addresses):
        t.note(item)
        kind = item["kind"]
        if kind == "none":
            out["next_after_seq"] = item["seq"]
            continue
        if kind == "skip":
            out["skipped"][item["reason"]] += 1
            t.ids(item["reason"], item["doc_id"])
            if item["reason"] not in ("copy", "not_email_page"):
                out["emails_considered"] += 1
            if item["reason"] == "file_refused":
                out["refused_by"][item["refused_by"]] = out["refused_by"].get(item["refused_by"], 0) + 1
            out["next_after_seq"] = item["seq"]
            continue
        out["emails_considered"] += 1
        if extras is not None:
            extras.note(item)
        if kind == "already":
            out["already_have_line"] += 1
            t.ids("already_have_line", item["doc_id"])
            out["next_after_seq"] = item["seq"]
            continue
        if write is None:
            outcome = "written"
        else:
            try:
                outcome = write(item, snap)
            except _Busy:
                stopped = "busy"
                break
        if outcome == "written":
            in_a_row = 0
            out[done_key] += 1
            out["replacing"] += 1 if item["replaces"] else 0
            t.ids(done_key, item["doc_id"])
            out["next_after_seq"] = item["seq"]
            if stop_after is not None and out[done_key] >= stop_after:
                stopped = "limit"
                break
        elif isinstance(outcome, tuple):        # the email changed state between the plan and the write (taken out of view, say)
            out["skipped"][outcome[1]] += 1
            t.ids(outcome[1], item["doc_id"])
            in_a_row = 0
            out["next_after_seq"] = item["seq"]
        elif outcome == "already":              # another program wrote the same line since the plan was made
            out["already_have_line"] += 1
            t.ids("already_have_line", item["doc_id"])
            in_a_row = 0
            out["next_after_seq"] = item["seq"]
        else:                                   # failed: this one email is left whole-untouched, the run goes on
            out["failed"] += 1
            t.ids("failed", item["doc_id"])
            in_a_row += 1
            if in_a_row >= MAX_FAILURES:
                stopped = "failures"
                break
    out["stopped"] = stopped
    out["done"] = stopped is None
    if stopped == "busy":
        out["message"] = LOCKED_SAID.format(n=LOCK_RETRIES)
    elif stopped == "failures":
        out["message"] = (f"Stopped: {MAX_FAILURES} emails in a row could not be written. Each was left exactly as it was. "
                          "Nothing was half done; running it again carries on.")
    return out


class _Extras:
    """What the preview says about the lines it would write: counts and sizes only, never a value."""

    def __init__(self):
        self.no_message_id = self.with_sender_checks = self.cut = self.bytes_to_add = self.bytes_read = self.files = self.records = 0
        self.keys = {}
        self.mine = []

    def note(self, item):
        line = item["line"]
        self.bytes_read += item["bytes"]
        self.files += 1
        k = line.get("message_id_key")
        if k:
            self.keys[k] = self.keys.get(k, 0) + 1
        if item["kind"] != "record":
            return
        self.records += 1
        self.no_message_id += 0 if line.get("message_id") else 1
        self.with_sender_checks += 1 if line.get("auth_n") else 0
        self.cut += 1 if set(line.get("flags") or ()) & set(CUT_FLAGS) else 0
        self.bytes_to_add += emailheaders.line_size(line)
        self.mine.append(k)

    def result(self):
        same = sum(1 for k in self.mine if k and self.keys.get(k, 0) > 1)
        seconds = self.files * PER_FILE_SECONDS + self.bytes_read / BYTES_PER_SECOND + self.records * PER_WRITE_SECONDS
        return {"no_message_id": self.no_message_id, "same_message_id_as_another": same, "with_sender_checks": self.with_sender_checks,
                "cut_by_a_cap": self.cut, "bytes_to_add": self.bytes_to_add, "bytes_read": self.bytes_read,
                "estimate_seconds": round(seconds, 3)}


def preview(con, *, batch_size=DEFAULT_BATCH, stop_after=None, after_seq=0, keep_addresses=True):
    """What `run` would do with the same settings, as counts and document ids only. Writes nothing: the connection is read-only for
    the length of the call (a stray write would raise) and is put back as it was."""
    _settings(batch_size, stop_after, after_seq)
    was = con.execute("PRAGMA query_only").fetchone()[0]
    con.execute("PRAGMA query_only = 1")
    try:
        extras = _Extras()
        out = _walk(con, "preview", batch_size=batch_size, stop_after=stop_after, after_seq=after_seq, keep_addresses=keep_addresses,
                    extras=extras)
        out["extras"] = extras.result()
        return out
    finally:
        con.execute(f"PRAGMA query_only = {int(was)}")


# ---------------------------------------------------------------------------------------------------------------- the run
def _who(who):
    if not (isinstance(who, str) and who.strip()) or len(who.strip()) > 80 or re.search(r"[\x00-\x1f\x7f]", who):
        raise ValueError("who must be a short name (1 to 80 characters, no control characters)")
    return who.strip()


def _begin(con):
    """Take the write lock, waiting out a record another program is writing to, a few times; then stop plainly."""
    for attempt in range(LOCK_RETRIES + 1):
        try:
            begin_write(con)
            return
        except sqlite3.OperationalError as e:
            if "lock" not in str(e).lower() and "busy" not in str(e).lower():
                raise
            if attempt == LOCK_RETRIES:
                raise _Busy() from None
            time.sleep(LOCK_WAIT)


def _still_ok(con, doc_id, line, snap):
    """Inside the email's own transaction: look again. None if the line should be written, else the reason it should not."""
    row = con.execute("SELECT status FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
    if row is None:
        return "document_gone"
    if con.execute("SELECT 1 FROM hidden_now WHERE item_id = ?", (doc_id,)).fetchone():
        return "out_of_view"
    if row["status"] == "received":
        return "in_tray"
    snap.catch_up(con, doc_id)
    if doc_id in snap.blanked:
        return "header_removed"
    have = snap.latest.get(doc_id)
    return "already" if have and have[1] == line["sha256"] else None


def _write_one(con, who, item, snap, index):
    """One email, one transaction: the line (and its search entry) go in together or not at all."""
    doc_id, line = item["doc_id"], item["line"]
    _begin(con)
    try:
        why = _still_ok(con, doc_id, line, snap)
        if why is not None:
            con.rollback()
            return "already" if why == "already" else ("skip", why)
        audit(con, who, ACTION, doc_id, line)
        _phase("after_audit", doc_id)
        if index is not None:
            index(con, doc_id, line)
        _phase("before_commit", doc_id)
        seq = con.execute("SELECT max(seq) FROM audit").fetchone()[0]
        con.commit()
    except Exception:                             # noqa: BLE001  (counted, never printed: its text could quote a header)
        con.rollback()
        return "failed"
    except BaseException:                         # a stop in the middle (Ctrl-C, a killed run): this one email is undone, the stop goes on
        con.rollback()
        raise
    snap.latest[doc_id] = (seq, line["sha256"])
    snap.upto = seq
    return "written"


def _summary(con, who, out, batch_size, stop_after):
    """One log line of counts only (no ids, no words), so erase has nothing in it to blank."""
    body = {k: out[k] for k in ("recorded", "replacing", "already_have_line", "failed", "stopped")}
    body.update(skipped=out["skipped"], batch_size=batch_size, stop_after=stop_after, emails_considered=out["emails_considered"])
    try:
        _begin(con)
        audit(con, who, SUMMARY_ACTION, None, body)
        con.commit()
    except Exception:                             # noqa: BLE001  (the emails are already whole; the summary is only a note)
        if con.in_transaction:
            con.rollback()


def run(con, *, who=DEFAULT_WHO, batch_size=DEFAULT_BATCH, stop_after=None, after_seq=0, keep_addresses=True, index=None):
    """Write the header line for every email in the record that has none (or whose latest line differs from what would be written
    now), reading each from the original email kept beside it. One transaction per email; a failure undoes that one email and the run
    goes on (three in a row stop it); running it again carries on and adds nothing for an email already done.

    who: the actor name every line (and the summary) is written under, so the run's work can be found later.
    batch_size: arrival lines read and planned at a time. stop_after: stop after this many emails written; after_seq: start after
    this arrival's log number (the `next_after_seq` of an earlier run) - never needed for correctness, a re-run skips what is done.
    index: optional function(con, doc_id, line), called inside the email's own transaction, that makes its search entry.
    Returns counts and document ids only."""
    who = _who(who)
    _settings(batch_size, stop_after, after_seq)

    def write(item, snap):
        return _write_one(con, who, item, snap, index)

    out = _walk(con, "run", batch_size=batch_size, stop_after=stop_after, after_seq=after_seq, keep_addresses=keep_addresses,
                write=write, who=who)
    if out["recorded"] or out["failed"]:
        _summary(con, who, out, batch_size, stop_after)
    return out
