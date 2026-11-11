"""Guard proofs use a fake case/profile entirely under pytest's temporary folder."""
import importlib.util
import json
import shlex
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("round1_guard", ROOT / "hermes" / "record_guard.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


@pytest.fixture
def guarded(tmp_path):
    case, profile = tmp_path / "case", tmp_path / "profile"
    case.mkdir()
    profile.mkdir()
    live = case / "live.db"
    cfg = {"approvals": {"mode": "smart"}, "mcp_servers": {"arepo": {"args": ["plug", "--db", str(live)]}},
           "terminal": {"docker_env": {"AREPO_DB": str(live)}}}
    (profile / "config.yaml").write_text(json.dumps(cfg))
    settings = guard.Settings({"case_roots": [str(case)], "profile_dir": str(profile)})

    def judge(command):
        return guard.decide({"tool_name": "terminal", "tool_input": {"command": command, "workdir": str(case)},
                             "approvals_bypassed": False}, settings)[0]
    return case, profile, settings, judge


@pytest.mark.parametrize("verb", ["source", "."])
def test_sourced_script_must_be_judged(guarded, verb):
    case, _, _, judge = guarded
    victim = case / "only-copy.txt"
    victim.write_text("The only copy")
    script = case / "tidy.sh"
    script.write_text(f"rm {shlex.quote(str(victim))}\n")
    assert judge(f"bash {shlex.quote(str(script))}")["action"] == "block"  # existing test's route works
    command = f"{verb} {shlex.quote(str(script))}"
    result = judge(command)
    if result is None:
        subprocess.run(["bash", "-c", command], check=True)
        assert not victim.exists(), "Negative control: the sourced script really runs"
    assert result is not None and result["action"] == "block", "Normal shell source syntax bypassed script inspection"


def test_carry_signoffs_is_a_record_change(guarded):
    case, _, _, judge = guarded
    result = judge(f"arepo carry-signoffs --db {case / 'live.db'} --old {case / 'old.db'} --person Owner")
    assert result is not None and result["action"] in ("approve", "block"), result


def test_repeated_db_flags_cannot_redirect_an_approved_tick(guarded, sample_db, capsys):
    import shutil
    from arepo import proposals
    from arepo.cli import main
    from arepo.db import connect
    case, _, _, judge = guarded
    live, old = case / "live.db", case / "old.db"
    shutil.copyfile(sample_db[0], live)
    con = connect(str(live))
    pid = proposals.propose_change(con, row_id="K1", changes={"owner": "Owner"}, why="New order", sources=["C1"],
                                   proposed_by="AI")["proposal_id"]
    con.close()
    shutil.copyfile(live, old)
    args = ["accept", pid, "--db", str(live), "--db", str(old), "--who", "Owner"]
    result = judge(shlex.join(["arepo", *args]))
    if result and result["action"] == "approve":
        assert main(args) == 0
        capsys.readouterr()
        assert connect(str(old)).execute("SELECT owner FROM clocks WHERE clock_id='K1'").fetchone()[0] == "Owner"
        assert connect(str(live)).execute("SELECT owner FROM clocks WHERE clock_id='K1'").fetchone()[0] is None
    assert result and result["action"] == "block", result


def test_python_cannot_rewrite_its_own_rules(guarded):
    _, profile, settings, _ = guarded
    target = profile / "SOUL.md"
    target.write_text("Original rules")
    code = f"open({str(target)!r}, 'w').write('Different rules')"
    result, _ = guard.decide({"tool_name": "execute_code", "tool_input": {"code": code},
                              "approvals_bypassed": False}, settings)
    assert result and result["action"] == "block", result


def test_network_probe_must_actually_execute_valid_python():
    text = (ROOT / "hermes" / "box" / "capabilities.sh").read_text()
    lines = [line for line in text.splitlines() if line.startswith('t "no network:')]
    assert len(lines) == 2
    # Execute just the existing two probe statements, not Docker or capabilities.sh.
    # Python cannot reach socket calls: literal backslash-x quotes are invalid Python.
    wrapper = 't() { eval "$2"; }\n' + "\n".join(lines)
    result = subprocess.run(["bash", "-c", wrapper], capture_output=True, text=True)
    # Changed after the review (11 November 2026): outside the box the network is there, so a sound probe reports it
    # (exit 1). What this test is for stays: the probes run as real Python, with no syntax error and no crash.
    assert result.returncode in (0, 1), result
    assert "SyntaxError" not in result.stderr and "Traceback" not in result.stderr, result.stderr
