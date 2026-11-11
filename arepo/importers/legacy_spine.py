"""Import a legacy spine: the master timeline, the master appendix, the page ledger and the correspondence ledger
written under the old rule system (the BUILD-numbered files). The conversion is mechanical: text is carried word for
word, nothing is summarised, and every imported fact is marked 'imported' until a person re-ticks it in Arepo."""
from __future__ import annotations

import calendar
import csv
import glob
import json
import os
import re
from collections import OrderedDict, defaultdict

from .. import prints, search
from ..db import ArepoError, audit, begin_write, connect, now, set_meta, sha256_file

FACT_HEAD = re.compile(r"^### ([^—]+?) — ([^—]+?) — (.+)$")
TIER_TAG = re.compile(r"\[(RECORD|TESTIMONY|INFERENCE|ANALYSIS|COMPUTED|FACT)\b")
SECTION_HEAD = re.compile(r"^##\s*§?\s*(6\.\d+[A-Za-z]?)\s*[—-]")
PIN_DEF = re.compile(r"^\s*[-*]?\s*\*{0,2}\[(6\.\d+[A-Za-z]?\.\d+)\]")
REF_APP = re.compile(r"App\.\s*§?\s*(6\.\d+[A-Za-z]?(?:\.\d+)?)")
REF_SECT = re.compile(r"§\s*(6\.\d+[A-Za-z]?(?:\.\d+)?)")
REF_PIN = re.compile(r"\[(6\.\d+[A-Za-z]?\.\d+)\]")
REF_CORR = re.compile(r"\bC(\d{1,3})(?:\s*[–-]\s*C?(\d{1,3}))?\b")
REF_DITEM = re.compile(r"\bD(\d{1,3})(?:\s*[–-]\s*D?(\d{1,3}))?\b")
LEDGER_APP = re.compile(r"App\.\s*§?\s*(6\.\d+[A-Za-z]?(?:\.\d+)?)(.*)$")

TIERS = {"RECORD": "record", "TESTIMONY": "testimony", "INFERENCE": "inference", "ANALYSIS": "analysis",
         "COMPUTED": "computed", "FACT": "fact"}


# ----------------------------------------------------------------------------------------------- finding the files
def _highest(pattern: str):
    best = None
    for p in glob.glob(pattern):
        m = re.search(r"BUILD(\d+)", os.path.basename(p))
        if m and (best is None or int(m.group(1)) > best[0]):
            best = (int(m.group(1)), p)
    return best


def find_files(src_dir: str, tag: str) -> dict:
    """The highest-numbered timeline, and the appendix and ledgers of the same build."""
    tl = _highest(os.path.join(src_dir, f"{tag}_MASTER_TIMELINE_BUILD*.md"))
    if not tl:
        raise ArepoError(f"I couldn't find a {tag}_MASTER_TIMELINE_BUILD file in {src_dir}.")
    n = tl[0]
    files = {
        "build": n,
        "timeline": tl[1],
        "appendix": os.path.join(src_dir, f"{tag}_MASTER_APPENDIX_BUILD{n}.md"),
        "page_ledger": os.path.join(src_dir, f"{tag}_PAGE_STATUS_LEDGER_BUILD{n}.csv"),
        "corr_ledger": os.path.join(src_dir, f"{tag}_CORRESPONDENCE_LEDGER_BUILD{n}.csv"),
    }
    for k in ("appendix", "page_ledger"):
        if not os.path.exists(files[k]):
            raise ArepoError(f"The build {n} timeline is there but its {k.replace('_', ' ')} isn't: expected {os.path.basename(files[k])}.")
    if not os.path.exists(files["corr_ledger"]):
        files["corr_ledger"] = None
    return files


# ----------------------------------------------------------------------------------------------- small parsers
def parse_date(text: str):
    """(start, end, precision) for a date as written: 2024-09-02, 2025-03, 2025, ~2025-03."""
    t = text.strip()
    approx = t.startswith("~") or "circa" in t.lower()
    t = t.lstrip("~").strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", t)
    if m:
        d = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
        return d, d, "approximate" if approx else "day"
    m = re.match(r"^(\d{4})-(\d{2})\b", t)
    if m:
        y, mo = int(m.group(1)), int(m.group(2))
        if 1 <= mo <= 12:
            last = calendar.monthrange(y, mo)[1]
            return f"{y:04d}-{mo:02d}-01", f"{y:04d}-{mo:02d}-{last:02d}", "approximate" if approx else "month"
    m = re.match(r"^(\d{4})\b", t)
    if m:
        y = int(m.group(1))
        return f"{y:04d}-01-01", f"{y:04d}-12-31", "approximate" if approx else "year"
    return None, None, "unknown"


def _expand(prefix: str, a: str, b):
    a = int(a)
    if b:
        b = int(b)
        if a < b <= a + 50:
            return [f"{prefix}{i}" for i in range(a, b + 1)]
    return [f"{prefix}{a}"]


def extract_refs(text: str):
    """Every reference a piece of text makes, de-duplicated, in order: (ref_text, kind, label)."""
    out = OrderedDict()
    for rx in (REF_APP, REF_SECT, REF_PIN):
        for m in rx.finditer(text):
            label = m.group(1)
            kind = "bank_pinpoint" if label.count(".") == 2 else "bank_section"
            out.setdefault((kind, label), m.group(0))
    for m in REF_CORR.finditer(text):
        for label in _expand("C", m.group(1), m.group(2)):
            out.setdefault(("correspondence", label), m.group(0))
    for m in REF_DITEM.finditer(text):
        for label in _expand("D", m.group(1), m.group(2)):
            out.setdefault(("contradiction", label), m.group(0))
    return [(ref_text, kind, label) for (kind, label), ref_text in out.items()]


def split_row(line: str, ncols: int):
    """Split a markdown table row into ncols cells; any extra pipes stay in the last cell."""
    cells = [c.strip() for c in line.strip().strip("|").split("|")]
    if len(cells) > ncols:
        cells = cells[: ncols - 1] + [" | ".join(cells[ncols - 1:])]
    while len(cells) < ncols:
        cells.append("")
    return cells


def contradiction_status(title: str) -> str:
    t = title.upper()
    for word, status in (("WITHDRAWN", "withdrawn"), ("SUPERSEDED", "superseded"), ("RECONCILED", "reconciled"),
                         ("RESOLVED", "resolved"), ("CLOSED", "closed")):
        if word in t:
            return status
    return "open"


def read_csv(path: str):
    raw = open(path, encoding="utf-8", newline="").read()
    raw = raw.replace("\r\r\n", "\n").replace("\r\n", "\n").replace("\r", "\n")
    rows = list(csv.reader(raw.splitlines()))
    hdr = rows[0]
    return [dict(zip(hdr, r)) for r in rows[1:] if r and len(r) >= len(hdr)], hdr


def h2_sections(lines):
    """[(heading, start_index, end_index_exclusive)] for every '## ' heading; the banner before the first is ('', 0, i)."""
    idx = [i for i, l in enumerate(lines) if l.startswith("## ")]
    out = []
    if idx and idx[0] > 0:
        out.append(("", 0, idx[0]))
    for j, i in enumerate(idx):
        end = idx[j + 1] if j + 1 < len(idx) else len(lines)
        out.append((lines[i][3:].strip(), i, end))
    return out


# ----------------------------------------------------------------------------------------------- the import
def import_legacy_spine(db_path: str, src_dir: str, *, tag: str, case_id: str, title: str, stamp_prefix: str,
                        zones=None, actor: str = "importer", settings=None) -> dict:
    files = find_files(src_dir, tag)
    if os.path.exists(db_path):
        raise ArepoError(f"{db_path} already exists. The import makes a fresh database; move or rename the old one first.")
    con = connect(db_path, create=True)
    t0 = now()
    report = {"build": files["build"], "notes": []}
    try:
        begin_write(con)
        con.execute("INSERT INTO cases(case_id, title, stamp_prefix, zones, settings_json, created_at) VALUES (?,?,?,?,?,?)",
                    (case_id, title, stamp_prefix, json.dumps(zones or []), json.dumps(settings or {}), t0))

        # ---- the appendix becomes the bank
        a_lines = open(files["appendix"], encoding="utf-8", errors="replace").read().split("\n")
        n_sections = n_blocks = n_pins = 0
        seen_sections = set()
        for heading, s, e in h2_sections(a_lines):
            m = SECTION_HEAD.match(a_lines[s]) if heading else None
            label = m.group(1) if m else (heading.split(" — ")[0].strip() if heading else "preamble")
            sid = "S" + label
            k = 2
            while sid in seen_sections:
                sid = f"S{label}#{k}"; k += 1
            seen_sections.add(sid)
            sec_text = "\n".join(a_lines[s:e]).rstrip()
            con.execute("INSERT INTO bank(bank_id, kind, label, title, text, parent_id, line_start, line_end, legacy_ref, added_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (sid, "section", label, heading or "Appendix preamble", sec_text, None, s + 1, e,
                         f"BUILD{files['build']} appendix lines {s + 1}-{e}", t0))
            n_sections += 1
            # blocks inside the section
            bidx = [i for i in range(s + 1, e) if a_lines[i].startswith("### ")]
            block_of_line = {}
            for j, bi in enumerate(bidx):
                be = bidx[j + 1] if j + 1 < len(bidx) else e
                bid = f"{sid}/B{j + 1}"
                con.execute("INSERT INTO bank(bank_id, kind, label, title, text, parent_id, line_start, line_end, legacy_ref, added_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                            (bid, "block", a_lines[bi][4:].strip()[:200], a_lines[bi][4:].strip(), "\n".join(a_lines[bi:be]).rstrip(),
                             sid, bi + 1, be, f"BUILD{files['build']} appendix lines {bi + 1}-{be}", t0))
                n_blocks += 1
                for i in range(bi, be):
                    block_of_line[i] = (bid, be)
            # pinpoints: a tag at the start of a line defines it; it runs to the next definition or block end
            pdefs = [(i, PIN_DEF.match(a_lines[i]).group(1)) for i in range(s + 1, e) if PIN_DEF.match(a_lines[i])]
            for j, (pi, plabel) in enumerate(pdefs):
                parent, limit = block_of_line.get(pi, (sid, e))
                nxt = pdefs[j + 1][0] if j + 1 < len(pdefs) else e
                pe = min(nxt, limit)
                pid = "P" + plabel
                if con.execute("SELECT 1 FROM bank WHERE bank_id = ?", (pid,)).fetchone():
                    report["notes"].append(f"The pinpoint [{plabel}] is defined twice in the appendix; the first one was kept.")
                    continue
                con.execute("INSERT INTO bank(bank_id, kind, label, title, text, parent_id, line_start, line_end, legacy_ref, added_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                            (pid, "pinpoint", plabel, f"[{plabel}]", "\n".join(a_lines[pi:pe]).rstrip(), parent, pi + 1, pe,
                             f"BUILD{files['build']} appendix lines {pi + 1}-{pe}", t0))
                n_pins += 1
        report.update(bank_sections=n_sections, bank_blocks=n_blocks, bank_pinpoints=n_pins)

        # ---- the timeline
        t_lines = open(files["timeline"], encoding="utf-8", errors="replace").read().split("\n")
        parts = h2_sections(t_lines)

        def part(prefix):
            for heading, s, e in parts:
                if heading.upper().startswith(prefix):
                    return heading, s, e
            return None

        p1 = part("PART 1")
        if not p1:
            raise ArepoError("The timeline has no 'PART 1 — CHRONOLOGY' section, so there's nothing to turn into facts.")
        _, s1, e1 = p1
        heads = [i for i in range(s1 + 1, e1) if t_lines[i].startswith("### ")]
        n_facts = 0
        unparsed = []
        for j, hi in enumerate(heads):
            he = heads[j + 1] if j + 1 < len(heads) else e1
            m = FACT_HEAD.match(t_lines[hi])
            if not m:
                unparsed.append(hi + 1)
                date_text, category, ftitle = "", None, t_lines[hi][4:].strip()
            else:
                date_text, category, ftitle = m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
            body = "\n".join(t_lines[hi + 1:he]).strip()
            tm = TIER_TAG.search(body) or TIER_TAG.search(ftitle)
            tier = TIERS[tm.group(1)] if tm else (TIERS.get(category.split("/")[0]) if category else None) or "untagged"
            start, end, prec = parse_date(date_text)
            n_facts += 1
            fid = f"F{n_facts:04d}"
            con.execute("INSERT INTO facts(fact_id, case_id, date_text, date_start, date_end, date_precision, category, title, body, tier, status, created_at, created_by, legacy_ref, line_start) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (fid, case_id, date_text, start, end, prec, category, ftitle, body, tier, "imported", t0, actor,
                         f"BUILD{files['build']} timeline line {hi + 1}", hi + 1))
            for k, (ref_text, kind, label) in enumerate(extract_refs(t_lines[hi] + "\n" + body), start=1):
                con.execute("INSERT INTO fact_sources(source_id, fact_id, ref_text, ref_kind, target_id, resolved) VALUES (?,?,?,?,?,0)",
                            (f"{fid}.{k}", fid, ref_text, kind, label))
        if unparsed:
            report["notes"].append(f"{len(unparsed)} chronology headings didn't follow 'date — category — title' and were imported with the whole heading as the title (lines {unparsed[:10]}).")
        if n_facts != len(heads):
            raise ArepoError("The number of facts imported doesn't match the number of chronology entries. Nothing was saved.")
        report["facts"] = n_facts

        # ---- correspondence: the ledger is the source; the timeline's register is cross-checked
        n_corr = 0
        p2a = part("PART 2A")
        reg = {}
        if p2a:
            for i in range(p2a[1] + 1, p2a[2]):
                l = t_lines[i]
                if re.match(r"^\|\s*C\d+\s*\|", l):
                    c = split_row(l, 6)
                    reg[c[0]] = (i + 1, c)
        if files["corr_ledger"]:
            rows, _ = read_csv(files["corr_ledger"])
            diffs = 0
            for r_i, r in enumerate(rows, start=2):
                cid = r.get("c_num", "").strip()
                if not cid:
                    continue
                ln = reg.get(cid, (None, None))[0]
                if cid in reg:
                    c = reg[cid][1]
                    if c[1] != r.get("date", "") or c[3] != r.get("content", ""):
                        diffs += 1
                con.execute("INSERT INTO correspondence(corr_id, date_text, channel, parties, content, status, bank_ref, legacy_ref) VALUES (?,?,?,?,?,?,?,?)",
                            (cid, r.get("date"), r.get("channel"), r.get("parties"), r.get("content"), r.get("status"), r.get("bank_ref"),
                             f"BUILD{files['build']} correspondence ledger row {r_i}" + (f"; timeline line {ln}" if ln else "")))
                n_corr += 1
            missing = sorted(set(reg) - {r.get("c_num", "").strip() for r in rows}, key=lambda x: int(x[1:]))
            if missing:
                report["notes"].append(f"{len(missing)} rows are in the timeline's register but not the correspondence ledger: {missing[:10]}. They were imported from the timeline.")
                for cid in missing:
                    ln, c = reg[cid]
                    con.execute("INSERT INTO correspondence(corr_id, date_text, channel, parties, content, status, bank_ref, legacy_ref) VALUES (?,?,?,?,?,?,?,?)",
                                (cid, c[1], None, c[2], c[3], c[4], c[5], f"BUILD{files['build']} timeline line {ln}"))
                    n_corr += 1
            if diffs:
                report["notes"].append(f"{diffs} correspondence rows read differently in the timeline's register and the ledger; the ledger's wording was kept.")
        else:
            for cid, (ln, c) in reg.items():
                con.execute("INSERT INTO correspondence(corr_id, date_text, channel, parties, content, status, bank_ref, legacy_ref) VALUES (?,?,?,?,?,?,?,?)",
                            (cid, c[1], None, c[2], c[3], c[4], c[5], f"BUILD{files['build']} timeline line {ln}"))
                n_corr += 1
        report["correspondence"] = n_corr

        # ---- contradictions (Part 3)
        n_d = 0
        p3 = part("PART 3")
        if p3:
            for i in range(p3[1] + 1, p3[2]):
                l = t_lines[i]
                if re.match(r"^\|\s*D\d+\s*\|", l):
                    c = split_row(l, 4)
                    con.execute("INSERT INTO contradictions(d_id, title, evidence, why, status, legacy_ref) VALUES (?,?,?,?,?,?)",
                                (c[0], c[1], c[2], c[3], contradiction_status(c[1]), f"BUILD{files['build']} timeline line {i + 1}"))
                    n_d += 1
        report["contradictions"] = n_d

        # ---- clocks (Part 4A) and the rest of Part 4 split by subsection
        n_k = 0
        p4 = part("PART 4")
        subsections = []
        if p4:
            sidx = [i for i in range(p4[1] + 1, p4[2]) if t_lines[i].startswith("### ")]
            for j, si in enumerate(sidx):
                se = sidx[j + 1] if j + 1 < len(sidx) else p4[2]
                subsections.append((t_lines[si][4:].strip(), si, se))
            for heading, si, se in subsections:
                if heading.upper().startswith("4A"):
                    for i in range(si + 1, se):
                        l = t_lines[i]
                        if l.startswith("|") and not re.match(r"^\|\s*-{2,}", l) and not re.match(r"^\|\s*Clock\s*\|", l, re.I):
                            c = split_row(l, 4)
                            n_k += 1
                            con.execute("INSERT INTO clocks(clock_id, label, due_text, due_second_zone, source_status, legacy_ref) VALUES (?,?,?,?,?,?)",
                                        (f"K{n_k}", c[0], c[1], c[2], c[3], f"BUILD{files['build']} timeline line {i + 1}"))
        report["clocks"] = n_k
        if n_k:
            from ..clocks import fill_due_dates
            dated = fill_due_dates(con)
            report["notes"].append(f"{dated['clocks dated from their words']} of {n_k} clocks name a plain day, so their due day was worked out "
                                   "from their words (kept as written); the rest are read as written.")

        # ---- everything else in the timeline, word for word
        n_leg = 0

        def legacy(sec_id, heading, s, e, converted=None):
            nonlocal n_leg
            text = "\n".join(t_lines[s:e]).strip()
            if not text:
                return
            con.execute("INSERT INTO legacy_sections(section_id, heading, text, line_start, line_end, source_file, converted_to) VALUES (?,?,?,?,?,?,?)",
                        (sec_id, heading, text, s + 1, e, os.path.basename(files["timeline"]), converted))
            n_leg += 1

        for heading, s, e in parts:
            up = heading.upper()
            if up.startswith("PART 1"):
                first = heads[0] if heads else e
                legacy("part-1-preamble", heading + " (preamble)", s, first)
            elif up.startswith("PART 4"):
                first = subsections[0][1] if subsections else e
                legacy("part-4-preamble", heading + " (preamble)", s, first)
                for sub_heading, si, se in subsections:
                    key = sub_heading.split(" ")[0].strip(" —").lower()
                    legacy(f"part-4-{key}", sub_heading, si, se, "clocks" if key == "4a" else None)
            elif up.startswith("PART 2A"):
                legacy("part-2a", heading, s, e, "correspondence")
            elif up.startswith("PART 3"):
                legacy("part-3", heading, s, e, "contradictions")
            elif heading == "":
                legacy("banner", "Timeline banner", s, e)
            else:
                key = re.sub(r"[^a-z0-9]+", "-", up.split(" — ")[0].lower()).strip("-") or "section"
                legacy(key, heading, s, e)
        report["legacy_sections"] = n_leg

        # ---- the page ledger: documents, pages (one per physical page), reviews (one per ledger row)
        rows, hdr = read_csv(files["page_ledger"])
        docs, pages = {}, {}
        n_rev = 0
        kinds = defaultdict(int)
        for r_i, r in enumerate(rows, start=2):
            fp = r.get("file_path", "").strip()
            if fp not in docs:
                did = f"DOC{len(docs) + 1:04d}"
                docs[fp] = did
                pt = r.get("page_total", "").strip()
                con.execute("INSERT INTO documents(doc_id, case_id, file_name, file_path, sha256, container_type, source_location, page_total, added_at, legacy_ref) VALUES (?,?,?,?,?,?,?,?,?,?)",
                            (did, case_id, os.path.basename(fp.replace("\\", "/")), fp, r.get("sha256"), r.get("container_type"),
                             r.get("source_location"), int(pt) if pt.isdigit() else None, t0, f"BUILD{files['build']} page ledger row {r_i}"))
            did = docs[fp]
            pn = int(r.get("page_num", "0").strip() or 0)
            if (did, pn) not in pages:
                pid = f"PG{len(pages) + 1:06d}"
                pages[(did, pn)] = pid
                con.execute("INSERT INTO pages(page_id, doc_id, page_num, stamp, bank_id, legacy_ref) VALUES (?,?,?,?,?,?)",
                            (pid, did, pn, f"{stamp_prefix}{len(pages):06d}", None, f"BUILD{files['build']} page ledger row {r_i}"))
            pid = pages[(did, pn)]
            ref = (r.get("bank_ref") or "").strip()
            target = None
            if ref.startswith("App"):
                m = LEDGER_APP.match(ref)
                if m:
                    label = m.group(1)
                    kind = "bank_pinpoint" if label.count(".") == 2 else "bank_section"
                    target = ("P" if kind == "bank_pinpoint" else "S") + label
                else:
                    kind = "unreadable"
            elif ref.startswith("OCR ext"):
                kind = "outside_ocr"
            elif not ref:
                kind = "none"
            else:
                kind = "unreadable"
            kinds[kind] += 1
            n_rev += 1
            con.execute("INSERT INTO page_reviews(review_id, page_id, page_type_seen, render_status, render_dpi, eyes_on_date, eyes_on_note, marks_present, contested_flag, "
                        "mark_read_primary, mark_read_independent, mark_status, extract_methods, text_bytes_layout, text_bytes_tess, disagreement_note, flag, tool_limitation, "
                        "bank_ref, bank_ref_kind, bank_id, reviewer, legacy_ref) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (f"R{n_rev:06d}", pid, r.get("page_type_seen"), r.get("render_status"), r.get("render_dpi"), r.get("eyes_on_date"),
                         r.get("eyes_on_note"), r.get("marks_present"), r.get("contested_flag"), r.get("mark_read_primary"),
                         r.get("mark_read_independent"), r.get("mark_status"), r.get("extract_methods"), r.get("text_bytes_layout"),
                         r.get("text_bytes_tess"), r.get("disagreement_note"), r.get("flag"), r.get("tool_limitation"), ref, kind,
                         target, "legacy ledger", f"BUILD{files['build']} page ledger row {r_i}"))
        report.update(documents=len(docs), pages=len(pages), page_reviews=n_rev, page_bank_refs=dict(kinds))

        # ---- resolve every reference that can be resolved inside this database
        con.execute("UPDATE fact_sources SET resolved = 1, target_id = 'S' || target_id WHERE ref_kind = 'bank_section' AND ('S' || target_id) IN (SELECT bank_id FROM bank)")
        con.execute("UPDATE fact_sources SET resolved = 1, target_id = 'P' || target_id WHERE ref_kind = 'bank_pinpoint' AND ('P' || target_id) IN (SELECT bank_id FROM bank)")
        con.execute("UPDATE fact_sources SET resolved = 1 WHERE ref_kind = 'correspondence' AND target_id IN (SELECT corr_id FROM correspondence)")
        con.execute("UPDATE fact_sources SET resolved = 1 WHERE ref_kind = 'contradiction' AND target_id IN (SELECT d_id FROM contradictions)")
        con.execute("UPDATE page_reviews SET bank_id = NULL WHERE bank_id IS NOT NULL AND bank_id NOT IN (SELECT bank_id FROM bank)")
        con.execute("UPDATE pages SET bank_id = (SELECT r.bank_id FROM page_reviews r WHERE r.page_id = pages.page_id AND r.bank_id IS NOT NULL ORDER BY r.review_id LIMIT 1)")

        # ---- search, provenance, and the first link in the audit chain
        report["search_entries"] = search.rebuild(con)
        sources = {}
        for k in ("timeline", "appendix", "page_ledger", "corr_ledger"):
            p = files.get(k)
            if p:
                sources[k] = {"file": os.path.basename(p), "bytes": os.path.getsize(p), "sha256": sha256_file(p)}
        set_meta(con, "imported_from", json.dumps(sources))
        set_meta(con, "imported_at", t0)
        set_meta(con, "legacy_build", str(files["build"]))
        counts = {k: v for k, v in report.items() if k != "notes"}
        prints.vouch(con, prints.everything(con), actor, "import", case_id, {"sources": sources, "counts": counts})
        con.commit()
    except Exception:
        con.close()
        if os.path.exists(db_path):
            os.remove(db_path)
        raise
    con.close()
    return report
