"""Part PC of the four tables: the authorities rules. Made-up data only.

An authority is a case, statute or rule relied on. It is a working record (versioned, fingerprinted, never a fact's source) that is
CHECKED ONCE: who, when, what it says and how, written together; any change to what was checked drops it to 'needs re-check'; and
nobody can claim another's check. A check the AI makes is under the AI's name; recording one as Andy's needs his card (the guard
puts `authority-check --who Andy` on a card; this module never lets a plug tool do it)."""
import json
import re

import pytest

from arepo import lanes
from arepo.check import run_check
from arepo.db import ArepoError
from arepo.tables import authorities as au
from authorities_helpers import CITE, CITE2, SAYS, checked, con, mk, row  # noqa: F401
from conftest import force


# ------------------------------------------------------------------------------------------------------------ adding
def test_an_authority_starts_not_checked_with_no_check_fields_and_is_logged_and_found(con):
    r = au.add_authority(con, kind="case", citation=CITE, who="Hermes", name="Zqauth", pinpoint="at 5", says="A first note.",
                         quote="notice must be given", copy_doc="DOC0001", copy_stamp="SMP000001")
    assert r["authority_id"] == "AU1"
    a = row(con, "AU1")
    assert (a["status"], a["good_law"], a["version"]) == ("not checked", "not known", 1)
    assert (a["checked_by"], a["checked_at"], a["how_checked"]) == (None, None, None)
    line = con.execute("SELECT action, detail_json FROM audit WHERE object_id = 'AU1'").fetchone()
    assert line["action"] == "authority-add" and json.loads(line["detail_json"])["sha256"] == lanes.version_sha(lanes.AUTHORITY, a)
    from arepo.search import search
    hit = [h for h in search(con, "Zqauth") if h["id"] == "AU1"]
    assert hit and "not a fact" in hit[0]["note"]
    assert run_check(con, files=False)[1] == 0


@pytest.mark.parametrize("kw, word", [
    (dict(kind="book", citation=CITE), "kind"),
    (dict(kind="case", citation="  "), "citation"),
    (dict(kind="case", citation=CITE, copy_doc="DOC9999"), "DOC9999"),
    (dict(kind="case", citation=CITE, copy_doc="DOC0001", copy_stamp="SMP000003"), "belongs to"),
    (dict(kind="case", citation=CITE, copy_stamp="SMP999999"), "SMP999999"),
])
def test_a_bad_authority_is_refused_and_nothing_is_written(con, kw, word):
    with pytest.raises(ArepoError, match=word):
        au.add_authority(con, who="Hermes", **kw)
    assert con.execute("SELECT count(*) FROM authorities").fetchone()[0] == 0


def test_a_copy_must_be_a_document_in_the_record_not_one_still_in_the_tray(con):
    force(con, "UPDATE documents SET status = 'received' WHERE doc_id = 'DOC0002'")
    with pytest.raises(ArepoError, match="DOC0002"):
        mk(con, copy_doc="DOC0002")


def test_a_stamp_alone_gives_its_document(con):
    mk(con, copy_stamp="SMP000003")
    assert row(con, "AU1")["copy_doc"] == "DOC0002"


@pytest.mark.parametrize("second", [CITE.upper(), CITE.replace(" ", "  "), "  " + CITE + " ", CITE.replace(" ", "")])
def test_a_second_row_for_the_same_citation_is_refused_case_and_spacing_folded(con, second):
    mk(con)
    with pytest.raises(ArepoError, match="AU1"):
        mk(con, second)
    assert con.execute("SELECT count(*) FROM authorities").fetchone()[0] == 1


def test_a_dropped_authority_frees_its_citation_and_a_change_into_a_duplicate_is_refused(con):
    a, b = mk(con), mk(con, CITE2)
    with pytest.raises(ArepoError, match="AU1"):
        au.update_authority(con, b, who="Hermes", why="fix the cite", citation=CITE.lower())
    au.update_authority(con, a, who="Andy", why="Andy dropped it", status="dropped", ticked=True)
    mk(con, CITE)                                                # the dropped one no longer holds the citation
    assert run_check(con, files=False)[1] == 0


# ------------------------------------------------------------------------------------------------------------ checking
def test_a_check_writes_the_check_fields_together_under_the_writers_own_name(con):
    aid = mk(con, copy_doc="DOC0001", copy_stamp="SMP000001")
    r = au.check_authority(con, aid, says=SAYS, how_checked="read the copy at SMP000001", who="Hermes", good_law="good law")
    a = row(con, aid)
    assert a["status"] == "checked" and a["checked_by"] == "Hermes" == a["changed_by"]
    assert a["says"] == SAYS and a["how_checked"] == "read the copy at SMP000001" and a["good_law"] == "good law"
    assert re.fullmatch(r"\d{4}-\d\d-\d\d", a["checked_at"]) and a["checked_at"] == a["changed_at"][:10]
    assert r["version"] == 2 and run_check(con, files=False)[1] == 0


@pytest.mark.parametrize("kw, word", [
    (dict(says="", how_checked="read the copy"), "says"),
    (dict(says=SAYS, how_checked=""), "how"),
    (dict(says=SAYS, how_checked="read the copy", good_law="fine"), "good_law|good law"),
])
def test_a_check_needs_what_it_says_and_how_it_was_checked(con, kw, word):
    aid = mk(con, copy_doc="DOC0001")
    with pytest.raises(ArepoError, match=word):
        au.check_authority(con, aid, who="Hermes", **kw)
    assert row(con, aid)["version"] == 1 and row(con, aid)["status"] == "not checked"


def test_a_check_with_no_copy_in_the_record_must_say_it_was_read_outside(con):
    aid = mk(con)
    with pytest.raises(ArepoError, match="copy"):
        au.check_authority(con, aid, says=SAYS, how_checked="I looked at it", who="Hermes")
    assert row(con, aid)["status"] == "not checked"
    au.check_authority(con, aid, says=SAYS, how_checked="read on the court's site, no copy kept", who="Hermes")
    assert row(con, aid)["status"] == "checked" and run_check(con, files=False)[1] == 0


def test_a_check_can_bring_the_copy_and_the_quote_with_it(con):
    aid = mk(con)
    au.check_authority(con, aid, says=SAYS, how_checked="read the copy at SMP000003", who="Hermes", copy_stamp="SMP000003", quote="a passage")
    a = row(con, aid)
    assert (a["copy_doc"], a["copy_stamp"], a["quote"]) == ("DOC0002", "SMP000003", "a passage")


def test_a_check_may_correct_the_citation_and_the_duplicate_rule_still_holds(con):
    mk(con, CITE2)
    aid = mk(con, "Zqauth v Made 1 Test 1 (2001)", copy_doc="DOC0001")
    with pytest.raises(ArepoError, match="AU1"):
        au.check_authority(con, aid, says=SAYS, how_checked="read the copy", who="Hermes", citation=CITE2)
    au.check_authority(con, aid, says=SAYS, how_checked="read the copy", who="Hermes", citation=CITE)
    assert row(con, aid)["citation"] == CITE and row(con, aid)["status"] == "checked"


def test_the_same_check_twice_in_a_day_is_one_version_not_two(con):
    aid = checked(con)
    v = row(con, aid)["version"]
    r = au.check_authority(con, aid, says=SAYS, how_checked="read the copy at SMP000001", who="Hermes")
    assert row(con, aid)["version"] == v and "already" in r["message"]


# ------------------------------------------------------------------------------------- a change after a check
@pytest.mark.parametrize("change", [{"citation": CITE2}, {"pinpoint": "at 9"}, {"says": "It now says something else."}, {"quote": "another passage"},
                                    {"copy_stamp": "SMP000002"}, {"copy_doc": "DOC0002", "copy_stamp": "SMP000003"}, {"kind": "statute"}])
def test_changing_what_was_checked_drops_it_to_needs_re_check_and_keeps_who_checked_it(con, change):
    aid = checked(con)
    before = row(con, aid)
    r = au.update_authority(con, aid, who="Rowan", why="changed my mind", **change)
    a = row(con, aid)
    assert a["status"] == "needs re-check" and "re-check" in r["message"]
    assert (a["checked_by"], a["checked_at"], a["how_checked"]) == (before["checked_by"], before["checked_at"], before["how_checked"])
    assert a["changed_by"] == "Rowan" and a["version"] == before["version"] + 1
    assert run_check(con, files=False)[1] == 0


def test_a_change_that_is_not_about_what_was_checked_leaves_it_checked(con):
    aid = checked(con)
    au.update_authority(con, aid, who="Rowan", why="a short name", name="Zqshort", came_from="a made-up memo")
    assert row(con, aid)["status"] == "checked"


def test_a_new_check_after_needs_re_check_is_the_new_checkers_own(con):
    aid = checked(con)
    au.update_authority(con, aid, who="Rowan", why="new reading", says="Now it says this.")
    au.check_authority(con, aid, says="Now it says this, checked.", how_checked="read the copy again at SMP000001", who="Rowan")
    a = row(con, aid)
    assert (a["status"], a["checked_by"], a["changed_by"]) == ("checked", "Rowan", "Rowan")
    assert run_check(con, files=False)[1] == 0


# ------------------------------------------------------------------------------- nobody can claim another's check
def test_the_edit_tool_cannot_write_the_check_fields_or_the_status_checked(con):
    aid = mk(con)
    for kw in ({"checked_by": "Andy"}, {"checked_at": "2026-01-01"}, {"how_checked": "x"}):
        with pytest.raises(TypeError):
            au.update_authority(con, aid, who="Hermes", why="x", **kw)
    with pytest.raises(ArepoError, match="check_authority|authority-check"):
        au.update_authority(con, aid, who="Hermes", why="x", status="checked")
    with pytest.raises(ArepoError, match="good"):
        au.update_authority(con, aid, who="Hermes", why="x", good_law="good law")
    assert row(con, aid)["version"] == 1


def test_a_checked_authority_cannot_be_put_back_to_not_checked_or_a_never_checked_one_to_needs_re_check(con):
    c, n = checked(con), mk(con, CITE2)
    with pytest.raises(ArepoError, match="re-check"):
        au.update_authority(con, c, who="Hermes", why="x", status="not checked")
    with pytest.raises(ArepoError, match="never been checked|not been checked|re-check"):
        au.update_authority(con, n, who="Hermes", why="x", status="needs re-check")


def test_a_person_recording_the_ais_check_as_his_own_or_the_reverse_is_caught_by_the_check(con):
    aid = mk(con, copy_doc="DOC0001")
    # a version that says Andy checked it, written by someone else: the lane's own writer would never do this
    lanes.update(con, lanes.AUTHORITY, aid, {"status": "checked", "checked_by": "Andy", "checked_at": "2026-11-19", "how_checked": "read it",
                                              "says": SAYS}, who="Hermes", why="forged")
    con.commit()
    text, blocking, _ = run_check(con, files=False)
    assert blocking >= 1 and aid in text and "Andy" in text


def test_a_check_cannot_be_backdated_past_today_or_written_without_a_date(con):
    aid = mk(con, copy_doc="DOC0001")
    lanes.update(con, lanes.AUTHORITY, aid, {"status": "checked", "checked_by": "Hermes", "checked_at": "2999-01-01", "how_checked": "read it",
                                              "says": SAYS}, who="Hermes", why="future")
    con.commit()
    assert run_check(con, files=False)[1] >= 1


# --------------------------------------------------------------------------------------------- P10, who made it
@pytest.mark.parametrize("name", ["Andy", "andy", "  ANDY ", "Andy S", "Hermes for Andy"])
def test_the_ais_check_cannot_be_recorded_as_the_owners_without_his_yes(con, name):
    aid = mk(con, copy_doc="DOC0001")
    with pytest.raises(ArepoError) as e:
        au.check_authority(con, aid, says=SAYS, how_checked="read the copy", who=name)
    msg = str(e.value)
    assert "nothing is recorded as his without his yes" in msg.lower() or "recorded as his" in msg
    assert f"arepo authority-check {aid}" in msg and '--who "Andy"' in msg and "--says" in msg
    assert row(con, aid)["version"] == 1


def test_with_his_yes_the_check_is_recorded_under_his_name_and_a_card_check_is_his_own(con):
    aid = mk(con, copy_doc="DOC0001")
    au.check_authority(con, aid, says=SAYS, how_checked="read the copy", who="Andy", ticked=True)
    a = row(con, aid)
    assert (a["checked_by"], a["changed_by"], a["status"]) == ("Andy", "Andy", "checked")
    assert run_check(con, files=False)[1] == 0


def test_the_owner_is_whoever_the_case_says(con):
    from arepo.db import audit
    con.execute("UPDATE cases SET settings_json = '{\"owner\": \"Blake\"}'")
    con.commit()
    aid = mk(con, copy_doc="DOC0001")
    with pytest.raises(ArepoError, match="Blake"):
        au.check_authority(con, aid, says=SAYS, how_checked="read the copy", who="Blake")
    au.check_authority(con, aid, says=SAYS, how_checked="read the copy", who="Andy")        # not the owner here: just a name


# ------------------------------------------------------------------------------------------ dropping and bringing back
def test_dropping_takes_something_out_of_play_so_it_needs_his_yes(con):
    aid = checked(con)
    with pytest.raises(ArepoError) as e:
        au.update_authority(con, aid, who="Hermes", why="not needed", status="dropped")
    assert f"arepo authority-edit {aid}" in str(e.value) and "--status dropped" in str(e.value) and "his yes" in str(e.value).lower()
    assert row(con, aid)["status"] == "checked"
    au.update_authority(con, aid, who="Andy", why="Andy dropped it", status="dropped", ticked=True)
    assert row(con, aid)["status"] == "dropped"


def test_a_dropped_authority_is_brought_back_by_anyone_to_needs_re_check_never_straight_to_checked(con):
    aid = checked(con)
    au.update_authority(con, aid, who="Andy", why="dropped", status="dropped", ticked=True)
    with pytest.raises(ArepoError, match="dropped"):
        au.update_authority(con, aid, who="Hermes", why="a short name", name="Zqshort")           # change nothing else while dropped
    with pytest.raises(ArepoError):
        au.update_authority(con, aid, who="Hermes", why="back", status="checked")
    au.update_authority(con, aid, who="Hermes", why="back in play", status="needs re-check")
    assert row(con, aid)["status"] == "needs re-check" and run_check(con, files=False)[1] == 0
    n = mk(con, CITE2)
    au.update_authority(con, n, who="Andy", why="dropped", status="dropped", ticked=True)
    au.update_authority(con, n, who="Hermes", why="back", status="needs re-check")
    assert row(con, n)["status"] == "not checked"                    # never checked, so it comes back as not checked


# ------------------------------------------------------------------------------------------------------- the checker
def _bad(con, **change):
    aid = mk(con, copy_doc="DOC0001")
    lanes.update(con, lanes.AUTHORITY, aid, change, who="Hermes", why="tampered")
    con.commit()
    return aid, run_check(con, files=False)


@pytest.mark.parametrize("change", [
    {"status": "checked", "checked_by": "Hermes", "checked_at": "2026-11-19", "how_checked": "read it"},                       # no says
    {"status": "checked", "checked_by": "Hermes", "checked_at": "2026-11-19", "says": SAYS},                                  # no how
    {"status": "checked", "checked_at": "2026-11-19", "how_checked": "read it", "says": SAYS},                                # nobody
    {"status": "checked", "checked_by": "Hermes", "how_checked": "read it", "says": SAYS},                                    # no date
    {"status": "checked", "checked_by": "Hermes", "checked_at": "last week", "how_checked": "read it", "says": SAYS},         # not a date
    {"status": "not checked", "checked_by": "Hermes"},                                                                        # check fields without a check
    {"status": "needs re-check"},                                                                                             # nothing to re-check
    {"good_law": "good law"},                                                                                                 # good law with no check
    {"copy_stamp": "SMP000003"},                                                                                              # stamp of another doc
    {"copy_doc": "DOC9999"},
])
def test_the_check_catches_each_way_the_rules_can_be_broken(con, change):
    aid, (text, blocking, _) = _bad(con, **change)
    assert blocking >= 1 and aid in text


def test_the_check_catches_a_change_to_what_was_checked_that_kept_the_status(con):
    aid = checked(con)
    lanes.update(con, lanes.AUTHORITY, aid, {"says": "A quietly different reading."}, who="Rowan", why="quiet")
    con.commit()
    text, blocking, _ = run_check(con, files=False)
    assert blocking >= 1 and aid in text and "re-check" in text


def test_the_check_catches_a_status_checked_with_no_copy_and_no_outside_reading(con):
    aid = mk(con)
    lanes.update(con, lanes.AUTHORITY, aid, {"status": "checked", "checked_by": "Hermes", "checked_at": "2026-11-19", "how_checked": "looked",
                                              "says": SAYS}, who="Hermes", why="x")
    con.commit()
    assert run_check(con, files=False)[1] >= 1


def test_the_check_catches_two_rows_with_one_citation(con):
    mk(con)
    lanes.insert(con, lanes.AUTHORITY, "AU2", {"kind": "case", "citation": CITE.upper(), "status": "not checked", "good_law": "not known"},
                 who="Hermes", why="x")
    con.commit()
    text, blocking, _ = run_check(con, files=False)
    assert blocking >= 1 and "AU1" in text and "AU2" in text


def test_a_clean_run_of_every_step_leaves_the_check_clean(con):
    aid = checked(con, good_law="good law")
    au.update_authority(con, aid, who="Rowan", why="edit", says="Different.")
    au.check_authority(con, aid, says="Different, checked.", how_checked="read it outside, no copy kept", who="Hermes", good_law="questioned",
                       good_law_note="a made-up later case doubts it")
    au.update_authority(con, aid, who="Andy", why="dropped", status="dropped", ticked=True)
    au.update_authority(con, aid, who="Hermes", why="back", status="needs re-check")
    assert run_check(con, files=False)[1] == 0
    assert [v["version"] for v in lanes.versions(con, lanes.AUTHORITY, aid)] == [1, 2, 3, 4, 5, 6]
    assert "RECORD CHECK" in run_check(con, files=False)[0]


# ----------------------------------------------------------------------------------------- the quote, found mechanically
def _page_text(con, stamp="SMP000001"):
    return con.execute("SELECT b.text FROM pages p JOIN bank b ON b.bank_id = p.bank_id WHERE p.stamp = ?", (stamp,)).fetchone()[0]


def test_the_quote_is_found_in_the_copys_banked_text_whitespace_and_case_folded(con):
    words = " ".join(_page_text(con).split()[3:9])
    aid = mk(con, copy_doc="DOC0001", copy_stamp="SMP000001", quote=words.upper().replace(" ", "\n  "))
    assert au.quote_found(con, row(con, aid)) is True
    other = mk(con, CITE2, copy_doc="DOC0001", copy_stamp="SMP000001", quote="zq words that are nowhere on that page")
    assert au.quote_found(con, row(con, other)) is False


def test_no_copy_or_no_banked_text_is_not_found_but_not_false_either(con):
    a = mk(con, quote="whatever")
    b = mk(con, CITE2, copy_doc="DOC0003", copy_stamp="SMP000004", quote="whatever")           # a page with nothing banked
    assert au.quote_found(con, row(con, a)) is None and au.quote_found(con, row(con, b)) is None
    assert au.quote_found(con, row(con, mk(con, "Zqthird v. Made", copy_doc="DOC0001"))) is None      # no quote


def test_a_whole_document_copy_searches_all_its_pages(con):
    words = " ".join(_page_text(con, "SMP000001").split()[:5])
    aid = mk(con, copy_doc="DOC0001", quote=words)
    assert au.quote_found(con, row(con, aid)) is True


def test_a_quote_that_is_not_found_is_said_in_the_check_answer_and_counted_never_refused(con):
    aid = mk(con, copy_doc="DOC0001", copy_stamp="SMP000001", quote="zq words that are nowhere on that page")
    r = au.check_authority(con, aid, says=SAYS, how_checked="read the copy", who="Hermes")
    assert r["quote_found"] is False and "not found" in r["message"] and row(con, aid)["status"] == "checked"
    text, blocking, _ = run_check(con, files=False)
    assert blocking == 0 and re.search(r"\b1 quote\w* not found", text)
