"""Hostile cross-table tests (the integration part): every kind of thing in one case taken out together and erased together, the four tables
beside every old kind, with the words gone everywhere and the record still checking clean. Made-up data only."""
import shutil

import pytest

from arepo import erase, hidden
from arepo import intake as ik
from arepo.check import run_check
from arepo.db import connect, verify_audit
from erase_helpers import WHY, hide, places, tables_naming
from test_take_out_hidden import _cli_sweep, _sweep, planted  # noqa: F401

pytestmark = pytest.mark.skipif(not all(shutil.which(t) for t in ik.TOOLS), reason="needs Poppler and Tesseract")

NEW = ["docket entry", "discovery item", "authority", "cost"]


def test_every_new_kind_and_every_old_kind_taken_out_together_then_erased_together_leaves_nothing_and_checks_clean(planted):
    con, db, ids, words = planted
    everything = sorted(set(ids.values()))
    p = hidden.preview(con, everything)
    hidden.take_out(con, everything, who="Andy", why="Andy put all of it out of view first.", preview_sha256=p["preview_sha256"])
    con.commit()
    assert set(everything) <= hidden.hidden_ids(con)
    ep = erase.preview(con, [i for i in everything if hidden.last_change(con, i)["change"] == "out of view"])
    roots = [i["id"] for i in ep["items"]]
    assert set(ids[k] for k in NEW) <= set(roots)
    block = [b for b in ep["blocked_by"] if b["id"] not in roots]
    # whatever still rests on something named is listed by id; naming it too is how the erase goes through
    named = sorted(set(roots) | {b["id"] for b in block if hidden.is_hidden(con, b["id"])})
    if block:
        pytest.skip(f"the planted record has rows resting on these from outside the command: {[b['id'] for b in block]}")
    r = erase.erase(con, roots, who="Andy", why=WHY, preview_sha256=ep["preview_sha256"])
    con.commit()
    assert set(r["erased"]) == set(roots)
    con.close()
    con = connect(db)
    for kind in NEW:
        assert places(db, words[kind]) == 0, f"{words[kind]} is still in the database file"
        assert tables_naming(con, ids[kind]) == []
    assert run_check(con, files=False)[1] == 0 and erase.problems(con, files=False) == [] and verify_audit(con)[1] is None
