"""Case data must never end up in the repo. This test fails if it does."""
import os
import re

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FORBIDDEN = re.compile(r"(\.db|\.sqlite3?|\.pdf|\.jpe?g|\.png)$|BUILD\d+\.(md|csv)$|_LEDGER|OCR_TEXT_BANK_", re.I)


def test_no_case_data_files_in_the_repo():
    bad = []
    for root, dirs, files in os.walk(REPO):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", ".pytest_cache", ".venv", "venv")]
        for f in files:
            p = os.path.join(root, f)
            if FORBIDDEN.search(f) or os.path.getsize(p) > 512_000:
                bad.append(os.path.relpath(p, REPO))
    assert not bad, f"These look like case data and must not be in the repo: {bad}"
