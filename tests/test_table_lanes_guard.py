"""The guard's TABLE-OWNED class (DESIGN.md 2.3 and section 8, version 2): the four new tables, docket, discovery, authorities
and costs, are each changed only by their own lane(s) -- docket by Record and court, discovery by Discovery, authorities by
Strategy and Drafting and filing, costs by Settlement. The Record and court lane is NOT a lane that may change the other three
(the owner's decision 5), though it is not locked for the record. A chat in the case folder itself, and a settings file with no
lanes block, keep today's behaviour; a chat whose folder is unknown changes no table; reads pass in every lane; every *-edit verb
and authority-unuse asks on a card even in the owning lane; discovery has no command-line verb that proposes (P5); a check of an
authority recorded under the owner's name asks on a card (P10). Made-up folders and names only.

The guard must not import the table modules (they are stubs while this is built), so the names are written out here, apart from the
guard's own lists, from DESIGN.md 2.3.
"""
import json

import pytest

from test_lane_lock_guard import (NON_RECORD_LANES, RECORD_LANE, action, core, is_lane_block, lane_dir, lw, term,  # noqa: F401
                                  wrappers)

ALL_LANES = [RECORD_LANE] + NON_RECORD_LANES

# table -> (owning lanes, write tools, write verbs, read tools, read verbs), as DESIGN.md 2.3 (with section 8's P5) fixes them.
TABLES = {
    "docket": ((RECORD_LANE,),
               ["add_docket_entry", "add_docket_entries", "update_docket_entry"],
               ["docket-add", "docket-load", "docket-edit"],
               ["list_docket", "open_docket_entry"], ["docket"]),
    "discovery": (("Discovery",),
                  ["add_discovery", "update_discovery", "log_discovery_served", "propose_discovery_clock"],
                  ["discovery-add", "discovery-edit"],               # P5: no discovery-served, no discovery-clock
                  ["list_discovery", "open_discovery"], ["discovery"]),
    "authorities": (("Strategy", "Drafting and filing"),
                    ["add_authority", "update_authority", "check_authority", "use_authority"],
                    ["authority-add", "authority-check", "authority-edit", "authority-use", "authority-unuse"],
                    ["list_authorities", "open_authority"], ["authorities"]),
    "costs": (("Settlement",),
              ["add_cost", "add_costs", "update_cost"],
              ["cost-add", "cost-edit"],
              ["list_costs", "open_cost"], ["costs"]),
}
TABLE_PROPOSERS = ["log_discovery_served", "propose_discovery_clock"]
EDIT_VERBS = ["docket-edit", "discovery-edit", "authority-edit", "cost-edit", "authority-unuse"]
AS_YOURS_VERBS = ["discovery-edit", "cost-edit"]
NOT_TICKS = ["docket-add", "docket-load", "discovery-add", "authority-add", "authority-check", "authority-use", "cost-add"]
PLAIN = {"docket": "the docket", "discovery": "discovery", "authorities": "the authorities table", "costs": "the costs table"}

WRITE_TOOLS = [(t, tool) for t, (_, tools, _, _, _) in TABLES.items() for tool in tools]
WRITE_VERBS = [(t, verb) for t, (_, _, verbs, _, _) in TABLES.items() for verb in verbs]
READ_TOOLS = [tool for (_, _, _, tools, _) in TABLES.values() for tool in tools]
READ_VERBS = [verb for (_, _, _, _, verbs) in TABLES.values() for verb in verbs]
FORMS = ["mcp__arepo__", "mcp_arepo_"]          # Hermes's real naming, and the older one: both judged


def owners(table):
    return TABLES[table][0]


def is_table_block(a, lane, table):
    """A refusal that names the lane, the table's owner(s) and says what to do."""
    return (a is not None and a["action"] == "block" and a["message"].startswith(f"Record guard: this is the {lane} lane; ")
            and f"{PLAIN[table]} is changed by " in a["message"]
            and all(o in a["message"] for o in owners(table))
            and "Hand it over with hand_over: what it is and why." in a["message"])


def is_unknown_block(a, table):
    return (a is not None and a["action"] == "block" and "can't tell which lane" in a["message"]
            and f"{PLAIN[table]} is changed by " in a["message"])


def tool_ask(lw, form, tool, chat, settings=None, **args):
    args = args or {"filed_by": "Hillside"}
    return lw.ask(form + tool, args, chat=chat, settings=settings)


# ---------------------------------------------------------------- the classes

def test_the_table_classes_are_what_the_design_says():
    assert core.TABLE_LANES == {t: owners(t) for t in TABLES}
    assert core.PLUG_TABLES == {t: frozenset(v[1]) for t, v in TABLES.items()}
    assert core.CLI_TABLES == {t: frozenset(v[2]) for t, v in TABLES.items()}


def test_p5_discovery_has_no_command_line_verb_that_proposes():
    assert core.CLI_TABLES["discovery"] == {"discovery-add", "discovery-edit"}
    everything = core.CLI_RECORD | core.CLI_WORKBENCH | core.CLI_READS | core.TICKS | set().union(*core.CLI_TABLES.values())
    assert not {"discovery-served", "discovery-clock"} & everything
    # while the two table proposal tools are table-owned, and are also the proposals of their table
    assert set(TABLE_PROPOSERS) <= core.PLUG_TABLES["discovery"]
    assert set(TABLE_PROPOSERS) == set(core.PLUG_TABLE_PROPOSE)
    assert not set(TABLE_PROPOSERS) & core.PLUG_PROPOSE        # exactly one class each


def test_reads_are_in_the_read_classes_and_writes_in_no_read_class():
    assert set(READ_TOOLS) <= core.PLUG_READS
    assert set(READ_VERBS) <= core.AREPO_READS <= core.CLI_READS
    tools = {tool for _, tool in WRITE_TOOLS}
    verbs = {verb for _, verb in WRITE_VERBS}
    assert not tools & (core.PLUG_READS | core.PLUG_WORKBENCH | core.PLUG_RECORD | core.PLUG_PROPOSE)
    assert not verbs & (core.CLI_READS | core.CLI_WORKBENCH | core.CLI_RECORD)
    assert not tools & set(READ_TOOLS) and not verbs & set(READ_VERBS)


def test_each_table_thing_is_in_exactly_one_table():
    tools = [t for ts in core.PLUG_TABLES.values() for t in ts]
    verbs = [v for vs in core.CLI_TABLES.values() for v in vs]
    assert len(tools) == len(set(tools)) == len(WRITE_TOOLS)
    assert len(verbs) == len(set(verbs)) == len(WRITE_VERBS)


def test_cards_in_every_lane_even_the_owning_one():
    for v in EDIT_VERBS:
        assert v in core.TICKS and v in core.OUT_OF_PLAY, v
    for v in AS_YOURS_VERBS + ["authority-check"]:
        assert v in core.AS_YOURS, v
    for v in NOT_TICKS:
        assert v not in core.TICKS, v
    assert "authority-check" not in core.TICKS            # a check by the AI under its own name goes ahead; Andy's name asks


# ---------------------------------------------------------------- tools: each table x each chat

def chats(lw):
    """name -> (chat folder, settings) for the five lanes, the case folder, an unknown chat, a folder outside, no lanes block."""
    out = {name: (lane_dir(lw, name), None) for name in ALL_LANES}
    out["case folder"] = (lw.case, None)
    out["outside the lanes folder"] = (lw.tmp, None)
    out["unknown"] = (None, None)
    out["no lanes block, in Strategy"] = (lane_dir(lw, "Strategy"), lw.off)
    out["no lanes block, in Record and court"] = (lane_dir(lw, RECORD_LANE), lw.off)
    out["no lanes block, unknown"] = (None, lw.off)
    out["no lanes block, case folder"] = (lw.case, lw.off)
    return out


FREE = {"case folder", "outside the lanes folder", "no lanes block, in Strategy", "no lanes block, in Record and court",
        "no lanes block, unknown", "no lanes block, case folder"}


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("table", sorted(TABLES))
def test_every_table_tool_in_every_chat(lw, table, form):
    for name, (chat, settings) in chats(lw).items():
        for tool in TABLES[table][1]:
            a = tool_ask(lw, form, tool, chat, settings)
            if name in FREE or name in owners(table):
                assert a is None, (table, tool, name, a)               # as today / the owning lane
            elif name == "unknown":
                assert is_unknown_block(a, table), (table, tool, name, a)
            else:
                assert is_table_block(a, name, table), (table, tool, name, a)


@pytest.mark.parametrize("form", FORMS)
def test_reads_pass_in_every_chat(lw, form):
    for name, (chat, settings) in chats(lw).items():
        for tool in READ_TOOLS:
            assert lw.ask(form + tool, {}, chat=chat, settings=settings) is None, (tool, name)


def test_the_record_lane_is_blocked_from_the_other_three_tables_and_owns_the_docket(lw):
    chat = lane_dir(lw, RECORD_LANE)
    for form in FORMS:
        for tool in TABLES["docket"][1]:
            assert tool_ask(lw, form, tool, chat) is None
        for table in ("discovery", "authorities", "costs"):
            for tool in TABLES[table][1]:
                assert is_table_block(tool_ask(lw, form, tool, chat), RECORD_LANE, table), tool
    # though the record lane is not locked for the record itself: as today
    assert lw.ask("mcp__arepo__intake_done", {}, chat=chat) is None
    assert lw.ask("mcp_arepo_propose_fact", {}, chat=chat) is None


def test_the_other_four_lanes_are_blocked_from_the_docket(lw):
    for lane in NON_RECORD_LANES:
        for tool in TABLES["docket"][1]:
            assert is_table_block(tool_ask(lw, "mcp__arepo__", tool, lane_dir(lw, lane)), lane, "docket"), (lane, tool)


def test_authorities_belong_to_both_strategy_and_drafting_and_filing_and_to_nobody_else(lw):
    for lane, ok in (("Strategy", True), ("Drafting and filing", True), ("Settlement", False), ("Discovery", False), (RECORD_LANE, False)):
        for tool in TABLES["authorities"][1]:
            a = tool_ask(lw, "mcp__arepo__", tool, lane_dir(lw, lane))
            assert (a is None) if ok else is_table_block(a, lane, "authorities"), (lane, tool)


def test_the_message_says_who_changes_it(lw):
    a = tool_ask(lw, "mcp__arepo__", "add_docket_entry", lane_dir(lw, "Strategy"))
    assert a["message"] == ("Record guard: this is the Strategy lane; the docket is changed by Record and court. "
                            "Hand it over with hand_over: what it is and why.")
    a = tool_ask(lw, "mcp__arepo__", "add_authority", lane_dir(lw, "Settlement"))
    assert a["message"] == ("Record guard: this is the Settlement lane; the authorities table is changed by Strategy or Drafting and "
                            "filing. Hand it over with hand_over: what it is and why.")
    a = tool_ask(lw, "mcp__arepo__", "add_cost", lane_dir(lw, RECORD_LANE))
    assert a["message"].startswith("Record guard: this is the Record and court lane; the costs table is changed by Settlement.")


def test_a_chat_in_the_lanes_folder_but_in_no_lane_changes_no_table(lw):
    for table in TABLES:
        for tool in TABLES[table][1]:
            a = tool_ask(lw, "mcp__arepo__", tool, lw.lanes)
            assert a is not None and a["action"] == "block" and "not in a lane" in a["message"], (table, tool)
            assert f"{PLAIN[table]} is changed by " in a["message"]


def test_lane_names_are_exact(lw):
    for name in ("discovery", "Discovery 2", "DISCOVERY"):
        (lw.lanes / name).mkdir(exist_ok=True)
        assert tool_ask(lw, "mcp__arepo__", "add_discovery", lw.lanes / name)["action"] == "block", name


def test_an_unclassed_table_looking_tool_is_refused_in_a_locked_lane(lw):
    for lane in NON_RECORD_LANES:
        a = lw.ask("mcp__arepo__add_docket_widget", {}, chat=lane_dir(lw, lane))
        assert is_lane_block(a, lane), lane
    assert lw.ask("mcp__arepo__add_docket_widget", {}, chat=lw.case) is None          # as today


# ---------------------------------------------------------------- the two proposing tools obey may_propose too

@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("tool", TABLE_PROPOSERS)
def test_table_proposals_respect_may_propose(lw, tool, form):
    s = lw.write("nopropose.json", may_propose=False)
    a = tool_ask(lw, form, tool, lane_dir(lw, "Discovery"), settings=s)
    assert a["action"] == "block" and "this is the Discovery lane" in a["message"] and "propos" in a["message"]
    assert f"Hand it to the {RECORD_LANE} lane with hand_over" in a["message"]
    # the table check comes first: another lane is told whose table it is
    assert is_table_block(tool_ask(lw, form, tool, lane_dir(lw, "Strategy"), settings=s), "Strategy", "discovery")
    # the other discovery tools are not proposals: they pass in the Discovery lane
    for other in ("add_discovery", "update_discovery"):
        assert tool_ask(lw, form, other, lane_dir(lw, "Discovery"), settings=s) is None, other
    # with proposals allowed, the owner is let through; the case folder is as today whatever the setting says
    assert tool_ask(lw, form, tool, lane_dir(lw, "Discovery")) is None
    assert tool_ask(lw, form, tool, lw.case, settings=s) is None
    assert tool_ask(lw, form, tool, lane_dir(lw, "Strategy"), settings=lw.off) is None


def test_unknown_chat_never_proposes_through_a_table_tool_either(lw):
    for tool in TABLE_PROPOSERS:
        assert is_unknown_block(tool_ask(lw, "mcp__arepo__", tool, None), "discovery")


# ---------------------------------------------------------------- verbs: each table x each chat, bare and through wrappers

def verb_ask(lw, how, verb, chat, settings=None):
    tool, args = wrappers(verb)[how]
    return lw.ask(tool, args, chat=chat, settings=settings)


@pytest.mark.parametrize("how", sorted(wrappers("x")))
@pytest.mark.parametrize("table", sorted(TABLES))
def test_every_table_verb_in_every_chat_through_every_wrapper(lw, table, how):
    for name, (chat, settings) in chats(lw).items():
        for verb in TABLES[table][2]:
            a = verb_ask(lw, how, verb, chat, settings)
            if name in FREE or name in owners(table):
                assert a == lw.ask(*wrappers(verb)[how], chat=chat, settings=lw.off), (verb, how, name)   # as today
                assert action(a) != "block" or "lane" not in a["message"], (verb, how, name, a)
                if verb in EDIT_VERBS and how in ("bare", "bash -c", "env", "xargs", "sudo", "eval"):
                    assert action(a) == "approve", (verb, how, name, a)           # a card in every lane, the owner's too
            elif name == "unknown":
                assert is_unknown_block(a, table), (verb, how, name, a)
            else:
                assert is_table_block(a, name, table), (verb, how, name, a)


def test_the_add_verbs_go_ahead_in_the_owning_lane_without_a_card(lw):
    for verb, lane in (("docket-add", RECORD_LANE), ("docket-load", RECORD_LANE), ("discovery-add", "Discovery"),
                       ("authority-add", "Strategy"), ("authority-use", "Drafting and filing"), ("cost-add", "Settlement")):
        assert lw.ask(*term(f"arepo {verb} X1 --who Hillside"), chat=lane_dir(lw, lane)) is None, verb


def test_every_edit_verb_asks_on_a_card_in_its_owning_lane_and_is_refused_when_nobody_would_be_asked(lw, monkeypatch):
    for verb in EDIT_VERBS:
        (table,) = [t for t, v in TABLES.items() if verb in v[2]]
        for lane in owners(table):
            a = lw.ask(*term(f"arepo {verb} X1 --why x --who Hillside"), chat=lane_dir(lw, lane))
            assert a["action"] == "approve", (verb, lane)
    for verb in AS_YOURS_VERBS + ["authority-unuse"]:
        card = lw.ask(*term(f"arepo {verb} X1 --why x --who Hillside"), chat=lw.case)["message"]
        assert "case record" in card
    assert "take something out of play" in lw.ask(*term("arepo authority-unuse AU1 DR1 --where x --why y --who H"), chat=lw.case)["message"]
    assert "record something as yours" in lw.ask(*term("arepo discovery-edit DV1 --why y --who H"), chat=lw.case)["message"]
    assert "record something as yours" in lw.ask(*term("arepo cost-edit CT1 --why y --who H"), chat=lw.case)["message"]
    monkeypatch.setenv("HERMES_YOLO_MODE", "1")
    for verb in EDIT_VERBS:
        (table,) = [t for t, v in TABLES.items() if verb in v[2]]
        a = lw.ask(*term(f"arepo {verb} X1 --why x --who Hillside"), chat=lane_dir(lw, owners(table)[0]))
        assert a["action"] == "block", verb


def test_table_blocks_are_blocks_even_with_approvals_off(lw, monkeypatch):
    monkeypatch.setenv("HERMES_YOLO_MODE", "1")
    assert is_table_block(lw.ask(*term("arepo cost-add CT1 --who H"), chat=lane_dir(lw, "Strategy")), "Strategy", "costs")
    assert is_table_block(tool_ask(lw, "mcp__arepo__", "add_cost", lane_dir(lw, RECORD_LANE)), RECORD_LANE, "costs")


def test_reads_pass_everywhere_on_the_command_line(lw):
    for name, (chat, settings) in chats(lw).items():
        for verb in READ_VERBS:
            for how in ("bare", "bash -c", "env", "xargs"):
                a = verb_ask(lw, how, verb, chat, settings)
                assert a == lw.ask(*wrappers(verb)[how], chat=chat, settings=lw.off), (verb, how, name)
                assert action(a) != "block", (verb, how, name)


WORKED_OUT = ("V=discovery-add; arepo $V DV1 --who H", "arepo $(echo cost-add) CT1", "echo cost-add | xargs arepo",
              "parallel arepo {} ::: docket-add")


def test_a_table_verb_worked_out_as_it_runs_is_refused_in_a_locked_lane_and_for_an_unknown_chat(lw):
    for lane in NON_RECORD_LANES:
        for cmd in WORKED_OUT:
            a = lw.ask(*term(cmd), chat=lane_dir(lw, lane))
            assert a is not None and a["action"] == "block" and f"{lane} lane" in a["message"], (lane, cmd)
    for cmd in WORKED_OUT:
        assert lw.ask(*term(cmd), chat=None)["action"] == "block", cmd


def test_a_table_verb_worked_out_as_it_runs_asks_in_the_record_lane_and_is_as_today_in_the_case_folder(lw):
    """The record lane is not locked: an Arepo command the guard can't read asks on a card there, as it always did (the card shows
    the whole call). A verb spelled out, through any wrapper, is refused; one worked out as it runs is Andy's to read."""
    for cmd in WORKED_OUT:
        assert lw.ask(*term(cmd), chat=lane_dir(lw, RECORD_LANE)) == lw.ask(*term(cmd), chat=lane_dir(lw, RECORD_LANE), settings=lw.off), cmd
        assert lw.ask(*term(cmd), chat=lw.case) == lw.ask(*term(cmd), chat=lw.case, settings=lw.off), cmd


SPELLINGS = ("uv run arepo {v} X1 --who H", "nohup timeout 5 arepo {v} X1 --who H", "parallel arepo {v} ::: X1", "watch arepo {v} X1",
             "su -c 'arepo {v} X1 --who H' me", "script -c 'arepo {v} X1 --who H' /dev/null", "A=1 B=2 arepo --db x.db {v} X1",
             "arepo --db '{db}' {v} X1 --who H", "./venv/bin/arepo {v} X1", "python3 -m arepo {v} X1", "echo X1 | xargs -I{{}} arepo {v} {{}}",
             "bash <<'EOF'\narepo {v} X1 --who H\nEOF", "true && arepo {v} X1 --who H", "arepo {v} X1 --who H &")


@pytest.mark.parametrize("spelling", SPELLINGS)
def test_a_table_verb_spelled_any_way_still_fails_closed_in_a_lane_that_does_not_own_it(lw, spelling):
    for table, verb in (("discovery", "discovery-add"), ("costs", "cost-edit"), ("docket", "docket-add"), ("authorities", "authority-use")):
        for lane in ALL_LANES:
            if lane in owners(table):
                continue
            cmd = spelling.format(v=verb, db=lw.case / "CASE.db")
            a = lw.ask(*term(cmd), chat=lane_dir(lw, lane))
            assert a is not None and a["action"] == "block" and f"{lane} lane" in a["message"], (cmd, lane, a)
        if table == "docket":                 # its owner is not turned away by the spelling (some of these ask or are refused for other reasons)
            for cmd in [spelling.format(v=verb, db=lw.case / "CASE.db")]:
                a = lw.ask(*term(cmd), chat=lane_dir(lw, RECORD_LANE))
                assert a is None or "docket is changed by" not in a["message"], (cmd, a)


def test_a_table_verb_inside_python_or_a_script_goes_round_no_table_lock(lw):
    """Arepo's own code and a database opened directly are refused in a locked lane and ask elsewhere, as today; the Record and court
    lane keeps that card (the guard cannot tell which table such code changes), so it is not a way round the table lock to anyone
    but a person who clicks Allow."""
    code = "from arepo.tables import discovery\ndiscovery.add()\n"
    for lane in NON_RECORD_LANES:
        a = lw.ask("execute_code", {"code": code}, chat=lane_dir(lw, lane))
        assert a["action"] == "block" and f"{lane} lane" in a["message"], lane
    assert lw.ask("execute_code", {"code": code}, chat=lane_dir(lw, RECORD_LANE))["action"] == "approve"


def test_p5_the_old_proposing_verbs_are_not_verbs_and_are_refused_in_a_lane(lw):
    for verb in ("discovery-served", "discovery-clock"):
        for lane in NON_RECORD_LANES:
            assert is_lane_block(lw.ask(*term(f"arepo {verb} DV1 --who H"), chat=lane_dir(lw, lane)), lane), (verb, lane)
        a = lw.ask(*term(f"arepo {verb} DV1 --who H"), chat=lane_dir(lw, "Discovery"))
        assert is_lane_block(a, "Discovery"), verb          # unclassed: refused, not let by as a Discovery write


# ---------------------------------------------------------------- P10: nothing recorded as the owner's without his yes

OWNER_WHO = ["--who Andy", "--who andy", "--who ANDY", "--who 'Andy'", "--who=Andy", "--who 'Andy (owner)'", "--who \"Andy Smith\"",
             "--who $WHO", "--who \"$(whoami)\"", "--who `id`"]
OTHER_WHO = ["--who Hillside", "--who 'Hermes (Strategy lane)'", "--who=Hillside", "--who Sandy", "--who Candy"]


@pytest.mark.parametrize("lane", ["Strategy", "Drafting and filing"])
@pytest.mark.parametrize("who", OWNER_WHO)
def test_p10_authority_check_naming_the_owner_asks_on_a_card(lw, lane, who):
    for how in (("bare", "env", "sudo") if any(q in who for q in "\"'`") else ("bare", "bash -c", "env", "sudo", "eval")):
        cmd = {"bare": "arepo authority-check AU1 --says x --how y {w}", "bash -c": "bash -c \"arepo authority-check AU1 --says x --how y {w}\"",
               "env": "env A=1 arepo authority-check AU1 --says x --how y {w}", "sudo": "sudo -n arepo authority-check AU1 {w}",
               "eval": "eval 'arepo authority-check AU1 --says x --how y {w}'"}[how].format(w=who)
        a = lw.ask(*term(cmd), chat=lane_dir(lw, lane))
        assert a is not None and a["action"] == "approve" and "record something as yours" in a["message"], (how, cmd, a)
        assert "case record" in a["message"]


@pytest.mark.parametrize("who", OTHER_WHO)
def test_p10_authority_check_under_the_ais_own_name_goes_ahead(lw, who):
    for lane in ("Strategy", "Drafting and filing"):
        assert lw.ask(*term(f"arepo authority-check AU1 --says x --how y {who}"), chat=lane_dir(lw, lane)) is None, who


def test_p10_the_card_is_refused_when_nobody_would_be_asked_and_other_lanes_are_still_told_it_is_not_theirs(lw, monkeypatch):
    cmd = "arepo authority-check AU1 --says x --how y --who Andy"
    assert lw.ask(*term(cmd), chat=lw.case)["action"] == "approve"                              # the front desk: a card
    for lane in ("Settlement", "Discovery", RECORD_LANE):
        assert is_table_block(lw.ask(*term(cmd), chat=lane_dir(lw, lane)), lane, "authorities")   # not a card: not theirs
    assert is_unknown_block(lw.ask(*term(cmd), chat=None), "authorities")
    monkeypatch.setenv("HERMES_YOLO_MODE", "1")
    assert lw.ask(*term(cmd), chat=lane_dir(lw, "Strategy"))["action"] == "block"


def test_p10_the_owner_names_come_from_the_settings_too(lw):
    path = lw.tmp / "owners.json"
    raw = json.loads(lw.on.read_text(encoding="utf-8"))
    raw["owner_names"] = ["Pat"]
    path.write_text(json.dumps(raw), encoding="utf-8")
    chat = lane_dir(lw, "Strategy")
    assert lw.ask(*term("arepo authority-check AU1 --who Pat"), chat=chat, settings=path)["action"] == "approve"
    assert lw.ask(*term("arepo authority-check AU1 --who Andy"), chat=chat, settings=path) is None       # replaced, not added


@pytest.mark.parametrize("form", FORMS)
def test_p10_the_plug_tool_check_authority_recorded_as_the_owner_asks_too(lw, form):
    for lane in ("Strategy", "Drafting and filing"):
        a = lw.ask(form + "check_authority", {"authority_id": "AU1", "filed_by": "Andy"}, chat=lane_dir(lw, lane))
        assert a["action"] == "approve" and "case record" in a["message"], lane
        assert lw.ask(form + "check_authority", {"authority_id": "AU1", "filed_by": "Hillside"}, chat=lane_dir(lw, lane)) is None
        assert lw.ask(form + "add_authority", {"filed_by": "Andy"}, chat=lane_dir(lw, lane)) is None     # only a check is the owner's word
    a = lw.ask(form + "check_authority", {"filed_by": "Andy"}, chat=lane_dir(lw, "Settlement"))
    assert is_table_block(a, "Settlement", "authorities")


# ---------------------------------------------------------------- the settings: an optional `tables` override

def test_the_lanes_tables_block_overrides_the_default_mapping(lw):
    s = lw.write("tables.json", tables={"costs": ["Strategy", "Settlement"], "discovery": []})
    assert tool_ask(lw, "mcp__arepo__", "add_cost", lane_dir(lw, "Strategy"), settings=s) is None
    assert tool_ask(lw, "mcp__arepo__", "add_cost", lane_dir(lw, "Settlement"), settings=s) is None
    assert is_table_block(tool_ask(lw, "mcp__arepo__", "add_cost", lane_dir(lw, "Discovery"), settings=s), "Discovery", "costs")
    assert is_table_block(lw.ask(*term("arepo cost-add CT1 --who H"), chat=lane_dir(lw, "Drafting and filing"), settings=s),
                          "Drafting and filing", "costs")
    # a table not named keeps its default
    assert tool_ask(lw, "mcp__arepo__", "add_docket_entry", lane_dir(lw, RECORD_LANE), settings=s) is None
    assert tool_ask(lw, "mcp__arepo__", "add_authority", lane_dir(lw, "Strategy"), settings=s) is None
    # a table named with an empty list is refused in every lane...
    for lane in ALL_LANES:
        a = tool_ask(lw, "mcp__arepo__", "add_discovery", lane_dir(lw, lane), settings=s)
        assert a["action"] == "block" and "no lane changes " in a["message"], lane
        assert lw.ask(*term("arepo discovery-add DV1 --who H"), chat=lane_dir(lw, lane), settings=s)["action"] == "block"
    assert tool_ask(lw, "mcp__arepo__", "add_discovery", None, settings=s)["action"] == "block"
    # ...except in the case folder, and with no lanes block at all
    assert tool_ask(lw, "mcp__arepo__", "add_discovery", lw.case, settings=s) is None
    assert tool_ask(lw, "mcp__arepo__", "add_discovery", lane_dir(lw, "Discovery"), settings=lw.off) is None


@pytest.mark.parametrize("bad", [{"nonsense": ["Strategy"]}, {"costs": "Settlement"}, {"costs": [1]}, {"costs": [""]}, ["costs"], "costs"])
def test_a_malformed_tables_block_fails_closed(lw, bad):
    s = lw.write("badtables.json", tables=bad)
    for chat in (lane_dir(lw, "Settlement"), lw.case, None):
        a = tool_ask(lw, "mcp__arepo__", "add_cost", chat, settings=s)
        assert a["action"] == "block", (bad, chat)
        assert lw.ask(*term("arepo cost-add CT1 --who H"), chat=chat, settings=s)["action"] == "block"


# ---------------------------------------------------------------- Hermes's own naming

def test_table_tools_under_hermes_own_naming(lw):
    import importlib.util
    import sys
    from test_lane_lock_guard import HERMES_AGENT
    src = HERMES_AGENT / "tools" / "mcp_tool_schema.py"
    if not src.is_file():
        pytest.skip("no Hermes on this machine")
    sys.path.insert(0, str(HERMES_AGENT))
    try:
        spec = importlib.util.spec_from_file_location("hermes_mcp_tool_schema_for_table_test", src)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    except Exception as e:
        pytest.skip(f"Hermes's tool naming could not be loaded: {e!r}")
    finally:
        sys.path.remove(str(HERMES_AGENT))
    for table, (own, tools, _, reads, _) in TABLES.items():
        for tool in tools:
            name = mod.mcp_prefixed_tool_name("arepo", tool)
            assert lw.ask(name, {"filed_by": "H"}, chat=lane_dir(lw, own[0])) is None, name
            assert is_table_block(lw.ask(name, {"filed_by": "H"}, chat=lane_dir(lw, "Settlement" if table != "costs" else "Strategy")),
                                  "Settlement" if table != "costs" else "Strategy", table), name
        for tool in reads:
            assert lw.ask(mod.mcp_prefixed_tool_name("arepo", tool), {}, chat=lane_dir(lw, "Strategy")) is None


# ---------------------------------------------------------------- the lane object

def test_lane_may_change(lw):
    s = core.Settings(json.loads(lw.on.read_text(encoding="utf-8")))
    for table in TABLES:
        assert s.lane_for(None).may_change(table) is False
        assert s.lane_for(str(lw.case)).may_change(table) is True
        assert s.lane_for(str(lw.lanes)).may_change(table) is False
        for lane in ALL_LANES:
            assert s.lane_for(str(lane_dir(lw, lane))).may_change(table) is (lane in owners(table)), (table, lane)
    off = core.Settings(json.loads(lw.off.read_text(encoding="utf-8")))
    assert all(off.lane_for(str(lane_dir(lw, "Strategy"))).may_change(t) for t in TABLES)
    assert all(off.lane_for(None).may_change(t) for t in TABLES)
