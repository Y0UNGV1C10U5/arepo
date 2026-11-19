"""Drafts and filings: every motion, letter, stipulation, pleading and discovery set, with its status and its front.

Each version is a file in the case folder, fingerprinted when it's recorded and kept by its place in the case folder, so the
whole folder can move. A recorded file is never changed or removed: a new version is a new file, under a new name. Status
(draft, sent, served, filed) changes by adding a version of the draft, with the reason, so the history shows which file was
sent, served or filed, and when. Drafts are work product beside the record, never facts."""
from __future__ import annotations

import csv
import os
import re
import shutil
import sqlite3

from . import lanes, sight
from .db import ArepoError, audit, begin_write, next_id, now, sha256_file
from .hidden import not_hidden, refuse_if_hidden
from .lanes import DRAFT, clean

KINDS = ("motion", "letter", "stipulation", "pleading", "discovery set", "proposed order", "brief", "other", "not sorted")
STATUSES = ("draft", "sent", "served", "filed", "not sorted")
HIS = ("sent", "served", "filed")    # each says what Andy did with the paper, so only his yes records it (sight.YOURS)
FOLDER = "Drafts and filings"
LOOKS_LIKE = "Drafts look like DR3; 'arepo drafts' lists them."
WHAT_THIS_IS = "A draft or filing: work product beside the record, kept with every version. Not a fact; the filed paper is the record."
DOC_TYPES = (".pdf", ".odt", ".docx", ".doc", ".txt", ".md", ".html", ".htm", ".rtf")


def case_folder(con: sqlite3.Connection) -> str:
    """The folder the case database sits in: the case folder."""
    for r in con.execute("PRAGMA database_list"):
        if r[1] == "main" and r[2]:
            return os.path.dirname(os.path.realpath(r[2]))
    raise ArepoError("This database has no folder on disk, so drafts can't be kept beside it.")


def confined(con: sqlite3.Connection, path: str) -> str:
    """The path, if a file written there lands inside the case folder. Refused when a shortcut (a link) on the way leads
    outside: the plug runs on the host, so a link left inside the box's case folder must not carry its writes anywhere else
    (the outside review of 10 November 2026, B18 and C4)."""
    root = case_folder(con)
    d = os.path.dirname(os.path.abspath(path))
    while not os.path.exists(d) and os.path.dirname(d) != d:
        d = os.path.dirname(d)                     # the nearest folder that's there decides where new ones land
    real = os.path.realpath(d)
    if os.path.commonpath([root, real]) != root:
        raise ArepoError(f"Writing {os.path.basename(path)} would land outside the case folder ({real}), through a link on the way. "
                         "Nothing was written. Remove the link, then try again.")
    return path


def _check(kind=None, status=None):
    if kind is not None and kind not in KINDS:
        raise ArepoError(f"A draft's kind is one of: {', '.join(KINDS)}.")
    if status is not None and status not in STATUSES:
        raise ArepoError(f"A draft's status is one of: {', '.join(STATUSES)}.")


def _whole(con, file_path) -> str:
    """A file the plug names, as a whole path for the command line (a relative one is read from the case folder)."""
    given = os.path.expanduser((file_path or "").strip())
    return given if os.path.isabs(given) else os.path.join(case_folder(con), given)


def _flags(con, *, file_path=None, label=None, status=None, kind=None, front_id=None, title=None, note=None, file_no=None) -> str:
    q = sight.quoted
    return "".join(f" --{k} {v}" for k, v in (
        ("title", q(title) if clean(title) else None), ("kind", q(kind) if kind else None), ("front", clean(front_id)),
        ("status", q(status) if status else None), ("file", q(_whole(con, file_path)) if file_path else None),
        ("file-no", str(int(file_no)) if file_no is not None else None), ("label", q(label) if clean(label) else None),
        ("note", q(note) if clean(note) else None)) if v)


def _his_yes(draft_id: str, old_status: str, status, new_file, command: str) -> None:
    """Refuse a change that records what Andy did with a paper, or changes it, unless he said yes (the caller checks ticked).
    status: the status asked for, or None. new_file: the file number the status would then be about, or None."""
    becomes = status or old_status
    if status is not None and status != old_status and status in HIS:
        clause = f"Marking {draft_id} {status} records that he {status} it"
    elif status is not None and status != old_status and old_status in HIS:
        clause = f"Taking '{old_status}' off {draft_id} changes what the record says he did with it"
    elif new_file is not None and becomes in HIS:
        clause = (f"{draft_id} is marked {becomes}, so making another file the one it's about records that file as the one he "
                  f"{becomes} (a version made after that is usually a new paper: record it with add_draft)")
    else:
        return
    sight.not_his_yet(clause, draft_id, command)


def _off_its_front(draft_id: str, old_front, new_front, command: str) -> None:
    """Refuse moving a draft to another front unless Andy said yes (the caller checks ticked): a draft has one front, so the
    move takes it off the one it's on, and nothing leaves his sight without his yes (sight.RULE). A draft on no front goes on
    one freely."""
    if old_front and new_front and new_front != old_front:
        sight.refuse(f"Moving it to {new_front}", draft_id, command, f"takes {draft_id} off {old_front}")


def _front(con, front_id):
    if not front_id:
        return None
    f = con.execute("SELECT kind FROM fronts WHERE front_id = ?", (front_id,)).fetchone()
    if not f or f["kind"] != "front":
        raise ArepoError(f"{front_id} isn't a front. 'arepo fronts' lists them.")
    return front_id


def _safe(name: str) -> str:
    return re.sub(r"[^\w .,()&'-]+", "_", name).strip(" ._")[:80] or "draft"


def _index(con, draft_id) -> None:
    d = lanes.get(con, DRAFT, draft_id)
    files = " ".join(f"{r['label'] or ''} {os.path.basename(r['file_path'])}" for r in
                     con.execute("SELECT label, file_path FROM draft_files WHERE draft_id = ? ORDER BY file_no", (draft_id,)))
    lanes.index(con, "draft", draft_id, d["title"], f"{d['kind']} {d['status']} {files}")


def _database_files(con) -> set:
    """The case database and the files SQLite keeps beside it while it works."""
    for r in con.execute("PRAGMA database_list"):
        if r[1] == "main" and r[2]:
            db = os.path.realpath(r[2])
            return {db, db + "-wal", db + "-shm", db + "-journal"}
    return set()


def _as_kept(folder: str, real: str) -> str:
    """How a file inside the case folder is recorded: its place in the folder, so the folder can move."""
    return os.path.relpath(real, folder).replace(os.sep, "/")


def on_disk(con, kept_path: str) -> str:
    """Where a recorded draft file is now: its place in the case folder, wherever the folder is."""
    return os.path.join(case_folder(con), *kept_path.split("/")) if not os.path.isabs(kept_path) else kept_path


def kept_file_sha(con, kept_path: str):
    """A recorded draft file's fingerprint as it is on disk now; None if it isn't there (a shortcut doesn't count)."""
    full = on_disk(con, kept_path)
    return sha256_file(full) if os.path.isfile(full) and not os.path.islink(full) else None


def locate(con, src: str, allow_outside: bool):
    """(the file's real place, its place in the case folder or None when it's outside). A relative path is read from the case
    folder: the plug and Hermes can run from anywhere. (At the command line a person's relative path is made whole first, from
    the folder they're in.) For the AI, a file outside the case folder is refused with the same words whether or not it exists,
    so nothing about the rest of the machine is given away."""
    folder = case_folder(con)
    given = os.path.expanduser((src or "").strip())
    if not given:
        raise ArepoError("Say which file.")
    path = given if os.path.isabs(given) else os.path.join(folder, given)
    real = os.path.realpath(path)
    inside = real.startswith(folder + os.sep)
    if not inside and not allow_outside:
        raise ArepoError(f"{given} isn't in the case folder ({folder}). Save it there first; a person can also copy it in with 'arepo draft-file'.")
    if real in _database_files(con):
        raise ArepoError(f"{given} is the case database itself; it can't be recorded as a draft.")
    if os.path.islink(path):
        raise ArepoError(f"{given} is a shortcut (a link to another file). Record the real file instead.")
    if not os.path.isfile(real):
        raise ArepoError(f"There's no file at {given}.")
    return real, (_as_kept(folder, real) if inside else None)


def _recorded_at(con, kept_path: str):
    return con.execute("SELECT draft_id, file_no FROM draft_files WHERE file_path = ?", (kept_path,)).fetchone()


def _copy_in(con, draft_id: str, title: str, real: str, sha: str, copies: list) -> str:
    """Copy a file from outside into the case folder's 'Drafts and filings', under a name nothing else has (never over anything,
    and never where a recorded file once sat). Each copy, and each folder made for one, goes on copies, so a run that stops
    can take back what it made and nothing else."""
    folder = case_folder(con)
    dest_dir = os.path.join(folder, FOLDER, _safe(f"{draft_id} {title}"))
    confined(con, os.path.join(dest_dir, "x"))
    for d in (os.path.dirname(dest_dir), dest_dir):
        if not os.path.isdir(d):
            os.mkdir(d)
            copies.append((d, None))
    base, ext = os.path.splitext(os.path.basename(real))
    for k in range(1, 10000):
        dest = os.path.join(dest_dir, base + ext if k == 1 else f"{base} ({k}){ext}")
        if os.path.lexists(dest) or _recorded_at(con, _as_kept(folder, dest)):
            continue
        try:
            out = open(dest, "xb")
        except FileExistsError:
            continue
        try:
            with out, open(real, "rb") as f:
                shutil.copyfileobj(f, out)
        except BaseException:
            os.remove(dest)          # made by this call a moment ago, exclusively; half a copy is never left behind
            raise
        copied = sha256_file(dest)
        copies.append((dest, copied))
        shutil.copystat(real, dest)
        if copied != sha:
            raise ArepoError(f"The copy of {real} doesn't match the original, so it wasn't kept. Check the disk and try again.")
        return _as_kept(folder, dest)
    raise ArepoError(f"Too many files called {base}{ext} in {dest_dir}. Rename the file and try again.")


def take_back(copies: list) -> None:
    """Remove what a run that stopped had copied in: only files it made itself, each first checked to be byte for byte what
    it wrote, then any folder it made, if that's now empty. Nothing that was there before is touched."""
    for path, sha in reversed(copies):
        try:
            if sha is None:
                os.rmdir(path)
            elif os.path.isfile(path) and not os.path.islink(path) and sha256_file(path) == sha:
                os.remove(path)
        except OSError:
            pass
    copies.clear()


def _own_folder(draft_id: str, kept: str) -> bool:
    """Is this place already one of the draft's own kept copies ('Drafts and filings/DR3 …/…')?"""
    parts = kept.split("/")
    return len(parts) >= 3 and parts[0] == FOLDER and parts[1].startswith(f"{draft_id} ")


def _record_file(con, draft_id, title, src, who, label, note, allow_outside, copies):
    real, kept = locate(con, src, allow_outside)
    sha = sha256_file(real)
    same = con.execute("SELECT file_no FROM draft_files WHERE draft_id = ? AND sha256 = ?", (draft_id, sha)).fetchone()
    if same:
        raise ArepoError(f"That exact file is already recorded as file {same[0]} of {draft_id}. Nothing was added.")
    source = kept
    if kept is not None and _own_folder(draft_id, kept):
        was = _recorded_at(con, kept)
        if was:
            raise ArepoError(f"{kept} is already recorded as {was[0]} file {was[1]}. A new version is a new file: save it under a new name "
                             "(with v2 in it, say) and record that one. If the recorded one was saved over, put it back from a backup.")
        copied = False
    else:
        # Every recorded version is kept as its own copy in 'Drafts and filings', so editing or saving over the working file
        # can never lose a version the record holds (Andy, 10 November 2026). The working file stays where it is.
        kept = _copy_in(con, draft_id, title, real, sha, copies)
        copied = True
    file_no = 1 + (con.execute("SELECT max(file_no) FROM draft_files WHERE draft_id = ?", (draft_id,)).fetchone()[0] or 0)
    con.execute("INSERT INTO draft_files(draft_id, file_no, label, file_path, sha256, bytes, added_at, added_by, note) VALUES (?,?,?,?,?,?,?,?,?)",
                (draft_id, file_no, clean(label), kept, sha, os.path.getsize(real), now(), who, clean(note)))
    row = con.execute("SELECT * FROM draft_files WHERE draft_id = ? AND file_no = ?", (draft_id, file_no)).fetchone()
    audit(con, who, "draft-file", draft_id, {"file_no": file_no, "file_sha256": sha, "sha256": lanes.file_sha(row),
                                             "stamp": lanes.file_stamp(row), "copied_in": copied, "from": source})
    return file_no, kept


def add_draft(con: sqlite3.Connection, *, title: str, who: str, kind: str = "not sorted", status: str = "draft", front_id=None,
              file_path=None, label=None, came_from=None, why: str = "filed", note=None, allow_outside: bool = False,
              commit: bool = True, _copies: list = None, ticked: bool = False) -> dict:
    """Start a draft (a motion, letter, stipulation, pleading, discovery set ...), optionally with its first file.
    _copies: a list owned by a caller doing several at once, which then takes back the copies itself if it stops.
    A paper recorded as sent, served or filed says what Andy did, so that needs his yes (ticked)."""
    kind = (kind or "not sorted").strip().lower()
    status = (status or "draft").strip().lower()
    _check(kind, status)
    title, who = (title or "").strip(), (who or "").strip()
    if not title:
        raise ArepoError("A draft needs a title, e.g. 'Motion for leave to file the SAC'.")
    if not who:
        raise ArepoError("Say who is recording the draft: a person's name, or the AI's.")
    if status in HIS and not ticked:
        sight.not_his_yet(f"Recording a paper as {status} records that he {status} it", f"the draft '{title}'",
                          "arepo draft-add" + _flags(con, title=title, kind=kind, status=status, front_id=front_id, file_path=file_path,
                                                     label=label, note=note) + f" --who \"Andy\" --why {sight.quoted(why)}")
    copies = [] if _copies is None else _copies
    begin_write(con)
    try:
        fid = _front(con, clean(front_id))
        did = next_id(con, "drafts", "draft_id", "DR")
        lanes.insert(con, DRAFT, did, {"title": title, "kind": kind, "front_id": fid, "status": status,
                                       "current_file": 1 if file_path else None, "came_from": clean(came_from)},
                     who=who, why=(why or "").strip() or "filed")
        path = None
        if file_path:
            _, path = _record_file(con, did, title, file_path, who, label, note, allow_outside, copies)
        _index(con, did)
        if commit:
            con.commit()
        return {"draft_id": did, "file": path, "message": f"Recorded {did} ({kind}, {status})" + (f" with its file at {path} in the case folder" if path else "") + "."}
    except Exception:
        if commit:
            con.rollback()
        if _copies is None:
            take_back(copies)
        raise


def add_draft_file(con: sqlite3.Connection, draft_id: str, *, file_path: str, who: str, why: str, label=None, status=None,
                   kind=None, front_id=None, title=None, note=None, allow_outside: bool = False, commit: bool = True,
                   _copies: list = None, ticked: bool = False) -> dict:
    """Record a new version of a draft as a new file and make it the one the draft's status is about, with any change of
    status, kind, front or title in the same new version of the draft. On a paper marked sent, served or filed, or one
    being marked so, that records what Andy did, so it needs his yes (ticked); so does moving the draft to another front."""
    who, why = lanes.who_why(who, why, "recording the file")
    refuse_if_hidden(con, draft_id)
    status = status.strip().lower() if status else None
    kind = kind.strip().lower() if kind else None
    _check(kind, status)
    copies = [] if _copies is None else _copies
    begin_write(con)
    try:
        d = lanes.must_get(con, DRAFT, draft_id, LOOKS_LIKE)
        fid = _front(con, clean(front_id))
        if not ticked:
            command = (f"arepo draft-file {draft_id}" + _flags(con, file_path=file_path, label=label, status=status, kind=kind,
                                                               front_id=front_id, title=title, note=note)
                       + f" --who \"Andy\" --why {sight.quoted(why)}")
            _his_yes(draft_id, d["status"], status, "new", command)
            _off_its_front(draft_id, d["front_id"], fid, command)
        file_no, path = _record_file(con, draft_id, d["title"], file_path, who, label, note, allow_outside, copies)
        lanes.update(con, DRAFT, draft_id, {"current_file": file_no, "status": status, "kind": kind, "front_id": fid,
                                            "title": clean(title)}, who=who, why=why)
        _index(con, draft_id)
        if commit:
            con.commit()
        row = lanes.get(con, DRAFT, draft_id)
        return {"draft_id": draft_id, "file_no": file_no, "file": path, "status": row["status"],
                "message": f"{draft_id} file {file_no}{' (' + label + ')' if label else ''} recorded at {path} in the case folder; "
                           f"status {row['status']}."}
    except Exception:
        if commit:
            con.rollback()
        if _copies is None:
            take_back(copies)
        raise


def update_draft(con: sqlite3.Connection, draft_id: str, *, who: str, why: str, title=None, kind=None, front_id=None, status=None,
                 current_file=None, commit: bool = True, ticked: bool = False) -> dict:
    """Change a draft by adding a version: its status (with the date in the reason), kind, front, title, or which file it's about.
    Marking it sent, served or filed, taking that off, or changing which file such a paper is about records what Andy did, so
    those need his yes (ticked); so does moving it to another front, which takes it off the one it's on."""
    who, why = lanes.who_why(who, why, "changing the draft")
    refuse_if_hidden(con, draft_id)
    kind = kind.strip().lower() if kind else None
    status = status.strip().lower() if status else None
    _check(kind, status)
    begin_write(con)
    try:
        d = lanes.must_get(con, DRAFT, draft_id, LOOKS_LIKE)
        if current_file is not None and not con.execute("SELECT 1 FROM draft_files WHERE draft_id = ? AND file_no = ?",
                                                        (draft_id, int(current_file))).fetchone():
            raise ArepoError(f"{draft_id} has no file {current_file}.")
        fid = _front(con, clean(front_id))
        if not ticked:
            moved = int(current_file) if current_file is not None and int(current_file) != d["current_file"] else None
            command = (f"arepo draft-edit {draft_id}" + _flags(con, status=status, file_no=current_file, kind=kind, front_id=front_id, title=title)
                       + f" --who \"Andy\" --why {sight.quoted(why)}")
            _his_yes(draft_id, d["status"], status, moved, command)
            _off_its_front(draft_id, d["front_id"], fid, command)
        changes = {"title": clean(title), "kind": kind, "status": status, "front_id": fid,
                   "current_file": int(current_file) if current_file is not None else None}
        version = lanes.update(con, DRAFT, draft_id, changes, who=who, why=why)
        if not version:
            raise ArepoError(f"Nothing to change in {draft_id}.")
        _index(con, draft_id)
        if commit:
            con.commit()
        row = lanes.get(con, DRAFT, draft_id)
        return {"draft_id": draft_id, "version": version, "status": row["status"],
                "message": f"{draft_id} is now version {version}: {row['kind']}, {row['status']}"
                           + (f", on {row['front_id']}" if row["front_id"] else "") + ". Every earlier version is kept."}
    except Exception:
        if commit:
            con.rollback()
        raise


def open_draft(con: sqlite3.Connection, draft_id: str, history: bool = False) -> dict:
    d = lanes.must_get(con, DRAFT, draft_id, LOOKS_LIKE)
    out = {k: d[k] for k in d.keys()}
    out["what_this_is"] = WHAT_THIS_IS
    out["files"] = [{**dict(r), "on_disk": on_disk(con, r["file_path"])} for r in con.execute(
        "SELECT file_no, label, file_path, sha256, bytes, added_at, added_by, note FROM draft_files WHERE draft_id = ? ORDER BY file_no", (draft_id,))]
    out["versions"] = lanes.versions(con, DRAFT, draft_id, history)
    from .tables.authorities import draft_page      # the authorities it relies on, and a WARNING for any nobody has checked (never a refusal)
    out.update(draft_page(con, draft_id))
    if d["status"] == "not sorted" or d["kind"] == "not sorted":
        out["note"] = "Not sorted yet: say what kind of paper it is and what happened to it (draft, sent, served or filed)."
    return out


def list_drafts(con: sqlite3.Connection, status=None, front=None) -> dict:
    sql = ("SELECT d.draft_id, d.title, d.kind, d.status, d.front_id, d.current_file, d.changed_at, "
           "(SELECT count(*) FROM draft_files f WHERE f.draft_id = d.draft_id) AS files FROM drafts d WHERE " + not_hidden("d.draft_id"))
    args = []
    if status:
        _check(None, status.strip().lower())
        sql += " AND d.status = ?"; args.append(status.strip().lower())
    if front:
        sql += " AND d.front_id = ?"; args.append(front)
    rows = [dict(r) for r in con.execute(sql + " ORDER BY CAST(substr(d.draft_id, 3) AS INTEGER)", args)]
    counts = {s: c for s, c in con.execute("SELECT status, count(*) FROM drafts WHERE " + not_hidden("draft_id") + " GROUP BY status")}
    return {"counts": counts, "drafts": rows, "note": "Drafts and filings, each with every version kept. Open one to see its files and history."}


# --------------------------------------------------------------------------- seeding from folders of existing drafts
_VERSION = re.compile(r"(?:^|[ _-])(v\d+(?:[._]\d+)*[a-z]?)(?=$|[ _.-])", re.I)
_DATE = re.compile(r"(?:^|[ _-])((?:19|20)\d{2}[-_]?\d{2}[-_]?\d{2})(?=$|[ _.-])")
_NOISE = re.compile(r"(?:^|[ _-])(final|master|copy|\(\d+\)|\d)(?=$|[ _.-])", re.I)


def stem(file_name: str):
    """(a name shared by every version of the same paper, the version or date that tells them apart).
    'STIP_v6C_2026-09-28.txt' -> ('stip', 'v6C 2026-09-28')."""
    base = os.path.splitext(os.path.basename(file_name))[0]
    label = [m.group(1) for m in _VERSION.finditer(base)] + [m.group(1) for m in _DATE.finditer(base)]
    s = _VERSION.sub(" ", base)
    s = _DATE.sub(" ", s)
    s = _NOISE.sub(" ", s)
    s = re.sub(r"[_\- ]+", " ", s).strip().lower()
    return (s or base.lower()), " ".join(label)


def plan_from_folder(folder: str, out_csv: str) -> dict:
    """Write a plan for seeding drafts from a folder of existing papers: one row per file, grouped into drafts by a shared name.
    Kind, front and status are left blank for a person to fill in; blank means 'not sorted'. Nothing is recorded."""
    folder = os.path.abspath(folder)
    if not os.path.isdir(folder):
        raise ArepoError(f"There's no folder at {folder}.")
    if os.path.exists(out_csv):
        raise ArepoError(f"{out_csv} already exists. Pick a new name so nothing is overwritten.")
    rows = []
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for fn in sorted(filenames):
            p = os.path.join(dirpath, fn)
            if fn.startswith(".") or os.path.islink(p) or os.path.splitext(fn)[1].lower() not in DOC_TYPES:
                continue
            title, label = stem(fn)
            rows.append({"file": p, "draft": title, "kind": "", "front": "", "label": label, "status": "", "why": ""})
    rows.sort(key=lambda r: (r["draft"], r["label"], r["file"]))
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["file", "draft", "kind", "front", "label", "status", "why"])
        w.writeheader()
        w.writerows(rows)
    return {"files": len(rows), "drafts": len({r["draft"] for r in rows}), "plan": out_csv}


def seed_from_plan(con: sqlite3.Connection, plan_csv: str, *, who: str, dry_run: bool = False, ticked: bool = False) -> dict:
    """Record drafts from a plan (see plan_from_folder): rows with the same 'draft' name become one draft, in the order given,
    each row a file (a version). Files outside the case folder are copied into its 'Drafts and filings' folder; nothing is
    overwritten. A blank kind, status or front means 'not sorted' or none. All in one go: the dry run makes every check the
    real run makes, and if any row is wrong nothing is recorded. If the run stops partway (a full disk, say), nothing is
    recorded and only the copies this run made are taken back."""
    who = (who or "").strip()
    if not who:
        raise ArepoError("Say who is seeding the drafts.")
    with open(plan_csv, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    need = {"file", "draft"}
    if not rows or not need <= set(rows[0]):
        raise ArepoError("The plan needs at least the columns 'file' and 'draft' (make one with 'arepo drafts-plan').")
    fronts = {r["front_id"]: r["front_id"] for r in con.execute("SELECT front_id FROM fronts WHERE kind = 'front'")}
    fronts.update({r["title"].strip().lower(): r["front_id"] for r in con.execute("SELECT front_id, title FROM fronts WHERE kind = 'front'")})
    groups, problems, seen, shas = {}, [], {}, {}
    for i, r in enumerate(rows, start=2):
        name = (r.get("draft") or "").strip()
        path = os.path.abspath(os.path.expanduser((r.get("file") or "").strip()))
        kind = (r.get("kind") or "").strip().lower() or "not sorted"
        status = (r.get("status") or "").strip().lower() or "not sorted"
        front = (r.get("front") or "").strip()
        if not name:
            problems.append(f"row {i}: no draft name")
        try:
            real, kept = locate(con, path, allow_outside=True)
        except ArepoError as e:
            problems.append(f"row {i}: {e}")
        else:
            sha = sha256_file(real)
            was = _recorded_at(con, kept) if kept else None
            if was:
                problems.append(f"row {i}: {kept} is already recorded as {was[0]} file {was[1]}")
            if real in seen:
                problems.append(f"row {i} lists the same file as row {seen[real]}")
            elif (name, sha) in shas:
                problems.append(f"rows {shas[(name, sha)]} and {i} are identical files (the same bytes), so they can't be two versions "
                                "of one paper; drop one")
            seen.setdefault(real, i)
            shas.setdefault((name, sha), i)
        if kind not in KINDS:
            problems.append(f"row {i}: kind '{kind}' (use one of: {', '.join(KINDS)})")
        if status not in STATUSES:
            problems.append(f"row {i}: status '{status}' (use one of: {', '.join(STATUSES)})")
        fid = fronts.get(front) or fronts.get(front.lower()) if front else None
        if front and not fid:
            problems.append(f"row {i}: no front called '{front}'")
        groups.setdefault(name, []).append({"path": path, "kind": kind, "status": status, "front": fid,
                                            "label": (r.get("label") or "").strip(), "why": (r.get("why") or "").strip(), "row": i})
    if problems:
        raise ArepoError("The plan has problems, so nothing was recorded: " + "; ".join(problems[:8]) + ("; and more" if len(problems) > 8 else "") + ".")
    report = {"drafts": len(groups), "files": len(rows), "dry_run": dry_run}
    if dry_run:
        return report
    if not ticked and any(f["status"] in HIS for files in groups.values() for f in files):
        sight.not_his_yet("The plan marks papers sent, served or filed, which records that he did that", os.path.basename(plan_csv),
                          f"arepo drafts-seed --plan {sight.quoted(os.path.abspath(plan_csv))} --who \"Andy\"")
    copies, made = [], []
    begin_write(con)
    try:
        for name, files in groups.items():
            first = files[0]
            res = add_draft(con, title=name, who=who, kind=first["kind"], status=first["status"], front_id=first["front"],
                            file_path=first["path"], label=first["label"], why=first["why"] or f"seeded from {os.path.basename(plan_csv)}",
                            allow_outside=True, commit=False, came_from=f"seeded from {os.path.basename(plan_csv)}, row {first['row']}",
                            _copies=copies, ticked=ticked)
            made.append(res["draft_id"])
            for f in files[1:]:
                add_draft_file(con, res["draft_id"], file_path=f["path"], who=who, label=f["label"], status=f["status"],
                               why=f["why"] or f"seeded from {os.path.basename(plan_csv)}, row {f['row']}", allow_outside=True, commit=False,
                               _copies=copies, ticked=ticked)
        con.commit()
    except BaseException:
        con.rollback()
        take_back(copies)       # only the copies this run made, each checked first; a person's own files are never touched
        raise
    report["made"] = made
    return report
