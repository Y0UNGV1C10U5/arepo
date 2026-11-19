"""R119 (email header information at intake), part 1: the reader. One pure function reads the headers of an email's raw bytes
(`read_headers`), one builds the log line (`build_line`), one makes the join key (`key_of`). No database, no file names, no clock.

Written to survive hostile mail: every value is cleaned and capped, every count is capped, nothing is parsed with a call that
is slow on a huge header (headers are read with `raw_items()`, never `msg.get(...)`), and no error ever carries header words:
a failure is a fixed kind word (`header_unreadable`, `no_headers`).
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import unicodedata
from email import policy as _policy
from datetime import timezone
from email.parser import BytesHeaderParser
from email.utils import parsedate_to_datetime

PARSER = 1          # the version of this reader: a later reader that reads more or differently bumps it
LINE_VERSION = 1    # the version of the log line's shape

# The only words a line's flags may hold, in the order they are written. (The design's list, plus: return_path_twice, thread_odd,
# thread_scan_cut, answers_cut, answers_odd, answers_scan_cut, head_cut. no_headers is a reason, never in a line.)
FLAGS = ("message_id_twice", "message_id_odd", "return_path_twice", "thread_cut", "thread_scan_cut", "thread_odd",
         "answers_cut", "answers_scan_cut", "answers_odd", "hops_cut", "hop_unparsed", "date_odd", "auth_cut", "cleaned",
         "shrunk", "head_cut")

# --- the cleaning --------------------------------------------------------------------------------------------------------

_LONE_SURROGATE = re.compile("[\ud800-\udfff]")
# Controls (C0, DEL, C1), the line and paragraph separators, and the invisible direction / zero-width characters.
_CONTROL = re.compile("[\u0000-\u001f\u007f-\u009f\u2028\u2029\u200b-\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff]")
_FOLD = re.compile(r"\r?\n(?=[ \t])")           # an ordinary fold: a line break followed by white space
_SPACES = re.compile(r"\s+")
_OK_CONTROL = re.compile("[\t\r\n]")


def clean(text: str, cap: int) -> tuple[str, bool]:
    """One stored value: lone surrogates become U+FFFD, controls and invisible characters become a space, white-space runs
    become one space, the ends are stripped, the result is cut to `cap` characters. Also says whether anything was CLEANED
    (a surrogate, a control or invisible character, or a line break that is not an ordinary fold); a plain fold is not."""
    changed = False
    if _LONE_SURROGATE.search(text):
        text, changed = _LONE_SURROGATE.sub("\ufffd", text), True
    text = _FOLD.sub(" ", text)
    if _CONTROL.search(_OK_CONTROL.sub("", text)):
        changed = True
    elif "\r" in text or "\n" in text:
        changed = True
    text = _CONTROL.sub(" ", text)
    text = _SPACES.sub(" ", text).strip()
    return text[:cap], changed


# --- the join key --------------------------------------------------------------------------------------------------------

def key_of(text) -> str | None:
    """The join key of a message id: sha256 (hex) of the id inside its angle brackets, after Unicode NFC and lower-casing.

    Folds: letter case (str.lower, not casefold: 'ss' and the sharp s stay different) and canonical-equivalent spellings
    (NFC: 'e' + combining acute joins the single character). Does NOT fold: compatibility look-alikes (no NFKC: a full-width
    letter is another character), zero-width or direction characters (kept as they are, so they make a different id), white
    space. A lone surrogate becomes U+FFFD. Nothing in, nothing out: None for None, empty or `<>`. Never raises."""
    if text is None:
        return None
    if isinstance(text, (bytes, bytearray, memoryview)):
        text = bytes(text).decode("utf-8", "replace")
    elif not isinstance(text, str):
        return None
    text = _LONE_SURROGATE.sub("\ufffd", text).strip()
    if text.startswith("<") and text.endswith(">"):
        text = text[1:-1]
    if not text:
        return None
    text = unicodedata.normalize("NFC", unicodedata.normalize("NFC", text).lower())
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- the caps (the contract: a later part may rely on every number here) -------------------------------------------------

HEAD_CAP = 8 * 1024 * 1024        # bytes of header block read at all; more is cut (flag head_cut)
MESSAGE_ID_CAP = 512              # characters
MESSAGE_ID_OTHER_MAX = 5          # keys of the 2nd and later Message-ID headers
ANSWERS_MAX = 8                   # In-Reply-To ids kept
ANSWERS_SCAN = 64 * 1024          # characters of In-Reply-To text scanned (first half and last half if more)
THREAD_MAX = 50                   # References ids kept: the first 1 and the last 49 of them
THREAD_SCAN = 256 * 1024          # characters of References text scanned (first half and last half if more)

HOPS_MAX = 40                     # Received headers kept: the first 20 (the newest) and the last 20
HOP_TEXT_CAP = 400
HOP_SCAN = 4096                   # characters of one Received read for its parts
HOST_CAP = 255
IPS_PER_HOP = 3
AUTH_MAX = 10                     # Authentication-Results headers kept
AUTH_TEXT_CAP = 400
DKIM_MAX = 5
RETURN_PATH_CAP = 256
DATE_CAP = 100

# Headers whose presence makes a file an email at all: a file with none of them is "not an email" (no_headers).
_MAIL_HEADERS = frozenset(h.lower() for h in (
    "From", "To", "Cc", "Bcc", "Date", "Subject", "Message-ID", "In-Reply-To", "References", "Received", "Return-Path",
    "Reply-To", "Sender", "MIME-Version", "Content-Type", "Delivered-To", "Authentication-Results", "DKIM-Signature",
    "Received-SPF", "X-Original-To"))

_ID = re.compile(r"<[^<>\s]+>")
_WELL_FORMED_ID = re.compile(r"<[^<>\s]+>")
_BREAK = re.compile(rb"\r\n(?:\r\n|\r|\n)|\r(?!\n)(?:\r\n|\r|\n)|\n(?:\r\n|\r|\n)")
_FIRST_EOL = re.compile(rb"\r\n|\r|\n")


class _Ctx:
    """What one read collects on the side: the flag words (and whether any stored value had to be cleaned)."""

    def __init__(self):
        self.flags = set()

    def text(self, value, cap):
        """One stored value from the parser's raw text. The parser hands over bytes that are not ASCII as lone surrogates
        (U+DC80..U+DCFF): put the bytes back and read them as UTF-8, so real UTF-8 is the characters it is and a byte that is not
        UTF-8 becomes U+FFFD (flag cleaned). Then clean(): controls, invisible characters, white space, the cap."""
        try:
            value = value.encode("utf-8", "surrogateescape").decode("utf-8")
        except UnicodeDecodeError:
            value = value.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
            self.flags.add("cleaned")
        except UnicodeEncodeError:     # a surrogate that is not one of the parser's: clean() replaces it
            pass
        out, changed = clean(value, cap)
        if changed:
            self.flags.add("cleaned")
        return out


def _scan_ids(parts, scan_cap, ctx, cut_flag):
    """All well-formed ids (`<...>`, no white space or angle bracket inside) in the texts of every copy of one header, in order,
    as keys, without repeats. Returns (keys, odd): odd is True when the header had text and no well-formed id in it. A text longer
    than scan_cap is scanned as its first half and its last half (the cut is flagged): the two ends of a reply chain are the root
    and the parent, and the parent is last."""
    text = " ".join(parts)
    if len(text) > scan_cap:
        half = scan_cap // 2
        text = text[:half] + " " + text[-half:]
        ctx.flags.add(cut_flag)
    text = ctx.text(text, len(text))
    found = _ID.findall(text)
    seen, have, keys = set(), set(), []
    for raw_id in found:
        if raw_id in seen:
            continue
        seen.add(raw_id)
        k = key_of(raw_id)
        if k is not None and k not in have:
            have.add(k)
            keys.append(k)
    return keys, (bool(text) and not found)


def _head_of(raw: bytes):
    """The header block's bytes (up to and including the line break that ends the last header) and whether it was cut."""
    m = _BREAK.search(raw)
    if m is None:
        end = len(raw)
    else:
        first = _FIRST_EOL.match(raw, m.start())
        end = first.end()
    if end > HEAD_CAP:
        return raw[:HEAD_CAP], True
    return raw[:end], False


def _utc_of(date_text):
    """The instant a Date header names, in UTC as 2026-11-16T23:59:50Z, or None when it names none. Only used to order a thread on
    screen, never to join anything. A date with no zone (or -0000) is taken as UTC."""
    try:
        when = parsedate_to_datetime(date_text)
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return None


# --- the delivery chain and the sender checks -----------------------------------------------------------------------------

_V4 = r"\b(?:\d{1,3}\.){3}\d{1,3}\b"
_V6_FULL = r"(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{1,4}:){7}[0-9A-Fa-f]{1,4}(?![0-9A-Fa-f:])"
_V6_SHORT = r"(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{1,4}:){0,6}[0-9A-Fa-f]{0,4}::(?:[0-9A-Fa-f]{1,4}:){0,6}[0-9A-Fa-f]{0,4}(?![0-9A-Fa-f:])"
_BRACKET_ADDR = re.compile(r"\[(?:IPv6:)?[0-9A-Fa-f:.]+\]", re.I)
_ADDR = re.compile("|".join((_V4, _V6_FULL, _V6_SHORT)))
_BRACKET_IP = re.compile(r"\[(?:IPv6:)?([0-9A-Fa-f:.]+)\]", re.I)
_FROM = re.compile(r"^from\s+(\S+)", re.I)
_BY = re.compile(r"\bby\s+(\S+)", re.I)
_WITH = re.compile(r"\bwith\s+(\S+)", re.I)
_RESULT = re.compile(r"(?:^|[;\s(])(dkim|spf|dmarc)\s*=\s*([A-Za-z]+)", re.I)
_OTHER_RESULT = re.compile(r"(?:^|[;\s(])(arc|iprev|auth|compauth)\s*=\s*([A-Za-z]+)", re.I)
_RESULT_WORDS = frozenset(("pass", "fail", "none", "softfail", "neutral", "temperror", "permerror", "policy"))
_TAG_D = re.compile(r"(?:^|;)\s*d\s*=\s*([^;\s]+)", re.I)
_TAG_S = re.compile(r"(?:^|;)\s*s\s*=\s*([^;\s]+)", re.I)


def _scrub(text):
    """The same text with every numeric address replaced by nothing: bracketed literals first, then bare ones."""
    return _ADDR.sub("", _BRACKET_ADDR.sub("[]", text))


def _is_address(token):
    try:
        ipaddress.ip_address(token.strip("[]").removeprefix("IPv6:").removeprefix("ipv6:"))
        return True
    except ValueError:
        return False


def _host(token, ctx, keep_addresses):
    token = token.rstrip(";,")
    if not keep_addresses and (_is_address(token) or _ADDR.fullmatch(token)):
        return None
    return token[:HOST_CAP] or None


def _hop(i, value, ctx, keep_addresses):
    full = ctx.text(value, HOP_SCAN)
    m_from, m_by = _FROM.match(full), _BY.search(full)
    frm = _host(m_from.group(1), ctx, keep_addresses) if m_from else None
    by = _host(m_by.group(1), ctx, keep_addresses) if m_by else None
    m = _WITH.search(full)
    proto = m.group(1).rstrip(";,")[:40] if m else None
    if proto and not keep_addresses:
        proto = _scrub(proto) or None
    ips = []
    for found in _BRACKET_IP.findall(full):
        try:
            ipaddress.ip_address(found)
        except ValueError:
            continue
        if found not in ips:
            ips.append(found)
    at = _utc_of(full.rsplit(";", 1)[1].strip()) if ";" in full else None
    text = full if keep_addresses else _scrub(full)
    hop = {"i": i, "from": frm, "by": by}
    if keep_addresses:
        hop["ip"] = ips[:IPS_PER_HOP]
    hop.update({"with": proto, "at_utc": at, "text": text[:HOP_TEXT_CAP]})
    return hop, (m_from is None and m_by is None)


def _auth(i, value, ctx, keep_addresses):
    full = ctx.text(value, AUTH_TEXT_CAP * 4)
    if not keep_addresses:
        full = _scrub(full)
    by = full.split(";", 1)[0].strip()[:HOST_CAP]
    got = {}
    for name, word in _RESULT.findall(full):
        name, word = name.lower(), word.lower()
        got.setdefault(name, word if word in _RESULT_WORDS else "other")
    other = {}
    for name, word in _OTHER_RESULT.findall(full):
        name, word = name.lower(), word.lower()
        if name not in other and len(other) < 5:
            other[name] = word[:20]
    return {"i": i, "by": by, "dkim": got.get("dkim"), "spf": got.get("spf"), "dmarc": got.get("dmarc"), "other": other,
            "text": full[:AUTH_TEXT_CAP]}


def _signers(values, ctx, keep_addresses):
    out = []
    for v in values[:DKIM_MAX * 4]:
        text = ctx.text(v[:4096], 4096)
        d, s = _TAG_D.search(text), _TAG_S.search(text)
        if d:
            dom, sel = d.group(1)[:HOST_CAP], s.group(1)[:64] if s else None
            if not keep_addresses:
                dom, sel = _scrub(dom) or "[]", (_scrub(sel) or None) if sel else None
            out.append({"d": dom, "s": sel})
        if len(out) == DKIM_MAX:
            break
    return out


def read_headers(raw, *, keep_addresses=True):
    """Read the headers of one email's raw bytes. Never raises and never puts header words in a reason.

    Returns {"ok": False, "reason": "no_headers"} for an empty file or one that is not an email, {"ok": False, "reason":
    "header_unreadable"} for anything that went wrong inside, and otherwise {"ok": True, ...} with the fields the log line
    holds, in the line's order (see build_line)."""
    try:
        return _read(raw, keep_addresses)
    except Exception:       # by class only: a parser's message can quote the header
        return {"ok": False, "reason": "header_unreadable"}


def _read(raw, keep_addresses):
    if not isinstance(raw, (bytes, bytearray, memoryview)):
        return {"ok": False, "reason": "header_unreadable"}
    raw = bytes(raw)
    head, head_cut = _head_of(raw)
    if not head:
        return {"ok": False, "reason": "no_headers"}
    msg = BytesHeaderParser(policy=_policy.default).parsebytes(head)
    ctx = _Ctx()
    if head_cut:
        ctx.flags.add("head_cut")
    by_name = {}
    for name, value in msg.raw_items():                       # never msg.get(): that parse is quadratic on long headers
        by_name.setdefault(name.strip().lower(), []).append(value)
    if not (_MAIL_HEADERS & by_name.keys()):
        return {"ok": False, "reason": "no_headers"}

    out = {"ok": True, "head_sha256": hashlib.sha256(head).hexdigest()}

    # the email's own id
    ids = by_name.get("message-id", [])
    mid_text = ctx.text(ids[0][:2048], MESSAGE_ID_CAP) if ids else ""
    well = bool(_WELL_FORMED_ID.fullmatch(mid_text))
    out["message_id"] = mid_text or None
    out["message_id_key"] = key_of(mid_text) if well else None
    out["message_id_n"] = len(ids)
    other = []
    for extra in ids[1:6]:
        t = ctx.text(extra[:2048], MESSAGE_ID_CAP)
        if _WELL_FORMED_ID.fullmatch(t):
            other.append(key_of(t))
    out["message_id_other"] = other[:MESSAGE_ID_OTHER_MAX]
    if len(ids) > 1:
        ctx.flags.add("message_id_twice")
    if not well:
        ctx.flags.add("message_id_odd")

    # the Return-Path and the Date, as written
    rp = by_name.get("return-path", [])
    out["return_path"] = (ctx.text(rp[0][:2048], RETURN_PATH_CAP) or None) if rp else None
    if out["return_path"] and not keep_addresses:
        out["return_path"] = _scrub(out["return_path"]) or None
    if len(rp) > 1:
        ctx.flags.add("return_path_twice")
    dt = by_name.get("date", [])
    out["date"], out["date_utc"] = None, None
    if dt:
        out["date"] = ctx.text(dt[0][:2048], DATE_CAP) or None
        out["date_utc"] = _utc_of(out["date"])
        if out["date"] and not keep_addresses:
            out["date"] = _scrub(out["date"]) or None
        if out["date"] and out["date_utc"] is None:
            ctx.flags.add("date_odd")

    # who it answers, and the thread: stamps only, never the words
    keys, odd = _scan_ids(by_name.get("in-reply-to", []), ANSWERS_SCAN, ctx, "answers_scan_cut")
    out["answers"], out["answers_n"] = keys[:ANSWERS_MAX], len(keys)
    if len(keys) > ANSWERS_MAX:
        ctx.flags.add("answers_cut")
    if odd:
        ctx.flags.add("answers_odd")
    keys, odd = _scan_ids(by_name.get("references", []), THREAD_SCAN, ctx, "thread_scan_cut")
    out["thread"] = keys if len(keys) <= THREAD_MAX else keys[:1] + keys[-(THREAD_MAX - 1):]
    out["thread_n"] = len(keys)
    if len(keys) > THREAD_MAX:
        ctx.flags.add("thread_cut")
    if odd:
        ctx.flags.add("thread_odd")

    # the delivery chain: every Received in file order (0 is the newest); only the kept ones are read
    recv = by_name.get("received", [])
    kept = list(range(len(recv))) if len(recv) <= HOPS_MAX else list(range(HOPS_MAX // 2)) + list(range(len(recv) - HOPS_MAX // 2, len(recv)))
    hops = []
    for i in kept:
        hop, unparsed = _hop(i, recv[i], ctx, keep_addresses)
        hops.append(hop)
        if unparsed:
            ctx.flags.add("hop_unparsed")
    out["hops"], out["hops_n"], out["hops_kept"] = hops, len(recv), len(hops)
    if len(recv) > HOPS_MAX:
        ctx.flags.add("hops_cut")

    # the sender checks
    ar = by_name.get("authentication-results", [])
    out["auth"] = [_auth(i, ar[i], ctx, keep_addresses) for i in range(min(len(ar), AUTH_MAX))]
    out["auth_n"] = len(ar)
    if len(ar) > AUTH_MAX:
        ctx.flags.add("auth_cut")
    top = None
    if out["auth"] and hops:
        a_by, h_by = out["auth"][0]["by"].split(" ", 1)[0].lower().rstrip("."), (hops[0]["by"] or "").lower().rstrip(".")
        top = bool(a_by) and a_by == h_by
    out["auth_top_trusted"] = bool(top)
    out["dkim_signed_by"] = _signers(by_name.get("dkim-signature", []), ctx, keep_addresses)
    out["flags"] = [w for w in FLAGS if w in ctx.flags]
    return out


# --- the log line --------------------------------------------------------------------------------------------------------

LINE_CAP = 16 * 1024              # bytes of canonical JSON, the whole line
# The frozen shape of the line: these keys, in this order. A later field goes at the END (before nothing: sha256 stays last only for
# version 1; a version 2 line may add keys after it) and is present only when set.
LINE_KEYS = ("v", "source", "parser", "eml_sha256", "head_sha256", "message_id", "message_id_key", "message_id_n",
             "message_id_other", "answers", "answers_n", "thread", "thread_n", "return_path", "date", "date_utc", "hops",
             "hops_n", "hops_kept", "auth", "auth_n", "auth_top_trusted", "dkim_signed_by", "flags", "sha256")
_SOURCE = re.compile(r"[a-z][a-z0-9-]{0,15}")


class HeadersNotRecorded(Exception):
    """No line could be made. The only text it ever carries is its kind word: `no_headers` (empty, or not an email) or
    `header_unreadable` (anything that went wrong inside). It never holds a header's words."""

    def __init__(self, kind):
        super().__init__(kind)
        self.kind = kind


def _canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def line_sha(line) -> str:
    """The fingerprint of every recorded value of a line: sha256 of its canonical JSON without `sha256` itself and without `source`
    (who wrote the line is no part of what the email said, so an arrival's line and a backfill's for the same file agree)."""
    body = {k: v for k, v in line.items() if k not in ("sha256", "source")}
    return hashlib.sha256(_canon(body).encode("utf-8")).hexdigest()


def line_size(line) -> int:
    """Bytes of the line's canonical JSON: what LINE_CAP limits."""
    return len(_canon(line).encode("utf-8"))


def _shrink(line):
    """Bring a line under LINE_CAP: the `text` fields go first (the parsed fields stay), then hops from the middle, then the sender
    checks from the end, then thread stamps from the middle. Sets the flag `shrunk`."""
    if line_size(line) <= LINE_CAP:
        return
    for row in line["hops"] + line["auth"]:
        row["text"] = ""
    steps = (("hops", True), ("auth", False), ("dkim_signed_by", False), ("thread", True), ("answers", False))
    for name, from_middle in steps:
        rows = line[name]
        while line_size(line) > LINE_CAP and len(rows) > (2 if from_middle else 0):
            rows.pop(len(rows) // 2 if from_middle else len(rows) - 1)
        line["hops_kept"] = len(line["hops"])
        if line_size(line) <= LINE_CAP:
            break
    line["flags"] = [w for w in FLAGS if w in set(line["flags"]) | {"shrunk"}]


def build_line(raw, *, source="intake", keep_addresses=True):
    """The JSON-ready log line for one email's raw bytes: a dict whose keys are LINE_KEYS in that order, under LINE_CAP bytes of
    canonical JSON, the same for the same bytes and settings on any run. `source` says who wrote it (`intake`, `backfill`), a plain
    lower-case word. keep_addresses=False leaves numeric addresses out of the line.

    Raises HeadersNotRecorded, carrying only a kind word, when there is nothing to record or anything went wrong."""
    if not (isinstance(source, str) and _SOURCE.fullmatch(source)):
        raise ValueError("source")
    kind, line = None, None
    try:
        got = read_headers(raw, keep_addresses=keep_addresses)
        if not got["ok"]:
            kind = got["reason"]
        else:
            line = {"v": LINE_VERSION, "source": source, "parser": PARSER, "eml_sha256": hashlib.sha256(bytes(raw)).hexdigest(),
                    "head_sha256": got["head_sha256"]}
            line.update((k, got[k]) for k in LINE_KEYS[5:-1])
            line["sha256"] = "0" * 64            # its place and its size are kept while the line is shrunk
            _shrink(line)
            line["sha256"] = line_sha(line)
            if line_size(line) > LINE_CAP or tuple(line) != LINE_KEYS:
                kind = "header_unreadable"
    except Exception:
        kind = "header_unreadable"
    if kind is not None:          # raised out here, not inside the except: no exception text rides along as context
        raise HeadersNotRecorded(kind)
    return line
