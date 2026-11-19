"""Part PD: the costs ledger through the plug (list_costs, open_cost, add_cost, add_costs, update_cost) and the command line (costs,
cost-add, cost-edit). Made-up data only."""
import asyncio
import json

import pytest

from arepo import plug
from arepo.cli import main
from arepo.db import connect
from arepo.movein import move_in

TOOLS = {"list_costs", "open_cost", "add_cost", "add_costs", "update_cost"}
GOOD = dict(direction="paid by us", category="filing fee", description="Zqplug filing fee", amount="125.00", incurred_on="2025-03-02",
            proof_doc="DOC0002", filed_by="Hermes")


@pytest.fixture
def db(lanes_db):
    c = connect(lanes_db)
    move_in(c, who="Andy")
    c.commit()
    c.close()
    return lanes_db


def call(srv, tool, **args):
    return json.loads(asyncio.run(srv.call_tool(tool, args)).content[0].text)


def n_costs(db):
    c = connect(db)
    try:
        return c.execute("SELECT count(*) FROM costs").fetchone()[0]
    finally:
        c.close()


def test_the_plug_offers_exactly_the_five_cost_tools_under_the_designed_names(db):
    names = {t.name for t in asyncio.run(plug.build_server(db).list_tools())}
    assert TOOLS <= names
    assert {n for n in names if "cost" in n} == TOOLS


def test_the_plug_tools_describe_themselves_in_plain_words(db):
    tools = {t.name: t for t in asyncio.run(plug.build_server(db).list_tools())}
    for n in TOOLS:
        assert len(tools[n].description) > 60, n
    assert "whole cents" in tools["add_cost"].description and "proof" in tools["add_cost"].description
    assert "text" in tools["add_cost"].description                     # the amount is given as text, like '125.00'
    assert "not a fact" in tools["list_costs"].description.lower() or "not a fact" in tools["open_cost"].description.lower()


def test_add_list_open_and_update_through_the_plug(db):
    srv = plug.build_server(db)
    a = call(srv, "add_cost", **GOOD)
    assert a["result"]["cost_id"] == "CT1" and "Tell the person" in a["result"]["message"]
    b = call(srv, "add_cost", **{**GOOD, "direction": "claimed from other side", "amount": "50.00", "description": "Zqplug claimed"})
    assert b["result"]["cost_id"] == "CT2"
    listed = call(srv, "list_costs")["result"]
    assert [r["cost_id"] for r in listed["rows"]] == ["CT1", "CT2"] and listed["totals"]["paid_by_us"][0]["net"] == "125.00"
    assert [r["cost_id"] for r in call(srv, "list_costs", direction="claimed from other side")["result"]["rows"]] == ["CT2"]
    assert [r["cost_id"] for r in call(srv, "list_costs", status="paid")["result"]["rows"]] == ["CT1"]
    page = call(srv, "open_cost", cost_id="CT1")["result"]
    assert page["amount"] == "125.00" and page["proof_doc"] == "DOC0002"
    up = call(srv, "update_cost", cost_id="CT1", why="the receipt says 130", filed_by="Hermes", amount="130.00")
    assert up["result"]["version"] == 2
    hist = call(srv, "open_cost", cost_id="CT1", history=True)["result"]["versions"]
    assert [v["amount"] for v in hist] == ["125.00", "130.00"]


@pytest.mark.parametrize("amount", [125.5, 125, 0.1, True, "125.001", "", "abc"])
def test_a_float_or_a_bare_number_or_a_third_place_is_refused_through_the_plug(db, amount):
    srv = plug.build_server(db)
    try:
        out = call(srv, "add_cost", **{**GOOD, "amount": amount})
        assert "error" in out and "amount" in out["error"].lower()
    except Exception as e:                                             # the library may refuse the argument itself
        assert "amount" in str(e).lower() or "valid" in str(e).lower()
    assert n_costs(db) == 0


def test_a_cost_without_proof_is_refused_through_the_plug_with_the_reason(db):
    srv = plug.build_server(db)
    for bad in ({"proof_doc": ""}, {"proof_doc": "DOC9999"}):
        out = call(srv, "add_cost", **{**GOOD, **bad})
        assert "error" in out and "proof" in out["error"].lower() or "DOC9999" in out["error"]
    assert n_costs(db) == 0


def test_the_plug_refuses_to_withdraw_and_names_the_command(db):
    srv = plug.build_server(db)
    call(srv, "add_cost", **{**GOOD, "direction": "claimed from other side"})
    out = call(srv, "update_cost", cost_id="CT1", why="claimed twice", filed_by="Hermes", status="withdrawn")
    assert "error" in out and "arepo cost-edit CT1 --status withdrawn" in out["error"]
    c = connect(db)
    assert c.execute("SELECT status FROM costs").fetchone()[0] == "claimed"


def test_a_bulk_add_through_the_plug_is_all_or_none(db):
    srv = plug.build_server(db)
    rows = [{k: v for k, v in GOOD.items() if k != "filed_by"} for _ in range(4)]
    rows[2]["amount"] = "1.234"
    out = call(srv, "add_costs", costs=rows, filed_by="Hermes")
    assert "error" in out and "row 3" in out["error"].lower() and n_costs(db) == 0
    rows[2]["amount"] = "1.23"
    out = call(srv, "add_costs", costs=rows, filed_by="Hermes")
    assert out["result"]["cost_ids"] == ["CT1", "CT2", "CT3", "CT4"] and n_costs(db) == 4


def test_a_long_list_comes_in_pages_and_the_totals_cover_every_row(db, monkeypatch):
    srv = plug.build_server(db)
    rows = [{k: v for k, v in GOOD.items() if k != "filed_by"} | {"description": f"Zqplug long row {i} " + "x" * 200} for i in range(30)]
    call(srv, "add_costs", costs=rows, filed_by="Hermes")
    monkeypatch.setattr(plug, "ANSWER_CHARS", 6_000)
    srv = plug.build_server(db)
    first = call(srv, "list_costs")
    assert "result" in first and 0 < len(first["result"]["rows"]) < 30 and first["result"].get("next_offset") or first.get("next_offset")
    assert first["result"]["totals"]["paid_by_us"][0]["net"] == "3750.00"          # 30 × 125.00, over all rows, not just this page


def test_the_plug_answers_about_a_missing_or_hidden_cost_plainly(db):
    srv = plug.build_server(db)
    out = call(srv, "open_cost", cost_id="CT9")
    assert "error" in out and "There's no cost CT9" in out["error"]
    call(srv, "add_cost", **GOOD)
    c = connect(db)
    from erase_helpers import hide
    hide(c, "CT1")
    c.commit()
    c.close()
    assert "taken out" in call(srv, "open_cost", cost_id="CT1")["error"].lower()
    assert call(srv, "list_costs")["result"]["rows"] == []


def test_open_by_number_reads_a_cost_and_says_it_is_not_a_fact(db):
    srv = plug.build_server(db)
    call(srv, "add_cost", **GOOD)
    out = call(srv, "open_by_number", item_id="CT1")["result"]
    assert out["cost_id"] == "CT1" and "not a fact" in json.dumps(out).lower()


# ------------------------------------------------------------------------------------------------------- the command line
def test_cost_add_costs_and_cost_edit_on_the_command_line(db, capsys):
    base = ["--db", db]
    assert main(["cost-add", *base, "--direction", "paid by us", "--category", "filing fee", "--description", "Zqcli fee", "--amount", "125.00",
                 "--incurred-on", "2025-03-02", "--proof-doc", "DOC0002", "--who", "Andy"]) == 0
    assert "CT1" in capsys.readouterr().out
    assert main(["cost-add", *base, "--direction", "claimed from other side", "--category", "service", "--description", "Zqcli service",
                 "--amount", "30.00", "--incurred-on", "2025-03-03", "--proof-doc", "DOC0001", "--proof-stamp", "SMP000001", "--link", "FR1",
                 "--who", "Andy"]) == 0
    capsys.readouterr()
    assert main(["costs", *base]) == 0
    out = capsys.readouterr().out
    assert "CT1" in out and "125.00" in out and "CT2" in out and "30.00" in out and "not a fact" in out.lower()
    assert main(["costs", *base, "--direction", "claimed from other side"]) == 0
    out = capsys.readouterr().out
    assert "CT2" in out and "CT1" not in out
    assert main(["costs", *base, "--status", "paid"]) == 0
    assert "CT1" in capsys.readouterr().out
    # the verb for a change carries the person's yes: it can withdraw
    assert main(["cost-edit", "CT2", *base, "--status", "withdrawn", "--why", "claimed twice", "--who", "Andy"]) == 0
    capsys.readouterr()
    c = connect(db)
    assert c.execute("SELECT status, version FROM costs WHERE cost_id = 'CT2'").fetchone()[:] == ("withdrawn", 2)
    assert main(["cost-edit", "CT1", *base, "--amount", "130.00", "--why", "receipt", "--who", "Andy"]) == 0
    assert c.execute("SELECT amount_cents FROM costs WHERE cost_id = 'CT1'").fetchone()[0] == 13000


def test_the_command_line_refuses_a_float_and_a_missing_proof_and_says_why(db, capsys):
    base = ["--db", db, "--direction", "paid by us", "--category", "c", "--description", "d", "--incurred-on", "2025-03-02", "--who", "Andy"]
    for extra in (["--amount", "125.001", "--proof-doc", "DOC0002"], ["--amount", "1e3", "--proof-doc", "DOC0002"], ["--amount", "10.00", "--proof-doc", "DOC9999"]):
        try:
            rc = main(["cost-add", *base, *extra])
        except SystemExit as e:
            rc = e.code
        assert rc not in (0, None)
    with pytest.raises(SystemExit):
        main(["cost-add", *base, "--amount", "10.00"])                     # --proof-doc is required by the verb itself
    assert n_costs(db) == 0


def test_the_cost_verbs_are_the_designed_ones():
    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), pytest.raises(SystemExit):
        main(["--help"])
    text = buf.getvalue()
    for verb in ("costs", "cost-add", "cost-edit"):
        assert verb in text
    assert "cost-load" not in text and "cost-withdraw" not in text
