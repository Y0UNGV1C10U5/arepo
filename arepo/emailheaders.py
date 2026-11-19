"""R119 (email header information at intake), part 1: the reader. One pure function reads the headers of an email's raw bytes
(`read_headers`), one builds the log line (`build_line`), one makes the join key (`key_of`). No database, no file names, no clock.

Written to survive hostile mail: every value is cleaned and capped, every count is capped, nothing is parsed with a call that
is slow on a huge header (headers are read with `raw_items()`, never `msg.get(...)`), and no error ever carries header words:
a failure is a fixed kind word (`header_unreadable`, `no_headers`).
"""
from __future__ import annotations

import hashlib
import re
import unicodedata

PARSER = 1          # the version of this reader: a later reader that reads more or differently bumps it
LINE_VERSION = 1    # the version of the log line's shape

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


def read_headers(raw, *, keep_addresses=True):
    return {"ok": False, "reason": "stub"}


def build_line(raw, *, source="intake", keep_addresses=True):
    raise NotImplementedError
