"""Filing away (R109): once intake has read a document, it leaves the case folder's Inbox for its place under Filed/,
under a clear name, so the Inbox only holds what's waiting.

  Filed/Court/               court filings, orders, notices, minute orders, e-filing receipts, the court's own emails
  Filed/Letters and email/   correspondence with the other side, lawyers, services and anyone else
  Filed/Evidence/            photos, records, statements, receipts and anything kept as proof
  Filed/Other/               anything else

The name is '<YYYY-MM-DD> <plain title> (<doc id>).<ext>': the document's own date if given, else the day it was added;
the title in letters, numbers, spaces, dashes and apostrophes, at most 80 characters; the file's own ending. The doc id
makes the name unique and findable from the record.

What goes with it (its companions), when they're in the Inbox: the files its arrival's log ties to it that aren't
documents of their own. For the document made from an arrival's original (an email's PDF, a text file's or web page's
PDF, a recording's transcript PDF): the original (the .eml, .txt, .html, .json or recording), a recording's transcript
text, and what the arrival saved beside an email without putting it in the tray (an attachment intake can't read). For a
PDF made from an email's text or web-page attachment: the attachment as it was saved. An email's other attachments are
documents of their own and are filed on their own. Each is named after the document's file with its own ending: the
original '<name>.eml', a transcript '<name> transcript.txt', an attachment '<name> attachment letter.docx'.

A document already under Filed/ is filed again the same way when its kind, title or date is corrected: moved or renamed
within Filed/, with the same checks and a log entry of its own, and the files filed with it (the last file-away entry
names them) go with it under the new name.

The file is moved, never copied, and never over anything. Its fingerprint is checked before and at the new place. The
record's 'where it sits now' (held_at) and the log entry saying from where to where, with the fingerprint, are written in
one go; if that fails, the file is put back. What went into the record (the file's first place, name and fingerprint)
never changes. The log carries no words of the document.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import posixpath
import re

from .db import ArepoError, begin_write, sha256_file
from .drafts import case_folder, confined
from .prints import vouch

FILED = "Filed"
INBOX = "Inbox"
KINDS = {"court": "Court", "letters": "Letters and email", "evidence": "Evidence", "other": "Other"}
TITLE_CHARS = 80


# --------------------------------------------------------------------------------------------------------- names
def plain_title(title: str) -> str:
    """The title as it goes into the file name: letters, numbers, spaces, dashes and apostrophes, at most 80 characters,
    cut at a word where it can be."""
    t = (title or "").replace("\u2019", "'").replace("\u2018", "'")
    t = "".join(c if (c.isalnum() or c in " -'") else " " for c in t)
    t = re.sub(r"\s+", " ", t).strip(" -'")
    if len(t) > TITLE_CHARS:
        cut = t[:TITLE_CHARS]
        t = (cut.rsplit(" ", 1)[0] if " " in cut[TITLE_CHARS // 2:] else cut).strip(" -'")
    if not any(c.isalnum() for c in t):
        raise ArepoError("Give a plain title for the file name: a few words saying what the document is "
                         "(letters, numbers, spaces, dashes and apostrophes). Nothing was moved.")
    return t


def _kind(kind: str) -> str:
    k = (kind or "").strip().lower()
    for key, folder in KINDS.items():
        if k in (key, folder.lower()):
            return key
    raise ArepoError(f"The kind is one of: {', '.join(KINDS)} (filed under {', '.join(f'{FILED}/{f}' for f in KINDS.values())}). "
                     "Nothing was moved.")


def _day(date, added_at: str) -> str:
    if date is None or not str(date).strip():
        return (added_at or "")[:10]
    d = str(date).strip()
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
            raise ValueError
        _dt.date.fromisoformat(d)
    except ValueError:
        raise ArepoError(f"The document's date is a day written YYYY-MM-DD (like 2026-11-03), not '{d}'. Leave it out to use the "
                         "day it was added. Nothing was moved.") from None
    return d


def _rel(root: str, path: str) -> str:
    return os.path.relpath(path, root).replace(os.sep, "/")


def _within(path: str, folder: str) -> bool:
    """Is the file at path inside folder, at any depth, judged by where its own folder really is (a link on the way counts
    where it leads)?"""
    here, top = os.path.realpath(os.path.dirname(path)), os.path.realpath(folder)
    return here == top or here.startswith(top + os.sep)


# --------------------------------------------------------------------------------------------------------- moving
def _move(src: str, dest: str, sha: str) -> None:
    """Move one file, never over anything, and check it is the same file at its new place."""
    if os.path.lexists(dest):
        raise ArepoError(f"There's already a file at {dest}; nothing is ever written over. Nothing was moved.")
    try:
        os.rename(src, dest)
    except OSError as e:
        raise ArepoError(f"{os.path.basename(src)} couldn't be moved ({e.strerror or e}). Nothing was moved.") from None
    if sha256_file(dest) != sha:
        os.rename(dest, src)
        raise ArepoError(f"{os.path.basename(src)} didn't arrive whole at its new place (its fingerprint differs), so it was "
                         "put back. Check the disk. Nothing was moved.")


def _put_back(moved: list) -> None:
    stuck = []
    for src, dest in reversed(moved):
        try:
            if os.path.lexists(src):
                raise OSError("something is in its old place")
            os.rename(dest, src)
        except OSError:
            stuck.append(f"{dest} (was {src})")
    if stuck:
        raise ArepoError("The record couldn't be written, and these files couldn't be put back where they were: "
                         + "; ".join(stuck) + ". The record still says their old places: move them back by hand.")


def moves(con) -> dict:
    """{(where a file was, its fingerprint): where it is now}, from the log's file-away entries, each followed to its end.
    The fingerprint keeps a later file that arrives under an old name apart from the one filed away."""
    step = {}
    for (detail,) in con.execute("SELECT detail_json FROM audit WHERE action = 'file-away' ORDER BY seq"):
        d = json.loads(detail)
        for m in [d] + list(d.get("companions") or []):
            if m.get("from") and m.get("to") and m.get("sha256"):
                step[(m["from"], m["sha256"])] = m["to"]
    out = {}
    for (start, sha) in step:
        place, seen = start, set()
        while (place, sha) in step and place not in seen:
            seen.add(place)
            place = step[(place, sha)]
        out[(start, sha)] = place
    return out


# -------------------------------------------------------------------------------------------- what goes with it
def _arrival(con, doc_id: str):
    """The log entry of the arrival that put this document in the tray, if it came that way."""
    for (detail,) in con.execute("SELECT detail_json FROM audit WHERE action = 'arrive' AND detail_json LIKE ? ORDER BY seq",
                                 (f'%"{doc_id}"%',)):
        d = json.loads(detail)
        if doc_id in (d.get("in_tray") or []):
            return d
    return None


def _companions(con, root: str, d) -> list:
    """[(where it is, relative to the case folder; its fingerprint as logged, or None; what it is)] for the files that go
    with a document in the Inbox. See the module's notes for what counts."""
    a = _arrival(con, d["doc_id"])
    if not a:
        return []
    docs = list(a.get("in_tray") or [])
    files = {_rel(root, r[0]) for r in con.execute(f"SELECT file_path FROM documents WHERE doc_id IN ({','.join('?' * len(docs))})", docs)}
    mine, made, out = _rel(root, d["file_path"]), list(a.get("made") or []), []

    def add(rel, sha, role):
        if rel and rel not in files and rel != mine and all(rel != o[0] for o in out):
            out.append((rel, sha, role))

    for m in made:
        if m.get("file") == mine:
            add(m.get("from_file"), m.get("from_sha256"), "original")
    if docs and docs[0] == d["doc_id"]:
        add(a.get("original"), a.get("sha256"), "original")
        t = a.get("transcript") or {}
        add(t.get("file"), t.get("sha256"), "transcript")
        for m in made:
            if m.get("file") not in files:
                add(m.get("file"), m.get("sha256"), "beside")
                add(m.get("from_file"), m.get("from_sha256"), "beside")
        beside = posixpath.dirname(made[0]["file"]) if made else posixpath.dirname(a.get("original") or "")
        for n in a.get("not_taken") or []:
            add(posixpath.join(beside, n) if beside else n, None, "beside")
    return [c for c in out if c[0].startswith(INBOX + "/")]


def _filed_with(con, root: str, doc_id: str, rel: str) -> list:
    """[(where it is now, its fingerprint)] for the files the last file-away of this document put beside it."""
    for (detail,) in con.execute("SELECT detail_json FROM audit WHERE action = 'file-away' AND object_id = ? ORDER BY seq DESC LIMIT 1",
                                 (doc_id,)):
        d = json.loads(detail)
        if d.get("to") == rel:
            return [(c["to"], c["sha256"]) for c in d.get("companions") or []]
    return []


def _companion_name(stem: str, rel: str, role: str, a_original: str, used: set) -> str:
    own = posixpath.basename(rel)
    if role == "original":
        name = stem + os.path.splitext(own)[1]
    elif role == "transcript":
        name = f"{stem} transcript{os.path.splitext(own)[1]}"
    else:
        prefix = os.path.splitext(posixpath.basename(a_original or ""))[0] + " "    # '<email name> attachment x.docx'
        if a_original and own.startswith(prefix) and len(own) > len(prefix):
            own = own[len(prefix):]
        base, ext = os.path.splitext(own)
        name = f"{stem} {base[:60].rstrip()}{ext}"
    base, ext = os.path.splitext(name)
    k = 2
    while name in used:
        name, k = f"{base} ({k}){ext}", k + 1
    used.add(name)
    return name


# ---------------------------------------------------------------------------------------------------- filing away
def file_away(con, doc_id: str, *, kind: str, title: str, date=None, who: str) -> dict:
    """File one document intake has finished out of the Inbox into Filed/<kind>/ under a clear name, in one go with its
    log entry. Refuses, moving nothing, unless intake is complete, its file is in the Inbox where the record says and is
    the same file by fingerprint, and nothing is at the new name already."""
    who = (who or "").strip()
    if not who:
        raise ArepoError("Say who is filing it: a person's name, or the AI's.")
    k, t = _kind(kind), plain_title(title)
    root = case_folder(con)
    begin_write(con)
    try:
        d = con.execute("SELECT * FROM documents WHERE doc_id = ?", ((doc_id or "").strip(),)).fetchone()
        if not d:
            raise ArepoError(f"There's no document {doc_id}. Documents look like DOC0412. Nothing was moved.")
        doc_id = d["doc_id"]
        it = con.execute("SELECT status FROM intakes WHERE doc_id = ?", (doc_id,)).fetchone()
        if not it or it["status"] != "complete":
            raise ArepoError(f"{doc_id} isn't taken in yet: only a document whose intake is complete leaves the Inbox. "
                             "Nothing was moved.")
        day = _day(date, d["added_at"])
        held = d["held_at"]
        if not held or " → " in held:
            raise ArepoError(f"{doc_id}'s file isn't a file of its own in the Inbox ({held or 'the record has no place for it'}), "
                             "so it can't be filed away. Nothing was moved.")
        src = held if os.path.isabs(held) else os.path.join(root, held)
        again = _within(src, os.path.join(root, FILED))
        if not again and not _within(src, os.path.join(root, INBOX)):
            raise ArepoError(f"{doc_id}'s file isn't in the Inbox or under {FILED} (it's at {_rel(root, src)}). Only a document in the "
                             "Inbox is filed away, and only one already filed is filed again. Nothing was moved.")
        if os.path.islink(src) or not os.path.isfile(src):
            raise ArepoError(f"{doc_id}'s file isn't there ({_rel(root, src)}): the record says it sits there. Nothing was moved.")
        sha = sha256_file(src)
        want = d["held_sha256"] or d["sha256"]
        if want and sha != want:
            raise ArepoError(f"{doc_id}'s file at {_rel(root, src)} isn't the one taken in: its fingerprint differs. Nothing was "
                             "moved; put the original back, or take the new file in as its own document.")
        folder = os.path.join(root, FILED, KINDS[k])
        confined(con, os.path.join(folder, "x"))
        dest = os.path.join(folder, f"{day} {t} ({doc_id}){os.path.splitext(src)[1]}")
        if again and os.path.realpath(dest) == os.path.realpath(src):
            raise ArepoError(f"{doc_id} is already filed as {_rel(root, dest)}. Nothing was moved.")
        if os.path.lexists(dest):
            raise ArepoError(f"There's already a file at {_rel(root, dest)}; nothing is ever written over. Nothing was moved.")
        stem = os.path.splitext(os.path.basename(dest))[0]
        filed_already, used, plan, missing = moves(con), {os.path.basename(dest)}, [], []
        a_original = (_arrival(con, doc_id) or {}).get("original")
        old_stem = os.path.splitext(os.path.basename(src))[0]
        goes_with = ([(rel, sha_c, "filed") for rel, sha_c in _filed_with(con, root, doc_id, _rel(root, src))] if again
                     else _companions(con, root, d))
        for rel, want_c, role in goes_with:
            p = os.path.join(root, *rel.split("/"))
            if role == "filed" and not os.path.lexists(p):
                raise ArepoError(f"{rel}, filed with {doc_id}, isn't where the log put it. Nothing was moved; put it back first.")
            if role != "filed" and ((rel, want_c) in filed_already or not os.path.lexists(p)):
                missing.append(rel)
                continue
            if os.path.islink(p) or not os.path.isfile(p):
                raise ArepoError(f"{rel}, which goes with {doc_id}, isn't a plain file. Nothing was moved.")
            got = sha256_file(p)
            if want_c and got != want_c:
                raise ArepoError(f"{rel}, which goes with {doc_id}, has changed since it {'was filed' if again else 'arrived'} (its "
                                 "fingerprint differs). Nothing was moved; put the original back first.")
            own = posixpath.basename(rel)
            name = (stem + own[len(old_stem):] if role == "filed" and own.startswith(old_stem) and own[len(old_stem):] else
                    _companion_name(stem, rel, "beside" if role == "filed" else role, a_original, used))
            used.add(name)
            to = os.path.join(folder, name)
            if os.path.lexists(to):
                raise ArepoError(f"There's already a file at {_rel(root, to)}; nothing is ever written over. Nothing was moved.")
            plan.append((p, to, got))
        os.makedirs(folder, exist_ok=True)
        confined(con, os.path.join(folder, "x"))
        moved = []
        try:
            _move(src, dest, sha)
            moved.append((src, dest))
            for p, to, got in plan:
                _move(p, to, got)
                moved.append((p, to))
            con.execute("UPDATE documents SET held_at = ?, held_sha256 = ? WHERE doc_id = ?", (dest, sha, doc_id))
            detail = {"from": _rel(root, src), "to": _rel(root, dest), "sha256": sha, "kind": k,
                      "companions": [{"from": _rel(root, p), "to": _rel(root, to), "sha256": got} for p, to, got in plan]}
            vouch(con, [("document", doc_id)], who, "file-away", doc_id, detail)
            con.commit()
        except BaseException:
            con.rollback()
            _put_back(moved)
            raise
    except Exception:
        if con.in_transaction:
            con.rollback()
        raise
    out = {"doc_id": doc_id, "from": detail["from"], "to": detail["to"], "sha256": sha,
           "companions": [{"from": c["from"], "to": c["to"]} for c in detail["companions"]]}
    out["message"] = (f"{doc_id} is filed: {out['from']} → {out['to']} (the same file, by fingerprint)"
                      + (f", with {len(plan)} {'file' if len(plan) == 1 else 'files'} that go with it." if plan else "."))
    if missing:
        out["not_found"] = missing
        out["message"] += f" Not found in the Inbox, so not moved: {', '.join(missing)}."
    return out

