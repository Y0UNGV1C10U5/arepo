"""Scrub-backups: the command line, and the older record files beside the live one (named one by one, default off). Made-up data only."""
import os
import shutil
import sqlite3

import pytest

from arepo import cli
from arepo.db import ArepoError, SCHEMA_VERSION, connect, verify_backup
from conftest import make_old_db
from scrub_helpers import SCRUB_WHY, build, count, do_scrub, everywhere, raw, scrub_lines, sha, snapshot
from test_take_out_hidden import planted  # noqa: F401

pytestmark = pytest.mark.skipif(not shutil.which("pdftoppm") or not shutil.which("tesseract"), reason="needs Poppler and Tesseract")


@pytest.fixture
def w(planted):
    return build(planted)


def _older_copy(w, name="case_old_copy.db"):
    """An older record of THIS format kept beside the live one: the record as it was before the erase."""
    p = os.path.join(w.root, name)
    open(p, "wb").write(raw(os.path.join(w.folder, w.b1)))
    return p


def test_the_command_line_previews_then_scrubs(w, capsys):
    assert cli.main(["scrub-backups-preview", "--db", w.db, "--taken-out", w.x]) == 0
    out = capsys.readouterr().out
    fp = out.split("Preview fingerprint:")[1].split()[0]
    assert w.b1 in out and "HOLDS IT" in out and w.tok not in out.lower()
    assert cli.main(["scrub-backups", "--db", w.db, "--taken-out", w.x, "--who", "Andy", "--why", SCRUB_WHY, "--preview", fp]) == 0
    out = capsys.readouterr().out
    assert "Scrubbed" in out and w.tok not in out.lower()
    assert count(os.path.join(w.folder, w.b1), w.tok) == 0
    assert cli.main(["scrub-backups", "--db", w.db, "--taken-out", w.x, "--who", "Hermes", "--why", SCRUB_WHY, "--preview", fp]) == 2
    assert "Only Andy" in capsys.readouterr().err


def test_the_command_line_can_name_the_backups_one_by_one(w, capsys):
    cli.main(["scrub-backups-preview", "--db", w.db, "--taken-out", w.x, "--backup", w.b1])
    fp = capsys.readouterr().out.split("Preview fingerprint:")[1].split()[0]
    assert cli.main(["scrub-backups", "--db", w.db, "--taken-out", w.x, "--who", "Andy", "--why", SCRUB_WHY, "--preview", fp, "--backup", w.b1]) == 0
    capsys.readouterr()
    assert count(os.path.join(w.folder, w.b1), w.tok) == 0 and count(os.path.join(w.folder, w.b2), w.tok) > 0
    assert cli.main(["scrub-backups-preview", "--db", w.db, "--taken-out", w.x, "--backup", "nothing_like_it.db.gz"]) == 2


def test_an_older_record_is_not_touched_unless_it_is_named(w):
    old = _older_copy(w)
    before = sha(old)
    do_scrub(w)
    assert sha(old) == before and count(old, w.tok) > 0
    assert not os.path.exists(old + ".scrubbed.json")


def test_a_named_older_record_of_this_format_is_scrubbed_and_proves(w, tmp_path):
    old = _older_copy(w)
    r = do_scrub(w, records=[old])
    assert os.path.basename(old) in r["scrubbed"]
    assert count(old, w.tok) == 0
    assert verify_backup(w.db, old)["problems"] == []
    c = connect(old)                                   # and it opens as a record
    assert c.execute("SELECT count(*) FROM taken_out WHERE change = 'erased'").fetchone()[0] == 1
    c.close()
    assert everywhere(w.root, w.tok) == []
    assert not [n for n in os.listdir(w.root) if n.startswith(".") and "scrub" in n]


def test_an_older_record_at_an_earlier_format_is_refused_plainly_and_not_migrated(w):
    old = make_old_db(w.db, os.path.join(w.root, "case_v10.db"), "10")
    before = sha(old)
    snap = snapshot(w.folder)
    with pytest.raises(ArepoError) as e:
        do_scrub(w, records=[old])
    msg = str(e.value)
    assert "older record" in msg and "format 10" in msg and "Nothing was changed" in msg and "build session" in msg
    assert sha(old) == before                                    # not migrated, not opened for writing
    assert snapshot(w.folder) == snap and not scrub_lines(w.db)
    c = sqlite3.connect(old)
    assert c.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0] == "10"
    c.close()


def test_the_live_record_and_a_file_that_is_not_beside_it_cannot_be_named(w, tmp_path):
    from arepo import scrub
    with pytest.raises(ArepoError, match="live record itself"):
        scrub.preview(w.con, [w.x], records=[w.db])
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    shutil.copy(w.db, elsewhere / "copy.db")
    with pytest.raises(ArepoError, match="isn't beside the live record"):
        scrub.preview(w.con, [w.x], records=[str(elsewhere / "copy.db")])
    junk = os.path.join(w.root, "junk.db")
    open(junk, "wb").write(b"not a database " * 40)
    with pytest.raises(ArepoError, match="can't be opened as an Arepo record"):
        scrub.preview(w.con, [w.x], records=[junk])
