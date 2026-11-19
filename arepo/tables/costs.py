"""Costs: what Andy has paid and what is claimed from the other side, each tied to proof in the record (record format 12).

A working record, like evidence wanted: every version kept, fingerprinted in the log, never a fact's source (arepo/lanes.py). Each row
names the document in the record that proves it (proof_doc, required and resolving; proof_stamp, if given, is a page of that document).

Money, in short:
  * An amount is whole cents, read from text by Decimal. A float, a bare number, a third decimal place or a sign is refused: no amount
    is ever rounded or guessed (parse_amount).
  * Totals are worked out when read, from the integers in the rows, and never stored (totals). Currencies are never added together.
  * Direction and status agree; 'allowed' and 'reduced' need the amount allowed and the page of the ruling that allowed it.
  * Any lane may read the amounts (list_costs, open_cost). The automatic summaries (the check, session start, progress) say only HOW
    MANY rows there are, never an amount (Andy's decision 2); nothing here puts money in search or in the log (the log holds a
    fingerprint of each version).
  * A bulk add is all or none.
Changed by the Settlement lane only (the guard's part). Withdrawing a claim takes it out of play, so it is the command line's, on his yes."""
from __future__ import annotations

import re
import sqlite3
from decimal import Decimal, InvalidOperation
from typing import Optional, Union

from .. import lanes, sight
from ..clocks import check_date
from ..db import ArepoError, audit, begin_write, next_id
from ..hidden import is_hidden, not_hidden, refuse_if_hidden
from ..lanes import CLEAR, COST, clean

LANE = COST

DIRECTIONS = ("paid by us", "claimed from other side")
STATUSES_BY_DIRECTION = {"paid by us": ("paid", "refunded"),
                         "claimed from other side": ("claimed", "allowed", "reduced", "disallowed", "recovered", "withdrawn")}
STATUSES = ("paid", "refunded", "claimed", "allowed", "reduced", "disallowed", "recovered", "withdrawn")
DEFAULT_STATUS = {"paid by us": "paid", "claimed from other side": "claimed"}
WITHDRAWN = "withdrawn"
WITH_ALLOWED = ("allowed", "reduced", "recovered", WITHDRAWN)                  # statuses that may carry an amount allowed
WITH_RULING = ("allowed", "reduced", "disallowed", "recovered", WITHDRAWN)     # statuses that may carry the page of a ruling
NEED_RULING = ("allowed", "reduced")
CATEGORIES = "filing fee, service of process, deposition and transcript, copying, travel, witness fee, interpreter, other"
LOOKS_LIKE = "Costs are numbered CT1, CT2 ...; 'arepo costs' lists them."
MAX_CENTS = 99_999_999_999_999                    # 999,999,999,999.99: far below what a 64-bit total can hold even a hundred times over
BATCH = 100                                       # the most rows in one bulk add (the same limit as a batch of suggestions)
FIELDS = ("direction", "category", "description", "amount", "currency", "incurred_on", "payee", "proof_doc", "proof_stamp", "status",
          "allowed", "ruling_stamp", "paid_on", "came_from")          # the names a row is given in, by the person or the tool
NULLABLE = ("payee", "proof_stamp", "paid_on", "came_from", "ruling_stamp")      # an empty string empties these (update); allowed too
_TEXT_AMOUNT = re.compile(r"\$?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d*))?")
_LOOKS_NUMERIC = re.compile(r"[\d.,$\s+\-eE]+")
_CURRENCY = re.compile(r"[A-Z]{3}")


# ------------------------------------------------------------------------------------------------------------------ amounts
def _not_text(what: str) -> ArepoError:
    return ArepoError(f"{what} must be given as text, like '125.00' (at most two decimal places; never a float or a bare number, so nothing is "
                      "rounded or guessed). Nothing was changed.")


def _two_places(what: str) -> ArepoError:
    return ArepoError(f"{what} can have two places after the point at most (whole cents); more than two is never rounded. Nothing was changed.")


def parse_amount(value, what: str = "The amount") -> int:
    """Whole cents from an amount given as text ('125.00', '125', '$1,250.50') or as a Decimal. Refuses a float, an int, a bool, a sign,
    exponents, NaN, anything with more than two decimal places and anything over 999,999,999,999.99."""
    if isinstance(value, Decimal):
        if not value.is_finite() or value < 0:
            raise ArepoError(f"{what} must be an amount of money, 0 or more. Nothing was changed.")
        d = value
    elif isinstance(value, str):
        s = value.strip()
        m = _TEXT_AMOUNT.fullmatch(s)
        if not m:
            if s and _LOOKS_NUMERIC.fullmatch(s):
                raise _not_text(what)
            raise ArepoError(f"{what} must be given as text like '125.00': digits, with a point and at most two decimal places. Nothing was changed.")
        if m.group(1) is not None and len(m.group(1)) == 0:
            raise ArepoError(f"{what} '{s}' has a point with no cents after it: write '125' or '125.00'. Nothing was changed.")
        if m.group(1) is not None and len(m.group(1)) > 2:
            raise _two_places(what)
        d = Decimal(s.lstrip("$").replace(",", ""))
    else:
        raise _not_text(what)
    if d > Decimal(MAX_CENTS) / 100:
        raise ArepoError(f"{what} is more than Arepo holds (999,999,999,999.99). Nothing was changed.")
    try:
        exact = d.quantize(Decimal("0.01")) == d
    except InvalidOperation:
        exact = False
    if not exact:
        raise _two_places(what)
    return int(d.scaleb(2))


def money(cents) -> str:
    """Whole cents written back as dollars and cents: 12500 is '125.00'. Exact, by integer arithmetic."""
    cents = int(cents)
    sign, cents = ("-", -cents) if cents < 0 else ("", cents)
    return f"{sign}{cents // 100}.{cents % 100:02d}"


# ------------------------------------------------------------------------------------------------------------------ checking a row
def _agree(direction: str, status: str) -> None:
    ok = STATUSES_BY_DIRECTION[direction]
    if status not in ok:
        raise ArepoError(f"A cost '{direction}' has the status {' or '.join(ok) if len(ok) == 2 else ', '.join(ok[:-1]) + ' or ' + ok[-1]}, "
                         f"not '{status}': direction and status must agree. Nothing was changed.")


def _document(con, doc_id: str, what: str, newly: bool):
    row = con.execute("SELECT doc_id, file_name, status FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
    if not row:
        raise ArepoError(f"{doc_id} isn't a document in the record, so it can't be the {what}. Give a document number like DOC0042.")
    if row["status"] != "in record":
        raise ArepoError(f"{doc_id} is still in the intake tray, not yet in the record, so it can't be the {what}: finish its intake first.")
    if newly:
        refuse_if_hidden(con, doc_id)
    return row


def _page(con, stamp: str, what: str, newly: bool):
    row = con.execute("SELECT p.stamp, p.doc_id, d.status FROM pages p JOIN documents d ON d.doc_id = p.doc_id WHERE p.stamp = ?", (stamp,)).fetchone()
    if not row:
        raise ArepoError(f"{stamp} isn't a page in the record, so it can't be the {what}. Give a page stamp like HILL000123.")
    if row["status"] != "in record":
        raise ArepoError(f"{stamp} is a page of {row['doc_id']}, which is still in the intake tray, not yet in the record, so it can't be the {what}.")
    if newly:
        refuse_if_hidden(con, stamp)
    return row


def _check_values(con, v: dict, old=None) -> None:
    """v: the whole row's versioned values as they would stand. old: the row as it stands (an update): a paper that has not changed is not
    asked again whether it is out of view. Raises a plain refusal."""
    if not v["category"]:
        raise ArepoError("Say the category (as a cost memorandum would name it: " + CATEGORIES + ").")
    if not v["description"]:
        raise ArepoError("Say the description: what it was for, in a line.")
    if v["direction"] not in DIRECTIONS:
        raise ArepoError(f"The direction is one of: {', '.join(DIRECTIONS)}.")
    if v["status"] not in STATUSES:
        raise ArepoError(f"The status is one of: {', '.join(STATUSES)}.")
    _agree(v["direction"], v["status"])
    if not v["currency"] or not _CURRENCY.fullmatch(v["currency"]):
        raise ArepoError("The currency is a three-letter code like USD.")
    v["incurred_on"] = check_date(v["incurred_on"], "incurred_on")
    if v["paid_on"]:
        v["paid_on"] = check_date(v["paid_on"], "paid_on")
    amount, allowed, status = v["amount_cents"], v["allowed_cents"], v["status"]
    who_is = "cost paid by us" if v["direction"] == DIRECTIONS[0] else f"{status} claim"
    if allowed is not None and status not in WITH_ALLOWED:
        raise ArepoError(f"A {who_is} has no allowed amount: an amount allowed belongs to a claim the court has allowed or reduced. "
                         "Leave it out (or empty it with allowed='').")
    if v["ruling_stamp"] and status not in WITH_RULING:
        raise ArepoError(f"A {who_is} has no ruling page: a ruling belongs to a claim the court has ruled on. Leave it out (or empty it with ruling_stamp='').")
    if status in NEED_RULING:
        if allowed is None:
            raise ArepoError(f"A claim marked {status} needs the amount allowed (allowed) and the page of the ruling that allowed it (ruling_stamp).")
        if not v["ruling_stamp"]:
            raise ArepoError(f"A claim marked {status} needs the page of the ruling that allowed it (ruling_stamp): without it, nothing shows the court said so.")
    if allowed is not None:
        if status == "reduced" and allowed >= amount:
            raise ArepoError("A reduced claim's amount allowed must be less than the amount claimed.")
        if allowed > amount:
            raise ArepoError("The amount allowed can't be more than the amount claimed.")
    # the paper: required, in the record, and a page of it
    if not v["proof_doc"]:
        raise ArepoError("A cost needs proof: the document in the record that shows it (the receipt, invoice, order or memorandum). "
                         "Give proof_doc (a document number like DOC0042); with no proof, nothing is written.")
    _document(con, v["proof_doc"], "proof of a cost", old is None or old["proof_doc"] != v["proof_doc"])
    if v["proof_stamp"]:
        p = _page(con, v["proof_stamp"], "proof page", old is None or old["proof_stamp"] != v["proof_stamp"])
        if p["doc_id"] != v["proof_doc"]:
            raise ArepoError(f"{v['proof_stamp']} isn't a page of {v['proof_doc']} (it is a page of {p['doc_id']}): the proof page must be inside the proof document.")
    if v["ruling_stamp"]:
        _page(con, v["ruling_stamp"], "page of the ruling", old is None or old["ruling_stamp"] != v["ruling_stamp"])


# ------------------------------------------------------------------------------------------------------------------ writing
def _link(con, cost_id: str, links, who: str) -> list:
    from ..notes import what_is
    targets = [t.strip() for t in links or [] if t and t.strip()]
    bad = [t for t in targets if what_is(con, t) in (None, "cost")]
    if bad:
        raise ArepoError(f"Can't link {', '.join(bad)}: not in the record or workbench, or another cost. A cost relates to a docket entry, discovery item, draft or front.")
    added = lanes.link(con, cost_id, targets, who)
    if added:
        audit(con, who, "cost-link", cost_id, {"targets": added})
    return added


def _index(con, cost_id: str) -> None:
    from ..search import reindex
    reindex(con, cost_id)          # words only: the description, category and payee. Money never goes in search.


def _insert(con, given: dict, who: str) -> str:
    unknown = sorted(set(given) - set(FIELDS) - {"links"})
    if unknown:
        raise ArepoError(f"Unknown {'column' if len(unknown) == 1 else 'columns'}: {', '.join(unknown)}. A cost has: {', '.join(FIELDS)}, links.")
    for k, x in given.items():       # words are text (an amount may also be a number); not a list or a dict, and no lone surrogate
        if k == "links":
            if x is not None and not (isinstance(x, (list, tuple)) and all(isinstance(i, str) for i in x)):
                raise ArepoError("links must be a list of numbers like DK3 or F0040.")
            x = list(x or [])
        elif k in ("amount", "allowed") and isinstance(x, (int, float, Decimal)) and not isinstance(x, bool):
            continue
        elif x is not None and not isinstance(x, str):
            raise ArepoError(f"{k} must be text, not {type(x).__name__}.")
        for t in ([x] if isinstance(x, str) else x if isinstance(x, list) else []):
            try:
                t.encode("utf-8")
            except UnicodeEncodeError:
                raise ArepoError(f"{k} holds a character that can't be written down (a broken half of a pair). Take it out or re-copy the words.") from None
    v = {k: clean(given.get(k)) if isinstance(given.get(k), str) or given.get(k) is None else given.get(k) for k in FIELDS}
    v["currency"] = (v["currency"] or "USD").upper() if isinstance(v["currency"], (str, type(None))) else v["currency"]
    v["direction"] = v["direction"] or ""
    if v["status"] is None and v["direction"] in DEFAULT_STATUS:
        v["status"] = DEFAULT_STATUS[v["direction"]]
    v["status"] = v["status"] or ""
    if v["status"] == WITHDRAWN:
        raise ArepoError("A new cost can't start with the status withdrawn: withdrawing a claim takes it out of play, which is Andy's call "
                         "(arepo cost-edit). Add it as claimed.")
    if not v["incurred_on"]:
        raise ArepoError("Say when it was incurred (incurred_on, YYYY-MM-DD).")
    if v["amount"] is None:
        raise ArepoError("Say the amount, as text like '125.00'.")
    v["amount_cents"] = parse_amount(v["amount"])
    v["allowed_cents"] = None if v["allowed"] is None else parse_amount(v["allowed"], "The allowed amount")
    v["category"], v["description"] = v["category"] or "", v["description"] or ""
    v["proof_doc"] = v["proof_doc"] or ""
    _check_values(con, v)
    cid = next_id(con, "costs", "cost_id", "CT")
    lanes.insert(con, COST, cid, v, who=who, why="filed")
    _link(con, cid, given.get("links"), who)
    _index(con, cid)
    return cid


def add_cost(con: sqlite3.Connection, *, direction, category, description, amount, incurred_on, proof_doc, who, payee=None, proof_stamp=None,
             paid_on=None, status=None, currency="USD", allowed=None, ruling_stamp=None, came_from=None, links=(), commit: bool = True) -> str:
    """Add one cost (version 1) and return its number. Nothing is written unless every check passes."""
    who = (who or "").strip()
    if not who:
        raise ArepoError("Say who is adding the cost: a person's name, or the AI's.")
    given = dict(direction=direction, category=category, description=description, amount=amount, incurred_on=incurred_on, proof_doc=proof_doc,
                 payee=payee, proof_stamp=proof_stamp, paid_on=paid_on, status=status, currency=currency, allowed=allowed,
                 ruling_stamp=ruling_stamp, came_from=came_from, links=links)
    begin_write(con)
    try:
        cid = _insert(con, given, who)
        if commit:
            con.commit()
        return cid
    except Exception:
        if commit:
            con.rollback()
        raise


def add_costs(con: sqlite3.Connection, rows, *, who: str, commit: bool = True) -> list:
    """Add up to 100 costs, all or none: one bad row (named by its place in the list) and nothing is written, not even a number used."""
    who = (who or "").strip()
    if not who:
        raise ArepoError("Say who is adding the costs: a person's name, or the AI's.")
    if not isinstance(rows, (list, tuple)) or not rows:
        raise ArepoError("Give the costs as a list of rows, each with its direction, category, description, amount, incurred_on and proof_doc. Nothing was added.")
    if len(rows) > BATCH:
        raise ArepoError(f"{len(rows)} at once is more than {BATCH}: send them in parts. Nothing was added.")
    begin_write(con)
    try:
        ids = []
        for n, r in enumerate(rows, start=1):
            if not isinstance(r, dict):
                raise ArepoError(f"Row {n} isn't a set of fields (direction, category, description, amount, ...). Nothing was added.")
            try:
                ids.append(_insert(con, r, who))
            except ArepoError as e:
                raise ArepoError(f"Row {n}: {e} Nothing was added.") from None
        if commit:
            con.commit()
        return ids
    except Exception:
        if commit:
            con.rollback()
        raise


def update_cost(con: sqlite3.Connection, cost_id: str, *, who: str, why: str, direction=None, category=None, description=None, amount=None,
                currency=None, incurred_on=None, payee=None, proof_doc=None, proof_stamp=None, status=None, allowed=None, ruling_stamp=None,
                paid_on=None, came_from=None, add_links=(), commit: bool = True, ticked: bool = False) -> dict:
    """Change a cost by adding a version (only what is given changes; '' empties payee, proof_stamp, paid_on, came_from, allowed, ruling_stamp).
    The whole row must still be right: direction and status agree, a ruled claim has its amount and page, the proof is in the record.
    Withdrawing a claim takes it out of play, so it is done only with ticked=True (the command line, on Andy's yes)."""
    who, why = lanes.who_why(who, why, "changing the cost")
    given = dict(direction=direction, category=category, description=description, currency=currency, incurred_on=incurred_on, payee=payee,
                 proof_doc=proof_doc, proof_stamp=proof_stamp, status=status, ruling_stamp=ruling_stamp, paid_on=paid_on, came_from=came_from)
    begin_write(con)
    try:
        old = lanes.must_get(con, COST, cost_id, LOOKS_LIKE)
        new = {f: old[f] for f in COST.fields}
        for k, g in given.items():
            if g is None:
                continue
            if isinstance(g, str):
                g = g.strip()
                new[k] = clean(g) if (g or k in NULLABLE) else ""        # an empty required word is refused below, by name
            else:
                new[k] = g
        if amount is not None:
            new["amount_cents"] = parse_amount(amount)
        if allowed is not None:
            new["allowed_cents"] = None if isinstance(allowed, str) and not allowed.strip() else parse_amount(allowed, "The allowed amount")
        if new["status"] == WITHDRAWN and old["status"] != WITHDRAWN and not ticked:
            sight.refuse("Withdrawing it", cost_id, f"arepo cost-edit {cost_id} --status withdrawn --who \"Andy\" --why {sight.quoted(why)}")
        v = {**new, "category": new["category"] or "", "description": new["description"] or "", "currency": (new["currency"] or "").upper(),
             "incurred_on": new["incurred_on"] or "", "proof_doc": new["proof_doc"] or "", "status": new["status"] or "", "direction": new["direction"] or ""}
        _check_values(con, v, old)
        changes = {f: (CLEAR if v[f] is None else v[f]) for f in COST.fields if v[f] != old[f]}
        version = lanes.update(con, COST, cost_id, changes, who=who, why=why) if changes else None
        if version:
            _index(con, cost_id)
        added = _link(con, cost_id, add_links, who) if add_links else []
        if not version and not added:
            raise ArepoError(f"There's nothing to change in {cost_id}: give a new value for something, or a link.")
        if commit:
            con.commit()
        row = lanes.get(con, COST, cost_id)
        return {"cost_id": cost_id, "version": row["version"], "status": row["status"], "links_added": added,
                "message": f"{cost_id} is now at version {row['version']}, {row['status']}. Every earlier version is kept."}
    except Exception:
        if commit:
            con.rollback()
        raise


# ------------------------------------------------------------------------------------------------------------------ reading
def _shape(r) -> dict:
    out = {k: r[k] for k in r.keys()}
    out["amount"] = money(r["amount_cents"])
    out["allowed"] = money(r["allowed_cents"]) if r["allowed_cents"] is not None else None
    return out


def open_cost(con: sqlite3.Connection, cost_id: str, history: bool = False) -> dict:
    from . import NOT_A_FACT
    from ..notes import what_is
    r = lanes.must_get(con, COST, cost_id, LOOKS_LIKE)
    out = _shape(r)
    doc = con.execute("SELECT doc_id, file_name, status FROM documents WHERE doc_id = ?", (r["proof_doc"],)).fetchone()
    out["proof"] = {"doc_id": r["proof_doc"], "file_name": doc["file_name"] if doc else None, "in_record": bool(doc and doc["status"] == "in record"),
                    "page": r["proof_stamp"], "ruling_page": r["ruling_stamp"]}
    out["links"] = [{"id": x[0], "is": "(taken out of view)" if is_hidden(con, x[0]) else what_is(con, x[0]) or "missing"}
                    for x in con.execute("SELECT target_id FROM lane_links_now WHERE from_id = ? ORDER BY added_at, target_id", (cost_id,))]
    versions = lanes.versions(con, COST, cost_id, history)
    if history:
        for v in versions:
            v["amount"] = money(v["amount_cents"])
            v["allowed"] = money(v["allowed_cents"]) if v["allowed_cents"] is not None else None
    out["versions"] = versions
    out["note"] = (NOT_A_FACT + " A cost is an index over the paper that proves it, not the proof itself. Amounts are whole cents (amount_cents); "
                   "totals are worked out when asked.")
    return out


def open_one(con, row_id: str, history: bool = False) -> dict:
    return open_cost(con, row_id, history)


def _where(direction, status) -> tuple:
    sql, args = " WHERE " + not_hidden("cost_id"), []
    if direction:
        sql += " AND direction = ?"
        args.append(direction)
    if status:
        sql += " AND status = ?"
        args.append(status)
    return sql, args


def _choose(direction, status) -> tuple:
    direction = (direction or "").strip() or None
    status = (status or "all").strip().lower()
    if direction is not None and direction not in DIRECTIONS:
        raise ArepoError(f"The direction is one of: {', '.join(DIRECTIONS)}.")
    if status != "all" and status not in STATUSES:
        raise ArepoError(f"The status is 'all' or one of: {', '.join(STATUSES)}.")
    return direction, status


def totals(con: sqlite3.Connection, direction=None, status=None) -> dict:
    """Totals worked out now from the rows (whole cents, summed as integers), by direction, status and currency, over what is in view and
    matches the filter. Nothing is stored. Currencies are never added together."""
    direction, status = _choose(direction, status)
    sql, args = _where(direction, None if status == "all" else status)
    order = {s: i for i, s in enumerate(STATUSES)}
    rows = con.execute("SELECT direction, status, currency, count(*) AS n, sum(amount_cents) AS a, sum(allowed_cents) AS al FROM costs" + sql +
                       " GROUP BY direction, status, currency", args).fetchall()
    by = []
    for r in sorted(rows, key=lambda r: (DIRECTIONS.index(r["direction"]), order[r["status"]], r["currency"])):
        a, al = int(r["a"] or 0), int(r["al"] or 0)
        by.append({"direction": r["direction"], "status": r["status"], "currency": r["currency"], "count": r["n"],
                   "amount_cents": a, "amount": money(a), "allowed_cents": al, "allowed": money(al)})
    paid, claimed = {}, {}
    for b in by:
        if b["direction"] == DIRECTIONS[0]:
            p = paid.setdefault(b["currency"], {"paid_cents": 0, "refunded_cents": 0})
            p["paid_cents" if b["status"] == "paid" else "refunded_cents"] += b["amount_cents"]
        else:
            c = claimed.setdefault(b["currency"], {"claimed_cents": 0, "allowed_cents": 0, "still_claimed_cents": 0})
            if b["status"] != WITHDRAWN:
                c["claimed_cents"] += b["amount_cents"]
            if b["status"] in NEED_RULING:
                c["allowed_cents"] += b["allowed_cents"]
            if b["status"] == "claimed":
                c["still_claimed_cents"] += b["amount_cents"]
    paid_out = [{"currency": cur, "paid_cents": p["paid_cents"], "paid": money(p["paid_cents"]), "refunded_cents": p["refunded_cents"],
                 "refunded": money(p["refunded_cents"]), "net_cents": p["paid_cents"] - p["refunded_cents"],
                 "net": money(p["paid_cents"] - p["refunded_cents"])} for cur, p in sorted(paid.items())]
    claimed_out = [{"currency": cur, **c, "claimed": money(c["claimed_cents"]), "allowed": money(c["allowed_cents"]),
                    "still_claimed": money(c["still_claimed_cents"])} for cur, c in sorted(claimed.items())]
    return {"by_status": by, "paid_by_us": paid_out, "claimed_from_other_side": claimed_out,
            "note": "Worked out now from the rows in view that match: whole cents added as integers, never stored. Withdrawn claims are left out "
                    "of what is claimed; refunds come off what was paid; currencies are kept apart."}


def list_costs(con: sqlite3.Connection, direction=None, status: str = "all") -> dict:
    from . import NOT_A_FACT
    direction, status = _choose(direction, status)
    sql, args = _where(direction, None if status == "all" else status)
    keep = ("cost_id", "direction", "category", "description", "amount", "amount_cents", "currency", "incurred_on", "payee", "proof_doc", "proof_stamp",
            "status", "allowed", "allowed_cents", "ruling_stamp", "paid_on", "version", "changed_at")
    rows = []
    for r in con.execute("SELECT * FROM costs" + sql + " ORDER BY CAST(substr(cost_id, 3) AS INTEGER)", args):
        s = _shape(r)
        rows.append({k: s[k] for k in keep})
    return {"shown": {"direction": direction, "status": status}, "rows": rows, "totals": totals(con, direction, status),
            "note": NOT_A_FACT + " Every row names the document that proves it; open one (open_cost) to read it in full. The totals cover every "
                    "row that matches, not just the page shown."}


# ------------------------------------------------------------------------------------------------------------------ the checker
def _real_date(s) -> bool:
    try:
        check_date(s, stored=True)
        return True
    except ArepoError:
        return False


def problems(con: sqlite3.Connection) -> list:
    """What is wrong with the cost rows, for `arepo check` (blocking). Each line names the row and what is wrong, never an amount."""
    out = []
    for r in con.execute("SELECT *, typeof(amount_cents) AS ta, typeof(allowed_cents) AS tl FROM costs ORDER BY CAST(substr(cost_id, 3) AS INTEGER)"):
        cid = r["cost_id"]
        if r["ta"] != "integer" or r["amount_cents"] < 0:
            out.append(f"{cid}: its amount isn't a whole number of cents, 0 or more.")
        if r["tl"] not in ("integer", "null") or (r["tl"] == "integer" and r["allowed_cents"] < 0):
            out.append(f"{cid}: its allowed amount isn't a whole number of cents, 0 or more.")
        if r["direction"] not in DIRECTIONS or r["status"] not in STATUSES_BY_DIRECTION.get(r["direction"], ()):
            out.append(f"{cid}: its status '{r['status']}' doesn't fit its direction '{r['direction']}'.")
        if not r["currency"] or not _CURRENCY.fullmatch(r["currency"]):
            out.append(f"{cid}: its currency isn't a three-letter code.")
        if not _real_date(r["incurred_on"]):
            out.append(f"{cid}: incurred_on isn't a real date written YYYY-MM-DD.")
        if r["paid_on"] and not _real_date(r["paid_on"]):
            out.append(f"{cid}: paid_on isn't a real date written YYYY-MM-DD.")
        doc = con.execute("SELECT status FROM documents WHERE doc_id = ?", (r["proof_doc"],)).fetchone() if r["proof_doc"] else None
        if not r["proof_doc"]:
            out.append(f"{cid}: it has no proof document (proof_doc); every cost rests on a document in the record.")
        elif not doc:
            out.append(f"{cid}: its proof_doc {r['proof_doc']} isn't a document in the record.")
        elif doc["status"] != "in record":
            out.append(f"{cid}: its proof_doc {r['proof_doc']} is still in the tray, not in the record.")
        if r["proof_stamp"]:
            p = con.execute("SELECT doc_id FROM pages WHERE stamp = ?", (r["proof_stamp"],)).fetchone()
            if not p:
                out.append(f"{cid}: its proof_stamp {r['proof_stamp']} isn't a page in the record.")
            elif p["doc_id"] != r["proof_doc"]:
                out.append(f"{cid}: its proof_stamp {r['proof_stamp']} isn't a page of its proof_doc {r['proof_doc']}.")
        if r["ruling_stamp"] and not con.execute("SELECT 1 FROM pages WHERE stamp = ?", (r["ruling_stamp"],)).fetchone():
            out.append(f"{cid}: its ruling_stamp {r['ruling_stamp']} isn't a page in the record.")
        if r["status"] in NEED_RULING:
            if r["allowed_cents"] is None:
                out.append(f"{cid}: it is {r['status']} but has no amount allowed.")
            if not r["ruling_stamp"]:
                out.append(f"{cid}: it is {r['status']} but names no ruling page (ruling_stamp).")
            if r["allowed_cents"] is not None and r["ta"] == "integer" and r["tl"] == "integer":
                if r["allowed_cents"] > r["amount_cents"]:
                    out.append(f"{cid}: the amount allowed is more than the amount claimed.")
                elif r["status"] == "reduced" and r["allowed_cents"] >= r["amount_cents"]:
                    out.append(f"{cid}: it is reduced, but the amount allowed isn't less than the amount claimed.")
        elif r["allowed_cents"] is not None and r["status"] not in WITH_ALLOWED:
            out.append(f"{cid}: it has an allowed amount, which a {r['status']} cost can't have.")
    return out


def counts(con: sqlite3.Connection) -> dict:
    """How many, never how much: the check's things-to-know and session start (Andy's decision 2). Nothing when there are no rows."""
    where = not_hidden("cost_id")
    n = con.execute(f"SELECT count(*) FROM costs WHERE {where}").fetchone()[0]
    if not n:
        return {}
    paid = con.execute(f"SELECT count(*) FROM costs WHERE status = 'paid' AND {where}").fetchone()[0]
    open_ = con.execute(f"SELECT count(*) FROM costs WHERE direction = 'claimed from other side' AND status = 'claimed' AND {where}").fetchone()[0]
    return {"rows": n, "paid": paid, "claimed_open": open_}


def moved(con, rows) -> dict:
    ids = [obj for action, obj, _ in rows if action in ("cost-add", "cost-edit", "cost-link") and obj]
    return {"costs": ids} if ids else {}


def workbench(con, moved, listing, pick) -> dict:
    """The since-last-time part: how many costs changed. A number: no ids, no amounts."""
    ids = list(dict.fromkeys((moved or {}).get("costs", [])))
    if not ids:
        return {}
    n = con.execute(f"SELECT count(*) FROM costs WHERE cost_id IN ({','.join('?' * len(ids))}) AND {not_hidden('cost_id')}", ids).fetchone()[0]
    return {"costs_changed": {"count": n}} if n else {}


# ------------------------------------------------------------------------------------------------------------------ the plug
def register_tools(server, tool, run, log) -> None:
    from . import costs as me
    from .. import plug

    amount_help = ("amount: the amount as TEXT with at most two decimal places, like '125.00' (a float or a bare number is refused, "
                   "so nothing is rounded). ")

    @tool(description="The costs ledger: what the person has paid and what is claimed from the other side, each tied to the document in the record that "
                      "proves it, with totals worked out now (whole cents, never stored; currencies kept apart). direction: 'paid by us' or "
                      "'claimed from other side'. status: all (the default), paid, refunded, claimed, allowed, reduced, disallowed, recovered or "
                      "withdrawn. A working record, not a fact." + plug.PAGED)
    def list_costs(direction: Optional[str] = None, status: str = "all", offset: int = 0) -> dict:
        return plug._page(run(lambda con: me.list_costs(con, direction, status)), offset, "list_costs", "rows")

    @tool(description="Read one cost (CT3) in full: its amount, what it was for, the document (and page) that proves it, the page of any ruling, what it "
                      "is linked to and its versions. history=True gives every earlier version's amounts and words. A working record, not a fact.")
    def open_cost(cost_id: str, history: bool = False) -> dict:
        return run(lambda con: me.open_cost(con, cost_id, history))

    @tool(description="Add a cost. direction: 'paid by us' or 'claimed from other side'. category: as a cost memorandum would name it (" + CATEGORIES +
                      "). description: what it was for, in a line. " + amount_help + "incurred_on: YYYY-MM-DD. proof_doc: REQUIRED, the document in "
                      "the record that shows it (the receipt, invoice, order or memorandum; a document still in the tray doesn't count); proof_stamp: "
                      "the page inside it. status defaults to paid or claimed by direction; paid by us: paid or refunded; claimed: claimed, allowed, "
                      "reduced, disallowed or recovered. allowed (an amount, as text) and ruling_stamp (the page of the order) are REQUIRED for "
                      "allowed and reduced. Amounts are whole cents. Withdrawing a claim is the person's call (rule 30). links: a docket entry, "
                      "discovery item, draft or front it relates to. filed_by: your name.")
    def add_cost(direction: str, category: str, description: str, amount: Union[str, float, int], incurred_on: str, proof_doc: str, filed_by: str,
                 payee: Optional[str] = None, proof_stamp: Optional[str] = None, paid_on: Optional[str] = None, status: Optional[str] = None,
                 links: Optional[list[str]] = None, currency: str = "USD", allowed: Union[str, float, int, None] = None,
                 ruling_stamp: Optional[str] = None, came_from: Optional[str] = None) -> dict:
        def _a(con):
            cid = me.add_cost(con, direction=direction, category=category, description=description, amount=amount, incurred_on=incurred_on,
                              proof_doc=proof_doc, who=filed_by, payee=payee, proof_stamp=proof_stamp, paid_on=paid_on, status=status,
                              currency=currency, allowed=allowed, ruling_stamp=ruling_stamp, came_from=came_from, links=links or [])
            return {"cost_id": cid, "message": f"Added {cid} to the costs ledger. It's a working record resting on {proof_doc}, not a fact. Tell the person in one line."}
        return run(_a)

    @tool(description="Add several costs at once, ALL OR NONE (at most 100): if any row is wrong, nothing is written and the answer names the row. "
                      "costs: a list of rows, each with direction, category, description, amount (text like '125.00'), incurred_on, proof_doc "
                      "(required) and optionally payee, proof_stamp, paid_on, status, currency, allowed, ruling_stamp, came_from, links. "
                      "filed_by: your name.")
    def add_costs(costs: list[dict], filed_by: str) -> dict:
        def _a(con):
            ids = me.add_costs(con, costs, who=filed_by)
            return {"cost_ids": ids, "message": f"Added {len(ids)} costs ({ids[0]} to {ids[-1]}). Tell the person in one line."}
        return run(_a)

    @tool(description="Change a cost by adding a version: any of direction, category, description, amount (text like '125.00'), currency, incurred_on, "
                      "payee, proof_doc, proof_stamp, status, allowed, ruling_stamp, paid_on, came_from (an empty string empties payee, proof_stamp, "
                      "paid_on, came_from, allowed or ruling_stamp). The whole row must still be right: direction and status agree, allowed and "
                      "reduced keep their amount and ruling page, the proof stays in the record. Marking a claim withdrawn takes it out of play, so "
                      "it is refused here and done only with the person's yes (rule 30). Every earlier version is kept. why: what changed it. "
                      "add_links: things it relates to. filed_by: your name.")
    def update_cost(cost_id: str, why: str, filed_by: str, direction: Optional[str] = None, category: Optional[str] = None,
                    description: Optional[str] = None, amount: Union[str, float, int, None] = None, currency: Optional[str] = None,
                    incurred_on: Optional[str] = None, payee: Optional[str] = None, proof_doc: Optional[str] = None, proof_stamp: Optional[str] = None,
                    status: Optional[str] = None, allowed: Union[str, float, int, None] = None, ruling_stamp: Optional[str] = None,
                    paid_on: Optional[str] = None, came_from: Optional[str] = None, add_links: Optional[list[str]] = None) -> dict:
        return run(lambda con: me.update_cost(con, cost_id, who=filed_by, why=why, direction=direction, category=category, description=description,
                                              amount=amount, currency=currency, incurred_on=incurred_on, payee=payee, proof_doc=proof_doc,
                                              proof_stamp=proof_stamp, status=status, allowed=allowed, ruling_stamp=ruling_stamp, paid_on=paid_on,
                                              came_from=came_from, add_links=add_links or []))


# ------------------------------------------------------------------------------------------------------------------ the command line
def _cmd_costs(a) -> int:
    from ..db import connect
    con = connect(a.db)
    res = list_costs(con, a.direction, a.status)
    for r in res["rows"]:
        ruled = f"  allowed {r['allowed']} ({r['ruling_stamp']})" if r["allowed"] is not None else ""
        print(f"{r['cost_id']:>6}  [{r['direction']}: {r['status']}]  {r['currency']} {r['amount']}  {r['incurred_on']}  {r['category']}: "
              f"{r['description'][:70]}  (proof {r['proof_doc']}{'/' + r['proof_stamp'] if r['proof_stamp'] else ''}){ruled}")
    t = res["totals"]
    for p in t["paid_by_us"]:
        print(f"Paid by us, {p['currency']}: paid {p['paid']}, refunded {p['refunded']}, net {p['net']}.")
    for c in t["claimed_from_other_side"]:
        print(f"Claimed from the other side, {c['currency']}: claimed {c['claimed']} (still waiting {c['still_claimed']}), allowed {c['allowed']}.")
    print("(A working record: kept and checked, not a fact. Totals are worked out now from the rows, never stored. 'arepo open' with a cost's number reads one.)")
    return 0


def _cmd_cost_add(a) -> int:
    from ..db import connect
    con = connect(a.db)
    cid = add_cost(con, direction=a.direction, category=a.category, description=a.description, amount=a.amount, incurred_on=a.incurred_on,
                   proof_doc=a.proof_doc, who=a.who, payee=a.payee, proof_stamp=a.proof_stamp, paid_on=a.paid_on, status=a.status,
                   currency=a.currency, allowed=a.allowed, ruling_stamp=a.ruling_stamp, came_from=a.came_from, links=a.link or [])
    print(f"Added {cid} to the costs ledger.")
    return 0


def _cmd_cost_edit(a) -> int:
    from ..db import connect
    con = connect(a.db)
    print(update_cost(con, a.cost_id, who=a.who, why=a.why, direction=a.direction, category=a.category, description=a.description, amount=a.amount,
                      currency=a.currency, incurred_on=a.incurred_on, payee=a.payee, proof_doc=a.proof_doc, proof_stamp=a.proof_stamp, status=a.status,
                      allowed=a.allowed, ruling_stamp=a.ruling_stamp, paid_on=a.paid_on, came_from=a.came_from, add_links=a.link or [],
                      ticked=True)["message"])
    return 0


def add_parsers(sub, db_arg) -> None:
    s = sub.add_parser("costs", help="The costs ledger: what has been paid and what is claimed from the other side, each with its proof, and totals worked out now.")
    db_arg(s)
    s.add_argument("--direction", default=None, choices=DIRECTIONS)
    s.add_argument("--status", default="all", choices=("all",) + STATUSES)
    s.set_defaults(fn=_cmd_costs)

    def fields(p, edit: bool):
        r = not edit
        p.add_argument("--direction", required=r, default=None, choices=DIRECTIONS)
        p.add_argument("--category", required=r, default=None, help="As a cost memorandum would name it: " + CATEGORIES + ".")
        p.add_argument("--description", required=r, default=None, help="What it was for, in a line.")
        p.add_argument("--amount", required=r, default=None, help="Text with at most two decimal places, like 125.00.")
        p.add_argument("--incurred-on", required=r, default=None, help="YYYY-MM-DD.")
        p.add_argument("--proof-doc", required=r, default=None, help="The document in the record that shows it (DOC0042). Required: no cost without proof.")
        p.add_argument("--proof-stamp", default=None, help="The page inside the proof document" + ("; '' empties it." if edit else "."))
        p.add_argument("--payee", default=None)
        p.add_argument("--paid-on", default=None)
        p.add_argument("--status", default=None, choices=STATUSES if edit else tuple(x for x in STATUSES if x != WITHDRAWN))
        p.add_argument("--currency", default=None if edit else "USD")
        p.add_argument("--allowed", default=None, help="The amount allowed (with --ruling-stamp), for a claim allowed or reduced.")
        p.add_argument("--ruling-stamp", default=None, help="The page of the order that allowed it.")
        p.add_argument("--came-from", default=None)
        p.add_argument("--link", action="append", help="A docket entry, discovery item, draft or front it relates to.")
        p.add_argument("--who", required=True)

    s = sub.add_parser("cost-add", help="Add a cost, tied to the document in the record that proves it.")
    db_arg(s)
    fields(s, False)
    s.set_defaults(fn=_cmd_cost_add)

    s = sub.add_parser("cost-edit", help="Change a cost by adding a version (this is the way to withdraw a claim: it takes it out of play, so it is asked first).")
    db_arg(s)
    s.add_argument("cost_id")
    s.add_argument("--why", required=True)
    fields(s, True)
    s.set_defaults(fn=_cmd_cost_edit)
