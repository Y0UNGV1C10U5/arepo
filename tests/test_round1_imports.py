"""Confirmations, OCR and backup boundary cases; made-up sources only."""
import shutil

import pytest

from arepo.db import connect


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="B21: confirming by content accepts a short surviving fragment as a whole-document match")
def test_content_confirmation_must_not_accept_a_truncated_page():
    from arepo.confirm import judge
    shared = "The parties agree that this document records the terms of their discussion about the repair work and access"
    record_words = shared + " " + " ".join(f"clause{i}" for i in range(100))
    # One page in both files; only the header survives in the held file.
    match, reason, evidence = judge("ocr", {1: record_words}, 1, [shared], 1)
    assert not match, (reason, evidence)


def test_carry_signoff_must_bind_the_file_at_signoff(sample_db, tmp_path):
    from arepo.confirm import carry_signoffs
    from arepo.record import confirm_held
    db = sample_db[0]
    con = connect(db)
    con.execute("UPDATE documents SET held_sha256=?, held_at=?, held_how='name, not yet confirmed' WHERE doc_id='DOC0001'",
                ("a" * 64, str(tmp_path / "signed-file.pdf")))
    con.commit()
    confirm_held(con, ["DOC0001"], who="Owner")
    con.commit()
    # The old row later points at a different file: the old sign-off must not travel with it.
    con.execute("UPDATE documents SET held_sha256=? WHERE doc_id='DOC0001'", ("b" * 64,))
    con.commit()
    con.close()
    rebuilt = str(tmp_path / "rebuilt.db")
    shutil.copyfile(db, rebuilt)
    new = connect(rebuilt)
    new.execute("UPDATE documents SET held_how='name, not yet confirmed' WHERE doc_id='DOC0001'")
    new.commit()
    new.close()
    result = carry_signoffs(rebuilt, db, person="Owner")
    assert not result["applied"], result


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="B23: an unterminated OCR fence silently drops its page's text")
def test_unclosed_ocr_fence_must_not_silently_lose_text(tmp_path):
    from arepo.importers.ocr_bank import parse_ocr_bank
    from arepo.db import ArepoError
    bank = tmp_path / "OCR_TEST.md"
    bank.write_text("# Test\n## FILE: notice.pdf (1 pages)\n### notice.pdf — PAGE 1\n```\nThe inspection was cancelled.\n")
    try:
        _, _, files = parse_ocr_bank(str(bank))
    except ArepoError:
        return
    assert "The inspection was cancelled." in files[0]["pages"][0]["text"], files


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="B24: whole-file OCR reads omit source cards even when their pages have known documents")
def test_whole_ocr_file_read_must_identify_its_original(sample_db, tmp_path):
    from arepo.importers.ocr_bank import import_ocr_bank
    from arepo.record import open_bank
    path = tmp_path / "OCR_TEST.md"
    path.write_text("# OCR\n## FILE: photo.jpg (1 pages)\n### photo.jpg — PAGE 1\n```\nA fictional notice\n```\n")
    import_ocr_bank(sample_db[0], str(path))
    con = connect(sample_db[0])
    page = con.execute("SELECT bank_id FROM pages WHERE bank_id LIKE 'O%'").fetchone()[0]
    assert open_bank(con, page)["source_cards"]["documents"]
    assert open_bank(con, page.split('.')[0])["source_cards"]["documents"], "H11 fix returns an empty card list on a whole-file read"


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="B25: scheduled alarms and backups cannot read valid inline-list plug settings")
def test_scheduled_jobs_must_find_inline_yaml_database(tmp_path, monkeypatch):
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "hermes" / "jobs" / "clock_alarms.py"
    spec = importlib.util.spec_from_file_location("round1_alarms", path)
    alarms = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(alarms)
    monkeypatch.delenv("AREPO_DB", raising=False)
    db = str(tmp_path / "case.db")
    (tmp_path / "config.yaml").write_text(f'mcp_servers:\n  arepo:\n    command: arepo\n    args: [plug, --db, "{db}"]\n')
    try:
        got = alarms.case_db(tmp_path)
    except SystemExit as exc:
        got = str(exc)
    assert got == db, got


def test_receive_dry_run_must_not_delete_staged_files(lanes_db, tmp_path):
    from pathlib import Path
    from arepo.receive import receive, STAGING_MARK
    delivery = tmp_path / "delivery"
    delivery.mkdir()
    case = Path(lanes_db).parent
    staging = case / "Inbox" / "delivery.incoming"
    staging.mkdir(parents=True)
    (staging / STAGING_MARK).write_text("A stopped copy")
    only_copy = staging / "notes-added-during-recovery.txt"
    only_copy.write_text("Owner's only copy")
    receive(lanes_db, str(delivery), str(case), batch="Delivery", keep_in="Inbox/delivery", dry_run=True)
    assert only_copy.exists(), "A read-only trial run deleted files before opening a write transaction"
