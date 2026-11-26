"""The command line. Every message is plain English; errors say what happened and what to do next."""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import __version__
from .db import ArepoError, audit, connect, now



class _Parser(argparse.ArgumentParser):
    """No shortened options: '--d' never stands for '--db', so the guard reads exactly what arepo opens (the outside review's
    B12). Every subcommand's parser is one of these too."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

def _print_json(obj):
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def cmd_import(a):
    from .importers.legacy_spine import import_legacy_spine
    settings = {"correspondence_section": a.corr_section} if a.corr_section else {}
    rep = import_legacy_spine(a.db, a.src, tag=a.tag, case_id=a.case, title=a.title, stamp_prefix=a.prefix,
                              zones=a.zones.split(",") if a.zones else [], actor=a.actor, settings=settings)
    print(f"Imported build {rep['build']} into {a.db}.")
    print(f"  {rep['facts']} facts, {rep['correspondence']} letters and messages, {rep['contradictions']} contradictions, {rep['clocks']} clocks.")
    print(f"  {rep['documents']} documents, {rep['pages']} pages, {rep['page_reviews']} looks at pages.")
    print(f"  {rep['bank_sections']} banked sections, {rep['bank_blocks']} blocks inside them, {rep['bank_pinpoints']} pinpoints.")
    print(f"  {rep['legacy_sections']} parts of the old timeline kept word for word; {rep['search_entries']} entries in search.")
    for n in rep["notes"]:
        print(f"  Note: {n}")
    print("Every imported fact is marked 'imported' until you re-tick it. Run 'arepo check' next.")
    return 0


def cmd_import_ocr(a):
    from .importers.ocr_bank import import_ocr_bank
    rep = import_ocr_bank(a.db, a.bank, actor=a.actor)
    print(f"Loaded {rep['bank']}: {rep['ocr_pages']} machine-read pages from {rep['files']} files.")
    print(f"  {rep['page_looks_joined']} page-looks from the old ledger now point at their OCR text ({rep['pages_joined']} pages).")
    for bank, n in rep["page_looks_waiting_for_other_banks"].items():
        print(f"  {n} page-looks name another OCR bank, {bank}, which isn't loaded.")
    if rep["page_looks_not_found_in_bank"]:
        print(f"  {rep['page_looks_not_found_in_bank']} page-looks name this bank but their page isn't in it. First: {rep['not_found_examples'][:3]}")
    if rep["files_short_of_declared_pages"]:
        print(f"  Files with fewer pages than their heading says: {', '.join(rep['files_short_of_declared_pages'])}")
    if rep["ocr_files_no_page_look_points_at"]:
        print(f"  {len(rep['ocr_files_no_page_look_points_at'])} files in the bank aren't pointed at by any page-look (still searchable).")
    print("This text is machine-read: a finding aid for search, not the evidence. Run 'arepo check' next.")
    return 0


def cmd_receive(a):
    from .receive import receive
    rep = receive(a.db, a.src, a.case_folder, batch=a.batch, keep_in=a.keep_in, leave=a.leave or [], who=a.who, dry_run=a.dry_run)
    print(("Dry run (nothing copied or recorded): " if a.dry_run else "") + f"{rep['files_seen']} files seen in '{rep['batch']}'.")
    for k, v in sorted(rep["outcomes"].items(), key=lambda kv: -kv[1]):
        print(f"  {v:>5}  {k}")
    print(f"  {rep['copied']} copied into {rep['kept_in']} ({rep['bytes_copied'] / 1e6:.1f} MB).")
    print(f"  Of the record's {rep['record_documents']} documents: {rep['record_documents_in_case_folder']} are in the case folder, "
          f"{rep['record_documents_found_in_delivery']} more were in this delivery, {rep['record_documents_found_nowhere']} are in neither.")
    if not a.dry_run:
        print(f"  Manifest: {rep['manifest']}")
        if rep.get("open_items_raised"):
            print(f"  Open items raised: {', '.join(rep['open_items_raised'])}")
    return 0


def cmd_items(a):
    from .record import open_items
    con = connect(a.db)
    rows = open_items(con, a.status)
    if not rows:
        print(f"No {a.status if a.status != 'all' else ''} open items.".replace("  ", " "))
        return 0
    for r in rows:
        print(f"{r['item_id']}  [{r['status']}{', ' + r['area'] if r['area'] else ''}]  raised {r['raised_at'][:10]} by {r['raised_by']}")
        print(f"    {r['text']}")
        if r["note"]:
            print(f"    note: {r['note']}")
    return 0


def cmd_journal(a):
    """R170: read the case journal. It only reads."""
    from . import journal
    con = connect(a.db)
    if a.keys:
        _print_json(journal.keys(con))               # for the journal job: which turns have an entry, and up to which message
        return 0
    if a.start_page:
        print(journal.start_page(con)["page"])
        return 0
    if a.names:
        ids = journal.naming(con, {a.names})
        print(f"Journal entries that name {a.names}: {' '.join(ids)}" if ids else f"No journal entry names {a.names}.")
        return 0
    got = journal.entries(con, since=a.since, until=a.until, chat=a.chat, contains=a.contains)
    if a.json:
        _print_json(got)
    else:
        print(journal.render_journal(con, got), end="")
    return 0


def cmd_journal_add(a):
    """R170: write journal entries from a file the journal job made. All or none; the same turn again replaces its entry."""
    import json as _json

    from . import journal
    try:
        with open(a.file, encoding="utf-8") as f:
            entries = _json.load(f)
    except (OSError, ValueError) as e:
        raise ArepoError(f"{a.file} can't be read as a list of journal entries ({type(e).__name__}). Nothing was written.") from None
    con = connect(a.db)
    out = journal.add_entries(con, entries, who=a.who)
    con.commit()
    _print_json(out)
    return 0


def cmd_item_add(a):
    from .record import raise_item
    con = connect(a.db)
    iid = raise_item(con, a.text, who=a.who, area=a.area)
    con.commit()
    print(f"Raised {iid}.")
    return 0


def cmd_item_close(a):
    from .record import close_item
    con = connect(a.db)
    msg = close_item(con, a.item_id, who=a.who, note=a.note)
    con.commit()
    print(msg)
    return 0


def cmd_migrate(a):
    from .db import migrate
    print(migrate(a.db, who=a.who))
    return 0


def cmd_backup(a):
    from .db import backup
    print(backup(a.db, a.to))
    return 0


def cmd_verify_backup(a):
    from .db import verify_backup
    bad = 0
    for b in a.backups:
        r = verify_backup(a.db, b)
        name = os.path.basename(b)
        if r["problems"]:
            bad += 1
            print(f"PROBLEM  {name}: " + "; ".join(r["problems"]) + ".")
        else:
            last = r.get("last_entry") or {}
            print(f"OK       {name}: whole; the record check finds nothing to fix; its log ({r.get('log_entries', 0)} entries, "
                  f"the last {str(last.get('hash', ''))[:16]}…) is the live record's own beginning.")
        for n in r["notes"]:
            print(f"         note: {n}.")
    return 2 if bad else 0


def cmd_carry_signoffs(a):
    from .confirm import carry_signoffs
    r = carry_signoffs(a.db, a.old, person=a.person, apply=not a.dry_run)
    print(("Dry run, nothing changed. " if a.dry_run else "") + f"{r['signed_in_old']} sign-offs by {a.person} in the old database; "
          f"{len(r['carried'])} carried over (the same file, by fingerprint); {len(r['left_for_the_person'])} left for {a.person}.")
    for c in r["carried"]:
        print(f"  carried  {c['old_doc']} -> {', '.join(c['new_docs'])}  {c['file_name']}")
    for c in r["left_for_the_person"]:
        print(f"  left     {c['old_doc']}  {c['file_name']}  (no waiting document here holds that exact file)")
    return 0


def cmd_confirm(a):
    from .record import confirm_held, to_confirm
    if a.by_content:
        from .confirm import confirm_by_content
        results = confirm_by_content(a.db, who=a.who, apply=not a.dry_run)
        ok = [r for r in results if r["matches"]]
        print(("Dry run, nothing changed. " if a.dry_run else "") + f"{len(ok)} of {len(results)} documents match the record's own text"
              + ("." if a.dry_run else " and are now confirmed by content."))
        for r in results:
            print(f"  {'match ' if r['matches'] else 'CHECK '} {r['doc_id']}  {r['file_name'][:60]}  ({r['reason']})")
        left = len(results) - len(ok)
        if left:
            print(f"{left} left for you to look at: 'arepo confirm --list' shows them, 'arepo confirm DOC0001 --who NAME' signs one off.")
        return 0
    con = connect(a.db)
    todo = to_confirm(con)
    if a.list or not (a.doc_ids or a.all):
        if not todo:
            print("Nothing to confirm: every held file was matched by fingerprint, copied in, or already confirmed.")
            return 0
        print(f"{len(todo)} documents were located by name only. Check each file, then confirm it:")
        for r in todo:
            print(f"  {r['doc_id']}  {r['file_name']}")
            print(f"        held at {r['held_at']}")
        return 0
    ids = [r["doc_id"] for r in todo] if a.all else a.doc_ids
    print(confirm_held(con, ids, who=a.who, note=a.note))
    con.commit()
    return 0


def cmd_finish_intake(a):
    from .receive import finish_intake
    print(finish_intake(a.db, a.batch, who=a.who))
    return 0


def cmd_check(a):
    from .check import run_check
    con = connect(a.db)
    text, blocking, summ = run_check(con, files=not a.no_files)
    if a.json:
        _print_json(summ)
    else:
        print(text)
    return 1 if blocking else 0


def cmd_search(a):
    from .search import search
    con = connect(a.db)
    state = {}
    hits = search(con, a.query, kinds=a.kind or None, limit=a.limit, state=state)
    if state.get("note"):
        print(state["note"])
    if not hits:
        print("Nothing found. Try fewer or different words.")
        return 0
    for h in hits:
        print(f"[{h['kind']}] {h['id']} — {h['title'][:90]}")
        print(f"    {h['snippet']}")
    print(f"({len(hits)} results. A result is a pointer, not a read: open it to read it.)")
    return 0


def cmd_open(a):
    from .record import open_any
    con = connect(a.db)
    obj = open_any(con, a.id, history=a.history)
    _print_json(obj)
    return 0


def cmd_proposals(a):
    con = connect(a.db)
    from .clocks import shown_label
    from .hidden import not_hidden
    rows = con.execute("SELECT * FROM proposals WHERE status = ? AND (? IS NULL OR kind = ?) AND " + not_hidden("proposal_id") + " ORDER BY proposed_at",
                       (a.status, a.kind, a.kind)).fetchall()
    if not rows:
        print(f"No {a.status} proposals" + (f" for a {a.kind}." if a.kind else "."))
        return 0
    for r in rows:
        p = json.loads(r["payload_json"])
        print(f"{r['proposal_id']}  [{r['kind']}]  {r['proposed_at']}  by {r['proposed_by']}")
        if r["kind"] == "clock":
            print(f"    due {p.get('due_date')}{' ' + p['due_time'] if p.get('due_time') else ''} — {shown_label(con, p.get('label', ''))}"
                  + (f" (counted: {p['rule']})" if p.get("rule") else ""))
        elif r["kind"] == "letter":
            print(f"    {p.get('date')} {p.get('channel')}, {p.get('parties')}: {p.get('content')} [{p.get('status')}]")
        elif r["kind"] == "contradiction":
            print(f"    {p.get('title')}")
            print(f"    sides: {p.get('evidence')}")
        else:
            print(f"    {p.get('date_text', '')} — {p.get('title', '')}")
        if p.get("sources"):
            print(f"    rests on: {', '.join(p['sources'])}")
    print("(Nothing here is in the record until you tick it: 'arepo accept PR-… --who NAME', or 'arepo reject PR-… --who NAME --note why'.)")
    return 0


def cmd_decide(a, accept: bool):
    """Tick (or reject) one proposal, or several in one go: all of them or none. If one can't be decided, nothing is,
    and it says which and why."""
    from .record import decide_proposal
    con = connect(a.db)
    ids = list(dict.fromkeys(a.proposal_id))
    results = []
    try:
        for pid in ids:
            try:
                results.append(decide_proposal(con, pid, accept=accept, who=a.who, note=a.note))
            except ArepoError as e:
                if con.in_transaction:
                    con.rollback()
                done = f" Nothing was ticked: the {len(results)} before it are undone too." if results else ""
                raise ArepoError(f"{pid}: {e}{done}") from None
        con.commit()
    finally:
        con.close()
    print("\n".join(results))
    if len(ids) > 1:
        print(f"{'Accepted' if accept else 'Rejected'} {len(ids)} proposals in one tick, signed by {a.who}.")
    return 0


def cmd_waiting(a):
    from .waiting import render, waiting_on_you
    con = connect(a.db)
    print(render(con, waiting_on_you(con), "Waiting on you", "now (not saved: 'arepo report \"waiting on you\"' writes it to a file to answer against)"))
    return 0


def cmd_report(a):
    from .reports import write_report
    con = connect(a.db)
    res = write_report(con, a.what, who=a.who)
    print(res["message"])
    return 0


def cmd_answer(a):
    from .reports import answer
    con = connect(a.db)
    res = answer(con, a.list, yes=a.yes or "", no=a.no or "", who=a.who, note=a.note or "", ticked=True)
    print("\n".join(res["lines"]))
    print(res["message"])
    return 0


def cmd_plug(a):
    from .plug import serve
    serve(a.db, transport=a.transport, host=a.host, port=a.port, court_case_id=a.court_case_id)
    return 0


# ------------------------------------------------------------------------------------------------- the workbench
def _text(value, path):
    if path:
        with open(path, encoding="utf-8") as f:
            return f.read()
    return value


def cmd_notes(a):
    from .notes import list_notes
    con = connect(a.db)
    res = list_notes(con, a.kind, a.status, a.limit, 0, a.front)
    if not res["notes"]:
        print("No working notes like that.")
        return 0
    for n in res["notes"]:
        label = f"  (old record: {n['label']})" if n.get("label") else ""
        print(f"{n['note_id']:>6}  [{n['kind']}, {n['status']}]  {n['title'][:90]}{label}")
    print(f"({len(res['notes'])} of {res['total']} {'live (open or working)' if res['status_shown'] == 'live' else res['status_shown']}, most recently changed first. "
          "Working notes are thinking, not part of the record. 'arepo open N12' reads one; --status live shows only the open "
          "and working ones.)")
    return 0


def cmd_note_add(a):
    from .notes import add_note
    con = connect(a.db)
    nid = add_note(con, kind=a.kind, title=a.title, body=_text(a.body, a.body_file), who=a.who, came_from=a.came_from,
                   jogged_by=a.jogged_by, links=a.link or [], next_move=a.next_move)
    print(f"Filed {nid} ({a.kind}) on the workbench.")
    return 0


def cmd_note_edit(a):
    from .notes import update_note
    con = connect(a.db)
    res = update_note(con, a.note_id, who=a.who, why=a.why, title=a.title, body=_text(a.body, a.body_file), status=a.status,
                      kind=a.kind, came_from=a.came_from, jogged_by=a.jogged_by, next_move=a.next_move, add_links=a.link or [],
                      ticked=True)
    print(res["message"])
    return 0


def cmd_notes_from_legacy(a):
    from .notes import notes_from_legacy
    con = connect(a.db)
    rep = notes_from_legacy(con, who=a.who, sections=a.section or None, dry_run=a.dry_run)
    print(("Dry run, nothing changed. " if a.dry_run else "") + f"{rep['notes']} working notes from {len(rep['sections'])} sections of the old timeline (BUILD{rep['build']}):")
    for s in rep["sections"].values():
        print(f"  {s['notes']:>4} {s['kind']} notes from {s['heading'][:80]}")
    if not a.dry_run:
        print("The sections themselves are kept word for word, out of search so nothing shows twice. Run 'arepo check' next.")
    return 0


def cmd_settle(a):
    from .notes import settle
    con = connect(a.db)
    sid = settle(con, a.note_id, who=a.who, given_by=a.given_by, text=_text(a.text, a.text_file), replaces=a.replaces, note=a.note)
    con.commit()
    print(f"Settled {sid} from {a.note_id}: {a.given_by or a.who}'s own account, in these words, as of today. It's in the record now and "
          "is kept as written; a correction is a new statement that replaces it.")
    return 0


def cmd_note_merge(a):
    from .notes import merge_notes
    con = connect(a.db)
    print(merge_notes(con, a.spare, a.into, who=a.who, why=a.why, ticked=True)["message"])
    return 0


def cmd_move_in(a):
    from .movein import move_in, render
    con = connect(a.db)
    print(render(move_in(con, who=a.who, dry_run=a.dry_run)))
    return 0


def cmd_review(a):
    from .review import render, review
    con = connect(a.db)
    r = review(con, stalled_days=a.stalled_days, limit=a.limit, include_memories=a.memories)
    if a.json:
        _print_json(r)
    else:
        print(render(r))
    return 0


def cmd_fronts(a):
    from .fronts import list_fronts
    con = connect(a.db)
    res = list_fronts(con)
    if not res["top_of_lane"] and not res["fronts"]:
        print("No fronts yet. 'arepo move-in' brings the old strategy by front across; 'arepo front-add' opens one.")
        return 0
    if res["top_of_lane"]:
        print("At the top of the lane (applies to every front):")
        for t in res["top_of_lane"]:
            print(f"  {t['front_id']:>5}  {t['title'][:100]}")
    for f in res["fronts"]:
        print(f"{f['front_id']:>5}  {f['title']} [{f['state']}]  {f['live_notes']} live notes, {f['live_next_steps']} live next steps, "
              f"{f['evidence_still_wanted']} evidence still wanted, {f['drafts']} drafts")
    print("(Strategy on the workbench, not part of the record. 'arepo open FR2' reads a front and everything on it.)")
    return 0


def cmd_front_add(a):
    from .fronts import add_front
    con = connect(a.db)
    fid = add_front(con, title=a.title, position=_text(a.position, a.position_file), who=a.who, aim=a.aim, win_if=a.win_if,
                    lose_if=a.lose_if, state=a.state, kind="top of lane" if a.top else "front", links=a.link or [])
    print(f"Opened {fid}" + (" at the top of the lane." if a.top else "."))
    return 0


def cmd_front_edit(a):
    from .fronts import update_front
    con = connect(a.db)
    res = update_front(con, a.front_id, who=a.who, why=a.why, title=a.title, position=_text(a.position, a.position_file), aim=a.aim,
                       win_if=a.win_if, lose_if=a.lose_if, state=a.state, add_links=a.link or [], ticked=True)
    print(res["message"])
    return 0


def cmd_hang(a):
    from .fronts import hang_on_front
    con = connect(a.db)
    print(hang_on_front(con, a.front_id, a.ids, who=a.who)["message"])
    return 0


def cmd_take_off(a):
    from .fronts import take_off_front
    con = connect(a.db)
    print(take_off_front(con, a.front_id, a.ids, who=a.who, why=a.why, ticked=True)["message"])
    return 0


def cmd_evidence(a):
    from .evidence import list_evidence
    con = connect(a.db)
    res = list_evidence(con, a.state)
    for e in res["items"]:
        fronts = f"  on {', '.join(e['on_fronts'])}" if e["on_fronts"] else ""
        label = f"  (old record: {e['label']})" if e.get("label") else ""
        print(f"{e['item_id']:>7}  [{e['state']}]  {e['title'][:90]}{fronts}{label}")
    counts = ", ".join(f"{v} {k}" for k, v in sorted(res["counts"].items()))
    print(f"({counts + '. ' if counts else 'Nothing on the evidence-wanted list yet. '}Evidence still to come in; not evidence itself. "
          "'arepo open L22' reads one; --state live shows only what's still to come in.)")
    return 0


def cmd_evidence_add(a):
    from .evidence import add_evidence
    con = connect(a.db)
    iid = add_evidence(con, title=a.title, who=a.who, body=a.body, state=a.state, coming_from=a.coming_from, settled_by=a.settled_by,
                       links=a.link or [])
    print(f"Added {iid} to evidence wanted.")
    return 0


def cmd_evidence_edit(a):
    from .evidence import update_evidence
    con = connect(a.db)
    print(update_evidence(con, a.item_id, who=a.who, why=a.why, state=a.state, coming_from=a.coming_from, settled_by=a.settled_by,
                          title=a.title, body=a.body, add_links=a.link or [], ticked=True)["message"])
    return 0


def cmd_ruling_add(a):
    from .joins import add_ruling
    con = connect(a.db)
    res = add_ruling(con, title=a.title, words=a.words, who=a.who, status=a.status, ruled_on=a.ruled_on, source=a.source,
                     fronts=a.front or [], came_from=a.came_from, ticked=True)
    print(res["message"])
    return 0


def cmd_ruling_edit(a):
    from .joins import update_ruling
    con = connect(a.db)
    res = update_ruling(con, a.ruling_id, who=a.who, why=a.why, title=a.title, words=a.words, ruled_on=a.ruled_on, source=a.source,
                        status=a.status, superseded_by=a.superseded_by, ticked=True)
    print(res["message"])
    return 0


def cmd_decision_edit(a):
    from .joins import update_decision
    con = connect(a.db)
    res = update_decision(con, a.decision_id, who=a.who, why=a.why, question=a.question, blocks=a.blocks, status=a.status,
                          answer=a.answer, ticked=True)
    print(res["message"])
    return 0


def cmd_labels_from_legacy(a):
    from .labels import labels_from_legacy
    con = connect(a.db)
    rep = labels_from_legacy(con, who=a.who, dry_run=a.dry_run)
    lead = "Would add" if rep["dry_run"] else "Added"
    print(f"{lead} {rep['labels']} labels, the old record's own words ({rep['theories']} theories, {rep['evidence']} evidence rows).")
    if rep["back_in_play"]:
        print(f"{'Would bring' if rep['dry_run'] else 'Brought'} back into play {len(rep['back_in_play'])} evidence rows the move marked held "
              f"on a guess: {', '.join(rep['back_in_play'])}.")
    return 0


def cmd_drafts(a):
    from .drafts import list_drafts
    con = connect(a.db)
    res = list_drafts(con, a.status, a.front)
    if not res["drafts"]:
        print("No drafts or filings recorded" + (" like that." if (a.status or a.front) else " yet."))
        return 0
    for d in res["drafts"]:
        print(f"{d['draft_id']:>6}  [{d['kind']}, {d['status']}]  {d['title'][:80]}  ({d['files']} file{'s' if d['files'] != 1 else ''}"
              + (f", on {d['front_id']})" if d["front_id"] else ")"))
    print("(Every version kept. 'arepo open DR3' shows a draft's files and history.)")
    return 0


def cmd_draft_add(a):
    from .drafts import add_draft
    con = connect(a.db)
    print(add_draft(con, title=a.title, who=a.who, kind=a.kind, status=a.status, front_id=a.front, label=a.label, note=a.note,
                    why=a.why, file_path=os.path.abspath(os.path.expanduser(a.file)) if a.file else None, allow_outside=True,
                    ticked=True)["message"])
    return 0


def cmd_draft_file(a):
    from .drafts import add_draft_file
    con = connect(a.db)
    print(add_draft_file(con, a.draft_id, file_path=os.path.abspath(os.path.expanduser(a.file)), who=a.who, why=a.why, label=a.label,
                         status=a.status, kind=a.kind, front_id=a.front, title=a.title, note=a.note, allow_outside=True,
                         ticked=True)["message"])
    return 0


def cmd_draft_edit(a):
    from .drafts import update_draft
    con = connect(a.db)
    print(update_draft(con, a.draft_id, who=a.who, why=a.why, title=a.title, kind=a.kind, front_id=a.front, status=a.status,
                       current_file=a.file_no, ticked=True)["message"])
    return 0


def cmd_drafts_plan(a):
    from .drafts import plan_from_folder
    rep = plan_from_folder(a.src, a.out)
    print(f"Wrote {rep['plan']}: {rep['files']} files in {rep['drafts']} groups. Fill in kind, front and status (blank means 'not sorted'), "
          "fix any grouping, then run 'arepo drafts-seed'. Nothing was recorded.")
    return 0


def cmd_drafts_seed(a):
    from .drafts import seed_from_plan
    con = connect(a.db)
    rep = seed_from_plan(con, a.plan, who=a.who, dry_run=a.dry_run, ticked=True)
    print(("Dry run, nothing recorded. The plan is sound: " if a.dry_run else "Recorded ") + f"{rep['drafts']} drafts with {rep['files']} files."
          + ("" if a.dry_run else " Files from outside the case folder were copied into its 'Drafts and filings' folder. Run 'arepo check' next."))
    return 0


def cmd_tray(a):
    from .intake import tray
    t = tray(connect(a.db))
    for d in t["waiting"]:
        print(f"{d['doc_id']:>8}  waiting   {d['file_name'][:80]}  ({d['source_location'] or 'source not recorded'})")
    for d in t["in_progress"]:
        print(f"{d['doc_id']:>8}  {d['pages_done']} of {d['pages']} pages done   {d['file'][:80]}")
    if not (t["waiting"] or t["in_progress"]):
        print("The tray is empty: nothing is waiting to be taken in.")
    print("(New documents are unread until intake reads them, page by page, eyes first.)")
    return 0


def cmd_intake_add(a):
    from .intake import add_document
    print(add_document(connect(a.db), os.path.abspath(os.path.expanduser(a.file)), who=a.who, allow_outside=True, source=a.source)["message"])
    return 0


def cmd_arrive(a):
    from . import arrivals
    from .arrivals import arrive
    arrivals.PICTURES = arrivals.PICTURES or a.pictures
    res = arrive(connect(a.db), os.path.abspath(os.path.expanduser(a.file)), who=a.who, source=a.source,
                 transcript=os.path.abspath(os.path.expanduser(a.transcript)) if a.transcript else None, transcribed_by=a.transcribed_by,
                 allow_outside=True)
    for m in res["made"]:
        print(f"Made {m['file']} from {m['from']} (with {m['made_by']}).")
    print(res["message"])
    return 0


def cmd_intake_by_machine(a):
    from . import arrivals
    from .machine_intake import LOW_MATCH, WHO, machine_intake
    arrivals.PICTURES = arrivals.PICTURES or a.pictures
    res = machine_intake(connect(a.db), who=a.who or WHO, limit=a.limit, dry_run=a.dry_run, retry=a.retry,
                         progress=None if a.dry_run or a.json else (lambda line: print(line, flush=True)))
    c = res["counts"]
    if a.json:                      # for a program (a scheduled job): the whole result, nothing else on the page; same exit code as the words
        _say_json(res)
        return 1 if res["stopped_early"] and not a.dry_run else 0
    print(res["message"])
    if a.dry_run:
        for line in (f"Documents it would take in: {c['documents_looked_at']}.", f"Emails' own pages: {c['would_be_emails_own_pages']}.",
                     f"Attachments: {c['would_be_attachments']}.", f"Others (files that arrived on their own): {c['would_be_other']}.",
                     f"Already part-way from an earlier run of this step: {c['would_finish_part_way']}.",
                     f"Left alone, started by a person or an AI: {c['left_alone_started_by_someone_else']}.",
                     f"Pictures attached to emails, left in the tray and not taken in: {c['pictures_left_in_tray']}."):
            print(line)
        return 0
    for line in (f"Documents looked at: {c['documents_looked_at']}.", f"Documents taken in: {c['taken_in']}.", f"Pages: {c['pages']}.",
                 f"Filed: {c['filed']} (of them {c['filed_late']} taken in by an earlier run and still in the Inbox).", f"Not filed: {c['not_filed']}.",
                 f"Low match pages: {c['low_match_pages']} (under {LOW_MATCH} in 100; listed in the report).",
                 f"Left part-way: {c['left_part_way']}.", f"Left alone, started by a person or an AI: {c['left_alone_started_by_someone_else']}.",
                 f"Pictures attached to emails, left in the tray and not taken in: {c['pictures_left_in_tray']}.",
                 f"Out of view, left alone: {c['out_of_view_left_alone']}.",
                 f"Refused by intake: {c['refused']}.", f"Failed: {c['failed']}. Failed before, not retried: {c['failed_before']}. Not tried: {c['not_tried']}.",
                 f"Documents in the record: {c['documents_complete_before']} before, {c['documents_complete_after']} after."):
        print(line)
    print(f"Report: {res['report']}" if res["report"] else "No report was written (there was nothing to list).")
    if res["stopped_early"]:
        print("Stopped early; the rest were not tried. Run it again to carry on.")
        return 1
    return 0


def cmd_arrive_inbox(a):
    from . import arrivals
    from .arrivals import LOCK_RETRIES, LOCKED_SAID, SMALL_PICTURE, _kept_said, arrive_inbox
    arrivals.PICTURES = arrivals.PICTURES or a.pictures
    res = arrive_inbox(connect(a.db), who=a.who, source=a.source, limit=a.limit, dry_run=a.dry_run, retry=a.retry, folders=a.folders,
                       hold=a.hold, progress=None if a.dry_run or a.json else (lambda line: print(line, flush=True)))
    c = res["counts"]
    if a.json:                      # for a program (a scheduled job): the whole result, nothing else on the page; same exit code as the words
        _say_json(res)
        return 1 if not a.dry_run and (res["stopped_early"] or not res["adds_up"]) else 0
    if a.dry_run:
        k, att = c["kept_beside"], c["attachments"]
        print(f"Dry run: every file was read and nothing was changed. Would try {c['would_try']} of the {c['looked_at']} files in the Inbox "
              "the record doesn't know.")
        for line in (f"Emails: {c['emails']}.",
                     f"Emails whose delivery details (header lines) would be recorded: {c['would_record_headers']}.",
                     f"Other files it would try: {c['other_files']}.", f"Copies by fingerprint: {c['copies_by_fingerprint']}.",
                     f"Copies by Message-ID and content: {c['copies_by_message_id']}.",
                     f"Same Message-ID, different content (would be flagged): {c['flagged']}.",
                     f"Emails with no Message-ID: {c['no_message_id']}.",
                     f"Attachments by kind: PDF or picture {att['document']}, picture kept on file and not made a document {att['picture']}, "
                     f"text or web page made into a PDF {att['made_into_pdf']}, "
                     f"office file {att['office_file']}, forwarded email {att['forwarded_email']}, other {att['other_kind']}.",
                     f"Small pictures (under {SMALL_PICTURE:,} bytes, usually signature logos): {c['small_pictures']}.",
                     f"Expected new documents: {c['documents']}.", f"Longest file name it would make: {c['longest_name_bytes']} bytes.",
                     f"Would refuse: office files {c['office_file']}, recordings {c['recording']}, unknown kinds {c['unreadable_kind']}.",
                     f"Left alone (Arepo's working folders): {c['left_alone']}. In folders inside the Inbox, left alone: {c['in_a_folder']} files "
                     f"in {c['folders_left_alone']} folders. Still arriving: {c['still_arriving']}. Failed before, would not be retried: "
                     f"{c['failed_before']}.", f"Held back (listed as strong matches): {c['held_back']}."):
            print(line)
        return 0
    print(f"Looked at {c['looked_at']} files in the Inbox that the record doesn't know.")
    print(f"Taken: {c['taken']} arrivals, {c['documents']} documents now in the tray from this run.")
    print(f"Copies of files already in the record: {c['copies']}.")
    print(f"Flagged (taken, but the same Message-ID as an earlier arrival with other content): {c['flagged']}.")
    print(f"Attachments kept beside their email: {_kept_said(c['kept_beside'])}.")
    print(f"Refused: office files {c['office_file']}, recordings without a transcript {c['recording']}, unknown kinds {c['unreadable_kind']}, "
          f"name used before {c['name_used']}, no PDF maker {c['no_maker']}, other {c['other']}.")
    print(f"In folders inside the Inbox, left alone: {c['in_a_folder']} files in {c['folders_left_alone']} folders"
          + (" (use --folders to take these too)." if c["in_a_folder"] else "."))
    print(f"Left alone (Arepo's working folders): {c['left_alone']}. Still arriving: {c['still_arriving']}. Failed: {c['failed']}. "
          f"Failed before, not retried: {c['failed_before']}. Not tried: {c['not_tried']}.")
    print(f"Held back (listed as strong matches), left in the Inbox: {c['held_back']}.")
    print(f"Documents in the record: {c['documents_before']} before, {c['documents_after']} after; {c['documents']} put in the tray.")
    if res["note"]:
        print(res["note"])
    if c["database_locked"]:
        print(LOCKED_SAID.format(n=LOCK_RETRIES))
    if res["stopped_early"]:
        print("Stopped early; the rest were not tried. Run it again to carry on.")
    if not res["adds_up"]:
        print("!! THE COUNTS DO NOT ADD UP: the record's documents changed by a different number than were put in the tray. Check the record before going on.")
    print(f"Report, one row per file: {res['report']}")
    return 1 if res["stopped_early"] or not res["adds_up"] else 0


def _say_json(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True))


def cmd_email_headers(a):
    """One email's header details as its own file claims them (a read; prints the values: that is its purpose)."""
    from .emailreads import headers_of
    _say_json(headers_of(connect(a.db), a.doc_id))
    return 0


def cmd_email_thread(a):
    from .emailreads import thread_of
    _say_json(thread_of(connect(a.db), a.doc_id, offset=a.offset))
    return 0


def cmd_email_headers_preview(a):
    """What the backfill would do: counts and document ids only. Writes nothing."""
    from . import emailbackfill
    out = emailbackfill.preview(connect(a.db), batch_size=a.batch, stop_after=a.limit, after_seq=a.after_seq)
    _say_json(out)
    return 0


def cmd_email_headers_backfill(a):
    """Write the header line for every email in the record that has none, from the original kept beside it. Counts and ids only.
    Exits 1 if it stopped (busy, or three emails in a row failed) or if any email failed."""
    from . import emailbackfill
    from .emailreads import index_line
    out = emailbackfill.run(connect(a.db), who=a.who, batch_size=a.batch, stop_after=a.limit, after_seq=a.after_seq, index=index_line)
    _say_json(out)
    if out.get("message"):
        print(out["message"], file=sys.stderr)
    return 1 if out.get("stopped") in ("busy", "failures") or out.get("failed") else 0


def cmd_intake_start(a):
    from .intake import start
    res = start(connect(a.db), a.doc_id, who=a.who)
    print(res["container_line"])
    stamped = res["stamps"][0] if len(res["stamps"]) == 1 else f"{res['stamps'][0]} to {res['stamps'][-1]}"
    print(f"Stamped {stamped}. {res['next']}")
    return 0


def cmd_intake_status(a):
    from .intake import status
    st = status(connect(a.db), a.doc_id)
    if "pages" not in st:
        print(f"{st['doc_id']} ({st['file']}): {st['note']}")
        return 0
    print(f"{st['doc_id']} ({st['file']}): intake {st['intake']}.")
    for p in st["pages"]:
        print(f"  {p['stamp']}  page {p['page']}: {p['step']}" + (f"; mark {p['mark']}" if p["mark"] else "") + (f"; flags {p['flags']}" if p["flags"] else ""))
    for key in ("order", "mark", "flags", "bank"):
        print(st["lines"][key])
    print(f"Next: {st['next']}")
    return 0


def cmd_mark_read(a):
    from .intake import read_mark
    con = connect(a.db)
    res = read_mark(con, a.stamp, who=a.who, reading=a.reading, load_bearing=a.load_bearing, independent=a.independent, ticked=True)
    print(f"{a.stamp}: mark {res['mark_status']}. {res['next']}")
    return 0


def cmd_mark_resolve(a):
    from .intake import resolve_mark
    con = connect(a.db)
    res = resolve_mark(con, a.stamp, who=a.who, keep=a.keep, how=a.how, ticked=True)
    print(f"{res['stamp']}: mark {res['mark_status']}.")
    return 0


def cmd_mark_candidates(a):
    from .marks import candidates
    c = candidates(connect(a.db), a.stamp)
    print(f"Other pages whose looks record a {', '.join(c['looking_for'])} like {c['stamp']}'s: {c['count']}")
    for x in c["candidates"]:
        print(f"  {x['stamp']}  {x['document'][:70]} page {x['page']}  [{x['marks_as_recorded']}]"
              + (" (same document)" if x["same_document"] else "") + ("" if x["file_held"] else " (file not held)"))
    return 0


def cmd_mark_compare(a):
    from .marks import compare
    box = [float(x) for x in a.box.split(",")] if a.box else None
    res = compare(connect(a.db), a.stamp, a.other, who=a.who, other_box=box)
    res.pop("image", None)
    if res.get("re_scan_tripped"):
        print(res["re_scan_tripped"])
    if "measurement" not in res:
        print(f"The other page, shown small to find the mark: {res['picture']}. {res['next']}")
        return 0
    m = res["measurement"]
    print(f"{a.stamp} (close-up {res['contested_close_up']}) against {a.other} (close-up {res['other_close_up']}):")
    for side in ("contested", "other"):
        x = m[side]
        print(f"  {side}: ink box {x['width_px']} x {x['height_px']} px, shape {x['shape']}, {x['count']:,} ink pixels")
    print(f"  best overlap {m['overlap_iou']} (shift {m['best_shift_px']}), ink counts {m['ink_count_ratio']}x apart, shapes {m['shape_ratio']}x apart")
    print(res["what_the_rule_says"])
    if res.get("low_resolution"):
        print(res["low_resolution"])
    return 0


def cmd_intake_done(a):
    from .intake import finish
    res = finish(connect(a.db), a.doc_id, who=a.who, kind=a.kind, title=a.title, date=a.date)
    for line in res["lines"] + [res["filing"]]:
        print(line)
    for m in res["bears_on"]["matches"]:
        print(f"  may bear on {m['open_item']} ({m['is']}): {m['why']}")
    print(res["next"])
    return 0


def cmd_file_away(a):
    from .filing import file_away, finish_interrupted
    if a.finish_interrupted:
        print(finish_interrupted(connect(a.db)))
        return 0
    if not (a.doc_id and a.kind and a.title and a.who):
        raise ArepoError("Give the document, --kind, --title and --who (or --finish-interrupted alone, to put right an interrupted filing).")
    res = file_away(connect(a.db), a.doc_id, kind=a.kind, title=a.title, date=a.date, who=a.who)
    print(res["message"])
    for c in res["companions"]:
        print(f"  with it: {c['from']} → {c['to']}")
    return 0


def cmd_match_inbox_mail(a):
    from .mailmatch import match_inbox_mail
    res = match_inbox_mail(connect(a.db), folders=a.folders, report=not a.no_report)
    print(res["message"])
    if res["report"]:
        print(f"Report: {res['report']}")
    return 0


def cmd_inbox_left(a):
    from .filing import inbox_left
    res = inbox_left(connect(a.db))
    for r in res["items"]:
        if r["what"] == "document":
            print(f"{r['doc_id']}  {r['file']}  (intake {r['intake']})" + (" — missing here" if r.get("missing") else "")
                  + (f"; the same file is at {', '.join(r['same_file_at'])}" if r.get("same_file_at") else ""))
            for c in r.get("goes_with", []):
                print(f"         with it: {c}")
        elif r["what"] == "not in the record":
            print(f"   ---  {r['file']}  (the record doesn't know it)" + (f"; the same file as {r['same_file_as']}" if r.get("same_file_as") else ""))
        elif r["what"] == "a copy of a file already in the record":
            print(f"   ---  {r['file']}  (a copy of a file already in the record: {', '.join(r.get('copy_of') or []) or 'no document'})")
        else:
            print(f"   ---  {r['folder']}/  (delivery '{r['batch']}', {r['files']} files, left alone)")
    c = res["counts"]
    print(f"{c['documents']} documents ({c['taken_in_not_filed']} taken in, not filed), {c['not_in_the_record']} files the record "
          f"doesn't know, {c['delivery_folders']} delivery folders"
          + (f", {c['copies']} copies of files already in the record" if c.get("copies") else "") + f". {res['note']}")
    return 0


def cmd_progress(a):
    from .progress import progress, render_progress
    con = connect(a.db)
    p = progress(con, who=a.who, mark=not a.no_mark, clock_days=a.clock_days, stalled_days=a.stalled_days, include_memories=a.memories)
    if a.json:
        _print_json(p)
    else:
        print(render_progress(p))
    return 0


def cmd_register(a):
    from .progress import open_register, render_register
    r = open_register(connect(a.db), clock_days=a.clock_days)
    if a.json:
        _print_json(r)
    else:
        print(render_register(r))
    return 0


def cmd_clocks(a):
    from .clocks import upcoming
    from .record import clocks
    con = connect(a.db)
    if a.within is None:
        for r in clocks(con):
            print(f"{r['clock_id']:>5}  {r['label'][:70]}: {r['due_text'] or 'no date written'}"
                  + (f" / {r['due_second_zone']}" if r["due_second_zone"] else "") + (f"  [due day {r['due_date']}]" if r["due_date"] else "  [no plain date]"))
        return 0
    u = upcoming(con, within_days=a.within)
    print(f"Today is {u['today']} ({u['first_zone']}). Clocks falling due within {a.within} days: {len(u['clocks'])}")
    for c in u["clocks"]:
        print(f"  {c['clock_id']} {c['label'][:60]}: {c['in_first_zone']}" + (f" / {c['in_second_zone']}" if c.get("in_second_zone") else "")
              + f" ({c['days_to_go']} days)")
    if u["no_plain_date"]["count"]:
        print(f"  ({u['no_plain_date']['count']} clocks have no plain date; read them as written.)")
    return 0


CASE_SETTINGS = {"notes_filing": ("file and tell", "ask first"),
                 "court_case_id": "digits"}   # the court portal's case id, for the plug's court_docket tool (digits only)


def cmd_setting(a):
    from .db import begin_write
    if a.name not in CASE_SETTINGS:
        raise ArepoError(f"There's no setting called {a.name}. Settings: {', '.join(CASE_SETTINGS)}.")
    con = connect(a.db)
    row = con.execute("SELECT case_id, settings_json FROM cases LIMIT 1").fetchone()
    s = json.loads(row["settings_json"] or "{}")
    if a.value is None:
        allowed = CASE_SETTINGS[a.name]
        print(f"{a.name}: {s.get(a.name) or 'not set'} (" + ("digits only" if allowed == "digits" else f"choices: {', '.join(allowed)}") + ")")
        return 0
    if CASE_SETTINGS[a.name] == "digits":
        if not (a.value.isascii() and a.value.isdigit()):
            raise ArepoError(f"{a.name} must be digits only.")
    elif a.value not in CASE_SETTINGS[a.name]:
        raise ArepoError(f"{a.name} can be: {', '.join(CASE_SETTINGS[a.name])}.")
    if not a.who.strip():
        raise ArepoError("Say who is changing the setting.")
    begin_write(con)
    old = s.get(a.name)
    s[a.name] = a.value
    con.execute("UPDATE cases SET settings_json = ? WHERE case_id = ?", (json.dumps(s, ensure_ascii=False), row["case_id"]))
    audit(con, a.who, "setting", a.name, {"from": old, "to": a.value})
    con.commit()
    print(f"{a.name} is now '{a.value}' (was '{old or 'not set'}'). Restart the plug (in Hermes, /reload-mcp) so the AI picks it up.")
    return 0


def _db_arg(s):
    """--db: the case database. It may be left out where AREPO_DB names it: a sandbox that runs
    arepo for an AI (Hermes's box) sets AREPO_DB to the record that AI's plug reads."""
    named = os.environ.get("AREPO_DB") or None
    s.add_argument("--db", default=named, required=named is None,
                   help="The case database" + (f" (default: AREPO_DB, {named})." if named else "."))


def cmd_take_out_preview(a):
    from .hidden import is_hidden, preview
    con = connect(a.db)
    if a.ids and all(is_hidden(con, i) for i in a.ids):       # already out of view: what would be asked next is erasing it for good
        return _erase_preview(con, a.ids)
    p = preview(con, a.ids)
    for i in p["items"]:
        print(f"{i['id']}: {i['kind']}")
        print("  its own rows: " + (", ".join(f"{n} in {t}" for t, n in i["rows"].items()) or "none") + f"; {i['searchable_rows']} in search")
        for r in i["rests_on_it"]:
            print(f"  rests on it ({r['side']}): {r['id']} ({r['kind']}): {r['how']}")
        for f in i["files"]:
            print(f"  file, {'there' if f['there'] else 'not there'}, and left where it is: {f['what']}: {f['path']}")
    print(p["what_happens"])
    print(f"Preview fingerprint: {p['preview_sha256']}")
    return 0


def _erase_preview(con, ids):
    from .erase import preview
    p = preview(con, ids)
    print("ERASE FOR GOOD. This is what erasing would take; nothing has been changed.")
    for i in p["items"]:
        print(f"{i['id']}: {i['kind']}")
        print("  its own rows: " + (", ".join(f"{n} in {t}" for t, n in i["rows"].items()) or "none") + f"; {i['searchable_rows']} in search; {i['log_lines']} of its own log lines would lose their words")
        for r in i["rests_on_it"]:
            print(f"  rests on it ({r['side']}): {r['id']} ({r['kind']}): {r['how']}")
        # No place of a file is printed here: this is a plain read, and a place carries words (a draft's folder holds its title, an
        # original is named in the owner's own words). `arepo taken-out --show ID` (asked first) lists the places, to name an original.
        for f in i["files"]:
            print(f"  Arepo's own file, {'there' if f['there'] else 'not there'}, would be deleted (fingerprint {(f['sha256'] or '')[:12]})")
        for o in i["originals"]:
            print(f"  your original, {'there' if o['there'] else 'not there'}, left alone unless you name it with --and-originals (fingerprint {(o['sha256'] or '')[:12]}; "
                  f"`arepo taken-out --show {i['id']}` lists its place)")
    if p["mentioned_in"]:
        print("  other things whose words mention it (their own words are not changed): " + ", ".join(p["mentioned_in"]))
    if p["other_log_lines"]:
        print("  other things' own log lines that name it lose their words (the things themselves are not changed): "
              + ", ".join(f"{i} ({n} {'line' if n == 1 else 'lines'})" for i, n in p["other_log_lines"].items()))
    held = [b for b in p["backups_detail"] if b["may_hold_it"]]
    print(f"  backups that may still hold it (never deleted): {', '.join(b['name'] for b in held) or 'none found'}")
    if p["blocked_by"]:
        print("  CAN'T BE ERASED YET, because these rest on it (include them in the same command, out of view too): "
              + ", ".join(f"{b['id']} ({b['how']})" for b in p["blocked_by"]))
    print(p["what_happens"])
    print(f"Preview fingerprint: {p['preview_sha256']}")
    return 0


def _scrub_lines(listing):
    for b in listing:
        what = {"holds it": "HOLDS IT", "holds nothing": "holds nothing (left as it is)", "scrubbed": "scrubbed", "not scrubbed": "NOT SCRUBBED"}.get(b["state"], b["state"])
        print(f"  {b['name']}{' (older record)' if b['kind'] == 'record' else ''}  made {b['made']}  {b['size']:,} bytes  {what}" + (f": {b['reason']}" if b["reason"] else ""))


def cmd_scrub_backups_preview(a):
    from .scrub import preview
    p = preview(connect(a.db), a.taken_out, backups=a.backup, records=a.also_record or [], bring_up_older_records=a.bring_up_older_records)
    print("SCRUB THE BACKUPS. This is what it would touch; nothing has been changed.")
    _scrub_lines(p["backups"])
    if p["pending"]:
        print("  an earlier scrub was stopped part-way; running the scrub finishes it: " + ", ".join(p["pending"]))
    print(f"  a fresh backup of the live record made after the erase, that proves: {p['fresh_backup'] or 'NONE (the scrub will refuse until there is one)'}")
    print(p["what_happens"])
    print(f"Preview fingerprint: {p['preview_sha256']}")
    return 0


def cmd_scrub_backups(a):
    from .scrub import scrub
    r = scrub(connect(a.db), a.taken_out, who=a.who, why=a.why, preview_sha256=a.preview or "", backups=a.backup, records=a.also_record or [],
               bring_up_older_records=a.bring_up_older_records)
    print(r["message"])
    _scrub_lines(r["backups"])
    return 3 if r["still_holding"] else 0


def cmd_finish_take_out(a):
    from .erase import finish
    print(finish(connect(a.db))["message"])
    return 0


def cmd_take_out(a):
    from .hidden import take_out
    con = connect(a.db)
    if a.erase:
        from .erase import erase
        r = erase(con, a.ids, who=a.who, why=a.why, preview_sha256=a.preview or "", and_originals=a.and_originals or [])
        print(r["message"])
        if r.get("originals_erased"):
            print("Your originals erased as well, because they were named: " + ", ".join(r["originals_erased"]))
        _meaning_catch_up(con)
        return 0
    if a.and_originals:
        raise ArepoError("--and-originals only goes with --erase. Nothing was changed.")
    print(take_out(con, a.ids, who=a.who, why=a.why, preview_sha256=a.preview or "")["message"])
    _meaning_catch_up(con)
    return 0


def cmd_taken_out(a):
    from .hidden import show, taken_out_list
    con = connect(a.db)
    if a.show:
        _print_json(show(con, a.show))      # the words of something out of view, for Andy; the guard asks first
        return 0
    got = taken_out_list(con)
    if not got["count"] and not got.get("erased"):
        print("Nothing is out of view.")
        return 0
    if got["count"]:
        print(f"{got['count']} {'thing' if got['count'] == 1 else 'things'} out of view:")
        for r in got["out_of_view"]:
            print(f"  {r['id']}  [{r['kind']}]  {r['when']}  on {r['who']}'s word: {r['why']}")
    else:
        print("Nothing is out of view.")
    if got.get("erased"):          # R101 erase: the line that is all that is left of each (its number, never its words)
        print(f"{len(got['erased'])} erased for good (the numbers are never used again):")
        for r in got["erased"]:
            print(f"  {r['id']}  [{r['kind']}]  erased {r['when']}  on {r['who']}'s word: {r['why']}")
    print(got["note"])
    return 0


def cmd_bring_back(a):
    from .hidden import bring_back
    con = connect(a.db)
    print(bring_back(con, a.item_id, who=a.who, why=a.why)["message"])
    _meaning_catch_up(con)
    return 0


def _meaning_catch_up(con):
    """After something left search or came back: bring the meaning index (R138) up to date now, and say so if it couldn't be."""
    from .meaning import catch_up
    line = catch_up(con)
    if line:
        print(line)


def cmd_meaning(a):
    from . import meaning
    con = connect(a.db)
    if a.what == "setup":
        cfg = meaning.setup(con, who=a.who, base_url=a.base_url, model=a.model, index_dir=a.dir, query_prefix=(a.query_prefix or "").replace("\\n", "\n"))
        print(f"Meaning search is set up: model {cfg['model']} at {cfg['base_url']}, index folder {cfg['dir']}. Nothing is built yet: arepo meaning build")
    elif a.what == "off":
        meaning.switch_off(con, who=a.who)
        print("Meaning search is off. Search is exact words again. The index folder was left where it is.")
    elif a.what == "rerank":
        if a.off:
            meaning.clear_rerank(con, who=a.who)
            print("The reranker is off. Meaning search still works; results are in the ordinary order.")
        else:
            if not a.base_url or not a.model:
                raise ArepoError("Give the reranker's address (--base-url) and model name (--model), or --off to remove it.")
            if not 1 <= a.top <= 100:
                raise ArepoError("--top must be a whole number from 1 to 100.")
            if not 200 <= a.chars <= 8000:
                raise ArepoError("--chars must be a whole number from 200 to 8000.")
            cfg = meaning.set_rerank(con, who=a.who, base_url=a.base_url, model=a.model, top=a.top, chars=a.chars)
            rc = cfg["rerank"]
            print(f"The reranker is set: model {rc['model']} at {rc['base_url']}, looks again at the top {rc['top']} (first {rc['chars']} characters of each).")
    elif a.what == "build":
        r = meaning.build(con)
        print(f"Built: {r['things']} things from word search, as {r['passages']} passages, in {r['dir']}.")
    elif a.what == "describe":
        if sum(bool(x) for x in (a.import_file, a.export_file, a.todo_file)) != 1:
            raise ArepoError("Give exactly one of --import FILE, --export FILE or --todo FILE.")
        if a.import_file:
            r = meaning.describe_import(con, a.import_file)
            print(f"Descriptions: {r['applied']} put in, {r['already_there']} already there, {r['gone']} skipped because the passage is gone, "
                  f"{r['words_changed']} skipped because its words changed, {r['malformed']} skipped as malformed.")
        elif a.export_file:
            print(f"Wrote {meaning.describe_export(con, a.export_file)} descriptions to {a.export_file}.")
        else:
            print(f"Wrote {meaning.describe_todo(con, a.todo_file, a.kind)} {a.kind} passages with no description to {a.todo_file}.")
    elif a.what == "sync":
        r = meaning.sync(con)
        print(f"Up to date: {r['removed']} taken out, {r['added']} put in.")
    else:
        st = meaning.status(con)
        if not st["on"]:
            print("Meaning search: off. Search is exact words.")
            return 0
        print(f"Meaning search: on. Model {st['model']} at {st['address']}. Index folder: {st['dir']}")
        print(f"  things in word search: {st['things_in_word_search']}   things in the index: {st['things_in_index']}   behind: {st['behind']}")
        rr = st.get("rerank")
        print(f"  reranker: model {rr['model']} at {rr['address']}, top {rr['top']}" if rr else "  reranker: none set")
        if "descriptions" in st:
            dd = st["descriptions"]
            print("  descriptions: the index has none yet" if dd is None else
                  f"  descriptions: {dd['described']} of {dd['of']} machine-read pages (counted by passage) have one")
        if st.get("health"):
            h = st["health"]
            print(f"  passages: {st['passages']}   only marked as removed: {h['marked_removed']}   removal files: {h['removal_files']}   versions: {h['versions']}")
        if st.get("note"):
            print("  " + st["note"])
    return 0


def main(argv=None):
    p = _Parser(prog="arepo", description="Arepo: a case record where every fact is pinned to the page that proves it.")
    p.add_argument("--version", action="version", version=f"arepo {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("import-legacy", help="Build a new case database from an old timeline, appendix and ledgers.")
    s.add_argument("--src", required=True, help="Folder holding the old BUILD-numbered files.")
    s.add_argument("--db", required=True, help="Where to write the new case database (must not exist yet).")
    s.add_argument("--tag", required=True, help="The old files' tag, e.g. HILLSIDE.")
    s.add_argument("--case", required=True, help="A short id for the case, e.g. hillside.")
    s.add_argument("--title", required=True, help="The case's name as people say it.")
    s.add_argument("--prefix", required=True, help="Page stamp prefix, e.g. HILL.")
    s.add_argument("--zones", default="", help="Time zones the case runs in, comma-separated.")
    s.add_argument("--actor", default="importer", help="Who is running the import.")
    s.add_argument("--corr-section", default="", help="The banked section that holds the case's letters, e.g. 6.104, so the checker can find letters missing from the register.")
    s.set_defaults(fn=cmd_import)

    s = sub.add_parser("import-ocr", help="Load a machine-read OCR text bank and join it to the pages that point at it.")
    _db_arg(s)
    s.add_argument("--bank", required=True, help="The OCR bank file (markdown with '## FILE:' and '### … — PAGE n' headings).")
    s.add_argument("--actor", default="importer")
    s.set_defaults(fn=cmd_import_ocr)

    s = sub.add_parser("receive", help="Take in a backup or delivery folder: match every file, copy in what's missing, write a manifest.")
    _db_arg(s)
    s.add_argument("--from", dest="src", required=True, help="The delivery folder. It is only read, never changed.")
    s.add_argument("--case-folder", required=True, help="The case folder. Nothing already in it is touched.")
    s.add_argument("--batch", required=True, help="A name for this delivery, e.g. 'HILLSIDE BACKUP 2026-11-09'.")
    s.add_argument("--keep-in", required=True, help="New folder inside the case folder for the files copied in, e.g. 'Inbox/HILLSIDE BACKUP 2026-11-09'.")
    s.add_argument("--leave", action="append", help="A file-name pattern to leave where it is (another matter), e.g. 'QLDHEALTH_*'. Repeat as needed.")
    s.add_argument("--who", default="importer")
    s.add_argument("--dry-run", action="store_true", help="Show what would happen without copying or recording anything.")
    s.set_defaults(fn=cmd_receive)

    s = sub.add_parser("items", help="List the open items: things that need a person.")
    _db_arg(s)
    s.add_argument("--status", default="open", choices=["open", "closed", "all"])
    s.set_defaults(fn=cmd_items)

    s = sub.add_parser("journal", help="Read the case journal: each turn of the chats, condensed (a reading aid, never a case fact).")
    _db_arg(s)
    s.add_argument("--since", help="Only entries on or after this day (YYYY-MM-DD, the person's own time zone: the last of the case's zones).")
    s.add_argument("--until", help="Only entries on or before this day.")
    s.add_argument("--chat", help="Only one chat: its four-character label, or the start of its id.")
    s.add_argument("--contains", help="Only entries with these words.")
    s.add_argument("--names", help="List the entries that name this record number (for a take-out or an erase).")
    s.add_argument("--start-page", action="store_true", help="The short page a new chat is handed at its start.")
    s.add_argument("--keys", action="store_true", help="For the journal job: which turns have an entry (JSON).")
    s.add_argument("--json", action="store_true", help="The entries as JSON.")
    s.set_defaults(fn=cmd_journal)

    s = sub.add_parser("journal-add", help="Write journal entries from a file (the journal job's way in; the same turn again replaces its entry).")
    _db_arg(s)
    s.add_argument("--file", required=True, help="A JSON file holding a list of entries.")
    s.add_argument("--who", required=True, help="Who is writing: the job's own name, never the person's.")
    s.set_defaults(fn=cmd_journal_add)

    s = sub.add_parser("item-add", help="Raise an open item.")
    _db_arg(s)
    s.add_argument("--who", required=True)
    s.add_argument("--area", default="")
    s.add_argument("text")
    s.set_defaults(fn=cmd_item_add)

    s = sub.add_parser("item-close", help="Close an open item.")
    _db_arg(s)
    s.add_argument("item_id")
    s.add_argument("--who", required=True)
    s.add_argument("--note", default="")
    s.set_defaults(fn=cmd_item_close)

    s = sub.add_parser("check", help="Check the whole record, including every file it holds. No AI involved.")
    _db_arg(s)
    s.add_argument("--json", action="store_true", help="Print the counts as JSON instead of the plain-English report.")
    s.add_argument("--no-files", action="store_true", help="Skip re-fingerprinting the files on disk (quicker).")
    s.set_defaults(fn=cmd_check)

    s = sub.add_parser("confirm", help="Sign off that a document found by name is the right file. With no ids (or --list), lists what's waiting.")
    _db_arg(s)
    s.add_argument("doc_ids", nargs="*", help="Document ids, e.g. DOC0024.")
    s.add_argument("--list", action="store_true", help="List the documents waiting to be confirmed.")
    s.add_argument("--all", action="store_true", help="Confirm every document on the list (only after checking them).")
    s.add_argument("--by-content", action="store_true", help="Compare each file's words with the record's own text and confirm the clear matches.")
    s.add_argument("--dry-run", action="store_true", help="With --by-content: show what would be confirmed, change nothing.")
    s.add_argument("--who", default="", help="The person confirming. Required to confirm.")
    s.add_argument("--note", default="")
    s.set_defaults(fn=cmd_confirm)

    s = sub.add_parser("finish-intake", help="Finish an intake whose record was written but whose files weren't moved into place.")
    _db_arg(s)
    s.add_argument("--batch", required=True)
    s.add_argument("--who", default="arepo")
    s.set_defaults(fn=cmd_finish_intake)

    s = sub.add_parser("migrate", help="Bring a database made by the previous Arepo up to date, in place. Nothing is lost.")
    _db_arg(s)
    s.add_argument("--who", default="arepo")
    s.set_defaults(fn=cmd_migrate)

    s = sub.add_parser("carry-signoffs", help="Carry a person's sign-offs from an earlier database of this case (the rebuild), only "
                                             "where the very same file (by fingerprint) is waiting here. The old database is only read.")
    _db_arg(s)
    s.add_argument("--old", required=True, help="The earlier database.")
    s.add_argument("--person", default="Andy")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_carry_signoffs)

    s = sub.add_parser("backup", help="Make a whole, consistent copy of a case database, safe while it's in use.")
    _db_arg(s)
    s.add_argument("--to", required=True, help="The new file to write. It must not exist yet.")
    s.set_defaults(fn=cmd_backup)

    from .search import KINDS as SEARCH_KINDS
    s = sub.add_parser("search", help="Find things. Results are pointers, not reads.")
    _db_arg(s)
    s.add_argument("query")
    s.add_argument("--kind", action="append", choices=SEARCH_KINDS)
    s.add_argument("--limit", type=int, default=20)
    s.set_defaults(fn=cmd_search)

    s = sub.add_parser("open", help="Open anything by its id: a fact (F0001), a page stamp, a banked entry (S6.13), a letter (C1), a contradiction (D1), a clock (K1), a working note (N12), a settled statement (ST3), a front (FR2), an evidence-wanted item (L22) or a draft (DR3).")
    _db_arg(s)
    s.add_argument("id")
    s.add_argument("--history", action="store_true", help="For a working note, front, evidence item or draft: show every earlier version too.")
    s.set_defaults(fn=cmd_open)

    from .notes import KINDS, STATUSES
    s = sub.add_parser("notes", help="List the working notes on the workbench, most recently changed first (all of them by default).")
    _db_arg(s)
    s.add_argument("--kind", choices=KINDS)
    s.add_argument("--status", default="all", choices=("live", "all") + STATUSES, help="all (the default), live (open or working), or one status.")
    s.add_argument("--front", default=None, help="Only notes hung on this front, e.g. FR2.")
    s.add_argument("--limit", type=int, default=100)
    s.set_defaults(fn=cmd_notes)

    s = sub.add_parser("note-add", help="File a working note: strategy, a theory, an idea, a lead, a memory, an observation, a decision, a next step, a standing item or a summary.")
    _db_arg(s)
    s.add_argument("--kind", required=True, choices=KINDS)
    s.add_argument("--title", required=True)
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--body", help="The words of the note.")
    g.add_argument("--body-file", help="A text file holding the words of the note.")
    s.add_argument("--who", required=True)
    s.add_argument("--came-from", default=None, help="Where it came from, e.g. 'call with the mediator, 9 Nov'.")
    s.add_argument("--jogged-by", default=None, help="For a memory: what brought it back, e.g. a page stamp.")
    s.add_argument("--link", action="append", help="An id the note relates to (its front, a page, fact, letter, statement, note). Repeat as needed.")
    s.add_argument("--next-move", default=None, help="What moves it on: for a lead, what would settle it; for a theory, what would prove or kill it.")
    s.set_defaults(fn=cmd_note_add)

    s = sub.add_parser("note-edit", help="Change a working note. Adds a version; every earlier version is kept.")
    _db_arg(s)
    s.add_argument("note_id")
    s.add_argument("--who", required=True)
    s.add_argument("--why", required=True, help="A few words on why it changed.")
    s.add_argument("--title")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--body")
    g.add_argument("--body-file")
    s.add_argument("--status", choices=STATUSES)
    s.add_argument("--kind", choices=KINDS)
    s.add_argument("--came-from", default=None)
    s.add_argument("--jogged-by", default=None)
    s.add_argument("--link", action="append")
    s.add_argument("--next-move", default=None, help="A new next move; an empty string clears it.")
    s.set_defaults(fn=cmd_note_edit)

    s = sub.add_parser("note-merge", help="Fold a duplicate note into the note it repeats. The spare is marked merged, never deleted; its links carry over.")
    _db_arg(s)
    s.add_argument("spare", help="The duplicate, e.g. N40.")
    s.add_argument("into", help="The note it goes into, e.g. N12.")
    s.add_argument("--who", required=True)
    s.add_argument("--why", required=True)
    s.set_defaults(fn=cmd_note_merge)

    s = sub.add_parser("move-in", help="Move the old timeline's working sections in, word for word: next actions, standing items and the theory bank onto the workbench, strategy by front into the fronts, held vs not held into evidence wanted.")
    _db_arg(s)
    s.add_argument("--who", required=True)
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_move_in)

    s = sub.add_parser("review", help="The workbench review: front by front, what's new in the record, what's stalled, what has no next move, what's not on a front, likely duplicates.")
    _db_arg(s)
    s.add_argument("--stalled-days", type=int, default=21, help="How long without a change counts as stalled (default 21 days).")
    s.add_argument("--limit", type=int, default=10, help="How many of each to list (the counts are always whole).")
    s.add_argument("--memories", action="store_true", help="Also list open memories (left out unless asked).")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_review)

    from .fronts import STATES as FRONT_STATES
    s = sub.add_parser("fronts", help="The strategy lane: the top of the lane, then each front.")
    _db_arg(s)
    s.set_defaults(fn=cmd_fronts)

    s = sub.add_parser("front-add", help="Open a front (or, with --top, add an entry at the top of the lane).")
    _db_arg(s)
    s.add_argument("--title", required=True)
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--position", help="Where it stands now.")
    g.add_argument("--position-file")
    s.add_argument("--aim", default=None)
    s.add_argument("--win-if", default=None, help="What would win it.")
    s.add_argument("--lose-if", default=None, help="What would lose it.")
    s.add_argument("--state", default="active", choices=FRONT_STATES)
    s.add_argument("--top", action="store_true", help="An entry at the top of the lane: a ground rule or standing material for every front.")
    s.add_argument("--link", action="append", help="Notes, evidence items or drafts to hang on it; facts or pages it rests on.")
    s.add_argument("--who", required=True)
    s.set_defaults(fn=cmd_front_add)

    s = sub.add_parser("front-edit", help="Change a front: its position, aim, what would win or lose it, or state. Adds a version; every earlier one is kept.")
    _db_arg(s)
    s.add_argument("front_id")
    s.add_argument("--who", required=True)
    s.add_argument("--why", required=True)
    s.add_argument("--title")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--position")
    g.add_argument("--position-file")
    s.add_argument("--aim", default=None)
    s.add_argument("--win-if", default=None)
    s.add_argument("--lose-if", default=None)
    s.add_argument("--state", choices=FRONT_STATES)
    s.add_argument("--link", action="append")
    s.set_defaults(fn=cmd_front_edit)

    s = sub.add_parser("hang", help="Hang notes, evidence-wanted items and drafts on a front (facts and pages become what it rests on).")
    _db_arg(s)
    s.add_argument("front_id")
    s.add_argument("ids", nargs="+")
    s.add_argument("--who", required=True)
    s.set_defaults(fn=cmd_hang)

    s = sub.add_parser("take-off", help="Take things off a front, on Andy's yes only: each is recorded as its own change, with who and why, "
                                        "and the link it hung by is kept. Hanging one back on ('arepo hang') needs no yes.")
    _db_arg(s)
    s.add_argument("front_id")
    s.add_argument("ids", nargs="+", help="Notes, evidence-wanted items, drafts, rulings or decisions owed on it, or things it rests on.")
    s.add_argument("--who", required=True)
    s.add_argument("--why", required=True, help="A few words on why it comes off; kept with the change.")
    s.set_defaults(fn=cmd_take_off)

    s = sub.add_parser("take-out-preview", help="What taking things out of view would touch: their rows, what rests on them, their files, and a "
                                                "fingerprint of it all. A plain read: nothing is changed.")
    _db_arg(s)
    s.add_argument("ids", nargs="+", help="What to take out of view: notes, evidence items, fronts, rulings, decisions owed, drafts, open items, "
                                          "suggestions, clocks, letters, contradictions, facts, statements or documents.")
    s.set_defaults(fn=cmd_take_out_preview)

    s = sub.add_parser("take-out", help="Take things out of view, on the owner's word only, after a preview of exactly these: out of every list, "
                                        "page, search and session start, and out of the AI's sight; each is kept whole and can be brought back.")
    _db_arg(s)
    s.add_argument("ids", nargs="+")
    s.add_argument("--who", required=True, help="The case's owner: nobody else can take anything out.")
    s.add_argument("--why", required=True, help="A few words in your own words, kept with the change for good: never the thing's own words.")
    s.add_argument("--preview", default=None, help="The fingerprint `arepo take-out-preview` gave for exactly these, still matching the record.")
    s.add_argument("--erase", action="store_true", help="Erase for good what is ALREADY out of view: its words, every version and Arepo's own copies "
                   "of its files are deleted and can't be brought back; the log keeps only a line saying what kind of thing was erased, when and why.")
    s.add_argument("--and-originals", nargs="+", default=None, metavar="PLACE",
                   help="With --erase: also erase these of your own original files (each must be one the preview listed). Otherwise they are left alone.")
    s.set_defaults(fn=cmd_take_out)

    s = sub.add_parser("scrub-backups-preview", help="Which older backups still hold things already erased for good (names, dates, sizes; never their words), "
                                                     "which would be rewritten, which are left alone and why, and a fingerprint. A plain read: nothing is changed.")
    _db_arg(s)
    s.add_argument("--taken-out", nargs="+", required=True, metavar="ID", help="Things already erased for good.")
    s.add_argument("--backup", nargs="+", default=None, metavar="NAME", help="Only these backup files (default: every backup).")
    s.add_argument("--also-record", action="append", default=None, metavar="PATH", help="Also this older record kept beside the live one (named one by one; "
                   "one at an earlier format is refused unless --bring-up-older-records is given).")
    s.add_argument("--bring-up-older-records", action="store_true", help="Let the scrub bring an older record named with --also-record up to the current format as it scrubs it "
                   "(after that the older Arepo can no longer open that record file). Without it, an older record is refused.")
    s.set_defaults(fn=cmd_scrub_backups_preview)

    s = sub.add_parser("scrub-backups", help="Rewrite the older backups for good so they no longer hold things already erased for good, on the owner's word only, "
                                             "after a preview of exactly this. The old copy of each rewritten backup is gone.")
    _db_arg(s)
    s.add_argument("--taken-out", nargs="+", required=True, metavar="ID", help="Things already erased for good.")
    s.add_argument("--who", required=True, help="The case's owner: nobody else can.")
    s.add_argument("--why", required=True, help="A few words in your own words, kept with the change for good: never the thing's own words.")
    s.add_argument("--preview", default=None, help="The fingerprint `arepo scrub-backups-preview` gave for exactly this, still matching.")
    s.add_argument("--backup", nargs="+", default=None, metavar="NAME", help="Only these backup files (default: every backup).")
    s.add_argument("--also-record", action="append", default=None, metavar="PATH", help="Also this older record kept beside the live one (named one by one).")
    s.add_argument("--bring-up-older-records", action="store_true", help="Let the scrub bring an older record named with --also-record up to the current format as it scrubs it "
                   "(after that the older Arepo can no longer open that record file). Without it, an older record is refused.")
    s.set_defaults(fn=cmd_scrub_backups)

    s = sub.add_parser("finish-take-out", help="Finish an erase that was stopped part-way: put its files back if nothing was erased, or finish the clean-up if it was.")
    _db_arg(s)
    s.set_defaults(fn=cmd_finish_take_out)

    s = sub.add_parser("bring-back", help="Bring something that is out of view back into view, on the owner's word only.")
    _db_arg(s)
    s.add_argument("item_id")
    s.add_argument("--who", required=True)
    s.add_argument("--why", required=True)
    s.set_defaults(fn=cmd_bring_back)

    s = sub.add_parser("taken-out", help="What is out of view: kind, number, when, who and why, none of its words. --show ID prints one thing's words.")
    _db_arg(s)
    s.add_argument("--show", default=None, metavar="ID", help="Print the words of one thing that is out of view (asked first, as they come back into the AI's sight).")
    s.set_defaults(fn=cmd_taken_out)

    from .evidence import STATES as EV_STATES
    from . import tables      # each table adds its own verbs (none until its part lands)
    tables.add_all_parsers(sub, _db_arg)

    s = sub.add_parser("evidence", help="The evidence-wanted list (every item by default, each with the old record's own words).")
    _db_arg(s)
    s.add_argument("--state", default="all", choices=("live", "all") + EV_STATES)
    s.set_defaults(fn=cmd_evidence)

    s = sub.add_parser("evidence-add", help="Put an item on the evidence-wanted list.")
    _db_arg(s)
    s.add_argument("--title", required=True)
    s.add_argument("--body", default=None)
    s.add_argument("--state", default="not held", choices=EV_STATES)
    s.add_argument("--coming-from", default=None, help="Who has it, or how it will be got.")
    s.add_argument("--settled-by", default=None, help="The document, page or banked entry that settles it, if it's already in the record.")
    s.add_argument("--link", action="append", help="The front(s) it supports, e.g. FR2.")
    s.add_argument("--who", required=True)
    s.set_defaults(fn=cmd_evidence_add)

    s = sub.add_parser("ruling-add", help="File a ruling: one of Andy's standing decisions about how the case is run, in its own words (in force unless --status says otherwise).")
    _db_arg(s)
    s.add_argument("--title", required=True)
    s.add_argument("--words", required=True)
    s.add_argument("--status", default="in force", choices=("in force", "superseded", "waiting on Andy"))
    s.add_argument("--ruled-on", default=None, help="When, as written.")
    s.add_argument("--source", default=None, help="Where it was made: a note, a chat, a document.")
    s.add_argument("--front", action="append", help="A front it governs, e.g. FR2.")
    s.add_argument("--came-from", default=None)
    s.add_argument("--who", required=True)
    s.set_defaults(fn=cmd_ruling_add)

    s = sub.add_parser("ruling-edit", help="Change a ruling: its words, or its status (in force, superseded, waiting on Andy). Adds a version.")
    _db_arg(s)
    s.add_argument("ruling_id")
    s.add_argument("--who", required=True)
    s.add_argument("--why", required=True)
    s.add_argument("--title", default=None)
    s.add_argument("--words", default=None)
    s.add_argument("--ruled-on", default=None)
    s.add_argument("--source", default=None)
    s.add_argument("--status", choices=("in force", "superseded", "waiting on Andy"))
    s.add_argument("--superseded-by", default=None)
    s.set_defaults(fn=cmd_ruling_edit)

    s = sub.add_parser("decision-edit", help="Change a decision owed: its question, what it holds up, its answer, or its status (open, answered, dropped).")
    _db_arg(s)
    s.add_argument("decision_id")
    s.add_argument("--who", required=True)
    s.add_argument("--why", required=True)
    s.add_argument("--question", default=None)
    s.add_argument("--blocks", default=None)
    s.add_argument("--answer", default=None)
    s.add_argument("--status", choices=("open", "answered", "dropped"))
    s.set_defaults(fn=cmd_decision_edit)

    s = sub.add_parser("labels-from-legacy", help="For a record moved in before schema 9: give each moved-in theory and evidence row the old record's own words as its label, and bring back into play the evidence rows the move marked held on a guess.")
    _db_arg(s)
    s.add_argument("--who", required=True)
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_labels_from_legacy)

    s = sub.add_parser("evidence-edit", help="Change an evidence-wanted item: its state, where it's coming from, or what settles it.")
    _db_arg(s)
    s.add_argument("item_id")
    s.add_argument("--who", required=True)
    s.add_argument("--why", required=True)
    s.add_argument("--state", choices=EV_STATES)
    s.add_argument("--coming-from", default=None)
    s.add_argument("--settled-by", default=None)
    s.add_argument("--title", default=None)
    s.add_argument("--body", default=None)
    s.add_argument("--link", action="append")
    s.set_defaults(fn=cmd_evidence_edit)

    from .drafts import KINDS as DRAFT_KINDS, STATUSES as DRAFT_STATUSES
    s = sub.add_parser("drafts", help="Drafts and filings: every motion, letter, stipulation, pleading and discovery set.")
    _db_arg(s)
    s.add_argument("--status", choices=DRAFT_STATUSES)
    s.add_argument("--front", default=None)
    s.set_defaults(fn=cmd_drafts)

    s = sub.add_parser("draft-add", help="Record a new draft or filing, with its first file (copied into the case folder if it's outside it).")
    _db_arg(s)
    s.add_argument("--title", required=True)
    s.add_argument("--kind", default="not sorted", choices=DRAFT_KINDS)
    s.add_argument("--status", default="draft", choices=DRAFT_STATUSES)
    s.add_argument("--front", default=None)
    s.add_argument("--file", default=None)
    s.add_argument("--label", default=None, help="The version's name, e.g. v1.")
    s.add_argument("--note", default=None)
    s.add_argument("--who", required=True)
    s.add_argument("--why", default="filed", help="For a paper already sent, served or filed: when.")
    s.set_defaults(fn=cmd_draft_add)

    s = sub.add_parser("draft-file", help="Record a new version of a draft as a new file (copied into the case folder if it's outside it).")
    _db_arg(s)
    s.add_argument("draft_id")
    s.add_argument("--file", required=True)
    s.add_argument("--label", default=None)
    s.add_argument("--status", choices=DRAFT_STATUSES)
    s.add_argument("--kind", choices=DRAFT_KINDS)
    s.add_argument("--front", default=None)
    s.add_argument("--title", default=None)
    s.add_argument("--note", default=None)
    s.add_argument("--who", required=True)
    s.add_argument("--why", required=True)
    s.set_defaults(fn=cmd_draft_file)

    s = sub.add_parser("draft-edit", help="Change a draft: its status (sent, served, filed; put the date in --why), kind, front, title, or which file it's about.")
    _db_arg(s)
    s.add_argument("draft_id")
    s.add_argument("--who", required=True)
    s.add_argument("--why", required=True)
    s.add_argument("--title", default=None)
    s.add_argument("--kind", choices=DRAFT_KINDS)
    s.add_argument("--front", default=None)
    s.add_argument("--status", choices=DRAFT_STATUSES)
    s.add_argument("--file-no", type=int, default=None)
    s.set_defaults(fn=cmd_draft_edit)

    s = sub.add_parser("drafts-plan", help="Write a plan (a spreadsheet) for seeding drafts from a folder of existing papers. Records nothing.")
    s.add_argument("--from", dest="src", required=True)
    s.add_argument("--out", required=True, help="The plan to write (a .csv file that doesn't exist yet).")
    s.set_defaults(fn=cmd_drafts_plan)

    s = sub.add_parser("tray", help="The intake tray: new documents waiting to be taken in, and intakes in progress.")
    _db_arg(s)
    s.set_defaults(fn=cmd_tray)

    s = sub.add_parser("intake-add", help="Put one new file in the tray. A file from outside the case folder is copied into its Inbox, never over anything.")
    _db_arg(s)
    s.add_argument("--file", required=True)
    s.add_argument("--source", default=None, help="Where it came from, e.g. 'emailed by opposing counsel 10 Nov 2026'.")
    s.add_argument("--who", required=True)
    s.set_defaults(fn=cmd_intake_add)

    s = sub.add_parser("arrive", help="Put anything that has arrived in the tray as a PDF: an email (.eml) and its attachments, a web page, a text or data file, a recording with its transcript. The original is kept.")
    _db_arg(s)
    s.add_argument("--file", required=True)
    s.add_argument("--source", default=None, help="Where it came from.")
    s.add_argument("--transcript", default=None, help="For a recording: a text file of its words.")
    s.add_argument("--transcribed-by", default=None, help="For a recording: who or what made the transcript.")
    s.add_argument("--who", required=True)
    s.add_argument("--pictures", action="store_true", help="also make a document of each picture inside an email. Without it a picture "
                   "inside an email stays on file beside the email and is not made a document")
    s.set_defaults(fn=cmd_arrive)

    s = sub.add_parser("intake-start", help="Start taking in a document from the tray: what it really is, and a stamp for each page.")
    _db_arg(s)
    s.add_argument("doc_id")
    s.add_argument("--who", required=True)
    s.set_defaults(fn=cmd_intake_start)

    s = sub.add_parser("intake-status", help="Where an intake stands, page by page, with its check lines.")
    _db_arg(s)
    s.add_argument("doc_id")
    s.set_defaults(fn=cmd_intake_status)

    s = sub.add_parser("mark-read", help="A person's own reading of a contested mark, from its close-up (the second reading of a load-bearing mark).")
    _db_arg(s)
    s.add_argument("stamp")
    s.add_argument("--reading", required=True)
    s.add_argument("--who", required=True)
    s.add_argument("--load-bearing", action="store_true")
    s.add_argument("--independent", action="store_true", help="This is the second, independent reading.")
    s.set_defaults(fn=cmd_mark_read)

    s = sub.add_parser("mark-resolve", help="Andy's decision on which of two differing readings of a load-bearing mark stands, after comparing it with another instance of the mark (the third source). The other reading is marked withdrawn.")
    _db_arg(s)
    s.add_argument("stamp")
    s.add_argument("--keep", required=True, choices=("primary", "independent"))
    s.add_argument("--how", required=True, help="The other instance of the mark, and how the two were compared.")
    s.add_argument("--who", required=True)
    s.set_defaults(fn=cmd_mark_resolve)

    s = sub.add_parser("mark-candidates", help="The third source: pages elsewhere in the record whose looks record the same kind of mark as a contested one.")
    _db_arg(s)
    s.add_argument("stamp")
    s.set_defaults(fn=cmd_mark_candidates)

    s = sub.add_parser("mark-compare", help="The third source: measure a contested mark against another instance of it (ink boxes, shapes, ink counts, best overlap).")
    _db_arg(s)
    s.add_argument("stamp", help="The page with the contested mark.")
    s.add_argument("--with", dest="other", required=True, help="The page with the other instance.")
    s.add_argument("--box", default=None, help="The other mark's box: left,top,right,bottom as shares of the page (leave out to see the page small first).")
    s.add_argument("--who", required=True)
    s.set_defaults(fn=cmd_mark_compare)

    s = sub.add_parser("intake-done", help="Finish taking in a document once every page is done: it joins the record, and what it may bear on is listed. "
                                           "With --kind and --title it is filed out of the Inbox in the same step (see file-away).")
    _db_arg(s)
    s.add_argument("doc_id")
    s.add_argument("--kind", default=None, help="court, letters, evidence or other: where it is filed.")
    s.add_argument("--title", default=None, help="A plain title for the file name.")
    s.add_argument("--date", default=None, help="The document's own date, YYYY-MM-DD (leave out to use the day it was added).")
    s.add_argument("--who", required=True)
    s.set_defaults(fn=cmd_intake_done)

    s = sub.add_parser("file-away", help="File a document intake has finished out of the Inbox into Filed/<kind>/ under a clear name: "
                                         "moved, never copied or written over, its fingerprint checked, the record and its log told in one go.")
    _db_arg(s)
    s.add_argument("doc_id", nargs="?")
    s.add_argument("--finish-interrupted", action="store_true", help="Put right a filing that was cut short (a kill, a power cut): "
                   "the files are put back where they were, the record is not changed. No document is needed. Prints what it did.")
    s.add_argument("--kind", help="court, letters, evidence or other.")
    s.add_argument("--title", help="A plain title for the file name: what the document is, in a few words.")
    s.add_argument("--date", default=None, help="The document's own date, YYYY-MM-DD (leave out to use the day it was added).")
    s.add_argument("--who")
    s.set_defaults(fn=cmd_file_away)

    s = sub.add_parser("arrive-inbox", help="Put everything waiting in the case folder's Inbox in the tray in one go, with no AI: each file "
                                            "as 'arrive' does it. A report of every file is saved in Outputs/. Exits 1 if it stopped early.")
    _db_arg(s)
    s.add_argument("--who", required=True)
    s.add_argument("--source", default=None, help="Where they came from (default: found in the Inbox and put in the tray by this command).")
    s.add_argument("--limit", type=int, default=None, help="Try only this many files; run it again for the rest.")
    s.add_argument("--retry", action="store_true", help="Try again the files that failed on an earlier run (they are otherwise left until they change).")
    s.add_argument("--dry-run", action="store_true", help="Read every file and say what a real run would do, with counts; change nothing and write no report.")
    s.add_argument("--folders", action="store_true", help="also take files inside folders in the Inbox. Without it only files loose at "
                   "the top of the Inbox are taken, and every folder there is left alone")
    s.add_argument("--hold", metavar="CSVFILE", default=None, help="A match report (csv with the columns 'file', 'grade' and 'candidate documents'). "
                   "Every file it grades 'strong' is not tried and is left in the Inbox; the others are tried and their grade is said in the report.")
    s.add_argument("--pictures", action="store_true", help="also make a document of each picture inside an email. Without it a picture "
                   "inside an email stays on file beside the email and is not made a document")
    s.add_argument("--json", action="store_true", help="print the whole result as one JSON object (counts, a row for each file, the report's name) and nothing else; for a program to read")
    s.set_defaults(fn=cmd_arrive_inbox)

    s = sub.add_parser("email-headers", help="What one email's own file says about its delivery (servers, sender checks, who it answers), as the "
                                             "file claims it, not as fact. Reads only.")
    _db_arg(s)
    s.add_argument("doc_id", help="The email's page, e.g. DOC0412.")
    s.set_defaults(fn=cmd_email_headers)

    s = sub.add_parser("email-thread", help="The conversation an email is in, linked only by the ids in the headers of emails in the record. Reads only.")
    _db_arg(s)
    s.add_argument("doc_id", help="Any email's page in the conversation, e.g. DOC0412.")
    s.add_argument("--offset", type=int, default=0, help="Carry on from this email (200 are shown at a time).")
    s.set_defaults(fn=cmd_email_thread)

    s = sub.add_parser("email-headers-preview", help="What email-headers-backfill would do, as counts and document numbers only. Reads only; names no header.")
    _db_arg(s)
    s.add_argument("--batch", type=int, default=200, help="Arrival lines read at a time.")
    s.add_argument("--limit", type=int, default=None, help="Count only this many emails that would be written.")
    s.add_argument("--after-seq", type=int, default=0, help="Start after this arrival's log number.")
    s.set_defaults(fn=cmd_email_headers_preview)

    s = sub.add_parser("email-headers-backfill", help="Record the delivery details of emails already in the record, from the original kept beside each, "
                                                      "one email at a time. Changes the record: asked on a card each time. Prints counts and document "
                                                      "numbers only. Exits 1 if it stopped (busy) or any email failed.")
    _db_arg(s)
    s.add_argument("--who", required=True, help="The name this step goes under, written on every line it adds.")
    s.add_argument("--batch", type=int, default=200, help="Arrival lines read at a time.")
    s.add_argument("--limit", type=int, default=None, help="Write only this many emails; run it again for the rest.")
    s.add_argument("--after-seq", type=int, default=0, help="Start after this arrival's log number.")
    s.set_defaults(fn=cmd_email_headers_backfill)

    s = sub.add_parser("intake-by-machine", help="Take in everything waiting in the tray by machine, with no AI and nobody looking at a page "
                                                 "(Andy's rule, 18 November 2026: text in the record, not images): each document is started, each page "
                                                 "rendered, looked at as a machine's look, read and compared, and the document finished and filed out of the "
                                                 "Inbox. A report of every document is saved in Outputs/. Exits 1 if it stopped early.")
    _db_arg(s)
    s.add_argument("--who", default=None, help="The name this step goes under, written on every step in the log (default: 'intake-by-machine (no AI, R120)'). "
                   "Its own part-way intakes are the ones started under this exact name.")
    s.add_argument("--limit", type=int, default=None, help="Take in only this many documents; run it again for the rest.")
    s.add_argument("--retry", action="store_true", help="Try again the documents that failed on an earlier run (they are otherwise left until they change).")
    s.add_argument("--dry-run", action="store_true", help="Say what a real run would do, with counts; change nothing and write no report.")
    s.add_argument("--pictures", action="store_true", help="also take in a picture that came attached to an email. Without it such a picture "
                   "is left waiting in the tray and not taken in")
    s.add_argument("--json", action="store_true", help="print the whole result as one JSON object (counts, a row for each document, the report's name) and nothing else; for a program to read")
    s.set_defaults(fn=cmd_intake_by_machine)

    s = sub.add_parser("match-inbox-mail", help="Say which emails waiting in the Inbox the record may already hold in another form (a printout, "
                                                "an export), by subject and day. Reads only; no AI. A report is saved in Outputs/.")
    _db_arg(s)
    s.add_argument("--folders", action="store_true", help="also look at emails inside folders in the Inbox (default: only those loose at the top)")
    s.add_argument("--no-report", action="store_true", help="print the counts only; save no report")
    s.set_defaults(fn=cmd_match_inbox_mail)

    s = sub.add_parser("inbox-left", help="What's still in the case folder's Inbox, by record document, with the files the record doesn't know "
                                          "and the delivery folders left there. Names only. Reads only.")
    _db_arg(s)
    s.set_defaults(fn=cmd_inbox_left)

    s = sub.add_parser("drafts-seed", help="Record drafts from a plan made by drafts-plan and filled in by a person. All or nothing.")
    _db_arg(s)
    s.add_argument("--plan", required=True)
    s.add_argument("--who", required=True)
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_drafts_seed)

    s = sub.add_parser("notes-from-legacy", help="Move the old timeline's next actions, standing items and theory bank onto the workbench, word for word (move-in does this and the lanes).")
    _db_arg(s)
    s.add_argument("--who", required=True)
    s.add_argument("--section", action="append", help="Only this kept section (e.g. part-4-4e). Repeat as needed. Default: every next-actions, standing and theory section. Strategy by front and the held vs not-held ledger move into their lanes with move-in.")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_notes_from_legacy)

    s = sub.add_parser("settle", help="A person settles their own account from a memory or observation note. It goes into the record, kept as written.")
    _db_arg(s)
    s.add_argument("note_id")
    s.add_argument("--who", required=True, help="The person settling it.")
    s.add_argument("--given-by", default=None, help="Whose account it is, if not the person settling it.")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--text", help="The words to settle, if not the note's current words.")
    g.add_argument("--text-file")
    s.add_argument("--replaces", default=None, help="A statement this one corrects, e.g. ST2.")
    s.add_argument("--note", default="")
    s.set_defaults(fn=cmd_settle)

    s = sub.add_parser("progress", help="What's moved since the last progress update: what entered the record, what's waiting, which fronts moved, what's new or stalled, and the clocks coming up. Moves the bookmark to now.")
    _db_arg(s)
    s.add_argument("--who", default="", help="Who it's given to (signs the bookmark).")
    s.add_argument("--no-mark", action="store_true", help="Look without moving the bookmark.")
    s.add_argument("--clock-days", type=int, default=21)
    s.add_argument("--stalled-days", type=int, default=21)
    s.add_argument("--memories", action="store_true")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_progress)

    s = sub.add_parser("register", help="The open register and its footer: arrivals, unsent drafts, live defects, the next clock, and what's with you.")
    _db_arg(s)
    s.add_argument("--clock-days", type=int, default=14)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_register)

    s = sub.add_parser("clocks", help="The clocks as written; with --within N, those falling due in the next N days, in both time zones.")
    _db_arg(s)
    s.add_argument("--within", type=int, default=None)
    s.set_defaults(fn=cmd_clocks)

    s = sub.add_parser("meaning", help="Meaning search beside the record: a copy of what word search holds, kept by LanceDB, so a question "
                                       "in your own words finds the page. setup, rerank, build, describe, sync, status, off.")
    ms = s.add_subparsers(dest="what", required=True)
    for what, text in (("setup", "Switch it on for this case and say where its embedding model is. Builds nothing."),
                       ("build", "Throw the index away and make it again from the record."),
                       ("describe", "Page descriptions: --import a JSON-lines file of them, --export them, or --todo list the pages that have none."),
                       ("sync", "Bring the index up to date with the record."),
                       ("rerank", "Set (or with --off remove) a second model that re-orders the top results. Checked with one live call first."),
                       ("status", "Whether it is on, and whether the index is up to date and clean."),
                       ("off", "Switch it off. Search goes back to exact words; the index folder is left.")):
        m = ms.add_parser(what, help=text)
        _db_arg(m)
        if what in ("setup", "off", "rerank"):
            m.add_argument("--who", default="")
        if what == "describe":
            m.add_argument("--import", dest="import_file", default=None, metavar="FILE", help="JSON lines of {key, ctx, sha1}; changes the index only.")
            m.add_argument("--export", dest="export_file", default=None, metavar="FILE", help="Write every description as {key, ctx, sha1}. Won't overwrite a file.")
            m.add_argument("--todo", dest="todo_file", default=None, metavar="FILE", help="Write the passages with no description, for a describing job. Won't overwrite a file.")
            m.add_argument("--kind", default="ocr", help="With --todo: which kind of passage (default ocr, the machine-read pages).")
        if what == "rerank":
            m.add_argument("--base-url", default=None, help="An address with /rerank under it, e.g. http://127.0.0.1:11438/v1")
            m.add_argument("--model", default=None)
            m.add_argument("--top", type=int, default=30, help="How many of the best results it looks again at (1-100).")
            m.add_argument("--chars", type=int, default=2000, help="How much of each passage it reads (200-8000).")
            m.add_argument("--off", action="store_true", help="Remove the reranker.")
        if what == "setup":
            m.add_argument("--base-url", required=True, help="An OpenAI-compatible embeddings address, e.g. http://127.0.0.1:11436/v1")
            m.add_argument("--model", required=True)
            m.add_argument("--dir", default=None, help="The folder the index lives in. Left out: beside the case database.")
            m.add_argument("--query-prefix", default="", help="An instruction some models want in front of each question (\\n for a new line).")
        m.set_defaults(fn=cmd_meaning)

    s = sub.add_parser("setting", help="See or change a case setting. notes_filing: 'file and tell' (the AI files notes and tells you) or 'ask first'.")
    _db_arg(s)
    s.add_argument("--name", required=True)
    s.add_argument("--value", default=None)
    s.add_argument("--who", default="")
    s.set_defaults(fn=cmd_setting)

    s = sub.add_parser("verify-backup", help="Prove backups without changing anything: each matches its fingerprint file, opens whole, "
                                             "checks clean, and its log is the live record's own beginning.")
    _db_arg(s)
    s.add_argument("backups", nargs="+", help="Backup files (.db, or .db.gz as the nightly job makes them).")
    s.set_defaults(fn=cmd_verify_backup)

    s = sub.add_parser("waiting", help="Everything waiting on you, in plain words, numbered: proposals to tick, questions to answer, rulings, marks, open items and evidence. Reads only.")
    _db_arg(s)
    s.set_defaults(fn=cmd_waiting)

    s = sub.add_parser("report", help="Write a report from the record into a new dated file in the case folder's Outputs folder: 'waiting on you' or 'open register'.")
    _db_arg(s)
    s.add_argument("what", choices=("waiting on you", "open register"))
    s.add_argument("--who", required=True)
    s.set_defaults(fn=cmd_report)

    s = sub.add_parser("answer", help="Your yes and no, by number, against a 'waiting on you' list Arepo wrote: proposals ticked in or rejected, rulings put in force, evidence marked held. All of it or none.")
    _db_arg(s)
    s.add_argument("--list", required=True, help="The list's file (its name in Outputs is enough).")
    s.add_argument("--yes", default=None, help="The numbers you said yes to, e.g. 1-40,43.")
    s.add_argument("--no", default=None, help="The numbers you said no to.")
    s.add_argument("--who", required=True)
    s.add_argument("--note", default=None, help="A note kept with each decision.")
    s.set_defaults(fn=cmd_answer)

    s = sub.add_parser("proposals", help="List proposals: facts, clocks, letters and contradictions waiting for a tick (or decided).")
    _db_arg(s)
    s.add_argument("--status", default="pending", choices=["pending", "accepted", "rejected"])
    s.add_argument("--kind", default=None, choices=["fact", "clock", "letter", "contradiction"])
    s.set_defaults(fn=cmd_proposals)

    for name, accept in (("accept", True), ("reject", False)):
        s = sub.add_parser(name, help=f"{name.title()} a proposal (a person's tick).")
        _db_arg(s)
        s.add_argument("proposal_id", nargs="+", help="One proposal, or several: all are decided, or none.")
        s.add_argument("--who", required=True, help="The person making the decision.")
        s.add_argument("--note", default="")
        s.set_defaults(fn=lambda a, accept=accept: cmd_decide(a, accept))

    s = sub.add_parser("plug", help="Run the plug so an AI can work the case.")
    _db_arg(s)
    s.add_argument("--transport", default="stdio", choices=["stdio", "streamable-http"])
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--court-case-id", default=None, help="The court portal's case id (digits), for the court_docket tool. Without it that tool says no case is set.")
    s.set_defaults(fn=cmd_plug)

    a = p.parse_args(argv)
    try:
        return a.fn(a)
    except ArepoError as e:
        print(f"Stopped: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
