"""Sitting 2: OCR banks, taking in a backup, open items. All on a small made-up case."""
import hashlib
import os
import sqlite3
import zipfile

import pytest

from arepo import record
from arepo.check import run_check
from arepo.db import ArepoError, connect, set_meta
from arepo.importers.ocr_bank import import_ocr_bank, parse_ocr_bank
from arepo.receive import (ALREADY_HERE, COPIED_NEW, COPIED_RECORD, LEFT_ALONE, MEMBER_NEW, SAME_IN_BATCH, ZIP_COPIED,
                           ZIP_COVERED, receive)
from arepo.search import search

BANK = """# OCR TEXT BANK — TEST
Machine-read text layer. FINDING AID ONLY

## SKIPPED FILES
- old.pdf: duplicate

---

## FILE: photo.jpg (1 pages)

### photo.jpg — PAGE 1 (40B)
```
A zebra crossing outside the building.
```

---

## FILE: unpointed.pdf (2 pages)

### unpointed.pdf — PAGE 1 (20B)
```
First page words.
```

### unpointed.pdf — PAGE 2 (20B) [LOW-YIELD — divider]
```
Second page words.
```
A stray note under the file.
"""


@pytest.fixture
def bank_file(tmp_path):
    p = tmp_path / "OCR_TEXT_BANK_TEST.md"
    p.write_text(BANK, encoding="utf-8")
    return str(p)


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def test_parse_keeps_every_word(bank_file):
    title, pre, files = parse_ocr_bank(bank_file)
    assert title == "OCR TEXT BANK — TEST" and "SKIPPED FILES" in pre
    assert [f["name"] for f in files] == ["photo.jpg", "unpointed.pdf"]
    assert files[0]["pages"][0]["text"] == "A zebra crossing outside the building."
    assert files[1]["pages"][1]["flag"].startswith("[LOW-YIELD")
    assert files[1]["notes"] == ["A stray note under the file."]


def test_ocr_bank_loads_and_joins_the_pages_that_point_at_it(sample_db, bank_file):
    db, _ = sample_db
    rep = import_ocr_bank(db, bank_file, actor="test")
    assert (rep["files"], rep["ocr_pages"], rep["page_looks_joined"]) == (2, 3, 1)
    assert rep["ocr_files_no_page_look_points_at"] == ["unpointed.pdf"]
    con = connect(db)
    page = record.open_page(con, "photo.jpg page 1")
    assert page["words_banked_in"]["id"] == "O0001.1" and page["words_banked_in"]["grade"] == "machine-read"
    assert "machine-read" in page["note"]
    whole = record.open_bank(con, "O0002")
    assert "Second page words." in whole["text"] and "A stray note" in whole["text"] and "Machine-read" in whole["note"]
    hits = search(con, "zebra", kinds=["ocr"])
    assert [h["id"] for h in hits] == ["O0001.1"]
    text, blocking, s = run_check(con)
    assert blocking == 0, text
    assert s["pages_banked_outside"] == 0 and s["page_looks_machine_read"] == 1
    with pytest.raises(ArepoError):
        import_ocr_bank(db, bank_file)


def test_page_looks_naming_another_bank_wait_for_it(sample_db, bank_file):
    db, _ = sample_db
    con = connect(db)
    doc = con.execute("SELECT doc_id FROM documents LIMIT 1").fetchone()[0]
    con.execute("INSERT INTO pages(page_id, doc_id, page_num, stamp) VALUES ('PGX', ?, 99, 'SMP999999')", (doc,))
    con.execute("INSERT INTO page_reviews(review_id, page_id, bank_ref, bank_ref_kind) VALUES ('RX', 'PGX', "
                "'OCR ext (L69) · snap.jpg p1 (OCR_TEXT_BANK_PHOTOS_TEST.md n001)', 'outside_ocr')")
    con.commit()
    rep = import_ocr_bank(db, bank_file)
    assert rep["page_looks_waiting_for_other_banks"] == {"OCR_TEXT_BANK_PHOTOS_TEST.md": 1}
    text, _, s = run_check(connect(db))
    assert s["pages_banked_outside"] == 1 and "waiting for OCR_TEXT_BANK_PHOTOS_TEST.md" in text


def _tree_hashes(root):
    out = {}
    for d, _, fs in os.walk(root):
        for f in fs:
            p = os.path.join(d, f)
            out[os.path.relpath(p, root)] = sha(open(p, "rb").read())
    return out


def test_receive_copies_only_what_is_missing_and_changes_nothing_else(sample_db, tmp_path):
    db, _ = sample_db
    case = tmp_path / "case"
    (case / "Archive").mkdir(parents=True)
    (case / "Archive" / "a.pdf").write_bytes(b"alpha")
    con = connect(db)
    from conftest import force
    lease = con.execute("SELECT doc_id FROM documents WHERE file_name = 'lease.pdf'").fetchone()[0]
    force(con, "UPDATE documents SET sha256 = ? WHERE doc_id = ?", (sha(b"the lease"), lease), revouch=[("document", lease)])
    con.close()
    dl = tmp_path / "delivery"
    (dl / "sub").mkdir(parents=True)
    (dl / "a copy.pdf").write_bytes(b"alpha")
    (dl / "b.pdf").write_bytes(b"bravo")
    (dl / "sub" / "b again.pdf").write_bytes(b"bravo")
    (dl / "Apt Lease.pdf").write_bytes(b"the lease")
    (dl / "QLDHEALTH_notes.md").write_bytes(b"other matter")
    with zipfile.ZipFile(dl / "mixed.zip", "w") as z:
        z.writestr("inner/a.pdf", b"alpha")
        z.writestr("inner/c.pdf", b"charlie")
    with zipfile.ZipFile(dl / "covered.zip", "w") as z:
        z.writestr("a.pdf", b"alpha")
    with zipfile.ZipFile(dl / "draft.docx", "w") as z:
        z.writestr("word/document.xml", b"<w/>")
    before_dl, before_case = _tree_hashes(dl), _tree_hashes(case)

    rep = receive(db, str(dl), str(case), batch="TEST BACKUP", keep_in="Inbox/TEST BACKUP", leave=["QLDHEALTH_*"], who="test")
    o = rep["outcomes"]
    assert o[ALREADY_HERE] == 3          # the loose copy, and a.pdf inside both zips
    assert o[COPIED_NEW] == 2            # b.pdf and the .docx (a .docx is a file, not a zip to open)
    assert o[SAME_IN_BATCH] == 1         # b again.pdf
    assert o[COPIED_RECORD] == 1         # the lease the record knows but the case folder lacked
    assert o[LEFT_ALONE] == 1
    assert o[ZIP_COPIED] == 1 and o[ZIP_COVERED] == 1 and o[MEMBER_NEW] == 1
    keep = case / "Inbox" / "TEST BACKUP"
    assert sorted(os.listdir(keep)) == ["Apt Lease.pdf", "MANIFEST.csv", "MANIFEST.md", "b.pdf", "draft.docx", "mixed.zip"]
    assert _tree_hashes(dl) == before_dl
    after_case = _tree_hashes(case)
    assert all(after_case[k] == v for k, v in before_case.items())

    con = connect(db)
    lease = con.execute("SELECT held_at FROM documents WHERE file_name = 'lease.pdf'").fetchone()[0]
    assert lease.endswith(os.path.join("TEST BACKUP", "Apt Lease.pdf"))
    assert con.execute("SELECT count(*) FROM documents WHERE status = 'received'").fetchone()[0] == 3
    assert con.execute("SELECT count(*) FROM received_files WHERE batch = 'TEST BACKUP'").fetchone()[0] == rep["files_seen"]
    items = record.open_items(con)
    assert any("match what you said to leave" in i["text"] for i in items)
    assert any("aren't in the case folder" in i["text"] for i in items)
    md = (keep / "MANIFEST.md").read_text(encoding="utf-8")
    assert "Copied into this folder" in md and "QLDHEALTH_notes.md" in md
    _, blocking, s = run_check(con)
    assert blocking == 0 and s["documents_received_not_looked_at"] == 3
    with pytest.raises(ArepoError):
        receive(db, str(dl), str(case), batch="TEST BACKUP", keep_in="Inbox/OTHER", who="test")


def test_receive_matches_by_name_when_fingerprints_cant(sample_db, tmp_path):
    db, _ = sample_db
    case, dl = tmp_path / "case", tmp_path / "dl"
    case.mkdir()
    dl.mkdir()
    (case / "letter one.pdf").write_bytes(b"original letter")
    (dl / "Notice.PDF").write_bytes(b"the notice as scanned")      # the record knows notice.pdf, by a converted copy's fingerprint
    (dl / "letter one.pdf").write_bytes(b"a different letter one")   # same name as a case-folder file, different contents
    rep = receive(db, str(dl), str(case), batch="NAMES", keep_in="Inbox/NAMES", who="test")
    assert rep["outcomes"] == {COPIED_RECORD: 1, "copied in: same name as a case-folder file, different contents": 1}
    assert rep["matched_how"] == {"same name": 1}
    con = connect(db)
    assert con.execute("SELECT held_at FROM documents WHERE file_name = 'notice.pdf'").fetchone()[0].endswith("Notice.PDF")
    assert con.execute("SELECT held_at FROM documents WHERE file_name = 'letter_one.pdf'").fetchone()[0].endswith("letter one.pdf")


def test_receive_dry_run_touches_nothing(sample_db, tmp_path):
    db, _ = sample_db
    case, dl = tmp_path / "case", tmp_path / "dl"
    case.mkdir()
    dl.mkdir()
    (dl / "x.pdf").write_bytes(b"x")
    rep = receive(db, str(dl), str(case), batch="DRY", keep_in="Inbox/DRY", dry_run=True)
    assert rep["outcomes"] == {COPIED_NEW: 1} and not (case / "Inbox").exists()
    assert connect(db).execute("SELECT count(*) FROM received_files").fetchone()[0] == 0


def test_open_items_raise_list_close(sample_db):
    db, _ = sample_db
    con = connect(db)
    a = record.raise_item(con, "Find the photo bank.", who="Andy", area="OCR")
    b = record.raise_item(con, "Second thing.", who="Andy")
    assert (a, b) == ("OI1", "OI2")
    record.close_item(con, a, who="Andy", note="found it")
    con.commit()
    assert [i["item_id"] for i in record.open_items(con)] == ["OI2"]
    assert record.open_any(con, "OI1")["status"] == "closed"
    with pytest.raises(ArepoError):
        record.close_item(con, a, who="Andy")


def test_an_older_database_is_refused_with_a_plain_message(sample_db):
    db, _ = sample_db
    con = connect(db)
    set_meta(con, "schema_version", "1")
    con.commit()
    con.close()
    with pytest.raises(ArepoError, match="older Arepo"):
        connect(db)


def test_parse_reads_the_later_layouts(tmp_path):
    """The banks after August use other headings: a sha256 and page count after the name, or no count; page headings
    with no byte count or with an ASCII hyphen; text in several fenced blocks, or in none. Made-up text."""
    from arepo.importers.ocr_bank import parse_ocr_bank
    bank = tmp_path / "OCR_TEXT_BANK_LATER.md"
    bank.write_text("\n".join([
        "# OCR TEXT BANK — made up",
        "",
        "## FILE: filed.pdf — sha256 " + "a" * 64 + " — 2 pages",
        "",
        "### filed.pdf — PAGE 1",
        "(bytes — layout 30; tesseract psm6 28)",
        "[text layer — pdftotext -layout]",
        "   1   SAMPLE PLAINTIFF",
        "   2   In Pro Per",
        "",
        "### filed.pdf — PAGE 2",
        "(bytes — layout 12)",
        "PROOF OF SERVICE",
        "",
        "## FILE: portal.pdf",
        "### portal.pdf — PAGE 1",
        "[text layer, pdftotext -layout]",
        "```",
        "Reservation made",
        "```",
        "[tesseract --psm 6]",
        "```text",
        "Reservation rnade",
        "```",
        "---",
        "## FILE: set_two.pdf",
        "### set_two.pdf - PAGE 1",
        "bytes: pdftotext 9 · marker: DISAGREE",
        "```text",
        "Set Two",
        "```",
    ]), encoding="utf-8")
    _, _, files = parse_ocr_bank(str(bank))
    assert [(f["name"], f["pages_declared"], len(f["pages"])) for f in files] == [("filed.pdf", 2, 2), ("portal.pdf", None, 1), ("set_two.pdf", None, 1)]
    p1, p2 = files[0]["pages"]
    assert "SAMPLE PLAINTIFF" in p1["text"] and "In Pro Per" in p1["text"] and p1["bytes"] is None and p2["text"].endswith("PROOF OF SERVICE")
    portal = files[1]["pages"][0]
    assert portal["text"] == "Reservation made\n\nReservation rnade" and "[tesseract --psm 6]" in files[1]["notes"]
    assert files[2]["pages"][0]["text"] == "Set Two" and files[2]["pages"][0]["page"] == 1
