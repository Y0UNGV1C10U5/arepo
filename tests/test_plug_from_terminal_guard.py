"""A chat's terminal can start Arepo's tool server (`arepo plug`) and pipe tool calls into it, which goes round the guard's
lane lock: the guard sees only the shell command. So in a terminal command `arepo plug` is classed WITH THE RECORD VERBS
(refused in a lane that doesn't change the record and for an unknown chat; asked on a card elsewhere), and Arepo's own
Python run directly is refused in a lane that doesn't change the record. Hermes itself starts the plug as an MCP server
from its config, not through the terminal hook. Made-up folders and names only."""
import json

import pytest

from test_lane_lock_guard import (NON_RECORD_LANES, RECORD_LANE, action, core, is_lane_block, lane_dir, lw, term)  # noqa: F401

RPC = ("printf '%s\\n' '{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\"}' "
       "'{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/call\",\"params\":{\"name\":\"intake_done\"}}'")


def plug_commands(db):
    """Every way of starting the plug from a terminal that the shell would run."""
    return {
        "bare": f"arepo plug --db '{db}'",
        "db first": f"arepo --db '{db}' plug",
        "db equals": f"arepo --db='{db}' plug",
        "no db": "arepo plug",
        "http": "arepo plug --transport streamable-http --port 8999",
        "pipe": f"{RPC} | arepo plug --db '{db}'",
        "python -m": f"python -m arepo plug --db '{db}'",
        "python3 -m": f"python3 -m arepo plug --db '{db}'",
        "python -marepo": f"python3 -marepo plug --db '{db}'",
        "python3.14 path": f"/usr/bin/python3.14 -m arepo plug --db '{db}'",
        "python -m flags first": f"python3 -u -B -m arepo plug --db '{db}'",
        "uv run": f"{RPC} | uv run arepo plug --db '{db}'",
        "uv run --with": f"uv run --with mcp arepo plug --db '{db}'",
        "uv run python -m": f"uv run python -m arepo plug --db '{db}'",
        "path to the script": f"/home/someone/venv/bin/arepo plug --db '{db}'",
        "relative path": f"./venv/bin/arepo plug --db '{db}'",
        "bash -c": f"bash -c \"{RPC} | arepo plug --db '{db}'\"",
        "sh -c": f"sh -c \"arepo plug --db '{db}'\"",
        "bash -lc": f"bash -lc \"arepo plug --db '{db}'\"",
        "sh -c nested": f"sh -c \"bash -c \\\"arepo plug --db '{db}'\\\"\"",
        "env prefix": f"env FOO=1 arepo plug --db '{db}'",
        "assignment prefix": f"FOO=1 arepo plug --db '{db}'",
        "nohup": f"nohup arepo plug --db '{db}'",
        "timeout": f"timeout 20 arepo plug --db '{db}'",
        "sudo": f"sudo -n arepo plug --db '{db}'",
        "heredoc": f"arepo plug --db '{db}' <<'EOF'\n{{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\"}}\nEOF",
        "heredoc into shell": f"bash <<'EOF'\narepo plug --db '{db}'\nEOF",
        "here-string": f"arepo plug --db '{db}' <<< '{{\"jsonrpc\":\"2.0\"}}'",
        "from a file": f"arepo plug --db '{db}' < msgs.jsonl",
        "&&": f"true && arepo plug --db '{db}'",
        "||": f"false || arepo plug --db '{db}'",
        ";": f"echo hi; arepo plug --db '{db}'",
        "after cd": f"cd /tmp && arepo plug --db '{db}'",
        "subshell": f"( arepo plug --db '{db}' )",
        "braces": f"{{ arepo plug --db '{db}'; }}",
        "if": f"if true; then arepo plug --db '{db}'; fi",
        "eval": f"eval \"arepo plug --db '{db}'\"",
        "xargs": f"echo plug | xargs arepo --db '{db}'",
        "find -exec": "find . -name x -exec arepo plug {} \\;",
        "background": f"arepo plug --db '{db}' &",
        "mid-chain": f"echo a | tee /dev/null | arepo plug --db '{db}' | cat",
        "python runs it": f"python3 -c \"import subprocess; subprocess.run(['arepo', 'plug', '--db', '{db}'])\"".replace(str(db), "CASE.db"),
    }


def ids():
    return sorted(plug_commands("/x/CASE.db"))


@pytest.mark.parametrize("lane", NON_RECORD_LANES)
@pytest.mark.parametrize("how", ids())
def test_starting_the_plug_from_a_terminal_is_refused_in_every_other_lane(lw, lane, how):
    cmd = plug_commands(lw.case / "CASE.db")[how]
    assert is_lane_block(lw.ask(*term(cmd), chat=lane_dir(lw, lane)), lane), how


@pytest.mark.parametrize("how", ids())
def test_starting_the_plug_from_a_terminal_is_refused_for_an_unknown_chat_when_lanes_are_set(lw, how):
    a = lw.ask(*term(plug_commands(lw.case / "CASE.db")[how]), chat=None)
    assert a is not None and a["action"] == "block" and "doesn't change the record" in a["message"], how


@pytest.mark.parametrize("how", ids())
def test_starting_the_plug_from_a_terminal_asks_in_the_record_lane_and_the_front_desk(lw, how):
    cmd = plug_commands(lw.case / "CASE.db")[how]
    for chat in (lane_dir(lw, RECORD_LANE), lw.case, lw.case / "Outputs"):
        a = lw.ask(*term(cmd), chat=chat)
        assert a is not None and a["action"] == "approve", (how, chat, a)
        assert "arepo plug" in a["message"] or "may change the case record" in a["message"] or "can't read through" in a["message"]
    # and it asks the same with no lanes block at all
    assert lw.ask(*term(cmd), chat=None, settings=lw.off)["action"] == "approve", how


def test_the_card_says_what_starting_the_plug_does(lw):
    a = lw.ask(*term(f"arepo plug --db '{lw.case}/CASE.db'"), chat=lw.case)
    assert a["action"] == "approve"
    assert "case record" in a["message"] and "plug" in a["message"] and "terminal" in a["message"]


def test_with_approvals_off_starting_the_plug_is_refused_where_a_card_would_be_asked(lw):
    off = lw.write("approvals-off.json", off=True)
    cfg = lw.profile / "config.yaml"
    cfg.write_text(cfg.read_text().replace("mode: smart", "mode: off"), encoding="utf-8")
    a = lw.ask(*term(f"arepo plug --db '{lw.case}/CASE.db'"), chat=lw.case, settings=off)
    assert a["action"] == "block" and "nothing that changes the record goes through" in a["message"]


def test_plug_is_classed_with_the_record_verbs_and_is_the_only_change(lw):
    assert "plug" in core.CLI_RECORD and "plug" not in core.CLI_READS and "plug" in core.TICKS
    assert "plug" not in core.CLI_WORKBENCH


def test_other_verbs_that_only_mention_plug_are_not_caught(lw):
    chat = lane_dir(lw, "Strategy")
    for cmd in ("echo plug", "grep -n plug notes.txt", "arepo search plug", "arepo items --status plug", "ls plugs",
                "arepo check --db x.db", "man arepo plugin"):
        assert action(lw.ask(*term(cmd), chat=chat)) == "go", cmd


def test_a_script_file_that_starts_the_plug_is_refused_in_a_lane_when_written_and_when_run(lw):
    chat = lane_dir(lw, "Strategy")
    path = str(lw.tmp / "go.sh")
    body = f"#!/bin/bash\n{RPC} | arepo plug --db '{lw.case}/CASE.db'\n"
    assert is_lane_block(lw.ask("write_file", {"path": path, "content": body}, chat=chat), "Strategy")
    assert is_lane_block(lw.ask(*term(f"bash {path}"), chat=chat), "Strategy")      # written some other way: unread
    assert is_lane_block(lw.ask(*term(f"cat > {path} <<'EOF'\n{body}EOF\nbash {path}"), chat=chat), "Strategy")
    pyb = f"import subprocess\nsubprocess.run(['arepo', 'plug', '--db', '{lw.case}/CASE.db'], input=b'')\n"
    assert is_lane_block(lw.ask("write_file", {"path": str(lw.tmp / "go.py"), "content": pyb}, chat=chat), "Strategy")


def test_a_script_file_that_starts_the_plug_asks_in_the_record_lane(lw):
    chat = lane_dir(lw, RECORD_LANE)
    body = f"#!/bin/bash\n{RPC} | arepo plug --db '{lw.case}/CASE.db'\n"
    a = lw.ask("write_file", {"path": str(lw.tmp / "go.sh"), "content": body}, chat=chat)
    assert a is not None and a["action"] == "approve"


def test_process_manage_with_the_plug_is_judged_the_same(lw):
    cmd = f"arepo plug --db '{lw.case}/CASE.db'"
    assert is_lane_block(lw.ask("process_manage", {"data": cmd}, chat=lane_dir(lw, "Settlement")), "Settlement")


# ---- Hermes starts the plug itself, as an MCP server from its config: not through the terminal hook, so not affected.

def test_hermes_own_plug_tools_are_judged_as_before_and_the_server_start_is_not_a_terminal_call(lw):
    for lane in NON_RECORD_LANES:
        assert lw.ask("mcp__arepo__case_info", {}, chat=lane_dir(lw, lane)) is None       # a plug read still passes
        assert is_lane_block(lw.ask("mcp__arepo__intake_done", {"doc_id": "DOC1"}, chat=lane_dir(lw, lane)), lane)
    assert lw.ask("mcp__arepo__intake_done", {"doc_id": "DOC1"}, chat=lane_dir(lw, RECORD_LANE)) is None
    # The guard reads the profile's own mcp_servers.arepo.args (which begin with plug) to learn which record is the plug's;
    # that is configuration, never a command it judges.
    plug, _box = core.Settings(json.loads(lw.on.read_text(encoding="utf-8"))).records()
    assert plug == str(lw.case / "CASE.db")


# ---- the reviewer's "to check": Arepo's own Python run directly

PY_DIRECT = {
    "-c import": "python3 -c 'import arepo.record'",
    "-c import after code": "python3 -c 'x = 1; import arepo.record'",
    "-c from import": "python3 -c 'from arepo import record'",
    "-c from import later": "python3 -c \"print(1); from arepo.plug import serve; serve('x.db')\"",
    "-c __import__": "python3 -c \"__import__('arepo.record')\"",
    "-c importlib": "python3 -c \"import importlib; importlib.import_module('arepo.record')\"",
    "-c path first": "python3 -c \"import sys; sys.path.insert(0, 'src'); import arepo\"",
    "python -c": "python -c 'import arepo'",
    "uv run python -c": "uv run python -c 'import arepo.record'",
    "env PYTHONPATH": "env PYTHONPATH=src python3 -c 'import arepo.record'",
    "heredoc": "python3 - <<'EOF'\nimport arepo\nEOF",
    "heredoc after code": "python3 - <<'EOF'\nx = 1\nfrom arepo import record\nEOF",
    "bash -c": "bash -c \"python3 -c 'import arepo.record'\"",
    "-m arepo.plug": "python3 -m arepo.plug",
    "-m arepo.record": "python3 -m arepo.record",
    "-m arepo.erase": "python3 -m arepo.erase",
    "-m runpy": "python3 -m runpy arepo.plug",
    "pipe into python": "echo 'import arepo.record' | python3",
}


@pytest.mark.parametrize("lane", NON_RECORD_LANES)
@pytest.mark.parametrize("how", sorted(PY_DIRECT))
def test_arepos_own_python_is_refused_in_every_other_lane(lw, lane, how):
    assert is_lane_block(lw.ask(*term(PY_DIRECT[how]), chat=lane_dir(lw, lane)), lane), how


@pytest.mark.parametrize("how", sorted(PY_DIRECT))
def test_arepos_own_python_is_refused_for_an_unknown_chat_when_lanes_are_set(lw, how):
    a = lw.ask(*term(PY_DIRECT[how]), chat=None)
    assert a is not None and a["action"] == "block", how


@pytest.mark.parametrize("how", sorted(PY_DIRECT))
def test_arepos_own_python_asks_on_a_card_in_the_record_lane_and_the_front_desk(lw, how):
    for chat in (lane_dir(lw, RECORD_LANE), lw.case):
        a = lw.ask(*term(PY_DIRECT[how]), chat=chat)
        assert a is not None and a["action"] == "approve", (how, chat, a)
        assert "Arepo's own code" in a["message"], how


@pytest.mark.parametrize("lane", NON_RECORD_LANES)
def test_arepos_own_python_in_a_script_or_execute_code_is_refused_in_every_other_lane(lw, lane):
    chat = lane_dir(lw, lane)
    code = "import arepo.record\nprint(1)\n"
    assert is_lane_block(lw.ask("execute_code", {"code": code}, chat=chat), lane)
    assert is_lane_block(lw.ask("execute_code", {"code": "x = 1\nfrom arepo import record\n"}, chat=chat), lane)
    assert is_lane_block(lw.ask("write_file", {"path": str(lw.tmp / "s.py"), "content": code}, chat=chat), lane)
    assert is_lane_block(lw.ask(*term(f"python3 {lw.tmp}/unread.py"), chat=chat), lane)       # a script it never read


def test_arepos_own_python_asks_in_the_record_lane_from_execute_code_and_a_script(lw):
    chat = lane_dir(lw, RECORD_LANE)
    for call in (("execute_code", {"code": "import arepo.record\n"}),
                 ("write_file", {"path": str(lw.tmp / "s.py"), "content": "from arepo import record\n"})):
        a = lw.ask(*call, chat=chat)
        assert a is not None and a["action"] == "approve" and "Arepo's own code" in a["message"], call


def test_python_that_does_not_touch_arepo_is_untouched_in_a_lane(lw):
    chat = lane_dir(lw, "Strategy")
    for cmd in ("python3 -c 'print(1)'", "python3 -c 'import json, os'", "python3 -m json.tool x.json", "python3 -m pytest -q",
                "python3 -m arepolike", "python3 -c 'import arepolike'"):
        assert action(lw.ask(*term(cmd), chat=chat)) == "go", cmd
