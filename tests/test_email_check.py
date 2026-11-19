"""R119 part 5: what the record check says about email header lines (DESIGN section 10, C1 to C7). Made-up data only.

A problem turns the check red; a note does not. Every message carries ids (DOC0007), rule tags and counts, never a header's
words. Real arrivals (with a stand-in PDF maker) make the documents; the header lines are put in with the code's own log
function `audit` and part 1's `build_line`, then broken in exactly one way.
"""
import json
import re
from pathlib import Path
from unittest import mock

import pytest

from arepo import arrivals
from arepo.arrivals import arrive
from arepo.db import audit, connect
from arepo.emailcheck import check_email_headers
from arepo.emailheaders import LINE_CAP, line_sha
from email_world import auth_results, make_email, mid, ordinary, received, reply_chain

TAG = re.compile(r"\b(C[1-7])\b")
MARK = "zqheaderwordzq"          # a made-up word that must never come out of the check


@pytest.fixture
def stand_in(monkeypatch):
    monkeypatch.setattr(arrivals, "page_to_pdf", lambda markup, name: (b"%PDF-1.4 made up " + markup.encode("utf-8"), "test converter"))


@pytest.fixture
def world(lanes_db, stand_in):
    return World(lanes_db)


class World:
    """A made-up case; each email goes in by the real arrival, so its documents and arrive line are the real ones."""

    def __init__(self, db):
        self.db, self.case = db, Path(db).parent
        self.con = connect(db)
        self.docs, self.raws = {}, {}

    def arrive(self, n, raw=None, name=None, no_line=False):
        """no_line=True: the reader is made to fail, so the arrival answers "not recorded" and the email has no line (one from before the feature)."""
        raw = raw if raw is not None else ordinary(n)
        name = name or f"mail{n}.eml"
        p = self.case / "Inbox" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(raw)
        if no_line:
            with mock.patch.object(arrivals, "_header_line", lambda b: (None, "header_unreadable")):
                res = arrive(self.con, f"Inbox/{name}", who="Hermes", source="made up")
            assert res["headers"] == "not recorded"
        else:
            res = arrive(self.con, f"Inbox/{name}", who="Hermes", source="made up")
            assert res["headers"] == "recorded"
        doc = res["in_tray"][0]["doc_id"]
        self.docs[n], self.raws[n] = doc, raw
        return doc

    def line(self, n, **kw):
        from arepo.emailheaders import build_line
        return build_line(self.raws[n], **kw)

    def put(self, n_or_doc, line):
        """Write a header line with the code's own log function."""
        doc = self.docs.get(n_or_doc, n_or_doc)
        audit(self.con, "Hermes", "email-headers", doc, line)
        self.con.commit()
        return doc

    def email(self, n=1, raw=None):
        """An email that arrived and has its right header line (the arrival's own)."""
        return self.arrive(n, raw)

    def check(self, files=True):
        return check_email_headers(self.con, files=files)

    def eml(self, n):
        return self.case / "Inbox" / f"mail{n}.eml"


def refinger(line):
    """Make the line's own fingerprint fit its (changed) values again, so only the rule under test is broken."""
    line["sha256"] = line_sha(line)
    return line


def tags(result):
    return {t for p in result["problems"] for t in TAG.findall(p.split(" · ")[1])}


def everything(result):
    return json.dumps(result, ensure_ascii=False)


# ---------------------------------------------------------------------------------------------------------- the clean cases
def test_a_clean_record_with_header_lines_passes(world):
    for n in (1, 2, 3):
        world.email(n)
    for files in (True, False):
        r = world.check(files=files)
        assert r["problems"] == [], r
    assert r["counts"]["with_lines"] == 3 and r["counts"]["without_lines"] == 0


def test_a_reply_chain_with_stamps_passes(world):
    for k, raw in enumerate(reply_chain(5), 1):
        world.arrive(k, raw)
    assert world.check()["problems"] == []


def test_a_record_with_no_email_at_all_passes_with_no_note(world):
    r = world.check()
    assert r["problems"] == [] and r["notes"] == [] and r["counts"]["with_lines"] == 0


def test_an_email_with_no_header_line_is_a_note_with_a_count_not_a_problem(world):
    world.email(1)
    world.arrive(2, no_line=True)
    world.arrive(3, no_line=True)
    r = world.check()
    assert r["problems"] == []
    assert r["counts"]["without_lines"] == 2 and r["counts"]["with_lines"] == 1
    assert any("2" in n and "no header line" in n for n in r["notes"]), r["notes"]


def test_a_blanked_line_after_an_erase_for_good_is_fine_and_not_reported(world):
    from arepo.movein import move_in
    from erase_helpers import blanked_lines, erase_now
    move_in(world.con, who="Andy")
    keep, gone = world.email(1), world.email(2)
    erase_now(world.con, [gone])
    world.con.commit()
    assert any(r["object_id"] == gone for r in blanked_lines(world.con)), "the header line was not blanked by the existing erase"
    r = world.check()
    assert r["problems"] == [], r
    assert gone not in everything(r)
    assert r["counts"]["with_lines"] == 1 and r["counts"]["without_lines"] == 0


# ---------------------------------------------------------------------------------------------------- each rule, shown red
def _c1_missing_key(w):
    line = w.line(1)
    del line["hops_n"]
    return refinger(line)


def _c1_version(w):
    line = w.line(1)
    line["v"] = 2
    return refinger(line)


def _c1_hops_kept_not_the_length(w):
    line = w.line(1)
    line["hops_kept"] = len(line["hops"]) + 3
    return refinger(line)


def _c1_hops_kept_over_hops_n(w):
    line = w.line(1)
    line["hops_n"] = 1
    line["hops_kept"] = len(line["hops"])
    return refinger(line)


def _c1_wrong_type(w):
    line = w.line(1)
    line["thread_n"] = "two"
    return refinger(line)


def _c1_cap_passed(w):
    line = w.line(1)
    line["return_path"] = "x" * 400
    return refinger(line)


def _c1_control_character(w):
    line = w.line(1)
    line["return_path"] = "<a@example.org>\x07 " + MARK
    return refinger(line)


def _c1_line_over_the_size_cap(w):
    line = w.line(1)
    line["hops"] = [dict(line["hops"][0], i=i, text="y" * 400) for i in range(40)]
    line["hops_n"] = line["hops_kept"] = 40
    return refinger(line)


def _c1_thread_stamp_not_a_sha256(w):
    line = w.line(1)
    line["thread"] = ["abc123"]
    line["thread_n"] = 1
    return refinger(line)


def _c1_thread_stamp_uppercase_or_short(w):
    line = w.line(1)
    line["answers"] = ["A" * 63]
    line["answers_n"] = 1
    return refinger(line)


def _c1_in_reply_to_id_as_words(w):
    line = w.line(1)
    line["answers"] = ["<parent@example.org>"]
    line["answers_n"] = 1
    return refinger(line)


def _c1_references_id_as_words(w):
    line = w.line(1)
    line["thread"] = ["<root@example.org>", "<parent@example.org>"]
    line["thread_n"] = 2
    return refinger(line)


def _c1_other_message_id_as_words(w):
    line = w.line(1)
    line["message_id_other"] = ["<second@example.org>"]
    return refinger(line)


def _c2_key_not_the_hash_of_the_id(w):
    line = w.line(1)
    line["message_id_key"] = "0" * 64
    return refinger(line)


def _c2_key_with_no_id(w):
    line = w.line(1)
    line["message_id"] = None
    return refinger(line)


def _c2_own_fingerprint_does_not_match(w):
    line = w.line(1)
    line["return_path"] = "<changed@example.org>"          # a value changed, the line's own fingerprint left as it was
    return line


def _c2_own_fingerprint_missing_digits(w):
    line = w.line(1)
    line["sha256"] = line["sha256"][:-1] + ("0" if line["sha256"][-1] != "0" else "1")
    return line


def _c4_eml_fingerprint_is_not_the_arrivals(w):
    line = w.line(1)
    line["eml_sha256"] = "1" * 64
    return refinger(line)


RED = [
    pytest.param(_c1_missing_key, "C1", id="C1-a-required-key-is-missing"),
    pytest.param(_c1_version, "C1", id="C1-version-is-not-1"),
    pytest.param(_c1_hops_kept_not_the_length, "C1", id="C1-hops_kept-is-not-the-list-length"),
    pytest.param(_c1_hops_kept_over_hops_n, "C1", id="C1-hops_kept-is-more-than-hops_n"),
    pytest.param(_c1_wrong_type, "C1", id="C1-a-value-of-the-wrong-type"),
    pytest.param(_c1_cap_passed, "C1", id="C1-a-cap-is-passed"),
    pytest.param(_c1_control_character, "C1", id="C1-a-value-holds-a-control-character"),
    pytest.param(_c1_line_over_the_size_cap, "C1", id="C1-the-line-is-over-16-KiB"),
    pytest.param(_c1_thread_stamp_not_a_sha256, "C1", id="C1-a-thread-stamp-is-not-a-sha256"),
    pytest.param(_c1_thread_stamp_uppercase_or_short, "C1", id="C1-an-answers-stamp-is-63-characters-upper-case"),
    pytest.param(_c1_in_reply_to_id_as_words, "C1", id="C1-an-In-Reply-To-id-is-held-as-words"),
    pytest.param(_c1_references_id_as_words, "C1", id="C1-References-ids-are-held-as-words"),
    pytest.param(_c1_other_message_id_as_words, "C1", id="C1-a-second-Message-ID-is-held-as-words"),
    pytest.param(_c2_key_not_the_hash_of_the_id, "C2", id="C2-the-key-is-not-the-hash-of-the-id"),
    pytest.param(_c2_key_with_no_id, "C2", id="C2-a-key-with-no-id"),
    pytest.param(_c2_own_fingerprint_does_not_match, "C2", id="C2-the-lines-own-fingerprint-does-not-match-its-contents"),
    pytest.param(_c2_own_fingerprint_missing_digits, "C2", id="C2-the-lines-own-fingerprint-is-another-fingerprint"),
    pytest.param(_c4_eml_fingerprint_is_not_the_arrivals, "C4", id="C4-the-eml-fingerprint-is-not-the-one-the-arrival-logged"),
]


@pytest.mark.parametrize("make, rule", RED)
def test_a_line_that_breaks_one_rule_turns_the_check_red_for_that_rule_only(world, make, rule):
    doc = world.arrive(1, no_line=True)                         # its only line is the broken one
    world.put(1, make(world))
    world.email(2)                                              # a good neighbour, which must not be named
    r = world.check(files=False)
    assert r["problems"], f"{rule} not shown red"
    assert tags(r) == {rule}, r["problems"]
    assert all(p.startswith(doc) for p in r["problems"]), r["problems"]
    assert world.docs[2] not in everything(r)
    assert MARK not in everything(r)


def test_c3_a_header_line_on_a_pdf_that_is_not_an_email_page(world):
    p = world.case / "Inbox" / "plain.pdf"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"%PDF-1.4 made up, one")
    res = arrive(world.con, "Inbox/plain.pdf", who="Hermes", source="made up")
    pdf_doc = res["in_tray"][0]["doc_id"]
    world.arrive(1)
    world.put(pdf_doc, world.line(1))
    r = world.check(files=False)
    assert tags(r) == {"C3"} and all(x.startswith(pdf_doc) for x in r["problems"]), r["problems"]


def test_c3_a_header_line_on_an_attachment_of_an_email_is_not_on_an_email_page(world):
    from email.message import EmailMessage
    m = EmailMessage()
    m["From"], m["To"], m["Date"], m["Subject"], m["Message-ID"] = "a <a@example.org>", "b@example.net", "Tue, 17 Nov 2026 09:59:50 +1000", "with a note", mid(9)
    m.set_content("see the note")
    m.add_attachment(b"Notes about the boiler.\n", maintype="text", subtype="plain", filename="notes.txt")
    raw = bytes(m)
    page = world.arrive(9, raw)
    res_docs = [r[0] for r in world.con.execute("SELECT doc_id FROM documents ORDER BY doc_id")]
    att = [d for d in res_docs if d != page and "notes" in world.con.execute("SELECT file_name FROM documents WHERE doc_id=?", (d,)).fetchone()[0].lower()]
    assert att, "the made-up email did not make an attachment document"
    world.put(page, world.line(9))
    world.put(att[0], world.line(9))
    r = world.check(files=False)
    assert tags(r) == {"C3"} and all(x.startswith(att[0]) for x in r["problems"]), r["problems"]


def test_c3_a_header_line_for_a_document_that_is_not_in_the_record(world):
    world.email(1)
    world.put("DOC9999", world.line(1))
    r = world.check(files=False)
    assert tags(r) == {"C3"} and r["problems"][0].startswith("DOC9999"), r["problems"]


def test_c3_a_document_whose_row_was_removed_behind_arepos_back(world):
    doc = world.email(1)
    world.con.execute("DROP TRIGGER documents_no_delete")          # the record refuses this; behind its back it is done anyway
    world.con.execute("DELETE FROM documents WHERE doc_id = ?", (doc,))
    world.con.commit()
    r = world.check(files=False)
    assert tags(r) == {"C3"} and r["problems"][0].startswith(doc), r["problems"]


def test_c6_two_lines_for_one_document_that_name_different_eml_fingerprints(world):
    doc = world.email(1)
    other = world.line(1)
    other["eml_sha256"] = "2" * 64
    world.put(1, refinger(other))                    # the latest line is wrong for C4 as well; C6 is the one that names the pair
    world.put(1, world.line(1))                      # a later, right line supersedes it
    r = world.check(files=False)
    assert "C6" in tags(r) and all(x.startswith(doc) for x in r["problems"]), r["problems"]
    assert tags(r) == {"C6"}, r["problems"]


def test_two_lines_for_one_document_with_the_same_fingerprint_are_fine_and_the_latest_is_read(world):
    world.email(1)
    world.put(1, world.line(1, source="backfill"))
    r = world.check(files=False)
    assert r["problems"] == [] and r["counts"]["with_lines"] == 1


def test_the_latest_line_is_the_one_checked(world):
    world.arrive(1)
    bad = world.line(1)
    bad["message_id_key"] = "0" * 64
    world.put(1, refinger(bad))
    world.put(1, world.line(1))
    assert world.check(files=False)["problems"] == []


# ------------------------------------------------------------------------------------------------------ C7: counts, no words
def test_c7_counts_are_given_for_with_without_ambiguous_loops_cut_and_out_of_view(world):
    # two emails sharing one Message-ID (ambiguous), a pair that answer each other (a loop), one cut line, one with no line
    a = ordinary(1)
    b = ordinary(2, answers=3)
    c = ordinary(3, answers=2)
    d = ordinary(4, extra_x="y")
    d = d.replace(b"Message-ID: <m4@example.org>", b"Message-ID: <m1@example.org>")
    cut = make_email([("Message-ID", mid(5)), ("From", "a@example.org"), ("Date", "Tue, 17 Nov 2026 09:59:50 +1000")]
                     + [("Received", received(frm=f"h{i}.example.org", by=f"h{i + 1}.example.net")) for i in range(60)])
    for n, raw in ((1, a), (2, b), (3, c), (4, d), (5, cut)):
        world.arrive(n, raw)
    world.arrive(6, no_line=True)
    r = world.check(files=False)
    assert r["problems"] == [], r["problems"]
    k = r["counts"]
    assert (k["with_lines"], k["without_lines"], k["ambiguous_ids"], k["loops"], k["cut_lines"]) == (5, 1, 1, 2, 1), k
    assert any("no header line" in n for n in r["notes"])


def test_c7_an_email_out_of_view_is_counted_and_never_named_or_read(world):
    from erase_helpers import hide
    from arepo.movein import move_in
    move_in(world.con, who="Andy")
    word_mail = make_email([("Message-ID", mid(1)), ("From", "a@example.org"), ("Date", "Tue, 17 Nov 2026 09:59:50 +1000"),
                          ("Return-Path", f"<{MARK}@example.org>"), ("Received", received(frm=f"{MARK}.example.org"))])
    hidden = world.arrive(1, word_mail)
    world.put(1, world.line(1))
    world.email(2)
    hide(world.con, hidden)
    r = world.check()
    assert r["problems"] == []
    assert r["counts"]["out_of_view"] == 1
    assert hidden not in everything(r) and MARK not in everything(r)


# ------------------------------------------------------------------------------------------------ C5: read the original again
def _tampered(w, n=1, parser=None):
    """A line whose values were changed and whose own fingerprint was made to fit again: only the kept original can show it."""
    line = w.line(n)
    line["return_path"] = "<somebody-else@example.org>"
    if parser is not None:
        line["parser"] = parser
    return refinger(line)


def test_c5_a_line_that_is_not_what_the_kept_original_gives_is_red_with_files_on_only(world):
    doc = world.arrive(1)
    world.put(1, _tampered(world))
    off = world.check(files=False)
    assert off["problems"] == [] and off["counts"]["reread"] == 0
    on = world.check(files=True)
    assert tags(on) == {"C5"} and on["problems"][0].startswith(doc), on["problems"]
    assert on["counts"]["reread"] == 1


def test_c5_in_another_parser_version_it_is_a_note_not_a_problem(world):
    from arepo.emailheaders import PARSER
    world.arrive(1)
    world.put(1, _tampered(world, parser=PARSER + 1))
    r = world.check(files=True)
    assert r["problems"] == [], r["problems"]
    assert any("C5" in n and "another version" in n for n in r["notes"]), r["notes"]


def test_c5_a_clean_line_is_read_again_and_agrees_with_and_without_addresses(world):
    world.arrive(1)
    world.put(1, world.line(1, keep_addresses=False))
    world.email(2)
    r = world.check(files=True)
    assert r["problems"] == [] and r["counts"]["reread"] == 2, r


def test_c5_a_kept_original_that_was_replaced_is_not_a_new_complaint_here(world):
    world.email(1)
    world.eml(1).write_bytes(ordinary(77))              # another email under the same name: the existing file check owns this
    r = world.check(files=True)
    assert r["problems"] == [] and r["counts"]["not_reread"] == 1 and r["counts"]["reread"] == 0, r


def test_c5_a_kept_original_that_is_gone_is_not_a_new_complaint_here(world):
    world.email(1)
    world.eml(1).unlink()
    r = world.check(files=True)
    assert r["problems"] == [] and r["counts"]["not_reread"] == 1, r


# ------------------------------------------------------------------------ which files the check opens (only C5's, only files=True)
class OpenLog:
    def __init__(self, monkeypatch):
        import builtins
        self.paths, real = [], builtins.open

        def spy(file, *a, **k):
            self.paths.append(str(file))
            return real(file, *a, **k)

        monkeypatch.setattr(builtins, "open", spy)


def test_with_files_off_the_check_opens_no_file_at_all(world, monkeypatch):
    for n in (1, 2, 3):
        world.email(n)
    spy = OpenLog(monkeypatch)
    world.check(files=False)
    assert spy.paths == []


def test_with_files_on_it_opens_only_each_lines_own_kept_original_once(world, monkeypatch):
    for n in (1, 2, 3):
        world.email(n)
    world.arrive(4, no_line=True)                         # an email with no line: its original is not opened
    spy = OpenLog(monkeypatch)
    world.check(files=True)
    assert sorted(spy.paths) == sorted(str(world.eml(n)) for n in (1, 2, 3)), spy.paths


def test_an_email_out_of_view_has_its_original_left_unopened(world, monkeypatch):
    from erase_helpers import hide
    from arepo.movein import move_in
    move_in(world.con, who="Andy")
    gone = world.email(1)
    world.email(2)
    hide(world.con, gone)
    spy = OpenLog(monkeypatch)
    r = world.check(files=True)
    assert spy.paths == [str(world.eml(2))] and r["problems"] == [], (spy.paths, r)


# ------------------------------------------------------------------------------------------------------------------ privacy
def _marked_mail(n, word=MARK):
    return make_email([("Received", received(frm=f"{word}.example.org", by=f"{word}.example.net")),
                       ("Authentication-Results", auth_results(by=f"{word}.example.net")),
                       ("Return-Path", f"<{word}@example.org>"), ("From", "a@example.org"), ("Date", "Tue, 17 Nov 2026 09:59:50 +1000"),
                       ("Message-ID", f"<{word}-{n}@example.org>"), ("In-Reply-To", f"<{word}-parent@example.org>"),
                       ("References", f"<{word}-root@example.org> <{word}-parent@example.org>")])


def _marked_breaks():
    """Lines broken in many ways, each with the marker word in the broken place, in a value or a field name."""
    def mk(w, f):
        line = w.line(1)
        f(line)
        return refinger(line)

    def words_in_answers(l): l.update(answers=[f"<{MARK}-parent@example.org>"], answers_n=1)
    def words_in_thread(l): l.update(thread=[f"<{MARK}-root@example.org>", f"<{MARK}-parent@example.org>"], thread_n=2)
    def control(l): l.update(return_path=f"<{MARK}@example.org>\x01")
    def odd_key(l): l[f"{MARK}_extra"] = f"{MARK} value"
    def odd_hop_key(l): l["hops"][0][f"{MARK}_extra"] = MARK
    def not_hop(l): l["hops"] = [f"{MARK}"]
    def key_of_other(l): l["message_id_key"] = MARK
    def too_long(l): l["return_path"] = MARK * 100
    def wrong_flag(l): l["flags"] = [MARK]
    def wrong_type(l): l["answers_n"] = MARK
    def wrong_source(l): l["source"] = MARK.upper()
    return [lambda w, f=f: mk(w, f) for f in (words_in_answers, words_in_thread, control, odd_key, odd_hop_key, not_hop, key_of_other, too_long,
                                              wrong_flag, wrong_type, wrong_source)]


def test_no_message_of_the_check_carries_a_headers_words_even_when_the_line_is_broken(world, capsys, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    for i, make in enumerate(_marked_breaks(), 1):
        world.arrive(i, _marked_mail(i))
        world.put(i, make_bad(world, i, make))
    r = world.check(files=True)
    assert len(r["problems"]) >= len(_marked_breaks()) - 2, r["problems"]
    assert MARK not in everything(r)
    out = capsys.readouterr()
    assert MARK not in out.out + out.err and MARK not in caplog.text
    assert all(p.startswith("DOC") for p in r["problems"])


def make_bad(world, n, make):
    line = world.line(n)
    marker_world = type("W", (), {"line": lambda self, k: line})()
    return make(marker_world)


def test_the_marker_is_in_the_good_lines_and_still_nowhere_in_the_check(world):
    for i in range(1, 4):
        world.arrive(i, _marked_mail(i))
        world.put(i, world.line(i))
        assert MARK in json.dumps(world.line(i))             # the words are in the line (as they should be) ...
    r = world.check(files=True)
    assert r["problems"] == [] and MARK not in everything(r)            # ... and not in anything the check says


def test_a_document_out_of_view_is_not_read_out_even_with_a_broken_line(world):
    from erase_helpers import hide
    from arepo.movein import move_in
    move_in(world.con, who="Andy")
    doc = world.arrive(1, _marked_mail(1))
    bad = world.line(1)
    bad["return_path"] = f"<{MARK}>\x02"
    world.put(1, refinger(bad))
    hide(world.con, doc)
    r = world.check(files=True)
    assert MARK not in everything(r)
    assert r["counts"]["out_of_view"] == 1


# ------------------------------------------------------------------------------------------------------------------- 5,000 emails
def _bulk(w, n, files_too=True):
    """n made-up emails put in directly (documents, an arrive line and a header line each) so a big record is made in seconds."""
    from arepo.db import now
    root = Path(w.db).parent
    folder = root / "Inbox" / "bulk"
    folder.mkdir(parents=True, exist_ok=True)
    case_id = w.con.execute("SELECT case_id FROM cases LIMIT 1").fetchone()[0]
    for i in range(1, n + 1):
        raw = ordinary(i, answers=i - 1 if i > 1 else None, refs=[i - 1] if i > 1 else ())
        eml, pdf = folder / f"m{i}.eml", folder / f"m{i} email.pdf"
        eml.write_bytes(raw)
        sha = __import__("hashlib").sha256(raw).hexdigest()
        doc = f"DOC{10000 + i}"
        w.con.execute("INSERT INTO documents(doc_id, case_id, file_name, file_path, sha256, container_type, source_location, page_total, added_at, "
                      "legacy_ref, status, held_at, held_sha256, held_how) VALUES (?,?,?,?,?,?,?,NULL,?,NULL,'received',?,?,?)",
                      (doc, case_id, pdf.name, str(pdf), f"{i:064x}", "pdf", "made up", now(), str(pdf), f"{i:064x}", "fingerprint"))
        rel = lambda p: os.path.relpath(p, root).replace(os.sep, "/")
        audit(w.con, "Hermes", "arrive", doc, {"original": rel(eml), "sha256": sha, "in_tray": [doc], "not_taken": [],
                                              "made": [{"file": rel(pdf), "sha256": f"{i:064x}", "made_by": "test", "from_file": rel(eml), "from_sha256": sha}],
                                              "message_id": mid(i), "content_sha256": f"{i:064x}"})
        from arepo.emailheaders import build_line
        audit(w.con, "Hermes", "email-headers", doc, build_line(raw))
    w.con.commit()


import os  # noqa: E402


def test_the_check_on_5000_made_up_emails_finishes_in_a_time_we_report(world):
    import time
    n = 5000
    _bulk(world, n)
    out = []
    for files in (False, True):
        t = time.perf_counter()
        r = world.check(files=files)
        out.append((files, round(time.perf_counter() - t, 2)))
        assert r["problems"] == [] and r["counts"]["with_lines"] == n and r["counts"]["without_lines"] == 0, (r["problems"][:3], r["counts"])
        assert r["counts"]["loops"] == 0 and r["counts"]["ambiguous_ids"] == 0
        assert r["counts"]["reread"] == (n if files else 0)
    scratch = os.environ.get("TEST_SCRATCH") or "."
    Path(scratch, "perf-email-check-5000.txt").write_text(f"5000 emails: files=False {out[0][1]} s; files=True {out[1][1]} s\n")
    print(f"\nTIMING 5000 emails: files=False {out[0][1]} s, files=True {out[1][1]} s")
    assert out[0][1] < 20 and out[1][1] < 60


def test_c7_a_loop_with_a_tail_and_an_email_answering_itself_are_counted_once_each(world):
    # 1 answers 2, 2 answers 3, 3 answers 1 (a loop of three); 4 answers 1 (a tail, not in the loop); 5 answers itself
    for n, raw in ((1, ordinary(1, answers=2)), (2, ordinary(2, answers=3)), (3, ordinary(3, answers=1)),
                   (4, ordinary(4, answers=1)), (5, ordinary(5, answers=5))):
        world.arrive(n, raw)
        world.put(n, world.line(n))
    r = world.check(files=False)
    assert r["problems"] == [] and r["counts"]["loops"] == 4, r["counts"]
