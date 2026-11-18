"""Round 3, P2: the scrub packs the new copy only when the backup's name ends in .gz (a plain .db stays a plain .db), and reads each
`.new` file back the way verify_backup opens it (by its name) before the log line is written. Made-up data only."""
import gzip
import os
import shutil

import pytest

from arepo import scrub
from arepo.db import verify_backup
from scrub_helpers import build, count, do_scrub, raw, scrub_lines, snapshot
from test_take_out_hidden import planted  # noqa: F401

pytestmark = pytest.mark.skipif(not shutil.which("pdftoppm") or not shutil.which("tesseract") or not shutil.which("git"), reason="needs Poppler, Tesseract and git")


@pytest.fixture
def w(planted):
    return build(planted)


def _plain_copy(w, name="lanes_handmade_202601010000.db"):
    """A hand-made plain .db backup of what b1 holds, with its fingerprint file."""
    p = os.path.join(w.folder, name)
    with open(p, "wb") as f:
        f.write(raw(os.path.join(w.folder, w.b1)))
    with open(p + ".sha256", "w") as f:
        from arepo.db import sha256_file
        f.write(f"{sha256_file(p)}  {name}\n")
    return name, p


def test_a_hand_made_plain_db_backup_is_scrubbed_stays_a_plain_db_and_proves(w):
    name, p = _plain_copy(w)
    assert verify_backup(w.db, p)["problems"] == [] and count(p, w.tok) > 0
    r = do_scrub(w, backups=[name])
    assert name in r["scrubbed"], r
    assert open(p, "rb").read(2) != b"\x1f\x8b", "still a plain file"
    assert count(p, w.tok) == 0
    assert verify_backup(w.db, p)["problems"] == []
    import sqlite3
    c = sqlite3.connect(p)
    assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    c.close()


def test_a_packer_that_corrupts_the_new_file_is_caught_before_any_replace_and_the_backup_is_left_byte_for_byte(w, monkeypatch):
    real = scrub._pack

    def corrupting(fileobj, body):
        real(fileobj, body[:-1] + bytes([body[-1] ^ 0xFF]))      # a valid packed file, of the wrong bytes
    monkeypatch.setattr(scrub, "_pack", corrupting)
    snap = snapshot(w.folder)
    r = do_scrub(w, backups=[w.b1])
    monkeypatch.undo()
    assert w.b1 in r["not_scrubbed"] and w.b1 not in r["scrubbed"], r
    assert "read back" in r["not_scrubbed"][w.b1], r["not_scrubbed"][w.b1]
    assert snapshot(w.folder) == snap and not scrub_lines(w.db)
    assert [n for n in os.listdir(w.folder) if n.startswith(".") or n.endswith((".new", ".tmp"))] == []


def test_a_packer_that_writes_a_broken_file_is_caught_too(w, monkeypatch):
    real = scrub._pack

    def broken(fileobj, body):
        real(fileobj, body)
        fileobj.flush()
        fileobj.truncate(max(fileobj.tell() - 12, 1))               # cut off the end of the packed file
    monkeypatch.setattr(scrub, "_pack", broken)
    snap = snapshot(w.folder)
    r = do_scrub(w, backups=[w.b1])
    monkeypatch.undo()
    assert w.b1 in r["not_scrubbed"], r
    assert snapshot(w.folder) == snap and not scrub_lines(w.db)
