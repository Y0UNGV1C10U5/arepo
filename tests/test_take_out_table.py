"""Taking things out of view, step (a) (R101, Andy, 16 November 2026: "its my record my app, if i want something out we take it out").

The kept table taken_out and the hidden_ids helper, in the same schema step as R82 (9 to 10). Each change (out of view, brought
back) is a row of its own that can't be changed or removed; the latest change per thing decides whether it is out of view.
A record with nothing taken out reads exactly as it did. Made-up data only."""
import re
import sqlite3

import pytest

from arepo import fronts as fr
from arepo import joins
from arepo import notes as wb
from arepo import record
from arepo.check import run_check
from arepo.db import connect, migrate, now
from arepo.movein import move_in
from arepo.review import review
from conftest import make_old_db


def _row(con, item_id, kind, change, why="made up"):
    con.execute("INSERT INTO taken_out(item_id, kind, change, at, by, why, words_sha256, detail_json) VALUES (?,?,?,?,?,?,?,?)",
                (item_id, kind, change, now(), "Andy", why, "0" * 64, "{}"))


def test_a_new_record_has_the_table_and_nothing_is_out_of_view(tmp_path):
    from arepo.hidden import hidden_ids
    con = connect(str(tmp_path / "new.db"), create=True)
    assert con.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0] == "11"
    assert con.execute("SELECT count(*) FROM taken_out").fetchone()[0] == 0
    assert hidden_ids(con) == set()


def test_the_latest_change_decides_whether_a_thing_is_out_of_view(tmp_path):
    from arepo.hidden import hidden_ids
    con = connect(str(tmp_path / "new.db"), create=True)
    _row(con, "N1", "note", "out of view")
    _row(con, "N2", "note", "out of view")
    assert hidden_ids(con) == {"N1", "N2"}
    _row(con, "N1", "note", "brought back")
    assert hidden_ids(con) == {"N2"}
    _row(con, "N1", "note", "out of view")
    assert hidden_ids(con) == {"N1", "N2"}
    # the view the readers use says the same
    assert {r[0] for r in con.execute("SELECT item_id FROM hidden_now")} == {"N1", "N2"}


def test_a_change_is_kept_as_written(tmp_path):
    con = connect(str(tmp_path / "new.db"), create=True)
    _row(con, "N1", "note", "out of view")
    for sql in ("UPDATE taken_out SET why = 'other'", "DELETE FROM taken_out",
                "INSERT OR REPLACE INTO taken_out(seq, item_id, kind, change, at, by, why, words_sha256, detail_json) "
                "VALUES (1, 'N1', 'note', 'brought back', 'x', 'x', 'x', 'x', '{}')"):
        with pytest.raises(sqlite3.DatabaseError, match="kept as it was recorded"):
            con.execute(sql)
    with pytest.raises(sqlite3.IntegrityError):         # only the changes the design names
        _row(con, "N1", "note", "deleted")
    assert con.execute("SELECT count(*) FROM taken_out").fetchone()[0] == 1


def _answers(db):
    """What the readers say about a record, with the moment of asking left out."""
    con = connect(db)
    out = {"case_info": record.case_info(con), "clocks": record.clocks(con), "timeline": record.timeline(con),
           "fronts": fr.fronts_now(con), "list_fronts": fr.list_fronts(con), "brief": joins.brief(con),
           "notes": wb.list_notes(con), "review": review(con, stalled_days=21, limit=10, include_memories=False)}
    for front in fr.list_fronts(con)["fronts"]:
        out["front " + front["front_id"]] = fr.open_front(con, front["front_id"])
    return re.sub(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00", "AT", str(out))      # the moment of asking differs by seconds


def test_a_record_with_nothing_taken_out_reads_the_same_after_migrating_from_schema_9(lanes_db, tmp_path):
    """Design test 16: every fingerprint holds and every answer is the same as a record made new at 10."""
    con = connect(lanes_db)
    move_in(con, who="Andy")
    con.close()
    before = _answers(lanes_db)
    verdict = run_check(connect(lanes_db))
    old = make_old_db(lanes_db, str(tmp_path / "old9.db"), "9")
    raw = sqlite3.connect(old)
    assert not raw.execute("SELECT 1 FROM sqlite_master WHERE name = 'taken_out'").fetchone()
    raw.close()
    assert "up to version 11" in migrate(old, who="test")
    con = connect(old)
    names = lambda c: {(r[0], r[1]) for r in c.execute("SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}
    assert names(con) == names(connect(str(tmp_path / "fresh.db"), create=True))     # exactly what a new record has
    assert con.execute("SELECT count(*) FROM taken_out").fetchone()[0] == 0
    from arepo.hidden import hidden_ids
    assert hidden_ids(con) == set()
    assert run_check(con)[1] == 0 and run_check(con)[1] == verdict[1]
    assert _answers(old) == before
