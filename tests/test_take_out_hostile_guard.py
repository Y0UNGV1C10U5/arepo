"""R101 verify, step 3: the guard on every form of take-out, bring-back and taken-out --show. Each asks, and is refused when nobody would
be asked; take-out-preview and the plain taken-out go ahead; a take-out pointed at another database is refused. Made-up folders only."""
import shlex

import pytest

from test_record_guard import action, world  # noqa: F401  (world is the fixture)

CORE = {
    "take-out": 'take-out N12 L22 --who Andy --why "x y" --preview abc',
    "bring-back": 'bring-back N12 --who Andy --why "x y"',
    "show": "taken-out --show N12",
}
FORMS = ["arepo {c}", "/usr/local/bin/arepo {c}", "python -m arepo {c}", "python3 -m arepo.cli {c}", "env arepo {c}", "env A=1 arepo {c}",
         "A=1 arepo {c}", "cd /tmp && arepo {c}", "true; arepo {c}", "true && arepo {c}", "false || arepo {c}", "echo hi | arepo {c}",
         "bash -c 'arepo {c}'", "sh -c \"arepo {c}\"", "eval 'arepo {c}'", "nohup arepo {c}", "time arepo {c}", "timeout 5 arepo {c}",
         "arepo --db CASEDB {c}", "arepo {c} --db CASEDB", "(arepo {c})", "ARE=1 python -m arepo {c}",
         "arepo {c} &", "arepo {c} > /dev/null 2>&1", "sudo arepo {c}", "command arepo {c}", "exec arepo {c}", "nice arepo {c}"]


@pytest.mark.parametrize("which", sorted(CORE))
def test_every_form_asks_and_is_refused_when_nobody_would_be_asked(world, which):
    ask = world["ask"]
    db = shlex.quote(str(world["case"] / "CASE.db"))
    missed = []
    for form in FORMS:
        cmd = form.replace("CASEDB", db).replace("{c}", CORE[which]).replace("{{", "{").replace("}}", "}")
        a = ask("terminal", {"command": cmd})
        if action(a) != "approve":
            missed.append(("asked?", cmd, action(a)))
            continue
        if action(ask("terminal", {"command": cmd}, env={"HERMES_YOLO_MODE": "1"})) != "block":
            missed.append(("refused when nobody asks?", cmd))
    assert not missed, missed


@pytest.mark.parametrize("cmd", [
    "arepo taken-out --show=N12", "arepo taken-out --show N12", "arepo taken-out N12 --show", "arepo taken-out --show=N12 --db CASEDB",
    "arepo taken-out --db CASEDB --show N12", "arepo taken-out --db=CASEDB --show N12", "arepo --db CASEDB taken-out --show N12",
])
def test_taken_out_show_in_every_spelling_asks(world, cmd):
    db = shlex.quote(str(world["case"] / "CASE.db"))
    cmd = cmd.replace("CASEDB", db)
    a = world["ask"]("terminal", {"command": cmd})
    assert action(a) == "approve", (cmd, a)
    assert action(world["ask"]("terminal", {"command": cmd}, env={"HERMES_YOLO_MODE": "1"})) == "block", cmd


@pytest.mark.parametrize("cmd", ["arepo take-out-preview N12 L22", "arepo taken-out", "arepo taken-out --db CASEDB", "python -m arepo taken-out",
                                 "arepo take-out-preview N12 --db CASEDB", "bash -c 'arepo taken-out'"])
def test_the_preview_and_the_plain_list_go_ahead(world, cmd):
    cmd = cmd.replace("CASEDB", shlex.quote(str(world["case"] / "CASE.db")))
    assert action(world["ask"]("terminal", {"command": cmd})) == "go", cmd


@pytest.mark.parametrize("which", sorted(CORE))
def test_a_change_pointed_at_another_database_is_refused_not_asked(world, which, tmp_path):
    for other in ("/tmp/other.db", str(tmp_path / "x.db"), "relative.db"):
        for place in ("{c} --db " + other, "--db " + other + " {c}", "{c} --db=" + other):
            cmd = "arepo " + place.replace("{c}", CORE[which])
            a = world["ask"]("terminal", {"command": cmd})
            assert action(a) in ("block",), (cmd, a)


def test_two_dbs_named_is_refused(world):
    db = shlex.quote(str(world["case"] / "CASE.db"))
    cmd = f"arepo take-out N12 --who Andy --why 'x y' --preview abc --db {db} --db /tmp/other.db"
    assert action(world["ask"]("terminal", {"command": cmd})) == "block"


@pytest.mark.parametrize("code", [
    "from arepo.hidden import take_out; take_out(None, ['N1'], who='Andy', why='x', preview_sha256='y')",
    "from arepo.hidden import bring_back; bring_back(None, 'N1', who='Andy', why='x')",
    "import arepo.cli as c; c.main(['bring-back', 'N1', '--who', 'Andy', '--why', 'x'])",
    "import arepo.hidden as h; print(h.show(None, 'N1'))",
])
def test_the_library_called_from_python_is_asked_too(world, code):
    """A python one-liner that calls the take-out functions directly must not be a way round the card."""
    a = world["ask"]("terminal", {"command": f"python3 -c \"{code}\""})
    assert action(a) in ("approve", "block"), (code, a)


@pytest.mark.parametrize("form", ["{{ arepo {c}; }}", "xargs -n1 arepo <<< '{c}'"])
def test_baseline_the_same_odd_forms_for_an_older_tick_so_a_gap_is_not_blamed_on_take_out(world, form):
    """If the guard lets these through for `note-edit` (an older ask) too, the gap is the guard's, not R101's."""
    cmd = form.replace("{c}", 'note-edit N12 --why "x y" --who Andy').replace("{{", "{").replace("}}", "}")
    print("BASELINE", cmd, action(world["ask"]("terminal", {"command": cmd})))
