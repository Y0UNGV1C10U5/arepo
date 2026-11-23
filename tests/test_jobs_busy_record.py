"""R124, for the no-AI jobs (Claude's point, 18 November 2026): when another program holds the record, the clock alarms, the
nightly check (it opens the record the alarms' way) and the Inbox watch must end with one plain line, never a traceback and
never 'schema None'. Made-up data only."""
import importlib.util
import os
import sqlite3

import pytest

from arepo.db import connect

HERE = os.path.dirname(os.path.abspath(__file__))


def _job(name):
    spec = importlib.util.spec_from_file_location(f"{name}_busy", os.path.join(HERE, "..", "hermes", "jobs", f"{name}.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.mark.parametrize("name, says", [("clock_alarms", "CLOCK ALARMS"), ("inbox_watch", "INBOX WATCH"), ("inbox_intake", "INBOX INTAKE")])
def test_a_busy_record_ends_the_job_with_one_plain_line(tmp_path, monkeypatch, name, says):
    p = str(tmp_path / "case.db")
    c = connect(p, create=True)
    c.commit()
    c.close()
    job = _job(name)
    real = sqlite3.connect
    monkeypatch.setattr(job.sqlite3, "connect", lambda *a, **k: real(*a, **{**k, "timeout": 0.1}))     # don't wait five seconds
    holder = real(p, timeout=0.1)
    holder.execute("BEGIN EXCLUSIVE")
    try:
        with pytest.raises(SystemExit) as e:
            job.open_ro(p)
    finally:
        holder.rollback()
        holder.close()
    msg = str(e.value)
    assert msg.startswith(says + ":") and "busy" in msg and "schema None" not in msg and "Traceback" not in msg, msg
    job.open_ro(p).close()          # and once the other program lets go it opens
