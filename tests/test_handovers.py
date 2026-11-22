"""R143: the hand-over tray. One lane leaves a request in the record for another lane; the other lane sees it when its chat starts.
A hand-over is an ordinary open item whose area is 'hand-over: <Lane name>'. Made-up data only."""
import json
import os

import pytest

from arepo import handovers as ho
from arepo import hidden, plug, progress, record
from arepo.check import run_check
from arepo.db import connect, verify_audit
from arepo.plug import build_server
from tables_world import call, open_case, out
from test_lane_lock_guard import NON_RECORD_LANES, RECORD_LANE, core, lane_dir, lw  # noqa: F401

LANES = [RECORD_LANE] + NON_RECORD_LANES
ME = "Hermes, Strategy lane"
THEM = "Hermes, Record and court lane"


@pytest.fixture
def world(lanes_db):
    """The made-up case with its five lane folders beside the database, and a plug server on it."""
    for n in LANES:
        os.makedirs(os.path.join(os.path.dirname(lanes_db), "Lanes", n), exist_ok=True)
    return lanes_db, build_server(lanes_db)


def ok(answer):
    assert "result" in answer, answer
    return answer["result"]


def refused(answer):
    assert "error" in answer, answer
    return answer["error"]


def put(srv, what="Fill the docket from the court's register of actions, DOC0002.", to="Record and court", **kw):
    return call(srv, "hand_over", to_lane=to, what=what, handed_by=kw.pop("handed_by", ME), **kw)


def rows(srv, **kw):
    return ok(call(srv, "list_handovers", **kw))["handovers"]


def test_a_handover_is_written_and_listed_for_its_lane_and_not_another(world):
    db, srv = world
    r = ok(put(srv, because="the docket table is empty (zqtray one)"))
    assert r["item_id"].startswith("OI") and r["for_lane"] == "Record and court"
    assert "Record and court" in r["say_to_the_person"] and r["item_id"] in r["say_to_the_person"]
    mine = rows(srv, lane="Record and court")
    assert [x["item_id"] for x in mine] == [r["item_id"]]
    x = mine[0]
    assert x["for_lane"] == "Record and court" and x["handed_by"] == ME and x["status"] == "open" and x["about"] == []
    assert "Fill the docket" in x["what"] and "zqtray one" in x["what"] and x["handed_at"]
    assert rows(srv, lane="Strategy") == []
    whole = ok(call(srv, "list_handovers"))
    assert whole["count_by_lane"] == {"Record and court": 1}
    # stored as an ordinary open item with the area prefix, in the record's own table
    con = connect(db)
    area = con.execute("SELECT area FROM open_items WHERE item_id = ?", (r["item_id"],)).fetchone()[0]
    assert area == ho.PREFIX + "Record and court"


def test_the_lane_is_matched_in_any_case_and_stored_as_the_folder_spells_it(world):
    db, srv = world
    assert ok(put(srv, to="  drafting AND filing "))["for_lane"] == "Drafting and filing"
    assert [x["for_lane"] for x in rows(srv)] == ["Drafting and filing"]


def test_an_unknown_lane_is_refused_with_the_lane_names(world):
    db, srv = world
    msg = refused(put(srv, to="Accounts"))
    assert "Accounts" in msg and all(n in msg for n in LANES)
    assert rows(srv) == []
    assert "no lane called" in refused(call(srv, "list_handovers", lane="Accounts"))


def test_a_case_with_no_lanes_folder_is_refused(lanes_db):
    srv = build_server(lanes_db)
    msg = refused(put(srv))
    assert "no Lanes folder" in msg


def test_empty_what_is_refused(world):
    db, srv = world
    assert "Say what" in refused(put(srv, what="   "))
    assert "Say who" in refused(put(srv, handed_by=" "))
    assert rows(srv) == []


def test_about_must_be_real_and_in_view_and_comes_back_as_a_list(world):
    db, srv = world
    assert "nothing in the record numbered K9999" in refused(put(srv, about=["K9999"]))
    con = open_case(db)
    con.close()
    con = connect(db)
    clock = con.execute("SELECT clock_id FROM clocks LIMIT 1").fetchone()[0]
    doc = con.execute("SELECT doc_id FROM documents LIMIT 1").fetchone()[0]
    con.close()
    r = ok(put(srv, about=[clock, doc, clock]))
    assert r["about"] == [clock, doc]
    got = rows(srv)[0]
    assert got["about"] == [clock, doc]
    assert refused(put(srv, what="Another thing", about=["nope"]))
    assert len(rows(srv)) == 1


def test_an_out_of_view_id_is_refused_in_about(world):
    db, srv = world
    con = connect(db)
    doc = con.execute("SELECT doc_id FROM documents LIMIT 1").fetchone()[0]
    out(con, doc)
    con.close()
    msg = refused(put(srv, about=[doc]))
    assert "taken out" in msg.lower() and rows(srv) == []


def test_an_exact_duplicate_open_handover_is_refused_naming_the_first(world):
    db, srv = world
    first = ok(put(srv, because="why"))["item_id"]
    msg = refused(put(srv, because="why"))
    assert first in msg
    assert len(rows(srv)) == 1
    assert ok(put(srv, because="a different why"))["item_id"] != first            # different words: a new one
    assert ok(put(srv, to="Discovery", because="why"))["for_lane"] == "Discovery"     # another lane: a new one
    ok(call(srv, "close_handover", item_id=first, outcome="done", what_was_done="did it", closed_by=THEM))
    assert ok(put(srv, because="why"))["item_id"] != first                       # a closed one no longer blocks


def test_closing_done_and_not_done_and_the_words_are_readable(world):
    db, srv = world
    a = ok(put(srv, what="Fill the docket", about=None))["item_id"]
    b = ok(put(srv, what="Add the order to the docket"))["item_id"]
    c = ok(put(srv, what="Third thing", to="Discovery"))["item_id"]
    r = ok(call(srv, "close_handover", item_id=a, outcome="done", what_was_done="Added DK1 to DK4 from the register", closed_by=THEM))
    assert r["outcome"] == "done" and a in r["say_to_the_person"]
    ok(call(srv, "close_handover", item_id=b, outcome="Not Done", what_was_done="The order is not in the record yet | so there is nothing to add", closed_by=THEM))
    closed = {x["item_id"]: x for x in rows(srv, status="closed")}
    assert set(closed) == {a, b}
    assert closed[a]["outcome"] == "done" and closed[a]["what_was_done"] == "Added DK1 to DK4 from the register"
    assert closed[a]["closed_by"] == THEM and closed[a]["closed_at"] and closed[a]["status"] == "closed"
    assert closed[b]["outcome"] == "not done" and closed[b]["what_was_done"] == "The order is not in the record yet | so there is nothing to add"
    assert [x["item_id"] for x in rows(srv)] == [c]
    assert {x["item_id"] for x in rows(srv, status="all")} == {a, b, c}
    assert "status must be" in refused(call(srv, "list_handovers", status="pending"))


def test_closing_keeps_the_about_ids(world):
    db, srv = world
    con = connect(db)
    clock = con.execute("SELECT clock_id FROM clocks LIMIT 1").fetchone()[0]
    con.close()
    a = ok(put(srv, about=[clock]))["item_id"]
    ok(call(srv, "close_handover", item_id=a, outcome="done", what_was_done="done it", closed_by=THEM))
    x = rows(srv, status="closed")[0]
    assert x["about"] == [clock] and x["what_was_done"] == "done it"


def test_a_plain_open_item_is_not_closed_by_this_tool(world):
    db, srv = world
    con = connect(db)
    iid = record.raise_item(con, "A file needs confirming", who="Hermes", area="files")
    con.commit()
    con.close()
    msg = refused(call(srv, "close_handover", item_id=iid, outcome="done", what_was_done="x", closed_by=THEM))
    assert "not a hand-over" in msg and "person's to close" in msg
    assert [x["status"] for x in ok(call(srv, "list_open_items", status="all")) if x["item_id"] == iid] == ["open"]
    assert "no hand-over OI9999" in refused(call(srv, "close_handover", item_id="OI9999", outcome="done", what_was_done="x", closed_by=THEM))
    assert rows(srv, status="all") == []                                           # a plain item is never listed as a hand-over


def test_closing_twice_and_a_bad_outcome_and_no_words_are_refused(world):
    db, srv = world
    a = ok(put(srv))["item_id"]
    assert "'done' or 'not done'" in refused(call(srv, "close_handover", item_id=a, outcome="maybe", what_was_done="x", closed_by=THEM))
    assert "Say what was done" in refused(call(srv, "close_handover", item_id=a, outcome="done", what_was_done="  ", closed_by=THEM))
    assert "why it was not done" in refused(call(srv, "close_handover", item_id=a, outcome="not done", what_was_done="", closed_by=THEM))
    ok(call(srv, "close_handover", item_id=a, outcome="done", what_was_done="x", closed_by=THEM))
    assert "already closed" in refused(call(srv, "close_handover", item_id=a, outcome="done", what_was_done="y", closed_by=THEM))
    assert rows(srv, status="closed")[0]["what_was_done"] == "x"


@pytest.mark.parametrize("name", ["Andy", "andy", " Andy (owner) ", "Andy, Strategy lane"])
def test_the_persons_own_name_is_refused_as_signer(world, name):
    db, srv = world
    msg = refused(put(srv, handed_by=name))
    assert "own name" in msg and "Hermes, Strategy lane" in msg
    a = ok(put(srv))["item_id"]
    assert "own name" in refused(call(srv, "close_handover", item_id=a, outcome="done", what_was_done="x", closed_by=name))
    assert [x["status"] for x in rows(srv, status="all")] == ["open"]
    assert ok(put(srv, what="Sandy is not Andy", handed_by="Sandy's helper"))["item_id"]       # a whole name only


def test_the_owner_setting_decides_whose_name_is_refused(world):
    db, srv = world
    con = connect(db)
    s = json.loads(con.execute("SELECT settings_json FROM cases").fetchone()[0] or "{}")
    s["owner"] = "Pat"
    con.execute("UPDATE cases SET settings_json = ?", (json.dumps(s),))
    con.commit()
    con.close()
    assert "own name" in refused(put(srv, handed_by="Pat"))
    assert ok(put(srv, handed_by="Andy's helper, Strategy lane"))


def test_session_start_carries_the_handovers_part(world):
    db, srv = world
    s = ok(call(srv, "session_start", given_to="Hermes"))
    assert "handovers" not in s.get("left_out", [])
    assert s["handovers"]["open"] == {"count": 0, "by_lane": {}}
    a = ok(put(srv))["item_id"]
    for i in range(12):
        ok(put(srv, what=f"Docket thing number {i}"))
    ok(put(srv, to="Discovery", what="Log the served set"))
    done = ok(put(srv, to="Settlement", what="Price the fee"))["item_id"]
    ok(call(srv, "close_handover", item_id=done, outcome="not done", what_was_done="no receipt yet", closed_by="Hermes, Settlement lane"))
    s = ok(call(srv, "session_start", given_to="Hermes"))
    h = s["handovers"]
    assert h["open"]["count"] == 14
    rc = h["open"]["by_lane"]["Record and court"]
    assert rc["count"] == 13 and len(rc["items"]) == 10 and rc["items"][0]["item_id"] == a and "3 more not shown" in rc["more"]
    assert h["open"]["by_lane"]["Discovery"]["count"] == 1 and "more" not in h["open"]["by_lane"]["Discovery"]
    cl = h["closed_in_last_14_days"]
    assert cl["count"] == 1 and cl["items"] == [{"item_id": done, "for_lane": "Settlement", "outcome": "not done", "what_was_done": "no receipt yet", "handed_by": ME}]
    assert "not for the person" in h["what_this_is"]
    assert s["case_info"]["counts"]["open_items"] == 0 and s["case_info"]["counts"]["handovers_waiting"] == 14     # not things with the person


def test_an_old_closing_drops_out_of_session_starts_recent_list(world):
    db, srv = world
    a = ok(put(srv))["item_id"]
    ok(call(srv, "close_handover", item_id=a, outcome="done", what_was_done="x", closed_by=THEM))
    con = connect(db)
    con.execute("UPDATE open_items SET closed_at = '2020-01-01T00:00:00+00:00' WHERE item_id = ?", (a,))
    con.commit()
    con.close()
    assert ok(call(srv, "session_start", given_to="Hermes"))["handovers"]["closed_in_last_14_days"]["count"] == 0
    assert len(rows(srv, status="closed")) == 1                                    # still there to list


def test_session_start_leaves_the_part_out_by_name_when_it_will_not_fit():
    parts = {"a": {"x": "y" * 400}, "handovers": {"x": "z" * 400}}
    got = plug._within(parts, spares=(("a", "a"), ("handovers", "list_handovers")), budget=900)
    assert got["left_out"] == ["a"] and got["handovers"] == parts["handovers"]       # the first spare goes; the handovers part stays whole
    tight = plug._within(parts, spares=(("a", "a"), ("handovers", "list_handovers")), budget=300)
    assert tight["left_out"] == ["a", "handovers"] and "list_handovers" in tight["handovers"]["left_out"]       # then it is named, never cut
    assert ("handovers", "list_handovers") in plug.SESSION_START_SPARES


def test_out_of_view_handovers_are_left_out_of_the_list_and_session_start(world):
    db, srv = world
    a = ok(put(srv, what="Zqhidden thing for the docket lane"))["item_id"]
    b = ok(put(srv, what="Visible thing"))["item_id"]
    con = connect(db)
    out(con, a)
    con.close()
    assert [x["item_id"] for x in rows(srv)] == [b]
    s = json.dumps(ok(call(srv, "session_start", given_to="Hermes"))["handovers"])
    assert "Zqhidden" not in s and b in s
    assert "Zqhidden" not in json.dumps(call(srv, "list_handovers", status="all"))
    assert "taken out" in refused(call(srv, "close_handover", item_id=a, outcome="done", what_was_done="x", closed_by=THEM)).lower()


def test_the_persons_counts_leave_handovers_out_and_a_separate_key_counts_them(world):
    db, srv = world
    con = connect(db)
    record.raise_item(con, "A plain item for the person", who="Hermes", area="files")
    con.commit()
    before = progress.open_register(con)
    info_before = record.case_info(con)
    con.close()
    ok(put(srv))
    ok(put(srv, to="Discovery", what="Log the set"))
    con = connect(db)
    after = progress.open_register(con)
    assert after["with_you"]["count"] == before["with_you"]["count"]
    assert after["with_you"]["open_items"]["count"] == before["with_you"]["open_items"]["count"] == 1
    assert [i["area"] for i in after["with_you"]["open_items"]["items"]] == ["files"]
    assert after["handovers_waiting"] == {"count": 2, "by_lane": {"Record and court": 1, "Discovery": 1}}
    assert after["footer"] == before["footer"]
    info = record.case_info(con)
    assert info["counts"]["open_items"] == info_before["counts"]["open_items"] == 1 and info["counts"]["handovers_waiting"] == 2
    ok_progress = progress.progress(con, who="Hermes", mark=False)
    assert ok_progress["pending"]["open_items"] == 1
    from arepo import waiting
    w = waiting.waiting_on_you(con)
    assert "hand-over" not in json.dumps(w) and "Fill the docket" not in json.dumps(w)
    con.close()
    # the raw list still shows every open item, area shown
    assert {x["area"] for x in ok(call(srv, "list_open_items"))} == {"files", "hand-over: Record and court", "hand-over: Discovery"}


def test_check_is_clean_and_counts_split_and_the_log_proves(world):
    db, srv = world
    con = connect(db)
    record.raise_item(con, "A plain item", who="Hermes", area="files")
    con.commit()
    _, blocking0, s0 = run_check(con)
    con.close()
    a = ok(put(srv))["item_id"]
    ok(put(srv, to="Discovery", what="Log the set"))
    con = connect(db)
    text, blocking, summ = run_check(con)
    assert blocking == blocking0 is not None and not blocking
    assert "1 open items need a person" in text
    assert "2 hand-overs are waiting for a lane" in text
    assert verify_audit(con)
    con.close()
    ok(call(srv, "close_handover", item_id=a, outcome="done", what_was_done="x", closed_by=THEM))
    con = connect(db)
    text, blocking, _ = run_check(con)
    assert not blocking and "1 hand-overs are waiting" in text
    assert verify_audit(con)
    con.close()


def test_check_says_nothing_about_handovers_when_there_are_none(world):
    db, srv = world
    con = connect(db)
    text, blocking, _ = run_check(con)
    assert "hand-over" not in text and not blocking


@pytest.mark.parametrize("lane", LANES)
def test_the_guard_lets_the_tray_through_in_every_lane_and_at_the_front_desk(lw, lane):
    for chat in (lane_dir(lw, lane), lw.case):
        for t in ("hand_over", "close_handover", "list_handovers"):
            for form in ("mcp_arepo_", "mcp__arepo__"):
                assert lw.ask(form + t, {"to_lane": "Strategy", "what": "x", "handed_by": "Hermes", "mark": False, "for_lane": lane.upper()}, chat=chat) is None, (lane, t)


@pytest.mark.parametrize("lane", LANES)
def test_a_lane_closes_only_the_handovers_addressed_to_it_and_the_front_desk_any(lw, lane):
    other = next(n for n in LANES if n != lane)
    for form in ("mcp_arepo_", "mcp__arepo__"):
        for args in ({"item_id": "OI1", "for_lane": other}, {"item_id": "OI1"}, {"item_id": "OI1", "for_lane": ""}):
            a = lw.ask(form + "close_handover", args, chat=lane_dir(lw, lane))
            assert a is not None and a["action"] == "block" and f"this is the {lane} lane" in a["message"] and "for_lane" in a["message"], (lane, args)
            assert lw.ask(form + "close_handover", args, chat=lw.case) is None                      # the front desk is in no lane
        assert lw.ask(form + "hand_over", {"to_lane": other, "what": "x", "handed_by": "Hermes"}, chat=lane_dir(lw, lane)) is None


def test_the_plug_refuses_a_close_that_names_the_wrong_lane_so_the_guards_check_can_be_trusted(world):
    db, srv = world
    a = ok(put(srv, what="Zqtray wrong lane one"))["item_id"]                                            # for Record and court
    msg = refused(call(srv, "close_handover", item_id=a, outcome="done", what_was_done="x", closed_by=ME, for_lane="Strategy"))
    assert "is for the Record and court lane, not Strategy" in msg and "Nothing was closed" in msg
    assert [x["item_id"] for x in rows(srv)] == [a]
    ok(call(srv, "close_handover", item_id=a, outcome="done", what_was_done="x", closed_by=THEM, for_lane="record and COURT"))
    assert rows(srv) == []


def test_because_is_joined_to_what_as_a_sentence(world):
    db, srv = world
    ok(put(srv, what="Zqtray join one", because="first why"))
    ok(put(srv, what="Zqtray join two.", because="second why"))
    ok(put(srv, what="Zqtray join three"))
    assert [x["what"] for x in rows(srv)] == ["Zqtray join one. Because: first why", "Zqtray join two. Because: second why", "Zqtray join three"]


def test_the_guard_still_refuses_a_record_tool_in_the_strategy_lane(lw):
    a = lw.ask("mcp_arepo_add_arrival", {}, chat=lane_dir(lw, "Strategy"))
    assert a is not None and a["action"] == "block"
    assert core.PLUG_HANDOVER == frozenset({"hand_over", "close_handover"}) and "list_handovers" in core.PLUG_READS
    assert not core.PLUG_HANDOVER & (core.PLUG_READS | core.PLUG_WORKBENCH | core.PLUG_RECORD | core.PLUG_PROPOSE)


def test_the_rules_text_has_the_new_rule_once():
    lines = [l for l in plug.RULES.splitlines() if l.startswith("41. ")]
    assert len(lines) == 1 and "hand_over" in lines[0] and "close_handover" in lines[0] and "handovers part" in lines[0]
    assert "front desk" in lines[0]
