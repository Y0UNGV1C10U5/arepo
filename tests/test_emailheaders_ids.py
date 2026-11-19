"""R119 P1, step 2: the ids. Message-ID, In-Reply-To, References: read, keyed, capped, never held as words. Made-up emails only."""
import email.message
import hashlib
import json
import sys
import time

import pytest

from arepo.emailheaders import FLAGS, key_of, read_headers
from email_world import fields_of, make_email, mid, ordinary, reply_chain


def strings(obj):
    """Every string inside a nested answer (keys of dicts too)."""
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from strings(k)
            yield from strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from strings(v)


def test_an_ordinary_reply_in_a_chain():
    f = fields_of(reply_chain(3)[2])          # number 3 answers 2; References name 1 and 2
    assert f["ok"] is True
    assert f["message_id"] == "<m3@example.org>"
    assert f["message_id_key"] == key_of("<m3@example.org>")
    assert f["message_id_n"] == 1 and f["message_id_other"] == []
    assert f["answers"] == [key_of(mid(2))] and f["answers_n"] == 1
    assert f["thread"] == [key_of(mid(1)), key_of(mid(2))] and f["thread_n"] == 2
    assert f["flags"] == []


def test_the_root_of_a_chain_answers_nothing():
    f = fields_of(reply_chain(2)[0])
    assert f["answers"] == [] and f["answers_n"] == 0 and f["thread"] == [] and f["thread_n"] == 0
    assert f["flags"] == []


def test_a_parent_and_its_reply_agree_on_the_key():
    a, b = (fields_of(r) for r in reply_chain(2))
    assert b["answers"] == [a["message_id_key"]]


def test_folded_headers_give_one_clean_value():
    raw = make_email([("Message-ID", "\r\n <fold1@example.org>"), ("In-Reply-To", "<p1@example.org>"),
                      ("References", "<r1@example.org>\r\n <r2@example.org>\r\n\t<p1@example.org>")])
    f = fields_of(raw)
    assert f["message_id"] == "<fold1@example.org>"
    assert f["thread"] == [key_of("<r1@example.org>"), key_of("<r2@example.org>"), key_of("<p1@example.org>")]
    assert f["flags"] == []


def test_a_unix_style_file_with_bare_newlines_reads_the_same():
    crlf = make_email([("Message-ID", "<a@x>"), ("References", "<b@x> <c@x>")])
    lf = make_email([("Message-ID", "<a@x>"), ("References", "<b@x> <c@x>")], eol=b"\n")
    assert fields_of(crlf)["thread"] == fields_of(lf)["thread"] and fields_of(lf)["message_id"] == "<a@x>"


def test_encoded_words_and_unknown_charsets_do_not_raise_and_are_kept_as_written():
    raw = make_email([("Return-Path", "<=?x-nonsense?q?a=ZZ?=@example.org>"), ("Message-ID", "<=?utf-8?q?caf=C3=A9?=@x>"),
                      ("Subject", "=?utf-8?q?Re=3A_caf=C3=A9?="), ("In-Reply-To", "=?bad?=<p@x>")])
    f = fields_of(raw)
    assert f["ok"] is True
    assert f["return_path"] == "<=?x-nonsense?q?a=ZZ?=@example.org>"       # never decoded
    assert f["message_id"] == "<=?utf-8?q?caf=C3=A9?=@x>"                  # never decoded
    assert f["answers"] == [key_of("<p@x>")]
    json.dumps(f).encode("utf-8")


def test_two_message_ids_first_wins_second_counted_and_keyed():
    f = fields_of(make_email([("Message-ID", "<first@x>"), ("Message-ID", "<second@x>"), ("Message-ID", "<third@x>")]))
    assert f["message_id"] == "<first@x>" and f["message_id_key"] == key_of("<first@x>")
    assert f["message_id_n"] == 3
    assert f["message_id_other"] == [key_of("<second@x>"), key_of("<third@x>")]
    assert "message_id_twice" in f["flags"]


def test_two_in_reply_to_headers_are_joined_in_order_without_repeats():
    f = fields_of(make_email([("In-Reply-To", "<a@x>"), ("In-Reply-To", "<b@x> <a@x>")]))
    assert f["answers"] == [key_of("<a@x>"), key_of("<b@x>")] and f["answers_n"] == 2


def test_two_references_headers_are_joined_in_order():
    f = fields_of(make_email([("References", "<a@x> <b@x>"), ("References", "<c@x> <A@X>")]))
    assert f["thread"] == [key_of("<a@x>"), key_of("<b@x>"), key_of("<c@x>")] and f["thread_n"] == 3


def test_a_missing_message_id_is_none_and_flagged_and_does_not_fail():
    f = fields_of(make_email([("From", "pat@example.org"), ("Subject", "hi")]))
    assert f["ok"] is True
    assert f["message_id"] is None and f["message_id_key"] is None and f["message_id_n"] == 0
    assert "message_id_odd" in f["flags"]


def test_a_message_id_without_angle_brackets_is_kept_as_written_with_no_key():
    f = fields_of(make_email([("Message-ID", "garbage no brackets")]))
    assert f["message_id"] == "garbage no brackets" and f["message_id_key"] is None
    assert "message_id_odd" in f["flags"]


@pytest.mark.parametrize("bad", ["<<bad", "garbage no brackets", "", "<>", ">>><<<", "<a b@x>"])
def test_malformed_reply_ids_give_nothing_and_a_flag_never_a_guess(bad):
    f = fields_of(make_email([("In-Reply-To", bad), ("References", bad)]))
    assert f["ok"] is True
    assert f["answers"] == [] and f["answers_n"] == 0 and f["thread"] == [] and f["thread_n"] == 0
    if bad:
        assert "answers_odd" in f["flags"] and "thread_odd" in f["flags"]


def test_a_twenty_thousand_bracket_header_is_harmless_and_fast():
    t = time.perf_counter()
    f = fields_of(make_email([("Message-ID", "<" * 20000), ("In-Reply-To", "<" * 20000), ("References", "<" * 20000 + ">")]))
    assert time.perf_counter() - t < 1.0
    assert f["ok"] is True and f["message_id_key"] is None and f["answers"] == [] and len(f["message_id"]) <= 512


def test_a_very_long_message_id_is_cut_and_has_no_key():
    f = fields_of(make_email([("Message-ID", "<" + "a" * 5000 + "@x>")]))
    assert len(f["message_id"]) == 512 and f["message_id_key"] is None and "message_id_odd" in f["flags"]


def test_more_than_eight_answered_ids_keep_eight_and_count_all():
    f = fields_of(make_email([("In-Reply-To", " ".join(f"<i{k}@x>" for k in range(12)))]))
    assert f["answers"] == [key_of(f"<i{k}@x>") for k in range(8)] and f["answers_n"] == 12 and "answers_cut" in f["flags"]


# --- header injection -----------------------------------------------------------------------------------------------------

INJECTIONS = [
    b"<a@x>\r\n Bcc: evil@example.org",                 # a fold that looks like a new header
    b"<a@x>\rBcc: evil@example.org",                    # a bare CR
    b"<a@x>\nBcc: evil@example.org",                    # a bare LF
    b"<a@x>\x00Bcc: evil@example.org",                  # a NUL
    b"<a@x> \r\nFrom: x@example.org",
    b"<a@x>\x0b\x0c\x1b[31m\x85\xe2\x80\xa8 more",
]


@pytest.mark.parametrize("value", INJECTIONS)
def test_injection_leaves_every_stored_value_one_line_of_plain_text(value):
    raw = make_email([("Message-ID", value), ("In-Reply-To", value), ("References", value), ("Return-Path", value),
                      ("Date", value), ("X-Inj", value)])
    f = fields_of(raw)
    assert f["ok"] is True
    for s in strings(f):
        assert not any(c in s for c in "\r\n\x00\x0b\x0c\x1b\x85\u2028"), repr(s)
    assert json.loads(json.dumps(f)) == f


def test_injection_cannot_make_a_new_id_appear_from_a_fake_header():
    raw = make_email([("In-Reply-To", b"<a@x>\r\n References: <forged@x>"), ("Message-ID", "<m@x>")])
    f = fields_of(raw)
    assert key_of("<forged@x>") not in f["thread"]          # it is a fold of In-Reply-To, not a References header
    assert f["thread"] == [] and f["answers"] == [key_of("<a@x>"), key_of("<forged@x>")]


# --- the huge ones --------------------------------------------------------------------------------------------------------

def _huge_references(n_ids):
    ids = [f"<ref{k:07d}@h.example.org>" for k in range(n_ids)]
    lines, line = [], ""
    for i in ids:
        if len(line) + len(i) > 72:
            lines.append(line)
            line = ""
        line += " " + i
    lines.append(line)
    return ids, "\r\n".join(lines).lstrip(" ")


def test_a_references_header_of_several_megabytes_is_read_in_well_under_a_second(monkeypatch):
    ids, value = _huge_references(150_000)            # 3.8 MB in one header
    raw = make_email([("Message-ID", "<tip@x>"), ("References", value)])
    assert len(raw) > 3_500_000

    def banned_for(original):
        def guard(self, *a, **k):
            if sys._getframe(1).f_globals.get("__name__") == "arepo.emailheaders":
                raise AssertionError("msg.get / msg.get_all must never be used for a new header")
            return original(self, *a, **k)
        return guard
    for name in ("get", "get_all", "__getitem__"):          # the parser's own use of them is none of our business
        monkeypatch.setattr(email.message.Message, name, banned_for(getattr(email.message.Message, name)))
    t = time.perf_counter()
    f = fields_of(raw)
    took = time.perf_counter() - t
    assert took < 0.8, took
    assert f["ok"] is True
    assert len(f["thread"]) == 50 and f["thread"][0] == key_of(ids[0])        # root first
    assert f["thread"][-1] == key_of(ids[-1])                               # and the true parent last
    assert f["thread_n"] > 50 and "thread_cut" in f["flags"] and "thread_scan_cut" in f["flags"]
    assert f["message_id"] == "<tip@x>"


def test_a_references_header_over_the_count_cap_keeps_the_first_and_the_last_forty_nine():
    ids = [f"<r{k}@x>" for k in range(120)]
    f = fields_of(make_email([("References", " ".join(ids))]))
    assert f["thread_n"] == 120 and "thread_cut" in f["flags"] and "thread_scan_cut" not in f["flags"]
    assert f["thread"] == [key_of(ids[0])] + [key_of(i) for i in ids[-49:]]


def test_exactly_fifty_ids_are_not_cut():
    ids = [f"<r{k}@x>" for k in range(50)]
    f = fields_of(make_email([("References", " ".join(ids))]))
    assert len(f["thread"]) == 50 and f["thread_n"] == 50 and "thread_cut" not in f["flags"]


def test_a_header_block_over_its_cap_is_cut_and_flagged():
    pad = [("X-Pad", "p" * 70) for _ in range(130_000)]       # 9 MB of headers
    f = fields_of(make_email([("Message-ID", "<early@x>")] + pad + [("Message-ID", "<late@x>")]))
    assert f["ok"] is True and "head_cut" in f["flags"]
    assert f["message_id"] == "<early@x>" and f["message_id_n"] == 1


def test_the_header_hash_covers_the_header_block_only():
    a = make_email([("Message-ID", "<a@x>")], body=b"one")
    b = make_email([("Message-ID", "<a@x>")], body=b"two")
    c = make_email([("Message-ID", "<b@x>")], body=b"one")
    got = [fields_of(r) for r in (a, b, c)]
    assert all(g["ok"] is True for g in got)
    ha, hb, hc = (g["head_sha256"] for g in got)
    assert ha == hb != hc
    assert ha == hashlib.sha256(b"Message-ID: <a@x>\r\n").hexdigest()


# --- a list that names itself ---------------------------------------------------------------------------------------------

def test_a_references_list_that_names_itself_is_recorded_as_data_once():
    f = fields_of(make_email([("Message-ID", "<me@x>"), ("In-Reply-To", "<me@x>"), ("References", "<me@x> <me@x> <ME@X>")]))
    assert f["ok"] is True
    assert f["thread"] == [f["message_id_key"]] and f["thread_n"] == 1
    assert f["answers"] == [f["message_id_key"]]


def test_two_emails_answering_each_other_are_both_read():
    a = fields_of(make_email([("Message-ID", "<a@x>"), ("In-Reply-To", "<b@x>"), ("References", "<b@x>")]))
    b = fields_of(make_email([("Message-ID", "<b@x>"), ("In-Reply-To", "<a@x>"), ("References", "<a@x>")]))
    assert a["answers"] == [b["message_id_key"]] and b["answers"] == [a["message_id_key"]]


# --- odd unicode ----------------------------------------------------------------------------------------------------------

def test_case_and_normalisation_variants_of_one_id_have_one_key():
    ids = ["<A@X>", "<a@x>", "<caf\u00e9@x>", "<cafe\u0301@x>", "<CAF\u00c9@X>"]
    keys = [fields_of(make_email([("Message-ID", i)]))["message_id_key"] for i in ids]
    assert keys[0] == keys[1] and keys[2] == keys[3] == keys[4] and keys[0] != keys[2]


def test_ids_that_only_look_alike_do_not_join():
    """Two emails join only when their ids are truly the same: a reply naming one spelling joins only that one."""
    spellings = ["<ab@x>", "<\uff41b@x>", "<a\u200bb@x>", "<a\u200db@x>", "<a\u202eb@x>", "<ab\uff20x>", "<ab@x\u200b>",
                 "<\u0430b@x>",                 # Cyrillic a
                 "<ab@x\ufeff>"]
    theirs = [fields_of(make_email([("Message-ID", s)])) for s in spellings]
    replies = [fields_of(make_email([("In-Reply-To", s), ("References", s)])) for s in spellings]
    for i, parent in enumerate(theirs):
        for j, reply in enumerate(replies):
            joined = parent["message_id_key"] is not None and reply["answers"] == [parent["message_id_key"]]
            assert joined == (i == j and parent["message_id_key"] is not None), (i, j)


def test_an_id_with_an_invisible_character_gets_no_key_and_is_stored_cleaned():
    f = fields_of(make_email([("Message-ID", "<a\u200db@x>")]))
    assert f["message_id"] == "<a b@x>" and f["message_id_key"] is None
    assert "message_id_odd" in f["flags"] and "cleaned" in f["flags"]


def test_an_id_with_an_emoji_is_kept_and_keyed():
    f = fields_of(make_email([("Message-ID", "<\U0001f600@x>")]))
    assert f["message_id"] == "<\U0001f600@x>" and f["message_id_key"] == key_of("<\U0001f600@x>")


def test_a_message_id_the_stored_value_of_which_is_keyed_the_same_way_a_reply_would_be():
    for s in ("<A@X>", "<cafe\u0301@x>", "<\U0001f600@x>"):
        a = fields_of(make_email([("Message-ID", s)]))
        b = fields_of(make_email([("In-Reply-To", s)]))
        assert a["message_id_key"] == key_of(a["message_id"]) == b["answers"][0]


# --- bytes that are not UTF-8, lone surrogates ----------------------------------------------------------------------------

def test_a_latin1_byte_becomes_the_replacement_character_and_the_value_can_be_written():
    f = fields_of(make_email([("Message-ID", b"<caf\xe9@x>"), ("In-Reply-To", b"<p\xff@x>"), ("Return-Path", b"<r\xe9@x>")]))
    assert f["ok"] is True
    assert f["message_id"] == "<caf\ufffd@x>" and f["message_id_key"] == key_of("<caf\ufffd@x>")
    assert f["answers"] == [key_of("<p\ufffd@x>")]
    assert "cleaned" in f["flags"]
    json.dumps(f, ensure_ascii=False).encode("utf-8")
    for s in strings(f):
        s.encode("utf-8")


def test_lone_surrogates_written_as_bytes_cannot_break_a_write():
    f = fields_of(make_email([("Message-ID", "<a\ud800\udfffb@x>"), ("Return-Path", "<\udce9@x>"), ("Date", "\ud800")]))
    assert f["ok"] is True
    for s in strings(f):
        s.encode("utf-8")


# --- not an email ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("raw", [b"", b"\n\nbody only", b"\x00\x01\x02\xff\xfe binary \x89PNG\r\n\x1a\n", b"just some words\nand more words\n",
                                 b"Note: buy milk\n\nhello", b"   ", b"\r\n", b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n"])
def test_empty_and_not_an_email_give_a_reason_word_and_no_exception(raw):
    f = read_headers(raw)
    assert f == {"ok": False, "reason": "no_headers"}


@pytest.mark.parametrize("raw", [None, 12, "a string is not bytes", object()])
def test_something_that_is_not_bytes_is_unreadable_not_an_exception(raw):
    assert read_headers(raw) == {"ok": False, "reason": "header_unreadable"}


def test_an_error_inside_the_parser_is_a_fixed_word_with_no_header_words(monkeypatch):
    import email.parser

    def boom(self, *a, **k):
        raise ValueError("Invalid msg-id: found '<secretword@x>'")
    monkeypatch.setattr(email.parser.BytesHeaderParser, "parsebytes", boom)
    f = read_headers(make_email([("Message-ID", "<secretword@x>")]))
    assert f == {"ok": False, "reason": "header_unreadable"}
    assert "secretword" not in repr(f)


def test_a_forwarded_email_attached_is_not_read_only_the_outer_headers_are():
    inner = (b"Received: from inner.example.org by innermx.example.net; Tue, 17 Nov 2026 08:00:00 +1000\r\n"
             b"Message-ID: <inner@x>\r\nIn-Reply-To: <inner-parent@x>\r\n\r\ninner body\r\n")
    body = (b"--BND\r\nContent-Type: text/plain\r\n\r\nsee attached\r\n--BND\r\nContent-Type: message/rfc822\r\n\r\n"
            + inner + b"--BND--\r\n")
    raw = make_email([("Message-ID", "<outer@x>"), ("MIME-Version", "1.0"),
                      ("Content-Type", 'multipart/mixed; boundary="BND"')], body=body)
    f = fields_of(raw)
    assert f["message_id"] == "<outer@x>" and f["message_id_n"] == 1 and f["answers"] == []
    assert key_of("<inner@x>") not in strings(f)


# --- no id as words in the thread fields ----------------------------------------------------------------------------------

def test_thread_fields_hold_stamps_only_never_an_id_as_words():
    marker = "zzsecretwordzz"
    ids = [f"<{marker}{k}@Host{k}.example.org>" for k in range(6)]
    raw = make_email([("Message-ID", f"<{marker}own@x>"), ("In-Reply-To", ids[5]), ("References", " ".join(ids)), ("In-Reply-To", ids[0])])
    f = fields_of(raw)
    for field in ("answers", "thread", "message_id_other"):
        text = json.dumps(f[field])
        assert marker not in text and "example.org" not in text and "@" not in text
        assert all(len(s) == 64 and set(s) <= set("0123456789abcdef") for s in f[field])
    assert f["thread_n"] == 6 and len(f["thread"]) == 6


def test_thread_fields_of_a_whole_chain_hold_no_message_id_words():
    for raw in reply_chain(6):
        f = fields_of(raw)
        for field in ("answers", "thread"):
            for s in f[field]:
                assert "example.org" not in s and "@" not in s and "<" not in s


def test_flags_are_only_from_the_allowed_words_and_in_the_allowed_order():
    f = fields_of(make_email([("Message-ID", "<a@x>"), ("Message-ID", "<b@x>"), ("In-Reply-To", "junk"), ("Date", "nonsense")]))
    assert f["flags"] and set(f["flags"]) <= set(FLAGS)
    assert f["flags"] == [w for w in FLAGS if w in f["flags"]]
