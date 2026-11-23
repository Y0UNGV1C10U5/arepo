"""Andy, 23 November 2026: a build script that only makes NEW files must not be refused because some of its text looks like a
shell command. In a Python script that runs commands, only the strings that can reach a command are read as commands. XML, HTML,
docstrings and format specs are not. When in doubt a string still counts as a command, and code the guard can't follow
(exec, eval, getattr, a star import, code that won't parse) is read as it always was. Made-up folders only."""
import shlex

import pytest

from test_record_guard import action, world  # noqa: F401  (the made-up case folder and the guard runner)

KEEP = "Nothing in the case folder is deleted, moved or overwritten"


def _code(world, body):
    """A script that names the made-up case folder, uses subprocess, then does `body` ({P} is an existing file there)."""
    case, p = str(world["case"]), str(world["case"] / "letter.pdf")
    return (f"import subprocess, os\nCASE = {case!r}\n"
            + body.replace("{Q}", shlex.quote(p)).replace("{P}", p).replace("{C}", case))


def _refused(world, code):
    a = world["ask"]("execute_code", {"code": code})
    return action(a) == "block" and KEEP in a["message"]


# ------------------------------------------------------------------ A: text that is not a command

def _neutral(world):
    base = f"{world['case']}/Outputs/2026-01-01_job/"
    return (
        "import importlib.util, re, subprocess, os, zipfile, hashlib\n"
        f"BASE = {base!r}\n"
        'WORK = BASE + "work_r2/"\n'
        "os.makedirs(WORK)\n"
        'x = open(BASE + "paper_r2.fodt", encoding="utf-8").read()\n'
        "m = re.search(r'<style:style style:name=\"PBody\" style:family=\"paragraph\">.*?</style:style>', x, re.S)\n"
        'stats = re.search(r"<meta:document-statistic[^>]*/>", x)\n'
        "x = x.replace('<text:p text:style-name=\"PBody\">3.<text:tab/>', '<text:p text:style-name=\"PBodyK\">3.<text:tab/>')\n"
        'head = "<office:meta><meta:generator>LibreOffice</meta:generator>" + "</office:meta></office:document-meta>"\n'
        "run = lambda args: subprocess.run(args, check=True, capture_output=True, text=True, timeout=240)\n"
        'run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", BASE, BASE + "paper_r2.fodt"])\n')


def test_the_refused_build_script_is_no_longer_refused(world):
    code = _neutral(world)
    ask = world["ask"]
    # the text the guard used to misread really exists in the case folder, so the old reading was a hard refusal
    (world["case"] / ".*?").write_text("x")
    (world["case"] / "LibreOffice").write_text("x")
    assert action(ask("execute_code", {"code": code})) != "block"
    assert action(ask("write_file", {"path": "/tmp/made-up-build.py", "content": code})) != "block"
    assert action(ask("terminal", {"command": "python3 - <<'EOF'\n" + code + "\nEOF"})) != "block"


def test_a_script_written_then_run_is_no_longer_refused(world, tmp_path):
    (world["case"] / ".*?").write_text("x")
    script = tmp_path / "build_made_up.py"
    script.write_text(_neutral(world), encoding="utf-8")
    assert action(world["ask"]("terminal", {"command": f"python3 {script}"})) != "block"


def test_prose_is_not_a_redirect(world):
    (world["case"] / "SAC").write_text("x")
    (world["case"] / "notes").write_text("x")
    code = ('"""FAC -> SAC"""\n'
            + _code(world, "subprocess.run(['echo', 'hi'])\n'a > b; rm notes'\n\"\"\"a > b; rm notes\"\"\"\n"))
    assert action(world["ask"]("execute_code", {"code": code})) != "block"


def test_a_format_spec_is_not_a_redirect(world):
    (world["case"] / "3").write_text("x")
    code = _code(world, "n = 7\nprint(f'{n:>3}')\nsubprocess.run(['echo', f'{n:>3}'.strip()])\n")
    # the spec is never read; the f-string's other text still is
    assert action(world["ask"]("execute_code", {"code": code})) != "block"


def test_an_html_template_is_not_a_command(world):
    (world["case"] / "p").write_text("x")
    html = "<html>\n<body>\n  <p>hello</p> > p\n  <b>x</b> >p\n</body>\n</html>\n"
    code = _code(world, f"page = {html!r}\nopen(CASE + '/Outputs/page.html', 'w').write(page)\nsubprocess.run(['echo', 'done'])\n")
    assert action(world["ask"]("execute_code", {"code": code})) != "block"


def test_xml_patterns_given_to_re_and_replace_are_not_commands(world):
    (world["case"] / ".*?").write_text("x")
    (world["case"] / "LibreOffice").write_text("x")
    code = _code(world,
                 "import re\nx = open(CASE + '/Outputs/new.fodt').read()\n"
                 "a = re.search(r'<a>.*?</a>', x)\n"
                 "b = re.sub(r'<office:meta><meta:generator>LibreOffice</meta:generator>', '', x)\n"
                 "c = x.replace('<office:meta><meta:generator>LibreOffice</meta:generator>', '')\n"
                 "subprocess.run(['echo', 'done'])\n")
    assert action(world["ask"]("execute_code", {"code": code})) != "block"


def test_a_dict_of_xml_snippets_never_given_to_a_command_is_not_read(world):
    (world["case"] / "LibreOffice").write_text("x")
    code = _code(world,
                 "SNIPS = {'meta': '<office:meta><meta:generator>LibreOffice</meta:generator>', 'a': '<a>.*?</a>'}\n"
                 "for k, v in SNIPS.items():\n    print(k, v)\n"
                 "subprocess.run(['echo', 'done'])\n")
    assert action(world["ask"]("execute_code", {"code": code})) != "block"


# ------------------------------------------------------------------ B: a destructive literal that reaches a command

# {Q} is the existing file, quoted for a shell; {P} is it bare (for a list of words).
# WHOLE: the dangerous command is ONE string literal. The guard has always refused that, and still must.
WHOLE = {
    "os.system direct": 'os.system("rm {Q}")',
    "subprocess shell string": 'subprocess.run("rm {Q}", shell=True)',
    "through a variable": 'cmd = "rm {Q}"\nos.system(cmd)',
    "through a list built with append": 'cmds = []\ncmds.append("rm {Q}")\nsubprocess.run(cmds[0], shell=True)',
    "through a list built with extend": 'parts = []\nparts.extend(["x", "rm {Q}"])\nsubprocess.run(parts[1], shell=True)',
    "through a dict value": 'C = {"k": "rm {Q}"}\nos.system(C["k"])',
    "through a dict item set later": 'C = {}\nC["K"] = "rm {Q}"\nos.system(C["K"])',
    "through dict update": 'C = {}\nC.update({"K": "rm {Q}"})\nos.system(C.get("K"))',
    "through a wrapper lambda": 'run = lambda c: subprocess.run(c, shell=True)\nrun("rm {Q}")',
    "through a wrapper def, two levels": 'def sh(c):\n    return subprocess.run(c, shell=True)\ndef go(c):\n    return sh(c)\ngo("rm {Q}")',
    "import subprocess as sp": 'import subprocess as sp\nsp.run("rm {Q}", shell=True)',
    "from subprocess import run": 'from subprocess import run\nrun("rm {Q}", shell=True)',
    "from os import system": 'from os import system\nsystem("rm {Q}")',
    "import os as o": 'import os as o\no.system("rm {Q}")',
    "through a return value": 'def make():\n    return "rm {Q}"\nos.system(make())',
    "through a loop over commands": 'for c in ["echo hi", "rm {Q}"]:\n    os.system(c)',
    "through a class attribute": 'class J:\n    cmd = "rm {Q}"\nos.system(J.cmd)',
    "through self.attr": 'class J:\n    def __init__(self):\n        self.cmd = "rm {Q}"\n    def go(self):\n        os.system(self.cmd)\nJ().go()',
    "through a default argument": 'def go(c="rm {Q}"):\n    os.system(c)\ngo()',
    "through functools.partial": 'import functools\np = functools.partial(os.system, "rm {Q}")\np()',
    "through map": 'list(map(os.system, ["rm {Q}"]))',
    "through a parameter of a called function": 'def go(c):\n    os.system(c)\ngo("rm {Q}")',
    "through a with-as name": 'import contextlib\nwith contextlib.nullcontext("rm {Q}") as c:\n    os.system(c)',
    "through a walrus": 'os.system(c := "rm {Q}")',
    "through unpacking": 'a, b = "echo", "rm {Q}"\nos.system(b)',
    "os.popen": 'os.popen("rm {Q}")',
    "a live process fed on stdin": 'p = subprocess.Popen(["sh"], stdin=subprocess.PIPE)\np.stdin.write(b"x")\np.communicate("rm {Q}")',
}
# PIECES: the command is built from several literals, or is a list of words. The OLD guard did NOT refuse these when the
# script also held other strings (it read only a whole single string as a command). It must not refuse LESS now, and what it
# does with them must be the same as the old reading: tested below by running each next to an exec(), which makes the guard
# read every string as it always did.
PIECES = {
    "subprocess list": 'subprocess.run(["rm", "{P}"])',
    "through a list built with extend": 'parts = []\nparts.extend(["rm", "{P}"])\nsubprocess.run(parts)',
    "through an f-string": 'n = "{Q}"\nos.system(f"rm {n}")',
    "through % formatting": 'os.system("rm %s" % "{Q}")',
    "through .format()": 'os.system("rm {}".format("{Q}"))',
    "through concatenation": 'os.system("rm " + "{Q}")',
    "through join": 'os.system(" ".join(["rm", "{Q}"]))',
    "through an augmented string": 'c = "rm "\nc += "{Q}"\nos.system(c)',
    "os.execvp": 'os.execvp("rm", ["rm", "{P}"])',
}


@pytest.mark.parametrize("name", list(WHOLE))
def test_a_destructive_command_that_reaches_a_call_is_still_refused(world, name):
    assert _refused(world, _code(world, WHOLE[name])), name
    assert _refused(world, _code(world, WHOLE[name]) + "\nexec('pass')"), name     # and the all-strings reading agrees


@pytest.mark.parametrize("name", list(PIECES))
def test_a_command_built_from_pieces_is_judged_no_more_loosely_than_before(world, name):
    code = _code(world, PIECES[name])
    # Changed 23 November 2026 (list-form-delete): all nine piece forms used to be pinned to the all-strings reading, which let
    # them by. A delete handed to a command-running call as a list of words, or as a string built from pieces, is now judged as the
    # same command typed in the terminal is, so each is REFUSED. With an exec() beside it the guard can't follow the code and
    # still reads every string as it always did: that answer is unchanged, and is still pinned here.
    assert _refused(world, code), name
    old_reading = action(world["ask"]("execute_code", {"code": code + "\nexec('pass')"}))
    assert old_reading == "go", name
    assert action(world["ask"]("execute_code", {"code": code})) == "block", name


def test_the_pieces_forms_that_the_old_guard_refused_are_refused(world):
    """The pieces that were refused before (a one-string command in a list) are the same ones refused now."""
    code = _code(world, 'os.system(" ".join(["rm", "{Q}"]))\nos.system("rm {Q}")')
    assert _refused(world, code)


def test_a_destructive_literal_is_refused_in_a_written_script_too(world):
    a = world["ask"]("write_file", {"path": "/tmp/made-up-build.py", "content": _code(world, 'os.system("rm {P}")')})
    assert action(a) == "block" and KEEP in a["message"]


def test_the_same_refusal_without_python_is_the_same_message(world):
    """The message family is the one the plain shell command gets."""
    shell = world["ask"]("terminal", {"command": f"rm {world['case'] / 'letter.pdf'}"})
    py = world["ask"]("execute_code", {"code": _code(world, 'os.system("rm {P}")')})
    assert action(shell) == action(py) == "block" and KEEP in shell["message"] and KEEP in py["message"]


# ------------------------------------------------------------------ C: code the guard can't follow is read as before

HIDING = {
    "exec": 'exec("import os; os.system(\'rm {P}\')")\nx = "rm {P}"',
    "eval": 'eval("1")\nx = "rm {P}"\nsubprocess.run(["echo"])',
    "getattr with a built name": 'getattr(os, "sys" + "tem")("rm {P}")',
    "__import__": '__import__("os").system("rm {P}")',
    "globals": 'globals()["os"].system("rm {P}")',
    "a destructive literal elsewhere in a script that uses exec": 'exec("pass")\nnote = "rm {P}"\nsubprocess.run(["echo"])',
    "a destructive literal elsewhere with eval": 'eval("0")\nnote = "rm {P}"\nsubprocess.run(["echo"])',
    "star import": 'from os import *\nnote = "rm {P}"\nsubprocess.run(["echo"])',
    "command-call with *args it can't trace": 'import sys\nsubprocess.run(*sys.argv)\nnote = "rm {P}"',
    "vars": 'vars()\nnote = "rm {P}"\nsubprocess.run(["echo"])',
    "import_module": 'import importlib\nimportlib.import_module("os").system("rm {P}")',
    "no command call it can find": 'note = "rm {P}"\nx = "subprocess"',
    "a helper from a module it doesn't know": 'import mystery\nmystery.go("rm {P}")\nsubprocess.run(["echo"])',
}


@pytest.mark.parametrize("name", list(HIDING))
def test_code_the_guard_cannot_follow_is_read_as_it_always_was(world, name):
    assert _refused(world, _code(world, HIDING[name])), name


def test_code_that_does_not_parse_is_read_as_it_always_was(world):
    code = _code(world, 'os.system("rm {P}")\nx = = broken (\n')
    assert _refused(world, code)
    code = _code(world, 'note = "rm {P}"\ndef (:\n    subprocess.run(["echo"])\n')
    assert _refused(world, code)


# ------------------------------------------------------------------ D: a redirect into an existing file

def test_a_redirect_into_an_existing_file_in_a_command_is_refused(world):
    p = shlex.quote(str(world["case"] / "letter.pdf"))
    for body in (f'os.system("echo x > {p}")', f'cmd = "echo x > {p}"\nsubprocess.run(cmd, shell=True)',
                 f'subprocess.run("echo x >> {p}", shell=True)'):
        assert _refused(world, _code(world, body)), body


def test_the_same_redirect_in_a_docstring_or_a_plain_variable_is_not_read(world):
    p = shlex.quote(str(world["case"] / "letter.pdf"))
    docstring = f'"""Never run: echo x > {p}"""\n' + _code(world, 'subprocess.run(["echo", "hi"])')
    assert action(world["ask"]("execute_code", {"code": docstring})) != "block"
    unused = _code(world, f'note = "echo x > {p}"\nsubprocess.run(["echo", "hi"])')
    assert action(world["ask"]("execute_code", {"code": unused})) != "block"


# ------------------------------------------------------------------ E: nothing else moved

def test_a_plain_arepo_tick_in_such_a_script_still_raises_its_card(world):
    code = _code(world, 'subprocess.run("arepo accept P12 --by Andy", shell=True)\n'
                        'tpl = "<a>.*?</a>"\n')
    a = world["ask"]("execute_code", {"code": code})
    assert action(a) == "approve" and "case record" in a["message"]
    a = world["ask"]("execute_code", {"code": _code(world, 'os.system("arepo accept P12")')})
    assert action(a) == "approve"


# ------------------------------------------------------------------ F: routes to a shell that pass through no call's arguments
# The builder's review, 23 November 2026: the first cut read these more loosely than the old guard. Each is read as it always was.

ROUTES = {
    "the environment, by index": 'os.environ["C"] = "rm {Q}"\nsubprocess.run("$C", shell=True)\n',
    "the environment, by update": 'os.environ.update(C="rm {Q}")\nsubprocess.run("$C", shell=True)\n',
    "the environment, by putenv": 'os.putenv("C", "rm {Q}")\nsubprocess.run("$C", shell=True)\n',
    "a shell script it writes, then runs": 'open(CASE + "/zz_new.sh", "w").write("rm {Q}")\nsubprocess.run(["sh", CASE + "/zz_new.sh"])\n',
    "a script with a shebang, run by name": 'open(CASE + "/zz_new", "w").write("#!/bin/sh\\n")\nopen(CASE + "/zz_cmd", "w").write("rm {Q}")\nsubprocess.run([CASE + "/zz_new"])\n',
    "bash started on a file": 'open(CASE + "/zz_new.txt", "w").write("rm {Q}")\nsubprocess.run(["bash", CASE + "/zz_new.txt"])\n',
    "a shell fed on its input": 'p = subprocess.Popen(["true"], stdin=subprocess.PIPE)\np.communicate("rm {Q}")\n',
    "a module loaded from a file": ('import importlib.util\nsubprocess.run(["true"])\n'
                                    'spec = importlib.util.spec_from_file_location("g", CASE + "/g.py")\n'
                                    'g = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(g)\ng.go("rm {Q}")\n'),
}


@pytest.mark.parametrize("name", list(ROUTES))
def test_a_command_that_reaches_a_shell_by_another_route_is_still_refused(world, name):
    assert _refused(world, _code(world, ROUTES[name])), name


def test_the_word_bash_in_a_docstring_does_not_bring_the_old_reading_back(world):
    (world["case"] / ".*?").write_text("x")
    code = _neutral(world).replace("import importlib.util", '"""Run with bash or sh; writes build.sh never."""\nimport importlib.util', 1)
    assert action(world["ask"]("execute_code", {"code": code})) != "block"


def test_text_handed_to_a_loaded_module_is_read_but_its_xml_neighbours_are_not(world):
    (world["case"] / ".*?").write_text("x")
    code = _neutral(world) + ('spec = importlib.util.spec_from_file_location("gen", BASE + "gen.py")\n'
                              'gen = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(gen)\n'
                              'gen.build("One Date Order", BASE + "paper_r2.fodt")\n')
    assert action(world["ask"]("execute_code", {"code": code})) != "block"
