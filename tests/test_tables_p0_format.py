"""Part P0 of the four tables (docket, discovery, authorities, costs): the record format step 11 to 12. Made-up data only.

Format 12 adds tables and nothing else: every existing row is word for word as it was, and the only new log line is the migration's
own. The step is tried on a record made by the code that really wrote format 11 (tests/scrub_old_helpers.py pins its commit), one
that already has things out of view AND erased for good (the test SITTINGS.md:904 said was missing), and on a format-11 backup."""
import gzip
import json
import os
import shutil
import sqlite3
import subprocess
import sys

import pytest

from arepo import erase, hidden, lanes
from arepo.check import run_check
from arepo.db import ArepoError, MIGRATES_FROM, SCHEMA_VERSION, connect, migrate, migrate_open, verify_audit
from arepo.movein import move_in
from conftest import FIXTURES, make_old_db

NEW_TABLES = {"docket", "docket_versions", "discovery", "discovery_versions", "authorities", "authority_versions", "authority_uses",
              "costs", "cost_versions"}

needs_git = pytest.mark.skipif(not shutil.which("git"), reason="needs git (the format-11 code is unpacked from its commit)")


def _rows(path, skip=()):
    c = sqlite3.connect(path)
    out = {}
    for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'search_index%' ORDER BY name"):
        if t not in skip:
            out[t] = sorted(map(repr, c.execute(f"SELECT * FROM {t}")))
    c.close()
    return out


def _names(c):
    return {(r[0], r[1]) for r in c.execute("SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}


def _triggers(c):
    return {r[0]: r[1] for r in c.execute("SELECT name, sql FROM sqlite_master WHERE type = 'trigger'")}


def _step_checks(old, v_from):
    """Everything a one-step migration of a made-up record must show, whatever is in it."""
    with pytest.raises(ArepoError, match="migrate"):
        connect(old)                                                          # 12 does not silently read an 11
    before = _rows(old, skip=("meta",))
    n_log = len(before["audit"])
    assert "up to version 12" in migrate(old, who="test")
    after = _rows(old, skip=("meta",))
    assert set(after) == set(before) | NEW_TABLES
    assert all(after[t] == [] for t in NEW_TABLES)
    for t, rows in before.items():
        if t == "audit":
            assert set(rows) <= set(after[t]) and len(after[t]) == n_log + 1       # only the migration's own log line is new
        else:
            assert after[t] == rows, f"{t} changed"
    con = connect(old)
    assert con.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0] == SCHEMA_VERSION == "12"
    last = con.execute("SELECT action, detail_json FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
    assert last[0] == "migrate" and json.loads(last[1])["from"] == v_from and json.loads(last[1])["to"] == "12"
    return con


def test_the_format_numbers_and_the_frozen_format_11_schema():
    assert SCHEMA_VERSION == "12" and "11" in MIGRATES_FROM and MIGRATES_FROM[-1] == "11"
    frozen = open(os.path.join(FIXTURES, "schema_v11.sql"), encoding="utf-8").read()
    assert "schema version 11" in frozen.splitlines()[0]
    for t in ("docket", "discovery", "authorities", "authority_uses", "costs"):
        assert f"CREATE TABLE IF NOT EXISTS {t} " not in frozen                  # frozen BEFORE the tables were added
    assert "CREATE TABLE IF NOT EXISTS erasing " in frozen and "CREATE TABLE IF NOT EXISTS evidence_wanted " in frozen


def test_a_format_11_record_comes_up_to_12_with_every_existing_row_the_same(lanes_db, tmp_path):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    con.close()
    old = make_old_db(lanes_db, str(tmp_path / "v11.db"), "11")
    raw = sqlite3.connect(old)
    assert raw.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0] == "11"
    assert not raw.execute("SELECT 1 FROM sqlite_master WHERE name = 'docket'").fetchone()
    raw.close()
    con = _step_checks(old, "11")
    fresh = connect(str(tmp_path / "fresh.db"), create=True)
    assert _names(con) == _names(fresh)
    assert _triggers(con) == _triggers(fresh)                                 # the same triggers as a record made new
    for t in NEW_TABLES:
        assert con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] == 0
    assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    assert verify_audit(con)[1] is None and run_check(con)[1] == 0
    assert "already at version 12" in migrate(old, who="test")


def test_every_new_table_has_its_triggers_after_the_step(lanes_db, tmp_path):
    old = make_old_db(lanes_db, str(tmp_path / "v11.db"), "11")
    migrate(old, who="test")
    con = connect(old)
    trig = _triggers(con)
    for p in ("docket", "discovery", "authority", "cost"):
        got = {n for n in trig if n.startswith(p + "_") and not n.startswith("authority_uses")}
        assert len(got) == 9, (p, sorted(got))
    assert {"authority_uses_only_ended", "authority_uses_no_delete"} <= set(trig)
    assert all("erasing" in trig[n] for n in trig if n.endswith("no_delete") and n.split("_")[0] in ("docket", "discovery", "authority", "cost"))


def test_12_will_not_open_an_older_record_and_an_older_arepo_will_not_open_a_12_record(lanes_db, tmp_path):
    old = make_old_db(lanes_db, str(tmp_path / "v11.db"), "11")
    with pytest.raises(ArepoError, match="arepo migrate"):
        connect(old)
    migrate(old, who="test")
    from scrub_old_helpers import old_code
    code = old_code("11")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.update(PYTHONPATH=code, PYTHONDONTWRITEBYTECODE="1")
    prog = "from arepo.db import connect, ArepoError\ntry:\n    connect(%r)\n    print('OPENED')\nexcept ArepoError as e:\n    print('REFUSED', e)\n" % old
    p = subprocess.run([sys.executable, "-c", prog], capture_output=True, text=True, env=env, cwd=code, timeout=120)
    assert "REFUSED" in p.stdout and "schema 12" in p.stdout and "OPENED" not in p.stdout, p.stdout + p.stderr


def _state(db):
    """Everything a person could compare before and after a step, from the file as it is: every table's rows (the log with its blanked
    lines, taken_out, fingerprints, the search index included), meta apart from the format number, the sets the erase keeps."""
    from arepo.db import retired_ids
    c = connect(db, check_version=False)
    try:
        tabs = _rows(db, skip=("meta",))
        index = sorted(map(repr, c.execute("SELECT kind, object_id, title, text FROM search_index")))
        meta = {k: v for k, v in c.execute("SELECT key, value FROM meta") if k != "schema_version"}
        return {"tables": tabs, "index": index, "meta": meta, "retired": sorted(retired_ids(c)), "hidden": sorted(hidden.hidden_ids(c)),
                "erasing": c.execute("SELECT count(*) FROM erasing").fetchone()[0], "triggers": _triggers(c)}
    finally:
        c.close()


def _made_by_format_11(tmp_path):
    from scrub_old_helpers import run_old
    case = tmp_path / "case"
    case.mkdir()
    db, folder = str(case / "case.db"), str(case / "Backups" / "arepo")
    r = run_old("11", {"db": db, "folder": folder, "version": "11", "erase_old": True})
    raw = sqlite3.connect(db)                                   # a carried-over clock whose words name no day (as the old timeline's import makes them)
    raw.execute("INSERT INTO clocks(clock_id, label, due_text, source_status, legacy_ref) VALUES ('K9', 'Zqclock when the court gets round to it', 'when the court sets it', 'old timeline', 'L9')")
    raw.commit()
    assert raw.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0] == "11"
    raw.close()
    return db, folder, str(case), r


@needs_git
def test_a_record_made_by_the_pinned_format_11_code_with_things_out_of_view_and_erased_comes_up_to_12(tmp_path):
    """SITTINGS.md:904: no record with something erased had been through a format step. This one was made, taken out and erased by the
    format-11 code itself (the commit pinned in scrub_old_helpers, unpacked with git archive), never by this working copy."""
    db, folder, root, r = _made_by_format_11(tmp_path)
    before = _state(db)
    raw = sqlite3.connect(db)
    erased = sorted(x[0] for x in raw.execute("SELECT item_id FROM taken_out WHERE change = 'erased'"))
    assert erased == sorted([r["x"], r["s"]]) and r["kept"] in [x[0] for x in raw.execute("SELECT item_id FROM taken_out WHERE change = 'out of view'")]
    assert any(json.loads(d).keys() == {"taken out"} for (d,) in raw.execute("SELECT detail_json FROM audit"))      # blanked log lines are there
    assert r["blocking"] == 0
    raw.close()
    con = _step_checks(db, "11")                                # a) every row of every table the same, only the migration's own log line new
    after = _state(db)
    assert after["tables"]["taken_out"] == before["tables"]["taken_out"] and after["index"] == before["index"] and after["meta"] == before["meta"]
    assert {t: v for t, v in after["tables"].items() if t not in NEW_TABLES and t != "audit"} == {t: v for t, v in before["tables"].items() if t != "audit"}
    assert [x for x in after["tables"]["audit"] if x not in before["tables"]["audit"]] and len(after["tables"]["audit"]) == len(before["tables"]["audit"]) + 1
    assert all(r_ in after["tables"]["audit"] for r_ in before["tables"]["audit"])                      # blanked lines included, word for word
    assert hidden.is_hidden(con, r["kept"]) and not hidden.is_hidden(con, r["x"])
    n_audit, bad = verify_audit(con)                            # b) the chain proves over the blanked lines
    assert bad is None and n_audit == len(after["tables"]["audit"])
    for row in con.execute("SELECT * FROM taken_out"):          # and every take-out row matches the log, both ways
        lines = [json.loads(d) for (d,) in con.execute("SELECT detail_json FROM audit WHERE action IN ('take-out', 'bring-back')")]
        assert any(str(row["seq"]) in (ln.get("changes") or {}) and (ln["changes"][str(row["seq"])] == hidden.change_sha(row)) for ln in lines), row["seq"]
    assert len(con.execute("SELECT seq FROM taken_out").fetchall()) == sum(len(ln.get("changes") or {}) for ln in
                                                                          [json.loads(d) for (d,) in con.execute("SELECT detail_json FROM audit WHERE action IN ('take-out', 'bring-back')")])
    assert erase.problems(con) == [] and con.execute("SELECT count(*) FROM erasing").fetchone()[0] == 0          # c)
    assert after["retired"] == before["retired"] and after["hidden"] == before["hidden"] and after["erasing"] == 0
    for name, sql in after["triggers"].items():                 # d) every never-delete trigger, old tables and new, can be passed by an erase
        if "BEFORE DELETE" in sql and name not in ("audit_no_delete", "taken_out_no_delete", "prints_no_delete", "erasing_no_delete"):
            assert "erasing" in sql, name
    for name in ("docket_no_delete", "docket_versions_no_delete", "discovery_no_delete", "discovery_versions_no_delete", "authority_no_delete",
                 "authority_versions_no_delete", "authority_uses_no_delete", "cost_no_delete", "cost_versions_no_delete", "notes_no_delete"):
        assert "erasing" in after["triggers"][name]
    assert {k: v for k, v in before["triggers"].items() if k in after["triggers"]} == {k: v for k, v in after["triggers"].items() if k in before["triggers"]}
    from arepo import notes as wb
    n = wb.add_note(con, kind="lead", title="Zqafter step", body="Made after the step.", who="Hermes")      # e) new numbers skip the erased ones
    assert int(n[1:]) > max(int(i[1:]) for i in (r["x"], r["kept"]) if i.startswith("N"))
    assert wb.add_note(con, kind="lead", title="Zqafter two", body="More.", who="Hermes") != n
    con.rollback()
    k = con.execute("SELECT * FROM clocks WHERE clock_id = 'K9'").fetchone()                               # f) nothing was worked out for the old clock
    assert k["due_date"] is None and k["due_time"] is None and "K9" not in str(json.loads(con.execute("SELECT detail_json FROM audit WHERE action = 'migrate'").fetchone()[0]).get("clocks_dated", ""))
    mig = json.loads(con.execute("SELECT detail_json FROM audit WHERE action = 'migrate'").fetchone()[0])
    assert set(mig) == {"from", "to"} or all(not v for kk, v in mig.items() if kk not in ("from", "to")), mig
    text, blocking, summ = run_check(con, files=False)          # g) CLEAN, with the same things to know as the format-11 checker said
    assert blocking == 0 and "RECORD CHECK" in text and "CLEAN" in text
    old = r["check"]
    for key, val in old.items():
        if key != "log_fingerprint":
            assert summ[key] == val, key
    # and the record carries on: a new thing is made and erased in the new format
    from erase_helpers import erase_now
    m = wb.add_note(con, kind="lead", title="Zqafter three", body="Erased in 12.", who="Hermes")
    con.commit()
    erase_now(con, [m])
    assert verify_audit(con)[1] is None and erase.problems(con) == [] and run_check(con, files=False)[1] == 0
    con.close()


@needs_git
def test_the_format_11_backups_made_before_and_after_the_erase_still_prove_and_the_scrub_brings_each_up_and_scrubs_it(tmp_path):
    from arepo.db import verify_backup
    from scrub_helpers import count, everywhere, raw as raw_of, restore
    from scrub_old_helpers import World, do_scrub_old
    db, folder, root, r = _made_by_format_11(tmp_path)
    migrate(db, who="test")
    con = connect(db)
    names = [r["b_plain"], r["b_rests"], r["b_hidden"], r["b_erased"]]
    for n in names:
        p = os.path.join(folder, n)
        mem = sqlite3.connect(":memory:")
        mem.deserialize(raw_of(p))
        assert mem.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0] == "11"
        mem.row_factory = sqlite3.Row
        migrate_open(mem, "(a copy of the backup, in memory)", "arepo")                   # the scrub's own way in
        assert mem.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0] == "12"
        assert verify_audit(mem)[1] is None and run_check(mem, files=False)[1] == 0, n
        assert verify_backup(db, p)["problems"] == [], n
    w = World(con=con, db=db, folder=folder, root=root, x=r["x"], s=r["s"], tok="zqolda", stok="zqstmo", version="11")
    res = do_scrub_old(w, [r["x"], r["s"]])
    assert set(res["scrubbed"]) >= {r["b_plain"], r["b_hidden"]} and r["b_erased"] not in res["scrubbed"]     # it holds nothing: not scrubbed, still proves
    for n in names:
        p = os.path.join(folder, n)
        assert count(p, "zqolda") == 0 and count(p, "zqstmo") == 0, n
        assert verify_backup(db, p)["problems"] == [], n
        c = restore(p, tmp_path, n + ".restored.db")
        assert run_check(c, files=False)[1] == 0 and verify_audit(c)[1] is None
        c.close()
    assert everywhere(root, "zqolda") == [] and everywhere(root, "zqstmo") == []


@needs_git
def test_a_failure_forced_late_in_the_step_leaves_the_file_byte_for_byte_as_it_was(tmp_path, monkeypatch):
    import hashlib
    from arepo import db as dbm
    db, folder, root, r = _made_by_format_11(tmp_path)
    sha = lambda: hashlib.sha256(open(db, "rb").read()).hexdigest()
    before, files = sha(), sorted(os.listdir(os.path.dirname(db)))
    real = dbm.set_meta

    def late(con, key, value):
        if key == "schema_version":
            raise RuntimeError("stopped late in the step")
        return real(con, key, value)
    monkeypatch.setattr(dbm, "set_meta", late)
    with pytest.raises(RuntimeError, match="stopped late"):
        migrate(db, who="test")
    assert sha() == before and sorted(os.listdir(os.path.dirname(db))) == files
    c = sqlite3.connect(db)
    assert c.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0] == "11"
    assert not c.execute("SELECT 1 FROM sqlite_master WHERE name = 'docket'").fetchone()
    c.close()
    monkeypatch.undo()
    assert "up to version 12" in migrate(db, who="test")                                  # and the step still goes through afterwards
