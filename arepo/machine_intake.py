"""Intake by machine (R120): take in every document waiting in the tray with no AI and nobody looking at a page.

Andy's rule, 18 November 2026: "images ignored, screen shots on file, screen shot ocr's to text matched, text in the record not
images ... this has no set standards to comply to just what I NEED". So the record takes the TEXT of each document by machine;
the page pictures stay on file; the machine's text is matched against the page's own other reading; and no AI and no person
looks at each page. The look is written honestly as a machine's ('none' marks, nothing contested, and a note that says nobody
looked), and the comparison says it was made by machine only.

This module writes nothing into intake's tables itself. For each document it calls intake's own functions in their own order
(start; for each page render, look, extract, page_done; finish), so every rule and check intake has still runs. It copies the
safety of 'arrive-inbox': one run at a time (a lock file beside the record), a document that fails unexpectedly is rolled back,
remembered and not retried unless asked, three such failures stop the run, a locked record is not a document's fault, and a
stop (SIGTERM or Ctrl-C) finishes the page it is on, writes the report and lets go of the lock."""
from __future__ import annotations

import csv
import datetime
import email
import email.policy
import email.utils
import io
import json
import os
import re
import signal
import sqlite3
import threading
import time
from collections import Counter

from . import arrivals, intake
from .arrivals import _alive, _db_file
from .db import ArepoError, now
from .drafts import case_folder, confined
from .filing import TITLE_CHARS, _arrival, file_away, plain_title
from .hidden import hidden_ids

WHO = "intake-by-machine (no AI, R120)"      # the one name this step goes under, on every step it takes; its own part-way intakes are the ones started under it
NOTE = ("Taken in by machine with nobody looking at the picture, on Andy's rule of 18 November 2026 (text in the record, not images).")
LOW_MATCH = 80                  # a page whose two readings share fewer than this many words in every 100 is listed in the report
MAX_FAILURES = 3
LOCK_RETRIES = 3                # a record locked by another program: the same step is tried again this many times...
LOCK_WAIT = 5                   # ...this many seconds apart (a test sets this to 0)
PROGRESS_EVERY = 25
LOCKED_SAID = ("Stopped: another program is writing to the record (it was locked, and still was after {n} more tries). Nothing was lost and "
               "no document was marked as failed. Run it again when no Hillside chat is working.")
# Andy's blanket rule, 18 November 2026 ("images ignored ... text in the record not images"): a picture that came attached to an email and
# is waiting in the tray (the tray step made documents of them until that day) is NOT taken in. It is left in the tray, never started,
# and counted. A picture that arrived on its own is taken in like anything else. arrivals.PICTURES switched on takes them all.
PICTURE_LEFT = ("a picture attached to an email: not taken in (Andy's rule of 18 November 2026: images ignored, text in the record). "
                "It waits in the tray until it is taken out of view, or taken in by hand.")
COLUMNS = ["document id", "outcome", "pages", "lowest match", "filed as", "reason"]
SHARE = re.compile(r"share (\d+) of every 100 words\.$")
NO_WORDS = "By machine only: no words were found on the page by any of its readings, so there was nothing to compare."


class _Locked(Exception):
    """The record stayed locked by another program through every try."""


class _ReadingNotKept(ArepoError):
    """A page's reading came back after a stop was asked for, or from a program that failed or was killed: it is thrown away, never
    saved (a page saved with 'no words' because its reader was killed can't be read again). Raised before intake writes anything."""

    def __init__(self, why: str, stopped: bool):
        super().__init__(why)
        self.stopped = stopped


# -------------------------------------------------------------------------------------------------------------- the lock
def _take_lock(lock: str) -> str:
    """Make the lock file (never over another). Returns a note when it took over one whose run is no longer there."""
    note = ""
    for _ in range(2):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            try:
                with open(lock, encoding="utf-8") as f:
                    held = f.read().split()
                pid = int(held[0])
            except (OSError, ValueError, IndexError):
                pid = 0
            if pid and _alive(pid):
                raise ArepoError(f"Another 'arepo intake-by-machine' is already running (process {pid}, started {' '.join(held[1:]) or 'at a time not noted'}). "
                                 "Wait for it to finish, then run this again. Nothing was done.") from None
            note = f"A lock left by a run that is no longer there (process {pid or 'unknown'}) was taken over."
            try:
                os.remove(lock)
            except FileNotFoundError:
                pass
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(f"{os.getpid()} {now()}\n")
        return note
    raise ArepoError("Couldn't take the lock for a run (another run is starting at the same moment). Try again. Nothing was done.")


def _failed_before(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return {r["doc_id"]: r["sha256"] for r in json.load(f)}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


# ------------------------------------------------------------------------------------------------- what is waiting, whose
def _doc_number(doc_id: str) -> int:
    m = re.search(r"\d+", doc_id or "")
    return int(m.group()) if m else 0


def _is_mine(con, doc_id: str, who: str) -> bool:
    """An open intake is this step's own only if it was started under this very who AND every picture and every look in it was
    made under it too. One that a person or an AI started, or has put a hand to since, is never this step's to finish."""
    it = intake._intake(con, doc_id)
    if not it or it["status"] != "open" or (it["started_by"] or "") != who:
        return False
    other_looks = con.execute("SELECT count(*) FROM page_reviews WHERE intake_doc = ? AND reviewer != ?", (doc_id, who)).fetchone()[0]
    other_pics = con.execute("SELECT count(*) FROM renders r JOIN pages p USING(page_id) WHERE p.doc_id = ? AND r.made_by != ?", (doc_id, who)).fetchone()[0]
    return not (other_looks or other_pics)


def _in_the_inbox(con, doc) -> bool:
    held = doc["held_at"] or doc["file_path"] or ""
    if not held or " → " in held:
        return False
    path = held if os.path.isabs(held) else os.path.join(case_folder(con), held)
    top = os.path.realpath(os.path.join(case_folder(con), intake.INBOX))
    return os.path.realpath(os.path.dirname(path)).startswith(top)


def _waiting_documents(con, who: str) -> dict:
    """What this run has to do, each list oldest document id first: 'own_open' (this step's own part-way intakes: done before anything new),
    'own_unfiled' (its own complete documents still in the Inbox), 'waiting' (new documents in the tray), 'left_alone' (intakes someone
    else started). 'mine' is its own part-way ones and then the new ones."""
    waiting = sorted((w["doc_id"] for w in intake.tray(con)["waiting"]), key=_doc_number)      # the tray never lists what is out of view
    own_open, theirs, unfiled, out = [], [], [], []
    gone = hidden_ids(con)          # R101: what Andy took out of view is never started, carried on or filed by this step
    for (doc_id,) in con.execute("SELECT doc_id FROM intakes WHERE status = 'open'").fetchall():
        if doc_id in gone:
            if _is_mine(con, doc_id, who):
                out.append(doc_id)
            continue
        (own_open if _is_mine(con, doc_id, who) else theirs).append(doc_id)
    for (doc_id,) in con.execute("SELECT doc_id FROM intakes WHERE status = 'complete' AND started_by = ?", (who,)).fetchall():
        if doc_id in gone:                              # intake's own reader refuses a hidden document, so it is read directly
            d = con.execute("SELECT * FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
            if d is not None and _in_the_inbox(con, d):
                out.append(doc_id)
        elif _in_the_inbox(con, intake._doc(con, doc_id)):
            unfiled.append(doc_id)
    own_open, theirs, unfiled = (sorted(x, key=_doc_number) for x in (own_open, theirs, unfiled))
    return {"own_open": own_open, "own_unfiled": unfiled, "waiting": waiting, "left_alone": theirs, "mine": own_open + waiting,
            "out_of_view": len(out)}


def _attached_picture(con, root: str, doc_id: str) -> bool:
    """Is this waiting document a picture file that came as an email's attachment?"""
    name = intake._doc(con, doc_id)["file_name"] or ""
    return os.path.splitext(name)[1].lower() in arrivals.IMAGE_EXT and _plan(con, root, doc_id)["role"] == "attachment"


# ------------------------------------------------------------------------------------- the title, kind and day it is filed under
def _plain(text):
    try:
        return plain_title(text)
    except ArepoError:
        return None


def _fit_title(subject, attachment, fallback=None) -> str:
    """The title a document is filed under: the email's subject (or, if nothing usable is left of it, the fallback), then ' - ' and the
    attachment's own name if it is an attachment; at most the filing's 80 characters, the subject giving way first."""
    s = _plain(subject) or _plain(fallback)
    a = _plain(attachment) if attachment else None
    if a is None:
        return s or "document"
    if s is None:
        return a
    a = a if len(a) <= 40 else (_plain(a[:40]) or a[:40])
    room = TITLE_CHARS - 3 - len(a)
    if len(s) > room:
        cut = s[:room]
        cut = cut.rsplit(" ", 1)[0] if " " in cut[room // 2:] else cut
        s = _plain(cut) or cut.strip()
    return f"{s} - {a}"


def _day_of(header):
    """The day an email's own Date header names (as written in the header, whatever its time zone), YYYY-MM-DD; None if it has none."""
    if not header:
        return None
    try:
        return email.utils.parsedate_to_datetime(str(header)).date().isoformat()
    except (TypeError, ValueError, IndexError, OverflowError):
        return None


def _read_mail(path: str):
    """(subject, day) from an email file; (None, None) if it can't be read."""
    try:
        with open(path, "rb") as f:
            msg = email.message_from_bytes(f.read(), policy=email.policy.default)
        return re.sub(r"\s+", " ", str(msg.get("Subject") or "")).strip() or None, _day_of(msg.get("Date"))
    except Exception:
        return None, None


def _mail_file(con, root: str, orig: str) -> str:
    """Where an email's own file is now. Filing the email's page takes the .eml with it into Filed/, so for the email's attachments (taken in
    after it) the file is found where the log says the filing put it."""
    here = os.path.join(root, *orig.split("/"))
    if os.path.isfile(here):
        return here
    for (detail,) in con.execute("SELECT detail_json FROM audit WHERE action = 'file-away' AND detail_json LIKE ?", (f"%{os.path.basename(orig)}%",)):
        for c in json.loads(detail).get("companions") or []:
            there = os.path.join(root, *(c.get("to") or "x").split("/"))
            if c.get("from") == orig and os.path.isfile(there):
                return there
    return here


def _plan(con, root: str, doc_id: str) -> dict:
    """What a document is, and so how it is filed: {'role': 'email page' | 'attachment' | 'other', 'kind', 'title', 'date'}.
    Found from the log entry of the arrival that put it in the tray."""
    d = intake._doc(con, doc_id)
    stem = os.path.splitext(d["file_name"])[0]
    a = _arrival(con, doc_id) or {}
    orig = a.get("original") or ""
    if orig.lower().endswith(".eml"):
        mine = os.path.relpath(d["file_path"], root).replace(os.sep, "/") if d["file_path"] and os.path.isabs(d["file_path"]) else d["file_path"]
        subject, day = _read_mail(_mail_file(con, root, orig))
        mail_stem = os.path.splitext(os.path.basename(orig))[0]
        if any(m.get("file") == mine and m.get("from_file") == orig for m in a.get("made") or []):
            return {"role": "email page", "kind": "letters", "title": _fit_title(subject, None, mail_stem or stem), "date": day}
        prefix = mail_stem[:60] + " attachment "
        own = stem[len(prefix):] if stem.startswith(prefix) and len(stem) > len(prefix) else stem
        return {"role": "attachment", "kind": "letters", "title": _fit_title(subject, own, mail_stem or stem), "date": day}
    return {"role": "other", "kind": "other", "title": _fit_title(stem, None, doc_id), "date": None}


# ------------------------------------------------------------------------------------------------ the readings, and the match
def _share(a: str, b: str):
    """The share of words two readings have in common, in every 100 (case folded; a word counts as many times as both have it,
    out of the longer reading's words). None if neither has any words."""
    wa, wb = [w.lower() for w in intake._words(a)], [w.lower() for w in intake._words(b)]
    if not wa and not wb:
        return None
    return 100 * sum((Counter(wa) & Counter(wb)).values()) // max(len(wa), len(wb))


class _Spy:
    """Stands in for the subprocess module, inside intake only and only while one page is read. Every program intake runs for the
    reading (pdftotext, Tesseract) is checked the moment it comes back: if a stop has been asked for, or the program exited with an
    error or was ended by a signal, nothing it returned is kept. (intake._run itself is untouched: the AI's own page-by-page intake
    goes on reading exit statuses exactly as before.)"""

    def __init__(self, real, stop):
        self._real, self._stop = real, stop

    def __getattr__(self, name):
        return getattr(self._real, name)

    def run(self, args, *a, **k):
        done = self._real.run(args, *a, **k)
        program = os.path.basename(str(args[0])) if args else "a reading program"
        if done.returncode < 0:
            try:
                what = f"was ended by a signal ({signal.Signals(-done.returncode).name})"
            except ValueError:
                what = f"was ended by signal {-done.returncode}"
            raise _ReadingNotKept(f"{program} {what} before it finished its reading, so the reading was thrown away, not saved", bool(self._stop))
        if done.returncode != 0:
            raise _ReadingNotKept(f"{program} stopped with an error (exit code {done.returncode}) instead of finishing its reading, so the reading "
                                  "was thrown away, not saved", bool(self._stop))
        if self._stop:
            raise _ReadingNotKept(f"a stop ({self._stop[0]}) was asked for while {program} was reading, so the reading was thrown away, not saved", True)
        return done


class _Readings:
    """Notes the readings intake's own extract makes (the page's text layer, and Tesseract in each mode) as it makes them, so the
    match is made from the very words that were banked and nothing is read twice. While it is open, a reading that comes back after
    a stop was asked for, or from a program that failed or was killed, raises _ReadingNotKept before anything is saved."""

    def __init__(self, stop=None):
        self.stop = stop if stop is not None else []

    def __enter__(self):
        self.layout, self.ocr = None, []
        self._run, self._ocr, self._subprocess = intake._run, intake._ocr, intake.subprocess

        def run(args, *a, **k):
            out = self._run(args, *a, **k)
            if args and args[0] == "pdftotext" and self.layout is None:
                self.layout = out
            return out

        def ocr(path, psm):
            out = self._ocr(path, psm)
            self.ocr.append(out)
            return out
        intake._run, intake._ocr, intake.subprocess = run, ocr, _Spy(self._subprocess, self.stop)
        return self

    def __exit__(self, *exc):
        intake._run, intake._ocr, intake.subprocess = self._run, self._ocr, self._subprocess


def _compare(layout, ocr: list):
    """(share, the one plain sentence for page_done's comparison). A page with a text layer: its text against the OCR of its picture.
    A page without one: the two OCR modes against each other."""
    if layout is not None and intake._words(layout):
        best = max(ocr[:2] or [""], key=lambda t: len(intake._words(t)))
        n = _share(layout, best)
        return n, f"By machine only: the OCR of the page picture and the page's own text share {n} of every 100 words."
    if len(ocr) >= 2:
        n = _share(ocr[0], ocr[1])
        if n is not None:
            return n, f"By machine only: the two OCR readings of the page picture (two reading modes) share {n} of every 100 words."
    return None, NO_WORDS


def _page_type(con, doc, it, page_num: int, role: str) -> str:
    """From the kind of file alone, never from reading the text: the PDF Arepo made from an email is 'native_text' (it always has a
    text layer); a picture file is 'image_only'; any other PDF is 'native_text' if the page lists fonts (pdffonts: that is what a text
    layer is drawn with), else 'scan'."""
    if role == "email page":
        return "native_text"
    if it["container"] != "pdf":
        return "image_only"
    out = intake._run(["pdffonts", "-f", str(page_num), "-l", str(page_num), intake.source_path(con, doc)])
    return "native_text" if len([l for l in out.splitlines() if l.strip()]) > 2 else "scan"


def _read_again(con, doc, it, page_id: str, page_num: int, stop=None):
    """The readings of a page an earlier run read but did not finish (they were not kept apart), made again from the page itself.
    A reading cut short (a stop, a failed or killed program) raises _ReadingNotKept: the comparison is never made from it."""
    with _Readings(stop):
        layout = None
        if it["container"] == "pdf":
            layout = intake._run(["pdftotext", "-layout", "-f", str(page_num), "-l", str(page_num), intake.source_path(con, doc), "-"])
        pic = intake._on_disk(con, intake._renders(con, page_id)[-1]["file_path"])
        return layout, [intake._ocr(pic, m) for m in ("6", "4")]


def _match_of(con, doc_id: str):
    """(the lowest match over a document's pages, how many of its pages are under 80), from what page_done wrote."""
    shares = []
    for (note,) in con.execute("SELECT disagreement_note FROM page_reviews WHERE intake_doc = ? AND disagreement_note IS NOT NULL", (doc_id,)):
        m = SHARE.search(note or "")
        shares.append(int(m.group(1)) if m else 0)
    return (min(shares) if shares else None), sum(1 for s in shares if s < LOW_MATCH)


# ----------------------------------------------------------------------------------------------------------- one document
def _take_in(con, doc_id: str, who: str, step, stop: list, root: str) -> dict:
    """Take one document in with intake's own functions. Returns {'done': bool, 'pages': pages done now, 'filed': dict|None, 'why': ...}.
    A document that is not finished is left part-way, with the reason."""
    out = {"done": False, "pages": 0, "filed": None, "not_filed": None, "why": ""}
    if intake._intake(con, doc_id) is None:
        step(intake.start, con, doc_id, who=who)
    doc, it = intake._doc(con, doc_id), intake._intake(con, doc_id)
    plan = _plan(con, root, doc_id)
    for pg in intake.status(con, doc_id)["pages"]:
        stamp, num, state = pg["stamp"], pg["page"], pg["step"]
        if state == "done":
            continue
        if state == "mark to read":
            out["why"] = f"page {num} has a contested mark to read, which this step never sets; left for a person"
            return out
        page_id = con.execute("SELECT page_id FROM pages WHERE stamp = ?", (stamp,)).fetchone()[0]
        if state in ("not rendered", "rendered, not looked at"):
            try:
                step(intake.render, con, stamp, who=who)
            except ArepoError as e:
                if "won't render" in str(e):
                    out["why"] = (f"page {num} will not render (the page_will_not_render flag can only go on a page that has been looked at, "
                                  "so intake can't record it; left part-way for a person)")
                    return out
                raise
            step(intake.look, con, stamp, who=who, page_type=step(_page_type, con, doc, it, num, plan["role"]), marks=["none"], contested=False, note=NOTE)
            state = "looked at, machine text not read"
        if state == "looked at, machine text not read":
            def read():
                with _Readings(stop) as rd:
                    intake.extract(con, stamp, who=who)
                return rd.layout, rd.ocr
            try:
                layout, ocr = step(read)
            except _ReadingNotKept as e:            # raised before extract wrote anything: the page stays 'looked at, machine text not read'
                raise _ReadingNotKept(f"page {num}: {e}", e.stopped) from None
        else:                                       # read, not finished: an earlier run stopped here
            try:
                layout, ocr = step(_read_again, con, doc, it, page_id, num, stop)
            except _ReadingNotKept as e:
                raise _ReadingNotKept(f"page {num}: {e}", e.stopped) from None
        step(intake.page_done, con, stamp, who=who, disagreement=_compare(layout, ocr)[1], flags=[])
        out["pages"] += 1
        left = [x for x in intake.status(con, doc_id)["pages"] if x["step"] != "done"]
        if stop and left:
            out["why"] = f"stopped ({stop[0]}) after page {num}; the rest of its pages wait for the next run"
            return out
    fin = step(intake.finish, con, doc_id, who=who, kind=plan["kind"], title=plan["title"], date=plan["date"])
    out.update(done=True, filed=fin.get("filed"), not_filed=fin.get("not_filed"))
    return out


# -------------------------------------------------------------------------------------------------------------- the run
def machine_intake(con, *, who: str = WHO, limit: int = None, dry_run: bool = False, report: bool = True, progress=None, retry: bool = False) -> dict:
    """Take in, with no AI and nobody looking, every document waiting in the tray (oldest id first) and any intake an earlier run of this
    same step left part-way. An intake that a person or an AI started is never touched: it is left and counted. Each document is taken
    in with intake's own functions (start; render, look, extract and page_done for each page; finish), filed out of the Inbox in the same
    step. One run at a time; a document that fails unexpectedly is rolled back, remembered beside the record and not retried unless
    retry=True; three such failures stop the run; a locked record stops it cleanly with nothing marked failed; a stop (SIGTERM, Ctrl-C)
    finishes the page it is on. The counts hold no names; the detail, one row a document, is a new csv in Outputs/ (not in a dry run,
    which writes nothing at all). The look says plainly it was taken in by machine; the comparison says it was made by machine only."""
    who = (who or "").strip()
    if not who:
        raise ArepoError("Say who is taking it in: the name this step goes under (it is written on every step in the log).")
    root, dbf = case_folder(con), _db_file(con)
    lock, memory = dbf + ".intake-by-machine.lock", dbf + ".intake-by-machine-failed.json"
    stamp = datetime.datetime.now()
    note = "" if dry_run else _take_lock(lock)
    stop, old = [], {}                                           # a stop sets stop: the run finishes the page it is on, then stops
    if not dry_run and threading.current_thread() is threading.main_thread():
        for sig, said in ((signal.SIGTERM, "SIGTERM"), (signal.SIGINT, "Ctrl-C")):
            old[sig] = signal.signal(sig, lambda *_, said=said: stop.append(said))
    path = None
    try:
        found = _waiting_documents(con, who)
        pictures = [] if arrivals.PICTURES else [d for d in found["waiting"] if _attached_picture(con, root, d)]
        if pictures:
            found["waiting"] = [d for d in found["waiting"] if d not in pictures]
            found["mine"] = found["own_open"] + found["waiting"]
        todo, theirs = found["mine"], found["left_alone"]
        counts = {"documents_looked_at": len(todo), "complete_but_still_in_inbox_found": len(found["own_unfiled"]), "filed_late": 0, "taken_in": 0, "pages": 0, "filed": 0, "not_filed": 0, "low_match_pages": 0, "left_part_way": 0,
                  "left_alone_started_by_someone_else": len(theirs), "pictures_left_in_tray": len(pictures), "out_of_view_left_alone": found["out_of_view"], "refused": 0, "failed": 0, "failed_before": 0, "not_tried": 0,
                  "stopped_early": False, "database_locked": False}
        rows, remembered = {}, _failed_before(memory)
        remember, unexpected, tried = dict(remembered), 0, 0

        def row(doc_id, outcome, pages="", lowest="", filed_as="", reason=""):
            rows[doc_id] = {"document id": doc_id, "outcome": outcome, "pages": pages, "lowest match": lowest, "filed as": filed_as, "reason": reason}

        def pages_of(doc_id):
            it = intake._intake(con, doc_id)
            return it["pages"] if it else ""

        for doc_id in theirs:
            row(doc_id, "left alone", pages_of(doc_id), reason="its intake was started by someone else (a person or an AI); this step never touches it")
        for doc_id in pictures:
            row(doc_id, "left in the tray", reason=PICTURE_LEFT)
        if dry_run:
            counts.update({"would_be_emails_own_pages": 0, "would_be_attachments": 0, "would_be_other": 0, "would_finish_part_way": len(found["own_open"]),
                           "would_file_complete_but_in_inbox": len(found["own_unfiled"])})
            for doc_id in todo:
                sha_now = (con.execute("SELECT sha256 FROM documents WHERE doc_id = ?", (doc_id,)).fetchone() or [""])[0] or ""
                if not retry and remembered.get(doc_id) == sha_now:      # a real run would not try it either
                    counts["failed_before"] += 1
                    row(doc_id, "failed before", pages_of(doc_id), reason="failed on an earlier run and hasn't changed; not tried again (use --retry to try it)")
                    continue
                role = _plan(con, root, doc_id)["role"]
                counts[{"email page": "would_be_emails_own_pages", "attachment": "would_be_attachments", "other": "would_be_other"}[role]] += 1
                row(doc_id, "would take in", pages_of(doc_id), reason=role)
        else:
            counts["documents_complete_before"] = con.execute("SELECT count(*) FROM documents WHERE status = 'in record'").fetchone()[0]

            def step(fn, *a, **k):
                for n in range(LOCK_RETRIES + 1):
                    try:
                        return fn(*a, **k)
                    except sqlite3.OperationalError as e:
                        if not any(w in str(e).lower() for w in ("locked", "busy")):
                            raise
                        if con.in_transaction:                       # not this document's fault: undo, wait, try this same step again
                            con.rollback()
                        if n == LOCK_RETRIES:
                            raise _Locked() from None
                        time.sleep(LOCK_WAIT)

            def not_tried(doc_id, why=None):
                counts["not_tried"] += 1
                row(doc_id, "not tried", pages_of(doc_id), reason=why or ("the run was stopped before this one" if counts["stopped_early"] else
                                                                            "over the limit; run it again for the rest"))

            def sha(doc_id):
                return con.execute("SELECT sha256 FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()[0] or ""

            def process(doc_id):
                nonlocal tried, unexpected
                if stop:
                    counts["stopped_early"] = True
                if counts["stopped_early"] or (limit is not None and tried >= limit):
                    not_tried(doc_id)
                elif not retry and remembered.get(doc_id) == sha(doc_id):
                    counts["failed_before"] += 1
                    row(doc_id, "failed before", pages_of(doc_id), reason="failed on an earlier run and hasn't changed; not tried again (use --retry to try it)")
                else:
                    tried += 1
                    res = None
                    try:
                        res = _take_in(con, doc_id, who, step, stop, root)
                    except _Locked:
                        counts["stopped_early"] = counts["database_locked"] = True
                        tried -= 1
                        why = "the record was locked by another program; run it again later"
                        if intake._intake(con, doc_id) is not None:
                            counts["left_part_way"] += 1
                            row(doc_id, "left part-way", pages_of(doc_id), reason=why)
                        else:
                            not_tried(doc_id, why)
                    except KeyboardInterrupt:
                        if con.in_transaction:
                            con.rollback()
                        stop.append("Ctrl-C")
                        counts["stopped_early"] = True
                        tried -= 1
                        if intake._intake(con, doc_id) is not None:
                            counts["left_part_way"] += 1
                            row(doc_id, "left part-way", pages_of(doc_id), reason="stopped (Ctrl-C); it carries on from where it stopped on the next run")
                        else:
                            not_tried(doc_id)
                    except _ReadingNotKept as e:                      # nothing was saved: the page waits as it was; not a failure, not remembered
                        if con.in_transaction:
                            con.rollback()
                        if e.stopped or stop:
                            counts["stopped_early"] = True
                        counts["left_part_way"] += 1
                        row(doc_id, "left part-way", pages_of(doc_id), reason=(f"{e}; it carries on from that page on the next run")[:300])
                    except ArepoError as e:                           # intake's own refusal, in plain words: not a failure of the step
                        if con.in_transaction:
                            con.rollback()
                        if intake._intake(con, doc_id) is None:
                            counts["refused"] += 1
                            row(doc_id, "refused", reason=str(e)[:300])
                        else:
                            counts["left_part_way"] += 1
                            row(doc_id, "left part-way", pages_of(doc_id), reason=str(e)[:300])
                    except Exception as e:                            # not something Arepo expected: undo, remember, carry on
                        if con.in_transaction:
                            con.rollback()
                        counts["failed"] += 1
                        unexpected += 1
                        remember[doc_id] = sha(doc_id)
                        counts["left_part_way"] += intake._intake(con, doc_id) is not None
                        row(doc_id, "failed", pages_of(doc_id), reason=f"{type(e).__name__}: {e}"[:300])
                        if unexpected >= MAX_FAILURES:
                            counts["stopped_early"] = True
                    if res is not None:
                        counts["pages"] += res["pages"]
                        if not res["done"]:
                            counts["left_part_way"] += 1
                            counts["stopped_early"] = counts["stopped_early"] or bool(stop)
                            row(doc_id, "left part-way", pages_of(doc_id), reason=res["why"])
                        else:
                            remember.pop(doc_id, None)
                            lowest, low = _match_of(con, doc_id)
                            counts["taken_in"] += 1
                            counts["low_match_pages"] += low
                            filed = res["filed"]
                            counts["filed" if filed else "not_filed"] += 1
                            outcome = "taken in" + (", low match" if low else "") + ("" if filed else ", not filed")
                            reason = ((f"low match: {low} {'page' if low == 1 else 'pages'} under {LOW_MATCH} in 100, for a person to look at later; " if low else "")
                                      + ("" if filed else (res["not_filed"] or "not filed")))
                            row(doc_id, outcome, pages_of(doc_id), "" if lowest is None else lowest,
                                filed["to"] if filed else "", reason.rstrip("; "))

            done_n = 0

            def tick():
                nonlocal done_n
                done_n += 1
                if progress and (done_n % PROGRESS_EVERY == 0 or done_n == len(todo)):
                    progress(f"{done_n} of {len(todo)} documents done; {counts['taken_in']} taken in ({counts['pages']} pages), {counts['filed']} filed, "
                             f"{counts['low_match_pages']} pages with a low match, {counts['left_part_way']} left part-way, {counts['failed']} failed, "
                             f"{counts['not_tried']} not tried.")

            def file_late():
                """Its own documents an earlier run finished (or this run's pick-up of them) that are still in the Inbox: file them now."""
                for doc_id in found["own_unfiled"]:
                    if stop or counts["stopped_early"]:
                        if stop:
                            counts["stopped_early"] = True
                        not_tried(doc_id, "complete but still in the Inbox; the run was stopped before it was filed")
                        continue
                    plan = _plan(con, root, doc_id)
                    lowest, low = _match_of(con, doc_id)
                    try:
                        try:
                            fin = step(file_away, con, doc_id, kind=plan["kind"], title=plan["title"], date=plan["date"], who=who)
                        except ArepoError as e:
                            if plan["date"] and "date" in str(e).lower() and "YYYY-MM-DD" in str(e):      # a day filing won't take: file with no date
                                fin = step(file_away, con, doc_id, kind=plan["kind"], title=plan["title"], date=None, who=who)
                            else:
                                raise
                        counts["filed"] += 1
                        counts["filed_late"] += 1
                        row(doc_id, "filed (taken in by an earlier run)", pages_of(doc_id), "" if lowest is None else lowest, fin["to"],
                            f"complete in the record but still in the Inbox; {low} pages under {LOW_MATCH} in 100" if low else
                            "complete in the record but still in the Inbox")
                    except _Locked:
                        counts["stopped_early"] = counts["database_locked"] = True
                        not_tried(doc_id, "the record was locked by another program; run it again later")
                    except Exception as e:                      # a filing that still fails is not a failure of the document
                        if con.in_transaction:
                            con.rollback()
                        counts["not_filed"] += 1
                        row(doc_id, "complete, not filed", pages_of(doc_id), "" if lowest is None else lowest,
                            reason=(str(e) if isinstance(e, ArepoError) else f"Filing it failed ({type(e).__name__}: {e}).")[:300])

            for doc_id in found["own_open"]:                    # its own part-way intakes first, before anything new
                process(doc_id)
                tick()
            file_late()
            for doc_id in found["waiting"]:
                process(doc_id)
                tick()
            if remember != remembered:
                with open(memory, "w", encoding="utf-8") as f:
                    json.dump([{"doc_id": k, "sha256": v} for k, v in sorted(remember.items(), key=lambda kv: _doc_number(kv[0]))], f, indent=1)
            counts["documents_complete_after"] = con.execute("SELECT count(*) FROM documents WHERE status = 'in record'").fetchone()[0]
            if note:
                rows["(this run)"] = {"document id": "(this run)", "outcome": "note", "pages": "", "lowest match": "", "filed as": "", "reason": note}
            if report and rows:
                out = os.path.join(root, "Outputs")
                confined(con, os.path.join(out, "x"))
                os.makedirs(out, exist_ok=True)
                buf = io.StringIO()
                w = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
                w.writeheader()
                w.writerows(sorted(rows.values(), key=lambda r: (r["document id"] == "(this run)", _doc_number(r["document id"]))))
                path = os.path.relpath(intake._new_file(os.path.join(out, f"intake-by-machine {stamp.strftime('%Y-%m-%d %H%M')}.csv"),
                                                        buf.getvalue().encode("utf-8"), con), root).replace(os.sep, "/")
    finally:
        for sig, handler in old.items():
            signal.signal(sig, handler)
        if not dry_run:
            try:
                os.remove(lock)
            except FileNotFoundError:
                pass
    c = counts
    alone = (f"{c['left_alone_started_by_someone_else']} left alone because a person or an AI started them"
             if c["left_alone_started_by_someone_else"] else "")
    n = c["pictures_left_in_tray"]
    pics = f" {n} picture{'' if n == 1 else 's'} attached to an email left in the tray, not taken in." if n else ""
    if c["out_of_view_left_alone"]:
        pics += f" {c['out_of_view_left_alone']} out of view, left alone."
    if dry_run:
        msg = (f"Dry run, nothing changed: {c['documents_looked_at']} documents would be taken in ({c['would_be_emails_own_pages']} emails' own pages, "
               f"{c['would_be_attachments']} attachments, {c['would_be_other']} others; {c['would_finish_part_way']} already part-way from an earlier run of "
               f"this step); {c['left_alone_started_by_someone_else']} would be left alone because a person or an AI started them.{pics}")
    elif c["documents_looked_at"] == 0:
        msg = "Nothing was waiting in the tray for this step, so nothing was done." + (f" {alone[0].upper() + alone[1:]}." if alone else "") + pics
    else:
        msg = (f"Looked at {c['documents_looked_at']} documents. {c['taken_in']} taken in ({c['pages']} pages), {c['filed']} filed out of the Inbox, "
               f"{c['not_filed']} taken in but not filed, {c['low_match_pages']} pages with a low match (under {LOW_MATCH} in 100) listed for a person "
               f"to look at later, {c['left_part_way']} left part-way, {c['refused']} refused, {c['failed']} failed, {c['failed_before']} failed before "
               f"and not retried, {c['not_tried']} not tried" + (f", {alone}" if alone else "") + "."
               + pics + (" Stopped early." if c["stopped_early"] else "")
               + (" " + LOCKED_SAID.format(n=LOCK_RETRIES) if c["database_locked"] else "") + (f" {note}" if note else ""))
    named = {d: con.execute("SELECT file_name, sha256 FROM documents WHERE doc_id = ?", (d,)).fetchone() for d in rows if d != "(this run)"}
    detail = [{"document_id": d, "file": (named[d][0] if named[d] else "") or "", "sha256": (named[d][1] if named[d] else "") or "",
               "outcome": r["outcome"], "reason": r["reason"]} for d, r in sorted(rows.items(), key=lambda kv: _doc_number(kv[0])) if d != "(this run)"]
    return {"counts": c, "report": path, "stopped_early": c["stopped_early"], "dry_run": dry_run, "message": msg, "note": note, "rows": detail}
