"""Load a machine-read OCR text bank into a case database.

An OCR bank is a markdown file with one '## FILE: name (N pages)' heading per file and one
'### name — PAGE n (bytesB)' heading per page, each followed by that page's text in a fenced block.
The text goes into the bank as a finding aid (grade 'machine-read'): good for search, never the evidence,
because looking at the page itself stays the standard. Page-looks in the old ledger that said their words
were in an outside OCR bank are joined to the matching OCR pages, so open_page can show those words."""
from __future__ import annotations

import json
import os
import re
import sqlite3

from ..db import ArepoError, audit, begin_write, connect, now, set_meta, sha256_file
from ..prints import vouch
from ..search import rebuild

# The banks were written over three months in four layouts: "## FILE: name (N pages)" or "## FILE: name — sha256 … — N pages"
# or just "## FILE: name"; "### name — PAGE n (NB)" or "### name — PAGE n" (an ASCII hyphen in one bank); page text in one
# fenced block, several (one per reading method), or none at all (the text runs to the next heading).
FILE_HEAD = re.compile(r"^## FILE: (.+?)(?:\s+\((\d+) pages?\)|\s+[—-]+\s+sha256\s+[0-9a-fA-F]{64}\s+[—-]+\s+(\d+) pages?)?\s*$")
PAGE_HEAD = re.compile(r"^### (.+?) [—-] PAGE (\d+)(?: \((\d+)B\))?(.*)$")
OUTSIDE_REF = re.compile(r"·\s*(.+?)\s+p(\d+)\s*(?:\((.*)\))?\s*$")
OTHER_BANK = re.compile(r"(OCR_TEXT_BANK_\S+?\.md)")
GRADE = "machine-read"
MACHINE_NOTE = "Machine-read text (OCR). A finding aid: look at the page itself before relying on the exact words."


def parse_ocr_bank(path: str):
    """Returns (title, preamble, files). Each file: name, pages_declared (None when the heading gives no count), line, notes,
    pages. Each page: name, page, bytes (None when the heading gives none), flag, text, line_start, line_end. A page's text
    is every fenced block under its heading, joined; a page with no fenced block keeps the lines under its heading as its
    text. Any other words under a file are kept as that file's notes, so nothing is dropped."""
    with open(path, encoding="utf-8") as f:
        lines = f.read().split("\n")
    title = lines[0][2:].strip() if lines and lines[0].startswith("# ") else os.path.basename(path)
    files, preamble = [], []
    cur_file = cur_page = None
    in_fence = False
    for i, line in enumerate(lines, start=1):
        if in_fence:
            if line.strip() == "```":
                in_fence = False
                cur_page["line_end"] = i
                cur_page["blocks"].append("\n".join(cur_page.pop("block")))
            else:
                cur_page["block"].append(line)
            continue
        m = FILE_HEAD.match(line)
        if m:
            declared = m.group(2) or m.group(3)
            cur_file = {"name": m.group(1).strip(), "pages_declared": int(declared) if declared else None, "line": i,
                        "notes": [], "pages": []}
            files.append(cur_file)
            cur_page = None
            continue
        m = PAGE_HEAD.match(line)
        if m and cur_file is not None:
            cur_page = {"name": m.group(1).strip(), "page": int(m.group(2)), "bytes": int(m.group(3)) if m.group(3) else None,
                        "flag": m.group(4).strip(), "line_start": i, "line_end": i, "blocks": [], "loose": []}
            cur_file["pages"].append(cur_page)
            continue
        if cur_page is not None and line.strip().startswith("```"):
            in_fence = True
            fence_line = i
            cur_page["block"] = []
            continue
        if cur_file is None:
            preamble.append(line)
        elif cur_page is not None and line.strip() != "---":
            cur_page["loose"].append((i, line))
        elif line.strip() and line.strip() != "---":
            cur_file["notes"].append(line)
    if in_fence:
        raise ArepoError(f"The fenced block that opens at line {fence_line} of {os.path.basename(path)} ({cur_page['name']}, page "
                         f"{cur_page['page']}) is never closed, so its words can't be read whole. Close it with ``` and load the "
                         "bank again. Nothing was loaded.")
    for f in files:
        for p in f["pages"]:
            loose = p.pop("loose")
            if p["blocks"]:
                p["text"] = "\n\n".join(p["blocks"])
                f["notes"].extend(line for _, line in loose if line.strip())
            else:
                while loose and not loose[-1][1].strip():
                    loose.pop()
                p["text"] = "\n".join(line for _, line in loose).strip("\n")
                if loose:
                    p["line_end"] = loose[-1][0]
            p.pop("blocks")
    return title, "\n".join(preamble).strip(), files


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def import_ocr_bank(db_path: str, bank_path: str, *, actor: str = "importer") -> dict:
    """Load one OCR bank. Refuses a bank already loaded. Returns a report of what was loaded and joined."""
    if not os.path.exists(bank_path):
        raise ArepoError(f"There's no OCR bank at {bank_path}.")
    con = connect(db_path)
    name = os.path.basename(bank_path)
    if con.execute("SELECT 1 FROM meta WHERE key = ?", (f"ocr_bank:{name}",)).fetchone():
        raise ArepoError(f"{name} is already loaded in this record.")
    title, preamble, files = parse_ocr_bank(bank_path)
    if not files:
        raise ArepoError(f"{name} doesn't look like an OCR bank: it has no '## FILE:' headings.")
    digest = sha256_file(bank_path)
    t = now()
    first = 1 + max([int(r[0][1:5]) for r in con.execute("SELECT bank_id FROM bank WHERE kind = 'ocr_file'")] or [0])
    index, mismatched_names, short_files = {}, [], []
    n_pages = 0
    written = []
    try:
        begin_write(con)
        for k, f in enumerate(files, start=first):
            fid = f"O{k:04d}"
            body = "\n\n".join(f"--- page {p['page']} ---\n{p['text']}" for p in f["pages"])
            if f["notes"]:
                body += "\n\n--- notes in the bank ---\n" + "\n".join(f["notes"])
            if f["pages_declared"] is not None and len(f["pages"]) != f["pages_declared"]:
                short_files.append(f"{f['name']} ({len(f['pages'])} of {f['pages_declared']} pages)")
            con.execute("INSERT INTO bank(bank_id, kind, label, title, text, parent_id, line_start, line_end, legacy_ref, grade, page_num, added_at) "
                        "VALUES (?, 'ocr_file', ?, ?, ?, NULL, ?, ?, ?, ?, NULL, ?)",
                        (fid, f["name"], f"{f['name']}: machine-read text, {len(f['pages'])} pages", body, f["line"],
                         f["pages"][-1]["line_end"] if f["pages"] else f["line"], f"{name} line {f['line']}", GRADE, t))
            written.append(("bank", fid))
            for p in f["pages"]:
                if p["name"] != f["name"]:
                    mismatched_names.append(f"{f['name']} page {p['page']} is headed {p['name']}")
                pid = f"{fid}.{p['page']}"
                ptitle = f"{f['name']}, page {p['page']} (machine-read" + (f"; {p['flag'].strip(' []')}" if p["flag"] else "") + ")"
                con.execute("INSERT INTO bank(bank_id, kind, label, title, text, parent_id, line_start, line_end, legacy_ref, grade, page_num, added_at) "
                            "VALUES (?, 'ocr_page', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (pid, f"{f['name']} p{p['page']}", ptitle, p["text"], fid, p["line_start"], p["line_end"],
                             f"{name} line {p['line_start']}", GRADE, p["page"], t))
                written.append(("bank", pid))
                index[(f["name"], p["page"])] = pid
                index.setdefault((_norm(f["name"]), p["page"]), pid)
                n_pages += 1
        if preamble:
            con.execute("INSERT INTO legacy_sections(section_id, heading, text, line_start, line_end, source_file, converted_to) VALUES (?,?,?,?,?,?,NULL)",
                        (f"ocr-notes:{name}", f"{title}: notes at the top of the OCR bank", preamble, 1, files[0]["line"] - 1, name))
            written.append(("legacy_section", f"ocr-notes:{name}"))

        joined, joined_pages, waiting, not_found = 0, set(), {}, []
        rows = con.execute("SELECT review_id, page_id, bank_ref FROM page_reviews WHERE bank_ref_kind = 'outside_ocr' AND bank_id IS NULL").fetchall()
        for r in rows:
            m = OUTSIDE_REF.search(r["bank_ref"] or "")
            if not m:
                not_found.append(r["bank_ref"])
                continue
            file_name, page, note = m.group(1).strip(), int(m.group(2)), (m.group(3) or "")
            other = OTHER_BANK.search(note)
            if other and other.group(1) != name:
                waiting[other.group(1)] = waiting.get(other.group(1), 0) + 1
                continue
            pid = index.get((file_name, page)) or index.get((_norm(file_name), page))
            if not pid:
                not_found.append(r["bank_ref"])
                continue
            con.execute("UPDATE page_reviews SET bank_id = ? WHERE review_id = ?", (pid, r["review_id"]))
            con.execute("UPDATE pages SET bank_id = ? WHERE page_id = ? AND bank_id IS NULL", (pid, r["page_id"]))
            joined += 1
            joined_pages.add(r["page_id"])

        used = {r[0] for r in con.execute("SELECT DISTINCT bank_id FROM page_reviews WHERE bank_id LIKE 'O%'")}
        unpointed = [f["name"] for f in files if not any(index[(f["name"], p["page"])] in used for p in f["pages"])]
        report = {"bank": name, "title": title, "sha256": digest, "files": len(files), "ocr_pages": n_pages,
                  "page_looks_joined": joined, "pages_joined": len(joined_pages), "page_looks_waiting_for_other_banks": waiting,
                  "page_looks_not_found_in_bank": len(not_found), "not_found_examples": not_found[:10],
                  "files_short_of_declared_pages": short_files, "page_headings_naming_another_file": mismatched_names[:10],
                  "ocr_files_no_page_look_points_at": unpointed}
        set_meta(con, f"ocr_bank:{name}", json.dumps({"sha256": digest, "bytes": os.path.getsize(bank_path), "files": len(files),
                                                      "pages": n_pages, "loaded_at": t}, ensure_ascii=False))
        vouch(con, written, actor, "import-ocr", name, {k: report[k] for k in ("sha256", "files", "ocr_pages", "page_looks_joined",
                                                                    "page_looks_waiting_for_other_banks", "page_looks_not_found_in_bank")})
        report["search_entries"] = rebuild(con)
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return report
