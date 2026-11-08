"""A small made-up legacy record in the same shape as a real one. No real case data is ever used in these tests."""
import csv
import os

import pytest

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
