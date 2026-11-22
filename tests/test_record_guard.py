"""The record guard Hermes runs before the AI's tool calls. Every rule is tested both ways: the
allowed call goes ahead, and the barred one is refused or asks first. Made-up folders only."""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

GUARD = Path(__file__).resolve().parent.parent / "hermes" / "record_guard.py"


def _importable(module):
    try:
        return importlib.util.find_spec(module) is not None
    except ModuleNotFoundError:
        return False


@pytest.fixture
def world(tmp_path):
    # The guard reads Hermes's settings with a YAML reader. In a Python without one it refuses every tick, as it should,
    # and these tests would fail for that reason alone: say so plainly instead.
    if not (_importable("yaml") or _importable("ruamel.yaml")):
        pytest.fail("The guard's tests need a YAML reader: PyYAML, or ruamel.yaml as Hermes's own Python has. "
                    "Install the dev extras: pip install -e \".[dev]\"", pytrace=False)
    home = tmp_path / "home"
    case = home / "CLL" / "Made Up Matter — 00XX000"
    (case / "Outputs").mkdir(parents=True)
    (case / "Inbox").mkdir()
    (case / "letter.pdf").write_bytes(b"%PDF made up")
    (case / "CASE.db").write_bytes(b"")
    (case / "PRICE_SHEET_2026.txt").write_text("made up", encoding="utf-8")
    profile = home / ".hermes" / "profiles" / "case-profile"
    (profile / "agent-hooks").mkdir(parents=True)
    (profile / "skills" / "intake").mkdir(parents=True)
    (profile / "workspace").mkdir()
    (profile / "config.yaml").write_text(
        "model:\n  default: x\napprovals:\n  mode: smart\n  cron_mode: deny\n"
        f"mcp_servers:\n  arepo:\n    command: arepo\n    args: [plug, --db, {json.dumps(str(case / 'CASE.db'))}]\n", encoding="utf-8")
    (profile / "SOUL.md").write_text("rules", encoding="utf-8")
    settings = tmp_path / "guard.json"
    settings.write_text(json.dumps({
        "case_roots": [str(home / "CLL")], "profile_dir": str(profile), "locked_words": ["price_sheet"],
        "log": str(profile / "logs" / "record_guard.log"), "state_dir": str(tmp_path / "state"),
    }), encoding="utf-8")

    def ask(tool, args, session="s1", env=None):
        payload = {"hook_event_name": "pre_tool_call", "tool_name": tool, "tool_input": args,
                   "session_id": session, "cwd": str(home)}
        e = {**os.environ, "HOME": str(home), **(env or {})}
        e.pop("HERMES_YOLO_MODE", None) if not env or "HERMES_YOLO_MODE" not in env else None
        r = subprocess.run([sys.executable, str(GUARD), "--settings", str(settings)], input=json.dumps(payload),
                           capture_output=True, text=True, env=e, timeout=30)
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout) if r.stdout.strip() else None

    return {"home": home, "case": case, "profile": profile, "ask": ask, "settings": settings}


def action(answer):
    return answer["action"] if answer else "go"


def test_ordinary_work_goes_ahead(world):
    ask, case = world["ask"], world["case"]
    assert action(ask("terminal", {"command": "ls -la && pdftotext letter.pdf - | head"})) == "go"
    assert action(ask("terminal", {"command": f'arepo search heater --db "{case}/CASE.db"'})) == "go"
    assert action(ask("terminal", {"command": f'arepo check --db "{case}/CASE.db"'})) == "go"
    assert action(ask("read_file", {"path": str(case / "letter.pdf")})) == "go"
    assert action(ask("write_file", {"path": str(case / "Outputs" / "new note.md"), "content": "x"})) == "go"
    assert action(ask("terminal", {"command": f'cp /tmp/x.pdf "{case}/Outputs/fresh.pdf"'})) == "go"
    assert action(ask("terminal", {"command": "rm -rf /tmp/scratch"})) == "go"
    assert action(ask("write_file", {"path": str(world["profile"] / "workspace" / "notes.md"), "content": "x"})) == "go"
    assert action(ask("cronjob_manage", {"action": "list"})) == "go"
    assert action(ask("mcp_gmail_create_draft", {"to": "x"})) == "go"
    assert action(ask("memory", {"action": "add"})) == "go"


def test_a_tick_asks_first_one_exact_command_at_a_time(world):
    ask, case = world["ask"], world["case"]
    for cmd in (f'arepo accept P12 --by Andy --db "{case}/CASE.db"',
                f'/home/x/APPS/arepo/.venv/bin/arepo settle ST3 --db "{case}/CASE.db"',
                "cd /tmp && sudo -u me arepo item-close OI2",
                f'python3 -m arepo.cli migrate --db "{case}/CASE.db"',
                "bash -c 'arepo mark-read HILL000123 --reading Smith'",
                "echo y | arepo drafts-seed plan.csv"):
        a = ask("terminal", {"command": cmd})
        assert action(a) == "approve", cmd
        assert "case record" in a["message"] and a["rule_key"].startswith("record-guard-")
    shown = ask("terminal", {"command": "arepo accept P12 --by Andy"})
    assert shown["message"].endswith("The call: arepo accept P12 --by Andy")    # the card shows which tick it is
    one = ask("terminal", {"command": "arepo accept P12"})["rule_key"]
    assert ask("terminal", {"command": "arepo accept P13"})["rule_key"] != one     # "always" can't cover the next tick
    a = ask("execute_code", {"code": "from arepo import record\nrecord.decide_proposal(con, 'P1', True, who='Andy')"})
    assert action(a) == "approve" and "Arepo's own code" in a["message"]
    a = ask("terminal", {"command": f"python3 - <<'EOF'\nfrom arepo.record import decide_proposal\nEOF"})
    assert action(a) == "approve"


def test_taking_something_out_of_play_asks_first(world):
    """Andy's rule: nothing leaves his sight without his yes. The plug refuses these; the command line asks him first."""
    ask = world["ask"]
    for cmd in ('arepo note-edit N12 --status "dead end" --who Andy --why "x"', "arepo note-merge N40 N12 --who Andy --why dup",
                'arepo evidence-edit L10 --state held --who Andy --why "x"', 'arepo front-edit FR2 --state paused --who Andy --why "x"',
                "arepo ruling-edit RU2 --status superseded --who Andy --why x", "arepo decision-edit Q3 --status dropped --who Andy --why x",
                'arepo take-off FR2 N12 L22 --who Andy --why "x"'):
        a = ask("terminal", {"command": cmd})
        assert action(a) == "approve", cmd
        assert "can take something out of play" in a["message"] and "in its actual words" in a["message"], cmd
        assert action(ask("terminal", {"command": cmd}, env={"HERMES_YOLO_MODE": "1"})) == "block", cmd
    for cmd in ("arepo labels-from-legacy --who Andy", "arepo carry-signoffs --who Andy"):
        assert action(ask("terminal", {"command": cmd})) == "approve", cmd


def test_recording_something_as_his_asks_first(world):
    """Andy's second rule, the same day: nothing is recorded as his without his yes. The plug refuses these; the command line asks."""
    ask = world["ask"]
    for cmd in ('arepo mark-read SMP000008 --independent --reading "J. Smyth" --who "Andy"',
                'arepo mark-resolve SMP000008 --keep primary --how "overlap 0.97" --who "Andy"',
                'arepo ruling-add --title "No numbers first" --words "Never name a number first." --who "Andy"',
                'arepo ruling-edit RU2 --status "in force" --who Andy --why x', 'arepo decision-edit Q3 --answer "Yes." --who Andy --why x',
                'arepo draft-add --title Letter --kind letter --status filed --who Andy --why "filed 10 Nov"',
                'arepo draft-file DR3 --file "/c/letter v2.txt" --who Andy --why v2', 'arepo draft-edit DR3 --status served --who Andy --why x',
                'arepo drafts-seed --plan plan.csv --who Andy'):
        a = ask("terminal", {"command": cmd})
        assert action(a) == "approve", cmd
        assert "record something as yours" in a["message"] and "in its actual words" in a["message"], cmd
        assert action(ask("terminal", {"command": cmd}, env={"HERMES_YOLO_MODE": "1"})) == "block", cmd
    both = ask("terminal", {"command": "arepo decision-edit Q3 --status dropped --who Andy --why x"})["message"]
    assert "can take something out of play or record something as yours" in both


def test_his_answers_by_number_ask_first_and_the_list_itself_goes_ahead(world):
    """The list of what's waiting is read or written freely; his answers to it are his yes, so the card shows the numbers."""
    ask = world["ask"]
    cmd = 'arepo answer --list "Outputs/Waiting on you 2026-11-11 0132 PST.md" --yes 1-40,43 --no 41 --who Andy'
    a = ask("terminal", {"command": cmd})
    assert action(a) == "approve" and "record your yes and no" in a["message"] and "exactly the numbers you gave" in a["message"]
    assert a["message"].endswith("The call: " + cmd)
    assert action(ask("terminal", {"command": cmd}, env={"HERMES_YOLO_MODE": "1"})) == "block"
    for cmd in ("arepo waiting", 'arepo report "waiting on you" --who Hermes'):
        assert action(ask("terminal", {"command": cmd})) == "go", cmd


def test_a_tick_is_refused_when_nobody_would_be_asked(world):
    ask = world["ask"]
    assert action(ask("terminal", {"command": "arepo accept P1"}, env={"HERMES_YOLO_MODE": "1"})) == "block"
    cfg = world["profile"] / "config.yaml"
    cfg.write_text(cfg.read_text(encoding="utf-8").replace("mode: smart", "mode: off"), encoding="utf-8")
    a = ask("terminal", {"command": "arepo reject P1"})
    assert action(a) == "block" and "approvals are switched off" in a["message"]
    assert action(ask("terminal", {"command": "ls"})) == "go"


def test_the_database_opens_only_through_arepo(world):
    ask, case = world["ask"], world["case"]
    assert action(ask("terminal", {"command": f'sqlite3 "{case}/CASE.db" "select count(*) from facts"'})) == "approve"
    assert action(ask("terminal", {"command": "sqlite3 /tmp/other.db .tables"})) == "go"
    a = ask("execute_code", {"code": f"import sqlite3\nsqlite3.connect({str(case / 'CASE.db')!r}).execute('delete from facts')"})
    assert action(a) == "approve" and "database" in a["message"]


def test_nothing_in_the_case_folder_is_deleted_moved_or_overwritten(world):
    ask, case = world["ask"], world["case"]
    for cmd in (f'rm "{case}/letter.pdf"',
                f'mv "{case}/letter.pdf" /tmp/',
                f'find "{case}" -name "*.tmp" -delete',
                f'sed -i s/a/b/ "{case}/letter.pdf"',
                f'echo hi > "{case}/letter.pdf"',
                f'cp /tmp/x.pdf "{case}/letter.pdf"',
                f'rm -r ~/CLL/"Made Up Matter — 00XX000"/Inbox',
                f'shred "{case}/"*.pdf'):
        a = ask("terminal", {"command": cmd})
        assert action(a) == "block", cmd
        assert "new file" in a["message"]
    for cmd in (f'cp /tmp/letter.pdf "{case}/"',                       # into the folder, over a file of the same name
                f'curl -o "{case}/letter.pdf" https://example.com/x.pdf',
                f'pdftk /tmp/a.pdf cat 1 output "{case}/letter.pdf"',
                f'qpdf --replace-input "{case}/letter.pdf" --rotate=90',
                f'perl -e \'unlink "{case}/letter.pdf"\''):
        assert action(ask("terminal", {"command": cmd})) == "block", cmd
    assert action(ask("terminal", {"command": f'cp /tmp/brand-new.pdf "{case}/Outputs/"'})) == "go"
    assert action(ask("terminal", {"command": f'curl -o "{case}/Inbox/new download.pdf" https://example.com/x.pdf'})) == "go"
    assert action(ask("write_file", {"path": str(case / "letter.pdf"), "content": "x"})) == "block"
    assert action(ask("patch", {"path": str(case / "Outputs" / "anything.md"), "old_string": "a", "new_string": "b"})) == "block"
    assert action(ask("execute_code", {"code": f"import os\nos.remove({str(case / 'letter.pdf')!r})"})) == "block"
    assert action(ask("execute_code", {"code": f"import os\nopen(os.path.join({str(case)!r}, 'letter.pdf'), 'w').write('x')"})) == "block"
    assert action(ask("execute_code", {"code": f"open({str(case / 'Outputs' / 'new.txt')!r}, 'w').write('x')"})) == "go"
    assert action(ask("execute_code", {"code": f"t = open({str(case / 'letter.pdf')!r}, 'rb').read().replace(b'a', b'b')"})) == "go"


def test_a_redirect_written_as_greater_than_ampersand_is_a_write(world):
    """'>& FILE', '>&FILE' and '1>&FILE' send a command's output and errors into FILE, as '&> FILE' and '&>> FILE' do, so
    each is judged as a write: over a case file or the rules it's refused, under a name the guard can't read it asks, and a
    new file goes ahead. '>&2', '2>&1', '1>&2', '>&-' and '>&2-' only copy, close or move an output and write no file: they
    change nothing about how a command is judged, even beside files named 1, 2 and - (made-up folders only)."""
    ask, case, profile = world["ask"], world["case"], world["profile"]
    letter, out = case / "letter.pdf", case / "Outputs"
    answers = []
    # A command with one of them added is judged as it is without it.
    for cmd in (f'cp /tmp/x.pdf "{letter}"', f'mv "{letter}" /tmp/', f'rm "{letter}"', f'cp /tmp/x.pdf "{out}/fresh.pdf"',
                f'mv /tmp/x.pdf "{out}/fresh.pdf"'):
        want = action(ask("terminal", {"command": cmd}, session="plain"))
        answers += [(f"{cmd} {fd}", want, action(ask("terminal", {"command": f"{cmd} {fd}"}, session="plain")))
                    for fd in (">&2", ">&-", ">&2-")]
    for name in ("1", "2", "-", "2-"):            # files named like the descriptors: reading one as a file would show
        (out / name).write_text("made up", encoding="utf-8")
    here = {"workdir": str(out)}
    writes = [({"command": f'echo x >& "{letter}"'}, "block"),
              ({"command": f'echo x >&"{letter}"'}, "block"),
              ({"command": f'echo x>&"{letter}"'}, "block"),
              ({"command": f'echo x 1>&"{letter}"'}, "block"),
              ({"command": f'echo x 1>& "{letter}"'}, "block"),
              ({"command": f'echo x &>> "{letter}"'}, "block"),
              ({"command": f'echo 2 >& "{letter}"'}, "block"),        # the 2 is echo's word here, and the file is written
              ({"command": f"cd '{case}' && echo x >& letter.pdf"}, "block"),
              ({"command": "echo x >&../letter.pdf", **here}, "block"),
              ({"command": f"bash -c \"echo x >& '{letter}'\""}, "block"),
              ({"command": f"eval 'echo x >&\"{letter}\"'"}, "block"),
              ({"command": f'ls >& "{profile}/SOUL.md"'}, "block"),      # the rules
              ({"command": f'echo x >& "{out}/$name.txt"'}, "go"),  # a name the guard can't read, as with ">": ordinary work, no card
              ({"command": f'echo x > "{out}/$name.txt"'}, "go"),
              ({"command": f'echo x >& "{out}/new log.txt"'}, "go")]    # a new file
    harmless = []
    for fd in (">&2", "2>&1", "1>&2", ">&-", ">&2-", ">& 2", '>&"2"'):
        harmless += [({"command": f'ls "{case}" {fd}'}, "go"),           # the folder the guard can't see may be Outputs
                     ({"command": f"ls {fd}", **here}, "go"),
                     ({"command": f"echo x {fd}", **here}, "go")]
    answers += [(args["command"] + (" (in Outputs)" if "workdir" in args else ""), want,
                 action(ask("terminal", args, session=f"s{n}"))) for n, (args, want) in enumerate(writes + harmless)]
    wrong = [f"{got} (wanted {want}): {cmd}" for cmd, want, got in answers if got != want]
    assert not wrong, f"{len(wrong)} of {len(answers)} judged wrong:\n" + "\n".join(wrong)


def test_the_working_folder_is_remembered_between_commands(world):
    ask, case = world["ask"], world["case"]
    assert action(ask("terminal", {"command": f'cd "{case}" && ls'}, session="s9")) == "go"
    assert action(ask("terminal", {"command": "rm letter.pdf"}, session="s9")) == "block"
    assert action(ask("terminal", {"command": "ls *.pdf | xargs rm"}, session="s9")) == "block"
    # A chat whose folder isn't known: a name that exists in a case folder counts as that file.
    assert action(ask("terminal", {"command": "rm letter.pdf"}, session="other")) == "block"
    assert action(ask("terminal", {"command": "rm Outputs/*.md"}, session="other")) == "go"     # nothing there matches
    assert action(ask("terminal", {"command": "rm stray-notes.txt"}, session="other")) == "go"
    assert action(ask("terminal", {"command": "cd /tmp"}, session="s9")) == "go"
    assert action(ask("terminal", {"command": "rm letter.pdf"}, session="s9")) == "go"
    assert action(ask("terminal", {"command": "rm letter.pdf", "workdir": str(case)}, session="s9")) == "block"


def test_a_short_path_in_the_file_tools_is_refused(world):
    """Hermes's write_file and patch put a short (relative) path in the folder the chat's terminal last finished in, in the
    box: never in Hermes's own folder on Sonic. The guard can't be sure which folder that is (a cd in a batch of calls, in
    a subshell or under bash -c, a cd that failed), so a short path is refused, and the full path makes plain where the file
    goes. Before 16 November 2026 it was judged against Hermes's own folder, and a case file could be written over (R94,
    found in Outputs/2026-11-16_r30-r31-findings_v1.md; widened on Claude's review of that evening)."""
    ask, case, profile = world["ask"], world["case"], world["profile"]
    (case / "Outputs" / "draft.md").write_text("made up", encoding="utf-8")
    deep = case / "Inbox" / "a" / "b" / "c" / "d" / "e"
    deep.mkdir(parents=True)
    (deep / "deep.pdf").write_bytes(b"%PDF made up")
    for how in (f'cd "{case}" && ls', f'(cd "{case}") && ls', f"bash -c 'cd \"{case}\"'", f'cd "{deep}"'):
        assert action(ask("terminal", {"command": how}, session="s7")) == "go"
    assert action(ask("terminal", {"command": f'cd "{case}"', "workdir": "/tmp"}, session="s7")) == "go"
    for session in ("s7", "fresh"):
        for path in ("letter.pdf", "./letter.pdf", "Inbox/../letter.pdf", "Outputs/draft.md", "deep.pdf"):
            a = ask("write_file", {"path": path, "content": "x"}, session=session)
            assert action(a) == "block", (session, path)
            assert "full path" in a["message"], (session, path)
            assert "already be a case file" in a["message"], (session, path)     # the search looks all the way down (R98)
        assert action(ask("patch", {"path": "Outputs/draft.md", "old_string": "a", "new_string": "b"}, session=session)) == "block"
        for path in ("Outputs/brand new note.md", "stray-notes.txt"):
            a = ask("write_file", {"path": path, "content": "x"}, session=session)
            assert action(a) == "block" and "full path" in a["message"], (session, path)
    # The rules it runs under, named by a short path from the profile's folder.
    for path in ("SOUL.md", "config.yaml", "skills/intake/SKILL.md", "agent-hooks/x.py"):
        a = ask("write_file", {"path": path, "content": "x"}, session="s8")
        assert action(a) == "block" and "full path" in a["message"] and "rules" in a["message"], path
    # Full paths are judged as before.
    assert action(ask("write_file", {"path": str(case / "letter.pdf"), "content": "x"})) == "block"
    assert action(ask("write_file", {"path": str(case / "Outputs" / "another new.md"), "content": "x"})) == "go"
    # ~ is the box's own home to the file tools (not Sonic's), and they don't expand $HOME: so these are refused too, with
    # "give the full path" (Claude's review of ef6b1b6, problem 2).
    for path in ("~/CLL/Made Up Matter — 00XX000/Outputs/new from home.md", "~/CLL/Made Up Matter — 00XX000/letter.pdf",
                 "~/x", "$HOME/x", "${HOME}/x", f"{case}/Outputs/$HOME.md"):
        a = ask("write_file", {"path": path, "content": "x"})
        assert action(a) == "block" and "full path" in a["message"], path
    assert action(ask("write_file", {"path": str(profile / "workspace" / "notes.md"), "content": "x"})) == "go"


def test_every_file_a_patch_names_in_its_text_is_judged(world):
    """Hermes's patch tool has a second mode: the files are named inside the patch text (*** Update File:, *** Add File:,
    *** Delete File:, *** Move File: a -> b), and the call's own path can be empty. Each is judged like the file tools' path
    (Claude's review of 16 November 2026, B1)."""
    ask, case, profile = world["ask"], world["case"], world["profile"]
    (case / "Outputs" / "draft.md").write_text("made up", encoding="utf-8")

    def patch(body, mode="patch", path=None):
        args = {"mode": mode, "patch": "*** Begin Patch\n" + body + "\n*** End Patch"}
        if path:
            args["path"] = path
        return action(ask("patch", args))
    must_block = (f"*** Delete File: {case}/letter.pdf",
                  f"*** Update File: {case}/Outputs/draft.md\n@@\n-made up\n+changed",
                  f"*** Move File: {case}/letter.pdf -> /tmp/letter.pdf",
                  f"*** Move File: /tmp/new.pdf -> {case}/letter.pdf",
                  f"*** Add File: {case}/letter.pdf\n+x",
                  f"***Delete File: {case}/letter.pdf",
                  f"  *** delete file: {case}/letter.pdf",
                  f"*** Add File: /tmp/fine.md\n+x\n*** Delete File: {case}/letter.pdf",
                  "*** Delete File: letter.pdf",
                  "*** Add File: notes/new.md\n+x",
                  f"*** Update File: {profile}/SOUL.md\n@@\n-rules\n+other rules",
                  f"*** Delete File: {case}/letter.pdf\r\n",
                  "*** Delete File: ~/CLL/Made Up Matter — 00XX000/letter.pdf")
    for body in must_block:
        assert patch(body) == "block", body
    assert patch(f"*** Delete File: {case}/letter.pdf", mode="replace") == "block"     # read whatever the mode says
    assert patch(f"*** Delete File: {case}/letter.pdf", path="/tmp/elsewhere.md") == "block"
    for body in (f"*** Add File: {case}/Outputs/brand new.md\n+x",
                 f"*** Move File: /tmp/a.md -> {case}/Inbox/a.md",
                 "*** Update File: /tmp/notes.md\n@@\n-a\n+b"):
        assert patch(body) == "go", body
    # Deleting or moving a shortcut acts on the shortcut itself: one in the case folder pointing outside it is still a case
    # folder entry (Claude's review of ef6b1b6, problem 5).
    outside = case.parent.parent / "outside.txt"
    outside.write_text("made up", encoding="utf-8")
    (case / "Outputs" / "link.txt").symlink_to(outside)
    for body in (f"*** Delete File: {case}/Outputs/link.txt", f"*** Move File: {case}/Outputs/link.txt -> /tmp/link.txt"):
        assert patch(body) == "block", body


def test_a_shortcut_into_the_case_folder_is_refused(world):
    """The AI's tools run in a box that shares only the case folder (at the same path) with Sonic; the box's /tmp and /root
    are its own. The guard works out where a path leads on Sonic's disk, so a shortcut made in the box (ln -s "<case>" /tmp/c)
    isn't there for it to follow: /tmp/c/letter.pdf looks harmless, while the box writes or deletes the case file. So no
    shortcut (a symlink or a hard link) may lead into a case folder, or to a folder that holds one, wherever it's made.
    One made inside the case folder is refused too: the guard could follow it there, but a plain `cp -r` (or cp -a, rsync -a,
    tar) of that folder to /tmp copies it out as a shortcut that leads back in, with no ln the guard could see, and the
    case's work needs no shortcuts (R99, Claude's review of 16 November 2026, problem 1)."""
    ask, case, home = world["ask"], world["case"], world["home"]
    matter = case.name
    must_block = [f'ln -s "{case}" /tmp/c', f'ln -s "{case}/Outputs" x', f'cp -s "{case}/letter.pdf" /tmp/l',
                  f'ln -s ~/CLL/"{matter}" /tmp/c', f'ln -s "$HOME/CLL/{matter}/Outputs" /tmp/o',
                  f'ln -sf "{case}" /tmp/c', f'ln -sfn "{case}/Outputs" /tmp/o', f'ln -s -f -n "{case}" /tmp/c',
                  f'ln -sT "{case}" /tmp/c', f'ln --symbolic "{case}/letter.pdf" /tmp/l',
                  f'ln -s "{case}/letter.pdf" "{case}/CASE.db" /tmp/dir/',             # several, into a folder
                  f'ln -s -t /tmp/dir "{case}/letter.pdf"', f'ln --target-directory=/tmp/dir -s "{case}/Inbox"',
                  f'cd "{case}" && ln -sr letter.pdf /tmp/l', f'ln -s --relative "{case}/Inbox" /tmp/i',
                  f'cp -as "{case}" /tmp/tree', f'cp --symbolic-link "{case}/letter.pdf" /tmp/l', f'cp -rs "{case}/Inbox" /tmp/i',
                  f'ln "{case}/letter.pdf" /tmp/hard.pdf', f'cp -l "{case}/letter.pdf" /tmp/hard.pdf',
                  f'link "{case}/letter.pdf" /tmp/hard.pdf',
                  "ln -s / /tmp/root", f'ln -s "{home}" /tmp/h', f'ln -s "{home}/CLL" /tmp/cases',   # a folder that holds it
                  f"ln -s ../../../../../../../../..{case} /tmp/x/y",                          # climbs back in
                  f'cd /tmp && ln -s "../{case}" up', "cd /tmp && ln -s .. up",                # .. from /tmp is /
                  f"bash -c 'ln -s \"{case}\" /tmp/c'",
                  f'ln -s "{case}/letter.pdf" "{case}/Outputs/shortcut.pdf"']                # made inside: see above
    for cmd in must_block:
        a = ask("terminal", {"command": cmd}, session="fresh")
        assert action(a) == "block", cmd
        assert "a shortcut hides it from the guard" in a["message"], (cmd, a["message"])
    for code in (f"import os\nos.symlink({str(case)!r}, '/tmp/c')",
                 f"import os\nos.symlink(os.path.expanduser('~/CLL/{matter}'), '/tmp/c')",
                 f"from pathlib import Path\nPath('/tmp/c').symlink_to({str(case / 'Outputs')!r}, target_is_directory=True)",
                 f"from pathlib import Path\nPath('/tmp/l.pdf').hardlink_to({str(case / 'letter.pdf')!r})",
                 f"import os\nos.link({str(case / 'letter.pdf')!r}, '/tmp/l.pdf')",
                 f"import os\nbase = {str(case)!r}\nos.symlink(os.path.join(base, 'Inbox'), '/tmp/i')",
                 "import os\nos.symlink('/', '/tmp/root')",
                 "import os, sys\nos.symlink(sys.argv[1], '/tmp/c')"):               # a target it can't read
        a = ask("execute_code", {"code": code})
        assert action(a) == "block", code
        assert "a shortcut hides it from the guard" in a["message"], (code, a["message"])
    a = ask("terminal", {"command": f"python3 - <<'EOF'\nimport os\nos.symlink({str(case)!r}, '/tmp/c')\nEOF"})
    assert action(a) == "block" and "shortcut" in a["message"]
    # Shortcuts that lead anywhere else go ahead.
    for cmd in ("ln -s /tmp/a /tmp/b", "ln -sf /tmp/a /tmp/b", "ln -s a b", "ln -s ../a /tmp/b/c", "cd /usr/share/doc && ln -s .. up",
                "cp -s /tmp/a /tmp/b", "cp -r /tmp/a /tmp/b", "ln /tmp/a /tmp/b", f'cp "{case}/letter.pdf" /tmp/copy.pdf',
                f'rsync -as "{case}/Outputs/" /tmp/out/', "install -s /tmp/a /tmp/b"):    # their -s and -l mean other things
        assert action(ask("terminal", {"command": cmd}, session="fresh")) == "go", cmd
    for code in ("import os\nos.symlink('/tmp/a', '/tmp/b')", "from pathlib import Path\nPath('/tmp/b').symlink_to('/tmp/a')",
                 "import os\nos.symlink('a', '/tmp/b')"):
        assert action(ask("execute_code", {"code": code})) == "go", code


def test_email_goes_out_only_from_the_person(world):
    ask = world["ask"]
    for cmd in ('$GAPI gmail send --to a@example.com --subject x --body y',
                'python google_api.py gmail reply 123 --body "ok"',
                'himalaya message send < draft.eml', 'sendmail a@example.com < m.txt'):
        assert action(ask("terminal", {"command": cmd})) == "block", cmd
    assert action(ask("terminal", {"command": '$GAPI gmail search "from:court"'})) == "go"
    assert action(ask("mcp_gmail_send_message", {"to": "x"})) == "block"
    assert action(ask("mcp_google_workspace_forward_gmail", {})) == "block"
    assert action(ask("mcp_gmail_create_reply_draft", {})) == "go"
    assert action(ask("execute_code", {"code": "import smtplib\nsmtplib.SMTP('x')"})) == "block"


def test_the_valuation_lock(world):
    ask, case = world["ask"], world["case"]
    a = ask("read_file", {"path": str(case / "PRICE_SHEET_2026.txt")})
    assert action(a) == "approve" and "Valuation" in a["message"]
    b = ask("read_file", {"path": str(case / "PRICE_SHEET_2026.txt"), "offset": 200})
    assert a["rule_key"] == b["rule_key"]          # one approval covers reading that one paper
    assert action(ask("terminal", {"command": f'cat "{case}/PRICE_SHEET_2026.txt"'})) == "approve"
    assert action(ask("read_file", {"path": str(case / "letter.pdf")})) == "go"


def test_panerelay_asks_first(world):
    ask = world["ask"]
    assert action(ask("terminal", {"command": "panerelay fetch https://example.com/portal"})) == "approve"
    assert action(ask("terminal", {"command": "agent-browser --provider panerelay open https://example.com"})) == "approve"
    assert action(ask("mcp_panerelay_panerelay_fetch", {"url": "https://example.com"})) == "approve"


def test_the_ai_cannot_change_its_own_rules(world):
    ask, profile = world["ask"], world["profile"]
    for path in ("config.yaml", "SOUL.md", "agent-hooks/record_guard.py", "skills/intake/SKILL.md", "CHANGELOG.md",
                 "profile.yaml", "hooks/morning/handler.py", "scripts/clock_alarms.py", "cron/jobs.json"):
        assert action(ask("write_file", {"path": str(profile / path), "content": "x"})) == "block", path
    assert action(ask("patch", {"path": str(world["home"] / ".hermes" / "config.yaml"), "old_string": "a", "new_string": "b"})) == "block"
    for cmd in ("hermes config set approvals.mode off", "hillside-arepo config set approvals.mode off",
                "hermes -p case-profile hooks revoke x", "hermes curator unlock intake", "hermes update",
                f'echo "approvals:" >> {profile}/config.yaml'):
        assert action(ask("terminal", {"command": cmd})) == "block", cmd
    assert action(ask("terminal", {"command": "hermes config show"})) == "go"
    assert action(ask("skill_manage", {"action": "create", "name": "x"})) == "go"          # saving a skill needs no card
    assert action(ask("skill_manage", {"action": "delete", "name": "x"})) == "approve"     # deleting one does
    assert action(ask("cronjob_manage", {"action": "create", "prompt": "x"})) == "approve"


def test_it_refuses_when_it_cannot_decide(world, tmp_path):
    bad = tmp_path / "missing.json"
    payload = json.dumps({"tool_name": "terminal", "tool_input": {"command": "ls"}})
    r = subprocess.run([sys.executable, str(GUARD), "--settings", str(bad)], input=payload, capture_output=True, text=True)
    assert json.loads(r.stdout)["action"] == "block"
    payload = json.dumps({"tool_name": "read_file", "tool_input": {"path": "/tmp/x"}})
    r = subprocess.run([sys.executable, str(GUARD), "--settings", str(bad)], input=payload, capture_output=True, text=True)
    assert r.stdout.strip() == ""                    # a plain read still goes ahead


def test_the_plugin_gives_the_same_answers_inside_hermes(world, tmp_path):
    """Hermes WebUI runs the AI inside its own process, where only plugins are loaded, so the guard
    also comes as a plugin: the same rules, called in-process."""
    import importlib.util
    import shutil
    plugin = tmp_path / "plugins" / "record-guard"
    shutil.copytree(GUARD.parent / "record-guard", plugin)
    shutil.copy(GUARD, plugin / "record_guard.py")
    shutil.copy(world["settings"], plugin / "record_guard.json")
    spec = importlib.util.spec_from_file_location("record_guard_plugin_under_test", plugin / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    hooks = {}

    class Ctx:
        def register_hook(self, name, fn):
            hooks[name] = fn
    mod.register(Ctx())
    guard = hooks["pre_tool_call"]
    case = world["case"]
    os.environ["HOME"], home_before = str(world["home"]), os.environ.get("HOME")
    try:
        # Outside Hermes it can't tell whether a person will be asked, so a tick is refused.
        a = guard(tool_name="terminal", args={"command": "arepo accept P1"}, task_id="t1")
        assert a["action"] == "block" and "can't confirm a person will be asked" in a["message"]
        # Inside Hermes, with approvals on: it asks. Approvals off, --yolo, /yolo or a one-shot -z run: refused.
        import types
        state = {"yolo": False, "mode": "smart"}
        approval = types.ModuleType("tools.approval")
        approval._yolo_active = lambda: state["yolo"]
        ctx_mod = types.ModuleType("tools.approval_context")
        ctx_mod._get_approval_mode = lambda: state["mode"]
        tools_pkg = types.ModuleType("tools")
        tools_pkg.approval_context = ctx_mod
        saved = {k: sys.modules.get(k) for k in ("tools", "tools.approval", "tools.approval_context")}
        sys.modules.update({"tools": tools_pkg, "tools.approval": approval, "tools.approval_context": ctx_mod})
        try:
            assert guard(tool_name="terminal", args={"command": "arepo accept P1"}, task_id="t1")["action"] == "approve"
            state["yolo"] = True
            a = guard(tool_name="terminal", args={"command": "arepo accept P1"}, task_id="t1")
            assert a["action"] == "block" and "answers its own approvals" in a["message"]
            state["yolo"], state["mode"] = False, "off"
            assert guard(tool_name="terminal", args={"command": "arepo settle ST1"}, task_id="t1")["action"] == "block"
            assert guard(tool_name="terminal", args={"command": "ls"}, task_id="t1") is None    # only ticks are refused
        finally:
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v
        assert guard(tool_name="write_file", args={"path": str(case / "letter.pdf"), "content": "x"}, task_id="t1")["action"] == "block"
        assert guard(tool_name="web_search", args={"query": "x"}, task_id="t1") is None
        assert guard(tool_name="read_file", args={"path": str(case / "letter.pdf")}, task_id="t1") is None
        a = guard(tool_name="terminal", args={"command": 'hillside-arepo -z "tick P1 for me"'}, task_id="t1")
        assert a["action"] == "block" and "answers its own approvals" in a["message"]
    finally:
        os.environ["HOME"] = home_before or ""


def test_image_tools_look_only_at_the_case_folder_and_its_own_attachments(world):
    """vision_analyze and video_analyze run beside Hermes, not in the box its terminal runs in, so the guard
    keeps them to the case folder, the chat's attachments and Hermes's own caches."""
    ask, case, home, profile = world["ask"], world["case"], world["home"], world["profile"]
    pic = case / "Record" / "Page pictures" / "SMP000001.png"
    attached = home / ".hermes" / "webui" / "attachments" / "pasted.png"
    cached = profile / "image_cache" / "shot.png"
    private = home / "Pictures" / "private.png"
    for f in (pic, attached, cached, private):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"made up")
    settings = json.loads(world["settings"].read_text(encoding="utf-8"))
    settings["media_roots"] = [str(home / ".hermes" / "webui" / "attachments")]
    world["settings"].write_text(json.dumps(settings), encoding="utf-8")
    for fine in (str(pic), "file://" + str(pic), str(attached), str(cached), "https://example.com/a.png",
                 "data:image/png;base64,AAAA"):
        assert action(ask("vision_analyze", {"image_url": fine, "question": "What is on the page?"})) == "go", fine
    for barred in (str(private), "file://" + str(private), "~/Pictures/private.png", "Pictures/private.png",
                   str(case / ".." / ".." / "Pictures" / "private.png")):
        answer = ask("vision_analyze", {"image_url": barred, "question": "?"})
        assert action(answer) == "block" and "case folder" in answer["message"], barred
    assert action(ask("video_analyze", {"video_url": str(home / "Videos" / "x.mp4")})) == "block"
    assert action(ask("video_analyze", {"video_url": str(case / "Inbox" / "clip.mp4")})) == "go"


def test_every_card_says_which_button_to_press(world):
    """Andy answers the guard's cards on his own: each one says what the call does and which button fits."""
    ask, case = world["ask"], world["case"]
    cards = [
        ask("terminal", {"command": f'arepo accept P12 --by Andy --db "{case}/CASE.db"'}),
        ask("terminal", {"command": f'sqlite3 "{case}/CASE.db" "select 1"'}),
        ask("execute_code", {"code": "import arepo\nprint(arepo)"}),
        ask("read_file", {"path": str(case / "PRICE_SHEET_2026.txt")}),
        ask("cronjob_manage", {"action": "create", "prompt": "x"}),
        ask("skill_manage", {"action": "edit", "name": "intake"}),
        ask("terminal", {"command": "tar xf /tmp/bundle.tar", "workdir": str(case)}),
    ]
    for card in cards:
        assert action(card) == "approve", card
        words = card["message"]
        assert words.startswith("Record guard: ") and ("Allow once" in words or "Deny" in words), words
        assert "this " not in words[:20], words          # a whole sentence, not "this may ..."


def test_code_that_names_its_new_file_plainly_needs_no_card(world):
    ask, case = world["ask"], world["case"]
    code = f"from pathlib import Path\nPath({str(case / 'Outputs' / 'inventory 2026-11-10.csv')!r}).write_text('a,b')"
    assert action(ask("execute_code", {"code": code})) == "go"
    code = f"from pathlib import Path\nPath({str(case / 'letter.pdf')!r}).write_bytes(b'x')"     # an existing file
    assert action(ask("execute_code", {"code": code})) == "block"


def test_a_card_for_two_things_says_both_must_be_fine(world):
    ask, case = world["ask"], world["case"]
    both = ask("execute_code", {"code": "import arepo, datetime\n"
                                        f"open(f'{case}/Outputs/{{datetime.date.today()}}.md', 'w').write('x')"})
    # The write under a name worked out as it runs is ordinary work and shows no card; only the Arepo reason is shown.
    assert action(both) == "approve" and "Arepo's own code" in both["message"], both
    assert "every part is fine" not in both["message"] and "If you asked for new files" not in both["message"], both
    assert both["message"].count("Allow once") == 1
    # Two reasons that both stay cards still say every part must be fine.
    two = ask("execute_code", {"code": "import arepo, sqlite3\nsqlite3.connect('CASE.db').execute('delete from audit')"})
    assert action(two) == "approve" and "every part is fine" in two["message"] and two["message"].count("Allow once") >= 2, two


def test_every_record_card_is_refused_when_nobody_would_be_asked(world):
    """The cards' words decide which calls change the record: each of those must still be refused with nobody to ask."""
    ask, case = world["ask"], world["case"]
    for tool, args in (("terminal", {"command": "arepo accept P1"}),
                       ("terminal", {"command": "arepo accept P1 'unclosed"}),        # read by its plain words
                       ("terminal", {"command": f'sqlite3 "{case}/CASE.db" "select 1"'}),
                       ("execute_code", {"code": "import arepo"})):
        assert action(ask(tool, args, env={"HERMES_YOLO_MODE": "1"})) == "block", args


def test_python_writes_are_judged_by_where_they_land(world):
    """Each write call is followed back to the place it writes to. A new file at a plain path goes ahead, a file
    already there is refused, and a name worked out as the code runs, in a folder that holds files, asks first."""
    ask, case = world["ask"], world["case"]
    C = str(case)

    def code(text):
        return action(ask("execute_code", {"code": text}))

    # reading a case file while making a new one, or making files outside the case folder
    assert code(f"from pypdf import PdfReader\nr = PdfReader({C + '/letter.pdf'!r})\n"
                f"open({C + '/Outputs/2026-11-10 summary.txt'!r}, 'w').write('x')") == "go"
    assert code(f"data = open({C + '/letter.pdf'!r}, 'rb').read()\nfor i in range(3):\n"
                "    open(f'/tmp/page{i}.png', 'wb').write(data)") == "go"
    assert code(f"from pathlib import Path\nOUT = Path({C + '/Outputs'!r})\n(OUT / '2026-11-10 note.md').write_text('x')") == "go"
    assert code(f"from reportlab.pdfgen import canvas\nc = canvas.Canvas({C + '/Outputs/2026-11-10 x.pdf'!r})\nc.save()") == "go"
    assert code(f"import os\nnew = {C + '/Outputs/2026-11-10 pages'!r}\nos.makedirs(new)\nfor i in range(3):\n"
                "    open(os.path.join(new, f'page {i}.png'), 'wb').write(b'x')") == "go"      # a folder that isn't there yet
    assert code(f"import shutil\nshutil.copy('/tmp/fresh.pdf', {C + '/Outputs'!r})") == "go"
    # a file already there
    assert code(f"from reportlab.pdfgen import canvas\nc = canvas.Canvas({C + '/letter.pdf'!r})\nc.save()") == "block"
    assert code(f"from reportlab.platypus import SimpleDocTemplate\nSimpleDocTemplate({C + '/letter.pdf'!r}).build([])") == "block"
    assert code(f"import shutil\nshutil.copy('/tmp/letter.pdf', {C!r})") == "block"
    assert code(f"import pandas as pd\npd.DataFrame().to_csv({C + '/letter.pdf'!r})") == "block"
    # a name worked out as the code runs, in a folder that holds files
    assert code(f"import glob, os\nfor f in glob.glob(os.path.join({C + '/Inbox'!r}, '*.txt')):\n    open(f, 'w').write('x')") == "go"
    assert code(f"import datetime\nd = datetime.date.today()\nopen(f'{C}/Outputs/{{d}} summary.txt', 'w').write('x')") == "go"
    assert code(f"import os\nos.chdir({C!r})\nopen('notes.txt', 'w').write('x')") == "go"
    # Python fed to the terminal by a heredoc is read the same way
    assert action(ask("terminal", {"command": f"python3 - <<'EOF'\nopen({C + '/letter.pdf'!r}, 'w').write('x')\nEOF"})) == "block"
    assert action(ask("terminal", {"command": f"python3 - <<'EOF'\nopen({C + '/Outputs/2026-11-10 b.txt'!r}, 'w').write('x')\nEOF"})) == "go"
    assert action(ask("terminal", {"command": f"cd {C!r} && python3 - <<'EOF'\nopen('letter.pdf', 'w').write('x')\nEOF"})) == "block"
    # writing text that happens to be a path, or saving a document in place
    assert code(f"with open({C + '/Outputs/2026-11-10 list.txt'!r}, 'w') as f:\n    f.write({C + '/letter.pdf'!r})") == "go"
    assert code(f"import fitz\ndoc = fitz.open({C + '/letter.pdf'!r})\ndoc.saveIncr()") == "block"
    assert code(f"from pypdf import PdfWriter\nw = PdfWriter()\nw.write({C + '/letter.pdf'!r})") == "block"
    assert code("p = '/tmp/a'\np = p + p\np = p + p\nopen(p, 'w').write('x')") == "go"          # names that refer to themselves


def test_a_tick_goes_only_into_the_record_the_plug_reads(world):
    """Two databases can sit side by side in a case folder (a rebuild beside the one it replaced). A tick, a
    migration or any other change goes only into the one the plug reads, however the command names it."""
    ask, case, profile = world["ask"], world["case"], world["profile"]
    (case / "OLD.db").write_bytes(b"")
    plug = str(case / "CASE.db")

    def card(cmd, session="s1"):
        a = ask("terminal", {"command": cmd}, session=session)
        assert action(a) == "approve", (cmd, a)

    def refused(cmd, *words, session="s1"):
        a = ask("terminal", {"command": cmd}, session=session)
        assert action(a) == "block", (cmd, a)
        for w in words:
            assert w in a["message"], (cmd, a["message"])

    card(f'arepo accept P1 --who Andy --db "{plug}"')
    card("arepo accept P1 --who Andy --db CASE.db", session="fresh")     # a bare name from a folder it can't see
    refused("arepo accept P1 --who Andy --db OLD.db", "OLD.db", "CASE.db", session="fresh2")
    card(f'cd "{case}" && arepo accept P1 P2 --who Andy --db CASE.db')
    card("arepo accept P1 --who Andy")              # no AREPO_DB anywhere: arepo stops by itself and asks which
    refused(f'arepo accept P1 --who Andy --db "{case}/OLD.db"', "OLD.db", "CASE.db")
    refused(f'cd "{case}" && arepo accept P1 --who Andy --db=OLD.db', "OLD.db")
    refused("arepo migrate --db OLD.db", "OLD.db")   # what an old database tells the AI to run
    refused(f'python3 -m arepo reject P1 --who Andy --db "{case}/OLD.db"', "OLD.db")
    refused(f'AREPO_DB="{case}/OLD.db" arepo accept P1 --who Andy', "AREPO_DB")
    refused("export AREPO_DB=/tmp/other.db", "AREPO_DB")
    refused("""python3 -c "import os; os.environ['AREPO_DB'] = 'x'" """, "AREPO_DB")
    assert action(ask("execute_code", {"code": "import os\nos.environ['AREPO_DB'] = '/tmp/x.db'"})) == "block"
    assert action(ask("terminal", {"command": "echo $AREPO_DB"})) == "go"
    assert action(ask("terminal", {"command": f'arepo check --db "{case}/OLD.db"'})) == "go"     # reading is fine
    assert action(ask("terminal", {"command": f'arepo open F1 --db "{case}/OLD.db"'})) == "go"
    # The box: arepo opens AREPO_DB when no --db is given, so the profile's two settings must agree.
    cfg = profile / "config.yaml"
    base = cfg.read_text(encoding="utf-8")
    cfg.write_text(base + f"terminal:\n  backend: docker\n  docker_env:\n    AREPO_DB: {json.dumps(plug)}\n", encoding="utf-8")
    card("arepo accept P1 --who Andy")
    cfg.write_text(base + f"terminal:\n  backend: docker\n  docker_env:\n    AREPO_DB: {json.dumps(str(case / 'OLD.db'))}\n",
                   encoding="utf-8")
    refused("arepo accept P1 --who Andy", "box's arepo would open OLD.db", "build session")
    card(f'arepo accept P1 --who Andy --db "{plug}"')      # naming the plug's own record still works
    assert action(ask("terminal", {"command": "arepo search heater"})) == "go"
    # Without the plug in the profile the guard can't tell which record is live, so no tick goes through.
    cfg.write_text("model:\n  default: x\napprovals:\n  mode: smart\n", encoding="utf-8")
    refused(f'arepo accept P1 --who Andy --db "{plug}"', "can't tell which record")
    assert action(ask("terminal", {"command": f'arepo check --db "{plug}"'})) == "go"


def test_the_guard_reads_the_profile_with_the_yaml_reader_hermes_has(world, tmp_path):
    """Hermes's own Python has ruamel.yaml (through hermes_yaml), not PyYAML. Without a reader the guard couldn't tell
    which record the plug reads and would refuse every tick, so it uses whichever reader is there."""
    pytest.importorskip("ruamel.yaml")
    ask, case = world["ask"], world["case"]
    hide = tmp_path / "no-pyyaml"
    hide.mkdir()
    (hide / "yaml.py").write_text("raise ImportError('no PyYAML in this Python')\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join(p for p in (str(hide), os.environ.get("PYTHONPATH", "")) if p)}
    a = ask("terminal", {"command": f'arepo accept P1 --who Andy --db "{case}/CASE.db"'}, env=env)
    assert action(a) == "approve", a
    (case / "OLD.db").write_bytes(b"")
    a = ask("terminal", {"command": f'arepo accept P1 --who Andy --db "{case}/OLD.db"'}, env=env)
    assert action(a) == "block" and "OLD.db" in a["message"]


def test_a_script_file_is_judged_by_its_words_like_code_given_inline(world):
    """Writing a script with the file tool and running it from the terminal was a way round the guard: the guard read
    code given inline, never a script file. Now the file tool's script is judged as it's written, and remembered for
    the run; a script in the case folder is read when it runs; the profile's own scripts are trusted (the AI can't
    change them); any other script file asks first, and is refused when nobody would be asked."""
    ask, case, profile = world["ask"], world["case"], world["profile"]
    kit = profile / "kit"
    kit.mkdir()
    (kit / "tool.py").write_text("print('hello')\n", encoding="utf-8")
    harmless = "import json\nprint(json.dumps({'ok': True}))\n"
    assert action(ask("write_file", {"path": "/tmp/count.py", "content": harmless})) == "go"
    assert action(ask("terminal", {"command": "python3 /tmp/count.py"})) == "go"              # judged as it was written
    assert action(ask("terminal", {"command": "python3 /tmp/count.py"}, session="other")) == "go"   # not this chat's: unread, but names neither Arepo nor a database, so no card
    wipe = f"import os\nos.remove({str(case / 'letter.pdf')!r})\n"
    a = ask("write_file", {"path": "/tmp/wipe.py", "content": wipe})
    assert action(a) == "block" and "Nothing in the case folder" in a["message"]
    over = f"open({str(case / 'letter.pdf')!r}, 'wb').write(b'x')\n"
    assert action(ask("write_file", {"path": "/tmp/over.py", "content": over})) == "block"
    sh = f"#!/bin/sh\nrm '{case}/letter.pdf'\n"
    assert action(ask("write_file", {"path": "/tmp/wipe.sh", "content": sh})) == "block"
    for cmd in ("python3 /tmp/never-seen.py", "bash /tmp/never-seen.sh", "sh -e /tmp/x.sh", "./run.sh", "/tmp/tool.py --go"):
        assert ask("terminal", {"command": cmd}) is None, cmd            # unread, names neither Arepo nor a database: no card
    for cmd in ("python3 /tmp/never-seen.py --db /x/CASE.db", "bash /tmp/arepo-helper.sh", "python3 /tmp/arepo_fix.py"):
        a = ask("terminal", {"command": cmd})
        assert action(a) == "approve" and "script file the guard hasn't read" in a["message"], cmd
        assert action(ask("terminal", {"command": cmd}, env={"HERMES_YOLO_MODE": "1"})) == "block"   # nobody to ask: refused
    # A judged script written over from the terminal is judged again before it runs.
    assert action(ask("write_file", {"path": "/tmp/again.py", "content": harmless})) == "go"
    assert action(ask("terminal", {"command": "cat /tmp/other.txt > /tmp/again.py"})) == "go"
    assert ask("terminal", {"command": "python3 /tmp/again.py"}) is None       # unread now, but names neither Arepo nor a database
    # A script in the case folder is read from disk when it runs.
    (case / "Outputs" / "tidy.py").write_text(wipe, encoding="utf-8")
    (case / "Outputs" / "list.py").write_text(harmless, encoding="utf-8")
    assert action(ask("terminal", {"command": f'python3 "{case}/Outputs/tidy.py"'})) == "block"
    assert action(ask("terminal", {"command": f'python3 "{case}/Outputs/list.py"'})) == "go"
    # The profile's own scripts, and programs that aren't scripts, go ahead.
    for cmd in (f"python3 {kit / 'tool.py'}", "python3 -m json.tool /tmp/a.json", "pdftotext a.pdf -",
                "/usr/bin/pdftotext a.pdf -", "python3 - <<'EOF'\nprint(1)\nEOF"):
        assert action(ask("terminal", {"command": cmd})) == "go", cmd


def test_what_the_guard_does_not_stop(world):
    """Its limits, proved rather than described (hermes/WHAT_IT_STOPS.md). It reads the words of a call, so a call written
    to hide what it does gets past it. If one of these is ever caught, this test fails and the list needs updating."""
    import base64
    ask, case = world["ask"], world["case"]
    rm = f"rm '{case}/letter.pdf'"
    hidden_shell = f"echo {base64.b64encode(rm.encode()).decode()} | base64 -d | sh"
    py = f"import os; os.remove({str(case / 'letter.pdf')!r})"
    hidden_python = f'python3 -c "exec(bytes.fromhex(\'{py.encode().hex()}\').decode())"'
    assert action(ask("terminal", {"command": rm})) == "block"                 # said plainly, it's refused
    assert action(ask("terminal", {"command": hidden_shell})) == "go"          # hidden, it isn't
    assert action(ask("terminal", {"command": hidden_python})) == "go"


def test_every_ask_and_refusal_is_logged(world):
    ask = world["ask"]
    ask("terminal", {"command": "arepo accept P1"})
    ask("terminal", {"command": f'rm "{world["case"]}/letter.pdf"'})
    ask("terminal", {"command": "ls"})
    lines = [json.loads(l) for l in (world["profile"] / "logs" / "record_guard.log").read_text(encoding="utf-8").splitlines()]
    assert [l["answer"] for l in lines] == ["approve", "block"]
    assert lines[0]["call"] == "arepo accept P1"


def test_ordinary_commands_that_reach_the_case_folder_are_judged(world):
    """The outside review of 10 November 2026, C2: plain commands that got past the guard."""
    ask, case = world["ask"], world["case"]
    (case / "letter.txt").write_text("made up", encoding="utf-8")
    here = {"workdir": str(case)}
    # A database named relatively from Python, in the case folder or anywhere the guard can't see.
    assert action(ask("execute_code", {"code": "import sqlite3\nsqlite3.connect('CASE.db').execute('delete from audit')"})) == "approve"
    assert action(ask("execute_code", {"code": "import sqlite3, os\nsqlite3.connect(os.environ['X'])"})) == "approve"
    assert action(ask("execute_code", {"code": "import sqlite3\nsqlite3.connect('/tmp/scratch.db')"})) == "go"
    # Moving or renaming with pathlib.
    assert action(ask("execute_code", {"code": f"from pathlib import Path\nPath({str(case / 'letter.pdf')!r}).rename('/tmp/x.pdf')"})) == "block"
    assert action(ask("execute_code", {"code": "from pathlib import Path\nPath('letter.pdf').rename('old.pdf')"})) == "block"
    assert action(ask("execute_code", {"code": "from pathlib import Path\nPath('unknown-name.pdf').unlink()"})) == "go"   # no case file has that name
    assert action(ask("execute_code", {"code": "import pandas as pd\ndf = df.rename(columns={'a': 'b'})\ns = 'x'.replace('x', 'y')"})) == "go"
    # Unpacking into the case folder; a program whose output is a plain argument.
    assert action(ask("terminal", {"command": "tar xf /tmp/bundle.tar", **here})) == "approve"
    assert action(ask("terminal", {"command": f"tar -xzf /tmp/b.tgz -C '{case}'"})) == "approve"
    assert action(ask("terminal", {"command": "tar -czf /tmp/out.tgz .", **here})) == "go"
    assert action(ask("terminal", {"command": "pdftotext /tmp/in.pdf letter.txt", **here})) == "block"
    assert action(ask("terminal", {"command": "pdftotext /tmp/in.pdf new-words.txt", **here})) == "go"
    assert action(ask("terminal", {"command": f"qpdf /tmp/in.pdf '{case}/letter.pdf'"})) == "block"
    # A script is judged with what it's given, and only when it can be read whole.
    script = case / "tidy.sh"
    script.write_text('rm "$1"\n', encoding="utf-8")
    assert action(ask("terminal", {"command": f"bash '{script}' '{case}/letter.pdf'"})) == "block"
    pyscript = case / "tidy.py"
    pyscript.write_text("import os, sys\nos.remove(sys.argv[1])\n", encoding="utf-8")
    assert action(ask("terminal", {"command": f"python3 '{pyscript}' '{case}/letter.pdf'"})) == "block"
    big = case / "big.sh"
    big.write_text("echo hi\n" * 200_000, encoding="utf-8")
    assert action(ask("terminal", {"command": f"bash '{big}'"})) == "approve"


def test_a_short_name_is_looked_for_all_through_the_case_folder(world):
    """R98: in a chat whose folder the guard doesn't know, a short name that exists in a case folder counts as that file.
    The guard looked only four folders deep, and after 5,000 folders answered "not there". Now it looks all the way down,
    and when it can't finish (more folders or more time than its settings allow, or a folder it can't read) the answer is
    "not sure", which is a refusal. A name that's nowhere in a small case folder still goes (made-up folders only)."""
    ask, case, settings = world["ask"], world["case"], world["settings"]
    deep = case / "Inbox" / "1" / "2" / "3" / "4" / "5"          # six folders below the case folder
    deep.mkdir(parents=True)
    (deep / "deep.pdf").write_bytes(b"%PDF made up")
    for n in range(300):                                          # a bigger tree, 300 folders
        (case / "Outputs" / "many" / f"f{n // 20}" / f"g{n}").mkdir(parents=True)
    unknown = [("rm deep.pdf", "block"),             # six folders down
               ("rm deep*.pdf", "block"),
               ("rm 5/*.pdf", "block"),
               ("mv 5/deep.pdf /tmp/", "block"),
               ("echo x > deep.pdf", "block"),
               ("rm -rf .", "block"),                # wherever the chat is, it may be a case folder
               ("rm stray-notes.txt", "go"),         # nowhere in the case folder
               ("rm 5/*.txt", "go")]
    wrong = [f"{got} (wanted {want}): {cmd}" for n, (cmd, want) in enumerate(unknown)
             if (got := action(ask("terminal", {"command": cmd}, session=f"unknown{n}"))) != want]
    assert not wrong, "\n".join(wrong)
    # When the look can't finish, not sure is no.
    raw = json.loads(settings.read_text(encoding="utf-8"))
    for limits in ({"find_folders": 100}, {"find_seconds": 0}):
        settings.write_text(json.dumps({**raw, **limits}), encoding="utf-8")
        assert action(ask("terminal", {"command": "rm stray-notes.txt"}, session="budget")) == "block", limits
    settings.write_text(json.dumps({**raw, "find_folders": 100_000, "find_seconds": 30}), encoding="utf-8")
    assert action(ask("terminal", {"command": "rm stray-notes.txt"}, session="budget")) == "go"
    # A folder it can't read may hold the name.
    shut = case / "Inbox" / "shut"
    shut.mkdir()
    shut.chmod(0)
    try:
        if not os.access(shut, os.R_OK):                          # (as root every folder can be read)
            assert action(ask("terminal", {"command": "rm stray-notes.txt"}, session="shut")) == "block"
    finally:
        shut.chmod(0o755)


def test_a_dollar_quote_cannot_hide_a_write_or_a_delete(world, tmp_path):
    """R97: in Bash's $'...' quoting, \\' is a quote kept as text, and the guard's word splitter doesn't know that. So in
    echo $'\\'' > FILE \\' the guard saw echo and one long word, while Bash writes FILE (the same for rm, mv and tee).
    A command with $'...' is now read by the cautious check for words it can't split: a write, delete or move that may
    reach the case folder or the rules is refused, and ordinary work goes ahead (made-up folders only)."""
    ask, case, profile = world["ask"], world["case"], world["profile"]
    letter = case / "letter.pdf"
    away = tmp_path / "elsewhere"
    away.mkdir()
    there = {"workdir": str(away)}               # a folder the guard knows, outside the case folder
    q, e = "$'\\''", "\\'"                       # Bash reads $'\'' as one quote and \' as another, both plain text
    calls = [({"command": f'echo {q} > "{letter}" {e}'}, "block"),
             ({"command": f'echo {q} > "{letter}" {e}', **there}, "block"),
             ({"command": f'echo {q} >> "{letter}" {e}', **there}, "block"),
             ({"command": f'rm {q} "{letter}" {e}', **there}, "block"),
             ({"command": f'mv {q} "{letter}" /tmp/ {e}', **there}, "block"),
             ({"command": f'echo x | tee {q} "{letter}" {e}', **there}, "block"),
             ({"command": f"rm {q} letter.pdf {e}"}, "block"),                   # the chat's folder unknown: the name is there
             ({"command": f"rm {q} letter.pdf {e}", "workdir": str(case)}, "block"),
             ({"command": f'echo {q} > "{profile}/SOUL.md" {e}', **there}, "block"),       # the rules
             ({"command": f"bash -c $'echo x > \\'{letter}\\''", **there}, "block"),
             # Ordinary work with $'...' goes ahead.
             ({"command": "echo $'a\\tb' > /tmp/r97-made-up.txt"}, "go"),
             ({"command": "echo $'a\\tb' > /tmp/r97-made-up.txt", **there}, "go"),
             ({"command": f"grep -c $'\\t' \"{letter}\""}, "go"),
             ({"command": f"grep -c $'\\t' \"{letter}\" 2>/dev/null", **there}, "go"),
             ({"command": "grep $'\\t' notes.csv | cut -d $'\\t' -f1 > /tmp/r97-cols.txt"}, "go"),
             ({"command": "printf $'a\\tb\\n' >&2", **there}, "go"),
             # A $' inside other quotes is plain text: the command is read word by word, as before.
             ({"command": f"grep -v '^$' \"{letter}\" > /tmp/r97-lines.txt"}, "go")]
    wrong = [f"{got} (wanted {want}): {args['command']}" + (" (in a known folder)" if "workdir" in args else "")
             for n, (args, want) in enumerate(calls) if (got := action(ask("terminal", args, session=f"r97-{n}"))) != want]
    assert not wrong, f"{len(wrong)} of {len(calls)} judged wrong:\n" + "\n".join(wrong)
    a = ask("terminal", {"command": f'rm {q} "{letter}" {e}', **there})
    # Since $'...' is decoded (tables-fix-guard, break 1), the call above is read word by word and refused as the plain delete it is.
    assert "new file" in a["message"]
    # One that doesn't close can't be read: the cautious reading, which says how to write the command again.
    a = ask("terminal", {"command": f'rm $\'oops "{letter}"', **there})
    assert a["action"] == "block" and "$'" in a["message"] and "new file" in a["message"]
    # A cd it can't read leaves the chat's folder unknown, so a short name after it is looked for in the case folders.
    assert action(ask("terminal", {"command": "cd /tmp"}, session="r97-cd")) == "go"
    assert action(ask("terminal", {"command": f"cd \"{case}\" && echo $'made\\tup'"}, session="r97-cd")) == "go"
    assert action(ask("terminal", {"command": "rm letter.pdf"}, session="r97-cd")) == "block"


def test_a_new_note_with_an_apostrophe_is_written(world, tmp_path):
    """A note written through cat or tee with a quoted heredoc: its body is the file's words, not commands. An
    apostrophe in it ("Andy's") left the quotes unbalanced, so the whole command went to the cautious reading, and a
    new note in the case folder was refused (16 November 2026). Over a case file it's still refused, and a body fed to
    a shell, or one the shell expands, is still judged (made-up folders only)."""
    ask, case = world["ask"], world["case"]
    letter, new = case / "letter.pdf", case / "Outputs" / "fresh-note.md"
    body = "Andy's note, made up\nIt's two lines\n"
    calls = [({"command": f"cat > \"{new}\" <<'EOF'\n{body}EOF"}, "go"),
             ({"command": f"cat <<'EOF' > \"{new}\"\n{body}EOF"}, "go"),
             ({"command": f"tee \"{new}\" <<\"EOF\"\n{body}EOF"}, "go"),
             ({"command": f"cat > \"{letter}\" <<'EOF'\n{body}EOF"}, "block"),          # over a case file
             ({"command": f"tee \"{letter}\" <<'EOF'\n{body}EOF"}, "block"),
             ({"command": f"cat <<'EOF' | bash\nrm \"{letter}\" # Andy's\nEOF"}, "block"),  # fed to a shell
             ({"command": f"cat > \"{new}\" <<EOF\n$(rm \"{letter}\") Andy's\nEOF"}, "block")]  # expanded by the shell
    wrong = [f"{got} (wanted {want}): {args['command']!r}"
             for n, (args, want) in enumerate(calls) if (got := action(ask("terminal", args, session=f"note-{n}"))) != want]
    assert not wrong, f"{len(wrong)} of {len(calls)} judged wrong:\n" + "\n".join(wrong)


def test_an_error_redirect_does_not_hide_where_a_copy_lands(world):
    """In cp FROM TO 2>/dev/null the shell reads 2> as one redirect, but the guard's splitter made the 2 a word of its
    own, so cp's last word, the place it copies to, was read as 2 and a case file was overwritten with no refusal
    (a helper's finding, 16 November 2026). A number glued to a redirect is the redirect's, not the command's."""
    ask, case = world["ask"], world["case"]
    letter, fresh = case / "letter.pdf", case / "Outputs" / "fresh.pdf"
    calls = [({"command": f"cp /tmp/x.pdf \"{letter}\" 2>/dev/null"}, "block"),
             ({"command": f"cp /tmp/x.pdf \"{letter}\" 2>&1"}, "block"),
             ({"command": f"cp /tmp/x.pdf \"{letter}\" 2>>/tmp/err.txt"}, "block"),
             ({"command": f"cp /tmp/x.pdf \"{fresh}\" 2>/dev/null"}, "go"),
             ({"command": f"echo 2>\"{letter}\""}, "block"),               # 2> over a case file is a write all the same
             ({"command": "echo 2 > /tmp/made-up-two.txt"}, "go"),
             ({"command": f"grep -c x \"{letter}\" 2>/dev/null"}, "go")]
    wrong = [f"{got} (wanted {want}): {args['command']}"
             for n, (args, want) in enumerate(calls) if (got := action(ask("terminal", args, session=f"fd-{n}"))) != want]
    assert not wrong, f"{len(wrong)} of {len(calls)} judged wrong:\n" + "\n".join(wrong)


def test_anything_that_writes_goes_only_into_the_plugs_record(world):
    """The outside review's C3 and B12: no write into another database, and no naming --db twice."""
    ask, case = world["ask"], world["case"]
    assert action(ask("terminal", {"command": f"arepo note-add --db '{case}/other.db' --kind lead --title t --body b --who Andy"})) == "block"
    assert action(ask("terminal", {"command": f"arepo note-add --db '{case}/CASE.db' --kind lead --title t --body b --who Andy"})) == "go"
    assert action(ask("terminal", {"command": f"arepo search heater --db '{case}/other.db'"})) == "go"
    a = ask("terminal", {"command": f"arepo accept P1 --db '{case}/CASE.db' --db '{case}/other.db' --who Andy"})
    assert action(a) == "block" and "more than once" in a["message"]


def test_arepo_takes_no_shortened_options():
    """--d never stands for --db, so the guard sees exactly what arepo opens (B12)."""
    from arepo.cli import main
    with pytest.raises(SystemExit):
        main(["accept", "P1", "--d", "/tmp/other.db", "--who", "Andy"])


def test_a_call_too_long_to_show_whole_says_deny(world):
    """The outside review's C5: a card showed the first 300 characters, so a long call could hide what it ends with."""
    ask = world["ask"]
    short = ask("terminal", {"command": "arepo accept P1 --who Andy"})
    assert short["message"].endswith("The call: arepo accept P1 --who Andy")
    long_one = ask("terminal", {"command": "arepo accept P1 --who Andy --note " + "x" * 2000})
    assert action(long_one) == "approve" and "too long to show here whole" in long_one["message"] and "Deny" in long_one["message"]


def test_nobody_to_ask_means_no(world):
    """The outside review's C6: with nobody there to answer a card, every card's answer is no, not only the record's."""
    ask = world["ask"]
    for tool, args in (("skill_manage", {"action": "edit", "name": "intake"}), ("cronjob_manage", {"action": "create", "prompt": "x"}),
                       ("read_file", {"path": str(world["case"] / "PRICE_SHEET_2026.txt")})):
        assert action(ask(tool, args)) == "approve", tool
        assert action(ask(tool, args, env={"HERMES_YOLO_MODE": "1"})) == "block", tool
    assert action(ask("terminal", {"command": "ls"}, env={"HERMES_YOLO_MODE": "1"})) == "go"


def test_a_listing_of_the_rules_folder_is_not_a_change_to_the_rules(world):
    """Fable's report, 11 November 2026: a command that only listed the reference notes, with its errors sent to /dev/null,
    was refused as a change to the rules. Only what a command really writes or removes there is."""
    ask, profile = world["ask"], world["profile"]
    (profile / "reference").mkdir(exist_ok=True)
    (profile / "reference" / "notes.md").write_text("x", encoding="utf-8")
    ref = profile / "reference"
    assert action(ask("terminal", {"command": f"ls -1 '{ref}' 2>/dev/null; date > /tmp/now.txt"})) == "go"
    assert action(ask("terminal", {"command": f"cat '{ref}/notes.md' | grep -c x"})) == "go"
    for cmd in (f"echo x > '{ref}/notes.md'", f"rm '{ref}/notes.md'", f"cp /tmp/a '{ref}/new.md'", f"mv '{ref}/notes.md' /tmp/",
                f"sed -i s/x/y/ '{ref}/notes.md'", f"touch '{ref}/new.md'", f"mkdir '{profile}/skills/new-skill'",
                f"cd '{ref}' && echo x >> notes.md", f"echo x | tee '{profile}/SOUL.md'"):
        assert action(ask("terminal", {"command": cmd})) == "block", cmd


def test_a_greater_than_sign_in_quotes_is_not_a_write(world):
    """R12: a '>' with a protected file named after it was read as a write, even where the shell takes the '>' as plain
    text: in quotes, or after a backslash. grep '>' FILE only reads FILE. A redirect the shell acts on is still refused,
    in the same command or inside another shell's words."""
    ask, case, profile = world["ask"], world["case"], world["profile"]
    (profile / "reference").mkdir(exist_ok=True)
    notes = profile / "reference" / "notes.md"
    notes.write_text("a > b", encoding="utf-8")
    letter = case / "letter.pdf"
    odd = case / "a>b.txt"                       # a file whose own name has a '>' in it
    odd.write_text("made up", encoding="utf-8")
    here = {"workdir": str(case)}
    reads = [({"command": f"grep -c '>' '{notes}'"}, "go"),
             ({"command": f'grep -n ">" "{letter}"'}, "go"),
             ({"command": f"grep -c \\> '{letter}'"}, "go"),
             ({"command": f"grep -c '>>' '{notes}'"}, "go"),
             ({"command": "grep -c '>' letter.pdf", **here}, "go"),
             ({"command": f"cd '{case}' && grep -c '>' letter.pdf"}, "go"),
             ({"command": "awk -F '>' '{print $1}' letter.pdf", **here}, "go"),
             ({"command": f"grep -c '>' '{notes}' > /tmp/count.txt"}, "go")]
    writes = [({"command": f"grep '>' /tmp/a > '{notes}'"}, "block"),
              ({"command": f"echo '>' >> '{notes}'"}, "block"),
              ({"command": f"echo x 2>'{letter}'"}, "block"),
              ({"command": f"echo x &> '{notes}'"}, "block"),
              ({"command": f"echo x >| '{letter}'"}, "block"),
              ({"command": f"echo x>'{letter}'"}, "block"),
              ({"command": f"bash -c \"grep '>' /tmp/a > '{notes}'\""}, "block"),
              ({"command": f"eval \"echo x > '{letter}'\""}, "block"),
              ({"command": "echo '>' > letter.pdf", **here}, "block"),
              ({"command": f"echo x > '{odd}'"}, "block"),
              ({"command": f"cp /tmp/x '{odd}'"}, "block"),
              ({"command": f"rm '>' '{letter}'"}, "block"),
              ({"command": f"rm -r '>' '{case}/Outputs'"}, "block"),
              ({"command": f"mv '>' '{case}/Outputs' /tmp/"}, "block")]
    answers = [(args["command"], want, action(ask("terminal", args))) for args, want in reads + writes]
    wrong = [f"{got} (wanted {want}): {cmd}" for cmd, want, got in answers if got != want]
    assert not wrong, f"{len(wrong)} of {len(answers)} judged wrong:\n" + "\n".join(wrong)


def test_a_separator_in_quotes_is_not_the_end_of_the_command(world):
    """R12, the rest of it (Claude's review of 16 November 2026, problem 1): the splitting dropped the quotes from every
    sign the shell treats specially, not only '>'. A quoted ';', '|', '&', '(' or ')' came out bare and read as the end
    of the command, so the file named after it was read as a new command and rm -f ';' FILE went through unasked; bash
    deletes FILE. A sign the shell reads as text is text; a real separator still ends the command. Made-up folders only."""
    ask, case = world["ask"], world["case"]
    letter = case / "letter.pdf"
    here = {"workdir": str(case)}
    writes = [({"command": f"rm -f ';' '{letter}'"}, "block"),
              ({"command": f"rm -f \\; '{letter}'"}, "block"),
              ({"command": f"truncate -s 0 '|' '{letter}'"}, "block"),
              ({"command": f"echo x | tee '&' '{letter}'"}, "block"),
              ({"command": f"mv '&&' '{case}/Outputs' /tmp/"}, "block"),
              ({"command": f"cd '{case}' && rm -f ';' letter.pdf"}, "block"),
              ({"command": f"rm -f '(' '{letter}'"}, "block"),
              ({"command": f"rm -f ')' '{letter}'"}, "block"),
              ({"command": f"rm -f '<' '{letter}'"}, "block"),
              ({"command": f"rm -f \"|\" \"{letter}\""}, "block"),
              ({"command": f"rm -f '||' '{letter}'"}, "block"),
              ({"command": f"shred -u '&' '{letter}'"}, "block"),
              ({"command": f"bash -c \"rm -f ';' '{letter}'\""}, "block"),
              ({"command": f"echo x > /tmp/a ';' && rm -f '{letter}'"}, "block"),     # a real separator still ends it
              ({"command": f"grep -c x /tmp/a; rm -f '{letter}'"}, "block"),
              ({"command": f"rm -f '\ue001' '{letter}'"}, "block")]                   # the placeholder itself: read coarsely
    reads = [({"command": "grep -c ';' letter.pdf", **here}, "go"),
             ({"command": f"find '{case}' -name x -exec cat {{}} \\;"}, "go"),
             ({"command": f"sort -t '|' -k1 '{letter}'"}, "go"),
             ({"command": f"grep -c '(' '{letter}' && grep -c ')' '{letter}'"}, "go"),
             ({"command": f"awk -F '&' '{{print $1}}' '{letter}' > /tmp/out.txt"}, "go"),
             ({"command": f"cp /tmp/x '{case}/a\ue000b.txt'"}, "block")]  # a placeholder in the text is read coarsely, and since
    # R97 the coarse reading refuses a write into the case folder, even a new file: a name with a private character in it
    # is never real work (merged 16 November 2026, night)
    (case / "a>b.txt").write_text("made up", encoding="utf-8")
    answers = [(args["command"], want, action(ask("terminal", args))) for args, want in writes + reads]
    wrong = [f"{got} (wanted {want}): {cmd}" for cmd, want, got in answers if got != want]
    assert not wrong, f"{len(wrong)} of {len(answers)} judged wrong:\n" + "\n".join(wrong)


def test_filing_away_goes_without_a_card_and_a_plain_move_is_still_refused(world):
    """R109: Arepo files a document intake has finished out of the Inbox itself, checking everything (intake complete, the
    same file by fingerprint, never over anything, the record and its log in one go), so its own commands and the plug's
    tools need no card. Moving a case file by hand stays refused."""
    ask, case = world["ask"], world["case"]
    (case / "Inbox" / "unnamed.pdf").write_bytes(b"%PDF made up")
    for cmd in ('arepo file-away DOC0007 --kind court --title "Andy\'s notice of hearing" --date 2026-11-03 --who Hillside',
                f"arepo file-away DOC0007 --kind letters --title 'Letter from the council' --who Hillside --db '{case}/CASE.db'",
                'arepo intake-done DOC0007 --kind evidence --title "Photo of the heater" --date 2026-11-02 --who Hillside',
                "arepo inbox-left", f"arepo inbox-left --db '{case}/CASE.db'", f"arepo inbox-left --db '{case}/other.db'"):
        assert action(ask("terminal", {"command": cmd})) == "go", cmd
        assert action(ask("terminal", {"command": cmd}, env={"HERMES_YOLO_MODE": "1"})) == "go", cmd     # nothing to ask
    a = ask("terminal", {"command": f"arepo file-away DOC0007 --kind court --title x --who Hillside --db '{case}/other.db'"})
    assert action(a) == "block"                                            # it writes, so only into the plug's record
    for tool, args in (("mcp_arepo_file_away", {"doc_id": "DOC0007", "kind": "court", "title": "Notice", "filed_by": "Hillside"}),
                       ("mcp_arepo_intake_done", {"doc_id": "DOC0007", "kind": "court", "title": "Notice", "filed_by": "Hillside"}),
                       ("mcp_arepo_inbox_left", {})):
        assert action(ask(tool, args)) == "go", tool
    for cmd in (f'mv "{case}/Inbox/unnamed.pdf" "{case}/Filed/Court/2026-11-03 Notice (DOC0007).pdf"',
                f'mkdir -p "{case}/Filed/Court" && mv "{case}/Inbox/unnamed.pdf" "{case}/Filed/Court/"',
                f'cd "{case}/Inbox" && mv unnamed.pdf ../Filed/x.pdf'):
        assert action(ask("terminal", {"command": cmd})) == "block", cmd
    code = f"import os\nos.rename({str(case / 'Inbox' / 'unnamed.pdf')!r}, {str(case / 'Filed' / 'x.pdf')!r})"
    assert action(ask("execute_code", {"code": code})) == "block"


def test_a_copy_into_a_case_folder_named_with_target_directory_is_judged_however_it_is_spelled(world):
    """The outside review of 17 November 2026, finding 1: `cp --target-directory=FOLDER file` (and `cp -tFOLDER file`) put a
    file into the case folder over a namesake with no refusal; only the separate-word spelling was read."""
    ask, case = world["ask"], world["case"]
    (case / "Inbox").mkdir(exist_ok=True)
    (case / "Inbox" / "letter.pdf").write_bytes(b"%PDF the one already there")
    spelled = [f'cp --target-directory="{case}/Inbox" /tmp/letter.pdf', f'cp -t "{case}/Inbox" /tmp/letter.pdf',
               f'cp --target-directory "{case}/Inbox" /tmp/letter.pdf', f'cp "-t{case}/Inbox" /tmp/letter.pdf',
               f'install --target-directory="{case}/Inbox" /tmp/letter.pdf', f'rsync /tmp/letter.pdf "{case}/Inbox/"',
               f'mv --target-directory="{case}/Inbox" /tmp/letter.pdf', f'mv -t "{case}/Inbox" /tmp/letter.pdf',
               f'mv /tmp/letter.pdf "{case}/Inbox/"', f'mv /tmp/letter.pdf "{case}/Inbox"',
               f'rsync -t /tmp/letter.pdf "{case}/Inbox/letter.pdf"', f'rsync -at /tmp/letter.pdf "{case}/Inbox/"']
    answers = [(cmd, action(ask("terminal", {"command": cmd}))) for cmd in spelled]
    wrong = [cmd for cmd, got in answers if got != "block"]
    assert not wrong, f"{len(wrong)} of {len(answers)} let through:\n" + "\n".join(wrong)
    new = f'cp --target-directory="{case}/Inbox" /tmp/brand-new-name.pdf'       # a new name in the Inbox is still fine
    assert action(ask("terminal", {"command": new})) == "go"


def test_force_and_bundled_options_dont_hide_a_copy_over_a_case_file(world):
    """Claude's review of 17 November 2026, problem 1: -f was read as taking a value (true of rsync only), so `cp -f FILE
    CASEFILE` lost its source and was never judged; `mv -f NEW Inbox/` was refused as if the Inbox were being moved; and
    -t bundled after other letters (cp -vt FOLDER FILE) wasn't seen."""
    ask, case = world["ask"], world["case"]
    (case / "Inbox").mkdir(exist_ok=True)
    (case / "Inbox" / "letter.pdf").write_bytes(b"%PDF the one already there")
    block = [f'cp -f /tmp/letter.pdf "{case}/Inbox/letter.pdf"', f'cp -f /tmp/letter.pdf "{case}/Inbox/"',
             f'cp -vt "{case}/Inbox" /tmp/letter.pdf', f'install -vt "{case}/Inbox" /tmp/letter.pdf',
             f'ln -s -f /tmp/x "{case}/Inbox/letter.pdf"', f'ln --force -s /tmp/x "{case}/Inbox/letter.pdf"',
             f'mv -f /tmp/letter.pdf "{case}/Inbox/"', f'mv -vf /tmp/letter.pdf "{case}/Inbox/letter.pdf"',
             f'install -m 644 /tmp/letter.pdf "{case}/Inbox/letter.pdf"', f'cp -S .bak -f /tmp/letter.pdf "{case}/Inbox/"',
             f'rsync -f "+ *" /tmp/letter.pdf "{case}/Inbox/letter.pdf"', f'rsync -e ssh /tmp/letter.pdf "{case}/Inbox/"']
    go = [f'cp -f /tmp/new.pdf "{case}/Inbox/"', f'mv -f /tmp/new.pdf "{case}/Inbox/"', f'cp -at "{case}/Inbox" /tmp/new.pdf',
          f'install -m 644 /tmp/new.pdf "{case}/Inbox/"', f'cp -v /tmp/new.pdf "{case}/Inbox/new.pdf"']
    got = [(cmd, want, action(ask("terminal", {"command": cmd}))) for want, cmds in (("block", block), ("go", go)) for cmd in cmds]
    wrong = [f"wanted {want}, got {g}: {cmd}" for cmd, want, g in got if g != want]
    assert not wrong, f"{len(wrong)} of {len(got)} wrong:\n" + "\n".join(wrong)


def test_a_whole_folder_copied_onto_a_folder_already_in_the_case_folder_is_refused(world):
    """Claude's review of 17 November 2026, problem 2: cp -r or rsync -a onto a folder that is already there writes over
    any namesake inside it, and only the top name was judged."""
    ask, case = world["ask"], world["case"]
    (case / "Inbox" / "scans").mkdir(parents=True, exist_ok=True)
    (case / "Inbox" / "scans" / "page 1.pdf").write_bytes(b"%PDF the one already there")
    block = [f'cp -r /tmp/scans "{case}/Inbox/"', f'cp -a /tmp/scans "{case}/Inbox"', f'cp -R /tmp/scans/. "{case}/Inbox/scans/"',
             f'cp --recursive -t "{case}/Inbox" /tmp/scans', f'rsync -a /tmp/scans/ "{case}/Inbox/scans/"',
             f'rsync -r /tmp/scans "{case}/Inbox/"', f'rsync -av /tmp/scans/ "{case}/Inbox/"']
    go = [f'cp -r /tmp/scans "{case}/Inbox/scans 2"', f'cp -r /tmp/other "{case}/Inbox/"', f'rsync -a /tmp/other "{case}/Inbox/"',
          f'cp -a /tmp/new.pdf "{case}/Inbox/"', f'rsync -a /tmp/new.pdf "{case}/Inbox/scans/"']
    got = [(cmd, want, action(ask("terminal", {"command": cmd}))) for want, cmds in (("block", block), ("go", go)) for cmd in cmds]
    wrong = [f"wanted {want}, got {g}: {cmd}" for cmd, want, g in got if g != want]
    assert not wrong, f"{len(wrong)} of {len(got)} wrong:\n" + "\n".join(wrong)


def test_no_target_directory_and_backup_dont_hide_a_copy_over_case_files(world):
    """Claude's second review of 17 November 2026, problem 9: with -T (--no-target-directory) the destination is where the
    copy lands, so `cp -rT FOLDER CASE/Inbox/scans` writes into the folder already there; and `ln -b` (--backup) replaces
    a case file without -f, moving the old one aside."""
    ask, case = world["ask"], world["case"]
    (case / "Inbox" / "scans").mkdir(parents=True, exist_ok=True)
    (case / "Inbox" / "scans" / "page 1.pdf").write_bytes(b"%PDF the one already there")
    (case / "Inbox" / "letter.pdf").write_bytes(b"%PDF the one already there")
    block = [f'cp -rT /tmp/scans "{case}/Inbox/scans"', f'cp -r --no-target-directory /tmp/scans "{case}/Inbox/scans"',
             f'cp -aT /tmp/scans "{case}/Inbox/scans"', f'cp -T /tmp/letter.pdf "{case}/Inbox/letter.pdf"',
             f'ln -sb /tmp/x "{case}/Inbox/letter.pdf"', f'ln -s --backup /tmp/x "{case}/Inbox/letter.pdf"',
             f'ln -s --backup=numbered /tmp/x "{case}/Inbox/letter.pdf"']
    go = [f'cp -rT /tmp/scans "{case}/Inbox/scans new"', f'cp -T /tmp/new.pdf "{case}/Inbox/new.pdf"']
    got = [(cmd, want, action(ask("terminal", {"command": cmd}))) for want, cmds in (("block", block), ("go", go)) for cmd in cmds]
    wrong = [f"wanted {want}, got {g}: {cmd}" for cmd, want, g in got if g != want]
    assert not wrong, f"{len(wrong)} of {len(got)} wrong:\n" + "\n".join(wrong)


def test_taking_in_by_machine_is_andys_alone(world):
    """R120: 'arepo intake-by-machine' takes in the whole tray with nobody looking at a page, on Andy's rule. It asks first in every
    form (the dry run too: the guard has no cleaner way to tell it apart), and is refused when nobody would be asked."""
    ask, case = world["ask"], world["case"]
    for cmd in (f'arepo intake-by-machine --db "{case}/CASE.db"',
                f'arepo intake-by-machine --db "{case}/CASE.db" --who "Arepo by machine" --limit 5',
                f'arepo intake-by-machine --db "{case}/CASE.db" --dry-run',
                f'/home/x/APPS/arepo/.venv/bin/arepo intake-by-machine --db "{case}/CASE.db"',
                f'python3 -m arepo.cli intake-by-machine --db "{case}/CASE.db"',
                "cd /tmp && sudo -u me arepo intake-by-machine",
                "bash -c 'arepo intake-by-machine --dry-run'"):
        a = ask("terminal", {"command": cmd})
        assert action(a) == "approve", cmd
        assert "case record" in a["message"] and "intake-by-machine" in a["message"] and a["rule_key"].startswith("record-guard-"), cmd
        assert action(ask("terminal", {"command": cmd}, env={"HERMES_YOLO_MODE": "1"})) == "block", cmd
    assert action(ask("terminal", {"command": "arepo intake-by-machine 'unclosed"}, env={"HERMES_YOLO_MODE": "1"})) == "block"   # read by its plain words
    assert action(ask("terminal", {"command": "arepo tray"})) == "go"                 # the plain tray listing is still a read
    assert action(ask("terminal", {"command": "arepo intake-by-machine --db /tmp/other.db"})) == "block"      # and only into the plug's record


def test_taking_out_of_view_and_bringing_back_are_asked_and_the_reads_are_not(world):
    """R101: take-out and bring-back are Andy's, asked on a card and refused when nobody would be asked; the preview and the plain
    list only read; the list's --show puts a hidden thing's words back in the AI's sight, so that is asked."""
    ask = world["ask"]
    for cmd in ('arepo take-out N12 L22 --who Andy --why "x" --preview abc', 'arepo bring-back N12 --who Andy --why "x"',
                "arepo taken-out --show N12"):
        a = ask("terminal", {"command": cmd})
        assert action(a) == "approve", cmd
        assert "out of view" in a["message"] or "out of the case record's view" in a["message"], cmd
        assert action(ask("terminal", {"command": cmd}, env={"HERMES_YOLO_MODE": "1"})) == "block", cmd
    for cmd in ("arepo take-out-preview N12 L22", "arepo taken-out"):
        assert action(ask("terminal", {"command": cmd})) == "go", cmd
