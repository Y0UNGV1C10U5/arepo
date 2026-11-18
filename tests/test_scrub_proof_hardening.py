"""The proof of a scrubbed backup, hardened (reviewer P1b, P1c, B). Made-up data only.

P1b  a scrubbed backup proves only if the log lines blanked in it, up to `kept_through`, are exactly the lines the LIVE record's own take-out
     line(s) for those things blanked (plus any the backup already had blanked); and it is tied to the live `scrub` line by the fingerprint
     of its OWN bytes: NAME.scrubbed.json is a convenience copy, and a forged, stale or missing one changes nothing either way.
P1c  a backup that doesn't prove (not merely one that matches its .sha256) is refused by the scrub, untouched; the old fingerprint the scrub
     records is of the bytes it read.
B    a stray NAME.scrubbed.json beside an ordinary backup doesn't turn its proof red; the next scrub clears it. A record that is busy while a
     backup is being proved gives 'not proved this time: the record is busy', never a crash (also through the nightly job's own proof path)."""
import gzip
import hashlib
import importlib.util
import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest

import arepo.db as dbm
from arepo import cli, erase, scrub
from arepo.db import verify_backup
from conftest import force
from scrub_helpers import count, raw, scrub_lines, sha, snapshot
from test_scrub_row_gate import Case, case  # noqa: F401  (the three worlds: current format, 9, 10)
from test_take_out_hidden import planted  # noqa: F401

pytestmark = pytest.mark.skipif(not shutil.which("pdftoppm") or not shutil.which("tesseract") or not shutil.which("git"), reason="needs Poppler, Tesseract and git")

JOBS = Path(__file__).resolve().parent.parent / "hermes" / "jobs"
sys.path.insert(0, str(JOBS))
_spec = importlib.util.spec_from_file_location("nightly_check_proof", JOBS / "nightly_check.py")
nightly = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(nightly)


def _path(case):
    return os.path.join(case.folder, case.names[0])


def _unrelated_line(case):
    c = sqlite3.connect(case.db)
    try:
        return c.execute("SELECT min(seq) FROM audit WHERE object_id IN (SELECT note_id FROM notes WHERE title = ?)", (case.note_like,)).fetchone()[0]
    finally:
        c.close()


# --------------------------------------------------------------------------------------------------- P1b: the blanked lines
def test_a_scrubbed_backup_with_one_extra_blanked_line_does_not_prove(case, monkeypatch):
    """The scrub's own checks are off and its blanking is made faulty in a way that is consistent with its own erase line, so the file's
    own chain proves and the counts agree: only the live record's own take-out line can say which lines were to be blanked."""
    real = erase._lines_to_blank
    seq = _unrelated_line(case)

    def faulty(con, ids, gone, own_files=frozenset()):
        out = real(con, ids, gone, own_files)
        out[seq] = (con.execute("SELECT * FROM audit WHERE seq = ?", (seq,)).fetchone(), {})
        return out
    monkeypatch.setattr(erase, "_lines_to_blank", faulty)
    monkeypatch.setattr(scrub, "_check_copy", lambda *a, **k: [])
    r = case.scrub(backups=case.names)
    monkeypatch.undo()
    assert case.names[0] in r["scrubbed"]
    proof = verify_backup(case.db, _path(case))
    assert proof["problems"] and any("blanked" in x and "live record" in x for x in proof["problems"]), proof


def test_a_scrubbed_backup_where_a_line_the_live_erase_blanked_is_not_blanked_does_not_prove(case, monkeypatch):
    real = erase._lines_to_blank

    def short(con, ids, gone, own_files=frozenset()):
        out = real(con, ids, gone, own_files)
        for k in sorted(out)[:1]:
            del out[k]
        return out
    monkeypatch.setattr(erase, "_lines_to_blank", short)
    monkeypatch.setattr(scrub, "_check_copy", lambda *a, **k: [])
    case.scrub(backups=case.names)
    monkeypatch.undo()
    proof = verify_backup(case.db, _path(case))
    assert proof["problems"] and any("blanked" in x for x in proof["problems"]), proof


def test_the_scrub_itself_refuses_a_copy_whose_blanked_lines_are_not_the_live_erases(case, monkeypatch):
    """The same extra blanked line, with the scrub's own checks on: refused before anything is replaced."""
    real = erase._lines_to_blank
    seq = _unrelated_line(case)

    def faulty(con, ids, gone, own_files=frozenset()):
        out = real(con, ids, gone, own_files)
        out[seq] = (con.execute("SELECT * FROM audit WHERE seq = ?", (seq,)).fetchone(), {})
        return out
    monkeypatch.setattr(erase, "_lines_to_blank", faulty)
    monkeypatch.setattr(scrub, "_gate_problems", lambda *a, **k: [])        # even the row gate off: the live-record rule stands by itself
    snap = snapshot(case.folder)
    r = case.scrub(backups=case.names)
    monkeypatch.undo()
    assert case.names[0] in r["not_scrubbed"] and "blanked" in r["not_scrubbed"][case.names[0]]
    assert snapshot(case.folder) == snap and not scrub_lines(case.db)


def test_a_correct_scrub_blanks_exactly_the_live_erase_lines_and_proves(case):
    case.scrub(backups=case.names)
    p = _path(case)
    live = sqlite3.connect(case.db)
    line = json.loads(scrub_lines(case.db)[0][1])
    kept = line["backups"][case.names[0]]["kept_through"]
    want = set()
    for seq in line["take_out_seqs"]:
        want |= {int(k) for k in json.loads(live.execute("SELECT detail_json FROM audit WHERE seq = ?", (seq,)).fetchone()[0])["blanked"] if int(k) <= kept}
    live.close()
    c = sqlite3.connect(":memory:")
    c.deserialize(raw(p))
    from arepo.db import placeholder_of
    got = {r[0] for r in c.execute("SELECT seq, detail_json FROM audit WHERE seq <= ?", (kept,)) if placeholder_of(r[1]) is not None}
    c.close()
    assert want and want <= got and verify_backup(case.db, p)["problems"] == []


# --------------------------------------------------------------------------------------------------- P1b: the json is not the proof
def test_a_missing_forged_or_stale_json_changes_nothing_when_the_file_is_the_one_the_live_line_names(case):
    case.scrub(backups=case.names)
    p = _path(case)
    good = open(p + ".scrubbed.json", "rb").read()
    j = json.loads(good)
    assert verify_backup(case.db, p)["problems"] == []
    os.remove(p + ".scrubbed.json")
    assert verify_backup(case.db, p)["problems"] == []                 # missing
    for edit in ({"new_sha256": "c" * 64}, {"kept_through": 1, "kept_hash": "d" * 64}, {"old_sha256": "e" * 64, "before": {"notes": 0}}, {"junk": 1}):
        json.dump({**j, **edit}, open(p + ".scrubbed.json", "w"))
        assert verify_backup(case.db, p)["problems"] == [], edit       # forged or stale
    open(p + ".scrubbed.json", "w").write("not json at all")
    assert verify_backup(case.db, p)["problems"] == []
    open(p + ".scrubbed.json", "wb").write(good)


def test_another_scrubbed_file_laid_over_this_name_is_not_this_files_scrub(tmp_path, planted, monkeypatch):
    """A file whose bytes aren't the ones the live `scrub` line names for this name doesn't prove, whatever json sits beside it."""
    from scrub_helpers import build, do_scrub
    w = build(planted)
    do_scrub(w)
    a, b = os.path.join(w.folder, w.b1), os.path.join(w.folder, w.b2)
    shutil.copy(b, a)
    open(a + ".sha256", "w").write(f"{sha(a)}  {w.b1}\n")
    shutil.copy(b + ".scrubbed.json", a + ".scrubbed.json")
    proof = verify_backup(w.db, a)
    assert proof["problems"], proof


# --------------------------------------------------------------------------------------------------- P1c
def test_a_backup_whose_own_log_does_not_prove_is_refused_untouched_even_though_it_matches_its_fingerprint_file(case):
    p = _path(case)
    tmp = p + ".open.db"
    open(tmp, "wb").write(raw(p))
    c = sqlite3.connect(tmp)
    force(c, "UPDATE audit SET hash = ? WHERE seq = (SELECT min(seq) + 1 FROM audit)", ("a" * 64,))      # breaks the chain in the middle
    c.close()
    open(p, "wb").write(gzip.compress(open(tmp, "rb").read()))
    os.remove(tmp)
    open(p + ".sha256", "w").write(f"{sha(p)}  {os.path.basename(p)}\n")            # the fingerprint file agrees with the bytes
    assert verify_backup(case.db, p)["problems"]
    snap = snapshot(case.folder)
    r = case.scrub(backups=case.names)
    assert case.names[0] in r["not_scrubbed"] and "prove" in r["not_scrubbed"][case.names[0]]
    assert snapshot(case.folder) == snap and not scrub_lines(case.db)


def test_the_old_fingerprint_the_scrub_records_is_of_the_bytes_it_read_not_of_the_fingerprint_file(case):
    p = _path(case)
    want = hashlib.sha256(open(p, "rb").read()).hexdigest()
    case.scrub(backups=case.names)
    e = json.loads(scrub_lines(case.db)[0][1])["backups"][case.names[0]]
    assert e["old_sha256"] == want and e["new_sha256"] == sha(p)


def test_a_backup_that_changes_after_it_was_read_is_refused_and_nothing_is_recorded(case, monkeypatch):
    """The fingerprint the scrub records is of the bytes it read; if the file is not those bytes any more when the log line is written,
    it stops there and nothing is recorded or replaced."""
    p = _path(case)
    side = open(p + ".sha256").read()

    def hook(name, **kw):
        if name == "unpacked":
            open(p, "ab").write(b"\0")
    monkeypatch.setattr(scrub, "_phase", hook)
    with pytest.raises(Exception, match="changed while it was being scrubbed"):
        case.scrub(backups=case.names)
    monkeypatch.undo()
    assert not scrub_lines(case.db) and open(p + ".sha256").read() == side


# --------------------------------------------------------------------------------------------------- B: a stray json
def _stray(case, name=None):
    name = name or case.names[0]
    p = os.path.join(case.folder, name)
    json.dump({"file": name, "old_sha256": "1" * 64, "new_sha256": "2" * 64, "kept_through": 3, "kept_hash": "3" * 64, "before": {}}, open(p + ".scrubbed.json", "w"))
    return p


def test_a_stray_json_beside_an_ordinary_backup_does_not_turn_its_proof_red_and_is_noted(case):
    p = _stray(case)
    proof = verify_backup(case.db, p)
    assert proof["problems"] == [], proof
    assert any("scrubbed.json" in x and "stray" in x for x in proof["notes"]), proof


def test_the_nightly_jobs_proof_of_an_ordinary_backup_stays_green_with_a_stray_json_beside_it(case):
    p = _stray(case)
    assert verify_backup(case.db, p)["problems"] == []
    assert cli.main(["verify-backup", "--db", case.db, p]) == 0


def test_the_preview_treats_a_backup_with_a_stray_json_as_an_ordinary_backup_and_the_scrub_clears_the_stray_json(case):
    p = _stray(case)
    pv = scrub.preview(case.w.con, case.ids, backups=case.names)
    assert {b["name"]: b for b in pv["backups"]}[case.names[0]]["state"] == "holds it"
    case.scrub(backups=case.names)
    j = json.load(open(p + ".scrubbed.json"))
    assert j["old_sha256"] != "1" * 64 and j["new_sha256"] == sha(p)             # the real one replaced it
    assert verify_backup(case.db, p)["problems"] == []


def test_the_next_scrub_run_clears_a_stray_json_beside_a_backup_it_does_not_touch(case):
    # A backup the full run has no reason to rewrite: one made after the erase that holds none of the word. (With two things erased
    # there are two after-erase backups, and the first still holds the second thing: the full run scrubs that one for real and
    # writes its real json. Taking whichever the folder listed first made this test fail now and then.)
    quiet = sorted(n for n in os.listdir(case.folder) if n.endswith(".db.gz") and n not in case.names and "after" in n
                   and count(os.path.join(case.folder, n), case.tok) == 0)
    assert quiet, "the made-up world has no after-erase backup that holds nothing"
    other = quiet[0]
    p = _stray(case, other)
    before = sha(p)
    case.scrub(backups=case.names)                                              # the stray json is beside a file this run didn't name
    assert os.path.exists(p + ".scrubbed.json")                                  # named runs leave other files alone ...
    case.scrub()                                                                 # ... a run over every backup clears it
    assert not os.path.exists(p + ".scrubbed.json") and sha(p) == before


# --------------------------------------------------------------------------------------------------- B: the record is busy
@pytest.fixture
def locked(case, monkeypatch):
    monkeypatch.setattr(dbm, "PROOF_WAIT", 0.05)
    c = sqlite3.connect(case.db, isolation_level=None)
    c.execute("BEGIN EXCLUSIVE")
    yield c
    c.execute("ROLLBACK")
    c.close()


def test_an_ordinary_backup_proved_while_the_record_is_busy_is_not_proved_this_time_and_nothing_crashes(case, locked):
    proof = verify_backup(case.db, _path(case))
    assert proof["busy"] is True
    assert proof["problems"] == ["not proved this time: the record is busy (another program is using it); try again in a moment"], proof


def test_a_scrubbed_backup_proved_while_the_record_is_busy_is_not_proved_this_time_and_not_called_ordinary(case):
    case.scrub(backups=case.names)
    dbm.PROOF_WAIT, was = 0.05, dbm.PROOF_WAIT
    c = sqlite3.connect(case.db, isolation_level=None)
    c.execute("BEGIN EXCLUSIVE")
    try:
        proof = verify_backup(case.db, _path(case))
    finally:
        c.execute("ROLLBACK")
        c.close()
        dbm.PROOF_WAIT = was
    assert proof["busy"] is True and proof["problems"] == ["not proved this time: the record is busy (another program is using it); try again in a moment"], proof
    assert verify_backup(case.db, _path(case))["problems"] == []              # and when it is free again, it proves


def test_the_command_line_proof_says_busy_plainly_and_does_not_crash(case, locked, capsys):
    assert cli.main(["verify-backup", "--db", case.db, _path(case)]) == 2
    out = capsys.readouterr().out
    assert "not proved this time: the record is busy" in out and "Traceback" not in out


def test_the_nightly_jobs_own_proof_path_says_not_proved_this_time_and_keeps_the_backup(case, monkeypatch, tmp_path):
    monkeypatch.setattr(dbm, "PROOF_WAIT", 0.05)
    real = dbm.verify_backup

    def while_busy(live, backup_path):
        c = sqlite3.connect(live, isolation_level=None)
        c.execute("BEGIN EXCLUSIVE")
        try:
            return real(live, backup_path)
        finally:
            c.execute("ROLLBACK")
            c.close()
    monkeypatch.setattr(dbm, "verify_backup", while_busy)
    state = tmp_path / "state" / "last_backup.json"
    out = nightly.backup(case.db, state)
    assert len(out) == 1 and "not proved this time" in out[0] and "record is busy" in out[0] and "doesn't prove out" not in out[0], out
    made = [n for n in os.listdir(case.folder) if n.endswith(".db.gz") and "-" in n.split("_")[-2] if os.path.exists(os.path.join(case.folder, n + ".sha256"))]
    assert json.loads(state.read_text())["file"]                               # the backup was made whole and is on record as the last one
    assert os.path.isfile(json.loads(state.read_text())["file"])
