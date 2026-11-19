"""R119 P1, step 4: build_line, the JSON-ready log line: frozen shape and key order, caps, the 16 KiB whole-line cap, the fingerprint,
deterministic output under any hash seed, errors that are a fixed word, and keep_addresses end to end. Made-up emails only."""
import hashlib
import json
import os
import random
import re
import traceback

import pytest

from arepo import emailheaders
from arepo.emailheaders import FLAGS, LINE_CAP, LINE_KEYS, HeadersNotRecorded, build_line, key_of, line_sha, line_size
from email_world import auth_results, make_email, ordinary, received, reply_chain, run_fresh

V4 = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
BAD_CHARS = re.compile("[\u0000-\u001f\u007f-\u009f\u2028\u2029\u200b-\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff\ud800-\udfff]")


def canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def json_ready(x):
    if isinstance(x, dict):
        return all(isinstance(k, str) and json_ready(v) for k, v in x.items())
    if isinstance(x, list):
        return all(json_ready(v) for v in x)
    return x is None or isinstance(x, (str, int, bool))


def strings(x):
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for k, v in x.items():
            yield k
            yield from strings(v)
    elif isinstance(x, list):
        for v in x:
            yield from strings(v)


FROZEN_KEYS = ["v", "source", "parser", "eml_sha256", "head_sha256", "message_id", "message_id_key", "message_id_n",
               "message_id_other", "answers", "answers_n", "thread", "thread_n", "return_path", "date", "date_utc", "hops",
               "hops_n", "hops_kept", "auth", "auth_n", "auth_top_trusted", "dkim_signed_by", "flags", "sha256"]


def test_the_line_keys_are_frozen_in_this_order():
    assert LINE_KEYS == tuple(FROZEN_KEYS)
    line = build_line(reply_chain(2)[1])
    assert list(line) == FROZEN_KEYS
    assert LINE_CAP == 16 * 1024


def test_a_small_email_gives_exactly_this_line():
    head = ("Received: from a.example.org (a.example.org [203.0.113.5]) by mx.example.net with ESMTPS id X1; Tue, 17 Nov 2026 10:00:00 +1000\r\n"
            "Authentication-Results: mx.example.net; dkim=pass header.d=example.org; spf=pass; dmarc=pass; arc=none\r\n"
            "DKIM-Signature: v=1; d=example.org; s=sel1; b=AAAA\r\n"
            "Return-Path: <x@example.org>\r\n"
            "Message-ID: <abc.123@example.org>\r\nIn-Reply-To: <parent.1@example.net>\r\n"
            "References: <root.0@example.net>\r\n <parent.1@example.net>\r\n"
            "Date: Tue, 17 Nov 2026 09:59:50 +1000\r\n")
    raw = (head + "\r\nbody\r\n").encode()
    line = build_line(raw, source="intake")
    sha = lambda s: hashlib.sha256(s.encode()).hexdigest()   # noqa: E731
    want = {
        "v": 1, "source": "intake", "parser": 1,
        "eml_sha256": hashlib.sha256(raw).hexdigest(), "head_sha256": hashlib.sha256(head.encode()).hexdigest(),
        "message_id": "<abc.123@example.org>", "message_id_key": sha("abc.123@example.org"), "message_id_n": 1, "message_id_other": [],
        "answers": [sha("parent.1@example.net")], "answers_n": 1,
        "thread": [sha("root.0@example.net"), sha("parent.1@example.net")], "thread_n": 2,
        "return_path": "<x@example.org>", "date": "Tue, 17 Nov 2026 09:59:50 +1000", "date_utc": "2026-11-16T23:59:50Z",
        "hops": [{"i": 0, "from": "a.example.org", "by": "mx.example.net", "ip": ["203.0.113.5"], "with": "ESMTPS",
                  "at_utc": "2026-11-17T00:00:00Z",
                  "text": "from a.example.org (a.example.org [203.0.113.5]) by mx.example.net with ESMTPS id X1; Tue, 17 Nov 2026 10:00:00 +1000"}],
        "hops_n": 1, "hops_kept": 1,
        "auth": [{"i": 0, "by": "mx.example.net", "dkim": "pass", "spf": "pass", "dmarc": "pass", "other": {"arc": "none"},
                  "text": "mx.example.net; dkim=pass header.d=example.org; spf=pass; dmarc=pass; arc=none"}],
        "auth_n": 1, "auth_top_trusted": True,
        "dkim_signed_by": [{"d": "example.org", "s": "sel1"}],
        "flags": [],
    }
    got = dict(line)
    assert got.pop("sha256") == line_sha(line)
    assert got == want
    assert list(line["hops"][0]) == ["i", "from", "by", "ip", "with", "at_utc", "text"]
    assert list(line["auth"][0]) == ["i", "by", "dkim", "spf", "dmarc", "other", "text"]


def test_the_line_is_json_ready_and_survives_a_round_trip():
    for raw in reply_chain(3):
        line = build_line(raw)
        assert json_ready(line)
        assert json.loads(canon(line)) == line
        assert json.loads(json.dumps(line)) == line


def test_the_fingerprint_is_the_sha256_of_every_value_except_source_and_itself():
    raw = ordinary(1)
    a, b = build_line(raw, source="intake"), build_line(raw, source="backfill")
    body = {k: v for k, v in a.items() if k not in ("sha256", "source")}
    assert a["sha256"] == hashlib.sha256(canon(body).encode("utf-8")).hexdigest() == line_sha(a)
    assert a["source"] == "intake" and b["source"] == "backfill"
    assert {k: v for k, v in a.items() if k != "source"} == {k: v for k, v in b.items() if k != "source"}     # the backfill's line = the arrival's
    assert build_line(ordinary(2))["sha256"] != a["sha256"]


def test_a_line_with_a_changed_value_no_longer_matches_its_fingerprint():
    line = build_line(ordinary(1))
    line["return_path"] = "<other@example.org>"
    assert line_sha(line) != line["sha256"]


def test_the_file_fingerprint_is_the_whole_files_and_the_header_fingerprint_the_blocks():
    one, two = make_email([("Message-ID", "<a@x>")], body=b"one"), make_email([("Message-ID", "<a@x>")], body=b"two")
    a, b = build_line(one), build_line(two)
    assert a["eml_sha256"] == hashlib.sha256(one).hexdigest() != b["eml_sha256"]
    assert a["head_sha256"] == b["head_sha256"]


def test_an_email_with_almost_nothing_still_has_every_key():
    line = build_line(make_email([("Subject", "hi")]))
    assert list(line) == FROZEN_KEYS
    assert line["message_id"] is None and line["hops"] == [] and line["auth"] == [] and line["dkim_signed_by"] == []
    assert line["answers"] == [] and line["thread"] == [] and line["flags"] == ["message_id_odd"]


def test_source_must_be_a_plain_word():
    for bad in ("", "a b", "x" * 40, None, "intake\n"):
        with pytest.raises(ValueError):
            build_line(ordinary(1), source=bad)


# --- same bytes in, same line out -----------------------------------------------------------------------------------------

def bundle():
    hostile = make_email([("Message-ID", b"<c\xe9@x>"), ("Message-ID", "<a\u200db@x>"), ("In-Reply-To", "<p@x> <q@x> <p@x>"),
                          ("References", " ".join(f"<r{k}@x>" for k in range(80))), ("Date", "x"), ("Return-Path", "<a@x>\r\n Bcc: z")]
                         + [("Received", received(by=f"h{k}.example.net")) for k in range(70)]
                         + [("Authentication-Results", auth_results(by=f"a{k}.example.net", extra="arc=none; iprev=pass; auth=pass; compauth=pass")) for k in range(12)]
                         + [("DKIM-Signature", f"v=1; d=d{k}.example.org; s=s{k}; b=Z") for k in range(7)])
    return [ordinary(1), reply_chain(4)[3], hostile, make_email([("Message-ID", "<z@x>")])]


SNIPPET = r"""
import sys, json
sys.path.insert(0, %(tests)r)
from test_emailheaders_line import bundle, canon
from arepo.emailheaders import build_line
print(json.dumps([canon(build_line(r)) + "|" + canon(build_line(r, keep_addresses=False)) for r in bundle()]))
"""


def test_same_bytes_give_the_same_line_in_a_fresh_python_under_several_hash_seeds():
    code = SNIPPET % {"tests": os.path.dirname(os.path.abspath(__file__))}
    here_now = [canon(build_line(r)) + "|" + canon(build_line(r, keep_addresses=False)) for r in bundle()]
    for seed in (0, 1, 2, 12345, 987654321, "random"):
        assert json.loads(run_fresh(code, seed)) == here_now, f"line differs under PYTHONHASHSEED={seed}"


def test_the_same_bytes_twice_in_one_process_give_equal_lines_and_the_input_is_not_changed():
    for raw in bundle():
        keep = bytes(raw)
        assert build_line(raw) == build_line(raw) and raw == keep
        assert canon(build_line(raw)) == canon(build_line(bytearray(raw)))


# --- the whole-line cap ---------------------------------------------------------------------------------------------------

def fat():
    return make_email([("Message-ID", "<" + "m" * 500 + ">"), ("In-Reply-To", " ".join(f"<{'i' * 40}{k}@x>" for k in range(30))),
                       ("References", " ".join(f"<{'r' * 40}{k}@x>" for k in range(300))), ("Return-Path", "<" + "p" * 300 + ">"),
                       ("Date", "d" * 300)]
                      + [("Received", "from " + "f" * 300 + ".example.org by " + "b" * 300 + ".example.net with ESMTPS; Tue, 17 Nov 2026 10:00:00 +1000 " + "z" * 600) for _ in range(500)]
                      + [("Authentication-Results", "a" * 300 + ".example.net; dkim=pass header.d=" + "y" * 600) for _ in range(30)]
                      + [("DKIM-Signature", "v=1; d=" + "d" * 300 + ".example.org; s=" + "s" * 300 + "; b=Z") for _ in range(9)])


def test_the_line_is_never_over_the_cap_and_a_shrunk_line_says_so_and_keeps_its_counts():
    line = build_line(fat())
    assert line_size(line) <= LINE_CAP
    assert "shrunk" in line["flags"]
    assert line["hops_n"] == 500 and 0 < line["hops_kept"] == len(line["hops"]) <= 40
    assert line["auth_n"] == 30 and len(line["auth"]) <= 10
    assert line["sha256"] == line_sha(line)
    assert set(line["flags"]) <= set(FLAGS) and len(line["flags"]) <= 16


def test_texts_are_dropped_first_and_the_parsed_fields_stay():
    hops = [("Received", f"from f{k}.example.org by b{k}.example.net with ESMTPS; Tue, 17 Nov 2026 10:00:00 +1000 " + "z" * 600) for k in range(40)]
    line = build_line(make_email(hops + [("Message-ID", "<a@x>")]))
    assert line_size(line) <= LINE_CAP and "shrunk" in line["flags"]
    assert line["hops_kept"] == 40 and all(h["text"] == "" for h in line["hops"])
    assert [h["by"] for h in line["hops"]] == [f"b{k}.example.net" for k in range(40)]


def test_hops_are_trimmed_from_the_middle_when_dropping_texts_is_not_enough():
    hops = [("Received", f"from {'f' * 250}{k}.example.org ({'x' * 20}) by {'b' * 250}{k}.example.net with ESMTPS; Tue, 17 Nov 2026 10:00:00 +1000") for k in range(40)]
    line = build_line(make_email(hops + [("Message-ID", "<a@x>")]))
    assert line_size(line) <= LINE_CAP and "shrunk" in line["flags"]
    kept = [h["i"] for h in line["hops"]]
    assert 2 <= len(kept) < 40 and line["hops_n"] == 40 and line["hops_kept"] == len(kept)
    assert kept[0] == 0 and kept[-1] == 39 and kept == sorted(kept)
    mid = [k for k in range(40) if k not in kept]
    assert mid and all(kept[0] < m < kept[-1] for m in mid)


def test_a_line_under_the_cap_is_not_shrunk():
    line = build_line(ordinary(1, hops=5))
    assert "shrunk" not in line["flags"] and line_size(line) < LINE_CAP and all(h["text"] for h in line["hops"])


# --- errors are a fixed word ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("raw,kind", [(b"", "no_headers"), (b"not an email at all", "no_headers"), (None, "header_unreadable")])
def test_a_file_that_gives_no_line_raises_a_fixed_kind_word(raw, kind):
    with pytest.raises(HeadersNotRecorded) as e:
        build_line(raw)
    assert e.value.kind == kind and str(e.value) == kind and e.value.args == (kind,)


def test_an_error_anywhere_inside_carries_no_header_words(monkeypatch):
    marker = "secret" + "word"          # (built here so that no source line in a traceback spells it)

    def boom(*a, **k):
        raise ValueError(f"Invalid msg-id: found '<{marker}@x>'")
    monkeypatch.setattr(emailheaders, "line_sha", boom)
    with pytest.raises(HeadersNotRecorded) as e:
        build_line(make_email([("Message-ID", f"<{marker}@x>")]))
    assert e.value.kind == "header_unreadable"
    assert e.value.__cause__ is None and e.value.__context__ is None
    assert marker not in repr(e.value) and marker not in str(e.value)
    assert marker not in "".join(traceback.format_exception(e.type, e.value, e.tb))


# --- keep_addresses, end to end -------------------------------------------------------------------------------------------

def addressy():
    return make_email([("Received", "from [203.0.113.5] by mx.example.net with ESMTP; Tue, 17 Nov 2026 10:00:00 +1000"),
                       ("Received", "from a.example.org (a.example.org [203.0.113.6] [IPv6:2001:db8::25]) by b.example.net with ESMTPS; Tue, 17 Nov 2026 09:59:00 +1000"),
                       ("Authentication-Results", "mx.example.net; spf=pass smtp.remote-ip=203.0.113.9; dkim=pass"),
                       ("Return-Path", "<x@[198.51.100.1]>"), ("Message-ID", "<k@example.org>")])


def test_keep_addresses_true_is_the_default_and_the_line_holds_them():
    line = build_line(addressy())
    assert line == build_line(addressy(), keep_addresses=True)
    text = canon(line)
    assert "203.0.113.5" in text and "203.0.113.9" in text and "2001:db8::25" in text and "198.51.100.1" in text
    assert line["hops"][1]["ip"] == ["203.0.113.6", "2001:db8::25"]


def test_keep_addresses_false_leaves_numeric_addresses_out_of_the_whole_line():
    line = build_line(addressy(), keep_addresses=False)
    text = canon(line)
    assert not V4.search(text) and "2001:db8" not in text
    assert all("ip" not in h for h in line["hops"])
    assert line["sha256"] == line_sha(line) != build_line(addressy())["sha256"]
    assert line["hops"][0]["by"] == "mx.example.net" and line["message_id_key"] == key_of("<k@example.org>")


def test_the_cap_holds_with_addresses_on_or_off():
    for keep in (True, False):
        assert line_size(build_line(fat(), keep_addresses=keep)) <= LINE_CAP


# --- hostile blocks -------------------------------------------------------------------------------------------------------

POOL = [b"Message-ID", b"In-Reply-To", b"References", b"Received", b"Authentication-Results", b"DKIM-Signature", b"Return-Path", b"Date",
        b"From", b"X-Inj", b"received", b"REFERENCES", b"Message-Id", b"Subject", b"bad name", b""]


def random_block(rng: random.Random) -> bytes:
    pieces = [b"<a@x>", b"<", b">", b"\r\n ", b"\n", b"\r", b"\x00", b"\xff\xfe", "\ud800".encode("utf-8", "surrogatepass"), b"\xe2\x80\xae",
              "\U0001f600".encode(), b" ", b";", b"from ", b" by ", b"dkim=pass", b"d=x.example.org; s=a", b"[203.0.113.5]", b"[IPv6:2001:db8::1]",
              b"Tue, 17 Nov 2026 10:00:00 +1000", b"=?utf-8?q?a?=", b"=?x?z?", b"<" * 50, b"@", b"x" * rng.randint(1, 600)]
    lines = []
    for _ in range(rng.randint(0, 25)):
        name = rng.choice(POOL)
        value = b"".join(rng.choice(pieces) for _ in range(rng.randint(0, 12)))
        lines.append(name + rng.choice([b": ", b":", b" : ", b""]) + value + rng.choice([b"\r\n", b"\n", b"\r", b""]))
    return b"".join(lines) + rng.choice([b"\r\n", b"\n", b""]) + b"body"


def test_two_hundred_random_hostile_blocks_never_raise_and_never_pass_the_cap():
    rng = random.Random(1119)
    made = 0
    for n in range(200):
        raw = random_block(rng)
        for keep in (True, False):
            try:
                line = build_line(raw, keep_addresses=keep)
            except HeadersNotRecorded as e:
                assert e.kind in ("no_headers", "header_unreadable")
                continue
            made += 1
            assert list(line) == FROZEN_KEYS
            assert line_size(line) <= LINE_CAP
            assert set(line["flags"]) <= set(FLAGS)
            assert json_ready(line)
            canon(line).encode("utf-8")
            assert not any(BAD_CHARS.search(s) for s in strings(line)), n
            assert line["sha256"] == line_sha(line)
            if not keep:      # (the email's own id is its name and is kept as written, whatever is in it)
                text = canon({k: v for k, v in line.items() if k != "message_id"})
                assert not V4.search(text) and "2001:db8" not in text, n
    assert made > 100          # most of them are emails of a kind: the fuzz is not all refusals


def test_nothing_in_any_line_of_a_chain_holds_a_thread_id_as_words():
    chain = reply_chain(5)
    for raw in chain:
        line = build_line(raw)
        for key in ("answers", "thread", "message_id_other"):
            assert all(re.fullmatch("[0-9a-f]{64}", s) for s in line[key])
    ids = [f"m{k}@example.org" for k in range(1, 6)]
    for raw in chain[1:]:
        line = build_line(raw)
        blob = canon({k: line[k] for k in ("answers", "thread")})
        assert not any(i in blob for i in ids) and "example.org" not in blob
