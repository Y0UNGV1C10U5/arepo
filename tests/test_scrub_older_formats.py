"""Scrub-backups reaches backups (and older records) made at an EARLIER record format (9 and 10), made by the code that wrote those
formats (tests/scrub_old_helpers.py pins the two commits). Made-up data only. The rare word is `zqolda`; the statement settled from it
says `zqstmo`."""
import gzip
import hashlib
import json
import os
import shutil
import sqlite3

import pytest

from arepo import cli, erase, hidden, scrub
from arepo.check import run_check
from arepo.db import ArepoError, SCHEMA_VERSION, canonical, connect, verify_audit, verify_backup
from conftest import force
from scrub_helpers import count, everywhere, live_seq_hash, raw, restore, scrub_lines, sha, snapshot
from scrub_old_helpers import OLD_COMMITS, do_scrub_old, old_world

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="needs git (the earlier code is unpacked from its commits)")


@pytest.fixture(params=["9", "10", "11"])
def ow(request, tmp_path):
    return old_world(tmp_path, request.param)


def _clean(con):
    return run_check(con, files=False)[1]


def _leftovers(folder):
    return [n for n in os.listdir(folder) if n.startswith(".") or n.endswith((".new", ".tmp", "-wal", "-shm", "-journal"))]


def _schema_of(path):
    c = sqlite3.connect(":memory:")
    c.deserialize(raw(path))
    try:
        return c.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0]
    finally:
        c.close()


def _repack(src_gz, name, folder, version):
    """A copy of a backup with another schema number in its meta (a made-up odd one), packed and fingerprinted like the rest."""
    tmp = os.path.join(folder, "..", f"{name}.tmp.db")
    open(tmp, "wb").write(raw(src_gz))
    c = connect(tmp, check_version=False)
    force(c, "UPDATE meta SET value = ? WHERE key = 'schema_version'", (version,))
    c.close()
    out = os.path.join(folder, name)
    open(out, "wb").write(gzip.compress(open(tmp, "rb").read()))
    os.remove(tmp)
    open(out + ".sha256", "w").write(f"{sha(out)}  {name}\n")
    return out


def test_the_earlier_code_really_is_the_pinned_commits(ow):
    assert ow.version in OLD_COMMITS
    assert _schema_of(os.path.join(ow.folder, ow.b_plain)) == ow.version
    assert _schema_of(os.path.join(ow.folder, ow.after)) == SCHEMA_VERSION


def test_the_preview_says_per_backup_it_is_at_an_earlier_format_and_will_be_brought_up_and_that_is_in_the_fingerprint(ow):
    p = scrub.preview(ow.con, [ow.x])
    e = {b["name"]: b for b in p["backups"]}[ow.b_plain]
    assert e["state"] == "holds it" and e["format"] == ow.version and e["brought_up"] is True
    assert "earlier format" in e["reason"] and f"schema {ow.version}" in e["reason"] and f"schema {SCHEMA_VERSION}" in e["reason"]
    assert "brought up to the current one as part of the scrub" in e["reason"]
    assert {b["name"]: b for b in p["backups"]}[ow.after]["brought_up"] is False
    body = {k: v for k, v in p.items() if k not in ("preview_sha256", "what_happens")}
    assert hashlib.sha256(canonical(["scrub preview", body]).encode()).hexdigest() == p["preview_sha256"]      # the lines above are in it
    assert ow.tok not in json.dumps(p).lower()


def test_an_earlier_format_backup_is_scrubbed_for_good_and_passes_everything(ow, tmp_path):
    names = [ow.b_plain] + ([ow.b_hidden] if ow.b_hidden else [])
    for n in names:
        assert count(os.path.join(ow.folder, n), ow.tok) > 0
    old = {n: sha(os.path.join(ow.folder, n)) for n in names}
    r = do_scrub_old(ow, [ow.x, ow.s])
    assert set(names) <= set(r["scrubbed"])
    for n in names:
        p = os.path.join(ow.folder, n)
        assert count(p, ow.tok) == 0 and count(p, ow.stok) == 0, n          # gunzipped bytes AND the raw file
        assert _schema_of(p) == SCHEMA_VERSION
        c = restore(p, tmp_path, n + ".restored.db")                       # opened with the current code, as a restore
        assert _clean(c) == 0 and verify_audit(c)[1] is None
        c.close()
        assert verify_backup(ow.db, p)["problems"] == [], n
        assert sha(p) != old[n]
    assert everywhere(ow.root, ow.tok) == [] and everywhere(ow.root, ow.stok) == []
    assert _leftovers(ow.folder) == []


def test_the_log_line_and_the_json_say_the_format_it_was_at_and_the_format_it_is_at_now(ow):
    do_scrub_old(ow, [ow.x, ow.s])
    d = json.loads(scrub_lines(ow.db)[0][1])
    e = d["backups"][ow.b_plain]
    j = json.load(open(os.path.join(ow.folder, ow.b_plain + ".scrubbed.json")))
    for src in (e, j):
        assert src["format_was"] == ow.version and src["format_now"] == SCHEMA_VERSION
    assert e["migrated"]["from"] == ow.version and e["migrated"]["to"] == SCHEMA_VERSION
    assert j["migrated"] == e["migrated"]
    cur = d["backups"][ow.after] if ow.after in d["backups"] else None
    assert cur is None                                                      # the current-format backup holds nothing: not scrubbed


def test_kept_through_is_the_backups_last_line_before_the_migrate_and_that_is_the_live_records_own_line(ow):
    c = sqlite3.connect(":memory:")
    c.deserialize(raw(os.path.join(ow.folder, ow.b_plain)))
    last = c.execute("SELECT seq, hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
    c.close()
    do_scrub_old(ow, [ow.x, ow.s])
    e = json.loads(scrub_lines(ow.db)[0][1])["backups"][ow.b_plain]
    assert (e["kept_through"], e["kept_hash"]) == tuple(last)
    live = sqlite3.connect(ow.db)
    assert live.execute("SELECT hash FROM audit WHERE seq = ?", (last[0],)).fetchone()[0] == last[1]
    live.close()
    s = sqlite3.connect(":memory:")
    s.deserialize(raw(os.path.join(ow.folder, ow.b_plain)))
    after = [r[0] for r in s.execute("SELECT action FROM audit WHERE seq > ? ORDER BY seq", (last[0],))]
    s.close()
    assert after[0] == "migrate" and set(after[1:]) == {"take-out"}         # the migrate's own line, then the scrub's


def test_what_migrate_adds_is_accounted_for_exactly_and_the_row_check_still_means_something(ow):
    """before = the rows as the backup had them (before the migrate). Migrating 9 or 10 up to 11 adds no row of the record's own
    (only its own `migrate` log line and, at 9, the new tables `taken_out`, `erasing` and `front_changes`, all empty): `added` is empty."""
    do_scrub_old(ow, [ow.x, ow.s])
    e = json.loads(scrub_lines(ow.db)[0][1])["backups"][ow.b_plain]
    c = sqlite3.connect(":memory:")
    c.deserialize(raw(os.path.join(ow.folder, ow.b_plain)))
    c.row_factory = sqlite3.Row
    assert e["migrated"]["added"] == {} and e["migrated"]["lines"] == 1
    assert e["before"]["notes"] == 2 and e["before"]["statements"] == 0 and "taken_out" not in e["before"]
    assert scrub.row_problems(c, e["kept_through"], e["before"], e["migrated"]) == []
    force(c, "DELETE FROM note_versions WHERE rowid = (SELECT max(rowid) FROM note_versions)")
    assert any("note_versions" in x for x in scrub.row_problems(c, e["kept_through"], e["before"], e["migrated"]))
    c.close()


def test_a_second_run_changes_nothing(ow):
    do_scrub_old(ow, [ow.x, ow.s])
    snap, last, n = snapshot(ow.folder), live_seq_hash(ow.db), len(scrub_lines(ow.db))
    r = do_scrub_old(ow, [ow.x, ow.s])
    assert r["scrubbed"] == [] and snapshot(ow.folder) == snap and live_seq_hash(ow.db) == last and len(scrub_lines(ow.db)) == n


def test_scrubbed_backups_keep_proving_as_the_live_record_goes_on(ow):
    from arepo import notes as wb
    do_scrub_old(ow, [ow.x, ow.s])
    wb.add_note(ow.con, kind="lead", title="Later note", body="Written after the scrub.", who="Hermes")
    ow.con.commit()
    for n in (ow.b_plain, ow.b_rests):
        assert verify_backup(ow.db, os.path.join(ow.folder, n))["problems"] == [], n
    assert verify_backup(ow.db, erase._backup(ow.con, "later"))["problems"] == []


def test_an_ordinary_earlier_format_backup_is_proved_the_old_way_with_its_note(ow):
    for n in (ow.b_plain, ow.b_rests):
        r = verify_backup(ow.db, os.path.join(ow.folder, n))
        assert r["problems"] == [] and r["schema"] == ow.version
        assert f"made by schema {ow.version}: checked whole and by its log" in " ".join(r["notes"])
        assert not any("scrub" in x for x in r["notes"])


# ------------------------------------------------------------------------------------------ what rests on it
def test_a_backup_where_something_rests_on_the_note_is_refused_and_untouched_and_one_where_nothing_does_is_scrubbed(ow):
    snap = snapshot(ow.folder)
    r = do_scrub_old(ow, [ow.x])                       # the statement rests on the note in b_rests (and in b_hidden)
    after = snapshot(ow.folder)
    assert ow.b_plain in r["scrubbed"] and ow.b_rests in r["not_scrubbed"]
    reason = r["not_scrubbed"][ow.b_rests]
    assert "rests on it there" in reason and ow.s in reason
    assert after[ow.b_rests] == snap[ow.b_rests] and after[ow.b_rests + ".sha256"] == snap[ow.b_rests + ".sha256"]
    assert not os.path.exists(os.path.join(ow.folder, ow.b_rests + ".scrubbed.json"))
    assert count(os.path.join(ow.folder, ow.b_rests), ow.tok) > 0 and ow.b_rests in r["still_holding"]
    r = do_scrub_old(ow, [ow.x, ow.s])                 # naming both clears it
    assert ow.b_rests in r["scrubbed"] and not r["not_scrubbed"]
    assert everywhere(ow.root, ow.tok) == [] and everywhere(ow.root, ow.stok) == []
    assert verify_backup(ow.db, os.path.join(ow.folder, ow.b_rests))["problems"] == []


def test_a_format_10_backup_made_after_both_went_out_of_view_is_scrubbed_without_hiding_again(tmp_path):
    w = old_world(tmp_path, "10")
    do_scrub_old(w, [w.x, w.s])
    c = sqlite3.connect(":memory:")
    c.deserialize(raw(os.path.join(w.folder, w.b_hidden)))
    n = c.execute("SELECT count(*) FROM taken_out WHERE change = 'out of view'").fetchone()[0]
    c.close()
    assert n == 2                                                   # its own two, from before: nothing was hidden a second time


# ------------------------------------------------------------------------------------------ refused, byte for byte
@pytest.mark.parametrize("odd", ["1", "13", "99"])        # (12 is the current format since the four tables)
def test_a_format_migrate_cannot_bring_up_or_a_newer_one_is_refused_plainly_and_left(ow, odd):
    p = _repack(os.path.join(ow.folder, ow.b_plain), "case_odd_20260101.db.gz", ow.folder, odd)
    snap = snapshot(ow.folder)
    r = do_scrub_old(ow, [ow.x, ow.s], backups=[ow.b_plain, "case_odd_20260101.db.gz"])
    assert "case_odd_20260101.db.gz" in r["not_scrubbed"]
    reason = r["not_scrubbed"]["case_odd_20260101.db.gz"]
    assert f"schema {odd}" in reason and ("newer" in reason or "can't bring" in reason)
    after = snapshot(ow.folder)
    assert ow.b_plain in r["scrubbed"]
    for k in ("case_odd_20260101.db.gz", "case_odd_20260101.db.gz.sha256"):
        assert after[k] == snap[k]
    assert not os.path.exists(p + ".scrubbed.json") and _leftovers(ow.folder) == []


def test_if_the_migrate_of_the_copy_fails_that_backup_is_refused_named_left_and_no_work_file_stays(ow, monkeypatch):
    import arepo.db as dbm
    real = dbm.migrate

    def broken(path, who="arepo"):
        c = sqlite3.connect(path)                      # starts to change the copy, then fails
        c.execute("CREATE TABLE half_done(a)")
        c.commit()
        c.close()
        raise ArepoError("made-up trouble while migrating")
    monkeypatch.setattr(dbm, "migrate", broken)
    snap = snapshot(ow.folder)
    r = do_scrub_old(ow, [ow.x, ow.s], backups=[ow.b_plain])
    assert ow.b_plain in r["not_scrubbed"] and "made-up trouble" in r["not_scrubbed"][ow.b_plain] and "brought up" in r["not_scrubbed"][ow.b_plain]
    assert snapshot(ow.folder) == snap and _leftovers(ow.folder) == [] and not scrub_lines(ow.db)
    monkeypatch.setattr(dbm, "migrate", real)
    r = do_scrub_old(ow, [ow.x, ow.s], backups=[ow.b_plain])                 # and once it works, the backup scrubs
    assert ow.b_plain in r["scrubbed"]


def test_a_crash_during_the_copys_migrate_leaves_the_backup_byte_for_byte_and_no_work_file(ow, monkeypatch):
    class Boom(RuntimeError):
        pass

    def stop(name, **kw):
        if name == "migrated":
            raise Boom(name)
    monkeypatch.setattr(scrub, "_phase", stop)
    snap = snapshot(ow.folder)
    with pytest.raises(Boom):
        do_scrub_old(ow, [ow.x, ow.s], backups=[ow.b_plain])
    assert snapshot(ow.folder) == snap and _leftovers(ow.folder) == [] and not scrub_lines(ow.db)
    import arepo.db as dbm
    monkeypatch.setattr(dbm, "migrate", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))      # killed inside the migrate itself
    monkeypatch.setattr(scrub, "_phase", lambda *a, **k: None)
    with pytest.raises(KeyboardInterrupt):
        do_scrub_old(ow, [ow.x, ow.s], backups=[ow.b_plain])
    assert snapshot(ow.folder) == snap and _leftovers(ow.folder) == []


def test_a_migrated_copy_whose_record_check_is_not_clean_is_refused_before_anything_is_erased(ow, monkeypatch):
    seen = []
    import arepo.check as chk
    real = chk.run_check

    def red(con, files=True):
        out = real(con, files=files)
        if con.execute("SELECT count(*) FROM taken_out WHERE change = 'erased'").fetchone()[0] == 0:       # the copy before any erase
            seen.append(1)
            return out[0], 3, out[2]
        return out
    monkeypatch.setattr(chk, "run_check", red)
    snap = snapshot(ow.folder)
    r = do_scrub_old(ow, [ow.x, ow.s], backups=[ow.b_plain])
    assert seen and ow.b_plain in r["not_scrubbed"] and "record check" in r["not_scrubbed"][ow.b_plain]
    assert "before" in r["not_scrubbed"][ow.b_plain] or "brought up" in r["not_scrubbed"][ow.b_plain]
    assert snapshot(ow.folder) == snap and _leftovers(ow.folder) == [] and not scrub_lines(ow.db)


def test_a_crash_at_every_phase_leaves_old_or_new_never_half_and_a_rerun_finishes(ow):
    # the phases are walked in a child process like the existing crash tests
    import subprocess
    import sys
    child = ("import os, sys\nfrom arepo import scrub\nfrom arepo.db import connect\nphase = sys.argv[3]\n"
             "def stop(name, **kw):\n    if name == phase:\n        os._exit(9)\nscrub._phase = stop\n"
             "con = connect(sys.argv[1])\nids = sys.argv[2].split(',')\np = scrub.preview(con, ids)\n"
             "scrub.scrub(con, ids, who='Andy', why='Andy wants the older backups cleaned of what he erased for good.', preview_sha256=p['preview_sha256'])\n")
    phases = ["unpacked", "migrated", "taken out of view", "erased", "vacuumed", "packed", "all built", "line written", "file replaced", "fingerprint written"]
    import tempfile
    from pathlib import Path
    base = Path(tempfile.mkdtemp(prefix="crashold-", dir=os.environ.get("TEST_SCRATCH") or None))
    for phase in phases:
        w = old_world(base / phase.replace(" ", "_"), ow.version)
        snap = snapshot(w.folder)
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        env["PYTHONPATH"] = os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + os.pathsep + os.path.dirname(os.path.abspath(__file__))
        subprocess.run([sys.executable, "-c", child, w.db, f"{w.x},{w.s}", phase], env=env, cwd=w.root, timeout=120)
        mid = snapshot(w.folder)
        for n in (w.b_plain, w.b_rests):                               # each file is the whole old one or the whole new one
            ok_old = mid[n] == snap[n]
            if not ok_old:
                assert count(os.path.join(w.folder, n), w.tok) == 0, (phase, n)
        r = do_scrub_old(w, [w.x, w.s])
        assert everywhere(w.root, w.tok) == [], phase
        assert _leftovers(w.folder) == [], phase
        for n in (w.b_plain, w.b_rests):
            assert verify_backup(w.db, os.path.join(w.folder, n))["problems"] == [], (phase, n)
        assert len(scrub_lines(w.db)) == 1, phase


# ------------------------------------------------------------------------------------------ a faulty scrub
def _drop_a_note_in_the_work_copy(name_after):
    def hook(name, **kw):
        if name == name_after:
            c = sqlite3.connect(kw["work"])
            force(c, "DELETE FROM notes WHERE title LIKE 'Zqbase%'")
            c.close()
    return hook


def test_a_faulty_scrub_of_an_earlier_format_backup_that_also_drops_another_row_does_not_prove(ow, monkeypatch):
    """The scrub's own check is switched off, so the faulty file is packed and recorded: the proof must still refuse it, by the rows."""
    monkeypatch.setattr(scrub, "_check_copy", lambda *a, **k: [])
    monkeypatch.setattr(scrub, "_phase", _drop_a_note_in_the_work_copy("vacuumed"))
    do_scrub_old(ow, [ow.x, ow.s])
    p = os.path.join(ow.folder, ow.b_plain)
    assert _schema_of(p) == SCHEMA_VERSION
    proof = verify_backup(ow.db, p)
    assert proof["problems"] and any("notes has" in x and "a row went" in x for x in proof["problems"]), proof


def test_the_scrub_itself_refuses_an_earlier_format_copy_that_lost_another_row(ow, monkeypatch):
    monkeypatch.setattr(scrub, "_phase", _drop_a_note_in_the_work_copy("vacuumed"))
    snap = snapshot(ow.folder)
    r = do_scrub_old(ow, [ow.x, ow.s], backups=[ow.b_plain])
    assert r["scrubbed"] == [] and ow.b_plain in r["not_scrubbed"] and "add up" in r["not_scrubbed"][ow.b_plain]
    assert snapshot(ow.folder) == snap and not scrub_lines(ow.db) and _leftovers(ow.folder) == []


# ------------------------------------------------------------------------------------------ the existing proof still stands
def test_the_nightly_jobs_proof_accepts_a_scrubbed_earlier_format_backup(ow):
    do_scrub_old(ow, [ow.x, ow.s])
    r = verify_backup(ow.db, os.path.join(ow.folder, ow.b_plain))
    assert r["problems"] == [] and r["schema"] == SCHEMA_VERSION and any("scrubbed" in x for x in r["notes"])


# ------------------------------------------------------------------------------------------ older records beside the live one
def _older_record(w, name="case_older.db", version=None):
    """An older record kept beside the live one as the way back: a copy of the format-N backup."""
    p = os.path.join(w.root, name)
    open(p, "wb").write(raw(os.path.join(w.folder, w.b_plain)))
    return p


def test_an_older_record_at_an_earlier_format_is_still_refused_by_default_and_the_refusal_names_the_flag(ow):
    old = _older_record(ow)
    before, snap = sha(old), snapshot(ow.folder)
    with pytest.raises(ArepoError) as e:
        do_scrub_old(ow, [ow.x, ow.s], records=[old])
    msg = str(e.value)
    assert "older record" in msg and f"format {ow.version}" in msg and "Nothing was changed" in msg
    assert "--bring-up-older-records" in msg and "same scrub can bring it up" in msg
    assert sha(old) == before and snapshot(ow.folder) == snap and not scrub_lines(ow.db)


def test_with_the_flag_an_older_record_is_handled_exactly_like_an_earlier_format_backup(ow):
    old = _older_record(ow)
    p = scrub.preview(ow.con, [ow.x, ow.s], records=[old], bring_up_older_records=True)
    e = {b["name"]: b for b in p["backups"]}["case_older.db"]
    assert e["kind"] == "record" and e["state"] == "holds it" and e["brought_up"] is True
    assert "older Arepo can no longer open" in e["reason"] and "this record file" in e["reason"]
    assert p["bring_up_older_records"] is True
    r = do_scrub_old(ow, [ow.x, ow.s], records=[old], bring_up_older_records=True)
    assert "case_older.db" in r["scrubbed"]
    assert count(old, ow.tok) == 0 and _schema_of(old) == SCHEMA_VERSION
    assert verify_backup(ow.db, old)["problems"] == []
    c = connect(old)                                                # opens as a record with the current code
    assert _clean(c) == 0
    c.close()
    e = json.loads(scrub_lines(ow.db)[0][1])["backups"]["case_older.db"]
    assert e["kind"] == "record" and e["format_was"] == ow.version and e["format_now"] == SCHEMA_VERSION and e["migrated"]["from"] == ow.version
    assert [n for n in os.listdir(ow.root) if n.startswith(".") and "scrub" in n] == []
    assert everywhere(ow.root, ow.tok) == []


def test_the_flag_does_not_bring_up_a_record_unless_the_flag_is_given_on_the_run_too(ow):
    old = _older_record(ow)
    p = scrub.preview(ow.con, [ow.x, ow.s], records=[old], bring_up_older_records=True)
    with pytest.raises(ArepoError, match="--bring-up-older-records"):
        scrub.scrub(ow.con, [ow.x, ow.s], who="Andy", why="Andy wants the older record cleaned too.", preview_sha256=p["preview_sha256"], records=[old])
    assert _schema_of(old) == ow.version


def test_an_older_record_at_a_format_migrate_cannot_bring_up_is_refused_even_with_the_flag(ow):
    old = _repack(os.path.join(ow.folder, ow.b_plain), "x.gz", ow.folder, "99")
    rec = os.path.join(ow.root, "case_newer.db")
    open(rec, "wb").write(raw(old))
    os.remove(old), os.remove(old + ".sha256")
    before = sha(rec)
    with pytest.raises(ArepoError, match="newer|can't bring"):
        do_scrub_old(ow, [ow.x, ow.s], records=[rec], bring_up_older_records=True)
    assert sha(rec) == before


def test_the_command_line_has_the_flag_and_tells_the_owner_the_old_code_can_no_longer_open_the_file(ow, capsys):
    old = _older_record(ow)
    assert cli.main(["scrub-backups-preview", "--db", ow.db, "--taken-out", ow.x, ow.s, "--also-record", old, "--bring-up-older-records"]) == 0
    out = capsys.readouterr().out
    fp = out.split("Preview fingerprint:")[1].split()[0]
    assert "earlier format" in out and "older Arepo can no longer open" in out and ow.tok not in out.lower()
    assert cli.main(["scrub-backups", "--db", ow.db, "--taken-out", ow.x, ow.s, "--who", "Andy", "--why", "Andy wants the older record cleaned too.",
                     "--preview", fp, "--also-record", old, "--bring-up-older-records"]) == 0
    assert count(old, ow.tok) == 0
