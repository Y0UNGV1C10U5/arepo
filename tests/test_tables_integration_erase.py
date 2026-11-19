"""Take-out and erase across the four tables (the integration part): the preview's "named it once" list and its warning for a discovery
request with responses and a ticked clock, a document with a row of every table resting on it (the cascade, then erasing them all as
named items), and every kind taken out and erased with the record still checking clean. Made-up data only."""
import glob
import json
import os
import re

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


# ------------------------------------------------------------------- every kind of the four tables, taken out and erased
WORDS = {"docket entry": "zqdkt", "discovery item": "zqdisc", "authority": "zqauth", "cost": "zqcost"}
KEY = {"docket entry": "docket", "discovery item": "discovery", "authority": "authority", "cost": "cost"}


@pytest.mark.parametrize("kind", sorted(WORDS))
def test_each_kind_taken_out_then_erased_leaves_none_of_its_words_and_the_record_checks_clean(lanes_db, kind):
    con = open_case(lanes_db)
    world = seed(con)
    other = seed(con, tag="x")                                    # the same kinds again: they must be untouched by the erase
    item, word = world[KEY[kind]], WORDS[kind]
    assert places(lanes_db, word) > 0
    out(con, item)
    assert hidden.is_hidden(con, item) and clean(con)
    erase_now(con, [item], hidden_first=False)
    con.close()
    con = connect(lanes_db)
    assert tables_naming(con, item) == [] and con.execute("SELECT count(*) FROM search_index WHERE object_id = ?", (item,)).fetchone()[0] == 0
    mine = re.compile(word + "(?!x)")                                  # the other row of the same kind carries the word plus an x
    assert not [r[0] for r in con.execute("SELECT detail_json FROM audit") if mine.search(r[0].lower())]
    for r in con.execute("SELECT action, detail_json FROM audit WHERE object_id = ?", (item,)):          # its old lines keep no words
        assert r["action"] in ("take-out", "bring-back") or set(json.loads(r["detail_json"])) == {"taken out"}, r["action"]
    data = b"".join(open(p, "rb").read().lower() for p in [lanes_db] + glob.glob(lanes_db + "-*"))
    assert not mine.search(data.decode("latin-1")), f"{word} is still in the database file"
    assert re.search((word + "x").encode(), data)                          # the other row of the same kind is still whole
    row = con.execute("SELECT * FROM taken_out WHERE item_id = ? AND change = 'erased'", (item,)).fetchone()
    assert row and row["kind"] == kind
    assert clean(con)
    assert hidden.kind_of(con, other[KEY[kind]]) == kind and not hidden.is_hidden(con, other[KEY[kind]])


def test_an_erased_number_of_each_new_kind_is_never_given_again(lanes_db):
    con = open_case(lanes_db)
    world = seed(con)
    for kind in WORDS:
        erase_now(con, [world[KEY[kind]]])
    again = seed(con, tag="y")
    assert {k: v for k, v in again.items()} != world
    assert all(again[k] != world[k] for k in world)
    assert clean(con)


# ---------------------------------------------------------- a document with a row of every table resting on it (item i, format 12)
def with_use(con, world):
    from authorities_helpers import mkdraft
    d = mkdraft(con)
    au.use_authority(con, world["authority"], d, "Zqargument words II", who="Hermes")
    con.commit()
    return d


def test_taking_the_document_out_takes_the_docket_discovery_and_cost_rows_with_it_and_not_the_authority(con):
    world = seed(con, doc="DOC0003", stamp="SMP000004")
    p = hidden.preview(con, ["DOC0003"])
    names = {i["id"]: i.get("with") for i in p["items"]}
    assert names == {"DOC0003": None, world["docket"]: "DOC0003", world["discovery"]: "DOC0003", world["cost"]: "DOC0003"}
    doc = p["items"][0]
    assert {r["id"] for r in doc["with_it"]} == {world["docket"], world["discovery"], world["cost"]}
    assert (world["authority"], "workbench") in {(r["id"], r["side"]) for r in doc["rests_on_it"]}
    res = hidden.take_out(con, ["DOC0003"], who="Andy", why="Andy put the paper out of view.", preview_sha256=p["preview_sha256"])
    con.commit()
    assert {d["id"] for d in res["taken_out"]} == {"DOC0003", world["docket"], world["discovery"], world["cost"]}
    for k in ("docket", "discovery", "cost"):
        assert hidden.is_hidden(con, world[k]) and hidden.last_change(con, world[k])["change"] == "out of view"
    assert not hidden.is_hidden(con, world["authority"])
    assert con.execute("SELECT count(*) FROM audit WHERE action = 'take-out' AND object_id IN (?,?,?)", (world["docket"], world["discovery"], world["cost"])).fetchone()[0] == 3
    assert clean(con)
    back = hidden.bring_back(con, "DOC0003", who="Andy", why="put the paper back")
    con.commit()
    assert sorted(back["brought_back_with"]) == sorted([world["docket"], world["discovery"], world["cost"]])
    assert clean(con) and not any(hidden.is_hidden(con, v) for v in world.values())


def test_the_document_and_its_rows_erase_together_as_named_items_and_the_authority_copy_is_cleared(con):
    world = seed(con, doc="DOC0003", stamp="SMP000004")
    d = with_use(con, world)
    hide(con, ["DOC0003"])
    rows = [world["docket"], world["discovery"], world["cost"]]
    with pytest.raises(ArepoError, match="rests|resting|rest"):                      # the two yeses stay: the rows must be named
        erase.erase(con, ["DOC0003"], who="Andy", why=WHY, preview_sha256=erase.preview(con, ["DOC0003"])["preview_sha256"])
    con.rollback()
    ids = ["DOC0003"] + rows
    p = erase.preview(con, ids)
    assert p["blocked_by"] == [] and {i["id"] for i in p["items"]} == set(ids)
    r = erase.erase(con, ids, who="Andy", why=WHY, preview_sha256=p["preview_sha256"])
    con.commit()
    assert set(r["erased"]) == set(ids) and all(not con.execute(f"SELECT 1 FROM {t} WHERE {c} = ?", (i,)).fetchone()
                                                  for t, c, i in (("docket", "docket_id", rows[0]), ("discovery", "discovery_id", rows[1]),
                                                                  ("costs", "cost_id", rows[2]), ("documents", "doc_id", "DOC0003")))
    a = au.open_authority(con, world["authority"])
    assert a["copy_doc"] is None and a["copy_stamp"] is None and a["status"] == "not checked" and a["version"] == 2
    assert [u["used_in"] for u in con.execute("SELECT used_in FROM authority_uses WHERE authority_id = ?", (world["authority"],))] == [d]
    assert clean(con)
    for w in ("zqdkt", "zqdisc", "zqcost", "zqparty"):
        assert places(con.execute("PRAGMA database_list").fetchone()[2], w) == 0, w
    assert places(con.execute("PRAGMA database_list").fetchone()[2], "zqauth") > 0                  # the authority itself stays whole
    new = dk.add_entry(con, entry_text="Zqnext after erase", filed_on="2025-04-01", who="Hermes", doc_id="DOC0001")
    assert new != rows[0]                                                                          # DK1 is not used again


def test_a_checked_authority_whose_copy_goes_with_the_document_drops_to_needs_re_check(con):
    from authorities_helpers import checked
    world = seed(con, doc="DOC0003", stamp="SMP000004")
    a = checked(con, citation="Zqchk v. Copy, 2 Test 2 (2002)", copy_doc="DOC0003", copy_stamp="SMP000004")
    aid = a if isinstance(a, str) else a["authority_id"]
    erase_now(con, ["DOC0003", world["docket"], world["discovery"], world["cost"]])
    row = au.open_authority(con, aid)
    assert row["status"] == "needs re-check" and row["copy_doc"] is None and row["checked_by"]
    assert clean(con)


def test_a_document_with_a_ticked_clock_on_its_proof_page_is_blocked_until_the_clock_is_named_too(con):
    world = seed(con, doc="DOC0003", stamp="SMP000004")
    r = serve(con, world["discovery"], proof_stamp="SMP000004")
    tick(con, r["proposal_id"])
    clock = con.execute("SELECT clock_id FROM clocks WHERE from_proposal = ?", (r["proposal_id"],)).fetchone()[0]
    hide(con, ["DOC0003"])
    p = erase.preview(con, ["DOC0003", world["docket"], world["discovery"], world["cost"]])
    assert clock in {b["id"] for b in p["blocked_by"]}
    with pytest.raises(ArepoError):
        erase.erase(con, ["DOC0003", world["docket"], world["discovery"], world["cost"]], who="Andy", why=WHY, preview_sha256=p["preview_sha256"])
    con.rollback()
    assert clean(con)
    assert (clock, "record") in {(b["id"], b["side"]) for b in p["blocked_by"]}
