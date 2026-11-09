"""The checker: proves the record hangs together, with no AI involved. Plain-English report plus a one-line summary."""
from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter

from .db import held_file_sha, verify_audit

SECT = re.compile(r"(6\.\d+[A-Za-z]?(?:\.\d+)?)")


def _corr_resolution(con: sqlite3.Connection):
    """(resolved, register_only, unresolved_rows) for the correspondence register's bank references."""
    bank = {r[0] for r in con.execute("SELECT bank_id FROM bank")}
    resolved = register_only = 0
    unresolved = []
    for row in con.execute("SELECT corr_id, bank_ref FROM correspondence"):
        ref = (row["bank_ref"] or "").strip()
        labels = SECT.findall(ref)
        if not labels or "register-only" in ref or ref.startswith("ledger-only"):
            register_only += 1
            continue
        missing = [l for l in labels if ("P" + l if l.count(".") == 2 else "S" + l) not in bank]
        if missing:
            unresolved.append((row["corr_id"], row["bank_ref"], missing))
        else:
            resolved += 1
    return resolved, register_only, unresolved


def run_check(con: sqlite3.Connection, files: bool = True):
    """Returns (report_text, blocking_count, summary_dict). With files=True every file the record holds is fingerprinted again."""
    q = lambda sql, *a: con.execute(sql, a).fetchone()[0]
    lines = []
    say = lines.append
    case = con.execute("SELECT case_id, title FROM cases LIMIT 1").fetchone()
    n_facts = q("SELECT count(*) FROM facts WHERE status != 'retired'")
    n_pages = q("SELECT count(*) FROM pages")
    n_docs = q("SELECT count(*) FROM documents")
    n_bank = q("SELECT count(*) FROM bank")
    n_rev = q("SELECT count(*) FROM page_reviews")
    blocking = 0
    reported = {}

    say(f"Record check for {case['title'] if case else 'this case'}.")
    say(f"The record holds {n_facts} facts, {n_docs} documents with {n_pages} pages ({n_rev} looks at those pages), and {n_bank} banked entries.")
    say("")
    say("Things that must be right (any problem here turns the strip red):")

    # 1. every reference a fact makes, of any kind, lands on something real
    bad_refs = con.execute("SELECT f.fact_id, f.title, s.ref_text, s.ref_kind FROM fact_sources s JOIN facts f USING(fact_id) "
                           "WHERE s.resolved = 0 AND f.status != 'retired' ORDER BY f.fact_id").fetchall()
    if bad_refs:
        blocking += len(bad_refs)
        say(f"  ✗ {len(bad_refs)} references from facts point at things that aren't in the record. First ones:")
        for r in bad_refs[:8]:
            say(f"      {r['fact_id']} ('{r['title'][:70]}') cites {r['ref_text']}")
    else:
        say("  ✓ Every reference a fact makes lands on something real (banked text, a page, a letter or a contradiction).")

    # 1b. a fact ticked in Arepo must stand on at least one real source
    bare = con.execute("SELECT fact_id, title FROM facts f WHERE status = 'approved' AND NOT EXISTS "
                       "(SELECT 1 FROM fact_sources s WHERE s.fact_id = f.fact_id AND s.resolved = 1)").fetchall()
    if bare:
        blocking += len(bare)
        say(f"  ✗ {len(bare)} facts ticked in Arepo have no real source: " + ", ".join(r["fact_id"] for r in bare[:10]) + ".")
    else:
        say("  ✓ Every fact ticked in Arepo stands on at least one real source.")

    # 2. page reviews' internal bank references
    bad_page_bank = con.execute("SELECT r.review_id, p.stamp, d.file_name, p.page_num, r.bank_ref FROM page_reviews r JOIN pages p USING(page_id) JOIN documents d USING(doc_id) "
                                "WHERE r.bank_ref_kind IN ('bank_section','bank_pinpoint') AND r.bank_id IS NULL").fetchall()
    n_internal = q("SELECT count(*) FROM page_reviews WHERE bank_ref_kind IN ('bank_section','bank_pinpoint')")
    if bad_page_bank:
        blocking += len(bad_page_bank)
        say(f"  ✗ {len(bad_page_bank)} of {n_internal} page reviews say the page's words are banked here, but the entry doesn't exist. First ones:")
        for r in bad_page_bank[:8]:
            say(f"      {r['stamp']} ({r['file_name']} page {r['page_num']}) says {r['bank_ref']}")
    else:
        say(f"  ✓ All {n_internal} pages whose words are banked here point at a real entry.")

    # 3. the audit chain
    n_audit, bad_seq = verify_audit(con)
    if bad_seq is not None:
        blocking += 1
        say(f"  ✗ The audit log has been changed: the chain breaks at entry {bad_seq} of {n_audit}.")
    else:
        say(f"  ✓ The audit log is unbroken ({n_audit} {'entry' if n_audit == 1 else 'entries'}).")

    # 4. stamps and page uniqueness (the database enforces both; this proves it)
    dup_stamps = q("SELECT count(*) FROM (SELECT stamp FROM pages GROUP BY stamp HAVING count(*) > 1)")
    dup_pages = q("SELECT count(*) FROM (SELECT doc_id, page_num FROM pages GROUP BY doc_id, page_num HAVING count(*) > 1)")
    if dup_stamps or dup_pages:
        blocking += dup_stamps + dup_pages
        say(f"  ✗ {dup_stamps} page stamps are used twice and {dup_pages} pages appear twice.")
    else:
        say("  ✓ Every page stamp is used once, and every page appears once.")

    # 5. correspondence references that name a banked entry which doesn't exist
    c_ok, c_reg, c_bad = _corr_resolution(con)
    n_corr = q("SELECT count(*) FROM correspondence")
    if c_bad:
        blocking += len(c_bad)
        say(f"  ✗ {len(c_bad)} correspondence rows point at banked entries that don't exist. First ones:")
        for cid, ref, missing in c_bad[:8]:
            say(f"      {cid} says {ref} (missing: {', '.join(missing)})")
    else:
        say(f"  ✓ Every correspondence row that points at banked text lands on a real entry ({c_ok} of {n_corr}; the other {c_reg} are in the register only).")

    # 6. banked letters nobody lists in the register (the case names the banked section that holds its letters)
    settings = json.loads(con.execute("SELECT settings_json FROM cases LIMIT 1").fetchone()[0] or "{}")
    corr_sec = settings.get("correspondence_section")
    if corr_sec:
        cited = set()
        for r in con.execute("SELECT bank_ref FROM correspondence"):
            cited.update(re.findall(re.escape(corr_sec) + r"\.\d+", r[0] or ""))
        orphans = [r[0] for r in con.execute("SELECT label FROM bank WHERE kind = 'pinpoint' AND label LIKE ? ORDER BY line_start", (corr_sec + ".%",))
                   if r[0] not in cited]
        reported["banked_letters_not_in_register"] = len(orphans)
        if orphans:
            blocking += len(orphans)
            say(f"  ✗ {len(orphans)} banked letters in section {corr_sec} aren't listed in the correspondence register: {', '.join(orphans[:10])}.")
        else:
            say(f"  ✓ Every banked letter in section {corr_sec} is listed in the correspondence register.")

    # 7. every file the record holds is still there and unchanged
    held = con.execute("SELECT doc_id, file_name, held_at, held_sha256, held_how FROM documents WHERE held_at IS NOT NULL").fetchall()
    unprinted = [r for r in held if not r["held_sha256"]]
    by_name = [r for r in held if r["held_how"] == "name, not yet confirmed"]
    reported["documents_held"] = len(held)
    reported["documents_located_by_name_only"] = len(by_name)
    reported["documents_held_without_fingerprint"] = len(unprinted)
    file_problems = 0
    if files:
        missing_f, changed_f = [], []
        for r in held:
            sha = held_file_sha(r["held_at"])
            if sha is None:
                missing_f.append(r)
            elif r["held_sha256"] and sha != r["held_sha256"]:
                changed_f.append(r)
        file_problems = len(missing_f) + len(changed_f)
        if file_problems:
            blocking += file_problems
            say(f"  ✗ {len(missing_f)} files the record holds are missing and {len(changed_f)} have changed since they were taken in. First ones:")
            for r in (missing_f + changed_f)[:8]:
                say(f"      {r['doc_id']} {r['file_name']}: {'missing' if r in missing_f else 'changed'} at {r['held_at']}")
        else:
            say(f"  ✓ All {len(held)} files the record holds are where it says, and unchanged.")
    else:
        say("  • Files on disk weren't checked this time.")
    reported["file_problems"] = file_problems

    # 9. every intake finished: its files took their place
    stuck = [k[len("intake:"):] for k, v in con.execute("SELECT key, value FROM meta WHERE key LIKE 'intake:%'") if not json.loads(v).get("finished")]
    reported["intakes_not_finished"] = len(stuck)
    if stuck:
        blocking += len(stuck)
        say(f"  ✗ {len(stuck)} intakes were recorded but their files weren't moved into place: {', '.join(stuck)}. "
            "Run 'arepo finish-intake --batch NAME' for each. Nothing is lost.")
    else:
        say("  ✓ Every intake finished: its files are where the record says.")

    # 10. every settled statement, and every version of every working note, front, evidence-wanted item and draft, is exactly
    #     as it was written; every recorded draft file is too, and (when files are checked) still where it was, unchanged
    from . import lanes as _lanes
    from .notes import row_sha, statement_sha
    logged, st_logged, lane_logged, file_logged = {}, {}, {}, {}
    lane_actions = {f"{ln.name}-{x}": ln for ln in _lanes.LANES for x in ("add", "edit")}
    for action, obj, detail in con.execute("SELECT action, object_id, detail_json FROM audit ORDER BY seq"):
        if action not in ("note-add", "note-edit", "notes-from-legacy", "settle", "draft-file") and action not in lane_actions \
                and action not in _lanes.BULK_ACTIONS:
            continue
        d = json.loads(detail)
        if action == "notes-from-legacy":
            for nid, sha in (d.get("sha256") or {}).items():
                logged[(nid, 1)] = sha
        elif action == "settle":
            st_logged[obj] = d.get("sha256")
        elif action == "draft-file":
            file_logged[(obj, d.get("file_no"))] = d.get("sha256")
        elif action in _lanes.BULK_ACTIONS:
            for rid, sha in (d.get("sha256") or {}).items():
                lane_logged[(_lanes.BULK_ACTIONS[action].name, rid, 1)] = sha
        elif action in lane_actions:
            lane_logged[(lane_actions[action].name, obj, d.get("version"))] = d.get("sha256")
        else:
            logged[(obj, d.get("version"))] = d.get("sha256")
    present, altered = set(), []
    for r in con.execute("SELECT * FROM note_versions ORDER BY note_id, version"):
        present.add((r["note_id"], r["version"]))
        if logged.get((r["note_id"], r["version"])) != row_sha(r):
            altered.append(f"{r['note_id']} version {r['version']}")
    altered += [f"{nid} version {v} (gone)" for nid, v in logged if (nid, v) not in present]
    altered += [r["note_id"] for r in con.execute("SELECT n.note_id FROM notes n WHERE n.version != (SELECT max(version) FROM note_versions v WHERE v.note_id = n.note_id)")]
    present_st = set()
    for r in con.execute("SELECT statement_id, text, given_by FROM statements"):
        present_st.add(r["statement_id"])
        if st_logged.get(r["statement_id"]) != statement_sha(r["text"], r["given_by"]):
            altered.append(r["statement_id"])
    altered += [f"{sid} (gone)" for sid in st_logged if sid not in present_st]
    lane_versions = 0
    for ln in _lanes.LANES:
        seen = set()
        for r in con.execute(f"SELECT * FROM {ln.versions} ORDER BY {ln.id_col}, version"):
            lane_versions += 1
            key = (ln.name, r[ln.id_col], r["version"])
            seen.add(key)
            if lane_logged.get(key) != _lanes.version_sha(ln, r):
                altered.append(f"{r[ln.id_col]} version {r['version']}")
            # the current row must be its latest version, word for word
        for r in con.execute(f"SELECT t.* FROM {ln.table} t WHERE t.version != (SELECT max(version) FROM {ln.versions} v WHERE v.{ln.id_col} = t.{ln.id_col})"):
            altered.append(r[ln.id_col])
        for r in con.execute(f"SELECT * FROM {ln.table}"):
            if lane_logged.get((ln.name, r[ln.id_col], r["version"])) != _lanes.version_sha(ln, r):
                altered.append(f"{r[ln.id_col]} (current)")
        altered += [f"{rid} version {v} (gone)" for name, rid, v in lane_logged if name == ln.name and (name, rid, v) not in seen]
    draft_files = con.execute("SELECT * FROM draft_files ORDER BY draft_id, file_no").fetchall()
    gone_or_changed = []
    for r in draft_files:
        if file_logged.get((r["draft_id"], r["file_no"])) != _lanes.file_sha(r):
            altered.append(f"{r['draft_id']} file {r['file_no']}")
        if files:
            sha = held_file_sha(r["file_path"])
            if sha != r["sha256"]:
                gone_or_changed.append(f"{r['draft_id']} file {r['file_no']} ({'missing' if sha is None else 'changed'} at {r['file_path']})")
    altered += [f"{d} file {n} (gone)" for d, n in file_logged if not any(r["draft_id"] == d and r["file_no"] == n for r in draft_files)]
    n_versions, n_st = q("SELECT count(*) FROM note_versions"), q("SELECT count(*) FROM statements")
    reported["workbench_or_statements_altered"] = len(altered)
    if altered:
        blocking += len(altered)
        say(f"  ✗ {len(altered)} settled statements or versions of working notes, fronts, evidence items, drafts or draft files don't match "
            f"what the log recorded when they were written: {', '.join(altered[:10])}. The database has been changed outside Arepo.")
    else:
        say(f"  ✓ Every settled statement ({n_st}), every version of every working note ({n_versions}), and every version of every front, "
            f"evidence-wanted item and draft ({lane_versions}) is exactly as written.")
    reported["draft_files_missing_or_changed"] = len(gone_or_changed)
    if files and draft_files:
        if gone_or_changed:
            blocking += len(gone_or_changed)
            say(f"  ✗ {len(gone_or_changed)} recorded draft files are missing or have changed: {'; '.join(gone_or_changed[:6])}. "
                "A new version is a new file: put the recorded one back (from a backup), and record the new one with 'arepo draft-file'.")
        else:
            say(f"  ✓ All {len(draft_files)} recorded draft files are where they were, and unchanged.")

    say("")
    say("Things to know (they don't turn the strip red):")

    no_ref = q("SELECT count(*) FROM facts f WHERE f.status = 'imported' AND NOT EXISTS (SELECT 1 FROM fact_sources s WHERE s.fact_id = f.fact_id)")
    reported["facts_without_any_reference"] = no_ref
    say(f"  • {no_ref} facts carried over from the old record don't point at anything yet (no page, banked entry, letter or contradiction named).")
    if by_name:
        say(f"  • {len(by_name)} documents were located by name only (the old record's fingerprints are of converted copies). "
            "Check each is the right file, then confirm it: 'arepo confirm --list' shows them, 'arepo confirm DOC0001 --who NAME' signs one off.")
    if unprinted:
        say(f"  • {len(unprinted)} held files have no fingerprint yet, so they can't be checked for changes.")

    outside = con.execute("SELECT bank_ref FROM page_reviews WHERE bank_ref_kind = 'outside_ocr' AND bank_id IS NULL").fetchall()
    out_files = Counter(re.sub(r"\s+p\d+\b.*$", "", r[0].split("·", 1)[-1].strip()) for r in outside)
    waiting = Counter()
    for (ref,) in outside:
        m = re.search(r"(OCR_TEXT_BANK_\S+?\.md)", ref or "")
        waiting[m.group(1) if m else "an outside OCR bank"] += 1
    machine = q("SELECT count(*) FROM page_reviews WHERE bank_ref_kind = 'outside_ocr' AND bank_id IS NOT NULL")
    reported["pages_banked_outside"] = len(outside)
    reported["page_looks_machine_read"] = machine
    if machine:
        say(f"  • {machine} page-looks have their words here as machine-read OCR text (a finding aid; the page itself is the evidence).")
    if outside:
        say(f"  • {len(outside)} page-looks still have their words in an outside OCR bank that isn't loaded ({len(out_files)} files): "
            + "; ".join(f"{v} waiting for {k}" for k, v in waiting.most_common()) + ".")
    else:
        say("  • No page-look is waiting for an outside OCR bank.")

    gaps = 0
    missing_pages = 0
    for d in con.execute("SELECT doc_id, page_total FROM documents WHERE page_total IS NOT NULL"):
        have = {r[0] for r in con.execute("SELECT page_num FROM pages WHERE doc_id = ?", (d["doc_id"],))}
        want = set(range(1, d["page_total"] + 1))
        if want - have:
            gaps += 1
            missing_pages += len(want - have)
    reported["documents_with_missing_pages"] = gaps
    reported["missing_pages"] = missing_pages
    say(f"  • {gaps} documents have pages nobody has looked at yet ({missing_pages} pages in all).")

    multi = q("SELECT count(*) FROM (SELECT page_id FROM page_reviews GROUP BY page_id HAVING count(*) > 1)")
    reported["pages_looked_at_more_than_once"] = multi
    say(f"  • {multi} pages have been looked at more than once (each look is kept).")

    flags = Counter((r[0] or "").strip() for r in con.execute("SELECT flag FROM page_reviews"))
    flagged = {k: v for k, v in flags.items() if k and k not in ("none",)}
    reported["page_flags"] = flagged
    if flagged:
        say("  • Page flags: " + "; ".join(f"{v} {k.replace('_', ' ').replace(';', ' and ')}" for k, v in sorted(flagged.items(), key=lambda kv: -kv[1])) + ".")

    imported = q("SELECT count(*) FROM facts WHERE status = 'imported'")
    reported["facts_imported_not_reticked"] = imported
    say(f"  • {imported} of {n_facts} facts were carried over from the old record and haven't been re-ticked in Arepo yet.")

    tiers = Counter(r[0] for r in con.execute("SELECT tier FROM facts WHERE status != 'retired'"))
    say("  • How sure the facts are: " + ", ".join(f"{v} {k}" for k, v in tiers.most_common()) + ".")

    open_d = q("SELECT count(*) FROM contradictions WHERE status = 'open'")
    say(f"  • {open_d} contradictions are open.")
    pending = q("SELECT count(*) FROM proposals WHERE status = 'pending'")
    say(f"  • {pending} proposals are waiting for a tick.")
    received = q("SELECT count(*) FROM documents WHERE status = 'received'")
    reported["documents_received_not_looked_at"] = received
    if received:
        say(f"  • {received} documents have arrived and are waiting to be looked at.")
    n_items = q("SELECT count(*) FROM open_items WHERE status = 'open'")
    reported["open_items"] = n_items
    say(f"  • {n_items} open items need a person ('arepo items' lists them).")
    reported["settled_statements"] = n_st
    if n_st:
        say(f"  • {n_st} settled statements (someone's own account, in their words) are in the record.")
    n_notes = q("SELECT count(*) FROM notes")
    reported["working_notes"] = n_notes
    if n_notes:
        kinds = Counter(r[0] for r in con.execute("SELECT kind FROM notes"))
        leads = q("SELECT count(*) FROM notes WHERE kind = 'lead' AND status IN ('open','working')")
        say(f"  • The workbench holds {n_notes} working notes (" + ", ".join(f"{v} {k}" for k, v in kinds.most_common())
            + f"); {leads} leads are still open. Notes are thinking, not part of the record.")
    n_fronts = q("SELECT count(*) FROM fronts WHERE kind = 'front'")
    n_top = q("SELECT count(*) FROM fronts WHERE kind = 'top of lane'")
    states = Counter(r[0] for r in con.execute("SELECT state FROM fronts WHERE kind = 'front'"))
    reported["fronts"] = n_fronts
    if n_fronts or n_top:
        say(f"  • The strategy lane holds {n_fronts} fronts (" + (", ".join(f"{v} {k}" for k, v in states.most_common()) or "none")
            + f") and {n_top} entries at the top of the lane.")
    ev = Counter(r[0] for r in con.execute("SELECT state FROM evidence_wanted WHERE kind = 'item'"))
    reported["evidence_wanted"] = dict(ev)
    reported["evidence_still_to_come"] = ev.get("not held", 0) + ev.get("asked for", 0) + ev.get("not sorted", 0)
    if ev:
        say("  • Evidence wanted: " + ", ".join(f"{v} {k}" for k, v in sorted(ev.items())) + ".")
    dr = Counter(r[0] for r in con.execute("SELECT status FROM drafts"))
    reported["drafts"] = sum(dr.values())
    if dr:
        say(f"  • Drafts and filings: {sum(dr.values())} (" + ", ".join(f"{v} {k}" for k, v in sorted(dr.items()))
            + f"), with {len(draft_files)} recorded files.")

    verdict = "CLEAN" if blocking == 0 else f"{blocking} blocking"
    if by_name:
        verdict += f" ({len(by_name)} file{'s' if len(by_name) != 1 else ''} to confirm)"
    summary = (f"RECORD CHECK: {n_facts} facts · {n_pages} pages · {n_docs} documents · {n_bank} bank entries | {verdict} | "
               f"no-reference facts {no_ref} · outside-OCR pages {len(outside)} · docs with unread pages {gaps} · imported not re-ticked {imported}"
               f" · received not looked at {received} · open items {n_items} · working notes {n_notes}"
               f" · fronts {n_fronts} · evidence still to come {reported['evidence_still_to_come']} · drafts {reported['drafts']}"
               + (f" · files checked {len(held)}" if files else " · files not checked"))
    say("")
    say(summary)
    summ = {"facts": n_facts, "pages": n_pages, "documents": n_docs, "bank": n_bank, "page_reviews": n_rev,
            "blocking": blocking, "correspondence_resolved": c_ok, "correspondence_register_only": c_reg, **reported}
    return "\n".join(lines), blocking, summ
