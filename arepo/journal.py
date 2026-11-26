"""R170: the case journal. A turn-by-turn condensed account of the person's chats with the AI, kept in the record beside it and
brought up at the start of every chat, so a new chat knows what was done, filed, agreed and left open in the others.

An entry is a row of open_items (no new table, no new column, as a hand-over is: R143) with its own number, JE1, JE2, ..., and
area 'journal: <chat id, 12 characters>:<turn number>:<start, whole seconds>'. That area is its key: the same turn condensed again
REPLACES the entry's words and never adds a second row. `text` holds the entry as plain lines; `note` holds it as JSON. Its status is
'closed' from the start: an entry never waits on anyone, so it is in no count of things with the person. It is written only by the
scheduled job (hermes/jobs/case_journal.py) through `arepo journal-add`; no plug tool writes it.

An entry is a machine's condensation of a chat. It is a reading aid: never a fact, never evidence, never cited by anything in the
record, and it needs no tick. Where it and the record differ, the record wins.

Out of view and erased: an entry is taken out of view, brought back and erased by its number like any open item. An entry that NAMES
something out of view (or erased) is left out by every reader here and counted; nothing is written for that, so it is back when the
thing is. Erasing a thing is refused until the entries naming it are named in the same erase (hidden._rests_on reads `naming`).
The numbers an entry names are worked out here from the record, never trusted from the job. A turn whose entry was erased is never
written again: the record's `journal_keys` list (key -> number, no words) remembers that the turn had an entry."""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
import sqlite3

from . import hidden
from .db import ArepoError, audit, begin_write, canonical, get_meta, next_id, now, retired_ids, set_meta
from .hidden import not_hidden

PREFIX = "journal: "
ID_PREFIX = "JE"
JOURNAL_SQL = f"area LIKE '{PREFIX}%'"
NOT_JOURNAL_SQL = f"(area IS NULL OR area NOT LIKE '{PREFIX}%')"
KEYS_META = "journal_keys"
START_CAP = 4000               # characters: the start page a new chat is handed
START_DAYS = 7                 # how far back the start page looks
TEXT_MAX = 600                 # a single field of an entry, in characters (the job's own limits are in words and far shorter)
ITEM_MAX = 400                 # one item of a list
LIST_MAX = 6                   # items in one list
AGREED_MAX = 12                # but one decision card can carry many answers, and each is his own choice
WHAT = ("The case journal: each turn of the chats, condensed by an AI from the chat log. A reading aid, never a case fact, never "
        "evidence, and nothing in the record cites it. 'Agreed' holds only what the person said yes to. Where it and the record "
        "differ, the record wins: open the paper before relying on a line about it.")
STRINGS = ("andy", "hillside", "gist")
LISTS = ("andy_did", "agreed", "ideas", "open")
TOUCHED = ("papers", "saved", "changed")
LABELS = (("Andy said", "andy"), ("Hillside did", "hillside"))
LIST_LABELS = (("Agreed", "agreed"), ("Andy did", "andy_did"), ("Ideas", "ideas"), ("Left open", "open"))
_TOKEN = re.compile(r"(?<![A-Za-z0-9])(?:PR-[0-9a-f]{6,}|[A-Z]{1,6}\d[A-Za-z0-9.]*)")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f​-‏‪-‮⁦-⁩]")


def is_journal(area) -> bool:
    return str(area or "").startswith(PREFIX)


# ----------------------------------------------------------------------------------------------------------- an entry's parts
def _clean(s, what: str, most: int) -> str:
    if s is None:
        return ""
    if not isinstance(s, str):
        raise ArepoError(f"{what} must be words, not {type(s).__name__}.")
    s = " ".join(_CONTROL.sub("", s).split())
    if len(s) > most:
        raise ArepoError(f"{what} is too long ({len(s)} characters; at most {most}).")
    return s


def _moment(v, what: str) -> _dt.datetime:
    try:
        if isinstance(v, bool):
            raise ValueError
        if isinstance(v, (int, float)):
            return _dt.datetime.fromtimestamp(float(v), _dt.timezone.utc)
        d = _dt.datetime.fromisoformat(str(v))
        return (d if d.tzinfo else d.replace(tzinfo=_dt.timezone.utc)).astimezone(_dt.timezone.utc)
    except (ValueError, TypeError, OverflowError, OSError):
        raise ArepoError(f"{what} must be a moment (ISO, with its zone, or seconds since 1970); got {v!r}.") from None


def _tidy(e, n: int) -> dict:
    """One entry as the job gave it, checked and cleaned. Raises ArepoError naming what is wrong."""
    where = f"Entry {n}"
    if not isinstance(e, dict):
        raise ArepoError(f"{where} isn't an entry (a set of named fields).")
    chat = _clean(e.get("chat"), f"{where}: chat", 200)
    if not chat or not re.fullmatch(r"[A-Za-z0-9_.\-]+", chat):
        raise ArepoError(f"{where}: say which chat it is from (the chat's id).")
    turn = e.get("turn")
    if isinstance(turn, bool) or not isinstance(turn, int) or turn < 1:
        raise ArepoError(f"{where}: turn must be a whole number from 1.")
    started = _moment(e.get("started"), f"{where}: started")
    ended = _moment(e.get("ended", e.get("started")), f"{where}: ended")
    out = {"v": 1, "key": f"{chat[:12]}:{turn}:{int(started.timestamp())}", "chat": chat,
           "chat_title": _clean(e.get("chat_title"), f"{where}: chat_title", 200), "lane": _clean(e.get("lane"), f"{where}: lane", 120),
           "turn": turn, "started": started.replace(microsecond=0).isoformat(), "ended": ended.replace(microsecond=0).isoformat()}
    through = e.get("through")
    out["through"] = through if isinstance(through, int) and not isinstance(through, bool) else None
    for k in STRINGS:
        out[k] = _clean(e.get(k), f"{where}: {k}", TEXT_MAX)
    for k in LISTS:
        v = e.get(k) or []
        if not isinstance(v, list):
            raise ArepoError(f"{where}: {k} must be a list.")
        most = AGREED_MAX if k == "agreed" else LIST_MAX
        if len(v) > most:
            raise ArepoError(f"{where}: {k} has too many items ({len(v)}; at most {most}).")
        out[k] = [x for x in (_clean(x, f"{where}: an item of {k}", ITEM_MAX) for x in v) if x]
    t = e.get("touched") or {}
    if not isinstance(t, dict):
        raise ArepoError(f"{where}: touched must be a set of lists (papers, saved, changed).")
    out["touched"] = {}
    for k in TOUCHED:
        v = t.get(k) or []
        if not isinstance(v, list):
            raise ArepoError(f"{where}: touched.{k} must be a list.")
        out["touched"][k] = list(dict.fromkeys(x for x in (_clean(x, f"{where}: an item of touched.{k}", 200) for x in v[:40]) if x))
    out["condensed"] = bool(e.get("condensed", True))
    out["model"] = _clean(e.get("model"), f"{where}: model", 80)
    over = e.get("over") or {}
    out["over"] = {str(k)[:40]: v for k, v in over.items() if isinstance(v, int) and not isinstance(v, bool)} if isinstance(over, dict) else {}
    if not any(out[k] for k in STRINGS) and not any(out[k] for k in LISTS):
        raise ArepoError(f"{where} has no words in it.")
    mentions = e.get("mentions") or []
    out["_mentions"] = [str(m)[:80] for m in mentions[:400]] if isinstance(mentions, list) else []
    return out


def _named(con: sqlite3.Connection, e: dict) -> list:
    """The record numbers this entry names: every token in its words, its papers and what the turn's tool calls named that IS something
    in the record (a thing of any kind, or a page). Worked out here; a list the job sends is not trusted."""
    words = " ".join([e[k] for k in STRINGS] + [x for k in LISTS for x in e[k]] + [x for k in TOUCHED for x in e["touched"][k]] + e["_mentions"])
    found = []
    for tok in dict.fromkeys(m.group(0).rstrip(".") for m in _TOKEN.finditer(words)):
        if tok.startswith(ID_PREFIX) and tok[len(ID_PREFIX):].isdigit():
            continue
        if hidden.kind_of(con, tok):
            found.append(tok)
    return sorted(found)


def render_entry(e: dict, zones=None) -> str:
    """The entry as plain lines: a heading (when, which chat, which turn), then only the labels that have something under them."""
    lines = [f"{_when(e, zones)} · chat {e['chat'][:4]} · turn {e['turn']}"]
    if not e.get("condensed", True):
        return lines[0] + "\nCould not be condensed."
    for label, k in LABELS:
        if e.get(k):
            lines.append(f"{label}: {e[k]}")
    for label, k in LIST_LABELS:
        if e.get(k):
            lines.append(f"{label}: " + " | ".join(e[k]))
    t = e.get("touched") or {}
    bits = []

    def some(xs, n):
        return ", ".join(xs[:n]) + (f" and {len(xs) - n} more" if len(xs) > n else "")

    if t.get("papers"):
        bits.append("papers " + some(t["papers"], 4))
    if t.get("saved"):
        bits.append("saved " + some(t["saved"], 1))
    if t.get("changed"):
        bits.append("changed: " + some(t["changed"], 4))
    if bits:
        lines.append("Papers and files: " + "; ".join(bits))
    return "\n".join(lines)


def _zones(con) -> list:
    from .clocks import case_zones
    return case_zones(con)


def _in_zone(iso: str, zone: str) -> _dt.datetime:
    from .clocks import _zone
    return _dt.datetime.fromisoformat(iso).astimezone(_zone(zone))


def _home(zones) -> str:
    """The zone the journal is told in: the person's own, which is the LAST of the case's zones (the first is the court's). A case
    with one zone has only that. The page Andy approved (25 November 2026) gave Brisbane first and Los Angeles in brackets."""
    return (zones or ["UTC"])[-1]


def _when(e: dict, zones) -> str:
    """'2026-11-24 23:19 Brisbane (11-24 05:19 Pacific)': the person's own zone, then the case's others."""
    from .clocks import zone_label
    zones = zones or ["UTC"]
    home = _home(zones)
    out = f"{_in_zone(e['started'], home).strftime('%Y-%m-%d %H:%M')} {zone_label(home)}"
    rest = [f"{_in_zone(e['started'], z).strftime('%m-%d %H:%M')} {zone_label(z)}" for z in zones if z != home]
    return out + (f" ({'; '.join(rest)})" if rest else "")


# ------------------------------------------------------------------------------------------------------------------ writing
def _ledger(con) -> dict:
    try:
        d = json.loads(get_meta(con, KEYS_META) or "{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def _sha(text: str, note: str) -> str:
    return hashlib.sha256(canonical(["journal entry", text, note]).encode("utf-8")).hexdigest()


def add_entries(con: sqlite3.Connection, entries, who: str) -> dict:
    """Write entries, all or none. A key already in the journal is replaced when its words differ and left when they don't; a key
    whose entry was erased for good is left erased. Doesn't commit. Returns the numbers added, replaced and unchanged."""
    w = str(who or "").strip()
    try:
        if not w:
            raise ArepoError("Say who is writing the journal (the job's own name).")
        owner = hidden.owner(con).strip().lower()
        if re.search(r"(?<!\w)" + re.escape(owner) + r"(?!\w)", w.lower()):
            raise ArepoError("A journal entry can't be written under the person's own name: it is a machine's condensation, not his word.")
        if not isinstance(entries, list) or not entries:
            raise ArepoError("Give a list of entries.")
        tidy = [_tidy(e, n) for n, e in enumerate(entries, 1)]
        keys = [e["key"] for e in tidy]
        if len(set(keys)) != len(keys):
            raise ArepoError("The same turn is in the list twice.")
        begin_write(con)
        zones = _zones(con)
        ledger = _ledger(con)
        out = {"added": [], "replaced": [], "unchanged": []}
        erased = []
        at = now()
        for e in tidy:
            e["ids"] = _named(con, e)
            e.pop("_mentions")
            text = render_entry(e, zones)
            note = canonical(e)
            area = PREFIX + e["key"]
            iid = ledger.get(e["key"])
            row = con.execute("SELECT item_id, text, note FROM open_items WHERE item_id = ?", (iid,)).fetchone() if iid else None
            if iid and row is None:                      # it had an entry, and the entry is gone: erased on the person's word
                erased.append(e["key"])
                continue
            detail = {"key": e["key"], "sha256": _sha(text, note), "ids": e["ids"]}
            if row is None:
                iid = next_id(con, "open_items", "item_id", ID_PREFIX)
                con.execute("INSERT INTO open_items(item_id, raised_at, raised_by, area, text, status, closed_at, closed_by, note) "
                            "VALUES (?,?,?,?,?, 'closed', ?,?,?)", (iid, at, w, area, text, at, w, note))
                ledger[e["key"]] = iid
                audit(con, w, "journal-add", iid, detail)
                out["added"].append(iid)
            elif (row["text"], row["note"]) == (text, note):
                out["unchanged"].append(iid)
            else:
                hidden.refuse_if_hidden(con, iid)        # an entry out of view is not rewritten behind the person's back
                con.execute("UPDATE open_items SET text = ?, note = ?, closed_at = ?, closed_by = ? WHERE item_id = ?", (text, note, at, w, iid))
                audit(con, w, "journal-replace", iid, detail)
                out["replaced"].append(iid)
        if out["added"]:
            set_meta(con, KEYS_META, canonical(ledger))
        if erased:
            out["left_erased"] = erased
        return out
    except ArepoError as e:
        if con.in_transaction:
            con.rollback()
        raise ArepoError(f"{e} Nothing was written.") from None


def keys(con: sqlite3.Connection) -> dict:
    """{key: {item_id, through}} for every turn that has (or had) an entry, for the job: what is done, and up to which message. A turn
    whose entry was erased stays in the list (through None), so it is not condensed again."""
    out = {k: {"item_id": i, "through": None} for k, i in _ledger(con).items()}
    for r in con.execute(f"SELECT item_id, area, note FROM open_items WHERE {JOURNAL_SQL}"):
        try:
            through = json.loads(r["note"] or "{}").get("through")
        except ValueError:
            through = None
        out[r["area"][len(PREFIX):]] = {"item_id": r["item_id"], "through": through}
    return out


# ------------------------------------------------------------------------------------------------------------------ reading
def _day(v, what: str):
    if v in (None, ""):
        return None
    try:
        return _dt.date.fromisoformat(str(v).strip())
    except ValueError:
        raise ArepoError(f"{what} must be a day written YYYY-MM-DD; got '{v}'.") from None


def _gone(con) -> set:
    """Every number that is out of view now or was erased for good."""
    return hidden.hidden_ids(con) | retired_ids(con)


def _load(con: sqlite3.Connection):
    """(entries in view, oldest first; how many were left out because they name something out of view)."""
    gone = _gone(con)
    zones = _zones(con)
    out, left = [], 0
    for r in con.execute(f"SELECT item_id, text, note FROM open_items WHERE {JOURNAL_SQL} AND {not_hidden('item_id')}"):
        try:
            e = json.loads(r["note"] or "")
        except ValueError:
            continue
        if not isinstance(e, dict) or "started" not in e:
            continue
        if set(e.get("ids") or []) & gone:
            left += 1
            continue
        e["item_id"], e["text"] = r["item_id"], r["text"]
        e["when"] = _when(e, zones)
        e["day"] = _in_zone(e["started"], _home(zones)).date().isoformat()
        out.append(e)
    out.sort(key=lambda e: (e["started"], e["chat"], e["turn"]))
    return out, left


def names_something_gone(con: sqlite3.Connection, item_id: str) -> bool:
    """True when this journal entry names something that is out of view now or erased: its words are then not shown."""
    r = con.execute(f"SELECT note FROM open_items WHERE item_id = ? AND {JOURNAL_SQL}", (item_id,)).fetchone()
    if not r:
        return False
    try:
        ids = set(json.loads(r[0] or "{}").get("ids") or [])
    except ValueError:
        return False
    return bool(ids & _gone(con))


def naming(con: sqlite3.Connection, ids) -> list:
    """The numbers of the journal entries that name any of these ids (for the take-out preview and the erase's own check)."""
    ids = set(ids)
    out = []
    for r in con.execute(f"SELECT item_id, note FROM open_items WHERE {JOURNAL_SQL}"):
        try:
            mine = set(json.loads(r["note"] or "{}").get("ids") or [])
        except ValueError:
            continue
        if mine & ids:
            out.append(r["item_id"])
    return sorted(out, key=lambda i: int(i[len(ID_PREFIX):]) if i[len(ID_PREFIX):].isdigit() else 0)


def _chats(entries: list) -> dict:
    """{label: {chat, title, entries, first, last}}: the label is the chat id's first four characters, which never shifts."""
    out = {}
    for e in entries:
        c = out.setdefault(e["chat"][:4], {"chat": e["chat"], "title": e.get("chat_title") or "(no title)", "entries": 0, "first": e["started"], "last": e["started"]})
        c["entries"] += 1
        c["last"] = max(c["last"], e["started"])
        if e.get("chat_title"):
            c["title"] = e["chat_title"]
    return out


def _public(e: dict) -> dict:
    keep = ("item_id", "key", "when", "day", "chat", "chat_title", "lane", "turn", "started", "andy", "hillside", "gist", "andy_did", "agreed",
            "ideas", "open", "touched", "ids", "through", "condensed", "text")
    return {k: e[k] for k in keep if k in e}


def entries(con: sqlite3.Connection, since=None, until=None, chat=None, contains=None, names=None, compact: bool = False) -> dict:
    """The journal, newest first. since/until: days (YYYY-MM-DD, in the person's own time zone, both included). chat: a chat's label or
    the start of its id. contains: words to find in an entry (any case). names: a record number the entry names. compact: each
    entry as its number, day, chat, turn and its own lines only."""
    lo, hi = _day(since, "since"), _day(until, "until")
    all_, left = _load(con)
    want = str(contains or "").strip().lower()
    chat = str(chat or "").strip()
    name = str(names or "").strip()
    rows, kept = [], []
    for e in all_:
        d = _dt.date.fromisoformat(e["day"])
        if (lo and d < lo) or (hi and d > hi) or (chat and not e["chat"].startswith(chat)):
            continue
        if want and want not in e["text"].lower() and want not in (e.get("gist") or "").lower():
            continue
        if name and name not in (e.get("ids") or []):
            continue
        rows.append(_public(e))
        kept.append(e)
    rows.reverse()
    if compact:                                  # for the plug: each entry once, as its own lines (the fields say the same again)
        rows = [{k: e[k] for k in ("item_id", "day", "chat", "turn", "text") if k in e} for e in rows]
    out = {"count": len(rows), "entries": rows, "chats": _chats(kept), "in_journal": len(all_), "what_this_is": WHAT}
    if left:
        out["left_out_naming_something_out_of_view"] = left
    return out


def open_entry(con: sqlite3.Connection, item_id: str) -> dict:
    hidden.refuse_if_hidden(con, item_id)
    r = con.execute(f"SELECT * FROM open_items WHERE item_id = ? AND {JOURNAL_SQL}", (item_id,)).fetchone()
    if not r:
        raise ArepoError(f"There's no journal entry {item_id}.")
    e = json.loads(r["note"] or "{}")
    for i in sorted(set(e.get("ids") or []) & _gone(con)):
        raise ArepoError(f"{item_id} is a journal entry that names {i}. " + hidden.notice(con, i) + " So this entry's words aren't shown either.")
    return {"item_id": item_id, "kind": "journal entry", "written_at": r["closed_at"], "written_by": r["raised_by"], "text": r["text"],
            "entry": {k: e.get(k) for k in ("key", "chat", "chat_title", "lane", "turn", "started", "ended", "andy", "hillside", "gist",
                                            "andy_did", "agreed", "ideas", "open", "touched", "ids", "model", "condensed", "over")},
            "what_this_is": WHAT}


# -------------------------------------------------------------------------------------------------------------- the start page
def _tag(e: dict, zones) -> str:
    return f"{_in_zone(e['started'], _home(zones)).strftime('%m-%d %H:%M')} [{e['chat'][:4]}]"


def _papers(con) -> list:
    from .drafts import list_drafts
    rows = list_drafts(con)["drafts"]
    rows.sort(key=lambda r: (r["changed_at"] or "", r["draft_id"]), reverse=True)
    return [f"- {r['draft_id']} ({r['status']}, changed {(r['changed_at'] or '')[:10]}): {_cut(r['title'], 80)}" for r in rows]


def _cut(s: str, n: int) -> str:
    """The words that fit in n characters, whole words only (a title, never an entry's own line)."""
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n].rsplit(" ", 1)[0].rstrip(" ,;:-")


def start_page(con: sqlite3.Connection, now=None, days: int = START_DAYS, cap: int = START_CAP) -> dict:
    """The short version every chat is handed at its start: each paper and its status (from the drafts lane, never from the journal),
    what the person did, what was agreed, what is still open (the newest entry of each chat), and a line per entry since `days` ago.
    Kept under `cap` characters by leaving out whole older lines, never cutting one. Computed; no AI."""
    zones = _zones(con)
    from .clocks import zone_label
    all_, left = _load(con)
    now = _moment(now, "now") if now is not None else _dt.datetime.now(_dt.timezone.utc)
    cutoff = (now - _dt.timedelta(days=days)).replace(microsecond=0).isoformat()
    recent = [e for e in all_ if e["started"] >= cutoff]
    recent.sort(key=lambda e: (e["started"], e["turn"]), reverse=True)
    if not all_:
        page = ("# Case journal: where things stand\nA reading aid, never a case fact; the record wins.\n\nNo entries yet: the journal job "
                "has not written any" + (f" in view ({left} name something out of view)" if left else "") + ". Rely on the record and ask the person.")
        return {"page": page, "chars": len(page), "entries_in_journal": 0, "lines_left_out": 0}
    did, agreed, lines = [], [], []
    for e in recent:
        did += [f"- {_tag(e, zones)} {x}" for x in e.get("andy_did") or []]
        agreed += [f"- {_tag(e, zones)} {x}" for x in e.get("agreed") or []]
        if e.get("gist") or e.get("andy"):
            lines.append(f"- {_tag(e, zones)} {e.get('gist') or e.get('andy')}")
    still, seen = [], set()
    for e in recent:
        if e["chat"] in seen:
            continue
        seen.add(e["chat"])
        still += [f"- [{e['chat'][:4]}] {x}" for x in (e.get("open") or [])[:2]]
    home = _home(zones)
    since_day = _in_zone(cutoff, home).strftime("%Y-%m-%d")
    newest = _in_zone(all_[-1]["started"], home).strftime("%Y-%m-%d %H:%M")
    secs = [["Papers in play (status from the drafts lane)", _papers(con), 4],
            [f"What Andy has done (last {days} days, newest first)", did, 6],
            [f"Agreed (last {days} days, newest first)", agreed, 5],
            ["Still open (the newest entry of each chat)", still, 4],
            [f"Entries since {since_day} (newest first)", lines, 5]]
    chats = _chats(recent or all_[-1:])
    legend = "Chats: " + "; ".join(f"{k} = {_cut(v['title'], 44)}" for k, v in chats.items())
    dropped = 0

    def build() -> str:
        t = ("# Case journal: where things stand\n"
             f"Condensed by AI from the chats up to {newest} {zone_label(home)} (all times {zone_label(home)}); a reading aid, never a case fact. The record wins: "
             "open a paper before relying on a line about it.\n\n")
        for head, ls, _ in secs:
            t += f"## {head}\n" + ("\n".join(ls) if ls else "- nothing") + "\n\n"
        t += legend + "\n" + f"{len(all_)} entries in the journal. Read more with read_journal (since, until, chat, contains)."
        if dropped:
            t += f" {dropped} older lines left out of this page to keep it short."
        if left:
            t += f" {left} entries not shown: they name something out of view."
        return t

    while len(build()) > cap:
        cand = [s for s in secs if len(s[1]) > s[2]] or [s for s in secs if len(s[1]) > 1]
        if not cand:
            break
        fullest = max(cand, key=lambda s: sum(len(x) for x in s[1]))
        fullest[1].pop()                              # its oldest line
        dropped += 1
    page = build()
    return {"page": page, "chars": len(page), "entries_in_journal": len(all_), "lines_left_out": dropped}


def session_part(con: sqlite3.Connection) -> dict:
    """session_start's `journal` part: the start page, first in the answer and never left out for length."""
    p = start_page(con)
    return {"start_page": p["page"], "entries_in_journal": p["entries_in_journal"], "what_this_is": WHAT,
            "read_more": "read_journal reads the entries themselves (since, until, chat, contains); journal_start gives this page again."}


def render_journal(con: sqlite3.Connection, got: dict) -> str:
    """The entries of `entries()` as a page for a person: newest day first, a day's entries in order."""
    L = ["# Case journal", WHAT, ""]
    if got.get("chats"):
        L += ["Chats: " + "; ".join(f"{k} = {v['title']}" for k, v in got["chats"].items()), ""]
    days = {}
    for e in got["entries"]:
        days.setdefault(e["day"], []).append(e)
    for d in sorted(days, reverse=True):
        L += [f"## {_dt.date.fromisoformat(d).strftime('%A %d %B %Y')}", ""]
        for e in sorted(days[d], key=lambda e: (e["started"], e["turn"])):
            L += [f"{e['item_id']}  {e['text']}", ""]
    if not got["entries"]:
        L.append("No entries.")
    if got.get("left_out_naming_something_out_of_view"):
        L.append(f"{got['left_out_naming_something_out_of_view']} entries not shown: they name something out of view.")
    return "\n".join(L).rstrip() + "\n"
