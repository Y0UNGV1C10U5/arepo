#!/usr/bin/env python3
"""Inbox intake, for a scheduled job that runs with no AI (Andy's yes of 23 November 2026, card 1io8qw2 item 3): each hour it
takes in whatever is new in the case folder's Inbox, by running Arepo's own commands, and prints a short notice only when
something was taken in or something needs Andy. Silent otherwise.

Each run:
  1. Finds the record and the arepo command as the other jobs do (config.yaml: mcp_servers -> arepo). Takes its own lock
     (cache/inbox_intake/lock) so two runs never overlap: a second one ends quietly. A record another program holds busy ends
     the run quietly too, to try again next hour.
  2. Asks `arrive-inbox --dry-run` and `intake-by-machine --dry-run` (both read only, both write no report) whether anything
     is to be done. If not, it ends there having changed nothing. (Run for real with nothing to do, both commands still write
     an empty report file each, so this look is what keeps the hourly run silent and clean.)
  3. When there is work: makes and proves a backup first, exactly as nightly_check does (same place, same state file, nothing
     is ever deleted). If the backup fails it stops, takes nothing in, and exits non-zero.
  4. Puts right a filing that was cut short (`file-away --finish-interrupted`), runs `arrive-inbox` for real (no --folders; no
     --pictures unless the job is given it), then `intake-by-machine` for real. Each has its own time limit.
  5. Prints one notice: what was taken in, what NEEDS ANDY (said once; again only if the file changes), and what was left on
     purpose (counted, not listed). What it has said is remembered in cache/inbox_intake/said.json, saved after printing.

The job reads the commands' own machine-readable answer (--json); it never reads their prose. It never opens, moves, renames
or deletes anything in the case folder: only Arepo's commands change the case.

Run it with the Python that has Arepo installed. Options (so a later choice needs no code change):
  inbox_intake.py [--db PATH] [--profile DIR] [--dry-run] [--pictures] [--retry] [--arepo-command "WORDS"]
    --pictures  also take pictures that came inside emails (off by default: Andy's rule of 18 November)
    --retry     try again the files and documents that failed before (off by default; each hour they would be tried again)
    --dry-run   print what a run would do and change nothing (no lock, no memory, no backup)
Never offered: --folders (files inside folders in the Inbox are left alone and counted).
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import shlex
import signal
import sqlite3
import subprocess
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from clock_alarms import PROFILE, _yaml, case_db  # noqa: E402  (the same lookups of the record)

ZONE = ZoneInfo("Australia/Brisbane")
NAMES = 20                      # at most this many "needs you" lines in one notice; the rest are counted and named next time
DRY_TIMEOUT = 600               # seconds each look may take
ARRIVE_TIMEOUT = 1500           # seconds the real arrival step may take
MACHINE_TIMEOUT = 1800          # seconds the real intake step may take
SHORT_TIMEOUT = 300             # seconds for putting right a cut-short filing
GRACE = 120                     # seconds a step asked to stop is given to finish its file before it is killed
WHO = "inbox intake job (no AI)"            # arrive-inbox goes under this name. intake-by-machine keeps ITS OWN default name, see run_real()
MAIL = (".eml",)

REFUSED = {                     # why Arepo refuses a kind of file, in Andy's words
    "office_file": "an office file, which Arepo can't read; save it as a PDF and put that in the Inbox",
    "recording": "a recording; it can only go in with a typed transcript",
    "unreadable_kind": "a kind of file Arepo can't read",
    "name_used": "a file with that name was taken in before; rename it and put it back",
    "no_maker": "Arepo's PDF maker wasn't working for it",
    "other": "Arepo wouldn't take it in",
}
WORK_FILES = ("would take", "would take, flagged", "would be a copy", "would fail")     # arrive-inbox dry rows that mean work to do


class Busy(SystemExit):
    """The record is held by another program: not an error, the run ends quietly."""


def now() -> dt.datetime:
    return dt.datetime.now(ZONE)


def _when(t: dt.datetime) -> str:
    t = t.astimezone(ZONE)
    hour = t.strftime("%I").lstrip("0") or "12"
    return f"{t:%A} {t.day} {t:%B}, {hour}:{t:%M} {t.strftime('%p').lower()} Brisbane"


def _n(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


# --------------------------------------------------------------------------------------------------------- the record
def open_ro(path: str) -> sqlite3.Connection:
    """The case database, read-only, after checking it's the schema this Arepo reads. A record held by another program raises Busy."""
    from arepo import db
    if not os.path.exists(path):
        raise SystemExit(f"INBOX INTAKE: there's no case database at {path}. Nothing was taken in.")
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        version = db.get_meta(con, "schema_version")
    except db.ArepoError as e:
        con.close()
        raise Busy(f"INBOX INTAKE: {e} Nothing was taken in; it will try again next hour.") from None
    if version != db.SCHEMA_VERSION:
        con.close()
        raise SystemExit(f"INBOX INTAKE: the case database is schema {version}; this job needs schema {db.SCHEMA_VERSION}. Nothing was taken in.")
    return con


def case_root(con: sqlite3.Connection) -> str:
    from arepo.drafts import case_folder
    return case_folder(con)


def arepo_command(profile: Path) -> list[str]:
    """The arepo command line, from the profile's config.yaml (mcp_servers -> arepo -> command): 'arepo' itself, or a Python that
    runs it as a module. Anything else falls back to the Python running this job."""
    try:
        cfg = _yaml((Path(profile) / "config.yaml").read_text(encoding="utf-8"))
        cmd = str((((cfg or {}).get("mcp_servers") or {}).get("arepo") or {}).get("command") or "")
    except (OSError, AttributeError):
        cmd = ""
    name = os.path.basename(cmd)
    if name == "arepo":
        return [cmd]
    if name.startswith("python"):
        return [cmd, "-m", "arepo"]
    return [sys.executable, "-m", "arepo"]


def run_arepo(command: list[str], args: list[str], timeout: int) -> tuple[int, str, str, bool]:
    """Run one arepo command: (exit code, stdout, stderr, ran out of time). At the time limit it is asked to stop (it finishes
    the file it is on and writes its report), and killed only if it will not."""
    p = subprocess.Popen([*command, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    late = False
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        late = True
        p.send_signal(signal.SIGTERM)
        try:
            out, err = p.communicate(timeout=GRACE)
        except subprocess.TimeoutExpired:
            p.kill()
            out, err = p.communicate()
    return p.returncode, out, err, late


class StepFailed(Exception):
    def __init__(self, what: str, busy: bool = False):
        super().__init__(what)
        self.busy = busy


def ask(command: list[str], args: list[str], timeout: int, what: str) -> dict:
    """One arepo command run with --json; its answer as a dict. A run that stopped early still answers (exit 1 with a result);
    a command that crashed, or said nothing a program can read, raises StepFailed."""
    code, out, err, late = run_arepo(command, args + ["--json"], timeout)
    try:
        res = json.loads(out)
        if not isinstance(res, dict) or "counts" not in res:
            raise ValueError
    except ValueError:
        said = f"{err}\n{out}".lower()
        raise StepFailed(what, busy=("busy" in said or "locked" in said or "another program" in said)) from None
    res["_late"] = late
    return res


# ------------------------------------------------------------------------------------------------------------- memory
def load_said(path: Path) -> dict:
    try:
        said = json.loads(Path(path).read_text(encoding="utf-8")).get("said")
        return said if isinstance(said, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def save_said(path: Path, said: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}")
    tmp.write_text(json.dumps({"said": said, "saved_at": now().isoformat()}), encoding="utf-8")
    os.replace(tmp, path)


# ----------------------------------------------------------------------------------------------------- reading answers
def _file_sig(root: str, rel: str, row: dict) -> str:
    """Tells a file from the same file changed: size and modification time (stat only, never opened); the document numbers it
    became when it has left its place."""
    try:
        st = os.stat(os.path.join(root, *rel.split("/")))
        return f"{st.st_size}:{st.st_mtime_ns}"
    except OSError:
        return "gone:" + (row.get("document_ids") or "")


DETAILS = " Details are in the newest report in the Outputs folder."


def needs_from_arrive(res: dict, root: str, report: str | None) -> list[dict]:
    """What a person must look at, from arrive-inbox's rows (a dry run's or a real run's)."""
    out = []
    where = DETAILS if report else ""
    for r in res.get("rows", []):
        o, rel = r["outcome"], r["file"]
        if o in ("refused", "would refuse"):
            why = REFUSED.get(r.get("group") or "other", REFUSED["other"])
            text = f"{rel}: {why}." + (where if (r.get("group") or "other") == "other" else "")
        elif o in ("failed", "would fail"):
            text = f"{rel}: it failed to go in and was left where it is.{where}"
        elif o == "failed before":
            text = f"{rel}: it failed to go in before and hasn't changed, so it was not tried again."
        elif o in ("taken, flagged", "would take, flagged"):
            text = f"{rel}: an email with the same Message-ID as one already on file but different content. It was taken in as a new one; check it."
        else:
            continue
        out.append({"key": f"f:{rel}", "sig": _file_sig(root, rel, r), "text": text, "kind": "refused" if "refuse" in o else o})
    return out


def needs_from_machine(res: dict, report: str | None) -> list[dict]:
    out = []
    where = DETAILS if report else ""
    for r in res.get("rows", []):
        o, doc = r["outcome"], r["document_id"]
        name = f"{r.get('file') or 'a document'} ({doc})"
        if o == "left alone":
            text = f"{name}: its intake was started by a person or an AI and left part-way. It needs finishing in a chat."
        elif o == "refused":
            text = f"{name}: intake wouldn't take it in.{where}"
        elif o == "failed":
            text = f"{name}: it failed to be taken in and was left as it is.{where}"
        elif o == "failed before":
            text = f"{name}: it failed to be taken in before and hasn't changed, so it was not tried again."
        elif o in ("complete, not filed", "taken in, not filed") or o.startswith("taken in") and "not filed" in o:
            text = f"{name}: taken in, but it couldn't be filed out of the Inbox.{where}"
        else:
            continue
        out.append({"key": f"d:{doc}", "sig": r.get("sha256") or "", "text": text, "kind": o})
    return out


def is_work(a_dry: dict, m_dry: dict, said: dict, retry: bool) -> bool:
    if any(r["outcome"] in WORK_FILES for r in a_dry.get("rows", [])):
        return True
    c = m_dry["counts"]
    if c.get("would_file_complete_but_in_inbox"):
        return True
    for r in m_dry.get("rows", []):
        if r["outcome"] != "would take in":
            continue
        told = said.get(f"d:{r['document_id']}")
        if told and told[1] == "refused" and told[0] == (r.get("sha256") or "") and not retry:
            continue                    # intake refused this one before and it hasn't changed: not a reason to run again every hour
        return True
    return False


# --------------------------------------------------------------------------------------------------------- the notice
def compose(when: dt.datetime, a: dict | None, m: dict | None, a_dry: dict, m_dry: dict, needs: list[dict], said: dict,
            notes: list[str]) -> tuple[list[str], dict]:
    """(the notice as lines, what to remember). Empty lines when nothing was taken in and nothing is new for Andy."""
    rows = (a or {}).get("rows", [])
    taken = [r for r in rows if r["outcome"] in ("taken", "taken, flagged")]
    emails = sum(1 for r in taken if r["file"].lower().endswith(MAIL))
    others = len(taken) - emails
    docs = (a or {}).get("counts", {}).get("documents", 0)
    in_now = (m or {}).get("counts", {}).get("taken_in", 0)
    fresh = [n for n in needs if said.get(n["key"], [None])[0] != n["sig"]]
    if not (taken or in_now or fresh or notes):
        return [], {}
    head = f"INBOX INTAKE, {_when(when)}: "
    if taken:
        bits = [x for x in (_n(emails, "email", "emails") if emails else "", _n(others, "other file", "other files") if others else "") if x]
        head += f"took in {' and '.join(bits)} from the Inbox, which made {_n(docs, 'document', 'documents')}"
        head += f"; {in_now} of the documents in the tray {'is' if in_now == 1 else 'are'} now fully taken in." if m is not None else "."
    elif in_now:
        head += f"took in {_n(in_now, 'document', 'documents')} that {'was' if in_now == 1 else 'were'} waiting in the tray."
    else:
        head += "nothing new went in."
    lines = [head]
    lines += notes
    c = (m or {}).get("counts", {})
    if c.get("left_part_way") or c.get("not_tried"):
        lines.append(f"Carrying on next hour: {_n(c.get('left_part_way', 0) + c.get('not_tried', 0), 'document', 'documents')} part-way or not yet tried.")
    shown = fresh[:NAMES]
    lines += [f"Needs you: {n['text']}" for n in shown]
    if len(fresh) > NAMES:
        lines.append(f"…and {len(fresh) - NAMES} more need you; the next notice names them.")
    ac = (a or a_dry)["counts"]
    mc = (m or m_dry)["counts"]
    left = []
    pics = mc.get("pictures_left_in_tray", 0) + (ac.get("kept_beside", {}).get("picture", 0) if isinstance(ac.get("kept_beside"), dict) else 0)
    if pics:
        left.append(_n(pics, "picture attached to an email", "pictures attached to emails"))
    if ac.get("in_a_folder"):
        left.append(f"{_n(ac['in_a_folder'], 'file', 'files')} in {_n(ac.get('folders_left_alone', 0), 'folder', 'folders')} in the Inbox")
    if ac.get("still_arriving"):
        left.append(f"{_n(ac['still_arriving'], 'file', 'files')} still arriving (tried next hour)")
    if ac.get("copies"):
        left.append(_n(ac["copies"], "copy of a file already on record", "copies of files already on record"))
    if left:
        lines.append("Left alone on purpose: " + ", ".join(left) + ".")
    remember = {n["key"]: [n["sig"], n["kind"]] for n in shown}
    return lines, remember


# ------------------------------------------------------------------------------------------------------------ the run
def survey(command: list[str], db: str, retry: bool, pictures: bool) -> tuple[dict, dict]:
    flags = (["--retry"] if retry else []) + (["--pictures"] if pictures else [])
    a = ask(command, ["arrive-inbox", "--db", db, "--who", WHO, "--dry-run"] + flags, DRY_TIMEOUT, "the look at the Inbox")
    m = ask(command, ["intake-by-machine", "--db", db, "--dry-run"] + flags, DRY_TIMEOUT, "the look at the documents waiting")
    return a, m


def run_real(command: list[str], db: str, retry: bool, pictures: bool, root: str, said: dict):
    """The real steps. Returns (arrive result or None, machine result or None, notes, problem sentence or None, was it the record being busy).
    intake-by-machine is NOT given a --who of its own: its own part-way intakes are the ones started under its exact name, and
    the default name is the one the hand-run machine step used, so this job finishes what that step left part-way too."""
    flags = (["--retry"] if retry else []) + (["--pictures"] if pictures else [])
    notes: list[str] = []
    a = m = None
    code, out, err, _ = run_arepo(command, ["file-away", "--db", db, "--finish-interrupted"], SHORT_TIMEOUT)
    if code != 0:
        notes.append("A filing was cut short earlier and Arepo couldn't put it right by itself; nothing can be filed away until it is. "
                     "Tell Hermes in the build chat.")
    try:
        a = ask(command, ["arrive-inbox", "--db", db, "--who", WHO] + flags, ARRIVE_TIMEOUT, "the arrival step")
    except StepFailed as e:
        return a, m, notes, ("the record was busy" if e.busy else f"{e} failed"), e.busy
    if not a.get("adds_up", True):
        return a, m, notes, "the arrival step's counts did not add up; the record needs checking before anything else is taken in", False
    if a["counts"].get("database_locked"):
        notes.append("The record was busy part-way through; the rest will be tried next hour.")
        return a, m, notes, None, False
    try:
        m = ask(command, ["intake-by-machine", "--db", db] + (["--retry"] if retry else []) + (["--pictures"] if pictures else []),
                MACHINE_TIMEOUT, "the intake step", )
    except StepFailed as e:
        return a, m, notes, ("the record was busy" if e.busy else f"{e} failed"), e.busy
    if m["counts"].get("database_locked"):
        notes.append("The record was busy part-way through; the rest will be tried next hour.")
    if a["stopped_early"] or m["stopped_early"]:
        if not (a["counts"].get("database_locked") or m["counts"].get("database_locked")):
            notes.append("A step ran out of time or was stopped; the rest will be tried next hour.")
    return a, m, notes, None, False


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="inbox_intake.py", add_help=True)
    ap.add_argument("--db")
    ap.add_argument("--profile")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--pictures", action="store_true")
    ap.add_argument("--retry", action="store_true")
    ap.add_argument("--arepo-command")
    args = ap.parse_args(argv)
    profile = Path(args.profile) if args.profile else PROFILE
    path = args.db or case_db(profile)
    command = shlex.split(args.arepo_command) if args.arepo_command else arepo_command(profile)
    folder = profile / "cache" / "inbox_intake"
    said_path = folder / "said.json"

    lock = None
    if not args.dry_run:
        folder.mkdir(parents=True, exist_ok=True)
        lock = open(folder / "lock", "a+")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            lock.close()
            return 0                                    # another run is going: this one ends quietly
    try:
        return _run(args, path, command, said_path, profile)
    finally:
        if lock:
            lock.close()                                # the lock lets go with the file, even after a kill


def _run(args, path: str, command: list[str], said_path: Path, profile: Path) -> int:
    try:
        con = open_ro(path)
    except Busy:
        return 0                                        # held by another program: quietly, next hour
    try:
        root = case_root(con)
    finally:
        con.close()
    said = load_said(said_path)
    when = now()
    try:
        a_dry, m_dry = survey(command, path, args.retry, args.pictures)
    except StepFailed as e:
        if e.busy:
            return 0
        raise SystemExit(f"INBOX INTAKE: {e} failed, so nothing was taken in and nothing was changed.") from None
    needs = needs_from_arrive(a_dry, root, None) + needs_from_machine(m_dry, None)
    work = is_work(a_dry, m_dry, said, args.retry)

    if args.dry_run:
        return _say_dry(when, a_dry, m_dry, needs, work)

    if not work:
        lines, remember = compose(when, None, None, a_dry, m_dry, needs, said, [])
        if lines:
            print("\n".join(lines))
            sys.stdout.flush()
            save_said(said_path, _merge(said, remember, needs, _present(a_dry, m_dry)))
        elif _merge(said, {}, needs, _present(a_dry, m_dry)) != said:
            save_said(said_path, _merge(said, {}, needs, _present(a_dry, m_dry)))
        return 0

    # there is work: the backup first
    import nightly_check
    try:
        problem = nightly_check.backup(path, profile / "cache" / "nightly_check" / "last_backup.json", when)
    except Exception as e:                              # noqa: BLE001  (any failure to back up stops the run)
        problem = [f"BACKUP: {type(e).__name__}"]
    if problem:
        raise SystemExit("INBOX INTAKE: the backup before taking anything in did not work, so nothing was taken in and nothing was changed. "
                         + " ".join(problem))

    a, m, notes, problem, busy = run_real(command, path, args.retry, args.pictures, root, said)
    needs = (needs_from_arrive(a, root, a.get("report")) if a else []) + (needs_from_machine(m, m.get("report")) if m else [])
    if a is None and m is None:                         # no step answered: nothing came of it
        if busy:
            return 0
        raise SystemExit(f"INBOX INTAKE: {problem}, so nothing was taken in.")
    # needs still shown from the dry look for things the real steps didn't reach (e.g. refused kinds, which are listed in both)
    seen = {n["key"] for n in needs}
    needs += [n for n in needs_from_arrive(a_dry, root, None) + needs_from_machine(m_dry, None)
              if n["key"] not in seen and n["kind"] in ("refused", "failed before")]
    lines, remember = compose(when, a, m, a_dry, m_dry, needs, said, notes)
    if lines:
        print("\n".join(lines))
    sys.stdout.flush()                                  # said first; only then remembered, so a crash in between repeats the notice
    save_said(said_path, _merge(said, remember, needs, _present(a_dry, m_dry)))
    if problem and not busy:
        done = "what was taken in is listed above" if a and a["counts"].get("taken") else "nothing was taken in"
        raise SystemExit(f"INBOX INTAKE: {problem}; {done}. The next run carries on from here.")
    return 0


def _present(a_dry: dict, m_dry: dict) -> set:
    return {f"f:{r['file']}" for r in a_dry.get("rows", [])} | {f"d:{r['document_id']}" for r in m_dry.get("rows", [])}


def _merge(said: dict, remember: dict, needs: list[dict], present: set) -> dict:
    """The memory after a notice: what was said stays while the file or document is still there; what no longer shows is forgotten,
    so one that comes back is said again."""
    live = {n["key"] for n in needs} | present
    out = {k: v for k, v in said.items() if k in live}
    out.update(remember)
    return out


def _say_dry(when: dt.datetime, a: dict, m: dict, needs: list[dict], work: bool) -> int:
    ac, mc = a["counts"], m["counts"]
    taken = [r for r in a.get("rows", []) if r["outcome"] in WORK_FILES]
    emails = sum(1 for r in taken if r["file"].lower().endswith(MAIL))
    lines = [f"INBOX INTAKE (a look only; nothing was changed), {_when(when)}:"]
    if work:
        lines.append(f"It would take in {_n(emails, 'email', 'emails')} and {_n(len(taken) - emails, 'other file', 'other files')}, "
                     f"making about {_n(ac.get('documents', 0), 'new document', 'new documents')}, then take in the {_n(mc.get('documents_looked_at', 0), 'document', 'documents')} waiting.")
    else:
        lines.append("There is nothing to take in.")
    lines += [f"Needs you: {n['text']}" for n in needs[:NAMES]]
    if len(needs) > NAMES:
        lines.append(f"…and {len(needs) - NAMES} more need you.")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
