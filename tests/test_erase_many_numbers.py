"""Claude's B1 (18 November 2026): the count of search rows that still hold something erased stopped looking, without saying so,
once 900 or more numbers had been erased. One long document uses hundreds (its pages, stamps, banked text, pictures). Made-up data."""
import shutil

import pytest

from arepo import erase
from arepo import intake as ik
from arepo.db import connect
from erase_helpers import erase_now
from test_take_out_hidden import planted  # noqa: F401

pytestmark = pytest.mark.skipif(not all(shutil.which(t) for t in ik.TOOLS), reason="needs Poppler and Tesseract")


@pytest.mark.parametrize("how_many", [5, 899, 900, 1300, 2600])
def test_a_search_row_left_behind_is_seen_however_many_numbers_are_erased(planted, monkeypatch, how_many):
    con, db, ids, words = planted
    erase_now(con, ids["working note"])
    con = connect(db)
    assert not erase.problems(con)
    real = erase.retired_ids(con)
    many = real | {f"ZQ-{i:05d}" for i in range(how_many)}
    monkeypatch.setattr(erase, "retired_ids", lambda c: many)
    assert not erase.problems(con)                                            # many numbers, nothing left behind: still clean
    left = sorted(many)[-1]                                                   # the last one, so it is in the last batch
    con.execute("INSERT INTO search_index(kind, object_id, title, text) VALUES ('note', ?, 'made up', 'made up')", (left,))
    assert any("search row" in p for p in erase.problems(con)), f"{how_many} numbers erased: the leftover search row went unseen"
    con.rollback()
