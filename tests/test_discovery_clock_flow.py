"""Part PB of the four tables: discovery to clock. Logging a request as served PROPOSES the response clock; the clock exists only after
Andy's tick (arepo accept / answer). Made-up data only.

Each numbered step of DESIGN.md section 4 is a test here, with section 8's points: P5 plug tools only (no verbs that propose), P7 one live
proposal per row, P8 the weekend roll is exact and court days are the caller's, P9 nothing else writes clocks."""
import asyncio
import datetime as dt
import json
import pathlib
import re

import pytest

from arepo import lanes, plug, progress, record
from arepo import proposals as pr
from arepo.check import run_check
from arepo.db import ArepoError, connect
from arepo.movein import move_in
from arepo.tables import discovery as dv
from conftest import force

PROOF = "SMP000003"               # a page of DOC0002 (in record): the proof of service
NOTICE = "SMP000005"              # a page of DOC0004
RULE = "30 days after service (made-up rule words)"


@pytest.fixture
def con(lanes_db):
    c = connect(lanes_db)
    move_in(c, who="Andy")
    c.commit()
    return c


def request(con, **over):
    kw = dict(role="request", kind="interrogatories", direction="ours to them", title="Zqdisc Set One", who="Hermes", paper_doc="DOC0002")
    kw.update(over)
    return dv.add_discovery(con, **kw)["discovery_id"]


def serve(con, did, **over):
    kw = dict(served_on="2026-11-02", served_how="e-service", proof_stamp=PROOF, who="Hermes", rule_text=RULE, days=30, extra_days=2)
    kw.update(over)
    return dv.log_discovery_served(con, did, **kw)


def tick(con, pid, accept=True):
    msg = record.decide_proposal(con, pid, accept=accept, who="Andy")
    con.commit()
    return msg


def clocks(con):
    return [tuple(r) for r in con.execute("SELECT * FROM clocks ORDER BY clock_id")]


def proposals(con):
    return [dict(r) for r in con.execute("SELECT * FROM proposals ORDER BY proposed_at, proposal_id")]


# ============================================================================================================ the arithmetic (P8)
def test_calendar_days_are_a_plain_sum_and_the_working_is_shown():
    r = dv.count_due("2026-11-02", 30, 2)
    assert r["counted"] == "2026-12-04" and r["due_date"] == "2026-12-04" and r["rolled"] is False
    assert "2026-11-02" in r["words"] and "30 days + 2 days" in r["words"] and "2026-12-04" in r["words"] and "no roll-over" in r["words"]


def test_a_day_that_falls_on_a_weekend_moves_to_the_monday_exactly_and_the_tool_says_so():
    saturday = dv.count_due("2026-10-30", 29)                     # Friday + 29 = Saturday 28 Nov
    assert saturday["counted"] == "2026-11-28" and saturday["due_date"] == "2026-11-30" and saturday["rolled"] is True
    assert "Saturday" in saturday["words"] and "Monday" in saturday["words"]
    sunday = dv.count_due("2026-10-30", 30)                       # Sunday 29 Nov
    assert sunday["counted"] == "2026-11-29" and sunday["due_date"] == "2026-11-30" and "Sunday" in sunday["words"]
    given = dv.count_due("2026-10-30", 30, due_date="2026-11-30")           # the caller's Monday is exactly right: no reason needed
    assert given["due_date"] == "2026-11-30" and given["rolled"] is True


def test_a_date_that_matches_the_sum_passes_and_one_that_does_not_is_refused_with_the_sum_shown():
    assert dv.count_due("2026-11-02", 30, 2, due_date="2026-12-04")["due_date"] == "2026-12-04"
    with pytest.raises(ArepoError) as e:
        dv.count_due("2026-11-02", 30, 2, due_date="2026-12-03")           # earlier than counted
    assert "2026-12-04" in str(e.value) and "30" in str(e.value)
    with pytest.raises(ArepoError):
        dv.count_due("2026-11-02", 30, 2, due_date="2026-12-03", rolled_reason="earlier is never rolled")


def test_anything_later_than_the_counted_day_needs_a_reason_in_words():
    with pytest.raises(ArepoError) as e:
        dv.count_due("2026-11-02", 30, 2, due_date="2026-12-07")
    assert "rolled_reason" in str(e.value)
    r = dv.count_due("2026-11-02", 30, 2, due_date="2026-12-07", rolled_reason="made-up holiday on 2026-12-04")
    assert r["due_date"] == "2026-12-07" and "made-up holiday" in r["words"]


def test_a_weekend_day_followed_by_a_tuesday_is_not_a_roll_it_needs_its_reason():
    with pytest.raises(ArepoError):
        dv.count_due("2026-10-30", 30, due_date="2026-12-01")                  # Sunday 29 Nov -> Tuesday: three days is not "Monday"
    with pytest.raises(ArepoError):
        dv.count_due("2026-10-30", 30, due_date="2026-11-29")                  # the weekend day itself, with no reason
    assert dv.count_due("2026-10-30", 30, due_date="2026-12-01", rolled_reason="made-up closure on Monday 30 Nov")["due_date"] == "2026-12-01"


def test_court_days_are_not_worked_out_the_tool_asks_for_the_date_and_the_reason():
    with pytest.raises(ArepoError) as e:
        dv.count_due("2026-11-02", 30, 5, extra_days_kind="court")
    assert "court days" in str(e.value) and "due_date" in str(e.value) and "rolled_reason" in str(e.value)
    with pytest.raises(ArepoError):
        dv.count_due("2026-11-02", 30, 5, extra_days_kind="court", due_date="2026-12-09")        # the date, but no words on how it was counted
    r = dv.count_due("2026-11-02", 30, 5, extra_days_kind="court", due_date="2026-12-09", rolled_reason="five court days counted by hand")
    assert r["due_date"] == "2026-12-09" and "5 court days" in r["words"] and "counted by hand" in r["words"] and r["counted"] is None
    assert dv.count_due("2026-11-02", 30, 0, extra_days_kind="court")["due_date"] == "2026-12-02"    # no extra days: nothing to count in court days


@pytest.mark.parametrize("args", [dict(days=-1), dict(days=1.5), dict(days=True), dict(days="30"), dict(days=30, extra_days=-2),
                                  dict(days=30, extra_days_kind="lunar"), dict(days=0, served_on="12/04/2026"), dict(days=30, due_date="soon")])
def test_the_numbers_and_dates_must_be_plain(args):
    a = dict(served_on="2026-11-02", days=30)
    a.update(args)
    with pytest.raises(ArepoError):
        dv.count_due(**a)


# ======================================================================================================== step 2: log served
def test_logging_served_proposes_the_clock_and_never_makes_one(con):
    did = request(con)
    before = clocks(con)
    res = serve(con, did)
    assert clocks(con) == before                                                         # no clock before accept
    pid = res["proposal_id"]
    p = [x for x in proposals(con) if x["proposal_id"] == pid][0]
    assert (p["kind"], p["status"]) == ("clock", "pending")
    payload = json.loads(p["payload_json"])
    assert payload["due_date"] == "2026-12-04" and payload["sources"] == [PROOF] and payload["owner"] == "the other side"
    assert payload["label"].startswith("Response due: Zqdisc Set One (ours to them)") and f"[{did}]" in payload["label"]
    assert RULE in payload["rule"] and "2026-11-02" in payload["rule"] and "30 days + 2 days" in payload["rule"]
    row = lanes.get(con, lanes.DISCOVERY, did)
    assert (row["version"], row["status"], row["served_on"], row["served_how"], row["proof_stamp"]) == (2, "served", "2026-11-02", "e-service", PROOF)
    assert (row["due_on"], row["rule_text"], row["clock_proposal"]) == ("2026-12-04", payload["rule"], pid)
    assert "not live until Andy ticks it" in res["message"] and pid in res["message"] and "2026-12-04" in res["message"]
    assert not con.in_transaction
    assert run_check(con)[1] == 0


def test_the_log_carries_the_proposal_and_the_row_version_together(con):
    did = request(con)
    res = serve(con, did)
    lines = [(r["action"], r["object_id"], json.loads(r["detail_json"])) for r in con.execute("SELECT * FROM audit ORDER BY seq")]
    prop = [i for i, (a, o, d) in enumerate(lines) if a == "propose" and o == res["proposal_id"]]
    edit = [i for i, (a, o, d) in enumerate(lines) if a == "discovery-edit" and o == did]
    assert len(prop) == 1 and len(edit) == 1
    assert lines[edit[0]][2]["proposal"] == res["proposal_id"] and lines[edit[0]][2]["sha256"]


def test_the_proposal_shows_in_what_is_waiting_for_andys_tick(con):
    did = request(con)
    serve(con, did)
    line = progress.behind(con)["line"]
    assert "waiting for your tick" in line and "1 clock" in line


def test_a_failed_log_leaves_neither_a_proposal_nor_a_new_version(con):
    did = request(con)
    n_prop, n_audit = len(proposals(con)), con.execute("SELECT count(*) FROM audit").fetchone()[0]
    for bad in (dict(proof_stamp="SMP999999"), dict(days=-3), dict(rule_text=""), dict(served_how=""), dict(served_on="soon"),
                dict(due_date="2026-12-03")):
        with pytest.raises(ArepoError):
            serve(con, did, **bad)
    assert len(proposals(con)) == n_prop and con.execute("SELECT count(*) FROM audit").fetchone()[0] == n_audit
    assert lanes.get(con, lanes.DISCOVERY, did)["version"] == 1 and not con.in_transaction


def test_the_proof_must_be_a_page_of_a_paper_in_the_record(con):
    did = request(con)
    force(con, "UPDATE documents SET status = 'received' WHERE doc_id = 'DOC0004'")
    with pytest.raises(ArepoError) as e:
        serve(con, did, proof_stamp=NOTICE)
    assert NOTICE in str(e.value)
    with pytest.raises(ArepoError):
        serve(con, did, proof_stamp="FACT1")


def test_only_a_request_or_a_deposition_notice_is_served_a_response_is_not(con):
    req = request(con)
    resp = dv.add_discovery(con, role="response", kind="interrogatories", direction="theirs to us", title="Zqdisc answers", who="Hermes",
                            in_reply_to=req, paper_doc="DOC0004")["discovery_id"]
    with pytest.raises(ArepoError) as e:
        serve(con, resp)
    assert "response" in str(e.value).lower()
    dep = dv.add_discovery(con, role="deposition", kind="deposition notice", direction="ours to them", title="Zqdisc deposition", who="Hermes",
                           paper_doc="DOC0004")["discovery_id"]
    res = serve(con, dep, served_on="2026-11-02", days=10, extra_days=0)
    row = lanes.get(con, lanes.DISCOVERY, dep)
    assert row["status"] == "noticed" and row["clock_proposal"] == res["proposal_id"]


def test_a_row_taken_out_of_view_is_not_served(con):
    from erase_helpers import hide
    did = request(con)
    hide(con, did)
    with pytest.raises(ArepoError):
        serve(con, did)


def test_a_row_already_over_is_not_served_again(con):
    did = request(con)
    dv.update_discovery(con, did, who="Andy", why="finished", status="done", ticked=True)
    with pytest.raises(ArepoError):
        serve(con, did)


def test_the_date_may_be_left_to_the_tool_which_rolls_a_weekend_to_monday_in_its_own_words(con):
    did = request(con)
    res = serve(con, did, served_on="2026-10-30", days=30, extra_days=0, due_date=None)
    row = lanes.get(con, lanes.DISCOVERY, did)
    assert row["due_on"] == "2026-11-30" and "Sunday" in row["rule_text"] and "Monday" in row["rule_text"]
    assert res["due_date"] == "2026-11-30"


def test_a_theirs_to_us_request_is_andys_move(con):
    did = request(con, direction="theirs to us", title="Zqdisc theirs")
    res = serve(con, did)
    payload = json.loads(proposals(con)[-1]["payload_json"])
    assert payload["owner"] == "Andy" and "(theirs to us)" in payload["label"] and res["due_date"] == "2026-12-04"


def test_an_owner_may_be_named(con):
    did = request(con)
    res = serve(con, did, owner="both")
    assert json.loads([p for p in proposals(con) if p["proposal_id"] == res["proposal_id"]][0]["payload_json"])["owner"] == "both"


# ================================================================================================================ step 3: the tick
def test_the_clock_exists_only_after_andys_tick_and_then_the_row_reads_ticked(con):
    did = request(con)
    pid = serve(con, did)["proposal_id"]
    assert dv.open_discovery(con, did)["clock"]["state"] == "proposed"
    assert dv.open_discovery(con, did)["clock"]["proposal_id"] == pid
    before = len(clocks(con))
    tick(con, pid)
    assert len(clocks(con)) == before + 1
    k = con.execute("SELECT * FROM clocks WHERE from_proposal = ?", (pid,)).fetchone()
    assert (k["due_date"], k["owner"], k["added_by"]) == ("2026-12-04", "the other side", "Andy")
    assert "rests on " + PROOF in k["source_status"] and "counted:" in k["source_status"]
    assert dv.open_discovery(con, did)["clock"] == {"state": "ticked", "clock_id": k["clock_id"], "proposal_id": pid,
                                                     "due_date": "2026-12-04", "clock_status": None}
    assert lanes.get(con, lanes.DISCOVERY, did)["version"] == 2                    # the tick never touches the row
    assert run_check(con)[1] == 0


def test_nothing_in_discovery_touches_the_clock_even_to_link_it(con):
    did = request(con)
    pid = serve(con, did)["proposal_id"]
    tick(con, pid)
    seen = []
    con.set_trace_callback(seen.append)
    dv.open_discovery(con, did)
    dv.list_discovery(con)
    dv.counts(con)
    dv.problems(con)
    con.set_trace_callback(None)
    assert not [s for s in seen if re.match(r"\s*(INSERT|UPDATE|DELETE|REPLACE)\b", s, re.I) and re.search(r"\bclocks\b", s, re.I)]


# ================================================================================================================ step 4: reject
def test_a_rejected_proposal_reads_rejected_and_the_lane_may_propose_again(con):
    did = request(con)
    pid = serve(con, did)["proposal_id"]
    tick(con, pid, accept=False)
    assert dv.open_discovery(con, did)["clock"]["state"] == "rejected"
    assert len(clocks(con)) == 1                                                       # only the carried-over K1
    again = serve(con, did, extra_days=3)
    assert again["proposal_id"] != pid and lanes.get(con, lanes.DISCOVERY, did)["clock_proposal"] == again["proposal_id"]
    assert run_check(con)[1] == 0


def test_a_rejected_clock_proposal_is_something_to_know_until_a_new_one_is_made(con):
    did = request(con)
    tick(con, serve(con, did)["proposal_id"], accept=False)
    assert dv.counts(con)["clock_proposals_rejected"] == 1
    assert dv.counts(con)["served_no_clock"] == 1


# ======================================================================================================== P7: one live proposal
def test_a_second_log_is_refused_while_one_proposal_is_waiting(con):
    did = request(con)
    pid = serve(con, did)["proposal_id"]
    n = len(proposals(con))
    with pytest.raises(ArepoError) as e:
        serve(con, did)
    assert f"{pid} is already waiting for a tick" in str(e.value) and "reject it or tick it first" in str(e.value)
    assert len(proposals(con)) == n and lanes.get(con, lanes.DISCOVERY, did)["version"] == 2


@pytest.mark.parametrize("which,extra", [("response", dict(due_date="2026-12-10", rule_text="by court order (made up)")),
                                         ("met", dict(rule_text="answered")),
                                         ("deposition", dict(event_on="2026-12-15", rule_text="notice"))])
def test_propose_discovery_clock_is_refused_while_the_latest_proposal_waits(con, which, extra):
    did = request(con, role="request")
    pid = serve(con, did)["proposal_id"]
    n = len(proposals(con))
    with pytest.raises(ArepoError) as e:
        dv.propose_discovery_clock(con, did, which=which, who="Hermes", sources=[PROOF], **extra)
    assert f"{pid} is already waiting for a tick" in str(e.value)
    assert len(proposals(con)) == n
    assert lanes.get(con, lanes.DISCOVERY, did)["clock_proposal"] == pid


def test_once_ticked_a_new_log_is_refused_and_the_way_on_is_a_replacement_of_that_clock(con):
    did = request(con)
    pid = serve(con, did)["proposal_id"]
    tick(con, pid)
    kid = con.execute("SELECT clock_id FROM clocks WHERE from_proposal = ?", (pid,)).fetchone()[0]
    with pytest.raises(ArepoError) as e:
        serve(con, did)
    assert kid in str(e.value) and "replaces_clock" in str(e.value)
    with pytest.raises(ArepoError) as e:       # without saying which clock it replaces, a second live clock would follow
        dv.propose_discovery_clock(con, did, which="response", who="Hermes", sources=[PROOF], rule_text="x", due_date="2026-12-10")
    assert kid in str(e.value)
    with pytest.raises(ArepoError):
        dv.propose_discovery_clock(con, did, which="response", who="Hermes", sources=[PROOF], rule_text="x", due_date="2026-12-10", replaces_clock="K1")
    assert len(proposals(con)) == 1


def test_the_check_reports_a_row_behind_two_live_clocks_and_two_waiting_proposals(con):
    did = request(con)
    a = pr.propose_clock(con, label=f"Response due: one [{did}]", due_date="2026-12-04", sources=[PROOF], proposed_by="Hermes")["proposal_id"]
    b = pr.propose_clock(con, label=f"Response due: two [{did}]", due_date="2026-12-05", sources=[PROOF], proposed_by="Hermes")["proposal_id"]
    assert any(did in p and "2 clock proposals" in p and "waiting" in p for p in dv.problems(con))
    tick(con, a)
    tick(con, b)
    found = [p for p in dv.problems(con) if did in p and "live clocks" in p]
    assert found and "K2" in found[0] and "K3" in found[0]
    text, blocking, _ = run_check(con)
    assert blocking >= 1 and "live clocks" in text


# ================================================================================================= step 5: wrong date or rule later
def test_a_replacement_proposes_a_change_to_the_clock_and_updates_the_row_in_one_version(con):
    did = request(con)
    first = serve(con, did)["proposal_id"]
    tick(con, first)
    kid = con.execute("SELECT clock_id FROM clocks WHERE from_proposal = ?", (first,)).fetchone()[0]
    n_clocks = len(clocks(con))
    res = dv.propose_discovery_clock(con, did, which="response", who="Hermes", sources=[PROOF], rule_text="date moved by a made-up order",
                                     due_date="2026-12-10", replaces_clock=kid)
    assert len(clocks(con)) == n_clocks                                                 # nothing live changed yet
    p = [x for x in proposals(con) if x["proposal_id"] == res["proposal_id"]][0]
    payload = json.loads(p["payload_json"])
    assert p["kind"] == "change" and payload["row_id"] == kid and payload["changes"]["due_date"] == "2026-12-10"
    assert did in payload["why"] and "date moved by a made-up order" in payload["why"] and payload["sources"] == [PROOF]
    row = lanes.get(con, lanes.DISCOVERY, did)
    assert (row["due_on"], row["clock_proposal"], row["version"]) == ("2026-12-10", res["proposal_id"], 3)
    assert "date moved by a made-up order" in row["rule_text"]
    assert dv.open_discovery(con, did)["clock"]["state"] == "proposed"
    assert run_check(con)[1] == 0
    tick(con, res["proposal_id"])
    k = con.execute("SELECT * FROM clocks WHERE clock_id = ?", (kid,)).fetchone()
    assert (k["due_date"], k["version"]) == ("2026-12-10", 2) and len(clocks(con)) == n_clocks
    assert dv.open_discovery(con, did)["clock"]["state"] == "ticked" and dv.open_discovery(con, did)["clock"]["clock_id"] == kid
    assert dv.open_discovery(con, did)["clock"]["due_date"] == "2026-12-10"
    assert run_check(con)[1] == 0


def test_a_replacement_with_a_new_proof_page_makes_that_page_the_rows_proof(con):
    did = request(con)
    first = serve(con, did)["proposal_id"]
    tick(con, first)
    kid = con.execute("SELECT clock_id FROM clocks WHERE from_proposal = ?", (first,)).fetchone()[0]
    dv.propose_discovery_clock(con, did, which="response", who="Hermes", sources=[NOTICE], rule_text="re-served, made up", due_date="2026-12-20",
                               replaces_clock=kid)
    assert lanes.get(con, lanes.DISCOVERY, did)["proof_stamp"] == NOTICE
    assert dv.problems(con) == []


def test_a_replacement_with_days_checks_the_sum_the_same_way(con):
    did = request(con)
    first = serve(con, did)["proposal_id"]
    tick(con, first)
    kid = con.execute("SELECT clock_id FROM clocks WHERE from_proposal = ?", (first,)).fetchone()[0]
    with pytest.raises(ArepoError) as e:
        dv.propose_discovery_clock(con, did, which="response", who="Hermes", sources=[PROOF], rule_text="x", days=30, extra_days=2,
                                   due_date="2026-12-08", replaces_clock=kid)
    assert "rolled_reason" in str(e.value) and "2026-12-04" in str(e.value)


def test_a_response_date_set_by_court_order_is_a_real_date_and_the_callers_words(con):
    did = request(con)
    pid = serve(con, did)["proposal_id"]
    tick(con, pid, accept=False)
    res = dv.propose_discovery_clock(con, did, which="response", who="Hermes", sources=[PROOF], rule_text="set by a made-up order of the court",
                                     due_date="2027-01-15")
    row = lanes.get(con, lanes.DISCOVERY, did)
    assert row["due_on"] == "2027-01-15" and "made-up order" in row["rule_text"] and row["clock_proposal"] == res["proposal_id"]
    with pytest.raises(ArepoError):
        dv.propose_discovery_clock(con, did, which="response", who="Hermes", sources=[PROOF], rule_text="x", due_date="not a day")
    with pytest.raises(ArepoError):
        dv.propose_discovery_clock(con, did, which="response", who="Hermes", sources=[PROOF], rule_text="", due_date="2027-01-15")


def test_the_sources_must_be_in_the_record_and_never_a_working_row(con):
    did = request(con)
    other = request(con, title="Zqdisc other")
    for bad in ([], ["SMP999999"], [other], ["DR1"]):
        with pytest.raises(ArepoError):
            dv.propose_discovery_clock(con, did, which="response", who="Hermes", sources=bad, rule_text="x", due_date="2027-01-15")
    assert lanes.get(con, lanes.DISCOVERY, did)["version"] == 1


def test_which_is_one_of_three(con):
    did = request(con)
    with pytest.raises(ArepoError):
        dv.propose_discovery_clock(con, did, which="reply", who="Hermes", sources=[PROOF], rule_text="x", due_date="2027-01-15")


# ================================================================================================================ step 6: deposition
def test_a_deposition_clock_is_a_date_with_the_notice_page_and_belongs_to_both(con):
    dep = dv.add_discovery(con, role="deposition", kind="deposition notice", direction="ours to them", title="Zqdisc deposition", who="Hermes",
                           paper_doc="DOC0004")["discovery_id"]
    res = dv.propose_discovery_clock(con, dep, which="deposition", who="Hermes", sources=[NOTICE], rule_text="ten days' notice, as the notice states",
                                     event_on="2026-12-15", due_time="09:30")
    payload = json.loads([p for p in proposals(con) if p["proposal_id"] == res["proposal_id"]][0]["payload_json"])
    assert (payload["due_date"], payload["due_time"], payload["owner"], payload["kind"]) == ("2026-12-15", "09:30", "both", "date")
    assert payload["label"].startswith("Deposition: Zqdisc deposition") and f"[{dep}]" in payload["label"] and payload["sources"] == [NOTICE]
    row = lanes.get(con, lanes.DISCOVERY, dep)
    assert (row["event_on"], row["due_on"], row["clock_proposal"], row["proof_stamp"]) == ("2026-12-15", "2026-12-15", res["proposal_id"], NOTICE)
    assert dv.problems(con) == [] and run_check(con)[1] == 0
    tick(con, res["proposal_id"])
    assert dv.open_discovery(con, dep)["clock"]["state"] == "ticked"


def test_a_deposition_clock_needs_a_deposition_row_and_a_real_event_day(con):
    req = request(con)
    dep = dv.add_discovery(con, role="deposition", kind="deposition notice", direction="ours to them", title="Zqdisc deposition", who="Hermes",
                           paper_doc="DOC0004")["discovery_id"]
    with pytest.raises(ArepoError):
        dv.propose_discovery_clock(con, req, which="deposition", who="Hermes", sources=[NOTICE], rule_text="x", event_on="2026-12-15")
    for bad in (dict(event_on=None), dict(event_on="someday"), dict(event_on="2026-12-15", due_date="2026-12-16")):
        with pytest.raises(ArepoError):
            dv.propose_discovery_clock(con, dep, which="deposition", who="Hermes", sources=[NOTICE], rule_text="x", **bad)
    assert lanes.get(con, lanes.DISCOVERY, dep)["version"] == 1


def test_met_needs_a_ticked_clock_of_the_rows_own_to_mark_met(con):
    dep = dv.add_discovery(con, role="deposition", kind="deposition notice", direction="ours to them", title="Zqdisc deposition", who="Hermes")["discovery_id"]
    with pytest.raises(ArepoError) as e:
        dv.propose_discovery_clock(con, dep, which="met", who="Hermes", sources=[NOTICE], rule_text="x")
    assert "no ticked clock" in str(e.value).lower()
    did = request(con)
    serve(con, did)                                                                 # proposed, not ticked
    with pytest.raises(ArepoError):
        dv.propose_discovery_clock(con, did, which="met", who="Hermes", sources=[NOTICE], rule_text="x")


# ============================================================================================================ step 8: a response
def served_and_ticked(con, **over):
    did = request(con, **over)
    pid = serve(con, did)["proposal_id"]
    tick(con, pid)
    return did, con.execute("SELECT clock_id FROM clocks WHERE from_proposal = ?", (pid,)).fetchone()[0]


def test_a_response_moves_the_request_to_responded_and_proposes_the_clock_met(con):
    did, kid = served_and_ticked(con)
    n_clocks = len(clocks(con))
    res = dv.add_discovery(con, role="response", kind="interrogatories", direction="theirs to us", title="Zqdisc answers", who="Hermes",
                           in_reply_to=did, paper_doc="DOC0004", met_sources=[NOTICE])
    assert lanes.get(con, lanes.DISCOVERY, did)["status"] == "responded"
    assert lanes.get(con, lanes.DISCOVERY, res["discovery_id"])["status"] == "responded"
    met = [p for p in proposals(con) if p["kind"] == "change" and p["status"] == "pending"]
    assert len(met) == 1 and res["met_proposal"] == met[0]["proposal_id"]
    payload = json.loads(met[0]["payload_json"])
    assert payload["row_id"] == kid and payload["changes"] == {"status": "met"} and payload["sources"] == [NOTICE] and did in payload["why"]
    assert len(clocks(con)) == n_clocks and con.execute("SELECT status FROM clocks WHERE clock_id = ?", (kid,)).fetchone()[0] is None
    assert run_check(con)[1] == 0 and dv.problems(con) == []
    tick(con, met[0]["proposal_id"])
    assert con.execute("SELECT status FROM clocks WHERE clock_id = ?", (kid,)).fetchone()[0] == "met"
    assert run_check(con)[1] == 0 and dv.problems(con) == []
    assert dv.open_discovery(con, did)["clock"]["state"] == "ticked"        # it was ticked; it is met now and no longer live
    assert dv.open_discovery(con, did)["clock"]["clock_status"] == "met"


def test_a_response_without_a_page_read_still_comes_in_and_says_the_clock_is_not_yet_marked_met(con):
    did, kid = served_and_ticked(con)
    res = dv.add_discovery(con, role="response", kind="interrogatories", direction="theirs to us", title="Zqdisc answers", who="Hermes",
                           in_reply_to=did, paper_doc="DOC0004")
    assert "met_proposal" not in res and kid in res["message"] and "propose_discovery_clock" in res["message"]
    assert lanes.get(con, lanes.DISCOVERY, did)["status"] == "responded"
    assert not [p for p in proposals(con) if p["kind"] == "change"]


def test_a_response_to_a_request_with_no_ticked_clock_proposes_nothing(con):
    did = request(con)
    serve(con, did)                                                                    # proposed, not ticked
    res = dv.add_discovery(con, role="response", kind="interrogatories", direction="theirs to us", title="Zqdisc answers", who="Hermes",
                           in_reply_to=did, paper_doc="DOC0004", met_sources=[NOTICE])
    assert "met_proposal" not in res and not [p for p in proposals(con) if p["kind"] == "change"]
    assert lanes.get(con, lanes.DISCOVERY, did)["status"] == "responded"


def test_a_response_to_a_request_never_served_leaves_its_status_as_it_was_and_says_so(con):
    did = request(con)
    res = dv.add_discovery(con, role="response", kind="interrogatories", direction="theirs to us", title="Zqdisc answers", who="Hermes",
                           in_reply_to=did, paper_doc="DOC0004")
    assert lanes.get(con, lanes.DISCOVERY, did)["status"] == "planned" and "wasn't logged as served" in res["message"]


def test_the_met_proposal_for_a_response_obeys_the_page_must_be_a_real_source(con):
    did, kid = served_and_ticked(con)
    with pytest.raises(ArepoError):
        dv.add_discovery(con, role="response", kind="interrogatories", direction="theirs to us", title="Zqdisc answers", who="Hermes",
                         in_reply_to=did, paper_doc="DOC0004", met_sources=["SMP999999"])
    assert con.execute("SELECT count(*) FROM discovery").fetchone()[0] == 1          # all or nothing: no response row, no moved request
    assert lanes.get(con, lanes.DISCOVERY, did)["status"] == "served"


def test_which_met_marks_the_clock_met_later_on_the_responses_page(con):
    did, kid = served_and_ticked(con)
    dv.add_discovery(con, role="response", kind="interrogatories", direction="theirs to us", title="Zqdisc answers", who="Hermes",
                     in_reply_to=did, paper_doc="DOC0004")
    res = dv.propose_discovery_clock(con, did, which="met", who="Hermes", sources=[NOTICE], rule_text="their answers arrived (made up)")
    payload = json.loads([p for p in proposals(con) if p["proposal_id"] == res["proposal_id"]][0]["payload_json"])
    assert payload["row_id"] == kid and payload["changes"] == {"status": "met"}
    assert lanes.get(con, lanes.DISCOVERY, did)["clock_proposal"] != res["proposal_id"]    # the row's dates are not the met proposal's


# ======================================================================================================= step 9: nobody acts
def test_a_served_request_with_a_live_clock_past_its_day_and_no_response_is_overdue(con, monkeypatch):
    did, kid = served_and_ticked(con)
    monkeypatch.setattr(dv, "_today", lambda: dt.date(2026, 12, 3))
    assert dv.open_discovery(con, did)["overdue"] is False and dv.counts(con)["overdue"] == 0
    monkeypatch.setattr(dv, "_today", lambda: dt.date(2026, 12, 5))
    assert dv.open_discovery(con, did)["overdue"] is True and dv.counts(con)["overdue"] == 1
    assert [r["discovery_id"] for r in dv.list_discovery(con)["items"] if r["overdue"]] == [did]
    dv.add_discovery(con, role="response", kind="interrogatories", direction="theirs to us", title="Zqdisc answers", who="Hermes",
                     in_reply_to=did, paper_doc="DOC0004")
    assert dv.open_discovery(con, did)["overdue"] is False and dv.counts(con)["overdue"] == 0


def test_served_with_no_proposal_at_all_is_counted_for_the_registers_footer(con):
    did = request(con)
    dv.update_discovery(con, did, who="Hermes", why="served", status="served", served_on="2026-11-02", proof_stamp=PROOF)
    assert dv.counts(con)["served_no_clock"] == 1
    serve(con, did)
    assert dv.counts(con).get("served_no_clock", 0) == 0
    assert dv.counts(con)["clocks_waiting_for_tick"] == 1


# ======================================================================================================== the checker's hostile cases
def test_the_check_catches_a_row_that_names_a_proposal_made_for_something_else(con):
    did, other = request(con), request(con, title="Zqdisc other")
    serve(con, did)
    mine = lanes.get(con, lanes.DISCOVERY, did)["clock_proposal"]
    stray = pr.propose_clock(con, label="Something else entirely", due_date="2026-12-04", sources=[PROOF], proposed_by="Hermes",
                             rule=mine)["proposal_id"]
    force(con, "UPDATE discovery SET clock_proposal = ? WHERE discovery_id = ?", (stray, other))
    force(con, "UPDATE discovery SET due_on = '2026-12-04' WHERE discovery_id = ?", (other,))
    assert any(other in p and stray in p and "label" in p for p in dv.problems(con))


def test_the_check_catches_a_proposal_that_does_not_cite_the_rows_proof_page(con):
    did = request(con)
    pid = pr.propose_clock(con, label=f"Response due: x [{did}]", due_date="2026-12-04", sources=[NOTICE], proposed_by="Hermes")["proposal_id"]
    force(con, "UPDATE discovery SET clock_proposal = ?, proof_stamp = ?, due_on = '2026-12-04', served_on = '2026-11-02', status = 'served' "
               "WHERE discovery_id = ?", (pid, PROOF, did))
    assert any(did in p and PROOF in p and "cite" in p for p in dv.problems(con))


@pytest.mark.parametrize("column,value,word", [("due_on", "2026-12-09", "due_on"), ("rule_text", "other words", "rule_text")])
def test_the_check_catches_dates_or_words_that_differ_from_the_proposal(con, column, value, word):
    did = request(con)
    serve(con, did)
    force(con, f"UPDATE discovery SET {column} = ? WHERE discovery_id = ?", (value, did))
    assert any(did in p and word in p for p in dv.problems(con))


def test_the_check_notices_a_proposal_that_is_gone(con):
    did = request(con)
    pid = serve(con, did)["proposal_id"]
    force(con, "DELETE FROM proposals WHERE proposal_id = ?", (pid,))
    assert any(did in p and pid in p for p in dv.problems(con))


def test_the_clock_fields_in_a_version_that_was_not_written_by_a_clock_tool_are_a_problem(con):
    did = request(con)
    serve(con, did)
    # an edit through arepo's own code that moves the due day with no proposal behind it is what the checker is for
    lanes.update(con, lanes.DISCOVERY, did, {"due_on": "2026-12-30"}, who="Hermes", why="sneaking it in")
    con.commit()
    assert any(did in p and "due_on" in p for p in dv.problems(con))


# ====================================================================================================================== the plug
def _call(srv, tool, **args):
    return json.loads(asyncio.run(srv.call_tool(tool, args)).content[0].text)


def _tools(srv):
    return {t.name for t in asyncio.run(srv.list_tools())}


@pytest.fixture
def srv(lanes_db):
    c = connect(lanes_db)
    move_in(c, who="Andy")
    c.commit()
    c.close()
    return plug.build_server(lanes_db)


def test_the_plug_has_the_six_tools_and_nothing_else_for_discovery(srv):
    names = {t for t in _tools(srv) if "discovery" in t}
    assert names == {"list_discovery", "open_discovery", "add_discovery", "update_discovery", "log_discovery_served", "propose_discovery_clock"}


def test_the_plug_refuses_to_propose_from_a_page_not_opened_this_session(srv, lanes_db):
    did = _call(srv, "add_discovery", role="request", kind="interrogatories", direction="ours to them", title="Zqdisc Set One", filed_by="Hermes",
                paper_doc="DOC0002")["result"]["discovery_id"]
    args = dict(discovery_id=did, served_on="2026-11-02", served_how="e-service", proof_stamp=PROOF, filed_by="Hermes", rule_text=RULE, days=30,
                extra_days=2)
    out = _call(srv, "log_discovery_served", **args)
    assert "error" in out and "open_page" in out["error"] and PROOF in out["error"]
    c = connect(lanes_db)
    assert lanes.get(c, lanes.DISCOVERY, did)["version"] == 1 and not proposals(c)
    c.close()
    _call(srv, "open_page", page=PROOF)
    ok = _call(srv, "log_discovery_served", **args)
    assert ok["result"]["proposal_id"].startswith("PR-") and "record_behind" in ok and "waiting for your tick" in ok["record_behind"]
    c = connect(lanes_db)
    assert len(clocks(c)) == 1 and lanes.get(c, lanes.DISCOVERY, did)["status"] == "served"
    c.close()


def test_the_plug_clock_tool_needs_every_source_opened_and_the_same_one_proposal_rule(srv, lanes_db):
    did = _call(srv, "add_discovery", role="request", kind="interrogatories", direction="ours to them", title="Zqdisc Set One", filed_by="Hermes")["result"]["discovery_id"]
    args = dict(discovery_id=did, which="response", filed_by="Hermes", sources=[PROOF], rule_text="by a made-up order", due_date="2027-01-15")
    assert "open_page" in _call(srv, "propose_discovery_clock", **args)["error"]
    _call(srv, "open_page", page=PROOF)
    first = _call(srv, "propose_discovery_clock", **args)["result"]
    assert first["proposal_id"].startswith("PR-")
    second = _call(srv, "propose_discovery_clock", **args)
    assert "already waiting for a tick" in second["error"] and first["proposal_id"] in second["error"]
    again = _call(srv, "log_discovery_served", discovery_id=did, served_on="2026-11-02", served_how="mail", proof_stamp=PROOF, filed_by="Hermes",
                  rule_text=RULE, days=30)
    assert "already waiting for a tick" in again["error"]


def test_the_plug_met_proposal_rests_on_the_response_pages_read_this_session(srv, lanes_db):
    c = connect(lanes_db)
    did, kid = served_and_ticked(c)
    c.close()
    base = dict(role="response", kind="interrogatories", direction="theirs to us", title="Zqdisc answers", filed_by="Hermes", in_reply_to=did,
                paper_doc="DOC0004")
    out = _call(srv, "add_discovery", **base)["result"]                                 # nothing opened: the row comes in, no proposal
    assert "met_proposal" not in out and kid in out["message"]
    _call(srv, "open_page", page=NOTICE)
    out2 = _call(srv, "add_discovery", **{**base, "title": "Zqdisc answers, amended"})["result"]
    assert out2["met_proposal"].startswith("PR-")


def test_the_plug_update_refuses_the_clock_fields_and_the_card_only_statuses(srv):
    did = _call(srv, "add_discovery", role="request", kind="interrogatories", direction="ours to them", title="Zqdisc", filed_by="Hermes")["result"]["discovery_id"]
    assert "propose_discovery_clock" in _call(srv, "update_discovery", discovery_id=did, why="x", filed_by="Hermes", due_on="2026-12-01")["error"]
    assert "arepo discovery-edit" in _call(srv, "update_discovery", discovery_id=did, why="x", filed_by="Hermes", status="done")["error"]
    assert "arepo discovery-edit" in _call(srv, "update_discovery", discovery_id=did, why="x", filed_by="Hermes", status="served", served_on="2026-11-02")["error"]


def test_the_plug_lists_and_opens_and_pages(srv):
    for i in range(3):
        _call(srv, "add_discovery", role="request", kind="interrogatories", direction="ours to them", title=f"Zqdisc {i}", filed_by="Hermes")
    out = _call(srv, "list_discovery")
    assert [r["discovery_id"] for r in out["result"]["items"]] == ["DV1", "DV2", "DV3"]
    assert _call(srv, "list_discovery", direction="theirs to us")["result"]["items"] == []
    assert _call(srv, "open_discovery", discovery_id="DV2")["result"]["title"] == "Zqdisc 1"
    assert _call(srv, "open_by_number", item_id="DV2")["result"]["discovery_id"] == "DV2"


# ============================================================================================================ P9: nothing else inserts clocks
ROOT = pathlib.Path(__file__).resolve().parent.parent
WRITES_CLOCKS = re.compile(r"\b(INSERT|REPLACE)\s+(OR\s+\w+\s+)?INTO\s+clocks\b", re.I)
ALLOWED = {"arepo/proposals.py", "arepo/importers/legacy_spine.py"}            # accept (reached by decide_proposal) and the old-files import


def test_only_the_tick_and_the_old_files_import_insert_clocks_by_file_name():
    found = set()
    for f in (ROOT / "arepo").rglob("*.py"):
        if WRITES_CLOCKS.search(f.read_text(encoding="utf-8")):
            found.add(str(f.relative_to(ROOT)))
    assert found == ALLOWED


def test_nothing_under_the_tables_package_writes_to_clocks_in_any_way():
    bad = []
    for f in (ROOT / "arepo" / "tables").glob("*.py"):
        text = f.read_text(encoding="utf-8")
        if WRITES_CLOCKS.search(text) or re.search(r"\b(UPDATE|DELETE\s+FROM)\s+clocks\b", text, re.I) or "decide_proposal" in text \
                or re.search(r"proposals\.accept\b|accept_change|from \.\.proposals import[^\n]*\baccept\b", text):
            bad.append(f.name)
    assert bad == []


def test_the_test_would_catch_a_stray_insert():
    assert WRITES_CLOCKS.search("con.execute('INSERT INTO clocks(clock_id) VALUES (1)')")
    assert WRITES_CLOCKS.search("INSERT OR REPLACE INTO clocks (x) VALUES (1)")
    assert not WRITES_CLOCKS.search("INSERT INTO clocks_seen(x) VALUES (1)")


def test_every_discovery_tool_in_a_whole_flow_leaves_clocks_untouched_until_the_tick(con):
    seen = []
    con.set_trace_callback(seen.append)
    did = request(con)
    pid = serve(con, did)["proposal_id"]
    with pytest.raises(ArepoError):
        dv.propose_discovery_clock(con, did, which="response", who="Hermes", sources=[PROOF], rule_text="x", due_date="2027-01-15")
    tick_at = len(seen)
    con.set_trace_callback(None)
    assert not [s for s in seen[:tick_at] if re.match(r"\s*(INSERT|UPDATE|DELETE|REPLACE)\b", s, re.I) and re.search(r"\bclocks\b", s, re.I)]
    assert len(clocks(con)) == 1
    tick(con, pid)
    assert len(clocks(con)) == 2


# ================================================================================================================ more hostile cases
@pytest.mark.parametrize("field,value", [("served_on", "2026-11-03"), ("proof_stamp", NOTICE)])
def test_the_service_facts_a_proposal_rests_on_cannot_be_edited_away_from_it(con, field, value):
    did = request(con)
    pid = serve(con, did)["proposal_id"]
    with pytest.raises(ArepoError) as e:
        dv.update_discovery(con, did, who="Hermes", why="correcting", **{field: value})
    assert pid in str(e.value) and "propose_discovery_clock" in str(e.value)
    tick(con, pid)
    with pytest.raises(ArepoError):
        dv.update_discovery(con, did, who="Hermes", why="correcting", **{field: value})
    assert lanes.get(con, lanes.DISCOVERY, did)["version"] == 2


def test_after_a_rejection_the_service_facts_may_be_corrected_and_logged_again(con):
    did = request(con)
    tick(con, serve(con, did)["proposal_id"], accept=False)
    dv.update_discovery(con, did, who="Hermes", why="the proof shows the 3rd", served_on="2026-11-03")
    again = serve(con, did, served_on="2026-11-03")
    assert again["due_date"] == "2026-12-07" and "Saturday" in again["working"]           # 3 Nov + 32 days is Saturday 5 Dec: Monday the 7th
    assert run_check(con)[1] == 0


def test_erasing_a_ticked_clock_together_with_its_row_leaves_the_check_clean(con):
    from erase_helpers import erase_now
    did = request(con)
    pid = serve(con, did)["proposal_id"]
    tick(con, pid)
    kid = con.execute("SELECT clock_id FROM clocks WHERE from_proposal = ?", (pid,)).fetchone()[0]
    from erase_helpers import hide
    hide(con, [did, kid])
    with pytest.raises(ArepoError):                   # the row still names the proposal: the clock alone can't go
        erase_now(con, kid, hidden_first=False)
    con.rollback()
    erase_now(con, [did, kid], hidden_first=False)
    assert lanes.get(con, lanes.DISCOVERY, did) is None and dv.problems(con) == []
    assert run_check(con)[1] == 0


def test_andys_tick_on_the_command_line_is_the_only_way_the_clock_appears(lanes_db, capsys):
    from arepo.cli import main
    c = connect(lanes_db)
    move_in(c, who="Andy")
    c.commit()
    did = request(c)
    pid = serve(c, did)["proposal_id"]
    c.close()
    assert main(["accept", pid, "--db", lanes_db, "--who", "Andy"]) == 0
    c = connect(lanes_db)
    assert c.execute("SELECT added_by FROM clocks WHERE from_proposal = ?", (pid,)).fetchone()[0] == "Andy"
    assert dv.open_discovery(c, did)["clock"]["state"] == "ticked"


def test_the_days_of_the_week_are_named_the_same_in_any_locale():
    import locale
    saved = locale.setlocale(locale.LC_TIME)
    try:
        for name in ("de_DE.UTF-8", "fr_FR.UTF-8", "C"):
            try:
                locale.setlocale(locale.LC_TIME, name)
            except locale.Error:
                continue
            assert "Sunday" in dv.count_due("2026-10-30", 30)["words"]
    finally:
        locale.setlocale(locale.LC_TIME, saved)
