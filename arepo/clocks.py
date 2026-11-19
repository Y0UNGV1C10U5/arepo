"""Clocks: the live dates. Working out the day a clock falls due from its words, showing it in both of the case's time
zones, and finding what's coming up.

A clock's words are kept exactly as written. The day it falls due is worked out from them only when they name one day
plainly (and any weekday they give agrees with it); otherwise it's left empty, never guessed. A date with no time is shown
as the day in the case's first time zone, with the moment that day ends there given in the second zone."""
from __future__ import annotations

import datetime as dt
import json
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .db import ArepoError
from .hidden import not_hidden

MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
MONTH_WORD = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
WEEKDAY_WORD = r"(mon(?:day)?|tue(?:s(?:day)?)?|wed(?:s|nesday)?|thu(?:r(?:s(?:day)?)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)\.?"
WEEKDAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
ZONE_NAMES = {"America/Los_Angeles": "Pacific", "Australia/Brisbane": "Brisbane"}
NOT_PLAIN = re.compile(r"~|\b(?:approx\w*|circa|about|around|tbd|tba|tbc|unknown|pending|vacated|continued|off calendar)\b", re.I)

ISO = re.compile(r"(?<![\d/])(\d{4})-(\d{1,2})-(\d{1,2})(?![\d/])")
US = re.compile(r"(?<![\d/.-])(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?![\d/])")
DAY_MONTH = re.compile(r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?\s+" + MONTH_WORD + r",?\s+(\d{4})(?!\d)", re.I)
MONTH_DAY = re.compile(r"\b" + MONTH_WORD + r"\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})(?!\d)", re.I)
TIME_12 = re.compile(r"(?<![\d:])(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s?m\.?(?![a-z])", re.I)
TIME_24 = re.compile(r"(?<![\d:/.-])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])")


_DISCOVERY_LABEL = re.compile(r"^((?:Response due|Deposition notice, response or objections due|Deposition): )(\((?:ours to them|theirs to us)\) \[(DV\d+)\])$")


def shown_label(con, label):
    """A clock made from a discovery row says only the row's number (see discovery._clock_label). Read out, the row's title goes
    back in, but only while the row is in the record and in view: out of view or erased, the label stays as stored."""
    m = _DISCOVERY_LABEL.match(label or "")
    if not m:
        return label
    from .hidden import is_hidden
    if is_hidden(con, m.group(3)):
        return label
    r = con.execute("SELECT title FROM discovery WHERE discovery_id = ?", (m.group(3),)).fetchone()
    return f"{m.group(1)}{r[0]} {m.group(2)}" if r else label


def _date(y: int, m: int, d: int):
    try:
        return dt.date(y, m, d)
    except ValueError:
        return None


def days_named(text: str) -> set:
    """Every real day the words name, as YYYY-MM-DD (the same readings parse_due uses)."""
    t, found = (text or "").strip(), set()
    for m in ISO.finditer(t):
        found.add(_date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
    for m in US.finditer(t):
        y = int(m.group(3))
        found.add(_date(y + 2000 if y < 100 else y, int(m.group(1)), int(m.group(2))))
    for m in DAY_MONTH.finditer(t):
        found.add(_date(int(m.group(3)), MONTHS[m.group(2)[:3].lower()], int(m.group(1))))
    for m in MONTH_DAY.finditer(t):
        found.add(_date(int(m.group(3)), MONTHS[m.group(1)[:3].lower()], int(m.group(2))))
    return {d.isoformat() for d in found if d is not None}


def parse_due(text: str):
    """(the day it falls due as YYYY-MM-DD, the time as HH:MM) from a clock's words, or None for either when they don't say
    it plainly: no date, more than one date, an approximate or pending date, a date that doesn't exist, or a weekday that
    doesn't match the date. US dates are month first (1/10/2025 is 10 January 2025)."""
    t = (text or "").strip()
    if not t or NOT_PLAIN.search(t):
        return None, None
    found = []                                        # (date, start, end)
    for m in ISO.finditer(t):
        found.append((_date(int(m.group(1)), int(m.group(2)), int(m.group(3))), m.start(), m.end()))
    for m in US.finditer(t):
        y = int(m.group(3))
        found.append((_date(y + 2000 if y < 100 else y, int(m.group(1)), int(m.group(2))), m.start(), m.end()))
    for m in DAY_MONTH.finditer(t):
        found.append((_date(int(m.group(3)), MONTHS[m.group(2)[:3].lower()], int(m.group(1))), m.start(), m.end()))
    for m in MONTH_DAY.finditer(t):
        found.append((_date(int(m.group(3)), MONTHS[m.group(1)[:3].lower()], int(m.group(2))), m.start(), m.end()))
    days = {d for d, _, _ in found}
    if len(days) != 1 or None in days:
        return None, None
    day = days.pop()
    for w in re.finditer(r"\b" + WEEKDAY_WORD + r"(?![a-z])", t, re.I):
        if WEEKDAYS[w.group(1)[:3].lower()] != day.weekday():
            return None, None
    rest = t
    for _, s, e in sorted(found, key=lambda x: -x[1]):
        rest = rest[:s] + " " * (e - s) + rest[e:]
    times = set()
    for m in TIME_12.finditer(rest):
        h, mi = int(m.group(1)), int(m.group(2) or 0)
        if 1 <= h <= 12 and mi < 60:
            h = (h % 12) + (12 if m.group(3).lower() == "p" else 0)
            times.add(f"{h:02d}:{mi:02d}")
    rest12 = TIME_12.sub(" ", rest)
    for m in TIME_24.finditer(rest12):
        times.add(f"{int(m.group(1)):02d}:{m.group(2)}")
    return day.isoformat(), (times.pop() if len(times) == 1 else None)


def check_date(value: str, what: str = "The due date", *, stored: bool = False) -> str:
    """A day a person or the AI is putting in: ordinary digits, a real day, between 1900 and 2999. stored=True is for CHECKING a day already
    kept (the record check): ordinary digits and a real day, with no range limit, so an old record is never called wrong for a date it
    already holds. Nothing that reads the old record (the format step, backups, the scrub) goes through here."""
    v = (value or "").strip()
    if stored:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", v) or not _date(*map(int, v.split("-"))):
            raise ArepoError(f"{what} is a real calendar day written YYYY-MM-DD, like 2026-12-03.")
        return v
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", v) or not _date(*map(int, v.split("-"))) or not 1900 <= int(v[:4]) <= 2999:
        raise ArepoError(f"{what} is a real calendar day written YYYY-MM-DD in ordinary digits, between 1900 and 2999, like 2026-12-03.")
    return v


def check_time(value) -> str | None:
    v = (value or "").strip()
    if not v:
        return None
    m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", v)
    if not m:
        raise ArepoError("The time is written HH:MM on the 24-hour clock, like 08:30 or 13:45.")
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def case_zones(con) -> list:
    zones = json.loads(con.execute("SELECT zones FROM cases LIMIT 1").fetchone()[0] or "[]")
    return zones or ["UTC"]


def _zone(name: str):
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ArepoError(f"The case's time zone '{name}' isn't one this computer knows.") from None


def zone_label(name: str) -> str:
    return ZONE_NAMES.get(name, name.split("/")[-1].replace("_", " "))


def say_day(d: dt.date) -> str:
    """Tuesday 10 November 2026: the weekday and the month in words."""
    return f"{d.strftime('%A')} {d.day} {d.strftime('%B')} {d.year}"


def say_time(t: dt.datetime) -> str:
    return t.strftime("%I:%M %p").lstrip("0").lower()


def both_zones(due_date: str, due_time, zones: list) -> dict:
    """The clock in the case's first zone and the same moment in the second, in words. A date with no time is the day in
    the first zone; the second zone shows when that day ends there."""
    first = zones[0]
    day = dt.date.fromisoformat(due_date)
    out = {"first_zone": zone_label(first)}
    if due_time:
        h, m = map(int, due_time.split(":"))
        at = dt.datetime(day.year, day.month, day.day, h, m, tzinfo=_zone(first))
        out["in_first_zone"] = f"{say_day(day)}, {say_time(at)} {zone_label(first)}"
    else:
        at = dt.datetime(day.year, day.month, day.day, 23, 59, tzinfo=_zone(first))
        out["in_first_zone"] = f"{say_day(day)} ({zone_label(first)}; no time given)"
    if len(zones) > 1:
        there = at.astimezone(_zone(zones[1]))
        out["second_zone"] = zone_label(zones[1])
        out["in_second_zone"] = (f"{say_day(there.date())}, {say_time(there)} {zone_label(zones[1])}" if due_time else
                                 f"the day ends at {say_day(there.date())}, {say_time(there)} {zone_label(zones[1])}")
    return out


def today_in(con, as_of=None) -> dt.date:
    now = as_of if isinstance(as_of, dt.datetime) else (dt.datetime.fromisoformat(as_of) if as_of else dt.datetime.now(dt.timezone.utc))
    if now.tzinfo is None:
        now = now.replace(tzinfo=dt.timezone.utc)
    return now.astimezone(_zone(case_zones(con)[0])).date()


def upcoming(con, within_days=None, as_of=None) -> dict:
    """Clocks falling due today or later (in the case's first zone), nearest first, each in both zones with the days to go;
    with within_days, only those due within that many days. Clocks whose words don't name a plain day are counted apart."""
    zones = case_zones(con)
    today = today_in(con, as_of)
    if within_days is not None:
        try:
            within_days = int(within_days)
        except (TypeError, ValueError):
            raise ArepoError("Within how many days is a whole number.") from None
        if not 0 <= within_days <= 3650:
            raise ArepoError("Within how many days is a whole number from 0 to 3650.")
    # A window stays on the list until its last day has passed; its place in the order is its first day.
    rows = con.execute("SELECT * FROM clocks WHERE due_date IS NOT NULL AND (due_date >= ? OR (kind = 'window' AND ends_on >= ?)) AND "
                       + LIVE + " AND " + not_hidden("clock_id") + " ORDER BY due_date, clock_id", (today.isoformat(), today.isoformat())).fetchall()
    out = []
    for r in rows:
        days = max((dt.date.fromisoformat(r["due_date"]) - today).days, 0)
        if within_days is not None and days > within_days:
            continue
        due_time = r["due_time"]
        c = {"clock_id": r["clock_id"], "label": shown_label(con, r["label"]), "due_date": r["due_date"], "days_to_go": days,
             "as_written": r["due_text"], "second_zone_as_written": r["due_second_zone"],
             **both_zones(r["due_date"], due_time, zones), "source_status": r["source_status"]}
        if r["kind"] == "window":
            first, last = dt.date.fromisoformat(r["starts_on"]), dt.date.fromisoformat(r["ends_on"])
            c["window"] = {"from": say_day(first), "to": say_day(last), "ends_on": r["ends_on"],
                           "open_now": first <= today <= last}
        if r["owner"]:
            c["whose_move"] = r["owner"]
        out.append(c)
    out.sort(key=lambda c: (c["due_date"], c["clock_id"]))
    # A live clock whose day has passed hasn't been met, moved or vacated by a tick: it stays in sight as overdue rather
    # than dropping off (the outside review's C21). Those passed within OVERDUE_DAYS are listed; older ones are counted.
    passed = con.execute("SELECT * FROM clocks WHERE due_date IS NOT NULL AND due_date < ? AND NOT (COALESCE(kind, '') = 'window' AND COALESCE(ends_on, '') >= ?) AND "
                         + LIVE + " AND " + not_hidden("clock_id") + " ORDER BY due_date DESC, clock_id", (today.isoformat(), today.isoformat())).fetchall()
    overdue, older = [], 0
    for r in passed:
        last = dt.date.fromisoformat(r["ends_on"] if r["kind"] == "window" and r["ends_on"] else r["due_date"])
        late = (today - last).days
        if late > OVERDUE_DAYS:
            older += 1
            continue
        overdue.append({"clock_id": r["clock_id"], "label": shown_label(con, r["label"]), "due_date": r["due_date"], "days_overdue": late,
                        "as_written": r["due_text"], **both_zones(r["due_date"], r["due_time"], zones),
                        **({"whose_move": r["owner"]} if r["owner"] else {})})
    undated = [dict(clock_id=r["clock_id"], label=shown_label(con, r["label"]), as_written=r["due_text"],
                    **({"waits_for": r["condition_text"]} if r["condition_text"] else {}), **({"whose_move": r["owner"]} if r["owner"] else {}))
               for r in con.execute("SELECT clock_id, label, due_text, condition_text, owner FROM clocks WHERE due_date IS NULL AND "
                                    + LIVE + " AND " + not_hidden("clock_id") + " ORDER BY clock_id")]
    return {"today": say_day(today), "first_zone": zone_label(zones[0]), "within_days": within_days, "clocks": out,
            "overdue": {"count": len(overdue), "items": overdue, "older_still_open": older,
                        "note": (f"Live clocks whose day passed in the last {OVERDUE_DAYS} days with no tick saying they were met, moved or "
                                 "vacated. A ticked change of status takes one off." + (f" {older} older ones are still open too." if older else ""))},
            "no_plain_date": {"count": len(undated), "items": undated},
            "note": ("Clocks whose words don't name a plain day aren't placed in order: read them as written; a condition says "
                     "what it waits for. A window is placed by its first day and stays until its last. A clock whose day has "
                     "passed moves to 'overdue' until a tick says it was met, moved or vacated.")}


OVERDUE_DAYS = 30

# A clock counts (for the next clock, the 21-day check and the register) while its status is empty or 'open'. Any other
# status (vacated, done, met, moved), set by a ticked change, takes it off; its words and every version stay in the record.
LIVE = "(status IS NULL OR lower(trim(status)) IN ('', 'open', 'live'))"


def fill_due_dates(con) -> dict:
    """Work out the due day of every clock that doesn't have one yet (carried-over clocks), from its words. Returns counts."""
    done = left = 0
    for r in con.execute("SELECT clock_id, due_text FROM clocks WHERE due_date IS NULL AND from_proposal IS NULL AND version = 1").fetchall():
        day, time = parse_due(r["due_text"])
        if day:
            con.execute("UPDATE clocks SET due_date = ?, due_time = ? WHERE clock_id = ?", (day, time, r["clock_id"]))
            done += 1
        else:
            left += 1
    return {"clocks dated from their words": done, "clocks whose words don't name a plain day": left}
