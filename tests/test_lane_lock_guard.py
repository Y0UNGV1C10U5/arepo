"""The lane lock in the record guard: only the Record and court lane changes the record.

Every other lane (a chat whose folder is inside <case>/Lanes/<lane name>/) may read the record, write on the
workbench and, if the settings allow it, make proposals; a record change is refused with a plain message that says
what to do instead. A chat in the case folder itself, or anywhere outside the lanes folder, is as it always was.
Made-up folders and names only.
"""
import ast
import importlib.util
import io
import json
import os
import re
import sys
import types
from contextlib import redirect_stdout
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
GUARD = ROOT / "hermes" / "record_guard.py"
spec = importlib.util.spec_from_file_location("lane_lock_guard_under_test", GUARD)
core = importlib.util.module_from_spec(spec)
sys.modules["lane_lock_guard_under_test"] = core
spec.loader.exec_module(core)

NON_RECORD_LANES = ["Discovery", "Drafting and filing", "Strategy", "Settlement"]
RECORD_LANE = "Record and court"

# What the owner named, written out here on purpose, apart from the guard's own lists.
OWNER_RECORD_VERBS = ["accept", "reject", "settle", "take-out", "bring-back", "scrub-backups", "finish-take-out",
                      "intake-by-machine", "migrate", "import-legacy", "import-ocr", "receive", "finish-intake", "answer",
                      "item-close", "confirm", "setting", "carry-signoffs", "draft-file", "file-away", "intake-done",
                      "move-in", "mark-read", "mark-resolve"]
OWNER_RECORD_TOOLS = ["add_arrival", "add_document", "intake_start", "render_page", "record_look", "read_mark", "resolve_mark",
                      "extract_page", "page_done", "intake_done", "file_away", "record_channel_read"]
OWNER_PROPOSALS = ["propose_fact", "propose_clock", "propose_letter", "propose_contradiction", "propose_change", "propose_changes"]
OWNER_WORKBENCH_VERBS = ["note-edit", "note-merge", "front-edit", "evidence-edit", "ruling-add", "ruling-edit", "decision-edit",
                         "draft-add", "draft-edit", "drafts-seed"]
OWNER_WORKBENCH_TOOLS = ["add_note", "update_note", "merge_notes", "add_front", "update_front", "hang_on_front", "add_evidence",
                         "update_evidence", "add_ruling", "add_rulings", "update_ruling", "add_decision", "update_decision",
                         "add_dependency", "add_dependencies", "end_dependency", "add_draft", "update_draft"]


# The read names of each table, which the guard's read classes must hold (DESIGN.md 2.3).
TABLE_READ_TOOLS = {"docket": {"list_docket", "open_docket_entry"}, "discovery": {"list_discovery", "open_discovery"},
                    "authorities": {"list_authorities", "open_authority"}, "costs": {"list_costs", "open_cost"}}
TABLE_READ_VERBS = {"docket": {"docket"}, "discovery": {"discovery"}, "authorities": {"authorities"}, "costs": {"costs"}}
# The email-header feature (R119, DESIGN.md sections 5 and 13): its names are fixed ahead of the code, and a feature is all there or not
# there at all (the same rule as a table's). Its plug tools both read; the one verb that writes is `email-headers-backfill`.
EMAIL_TOOLS = {"email_headers", "email_thread"}
EMAIL_VERBS = {"email-headers-backfill", "email-headers-preview", "email-headers", "email-thread"}


def action(answer):
    return answer["action"] if answer else "go"


@pytest.fixture
def lw(tmp_path, monkeypatch):
    """A made-up home with a case folder, its lanes, a profile, and the guard's settings (with and without lanes)."""
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("HERMES_YOLO_MODE", raising=False)
    case = home / "CLL" / "Made Up Matter — 00XX000"
    lanes = case / "Lanes"
    for name in [RECORD_LANE] + NON_RECORD_LANES:
        (lanes / name).mkdir(parents=True)
    (case / "Outputs").mkdir()
    (case / "Inbox").mkdir()
    (case / "CASE.db").write_bytes(b"")
    profile = home / ".hermes" / "profiles" / "case-profile"
    (profile / "skills").mkdir(parents=True)
    (profile / "config.yaml").write_text(
        "model:\n  default: x\napprovals:\n  mode: smart\n"
        f"mcp_servers:\n  arepo:\n    command: arepo\n    args: [plug, --db, {json.dumps(str(case / 'CASE.db'))}]\n", encoding="utf-8")
    base = {"case_roots": [str(home / "CLL")], "profile_dir": str(profile), "state_dir": str(tmp_path / "state")}
    lane_block = {"folder": str(lanes), "record_lane": RECORD_LANE, "may_propose": True, "unknown": "no record changes"}

    def write(name, **lane_changes):
        raw = dict(base)
        if lane_changes is not None and lane_changes != {"off": True}:
            raw["lanes"] = {**lane_block, **lane_changes}
        path = tmp_path / name
        path.write_text(json.dumps(raw), encoding="utf-8")
        return path

    on = write("lanes.json")
    off = write("nolanes.json", off=True)

    def ask(tool, args, chat=None, settings=None, session="s1"):
        payload = {"hook_event_name": "pre_tool_call", "tool_name": tool, "tool_input": args, "session_id": session,
                   "cwd": str(home)}
        if chat is not None:
            payload["chat_folder"] = str(chat)
        return core.respond(payload, settings or on)

    return types.SimpleNamespace(home=home, case=case, lanes=lanes, profile=profile, on=on, off=off, write=write, ask=ask,
                                 tmp=tmp_path)


def lane_dir(lw, name):
    return lw.lanes / name


def term(cmd):
    return "terminal", {"command": cmd}


# ---------------------------------------------------------------- the classification is complete

def _plug_tools(source):
    out = []
    for n in ast.walk(ast.parse(source)):
        if isinstance(n, ast.FunctionDef) and any(isinstance(d, ast.Call) and getattr(d.func, "id", "") == "tool"
                                                  for d in n.decorator_list):
            out.append(n.name)
    return out


def _cli_verbs():
    from arepo import cli
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            cli.main(["--help"])
    except SystemExit:
        pass
    m = re.search(r"\{([^}]*)\}", buf.getvalue())
    return m.group(1).split(",")


def table_tools():
    return set().union(*core.PLUG_TABLES.values())


def table_verbs():
    return set().union(*core.CLI_TABLES.values())


def unclassed_tools(source):
    known = core.PLUG_RECORD | core.PLUG_PROPOSE | core.PLUG_WORKBENCH | core.PLUG_READS | core.PLUG_HANDOVER | table_tools()
    return [t for t in _plug_tools(source) if t not in known]


def unclassed_verbs(verbs):
    known = core.CLI_RECORD | core.CLI_WORKBENCH | core.CLI_READS | table_verbs()
    return [v for v in verbs if v not in known]


def test_every_plug_tool_is_in_a_class():
    tools = _plug_tools((ROOT / "arepo" / "plug.py").read_text(encoding="utf-8"))
    assert len(tools) > 60                                    # the scan really found the tools
    assert unclassed_tools((ROOT / "arepo" / "plug.py").read_text(encoding="utf-8")) == []


def test_a_new_plug_tool_in_no_class_is_caught():
    fake = (ROOT / "arepo" / "plug.py").read_text(encoding="utf-8") + (
        "\n\n    @tool(description='made up')\n    def totally_new_made_up_tool() -> dict:\n        return {}\n")
    assert unclassed_tools(fake) == ["totally_new_made_up_tool"]


def test_every_arepo_verb_is_in_a_class():
    verbs = _cli_verbs()
    assert len(verbs) > 60
    assert unclassed_verbs(verbs) == []
    assert unclassed_verbs(verbs + ["brand-new-made-up-verb"]) == ["brand-new-made-up-verb"]


def test_each_thing_is_in_exactly_one_class_and_nothing_stale():
    tools = set(_plug_tools((ROOT / "arepo" / "plug.py").read_text(encoding="utf-8")))
    classes = [core.PLUG_RECORD, core.PLUG_PROPOSE, core.PLUG_WORKBENCH, core.PLUG_READS, core.PLUG_HANDOVER, table_tools()]
    assert sum(len(c) for c in classes) == len(set().union(*classes))        # no tool in two classes
    assert sum(len(v) for v in core.PLUG_TABLES.values()) == len(table_tools())   # nor in two tables
    # Nothing is stale: every tool the plug has is classed, and every classed name is a tool of the plug, except the names of a table
    # whose module is still a stub (DESIGN.md 2.3 fixes them ahead of the module). A table is all there or not there at all.
    stale = set().union(*classes) - tools
    assert set().union(*classes) >= tools
    for table in core.PLUG_TABLES:
        names = set(core.PLUG_TABLES[table]) | TABLE_READ_TOOLS[table]
        assert names <= tools or not (names & tools), (table, sorted(names - tools))      # all there, or none (a stub)
        if not names & tools:
            stale -= names
    assert EMAIL_TOOLS <= tools or not (EMAIL_TOOLS & tools), sorted(EMAIL_TOOLS - tools)      # the email feature: all there, or none
    if not EMAIL_TOOLS & tools:
        stale -= EMAIL_TOOLS
    assert stale == set(), stale
    verbs = set(_cli_verbs())
    vclasses = [core.CLI_RECORD, core.CLI_WORKBENCH, core.CLI_READS, table_verbs()]
    assert sum(len(c) for c in vclasses) == len(set().union(*vclasses))
    assert sum(len(v) for v in core.CLI_TABLES.values()) == len(table_verbs())
    missing = set().union(*vclasses) - verbs
    for table in core.CLI_TABLES:
        names = set(core.CLI_TABLES[table]) | TABLE_READ_VERBS[table]
        assert not (names & verbs) or names <= verbs, (table, sorted(names - verbs))     # all there, or none (a stub)
        if not names & verbs:
            missing -= names
    assert not (EMAIL_VERBS & verbs) or EMAIL_VERBS <= verbs, sorted(EMAIL_VERBS - verbs)      # the email feature: all there, or none
    if not EMAIL_VERBS & verbs:
        missing -= EMAIL_VERBS
    assert missing == set(), missing
    assert core.AREPO_READS <= core.CLI_READS                                # what the guard already calls a read stays one


def test_a_new_table_tool_or_verb_in_no_class_is_caught():
    fake = (ROOT / "arepo" / "plug.py").read_text(encoding="utf-8") + (
        "\n\n    @tool(description='made up')\n    def add_docket_widget() -> dict:\n        return {}\n")
    assert unclassed_tools(fake) == ["add_docket_widget"]
    assert unclassed_verbs(["docket-add", "docket-widget"]) == ["docket-widget"]


def test_the_owners_own_words_are_classed_as_he_said():
    assert set(OWNER_RECORD_VERBS) <= core.CLI_RECORD
    assert set(OWNER_RECORD_TOOLS) <= core.PLUG_RECORD
    assert set(OWNER_PROPOSALS) == core.PLUG_PROPOSE
    assert set(OWNER_WORKBENCH_VERBS) <= core.CLI_WORKBENCH
    assert set(OWNER_WORKBENCH_TOOLS) <= core.PLUG_WORKBENCH
    assert {"session_start", "progress", "list_notes", "open_fact", "search"} <= core.PLUG_READS
    assert {"take-out-preview", "taken-out", "scrub-backups-preview"} <= core.CLI_READS


# ---------------------------------------------------------------- no lanes block: exactly as today

def test_without_a_lanes_block_nothing_changes(lw):
    for chat in (None, "", lw.case, lane_dir(lw, "Strategy"), lane_dir(lw, RECORD_LANE), lw.tmp):
        assert action(lw.ask(*term("arepo settle N1 --who Andy"), chat=chat, settings=lw.off)) == "approve"
        assert action(lw.ask(*term("arepo file-away DOC1 --kind court --title x --who H"), chat=chat, settings=lw.off)) == "go"
        assert action(lw.ask("mcp_arepo_file_away", {}, chat=chat, settings=lw.off)) == "go"
        assert action(lw.ask("mcp_arepo_propose_fact", {}, chat=chat, settings=lw.off)) == "go"


def test_a_lanes_block_is_ignored_when_it_is_absent_from_the_file_even_with_a_chat_folder(lw):
    a = lw.ask(*term("arepo accept P1 --who Andy"), chat=lane_dir(lw, "Strategy"), settings=lw.off)
    assert a["action"] == "approve"


# ---------------------------------------------------------------- the lock, lane by lane, wrapper by wrapper

def wrappers(verb):
    """The same command reached bare and through the wrappers the guard follows."""
    rest = "X1 --who Hillside"
    return {
        "bare": term(f"arepo {verb} {rest}"),
        "bash -c": term(f"bash -c 'arepo {verb} {rest}'"),
        "sh -c nested": term(f"sh -c \"bash -c 'arepo {verb} {rest}'\""),
        "env": term(f"env FOO=1 arepo {verb} {rest}"),
        "xargs": term(f"echo X1 | xargs arepo {verb} --who Hillside"),
        "find -exec": term(f"find . -name x -exec arepo {verb} {{}} --who Hillside \\;"),
        "sudo": term(f"sudo -n arepo {verb} {rest}"),
        "python -m": term(f"python3 -m arepo {verb} {rest}"),
        "subshell": term(f"( arepo {verb} {rest} )"),
        "eval": term(f"eval 'arepo {verb} {rest}'"),
        "execute_code list": ("execute_code", {"code": f"import subprocess\nsubprocess.run(['arepo', '{verb}', 'X1', '--who', 'Hillside'])"}),
        "execute_code string": ("execute_code", {"code": f"import os\nos.system('arepo {verb} {rest}')"}),
        "python -c": term(f"python3 -c \"import subprocess; subprocess.run(['arepo', '{verb}', 'X1'])\""),
    }


def is_lane_block(a, lane):
    return (a is not None and a["action"] == "block"
            and a["message"].startswith(f"Record guard: this is the {lane} lane, which doesn't change the record.")
            and f"Hand it to the {RECORD_LANE} lane with hand_over: what it is and why." in a["message"])


@pytest.mark.parametrize("lane", NON_RECORD_LANES)
def test_every_record_verb_is_refused_in_every_other_lane_through_every_wrapper(lw, lane):
    chat = lane_dir(lw, lane)
    missed = []
    for verb in sorted(core.CLI_RECORD):
        for how, (tool, args) in wrappers(verb).items():
            if not is_lane_block(lw.ask(tool, args, chat=chat), lane):
                missed.append((verb, how))
    assert missed == []


@pytest.mark.parametrize("lane", NON_RECORD_LANES)
def test_every_record_tool_is_refused_in_every_other_lane(lw, lane):
    chat = lane_dir(lw, lane)
    for t in sorted(core.PLUG_RECORD):
        assert is_lane_block(lw.ask(f"mcp_arepo_{t}", {"doc_id": "DOC1"}, chat=chat), lane), t


def test_erase_and_the_other_hard_ones_are_refused_with_their_flags(lw):
    chat = lane_dir(lw, "Strategy")
    for cmd in ("arepo take-out N1 --erase --who Andy --why x", "arepo scrub-backups --who Andy --why x",
                "arepo intake-by-machine --dry-run", "arepo take-out F0001 --who Andy --why x --db /somewhere/else.db",
                f"arepo settle N1 --who Andy --db '{lw.case}/CASE.db'"):
        assert is_lane_block(lw.ask(*term(cmd), chat=chat), "Strategy"), cmd


def test_the_database_and_arepos_own_code_are_refused_in_another_lane(lw):
    chat = lane_dir(lw, "Settlement")
    db = lw.case / "CASE.db"
    for call in (term(f"sqlite3 '{db}' 'update facts set x=1'"),
                 ("execute_code", {"code": f"import sqlite3\nsqlite3.connect({str(db)!r}).execute('update facts set x=1')"}),
                 ("execute_code", {"code": "from arepo import record\nrecord.anything()"}),
                 term("python3 -c 'import arepo.record'")):
        a = lw.ask(*call, chat=chat)
        assert a["action"] == "block" and "Settlement lane" in a["message"] and RECORD_LANE in a["message"], call


def test_a_chat_in_the_record_lane_is_as_today(lw):
    chat = lane_dir(lw, RECORD_LANE)
    for verb in sorted(core.CLI_RECORD):
        for how, (tool, args) in wrappers(verb).items():
            assert lw.ask(tool, args, chat=chat) == lw.ask(tool, args, chat=chat, settings=lw.off), (verb, how)
    for t in sorted(core.PLUG_RECORD | core.PLUG_PROPOSE):
        assert lw.ask(f"mcp_arepo_{t}", {}, chat=chat) is None


def test_a_chat_in_the_case_folder_is_as_today(lw):
    for chat in (lw.case, lw.case / "Outputs", lw.lanes.parent, lw.home):
        for verb in sorted(core.CLI_RECORD):
            for how, (tool, args) in wrappers(verb).items():
                assert lw.ask(tool, args, chat=chat) == lw.ask(tool, args, chat=chat, settings=lw.off), (verb, how)


# ---------------------------------------------------------------- workbench and reads: as today, in every lane

ALL_CHATS = ["Discovery", "Drafting and filing", "Strategy", "Settlement", RECORD_LANE]


@pytest.mark.parametrize("lane", ALL_CHATS)
def test_workbench_edits_still_ask_on_their_card_in_every_lane(lw, lane):
    chat = lane_dir(lw, lane)
    for verb in sorted(core.CLI_WORKBENCH):
        for how in ("bare", "bash -c", "env", "xargs"):
            tool, args = wrappers(verb)[how]
            mine, today = lw.ask(tool, args, chat=chat), lw.ask(tool, args, chat=chat, settings=lw.off)
            assert mine == today, (verb, how, mine)
            assert action(mine) != "block" or "lane" not in mine["message"], (verb, how)
    for verb in ("note-edit", "front-edit", "ruling-add", "draft-add"):
        assert lw.ask(*term(f"arepo {verb} X1 --who Hillside"), chat=chat)["action"] == "approve"
    for t in sorted(core.PLUG_WORKBENCH | {"hand_over"}):          # R143: leaving a hand-over passes in every lane, as the workbench does (closing one: test_handovers.py)
        assert lw.ask(f"mcp_arepo_{t}", {}, chat=chat) is None, t


@pytest.mark.parametrize("lane", ALL_CHATS)
def test_reads_pass_everywhere(lw, lane):
    chat = lane_dir(lw, lane)
    for verb in sorted(core.CLI_READS):
        if verb in ("taken-out", "plug"):
            continue
        tool, args = term(f"arepo {verb} X1" + (" --no-mark" if verb in core.CLI_BOOKMARK else ""))   # round 3 (P6): the bookmark verb only without a mark
        assert lw.ask(tool, args, chat=chat) == lw.ask(tool, args, chat=chat, settings=lw.off), verb
        assert action(lw.ask(tool, args, chat=chat)) != "block", verb
    for t in sorted(core.PLUG_READS):
        assert lw.ask(f"mcp_arepo_{t}", {"mark": False}, chat=chat) is None, t   # round 3 (P6): mark false, for the two bookmark tools
    assert lw.ask("mcp_arepo_session_start", {"given_to": "Andy", "mark": False}, chat=chat) is None
    assert lw.ask("mcp_arepo_progress", {"given_to": "Andy", "mark": False}, chat=chat) is None
    assert lw.ask(*term("ls -la && cat notes.txt"), chat=chat) is None
    assert lw.ask("read_file", {"path": "/tmp/made-up.txt"}, chat=chat) is None


def test_the_previews_and_the_plain_lists_read_in_another_lane(lw):
    chat = lane_dir(lw, "Strategy")
    for cmd in ("arepo take-out-preview F0001", "arepo taken-out", "arepo scrub-backups-preview"):
        assert action(lw.ask(*term(cmd), chat=chat)) == "go", cmd


# ---------------------------------------------------------------- proposals

@pytest.mark.parametrize("lane", NON_RECORD_LANES)
def test_proposals_pass_in_another_lane_when_allowed(lw, lane):
    for t in sorted(core.PLUG_PROPOSE):
        assert lw.ask(f"mcp_arepo_{t}", {}, chat=lane_dir(lw, lane)) is None, t


@pytest.mark.parametrize("lane", NON_RECORD_LANES)
def test_proposals_are_refused_when_may_propose_is_false(lw, lane):
    s = lw.write("nopropose.json", may_propose=False)
    for t in sorted(core.PLUG_PROPOSE):
        a = lw.ask(f"mcp_arepo_{t}", {}, chat=lane_dir(lw, lane), settings=s)
        assert a["action"] == "block" and f"this is the {lane} lane" in a["message"], t
        assert "propos" in a["message"] and f"Hand it to the {RECORD_LANE} lane with hand_over" in a["message"], t
    # the record lane still proposes; the lock on record changes is unchanged
    assert lw.ask("mcp_arepo_propose_fact", {}, chat=lane_dir(lw, RECORD_LANE), settings=s) is None
    assert lw.ask("mcp_arepo_propose_fact", {}, chat=lw.case, settings=s) is None
    assert lw.ask("mcp_arepo_add_note", {}, chat=lane_dir(lw, lane), settings=s) is None


# ---------------------------------------------------------------- finding the lane

def test_a_lane_folder_reached_through_a_symlink_is_still_that_lane(lw):
    link = lw.tmp / "somewhere" / "short-cut"
    link.parent.mkdir()
    link.symlink_to(lane_dir(lw, "Strategy"))
    assert is_lane_block(lw.ask(*term("arepo settle N1 --who Andy"), chat=link), "Strategy")
    deeper = lane_dir(lw, "Discovery") / "sub" / "deeper"
    deeper.mkdir(parents=True)
    assert is_lane_block(lw.ask(*term("arepo settle N1 --who Andy"), chat=deeper), "Discovery")
    link2 = lw.tmp / "somewhere" / "to-sub"
    link2.symlink_to(deeper)
    assert is_lane_block(lw.ask(*term("arepo settle N1 --who Andy"), chat=link2), "Discovery")


def test_dot_dot_in_the_folder_is_followed(lw):
    # Strategy/../Discovery is Discovery; Strategy/../../ is the case folder (full rights); Record lane/../Strategy is Strategy
    assert is_lane_block(lw.ask(*term("arepo settle N1 --who Andy"), chat=str(lane_dir(lw, "Strategy")) + "/../Discovery"), "Discovery")
    assert is_lane_block(lw.ask(*term("arepo settle N1 --who Andy"), chat=str(lane_dir(lw, RECORD_LANE)) + "/../Strategy"), "Strategy")
    assert lw.ask(*term("arepo settle N1 --who Andy"), chat=str(lane_dir(lw, "Strategy")) + "/../..")["action"] == "approve"
    assert is_lane_block(lw.ask(*term("arepo settle N1 --who Andy"), chat=str(lw.case) + "/Outputs/../Lanes/Settlement"), "Settlement")
    # escaping the record lane by .. into the lanes folder itself is not the record lane
    a = lw.ask(*term("arepo settle N1 --who Andy"), chat=str(lane_dir(lw, RECORD_LANE)) + "/..")
    assert a["action"] == "block"


def test_a_symlink_that_looks_like_a_lane_but_leads_out_is_what_it_leads_to(lw):
    out = lw.tmp / "elsewhere"
    out.mkdir()
    (lw.lanes / "Looks Like A Lane").symlink_to(out)
    # it leads outside the lanes folder: today's behaviour
    assert lw.ask(*term("arepo settle N1 --who Andy"), chat=lw.lanes / "Looks Like A Lane")["action"] == "approve"
    # a symlink named like the record lane but leading into another lane is that other lane
    (lw.tmp / "Record and court").symlink_to(lane_dir(lw, "Settlement"))
    assert is_lane_block(lw.ask(*term("arepo settle N1 --who Andy"), chat=lw.tmp / "Record and court"), "Settlement")


def test_a_folder_only_named_like_a_lane_but_outside_the_lanes_folder_is_as_today(lw):
    for p in (lw.case / "Strategy", lw.tmp / "Lanes" / "Strategy", lw.home / "Strategy", lw.case / "Outputs" / "Lanes" / "Strategy"):
        p.mkdir(parents=True)
        assert lw.ask(*term("arepo settle N1 --who Andy"), chat=p) == lw.ask(*term("arepo settle N1 --who Andy"), chat=p, settings=lw.off)
        assert lw.ask(*term("arepo settle N1 --who Andy"), chat=p)["action"] == "approve"
    # and a lanes folder that merely starts with the same letters
    near = lw.case / "Lanes-old" / "Strategy"
    near.mkdir(parents=True)
    assert lw.ask(*term("arepo settle N1 --who Andy"), chat=near)["action"] == "approve"


def test_a_folder_under_the_lanes_folder_with_an_unknown_name_gets_no_record_changes(lw):
    (lw.lanes / "Some Lane Nobody Listed").mkdir()
    chat = lw.lanes / "Some Lane Nobody Listed"
    assert is_lane_block(lw.ask(*term("arepo settle N1 --who Andy"), chat=chat), "Some Lane Nobody Listed")
    assert is_lane_block(lw.ask("mcp_arepo_file_away", {}, chat=chat), "Some Lane Nobody Listed")
    assert lw.ask("mcp_arepo_add_note", {}, chat=chat) is None
    assert lw.ask("mcp_arepo_propose_fact", {}, chat=chat) is None
    assert lw.ask("mcp_arepo_open_fact", {}, chat=chat) is None


def test_a_later_lane_works_like_any_other_non_record_lane(lw):
    for later in ("Trial", "After judgment and appeal"):
        chat = lw.lanes / later          # a folder not even made yet
        assert is_lane_block(lw.ask(*term("arepo settle N1 --who Andy"), chat=chat), later)


def test_the_lanes_folder_itself_has_no_lane_name_and_is_not_a_record_lane(lw):
    a = lw.ask(*term("arepo settle N1 --who Andy"), chat=lw.lanes)
    assert a["action"] == "block" and RECORD_LANE in a["message"]
    assert lw.ask("mcp_arepo_add_note", {}, chat=lw.lanes) is None


def test_the_record_lane_name_is_exact(lw):
    for name in ("record and court", "Record and court 2", "Record and Court"):
        (lw.lanes / name).mkdir(exist_ok=True)
        a = lw.ask(*term("arepo settle N1 --who Andy"), chat=lw.lanes / name)
        assert a["action"] == "block", name or a


def test_unknown_chat_folder_with_lanes_configured_gets_no_record_changes(lw):
    for chat in (None, ""):
        a = lw.ask(*term("arepo settle N1 --who Andy"), chat=chat)
        assert a["action"] == "block" and "can't tell which lane" in a["message"] and RECORD_LANE in a["message"]
        assert lw.ask("mcp_arepo_file_away", {}, chat=chat)["action"] == "block"
        assert lw.ask("mcp_arepo_propose_fact", {}, chat=chat) is None            # proposals follow may_propose
        assert lw.ask("mcp_arepo_add_note", {}, chat=chat) is None
        assert lw.ask("mcp_arepo_session_start", {"mark": False}, chat=chat) is None   # round 3 (P6): unmarked only
        assert lw.ask(*term("arepo note-edit N1 --who Andy"), chat=chat)["action"] == "approve"
        assert lw.ask(*term("arepo search x"), chat=chat) is None
    s = lw.write("nopropose.json", may_propose=False)
    assert lw.ask("mcp_arepo_propose_fact", {}, chat="", settings=s)["action"] == "block"
    # a folder that doesn't exist at all under any known place is outside the lanes folder: as today, not unknown
    assert lw.ask(*term("arepo settle N1 --who Andy"), chat="/nowhere/made/up")["action"] == "approve"


def test_unknown_setting_other_than_the_default_still_refuses(lw):
    s = lw.write("odd.json", unknown="whatever")
    assert lw.ask("mcp_arepo_file_away", {}, chat="", settings=s)["action"] == "block"


def test_the_shell_hook_path_has_no_chat_folder_so_it_is_unknown(lw):
    """main() reads the call from stdin, with no chat_folder: the guard treats the lane as unknown."""
    import subprocess
    payload = {"tool_name": "mcp_arepo_file_away", "tool_input": {}, "session_id": "h1", "cwd": str(lw.home)}
    r = subprocess.run([sys.executable, str(GUARD), "--settings", str(lw.on)], input=json.dumps(payload),
                       capture_output=True, text=True, env={**os.environ, "HOME": str(lw.home)}, timeout=30)
    assert json.loads(r.stdout)["action"] == "block"
    payload["tool_name"] = "mcp_arepo_add_note"
    r = subprocess.run([sys.executable, str(GUARD), "--settings", str(lw.on)], input=json.dumps(payload),
                       capture_output=True, text=True, env={**os.environ, "HOME": str(lw.home)}, timeout=30)
    assert r.stdout.strip() == ""


def test_the_payloads_cwd_is_not_used_for_the_lane(lw):
    """cwd is the server's own folder: a cwd inside a lane must not make an unknown chat that lane, nor the reverse."""
    payload = {"hook_event_name": "pre_tool_call", "tool_name": "mcp_arepo_file_away", "tool_input": {}, "session_id": "c1",
               "cwd": str(lane_dir(lw, RECORD_LANE))}
    assert core.respond(payload, lw.on)["action"] == "block"
    payload.update(cwd=str(lane_dir(lw, "Strategy")), chat_folder=str(lane_dir(lw, RECORD_LANE)))
    assert core.respond(payload, lw.on) is None


def test_the_block_is_a_block_even_with_approvals_off(lw, monkeypatch):
    monkeypatch.setenv("HERMES_YOLO_MODE", "1")
    a = lw.ask(*term("arepo settle N1 --who Andy"), chat=lane_dir(lw, "Strategy"))
    assert is_lane_block(a, "Strategy")


def test_a_malformed_lanes_block_fails_closed(lw):
    path = lw.tmp / "bad.json"
    path.write_text(json.dumps({"case_roots": [str(lw.home / "CLL")], "lanes": {"record_lane": RECORD_LANE}}), encoding="utf-8")
    a = core.respond({"tool_name": "mcp_arepo_file_away", "tool_input": {}, "chat_folder": str(lw.case)}, path)
    assert a["action"] == "block"


# ---------------------------------------------------------------- the plugin passes the chat's folder

def _plugin(lw):
    import shutil
    plugin = lw.tmp / "plugins" / "record-guard"
    shutil.copytree(ROOT / "hermes" / "record-guard", plugin)
    shutil.copy(GUARD, plugin / "record_guard.py")
    shutil.copy(lw.on, plugin / "record_guard.json")
    s = importlib.util.spec_from_file_location("lane_plugin_under_test", plugin / "__init__.py")
    mod = importlib.util.module_from_spec(s)
    s.loader.exec_module(mod)
    return mod


@pytest.fixture
def hermes_cwd(monkeypatch):
    """A stand-in for Hermes's agent.runtime_cwd."""
    pkg = types.ModuleType("agent")
    pkg.__path__ = []
    mod = types.ModuleType("agent.runtime_cwd")
    box = {"scoped": "", "terminal": ""}
    mod.scoped_session_cwd = lambda: box["scoped"]
    mod.scope_terminal_cwd = lambda: box["terminal"]
    monkeypatch.setitem(sys.modules, "agent", pkg)
    monkeypatch.setitem(sys.modules, "agent.runtime_cwd", mod)
    return box, mod


def test_the_plugin_reads_the_chat_folder_from_hermes(lw, hermes_cwd):
    box, _ = hermes_cwd
    plugin = _plugin(lw)
    seen = []
    real = plugin._core.respond
    plugin._core.respond = lambda payload, path: (seen.append(payload.get("chat_folder")), real(payload, path))[1]
    box["scoped"] = str(lane_dir(lw, "Strategy"))
    a = plugin._guard(tool_name="mcp_arepo_file_away", args={}, task_id="t1")
    assert seen[-1] == box["scoped"] and is_lane_block(a, "Strategy")
    box["scoped"] = str(lane_dir(lw, RECORD_LANE))
    assert plugin._guard(tool_name="mcp_arepo_file_away", args={}, task_id="t1") is None
    # the scoped value empty: the terminal's scope is the fallback
    box["scoped"], box["terminal"] = "", str(lane_dir(lw, "Discovery"))
    a = plugin._guard(tool_name="mcp_arepo_file_away", args={}, task_id="t1")
    assert seen[-1] == box["terminal"] and is_lane_block(a, "Discovery")
    # both empty: unknown
    box["terminal"] = ""
    a = plugin._guard(tool_name="mcp_arepo_file_away", args={}, task_id="t1")
    assert seen[-1] == "" and a["action"] == "block" and "can't tell which lane" in a["message"]
    # the payload's cwd is still the server's own folder
    assert plugin._guard(tool_name="mcp_arepo_add_note", args={}, task_id="t1") is None


def test_the_plugin_outside_hermes_has_no_chat_folder(lw, monkeypatch):
    monkeypatch.setitem(sys.modules, "agent", None)           # makes `import agent...` fail
    monkeypatch.setitem(sys.modules, "agent.runtime_cwd", None)
    plugin = _plugin(lw)
    seen = []
    real = plugin._core.respond
    plugin._core.respond = lambda payload, path: (seen.append(payload.get("chat_folder")), real(payload, path))[1]
    a = plugin._guard(tool_name="mcp_arepo_file_away", args={}, task_id="t1")
    assert seen == [""] and a["action"] == "block"


def test_the_plugin_survives_a_hermes_that_raises_or_lacks_one_of_the_two_functions(lw, hermes_cwd):
    box, mod = hermes_cwd
    plugin = _plugin(lw)
    del mod.scoped_session_cwd                                  # an older Hermes: only the terminal scope
    box["terminal"] = str(lane_dir(lw, "Settlement"))
    assert is_lane_block(plugin._guard(tool_name="mcp_arepo_file_away", args={}, task_id="t1"), "Settlement")
    mod.scoped_session_cwd = lambda: (_ for _ in ()).throw(RuntimeError("no session"))
    assert is_lane_block(plugin._guard(tool_name="mcp_arepo_file_away", args={}, task_id="t1"), "Settlement")


def test_a_verb_or_program_worked_out_as_it_runs_is_refused_in_another_lane(lw):
    chat = lane_dir(lw, "Strategy")
    for cmd in ("V=settle; arepo $V N1 --who Andy", "A=arepo; $A settle N1 --who Andy", "arepo $(echo settle) N1",
                "echo settle | xargs arepo", "echo 'arepo settle N1' | bash", "alias a=arepo; a settle N1 --who Andy",
                "arepo --who Andy 'unterminated settle N1", "parallel arepo {} ::: settle",
                "uv run arepo file-away DOC1 --kind court --title x --who H", "nohup timeout 5 arepo bring-back N1 --who Andy"):
        a = lw.ask(*term(cmd), chat=chat)
        assert a is not None and a["action"] == "block" and "Strategy lane" in a["message"], cmd


def test_a_script_the_guard_has_not_read_is_refused_in_another_lane(lw):
    a = lw.ask(*term("python3 /tmp/made-up-script.py"), chat=lane_dir(lw, "Strategy"))
    assert a["action"] == "block" and "Strategy lane" in a["message"]
    # In the record lane an unread script that names neither Arepo nor a database is ordinary work: no card.
    assert lw.ask(*term("python3 /tmp/made-up-script.py"), chat=lane_dir(lw, RECORD_LANE)) is None
    # Named Arepo or a database, it still asks.
    assert lw.ask(*term("python3 /tmp/made-up-script.py --db /x/CASE.db"), chat=lane_dir(lw, RECORD_LANE))["action"] == "approve"


def test_a_script_written_in_a_lane_that_reaches_the_record_is_refused_when_written(lw):
    chat = lane_dir(lw, "Discovery")
    path = str(lw.tmp / "helper.py")
    a = lw.ask("write_file", {"path": path, "content": "from arepo import record\nrecord.x()\n"}, chat=chat)
    assert a["action"] == "block" and "Discovery lane" in a["message"]
    assert lw.ask("write_file", {"path": path, "content": "print('hello')\n"}, chat=chat) is None


def test_only_the_lanes_that_do_not_change_the_record_are_locked_by_the_chat_folder_not_the_session(lw):
    """One session id, two chats in two lanes: each call is judged by its own chat folder."""
    for _ in range(2):
        assert is_lane_block(lw.ask(*term("arepo settle N1 --who Andy"), chat=lane_dir(lw, "Strategy"), session="same"), "Strategy")
        assert lw.ask(*term("arepo settle N1 --who Andy"), chat=lane_dir(lw, RECORD_LANE), session="same")["action"] == "approve"


# ---------------------------------------------------------------- the names Hermes really gives the plug's tools
# Hermes registers an MCP server's tools as mcp__<server>__<tool> (double underscores; tools/mcp_tool_schema.py,
# mcp_prefixed_tool_name). Older builds used mcp_<server>_<tool>. The lane lock must judge both, or it never fires.

HERMES_AGENT = Path(os.environ.get("HERMES_AGENT_DIR", os.path.expanduser("~/.hermes/hermes-agent")))
REAL_PREFIX = "mcp__arepo__"


@pytest.mark.parametrize("lane", NON_RECORD_LANES)
def test_record_tools_under_hermes_real_names_are_refused(lw, lane):
    chat = lane_dir(lw, lane)
    for t in sorted(core.PLUG_RECORD):
        assert is_lane_block(lw.ask(REAL_PREFIX + t, {"doc_id": "DOC1"}, chat=chat), lane), t


def test_unclassed_tool_under_the_real_name_is_refused_in_a_lane(lw):
    a = lw.ask(REAL_PREFIX + "some_new_tool_nobody_classed", {}, chat=lane_dir(lw, "Strategy"))
    assert is_lane_block(a, "Strategy")


@pytest.mark.parametrize("lane", NON_RECORD_LANES)
def test_reads_and_workbench_under_the_real_names_pass(lw, lane):
    chat = lane_dir(lw, lane)
    for t in sorted(core.PLUG_READS | core.PLUG_WORKBENCH | core.PLUG_PROPOSE | core.PLUG_HANDOVER):
        assert lw.ask(REAL_PREFIX + t, {"mark": False, "for_lane": lane}, chat=chat) is None, t   # round 3 (P6): mark false for the bookmark tools; R143: a lane closes its own hand-overs


def test_proposals_under_the_real_names_follow_may_propose(lw):
    s = lw.write("nopropose-real.json", may_propose=False)
    for t in sorted(core.PLUG_PROPOSE):
        a = lw.ask(REAL_PREFIX + t, {}, chat=lane_dir(lw, "Strategy"), settings=s)
        assert a["action"] == "block" and "this is the Strategy lane" in a["message"] and "propos" in a["message"], t
        assert lw.ask(REAL_PREFIX + t, {}, chat=lane_dir(lw, RECORD_LANE), settings=s) is None, t


def test_record_lane_and_case_folder_unchanged_under_the_real_names(lw):
    for t in sorted(core.PLUG_RECORD):
        for chat in (lane_dir(lw, RECORD_LANE), lw.case):
            assert lw.ask(REAL_PREFIX + t, {}, chat=chat) == lw.ask(REAL_PREFIX + t, {}, chat=chat, settings=lw.off), t


def test_lane_lock_matches_hermes_own_tool_naming(lw):
    """Cross-check with the Hermes on this machine (skipped where there is none): the name Hermes gives each plug tool
    must be judged by its class. Catches a future change in how Hermes names MCP tools."""
    src = HERMES_AGENT / "tools" / "mcp_tool_schema.py"
    if not src.is_file():
        pytest.skip("no Hermes on this machine")
    sys.path.insert(0, str(HERMES_AGENT))
    try:
        spec = importlib.util.spec_from_file_location("hermes_mcp_tool_schema_for_test", src)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    except Exception as e:                       # Hermes's own imports didn't load here: say so, don't pass silently
        pytest.skip(f"Hermes's tool naming could not be loaded: {e!r}")
    finally:
        sys.path.remove(str(HERMES_AGENT))
    chat = lane_dir(lw, "Strategy")
    for t in sorted(core.PLUG_RECORD):
        assert is_lane_block(lw.ask(mod.mcp_prefixed_tool_name("arepo", t), {}, chat=chat), "Strategy"), t
    for t in sorted(core.PLUG_READS | core.PLUG_WORKBENCH | core.PLUG_HANDOVER):
        assert lw.ask(mod.mcp_prefixed_tool_name("arepo", t), {"mark": False, "for_lane": "Strategy"}, chat=chat) is None, t   # round 3 (P6)


# ---------------------------------------------------------------- round 3, P1: a WebUI turn with no folder is unknown, never the terminal's folder

_UNSET_FAKE = object()


@pytest.fixture
def webui(monkeypatch):
    """A stand-in for Hermes's gateway.session_context: the WebUI's session-id context variable, unbound at first."""
    import contextvars
    pkg = types.ModuleType("gateway")
    pkg.__path__ = []
    mod = types.ModuleType("gateway.session_context")
    mod._UNSET = _UNSET_FAKE
    mod._SESSION_UI_SESSION_ID = contextvars.ContextVar("HERMES_UI_SESSION_ID", default=_UNSET_FAKE)
    monkeypatch.setitem(sys.modules, "gateway", pkg)
    monkeypatch.setitem(sys.modules, "gateway.session_context", mod)
    return mod


def _seen(plugin):
    seen = []
    real = plugin._core.respond
    plugin._core.respond = lambda payload, path: (seen.append(payload.get("chat_folder")), real(payload, path))[1]
    return seen


def test_p1_webui_turn_with_a_folder_uses_that_folder(lw, hermes_cwd, webui):
    box, _ = hermes_cwd
    plugin = _plugin(lw)
    webui._SESSION_UI_SESSION_ID.set("ui-1")
    box["scoped"], box["terminal"] = str(lane_dir(lw, "Strategy")), str(lw.case)
    assert plugin._chat_folder() == box["scoped"]


def test_p1_webui_turn_without_a_folder_is_unknown_not_the_terminal_folder(lw, hermes_cwd, webui):
    box, _ = hermes_cwd
    plugin = _plugin(lw)
    seen = _seen(plugin)
    webui._SESSION_UI_SESSION_ID.set("ui-1")
    box["scoped"], box["terminal"] = "", str(lw.case)           # the process-wide folder is the case folder: full rights
    assert plugin._chat_folder() == ""
    a = plugin._guard(tool_name="mcp_arepo_file_away", args={}, task_id="t1")
    assert seen[-1] == "" and a["action"] == "block" and "can't tell which lane" in a["message"]
    a = plugin._guard(tool_name="mcp__arepo__file_away", args={}, task_id="t1")
    assert a["action"] == "block" and "can't tell which lane" in a["message"]
    assert plugin._guard(tool_name="mcp_arepo_add_note", args={}, task_id="t1") is None   # a workbench write passes
    assert plugin._guard(tool_name="read_file", args={"path": str(lw.case / "CASE.db")}, task_id="t1") is None


def test_p1_webui_turn_without_a_folder_ignores_another_chats_terminal_folder(lw, hermes_cwd, webui):
    box, _ = hermes_cwd
    plugin = _plugin(lw)
    webui._SESSION_UI_SESSION_ID.set("ui-1")
    box["scoped"], box["terminal"] = "", str(lane_dir(lw, RECORD_LANE))   # another chat's folder, under concurrency
    assert plugin._chat_folder() == ""
    assert plugin._guard(tool_name="mcp_arepo_file_away", args={}, task_id="t1")["action"] == "block"


def test_p1_no_webui_binding_falls_back_to_the_terminal_folder(lw, hermes_cwd, webui):
    box, _ = hermes_cwd
    plugin = _plugin(lw)
    seen = _seen(plugin)
    box["scoped"], box["terminal"] = "", str(lw.case)           # a scheduled job, messaging, the command line: as today
    assert plugin._chat_folder() == str(lw.case)
    assert plugin._guard(tool_name="mcp_arepo_file_away", args={}, task_id="t1") is None and seen[-1] == str(lw.case)


def test_p1_a_ui_session_id_bound_to_nothing_falls_back(lw, hermes_cwd, webui):
    box, _ = hermes_cwd
    plugin = _plugin(lw)
    box["scoped"], box["terminal"] = "", str(lw.case)
    for empty in ("", "   ", None, 0):
        webui._SESSION_UI_SESSION_ID.set(empty)
        assert plugin._chat_folder() == str(lw.case), repr(empty)


def test_p1_a_missing_gateway_module_falls_back(lw, hermes_cwd, monkeypatch):
    box, _ = hermes_cwd
    monkeypatch.setitem(sys.modules, "gateway", None)
    monkeypatch.setitem(sys.modules, "gateway.session_context", None)
    plugin = _plugin(lw)
    box["scoped"], box["terminal"] = "", str(lw.case)
    assert plugin._chat_folder() == str(lw.case)


def test_p1_a_gateway_module_without_the_variable_falls_back(lw, hermes_cwd, monkeypatch):
    box, _ = hermes_cwd
    pkg = types.ModuleType("gateway")
    pkg.__path__ = []
    monkeypatch.setitem(sys.modules, "gateway", pkg)
    monkeypatch.setitem(sys.modules, "gateway.session_context", types.ModuleType("gateway.session_context"))
    plugin = _plugin(lw)
    box["scoped"], box["terminal"] = "", str(lw.case)
    assert plugin._chat_folder() == str(lw.case)


HERMES_AGENT = Path("/home/sonic/.hermes/hermes-agent")


def test_p1_with_hermes_own_modules(lw, monkeypatch):
    """Hermes's real gateway/session_context.py and agent/runtime_cwd.py, if they can be imported here."""
    if not (HERMES_AGENT / "gateway" / "session_context.py").exists():
        pytest.skip(f"no Hermes checkout at {HERMES_AGENT}")
    for name in [m for m in sys.modules if m in ("agent", "gateway") or m.startswith(("agent.", "gateway."))]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.syspath_prepend(str(HERMES_AGENT))
    try:
        import importlib
        sc = importlib.import_module("gateway.session_context")
        rc = importlib.import_module("agent.runtime_cwd")
    except Exception as e:                       # noqa: BLE001
        pytest.skip(f"Hermes's own modules can't be imported here: {type(e).__name__}: {e}")
    plugin = _plugin(lw)
    lane = str(lane_dir(lw, "Strategy"))
    # (c) no binding: the terminal fallback
    monkeypatch.setenv("TERMINAL_CWD", str(lw.case))
    assert plugin._chat_folder() == str(lw.case)
    # (b) a WebUI turn with no folder
    t1 = sc._SESSION_UI_SESSION_ID.set("ui-real-1")
    try:
        assert plugin._chat_folder() == ""
        # (a) a WebUI turn with a folder
        t2 = rc.set_session_cwd(lane)
        try:
            assert plugin._chat_folder() == lane
        finally:
            rc.reset_session_cwd(t2)
        assert plugin._chat_folder() == ""
    finally:
        sc._SESSION_UI_SESSION_ID.reset(t1)
    assert plugin._chat_folder() == str(lw.case)


# ---------------------------------------------------------------- round 3, P6: the shared "since last time" bookmark

BOOKMARK_TOOLS = ["session_start", "progress"]
TOOL_FORMS = ["mcp__arepo__{}", "mcp_arepo_{}"]


def _is_bookmark_block(a, lane_text, tool=None):
    return (a is not None and a["action"] == "block" and lane_text in a["message"]
            and "Only Record and court moves the 'since last time' bookmark" in a["message"]
            and (tool is None or tool in a["message"]))


@pytest.mark.parametrize("form", TOOL_FORMS)
@pytest.mark.parametrize("tool", BOOKMARK_TOOLS)
def test_p6_a_non_record_lane_may_not_move_the_bookmark(lw, tool, form):
    name = form.format(tool)
    for lane in NON_RECORD_LANES:
        chat = lane_dir(lw, lane)
        for args in ({"given_to": "Andy", "mark": True}, {"given_to": "Andy", "mark": "true"},
                     {"given_to": "Andy", "mark": 1}, {"given_to": "Andy", "mark": "0"}, {"given_to": "Andy", "mark": None},
                     {"given_to": "Andy", "mark": ""}, {"given_to": "Andy", "mark": "no"}, {"given_to": "Andy", "mark": 0},
                     {"given_to": "Andy", "mark": [False]}):
            a = lw.ask(name, args, chat=chat)
            assert _is_bookmark_block(a, f"this is the {lane} lane", tool) and "mark set to false" in a["message"], (lane, args, a)
        for ok in (False, "false", "False", "FALSE"):
            assert lw.ask(name, {"given_to": "Andy", "mark": ok}, chat=chat) is None, (lane, ok)
        # the plug's default is now mark=False, so a call that leaves mark out moves nothing and passes
        assert lw.ask(name, {"given_to": "Andy"}, chat=chat) is None and lw.ask(name, {}, chat=chat) is None, lane


@pytest.mark.parametrize("form", TOOL_FORMS)
@pytest.mark.parametrize("tool", BOOKMARK_TOOLS)
def test_p6_an_unknown_chat_may_not_move_the_bookmark_either(lw, tool, form):
    name = form.format(tool)
    for chat in (None, "", "relative/folder"):
        assert lw.ask(name, {"given_to": "Andy"}, chat=chat) is None       # mark left out = the plug's default, false: moves nothing
        a = lw.ask(name, {"given_to": "Andy", "mark": True}, chat=chat)
        assert _is_bookmark_block(a, "can't tell which lane", tool) and "mark set to false" in a["message"], (chat, a)
        assert lw.ask(name, {"given_to": "Andy", "mark": False}, chat=chat) is None


@pytest.mark.parametrize("form", TOOL_FORMS)
@pytest.mark.parametrize("tool", BOOKMARK_TOOLS)
def test_p6_the_record_lane_the_case_folder_and_no_lanes_are_unchanged(lw, tool, form):
    name = form.format(tool)
    for args in ({"given_to": "Andy"}, {"given_to": "Andy", "mark": True}, {"given_to": "Andy", "mark": False}):
        assert lw.ask(name, args, chat=lane_dir(lw, RECORD_LANE)) is None
        assert lw.ask(name, args, chat=lw.case) is None
        assert lw.ask(name, args, chat=lw.tmp) is None
        assert lw.ask(name, args, chat=lane_dir(lw, "Strategy"), settings=lw.off) is None
        assert lw.ask(name, args, chat=None, settings=lw.off) is None


def test_p6_other_reads_in_a_lane_are_still_free(lw):
    for tool in ("open_statement", "check", "fronts_now", "list_proposals", "waiting_on_you"):
        assert lw.ask("mcp_arepo_" + tool, {}, chat=lane_dir(lw, "Strategy")) is None, tool


def test_p6_the_bookmark_tools_are_the_only_ones_with_a_mark(lw):
    """Every plug tool that takes a `mark` argument is in the bookmark list, so a new one can't slip past."""
    tree = ast.parse((ROOT / "arepo" / "plug.py").read_text(encoding="utf-8"))
    with_mark = sorted(n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                       and any(d for d in n.decorator_list if isinstance(d, ast.Call) and getattr(d.func, "id", "") == "tool")
                       and any(a.arg == "mark" for a in n.args.args))
    assert with_mark == sorted(core.PLUG_BOOKMARK)


def test_p6_the_command_line_progress_verb(lw):
    for lane in NON_RECORD_LANES:
        chat = lane_dir(lw, lane)
        for cmd in ("arepo progress --who Andy", "arepo progress", "arepo progress --who Andy --json",
                    "arepo --db x.db progress --who Andy", "python3 -m arepo progress --who Andy", "uv run arepo progress --who Andy",
                    "bash -c 'arepo progress --who Andy'", "arepo progress --who Andy --no-m", "arepo progress --who Andy --mark",
                    "arepo progress --who Andy --no-mark-not", "arepo progress --who Andy --clock-days 5 --memories",
                    "cd /tmp && arepo progress --who Andy; echo --no-mark", "echo --no-mark; arepo progress --who Andy",
                    "arepo progress --who Andy -- --no-mark", "nohup arepo progress --who Andy"):
            a = lw.ask(*term(cmd), chat=chat)
            assert _is_bookmark_block(a, f"this is the {lane} lane", "--no-mark"), (cmd, a)
        for cmd in ("arepo progress --who Andy --no-mark", "arepo progress --no-mark --who Andy --json",
                    "bash -c 'arepo progress --who Andy --no-mark'",
                    "uv run arepo progress --who Andy --no-mark"):
            a = lw.ask(*term(cmd), chat=chat)
            assert a is None or a["action"] != "block", (cmd, a)
    a = lw.ask(*term("arepo progress --who Andy"), chat=None)
    assert _is_bookmark_block(a, "can't tell which lane", "--no-mark")
    assert lw.ask(*term("arepo progress --who Andy --no-mark"), chat=None) is None


def test_p6_the_command_line_progress_is_unchanged_elsewhere(lw):
    for chat, settings in ((lane_dir(lw, RECORD_LANE), None), (lw.case, None), (lane_dir(lw, "Strategy"), lw.off), (None, lw.off)):
        for cmd in ("arepo progress --who Andy", "arepo progress --who Andy --no-mark"):
            a = lw.ask(*term(cmd), chat=chat, settings=settings)
            assert a is None or a["action"] != "block", (chat, cmd, a)


def test_p6_progress_is_the_only_command_line_verb_that_moves_the_bookmark():
    """The command line has one verb that moves the bookmark: progress, which has --no-mark. No other verb calls progress()."""
    src = (ROOT / "arepo" / "cli.py").read_text(encoding="utf-8")
    assert src.count("progress(con") == 1 and "mark=not a.no_mark" in src
    assert core.CLI_BOOKMARK == frozenset({"progress"})
