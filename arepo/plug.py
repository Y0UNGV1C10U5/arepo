"""The plug: an MCP server that lets any AI work one case. It can look and propose. It can never change the record."""
from __future__ import annotations

from typing import Optional

from mcp.server.mcpserver import MCPServer

from . import record
from .check import run_check
from .db import ArepoError, connect, get_meta
from .search import search as _search

INSTRUCTIONS = """You are connected to an Arepo case record. Rules of engagement:
1. A search result is never a read. It is a pointer. Before you say what a document, page or fact says, open it with open_fact, open_bank or open_page.
2. A banked entry can be long. open_bank returns it in parts; keep calling with start_char=next_start until next_start is empty. Only then has it been read in full.
3. Facts marked 'imported' were carried over from the old record and haven't been re-ticked yet. Say so when you rely on one.
4. You cannot change the record. To add a fact, use propose_fact with at least one page stamp or banked entry as its source. A person ticks it in or out. The plug keeps track of what you've read: a proposal can only cite pages you've opened, banked entries you've read to the end, and letters you've listed.
5. Cite what you rely on by its id: fact (F0001), page stamp (HILL000123), banked entry (S6.13 or P6.13.2), machine-read OCR text (O0012.3), letter (C12), contradiction (D4).
6. Banked text from the appendix is word for word. OCR text (ids starting with O) is machine-read: use it to find things, and say so when you quote it.
7. Write to the person in plain English."""


class ReadLog:
    """What this plug session has actually read. A proposal may only cite what was read: a page opened, a banked entry
    read from its first character to its last, a letter seen in the register."""

    def __init__(self):
        self.progress, self.full, self.pages, self.letters = {}, set(), set(), set()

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
        return out


def build_server(db_path: str) -> MCPServer:
    con0 = connect(db_path)
    info = record.case_info(con0)
    con0.close()
    server = MCPServer(name=f"arepo-{info['case_id']}", title=f"Arepo · {info['title']}", instructions=INSTRUCTIONS, version="0.1.0")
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

    @server.tool(description="What this case is, how big the record is, and how much of it is still provisional.")
    def case_info() -> dict:
        return run(record.case_info)

    @server.tool(description="Find facts, banked text, machine-read OCR pages, letters, contradictions or old-timeline sections. Results are pointers, not reads: open what you need. kinds: any of fact, bank, ocr, correspondence, contradiction, legacy.")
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

    @server.tool(description="Run the record check (no AI involved) and return the plain-English report and the counts.")
    def check() -> dict:
        def _c(con):
            text, blocking, summ = run_check(con)
            return {"report": text, "blocking": blocking, "counts": summ}
        return run(_c)

    @server.tool(description="Suggest a new fact. It does not go into the record: a person ticks it in or out. Cite at least one page stamp, banked entry or letter in sources.")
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
            import json
            return [{**{k: r[k] for k in r.keys() if k != "payload_json"}, "payload": json.loads(r["payload_json"])}
                    for r in con.execute("SELECT * FROM proposals WHERE status = ? ORDER BY proposed_at", (status,))]
        return run(_l)

    return server


def serve(db_path: str, transport: str = "stdio", host: str = "127.0.0.1", port: int = 8765) -> None:
    server = build_server(db_path)
    if transport == "stdio":
        server.run("stdio")
    else:
        server.run("streamable-http", host=host, port=port)
