"""R124 (a busy record is not a foreign file): a record another program holds for longer than Arepo waits must be called busy,
not 'isn't an Arepo case database'. Made-up data only."""
import sqlite3

import pytest

from arepo import db as adb
from arepo.db import ArepoError, connect


def _record(tmp_path):
    p = str(tmp_path / "case.db")
    con = connect(p, create=True)
    con.commit()
    con.close()
    return p


def test_a_busy_record_says_it_is_busy_not_that_it_is_foreign(tmp_path, monkeypatch):
    p = _record(tmp_path)
    monkeypatch.setattr(adb, "BUSY_SECONDS", 0.1)
    holder = sqlite3.connect(p, timeout=0.1)
    holder.execute("BEGIN EXCLUSIVE")
    try:
        with pytest.raises(ArepoError) as e:
            connect(p)
    finally:
        holder.rollback()
        holder.close()
    msg = str(e.value)
    assert "busy" in msg and "try again" in msg.lower()
    assert "isn't an Arepo case database" not in msg and "no schema version" not in msg
    connect(p).close()          # and once the other program lets go it opens


def test_get_meta_busy_is_an_arepo_error(tmp_path, monkeypatch):
    p = _record(tmp_path)
    monkeypatch.setattr(adb, "BUSY_SECONDS", 0.1)
    con = connect(p)
    holder = sqlite3.connect(p, timeout=0.1)
    holder.execute("BEGIN EXCLUSIVE")
    try:
        con.execute("PRAGMA busy_timeout = 100")
        with pytest.raises(ArepoError, match="busy"):
            adb.get_meta(con, "schema_version")
    finally:
        holder.rollback()
        holder.close()


def test_a_genuinely_foreign_file_says_what_it_said_before(tmp_path):
    p = str(tmp_path / "other.db")
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE something(x)")
    c.commit()
    c.close()
    with pytest.raises(ArepoError, match=r"isn't an Arepo case database \(it has no schema version\)"):
        connect(p)
    q = tmp_path / "notadb.db"
    q.write_bytes(b"this is not a database at all, just made-up text " * 20)
    with pytest.raises(sqlite3.DatabaseError):          # unchanged: a non-database file still raises as before
        connect(str(q))
