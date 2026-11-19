"""The four tables of record format 12: docket, discovery, authorities and costs.

Each is a workbench-class lane (arepo/lanes.py: every version kept, fingerprinted in the log, never a fact's source), and each has one
module here that its own part of the build fills in. P0 (this file and the four stubs) only gives them a place to stand: every
module has the same small interface, and the shared files (check, progress, plug, cli, record) loop over MODULES, so the parts never
edit those files.

A module exposes:
  LANE                                  its arepo.lanes.Lane
  problems(con) -> [str]                blocking findings for `arepo check` (empty when all is right)
  counts(con) -> dict                   things to know for `arepo check` and session start (empty when nothing to say)
  moved(con, rows) -> {bucket: [ids]}   what the log lines after the bookmark say moved; rows are (action, object_id, detail dict)
  workbench(con, moved, listing, pick) -> dict    entries for progress's workbench part (listing(items), pick(table, idcol, cols, ids))
  register_tools(server, tool, run, log)          the plug's tools for it
  add_parsers(sub, db_arg)                        its command-line verbs
  open_one(con, row_id, history=False) -> dict    its page for open_by_number (the generic reader below until the part lands)
A stub does nothing: with the four stubs the check, the progress and the plug answer exactly as they did before the tables existed."""
from __future__ import annotations

import re

from .. import lanes
from ..db import ArepoError
from . import authorities, costs, discovery, docket

MODULES = (docket, discovery, authorities, costs)
PATTERNS = ((re.compile(r"^DK\d+$"), docket), (re.compile(r"^DV\d+$"), discovery), (re.compile(r"^AU\d+$"), authorities), (re.compile(r"^CT\d+$"), costs))
NOT_A_FACT = "A working record: kept and checked, not a fact. Nothing in the record may cite it as proof."


def problems(con) -> list:
    return [p for m in MODULES for p in m.problems(con)]


def counts(con) -> dict:
    out = {}
    for m in MODULES:
        c = m.counts(con)
        if c:
            out[m.__name__.rsplit(".", 1)[1]] = c
    return out


def moved(con, rows) -> dict:
    out = {}
    for m in MODULES:
        for k, v in (m.moved(con, rows) or {}).items():
            out.setdefault(k, []).extend(v)
    return out


def workbench(con, moved_by_bucket, listing, pick) -> dict:
    out = {}
    for m in MODULES:
        out.update(m.workbench(con, moved_by_bucket, listing, pick) or {})
    return out


def register_all(server, tool, run, log) -> None:
    for m in MODULES:
        m.register_tools(server, tool, run, log)


def add_all_parsers(sub, db_arg) -> None:
    for m in MODULES:
        m.add_parsers(sub, db_arg)


def open_generic(con, lane: lanes.Lane, row_id: str, history: bool = False) -> dict:
    """The row, its versions and a plain note that it is not a fact: what open_by_number gives until a part writes a page of its own."""
    row = lanes.must_get(con, lane, row_id, f"Numbers run {row_id[:2]}1, {row_id[:2]}2 ...")
    out = {k: row[k] for k in row.keys()}
    out["versions"] = lanes.versions(con, lane, row_id, history=history)
    out["note"] = NOT_A_FACT
    return out


def open_by_id(con, ident: str, history: bool = False):
    """The page of a DK/DV/AU/CT number, or None if the id isn't one of theirs."""
    for pat, mod in PATTERNS:
        if pat.match(ident):
            return mod.open_one(con, ident, history)
    return None


# ---------------------------------------------------------------------------------------------------- the shared surfaces (integration)
# What the checker, session start, progress, the open register and case_info say about the four tables. Counts only: no cost amount is
# ever shown here (owner decision 2). A row out of view is not counted anywhere.
def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def row_counts(con) -> dict:
    """{docket, discovery, authorities, costs}: how many rows each has in view."""
    from ..hidden import not_hidden
    return {name: con.execute(f"SELECT count(*) FROM {table} WHERE " + not_hidden(col)).fetchone()[0]
            for name, table, col in (("docket", "docket", "docket_id"), ("discovery", "discovery", "discovery_id"),
                                     ("authorities", "authorities", "authority_id"), ("costs", "costs", "cost_id"))}


def summary_bit(con) -> str:
    """The checker's one-line summary part: ' · docket 3 · discovery 2 · authorities 1 · costs 4' (zero when empty)."""
    return "".join(f" · {k} {v}" for k, v in row_counts(con).items())


def _authority_numbers(con) -> dict:
    from ..hidden import not_hidden
    rows = con.execute("SELECT count(*) FROM authorities WHERE " + not_hidden("authority_id")).fetchone()[0]
    checked = con.execute("SELECT count(*) FROM authorities WHERE status = 'checked' AND " + not_hidden("authority_id")).fetchone()[0]
    pairs = authorities.unchecked_in_use(con)
    return {"rows": rows, "checked": checked, "not_checked": con.execute(
                "SELECT count(*) FROM authorities WHERE status IN ('not checked', 'needs re-check') AND " + not_hidden("authority_id")).fetchone()[0],
            "unchecked_in_use": len({x["authority_id"] for x in pairs}),
            "unchecked_in_filed_paper": len({x["authority_id"] for x in pairs if x["draft_status"] in authorities.RELIED_ON})}


def session(con) -> dict:
    """Session start's `tables` part: counts per table, no words and no money."""
    d = docket.summary(con)
    dc = discovery.counts(con)
    a = _authority_numbers(con)
    c = costs.counts(con)
    return {"docket": d,
            "discovery": {"live": dc.get("live", 0), "awaiting_response": dc.get("awaiting_response", 0), "overdue": dc.get("overdue", 0),
                          "clocks_waiting_for_tick": dc.get("clocks_waiting_for_tick", 0), "served_no_clock": dc.get("served_no_clock", 0)},
            "authorities": {"rows": a["rows"], "checked": a["checked"], "unchecked_in_use": a["unchecked_in_use"]},
            "costs": {"rows": c.get("rows", 0), "paid": c.get("paid", 0), "claimed_open": c.get("claimed_open", 0)},
            "note": "Counts only. A working record, kept and checked: not a fact. Read a table with its own list tool."}


def check_lines(con) -> list:
    """One plain line per table that has rows, for the checker's things to know. Never an amount."""
    n = row_counts(con)
    out = []
    if n["docket"]:
        c = docket.counts(con)
        bits = [f"{c[k]} {k}" for k in ("paper not held", "set aside", "hearing set with no clock linked") if c.get(k)]
        out.append(f"Docket: {_plural(n['docket'], 'entry', 'entries')}" + (", " + ", ".join(bits) if bits else "") + ".")
    if n["discovery"]:
        c = discovery.counts(con)
        bits = [f"{c['live']} in play", f"{c['awaiting_response']} awaiting a response", f"{c['overdue']} overdue",
                _plural(c["clocks_waiting_for_tick"], "clock", "clocks") + " waiting for your tick"]
        bits += [f"{c[k]} {label}" for k, label in (("served_no_clock", "served, no clock"), ("clock_proposals_rejected", "clock proposal(s) turned down"),
                                                     ("responses_without_request", "response(s) with no request")) if c.get(k)]
        out.append(f"Discovery: {', '.join(bits)}.")
    if n["authorities"]:
        a = _authority_numbers(con)
        bits = [f"{a['checked']} checked", f"{a['not_checked']} not checked"]
        if a["unchecked_in_filed_paper"]:
            bits.append(f"{a['unchecked_in_filed_paper']} not checked in a filed or served paper")
        out.append(f"Authorities: {a['rows']} listed, {', '.join(bits)}.")
    if n["costs"]:
        c = costs.counts(con)
        out.append(f"Costs: {_plural(n['costs'], 'row', 'rows')} ({c.get('paid', 0)} paid by us, {c.get('claimed_open', 0)} claimed and still open).")
    return out


def footer_fields(con) -> list:
    """Parts of the open register's footer: discovery served with no clock, authorities not checked in a filed paper. Empty when none."""
    out = []
    n = discovery.counts(con).get("served_no_clock", 0) if row_counts(con)["discovery"] else 0
    if n:
        out.append(f"{n} served, no clock")
    a = _authority_numbers(con)["unchecked_in_filed_paper"]
    if a:
        out.append(f"{_plural(a, 'authority', 'authorities')} not checked in a filed paper")
    return out


def pending(con) -> dict:
    """Progress's pending part: clocks the discovery lane has proposed that wait for Andy's tick."""
    return {"discovery_clocks_proposed": discovery.counts(con).get("clocks_waiting_for_tick", 0)}


def case_counts(con) -> dict:
    """case_info's counts for the four tables."""
    n = row_counts(con)
    return {"docket_entries": n["docket"], "discovery_items": n["discovery"], "authorities": n["authorities"], "costs": n["costs"]}
