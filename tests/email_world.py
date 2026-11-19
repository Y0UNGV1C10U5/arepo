"""A made-up-email maker and a line maker, shared by every part of the email-headers feature (R119). Made-up data only.

Everything here builds BYTES, the way a .eml file is on disk, so a test can put in any header it likes, including hostile ones:
a header's value may be a str (written as UTF-8, lone surrogates and all) or bytes (written exactly as given, so a lone
non-UTF-8 byte, a bare CR or a NUL goes in untouched). A header NAME may be given as bytes too.

    raw = make_email([("Message-ID", "<a@example.org>"), ("In-Reply-To", b"<b@example.org>\\rX: y")])
    line = line_of(raw)                       # the log line the reader would write (arepo.emailheaders.build_line)
    chain = reply_chain(5)                    # five emails, each answering the one before, References filled in
"""
from __future__ import annotations

import os
import subprocess
import sys

EXAMPLE_DATE = "Tue, 17 Nov 2026 09:59:50 +1000"
CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))    # the code/ folder: where arepo/ lives


def _b(x) -> bytes:
    if isinstance(x, (bytes, bytearray)):
        return bytes(x)
    return x.encode("utf-8", "surrogatepass")


def mid(n, host: str = "example.org") -> str:
    """A made-up Message-ID with its angle brackets: mid(3) is '<m3@example.org>'."""
    return f"<m{n}@{host}>"


def make_email(headers=(), body=b"hello there\r\n", eol: bytes = b"\r\n", blank_line: bool = True) -> bytes:
    """An email as bytes: the headers exactly in the order given, a blank line, then the body.

    headers: a list of (name, value) pairs; name and value may each be str or bytes. A value may carry its own folds
    (eol + space) or any raw byte. eol is the line ending between headers (b'\\r\\n' by default; b'\\n' for a Unix-style file).
    """
    out = []
    for name, value in headers:
        out.append(_b(name) + b": " + _b(value) + eol)
    if blank_line:
        out.append(eol)
    out.append(_b(body))
    return b"".join(out)


def received(frm: str = "a.example.org", by: str = "mx.example.net", ip: str | None = "203.0.113.5",
             with_: str = "ESMTPS", at: str = "Tue, 17 Nov 2026 10:00:00 +1000", fold: bool = False) -> str:
    """One made-up Received header VALUE (the text after 'Received: ')."""
    who = f"{frm} ({frm} [{ip}])" if ip else frm
    sep = "\r\n\t" if fold else " "
    return f"from {who}{sep}by {by} with {with_} id X1;{sep}{at}"


def auth_results(by: str = "mx.example.net", dkim: str = "pass", spf: str = "pass", dmarc: str = "pass", extra: str = "") -> str:
    parts = [by]
    if dkim:
        parts.append(f"dkim={dkim} header.d=example.org")
    if spf:
        parts.append(f"spf={spf} smtp.mailfrom=x@example.org")
    if dmarc:
        parts.append(f"dmarc={dmarc} header.from=example.org")
    if extra:
        parts.append(extra)
    return "; ".join(parts)


def ordinary(n: int = 1, answers: int | None = None, refs=(), hops: int = 2, **extra) -> bytes:
    """An ordinary delivered email number n (Message-ID <m{n}@example.org>), optionally a reply to number `answers`."""
    h = []
    for i in range(hops):
        h.append(("Received", received(frm=f"h{i + 1}.example.org", by=f"h{i}.example.net", ip=f"203.0.113.{i + 5}")))
    h.append(("Authentication-Results", auth_results(by="h0.example.net")))
    h.append(("Return-Path", f"<s{n}@example.org>"))
    h.append(("From", f"Pat Example <pat{n}@example.org>"))
    h.append(("To", "Sam <sam@example.net>"))
    h.append(("Subject", f"Topic {n}"))
    h.append(("Date", EXAMPLE_DATE))
    h.append(("Message-ID", mid(n)))
    if answers is not None:
        h.append(("In-Reply-To", mid(answers)))
    if refs:
        h.append(("References", " ".join(mid(r) for r in refs)))
    for k, v in extra.items():
        h.append((k.replace("_", "-"), v))
    return make_email(h)


def reply_chain(n: int) -> list[bytes]:
    """n emails: number 1 is the root, number k answers k-1 and its References name 1..k-1 (the usual shape)."""
    chain = []
    for k in range(1, n + 1):
        chain.append(ordinary(k, answers=k - 1 if k > 1 else None, refs=range(1, k) if k > 1 else ()))
    return chain


def line_of(raw: bytes, **kw) -> dict:
    """The log line the reader writes for these bytes (build_line)."""
    from arepo.emailheaders import build_line
    return build_line(raw, **kw)


def fields_of(raw: bytes, **kw) -> dict:
    """What read_headers returns for these bytes."""
    from arepo.emailheaders import read_headers
    return read_headers(raw, **kw)


def run_fresh(code: str, seed: int | str = 0, stdin: bytes = b"") -> str:
    """Run a snippet in a FRESH Python (so its hash seed is the one given) with this code folder importable; return its stdout."""
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.update(PYTHONPATH=CODE, PYTHONHASHSEED=str(seed), PYTHONDONTWRITEBYTECODE="1")
    done = subprocess.run([sys.executable, "-c", code], input=stdin, capture_output=True, env=env, timeout=120)
    if done.returncode != 0:
        raise AssertionError(f"fresh python failed (exit {done.returncode}) with {len(done.stderr)} bytes on stderr")
    return done.stdout.decode("utf-8")
