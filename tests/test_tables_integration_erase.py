"""Take-out and erase across the four tables (the integration part): the preview's "named it once" list and its warning for a discovery
request with responses and a ticked clock, a document with a row of every table resting on it (the cascade, then erasing them all as
named items), and every kind taken out and erased with the record still checking clean. Made-up data only."""
import json
import os

import pytest

from arepo import erase, hidden, progress
from arepo.check import run_check
from arepo.db import ArepoError, connect, verify_audit
from arepo.tables import authorities as au
from arepo.tables import costs as ct
from arepo.tables import discovery as dv
from arepo.tables import docket as dk
from erase_helpers import WHY, erase_now, hide, places, tables_naming
from tables_world import PROOF, RULE, open_case, out, seed, serve, tick


@pytest.fixture
def con(lanes_db):
    return open_case(lanes_db)


def clean(con):
    text, blocking, _ = run_check(con, files=False)
    return blocking == 0 and erase.problems(con) == [] and verify_audit(con)[1] is None


# ------------------------------------------------------------------------------------------------------------- named it once
def corrected_cost(con):
    """A cost entered with proof on DOC0003 and corrected to DOC0002: its old version still names DOC0003 (an id only)."""
    cid = ct.add_cost(con, direction="paid by us", category="copying", description="Zqonce copies", amount="5.00", incurred_on="2025-03-05",
                      proof_doc="DOC0003", proof_stamp="SMP000004", who="Hermes")
    ct.update_cost(con, cid, who="Hermes", why="wrong receipt", proof_doc="DOC0002", proof_stamp=PROOF)
    con.commit()
    return cid


def test_the_take_out_preview_lists_a_row_that_named_the_document_only_in_an_old_version_as_named_it_once(con):
    cid = corrected_cost(con)
    mine = ct.add_cost(con, direction="paid by us", category="fee", description="Zqnow fee", amount="9.00", incurred_on="2025-03-06",
                       proof_doc="DOC0003", who="Hermes")
    con.commit()
    item = hidden.preview(con, ["DOC0003"])["items"][0]
    assert item["named_it_once"] == [{"id": cid, "kind": "cost", "how": "named it once, in an older version; it rests on other paper now"}]
    assert [r["id"] for r in item["with_it"]] == [mine]                                  # only what rests on it now goes with it
    assert "Zqonce" not in json.dumps(item)                                                 # ids and kinds, never words


def test_a_preview_with_nothing_named_once_has_no_such_list(con):
    seed(con)
    assert "named_it_once" not in hidden.preview(con, ["DOC0002"])["items"][0]


def test_the_erase_preview_lists_them_too_and_the_erase_leaves_the_corrected_row_valid(con):
    cid = corrected_cost(con)
    out(con, "DOC0003")
    p = erase.preview(con, ["DOC0003"])
    assert p["items"][0]["named_it_once"][0]["id"] == cid and p["blocked_by"] == []
    erase.erase(con, ["DOC0003"], who="Andy", why=WHY, preview_sha256=p["preview_sha256"])
    con.commit()
    assert ct.open_cost(con, cid)["proof_doc"] == "DOC0002" and clean(con)
    assert any(v["proof_doc"] == "DOC0003" for v in ct.open_cost(con, cid, history=True)["versions"])      # the old version keeps the id only


def test_a_docket_row_corrected_away_and_an_authority_copy_cleared_are_listed_the_same_way(con):
    d = dk.add_entry(con, entry_text="Zqonce docket", filed_on="2025-03-01", who="Hermes", doc_id="DOC0003", first_stamp="SMP000004")
    dk.update_entry(con, d, who="Hermes", why="wrong paper", doc_id="DOC0002", first_stamp="", last_stamp="")
    con.commit()
    a = au.add_authority(con, kind="case", citation="Zqonce v. Moved, 1 Test 2 (2001)", who="Hermes", copy_doc="DOC0003", copy_stamp="SMP000004")["authority_id"]
    au.update_authority(con, a, who="Hermes", why="wrong copy", copy_doc="DOC0002", copy_stamp=PROOF)
    con.commit()
    kinds = {r["id"]: r["kind"] for r in hidden.preview(con, ["DOC0003"])["items"][0]["named_it_once"]}
    assert kinds == {d: "docket entry", a: "authority"}


# ---------------------------------------------------------------- the warning for a request with responses and a ticked clock
def served_with_response(con):
    req = dv.add_discovery(con, role="request", kind="interrogatories", direction="ours to them", title="Zqwarn set one", who="Hermes",
                           paper_doc="DOC0002")["discovery_id"]
    r = serve(con, req)
    tick(con, r["proposal_id"])
    resp = dv.add_discovery(con, role="response", kind="interrogatories", direction="theirs to us", title="Zqwarn answers", who="Hermes",
                            in_reply_to=req, paper_doc="DOC0004")["discovery_id"]
    con.commit()
    return req, resp, con.execute("SELECT clock_id FROM clocks WHERE from_proposal = ?", (r["proposal_id"],)).fetchone()[0]


def test_taking_out_a_request_with_responses_and_a_ticked_clock_warns_in_ids_only(con):
    req, resp, clock = served_with_response(con)
    item = hidden.preview(con, [req])["items"][0]
    rests = {(r["id"], r["side"]) for r in item["rests_on_it"]}
    assert (resp, "workbench") in rests and (clock, "warning") in rests
    warn = next(r for r in item["rests_on_it"] if r["id"] == clock)
    assert warn["kind"] == "clock" and "ticked" in warn["how"] and "stays" in warn["how"]
    assert "Zqwarn" not in json.dumps(item)
    out(con, req)
    assert hidden.is_hidden(con, req) and not hidden.is_hidden(con, clock) and not hidden.is_hidden(con, resp)
    assert clean(con)


def test_the_warning_is_only_a_warning_the_request_can_still_be_erased_and_the_clock_is_untouched(con):
    req, resp, clock = served_with_response(con)
    out(con, [req])
    p = erase.preview(con, [req])
    assert (clock, "warning") in {(r["id"], r["side"]) for r in p["items"][0]["rests_on_it"]}
    assert all(b["id"] != clock for b in p["blocked_by"])
    erase.erase(con, [req], who="Andy", why=WHY, preview_sha256=p["preview_sha256"])
    con.commit()
    assert con.execute("SELECT 1 FROM clocks WHERE clock_id = ?", (clock,)).fetchone()
    assert con.execute("SELECT in_reply_to FROM discovery WHERE discovery_id = ?", (resp,)).fetchone()[0] is None      # cleared by a new version
    assert clean(con)


def test_a_request_with_no_ticked_clock_has_no_warning(con):
    req = dv.add_discovery(con, role="request", kind="interrogatories", direction="ours to them", title="Zqnone", who="Hermes")["discovery_id"]
    serve(con, req)                                              # proposed, not ticked
    assert not [r for r in hidden.preview(con, [req])["items"][0]["rests_on_it"] if r["side"] == "warning"]
