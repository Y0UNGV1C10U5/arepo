"""Authorities: a stub until its own part of the build fills it in (see arepo/tables/__init__.py for the interface)."""
from __future__ import annotations

from .. import lanes

LANE = lanes.AUTHORITY


def problems(con) -> list:
    return []


def counts(con) -> dict:
    return {}


def moved(con, rows) -> dict:
    return {}


def workbench(con, moved, listing, pick) -> dict:
    return {}


def register_tools(server, tool, run, log) -> None:
    return None


def add_parsers(sub, db_arg) -> None:
    return None


def open_one(con, row_id: str, history: bool = False) -> dict:
    from . import open_generic
    return open_generic(con, LANE, row_id, history)
