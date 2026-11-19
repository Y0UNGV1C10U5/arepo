"""Scrubbing the older backups of what was erased for good (R101, design B5: backups and older copies).

Erasing deletes a thing from the live record. Every backup made while it was in the record still holds it, and Arepo never deletes
a backup. This is the separate, owner-only step that rewrites those backups so they no longer hold it either.

Each backup that holds the thing is unpacked to a private work file BESIDE it (never a system temp folder), and there the thing is
dealt with exactly as in the live record, by the same code: if it is in view in that backup it is first taken out of view the normal
way (arepo.hidden.take_out), then erased the normal way (arepo.erase's plan, its blockers and its transaction, then its clean-up and
VACUUM with secure_delete). The copy so ends as a record that was erased in the ordinary way: its own chain proves, its own record
check is clean, and it works as a restore. If something in that old backup still rests on the thing (the live record may have
dropped it since), erasing it there would leave a backup that can't be restored: that backup is refused, named, and not touched.

Order of work, so that a stop anywhere leaves each backup either as it was or as it will be, never half, and a re-run finishes:
  1. every rewritten copy is built beside its backup (hidden names), packed, fsynced, and checked;
  2. the live log gets ONE `scrub` line (each backup's old and new fingerprints, the line before the scrub's own lines, the table
     counts before): the point of no return, saved in one transaction;
  3. each backup is replaced by its new copy (os.replace), then its .sha256 and its NAME.scrubbed.json (both written again from
     the log line, so a re-run can always finish them).

The proof of a scrubbed backup (verify_backup) is its own chain and check, PLUS: the line just before the scrub's own lines is the
live log's own line (same fingerprint); the live log's `scrub` line names this very file by its fingerprint; and no row went but
the ones the scrub's own take-out line says went. The `scrub` line is an extra condition, never a replacement.
"""
from __future__ import annotations

import collections
import datetime as _dt
import gzip
import hashlib
import json
import os
import re
import sqlite3

from . import erase, hidden
from . import db as _db
from .db import ArepoError, MIGRATES_FROM, SCHEMA_VERSION, audit, begin_write, canonical, is_busy, sha256_file

from .lanes import CLEAR as lanes_CLEAR
SCRUBBED = ".scrubbed.json"
HIDE_WHY = "Taken out of view first, as in the live record, so that it could be erased in this older backup too."
SKIP_COUNT = {"audit", "taken_out", "erasing", "meta"}
BUSY = "The record is busy: another program is using it. Try again in a moment. Nothing was changed."


def _phase(name: str, **kw) -> None:
    """A place the tests can stop a scrub, to prove it is safe to be stopped there. Does nothing."""


class _Left(Exception):
    """A backup that is left alone, with the plain reason."""


# ------------------------------------------------------------------------------------------------------------ small things
def _live_path(con: sqlite3.Connection) -> str:
    for r in con.execute("PRAGMA database_list"):
        if r[1] == "main" and r[2]:
            return os.path.realpath(r[2])
    raise ArepoError("This record has no file on disk, so it has no backups beside it.")


def _folder(con: sqlite3.Connection) -> str:
    return os.path.join(os.path.dirname(_live_path(con)), *erase.BACKUPS)


def _iso(t: float) -> str:
    return _dt.datetime.fromtimestamp(t, _dt.timezone.utc).replace(microsecond=0).isoformat()


def _fsync_dir(folder: str) -> None:
    try:
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _write_file(path: str, data: bytes) -> None:
    with open(path, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def _hidden(folder: str, name: str, what: str) -> str:
    return os.path.join(folder, f".{name}.scrub-{what}")


def counts(con: sqlite3.Connection) -> dict:
    """Rows per table (the log, the take-out table, the table `erasing`, meta and the search index's own tables left out)."""
    out = {}
    for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
                            "AND name NOT LIKE 'search_index%' ORDER BY name").fetchall():
        if t not in SKIP_COUNT:
            out[t] = con.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0]
    return out


def _erased(con: sqlite3.Connection, ids: list) -> dict:
    """{id: seq of the live log's take-out line that erased it}. Anything not erased for good is refused, plainly."""
    lines = {}
    for seq, detail in con.execute("SELECT seq, detail_json FROM audit WHERE action = 'take-out' AND detail_json LIKE '%\"erased\"%' ORDER BY seq"):
        try:
            d = json.loads(detail)
        except ValueError:
            continue
        if d.get("change") == "erased":
            for it in d.get("items") or []:
                if it.get("id") in ids:
                    lines[it["id"]] = seq
    for i in ids:
        if i not in lines:
            last = hidden.last_change(con, i)
            how = " It is only out of view: erase it first (`arepo take-out-preview`, then `arepo take-out --erase`)." if last and last["change"] == "out of view" else ""
            raise ArepoError(f"{i} isn't erased for good in the record, and scrubbing backups only follows an erase for good.{how} Nothing was changed.")
    return lines


def _approved(live: sqlite3.Connection, ids: list) -> set:
    """Every id the live record's take-out (erase) line(s) for these things say they retired: what Andy's approved erase really removed.
    erase.py writes the list as `retired` in the line's detail (the things named count too)."""
    out = set()
    for seq in set(_erased(live, ids).values()):
        row = live.execute("SELECT detail_json FROM audit WHERE seq = ?", (seq,)).fetchone()
        d = json.loads(row[0])
        out |= set(d.get("retired") or []) | {it.get("id") for it in d.get("items") or [] if it.get("id")}
    return out


def _chain(live: sqlite3.Connection, name: str) -> list:
    """The live log's `scrub` lines that name this file, oldest first: [{seq, at, actor, **entry}]."""
    out = []
    for r in live.execute("SELECT seq, at, actor, detail_json FROM audit WHERE action = 'scrub' ORDER BY seq"):
        try:
            d = json.loads(r[3])
        except ValueError:
            continue
        e = (d.get("backups") or {}).get(name)
        if isinstance(e, dict):
            out.append({"seq": r[0], "at": r[1], "actor": r[2], "take_out_seqs": d.get("take_out_seqs") or [], **e})
    return out


def _read_gz_or_plain(path: str) -> bytes:
    if path.endswith(".gz"):
        with gzip.open(path, "rb") as g:
            return g.read()
    with open(path, "rb") as f:
        return f.read()


def _pack(fileobj, body: bytes) -> None:
    """Write `body` gzipped (no clock in it) to an open file."""
    with gzip.GzipFile(fileobj=fileobj, mode="wb", mtime=0) as g:
        g.write(body)


def _read_by_name(name: str, path: str) -> bytes:
    """The bytes of a file the way verify_backup opens it: unpacked if its NAME ends in .gz, as it is otherwise."""
    if name.endswith(".gz"):
        with gzip.open(path, "rb") as g:
            return g.read()
    with open(path, "rb") as f:
        return f.read()


def _open_mem(data: bytes) -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.deserialize(data)
    c.row_factory = sqlite3.Row
    return c


def _ro(path: str, wait: float = 5) -> sqlite3.Connection:
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=wait)
    c.row_factory = sqlite3.Row
    return c


# ------------------------------------------------------------------------------------------------------------ the proof
def _migrate_lines_problems(rows: list, migrated: dict) -> list:
    """The lines a bring-up added right after `kept_through`, in order: the fingerprint line only when it added fingerprints, then
    exactly one `migrate` line that says from which format to which."""
    want = (["fingerprint"] if migrated.get("added", {}).get("prints") else []) + ["migrate"]
    got = [r["action"] for r in rows[:migrated.get("lines", len(want))]]
    out = []
    if got != want or migrated.get("lines") != len(want):
        out.append(f"the lines after line {rows[0]['seq'] - 1 if rows else '?'} aren't the bring-up's own ({', '.join(got) or 'none'}; expected {', '.join(want)})")
        return out
    try:
        d = json.loads(rows[len(want) - 1]["detail_json"])
    except ValueError:
        return ["its `migrate` line can't be read"]
    if d.get("from") != migrated.get("from") or d.get("to") != migrated.get("to") or d.get("to") != SCHEMA_VERSION:
        out.append("its `migrate` line doesn't say what the scrub recorded (from which format, to which)")
    return out


def _is_side_line(r) -> bool:
    """A log line that is the erase's own side change: `authority-edit` or `discovery-edit` with exactly the words the erase gives when it
    clears a link to what it erased (erase.CLEARED_WHY). It sits between the scrub's take-out-of-view lines and its erase line."""
    if r["action"] not in ("authority-edit", "discovery-edit"):
        return False
    try:
        return json.loads(r["detail_json"]).get("why") in erase.CLEARED_WHY.values()
    except ValueError:
        return False


def row_problems(con: sqlite3.Connection, kept_through: int, before: dict, migrated=None) -> list:
    """What is wrong with the rows of a scrubbed copy: after the line `kept_through` there are only the scrub's own lines (when the
    backup was brought up first: exactly the bring-up's own lines, then take-out lines), and no table has fewer rows than it had
    before (plus exactly what the bring-up added, as the scrub recorded it) minus the rows its own erase line says went."""
    out = []
    rows = con.execute("SELECT seq, action, detail_json FROM audit WHERE seq > ? ORDER BY seq", (kept_through,)).fetchall()
    allowed = {}
    if migrated:
        out += _migrate_lines_problems(rows, migrated)
        rows = rows[migrated.get("lines", 0):]
        allowed = dict(migrated.get("added") or {})
    removed = {}
    for r in rows:
        if _is_side_line(r):             # the erase's own clearing of a link by a new version (an authority's copy, a response's request)
            continue
        if r["action"] != "take-out":
            out.append(f"line {r['seq']}, after the scrub's own lines begin, isn't a take-out line ({r['action']})")
            continue
        try:
            d = json.loads(r["detail_json"])
        except ValueError:
            out.append(f"line {r['seq']} can't be read")
            continue
        for it in d.get("items") or []:
            for t, n in (it.get("rows") or {}).items():
                removed[t] = removed.get(t, 0) + n
    after = counts(con)
    for t, n in (before or {}).items():
        want = n + allowed.get(t, 0) - removed.get(t, 0)
        if after.get(t, 0) < want:
            out.append(f"{t} has {after.get(t, 0)} rows but at least {want} were expected: a row went that its erase line doesn't account for")
    return out


def _own_lines_ok(con: sqlite3.Connection, kept_through: int, added: int) -> list:
    n = con.execute("SELECT count(*) FROM audit WHERE seq > ?", (kept_through,)).fetchone()[0]
    return [] if n == added else [f"it has {n} log lines after line {kept_through}, but the scrub recorded {added}"]


def blanked_problems(copy: sqlite3.Connection, live: sqlite3.Connection, kept: int, take_out_seqs) -> list:
    """The log lines blanked in a scrubbed copy, up to line `kept`, must be exactly the lines the LIVE record's own take-out line(s) for
    these things blanked (those at or before `kept`), plus the ones the copy's own earlier erase lines say they blanked already. A line
    blanked for any other reason, or one that should be and isn't, is wrong."""
    from .db import placeholder_of
    actual = {r[0] for r in copy.execute("SELECT seq, detail_json FROM audit WHERE seq <= ?", (kept,)) if placeholder_of(r[1]) is not None}

    def blanked_by(detail: str) -> set:
        try:
            d = json.loads(detail)
        except ValueError:
            return set()
        return {int(k) for k in (d.get("blanked") or {}) if str(k).isdigit() and int(k) <= kept} if d.get("change") == "erased" else set()
    want = set()
    for (detail,) in copy.execute("SELECT detail_json FROM audit WHERE seq <= ? AND action = 'take-out' AND detail_json LIKE '%\"erased\"%'", (kept,)):
        want |= blanked_by(detail)
    for seq in take_out_seqs:
        row = live.execute("SELECT detail_json FROM audit WHERE seq = ? AND action = 'take-out'", (seq,)).fetchone()
        want |= blanked_by(row[0]) if row else set()
    out = []
    if actual - want:
        out.append(f"{len(actual - want)} log line(s) up to line {kept} are blanked in it that neither its own earlier erase lines nor the live record's own take-out line account for")
    if want - actual:
        out.append(f"{len(want - actual)} log line(s) up to line {kept} that the live record's own take-out line blanked are not blanked in it")
    return out


def proof(con: sqlite3.Connection, live_path: str, backup_path: str, sha: str):
    """For verify_backup: (problems, notes, handled). `handled` is False when this file isn't a scrubbed one: no `scrub` line in the live
    log names this file's own bytes (their fingerprint, worked out by the caller from the file itself). NAME.scrubbed.json is only a
    convenience copy and never decides anything: missing, forged or stale, it changes nothing, either way. A busy live record raises
    sqlite3.OperationalError (the caller says 'not proved this time')."""
    name = os.path.basename(backup_path)
    has_meta = os.path.isfile(backup_path + SCRUBBED)
    if not os.path.isfile(live_path):
        return [], [], False
    try:
        live = _ro(live_path, _db.PROOF_WAIT)
    except sqlite3.Error:
        return [], [], False
    try:
        try:
            chain = _chain(live, name)
        except sqlite3.OperationalError as x:
            if is_busy(x):
                raise
            return [], [], False
        except sqlite3.Error:
            return [], [], False
        mine = [i for i, c in enumerate(chain) if c.get("new_sha256") == sha]
        if not mine:
            return [], ([f"a stray {name}{SCRUBBED} is beside it, but no `scrub` line in the live record's log names this file's own fingerprint: "
                         "it is proved as an ordinary backup (the next scrub run clears the stray file)"] if has_meta else []), False
        chain = chain[:mine[-1] + 1]
        p = []
        for a, b in zip(chain, chain[1:]):
            if b.get("old_sha256") != a.get("new_sha256"):
                p.append("the live log's scrub lines for it don't follow one another")
        first, last = chain[0], chain[-1]
        kept = first.get("kept_through")
        if not isinstance(kept, int):
            p.append("the `scrub` line doesn't say which log line was kept")
            return p, [], True
        # the line just before the scrub's own lines: the live log's own line, with the same fingerprint (blanking keeps it)
        lv = live.execute("SELECT hash FROM audit WHERE seq = ?", (kept,)).fetchone()
        bk = con.execute("SELECT hash FROM audit WHERE seq = ?", (kept,)).fetchone()
        if not lv or lv[0] != first.get("kept_hash"):
            p.append(f"the live log's line {kept} isn't the one the `scrub` line recorded")
        if not bk or bk[0] != first.get("kept_hash") or (lv and bk and bk[0] != lv[0]):
            p.append(f"its line {kept} isn't the live record's line {kept} (the same fingerprint): it isn't a copy of this record as it was")
        p += _own_lines_ok(con, kept, last.get("added_total"))
        p += row_problems(con, kept, first.get("before") or {}, first.get("migrated"))
        p += blanked_problems(con, live, kept, sorted({s for c in chain for s in (c.get("take_out_seqs") or [])}))
        notes = [f"scrubbed: its own log ends in its own take-out line; line {kept} is the live record's line {kept}, and the live log's `scrub` line "
                 f"(line {last['seq']}) names this file by its own fingerprint"]
        return p, notes, True
    finally:
        live.close()


# ------------------------------------------------------------------------------------------------------------ looking at a file
def _names(folder: str) -> list:
    out = []
    for n in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        if n.startswith(".") or n.endswith((".sha256", ".json", ".part", ".new", ".tmp")):
            continue
        if n.endswith(".db.gz") or n.endswith(".db"):
            out.append(n)
    return out


def _classify(live: sqlite3.Connection, live_path: str, path: str, ids: list, kind: str) -> dict:
    """Everything the preview and the run need to know about one file. Never writes."""
    name = os.path.basename(path)
    st = os.stat(path)
    e = {"name": name, "kind": kind, "path": path, "made": _iso(st.st_mtime), "size": st.st_size, "sha256": sha256_file(path),
         "state": "", "reason": "", "hold": [], "chain": [], "format": "", "earlier": False}
    try:
        _inspect(live, live_path, path, ids, kind, e)
    except _Left as x:
        e["state"], e["reason"] = "not scrubbed", str(x)
    return e


def _inspect(live, live_path, path, ids, kind, e) -> None:
    name = e["name"]
    side = path + ".sha256"
    if os.path.isfile(side):
        said = (open(side, encoding="utf-8").read().split() or [""])[0].lower()
        if said != e["sha256"]:
            raise _Left("its bytes don't match the fingerprint file beside it, so it was changed after it was made: left alone")
    elif kind == "backup":
        raise _Left("it has no fingerprint file (.sha256) beside it, so there is no way to know it is whole and unchanged: left alone, "
                    "and it may still hold the thing")
    try:
        data = _read_gz_or_plain(path)
        mem = _open_mem(data)
        view = mem
    except (OSError, EOFError, sqlite3.DatabaseError, ValueError, gzip.BadGzipFile) as x:
        raise _Left(f"it can't be opened ({type(x).__name__}), so nothing can be said about what it holds: left alone") from None
    try:
        try:
            ok = mem.execute("PRAGMA integrity_check").fetchone()[0]
            version = mem.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
            version = version[0] if version else None
        except sqlite3.DatabaseError as x:
            raise _Left(f"it can't be opened ({x}), so nothing can be said about what it holds: left alone") from None
        if ok != "ok":
            raise _Left("it isn't whole (SQLite's own check fails): left alone")
        e["format"] = version
        if version != SCHEMA_VERSION:
            if version not in MIGRATES_FROM:
                newer = isinstance(version, str) and version.isdigit() and int(version) > int(SCHEMA_VERSION)
                raise _Left(f"it was made by {'a newer Arepo than this one ' if newer else ''}(schema {version}; this Arepo reads schema {SCHEMA_VERSION}) and "
                            + ("can't be read safely" if newer else "this Arepo can't bring it up to the current format") + ". It is left alone and still holds the thing")
            e["earlier"] = True
            try:                      # the same all-or-nothing code the real scrub will run on its private copy, here on a copy in memory: nothing is written
                view = _open_mem(data)
                _db.migrate_open(view, "(a copy of the backup, in memory)", "arepo")
            except Exception as x:
                raise _Left(f"it is at an earlier format (schema {version}) and can't be brought up to the current one ({x}): left alone and still holds the thing") from None
        chain = _chain(live, name)             # tied to the live `scrub` line by this file's OWN fingerprint, never by NAME.scrubbed.json
        mine = [i for i, c in enumerate(chain) if c.get("new_sha256") == e["sha256"]]
        e["chain"] = chain[:mine[-1] + 1] if mine else []
        from .db import verify_backup
        pr = verify_backup(live_path, path)    # it must PROVE, not only match its fingerprint file
        if pr["problems"]:
            raise _Left(("it was scrubbed before and doesn't prove now (" if e["chain"] else "it doesn't prove (") + "; ".join(pr["problems"]) + "): left alone")
        last = mem.execute("SELECT seq, hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
        if last is None:
            raise _Left("its log is empty, so it can't be shown to be a copy of this record: left alone")
        held = [i for i in ids if hidden.kind_of(view, i) not in (None, hidden.HIDDEN_WITH_DOCUMENT)]
        e["hold"] = held
        if not held:
            e["state"] = "holds nothing"
            return
        block = erase._blockers(view, [{"kind": hidden.kind_of(view, i), "id": i} for i in held], set(held))
        if block:
            # a row of the four tables that rests on it in THIS backup but has since been corrected to other paper in the live record (so the
            # live erase did not erase it): P4. Erasing the thing here would take the row too, so the backup is left whole and the preview says why.
            moved_on = sorted(b["id"] for b in block if b["side"] == "table" and hidden.kind_of(live, b["id"]) is not None)
            raise _Left("not scrubbed, because " + "; ".join(f"{b['id']} ({b['kind']}) {b['how']}" for b in block)
                        + f" -- it rests on it there. Erasing {', '.join(sorted({b['of'] for b in block}))} in this older backup would leave a backup that "
                        "can't be restored, so it is left exactly as it is and still holds it. "
                        + (f"{', '.join(moved_on)} was corrected to other paper in the live record after this backup was made, so it no longer rests on it "
                           "there and the live erase did not erase it: this backup stays whole, as it was." if moved_on else
                           "Erase those in the live record too and name them in the same command"))
        e["state"] = "holds it"
        if e["earlier"]:
            e["reason"] = (f"it is at an earlier format (schema {version}) and will be brought up to the current one as part of the "
                           f"scrub (to schema {SCHEMA_VERSION}), in a private copy beside it; the older Arepo can no longer open this {'record file' if kind == 'record' else 'backup'} afterwards")
    finally:
        mem.close()
        if view is not mem:
            view.close()


def _selection(live, live_path, folder, ids, backups, records, bring_up=False) -> list:
    out = []
    names = _names(folder)
    if backups:
        for b in backups:
            if os.path.basename(b) not in names:
                raise ArepoError(f"There is no backup called {b} in {os.path.join(*erase.BACKUPS)}. Nothing was changed.")
        names = [os.path.basename(b) for b in dict.fromkeys(backups)]
    for n in names:
        out.append(_classify(live, live_path, os.path.join(folder, n), ids, "backup"))
    for r in dict.fromkeys(records or ()):
        out.append(_record(live, live_path, r, ids, bring_up))
    return out


def _record(live, live_path, given: str, ids: list, bring_up=False) -> dict:
    """An older record kept beside the live one, named one by one. One at an earlier format is refused plainly, never migrated."""
    root = os.path.dirname(live_path)
    path = given if os.path.isabs(given) else os.path.join(root, given)
    name = os.path.basename(path)
    e = {"name": name, "kind": "record", "path": path, "made": "", "size": 0, "sha256": "", "state": "not scrubbed", "reason": "", "hold": [], "chain": [], "format": "", "earlier": False}
    if not os.path.isfile(path):
        e["reason"] = "there is no such file"
        return e
    st = os.stat(path)
    e.update(made=_iso(st.st_mtime), size=st.st_size, sha256=sha256_file(path))
    if os.path.realpath(path) == live_path or os.path.samefile(path, live_path):
        raise ArepoError("That is the live record itself, not an older one. Nothing was changed.")
    if os.path.dirname(os.path.realpath(path)) != root:
        raise ArepoError(f"{given} isn't beside the live record. Only older records kept in the same folder can be named. Nothing was changed.")
    for left in ("-journal", "-wal"):
        if os.path.exists(path + left):           # SQLite would apply that leftover to the new file after the replace
            raise ArepoError(f"{name} has a leftover {name}{left} file beside it (an earlier write to it was cut short), which SQLite would apply to "
                             f"the scrubbed file. It is left alone and still holds whatever it held. Settle that first (open it once with the Arepo that made it, "
                             "or take the leftover file out of the way yourself). Nothing was changed.")
    try:
        c = _ro(path)
        try:
            v = c.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        finally:
            c.close()
    except sqlite3.Error:
        raise ArepoError(f"{name} can't be opened as an Arepo record, so it can't be scrubbed. It is left alone. Nothing was changed.") from None
    v = v[0] if v else None
    if v != SCHEMA_VERSION and v not in MIGRATES_FROM:
        newer = isinstance(v, str) and v.isdigit() and int(v) > int(SCHEMA_VERSION)
        raise ArepoError(f"{name} was made by {'a newer Arepo than this one ' if newer else ''}(format {v}; this Arepo reads format {SCHEMA_VERSION}) and "
                         + ("can't be read safely" if newer else "this Arepo can't bring it up to the current format") + f", so it can't be scrubbed here. It still holds "
                         "whatever it held and is not changed. Nothing was changed.")
    if v != SCHEMA_VERSION and not bring_up:
        raise ArepoError(
            f"{name} is an older record (format {v}); this Arepo reads format {SCHEMA_VERSION} and can't open it, and it is not changed or migrated "
            "here. It still holds whatever it held. What to do: the same scrub can bring it up to the current format as it scrubs it, if Andy adds "
            f"--bring-up-older-records (after that the older Arepo can no longer open that record file); or scrub it with the Arepo that made it (tell Andy: "
            "it needs a build session), or leave it and accept that it still holds the erased thing, or take it out of the way yourself once you no "
            "longer need the way back. Nothing was changed.")
    try:
        _inspect(live, live_path, path, ids, "record", e)
    except _Left as x:
        e["state"], e["reason"] = "not scrubbed", str(x)
    return e


def _fresh(live: sqlite3.Connection, live_path: str, folder: str, need_seq: int):
    """The newest unscrubbed backup that was made after the erase and proves now, or None."""
    from .db import verify_backup
    files = [os.path.join(folder, n) for n in _names(folder) if n.endswith(".gz") and not _chain(live, n)]       # never named by a `scrub` line: the json beside a file decides nothing
    for p in sorted(files, key=lambda x: (os.path.getmtime(x), x), reverse=True):
        try:
            mem = _open_mem(_read_gz_or_plain(p))
            try:
                last = mem.execute("SELECT max(seq) FROM audit").fetchone()[0]
            finally:
                mem.close()
        except (OSError, EOFError, sqlite3.DatabaseError, ValueError):
            continue
        if last is None or last < need_seq:
            continue
        if not verify_backup(live_path, p)["problems"]:
            return os.path.basename(p)
    return None


# ------------------------------------------------------------------------------------------------------------ the preview
def _pending(live: sqlite3.Connection, folder: str) -> list:
    """Scrubs the live log recorded that were stopped before every file was replaced and written: [(entry, line)]."""
    root = os.path.dirname(_live_path(live))
    last = {}
    for r in live.execute("SELECT seq, at, actor, detail_json FROM audit WHERE action = 'scrub' ORDER BY seq"):
        try:
            d = json.loads(r[3])
        except ValueError:
            continue
        for name, e in (d.get("backups") or {}).items():
            last[name] = ({"seq": r[0], "at": r[1], "actor": r[2], "ids": d.get("taken_out") or [], "take_out_seqs": d.get("take_out_seqs") or []}, e)
    out = []
    for name, (line, e) in sorted(last.items()):
        path = os.path.join(root if e.get("kind") == "record" else folder, name)
        if not os.path.isfile(path):
            continue
        tmp = _hidden(os.path.dirname(path), name, "new")
        todo = os.path.isfile(tmp) and sha256_file(path) == e["old_sha256"]
        if not todo and not _written(path, e):
            todo = sha256_file(path) == e["new_sha256"]
        if todo:
            out.append(({"name": name, "path": path, **e}, line))
    return out


def _written(path: str, e: dict) -> bool:
    """The fingerprint file and the NAME.scrubbed.json beside a scrubbed file are both there and say its new fingerprint."""
    try:
        j = json.load(open(path + SCRUBBED, encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if j.get("new_sha256") != e["new_sha256"]:
        return False
    side = path + ".sha256"
    if os.path.isfile(side):
        return (open(side, encoding="utf-8").read().split() or [""])[0] == e["new_sha256"]
    return e.get("kind") == "record"


def _listing(sel: list) -> list:
    return [{"name": e["name"], "kind": e["kind"], "made": e["made"], "size": e["size"], "sha256": e["sha256"], "state": e["state"],
             "reason": e["reason"], "format": e.get("format", ""), "brought_up": bool(e.get("earlier")) and e["state"] in ("holds it", "scrubbed")} for e in sel]


def preview(con: sqlite3.Connection, ids, backups=None, records=(), bring_up_older_records=False) -> dict:
    """Which backup files still hold these erased things (names, dates, sizes, never their words), which would be scrubbed, which are
    left alone and why, and a fingerprint the real run must match. A plain read: nothing is written."""
    try:
        return _preview(con, ids, backups, records, bring_up_older_records)
    except sqlite3.OperationalError as e:
        if is_busy(e):
            raise ArepoError(BUSY) from None
        raise


def _preview(con, ids, backups, records, bring_up=False) -> dict:
    ids = hidden._ids(ids)
    lines = _erased(con, ids)
    live_path, folder = _live_path(con), _folder(con)
    sel = _selection(con, live_path, folder, ids, backups, records, bring_up)
    pend = _pending(con, folder)
    last = con.execute("SELECT seq, hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
    fresh = _fresh(con, live_path, folder, max(lines.values()))
    body = {"ids": ids, "take_out_seqs": sorted(set(lines.values())), "log_last": [last["seq"], last["hash"]] if last else None,
            "backups": _listing(sel), "pending": [e["name"] for e, _ in pend], "fresh_backup": fresh,
            "selected": sorted(backups or []), "records": sorted(records or []), "bring_up_older_records": bool(bring_up)}
    fp = hashlib.sha256(canonical(["scrub preview", body]).encode("utf-8")).hexdigest()
    return {"preview_sha256": fp, **body,
            "what_happens": ("Each backup listed as 'holds it' is rewritten for good so it no longer holds the erased things: in a private copy beside it, "
                             "each is taken out of view if it was in view there, then erased the way the live record's erase did it, the file is rewritten "
                             "(VACUUM, secure delete) and replaced in one step, and its fingerprint file is written again. The live log gets one `scrub` "
                             "line with each file's old and new fingerprints. A backup that doesn't hold them is not touched. A backup where something "
                             "rests on them is not touched and is named. This can't be undone: the old copy of each rewritten backup is gone. A file listed as at an earlier format is first brought up to \
the current format in its private copy (Arepo's own migrate, which adds its own line to the copy's log) and is then scrubbed as above: it \
is a current-format file afterwards, and the older Arepo can no longer open it.")}


# ------------------------------------------------------------------------------------------------------------ the run
def scrub(con: sqlite3.Connection, ids, *, who: str, why: str, preview_sha256: str, backups=None, records=(), bring_up_older_records=False) -> dict:
    """Scrub the backups, on the owner's word only, only for what is already erased for good, only after a preview of exactly this
    (its fingerprint must still match) and only when a fresh backup of the live record, made after the erase, proves."""
    try:
        return _scrub(con, ids, who, why, preview_sha256, backups, records, bring_up_older_records)
    except sqlite3.OperationalError as e:
        if is_busy(e):
            con.rollback()
            raise ArepoError(BUSY) from None
        raise


def _scrub(con, ids, who, why, preview_sha256, backups, records, bring_up=False) -> dict:
    ids = hidden._ids(ids)
    why = (why or "").strip()
    who = (who or "").strip()
    owner = hidden.owner(con)
    if who.casefold() != owner.casefold():
        raise ArepoError(f"Only {owner}, whose record this is, can scrub backups. `--who {who or '(nothing)'}` isn't him. Nothing was changed.")
    who = owner
    if not why:
        raise ArepoError("Say why: a few words, kept for good with the change. Nothing was changed.")
    if not (preview_sha256 or "").strip():
        raise ArepoError("Run `arepo scrub-backups-preview` for exactly these first and give its fingerprint as --preview. Nothing was changed.")
    if con.in_transaction:
        con.commit()
    p = _preview(con, ids, backups, records, bring_up)
    if p["preview_sha256"] != preview_sha256.strip().lower():
        raise ArepoError("That preview is out of date: the record or its backups have changed since it was made, or it was made for other things. "
                         "Run `arepo scrub-backups-preview` again and show Andy what it says now. Nothing was changed.")
    if not p["fresh_backup"]:
        raise ArepoError("There is no fresh backup of the live record, made after the erase, that proves. Make one first (the nightly job does, or "
                         "`arepo backup`), so there is a whole copy to come back to. Nothing was changed.")
    live_path, folder = _live_path(con), _folder(con)
    lock = _take_lock(folder)                    # one scrub at a time: they would clear each other's work files
    try:
        return _scrub_locked(con, ids, who, why, p, backups, records, bring_up, live_path, folder)
    finally:
        _remove(lock)


LOCK = ".scrub.lock"


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _take_lock(folder: str) -> str:
    """A lock file in the backups folder for the whole run (it holds the pid of the run). A second scrub is refused plainly; a lock whose
    pid is not alive is a stopped run's: it is cleared."""
    path = os.path.join(folder, LOCK)
    for _ in range(3):
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            try:
                with open(path, encoding="utf-8") as f:
                    pid = int((f.read().split() or ["0"])[0])
            except (OSError, ValueError):
                pid = 0
            if pid > 0 and _alive(pid):
                raise ArepoError(f"Another scrub is running (process {pid}; its lock is {LOCK} in the backups folder). Wait for it to finish, "
                                 "then run the preview again. Nothing was changed.") from None
            _remove(path)                         # a stopped run's lock
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
            f.flush()
            os.fsync(f.fileno())
        return path
    raise ArepoError(f"The scrub lock ({LOCK}) could not be taken. Nothing was changed.")


def _scrub_locked(con, ids, who, why, p, backups, records, bring_up, live_path, folder) -> dict:
    finished = _finish_pending(con, folder)
    _clear_stale(folder, [e["name"] for e, _ in _pending(con, folder)])
    sel = _selection(con, live_path, folder, ids, backups, records, bring_up)
    _clear_stray(con, sel)
    lines = _erased(con, ids)
    targets = [e for e in sel if e["state"] == "holds it"]
    built, temps = [], []
    try:
        for e in targets:
            try:
                built.append(_build(con, e, ids, who, why, p["preview_sha256"], temps))
            except _Left as x:
                e["state"], e["reason"] = "not scrubbed", str(x)
        if not built:
            return _result(sel, [], finished, None, "Nothing was rewritten.")
        _phase("all built")
        line = _write_line(con, who, ids, lines, why, p["preview_sha256"], built)
    except BaseException:
        if con.in_transaction:
            con.rollback()
        for t in temps:
            _remove(t)
        raise
    for b in built:
        _finish_one(b["name"], b["path"], b["entry"], line)
    return _result(sel, built, finished, line["seq"], "")


def _write_line(con, who, ids, lines, why, fp, built) -> dict:
    begin_write(con)
    for b in built:                                    # still the file the copy was made from
        if sha256_file(b["path"]) != b["entry"]["old_sha256"]:
            raise ArepoError(f"{b['name']} changed while it was being scrubbed, so nothing was changed. Run the preview again.")
    detail = {"taken_out": ids, "take_out_seqs": sorted(set(lines.values())), "why": why, "preview_sha256": fp,
              "backups": {b["name"]: b["entry"] for b in built}}
    audit(con, who, "scrub", ids[0], detail)
    row = con.execute("SELECT seq, at, actor FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
    con.commit()
    _phase("line written")
    return {"seq": row["seq"], "at": row["at"], "actor": row["actor"], "ids": ids, "take_out_seqs": sorted(set(lines.values()))}


def _result(sel, built, finished, line_seq, note) -> dict:
    done = [b["name"] for b in built]
    for e in sel:
        if e["name"] in done:
            e["state"], e["reason"] = "scrubbed", ""
    not_scrubbed = {e["name"]: e["reason"] for e in sel if e["state"] == "not scrubbed"}
    still = [e["name"] for e in sel if e["state"] == "not scrubbed" and e["hold"]]
    msg = (f"Scrubbed {len(done)} {'file' if len(done) == 1 else 'files'}: {', '.join(done)}. " if done else "") + note
    if finished:
        msg += f" Finished from an earlier stopped scrub: {', '.join(finished)}."
    if not_scrubbed:
        msg += " NOT scrubbed: " + "; ".join(f"{n}: {r}" for n, r in not_scrubbed.items()) + "."
    return {"scrubbed": done, "not_scrubbed": not_scrubbed, "still_holding": still, "finished_earlier": finished, "log_line": line_seq,
            "backups": _listing(sel), "message": msg.strip() or "Nothing holds it: there was nothing to scrub."}


def _build(live, e, ids, who, why, fp, temps) -> dict:
    """_build_inner, and whatever stops it (a refusal, an error) leaves no work file behind: they hold the thing's words."""
    folder, name = os.path.dirname(e["path"]), e["name"]
    work, new = _hidden(folder, name, "work"), _hidden(folder, name, "new")
    try:
        return _build_inner(live, e, ids, who, why, fp, temps)
    except BaseException:
        for t in (work, work + "-journal", work + "-wal", work + "-shm", new):
            _remove(t)
        raise


def _build_inner(live, e, ids, who, why, fp, temps) -> dict:
    """Make the rewritten copy of one file beside it, packed and checked. Writes only hidden files beside it. Raises _Left if this
    file can't be scrubbed (and is then left exactly as it is)."""
    path, name = e["path"], e["name"]
    folder = os.path.dirname(path)
    work, new = _hidden(folder, name, "work"), _hidden(folder, name, "new")
    for t in (work, work + "-journal", work + "-wal", work + "-shm", new):
        _remove(t)
    temps += [work, work + "-journal", work + "-wal", work + "-shm", new]
    with open(path, "rb") as f:                              # ONE read: its fingerprint and its contents are of the same bytes
        file_bytes = f.read()
    old_sha = hashlib.sha256(file_bytes).hexdigest()
    if old_sha != e["sha256"]:
        raise _Left("it changed while the preview was being turned into a scrub: left alone")
    data = gzip.decompress(file_bytes) if path.endswith(".gz") else file_bytes
    _write_file(work, data)
    _phase("unpacked", work=work)
    from .db import connect
    migrated = None
    base_bytes = data
    if e.get("earlier"):
        migrated = _bring_up(work, data, e)
        base_bytes = migrated.pop("base_bytes")
    wc = connect(work)
    try:
        wc.execute("PRAGMA journal_mode = DELETE")
        wc.execute("PRAGMA secure_delete = ON")
        chain = e["chain"]
        last = wc.execute("SELECT seq, hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
        if migrated:
            kept, kept_hash, before = migrated["kept_through"], migrated["kept_hash"], migrated["before"]
        else:
            kept, kept_hash = (chain[0]["kept_through"], chain[0]["kept_hash"]) if chain else (last["seq"], last["hash"])
            before = chain[0]["before"] if chain else counts(wc)
        if chain:
            migrated = chain[0].get("migrated")
        present = [i for i in ids if hidden.kind_of(wc, i) not in (None, hidden.HIDDEN_WITH_DOCUMENT)]
        try:
            view = [i for i in present if not hidden.is_hidden(wc, i)]
            if view:                                                        # in view in that backup: out of view first, the normal way
                hidden.take_out(wc, view, who=who, why=HIDE_WHY, preview_sha256=hidden.preview(wc, view)["preview_sha256"])
            _phase("taken out of view", work=work)
            plan = erase._plan(wc, present)
            ref = _open_mem(wc.serialize())           # the copy just before the erase: what the plan accounts for is worked out from it
            try:
                exp = _expected(ref, plan, view, present, _approved(live, ids))
                exp["who"] = who
            finally:
                ref.close()
            block = erase._blockers(wc, plan["specs"], set(present))
            if block:
                raise _Left("not scrubbed, because " + "; ".join(f"{b['id']} ({b['kind']}) {b['how']}" for b in block) + " -- it rests on it there: "
                            "erasing it in this older backup would leave a backup that can't be restored, so it is left exactly as it is and still holds it")
            for s in plan["specs"]:
                if hidden.why_repeats_it(wc, s["kind"], s["id"], why):
                    raise _Left(f"the why repeats {s['id']}'s own words, and the log keeps a why for good: say it in your own words")
            begin_write(wc)
            erase._transaction(wc, plan, [], who, why, fp)
            wc.commit()
        except ArepoError as x:
            raise _Left(f"not scrubbed: erasing it in this older backup was refused ({x}): left exactly as it is") from None
        _phase("erased", work=work)
        erase._clean(wc)
    finally:
        wc.close()
    _phase("vacuumed", work=work)
    seqs = sorted(set(_erased(live, ids).values()) | {s_ for c_ in e["chain"] for s_ in (c_.get("take_out_seqs") or [])})
    problems = _check_copy(work, kept, before, migrated, {"base": base_bytes, "exp": exp}, live, seqs)
    if problems:
        raise _Left("not scrubbed: the rows don't add up after the change (" + "; ".join(problems) + "): left exactly as it is")
    wc = connect(work)
    try:
        added = wc.execute("SELECT count(*) FROM audit WHERE seq > ?", (kept,)).fetchone()[0]
    finally:
        wc.close()
    with open(work, "rb") as f:
        body = f.read()                                         # the bytes that passed the gate
    if name.endswith(".gz"):                                    # packed only when its name says so: verify_backup opens a file by its name
        with open(new, "xb") as f:
            _pack(f, body)
            f.flush()
            os.fsync(f.fileno())
        _remove(work)
    else:
        os.replace(work, new)
        with open(new, "rb") as f:
            os.fsync(f.fileno())
    try:                                                        # read it back the way verify_backup will open it: it must be exactly those bytes
        back = _read_by_name(name, new)
    except (OSError, EOFError, ValueError) as x:
        raise _Left(f"not scrubbed: the new copy could not be read back as {name} will be opened ({type(x).__name__}: {x}): left exactly as it is") from None
    if back != body:
        raise _Left(f"not scrubbed: the new copy, read back as {name} will be opened, is not the bytes that passed the check: left exactly as it is")
    _fsync_dir(folder)
    _phase("packed", work=work)
    entry = {"old_sha256": old_sha, "new_sha256": sha256_file(new), "kept_through": kept, "kept_hash": kept_hash, "added_total": added,
             "before": before, "kind": e["kind"], "format_was": (chain[0].get("format_was") or SCHEMA_VERSION) if chain else (e.get("format") or SCHEMA_VERSION),
             "format_now": SCHEMA_VERSION}
    if migrated:
        entry["migrated"] = {k: migrated[k] for k in ("from", "to", "lines", "added")}
    return {"name": name, "path": path, "entry": entry}


def _bring_up(work: str, data: bytes, e: dict) -> dict:
    """An earlier-format copy: bring it up to the current format with Arepo's own all-or-nothing `migrate`, in the private work file,
    then look at what it did before anything is erased. Raises _Left (the backup is then left exactly as it is) if the migrate fails, or
    the migrated copy isn't clean, or it added anything but what a migrate of this format is known to add."""
    version = e["format"]
    orig = _open_mem(data)
    try:
        last = orig.execute("SELECT seq, hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
        pre = counts(orig)
    finally:
        orig.close()
    if last is None:
        raise _Left("its log is empty, so there is no line to tie it to the live record with: left exactly as it is")
    try:
        _db.migrate(work)
    except Exception as x:
        raise _Left(f"it is at an earlier format (schema {version}) and its private copy couldn't be brought up to the current one ({x}): left exactly as it is") from None
    _phase("migrated", work=work)
    problems = _clean_problems(work)
    if problems:
        raise _Left("not scrubbed: the copy, once brought up to the current format, isn't clean before anything is erased (" + "; ".join(problems) + "): left exactly as it is")
    c = _ro(work)
    try:
        post = counts(c)
        lines = c.execute("SELECT seq, action, detail_json FROM audit WHERE seq > ? ORDER BY seq", (last["seq"],)).fetchall()
    finally:
        c.close()
    info = {"from": version, "to": SCHEMA_VERSION, "lines": len(lines), "added": {}, "kept_through": last["seq"], "kept_hash": last["hash"], "before": pre}
    bad = []
    for t, n in post.items():
        d = n - pre.get(t, 0)
        if d < 0:
            bad.append(f"{t} lost {-d} row(s)")
        elif d and t == "prints" and any(r["action"] == "fingerprint" for r in lines):
            info["added"]["prints"] = d
        elif d:
            bad.append(f"{t} gained {d} row(s) the bring-up isn't known to add")
    with open(work, "rb") as f:
        base_bytes = f.read()
    bad += _migrate_lines_problems(lines, info) + _migrate_gate(data, base_bytes, info)
    if bad:
        raise _Left("not scrubbed: bringing it up changed more than a migrate of this format should (" + "; ".join(bad) + "): left exactly as it is")
    info["base_bytes"] = base_bytes
    return info


def _clean_problems(work: str) -> list:
    """Whole, its log chain proves, and the record check finds nothing to fix."""
    from .check import run_check
    from .db import verify_audit
    c = _ro(work)
    try:
        if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            return ["SQLite's integrity check fails on the copy"]
        out = []
        _, bad = verify_audit(c)
        if bad is not None:
            out.append(f"its log breaks at entry {bad}")
        try:
            _, blocking, _ = run_check(c, files=False)
            if blocking:
                out.append(f"the record check finds {blocking} thing(s) to fix in it")
        except Exception as x:
            out.append(f"the record check couldn't run on it ({type(x).__name__})")
        return out
    finally:
        c.close()


def _check_copy(work: str, kept: int, before: dict, migrated=None, gate=None, live=None, take_out_seqs=()) -> list:
    """The scrub's own look at its work file before anything is replaced: whole, its chain proves, the record check is clean, and no
    row went that its own erase line doesn't account for."""
    c = _ro(work)
    try:
        out = _clean_problems(work) + row_problems(c, kept, before, migrated)
        if gate:
            base = _open_mem(gate["base"])
            try:
                out += _gate_problems(c, base, gate["exp"])
            finally:
                base.close()
        if live is not None:
            out += blanked_problems(c, live, kept, take_out_seqs)
        return out
    finally:
        c.close()


# ------------------------------------------------------------------------------------------------------------ finishing
def _sidecar_text(name: str, sha: str) -> bytes:
    return f"{sha}  {name}\n".encode("utf-8")


def _meta_json(name: str, entry: dict, line: dict) -> bytes:
    j = {"file": name, "old_sha256": entry["old_sha256"], "new_sha256": entry["new_sha256"], "take_out_seq": (line["take_out_seqs"] or [None])[0],
         "take_out_seqs": line["take_out_seqs"], "taken_out": line["ids"], "when": line["at"], "who": line["actor"], "scrub_line": line["seq"],
         "kept_through": entry["kept_through"], "kept_hash": entry["kept_hash"], "added_lines": entry["added_total"], "before": entry["before"],
         "format_was": entry.get("format_was"), "format_now": entry.get("format_now")}
    if entry.get("migrated"):
        j["migrated"] = entry["migrated"]
    return (json.dumps(j, sort_keys=True, indent=1) + "\n").encode("utf-8")


def _finish_one(name: str, path: str, entry: dict, line: dict) -> str:
    """Replace the file by its new copy, then write its fingerprint file and its .scrubbed.json again from the log line. Safe to run
    again at any point: each step is one atomic replace and is skipped when already done."""
    folder = os.path.dirname(path)
    new = _hidden(folder, name, "new")
    cur = sha256_file(path)
    if cur == entry["old_sha256"]:
        if not os.path.isfile(new) or sha256_file(new) != entry["new_sha256"]:
            raise ArepoError(f"{name}: the log says it was scrubbed but the rewritten copy is missing, so it can't be finished. "
                             "It is still the old, whole backup. Run the scrub again.")
        side_tmp = _hidden(folder, name, "sha-new")
        had_side = os.path.isfile(path + ".sha256") or entry.get("kind") == "backup"
        if had_side:
            _write_file(side_tmp, _sidecar_text(name, entry["new_sha256"]))
        os.replace(new, path)
        _fsync_dir(folder)
        _phase("file replaced")
        if had_side:
            os.replace(side_tmp, path + ".sha256")
        _phase("fingerprint written")
    elif cur == entry["new_sha256"]:
        if (os.path.isfile(path + ".sha256") or entry.get("kind") == "backup") and \
                (not os.path.isfile(path + ".sha256") or (open(path + ".sha256", encoding="utf-8").read().split() or [""])[0] != entry["new_sha256"]):
            side_tmp = _hidden(folder, name, "sha-new")
            _write_file(side_tmp, _sidecar_text(name, entry["new_sha256"]))
            os.replace(side_tmp, path + ".sha256")
    else:
        raise ArepoError(f"{name} is neither the backup that was scrubbed nor its rewritten copy (it was changed some other way): left alone.")
    meta_tmp = _hidden(folder, name, "json-new")
    _write_file(meta_tmp, _meta_json(name, entry, line))
    os.replace(meta_tmp, path + SCRUBBED)
    _fsync_dir(folder)
    _phase("json written")
    return name


def _finish_pending(con, folder: str) -> list:
    done = []
    for e, line in _pending(con, folder):
        _finish_one(e["name"], e["path"], {k: v for k, v in e.items() if k not in ("path", "name")}, line)
        done.append(e["name"])
    return done


def _clear_stray(live: sqlite3.Connection, sel: list) -> None:
    """A NAME.scrubbed.json beside a backup that no `scrub` line in the live log has ever named is a stray (a stopped scrub, a copy, a
    mistake): it proves nothing and the file is proved as an ordinary backup, so the scrub run clears it."""
    for e in sel:
        j = e["path"] + SCRUBBED
        if os.path.isfile(j) and not _chain(live, e["name"]):
            _remove(j)


def _clear_stale(folder: str, keep_names: list) -> None:
    """Work files of a scrub that was stopped before its log line was saved: nothing refers to them, so they go."""
    if not os.path.isdir(folder):
        return
    for n in os.listdir(folder):
        if n.startswith(".") and ".scrub-" in n and not any(n.startswith(f".{k}.scrub-") for k in keep_names):
            _remove(os.path.join(folder, n))


# ------------------------------------------------------------------------------------------------------------ the row-by-row gate
# Before anything is replaced the scrub looks at the work copy against the copy it started from (the unpacked backup; for an earlier
# format the same backup right after its bring-up), table by table, row by row (a fingerprint of every row, compared as multisets).
# The new copy must equal the old one MINUS exactly what erase's own plan removes, with only these differences allowed:
#   - the rows the plan's deletes remove (selected on the copy BEFORE the erase, never from the copy afterwards);
#   - the log lines erase's own `_lines_to_blank` says to blank (taken from the function as it was when this module was loaded, and
#     each must also name or belong to an erased thing): same seq, same fingerprint, words gone, nothing else changed;
#   - the scrub's own new lines: one take-out-of-view line per thing it had to hide first, and the erase line, nothing more;
#     with the take-out-table rows that go with them;
#   - the search index's rows of the things that went (taken from the index itself, row by row).
# The search index's own storage tables (search_index_data, _idx, _content, _docsize, _config) are not compared directly: they are
# the inside of the index and change with the clean-up; its content is compared through the index. No table is treated as derived
# and skipped: every other table, including `meta`, `prints`, `erasing`, is compared as it stands.
_ORIGINAL_LINES_TO_BLANK = erase._lines_to_blank
_FTS = "search_index"


def _tables(c: sqlite3.Connection) -> list:
    return [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
                                    "AND name NOT LIKE 'search_index\\_%' ESCAPE '\\' ORDER BY name")]


def _columns(c: sqlite3.Connection, t: str) -> list:
    return [r[1] for r in c.execute(f'PRAGMA table_info("{t}")')]


def _row_hash(r) -> str:
    return hashlib.sha256(repr(tuple(r)).encode("utf-8")).hexdigest()


def _rows(c: sqlite3.Connection, t: str, cols=None, where="", args=()) -> "collections.Counter":
    cols = cols or _columns(c, t)
    q = f'SELECT {", ".join(chr(34) + k + chr(34) for k in cols)} FROM "{t}"' + (f" WHERE {where}" if where else "")
    return collections.Counter(_row_hash(r) for r in c.execute(q, args))


def _nonword(n: int, what: str) -> str:
    return f"{n} {what}"


def _expected(ref: sqlite3.Connection, plan: dict, view: list, present: list, approved: set) -> dict:
    """What erase's own plan accounts for, worked out on the copy as it stands just BEFORE the erase (taken out of view already).
    Raises _Left for a plan this check can't account for row by row, or that goes beyond what the live erase (`approved`: the ids its
    take-out line says it retired) really removed: (1) every id the plan retires is in that list; (2) every row it removes holds one of
    those ids in one of its id columns."""
    specs = plan["specs"]
    ids = set()
    for s in specs:
        ids |= s["ids"]
    for s in specs:
        extra = (set(s["retired"]) | set(s["ids"]) | set(s["search_ids"])) - approved
        if extra:
            raise _Left(f"not scrubbed: in this backup the erase's plan would retire {', '.join(sorted(extra))}, which the live erase Andy approved did not retire: left exactly as it is")
        for t, where, args in s["deletes"]:
            cols = [c for c in erase.ID_COLUMNS if c in _columns(ref, t)]
            for r in ref.execute(f'SELECT * FROM "{t}" WHERE {where}', args):
                if not any(r[c] in approved for c in cols):
                    raise _Left(f"not scrubbed: in this backup the erase's plan would remove a row of {t} that holds none of the ids the live erase retired: left exactly as it is")
    steps = erase.clearing_steps(ref, ids)          # P2: what the erase clears by a new version: its own known side change, gated apart
    for st in steps:
        loose = [n for n in st["named"] if n not in approved]
        if loose:
            raise _Left(f"not scrubbed: in this backup the erase would clear {st['id']}'s link to {', '.join(loose)}, which the live erase Andy approved "
                        "did not retire: left exactly as it is")
    removed, search_ids, own_files, gone = {}, set(), set(), set()
    for s in specs:
        if s["kind"] == "front":
            for (d,) in ref.execute("SELECT draft_id FROM drafts WHERE front_id = ?", (s["id"],)).fetchall():
                if d not in ids:
                    raise _Left(f"not scrubbed: {s['id']} is a front with a draft ({d}) on it, which erasing changes in more ways than this check can account for "
                                "row by row: left exactly as it is")
        for t, where, args in s["deletes"]:
            removed.setdefault(t, set()).update(_rows(ref, t, None, where, args))
        search_ids |= set(s["search_ids"])
        own_files |= {f["place"] for f in s["files"]}
        gone |= {r["seq"] for r in erase._rows_of(ref, s).get("front_changes", [])}
    blank = {seq: row for seq, (row, _) in _ORIGINAL_LINES_TO_BLANK(ref, ids, gone, own_files).items()}
    token = re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(re.escape(i) for i in sorted(ids, key=len, reverse=True)) + r")(?![A-Za-z0-9])")
    for seq, row in blank.items():             # a second, plainer rule: only a line of an erased thing, or one that names it, may be blanked
        d = json.loads(row["detail_json"])
        if row["object_id"] not in ids and not any(token.search(x) for x in erase._leaves(d)) and not (row["action"] == "arrive" and set(d.get("in_tray") or []) & ids):
            raise _Left(f"not scrubbed: the erase's plan would blank log line {seq}, which isn't about the erased things: left exactly as it is")
    return {"removed": removed, "search_ids": search_ids, "blank": set(blank), "view": list(view), "present": list(present), "side": steps}


def _gate_problems(final: sqlite3.Connection, base: sqlite3.Connection, exp: dict) -> list:
    out = []
    objs = lambda c: set(tuple(r) for r in c.execute("SELECT type, name, tbl_name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' "
                                                    "AND name NOT LIKE 'search_index\\_%' ESCAPE '\\'"))
    if objs(final) != objs(base):
        out.append("the tables, triggers or indexes of the new copy aren't the old copy's")
    tb, tf = _tables(base), _tables(final)
    if tb != tf:
        return out + [f"the new copy's tables aren't the old copy's ({', '.join(sorted(set(tb) ^ set(tf)))})"]
    side_out, side_drop = _side_problems(final, base, exp)
    out += side_out
    for t in tb:
        if t in ("audit", "taken_out"):
            continue
        if _columns(base, t) != _columns(final, t):
            out.append(f"{t}: its columns aren't the old copy's")
            continue
        b, f = _rows(base, t), _rows(final, t)
        b, f = b - side_drop.get(t, (collections.Counter(), collections.Counter()))[0], f - side_drop.get(t, (collections.Counter(), collections.Counter()))[1]
        if t == _FTS:
            rem_rows = set()
            for sid in exp["search_ids"]:
                rem_rows |= set(_rows(base, t, None, "object_id = ?", (sid,)))
            rem = rem_rows
        else:
            rem = exp["removed"].get(t, set())
        want = collections.Counter({h: n for h, n in b.items() if h not in rem})
        if f != want:
            extra, missing = sum((f - want).values()), sum((want - f).values())
            out.append(f"{t}: {extra} row(s) in the new copy that the old copy and the erase's plan don't account for (changed or made up), "
                       f"{missing} row(s) of the old copy gone that the plan doesn't remove")
    out += _audit_problems(final, base, exp) + _taken_out_problems(final, base, exp)
    return out


def _side_rows(base, exp) -> dict:
    """{(lane, id): [predicted row dict per new version]} for the erase's own clearing steps, worked out from the OLD copy alone: the row as it
    was, each step applied in turn (the columns emptied, the status dropped to needs re-check), version one higher, the scrub's own name and the
    erase's own words. When it was written (changed_at) is the one thing it can't know."""
    out = {}
    for st in exp.get("side", []):
        lane, key = st["lane"], (st["lane"].name, st["id"])
        if key not in out:
            cur = base.execute(f"SELECT * FROM {lane.table} WHERE {lane.id_col} = ?", (st["id"],)).fetchone()
            out[key] = [dict(zip(cur.keys(), tuple(cur)))] if cur else []
        if not out[key]:
            continue
        new = dict(out[key][-1])
        for k, v in st["changes"].items():
            new[k] = None if v is lanes_CLEAR else v
        new.update(version=new["version"] + 1, changed_by=exp["who"], why=st["why"])
        out[key].append(new)
    return out


def _side_problems(final, base, exp):
    """The gate's own rule for the erase's side change (P2): an authority whose copy was erased, a response whose request was erased and a
    discovery item whose draft was erased each get exactly the new version the erase writes, and nothing else about them or any other row moves.
    Returns (problems, {table: (old rows to leave out of the comparison, new rows to leave out)})."""
    out, drop = [], {}
    for (name, rid), seq in _side_rows(base, exp).items():
        if not seq:
            continue
        lane = next(st["lane"] for st in exp["side"] if st["id"] == rid and st["lane"].name == name)
        old_main = base.execute(f"SELECT * FROM {lane.table} WHERE {lane.id_col} = ?", (rid,)).fetchone()
        new_main = final.execute(f"SELECT * FROM {lane.table} WHERE {lane.id_col} = ?", (rid,)).fetchone()
        mb, mf = drop.setdefault(lane.table, (collections.Counter(), collections.Counter()))
        vb, vf = drop.setdefault(lane.versions, (collections.Counter(), collections.Counter()))
        mb[_row_hash(old_main)] += 1
        if new_main is None:
            out.append(f"{lane.table}: {rid} is gone from the new copy")
            continue
        mf[_row_hash(new_main)] += 1
        want = seq[-1]
        bad = [c for c in want if c != "changed_at" and want[c] != new_main[c]]
        if bad:
            out.append(f"{lane.table}: {rid} changed in more than the erase's clearing ({', '.join(bad)})")
        for i, v in enumerate(seq[1:], start=1):
            row = final.execute(f"SELECT * FROM {lane.versions} WHERE {lane.id_col} = ? AND version = ?", (rid, v["version"])).fetchone()
            if row is None:
                out.append(f"{lane.versions}: the version {v['version']} of {rid} the erase writes is not in the new copy")
                continue
            vf[_row_hash(row)] += 1
            wrong = [c for c in row.keys() if c != "changed_at" and c in v and v[c] != row[c]]
            if wrong:
                out.append(f"{lane.versions}: version {v['version']} of {rid} isn't the one the erase writes ({', '.join(wrong)})")
        extra = final.execute(f"SELECT count(*) FROM {lane.versions} WHERE {lane.id_col} = ? AND version > ?", (rid, seq[-1]["version"])).fetchone()[0]
        if extra:
            out.append(f"{lane.versions}: {extra} more version(s) of {rid} than the erase writes")
    return out, drop


def _audit_problems(final, base, exp) -> list:
    out = []
    cols = [k for k in _columns(base, "audit")]
    brows = {r["seq"]: r for r in base.execute("SELECT * FROM audit")}
    frows = {r["seq"]: r for r in final.execute("SELECT * FROM audit")}
    top = max(frows) if frows else 0
    base_max = max(brows) if brows else 0
    extra_blank, not_blank, changed, gone = [], [], [], []
    for seq, r in brows.items():
        f = frows.get(seq)
        if f is None:
            gone.append(seq)
            continue
        if any(f[c] != r[c] for c in cols if c != "detail_json"):
            changed.append(seq)
        blanked_now = f["detail_json"] != r["detail_json"]
        if seq in exp["blank"]:
            if f["detail_json"] != canonical({"taken out": top}):
                not_blank.append(seq)
        elif blanked_now:
            extra_blank.append(seq)
    if gone:
        out.append(_nonword(len(gone), "log line(s) of the old copy are gone"))
    if changed:
        out.append(_nonword(len(changed), "log line(s) changed in more than their words"))
    if extra_blank:
        out.append(_nonword(len(extra_blank), "log line(s) were blanked or changed that the erase's own plan doesn't account for"))
    if not_blank:
        out.append(_nonword(len(not_blank), "log line(s) the plan blanks were not blanked as it says"))
    new = sorted(s for s in frows if s > base_max)
    side = exp.get("side", [])
    if len(new) != len(exp["view"]) + len(side) + 1:
        out.append(f"the new copy has {len(new)} new log line(s), but the scrub's own are {len(exp['view']) + len(side) + 1}")
        return out
    for seq, i in zip(new, exp["view"]):
        r = frows[seq]
        d = json.loads(r["detail_json"])
        if r["action"] != "take-out" or r["object_id"] != i or d.get("change") != "out of view":
            out.append(f"new log line {seq} isn't the take-out-of-view line for {i}")
    from . import lanes as _lanes
    for seq, st in zip(new[len(exp["view"]):-1], side):          # then one `<lane>-edit` line for each clearing step, in order
        r = frows[seq]
        v = final.execute(f"SELECT * FROM {st['lane'].versions} WHERE {st['lane'].id_col} = ? AND version = ?",
                          (st["id"], json.loads(r["detail_json"]).get("version"))).fetchone()
        want = ({"version": v["version"], "why": st["why"], "sha256": _lanes.version_sha(st["lane"], v), "stamp": _lanes.row_stamp(v)} if v else None)
        if r["action"] != f"{st['lane'].name}-edit" or r["object_id"] != st["id"] or want is None or json.loads(r["detail_json"]) != want:
            out.append(f"new log line {seq} isn't the erase's own clearing line for {st['id']}")
    last = frows[new[-1]]
    d = json.loads(last["detail_json"])
    if last["action"] != "take-out" or d.get("change") != "erased" or {it.get("id") for it in d.get("items") or []} != set(exp["present"]):
        out.append("the scrub's last new log line isn't the erase line for exactly the things named")
    elif {int(k) for k in (d.get("blanked") or {})} != exp["blank"]:
        out.append("the erase line says other log lines were blanked than the plan accounts for")
    return out


def _taken_out_problems(final, base, exp) -> list:
    cols = _columns(base, "taken_out")
    if cols != _columns(final, "taken_out"):
        return ["taken_out: its columns aren't the old copy's"]
    b, f = _rows(base, "taken_out"), _rows(final, "taken_out")
    out = []
    if b - f:
        out.append("taken_out: a row of the old copy is gone or changed")
    extra = f - b
    new = [(r["item_id"], r["change"]) for r in final.execute("SELECT item_id, change, " + ", ".join(k for k in cols if k not in ("item_id", "change")) + " FROM taken_out")
           if _row_hash(tuple(r[k] for k in cols)) in extra]
    want = sorted([(i, "out of view") for i in exp["view"]] + [(i, "erased") for i in exp["present"]])
    if sorted(new) != want:
        out.append("taken_out: the new rows aren't exactly the scrub's own (one per thing taken out of view, one per thing erased)")
    return out


def _migrate_gate(orig_bytes: bytes, base_bytes: bytes, info: dict) -> list:
    """After a bring-up: the migrated copy equals the backup as it was, table by table, row by row (looking only at the columns the old
    table had), except for what a migrate of this format adds and nothing else: its own `migrate` line (and the `fingerprint` line, with
    the fingerprints themselves, when the backup had none), the new schema number, and tables the new format made, which must be empty."""
    o, b = _open_mem(orig_bytes), _open_mem(base_bytes)
    out = []
    try:
        to, tb = _tables(o), _tables(b)
        for t in to:
            if t not in tb:
                out.append(f"{t} is gone after the bring-up")
        for t in tb:
            if t not in to and t != "audit" and b.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0]:
                out.append(f"{t}, a table the new format made, isn't empty after the bring-up")
        for t in to:
            if t not in tb:
                continue
            cols = _columns(o, t)
            if not set(cols) <= set(_columns(b, t)):
                out.append(f"{t} lost a column in the bring-up")
                continue
            ro, rb = _rows(o, t, cols), _rows(b, t, cols)
            if t == "meta":
                mo = {r[0]: r[1] for r in o.execute("SELECT key, value FROM meta")}
                mb = {r[0]: r[1] for r in b.execute("SELECT key, value FROM meta")}
                mo["schema_version"] = SCHEMA_VERSION
                if mo != mb:
                    out.append("meta: the bring-up changed more than the schema number")
            elif t == "prints":
                add = info["added"].get("prints", 0)
                if ro - rb or sum((rb - ro).values()) != add:
                    out.append(f"prints: the bring-up changed fingerprints that were there, or added other than the {add} it vouched for")
                elif add:
                    seqs = [r[0] for r in b.execute("SELECT DISTINCT seq FROM prints WHERE seq > ?", (info["kept_through"],))]
                    if len(seqs) != 1 or b.execute("SELECT count(*) FROM prints WHERE seq = ?", (seqs[0],)).fetchone()[0] != add:
                        out.append("prints: the fingerprints it added aren't the ones of its own `fingerprint` line")
            elif t == "audit":
                seqs = {r[0] for r in o.execute("SELECT seq FROM audit")}
                old_in_new = _rows(b, t, cols, f"seq IN ({','.join(str(s) for s in sorted(seqs))})" if seqs else "0")
                if ro != old_in_new:
                    out.append("audit: the bring-up changed log lines that were there")
            elif ro != rb:
                out.append(f"{t}: the bring-up changed it ({sum((rb - ro).values())} row(s) new or changed, {sum((ro - rb).values())} gone)")
    finally:
        o.close()
        b.close()
    return out
