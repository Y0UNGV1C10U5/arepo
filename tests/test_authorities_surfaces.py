"""Part PC of the four tables: the plug's tools, the command-line verbs, the pages, and what the shared places read from it.
Made-up data only. The names are the ones DESIGN.md 2.3 gives (the guard is built from them in parallel)."""
import json

import pytest

from arepo.cli import main
from arepo.check import run_check
from arepo.db import connect
from arepo.tables import authorities as au
from authorities_helpers import CITE, CITE2, SAYS, Plug, checked, con, db_of, mk, mkdraft, row  # noqa: F401

PLUG_NAMES = {"list_authorities", "open_authority", "add_authority", "update_authority", "check_authority", "use_authority"}
CLI_NAMES = {"authorities", "authority-add", "authority-check", "authority-edit", "authority-use", "authority-unuse"}


@pytest.fixture
def plug(con):
    return Plug(db_of(con))


def cli(con, *argv, capsys=None):
    return main([argv[0], "--db", db_of(con), *argv[1:]])


# --------------------------------------------------------------------------------------------------------- the plug
def test_the_plug_has_exactly_the_six_authority_tools_and_no_unuse_or_drop(plug):
    assert PLUG_NAMES <= plug.tools()
    assert not {t for t in plug.tools() if "authorit" in t} - PLUG_NAMES
    assert not {t for t in plug.tools() if "unuse" in t}


def test_the_plug_adds_checks_and_uses_an_authority_the_whole_way_through(con, plug):
    r = plug("add_authority", kind="case", citation=CITE, filed_by="Hermes", copy_doc="DOC0001", copy_stamp="SMP000001")
    aid = r["result"]["authority_id"]
    assert aid == "AU1" and "Tell the person" in r["result"]["message"]
    plug("open_page", page="SMP000001")
    r = plug("check_authority", authority_id=aid, says=SAYS, how_checked="read the copy at SMP000001", filed_by="Hermes", good_law="good law")
    assert r["result"]["status"] == "checked" and "error" not in r
    did = mkdraft(con)
    r = plug("use_authority", authority_id=aid, used_in=did, where_text="motion, argument I", filed_by="Hermes")
    assert "error" not in r
    o = plug("open_authority", authority_id=aid)["result"]
    assert o["status"] == "checked" and o["checked_by"] == "Hermes" and o["uses"][0]["used_in"] == did
    assert "not a fact" in json.dumps(o).lower() and o["versions"][-1]["version"] == 2
    assert plug("open_authority", authority_id=aid, history=True)["result"]["versions"][0]["citation"] == CITE
    lst = plug("list_authorities")["result"]
    assert lst["authorities"][0]["authority_id"] == aid and lst["counts"] == {"checked": 1}


def test_a_check_the_plug_makes_cannot_be_recorded_as_the_owners(con, plug):
    aid = mk(con, copy_doc="DOC0001")
    r = plug("check_authority", authority_id=aid, says=SAYS, how_checked="read it", filed_by="Andy")
    assert "error" in r and f"arepo authority-check {aid}" in r["error"] and '--who "Andy"' in r["error"]
    assert row(con, aid)["version"] == 1
    r = plug("check_authority", authority_id=aid, says=SAYS, how_checked="read it", filed_by="Hermes")
    assert row(con, aid)["checked_by"] == "Hermes"


def test_a_check_resting_on_a_page_the_ai_has_not_opened_is_refused_by_the_plug(con, plug):
    aid = mk(con, copy_doc="DOC0001", copy_stamp="SMP000001")
    r = plug("check_authority", authority_id=aid, says=SAYS, how_checked="read it", filed_by="Hermes")
    assert "open_page" in r["error"] and "SMP000001" in r["error"] and row(con, aid)["status"] == "not checked"
    plug("open_page", page="SMP000001")
    assert "error" not in plug("check_authority", authority_id=aid, says=SAYS, how_checked="read it", filed_by="Hermes")


def test_the_plug_refuses_dropping_with_the_command_and_cannot_set_checked_by_the_edit_tool(con, plug):
    aid = checked(con)
    r = plug("update_authority", authority_id=aid, why="not needed", filed_by="Hermes", status="dropped")
    assert "arepo authority-edit" in r["error"] and row(con, aid)["status"] == "checked"
    r = plug("update_authority", authority_id=aid, why="x", filed_by="Hermes", status="checked")
    assert "error" in r
    r = plug("update_authority", authority_id=aid, why="new reading", filed_by="Hermes", says="Changed.")
    assert row(con, aid)["status"] == "needs re-check" and "re-check" in r["result"]["message"]


def test_the_plug_reads_hide_what_is_out_of_view(con, plug):
    from erase_helpers import hide
    aid = mk(con)
    hide(con, [aid])
    assert plug("list_authorities")["result"]["authorities"] == []
    assert "taken out" in plug("open_authority", authority_id=aid)["error"]


def test_add_authority_takes_uses_and_links_and_refuses_a_front_link(con, plug):
    did = mkdraft(con)
    r = plug("add_authority", kind="rule", citation="Zqrule 12(b)", filed_by="Hermes",
             uses=[{"used_in": did, "where_text": "motion, argument I"}], links=["N1"])
    assert "error" not in r, r
    assert con.execute("SELECT count(*) FROM authority_uses").fetchone()[0] == 1
    assert con.execute("SELECT target_id FROM lane_links WHERE from_id = 'AU1'").fetchone()[0] == "N1"
    assert run_check(con, files=False)[1] == 0
    r = plug("add_authority", kind="rule", citation="Zqrule 13", filed_by="Hermes", links=["FR1"])
    assert "hang_on_front" in r["error"]
    assert con.execute("SELECT count(*) FROM authorities").fetchone()[0] == 1       # all or none


def test_a_use_made_with_a_bad_part_in_add_authority_writes_nothing(con, plug):
    r = plug("add_authority", kind="rule", citation="Zqrule 12(b)", filed_by="Hermes", uses=[{"used_in": "DR99", "where_text": "x"}])
    assert "error" in r and con.execute("SELECT count(*) FROM authorities").fetchone()[0] == 0


def test_open_authority_says_a_use_in_a_filed_draft_is_not_checked(con, plug):
    aid, did = mk(con), mkdraft(con, "filed")
    au.use_authority(con, aid, did, "motion, argument I", who="Hermes")
    o = plug("open_authority", authority_id=aid)["result"]
    assert o["warnings"] and did in o["warnings"][0] and "NOT CHECKED" in o["warnings"][0]


# ------------------------------------------------------------------------------------------------------ the command line
def test_the_verbs_are_exactly_these_six_and_the_reading_one_is_authorities(con):
    from arepo.cli import main as m
    import argparse
    import arepo.cli as c
    seen = set()
    orig = argparse._SubParsersAction.add_parser

    def spy(self, name, **kw):
        seen.add(name)
        return orig(self, name, **kw)
    argparse._SubParsersAction.add_parser = spy
    try:
        with pytest.raises(SystemExit):
            m(["--help"])
    finally:
        argparse._SubParsersAction.add_parser = orig
    assert CLI_NAMES <= seen and not {v for v in seen if "authorit" in v} - CLI_NAMES


def test_the_cli_adds_checks_uses_and_ends_a_use(con, capsys):
    did = mkdraft(con)
    assert cli(con, "authority-add", "--kind", "case", "--citation", CITE, "--copy-doc", "DOC0001", "--copy-stamp", "SMP000001", "--who", "Hermes") == 0
    assert "AU1" in capsys.readouterr().out
    assert cli(con, "authority-check", "AU1", "--says", SAYS, "--how", "read the copy", "--good-law", "good law", "--who", "Hermes") == 0
    assert "checked" in capsys.readouterr().out
    assert cli(con, "authority-use", "AU1", did, "--where", "motion, argument I", "--who", "Hermes") == 0
    assert cli(con, "authority-unuse", "AU1", did, "--where", "motion, argument I", "--why", "cut", "--who", "Andy") == 0
    capsys.readouterr()
    assert cli(con, "authorities", "--status", "checked") == 0
    out = capsys.readouterr().out
    assert "AU1" in out and CITE in out
    assert connect(db_of(con)).execute("SELECT ended_by FROM authority_uses").fetchone()[0] == "Andy"


def test_the_cli_records_a_check_under_the_name_it_is_given_so_the_guards_card_is_what_guards_andys(con, capsys):
    mk(con, copy_doc="DOC0001")
    assert cli(con, "authority-check", "AU1", "--says", SAYS, "--how", "read it", "--who", "Andy") == 0
    assert row(con, "AU1")["checked_by"] == "Andy"


def test_the_cli_edit_drops_and_the_edit_cannot_set_checked(con, capsys):
    aid = checked(con)
    assert cli(con, "authority-edit", aid, "--why", "Andy dropped it", "--status", "dropped", "--who", "Andy") == 0
    assert row(con, aid)["status"] == "dropped"
    capsys.readouterr()
    with pytest.raises(SystemExit):
        cli(con, "authority-edit", aid, "--why", "x", "--status", "checked", "--who", "Andy")
    assert row(con, aid)["status"] == "dropped"


def test_a_refusal_is_said_plainly_with_exit_code_two(con, capsys):
    mk(con)
    assert cli(con, "authority-add", "--kind", "case", "--citation", CITE.upper(), "--who", "Hermes") == 2
    assert "AU1" in capsys.readouterr().err


def test_authorities_lists_who_uses_what(con, capsys):
    a, b, did = mk(con), mk(con, CITE2), mkdraft(con)
    au.use_authority(con, a, did, "x", who="Hermes")
    assert cli(con, "authorities", "--used-in", did) == 0
    out = capsys.readouterr().out
    assert CITE in out and CITE2 not in out


# ----------------------------------------------------------------------------------------- what the shared places read
def test_open_by_number_gives_the_authoritys_own_page(con):
    from arepo import record
    aid, did = checked(con), mkdraft(con)
    au.use_authority(con, aid, did, "x", who="Hermes")
    r = record.open_any(con, aid)
    assert r["authority_id"] == aid and r["uses"][0]["used_in"] == did and "not a fact" in r["note"].lower()


def test_what_moved_since_last_time_names_the_authorities_that_changed(con):
    from arepo import tables
    aid, did = mk(con), mkdraft(con)
    au.use_authority(con, aid, did, "x", who="Hermes")
    rows = [(r["action"], r["object_id"], json.loads(r["detail_json"])) for r in con.execute("SELECT * FROM audit WHERE seq > 0")]
    assert tables.moved(con, rows)["authorities"] == [aid]
    moved = tables.moved(con, rows)
    wb = au.workbench(con, {"authorities": moved["authorities"]}, lambda items: {"count": len(items), "items": items},
                      lambda t, c, cols, ids: [dict(r) for i in ids for r in con.execute(f"SELECT {c}, {cols} FROM {t} WHERE {c} = ?", (i,))])
    assert wb["authorities_changed"]["count"] == 1 and wb["authorities_changed"]["items"][0]["authority_id"] == aid
    assert set(au.workbench(con, {}, lambda i: i, lambda *a: [])) == {"authorities_unchecked_in_use"}      # nothing moved: only the standing warning


def test_the_progress_part_lists_authorities_that_moved(con):
    from arepo.progress import progress
    aid = mk(con)
    p = progress(con, who="Hermes", mark=False)
    assert aid in json.dumps(p["workbench"].get("authorities_changed"))


def test_the_check_reports_what_there_is_to_know_about_authorities_in_things_to_know(con):
    assert "authorities:" not in run_check(con, files=False)[0]
    aid, did = mk(con), mkdraft(con, "filed")
    assert au.counts(con) == {}
    au.use_authority(con, aid, did, "x", who="Hermes")
    text, blocking, _ = run_check(con, files=False)
    assert blocking == 0 and "authorities: 1 used in a filed or served draft but NOT CHECKED" in text


def test_module_never_writes_a_clock_or_a_record_table():
    import inspect
    src = inspect.getsource(au)
    for bad in ("INSERT INTO clocks", "INSERT INTO facts", "INSERT INTO fact_sources", "propose_"):
        assert bad not in src
