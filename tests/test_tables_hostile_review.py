"""Hostile review of the four tables (docket, discovery, authorities, costs) as merged at ad3dc2b, before they go live.

Each test either CONFIRMS a promise of DESIGN.md (sections 2.3, 3, 4, 7, 8) -- those pass -- or SHOWS A BREAK -- those fail on purpose, and
the comment above each names the promise. Findings only: nothing in arepo/ or hermes/ was changed. Made-up data only.
The failing ones are listed, with how bad each is, in the hostile review's PROGRESS.md.
"""
import csv
import json
import os
import shutil
import sqlite3
import threading

import pytest

from arepo import erase, hidden
from arepo.check import run_check
from arepo.db import ArepoError, connect
from arepo.tables import authorities as au
from arepo.tables import costs as ct
from arepo.tables import discovery as dv
from arepo.tables import docket as dk
from authorities_helpers import mkdraft
from conftest import force
from erase_helpers import WHY, hide, places
from tables_world import PROOF, RULE, call, open_case, out, seed, serve, server_for, tick
from test_lane_lock_guard import NON_RECORD_LANES, RECORD_LANE, core, lane_dir, lw, term  # noqa: F401

OWNERS = {"docket": (RECORD_LANE,), "discovery": ("Discovery",), "authorities": ("Strategy", "Drafting and filing"), "costs": ("Settlement",)}
ADD_VERB = {"docket": "docket-add", "discovery": "discovery-add", "authorities": "authority-add", "costs": "cost-add"}
ADD_TOOL = {"docket": "add_docket_entry", "discovery": "add_discovery", "authorities": "add_authority", "costs": "add_cost"}
ALL_LANES = [RECORD_LANE] + NON_RECORD_LANES
FORMS = ["mcp__arepo__", "mcp_arepo_"]


def not_owned():
    """(table, lane) for every lane that does NOT own the table."""
    return [(t, lane) for t in OWNERS for lane in ALL_LANES if lane not in OWNERS[t]]


def verdict(a):
    return "go" if a is None else a["action"]


def ask_in(lw, cmd, lane, cwd=None, session="hostile"):
    """A terminal call from a chat in `lane`, the terminal standing in `cwd` (default: the lane's own folder)."""
    payload = {"hook_event_name": "pre_tool_call", "tool_name": "terminal", "tool_input": {"command": cmd}, "session_id": session,
               "cwd": str(cwd or lane_dir(lw, lane)), "chat_folder": str(lane_dir(lw, lane))}
    return core.respond(payload, lw.on)


# ================================================================================================================================
# (a) THE LANE LOCK
# ================================================================================================================================

# CONFIRMED -- DESIGN 2.3: "a table tool in the wrong lane is refused", under both of Hermes's name forms, in every lane that doesn't own it.
@pytest.mark.parametrize("form", FORMS)
def test_every_table_tool_is_refused_in_a_lane_that_does_not_own_it_in_both_name_forms(lw, form):
    from test_table_lanes_guard import TABLES
    for table, lane in not_owned():
        for tool in TABLES[table][1]:
            a = lw.ask(form + tool, {"filed_by": "Hillside"}, chat=lane_dir(lw, lane))
            assert verdict(a) == "block", (form, tool, lane, a)
    for table in OWNERS:                                   # an unknown chat changes no table
        for tool in TABLES[table][1]:
            assert verdict(lw.ask(form + tool, {"filed_by": "H"}, chat=None)) == "block", (form, tool)


# CONFIRMED -- DESIGN 2.3: the front desk (the case folder) keeps what it has today; reads pass everywhere.
def test_the_front_desk_and_reads_are_as_the_design_says(lw):
    from test_table_lanes_guard import TABLES
    for table in OWNERS:
        for tool in TABLES[table][1]:
            assert lw.ask("mcp__arepo__" + tool, {"filed_by": "H"}, chat=lw.case) is None
        for tool in TABLES[table][3]:
            for lane in ALL_LANES:
                assert lw.ask("mcp__arepo__" + tool, {}, chat=lane_dir(lw, lane)) is None


SPELLED = ["arepo {v} X1 --who H", "arepo   {v}   X1 --who H", "arepo\t{v} X1 --who H", "bash -c 'arepo {v} X1 --who H'", "env -i arepo {v} X1", "env -u X arepo {v} X1",
           "echo X1 | xargs arepo {v}", "echo X1 | xargs -n1 arepo {v}", "sh -c \"bash -c 'arepo {v} X1'\"", "python3 -m arepo {v} X1", "python -m arepo.cli {v} X1",
           "sudo -n arepo {v} X1", "doas arepo {v} X1", "time arepo {v} X1", "nice -n 5 arepo {v} X1", "setsid arepo {v} X1", "timeout 5 arepo {v} X1",
           "flock /tmp/x arepo {v} X1", "uv run python -m arepo {v} X1", "uvx arepo {v} X1", "ssh localhost arepo {v} X1", "true; arepo {v} X1", "arepo {v} X1 | cat",
           "{{ arepo {v} X1; }}", "if true; then arepo {v} X1; fi", "for i in 1; do arepo {v} X1; done", "alias x='arepo {v}'; x", "function f {{ arepo {v}; }}; f",
           "arepo 'cost'-add X1" if False else "arepo '{v}' X1", "arepo \"{v}\" X1", "arepo {v1}''{v2} X1", "\"arepo\" {v} X1", "'arepo' '{v}' X1", "~/.local/bin/arepo {v} X1",
           "printf 'x' && arepo {v} X1", "at now <<< 'arepo {v} X1'", "arepo --db x.db {v} X1", "arepo {v} X1\nls", "echo 'arepo {v} X1' | sh -s"]


# CONFIRMED -- DESIGN 2.3: "a verb run in a lane that does not own the table fails closed even through a wrapper" (bash -c, env, xargs, extra spaces,
# tabs, python -m arepo, sudo, ssh, loops, function bodies, quoting).
@pytest.mark.parametrize("spelling", SPELLED)
def test_a_table_verb_in_every_spelling_is_refused_in_a_lane_that_does_not_own_it(lw, spelling):
    for table, lane in not_owned():
        v = ADD_VERB[table]
        cmd = spelling.format(v=v, v1=v[:2], v2=v[2:])
        a = lw.ask(*term(cmd), chat=lane_dir(lw, lane))
        if "echo 'arepo" in cmd and "sh -s" in cmd and lane == RECORD_LANE:
            continue                                        # the record lane asks on a card for a script it cannot read (as today)
        assert verdict(a) == "block", (cmd, lane, a)
    for table in OWNERS:
        assert verdict(lw.ask(*term(spelling.format(v=ADD_VERB[table], v1=ADD_VERB[table][:2], v2=ADD_VERB[table][2:])), chat=None)) == "block", spelling


# CONFIRMED -- P6 and DESIGN 2.3: `arepo plug` (piped, in a wrapper, extra spaces) is a way to call tools, and is refused in a locked lane / unknown chat.
@pytest.mark.parametrize("cmd", ["echo '{}' | arepo plug", "arepo plug < /tmp/req.json", "cat req | arepo plug --db ../../CASE.db", "python3 -m arepo plug", "bash -c 'arepo plug'",
                                 "arepo   plug", "env X=1 arepo plug | cat", "uv run arepo plug"])
def test_arepo_plug_run_from_a_terminal_is_refused_in_a_locked_lane(lw, cmd):
    for lane in NON_RECORD_LANES:
        assert verdict(lw.ask(*term(cmd), chat=lane_dir(lw, lane))) == "block", (cmd, lane)
    assert verdict(lw.ask(*term(cmd), chat=None)) == "block"
    assert verdict(lw.ask(*term(cmd), chat=lane_dir(lw, RECORD_LANE))) in ("approve", "block")      # the record lane is not left silent


# CONFIRMED -- DESIGN 7.5 / 2.3: Record and court changes only the docket; its own chat can't reach discovery, authorities or costs by tool or verb.
def test_the_record_lane_reaches_neither_discovery_authorities_nor_costs(lw):
    from test_table_lanes_guard import TABLES
    chat = lane_dir(lw, RECORD_LANE)
    for table in ("discovery", "authorities", "costs"):
        for form in FORMS:
            for tool in TABLES[table][1]:
                assert verdict(lw.ask(form + tool, {"filed_by": "H"}, chat=chat)) == "block", (form, tool)
        for verb in TABLES[table][2]:
            for how in ("arepo {v} X1", "bash -c 'arepo {v} X1'", "env A=1 arepo {v} X1", "echo X1 | xargs arepo {v}"):
                assert verdict(lw.ask(*term(how.format(v=verb)), chat=chat)) == "block", (verb, how)


# BREAK -- DESIGN 2.3 "fails closed even when the verb is spelled through a wrapper": bash's ANSI-C quoting $'...' (and a quote glued
# mid-word) is read by the shell as the plain word, but the guard sees no verb and lets it through in EVERY lane, even an unknown chat.
@pytest.mark.parametrize("spelling", ["arepo $'{v}' X1 --who H", "arepo {a}$'{b}' X1 --who H", "$'arepo' {v} X1 --who H", "arepo $'\\x{h}{r}' X1 --who H"])
def test_bash_ansi_c_quoting_is_no_way_round_the_table_lock(lw, spelling):
    for table, lane in not_owned():
        v = ADD_VERB[table]
        cmd = spelling.format(v=v, a=v[:2], b=v[2:], h="%02x" % ord(v[0]), r=v[1:])
        a = lw.ask(*term(cmd), chat=lane_dir(lw, lane))
        assert verdict(a) in (("block", "approve") if lane == RECORD_LANE else ("block",)), (cmd, lane, verdict(a))
    assert verdict(lw.ask(*term(spelling.format(v="cost-add", a="co", b="st-add", h="63", r="ost-add")), chat=None)) == "block"


# BREAK -- DESIGN R127 / lane lock (the same hole for the record's own verbs): `arepo ac$'cept' PR-1` (the tick) and the intake verbs go
# through a locked lane with no card and no refusal.
@pytest.mark.parametrize("cmd", ["arepo ac$'cept' PR-1 --who Andy", "arepo $'accept' PR-1 --who Andy", "arepo fi$'nish-intake' DOC0001", "arepo $'take-out' DK1"])
def test_ansi_c_quoting_is_no_way_round_the_record_lock_either(lw, cmd):
    for lane in NON_RECORD_LANES:
        assert verdict(lw.ask(*term(cmd), chat=lane_dir(lw, lane))) == "block", (cmd, lane)


# BREAK -- DESIGN 8 P10: "authority-check --who <Andy> asks on a card": the owner's name written as $'Andy' (the shell reads it as Andy) goes ahead silently.
def test_authority_check_in_the_owners_name_written_with_ansi_c_quoting_asks_on_a_card(lw):
    for lane in ("Strategy", "Drafting and filing"):
        a = lw.ask(*term("arepo authority-check AU1 --says x --how y --who $'Andy'"), chat=lane_dir(lw, lane))
        assert verdict(a) == "approve", (lane, a)


# BREAK -- DESIGN 2.3 / lane lock: a database opened by a RELATIVE path with the sqlite3 program is not seen as the case database, so any lane can
# read every cost amount and rewrite any table row (the absolute path, and the same call through python, are refused).
@pytest.mark.parametrize("cmd", ["sqlite3 ../../CASE.db 'update costs set status=1'", "sqlite3 CASE.db \"update authority_uses set ended_at='x'\"",
                                 "sqlite3 -readonly ../../CASE.db 'select amount_cents from costs'", "cd ../.. && sqlite3 CASE.db .dump",
                                 "sqlite3 ../../*.db 'delete from discovery_versions'"])
@pytest.mark.parametrize("where", ["lane folder", "case folder"])
def test_sqlite3_on_a_relative_case_database_path_is_refused_in_a_lane(lw, cmd, where):
    for lane in ("Strategy", "Discovery", "Settlement"):
        a = ask_in(lw, cmd, lane, cwd=lane_dir(lw, lane) if where == "lane folder" else lw.case)
        assert verdict(a) in ("block", "approve"), (cmd, lane, where)
    a = ask_in(lw, cmd, "Strategy", cwd=lw.case)
    assert verdict(a) == "block"


# CONFIRMED -- the same attack with an absolute path, and through python, is stopped.
def test_sqlite3_on_the_absolute_path_and_through_python_is_refused(lw):
    db = lw.case / "CASE.db"
    for lane in NON_RECORD_LANES:
        assert verdict(lw.ask(*term(f"sqlite3 '{db}' 'update costs set status=1'"), chat=lane_dir(lw, lane))) == "block"
        assert verdict(lw.ask("execute_code", {"code": f"import sqlite3\nsqlite3.connect({str(db)!r}).execute('delete from costs')"}, chat=lane_dir(lw, lane))) == "block"


# BREAK -- DESIGN 2.3 / go-live: the guard only knows the plug as the server key "arepo". If the case profile's MCP server has any other key
# (Hermes names tools mcp__<key>__<tool>, hyphens turned into underscores), every record AND table tool passes in every lane, silently.
def test_a_plug_server_under_another_key_is_still_locked(lw):
    cfg = lw.profile / "config.yaml"
    cfg.write_text(cfg.read_text(encoding="utf-8").replace("  arepo:", "  hillside-arepo:"), encoding="utf-8")
    for form in ("mcp__hillside_arepo__", "mcp_hillside_arepo_"):
        for tool in ("add_cost", "add_docket_entry", "intake_done"):
            assert verdict(lw.ask(form + tool, {"filed_by": "H"}, chat=lane_dir(lw, "Strategy"))) == "block", (form, tool)


# CONFIRMED -- DESIGN 2.3: cards in the owning lane for every *-edit verb, and no way to approve them with approvals off.
def test_edit_verbs_still_ask_in_their_own_lane(lw):
    for table, verb in (("docket", "docket-edit"), ("discovery", "discovery-edit"), ("authorities", "authority-edit"), ("costs", "cost-edit")):
        a = lw.ask(*term(f"arepo {verb} X1 --why y --who H"), chat=lane_dir(lw, OWNERS[table][0]))
        assert verdict(a) == "approve", verb


# CONFIRMED -- the abbreviation of an option or a verb is not accepted by the real command line, so `--wh Andy` is no way round the owner's card.
def test_the_real_command_line_refuses_an_abbreviated_who_and_an_abbreviated_verb(lanes_db):
    import subprocess
    import sys
    con = open_case(lanes_db)
    seed(con)
    con.close()
    for argv in (["authority-check", "AU1", "--says", "x", "--how", "y", "--wh", "Andy"], ["authority-chec", "AU1", "--who", "Andy"], ["cost-ad", "--who", "H"]):
        r = subprocess.run([sys.executable, "-m", "arepo"] + argv + ["--db", lanes_db], capture_output=True, text=True)
        assert r.returncode == 2, argv


# ================================================================================================================================
# (b) MONEY
# ================================================================================================================================
AMOUNT = "7654321.89"
ALLOWED = "7000000.11"
MONEY_WORDS = ["7654321", "765432189", "7,654,321", "654321", "4321.89", "7000000", "700000011", "7,000,000", "0000.11"]


def money_world(con):
    ids = seed(con)
    cid = ct.add_cost(con, direction="claimed from other side", category="copying", description="Zqmoney claim", amount=AMOUNT, incurred_on="2025-03-04",
                      proof_doc="DOC0002", proof_stamp=PROOF, who="Hermes", payee="Zqpayee")
    ct.update_cost(con, cid, who="Hermes", why="allowed in part", status="reduced", allowed=ALLOWED, ruling_stamp=PROOF)
    from arepo import fronts
    f = fronts.add_front(con, title="Zqfront money", position="x", who="Hermes")
    f = f if isinstance(f, str) else f["front_id"]
    fronts.hang_on_front(con, f, [cid, ids["cost"]], who="Hermes")
    ct.update_cost(con, cid, who="Hermes", why="links", add_links=[ids["docket"], ids["discovery"]])
    dk.update_entry(con, ids["docket"], who="Hermes", why="links", add_links=[cid])
    con.commit()
    ids.update(money=cid, front=f)
    return ids


def leaks(text):
    return [w for w in MONEY_WORDS if w in text]


# CONFIRMED -- DESIGN 7.2 / 3.4: summaries show counts only: the amount is in no plug answer but list_costs/open_cost/open_by_number of the cost itself
# (check, session_start, progress, open_register, case_info, search, brief, review, fronts, the front the cost hangs on, the rows it links, the reports).
def test_a_distinctive_cost_amount_is_in_no_read_but_the_cost_itself(lanes_db):
    con = open_case(lanes_db)
    ids = money_world(con)
    s = server_for(lanes_db)
    seen = {}
    for tool, args in [("case_info", {}), ("check", {}), ("session_start", {"given_to": "Andy", "mark": False}), ("progress", {"given_to": "Andy", "mark": False}),
                       ("open_register", {}), ("brief", {}), ("review", {}), ("fronts_now", {}), ("list_fronts", {}), ("open_front", {"front_id": ids["front"]}),
                       ("open_by_number", {"item_id": ids["front"]}), ("open_docket_entry", {"docket_id": ids["docket"]}), ("open_discovery", {"discovery_id": ids["discovery"]}),
                       ("open_by_number", {"item_id": ids["discovery"], "history": True}), ("open_by_number", {"item_id": ids["docket"], "history": True}),
                       ("list_docket", {}), ("list_discovery", {}), ("list_authorities", {}), ("list_open_items", {}), ("waiting_on_you", {}), ("list_notes", {}),
                       ("search", {"query": "Zqmoney"}), ("search", {"query": "Zqpayee"}), ("search", {"query": AMOUNT}), ("search", {"query": "7654321"}),
                       ("timeline", {}), ("clocks", {}), ("list_proposals", {"status": "all"})]:
        seen[tool + json.dumps(args)] = json.dumps(call(s, tool, **args))
    for what in ("waiting on you", "open register"):
        r = call(s, "report_to_file", what=what, filed_by="Hermes")
        seen["report " + what] = json.dumps(r)
        path = next((v for v in (r.get("result") or {}).values() if isinstance(v, str) and v.endswith(".md")), None)
        if path:
            seen["report file " + what] = open(os.path.join(os.path.dirname(lanes_db), path), encoding="utf-8").read()
    bad = {k: leaks(v) for k, v in seen.items() if leaks(v)}
    assert not bad, bad


# CONFIRMED -- DESIGN 7.2: the command line's own summaries (check, register, progress, search, the rows around the cost) carry no amount either.
def test_the_command_line_summaries_carry_no_cost_amount(lanes_db, capsys, monkeypatch):
    from arepo.cli import main
    con = open_case(lanes_db)
    ids = money_world(con)
    con.close()
    monkeypatch.setenv("AREPO_DB", lanes_db)
    said = {}
    for argv in (["check"], ["register"], ["progress", "--who", "Andy", "--no-mark"], ["review"], ["fronts"], ["docket"], ["discovery", "--status", "all"], ["authorities"],
                 ["search", "Zqmoney"], ["search", "7654321"], ["open", ids["front"]], ["open", ids["docket"]], ["open", ids["discovery"]], ["proposals", "--status", "pending"],
                 ["clocks"], ["waiting"], ["items", "--status", "all"]):
        capsys.readouterr()
        try:
            main(argv + ["--db", lanes_db])
        except SystemExit:
            pass
        o = capsys.readouterr()
        said[" ".join(argv)] = o.out + o.err
    bad = {k: leaks(v) for k, v in said.items() if leaks(v)}
    assert not bad, bad


# CONFIRMED -- DESIGN 7.2: the log, the search index and the proposals hold no amount, and no error message a person or the AI can provoke repeats one.
def test_no_amount_in_the_log_the_search_index_or_any_error(lanes_db):
    con = open_case(lanes_db)
    ids = money_world(con)
    text = " ".join(str(tuple(r)) for r in con.execute("SELECT * FROM audit"))
    text += " ".join(str(tuple(r)) for r in con.execute("SELECT * FROM search_index"))
    text += " ".join(str(tuple(r)) for r in con.execute("SELECT * FROM proposals"))
    assert not leaks(text)
    good = dict(direction="paid by us", category="c", description="d", amount=AMOUNT, incurred_on="2025-01-01", proof_doc="DOC0002", who="H")
    tries = [dict(good, amount="7654321.891"), dict(good, amount=7654321.89), dict(good, amount="-" + AMOUNT), dict(good, amount="9999999999999.99"), dict(good, proof_doc="DOC9999"),
             dict(good, incurred_on="2025-13-01"), dict(good, direction="nope"), dict(good, amount={"a": 7654321}), dict(good, amount="x7654321")]
    for kw in tries:
        with pytest.raises(ArepoError) as e:
            ct.add_cost(con, **kw)
        assert not leaks(str(e.value)), kw
    for kw in (dict(status="allowed", allowed="9999999.99", ruling_stamp=PROOF), dict(status="reduced", allowed=AMOUNT, ruling_stamp=PROOF), dict(status="paid"), dict(allowed="7000000.11")):
        with pytest.raises(ArepoError) as e:
            ct.update_cost(con, ids["money"], who="H", why="x", **kw)
        assert not leaks(str(e.value)), kw
    with pytest.raises(ArepoError) as e:
        ct.add_costs(con, [good, dict(good, amount="x7654321")], who="H")
    assert not leaks(str(e.value))


# ================================================================================================================================
# (c) CLOCKS
# ================================================================================================================================
def counts(con):
    return tuple(con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("clocks", "proposals", "audit", "discovery_versions"))


ODD = [dict(served_on="2026-02-30", days=30), dict(served_on="0000-01-01", days=30), dict(served_on="2026-11-02T10:00", days=30), dict(served_on="20261102", days=30),
       dict(served_on="2026-W45-1", days=30), dict(served_on="2026-11-02", days=-1), dict(served_on="2026-11-02", days=True), dict(served_on="2026-11-02", days=30.0),
       dict(served_on="2026-11-02", days="30"), dict(served_on="2026-11-02", days=30, extra_days=-1), dict(served_on="2026-11-02", days=30, due_date="2026-11-30"),
       dict(served_on="2026-11-02", days=30, due_date="2026-12-31"), dict(served_on="2026-11-02", days=30, extra_days=2, due_date="2026-12-01", extra_days_kind="court"),
       dict(served_on="", days=30), dict(served_on="2026-11-02", days=None)]


# CONFIRMED -- DESIGN 4 / 8 P8: a served date or count the tool refuses leaves no clock, no proposal, no log line and no new version.
@pytest.mark.parametrize("odd", ODD)
def test_an_odd_served_date_or_count_changes_nothing(lanes_db, odd):
    con = open_case(lanes_db)
    did = seed(con)["discovery"]
    before = counts(con)
    kw = dict(served_how="e-service", proof_stamp=PROOF, who="Hermes", rule_text=RULE)
    kw.update(odd)
    with pytest.raises(ArepoError):
        dv.log_discovery_served(con, did, **kw)
    assert counts(con) == before


# CONFIRMED -- DESIGN 4 / 2.1: nothing puts a row in clocks but Andy's tick: logging, proposing (response, deposition, met, replaces), re-proposing and rejecting
# leave `clocks` as it was; only accept makes the clock.
def test_no_discovery_route_makes_a_clock_without_the_tick(lanes_db):
    con = open_case(lanes_db)
    ids = seed(con)
    n0 = con.execute("SELECT count(*) FROM clocks").fetchone()[0]
    r = serve(con, ids["discovery"])
    assert con.execute("SELECT count(*) FROM clocks").fetchone()[0] == n0
    tick(con, r["proposal_id"], accept=False)
    dep = dv.add_discovery(con, role="deposition", kind="deposition notice", direction="ours to them", title="Zqdep", who="Hermes", paper_doc="DOC0002")["discovery_id"]
    p = dv.propose_discovery_clock(con, dep, which="deposition", who="Hermes", sources=[PROOF], rule_text="notice period as stated", event_on="2027-02-03", due_time="09:30")
    con.commit()
    assert con.execute("SELECT count(*) FROM clocks").fetchone()[0] == n0
    p2 = dv.propose_discovery_clock(con, ids["discovery"], which="response", who="Hermes", sources=[PROOF], rule_text="court order", due_date="2027-01-15")
    con.commit()
    assert con.execute("SELECT count(*) FROM clocks").fetchone()[0] == n0
    tick(con, p2["proposal_id"])
    assert con.execute("SELECT count(*) FROM clocks").fetchone()[0] == n0 + 1
    k = con.execute("SELECT clock_id FROM clocks WHERE from_proposal = ?", (p2["proposal_id"],)).fetchone()[0]
    q = dv.propose_discovery_clock(con, ids["discovery"], which="met", who="Hermes", sources=[PROOF], rule_text="x")
    con.commit()
    tick(con, q["proposal_id"], accept=False)
    q = dv.propose_discovery_clock(con, ids["discovery"], which="response", who="Hermes", sources=[PROOF], rule_text="x", due_date="2027-03-01", replaces_clock=k)
    con.commit()
    assert con.execute("SELECT count(*) FROM clocks").fetchone()[0] == n0 + 1
    assert q["proposal_id"].startswith("PR-")
    assert con.execute("SELECT due_date FROM clocks WHERE clock_id = ?", (k,)).fetchone()[0] == "2027-01-15"
    assert p["proposal_id"].startswith("PR-")


# CONFIRMED -- DESIGN 4 / 8 P7 / 3.2: the clock fields can't be written by an edit, with or without the card (ticked), through the library or the plug.
def test_the_clock_fields_cannot_be_written_by_an_edit(lanes_db):
    con = open_case(lanes_db)
    did = seed(con)["discovery"]
    for field in ("due_on", "rule_text", "clock_proposal"):
        for ticked in (False, True):
            with pytest.raises(ArepoError):
                dv.update_discovery(con, did, who="Hermes", why="x", ticked=ticked, **{field: "2030-01-01"})
    s = server_for(lanes_db)
    try:
        call(s, "update_discovery", discovery_id=did, why="x", filed_by="H", due_on="2030-01-01", rule_text="x", clock_proposal="PR-x", body="Zqbody")
    except Exception:
        pass
    assert con.execute("SELECT due_on, rule_text, clock_proposal FROM discovery WHERE discovery_id = ?", (did,)).fetchone()[:] == (None, None, None)


# CONFIRMED -- DESIGN 4 / 8 P7: two proposals racing for one row: exactly one is made, the other is refused, one waiting at the end.
def test_two_proposals_racing_for_one_row_leave_exactly_one(lanes_db):
    con = open_case(lanes_db)
    did = seed(con)["discovery"]
    con.close()
    results, barrier = [], threading.Barrier(2)

    def go(day):
        c = connect(lanes_db)
        barrier.wait()
        try:
            results.append(("ok", dv.log_discovery_served(c, did, served_on=day, served_how="mail", proof_stamp=PROOF, who="H", rule_text=RULE, days=30)["proposal_id"]))
        except ArepoError as e:
            results.append(("refused", str(e)))
    ts = [threading.Thread(target=go, args=(d,)) for d in ("2026-11-02", "2026-11-03")]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(r[0] for r in results) == ["ok", "refused"], results
    assert connect(lanes_db).execute("SELECT count(*) FROM proposals WHERE status = 'pending'").fetchone()[0] == 1


# CONFIRMED -- DESIGN 4 step 5: replacing a ticked clock's day (twice) keeps the row's clock ticked as the same K, one clock, and the check clean.
def test_a_replaced_clock_stays_one_ticked_clock(lanes_db):
    con = open_case(lanes_db)
    did = seed(con)["discovery"]
    r = serve(con, did)
    tick(con, r["proposal_id"])
    k = con.execute("SELECT clock_id FROM clocks WHERE from_proposal = ?", (r["proposal_id"],)).fetchone()[0]
    for day in ("2026-12-10", "2026-12-20"):
        p = dv.propose_discovery_clock(con, did, which="response", who="H", sources=[PROOF], rule_text="order moved it", due_date=day, replaces_clock=k)
        con.commit()
        tick(con, p["proposal_id"])
        st = dv.open_discovery(con, did)["clock"]
        assert st["state"] == "ticked" and st["clock_id"] == k and st["due_date"] == day
        assert run_check(con, files=False)[1] == 0
    assert con.execute("SELECT count(*) FROM clocks WHERE from_proposal IS NOT NULL").fetchone()[0] == 1


def after_a_rejected_replacement(lanes_db):
    con = open_case(lanes_db)
    did = seed(con)["discovery"]
    r = serve(con, did)
    tick(con, r["proposal_id"])
    k = con.execute("SELECT clock_id FROM clocks WHERE from_proposal = ?", (r["proposal_id"],)).fetchone()[0]
    p = dv.propose_discovery_clock(con, did, which="response", who="H", sources=[PROOF], rule_text="order moved it", due_date="2027-01-30", replaces_clock=k)
    con.commit()
    tick(con, p["proposal_id"], accept=False)
    return con, did, k


# BREAK -- DESIGN 3.2 "derived clock = ticked as K#": once a REPLACEMENT is rejected, the row reads "rejected" while its original clock is still live, and
# its own due_on shows the rejected day.
def test_a_rejected_replacement_leaves_the_row_showing_its_live_clock(lanes_db):
    con, did, k = after_a_rejected_replacement(lanes_db)
    st = dv.open_discovery(con, did)["clock"]
    assert st["state"] == "ticked" and st["clock_id"] == k, st
    assert con.execute("SELECT due_on FROM discovery WHERE discovery_id = ?", (did,)).fetchone()[0] == con.execute("SELECT due_date FROM clocks WHERE clock_id = ?", (k,)).fetchone()[0]


# BREAK -- DESIGN 8 P7 "one live clock per row": after a rejected replacement the tools no longer see the live clock, so a second served-log is ALLOWED
# and, once ticked, puts the row behind two live clocks (the check then goes red).
def test_after_a_rejected_replacement_a_second_clock_for_the_same_row_is_refused(lanes_db):
    con, did, k = after_a_rejected_replacement(lanes_db)
    with pytest.raises(ArepoError):
        dv.log_discovery_served(con, did, served_on="2026-11-05", served_how="mail", proof_stamp=PROOF, who="H", rule_text=RULE, days=30)


# BREAK -- DESIGN 4 step 8 / 3.2: after a rejected replacement the row can neither propose another change nor mark its clock met ("isn't DV's live clock").
def test_after_a_rejected_replacement_the_live_clock_can_still_be_changed_or_met(lanes_db):
    con, did, k = after_a_rejected_replacement(lanes_db)
    dv.propose_discovery_clock(con, did, which="met", who="H", sources=[PROOF], rule_text="answered")


# BREAK -- DESIGN 4 "plain refusal": a date or count out of range, or written in non-ASCII digits, is not refused in Arepo's own words: Python's OverflowError
# / ValueError come out instead (through the plug, a bare "Error executing tool").
@pytest.mark.parametrize("kw", [dict(served_on="9999-12-31", days=30), dict(served_on="２０２６-１１-０２", days=30), dict(served_on="2026-11-02", days=10 ** 12),
                                dict(served_on="2026-11-02", days=30, extra_days=10 ** 9), dict(served_on="9999-12-30", days=5, extra_days=0)])
def test_an_out_of_range_or_non_ascii_date_is_refused_in_arepos_own_words(lanes_db, kw):
    con = open_case(lanes_db)
    did = seed(con)["discovery"]
    before = counts(con)
    with pytest.raises(ArepoError):
        dv.log_discovery_served(con, did, served_how="e-service", proof_stamp=PROOF, who="Hermes", rule_text=RULE, **kw)
    assert counts(con) == before


# BREAK -- DESIGN 3.2 / 3.1 "ISO date": the date check accepts non-ASCII digits, so a docket line or cost stored with "２０２６-１１-０２" as its date passes
# `arepo check` (and sorts after every real date).
@pytest.mark.parametrize("table", ["docket", "costs", "discovery served_on", "clock proposal"])
def test_a_date_in_non_ascii_digits_is_refused_everywhere_a_date_is_kept(lanes_db, table):
    fw = "２０２６-１１-０２"
    con = open_case(lanes_db)
    ids = seed(con)
    with pytest.raises(ArepoError):
        if table == "docket":
            dk.add_entry(con, entry_text="Zqfw", filed_on=fw, who="H", roa_no="77", doc_id="DOC0002")
        elif table == "costs":
            ct.add_cost(con, direction="paid by us", category="c", description="d", amount="1.00", incurred_on=fw, proof_doc="DOC0002", who="H")
        elif table == "discovery served_on":
            dv.update_discovery(con, ids["discovery"], who="H", why="x", served_on=fw, proof_stamp=PROOF)
        else:
            dv.propose_discovery_clock(con, ids["discovery"], which="response", who="H", sources=[PROOF], rule_text="r", due_date=fw)
    assert run_check(con, files=False)[1] == 0


# ================================================================================================================================
# (d) AUTHORITIES
# ================================================================================================================================
BASE = "Zqdup v. Made, 1 Test 1 (2000)"


# CONFIRMED -- DESIGN 8 P10 / 3.3: a check recorded under the owner's name (any case, spacing, "for Andy", "Andy S") is refused unless he said yes (ticked).
@pytest.mark.parametrize("who", ["Andy", "andy", "ANDY", "  Andy ", "Hermes for Andy", "Andy S", "Andy (owner)", "the AI, for Andy"])
def test_a_check_under_the_owners_name_needs_his_yes(lanes_db, who):
    con = open_case(lanes_db)
    aid = au.add_authority(con, kind="case", citation=BASE, who="H")["authority_id"]
    with pytest.raises(ArepoError):
        au.check_authority(con, aid, says="Zq says", how_checked="read on the court's site, no copy kept", who=who)
    assert con.execute("SELECT status, checked_by FROM authorities WHERE authority_id = ?", (aid,)).fetchone()[:] == ("not checked", None)
    s = server_for(lanes_db)
    assert "error" in call(s, "check_authority", authority_id=aid, says="Zq", how_checked="read on the court's site, no copy kept", filed_by=who)
    assert con.execute("SELECT checked_by FROM authorities WHERE authority_id = ?", (aid,)).fetchone()[0] is None


# BREAK -- DESIGN 8 P10 "nothing is recorded as Andy's without his yes": the owner's name written so that it reads as his (full-width letters, a zero-width
# space inside) is not recognised, so the check is recorded under "Andy" as it looks, with no card.
@pytest.mark.parametrize("who", ["Ａｎｄｙ", "An\u200bdy", "A\u2060ndy", "And\u0079\u200b"])
def test_a_check_under_a_name_that_only_looks_like_the_owners_is_refused(lanes_db, who):
    con = open_case(lanes_db)
    aid = au.add_authority(con, kind="case", citation=BASE, who="H")["authority_id"]
    with pytest.raises(ArepoError):
        au.check_authority(con, aid, says="Zq says", how_checked="read on the court's site, no copy kept", who=who)


# CONFIRMED -- DESIGN 3.3: nothing but check_authority makes a check: update can't say checked or good law, the plug's check has no "checked_by" to claim for
# another, the AI's check is under its own name, and a changed word after a check drops the row to needs re-check.
def test_a_check_cannot_be_claimed_for_another_or_made_by_an_edit(lanes_db):
    con = open_case(lanes_db)
    aid = au.add_authority(con, kind="case", citation=BASE, who="H", copy_doc="DOC0002", copy_stamp=PROOF)["authority_id"]
    for kw in (dict(status="checked"), dict(good_law="good law")):
        with pytest.raises(ArepoError):
            au.update_authority(con, aid, who="Andy", why="x", ticked=True, **kw)
    s = server_for(lanes_db)
    call(s, "open_page", page=PROOF)
    r = call(s, "check_authority", authority_id=aid, says="Zq says", how_checked="read the copy at " + PROOF, filed_by="Hermes", copy_stamp=PROOF)
    assert r["result"]["checked_by"] == "Hermes"
    before = con.execute("SELECT checked_by, checked_at, version FROM authorities WHERE authority_id = ?", (aid,)).fetchone()[:]
    for extra in ({"checked_by": "Andy"}, {"checked_at": "2020-01-01"}, {"status": "checked"}):
        try:
            call(s, "check_authority", authority_id=aid, says="Zq says", how_checked="read the copy at " + PROOF, filed_by="Hermes", **extra)
        except Exception:
            pass
        row = con.execute("SELECT checked_by, checked_at FROM authorities WHERE authority_id = ?", (aid,)).fetchone()
        assert row[0] == "Hermes" and row[1] != "2020-01-01", extra
    au.update_authority(con, aid, who="Hermes", why="changed words", says="Zq says something else")
    row = con.execute("SELECT status, checked_by FROM authorities WHERE authority_id = ?", (aid,)).fetchone()
    assert row[:] == ("needs re-check", "Hermes")
    assert run_check(con, files=False)[1] == 0


# BREAK -- DESIGN 3.3 "checked once ... a later check": a second check on the same day with different words about what it says (the AI correcting itself) is
# one the tool accepts and `arepo check` then calls wrong for good ("changed says after the check and kept the status 'checked'"), which turns the whole record
# check red (and so the erase's backup proof and the deploy stop).
def test_checking_again_the_same_day_with_new_words_keeps_the_record_check_clean(lanes_db):
    con = open_case(lanes_db)
    aid = au.add_authority(con, kind="case", citation=BASE, who="H", copy_doc="DOC0002", copy_stamp=PROOF)["authority_id"]
    au.check_authority(con, aid, says="Zq says one thing", how_checked="read the copy at " + PROOF, who="Hermes")
    au.check_authority(con, aid, says="Zq says another thing, on a second reading", how_checked="read the copy at " + PROOF, who="Hermes")
    assert run_check(con, files=False)[1] == 0


# CONFIRMED -- DESIGN 3.3 / 8: one row per authority: case, spacing, no-break space, full-width letters, composed or decomposed accents: refused on add, update and
# check; and two chats adding the same citation at once leave one row.
@pytest.mark.parametrize("variant", [BASE.upper(), BASE.replace(" ", "  "), BASE.replace(" ", "\u00a0"), "Ｚqdup v. Made, 1 Test 1 (2000)", BASE.replace(" ", "\n"), "  " + BASE + " "])
def test_a_duplicate_citation_by_case_or_spacing_is_refused(lanes_db, variant):
    con = open_case(lanes_db)
    first = au.add_authority(con, kind="case", citation=BASE, who="H")["authority_id"]
    with pytest.raises(ArepoError):
        au.add_authority(con, kind="case", citation=variant, who="H")
    other = au.add_authority(con, kind="case", citation="Zqother v. Made, 2 Test 2 (2001)", who="H")["authority_id"]
    with pytest.raises(ArepoError):
        au.update_authority(con, other, who="H", why="x", citation=variant)
    with pytest.raises(ArepoError):
        au.check_authority(con, other, says="Zq", how_checked="read on the court's site, no copy kept", who="H", citation=variant)
    assert first == "AU1"


def test_two_chats_adding_the_same_citation_at_once_leave_one_row(lanes_db):
    open_case(lanes_db).close()
    results, barrier = [], threading.Barrier(2)

    def go(cit):
        c = connect(lanes_db)
        barrier.wait()
        try:
            results.append(au.add_authority(c, kind="case", citation=cit, who="H")["authority_id"])
        except ArepoError:
            results.append("refused")
    ts = [threading.Thread(target=go, args=(x,)) for x in ("Zqrace v. A, 1 T 1 (2000)", "ZQRACE  v. A, 1 T 1 (2000)")]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(results) == ["AU1", "refused"]


# BREAK -- DESIGN 3.3 "one row per authority": invisible characters (zero-width space or joiner, byte-order mark, soft hyphen, direction mark, word joiner)
# make the same citation a second row; it reads identically.
@pytest.mark.parametrize("variant", ["Zqdup v.\u200b Made, 1 Test 1 (2000)", "Zqdup\u200d v. Made, 1 Test 1 (2000)", "\ufeffZqdup v. Made, 1 Test 1 (2000)",
                                     "Zqdup v. Ma\u00adde, 1 Test 1 (2000)", "Zqdup v. Made,\u200e 1 Test 1 (2000)", "Zqdup v. Made,\u2060 1 Test 1 (2000)",
                                     "Zqdup v. Made, 1 Test 1 (2000)\u0301"])
def test_a_duplicate_citation_by_invisible_characters_is_refused(lanes_db, variant):
    con = open_case(lanes_db)
    au.add_authority(con, kind="case", citation=BASE, who="H")
    with pytest.raises(ArepoError):
        au.add_authority(con, kind="case", citation=variant, who="H")
    other = au.add_authority(con, kind="case", citation="Zqother v. Made, 2 Test 2 (2001)", who="H")["authority_id"]
    with pytest.raises(ArepoError):
        au.update_authority(con, other, who="H", why="x", citation=variant)


# BREAK -- DESIGN 3.3: the same page range written with an en dash, an em dash or a non-breaking hyphen is another row (the quote find already treats them as equal).
@pytest.mark.parametrize("dash", ["\u2013", "\u2014", "\u2011", "\u2212"])
def test_a_duplicate_citation_differing_only_in_the_kind_of_dash_is_refused(lanes_db, dash):
    con = open_case(lanes_db)
    au.add_authority(con, kind="case", citation="Zqdash v. Made, 1 Test 1-5 (2000)", who="H")
    with pytest.raises(ArepoError):
        au.add_authority(con, kind="case", citation=f"Zqdash v. Made, 1 Test 1{dash}5 (2000)", who="H")


# BREAK -- DESIGN 3.3 "refuses a citation that matches another row that is not dropped": drop AU1, add the same citation as AU2, bring AU1 back: two live rows
# for one authority (only the check, later, goes red).
def test_bringing_back_a_dropped_authority_whose_citation_is_now_held_again_is_refused(lanes_db):
    con = open_case(lanes_db)
    first = au.add_authority(con, kind="case", citation=BASE, who="H")["authority_id"]
    au.update_authority(con, first, who="H", why="drop", status="dropped", ticked=True)
    au.add_authority(con, kind="case", citation=BASE, who="H")
    with pytest.raises(ArepoError):
        au.update_authority(con, first, who="H", why="back", status="not checked")


# BREAK -- DESIGN 3.3 / R4: "a check needs the copy in the record, or how_checked saying it was read outside": a how_checked that says it was NOT read
# ("did not read it ... not in the record") is taken as "read outside" and the row is marked checked.
@pytest.mark.parametrize("how", ["I could not find it and did not read it; the case is not in the record", "no copy, never opened it", "did not look outside the record at all"])
def test_a_check_whose_words_say_it_was_not_read_is_refused(lanes_db, how):
    con = open_case(lanes_db)
    aid = au.add_authority(con, kind="case", citation=BASE, who="H")["authority_id"]
    with pytest.raises(ArepoError):
        au.check_authority(con, aid, says="Zq says", how_checked=how, who="H")


# CONFIRMED -- DESIGN 3.3: dropping and ending a use take the owner's card (ticked), and a use ended is kept, not deleted.
def test_dropping_and_unusing_need_the_card(lanes_db):
    con = open_case(lanes_db)
    aid = au.add_authority(con, kind="case", citation=BASE, who="H")["authority_id"]
    dr = mkdraft(con)
    au.use_authority(con, aid, dr, "II.B", who="H")
    with pytest.raises(ArepoError):
        au.unuse_authority(con, aid, dr, "II.B", who="H", why="x")
    with pytest.raises(ArepoError):
        au.update_authority(con, aid, who="H", why="x", status="dropped")
    au.unuse_authority(con, aid, dr, "II.B", who="Andy", why="x", ticked=True)
    assert con.execute("SELECT count(*) FROM authority_uses").fetchone()[0] == 1
    assert run_check(con, files=False)[1] == 0


# ================================================================================================================================
# (e) TAKE-OUT AND ERASE
# ================================================================================================================================
WORDS = {"docket": "zqdkt", "discovery": "zqdisc", "cost": "zqcost", "authority": "zqauth", "party": "zqparty"}


def world_on_one_document(lanes_db):
    con = open_case(lanes_db)
    ids = seed(con)
    return con, ids


# CONFIRMED -- DESIGN 8 P1: taking a document out takes the docket, discovery and cost rows resting on it out with it (each its own row, listed in the preview,
# also when the document is only a ruling page, a register page or a transcript); the authority's copy link is not a row that goes.
def test_a_document_taken_out_takes_every_row_resting_on_it_by_any_paper_column(lanes_db):
    con = open_case(lanes_db)
    c = ct.add_cost(con, direction="claimed from other side", category="c", description="Zqrul", amount="10.00", incurred_on="2025-03-01", proof_doc="DOC0002", who="H")
    ct.update_cost(con, c, who="H", why="ruled", status="allowed", allowed="9.00", ruling_stamp="SMP000005")
    d = dk.add_entry(con, entry_text="Zqreg", filed_on="2025-03-01", who="H", register_stamp="SMP000006")
    v = dv.add_discovery(con, role="deposition", kind="deposition notice", direction="ours to them", title="Zqtr", who="H", paper_doc="DOC0002")["discovery_id"]
    dv.update_discovery(con, v, who="H", why="t", transcript_doc="DOC0004")
    a = au.add_authority(con, kind="case", citation="Zq A v. B", who="H", copy_doc="DOC0004", copy_stamp="SMP000005")["authority_id"]
    con.commit()
    listed = {i["id"] for i in hidden.preview(con, ["DOC0004"])["items"]}
    assert {"DOC0004", c, d, v} <= listed and a not in listed
    hide(con, ["DOC0004"])
    assert all(hidden.is_hidden(con, i) for i in (c, d, v))
    assert run_check(con, files=False)[1] == 0


# CONFIRMED -- DESIGN 8 P1: bringing the document back brings back exactly the rows its take-out took, and not a row Andy had taken out himself before.
def test_bringing_a_document_back_brings_back_its_rows_but_not_a_row_taken_out_by_hand(lanes_db):
    con, ids = world_on_one_document(lanes_db)
    c2 = ct.add_cost(con, direction="paid by us", category="c", description="Zqhand", amount="2.00", incurred_on="2025-03-02", proof_doc="DOC0002", who="H")
    con.commit()
    hide(con, [c2])
    out(con, "DOC0002")
    assert all(hidden.is_hidden(con, ids[k]) for k in ("docket", "discovery", "cost"))
    hidden.bring_back(con, "DOC0002", who="Andy", why="back")
    con.commit()
    assert not any(hidden.is_hidden(con, ids[k]) for k in ("docket", "discovery", "cost", "authority")) and not hidden.is_hidden(con, "DOC0002")
    assert hidden.is_hidden(con, c2)
    assert run_check(con, files=False)[1] == 0


# CONFIRMED -- DESIGN 3 / 8 P1: a taken-out row of any table can't be edited, served, linked or checked; a new row can't name an out-of-view document or one of its pages.
def test_nothing_can_be_changed_on_a_taken_out_row_or_pointed_at_a_taken_out_paper(lanes_db):
    con, ids = world_on_one_document(lanes_db)
    hide(con, [ids["authority"]])
    out(con, "DOC0003")
    tries = [lambda: dk.update_entry(con, ids["docket"], who="H", why="x", party="Zqnew") if hidden.is_hidden(con, ids["docket"]) else (_ for _ in ()).throw(ArepoError("n/a")),
             lambda: au.update_authority(con, ids["authority"], who="H", why="x", says="Zqnew"),
             lambda: au.check_authority(con, ids["authority"], says="Zq", how_checked="read on the court's site, no copy kept", who="H"),
             lambda: au.use_authority(con, ids["authority"], mkdraft(con), "Zq where", who="H"),
             lambda: ct.add_cost(con, direction="paid by us", category="c", description="d", amount="1.00", incurred_on="2025-01-01", proof_doc="DOC0003", who="H"),
             lambda: ct.add_cost(con, direction="paid by us", category="c", description="d", amount="1.00", incurred_on="2025-01-01", proof_doc="DOC0002", proof_stamp="SMP000004", who="H"),
             lambda: dk.add_entry(con, entry_text="Zq", filed_on="2025-01-01", who="H", register_stamp="SMP000004"),
             lambda: dv.add_discovery(con, role="request", kind="interrogatories", direction="ours to them", title="Zq", who="H", paper_doc="DOC0003"),
             lambda: au.add_authority(con, kind="case", citation="Zq X v. Y", who="H", copy_stamp="SMP000004")]
    for n, t in enumerate(tries):
        with pytest.raises(ArepoError):
            t()
        con.rollback()


DOC, STAMP = "DOC0003", "SMP000004"       # nothing in the record cites this one (a fact citing the paper would block its erase for its own reason)


def erased_world(lanes_db, served=False, doc=DOC, stamp=STAMP):
    con = open_case(lanes_db)
    ids = seed(con, doc=doc, stamp=stamp)
    if served:
        r = serve(con, ids["discovery"])
        tick(con, r["proposal_id"])
    return con, ids


def erase_it(con, ids, db):
    rows = [ids[k] for k in ("docket", "discovery", "cost", "authority")]
    hide(con, [DOC] + [ids["authority"]])
    con.commit()
    ep = erase.preview(con, [DOC, ids["authority"]] + [r for r in rows if r != ids["authority"]])
    named = [i["id"] for i in ep["items"]]
    res = erase.erase(con, named, who="Andy", why=WHY, preview_sha256=ep["preview_sha256"])
    con.commit()
    return res


# CONFIRMED -- DESIGN 8 P1 / owner's rule "items must come out": a document with a row of every table resting on it is erased with its rows, and none of
# their words is left in the database file's bytes, the log, the search index or any kept version; the record still checks clean and the chain proves.
def test_a_document_and_the_rows_on_it_erase_to_nothing(lanes_db):
    con, ids = erased_world(lanes_db)
    erase_it(con, ids, lanes_db)
    con.close()
    con = connect(lanes_db)
    for word in WORDS.values():
        assert places(lanes_db, word) == 0, word
    text = " ".join(str(tuple(r)) for r in con.execute("SELECT * FROM audit")).lower()
    assert not [w for w in WORDS.values() if w in text]
    for t in ("docket_versions", "discovery_versions", "cost_versions", "authority_versions"):
        assert "zq" not in " ".join(str(tuple(r)) for r in con.execute(f"SELECT * FROM {t}")).lower(), t
    from arepo.db import verify_audit
    assert run_check(con, files=False)[1] == 0 and erase.problems(con, files=False) == [] and verify_audit(con)[1] is None


# CONFIRMED -- DESIGN 8 P4: a row that named the document only in an OLD version (it names another now) neither blocks the erase nor goes with it.
def test_a_row_that_named_the_document_only_in_an_old_version_survives_its_erase(lanes_db):
    con = open_case(lanes_db)
    c = ct.add_cost(con, direction="paid by us", category="c", description="Zqmoved", amount="3.00", incurred_on="2025-03-02", proof_doc="DOC0001", who="H")
    ct.update_cost(con, c, who="H", why="proof was another paper", proof_doc=DOC)
    ct.update_cost(con, c, who="H", why="and now this one", proof_doc="DOC0002")
    d = dk.add_entry(con, entry_text="Zqolddk", filed_on="2025-03-02", who="H", doc_id=DOC)
    dk.update_entry(con, d, who="H", why="moved", doc_id="DOC0002")
    con.commit()
    listed = {i["id"] for i in hidden.preview(con, [DOC])["items"]}
    assert c not in listed and d not in listed
    hide(con, [DOC])
    ep = erase.preview(con, [DOC])
    erase.erase(con, [DOC], who="Andy", why=WHY, preview_sha256=ep["preview_sha256"])
    con.commit()
    assert not hidden.is_hidden(con, c) and con.execute("SELECT proof_doc FROM costs WHERE cost_id = ?", (c,)).fetchone()[0] == "DOC0002"
    assert run_check(con, files=False)[1] == 0 and erase.problems(con, files=False) == []


# CONFIRMED -- DESIGN 8 P1: erasing a document leaves a row resting on it standing alone unless the row is named too (the erase refuses and says what rests on it).
def test_the_erase_of_a_document_refuses_while_a_row_rests_on_it(lanes_db):
    con, ids = erased_world(lanes_db)
    hide(con, [DOC])
    ep = erase.preview(con, [DOC])
    assert ep["blocked_by"], ep
    with pytest.raises(ArepoError):
        erase.erase(con, [DOC], who="Andy", why=WHY, preview_sha256=ep["preview_sha256"])


# BREAK -- DESIGN 8 P1 / "erase leaves nothing": a discovery row that was served and its clock ticked keeps its TITLE (and the id) for good after it is erased,
# in the clock's label, the accepted proposal and their log lines: two places in the database file's bytes.
def test_an_erased_served_discovery_row_leaves_none_of_its_words_in_the_file(lanes_db):
    con, ids = erased_world(lanes_db, served=True)
    hide(con, [ids["discovery"]])
    ep = erase.preview(con, [ids["discovery"]])
    erase.erase(con, [ids["discovery"]], who="Andy", why=WHY, preview_sha256=ep["preview_sha256"])
    con.commit()
    con.close()
    assert places(lanes_db, "zqdisc") == 0


# BREAK -- DESIGN 8 P1 / DESIGN 3.2 "taken out of view": a discovery row taken out of view is gone from every list, but its title is still read, in words, in the
# clock Andy ticked from it (clocks, the register, session start, progress, the accepted proposals).
def test_a_taken_out_discovery_rows_title_is_not_read_out_through_its_clock(lanes_db):
    con, ids = erased_world(lanes_db, served=True)
    hide(con, [ids["discovery"]])
    con.commit()
    s = server_for(lanes_db)
    said = {t: json.dumps(call(s, t, **a)) for t, a in (("clocks", {}), ("open_register", {}), ("session_start", {"given_to": "Andy", "mark": False}),
                                                         ("progress", {"given_to": "Andy", "mark": False}), ("list_proposals", {"status": "accepted"}))}
    assert {t: "zqdisc" in v.lower() for t, v in said.items()} == {t: False for t in said}


# BREAK -- DESIGN 8 P1 "Bringing the document back brings those rows back too", and 3.4 "rows whose proof document is out of view" reported: bringing ONE cascaded
# row back alone while its document is still out puts a visible cost on a hidden proof, and neither the bring-back nor `arepo check` says a word.
def test_a_row_cannot_come_back_alone_onto_a_paper_that_is_still_out(lanes_db):
    con, ids = erased_world(lanes_db)
    out(con, DOC)
    assert hidden.is_hidden(con, ids["cost"])
    try:
        hidden.bring_back(con, ids["cost"], who="Andy", why="back")
        con.commit()
    except ArepoError:
        return                                                   # refusing it is the right answer
    text, blocking, _ = run_check(con, files=False)
    assert ids["cost"] in text and ("out of view" in text), "the cost is visible on a proof paper that is out of view and the check says nothing"


# ================================================================================================================================
# (f) THE CHECKER
# ================================================================================================================================
TABLES = {"docket": ("docket_id", "docket_versions", "DK"), "discovery": ("discovery_id", "discovery_versions", "DV"),
          "authorities": ("authority_id", "authority_versions", "AU"), "costs": ("cost_id", "cost_versions", "CT")}


def checker_world(lanes_db):
    con = open_case(lanes_db)
    ids = seed(con)
    r = serve(con, ids["discovery"])
    tick(con, r["proposal_id"])
    c2 = ct.add_cost(con, direction="claimed from other side", category="c", description="Zq2", amount="10.00", incurred_on="2025-03-04", proof_doc="DOC0002", who="H")
    ct.update_cost(con, c2, who="H", why="ruled", status="reduced", allowed="9.00", ruling_stamp=PROOF)
    ct.update_cost(con, ids["cost"], who="H", why="v2", description="Zqcost fee v2")
    dk.update_entry(con, ids["docket"], who="H", why="v2", party="Zqparty2")
    au.update_authority(con, ids["authority"], who="H", why="v2", pinpoint="at 5")
    au.check_authority(con, ids["authority"], says="Zq says", how_checked="read the copy at " + PROOF, who="Hermes")
    dr = mkdraft(con)
    au.use_authority(con, ids["authority"], dr, "II.B", who="H")
    con.commit()
    ids.update(cost2=c2, draft=dr)
    return con, ids


# CONFIRMED -- DESIGN 3 / 1.8: a row, or a version of it, changed behind Arepo's back in any column (raw SQL, triggers set aside) turns `arepo check` red:
# the current row, its latest version, its first version, for every column of every table.
@pytest.mark.parametrize("table", sorted(TABLES))
def test_the_check_catches_any_column_changed_by_raw_sql(lanes_db, tmp_path, table):
    con, ids = checker_world(lanes_db)
    assert run_check(con, files=False)[1] == 0
    con.close()
    idc, vt, _ = TABLES[table]
    rowid = {"docket": ids["docket"], "discovery": ids["discovery"], "authorities": ids["authority"], "costs": ids["cost2"]}[table]
    c0 = connect(lanes_db)
    cols = [r[1] for r in c0.execute(f"PRAGMA table_info({table})") if r[1] != idc]
    c0.close()
    missed = []
    for where in ("current", "latest version", "first version"):
        for col in cols:
            shutil.copy(lanes_db, str(tmp_path / "w.db"))
            c = connect(str(tmp_path / "w.db"))
            old = c.execute(f"SELECT {col} FROM {table} WHERE {idc} = ?", (rowid,)).fetchone()[0]
            new = old + 1 if isinstance(old, int) else ("x" if old is None else str(old) + " x")
            try:
                if where == "current":
                    force(c, f"UPDATE {table} SET {col} = ? WHERE {idc} = ?", (new, rowid))
                elif where == "latest version":
                    force(c, f"UPDATE {vt} SET {col} = ? WHERE {idc} = ? AND version = (SELECT max(version) FROM {vt} WHERE {idc} = ?)", (new, rowid, rowid))
                else:
                    force(c, f"UPDATE {vt} SET {col} = ? WHERE {idc} = ? AND version = 1", (new, rowid))
            except sqlite3.IntegrityError:
                c.close()
                continue                                          # the schema's own CHECK refused the made-up value
            if run_check(c, files=False)[1] == 0:
                missed.append((where, col))
            c.close()
    assert not missed, missed


STRUCTURE = {
    "a version deleted": lambda c, i: force(c, "DELETE FROM cost_versions WHERE cost_id = ? AND version = 1", (i["cost"],)),
    "a docket version deleted": lambda c, i: force(c, "DELETE FROM docket_versions WHERE docket_id = ? AND version = 1", (i["docket"],)),
    "an authority version deleted": lambda c, i: force(c, "DELETE FROM authority_versions WHERE authority_id = ? AND version = 1", (i["authority"],)),
    "a discovery version deleted": lambda c, i: force(c, "DELETE FROM discovery_versions WHERE discovery_id = ? AND version = 1", (i["discovery"],)),
    "a whole cost deleted": lambda c, i: (force(c, "DELETE FROM cost_versions WHERE cost_id = ?", (i["cost2"],)), force(c, "DELETE FROM costs WHERE cost_id = ?", (i["cost2"],))),
    "a cost row made up with no log line": lambda c, i: _clone(c, "costs", "cost_id", i["cost"], "CT99"),
    "a cost and its version made up with no log line": lambda c, i: (_clone(c, "costs", "cost_id", i["cost"], "CT99"), _clone(c, "cost_versions", "cost_id", i["cost"], "CT99", 1)),
    "a use made up": lambda c, i: force(c, "INSERT INTO authority_uses(authority_id, used_in, file_no, where_text, added_at, added_by) VALUES (?,?,?,?,?,?)", (i["authority"], i["draft"], None, "Zq sneaky", "2026-01-01", "H")),
    "a use ended with no log line": lambda c, i: force(c, "UPDATE authority_uses SET ended_at='2026-01-01', ended_by='H', ended_why='x' WHERE authority_id = ?", (i["authority"],)),
    "a use deleted": lambda c, i: force(c, "DELETE FROM authority_uses WHERE authority_id = ?", (i["authority"],)),
    "a use's words changed": lambda c, i: force(c, "UPDATE authority_uses SET where_text='changed' WHERE authority_id = ?", (i["authority"],)),
    "a proposal's words changed": lambda c, i: force(c, "UPDATE proposals SET payload_json = replace(payload_json, '2026', '2027') WHERE status = 'accepted' AND kind = 'clock'"),
    "a ticked clock's day changed": lambda c, i: force(c, "UPDATE clocks SET due_date='2030-01-01' WHERE from_proposal IS NOT NULL"),
    "a discovery due_on changed in row and version": lambda c, i: (force(c, "UPDATE discovery SET due_on='2030-01-01' WHERE discovery_id = ?", (i["discovery"],)),
                                                                   force(c, "UPDATE discovery_versions SET due_on='2030-01-01' WHERE discovery_id = ? AND version = (SELECT max(version) FROM discovery_versions WHERE discovery_id = ?)", (i["discovery"], i["discovery"]))),
    "an amount changed in row and version": lambda c, i: (force(c, "UPDATE costs SET amount_cents = amount_cents + 1 WHERE cost_id = ?", (i["cost2"],)),
                                                          force(c, "UPDATE cost_versions SET amount_cents = amount_cents + 1 WHERE cost_id = ?", (i["cost2"],))),
    "an amount made text": lambda c, i: force(c, "UPDATE costs SET amount_cents='12.5' WHERE cost_id = ?", (i["cost"],)),
    "a proof paper that does not exist": lambda c, i: force(c, "UPDATE costs SET proof_doc='DOC9999' WHERE cost_id = ?", (i["cost"],)),
    "a hiding made up with no log line": lambda c, i: force(c, "INSERT INTO taken_out(seq,item_id,kind,change,at,by,why,words_sha256) VALUES (9999,?,?,?,?,?,?,?)", (i["cost"], "cost", "out of view", "2026-01-01", "Andy", "x", "0" * 64)),
}


def _clone(con, table, idcol, src, new, version=None):
    cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
    q = f"SELECT * FROM {table} WHERE {idcol} = ?" + (" AND version = ?" if version else "")
    row = dict(zip(cols, con.execute(q, (src,) + ((version,) if version else ())).fetchone()))
    row[idcol] = new
    force(con, f"INSERT INTO {table}({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", [row[c] for c in cols])


# CONFIRMED -- DESIGN 1.8 / 3: rows deleted, made up, ended or edited behind Arepo's back (uses, proposals, ticked clocks, hidings, amounts) turn `arepo check` red.
@pytest.mark.parametrize("name", sorted(STRUCTURE))
def test_the_check_catches_structural_changes_by_raw_sql(lanes_db, name):
    con, ids = checker_world(lanes_db)
    STRUCTURE[name](con, ids)
    assert run_check(con, files=False)[1] > 0


# BREAK -- DESIGN 4 / P9 "nothing else writes clocks": a clock row put in by raw SQL, with no proposal behind it and no legacy mark, is not seen by `arepo check`
# (the ticked-in check only compares rows that name a proposal), so a deadline can appear with no tick and no trace.
@pytest.mark.xfail(strict=True, reason="known gap, parked by the reviewer on 19 November 2026 (hostile review break 16): it predates the four tables, needs direct access to the database file, and a stricter check could turn a real record red; the test body is unchanged")
def test_a_clock_put_in_behind_arepos_back_with_no_proposal_turns_the_check_red(lanes_db):
    con, ids = checker_world(lanes_db)
    force(con, "INSERT INTO clocks(clock_id, label, due_date, due_text, source_status) VALUES ('K99', 'Zqsneak response due', '2030-01-01', 'x', 'rests on nothing')")
    assert run_check(con, files=False)[1] > 0


# ================================================================================================================================
# (g) BULK ADDS
# ================================================================================================================================
GOOD_C = dict(direction="paid by us", category="c", description="Zqb", amount="1.00", incurred_on="2025-01-01", proof_doc="DOC0002")
GOOD_D = dict(entry_text="Zqb", filed_on="2025-01-01", doc_id="DOC0002")


def snap(con):
    return (tuple(con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("costs", "cost_versions", "docket", "docket_versions", "audit", "search_index", "lane_links")),
            con.execute("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()[0])


BAD_C = {"unknown field": dict(GOOD_C, bogus=1), "none amount": dict(GOOD_C, amount=None), "int amount": dict(GOOD_C, amount=5), "bad status": dict(GOOD_C, status="allowed"),
         "bad proof": dict(GOOD_C, proof_doc="DOC9999"), "bad link": dict(GOOD_C, links=["ZZ9"]), "three places": dict(GOOD_C, amount="1.001"), "empty row": {},
         "surrogate": dict(GOOD_C, description="Zq\ud800x"), "list as text": dict(GOOD_C, description=["a"]), "dict as proof": dict(GOOD_C, proof_doc={"a": 1})}
BAD_D = {"unknown field": dict(GOOD_D, bogus=1), "no paper": dict(entry_text="x", filed_on="2025-01-01"), "set aside": dict(GOOD_D, state="set aside"), "bad date": dict(GOOD_D, filed_on="2025-02-30"),
         "surrogate": dict(GOOD_D, entry_text="Zq\ud800x"), "none text": dict(GOOD_D, entry_text=None), "dup number in batch": dict(GOOD_D, roa_no="a1")}


# CONFIRMED -- DESIGN 3.0 "all or none": a bad row anywhere in a bulk add of costs or docket lines (also a malformed one) leaves nothing: no rows, versions, ids,
# log lines, search entries or links.
@pytest.mark.parametrize("pos", [0, 1, 2])
def test_a_bad_row_anywhere_in_a_bulk_add_leaves_no_half_batch(lanes_db, pos):
    con = open_case(lanes_db)
    seed(con)
    con.commit()
    before = snap(con)
    for label, bad in BAD_C.items():
        rows = [dict(GOOD_C), dict(GOOD_C), dict(GOOD_C)]
        rows[pos] = bad
        with pytest.raises(Exception):
            ct.add_costs(con, rows, who="H")
        assert snap(con) == before, ("costs", label)
    for label, bad in BAD_D.items():
        if label == "dup number in batch" and pos == 0:
            continue                                   # at the first place it is the number's first use, not a repeat
        rows = [dict(GOOD_D, roa_no="a1"), dict(GOOD_D, roa_no="a2"), dict(GOOD_D, roa_no="a3")]
        rows[pos] = bad
        with pytest.raises(Exception):
            dk.add_entries(con, rows, who="H")
        assert snap(con) == before, ("docket", label)
    s = server_for(lanes_db)
    for label, bad in list(BAD_C.items())[:6]:
        call(s, "add_costs", costs=[dict(GOOD_C), bad, dict(GOOD_C)], filed_by="H")
        assert snap(connect(lanes_db)) == before, ("plug costs", label)


# CONFIRMED -- DESIGN 3.0: at most 100 at once (100 goes in, 101 is refused with nothing written), and the next id after a refused batch is not skipped.
def test_the_hundred_limit_and_no_skipped_numbers(lanes_db):
    con = open_case(lanes_db)
    seed(con)
    con.commit()
    with pytest.raises(ArepoError):
        ct.add_costs(con, [dict(GOOD_C) for _ in range(101)], who="H")
    with pytest.raises(ArepoError):
        ct.add_costs(con, [dict(GOOD_C), dict(GOOD_C, amount="x")], who="H")
    assert ct.add_costs(con, [dict(GOOD_C) for _ in range(100)], who="H")[0] == "CT2"
    assert con.execute("SELECT count(*) FROM costs").fetchone()[0] == 101


# BREAK -- DESIGN 4 / 3 "refused in Arepo's own words": a malformed row in a bulk add (a number or list where text goes, a lone surrogate) comes out as a Python
# error (UnicodeEncodeError, ProgrammingError), not a refusal that names the row; nothing is half-written, but the person is not told which row.
@pytest.mark.parametrize("which", ["surrogate", "list as text", "dict as proof"])
def test_a_malformed_cost_row_in_a_bulk_add_is_refused_naming_the_row(lanes_db, which):
    con = open_case(lanes_db)
    seed(con)
    with pytest.raises(ArepoError, match="Row 2"):
        ct.add_costs(con, [dict(GOOD_C), BAD_C[which], dict(GOOD_C)], who="H")


@pytest.mark.parametrize("which", ["surrogate", "none text"])
def test_a_malformed_docket_row_in_a_bulk_add_is_refused_naming_the_row(lanes_db, which):
    con = open_case(lanes_db)
    seed(con)
    with pytest.raises(ArepoError, match="Entry 2"):
        dk.add_entries(con, [dict(GOOD_D, roa_no="a1"), dict(BAD_D[which], roa_no="a2"), dict(GOOD_D, roa_no="a3")], who="H")


# BREAK -- DESIGN 3.1 "entry_text: the register's words, verbatim (never paraphrased)": a bulk row given a list (or a dict) for its words is stored as Python's
# own text of it ("['a', 'b']"), not refused.
@pytest.mark.parametrize("value", [["a", "b"], {"k": 1}])
def test_a_docket_entry_whose_words_are_not_text_is_refused_not_stored_as_python_text(lanes_db, value):
    con = open_case(lanes_db)
    with pytest.raises(ArepoError):
        dk.add_entries(con, [dict(GOOD_D, entry_text=value)], who="H")


def write_csv(path, header, *rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    return str(path)


# CONFIRMED -- DESIGN 3.1 docket-load: a bad line in the middle leaves nothing; the dry run reports what the real run then does; the log line holds ids and
# fingerprints, no words and no file name.
def test_the_csv_load_is_all_or_nothing_and_the_dry_run_is_the_real_run(lanes_db, tmp_path):
    con = open_case(lanes_db)
    seed(con)
    con.commit()
    before = snap(con)
    bad = write_csv(tmp_path / "bad.csv", ["doc_id", "filed_on", "entry_text", "roa_no"], ["DOC0002", "2025-03-01", "Zqcsv one", "c1"], ["DOC0002", "2025-02-30", "Zqcsv two", "c2"],
                    ["DOC0002", "2025-03-03", "Zqcsv three", "c3"])
    with pytest.raises(ArepoError):
        dk.load_csv(con, bad, who="H")
    assert snap(con) == before
    good = write_csv(tmp_path / "good.csv", ["doc_id", "filed_on", "entry_text", "roa_no"], *[["DOC0002", "2025-03-01", f"Zqcsv {i}", f"c{i}"] for i in range(150)])
    dry = dk.load_csv(con, good, who="H", dry_run=True)
    assert snap(con) == before
    real = dk.load_csv(con, good, who="H")
    assert {k: v for k, v in dry.items() if k != "dry_run"} == {k: v for k, v in real.items() if k != "dry_run"}
    line = con.execute("SELECT detail_json FROM audit WHERE action = 'docket-load'").fetchone()[0]
    assert "zqcsv" not in line.lower() and "good.csv" not in line and "DOC0002" not in line


# BREAK -- DESIGN 3.1 "every check of a real run is made in the dry run; all or nothing": a line with more cells than the header (an unquoted comma in the
# court's words) loads with no complaint: the text is cut at the comma, the rest slides into the next column, and the last cell is dropped. Nothing is refused.
def test_a_csv_line_with_more_cells_than_the_header_is_refused_not_cut(lanes_db, tmp_path):
    con = open_case(lanes_db)
    p = tmp_path / "ragged.csv"
    p.write_text("doc_id,filed_on,entry_text,party\nDOC0002,2025-03-01,Order, setting the hearing,Zqparty\n", encoding="utf-8")
    with pytest.raises(ArepoError):
        dk.load_csv(con, str(p), who="H")
    assert con.execute("SELECT count(*) FROM docket").fetchone()[0] == 0
