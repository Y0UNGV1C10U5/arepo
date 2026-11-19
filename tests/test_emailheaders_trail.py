"""R119 P1, step 3: the delivery chain (Received), the sender checks (Authentication-Results, DKIM-Signature), and the setting
keep_addresses. Made-up emails only."""
import json
import re
import time

import pytest

from arepo.emailheaders import read_headers
from email_world import auth_results, fields_of, make_email, ordinary, received

V4 = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
V6 = re.compile(r"2001:db8|IPv6:|::1\b", re.I)


def test_an_ordinary_delivery_chain_in_file_order_newest_first():
    f = fields_of(ordinary(1, hops=3))
    assert f["hops_n"] == 3 and f["hops_kept"] == 3 and len(f["hops"]) == 3
    h0, h1, h2 = f["hops"]
    assert [h["i"] for h in f["hops"]] == [0, 1, 2]
    assert list(h0) == ["i", "from", "by", "ip", "with", "at_utc", "text"]
    assert h0["from"] == "h1.example.org" and h0["by"] == "h0.example.net" and h0["ip"] == ["203.0.113.5"]
    assert h0["with"] == "ESMTPS" and h0["at_utc"] == "2026-11-17T00:00:00Z"
    assert h0["text"].startswith("from h1.example.org (h1.example.org [203.0.113.5]) by h0.example.net")
    assert h1["by"] == "h1.example.net" and h2["ip"] == ["203.0.113.7"]
    assert "hops_cut" not in f["flags"] and "hop_unparsed" not in f["flags"]


def test_a_folded_received_is_one_clean_line():
    raw = make_email([("Received", received(fold=True)), ("From", "a@example.org")])
    h = fields_of(raw)["hops"][0]
    assert "\r" not in h["text"] and "\n" not in h["text"] and "\t" not in h["text"]
    assert h["by"] == "mx.example.net" and h["at_utc"] == "2026-11-17T00:00:00Z"


def test_encoded_words_in_received_are_kept_as_written_and_never_raise():
    raw = make_email([("Received", "from =?x-nonsense?q?a=ZZ?= (host.example.org [203.0.113.5]) by =?utf-8?B?!!!?=.example.net; Tue, 17 Nov 2026 10:00:00 +1000")])
    f = fields_of(raw)
    assert f["ok"] is True and "=?x-nonsense?q?a=ZZ?=" in f["hops"][0]["text"]
    json.dumps(f).encode("utf-8")


def test_five_hundred_received_lines_are_capped_in_order_with_a_count():
    hops = [("Received", received(frm=f"f{k}.example.org", by=f"h{k}.example.net", ip=f"198.51.100.{k % 250 + 1}")) for k in range(500)]
    t = time.perf_counter()
    f = fields_of(make_email(hops + [("Message-ID", "<a@x>")]))
    assert time.perf_counter() - t < 1.0
    assert f["hops_n"] == 500 and f["hops_kept"] == 40 and len(f["hops"]) == 40
    assert [h["i"] for h in f["hops"]] == list(range(20)) + list(range(480, 500))
    assert [h["by"] for h in f["hops"]] == [f"h{k}.example.net" for k in list(range(20)) + list(range(480, 500))]
    assert "hops_cut" in f["flags"]


def test_exactly_forty_received_lines_are_not_cut():
    f = fields_of(make_email([("Received", received(by=f"h{k}.example.net")) for k in range(40)]))
    assert f["hops_n"] == 40 and f["hops_kept"] == 40 and "hops_cut" not in f["flags"]


def test_addresses_in_brackets_up_to_three_only_real_ones_and_ipv6_without_its_prefix():
    v = ("from a.example.org (a.example.org [203.0.113.5] [203.0.113.6] [IPv6:2001:db8::25] [unknown] [999.1.1.1] [203.0.113.5]) "
         "by mx.example.net with SMTP; Tue, 17 Nov 2026 10:00:00 +1000")
    h = fields_of(make_email([("Received", v)]))["hops"][0]
    assert h["ip"] == ["203.0.113.5", "203.0.113.6", "2001:db8::25"]


def test_a_received_that_does_not_parse_keeps_its_text_and_is_counted():
    f = fields_of(make_email([("Received", "garbage and nonsense and no structure at all"), ("Received", received())]))
    h = f["hops"][0]
    assert h["from"] is None and h["by"] is None and h["with"] is None and h["ip"] == [] and h["at_utc"] is None
    assert h["text"] == "garbage and nonsense and no structure at all"
    assert "hop_unparsed" in f["flags"] and f["hops"][1]["by"] == "mx.example.net"


def test_a_bad_date_after_the_semicolon_is_none_and_the_hop_still_parses():
    h = fields_of(make_email([("Received", "from a.example.org by mx.example.net with SMTP; not a date")]))["hops"][0]
    assert h["at_utc"] is None and h["by"] == "mx.example.net"


def test_hop_values_are_capped():
    long = "h" * 1000 + ".example.org"
    v = f"from {long} by {long} with SMTP; Tue, 17 Nov 2026 10:00:00 +1000 " + "z" * 2000
    h = fields_of(make_email([("Received", v)]))["hops"][0]
    assert len(h["from"]) == 255 and len(h["by"]) == 255 and len(h["text"]) == 400


def test_hostile_received_values_become_one_line_of_plain_text():
    v = b"from a.example.org by mx.example.net\r\n Bcc: evil@example.org\x00\x1b[0m\xff\xe2\x80\xae"
    f = fields_of(make_email([("Received", v)]))
    t = f["hops"][0]["text"]
    assert not any(c in t for c in "\r\n\x00\x1b\u202e") and "cleaned" in f["flags"]


# --- sender checks --------------------------------------------------------------------------------------------------------

def test_authentication_results_words_and_where_they_came_from():
    f = fields_of(make_email([("Authentication-Results", "mx.example.net; dkim=pass header.d=example.org; spf=SoftFail smtp.mailfrom=x@example.org; "
                                                          "dmarc=weird; arc=none; iprev=pass; compauth=fail reason=000; auth=pass")]))
    a = f["auth"][0]
    assert list(a) == ["i", "by", "dkim", "spf", "dmarc", "other", "text"]
    assert a["i"] == 0 and a["by"] == "mx.example.net"
    assert (a["dkim"], a["spf"], a["dmarc"]) == ("pass", "softfail", "other")
    assert a["other"] == {"arc": "none", "iprev": "pass", "auth": "pass", "compauth": "fail"}
    assert a["text"].startswith("mx.example.net; dkim=pass") and f["auth_n"] == 1


def test_the_first_result_seen_for_each_check_wins_and_absent_ones_are_none():
    a = fields_of(make_email([("Authentication-Results", "mx.example.net; dkim=fail; dkim=pass; spf=pass")]))["auth"][0]
    assert a["dkim"] == "fail" and a["spf"] == "pass" and a["dmarc"] is None and a["other"] == {}


def test_ten_authentication_results_are_kept_of_twelve():
    f = fields_of(make_email([("Authentication-Results", auth_results(by=f"a{k}.example.net")) for k in range(12)]))
    assert f["auth_n"] == 12 and len(f["auth"]) == 10 and "auth_cut" in f["flags"]
    assert [a["i"] for a in f["auth"]] == list(range(10))


def test_the_top_result_is_trusted_only_when_the_receiving_server_wrote_it():
    ok = fields_of(ordinary(1))
    assert ok["auth_top_trusted"] is True
    forged = fields_of(make_email([("Authentication-Results", auth_results(by="forged.example.org")),
                                   ("Received", received(by="mx.example.net")),
                                   ("Authentication-Results", auth_results(by="mx.example.net"))]))
    assert forged["auth_top_trusted"] is False          # a forged result sits first; the real one is further down
    below = fields_of(make_email([("Received", received(by="mx.example.net")), ("Authentication-Results", auth_results(by="MX.Example.NET"))]))
    assert below["auth_top_trusted"] is True            # case does not matter
    assert fields_of(make_email([("Authentication-Results", auth_results())]))["auth_top_trusted"] is False        # no hop to compare
    assert fields_of(make_email([("Received", received())]))["auth_top_trusted"] is False                           # no result


def test_dkim_signed_by_takes_only_domain_and_selector_never_the_signature():
    sig = ("v=1; a=rsa-sha256; c=relaxed/relaxed; d=example.org; s=sel1; bh=BODYHASHSECRET=;\r\n"
           " h=from:to:subject; b=SIGNATURESECRET+/==")
    f = fields_of(make_email([("DKIM-Signature", sig), ("DKIM-Signature", "v=1; d=other.example.net; s=s2; b=XX"),
                              ("DKIM-Signature", "v=1; bd=notme.example; s=zzz; b=XX")]))
    assert f["dkim_signed_by"] == [{"d": "example.org", "s": "sel1"}, {"d": "other.example.net", "s": "s2"}]
    text = json.dumps(f)
    assert "SIGNATURESECRET" not in text and "BODYHASHSECRET" not in text


def test_dkim_signed_by_keeps_five():
    f = fields_of(make_email([("DKIM-Signature", f"v=1; d=d{k}.example.org; s=s{k}; b=XX") for k in range(7)]))
    assert [x["d"] for x in f["dkim_signed_by"]] == [f"d{k}.example.org" for k in range(5)]


# --- return path and date -------------------------------------------------------------------------------------------------

def test_return_path_first_as_written_and_a_second_is_flagged():
    f = fields_of(make_email([("Return-Path", "<first@example.org>"), ("Return-Path", "<second@example.org>")]))
    assert f["return_path"] == "<first@example.org>" and "return_path_twice" in f["flags"]
    assert fields_of(make_email([("Message-ID", "<a@x>")]))["return_path"] is None
    assert len(fields_of(make_email([("Return-Path", "<" + "r" * 900 + ">")]))["return_path"]) == 256


def test_date_as_written_and_in_utc_and_odd_dates_are_none_and_flagged():
    f = fields_of(make_email([("Date", "Tue, 17 Nov 2026 09:59:50 +1000")]))
    assert f["date"] == "Tue, 17 Nov 2026 09:59:50 +1000" and f["date_utc"] == "2026-11-16T23:59:50Z" and "date_odd" not in f["flags"]
    f = fields_of(make_email([("Date", "next tuesday-ish")]))
    assert f["date"] == "next tuesday-ish" and f["date_utc"] is None and "date_odd" in f["flags"]
    f = fields_of(make_email([("Date", "Tue, 17 Nov 2026 09:59:50 -0000")]))
    assert f["date_utc"] == "2026-11-17T09:59:50Z"
    f = fields_of(make_email([("Date", "Tue, 99 Nov 99999 99:99:99 +9999"), ("Date", "x")]))
    assert f["date_utc"] is None
    assert fields_of(make_email([("Message-ID", "<a@x>")]))["date"] is None
    assert len(fields_of(make_email([("Date", "d" * 500)]))["date"]) == 100


# --- the setting keep_addresses -------------------------------------------------------------------------------------------

def addressy():
    return make_email([
        ("Received", "from [203.0.113.5] by mx.example.net with ESMTP; Tue, 17 Nov 2026 10:00:00 +1000"),
        ("Received", "from a.example.org (a.example.org [203.0.113.6] [IPv6:2001:db8::25]) by b.example.net (Postfix) with ESMTPS; Tue, 17 Nov 2026 09:59:00 +1000"),
        ("Received", "from c.example.org (unknown [2001:db8:0:0:0:0:0:1]) by d.example.net with SMTP id 1; Tue, 17 Nov 2026 09:58:00 +1000"),
        ("Received", "from 198.51.100.77 by e.example.net with SMTP; Tue, 17 Nov 2026 09:57:00 +1000"),
        ("Authentication-Results", "mx.example.net; spf=pass (domain of x@example.org designates 203.0.113.9 as permitted sender) smtp.remote-ip=203.0.113.9; "
                                  "dkim=pass header.d=example.org"),
        ("Return-Path", "<x@[198.51.100.1]>"),
        ("Message-ID", "<keep@example.org>"), ("In-Reply-To", "<p@example.org>"), ("Date", "Tue, 17 Nov 2026 09:59:50 +1000")])


def test_keep_addresses_true_is_the_default_and_keeps_numeric_addresses():
    f = fields_of(addressy())
    assert f == fields_of(addressy(), keep_addresses=True)
    text = json.dumps(f)
    assert "203.0.113.5" in text and "203.0.113.9" in text and "2001:db8::25" in text
    assert f["hops"][0]["ip"] == ["203.0.113.5"] and f["hops"][1]["ip"] == ["203.0.113.6", "2001:db8::25"]


def test_keep_addresses_false_leaves_every_numeric_address_out():
    f = fields_of(addressy(), keep_addresses=False)
    assert f["ok"] is True
    text = json.dumps(f)
    assert not V4.search(text), V4.search(text)
    assert not V6.search(text), V6.search(text)
    assert all("ip" not in h for h in f["hops"])
    assert f["hops"][0]["from"] is None and f["hops"][3]["from"] is None        # a host that is only an address is no host
    assert "smtp.remote-ip=" in f["auth"][0]["text"] and f["return_path"].startswith("<x@")


def test_keep_addresses_false_changes_nothing_but_the_addresses():
    on, off = fields_of(addressy()), fields_of(addressy(), keep_addresses=False)
    for k in ("message_id", "message_id_key", "answers", "thread", "date", "date_utc", "hops_n", "hops_kept", "auth_n", "head_sha256"):
        assert on[k] == off[k], k
    for a, b in zip(on["hops"], off["hops"]):
        assert (a["i"], a["by"], a["with"], a["at_utc"]) == (b["i"], b["by"], b["with"], b["at_utc"])
    assert [(a["dkim"], a["spf"]) for a in on["auth"]] == [(a["dkim"], a["spf"]) for a in off["auth"]]
    assert "10:00:00" in off["hops"][0]["text"]            # a time is not an address


def test_keep_addresses_false_with_no_addresses_is_the_same_as_true_except_the_ip_key():
    raw = make_email([("Received", "from a.example.org by mx.example.net with SMTP; Tue, 17 Nov 2026 10:00:00 +1000")])
    on, off = fields_of(raw), fields_of(raw, keep_addresses=False)
    assert on["hops"][0].pop("ip") == [] and off["hops"] == on["hops"]
