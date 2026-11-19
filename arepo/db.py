"""Opening a case database, the audit chain, and small shared helpers."""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import sqlite3
from importlib import resources

SCHEMA_VERSION = "12"
PROOF_WAIT = 5      # seconds a proof waits for the live record when another program is using it
MIGRATES_FROM = ("2", "3", "4", "5", "6", "7", "8", "9", "10", "11")   # versions 'arepo migrate' brings up to date in place
GENESIS = "0" * 64
BUSY_SECONDS = 15   # a second program writing at the same time is waited for, up to this long, rather than refused


class ArepoError(Exception):
    """An error with a plain-English message meant for a person."""


def now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def connect(path: str, create: bool = False, check_version: bool = True) -> sqlite3.Connection:
    """Open a case database. With create=True a new one is made if it doesn't exist."""
    if not create and not os.path.exists(path):
        raise ArepoError(f"There's no case database at {path}. Check the path, or create one first with 'arepo init'.")
    con = sqlite3.connect(path, timeout=BUSY_SECONDS)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute(f"PRAGMA busy_timeout = {BUSY_SECONDS * 1000}")
    if create:
        schema = resources.files("arepo").joinpath("schema.sql").read_text(encoding="utf-8")
        con.executescript(schema)
        set_meta(con, "schema_version", SCHEMA_VERSION)
        con.commit()
    elif check_version:
        version = get_meta(con, "schema_version")
        if version is None:
            raise ArepoError(f"{path} isn't an Arepo case database (it has no schema version).")
        if version in MIGRATES_FROM:
            raise ArepoError(f"{path} was made by an earlier Arepo (schema {version}). Run 'arepo migrate --db \"{path}\"' once to bring it up to date; nothing in it is lost.")
        if version != SCHEMA_VERSION:
            which = "an older" if version.isdigit() and int(version) < int(SCHEMA_VERSION) else "a different"
            raise ArepoError(f"{path} was made by {which} Arepo (schema {version}; this one reads schema {SCHEMA_VERSION}). "
                             "While the old files are the master, rebuild it with 'arepo import-legacy' into a new file.")
    return con


def begin_write(con: sqlite3.Connection) -> None:
    """Take the write lock before reading anything a write depends on (the last log entry, the next free id).
    A second program writing at the same time then waits its turn instead of failing or forking the log."""
    if not con.in_transaction:
        con.execute("BEGIN IMMEDIATE")


def held_file_sha(held_at: str):
    """The fingerprint of a file the record says it holds, as it is on disk now; None if it isn't there.
    'zipfile → member' means a file inside a zip."""
    import zipfile
    if not held_at:
        return None
    if " → " in held_at:
        zpath, member = held_at.split(" → ", 1)
        try:
            with zipfile.ZipFile(zpath) as zf, zf.open(member) as f:
                h = hashlib.sha256()
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
                return h.hexdigest()
        except (OSError, KeyError, zipfile.BadZipFile):
            return None
    return sha256_file(held_at) if os.path.isfile(held_at) else None


def _fingerprint_held(con: sqlite3.Connection) -> dict:
    """Schema 2 to 3: record a fingerprint for every file the record knows the location of, and how it was matched."""
    cols = {r[1] for r in con.execute("PRAGMA table_info(documents)")}
    for col in ("held_sha256", "held_how"):
        if col not in cols:
            con.execute(f"ALTER TABLE documents ADD COLUMN {col} TEXT")
    counts = {"by fingerprint": 0, "by name only (to confirm)": 0, "copied in": 0, "file not found": 0}
    for r in con.execute("SELECT doc_id, sha256, held_at, status FROM documents WHERE held_at IS NOT NULL").fetchall():
        sha = held_file_sha(r["held_at"])
        if sha is None:
            counts["file not found"] += 1
            continue
        if r["status"] == "received":
            how = "copied in"
        elif sha == (r["sha256"] or "").lower():
            how = "fingerprint"
        else:
            how = "name, not yet confirmed"
        counts[{"fingerprint": "by fingerprint", "name, not yet confirmed": "by name only (to confirm)"}.get(how, how)] += 1
        con.execute("UPDATE documents SET held_sha256 = ?, held_how = ? WHERE doc_id = ?", (sha, how, r["doc_id"]))
    return counts


def _allow_statement_sources(con: sqlite3.Connection) -> None:
    """Schema 3 to 4: let a fact cite a settled statement. SQLite can't change a CHECK in place, so the table is copied."""
    sql = con.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'fact_sources'").fetchone()[0]
    if "'statement'" in sql:
        return
    con.execute("""CREATE TABLE fact_sources_v4 (
  source_id  TEXT PRIMARY KEY,
  fact_id    TEXT NOT NULL REFERENCES facts(fact_id),
  ref_text   TEXT NOT NULL,
  ref_kind   TEXT NOT NULL CHECK (ref_kind IN ('bank_section','bank_pinpoint','correspondence','contradiction','page','statement','external')),
  target_id  TEXT,
  resolved   INTEGER NOT NULL DEFAULT 0,
  note       TEXT
)""")
    before = con.execute("SELECT count(*) FROM fact_sources").fetchone()[0]
    con.execute("INSERT INTO fact_sources_v4(source_id, fact_id, ref_text, ref_kind, target_id, resolved, note) "
                "SELECT source_id, fact_id, ref_text, ref_kind, target_id, resolved, note FROM fact_sources")
    if con.execute("SELECT count(*) FROM fact_sources_v4").fetchone()[0] != before:
        raise ArepoError("Copying the fact sources didn't carry every row across. Nothing was changed.")
    con.execute("DROP TABLE fact_sources")
    con.execute("ALTER TABLE fact_sources_v4 RENAME TO fact_sources")
    con.execute("CREATE INDEX IF NOT EXISTS fact_sources_fact ON fact_sources(fact_id)")
    for stmt in schema_statements("CREATE TRIGGER IF NOT EXISTS fact_sources_"):   # they went with the old table
        con.execute(stmt)


def schema_statements(prefix: str = "") -> list:
    """The statements in schema.sql, one per entry, optionally only those starting with prefix
    (e.g. 'CREATE TRIGGER IF NOT EXISTS notes_')."""
    out, buf = [], ""
    for line in resources.files("arepo").joinpath("schema.sql").read_text(encoding="utf-8").split("\n"):
        if not buf and (not line.strip() or line.lstrip().startswith("--")):
            continue
        buf += line + "\n"
        if sqlite3.complete_statement(buf):
            out.append(buf.strip())
            buf = ""
    return [s for s in out if s.startswith(prefix)]


def _add_column(con, table: str, column: str, decl: str = "TEXT") -> bool:
    if column in {r[1] for r in con.execute(f"PRAGMA table_info({table})")}:
        return False
    con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
    return True


# Columns added to existing tables in later versions. They're added before schema.sql runs, because its triggers name them:
# a look at a page gained who read its mark and whether it bears weight in schema 5 (intake); clocks, letters and
# contradictions gained who ticked each in, when and from which proposal in schema 6, and clocks the day they fall due.
EARLY_COLUMNS = (("page_reviews", "intake_doc", "TEXT REFERENCES documents(doc_id)"), ("page_reviews", "mark_reader_primary", "TEXT"),
                 ("page_reviews", "mark_reader_independent", "TEXT"), ("page_reviews", "mark_load_bearing", "TEXT"),
                 ("clocks", "due_date", "TEXT"), ("clocks", "due_time", "TEXT"), ("clocks", "added_at", "TEXT"), ("clocks", "added_by", "TEXT"),
                 ("clocks", "from_proposal", "TEXT"), ("correspondence", "added_at", "TEXT"), ("correspondence", "added_by", "TEXT"),
                 ("correspondence", "from_proposal", "TEXT"), ("contradictions", "added_at", "TEXT"),
                 ("contradictions", "added_by", "TEXT"), ("contradictions", "from_proposal", "TEXT"),
                 ("clocks", "status", "TEXT"), ("clocks", "version", "INTEGER NOT NULL DEFAULT 1"),
                 ("correspondence", "version", "INTEGER NOT NULL DEFAULT 1"), ("contradictions", "version", "INTEGER NOT NULL DEFAULT 1"),
                 ("clocks", "kind", "TEXT"), ("clocks", "starts_on", "TEXT"), ("clocks", "ends_on", "TEXT"),
                 ("clocks", "condition_text", "TEXT"), ("clocks", "owner", "TEXT"), ("contradictions", "side", "TEXT"),
                 ("bank", "added_at", "TEXT"))   # schema 9's bank trigger names it, so it must be there before the trigger is made
# Schema 6's triggers kept a ticked-in row as written; schema 7 lets any row change by a ticked change, every version kept.
OLD_TRIGGERS = ("clocks_ticked_kept", "clocks_ticked_no_delete", "correspondence_ticked_kept", "correspondence_ticked_no_delete",
                "contradictions_ticked_kept", "contradictions_ticked_no_delete",
                "clocks_changed_by_tick")   # schema 8 widens it to the new columns; it's made again from schema.sql


def _lanes_and_next_moves(con: sqlite3.Connection) -> None:
    """Schema 4 to 5: the lanes' tables come from schema.sql; this adds a next move to working notes and lets a note be
    marked 'merged', and records when banked text was added. SQLite can't change a CHECK in place, so the notes table is
    copied row for row (with foreign keys paused, as SQLite's own guide says) and the count compared."""
    _add_column(con, "bank", "added_at")
    _add_column(con, "note_versions", "next_move")
    _add_column(con, "note_versions", "merged_into")
    sql = con.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'notes'").fetchone()[0]
    if "'merged'" in sql:
        return
    create = schema_statements("CREATE TABLE IF NOT EXISTS notes ")[0].replace("CREATE TABLE IF NOT EXISTS notes ", "CREATE TABLE notes_v5 ", 1)
    con.execute(create)
    before = con.execute("SELECT count(*) FROM notes").fetchone()[0]
    cols = "note_id, kind, title, body, status, came_from, jogged_by, version, changed_at, changed_by, why, legacy_ref"
    con.execute(f"INSERT INTO notes_v5({cols}) SELECT {cols} FROM notes")
    if con.execute("SELECT count(*) FROM notes_v5").fetchone()[0] != before:
        raise ArepoError("Copying the working notes didn't carry every row across. Nothing was changed.")
    con.execute("DROP TABLE notes")          # its triggers go with it; they are made again below, with the new columns
    con.execute("ALTER TABLE notes_v5 RENAME TO notes")
    for stmt in schema_statements("CREATE TRIGGER IF NOT EXISTS notes_"):
        con.execute(stmt)


def erase_triggers() -> list:
    """The triggers schema 11 made again so that only the erase path can delete (every 'never delete' trigger gained a way for\n    arepo.erase to pass, and the log's 'never changed' trigger a narrow exception). They are dropped before schema.sql runs, so\n    a record brought up from any older version has the new ones, not the old ones that 'IF NOT EXISTS' would have left."""
    return [st.split()[5] for st in schema_statements("CREATE TRIGGER") if "erasing" in st or st.split()[5] == "audit_no_update"]


def _broken_links(con: sqlite3.Connection) -> str:
    rows = con.execute("PRAGMA foreign_key_check").fetchall()
    shown = "; ".join(f"a row of {r[0]} points at a missing row of {r[2]}" for r in rows[:5])
    return f"{len(rows)} broken link{'' if len(rows) == 1 else 's'} between tables ({shown}{'; and more' if len(rows) > 5 else ''})" if rows else ""


def migrate_open(con: sqlite3.Connection, path: str, who: str = "arepo"):
    """The whole of `migrate`, on a connection already open (opened with check_version=False): all or nothing, the same code whether
    the file is on disk or a private in-memory copy of it. Returns the text 'already at ...', or (counts, printed). Leaves con open."""
    counts = {}
    printed = 0
    try:
        v = get_meta(con, "schema_version")
        if v == SCHEMA_VERSION:
            return f"{path} is already at version {SCHEMA_VERSION}. Nothing to do."
        if v not in MIGRATES_FROM:
            raise ArepoError(f"{path} is at schema {v}, which can't be brought up to date in place. Rebuild it with 'arepo import-legacy'.")
        before = _broken_links(con)
        if before:
            raise ArepoError(f"{path} already has {before}, from before this update. Nothing was changed. "
                             "Restore it from a backup, or rebuild it from the old files.")
        con.execute("PRAGMA foreign_keys = OFF")   # only possible outside a transaction; the check below proves nothing broke
        # Adds any table, trigger or index that's missing, inside the same transaction as everything below, so a refusal
        # leaves nothing behind. Everything already there is left exactly as it is.
        have = {t: {r[1] for r in con.execute(f"PRAGMA table_info({t})")} for t in {t for t, _, _ in EARLY_COLUMNS}}
        columns = "".join(f"ALTER TABLE {t} ADD COLUMN {c} {decl};\n" for t, c, decl in EARLY_COLUMNS if c not in have[t])
        drops = "".join(f"DROP TRIGGER IF EXISTS {t};\n" for t in list(OLD_TRIGGERS) + erase_triggers())
        con.executescript("BEGIN IMMEDIATE;\n" + columns + drops + resources.files("arepo").joinpath("schema.sql").read_text(encoding="utf-8"))
        if v == "2":
            counts = _fingerprint_held(con)
        _allow_statement_sources(con)
        _lanes_and_next_moves(con)
        from .clocks import fill_due_dates
        counts.update(fill_due_dates(con))
        after = _broken_links(con)
        if after:
            raise ArepoError(f"Bringing {path} up to date would leave {after}. Nothing was changed.")
        from . import prints
        printed = 0
        if not con.execute("SELECT 1 FROM prints LIMIT 1").fetchone():
            objs = prints.everything(con)
            if objs:
                prints.vouch(con, objs, who, "fingerprint", None, {"why": "the record's own words, fingerprinted as they stand when "
                                                                          "this Arepo first keeps fingerprints; the check compares from here on"})
                printed = len(objs)
        set_meta(con, "schema_version", SCHEMA_VERSION)
        audit(con, who, "migrate", None, {"from": v, "to": SCHEMA_VERSION, **counts})
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.execute("PRAGMA foreign_keys = ON")
    return counts, printed


def migrate(path: str, who: str = "arepo") -> str:
    """Bring a database made by an earlier Arepo up to date in place; nothing in it is lost. All or nothing: if anything
    goes wrong, the database is exactly as it was.
    2 to 3 records a fingerprint for every file the record knows the location of.
    3 to 4 adds the workbench (working notes) and settled statements.
    4 to 5 adds the lanes (fronts, evidence wanted, drafts and filings), next moves and merged notes, and intake.
    5 to 6 lets new clocks, letters and contradictions be proposed and ticked in, and works out each clock's due day.
    6 to 7 lets one already in the record change by a ticked change, every version kept, and gives a clock a status.
    7 to 8 gives a clock a kind (a date, a window or a condition) and whose move it is, sorts a contradiction by side, and adds
    the rulings, the decisions owed, how things depend on each other, and when each outside channel was last read.
    8 to 9 adds the labels: the old record's own words for each moved-in item (arepo labels-from-legacy fills them in).
    9 to 10 lets a thing come off a front, only on Andy's yes, as its own change, and lets Andy take things out of view and bring
    them back, each as its own change (nothing has come off a front or out of view yet).
    10 to 11 adds what erasing for good needs (R101, the second strength): the empty table `erasing`, and a way past every 'never
    delete' trigger (and a narrow one past the log's 'never changed' trigger) that only arepo.erase can use, because it is filled and
    emptied inside the one transaction that erases. Those triggers are made again; nothing else is touched, so with nothing erased
    every existing row is byte for byte what it was (the only new row is this migration's own log line).
    11 to 12 adds four tables, docket, discovery, authorities (with authority_uses) and costs, each kept like evidence wanted: every
    version kept, none deleted but by an erase for good. Nothing existing is touched, so with nothing in them every existing row is byte
    for byte what it was (the only new row is this migration's own log line)."""
    con = connect(path, check_version=False)
    try:
        done = migrate_open(con, path, who)
    finally:
        con.close()
    if isinstance(done, str):
        return done
    counts, printed = done
    msg = f"Brought {path} up to version {SCHEMA_VERSION}."
    if printed:
        msg += (f" Fingerprinted what the record says in its own words ({printed} facts, banked texts, documents and old sections), "
                "as they stand now; the record check compares against these from here on.")
    files = {k: n for k, n in counts.items() if not k.startswith("clocks")}
    if files:
        msg += " Files fingerprinted where they sit now: " + "; ".join(f"{n} {k}" for k, n in files.items()) + "."
    dated = {k: n for k, n in counts.items() if k.startswith("clocks")}
    if dated:
        msg += " Due days: " + "; ".join(f"{n} {k}" for k, n in dated.items()) + " (their words are kept as written)."
    return msg + (" The workbench, the fronts, evidence wanted, drafts and filings, proposals for new clocks, letters and "
                  "contradictions, ticked changes to those already in the record, rulings, decisions owed, dependencies and channel "
                  "reads, are ready.")


def backup(src: str, dst: str) -> str:
    """A whole, consistent copy of a case database, safe to take while Arepo or the plug is using it."""
    if os.path.exists(dst):
        raise ArepoError(f"{dst} already exists. Pick a new name so nothing is overwritten.")
    source = connect(src, check_version=False)
    target = sqlite3.connect(dst)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    return f"Backed up {src} to {dst} ({os.path.getsize(dst) / 1e6:.1f} MB)."


BUSY_PROOF = "not proved this time: the record is busy (another program is using it); try again in a moment"


def _busy(out: dict) -> bool:
    """The live record was busy while a backup was being proved: say so plainly (it is not proved, and not found wrong). Returns True."""
    out["busy"] = True
    if BUSY_PROOF not in out["problems"]:
        out["problems"].append(BUSY_PROOF)
    return True


def verify_backup(live: str, backup_path: str) -> dict:
    """_verify_backup, with `busy` true only when the busy line is the proof's ONLY problem: a busy moment never hides a real one
    (a wrong fingerprint, a broken log, a record check that finds things), and a proof with any other problem is not 'busy'."""
    out = _verify_backup(live, backup_path)
    if out.get("busy") and out["problems"] != [BUSY_PROOF]:
        out["busy"] = False
    return out


def _verify_backup(live: str, backup_path: str) -> dict:
    """Prove a backup, without changing anything: its bytes match the fingerprint written beside it when it was made
    (NAME.sha256, if there is one); it opens whole (SQLite's own integrity check); the record check finds nothing to fix
    in it (for a backup made by this schema); and its log is the live record's own beginning: its last entry is in the
    live log, with the same fingerprint, so nothing in it was rebuilt or came from another record. A .gz backup is read
    in memory; nothing is unpacked to disk."""
    import gzip
    from .check import run_check
    out = {"backup": backup_path, "problems": [], "notes": []}
    if not os.path.isfile(backup_path):
        out["problems"].append("the file isn't there")
        return out
    out["sha256"] = sha256_file(backup_path)
    side = backup_path + ".sha256"
    if os.path.isfile(side):
        with open(side, encoding="utf-8") as f:
            said = (f.read().split() or [""])[0].lower()
        if said != out["sha256"]:
            out["problems"].append(f"its bytes don't match the fingerprint written beside it ({said[:16]}…, now {out['sha256'][:16]}…)")
    else:
        out["notes"].append("no fingerprint file beside it (made before they were written)")
    try:
        if backup_path.endswith(".gz"):
            with gzip.open(backup_path, "rb") as g:
                data = g.read()
        else:
            with open(backup_path, "rb") as f:
                data = f.read()
        con = sqlite3.connect(":memory:")
        con.deserialize(data)
    except (OSError, EOFError, sqlite3.DatabaseError, ValueError) as e:
        out["problems"].append(f"it can't be opened: {e}")
        return out
    con.row_factory = sqlite3.Row
    try:
        ok = con.execute("PRAGMA integrity_check").fetchone()[0]
        if ok != "ok":
            out["problems"].append(f"SQLite's integrity check failed: {ok}")
            return out
        version = get_meta(con, "schema_version")
        out["schema"] = version
        entries, bad = verify_audit(con)
        if bad is not None:
            out["problems"].append(f"its log breaks at entry {bad}")
        last = con.execute("SELECT seq, hash, at FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
        out["log_entries"], out["last_entry"] = entries, (dict(last) if last else None)
        if version == SCHEMA_VERSION:
            try:
                _, blocking, _ = run_check(con, files=False)
            except Exception as e:     # a copy that isn't a whole case record can trip the check itself
                out["problems"].append(f"the record check couldn't run on it ({type(e).__name__}: {e})")
            else:
                if blocking:
                    out["problems"].append(f"the record check finds {blocking} thing(s) to fix in it")
        else:
            out["notes"].append(f"made by schema {version}: checked whole and by its log; the record check is for schema {SCHEMA_VERSION}")
        scrubbed = False
        try:
            if os.path.isfile(live):     # a scrubbed backup: its own chain and check above, and the live log's `scrub` line on top (arepo.scrub)
                from . import scrub
                probs, notes, scrubbed = scrub.proof(con, live, backup_path, out["sha256"])
                out["problems"] += probs
                out["notes"] += notes
        except sqlite3.OperationalError as e:
            if not is_busy(e):
                raise
            scrubbed = _busy(out)
    finally:
        con.close()
    if scrubbed:
        pass
    elif last is not None and os.path.isfile(live):
        try:
            lv = sqlite3.connect(f"file:{live}?mode=ro", uri=True, timeout=PROOF_WAIT)
            try:
                row = lv.execute("SELECT hash FROM audit WHERE seq = ?", (last["seq"],)).fetchone()
            finally:
                lv.close()
        except sqlite3.OperationalError as e:
            if not is_busy(e):
                raise
            _busy(out)
            return out
        out["in_live_log"] = bool(row and row[0] == last["hash"])
        if not out["in_live_log"]:
            out["problems"].append(f"its last log entry ({last['seq']}) isn't in the live record's log with the same fingerprint: "
                                   "it isn't a copy of this record as it was")
    elif last is not None:
        out["notes"].append("the live record isn't there to compare its log with")
    else:
        out["notes"].append("its log is empty, so there is nothing to compare with the live record's")
    return out


def next_id(con: sqlite3.Connection, table: str, column: str, prefix: str, width: int = 0) -> str:
    """The next free id like OI7 or DOC0379: one more than the highest number already used with that prefix, counting the
    numbers of things erased for good too: an erased number is never given to anything else (R101)."""
    best = 0
    for (v,) in con.execute(f"SELECT {column} FROM {table} WHERE {column} LIKE ?", (prefix + "%",)):
        tail = v[len(prefix):]
        if tail.isdigit():
            best = max(best, int(tail))
    best = max(best, highest_retired(con, prefix))
    return f"{prefix}{best + 1:0{width}d}" if width else f"{prefix}{best + 1}"


def retired_ids(con: sqlite3.Connection) -> set:
    """Every number that belonged to something erased for good: the things themselves and what went with them (a document's
    pages, stamps, banked entries and pictures). Never given out again."""
    out = set()
    try:
        rows = con.execute("SELECT item_id, detail_json FROM taken_out WHERE change = 'erased'").fetchall()
    except sqlite3.OperationalError:
        return out
    for r in rows:
        out.add(r[0])
        try:
            out |= set(json.loads(r[1] or "{}").get("retired") or [])
        except ValueError:
            pass
    return out


def highest_retired(con: sqlite3.Connection, prefix: str) -> int:
    best = 0
    for v in retired_ids(con):
        tail = v[len(prefix):] if v.startswith(prefix) else ""
        if tail.isdigit():
            best = max(best, int(tail))
    return best


def is_busy(e: BaseException) -> bool:
    """Another program holds the record for longer than Arepo waits (SQLite 'database is locked' or 'busy')."""
    code = getattr(e, "sqlite_errorcode", None)
    if code is not None and (code & 0xFF) in (5, 6):
        return True
    return isinstance(e, sqlite3.OperationalError) and ("locked" in str(e) or "busy" in str(e))


def get_meta(con: sqlite3.Connection, key: str):
    try:
        row = con.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    except sqlite3.OperationalError as e:
        if is_busy(e):          # R124: another program holds the record, which is not the same as the record being foreign
            raise ArepoError("The record is busy: another program is using it. Try again in a moment. Nothing was changed.") from None
        return None
    return row["value"] if row else None


def set_meta(con: sqlite3.Connection, key: str, value: str) -> None:
    con.execute("INSERT INTO meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def stamp_sha(*parts) -> str:
    """The fingerprint of who changed something, when and why (and, for a settled statement or a recorded file, the rest of
    what was written down about it). It goes in the log beside the fingerprint of the words, so the checker can prove that
    neither was altered afterwards."""
    return hashlib.sha256(canonical(["who, when, why"] + list(parts)).encode("utf-8")).hexdigest()


def _row_hash(prev_hash: str, at: str, actor: str, action: str, object_id, detail_json: str) -> str:
    payload = canonical({"prev": prev_hash, "at": at, "actor": actor, "action": action, "object": object_id, "detail": detail_json})
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def audit(con: sqlite3.Connection, actor: str, action: str, object_id=None, detail=None) -> str:
    """Add one row to the audit log and return its hash."""
    last = con.execute("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
    prev = last["hash"] if last else GENESIS
    at = now()
    detail_json = canonical(detail or {})
    h = _row_hash(prev, at, actor, action, object_id, detail_json)
    con.execute(
        "INSERT INTO audit(at, actor, action, object_id, detail_json, prev_hash, hash) VALUES (?,?,?,?,?,?,?)",
        (at, actor, action, object_id, detail_json, prev, h),
    )
    return h


def placeholder_of(detail_json):
    """The take-out line a blanked log line points at, or None if this line still holds its words. A blanked line's words are
    exactly {"taken out": <the seq of the take-out line that records it>} (R101, erase for good)."""
    if not detail_json.startswith('{"taken out":'):
        return None
    try:
        d = json.loads(detail_json)
    except ValueError:
        return None
    s = d.get("taken out") if isinstance(d, dict) and set(d) == {"taken out"} else None
    return s if isinstance(s, int) and not isinstance(s, bool) and canonical(d) == detail_json else None


def verify_audit(con: sqlite3.Connection):
    """Walk the audit chain. Returns (total_rows, first_bad_seq or None).

    A line whose words were blanked on Andy's word (erase for good) can't be worked out again, so it is proved by its place in
    the chain instead: (a) its prev_hash is the previous line's hash; (b) the next line, worked out in full, covers its hash;
    (c) a later take-out line, worked out in full, recorded its hash, time, who, kind of change and number; (d) its words are
    exactly the placeholder naming that take-out line. And the other way round: every line a take-out line says it blanked is
    blanked. A blanked line with no take-out line behind it, or a take-out line naming a line that isn't blanked, is bad."""
    total = con.execute("SELECT count(*) FROM audit").fetchone()[0]
    prev = GENESIS
    rows = con.execute("SELECT * FROM audit ORDER BY seq").fetchall()
    blanked, bad = {}, []
    for row in rows:
        pointer = placeholder_of(row["detail_json"])
        if pointer is None:
            expected = _row_hash(prev, row["at"], row["actor"], row["action"], row["object_id"], row["detail_json"])
            if row["prev_hash"] != prev or row["hash"] != expected:
                return total, row["seq"]
        else:
            if row["prev_hash"] != prev:
                return total, row["seq"]
            blanked[row["seq"]] = (pointer, row)
        prev = row["hash"]
    lines = {r["seq"]: r for r in rows}
    for seq, (pointer, row) in blanked.items():
        t = lines.get(pointer)
        named = None
        if t is not None and pointer > seq and t["action"] == "take-out" and pointer not in blanked:
            try:
                named = (json.loads(t["detail_json"]).get("blanked") or {}).get(str(seq))
            except ValueError:
                named = None
        mine = {"hash": row["hash"], "at": row["at"], "actor": row["actor"], "action": row["action"], "object": row["object_id"]}
        if not isinstance(named, dict) or any(named.get(k) != v for k, v in mine.items()) or not named.get("detail_sha256"):
            bad.append(seq)
    for t in rows:
        if t["action"] == "take-out" and t["seq"] not in blanked and '"blanked"' in t["detail_json"]:
            try:
                names = (json.loads(t["detail_json"]).get("blanked") or {})
            except ValueError:
                names = {}
            for s in names:
                if not s.isdigit() or int(s) not in blanked or blanked[int(s)][0] != t["seq"]:
                    bad.append(t["seq"])
                    break
    return total, (min(bad) if bad else None)


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
