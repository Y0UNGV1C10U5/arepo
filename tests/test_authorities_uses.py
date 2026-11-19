"""Part PC of the four tables: where an authority is used. Made-up data only.

A use (authority, the draft/front/note it's used in, and where in it) is kept as made, ended once, logged both ways; its words
(where_text) leave the log when the authority or the draft is erased for good (Claude's Condition 2). A draft that relies on an
authority nobody has checked gets a WARNING in `arepo check` and on the draft's page, never a refusal (owner decision 4)."""
import json
import sqlite3

import pytest

from arepo import erase, lanes
from arepo.check import run_check
from arepo.db import ArepoError, audit, verify_audit
from arepo.tables import authorities as au
from authorities_helpers import CITE, CITE2, SAYS, checked, con, db_of, mk, mkdraft, row  # noqa: F401
from conftest import force
from erase_helpers import erase_now, places

WHERE = "Zqwhere motion, argument II.B"


def uses(con, aid=None):
    sql = "SELECT * FROM authority_uses" + (" WHERE authority_id = ?" if aid else "")
    return con.execute(sql, (aid,) if aid else ()).fetchall()


# ------------------------------------------------------------------------------------------------------- making a use
def test_a_use_is_written_and_logged_with_its_words_and_fingerprint(con):
    aid, did = mk(con), mkdraft(con)
    r = au.use_authority(con, aid, did, WHERE, who="Hermes")
    (u,) = uses(con)
    assert (u["authority_id"], u["used_in"], u["where_text"], u["added_by"], u["ended_at"]) == (aid, did, WHERE, "Hermes", None)
    line = con.execute("SELECT * FROM audit WHERE action = 'authority-use'").fetchone()
    d = json.loads(line["detail_json"])
    assert line["object_id"] == aid and d["used_in"] == did and d["where_text"] == WHERE and d["sha256"] == au.use_sha(u)
    assert "not checked" in r["message"] and run_check(con, files=False)[1] == 0


@pytest.mark.parametrize("where_to", ["draft", "front", "note"])
def test_a_use_may_be_in_a_draft_a_front_or_a_note(con, where_to):
    aid = mk(con)
    target = {"draft": lambda: mkdraft(con), "front": lambda: "FR1", "note": lambda: "N1"}[where_to]()
    au.use_authority(con, aid, target, WHERE, who="Hermes")
    assert uses(con)[0]["used_in"] == target


@pytest.mark.parametrize("used_in, word", [("K1", "draft, front or note"), ("DOC0001", "draft, front or note"), ("DR99", "DR99"),
                                           ("AU1", "draft, front or note"), ("", "used_in|where")])
def test_a_use_in_something_that_is_not_a_draft_front_or_note_is_refused(con, used_in, word):
    aid = mk(con)
    with pytest.raises(ArepoError, match=word):
        au.use_authority(con, aid, used_in, WHERE, who="Hermes")
    assert uses(con) == []


def test_a_use_needs_its_words_and_a_real_authority_and_a_real_file(con):
    aid, did = mk(con), mkdraft(con)
    with pytest.raises(ArepoError, match="where"):
        au.use_authority(con, aid, did, "  ", who="Hermes")
    with pytest.raises(ArepoError, match="AU99"):
        au.use_authority(con, "AU99", did, WHERE, who="Hermes")
    with pytest.raises(ArepoError, match="file 3"):
        au.use_authority(con, aid, did, WHERE, who="Hermes", file_no=3)
    assert uses(con) == []


def test_a_use_in_a_drafts_recorded_file_names_the_file(con, tmp_path):
    from arepo.drafts import add_draft
    f = tmp_path / "Zqmotion.txt"
    f.write_text("a made-up motion")
    did = add_draft(con, title="Zqdraft with file", who="Hermes", kind="motion", file_path=str(f), allow_outside=True)["draft_id"]
    aid = mk(con)
    au.use_authority(con, aid, did, WHERE, who="Hermes", file_no=1)
    assert uses(con)[0]["file_no"] == 1 and run_check(con, files=False)[1] == 0


def test_the_same_use_twice_is_refused_and_a_dropped_authority_cannot_be_used(con):
    aid, did = mk(con), mkdraft(con)
    au.use_authority(con, aid, did, WHERE, who="Hermes")
    with pytest.raises(ArepoError, match="already"):
        au.use_authority(con, aid, did, WHERE, who="Hermes")
    other = mk(con, CITE2)
    au.update_authority(con, other, who="Andy", why="dropped", status="dropped", ticked=True)
    with pytest.raises(ArepoError, match="dropped"):
        au.use_authority(con, other, did, WHERE, who="Hermes")
    assert len(uses(con)) == 1


def test_something_taken_out_of_view_cannot_be_used_or_used_in(con):
    from erase_helpers import hide
    aid, did = mk(con), mkdraft(con)
    hide(con, [did])
    with pytest.raises(ArepoError, match="taken out"):
        au.use_authority(con, aid, did, WHERE, who="Hermes")


# ----------------------------------------------------------------------------------------------------- ending a use
def test_ending_a_use_takes_something_out_of_play_so_it_needs_his_yes_and_keeps_the_row(con):
    aid, did = mk(con), mkdraft(con)
    au.use_authority(con, aid, did, WHERE, who="Hermes")
    with pytest.raises(ArepoError) as e:
        au.unuse_authority(con, aid, did, WHERE, who="Hermes", why="cut it")
    assert f"arepo authority-unuse {aid} {did}" in str(e.value) and "--where" in str(e.value) and "his yes" in str(e.value).lower()
    assert uses(con)[0]["ended_at"] is None
    au.unuse_authority(con, aid, did, WHERE, who="Andy", why="cut from the motion", ticked=True)
    (u,) = uses(con)
    assert (u["ended_by"], u["ended_why"]) == ("Andy", "cut from the motion") and u["ended_at"]
    line = con.execute("SELECT detail_json FROM audit WHERE action = 'authority-unuse'").fetchone()
    assert json.loads(line[0])["sha256"] == au.end_sha(u) and run_check(con, files=False)[1] == 0


def test_a_use_is_ended_once_and_the_same_words_cannot_be_used_again(con):
    aid, did = mk(con), mkdraft(con)
    au.use_authority(con, aid, did, WHERE, who="Hermes")
    au.unuse_authority(con, aid, did, WHERE, who="Andy", why="cut", ticked=True)
    with pytest.raises(ArepoError, match="already ended"):
        au.unuse_authority(con, aid, did, WHERE, who="Andy", why="cut again", ticked=True)
    with pytest.raises(ArepoError, match="ended|different"):
        au.use_authority(con, aid, did, WHERE, who="Hermes")
    au.use_authority(con, aid, did, WHERE + " (restored)", who="Hermes")
    assert len(uses(con)) == 2
    with pytest.raises(ArepoError, match="no live use|isn't used"):
        au.unuse_authority(con, aid, did, "Zqnowhere", who="Andy", why="x", ticked=True)
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("DELETE FROM authority_uses")
    con.rollback()


def test_an_ended_use_no_longer_counts_as_relied_on(con):
    aid, did = mk(con), mkdraft(con, "filed")
    au.use_authority(con, aid, did, WHERE, who="Hermes")
    assert any("NOT CHECKED" in k for k in au.counts(con))
    au.unuse_authority(con, aid, did, WHERE, who="Andy", why="cut", ticked=True)
    assert au.counts(con) == {}


# ------------------------------------------------------------------------------------ kept as made: both ways with the log
def _blocking(con):
    text, blocking, _ = run_check(con, files=False)
    return text, blocking


def test_a_use_row_with_no_log_line_is_caught(con):
    aid, did = mk(con), mkdraft(con)
    con.execute("INSERT INTO authority_uses(authority_id, used_in, where_text, added_at, added_by) VALUES (?,?,?,?,?)",
                (aid, did, WHERE, "2026-11-19T10:00:00+10:00", "Hermes"))
    con.commit()
    text, blocking = _blocking(con)
    assert blocking >= 1 and aid in text and "log" in text


def test_a_log_line_with_no_use_row_is_caught(con):
    aid, did = mk(con), mkdraft(con)
    audit(con, "Hermes", "authority-use", aid, {"used_in": did, "file_no": None, "where_text": WHERE, "sha256": "0" * 64})
    con.commit()
    text, blocking = _blocking(con)
    assert blocking >= 1 and aid in text


def test_a_use_row_changed_behind_arepos_back_is_caught(con):
    aid, did = mk(con), mkdraft(con)
    au.use_authority(con, aid, did, WHERE, who="Hermes")
    force(con, "UPDATE authority_uses SET added_by = 'Andy'")
    assert _blocking(con)[1] >= 1


def test_an_ended_use_with_no_unuse_line_and_an_unuse_line_with_no_ended_use_are_both_caught(con):
    aid, did = mk(con), mkdraft(con)
    au.use_authority(con, aid, did, WHERE, who="Hermes")
    con.execute("UPDATE authority_uses SET ended_at = 't', ended_by = 'Andy', ended_why = 'quietly'")
    con.commit()
    assert _blocking(con)[1] >= 1
    force(con, "UPDATE authority_uses SET ended_at = NULL, ended_by = NULL, ended_why = NULL")
    assert _blocking(con)[1] == 0
    audit(con, "Andy", "authority-unuse", aid, {"used_in": did, "where_text": WHERE, "why": "x", "sha256": "1" * 64})
    con.commit()
    assert _blocking(con)[1] >= 1


def test_a_use_in_something_that_is_gone_is_caught(con):
    aid = mk(con)
    force(con, "INSERT INTO authority_uses(authority_id, used_in, where_text, added_at, added_by) VALUES (?, 'DR77', 'x', 't', 'Hermes')", (aid,))
    audit(con, "Hermes", "authority-use", aid, {"used_in": "DR77", "file_no": None, "where_text": "x",
                                                "sha256": au.use_sha(uses(con)[0])})
    con.commit()
    assert _blocking(con)[1] >= 1


# --------------------------------------------------------------------------------- the warning, never a refusal
def test_a_filed_draft_relying_on_an_unchecked_authority_is_warned_about_in_the_check_and_on_the_page_never_refused(con):
    aid, did = mk(con), mkdraft(con)
    au.use_authority(con, aid, did, WHERE, who="Hermes")
    from arepo.drafts import open_draft, update_draft
    update_draft(con, did, who="Andy", why="Andy filed it on 2026-11-19", status="filed", ticked=True)      # not refused
    text, blocking = _blocking(con)
    assert blocking == 0
    line = next(l for l in text.splitlines() if "NOT CHECKED" in l)
    assert "authorities" in line and "filed or served" in line and line.strip().startswith("•")
    page = open_draft(con, did)
    (w,) = page["warnings"]
    assert aid in w and "not checked" in w and "filed" in w.lower() and WHERE in json.dumps(page["authorities"])
    au.check_authority(con, aid, says=SAYS, how_checked="read it outside, no copy kept", who="Hermes")
    assert "NOT CHECKED" not in _blocking(con)[0] and "warnings" not in open_draft(con, did)


def test_a_draft_still_being_written_gets_the_warning_on_its_page_and_its_own_gentler_count(con):
    aid, did = mk(con), mkdraft(con)
    au.use_authority(con, aid, did, WHERE, who="Hermes")
    keys = list(au.counts(con))
    assert len(keys) == 1 and "draft in progress" in keys[0] and "filed" not in keys[0]
    from arepo.drafts import open_draft
    assert open_draft(con, did)["warnings"]


@pytest.mark.parametrize("status", ["not checked", "needs re-check", "dropped"])
def test_every_not_checked_state_warns_when_relied_on_in_a_served_draft(con, status):
    aid = checked(con)
    did = mkdraft(con, "served")
    au.use_authority(con, aid, did, WHERE, who="Hermes")
    assert au.counts(con) == {}
    if status == "needs re-check":
        au.update_authority(con, aid, who="Rowan", why="x", says="changed")
    elif status == "dropped":
        au.update_authority(con, aid, who="Andy", why="x", status="dropped", ticked=True)
    else:
        force(con, "DELETE FROM authority_uses")
        other = mk(con, CITE2)
        au.use_authority(con, other, did, WHERE, who="Hermes")
    (k,) = [k for k in au.counts(con) if "filed or served" in k]
    assert au.counts(con)[k] == 1


def test_a_checked_authority_whose_good_law_is_in_doubt_is_reported_while_it_is_used(con):
    aid = checked(con, good_law="questioned")
    assert au.counts(con) == {}
    did = mkdraft(con, "filed")
    au.use_authority(con, aid, did, WHERE, who="Hermes")
    assert any("good law" in k for k in au.counts(con))
    assert _blocking(con)[1] == 0


def test_an_unchecked_authority_used_only_in_something_taken_out_of_view_is_not_warned_about(con):
    from erase_helpers import hide
    aid, did = mk(con), mkdraft(con, "filed")
    au.use_authority(con, aid, did, WHERE, who="Hermes")
    hide(con, [did])
    assert au.counts(con) == {}


# ------------------------------------------------------------------ erasing: Claude's Condition 2 (the words go from the log)
def _word_everywhere(con, word):
    return [r["seq"] for r in con.execute("SELECT seq, detail_json FROM audit") if word.lower() in r["detail_json"].lower()]


def _used(con):
    aid, other, did = mk(con), mk(con, CITE2), mkdraft(con, title="Zqdraft erased")
    keep = mkdraft(con, title="Zqdraft kept")
    au.use_authority(con, aid, did, WHERE, who="Hermes")
    au.use_authority(con, aid, keep, "Zqkeep words in the kept draft", who="Hermes")
    au.use_authority(con, other, did, "Zqother words", who="Hermes")
    au.use_authority(con, aid, "FR1", "Zqended words", who="Hermes")
    au.unuse_authority(con, aid, "FR1", "Zqended words", who="Andy", why="Zqcut why words", ticked=True)
    con.commit()
    return aid, other, did, keep


def test_erasing_the_draft_removes_the_use_and_blanks_its_words_in_the_log_but_not_the_authority(con):
    aid, other, did, keep = _used(con)
    assert _word_everywhere(con, "Zqwhere") and _word_everywhere(con, "Zqother words")
    erase_now(con, [did])
    assert [u["used_in"] for u in uses(con)] == [keep, "FR1"] and row(con, aid) and row(con, other)
    assert _word_everywhere(con, "Zqwhere") == [] and _word_everywhere(con, "Zqother words") == []
    assert _word_everywhere(con, "Zqkeep") != []                            # the use that stays keeps its words
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    assert places(db_of(con), "zqwhere") == 0 and places(db_of(con), "Zqother words") == 0
    assert verify_audit(con)[1] is None and erase.problems(con) == []
    text, blocking = _blocking(con)
    assert blocking == 0, text


def test_erasing_the_authority_removes_its_uses_and_every_word_of_them_from_the_log(con):
    aid, other, did, keep = _used(con)
    erase_now(con, [aid])
    assert uses(con, aid) == [] and [u["authority_id"] for u in uses(con)] == [other]
    for w in ("Zqwhere", "Zqkeep", "Zqended", "Zqcut why"):
        assert _word_everywhere(con, w) == [], w
    assert _word_everywhere(con, "Zqother words") != []                    # another authority's use of the same draft stays
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    assert places(db_of(con), "zqkeep") == 0 and places(db_of(con), "zqcut why") == 0
    assert verify_audit(con)[1] is None and erase.problems(con) == []
    assert _blocking(con)[1] == 0


def test_erasing_the_front_a_use_names_removes_the_use_and_its_words_too(con):
    aid, other, did, keep = _used(con)
    au.use_authority(con, aid, "FR2", "Zqfront words", who="Hermes")
    con.commit()
    erase_now(con, ["FR2"])
    assert [u["used_in"] for u in uses(con, aid)] == [did, keep, "FR1"] and _word_everywhere(con, "Zqfront") == []
    assert verify_audit(con)[1] is None and _blocking(con)[1] == 0


def test_erasing_a_document_that_is_a_checked_authoritys_copy_clears_the_copy_and_needs_re_check(con):
    aid = mk(con, copy_doc="DOC0003", copy_stamp="SMP000004")                # a document nothing else in the record rests on
    au.check_authority(con, aid, says=SAYS, how_checked="read the copy at SMP000004", who="Hermes")
    erase_now(con, ["DOC0003"])
    a = row(con, aid)
    assert (a["copy_doc"], a["copy_stamp"], a["status"]) == (None, None, "needs re-check")
    assert a["checked_by"] == "Hermes" and a["changed_by"] == "Andy"          # the check itself is still the AI's, the clearing is his
    assert verify_audit(con)[1] is None and erase.problems(con) == []
    text, blocking = _blocking(con)
    assert blocking == 0, text
