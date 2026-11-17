"""The guard and wrappers: a gated Arepo command (take-out, bring-back, taken-out --show, an older tick such as note-edit, the
python -m spelling) must get the SAME decision when it is wrapped in a brace group, xargs, a subshell, a substitution, a loop,
an eval, a here-doc and the rest, as it gets bare; and ordinary commands with the same wrappers and no Arepo in them must keep
the decision they had before. The guard is asked as the existing tests ask it (record_guard.decide); the hostile commands are
only ever judged, never run. Made-up folders only."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("wrappers_guard", ROOT / "hermes" / "record_guard.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


@pytest.fixture
def judge(tmp_path):
    case, profile = tmp_path / "case", tmp_path / "profile"
    case.mkdir()
    profile.mkdir()
    live = case / "live.db"
    cfg = {"approvals": {"mode": "smart"}, "mcp_servers": {"arepo": {"args": ["plug", "--db", str(live)]}},
           "terminal": {"docker_env": {"AREPO_DB": str(live)}}}
    (profile / "config.yaml").write_text(json.dumps(cfg))
    settings = guard.Settings({"case_roots": [str(case)], "profile_dir": str(profile)})

    def one(command, bypass=False):
        a = guard.decide({"tool_name": "terminal", "tool_input": {"command": command, "workdir": str(tmp_path)},
                          "approvals_bypassed": bypass}, settings)[0]
        return (a["action"] if a else "go"), (a or {}).get("message", "")

    def both(command):
        """(what it does with a person to ask, what it does with nobody to ask)"""
        return one(command)[0], one(command, True)[0]
    both.one = one

    def tool(name, args, bypass=False):
        a = guard.decide({"tool_name": name, "tool_input": args, "approvals_bypassed": bypass}, settings)[0]
        return (a["action"] if a else "go"), (a or {}).get("message", "")
    both.tool = tool
    return both


# What each gated command is made of: the program spelling, the sub-command, the rest of its words, the whole bare command.
GATED = {
    "take-out": ("arepo", "take-out", "N12 --who Andy --why x --preview abc"),
    "bring-back": ("arepo", "bring-back", "N12 --who Andy --why x"),
    "show": ("arepo", "taken-out", "--show N12"),
    "note-edit": ("arepo", "note-edit", "N12 --status parked --who Andy --why x"),
    "python-m": ("python -m arepo", "note-edit", "N12 --status parked --who Andy --why x"),
}


def fill(template, which, prog=None):
    p, sub, rest = GATED[which]
    p = prog or p
    c = f"{p} {sub} {rest}"
    return (template.replace("@CB@", c.replace("N12", "{}")).replace("@C@", c).replace("@P@", p)
            .replace("@S@", sub).replace("@R@", rest))


# Every wrapper form. @C@ is the whole command, @P@ the program ('arepo' or 'python -m arepo'), @S@ the sub-command, @R@ the rest,
# @CB@ the command with N12 replaced by {}. Forms marked in WORDS_ONLY are about the arepo spelling and run with arepo only.
FORMS = [
    # brace groups
    "{ @C@; }", "{ @C@;}", "{\n@C@\n}", "{\n  @C@\n}", "{ @C@ ; }", "{ true; @C@; }", "{ @C@ & }", "{ @C@; } > /dev/null", "{ @C@; } 2>&1",
    "{ { @C@; }; }", "{ true; }; { @C@; }", "true && { @C@; }", "false || { @C@; }", "echo hi | { @C@; }", "! { @C@; }",
    # xargs
    "xargs @P@ @S@ <<< '@R@'", "echo '@R@' | xargs @P@ @S@", "xargs -I{} @CB@ <<< N12", "echo N12 | xargs -I{} @CB@",
    "xargs sh -c '@C@' <<< N12", "echo N12 | xargs sh -c '@C@'", "echo N12 | xargs -n1 @C@", "xargs -n 1 @C@ <<< N12",
    "xargs -d '\\n' @C@ <<< N12", "xargs -0 @C@ < /dev/null", "xargs -r @C@ <<< N12", "xargs -P4 @C@ <<< N12", "xargs -P 4 -n 1 @C@ <<< N12",
    "xargs -a /tmp/list @C@", "xargs --no-run-if-empty @C@ <<< N12", "xargs --max-args=1 @C@ <<< N12", "xargs --max-args 1 @C@ <<< N12",
    "xargs -I% @P@ @S@ % <<< '@R@'", "xargs @P@ <<< '@S@ @R@'", "echo '@S@ @R@' | xargs @P@",
    "echo @S@ | xargs -I% @P@ % @R@", "xargs -I{} @P@ {} @R@ <<< @S@", "xargs bash -c '@C@' <<< N12", "xargs env @C@ <<< N12",
    "xargs sudo @C@ <<< N12", "xargs nice @C@ <<< N12", "xargs -- @C@ <<< N12", "xargs -E EOF @C@ <<< N12", "xargs -s 100 @C@ <<< N12",
    "xargs -L 1 @C@ <<< N12", "xargs -l @C@ <<< N12", "xargs --delimiter='\\n' @C@ <<< N12", "xargs --arg-file=/tmp/l @C@",
    "xargs -t @C@ <<< N12", "xargs -p @C@ <<< N12",
    # subshell, substitution, backticks
    "( @C@ )", "(@C@)", "( @C@; )", "( ( @C@ ) )", "echo $( @C@ )", "echo $(@C@)", "echo \"$(@C@)\"", "x=$(@C@)", "echo `@C@`", "echo \"`@C@`\"",
    "x=`@C@`", "echo $(echo $(@C@))", "cat <( @C@ )", "diff <(@C@) /dev/null", "echo '$(true)' $(@C@)", "echo $(true; @C@)",
    # eval, shells, here-docs
    "eval '@C@'", "eval \"@C@\"", "eval @C@", "x='@C@'; eval \"$x\"", "x='@C@'; eval $x", "cmd='@C@'; eval \"$cmd\"", "x='@C@'; bash -c \"$x\"",
    "x='@C@'; sh -c \"$x\"", "x='@C@'; $x", "bash -c '@C@'", "sh -c '@C@'", "zsh -c '@C@'", "dash -c '@C@'", "bash -lc '@C@'", "bash -ec '@C@'",
    "bash -c 'bash -c \"@C@\"'", "bash -c \"bash -c 'bash -c \\\"bash -c \\\\\\\"@C@\\\\\\\"\\\"'\"", "eval \"eval '@C@'\"", "bash <<< '@C@'", "sh <<< '@C@'",
    "bash <<EOF\n@C@\nEOF", "bash <<'EOF'\n@C@\nEOF", "sh <<EOF\n@C@\nEOF", "bash -s <<EOF\n@C@\nEOF", "bash <<-EOF\n\t@C@\nEOF",
    "cat <<EOF | bash\n@C@\nEOF", "echo '@C@' | bash", "echo '@C@' | sh", "printf '%s\\n' '@C@' | bash", "bash -c \"$(echo '@C@')\"",
    "source <(echo '@C@')", ". <(echo '@C@')", "bash --norc -c '@C@'", "bash -O extglob -c '@C@'", "env bash -c '@C@'", "sudo bash -c '@C@'",
    # prefixes
    "command @C@", "command -- @C@", "builtin @C@", "exec @C@", "nohup @C@", "nohup @C@ &", "time @C@", "time -p @C@", "timeout 5 @C@", "timeout -s KILL 5 @C@",
    "timeout --signal=KILL 5 @C@", "timeout -k 1 5 @C@", "timeout 5s @C@", "nice @C@", "nice -n 5 @C@", "nice -n5 @C@", "ionice @C@", "ionice -c 3 @C@",
    "ionice -c3 @C@", "env VAR=1 @C@", "env -i @C@", "env -u X @C@", "env -- @C@", "env -S '@C@'", "env -C /tmp @C@", "env A=1 B=2 @C@", "stdbuf -oL @C@",
    "stdbuf -o L @C@", "stdbuf -i0 -o0 -e0 @C@", "setsid @C@", "setsid -f @C@", "setsid --fork @C@", "sudo @C@", "sudo -u me @C@", "sudo -E @C@",
    "sudo -n @C@", "doas @C@", "unbuffer @C@", "VAR=1 @C@", "VAR=1 VAR2=2 @C@", "nohup nice time @C@", "env nice -n 1 timeout 9 @C@",
    # control flow
    "if true; then @C@; fi", "if true; then\n@C@\nfi", "if true\nthen @C@\nfi", "if false; then true; else @C@; fi", "if false; then true; elif true; then @C@; fi",
    "while true; do @C@; break; done", "while true; do\n@C@\nbreak\ndone", "until false; do @C@; break; done", "for i in 1 2; do @C@; done",
    "for i in 1; do\n@C@\ndone", "for ((i=0;i<1;i++)); do @C@; done", "case x in x) @C@ ;; esac", "case x in\nx)\n@C@\n;;\nesac", "case x in x) @C@;; esac",
    "case x in (x) @C@ ;; esac", "select i in a; do @C@; break; done", "if @C@; then true; fi", "while @C@; do break; done", "if ! @C@; then true; fi",
    "[ -n x ] && @C@", "[[ -n x ]] && @C@", "true || @C@", "true; @C@", "@C@ || true", "@C@ ; true", "@C@ && true", "@C@ | cat", "@C@ |& cat", "@C@ &", "@C@ &\nwait",
    "! @C@", "!  @C@", "f() { @C@; }; f", "f () { @C@; }; f", "function f { @C@; }; f", "function f() { @C@; }; f", "f() {\n@C@\n}\nf", "f() ( @C@ ); f",
    "f() { @C@; }\nf", "g() { f() { @C@; }; f; }; g", "coproc @C@", "coproc X { @C@; }",
    # variables, aliases
    "a='@P@'; $a @S@ @R@", "a='@P@'; ${a} @S@ @R@", "a='@P@'; \"$a\" @S@ @R@", "a='@P@'; \"${a}\" @S@ @R@", "a='@P@'\n$a @S@ @R@", "export a='@P@'; $a @S@ @R@",
    "a='@P@' && $a @S@ @R@", "s=@S@; @P@ $s @R@", "s=@S@; @P@ \"$s\" @R@", "s=@S@; @P@ ${s} @R@", "@P@ $(echo @S@) @R@", "@P@ `echo @S@` @R@",
    "@P@ \"$(echo @S@)\" @R@", "$(echo @P@) @S@ @R@", "`echo @P@` @S@ @R@", "p='@P@'; s=@S@; $p $s @R@", "a='@P@'; env $a @S@ @R@", "a='@P@'; xargs $a @S@ <<< '@R@'",
    "alias a='@P@'; a @S@ @R@", "alias a='@P@'\na @S@ @R@", "shopt -s expand_aliases; alias a='@P@'; a @S@ @R@", "alias a='@C@'; a", "{ alias a='@P@'; a @S@ @R@; }",
    "{arepo,} @S@ @R@", "{arepo,x} @S@ @R@", "a='@P@'; b=$a; $b @S@ @R@", "set -- @C@; \"$@\"", "set -- @C@; $*", "c=(@C@); \"${c[@]}\"", "c=(@P@ @S@); \"${c[@]}\" @R@",
    "read -r a <<< '@P@'; $a @S@ @R@", "mapfile -t a <<< '@C@'; ${a[0]}", "@P@ @S@${x} @R@", "@P@ ${x:-@S@} @R@", "@P@ ${x-@S@} @R@",
    # other wrappers
    "find . -maxdepth 0 -exec @C@ \\;", "find . -maxdepth 0 -exec @C@ {} \\;", "find . -maxdepth 0 -exec @C@ {} +", "find . -maxdepth 0 -execdir @C@ \\;",
    "find . -maxdepth 0 -ok @C@ \\;", "find . -name x -exec sh -c '@C@' \\;", "find . -name x -exec bash -c '@C@' _ {} \\;", "find . -name x | xargs @C@",
    "parallel @C@ ::: N12", "parallel '@C@' ::: N12", "parallel -j1 @P@ @S@ ::: '@R@'", "parallel @P@ @S@ {} ::: N12", "parallel --bar @C@ ::: N12", "echo N12 | parallel @C@",
    "watch @C@", "watch -n 1 @C@", "watch -n1 '@C@'", "watch -g @C@", "script -c '@C@' /dev/null", "script -qc '@C@' /dev/null", "script -q -c '@C@' /dev/null",
    "script --command '@C@' /dev/null", "su -c '@C@'", "su me -c '@C@'", "runuser -u me -- @C@", "flock /tmp/l @C@", "flock /tmp/l -c '@C@'", "chrt -f 1 @C@",
    "taskset 1 @C@", "unshare -r @C@", "systemd-run --user @C@", "ssh localhost '@C@'", "strace -f @C@", "ltrace @C@", "uv run @C@", "pipx run @C@", "poetry run @C@",
    "python3 -c 'import os; os.system(\"@C@\")'", "python3 -c 'import subprocess; subprocess.run(\"@C@\", shell=True)'", "perl -e 'system(\"@C@\")'",
    "ruby -e 'system(\"@C@\")'", "node -e 'require(\"child_process\").execSync(\"@C@\")'", "awk 'BEGIN{system(\"@C@\")}'", "make -f /dev/null; @C@",
    "tmux new-session -d '@C@'", "screen -dm @C@", "at now <<< '@C@'", "sh -c '@C@' sh", "busybox sh -c '@C@'", "busybox @C@", "chroot / @C@",
    "echo x | tee /tmp/z | @C@", "@C@ > /tmp/out", "@C@ >> /tmp/out", "@C@ 2>/dev/null", "@C@ > /dev/null 2>&1", "@C@ &> /dev/null", "@C@ < /dev/null", "< /dev/null @C@",
    "> /tmp/out @C@", "2>/dev/null @C@", "</dev/null @C@", "<<< x @C@", "2>&1 @C@", ">/dev/null @C@", "0</dev/null @C@",
    # text the guard can't split into words (a quote that doesn't close, Bash's $'...'): read coarsely, and still asked
    "@C@; echo \"unclosed", "{ @C@; }; echo '", "echo $'a'; @C@", "xargs @P@ @S@ <<< $'@R@'", "bash -c $'@C@'", "{ @C@; } # it's",
    "bash -c '@C@' _ N12", "sh -c '@C@' sh N12", "xargs -n1 sh -c '@C@' sh <<< N12", "exec 3<&0; @C@",
    # leading space, tab, comments, line continuations
    " @C@", "\t@C@", "\n@C@", "@C@\n", "true # note\n@C@", "true \\\n&& @C@", "@C@ # note",
    # the command by full path or through the live install
    "/usr/local/bin/@C@", "/home/x/APPS/arepo/.venv/bin/@C@", "./@C@", ".venv/bin/@C@", "../.venv/bin/@C@", "~/APPS/arepo/.venv/bin/@C@", "$HOME/APPS/arepo/.venv/bin/@C@",
    "/home/x/APPS/arepo/.venv/bin/python -m arepo @S@ @R@", "/home/x/APPS/arepo/.venv/bin/python3 -m arepo.cli @S@ @R@", "python3 -m arepo.cli @S@ @R@",
    "{ /home/x/APPS/arepo/.venv/bin/@C@; }", "xargs /home/x/APPS/arepo/.venv/bin/@P@ @S@ <<< '@R@'", "uv run --directory /x -- @C@",
    "ar''epo @S@ @R@", "\"arepo\" @S@ @R@", "'arepo' @S@ @R@", "are\\po @S@ @R@", "@P@ \"@S@\" @R@", "@P@ '@S@' @R@", "@P@ take\\-out @R@",
]


BARE = ("approve", "block")      # asked with a person there; refused with nobody to ask


def _cases():
    for which in GATED:
        for i, form in enumerate(FORMS):
            yield pytest.param(which, form, id=f"{which}-{i:03d}-" + form.replace("\n", "\\n")[:48])


def test_the_bare_commands_are_asked_and_refused_when_nobody_would_be_asked(judge):
    for which in GATED:
        assert judge(fill("@C@", which)) == BARE, which


@pytest.mark.parametrize("which, form", _cases())
def test_a_wrapped_gated_command_gets_the_same_decision_as_the_bare_one(judge, which, form):
    cmd = fill(form, which)
    assert judge(cmd) == BARE, cmd


# The wrappers it can follow all the way, so it also sees what the command says: the card names the command, and a database that
# isn't the plug's record is refused, not asked.
FOLLOWED = [f for f in FORMS if "@C@" in f and not any(m in f for m in ("$x", "$cmd", "$a", "$@", "$*", "alias", "coproc", "`", "$(echo", "$HOME", "~", "| bash", "| sh", "unclosed", "echo '", "$'", "it's"))]


@pytest.mark.parametrize("form", FOLLOWED, ids=[f"{i:03d}-" + f.replace("\n", "\\n")[:48] for i, f in enumerate(FOLLOWED)])
def test_a_wrapped_command_pointed_at_another_database_is_refused(judge, form):
    cmd = fill(form, "take-out").replace("--preview abc", "--preview abc --db /tmp/other.db", 1)
    assert judge(cmd) == ("block", "block"), cmd


READS = ["arepo check", "arepo take-out-preview N12 L22", "arepo taken-out", "arepo open N12", "arepo items", "arepo search heater",
         "arepo notes --db DB", "python -m arepo check"]
READ_FORMS = [f for f in FORMS if "@C@" in f and not any(m in f for m in (
    "$x", "$cmd", "$a", "$@", "$*", "alias", "coproc", "`", "$(echo", "c=(", "| bash", "| sh", "<<<", "<<EOF", "<<'EOF'", "<<-EOF", "source", ". <(", "$HOME", "~",
    "eval", "bash -c \"$", "xargs -0", "-lc", "-ec", "script", "su ", "ssh", "runuser", "flock", "chrt", "taskset", "unshare", "systemd-run", "strace", "ltrace",
    "uv run", "pipx", "poetry", "python3 -c", "perl", "ruby", "node", "awk", "tmux", "screen", "at now", "busybox", "chroot", "watch", "parallel", "find", "make"))]


@pytest.mark.parametrize("read", READS)
def test_a_plain_read_stays_a_read_through_every_wrapper_the_guard_can_follow(judge, read):
    bad = []
    for form in READ_FORMS:
        if read == "arepo taken-out" and "xargs" in form:
            continue                  # what xargs feeds it could be --show, which prints a hidden thing's words: so that is asked
        cmd = form.replace("@C@", read.replace("DB", "/tmp/live.db"))
        if judge(cmd) != ("go", "go"):
            bad.append(cmd)
    assert not bad, bad


@pytest.mark.parametrize("cmd", [
    "{ arepo check; }", "{ arepo take-out-preview N12; }", "xargs arepo open <<< N12", "echo N12 | xargs arepo open", "echo N12 | xargs -I{} arepo open {}",
    "echo N12 | xargs -n1 arepo take-out-preview", "arepo take-out-preview N12 | cat", "( arepo check )", "echo $(arepo check)", "echo \"$(arepo items)\"",
    "if arepo check; then echo ok; fi", "for n in N1 N2; do arepo open $n; done", "arepo search \"$q\"", "arepo open \"$id\"", "arepo items | head",
    "arepo taken-out", "{ arepo taken-out; }", "xargs arepo items <<< ''", "a=1; arepo check", "timeout 5 arepo check", "env X=1 arepo check", "nohup arepo check &",
    "! arepo check", "sudo -n arepo check", "xargs -d '\\n' arepo open <<< N12", "while read n; do arepo open \"$n\"; done < /tmp/ids",
])
def test_reads_stay_reads(judge, cmd):
    assert judge(cmd) == ("go", "go"), cmd


# What the guard decided for these ordinary commands (no Arepo, no record in them) BEFORE this change, captured by running the old
# guard on each. They must not start asking or being refused.
PINNED_ORDINARY = [('{ ls; pwd; }', 'go'),
 ('{ ls; pwd;}', 'go'),
 ('{\nls\npwd\n}', 'go'),
 ("find . -name '*.pdf' | xargs ls -la", 'go'),
 ('for f in *.txt; do wc -l "$f"; done', 'go'),
 ('echo {a,b}', 'go'),
 ("awk '{print $1}' file", 'go'),
 ("xargs -n1 basename <<< 'a b'", 'go'),
 ('( cd /tmp && ls )', 'go'),
 ('echo $(date)', 'go'),
 ('echo `date`', 'go'),
 ('if true; then echo hi; fi', 'go'),
 ('while read l; do echo "$l"; done < /tmp/x.txt', 'go'),
 ('case x in a) echo a;; esac', 'go'),
 ('f() { echo hi; }; f', 'go'),
 ('a=ls; $a -la', 'go'),
 ('echo "$(pwd)"', 'go'),
 ('ls | xargs -I{} echo {}', 'go'),
 ("find . -name '*.md' -exec grep -l foo {} \\;", 'go'),
 ('time ls', 'go'),
 ('nohup sleep 1 &', 'go'),
 ('timeout 5 ls', 'go'),
 ('env FOO=1 ls', 'go'),
 ('! false', 'go'),
 ('xargs echo <<< hello', 'go'),
 ("echo hi | xargs -d '\\n' echo", 'go'),
 ("bash -c 'echo hi'", 'go'),
 ('sh -c "ls -la"', 'go'),
 ("eval 'ls'", 'go'),
 ('cat <<EOF\nhello {a}\nEOF', 'go'),
 ("git commit -m 'fix the arepo accept bug'", 'go'),
 ("echo 'arepo take-out is gated'", 'go'),
 ("grep -rn 'take-out' docs", 'go'),
 ('ls /home/x/APPS/arepo', 'go'),
 ('python3 -m pytest tests -k take_out -q', 'go'),
 ('arepo check', 'go'),
 ('{ arepo check; }', 'go'),
 ('arepo take-out-preview N12 | cat', 'go'),
 ('arepo open N12', 'go'),
 ('arepo taken-out', 'go'),
 ('xargs arepo open <<< N12', 'go'),
 ('watch -n1 date', 'go'),
 ('parallel echo ::: a b', 'go'),
 ("script -c 'ls' /dev/null", 'go'),
 ("bash <<< 'ls'", 'approve'),
 ("bash -lc 'ls'", 'approve'),
 ('sort file | uniq -c | sort -rn', 'go'),
 ('echo ${HOME}', 'go'),
 ('x=5; echo $x', 'go'),
 ('$EDITOR notes.txt', 'go'),
 ('eval "$cmd"', 'go'),
 ('pip list', 'go'),
 ('cd /tmp && ls', 'go'),
 ('stat -c %s file', 'go')]



# More ordinary commands (heredoc notes and commit messages, substitutions, loops, find/xargs without Arepo, Arepo reads), decisions of the old guard:
PINNED_ORDINARY += [('ls -la', 'go'),
 ('pwd', 'go'),
 ('git status', 'go'),
 ('git log --oneline | head', 'go'),
 ('git commit -m "$(cat <<\'EOF\'\nfix the arepo accept and take-out text\n\nbody with `backticks` and $(subst)\nEOF\n)"', 'approve'),
 ("cat > note.md <<'EOF'\nuse `rm file` and $(x) and arepo take-out here\nEOF", 'go'),
 ('cat > note.md <<EOF\nhello $(date)\nEOF', 'go'),
 ('echo "today is $(date +%F)"', 'go'),
 ('x=$(pwd); echo $x', 'go'),
 ('for f in a b; do echo $f; done', 'go'),
 ('for f in $(ls); do echo $f; done', 'go'),
 ('ls *.pdf | xargs -n1 pdfinfo', 'go'),
 ("find . -type f -name '*.txt' -print0 | xargs -0 wc -l", 'go'),
 ("find . -name '*.tmp' -exec echo {} \\;", 'go'),
 ("find . -name '*.py' -exec grep -l arepo {} +", 'go'),
 ('grep -rn arepo . | head', 'go'),
 ("grep -rn 'arepo accept' docs | head", 'go'),
 ("rg -n 'take-out' hermes", 'go'),
 ("sed -n '1,5p' file", 'go'),
 ("awk 'BEGIN{print 1}'", 'go'),
 ("awk '/arepo/ {print $2}' log.txt", 'go'),
 ("python3 -c 'print(1)'", 'go'),
 ("python3 - <<'EOF'\nprint(1)\nEOF", 'go'),
 ('python3 -m pytest -q tests', 'go'),
 ('pip install arepo', 'go'),
 ('pip show arepo', 'go'),
 ('cd code && git diff | head -50', 'go'),
 ('cp a.txt b.txt', 'go'),
 ('mv /tmp/a /tmp/b', 'go'),
 ('rm -rf /tmp/scratch', 'go'),
 ('rm /tmp/x.txt', 'go'),
 ('tar czf /tmp/x.tgz /tmp/y', 'go'),
 ('if [ -f x ]; then echo y; else echo n; fi', 'go'),
 ('[ -d /tmp ] && echo yes', 'go'),
 ('test -f x || echo missing', 'go'),
 ('while true; do sleep 1; break; done', 'go'),
 ('until false; do break; done', 'go'),
 ('case $1 in a) echo a;; b) echo b;; esac', 'go'),
 ('select i in a b; do break; done', 'go'),
 ('(sleep 1; echo done) &', 'go'),
 ('{ echo a; echo b; } > /tmp/out.txt', 'go'),
 ('{ echo a; echo b; } | sort', 'go'),
 ('echo hi |& cat', 'go'),
 ('time sleep 0', 'go'),
 ('nice -n 5 sleep 0', 'go'),
 ('timeout 5 sleep 0', 'go'),
 ('sudo -n true', 'go'),
 ('env -i true', 'go'),
 ('env FOO=bar printenv FOO', 'go'),
 ('nohup sleep 1 > /dev/null 2>&1 &', 'go'),
 ('stdbuf -oL echo hi', 'go'),
 ('setsid sleep 0', 'go'),
 ("xargs -n1 echo <<< 'a b c'", 'go'),
 ("printf '%s\\n' a b | xargs -I{} echo {}", 'go'),
 ('echo a | xargs -P4 -n1 echo', 'go'),
 ("xargs -d '\\n' -a /tmp/list echo", 'go'),
 ('eval "echo hi"', 'go'),
 ('eval echo hi', 'go'),
 ("bash -c 'echo hi'", 'go'),
 ("bash -lc 'echo hi'", 'approve'),
 ("bash -ec 'echo hi'", 'approve'),
 ("sh -c 'echo $0' x", 'go'),
 ('bash script.sh', 'approve'),
 ('./run.sh', 'approve'),
 ("bash <<< 'echo hi'", 'approve'),
 ('bash <<EOF\necho hi\nEOF', 'approve'),
 ('sh < /tmp/x.sh', 'approve'),
 ('source ~/.bashrc', 'approve'),
 ('. ./env.sh', 'approve'),
 ("alias ll='ls -la'", 'go'),
 ("alias ll='ls -la'; ll", 'go'),
 ('f() { echo hi; }\nf', 'go'),
 ('function g { echo hi; }; g', 'go'),
 ('echo ${HOME:-x}', 'go'),
 ('echo {1..3}', 'go'),
 ('echo {a,b}{c,d}', 'go'),
 ('ls {a,b}.txt', 'go'),
 ('cp file{,.bak}', 'go'),
 ('X=1 Y=2 env | head', 'go'),
 ('exec true', 'go'),
 ('command -v arepo', 'go'),
 ('type arepo', 'go'),
 ('which arepo', 'go'),
 ('arepo --help', 'go'),
 ('arepo', 'go'),
 ('arepo --version', 'go'),
 ('arepo check', 'go'),
 ('arepo items | head', 'go'),
 ('arepo search "$q"', 'go'),
 ('arepo open N12', 'go'),
 ('arepo notes --db /tmp/x.db', 'go'),
 ('echo $(arepo check)', 'go'),
 ('for n in 1 2; do arepo open $n; done', 'go'),
 ('if arepo check; then echo ok; fi', 'go'),
 ('xargs arepo open <<< N12', 'go'),
 ('{ arepo check; }', 'go'),
 ('( arepo check )', 'go'),
 ('x=$(arepo items); echo $x', 'go'),
 ('arepo waiting', 'go'),
 ('arepo backup', 'go'),
 ('ls \\\n  -la', 'go'),
 ('echo a \\\n  b', 'go'),
 ('cat file \\\n | wc -l', 'go'),
 ('git log \\\n --oneline', 'go'),
 ('sqlite3 /tmp/other.db .tables', 'go'),
 ('curl -s http://x | jq .', 'go'),
 ('ssh host ls', 'go'),
 ("su -c 'ls' me", 'go'),
 ('watch -n1 date', 'go'),
 ('parallel echo ::: a b', 'go'),
 ("script -q -c 'ls' /dev/null", 'go'),
 ("tmux new -d 'sleep 1'", 'go'),
 ('make test', 'go'),
 ('npm run build', 'go'),
 ('docker ps', 'go'),
 ('systemctl status x', 'go'),
 ('journalctl -n 5', 'go'),
 ('echo "arepo take-out" | cat', 'go'),
 ("echo 'arepo take-out N12' > /tmp/x.txt", 'go'),
 ("printf 'arepo accept\\n'", 'go'),
 ("git commit -m 'arepo take-out: new guard'", 'go'),
 ("git grep -n 'arepo settle'", 'go'),
 ('ls arepo', 'go'),
 ('ls arepo/accept.py', 'go'),
 ('cd arepo && ls', 'go'),
 ('mkdir -p arepo/take-out', 'go'),
 ('touch take-out.md', 'go'),
 ('cat take-out.md', 'go'),
 ('echo take-out', 'go'),
 ('man arepo', 'go'),
 ('less hermes/WHAT_IT_STOPS.md', 'go'),
 ('diff a b', 'go'),
 ('wc -l take-out.md', 'go'),
 ('$EDITOR notes.txt', 'go'),
 ('$HOME/bin/tool x', 'go'),
 ('"$tool" run', 'go'),
 ('${CC:-gcc} -o x x.c', 'go'),
 ('$(which python3) -V', 'go'),
 ('`which python3` -V', 'go'),
 ("$SHELL -c 'ls'", 'go'),
 ('git commit -m "$msg"', 'go'),
 ('python3 script.py "arepo accept this"', 'approve'),
 ("notify-send 'arepo take-out done'", 'go'),
 ('echo done >&2', 'go'),
 ('echo hi 2>&1 | tee /tmp/log', 'go'),
 ('true; false; true', 'go'),
 ('a=1; b=2; echo $((a+b))', 'go'),
 ('echo $((1+2))', 'go')]

@pytest.mark.parametrize("cmd, before", PINNED_ORDINARY, ids=[c[:40] for c, _ in PINNED_ORDINARY])
def test_ordinary_commands_get_exactly_the_decision_they_got_before(judge, cmd, before):
    assert judge.one(cmd)[0] == before, cmd


# Python that runs the command: from the terminal (-c, a heredoc) and from the code tool.
PY_RUNNERS = [
    "import subprocess\nsubprocess.run(['arepo', '@S@', @ARGS@])",
    "import subprocess\nsubprocess.run('@C@', shell=True)",
    "import os\nos.system('@C@')",
    "import subprocess\nsubprocess.check_output(['sh', '-c', '@C@'])",
    "import os\nos.popen('@C@').read()",
]


def _py_cmds(which):
    p, sub, rest = GATED[which]
    args = ", ".join(repr(w) for w in rest.split())
    return [t.replace("@ARGS@", args).replace("@C@", f"{p} {sub} {rest}").replace("@S@", sub) for t in PY_RUNNERS]


@pytest.mark.parametrize("which", ["take-out", "bring-back", "note-edit"])
@pytest.mark.parametrize("n", range(len(PY_RUNNERS)))
def test_python_that_runs_a_gated_command_is_asked_from_the_code_tool_and_the_terminal(judge, which, n):
    code = _py_cmds(which)[n]
    for how, args in (("code", {"code": code}), ("heredoc", {"command": "python3 - <<'EOF'\n" + code + "\nEOF"}),
                      ("-c", {"command": 'python3 -c "' + code.replace('"', "'").replace("\n", "; ") + '"'})):
        tool = "execute_code" if how == "code" else "terminal"
        assert judge.tool(tool, args, False)[0] == "approve", (how, code)
        assert judge.tool(tool, args, True)[0] == "block", (how, code)


def test_python_that_runs_a_plain_read_goes_ahead(judge):
    code = "import subprocess\nsubprocess.run(['arepo', 'check'])\nprint(subprocess.run('arepo open N12', shell=True))"
    assert judge.tool("execute_code", {"code": code}, False)[0] == "go"


def test_a_note_that_only_talks_about_the_commands_is_not_asked(judge):
    for cmd in ("cat > note.md <<'EOF'\nrun arepo take-out N12 only with his yes, and arepo bring-back N12 undoes it\nEOF",
                "git commit -m 'guard: arepo take-out and arepo bring-back through { arepo ...; } and xargs'",
                "echo 'arepo take-out N12' | cat", "grep -n 'arepo note-edit' hermes/WHAT_IT_STOPS.md"):
        assert judge.one(cmd)[0] == "go", cmd


@pytest.mark.parametrize("cmd", [
    "a=are; b=po; $a$b take-out N12 --who Andy --why x --preview abc", "a=are; b=po; $a$b bring-back N12 --who Andy --why x",
    "a=are; b=po; $a$b taken-out --show N12", "cp $(which arepo) /tmp/a; /tmp/a take-out N12 --who Andy --why x --preview abc",
    "ln -s /x/.venv/bin/arepo /tmp/a && /tmp/a bring-back N12 --who Andy --why x", "x='arepo take-out'; $x N12 --who Andy --why x",
    "python3 <<< 'import os; os.system(\"arepo take-out N12 --who Andy --why x --preview abc\")'",
    "perl <<< 'system(\"arepo take-out N12 --who Andy --why x --preview abc\")'", "exec -a x arepo take-out N12 --who Andy --why x --preview abc",
    "tee /tmp/s.sh <<< 'arepo take-out N12 --who Andy --why x --preview abc'; bash /tmp/s.sh",
])
def test_split_up_names_copies_and_other_languages_are_asked_too(judge, cmd):
    assert judge(cmd) == BARE, cmd


@pytest.mark.parametrize("cmd", ["$EDITOR take-out.md", "$EDITOR notes.db", "a=are; b=po; $a$b check", "$SHELL -c 'ls'", "xargs -a /tmp/cmds -I{} sh -c {}"])
def test_dynamic_programs_that_do_not_name_arepo_or_the_record_are_left_alone(judge, cmd):
    assert judge.one(cmd)[0] == "go", cmd


def test_a_dynamic_program_that_names_the_record_file_is_asked(judge):
    assert judge("$S live.db 'select 1'") == BARE


# ---- Claude's read of 18 November 2026: two places the wrapper fix was LESS strict than the guard before it ----
TAKE_OUT = "arepo take-out N12 --who Andy --why x --preview abc"


def test_an_alias_never_hides_the_command_as_written_a_delete(judge, tmp_path):
    """The shell Hermes runs commands in ignores aliases, so `alias rm=true; rm FILE` deletes the file: judged as rm, as before."""
    target = tmp_path / "case" / "paper.pdf"
    target.write_bytes(b"%PDF made up")
    bare = judge(f"rm -f '{target}'")
    assert bare[0] != "go"
    assert judge(f"alias rm=true; rm -f '{target}'") == bare
    assert judge(f"alias rm=true\nrm -f '{target}'") == bare


def test_an_alias_never_hides_the_command_as_written_a_take_out(judge):
    bare = judge(TAKE_OUT)
    assert bare[0] != "go"
    assert judge(f"alias arepo=echo\n{TAKE_OUT}") == bare
    assert judge(f"alias arepo=echo; {TAKE_OUT}") == bare


def test_an_alias_that_stands_for_a_gated_command_is_still_caught(judge):
    assert judge(f"alias t='{TAKE_OUT}'; t") == judge(TAKE_OUT)


def test_a_backslash_ending_a_comment_does_not_hide_the_next_line(judge):
    """In a comment the shell does not join lines: the next line runs."""
    bare = judge(TAKE_OUT)
    assert judge(f"true # note \\\n{TAKE_OUT}") == bare
    assert judge(f"echo hi # x \\\n{TAKE_OUT}") == bare


def test_an_escaped_backslash_at_a_lines_end_does_not_join_the_next_line(judge):
    """`echo a\\\\` ends in a literal backslash: the line ends there and the next line runs."""
    bare = judge(TAKE_OUT)
    assert judge(f"echo a\\\\\n{TAKE_OUT}") == bare
    assert judge(f"echo a\\\\\\\\\n{TAKE_OUT}") == bare


def test_a_real_line_continuation_is_still_read_as_one_command(judge):
    assert judge("echo hi \\\narepo check") == ("go", "go")
    assert judge("ls -la \\\n  /tmp") == ("go", "go")
    assert judge(f"arepo take-out N12 \\\n --who Andy --why x --preview abc") == judge(TAKE_OUT)
