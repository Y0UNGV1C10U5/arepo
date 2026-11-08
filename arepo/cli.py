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


def cmd_check(a):
    from .check import run_check
    con = connect(a.db)
    text, blocking, summ = run_check(con)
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
    obj = open_any(con, a.id)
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

    s = sub.add_parser("check", help="Check the whole record. No AI involved.")
    s.add_argument("--db", required=True)
    s.add_argument("--json", action="store_true", help="Print the counts as JSON instead of the plain-English report.")
    s.set_defaults(fn=cmd_check)

    s = sub.add_parser("search", help="Find things. Results are pointers, not reads.")
    s.add_argument("--db", required=True)
    s.add_argument("query")
    s.add_argument("--kind", action="append", choices=["fact", "bank", "correspondence", "contradiction", "legacy"])
    s.add_argument("--limit", type=int, default=20)
    s.set_defaults(fn=cmd_search)

    s = sub.add_parser("open", help="Open anything by its id: a fact (F0001), a page stamp, a banked entry (S6.13), a letter (C1), a contradiction (D1), a clock (K1).")
    s.add_argument("--db", required=True)
    s.add_argument("id")
    s.set_defaults(fn=cmd_open)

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
