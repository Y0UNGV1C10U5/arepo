"""A small made-up legacy record in the same shape as a real one. No real case data is ever used in these tests."""
import csv
import json
import os
import sqlite3

import pytest

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def make_old_db(src_db: str, dst_db: str, version: str) -> str:
    """A database exactly as an earlier Arepo made it: that version's own schema (frozen in tests/fixtures from the commit
    that shipped it), filled with the rows of a record this Arepo imported, in the columns the old schema has."""
    con = sqlite3.connect(dst_db)
    with open(os.path.join(FIXTURES, f"schema_v{version}.sql"), encoding="utf-8") as f:
        con.executescript(f.read())
    con.execute("ATTACH DATABASE ? AS src", (src_db,))
    # Every row is copied as it stands, version rows included, so the triggers that would write a version row for each copied
    # item (or refuse the copy) are set aside while copying and put back exactly as they were.
    triggers = list(con.execute("SELECT name, sql FROM main.sqlite_master WHERE type = 'trigger'"))
    for name, _ in triggers:
        con.execute(f"DROP TRIGGER main.{name}")
    tables = [r[0] for r in con.execute("SELECT name FROM main.sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
                                        "AND name NOT LIKE 'search_index%'")]
    old_log = "prints" not in tables      # an Arepo before schema 9 wrote no fingerprints into its log entries
    for t in tables:
        if t == "audit" and old_log:
            continue
        have = {r[1] for r in con.execute(f"PRAGMA src.table_info({t})")}
        cols = [r[1] for r in con.execute(f"PRAGMA main.table_info({t})") if r[1] in have]
        con.execute(f"INSERT INTO main.{t}({', '.join(cols)}) SELECT {', '.join(cols)} FROM src.{t}")
    if old_log:
        # The same log, as that Arepo would have written it: each entry without the fingerprints, the chain made again.
        from arepo.db import GENESIS, _row_hash, canonical
        prev = GENESIS
        for seq, at, actor, action, obj, detail in con.execute(
                "SELECT seq, at, actor, action, object_id, detail_json FROM src.audit ORDER BY seq").fetchall():
            d = json.loads(detail)
            d.pop("prints", None), d.pop("prints_sha256", None)
            detail = canonical(d)
            h = _row_hash(prev, at, actor, action, obj, detail)
            con.execute("INSERT INTO main.audit(seq, at, actor, action, object_id, detail_json, prev_hash, hash) VALUES (?,?,?,?,?,?,?,?)",
                        (seq, at, actor, action, obj, detail, prev, h))
            prev = h
    con.execute("INSERT INTO main.search_index(kind, object_id, title, text) SELECT kind, object_id, title, text FROM src.search_index")
    for _, sql in triggers:
        con.execute(sql)
    con.execute("UPDATE main.meta SET value = ? WHERE key = 'schema_version'", (version,))
    con.commit()
    con.execute("DETACH DATABASE src")
    con.close()
    return dst_db

def force(con, sql: str, params=(), *, revouch=()):
    """Change a kept row the way someone holding the database file could: every trigger set aside, the change made, the
    triggers put back exactly as they were. With revouch, the log vouches for the result again: a test's way of making the
    old record say something else before anything is built on it."""
    triggers = list(con.execute("SELECT name, sql FROM sqlite_master WHERE type = 'trigger'"))
    for name, _ in triggers:
        con.execute(f"DROP TRIGGER {name}")
    con.execute(sql, params)
    for _, s in triggers:
        con.execute(s)
    if revouch:
        from arepo.prints import vouch
        vouch(con, list(revouch), "test", "test-setup")
    con.commit()


TIMELINE = """# MASTER TIMELINE — SAMPLE v. EXAMPLE (TEST)
Banner line one.
Banner line two.

## CONFIDENCE DECLARATION
Made-up confidence text.

## PART 1 — CHRONOLOGY
Preamble line.

### 2024-01-05 — CORRESPONDENCE — The first letter is sent
The tenant writes to the manager. [RECORD — §6.1; C1–C2]

### 2024-02 — EVIDENCE-DOC — The lease month
A lease sometime in February. [TESTIMONY — App. 6.2.1]

### ~2024-03-10 — PROCEDURE — A notice, roughly then
A notice arrives about then. See D1 and App. §6.2. [INFERENCE]

### 2025 — SYSTEM — A year-only entry
Nothing cited here at all.

## PART 2A — CORRESPONDENCE REGISTER
| # | Date (PT) | From→To | Content | Status | § |
|---|---|---|---|---|---|
| C1 | 2024-01-05 | Tenant→Manager | First letter | SENT | 6.3 |
| C2 | 2024-01-06 | Manager→Tenant | Reply | RECEIVED | register-only |

## PART 2B — DOCKET / FILINGS REGISTER
- Nothing filed.

## PART 3 — FINDINGS / DIVERGENCE TABLE
| D | Title | Evidence | Why it matters |
|---|---|---|---|
| D1 | Two dates disagree | §6.1 | It matters because |
| D2 | An old issue — CLOSED (BUILD5) | §6.2 | It mattered |

## PART 4 — OPEN ITEMS & CLOCKS
### 4A — LIVE CLOCKS (deadline order)
Current at BUILD7.
| Clock | Date (PT) | Brisbane | Source / status |
|---|---|---|---|
| Responses due | Fri 1/10/2025 | Sat 1/11 | C1 |
| Hearing | Mon 2/3/2025 | Tue 2/4 | §6.2 |
### 4B — NEXT ACTIONS
1. Do a thing.

## PART 5 — HELD vs NOT-HELD LEDGER
Held: everything made up.

## PART 6 — VERBATIM APPENDIX
See the appendix file.

## PART 7 — ARCHIVE
Old rows.
"""

APPENDIX = """# MASTER_APPENDIX — SAMPLE (TEST)
Preamble.

## PART 6 — VERBATIM APPENDIX
Intro to the appendix.

## 6.1 — letter_one.pdf
Section intro words.
### p1 [text layer]
Dear Manager, the hot water has been out since Tuesday.
### p2 [text layer]
Yours, the tenant.

## 6.2 — lease.pdf
**[6.2.1]** The lease runs for twelve months.
More lease words that belong to 6.2.1.
**[6.2.2]** The pet clause allows one dog.

## §6.3 — CORRESPONDENCE
[6.3.1] The first letter, banked.
"""

LEDGER_COLS = ["file_path", "sha256", "source_location", "container_type", "page_num", "page_total", "render_dpi", "render_status",
               "eyes_on_date", "eyes_on_note", "page_type_seen", "marks_present", "contested_flag", "mark_read_primary",
               "mark_read_independent", "mark_status", "extract_methods", "text_bytes_layout", "text_bytes_tess", "disagreement_note",
               "flag", "tool_limitation", "bank_ref"]


def _row(fp, pn, pt, ref, flag="", sha="a" * 64):
    r = dict.fromkeys(LEDGER_COLS, "")
    r.update(file_path=fp, sha256=sha, page_num=str(pn), page_total=str(pt), bank_ref=ref, flag=flag,
             eyes_on_date="2026-01-01", eyes_on_note="Looked at it.", render_status="rendered")
    return r


@pytest.fixture
def legacy_dir(tmp_path):
    d = tmp_path / "legacy"
    d.mkdir()
    (d / "SAMPLE_MASTER_TIMELINE_BUILD7.md").write_text(TIMELINE, encoding="utf-8")
    (d / "SAMPLE_MASTER_APPENDIX_BUILD7.md").write_text(APPENDIX, encoding="utf-8")
    rows = [
        _row("/x/letter_one.pdf", 1, 2, "App. §6.1"),
        _row("/x/letter_one.pdf", 2, 2, "App. 6.1 (page 2)"),
        _row("/x/letter_one.pdf", 1, 2, "App. §6.1", flag="unassessed"),  # a second look at page 1
        _row("/x/lease.pdf", 1, 1, "App. 6.2.1", sha="b" * 64),
        _row("/x/photo.jpg", 1, 1, "OCR ext (L69) · photo.jpg p1", sha="c" * 64),
        _row("/x/notice.pdf", 1, 3, "App. §6.2", sha="d" * 64),
        _row("/x/notice.pdf", 3, 3, "App. §6.2", sha="d" * 64),  # page 2 never looked at
    ]
    with open(d / "SAMPLE_PAGE_STATUS_LEDGER_BUILD7.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=LEDGER_COLS)
        w.writeheader()
        w.writerows(rows)
    with open(d / "SAMPLE_CORRESPONDENCE_LEDGER_BUILD7.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["c_num", "date", "channel", "parties", "content", "status", "bank_ref"])
        w.writerow(["C1", "2024-01-05", "email", "Tenant→Manager", "First letter", "SENT", "6.3.1"])
        w.writerow(["C2", "2024-01-06", "text", "Manager→Tenant", "Reply", "RECEIVED", "register-only"])
    return str(d)


@pytest.fixture
def sample_db(tmp_path, legacy_dir):
    from arepo.importers.legacy_spine import import_legacy_spine
    db = str(tmp_path / "sample.db")
    report = import_legacy_spine(db, legacy_dir, tag="SAMPLE", case_id="sample", title="Sample v. Example", stamp_prefix="SMP",
                                 zones=["America/Los_Angeles"], actor="test", settings={"correspondence_section": "6.3"})
    return db, report


# A made-up Part 4 and Part 5 in the shape of the real thing, for the lanes (fronts, evidence wanted) and the review.
LANES_PART_4 = """## PART 4 — OPEN ITEMS & CLOCKS
### 4A — LIVE CLOCKS (deadline order)
| Clock | Date (PT) | Brisbane | Source / status |
|---|---|---|---|
| Responses due | Fri 1/10/2025 | Sat 1/11 | C1 |
### 4B — NEXT ACTIONS, ranked (as of BUILD7)
Nothing here is sent without the tenant's word.
1. Chase the plumber's invoice.
2. Draft the reply to the manager.
### 4C — STANDING / CARRIED
| Item | Status |
|---|---|
| Keep every text from the manager | ADOPTED |
| Never call the office | ADOPTED |
### 4D — STRATEGY BY FRONT (current state as of BUILD7; every theory is indexed in 4E)
This section is the only home for strategy.
#### 4D.0 — ORIENTATION (verify before reciting)
Sample v. Example, a made-up case.
#### 4D.1 — FRONT: REPAIRS
Position: push on the hot water.
Guardrails: use the invoices.
**[BUILD7 OVERLAY] The plumber came once.**
#### 4D.2 — FRONT: NOTICES (opened 2025-01-01)
Position: the notice timing matters.
#### 4D.3 — DOCTRINES IN FORCE
- Never name a number first.
### 4E — THEORY BANK (work product)
Every theory, indexed once and never deleted.
| T | Theory / tool | Front | Status | Rating (value·conf, date) | What changes it |
|---|---|---|---|---|---|
| T1 | The notice was retaliation for the repair request | Notices | ADOPTED 4D.2 | 8·9 (1/2) | The manager's calendar |
| T2 | The ledger was backdated | Repairs / Notices | REJECTED 1/3 | 5·5 (1/3) | — |
| T3 | The pet clause was invented later | All | SUPERSEDED by T1 | 3·3 (1/4) | The original lease |
| T4 | The building had a pattern | Neighbours | HELD | 6·4 (1/5) | — |
"""

LANES_PART_5 = """## PART 5 — HELD vs NOT-HELD LEDGER
| L | Item | Proof | Route |
|---|---|---|---|
| L1 | The lease | ROA | HELD — in the project |
| L2 | The plumber's invoice | C1 | NOT HELD — ask the plumber |
| L3 | The repair photos | C2 | ~~NOT HELD~~ LOCATED: in the mailbox; download → project |
| L4–L5 | Two notices | ROA | Copies |
| L6 | The calendar | Their production | NOT HELD; the summary HELD |

Work product held (registered, not transcribed): a case brief.
"""


@pytest.fixture
def lanes_db(tmp_path, legacy_dir):
    """The made-up case with a Part 4 holding fronts and a theory bank, and a Part 5 ledger."""
    import shutil
    from arepo.importers.legacy_spine import import_legacy_spine
    d = tmp_path / "lanes"
    shutil.copytree(legacy_dir, d)
    tl = d / "SAMPLE_MASTER_TIMELINE_BUILD7.md"
    text = tl.read_text(encoding="utf-8")
    start, end = text.index("## PART 4"), text.index("## PART 6")
    tl.write_text(text[:start] + LANES_PART_4 + "\n" + LANES_PART_5 + "\n" + text[end:], encoding="utf-8")
    db = str(tmp_path / "case" / "lanes.db")
    (tmp_path / "case").mkdir()
    import_legacy_spine(db, str(d), tag="SAMPLE", case_id="sample", title="Sample v. Example", stamp_prefix="SMP",
                        zones=["America/Los_Angeles"], actor="test", settings={"correspondence_section": "6.3"})
    return db


@pytest.fixture(autouse=True)
def pictures_taken_as_before(monkeypatch):
    """Tests written before 18 November 2026 use a picture inside an email as their stand-in for 'an attachment that becomes
    a document'. Since Andy's blanket rule that day a picture inside an email stays on file beside it and is NOT made a
    document, so these tests run with the switch on (the old path, still there as 'arepo arrive --pictures').
    tests/test_pictures_stay_beside.py switches it back off and tests the rule itself."""
    try:
        from arepo import arrivals
    except ImportError:
        yield
        return
    monkeypatch.setattr(arrivals, "PICTURES", True)
    yield
