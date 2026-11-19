"""Part PD of the four tables: the COSTS ledger (record format 12). Made-up data only.

What he has paid plus what is claimed from the other side, each tied to proof in the record. Amounts are whole cents read by
Decimal (never a float); direction and status agree; 'allowed' and 'reduced' need the page of the ruling; totals are worked out when
asked and never stored; a bulk add is all or none; the automatic summaries (check, session start, progress) give counts only and
no amount; search never holds money."""
import json
import re
from decimal import Decimal

import pytest

from arepo import erase, hidden, lanes, search
from arepo.check import run_check
from arepo.db import ArepoError, connect, verify_audit
from arepo.movein import move_in
from arepo.tables import costs
from conftest import force

# DOC0001 (SMP000001-2), DOC0002 (SMP000003), DOC0003 (SMP000004), DOC0004 (SMP000005-6) are in the record in the made-up case.


@pytest.fixture
def con(lanes_db):
    c = connect(lanes_db)
    move_in(c, who="Andy")
    c.commit()
    return c


def add(con, **over):
    kw = dict(direction="paid by us", category="filing fee", description="Zqcost filing fee for the motion", amount="125.00",
              incurred_on="2025-03-02", proof_doc="DOC0002", who="Hermes")
    kw.update(over)
    return costs.add_cost(con, **kw)


def row(con, cid):
    return con.execute("SELECT * FROM costs WHERE cost_id = ?", (cid,)).fetchone()


def snapshot(con):
    return (con.execute("SELECT count(*) FROM costs").fetchone()[0], con.execute("SELECT count(*) FROM cost_versions").fetchone()[0],
            con.execute("SELECT count(*) FROM audit").fetchone()[0], con.execute("SELECT count(*) FROM search_index WHERE kind = 'cost'").fetchone()[0],
            con.execute("SELECT count(*) FROM lane_links").fetchone()[0])


# ------------------------------------------------------------------------------------------------------- the module
def test_the_module_has_the_interface_every_table_module_has_and_writes_no_clock():
    import inspect
    assert costs.LANE is lanes.COST
    for fn in ("problems", "counts", "moved", "workbench", "register_tools", "add_parsers", "open_one", "parse_amount", "money", "add_cost",
               "add_costs", "update_cost", "open_cost", "list_costs", "totals"):
        assert callable(getattr(costs, fn)), fn
    src = inspect.getsource(costs)
    assert "INSERT INTO clocks" not in src and "propose" not in src.lower() and "proposals" not in src      # a cost never makes a clock or a proposal


# ------------------------------------------------------------------------------------------------------- amounts
@pytest.mark.parametrize("given, cents", [("125.00", 12500), ("125", 12500), ("0.05", 5), ("0", 0), ("0.00", 0), ("12.5", 1250), (" 125.00 ", 12500),
                                          ("$125.00", 12500), ("1,250.50", 125050), ("1250.50", 125050), ("999999999999.99", 99999999999999),
                                          (Decimal("12.5"), 1250), (Decimal("7"), 700), (Decimal("1E+2"), 10000)])
def test_an_amount_is_read_as_whole_cents_by_decimal(given, cents):
    assert costs.parse_amount(given) == cents and type(costs.parse_amount(given)) is int


@pytest.mark.parametrize("bad", [125.0, 0.1, 12.5, float("nan"), float("inf"), 125, 0, True, False, None, "", "  ", "125.001", "125.000", "0.005",
                                 "-5.00", "-0.01", "+5.00", "1e3", "1E3", "NaN", "Infinity", "12.3.4", "abc", "12abc", ".50", "125.", "1,25.00", "1,2345.00",
                                 "12 50", "1000000000000.00", "99999999999999999999", Decimal("12.345"), Decimal("-1"), Decimal("NaN"), Decimal("Infinity"),
                                 ["125.00"], {"a": 1}])
def test_a_float_a_bare_number_a_third_decimal_place_or_anything_unclear_is_refused(bad):
    with pytest.raises(ArepoError) as e:
        costs.parse_amount(bad)
    assert "amount" in str(e.value).lower()


def test_the_refusal_for_a_float_says_to_give_the_amount_as_text():
    with pytest.raises(ArepoError, match="text, like '125.00'"):
        costs.parse_amount(125.5)
    with pytest.raises(ArepoError, match="two places"):
        costs.parse_amount("1.234")


@pytest.mark.parametrize("cents, text", [(0, "0.00"), (5, "0.05"), (100, "1.00"), (12500, "125.00"), (99999999999999, "999999999999.99"), (123456789, "1234567.89")])
def test_money_writes_cents_back_as_dollars_exactly(cents, text):
    assert costs.money(cents) == text and costs.parse_amount(text) == cents


# ------------------------------------------------------------------------------------------------------- adding a row
def test_a_cost_is_added_as_version_one_with_its_cents_logged_with_its_fingerprint_and_found_in_search_without_its_money(con):
    cid = add(con, amount="9,876.54", payee="Zqpayee Process Servers", proof_stamp="SMP000003")
    assert cid == "CT1"
    r = row(con, cid)
    assert (r["direction"], r["status"], r["amount_cents"], r["currency"], r["version"], r["changed_by"]) == ("paid by us", "paid", 987654, "USD", 1, "Hermes")
    assert type(r["amount_cents"]) is int and r["proof_doc"] == "DOC0002" and r["proof_stamp"] == "SMP000003"
    log = [dict(a) for a in con.execute("SELECT * FROM audit WHERE object_id = 'CT1'")]
    assert [a["action"] for a in log] == ["cost-add"]
    assert json.loads(log[0]["detail_json"])["sha256"] == lanes.version_sha(lanes.COST, r)
    assert "987654" not in log[0]["detail_json"] and "9876" not in log[0]["detail_json"]            # the log line holds a fingerprint, not the money
    assert [h["id"] for h in search.search(con, "Zqcost")] == ["CT1"] and [h["id"] for h in search.search(con, "Zqpayee")] == ["CT1"]
    for money in ("9876.54", "9,876.54", "987654", "9876"):
        assert search.search(con, money) == [], money
    assert run_check(con, files=False)[1] == 0 and verify_audit(con)[1] is None


def test_a_claimed_cost_defaults_to_claimed_and_a_paid_one_to_paid(con):
    assert row(con, add(con))["status"] == "paid"
    assert row(con, add(con, direction="claimed from other side"))["status"] == "claimed"


def test_numbers_run_on_from_CT1(con):
    assert [add(con), add(con), add(con)] == ["CT1", "CT2", "CT3"]


@pytest.mark.parametrize("over, word", [
    ({"proof_doc": None}, "proof"), ({"proof_doc": ""}, "proof"), ({"proof_doc": "   "}, "proof"), ({"proof_doc": "DOC9999"}, "DOC9999"),
    ({"proof_doc": "SMP000003"}, "document"), ({"proof_doc": "F0001"}, "document"), ({"proof_doc": "N1"}, "document"),
    ({"category": ""}, "category"), ({"description": " "}, "description"), ({"who": ""}, "who"),
    ({"incurred_on": ""}, "incurred_on"), ({"incurred_on": "2025-02-30"}, "real calendar day"), ({"incurred_on": "3 March"}, "YYYY-MM-DD"),
    ({"paid_on": "2025-13-01"}, "real calendar day"), ({"currency": "dollars"}, "currency"), ({"currency": "usd1"}, "currency"),
    ({"direction": "paid"}, "direction"), ({"direction": ""}, "direction"), ({"status": "settled"}, "status"),
    ({"amount": 125.0}, "amount"), ({"amount": "125.001"}, "two places"), ({"status": "withdrawn"}, "withdrawn"),
])
def test_a_cost_missing_its_proof_or_with_a_bad_word_date_or_amount_is_refused_and_nothing_is_written(con, over, word):
    before = snapshot(con)
    with pytest.raises(ArepoError) as e:
        add(con, **over)
    assert word.lower() in str(e.value).lower()
    con.rollback()
    assert snapshot(con) == before


def test_the_proof_must_be_a_document_in_the_record_not_one_in_the_tray_and_not_one_taken_out_of_view(con):
    force(con, "UPDATE documents SET status = 'received' WHERE doc_id = 'DOC0004'")
    with pytest.raises(ArepoError, match="tray|not in the record|not yet"):
        add(con, proof_doc="DOC0004")
    hidden_doc = "DOC0003"
    from erase_helpers import hide
    hide(con, hidden_doc)
    con.commit()
    with pytest.raises(ArepoError, match="out of view"):
        add(con, proof_doc=hidden_doc)
    con.rollback()
    assert con.execute("SELECT count(*) FROM costs").fetchone()[0] == 0


def test_a_proof_page_belongs_to_the_proof_document(con):
    cid = add(con, proof_doc="DOC0001", proof_stamp="SMP000002")
    assert row(con, cid)["proof_stamp"] == "SMP000002"
    with pytest.raises(ArepoError, match="SMP000003.*DOC0001|isn't a page of DOC0001|not a page of DOC0001"):
        add(con, proof_doc="DOC0001", proof_stamp="SMP000003")          # a real page, of another document
    with pytest.raises(ArepoError, match="SMP999999"):
        add(con, proof_doc="DOC0001", proof_stamp="SMP999999")          # no such page
    with pytest.raises(ArepoError):
        add(con, proof_doc="DOC0001", proof_stamp="DOC0001")            # a document is not a page
    with pytest.raises(ArepoError):
        add(con, proof_doc="DOC0001", proof_stamp="S6.13")


# ------------------------------------------------------------------------------------------------------- direction and status
@pytest.mark.parametrize("direction, status", [("paid by us", "claimed"), ("paid by us", "allowed"), ("paid by us", "reduced"), ("paid by us", "disallowed"),
                                               ("paid by us", "recovered"), ("paid by us", "withdrawn"),
                                               ("claimed from other side", "paid"), ("claimed from other side", "refunded")])
def test_direction_and_status_must_agree(con, direction, status):
    with pytest.raises(ArepoError, match="status"):
        add(con, direction=direction, status=status, allowed="1.00", ruling_stamp="SMP000004")
    con.rollback()
    assert con.execute("SELECT count(*) FROM costs").fetchone()[0] == 0


def test_every_agreeing_pair_is_accepted(con):
    for st in ("paid", "refunded"):
        assert row(con, add(con, status=st))["status"] == st
    assert row(con, add(con, direction="claimed from other side", status="claimed"))["status"] == "claimed"
    assert row(con, add(con, direction="claimed from other side", status="disallowed"))["status"] == "disallowed"
    assert row(con, add(con, direction="claimed from other side", status="recovered"))["status"] == "recovered"
    assert row(con, add(con, direction="claimed from other side", status="allowed", allowed="125.00", ruling_stamp="SMP000004"))["status"] == "allowed"


def test_a_change_of_direction_alone_is_refused_when_the_status_no_longer_fits(con):
    cid = add(con)
    with pytest.raises(ArepoError, match="status"):
        costs.update_cost(con, cid, who="Hermes", why="it was claimed, not paid", direction="claimed from other side")
    con.rollback()
    assert row(con, cid)["version"] == 1
    costs.update_cost(con, cid, who="Hermes", why="it was claimed, not paid", direction="claimed from other side", status="claimed")
    assert (row(con, cid)["direction"], row(con, cid)["status"], row(con, cid)["version"]) == ("claimed from other side", "claimed", 2)


# ------------------------------------------------------------------------------------------------------- allowed needs a ruling page
def test_allowed_needs_the_amount_allowed_and_the_page_of_the_ruling(con):
    kw = dict(direction="claimed from other side", status="allowed")
    for bad, word in ((dict(), "allowed"), (dict(allowed="100.00"), "ruling"), (dict(ruling_stamp="SMP000004"), "allowed"),
                      (dict(allowed="100.00", ruling_stamp="SMP999999"), "SMP999999"),
                      (dict(allowed="100.00", ruling_stamp="DOC0003"), "page"),
                      (dict(allowed="125.01", ruling_stamp="SMP000004"), "more than"),
                      (dict(allowed="1.001", ruling_stamp="SMP000004"), "two places"), (dict(allowed=1.5, ruling_stamp="SMP000004"), "amount")):
        with pytest.raises(ArepoError) as e:
            add(con, **kw, **bad)
        con.rollback()
        assert word in str(e.value), (bad, str(e.value))
    assert con.execute("SELECT count(*) FROM costs").fetchone()[0] == 0
    cid = add(con, **kw, allowed="100.00", ruling_stamp="SMP000004")
    assert (row(con, cid)["allowed_cents"], row(con, cid)["ruling_stamp"]) == (10000, "SMP000004")


def test_the_ruling_page_must_be_in_a_document_that_is_in_the_record(con):
    force(con, "UPDATE documents SET status = 'received' WHERE doc_id = 'DOC0004'")
    with pytest.raises(ArepoError, match="tray|not in the record|not yet"):
        add(con, direction="claimed from other side", status="allowed", allowed="1.00", ruling_stamp="SMP000005")


def test_reduced_needs_less_than_the_amount_claimed_and_a_ruling_page(con):
    kw = dict(direction="claimed from other side", status="reduced", ruling_stamp="SMP000004")
    for bad in ("125.00", "125.01"):
        with pytest.raises(ArepoError, match="less than"):
            add(con, **kw, allowed=bad)
        con.rollback()
    with pytest.raises(ArepoError, match="ruling"):
        add(con, direction="claimed from other side", status="reduced", allowed="50.00")
    con.rollback()
    assert row(con, add(con, **kw, allowed="0.00"))["allowed_cents"] == 0           # reduced to nothing is still a ruling
    assert row(con, add(con, **kw, allowed="124.99"))["allowed_cents"] == 12499


@pytest.mark.parametrize("status", ["claimed", "disallowed"])
def test_an_allowed_amount_is_refused_where_nothing_was_allowed(con, status):
    with pytest.raises(ArepoError, match="allowed"):
        add(con, direction="claimed from other side", status=status, allowed="1.00", ruling_stamp="SMP000004")


def test_a_paid_cost_has_no_allowed_amount(con):
    with pytest.raises(ArepoError, match="allowed"):
        add(con, allowed="1.00", ruling_stamp="SMP000004")


def test_a_row_is_moved_to_allowed_only_with_its_amount_and_page_in_the_same_change(con):
    cid = add(con, direction="claimed from other side")
    with pytest.raises(ArepoError, match="allowed|ruling"):
        costs.update_cost(con, cid, who="Hermes", why="the court ruled", status="allowed")
    con.rollback()
    with pytest.raises(ArepoError, match="ruling"):
        costs.update_cost(con, cid, who="Hermes", why="the court ruled", status="allowed", allowed="100.00")
    con.rollback()
    assert row(con, cid)["version"] == 1
    costs.update_cost(con, cid, who="Hermes", why="the court ruled", status="allowed", allowed="100.00", ruling_stamp="SMP000004")
    assert (row(con, cid)["status"], row(con, cid)["allowed_cents"], row(con, cid)["version"]) == ("allowed", 10000, 2)
    # and out of it again: the allowed amount must be cleared by name, not left behind
    with pytest.raises(ArepoError, match="allowed"):
        costs.update_cost(con, cid, who="Hermes", why="set aside on appeal", status="claimed")
    con.rollback()
    costs.update_cost(con, cid, who="Hermes", why="set aside on appeal", status="claimed", allowed="", ruling_stamp="")
    assert (row(con, cid)["status"], row(con, cid)["allowed_cents"], row(con, cid)["ruling_stamp"]) == ("claimed", None, None)


def test_the_amount_cannot_drop_below_what_was_allowed(con):
    cid = add(con, direction="claimed from other side", status="allowed", allowed="125.00", ruling_stamp="SMP000004")
    with pytest.raises(ArepoError, match="more than"):
        costs.update_cost(con, cid, who="Hermes", why="typo", amount="100.00")


# ------------------------------------------------------------------------------------------------------- totals
def test_totals_are_exact_sums_of_cents_and_a_float_sum_would_not_be(con):
    for a in ("0.10", "0.20", "0.30"):
        add(con, amount=a)
    assert 0.1 + 0.2 + 0.3 != 0.6                                          # why floats are refused
    t = costs.totals(con)
    paid = [r for r in t["by_status"] if (r["direction"], r["status"]) == ("paid by us", "paid")]
    assert len(paid) == 1 and (paid[0]["count"], paid[0]["amount_cents"], paid[0]["amount"], paid[0]["currency"]) == (3, 60, "0.60", "USD")
    assert t["paid_by_us"] == [{"currency": "USD", "paid_cents": 60, "paid": "0.60", "refunded_cents": 0, "refunded": "0.00", "net_cents": 60, "net": "0.60"}]


def test_a_hundred_cents_added_one_hundred_times_is_exactly_that_and_very_large_amounts_stay_exact(con):
    costs.add_costs(con, [dict(direction="paid by us", category="copying", description=f"Zqcopy {i}", amount="0.01", incurred_on="2025-03-02",
                               proof_doc="DOC0002") for i in range(100)], who="Hermes")
    assert costs.totals(con)["paid_by_us"][0]["net"] == "1.00"
    for _ in range(3):
        add(con, amount="999999999999.99")
    t = costs.totals(con)["paid_by_us"][0]
    assert t["paid_cents"] == 3 * 99999999999999 + 100 == 300000000000097 and t["paid"] == "3000000000000.97" and t["net"] == "3000000000000.97"


def test_totals_by_direction_status_and_currency_never_mix_currencies_and_leave_out_withdrawn_and_hidden(con):
    add(con, amount="100.00")                                                       # paid
    add(con, amount="40.00", status="refunded")                                   # refunded
    add(con, amount="10.00", currency="EUR")                                      # another currency stays apart
    add(con, direction="claimed from other side", amount="200.00")                # claimed
    add(con, direction="claimed from other side", amount="300.00", status="allowed", allowed="300.00", ruling_stamp="SMP000004")
    add(con, direction="claimed from other side", amount="50.00", status="reduced", allowed="20.00", ruling_stamp="SMP000004")
    add(con, direction="claimed from other side", amount="7.00", status="disallowed")
    c = add(con, direction="claimed from other side", amount="999.00")
    costs.update_cost(con, c, who="Andy", why="claimed in error", status="withdrawn", ticked=True)
    gone = add(con, amount="1000.00")
    from erase_helpers import hide
    hide(con, gone)
    con.commit()
    t = costs.totals(con)
    by = {(r["direction"], r["status"], r["currency"]): r for r in t["by_status"]}
    assert by[("paid by us", "paid", "USD")]["amount_cents"] == 10000 and by[("paid by us", "paid", "EUR")]["amount_cents"] == 1000
    assert by[("paid by us", "refunded", "USD")]["amount_cents"] == 4000
    assert by[("claimed from other side", "allowed", "USD")]["allowed_cents"] == 30000
    assert by[("claimed from other side", "reduced", "USD")]["amount_cents"] == 5000 and by[("claimed from other side", "reduced", "USD")]["allowed_cents"] == 2000
    assert by[("claimed from other side", "withdrawn", "USD")]["amount_cents"] == 99900
    assert ("paid by us", "paid", "USD") in by and sum(r["count"] for r in t["by_status"]) == 8          # the hidden one is not in it
    net = {r["currency"]: r for r in t["paid_by_us"]}
    assert net["USD"]["net_cents"] == 6000 and net["EUR"]["net_cents"] == 1000
    cl = {r["currency"]: r for r in t["claimed_from_other_side"]}
    assert cl["USD"]["claimed_cents"] == 20000 + 30000 + 5000 + 700            # everything claimed but what was withdrawn
    assert cl["USD"]["allowed_cents"] == 30000 + 2000 and cl["USD"]["still_claimed_cents"] == 20000


def test_totals_follow_the_filter_and_are_never_stored(con):
    cid = add(con, amount="10.00")
    add(con, direction="claimed from other side", amount="5.00")
    assert {r["direction"] for r in costs.totals(con, direction="paid by us")["by_status"]} == {"paid by us"}
    assert {r["status"] for r in costs.totals(con, status="claimed")["by_status"]} == {"claimed"}
    # nothing is stored twice: the table holds exactly the lane's columns, and a change shows in the next total with no step between
    assert [r[1] for r in con.execute("PRAGMA table_info(costs)")] == ["cost_id", *lanes.COST.fields, "version", "changed_at", "changed_by", "why"]
    assert not [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE name LIKE '%total%' OR name LIKE '%cost%sum%'")]
    costs.update_cost(con, cid, who="Hermes", why="the invoice was for more", amount="12.34")
    assert costs.totals(con, direction="paid by us")["paid_by_us"][0]["net"] == "12.34"


def test_an_empty_ledger_has_empty_totals(con):
    t = costs.totals(con)
    assert t["by_status"] == [] and t["paid_by_us"] == [] and t["claimed_from_other_side"] == []
    assert costs.list_costs(con)["rows"] == []


# ------------------------------------------------------------------------------------------------------- bulk
def _batch(n, **over):
    return [dict(direction="paid by us", category="service", description=f"Zqbulk {i}", amount=f"{i + 1}.50", incurred_on="2025-03-02",
                 proof_doc="DOC0002", **over) for i in range(n)]


def test_a_bulk_add_writes_every_row_each_with_its_own_log_line_and_search_entry(con):
    ids = costs.add_costs(con, _batch(5), who="Hermes")
    assert ids == ["CT1", "CT2", "CT3", "CT4", "CT5"]
    assert [r["amount_cents"] for r in con.execute("SELECT amount_cents FROM costs ORDER BY rowid")] == [150, 250, 350, 450, 550]
    assert con.execute("SELECT count(*) FROM audit WHERE action = 'cost-add'").fetchone()[0] == 5
    assert len(search.search(con, "Zqbulk")) == 5 and run_check(con, files=False)[1] == 0


@pytest.mark.parametrize("which, over", [(0, {"amount": "1.234"}), (2, {"proof_doc": "DOC9999"}), (4, {"direction": "paid by us", "status": "allowed"}),
                                         (3, {"proof_doc": None}), (1, {"incurred_on": "nope"}), (4, {"amount": 9.5})])
def test_one_bad_row_in_a_bulk_add_stops_all_of_it_and_says_which(con, which, over):
    rows = _batch(5)
    rows[which].update(over)
    before = snapshot(con)
    with pytest.raises(ArepoError, match=rf"(?i)row {which + 1}\b") as e:
        costs.add_costs(con, rows, who="Hermes")
    assert "nothing was" in str(e.value).lower()
    assert not con.in_transaction and snapshot(con) == before
    assert add(con) == "CT1"                                                    # not even a number was used


def test_a_bulk_add_that_fails_midway_in_the_database_leaves_nothing(con, monkeypatch):
    real, seen = lanes.insert, []

    def flaky(*a, **k):
        seen.append(1)
        if len(seen) == 3:
            raise RuntimeError("disk trouble")
        return real(*a, **k)
    monkeypatch.setattr(lanes, "insert", flaky)
    before = snapshot(con)
    with pytest.raises(RuntimeError):
        costs.add_costs(con, _batch(5), who="Hermes")
    assert not con.in_transaction and snapshot(con) == before


def test_a_bulk_add_is_at_most_a_hundred_rows_and_not_empty_and_each_row_a_mapping(con):
    with pytest.raises(ArepoError, match="101.*100|more than 100"):
        costs.add_costs(con, _batch(101), who="Hermes")
    assert costs.add_costs(con, _batch(100), who="Hermes")[-1] == "CT100"
    for bad in ([], None, "CT1", ["x"], [None]):
        with pytest.raises(ArepoError):
            costs.add_costs(con, bad, who="Hermes")
    with pytest.raises(ArepoError, match="who"):
        costs.add_costs(con, _batch(1), who="")
    with pytest.raises(ArepoError, match="(?i)row 1"):
        costs.add_costs(con, [dict(_batch(1)[0], surprise="x")], who="Hermes")      # an unknown column is not ignored
    assert con.execute("SELECT count(*) FROM costs").fetchone()[0] == 100


def test_a_bulk_add_can_carry_links_and_claimed_rows_with_rulings(con):
    rows = _batch(2)
    rows[0]["links"] = ["FR1"]
    rows[1].update(direction="claimed from other side", status="reduced", allowed="0.50", ruling_stamp="SMP000004")
    ids = costs.add_costs(con, rows, who="Hermes")
    assert [r[0] for r in con.execute("SELECT target_id FROM lane_links WHERE from_id = ?", (ids[0],))] == ["FR1"]
    assert row(con, ids[1])["allowed_cents"] == 50 and run_check(con, files=False)[1] == 0


# ------------------------------------------------------------------------------------------------------- changing a row
def test_a_change_adds_a_version_keeps_every_earlier_one_and_logs_its_fingerprint(con):
    cid = add(con, amount="125.00")
    assert costs.update_cost(con, cid, who="Hermes", why="the receipt says 130", amount="130.00", description="Zqcost filing fee, corrected")["version"] == 2
    assert row(con, cid)["amount_cents"] == 13000
    vs = [dict(v) for v in con.execute("SELECT * FROM cost_versions WHERE cost_id = ? ORDER BY version", (cid,))]
    assert [(v["version"], v["amount_cents"]) for v in vs] == [(1, 12500), (2, 13000)] and vs[1]["why"] == "the receipt says 130"
    logs = [json.loads(a[0]) for a in con.execute("SELECT detail_json FROM audit WHERE object_id = ? AND action = 'cost-edit'", (cid,))]
    assert len(logs) == 1 and logs[0]["sha256"] == lanes.version_sha(lanes.COST, row(con, cid)) and "13000" not in json.dumps(logs)
    assert [h["id"] for h in search.search(con, "corrected")] == [cid]                  # search follows the change
    assert run_check(con, files=False)[1] == 0


def test_a_change_needs_who_why_and_something_to_change_and_the_proof_cannot_be_cleared(con):
    cid = add(con)
    for kw, word in ((dict(who="", why="x", category="copying"), "who"), (dict(who="Hermes", why="", category="copying"), "why"),
                     (dict(who="Hermes", why="nothing"), "nothing to change"), (dict(who="Hermes", why="same", category="filing fee"), "nothing to change"),
                     (dict(who="Hermes", why="no proof", proof_doc=""), "proof"), (dict(who="Hermes", why="x", proof_doc="DOC9999"), "DOC9999"),
                     (dict(who="Hermes", why="x", amount=0.5), "amount"), (dict(who="Hermes", why="x", incurred_on="soon"), "YYYY-MM-DD")):
        with pytest.raises(ArepoError) as e:
            costs.update_cost(con, cid, **kw)
        con.rollback()
        assert word.lower() in str(e.value).lower(), (kw, str(e.value))
    assert row(con, cid)["version"] == 1
    with pytest.raises(ArepoError, match="There's no cost CT99"):
        costs.update_cost(con, "CT99", who="Hermes", why="x", category="copying")


def test_a_row_can_be_corrected_to_another_document_and_a_stamp_cleared_by_an_empty_string(con):
    cid = add(con, proof_doc="DOC0001", proof_stamp="SMP000001", payee="Zqpayee")
    with pytest.raises(ArepoError, match="not a page of DOC0004|isn't a page of DOC0004"):
        costs.update_cost(con, cid, who="Hermes", why="wrong paper", proof_doc="DOC0004")      # the old stamp isn't a page of the new paper
    con.rollback()
    costs.update_cost(con, cid, who="Hermes", why="wrong paper", proof_doc="DOC0004", proof_stamp="SMP000005", payee="")
    assert (row(con, cid)["proof_doc"], row(con, cid)["proof_stamp"], row(con, cid)["payee"]) == ("DOC0004", "SMP000005", None)
    assert search.search(con, "Zqpayee") == []
    costs.update_cost(con, cid, who="Hermes", why="no stamp needed", proof_stamp="")
    assert row(con, cid)["proof_stamp"] is None


def test_withdrawing_takes_a_cost_out_of_play_so_it_is_his_call_and_only_the_command_line_does_it(con):
    cid = add(con, direction="claimed from other side")
    with pytest.raises(ArepoError) as e:
        costs.update_cost(con, cid, who="Hermes", why="claimed twice", status="withdrawn")
    assert "nothing leaves his sight" in str(e.value).lower() and f"arepo cost-edit {cid} --status withdrawn" in str(e.value)
    con.rollback()
    assert row(con, cid)["status"] == "claimed"
    costs.update_cost(con, cid, who="Andy", why="claimed twice", status="withdrawn", ticked=True)
    assert row(con, cid)["status"] == "withdrawn"
    costs.update_cost(con, cid, who="Hermes", why="it stands after all", status="claimed")          # bringing it back into play needs no yes
    assert row(con, cid)["status"] == "claimed"
    with pytest.raises(ArepoError, match="withdrawn"):
        add(con, direction="claimed from other side", status="withdrawn")                              # nor can a new one start out of play


# ------------------------------------------------------------------------------------------------------- links
def test_a_cost_can_be_linked_to_what_it_relates_to_and_the_links_are_logged_and_checked(con):
    cid = add(con, links=["FR1"])
    assert [r[0] for r in con.execute("SELECT target_id FROM lane_links WHERE from_id = ?", (cid,))] == ["FR1"]
    assert [json.loads(a[0]) for a in con.execute("SELECT detail_json FROM audit WHERE action = 'cost-link' AND object_id = ?", (cid,))] == [{"targets": ["FR1"]}]
    r = costs.update_cost(con, cid, who="Hermes", why="also this", add_links=["N1", "FR1"])
    assert r["links_added"] == ["N1"] and run_check(con, files=False)[1] == 0
    with pytest.raises(ArepoError, match="Can't link"):
        costs.update_cost(con, cid, who="Hermes", why="x", add_links=["ZZ99"])
    con.rollback()
    other = add(con)
    with pytest.raises(ArepoError, match="Can't link"):
        costs.update_cost(con, cid, who="Hermes", why="x", add_links=[other])
    con.rollback()
    assert row(con, cid)["version"] == 2 or row(con, cid)["version"] == 1
    # a link alone is a change that makes no new version
    only = costs.update_cost(con, cid, who="Hermes", why="another", add_links=["N2"])
    assert only["links_added"] == ["N2"] and only["version"] == row(con, cid)["version"]


# ------------------------------------------------------------------------------------------------------- reading
def test_a_row_opens_in_full_with_its_amount_as_text_its_proof_its_links_and_its_versions_and_says_it_is_not_a_fact(con):
    cid = add(con, amount="1,234.56", proof_doc="DOC0001", proof_stamp="SMP000002", links=["FR1"])
    costs.update_cost(con, cid, who="Hermes", why="corrected", amount="1,234.57")
    page = costs.open_cost(con, cid)
    assert (page["amount"], page["amount_cents"], page["currency"], page["proof_doc"], page["proof_stamp"]) == ("1234.57", 123457, "USD", "DOC0001", "SMP000002")
    assert page["proof"]["doc_id"] == "DOC0001" and page["proof"]["in_record"] is True and "not a fact" in page["note"].lower()
    assert [l["id"] for l in page["links"]] == ["FR1"] and [v["version"] for v in page["versions"]] == [1, 2]
    hist = costs.open_cost(con, cid, history=True)["versions"]
    assert [v["amount"] for v in hist] == ["1234.56", "1234.57"]
    assert costs.open_one(con, cid)["cost_id"] == cid
    with pytest.raises(ArepoError, match="There's no cost CT99"):
        costs.open_cost(con, "CT99")


def test_the_list_gives_rows_with_amounts_and_totals_over_every_row_that_matches(con):
    a = add(con, amount="10.00")
    b = add(con, direction="claimed from other side", amount="5.00")
    out = costs.list_costs(con)
    assert [r["cost_id"] for r in out["rows"]] == [a, b] and [r["amount"] for r in out["rows"]] == ["10.00", "5.00"]
    assert out["shown"] == {"direction": None, "status": "all"} and out["totals"]["paid_by_us"][0]["net"] == "10.00" and "not a fact" in out["note"].lower()
    assert [r["cost_id"] for r in costs.list_costs(con, direction="claimed from other side")["rows"]] == [b]
    assert [r["cost_id"] for r in costs.list_costs(con, status="paid")["rows"]] == [a]
    for bad in (dict(direction="nope"), dict(status="nope")):
        with pytest.raises(ArepoError):
            costs.list_costs(con, **bad)


def test_rows_come_in_number_order_not_text_order(con):
    ids = [add(con) for _ in range(12)]
    assert [r["cost_id"] for r in costs.list_costs(con)["rows"]] == ids and ids[-1] == "CT12"


# ------------------------------------------------------------------------------------------------------- the checker
def test_the_checker_is_clean_on_good_rows_and_empty_on_none(con):
    assert costs.problems(con) == []
    add(con)
    add(con, direction="claimed from other side", status="allowed", allowed="125.00", ruling_stamp="SMP000004", proof_doc="DOC0001", proof_stamp="SMP000001")
    assert costs.problems(con) == [] and run_check(con, files=False)[1] == 0


@pytest.mark.parametrize("sql, word", [
    ("UPDATE costs SET proof_doc = 'DOC9999'", "DOC9999"),
    ("UPDATE costs SET proof_doc = 'DOC0004'", "proof"),                                         # (set to a tray document below)
    ("UPDATE costs SET proof_stamp = 'SMP000005'", "SMP000005"),                                  # a page of another document
    ("UPDATE costs SET proof_stamp = 'SMP999999'", "SMP999999"),
    ("UPDATE costs SET incurred_on = '2025-02-30'", "incurred_on"),
    ("UPDATE costs SET paid_on = 'yesterday'", "paid_on"),
    ("UPDATE costs SET currency = 'dollars'", "currency"),
    ("UPDATE costs SET amount_cents = 12.5", "whole"),
    ("UPDATE costs SET amount_cents = '12x'", "whole"),
    ("UPDATE costs SET allowed_cents = 5", "allowed"),                                            # allowed amount on a paid row
])
def test_the_checker_blocks_a_row_changed_behind_arepos_back(con, sql, word):
    cid = add(con, proof_doc="DOC0001", proof_stamp="SMP000001")
    if "DOC0004'" in sql:
        force(con, "UPDATE documents SET status = 'received' WHERE doc_id = 'DOC0004'")
    force(con, sql)
    found = costs.problems(con)
    assert found and all(cid in p for p in found) and any(word in p for p in found), found
    assert not re.search(r"\d+\.\d\d\b", " ".join(found))                                       # a problem line never carries money
    text, blocking, _ = run_check(con, files=False)
    assert blocking >= 1


def test_the_checker_blocks_allowed_rows_with_no_ruling_page_and_reduced_rows_not_reduced(con):
    a = add(con, direction="claimed from other side", status="allowed", allowed="100.00", ruling_stamp="SMP000004")
    b = add(con, direction="claimed from other side", status="reduced", allowed="50.00", ruling_stamp="SMP000004")
    force(con, "UPDATE costs SET ruling_stamp = NULL WHERE cost_id = ?", (a,))
    force(con, "UPDATE costs SET allowed_cents = 12500 WHERE cost_id = ?", (b,))
    found = costs.problems(con)
    assert any(a in p and "ruling" in p for p in found) and any(b in p and "less than" in p for p in found)
    force(con, "UPDATE costs SET ruling_stamp = 'SMP777777' WHERE cost_id = ?", (a,))
    assert any(a in p and "SMP777777" in p for p in costs.problems(con))


def test_the_checker_still_finds_a_row_whose_words_changed_without_a_version(con):
    cid = add(con)
    force(con, "UPDATE costs SET amount_cents = 99999 WHERE cost_id = ?", (cid,))
    text, blocking, _ = run_check(con, files=False)
    assert blocking >= 1 and cid in text


# ------------------------------------------------------------------------------------------------------- counts only (owner's decision 2)
SECRET = "9,876.54"                  # no amount may reach a summary: the plain text, the digits, or the cents
LEAKS = (r"9,?876\.54", r"(?<![0-9a-f])987654(?![0-9a-f])", r"(?<![0-9a-f])9876(?![0-9a-f])")


def _leaks(text):
    return [p for p in LEAKS if re.search(p, text)]


def test_the_counts_for_the_checker_and_session_start_are_counts_and_nothing_else(con):
    assert costs.counts(con) == {}
    add(con, amount=SECRET)
    add(con, direction="claimed from other side", amount=SECRET)
    add(con, direction="claimed from other side", amount=SECRET, status="allowed", allowed=SECRET, ruling_stamp="SMP000004")
    c = costs.counts(con)
    assert c == {"rows": 3, "paid": 1, "claimed_open": 1}
    assert all(type(v) is int for v in c.values()) and not _leaks(json.dumps(c))


def test_counts_leave_out_what_is_out_of_view(con):
    a = add(con)
    add(con)
    from erase_helpers import hide
    hide(con, a)
    con.commit()
    assert costs.counts(con) == {"rows": 1, "paid": 1, "claimed_open": 0}


def test_what_moved_and_the_progress_part_give_how_many_and_no_ids_or_money(con):
    add(con, amount=SECRET)
    add(con, direction="claimed from other side", amount=SECRET, links=["FR1"])
    rows = [(a["action"], a["object_id"], json.loads(a["detail_json"])) for a in con.execute("SELECT * FROM audit ORDER BY seq")]
    moved = costs.moved(con, rows)
    assert set(moved) == {"costs"} and sorted(set(moved["costs"])) == ["CT1", "CT2"]
    out = costs.workbench(con, moved, lambda items: {"count": len(items), "items": items}, lambda *a: [])
    assert out == {"costs_changed": {"count": 2}}
    assert costs.moved(con, []) == {} and costs.workbench(con, {}, None, None) == {}
    assert costs.moved(con, [("note-add", "N1", {})]) == {}


def test_session_start_progress_the_check_the_register_and_the_review_hold_no_amount_while_the_list_and_the_page_do(lanes_db):
    from arepo import plug, progress, record
    from arepo.review import review
    c = connect(lanes_db)
    move_in(c, who="Andy")
    c.commit()
    ids = [add(c, amount=SECRET, description="Zqsecret transcript", payee="Zqpayee Reporter"),
           add(c, amount=SECRET, direction="claimed from other side", status="allowed", allowed=SECRET, ruling_stamp="SMP000004"),
           add(c, amount=SECRET, direction="claimed from other side", category="deposition and transcript")]
    costs.update_cost(c, ids[0], who="Hermes", why="the invoice differed", amount="9,876.55")
    costs.update_cost(c, ids[0], who="Hermes", why="and again", amount=SECRET)
    c.commit()
    # every automatic summary
    text, blocking, summ = run_check(c, files=False)
    assert blocking == 0 and summ["tables"]["costs"] == {"rows": 3, "paid": 1, "claimed_open": 1}
    prog = progress.progress(c, who="Test", mark=False)
    assert prog["workbench"]["costs_changed"] == {"count": 3}
    assembled = {"check": text, "summ": summ, "progress": prog, "case_info": record.case_info(c), "register": progress.open_register(c),
                 "behind": progress.behind(c), "review": review(c, stalled_days=21, limit=10, include_memories=False)}
    assert _leaks(json.dumps(assembled, default=str)) == []
    # the real session start, through the server
    import asyncio
    srv = plug.build_server(lanes_db)
    raw = asyncio.run(srv.call_tool("session_start", {"given_to": "Andy", "mark": False})).content[0].text
    assert "costs" in raw and _leaks(raw) == []
    # the log holds fingerprints only
    assert _leaks(json.dumps([dict(a) for a in c.execute("SELECT * FROM audit")])) == []
    # and the amounts are there when asked for
    listed = json.dumps(costs.list_costs(c))
    assert "9876.54" in listed and "9876.55" not in listed
    assert "9876.54" in json.dumps(costs.open_cost(c, ids[0]))
    assert "9876.55" in json.dumps(costs.open_cost(c, ids[0], history=True))
    assert search.search(c, "9876.54") == [] and [h["id"] for h in search.search(c, "Zqsecret")] == [ids[0]]


def test_the_check_names_what_it_holds_in_words_without_money(con):
    add(con, amount=SECRET)
    text, _, _ = run_check(con, files=False)
    assert re.search(r"costs: 1 rows?, 1 paid by us, 0 claimed and still open\.", text) and _leaks(text) == []
