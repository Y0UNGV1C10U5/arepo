"""Authorities: each case, statute or rule relied on, checked once, linked to where it is used (record format 12, part PC).

An authority is a working record (DESIGN.md 3.3): versioned like evidence wanted, every version fingerprinted in the log, never a
fact's source. What it adds to the lane:

  checked once   The check fields (checked_by, checked_at, how_checked, with `says` and `citation`) are written together by
                 `check_authority`, which sets status 'checked'. Nothing else sets them. A later version that changes what was
                 checked (kind, citation, pinpoint, says, quote, copy) drops it to 'needs re-check', keeping who checked it.
  whose check    A check is recorded under the name of whoever made it: the plug tool's `filed_by`, the verb's `--who`. A check the
                 AI makes is therefore the AI's; recording one as the owner's (Andy's) is refused here and is done only with his
                 yes (`arepo authority-check ... --who "Andy"`, which the record guard puts to him on a card; owner decision 8.10).
  one row each   A second row for a citation already held (case and spacing folded) is refused while the first is not dropped.
  uses           authority_uses: kept as made, ended once (only with his yes), logged both ways as `authority-use` / `authority-unuse`.
                 The log line holds the words of the use, so it is blanked with the authority or the draft when either is erased.
  warning        A draft that relies on an authority nobody has checked gets a WARNING in `arepo check` and on the draft's page. It
                 is never a refusal (owner decision 4).

Nothing here writes the record or a clock."""
from __future__ import annotations

import datetime as dt
import hashlib
import re
import sqlite3
import unicodedata
from typing import Optional

from .. import lanes, sight
from ..db import ArepoError, audit, begin_write, canonical, next_id, now
from ..hidden import is_hidden, not_hidden, refuse_if_hidden
from ..lanes import AUTHORITY, CLEAR, clean

LANE = AUTHORITY
KINDS = ("case", "statute", "rule", "regulation", "other")
STATUSES = ("not checked", "checked", "needs re-check", "dropped")
GOOD_LAW = ("not known", "good law", "questioned", "overruled or superseded")
DOUBTED = ("questioned", "overruled or superseded")
COVERED = ("kind", "citation", "pinpoint", "says", "quote", "copy_doc", "copy_stamp")       # what a check vouches for
CHECK_FIELDS = ("checked_by", "checked_at", "how_checked")
USED_IN = ("draft", "front", "note")
RELIED_ON = ("filed", "served")                                       # the papers where an unchecked authority matters in court
LOOKS_LIKE = "Authorities look like AU4; 'arepo authorities' lists them."
NOT_A_FACT = "An authority: a working record, kept and checked, not a fact. Nothing in the record may cite it as proof."
OUTSIDE = re.compile(r"no copy|outside|copy not kept|not kept|not in the record")
_NOT_READ = re.compile(r"\b(?:not|never|no|cannot|can't|can’t|couldn't|couldn’t|unable|without|haven't|hasn't|wasn't|weren't|didn't|didn’t|n't)\b(?:\s+\w+){0,3}?\s+"
                       r"(?:read|look(?:ed)?|open(?:ed)?|find|found|see|seen|saw|view(?:ed)?|check(?:ed)?|access(?:ed)?|review(?:ed)?|consult(?:ed)?)\b")
_DID_READ = re.compile(r"\b(?:read|looked|opened|viewed|saw|seen|reviewed|consulted|pulled up|downloaded|checked)\b")


def read_outside(how: str) -> bool:
    """True if the words say the authority was READ outside the record: they name the place or the missing copy, say it was read, and do
    not say it was not (a check on 'did not read it, not in the record' is a check that was never made)."""
    how = (how or "").casefold().replace("’", "'")
    return bool(OUTSIDE.search(how)) and bool(_DID_READ.search(how)) and not _NOT_READ.search(how)


K_FILED = "used in a filed or served draft but NOT CHECKED (a warning: check it before it is relied on)"
K_DRAFT = "used in a draft in progress or a sent paper, not yet checked (a warning)"
K_LAW = "still used, but its good law is in doubt (questioned, or overruled or superseded)"
K_QUOTE = "quote not found in the banked text of its copy (machine-read text can differ: a finding aid)"


# ------------------------------------------------------------------------------------------------------------ small words
def _fold(citation: str) -> str:
    """A citation with case and spacing folded, for 'one row per authority'."""
    return re.sub(r"\s+", "", _plain(citation)).casefold()


def _plain(s: str) -> str:
    """Words as they READ: compatibility forms folded (full-width letters), invisible characters (zero-width, joiners, marks that
    format or combine, soft hyphen, byte-order mark, direction marks) taken out, and every kind of dash or minus made one hyphen."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join("-" if unicodedata.category(c) == "Pd" or c in "\u2212\ufe63\uff0d" else c
                for c in s if unicodedata.category(c) not in ("Cf", "Mn", "Me"))
    return unicodedata.normalize("NFKC", s)


def _text(s: str) -> str:
    """Words as the mechanical quote find compares them: one spacing, one case, one kind of quote mark and dash."""
    s = unicodedata.normalize("NFKC", s or "").replace("\u00ad", "")
    s = s.translate({0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"', 0x2013: "-", 0x2014: "-"})
    return " ".join(s.casefold().split())


def _val(v):
    """None leaves a field alone; an empty string empties it."""
    if v is None:
        return None
    v = v.strip() if isinstance(v, str) else v
    return CLEAR if v == "" else v


def _is_owner(con, who: str) -> bool:
    """Is this name the owner's: his own name, or any name that carries it ('Andy S', 'Hermes for Andy')."""
    from ..hidden import owner
    o = " ".join(_plain(owner(con)).casefold().split())
    w = " ".join(_plain(who).casefold().split())
    return bool(o) and (w == o or re.search(r"(?<!\w)" + re.escape(o) + r"(?!\w)", w) is not None)


def use_sha(u) -> str:
    """The fingerprint of a use as it was made (what the `authority-use` log line carries)."""
    return hashlib.sha256(canonical(["authority use", u["authority_id"], u["used_in"], u["file_no"], u["where_text"], u["added_at"],
                                     u["added_by"]]).encode("utf-8")).hexdigest()


def end_sha(u) -> str:
    """The fingerprint of the end of a use (what the `authority-unuse` log line carries)."""
    return hashlib.sha256(canonical(["authority use ended", u["authority_id"], u["used_in"], u["where_text"], u["ended_at"], u["ended_by"],
                                     u["ended_why"]]).encode("utf-8")).hexdigest()


def _check_kind(kind):
    if kind is not None and kind not in KINDS:
        raise ArepoError(f"An authority's kind is one of: {', '.join(KINDS)}.")


def _check_good_law(good_law):
    if good_law is not None and good_law not in GOOD_LAW:
        raise ArepoError(f"good_law is one of: {', '.join(GOOD_LAW)}.")


def _duplicate(con, citation: str, except_id: Optional[str] = None) -> None:
    """One row per authority: refuse a citation another row (not dropped) already holds."""
    f = _fold(citation)
    for r in con.execute("SELECT authority_id, citation FROM authorities WHERE status != 'dropped'"):
        if r["authority_id"] != except_id and _fold(r["citation"]) == f:
            if is_hidden(con, r["authority_id"]):
                raise ArepoError("An authority with that citation is already in the record, taken out of view. One row per authority. "
                                 "Nothing was changed.")
            raise ArepoError(f"{r['authority_id']} already holds that citation ({r['citation']}). One row per authority: use it, or "
                             "change its words with update_authority. Nothing was changed.")


def _copy(con, doc, stamp):
    """(copy_doc, copy_stamp) checked against the record: a document that is in the record (not still in the tray), a page stamp
    that exists, and a stamp that belongs to the document. A stamp alone gives its document."""
    doc, stamp = clean(doc), clean(stamp)
    if stamp:
        p = con.execute("SELECT doc_id FROM pages WHERE stamp = ?", (stamp,)).fetchone()
        if not p:
            raise ArepoError(f"{stamp} isn't a page stamp in the record.")
        if doc and doc != p["doc_id"]:
            raise ArepoError(f"{stamp} belongs to {p['doc_id']}, not {doc}.")
        refuse_if_hidden(con, stamp)
        doc = p["doc_id"]
    if doc:
        d = con.execute("SELECT status FROM documents WHERE doc_id = ?", (doc,)).fetchone()
        if not d:
            raise ArepoError(f"{doc} isn't a document in the record.")
        refuse_if_hidden(con, doc)
        if d["status"] != "in record":
            raise ArepoError(f"{doc} is still in the tray, unread: nothing may rely on it until intake finishes.")
    return doc, stamp


def _index(con, aid: str) -> None:
    from ..search import reindex
    reindex(con, aid)


def _links(con, aid: str, links, who: str) -> list:
    """Note what an authority relates to (a clock, a draft, a note ...). A front is hung on from the front's side."""
    from ..notes import what_is
    targets = [t.strip() for t in links or [] if t and t.strip()]
    for t in targets:
        kind = what_is(con, t)
        if kind is None:
            raise ArepoError(f"Can't link {t}: it isn't in the record or the workbench.")
        if kind == "front":
            raise ArepoError(f"{t} is a front: hang the authority on it from the front's side, with hang_on_front. Nothing was changed.")
    added = lanes.link(con, aid, targets, who)
    if added:
        audit(con, who, "authority-link", aid, {"targets": added})
    return added


def _quote_scope(con, a):
    """The banked text of the authority's copy: the page if it names one, else every page of the document. None if there is none."""
    stamp, doc = a["copy_stamp"], a["copy_doc"]
    if stamp:
        where, arg = "p.stamp = ?", stamp
    elif doc:
        where, arg = "p.doc_id = ?", doc
    else:
        return None
    texts = [r[0] for r in con.execute("SELECT b.text FROM pages p JOIN bank b ON b.bank_id = p.bank_id WHERE " + where + " AND "
                                       + not_hidden("p.stamp") + " AND " + not_hidden("p.doc_id"), (arg,))]
    return texts or None


def quote_found(con, a):
    """True or False: is the quote in the banked text of the in-record copy (whitespace, case and quote marks folded)? None when
    there's no quote, no copy, or no banked text to look in (machine-read text can differ, so this is a finding aid)."""
    quote = _text(a["quote"])
    if not quote:
        return None
    texts = _quote_scope(con, a)
    if texts is None:
        return None
    return any(quote in _text(t) for t in texts)


# ---------------------------------------------------------------------------------------------------------------- writes
def add_authority(con: sqlite3.Connection, *, kind: str, citation: str, who: str, name=None, pinpoint=None, says=None, quote=None,
                  copy_doc=None, copy_stamp=None, uses=(), links=(), came_from=None, commit: bool = True) -> dict:
    """Put an authority on the list, not checked. Its uses (each {used_in, where_text, file_no}) and links go in with it, all or none."""
    kind = (kind or "").strip().lower()
    _check_kind(kind or None)
    if not kind:
        raise ArepoError(f"Say what kind of authority it is: {', '.join(KINDS)}.")
    citation, who = (citation or "").strip(), (who or "").strip()
    if not citation:
        raise ArepoError("Say its citation exactly as it will be cited.")
    if not who:
        raise ArepoError("Say who is adding the authority: a person's name, or the AI's.")
    begin_write(con)
    try:
        _duplicate(con, citation)
        doc, stamp = _copy(con, copy_doc, copy_stamp)
        aid = next_id(con, "authorities", "authority_id", "AU")
        lanes.insert(con, LANE, aid, {"kind": kind, "citation": citation, "name": clean(name), "pinpoint": clean(pinpoint), "says": clean(says),
                                      "quote": clean(quote), "copy_doc": doc, "copy_stamp": stamp, "status": "not checked",
                                      "good_law": "not known", "came_from": clean(came_from)}, who=who, why="filed")
        for u in uses or ():
            _use(con, aid, (u.get("used_in") or ""), (u.get("where_text") or u.get("where") or ""), u.get("file_no"), who)
        _links(con, aid, links, who)
        _index(con, aid)
        if commit:
            con.commit()
        return {"authority_id": aid, "status": "not checked",
                "message": f"Added {aid} ({citation}), not checked. It is a working record, not a fact. Tell the person in one line, "
                           "and that it needs checking before it is relied on."}
    except Exception:
        if commit:
            con.rollback()
        raise


def update_authority(con: sqlite3.Connection, authority_id: str, *, who: str, why: str, kind=None, citation=None, name=None, pinpoint=None,
                     says=None, quote=None, copy_doc=None, copy_stamp=None, status=None, good_law=None, good_law_note=None, came_from=None,
                     add_links=(), commit: bool = True, ticked: bool = False) -> dict:
    """Change an authority by adding a version. It can't make a check (that is check_authority); changing what was checked drops a
    checked authority to 'needs re-check'. Dropping one takes it out of play, so it needs his yes (ticked); bringing it back
    needs none and comes back to 'needs re-check' (or 'not checked' if it was never checked)."""
    who, why = lanes.who_why(who, why, "changing the authority")
    status = status.strip().lower() if status else None
    kind = kind.strip().lower() if kind else None
    _check_kind(kind)
    if status is not None and status not in STATUSES:
        raise ArepoError(f"An authority's status is one of: {', '.join(STATUSES)}.")
    _check_good_law(good_law)
    if status == "checked":
        raise ArepoError("An authority is marked checked only by a check, which records who made it, when, and what it says: "
                         "check_authority in the plug, `arepo authority-check` on the command line. Nothing was changed.")
    if good_law == "good law":
        raise ArepoError("'good law' is part of a check: say it with check_authority. Nothing was changed.")
    begin_write(con)
    try:
        a = lanes.must_get(con, LANE, authority_id, LOOKS_LIKE)
        old = a["status"]
        if status == "dropped" and old != "dropped" and not ticked:
            sight.refuse("Dropping it", authority_id,
                         f"arepo authority-edit {authority_id} --why {sight.quoted(why)} --status dropped --who \"Andy\"")
        changes = {"kind": kind, "name": _val(name), "pinpoint": _val(pinpoint), "says": _val(says), "quote": _val(quote),
                   "good_law": good_law, "good_law_note": _val(good_law_note), "came_from": _val(came_from)}
        cit = clean(citation)
        if cit and cit != a["citation"]:
            _duplicate(con, cit, authority_id)
            changes["citation"] = cit
        if copy_doc is not None or copy_stamp is not None:
            new_doc = clean(copy_doc) if copy_doc is not None else a["copy_doc"]
            new_stamp = clean(copy_stamp) if copy_stamp is not None else a["copy_stamp"]
            if copy_doc is not None and copy_stamp is None and new_stamp:
                p = con.execute("SELECT doc_id FROM pages WHERE stamp = ?", (new_stamp,)).fetchone()
                if not new_doc or not p or p["doc_id"] != new_doc:
                    new_stamp = None                  # the old page is of another document: it goes with the old copy
            doc, stamp = _copy(con, new_doc, new_stamp)
            changes["copy_doc"] = doc or CLEAR
            changes["copy_stamp"] = stamp or CLEAR
        changed = [k for k in COVERED if changes.get(k) is not None and (None if changes[k] is CLEAR else changes[k]) != a[k]]
        if old == "dropped":
            if status not in ("needs re-check", "not checked"):
                raise ArepoError(f"{authority_id} is dropped. Bring it back first (status 'needs re-check'); nothing else can change while it is "
                                 "dropped. Nothing was changed.")
            _duplicate(con, cit or a["citation"], authority_id)      # one live row per authority: not back on top of a duplicate added since
            changes["status"] = "needs re-check" if a["checked_by"] else "not checked"
        elif status == "not checked" and old != "not checked":
            if a["checked_by"]:
                raise ArepoError(f"{authority_id} was checked once, so it can't go back to 'not checked': it needs re-check, and says so.")
            changes["status"] = "not checked"
        elif status == "needs re-check":
            if not a["checked_by"]:
                raise ArepoError(f"{authority_id} has never been checked, so there's nothing to re-check. Nothing was changed.")
            changes["status"] = "needs re-check"
        elif status == "dropped":
            changes["status"] = "dropped"
        elif old == "checked" and changed:
            changes["status"] = "needs re-check"
        version = lanes.update(con, LANE, authority_id, changes, who=who, why=why)
        added = _links(con, authority_id, add_links, who) if add_links else []
        if not version and not added:
            raise ArepoError(f"Nothing to change in {authority_id}.")
        if version:
            _index(con, authority_id)
        if commit:
            con.commit()
        now_row = lanes.get(con, LANE, authority_id)
        msg = f"{authority_id} is now version {now_row['version']}: {now_row['status']}."
        if old == "checked" and now_row["status"] == "needs re-check" and changed:
            msg += (f" What was checked changed ({', '.join(changed)}), so it needs re-check: check_authority again, under the name of "
                    "whoever checks it.")
        return {"authority_id": authority_id, "version": now_row["version"], "status": now_row["status"], "links_added": added,
                "message": msg + " Every earlier version is kept."}
    except Exception:
        if commit:
            con.rollback()
        raise


def check_authority(con: sqlite3.Connection, authority_id: str, *, says: str, how_checked: str, who: str, good_law: str = "not known",
                    good_law_note=None, quote=None, copy_doc=None, copy_stamp=None, citation=None, commit: bool = True,
                    ticked: bool = False) -> dict:
    """Record a check, under the name of whoever made it (who). It writes who, when (today), how, what it says and the citation in one
    version and sets status 'checked'. Recording it as the owner's is refused unless he said yes (ticked)."""
    who = (who or "").strip()
    if not who:
        raise ArepoError("Say who checked it: a person's name, or the AI's.")
    says, how = clean(says), clean(how_checked)
    if not says:
        raise ArepoError("Say what it says, in plain words (says): a check records what the authority says.")
    if not how:
        raise ArepoError("Say how it was checked (how_checked), for example 'read the copy at HILL000900-02' or "
                         "'read on the court's site, no copy kept'.")
    good_law = (good_law or "not known").strip().lower()
    _check_good_law(good_law)
    if not ticked and _is_owner(con, who):
        from ..hidden import owner
        flags = f" --says {sight.quoted(says)} --how {sight.quoted(how)}" + (f" --good-law {sight.quoted(good_law)}" if good_law != "not known" else "")
        sight.not_his_yet(f"Recording this check under {owner(con)}'s name says that he read and checked {authority_id}", authority_id,
                          f"arepo authority-check {authority_id}{flags} --who {sight.quoted(owner(con))}")
    begin_write(con)
    try:
        a = lanes.must_get(con, LANE, authority_id, LOOKS_LIKE)
        if a["status"] == "dropped":
            raise ArepoError(f"{authority_id} is dropped. Bring it back (update_authority, status 'needs re-check') before checking it.")
        cit = clean(citation) or a["citation"]
        if cit != a["citation"]:
            _duplicate(con, cit, authority_id)
        d, s = (clean(copy_doc), clean(copy_stamp)) if (copy_doc is not None or copy_stamp is not None) else (a["copy_doc"], a["copy_stamp"])
        doc, stamp = _copy(con, d, s)
        if not doc and not read_outside(how):
            raise ArepoError("A check needs the authority's copy in the record (copy_doc, copy_stamp), or how_checked must say it was read "
                             "outside the record and say so in so many words (for example 'read on the court's site, no copy kept'); words that say it was not read, "
                             "or never name a reading, don't count. Nothing was changed.")
        changes = {"citation": cit, "says": says, "quote": clean(quote), "copy_doc": doc or CLEAR, "copy_stamp": stamp or CLEAR,
                   "status": "checked", "good_law": good_law, "good_law_note": clean(good_law_note), "checked_by": who,
                   "checked_at": now()[:10], "how_checked": how}
        # Checked again the same day, by the same person, in the same words of how: its check fields look carried over, so the log line says
        # outright that this version is a new check (the record check reads that, and the log is chained, so it can't be added later).
        again = a["status"] == "checked" and (a["checked_by"], a["checked_at"], a["how_checked"]) == (who, changes["checked_at"], how)
        version = lanes.update(con, LANE, authority_id, changes, who=who, why=f"checked: {how}", detail={"new_check": True} if again else None)
        if not version:
            if commit:
                con.rollback()
            return {"authority_id": authority_id, "version": a["version"], "status": a["status"],
                    "message": f"{authority_id} is already checked exactly so (by {who} today): nothing was added."}
        _index(con, authority_id)
        if commit:
            con.commit()
        now_row = lanes.get(con, LANE, authority_id)
        found = quote_found(con, now_row)
        msg = f"{authority_id} is checked, by {who}, {now_row['checked_at']}."
        if found is False:
            msg += (" The quote was not found in the banked text of the copy: machine-read text can differ, but read the copy again "
                    "and tell the person.")
        return {"authority_id": authority_id, "version": version, "status": "checked", "checked_by": who, "checked_at": now_row["checked_at"],
                "quote_found": found, "message": msg + " Every earlier version is kept."}
    except Exception:
        if commit:
            con.rollback()
        raise


def _use(con, aid: str, used_in: str, where_text: str, file_no, who: str) -> dict:
    from ..notes import described, what_is
    used_in, where_text = (used_in or "").strip(), (where_text or "").strip()
    if not used_in:
        raise ArepoError("Say used_in: the draft (DR3), front (FR2) or note (N5) it is used in.")
    if not where_text:
        raise ArepoError("Say where in it the authority is used (where_text), for example 'motion, argument II.B'.")
    a = lanes.must_get(con, LANE, aid, LOOKS_LIKE)
    refuse_if_hidden(con, used_in)
    kind = what_is(con, used_in)
    if kind not in USED_IN:
        raise ArepoError(f"{used_in} isn't a draft, front or note in this record" + (f" (it is {described(kind)})" if kind else "") + ".")
    if a["status"] == "dropped":
        raise ArepoError(f"{aid} is dropped: it can't be used until it is brought back (status 'needs re-check').")
    if file_no is not None:
        if kind != "draft" or not con.execute("SELECT 1 FROM draft_files WHERE draft_id = ? AND file_no = ?", (used_in, int(file_no))).fetchone():
            raise ArepoError(f"{used_in} has no file {file_no}.")
        file_no = int(file_no)
    have = con.execute("SELECT * FROM authority_uses WHERE authority_id = ? AND used_in = ? AND where_text = ?", (aid, used_in, where_text)).fetchone()
    if have:
        if have["ended_at"]:
            raise ArepoError(f"That use of {aid} in {used_in} was ended on {have['ended_at'][:10]}: a use is kept as it was made and ended "
                             "once. If it is used there again, say where in different words (for example with the date).")
        raise ArepoError(f"{aid} is already recorded as used in {used_in} at '{where_text}'.")
    con.execute("INSERT INTO authority_uses(authority_id, used_in, file_no, where_text, added_at, added_by) VALUES (?,?,?,?,?,?)",
                (aid, used_in, file_no, where_text, now(), who))
    u = con.execute("SELECT * FROM authority_uses WHERE authority_id = ? AND used_in = ? AND where_text = ?", (aid, used_in, where_text)).fetchone()
    audit(con, who, "authority-use", aid, {"used_in": used_in, "file_no": file_no, "where_text": where_text, "sha256": use_sha(u)})
    return {"kind": kind}


def use_authority(con: sqlite3.Connection, authority_id: str, used_in: str, where_text: str, *, who: str, file_no=None,
                  commit: bool = True) -> dict:
    """Record that a draft, front or note relies on an authority, and where. A warning, never a refusal, if it isn't checked."""
    who = (who or "").strip()
    if not who:
        raise ArepoError("Say who is recording the use: a person's name, or the AI's.")
    begin_write(con)
    try:
        r = _use(con, authority_id, used_in, where_text, file_no, who)
        if commit:
            con.commit()
        a = lanes.get(con, LANE, authority_id)
        msg = f"{authority_id} is recorded as used in {used_in.strip()} at '{where_text.strip()}'."
        w = _warnings(con, a, used_in.strip())
        if a["status"] != "checked":
            msg += f" WARNING: {authority_id} is {a['status']}: check it before the paper relies on it."
        return {"authority_id": authority_id, "used_in": used_in.strip(), "status": a["status"], **({"warnings": w} if w else {}), "message": msg}
    except Exception:
        if commit:
            con.rollback()
        raise


def unuse_authority(con: sqlite3.Connection, authority_id: str, used_in: str, where_text: str, *, who: str, why: str, commit: bool = True,
                    ticked: bool = False) -> dict:
    """End a use, once. It takes something out of play, so it needs his yes (ticked). The row stays, as it was made."""
    who, why = lanes.who_why(who, why, "ending the use")
    used_in, where_text = (used_in or "").strip(), (where_text or "").strip()
    if not ticked:
        sight.refuse("Ending this use", authority_id,
                     f"arepo authority-unuse {authority_id} {used_in} --where {sight.quoted(where_text)} --why {sight.quoted(why)} --who \"Andy\"",
                     f"takes {authority_id} out of {used_in}")
    begin_write(con)
    try:
        lanes.must_get(con, LANE, authority_id, LOOKS_LIKE)
        key = (authority_id, used_in, where_text)
        u = con.execute("SELECT * FROM authority_uses WHERE authority_id = ? AND used_in = ? AND where_text = ?", key).fetchone()
        if not u:
            raise ArepoError(f"{authority_id} isn't used in {used_in} with those words (no live use to end). 'open_authority' lists its uses.")
        if u["ended_at"]:
            raise ArepoError(f"That use was already ended on {u['ended_at'][:10]} by {u['ended_by']}: a use is ended once.")
        con.execute("UPDATE authority_uses SET ended_at = ?, ended_by = ?, ended_why = ? WHERE authority_id = ? AND used_in = ? AND where_text = ?",
                    (now(), who, why, *key))
        u = con.execute("SELECT * FROM authority_uses WHERE authority_id = ? AND used_in = ? AND where_text = ?", key).fetchone()
        audit(con, who, "authority-unuse", authority_id, {"used_in": used_in, "where_text": where_text, "why": why, "sha256": end_sha(u)})
        if commit:
            con.commit()
        return {"authority_id": authority_id, "used_in": used_in,
                "message": f"{authority_id} is no longer recorded as used in {used_in} at '{where_text}'. The use is kept, marked ended."}
    except Exception:
        if commit:
            con.rollback()
        raise


# ------------------------------------------------------------------------------------------------------------------ reads
def _warnings(con, a, draft_id: str) -> list:
    """What to tell the person about an authority used in a draft: not checked, or its good law in doubt."""
    d = con.execute("SELECT status FROM drafts WHERE draft_id = ?", (draft_id,)).fetchone()
    if not d:
        return []
    out = []
    state = d["status"]
    if a["status"] != "checked":
        stress = "NOT CHECKED" if state in RELIED_ON else "not checked yet"
        out.append(f"WARNING, {stress}: {a['authority_id']} ({a['citation']}) is {a['status']}, and {draft_id} is {state}"
                   + (f": a paper that is {state} relies on an authority nobody has checked." if state in RELIED_ON else
                      ": check it before the paper relies on it."))
    elif a["good_law"] in DOUBTED:
        out.append(f"WARNING, good law in doubt: {a['authority_id']} ({a['citation']}) is {a['good_law']}, and {draft_id} ({state}) relies on it.")
    return out


def draft_page(con: sqlite3.Connection, draft_id: str) -> dict:
    """What a draft's own page says about the authorities it relies on: each, where, and any warning. {} if it uses none."""
    rows = con.execute("SELECT a.authority_id, u.where_text, u.file_no FROM authority_uses u JOIN authorities a ON a.authority_id = u.authority_id "
                       "WHERE u.used_in = ? AND u.ended_at IS NULL AND " + not_hidden("a.authority_id") + " ORDER BY a.authority_id, u.where_text",
                       (draft_id,)).fetchall()
    if not rows:
        return {}
    items, warnings = [], []
    for r in rows:
        a = lanes.get(con, LANE, r["authority_id"])
        items.append({"authority_id": a["authority_id"], "citation": a["citation"], "status": a["status"], "good_law": a["good_law"],
                      "where": r["where_text"], **({"file_no": r["file_no"]} if r["file_no"] is not None else {})})
        warnings += _warnings(con, a, draft_id)
    return {"authorities": items, **({"warnings": warnings} if warnings else {})}


def open_authority(con: sqlite3.Connection, authority_id: str, history: bool = False) -> dict:
    a = lanes.must_get(con, LANE, authority_id, LOOKS_LIKE)
    out = {k: a[k] for k in a.keys()}
    out["note"] = out["what_this_is"] = NOT_A_FACT
    out["quote_found"] = quote_found(con, a)
    uses, warnings = [], []
    for u in con.execute("SELECT * FROM authority_uses WHERE authority_id = ? ORDER BY added_at, used_in, where_text", (authority_id,)):
        if is_hidden(con, u["used_in"]):
            uses.append({"used_in": u["used_in"], "taken_out_of_view": True})
            continue
        item = {k: u[k] for k in ("used_in", "file_no", "where_text", "added_at", "added_by", "ended_at", "ended_by", "ended_why")}
        d = con.execute("SELECT status FROM drafts WHERE draft_id = ?", (u["used_in"],)).fetchone()
        if d:
            item["draft_status"] = d["status"]
            if not u["ended_at"]:
                warnings += _warnings(con, a, u["used_in"])
        uses.append(item)
    out["uses"] = uses
    if warnings:
        out["warnings"] = warnings
    out["links"] = [r[0] for r in con.execute("SELECT target_id FROM lane_links_now WHERE from_id = ? ORDER BY added_at, target_id", (authority_id,))]
    out["versions"] = lanes.versions(con, LANE, authority_id, history)
    return out


def open_one(con, row_id: str, history: bool = False) -> dict:
    return open_authority(con, row_id, history)


def list_authorities(con: sqlite3.Connection, status: str = "all", kind=None, used_in=None) -> dict:
    """status: 'all' (the default), 'live' (not dropped) or one status. Each row says whether it is checked and how many uses it has."""
    status = (status or "all").strip().lower()
    if status not in ("all", "live") + STATUSES:
        raise ArepoError(f"status is all, live, or one of: {', '.join(STATUSES)}.")
    kind = kind.strip().lower() if kind else None
    _check_kind(kind)
    sql = ("SELECT authority_id, kind, citation, name, status, good_law, checked_by, checked_at, version, changed_at, "
           "(SELECT count(*) FROM authority_uses u WHERE u.authority_id = a.authority_id AND u.ended_at IS NULL) AS live_uses "
           "FROM authorities a WHERE " + not_hidden("a.authority_id"))
    args = []
    if status == "live":
        sql += " AND a.status != 'dropped'"
    elif status != "all":
        sql += " AND a.status = ?"
        args.append(status)
    if kind:
        sql += " AND a.kind = ?"
        args.append(kind)
    if used_in:
        sql += " AND a.authority_id IN (SELECT authority_id FROM authority_uses WHERE used_in = ? AND ended_at IS NULL)"
        args.append(used_in.strip())
    rows = [dict(r) for r in con.execute(sql + " ORDER BY CAST(substr(a.authority_id, 3) AS INTEGER)", args)]
    counts = {s: c for s, c in con.execute("SELECT status, count(*) FROM authorities WHERE " + not_hidden("authority_id") + " GROUP BY status")}
    return {"shown": status, "counts": counts, "authorities": rows,
            "note": "Authorities relied on, each a working record, not a fact. Only a checked one has been read by someone; a check says who. "
                    "Open one to read it with its uses."}


# -------------------------------------------------------------------------------------- the warning and the things to know
def _relied_on(con) -> list:
    """Every live use of an authority in a draft that is in view: (authority row, draft_id, draft status)."""
    out = []
    for r in con.execute("SELECT u.authority_id, u.used_in, d.status AS dstatus FROM authority_uses u "
                         "JOIN drafts d ON d.draft_id = u.used_in WHERE u.ended_at IS NULL AND " + not_hidden("u.authority_id") + " AND "
                         + not_hidden("u.used_in") + " ORDER BY u.authority_id, u.used_in"):
        out.append((lanes.get(con, LANE, r["authority_id"]), r["used_in"], r["dstatus"]))
    return out


def unchecked_in_use(con) -> list:
    """[{authority_id, citation, status, used_in, draft_status}] for each authority not checked that a draft relies on."""
    return [{"authority_id": a["authority_id"], "citation": a["citation"], "status": a["status"], "used_in": d, "draft_status": ds}
            for a, d, ds in _relied_on(con) if a["status"] != "checked"]


def counts(con) -> dict:
    """Reported by `arepo check` (things to know, never blocking): the warnings. Empty when there is nothing to say."""
    out = {}
    pairs = unchecked_in_use(con)
    filed = {x["authority_id"] for x in pairs if x["draft_status"] in RELIED_ON}
    rest = {x["authority_id"] for x in pairs if x["draft_status"] not in RELIED_ON}
    if filed:
        out[K_FILED] = len(filed)
    if rest:
        out[K_DRAFT] = len(rest)
    doubted = {r[0] for r in con.execute("SELECT DISTINCT a.authority_id FROM authorities a JOIN authority_uses u ON u.authority_id = a.authority_id "
                                         "WHERE u.ended_at IS NULL AND a.status != 'dropped' AND a.good_law IN ('questioned', 'overruled or superseded') AND "
                                         + not_hidden("a.authority_id") + " AND " + not_hidden("u.used_in"))}
    if doubted:
        out[K_LAW] = len(doubted)
    missing = [a["authority_id"] for a in con.execute("SELECT * FROM authorities WHERE quote IS NOT NULL AND status != 'dropped' AND "
                                                      + not_hidden("authority_id")) if quote_found(con, a) is False]
    if missing:
        out[K_QUOTE] = len(missing)
    return out


def moved(con, rows) -> dict:
    ids = [obj for action, obj, _ in rows if action in ("authority-add", "authority-edit", "authority-use", "authority-unuse", "authority-link")]
    return {"authorities": list(dict.fromkeys(ids))} if ids else {}


def workbench(con, moved, listing, pick) -> dict:
    out = {}
    ids = (moved or {}).get("authorities") or []
    if ids:
        out["authorities_changed"] = listing(pick("authorities", "authority_id", "citation, status, why", ids))
    unchecked = unchecked_in_use(con)
    if unchecked:
        out["authorities_unchecked_in_use"] = listing(unchecked)
    return out


# --------------------------------------------------------------------------------------------------------------- the check
def _is_date(s) -> bool:
    try:
        dt.date.fromisoformat(s or "")
    except ValueError:
        return False
    return bool(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", s))


def _version_problems(v, p, new_checks=frozenset()) -> list:
    """What is wrong with one version of an authority, given the one before it (p, or None)."""
    aid, st = v["authority_id"], v["status"]
    name = f"{aid} version {v['version']}"
    out = []
    new_check = False
    carried = p is not None and all(p[f] == v[f] for f in CHECK_FIELDS)
    if st == "checked":
        missing = [f for f in ("checked_by", "checked_at", "how_checked", "says", "citation") if not clean(v[f])]
        if missing:
            out.append(f"{name} is marked checked but is missing {', '.join(missing)}: the check fields are written together.")
        else:
            if not _is_date(v["checked_at"]) or v["checked_at"] > v["changed_at"][:10]:
                out.append(f"{name} says it was checked on '{v['checked_at']}', which isn't a date that has come.")
            if not v["copy_doc"] and not read_outside(v["how_checked"]):
                out.append(f"{name} is checked with no copy in the record and no word that it was read outside the record.")
            new_check = not (p is not None and p["status"] == "checked" and carried) or (aid, v["version"]) in new_checks
            if new_check and v["changed_by"] != v["checked_by"]:
                out.append(f"{name} records a check as {v['checked_by']}'s, but {v['changed_by']} wrote it: nobody can claim another's check.")
            if not new_check:
                changed = [f for f in COVERED if p[f] != v[f]]
                if changed:
                    out.append(f"{name} changed {', '.join(changed)} after the check and kept the status 'checked': it must drop to needs re-check.")
    elif st == "not checked":
        if any(clean(v[f]) for f in CHECK_FIELDS):
            out.append(f"{name} is not checked but carries check fields (who, when or how).")
    elif st == "needs re-check":
        if not clean(v["checked_by"]):
            out.append(f"{name} needs re-check but was never checked.")
        elif p is not None and not carried:
            out.append(f"{name} needs re-check but changed who, when or how it was checked.")
    elif st == "dropped":
        if (p is not None and not carried) or (p is None and any(clean(v[f]) for f in CHECK_FIELDS)):
            out.append(f"{name} is dropped but changed who, when or how it was checked.")
    if v["good_law"] == "good law" and (p is None or p["good_law"] != "good law") and not (st == "checked" and new_check):
        out.append(f"{name} says 'good law' without a check: that is said only by a check.")
    return out


def _use_problems(con) -> list:
    """The uses against the log, both ways, and against what they name. A blanked log line (its authority or draft was erased) holds
    only a fingerprint: it matches a row by that, and needs no row."""
    from ..erase import audit_details
    from ..notes import what_is
    out = []
    words = {"authority-use": {}, "authority-unuse": {}}         # lines that still hold their words: (authority, used_in, where) -> sha
    shas = {"authority-use": set(), "authority-unuse": set()}    # every line's fingerprint, blanked or not
    for action, obj, d in audit_details(con, ["authority-use", "authority-unuse"]):
        if d.get("sha256"):
            shas[action].add(d["sha256"])
        if "used_in" in d:
            words[action][(obj, d["used_in"], d.get("where_text"))] = d.get("sha256")
    rows = {(u["authority_id"], u["used_in"], u["where_text"]): u for u in con.execute("SELECT * FROM authority_uses")}
    for key, u in rows.items():
        aid, used_in, _ = key
        tag = f"{aid} used in {used_in}"
        if use_sha(u) not in shas["authority-use"]:
            out.append(f"{tag} has no matching `authority-use` line in the log (or the use was changed since).")
        if u["ended_at"] and end_sha(u) not in shas["authority-unuse"]:
            out.append(f"{tag} is marked ended but the log has no matching `authority-unuse` line.")
        if what_is(con, used_in) not in USED_IN:
            out.append(f"{tag}: {used_in} is not a draft, front or note in the record.")
        if u["file_no"] is not None and not con.execute("SELECT 1 FROM draft_files WHERE draft_id = ? AND file_no = ?", (used_in, u["file_no"])).fetchone():
            out.append(f"{tag} names file {u['file_no']}, which {used_in} doesn't have.")
        if not con.execute("SELECT 1 FROM authorities WHERE authority_id = ?", (aid,)).fetchone():
            out.append(f"{tag}: there is no authority {aid}.")
    for key, sha in words["authority-use"].items():
        u = rows.get(key)
        if u is None:
            out.append(f"the log says {key[0]} was used in {key[1]}, but the table has no such use.")
        elif sha != use_sha(u):
            out.append(f"{key[0]} used in {key[1]}: the use in the table is not the one the log made.")
    for key, sha in words["authority-unuse"].items():
        u = rows.get(key)
        if u is None:
            out.append(f"the log says {key[0]} is no longer used in {key[1]}, but the table has no such use.")
        elif not u["ended_at"] or sha != end_sha(u):
            out.append(f"{key[0]} used in {key[1]}: the end of the use in the table is not the one the log made.")
    return out


def problems(con) -> list:
    """What `arepo check` blocks on for authorities (empty when all is right). Every version as logged and the current row as its latest
    version come from the lane; these are the authority rules."""
    from ..erase import audit_details
    out = []
    prev = None
    new_checks = {(obj, d.get("version")) for _, obj, d in audit_details(con, ["authority-edit"]) if d.get("new_check")}
    for v in con.execute("SELECT * FROM authority_versions ORDER BY authority_id, version"):
        p = prev if prev is not None and prev["authority_id"] == v["authority_id"] else None
        prev = v
        out += _version_problems(v, p, new_checks)
    seen = {}
    for a in con.execute("SELECT * FROM authorities ORDER BY authority_id"):
        aid = a["authority_id"]
        if a["copy_stamp"] and not a["copy_doc"]:
            out.append(f"{aid} names the page {a['copy_stamp']} but no document.")
        if a["copy_doc"]:
            d = con.execute("SELECT status FROM documents WHERE doc_id = ?", (a["copy_doc"],)).fetchone()
            if not d or d["status"] != "in record":
                out.append(f"{aid}'s copy {a['copy_doc']} is not a document in the record.")
            elif a["copy_stamp"]:
                p = con.execute("SELECT doc_id FROM pages WHERE stamp = ?", (a["copy_stamp"],)).fetchone()
                if not p:
                    out.append(f"{aid}'s copy page {a['copy_stamp']} is not a page in the record.")
                elif p["doc_id"] != a["copy_doc"]:
                    out.append(f"{aid}'s copy page {a['copy_stamp']} belongs to {p['doc_id']}, not {a['copy_doc']}.")
        if a["status"] != "dropped":
            seen.setdefault(_fold(a["citation"]), []).append(aid)
    for ids in seen.values():
        if len(ids) > 1:
            out.append(f"{' and '.join(ids)} hold the same citation: one row per authority.")
    out += _use_problems(con)
    return out


# -------------------------------------------------------------------------------------------------------------- the plug
def _page_unread(con, log, authority_id: str, copy_stamp) -> None:
    """A check rests on what was read: if its copy is a page, the AI must have opened that page in this session."""
    a = lanes.get(con, LANE, authority_id)
    stamp = clean(copy_stamp) or (a["copy_stamp"] if a else None)
    if stamp and con.execute("SELECT 1 FROM pages WHERE stamp = ?", (stamp,)).fetchone():
        unread = log.unread(con, [stamp])
        if unread:
            raise ArepoError(f"A check rests on what was read. Open the copy's page first: {unread[0]}. Nothing was changed.")


def register_tools(server, tool, run, log) -> None:
    from ..plug import PAGED, _page

    @tool(description="The authorities relied on: each case, statute or rule, with whether anyone has checked it (and who), its good law, and how many "
                      "places use it. status: all (the default), live (not dropped), not checked, checked, needs re-check or dropped. used_in: only those "
                      "a draft, front or note (DR3) uses. A working record, not a fact." + PAGED)
    def list_authorities(status: str = "all", kind: Optional[str] = None, used_in: Optional[str] = None, offset: int = 0) -> dict:
        return _page(run(lambda con: _list(con, status, kind, used_in)), offset, "list_authorities", "authorities")

    @tool(description="Read one authority (AU4) in full: its citation, what it says, its quote and whether the quote is found in the copy's banked text, "
                      "who checked it and how, every place it is used (with a warning for each use in a filed or served draft if it is not checked), and "
                      "its versions. history=True gives every earlier version's words.")
    def open_authority(authority_id: str, history: bool = False) -> dict:
        return run(lambda con: _open(con, authority_id, history))

    @tool(description="Put an authority on the list (not checked): kind (case, statute, rule, regulation, other) and its citation exactly as it will be "
                      "cited. A citation already held is refused: one row per authority. copy_doc / copy_stamp: where a copy of it sits in the record. "
                      "uses: [{used_in: 'DR3', where_text: 'motion, argument II.B', file_no: 1}]. links: notes, clocks and the like it relates to "
                      "(fronts are hung from the front's side). filed_by: your name.")
    def add_authority(kind: str, citation: str, filed_by: str, name: Optional[str] = None, pinpoint: Optional[str] = None, says: Optional[str] = None,
                      quote: Optional[str] = None, copy_doc: Optional[str] = None, copy_stamp: Optional[str] = None, uses: Optional[list[dict]] = None,
                      links: Optional[list[str]] = None) -> dict:
        return run(lambda con: _add(con, kind=kind, citation=citation, who=filed_by, name=name, pinpoint=pinpoint, says=says, quote=quote,
                                    copy_doc=copy_doc, copy_stamp=copy_stamp, uses=uses or [], links=links or []))

    @tool(description="Change an authority by adding a version: its words (citation, name, pinpoint, says, quote, copy_doc, copy_stamp), good_law "
                      "(not known, questioned, overruled or superseded), or status. Changing what a check vouches for (citation, pinpoint, says, quote, "
                      "copy) drops a checked authority to 'needs re-check'. You can't mark one checked here (check_authority does that, under your own "
                      "name) and can't drop one: dropping takes it out of play, so it is refused and done only with the person's yes (rule 30). "
                      "why: what changed. filed_by: your name.")
    def update_authority(authority_id: str, why: str, filed_by: str, kind: Optional[str] = None, citation: Optional[str] = None, name: Optional[str] = None,
                         pinpoint: Optional[str] = None, says: Optional[str] = None, quote: Optional[str] = None, copy_doc: Optional[str] = None,
                         copy_stamp: Optional[str] = None, status: Optional[str] = None, good_law: Optional[str] = None,
                         good_law_note: Optional[str] = None, came_from: Optional[str] = None, add_links: Optional[list[str]] = None) -> dict:
        return run(lambda con: _update(con, authority_id, who=filed_by, why=why, kind=kind, citation=citation, name=name, pinpoint=pinpoint,
                                       says=says, quote=quote, copy_doc=copy_doc, copy_stamp=copy_stamp, status=status, good_law=good_law,
                                       good_law_note=good_law_note, came_from=came_from, add_links=add_links or []))

    @tool(description="Record that you checked an authority: what it says (says), how you checked it (how_checked: 'read the copy at HILL000900-02', or "
                      "'read on the court's site, no copy kept'), and its good law. It is recorded under your own name, today, and nobody else's: a check "
                      "can't be recorded as the person's here (that needs their yes, rule 32). A copy in the record (copy_doc, copy_stamp) must be a page you "
                      "have opened. quote: a passage in its own words, which Arepo looks for in the copy's banked text. citation: to correct it as part of "
                      "the check. filed_by: your name.")
    def check_authority(authority_id: str, says: str, how_checked: str, filed_by: str, good_law: str = "not known", good_law_note: Optional[str] = None,
                        quote: Optional[str] = None, copy_doc: Optional[str] = None, copy_stamp: Optional[str] = None,
                        citation: Optional[str] = None) -> dict:
        def _c(con):
            if not _is_owner(con, filed_by):                  # as his, the module refuses with the command that does it
                _page_unread(con, log, authority_id, copy_stamp)
            return _check(con, authority_id, says=says, how_checked=how_checked, who=filed_by, good_law=good_law, good_law_note=good_law_note,
                          quote=quote, copy_doc=copy_doc, copy_stamp=copy_stamp, citation=citation)
        return run(_c)

    @tool(description="Record that a draft (DR3), front (FR2) or note (N5) relies on an authority, and where in it ('motion, argument II.B'; file_no names "
                      "the draft's file if you know it). It is kept as made. A warning, not a refusal, if the authority isn't checked. Ending a use takes "
                      "it out of play, so it is the person's call (rule 30). filed_by: your name.")
    def use_authority(authority_id: str, used_in: str, where_text: str, filed_by: str, file_no: Optional[int] = None) -> dict:
        return run(lambda con: _usage(con, authority_id, used_in, where_text, who=filed_by, file_no=file_no))


_list, _open, _add, _update, _check, _usage = list_authorities, open_authority, add_authority, update_authority, check_authority, use_authority


# ---------------------------------------------------------------------------------------------------------- the command line
def _connect(path):
    from ..db import connect
    return connect(path)


def add_parsers(sub, db_arg) -> None:
    def show(a):
        res = list_authorities(_connect(a.db), a.status, a.kind, a.used_in)
        print(("Authorities: " + ", ".join(f"{c} {s}" for s, c in sorted(res["counts"].items()))) if res["counts"] else "No authorities yet.")
        for r in res["authorities"]:
            by = f", by {r['checked_by']} on {r['checked_at']}" if r["checked_by"] else ""
            print(f"  {r['authority_id']}  [{r['kind']}]  {r['status']}{by}  good law: {r['good_law']}  {r['live_uses']} uses  {r['citation']}")
        print("(Working records: not facts. Open one with `arepo open AU1`.)")
        return 0

    def add(a):
        print(add_authority(_connect(a.db), kind=a.kind, citation=a.citation, who=a.who, name=a.name, pinpoint=a.pinpoint, says=a.says, quote=a.quote,
                            copy_doc=a.copy_doc, copy_stamp=a.copy_stamp, links=a.link or [], came_from=a.came_from)["message"])
        return 0

    def check(a):
        print(check_authority(_connect(a.db), a.authority_id, says=a.says, how_checked=a.how, who=a.who, good_law=a.good_law,
                              good_law_note=a.good_law_note, quote=a.quote, copy_doc=a.copy_doc, copy_stamp=a.copy_stamp, citation=a.citation,
                              ticked=True)["message"])
        return 0

    def edit(a):
        print(update_authority(_connect(a.db), a.authority_id, who=a.who, why=a.why, kind=a.kind, citation=a.citation, name=a.name, pinpoint=a.pinpoint,
                               says=a.says, quote=a.quote, copy_doc=a.copy_doc, copy_stamp=a.copy_stamp, status=a.status, good_law=a.good_law,
                               good_law_note=a.good_law_note, came_from=a.came_from, add_links=a.link or [], ticked=True)["message"])
        return 0

    def use(a):
        print(use_authority(_connect(a.db), a.authority_id, a.used_in, a.where, who=a.who, file_no=a.file_no)["message"])
        return 0

    def unuse(a):
        print(unuse_authority(_connect(a.db), a.authority_id, a.used_in, a.where, who=a.who, why=a.why, ticked=True)["message"])
        return 0

    def fields(s):
        s.add_argument("--name", default=None)
        s.add_argument("--pinpoint", default=None)
        s.add_argument("--says", default=None, help="What it says, in plain words.")
        s.add_argument("--quote", default=None, help="A passage in its own words, which Arepo looks for in the copy's banked text.")
        s.add_argument("--copy-doc", default=None, help="Where a copy of it sits in the record (DOC0007).")
        s.add_argument("--copy-stamp", default=None, help="The page of the copy (a page stamp).")

    s = sub.add_parser("authorities", help="The authorities relied on (cases, statutes, rules): checked or not, by whom, and where each is used. Reads only.")
    db_arg(s)
    s.add_argument("--status", default="all", choices=("all", "live") + STATUSES)
    s.add_argument("--kind", default=None, choices=KINDS)
    s.add_argument("--used-in", default=None, help="Only the authorities this draft, front or note (DR3) uses.")
    s.set_defaults(fn=show)

    s = sub.add_parser("authority-add", help="Put an authority on the list (not checked).")
    db_arg(s)
    s.add_argument("--kind", required=True, choices=KINDS)
    s.add_argument("--citation", required=True, help="Exactly as it will be cited.")
    fields(s)
    s.add_argument("--came-from", default=None)
    s.add_argument("--link", action="append", help="What it relates to (a note, clock ...).")
    s.add_argument("--who", required=True)
    s.set_defaults(fn=add)

    s = sub.add_parser("authority-check", help="Record a check of an authority under --who's own name: what it says, and how it was checked. "
                                              "Recording one as the owner's needs his yes.")
    db_arg(s)
    s.add_argument("authority_id")
    s.add_argument("--says", required=True)
    s.add_argument("--how", required=True, help="How it was checked, e.g. 'read the copy at HILL000900-02' or 'read on the court's site, no copy kept'.")
    s.add_argument("--good-law", default="not known", choices=GOOD_LAW)
    s.add_argument("--good-law-note", default=None)
    s.add_argument("--quote", default=None)
    s.add_argument("--copy-doc", default=None)
    s.add_argument("--copy-stamp", default=None)
    s.add_argument("--citation", default=None, help="To correct the citation as part of the check.")
    s.add_argument("--who", required=True, help="Who made the check. It is recorded under this name.")
    s.set_defaults(fn=check)

    s = sub.add_parser("authority-edit", help="Change an authority: its words, its good law, or drop it (takes it out of play: asks first). "
                                              "Changing what was checked drops it to needs re-check.")
    db_arg(s)
    s.add_argument("authority_id")
    s.add_argument("--why", required=True)
    s.add_argument("--kind", default=None, choices=KINDS)
    s.add_argument("--citation", default=None)
    fields(s)
    s.add_argument("--status", default=None, choices=("dropped", "needs re-check", "not checked"))
    s.add_argument("--good-law", default=None, choices=GOOD_LAW)
    s.add_argument("--good-law-note", default=None)
    s.add_argument("--came-from", default=None)
    s.add_argument("--link", action="append")
    s.add_argument("--who", required=True)
    s.set_defaults(fn=edit)

    s = sub.add_parser("authority-use", help="Record that a draft, front or note relies on an authority, and where in it.")
    db_arg(s)
    s.add_argument("authority_id")
    s.add_argument("used_in", help="The draft (DR3), front (FR2) or note (N5).")
    s.add_argument("--where", required=True, help="Where in it, e.g. 'motion, argument II.B'.")
    s.add_argument("--file-no", type=int, default=None)
    s.add_argument("--who", required=True)
    s.set_defaults(fn=use)

    s = sub.add_parser("authority-unuse", help="End a use of an authority (takes it out of play: asks first). The use is kept, marked ended.")
    db_arg(s)
    s.add_argument("authority_id")
    s.add_argument("used_in")
    s.add_argument("--where", required=True)
    s.add_argument("--why", required=True)
    s.add_argument("--who", required=True)
    s.set_defaults(fn=unuse)
