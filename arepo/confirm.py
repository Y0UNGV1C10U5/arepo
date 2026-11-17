"""Confirming by content: is the file the record holds for a document really that document?

For documents located by name only, the words in the held file are compared with the words the record already holds
for that document: its machine-read OCR pages, page by page, or its word-for-word banked text. A file with the same
number of pages and the same words is confirmed by content, with the evidence in the audit log. Anything that doesn't
clearly match is left for a person, with the reason.

The programs that read files (pdfinfo, pdftotext and pdftoppm from Poppler, and Tesseract) run beside Arepo as
separate programs; they aren't built into it."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from .db import ArepoError, audit, begin_write, connect
from .prints import vouch
from .receive import name_key

MIN_WORDS = 15      # a page with fewer words than this on either side (a divider, a blank) isn't compared
PAGE_MATCH = 0.75   # share of a page's words that must appear on the other side
DOC_MATCH = 0.85    # share of the whole document's words that must appear on the other side
TOOLS = ("pdfinfo", "pdftotext", "pdftoppm", "tesseract")
IMAGES = (".jpg", ".jpeg", ".png", ".tif", ".tiff")
CONFIRMED = "confirmed by content"


def words(text: str) -> Counter:
    return Counter(w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) >= 3 or w.isdigit())


def overlap(a: Counter, b: Counter) -> float:
    """Share of the larger side's words found on the other side (each word counted as often as it appears). Against the
    larger side, a short surviving piece of a page, or a page with a lot added, can't pass as the same page (the outside
    review's B21 and C13); figures count whatever their length."""
    big = max(sum(a.values()), sum(b.values()))
    return sum((a & b).values()) / big if big else 0.0


def _run(args, timeout=300) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _ocr_pdf_page(path: str, page: int, tmp: str, dpi: int = 200, psm: str = "6") -> str:
    prefix = os.path.join(tmp, f"{abs(hash(path))}-{page}-{dpi}")
    _run(["pdftoppm", "-r", str(dpi), "-gray", "-png", "-f", str(page), "-l", str(page), "-singlefile", path, prefix])
    img = prefix + ".png"
    if not os.path.exists(img):
        return ""
    text = _run(["tesseract", img, "-", "--psm", psm])
    os.remove(img)
    return text


def second_look(path: str, rec: dict, texts: list, pages, pool, tmp) -> tuple:
    """Read pages that didn't match again, as pictures at a higher resolution, and keep whichever reading of each page
    is closer to the record. A page's hidden text layer or a rough first reading shouldn't make a real match look wrong."""
    again = dict(zip(pages, pool.map(lambda p: _ocr_pdf_page(path, p, tmp, dpi=300, psm="4"), pages)))
    out, used = list(texts), []
    for p, t in again.items():
        if overlap(words(rec[p]), words(t)) > overlap(words(rec[p]), words(texts[p - 1])):
            out[p - 1] = t
            used.append(p)
    return out, used


def held_pages(path: str, pool: ThreadPoolExecutor, tmp: str):
    """(page count, [text of each page], how it was read) for a held file; (None, [], reason) if it can't be read."""
    ext = os.path.splitext(path)[1].lower()
    if " → " in path:
        return None, [], "it's inside a zip"
    if not os.path.isfile(path):
        return None, [], "the file isn't there"
    if ext in IMAGES:
        return 1, [_run(["tesseract", path, "-", "--psm", "6"])], "machine-read"
    if ext != ".pdf":
        return None, [], f"Arepo can't read {ext or 'this kind of'} files yet"
    m = re.search(r"^Pages:\s+(\d+)", _run(["pdfinfo", path]), re.M)
    if not m:
        return None, [], "it doesn't open as a PDF"
    n = int(m.group(1))
    layer = _run(["pdftotext", "-layout", path, "-"]).split("\f")
    texts = [layer[i] if i < len(layer) else "" for i in range(n)]
    thin = [i for i in range(n) if sum(words(texts[i]).values()) < MIN_WORDS]
    for i, t in zip(thin, pool.map(lambda i: _ocr_pdf_page(path, i + 1, tmp), thin)):
        texts[i] = t
    how = "text layer" if not thin else ("machine-read" if len(thin) == n else "text layer and machine-read")
    return n, texts, how


def record_text(con, doc):
    """('ocr', {page: text}) from the document's OCR pages, ('banked', {None: text}) from its banked words, or (None, {})."""
    key = name_key(doc["file_name"])
    for f in con.execute("SELECT bank_id, label FROM bank WHERE kind = 'ocr_file'"):
        if name_key(f["label"]) == key:
            return "ocr", {r["page_num"]: r["text"] for r in
                           con.execute("SELECT page_num, text FROM bank WHERE parent_id = ? AND kind = 'ocr_page'", (f["bank_id"],))}
    ids = [r[0] for r in con.execute(
        "SELECT bank_id FROM pages WHERE doc_id = ? AND bank_id IS NOT NULL UNION "
        "SELECT r.bank_id FROM page_reviews r JOIN pages p USING(page_id) WHERE p.doc_id = ? AND r.bank_id IS NOT NULL", (doc["doc_id"], doc["doc_id"]))]
    if ids:
        return "banked", {None: "\n".join(con.execute("SELECT text FROM bank WHERE bank_id = ?", (i,)).fetchone()[0] for i in ids)}
    return None, {}


def judge(kind, rec, n, texts, page_total):
    """(matches, reason, evidence). Same page count, every comparable page alike, and the words alike overall."""
    if page_total and n != page_total:
        return False, f"the file has {n} pages; the record says {page_total}", {}
    if kind is None:
        return False, "the record holds no text for this document to compare with", {}
    whole_held = words(" ".join(texts))
    if kind == "banked":
        whole_rec = words(rec[None])
        if min(sum(whole_rec.values()), sum(whole_held.values())) < MIN_WORDS:
            return False, "too few words to compare", {}
        score = overlap(whole_rec, whole_held)
        ev = {"compared_with": "banked text", "words_alike": round(score, 3)}
        return (score >= DOC_MATCH), (f"{score:.0%} of the words match the banked text" if score >= DOC_MATCH
                                      else f"only {score:.0%} of the words match the banked text"), ev
    pages, low = {}, []
    for p, t in sorted((k, v) for k, v in rec.items() if k):
        if p > n:
            continue
        a, b = words(t), words(texts[p - 1])
        if sum(a.values()) < MIN_WORDS or sum(b.values()) < MIN_WORDS:
            continue
        pages[p] = round(overlap(a, b), 3)
        if pages[p] < PAGE_MATCH:
            low.append(p)
    whole = overlap(words(" ".join(v for k, v in rec.items() if k)), whole_held)
    ev = {"compared_with": "OCR pages", "pages_compared": len(pages), "page_scores": pages, "words_alike": round(whole, 3)}
    if not pages:
        return False, "no page has enough words to compare", ev
    if low:
        return False, f"page{'s' if len(low) > 1 else ''} {', '.join(map(str, low))} read differently", ev
    if whole < DOC_MATCH:
        return False, f"only {whole:.0%} of the words match", ev
    return True, f"{len(pages)} of {n} pages compared, {whole:.0%} of the words match", ev


def confirm_by_content(db_path: str, *, who: str, apply: bool = True, workers: int = 6) -> list:
    """Compare every document located by name only with what the record holds. Confirms the clear matches when apply is True."""
    missing = [t for t in TOOLS if not shutil.which(t)]
    if missing:
        raise ArepoError(f"Confirming by content needs these programs installed: {', '.join(missing)}.")
    if apply and not who.strip():
        raise ArepoError("Say who is running this; every confirmation is signed.")
    con = connect(db_path)
    try:
        docs = con.execute("SELECT doc_id, file_name, page_total, held_at FROM documents WHERE held_how = 'name, not yet confirmed' AND doc_id NOT IN (SELECT item_id FROM hidden_now) ORDER BY doc_id").fetchall()
        results = []
        with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(workers) as pool:
            for d in docs:
                n, texts, read_how = held_pages(d["held_at"], pool, tmp)
                if n is None:
                    results.append({"doc_id": d["doc_id"], "file_name": d["file_name"], "matches": False, "reason": f"not compared: {read_how}", "evidence": {}})
                    continue
                kind, rec = record_text(con, d)
                ok, reason, ev = judge(kind, rec, n, texts, d["page_total"])
                low = [p for p, s in (ev.get("page_scores") or {}).items() if s < PAGE_MATCH]
                if not ok and low and d["held_at"].lower().endswith(".pdf"):
                    texts2, used = second_look(d["held_at"], rec, texts, low, pool, tmp)
                    if used:
                        ok2, reason2, ev2 = judge(kind, rec, n, texts2, d["page_total"])
                        if ok2:
                            ok, reason, ev = ok2, f"{reason2}; page{'s' if len(used) > 1 else ''} {', '.join(map(str, used))} read a second time", \
                                ev2 | {"read_a_second_time": used}
                results.append({"doc_id": d["doc_id"], "file_name": d["file_name"], "matches": ok, "reason": reason,
                                "evidence": ev | {"file_read_by": read_how, "pages_in_file": n}})
        if apply:
            done = [r for r in results if r["matches"]]
            if done:
                begin_write(con)
                for r in done:
                    con.execute("UPDATE documents SET held_how = ? WHERE doc_id = ? AND held_how = 'name, not yet confirmed'", (CONFIRMED, r["doc_id"]))
                vouch(con, [("document", r["doc_id"]) for r in done], who, "confirm-by-content", None, {
                    "thresholds": {"page": PAGE_MATCH, "document": DOC_MATCH, "min_words": MIN_WORDS},
                    "confirmed": {r["doc_id"]: r["evidence"] for r in done},
                    "left_for_a_person": {r["doc_id"]: r["reason"] for r in results if not r["matches"]}})
                con.commit()
        return results
    finally:
        con.close()


def carry_signoffs(db_path: str, old_db_path: str, *, person: str = "Andy", apply: bool = True) -> dict:
    """Carry a person's sign-offs from an earlier database of the same case into this one (the rebuild, stage E).

    A sign-off in the old database (a 'confirm-held' log entry signed by the person) is carried to a document here only
    when this database holds, for a document still waiting to be confirmed, a file with exactly the same fingerprint as
    the one the person signed off there: the one that log entry names, never what the old database says now (the outside
    review's B22). The old database must be this case's, with its log whole (C3); a sign-off whose log entry doesn't name
    its file is left for the person, as is anything else. Each carried sign-off is written to this log naming the old
    database, the old log entry, its time and its words. The old database is only read."""
    import json
    import sqlite3
    from .db import verify_audit
    old = sqlite3.connect(f"file:{old_db_path}?mode=ro", uri=True)
    old.row_factory = sqlite3.Row
    try:
        total, bad = verify_audit(old)
        if bad is not None:
            raise ArepoError(f"The log in {os.path.basename(old_db_path)} is broken at entry {bad}, so nothing in it can be taken "
                             "as signed. Nothing was carried over.")
        old_case = old.execute("SELECT case_id FROM cases LIMIT 1").fetchone()
        entries = old.execute("SELECT seq, at, detail_json FROM audit WHERE action = 'confirm-held' AND actor = ? ORDER BY seq",
                              (person,)).fetchall()
        signed = []
        for e in entries:
            d = json.loads(e["detail_json"])
            bound = d.get("files") or {}
            for doc in d.get("documents", []):
                r = old.execute("SELECT file_name FROM documents WHERE doc_id = ?", (doc,)).fetchone()
                signed.append({"entry": e["seq"], "at": e["at"], "note": d.get("note", ""), "old_doc": doc,
                               "file_name": r["file_name"] if r else None, "sha256": bound.get(doc)})
    finally:
        old.close()
    con = connect(db_path)
    here = con.execute("SELECT case_id FROM cases LIMIT 1").fetchone()
    if not old_case or not here or old_case[0] != here[0]:
        con.close()
        raise ArepoError(f"{os.path.basename(old_db_path)} isn't a record of this case ({here[0] if here else 'no case'}), so its "
                         "sign-offs can't be carried here. Nothing was carried over.")
    waiting = {}
    for r in con.execute("SELECT doc_id, held_sha256 FROM documents WHERE held_how = 'name, not yet confirmed' AND held_sha256 IS NOT NULL AND doc_id NOT IN (SELECT item_id FROM hidden_now)"):
        waiting.setdefault(r["held_sha256"], []).append(r["doc_id"])
    carried, left = [], []
    for s in signed:
        docs = waiting.get(s["sha256"]) if s["sha256"] else None
        (carried if docs else left).append({**s, "new_docs": docs or []})
    if apply and carried:
        from .record import confirm_held
        by_entry = {}
        for c in carried:
            by_entry.setdefault((c["entry"], c["at"], c["note"]), []).extend(c["new_docs"])
        name = os.path.basename(old_db_path)
        try:
            for (entry, at, note), docs in by_entry.items():
                confirm_held(con, sorted(set(docs)), who=f"{person} (carried over from {name})",
                             note=f"Carried over from {name}, log entry {entry} ({at}), where {person} signed these off: \"{note}\" "
                                  "Each file's fingerprint here is the one signed off there.")
            con.commit()
        except Exception:
            con.rollback()
            raise
    con.close()
    return {"signed_in_old": len(signed), "carried": carried, "left_for_the_person": left, "applied": bool(apply and carried)}
