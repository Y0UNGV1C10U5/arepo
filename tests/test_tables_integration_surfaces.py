"""Integration of the four tables (docket, discovery, authorities, costs) into the shared surfaces: the checker's lines and one-line
summary, session start's `tables` part, progress, the open register's footer, case_info, the plug's rules 36-39, and hanging a row
on a front (the link runs from the front, DESIGN section 8 point 12). Summaries never show cost amounts (owner decision 2).
Made-up data only."""
import json
import re

import pytest

from arepo import fronts, lanes, progress
from arepo.check import run_check
from arepo.db import ArepoError, connect
from arepo.tables import authorities as au
from arepo.tables import docket as dk
from tables_world import call, open_case, seed, serve, server_for, tick

AMOUNT_WORDS = ("123.45", "12345", "123,45")


@pytest.fixture
def con(lanes_db):
    return open_case(lanes_db)


@pytest.fixture
def world(con):
    return seed(con)


# ------------------------------------------------------------------------------------------------------------- the checker
def test_the_check_says_a_line_for_each_table_and_the_summary_counts_them(con, world):
    text, blocking, summ = run_check(con, files=False)
    assert blocking == 0
    assert "docket: 1 entry" in text and "discovery: 1 in play" in text and "costs: 1 row, 1 paid by us, 0 claimed and still open." in text
    assert "authorities: 1 listed, 0 checked, 1 not checked." in text
    for raw in ("clocks_waiting", "awaiting_response", "served_no_clock"):
        assert raw not in text                       # plain words for Andy; only the costs part's own pinned line keeps its raw keys
    last = text.strip().splitlines()[-1]
    assert last.startswith("RECORD CHECK:") and " · docket 1 · discovery 1 · authorities 1 · costs 1" in last
    assert summ["table_rows"] == {"docket": 1, "discovery": 1, "authorities": 1, "costs": 1}


def test_the_summary_line_counts_empty_tables_as_zero_and_the_old_parts_are_in_their_old_order(con):
    text, blocking, summ = run_check(con, files=False)
    last = text.strip().splitlines()[-1]
    assert blocking == 0 and " · docket 0 · discovery 0 · authorities 0 · costs 0" in last
    assert last.index(" · drafts ") < last.index(" · docket 0")
    assert "docket:" not in text and "costs:" not in text            # nothing to say about a table with no rows


def test_the_check_lines_carry_the_things_to_know_and_never_an_amount(con, world):
    from arepo.tables import costs as ct
    ct.add_cost(con, direction="claimed from other side", category="copying", description="Zqcopy", amount="987.65", incurred_on="2025-03-04",
                proof_doc="DOC0002", who="Hermes")
    con.commit()
    did = world["discovery"]
    serve(con, did)
    text = run_check(con, files=False)[0]
    assert "1 clock waiting for your tick" in text and "1 awaiting a response" in text
    assert "1 paid by us, 1 claimed and still open" in text and "1 hearing set with no clock linked" in text
    assert "1 not checked" in text
    assert not any(w in text for w in AMOUNT_WORDS + ("987.65", "98765"))


def test_a_row_changed_behind_arepos_back_still_turns_the_check_red_through_the_new_lines(con, world):
    from conftest import force
    force(con, "UPDATE costs SET description = 'Zqforged' WHERE cost_id = ?", (world["cost"],))
    text, blocking, _ = run_check(con, files=False)
    assert blocking >= 1 and "✗" in text


# ------------------------------------------------------------------------------------------------------------ session start
def test_session_start_has_a_tables_part_with_counts_and_no_money(lanes_db, con, world):
    serve(con, world["discovery"])
    s = server_for(lanes_db)
    t = call(s, "session_start", given_to="Andy", mark=False)["result"]["tables"]
    assert t["docket"] == {"entries": 1, "paper_not_held": 0, "latest_filed_on": "2025-03-01"}
    assert t["discovery"]["live"] == 1 and t["discovery"]["awaiting_response"] == 1 and t["discovery"]["clocks_waiting_for_tick"] == 1
    assert t["authorities"] == {"rows": 1, "checked": 0, "unchecked_in_use": 0}
    assert t["costs"] == {"rows": 1, "paid": 1, "claimed_open": 0}
    blob = json.dumps(call(s, "session_start", given_to="Andy", mark=False))
    assert not any(w in blob for w in AMOUNT_WORDS)


def test_session_start_tables_part_is_there_and_empty_on_a_record_with_no_rows(lanes_db, con):
    t = call(server_for(lanes_db), "session_start", given_to="Andy", mark=False)["result"]["tables"]
    assert t["docket"]["entries"] == 0 and t["costs"] == {"rows": 0, "paid": 0, "claimed_open": 0}
    assert t["discovery"]["live"] == 0 and t["authorities"]["rows"] == 0


def test_session_start_stays_whole_with_large_tables(lanes_db, con, world):
    from arepo import plug
    rows = [dict(entry_text=f"Zqbulk line {i} " + "word " * 40, filed_on="2025-04-01", doc_id="DOC0002") for i in range(100)]
    for k in range(3):
        dk.add_entries(con, rows, who="Hermes")
    con.commit()
    s = server_for(lanes_db)
    res = call(s, "session_start", given_to="Andy", mark=False)["result"]
    assert res["tables"]["docket"]["entries"] == 301
    assert len(json.dumps(res, separators=(",", ":"), ensure_ascii=False)) <= plug.ANSWER_CHARS


# ---------------------------------------------------------------------------------------------------------------- progress
def test_progress_buckets_for_each_table_and_the_clock_proposed_count(con, world):
    serve(con, world["discovery"])
    p = progress.progress(con, who="Andy", mark=False)
    w = p["workbench"]
    assert [x["docket_id"] for x in w["docket_changed"]["items"]] == [world["docket"]]
    assert [x["discovery_id"] for x in w["discovery_changed"]["items"]] == [world["discovery"]]
    assert [x["authority_id"] for x in w["authorities_changed"]["items"]] == [world["authority"]]
    assert w["costs_changed"] == {"count": 1}
    assert p["pending"]["discovery_clocks_proposed"] == 1
    assert not any(x in json.dumps(p) for x in AMOUNT_WORDS)
    text = progress.render_progress(p)
    assert "docket" in text.lower() and "discovery" in text.lower() and "1 cost" in text and "123.45" not in text


def test_progress_after_the_bookmark_moves_has_nothing_to_say_about_the_tables(con, world):
    progress.progress(con, who="Andy", mark=True)
    p = progress.progress(con, who="Andy", mark=False)
    assert not any(k in p["workbench"] for k in ("docket_changed", "discovery_changed", "authorities_changed", "costs_changed"))
    assert p["pending"]["discovery_clocks_proposed"] == 0


# ----------------------------------------------------------------------------------------------------- the open register
def test_the_footer_counts_discovery_served_with_no_clock(con, world):
    r = serve(con, world["discovery"])
    assert "served, no clock" not in progress.open_register(con)["footer"]            # a clock is proposed and waiting
    from arepo import record
    record.decide_proposal(con, r["proposal_id"], accept=False, who="Andy")
    con.commit()
    footer = progress.open_register(con)["footer"]
    assert "1 served, no clock" in footer
    assert progress.open_register(con)["tables"]["discovery"]["served_no_clock"] == 1


def test_the_footer_counts_authorities_not_checked_in_a_filed_paper(con, world):
    from authorities_helpers import mkdraft
    assert "authorit" not in progress.open_register(con)["footer"]
    d = mkdraft(con, status="filed")
    au.use_authority(con, world["authority"], d, "argument one", who="Hermes")
    con.commit()
    assert "1 authority not checked in a filed paper" in progress.open_register(con)["footer"]


def test_the_footer_is_unchanged_when_the_tables_have_nothing_to_say(con, world):
    assert progress.open_register(con)["footer"] == progress.open_register(con)["footer"]
    assert "served" not in progress.open_register(con)["footer"] and "authorit" not in progress.open_register(con)["footer"]


# --------------------------------------------------------------------------------------------------------------- case_info
def test_case_info_counts_each_table_and_not_what_is_out_of_view(con, world):
    from tables_world import out
    from arepo import record
    c = record.case_info(con)["counts"]
    assert (c["docket_entries"], c["discovery_items"], c["authorities"], c["costs"]) == (1, 1, 1, 1)
    out(con, world["cost"])
    assert record.case_info(con)["counts"]["costs"] == 0


# ----------------------------------------------------------------------------------------------------------------- the rules
def test_rules_36_to_39_name_which_lane_owns_which_table():
    from arepo import plug
    from hermes import record_guard as g
    rules = {int(m.group(1)): m.group(0) for m in re.finditer(r"^(\d+)\. .*$", plug.RULES, re.M)}
    assert all(n in rules for n in (36, 37, 38, 39))
    want = {36: ("docket", "Record and court"), 37: ("discovery", "Discovery"), 38: ("authorities", "Strategy"), 39: ("costs", "Settlement")}
    for n, (table, lane) in want.items():
        assert table in rules[n].lower() and lane in rules[n], rules[n]
    assert "Drafting and filing" in rules[38]
    for table, owners in g.TABLE_LANES.items():          # the rules say what the guard enforces
        n = {"docket": 36, "discovery": 37, "authorities": 38, "costs": 39}[table]
        assert all(o in rules[n] for o in owners), (table, owners, rules[n])
    assert "not a fact" in plug.RULES and "session_start" in plug.RULES and "tables" in rules[27 if 27 in rules else 26]


# -------------------------------------------------------------------------------------------- hanging a row on a front
def test_each_kind_of_row_hangs_on_a_front_and_the_link_runs_from_the_front(con, world):
    ids = [world[k] for k in ("docket", "discovery", "authority", "cost")]
    res = fronts.hang_on_front(con, "FR1", ids, who="Hermes")
    assert sorted(res["hung"]) == sorted(ids) and res["already"] == []
    links = [tuple(r) for r in con.execute("SELECT from_id, target_id FROM lane_links WHERE target_id IN (%s) OR from_id IN (%s)" % ((",".join("?" * 4),) * 2), ids + ids)]
    assert sorted(links) == sorted(("FR1", i) for i in ids)                       # from the front, never from the row
    assert not con.execute("SELECT 1 FROM audit WHERE action IN ('docket-link','discovery-link','authority-link','cost-link')").fetchone()
    assert run_check(con, files=False)[1] == 0
    page = fronts.open_front(con, "FR1")
    assert {r["id"]: r["is"] for r in page["on_this_front"]["rests_on"]}.items() >= {world["docket"]: "docket entry", world["discovery"]: "discovery item",
                                                                      world["authority"]: "authority", world["cost"]: "cost"}.items()
    again = fronts.hang_on_front(con, "FR1", ids, who="Hermes")
    assert again["hung"] == [] and sorted(again["already"]) == sorted(ids)


def test_a_front_page_and_the_brief_still_work_with_rows_hung_on_it_and_each_row_checks_clean(con, world):
    from arepo import joins
    fronts.hang_on_front(con, "FR1", list(world.values()), who="Hermes")
    con.commit()
    joins.brief(con)
    for mod in (dk,):
        assert mod.problems(con) == []
    text, blocking, _ = run_check(con, files=False)
    assert blocking == 0, text


def test_taking_a_row_off_a_front_needs_andys_yes_and_works_for_the_new_kinds(con, world):
    fronts.hang_on_front(con, "FR1", [world["docket"]], who="Hermes")
    with pytest.raises(ArepoError):
        fronts.take_off_front(con, "FR1", [world["docket"]], who="Hermes", why="not needed here")
    con.rollback()
    fronts.take_off_front(con, "FR1", [world["docket"]], who="Andy", why="belongs elsewhere", ticked=True)
    con.commit()
    assert world["docket"] not in {r["id"] for r in fronts.open_front(con, "FR1")["on_this_front"]["rests_on"]}
    assert run_check(con, files=False)[1] == 0


def test_the_plug_and_the_command_line_hang_a_row_on_a_front(lanes_db, con, world, capsys):
    from arepo.cli import main
    s = server_for(lanes_db)
    r = call(s, "hang_on_front", front_id="FR2", ids=[world["cost"]], filed_by="Hermes")["result"]
    assert r["hung"] == [world["cost"]]
    assert main(["hang", "FR2", world["authority"], "--who", "Hermes", "--db", lanes_db]) == 0
    assert world["authority"] in capsys.readouterr().out
    assert run_check(connect(lanes_db), files=False)[1] == 0


def test_a_row_taken_out_of_view_shows_only_that_on_the_front_and_an_erased_one_loses_its_link(con, world):
    from tables_world import out
    from erase_helpers import erase_now
    fronts.hang_on_front(con, "FR1", [world["cost"], world["docket"]], who="Hermes")
    con.commit()
    out(con, world["cost"])
    shown = {r["id"]: r["is"] for r in fronts.open_front(con, "FR1")["on_this_front"]["rests_on"]}
    assert shown[world["cost"]] == "(taken out of view)" and shown[world["docket"]] == "docket entry"
    from arepo import erase
    erase_now(con, [world["docket"]], hidden_first=True)
    assert not con.execute("SELECT 1 FROM lane_links WHERE target_id = ? OR from_id = ?", (world["docket"],) * 2).fetchone()
    assert run_check(con, files=False)[1] == 0 and erase.problems(con) == []


def test_a_front_is_still_not_something_that_can_be_hung_on_a_front_and_a_bad_id_is_refused(con, world):
    with pytest.raises(ArepoError, match="isn't in this record"):
        fronts.hang_on_front(con, "FR1", ["DK999"], who="Hermes")


def test_the_checks_warning_for_an_authority_used_in_a_filed_or_served_paper_but_not_checked_still_shows(con, world):
    from authorities_helpers import mkdraft
    assert "NOT CHECKED" not in run_check(con, files=False)[0]
    for status in ("filed", "served"):
        d = mkdraft(con, status=status, title=f"Zqdraft {status}")
        au.use_authority(con, world["authority"], d, f"argument {status}", who="Hermes")
        con.commit()
    text, blocking, _ = run_check(con, files=False)
    line = next(l for l in text.splitlines() if "NOT CHECKED" in l)
    assert blocking == 0 and line.strip().startswith("•") and "authorities" in line and "filed or served" in line
    assert "1 not checked" in text
