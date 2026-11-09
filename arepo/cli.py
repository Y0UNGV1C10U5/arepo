"""The command line. Every message is plain English; errors say what happened and what to do next."""
from __future__ import annotations

import argparse
import json
import sys

from . import __version__
from .db import ArepoError, audit, connect, now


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
    hits = search(con, a.query, kinds=a.kind or None, limit=a.limit)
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
    rows = con.execute("SELECT * FROM proposals WHERE status = ? ORDER BY proposed_at", (a.status,)).fetchall()
    if not rows:
        print(f"No {a.status} proposals.")
        return 0
    for r in rows:
        p = json.loads(r["payload_json"])
        print(f"{r['proposal_id']}  {r['proposed_at']}  by {r['proposed_by']}")
        print(f"    {p.get('date_text', '')} — {p.get('title', '')}")
        if p.get("sources"):
            print(f"    cites: {', '.join(p['sources'])}")
    return 0


def cmd_decide(a, accept: bool):
    from .record import decide_proposal
    con = connect(a.db)
    result = decide_proposal(con, a.proposal_id, accept=accept, who=a.who, note=a.note)
    con.commit()
    print(result)
    return 0


def cmd_plug(a):
    from .plug import serve
    serve(a.db, transport=a.transport, host=a.host, port=a.port)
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
    res = list_notes(con, a.kind, a.status, a.limit, 0)
    if not res["notes"]:
        print("No working notes like that." if (a.kind or a.status) else "No working notes yet.")
        return 0
    for n in res["notes"]:
        print(f"{n['note_id']:>6}  [{n['kind']}, {n['status']}]  {n['title'][:90]}")
    print(f"({len(res['notes'])} of {res['total']}, most recently changed first. Working notes are thinking, not part of the record. "
          "'arepo open N12' reads one.)")
    return 0


def cmd_note_add(a):
    from .notes import add_note
    con = connect(a.db)
    nid = add_note(con, kind=a.kind, title=a.title, body=_text(a.body, a.body_file), who=a.who, came_from=a.came_from,
                   jogged_by=a.jogged_by, links=a.link or [])
    print(f"Filed {nid} ({a.kind}) on the workbench.")
    return 0


def cmd_note_edit(a):
    from .notes import update_note
    con = connect(a.db)
    res = update_note(con, a.note_id, who=a.who, why=a.why, title=a.title, body=_text(a.body, a.body_file), status=a.status,
                      kind=a.kind, came_from=a.came_from, jogged_by=a.jogged_by, add_links=a.link or [])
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


CASE_SETTINGS = {"notes_filing": ("file and tell", "ask first")}


def cmd_setting(a):
    from .db import begin_write
    if a.name not in CASE_SETTINGS:
        raise ArepoError(f"There's no setting called {a.name}. Settings: {', '.join(CASE_SETTINGS)}.")
    con = connect(a.db)
    row = con.execute("SELECT case_id, settings_json FROM cases LIMIT 1").fetchone()
    s = json.loads(row["settings_json"] or "{}")
    if a.value is None:
        print(f"{a.name}: {s.get(a.name) or 'not set'} (choices: {', '.join(CASE_SETTINGS[a.name])})")
        return 0
    if a.value not in CASE_SETTINGS[a.name]:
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


def main(argv=None):
    p = argparse.ArgumentParser(prog="arepo", description="Arepo: a case record where every fact is pinned to the page that proves it.")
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
    s.add_argument("--db", required=True)
    s.add_argument("--bank", required=True, help="The OCR bank file (markdown with '## FILE:' and '### … — PAGE n' headings).")
    s.add_argument("--actor", default="importer")
    s.set_defaults(fn=cmd_import_ocr)

    s = sub.add_parser("receive", help="Take in a backup or delivery folder: match every file, copy in what's missing, write a manifest.")
    s.add_argument("--db", required=True)
    s.add_argument("--from", dest="src", required=True, help="The delivery folder. It is only read, never changed.")
    s.add_argument("--case-folder", required=True, help="The case folder. Nothing already in it is touched.")
    s.add_argument("--batch", required=True, help="A name for this delivery, e.g. 'HILLSIDE BACKUP 2026-11-09'.")
    s.add_argument("--keep-in", required=True, help="New folder inside the case folder for the files copied in, e.g. 'Inbox/HILLSIDE BACKUP 2026-11-09'.")
    s.add_argument("--leave", action="append", help="A file-name pattern to leave where it is (another matter), e.g. 'QLDHEALTH_*'. Repeat as needed.")
    s.add_argument("--who", default="importer")
    s.add_argument("--dry-run", action="store_true", help="Show what would happen without copying or recording anything.")
    s.set_defaults(fn=cmd_receive)

    s = sub.add_parser("items", help="List the open items: things that need a person.")
    s.add_argument("--db", required=True)
    s.add_argument("--status", default="open", choices=["open", "closed", "all"])
    s.set_defaults(fn=cmd_items)

    s = sub.add_parser("item-add", help="Raise an open item.")
    s.add_argument("--db", required=True)
    s.add_argument("--who", required=True)
    s.add_argument("--area", default="")
    s.add_argument("text")
    s.set_defaults(fn=cmd_item_add)

    s = sub.add_parser("item-close", help="Close an open item.")
    s.add_argument("--db", required=True)
    s.add_argument("item_id")
    s.add_argument("--who", required=True)
    s.add_argument("--note", default="")
    s.set_defaults(fn=cmd_item_close)

    s = sub.add_parser("check", help="Check the whole record, including every file it holds. No AI involved.")
    s.add_argument("--db", required=True)
    s.add_argument("--json", action="store_true", help="Print the counts as JSON instead of the plain-English report.")
    s.add_argument("--no-files", action="store_true", help="Skip re-fingerprinting the files on disk (quicker).")
    s.set_defaults(fn=cmd_check)

    s = sub.add_parser("confirm", help="Sign off that a document found by name is the right file. With no ids (or --list), lists what's waiting.")
    s.add_argument("--db", required=True)
    s.add_argument("doc_ids", nargs="*", help="Document ids, e.g. DOC0024.")
    s.add_argument("--list", action="store_true", help="List the documents waiting to be confirmed.")
    s.add_argument("--all", action="store_true", help="Confirm every document on the list (only after checking them).")
    s.add_argument("--by-content", action="store_true", help="Compare each file's words with the record's own text and confirm the clear matches.")
    s.add_argument("--dry-run", action="store_true", help="With --by-content: show what would be confirmed, change nothing.")
    s.add_argument("--who", default="", help="The person confirming. Required to confirm.")
    s.add_argument("--note", default="")
    s.set_defaults(fn=cmd_confirm)

    s = sub.add_parser("finish-intake", help="Finish an intake whose record was written but whose files weren't moved into place.")
    s.add_argument("--db", required=True)
    s.add_argument("--batch", required=True)
    s.add_argument("--who", default="arepo")
    s.set_defaults(fn=cmd_finish_intake)

    s = sub.add_parser("migrate", help="Bring a database made by the previous Arepo up to date, in place. Nothing is lost.")
    s.add_argument("--db", required=True)
    s.add_argument("--who", default="arepo")
    s.set_defaults(fn=cmd_migrate)

    s = sub.add_parser("backup", help="Make a whole, consistent copy of a case database, safe while it's in use.")
    s.add_argument("--db", required=True)
    s.add_argument("--to", required=True, help="The new file to write. It must not exist yet.")
    s.set_defaults(fn=cmd_backup)

    s = sub.add_parser("search", help="Find things. Results are pointers, not reads.")
    s.add_argument("--db", required=True)
    s.add_argument("query")
    s.add_argument("--kind", action="append", choices=["fact", "bank", "ocr", "correspondence", "contradiction", "legacy", "note", "statement"])
    s.add_argument("--limit", type=int, default=20)
    s.set_defaults(fn=cmd_search)

    s = sub.add_parser("open", help="Open anything by its id: a fact (F0001), a page stamp, a banked entry (S6.13), a letter (C1), a contradiction (D1), a clock (K1), a working note (N12) or a settled statement (ST3).")
    s.add_argument("--db", required=True)
    s.add_argument("id")
    s.add_argument("--history", action="store_true", help="For a working note: show the words of every earlier version too.")
    s.set_defaults(fn=cmd_open)

    from .notes import KINDS, STATUSES
    s = sub.add_parser("notes", help="List the working notes on the workbench, most recently changed first.")
    s.add_argument("--db", required=True)
    s.add_argument("--kind", choices=KINDS)
    s.add_argument("--status", choices=STATUSES)
    s.add_argument("--limit", type=int, default=100)
    s.set_defaults(fn=cmd_notes)

    s = sub.add_parser("note-add", help="File a working note: strategy, a theory, an idea, a lead, a memory, an observation, a decision, a next step, a standing item or a summary.")
    s.add_argument("--db", required=True)
    s.add_argument("--kind", required=True, choices=KINDS)
    s.add_argument("--title", required=True)
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--body", help="The words of the note.")
    g.add_argument("--body-file", help="A text file holding the words of the note.")
    s.add_argument("--who", required=True)
    s.add_argument("--came-from", default=None, help="Where it came from, e.g. 'call with the mediator, 9 Nov'.")
    s.add_argument("--jogged-by", default=None, help="For a memory: what brought it back, e.g. a page stamp.")
    s.add_argument("--link", action="append", help="An id the note relates to (page, fact, letter, statement, note). Repeat as needed.")
    s.set_defaults(fn=cmd_note_add)

    s = sub.add_parser("note-edit", help="Change a working note. Adds a version; every earlier version is kept.")
    s.add_argument("--db", required=True)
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
    s.set_defaults(fn=cmd_note_edit)

    s = sub.add_parser("notes-from-legacy", help="Move the old timeline's next actions, standing items, strategy and theory bank onto the workbench, word for word.")
    s.add_argument("--db", required=True)
    s.add_argument("--who", required=True)
    s.add_argument("--section", action="append", help="Only this kept section (e.g. part-4-4d). Repeat as needed. Default: every next-actions, standing, strategy and theory section.")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_notes_from_legacy)

    s = sub.add_parser("settle", help="A person settles their own account from a memory or observation note. It goes into the record, kept as written.")
    s.add_argument("--db", required=True)
    s.add_argument("note_id")
    s.add_argument("--who", required=True, help="The person settling it.")
    s.add_argument("--given-by", default=None, help="Whose account it is, if not the person settling it.")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--text", help="The words to settle, if not the note's current words.")
    g.add_argument("--text-file")
    s.add_argument("--replaces", default=None, help="A statement this one corrects, e.g. ST2.")
    s.add_argument("--note", default="")
    s.set_defaults(fn=cmd_settle)

    s = sub.add_parser("setting", help="See or change a case setting. notes_filing: 'file and tell' (the AI files notes and tells you) or 'ask first'.")
    s.add_argument("--db", required=True)
    s.add_argument("--name", required=True)
    s.add_argument("--value", default=None)
    s.add_argument("--who", default="")
    s.set_defaults(fn=cmd_setting)

    s = sub.add_parser("proposals", help="List proposals.")
    s.add_argument("--db", required=True)
    s.add_argument("--status", default="pending", choices=["pending", "accepted", "rejected"])
    s.set_defaults(fn=cmd_proposals)

    for name, accept in (("accept", True), ("reject", False)):
        s = sub.add_parser(name, help=f"{name.title()} a proposal (a person's tick).")
        s.add_argument("--db", required=True)
        s.add_argument("proposal_id")
        s.add_argument("--who", required=True, help="The person making the decision.")
        s.add_argument("--note", default="")
        s.set_defaults(fn=lambda a, accept=accept: cmd_decide(a, accept))

    s = sub.add_parser("plug", help="Run the plug so an AI can work the case.")
    s.add_argument("--db", required=True)
    s.add_argument("--transport", default="stdio", choices=["stdio", "streamable-http"])
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.set_defaults(fn=cmd_plug)

    a = p.parse_args(argv)
    try:
        return a.fn(a)
    except ArepoError as e:
        print(f"Stopped: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
