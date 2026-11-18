"""Round 3, P1: a busy moment must never hide a backup's real problems or mark it done. Made-up data only.
A proof is 'busy' only when the busy line is its ONLY problem. The nightly job writes no state file on a busy night (the next night makes
and proves a fresh backup), and never says 'the copy is whole' unless that was proved."""
import gzip
import importlib.util
import json
import os
import sqlite3
from pathlib import Path

import pytest

import arepo.db as dbm
from arepo.db import verify_backup

_spec = importlib.util.spec_from_file_location("nightly_check_busy3", os.path.join(os.path.dirname(__file__), "..", "hermes", "jobs", "nightly_check.py"))
nightly = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(nightly)

BUSY_LINE = dbm.BUSY_PROOF


def _hold(live):
    c = sqlite3.connect(live, isolation_level=None)
    c.execute("BEGIN EXCLUSIVE")
    return c


def _release(c):
    c.execute("ROLLBACK")
    c.close()


def _backup(live, tmp_path, name="lanes_2026-01-01_0100.db.gz"):
    folder = tmp_path / "Backups" / "arepo"
    folder.mkdir(parents=True, exist_ok=True)
    mem = sqlite3.connect(":memory:")
    src = sqlite3.connect(live)
    src.backup(mem)
    src.close()
    p = folder / name
    p.write_bytes(gzip.compress(mem.serialize(), mtime=0))
    (folder / (name + ".sha256")).write_text(f"{dbm.sha256_file(str(p))}  {name}\n")
    return p


@pytest.fixture
def live(lanes_db, monkeypatch, tmp_path):
    monkeypatch.setattr(dbm, "PROOF_WAIT", 0.05)
    return lanes_db


def test_a_backup_with_a_bent_fingerprint_file_proved_while_busy_still_reports_that_problem(live, tmp_path):
    p = _backup(live, tmp_path)
    Path(str(p) + ".sha256").write_text("0" * 64 + f"  {p.name}\n")
    c = _hold(live)
    try:
        proof = verify_backup(live, str(p))
    finally:
        _release(c)
    assert any("don't match the fingerprint" in x for x in proof["problems"]), proof
    assert not proof.get("busy"), proof                    # busy only when that is its ONLY problem


def test_a_good_backup_proved_while_busy_is_busy_with_that_one_problem(live, tmp_path):
    p = _backup(live, tmp_path)
    c = _hold(live)
    try:
        proof = verify_backup(live, str(p))
    finally:
        _release(c)
    assert proof["busy"] is True and proof["problems"] == [BUSY_LINE], proof


def _nightly_while_busy(live, monkeypatch, tmp_path, bend):
    real = dbm.verify_backup

    def while_busy(live_path, backup_path):
        if bend:
            Path(backup_path + ".sha256").write_text("0" * 64 + "  x\n")
        c = _hold(live_path)
        try:
            return real(live_path, backup_path)
        finally:
            _release(c)
    monkeypatch.setattr(dbm, "verify_backup", while_busy)
    state = tmp_path / "state" / "last_backup.json"
    return nightly.backup(live, state), state


def test_the_nightly_job_with_a_bent_backup_on_a_busy_night_says_it_doesnt_prove_and_leaves_the_state_file_alone(live, monkeypatch, tmp_path):
    out, state = _nightly_while_busy(live, monkeypatch, tmp_path, bend=True)
    assert len(out) == 1 and "doesn't prove out" in out[0] and "don't match the fingerprint" in out[0], out
    assert "is whole" not in out[0] and not state.exists()


def test_the_nightly_job_with_a_good_backup_on_a_busy_night_says_not_proved_this_time_and_leaves_the_state_file_alone(live, monkeypatch, tmp_path):
    out, state = _nightly_while_busy(live, monkeypatch, tmp_path, bend=False)
    assert len(out) == 1 and "not proved this time" in out[0] and "doesn't prove out" not in out[0], out
    assert "whole" not in out[0] and not state.exists()


def test_the_next_night_makes_and_proves_a_fresh_backup_after_a_busy_one(live, monkeypatch, tmp_path):
    import datetime as dt
    out, state = _nightly_while_busy(live, monkeypatch, tmp_path, bend=False)
    assert not state.exists()
    monkeypatch.undo()
    monkeypatch.setattr(dbm, "PROOF_WAIT", 0.05)
    later = dt.datetime.now(nightly.ZONE) + dt.timedelta(days=1)
    assert nightly.backup(live, state, now=later) == []
    assert state.exists() and verify_backup(live, json.loads(state.read_text())["file"])["problems"] == []
