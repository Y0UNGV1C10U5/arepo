"""Everything that arrives goes into the intake tray as a PDF (stage D, call 19).

Intake reads PDFs and pictures, page by page, eyes first. Anything else that arrives is made into a PDF first, kept beside
its original, and both are fingerprinted:
- an email (.eml) becomes a PDF of its headers and its words; each attachment is saved beside it and goes in the tray on
  its own (a PDF or picture as it is, a text file or web page made into a PDF);
- a saved web page (.html), a text file (.txt, .md) or a data file (.json, such as a read of the court's portal) becomes a
  PDF of itself;
- a recording goes in as its transcript, made into a PDF that names the recording and its fingerprint (a transcript is
  machine-made: a finding aid; the recording is the evidence).
A Word or other office file is refused with the plain message to save it as a PDF (whether intake should convert those
itself is Andy's question 7). Pages are made offline: anything an email or a web page would fetch from the internet (a
tracking picture, a remote image, a script) is left out and named, so nothing is fetched and nobody learns it was opened.
The PDF is made by a program beside Arepo: LibreOffice, Chrome or Chromium printing headless, or wkhtmltopdf, whichever this
computer has and works. Nothing already in the case folder is changed or written over."""
from __future__ import annotations

import email
import email.policy
import hashlib
import html
import io
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import tempfile
import time
import unicodedata

from .db import ArepoError, audit, begin_write, now, sha256_file

IMAGE_EXT = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".gif", ".bmp", ".webp")
AS_IS = (".pdf",) + IMAGE_EXT
TEXT_EXT = (".txt", ".text", ".md", ".markdown", ".log")
DATA_EXT = (".json",)
WEB_EXT = (".html", ".htm", ".xhtml")
MAIL_EXT = (".eml",)
SOUND_EXT = (".mp3", ".m4a", ".wav", ".aac", ".ogg", ".oga", ".opus", ".flac", ".amr", ".3gp", ".mp4", ".mov", ".webm", ".m4v", ".wma", ".caf")
OFFICE_EXT = (".doc", ".docx", ".odt", ".rtf", ".pages", ".xls", ".xlsx", ".ods", ".csv", ".ppt", ".pptx", ".odp", ".key", ".numbers")
ARRIVALS = ("Inbox",)
TIMEOUT = 180
STYLE = ("body{font-family:'DejaVu Sans','Liberation Sans',Arial,sans-serif;font-size:11pt;line-height:1.35;margin:0}"
         ".made{border:1px solid #888;padding:6pt 8pt;margin:0 0 12pt 0;font-size:9pt;color:#222}"
         "table.h{border-collapse:collapse;margin:0 0 12pt 0}table.h td{padding:2pt 8pt 2pt 0;vertical-align:top}"
         "table.h td.k{font-weight:bold;white-space:nowrap}pre{white-space:pre-wrap;word-wrap:break-word;font-family:'DejaVu Sans Mono',"
         "'Liberation Mono',monospace;font-size:9.5pt}")


# ------------------------------------------------------------------------------------------------ making the PDF
# The page's own rule, which every browser keeps: no script runs and nothing is fetched (offline() has already taken
# them out; this holds even if something got past it). Styles written in the page and pictures already here still work.
NOTHING_FETCHED = "default-src 'none'; style-src 'unsafe-inline'; img-src data: file:; font-src data: file:"


def _page(title: str, made: str, body: str) -> str:
    return (f'<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="{NOTHING_FETCHED}">'
            f'<title>{html.escape(title)}</title><style>{STYLE}</style></head>'
            f'<body><div class="made">{made}</div>{body}</body></html>')


def _made(kind: str, name: str, sha: str, extra: str = "") -> str:
    return (f"Made into a PDF for intake by Arepo on {now()[:10]} from {html.escape(kind)} <b>{html.escape(name)}</b> "
            f"(fingerprint sha256 {sha}). The original is kept beside this file.{extra}")


REMOTE = re.compile(r"""(?is)<(script|iframe|object|embed|link|base|meta\s+http-equiv)\b[^>]*>(?:.*?</\1\s*>)?""")
REMOTE_IMG = re.compile(r"""(?is)<img\b[^>]*?\bsrc\s*=\s*["']?((?:https?:)?//[^"'\s>]+)[^>]*>""")
REMOTE_URL = re.compile(r"""(?i)url\(\s*["']?(?:https?:)?//[^)]*\)""")
ON_ATTR = re.compile(r"""(?i)\s+on[a-z]+\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)""")


def offline(markup: str) -> tuple:
    """(the page with everything it would fetch from the internet left out, the addresses left out)."""
    left = [m.group(1) for m in REMOTE_IMG.finditer(markup)]
    markup = REMOTE_IMG.sub(lambda m: f"<span>[picture from the internet not loaded: {html.escape(m.group(1))[:200]}]</span>", markup)
    markup = REMOTE.sub("", markup)
    markup = REMOTE_URL.sub("none", markup)
    markup = ON_ATTR.sub("", markup)
    return markup, left


def _ok(pdf: str) -> bool:
    if not os.path.isfile(pdf) or os.path.getsize(pdf) < 200:
        return False
    try:
        out = subprocess.run(["pdfinfo", pdf], capture_output=True, timeout=60).stdout.decode("utf-8", "replace")
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return True
    m = re.search(r"^Pages:\s+(\d+)", out, re.M)
    return bool(m and int(m.group(1)) >= 1)


def _run(args: list, timeout: float) -> None:
    """Run a PDF maker in its own process group. If it doesn't finish in time, the whole group is killed, not just the program
    started (LibreOffice's launcher starts a second process that would outlive it), and reaped; then TimeoutExpired is raised."""
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    try:
        proc.communicate(timeout=timeout)
    except BaseException:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        proc.kill()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        for pipe in (proc.stdout, proc.stderr):
            if pipe:
                pipe.close()
        raise


def _with_libreoffice(src: str, work: str) -> str:
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe:
        return ""
    if exe.startswith("/snap/"):
        # A snap has its own /tmp and can't see this one: it works in its own folder in the home folder, and the PDF
        # comes back here.
        own = os.path.expanduser(f"~/snap/{os.path.basename(exe).split('.')[0]}/common")
        try:
            os.makedirs(own, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=own) as snap_work:
                made = _libreoffice(exe, shutil.copy(src, snap_work), snap_work)
                return shutil.copy(made, work) if made else ""
        except OSError:
            return ""
    return _libreoffice(exe, src, work)


def _libreoffice(exe: str, src: str, work: str) -> str:
    profile = os.path.join(work, "lo-profile")
    # Opened as a Writer document, not a web page: LibreOffice 7.4's web-page route leaves page 1 blank and drops the
    # first lines, which are the ones saying what the PDF was made from.
    _run([exe, f"-env:UserInstallation=file://{profile}", "--headless", "--norestore", "--nolockcheck",
          "--infilter=HTML (StarWriter)", "--convert-to", "pdf:writer_pdf_Export", "--outdir", work, src], TIMEOUT)
    out = os.path.join(work, os.path.splitext(os.path.basename(src))[0] + ".pdf")
    return out if _ok(out) else ""


def _with_chrome(src: str, work: str) -> str:
    exe = next((shutil.which(n) for n in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser") if shutil.which(n)), None)
    if not exe:
        return ""
    out = os.path.join(work, "chrome.pdf")
    # No --blink-settings=scriptEnabled=false: Chrome 157 silently makes no PDF with it. The page's own rule
    # (NOTHING_FETCHED) keeps every script from running instead.
    args = [exe, "--headless=new", "--disable-gpu", "--no-first-run", "--disable-background-networking", "--disable-component-update",
            "--disable-sync", "--no-pdf-header-footer", f"--user-data-dir={os.path.join(work, 'chrome-profile')}",
            f"--print-to-pdf={out}", "file://" + os.path.abspath(src)]
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        args.insert(1, "--no-sandbox")          # Chrome won't start as the administrator without it
    try:
        _run(args, 60)
    except subprocess.TimeoutExpired:
        return ""
    return out if _ok(out) else ""


def _with_wkhtmltopdf(src: str, work: str) -> str:
    exe = shutil.which("wkhtmltopdf")
    if not exe:
        return ""
    out = os.path.join(work, "wk.pdf")
    _run([exe, "--quiet", "--disable-javascript", "--enable-local-file-access", "--encoding", "utf-8", src, out], TIMEOUT)
    return out if _ok(out) else ""


MAKERS = (("LibreOffice", _with_libreoffice), ("Chrome", _with_chrome), ("wkhtmltopdf", _with_wkhtmltopdf))
MADE = re.compile(r'(?is)<div class="made">(.*?)</div>')


def _letters(text: str) -> str:
    """Only the letters and digits, as a PDF reader gives them back: line breaks, ligatures and quote marks can't differ."""
    return "".join(c for c in unicodedata.normalize("NFKC", text) if c.isalnum()).lower()


def _faithful(pdf: str, markup: str) -> bool:
    """Does the PDF say, in words a reader can find, what it was made from (the "made" lines at its top)? A program can
    make a PDF that looks fine and has lost them. True when there's nothing to check. When it can't be checked (no pdftotext,
    or it doesn't finish), False: a PDF nobody could read back is never kept as faithful (the outside review's B20)."""
    m = MADE.search(markup)
    if not m:
        return True
    want = _letters(html.unescape(re.sub(r"<[^>]+>", " ", m.group(1))))
    try:
        got = subprocess.run(["pdftotext", pdf, "-"], capture_output=True, timeout=60).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return False
    return want in _letters(got)


def page_to_pdf(markup: str, name: str) -> tuple:
    """(the PDF's bytes, the program that made it) from a page of HTML, made offline. Tries each program this computer has."""
    if MADE.search(markup) and not shutil.which("pdftotext"):
        raise ArepoError("pdftotext isn't on this computer, so a PDF made here can't be checked against what it was made from. "
                         "Install it (on Ubuntu: sudo apt install poppler-utils), then try again. Nothing was added.")
    with tempfile.TemporaryDirectory() as work:
        src = os.path.join(work, re.sub(r"[^\w.-]+", "_", os.path.splitext(name)[0])[:60] + ".html")
        with open(src, "w", encoding="utf-8") as f:
            f.write(markup)
        tried, lost = [], []
        for maker, fn in MAKERS:
            try:
                out = fn(src, work)
            except (OSError, subprocess.SubprocessError):
                out = ""
            if out and not _faithful(out, markup):
                lost.append(maker)
                out = ""
            if out:
                with open(out, "rb") as f:
                    return f.read(), maker
            tried.append(maker)
    if lost:
        raise ArepoError(f"{' and '.join(lost)} made a PDF that lost the lines saying what it was made from, so it wasn't kept. "
                         "Update LibreOffice, or make the PDF another way and put that in the tray. Nothing was added.")
    raise ArepoError("None of the programs that make PDFs worked on this computer (tried LibreOffice, Chrome and wkhtmltopdf). "
                     "Install LibreOffice (on Ubuntu: sudo apt install libreoffice-writer), then try again. Nothing was added.")


# ------------------------------------------------------------------------------------------------ each kind of arrival
def _decode(data: bytes) -> str:
    for enc in ("utf-8", "utf-16"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def _offline_note(left: list) -> str:
    if not left:
        return " Made offline: nothing was fetched from the internet."
    return (f" Made offline: {len(left)} {'picture' if len(left) == 1 else 'pictures'} it would have fetched from the internet "
            f"{'was' if len(left) == 1 else 'were'} left out, each named where it stood.")


def text_page(data: bytes, name: str, sha: str, kind: str = "the text file") -> str:
    text = _decode(data)
    if name.lower().endswith(DATA_EXT):
        try:
            text = json.dumps(json.loads(text), indent=2, ensure_ascii=False)
            kind = "the data file"
        except ValueError:
            pass
    return _page(name, _made(kind, name, sha), f"<pre>{html.escape(text)}</pre>")


def web_page(data: bytes, name: str, sha: str) -> str:
    markup, left = offline(_decode(data))
    extra = _offline_note(left)
    m = re.search(r"(?is)<body\b[^>]*>(.*)</body>", markup)
    head = re.search(r"(?is)<style\b[^>]*>.*?</style>", markup)
    inner = (head.group(0) if head else "") + (m.group(1) if m else markup)
    return _page(name, _made("the saved web page", name, sha, extra), inner)


def mail_page(msg, name: str, sha: str, attachments: list) -> str:
    rows = []
    for k in ("From", "To", "Cc", "Bcc", "Reply-To", "Date", "Subject", "Message-ID"):
        v = msg.get(k)
        if v:
            rows.append(f'<tr><td class="k">{k}</td><td>{html.escape(str(v))}</td></tr>')
    if attachments:
        listed = "<br>".join(f"{html.escape(a['name'])} ({a['bytes']:,} bytes, sha256 {a['sha256'][:16]}…)" for a in attachments)
        rows.append(f'<tr><td class="k">Attachments</td><td>{listed}</td></tr>')
    body = msg.get_body(preferencelist=("plain", "html"))
    left = []
    if body is None:
        words = "<p>[This email has no words of its own.]</p>"
    elif body.get_content_type() == "text/plain":
        words = f"<pre>{html.escape(_content(body))}</pre>"
    else:
        markup, left = offline(_content(body))
        m = re.search(r"(?is)<body\b[^>]*>(.*)</body>", markup)
        words = m.group(1) if m else markup
    extra = _offline_note(left) if left else ""
    return _page(msg.get("Subject") or name, _made("the email", name, sha, extra), f'<table class="h">{"".join(rows)}</table>{words}')


def _content(part) -> str:
    """A part's words, even when it names a character set Python doesn't know."""
    try:
        return part.get_content()
    except (LookupError, UnicodeDecodeError):
        return _decode(part.get_payload(decode=True) or b"")


def transcript_page(recording: str, rec_sha: str, transcript: str, by: str) -> str:
    with open(transcript, "rb") as f:
        text = _decode(f.read())
    name = os.path.basename(recording)
    made = (f"Transcript of the recording <b>{html.escape(name)}</b> ({os.path.getsize(recording):,} bytes, fingerprint sha256 {rec_sha}), "
            f"made by {html.escape(by)} and made into a PDF for intake by Arepo on {now()[:10]}. A transcript is machine-made: a finding aid. "
            "The recording is the evidence, and it is kept beside this file.")
    return _page(f"Transcript of {name}", made, f"<pre>{html.escape(text)}</pre>")


def _new_file(path: str, data: bytes, con=None) -> str:
    from .intake import _new_file as nf
    return nf(path, data, con)


def _arrived_before(con, sha: str):
    """The log entry of an earlier arrival of this very file (the same fingerprint) that put documents in the tray."""
    for (detail,) in con.execute("SELECT detail_json FROM audit WHERE action = 'arrive' AND detail_json LIKE ? ORDER BY seq", (f"%{sha}%",)):
        d = json.loads(detail)
        if d.get("sha256") == sha and d.get("in_tray"):
            return d
    return None


def _where(root: str, path: str) -> str:
    """A place as the record says it: relative to the case folder when it is inside it, otherwise as it is."""
    if not os.path.isabs(path) or " → " in path:
        return path
    rel = os.path.relpath(path, root).replace(os.sep, "/")
    return path if rel.startswith("..") else rel


def _said_place(con, place, docs: list):
    """Where an earlier arrival is said to be, unless a document it became is out of view (R101): then only its number and that it was
    taken out of view, never its place in the case folder, which holds its file name."""
    from .hidden import is_hidden
    gone = [d for d in docs if is_hidden(con, d)]
    return f"{', '.join(gone)} (taken out of view)" if gone else place


def _copy_of(con, root: str, ext: str, sha: str):
    """(where the earlier one is, the ids of the documents it became) if this very file, by fingerprint, is already in the
    record: a PDF or picture as a document, anything else as an earlier arrival that put documents in the tray. Else None."""
    if ext in AS_IS:
        rows = con.execute("SELECT doc_id, file_path FROM documents WHERE sha256 = ? OR held_sha256 = ? ORDER BY doc_id", (sha, sha)).fetchall()
        docs = [r["doc_id"] for r in rows]
        return (_said_place(con, _where(root, rows[0]["file_path"] or ""), docs), docs) if rows else _erased_copy(con, sha)
    was = _arrived_before(con, sha)
    return (_said_place(con, was.get("original"), list(was["in_tray"])), list(was["in_tray"])) if was else _erased_copy(con, sha)


def _erased_copy(con, sha: str):
    """The same file as one that was erased for good (R101): known by its fingerprint, so it is not taken in a second time."""
    from .erase import erased_copy
    return erased_copy(con, sha)


def _same_message(con, mid: str, content: str):
    """(an earlier arrival with this Message-ID and this content, one with this Message-ID and other content), either may be
    None. Only arrivals that put documents in the tray count."""
    same = differs = None
    for (detail,) in con.execute("SELECT detail_json FROM audit WHERE action = 'arrive' AND detail_json LIKE ? ORDER BY seq",
                                 (f"%{json.dumps(mid, ensure_ascii=False)}%",)):
        d = json.loads(detail)
        if d.get("message_id") != mid or not d.get("in_tray"):
            continue
        if d.get("content_sha256") == content:
            same = same or d
        else:
            differs = differs or d
    return same, differs


def _content_sha(msg, atts: list) -> str:
    """A fingerprint of what an email says, not of how it was delivered: the From, To, Cc, Date and Subject as text, the words
    of its plain and web-page bodies with the line endings made alike, and each attachment's fingerprint (sorted). The
    Received, Delivered-To and X- headers, which differ between two mailboxes' copies of one message, are left out."""
    def text(part):
        return _content(part).replace("\r\n", "\n").replace("\r", "\n") if part is not None else ""

    heads = []
    for k in ("From", "To", "Cc", "Date", "Subject"):
        try:
            heads.append(str(msg.get(k) or ""))
        except Exception:
            heads.append(" ".join(str(v) for name, v in msg.raw_items() if name.lower() == k.lower()))     # a header Python can't decode
    plain, page = msg.get_body(preferencelist=("plain",)), msg.get_body(preferencelist=("html",))
    body = {"headers": heads, "plain": text(plain if plain is not None and plain.get_content_type() == "text/plain" else None),
            "html": text(page if page is not None and page.get_content_type() == "text/html" else None),
            "attachments": sorted(a["sha256"] for a in atts)}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8", "replace")).hexdigest()


def _attachments(msg) -> list:
    atts = []
    for part in msg.iter_attachments():
        mail = part.get_content_type() == "message/rfc822"      # an email attached to the email (a forward)
        if mail:            # its payload is the attached message itself, so there is no decoded payload: keep the message whole
            inner = part.get_payload()
            data = inner[0].as_bytes() if isinstance(inner, list) and inner else b""
        else:
            data = part.get_payload(decode=True) or b""
        aname = _safe(part.get_filename() or f"attachment {len(atts) + 1}{'.eml' if mail else _ext_for(part.get_content_type())}")
        atts.append({"name": aname, "data": data, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                     "type": part.get_content_type(), "mail": mail})
    return atts


def _log_copy(con, who: str, root: str, original: str, sha: str, same_as: str, docs: list, how: str, extra: dict) -> dict:
    """A copy of something already in the record: nothing is made and nothing is added to the tray. It is written down once
    (one 'arrive' log entry naming what it is a copy of); asking again for the same file writes nothing more."""
    rel = _where(root, original)
    said = (f"{os.path.basename(original)} is a copy, {how}, of {same_as}, which became {', '.join(docs) or 'no document'}; "
            "nothing was added.")
    begin_write(con)
    try:
        for (detail,) in con.execute("SELECT detail_json FROM audit WHERE action = 'arrive' AND detail_json LIKE ? ORDER BY seq", (f"%{sha}%",)):
            d = json.loads(detail)
            if d.get("sha256") == sha and d.get("original") == rel and d.get("copy_of") is not None and not d.get("in_tray"):
                break                                    # already written down: said once
        else:
            why = "the same message, by its Message-ID and content" if "Message-ID" in how else f"a copy, {how}"
            audit(con, who, "arrive", None, {"original": rel, "sha256": sha, "same_as": same_as, "copy_of": docs, "why": why,
                                             "made": [], "in_tray": [], "not_taken": [], **extra})
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {"original": rel, "original_sha256": sha, "made": [], "in_tray": [], "not_taken": [], "copy_of": {"docs": docs, "original": same_as},
            "message": said}


def _safe(name: str) -> str:
    return re.sub(r"[^\w .,()&'+-]+", "_", name).strip(" ._")[:120] or "arrival"


MAX_NAME = 140          # bytes: the off-machine backup takes no more (about 143), and Linux refuses over 255
NUMBER_ROOM = len(" (9999)")        # _new_file adds ' (2)' and so on beside a name that is taken; that must fit inside MAX_NAME too
OWN_STEM = 60           # characters: how much of an email's or a file's own name goes into a name an arrival makes


def _fit(stem: str, ending: str = "", own: int = OWN_STEM) -> str:
    """The one place a name an arrival makes is cut to length: stem + ending, at most MAX_NAME bytes (UTF-8) even with a
    ' (9999)' added by _new_file. The stem is cut to `own` characters (None: not cut that way), then further, a whole
    character at a time, until it fits. The ending (' email.pdf', '.png') is never cut, unless it alone can't fit."""
    room = MAX_NAME - NUMBER_ROOM
    while len(ending.encode("utf-8")) > room - 1:       # an absurd ending: its front is kept, so the name still can be written
        ending = ending[:-1]
    stem = stem[:own] if own else stem
    while stem and len((stem + ending).encode("utf-8")) > room:
        stem = stem[:-1]
    return (stem.rstrip(" ._") or "arrival") + ending


def _made_name(name: str, tail: str = "", ext: str = None) -> str:
    """The name of a file made from the file `name`: its own stem (cut), then `tail` (' email', ' transcript') and the ending
    (the file's own ending unless ext says another, like '.pdf')."""
    stem, own_ext = os.path.splitext(_safe(name))
    return _fit(stem[:OWN_STEM] + tail, own_ext if ext is None else ext, own=None)


def _attachment_name(mail_name: str, att_name: str) -> str:
    """'<the email's stem> attachment <the attachment's stem><its ending>', each stem cut to about 60 characters."""
    stem, ext = os.path.splitext(att_name)
    return _fit(f"{os.path.splitext(_safe(mail_name))[0][:OWN_STEM]} attachment {stem[:OWN_STEM]}", ext, own=None)


# ------------------------------------------------------------------------------------------------ into the tray
def _clean_up(trail: dict) -> int:
    """Remove the files one failed arrival made (and the day's arrivals folder, if it made that and it is now empty).
    Only what the call itself made: never a file that was there before. Returns how many files it removed."""
    gone = 0
    for f in reversed(trail["files"]):
        try:
            if os.path.isfile(f) and not os.path.islink(f):
                os.remove(f)
                gone += 1
        except OSError:
            pass
    for d in trail["folders"]:                  # deepest first; a folder with anything else in it is left
        try:
            os.rmdir(d)
        except OSError:
            pass
    return gone


def arrive(con, path: str, *, who: str, source: str = None, transcript: str = None, transcribed_by: str = None,
           allow_outside: bool = False) -> dict:
    """Put an arrival in the intake tray as a PDF (or as the PDF or picture it already is). The original is kept: a file
    from outside the case folder is copied into its Inbox; whatever is made from it is saved beside it under a new name.
    Returns the documents now in the tray, what was made, and anything that couldn't go in, with why. If the whole arrival
    fails, the files this call made (and only those) are removed again, and the error says so."""
    trail = {"files": [], "folders": []}
    try:
        return _arrive(con, path, who, source, transcript, transcribed_by, allow_outside, trail)
    except BaseException as e:
        if con.in_transaction:
            con.rollback()
        gone = _clean_up(trail)
        if gone and isinstance(e, ArepoError):
            said = re.sub(r"\s*Nothing was added\.?\s*$", "", str(e)).rstrip()
            raise ArepoError(f"{said} The {gone} {'file' if gone == 1 else 'files'} this arrival had made {'were' if gone > 1 else 'was'} "
                             "removed again, and nothing was added.") from e
        if gone and hasattr(e, "add_note"):
            e.add_note(f"The {gone} {'file' if gone == 1 else 'files'} this arrival had made {'were' if gone > 1 else 'was'} removed again; nothing was added.")
        raise


def _arrive(con, path, who, source, transcript, transcribed_by, allow_outside, trail) -> dict:
    from .drafts import case_folder, confined, locate
    from .intake import add_document
    who = (who or "").strip()
    if not who:
        raise ArepoError("Say who is putting it in the tray: a person's name, or the AI's.")
    real, kept = locate(con, path, allow_outside)
    name = os.path.basename(real)
    ext = os.path.splitext(name)[1].lower()
    if ext in OFFICE_EXT:
        raise ArepoError(f"{name} is an office file ({ext}). Intake reads PDFs and pictures: save it as a PDF (in Word or LibreOffice: "
                         "File, then Save As or Export as PDF) and put that in the tray. Nothing was added.")
    if ext in SOUND_EXT and not transcript:
        raise ArepoError(f"{name} is a recording. Intake reads PDFs and pictures, so a recording goes in as its transcript: transcribe it, "
                         "save the words as a text file, and pass it as the transcript with who or what transcribed it. Nothing was added.")
    if ext not in AS_IS + TEXT_EXT + DATA_EXT + WEB_EXT + MAIL_EXT + SOUND_EXT:
        raise ArepoError(f"{name} is a kind of file ({ext or 'no ending'}) intake can't read or make into a PDF here. Save it as a PDF and "
                         "put that in the tray. Nothing was added.")
    folder = os.path.join(case_folder(con), *ARRIVALS, f"{now()[:10]} arrivals")
    confined(con, os.path.join(folder, "x"))
    d = folder
    while not os.path.isdir(d):                        # the folders this call will make, so it may take them away again
        trail["folders"].append(d)
        d = os.path.dirname(d)

    def make_file(where: str, data: bytes) -> str:
        made_at = _new_file(where, data, con)
        trail["files"].append(made_at)                 # every file this call makes, as it is made
        return made_at

    sha = sha256_file(real)
    root, msg, atts, mid, content, same_id, raw = case_folder(con), None, [], None, None, None, None
    if ext in MAIL_EXT:                 # read the email first: whether it is a copy of one already here decides if anything is made
        with open(real, "rb") as f:
            raw = f.read()                  # kept: part 1's header reader takes these bytes (R119)
        msg = email.message_from_bytes(raw, policy=email.policy.default)
        atts = _attachments(msg)
        mid, content = (str(msg.get("Message-ID") or "").strip() or None), _content_sha(msg, atts)
    was = _copy_of(con, root, ext, sha)           # the same file again would become a second copy of the same documents
    how = "by fingerprint"
    if was is None and content:                   # the same message in other bytes, whose document was erased for good (R101)
        was, how = _erased_copy(con, content), "by its content"
    if was is None and mid:                       # the same message in other bytes (another mailbox's copy)
        same, differs = _same_message(con, mid, content)
        if same:
            was, how = (_said_place(con, same.get("original"), list(same["in_tray"])), list(same["in_tray"])), "by its Message-ID and content"
        elif differs:
            same_id = _said_place(con, differs.get("original"), list(differs["in_tray"]))     # same Message-ID, other content: it goes in, flagged
    if was:
        return _log_copy(con, who, root, real, sha, was[0], was[1], how,
                         {"message_id": mid, "content_sha256": content} if ext in MAIL_EXT else {})
    original = real
    if kept is None:                                   # from outside the case folder: the original is copied in first
        os.makedirs(folder, exist_ok=True)
        with open(real, "rb") as f:
            original = make_file(os.path.join(folder, _made_name(name)), f.read())
        if sha256_file(original) != sha:
            raise ArepoError(f"The copy of {name} doesn't match the original. Check the disk; nothing was added.")
    src = (source or "").strip()
    made, in_tray, not_taken = [], [], []

    def save_pdf(markup: str, file_name: str, what: str, src: str, src_sha: str) -> str:
        """file_name is the name the PDF is to have (already cut to length by _made_name)."""
        data, maker = page_to_pdf(markup, os.path.splitext(file_name)[0])
        os.makedirs(folder, exist_ok=True)
        out = make_file(os.path.join(folder, file_name), data)
        # The file it was made from, with its fingerprint, so filing away can take that file with it (R109).
        made.append({"file": out, "sha256": sha256_file(out), "from": what, "made_by": maker, "from_file": src, "from_sha256": src_sha})
        return out

    pending, kept_beside, kept_groups, email_pdf = [], [], [], None

    def keep(saved: str, a: dict, why: str, group: str):
        """An attachment saved beside the email that doesn't go in the tray: listed with its reason, and its fingerprint is logged."""
        not_taken.append({"file": os.path.basename(saved), "why": why})
        kept_groups.append({"file": os.path.basename(saved), "group": group})
        kept_beside.append({"file": os.path.basename(saved), "at": saved, "sha256": a["sha256"]})

    def tray(file_path: str, said: str):
        pending.append((file_path, said))      # into the tray at the end, all together (the outside review's C18)

    if ext in AS_IS:
        tray(original, src or "arrived as it is")
    elif ext in SOUND_EXT:
        try:
            transcript = locate(con, transcript, allow_outside)[0]
        except ArepoError:
            raise ArepoError(f"The transcript {transcript} isn't a file in the case folder. Save it there, then try again. Nothing was added.") from None
        by = (transcribed_by or "").strip()
        if not by:
            raise ArepoError("Say who or what made the transcript (a person, or the program and its model). Nothing was added.")
        pdf = save_pdf(transcript_page(original, sha, transcript, by), _made_name(name, " transcript", ".pdf"), f"the recording {name}",
                       original, sha)
        tray(pdf, (src + "; " if src else "") + f"transcript of the recording {name} (sha256 {sha[:16]}…), made by {by}")
    elif ext in MAIL_EXT:
        subject = msg.get("Subject") or "email"
        pdf = email_pdf = save_pdf(mail_page(msg, name, sha, atts), _made_name(name, " email", ".pdf"), f"the email {name}", original, sha)
        said = (src + "; " if src else "") + f"email '{subject}' from {msg.get('From') or 'unknown sender'}, {msg.get('Date') or 'undated'}"
        tray(pdf, said)
        for a in atts:
            os.makedirs(folder, exist_ok=True)
            saved = make_file(os.path.join(folder, _attachment_name(name, a["name"])), a["data"])
            kind = _kind(a)
            asaid = f"attachment '{a['name']}' to the email '{subject}' ({in_tray[0]['doc_id'] if in_tray else name})"
            if kind == "forwarded_email":
                keep(saved, a, f"{a['name']} is a forwarded email, kept beside the email; take it in as an arrival of its own if it matters.", kind)
            elif kind == "document":
                tray(saved, asaid)
            elif kind == "made_pdf":
                try:
                    page = (web_page(a["data"], a["name"], a["sha256"]) if os.path.splitext(a["name"])[1].lower() in WEB_EXT
                            else text_page(a["data"], a["name"], a["sha256"], "the attachment"))
                    tray(save_pdf(page, _fit(os.path.splitext(os.path.basename(saved))[0], ".pdf", own=None), a["name"], saved, a["sha256"]), asaid)
                except ArepoError as e:      # one attachment that can't be made into a PDF doesn't sink the email: it stays beside it
                    keep(saved, a, f"{a['name']} couldn't be made into a PDF, so it is kept beside the email: {e}", "no_pdf")
            elif kind == "picture":             # Andy, 18 November 2026: "images ignored ... text in the record not images"
                keep(saved, a, f"{a['name']} is a picture, so it is kept on file beside the email and not made a document; "
                               "take it in on its own if it matters.", kind)
            else:
                keep(saved, a, (f"{a['name']} is an office file: save it as a PDF and put that in the tray." if kind == "office_file"
                                else f"{a['name']} ({a['type']}) isn't a kind of file intake can read; it's kept beside the email."), kind)
    else:
        with open(original, "rb") as f:
            data = f.read()
        markup = web_page(data, name, sha) if ext in WEB_EXT else text_page(data, name, sha)
        pdf = save_pdf(markup, _made_name(name, "", ".pdf"), f"the {'web page' if ext in WEB_EXT else 'file'} {name}", original, sha)
        tray(pdf, (src + "; " if src else "") + f"made from {name} (sha256 {sha[:16]}…)")
    # Every document the arrival makes goes into the tray with the arrival's own log entry, in one go: if anything fails,
    # none of it is in the record (the files made on disk stay, new and unread).
    head_line, head_why, head_search = None, None, None
    if ext in MAIL_EXT:
        head_line, head_why = _header_line(raw)
        if head_line is not None:
            head_search, head_why = _header_search(head_line)
            head_line = head_line if head_search is not None else None
    begin_write(con)
    try:
        email_doc = None
        for file_path, said in pending:
            try:
                res = add_document(con, file_path, who=who, source=said, commit=False)
                in_tray.append({"doc_id": res["doc_id"], "file": res["file"]})
                if ext in MAIL_EXT and email_doc is None and file_path == email_pdf:
                    email_doc = res["doc_id"]          # the email's own page, not an attachment
            except ArepoError as e:
                if not con.in_transaction:          # it failed part way through writing: the whole arrival stops
                    raise
                not_taken.append({"file": os.path.basename(file_path), "why": str(e)})
        rel = lambda p: os.path.relpath(p, case_folder(con)).replace(os.sep, "/")
        logged = {"original": rel(original), "sha256": sha,
                  "made": [{"file": rel(m["file"]), "sha256": m["sha256"], "made_by": m["made_by"], "from_file": rel(m["from_file"]),
                            "from_sha256": m["from_sha256"]} for m in made],
                  "in_tray": [d["doc_id"] for d in in_tray], "not_taken": [n["file"] for n in not_taken]}
        if ext in MAIL_EXT:
            logged["message_id"], logged["content_sha256"] = mid, content
            if same_id:
                logged["same_message_id_as"] = same_id
        if kept_beside:                 # each attachment kept beside the email, with its fingerprint (a forwarded email's included)
            logged["kept_beside"] = [{**k, "at": rel(k["at"])} for k in kept_beside]     # 'at': where it is, so the check finds it
        if ext in SOUND_EXT and os.path.realpath(transcript).startswith(case_folder(con) + os.sep):
            logged["transcript"] = {"file": rel(transcript), "sha256": sha256_file(transcript)}   # kept with the recording (R109)
        audit(con, who, "arrive", in_tray[0]["doc_id"] if in_tray else None, logged)
        if ext in MAIL_EXT:                       # R119: the email's delivery headers, in this same transaction, after the arrival's line
            if email_doc is None:
                head_line, head_why = None, "no_page"
            if head_line is not None:
                audit(con, who, "email-headers", email_doc, head_line)
                con.execute("INSERT INTO search_index(kind, object_id, title, text) VALUES ('email', ?, ?, ?)",
                            (email_doc, f"Email headers of {email_doc}", head_search))
        con.commit()
    except Exception:
        con.rollback()
        raise
    msg = (f"{len(in_tray)} {'document is' if len(in_tray) == 1 else 'documents are'} in the tray, unread until intake reads them"
           + (f": {', '.join(d['doc_id'] for d in in_tray)}" if in_tray else "") + ".")
    if same_id:
        msg += f" It has the same Message-ID as {same_id} but different content, so it went in as new: flagged."
    said_headers = {}
    if ext in MAIL_EXT:
        said_headers = {"headers": "not recorded" if head_line is None else "recorded", **({"headers_why": head_why} if head_line is None else {})}
        msg += f" Headers not recorded ({head_why})." if head_line is None else " Headers recorded."
    if not_taken:
        msg += f" {len(not_taken)} couldn't go in: " + "; ".join(f"{n['file']}: {n['why']}" for n in not_taken)
    return {"original": os.path.relpath(original, case_folder(con)).replace(os.sep, "/"), "original_sha256": sha,
            "made": [{**m, "file": os.path.relpath(m["file"], case_folder(con)).replace(os.sep, "/"),
                      "from_file": os.path.relpath(m["from_file"], case_folder(con)).replace(os.sep, "/")} for m in made],
            "in_tray": in_tray, "not_taken": not_taken, "kept_beside": kept_groups, "message": msg, **said_headers, **({"same_message_id_as": same_id} if same_id else {})}


def _kind(a: dict) -> str:
    """What an email's attachment becomes: 'forwarded_email' (kept beside), 'document' (a PDF or picture, as it is),
    'picture' (a picture inside an email: kept on file beside it, not made a document, unless PICTURES is switched on),
    'made_pdf' (a text, data or web file, made into a PDF), 'office_file' or 'other_kind' (kept beside). The real arrival and
    the dry run both ask this, so they can't drift apart."""
    aext = os.path.splitext(a["name"])[1].lower()
    if a["mail"]:
        return "forwarded_email"
    if aext in AS_IS:
        return "picture" if aext in IMAGE_EXT and not PICTURES else "document"
    if aext in TEXT_EXT + DATA_EXT + WEB_EXT:
        return "made_pdf"
    return "office_file" if aext in OFFICE_EXT else "other_kind"


def _ext_for(content_type: str) -> str:
    import mimetypes
    return mimetypes.guess_extension(content_type or "") or ""


# ------------------------------------------------------------------------------------------------ the whole Inbox at once (R116)
WORKING = re.compile(r"^\d{4}-\d{2}-\d{2} (arrivals|intake)$")      # Arepo's own working folders in the Inbox
STILL_ARRIVING = 120                                                # seconds: a file changed this recently may still be being written
MAX_FAILURES = 3
LOCK_RETRIES = 3        # a record locked by another program: the same file is tried again this many times...
LOCK_WAIT = 5           # ...this many seconds apart (a test sets this to 0)
LOCKED_SAID = ("Stopped: another program is writing to the record (it was locked, and still was after {n} more tries). Nothing was lost and "
               "no file was marked as failed. Run it again when no Hillside chat is working.")
BATCH = 50
SMALL_PICTURE = 20000        # bytes: a picture under this is usually a signature logo (only counted, and only when pictures are taken)
# Andy's blanket rule, 18 November 2026: "images ignored ... text in the record not images". A picture inside an email stays on
# file beside the email, is logged there, and is not made a document. A picture that arrives on its own is still taken (he put it
# there himself). True takes pictures inside emails as documents again ('arepo arrive --pictures', 'arepo arrive-inbox --pictures').
PICTURES = False
KEPT_SAID = {"forwarded_email": "forwarded email", "office_file": "office file", "picture": "picture", "other_kind": "other kind",
             "no_pdf": "could not be made into a PDF", "not_added": "not added by the tray"}
KEPT = ("forwarded_email", "office_file", "picture", "other_kind", "no_pdf", "not_added")      # why an attachment stays beside its email
GROUPS = ("office_file", "recording", "unreadable_kind", "name_used", "no_maker", "other")
COLUMNS = ["file", "outcome", "document ids", "reason"]


def _kept_said(kept: dict) -> str:
    """'forwarded email 1, office file 2, ...': the attachments kept beside their email, by reason. Numbers only."""
    return ", ".join(f"{KEPT_SAID[k]} {kept[k]}" for k in KEPT)


def _group(why: str) -> str:
    """Which kind of refusal a plain-English ArepoError message is."""
    for key, words in (("office_file", ("office file",)), ("recording", ("is a recording",)), ("unreadable_kind", ("intake can't read",)),
                       ("name_used", ("same name",)), ("no_maker", ("make PDFs", "pdftotext", "lost the lines"))):
        if any(w in why for w in words):
            return key
    return "other"


def _in_working_folder(rel: str) -> bool:
    return any(WORKING.match(part) for part in rel.split("/")[:-1])


def _db_file(con) -> str:
    for r in con.execute("PRAGMA database_list"):
        if r[1] == "main" and r[2]:
            return os.path.realpath(r[2])
    raise ArepoError("This database has no file on disk, so there is nowhere to keep the lock for a run.")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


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
                raise ArepoError(f"Another 'arepo arrive-inbox' is already running (process {pid}, started {' '.join(held[1:]) or 'at a time not noted'}). "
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
            return {r["file"]: (r["size"], r["mtime_ns"]) for r in json.load(f)}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


HELD_WHY = "may already be in the record in another form (see the match report); left in the Inbox for Andy to settle"


def _read_hold(path: str) -> dict:
    """{file (relative to the case folder): its grade} from a match report (a csv with the columns 'file', 'grade' and
    'candidate documents'). A list that can't be read, or has no 'file' or 'grade' column, is an error, said in plain words."""
    import csv
    try:
        with open(path, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            names = [(n or "").strip().lower() for n in (reader.fieldnames or [])]
            if "file" not in names or "grade" not in names:
                raise ArepoError(f"The hold list {os.path.basename(path)} has no {'file' if 'file' not in names else 'grade'} column (it needs "
                                 "'file' and 'grade'), so it can't be used. Nothing was done.")
            keys = {(n or "").strip().lower(): n for n in reader.fieldnames}
            grades = {}
            for r in reader:
                rel = (r.get(keys["file"]) or "").strip().replace("\\", "/").removeprefix("./")
                grade = (r.get(keys["grade"]) or "").strip().lower()
                if rel and (grade == "strong" or rel not in grades):      # a strong row for a file is never hidden by another
                    grades[rel] = grade
            return grades
    except (OSError, UnicodeDecodeError, csv.Error) as e:
        raise ArepoError(f"The hold list {path} can't be read ({type(e).__name__}: {e}). Nothing was done.") from None


def _header_line(raw: bytes):
    """R119: the email's header line from its raw bytes, by part 1's reader. Returns (line, None), or (None, kind word). The kind
    is `no_headers` or `header_unreadable` and nothing else: no failure ever carries a word of the email, and no failure fails
    the arrival (the headers are secondary; a later backfill fills them in)."""
    from . import emailheaders
    try:
        return emailheaders.build_line(raw, source="intake"), None
    except emailheaders.HeadersNotRecorded as e:
        return None, (e.kind if e.kind in ("no_headers", "header_unreadable") else "header_unreadable")
    except Exception:
        return None, "header_unreadable"


def _search_text(line: dict) -> str:
    """What a search for the email's delivery details can find: its own id, Return-Path, each hop's server names and addresses,
    the signing domains and the sender-check words. Not the stamps, not the long header texts. (DESIGN 7.3)"""
    words = [line["message_id"], line["return_path"]]
    for h in line["hops"]:
        words += [h.get("from"), h.get("by"), *(h.get("ip") or [])]
    words += [f"{k}={a[k]}" for a in line["auth"] for k in ("dkim", "spf", "dmarc") if a.get(k)]
    words += [x["d"] for x in line["dkim_signed_by"]]
    return " ".join(str(w) for w in words if w)


def _header_search(line):
    """(search text, None) for a line, or (None, kind word) when it cannot be made (or there is no line)."""
    if line is None:
        return None, "header_unreadable"
    try:
        return _search_text(line), None
    except Exception:
        return None, "header_unreadable"


def _predict(con, root: str, rel: str, ext: str, seen: dict) -> dict:
    """What a real run would do with one file, worked out by reading it and asking the same questions the real arrival asks
    (_attachments, _content_sha, _copy_of, _same_message, _kind and the name helpers), with no PDF made and nothing written.
    `seen` holds what earlier files in this same run would have put in the record. Returns {'what': 'take' | 'copy' |
    'flagged', 'how', 'earlier', 'documents', 'kept', 'attachments', 'small', 'longest', 'mail', 'no_id'}."""
    path = os.path.join(root, *rel.split("/"))
    name = os.path.basename(path)
    sha = sha256_file(path)
    msg, atts, mid, content = None, [], None, None
    if ext in MAIL_EXT:
        with open(path, "rb") as f:
            raw = f.read()
        msg = email.message_from_bytes(raw, policy=email.policy.default)
        atts = _attachments(msg)
        mid, content = (str(msg.get("Message-ID") or "").strip() or None), _content_sha(msg, atts)
    out = {"mail": ext in MAIL_EXT, "no_id": ext in MAIL_EXT and not mid, "kept": {}, "attachments": {}, "small": 0, "longest": 0,
           "documents": 0, "headers": False}
    was = _copy_of(con, root, ext, sha) or (_erased_copy(con, content) if content else None)
    earlier = was[0] if was else None
    if was is None:                     # or the very same file earlier in this run
        earlier = seen["docs" if ext in AS_IS else "arrived"].get(sha)
    if earlier:
        return {**out, "what": "copy", "how": "by fingerprint", "earlier": earlier}
    flagged = None
    if mid:
        same, differs = _same_message(con, mid, content)
        before = seen["mid"].get(mid, [])
        if not same:
            same_here = next((r for c, r in before if c == content), None)
            if same_here:
                return {**out, "what": "copy", "how": "by its Message-ID and content", "earlier": same_here}
        else:
            return {**out, "what": "copy", "how": "by its Message-ID and content",
                    "earlier": _said_place(con, same.get("original"), list(same["in_tray"]))}
        flagged = (_said_place(con, differs.get("original"), list(differs["in_tray"])) if differs else None) or next((r for c, r in before if c != content), None)
    longest = []
    if ext in MAIL_EXT:
        longest.append(_made_name(name, " email", ".pdf"))
        out["documents"] = 1
        for a in atts:
            kind = _kind(a)
            out["attachments"][kind] = out["attachments"].get(kind, 0) + 1
            saved = _attachment_name(name, a["name"])
            longest.append(saved)
            if kind == "document":
                if os.path.splitext(a["name"])[1].lower() in IMAGE_EXT and a["bytes"] < SMALL_PICTURE:
                    out["small"] += 1
                if (a["sha256"] in seen["docs"] or con.execute("SELECT 1 FROM documents WHERE sha256 = ? OR held_sha256 = ?",
                                                                 (a["sha256"], a["sha256"])).fetchone()):
                    out["kept"]["not_added"] = out["kept"].get("not_added", 0) + 1       # the tray would refuse it as a copy
                else:
                    out["documents"] += 1
                    seen["docs"][a["sha256"]] = rel
            elif kind == "made_pdf":
                out["documents"] += 1
                longest.append(_fit(os.path.splitext(saved)[0], ".pdf", own=None))
            else:
                out["kept"][kind] = out["kept"].get(kind, 0) + 1
        if mid:
            seen["mid"].setdefault(mid, []).append((content, rel))
    elif ext in AS_IS:
        out["documents"] = 1
    else:
        out["documents"] = 1
        longest.append(_made_name(name, "", ".pdf"))
    seen["docs" if ext in AS_IS else "arrived"][sha] = rel
    out["longest"] = max((len(n.encode("utf-8")) for n in longest), default=0)
    if ext in MAIL_EXT:                 # the same two questions the real arrival asks (R119); only whether it would work is kept
        out["headers"] = _header_search(_header_line(raw)[0])[0] is not None
    return {**out, "what": "flagged" if flagged else "take", "earlier": flagged}


def arrive_inbox(con, *, who: str, source: str = None, limit: int = None, dry_run: bool = False, report: bool = True,
                 retry: bool = False, progress=None, folders: bool = False, hold: str = None) -> dict:
    """Put every file waiting in the case folder's Inbox (the ones the record doesn't know) in the tray, one arrival at a time,
    with no AI. Each is its own arrival, exactly as 'arrive' does it. One that can't go in is noted with why and the rest go on;
    a copy of a file already in the record is counted as a copy, not a refusal. An unexpected failure (or no PDF maker working)
    is rolled back, noted, remembered beside the record and not tried again unless retry=True; after 3 unexpected failures the
    run stops. Files in Arepo's own working folders ('<date> arrivals', '<date> intake') are never taken in again, and a file
    changed in the last 2 minutes is left to finish arriving. Only files loose at the top of the Inbox are taken: a file
    inside any folder there is left alone and counted, whether or not the record knows the folder as a delivery, unless
    folders=True (Andy, 17 November 2026: the folders in the Inbox are left alone). Only one run at a time (a lock file beside the record). Works in
    batches of 50, calling progress(line) after each. A stop (Ctrl-C or SIGTERM) finishes the report and lets go of the lock.
    The counts hold no file names; the full detail, one row per file, is a new csv in Outputs/ (not in a dry run, which changes
    nothing). Run it again and it takes only what is still waiting."""
    import csv
    import datetime
    import signal
    import threading
    from .drafts import case_folder, confined
    from .filing import _copies, inbox_left
    who = (who or "").strip()
    if not who:
        raise ArepoError("Say who is putting it in the tray: a person's name, or the AI's.")
    graded = _read_hold(hold) if hold else {}            # before anything is done: a list that can't be used stops the run
    root, dbf = case_folder(con), _db_file(con)
    lock, memory = dbf + ".arrive-inbox.lock", dbf + ".arrive-inbox-failed.json"
    stamp = datetime.datetime.now()
    source = (source or "").strip() or (f"found in the case folder's Inbox and put in the tray by 'arepo arrive-inbox' on "
                                        f"{stamp.strftime('%Y-%m-%d %H:%M')}")
    note = "" if dry_run else _take_lock(lock)
    stop = []                                           # set by SIGTERM: the run finishes the file it is on, then stops
    old_term = None
    if not dry_run and threading.current_thread() is threading.main_thread():
        old_term = signal.signal(signal.SIGTERM, lambda *_: stop.append("SIGTERM"))
    try:
        listed = inbox_left(con, look_for_missing=False)["items"]
        files = [r["file"] for r in listed if r["what"] == "not in the record"]
        logged = _copies(con, root) if any(r["what"] == "a copy of a file already in the record" for r in listed) else {}
        for r in listed:       # a name written down as a copy is trusted only while the file under it still has that fingerprint
            if r["what"] == "a copy of a file already in the record" and r["file"] in logged:
                try:
                    if sha256_file(os.path.join(root, *r["file"].split("/"))) != logged[r["file"]][0]:
                        files.append(r["file"])             # another file now: it is not in the record, so it is tried
                except OSError:
                    pass
        files.sort()
        counts = {"looked_at": len(files), "taken": 0, "documents": 0, "copies": 0, **{g: 0 for g in GROUPS}, "left_alone": 0,
                  "still_arriving": 0, "failed": 0, "failed_before": 0, "not_tried": 0, "stopped_early": False,
                  "in_a_folder": 0, "folders_left_alone": 0, "flagged": 0, "kept_beside": {k: 0 for k in KEPT}, "held_back": 0, "database_locked": False}
        in_folders = set()
        seen = {"docs": {}, "arrived": {}, "mid": {}}           # for a dry run: what the files before this one would have put in the record
        if dry_run:
            counts.update({"would_try": 0, "would_record_headers": 0, "emails": 0, "other_files": 0, "copies_by_fingerprint": 0, "copies_by_message_id": 0,
                           "no_message_id": 0, "small_pictures": 0, "longest_name_bytes": 0,
                           "attachments": {"document": 0, "picture": 0, "made_into_pdf": 0, "office_file": 0, "forwarded_email": 0, "other_kind": 0}})
        else:
            counts["documents_before"] = con.execute("SELECT count(*) FROM documents").fetchone()[0]
        rows, remembered, state = [], _failed_before(memory), {"unexpected": 0, "tried": 0, "clock": time.time()}
        remember = dict(remembered)

        def row(rel, outcome, ids="", reason=""):
            if graded.get(rel) and outcome != "held back":          # a file the hold list grades short of strong is tried; its grade is said
                reason = (reason + "; " if reason else "") + f"match grade: {graded[rel]}"
            rows.append({"file": rel, "outcome": outcome, "document ids": ids, "reason": reason})

        def fail(rel, why):
            try:
                st = os.stat(os.path.join(root, *rel.split("/")))
                remember[rel] = (st.st_size, st.st_mtime_ns)
            except OSError:
                pass

        def not_tried(rel, why=None):
            counts["not_tried"] += 1
            row(rel, "not tried", reason=why or ("the run was stopped before this one" if counts["stopped_early"] else
                                                 "over the limit; run it again for the rest"))

        def dry(rel, ext):
            """A dry run's answer for one file: it is read, and what a real run would do is worked out; nothing is written."""
            if ext in OFFICE_EXT or ext in SOUND_EXT or ext not in AS_IS + TEXT_EXT + DATA_EXT + WEB_EXT + MAIL_EXT + SOUND_EXT:
                counts["office_file" if ext in OFFICE_EXT else "recording" if ext in SOUND_EXT else "unreadable_kind"] += 1
                return row(rel, "would refuse", reason=("an office file: save it as a PDF first" if ext in OFFICE_EXT else
                           "a recording: it goes in as its transcript" if ext in SOUND_EXT else "a kind of file intake can't read"))
            counts["would_try"] += 1
            try:
                p = _predict(con, root, rel, ext, seen)
            except Exception as e:                # the real run would count this one as an unexpected failure
                counts["failed"] += 1
                return row(rel, "would fail", reason=f"{type(e).__name__}: {e}"[:300])
            counts["emails" if p["mail"] else "other_files"] += 1
            counts["no_message_id"] += p["no_id"]
            if p["what"] == "copy":
                counts["copies"] += 1
                counts["copies_by_fingerprint" if p["how"] == "by fingerprint" else "copies_by_message_id"] += 1
                return row(rel, "would be a copy", reason=f"a copy, {p['how']}, of {p['earlier']}")
            counts["taken"] += 1
            counts["would_record_headers"] += p["headers"]
            counts["documents"] += p["documents"]
            counts["small_pictures"] += p["small"]
            counts["longest_name_bytes"] = max(counts["longest_name_bytes"], p["longest"])
            for k, n in p["kept"].items():
                counts["kept_beside"][k] += n
            for k, n in p["attachments"].items():
                counts["attachments"]["made_into_pdf" if k == "made_pdf" else k] += n
            if p["what"] == "flagged":
                counts["flagged"] += 1
                return row(rel, "would take, flagged", reason=f"the same Message-ID as {p['earlier']} but different content")
            row(rel, "would take", reason=f"{p['documents']} {'document' if p['documents'] == 1 else 'documents'}")

        def handle(rel):
            try:
                st = os.stat(os.path.join(root, *rel.split("/")))
            except OSError:
                st = None
            if _in_working_folder(rel):
                counts["left_alone"] += 1
                return row(rel, "left alone", reason="in one of Arepo's own working folders; never taken in again by this step")
            if not folders and rel.count("/") > 1:      # Inbox/<a folder>/...: not loose at the top
                counts["in_a_folder"] += 1
                in_folders.add(rel.split("/")[1])
                counts["folders_left_alone"] = len(in_folders)
                return row(rel, "left alone", reason="in a folder inside the Inbox; this step takes only files loose at the top of "
                                                     "the Inbox (use --folders to take these too)")
            if graded.get(rel) == "strong":
                counts["held_back"] += 1
                return row(rel, "held back", reason=HELD_WHY)
            if st and 0 <= state["clock"] - st.st_mtime <= STILL_ARRIVING:
                counts["still_arriving"] += 1
                return row(rel, "still arriving", reason="changed in the last 2 minutes; run it again later")
            if st and not retry and remembered.get(rel) == (st.st_size, st.st_mtime_ns):
                counts["failed_before"] += 1
                return row(rel, "failed before", reason="failed on an earlier run and hasn't changed; not tried again (use --retry to try it)")
            ext = os.path.splitext(rel)[1].lower()
            if dry_run:
                return dry(rel, ext)
            if counts["stopped_early"] or stop or (limit is not None and state["tried"] >= limit):
                if stop:
                    counts["stopped_early"] = True
                return not_tried(rel)
            state["tried"] += 1
            try:
                for n in range(LOCK_RETRIES + 1):
                    try:
                        res = arrive(con, rel, who=who, source=source)
                        break
                    except sqlite3.OperationalError as e:
                        if not any(w in str(e).lower() for w in ("locked", "busy")):
                            raise
                        if con.in_transaction:               # not this file's fault: undo, wait, and try this same file again
                            con.rollback()
                        if n == LOCK_RETRIES:
                            counts["stopped_early"] = counts["database_locked"] = True
                            state["tried"] -= 1
                            return not_tried(rel, "the record was locked by another program; run it again later")
                        time.sleep(LOCK_WAIT)
            except KeyboardInterrupt:
                if con.in_transaction:
                    con.rollback()
                stop.append("Ctrl-C")
                counts["stopped_early"] = True
                state["tried"] -= 1
                return not_tried(rel)
            except ArepoError as e:
                if con.in_transaction:
                    con.rollback()
                if "same file" in str(e):
                    counts["copies"] += 1
                    return row(rel, "copy", reason=str(e))
                counts[_group(str(e))] += 1
                if _group(str(e)) == "no_maker":
                    fail(rel, str(e))
                return row(rel, "refused", reason=str(e))
            except Exception as e:                  # not something Arepo expected: undo any half-written arrival and carry on
                if con.in_transaction:
                    con.rollback()
                counts["failed"] += 1
                state["unexpected"] += 1
                fail(rel, str(e))
                row(rel, "failed", reason=f"{type(e).__name__}: {e}"[:300])
                if state["unexpected"] >= MAX_FAILURES:
                    counts["stopped_early"] = True
                return
            remember.pop(rel, None)
            ids = [d["doc_id"] for d in res["in_tray"]]
            if ids:
                counts["taken"] += 1
                counts["documents"] += len(ids)
                counts["flagged"] += bool(res.get("same_message_id_as"))
                kept = res.get("kept_beside", [])
                for k in kept:
                    counts["kept_beside"][k["group"]] += 1
                counts["kept_beside"]["not_added"] += sum(1 for n in res["not_taken"] if n["file"] not in {k["file"] for k in kept})
                left_out = "; ".join(f"{n['file']}: {n['why']}" for n in res["not_taken"])
                if res.get("same_message_id_as"):
                    return row(rel, "taken, flagged", " ".join(ids), f"same Message-ID as {res['same_message_id_as']} (an earlier arrival) but "
                               "different content, so it went in as new" + (f"; {left_out}" if left_out else ""))
                return row(rel, "taken", " ".join(ids), left_out)
            if res.get("copy_of") or any("same file" in n["why"] for n in res["not_taken"]):
                counts["copies"] += 1
                return row(rel, "copy", reason=f"the same file as one already in the record ({res['copy_of']})" if res.get("copy_of")
                           else "; ".join(n["why"] for n in res["not_taken"]))
            why = "; ".join(n["why"] for n in res["not_taken"]) or "nothing could go in the tray"
            counts[_group(why)] += 1
            row(rel, "refused", reason=f"nothing could go in: {why}")

        try:
            for n, rel in enumerate(files, 1):
                handle(rel)
                if progress and (n % BATCH == 0 or n == len(files)):
                    progress(f"Batch {-(-n // BATCH)}: {n} of {len(files)} files done; {counts['taken']} taken ({counts['documents']} documents), "
                             f"{counts['copies']} copies, {sum(counts[g] for g in GROUPS)} refused, {counts['failed']} failed, "
                             f"{counts['not_tried']} not tried.")
        except KeyboardInterrupt:                   # stopped outside an arrival
            counts["stopped_early"] = True
        if stop:
            counts["stopped_early"] = True
            for rel in files[len(rows):]:
                not_tried(rel)
        if not dry_run:
            if remember != remembered:
                with open(memory, "w", encoding="utf-8") as f:
                    json.dump([{"file": k, "size": v[0], "mtime_ns": v[1]} for k, v in sorted(remember.items())], f, indent=1)
            counts["documents_after"] = con.execute("SELECT count(*) FROM documents").fetchone()[0]
            counts["adds_up"] = counts["documents_after"] - counts["documents_before"] == counts["documents"]
            if note:
                row("(this run)", "note", reason=note)
        path = None
        if report and not dry_run:
            out = os.path.join(root, "Outputs")
            confined(con, os.path.join(out, "x"))
            os.makedirs(out, exist_ok=True)
            buf = io.StringIO()
            w = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
            path = os.path.relpath(_new_file(os.path.join(out, f"arrive-inbox {stamp.strftime('%Y-%m-%d %H%M')}.csv"),
                                             buf.getvalue().encode("utf-8"), con), root).replace(os.sep, "/")
    finally:
        if old_term is not None:
            signal.signal(signal.SIGTERM, old_term)
        if not dry_run:
            try:
                os.remove(lock)
            except FileNotFoundError:
                pass
    refused = sum(counts[g] for g in GROUPS)
    if dry_run:
        msg = (f"Dry run, nothing changed: {counts['looked_at']} files in the Inbox the record doesn't know. Would try {counts['would_try']} "
               f"({counts['emails']} emails, {counts['other_files']} other files), which would put {counts['documents']} new documents in the tray; "
               f"{counts['copies']} would be copies ({counts['copies_by_fingerprint']} by fingerprint, {counts['copies_by_message_id']} by Message-ID "
               f"and content), {counts['flagged']} would be flagged (same Message-ID, other content), {counts['no_message_id']} emails have no Message-ID; "
               f"{counts['kept_beside']['picture']} pictures would stay on file beside their email, not made documents; {counts['small_pictures']} small pictures; the longest file name would be {counts['longest_name_bytes']} bytes; "
               f"would refuse {refused} (office files {counts['office_file']}, recordings {counts['recording']}, unknown kinds "
               f"{counts['unreadable_kind']}); {counts['left_alone']} in Arepo's working folders left alone; {counts['in_a_folder']} files in "
               f"{counts['folders_left_alone']} folders inside the Inbox left alone; {counts['still_arriving']} still arriving; "
               f"{counts['failed_before']} failed before and would not be retried; {counts['held_back']} held back.")
    else:
        msg = (f"Looked at {counts['looked_at']} files. {counts['taken']} arrivals put {counts['documents']} documents in the tray; "
               f"{counts['copies']} copies of files already in the record, {refused} refused, {counts['failed']} failed, {counts['failed_before']} failed "
               f"before and not retried, {counts['left_alone']} left alone, {counts['in_a_folder']} files in {counts['folders_left_alone']} folders "
               f"inside the Inbox left alone, {counts['still_arriving']} still arriving, {counts['not_tried']} not tried."
               + (f" {counts['flagged']} taken but flagged (same Message-ID as an earlier arrival, other content)." if counts["flagged"] else "")
               + (f" {sum(counts['kept_beside'].values())} attachments kept beside their email ({_kept_said(counts['kept_beside'])})."
                  if sum(counts["kept_beside"].values()) else "")
               + (f" {counts['held_back']} held back (listed as strong matches), left in the Inbox." if counts["held_back"] else "")
               + (" Stopped early." if counts["stopped_early"] else "")
               + (" " + LOCKED_SAID.format(n=LOCK_RETRIES) if counts["database_locked"] else "") + (f" {note}" if note else "")
               + ("" if counts["adds_up"] else f" THE COUNTS DO NOT ADD UP: the record had {counts['documents_before']} documents and now has "
                  f"{counts['documents_after']}, but {counts['documents']} were put in the tray. Check the record before going on."))
    return {"counts": counts, "report": path, "stopped_early": counts["stopped_early"], "dry_run": dry_run, "message": msg,
            "adds_up": counts.get("adds_up", True), "note": note,
            **({"rows": [{"file": r["file"], "outcome": r["outcome"], "reason": r["reason"]} for r in rows]} if dry_run else {})}
