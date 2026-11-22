"""Andy, 23 November 2026: ordinary work in the case folder raises no approval card. A call the guard can't fully read
(a name worked out as it runs, a script or commands it can't read) is let through when nothing names the case record, and
the guard's own log gets a line with the answer "let". Cards that are about the case record stay. Made-up folders only."""
import json

import pytest

from test_record_guard import action, world  # noqa: F401  (the made-up case folder and the guard runner)


def _log(world):
    path = world["profile"] / "logs" / "record_guard.log"
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def _calls(world):
    case = world["case"]
    out = case / "Outputs"
    return {
        "a name worked out as it runs (shell)": ("terminal", {"command": f'echo x > "{out}/$name.txt"'}, "under names the guard can't check"),
        "a copy to a wildcard name": ("terminal", {"command": f'cp /tmp/*.pdf "{case}/Outputs/"'}, "under names the guard can't check"),
        "python saving under a computed name": ("execute_code", {"code": "import os\nfrom pathlib import Path\nname = 'note-' + str(1) + '.md'\n"
                                                f"Path(os.path.join({str(out)!r}, name)).write_text('x')"}, "names it works out as it runs"),
        "python writing in a loop": ("write_file", {"path": "/tmp/build_order.py", "content":
                                     f"import glob, os\nfor f in glob.glob(os.path.join({str(case / 'Inbox')!r}, '*.txt')):\n    open(f, 'w').write('x')\n"},
                                     "names it works out as it runs"),
        "python running commands on the case folder": ("execute_code", {"code": f"import subprocess\nsubprocess.run(['ls', {str(case)!r}])\n"
                                                       "subprocess.run(input())"}, "runs commands on the case folder"),
        "a one-line perl script writing": ("terminal", {"command": f"perl -e 'open(F, \">{out}/\" . $ARGV[0]); print F 1'"},
                                           "one-line script writes into the case folder"),
        "a script file the guard hasn't read": ("terminal", {"command": "python3 /tmp/made-up-build-script.py"}, "script file the guard hasn't read"),
    }


def test_every_case_folder_work_reason_is_let_through_and_logged(world):
    ask = world["ask"]
    for n, (name, (tool, args, reason)) in enumerate(_calls(world).items()):
        before = len(_log(world))
        assert ask(tool, args, session=f"a{n}") is None, name
        lines = _log(world)[before:]
        assert len(lines) == 1, (name, lines)
        line = lines[0]
        assert line["answer"] == "let" and line["answer"] not in ("block", "approve"), name
        assert line["tool"] == tool and reason in line["why"], (name, line["why"])
        assert line["call"], name


def test_a_case_record_card_still_appears(world):
    ask, case = world["ask"], world["case"]
    cards = {
        "an arepo tick": ("terminal", {"command": f'arepo accept P12 --by Andy --db "{case}/CASE.db"'}, "case record"),
        "a take-out erase": ("terminal", {"command": "arepo take-out N12 --erase --who Andy"}, "case record"),
        "a database opened directly": ("terminal", {"command": f'sqlite3 "{case}/CASE.db" "select 1"'}, "case database"),
        "arepo's own code": ("execute_code", {"code": "import arepo\nprint(arepo)"}, "Arepo's own code"),
        "something the guard can't read that names arepo": ("terminal", {"command": "$tool | sh -c 'arepo accept P1'"}, "Arepo"),
        "a script file that names arepo": ("terminal", {"command": "python3 /tmp/arepo_fix.py"}, "script file the guard hasn't read"),
        "a script file given a database": ("terminal", {"command": f'python3 /tmp/fix.py --db "{case}/CASE.db"'}, "script file the guard hasn't read"),
        "the Valuation lock": ("read_file", {"path": str(case / "PRICE_SHEET_2026.txt")}, "Valuation lock"),
        "PaneRelay": ("terminal", {"command": "panerelay fetch https://example.com/portal"}, "PaneRelay"),
        "a skill deletion": ("skill_manage", {"action": "delete", "name": "intake"}, "Hermes's skills"),
        "an unpack into the case folder": ("terminal", {"command": "tar xf /tmp/bundle.tar", "workdir": str(case)}, "unpacks into"),
    }
    for n, (name, (tool, args, word)) in enumerate(cards.items()):
        a = ask(tool, args, session=f"b{n}")
        assert action(a) == "approve" and word in a["message"], (name, a)
        assert "If you asked for new files" not in a["message"], name


def test_a_mixed_call_shows_only_the_card_that_stays(world):
    ask, case = world["ask"], world["case"]
    out = case / "Outputs"
    mixed = {
        "python: arepo code and a computed name": ("execute_code", {"code": "import arepo, datetime\n"
                                                    f"open(f'{out}/{{datetime.date.today()}}.md', 'w').write('x')"}, "Arepo's own code"),
        "shell: a tick and a computed name": ("terminal", {"command": f'echo x > "{out}/$name.txt" && arepo accept P12 --by Andy'}, "case record"),
    }
    for n, (name, (tool, args, word)) in enumerate(mixed.items()):
        before = len(_log(world))
        a = ask(tool, args, session=f"m{n}")
        assert action(a) == "approve" and word in a["message"], (name, a)
        assert "If you asked for new files" not in a["message"] and "every part is fine" not in a["message"], (name, a["message"])
        if word == "Arepo's own code":
            assert a["message"].split("The call:")[0].count("Allow once") == 1, name
        assert [l["answer"] for l in _log(world)[before:]] == ["let", "approve"], name


def test_a_mixed_call_is_still_refused_when_nobody_would_be_asked(world):
    ask, case = world["ask"], world["case"]
    a = ask("terminal", {"command": f'echo x > "{case}/Outputs/$name.txt" && arepo accept P12 --by Andy'}, env={"HERMES_YOLO_MODE": "1"})
    assert action(a) == "block"


def test_the_blocks_stay_blocks(world):
    ask, case, profile = world["ask"], world["case"], world["profile"]
    letter = case / "letter.pdf"
    barred = [
        ("terminal", {"command": f'rm "{letter}"'}),
        ("terminal", {"command": f'mv "{letter}" /tmp/x.pdf'}),
        ("terminal", {"command": f'echo x > "{letter}"'}),
        ("terminal", {"command": f'cp /tmp/a.pdf "{letter}"'}),
        ("execute_code", {"code": f"import os\nos.remove({str(letter)!r})"}),
        ("execute_code", {"code": f"open({str(letter)!r}, 'wb').write(b'x')"}),
        ("write_file", {"path": str(letter), "content": "x"}),
        ("write_file", {"path": "/tmp/over.py", "content": f"open({str(letter)!r}, 'wb').write(b'x')\n"}),
        ("write_file", {"path": str(profile / "SOUL.md"), "content": "x"}),
        ("terminal", {"command": f'ln -s "{case}" /tmp/shortcut'}),
        ("terminal", {"command": "AREPO_DB=/tmp/other.db arepo check"}),
        ("mcp_gmail_send_email", {"to": "x"}),
    ]
    for n, (tool, args) in enumerate(barred):
        before = len(_log(world))
        a = ask(tool, args, session=f"x{n}")
        assert action(a) == "block", (tool, args, a)
        assert [l["answer"] for l in _log(world)[before:]] == ["block"], (tool, args)


# ---------------------------------------------------------------- skill_manage: saving needs no card

SAVES = [{"action": "create", "name": "x"}, {"action": "patch", "name": "x"}, {"action": "write_file", "name": "x"},
         {"operations": [{"action": "create", "name": "x"}, {"action": "patch", "name": "y"}]},
         {"operations": [{"action": "write_file", "name": "x"}]}]
KEEP_CARD = [{"action": "delete", "name": "x"}, {"action": "remove_file", "name": "x"}, {"action": "edit", "name": "x"}, {"name": "x"},
             {"operations": [{"action": "patch", "name": "x"}, {"action": "delete", "name": "y"}]},
             {"operations": [{"action": "patch", "name": "x"}, {"action": "remove_file", "name": "y"}]},
             {"operations": [{"name": "x"}]}, {"operations": []}, {"operations": "patch"}, {"operations": [None]},
             {"action": 5}, {"action": "patch", "operations": [{"action": "delete"}]}]


@pytest.mark.parametrize("args", SAVES, ids=lambda a: json.dumps(a)[:60])
def test_saving_a_skill_passes_with_no_card_and_is_logged(world, args):
    before = len(_log(world))
    assert world["ask"]("skill_manage", args) is None
    lines = _log(world)[before:]
    assert [l["answer"] for l in lines] == ["let"] and lines[0]["tool"] == "skill_manage"
    # the log says which skill and what was done to it, so the builder can read back what Hillside taught itself
    for op in args.get("operations", [args]):
        assert f"{op['action']}" in lines[0]["call"], lines[0]
    if "operations" in args:
        assert lines[0]["call"] == "; ".join(f"{o['action']} {o['name']}" for o in args["operations"]), lines[0]


@pytest.mark.parametrize("args", KEEP_CARD, ids=lambda a: json.dumps(a)[:60])
def test_anything_else_in_skill_manage_still_asks(world, args):
    a = world["ask"]("skill_manage", args)
    assert action(a) == "approve" and "Hermes's skills" in a["message"], a
    assert action(world["ask"]("skill_manage", args, env={"HERMES_YOLO_MODE": "1"})) == "block"


def test_writing_into_the_skills_folder_with_other_tools_is_still_blocked(world):
    ask, profile = world["ask"], world["profile"]
    assert action(ask("write_file", {"path": str(profile / "skills" / "intake" / "SKILL.md"), "content": "x"})) == "block"
    assert action(ask("terminal", {"command": f'echo x > "{profile}/skills/intake/SKILL.md"'})) == "block"


# ---------------------------------------------------------------- record cards open with what is being ticked

OPENING = [
    ("terminal", "arepo accept PR-12 --who Andy", "Tick PR-12 into the case record?"),
    ("terminal", "arepo accept P12 P13 --who Andy --note 'ok'", "Tick P12, P13 into the case record?"),
    ("terminal", "arepo reject PR-12 --who Andy", "Reject PR-12?"),
    # the ids as the live record writes them (seen in Hillside's own calls, 18 November 2026)
    ("terminal", "arepo accept PR-48acf964ac PR-e71822836e --who Andy", "Tick PR-48acf964ac, PR-e71822836e into the case record?"),
    ("terminal", "arepo reject PR-542d85259e --who Andy", "Reject PR-542d85259e?"),
    ("terminal", "arepo mark-read HILL002678 --independent --reading 'x' --who Andy", "Change the case record (arepo mark-read HILL002678)?"),
    ("terminal", "arepo settle N40 --who Andy", "Settle N40 as your own account?"),
    ("terminal", "arepo confirm DOC0024 --who Andy", "Confirm DOC0024 as the right file?"),
    ("terminal", "arepo answer --list WL-3.md --yes 2,5 --no 4 --who Andy", "Record your answers on list WL-3.md: yes to 2,5, no to 4?"),
    ("terminal", "arepo authority-check A7 --who Andy --says x --how y", "Record authority A7 as checked by you?"),
    ("terminal", "arepo note-edit N12 --status parked --who Andy --why x", "Change the case record (arepo note-edit N12)?"),
    ("terminal", "arepo item-close OI2 --who Andy", "Change the case record (arepo item-close OI2)?"),
    ("mcp_arepo_check_authority", {"authority_id": "A7", "says": "x", "how_checked": "y", "filed_by": "Andy"}, "Record authority A7 as checked by you?"),
]
FALLBACK = [
    ("terminal", "arepo accept --who Andy", "Tick a proposal into the case record?"),
    ("terminal", "arepo accept $ID --who Andy", "Tick a proposal into the case record?"),
    ("terminal", "arepo item-close --who Andy", "Change the case record (arepo item-close)?"),
    ("mcp_arepo_check_authority", {"says": "x", "how_checked": "y", "filed_by": "Andy"}, "Record an authority as checked by you?"),
]


@pytest.mark.parametrize("tool, what, opening", OPENING + FALLBACK, ids=lambda v: str(v)[:40])
def test_a_record_card_opens_with_the_plain_question(world, tool, what, opening):
    ask = world["ask"]
    args = {"command": what} if isinstance(what, str) else what
    a = ask(tool, args)
    assert action(a) == "approve", a
    msg = a["message"]
    assert msg.startswith("Record guard: " + opening + " Allow once if that is what you said; otherwise Deny."), msg
    assert any(w in msg for w in ("case record", "case database", "Arepo's own code")), msg
    assert "Never press Always allow or Skip all." in msg and (not isinstance(what, str) or "The call: " in msg)
    blocked = ask(tool, args, env={"HERMES_YOLO_MODE": "1"})
    assert action(blocked) == "block", blocked


def test_the_rule_key_and_when_the_card_appears_are_unchanged(world):
    ask = world["ask"]
    one = ask("terminal", {"command": "arepo accept P12 --who Andy"})["rule_key"]
    assert ask("terminal", {"command": "arepo accept P13 --who Andy"})["rule_key"] != one
    assert ask("terminal", {"command": "arepo accept P12 --who Andy"})["rule_key"] == one
    assert ask("terminal", {"command": "arepo list"}) is None
