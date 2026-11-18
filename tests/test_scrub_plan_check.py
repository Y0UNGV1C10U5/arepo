"""Round 3, C: the scrub's plan, run on the backup as it was, is checked against what the live erase really retired.
Rule 1: every id the plan retires is in the `retired` list of the live take-out line(s) for these things.
Rule 2: every row the plan removes holds one of those ids in one of its id columns.
Made-up data only."""
import os
import shutil

import pytest

from arepo import erase, scrub
from conftest import force
from scrub_helpers import World, build, count, do_scrub, folder_of, scrub_lines, snapshot
from test_take_out_hidden import planted  # noqa: F401

pytestmark = pytest.mark.skipif(not shutil.which("pdftoppm") or not shutil.which("tesseract") or not shutil.which("git"), reason="needs Poppler, Tesseract and git")


@pytest.fixture
def w(planted):
    con = planted[0]
    from arepo import notes as wb
    other = wb.add_note(con, kind="lead", title="Zqlonely unrelated note", body="Nothing to do with the erased thing.", who="Hermes", links=["FR1"])
    force(con, "INSERT INTO labels(object_id, words, came_from, added_at, added_by) VALUES (?, 'HELD', 'made up', '2026-01-01T00:00:00+00:00', 'test')", (other,))
    con.commit()
    w = build(planted)
    w.other = other
    return w


def _links_of(con, other):
    return con.execute("SELECT note_id, target_id FROM note_links WHERE note_id = ?", (other,)).fetchall()


def _swap(monkeypatch, other, extra_deletes=(), retire_too=True, ids_too=True):
    real = erase._plan

    def swapped(con, present):
        plan = real(con, present)
        s = plan["specs"][0]
        s["deletes"] = list(s["deletes"]) + list(extra_deletes)
        if ids_too:
            s["ids"] = set(s["ids"]) | {other}
        if retire_too:
            s["retired"] = set(s["retired"]) | {other}
        return plan
    monkeypatch.setattr(erase, "_plan", swapped)


def _refused_and_untouched(w, monkeypatch, why_word):
    snap = snapshot(w.folder)
    r = do_scrub(w, backups=[w.b1])
    monkeypatch.undo()
    assert w.b1 in r["not_scrubbed"] and w.b1 not in r["scrubbed"], r
    assert why_word in r["not_scrubbed"][w.b1], r["not_scrubbed"][w.b1]
    assert snapshot(w.folder) == snap and not scrub_lines(w.db)
    assert [n for n in os.listdir(w.folder) if n.startswith(".") or n.endswith((".new", ".tmp"))] == []
    assert count(os.path.join(w.folder, w.b1), w.tok) > 0


def test_a_swapped_in_plan_that_also_deletes_an_unrelated_label_row_is_refused(w, monkeypatch):
    assert w.con.execute("SELECT count(*) FROM labels WHERE object_id = ?", (w.other,)).fetchone()[0] == 1
    _swap(monkeypatch, w.other, [("labels", "object_id = ?", (w.other,))], retire_too=False)
    _refused_and_untouched(w, monkeypatch, "live erase")


def test_a_swapped_in_plan_that_also_deletes_an_unrelated_link_row_is_refused(w, monkeypatch):
    assert _links_of(w.con, w.other), "the unrelated item has a link"
    _swap(monkeypatch, w.other, [("note_links", "note_id = ?", (w.other,))], retire_too=False)
    _refused_and_untouched(w, monkeypatch, "live erase")


def test_a_plan_that_retires_an_id_the_live_erase_did_not_retire_is_refused(w, monkeypatch):
    _swap(monkeypatch, "ZQ-not-retired-live")
    _refused_and_untouched(w, monkeypatch, "live erase")


def test_rule_two_alone_refuses_a_deleted_row_that_holds_none_of_the_approved_ids(w, tmp_path):
    """The ids are all approved; only the extra delete is foreign: the second rule must catch it by itself."""
    data = scrub._read_gz_or_plain(os.path.join(w.folder, w.b2))
    p = tmp_path / "ref.db"
    p.write_bytes(data)
    from arepo.db import connect
    ref = connect(str(p))
    try:
        plan = erase._plan(ref, [w.x])
        approved = scrub._approved(w.con, [w.x])
        plan["specs"][0]["deletes"].append(("note_links", "note_id = ?", (w.other,)))
        with pytest.raises(scrub._Left) as e:
            scrub._expected(ref, plan, [], [w.x], approved)
        assert "holds none" in str(e.value) or "live erase" in str(e.value)
        plan["specs"][0]["deletes"].pop()
        assert scrub._expected(ref, plan, [], [w.x], approved)["present"] == [w.x]       # the honest plan passes
    finally:
        ref.close()
