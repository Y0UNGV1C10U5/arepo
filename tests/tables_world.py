"""Shared by the integration tests of the four tables (made-up data only): one record with a row of every table, and the helpers that
read the record the way a person or the plug would."""
import asyncio
import json

from arepo import hidden, record
from arepo.db import connect
from arepo.movein import move_in
from arepo.tables import authorities as au
from arepo.tables import costs as ct
from arepo.tables import discovery as dv
from arepo.tables import docket as dk

PROOF = "SMP000003"          # a page of DOC0002
RULE = "30 days after service (made-up rule words)"


def open_case(lanes_db):
    c = connect(lanes_db)
    move_in(c, who="Andy")
    c.commit()
    return c


def seed(con, doc="DOC0002", stamp=PROOF, tag="", copy=True) -> dict:
    """One row of every table, all resting on `doc` (a document in the record), with made-up words that are nowhere else."""
    ids = {}
    ids["docket"] = dk.add_entry(con, entry_text=f"Zqdkt{tag} order setting the berth hearing.", filed_on="2025-03-01", who="Hermes",
                                 roa_no=f"9{tag or '0'}", doc_id=doc, first_stamp=stamp, entry_kind="hearing set", party=f"Zqparty{tag}")
    req = dv.add_discovery(con, role="request", kind="interrogatories", direction="ours to them", title=f"Zqdisc{tag} set one",
                           who="Hermes", paper_doc=doc, body=f"The zqdisc{tag} questions.")["discovery_id"]
    ids["discovery"] = req
    ids["cost"] = ct.add_cost(con, direction="paid by us", category="filing fee", description=f"Zqcost{tag} fee", amount="123.45",
                              incurred_on="2025-03-02", proof_doc=doc, proof_stamp=stamp, who="Hermes")
    a = au.add_authority(con, kind="case", citation=f"Zqauth{tag} v. Pier Co, 1 Test 1 (2000)", who="Hermes", says=f"The zqauth{tag} case.",
                         copy_doc=doc if copy else None,
                         copy_stamp=stamp if copy else None)["authority_id"]
    ids["authority"] = a
    con.commit()
    return ids


def serve(con, did, **over):
    kw = dict(served_on="2026-11-02", served_how="e-service", proof_stamp=PROOF, who="Hermes", rule_text=RULE, days=30, extra_days=2)
    kw.update(over)
    r = dv.log_discovery_served(con, did, **kw)
    con.commit()
    return r


def tick(con, pid, accept=True):
    msg = record.decide_proposal(con, pid, accept=accept, who="Andy")
    con.commit()
    return msg


def out(con, ids, why="Andy put these out of view first."):
    ids = [ids] if isinstance(ids, str) else list(ids)
    r = hidden.take_out(con, ids, who="Andy", why=why, preview_sha256=hidden.preview(con, ids)["preview_sha256"])
    con.commit()
    return r


def server_for(db):
    from arepo.plug import build_server
    return build_server(db)


def call(server, tool, **args):
    res = asyncio.run(server.call_tool(tool, args))
    return json.loads(res.content[0].text)
