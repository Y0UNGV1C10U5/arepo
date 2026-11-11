"""Reports written straight from the record into the case folder's Outputs folder, and answers given against them.

A report is a new file, dated, in plain words, never written over anything; the log keeps its fingerprint. The list of
what's waiting on the person is one: they read it when they choose and answer by its numbers ("yes to 1 to 40, no to 41").
The log keeps which thing each number was, and each thing's fingerprint as it was listed, so an answer goes to exactly the
thing the person read: a list changed after it was written, a number the list doesn't have, or a thing that has changed or
been decided since, stops the whole answer and nothing is recorded. Only the command line records answers (it's his yes);
the record guard puts the command to him first, and the command names the list and the numbers he gave."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import sqlite3

from . import sight
from .db import ArepoError, audit, begin_write, sha256_file
from .drafts import case_folder, confined

OUTPUTS = "Outputs"
TITLES = {"waiting on you": "Waiting on you", "open register": "Open register"}
WRITTEN = "report-written"


def _now_in_case_zone(con) -> dt.datetime:
    from zoneinfo import ZoneInfo
    from .clocks import case_zones
    try:
        return dt.datetime.now(ZoneInfo(case_zones(con)[0]))
    except Exception:
        return dt.datetime.now(dt.timezone.utc)


def write_report(con: sqlite3.Connection, what: str, *, who: str) -> dict:
    """Write a report as a new dated file in the case folder's Outputs folder and log its fingerprint. Returns where it is
    and how much is in it, never the report itself: the person reads the file."""
    from .waiting import render, waiting_on_you
    what, who = (what or "").strip().lower(), " ".join((who or "").split())
    if what not in TITLES:
        raise ArepoError(f"The reports are: {', '.join(TITLES)}.")
    if not who:
        raise ArepoError("Say who is writing the report.")
    root = case_folder(con)
    folder = os.path.join(root, OUTPUTS)
    confined(con, os.path.join(folder, "report"))
    os.makedirs(folder, exist_ok=True)
    begin_write(con)                 # the list and its log entry come from one moment of the record
    try:
        at = _now_in_case_zone(con)
        said = f"{at.strftime('%A')} {at.day} {at.strftime('%B %Y, %I:%M %p').replace(' 0', ' ')} {at.strftime('%Z')}".strip()
        title = TITLES[what]
        detail = {"what": what}
        if what == "waiting on you":
            w = waiting_on_you(con)
            text = render(con, w, title, said)
            detail["count"] = w["count"]
            detail["items"] = {str(it["n"]): [it["group"], it["kind"], it["id"], it["fp"]] for it in w["items"]}
            summary = {"count": w["count"], "groups": [{k: g[k] for k in ("title", "count", "first", "last", "answer")} for g in w["groups"]]}
        else:
            from .progress import open_register, render_register
            text = f"# {title}\n\nWritten {said}, from the record as it stood then.\n\n" + render_register(open_register(con)) + "\n"
            summary = {}
        stem = f"{title} {at.strftime('%Y-%m-%d %H%M')} {at.strftime('%Z')}".strip()
        path, n = os.path.join(folder, stem + ".md"), 2
        while os.path.lexists(path):
            path, n = os.path.join(folder, f"{stem} ({n}).md"), n + 1
        confined(con, path)
        data = text.encode("utf-8")
        with open(path, "xb") as f:          # a new file, never over anything
            f.write(data)
        kept = os.path.relpath(path, root)
        audit(con, who, WRITTEN, kept, {**detail, "sha256": hashlib.sha256(data).hexdigest()})
        con.commit()
    except Exception:
        if con.in_transaction:
            con.rollback()
        raise
    return {"file": kept, "what": what, **summary,
            "message": f"Wrote {kept} in the case folder. Give the person its name; they read it when they choose"
                       + (" and answer by its numbers, and their yes and no go in with `arepo answer --list "
                          f"{sight.quoted(kept)} --yes 1-3 --no 4 --who NAME` (the record guard asks them first)." if what == "waiting on you" else ".")}


# ----------------------------------------------------------------------------------------------- answering by number
def numbers(words: str) -> set:
    """'1 to 40, 43', '1-40,43', '1–40 43' -> the set of numbers."""
    out = set()
    text = re.sub(r"\s*(?:-|–|—|\bto\b)\s*", "-", (words or "").strip().lower())
    for part in re.split(r"[,\s;]+", text):
        if not part or part == "and":
            continue
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m:
            raise ArepoError(f"'{part}' isn't a number or a range of numbers (like 1-40). Nothing was answered.")
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        if b < a or b - a > 5000:
            raise ArepoError(f"'{part}' isn't a range that runs upward. Nothing was answered.")
        out.update(range(a, b + 1))
    return out


def logged_list(con: sqlite3.Connection, list_file: str):
    """(the list's place in the case folder, what the log says it was) for a waiting-on-you list Arepo wrote and nobody has
    changed since."""
    root = case_folder(con)
    given = os.path.expanduser((list_file or "").strip())
    if not given:
        raise ArepoError("Say which list (its file name in Outputs).")
    tries = [given] if os.path.isabs(given) else [os.path.abspath(given), os.path.join(root, given), os.path.join(root, OUTPUTS, given)]
    path = next((p for p in tries if os.path.isfile(p)), None)
    if path is None:
        raise ArepoError(f"There's no list at {given}. Nothing was answered.")
    real = os.path.realpath(path)
    if os.path.commonpath([root, real]) != root:
        raise ArepoError(f"{given} isn't in the case folder, so it isn't a list Arepo wrote. Nothing was answered.")
    kept = os.path.relpath(real, root)
    row = con.execute(f"SELECT detail_json FROM audit WHERE action = '{WRITTEN}' AND object_id = ? ORDER BY seq DESC LIMIT 1",
                      (kept,)).fetchone()
    d = json.loads(row[0]) if row else None
    if not d or d.get("what") != "waiting on you":
        raise ArepoError(f"{kept} isn't a list of what's waiting that Arepo wrote, so its numbers can't be trusted. Write one "
                         "(report_to_file 'waiting on you') and answer against that. Nothing was answered.")
    if sha256_file(real) != d.get("sha256"):
        raise ArepoError(f"{kept} has changed since Arepo wrote it, so its numbers can't be trusted. Write a fresh list and answer "
                         "against that. Nothing was answered.")
    return kept, d


def _changed(n: int) -> ArepoError:
    return ArepoError(f"it has changed since the list was written, so the answer can't be sure it's to what you read. "
                      f"Leave {n} out, and answer it on a fresh list.")


def _one(con, n: int, entry: list, yes: bool, who: str, why: str, note: str) -> str:
    group, kind, ident, fp = entry
    if kind == "proposal":
        from .proposals import payload_sha
        from .record import decide_proposal
        p = con.execute("SELECT status, payload_json FROM proposals WHERE proposal_id = ?", (ident,)).fetchone()
        if not p:
            raise ArepoError("it isn't in the record any more.")
        if p["status"] != "pending":
            raise ArepoError(f"it was already {p['status']}.")
        if payload_sha(p["payload_json"]) != fp:
            raise _changed(n)
        decide_proposal(con, ident, accept=yes, who=who, note=note or why)
        return f"{n}: {'ticked in' if yes else 'rejected'}"
    if group == "rulings" and yes:
        from . import joins
        r = con.execute("SELECT status, version FROM rulings WHERE ruling_id = ?", (ident,)).fetchone()
        if not r or r["status"] != "waiting on Andy" or r["version"] != fp:
            raise _changed(n)
        joins.update_ruling(con, ident, who=who, why=why, status="in force", ticked=True, commit=False)
        return f"{n}: in force"
    if group == "evidence settled" and yes:
        from . import evidence
        e = con.execute("SELECT state, version FROM evidence_wanted WHERE item_id = ?", (ident,)).fetchone()
        if not e or e["state"] == "held" or e["version"] != fp:
            raise _changed(n)
        evidence.update_evidence(con, ident, who=who, why=why, state="held", ticked=True, commit=False)
        return f"{n}: held"
    raise ArepoError("a yes or no doesn't settle it: it needs your words. Answer it in a line and it'll be recorded that way.")


def answer(con: sqlite3.Connection, list_file: str, *, yes: str = "", no: str = "", who: str, note: str = "",
           ticked: bool = False) -> dict:
    """The person's yes and no, by number, against a list of what's waiting that Arepo wrote: proposals ticked in or rejected,
    rulings put in force, evidence marked held. All of it, or none."""
    who = " ".join((who or "").split())
    if not who:
        raise ArepoError("Say whose answers these are.")
    ys, ns = numbers(yes), numbers(no)
    if not (ys or ns):
        raise ArepoError("Say which numbers are yes and which are no. Nothing was answered.")
    if ys & ns:
        raise ArepoError(f"{', '.join(map(str, sorted(ys & ns)))} can't be both yes and no. Nothing was answered.")
    kept, d = logged_list(con, list_file)
    items = d.get("items") or {}
    missing = sorted(n for n in ys | ns if str(n) not in items)
    if missing:
        raise ArepoError(f"The list has no {', '.join(map(str, missing[:10]))}: it runs from 1 to {len(items)}. Nothing was answered.")
    if not ticked:
        sight.not_his_yet("Answering the list records his yes and no", kept,
                          f"arepo answer --list {sight.quoted(kept)}" + (f" --yes {_ranges(ys)}" if ys else "")
                          + (f" --no {_ranges(ns)}" if ns else "") + f" --who {sight.quoted(who)}")
    done = []
    begin_write(con)
    try:
        for n in sorted(ys | ns):
            try:
                done.append(_one(con, n, items[str(n)], n in ys, who, f"his {'yes' if n in ys else 'no'}, number {n} on {kept}", note))
            except ArepoError as e:
                undone = f" Nothing was answered: the {len(done)} before it are undone too." if done else " Nothing was answered."
                raise ArepoError(f"Number {n}: {e}{undone}") from None
        audit(con, who, "list-answered", kept, {"yes": _ranges(ys), "no": _ranges(ns), "note": note})
        con.commit()
    except Exception:
        if con.in_transaction:
            con.rollback()
        raise
    return {"list": kept, "answered": len(done), "lines": done,
            "message": f"Answered {len(done)} on {kept}: {len(ys)} yes, {len(ns)} no, signed by {who}."}


def _ranges(ns) -> str:
    """{1,2,3,7} -> '1-3,7'."""
    out, run = [], []
    for n in sorted(ns):
        if run and n == run[-1] + 1:
            run.append(n)
            continue
        if run:
            out.append(f"{run[0]}-{run[-1]}" if len(run) > 1 else str(run[0]))
        run = [n]
    if run:
        out.append(f"{run[0]}-{run[-1]}" if len(run) > 1 else str(run[0]))
    return ",".join(out)
