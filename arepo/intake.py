"""Intake: a new document taken in page by page, the eyes-first way (the INTAKE module's rules, kept by the software).

For each new document, in order:
1. What it really is: its type from its own bytes (a .pdf is often a zip of pictures), its fingerprints, size and pages.
   Each page gets its permanent stamp.
2. Each page is looked at as a picture first. The eyes-on note (what kind of page, which marks, whether anything is
   contested, in one sentence) is written from the picture alone, before any machine text for that page exists.
3. A mark that decides something (a signature, a tick, a stamp, a handwritten date) is read from a 400-dpi close-up
   before the machine text; a load-bearing one is read again by someone else.
4. Only then is the page's machine text made (its text layer, and Tesseract on the picture in two modes, more if the
   first reading is thin) and banked as machine-read text: a finding aid, never evidence; the page itself is the evidence.
5. What the text says that the page doesn't (or 'none'), and any flags from a closed list of what's on the page.
When every page is done the intake completes, the document joins the record, and the open leads, theories, fronts and
evidence wanted it may bear on are listed, so facts can be proposed for a person's tick.

The database holds the order: it refuses machine text before the look, and a look is never changed (a new look is a new
row). Intake is silent: it records what is on a page, never what it means. The programs that read files (Poppler's
pdfinfo, pdftotext and pdftoppm, and Tesseract) run beside Arepo as separate programs."""
from __future__ import annotations

import hashlib
import io
import os
import re
import shutil
import subprocess
import tempfile
import zipfile

from . import sight
from .db import ArepoError, audit, begin_write, canonical, highest_retired, next_id, now, retired_ids, sha256_file, stamp_sha
from .drafts import case_folder, confined
from .hidden import hidden_ids, not_hidden
from .prints import vouch

PAGE_TYPES = ("native_text", "scan", "hybrid", "image_only", "blank")
MARKS = ("signature_ink", "signature_image", "stamp", "handwriting", "checkbox", "tick", "circled_token", "redaction_box", "none")
FLAGS = ("signature_line_empty", "field_empty", "date_inconsistent_on_face", "year_mismatch", "mark_over_text", "duplicate_mark",
         "redaction_present", "text_under_redaction", "credential_in_plain_text", "frame_cutoff", "resolution_below_floor",
         "sidecar_zero_bytes", "page_will_not_render")
WHY = ("first look", "mark close-up")
LOOK_DPI, MARK_DPI = 200, 400
RENDERS = ("Record", "Page pictures")           # inside the case folder: the record's own pictures, one folder a document,
                                                 # each named by its page stamp (Andy, 10 Nov 2026: not Outputs, which is for his files and ours)
INBOX = "Inbox"
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".gif", ".bmp", ".webp")
THIN_WORDS = 20                                  # fewer words than this from every first reading: read again, enlarged
TOOLS = ("pdfinfo", "pdftotext", "pdftoppm", "tesseract")
SILENT = ("Intake is silent: say nothing about what the page means until intake_done prints INTAKE COMPLETE.")


# --------------------------------------------------------------------------------------------------------- helpers
def _run(args, timeout=300, binary=False):
    try:
        out = subprocess.run(args, capture_output=True, timeout=timeout)
    except FileNotFoundError:
        raise ArepoError(f"{args[0]} isn't installed on this computer, so intake can't read files here. "
                         "Install Poppler and Tesseract (they're named in the README).") from None
    except subprocess.TimeoutExpired:
        raise ArepoError(f"{args[0]} took longer than {timeout} seconds on {args[-1]}; nothing was recorded for it.") from None
    return out.stdout if binary else out.stdout.decode("utf-8", "replace")


def _words(text: str) -> list:
    return re.findall(r"[A-Za-z0-9][A-Za-z0-9'’-]*", text or "")


def _who(who: str, doing: str) -> str:
    who = (who or "").strip()
    if not who:
        raise ArepoError(f"Say who is {doing}: a person's name, or the AI's.")
    return who


def _same_as(con, row) -> str:
    """'DOC0007 (file name)' for the document a file's fingerprint matches: just its number when it was taken out of view."""
    from .hidden import is_hidden
    return row["doc_id"] if is_hidden(con, row["doc_id"]) else f"{row['doc_id']} ({row['file_name']})"


def _doc(con, doc_id: str):
    from .hidden import refuse_if_hidden
    refuse_if_hidden(con, (doc_id or "").strip())
    d = con.execute("SELECT * FROM documents WHERE doc_id = ?", ((doc_id or "").strip(),)).fetchone()
    if not d:
        raise ArepoError(f"There's no document {doc_id}. Documents look like DOC0412; 'arepo tray' lists the new ones.")
    return d


def _intake(con, doc_id: str):
    return con.execute("SELECT * FROM intakes WHERE doc_id = ?", (doc_id,)).fetchone()


def _page(con, stamp: str):
    from .hidden import refuse_if_hidden
    refuse_if_hidden(con, (stamp or "").strip())
    p = con.execute("SELECT p.*, d.file_name FROM pages p JOIN documents d USING(doc_id) WHERE p.stamp = ?", ((stamp or "").strip(),)).fetchone()
    if not p:
        raise ArepoError(f"There's no page stamped {stamp}. 'arepo intake-status DOC…' lists a document's stamps.")
    it = _intake(con, p["doc_id"])
    if not it:
        raise ArepoError(f"{stamp} isn't part of an intake. Only pages of a document taken in through intake are rendered and read here.")
    return p, it


TEXT_COLUMNS = ("extract_methods", "text_bytes_layout", "text_bytes_tess", "bank_id", "bank_ref", "bank_ref_kind", "disagreement_note", "flag")


def machine_who() -> str:
    """The one name the machine step (intake by machine, R120) goes under: its looks are the ones a person's or an AI's can replace."""
    from .machine_intake import WHO
    return WHO


def _the_look(rows):
    """The page's look from its intake looks, oldest first: the latest one. A look that replaced a machine look (R120) has no
    text of its own (the database lets an intake look start with its note and nothing else, and the machine's row is never
    changed), so the page's text, its comparison and its flags are read from the earlier row that holds them: the result is
    that row's text columns laid under the latest look, with 'text_review_id' naming the row that holds the text."""
    if not rows:
        return None
    last = rows[-1]
    out = dict(zip(last.keys(), tuple(last)))
    out["text_review_id"] = last["review_id"]
    if not last["extract_methods"]:
        held = [r for r in rows[:-1] if r["extract_methods"]]
        if held:
            for c in TEXT_COLUMNS:
                out[c] = held[-1][c]
            out["text_review_id"] = held[-1]["review_id"]
    return out


def _latest_look(con, page_id: str):
    return _the_look(con.execute("SELECT * FROM page_reviews WHERE page_id = ? AND intake_doc IS NOT NULL ORDER BY review_id", (page_id,)).fetchall())


def replaced_looks(con, page_id: str) -> dict:
    """{review_id of a machine look: review_id of the look that replaced it} for one page: a machine look with a later intake look
    by anyone else. Read from the rows themselves; the machine's row is never changed."""
    machine, out, rows = machine_who(), {}, con.execute("SELECT review_id, reviewer FROM page_reviews WHERE page_id = ? AND intake_doc IS NOT NULL "
                                                         "ORDER BY review_id", (page_id,)).fetchall()
    for i, r in enumerate(rows):
        if r["reviewer"] == machine:
            after = [x["review_id"] for x in rows[i + 1:] if x["reviewer"] != machine]
            if after:
                out[r["review_id"]] = after[0]
    return out


def _renders(con, page_id: str, box=None):
    sql = "SELECT * FROM renders WHERE page_id = ? AND box IS " + ("NOT NULL" if box else "NULL") + " ORDER BY made_at, render_id"
    return con.execute(sql, (page_id,)).fetchall()


def look_sha(r) -> str:
    """The fingerprint of what a look saw, for the log: page type, marks, contested, the note, the picture it was made from."""
    return hashlib.sha256(canonical(["look", r["page_id"], r["page_type_seen"], r["marks_present"], r["contested_flag"],
                                     r["eyes_on_note"], r["render_dpi"]]).encode("utf-8")).hexdigest()


def text_sha(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _safe(name: str) -> str:
    return re.sub(r"[^\w .,()&'-]+", "_", name).strip(" ._")[:80] or "document"


def _render_dir(con, doc) -> str:
    return os.path.join(case_folder(con), *RENDERS, _safe(f"{doc['doc_id']} {doc['file_name']}"))


def _kept(con, path: str) -> str:
    return os.path.relpath(path, case_folder(con)).replace(os.sep, "/")


def _on_disk(con, kept: str) -> str:
    return kept if os.path.isabs(kept) else os.path.join(case_folder(con), *kept.split("/"))


def _new_file(path: str, data: bytes, con=None) -> str:
    """Write data to a new file at path, or beside it as 'name (2)'; never over anything. With con, a name some document
    in the record first arrived under is passed over too: filing away frees a name on disk, but it stays that document's
    first place for good (R115)."""
    base, ext = os.path.splitext(path)
    for k in range(1, 10000):
        p = path if k == 1 else f"{base} ({k}){ext}"
        if con is not None and con.execute("SELECT 1 FROM documents WHERE file_path IN (?, ?)", (p, os.path.realpath(p))).fetchone():
            continue
        try:
            with open(p, "xb") as f:
                f.write(data)
            return p
        except FileExistsError:
            continue
    raise ArepoError(f"Too many files called {os.path.basename(path)}; nothing was written.")


def source_path(con, doc) -> str:
    """The file intake reads for a document. A file that arrived inside a zip is read from a copy made once beside its
    renders, checked against the fingerprint taken when it arrived."""
    held = doc["held_at"] or doc["file_path"]
    if not held:
        raise ArepoError(f"The record doesn't know where {doc['doc_id']} ({doc['file_name']}) is held. Nothing was started.")
    if " → " in held:
        zpath, member = held.split(" → ", 1)
        work = os.path.join(_render_dir(con, doc), "source " + _safe(os.path.basename(member)))
        if not os.path.exists(work):
            confined(con, work)
            os.makedirs(os.path.dirname(work), exist_ok=True)
            try:
                with zipfile.ZipFile(zpath) as zf:
                    data = zf.read(member)
            except (OSError, KeyError, zipfile.BadZipFile) as e:
                raise ArepoError(f"{doc['file_name']} couldn't be read from {zpath} ({e}). Nothing was started.") from None
            work = _new_file(work, data)
        return work
    return held if os.path.isabs(held) else os.path.join(case_folder(con), held)


# ------------------------------------------------------------------------------------------------- what it really is
def _image_pages(data: bytes) -> int:
    from PIL import Image
    with Image.open(io.BytesIO(data)) as im:
        return getattr(im, "n_frames", 1) or 1


def what_it_is(path: str) -> dict:
    """What a file really is, from its own bytes: its container, file(1)'s word on it, its fingerprints, size and pages.
    Refuses anything intake can't page (a Word file, a text file): convert it to PDF first."""
    if not os.path.isfile(path):
        raise ArepoError(f"There's no file at {path}. Nothing was started.")
    with open(path, "rb") as f:
        head = f.read(16)
    file1 = (_run(["file", "-b", path]).strip() if shutil.which("file") else "") or "unknown (file(1) isn't installed)"
    md5 = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            md5.update(chunk)
    out = {"file_type": file1, "sha256": sha256_file(path), "md5_16": md5.hexdigest()[:16], "bytes": os.path.getsize(path), "members": None}
    name = os.path.basename(path)
    if head.startswith(b"%PDF"):
        info = _run(["pdfinfo", path])
        m = re.search(r"^Pages:\s+(\d+)", info, re.M)
        if not m:
            raise ArepoError(f"Stop: {name} says it's a PDF but won't open as one, so its pages can't be counted. Nothing was started.")
        out.update(container="pdf", pages=int(m.group(1)))
    elif head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(path) as zf:
                names = [n for n in zf.namelist() if not n.endswith("/") and not n.startswith("__MACOSX")]
        except zipfile.BadZipFile:
            raise ArepoError(f"Stop: {name} is a zip that won't open. Nothing was started.") from None
        if any(n.startswith(("word/", "xl/", "ppt/")) for n in names):
            raise ArepoError(f"{name} is an Office file ({file1}). Intake reads PDFs and pictures: save it as a PDF first, then take that in.")
        pictures = sorted(n for n in names if n.lower().endswith(IMAGE_EXT))
        others = [n for n in names if n not in pictures and os.path.basename(n).lower() != "manifest.json"]
        if not pictures or others:
            raise ArepoError(f"{name} is a zip but not a zip of page pictures (it holds {', '.join((others or names)[:3])}). "
                             "Take in the files inside it on their own.")
        out.update(container="zip of images", pages=len(pictures), members=pictures)
    else:
        try:
            with open(path, "rb") as f:
                pages = _image_pages(f.read())
        except Exception:
            raise ArepoError(f"{name} is {file1}. Intake reads PDFs, pictures and zips of page pictures: save it as a PDF first.") from None
        out.update(container="image", pages=pages)
    if out["pages"] < 1:
        raise ArepoError(f"Stop: {name} has no pages. Nothing was started.")
    return out


def _next_stamps(con, n: int) -> list:
    prefix = con.execute("SELECT stamp_prefix FROM cases LIMIT 1").fetchone()[0]
    best = 0
    for (s,) in con.execute("SELECT stamp FROM pages WHERE stamp LIKE ?", (prefix + "%",)):
        tail = s[len(prefix):]
        if tail.isdigit():
            best = max(best, int(tail))
    best = max(best, highest_retired(con, prefix))        # a page stamp that was erased for good is never given out again (R101)
    return [f"{prefix}{best + k:06d}" for k in range(1, n + 1)]


def add_document(con, path: str, *, who: str, allow_outside: bool = False, source: str = None, commit: bool = True) -> dict:
    """Put one new file in the tray as a document waiting for intake. A file already in the case folder stays where it is;
    from the command line a file from elsewhere is copied into the case folder's Inbox (never over anything). The same file
    by fingerprint as a document already in the record is refused."""
    from .drafts import locate
    who = _who(who, "adding the document")
    real, kept = locate(con, path, allow_outside)
    sha = sha256_file(real)
    same = con.execute("SELECT doc_id, file_name FROM documents WHERE sha256 = ? OR held_sha256 = ?", (sha, sha)).fetchone()
    if same:
        raise ArepoError(f"Stop: that's the same file as {_same_as(con, same)}, by fingerprint. Nothing was added.")
    if kept is not None:
        first = con.execute("SELECT doc_id FROM documents WHERE file_path IN (?, ?)", (real, os.path.realpath(real))).fetchone()
        if first:           # a file that stays where it arrived can't take an earlier document's first place (R115)
            raise ArepoError(f"{first['doc_id']} first arrived under this same name ({_kept(con, real)}), and the record keeps each "
                             "document's first place for good, so a different file can't go in under it. Andy: rename this file in "
                             "the file panel (add its date, say), then take it in again. Nothing was added.")
    begin_write(con)
    try:
        if kept is None:
            folder = os.path.join(case_folder(con), INBOX, f"{now()[:10]} intake")
            confined(con, os.path.join(folder, "x"))
            os.makedirs(folder, exist_ok=True)
            with open(real, "rb") as f:
                dest = _new_file(os.path.join(folder, os.path.basename(real)), f.read(), con)
            if sha256_file(dest) != sha:
                raise ArepoError(f"The copy of {real} doesn't match the original. Check the disk; nothing was added.")
            real = dest
        did = next_id(con, "documents", "doc_id", "DOC", 4)
        case_id = con.execute("SELECT case_id FROM cases LIMIT 1").fetchone()[0]
        con.execute("INSERT INTO documents(doc_id, case_id, file_name, file_path, sha256, container_type, source_location, page_total, added_at, "
                    "legacy_ref, status, held_at, held_sha256, held_how) VALUES (?,?,?,?,?,?,?,NULL,?,NULL,'received',?,?,?)",
                    (did, case_id, os.path.basename(real), real, sha, os.path.splitext(real)[1].lstrip(".").lower() or None,
                     (source or "").strip() or ("added from outside the case folder" if kept is None else "found in the case folder"),
                     now(), real, sha, "copied in" if kept is None else "fingerprint"))
        vouch(con, [("document", did)], who, "intake-add", did, {"file": _kept(con, real), "sha256": sha})
        if commit:                    # an arrival adds all its documents, and its own log entry, as one
            con.commit()
    except Exception:
        con.rollback()
        raise
    return {"doc_id": did, "file": _kept(con, real), "message": f"{did} ({os.path.basename(real)}) is in the tray, waiting for intake."}


# --------------------------------------------------------------------------------------------------------- the steps
def start(con, doc_id: str, *, who: str) -> dict:
    """Step one: what the file really is, and a permanent stamp for each page."""
    who = _who(who, "starting the intake")
    begin_write(con)
    try:
        d = _doc(con, doc_id)
        if _intake(con, d["doc_id"]):
            raise ArepoError(f"{d['doc_id']} is already being taken in. 'arepo intake-status {d['doc_id']}' shows where it stands.")
        if d["status"] != "received":
            raise ArepoError(f"{d['doc_id']} ({d['file_name']}) is already in the record. Intake is for documents that have just arrived.")
        path = source_path(con, d)
        info = what_it_is(path)
        if d["sha256"] and info["sha256"] != d["sha256"]:
            raise ArepoError(f"Stop: the file at {path} isn't the one that arrived (its fingerprint differs from the one taken then). "
                             "Nothing was started; find the file that arrived.")
        same = con.execute("SELECT doc_id, file_name FROM documents WHERE doc_id != ? AND (sha256 = ? OR held_sha256 = ?)",
                           (d["doc_id"], info["sha256"], info["sha256"])).fetchone()
        if same:
            raise ArepoError(f"Stop: {d['file_name']} is the same file as {_same_as(con, same)}, by fingerprint. "
                             "Nothing was started.")
        stamps = _next_stamps(con, info["pages"])
        for k, stamp in enumerate(stamps, start=1):
            con.execute("INSERT INTO pages(page_id, doc_id, page_num, stamp, bank_id, legacy_ref) VALUES (?,?,?,?,NULL,NULL)",
                        (next_id(con, "pages", "page_id", "PG", 6), d["doc_id"], k, stamp))
        first = 1 + max([int(r[0][1:5]) for r in con.execute("SELECT bank_id FROM bank WHERE kind = 'ocr_file'")]
                        + [int(r[1:5]) for r in retired_ids(con) if re.fullmatch(r"O\d{4}", r)] or [0])     # erased numbers are never given out again (R101)
        bank_file, t = f"O{first:04d}", now()
        con.execute("INSERT INTO bank(bank_id, kind, label, title, text, parent_id, line_start, line_end, legacy_ref, grade, page_num, added_at) "
                    "VALUES (?, 'ocr_file', ?, ?, '', NULL, NULL, NULL, ?, 'machine-read', NULL, ?)",
                    (bank_file, d["file_name"], f"{d['file_name']}: machine-read text, read at intake ({info['pages']} pages)",
                     f"intake of {d['doc_id']}", t))
        con.execute("INSERT INTO intakes(doc_id, started_at, started_by, file_type, container, sha256, md5_16, bytes, pages, source, bank_file, status) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,'open')",
                    (d["doc_id"], t, who, info["file_type"], info["container"], info["sha256"], info["md5_16"], info["bytes"], info["pages"],
                     d["source_location"], bank_file))
        con.execute("UPDATE documents SET page_total = ? WHERE doc_id = ?", (info["pages"], d["doc_id"]))
        line = (f"CONTAINER: {d['file_name']} | {info['file_type']} | {info['sha256']} | {info['bytes']} bytes | {info['pages']} pages | "
                f"{d['source_location'] or 'source not recorded'}")
        vouch(con, [("document", d["doc_id"]), ("bank", bank_file)], who, "intake-start", d["doc_id"],
              {"container": info["container"], "file_type": info["file_type"], "sha256": info["sha256"], "md5_16": info["md5_16"],
               "bytes": info["bytes"], "pages": info["pages"], "stamps": [stamps[0], stamps[-1]], "bank_file": bank_file})
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {"doc_id": d["doc_id"], "container_line": line, "container": info["container"], "pages": info["pages"],
            "stamps": stamps, "next": f"Render {stamps[0]} and look at it (render_page), then record the look. {SILENT}"}


def _picture(con, doc, it, page_num: int, dpi: int):
    """(a PIL image of the page, how it was made, the dpi it works out at). A PDF page is rendered at dpi; a picture keeps its
    own pixels and is enlarged (2x for a look, 4x for a close-up) when it's smaller than a 200-dpi letter page."""
    from PIL import Image, ImageOps
    path = source_path(con, doc)
    if it["container"] == "pdf":
        with tempfile.TemporaryDirectory() as tmp:
            prefix = os.path.join(tmp, "page")
            _run(["pdftoppm", "-r", str(dpi), "-png", "-f", str(page_num), "-l", str(page_num), "-singlefile", path, prefix])
            if not os.path.exists(prefix + ".png"):
                raise ArepoError(f"Page {page_num} of {doc['file_name']} won't render. Record that on the page (flag page_will_not_render); "
                                 "nothing is inferred from its neighbours.")
            with Image.open(prefix + ".png") as im:
                return im.copy(), f"rendered at {dpi} dpi", dpi
    if it["container"] == "zip of images":
        with zipfile.ZipFile(path) as zf:
            members = sorted(n for n in zf.namelist() if n.lower().endswith(IMAGE_EXT) and not n.startswith("__MACOSX"))
            data = zf.read(members[page_num - 1])
    else:
        with open(path, "rb") as f:
            data = f.read()
    im = Image.open(io.BytesIO(data))
    if getattr(im, "n_frames", 1) > 1:
        im.seek(page_num - 1)
    im = ImageOps.exif_transpose(im).convert("RGB")
    w, h = im.size
    native = (im.info.get("dpi") or (None,))[0]
    if dpi >= MARK_DPI:
        need = 4 if max(w, h) < 4400 else 1         # a close-up of a small picture: 4x
    else:
        need = 2 if max(w, h) < 2200 else 1         # smaller than a 200-dpi letter page: 2x
    how = f"its own {w} x {h} px" + (f", read at {need}x" if need > 1 else "")
    if need > 1:
        im = im.resize((w * need, h * need), Image.LANCZOS)
    works_out = int(round((native or max(w, h) / 11) * need))
    return im, how, works_out


def render(con, stamp: str, *, who: str, box=None, why: str = None) -> dict:
    """Make the picture a look is made from: the whole page at 200 dpi (a photo at its own size, enlarged when small), or a
    close-up of a mark at 400 dpi (box: left, top, right, bottom as shares of the page, 0 to 1). Kept in the case folder.
    If the page has already been read and banked, rendering it again is refused (RE-SCAN TRIPPED) unless it's a close-up
    of a mark, which is allowed and still logged as a re-scan. A better original is a new document, taken in on its own."""
    who = _who(who, "rendering the page")
    why = (why or ("mark close-up" if box else "first look")).strip().lower()
    if why not in WHY:
        raise ArepoError(f"Why the page is rendered is one of: {', '.join(WHY)}.")
    if box:
        try:
            box = [float(x) for x in box]
        except (TypeError, ValueError):
            box = None
        if not box or len(box) != 4 or not (0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1):
            raise ArepoError("A close-up's box is four numbers from 0 to 1: left, top, right, bottom, as shares of the page's width and height.")
        if why != "mark close-up":
            raise ArepoError("A box is for a close-up of a mark: why='mark close-up'.")
    elif why == "mark close-up":
        raise ArepoError("A close-up needs a box: left, top, right, bottom, as shares of the page.")
    p, it = _page(con, stamp)
    doc = _doc(con, p["doc_id"])
    look = _latest_look(con, p["page_id"])
    tripped = None
    if look and look["extract_methods"]:
        tripped = f"RE-SCAN TRIPPED: {doc['file_name']} p{p['page_num']} — {'mark crop' if why == 'mark close-up' else 'banked'}"
        if why == "first look":
            raise ArepoError(f"{tripped}. This page has already been looked at and read; its words are banked as {look['bank_id']}. "
                             "Read the bank (open_bank) instead: going back to a page means the bank is short. A mark that needs a "
                             "close-up can still have one (a box, why='mark close-up'); a better original is a new document.")
    elif it["status"] == "complete" and why == "first look":
        raise ArepoError(f"{doc['doc_id']} is already taken in. Read its pages' banked words instead.")
    if why == "first look" and not box:
        done = _renders(con, p["page_id"])
        if done:
            r = done[-1]
            return {"render_id": r["render_id"], "stamp": p["stamp"], "file": r["file_path"], "on_disk": _on_disk(con, r["file_path"]),
                    "how": r["how"], "dpi": r["dpi"], "width_px": r["width_px"], "height_px": r["height_px"], "already_made": True,
                    "next": "Look at the picture and record the look (record_look) from the picture alone."}
    dpi = MARK_DPI if box else LOOK_DPI
    im, how, works_out = _picture(con, doc, it, p["page_num"], dpi)
    if box:
        w, h = im.size
        im = im.crop((int(box[0] * w), int(box[1] * h), max(int(box[2] * w), int(box[0] * w) + 1), max(int(box[3] * h), int(box[1] * h) + 1)))
        how += f"; close-up of {', '.join(f'{x:.2f}' for x in box)}"
    buf = io.BytesIO()
    im.save(buf, "PNG")
    data = buf.getvalue()
    folder = _render_dir(con, doc)
    confined(con, os.path.join(folder, "x"))
    os.makedirs(folder, exist_ok=True)
    name = f"{p['stamp']} {'close-up' if box else 'page'} {works_out}dpi.png"
    begin_write(con)
    try:
        path = _new_file(os.path.join(folder, name), data)
        rid = next_id(con, "renders", "render_id", "IMG")
        con.execute("INSERT INTO renders(render_id, page_id, dpi, how, box, why, file_path, sha256, width_px, height_px, made_at, made_by) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (rid, p["page_id"], works_out, how, ",".join(f"{x:.4f}" for x in box) if box else None, why, _kept(con, path),
                     hashlib.sha256(data).hexdigest(), im.size[0], im.size[1], now(), who))
        audit(con, who, "intake-render", p["stamp"], {"render_id": rid, "why": why, "dpi": works_out, "sha256": hashlib.sha256(data).hexdigest(),
                                                     "re_scan": tripped})
        con.commit()
    except Exception:
        con.rollback()
        raise
    bytes_per_page = it["bytes"] // max(it["pages"], 1)
    out = {"render_id": rid, "stamp": p["stamp"], "file": _kept(con, path), "on_disk": path, "how": how, "dpi": works_out,
           "width_px": im.size[0], "height_px": im.size[1],
           "file_bytes_per_page": bytes_per_page,
           "next": ("Read the mark from this close-up alone and record it (read_mark), before any machine text." if box else
                    "Look at the picture and record the look (record_look): the page type as seen, the marks, whether anything is "
                    "contested, and one sentence that says what kind of page it is (not a transcription). Read it against the "
                    f"file's size: about {bytes_per_page:,} bytes a page. {SILENT}")}
    if works_out < 300 and box:
        out["low_resolution"] = ("Below 300 dpi at the source, stroke weight, clean edges or neutral colour are not evidence that a mark "
                                 "is a placed image rather than ink. Describe what you see; draw no conclusion about how it was made.")
    if tripped:
        out["re_scan_tripped"] = tripped
    return out


def look(con, stamp: str, *, who: str, page_type: str, marks, contested, note: str) -> dict:
    """Step two: the look, from the picture alone, before any machine text for the page exists. Kept as written."""
    who = _who(who, "looking at the page")
    page_type = (page_type or "").strip().lower()
    if page_type not in PAGE_TYPES:
        raise ArepoError(f"The page type as seen is one of: {', '.join(PAGE_TYPES)}.")
    marks = [m.strip().lower() for m in ([marks] if isinstance(marks, str) else (marks or [])) if m and m.strip()]
    marks = [x.strip() for m in marks for x in m.split(";") if x.strip()]
    bad = [m for m in marks if m not in MARKS]
    if not marks or bad or ("none" in marks and len(marks) > 1):
        raise ArepoError(f"Marks present are one or more of: {', '.join(MARKS[:-1])}; or 'none' alone.")
    if isinstance(contested, str):
        contested = {"yes": True, "y": True, "true": True, "no": False, "n": False, "false": False}.get(contested.strip().lower())
    if contested not in (True, False):
        raise ArepoError("Say whether anything on the page is contested: yes or no.")
    note = re.sub(r"\s+", " ", (note or "").strip())
    if not note:
        raise ArepoError("The eyes-on note is one sentence, from the picture alone: what kind of page it is, not what it says.")
    if len(note) > 400:
        raise ArepoError("The eyes-on note is one sentence (under 400 characters): what kind of page it is, not a transcription.")
    p, it = _page(con, stamp)
    machine = machine_who()
    made = con.execute("SELECT review_id, reviewer FROM page_reviews WHERE page_id = ? ORDER BY review_id", (p["page_id"],)).fetchall()
    only_machine = bool(made) and all(r["reviewer"] == machine for r in made)          # every look so far was the machine step's (R120)
    if only_machine and who == machine and (it["status"] == "complete" or any(r["extract_methods"] for r in con.execute(
            "SELECT extract_methods FROM page_reviews WHERE page_id = ?", (p["page_id"],)))):
        raise ArepoError(f"{p['stamp']}'s look was made by the machine step, and the machine step never replaces a look: a person's or an AI's "
                         "look at the page does that.")
    if it["status"] == "complete" and not only_machine:
        raise ArepoError(f"{p['doc_id']} is already taken in.")
    begin_write(con)
    try:
        pictures = _renders(con, p["page_id"])
        if not pictures:
            raise ArepoError(f"Render {p['stamp']} first (render_page) and look at the picture; the look is made from it alone.")
        prev = _latest_look(con, p["page_id"])
        if prev and prev["contested_flag"] == "yes" and not (prev["mark_status"] or "").startswith("resolved"):
            raise ArepoError(f"The last look at {p['stamp']} found something contested. That look stands until its mark is read from a "
                             "close-up (read_mark) and resolved (resolve_mark); a new look can't set it aside.")
        if prev and prev["extract_methods"] and not only_machine:
            raise ArepoError(f"{p['stamp']}'s machine text has been read, so a new look now would be read through it. A look is kept as "
                             "written; a better original is a new document, taken in on its own.")
        pic = pictures[-1]
        rid = next_id(con, "page_reviews", "review_id", "R", 6)
        t = now()
        con.execute("INSERT INTO page_reviews(review_id, page_id, page_type_seen, render_status, render_dpi, eyes_on_date, eyes_on_note, marks_present, "
                    "contested_flag, reviewer, intake_doc) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (rid, p["page_id"], page_type, f"rendered ({pic['render_id']})", f"{pic['dpi']} ({pic['how']})", t, note, "; ".join(marks),
                     "yes" if contested else "no", who, p["doc_id"]))
        row = con.execute("SELECT * FROM page_reviews WHERE review_id = ?", (rid,)).fetchone()
        detail = {"review_id": rid, "render_id": pic["render_id"], "sha256": look_sha(row), "stamp": stamp_sha(t, who)}
        if only_machine:
            detail["replaces"] = [r["review_id"] for r in made]          # the machine's looks this one replaces: they stay, as they were
        audit(con, who, "intake-look", p["stamp"], detail)
        con.commit()
    except Exception:
        con.rollback()
        raise
    read = bool(prev and prev["extract_methods"])
    if contested:
        nxt = ("Something on this page is contested: make a close-up of the mark (render_page with a box) and read it (read_mark)" +
               (". The page's words stay as they were read." if read else " before the machine text."))
    else:
        nxt = ("This look now stands as the page's look, in place of the machine's. The page's words stay as they were read." if read
               else "Now read its machine text (extract_page).")
    out = {"review_id": rid, "stamp": p["stamp"], "next": nxt}
    if only_machine:
        out["replaces"] = [r["review_id"] for r in made]
    return out


def _same_reading(a: str, b: str) -> bool:
    n = lambda s: re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()
    return n(a) == n(b)


def read_mark(con, stamp: str, *, who: str, reading: str, load_bearing: bool = False, independent: bool = False,
              ticked: bool = False) -> dict:
    """A mark that decides something, read from a close-up, never from the machine text. The first reading comes before the
    machine text. A load-bearing mark (a service date or method, a signature in dispute, a redaction over a term that
    matters) is read a second time by a different reader, from the close-up and the question alone. That second reading is
    the person's, so it's recorded only from the command line, which asks him (ticked)."""
    who = _who(who, "reading the mark")
    reading = re.sub(r"\s+", " ", (reading or "").strip())
    if not reading:
        raise ArepoError("Say what the mark reads, as seen in the close-up.")
    p, it = _page(con, stamp)
    begin_write(con)
    try:
        lk = _latest_look(con, p["page_id"])
        if not lk or lk["contested_flag"] != "yes":
            raise ArepoError(f"{p['stamp']}'s look doesn't mark anything as contested, so there's no mark to read.")
        if not _renders(con, p["page_id"], box=True):
            raise ArepoError(f"Make a close-up of the mark first (render_page {p['stamp']} with a box): a mark is read from a close-up.")
        if not independent:
            if lk["mark_read_primary"]:
                raise ArepoError(f"{p['stamp']}'s mark was already read as '{lk['mark_read_primary']}' by {lk['mark_reader_primary']}. "
                                 "A second reading must come from a different reader (independent=yes).")
            status = "awaiting a second read" if load_bearing else "resolved"
            con.execute("UPDATE page_reviews SET mark_read_primary = ?, mark_reader_primary = ?, mark_load_bearing = ?, mark_status = ? "
                        "WHERE review_id = ?", (reading, who, "yes" if load_bearing else "no", status, lk["review_id"]))
        else:
            if not lk["mark_read_primary"]:
                raise ArepoError("The first reading comes first.")
            if lk["mark_load_bearing"] != "yes":
                raise ArepoError("Only a load-bearing mark is read a second time.")
            if lk["mark_read_independent"]:
                raise ArepoError(f"{p['stamp']}'s mark already has its second reading.")
            if who.lower() == (lk["mark_reader_primary"] or "").lower():
                raise ArepoError(f"The second reading must come from someone other than {lk['mark_reader_primary']}, who made the first: "
                                 "a person, or a fresh reader given only the close-up and the question.")
            if not ticked:
                sight.not_his_yet(f"The second reading of a load-bearing mark is his to give or check, and this records it in {who}'s name",
                                  p["stamp"], f"arepo mark-read {p['stamp']} --independent --reading {sight.quoted(reading)} "
                                              f"--who {sight.quoted(who)}")
            status = ("resolved" if _same_reading(reading, lk["mark_read_primary"]) else
                      "UNRESOLVED: the two readings differ; compare the mark with another instance of it in the record (the third source)")
            con.execute("UPDATE page_reviews SET mark_read_independent = ?, mark_reader_independent = ?, mark_status = ? WHERE review_id = ?",
                        (reading, who, status, lk["review_id"]))
        audit(con, who, "intake-mark", p["stamp"], {"review_id": lk["review_id"], "which": "independent" if independent else "primary",
                                                   "reading_sha256": text_sha(reading), "load_bearing": bool(load_bearing), "status": status})
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {"stamp": p["stamp"], "mark_status": status,
            "next": ("Ask a different reader for the second reading, from the close-up and the question alone." if status.startswith("awaiting") else
                     "Resolve it from a third source: resolve_mark." if status.startswith("UNRESOLVED") else
                     "Now read the page's machine text (extract_page)." if not lk["extract_methods"] else "Mark read.")}


def resolve_mark(con, stamp: str, *, who: str, keep: str, how: str, ticked: bool = False) -> dict:
    """Two readings of a load-bearing mark differ: a third source (another instance of the same mark elsewhere, compared by
    measurement) settles which stands. The losing reading is marked WITHDRAWN, in terms. Which stands is the person's
    decision, so it's recorded only from the command line, which asks him (ticked)."""
    who = _who(who, "settling the mark")
    keep, how = (keep or "").strip().lower(), re.sub(r"\s+", " ", (how or "").strip())
    if keep not in ("primary", "independent"):
        raise ArepoError("Say which reading stands: primary or independent.")
    if not how:
        raise ArepoError("Say what resolved it: the other instance of the mark, and how the two were compared.")
    p, it = _page(con, stamp)
    begin_write(con)
    try:
        lk = _latest_look(con, p["page_id"])
        if not lk or not (lk["mark_status"] or "").startswith("UNRESOLVED"):
            raise ArepoError(f"{p['stamp']} has no unresolved mark to resolve.")
        if not ticked:
            sight.not_his_yet("Settling which reading stands records his decision", p["stamp"],
                              f"arepo mark-resolve {p['stamp']} --keep {keep} --how {sight.quoted(how)} --who \"Andy\"")
        lose = "mark_read_independent" if keep == "primary" else "mark_read_primary"
        con.execute(f"UPDATE page_reviews SET {lose} = ?, mark_status = ? WHERE review_id = ?",
                    ("WITHDRAWN: " + lk[lose], f"resolved by a third source: {how}", lk["review_id"]))
        audit(con, who, "intake-mark-resolved", p["stamp"], {"review_id": lk["review_id"], "keep": keep, "how": how})
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {"stamp": p["stamp"], "mark_status": f"resolved by a third source: {how}"}


def _ocr(image_path: str, psm: str) -> str:
    return _run(["tesseract", image_path, "-", "--psm", psm])


def _read_text(con, doc, it, p, look_render) -> dict:
    """Every reading the page supports: its text layer (PDFs) and Tesseract on the look's picture in the primary mode and
    one alternate; a thin result is read again enlarged 2x in modes 6, 11 and 4."""
    out = {"layout": "", "ocr": "", "methods": []}
    work = tempfile.mkdtemp()
    try:
        return _read_text_from(con, doc, it, p, look_render, out, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)       # Arepo's own scratch copies, outside the case folder


def _checked_copy(path: str, sha: str, work: str, what: str) -> str:
    """A private copy of a file, made only if its bytes are the ones fingerprinted: the copy is what gets read, so a file
    changed after it was looked at can't supply the words (the outside review's B28)."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        raise ArepoError(f"{what} isn't where the record says ({path}). Nothing was read.") from None
    if hashlib.sha256(data).hexdigest() != sha:
        raise ArepoError(f"{what} has changed since it was looked at, so its words can't be read from it. Nothing was read. "
                         "Put the original back, or take the new file in as its own document.")
    copy = os.path.join(work, f"{len(os.listdir(work))}{os.path.splitext(path)[1]}")
    with open(copy, "wb") as f:
        f.write(data)
    return copy


def _read_text_from(con, doc, it, p, look_render, out, work) -> dict:
    if it["container"] == "pdf":
        src = _checked_copy(source_path(con, doc), it["sha256"], work, f"{doc['file_name']}")
        out["layout"] = _run(["pdftotext", "-layout", "-f", str(p["page_num"]), "-l", str(p["page_num"]), src, "-"]).replace("\f", "").rstrip()
        out["methods"].append("pdftotext -layout")
    pic = _checked_copy(_on_disk(con, look_render["file_path"]), look_render["sha256"], work, f"The picture of {p['stamp']} that was looked at")
    readings = {m: _ocr(pic, m) for m in ("6", "4")}
    out["methods"].append(f"tesseract psm 6 and psm 4 on the {look_render['dpi']}-dpi picture")
    if max(len(_words(t)) for t in readings.values()) < THIN_WORDS and len(_words(out["layout"])) < THIN_WORDS:
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            big = os.path.join(tmp, "big.png")
            with Image.open(pic) as im:
                im.resize((im.size[0] * 2, im.size[1] * 2), Image.LANCZOS).save(big)
            for m in ("6", "11", "4"):
                readings[f"{m} at 2x"] = _ocr(big, m)
        out["methods"].append("thin, so read again at 2x in psm 6, 11 and 4")
    best = max(readings, key=lambda k: len(_words(readings[k])))
    out["ocr"], out["ocr_mode"] = readings[best].strip(), best
    return out


def extract(con, stamp: str, *, who: str) -> dict:
    """Step three: the page's machine text, only after its look (and the close-up reading of any contested mark). Banked as
    machine-read text, both readings kept. Returns the text: now, and only now, it's read."""
    who = _who(who, "reading the machine text")
    p, it = _page(con, stamp)
    doc = _doc(con, p["doc_id"])
    lk = _latest_look(con, p["page_id"])
    if not lk:
        raise ArepoError(f"Look at {p['stamp']} first: render it, look at the picture and record the look. Its machine text comes after.")
    if lk["extract_methods"]:
        raise ArepoError(f"RE-SCAN TRIPPED: {doc['file_name']} p{p['page_num']} — banked. Its words are already banked as {lk['bank_id']}: "
                         "read the bank (open_bank) instead of reading the page again.")
    if lk["contested_flag"] == "yes" and not lk["mark_read_primary"]:
        raise ArepoError(f"{p['stamp']} has a contested mark: read it from a close-up (read_mark) before the machine text.")
    look_render = _renders(con, p["page_id"])[-1]
    text = _read_text(con, doc, it, p, look_render)
    layout, ocr = text["layout"], text["ocr"]
    lw, ow = _words(layout), _words(ocr)
    disagree = bool(lw and ow) and len({w.lower() for w in lw} & {w.lower() for w in ow}) < 0.75 * min(len(set(map(str.lower, lw))), len(set(map(str.lower, ow))))
    primary, other = (layout, ocr) if len(lw) >= max(15, 0.8 * len(ow)) else (ocr, layout)
    body = primary + (f"\n\n--- also read {'by Tesseract' if primary is layout else 'from the text layer'} ---\n{other}" if other.strip() else "")
    bytes_layout, bytes_ocr = len(layout.encode("utf-8")), len(ocr.encode("utf-8"))
    title = (f"{doc['file_name']}, page {p['page_num']} (machine-read at intake: text layer {bytes_layout} bytes, Tesseract {bytes_ocr} bytes"
             + ("; the two readings disagree" if disagree else "") + ("; no words found" if not (lw or ow) else "") + ")")
    bid = f"{it['bank_file']}.{p['page_num']}"
    begin_write(con)
    try:
        con.execute("INSERT INTO bank(bank_id, kind, label, title, text, parent_id, line_start, line_end, legacy_ref, grade, page_num, added_at) "
                    "VALUES (?, 'ocr_page', ?, ?, ?, ?, NULL, NULL, ?, 'machine-read', ?, ?)",
                    (bid, f"{doc['file_name']} p{p['page_num']}", title, body, it["bank_file"], f"intake of {doc['doc_id']}", p["page_num"], now()))
        con.execute("UPDATE page_reviews SET extract_methods = ?, text_bytes_layout = ?, text_bytes_tess = ?, bank_id = ?, bank_ref = ?, "
                    "bank_ref_kind = 'ocr_page' WHERE review_id = ?",
                    ("; ".join(text["methods"]) + f" (kept: {'text layer' if primary is layout else 'Tesseract ' + text['ocr_mode']})",
                     str(bytes_layout), str(bytes_ocr), bid, bid, lk["review_id"]))
        con.execute("UPDATE pages SET bank_id = ? WHERE page_id = ? AND bank_id IS NULL", (bid, p["page_id"]))
        con.execute("INSERT INTO search_index(kind, object_id, title, text) VALUES ('ocr', ?, ?, ?)", (bid, title, body))
        vouch(con, [("bank", bid)], who, "intake-extract", p["stamp"], {"review_id": lk["review_id"], "bank_id": bid,
              "bytes_layout": bytes_layout, "bytes_tesseract": bytes_ocr, "text_sha256": text_sha(body), "disagree": disagree})
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {"stamp": p["stamp"], "bank_id": bid, "text": body, "text_layer_bytes": bytes_layout, "tesseract_bytes": bytes_ocr,
            "readings_disagree": disagree, "grade": "machine-read: a finding aid; the page itself is the evidence",
            "next": ("Now say what this text says that the page as you saw it doesn't, or the reverse ('none' if nothing), and any flags "
                     "from the list (page_done). Your look stands as written.")}


def page_done(con, stamp: str, *, who: str, disagreement: str, flags=()) -> dict:
    """Step four: what the machine text says that the page doesn't, or the reverse ('none' is a value, empty is not), and the
    page's flags from the closed list (none means checked and nothing to flag). Flags are what's on the page, never what it means."""
    who = _who(who, "finishing the page")
    disagreement = re.sub(r"\s+", " ", (disagreement or "").strip())
    if not disagreement:
        raise ArepoError("Say what the machine text says that the page doesn't, or the reverse. 'none' is an answer; empty isn't.")
    flags = [f.strip().lower() for f in ([flags] if isinstance(flags, str) else (flags or [])) if f and f.strip()]
    flags = [x.strip() for f in flags for x in f.split(";") if x.strip()]
    bad = [f for f in flags if f not in FLAGS]
    if bad:
        raise ArepoError(f"{', '.join(bad)} {'isn' if len(bad) == 1 else 'aren'}'t on the list. A flag is a noun for what's on the page, never "
                         f"a judgment; the list: {', '.join(FLAGS)}. Something the list can't say waits for the module to be amended.")
    p, it = _page(con, stamp)
    begin_write(con)
    try:
        lk = _latest_look(con, p["page_id"])
        if not lk or not lk["extract_methods"]:
            raise ArepoError(f"Read {p['stamp']}'s machine text first (extract_page): this note compares it with your look.")
        if lk["disagreement_note"] is not None:
            raise ArepoError(f"{p['stamp']} is already done.")
        con.execute("UPDATE page_reviews SET disagreement_note = ?, flag = ? WHERE review_id = ?", (disagreement, "; ".join(flags), lk["text_review_id"]))
        audit(con, who, "intake-page-done", p["stamp"], {"review_id": lk["text_review_id"], "disagreement_sha256": text_sha(disagreement),
                                                        "flags": flags})
        con.commit()
    except Exception:
        con.rollback()
        raise
    left = [r[0] for r in con.execute(
        "SELECT p.stamp FROM pages p WHERE p.doc_id = ? AND NOT EXISTS (SELECT 1 FROM page_reviews r WHERE r.page_id = p.page_id "
        "AND r.intake_doc IS NOT NULL AND r.disagreement_note IS NOT NULL) ORDER BY p.page_num", (p["doc_id"],))]
    return {"stamp": p["stamp"], "pages_left": left,
            "next": f"Next page: {left[0]}." if left else f"Every page is done: finish the intake (intake_done {p['doc_id']})."}


# -------------------------------------------------------------------------------------------------- where it stands
def _latest_looks(con, doc_id: str) -> dict:
    rows = {}
    for r in con.execute("SELECT * FROM page_reviews WHERE intake_doc = ? ORDER BY review_id", (doc_id,)):
        rows.setdefault(r["page_id"], []).append(r)
    return {page_id: _the_look(rs) for page_id, rs in rows.items()}


def status(con, doc_id: str) -> dict:
    """Where an intake stands, page by page, with the module's check lines."""
    d = _doc(con, doc_id)
    it = _intake(con, d["doc_id"])
    if not it:
        return {"doc_id": d["doc_id"], "file": d["file_name"], "status": d["status"],
                "note": "Not started. Start it with intake_start." if d["status"] == "received" else "Not a document taken in through intake."}
    looks = _latest_looks(con, d["doc_id"])
    pages = []
    for p in con.execute("SELECT * FROM pages WHERE doc_id = ? ORDER BY page_num", (d["doc_id"],)):
        lk = looks.get(p["page_id"])
        step = ("not rendered" if not _renders(con, p["page_id"]) else "rendered, not looked at" if not lk else
                "mark to read" if lk["contested_flag"] == "yes" and not lk["mark_read_primary"] else
                "looked at, machine text not read" if not lk["extract_methods"] else
                "read, not finished" if lk["disagreement_note"] is None else "done")
        pages.append({"stamp": p["stamp"], "page": p["page_num"], "step": step, "mark": lk["mark_status"] if lk else None,
                      "flags": (lk["flag"] or "") if lk and lk["disagreement_note"] is not None else None,
                      "look_by": lk["reviewer"] if lk else None, "machine_look_replaced": bool(replaced_looks(con, p["page_id"]))})
    lines = checks(con, d["doc_id"])
    return {"doc_id": d["doc_id"], "file": d["file_name"], "intake": it["status"], "pages": pages, "lines": lines,
            "next": next((f"{x['stamp']}: {x['step']}" for x in pages if x["step"] != "done"), "Every page is done: intake_done.")}


def checks(con, doc_id: str) -> dict:
    """The module's check lines for one document: ORDER CHECK, MARK CHECK, FLAG COUNT, BANK CHECK."""
    looks = list(_latest_looks(con, doc_id).values())
    all_looks = con.execute("SELECT * FROM page_reviews WHERE intake_doc = ?", (doc_id,)).fetchall()
    order = sum(1 for r in all_looks if (int(r["text_bytes_layout"] or 0) > 0 or int(r["text_bytes_tess"] or 0) > 0)
                and not (r["eyes_on_note"] or "").strip())
    marks = sum(1 for r in all_looks if r["contested_flag"] == "yes" and not (r["mark_status"] or "").startswith("resolved"))
    flags = {}
    for r in looks:
        for f in [x.strip() for x in (r["flag"] or "").split(";") if x.strip()]:
            flags[f] = flags.get(f, 0) + 1
    unbanked = con.execute("SELECT count(*) FROM pages WHERE doc_id = ? AND bank_id IS NULL", (doc_id,)).fetchone()[0]
    return {"order": f"ORDER CHECK: {order} rows with text before eyes",
            "mark": f"MARK CHECK: {marks} contested fields unresolved",
            "flags": f"FLAG COUNT: {sum(flags.values())}" + (" — " + ", ".join(f"{k}: {v}" for k, v in sorted(flags.items())) if flags else ""),
            "bank": f"BANK CHECK: {unbanked} pages unbanked",
            "counts": {"order": order, "marks_unresolved": marks, "flags": flags, "unbanked": unbanked}}


def finish(con, doc_id: str, *, who: str, kind: str = None, title: str = None, date: str = None) -> dict:
    """Completion: every page looked at before its text was read, every contested mark resolved, every page's comparison
    written, every page banked. Then the document joins the record, and what it may bear on is listed. With a kind and a
    title (and its own date, if it has one) it is also filed out of the Inbox in the same step (Andy, 17 November 2026:
    a document out of the Inbox has been processed). If it can't be filed, intake still completes and says why the file
    stayed in the Inbox."""
    who = _who(who, "finishing the intake")
    d = _doc(con, doc_id)
    it = _intake(con, d["doc_id"])
    if not it:
        raise ArepoError(f"{d['doc_id']} hasn't been started. Start it with intake_start.")
    if it["status"] == "complete":
        raise ArepoError(f"{d['doc_id']} is already taken in.")
    begin_write(con)
    try:
        looks = _latest_looks(con, d["doc_id"])
        pages = con.execute("SELECT * FROM pages WHERE doc_id = ? ORDER BY page_num", (d["doc_id"],)).fetchall()
        c = checks(con, d["doc_id"])
        failing = []
        if [p["page_num"] for p in pages] != list(range(1, it["pages"] + 1)):
            failing.append(f"the pages don't run 1 to {it['pages']}")
        not_looked = [p["stamp"] for p in pages if p["page_id"] not in looks]
        if not_looked:
            failing.append(f"{len(not_looked)} {'page' if len(not_looked) == 1 else 'pages'} not looked at ({', '.join(not_looked[:5])})")
        if c["counts"]["order"]:
            failing.append(c["order"])
        if c["counts"]["marks_unresolved"]:
            failing.append(c["mark"])
        no_note = [p["stamp"] for p in pages if p["page_id"] in looks and not (looks[p["page_id"]]["disagreement_note"] or "").strip()]
        if no_note:
            failing.append(f"{len(no_note)} {'page' if len(no_note) == 1 else 'pages'} without the comparison of text and page ({', '.join(no_note[:5])})")
        if c["counts"]["unbanked"]:
            failing.append(c["bank"])
        if failing:
            raise ArepoError(f"{d['doc_id']} isn't complete, so it stays unread: " + "; ".join(failing) + f". ({c['flags']}.)")
        body = "\n\n".join(f"--- page {p['page_num']} ({p['stamp']}) ---\n" +
                           con.execute("SELECT text FROM bank WHERE bank_id = ?", (p["bank_id"],)).fetchone()[0] for p in pages)
        con.execute("UPDATE bank SET text = ? WHERE bank_id = ? AND text = ''", (body, it["bank_file"]))
        t = now()
        con.execute("UPDATE intakes SET status = 'complete', completed_at = ?, completed_by = ? WHERE doc_id = ?", (t, who, d["doc_id"]))
        con.execute("UPDATE documents SET status = 'in record' WHERE doc_id = ?", (d["doc_id"],))
        line = (f"INTAKE COMPLETE: {d['file_name']} — {it['pages']} pages, {len(looks)} eyes-on, "
                f"{sum(1 for r in looks.values() if r['extract_methods'])} extracted, ORDER CHECK 0, MARK CHECK 0")
        vouch(con, [("document", d["doc_id"]), ("bank", it["bank_file"])], who, "intake-complete", d["doc_id"],
              {"pages": it["pages"], "flags": c["counts"]["flags"], "bank_file": it["bank_file"]})
        con.commit()
    except Exception:
        con.rollback()
        raise
    from .review import bears_on_document
    bears = bears_on_document(con, d["doc_id"])
    stamps = [p["stamp"] for p in pages]
    lines = [c["mark"], c["flags"], c["bank"], line]
    filed, not_filed = None, None
    if not (kind or title):
        not_filed = "No kind and title were given, so it stays in the Inbox: file it with file_away."
    else:
        from .filing import FilingInterrupted, file_away
        try:
            filed = file_away(con, d["doc_id"], kind=kind, title=title, date=date, who=who)
        except Exception as e:          # intake is complete whatever happens here; the filing waits
            if con.in_transaction:
                con.rollback()
            why = str(e) if isinstance(e, ArepoError) else f"Filing it failed ({type(e).__name__}: {e})."
            not_filed = (f"{why} A filing was interrupted: the next filing puts it right, and if it can't, tell Andy." if isinstance(e, FilingInterrupted)
                         else f"{why} It stays in the Inbox: file it with file_away once that's sorted.")
    filing = f"FILED: {filed['from']} → {filed['to']}" if filed else f"NOT FILED: {not_filed}"
    return {"doc_id": d["doc_id"], "lines": lines, "filing": filing, "stamps": stamps, "bears_on": bears, "filed": filed,
            "not_filed": not_filed,
            "next": ("The document is in the record. Now, as analysis: open its pages, tell the person in a few lines what it is and what it "
                     "may bear on (the list here), and propose any facts it supports (propose_fact, citing its stamps) for their tick. "
                     "An evidence-wanted item it settles: mark it held, settled by its stamp.")}


def tray(con) -> dict:
    """What's waiting: documents that have arrived and not been started, and intakes in progress."""
    waiting = [dict(r) for r in con.execute("SELECT doc_id, file_name, source_location, added_at FROM documents d WHERE status = 'received' "
                                            "AND NOT EXISTS (SELECT 1 FROM intakes i WHERE i.doc_id = d.doc_id) AND " + not_hidden("d.doc_id") + " ORDER BY doc_id")]
    going = []
    for it in con.execute("SELECT i.*, d.file_name FROM intakes i JOIN documents d USING(doc_id) WHERE i.status = 'open' AND " + not_hidden("i.doc_id") + " ORDER BY i.doc_id"):
        done = con.execute("SELECT count(DISTINCT page_id) FROM page_reviews WHERE intake_doc = ? AND disagreement_note IS NOT NULL",
                           (it["doc_id"],)).fetchone()[0]
        going.append({"doc_id": it["doc_id"], "file": it["file_name"], "pages": it["pages"], "pages_done": done})
    return {"waiting": waiting, "in_progress": going,
            "note": "New documents wait here until intake reads them, page by page, eyes first. Until then they're unread."}
