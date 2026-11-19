"""Part PD: taking a cost (and the paper it rests on) out of view, bringing it back, and erasing it for good, end to end with real
rows made by the costs module. P0 built the registry; this proves it for this table. Made-up data only."""
import json

import pytest

from arepo import erase, hidden, search
from arepo.check import run_check
from arepo.db import ArepoError, connect, verify_audit
from arepo.movein import move_in
from arepo.tables import costs
from erase_helpers import WHY, blanked_lines, erase_now, hide, places, tables_naming

WORDS = "Zqerasedwords"


@pytest.fixture
def con(lanes_db):
    c = connect(lanes_db)
    move_in(c, who="Andy")
    c.commit()
    return c


def add(con, **over):
    kw = dict(direction="paid by us", category="filing fee", description=f"Zqcost plain fee", amount="125.00", incurred_on="2025-03-02",
              proof_doc="DOC0002", who="Hermes")
    kw.update(over)
    return costs.add_cost(con, **kw)


def seed(con):
    """Costs resting on DOC0003 (by proof, and by the page of a ruling) and costs resting elsewhere."""
    ids = {
        "on_doc": add(con, proof_doc="DOC0003", proof_stamp="SMP000004", description=f"Zqcost on doc three {WORDS}", amount="40.00", links=["FR1"]),
        "by_ruling": add(con, direction="claimed from other side", status="allowed", allowed="10.00", ruling_stamp="SMP000004", amount="60.00",
                         description=f"Zqcost ruled on page four {WORDS}"),
        "other": add(con, amount="5.00", description="Zqcost elsewhere"),
        "other_claimed": add(con, direction="claimed from other side", amount="7.00", description="Zqcost claimed elsewhere"),
    }
    con.commit()
    return ids


def totals(con):
    t = costs.totals(con)
    return {c["currency"]: c["net_cents"] for c in t["paid_by_us"]}, {c["currency"]: c["claimed_cents"] for c in t["claimed_from_other_side"]}


def test_taking_the_proof_document_out_takes_the_rows_resting_on_it_with_it_totals_and_search_follow_and_bringing_it_back_restores_them(con):
    ids = seed(con)
    assert totals(con) == ({"USD": 4500}, {"USD": 6700})
    before_list = [r["cost_id"] for r in costs.list_costs(con)["rows"]]
    p = hidden.preview(con, ["DOC0003"])
    went = {i["id"] for i in p["items"] if i.get("with") == "DOC0003"}
    assert went == {ids["on_doc"], ids["by_ruling"]}                      # by proof and by the page of a ruling
    assert "Zqcost" not in json.dumps(p) and WORDS not in json.dumps(p)   # ids and kinds only
    hidden.take_out(con, ["DOC0003"], who="Andy", why="out of view", preview_sha256=p["preview_sha256"])
    con.commit()
    rest = [r["cost_id"] for r in costs.list_costs(con)["rows"]]
    assert rest == [ids["other"], ids["other_claimed"]]
    t = costs.totals(con)
    assert sum(r["count"] for r in t["by_status"]) == 2 and t["paid_by_us"][0]["net_cents"] == 500 and t["claimed_from_other_side"][0]["claimed_cents"] == 700
    assert costs.counts(con) == {"rows": 2, "paid": 1, "claimed_open": 1}
    assert search.search(con, WORDS) == [] and [h["id"] for h in search.search(con, '"Zqcost elsewhere"')] == [ids["other"]]
    for hid in went:
        with pytest.raises(ArepoError, match="taken out"):
            costs.open_cost(con, hid)
        with pytest.raises(ArepoError, match="taken out"):
            costs.update_cost(con, hid, who="Hermes", why="x", category="copying")
        con.rollback()
    assert run_check(con, files=False)[1] == 0
    out = hidden.bring_back(con, "DOC0003", who="Andy", why="back")
    con.commit()
    assert set(out["brought_back_with"]) == went
    assert [r["cost_id"] for r in costs.list_costs(con)["rows"]] == before_list
    assert totals(con) == ({"USD": 4500}, {"USD": 6700})
    assert {h["id"] for h in search.search(con, WORDS)} == went
    assert costs.open_cost(con, ids["on_doc"])["amount"] == "40.00" and run_check(con, files=False)[1] == 0


def test_taking_a_cost_out_on_its_own_leaves_its_document_and_the_other_costs(con):
    ids = seed(con)
    hide(con, ids["on_doc"])
    con.commit()
    assert not hidden.is_hidden(con, "DOC0003") and not hidden.is_hidden(con, ids["by_ruling"])
    assert [r["cost_id"] for r in costs.list_costs(con)["rows"]] == [ids["by_ruling"], ids["other"], ids["other_claimed"]]
    assert search.search(con, "Zqcost on doc three") == []
    assert run_check(con, files=False)[1] == 0
    hidden.bring_back(con, ids["on_doc"], who="Andy", why="back")
    con.commit()
    assert costs.open_cost(con, ids["on_doc"])["proof_doc"] == "DOC0003"


def test_a_cost_taken_out_alone_stays_out_when_its_document_comes_back(con):
    ids = seed(con)
    hide(con, ids["on_doc"])
    hide(con, "DOC0003")
    con.commit()
    hidden.bring_back(con, "DOC0003", who="Andy", why="back")
    con.commit()
    assert hidden.is_hidden(con, ids["on_doc"]) and not hidden.is_hidden(con, ids["by_ruling"])


def test_the_paper_of_a_cost_cannot_be_erased_until_the_cost_is_named_and_then_both_go_the_others_stay(con):
    ids = seed(con)
    hide(con, "DOC0003")
    con.commit()
    p = erase.preview(con, ["DOC0003"])
    assert {b["id"] for b in p["blocked_by"]} == {ids["on_doc"], ids["by_ruling"]}
    with pytest.raises(ArepoError, match="can't be erased yet"):
        erase.erase(con, ["DOC0003"], who="Andy", why=WHY, preview_sha256=p["preview_sha256"])
    con.rollback()
    every = ["DOC0003", ids["on_doc"], ids["by_ruling"]]
    p = erase.preview(con, every)
    assert p["blocked_by"] == []
    assert WORDS not in json.dumps(p)
    out = erase.erase(con, every, who="Andy", why=WHY, preview_sha256=p["preview_sha256"])
    con.commit()
    assert set(out["erased"]) == set(every)
    assert [r["cost_id"] for r in costs.list_costs(con)["rows"]] == [ids["other"], ids["other_claimed"]]
    assert totals(con) == ({"USD": 500}, {"USD": 700}) and costs.counts(con) == {"rows": 2, "paid": 1, "claimed_open": 1}
    assert con.execute("SELECT count(*) FROM cost_versions").fetchone()[0] == 2
    assert tables_naming(con, "DOC0003") == [] and tables_naming(con, ids["on_doc"]) == [] and tables_naming(con, "SMP000004") == []
    assert places(con.execute("PRAGMA database_list").fetchone()[2], WORDS) == 0                 # not in the file's bytes, nor in the log
    assert all(WORDS not in a["detail_json"] for a in con.execute("SELECT * FROM audit"))
    assert len(blanked_lines(con)) >= 3                                                           # their add lines are blanked, the chain kept
    assert verify_audit(con)[1] is None and erase.problems(con) == [] and run_check(con, files=False)[1] == 0
    assert search.search(con, WORDS) == []
    assert add(con) == "CT5"                                                                       # the erased numbers are never given again


def test_a_cost_erased_on_its_own_leaves_its_document_and_nothing_of_itself(con):
    ids = seed(con)
    erase_now(con, ids["on_doc"])
    con.commit()
    assert con.execute("SELECT count(*) FROM documents WHERE doc_id = 'DOC0003'").fetchone()[0] == 1
    assert con.execute("SELECT count(*) FROM costs WHERE cost_id = ?", (ids["on_doc"],)).fetchone()[0] == 0
    assert con.execute("SELECT count(*) FROM cost_versions WHERE cost_id = ?", (ids["on_doc"],)).fetchone()[0] == 0
    assert con.execute("SELECT count(*) FROM lane_links WHERE from_id = ?", (ids["on_doc"],)).fetchone()[0] == 0
    assert places(con.execute("PRAGMA database_list").fetchone()[2], "Zqcost on doc three") == 0
    assert tables_naming(con, ids["on_doc"]) == []
    assert verify_audit(con)[1] is None and erase.problems(con) == [] and run_check(con, files=False)[1] == 0
    assert [r["cost_id"] for r in costs.list_costs(con)["rows"]] == [ids["by_ruling"], ids["other"], ids["other_claimed"]]


def test_a_cost_that_named_a_paper_only_in_an_earlier_version_does_not_stop_that_paper_being_erased(con):
    """P4 of the review: entered with proof DOC0003, corrected to DOC0002. The paper goes; the cost, which no longer rests on it, stays."""
    cid = add(con, proof_doc="DOC0003", proof_stamp="SMP000004", description="Zqcost corrected later")
    costs.update_cost(con, cid, who="Hermes", why="wrong paper", proof_doc="DOC0002", proof_stamp="")
    con.commit()
    p = hidden.preview(con, ["DOC0003"])
    assert cid not in {i["id"] for i in p["items"]}
    erase_now(con, "DOC0003")
    con.commit()
    assert costs.open_cost(con, cid)["proof_doc"] == "DOC0002"
    assert erase.problems(con) == [] and run_check(con, files=False)[1] == 0 and verify_audit(con)[1] is None


def test_a_cost_whose_ruling_page_is_corrected_is_not_held_by_the_old_ruling_page(con):
    cid = add(con, direction="claimed from other side", status="allowed", allowed="10.00", ruling_stamp="SMP000004", description="Zqcost ruling moved")
    costs.update_cost(con, cid, who="Hermes", why="wrong page", ruling_stamp="SMP000003")
    con.commit()
    erase_now(con, "DOC0003")
    con.commit()
    assert costs.open_cost(con, cid)["ruling_stamp"] == "SMP000003"
    assert erase.problems(con) == [] and run_check(con, files=False)[1] == 0


def test_the_whole_round_trip_leaves_the_record_clean_with_every_version_proved(con):
    ids = seed(con)
    costs.update_cost(con, ids["other"], who="Hermes", why="receipt differs", amount="5.50")
    costs.update_cost(con, ids["other_claimed"], who="Hermes", why="ruled", status="reduced", allowed="3.00", ruling_stamp="SMP000003")
    con.commit()
    text, blocking, summ = run_check(con, files=False)
    assert blocking == 0 and summ["tables"]["costs"]["rows"] == 4
    hide(con, "DOC0003")
    con.commit()
    erase.erase(con, ["DOC0003", ids["on_doc"], ids["by_ruling"]], who="Andy", why=WHY,
                preview_sha256=erase.preview(con, ["DOC0003", ids["on_doc"], ids["by_ruling"]])["preview_sha256"])
    con.commit()
    text, blocking, summ = run_check(con, files=False)
    assert blocking == 0 and "✗" not in text
    assert totals(con) == ({"USD": 550}, {"USD": 700}) and costs.totals(con)["claimed_from_other_side"][0]["allowed_cents"] == 300
