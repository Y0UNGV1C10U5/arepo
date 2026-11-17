"""R116: which emails waiting in the Inbox may already be in the record in another form.

The record already holds documents taken in under an older system, where an email went in as a printout or an export, not as
an .eml file. A fingerprint or a Message-ID can't tell that such a document and an .eml now waiting are the same email, and a
document can't be taken out once it is in. So this looks for a likely repeat BEFORE the bulk intake, and the owner settles it.

No AI, and it only reads: nothing is written to the database, and the only file it makes is its one new report. For each .eml
that inbox_left calls 'not in the record' (loose at the top of the Inbox; with folders=True also those inside folders there;
never a delivery folder) it takes the sender's address, the subject (without any leading Re:/Fwd:, spaces collapsed, case
folded) and the day of its Date header, and looks for them in what the record holds, read once into memory:

  documents.file_name and documents.source_location;
  bank rows of kind 'ocr_page' (one page's machine-read text) and 'ocr_file' (the text is kept on its pages, so an 'ocr_file' row
  adds only its label), put with the document they belong to (through pages.bank_id, the parent file's label, or the
  'intake of <doc id>' note);
  correspondence: date_text, parties and content. A row there isn't a document, so it is named by its own id ('C12').

'strong': the subject AND one of the day's written forms (the email's day, the day before or the day after) are both found for the
same document. 'weak': the subject is found, with no such day. 'none': nothing. A subject under 8 characters can't be matched
on its own: 'none', counted as subject_too_short. An .eml that can't be read is 'unreadable' and the run goes on.
The sender is taken but not used to grade: it is not in the old printouts reliably, and a thread shares its senders.
"""
from __future__ import annotations

import csv
import datetime as dt
import email
import email.policy
import email.utils
import io
import json
import os
import re

from .arrivals import MAIL_EXT, _new_file
from .drafts import case_folder, confined
from .filing import inbox_left
from .hidden import not_hidden

MIN_SUBJECT = 8
MAX_CANDIDATES = 10
COLUMNS = ["file", "grade", "candidate documents"]
_PREFIX = re.compile(r"^(?:\s*(?:re|fwd?)\s*:)+\s*", re.I)
_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]


def _squash(text) -> str:
    """Spaces collapsed to one and case folded, so a printout's line breaks and capitals don't matter."""
    return " ".join(str(text or "").split()).casefold()


def _clean_subject(subject) -> str:
    s = str(subject or "")
    return _squash(_PREFIX.sub("", " ".join(s.split())))


def day_forms(day: dt.date) -> set:
    """Every written form of the day and of the day before and after it (the zones can shift it), already squashed."""
    out = set()
    for d in (day - dt.timedelta(days=1), day, day + dt.timedelta(days=1)):
        full, abbr = _MONTHS[d.month - 1], _MONTHS[d.month - 1][:3]
        for dd in {f"{d.day:02d}", str(d.day)}:
            for mm in {f"{d.month:02d}", str(d.month)}:
                out |= {f"{d.year}-{mm}-{dd}", f"{dd}/{mm}/{d.year}", f"{mm}/{dd}/{d.year}", f"{dd}.{mm}.{d.year}"}
            out |= {f"{dd} {full} {d.year}", f"{full} {dd}, {d.year}", f"{dd} {abbr} {d.year}", f"{abbr} {dd}, {d.year}"}
    return out


def _day_regex(day: dt.date):
    """One pattern for all the forms; a form counts only when digits don't run on either side of it ('12026-11-100' is no day)."""
    forms = sorted(day_forms(day), key=len, reverse=True)
    return re.compile(r"(?<!\d)(?:" + "|".join(re.escape(f) for f in forms) + r")(?!\d)")


def _read_email(path: str):
    """(sender, cleaned subject, day or None), or None when the file can't be read as an email."""
    try:
        with open(path, "rb") as f:
            msg = email.message_from_binary_file(f, policy=email.policy.default)
        frm, subj, date = msg.get("From"), msg.get("Subject"), msg.get("Date")
        if frm is None and subj is None and date is None:
            return None
        sender = email.utils.parseaddr(str(frm or ""))[1].lower()
        try:
            day = email.utils.parsedate_to_datetime(str(date)).date() if date else None
        except (TypeError, ValueError, IndexError):
            day = None
        return sender, _clean_subject(subj), day
    except Exception:
        return None


def _load(con) -> list:
    """[(id, text of the document or row, squashed)] read once: one entry per document, one per correspondence row."""
    docs = {r["doc_id"]: [r["file_name"], r["source_location"]] for r in con.execute("SELECT doc_id, file_name, source_location FROM documents WHERE " + not_hidden("doc_id"))}     # out of view: not read here
    by_name = {}
    for d in sorted(docs):
        by_name.setdefault(_squash(docs[d][0]), d)
    owner_of_page = {r[0]: r[1] for r in con.execute("SELECT bank_id, doc_id FROM pages WHERE bank_id IS NOT NULL AND " + not_hidden("doc_id"))}
    files = {}                                          # an ocr_file's bank_id -> its document
    for r in con.execute("SELECT bank_id, label, legacy_ref FROM bank WHERE kind = 'ocr_file' AND " + not_hidden("bank_id")):
        m = re.match(r"intake of (\S+)$", r[2] or "")
        d = m.group(1) if m and m.group(1) in docs else by_name.get(_squash(r[1]))
        if d:
            files[r[0]] = d
            docs[d].append(r[1])
    for r in con.execute("SELECT bank_id, parent_id, label, text, legacy_ref FROM bank WHERE kind = 'ocr_page' AND " + not_hidden("bank_id")):
        d = owner_of_page.get(r[0]) or files.get(r[1])
        if d is None:
            m = re.match(r"intake of (\S+)$", r[4] or "")
            d = m.group(1) if m and m.group(1) in docs else None
        if d in docs:
            docs[d].append(r[3])
    out = [(d, " ".join(str(p) for p in parts if p)) for d, parts in sorted(docs.items())]
    out += [(r[0], " ".join(str(p) for p in r[1:] if p))
            for r in con.execute("SELECT corr_id, date_text, parties, content FROM correspondence WHERE " + not_hidden("corr_id") + " ORDER BY corr_id")]
    return [(i, t, _squash(t)) for i, t in out]


def _made_by(con) -> dict:
    """{where the email was: the documents its own arrival put in}, from the log, so a document is never matched against itself."""
    out = {}
    for (detail,) in con.execute("SELECT detail_json FROM audit WHERE action = 'arrive'"):
        try:
            d = json.loads(detail)
        except ValueError:
            continue
        for x in d.get("in_tray") or []:
            out.setdefault(d.get("original"), set()).add(x["doc_id"] if isinstance(x, dict) else x)
    return out


def match_inbox_mail(con, *, folders: bool = False, report: bool = True) -> dict:
    """Grade each waiting email 'strong', 'weak', 'none' or 'unreadable' by whether the record may already hold it in another
    form. Reads only. Returns {'counts', 'report' (relative to the case folder, or None), 'message' (counts only)}."""
    root = case_folder(con)
    waiting = [r["file"] for r in inbox_left(con, look_for_missing=False)["items"]
               if r["what"] == "not in the record" and r["file"].lower().endswith(MAIL_EXT)]
    loose = [f for f in waiting if f.count("/") == 1]
    mails = sorted(waiting if folders else loose)
    counts = {"emails": len(mails), "strong": 0, "weak": 0, "none": 0, "unreadable": 0, "subject_too_short": 0,
              "in_folders_left_alone": 0 if folders else len(waiting) - len(loose)}
    rows = []
    if mails:
        held, own = _load(con), _made_by(con)
        for rel in mails:
            got = _read_email(os.path.join(root, *rel.split("/")))
            if got is None:
                counts["unreadable"] += 1
                rows.append((rel, "unreadable", []))
                continue
            _, subject, day = got
            if len(subject) < MIN_SUBJECT:
                counts["subject_too_short"] += 1
                counts["none"] += 1
                rows.append((rel, "none", []))
                continue
            rx = _day_regex(day) if day else None
            strong, weak = [], []
            for i, text, low in held:
                if subject not in low or i in own.get(rel, ()):
                    continue
                (strong if rx and rx.search(low) else weak).append(i)
            grade = "strong" if strong else "weak" if weak else "none"
            counts[grade] += 1
            rows.append((rel, grade, (strong + weak)[:MAX_CANDIDATES]))
    path = None
    if report:
        out = os.path.join(root, "Outputs")
        confined(con, os.path.join(out, "x"))
        os.makedirs(out, exist_ok=True)
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(COLUMNS)
        for rel, grade, ids in rows:
            w.writerow([rel, grade, " ".join(ids)])
        stamp = dt.datetime.now().strftime("%Y-%m-%d %H%M")
        path = os.path.relpath(_new_file(os.path.join(out, f"match-inbox-mail {stamp}.csv"), buf.getvalue().encode("utf-8"), con),
                               root).replace(os.sep, "/")
    c = counts
    msg = (f"Looked at {c['emails']} emails waiting in the Inbox: {c['strong']} strong (subject and day both found for the same document), "
           f"{c['weak']} weak (subject only), {c['none']} none ({c['subject_too_short']} of them with a subject too short to match), "
           f"{c['unreadable']} unreadable; {c['in_folders_left_alone']} more in folders were left alone.")
    return {"counts": counts, "report": path, "message": msg}
