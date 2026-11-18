"""The scrub's gate before anything is replaced (reviewer P1a): row by row, not only by counts. With the old copy and the new copy both
open, the new copy must equal the old one MINUS exactly what erase's own plan accounts for. Made-up data only.

What may differ, and only that: the rows the plan removes; the log lines the erase blanks (same seq and hash, words gone); the scrub's
own new lines (the take-out-of-view lines it needed, the erase line); for an earlier format exactly what migrate adds (found by
running: its own `migrate` line, and the fingerprint line plus the fingerprints themselves when the copy had none); the search index's
rows of the things that went. Nothing else."""
import json
import os
import shutil
import sqlite3

import pytest

from arepo import erase, scrub
from arepo.db import verify_backup
from conftest import force
from scrub_helpers import build, count, do_scrub, everywhere, scrub_lines, snapshot
from scrub_old_helpers import do_scrub_old, old_world
from test_take_out_hidden import planted  # noqa: F401  (used through getfixturevalue)

pytestmark = pytest.mark.skipif(not shutil.which("pdftoppm") or not shutil.which("tesseract") or not shutil.which("git"), reason="needs Poppler, Tesseract and git")


class Case:
    """One made-up world and how to scrub it: the backup file, the ids, the rare word, and one UNRELATED note to fiddle with."""

    def __init__(self, w, ids, names, note_like, scrub_fn):
        self.w, self.ids, self.names, self.note_like, self.scrub = w, ids, names, note_like, scrub_fn
        self.folder, self.db, self.tok = w.folder, w.db, w.tok


@pytest.fixture(params=["current", "9", "10"])
def case(request, tmp_path):
    if request.param == "current":
        w = build(request.getfixturevalue("planted"))
        return Case(w, [w.x], [w.b1], "A memory of the pier", lambda **kw: do_scrub(w, [w.x], **kw))
    w = old_world(tmp_path, request.param)
    return Case(w, [w.x, w.s], [w.b_plain], "Zqbase unrelated note", lambda **kw: do_scrub_old(w, [w.x, w.s], **kw))


@pytest.fixture(params=["with the other checks", "the row gate alone"])
def alone(request, monkeypatch):
    """The count check and the record check switched off, so only the row-by-row gate can refuse the faulty copy."""
    if request.param == "the row gate alone":
        monkeypatch.setattr(scrub, "_clean_problems", lambda work: [])
        monkeypatch.setattr(scrub, "row_problems", lambda *a, **k: [])
    return request.param


def _fiddle(case, sql, args=()):
    def hook(name, **kw):
        if name == "vacuumed":
            c = sqlite3.connect(kw["work"])
            force(c, sql, args)
            c.close()
    return hook


def _untouched_and_named(case, r):
    name = case.names[0]
    assert name in r["not_scrubbed"] and name not in r["scrubbed"], r
    assert "add up" in r["not_scrubbed"][name]
    assert count(os.path.join(case.folder, name), case.tok) > 0 and name in r["still_holding"]
    assert [n for n in os.listdir(case.folder) if n.startswith(".") or n.endswith((".new", ".tmp"))] == []


def test_a_faulty_scrub_that_blanks_one_extra_unrelated_log_line_is_refused_and_left_byte_for_byte(case, monkeypatch, alone):
    real = erase._lines_to_blank
    unrelated = sqlite3.connect(case.db).execute("SELECT seq FROM audit WHERE action = 'note' OR object_id IN "
                                                 "(SELECT note_id FROM notes WHERE title = ?) ORDER BY seq", (case.note_like,)).fetchone()[0]

    def faulty(con, ids, gone, own_files=frozenset()):         # consistent with its own erase line: the sneaky kind
        out = real(con, ids, gone, own_files)
        out[unrelated] = (con.execute("SELECT * FROM audit WHERE seq = ?", (unrelated,)).fetchone(), {})
        return out
    monkeypatch.setattr(erase, "_lines_to_blank", faulty)
    snap = snapshot(case.folder)
    r = case.scrub(backups=case.names)
    monkeypatch.undo()
    _untouched_and_named(case, r)
    assert snapshot(case.folder) == snap and not scrub_lines(case.db)
    assert "log line" in r["not_scrubbed"][case.names[0]]


def test_a_faulty_scrub_that_alters_one_field_of_an_unrelated_row_is_refused(case, monkeypatch, alone):
    monkeypatch.setattr(scrub, "_phase", _fiddle(case, "UPDATE notes SET status = 'parked' WHERE title = ?", (case.note_like,)))
    snap = snapshot(case.folder)
    r = case.scrub(backups=case.names)
    monkeypatch.undo()
    _untouched_and_named(case, r)
    assert snapshot(case.folder) == snap and not scrub_lines(case.db)
    assert "notes" in r["not_scrubbed"][case.names[0]]


def test_a_faulty_scrub_that_swaps_an_unrelated_row_for_a_made_up_one_is_refused_though_the_count_is_the_same(case, monkeypatch, alone):
    monkeypatch.setattr(scrub, "_phase", _fiddle(case, "UPDATE notes SET note_id = 'N9999', title = 'Zqmadeup swapped in' WHERE title = ?", (case.note_like,)))
    snap = snapshot(case.folder)
    r = case.scrub(backups=case.names)
    monkeypatch.undo()
    _untouched_and_named(case, r)
    assert snapshot(case.folder) == snap and not scrub_lines(case.db)


def test_a_faulty_scrub_that_swaps_a_search_row_is_refused_too(case, monkeypatch, alone):
    def hook(name, **kw):
        if name == "vacuumed":
            c = sqlite3.connect(kw["work"])
            row = c.execute("SELECT object_id FROM search_index WHERE title = ? LIMIT 1", (case.note_like,)).fetchone()
            assert row, "the unrelated note is searchable"
            c.execute("DELETE FROM search_index WHERE title = ?", (case.note_like,))
            c.execute("INSERT INTO search_index(kind, object_id, title, text) VALUES ('note', ?, 'Zqmadeup', 'A made-up swapped row.')", (row[0],))
            c.commit()
            c.close()
    monkeypatch.setattr(scrub, "_phase", hook)
    snap = snapshot(case.folder)
    r = case.scrub(backups=case.names)
    monkeypatch.undo()
    _untouched_and_named(case, r)
    assert snapshot(case.folder) == snap


def test_a_faulty_scrub_that_adds_a_made_up_row_is_refused(case, monkeypatch, alone):
    monkeypatch.setattr(scrub, "_phase", _fiddle(case, "INSERT INTO open_items(item_id, text, status, raised_at, raised_by) VALUES ('OI9999', 'made up', 'open', '2026-01-01', 'x')"))
    snap = snapshot(case.folder)
    r = case.scrub(backups=case.names)
    monkeypatch.undo()
    assert r["scrubbed"] == [] and snapshot(case.folder) == snap, r


def test_a_correct_scrub_passes_the_gate_and_the_search_rows_of_the_erased_things_alone_go(case):
    r = case.scrub(backups=case.names)
    assert case.names[0] in r["scrubbed"], r
    c = sqlite3.connect(":memory:")
    c.deserialize(__import__("scrub_helpers").raw(os.path.join(case.folder, case.names[0])))
    assert c.execute("SELECT count(*) FROM search_index WHERE title = ?", (case.note_like,)).fetchone()[0] >= 1       # the unrelated one stays
    c.close()
    assert verify_backup(case.db, os.path.join(case.folder, case.names[0]))["problems"] == []


# ------------------------------------------------------------------------------ what a migrate adds, exactly
@pytest.mark.parametrize("version", ["9", "10"])
def test_when_the_migrate_has_to_fingerprint_old_sections_that_is_allowed_and_nothing_looser(tmp_path, version):
    w = old_world(tmp_path, version, legacy=True)
    c = sqlite3.connect(":memory:")
    c.deserialize(__import__("scrub_helpers").raw(os.path.join(w.folder, w.b_plain)))
    assert c.execute("SELECT count(*) FROM prints").fetchone()[0] == 0 and c.execute("SELECT count(*) FROM legacy_sections").fetchone()[0] == 1
    c.close()
    r = do_scrub_old(w, [w.x, w.s], backups=[w.b_plain])
    assert w.b_plain in r["scrubbed"], r
    e = json.loads(scrub_lines(w.db)[0][1])["backups"][w.b_plain]
    assert e["migrated"]["added"] == {"prints": 1} and e["migrated"]["lines"] == 2
    assert verify_backup(w.db, os.path.join(w.folder, w.b_plain))["problems"] == []
    assert count(os.path.join(w.folder, w.b_plain), w.tok) == 0


@pytest.mark.parametrize("fault", ["extra row", "changed row", "dropped row", "lost note"])
def test_a_migrate_that_adds_or_changes_anything_beyond_what_it_is_known_to_add_is_refused(tmp_path, monkeypatch, fault):
    import arepo.db as dbm
    w = old_world(tmp_path, "9")
    real = dbm.migrate

    def odd(path, who="arepo"):
        msg = real(path, who)
        c = sqlite3.connect(path)
        force(c, {"extra row": "INSERT INTO open_items(item_id, text, status, raised_at, raised_by) VALUES ('OI9999', 'made up', 'open', '2026-01-01', 'x')",
                  "changed row": "UPDATE notes SET status = 'parked' WHERE title LIKE 'Zqbase%'",
                  "dropped row": "DELETE FROM note_links",
                  "lost note": "DELETE FROM note_versions WHERE note_id IN (SELECT note_id FROM notes WHERE title LIKE 'Zqbase%')"}[fault])
        c.close()
        return msg
    monkeypatch.setattr(dbm, "migrate", odd)
    snap = snapshot(w.folder)
    target = w.b_rests if fault == "dropped row" else w.b_plain      # (b_plain has no links to drop; b_rests does)
    r = do_scrub_old(w, [w.x, w.s], backups=[target])
    monkeypatch.undo()
    assert target in r["not_scrubbed"] and r["scrubbed"] == [], r
    assert snapshot(w.folder) == snap and not scrub_lines(w.db)
