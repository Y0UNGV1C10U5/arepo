"""Part PB of the four tables: the DISCOVERY table itself (rows, reads, checks, take-out, command line). Made-up data only.

One row per request set, per response, per deposition, in both directions. The row is a working record on the workbench: every version
kept, fingerprinted in the log, never a fact's source. The clock flow (served -> proposal -> Andy's tick) is in
test_discovery_clock_flow.py."""
import argparse
import json
import re

import pytest

from arepo import hidden, lanes, notes, search
from arepo import proposals as pr
from arepo.check import run_check
from arepo.db import ArepoError, connect, verify_audit
from arepo.movein import move_in
from arepo.tables import discovery as dv
from conftest import force
from erase_helpers import erase_now, hide

PROOF = "SMP000003"          # a page of DOC0002 (in record)


@pytest.fixture
def con(lanes_db):
    c = connect(lanes_db)
    move_in(c, who="Andy")
    c.commit()
    return c


def new_request(con, **over):
    kw = dict(role="request", kind="interrogatories", direction="ours to them", title="Zqdisc Set One", who="Hermes", set_no="Set One",
              party="Opposing counsel", paper_doc="DOC0002")
    kw.update(over)
    return dv.add_discovery(con, **kw)["discovery_id"]


def problems_of(con):
    return dv.problems(con)


# ------------------------------------------------------------------------------------------------------------------ adding
def test_a_request_is_added_as_version_one_planned_with_its_log_line_and_search_entry(con):
    did = new_request(con)
    assert did == "DV1"
    row = lanes.get(con, lanes.DISCOVERY, did)
    assert (row["version"], row["status"], row["role"], row["direction"]) == (1, "planned", "request", "ours to them")
    assert row["due_on"] is None and row["rule_text"] is None and row["clock_proposal"] is None
    last = con.execute("SELECT action, object_id, detail_json FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
    assert (last["action"], last["object_id"]) == ("discovery-add", "DV1")
    assert json.loads(last["detail_json"])["sha256"] == lanes.version_sha(lanes.DISCOVERY, row)
    assert any(h["id"] == "DV1" and h["kind"] == "discovery" for h in search.search(con, "Zqdisc"))
    assert verify_audit(con)[1] is None


def test_numbers_run_on_and_an_erased_number_is_never_given_again(con):
    a, b = new_request(con), new_request(con, title="Zqdisc Set Two", set_no="Set Two")
    assert (a, b) == ("DV1", "DV2")
    erase_now(con, b)
    assert new_request(con, title="Zqdisc Set Three") == "DV3"


@pytest.mark.parametrize("over,words", [
    (dict(role="demand"), "role"), (dict(direction="sideways"), "direction"), (dict(kind="telepathy"), "kind"),
    (dict(title=""), "title"), (dict(who=""), "who"),
])
def test_words_outside_the_lists_are_refused(con, over, words):
    with pytest.raises(ArepoError) as e:
        new_request(con, **over)
    assert words in str(e.value).lower()
    assert con.execute("SELECT count(*) FROM discovery").fetchone()[0] == 0


def test_a_paper_must_be_a_document_in_the_record_not_one_still_in_the_tray_nor_one_that_is_missing(con):
    con.execute("INSERT INTO documents(doc_id, case_id, file_name, file_path, added_at, status) "
                "VALUES ('DOC0900','sample','tray.pdf','/x/tray.pdf','2026-01-01T00:00:00+00:00','received')")
    con.commit()
    with pytest.raises(ArepoError) as e:
        new_request(con, paper_doc="DOC0900")
    assert "DOC0900" in str(e.value) and "tray" in str(e.value).lower()
    with pytest.raises(ArepoError) as e:
        new_request(con, paper_doc="DOC4242")
    assert "DOC4242" in str(e.value)
    with pytest.raises(ArepoError):
        new_request(con, transcript_doc="DOC4242")
    assert con.execute("SELECT count(*) FROM discovery").fetchone()[0] == 0


def test_a_paper_taken_out_of_view_is_refused(con):
    hide(con, "DOC0003")
    with pytest.raises(ArepoError):
        new_request(con, paper_doc="DOC0003")


def test_a_response_names_a_request_of_the_other_direction_and_nothing_else_has_an_in_reply_to(con):
    req = new_request(con)
    resp = dv.add_discovery(con, role="response", kind="interrogatories", direction="theirs to us", title="Zqdisc answers", who="Hermes",
                            in_reply_to=req, paper_doc="DOC0004")["discovery_id"]
    assert lanes.get(con, lanes.DISCOVERY, resp)["in_reply_to"] == req
    with pytest.raises(ArepoError) as e:       # the same direction as its request
        dv.add_discovery(con, role="response", kind="interrogatories", direction="ours to them", title="x", who="Hermes", in_reply_to=req)
    assert "direction" in str(e.value).lower()
    with pytest.raises(ArepoError):             # a response must name its request
        dv.add_discovery(con, role="response", kind="interrogatories", direction="theirs to us", title="x", who="Hermes")
    with pytest.raises(ArepoError):             # a response is not a request
        dv.add_discovery(con, role="response", kind="interrogatories", direction="ours to them", title="x", who="Hermes", in_reply_to=resp)
    with pytest.raises(ArepoError):             # only a response replies
        new_request(con, in_reply_to=req)
    with pytest.raises(ArepoError):
        dv.add_discovery(con, role="response", kind="other", direction="theirs to us", title="x", who="Hermes", in_reply_to="DV99")


def test_a_draft_must_exist(con):
    from arepo import drafts
    d = drafts.add_draft(con, title="Set One draft", who="Hermes")["draft_id"]
    assert lanes.get(con, lanes.DISCOVERY, new_request(con, draft_id=d))["draft_id"] == d
    with pytest.raises(ArepoError):
        new_request(con, draft_id="DR999")
    with pytest.raises(ArepoError):
        new_request(con, draft_id="FR1")


def test_links_are_kept_as_made_and_logged_as_discovery_link(con):
    did = new_request(con, links=["FR1"])
    assert [r[0] for r in con.execute("SELECT target_id FROM lane_links WHERE from_id = ?", (did,))] == ["FR1"]
    last = con.execute("SELECT action, object_id, detail_json FROM audit WHERE action = 'discovery-link'").fetchone()
    assert last["object_id"] == did and json.loads(last["detail_json"])["targets"] == ["FR1"]
    with pytest.raises(ArepoError):
        new_request(con, links=["NOPE9"])
    with pytest.raises(ArepoError):             # a row is not linked to itself
        dv.update_discovery(con, did, who="Hermes", why="x", add_links=[did])
    assert run_check(con)[1] == 0


def test_a_whole_add_that_fails_leaves_nothing_behind(con):
    before = con.execute("SELECT count(*) FROM audit").fetchone()[0]
    with pytest.raises(ArepoError):
        new_request(con, links=["NOPE9"])
    assert con.execute("SELECT count(*) FROM discovery").fetchone()[0] == 0
    assert con.execute("SELECT count(*) FROM audit").fetchone()[0] == before


# ---------------------------------------------------------------------------------------------------------------- updating
def test_update_adds_a_version_keeps_the_old_one_and_logs_discovery_edit(con):
    did = new_request(con)
    r = dv.update_discovery(con, did, who="Hermes", why="set number fixed", set_no="Set 1", body="nine questions")
    assert r["version"] == 2
    assert [v["version"] for v in lanes.versions(con, lanes.DISCOVERY, did)] == [1, 2]
    old = lanes.versions(con, lanes.DISCOVERY, did, history=True)[0]
    assert old["set_no"] == "Set One"
    assert con.execute("SELECT action FROM audit ORDER BY seq DESC LIMIT 1").fetchone()[0] == "discovery-edit"
    with pytest.raises(ArepoError):
        dv.update_discovery(con, did, who="Hermes", why="nothing at all")
    with pytest.raises(ArepoError):
        dv.update_discovery(con, did, who="Hermes", why="")
    assert run_check(con)[1] == 0


@pytest.mark.parametrize("field", ["due_on", "rule_text", "clock_proposal"])
def test_the_three_clock_fields_are_never_written_by_an_edit(con, field):
    did = new_request(con)
    with pytest.raises(ArepoError) as e:
        dv.update_discovery(con, did, who="Hermes", why="trying", **{field: "2026-12-01" if field == "due_on" else "x"})
    assert "clock" in str(e.value).lower() and "propose_discovery_clock" in str(e.value)
    assert lanes.get(con, lanes.DISCOVERY, did)["version"] == 1
    # not even Andy's own command line writes them
    with pytest.raises(ArepoError):
        dv.update_discovery(con, did, who="Andy", why="trying", ticked=True, **{field: "x"})


def test_served_without_proof_is_refused_with_the_command_that_asks_andy(con):
    did = new_request(con)
    with pytest.raises(ArepoError) as e:
        dv.update_discovery(con, did, who="Hermes", why="served it", status="served", served_on="2026-11-02")
    text = str(e.value)
    assert f"arepo discovery-edit {did} --status served" in text and "Andy" in text
    assert lanes.get(con, lanes.DISCOVERY, did)["status"] == "planned"
    with pytest.raises(ArepoError):             # a proof page but no date served
        dv.update_discovery(con, did, who="Hermes", why="served it", status="served", proof_stamp=PROOF)
    r = dv.update_discovery(con, did, who="Hermes", why="served it", status="served", served_on="2026-11-02", proof_stamp=PROOF)
    assert r["status"] == "served"
    assert run_check(con)[1] == 0


def test_a_served_draft_stands_in_for_the_proof_page(con):
    from arepo import drafts
    d = drafts.add_draft(con, title="Set One", who="Andy", kind="discovery set", status="served", ticked=True)["draft_id"]
    did = new_request(con, draft_id=d)
    dv.update_discovery(con, did, who="Hermes", why="served", status="served", served_on="2026-11-02")
    assert lanes.get(con, lanes.DISCOVERY, did)["status"] == "served" and problems_of(con) == []
    other = drafts.add_draft(con, title="Set Two", who="Hermes", kind="discovery set")["draft_id"]
    did2 = new_request(con, draft_id=other, title="Zqdisc Two")
    with pytest.raises(ArepoError):
        dv.update_discovery(con, did2, who="Hermes", why="served", status="served", served_on="2026-11-02")


@pytest.mark.parametrize("status", ["done", "cancelled", "withdrawn"])
def test_taking_a_row_out_of_play_is_andys_yes_not_the_plugs(con, status):
    did = new_request(con)
    with pytest.raises(ArepoError) as e:
        dv.update_discovery(con, did, who="Hermes", why="finished with it", status=status)
    assert "nothing leaves his sight" in str(e.value).lower() and f"arepo discovery-edit {did} --status {status}" in str(e.value)
    assert lanes.get(con, lanes.DISCOVERY, did)["status"] == "planned"
    dv.update_discovery(con, did, who="Andy", why="finished with it", status=status, ticked=True)
    assert lanes.get(con, lanes.DISCOVERY, did)["status"] == status


def test_the_command_line_may_mark_served_with_no_proof_page(con):
    did = new_request(con)
    dv.update_discovery(con, did, who="Andy", why="he served it by hand", status="served", served_on="2026-11-02", ticked=True)
    row = lanes.get(con, lanes.DISCOVERY, did)
    assert row["status"] == "served" and row["proof_stamp"] is None
    # recorded as his yes, so the checker accepts it as the one way to have a served row with no proof or draft
    assert [p for p in problems_of(con) if did in p and "served" in p] == []


def test_role_and_direction_do_not_change(con):
    did = new_request(con)
    with pytest.raises(TypeError):
        dv.update_discovery(con, did, who="Hermes", why="x", role="response")


def test_a_proof_stamp_must_be_a_page_of_a_document_in_the_record(con):
    did = new_request(con)
    with pytest.raises(ArepoError) as e:
        dv.update_discovery(con, did, who="Hermes", why="x", status="served", served_on="2026-11-02", proof_stamp="SMP999999")
    assert "SMP999999" in str(e.value)
    force(con, "UPDATE documents SET status = 'received' WHERE doc_id = 'DOC0004'")       # a page of a paper still in the tray
    with pytest.raises(ArepoError) as e:
        dv.update_discovery(con, did, who="Hermes", why="x", status="served", served_on="2026-11-02", proof_stamp="SMP000005")
    assert "SMP000005" in str(e.value)
    assert lanes.get(con, lanes.DISCOVERY, did)["version"] == 1


# -------------------------------------------------------------------------------------------------------------------- reads
def test_list_shows_live_rows_by_default_with_counts_and_the_not_a_fact_note(con):
    a = new_request(con)
    b = new_request(con, direction="theirs to us", title="Zqdisc theirs")
    dv.update_discovery(con, b, who="Andy", why="dropped", status="withdrawn", ticked=True)
    res = dv.list_discovery(con)
    assert [r["discovery_id"] for r in res["items"]] == [a]
    assert [r["discovery_id"] for r in dv.list_discovery(con, status="all")["items"]] == [a, b]
    assert [r["discovery_id"] for r in dv.list_discovery(con, direction="theirs to us", status="all")["items"]] == [b]
    assert [r["discovery_id"] for r in dv.list_discovery(con, status="withdrawn")["items"]] == [b]
    assert "not a fact" in res["note"].lower()
    with pytest.raises(ArepoError):
        dv.list_discovery(con, status="nonsense")
    with pytest.raises(ArepoError):
        dv.list_discovery(con, direction="sideways")


def test_open_gives_the_row_its_links_versions_and_the_derived_things(con):
    req = new_request(con, links=["FR2"])
    resp = dv.add_discovery(con, role="response", kind="interrogatories", direction="theirs to us", title="Zqdisc answers", who="Hermes",
                            in_reply_to=req, paper_doc="DOC0004")["discovery_id"]
    page = dv.open_discovery(con, req)
    assert page["discovery_id"] == req and page["clock"]["state"] == "none"
    assert [r["discovery_id"] for r in page["responses"]] == [resp]
    assert page["links"] and page["links"][0]["id"] == "FR2"
    assert "not a fact" in page["note"].lower()
    assert [v["version"] for v in page["versions"]] == [1]
    assert "set_no" in dv.open_discovery(con, req, history=True)["versions"][0]
    assert dv.open_discovery(con, resp)["request"]["discovery_id"] == req


def test_open_by_number_reaches_the_page_and_an_unknown_number_says_so(con):
    from arepo import record
    did = new_request(con)
    assert record.open_any(con, did)["discovery_id"] == did
    with pytest.raises(ArepoError):
        record.open_any(con, "DV77")


def test_a_row_taken_out_of_view_is_gone_from_every_read_and_only_says_so(con):
    did = new_request(con)
    keep = new_request(con, title="Zqdisc kept")
    hide(con, did)
    assert [r["discovery_id"] for r in dv.list_discovery(con, status="all")["items"]] == [keep]
    with pytest.raises(ArepoError) as e:
        dv.open_discovery(con, did)
    assert "taken out of view" in str(e.value)
    assert "Zqdisc" not in str(e.value)                     # only that it was taken out, never its words
    with pytest.raises(ArepoError):
        dv.update_discovery(con, did, who="Hermes", why="x", body="y")
    assert [h["id"] for h in search.search(con, "Zqdisc")] == [keep]


def test_a_discovery_row_is_not_a_source_for_anything_in_the_record(con):
    did = new_request(con)
    with pytest.raises(ArepoError) as e:
        pr.propose_clock(con, label="x", due_date="2026-12-01", sources=[did], proposed_by="Hermes")
    assert "not a source" in str(e.value)


# -------------------------------------------------------------------------------------------------------------------- check
def test_a_clean_record_with_discovery_rows_checks_clean(con):
    new_request(con)
    new_request(con, direction="theirs to us", title="Zqdisc theirs")
    text, blocking, summ = run_check(con)
    assert blocking == 0, text
    assert dv.problems(con) == []


def test_the_check_catches_a_paper_that_is_not_in_the_record(con):
    did = new_request(con)
    force(con, "UPDATE discovery SET paper_doc = 'DOC4242' WHERE discovery_id = ?", (did,))
    assert any(did in p and "DOC4242" in p for p in dv.problems(con))
    assert run_check(con)[1] >= 1


def test_the_check_catches_a_row_changed_behind_arepos_back(con):
    did = new_request(con)
    force(con, "UPDATE discovery SET title = 'tampered' WHERE discovery_id = ?", (did,))
    text, blocking, _ = run_check(con)
    assert blocking >= 1 and did in text


def test_the_check_catches_a_response_with_no_request_or_with_the_wrong_one(con):
    req = new_request(con)
    resp = dv.add_discovery(con, role="response", kind="interrogatories", direction="theirs to us", title="Zqdisc answers", who="Hermes",
                            in_reply_to=req, paper_doc="DOC0004")["discovery_id"]
    force(con, "UPDATE discovery SET in_reply_to = 'DV99' WHERE discovery_id = ?", (resp,))
    assert any(resp in p and "DV99" in p for p in dv.problems(con))
    force(con, "UPDATE discovery SET in_reply_to = ?, direction = 'ours to them' WHERE discovery_id = ?", (req, resp))
    assert any(resp in p and "direction" in p for p in dv.problems(con))


def test_the_check_catches_served_with_no_date_or_no_proof(con):
    did = new_request(con)
    force(con, "UPDATE discovery SET status = 'served' WHERE discovery_id = ?", (did,))
    assert any(did in p and "served" in p for p in dv.problems(con))


def test_the_check_catches_a_proof_stamp_that_is_not_a_page(con):
    did = new_request(con)
    force(con, "UPDATE discovery SET proof_stamp = 'SMP999999' WHERE discovery_id = ?", (did,))
    assert any(did in p and "SMP999999" in p for p in dv.problems(con))


def test_a_row_that_names_a_proposal_that_is_not_there_is_a_problem(con):
    did = new_request(con)
    force(con, "UPDATE discovery SET clock_proposal = 'PR-nothing' WHERE discovery_id = ?", (did,))
    assert any(did in p and "PR-nothing" in p for p in dv.problems(con))


def test_things_to_know_counts_only_what_there_is(con):
    assert dv.counts(con) == {}
    a = new_request(con)
    c = dv.counts(con)
    assert c == {"live": 1, "awaiting_response": 0, "overdue": 0, "clocks_waiting_for_tick": 0}
    dv.update_discovery(con, a, who="Hermes", why="served", status="served", served_on="2026-11-02", proof_stamp=PROOF)
    c = dv.counts(con)
    assert c["served_no_clock"] == 1 and c["awaiting_response"] == 1


# --------------------------------------------------------------------------------------------- since last time / take out / erase
def test_moved_names_the_rows_the_log_says_moved(con):
    from arepo import progress
    seq = con.execute("SELECT max(seq) FROM audit").fetchone()[0]
    a = new_request(con)
    b = new_request(con, title="Zqdisc other")
    dv.update_discovery(con, b, who="Hermes", why="x", body="more", add_links=["FR1"])
    moved = progress._what_moved(con, seq)
    assert moved["tables"]["discovery"] == [a, b]
    rows = [(e["action"], e["object_id"], json.loads(e["detail_json"] or "{}")) for e in
            con.execute("SELECT action, object_id, detail_json FROM audit WHERE seq > ? ORDER BY seq", (seq,))]
    assert dv.moved(con, rows) == {"discovery": [a, b]}


def test_the_workbench_part_of_progress_lists_changed_rows(con):
    from arepo import progress
    seq = con.execute("SELECT max(seq) FROM audit").fetchone()[0]
    a = new_request(con)
    moved = progress._what_moved(con, seq)
    listing = lambda items: {"count": len(items), "items": items}
    pick = lambda table, idcol, cols, ids: [{idcol: i} for i in ids]
    wb = dv.workbench(con, moved["tables"], listing, pick)
    assert wb["discovery_changed"] == {"count": 1, "items": [{"discovery_id": a}]}
    assert dv.workbench(con, {}, listing, pick) == {}


def test_a_row_can_be_taken_out_and_erased_and_its_response_is_told(con):
    req = new_request(con)
    resp = dv.add_discovery(con, role="response", kind="interrogatories", direction="theirs to us", title="Zqdisc answers", who="Hermes",
                            in_reply_to=req, paper_doc="DOC0004")["discovery_id"]
    erase_now(con, req)
    assert lanes.get(con, lanes.DISCOVERY, req) is None
    assert lanes.get(con, lanes.DISCOVERY, resp)["in_reply_to"] is None          # an erased request clears in_reply_to on its responses
    assert dv.problems(con) == []                                                  # an erase Andy approved never turns the check red
    assert run_check(con)[1] == 0
    assert dv.counts(con)["responses_without_request"] == 1                        # it is only something to know


# ------------------------------------------------------------------------------------------------------------------- command line
def _parser():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd")
    dv.add_parsers(sub, lambda s: s.add_argument("--db", required=True))
    return sub


def test_the_command_line_has_the_list_add_and_edit_verbs_and_none_that_propose():
    verbs = set(_parser().choices)
    assert {"discovery", "discovery-add", "discovery-edit"} <= verbs
    assert "discovery-served" not in verbs and "discovery-clock" not in verbs      # DESIGN 8, point 5
    assert not [v for v in verbs if v.startswith("discovery") and v not in ("discovery", "discovery-add", "discovery-edit")]


def test_the_real_cli_carries_the_three_verbs_and_the_list_prints(lanes_db, capsys):
    from arepo.cli import main
    c = connect(lanes_db)
    move_in(c, who="Andy")
    c.commit()
    c.close()
    assert main(["discovery-add", "--db", lanes_db, "--role", "request", "--kind", "interrogatories", "--direction", "ours to them",
                 "--title", "Zqdisc Set One", "--paper-doc", "DOC0002", "--who", "Hermes"]) == 0
    assert "DV1" in capsys.readouterr().out
    assert main(["discovery", "--db", lanes_db]) == 0
    out = capsys.readouterr().out
    assert "DV1" in out and "Zqdisc Set One" in out and "not a fact" in out.lower()
    assert main(["discovery-edit", "--db", lanes_db, "DV1", "--why", "Andy says it is finished", "--status", "done", "--who", "Andy"]) == 0
    assert lanes.get(connect(lanes_db), lanes.DISCOVERY, "DV1")["status"] == "done"
    assert main(["discovery", "--db", lanes_db, "--status", "all", "--direction", "ours to them"]) == 0
    assert "done" in capsys.readouterr().out
    for verb in ("discovery-served", "discovery-clock"):
        with pytest.raises(SystemExit):
            main([verb, "--db", lanes_db, "DV1"])


def test_the_command_line_edit_cannot_write_the_clock_fields(lanes_db):
    from arepo.cli import main
    c = connect(lanes_db)
    move_in(c, who="Andy")
    c.commit()
    c.close()
    main(["discovery-add", "--db", lanes_db, "--role", "request", "--kind", "interrogatories", "--direction", "ours to them",
          "--title", "Zqdisc", "--who", "Hermes"])
    for flag in ("--due-on", "--rule-text", "--clock-proposal"):
        with pytest.raises(SystemExit):
            main(["discovery-edit", "--db", lanes_db, "DV1", "--why", "x", "--who", "Andy", flag, "2026-12-01"])
