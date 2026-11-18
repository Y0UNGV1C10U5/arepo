"""Round 3, P3 and P4. P3: a lock file in the backups folder for the whole scrub run; a second scrub while one runs is refused plainly and
changes nothing; a stale lock (its pid not alive) is cleared. P4: an older record with a -journal or -wal file beside it is refused.
Made-up data only."""
import os
import shutil
import subprocess
import sys

import pytest

from arepo import scrub
from arepo.db import ArepoError, verify_backup
from scrub_helpers import build, count, do_scrub, scrub_lines, snapshot
from test_take_out_hidden import planted  # noqa: F401

pytestmark = pytest.mark.skipif(not shutil.which("pdftoppm") or not shutil.which("tesseract") or not shutil.which("git"), reason="needs Poppler, Tesseract and git")

LOCK = ".scrub.lock"


@pytest.fixture
def w(planted):
    return build(planted)


def _dead_pid():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def test_a_second_scrub_while_one_runs_is_refused_plainly_and_changes_nothing(w):
    with open(os.path.join(w.folder, LOCK), "w") as f:
        f.write(str(os.getpid()))                      # this very process is alive: another scrub is running
    snap = snapshot(w.folder)
    with pytest.raises(ArepoError) as e:
        do_scrub(w)
    assert "Another scrub" in str(e.value) and "Nothing was changed" in str(e.value), str(e.value)
    assert snapshot(w.folder) == snap and not scrub_lines(w.db)


def test_a_stale_lock_whose_process_is_gone_is_cleared_and_the_scrub_goes_on(w):
    with open(os.path.join(w.folder, LOCK), "w") as f:
        f.write(str(_dead_pid()))
    r = do_scrub(w)
    assert w.b1 in r["scrubbed"], r
    assert not os.path.exists(os.path.join(w.folder, LOCK))


def test_the_lock_is_there_during_the_run_and_gone_after_it_even_when_the_run_is_stopped(w, monkeypatch):
    seen = []

    def look(name, **kw):
        if name == "unpacked":
            seen.append(os.path.exists(os.path.join(w.folder, LOCK)))
        if name == "all built":
            raise RuntimeError("stopped here")
    monkeypatch.setattr(scrub, "_phase", look)
    with pytest.raises(RuntimeError):
        do_scrub(w)
    monkeypatch.undo()
    assert seen and all(seen)
    assert not os.path.exists(os.path.join(w.folder, LOCK))
    assert count(os.path.join(w.folder, w.b1), w.tok) > 0


# ---------------------------------------------------------------------------------------------------------- P4
from scrub_helpers import raw, sha  # noqa: E402
from scrub_old_helpers import do_scrub_old, old_world  # noqa: E402


@pytest.mark.parametrize("leftover", ["-journal", "-wal"])
def test_an_older_record_with_a_leftover_journal_or_wal_beside_it_is_refused_plainly_and_nothing_changes(tmp_path, leftover):
    ow = old_world(tmp_path, "9")
    old = os.path.join(ow.root, "case_older.db")
    with open(old, "wb") as f:
        f.write(raw(os.path.join(ow.folder, ow.b_plain)))
    with open(old + leftover, "wb") as f:
        f.write(b"half a write that was never finished")
    before, side, snap = sha(old), sha(old + leftover), snapshot(ow.folder)
    with pytest.raises(ArepoError) as e:
        do_scrub_old(ow, [ow.x, ow.s], records=[old], bring_up_older_records=True)
    assert leftover in str(e.value) and "Nothing was changed" in str(e.value), str(e.value)
    assert sha(old) == before and sha(old + leftover) == side and snapshot(ow.folder) == snap and not scrub_lines(ow.db)
