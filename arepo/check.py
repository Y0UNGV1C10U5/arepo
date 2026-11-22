"""The checker: proves the record hangs together, with no AI involved. Plain-English report plus a one-line summary."""
from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter

from .db import held_file_sha, placeholder_of, retired_ids, verify_audit

SECT = re.compile(r"(6\.\d+[A-Za-z]?(?:\.\d+)?)")


def _corr_resolution(con: sqlite3.Connection):
    """(resolved, register_only, unresolved_rows) for the bank references of the letters carried over from the old record.
    A letter ticked in from a proposal is checked with what it rests on instead (the check after this one)."""
    bank = {r[0] for r in con.execute("SELECT bank_id FROM bank")}
    resolved = register_only = 0
    unresolved = []
    for row in con.execute("SELECT corr_id, bank_ref FROM correspondence WHERE from_proposal IS NULL"):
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


def _logged(con: sqlite3.Connection) -> dict:
    """What the log says was written: the fingerprint of every version, statement and draft file (and, where it was logged,
    of who wrote it, when and why), every link made, and every thing taken off a front or hung back on."""
    from . import lanes
    out = {"versions": {}, "stamps": {}, "statements": {}, "statement_stamps": {}, "files": {}, "file_stamps": {},
           "note_links": set(), "lane_links": set(), "hung": [], "front_changes": {}, "taken_out": {}}
    lane_actions = {f"{ln.name}-{x}": ln.name for ln in lanes.LANES for x in ("add", "edit")}
    bulk = {"notes-from-legacy": "note", **{a: ln.name for a, ln in lanes.BULK_ACTIONS.items()}}
    lane_links = {f"{ln.name}-link" for ln in (lanes.DOCKET, lanes.DISCOVERY, lanes.AUTHORITY, lanes.COST)}   # (front-link has its own branch below)
    from .erase import audit_details
    for action, obj, d in audit_details(con):
        if action in ("note-add", "note-edit") or action in lane_actions:
            key = (lane_actions.get(action, "note"), obj, d.get("version"))
            out["versions"][key], out["stamps"][key] = d.get("sha256"), d.get("stamp")
            out["note_links"] |= {(obj, t) for t in d.get("links") or []}
        elif action in bulk:
            for rid, sha in (d.get("sha256") or {}).items():
                key = (bulk[action], rid, 1)
                out["versions"][key], out["stamps"][key] = sha, (d.get("stamps") or {}).get(rid)
        elif action == "settle":
            out["statements"][obj], out["statement_stamps"][obj] = d.get("sha256"), d.get("stamp")
        elif action == "draft-file":
            out["files"][(obj, d.get("file_no"))], out["file_stamps"][(obj, d.get("file_no"))] = d.get("sha256"), d.get("stamp")
        elif action == "note-link":
            out["note_links"] |= {(obj, t) for t in d.get("targets") or []}
        elif action == "hang-theories":
            for nid, targets in (d.get("by_front_column") or {}).items():
                out["note_links"] |= {(nid, t) for t in targets}
        elif action in ("evidence-link", "lane-link") or action in lane_links:
            out["lane_links"] |= {(obj, t) for t in d.get("targets") or []}
        elif action == "front-link":
            out["hung"] += [(obj, t) for t in d.get("hung") or []]
            out["lane_links"] |= {(obj, t) for t in d.get("rests_on") or []}
        elif action in ("take-out", "bring-back"):
            out["taken_out"].update({int(seq): sha for seq, sha in (d.get("changes") or {}).items()})
        elif action in ("take-off", "front-back"):
            out["front_changes"].update({int(seq): sha for seq, sha in (d.get("changes") or {}).items()})
    # Something hung on a front is a link from it: a note's in note_links, an evidence item's in lane_links (a draft's is its front).
    notes = {r[0] for r in con.execute("SELECT note_id FROM notes")}
    items = {r[0] for r in con.execute("SELECT item_id FROM evidence_wanted")}
    items |= {r[0] for r in con.execute("SELECT ruling_id FROM rulings")} | {r[0] for r in con.execute("SELECT decision_id FROM decisions")}
    for front, t in out["hung"]:
        if t in notes or (t not in items and re.match(r"^N\d+$", t)):
            out["note_links"].add((t, front))
        elif t in items or re.match(r"^L", t):
            out["lane_links"].add((t, front))
        elif re.match(r"^(DK|DV|AU|CT)\d+$", t):          # a row of the four tables hangs from the front's side
            out["lane_links"].add((front, t))
    return out


def _kept_beside_the_record(con: sqlite3.Connection, files: bool):
    """(what doesn't match the log, counts, the recorded draft files, draft files missing or changed on disk)."""
    from . import lanes
    from .notes import row_sha, row_stamp, statement_sha, statement_stamp
    log = _logged(con)
    altered, counts = [], {"note_versions": 0, "lane_versions": 0}
    kinds = [("note", "notes", "note_versions", "note_id", row_sha, row_stamp)] + [
        (ln.name, ln.table, ln.versions, ln.id_col, (lambda ln: lambda r: lanes.version_sha(ln, r))(ln), lanes.row_stamp) for ln in lanes.LANES]
    for name, table, vtable, idcol, sha_of, stamp_of in kinds:
        versions, latest = {}, {}
        for r in con.execute(f"SELECT * FROM {vtable} ORDER BY {idcol}, version"):
            rid, v = r[idcol], r["version"]
            versions[(rid, v)] = r
            latest[rid] = max(latest.get(rid, 0), v)
            counts["note_versions" if name == "note" else "lane_versions"] += 1
            key = (name, rid, v)
            if key not in log["versions"]:
                altered.append(f"{rid} version {v} (not in the log)")
            elif log["versions"][key] != sha_of(r):
                altered.append(f"{rid} version {v}")
            elif log["stamps"].get(key) and log["stamps"][key] != stamp_of(r):
                altered.append(f"{rid} version {v} (who, when or why changed)")
        altered += [f"{rid} version {v} (gone)" for (n, rid, v) in log["versions"] if n == name and (rid, v) not in versions]
        common = [c[1] for c in con.execute(f"PRAGMA table_info({table})") if c[1] != idcol and
                  c[1] in {x[1] for x in con.execute(f"PRAGMA table_info({vtable})")}]
        current = set()
        for c in con.execute(f"SELECT * FROM {table}"):
            rid = c[idcol]
            current.add(rid)
            mine = versions.get((rid, c["version"]))
            if mine is None:
                altered.append(f"{rid} (no version of it is kept)")
            elif latest[rid] != c["version"] or any(c[k] != mine[k] for k in common):
                altered.append(f"{rid} (current row isn't its latest version)")
        ever = {rid for (n, rid, _) in log["versions"] if n == name} | {rid for (rid, _) in versions}
        altered += [f"{rid} (gone, though its history is kept)" for rid in sorted(ever - current)]
    statements = con.execute("SELECT * FROM statements").fetchall()
    for r in statements:
        sid = r["statement_id"]
        if sid not in log["statements"]:
            altered.append(f"{sid} (not in the log)")
        elif log["statements"][sid] != statement_sha(r["text"], r["given_by"]):
            altered.append(sid)
        elif log["statement_stamps"].get(sid) and log["statement_stamps"][sid] != statement_stamp(r):
            altered.append(f"{sid} (who, when or why changed)")
    altered += [f"{sid} (gone)" for sid in log["statements"] if sid not in {r["statement_id"] for r in statements}]
    for table, cols, made in (("note_links", "note_id, target_id", log["note_links"]), ("lane_links", "from_id, target_id", log["lane_links"])):
        have = {(a, b) for a, b in con.execute(f"SELECT {cols} FROM {table}")}
        altered += [f"link {a} → {b} (gone)" for a, b in sorted(made - have)]
        altered += [f"link {a} → {b} (not in the log)" for a, b in sorted(have - made)]
        counts["links"] = counts.get("links", 0) + len(have)
    # A thing taken off a front, or hung back on, is a row of its own, written only by Arepo with its fingerprint in the log.
    from .lanes import change_sha
    changes = con.execute("SELECT * FROM front_changes ORDER BY seq").fetchall()
    for r in changes:
        what = f"{r['item_id']} {r['change']} {r['front_id']} (change {r['seq']})"
        if r["seq"] not in log["front_changes"]:
            altered.append(f"{what} (not in the log)")
        elif log["front_changes"][r["seq"]] != change_sha(r):
            altered.append(what)
        elif not con.execute("SELECT 1 FROM note_links WHERE note_id = ? AND target_id = ? UNION ALL SELECT 1 FROM lane_links WHERE "
                             "(from_id = ? AND target_id = ?) OR (from_id = ? AND target_id = ?)",
                             (r["item_id"], r["front_id"], r["item_id"], r["front_id"], r["front_id"], r["item_id"])).fetchone():
            altered.append(f"{what} (it never hung there)")
    altered += [f"change {seq} to what hangs on a front (gone)" for seq in sorted(set(log["front_changes"]) - {r["seq"] for r in changes})]
    counts["front_changes"] = len(changes)
    # A thing taken out of view, or brought back, is a row of its own, written only by Arepo with its fingerprint in the log:
    # the rows and the log are compared both ways, so a row added, changed or removed behind Arepo's back shows here.
    from .hidden import change_sha as out_sha
    outs = con.execute("SELECT * FROM taken_out ORDER BY seq").fetchall()
    for r in outs:
        what = f"{r['item_id']} {r['change']} (change {r['seq']})"
        if r["seq"] not in log["taken_out"]:
            altered.append(f"{what} (not in the log)")
        elif log["taken_out"][r["seq"]] != out_sha(r):
            altered.append(what)
    altered += [f"change {seq} to what is out of view (gone)" for seq in sorted(set(log["taken_out"]) - {r["seq"] for r in outs})]
    counts["taken_out_changes"] = len(outs)
    counts["out_of_view"] = con.execute("SELECT count(*) FROM taken_out t WHERE t.change = 'out of view' AND t.seq = "
                                        "(SELECT max(seq) FROM taken_out WHERE item_id = t.item_id)").fetchone()[0]
    counts["erased"] = con.execute("SELECT count(*) FROM taken_out WHERE change = 'erased'").fetchone()[0]
    draft_files = con.execute("SELECT * FROM draft_files ORDER BY draft_id, file_no").fetchall()
    gone_or_changed = []
    for r in draft_files:
        key = (r["draft_id"], r["file_no"])
        if key not in log["files"]:
            altered.append(f"{r['draft_id']} file {r['file_no']} (not in the log)")
        elif log["files"][key] != lanes.file_sha(r):
            altered.append(f"{r['draft_id']} file {r['file_no']}")
        elif log["file_stamps"].get(key) and log["file_stamps"][key] != lanes.file_stamp(r):
            altered.append(f"{r['draft_id']} file {r['file_no']} (who, when or why changed)")
    altered += [f"{d} file {n} (gone)" for d, n in log["files"] if not any((r["draft_id"], r["file_no"]) == (d, n) for r in draft_files)]
    if files and draft_files:
        from .drafts import kept_file_sha, on_disk
        for r in draft_files:
            sha = kept_file_sha(con, r["file_path"])
            if sha != r["sha256"]:
                gone_or_changed.append(f"{r['draft_id']} file {r['file_no']} ({'missing' if sha is None else 'changed'} at {on_disk(con, r['file_path'])})")
    counts["statements"] = len(statements)
    erased = retired_ids(con)         # what Andy erased for good is gone on purpose: the take-out line says so (design B4.7)
    if erased:
        altered = [a for a in altered if not any(t in erased for t in re.findall(r"[A-Za-z0-9_.\-]+", a))]
    return altered, counts, draft_files, gone_or_changed


def _intake_problems(con: sqlite3.Connection):
    """(looks made at intake that don't match the log, how many there are): each look as logged, logged before its machine
    text, its banked words and its comparison as written."""
    from .intake import look_sha, text_sha
    looks, extracts, done, marks = {}, {}, {}, {}
    for seq, action, detail in con.execute("SELECT seq, action, detail_json FROM audit WHERE action IN "
                                           "('intake-look', 'intake-extract', 'intake-page-done', 'intake-mark') ORDER BY seq"):
        if placeholder_of(detail) is not None:        # blanked on Andy's word when its document was erased: the take-out line names it
            continue
        d = json.loads(detail)
        if action == "intake-mark":
            marks[(d.get("review_id"), d.get("which"))] = d.get("reading_sha256")
            continue
        {"intake-look": looks, "intake-extract": extracts, "intake-page-done": done}[action][d.get("review_id")] = (seq, d)
    bad, seen = [], set()
    rows = con.execute("SELECT * FROM page_reviews WHERE intake_doc IS NOT NULL ORDER BY review_id").fetchall()
    for r in rows:
        rid = r["review_id"]
        seen.add(rid)
        lk = looks.get(rid)
        if not lk:
            bad.append(f"{rid} (a look not in the log)")
            continue
        if lk[1].get("sha256") != look_sha(r):
            bad.append(f"{rid} (the look isn't as written)")
        ex = extracts.get(rid)
        if r["extract_methods"] or ex:
            if not ex or not r["extract_methods"]:
                bad.append(f"{rid} (its machine text and the log disagree)")
            else:
                b = con.execute("SELECT text FROM bank WHERE bank_id = ?", (ex[1].get("bank_id"),)).fetchone()
                if ex[0] < lk[0]:
                    bad.append(f"{rid} (machine text logged before the look)")
                if r["bank_id"] != ex[1].get("bank_id") or not b or text_sha(b[0]) != ex[1].get("text_sha256"):
                    bad.append(f"{rid} (its banked words aren't as read)")
        dn = done.get(rid)
        if (r["disagreement_note"] is not None) != bool(dn) or (dn and dn[1].get("disagreement_sha256") != text_sha(r["disagreement_note"])):
            bad.append(f"{rid} (its comparison of text and page isn't as written)")
        for which, col in (("primary", "mark_read_primary"), ("independent", "mark_read_independent")):
            reading = re.sub(r"^WITHDRAWN: ", "", r[col]) if r[col] else None
            if (reading is not None) != ((rid, which) in marks) or (reading is not None and marks[(rid, which)] != text_sha(reading)):
                bad.append(f"{rid} (its {which} reading of the mark isn't as read)")
    bad += [f"{rid} (gone)" for rid in looks if rid not in seen]
    return bad, len(rows)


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

    # 1. every reference a fact makes, of any kind, lands on something real: the thing itself is looked up, never a flag
    #    saying it was found once (the outside review's B2)
    bad_refs = con.execute(
        "SELECT f.fact_id, f.title, s.ref_text, s.ref_kind FROM fact_sources s JOIN facts f USING(fact_id) "
        "WHERE f.status != 'retired' AND (s.resolved = 0 OR NOT ("
        " (s.ref_kind IN ('bank_section','bank_pinpoint') AND EXISTS (SELECT 1 FROM bank b WHERE b.bank_id = s.target_id))"
        " OR (s.ref_kind = 'correspondence' AND EXISTS (SELECT 1 FROM correspondence c WHERE c.corr_id = s.target_id))"
        " OR (s.ref_kind = 'contradiction' AND EXISTS (SELECT 1 FROM contradictions d WHERE d.d_id = s.target_id))"
        " OR (s.ref_kind = 'page' AND EXISTS (SELECT 1 FROM pages p JOIN documents d ON d.doc_id = p.doc_id"
        "     WHERE p.stamp = s.target_id AND d.status = 'in record'))"
        " OR (s.ref_kind = 'statement' AND EXISTS (SELECT 1 FROM statements t WHERE t.statement_id = s.target_id))"
        " OR s.ref_kind = 'external')) ORDER BY f.fact_id").fetchall()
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

    # 1c. what the record says in its own words is what the log vouched for (the outside review's B1 and C1)
    from .prints import WORDS, problems as print_problems
    pp = print_problems(con)
    wrong = len(pp["changed"]) + len(pp["unvouched"]) + len(pp["gone"]) + len(pp["prints"])
    reported["prints"] = {k: len(v) for k, v in pp.items()}
    if wrong:
        blocking += wrong
        for key, words in (("changed", "changed since the log vouched for them"), ("unvouched", "aren't vouched for by the log (added outside Arepo)"),
                           ("gone", "are gone, though the log vouched for them")):
            if pp[key]:
                kinds = Counter(x.split(" ", 1)[0] for x in pp[key])
                say(f"  ✗ {len(pp[key])} " + ", ".join(f"{n} {WORDS[k]}" for k, n in kinds.items()) + f" {words}: "
                    + ", ".join(x.split(" ", 1)[1] for x in pp[key][:8]) + ("..." if len(pp[key]) > 8 else "") + ".")
        for line in pp["prints"][:5]:
            say(f"  ✗ The fingerprints themselves were changed: {line}.")
    else:
        say("  ✓ Every fact, banked text, document and old section is word for word what the log vouched for.")

    # 1d. every proposal is word for word as proposed (C5)
    from .proposals import payload_sha
    said = {}
    for obj, detail in con.execute("SELECT object_id, detail_json FROM audit WHERE action = 'propose' ORDER BY seq"):
        sha = json.loads(detail).get("sha256")
        if sha:
            said[obj] = sha
    reworded = [r[0] for r in con.execute("SELECT proposal_id, payload_json FROM proposals")
                if r[0] in said and said[r[0]] != payload_sha(r[1])]
    reported["proposals_reworded"] = len(reworded)
    if reworded:
        blocking += len(reworded)
        say(f"  ✗ {len(reworded)} proposals aren't word for word what was proposed: {', '.join(reworded[:8])}.")
    else:
        say("  ✓ Every proposal is word for word what was proposed.")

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
    n_corr = q("SELECT count(*) FROM correspondence WHERE from_proposal IS NULL")
    if c_bad:
        blocking += len(c_bad)
        say(f"  ✗ {len(c_bad)} correspondence rows point at banked entries that don't exist. First ones:")
        for cid, ref, missing in c_bad[:8]:
            say(f"      {cid} says {ref} (missing: {', '.join(missing)})")
    else:
        say(f"  ✓ Every correspondence row carried over that points at banked text lands on a real entry ({c_ok} of {n_corr}; the other {c_reg} are in the register only).")

    # 5b. clocks, letters and contradictions ticked in from proposals: each as written, resting on what the log says, and each
    #     of those still in the record.
    from .proposals import ticked_rows
    ticked_bad, ticked = ticked_rows(con)
    reported["ticked_in"] = ticked
    reported["ticked_in_altered"] = len(ticked_bad)
    n_ticked = sum(ticked.values())
    if ticked_bad:
        blocking += len(ticked_bad)
        say(f"  ✗ {len(ticked_bad)} clocks, letters or contradictions ticked in from proposals don't match what the log recorded, or rest on "
            f"something that isn't in the record: {', '.join(ticked_bad[:12])}{' …' if len(ticked_bad) > 12 else ''}.")
    else:
        say(f"  ✓ Every clock, letter and contradiction ticked in from a proposal ({n_ticked}) is as written and rests on things in the record.")

    # 5c. clocks, letters and contradictions changed by a tick: every version kept and as made, the row as its last ticked
    #     change left it, each change in the log from an accepted proposal, resting on things still in the record.
    from .proposals import changed_rows
    changed_bad, n_changes = changed_rows(con)
    reported["changes_ticked"] = n_changes
    reported["changes_altered"] = len(changed_bad)
    if changed_bad:
        blocking += len(changed_bad)
        say(f"  ✗ {len(changed_bad)} changed clocks, letters or contradictions don't match their kept versions or the log: "
            f"{', '.join(changed_bad[:12])}{' …' if len(changed_bad) > 12 else ''}.")
    elif n_changes:
        say(f"  ✓ Every change ticked to a clock, letter or contradiction ({n_changes}) is kept, as made, with every earlier version.")

    # 6. banked letters nobody lists in the register (the case names the banked section that holds its letters)
    row = con.execute("SELECT settings_json FROM cases LIMIT 1").fetchone()
    settings = json.loads((row[0] if row else None) or "{}")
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
        elsewhere = {}
        if missing_f:            # where a missing file is now, by its fingerprint under Inbox/ and Filed/: reported, never recorded
            from .filing import _sizes, find_elsewhere
            sizes, want_of = _sizes(con), {r[0]: r[1] for r in con.execute("SELECT doc_id, coalesce(held_sha256, sha256) FROM documents")}
            found = find_elsewhere(con, {want_of[r["doc_id"]]: sizes.get(r["doc_id"]) for r in missing_f if want_of.get(r["doc_id"])})
            elsewhere = {r["doc_id"]: found.get(want_of.get(r["doc_id"])) for r in missing_f if found.get(want_of.get(r["doc_id"]))}
        reported["missing_found_elsewhere"] = len(elsewhere)
        if file_problems:
            blocking += file_problems
            say(f"  ✗ {len(missing_f)} files the record holds are missing and {len(changed_f)} have changed since they were taken in. First ones:")
            for r in (missing_f + changed_f)[:8]:
                say(f"      {r['doc_id']} {r['file_name']}: {'missing' if r in missing_f else 'changed'} at {r['held_at']}"
                    + (f"; the same file (by fingerprint) is at {', '.join(elsewhere[r['doc_id']][:3])}. Nothing was changed: "
                       "put it back where the record says" if r["doc_id"] in elsewhere else ""))
        else:
            say(f"  ✓ All {len(held)} files the record holds are where it says, and unchanged.")
        from .filing import pending_plan
        plan = pending_plan(con)
        old_plan = bool(plan) and plan["age_seconds"] > 600       # a filing running now has a plan for as long as its moves take
        reported["filing_interrupted"] = 1 if old_plan else 0
        reported["filing_in_progress"] = 1 if plan and not old_plan else 0
        if old_plan:
            blocking += 1
            what = (f"for {plan['doc_id']} ({len(plan['moves'])} {'file' if len(plan['moves']) == 1 else 'files'} were to move)"
                    if "doc_id" in plan else f"whose plan can't be read ({plan['unreadable']})")
            say(f"  ✗ A filing was interrupted {what}: some files may be at their new places while the record still says the old ones. "
                "Nothing was changed. The next file_away puts the files back first, then files what it is asked to.")
        elif plan:
            say("  • A filing is in progress (its plan is less than 10 minutes old): check again shortly.")
    else:
        say("  • Files on disk weren't checked this time.")
    reported["file_problems"] = file_problems

    # 8b. the pictures intake's looks were made from, and the originals arrivals were made from, are where the record says
    #     and unchanged (the outside review's B17 and B19)
    if files:
        import os
        from .drafts import case_folder
        from .intake import _on_disk
        pics = con.execute("SELECT render_id, file_path, sha256 FROM renders ORDER BY render_id").fetchall()
        bad_pics = [f"{r['render_id']} ({'missing' if s is None else 'changed'} at {r['file_path']})"
                    for r in pics for s in [held_file_sha(_on_disk(con, r["file_path"]))] if s != r["sha256"]]
        from .filing import moves
        root, made, now_at = case_folder(con), [], moves(con)       # a file filed away is checked where the log put it
        from .erase import audit_details
        for _a, _o, d in audit_details(con, ("arrive",)):
            if not d.get("in_tray") and not d.get("made"):      # a copy of something already in the record put nothing in the tray: its file
                continue                                        # may be moved or removed by the owner without the check going red (R116)
            made += [(now_at.get((rel, sha), rel), sha) for rel, sha in [(d.get("original"), d.get("sha256"))]
                     + [(m.get("file"), m.get("sha256")) for m in d.get("made") or []]
                     + [(k.get("at"), k.get("sha256")) for k in d.get("kept_beside") or []] if rel and sha]
        bad_orig = [f"{rel} ({'missing' if s is None else 'changed'})" for rel, sha in made
                    for s in [held_file_sha(os.path.join(root, *rel.split("/")))] if s != sha]
        # every file the file-away entries put somewhere (the document and each companion: a recording's transcript text, an
        # attachment kept beside an email) is at its newest place with its fingerprint; the ones checked above, and the held
        # documents section 7 checks, aren't counted twice (the outside review of 17 November 2026, finding 5)
        seen = {(os.path.join(root, *rel.split("/")), sha) for rel, sha in made}
        seen |= {(r["held_at"], r["held_sha256"]) for r in held if r["held_sha256"]}
        filed_with, filed_places = [], set()
        for (start, sha), place in moves(con).items():
            full = os.path.join(root, *place.split("/"))
            if (place, sha) not in filed_places and (full, sha) not in seen:
                filed_places.add((place, sha))
                filed_with.append((place, sha))
        bad_filed = [f"{place} ({'missing' if s is None else 'changed'})" for place, sha in filed_with
                     for s in [held_file_sha(os.path.join(root, *place.split("/")))] if s != sha]
        reported["filed_companions_missing_or_changed"] = len(bad_filed)
        reported["kept_pictures_and_originals_problems"] = len(bad_pics) + len(bad_orig)
        if bad_filed:
            blocking += len(bad_filed)
            say(f"  ✗ {len(bad_filed)} of the {len(filed_with)} other files filing away put in Filed/ (a recording's transcript text, an attachment kept "
                "beside an email) are missing or changed: " + ", ".join(bad_filed[:6]) + ".")
        if bad_pics or bad_orig:
            blocking += len(bad_pics) + len(bad_orig)
            if bad_pics:
                say(f"  ✗ {len(bad_pics)} of the {len(pics)} page pictures looks were made from are missing or changed: " + ", ".join(bad_pics[:6]) + ".")
            if bad_orig:
                say(f"  ✗ {len(bad_orig)} of the {len(made)} originals and copies arrivals were made from are missing or changed: "
                    + ", ".join(bad_orig[:6]) + ".")
        else:
            say(f"  ✓ All {len(pics)} page pictures looks were made from, and all {len(made)} originals and copies arrivals were made from, "
                "are where the record says, and unchanged.")
        if filed_with and not bad_filed:
            say(f"  ✓ All {len(filed_with)} other files filing away put in Filed/ are where the log put them, and unchanged.")

    # 9. every intake finished: its files took their place
    stuck = [k[len("intake:"):] for k, v in con.execute("SELECT key, value FROM meta WHERE key LIKE 'intake:%'") if not json.loads(v).get("finished")]
    reported["intakes_not_finished"] = len(stuck)
    if stuck:
        blocking += len(stuck)
        say(f"  ✗ {len(stuck)} intakes were recorded but their files weren't moved into place: {', '.join(stuck)}. "
            "Run 'arepo finish-intake --batch NAME' for each. Nothing is lost.")
    else:
        say("  ✓ Every intake finished: its files are where the record says.")

    # 9b. eyes first: no look anywhere in the record has machine text without its eyes-on note (the ORDER CHECK); every look
    #     intake made is as the log recorded it, logged before its machine text, with its banked words as read.
    order = q("SELECT count(*) FROM page_reviews WHERE (CAST(coalesce(text_bytes_layout, '0') AS INTEGER) > 0 OR "
              "CAST(coalesce(text_bytes_tess, '0') AS INTEGER) > 0) AND trim(coalesce(eyes_on_note, '')) = ''")
    intake_bad, n_intake_looks = _intake_problems(con)
    reported["order_check"] = order
    reported["intake_looks_altered"] = len(intake_bad)
    if order or intake_bad:
        blocking += order + len(intake_bad)
        if order:
            say(f"  ✗ ORDER CHECK: {order} looks at pages have machine text but no eyes-on note: their words were read before the page was looked at.")
        if intake_bad:
            say(f"  ✗ {len(intake_bad)} looks made at intake don't match the log: {', '.join(intake_bad[:10])}. The database has been changed outside Arepo.")
    else:
        say(f"  ✓ Every page was looked at before its words were read (ORDER CHECK 0), and all {n_intake_looks} looks made at intake are as "
            "logged, each looked at before its machine text, its banked words as read.")

    # 10. everything kept beside the record is exactly as written and nothing is missing: every settled statement, and every
    #     version of every working note, front, evidence-wanted item and draft, with who wrote it, when and why; each one's
    #     current row is its latest version; every link the log says was made is there, and no other; every thing taken off a
    #     front or hung back on, as Arepo wrote it; every recorded draft file's details; and (when files are checked) the files
    #     themselves, still where they were and unchanged.
    altered, kept, draft_files, gone_or_changed = _kept_beside_the_record(con, files)
    reported["workbench_or_statements_altered"] = len(altered)
    if altered:
        blocking += len(altered)
        say(f"  ✗ {len(altered)} {'thing' if len(altered) == 1 else 'things'} kept beside the record "
            f"{'doesn' if len(altered) == 1 else 'don'}'t match what the log recorded when written (statements; "
            f"versions of notes, fronts, evidence items and drafts, with who wrote them, when and why; links; things taken off a "
            f"front; draft files): "
            f"{', '.join(altered[:20])}{' …' if len(altered) > 20 else ''}. The database has been changed outside Arepo.")
    else:
        say(f"  ✓ Every settled statement ({kept['statements']}), every version of every working note ({kept['note_versions']}), and every "
            f"version of every front, evidence-wanted item and draft ({kept['lane_versions']}) is exactly as written, with who wrote it, "
            f"when and why; each one's current row is its latest version; and all {kept['links']} links are as the log made them"
            + (f", as are the {kept['front_changes']} changes to what hangs on a front (taken off, or hung back on)" if kept["front_changes"] else "")
            + ".")
    reported["things_out_of_view"] = kept["out_of_view"]
    if kept["out_of_view"]:
        n = kept["out_of_view"]
        say(f"  ✓ {n} {'thing' if n == 1 else 'things'} out of view on Andy's word, each kept whole, with {kept['taken_out_changes']} "
            f"{'change' if kept['taken_out_changes'] == 1 else 'changes'} (taking out and bringing back) as the log made them.")
    reported["things_erased"] = kept["erased"]
    from . import erase as _erase
    erase_bad = _erase.problems(con, files)
    reported["erase_problems"] = len(erase_bad)
    if erase_bad:
        blocking += len(erase_bad)
        say(f"  ✗ Erasing for good: {'; '.join(erase_bad[:6])}.")
    elif kept["erased"]:
        n = kept["erased"]
        say(f"  ✓ {n} {'thing' if n == 1 else 'things'} erased for good on Andy's word: each has its take-out row and its line in the log, nothing "
            "of it is left in any table or in search, and the log's blanked lines are proved by their place in the chain.")
    reported["draft_files_missing_or_changed"] = len(gone_or_changed)
    if files and draft_files:
        if gone_or_changed:
            blocking += len(gone_or_changed)
            say(f"  ✗ {len(gone_or_changed)} recorded draft files are missing or have changed: {'; '.join(gone_or_changed[:6])}. "
                "A new version is a new file: put the recorded one back (from a backup), and save the new one under a new name and "
                "record it with 'arepo draft-file'.")
        else:
            say(f"  ✓ All {len(draft_files)} recorded draft files are where they were, and unchanged.")
    from . import tables      # docket, discovery, authorities and costs each say what is wrong with their own rows (empty until their parts land)
    for line in tables.problems(con):
        blocking += 1
        say(f"  ✗ {line}")
    from .emailcheck import check_email_headers      # R119: the delivery details recorded for emails (rules C1 to C6 block; C7 is counts)
    mail = check_email_headers(con, files=files)
    reported["email_headers"] = mail["counts"]
    blocking += mail["counts"]["problems"]
    for line in mail["problems"]:
        say(f"  ✗ Email headers: {line}")
    n_st = kept["statements"]

    say("")
    say("Things to know (they don't turn the strip red):")
    k = mail["counts"]
    if k["with_lines"] or k["without_lines"]:      # one bullet for all of it: counts and document numbers only, never a header's words
        say(f"  • Email headers: {k['with_lines']} of {k['with_lines'] + k['without_lines']} emails have their delivery details recorded. "
            + " ".join(mail["notes"]))
    table_counts = tables.counts(con)
    if table_counts:
        reported["tables"] = table_counts
        for name, c in table_counts.items():          # each table's counts in plain words: counts only, never an amount
            say("  • " + tables.plain_counts(name, c))
    if tables.authorities_line(con):
        say("  • " + tables.authorities_line(con))
    reported["table_rows"] = tables.row_counts(con)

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
    by_kind = Counter(r[0] for r in con.execute("SELECT kind FROM proposals WHERE status = 'pending'"))
    reported["proposals_waiting"] = dict(by_kind)
    say(f"  • {pending} proposals are waiting for a tick" + (" (" + ", ".join(f"{v} {k}{'s' if v != 1 else ''}" for k, v in sorted(by_kind.items())) + ")" if pending else "") + ".")
    if n_ticked:
        say("  • Ticked in from proposals: " + ", ".join(f"{v} {k}{'s' if v != 1 else ''}" for k, v in ticked.items() if v) + ".")
    received = q("SELECT count(*) FROM documents WHERE status = 'received'")
    reported["documents_received_not_looked_at"] = received
    if received:
        say(f"  • {received} documents have arrived and are unread until intake reads them ('arepo tray' lists them).")
    going = con.execute("SELECT i.doc_id, i.pages, (SELECT count(DISTINCT r.page_id) FROM page_reviews r WHERE r.intake_doc = i.doc_id "
                        "AND r.disagreement_note IS NOT NULL) AS done FROM intakes i WHERE i.status = 'open'").fetchall()
    reported["intakes_in_progress"] = len(going)
    if going:
        say(f"  • {len(going)} intakes are in progress: " + "; ".join(f"{r['doc_id']} {r['done']} of {r['pages']} pages done" for r in going[:6]) + ".")
    unresolved = q("SELECT count(*) FROM page_reviews r WHERE r.intake_doc IS NOT NULL AND r.contested_flag = 'yes' AND "
                   "coalesce(r.mark_status, '') NOT LIKE 'resolved%' AND r.review_id = (SELECT max(x.review_id) FROM page_reviews x "
                   "WHERE x.page_id = r.page_id AND x.intake_doc IS NOT NULL)")
    reported["marks_unresolved"] = unresolved
    if unresolved:
        say(f"  • MARK CHECK: {unresolved} contested marks on pages being taken in aren't resolved yet.")
    from .handovers import HANDOVER_SQL
    n_hand = q(f"SELECT count(*) FROM open_items WHERE status = 'open' AND {HANDOVER_SQL}")          # R143: they wait for a lane, not a person
    n_items = q("SELECT count(*) FROM open_items WHERE status = 'open'") - n_hand
    reported["open_items"] = n_items
    reported["handovers_open"] = n_hand
    say(f"  • {n_items} open items need a person ('arepo items' lists them).")
    if n_hand:
        say(f"  • {n_hand} hand-overs are waiting for a lane (the other lanes see them when their chats start; list_handovers lists them).")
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
               + tables.summary_bit(con)
               + (f" · files checked {len(held)}" if files else " · files not checked")
               + (f" · taken out: {kept['out_of_view']} out of view, {kept['erased']} erased" if kept["erased"] else ""))
    last = con.execute("SELECT seq, at, hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
    if last:
        reported["log_fingerprint"] = {"entry": last[0], "at": last[1], "hash": last[2]}
        say("")
        say(f"The log's latest fingerprint: {last[2]} (entry {last[0]}, {last[1]}). Keep a copy of this line somewhere else: "
            "if anyone ever rebuilt the log to hide a change, it would no longer match.")
    say("")
    say(summary)
    summ = {"facts": n_facts, "pages": n_pages, "documents": n_docs, "bank": n_bank, "page_reviews": n_rev,
            "blocking": blocking, "correspondence_resolved": c_ok, "correspondence_register_only": c_reg, **reported}
    return "\n".join(lines), blocking, summ
