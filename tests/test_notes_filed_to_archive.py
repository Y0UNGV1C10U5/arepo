"""Andy, 23 November 2026: "change hillside permissions so that it can clean up it's notes". The guard lets ONE kind of move
through: a plain `mv` of a note from the case folder's Notes/Inbox (or Notes/Outbox, once five minutes old) into its
Notes/Archive. Everything else it refuses today stays refused, and the refusals are compared with the guard as it was before
this change (git d9ddd1c). Made-up folders only."""
import importlib.util
import json
import os
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
GUARD = ROOT / "hermes" / "record_guard.py"
BEFORE = "d9ddd1c"          # the commit this change starts from: the guard as it answered before


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


core = _load("notes_filed_guard_under_test", GUARD)


@pytest.fixture(scope="module")
def before(tmp_path_factory):
    """The guard as it was before this change, or None when git can't give it."""
    r = subprocess.run(["git", "show", f"{BEFORE}:hermes/record_guard.py"], cwd=ROOT, capture_output=True, text=True)
    if r.returncode != 0:
        return None
    path = tmp_path_factory.mktemp("before") / "record_guard_before.py"
    path.write_text(r.stdout, encoding="utf-8")
    return _load("notes_filed_guard_before", path)


NOTE = "Made note v1.md"
LANE = "Strategy"


@pytest.fixture
def nw(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("HERMES_YOLO_MODE", raising=False)
    case = home / "CLL" / "Made Up Matter — 00XX000"
    for d in ("Outputs", "Inbox", "Notes/Inbox", "Notes/Outbox", "Notes/Archive", f"Lanes/{LANE}", "Lanes/Record and court"):
        (case / d).mkdir(parents=True)
    (case / "CASE.db").write_bytes(b"")
    (case / "Outputs" / "x.md").write_text("an output", encoding="utf-8")
    (case / "Outputs" / "keep.md").write_text("keep", encoding="utf-8")
    profile = home / ".hermes" / "profiles" / "case-profile"
    (profile / "skills").mkdir(parents=True)
    (profile / "config.yaml").write_text(
        "model:\n  default: x\napprovals:\n  mode: smart\n"
        f"mcp_servers:\n  arepo:\n    command: arepo\n    args: [plug, --db, {json.dumps(str(case / 'CASE.db'))}]\n", encoding="utf-8")
    log = profile / "logs" / "record_guard.log"
    settings = tmp_path / "guard.json"
    settings.write_text(json.dumps({
        "case_roots": [str(home / "CLL")], "profile_dir": str(profile), "state_dir": str(tmp_path / "state"), "log": str(log),
        "lanes": {"folder": str(case / "Lanes"), "record_lane": "Record and court", "may_propose": True,
                  "unknown": "no record changes"}}), encoding="utf-8")
    seq = iter(range(10_000))

    def ask(cmd, where="front", bypassed=False, guard=None, tool="terminal", args=None, workdir=True):
        chat = case if where == "front" else case / "Lanes" / LANE
        here = {"command": cmd} if args is None else args
        if workdir and tool == "terminal":
            here = {**here, "workdir": str(chat)}
        payload = {"hook_event_name": "pre_tool_call", "tool_name": tool, "tool_input": here, "session_id": f"s{next(seq)}",
                   "cwd": str(case), "approvals_bypassed": bypassed, "chat_folder": str(chat)}
        return (guard or core).respond(payload, settings)

    def log_lines():
        return [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []

    def note(where="Inbox", name=NOTE, old=True):
        p = case / "Notes" / where / name
        p.write_text("a note", encoding="utf-8")
        if where == "Outbox" and old:
            t = time.time() - 600
            os.utime(p, (t, t))
        return p

    return types.SimpleNamespace(home=home, case=case, ask=ask, log=log_lines, note=note, settings=settings, tmp=tmp_path,
                                 inbox=case / "Notes" / "Inbox", outbox=case / "Notes" / "Outbox",
                                 archive=case / "Notes" / "Archive")


def act(a):
    return a["action"] if a else "go"


WHERES = ["front", "lane"]
YOUNG = ("That note may not have been sent yet. A note in Notes/Outbox can be filed into Notes/Archive once it is five minutes old.")
HOW = "A read note is filed with: mv -n <the note in Notes/Inbox> <the case folder's Notes/Archive/>"
PREFIX = "Record guard: Nothing in the case folder is deleted, moved or overwritten."


def _filed(nw, cmd, where):
    a = nw.ask(cmd, where)
    assert a is None, (cmd, where, a)


def _refused(nw, before, cmd, where="front", note=None):
    """Refused now, and refused the same way by the guard before this change (when it can be had)."""
    a = nw.ask(cmd, where)
    assert a is not None and act(a) == "block", (cmd, a)
    if before is not None:
        b = nw.ask(cmd, where, guard=before)
        assert act(b) == "block", ("the guard before also refused", cmd, b)
        if note is None:
            assert a["message"].startswith(b["message"]), (cmd, a["message"], b["message"])
    return a


# ---------------------------------------------------------------- what is let through

@pytest.mark.parametrize("where", WHERES)
def test_an_inbox_note_goes_to_the_archive_folder(nw, where):
    n = nw.note()
    _filed(nw, f'mv "{n}" "{nw.archive}"', where)
    assert not (nw.archive / NOTE).exists()        # the guard only judges: nothing has run


@pytest.mark.parametrize("where", WHERES)
def test_a_trailing_slash_on_the_archive_folder(nw, where):
    n = nw.note()
    _filed(nw, f'mv "{n}" "{nw.archive}/"', where)


@pytest.mark.parametrize("where", WHERES)
def test_a_full_same_name_path(nw, where):
    n = nw.note()
    _filed(nw, f'mv "{n}" "{nw.archive / NOTE}"', where)


@pytest.mark.parametrize("where", WHERES)
def test_the_note_name_when_a_same_name_receipt_is_in_the_archive(nw, where):
    n = nw.note(name="x_v1.md")
    (nw.archive / "x_v1.md").write_text("receipt", encoding="utf-8")
    _filed(nw, f'mv -n "{n}" "{nw.archive / "x_v1_note.md"}"', where)
    # the same-name path is no longer free, so it is refused
    assert act(nw.ask(f'mv "{n}" "{nw.archive / "x_v1.md"}"', where)) == "block"
    assert act(nw.ask(f'mv "{n}" "{nw.archive}/"', where)) == "block"


@pytest.mark.parametrize("where", WHERES)
def test_the_note_name_keeps_a_name_with_no_extension_and_two_dots(nw, where):
    a, b = nw.note(name="README"), nw.note(name="a.b.md")
    _filed(nw, f'mv "{a}" "{nw.archive / "README_note"}"', where)
    _filed(nw, f'mv "{b}" "{nw.archive / "a.b_note.md"}"', where)


@pytest.mark.parametrize("where", WHERES)
@pytest.mark.parametrize("form", ["mv -n {n} {a}/", "mv -v {n} {a}/", "mv -nv {n} {a}/", "mv --no-clobber {n} {a}/",
                                  "mv --verbose {n} {a}/", "mv -- {n} {a}/", "mv -n -- {n} {a}/", "mv -t {a} {n}",
                                  "mv -t {a}/ {n}", "mv --target-directory={a} {n}", "mv --target-directory {a} {n}",
                                  "mv -n -t {a} -- {n}"])
def test_the_flags_that_are_allowed(nw, where, form):
    n = nw.note()
    cmd = form.format(n=f'"{n}"', a=f'"{nw.archive}"')
    _filed(nw, cmd, where)


@pytest.mark.parametrize("where", WHERES)
def test_two_notes_in_one_command(nw, where):
    a, b = nw.note(name="a.md"), nw.note(name="b.md")
    c = nw.note("Outbox", "c.md")
    _filed(nw, f'mv "{a}" "{b}" "{nw.archive}/"', where)
    _filed(nw, f'mv -t "{nw.archive}" "{a}" "{c}"', where)


@pytest.mark.parametrize("where", WHERES)
def test_relative_paths(nw, where):
    nw.note(name="r.md")
    nw.note("Outbox", "s.md")
    up = "" if where == "front" else "../../"
    _filed(nw, f"mv {up}Notes/Inbox/r.md {up}Notes/Archive/", where)
    _filed(nw, f"mv -n {up}Notes/Inbox/r.md {up}Notes/Outbox/../Archive/r_note.md", where)
    _filed(nw, f"mv {up}Notes/Outbox/s.md {up}Notes/Archive", where)
    _filed(nw, f"cd {up}Notes/Inbox && mv r.md ../Archive/", where)


@pytest.mark.parametrize("where", WHERES)
def test_an_outbox_note_older_than_five_minutes(nw, where):
    n = nw.note("Outbox", "old.md")
    _filed(nw, f'mv -n "{n}" "{nw.archive}/"', where)
    assert getattr(core, "OUTBOX_MIN_AGE_SECONDS", None) == 300


@pytest.mark.parametrize("where", WHERES)
def test_the_answer_is_the_same_when_approvals_are_bypassed(nw, where):
    n = nw.note()
    assert nw.ask(f'mv "{n}" "{nw.archive}/"', where, bypassed=True) is None
    y = nw.note("Outbox", "young.md", old=False)
    assert act(nw.ask(f'mv "{y}" "{nw.archive}/"', where, bypassed=True)) == "block"


def test_a_filed_move_is_let_and_logged(nw):
    n = nw.note()
    assert nw.ask(f'mv -n "{n}" "{nw.archive}/"') is None
    lines = nw.log()
    assert len(lines) == 1, lines
    assert lines[0]["answer"] == "let" and "a note filed into Notes/Archive" in lines[0]["why"], lines
    assert lines[0]["tool"] == "terminal" and "mv -n" in lines[0]["call"]


# ---------------------------------------------------------------- what stays refused

def test_the_destination_exists(nw, before):
    n = nw.note()
    (nw.archive / NOTE).write_text("a receipt", encoding="utf-8")
    for where in WHERES:
        _refused(nw, before, f'mv "{n}" "{nw.archive}/"', where)
        _refused(nw, before, f'mv -n "{n}" "{nw.archive / NOTE}"', where)
        _refused(nw, before, f'mv -t "{nw.archive}" "{n}"', where)


def test_another_new_name(nw, before):
    n = nw.note()
    for where in WHERES:
        _refused(nw, before, f'mv "{n}" "{nw.archive / "renamed.md"}"', where)
        _refused(nw, before, f'mv "{n}" "{nw.archive / "Made note v1_NOTE.md"}"', where)
        _refused(nw, before, f'mv "{n}" "{nw.archive / "Made note v1_note.txt"}"', where)
    a, b = nw.note(name="a.md"), nw.note(name="b.md")      # a full path for two sources is no folder
    _refused(nw, before, f'mv "{a}" "{b}" "{nw.archive / "a_note.md"}"')


def test_into_a_subfolder_of_the_archive(nw, before):
    n = nw.note()
    (nw.archive / "sub").mkdir()
    for where in WHERES:
        _refused(nw, before, f'mv "{n}" "{nw.archive}/sub/"', where)
        _refused(nw, before, f'mv "{n}" "{nw.archive}/sub"', where)
        _refused(nw, before, f'mv "{n}" "{nw.archive}/sub/{NOTE}"', where)
        _refused(nw, before, f'mv "{n}" "{nw.archive}/new/{NOTE}"', where)
        _refused(nw, before, f'mv -t "{nw.archive}/sub" "{n}"', where)


def test_a_source_in_a_subfolder_of_the_inbox_and_a_folder(nw, before):
    (nw.inbox / "sub").mkdir()
    (nw.inbox / "sub" / "deep.md").write_text("x", encoding="utf-8")
    (nw.inbox / "adir").mkdir()
    for where in WHERES:
        _refused(nw, before, f'mv "{nw.inbox}/sub/deep.md" "{nw.archive}/"', where)
        _refused(nw, before, f'mv "{nw.inbox}/adir" "{nw.archive}/"', where)
        _refused(nw, before, f'mv "{nw.inbox}/sub" "{nw.archive}/"', where)
        _refused(nw, before, f'mv "{nw.inbox}/missing.md" "{nw.archive}/"', where)


def test_a_symlink_source_and_a_symlinked_archive(nw, before):
    target = nw.case / "Outputs" / "keep.md"
    (nw.inbox / "link.md").symlink_to(target)
    (nw.inbox / "dirlink").symlink_to(nw.case / "Outputs")
    for where in WHERES:
        _refused(nw, before, f'mv "{nw.inbox}/link.md" "{nw.archive}/"', where)
        _refused(nw, before, f'mv "{nw.inbox}/dirlink" "{nw.archive}/"', where)
    # Notes/Archive is a link to a folder outside Notes
    n = nw.note()
    nw.archive.rmdir()
    elsewhere = nw.case / "Outputs" / "Elsewhere"
    elsewhere.mkdir()
    nw.archive.symlink_to(elsewhere)
    for where in WHERES:
        _refused(nw, before, f'mv "{n}" "{nw.archive}/"', where)
        _refused(nw, before, f'mv "{n}" "{nw.archive}/{NOTE}"', where)
        _refused(nw, before, f'mv -t "{nw.archive}" "{n}"', where)


def test_a_symlinked_inbox(nw, before):
    nw.inbox.rmdir()
    real = nw.case / "Outputs" / "RealInbox"
    real.mkdir()
    (real / NOTE).write_text("x", encoding="utf-8")
    nw.inbox.symlink_to(real)
    for where in WHERES:
        _refused(nw, before, f'mv "{nw.inbox}/{NOTE}" "{nw.archive}/"', where)


def test_dot_dot_in_the_source_or_the_destination(nw, before):
    n = nw.note()
    for where in WHERES:
        _refused(nw, before, f'mv "{nw.case}/Notes/Inbox/../../Outputs/x.md" "{nw.archive}/"', where)
        _refused(nw, before, f'mv "{n}" "{nw.case}/Notes/Archive/../../Outputs/"', where)
        _refused(nw, before, f'mv "{n}" "{nw.case}/Notes/Archive/../Inbox/"', where)
        _refused(nw, before, f'mv "{nw.case}/Notes/Archive/../Inbox/{NOTE}" "{nw.case}/Notes/Archive/../Outputs/"', where)
        _refused(nw, before, f'mv "{n}" "{nw.case}/Notes/Archive/sub/../../../Outputs/{NOTE}"', where)


def test_a_dot_dot_through_a_link_is_not_read_as_plain(nw, before):
    (nw.case / "Outputs" / "hop").symlink_to(nw.case / "Notes" / "Inbox" / ".." / "..", target_is_directory=True)
    n = nw.note()
    for where in WHERES:
        a = nw.ask(f'mv "{nw.case}/Outputs/hop/../Notes/Inbox/{NOTE}" "{nw.archive}/"', where)
        assert act(a) == "block", a


def test_a_source_that_is_elsewhere_in_the_case_folder(nw, before):
    for where in WHERES:
        _refused(nw, before, f'mv "{nw.case}/Outputs/x.md" "{nw.archive}/"', where)
        _refused(nw, before, f'mv "{nw.case}/Inbox/x.md" "{nw.archive}/"', where)
        _refused(nw, before, f'mv "{nw.case}/CASE.db" "{nw.archive}/"', where)


def test_the_archive_inbox_outbox_and_outputs_other_ways(nw, before):
    (nw.archive / "done.md").write_text("receipt", encoding="utf-8")
    n, o = nw.note(), nw.note("Outbox", "o.md")
    for where in WHERES:
        _refused(nw, before, f'mv "{nw.archive}/done.md" "{nw.inbox}/"', where)                # Archive -> Inbox
        _refused(nw, before, f'mv "{nw.archive}/done.md" "{nw.outbox}/"', where)               # Archive -> Outbox
        _refused(nw, before, f'mv "{nw.archive}/done.md" "{nw.case}/Outputs/"', where)         # Archive -> Outputs
        _refused(nw, before, f'mv "{nw.archive}/done.md" /tmp/', where)                        # Archive -> outside
        _refused(nw, before, f'mv "{nw.archive}/done.md" "{nw.archive}/again.md"', where)      # a rename inside Archive
        _refused(nw, before, f'mv "{n}" "{nw.outbox}/"', where)                                # Inbox -> Outbox
        _refused(nw, before, f'mv "{o}" "{nw.inbox}/"', where)                                 # Outbox -> Inbox
        _refused(nw, before, f'mv "{n}" "{nw.case}/Outputs/"', where)                          # Inbox -> Outputs
        _refused(nw, before, f'mv "{n}" "{nw.inbox}/renamed.md"', where)                       # a rename inside Inbox
        _refused(nw, before, f'mv "{n}" /tmp/', where)                                         # Inbox -> outside


def test_a_glob_a_variable_a_substitution_a_brace_and_a_tilde(nw, before):
    n = nw.note()
    for where in WHERES:
        for cmd in (f'mv "{nw.inbox}"/* "{nw.archive}/"', f"mv {nw.inbox}/Made* {nw.archive}/",
                    f"mv {nw.inbox}/?ade* {nw.archive}/", f"mv {nw.inbox}/[M]ade* {nw.archive}/",
                    f'N="{n}"; mv $N "{nw.archive}/"', f'mv "${{N}}" "{nw.archive}/"',
                    f'mv "{n}" "$A"/', f'mv "$(echo {n})" "{nw.archive}/"', f'mv `echo "{n}"` "{nw.archive}/"',
                    f'mv {nw.inbox}/{{a,b}}.md "{nw.archive}/"', f'mv "{n}" ~/x/', f'mv ~/x/{NOTE} "{nw.archive}/"',
                    f'mv "{n}" "$(echo {nw.archive})/"'):
            a = nw.ask(cmd, where)
            if before is not None:
                assert act(nw.ask(cmd, where, guard=before)) == act(a), cmd
        for cmd in (f'mv "{nw.inbox}"/* "{nw.archive}/"', f'mv "{n}" "$A"/', f'mv $N "{nw.archive}/"',
                    f'mv "$(echo {n})" "{nw.archive}/"', f'mv {nw.inbox}/{{a,b}}.md "{nw.archive}/"'):
            assert act(nw.ask(cmd, where)) in ("block", "approve"), cmd


def test_the_other_flags(nw, before):
    n = nw.note()
    for where in WHERES:
        for flags in ("-f", "-b", "--backup", "--backup=numbered", "-S .bak", "--suffix=.bak", "-u", "--update", "-T",
                      "--no-target-directory", "-i", "--force", "-fn", "-nf", "-vf", "-Z", "--strip-trailing-slashes", "-nT",
                      "--no-clob", "--target=x"):
            _refused(nw, before, f'mv {flags} "{n}" "{nw.archive}/"', where)
        _refused(nw, before, f'mv -T "{n}" "{nw.archive / NOTE}"', where)
        _refused(nw, before, f'mv -t "{nw.archive}" -t "{nw.case}/Outputs" "{n}"', where)


def test_two_sources_landing_on_one_name(nw, before):
    a = nw.note("Inbox", "same.md")
    b = nw.note("Outbox", "same.md")
    for where in WHERES:
        _refused(nw, before, f'mv "{a}" "{b}" "{nw.archive}/"', where)
        _refused(nw, before, f'mv -t "{nw.archive}" "{a}" "{b}"', where)
        _refused(nw, before, f'mv "{a}" "{a}" "{nw.archive}/"', where)
        _refused(nw, before, f'mv "{a}" "{nw.archive}/"; mv "{b}" "{nw.archive}/"', where)       # one name, two commands
        _refused(nw, before, f'mv "{a}" "{nw.archive}/" && mv -n "{b}" "{nw.archive}/same.md"', where)
        _refused(nw, before, f'echo x > "{nw.archive}/same.md"; mv "{a}" "{nw.archive}/same.md"', where)


@pytest.mark.parametrize("where", WHERES)
def test_a_young_outbox_note_is_refused_with_its_own_sentence(nw, before, where):
    y = nw.note("Outbox", "young.md", old=False)
    for cmd in (f'mv "{y}" "{nw.archive}/"', f'mv -n "{y}" "{nw.archive}/young.md"', f'mv -t "{nw.archive}" "{y}"'):
        a = nw.ask(cmd, where)
        assert act(a) == "block", a
        assert a["message"] == "Record guard: " + YOUNG
        assert act(nw.ask(cmd, where, guard=before)) == "block" if before else True
    # one old note and one young one: the whole command waits
    o = nw.note("Outbox", "old.md")
    a = nw.ask(f'mv "{o}" "{y}" "{nw.archive}/"', where)
    assert a["message"] == "Record guard: " + YOUNG
    # a note whose time is ahead of now counts as young
    t = time.time() + 3600
    os.utime(y, (t, t))
    assert nw.ask(f'mv "{y}" "{nw.archive}/"', where)["message"] == "Record guard: " + YOUNG
    # exactly five minutes old and a little over: let through
    t = time.time() - 302
    os.utime(y, (t, t))
    assert nw.ask(f'mv "{y}" "{nw.archive}/"', where) is None


def test_a_young_note_is_only_said_when_the_rest_is_eligible(nw, before):
    y = nw.note("Outbox", "young.md", old=False)
    a = nw.ask(f'mv -f "{y}" "{nw.archive}/"')
    assert act(a) == "block" and a["message"].startswith(PREFIX) and YOUNG not in a["message"]
    a = nw.ask(f'mv "{y}" "{nw.case}/Outputs/"')
    assert act(a) == "block" and YOUNG not in a["message"]


def test_other_parts_of_the_command_are_judged_as_before(nw, before):
    n = nw.note()
    (nw.archive / "done.md").write_text("receipt", encoding="utf-8")
    for where in WHERES:
        for cmd in (f'mv "{n}" "{nw.archive}/" && rm "{nw.case}/Outputs/keep.md"',
                    f'mv "{n}" "{nw.archive}/"; mv "{nw.archive}/done.md" "{nw.case}/Outputs/"',
                    f'mv "{n}" "{nw.archive}/" && mv "{nw.case}/Outputs/x.md" "{nw.case}/Outputs/y.md"',
                    f'rm "{nw.case}/Outputs/keep.md" && mv "{n}" "{nw.archive}/"',
                    f'mv "{n}" "{nw.archive}/" ; echo x > "{nw.case}/Outputs/keep.md"',
                    f'mv "{n}" "{nw.archive}/" ; cp /tmp/x "{nw.case}/Outputs/keep.md"'):
            _refused(nw, before, cmd, where)


def test_bash_c_a_pipe_into_sh_and_wrappers_keep_todays_answer(nw, before):
    n = nw.note()
    if before is None:
        pytest.skip("the guard before this change isn't available")
    for where in WHERES:
        for cmd in (f'bash -c \'mv "{n}" "{nw.archive}/"\'', f'sh -c "mv \'{n}\' \'{nw.archive}/\'"',
                    f'echo mv "{n}" "{nw.archive}/" | sh', f'sudo mv "{n}" "{nw.archive}/"', f'env mv "{n}" "{nw.archive}/"',
                    f'xargs mv -t "{nw.archive}" <<< "{n}"', f'eval mv "{n}" "{nw.archive}/"',
                    f'time mv "{n}" "{nw.archive}/"', f'command mv "{n}" "{nw.archive}/"', f'alias mv="mv -f"; mv "{n}" "{nw.archive}/"',
                    f'/bin/mv "{n}" "{nw.archive}/"', f'find "{nw.inbox}" -name "*.md" -exec mv {{}} "{nw.archive}/" \\;',
                    f'cat <<EOF | sh\nmv "{n}" "{nw.archive}/"\nEOF'):
            a, b = nw.ask(cmd, where), nw.ask(cmd, where, guard=before)
            assert act(a) == act(b), (cmd, a, b)
            if b is not None:
                assert a["message"].startswith(b["message"].split(" Save your work")[0]), (cmd, a, b)


def test_rm_cp_then_rm_and_gio_of_a_note(nw, before):
    n = nw.note()
    for where in WHERES:
        for cmd in (f'rm "{n}"', f'rm -f "{n}"', f'cp "{n}" "{nw.archive}/" && rm "{n}"', f'cp "{n}" "{nw.archive}/"; rm -f "{n}"',
                    f'gio trash "{n}"', f'unlink "{n}"', f'truncate -s 0 "{n}"', f'echo x > "{n}"', f'ln -sf "{n}" "{nw.archive}/"',
                    f'rsync --remove-source-files "{n}" "{nw.archive}/"', f'mv "{n}" "{nw.archive}/" && rm "{nw.archive}/{NOTE}"'):
            a = nw.ask(cmd, where)
            b = nw.ask(cmd, where, guard=before) if before else a
            assert act(a) == act(b), (cmd, a, b)
        _refused(nw, before, f'rm "{n}"', where)
        _refused(nw, before, f'cp "{n}" "{nw.archive}/" && rm "{n}"', where)


def test_the_python_forms_keep_todays_answer(nw, before):
    n = nw.note()
    if before is None:
        pytest.skip("the guard before this change isn't available")
    codes = [f'import shutil\nshutil.move({str(n)!r}, {str(nw.archive) + "/"!r})',
             f'import os\nos.rename({str(n)!r}, {str(nw.archive / NOTE)!r})',
             f'import os\nos.replace({str(n)!r}, {str(nw.archive / NOTE)!r})',
             f'import subprocess\nsubprocess.run(["mv", "-n", {str(n)!r}, {str(nw.archive) + "/"!r}])',
             f'import subprocess\nsubprocess.run("mv -n \'{n}\' \'{nw.archive}/\'", shell=True)',
             f'from pathlib import Path\nPath({str(n)!r}).rename({str(nw.archive / NOTE)!r})']
    for where in WHERES:
        for code in codes:
            for tool, args in (("execute_code", {"code": code}), ("terminal", {"command": f"python3 - <<'PY'\n{code}\nPY"}),
                               ("terminal", {"command": f"python3 -c {json_q(code)}"})):
                a = nw.ask(None, where, tool=tool, args=args)
                b = nw.ask(None, where, tool=tool, args=args, guard=before)
                if '["mv"' in code and act(b) != "block":
                    # The guard before this change let a move written as a list of words through (the hole closed the same
                    # day: a list is now judged like the terminal command). Filing a note is a terminal mv only, so the
                    # Python list form is refused, never let through as a filed note.
                    assert act(a) == "block" and "a note filed" not in json.dumps(a), (code, a, b)
                    continue
                assert act(a) == act(b) and (a or {}).get("message") == (b or {}).get("message"), (code, a, b)
        assert act(nw.ask(None, where, tool="execute_code", args={"code": codes[0]})) == "block"


def json_q(text):
    import shlex
    return shlex.quote(text)


def test_a_source_name_beginning_with_a_dash(nw, before):
    """Today the guard reads a word starting with - as an option, not a file, so `mv -- -odd.md ...` is let by (an old gap, left
    as it is). The new rule must not be the thing that lets it by, and must not log a filed note."""
    nw.note(name="-odd.md")
    for where in WHERES:
        for cmd in (f'cd "{nw.inbox}" && mv -- -odd.md ../Archive/', f'cd "{nw.inbox}" && mv -n -- -odd.md "{nw.archive}/"',
                    f'cd "{nw.inbox}" && mv -t ../Archive -- -odd.md'):
            a = nw.ask(cmd, where)
            if before is not None:
                assert act(a) == act(nw.ask(cmd, where, guard=before)), cmd
    assert not [l for l in nw.log() if "a note filed" in l["why"]]


def test_a_source_that_is_not_there_or_is_a_fifo_or_the_dest_is_a_file_that_was_a_dangling_link(nw, before):
    for where in WHERES:
        _refused(nw, before, f'mv "{nw.inbox}/ghost.md" "{nw.archive}/"', where)
    n = nw.note()
    (nw.archive / NOTE).symlink_to(nw.case / "Outputs" / "nowhere")      # a dangling link is still something there
    for where in WHERES:
        _refused(nw, before, f'mv "{n}" "{nw.archive}/"', where)


def test_the_refusal_of_a_move_out_of_notes_says_how_a_note_is_filed(nw, before):
    n = nw.note()
    (nw.archive / "done.md").write_text("receipt", encoding="utf-8")
    sentence = HOW
    for where in WHERES:
        for cmd in (f'mv "{n}" "{nw.case}/Outputs/"', f'mv -f "{n}" "{nw.archive}/"', f'mv "{nw.archive}/done.md" "{nw.inbox}/"'):
            a = nw.ask(cmd, where)
            assert act(a) == "block"
            assert a["message"] == "Record guard: " + core._KEEP + " " + sentence, a
        # a source that is not under Notes gets today's words, unchanged
        a = nw.ask(f'mv "{nw.case}/Outputs/x.md" "{nw.case}/Outputs/z.md"', where)
        assert a["message"] == "Record guard: " + core._KEEP
        # a block that is not about a move stays as it was
        a = nw.ask(f'rm "{n}"', where)
        assert a["message"] == "Record guard: " + core._KEEP


def test_the_keep_sentence_is_unchanged(nw):
    assert core._KEEP == ("Nothing in the case folder is deleted, moved or overwritten. Save your work as a new file "
                          "(a new name, or a new version in the drafts lane) instead.")


def test_a_case_folder_that_is_itself_a_case_root(nw):
    """The live settings name a case folder itself as a root (not only a folder that holds case folders)."""
    own = nw.tmp / "Library" / "Hawkins Matter — 25STCV236"
    for d in ("Notes/Inbox", "Notes/Outbox", "Notes/Archive"):
        (own / d).mkdir(parents=True)
    (own / "Notes" / "Inbox" / "n.md").write_text("x", encoding="utf-8")
    raw = json.loads(nw.settings.read_text(encoding="utf-8"))
    raw["case_roots"].append(str(own))
    nw.settings.write_text(json.dumps(raw), encoding="utf-8")
    payload = {"hook_event_name": "pre_tool_call", "tool_name": "terminal", "session_id": "q1", "cwd": str(own),
               "tool_input": {"command": f'mv -n "{own}/Notes/Inbox/n.md" "{own}/Notes/Archive/"', "workdir": str(own)},
               "approvals_bypassed": False, "chat_folder": str(own)}
    assert core.respond(payload, nw.settings) is None


def test_a_folder_called_notes_outside_a_case_folder_is_not_one(nw, before):
    stray = nw.tmp / "elsewhere" / "Notes"
    (stray / "Inbox").mkdir(parents=True)
    (stray / "Archive").mkdir()
    (stray / "Inbox" / "n.md").write_text("x", encoding="utf-8")
    a = nw.ask(f'mv "{stray}/Inbox/n.md" "{stray}/Archive/"')
    assert act(a) == "go"           # outside the case folder, as before: not the guard's business
    b = nw.ask(f'mv "{stray}/Inbox/n.md" "{stray}/Archive/"', guard=before) if before else a
    assert act(b) == "go"
    # and a case folder's Notes with a different case's Archive is no pair
    other = nw.home / "CLL" / "Other Matter — 00YY000"
    (other / "Notes" / "Archive").mkdir(parents=True)
    n = nw.note()
    _refused(nw, before, f'mv "{n}" "{other}/Notes/Archive/"')
    assert act(nw.ask(f'mv "{n}" "{nw.case}/Lanes/{LANE}/"')) == "block"
