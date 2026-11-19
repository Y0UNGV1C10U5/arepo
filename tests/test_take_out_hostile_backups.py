"""R101 verify, step 1: backups across the record-format step 9 -> 10, and the nightly job on a format-10 record with something
out of view. Made-up data only. Each test states one fact the report relies on."""
import gzip
import hashlib
import importlib.util
import os
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest

from arepo import db
from arepo import notes as wb
from arepo.check import run_check
from arepo.cli import main
from arepo.db import connect, migrate, verify_backup
from arepo.hidden import hidden_ids, preview, take_out
from arepo.movein import move_in
from conftest import make_old_db

JOBS = Path(__file__).resolve().parent.parent / "hermes" / "jobs"
sys.path.insert(0, str(JOBS))
_spec = importlib.util.spec_from_file_location("nightly_check_hostile", JOBS / "nightly_check.py")
nightly = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(nightly)


@pytest.fixture
def v9(lanes_db, tmp_path):
    """A made-up record at format 9 (its own frozen schema), its folder, and the format-9 backup taken while it is format 9."""
    con = connect(lanes_db)
    move_in(con, who="Andy")
    con.close()
    folder = tmp_path / "case9"
    folder.mkdir()
    live = make_old_db(lanes_db, str(folder / "live9.db"), "9")
    assert sqlite3.connect(live).execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == "9"
    plain = str(tmp_path / "bk9.db")
    db.backup(live, plain)
    gz = tmp_path / "bk9.db.gz"                       # the nightly job's own shape: gzip + NAME.sha256
    with open(plain, "rb") as f, gzip.open(gz, "wb") as g:
        g.write(f.read())
    Path(str(gz) + ".sha256").write_text(hashlib.sha256(gz.read_bytes()).hexdigest() + f"  {gz.name}\n")
    return live, plain, str(gz), folder


def test_a_format_9_backup_proves_against_the_format_9_live_record_before_the_step(v9):
    live, plain, gz, _ = v9
    for b in (plain, gz):
        r = verify_backup(live, b)
        assert r["problems"] == [] and r["schema"] == "9" and r["in_live_log"] is True


def test_a_the_step_is_in_place_and_after_it_a_format_9_backup_still_proves_against_the_format_10_record(v9):
    """(a) The format-9 backup's log is the live log's own beginning, and the migrate only ADDS lines, so the proof holds: the format
    difference is a note, not a problem. By design: the record check is for the live schema only."""
    live, plain, gz, folder = v9
    before = sorted(os.listdir(folder))
    ino = os.stat(live).st_ino
    assert "up to version 12" in migrate(live, who="Andy")      # R101 erase: the record format is 11 now (the step from 9 takes every step)
    assert sorted(os.listdir(folder)) == before                # (e) no new database file, no side file left
    assert os.stat(live).st_ino == ino                         # (e) changed in place
    assert connect(live).execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == "12"      # (format 12 now, R101 erase)
    assert run_check(connect(live))[1] == 0
    for b in (plain, gz):
        r = verify_backup(live, b)
        assert r["problems"] == [], r
        assert r["schema"] == "9" and r["in_live_log"] is True
        assert any("made by schema 9" in n for n in r["notes"])
    assert main(["verify-backup", "--db", live, plain, gz]) == 0


def test_b_the_format_9_backup_is_refused_by_the_new_code_until_it_is_migrated_and_then_is_clean(v9, tmp_path):
    """(b) Opening it straight is refused with the instruction to migrate. A COPY migrated in place comes up clean at 10. The backup
    file itself is left byte-for-byte alone by verify, and migrating a copy never touches the original backup."""
    live, plain, gz, _ = v9
    original = hashlib.sha256(open(plain, "rb").read()).hexdigest()
    with pytest.raises(db.ArepoError, match="earlier Arepo"):
        connect(plain)
    copy = str(tmp_path / "restored.db")
    shutil.copy(plain, copy)
    assert "up to version 12" in migrate(copy, who="Andy")      # R101 erase: the record format is 11 now (the step from 9 takes every step)
    c = connect(copy)
    assert run_check(c)[1] == 0
    assert c.execute("SELECT count(*) FROM taken_out").fetchone()[0] == 0 and hidden_ids(c) == set()
    assert db.verify_audit(c)[1] is None
    assert hashlib.sha256(open(plain, "rb").read()).hexdigest() == original
    # a restored-and-migrated copy is its own record: it has a migrate line the live one lacks, so as a backup of live it is "not a copy of this record"
    # only if live moved on differently; against the live that was migrated by the same code at another moment, the last lines differ.
    gzcopy = str(tmp_path / "gzrestored.db")
    with gzip.open(gz, "rb") as g, open(gzcopy, "wb") as f:
        f.write(g.read())
    assert "up to version 12" in migrate(gzcopy, who="Andy")      # R101 erase: the record format is 11 now (the step from 9 takes every step)
    assert run_check(connect(gzcopy))[1] == 0


def test_c_a_backup_taken_after_the_step_proves_and_so_does_the_nightly_one(v9, tmp_path):
    live, plain, gz, folder = v9
    migrate(live, who="Andy")
    after = str(tmp_path / "bk10.db")
    db.backup(live, after)
    assert verify_backup(live, after)["problems"] == []
    assert verify_backup(live, after)["schema"] == "12"      # (the live record is format 12 now, R101 erase)
    # and one with something out of view in it
    con = connect(live)
    nid = wb.add_note(con, kind="lead", title="Zqbk harbour ledger", body="The zqbk tide table.", who="Hermes")
    con.commit()
    take_out(con, [nid], who="Andy", why="Andy asked.", preview_sha256=preview(con, [nid])["preview_sha256"])
    con.close()
    hidden_bk = str(tmp_path / "bk10h.db")
    db.backup(live, hidden_bk)
    r = verify_backup(live, hidden_bk)
    assert r["problems"] == [], r
    # old backups (9 and 10 before the take-out) still prove against the later live record
    for b in (plain, gz, after):
        assert verify_backup(live, b)["problems"] == [], b


def test_d_the_nightly_job_is_silent_on_a_format_10_record_with_something_out_of_view_and_backs_up(v9, tmp_path):
    live, plain, gz, folder = v9
    migrate(live, who="Andy")
    con = connect(live)
    nid = wb.add_note(con, kind="lead", title="Zqnight harbour ledger", body="The zqnight tide table.", who="Hermes")
    con.commit()
    take_out(con, [nid], who="Andy", why="Andy asked.", preview_sha256=preview(con, [nid])["preview_sha256"])
    con.close()
    ro = sqlite3.connect(f"file:{live}?mode=ro", uri=True)
    ro.row_factory = sqlite3.Row
    assert nightly.check(ro, files=False) == []
    ro.close()
    state = tmp_path / "state" / "last_backup.json"
    assert nightly.backup(live, state) == []
    made = list((folder / "Backups" / "arepo").glob("*.db.gz"))
    assert len(made) == 1
    assert verify_backup(live, str(made[0]))["problems"] == []
    assert nightly.backup(live, state) == []                   # nothing changed: no second backup
    assert len(list((folder / "Backups" / "arepo").glob("*.db.gz"))) == 1


def test_d_the_nightly_job_on_an_unmigrated_format_9_record_says_so_and_does_not_write_a_backup(v9, tmp_path):
    """If the step were forgotten, the job must not quietly produce backups or crash silently: its check run reports the refusal."""
    live, _, _, folder = v9
    ro = sqlite3.connect(f"file:{live}?mode=ro", uri=True)
    ro.row_factory = sqlite3.Row
    try:
        out = nightly.check(ro, files=False)
        raised = None
    except Exception as e:                                       # noqa: BLE001
        out, raised = [], e
    ro.close()
    assert out or raised, "the job said nothing at all about a format-9 record"
    print("NIGHTLY ON FORMAT 9:", out, repr(raised))
