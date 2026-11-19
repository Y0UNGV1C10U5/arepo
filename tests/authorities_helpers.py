"""Shared by the authorities tests (part PC of the four tables). Made-up data only."""
import asyncio
import json

import pytest

from arepo.db import connect
from arepo.movein import move_in

CITE = "Zqauth v. Made, 1 Test 1 (2000)"
CITE2 = "Zqother v. Made, 2 Test 2 (2001)"
SAYS = "It says made-up things about notice."


@pytest.fixture
def con(lanes_db):
    c = connect(lanes_db)
    move_in(c, who="Andy")
    c.commit()
    return c


def mkdraft(con, status="draft", title="Zqdraft motion", who="Hermes"):
    """A made-up draft; a status Andy would give (sent, served, filed) is recorded the way his yes records it."""
    from arepo.drafts import add_draft, update_draft
    did = add_draft(con, title=title, who=who, kind="motion")["draft_id"]
    if status != "draft":
        update_draft(con, did, who="Andy", why=f"Andy {status} it on 2026-11-19", status=status, ticked=True)
    return did


def mk(con, citation=CITE, **kw):
    from arepo.tables import authorities as au
    return au.add_authority(con, kind=kw.pop("kind", "case"), citation=citation, who=kw.pop("who", "Hermes"), **kw)["authority_id"]


def checked(con, citation=CITE, who="Hermes", **kw):
    from arepo.tables import authorities as au
    aid = mk(con, citation, copy_doc="DOC0001", copy_stamp="SMP000001")
    au.check_authority(con, aid, says=SAYS, how_checked="read the copy at SMP000001", who=who, **kw)
    return aid


def row(con, aid):
    return con.execute("SELECT * FROM authorities WHERE authority_id = ?", (aid,)).fetchone()


class Plug:
    """The plug's tools called the way Hermes calls them."""

    def __init__(self, db):
        from arepo.plug import build_server
        self.srv = build_server(db)

    def __call__(self, tool, **args):
        return json.loads(asyncio.run(self.srv.call_tool(tool, args)).content[0].text)

    def tools(self):
        return {t.name for t in asyncio.run(self.srv.list_tools())}


def db_of(con) -> str:
    return con.execute("PRAGMA database_list").fetchone()[2]
