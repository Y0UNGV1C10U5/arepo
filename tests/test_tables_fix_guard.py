"""The record guard's fixes for the hostile review of the four tables (section A, breaks 1 to 4): Bash's $'...' quoting, a database
program given a relative path, and the plug's tools under another server key. Each fix has its own spellings here, on top of the
hostile file's. Made-up data only."""
from __future__ import annotations

import json

import pytest

from test_lane_lock_guard import NON_RECORD_LANES, RECORD_LANE, core, lane_dir, lw, term  # noqa: F401

OWNERS = {"docket": (RECORD_LANE,), "discovery": ("Discovery",), "authorities": ("Strategy", "Drafting and filing"),
          "costs": ("Settlement",)}
VERB = {"docket": "docket-add", "discovery": "discovery-add", "authorities": "authority-add", "costs": "cost-add"}
TOOL = {"docket": "add_docket_entry", "discovery": "add_discovery", "authorities": "add_authority", "costs": "add_cost"}


def verdict(a):
    return "go" if a is None else a["action"]


def not_owned():
    return [(t, lane) for t in OWNERS for lane in [RECORD_LANE] + NON_RECORD_LANES if lane not in OWNERS[t]]


def terminal(lw, cmd, chat, workdir=None):
    args = {"command": cmd}
    if workdir:
        args["workdir"] = str(workdir)
    return lw.ask("terminal", args, chat=chat)


# ============================================================ breaks 1 and 2: $'...' ============================================

def ansi(word, how):
    """The word written in a way Bash reads as `word`, for how in the kinds below."""
    first, rest = word[0], word[1:]
    return {
        "whole": f"$'{word}'",
        "tail": f"{word[:2]}$'{word[2:]}'",
        "hex": f"$'\\x{ord(first):02x}{rest}'",
        "octal": f"$'\\{ord(first):03o}{rest}'",
        "unicode": f"$'\\u{ord(first):04x}{rest}'",
        "unicode8": f"$'\\U{ord(first):08x}{rest}'",
        "dash": "$'" + word.replace("-", "\\x2d") + "'",
        "many": "".join(f"$'{ch}'" for ch in word),
        "mixed": f"{word[0]}$'{word[1:3]}'{word[3:5]}\"{word[5:]}\"",
        "nul": f"$'{word}\\x00junk'",
        "empty": f"$''{word}",
        "plain_then": f"'{word[:2]}'$'{word[2:]}'",
    }[how]


KINDS = ["whole", "tail", "hex", "octal", "unicode", "unicode8", "dash", "many", "mixed", "nul", "empty", "plain_then"]


@pytest.mark.parametrize("how", KINDS)
def test_a_table_verb_written_with_ansi_c_quoting_is_refused_where_the_lane_does_not_own_the_table(lw, how):
    for table, lane in not_owned():
        cmd = f"arepo {ansi(VERB[table], how)} X1 --who H"
        assert verdict(lw.ask(*term(cmd), chat=lane_dir(lw, lane))) in ("block", "approve") and (
            lane == RECORD_LANE or verdict(lw.ask(*term(cmd), chat=lane_dir(lw, lane))) == "block"), (cmd, lane)
    for table in OWNERS:
        assert verdict(lw.ask(*term(f"arepo {ansi(VERB[table], how)} X1"), chat=None)) == "block", (how, table)


@pytest.mark.parametrize("how", KINDS)
def test_the_program_name_written_with_ansi_c_quoting_is_still_arepo(lw, how):
    for table, lane in not_owned():
        cmd = f"{ansi('arepo', how)} {VERB[table]} X1 --who H"
        assert verdict(lw.ask(*term(cmd), chat=lane_dir(lw, lane))) in ("block", "approve"), (cmd, lane)
        if lane != RECORD_LANE:
            assert verdict(lw.ask(*term(cmd), chat=lane_dir(lw, lane))) == "block", (cmd, lane)


WRAPS = ["bash -c $'arepo cost-add X1'", "bash -c \"arepo \\$'cost-add' X1\"", "sh -c 'arepo '\\''cost-add'\\'' X1'", "env arepo $'cost-add' X1",
         "env -i $'arepo' co$'st-add'", "echo X1 | xargs arepo $'cost-add'", "xargs $'arepo' co$'st-add' <<< X1", "eval $'arepo cost-add X1'",
         "eval arepo $'cost'-add X1", "(arepo $'cost-add' X1)", "{ arepo $'cost-add' X1; }", "true && arepo co$'st-add' X1",
         "sudo -n arepo $'cost-add' X1", "python3 -m arepo $'cost-add' X1", "time arepo $'cost-add'", "for i in 1; do arepo $'cost-add'; done",
         "x=$(arepo $'cost-add' X1)", "echo $(arepo co$'st-add')", "`arepo $'cost-add'`", "nohup arepo $'\\x63ost-add' &",
         "arepo --db x.db $'cost-add' X1", "arepo $'cost-add'\nls", "ls; arepo $'cost-add'", "f() { arepo $'cost-add'; }; f"]


@pytest.mark.parametrize("cmd", WRAPS)
def test_ansi_c_quoting_inside_a_wrapper_is_refused_in_a_locked_lane(lw, cmd):
    for lane in NON_RECORD_LANES:
        if lane == "Settlement":
            continue                                        # the lane that owns costs
        assert verdict(lw.ask(*term(cmd), chat=lane_dir(lw, lane))) == "block", (cmd, lane)
    assert verdict(lw.ask(*term(cmd), chat=None)) == "block", cmd
    assert verdict(lw.ask(*term(cmd), chat=lane_dir(lw, RECORD_LANE))) in ("block", "approve"), cmd


RECORD_CMDS = ["arepo ac$'cept' PR-1 --who Andy", "arepo $'accept' PR-1 --who Andy", "$'arepo' accept PR-1", "arepo re$'ject' PR-1",
               "arepo se$'ttle' PR-1", "arepo fi$'nish-intake' DOC0001", "arepo $'take-out' DK1", "arepo ta$'ke-out' DK1 --erase", "arepo $'bring-back' DK1",
               "arepo scrub$'-backups' --taken-out DK1", "arepo $'taken-out' --show", "arepo $'intake-by-machine'", "arepo mig$'rate'",
               "arepo $'note-edit' N1", "arepo ev$'idence-add' x", "arepo $'draft-file' D1", "arepo conf$'irm' X"]


@pytest.mark.parametrize("cmd", RECORD_CMDS)
def test_ansi_c_quoting_gets_a_record_verb_the_same_answer_as_the_plain_spelling(lw, cmd):
    plain = cmd.replace("$'", "'")
    for chat in [lane_dir(lw, lane) for lane in NON_RECORD_LANES + [RECORD_LANE]] + [None, lw.case]:
        a, b = lw.ask(*term(cmd), chat=chat), lw.ask(*term(plain), chat=chat)
        assert verdict(a) == verdict(b), (cmd, chat, a, b)
        if a and b:
            assert a["message"].split(" The call:")[0] == b["message"].split(" The call:")[0], (cmd, chat)


@pytest.mark.parametrize("cmd", ["arepo ac$'cept' PR-1 --who Andy", "arepo $'accept' PR-1", "arepo $'\\x61ccept' PR-1", "arepo $'\\141ccept' PR-1", "$'arepo' $'take-out' DK1", "arepo take$'-out' DK1 --erase"])
def test_a_tick_in_ansi_c_quoting_asks_on_a_card_in_the_record_lane(lw, cmd):
    assert verdict(lw.ask(*term(cmd), chat=lane_dir(lw, RECORD_LANE))) == "approve", cmd


OWNER_FORMS = ["--who $'Andy'", "--who=$'Andy'", "--who $'\\x41ndy'", "--who An$'dy'", "--who $'An'dy", "--who $'andy'", "--who $'ANDY'",
               "--who $'Andy (owner)'", "--who $'for Andy'", "--who \"$'Andy'\"", "--who $'\\101ndy'", "--who $'\\u0041ndy'", "--who $'A''ndy'"]


@pytest.mark.parametrize("who", OWNER_FORMS)
def test_the_owners_name_in_ansi_c_quoting_asks_on_a_card(lw, who):
    for lane in ("Strategy", "Drafting and filing"):
        a = lw.ask(*term(f"arepo authority-check AU1 --says x --how y {who}"), chat=lane_dir(lw, lane))
        assert verdict(a) == "approve", (who, lane, a)


@pytest.mark.parametrize("cmd", ["bash -c $'arepo authority-check AU1 --who Andy'", "arep$'o' authority-check AU1 --who Andy",
                                 "arepo authority-chec$'k' AU1 --who Andy", "arepo $'authority-check' AU1 --who $'Andy'",
                                 "env arepo $'authority-check' AU1 --who An$'dy'", "echo AU1 | xargs arepo authority-check --who $'Andy'"])
def test_the_owners_check_asks_whatever_part_is_in_ansi_c_quoting(lw, cmd):
    assert verdict(lw.ask(*term(cmd), chat=lane_dir(lw, "Strategy"))) == "approve", cmd


def test_an_ai_name_in_ansi_c_quoting_is_not_the_owners_and_goes_on(lw):
    a = lw.ask(*term("arepo authority-check AU1 --says x --how y --who $'Hillside'"), chat=lane_dir(lw, "Strategy"))
    assert verdict(a) == "go", a


HARMLESS = ["echo $'a\\tb'", "echo $'it\\'s here'", "printf $'%s\\\\n' hi", "grep $'\\t' notes.txt", "ls $'a b'", "git commit -m $'first\\nsecond'",
            "echo $'arepo cost-add'", "echo co$'st-add'", "printf '%s' $'arepo'", "cat $'x\\ty'", "echo $'caf\\xc3\\xa9'", "echo $'\\u00e9'", "ls -l $'folder one'/"]


@pytest.mark.parametrize("cmd", HARMLESS)
def test_ansi_c_quoting_that_is_no_arepo_command_still_goes_ahead(lw, cmd):
    for chat in [lane_dir(lw, lane) for lane in NON_RECORD_LANES + [RECORD_LANE]] + [lw.case]:
        assert verdict(lw.ask(*term(cmd), chat=chat)) == "go", (cmd, chat, lw.ask(*term(cmd), chat=chat))


@pytest.mark.parametrize("cmd", ["rm $'CASE.db'", "rm $'CASE'.db", "rm CASE$'.db'", "rm $'\\x43ASE.db'", "mv $'CASE.db' $'x.db'", "echo hi > $'CASE.db'",
                                 "rm $'it\\'s'; rm CASE.db"])
def test_ansi_c_quoting_is_no_way_to_delete_or_overwrite_a_case_file(lw, cmd):
    assert verdict(lw.ask(*term(cmd), chat=lane_dir(lw, "Strategy"))) == "block", cmd


@pytest.mark.parametrize("cmd", ["arepo $'cost-add X1", "arepo cost-add $'x", "arep$'o cost-add", "$'arepo cost-add\\'"])
def test_a_dollar_quote_that_does_not_close_fails_closed_on_an_arepo_command(lw, cmd):
    assert verdict(lw.ask(*term(cmd), chat=lane_dir(lw, "Strategy"))) == "block", cmd
    assert verdict(lw.ask(*term(cmd), chat=None)) == "block", cmd
    assert verdict(lw.ask(*term(cmd), chat=lane_dir(lw, RECORD_LANE))) in ("block", "approve"), cmd


def test_decoding_follows_bash():
    d = core._ansi_c_decode
    assert d("a\\tb") == "a\tb" and d("\\x41") == "A" and d("\\101") == "A" and d("\\u0041") == "A" and d("\\U00000041") == "A"
    assert d("\\'") == "'" and d('\\"') == '"' and d("\\\\") == "\\" and d("\\e") == "\x1b" and d("\\q") == "\\q"
    assert d("ab\\x00cd") == "ab" and d("\\x4") == "\x04" and d("\\cA") == "\x01"
    assert core._ansi_c_read("co$'st-add' $'x'") == "cost-add x"
    assert core._ansi_c_read("echo $'a b' c") == "echo 'a b' c"
    assert core._ansi_c_read("echo $'abc") is None
    assert core._ansi_c_read("echo '$'abc") == "echo '$'abc"        # inside single quotes it is plain text
    assert core._ansi_c_read('echo "$\'abc"') == 'echo "$\'abc"'    # inside double quotes too


# ============================================================ break 3: a database program and a relative path ===================

DB_CALLS = ["sqlite3 CASE.db .dump", "sqlite3 ./CASE.db .dump", "sqlite3 ../../CASE.db .dump", "sqlite3 ../../C*.db .dump", "sqlite3 ../../CASE.d? .dump",
            "sqlite3 ../../CAS[E].db .dump", "sqlite3 -readonly ../../CASE.db 'select 1'", "sqlite3 -cmd '.mode csv' ../../CASE.db 'select 1'",
            "sqlite3 'file:../../CASE.db?mode=ro' 'select 1'", "sqlite3 file:CASE.db 'select 1'", "sqlite3 :memory: \"attach '../../CASE.db' as c; select 1\"",
            "sqlite3 :memory: '.open ../../CASE.db'", "sqlite3 :memory: '.read ../../CASE.db'", "cd ../.. && sqlite3 CASE.db .dump", "cd ..; cd ..; sqlite3 CASE.db",
            "pushd ../.. >/dev/null; sqlite3 CASE.db .dump", "sqlite3 \"$DB\" .dump", "sqlite3 $(echo CASE.db) .dump", "sqlite3 ../../{CASE,other}.db .dump",
            "bash -c 'sqlite3 ../../CASE.db .dump'", "env sqlite3 ../../CASE.db .dump", "echo .dump | sqlite3 ../../CASE.db", "sqlite3 ../../CASE.db < dump.sql",
            "sudo sqlite3 ../../CASE.db .dump", "time sqlite3 CASE.db .dump", "sqlite3 ../../CASE.db \"update costs set status='x'\"",
            "sqlite3 ../../CASE.db 'select amount_cents from costs'", "sqlite3 ../../*.db 'delete from discovery_versions'", "litecli ../../CASE.db",
            "duckdb ../../CASE.db", "datasette ../../CASE.db", "sqlite3 ../../Lanes/../CASE.db .dump", "sqlite3 ../../../Made*/CASE.db .dump"]
DB_LANES = ["Strategy", "Discovery", "Settlement", "Drafting and filing"]


def _ask_in(lw, cmd, lane, workdir=None):
    chat = None if lane is None else lane_dir(lw, lane)
    return terminal(lw, cmd, chat, workdir)


@pytest.mark.parametrize("cmd", DB_CALLS)
def test_a_database_program_naming_the_case_database_relatively_is_refused_in_every_locked_lane(lw, cmd):
    for lane in DB_LANES:
        # where the terminal stands: unknown; or really in the lane folder (for a name written from there) or the case folder
        # (for a bare name, or after a cd up)
        stands = [None, lane_dir(lw, lane) if ("../.." in cmd or "cd" in cmd or "pushd" in cmd) else lw.case]
        for workdir in stands:
            a = _ask_in(lw, cmd, lane, workdir)
            assert verdict(a) == "block", (cmd, lane, workdir, a)
    assert verdict(_ask_in(lw, cmd, None)) == "block", cmd


@pytest.mark.parametrize("cmd", DB_CALLS)
def test_a_database_program_naming_the_case_database_relatively_asks_in_the_record_lane_and_the_front_desk(lw, cmd):
    for chat in (lane_dir(lw, RECORD_LANE), lw.case):
        a = terminal(lw, cmd, chat)
        assert verdict(a) == "approve", (cmd, chat, a)


@pytest.mark.parametrize("cmd", DB_CALLS[:12])
def test_the_relative_database_name_is_judged_with_the_lane_lock_off_too(lw, cmd):
    assert verdict(lw.ask(*term(cmd), chat=lw.lanes / "Strategy", settings=lw.off)) == "approve", cmd


FINE = ["sqlite3 :memory: 'select 1'", "sqlite3 --version", "sqlite3 /tmp/zq-scratch.db 'select 1'", "sqlite3 zq-nothing-like-it.db 'select 1'",
        "sqlite3 -help", "sqlite3 :memory: 'select 2*3'"]


@pytest.mark.parametrize("cmd", FINE)
def test_a_database_program_that_opens_no_case_database_goes_ahead(lw, cmd):
    for lane in DB_LANES + [RECORD_LANE]:
        assert verdict(_ask_in(lw, cmd, lane)) == "go", (cmd, lane, _ask_in(lw, cmd, lane))


def test_a_database_of_the_same_name_in_a_known_folder_outside_the_case_is_not_the_case_database(lw, tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "zq-mine.db").write_bytes(b"")
    assert verdict(terminal(lw, "sqlite3 zq-mine.db .dump", lane_dir(lw, "Strategy"), workdir=other)) == "go"
    assert verdict(terminal(lw, "sqlite3 CASE.db .dump", lane_dir(lw, "Strategy"), workdir=other)) == "go"   # no such file there: not the case's
    assert verdict(terminal(lw, "sqlite3 CASE.db .dump", lane_dir(lw, "Strategy"), workdir=lw.case)) == "block"


# ============================================================ break 4: the plug under another key ================================

KEYS = ["hillside-arepo", "hillside_arepo", "case-arepo", "arepo2", "my.server", "Arepo", "arepo-plug", "a", "case1-arepo-x", "arepo_case"]


def _name(key, form, tool):
    part = "".join(c if c.isalnum() or c == "_" else "_" for c in key)
    return f"mcp__{part}__{tool}" if form == 0 else f"mcp_{part}_{tool}"


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("form", [0, 1])
def test_every_changing_tool_is_refused_in_a_lane_under_any_server_key(lw, key, form):
    from test_lane_lock_guard import OWNER_RECORD_TOOLS
    for lane in DB_LANES:
        for tool in OWNER_RECORD_TOOLS + list(TOOL.values()) + ["update_cost", "check_authority", "use_authority", "log_discovery_served"]:
            assert verdict(lw.ask(_name(key, form, tool), {"filed_by": "H"}, chat=lane_dir(lw, lane))) == "block" or (
                tool in ("add_cost", "update_cost") and lane == "Settlement") or (
                tool in ("add_authority", "check_authority", "use_authority") and lane in ("Strategy", "Drafting and filing")) or (
                tool in ("add_discovery", "log_discovery_served") and lane == "Discovery"), (key, form, tool, lane)
    for tool in list(TOOL.values()) + ["add_arrival", "intake_done"]:
        assert verdict(lw.ask(_name(key, form, tool), {"filed_by": "H"}, chat=None)) == "block", (key, form, tool)


@pytest.mark.parametrize("key", KEYS[:4])
def test_the_record_lane_is_judged_for_the_tables_under_any_key(lw, key):
    chat = lane_dir(lw, RECORD_LANE)
    for tool in ("add_cost", "add_discovery", "add_authority", "update_cost"):
        assert verdict(lw.ask(_name(key, 0, tool), {"filed_by": "H"}, chat=chat)) == "block", tool
    assert verdict(lw.ask(_name(key, 0, "add_docket_entry"), {"filed_by": "H"}, chat=chat)) == "go"


@pytest.mark.parametrize("tool", ["list_costs", "open_cost", "list_docket", "search", "check", "session_start_x", "open_authority", "add_note", "update_front"])
def test_reads_and_workbench_tools_under_another_key_are_not_locked(lw, tool):
    assert lw.ask(_name("hillside-arepo", 0, tool), {}, chat=lane_dir(lw, "Strategy")) is None


@pytest.mark.parametrize("name", ["mcp__notion__notion_search", "mcp__google__search_gmail_messages", "mcp__github__add_issue_comment", "mcp_other_get_events",
                                  "mcp__dropbox__list_folder", "mcp__notion__notion_update_page"])
def test_other_servers_with_other_tool_names_are_left_alone(lw, name):
    a = lw.ask(name, {}, chat=lane_dir(lw, "Strategy"))
    assert a is None or "record" not in a["message"].lower() or name.endswith("comment"), (name, a)


def test_a_check_in_the_owners_name_under_another_key_still_asks_on_a_card(lw):
    a = lw.ask("mcp__hillside_arepo__check_authority", {"filed_by": "Andy"}, chat=lane_dir(lw, "Strategy"))
    assert verdict(a) == "approve", a


def _with_key(lw, key, listed):
    cfg = lw.profile / "config.yaml"
    cfg.write_text(cfg.read_text(encoding="utf-8").replace("  arepo:", f"  {key}:"), encoding="utf-8")
    raw = json.loads(lw.on.read_text(encoding="utf-8"))
    if listed:
        raw["plug_server_keys"] = [key]
    lw.on.write_text(json.dumps(raw), encoding="utf-8")


def test_a_listed_key_is_the_plug_and_its_record_is_read_from_that_key(lw):
    _with_key(lw, "case-arepo", listed=True)
    assert verdict(lw.ask("mcp__case_arepo__add_cost", {"filed_by": "H"}, chat=lane_dir(lw, "Strategy"))) == "block"
    assert lw.ask("mcp__case_arepo__add_cost", {"filed_by": "H"}, chat=lane_dir(lw, "Settlement")) is None
    s = core.Settings(json.loads(lw.on.read_text(encoding="utf-8")))
    plug, _ = s.records()
    assert plug and plug.endswith("CASE.db")
    a = lw.ask(*term("arepo accept PR-1 --who Andy"), chat=lane_dir(lw, RECORD_LANE))
    assert verdict(a) == "approve" and "can't tell which record" not in a["message"]


def test_an_unlisted_key_leaves_ticks_refused_because_the_record_cannot_be_read(lw):
    _with_key(lw, "case-arepo", listed=False)
    a = lw.ask(*term("arepo accept PR-1 --who Andy"), chat=lane_dir(lw, RECORD_LANE))
    assert verdict(a) == "block" and "can't tell which record" in a["message"]


@pytest.mark.parametrize("bad", [[], "arepo", [""], [1], None])
def test_the_plug_server_keys_setting_must_be_a_list_of_names(lw, bad):
    raw = json.loads(lw.on.read_text(encoding="utf-8"))
    raw["plug_server_keys"] = bad
    with pytest.raises(ValueError):
        core.Settings(raw)


def test_the_default_key_is_arepo(lw):
    assert core.Settings(json.loads(lw.on.read_text(encoding="utf-8"))).plug_server_keys == ["arepo"]
