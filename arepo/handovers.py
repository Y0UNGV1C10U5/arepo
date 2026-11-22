"""R143: the hand-over tray. When one lane needs something another lane owns, it leaves a request in the record instead of giving the
person a line to paste into the other chat. A hand-over is an ordinary open item (no new table, no new column) whose area is
'hand-over: <Lane name>', the lane it is FOR. It waits for that lane, not for the person: the person's own counts leave it out
(HANDOVER_SQL below is the one test for that). Closing it keeps the outcome and the words in the item's note, so the lane that sent it
can read the result."""
from __future__ import annotations

import datetime as _dt
import os
import re
import sqlite3

from . import drafts as dr
from . import hidden
from . import record
from .db import ArepoError, now
from .hidden import not_hidden
from .notes import what_is

PREFIX = "hand-over: "                 # an open item whose area starts like this is a hand-over; the rest of the area is the lane it is for
LANES_FOLDER = "Lanes"                 # <case folder>/Lanes/<lane name>/ holds each lane's chat folder
OUTCOMES = ("done", "not done")
RECENT_DAYS = 14                       # how long a closed hand-over still shows at session start
SHOWN = 10                             # rows per lane (and of recent closings) at session start

# For SQL: "this open item is a hand-over" and "it is not". Areas can be empty (NULL), so the second one allows for that.
HANDOVER_SQL = f"area LIKE '{PREFIX}%'"
NOT_HANDOVER_SQL = f"(area IS NULL OR area NOT LIKE '{PREFIX}%')"


def is_handover(area) -> bool:
    return str(area or "").startswith(PREFIX)


def lanes(con: sqlite3.Connection) -> list:
    """The lane names of this case: the sub-folders of <case folder>/Lanes/, as spelled there. Empty if the case has no Lanes folder."""
    base = os.path.join(dr.case_folder(con), LANES_FOLDER)
    if not os.path.isdir(base):
        return []
    return sorted(n for n in os.listdir(base) if not n.startswith(".") and os.path.isdir(os.path.join(base, n)))


def _lane(con, to_lane: str) -> str:
    names = lanes(con)
    if not names:
        raise ArepoError("This case has no Lanes folder, so there is no lane to hand anything to. Ask the person to set the lanes up, "
                         "or tell them what is needed in your own words.")
    want = str(to_lane or "").strip().lower()
    for n in names:
        if n.lower() == want:
            return n
    raise ArepoError(f"There is no lane called '{str(to_lane or '').strip()}' in this case. The lanes are: {', '.join(names)}.")


def _signed(con, who: str, what_for: str) -> str:
    """The name a hand-over or its closing is signed with: yours and your lane, never the person's own (what is recorded in his name is
    his word, and he has said nothing here)."""
    w = str(who or "").strip()
    if not w:
        raise ArepoError(f"Say who {what_for} it, signed as yourself and your lane, for example 'Hermes, Strategy lane'.")
    owner = hidden.owner(con).strip().lower()
    if re.search(r"(?<!\w)" + re.escape(owner) + r"(?!\w)", w.lower()):          # a whole name, any case, as the guard reads it: Andy, 'Andy (owner)', not Sandy
        raise ArepoError("A hand-over can't be recorded under the person's own name. Sign it as yourself and your lane, for example 'Hermes, Strategy lane'.")
    return w


def _about(con, about) -> list:
    ids = []
    for i in (about or []):
        i = str(i).strip()
        if not i or i in ids:
            continue
        hidden.refuse_if_hidden(con, i)
        if not what_is(con, i):
            raise ArepoError(f"There is nothing in the record numbered {i}, so a hand-over can't point at it. Check the number (open_by_number reads one) and try again.")
        ids.append(i)
    return ids


def hand_over(con: sqlite3.Connection, to_lane: str, what: str, handed_by: str, because: str = "", about=None) -> dict:
    lane = _lane(con, to_lane)
    who = _signed(con, handed_by, "is handing")
    wanted = str(what or "").strip()
    if not wanted:
        raise ArepoError("Say what you want the other lane to do, with its record number or file name.")
    ids = _about(con, about)
    why = str(because or "").strip()
    text = wanted + ((" " if wanted[-1] in ".!?" else ". ") + f"Because: {why}" if why else "")
    area = PREFIX + lane
    dup = con.execute("SELECT item_id FROM open_items WHERE status = 'open' AND area = ? AND text = ? ORDER BY item_id", (area, text)).fetchone()
    if dup:
        raise ArepoError(f"That is already waiting for the {lane} lane as {dup[0]}. It has not been added again.")
    iid = record.raise_item(con, text, who=who, area=area, note=("about: " + ", ".join(ids)) if ids else "")
    con.commit()
    return {"item_id": iid, "for_lane": lane, "about": ids,
            "say_to_the_person": f"Handed over to the {lane} lane as {iid}: it will see it when its chat starts, so there is nothing for you to paste."}


def _split_note(note) -> tuple:
    """(ids the hand-over is about, the closing words or '') from a hand-over's note: 'about: K13, DOC0966 | done: ...'."""
    parts = str(note or "").split(" | ")
    about = []
    if parts and parts[0].startswith("about: "):
        about = [x.strip() for x in parts.pop(0)[len("about: "):].split(",") if x.strip()]
    return about, " | ".join(parts).strip()


def _outcome(words: str) -> tuple:
    for o in OUTCOMES:                       # 'not done' first would matter only if 'done' were a prefix of it; it is not
        if words.startswith(o + ": "):
            return o, words[len(o) + 2:]
    return "", words


def _row(r) -> dict:
    about, words = _split_note(r["note"])
    out = {"item_id": r["item_id"], "for_lane": r["area"][len(PREFIX):], "handed_by": r["raised_by"], "handed_at": r["raised_at"],
           "what": r["text"], "about": about, "status": r["status"]}
    if r["status"] == "closed":
        o, w = _outcome(words)
        out.update({"closed_by": r["closed_by"], "closed_at": r["closed_at"], "outcome": o, "what_was_done": w})
    return out


def list_handovers(con: sqlite3.Connection, lane: str = "", status: str = "open") -> dict:
    if status not in ("open", "closed", "all"):
        raise ArepoError("status must be open, closed or all.")
    lane_name = _lane(con, lane) if str(lane or "").strip() else ""
    rows = [_row(r) for r in con.execute(
        f"SELECT * FROM open_items WHERE {HANDOVER_SQL} AND (? = 'all' OR status = ?) AND (? = '' OR area = ?) AND {not_hidden('item_id')} "
        "ORDER BY CAST(substr(item_id, 3) AS INTEGER)", (status, status, lane_name, PREFIX + lane_name if lane_name else ""))]
    counts = {}
    for r in rows:
        counts[r["for_lane"]] = counts.get(r["for_lane"], 0) + 1
    return {"handovers": rows, "count_by_lane": counts, "count": len(rows)}


def close_handover(con: sqlite3.Connection, item_id: str, closed_by: str, outcome: str, what_was_done: str, for_lane: str = "") -> dict:
    who = _signed(con, closed_by, "is closing")
    o = str(outcome or "").strip().lower()
    if o not in OUTCOMES:
        raise ArepoError("outcome must be 'done' or 'not done'.")
    words = str(what_was_done or "").strip()
    if not words:
        raise ArepoError("Say what was done" + (", or why it was not done." if o == "not done" else "."))
    iid = str(item_id or "").strip()
    hidden.refuse_if_hidden(con, iid)
    r = con.execute("SELECT area, status FROM open_items WHERE item_id = ?", (iid,)).fetchone()
    if not r:
        raise ArepoError(f"There is no hand-over {iid}.")
    if not is_handover(r["area"]):
        raise ArepoError(f"{iid} is an ordinary open item, not a hand-over: it is the person's to close, not this tool's.")
    its_lane = r["area"][len(PREFIX):]
    if str(for_lane or "").strip() and str(for_lane).strip().lower() != its_lane.lower():      # the guard holds a lane chat to its own lane by this name, so it must be the truth
        raise ArepoError(f"{iid} is for the {its_lane} lane, not {str(for_lane).strip()}: it is that lane's to close. Nothing was closed.")
    record.close_item(con, iid, who=who, note=f"{o}: {words}")          # refuses it if it is already closed
    con.commit()
    return {"item_id": iid, "for_lane": r["area"][len(PREFIX):], "outcome": o,
            "say_to_the_person": f"Closed hand-over {iid} as {o}."}


def session_part(con: sqlite3.Connection) -> dict:
    """session_start's `handovers` part: what waits for each lane (first SHOWN per lane, with a 'more' count), and what was closed lately."""
    rows = list_handovers(con, status="open")["handovers"]
    by_lane = {}
    for r in rows:
        by_lane.setdefault(r["for_lane"], []).append(r)
    waiting = {}
    for name, rs in by_lane.items():
        waiting[name] = {"count": len(rs), "items": [{k: r[k] for k in ("item_id", "what", "about", "handed_by", "handed_at")} for r in rs[:SHOWN]]}
        if len(rs) > SHOWN:
            waiting[name]["more"] = f"{len(rs) - SHOWN} more not shown: list_handovers(lane='{name}') lists them all"
    cutoff = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=RECENT_DAYS)).replace(microsecond=0).isoformat()
    closed = [r for r in list_handovers(con, status="closed")["handovers"] if (r.get("closed_at") or "") >= cutoff]
    closed.sort(key=lambda r: r["closed_at"], reverse=True)
    return {"open": {"count": len(rows), "by_lane": waiting},
            "closed_in_last_14_days": {"count": len(closed), "shown": min(len(closed), SHOWN),
                                       "items": [{k: r[k] for k in ("item_id", "for_lane", "outcome", "what_was_done", "handed_by")} for r in closed[:SHOWN]],
                                       **({"more": f"{len(closed) - SHOWN} more not shown: list_handovers(status='closed') lists them all"} if len(closed) > SHOWN else {})},
            "what_this_is": "Requests one lane has left for another. A lane takes in the ones addressed to it, does each or says why not, and closes it "
                            "with close_handover. They wait for a lane, not for the person, and are not counted as things with him."}


def waiting_by_lane(con: sqlite3.Connection) -> dict:
    """{count, by_lane} of open hand-overs, for the progress answer's separate key."""
    by = {}
    for r in con.execute(f"SELECT area FROM open_items WHERE status = 'open' AND {HANDOVER_SQL} AND {not_hidden('item_id')}"):
        by[r[0][len(PREFIX):]] = by.get(r[0][len(PREFIX):], 0) + 1
    return {"count": sum(by.values()), "by_lane": by}
