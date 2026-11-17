"""R101 erase for good, part 1: the workbench kinds (working notes, evidence wanted, fronts, rulings, decisions owed, drafts, open
items, suggestions nobody ticked). Design B4 and B7 items 7 to 14, 17 and 18. Made-up data only.

An erased thing leaves: one row in taken_out (its kind, when, who, why, and a fingerprint of everything that went), one line in the
log naming it, and its own old log lines kept with their time, who, what kind of change and number, but not a word of it."""
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time

import pytest

from arepo import drafts as dr
from arepo import fronts as fr
from arepo import intake as ik
from arepo import notes as wb
from arepo.check import run_check
from arepo.cli import main
from arepo.db import ArepoError, connect, verify_audit, verify_backup
from arepo.movein import move_in
from erase_helpers import OLD_WHY, WHY, blanked_lines, erase_now, hide, old_chain_breaks, places, tables_naming
from test_take_out_hidden import _cli_sweep, _sweep, planted  # noqa: F401  (the made-up case with one thing of every kind)

pytestmark = pytest.mark.skipif(not all(shutil.which(t) for t in ik.TOOLS), reason="needs Poppler and Tesseract")

WORKBENCH = ["working note", "evidence-wanted item", "front", "ruling", "decision owed", "draft", "open item", "suggestion"]


def _check_clean(db):
    con = connect(db)
    text, blocking, summ = run_check(con)
    assert blocking == 0, text
    return text, summ


# ------------------------------------------------------------------------------------------------ item 7: nothing of it is left
@pytest.mark.parametrize("kind", WORKBENCH)
def test_an_erased_thing_leaves_none_of_its_words_anywhere(planted, capsys, kind):
    con, db, ids, words = planted
    item, word = ids[kind], words[kind]
    folder = os.path.dirname(db)
    assert places(db, word) > 0                                              # it was there to begin with
    copies = [r[0] for r in con.execute("SELECT file_path FROM draft_files WHERE draft_id = ?", (item,))] if kind == "draft" else []
    for c in copies:
        assert os.path.isfile(os.path.join(folder, c))
    first_line = con.execute("SELECT max(seq) FROM audit").fetchone()[0]
    out = erase_now(con, item)
    con.close()
    con = connect(db)
    # not in the database file's bytes, ignoring case; not in any table, search row or log words
    assert places(db, word) == 0, f"{word} is still in the database file"
    assert tables_naming(con, item) == []
    assert con.execute("SELECT count(*) FROM search_index WHERE object_id = ?", (item,)).fetchone()[0] == 0
    assert con.execute("SELECT count(*) FROM audit WHERE lower(detail_json) LIKE ? OR lower(object_id) LIKE ?", (f"%{word}%",) * 2).fetchone()[0] == 0
    # the item's own files are gone, and so is the folder they sat in; Andy's original beside them is still there
    for c in copies:
        assert not os.path.exists(os.path.join(folder, c)) and not os.path.isdir(os.path.dirname(os.path.join(folder, c)))
    if kind == "draft":
        assert open(os.path.join(folder, "zqdraft motion.txt")).read() == "a made-up draft file"
    assert not [n for n in os.listdir(folder) if n.startswith(".taking-out")]
    # what it leaves: one erased row, the log line naming it, its own old lines blanked
    row = con.execute("SELECT * FROM taken_out WHERE item_id = ? AND change = 'erased'", (item,)).fetchone()
    assert row and row["by"] == "Andy" and row["why"] == WHY and row["kind"] == kind and len(row["words_sha256"]) == 64
    line = con.execute("SELECT * FROM audit WHERE action = 'take-out' AND json_extract(detail_json, '$.change') = 'erased'").fetchone()
    assert line and word not in line["detail_json"].lower()
    detail = json.loads(line["detail_json"])
    assert detail["why"] == WHY and detail["items"][0]["id"] == item and detail["blanked"]
    for r in blanked_lines(con):
        assert json.loads(r["detail_json"]) == {"taken out": line["seq"]}
        assert r["seq"] in {int(s) for s in detail["blanked"]}
    assert {int(s) for s in detail["blanked"]} == {r["seq"] for r in blanked_lines(con)} and len(detail["blanked"]) >= 1
    # no answer from any plug tool or command-line read says a word of it; opening it by number says it was erased
    ids2 = {k: v for k, v in ids.items()}
    after = _sweep(db, ids2.values(), words) + _cli_sweep(db, capsys, words.values(), ids2.values())
    leaked = sorted({label for label, text in after if word in text.lower()})
    assert not leaked, leaked
    opened = [t for label, t in after if label == f"open_by_number {item}"][0]
    assert "erased" in opened.lower()
    # the record check is clean and says what happened
    text, summ = _check_clean(db)
    assert "erased" in text.lower()
    assert summ["things_erased"] >= 1


def test_everything_workbench_goes_in_one_command_and_the_other_kinds_are_untouched(planted):
    con, db, ids, words = planted
    mine = [ids[k] for k in WORKBENCH]
    keep = {k: v for k, v in ids.items() if k not in WORKBENCH}
    erase_now(con, mine)
    con.close()
    for k in WORKBENCH:
        assert places(db, words[k]) == 0, k
    for k in ("fact", "clock", "letter", "contradiction", "settled statement", "document"):
        assert places(db, words[k]) > 0, k              # not asked for: still there
    _check_clean(db)


# ----------------------------------------------------------------------------------- what must be true before an erase
def test_an_erase_is_refused_unless_every_condition_holds(planted):
    from arepo import erase
    con, db, ids, words = planted
    n = ids["working note"]
    with pytest.raises(ArepoError, match="out of view"):                      # decision 2: only what is already out of view
        erase.erase(con, [n], who="Andy", why=WHY, preview_sha256="0" * 64)
    hide(con, n)
    fp = erase.preview(con, [n])["preview_sha256"]
    with pytest.raises(ArepoError, match="preview"):
        erase.erase(con, [n], who="Andy", why=WHY, preview_sha256="")
    with pytest.raises(ArepoError, match="out of date"):
        erase.erase(con, [n], who="Andy", why=WHY, preview_sha256="0" * 64)
    with pytest.raises(ArepoError, match="Only Andy"):
        erase.erase(con, [n], who="Hermes", why=WHY, preview_sha256=fp)
    with pytest.raises(ArepoError, match="Say why"):
        erase.erase(con, [n], who="Andy", why=" ", preview_sha256=fp)
    with pytest.raises(ArepoError, match="no such|nothing numbered"):
        erase.preview(con, ["N99999"])
    assert places(db, words["working note"]) > 0 and con.execute("SELECT count(*) FROM notes WHERE note_id = ?", (n,)).fetchone()[0] == 1
    # a stale preview: something written after it
    wb.add_note(con, kind="lead", title="Another", body="Written after the preview.", who="Hermes")
    with pytest.raises(ArepoError, match="out of date"):
        erase.erase(con, [n], who="Andy", why=WHY, preview_sha256=fp)
    erase.erase(con, [n], who="Andy", why=WHY, preview_sha256=erase.preview(con, [n])["preview_sha256"])
    assert con.execute("SELECT count(*) FROM notes WHERE note_id = ?", (n,)).fetchone()[0] == 0


def test_the_preview_changes_nothing_and_lists_rows_files_and_what_rests_on_it(planted):
    from arepo import erase
    con, db, ids, words = planted
    d = ids["draft"]
    hide(con, d)
    con.commit()
    before = open(db, "rb").read()
    p = erase.preview(con, [d])
    con.close()
    assert open(db, "rb").read() == before                                    # byte for byte
    item = p["items"][0]
    assert item["id"] == d and item["kind"] == "draft" and item["rows"]["draft_files"] == 1
    assert any(f["what"] == "Arepo's own copy" and f["there"] for f in item["files"])
    assert [o["place"] for o in item["originals"]] == ["zqdraft motion.txt"]
    assert "backups" in p and "log_last" in p and len(p["preview_sha256"]) == 64
    assert word_free(p, words["draft"])


def word_free(preview, word):
    return word not in json.dumps(preview).lower() or word == "zqdraft"      # a file's name carries its title: shown to Andy, never to the log


def test_the_why_may_not_repeat_the_things_own_words(planted):
    from arepo import erase
    con, db, ids, words = planted
    n = ids["working note"]
    hide(con, n)
    fp = erase.preview(con, [n])["preview_sha256"]
    with pytest.raises(ArepoError, match="repeats"):
        erase.erase(con, [n], who="Andy", why="Erase it: the zqnote tide table was altered. Gone", preview_sha256=fp)
    with pytest.raises(ArepoError, match="repeats"):
        erase.erase(con, [n], who="Andy", why="get rid of the Zqnote harbour ledger note", preview_sha256=fp)
    assert con.execute("SELECT count(*) FROM notes WHERE note_id = ?", (n,)).fetchone()[0] == 1


# ------------------------------------------------------------------------------------------- item 8: the chain, and each tamper
def _erased_note(planted):
    con, db, ids, words = planted
    erase_now(con, ids["working note"])
    con.close()
    return db, ids, words


def _tamper(db, sql, params=()):
    from conftest import force
    con = connect(db)
    force(con, sql, params)
    con.close()


def test_the_chain_proves_after_an_erase_and_each_tamper_is_caught(planted):
    db, ids, words = _erased_note(planted)
    con = connect(db)
    assert verify_audit(con)[1] is None
    first = blanked_lines(con)[0]["seq"]
    row = dict(con.execute("SELECT * FROM audit WHERE seq = ?", (first,)).fetchone())
    take = con.execute("SELECT seq FROM audit WHERE action = 'take-out' AND json_extract(detail_json, '$.change') = 'erased'").fetchone()[0]
    other = [r["seq"] for r in con.execute("SELECT seq FROM audit WHERE seq < ? AND detail_json NOT LIKE '{\"taken out\"%' ORDER BY seq DESC", (first,))][0]
    con.close()
    tampers = {
        "its time": ("UPDATE audit SET at = '2020-01-01T00:00:00+00:00' WHERE seq = ?", (first,)),
        "who": ("UPDATE audit SET actor = 'Somebody' WHERE seq = ?", (first,)),
        "what kind of change": ("UPDATE audit SET action = 'note-edit' WHERE seq = ?", (first,)),
        "its object": ("UPDATE audit SET object_id = 'N9999' WHERE seq = ?", (first,)),
        "its fingerprint": ("UPDATE audit SET hash = ? WHERE seq = ?", ("f" * 64, first)),
        "the placeholder (another take-out line)": ("UPDATE audit SET detail_json = ? WHERE seq = ?", (json.dumps({"taken out": other}, separators=(",", ":")), first)),
        "the placeholder (made longer)": ("UPDATE audit SET detail_json = ? WHERE seq = ?", ('{"taken out":%d,"x":1}' % take, first)),
        "a blanked line with no take-out line behind it": ("UPDATE audit SET detail_json = ? WHERE seq = ?", (json.dumps({"taken out": take}, separators=(",", ":")), other)),
        "a take-out line naming a line that isn't blanked": ("UPDATE audit SET detail_json = ? WHERE seq = ?", ('{"note":"restored"}', first)),
    }
    for name, (sql, params) in tampers.items():
        copy = db + ".copy"
        shutil.copy(db, copy)
        _tamper(copy, sql, params)
        c = connect(copy)
        _, bad = verify_audit(c)
        _, blocking, _ = run_check(c, files=False)
        c.close()
        assert bad is not None and blocking >= 1, f"not caught: {name}"
        os.remove(copy)


def test_a_row_deleted_outside_arepo_is_still_gone_not_excused(planted):
    db, ids, words = _erased_note(planted)
    con = connect(db)
    keep = con.execute("SELECT note_id FROM notes ORDER BY note_id LIMIT 1").fetchone()[0]
    con.close()
    from conftest import force
    con = connect(db)
    force(con, "DELETE FROM note_versions WHERE note_id = ?", (keep,))
    force(con, "DELETE FROM notes WHERE note_id = ?", (keep,))
    text, blocking, _ = run_check(con, files=False)
    assert blocking >= 1 and "gone" in text
    con.close()


# ------------------------------------------------------------------- item 9: the line Andy kept off Sonic is still there
def test_the_log_line_kept_off_sonic_before_the_erase_is_still_in_the_log_with_the_same_fingerprint(planted):
    con, db, ids, words = planted
    text, _, summ = run_check(con)
    kept = summ["log_fingerprint"]
    erase_now(con, [ids["working note"], ids["draft"]])
    row = con.execute("SELECT hash, at FROM audit WHERE seq = ?", (kept["entry"],)).fetchone()
    assert row["hash"] == kept["hash"] and row["at"] == kept["at"]
    # and every line before it keeps its fingerprint column as it was
    assert verify_audit(con)[1] is None


# --------------------------------------------------------------------------------------------------- item 10: verify-backup
def test_a_backup_made_before_proves_one_made_after_proves_and_old_code_reports_the_break(planted):
    from arepo.db import backup
    con, db, ids, words = planted
    con.commit()
    before = db + ".before.db"
    backup(db, before)
    erase_now(con, ids["working note"])
    after = db + ".after.db"
    backup(db, after)
    for b in (before, after):
        r = verify_backup(db, b)
        assert r["problems"] == [], (b, r)
        assert r["in_live_log"] is True
    # the one made before still holds the words (documented: backups are left); the one after holds none
    assert places(before, words["working note"]) > 0 and places(after, words["working note"]) == 0
    # code from before erasing existed reads the post-erase log as a broken chain (documented, B1)
    c = sqlite3.connect(after)
    c.row_factory = sqlite3.Row
    assert old_chain_breaks(c) is not None
    c.close()
    b = sqlite3.connect(before)
    b.row_factory = sqlite3.Row
    assert old_chain_breaks(b) is None                                        # the old one never changed: old code still proves it


# --------------------------------------------------------- item 11: a line that covers several things keeps the others' proofs
def test_a_log_line_that_covers_several_things_carries_the_proofs_of_the_others(planted):
    con, db, ids, words = planted
    n = ids["working note"]
    e = ids["evidence-wanted item"]
    other = wb.add_note(con, kind="lead", title="A second thought", body="Unrelated made-up words.", who="Hermes")
    # one log line that links a note to several things at once, one of them the thing to be erased
    wb.update_note(con, other, who="Hermes", why="linking", add_links=[n, "FR1", e])
    # and one take-off line that names several things
    f = fr.add_front(con, title="Second front", position="Nowhere.", who="Hermes")
    a = wb.add_note(con, kind="lead", title="Hung a", body="x a", who="Hermes", links=[f])
    b = wb.add_note(con, kind="lead", title="Hung b", body="x b", who="Hermes", links=[f])
    fr.take_off_front(con, f, [a, b], who="Andy", why="made up", ticked=True)
    con.commit()
    _check_clean(db)
    link_line = con.execute("SELECT seq FROM audit WHERE action = 'note-link' AND object_id = ?", (other,)).fetchone()[0]
    off_line = con.execute("SELECT seq FROM audit WHERE action = 'take-off'").fetchone()[0]
    erase_now(con, [n, a])
    seqs = {r["seq"]: json.loads(r["detail_json"]) for r in blanked_lines(con)}
    assert link_line in seqs and off_line in seqs                              # blanked whole
    take = con.execute("SELECT detail_json FROM audit WHERE action = 'take-out' AND json_extract(detail_json, '$.change') = 'erased'").fetchone()[0]
    carried = json.loads(take)["carried"]
    assert sorted(carried[str(link_line)]["targets"]) == sorted(["FR1", e])    # what the line held for the others
    assert "changes" in carried[str(off_line)] and len(carried[str(off_line)]["changes"]) == 1
    # the other things' links are still proved by the log, the check is clean
    assert {r[0] for r in con.execute("SELECT target_id FROM note_links WHERE note_id = ?", (other,))} == {"FR1", e}
    con.close()
    _check_clean(db)


# ------------------------------------------------------------------------ item 12: what rests on it
def test_something_in_the_record_resting_on_it_stops_the_erase_and_is_listed(planted):
    from arepo import erase
    con, db, ids, words = planted
    src = [r[0] for r in con.execute("SELECT from_note FROM statements WHERE statement_id = ?", (ids["settled statement"],))][0]
    hide(con, src)
    p = erase.preview(con, [src])
    rests = p["items"][0]["rests_on_it"]
    assert any(r["id"] == ids["settled statement"] and r["side"] == "record" for r in rests)
    with pytest.raises(ArepoError, match=ids["settled statement"]):
        erase.erase(con, [src], who="Andy", why=WHY, preview_sha256=p["preview_sha256"])
    assert con.execute("SELECT count(*) FROM notes WHERE note_id = ?", (src,)).fetchone()[0] == 1
    assert con.execute("SELECT count(*) FROM taken_out WHERE change = 'erased'").fetchone()[0] == 0


def test_workbench_links_are_removed_and_listed_in_the_log_line(planted):
    con, db, ids, words = planted
    n, e = ids["working note"], ids["evidence-wanted item"]
    other = wb.add_note(con, kind="lead", title="Points at one", body="Made up.", who="Hermes", links=[e])
    con.commit()
    erase_now(con, e)
    assert con.execute("SELECT count(*) FROM note_links WHERE target_id = ?", (e,)).fetchone()[0] == 0
    line = json.loads(con.execute("SELECT detail_json FROM audit WHERE action = 'take-out' AND json_extract(detail_json, '$.change') = 'erased'").fetchone()[0])
    assert [other, e] in line["links_removed"]
    con.close()
    _check_clean(db)


def test_erasing_a_front_gives_each_draft_on_it_a_version_with_no_front_first(planted):
    con, db, ids, words = planted
    front, draft = "FR1", ids["draft"]
    assert con.execute("SELECT front_id FROM drafts WHERE draft_id = ?", (draft,)).fetchone()[0] == front
    erase_now(con, front)
    assert con.execute("SELECT front_id, version FROM drafts WHERE draft_id = ?", (draft,)).fetchone()[0] is None
    con.close()
    _check_clean(db)


# ---------------------------------------------------------------------------------- Andy's originals: only when named
def test_andys_original_is_untouched_unless_the_command_names_it_and_only_listed_ones_can_be_named(planted):
    from arepo import erase
    con, db, ids, words = planted
    folder = os.path.dirname(db)
    d = ids["draft"]
    hide(con, d)
    fp = erase.preview(con, [d])["preview_sha256"]
    with pytest.raises(ArepoError, match="isn't one of its originals"):
        erase.erase(con, [d], who="Andy", why=WHY, preview_sha256=fp, and_originals=["Inbox/something else.txt"])
    assert os.path.isfile(os.path.join(folder, "zqdraft motion.txt"))
    out = erase.erase(con, [d], who="Andy", why=WHY, preview_sha256=fp, and_originals=["zqdraft motion.txt"])
    assert not os.path.exists(os.path.join(folder, "zqdraft motion.txt"))
    assert "zqdraft motion.txt" in json.dumps(out)
    # an original changed since it was copied is not deleted: it is somebody's newer work
    con.close()
    _check_clean(db)


def test_an_original_changed_since_is_refused(planted):
    from arepo import erase
    con, db, ids, words = planted
    folder = os.path.dirname(db)
    d = ids["draft"]
    hide(con, d)
    open(os.path.join(folder, "zqdraft motion.txt"), "w").write("changed after it was recorded")
    p = erase.preview(con, [d])
    with pytest.raises(ArepoError, match="changed since"):
        erase.erase(con, [d], who="Andy", why=WHY, preview_sha256=p["preview_sha256"], and_originals=["zqdraft motion.txt"])
    assert os.path.isfile(os.path.join(folder, "zqdraft motion.txt"))


# ------------------------------------------------------------------------------------------- item 13: numbers never come back
def test_an_erased_number_is_never_given_to_anything_else(planted):
    con, db, ids, words = planted
    top = wb.add_note(con, kind="lead", title="The highest note", body="Made up, and nothing rests on it.", who="Hermes")
    assert int(top[1:]) == max(int(r[0][1:]) for r in con.execute("SELECT note_id FROM notes"))
    dtop = ids["draft"]
    erase_now(con, [top, dtop])
    new = wb.add_note(con, kind="lead", title="After", body="A later note.", who="Hermes")
    assert int(new[1:]) > int(top[1:]) and new != top
    newd = dr.add_draft(con, title="After draft", who="Hermes")["draft_id"]
    assert newd != dtop and int(newd[2:]) > int(dtop[2:])
    oi = ids["open item"]
    erase_now(con, oi)
    from arepo import record
    assert record.raise_item(con, "A later open item.", who="Hermes") != oi


# ------------------------------------------------------------------------------- item 14: interrupted at every step
PHASES = ["held", "begun", "deleted", "log written", "before commit", "committed", "optimized", "vacuumed", "folder deleted", "backed up"]


@pytest.mark.parametrize("phase", PHASES)
def test_interrupted_at_each_step_either_nothing_changed_or_it_is_done_or_the_check_is_red_until_it_is_finished(planted, monkeypatch, phase):
    from arepo import erase
    con, db, ids, words = planted
    folder = os.path.dirname(db)
    d = ids["draft"]
    hide(con, d)
    con.commit()
    fp = erase.preview(con, [d])["preview_sha256"]
    copies = [os.path.join(folder, r[0]) for r in con.execute("SELECT file_path FROM draft_files WHERE draft_id = ?", (d,))]
    sha_before = {c: hashlib.sha256(open(c, "rb").read()).hexdigest() for c in copies}

    class Killed(BaseException):
        pass

    def stop(name):
        if name == phase:
            raise Killed(name)
    monkeypatch.setattr(erase, "_phase", stop)
    with pytest.raises(Killed):
        erase.erase(con, [d], who="Andy", why=WHY, preview_sha256=fp)
    try:
        con.close()
    except Exception:
        pass
    monkeypatch.setattr(erase, "_phase", lambda name: None)
    con = connect(db)
    erased = con.execute("SELECT count(*) FROM taken_out WHERE change = 'erased'").fetchone()[0]
    held = [n for n in os.listdir(folder) if n.startswith(".taking-out")]
    _, blocking, _ = run_check(con)
    if phase in ("held", "begun", "deleted", "log written", "before commit"):
        # nothing was done: the record is as it was; the files are in the hold folder (check red) until they are put back
        assert erased == 0 and con.execute("SELECT count(*) FROM drafts WHERE draft_id = ?", (d,)).fetchone()[0] == 1
        if phase == "held" or held:
            assert blocking >= 1
        res = erase.finish(con)
        assert "put back" in res["message"] or "nothing" in res["message"].lower()
        for c in copies:
            assert hashlib.sha256(open(c, "rb").read()).hexdigest() == sha_before[c]
        assert run_check(con)[1] == 0
    else:
        assert erased == 1
        if phase in ("committed", "optimized", "vacuumed"):
            assert held and blocking >= 1                                    # red: erase not finished
            erase.finish(con)
        for c in copies:
            assert not os.path.exists(c)
        assert not [n for n in os.listdir(folder) if n.startswith(".taking-out")]
        assert run_check(con)[1] == 0
        assert places(db, words["draft"]) == 0
    con.close()


def test_a_process_killed_at_points_through_an_erase_leaves_the_record_whole_or_finishable(planted, tmp_path):
    con, db, ids, words = planted
    d = ids["working note"]
    hide(con, d)
    con.commit()
    con.close()
    folder = os.path.dirname(db)
    shot = str(tmp_path / "whole.db")
    shutil.copy(db, shot)
    from arepo import erase
    c = connect(db)
    fp = erase.preview(c, [d])["preview_sha256"]
    c.close()
    script = f"""
import os, signal, sys
from arepo import db as adb, cli
K = int(sys.argv[1])
real, seen = adb.connect, [0]
def connect(*a, **k):
    con = real(*a, **k)
    def tick():
        seen[0] += 1
        if K and seen[0] >= K:
            os.kill(os.getpid(), signal.SIGKILL)
        return 0
    con.set_progress_handler(tick, 25)
    return con
cli.connect = connect
code = cli.main(["take-out", {d!r}, "--erase", "--who", "Andy", "--why", {WHY!r}, "--preview", {fp!r}, "--db", {db!r}])
open(sys.argv[2], "w").write(str(seen[0]))
sys.exit(code)
"""
    env = {**os.environ, "PYTHONPATH": os.getcwd(), "PYTHONDONTWRITEBYTECODE": "1"}
    work = str(tmp_path / "w")
    os.makedirs(work)
    shutil.copy(db, os.path.join(work, "count.db"))
    # count how many chances to be killed a whole erase has, on a copy
    copy_dir = tmp_path / "copy"
    shutil.copytree(folder, copy_dir)
    cdb = str(copy_dir / os.path.basename(db))
    s2 = script.replace(repr(db), repr(cdb))
    r = subprocess.run([sys.executable, "-c", s2, "0", str(tmp_path / "n")], capture_output=True, text=True, env=env, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    total = int(open(tmp_path / "n").read())
    assert total > 4
    for k in sorted({1, total // 5, total // 3, total // 2, (2 * total) // 3, (4 * total) // 5, total - 1}):
        if k < 1:
            continue
        trial = tmp_path / f"trial{k}"
        shutil.copytree(folder, trial)
        tdb = str(trial / os.path.basename(db))
        r = subprocess.run([sys.executable, "-c", script.replace(repr(db), repr(tdb)), str(k), str(tmp_path / f"k{k}")],
                           capture_output=True, text=True, env=env, timeout=300)
        con = connect(tdb)
        if os.path.exists(str(trial / ".taking-out-1")) or [n for n in os.listdir(trial) if n.startswith(".taking-out")]:
            assert run_check(con)[1] >= 1
        res = erase.finish(con)
        con.close()
        con = connect(tdb)
        text, blocking, _ = run_check(con)
        erased = con.execute("SELECT count(*) FROM taken_out WHERE change = 'erased'").fetchone()[0]
        assert blocking == 0, (k, text)
        if erased:
            assert places(tdb, words["working note"]) == 0, (k, total, sorted(os.listdir(trial)), res)
        else:
            assert con.execute("SELECT count(*) FROM notes WHERE note_id = ?", (d,)).fetchone()[0] == 1
        con.close()


# ------------------------------------------------------------------------------------- item 18: VACUUM with a reader open
def test_the_database_rewrite_waits_for_an_open_reader_and_finishes(planted):
    con, db, ids, words = planted
    n = ids["working note"]
    hide(con, n)
    con.commit()
    from arepo import erase
    fp = erase.preview(con, [n])["preview_sha256"]
    reader = sqlite3.connect(db, check_same_thread=False)
    reader.execute("BEGIN")
    reader.execute("SELECT count(*) FROM notes").fetchone()
    started = {}

    def release():
        time.sleep(1.5)
        reader.rollback()
        reader.close()
    t = threading.Thread(target=release)
    t.start()
    t0 = time.time()
    erase.erase(con, [n], who="Andy", why=WHY, preview_sha256=fp)
    t.join()
    assert time.time() - t0 >= 1.0
    assert places(db, words["working note"]) == 0
    _check_clean(db)


# ----------------------------------------------------------------------------------------------------- the command line
def test_the_command_line_erases_and_finish_take_out_finishes(planted, capsys):
    con, db, ids, words = planted
    n = ids["open item"]
    hide(con, n)
    con.commit()
    con.close()
    capsys.readouterr()
    assert main(["take-out-preview", n, "--db", db]) == 0
    fp = [l for l in capsys.readouterr().out.splitlines() if l.startswith("Preview fingerprint:")][0].split()[-1]
    assert main(["take-out", n, "--erase", "--who", "Hermes", "--why", WHY, "--preview", fp, "--db", db]) != 0
    con = connect(db)
    assert con.execute("SELECT count(*) FROM open_items WHERE item_id = ?", (n,)).fetchone()[0] == 1       # not the owner: refused
    con.close()
    capsys.readouterr()
    assert main(["take-out", n, "--erase", "--who", "Andy", "--why", WHY, "--preview", fp, "--db", db]) == 0
    out = capsys.readouterr().out
    assert "erased" in out.lower()
    con = connect(db)
    assert con.execute("SELECT count(*) FROM open_items WHERE item_id = ?", (n,)).fetchone()[0] == 0
    assert places(db, words["open item"]) == 0
    con.close()
    assert main(["finish-take-out", "--db", db]) == 0
    assert "nothing" in capsys.readouterr().out.lower()
