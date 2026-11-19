"""R119 part 7 (E-tests, DESIGN 7.2 and 15): erase for good leaves nothing of an email's header line. Made-up data only.

The promise: everything the feature records can come out. Each test plants made-up words in an email's header line (its own Message-ID, a hop's
host name, a hop's address, Return-Path, an Authentication-Results line; see test_email_takeout.py), erases the email's document the
ordinary way (take-out, the preview, its fingerprint, erase), and then looks in the record file's bytes and in the log.
Nothing here changes erase.py, scrub.py or hidden.py: a test that fails shows a gap in them.
"""
import hashlib
import json
import os

import pytest

from arepo import erase, search
from arepo.check import run_check
from arepo.db import canonical, connect, placeholder_of, verify_audit
from arepo.emailheaders import build_line, key_of, line_sha
from email_world import make_email
from erase_helpers import WHY, blanked_lines, erase_now, hide, places, tables_naming
from test_email_takeout import (MailWorld, blocking, mail_world, raw_mail, search_hits, words_of)  # noqa: F401
from scrub_helpers import everywhere


def _gone(w, *tags):
    """Every planted word of these emails: how many places each is still in, in the record file's bytes and its journal files."""
    return {x: places(w.db, x) for t in tags for x in words_of(t).values() if places(w.db, x)}


def _erase_email(w, tags, originals_too=False):
    ids = [w.docs[t] for t in tags]
    originals = []
    if originals_too:
        for d in ids:
            hide(w.con, d)
        originals = [o["place"] for d in ids for o in erase.preview(w.con, [d])["items"][0]["originals"]]
    r = erase_now(w.con, ids, originals=originals, hidden_first=not originals_too)
    w.reopen()
    return r


def _clean(w):
    w.reopen()
    assert erase.problems(w.con) == []
    assert verify_audit(w.con)[1] is None
    assert blocking(w.con) == 0
    assert run_check(w.con, files=True)[1] == 0


def _row(con, seq):
    return tuple(con.execute("SELECT * FROM audit WHERE seq = ?", (seq,)).fetchone())


# (2) ------------------------------------------------------------------------------------------------ erase for good
def test_erase_leaves_none_of_the_headers_words_in_the_record_file_and_blanks_the_line(mail_world):
    w = mail_world()
    a = w.arrive("alpha")
    seq = w.line_of("alpha")                                      # the arrival's own line
    before = _row(w.con, seq)
    assert places(w.db, words_of("alpha")["mid"]) > 0 and places(w.db, words_of("alpha")["host"]) > 0   # the words are in the file to begin with
    assert all(places(w.db, x) for x in words_of("alpha").values()), {k: places(w.db, x) for k, x in words_of("alpha").items()}
    r = _erase_email(w, ["alpha"])
    # in ZERO places: the file's own bytes and every journal beside it
    assert _gone(w, "alpha") == {}
    # the line is blanked to the existing placeholder, same seq, same object id, same hash columns
    after = _row(w.con, seq)
    assert after[0] == before[0] and after[4] == a == before[4] and after[3] == "email-headers"
    assert after[5] == canonical({"taken out": r["take_out_line"]}) and placeholder_of(after[5]) == r["take_out_line"]
    assert [after[i] for i in (1, 2, 3, 4, 6, 7)] == [before[i] for i in (1, 2, 3, 4, 6, 7)]
    assert seq in {x["seq"] for x in blanked_lines(w.con)}
    # the search row is gone, and a rebuild does not bring the document back
    assert search_hits(w.con, a) == 0
    search.rebuild(w.con)
    w.con.commit()
    assert search_hits(w.con, a) == 0 and _gone(w, "alpha") == {}
    assert tables_naming(w.con, a) == []
    _clean(w)


# (3) ----------------------------------------------------------------------------------------------- two header lines
def test_an_email_with_two_header_lines_has_both_blanked(mail_world):
    w = mail_world()
    # an older line (the arrival's own), and a newer one as after a re-run of the backfill that does not keep addresses: both are read from
    # the same kept original, so both are good lines; only the older one holds the hop's address
    a = w.arrive("alpha", extra_hops=[("zqoldfrom.example.org", "zqoldby.example.net", "198.51.100.91")])
    s1 = w.line_of("alpha")
    s2 = w.headers("alpha", line=build_line(w.raw["alpha"], source="backfill", keep_addresses=False))
    assert s1 < s2 and len(w.line_rows(a)) == 2
    extra = ["zqoldfrom", "zqoldby", "198.51.100.91"]
    assert all(places(w.db, x) for x in extra)
    assert "198.51.100.91" not in w.con.execute("SELECT detail_json FROM audit WHERE seq = ?", (s2,)).fetchone()[0]    # only the older line holds it
    r = _erase_email(w, ["alpha"])
    assert _gone(w, "alpha") == {} and [x for x in extra if places(w.db, x)] == []
    blanked = {x["seq"] for x in blanked_lines(w.con)}
    assert {s1, s2} <= blanked
    for s in (s1, s2):
        row = _row(w.con, s)
        assert row[4] == a and row[5] == canonical({"taken out": r["take_out_line"]})
    _clean(w)


# (5) ---------------------------------------------------------------------------------------------------- the preview
def test_the_erase_preview_counts_the_header_lines_it_will_blank(mail_world):
    w = mail_world()
    a = w.arrive("alpha", no_line=True)                       # no line yet: the preview's counts start from none
    hide(w.con, a)
    p0 = erase.preview(w.con, [a])
    base = p0["items"][0]["log_lines"]
    w.headers("alpha")
    p1 = erase.preview(w.con, [a])
    assert p1["items"][0]["log_lines"] == base + 1 and p1["items"][0]["searchable_rows"] == p0["items"][0]["searchable_rows"] + 1
    w.headers("alpha", source="backfill")
    p2 = erase.preview(w.con, [a])
    assert p2["items"][0]["log_lines"] == base + 2
    assert len({p0["preview_sha256"], p1["preview_sha256"], p2["preview_sha256"]}) == 3        # the fingerprint covers them
    # nothing understated: the number the preview gave is the number of lines the erase blanked
    r = erase.erase(w.con, [a], who="Andy", why=WHY, preview_sha256=p2["preview_sha256"])
    assert r["blanked_lines"] == p2["items"][0]["log_lines"] + sum(p2["other_log_lines"].values())
    w.reopen()
    assert places(w.db, words_of("alpha")["mid"]) == 0
    _clean(w)


# (4) ---------------------------------------------------------------------------------------- a reply holds a stamp
def test_a_reply_keeps_its_line_and_its_stamp_and_the_erased_ids_words_are_nowhere(mail_world):
    w = mail_world()
    a, b = w.arrive("alpha"), w.arrive("bravo", answers="alpha")
    sb = w.line_of("bravo")
    stamp = key_of(f"<{words_of('alpha')['mid']}@example.org>")
    line_b = json.loads(w.con.execute("SELECT detail_json FROM audit WHERE seq = ?", (sb,)).fetchone()[0])
    assert line_b["answers"] == [stamp] and line_b["thread"] == [stamp]          # B names A by its stamp only
    assert words_of("alpha")["mid"] not in json.dumps(line_b).lower()
    # before the erase, A's id words are in A's own places only (the record never put them anywhere else)
    mid_a = words_of("alpha")["mid"]
    in_a_places = places(w.db, mid_a)
    assert in_a_places > 0
    b_rows_before = _row(w.con, sb)
    _erase_email(w, ["alpha"])
    assert places(w.db, mid_a) == 0 and _gone(w, "alpha") == {}
    # B's line is untouched, byte for byte, and still carries the stamp
    assert _row(w.con, sb) == b_rows_before
    assert json.loads(w.con.execute("SELECT detail_json FROM audit WHERE seq = ?", (sb,)).fetchone()[0])["answers"] == [stamp]
    # the stamp turns into nothing: A's id is in no table, no log line, no search row; and B's words are all still there
    for t in ("mid", "host", "frm", "ret", "auth", "ip"):
        assert places(w.db, words_of("bravo")[t]) > 0
    assert w.con.execute("SELECT count(*) FROM audit WHERE lower(detail_json) LIKE ? OR lower(object_id) LIKE ?", (f"%{mid_a}%",) * 2).fetchone()[0] == 0
    assert w.con.execute("SELECT count(*) FROM search_index WHERE lower(text) LIKE ? OR lower(title) LIKE ?", (f"%{mid_a}%",) * 2).fetchone()[0] == 0
    _clean(w)


def test_KNOWN_LIMIT_not_a_pass_the_replys_own_kept_original_file_still_holds_the_erased_ids_words(mail_world):
    """DESIGN 16 item 4 and section 19: erasing A erases A's own file, not B's file (a different email, kept whole). B's kept original still
    names A's id as words, and no record tool removes it. This test DOCUMENTS that limit; it does not show the promise is kept for files.
    If a later change removes the limit, this test fails on purpose and is to be rewritten."""
    w = mail_world()
    a, b = w.arrive("alpha"), w.arrive("bravo", answers="alpha")
    mid_a = words_of("alpha")["mid"]
    _erase_email(w, ["alpha"], originals_too=True)          # A's page and A's own original go
    assert places(w.db, mid_a) == 0                         # the record holds none of it...
    # ...and the files in the case folder: exactly one, B's own kept original. (Backups are not files of the case: erase never touches a backup,
    # the scrub does, and test_email_scrub.py proves that; the erase's own "before" backup holds the words by design.)
    left = [f for f in everywhere(w.root, mid_a) if not f.startswith("Backups/")]
    assert left == [w.eml["bravo"]], left
    assert not os.path.exists(os.path.join(w.root, w.eml["alpha"]))


# (8) --------------------------------------------------------------------------------------------- a five-email thread
def test_erasing_one_email_of_a_thread_of_five_leaves_the_other_four_lines_byte_for_byte(mail_world):
    w = mail_world()
    order = ["alpha", "bravo", "charlie", "delta", "echo"]
    prev = None
    seqs = {}
    for t in order:
        w.arrive(t, answers=prev)
        seqs[t] = w.line_of(t)
        prev = t
    others = [t for t in order if t != "charlie"]
    rows_before = {t: _row(w.con, seqs[t]) for t in others}
    every_row = {t: [tuple(r) for r in w.con.execute("SELECT * FROM audit WHERE object_id = ? ORDER BY seq", (w.docs[t],))] for t in others}
    r = _erase_email(w, ["charlie"])
    assert _gone(w, "charlie") == {}
    assert _row(w.con, seqs["charlie"])[5] == canonical({"taken out": r["take_out_line"]})
    for t in others:
        assert _row(w.con, seqs[t]) == rows_before[t], t
        assert [tuple(x) for x in w.con.execute("SELECT * FROM audit WHERE object_id = ? ORDER BY seq", (w.docs[t],))] == every_row[t], t
        for word in words_of(t).values():
            assert places(w.db, word) > 0, word                 # their words are all still there, in their own lines
        assert search_hits(w.con, w.docs[t]) == 1
    assert {x["seq"] for x in blanked_lines(w.con)} >= {seqs["charlie"]}
    assert not {seqs[t] for t in others} & {x["seq"] for x in blanked_lines(w.con)}
    # delta answers the erased charlie: its line carries the stamp and nothing else of charlie
    assert json.loads(w.con.execute("SELECT detail_json FROM audit WHERE seq = ?", (seqs["delta"],)).fetchone()[0])["answers"] == [
        key_of(f"<{words_of('charlie')['mid']}@example.org>")]
    _clean(w)


# (9) -------------------------------------------------------------------------------------------------------- hostile
def test_hostile_lines_naming_an_id_as_a_word_or_lookalikes_or_the_placeholder_text_do_not_confuse_the_erase(mail_world):
    w = mail_world()
    x = w.arrive("alpha")
    # bravo: a header whose Return-Path holds alpha's document id as a WORD. charlie: look-alikes that are not that word.
    # Both come in by the real arrival, whose own line holds those Return-Paths.
    c = w.arrive("bravo", ret=f"<{x}@example.org>")
    d = w.arrive("charlie", ret=f"<x{x}@example.org> <{x}9@example.org> <{x[:-1]}@example.org>")
    p = w.arrive("delta", no_line=True)                           # delta's only line is the hand-made one below
    sc, sd = w.line_of("bravo"), w.line_of("charlie")
    # delta: values that hold the placeholder text itself (and a second copy of it inside another value)
    ph = '{"taken out": 7}'
    from arepo.emailheaders import build_line
    line = build_line(w.raw["delta"], source="intake")          # a good line, then the placeholder text put into two values by hand
    line["return_path"] = f"<zqretdelta@example.org> {ph}"
    line["hops"][0]["text"] = f"{line['hops'][0]['text'][:300]} {ph}"          # (kept under the 400-character cap)
    line["parser"] += 1                                                          # "made by another version of the reader": the check's re-read only notes it
    line["sha256"] = line_sha(line)                                              # a GOOD line: its own fingerprint fits what it now holds
    sp = w.headers("delta", line=line)
    stored = json.loads(w.con.execute("SELECT detail_json FROM audit WHERE seq = ?", (sp,)).fetchone()[0])
    assert ph in stored["return_path"] and ph in stored["hops"][0]["text"]       # the text really is in the stored line
    assert placeholder_of(w.con.execute("SELECT detail_json FROM audit WHERE seq = ?", (sp,)).fetchone()[0]) is None
    keep = {s: _row(w.con, s) for s in (sd, sp)}
    hide(w.con, x)
    own = {r["seq"] for r in w.con.execute("SELECT seq FROM audit WHERE object_id = ? AND action NOT IN ('take-out', 'bring-back')", (x,))}
    p0 = erase.preview(w.con, [x])
    assert p0["other_log_lines"] == {c: 1}                                     # the preview names exactly the one other line it will blank
    r = erase.erase(w.con, [x], who="Andy", why=WHY, preview_sha256=p0["preview_sha256"])
    w.reopen()
    # exactly the erased email's own lines, and the one line that holds its id as a word, were blanked: nothing extra
    assert {y["seq"] for y in blanked_lines(w.con)} == own | {sc}
    assert r["blanked_lines"] == len(own) + 1
    # the look-alikes and the placeholder text were left alone, byte for byte, and are still not mistaken for blanked lines
    for s, row in keep.items():
        assert _row(w.con, s) == row
        assert placeholder_of(row[5]) is None
    assert {y for _, o, dd in erase.audit_details(w.con, ["email-headers"]) for y in [o]} >= {d, p}
    # nothing left: alpha's words and the line that named its id are gone from the file
    assert _gone(w, "alpha") == {}
    # bravo itself was not erased: its own arrive line (and my stand-in search row) legitimately keep its Message-ID, host and address words;
    # what must be gone is what only the blanked header line held (the Return-Path), and the line itself is the placeholder
    assert places(w.db, words_of("bravo")["ret"]) == 0
    assert placeholder_of(_row(w.con, sc)[5]) == r["take_out_line"] and _row(w.con, sc)[4] == c
    _clean(w)
    # the line with the placeholder text inside its values is itself erased properly later: blanked to the real placeholder, words gone
    r2 = erase_now(w.con, [p])
    w.reopen()
    assert _row(w.con, sp)[5] == canonical({"taken out": r2["take_out_line"]})
    assert _gone(w, "delta") == {}
    assert _row(w.con, sd) == keep[sd]
    _clean(w)


def test_a_header_line_naming_an_erased_id_as_a_word_is_blanked_whole_and_the_real_backfill_does_not_write_it_back(mail_world):
    """What another email is left with when ITS header line held the erased document's id as a word (DESIGN 7.2 blanks by object id OR by
    the erased id appearing as a word). It keeps no header line (blanked whole; only the line's own sha256 is carried). Before part 8 a
    backfill run wrote a NEW line from the kept original, which held the id as a word again, and nothing noticed (this test used to pin
    that as a finding). Now the backfill's planner counts such a document as `header_removed` and never writes for it: through the
    real preview and the real run, no new line, the erased id in no line, the check and `erase.problems` clean."""
    from arepo import emailbackfill, emailreads
    w = mail_world()
    x = w.arrive("alpha")
    c = w.arrive("bravo", ret=f"<{x}@example.org>")
    sc = w.line_of("bravo")
    w.settle("alpha", "bravo")
    _erase_email(w, ["alpha"])
    assert placeholder_of(_row(w.con, sc)[5]) is not None                       # bravo's line is blanked whole
    left = [d for _, o, d in erase.audit_details(w.con, ["email-headers"]) if o == c]       # what the record still reads as bravo's line
    # not nothing: a line blanked because it only NAMES an erased id carries its own `sha256` key on (erase.CARRY), so audit_details yields
    # {"sha256": ...} for it, where an own-blanked line yields nothing. A reader of these lines (part 5's check C1) must not take that for a bad line.
    assert len(left) == 1 and set(left[0]) == {"sha256"} and len(left[0]["sha256"]) == 64
    _clean(w)                                                                   # and nothing complains
    lines = w.con.execute("SELECT count(*) FROM audit WHERE action = 'email-headers'").fetchone()[0]
    pre = emailbackfill.preview(w.con)
    assert pre["would_record"] == 0 and pre["skipped"]["header_removed"] == 1 and pre["ids"]["header_removed"] == [c]
    run = emailbackfill.run(w.con, who="Hermes", index=emailreads.index_line)
    assert run["recorded"] == 0 and run["failed"] == 0 and run["skipped"]["header_removed"] == 1
    assert w.con.execute("SELECT count(*) FROM audit WHERE action = 'email-headers'").fetchone()[0] == lines
    assert w.con.execute("SELECT count(*) FROM audit WHERE action = 'email-headers' AND detail_json LIKE ?", (f"%{x}%",)).fetchone()[0] == 0
    assert erase.problems(w.con) == [] and blocking(w.con) == 0
    _clean(w)
