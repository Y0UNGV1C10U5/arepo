"""Crashes and two things at once (the outside review's H15 and H16). A tick killed at any point leaves the record whole,
with all of its list in or none of it; two writers and a backup running together lose nothing, and every backup taken
meanwhile proves out. Made-up data only."""
import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

from arepo import proposals
from arepo.check import run_check
from arepo.db import connect, verify_audit, verify_backup

REPO = str(Path(__file__).resolve().parent.parent)
STEP = 10             # SQLite instructions between two chances to be killed

# Runs one arepo command with a counter on SQLite's work: killed (SIGKILL, nothing tidied up) at its K-th chance, or,
# with K = 0, counting its chances and writing the total to COUNT when it finishes.
KILLER = textwrap.dedent(f"""
    import os, signal, sys
    from arepo import cli, db
    K, COUNT, argv = int(sys.argv[1]), sys.argv[2], sys.argv[3:]
    real, seen = db.connect, [0]
    def connect(*a, **k):
        con = real(*a, **k)
        def tick():
            seen[0] += 1
            if K and seen[0] >= K:
                os.kill(os.getpid(), signal.SIGKILL)
            return 0
        con.set_progress_handler(tick, {STEP})
        return con
    cli.connect = connect
    code = cli.main(argv)
    open(COUNT, "w").write(str(seen[0]))
    sys.exit(code)
""")


def _run(*args, timeout=120):
    return subprocess.run([sys.executable, "-c", *args], capture_output=True, text=True, timeout=timeout,
                          env={**os.environ, "PYTHONPATH": REPO, "PYTHONDONTWRITEBYTECODE": "1"})


def _proposed(db):
    """One pending change for every clock, letter and contradiction in the made-up record: a list to tick in one go."""
    con = connect(db)
    pids = []
    rows = ([(r[0], {"owner": "Andy"}) for r in con.execute("SELECT clock_id FROM clocks ORDER BY clock_id")]
            + [(r[0], {"side": "their evidence"}) for r in con.execute("SELECT d_id FROM contradictions ORDER BY d_id")]
            + [(r[0], {"status": "received"}) for r in con.execute("SELECT corr_id FROM correspondence ORDER BY corr_id")])
    for rid, change in rows:
        cite = "C2" if rid == "C1" else "C1"
        pids.append(proposals.propose_change(con, row_id=rid, changes=change, why="made up", sources=[cite],
                                             proposed_by="test")["proposal_id"])
    con.commit()
    con.close()
    return pids


def _state(db, pids):
    con = connect(db)
    try:
        statuses = {con.execute("SELECT status FROM proposals WHERE proposal_id = ?", (p,)).fetchone()[0] for p in pids}
        _, blocking, _ = run_check(con, files=False)
        _, bad = verify_audit(con)
    finally:
        con.close()
    return statuses, blocking, bad


def test_a_tick_killed_at_any_point_leaves_all_of_its_list_or_none(sample_db, tmp_path):
    db, _ = sample_db
    pids = _proposed(db)
    assert len(pids) >= 5
    count = str(tmp_path / "count")
    whole = str(tmp_path / "whole.db")
    shutil.copy(db, whole)
    r = _run(KILLER, "0", count, "accept", "--db", whole, *pids, "--who", "Andy")
    assert r.returncode == 0, r.stderr
    total = int(Path(count).read_text())
    assert total > 200, total                    # enough chances that 40 points land at 40 different places
    assert _state(whole, pids) == ({"accepted"}, 0, None)
    # Kill it at 40 points spread over the whole of its work, and at each of its last chances (the commit).
    points = sorted({max(1, round(total * i / 40)) for i in range(41)} | set(range(max(1, total - 6), total + 1)))
    killed = 0
    for k in points:
        copy = str(tmp_path / f"k{k}.db")
        shutil.copy(db, copy)
        r = _run(KILLER, str(k), count, "accept", "--db", copy, *pids, "--who", "Andy")
        killed += r.returncode == -9
        statuses, blocking, bad = _state(copy, pids)
        assert statuses in ({"pending"}, {"accepted"}), (k, statuses)       # all of the list, or none of it
        assert blocking == 0 and bad is None, (k, blocking, bad)              # and the record is whole either way
    assert killed >= 30


WRITER = textwrap.dedent("""
    import sys
    from arepo import proposals, record
    from arepo.db import connect
    db, row, field, values, n = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4].split("|"), int(sys.argv[5])
    for i in range(n):
        con = connect(db)
        pid = proposals.propose_change(con, row_id=row, changes={field: values[i % 2]}, why="made up", sources=["C1"],
                                       proposed_by="writer " + row)["proposal_id"]
        con.commit()
        record.decide_proposal(con, pid, accept=True, who="Andy")
        con.commit()
        con.close()
""")

BACKUPS = textwrap.dedent("""
    import sys
    from arepo.db import backup
    db, folder, n = sys.argv[1], sys.argv[2], int(sys.argv[3])
    for i in range(n):
        backup(db, f"{folder}/b{i:02d}.db")
""")


def test_two_writers_and_a_backup_at_once_lose_nothing(sample_db, tmp_path):
    """The plug writing on Sonic while a tick runs in Hermes's box, and the nightly backup taken meanwhile."""
    db, _ = sample_db
    con = connect(db)
    k = con.execute("SELECT clock_id FROM clocks ORDER BY clock_id").fetchone()[0]
    d = con.execute("SELECT d_id FROM contradictions ORDER BY d_id").fetchone()[0]
    before = con.execute("SELECT count(*) FROM audit").fetchone()[0]
    con.close()
    folder = tmp_path / "backups"
    folder.mkdir()
    n = 15
    env = {**os.environ, "PYTHONPATH": REPO, "PYTHONDONTWRITEBYTECODE": "1"}
    procs = [subprocess.Popen([sys.executable, "-c", WRITER, db, k, "owner", "Andy|both", str(n)], env=env, stderr=subprocess.PIPE, text=True),
             subprocess.Popen([sys.executable, "-c", WRITER, db, d, "side", "their evidence|our record", str(n)], env=env,
                              stderr=subprocess.PIPE, text=True),
             subprocess.Popen([sys.executable, "-c", BACKUPS, db, str(folder), "8"], env=env, stderr=subprocess.PIPE, text=True)]
    for p in procs:
        _, err = p.communicate(timeout=300)
        assert p.returncode == 0, err
    con = connect(db)
    accepted = con.execute("SELECT count(*) FROM proposals WHERE status = 'accepted' AND proposed_by LIKE 'writer %'").fetchone()[0]
    versions = {r[0]: r[1] for r in con.execute("SELECT clock_id, version FROM clocks WHERE clock_id = ?", (k,))}
    versions.update({r[0]: r[1] for r in con.execute("SELECT d_id, version FROM contradictions WHERE d_id = ?", (d,))})
    after = con.execute("SELECT count(*) FROM audit").fetchone()[0]
    _, blocking, _ = run_check(con, files=False)
    _, bad = verify_audit(con)
    con.close()
    assert accepted == 2 * n and versions == {k: 1 + n, d: 1 + n}       # every tick landed, none lost or doubled
    assert after - before == 4 * n                                       # a proposal and a tick each, all in the log
    assert blocking == 0 and bad is None
    made = sorted(folder.glob("*.db"))
    assert len(made) == 8
    for b in made:                                                       # each backup taken meanwhile proves out
        r = verify_backup(db, str(b))
        assert r["problems"] == [] and r["in_live_log"] is True, (b.name, r)
