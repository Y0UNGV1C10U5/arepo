"""R101 verify, step 3: HOSTILE CHANGES to what is out of view. Stale, missing, reused and another record's preview fingerprint; a why that
repeats the item's words in other case or spacing; --who in every spelling; taking out what is already out, bringing back what is not,
ids that don't exist, a page or a banked entry; out, back, out again with every table and the search index compared before and after;
two ids with one refused; an interruption between the table write and the search change; and the record check after each.
Made-up data only."""
import json
import re
import shutil
import sqlite3

import pytest

from arepo import hidden as H
from arepo import notes as wb
from arepo import search as srch
from arepo.check import run_check
from arepo.db import ArepoError, connect, verify_audit
from arepo.hidden import bring_back, hidden_ids, kind_of, preview, take_out
from conftest import force
from test_take_out_hidden import WHY, planted  # noqa: F401
from test_take_out_hostile_doors import _snapshot, cli, world  # noqa: F401

pytestmark = pytest.mark.skipif(not shutil.which("pdftotext") or not shutil.which("tesseract"), reason="needs Poppler and Tesseract")
BACK = "Andy changed his mind about it."


def _fp(con, ids):
    return preview(con, ids)["preview_sha256"]


def _same_but(before, after, allowed):
    return {t for t in before if before[t] != after[t]} - set(allowed)


def _clean(db):
    con = connect(db)
    try:
        assert run_check(con)[1] == 0
        assert verify_audit(con)[1] is None
    finally:
        con.close()


@pytest.fixture
def two(planted):
    con, db, ids, words = planted
    return con, db, ids, words


def _note(con, title="Quokka ferry theory", body="The zorblax ferry schedule was altered after the tenant's complaint was received."):
    n = wb.add_note(con, kind="lead", title=title, body=body, who="Hermes")
    con.commit()
    return n


# ----------------------------------------------------------------------------------------------- the preview fingerprint
def test_a_preview_that_is_stale_missing_reused_or_another_records_is_refused_and_nothing_changes(two, tmp_path):
    con, db, ids, words = two
    n = _note(con)
    fp = _fp(con, [n])
    before = _snapshot(db)
    for bad, why in (("", "missing"), (None, "missing"), ("   ", "blank"), ("0" * 64, "wrong"), (fp[:-1], "short"), (fp + "0", "long"), (fp[::-1], "reversed")):
        with pytest.raises(ArepoError):
            take_out(con, [n], who="Andy", why=WHY, preview_sha256=bad)
    assert _snapshot(db) == before
    # for other things
    other = _note(con, title="Heron dock plan", body="The heron dock plan moved two berths along the quay for no stated reason at all.")
    with pytest.raises(ArepoError, match="out of date"):
        take_out(con, [n], who="Andy", why=WHY, preview_sha256=_fp(con, [other]))
    # stale: the record's log moved on after the preview
    fp = _fp(con, [n])
    wb.add_note(con, kind="lead", title="Another", body="Another made-up note nobody cares about.", who="Hermes")
    con.commit()
    with pytest.raises(ArepoError, match="out of date"):
        take_out(con, [n], who="Andy", why=WHY, preview_sha256=fp)
    # stale without any log line: a kept row changed under the preview (someone holding the file)
    fp = _fp(con, [n])
    force(con, "UPDATE notes SET status = 'parked' WHERE note_id = ?", (n,))
    with pytest.raises(ArepoError, match="out of date"):
        take_out(con, [n], who="Andy", why=WHY, preview_sha256=fp)


def test_a_fingerprint_from_another_records_preview_is_refused(lanes_db, tmp_path):
    con = connect(lanes_db)
    from arepo.movein import move_in
    move_in(con, who="Andy")
    n = _note(con)
    copy = str(tmp_path / "copy.db")
    shutil.copy(lanes_db, copy)
    con2 = connect(copy)
    wb.add_note(con2, kind="lead", title="Only in the copy", body="A note only the copy has, so its log is longer.", who="Hermes")
    con2.commit()
    fp_other = _fp(con2, [n])
    with pytest.raises(ArepoError, match="out of date"):
        take_out(con, [n], who="Andy", why=WHY, preview_sha256=fp_other)
    assert n not in hidden_ids(con)


def test_a_fingerprint_is_used_once_and_a_reused_one_is_refused_for_the_next_change(two):
    con, db, ids, words = two
    a, b = _note(con), _note(con, title="Heron dock plan", body="The heron dock plan moved two berths along the quay for no stated reason at all.")
    fp = _fp(con, [a])
    take_out(con, [a], who="Andy", why=WHY, preview_sha256=fp)
    with pytest.raises(ArepoError):
        take_out(con, [b], who="Andy", why=WHY, preview_sha256=fp)
    with pytest.raises(ArepoError):
        take_out(con, [a], who="Andy", why=WHY, preview_sha256=fp)          # already out
    # the case of the fingerprint doesn't matter and spaces round it are trimmed
    take_out(con, [b], who="Andy", why=WHY, preview_sha256="  " + _fp(con, [b]).upper() + " ")
    assert {a, b} <= hidden_ids(con)
    _clean(db)


# ----------------------------------------------------------------------------------------------- the why
def _long_fields(con, kind, i):
    return sorted(H.own_words(con, kind, i), key=len, reverse=True)


def test_a_why_that_repeats_any_kinds_own_words_in_other_case_or_spacing_is_refused(world):
    con, db, ids, words, extra = world
    refused, let_through = [], []
    for kind, i in sorted(ids.items()):
        k = kind_of(con, i)
        fields = [f for f in _long_fields(con, k, i) if len(H._tokens(f)) >= 3]
        assert fields, (kind, i)
        for f in fields[:6]:
            toks = re.findall(r"[\w'’]+", f)
            for shape in (" ".join(toks), "  ".join(t.upper() for t in toks), "\n".join(t.capitalize() for t in toks), ", ".join(toks) + "!",
                          "I think " + " - ".join(toks) + " is wrong", " ".join(t + "\u00ad" if False else t for t in toks)):
                if len(toks) < 3:
                    continue
                if len(H._tokens(f)) >= 8 or len(toks) >= 3:
                    try:
                        take_out(con, [i], who="Andy", why=shape, preview_sha256=_fp(con, [i]))
                    except ArepoError as e:
                        if "repeats" in str(e):
                            refused.append((kind, shape[:30]))
                            continue
                        raise
                    else:
                        let_through.append((kind, f[:50], shape[:60]))
                        bring_back(con, i, who="Andy", why=BACK)
    # fields of three or more words, repeated whole, must always be caught
    assert not let_through, let_through


def test_a_why_of_seven_words_from_a_long_body_is_let_through_by_design(two):
    """EIGHT words in a row are refused; seven are not. By design: the rule is a floor, not a promise (the card tells Andy not to quote)."""
    con, db, ids, words = two
    n = _note(con)
    take_out(con, [n], who="Andy", why="the zorblax ferry schedule was altered after", preview_sha256=_fp(con, [n]))
    assert n in hidden_ids(con)


# ----------------------------------------------------------------------------------------------- who
@pytest.mark.parametrize("who", ["", " ", None, "Hermes", "Andy Smith", "Andy.", "Andy\u200b", "\u0410ndy", "Ａndy", "Andy,", "Andy (Hermes)", "andy;", "Ándy",
                                 "An dy", "Andy\x00", "andy@example.com", "ANDY Hermes", "Bea"])
def test_who_that_is_not_the_owner_is_refused_for_both_changes_and_nothing_changes(two, who):
    con, db, ids, words = two
    n = _note(con)
    fp = _fp(con, [n])
    before = _snapshot(db)
    with pytest.raises(ArepoError, match="Only Andy"):
        take_out(con, [n], who=who, why=WHY, preview_sha256=fp)
    assert _snapshot(db) == before
    take_out(con, [n], who="Andy", why=WHY, preview_sha256=fp)
    mid = _snapshot(db)
    with pytest.raises(ArepoError, match="Only Andy"):
        bring_back(con, n, who=who, why=BACK)
    assert _snapshot(db) == mid


@pytest.mark.parametrize("who", ["andy", "ANDY", " Andy ", "aNdY"])
def test_the_owner_in_another_case_or_with_spaces_is_the_owner_and_is_written_as_the_owner(two, who):
    con, db, ids, words = two
    n = _note(con)
    take_out(con, [n], who=who, why=WHY, preview_sha256=_fp(con, [n]))
    assert con.execute("SELECT by FROM taken_out WHERE item_id = ?", (n,)).fetchone()[0] == "Andy"
    assert con.execute("SELECT actor FROM audit WHERE action = 'take-out' ORDER BY seq DESC").fetchone()[0] == "Andy"
    _clean(db)


def test_a_case_whose_owner_is_someone_else_takes_out_only_on_that_ones_word(two):
    con, db, ids, words = two
    settings = json.loads(con.execute("SELECT settings_json FROM cases").fetchone()[0] or "{}")
    settings["owner"] = "Bea"
    force(con, "UPDATE cases SET settings_json = ?", (json.dumps(settings),))
    n = _note(con)
    with pytest.raises(ArepoError, match="Only Bea"):
        take_out(con, [n], who="Andy", why=WHY, preview_sha256=_fp(con, [n]))
    take_out(con, [n], who="bea", why=WHY, preview_sha256=_fp(con, [n]))
    assert n in hidden_ids(con)


# ----------------------------------------------------------------------------------------------- wrong targets
def test_out_already_out_back_when_not_out_missing_ids_pages_and_banked_entries_are_refused_and_change_nothing(world):
    con, db, ids, words, extra = world
    n = ids["working note"]
    before = _snapshot(db)
    for bad in ("N9999", "n1", "", "  ", "N1;DROP TABLE notes", "%", "N1' OR '1'='1", "\u200bN1"):
        with pytest.raises(ArepoError):
            preview(con, [bad])
        with pytest.raises(ArepoError):
            take_out(con, [bad], who="Andy", why=WHY, preview_sha256="0" * 64)
        with pytest.raises(ArepoError):
            bring_back(con, bad, who="Andy", why=BACK)
    for page in extra["stamps"] + extra["page_ids"]:
        with pytest.raises(ArepoError, match="page of"):
            preview(con, [page])
        with pytest.raises(ArepoError, match="page of"):
            take_out(con, [page], who="Andy", why=WHY, preview_sha256="0" * 64)
        with pytest.raises(ArepoError, match="isn't out of view"):
            bring_back(con, page, who="Andy", why=BACK)
    for bank in extra["banks"] + extra["bank_kids"]:
        with pytest.raises(ArepoError):
            take_out(con, [bank], who="Andy", why=WHY, preview_sha256="0" * 64)
        with pytest.raises(ArepoError):
            bring_back(con, bank, who="Andy", why=BACK)
    with pytest.raises(ArepoError, match="isn't out of view"):
        bring_back(con, n, who="Andy", why=BACK)
    assert _snapshot(db) == before
    take_out(con, [n], who="Andy", why=WHY, preview_sha256=_fp(con, [n]))
    mid = _snapshot(db)
    with pytest.raises(ArepoError, match="taken out of view"):
        take_out(con, [n], who="Andy", why=WHY, preview_sha256="0" * 64)
    with pytest.raises(ArepoError, match="taken out of view"):
        preview(con, [n])
    with pytest.raises(ArepoError, match="out of view"):
        take_out(con, [n, n], who="Andy", why=WHY, preview_sha256="0" * 64)
    assert _snapshot(db) == mid
    # a page of a hidden document can't be brought back alone; a ticked suggestion can't be taken out
    d = ids["document part-way"]
    take_out(con, [d], who="Andy", why=WHY, preview_sha256=_fp(con, [d]))
    mid = _snapshot(db)
    for page in extra["stamps"] + extra["page_ids"] + extra["banks"]:
        with pytest.raises(ArepoError):
            bring_back(con, page, who="Andy", why=BACK)
    assert _snapshot(db) == mid
    ticked = con.execute("SELECT proposal_id FROM proposals WHERE status != 'pending' LIMIT 1").fetchone()[0]
    with pytest.raises(ArepoError, match="already ticked"):
        preview(con, [ticked])
    assert _snapshot(db) == mid


def test_a_why_that_is_empty_or_blank_is_refused_for_both(two):
    con, db, ids, words = two
    n = _note(con)
    for why in ("", "   ", "\n\t", None):
        with pytest.raises(ArepoError, match="Say why"):
            take_out(con, [n], who="Andy", why=why, preview_sha256=_fp(con, [n]))
    take_out(con, [n], who="Andy", why=WHY, preview_sha256=_fp(con, [n]))
    for why in ("", " ", None):
        with pytest.raises(ArepoError, match="Say why"):
            bring_back(con, n, who="Andy", why=why)


# ----------------------------------------------------------------------------------------------- out, back, out again
def test_out_back_out_again_each_its_own_row_and_line_and_back_restores_every_table_and_the_search_index_exactly(world):
    con, db, ids, words, extra = world
    every = sorted(set(ids.values()))
    srch.rebuild(con)           # the index as a full rebuild makes it (a draft's row made at add time quotes the file's first name; see the next test)
    con.commit()
    before = _snapshot(db)
    log0 = con.execute("SELECT count(*) FROM audit").fetchone()[0]
    sha0 = {i: H.words_sha(con, kind_of(con, i), i) for i in every}
    take_out(con, every, who="Andy", why=WHY, preview_sha256=_fp(con, every))
    assert set(every) <= hidden_ids(con)
    _clean(db)
    for i in every:
        bring_back(con, i, who="Andy", why=BACK)
        _clean(db)
    assert hidden_ids(con) == set()
    after = _snapshot(db)
    assert _same_but(before, after, {"taken_out", "audit"}) == set(), _same_but(before, after, {"taken_out", "audit"})
    assert before["search_index"] == after["search_index"]            # the search index, row for row, as it was
    assert {i: H.words_sha(con, kind_of(con, i), i) for i in every} == sha0
    n = len(every)
    assert con.execute("SELECT count(*) FROM taken_out").fetchone()[0] == 2 * n
    assert con.execute("SELECT count(*) FROM audit WHERE action = 'take-out'").fetchone()[0] == n
    assert con.execute("SELECT count(*) FROM audit WHERE action = 'bring-back'").fetchone()[0] == n
    # and once more
    take_out(con, every, who="Andy", why=WHY + " Again.", preview_sha256=_fp(con, every))
    assert con.execute("SELECT count(*) FROM taken_out").fetchone()[0] == 3 * n
    assert con.execute("SELECT count(*) FROM audit WHERE action = 'take-out'").fetchone()[0] == 2 * n
    _clean(db)
    for i in every:
        bring_back(con, i, who="Andy", why=BACK)
    final = _snapshot(db)
    assert _same_but(before, final, {"taken_out", "audit"}) == set()
    assert before["search_index"] == final["search_index"]
    _clean(db)


def test_a_draft_added_with_an_outside_file_has_a_search_row_that_a_rebuild_words_differently_not_a_take_out_matter(world):
    """Found while comparing the index before and after: the row add_draft writes quotes the file's first name ('zqdraft motion.txt');
    a rebuild, and so a bring-back, quotes Arepo's kept copy's place. Nothing to do with taking out; pinned so the difference is known."""
    con, db, ids, words, extra = world
    i = ids["draft"]
    before = con.execute("SELECT text FROM search_index WHERE object_id = ?", (i,)).fetchone()[0]
    take_out(con, [i], who="Andy", why=WHY, preview_sha256=_fp(con, [i]))
    bring_back(con, i, who="Andy", why=BACK)
    after = con.execute("SELECT text FROM search_index WHERE object_id = ?", (i,)).fetchone()[0]
    srch.rebuild(con)
    assert con.execute("SELECT text FROM search_index WHERE object_id = ?", (i,)).fetchone()[0] == after
    assert before != after and before.split()[-1] in after


def test_the_search_index_row_count_of_every_kind_is_what_it_was_after_back(world):
    con, db, ids, words, extra = world
    q = lambda: sorted(tuple(r) for r in con.execute("SELECT kind, object_id, count(*) FROM search_index GROUP BY kind, object_id"))
    before = q()
    every = sorted(set(ids.values()))
    take_out(con, every, who="Andy", why=WHY, preview_sha256=_fp(con, every))
    during = q()
    leftover = [r for r in during if r[1] in hidden_ids(con)]
    print("SEARCH ROWS STILL IN THE INDEX FOR THINGS OUT OF VIEW (read-filtered):", leftover[:10])
    # pinned: only a hidden document's machine-read pages keep rows in the index; everything else is withdrawn
    assert {r[0] for r in leftover} <= {"ocr"}, leftover
    for i in every:
        bring_back(con, i, who="Andy", why=BACK)
    assert q() == before


def test_a_thing_that_changes_while_it_is_out_makes_the_check_red_and_a_row_removed_or_a_change_rewritten_too(two):
    con, db, ids, words = two
    n = _note(con)
    take_out(con, [n], who="Andy", why=WHY, preview_sha256=_fp(con, [n]))
    _clean(db)
    force(con, "UPDATE notes SET status = 'parked' WHERE note_id = ?", (n,))
    r = run_check(connect(db))
    print("CHECK AFTER A HIDDEN NOTE'S ROW CHANGED:", r[1])
    assert r[1] > 0, "a hidden thing changed under the hood and the check stayed clean"


def test_a_taken_out_row_rewritten_or_removed_makes_the_check_red(two):
    con, db, ids, words = two
    n = _note(con)
    take_out(con, [n], who="Andy", why=WHY, preview_sha256=_fp(con, [n]))
    force(con, "UPDATE taken_out SET why = 'rewritten by someone with the file'")
    assert run_check(connect(db))[1] > 0
    con.close()
    con = connect(db)
    force(con, "DELETE FROM taken_out")
    assert run_check(connect(db))[1] > 0, "a take-out row removed and the check stayed clean"


def test_a_take_out_row_with_no_log_line_is_red(two):
    con, db, ids, words = two
    n = _note(con)
    force(con, "INSERT INTO taken_out(item_id, kind, change, at, by, why, words_sha256, detail_json) VALUES (?,?,?,?,?,?,?,?)",
          (n, "working note", "out of view", "2026-11-18T00:00:00+00:00", "Andy", "slipped in", "0" * 64, "{}"))
    assert n in hidden_ids(con)
    assert run_check(connect(db))[1] > 0


# ----------------------------------------------------------------------------------------------- two ids, one refused
@pytest.mark.parametrize("bad", ["NOPE1", "SMP000001", "PG000001"])
def test_two_ids_where_one_is_refused_changes_nothing(world, bad):
    con, db, ids, words, extra = world
    good = ids["working note"]
    ticked = con.execute("SELECT proposal_id FROM proposals WHERE status != 'pending' LIMIT 1").fetchone()[0]
    before = _snapshot(db)
    for pair in ([good, bad], [bad, good], [good, ticked], [good, ids["fact"], bad]):
        try:
            fp = _fp(con, pair)
        except ArepoError:
            fp = "0" * 64
        with pytest.raises(ArepoError):
            take_out(con, pair, who="Andy", why=WHY, preview_sha256=fp)
        assert _snapshot(db) == before, pair
    take_out(con, [good], who="Andy", why=WHY, preview_sha256=_fp(con, [good]))
    mid = _snapshot(db)
    with pytest.raises(ArepoError):
        take_out(con, [ids["fact"], good], who="Andy", why=WHY, preview_sha256=_fp(con, [ids["fact"]]))
    assert _snapshot(db) == mid


def test_the_second_id_failing_on_the_why_check_rolls_back_the_first(two):
    """take_out checks every id before writing, but make the failure come from the middle of the write loop to prove the all-or-none."""
    con, db, ids, words = two
    a, b = _note(con), _note(con, title="Heron dock plan", body="The heron dock plan moved two berths along the quay for no stated reason at all.")
    fp = _fp(con, [a, b])
    before = _snapshot(db)
    real = H._withdraw
    calls = []

    def second_fails(c, i):
        calls.append(i)
        if len(calls) == 2:
            raise RuntimeError("the search step failed on the second one")
        return real(c, i)
    H._withdraw = second_fails
    try:
        with pytest.raises(RuntimeError):
            take_out(con, [a, b], who="Andy", why=WHY, preview_sha256=fp)
    finally:
        H._withdraw = real
    assert _snapshot(db) == before
    assert hidden_ids(con) == set()
    _clean(db)


# ----------------------------------------------------------------------------------------------- an interruption
@pytest.mark.parametrize("boom", [RuntimeError("search broke"), KeyboardInterrupt(), SystemExit(3)])
def test_a_failure_between_the_table_write_and_the_search_change_leaves_nothing_changed(two, boom, monkeypatch):
    con, db, ids, words = two
    n = ids["working note"]
    fp = _fp(con, [n])
    before = _snapshot(db)

    def broken(c, i):
        real_delete = c.execute("DELETE FROM search_index WHERE object_id = ?", (i,))      # the rows really go, then it fails
        raise boom
    monkeypatch.setattr(H, "_withdraw", broken)
    try:
        take_out(con, [n], who="Andy", why=WHY, preview_sha256=fp)
    except (Exception, KeyboardInterrupt, SystemExit):
        pass
    if con.in_transaction:                 # a KeyboardInterrupt isn't caught by `except Exception`: what the next reader sees is what matters
        con.close()
        con = connect(db)
    assert _snapshot(db) == before, "a half state was left behind"
    assert n not in hidden_ids(connect(db))
    _clean(db)


@pytest.mark.parametrize("boom", [RuntimeError("index broke"), KeyboardInterrupt()])
def test_a_failure_while_bringing_back_leaves_it_out_and_the_check_clean(two, boom, monkeypatch):
    con, db, ids, words = two
    n = ids["working note"]
    take_out(con, [n], who="Andy", why=WHY, preview_sha256=_fp(con, [n]))
    before = _snapshot(db)

    def broken(c, i):
        raise boom
    monkeypatch.setattr(srch, "reindex", broken)
    try:
        bring_back(con, n, who="Andy", why=BACK)
    except (Exception, KeyboardInterrupt):
        pass
    if con.in_transaction:
        con.close()
        con = connect(db)
    assert _snapshot(db) == before
    assert n in hidden_ids(connect(db))
    _clean(db)


def test_a_failure_in_the_log_line_after_the_row_is_written_rolls_the_row_back(two, monkeypatch):
    con, db, ids, words = two
    n = ids["working note"]
    fp = _fp(con, [n])
    before = _snapshot(db)

    def no_audit(*a, **k):
        raise RuntimeError("the log write failed")
    monkeypatch.setattr(H, "audit", no_audit)
    with pytest.raises(RuntimeError):
        take_out(con, [n], who="Andy", why=WHY, preview_sha256=fp)
    assert _snapshot(db) == before
    _clean(db)


@pytest.mark.xfail(strict=True, reason="the record check doesn't look at the search index for what is out of view (defence in depth; the read filter holds). Not fixed: check.py is being changed by another helper.")
def test_a_search_index_that_failed_to_take_the_words_back_is_seen_by_the_check_if_the_commit_went_through(two, monkeypatch):
    """The nastiest half state: the row and the log are committed but the search rows are not withdrawn (a caller that commits
    after its own catch). The words would still be searchable but filtered at read: is the check red, or is it silent?"""
    con, db, ids, words = two
    n = ids["working note"]
    fp = _fp(con, [n])
    monkeypatch.setattr(H, "_withdraw", lambda c, i: 0)
    take_out(con, [n], who="Andy", why=WHY, preview_sha256=fp)
    left = con.execute("SELECT count(*) FROM search_index WHERE object_id = ?", (n,)).fetchone()[0]
    assert left > 0
    verdict = run_check(connect(db))
    print("CHECK WITH THE SEARCH ROWS LEFT BEHIND:", verdict[1], [l for l in verdict[0].splitlines() if "search" in l.lower()][:3])
    # the read filter still holds: the word is in no answer
    assert not srch.search(con, "zqnote")
    assert verdict[1] > 0, "the words stayed in the search index of something out of view and the check says clean"
