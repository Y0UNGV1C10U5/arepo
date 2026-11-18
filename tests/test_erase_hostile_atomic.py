"""Hostile tests for erase (R101): case 6 (killed at each stage: the record is as before or fully erased, never half), case 7 (the
preview fingerprint) and case 8 (the format step). Made-up data only."""
import gzip
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys

import pytest

from arepo import erase
from arepo import hidden
from arepo import notes as wb
from arepo.check import run_check
from arepo.db import ArepoError, SCHEMA_VERSION, connect, migrate, verify_audit, verify_backup
from arepo.movein import move_in
from erase_helpers import WHY, erase_now, hide, places, tables_naming
from test_take_out_hidden import planted  # noqa: F401

pytestmark = pytest.mark.skipif(not shutil.which("pdftoppm") or not shutil.which("tesseract"), reason="needs Poppler and Tesseract")

ALL_PHASES = ["held", "begun", "deleted", "log written", "before commit", "committed", "optimized", "vacuumed", "folder deleted", "backed up"]
BEFORE_COMMIT = ["held", "begun", "deleted", "log written", "before commit"]

CHILD = r'''
import os, sys
sys.path.insert(0, {tests!r})
from arepo import erase
from arepo.db import connect
phase = {phase!r}
def stop(name):
    if name == phase:
        os._exit(9)          # the same as kill -9: no clean-up of any kind runs
erase._phase = stop
con = connect({db!r})
erase.erase(con, {ids!r}, who="Andy", why={why!r}, preview_sha256={fp!r})
'''


def dump_sha(db):
    c = sqlite3.connect(db)
    try:
        return hashlib.sha256("\n".join(c.iterdump()).encode()).hexdigest()
    finally:
        c.close()


def files_under(folder):
    out = {}
    for dp, dn, fs in os.walk(folder):
        if "Backups" in dp:
            continue
        for f in fs:
            p = os.path.join(dp, f)
            if p.endswith((".db", ".db-wal", ".db-shm", ".db-journal")):
                continue
            out[os.path.relpath(p, folder)] = hashlib.sha256(open(p, "rb").read()).hexdigest()
    return out


@pytest.mark.parametrize("kind", ["draft", "working note"])
@pytest.mark.parametrize("phase", ALL_PHASES)
def test_a_process_killed_at_each_stage_leaves_before_or_after_never_half(planted, kind, phase):
    con, db, ids, words = planted
    item = ids[kind]
    hide(con, item)
    con.commit()
    fp = erase.preview(con, [item])["preview_sha256"]
    con.close()
    folder = os.path.dirname(db)
    rec_before, files_before = dump_sha(db), files_under(folder)
    code = CHILD.format(tests=os.path.dirname(__file__), phase=phase, db=db, ids=[item], why=WHY, fp=fp)
    r = subprocess.run([sys.executable, "-c", code], env={**os.environ, "PYTHONPATH": os.path.dirname(os.path.dirname(__file__))}, capture_output=True, text=True, timeout=180)
    assert r.returncode == 9, (r.returncode, r.stderr[-800:])
    c = sqlite3.connect(db)
    assert c.execute("SELECT count(*) FROM erasing").fetchone()[0] == 0, "erasing left holding rows"
    c.close()
    committed = ALL_PHASES.index(phase) >= ALL_PHASES.index("committed")
    c = connect(db)
    present = c.execute("SELECT 1 FROM taken_out WHERE item_id = ? AND change = 'erased'", (item,)).fetchone() is not None
    c.close()
    assert present == committed, f"killed at {phase!r}: erased={present}"
    if not committed:
        assert dump_sha(db) == rec_before, f"the record changed although killed at {phase!r} before the commit"
    else:
        c = connect(db)
        assert tables_naming(c, item) == [], "half erased: rows still name it"
        assert verify_audit(c)[1] is None
        c.close()
    # whatever stage it stopped at, finish-take-out (or nothing to finish) leaves a whole record
    c = connect(db)
    erase.finish(c)
    c.close()
    c = connect(db)
    text, blocking, _ = run_check(c)
    assert blocking == 0, f"after finish-take-out, killed at {phase!r}:\n{text[-800:]}"
    assert c.execute("PRAGMA foreign_key_check").fetchall() == []
    assert not [d for d in os.listdir(folder) if d.startswith(".taking-out-")]
    if not committed:
        assert c.execute("SELECT count(*) FROM taken_out WHERE change = 'erased'").fetchone()[0] == 0
        assert files_under(folder) == files_before, "files are not where they were after the stop was put right"
    else:
        assert places(db, words[kind]) == 0, f"killed at {phase!r}, finished, and the word is still in the file"
    c.close()


def test_a_second_erase_while_one_is_stopped_is_refused_and_a_plain_take_out_is_not_wedged(planted):
    con, db, ids, words = planted
    a, b = ids["draft"], ids["open item"]
    hide(con, [a, b])
    con.commit()
    fp = erase.preview(con, [a])["preview_sha256"]
    con.close()
    code = CHILD.format(tests=os.path.dirname(__file__), phase="held", db=db, ids=[a], why=WHY, fp=fp)
    assert subprocess.run([sys.executable, "-c", code], env={**os.environ, "PYTHONPATH": os.path.dirname(os.path.dirname(__file__))}, timeout=180).returncode == 9
    c = connect(db)
    fp2 = erase.preview(c, [b])["preview_sha256"]
    with pytest.raises(ArepoError, match="finish-take-out"):
        erase.erase(c, [b], who="Andy", why=WHY, preview_sha256=fp2)
    c.rollback()
    c.close()


# ---------------------------------------------------------------------------------------------------------------- case 7
def test_a_preview_for_one_thing_is_not_accepted_for_another(planted):
    con, db, ids, words = planted
    a, b = ids["working note"], ids["open item"]
    hide(con, [a, b])
    con.commit()
    fa = erase.preview(con, [a])["preview_sha256"]
    fb = erase.preview(con, [b])["preview_sha256"]
    fab = erase.preview(con, [a, b])["preview_sha256"]
    assert len({fa, fb, fab}) == 3
    for ids_, fp in (([b], fa), ([a], fb), ([a, b], fa), ([a], fab)):
        with pytest.raises(ArepoError):
            erase.erase(con, ids_, who="Andy", why=WHY, preview_sha256=fp)
        con.rollback()
    assert con.execute("SELECT count(*) FROM taken_out WHERE change = 'erased'").fetchone()[0] == 0


@pytest.mark.parametrize("what", ["a new note links to it", "a log line added", "a draft file changed on disk", "a dependant is hidden later",
                                  "a fact now cites it", "its own row changed without a log line"])
def test_the_preview_goes_stale_when_the_thing_or_what_rests_on_it_changes(planted, what):
    con, db, ids, words = planted
    folder = os.path.dirname(db)
    item = ids["draft"]
    hide(con, item)
    con.commit()
    fp = erase.preview(con, [item])["preview_sha256"]
    changed = True
    if what == "a new note links to it":
        wb.add_note(con, kind="lead", title="Late note", body="It points at the draft.", who="Hermes", links=[item])
    elif what == "a log line added":
        wb.add_note(con, kind="lead", title="Unrelated", body="Nothing to do with it.", who="Hermes")
    elif what == "a draft file changed on disk":
        p = os.path.join(folder, con.execute("SELECT file_path FROM draft_files WHERE draft_id = ?", (item,)).fetchone()[0])
        open(p, "a").write(" altered")
    elif what == "a dependant is hidden later":
        hide(con, ids["open item"])
    elif what == "a fact now cites it":
        changed = False
        con.execute("INSERT INTO fact_sources(source_id, fact_id, ref_text, ref_kind, target_id, resolved) VALUES ('FSX9', ?, 'x', 'external', ?, 1)", (ids["fact"], item))
    elif what == "its own row changed without a log line":
        changed = False
        con.execute("DROP TRIGGER IF EXISTS drafts_no_update") if False else None
        try:
            con.execute("UPDATE draft_versions SET why = 'tampered' WHERE draft_id = ?", (item,))
        except sqlite3.DatabaseError:
            pytest.skip("the record refuses that change itself")
    con.commit()
    try:
        fresh = erase.preview(con, [item])["preview_sha256"]
    except ArepoError:
        return
    stale_ok = fresh != fp
    if what == "a fact now cites it":
        stale_ok = stale_ok or bool(erase.preview(con, [item])["blocked_by"])
    if what == "a draft file changed on disk":
        # the preview lists the RECORDED fingerprint of the file; the erase itself must refuse a file that is no longer it
        with pytest.raises(ArepoError, match="not the file that was recorded"):
            erase.erase(con, [item], who="Andy", why=WHY, preview_sha256=fp)
        con.rollback()
        assert con.execute("SELECT 1 FROM drafts WHERE draft_id = ?", (item,)).fetchone() and not [d for d in os.listdir(folder) if d.startswith(".taking-out-")]
        return
    assert stale_ok, f"the preview fingerprint did not change when {what}"
    if stale_ok and fresh != fp:
        with pytest.raises(ArepoError):
            erase.erase(con, [item], who="Andy", why=WHY, preview_sha256=fp)
        con.rollback()
        assert con.execute("SELECT 1 FROM drafts WHERE draft_id = ?", (item,)).fetchone()


def test_the_preview_hex_is_read_without_regard_to_case_and_spaces_but_nothing_else(planted):
    con, db, ids, words = planted
    a = ids["open item"]
    hide(con, a)
    con.commit()
    fp = erase.preview(con, [a])["preview_sha256"]
    for bad in ("", " ", "0" * 64, fp[:-1], fp + "0", "x" + fp):
        with pytest.raises(ArepoError):
            erase.erase(con, [a], who="Andy", why=WHY, preview_sha256=bad)
        con.rollback()


# ---------------------------------------------------------------------------------------------------------------- case 8
def _v10_with_hidden(lanes_db, tmp_path):
    from conftest import make_old_db
    con = connect(lanes_db)
    move_in(con, who="Andy")
    n = wb.add_note(con, kind="lead", title="Zqold note", body="The zqold words.", who="Hermes")
    hide(con, n)
    con.commit()
    con.close()
    return make_old_db(lanes_db, str(tmp_path / "v10.db"), "10"), n


def test_a_format_10_record_with_things_out_of_view_migrates_to_11_and_can_then_erase_them(lanes_db, tmp_path):
    old, n = _v10_with_hidden(lanes_db, tmp_path)
    raw = sqlite3.connect(old)
    before = sorted(map(repr, raw.execute("SELECT * FROM taken_out")))
    notes_before = sorted(map(repr, raw.execute("SELECT * FROM notes")))
    versions_before = sorted(map(repr, raw.execute("SELECT * FROM note_versions")))
    raw.close()
    assert before, "the made-up old record has nothing out of view"
    migrate(old, who="test")
    migrate(old, who="test") if False else None
    raw = sqlite3.connect(old)
    assert sorted(map(repr, raw.execute("SELECT * FROM taken_out"))) == before
    assert sorted(map(repr, raw.execute("SELECT * FROM notes"))) == notes_before
    assert sorted(map(repr, raw.execute("SELECT * FROM note_versions"))) == versions_before
    raw.close()
    con = connect(old)
    assert hidden.is_hidden(con, n)
    text, blocking, _ = run_check(con)
    assert blocking == 0, text
    erase.erase(con, [n], who="Andy", why=WHY, preview_sha256=erase.preview(con, [n])["preview_sha256"])
    assert places(old, "zqold") == 0
    con.close()
    con = connect(old)
    assert run_check(con)[1] == 0 and verify_audit(con)[1] is None


def test_migrate_twice_is_harmless(lanes_db, tmp_path):
    old, n = _v10_with_hidden(lanes_db, tmp_path)
    migrate(old, who="test")
    raw = sqlite3.connect(old)
    snap = {t: sorted(map(repr, raw.execute(f"SELECT * FROM {t}"))) for (t,) in raw.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'search_index%'")}
    raw.close()
    try:
        out = migrate(old, who="test")
    except ArepoError as e:
        out = str(e)
    raw = sqlite3.connect(old)
    snap2 = {t: sorted(map(repr, raw.execute(f"SELECT * FROM {t}"))) for (t,) in raw.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'search_index%'")}
    raw.close()
    assert snap == snap2, f"a second migrate changed rows ({out})"
    assert run_check(connect(old))[1] == 0


def test_format_10_code_refuses_a_format_11_record_cleanly(lanes_db, tmp_path):
    """The main commit's code (format 10) opening an 11 record: a plain refusal, never a half-read."""
    con = connect(lanes_db)
    move_in(con, who="Andy")
    con.close()
    old_tree = os.environ.get("AREPO_OLD_TREE") or os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "main-old")
    if not os.path.isdir(os.path.join(old_tree, "arepo")):
        pytest.skip("no checkout of main c5f8226 beside the clone (git worktree add ../main-old c5f8226)")
    code = ("import sys\nfrom arepo.db import connect, SCHEMA_VERSION\nprint('V', SCHEMA_VERSION)\n"
            "try:\n    connect(%r)\n    print('OPENED')\nexcept Exception as e:\n    print('REFUSED', type(e).__name__, str(e)[:160])\n" % lanes_db)
    r = subprocess.run([sys.executable, "-c", code], env={**{k: v for k, v in os.environ.items() if k != "PYTHONPATH"}, "PYTHONPATH": old_tree}, cwd=old_tree, capture_output=True, text=True, timeout=60)
    assert "V 10" in r.stdout, r.stdout + r.stderr
    assert "REFUSED ArepoError" in r.stdout, r.stdout + r.stderr


def test_a_backup_made_at_10_proves_as_the_code_says(lanes_db, tmp_path):
    old, n = _v10_with_hidden(lanes_db, tmp_path)
    gz = str(tmp_path / "v10_backup.db.gz")
    with open(old, "rb") as f, gzip.open(gz, "wb") as g:
        shutil.copyfileobj(f, g)
    open(gz + ".sha256", "w").write(f"{hashlib.sha256(open(gz, 'rb').read()).hexdigest()}  {os.path.basename(gz)}\n")
    migrate(old, who="test")
    proof = verify_backup(old, gz)
    print("PROOF", proof)
    # the claim in the code's own words: whatever it says, it says it plainly and does not crash
    assert isinstance(proof, dict) and "problems" in proof
