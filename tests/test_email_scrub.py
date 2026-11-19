"""R119 part 7 (E-tests, DESIGN 7.4 and 15): the backup scrub takes an email's header words out of every older backup. Made-up data only.

A backup made before the erase holds the header line's words. After `scrub.scrub`, every backup file, its fingerprint file (.sha256) and its
side file (.scrubbed.json) holds each planted word zero times, each scrubbed backup passes the full check on its own and works as a restore,
and the live record check is clean. Nothing here changes scrub.py, erase.py or hidden.py.
"""
import json
import os
from types import SimpleNamespace

import pytest

from arepo import erase, scrub
from arepo.check import run_check
from arepo.db import canonical, placeholder_of, verify_audit, verify_backup
from erase_helpers import WHY, erase_now, hide
from scrub_helpers import SCRUB_WHY, count, do_scrub, everywhere, folder_of, make_backup, restore, snapshot
from test_email_takeout import MailWorld, blocking, mail_world, words_of  # noqa: F401


def _files(folder):
    return sorted(n for n in os.listdir(folder) if os.path.isfile(os.path.join(folder, n)))


def _held(folder, words):
    """{file name: {word: times}} for every file in the backups folder (hidden ones too) that holds any word."""
    out = {}
    for n in _files(folder):
        got = {x: count(os.path.join(folder, n), x) for x in words}
        got = {x: c for x, c in got.items() if c}
        if got:
            out[n] = got
    return out


def _erase_with_original(w, tag):
    d = w.docs[tag]
    hide(w.con, d)
    originals = [o["place"] for o in erase.preview(w.con, [d])["items"][0]["originals"]]
    assert originals == [w.eml[tag]]
    erase_now(w.con, [d], originals=originals, hidden_first=False)
    w.reopen()
    return d


def _scrub(w, d):
    return do_scrub(SimpleNamespace(con=w.con, x=d))


def _proves_alone(w, folder, name, tmp_path, d, lines):
    p = os.path.join(folder, name)
    assert verify_backup(w.db, p)["problems"] == [], name
    c = restore(p, tmp_path, name + ".restored.db")
    try:
        assert run_check(c, files=False)[1] == 0, name
        assert verify_audit(c)[1] is None, name
        for seq in lines:
            row = c.execute("SELECT detail_json, object_id, action FROM audit WHERE seq = ?", (seq,)).fetchone()
            if row is not None and row[2] == "email-headers":      # (in an older backup that seq is some other line, or none)
                assert placeholder_of(row[0]) is not None and row[1] == d, (name, seq)
    finally:
        c.close()


# (6) -------------------------------------------------------------------------------------------------- the scrub
def test_after_the_scrub_no_backup_file_holds_the_headers_words_and_each_stands_on_its_own(mail_world, tmp_path):
    w = mail_world()
    a = w.arrive("alpha")
    seq = w.line_of("alpha")                                          # the arrival's own line
    words = list(words_of("alpha").values())
    folder = folder_of(w.db)
    b1 = os.path.basename(make_backup(w.con, "nightly1"))            # made BEFORE the erase: holds every word
    for x in words:
        assert count(os.path.join(folder, b1), x), x
    _erase_with_original(w, "alpha")
    held_before = _held(folder, words)
    assert b1 in held_before and set(held_before[b1]) == set(words)  # the erase's own "before" backup holds them too, by design
    r = _scrub(w, a)
    assert b1 in r["scrubbed"]
    # every backup file, its fingerprint file and its side files: zero times each
    assert _held(folder, words) == {}
    assert os.path.isfile(os.path.join(folder, b1 + ".sha256")) and os.path.isfile(os.path.join(folder, b1 + ".scrubbed.json"))
    # the whole case folder (the record, its journals, the backups, the sidecars, the erased email's original): none
    assert [x for x in words if everywhere(w.root, x)] == []
    # each scrubbed backup proves on its own and works as a restore, with the header line blanked in it
    backups = [n for n in _files(folder) if n.endswith(".db.gz")]
    assert len(backups) >= 3
    for n in backups:
        _proves_alone(w, folder, n, tmp_path, a, [seq])
    # the live record is clean
    w.reopen()
    assert erase.problems(w.con) == [] and verify_audit(w.con)[1] is None and blocking(w.con) == 0
    # and the scrub's own log line carries counts and fingerprints, never words
    line = w.con.execute("SELECT detail_json FROM audit WHERE action = 'scrub'").fetchone()[0].lower()
    assert not [x for x in words if x in line]


def test_scrubbing_a_second_time_changes_nothing_and_holds_no_words(mail_world):
    w = mail_world()
    a = w.arrive("alpha")
    folder = folder_of(w.db)
    make_backup(w.con, "nightly1")
    _erase_with_original(w, "alpha")
    _scrub(w, a)
    snap = snapshot(folder)
    r = _scrub(w, a)
    assert r["scrubbed"] == [] and snapshot(folder) == snap
    assert _held(folder, list(words_of("alpha").values())) == {}


# (7) ----------------------------------------------------------------------------------- an older state of the record
def test_a_backup_made_before_the_header_line_existed_is_scrubbed_like_any_older_backup(mail_world, tmp_path):
    w = mail_world()
    a = w.arrive("alpha", no_line=True)                               # an email taken in before the feature: the reader fails, no line
    folder = folder_of(w.db)
    old = os.path.basename(make_backup(w.con, "nightly0"))           # the email is in, its header line is not yet
    seq = w.headers("alpha")
    new = os.path.basename(make_backup(w.con, "nightly1"))
    words = words_of("alpha")
    # the older backup holds the email's Message-ID (its arrive line) but none of what only the header line holds
    assert count(os.path.join(folder, old), words["mid"])
    assert [k for k in ("host", "frm", "ip", "ret", "auth") if count(os.path.join(folder, old), words[k])] == []
    assert w.con.execute("SELECT count(*) FROM audit WHERE action = 'email-headers'").fetchone()[0] == 1
    _erase_with_original(w, "alpha")
    r = _scrub(w, a)                                                  # no error
    assert {old, new} <= set(r["scrubbed"])
    assert _held(folder, list(words.values())) == {}
    for n in (old, new):
        _proves_alone(w, folder, n, tmp_path, a, [seq])
    c = restore(os.path.join(folder, old), tmp_path, "older.db")      # the older one still has no header line at all, and is clean
    try:
        assert c.execute("SELECT count(*) FROM audit WHERE action = 'email-headers'").fetchone()[0] == 0
        assert run_check(c, files=False)[1] == 0
    finally:
        c.close()
    w.reopen()
    assert erase.problems(w.con) == [] and blocking(w.con) == 0
