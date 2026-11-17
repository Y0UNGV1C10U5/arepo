"""Filing away (R109): once intake has read a document, it leaves the case folder's Inbox for its place under Filed/,
under a clear name, so the Inbox only holds what's waiting.

  Filed/Court/               court filings, orders, notices, minute orders, e-filing receipts, the court's own emails
  Filed/Letters and email/   correspondence with the other side, lawyers, services and anyone else
  Filed/Evidence/            photos, records, statements, receipts and anything kept as proof
  Filed/Other/               anything else

The name is '<YYYY-MM-DD> <plain title> (<doc id>).<ext>': the document's own date if given, else the day it was added;
the title in letters, numbers, spaces, dashes and apostrophes, at most 80 characters; the file's own ending. The doc id
makes the name unique and findable from the record.

What goes with it (its companions), when they're in the Inbox (one inside a delivery folder stays there, and the result says so): the files its arrival's log ties to it that aren't
documents of their own. For the document made from an arrival's original (an email's PDF, a text file's or web page's
PDF, a recording's transcript PDF): the original (the .eml, .txt, .html, .json or recording), a recording's transcript
text, and what the arrival saved beside an email without putting it in the tray (an attachment intake can't read). For a
PDF made from an email's text or web-page attachment: the attachment as it was saved. An email's other attachments are
documents of their own and are filed on their own. Each is named after the document's file with its own ending: the
original '<name>.eml', a transcript '<name> transcript.txt', an attachment '<name> attachment letter.docx'.

A document already under Filed/ is filed again the same way when its kind, title or date is corrected: moved or renamed
within Filed/, with the same checks and a log entry of its own, and the files filed with it (the last file-away entry
names them) go with it under the new name.

Delivery folders kept in the Inbox (a backup or delivery taken in with 'arepo receive', each with its received_files
rows) stay whole until Andy says: a document in one isn't filed away, and inbox_left shows the folder as one line.

inbox_left is read-only: what's still in the Inbox by record document (its id, file name and whether intake is done),
the files the record doesn't know, and the delivery folders left there. Names only, no contents. When a document's file
isn't where the record says, it and the record check look for the same fingerprint under Inbox/ and Filed/ and say
where it is now; they never change the record by themselves.

The file is moved, never copied, and never over anything. Its fingerprint is checked before and at the new place. The
record's 'where it sits now' (held_at) and the log entry saying from where to where, with the fingerprint, are written in
one go; if that fails, the file is put back. What went into the record (the file's first place, name and fingerprint)
never changes. The log carries no words of the document.
"""
from __future__ import annotations

import datetime as _dt
import errno
import json
import os
import posixpath
import re
import time

from .db import ArepoError, begin_write, sha256_file
from .drafts import case_folder, confined
from .hidden import hidden_ids
from .prints import vouch

FILED = "Filed"
INBOX = "Inbox"
KINDS = {"court": "Court", "letters": "Letters and email", "evidence": "Evidence", "other": "Other"}
TITLE_CHARS = 80
# The off-Sonic copy can't take a file name much over 140 bytes (seen 17 November 2026: the longest name it copied is 136
# bytes; 149 and 154 fail). A filed document's own name stays within MAIN_BYTES, leaving room for a file that goes with it.
NAME_BYTES = 140
MAIN_BYTES = 110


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
RENAME_NOREPLACE, AT_FDCWD = 1, -100
last_move_path = None          # which way the last move went: 'renameat2' (the kernel refused any replace itself) or 'link'


def _renameat2(src: str, dest: str) -> None:
    """Linux's rename that refuses to replace anything (renameat2 with RENAME_NOREPLACE): FileExistsError if dest is there.
    OSError (ENOSYS, EINVAL, EOPNOTSUPP) when this kernel or disk can't do it; AttributeError when libc has no renameat2."""
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    fn = libc.renameat2
    fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    fn.restype = ctypes.c_int
    if fn(AT_FDCWD, os.fsencode(src), AT_FDCWD, os.fsencode(dest), RENAME_NOREPLACE) != 0:
        e = ctypes.get_errno()
        raise (FileExistsError if e == errno.EEXIST else OSError)(e, os.strerror(e))


def _rename_noreplace(src: str, dest: str) -> None:
    """Move one file so that it can never replace anything, even if another program puts a file at dest a moment before.
    FileExistsError if dest is there (never retried another way). Only where the kernel or disk can't refuse a replace itself
    (EINVAL, ENOSYS, EOPNOTSUPP, or no renameat2 in libc) is the file linked to dest (which fails if dest exists) and the
    old name then removed; any other trouble is raised as it is."""
    global last_move_path
    try:
        _renameat2(src, dest)
        last_move_path = "renameat2"
        return
    except AttributeError:
        pass
    except OSError as e:
        if isinstance(e, FileExistsError) or e.errno not in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP):
            raise
    os.link(src, dest, follow_symlinks=False)
    last_move_path = "link"
    try:
        os.unlink(src)
    except OSError:
        os.unlink(dest)             # the link we just made; the file stays where it was
        raise


def _fsync_dir(path: str) -> None:
    """Make a folder's changes (a file made, moved or removed in it) survive a power cut. Best effort."""
    try:
        fd = os.open(path or ".", os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


class FilingInterrupted(ArepoError):
    """A filing went wrong and was left half done: some files could not be put back, or an earlier interrupted filing's plan
    can't be finished. .stuck lists each file as 'where it is (was where it came from)'."""

    def __init__(self, message: str, stuck: list):
        super().__init__(message)
        self.stuck = list(stuck)


def _move(src: str, dest: str, sha: str) -> None:
    """Move one file, never over anything, and check it is the same file at its new place. If its fingerprint can't be read
    there, or differs, it goes back (never over anything) before this says so."""
    taken = f"There's already a file at {dest}; nothing is ever written over. Nothing was moved."
    if os.path.lexists(dest):
        raise ArepoError(taken)
    try:
        _rename_noreplace(src, dest)
    except FileExistsError:
        raise ArepoError(taken) from None
    except OSError as e:
        raise ArepoError(f"{os.path.basename(src)} couldn't be moved ({e.strerror or e}). Nothing was moved.") from None
    try:
        problem = None if sha256_file(dest) == sha else "didn't arrive whole at its new place (its fingerprint differs)"
    except OSError as e:
        problem = f"couldn't be read at its new place ({e.strerror or e})"
    if problem:
        try:
            _rename_noreplace(dest, src)
        except OSError:
            raise FilingInterrupted(f"{os.path.basename(src)} {problem}, and it couldn't be put back: it is at {dest} (was {src}). "
                              "Check the disk, and move it back by hand.", [f"{dest} (was {src})"]) from None
        raise ArepoError(f"{os.path.basename(src)} {problem}, so it was put back. Check the disk. Nothing was moved.")


def _put_back(moved: list, also: list = ()) -> None:
    """Put each moved file back (never over anything). Raises FilingInterrupted naming each that couldn't go (and those in 'also',
    already known to be stuck); nothing if all went back."""
    stuck = list(also)
    for src, dest in reversed(moved):
        try:
            _rename_noreplace(dest, src)          # refuses if anything is at the old place
        except OSError:
            stuck.append(f"{dest} (was {src})")
    if stuck:
        raise FilingInterrupted("The filing failed (the record is unchanged), and these files couldn't be put back where they were: "
                          + "; ".join(stuck) + ". The record still says their old places: move them back by hand.", stuck)


# ------------------------------------------------------------------------------- the plan: what a kill leaves to go on from
def _plan_path(con) -> str | None:
    """Where the filing plan is kept: beside the database file, '<database file name>.filing-plan.json'. None for a database
    that isn't a file."""
    db = con.execute("PRAGMA database_list").fetchone()[2]
    return (db + ".filing-plan.json") if db else None


def _write_plan(path: str | None, doc_id: str, main: str, steps: list) -> None:
    """Write the plan (the document, its main new place, and each move as [from, to, fingerprint], whole paths) before the
    first move: to a temporary name, flushed to the disk, then put in place in one step. Only while holding the write lock."""
    if not path:
        return
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"doc_id": doc_id, "main": main, "moves": [list(m) for m in steps]}, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    _fsync_dir(os.path.dirname(path))


def _drop_plan(path: str | None) -> None:
    """Remove the plan (it is fine if it's already gone)."""
    if path:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        _fsync_dir(os.path.dirname(path))


def _read_plan(path: str | None):
    """The plan as written, None if there isn't one; ArepoError if it can't be read."""
    if not path or not os.path.lexists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            plan = json.load(f)
        if not (isinstance(plan, dict) and isinstance(plan["doc_id"], str) and isinstance(plan["main"], str)
                and all(isinstance(m, list) and len(m) == 3 and all(isinstance(x, str) for x in m) for m in plan["moves"])):
            raise ValueError("not a plan")
        return plan
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise FilingInterrupted(f"A filing was interrupted, but its plan ({path}) can't be read or understood ({type(e).__name__}). "
                                "Nothing was changed, in the record or among the files. Look at the files named in it by hand, then "
                                "remove the plan file. Tell Andy: it needs a build session.", []) from None


def pending_plan(con):
    """Read-only: the filing an interrupted run left behind, as {'doc_id', 'to' (the main file's new place), 'moves': [{'from',
    'to'}]} with places relative to the case folder; None if there is none. A plan that can't be read comes back as
    {'unreadable': <why>}. (A filing running right now in another program has a plan too, for as long as its moves take.)"""
    path = _plan_path(con)
    try:
        age = max(0.0, time.time() - os.path.getmtime(path)) if path else 0.0
    except OSError:
        age = 0.0
    try:
        plan = _read_plan(path)
    except ArepoError as e:
        return {"unreadable": str(e), "age_seconds": age}
    if plan is None:
        return None
    root = case_folder(con)
    rel = lambda p: _rel(root, p) if os.path.isabs(p) else p
    return {"age_seconds": age, "doc_id": plan["doc_id"], "to": rel(plan["main"]), "moves": [{"from": rel(a), "to": rel(b)} for a, b, _ in plan["moves"]]}


def recover(con) -> dict:
    """Deal with a plan an interrupted filing left, before anything else is filed. Call it holding the write lock.
    If the record already says the plan's document is held at its new place, the filing was finished and only the plan is
    removed. Otherwise the planned moves are looked at in reverse: a file at its new place with the planned fingerprint and
    nothing at its old place is moved back (never over anything); a file still at its old place with nothing at the new one
    needs nothing; the old and new names being one and the same file (a link made, the old name not yet removed) is undone by
    removing the new name. Anything else is left and named, and then nothing is moved at all: the plan stays and this refuses.
    The record is never changed. Returns what it did: {'doc_id', 'cleared' (a finished filing's plan removed), 'put_back': [...]},
    or {} when there was no plan."""
    path = _plan_path(con)
    plan = _read_plan(path)
    if plan is None:
        return {}
    held = con.execute("SELECT held_at FROM documents WHERE doc_id = ?", (plan["doc_id"],)).fetchone()
    if held and held[0] == plan["main"]:
        _drop_plan(path)
        return {"doc_id": plan["doc_id"], "cleared": True, "put_back": []}
    todo, stuck = [], []
    for src, dest, sha in reversed(plan["moves"]):
        try:
            at_new = os.path.isfile(dest) and not os.path.islink(dest) and sha256_file(dest) == sha
            at_old = os.path.lexists(src)
            if at_new and not at_old:
                todo.append(("back", src, dest))
            elif at_new and at_old and not os.path.islink(src) and os.path.samefile(src, dest):
                todo.append(("unlink", src, dest))
            elif at_old and not os.path.lexists(dest):
                pass
            else:
                stuck.append(f"{dest} (was {src})")
        except OSError:
            stuck.append(f"{dest} (was {src})")
    did = []
    for what, src, dest in ([] if stuck else todo):
        try:
            if what == "back":
                _rename_noreplace(dest, src)
            else:
                os.unlink(dest)
            did.append(f"{dest} → {src}")
        except OSError:
            stuck.append(f"{dest} (was {src})")
    for d in {os.path.dirname(x) for m in plan["moves"] for x in m[:2]}:
        _fsync_dir(d)
    if stuck:
        raise FilingInterrupted(f"A filing of {plan['doc_id']} was interrupted, and these files couldn't be put back where they were: "
                                + "; ".join(stuck) + ". Nothing was changed in the record, and the plan is kept: sort those files out "
                                "by hand (the old place should hold the file, the new place nothing), then file again. "
                                "Tell Andy: it needs a build session.", stuck)
    _drop_plan(path)
    return {"doc_id": plan["doc_id"], "cleared": False, "put_back": did}


def finish_interrupted(con) -> str:
    """Put right a filing an earlier run left half done (the command line's 'file-away --finish-interrupted'), under the
    write lock, and say what was done. Refuses, naming what is stuck, as recover does."""
    begin_write(con)
    try:
        res = recover(con)
        con.commit()
    except BaseException:
        con.rollback()
        raise
    if not res:
        return "There is no interrupted filing: nothing to put right."
    if res["cleared"]:
        return f"{res['doc_id']} was already filed; only the leftover plan was removed."
    return (f"The interrupted filing of {res['doc_id']} was undone: {len(res['put_back'])} "
            f"{'file' if len(res['put_back']) == 1 else 'files'} put back where they were"
            + (": " + "; ".join(res["put_back"]) if res["put_back"] else " (none had left their places)") + ". The record was not changed.")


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


# ------------------------------------------------------------------------------------------ delivery folders
def _deliveries(con, root: str) -> dict:
    """{'Inbox/<folder>': its batch name} for each delivery folder 'arepo receive' kept inside the Inbox."""
    out, inbox = {}, os.path.realpath(os.path.join(root, INBOX))
    for batch, kept in con.execute("SELECT DISTINCT batch, kept_at FROM received_files WHERE kept_at IS NOT NULL ORDER BY batch"):
        p = kept.split(" → ", 1)[0]
        p = p if os.path.isabs(p) else os.path.join(root, p)
        if _within(p, inbox):
            rel = os.path.relpath(os.path.join(os.path.realpath(os.path.dirname(p)), os.path.basename(p)), inbox).replace(os.sep, "/")
            if "/" in rel:
                out.setdefault(f"{INBOX}/{rel.split('/')[0]}", batch)
    return out


def _in_delivery(rel: str, deliveries: dict):
    return next((f for f in deliveries if rel.startswith(f + "/")), None)


# ------------------------------------------------------------------------------------ where a lost file is now
def find_elsewhere(con, want: dict) -> dict:
    """{fingerprint: [where a file with it sits under Inbox/ or Filed/]} for each fingerprint in want ({fingerprint: its
    size in bytes, or None}). Changes nothing, but it does read: it opens and fingerprints files under Inbox/ and Filed/ (only
    those of a wanted size, where the size is known)."""
    root, found = case_folder(con), {s: [] for s in want}
    if not want:
        return found
    sizes, unsized = {v for v in want.values() if v is not None}, any(v is None for v in want.values())
    for top in (INBOX, FILED):
        for dirpath, dirnames, filenames in os.walk(os.path.join(root, top)):
            dirnames.sort()
            for fn in sorted(filenames):
                p = os.path.join(dirpath, fn)
                try:
                    if os.path.islink(p) or (not unsized and os.path.getsize(p) not in sizes):
                        continue
                    sha = sha256_file(p)
                except OSError:
                    continue
                if sha in found:
                    found[sha].append(_rel(root, p))
    return found


def _sizes(con) -> dict:
    return {r[0]: r[1] for r in con.execute("SELECT doc_id, bytes FROM intakes")}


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
        kept = {k.get("file"): k for k in a.get("kept_beside") or []}      # newer arrivals log where each is, with its fingerprint
        for n in a.get("not_taken") or []:
            k = kept.get(n) or {}
            add(k.get("at") or (posixpath.join(beside, n) if beside else n), k.get("sha256"), "beside")
    return [c for c in out if c[0].startswith(INBOX + "/")]


def _taken_with(con, docs: list) -> set:
    """{(where it was, its fingerprint)} for each file an earlier filing of one of these documents took with it."""
    out = set()
    for (detail,) in con.execute(f"SELECT detail_json FROM audit WHERE action = 'file-away' AND object_id IN ({','.join('?' * len(docs))})",
                                 list(docs)):
        out |= {(c.get("from"), c.get("sha256")) for c in json.loads(detail).get("companions") or []}
    return out


def _filed_with(con, root: str, doc_id: str, rel: str) -> list:
    """[(where it is now, its fingerprint)] for the files the last file-away of this document put beside it."""
    for (detail,) in con.execute("SELECT detail_json FROM audit WHERE action = 'file-away' AND object_id = ? ORDER BY seq DESC LIMIT 1",
                                 (doc_id,)):
        d = json.loads(detail)
        if d.get("to") == rel:
            return [(c["to"], c["sha256"]) for c in d.get("companions") or []]
    return []


def _left_with(con, doc_id: str) -> list:
    """The files the last file-away of this document left where they were, in a delivery folder: [{'at', 'sha256', 'in'}]."""
    for (detail,) in con.execute("SELECT detail_json FROM audit WHERE action = 'file-away' AND object_id = ? ORDER BY seq DESC LIMIT 1",
                                 (doc_id,)):
        return list(json.loads(detail).get("left") or [])
    return []


def _cut(text: str, room: int) -> str:
    """The text cut to fit in that many bytes, never through the middle of a letter."""
    return text.encode("utf-8")[:max(room, 0)].decode("utf-8", "ignore").rstrip(" -'")


def _companion_name(stem: str, rel: str, role: str, a_original: str, used: set) -> str:
    """The name a file that goes with a document is filed under: the document's own name, then what this file is. Never
    longer than NAME_BYTES; its own part is cut first, and the ending is never cut."""
    own = posixpath.basename(rel)
    if role == "original":
        tail, ext = "", os.path.splitext(own)[1]
    elif role == "transcript":
        tail, ext = " transcript", os.path.splitext(own)[1]
    else:
        prefix = os.path.splitext(posixpath.basename(a_original or ""))[0] + " "    # '<email name> attachment x.docx'
        if a_original and own.startswith(prefix) and len(own) > len(prefix):
            own = own[len(prefix):]
        base, ext = os.path.splitext(own)
        tail = " " + base[:60].rstrip()
    room = NAME_BYTES - len(ext.encode("utf-8"))
    base = stem + tail
    if len(base.encode("utf-8")) > room:
        base = _cut(stem, room) if len(stem.encode("utf-8")) >= room else stem + _cut(tail, room - len(stem.encode("utf-8")))
    name, k = base + ext, 2
    while name in used:
        mark = f" ({k})"
        name, k = _cut(base, room - len(mark)) + mark + ext, k + 1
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
        recover(con)
        from .hidden import refuse_if_hidden
        refuse_if_hidden(con, (doc_id or "").strip())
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
        deliveries = _deliveries(con, root)
        kept_in = _in_delivery(_rel(root, os.path.join(os.path.realpath(os.path.dirname(src)), os.path.basename(src))), deliveries)
        if kept_in:
            raise ArepoError(f"{doc_id}'s file sits in {kept_in}, a delivery folder kept in the Inbox ('{deliveries[kept_in]}'). "
                             "Delivery folders stay whole until Andy says. Nothing was moved.")
        if os.path.islink(src) or not os.path.isfile(src):
            raise ArepoError(f"{doc_id}'s file isn't there ({_rel(root, src)}): the record says it sits there. Nothing was moved.")
        sha = sha256_file(src)
        want = d["held_sha256"] or d["sha256"]
        if want and sha != want:
            raise ArepoError(f"{doc_id}'s file at {_rel(root, src)} isn't the one taken in: its fingerprint differs. Nothing was "
                             "moved; put the original back, or take the new file in as its own document.")
        folder = os.path.join(root, FILED, KINDS[k])
        confined(con, os.path.join(folder, "x"))
        ext = os.path.splitext(src)[1]
        fits = _cut(t, MAIN_BYTES - len(f"{day}  ({doc_id}){ext}".encode("utf-8")))      # the title gives way, never the date or the id
        t = fits if any(c.isalnum() for c in fits) else t
        dest = os.path.join(folder, f"{day} {t} ({doc_id}){ext}")
        if again and os.path.realpath(dest) == os.path.realpath(src):
            raise ArepoError(f"{doc_id} is already filed as {_rel(root, dest)}. Nothing was moved.")
        if os.path.lexists(dest):
            raise ArepoError(f"There's already a file at {_rel(root, dest)}; nothing is ever written over. Nothing was moved.")
        stem = os.path.splitext(os.path.basename(dest))[0]
        arrival = _arrival(con, doc_id) or {}
        # What an earlier filing of a document from this same arrival already took with it. Only this arrival's: another
        # arrival's file that had the same name and the same bytes is not this one (R115; Claude's review, point 6).
        filed_already, used, plan, missing = _taken_with(con, arrival.get("in_tray") or [doc_id]), {os.path.basename(dest)}, [], []
        a_original = arrival.get("original")
        old_stem = os.path.splitext(os.path.basename(src))[0]
        # A file that goes with the document but sits in a delivery folder stays there, and the log says so, so the record
        # still knows it goes with the document; a later filing carries that forward (Claude's second review, P7).
        left_in_delivery = _left_with(con, doc_id) if again else []
        goes_with = ([(rel, sha_c, "filed") for rel, sha_c in _filed_with(con, root, doc_id, _rel(root, src))] if again
                     else _companions(con, root, d))
        for rel, want_c, role in goes_with:
            p = os.path.join(root, *rel.split("/"))
            in_delivery = _in_delivery(_rel(root, os.path.join(os.path.realpath(os.path.dirname(p)), os.path.basename(p))), deliveries)
            if in_delivery and os.path.lexists(p):       # a delivery folder stays whole, its files too: this one stays where it is
                left_in_delivery.append({"at": rel, "sha256": want_c or sha256_file(p), "in": in_delivery})
                continue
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
        moved, plan_file = [], _plan_path(con)
        try:
            _write_plan(plan_file, doc_id, dest, [(src, dest, sha)] + plan)
            _move(src, dest, sha)
            moved.append((src, dest))
            for p, to, got in plan:
                _move(p, to, got)
                moved.append((p, to))
            for d in sorted({os.path.dirname(x) for pair in moved for x in pair}):     # the moves survive a power cut before the record says so
                _fsync_dir(d)
            con.execute("UPDATE documents SET held_at = ?, held_sha256 = ? WHERE doc_id = ?", (dest, sha, doc_id))
            detail = {"from": _rel(root, src), "to": _rel(root, dest), "sha256": sha, "kind": k,
                      "companions": [{"from": _rel(root, p), "to": _rel(root, to), "sha256": got} for p, to, got in plan]}
            if left_in_delivery:
                detail["left"] = left_in_delivery
            detail["moved_by"] = last_move_path         # which move ran here: the kernel's own no-replace rename, or the link
            vouch(con, [("document", doc_id)], who, "file-away", doc_id, detail)
            con.commit()
        except BaseException as e:
            con.rollback()
            _put_back(moved, e.stuck if isinstance(e, FilingInterrupted) else [])      # raises, keeping the plan, if any file is stuck
            if not isinstance(e, FilingInterrupted):
                _drop_plan(plan_file)
            raise
        _drop_plan(plan_file)
    except Exception:
        if con.in_transaction:
            con.rollback()
        raise
    out = {"doc_id": doc_id, "from": detail["from"], "to": detail["to"], "sha256": sha,
           "companions": [{"from": c["from"], "to": c["to"]} for c in detail["companions"]]}
    out["message"] = (f"{doc_id} is filed: {out['from']} → {out['to']} (the same file, by fingerprint)"
                      + (f", with {len(plan)} {'file' if len(plan) == 1 else 'files'} that go with it." if plan else "."))
    if left_in_delivery:
        out["left_in_delivery"] = [l["at"] for l in left_in_delivery]
        out["message"] += (" Left where it is, because delivery folders stay whole until Andy says: "
                           + "; ".join(f"{l['at']} (in {l['in']}" + (f", '{deliveries[l['in']]}')" if l["in"] in deliveries else ")")
                                       for l in left_in_delivery) + ".")
    if missing:
        out["not_found"] = missing
        out["message"] += f" Not found in the Inbox, so not moved: {', '.join(missing)}."
    return out



# ------------------------------------------------------------------------------------------- what's left in the Inbox
def _sha_or_none(path: str):
    try:
        return sha256_file(path)
    except OSError:
        return None


def _copies(con, root: str) -> dict:
    """{where a copy is, relative to the case folder: (its fingerprint, the documents it is a copy of)} for each file an arrival
    wrote down as a copy of something already in the record (R116)."""
    out = {}
    for (detail,) in con.execute("SELECT detail_json FROM audit WHERE action = 'arrive' AND detail_json LIKE '%\"copy_of\"%' ORDER BY seq"):
        d = json.loads(detail)
        if d.get("original") and d.get("sha256") and d.get("copy_of") is not None and not d.get("in_tray"):
            out[d["original"]] = (d["sha256"], list(d["copy_of"]))
    return out


def inbox_left(con, look_for_missing: bool = True) -> dict:
    """What's still in the case folder's Inbox: each record document held there (its id, file, and whether intake is done),
    the files the record doesn't know, and each delivery folder kept there as one line. The listing itself is by names only.
    With look_for_missing (the default, for the plug and the command line), a document whose file isn't where the record
    says is looked for by its fingerprint under Inbox/ and Filed/, which opens and reads files there; where it is now is
    reported, never recorded. With look_for_missing=False nothing is opened or read: a missing document is still reported
    as missing, but without 'same_file_at' (and a file that is its moved copy shows as not in the record)."""
    root = case_folder(con)
    inbox = os.path.join(root, INBOX)
    deliveries = _deliveries(con, root)
    intakes = {r[0]: r[1] for r in con.execute("SELECT doc_id, status FROM intakes")}
    docs, known, lost = [], set(), {}
    out_of_view = hidden_ids(con)
    for d in con.execute("SELECT * FROM documents WHERE held_at IS NOT NULL ORDER BY doc_id").fetchall():
        held = d["held_at"]
        if " → " in held or not os.path.isabs(held):
            continue
        there = os.path.isfile(held) and not os.path.islink(held)
        if not there:
            lost[d["doc_id"]] = d
        if not _within(held, inbox):
            continue
        rel = _rel(root, os.path.join(os.path.realpath(os.path.dirname(held)), os.path.basename(held)))
        if _in_delivery(rel, deliveries):
            continue
        if d["doc_id"] in out_of_view:             # out of view: not listed as waiting, and its file isn't called unknown either
            known.add(rel)
            known.update(c[0] for c in _companions(con, root, d))
            continue
        st = intakes.get(d["doc_id"])
        row = {"what": "document", "doc_id": d["doc_id"], "file": rel,
               "intake": ("done" if st == "complete" else "in progress" if st == "open" else
                          "not started" if d["status"] == "received" else "not through intake")}
        known.add(rel)
        if there:
            with_it = [c[0] for c in _companions(con, root, d) if os.path.isfile(os.path.join(root, *c[0].split("/")))]
            known.update(with_it)
            if with_it:
                row["goes_with"] = with_it
        else:
            row["missing"] = True
        docs.append(row)
    sizes = _sizes(con)
    want = {(d["held_sha256"] or d["sha256"]): sizes.get(i) for i, d in lost.items() if (d["held_sha256"] or d["sha256"])}
    found = find_elsewhere(con, want) if want and look_for_missing else {}
    same_as = {p: i for i, d in lost.items() for p in found.get(d["held_sha256"] or d["sha256"], [])}
    for row in docs:
        if row.get("missing"):
            d = lost[row["doc_id"]]
            if look_for_missing:
                row["same_file_at"] = found.get(d["held_sha256"] or d["sha256"], [])
    unknown, folders, copies, copy_of = [], [], [], _copies(con, root)
    for dirpath, dirnames, filenames in os.walk(inbox):
        here = _rel(root, dirpath)
        keep = []
        for dn in sorted(dirnames):
            sub = f"{here}/{dn}"
            if sub in deliveries:
                n = sum(len(fs) for _, _, fs in os.walk(os.path.join(dirpath, dn)))
                folders.append({"what": "delivery folder, left alone", "folder": sub, "batch": deliveries[sub], "files": n})
            else:
                keep.append(dn)
        dirnames[:] = keep
        for fn in sorted(filenames):
            rel = f"{here}/{fn}"
            if rel not in known and rel in copy_of and (not look_for_missing or _sha_or_none(os.path.join(dirpath, fn)) == copy_of[rel][0]):
                copies.append({"what": "a copy of a file already in the record", "file": rel, "copy_of": copy_of[rel][1]})
            elif rel not in known:
                row = {"what": "not in the record", "file": rel}
                if rel in same_as:
                    row["same_file_as"] = same_as[rel]
                unknown.append(row)
    items = docs + sorted(unknown, key=lambda r: r["file"]) + sorted(copies, key=lambda r: r["file"]) + folders
    interrupted = pending_plan(con)
    return {**({"interrupted_filing": interrupted} if interrupted else {}), "items": items,
            "counts": {"documents": len(docs), "taken_in_not_filed": sum(1 for r in docs if r["intake"] == "done"),
                       "not_in_the_record": len(unknown), "delivery_folders": len(folders),
                       **({"copies": len(copies)} if copies else {})},    # its own count, shown when there are any
            "note": (("Names, except that a file missing from where the record says was looked for by fingerprint, which "
                      "reads files under Inbox/ and Filed/. " if want and look_for_missing else
                      "Names only: nothing in these files was opened or read. ") + "A document leaves the Inbox when it's filed "
                     "(intake_done with its kind and title, or file_away). Delivery folders stay whole until Andy says.")}
