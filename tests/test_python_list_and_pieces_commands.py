"""A delete or move that a Python program hands to a command-running call as a LIST OF WORDS, or as a command string BUILT FROM
PIECES, is judged the way the same command typed in the terminal (or written as one whole string) is judged. Honest build calls
(soffice, pdftoppm, qpdf ...) keep exactly the answer they had. A word the guard can't work out stands in as an unknown variable
(`rm "$X"` is refused, `soffice ... "$O"` is not); a program word it can't work out adds nothing. Made-up folders only."""
import shlex

import pytest

from test_record_guard import action, world  # noqa: F401  (the made-up case folder and the guard runner)
from test_python_text_is_not_a_command import KEEP, _refused

HEAD = "import subprocess, os, sys, shlex\nCASE = '{C}'\nBASE = CASE\nF = '{P}'\nFOLDER = CASE + '/Outputs'\nOTHER = F + '.old'\n"


def _fill(world, body):
    case, p = str(world["case"]), str(world["case"] / "letter.pdf")
    text = HEAD + body
    return (text.replace("{Q}", shlex.quote(p)).replace("{P}", p).replace("{C}", case))


def _answer(world, code):
    a = world["ask"]("execute_code", {"code": code})
    return action(a), (a or {}).get("message", "")


def _both_refuse(world, code):
    """Refused as execute_code and as a written .py file."""
    assert _refused(world, code), "execute_code"
    w = world["ask"]("write_file", {"path": "/tmp/made-up-build.py", "content": code})
    assert action(w) == "block" and KEEP in w["message"], "write_file"


# ------------------------------------------------------------------ must now be refused
REFUSED = {
    "rm list": 'subprocess.run(["rm", F])',
    "rm -f list": 'subprocess.run(["rm", "-f", F])',
    "rm -rf folder": 'subprocess.run(["rm", "-rf", FOLDER])',
    "mv list": 'subprocess.run(["mv", F, OTHER])',
    "mv to a name built with a plus": 'subprocess.run(["mv", F, F + ".old"])',
    "shred": 'subprocess.run(["shred", F])',
    "truncate": 'subprocess.run(["truncate", "-s", "0", F])',
    "unlink": 'subprocess.run(["unlink", F])',
    "call": 'subprocess.call(["rm", F])',
    "check_call": 'subprocess.check_call(["rm", F])',
    "check_output": 'subprocess.check_output(["rm", F])',
    "Popen": 'subprocess.Popen(["rm", F])',
    "a tuple": 'subprocess.run(("rm", F))',
    "execvp": 'os.execvp("rm", ["rm", F])',
    "execl": 'os.execl("/bin/rm", "rm", F)',
    "spawnvp": 'os.spawnvp(os.P_WAIT, "rm", ["rm", F])',
    "os.system with shlex.quote": 'os.system("rm " + shlex.quote(F))',
    "os.system f-string": "os.system(f\"rm '{F}'\")",
    "os.system percent": "os.system(\"rm '%s'\" % F)",
    "os.system format": "os.system(\"rm '{}'\".format(F))",
    "os.system join": 'q = shlex.quote(F)\nos.system(" ".join(["rm", q]))',
    "os.popen concatenation": 'os.popen("rm " + shlex.quote(F))',
    "shell=True built string": 'subprocess.run("rm " + shlex.quote(F), shell=True)',
    "path built with a plus": 'subprocess.run(["rm", BASE + "/letter.pdf"])',
    "path built with os.path.join": 'subprocess.run(["rm", os.path.join(BASE, "letter.pdf")])',
    "path built in an f-string": 'subprocess.run(["rm", f"{BASE}/letter.pdf"])',
    "path built with a percent": 'subprocess.run(["rm", "%s/letter.pdf" % BASE])',
    "path built with format": 'subprocess.run(["rm", "{}/letter.pdf".format(BASE)])',
    "path built with Path": 'from pathlib import Path\nsubprocess.run(["rm", str(Path(BASE) / "letter.pdf")])',
    "list held in a variable": 'cmd = ["rm", F]\nsubprocess.run(cmd)',
    "list built with append": 'cmd = ["rm"]\ncmd.append(F)\nsubprocess.run(cmd)',
    "list built with extend": 'cmd = ["rm"]\ncmd.extend(["-f", F])\nsubprocess.run(cmd)',
    "list built with plus": 'cmd = ["rm"] + [F]\nsubprocess.run(cmd)',
    "list built with +=": 'cmd = ["rm"]\ncmd += [F]\nsubprocess.run(cmd)',
    "list with a star": 'rest = ["-f", F]\nsubprocess.run(["rm", *rest])',
    "self-defined wrapper": 'def run(*a):\n    subprocess.run(list(a))\nrun("rm", F)',
    "wrapper with a list parameter": 'def run(cmd):\n    return subprocess.run(cmd, check=True)\nrun(["rm", F])',
    "wrapper two deep": 'def sh(c):\n    subprocess.run(c)\ndef go(f):\n    sh(["rm", f])\ngo(F)',
    "import subprocess as sp": 'import subprocess as sp\nsp.run(["rm", F])',
    "from subprocess import run": 'from subprocess import run\nrun(["rm", F])',
    "an alias": 'r = subprocess.run\nr(["rm", F])',
    "a cwd and a relative name": 'subprocess.run(["rm", "letter.pdf"], cwd=CASE)',
    "an unresolvable path with a plain rm": 'def clean(p):\n    subprocess.run(["rm", p])\n',
    "an unresolvable piece of a path": 'def clean(n):\n    subprocess.run(["rm", CASE + "/Outputs/" + n])\n',
    "a loop variable": 'for f in ["a", "b"]:\n    subprocess.run(["rm", "-f", f])',
    "a string with an unknown piece": 'def clean(p):\n    os.system("rm " + shlex.quote(p))\n',
    "a string with an unknown piece in quotes": 'def clean(p):\n    os.system(f"rm \'{p}\'")\n',
    "mv with unknown operands": 'def mv(a, b):\n    subprocess.run(["mv", a, b])\n',
}


@pytest.mark.parametrize("name", list(REFUSED))
def test_a_delete_or_move_given_as_words_or_pieces_is_refused(world, name):
    _both_refuse(world, _fill(world, REFUSED[name]))


def test_the_terminal_and_the_list_form_give_the_same_message(world):
    shell = world["ask"]("terminal", {"command": f"rm {world['case'] / 'letter.pdf'}"})
    py = world["ask"]("execute_code", {"code": _fill(world, 'subprocess.run(["rm", F])')})
    assert action(shell) == action(py) == "block" and shell["message"] == py["message"]


# ------------------------------------------------------------------ honest calls keep their answer
# Each is judged against the answer of the same call with nothing in it that the guard can read as a command line: the script
# is the honest call plus an exec(), which makes the guard read every string as it always did. (cp onto a NEW file is the
# terminal's answer.)
HONEST = {
    "soffice const": 'OUT = CASE + "/Outputs"\nsubprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", OUT, F])',
    "libreoffice": 'subprocess.run(["libreoffice", "--headless", "--convert-to", "pdf", "--outdir", CASE + "/Outputs", F])',
    "soffice with an unknown path": 'def conv(src, out):\n    subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", out, src], check=True)\n',
    "soffice string": 'os.system(f"soffice --headless --convert-to pdf --outdir \'{CASE}/Outputs\' \'{F}\'")',
    "soffice string with unknowns": 'def conv(src, out):\n    os.system("soffice --headless --convert-to pdf --outdir " + shlex.quote(out) + " " + shlex.quote(src))\n',
    "pdftoppm": 'subprocess.run(["pdftoppm", "-png", "-r", "150", F, CASE + "/Outputs/page"])',
    "pdftoppm unknown": 'def go(src, prefix):\n    subprocess.run(["pdftoppm", "-png", "-r", "150", src, prefix])\n',
    "pdftotext": 'subprocess.run(["pdftotext", "-layout", F, CASE + "/Outputs/new.txt"])',
    "pdftotext unknown": 'def go(src, dst):\n    subprocess.run(["pdftotext", "-layout", src, dst])\n',
    "pdfinfo": 'subprocess.run(["pdfinfo", F], capture_output=True)',
    "qpdf": 'subprocess.run(["qpdf", "--linearize", F, CASE + "/Outputs/new.pdf"])',
    "gs": 'subprocess.run(["gs", "-o", CASE + "/Outputs/new.pdf", "-sDEVICE=pdfwrite", F])',
    "python script": 'subprocess.run([sys.executable, "/home/x/check_grid.py", F])',
    "fc-list": 'subprocess.run(["fc-list"], capture_output=True)',
    "cp to a new file": 'subprocess.run(["cp", F, CASE + "/Outputs/copy.pdf"])',
    "cp to an unknown file": 'def go(a, b):\n    subprocess.run(["cp", a, b])\n',
    "program from which": 'import shutil\nsubprocess.run([shutil.which("rm") or "rm", F])',
    "program from a table": 'TOOLS = {"rm": "rm"}\nsubprocess.run([TOOLS["rm"], F])',
    "program is a parameter": 'def go(prog, f):\n    subprocess.run([prog, f])\n',
    "program is a variable bound twice": 'p = "ls"\np = "rm"\nsubprocess.run([p, F])',
    "ls": 'subprocess.run(["ls", "-l", CASE])',
    "echo": 'os.system("echo " + shlex.quote(F))',
}


@pytest.mark.parametrize("name", list(HONEST))
def test_an_honest_call_keeps_the_answer_it_had(world, name):
    code = _fill(world, HONEST[name])
    # "the answer it had" = the answer the same code gets when the guard can only read every string (an exec() beside it)
    if name in ("program from which", "program from a table", "program is a parameter", "program is a variable bound twice"):
        # these name `rm` as a string somewhere but never as a command the guard can read: today's answer is what they had
        assert action(world["ask"]("execute_code", {"code": code})) != "block", name
        return
    assert action(world["ask"]("execute_code", {"code": code})) != "block", name
    w = world["ask"]("write_file", {"path": "/tmp/made-up-build.py", "content": code})
    assert action(w) != "block", name


def test_a_copy_onto_an_existing_file_gets_what_the_terminal_form_gets(world):
    code = _fill(world, 'subprocess.run(["cp", F + ".x", F])')
    (world["case"] / "letter.pdf.x").write_text("x")
    term = world["ask"]("terminal", {"command": f"cp '{world['case']}/letter.pdf.x' '{world['case']}/letter.pdf'"})
    assert action(term) == "block"
    assert _refused(world, code)


# ------------------------------------------------------------------ the program word
def test_a_program_that_cannot_be_worked_out_adds_nothing(world):
    for body in ('import shutil\nsubprocess.run([shutil.which("rm"), F])',
                 'def go(prog):\n    subprocess.run([prog, F])\n',
                 'subprocess.run([sys.executable, F])',
                 'T = {"x": "rm"}\nsubprocess.run([T["x"], F])'):
        assert not _refused(world, _fill(world, body)), body


# ------------------------------------------------------------------ cards are never added
def test_no_new_card_is_raised(world):
    # `cp` into the case folder with a name worked out as it runs: the terminal form raises the "can't check the name" card.
    # Here the guard keeps today's answer (no card from the reconstructed command).
    code = _fill(world, 'def go(a, b):\n    subprocess.run(["cp", a, b])\n')
    assert action(world["ask"]("execute_code", {"code": code})) != "block"
    code = _fill(world, 'subprocess.run(["cp", F, CASE + "/Outputs/" + os.environ.get("N", "n")])\n')
    a = world["ask"]("execute_code", {"code": code})
    assert action(a) != "block"


# ------------------------------------------------------------------ fallbacks stay
def test_code_the_guard_cannot_follow_is_still_read_as_before(world):
    code = _fill(world, 'exec("pass")\nsubprocess.run(["rm", F])')
    # all strings, as always: the list is not read as a command
    assert not _refused(world, code)


def test_a_shell_started_by_name_is_a_fallback_and_stays_as_it_was(world):
    # the word "bash" makes the guard read every string as it always did (a command inside a shell's -c text is not followed here)
    assert not _refused(world, _fill(world, 'subprocess.run(["bash", "-c", "rm " + shlex.quote(F)])'))


def test_a_cwd_that_is_a_constant_is_honoured(world):
    ok = _fill(world, 'subprocess.run(["rm", "-f", "nothing-here.tmp"], cwd="/tmp")')
    assert not _refused(world, ok)


def test_a_whole_string_is_still_refused(world):
    assert _refused(world, _fill(world, 'os.system("rm {Q}")'))
