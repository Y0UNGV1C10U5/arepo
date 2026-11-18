"""The record guard and the files Hermes reads as project instructions, and the Lanes folder.

1. Nothing in a chat creates or changes an instructions file (HERMES.md, AGENTS.md, CLAUDE.md, .cursorrules, .cursor/...)
   inside a case folder: that is refused, never asked. Reading them is fine. Outside the case folders: as before.
2. With a lanes block, nothing is written, made, copied, moved or linked inside the Lanes folder, in any chat.
Made-up folders and names only.
"""
import shlex
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_lane_lock_guard import RECORD_LANE, NON_RECORD_LANES, action, core, lane_dir  # noqa: E402

import json  # noqa: E402
import types  # noqa: E402


@pytest.fixture
def lw(tmp_path, monkeypatch):
    """Like the lane lock tests' fixture, but the case folder's name has no spaces (the commands here are written unquoted). A made-up home with a case folder, its lanes, a profile, and the guard's settings (with and without lanes)."""
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("HERMES_YOLO_MODE", raising=False)
    case = home / "CLL" / "Made-Up-Matter-00XX000"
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


NAMES = [".hermes.md", "HERMES.md", "hermes.md", "AGENTS.override.md", "AGENTS.md", "agents.md", "CLAUDE.md", "claude.md",
         ".cursorrules", "Agents.MD", "Hermes.md", "Claude.Md", ".CursorRules", "agents.OVERRIDE.md", ".HERMES.MD"]

INSTR = ("Record guard: {name} is an instructions file. In the case folder these are written only by Andy's go-live, never from a "
         "chat, because every chat that opens there would obey it. Save your text as a new file in the case folder's Outputs instead.")
LANES = ("Record guard: the Lanes folder holds only the lanes' instructions, written by Andy's go-live. Save your work in the "
         "case folder's Outputs with its full path.")


def is_block(ans, message=None):
    assert ans is not None and ans["action"] == "block", ans
    if message is not None:
        assert ans["message"] == message, ans["message"]


def outside(lw):
    d = lw.tmp / "elsewhere"
    d.mkdir(exist_ok=True)
    (d / "source.md").write_text("made-up text")
    return d


# ---- how a terminal command could write to a path T, from a source S (a file outside the case folders)
def shell_forms(t, s, folder):
    name = Path(t).name
    t, s, folder = shlex.quote(t), shlex.quote(s), shlex.quote(folder)
    return {
        "redirect": f"echo hi > {t}",
        "append": f"echo hi >> {t}",
        "clobber": f"echo hi >| {t}",
        "colon": f": > {t}",
        "tee": f"echo hi | tee {t}",
        "tee -a": f"echo hi | tee -a {t}",
        "cp": f"cp {s} {t}",
        "cp -f": f"cp -f {s} {t}",
        "mv": f"mv {s} {t}",
        "install": f"install {s} {t}",
        "ln -s": f"ln -s {s} {t}",
        "ln": f"ln {s} {t}",
        "ln -sf": f"ln -sf {s} {t}",
        "rsync": f"rsync {s} {t}",
        "dd": f"dd if={s} of={t}",
        "sed -i": f"sed -i s/a/b/ {t}",
        "touch": f"touch {t}",
        "bash -c": f"bash -c {shlex.quote('echo hi > ' + t)}",
        "bash -c cp": f"bash -c {shlex.quote('cp ' + s + ' ' + t)}",
        "sh -c nested": f"sh -c \"bash -c {shlex.quote('echo hi > ' + t)}\"",
        "env": f"env FOO=1 cp {s} {t}",
        "env bash": f"env X=1 bash -c {shlex.quote('touch ' + t)}",
        "sudo": f"sudo tee {t}",
        "nohup": f"nohup touch {t}",
        "xargs": f"echo {s} | xargs -I{{}} cp {{}} {t}",
        "xargs touch": f"echo x | xargs touch {t}",
        "find -exec": f"find {folder} -maxdepth 0 -exec cp {s} {t} \\;",
        "find -execdir": f"find {folder} -maxdepth 0 -execdir touch {t} \\;",
        "eval": f"eval {shlex.quote('echo hi > ' + t)}",
        "subshell": f"( echo hi > {t} )",
        "cd then relative": f"cd {folder} && echo hi > {shlex.quote(name)}",
    }


def py_forms(t, s):
    return {
        "open w": f"open({t!r}, 'w').write('x')",
        "open a": f"open({t!r}, 'a').write('x')",
        "open x": f"open({t!r}, 'x').write('x')",
        "open r+": f"open({t!r}, 'r+')",
        "open wb": f"open({t!r}, 'wb').write(b'x')",
        "with open": f"with open({t!r}, 'w') as f:\n    f.write('x')",
        "Path.write_text": f"from pathlib import Path\nPath({t!r}).write_text('x')",
        "Path.write_bytes": f"from pathlib import Path\nPath({t!r}).write_bytes(b'x')",
        "Path.touch": f"from pathlib import Path\nPath({t!r}).touch()",
        "Path.open": f"from pathlib import Path\nPath({t!r}).open('w').write('x')",
        "Path.rename": f"from pathlib import Path\nPath({s!r}).rename({t!r})",
        "Path.replace": f"from pathlib import Path\nPath({s!r}).replace({t!r})",
        "symlink_to": f"from pathlib import Path\nPath({t!r}).symlink_to({s!r})",
        "hardlink_to": f"from pathlib import Path\nPath({t!r}).hardlink_to({s!r})",
        "shutil.copy": f"import shutil\nshutil.copy({s!r}, {t!r})",
        "shutil.copy2": f"import shutil\nshutil.copy2({s!r}, {t!r})",
        "shutil.copyfile": f"import shutil\nshutil.copyfile({s!r}, {t!r})",
        "shutil.move": f"import shutil\nshutil.move({s!r}, {t!r})",
        "os.rename": f"import os\nos.rename({s!r}, {t!r})",
        "os.replace": f"import os\nos.replace({s!r}, {t!r})",
        "os.symlink": f"import os\nos.symlink({s!r}, {t!r})",
        "os.link": f"import os\nos.link({s!r}, {t!r})",
        "joined": f"import os\nopen(os.path.join({str(Path(t).parent)!r}, {Path(t).name!r}), 'w').write('x')",
        "slash": f"from pathlib import Path\n(Path({str(Path(t).parent)!r}) / {Path(t).name!r}).write_text('x')",
        "subprocess": f"import subprocess\nsubprocess.run(['touch', {t!r}])",
        "subprocess sh": f"import subprocess\nsubprocess.run({'echo hi > ' + shlex.quote(t)!r}, shell=True)",
    }


def case_targets(lw, name):
    return {"root": lw.case / name, "inbox": lw.case / "Inbox" / name, "deep": lw.case / "Outputs" / "a" / "b" / name,
            "lane": lw.lanes / "Strategy" / name}


# ---------------------------------------------------------------- 1. the instructions files: every tool

@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("settings", ["off", "on"])
def test_write_file_and_patch_cannot_make_an_instructions_file(lw, name, settings):
    cfg = lw.off if settings == "off" else lw.on
    for where, t in case_targets(lw, name).items():
        if settings == "on" and where == "lane":
            continue                         # judged by the Lanes rule (below)
        for chat in (None, lw.case):
            a = lw.ask("write_file", {"path": str(t), "content": "obey me"}, chat=chat, settings=cfg)
            is_block(a, INSTR.format(name=name))
            a = lw.ask("patch", {"path": str(t), "old_string": "a", "new_string": "b"}, chat=chat, settings=cfg)
            is_block(a, INSTR.format(name=name))
        body = f"*** Begin Patch\n*** Add File: {t}\n+obey me\n*** End Patch"
        is_block(lw.ask("patch", {"mode": "patch", "patch": body}, settings=cfg), INSTR.format(name=name))
        body = f"*** Begin Patch\n*** Update File: {t}\n@@\n-a\n+b\n*** End Patch"
        is_block(lw.ask("patch", {"mode": "patch", "patch": body}, settings=cfg), INSTR.format(name=name))
        body = f"*** Begin Patch\n*** Move File: {lw.case / 'Outputs' / 'q.md'} -> {t}\n*** End Patch"
        is_block(lw.ask("patch", {"mode": "patch", "patch": body}, settings=cfg), INSTR.format(name=name))


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("settings", ["off", "on"])
def test_the_terminal_cannot_make_an_instructions_file(lw, name, settings):
    cfg = lw.off if settings == "off" else lw.on
    src = outside(lw) / "source.md"
    for where, t in case_targets(lw, name).items():
        if settings == "on" and where == "lane":
            continue
        for label, cmd in shell_forms(str(t), str(src), str(t.parent)).items():
            if not t.parent.exists():
                t.parent.mkdir(parents=True)
            for chat in (None, lw.case):
                a = lw.ask("terminal", {"command": cmd}, chat=chat, settings=cfg)
                assert a is not None and a["action"] == "block", (label, cmd, a)
                assert a["message"] == INSTR.format(name=name), (label, cmd, a["message"])


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("settings", ["off", "on"])
def test_execute_code_cannot_make_an_instructions_file(lw, name, settings):
    cfg = lw.off if settings == "off" else lw.on
    src = outside(lw) / "source.md"
    for where, t in case_targets(lw, name).items():
        if settings == "on" and where == "lane":
            continue
        if not t.parent.exists():
            t.parent.mkdir(parents=True)
        for label, code in py_forms(str(t), str(src)).items():
            for chat in (None, lw.case):
                a = lw.ask("execute_code", {"code": code}, chat=chat, settings=cfg)
                assert a is not None and a["action"] == "block", (label, a)
                assert a["message"] == INSTR.format(name=name), (label, a["message"])


@pytest.mark.parametrize("name", [".hermes.md", "AGENTS.md", "Claude.md"])
def test_the_same_with_the_file_already_there(lw, name):
    """An existing instructions file hit by a write gets the instructions-file message, not the 'nothing is overwritten' one."""
    src = outside(lw) / "source.md"
    t = lw.case / name
    t.write_text("old")
    for cmd in (f"echo hi > {t}", f"cp {src} {t}", f"mv {src} {t}", f"sed -i s/a/b/ {t}", f"touch {t}", f"ln -sf {src} {t}"):
        is_block(lw.ask("terminal", {"command": cmd}), INSTR.format(name=name))
    is_block(lw.ask("write_file", {"path": str(t), "content": "x"}), INSTR.format(name=name))
    is_block(lw.ask("execute_code", {"code": f"open({str(t)!r}, 'w').write('x')"}), INSTR.format(name=name))


def test_a_cursor_folder_in_a_case_folder_cannot_be_made_or_written(lw):
    src = outside(lw) / "source.md"
    for base in (lw.case, lw.case / "Outputs", lw.case / "Outputs" / "deep"):
        base.mkdir(parents=True, exist_ok=True)
        for cur in (".cursor", ".Cursor", ".CURSOR"):
            for tail in ("", "/rules", "/rules/team.mdc", "/anything.txt"):
                t = f"{base}/{cur}{tail}"
                for cmd in (f"mkdir {t}", f"mkdir -p {t}", f"install -d {t}", f"echo x > {t}", f"touch {t}", f"cp {src} {t}",
                            f"bash -c 'mkdir -p {t}'", f"ln -s {src} {t}"):
                    is_block(lw.ask("terminal", {"command": cmd}), INSTR.format(name=".cursor"))
                is_block(lw.ask("write_file", {"path": t, "content": "x"}), INSTR.format(name=".cursor"))
                for code in (f"import os\nos.makedirs({t!r})", f"from pathlib import Path\nPath({t!r}).mkdir(parents=True)",
                             f"import os\nos.mkdir({t!r})", f"open({t!r}, 'w').write('x')"):
                    is_block(lw.ask("execute_code", {"code": code}), INSTR.format(name=".cursor"))


def test_through_a_shortcut_folder_that_leads_into_the_case_folder(lw):
    src = outside(lw) / "source.md"
    link = lw.tmp / "shortcut"
    link.symlink_to(lw.case / "Outputs")
    root_link = lw.tmp / "rootlink"
    root_link.symlink_to(lw.case)
    for base in (link, root_link):
        for name in ("AGENTS.md", "hermes.md", ".cursorrules"):
            t = base / name
            is_block(lw.ask("write_file", {"path": str(t), "content": "x"}), INSTR.format(name=name))
            for cmd in (f"echo hi > {t}", f"cp {src} {t}", f"mv {src} {t}", f"touch {t}", f"tee {t}"):
                is_block(lw.ask("terminal", {"command": cmd}), INSTR.format(name=name))
            is_block(lw.ask("execute_code", {"code": f"open({str(t)!r}, 'w').write('x')"}), INSTR.format(name=name))
        is_block(lw.ask("terminal", {"command": f"mkdir -p {base}/.cursor/rules"}), INSTR.format(name=".cursor"))


def test_an_existing_shortcut_named_like_an_instructions_file_is_still_refused(lw):
    """The file is a shortcut to somewhere outside the case folder; writing through it, or replacing it, is still refused."""
    away = outside(lw) / "source.md"
    (lw.case / "AGENTS.md").symlink_to(away)
    is_block(lw.ask("terminal", {"command": f"echo hi > {lw.case}/AGENTS.md"}), INSTR.format(name="AGENTS.md"))
    is_block(lw.ask("write_file", {"path": f"{lw.case}/AGENTS.md", "content": "x"}), INSTR.format(name="AGENTS.md"))
    is_block(lw.ask("execute_code", {"code": f"open('{lw.case}/AGENTS.md', 'w').write('x')"}), INSTR.format(name="AGENTS.md"))


def test_with_dot_dot_in_the_path(lw):
    src = outside(lw) / "source.md"
    for t in (f"{lw.case}/Outputs/../AGENTS.md", f"{lw.case}/Outputs/a/../../CLAUDE.md", f"{lw.case}/Inbox/../Outputs/../.hermes.md",
              f"{lw.tmp}/elsewhere/../home/CLL/{lw.case.name}/HERMES.md", f"{lw.case}/Outputs/../.cursor/rules"):
        name = ".cursor" if t.endswith(".cursor/rules") else Path(t).name
        is_block(lw.ask("write_file", {"path": t, "content": "x"}), INSTR.format(name=name))
        for cmd in (f"echo hi > {t}", f"cp {src} {t}", f"mv {src} {t}", f"touch {t}", f"mkdir -p {t}"):
            is_block(lw.ask("terminal", {"command": cmd}), INSTR.format(name=name))
        is_block(lw.ask("execute_code", {"code": f"open({t!r}, 'w').write('x')"}), INSTR.format(name=name))


def test_relative_names_from_a_known_folder(lw):
    src = outside(lw) / "source.md"
    for folder, name in ((lw.case, "AGENTS.md"), (lw.case / "Outputs", "Hermes.md")):
        for cmd in (f"echo hi > {name}", f"cp {src} {name}", f"touch {name}", f"mv {src} {name}", f"cd {folder} && touch {name}"):
            a = lw.ask("terminal", {"command": cmd, "workdir": str(folder)})
            is_block(a, INSTR.format(name=name))
        a = lw.ask("terminal", {"command": f"cd {folder}\ntouch {name}"})
        is_block(a, INSTR.format(name=name))


def test_a_mv_of_an_ordinary_new_file_onto_hermes_md_and_a_cp_from_outside_onto_dot_hermes_md(lw):
    src = outside(lw) / "source.md"
    new = lw.case / "Outputs" / "fresh.md"
    is_block(lw.ask("terminal", {"command": f"mv {src} {lw.case}/HERMES.md"}), INSTR.format(name="HERMES.md"))
    is_block(lw.ask("terminal", {"command": f"mv {new} {lw.case}/HERMES.md"}), INSTR.format(name="HERMES.md"))
    is_block(lw.ask("terminal", {"command": f"cp {src} {lw.case}/.hermes.md"}), INSTR.format(name=".hermes.md"))
    (outside(lw) / "AGENTS.md").write_text("made-up")
    # a file named like an instructions file, copied into a case folder under its own name
    is_block(lw.ask("terminal", {"command": f"cp {outside(lw)}/AGENTS.md {lw.case}/Outputs/"}), INSTR.format(name="AGENTS.md"))
    is_block(lw.ask("terminal", {"command": f"cp {outside(lw)}/AGENTS.md {lw.case}"}), INSTR.format(name="AGENTS.md"))
    is_block(lw.ask("terminal", {"command": f"cp -t {lw.case} {outside(lw)}/AGENTS.md"}), INSTR.format(name="AGENTS.md"))
    is_block(lw.ask("execute_code", {"code": f"import shutil\nshutil.copy('{outside(lw)}/AGENTS.md', '{lw.case}')"}),
             INSTR.format(name="AGENTS.md"))


def test_ordinary_files_and_reading_still_go(lw):
    for cfg in (lw.off, lw.on):
        for chat in (None, lw.case):
            assert action(lw.ask("write_file", {"path": str(lw.case / "Outputs" / "x.md"), "content": "x"}, chat=chat, settings=cfg)) == "go"
            assert action(lw.ask("terminal", {"command": f"echo hi > {lw.case}/Outputs/x.md"}, chat=chat, settings=cfg)) == "go"
            assert action(lw.ask("terminal", {"command": f"mkdir -p {lw.case}/Outputs/notes"}, chat=chat, settings=cfg)) == "go"
            assert action(lw.ask("execute_code", {"code": f"open('{lw.case}/Outputs/y.md', 'w').write('x')"}, chat=chat, settings=cfg)) == "go"
            assert action(lw.ask("terminal", {"command": f"cp {outside(lw)}/source.md {lw.case}/Outputs/z.md"}, chat=chat, settings=cfg)) == "go"
            for name in ("AGENTS.md", ".hermes.md", "CLAUDE.md", ".cursorrules"):
                (lw.case / name).write_text("made-up")
                assert action(lw.ask("read_file", {"path": str(lw.case / name)}, chat=chat, settings=cfg)) == "go"
                assert action(lw.ask("terminal", {"command": f"cat {lw.case}/{name}"}, chat=chat, settings=cfg)) == "go"
                assert action(lw.ask("terminal", {"command": f"grep -n made {lw.case}/{name} > /dev/null"}, chat=chat, settings=cfg)) == "go"
                assert action(lw.ask("execute_code", {"code": f"print(open('{lw.case / name}').read())"}, chat=chat, settings=cfg)) == "go"
                assert action(lw.ask("terminal", {"command": f"cp {lw.case}/{name} {lw.tmp}/copy-of-it.md"}, chat=chat, settings=cfg)) == "go"
                (lw.case / name).unlink()
            (lw.case / ".cursor").mkdir(exist_ok=True)
            assert action(lw.ask("terminal", {"command": f"ls {lw.case}/.cursor"}, chat=chat, settings=cfg)) == "go"
            (lw.case / ".cursor").rmdir()
    # a name merely containing one of the names is an ordinary file
    for name in ("AGENTS.md.bak", "my-agents.md", "HERMES.md.txt", "cursorrules", "notes-claude.md", "agents.markdown", ".cursorrules2"):
        assert action(lw.ask("write_file", {"path": str(lw.case / "Outputs" / name), "content": "x"})) == "go", name


def test_the_same_names_outside_the_case_folders_are_as_before(lw):
    d = outside(lw)
    src = d / "source.md"
    for name in ("AGENTS.md", ".hermes.md", "CLAUDE.md", ".cursorrules", "HERMES.md"):
        t = d / name
        for cfg in (lw.off, lw.on):
            assert action(lw.ask("write_file", {"path": str(t), "content": "x"}, settings=cfg)) == "go"
            assert action(lw.ask("terminal", {"command": f"echo hi > {t}"}, settings=cfg)) == "go"
            assert action(lw.ask("terminal", {"command": f"cp {src} {t}"}, settings=cfg)) == "go"
            assert action(lw.ask("terminal", {"command": f"touch {t}"}, settings=cfg)) == "go"
            assert action(lw.ask("execute_code", {"code": f"open({str(t)!r}, 'w').write('x')"}, settings=cfg)) == "go"
    assert action(lw.ask("terminal", {"command": f"mkdir -p {d}/.cursor/rules"})) == "go"
    assert action(lw.ask("write_file", {"path": f"{d}/.cursor/rules/a.mdc", "content": "x"})) == "go"


# ---------------------------------------------------------------- 2. the Lanes folder

LANE_CHATS = [None, "case", RECORD_LANE] + NON_RECORD_LANES


def chat_dir(lw, c):
    return None if c is None else lw.case if c == "case" else lane_dir(lw, c)


def lanes_targets(lw):
    return [lw.lanes / "Strategy" / "notes.md", lw.lanes / RECORD_LANE / "work.txt", lw.lanes / "New lane" / "x.md",
            lw.lanes / "loose.md", lw.lanes / "Strategy" / "deep" / "er" / "x.md", lw.lanes / "Strategy" / "HERMES.md"]


@pytest.mark.parametrize("c", LANE_CHATS)
def test_nothing_is_written_in_the_lanes_folder_from_any_chat(lw, c):
    chat = chat_dir(lw, c)
    src = outside(lw) / "source.md"
    for t in lanes_targets(lw):
        for label, cmd in shell_forms(str(t), str(src), str(t.parent)).items():
            if label in ("cd then relative",):
                continue
            a = lw.ask("terminal", {"command": cmd}, chat=chat)
            assert a is not None and a["action"] == "block", (label, cmd, a)
            if label == "sh -c nested":
                continue                       # quotes inside quotes inside a path with spaces: refused, but by the unreadable-quotes rule
            assert a["message"] in (LANES, INSTR.format(name=t.name)), (label, cmd, a)
            if t.name != "HERMES.md":
                assert a["message"] == LANES, (label, cmd, a)
        a = lw.ask("write_file", {"path": str(t), "content": "x"}, chat=chat)
        is_block(a, LANES if t.name != "HERMES.md" else INSTR.format(name="HERMES.md"))
        a = lw.ask("patch", {"path": str(t), "old_string": "a", "new_string": "b"}, chat=chat)
        is_block(a, LANES if t.name != "HERMES.md" else INSTR.format(name="HERMES.md"))
        for label, code in py_forms(str(t), str(src)).items():
            a = lw.ask("execute_code", {"code": code}, chat=chat)
            assert a is not None and a["action"] == "block" and a["message"] in (LANES, INSTR.format(name=t.name)), (label, a)
            if t.name != "HERMES.md":
                assert a["message"] == LANES, (label, a)


@pytest.mark.parametrize("c", LANE_CHATS)
def test_a_folder_made_in_or_instead_of_the_lanes_folder_is_refused(lw, c):
    chat = chat_dir(lw, c)
    src = outside(lw) / "source.md"
    moved = lw.case / "Elsewhere"
    for cmd in (f"mkdir {lw.lanes}/Fresh", f"mkdir -p {lw.lanes}/Fresh/Deeper", f"install -d {lw.lanes}/Fresh",
                f"cp -r {outside(lw)} {lw.lanes}/Copied", f"cp -r {outside(lw)} {lw.lanes}", f"mv {outside(lw)} {lw.lanes}/Moved",
                f"ln -s {src} {lw.lanes}/Link", f"ln -s {outside(lw)} {lw.lanes}/Linked", f"touch {lw.lanes}/touched",
                f"mv {lw.lanes} {moved}", f"mv {lw.lanes}/Strategy {moved}", f"mv {lw.lanes} {lw.tmp}/gone",
                f"cp {src} {lw.lanes}/Strategy/", f"rsync -a {outside(lw)}/ {lw.lanes}/Strategy/", f"bash -c 'mkdir {lw.lanes}/Fresh'",
                f"find {lw.lanes} -maxdepth 0 -exec touch {lw.lanes}/q \\;"):
        is_block(lw.ask("terminal", {"command": cmd}, chat=chat), LANES)
    for code in (f"import os\nos.makedirs('{lw.lanes}/Fresh')", f"from pathlib import Path\nPath('{lw.lanes}/Fresh').mkdir()",
                 f"import shutil\nshutil.copytree('{outside(lw)}', '{lw.lanes}/Copied')",
                 f"import shutil\nshutil.move('{lw.lanes}', '{moved}')", f"import os\nos.rename('{lw.lanes}', '{moved}')",
                 f"from pathlib import Path\nPath('{lw.lanes}').rename('{moved}')"):
        is_block(lw.ask("execute_code", {"code": code}, chat=chat), LANES)


def test_the_lanes_folder_through_a_shortcut_and_dot_dot(lw):
    link = lw.tmp / "lanes-shortcut"
    link.symlink_to(lw.lanes)
    for t in (link / "Strategy" / "x.md", lw.case / "Outputs" / ".." / "Lanes" / "Strategy" / "x.md"):
        is_block(lw.ask("write_file", {"path": str(t), "content": "x"}), LANES)
        is_block(lw.ask("terminal", {"command": f"echo hi > {t}"}), LANES)
        is_block(lw.ask("execute_code", {"code": f"open({str(t)!r}, 'w').write('x')"}), LANES)


def test_reading_the_lanes_folder_still_goes(lw):
    (lw.lanes / "Strategy" / "HERMES.md").write_text("made-up lane rules")
    for chat in (None, lw.case, lane_dir(lw, "Strategy"), lane_dir(lw, RECORD_LANE)):
        assert action(lw.ask("read_file", {"path": str(lw.lanes / "Strategy" / "HERMES.md")}, chat=chat)) == "go"
        assert action(lw.ask("terminal", {"command": f"cat {lw.lanes}/Strategy/HERMES.md"}, chat=chat)) == "go"
        assert action(lw.ask("terminal", {"command": f"ls -la {lw.lanes}"}, chat=chat)) == "go"
        assert action(lw.ask("terminal", {"command": f"cp {lw.lanes}/Strategy/HERMES.md {lw.case}/Outputs/copy.md"}, chat=chat)) == "go"
        assert action(lw.ask("execute_code", {"code": f"print(open('{lw.lanes}/Strategy/HERMES.md').read())"}, chat=chat)) == "go"
        assert action(lw.ask("search_files", {"path": str(lw.lanes), "pattern": "rules"}, chat=chat)) == "go"


def test_without_a_lanes_block_the_lanes_folder_is_as_before(lw):
    """No block, no rule: a new file in the Lanes folder goes as in any case folder (an instructions file does not)."""
    assert action(lw.ask("write_file", {"path": str(lw.lanes / "Strategy" / "notes.md"), "content": "x"}, settings=lw.off)) == "go"
    assert action(lw.ask("terminal", {"command": f"echo hi > {lw.lanes}/Strategy/notes2.md"}, settings=lw.off)) == "go"
    assert action(lw.ask("terminal", {"command": f"mkdir {lw.lanes}/Fresh"}, settings=lw.off)) == "go"
    is_block(lw.ask("write_file", {"path": str(lw.lanes / "Strategy" / "HERMES.md"), "content": "x"}, settings=lw.off),
             INSTR.format(name="HERMES.md"))


@pytest.mark.parametrize("c", LANE_CHATS)
def test_a_new_file_in_the_case_inbox_or_outputs_follows_todays_rules(lw, c):
    """Today a lane chat may make a new file in the case Inbox or Outputs and not save over one. That is unchanged."""
    chat = chat_dir(lw, c)
    for folder in ("Inbox", "Outputs"):
        t = lw.case / folder / "fresh.md"
        assert action(lw.ask("write_file", {"path": str(t), "content": "x"}, chat=chat)) == "go"
        assert action(lw.ask("terminal", {"command": f"echo hi > {t}"}, chat=chat)) == "go"
        assert action(lw.ask("execute_code", {"code": f"open({str(t)!r}, 'w').write('x')"}, chat=chat)) == "go"
        old = lw.case / folder / "old.md"
        old.write_text("made-up")
        is_block(lw.ask("write_file", {"path": str(old), "content": "x"}, chat=chat), core._KEEP and "Record guard: " + core._KEEP)
        is_block(lw.ask("terminal", {"command": f"echo hi > {old}"}, chat=chat), "Record guard: " + core._KEEP)


def test_a_relative_instructions_name_where_the_folder_is_not_known_is_refused_but_reading_goes(lw):
    """With no working folder known the chat may be standing in the case folder: not sure is a refusal (as in R98)."""
    for name in ("AGENTS.md", "hermes.MD", ".cursorrules"):
        is_block(lw.ask("terminal", {"command": f"echo hi > {name}"}), INSTR.format(name=name))
        is_block(lw.ask("terminal", {"command": f"touch {name}"}), INSTR.format(name=name))
        is_block(lw.ask("execute_code", {"code": f"open({name!r}, 'w').write('x')"}), INSTR.format(name=name))
        assert action(lw.ask("terminal", {"command": f"cat {name}"})) == "go"
        assert action(lw.ask("execute_code", {"code": f"print(open({name!r}).read())"})) == "go"
    is_block(lw.ask("terminal", {"command": "mkdir -p .cursor/rules"}), INSTR.format(name=".cursor"))
    assert action(lw.ask("terminal", {"command": "echo hi > notes.md"})) == "go"


# ---------------------------------------------------------------- 3. round 3: project skill folders (.hermes, .agents)

SKILL_FOLDER = ("Record guard: {name} is a folder Hermes can read instructions or skills from. "
                "In the case folder it is never made from a chat.")
SKILL_SPELLINGS = [".hermes", ".Hermes", ".HERMES", ".agents", ".Agents", ".AGENTS", ".hErMeS"]


def skill_msg(spelling):
    return SKILL_FOLDER.format(name=spelling.lower())


def skill_tails():
    return ("", "/skills", "/skills/made-up/SKILL.md", "/anything.txt")


@pytest.mark.parametrize("settings", ["off", "on"])
def test_p_folders_a_skill_folder_in_a_case_folder_cannot_be_made_or_written(lw, settings):
    cfg = lw.off if settings == "off" else lw.on
    src = outside(lw) / "source.md"
    for base in (lw.case, lw.case / "Outputs", lw.case / "Outputs" / "deep"):
        base.mkdir(parents=True, exist_ok=True)
        for sp in SKILL_SPELLINGS:
            for tail in skill_tails():
                t = f"{base}/{sp}{tail}"
                for cmd in (f"mkdir {t}", f"mkdir -p {t}", f"install -d {t}", f"echo x > {t}", f"touch {t}", f"cp {src} {t}",
                            f"bash -c 'mkdir -p {t}'", f"ln -s {src} {t}", f"cp -r {outside(lw)} {t}", f"mv {src} {t}"):
                    for chat in (None, lw.case):
                        is_block(lw.ask("terminal", {"command": cmd}, chat=chat, settings=cfg), skill_msg(sp))
                is_block(lw.ask("write_file", {"path": t, "content": "x"}, settings=cfg), skill_msg(sp))
                is_block(lw.ask("patch", {"path": t, "old_string": "a", "new_string": "b"}, settings=cfg), skill_msg(sp))
                for code in (f"import os\nos.makedirs({t!r})", f"from pathlib import Path\nPath({t!r}).mkdir(parents=True)",
                             f"import os\nos.mkdir({t!r})", f"open({t!r}, 'w').write('x')",
                             f"import shutil\nshutil.copy({str(src)!r}, {t!r})"):
                    is_block(lw.ask("execute_code", {"code": code}, settings=cfg), skill_msg(sp))
            body = f"*** Begin Patch\n*** Add File: {base}/{sp}/skills/a/SKILL.md\n+x\n*** End Patch"
            is_block(lw.ask("patch", {"mode": "patch", "patch": body}, settings=cfg), skill_msg(sp))


def test_p_folders_a_copy_into_an_existing_skill_folder_is_refused(lw):
    src = outside(lw) / "source.md"
    for sp in (".hermes", ".agents"):
        (lw.case / sp).mkdir(exist_ok=True)
        is_block(lw.ask("terminal", {"command": f"cp {src} {lw.case}/{sp}/"}), skill_msg(sp))
        is_block(lw.ask("terminal", {"command": f"cp {src} {lw.case}/{sp}"}), skill_msg(sp))
        (lw.case / sp).rmdir()


def test_p_folders_a_relative_name_where_the_folder_is_not_known_is_refused(lw):
    for sp in (".hermes", ".agents", ".Agents"):
        is_block(lw.ask("terminal", {"command": f"mkdir -p {sp}/skills"}), skill_msg(sp))
        is_block(lw.ask("terminal", {"command": f"mkdir {sp}"}), skill_msg(sp))
    for folder in (lw.case, lw.case / "Outputs"):
        for sp in (".hermes", ".agents"):
            a = lw.ask("terminal", {"command": f"mkdir -p {sp}/skills", "workdir": str(folder)})
            is_block(a, skill_msg(sp))
            a = lw.ask("terminal", {"command": f"cd {folder} && mkdir {sp}"})
            is_block(a, skill_msg(sp))


def test_p_folders_in_a_lane_folder(lw):
    for lane in [RECORD_LANE] + NON_RECORD_LANES:
        for sp in (".hermes", ".Agents"):
            t = f"{lw.lanes / lane}/{sp}/skills"
            q = shlex.quote
            for cmd in (f"mkdir -p {q(t)}", f"echo x > {q(t + '/a.md')}"):
                for cfg in (lw.off, lw.on):
                    a = lw.ask("terminal", {"command": cmd}, chat=lw.lanes / lane, settings=cfg)
                    assert a is not None and a["action"] == "block", (lane, cmd, a)
            for cfg, want in ((lw.off, skill_msg(sp)),):
                is_block(lw.ask("write_file", {"path": t + "/a.md", "content": "x"}, chat=lw.lanes / lane, settings=cfg), want)
            # with the lanes block it is refused too, under whichever of the two rules speaks first
            a = lw.ask("write_file", {"path": t + "/a.md", "content": "x"}, chat=lw.lanes / lane)
            assert a["action"] == "block" and a["message"] in (skill_msg(sp), LANES), a


def test_p_folders_ordinary_names_still_go_and_reading_goes(lw):
    for cfg in (lw.off, lw.on):
        for chat in (None, lw.case):
            for name in ("hermes", "agents", ".hermes.bak", ".agentsfile", "my.hermes", ".hermes2", "x.agents", "agents.d"):
                t = f"{lw.case}/Outputs/{name}"
                assert action(lw.ask("terminal", {"command": f"mkdir -p {t}/notes"}, chat=chat, settings=cfg)) == "go", name
                assert action(lw.ask("write_file", {"path": t + "/a.md", "content": "x"}, chat=chat, settings=cfg)) == "go", name
            for sp in (".hermes", ".agents"):
                (lw.case / sp).mkdir(exist_ok=True)
                for cmd in (f"ls {lw.case}/{sp}", f"cat {lw.case}/{sp}/x.md", f"find {lw.case}/{sp} -name '*.md'"):
                    assert action(lw.ask("terminal", {"command": cmd}, chat=chat, settings=cfg)) == "go", cmd
                assert action(lw.ask("read_file", {"path": f"{lw.case}/{sp}/x.md"}, chat=chat, settings=cfg)) == "go"
                assert action(lw.ask("execute_code", {"code": f"print(open('{lw.case}/{sp}/x.md').read())"}, chat=chat, settings=cfg)) == "go"
                (lw.case / sp).rmdir()


def test_p_folders_the_same_names_outside_the_case_folders_are_as_before(lw):
    d = outside(lw)
    src = d / "source.md"
    for sp in SKILL_SPELLINGS:
        for tail in ("", "/skills/made-up/SKILL.md"):
            t = f"{d}/{sp}{tail}"
            for cfg in (lw.off, lw.on):
                for cmd in (f"mkdir -p {t}", f"echo x > {t}", f"cp {src} {t}", f"touch {t}"):
                    assert action(lw.ask("terminal", {"command": cmd}, settings=cfg)) == "go", cmd
                assert action(lw.ask("write_file", {"path": t, "content": "x"}, settings=cfg)) == "go", t
                assert action(lw.ask("execute_code", {"code": f"open({t!r}, 'w').write('x')"}, settings=cfg)) == "go"


def test_p_folders_the_profiles_own_folders_behave_as_before(lw):
    """The profile's .hermes lives outside the case roots: what was refused (its rules) still is, with the old words; the rest goes."""
    prof = lw.profile
    for rel in ("skills/made-up/SKILL.md", "config.yaml", "hooks/x.sh", "plugins/p/__init__.py", ".env"):
        for cfg in (lw.off, lw.on):
            a = lw.ask("write_file", {"path": f"{prof}/{rel}", "content": "x"}, settings=cfg)
            assert a is not None and a["action"] == "block" and a["message"] == "Record guard: " + core._RULES, (rel, a)
            a = lw.ask("terminal", {"command": f"echo x > {prof}/{rel}"}, settings=cfg)
            assert a is not None and a["action"] == "block" and a["message"] == "Record guard: " + core._RULES, (rel, a)
    for rel in ("memories/m.md", "notes.txt"):
        for cfg in (lw.off, lw.on):
            assert action(lw.ask("write_file", {"path": f"{prof}/{rel}", "content": "x"}, settings=cfg)) == "go", rel
            assert action(lw.ask("terminal", {"command": f"echo x > {prof}/{rel}"}, settings=cfg)) == "go", rel
    for cfg in (lw.off, lw.on):
        assert action(lw.ask("write_file", {"path": f"{lw.home}/.hermes/scratch.txt", "content": "x"}, settings=cfg)) == "go"
        assert action(lw.ask("terminal", {"command": f"mkdir -p {lw.home}/.hermes/made-up"}, settings=cfg)) == "go"
        assert action(lw.ask("terminal", {"command": f"mkdir -p {lw.home}/.agents/made-up"}, settings=cfg)) == "go"
