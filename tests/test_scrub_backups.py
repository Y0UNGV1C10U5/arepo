"""Scrubbing older backups of what was erased for good (R101, design B5, test 15). Made-up data only.
Each backup is the record as it was: the erased thing is taken out of view in a private copy of it the normal way, then erased the
normal way (same code), and the copy is packed back. Where something in that old backup rests on the thing, that backup is refused."""
import gzip
import json
import os
import shutil
import sqlite3
import subprocess
import sys

import pytest

from arepo import erase
from arepo import notes as wb
from arepo.check import run_check
from arepo.db import ArepoError, connect, verify_audit, verify_backup
from conftest import force
from erase_helpers import hide
from scrub_helpers import (SCRUB_WHY, World, build, count, do_scrub, everywhere, folder_of, live_seq_hash, make_backup, raw, restore,
                           scrub_lines, sha, snapshot)
from test_take_out_hidden import planted  # noqa: F401

pytestmark = pytest.mark.skipif(not shutil.which("pdftoppm") or not shutil.which("tesseract"), reason="needs Poppler and Tesseract")


@pytest.fixture
def w(planted):
    return build(planted)


def _clean(con):
    _, blocking, _ = run_check(con, files=False)
    return blocking


def test_the_scrubbed_backups_hold_the_words_nowhere_and_stand_on_their_own(w, tmp_path):
    assert count(os.path.join(w.folder, w.b1), w.tok) and count(os.path.join(w.folder, w.b2), w.tok)
    r = do_scrub(w)
    assert set(r["scrubbed"]) >= {w.b1, w.b2, w.before}
    for name in (w.b1, w.b2, w.before):
        p = os.path.join(w.folder, name)
        assert count(p, w.tok) == 0, name
        # it passes the full record check on its own, and works as a restore
        c = restore(p, tmp_path, name + ".restored.db")
        assert _clean(c) == 0
        assert verify_audit(c)[1] is None
        wb.add_note(c, kind="lead", title="Made after a restore", body="Written after restoring.", who="Hermes")
        c.commit()
        assert c.execute("SELECT count(*) FROM taken_out WHERE change = 'erased'").fetchone()[0] == 1
        c.close()
        assert verify_backup(w.db, p)["problems"] == [], name
    # no leftover file anywhere in the case folder holds the words (raw or unpacked), and no work file is left
    assert everywhere(w.root, w.tok) == []
    assert not [n for n in os.listdir(w.folder) if n.startswith(".") or n.endswith((".new", ".tmp", "-wal", "-shm", "-journal"))]
    assert _clean(w.con) == 0


def test_a_backup_that_holds_nothing_is_untouched_byte_for_byte(w):
    before = snapshot(w.folder)
    r = do_scrub(w)
    after = snapshot(w.folder)
    assert after[w.after] == before[w.after] and after[w.after + ".sha256"] == before[w.after + ".sha256"]
    assert w.after not in r["scrubbed"]
    assert not os.path.exists(os.path.join(w.folder, w.after + ".scrubbed.json"))
    assert {e["name"]: e["state"] for e in r["backups"]}[w.after] == "holds nothing"


def test_the_scrubbed_json_and_the_log_line_say_old_and_new_fingerprints(w):
    old = {n: sha(os.path.join(w.folder, n)) for n in (w.b1, w.b2)}
    do_scrub(w)
    lines = scrub_lines(w.db)
    assert len(lines) == 1
    d = json.loads(lines[0][1])
    for n in (w.b1, w.b2):
        j = json.load(open(os.path.join(w.folder, n + ".scrubbed.json")))
        assert j["old_sha256"] == old[n] == d["backups"][n]["old_sha256"]
        assert j["new_sha256"] == sha(os.path.join(w.folder, n)) == d["backups"][n]["new_sha256"]
        assert j["who"] == "Andy" and j["when"] and j["take_out_seq"] == d["take_out_seqs"][0]
        assert open(os.path.join(w.folder, n + ".sha256")).read().split()[0] == j["new_sha256"]
    assert w.tok not in lines[0][1].lower()                   # fingerprints and numbers only


def test_scrubbing_twice_changes_nothing_the_second_time(w):
    do_scrub(w)
    snap, last, nlines = snapshot(w.folder), live_seq_hash(w.db), len(scrub_lines(w.db))
    r = do_scrub(w)
    assert r["scrubbed"] == [] and snapshot(w.folder) == snap
    assert live_seq_hash(w.db) == last and len(scrub_lines(w.db)) == nlines


def test_the_preview_changes_nothing_and_shows_names_dates_sizes_never_words(w):
    from arepo import scrub
    snap, db_sha = snapshot(w.folder), sha(w.db)
    p = scrub.preview(w.con, [w.x])
    assert snapshot(w.folder) == snap and sha(w.db) == db_sha
    held = {e["name"] for e in p["backups"] if e["state"] == "holds it"}
    assert {w.b1, w.b2, w.before} <= held and w.after not in held
    for e in p["backups"]:
        assert e["made"] and e["size"] > 0
    assert w.tok not in json.dumps(p).lower()
    assert p["preview_sha256"] and p["fresh_backup"] == w.after


# ------------------------------------------------------------------------------------------------ who may, and when
def test_only_the_owner_may_scrub(w):
    from arepo import scrub
    p = scrub.preview(w.con, [w.x])
    snap = snapshot(w.folder)
    with pytest.raises(ArepoError, match="Only Andy"):
        scrub.scrub(w.con, [w.x], who="Hermes", why=SCRUB_WHY, preview_sha256=p["preview_sha256"])
    assert snapshot(w.folder) == snap and not scrub_lines(w.db)


def test_something_only_out_of_view_is_refused(planted):
    from arepo import scrub
    con, db, ids, words = planted
    x = ids["open item"]
    hide(con, x)
    with pytest.raises(ArepoError, match="erased for good"):
        scrub.preview(con, [x])
    with pytest.raises(ArepoError, match="erased for good"):
        scrub.scrub(con, [x], who="Andy", why=SCRUB_WHY, preview_sha256="a" * 64)
    with pytest.raises(ArepoError, match="erased for good"):
        scrub.preview(con, ["N99999"])


def test_a_stale_or_missing_preview_fingerprint_is_refused(w):
    from arepo import scrub
    p = scrub.preview(w.con, [w.x])
    snap = snapshot(w.folder)
    for fp in ("", "0" * 64):
        with pytest.raises(ArepoError, match="preview"):
            scrub.scrub(w.con, [w.x], who="Andy", why=SCRUB_WHY, preview_sha256=fp)
    wb.add_note(w.con, kind="lead", title="A later note", body="Written after the preview.", who="Hermes")
    w.con.commit()
    with pytest.raises(ArepoError, match="out of date"):
        scrub.scrub(w.con, [w.x], who="Andy", why=SCRUB_WHY, preview_sha256=p["preview_sha256"])
    assert snapshot(w.folder) == snap and not scrub_lines(w.db)


def test_it_needs_a_why(w):
    from arepo import scrub
    p = scrub.preview(w.con, [w.x])
    with pytest.raises(ArepoError, match="Say why"):
        scrub.scrub(w.con, [w.x], who="Andy", why="  ", preview_sha256=p["preview_sha256"])


def test_it_refuses_without_a_fresh_proved_backup_made_after_the_erase(w):
    from arepo import scrub
    away = os.path.join(w.root, "set-aside")
    os.makedirs(away)
    for n in (w.after, w.after + ".sha256"):
        os.rename(os.path.join(w.folder, n), os.path.join(away, n))
    snap = snapshot(w.folder)
    p = scrub.preview(w.con, [w.x])
    assert p["fresh_backup"] is None
    with pytest.raises(ArepoError, match="fresh backup"):
        scrub.scrub(w.con, [w.x], who="Andy", why=SCRUB_WHY, preview_sha256=p["preview_sha256"])
    assert snapshot(w.folder) == snap
    # one that does not prove (its bytes changed) does not count either
    for n in (w.after, w.after + ".sha256"):
        os.rename(os.path.join(away, n), os.path.join(w.folder, n))
    with open(os.path.join(w.folder, w.after), "ab") as f:
        f.write(b"tampered")
    p = scrub.preview(w.con, [w.x])
    assert p["fresh_backup"] is None
    with pytest.raises(ArepoError, match="fresh backup"):
        scrub.scrub(w.con, [w.x], who="Andy", why=SCRUB_WHY, preview_sha256=p["preview_sha256"])


def test_a_backup_made_before_the_erase_does_not_count_as_the_fresh_one(w):
    from arepo import scrub
    for n in (w.after, w.after + ".sha256"):
        os.remove(os.path.join(w.folder, n))
    assert scrub.preview(w.con, [w.x])["fresh_backup"] is None


# ------------------------------------------------------------------------------------------------ plain handling of odd files
def test_odd_backups_are_named_plainly_and_never_rewritten(w, tmp_path):
    f = w.folder
    src = os.path.join(f, w.b1)
    shutil.copy(src, os.path.join(f, "case_nosidecar_20260101.db.gz"))                       # no fingerprint file
    bad = os.path.join(f, "case_corrupt_20260101.db.gz")                                      # a corrupt gz whose fingerprint file matches
    open(bad, "wb").write(gzip.compress(b"this is not a database " * 50)[:-9])
    open(bad + ".sha256", "w").write(f"{sha(bad)}  case_corrupt_20260101.db.gz\n")
    other = os.path.join(f, "case_other_20260101.db.gz")                                      # another record: its last log line is not this one's
    tmp = str(tmp_path / "other.db")
    open(tmp, "wb").write(raw(src))
    c = connect(tmp)
    force(c, "UPDATE audit SET hash = ? WHERE seq = (SELECT max(seq) FROM audit)", ("f" * 64,))
    c.close()
    open(other, "wb").write(gzip.compress(open(tmp, "rb").read()))
    open(other + ".sha256", "w").write(f"{sha(other)}  case_other_20260101.db.gz\n")
    odd = ["case_nosidecar_20260101.db.gz", "case_corrupt_20260101.db.gz", "case_other_20260101.db.gz"]
    before = snapshot(f)
    r = do_scrub(w)
    after = snapshot(f)
    for n in odd:
        assert after[n] == before[n], n
        assert n in r["not_scrubbed"], n
    assert "fingerprint" in r["not_scrubbed"]["case_nosidecar_20260101.db.gz"]
    assert "opened" in r["not_scrubbed"]["case_corrupt_20260101.db.gz"]
    assert "isn't a copy of this record" in r["not_scrubbed"]["case_other_20260101.db.gz"]
    assert not any(os.path.exists(os.path.join(f, n + ".scrubbed.json")) for n in odd)
    assert w.b1 in r["scrubbed"] and count(os.path.join(f, w.b1), w.tok) == 0


# ------------------------------------------------------------------------------------------------ the proof
def test_a_forged_scrubbed_json_with_no_log_line_does_not_make_a_tampered_backup_prove(w):
    p = os.path.join(w.folder, w.b1)
    assert verify_backup(w.db, p)["problems"] == []
    tmp = p + ".open.db"                           # changed some other way: its own last log line is made to say something else
    open(tmp, "wb").write(raw(p))
    c = connect(tmp)
    force(c, "UPDATE audit SET hash = ? WHERE seq = (SELECT max(seq) FROM audit)", ("f" * 64,))
    c.close()
    open(p, "wb").write(gzip.compress(open(tmp, "rb").read()))
    os.remove(tmp)
    open(p + ".sha256", "w").write(f"{sha(p)}  {w.b1}\n")          # even with a fingerprint file made to match
    forged = {"old_sha256": "a" * 64, "new_sha256": sha(p), "take_out_seq": 1, "when": "2026-11-18T00:00:00+00:00", "who": "Andy",
              "kept_through": 1, "kept_hash": "b" * 64, "added_lines": 2, "before": {}}
    json.dump(forged, open(p + ".scrubbed.json", "w"))
    assert verify_backup(w.db, p)["problems"]


def test_a_scrubbed_backup_changed_afterwards_does_not_prove(w):
    do_scrub(w)
    p = os.path.join(w.folder, w.b1)
    assert verify_backup(w.db, p)["problems"] == []
    data = bytearray(open(p, "rb").read())
    data[len(data) // 2] ^= 1
    open(p, "wb").write(bytes(data))
    assert verify_backup(w.db, p)["problems"]


def test_a_scrubbed_backup_whose_json_is_gone_or_wrong_still_proves_because_the_json_is_only_a_convenience_copy(w):
    """(Changed with the reviewer's P1b: the file is tied to the live `scrub` line by its OWN fingerprint, never by what the json says.)"""
    do_scrub(w)
    p = os.path.join(w.folder, w.b1)
    j = json.load(open(p + ".scrubbed.json"))
    os.remove(p + ".scrubbed.json")
    assert verify_backup(w.db, p)["problems"] == []    # a scrubbed file with no json
    j["new_sha256"] = "c" * 64
    json.dump(j, open(p + ".scrubbed.json", "w"))
    assert verify_backup(w.db, p)["problems"] == []    # a json that does not match the file or the log


def _drop_a_row_in_the_work_copy(other):
    def hook(name, **kw):
        if name == "vacuumed":
            c = sqlite3.connect(kw["work"])
            force(c, "DELETE FROM evidence_wanted WHERE item_id = ?", (other,))
            c.close()
    return hook


def test_a_faulty_scrub_that_also_drops_another_row_does_not_prove_even_with_json_and_log_line(w, monkeypatch):
    """The scrub's own check is switched off here, so the faulty file is packed and recorded (json and live scrub line match it):
    the backup proof must still refuse it, because it looks at the rows, not only at the fingerprints."""
    from arepo import scrub
    monkeypatch.setattr(scrub, "_check_copy", lambda *a, **k: [])
    monkeypatch.setattr(scrub, "_phase", _drop_a_row_in_the_work_copy(w.ids["evidence-wanted item"]))
    do_scrub(w)
    p = os.path.join(w.folder, w.b1)
    j = json.load(open(p + ".scrubbed.json"))
    d = json.loads(scrub_lines(w.db)[0][1])
    assert j["new_sha256"] == sha(p) == d["backups"][w.b1]["new_sha256"]               # the json and the log line match the faulty file
    assert open(p + ".sha256").read().split()[0] == sha(p)
    proof = verify_backup(w.db, p)
    assert proof["problems"], proof
    assert any("evidence_wanted has" in x and "a row went" in x for x in proof["problems"]), proof          # the row count itself caught it
    assert verify_backup(w.db, os.path.join(w.folder, w.b2))["problems"]


def test_the_scrub_itself_refuses_a_copy_that_lost_another_row(w, monkeypatch):
    from arepo import scrub
    monkeypatch.setattr(scrub, "_phase", _drop_a_row_in_the_work_copy(w.ids["evidence-wanted item"]))
    snap = snapshot(w.folder)
    r = do_scrub(w)
    assert r["scrubbed"] == [] and set(r["not_scrubbed"]) >= {w.b1, w.b2, w.before}
    assert snapshot(w.folder) == snap and not scrub_lines(w.db)
    assert "add up" in r["not_scrubbed"][w.b1]


def test_the_proof_checks_the_line_before_the_scrubs_own_lines_against_the_live_log(w):
    do_scrub(w)
    p = os.path.join(w.folder, w.b1)
    j = json.load(open(p + ".scrubbed.json"))
    d = sqlite3.connect(":memory:")
    d.deserialize(raw(p))
    last = d.execute("SELECT seq, action, hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
    live = sqlite3.connect(w.db)
    # the backup's last line is its own take-out line, which the live log does not have under that number
    assert last[1] == "take-out" and last[0] > j["kept_through"]
    assert live.execute("SELECT hash FROM audit WHERE seq = ?", (last[0],)).fetchone()[0] != last[2]
    assert live.execute("SELECT hash FROM audit WHERE seq = ?", (j["kept_through"],)).fetchone()[0] == j["kept_hash"]
    assert verify_backup(w.db, p)["problems"] == []
    live.close()
    # the scrub line is an extra condition on top: with it gone from the live log, the same file does not prove
    lv = sqlite3.connect(w.db)
    force(lv, "UPDATE audit SET action = 'progress' WHERE action = 'scrub'")
    lv.close()
    assert verify_backup(w.db, p)["problems"]


def test_a_backup_of_the_same_numbers_but_another_history_before_the_scrubs_lines_does_not_prove(w):
    """The line just before the scrub's own lines must be the live log's own: change it in the scrubbed file and it is refused."""
    do_scrub(w)
    p = os.path.join(w.folder, w.b1)
    j = json.load(open(p + ".scrubbed.json"))
    tmp = p + ".open.db"
    open(tmp, "wb").write(raw(p))
    c = sqlite3.connect(tmp)
    force(c, "UPDATE audit SET hash = ? WHERE seq = ?", ("e" * 64, j["kept_through"]))
    c.close()
    new = gzip.compress(open(tmp, "rb").read())
    os.remove(tmp)
    open(p, "wb").write(new)
    assert verify_backup(w.db, p)["problems"]


def test_a_scrubbed_backup_is_proved_against_the_live_record_it_belongs_to(w, tmp_path):
    """Against another record whose line before the scrub's own lines differs, the same valid file does not prove."""
    do_scrub(w)
    p = os.path.join(w.folder, w.b1)
    j = json.load(open(p + ".scrubbed.json"))
    assert verify_backup(w.db, p)["problems"] == []
    elsewhere = str(tmp_path / "another_record.db")
    shutil.copy(w.db, elsewhere)
    c = sqlite3.connect(elsewhere)
    force(c, "UPDATE audit SET hash = ? WHERE seq = ?", ("d" * 64, j["kept_through"]))
    c.close()
    problems = verify_backup(elsewhere, p)["problems"]
    assert any(f"line {j['kept_through']}" in x for x in problems), problems


def test_the_nightly_jobs_proof_accepts_a_scrubbed_backup(w):
    do_scrub(w)
    for n in (w.b1, w.b2, w.before):
        proof = verify_backup(w.db, os.path.join(w.folder, n))
        assert proof["problems"] == [] and any("scrub" in x for x in proof["notes"])


def test_scrubbed_backups_keep_proving_as_the_live_record_goes_on_and_new_backups_prove(w):
    do_scrub(w)
    for i in range(3):
        wb.add_note(w.con, kind="lead", title=f"Later note {i}", body="Written after the scrub.", who="Hermes")
    w.con.commit()
    later = make_backup(w.con, "later")                              # the nightly job's own way of making and proving one
    assert verify_backup(w.db, later)["problems"] == []
    for n in (w.b1, w.b2, w.before):
        assert verify_backup(w.db, os.path.join(w.folder, n))["problems"] == [], n
    assert _clean(w.con) == 0


# ------------------------------------------------------------------------------------------------ what rests on it in an old backup
@pytest.fixture
def w2(planted):
    """backup 1 is made before a statement is settled from a note; backup 2 after (the statement rests on the note there, and a
    lead is linked to it); then the statement is erased first and the note after, as two erases in the live record."""
    con, db, ids, words = planted
    x = wb.add_note(con, kind="memory", title="Zqmemx boat at the pier", body="I remember the zqmemx boat leaving.", who="Hermes")
    con.commit()
    o = World(con=con, db=db, x=x, tok="zqmemx", ids=ids, folder=folder_of(db), root=os.path.dirname(db))
    o.b1 = os.path.basename(make_backup(con, "n1"))
    o.s = wb.settle(con, x, who="Andy", given_by="Zqwit", text="I saw the zqstmtx boat leave at nine.")
    con.commit()
    wb.add_note(con, kind="lead", title="A lead on the pier", body="Look at the pier.", who="Hermes", links=[x])
    con.commit()
    hide(con, [x, o.s])
    o.b2 = os.path.basename(make_backup(con, "n2"))
    erase.erase(con, [o.s], who="Andy", why="Andy asked for it to go: filed by mistake.", preview_sha256=erase.preview(con, [o.s])["preview_sha256"])
    erase.erase(con, [x], who="Andy", why="Andy asked for it to go for good: wrong note.", preview_sha256=erase.preview(con, [x])["preview_sha256"])
    o.after = os.path.basename(make_backup(con, "n3"))
    return o


def test_a_backup_where_something_rests_on_it_is_refused_untouched_and_named(w2):
    snap = snapshot(w2.folder)
    r = do_scrub(w2, [w2.x])
    after = snapshot(w2.folder)
    assert w2.b1 in r["scrubbed"] and w2.b2 not in r["scrubbed"]
    reason = r["not_scrubbed"][w2.b2]
    assert "not scrubbed" in reason and w2.s in reason and "rests on it there" in reason
    assert after[w2.b2] == snap[w2.b2] and after[w2.b2 + ".sha256"] == snap[w2.b2 + ".sha256"]
    assert not os.path.exists(os.path.join(w2.folder, w2.b2 + ".scrubbed.json"))
    assert count(os.path.join(w2.folder, w2.b2), w2.tok) > 0                        # it still holds it, and the result says so
    assert w2.b2 in r["still_holding"]
    r = do_scrub(w2, [w2.x, w2.s])                                                   # naming both clears it
    assert w2.b2 in r["scrubbed"] and not r["not_scrubbed"]
    for tok in (w2.tok, "zqstmtx"):
        assert everywhere(w2.root, tok) == []
    assert verify_backup(w2.db, os.path.join(w2.folder, w2.b2))["problems"] == []


def test_a_backup_with_a_workbench_link_to_it_is_scrubbed_and_restores(w2, tmp_path):
    do_scrub(w2, [w2.x, w2.s])
    for n in (w2.b1, w2.b2):
        c = restore(os.path.join(w2.folder, n), tmp_path, n + ".db")
        assert _clean(c) == 0
        assert c.execute("SELECT count(*) FROM note_links WHERE target_id = ?", (w2.x,)).fetchone()[0] == 0
        c.close()


# ------------------------------------------------------------------------------------------------ crashes
CHILD = r'''
import os, sys
sys.path.insert(0, {tests!r})
from arepo import scrub
from arepo.db import connect
phase = {phase!r}
def stop(name, **kw):
    if name == phase:
        os._exit(9)
scrub._phase = stop
con = connect({db!r})
ids = {ids!r}
p = scrub.preview(con, ids)
scrub.scrub(con, ids, who="Andy", why={why!r}, preview_sha256=p["preview_sha256"])
'''
PHASES = ["unpacked", "taken out of view", "erased", "vacuumed", "packed", "all built", "line written", "file replaced", "fingerprint written"]


@pytest.mark.parametrize("phase", PHASES)
def test_a_crash_at_every_step_leaves_old_or_new_never_half_and_a_rerun_finishes(w, phase):
    f = w.folder
    names = [w.b1, w.b2, w.before]
    old = {n: sha(os.path.join(f, n)) for n in names}
    keep = snapshot(f)
    code = CHILD.format(tests=os.path.dirname(__file__), db=w.db, ids=[w.x], why=SCRUB_WHY, phase=phase)
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONPATH"] = os.path.dirname(os.path.dirname(__file__))
    res = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=240)
    assert res.returncode == 9, res.stderr[-800:]
    for n in names:
        p = os.path.join(f, n)
        if sha(p) != old[n]:
            assert count(p, w.tok) == 0                           # a new one is whole and clean
        else:
            assert count(p, w.tok) > 0                            # an old one is whole and untouched
            assert verify_backup(w.db, p)["problems"] == []
        c = sqlite3.connect(":memory:")                           # whole either way: it opens and SQLite is content with it
        c.deserialize(raw(p))
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        c.close()
    assert snapshot(f)[w.after] == keep[w.after]
    do_scrub(w)                                                   # a rerun completes the job
    for n in names:
        p = os.path.join(f, n)
        assert count(p, w.tok) == 0, n
        assert verify_backup(w.db, p)["problems"] == [], (n, verify_backup(w.db, p))
        assert os.path.exists(p + ".scrubbed.json")
    assert everywhere(w.root, w.tok) == []
    assert not [n for n in os.listdir(f) if n.startswith(".")]
    assert len(scrub_lines(w.db)) == 1
    assert _clean(w.con) == 0


# ------------------------------------------------------------------------------------------------ a reader holding the live record
def test_a_reader_holding_the_live_record_gets_a_plain_answer_and_nothing_is_half_done(w, monkeypatch):
    from arepo import db as adb
    from arepo import scrub
    p = scrub.preview(w.con, [w.x])
    monkeypatch.setattr(adb, "BUSY_SECONDS", 0.2)
    con = connect(w.db)
    con.execute("PRAGMA busy_timeout = 200")
    holder = sqlite3.connect(w.db, timeout=0.2)
    holder.execute("BEGIN EXCLUSIVE")
    snap = snapshot(w.folder)
    try:
        with pytest.raises(ArepoError) as e:
            scrub.scrub(con, [w.x], who="Andy", why=SCRUB_WHY, preview_sha256=p["preview_sha256"])
    finally:
        holder.rollback()
        holder.close()
    assert "busy" in str(e.value) and "try again" in str(e.value).lower()
    assert snapshot(w.folder) == snap and not scrub_lines(w.db)
    r = do_scrub(w)                                            # and when the reader lets go it goes through
    assert w.b1 in r["scrubbed"]


def test_a_reader_part_way_through_a_read_stops_the_save_and_the_work_files_go(w, monkeypatch):
    """A reader that stays inside a read longer than Arepo waits lets the scrub build its copies but not save its line: the answer is
    plain, every backup is exactly as it was, no work file (they hold the words) is left, and a later run goes through."""
    from arepo import db as adb
    from arepo import scrub
    p = scrub.preview(w.con, [w.x])
    monkeypatch.setattr(adb, "BUSY_SECONDS", 0.2)
    con = connect(w.db)
    reader = sqlite3.connect(w.db, timeout=0.2)
    reader.execute("BEGIN")
    reader.execute("SELECT count(*) FROM audit").fetchone()
    snap = snapshot(w.folder)
    try:
        with pytest.raises(ArepoError) as e:
            scrub.scrub(con, [w.x], who="Andy", why=SCRUB_WHY, preview_sha256=p["preview_sha256"])
    finally:
        reader.rollback()
        reader.close()
    assert "busy" in str(e.value) and "Nothing was changed" in str(e.value)
    assert snapshot(w.folder) == snap and not scrub_lines(w.db)         # no hidden work file either
    assert everywhere(w.root, w.tok) != [] and not [n for n in os.listdir(w.folder) if n.startswith(".")]
    assert w.b1 in do_scrub(w)["scrubbed"]


# ------------------------------------------------------------------------------------------------ a second thing, later
def test_a_scrubbed_backup_is_scrubbed_again_for_a_second_thing(planted):
    con, db, ids, words = planted
    a, b = ids["working note"], ids["open item"]
    folder = folder_of(db)
    b1 = os.path.basename(make_backup(con, "n1"))
    for x in (a, b):
        hide(con, x)
        erase.erase(con, [x], who="Andy", why=f"Andy asked for {x} to go for good: it was filed by mistake.",
                    preview_sha256=erase.preview(con, [x])["preview_sha256"])
        make_backup(con, "after" + x)
        do_scrub(World(con=con, db=db, x=x, root=os.path.dirname(db), folder=folder))
        assert verify_backup(db, os.path.join(folder, b1))["problems"] == [], x
    for tok in (words["working note"], words["open item"]):
        assert everywhere(os.path.dirname(db), tok) == []
    assert _clean(con) == 0
