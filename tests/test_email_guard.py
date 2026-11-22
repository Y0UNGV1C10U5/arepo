"""R119 part 6, the guard for the email-header feature (DESIGN sections 5 and 13, row P6).

Four command names and two tool names, judged by their TEXT (the commands and tools need not exist in Arepo yet):

  email-headers-backfill   a record change AND a tick-class command: refused outright in every lane that may not change the record
                           (Strategy, Discovery, Drafting and filing, Settlement, and a chat whose folder is unknown), and asked on a
                           card, every use, in the Record and court lane and at the front desk (the case folder itself). Never silent.
  email-headers-preview, email-headers, email-thread   reads: they go wherever `arepo items` goes.
  email_headers, email_thread (plug tools)   reads, in every lane, under both of Hermes's tool-name forms and any server key.
  no plug tool writes headers: a made-up write name under a LISTED plug key (default `arepo`) is never waved through as a read. Under a key
  the settings do not list the guard guesses nothing from a tool's name: such a tool is judged exactly as before this feature (R119 part 8).

Made-up folders and names only. Nothing here opens a real record.
"""
import json
import re
import shlex
from pathlib import Path

import pytest

from test_lane_lock_guard import (NON_RECORD_LANES, RECORD_LANE, action, core, is_lane_block, lane_dir, lw, term, wrappers)  # noqa: F401
from test_guard_wrappers import FORMS

BACKFILL = "email-headers-backfill"
READ_VERBS = ["email-headers-preview", "email-headers", "email-thread"]
READ_TOOLS = ["email_headers", "email_thread"]
ARGS = "--who Hillside --limit 5"


def places(lw):
    """Every place a chat can be: each lane, the case folder itself (the front desk) and a chat whose folder is unknown (None)."""
    out = {RECORD_LANE: lane_dir(lw, RECORD_LANE)}
    out.update({n: lane_dir(lw, n) for n in NON_RECORD_LANES})
    out["front desk"] = lw.case
    out["unknown"] = None
    return out


ASKS_IN = (RECORD_LANE, "front desk")                        # where the backfill goes to a card
REFUSED_IN = tuple(NON_RECORD_LANES) + ("unknown",)          # where it is refused outright


def judge(lw, tool, args, chat, bypass=None):
    payload = {"hook_event_name": "pre_tool_call", "tool_name": tool, "tool_input": args, "session_id": "s1", "cwd": str(lw.home)}
    if chat is not None:
        payload["chat_folder"] = str(chat)
    if bypass is not None:
        payload["approvals_bypassed"] = bypass
    return core.respond(payload, lw.on)


def is_unknown_block(a):
    return a is not None and a["action"] == "block" and "can't tell which lane" in a["message"] and core.Lane("lane").record_lane in a["message"]


def settled(lw, place, a, why):
    """The one answer the backfill must get in this place: a lane block, an unknown-chat block, or a card."""
    if place in ASKS_IN:
        assert a is not None and a["action"] == "approve", (place, why, a)
    elif place == "unknown":
        assert is_unknown_block(a), (place, why, a)
    else:
        assert is_lane_block(a, place), (place, why, a)


# ---------------------------------------------------------------- the classes

def test_the_backfill_is_a_record_verb_and_a_tick_and_nothing_else():
    assert BACKFILL in core.CLI_RECORD and BACKFILL in core.TICKS
    assert BACKFILL not in core.CLI_READS | core.CLI_WORKBENCH | core.AREPO_READS
    assert BACKFILL not in set().union(*core.CLI_TABLES.values())


def test_the_three_read_verbs_are_reads_and_not_ticks_or_record():
    for v in READ_VERBS:
        assert v in core.AREPO_READS and v in core.CLI_READS, v
        assert v not in core.TICKS | core.CLI_RECORD | core.CLI_WORKBENCH, v
        assert v not in set().union(*core.CLI_TABLES.values()), v


def test_the_two_read_tools_are_reads_and_no_plug_tool_writes_headers():
    for t in READ_TOOLS:
        assert t in core.PLUG_READS, t
        assert t not in core.PLUG_RECORD | core.PLUG_PROPOSE | core.PLUG_WORKBENCH | core.PLUG_BOOKMARK | set(core.TABLE_OF_TOOL), t
    classed = core.PLUG_RECORD | core.PLUG_PROPOSE | core.PLUG_WORKBENCH | core.PLUG_READS | core.PLUG_HANDOVER | set(core.TABLE_OF_TOOL)
    assert sorted(t for t in classed if re.search(r"header|thread", t)) == sorted(READ_TOOLS)     # the only such names, and they read


def test_the_names_are_in_exactly_one_class_each():
    vclasses = [core.CLI_RECORD, core.CLI_WORKBENCH, core.CLI_READS, set().union(*core.CLI_TABLES.values())]
    for v in [BACKFILL] + READ_VERBS:
        assert sum(v in c for c in vclasses) == 1, v
    tclasses = [core.PLUG_RECORD, core.PLUG_PROPOSE, core.PLUG_WORKBENCH, core.PLUG_READS, core.PLUG_HANDOVER, set(core.TABLE_OF_TOOL)]
    for t in READ_TOOLS:
        assert sum(t in c for c in tclasses) == 1, t


def test_an_unclassed_header_verb_or_tool_is_still_caught_by_the_completeness_scan():
    from test_lane_lock_guard import unclassed_tools, unclassed_verbs
    assert unclassed_verbs([BACKFILL] + READ_VERBS) == []
    assert unclassed_verbs(["email-headers-write", "email-headers-backfills", "email-thread-add"]) == [
        "email-headers-write", "email-headers-backfills", "email-thread-add"]
    for fake in ("add_email_headers", "email_headers_backfill"):
        src = "@tool(description='x')\ndef email_headers():\n    pass\n\n@tool(description='x')\ndef %s():\n    pass\n" % fake
        assert unclassed_tools(src) == [fake], fake


# ---------------------------------------------------------------- the backfill, place by place

@pytest.mark.parametrize("place", [RECORD_LANE, "front desk", "Strategy", "Discovery", "Drafting and filing", "Settlement", "unknown"])
def test_the_bare_backfill_in_each_place(lw, place):
    a = judge(lw, *term(f"arepo {BACKFILL} {ARGS}"), places(lw)[place])
    settled(lw, place, a, "bare")
    if place in ASKS_IN:
        assert BACKFILL in a["message"] and "case record" in a["message"]          # the card says which command, and that it changes the record
        assert a["message"].rstrip().endswith(f"The call: arepo {BACKFILL} {ARGS}")  # and carries the exact call


def test_the_backfill_is_never_silent_anywhere(lw):
    for place, chat in places(lw).items():
        for text in (f"arepo {BACKFILL}", f"arepo {BACKFILL} --limit 1 --who Andy", f"arepo --db x.db {BACKFILL} --who H"):
            assert judge(lw, *term(text), chat) is not None, (place, text)


@pytest.mark.parametrize("place", [RECORD_LANE, "front desk"])
def test_the_backfill_with_nobody_to_ask_is_refused_where_it_asks(lw, place):
    chat = places(lw)[place]
    assert judge(lw, *term(f"arepo {BACKFILL} {ARGS}"), chat)["action"] == "approve"                 # a person there: a card
    a = judge(lw, *term(f"arepo {BACKFILL} {ARGS}"), chat, bypass=True)                              # --yolo, -z, a scheduled job: no
    assert a["action"] == "block" and "nothing that changes the record goes through" in a["message"], a
    assert judge(lw, *term(f"arepo {BACKFILL} {ARGS}"), chat, bypass=False)["action"] == "approve"


def test_approvals_off_in_the_profile_refuses_the_backfill_where_it_would_ask(lw):
    (lw.profile / "config.yaml").write_text(
        "model:\n  default: x\napprovals:\n  mode: \"off\"\n"
        f"mcp_servers:\n  arepo:\n    command: arepo\n    args: [plug, --db, {json.dumps(shlex.quote(str(lw.case / 'CASE.db')))}]\n", encoding="utf-8")
    for place in ASKS_IN:
        a = judge(lw, *term(f"arepo {BACKFILL} {ARGS}"), places(lw)[place])
        assert a["action"] == "block" and "approvals are switched off" in a["message"], (place, a)


def test_each_backfill_call_is_its_own_approval(lw):
    chat = places(lw)[RECORD_LANE]
    keys = {judge(lw, *term(f"arepo {BACKFILL} --limit {n} --who H"), chat)["rule_key"] for n in (1, 2, 3)}
    assert len(keys) == 3


def test_the_backfill_is_asked_like_a_tick_when_the_settings_have_no_lanes_block(lw):
    for chat in (None, lw.case, lane_dir(lw, "Strategy"), lane_dir(lw, RECORD_LANE)):
        a = lw.ask(*term(f"arepo {BACKFILL} {ARGS}"), chat=chat, settings=lw.off)
        assert a["action"] == "approve" and BACKFILL in a["message"], chat


def test_the_backfill_into_another_database_is_refused_in_the_record_lane_and_at_the_front_desk(lw):
    for place in ASKS_IN:
        a = judge(lw, *term(f"arepo --db /somewhere/else.db {BACKFILL} --who H"), places(lw)[place])
        assert a["action"] == "block", (place, a)


# ---------------------------------------------------------------- thirty-odd spellings, judged as the bare command is

def spellings(db="/x/CASE.db"):
    s = BACKFILL
    a = ARGS
    return {
        "bare": f"arepo {s} {a}",
        "two spaces": f"arepo  {s}   {a}",
        "many spaces": f"arepo        {s}        {a}",
        "tab before the verb": f"arepo\t{s} {a}",
        "tabs everywhere": f"arepo\t\t{s}\t{a}",
        "leading and trailing space": f"   arepo {s} {a}   ",
        "leading tab and newline": f"\t\narepo {s} {a}\n",
        "bash -c": f"bash -c 'arepo {s} {a}'",
        "bash -lc": f"bash -lc 'arepo {s} {a}'",
        "sh -c double quotes": f"sh -c \"arepo {s} {a}\"",
        "nested sh -c": f"sh -c \"bash -c 'arepo {s} {a}'\"",
        "triple nested": f"bash -c \"sh -c 'bash -c \\\"arepo {s} {a}\\\"'\"",
        "env": f"env FOO=1 arepo {s} {a}",
        "env -i": f"env -i arepo {s} {a}",
        "xargs from echo": f"echo X1 | xargs arepo {s} {a}",
        "xargs -I": f"echo X1 | xargs -I{{}} arepo {s} {{}} {a}",
        "xargs here-string": f"xargs arepo {s} {a} <<< X1",
        "xargs sub-command from input": f"echo {s} | xargs arepo",
        "python -m arepo": f"python3 -m arepo {s} {a}",
        "python -m arepo.cli": f"python3 -m arepo.cli {s} {a}",
        "python -m arepo, --db first": f"python -m arepo --db {db} {s} {a}",
        "here-document to bash": f"bash <<EOF\narepo {s} {a}\nEOF",
        "quoted here-document to sh": f"sh <<'EOF'\narepo {s} {a}\nEOF",
        "cat here-document piped to bash": f"cat <<EOF | bash\narepo {s} {a}\nEOF",
        "here-string to bash": f"bash <<< 'arepo {s} {a}'",
        "echo piped to bash": f"echo 'arepo {s} {a}' | bash",
        "$'..' whole verb": f"arepo $'{s}' {a}",
        "$'..' whole command": f"$'arepo' $'{s}' {a}",
        "$'..' split word": f"arepo email-headers-back$'fill' {a}",
        "$'..' split word, front": f"arepo $'email-headers-'backfill {a}",
        "$'..' split in the middle": f"arepo email-$'headers'-back$'fill' {a}",
        "$'..' with hex escapes": f"arepo email-headers-back$'\\x66ill' {a}",
        "$'..' inside bash -c": f"bash -c $'arepo email-headers-back\\x66ill {a}'",
        "double-quoted verb": f"arepo \"{s}\" {a}",
        "single-quoted verb": f"arepo '{s}' {a}",
        "empty quotes in the verb": f"arepo email-headers-back''fill {a}",
        "backslash in the verb": f"arepo email-headers-back\\fill {a}",
        "quoted program name": f"'arepo' {s} {a}",
        "full path to arepo": f"/home/x/APPS/arepo/.venv/bin/arepo {s} {a}",
        "relative path to arepo": f"./.venv/bin/arepo {s} {a}",
        "--db before the verb": f"arepo --db {db} {s} {a}",
        "sudo": f"sudo -n arepo {s} {a}",
        "timeout and nohup": f"nohup timeout 600 arepo {s} {a}",
        "subshell": f"( arepo {s} {a} )",
        "brace group": f"{{ arepo {s} {a}; }}",
        "after other commands": f"echo start && arepo {s} {a} ; echo done",
        "in a pipe": f"arepo {s} {a} | tee /tmp/log.txt",
        "eval": f"eval 'arepo {s} {a}'",
        "command substitution": f"echo $(arepo {s} {a})",
        "loop": f"for n in 1 2; do arepo {s} --limit $n --who H; done",
        "find -exec": f"find . -name x -exec arepo {s} {a} \\;",
        "uv run": f"uv run arepo {s} {a}",
        "the verb in a variable": f"V={s}; arepo $V {a}",
        "the verb from a substitution": f"arepo $(echo {s}) {a}",
        "the program in a variable": f"A=arepo; $A {s} {a}",
        "python -c subprocess": f"python3 -c \"import subprocess; subprocess.run(['arepo', '{s}', '--who', 'H'])\"",
        "arepo plug with the call piped in": f"echo '{{}}' | arepo plug --db {db}",
        "python -m arepo plug piped": "echo '{}' | python3 -m arepo plug",
    }


def test_there_are_at_least_thirty_spellings():
    assert len(spellings()) >= 30
    assert len({v for v in spellings().values()}) == len(spellings())


@pytest.mark.parametrize("place", [RECORD_LANE, "front desk", "Strategy", "Discovery", "Drafting and filing", "Settlement", "unknown"])
def test_every_spelling_is_judged_as_the_bare_command_is(lw, place):
    chat = places(lw)[place]
    for how, text in spellings(shlex.quote(str(lw.case / 'CASE.db'))).items():
        settled(lw, place, judge(lw, *term(text), chat), how)


@pytest.mark.parametrize("place", [RECORD_LANE, "front desk"])
def test_every_spelling_is_refused_not_asked_when_nobody_would_be_asked(lw, place):
    for how, text in spellings(shlex.quote(str(lw.case / 'CASE.db'))).items():
        a = judge(lw, *term(text), places(lw)[place], bypass=True)
        assert a is not None and a["action"] == "block", (how, a)


def test_the_spellings_of_the_card_in_the_record_lane_and_the_front_desk_name_a_record_change(lw):
    for place in ASKS_IN:
        for how, text in spellings(shlex.quote(str(lw.case / 'CASE.db'))).items():
            a = judge(lw, *term(text), places(lw)[place])
            assert a["action"] == "approve" and any(w in a["message"] for w in core.RECORD_WORDS), (place, how)


@pytest.mark.parametrize("place", [RECORD_LANE, "front desk", "Strategy", "Discovery", "Drafting and filing", "Settlement", "unknown"])
def test_the_lane_lock_wrappers_and_code_forms_judge_the_backfill_as_the_bare_command(lw, place):
    chat = places(lw)[place]
    for how, (tool, args) in wrappers(BACKFILL).items():
        settled(lw, place, judge(lw, tool, args, chat), how)


@pytest.mark.parametrize("place", [RECORD_LANE, "front desk", "Strategy", "Discovery", "Drafting and filing", "Settlement", "unknown"])
def test_every_wrapper_form_the_guard_follows_for_a_take_out_follows_for_the_backfill_too(lw, place):
    chat = places(lw)[place]
    prog = "arepo"
    for i, form in enumerate(FORMS):
        cmd = (form.replace("@CB@", f"{prog} {BACKFILL} {{}}").replace("@C@", f"{prog} {BACKFILL} {ARGS}")
               .replace("@P@", prog).replace("@S@", BACKFILL).replace("@R@", ARGS))
        a = judge(lw, *term(cmd), chat)
        if place in ASKS_IN:
            assert a is not None and a["action"] == "approve", (place, i, cmd, a)
        else:
            assert a is not None and a["action"] == "block", (place, i, cmd, a)


def test_the_python_m_spelling_through_every_wrapper_form(lw):
    for place, chat in places(lw).items():
        for i, form in enumerate(FORMS):
            cmd = (form.replace("@CB@", f"python -m arepo {BACKFILL} {{}}").replace("@C@", f"python -m arepo {BACKFILL} {ARGS}")
                   .replace("@P@", "python -m arepo").replace("@S@", BACKFILL).replace("@R@", ARGS))
            a = judge(lw, *term(cmd), chat)
            assert a is not None and a["action"] == ("approve" if place in ASKS_IN else "block"), (place, i, cmd)


# ---------------------------------------------------------------- a script file that names it

@pytest.mark.parametrize("place", [RECORD_LANE, "front desk", "Strategy", "Discovery", "Drafting and filing", "Settlement", "unknown"])
def test_a_script_file_on_disk_that_names_the_backfill(lw, place):
    chat = places(lw)[place]
    for name, body in (("run.sh", f"#!/bin/sh\narepo {BACKFILL} {ARGS}\n"),
                       ("run2.sh", f"#!/bin/bash\nset -e\ncd /tmp\nbash -c 'arepo {BACKFILL} --who H'\n"),
                       ("run.py", f"import subprocess\nsubprocess.run(['arepo', '{BACKFILL}', '--who', 'H'])\n")):
        path = lw.tmp / name
        path.write_text(body, encoding="utf-8")
        cmd = f"python3 {path}" if name.endswith(".py") else f"bash {path}"
        a = judge(lw, *term(cmd), chat)
        assert a is not None, (place, name)
        if place in REFUSED_IN:
            assert a["action"] == "block", (place, name, a)
        else:
            assert a["action"] == "approve", (place, name, a)
        a = judge(lw, *term(f"sh -c 'sh {path}'"), chat)
        assert a is not None and a["action"] == ("approve" if place in ASKS_IN else "block"), (place, name)


@pytest.mark.parametrize("place", [RECORD_LANE, "front desk", "Strategy", "Discovery", "Drafting and filing", "Settlement", "unknown"])
def test_a_script_written_with_the_file_tool_that_names_the_backfill_is_judged_when_written_and_when_run(lw, place):
    chat = places(lw)[place]
    path = str(lw.tmp / f"written-{place.replace(' ', '-')}.sh")
    w = judge(lw, "write_file", {"path": path, "content": f"#!/bin/sh\narepo {BACKFILL} {ARGS}\n"}, chat)
    if place in REFUSED_IN:
        assert w is not None and w["action"] == "block", (place, w)             # a lane that doesn't change the record can't write it
    else:
        assert w is None or w["action"] == "approve"
    if place not in REFUSED_IN:
        # Andy allowed the write, so the file is on disk now. The guard reads it when it is run, sees it names the
        # backfill, and still asks (an unread script that names nothing is ordinary work and goes through).
        Path(path).write_text(f"#!/bin/sh\narepo {BACKFILL} {ARGS}\n", encoding="utf-8")
    r = judge(lw, *term(f"bash {path}"), chat)
    assert r is not None and r["action"] == ("approve" if place in ASKS_IN else "block"), (place, r)


# ---------------------------------------------------------------- mixed case: the real CLI does not take it

def test_the_real_cli_takes_a_verb_in_its_exact_spelling_only():
    """The guard treats a verb the way the CLI does: argparse takes neither another case nor a shortened name, so a mixed-case spelling is
    not the backfill; it is no command at all. It is still refused in a lane that doesn't change the record (a verb in no class)."""
    import io
    from contextlib import redirect_stderr, redirect_stdout
    from arepo import cli
    for bad in ("SETTLE", "Settle", "settl"):
        with pytest.raises(SystemExit) as e, redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            cli.main([bad])
        assert e.value.code == 2, bad


@pytest.mark.parametrize("place", list(REFUSED_IN))
def test_a_mixed_case_or_shortened_backfill_is_refused_in_a_lane_that_does_not_change_the_record(lw, place):
    chat = places(lw)[place]
    for v in ("Email-Headers-Backfill", "EMAIL-HEADERS-BACKFILL", "email-headers-Backfill", "email-headers-back", "email-headers-backfil",
              "email-headers-backfill2", "email-headers-backfill-all"):
        a = judge(lw, *term(f"arepo {v} {ARGS}"), chat)
        assert a is not None and a["action"] == "block", (place, v)


# ---------------------------------------------------------------- the three reads, and the shared prefix

def reads_commands(db):
    out = []
    for v in READ_VERBS:
        out += [f"arepo {v} DOC0007", f"arepo {v}", f"arepo  {v}\tDOC0007", f"arepo --db {db} {v} DOC0007",
                f"python3 -m arepo {v} DOC0007", f"bash -c 'arepo {v} DOC0007'", f"sh -c \"bash -c 'arepo {v} DOC0007'\"",
                f"env A=1 arepo {v} DOC0007", f"echo DOC0007 | xargs arepo {v}", f"( arepo {v} DOC0007 )", f"{{ arepo {v} DOC0007; }}",
                f"arepo {v} DOC0007 | head", f"timeout 5 arepo {v} DOC0007", f"sudo -n arepo {v} DOC0007",
                f"arepo {v} DOC0007 --offset 200", f"/x/.venv/bin/arepo {v} DOC0007", f"echo $(arepo {v} DOC0007)",
                f"for d in DOC1 DOC2; do arepo {v} $d; done", f"find . -name x -exec arepo {v} {{}} \\;",
                f"arepo $'{v}' DOC0007"]
    return out


@pytest.mark.parametrize("place", [RECORD_LANE, "front desk", "Strategy", "Discovery", "Drafting and filing", "Settlement", "unknown"])
def test_the_three_reads_pass_wherever_a_read_passes_today(lw, place):
    chat = places(lw)[place]
    base = judge(lw, *term("arepo items"), chat)
    assert base is None, place                                     # a plain read passes here today
    for cmd in reads_commands(shlex.quote(str(lw.case / 'CASE.db'))):
        a = judge(lw, *term(cmd), chat)
        assert a is None, (place, cmd, a)


@pytest.mark.parametrize("place", [RECORD_LANE, "front desk", "Strategy", "Discovery", "Drafting and filing", "Settlement", "unknown"])
def test_the_reads_are_judged_exactly_as_the_old_reads_are(lw, place):
    """The same forms with `arepo check` in the verb's place give the same answer: the new reads are no stricter and no looser."""
    chat = places(lw)[place]
    for v in READ_VERBS:
        for cmd in reads_commands(shlex.quote(str(lw.case / 'CASE.db'))):
            if f"arepo {v}" not in cmd and f"arepo  {v}" not in cmd and f"'{v}'" not in cmd:
                continue
            whole = re.compile(rf"(?<![\w-]){re.escape(v)}(?![\w-])")
            twin = whole.sub("check", cmd)
            a, b = judge(lw, *term(cmd), chat), judge(lw, *term(twin), chat)
            if a is not None and b is not None:                      # the card or refusal carries the call's own words; set them level
                a = {k: whole.sub("check", x) for k, x in a.items() if k != "rule_key"}
                b = {k: x for k, x in b.items() if k != "rule_key"}
            assert a == b, (place, cmd)


@pytest.mark.parametrize("v", READ_VERBS)
def test_a_read_never_asks_a_card_in_the_record_lane_or_the_front_desk(lw, v):
    for place in ASKS_IN:
        for bypass in (None, True):
            assert judge(lw, *term(f"arepo {v} DOC0007"), places(lw)[place], bypass=bypass) is None, (place, v, bypass)


def test_the_shared_prefix_never_mixes_a_read_with_the_backfill(lw):
    """`email-headers` is a prefix of `email-headers-backfill` and of `email-headers-preview`: a verb is the whole word."""
    chat = places(lw)[RECORD_LANE]
    assert judge(lw, *term("arepo email-headers DOC0007"), chat) is None
    assert judge(lw, *term("arepo email-headers-preview"), chat) is None
    assert judge(lw, *term(f"arepo {BACKFILL}"), chat)["action"] == "approve"
    # the sub-command is read as a whole word, in every wrapper, whichever comes first or last
    for cmd in ("arepo email-headers DOC1; arepo email-headers-preview", "arepo email-headers-preview; arepo email-headers DOC1",
                "arepo email-headers DOC1 && arepo email-thread DOC1", "bash -c 'arepo email-headers-preview'"):
        assert judge(lw, *term(cmd), chat) is None, cmd
    for cmd in ("arepo email-headers DOC1; arepo email-headers-backfill --who H", "arepo email-headers-backfill --who H; arepo email-headers DOC1",
                "arepo email-headers-preview && arepo email-headers-backfill --who H",
                "bash -c 'arepo email-headers DOC1; arepo email-headers-backfill --who H'"):
        assert judge(lw, *term(cmd), chat)["action"] == "approve", cmd
        assert is_lane_block(judge(lw, *term(cmd), lane_dir(lw, "Strategy")), "Strategy"), cmd


def test_a_read_that_only_names_the_backfill_in_its_words_is_still_a_read(lw):
    """The backfill's name as an argument, a search word or a note is text: it is the verb that decides."""
    for place, chat in places(lw).items():
        for cmd in (f"arepo search {BACKFILL}", f"arepo email-headers DOC0007 --grep {BACKFILL}", f"echo {BACKFILL}",
                    f"grep -rn {BACKFILL} docs", f"arepo email-thread DOC1 | grep {BACKFILL}"):
            assert judge(lw, *term(cmd), chat) is None, (place, cmd)


def test_the_prefix_of_a_verb_in_a_lane_that_does_not_change_the_record_is_not_the_backfill_and_not_a_read(lw):
    chat = lane_dir(lw, "Strategy")
    for v in ("email-header", "email-headers-", "email-headers2", "email-thread-add", "email-headers-write"):
        a = judge(lw, *term(f"arepo {v} DOC1"), chat)
        assert a is not None and a["action"] == "block", v            # in no class: never let by unclassed


# ---------------------------------------------------------------- the two read tools

def forms_of(tool, key="arepo"):
    return [f"mcp__{key}__{tool}", f"mcp_{key}_{tool}"]


@pytest.mark.parametrize("place", [RECORD_LANE, "front desk", "Strategy", "Discovery", "Drafting and filing", "Settlement", "unknown"])
def test_the_read_tools_pass_in_every_place_under_both_tool_name_forms(lw, place):
    chat = places(lw)[place]
    for t in READ_TOOLS:
        for name in forms_of(t):
            for args in ({"doc_id": "DOC0007"}, {}, {"doc_id": "DOC0007", "offset": 0}):
                assert judge(lw, name, args, chat) is None, (place, name)
                assert judge(lw, name, args, chat, bypass=True) is None, (place, name)


@pytest.mark.parametrize("place", [RECORD_LANE, "front desk", "Strategy", "Discovery", "Drafting and filing", "Settlement", "unknown"])
def test_the_read_tools_under_another_server_key_are_still_reads(lw, place):
    chat = places(lw)[place]
    for key in ("other", "case_plug", "arepo2", "Hillside_Plug", "my-server"):
        for t in READ_TOOLS:
            for name in forms_of(t, key):
                assert judge(lw, name, {"doc_id": "DOC0007"}, chat) is None, (place, name)


def test_the_read_tools_pass_under_a_key_the_settings_list_too(lw):
    raw = json.loads(lw.on.read_text(encoding="utf-8"))
    raw["plug_server_keys"] = ["arepo", "case_plug"]
    p = lw.tmp / "keys.json"
    p.write_text(json.dumps(raw), encoding="utf-8")
    for place, chat in places(lw).items():
        for name in forms_of("email_headers", "case_plug") + forms_of("email_thread", "case_plug"):
            payload = {"tool_name": name, "tool_input": {}, "session_id": "s1", "cwd": str(lw.home)}
            if chat is not None:
                payload["chat_folder"] = str(chat)
            assert core.respond(payload, p) is None, (place, name)


MADE_UP_WRITES = ["add_email_headers", "email_headers_backfill", "backfill_email_headers", "write_email_headers", "update_email_headers",
                  "set_email_headers", "record_email_headers", "save_email_headers", "email_headers_write", "add_email_thread",
                  "email_thread_backfill", "update_email_thread", "insert_email_headers", "fill_email_headers", "email_headers_add"]


@pytest.mark.parametrize("place", [RECORD_LANE, "front desk", "Strategy", "Discovery", "Drafting and filing", "Settlement", "unknown"])
def test_a_made_up_write_tool_under_the_listed_key_is_not_waved_through_as_a_read(lw, place):
    chat = places(lw)[place]
    for key in ("arepo",):
        for t in MADE_UP_WRITES:
            for name in forms_of(t, key):
                a = judge(lw, name, {"doc_id": "DOC0007"}, chat)
                assert a is not None, (place, name)                       # never the silent pass a read gets
                if place in REFUSED_IN:
                    assert a["action"] == "block", (place, name, a)       # a lane that doesn't change the record: refused
                else:
                    assert a["action"] == "approve" and "case record" in a["message"], (place, name, a)   # elsewhere: asked on a card


def test_a_made_up_write_tool_is_refused_when_nobody_would_be_asked(lw):
    for place in ASKS_IN:
        for key in ("arepo",):
            for name in forms_of("add_email_headers", key):
                a = judge(lw, name, {}, places(lw)[place], bypass=True)
                assert a is not None and a["action"] == "block", (place, name)


def test_a_made_up_write_tool_is_refused_in_a_locked_lane_with_the_lane_message(lw):
    for lane in NON_RECORD_LANES:
        for key in ("arepo",):
            for name in forms_of("email_headers_backfill", key):
                assert is_lane_block(judge(lw, name, {}, lane_dir(lw, lane)), lane), (lane, name)


def test_the_double_underscore_form_with_a_server_key_that_holds_underscores_and_is_listed(lw):
    raw = json.loads(lw.on.read_text(encoding="utf-8"))
    raw["plug_server_keys"] = ["arepo", "my_case_plug"]
    p = lw.tmp / "keys2.json"
    p.write_text(json.dumps(raw), encoding="utf-8")

    def listed(name, chat):
        payload = {"hook_event_name": "pre_tool_call", "tool_name": name, "tool_input": {}, "session_id": "s1", "cwd": str(lw.home),
                   "chat_folder": str(chat)}
        return core.respond(payload, p)
    for name in ("mcp__my_case_plug__add_email_headers", "mcp__my_case_plug__email_headers_backfill"):
        assert listed(name, lane_dir(lw, "Settlement"))["action"] == "block"
        assert listed(name, lw.case)["action"] == "approve"
    for name in ("mcp__my_case_plug__email_headers", "mcp__my_case_plug__email_thread"):
        for place, chat in places(lw).items():
            assert judge(lw, name, {}, chat) is None, (place, name)


UNLISTED_NAMES = MADE_UP_WRITES + ["emailheadersadd", "email_headers_writer", "post_email_headers", "create_email_thread",
                                   "delete_email_thread", "load_email_headers"]


@pytest.mark.parametrize("place", [RECORD_LANE, "front desk", "Strategy", "Discovery", "Drafting and filing", "Settlement", "unknown"])
def test_a_tool_under_a_key_the_settings_do_not_list_is_judged_as_before_this_feature_whatever_its_name(lw, place):
    """R119 part 8. Before this feature the guard knew nothing of such a tool: none of these names (they speak of email headers or a thread,
    some of writing) is blocked, asked or let through any differently from a tool with a name that speaks of nothing. The old guess blocked an
    unrelated server's `create_email_thread` and `delete_email_thread` and let `emailheadersadd` through; no name is guessed from now on.
    The same calls were captured against the guard before part 6 (capture/guard_capture.py): every one gave `go`."""
    chat = places(lw)[place]
    for key in ("other", "case_plug", "x", "my_case_plug"):
        for t in UNLISTED_NAMES:
            for name in forms_of(t, key):
                control = re.sub(r"email_?headers?|email_?thread", "widgets", name)
                assert control != name or "emailheadersadd" == t
                a, c = judge(lw, name, {"doc_id": "DOC0007"}, chat), judge(lw, control, {"doc_id": "DOC0007"}, chat)
                assert a == c == None, (place, name, a, c)          # noqa: E711  (no answer at all: the call goes ahead)


def test_other_tools_that_only_mention_nothing_of_headers_are_untouched(lw):
    for place, chat in places(lw).items():
        for name in ("mcp__other__add_note", "mcp_other_fetch_threads", "mcp__other__headers", "mcp_other_thread", "mcp__other__email_addresses"):
            before = judge(lw, name, {}, chat)
            assert before is None, (place, name)
