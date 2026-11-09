"""The plug: an MCP server that lets any AI work one case. It can look, propose facts, and keep the workbench (working notes).
It can never change the record: facts and settled statements only ever come from a person's tick."""
from __future__ import annotations

import json
from typing import Optional

from mcp.server.mcpserver import MCPServer

from . import notes as wb
from . import record
from .check import run_check
from .db import ArepoError, connect, get_meta
from .search import search as _search

RULES = """You are connected to an Arepo case record and its workbench. Rules of engagement:
1. A search result is never a read. It is a pointer. Before you say what a document, page, fact, note or statement says, open it.
2. A banked entry can be long. open_bank returns it in parts; keep calling with start_char=next_start until next_start is empty. Only then has it been read in full.
3. Facts marked 'imported' were carried over from the old record and haven't been re-ticked yet. Say so when you rely on one.
4. You cannot change the record. To add a fact, use propose_fact with at least one source: a page stamp, a banked entry, a letter or a settled statement. A person ticks it in or out. The plug keeps track of what you've read: a proposal can only cite pages you've opened, banked entries you've read to the end, letters you've listed and statements you've opened.
5. Cite what you rely on by its id: fact (F0001), page stamp (HILL000123), banked entry (S6.13 or P6.13.2), machine-read OCR text (O0012.3), letter (C12), contradiction (D4), settled statement (ST3), working note (N12).
6. Banked text from the appendix is word for word. OCR text (ids starting with O) is machine-read: use it to find things, and say so when you quote it.
7. Write to the person in plain English.

The workbench (working notes):
8. Working notes hold strategy, theories, loose ideas, leads to chase, memories as they come back, observations, decisions and their reasons, next steps, standing items and summaries. A note is thinking, never a fact and never evidence: don't present one as a fact, and never cite one as a fact's source.
9. Watch the conversation for workbench material and capture it yourself; the person won't always flag it. Much of the best material is your own summary of how things developed: a theory taking shape, a change of strategy and why, a lead worth chasing, a decision and its reasons, something noticed in a document, a memory the person mentions, a next step. {filing}
10. When a thread of work wraps up or the subject changes, file a short summary note (kind 'summary') of what moved: what was worked out, what changed and why, and what's still open. Link the notes, facts and pages it touches.
11. At the start of a session, call list_notes for open and working strategy, leads, decisions and next steps, so you pick up where things were left.
12. When a note changes, update it with update_note instead of filing a new one, and say why: every version is kept. Notes are never deleted; a lead that goes nowhere is marked 'dead end'.
13. A memory note is the person's own recollection. Keep their words, don't make it firmer than they said it, and put what brought it back in jogged_by (the page or letter they were reading). Memories come back in pieces as the person reads: add to the note as more comes back. A memory goes into the record only when the person settles it themselves. You can't settle one, and you never push them to.
14. A lead that pans out: propose the fact with its real source and say which note it came from. Once the fact is ticked in, mark the note 'in record' and link the fact."""

FILING = {
    "file and tell": "File notes as you go with add_note without asking first, and tell the person in one line what you filed (its id and kind) so they can correct it.",
    "ask first": "Before filing a note, ask the person in one line (for example 'File that as a theory?') and file it only on a yes.",
}
DEFAULT_FILING = "ask first"


def instructions(settings: dict) -> str:
    return RULES.format(filing=FILING.get(settings.get("notes_filing"), FILING[DEFAULT_FILING]))


INSTRUCTIONS = instructions({})


class ReadLog:
    """What this plug session has actually read. A proposal may only cite what was read: a page opened, a banked entry
    read from its first character to its last, a letter seen in the register, a settled statement opened."""

    def __init__(self):
        self.progress, self.full, self.pages, self.letters, self.statements = {}, set(), set(), set(), set()

    def saw_bank(self, res: dict) -> None:
        bid = res["bank_id"]
        reached = self.progress.get(bid, 0)
        if res["start_char"] <= reached:
            reached = max(reached, res["end_char"])
        self.progress[bid] = reached
        if reached >= res["total_chars"]:
            self.full.add(bid)

    def saw_page(self, res: dict) -> None:
        self.pages.add(res["stamp"])

    def saw_letters(self, rows) -> None:
        self.letters.update(r["corr_id"] for r in rows)

    def saw_statement(self, res: dict) -> None:
        self.statements.add(res["statement_id"])

    def unread(self, con, sources) -> list:
        out = []
        for s in sources:
            if con.execute("SELECT 1 FROM bank WHERE bank_id = ?", (s,)).fetchone():
                if s not in self.full:
                    out.append(f"{s} (read it to the end with open_bank)")
            elif con.execute("SELECT 1 FROM pages WHERE stamp = ?", (s,)).fetchone():
                if s not in self.pages:
                    out.append(f"{s} (open it with open_page)")
            elif con.execute("SELECT 1 FROM correspondence WHERE corr_id = ?", (s,)).fetchone():
                if s not in self.letters:
                    out.append(f"{s} (see it with correspondence)")
            elif con.execute("SELECT 1 FROM statements WHERE statement_id = ?", (s,)).fetchone():
                if s not in self.statements:
                    out.append(f"{s} (open it with open_statement)")
        return out


def build_server(db_path: str) -> MCPServer:
    con0 = connect(db_path)
    info = record.case_info(con0)
    settings = json.loads(con0.execute("SELECT settings_json FROM cases LIMIT 1").fetchone()[0] or "{}")
    con0.close()
    server = MCPServer(name=f"arepo-{info['case_id']}", title=f"Arepo · {info['title']}", instructions=instructions(settings), version="0.4.0")
    log = ReadLog()

    def run(fn):
        con = connect(db_path)
        try:
            result = fn(con)
            return {"case": info["title"], "schema_version": get_meta(con, "schema_version"), "result": result}
        except ArepoError as e:
            return {"case": info["title"], "error": str(e)}
        finally:
            con.close()

    @server.tool(description="What this case is, how big the record and the workbench are, and how much of the record is still provisional.")
    def case_info() -> dict:
        return run(record.case_info)

    @server.tool(description="Find facts, banked text, machine-read OCR pages, letters, contradictions, old-timeline sections, working notes or settled statements. Results are pointers, not reads: open what you need. kinds: any of fact, bank, ocr, correspondence, contradiction, legacy, note, statement.")
    def search(query: str, kinds: Optional[list[str]] = None, limit: int = 20) -> dict:
        return run(lambda con: _search(con, query, kinds=kinds, limit=limit))

    @server.tool(description="Read one fact in full, with every source it cites and whether each source exists in the record.")
    def open_fact(fact_id: str) -> dict:
        return run(lambda con: record.open_fact(con, fact_id))

    @server.tool(description="Read a banked entry: a section (S6.13), a block inside it (S6.13/B2), a pinpoint (P6.13.2), or machine-read OCR text for a whole file (O0012) or one page (O0012.3). Long entries come in parts; keep calling with start_char=next_start until next_start is empty.")
    def open_bank(bank_id: str, start_char: int = 0, max_chars: int = 20000) -> dict:
        out = run(lambda con: record.open_bank(con, bank_id, start_char, max_chars))
        if "result" in out:
            log.saw_bank(out["result"])
        return out

    @server.tool(description="Open a page by its stamp (HILL000123) or as 'file name page 3': the document, every look anyone has had at it, and where its words are banked.")
    def open_page(page: str) -> dict:
        out = run(lambda con: record.open_page(con, page))
        if "result" in out:
            log.saw_page(out["result"])
        return out

    @server.tool(description="List facts in date order (titles only). Filter by dates (YYYY-MM-DD), category, tier (record, testimony, inference, analysis, computed, fact, untagged) or status (imported, approved).")
    def timeline(date_from: Optional[str] = None, date_to: Optional[str] = None, category: Optional[str] = None,
                 tier: Optional[str] = None, status: Optional[str] = None, limit: int = 100, offset: int = 0) -> dict:
        return run(lambda con: record.timeline(con, date_from, date_to, category, tier, status, limit, offset))

    @server.tool(description="Every live date in the record, as carried, with its source.")
    def clocks() -> dict:
        return run(record.clocks)

    @server.tool(description="Things in the record that don't agree, with their evidence and status. status: open, closed, resolved, reconciled, superseded, withdrawn.")
    def contradictions(status: Optional[str] = None) -> dict:
        return run(lambda con: record.contradictions(con, status))

    @server.tool(description="The register of letters, emails and messages in and out. Optional date range (YYYY-MM-DD).")
    def correspondence(date_from: Optional[str] = None, date_to: Optional[str] = None) -> dict:
        out = run(lambda con: record.correspondence(con, date_from, date_to))
        if "result" in out:
            log.saw_letters(out["result"])
        return out

    @server.tool(description="Read a settled statement (ST3): someone's own account, in their words as of the day they settled it. Part of the record; a fact tagged testimony can cite it. Only a person can settle a statement.")
    def open_statement(statement_id: str) -> dict:
        out = run(lambda con: wb.open_statement(con, statement_id))
        if "result" in out:
            log.saw_statement(out["result"])
        return out

    @server.tool(description="Run the record check (no AI involved) and return the plain-English report and the counts.")
    def check() -> dict:
        def _c(con):
            text, blocking, summ = run_check(con)
            return {"report": text, "blocking": blocking, "counts": summ}
        return run(_c)

    @server.tool(description="Suggest a new fact. It does not go into the record: a person ticks it in or out. Cite at least one page stamp, banked entry, letter or settled statement in sources. A fact resting only on settled statements is tagged testimony.")
    def propose_fact(date_text: str, title: str, body: str, sources: list[str], proposed_by: str, tier: str = "record") -> dict:
        def _p(con):
            unread = log.unread(con, sources or [])
            if unread:
                raise ArepoError("Read these in full before proposing a fact from them: " + "; ".join(unread) + ". Nothing was proposed.")
            return record.propose_fact(con, date_text=date_text, title=title, body=body, sources=sources, proposed_by=proposed_by, tier=tier)
        return run(_p)

    @server.tool(description="List the open items: things in the record or its files that need a person to deal with them. status: open, closed or all.")
    def list_open_items(status: str = "open") -> dict:
        return run(lambda con: record.open_items(con, status))

    @server.tool(description="List proposals and their status: pending, accepted or rejected.")
    def list_proposals(status: str = "pending") -> dict:
        def _l(con):
            return [{**{k: r[k] for k in r.keys() if k != "payload_json"}, "payload": json.loads(r["payload_json"])}
                    for r in con.execute("SELECT * FROM proposals WHERE status = ? ORDER BY proposed_at", (status,))]
        return run(_l)

    # ---------------------------------------------------------------------------------------------- the workbench
    @server.tool(description="List working notes on the workbench, most recently changed first: strategy, theories, ideas, leads, memories, observations, decisions, next steps, standing items and summaries. Titles only; open one to read it. Optional filters: kind, and status (open, working, parked, dead end, done, in record).")
    def list_notes(kind: Optional[str] = None, status: Optional[str] = None, limit: int = 100, offset: int = 0) -> dict:
        return run(lambda con: wb.list_notes(con, kind, status, limit, offset))

    @server.tool(description="Read one working note (N12) in full: its words, what it links to, and its versions. history=True also gives the words of every earlier version.")
    def open_note(note_id: str, history: bool = False) -> dict:
        return run(lambda con: wb.open_note(con, note_id, history))

    @server.tool(description="File a new working note on the workbench. Not part of the record, and never a fact. kind: strategy, theory, idea, lead, memory, observation, decision, next step, standing, summary or general. came_from: where it came from (e.g. 'chat with Andy, 9 Nov 2026'). jogged_by: for a memory, what brought it back (a page stamp or letter). links: ids it relates to (pages, facts, letters, statements, other notes). filed_by: your name.")
    def add_note(kind: str, title: str, body: str, filed_by: str, came_from: Optional[str] = None, jogged_by: Optional[str] = None,
                 links: Optional[list[str]] = None) -> dict:
        def _a(con):
            nid = wb.add_note(con, kind=kind, title=title, body=body, who=filed_by, came_from=came_from, jogged_by=jogged_by, links=links or [])
            return {"note_id": nid, "message": f"Filed {nid} ({kind.strip().lower()}) on the workbench. It's a working note, not part of the record. "
                                               "Tell the person in one line what you filed."}
        return run(_a)

    @server.tool(description="Change a working note: new words, a new title, status (open, working, parked, dead end, done, in record) or kind, or new links. Adds a version; every earlier version is kept. why: a few words on why it changed. filed_by: your name.")
    def update_note(note_id: str, why: str, filed_by: str, title: Optional[str] = None, body: Optional[str] = None,
                    status: Optional[str] = None, kind: Optional[str] = None, came_from: Optional[str] = None,
                    jogged_by: Optional[str] = None, add_links: Optional[list[str]] = None) -> dict:
        return run(lambda con: wb.update_note(con, note_id, who=filed_by, why=why, title=title, body=body, status=status, kind=kind,
                                              came_from=came_from, jogged_by=jogged_by, add_links=add_links or []))

    return server


def serve(db_path: str, transport: str = "stdio", host: str = "127.0.0.1", port: int = 8765) -> None:
    server = build_server(db_path)
    if transport == "stdio":
        server.run("stdio")
    else:
        server.run("streamable-http", host=host, port=port)
