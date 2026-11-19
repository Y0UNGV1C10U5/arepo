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
