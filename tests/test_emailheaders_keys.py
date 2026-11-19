"""R119 P1, step 1: key_of (the join key) and the cleaning of every stored value. Made-up data only."""
import hashlib
import unicodedata

import pytest

from arepo.emailheaders import clean, key_of
from email_world import make_email


def sha(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def test_key_is_sha256_of_the_id_inside_the_brackets():
    assert key_of("<abc.123@example.org>") == sha("abc.123@example.org")
    assert key_of("abc.123@example.org") == sha("abc.123@example.org")      # with or without the brackets


def test_key_ignores_case():
    assert key_of("<A@X>") == key_of("<a@x>") == sha("a@x")


def test_key_joins_nfc_and_nfd_spellings_of_the_same_text():
    nfc = "<caf\u00e9@example.org>"
    nfd = unicodedata.normalize("NFD", nfc)
    assert nfc != nfd
    assert key_of(nfc) == key_of(nfd)


def test_key_does_not_fold_look_alikes_or_invisible_characters():
    base = key_of("<ab@x>")
    assert key_of("<a\u200bb@x>") != base            # zero-width space is a real character of the id: not stripped
    assert key_of("<a\u200db@x>") != base            # zero-width joiner
    assert key_of("<a\u202eb@x>") != base            # right-to-left override
    assert key_of("<\uff41b@x>") != base             # full-width 'a' is a different character: no compatibility folding
    assert key_of("<ab\uff20x>") != base             # full-width '@'
    assert key_of("<stra\u00dfe@x>") != key_of("<strasse@x>")     # lower-case only, never case-FOLDING (ss is not the same id)


def test_key_never_raises_on_a_lone_surrogate_and_it_is_the_replacement_character():
    assert key_of("<caf\udce9@x>") == key_of("<caf\ufffd@x>")


def test_key_of_nothing_is_none():
    for nothing in (None, "", "<>", "   ", b""):
        assert key_of(nothing) is None


def test_key_of_bytes_reads_utf8_with_replacement():
    assert key_of(b"<a@x>") == key_of("<a@x>")
    assert key_of(b"<caf\xe9@x>") == key_of("<caf\ufffd@x>")


def test_clean_replaces_controls_and_invisible_characters_with_a_space_and_says_so():
    text, changed = clean("a\x00b\x07c\x7fd\u200be\u202af\ufeffg\u2066h", 100)
    assert text == "a b c d e f g h"
    assert changed is True


def test_clean_replaces_lone_surrogates_with_the_replacement_character():
    text, changed = clean("caf\udce9 x\ud800y", 100)
    assert text == "caf\ufffd x\ufffdy"
    assert changed is True
    text.encode("utf-8")                              # the cleaned value can be written


def test_clean_makes_one_line_of_plain_text():
    text, changed = clean("ok\r\nBcc: evil@example.org\rX: y\nZ: w\u2028q\u2029r", 200)
    assert "\r" not in text and "\n" not in text and "\u2028" not in text and "\u2029" not in text
    assert changed is True


def test_clean_a_normal_fold_is_not_a_cleaning():
    text, changed = clean("<a@x>\r\n <b@x>\r\n\t<c@x>", 100)
    assert text == "<a@x> <b@x> <c@x>"
    assert changed is False


def test_clean_cuts_to_its_cap_and_strips():
    text, _ = clean("  " + "x" * 50, 10)
    assert text == "x" * 10
    assert len(clean("y" * 1000, 256)[0]) == 256


def test_clean_leaves_ordinary_text_alone():
    assert clean("from a.example.org (a [203.0.113.5])", 100) == ("from a.example.org (a [203.0.113.5])", False)


def test_the_maker_writes_headers_in_order_and_raw_bytes_untouched():
    raw = make_email([("A", "one"), (b"B", b"t\xe9\x00\rx"), ("C", "caf\u00e9")], body=b"BODY")
    assert raw == b"A: one\r\nB: t\xe9\x00\rx\r\nC: caf\xc3\xa9\r\n\r\nBODY"
    assert make_email([("A", "x")], eol=b"\n", body=b"") == b"A: x\n\n"
