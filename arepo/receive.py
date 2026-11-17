"""Taking in a backup or a delivery of files.

Every file in the delivery folder, and every file inside its zips, is fingerprinted (sha256) and matched against
the case folder and the record. Files the case folder doesn't have are copied into one new folder inside it.
Everything is listed in a plain-English manifest, kept in the record as received_files.
Nothing in the delivery folder is changed. Nothing already in the case folder is touched or overwritten."""
from __future__ import annotations

import csv
import fnmatch
import hashlib
import json
import os
import re
import shutil
import zipfile
from collections import Counter

from .db import ArepoError, audit, begin_write, connect, get_meta, next_id, now, set_meta, sha256_file
from .hidden import not_hidden
from .prints import vouch
from .record import raise_item

STAGING_MARK = ".arepo-incoming"
STAGING_LEDGER = ".arepo-copies"     # each copy Arepo made in a holding folder, with its fingerprint, as it was made
BY_NAME = "name, not yet confirmed"

ALREADY_HERE = "already in the case folder"
SAME_IN_BATCH = "same as another file in this delivery"
COPIED_RECORD = "copied in: in the record but missing from the case folder"
COPIED_VERSION = "copied in: same name as a case-folder file, different contents"
COPIED_NEW = "copied in: new to the case folder"
LEFT_ALONE = "left where it is: you said to leave files like this"
ZIP_COPIED = "copied in: a zip holding files the case folder doesn't have"
ZIP_COVERED = "not copied: a zip whose contents are all here already"
ZIP_BAD = "not opened: the zip couldn't be read"
MEMBER_NEW = "inside a zip: new to the case folder"
MEMBER_RECORD = "inside a zip: in the record but missing from the case folder"
MEMBER_VERSION = "inside a zip: same name as a case-folder file, different contents"
COPY_OUTCOMES = (COPIED_RECORD, COPIED_VERSION, COPIED_NEW, ZIP_COPIED)
MEMBER_NEEDS = (MEMBER_NEW, MEMBER_RECORD, MEMBER_VERSION)


def _sha_stream(f) -> str:
    h = hashlib.sha256()
    for chunk in iter(lambda: f.read(1 << 20), b""):
        h.update(chunk)
    return h.hexdigest()


def name_key(name: str) -> str:
    """A file name with case, spaces and punctuation flattened, so 'Apt 403 Lease—1_1_2022.pdf' meets 'Apt_403_Lease_1_1_2022.pdf'."""
    return re.sub(r"[^a-z0-9]+", "_", os.path.basename(name).lower()).strip("_")


def _index_folder(root: str, skip: set):
    """(sha256 -> paths, name key -> paths), paths relative to root, for every file under root except the skipped paths."""
    by_sha, by_name = {}, {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if os.path.join(dirpath, d) not in skip and d != ".git")
        for fn in sorted(filenames):
            p = os.path.join(dirpath, fn)
            if p in skip or os.path.islink(p):
                continue
            rel = os.path.relpath(p, root)
            by_sha.setdefault(sha256_file(p), []).append(rel)
            by_name.setdefault(name_key(fn), []).append(rel)
    return by_sha, by_name


def _copy_new(src: str, dst: str, want_sha: str) -> str:
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    base, ext = os.path.splitext(dst)
    k = 2
    while os.path.exists(dst):
        dst = f"{base} ({k}){ext}"
        k += 1
    shutil.copy2(src, dst)
    if sha256_file(dst) != want_sha:
        raise ArepoError(f"The copy of {src} doesn't match the original. Nothing else was copied after it; check the disk and run again.")
    return dst


def _note_copy(staging: str, path: str) -> None:
    """Write down one file Arepo made in a holding folder, so taking it back later can't touch anything else."""
    with open(os.path.join(staging, STAGING_LEDGER), "a", encoding="utf-8") as f:
        f.write(f"{sha256_file(path)}\t{os.path.relpath(path, staging)}\n")


def _take_back(staging: str) -> None:
    """Take back what a stopped intake left in its holding folder: only the files Arepo wrote down as its own copies, each
    still with the fingerprint it had (the outside review's B26). Anything else there stops it, and nothing is removed."""
    made = {}
    ledger = os.path.join(staging, STAGING_LEDGER)
    if os.path.exists(ledger):
        with open(ledger, encoding="utf-8") as f:
            for line in f:
                sha, _, rel = line.rstrip("\n").partition("\t")
                if rel:
                    made[os.path.normpath(rel)] = sha
    theirs, ours = [], []
    for dirpath, dirnames, filenames in os.walk(staging):
        for d in dirnames:
            if os.path.islink(os.path.join(dirpath, d)):
                theirs.append(os.path.relpath(os.path.join(dirpath, d), staging))
        for fn in filenames:
            p = os.path.join(dirpath, fn)
            rel = os.path.normpath(os.path.relpath(p, staging))
            if rel in (STAGING_MARK, STAGING_LEDGER):
                continue
            if os.path.islink(p) or made.get(rel) != sha256_file(p):
                theirs.append(rel)
            else:
                ours.append(p)
    if theirs:
        raise ArepoError(f"{staging} holds {len(theirs)} file{'s' if len(theirs) != 1 else ''} Arepo didn't copy there, or that changed "
                         f"since ({', '.join(sorted(theirs)[:5])}{' and more' if len(theirs) > 5 else ''}). Nothing was removed. "
                         "Move them somewhere safe, then run again.")
    for p in ours:
        os.remove(p)
    for name in (STAGING_LEDGER, STAGING_MARK):
        if os.path.exists(os.path.join(staging, name)):
            os.remove(os.path.join(staging, name))
    for dirpath, _, _ in sorted(os.walk(staging), key=lambda w: -len(w[0])):
        os.rmdir(dirpath)          # empty by now; one that isn't stops here, with nothing of anyone's lost


def receive(db_path: str, src: str, case_folder: str, *, batch: str, keep_in: str, leave=(), who: str = "importer",
            dry_run: bool = False) -> dict:
    src, case_folder = os.path.abspath(src), os.path.abspath(case_folder)
    if not os.path.isdir(src):
        raise ArepoError(f"There's no folder at {src}.")
    if not os.path.isdir(case_folder):
        raise ArepoError(f"There's no case folder at {case_folder}.")
    keep_dir = os.path.join(case_folder, keep_in)
    real_case = os.path.realpath(case_folder)
    if os.path.isabs(keep_in) or os.path.commonpath([real_case, os.path.realpath(keep_dir)]) != real_case or \
            os.path.realpath(keep_dir) == real_case:
        raise ArepoError(f"Keep the delivery in a new folder inside the case folder, named from it (like Inbox/NAME), not {keep_in}.")
    if os.path.exists(keep_dir):
        raise ArepoError(f"{keep_dir} already exists. Pick a new folder name so nothing is overwritten.")
    # Copies go to a holding folder first and only take their real name once the record has been written.
    staging = keep_dir + ".incoming"
    con = connect(db_path)
    stopped = None
    if os.path.exists(staging):
        waiting = {i.get("staging"): b for b, i in _intakes(con).items() if not i.get("finished")}
        if staging in waiting:
            con.close()
            raise ArepoError(f"The intake '{waiting[staging]}' is recorded, but its files are still waiting in {staging}. Nothing is lost. "
                             f"Run: arepo finish-intake --db \"{db_path}\" --batch \"{waiting[staging]}\"")
        if os.path.exists(os.path.join(staging, STAGING_MARK)):
            # Left by an intake that stopped before the record was written. A trial run changes nothing; a real one takes
            # back only the copies Arepo made there.
            if dry_run:
                stopped = (f"{staging} was left by an intake that stopped part way. A real run takes back the copies Arepo made "
                           "there first, and stops if anything else is in it.")
            else:
                try:
                    _take_back(staging)
                except ArepoError:
                    con.close()
                    raise
        else:
            con.close()
            raise ArepoError(f"{staging} is in the way and wasn't made by Arepo. Move it, then run again.")
    if con.execute("SELECT 1 FROM received_files WHERE batch = ?", (batch,)).fetchone():
        raise ArepoError(f"A delivery called '{batch}' is already in the record. Give this one its own name.")
    db_abs = os.path.abspath(db_path)
    skip = {keep_dir, staging, db_abs, db_abs + "-wal", db_abs + "-shm", db_abs + "-journal"}
    here, here_names = _index_folder(case_folder, skip)
    record, record_names = {}, {}
    for r in con.execute("SELECT doc_id, file_name, sha256 FROM documents WHERE status = 'in record'"):
        if r["sha256"]:
            record.setdefault(r["sha256"].lower(), []).append(r["doc_id"])
        record_names.setdefault(name_key(r["file_name"]), []).append(r["doc_id"])
    t = now()

    def left(rel):
        name = os.path.basename(rel)
        return next((p for p in leave if fnmatch.fnmatch(name.lower(), p.lower()) or fnmatch.fnmatch(rel.lower(), p.lower())), None)

    rows, seen = [], {}
    plain, zips = [], []
    for dirpath, dirnames, filenames in os.walk(src):
        dirnames.sort()
        for fn in sorted(filenames):
            p = os.path.join(dirpath, fn)
            if os.path.islink(p):
                continue
            (zips if p.lower().endswith(".zip") and zipfile.is_zipfile(p) else plain).append(p)

    def place(sha, rel, size, inside=None):
        """Work out what to do with one file or zip member. Returns (outcome, matched, doc_ids).
        Fingerprints decide first. Names only match a record document whose stored fingerprint is of a converted copy."""
        key = name_key(rel)
        docs = record.get(sha) or record_names.get(key, [])
        if sha in here:
            return ALREADY_HERE, here[sha][0], docs
        if sha in seen:
            return SAME_IN_BATCH, seen[sha], docs
        seen[sha] = (inside + " → " if inside else "") + rel
        if sha in record:
            return (MEMBER_RECORD if inside else COPIED_RECORD), "record, same fingerprint: " + ", ".join(record[sha]), record[sha]
        if key in record_names and key not in here_names:
            return (MEMBER_RECORD if inside else COPIED_RECORD), "record, same name: " + ", ".join(record_names[key]), record_names[key]
        if key in here_names:
            return (MEMBER_VERSION if inside else COPIED_VERSION), here_names[key][0], docs
        return (MEMBER_NEW if inside else COPIED_NEW), None, []

    copied = []

    def ensure_staging():
        if not os.path.exists(staging):
            os.makedirs(staging)
            with open(os.path.join(staging, STAGING_MARK), "w", encoding="utf-8") as f:
                f.write("Arepo is copying files in here. If this folder is still here, the intake stopped part way and can be run again.\n")

    def stage(path, rel, sha):
        """Copy one file into the holding folder (checked against its fingerprint). Returns where it will finally sit."""
        if dry_run:
            return os.path.join(keep_dir, rel)
        ensure_staging()
        staged = _copy_new(path, os.path.join(staging, rel), sha)
        _note_copy(staging, staged)
        return os.path.join(keep_dir, os.path.relpath(staged, staging))

    for p in plain:
        rel = os.path.relpath(p, src)
        size = os.path.getsize(p)
        sha = sha256_file(p)
        pat = left(rel)
        if pat:
            rows.append(dict(source_path=rel, inside_zip=None, file_name=os.path.basename(p), bytes=size, sha256=sha,
                             outcome=LEFT_ALONE, kept_at=None, matched=None, doc_ids=[], note=f"matches '{pat}'"))
            continue
        outcome, matched, doc_ids = place(sha, rel, size)
        kept = None
        if outcome in (COPIED_RECORD, COPIED_VERSION, COPIED_NEW):
            kept = stage(p, rel, sha)
            copied.append(kept)
        rows.append(dict(source_path=rel, inside_zip=None, file_name=os.path.basename(p), bytes=size, sha256=sha,
                         outcome=outcome, kept_at=kept, matched=matched, doc_ids=doc_ids, note=None))

    for p in zips:
        rel = os.path.relpath(p, src)
        size = os.path.getsize(p)
        sha = sha256_file(p)
        pat = left(rel)
        if pat:
            rows.append(dict(source_path=rel, inside_zip=None, file_name=os.path.basename(p), bytes=size, sha256=sha,
                             outcome=LEFT_ALONE, kept_at=None, matched=None, doc_ids=[], note=f"matches '{pat}'"))
            continue
        if sha in here:
            rows.append(dict(source_path=rel, inside_zip=None, file_name=os.path.basename(p), bytes=size, sha256=sha,
                             outcome=ALREADY_HERE, kept_at=None, matched=here[sha][0], doc_ids=record.get(sha, []), note=None))
            continue
        members = []
        try:
            with zipfile.ZipFile(p) as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    with zf.open(info) as f:
                        msha = _sha_stream(f)
                    mrel = info.filename
                    mpat = left(mrel)
                    if mpat:
                        members.append(dict(source_path=mrel, inside_zip=rel, file_name=os.path.basename(mrel), bytes=info.file_size,
                                            sha256=msha, outcome=LEFT_ALONE, kept_at=None, matched=None, doc_ids=[], note=f"matches '{mpat}'"))
                        continue
                    outcome, matched, doc_ids = place(msha, mrel, info.file_size, inside=rel)
                    members.append(dict(source_path=mrel, inside_zip=rel, file_name=os.path.basename(mrel), bytes=info.file_size,
                                        sha256=msha, outcome=outcome, kept_at=None, matched=matched, doc_ids=doc_ids, note=None))
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError) as e:
            rows.append(dict(source_path=rel, inside_zip=None, file_name=os.path.basename(p), bytes=size, sha256=sha,
                             outcome=ZIP_BAD, kept_at=None, matched=None, doc_ids=[], note=str(e)[:200]))
            continue
        needs = [m for m in members if m["outcome"] in MEMBER_NEEDS]
        if needs:
            kept = stage(p, rel, sha)
            copied.append(kept)
            for m in needs:
                m["kept_at"] = kept + " → " + m["source_path"]
            rows.append(dict(source_path=rel, inside_zip=None, file_name=os.path.basename(p), bytes=size, sha256=sha,
                             outcome=ZIP_COPIED, kept_at=kept, matched=None, doc_ids=[],
                             note=f"{len(needs)} of {len(members)} files inside are new to the case folder"))
        else:
            rows.append(dict(source_path=rel, inside_zip=None, file_name=os.path.basename(p), bytes=size, sha256=sha,
                             outcome=ZIP_COVERED, kept_at=None, matched=None, doc_ids=[], note=f"{len(members)} files inside"))
        rows.extend(members)

    counts = Counter(r["outcome"] for r in rows)
    all_docs = [r[0] for r in con.execute("SELECT doc_id FROM documents WHERE status = 'in record' AND " + not_hidden("doc_id") + " ORDER BY doc_id")]   # R101: not what is out of view
    path_sha = {p: s for s, ps in here.items() for p in ps}
    have = {}   # record document -> (path in the case folder, how it was matched)
    for sha, ds in record.items():
        if sha in here:
            for d in ds:
                have.setdefault(d, (here[sha][0], "fingerprint"))
    for key, ds in record_names.items():
        if key in here_names:
            for d in ds:
                have.setdefault(d, (here_names[key][0], BY_NAME))
    have_how = Counter("same fingerprint" if how == "fingerprint" else "same name" for _, how in have.values())
    found_docs = {d for r in rows if r["outcome"] in (COPIED_RECORD, MEMBER_RECORD) for d in r["doc_ids"]} - set(have)
    missing_docs = [d for d in all_docs if d not in have and d not in found_docs]
    report = {"batch": batch, "delivery_folder": src, "case_folder": case_folder, "kept_in": keep_dir, "files_seen": len(rows),
              "outcomes": dict(counts), "copied": len(copied), "bytes_copied": sum(r["bytes"] or 0 for r in rows if r["outcome"] in COPY_OUTCOMES),
              "record_documents": len(all_docs), "record_documents_in_case_folder": len(have), "matched_how": dict(have_how),
              "record_documents_found_in_delivery": len(found_docs), "record_documents_found_nowhere": len(missing_docs),
              "dry_run": dry_run}
    if dry_run:
        con.close()
        report["rows"] = rows
        if stopped:
            report["left_by_a_stopped_intake"] = stopped
        return report

    committed = False
    try:
        begin_write(con)
        by_name_now, touched = set(), set()
        for r in rows:
            fid = next_id(con, "received_files", "file_id", "RF", 5)
            doc_id = r["doc_ids"][0] if r["doc_ids"] else None
            if r["outcome"] in (COPIED_NEW, COPIED_VERSION, ZIP_COPIED):
                doc_id = next_id(con, "documents", "doc_id", "DOC", 4)
                case_id = con.execute("SELECT case_id FROM cases LIMIT 1").fetchone()[0]
                con.execute("INSERT INTO documents(doc_id, case_id, file_name, file_path, sha256, container_type, source_location, page_total, added_at, "
                            "legacy_ref, status, held_at, held_sha256, held_how) VALUES (?,?,?,?,?,?,?,NULL,?,NULL,'received',?,?,'copied in')",
                            (doc_id, case_id, r["file_name"], r["kept_at"], r["sha256"], os.path.splitext(r["file_name"])[1].lstrip(".").lower() or None,
                             f"{batch}: {r['source_path']}", t, r["kept_at"], r["sha256"]))
                touched.add(doc_id)
            elif r["outcome"] in (COPIED_RECORD, MEMBER_RECORD) and r["kept_at"]:
                how = BY_NAME if (r["matched"] or "").startswith("record, same name") else "fingerprint"
                for d in r["doc_ids"]:
                    n = con.execute("UPDATE documents SET held_at = ?, held_sha256 = ?, held_how = ? WHERE held_at IS NULL AND doc_id = ?",
                                    (r["kept_at"], r["sha256"], how, d)).rowcount
                    if n:
                        touched.add(d)
                    if n and how == BY_NAME:
                        by_name_now.add(d)
            con.execute("INSERT INTO received_files(file_id, batch, source_path, inside_zip, file_name, bytes, sha256, received_at, outcome, kept_at, matched, doc_id, note) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (fid, batch, r["source_path"], r["inside_zip"], r["file_name"], r["bytes"], r["sha256"], t, r["outcome"], r["kept_at"],
                         r["matched"], doc_id, r["note"]))
        # Record documents already sitting in the case folder: note where, with that file's own fingerprint.
        for d, (rel, how) in have.items():
            n = con.execute("UPDATE documents SET held_at = ?, held_sha256 = ?, held_how = ? WHERE held_at IS NULL AND doc_id = ?",
                            (os.path.join(case_folder, rel), path_sha[rel], how, d)).rowcount
            if n:
                touched.add(d)
            if n and how == BY_NAME:
                by_name_now.add(d)
        items = []
        if by_name_now:
            items.append(raise_item(con, f"{len(by_name_now)} record documents were located by name only, because the old record's fingerprints are of "
                                         "converted copies. Confirm they're the right files; until then the record treats them as unconfirmed.",
                                    who=who, area="files"))
        if counts.get(LEFT_ALONE):
            names = sorted({r["file_name"] for r in rows if r["outcome"] == LEFT_ALONE})
            items.append(raise_item(con, f"{counts[LEFT_ALONE]} files in '{batch}' match what you said to leave ({', '.join(names[:4])}"
                                         f"{' and more' if len(names) > 4 else ''}). They were not copied. Decide where they belong.", who=who, area="files"))
        if copied:
            items.append(raise_item(con, f"{len(copied)} files from '{batch}' were copied into {keep_in} and wait to be looked at (intake).", who=who, area="files"))
        if missing_docs:
            names = [con.execute("SELECT file_name FROM documents WHERE doc_id = ?", (d,)).fetchone()[0] for d in missing_docs]
            items.append(raise_item(con, f"{len(missing_docs)} documents in the record aren't in the case folder or in '{batch}' "
                                         f"(for example {', '.join(names[:3])}). Keep looking, or mark them as gone. The full list is in the manifest.",
                                    who=who, area="files"))
        if counts.get(ZIP_BAD):
            items.append(raise_item(con, f"{counts[ZIP_BAD]} zips in '{batch}' couldn't be opened. See the manifest.", who=who, area="files"))
        report["open_items_raised"] = items
        report["located_by_name_only"] = len(by_name_now)
        ensure_staging()
        staged_manifest = _write_manifest(con, staging, batch, report, rows, missing_docs)
        for name in ("MANIFEST.csv", "MANIFEST.md"):
            _note_copy(staging, os.path.join(staging, name))
        report["manifest"] = os.path.join(keep_dir, "MANIFEST.md")
        vouch(con, [("document", d) for d in touched], who, "receive", batch,
              {k: report[k] for k in ("files_seen", "outcomes", "copied", "record_documents_found_nowhere")}
              | {"manifest_sha256": sha256_file(staged_manifest)})
        intake = {"keep_dir": keep_dir, "staging": staging, "finished": False}
        set_meta(con, f"intake:{batch}", json.dumps(intake, ensure_ascii=False))
        con.commit()
        committed = True
        _move_into_place(staging, keep_dir)
        begin_write(con)
        set_meta(con, f"intake:{batch}", json.dumps(intake | {"finished": True}, ensure_ascii=False))
        con.commit()
    except Exception as e:
        if not committed:
            con.rollback()
            if os.path.exists(os.path.join(staging, STAGING_MARK)):
                try:
                    _take_back(staging)
                except (ArepoError, OSError):
                    pass             # left as it is; the next run says what's in the way
            raise
        raise ArepoError(f"'{batch}' is recorded, but its files couldn't be moved from {staging} into {keep_dir} ({e}). Nothing is lost. "
                         f"Run: arepo finish-intake --db \"{db_path}\" --batch \"{batch}\"") from e
    finally:
        con.close()
    return report


def _intakes(con) -> dict:
    """Every intake the record knows, by batch name: where its files go, where they wait, and whether that finished."""
    return {k[len("intake:"):]: json.loads(v) for k, v in con.execute("SELECT key, value FROM meta WHERE key LIKE 'intake:%'")}


def _move_into_place(staging: str, keep_dir: str) -> None:
    """Give the holding folder its real name, then take Arepo's mark out of it. The mark stays until the move is done,
    so a holding folder interrupted at any point is always recognisable as Arepo's."""
    os.makedirs(os.path.dirname(keep_dir), exist_ok=True)
    os.rename(staging, keep_dir)
    for name in (STAGING_LEDGER, STAGING_MARK):      # the mark goes last
        if os.path.exists(os.path.join(keep_dir, name)):
            os.remove(os.path.join(keep_dir, name))


def finish_intake(db_path: str, batch: str, who: str = "arepo") -> str:
    """Finish an intake whose record was written but whose files weren't moved into place (a crash, a full disk)."""
    con = connect(db_path)
    try:
        raw = get_meta(con, f"intake:{batch}")
        if raw is None:
            raise ArepoError(f"There's no record of an intake called '{batch}'.")
        info = json.loads(raw)
        if info.get("finished"):
            return f"'{batch}' was already finished. Nothing to do."
        keep_dir, staging = info["keep_dir"], info["staging"]
        if os.path.isdir(staging) and not os.path.exists(keep_dir):
            _move_into_place(staging, keep_dir)
        elif os.path.isdir(keep_dir):
            for name in (STAGING_LEDGER, STAGING_MARK):
                if os.path.exists(os.path.join(keep_dir, name)):
                    os.remove(os.path.join(keep_dir, name))
        else:
            raise ArepoError(f"Neither {staging} nor {keep_dir} is there. If the files were moved by hand, put them back at {keep_dir}, then run this again.")
        begin_write(con)
        set_meta(con, f"intake:{batch}", json.dumps(info | {"finished": True}, ensure_ascii=False))
        audit(con, who, "finish-intake", batch, {"keep_dir": keep_dir})
        con.commit()
    finally:
        con.close()
    return f"Finished '{batch}': its files are in {keep_dir}."


def _write_manifest(con, out_dir: str, batch: str, report: dict, rows: list, missing_docs: list) -> str:
    os.makedirs(out_dir, exist_ok=True)
    md = os.path.join(out_dir, "MANIFEST.md")
    with open(os.path.join(out_dir, "MANIFEST.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["source_path", "inside_zip", "file_name", "bytes", "sha256", "outcome", "kept_at", "matched", "record_documents", "note"])
        for r in rows:
            w.writerow([r["source_path"], r["inside_zip"] or "", r["file_name"], r["bytes"], r["sha256"], r["outcome"], r["kept_at"] or "",
                        r["matched"] or "", " ".join(r["doc_ids"]), r["note"] or ""])
    L = [f"# Manifest: {batch}", "",
         f"Received {now()[:10]} from {report['delivery_folder']}.",
         f"Files the case folder didn't have were copied into this folder. Nothing in the delivery folder was changed, and nothing already in the case folder was touched.", "",
         "## What happened to each file", ""]
    for k, v in sorted(report["outcomes"].items(), key=lambda kv: -kv[1]):
        L.append(f"- {v} — {k}")
    how = ", ".join(f"{v} by {k}" for k, v in report["matched_how"].items())
    L += ["", f"The record lists {report['record_documents']} documents. {report['record_documents_in_case_folder']} are in the case folder"
              + (f" ({how})" if how else "") + f", {report['record_documents_found_in_delivery']} more were found in this delivery, "
              f"and {report['record_documents_found_nowhere']} are in neither. (Many fingerprints in the old ledger are of the converted copies the old project held, "
              "so a match by name is used when the fingerprint can't match.)", ""]
    for title, keys in (("Copied into this folder", COPY_OUTCOMES), ("New files inside zips that were copied", MEMBER_NEEDS),
                        ("Left where they are", (LEFT_ALONE,)), ("Zips that couldn't be opened", (ZIP_BAD,))):
        sel = [r for r in rows if r["outcome"] in keys]
        if not sel:
            continue
        L += [f"## {title} ({len(sel)})", ""]
        for r in sel:
            where = f" (in {r['inside_zip']})" if r["inside_zip"] else ""
            extra = f" — {r['note']}" if r["note"] else ""
            L.append(f"- {r['source_path']}{where}{extra}")
        L.append("")
    if missing_docs:
        L += [f"## In the record, but not in the case folder or this delivery ({len(missing_docs)})", ""]
        for d in missing_docs:
            r = con.execute("SELECT file_name, page_total FROM documents WHERE doc_id = ?", (d,)).fetchone()
            L.append(f"- {d}: {r['file_name']}" + (f" ({r['page_total']} pages)" if r["page_total"] else ""))
        L.append("")
    if report.get("open_items_raised"):
        L += ["## Open items raised", ""] + [f"- {i}" for i in report["open_items_raised"]] + [""]
    L += ["Every row, with fingerprints, is in MANIFEST.csv beside this file."]
    with open(md, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    return md
