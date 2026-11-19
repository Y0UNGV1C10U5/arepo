"""Fixes for the hostile review's breaks in the four tables (docket, discovery, authorities, costs). One extra test per promise,
beside the hostile file's own. Made-up data only."""
import json

import pytest

from arepo import clocks as clk
from arepo import erase, hidden
from arepo.check import run_check
from arepo.db import ArepoError, connect, verify_audit
from arepo.tables import discovery as dv
from erase_helpers import WHY, hide, places
from tables_world import PROOF, RULE, call, open_case, out, seed, serve, server_for, tick


# ---- breaks 13 and 14: a clock made from a discovery row never holds the row's title
def test_a_clock_made_from_a_discovery_row_holds_its_number_not_its_title(lanes_db):
    con = open_case(lanes_db)
    ids = seed(con)
    r = serve(con, ids["discovery"])
    tick(con, r["proposal_id"])
    label = con.execute("SELECT label FROM clocks WHERE from_proposal = ?", (r["proposal_id"],)).fetchone()[0]
    assert "zqdisc" not in label.lower() and ids["discovery"] in label
    payload = con.execute("SELECT payload_json FROM proposals WHERE proposal_id = ?", (r["proposal_id"],)).fetchone()[0]
    assert "zqdisc" not in payload.lower()



def test_the_title_is_read_with_the_clock_while_the_row_is_in_view_and_comes_back_with_it(lanes_db):
    con = open_case(lanes_db)
    ids = seed(con)
    r = serve(con, ids["discovery"])
    tick(con, r["proposal_id"])
    s = server_for(lanes_db)
    seen = lambda: json.dumps([call(s, "clocks"), call(s, "list_proposals", status="accepted")]).lower()
    assert "zqdisc" in seen()
    out(con, ids["discovery"])
    assert "zqdisc" not in seen()
    hidden.bring_back(con, ids["discovery"], who="Andy", why="back in view")
    con.commit()
    assert "zqdisc" in seen()


def test_the_waiting_card_for_a_discovery_clock_names_the_row_in_words(lanes_db):
    con = open_case(lanes_db)
    ids = seed(con)
    serve(con, ids["discovery"])
    from arepo import waiting
    text = json.dumps(waiting.waiting_on_you(con) if hasattr(waiting, "waiting_on_you") else waiting.items(con)).lower()
    assert "zqdisc" in text


def test_the_erase_of_a_served_row_leaves_the_chain_proving_and_the_check_clean(lanes_db):
    con = open_case(lanes_db)
    ids = seed(con, doc="DOC0003", stamp="SMP000004")
    r = serve(con, ids["discovery"])
    tick(con, r["proposal_id"])
    hide(con, [ids["discovery"]])
    ep = erase.preview(con, [ids["discovery"]])
    erase.erase(con, [ids["discovery"]], who="Andy", why=WHY, preview_sha256=ep["preview_sha256"])
    con.commit()
    con.close()
    con = connect(lanes_db)
    assert places(lanes_db, "zqdisc") == 0
    assert verify_audit(con)[1] is None and run_check(con, files=False)[1] == 0 and erase.problems(con, files=False) == []
    assert clk.shown_label(con, con.execute("SELECT label FROM clocks WHERE from_proposal IS NOT NULL").fetchone()[0]).count("zq") == 0


# ---- break 17: a CSV line with more or fewer cells than the header is refused, naming the line, all or none
@pytest.mark.parametrize("bad", ["DOC0002,2025-03-01,Order, setting the hearing,Zqparty", "DOC0002,2025-03-01,Order setting the hearing", "DOC0002,2025-03-01,Order,Zqparty,extra,more"])
def test_a_csv_line_with_the_wrong_number_of_cells_is_refused_naming_the_line_and_nothing_is_loaded(lanes_db, tmp_path, bad):
    from arepo.tables import docket as dk
    con = open_case(lanes_db)
    p = tmp_path / "r.csv"
    p.write_text(f"doc_id,filed_on,entry_text,party\nDOC0002,2025-03-01,Fine entry,Zqp\n{bad}\nDOC0002,2025-03-02,Another,Zqp\n", encoding="utf-8")
    for dry in (True, False):
        with pytest.raises(ArepoError, match="Line 3"):
            dk.load_csv(con, str(p), who="H", dry_run=dry)
        assert con.execute("SELECT count(*) FROM docket").fetchone()[0] == 0 and con.execute("SELECT count(*) FROM docket_versions").fetchone()[0] == 0
    p.write_text('doc_id,filed_on,entry_text,party\nDOC0002,2025-03-01,"Order, setting the hearing",Zqp\n', encoding="utf-8")
    assert dk.load_csv(con, str(p), who="H")["entries"] == 1


# ---- break 5: a rejected replacement leaves the row as it was
def _replaced_then(lanes_db, accept):
    con = open_case(lanes_db)
    did = seed(con)["discovery"]
    r = serve(con, did)
    tick(con, r["proposal_id"])
    k = con.execute("SELECT clock_id FROM clocks WHERE from_proposal = ?", (r["proposal_id"],)).fetchone()[0]
    p = dv.propose_discovery_clock(con, did, which="response", who="H", sources=[PROOF], rule_text="order moved it", due_date="2027-01-30", replaces_clock=k)
    con.commit()
    tick(con, p["proposal_id"], accept=accept)
    return con, did, k, r["proposal_id"], p["proposal_id"]


def test_rejecting_a_replacement_puts_the_row_back_to_the_clocks_own_proposal_and_keeps_the_check_clean(lanes_db):
    con, did, k, first, second = _replaced_then(lanes_db, accept=False)
    row = con.execute("SELECT due_on, clock_proposal, rule_text FROM discovery WHERE discovery_id = ?", (did,)).fetchone()
    assert (row["due_on"], row["clock_proposal"]) == ("2026-12-04", first) and "order moved it" not in row["rule_text"]
    assert run_check(con, files=False)[1] == 0
    p = dv.propose_discovery_clock(con, did, which="response", who="H", sources=[PROOF], rule_text="again", due_date="2027-02-10", replaces_clock=k)
    con.commit()
    tick(con, p["proposal_id"])                                  # and the second try goes through
    assert con.execute("SELECT due_date FROM clocks WHERE clock_id = ?", (k,)).fetchone()[0] == "2027-02-10"
    assert run_check(con, files=False)[1] == 0 and dv.open_discovery(con, did)["clock"]["state"] == "ticked"


def test_an_accepted_replacement_is_not_undone_and_a_rejected_second_one_goes_back_to_it(lanes_db):
    con, did, k, first, second = _replaced_then(lanes_db, accept=True)
    p = dv.propose_discovery_clock(con, did, which="response", who="H", sources=[PROOF], rule_text="and again", due_date="2027-03-03", replaces_clock=k)
    con.commit()
    tick(con, p["proposal_id"], accept=False)
    assert con.execute("SELECT due_on, clock_proposal FROM discovery WHERE discovery_id = ?", (did,)).fetchone()[:] == ("2027-01-30", second)
    assert run_check(con, files=False)[1] == 0


# ---- break 8: a same-day re-check with new words is a proper new check version, and the record check stays clean
def test_a_same_day_recheck_is_a_new_check_and_the_check_stays_clean(lanes_db):
    from arepo.tables import authorities as au
    con = open_case(lanes_db)
    aid = au.add_authority(con, kind="case", citation="Zqre v. Made, 1 Test 1 (2000)", who="H", copy_doc="DOC0002", copy_stamp=PROOF)["authority_id"]
    for says in ("Zq one", "Zq two", "Zq three"):
        au.check_authority(con, aid, says=says, how_checked="read the copy at " + PROOF, who="Hermes")
    con.commit()
    assert con.execute("SELECT says, version, status FROM authorities WHERE authority_id = ?", (aid,)).fetchone()[:] == ("Zq three", 4, "checked")
    assert run_check(con, files=False)[1] == 0


# ---- break 15: a cascaded row can't come back alone onto a paper still out of view; the paper brings it back
def test_a_cascaded_row_is_refused_alone_naming_the_paper_and_comes_back_with_it(lanes_db):
    con = open_case(lanes_db)
    ids = seed(con, doc="DOC0003", stamp="SMP000004")
    out(con, "DOC0003")
    for k in ("cost", "docket", "discovery"):
        assert hidden.is_hidden(con, ids[k])
        with pytest.raises(ArepoError, match="DOC0003"):
            hidden.bring_back(con, ids[k], who="Andy", why="back")
        assert hidden.is_hidden(con, ids[k])
    res = hidden.bring_back(con, "DOC0003", who="Andy", why="back")
    con.commit()
    assert set(res["brought_back_with"]) >= {ids["cost"], ids["docket"], ids["discovery"]}
    assert not hidden.is_hidden(con, ids["cost"])


# ---- break 11: only words that say it WAS read outside count
@pytest.mark.parametrize("how,ok", [("read on the court's site, no copy kept", True), ("read it outside, no copy kept", True), ("I read it outside the record on the court site", True),
                                    ("did not read it, not in the record", False), ("no copy, never opened it", False), ("couldn't find it outside the record", False),
                                    ("not read: no copy", False), ("outside the record", False), ("did not look outside the record at all", False),
                                    ("I haven't opened it, no copy", False), ("DID NOT READ IT; no copy kept", False)])
def test_read_outside_means_it_was_read(how, ok):
    from arepo.tables import authorities as au
    assert au.read_outside(how) is ok


def test_a_check_without_a_copy_is_made_only_on_words_that_say_it_was_read(lanes_db):
    from arepo.tables import authorities as au
    con = open_case(lanes_db)
    aid = au.add_authority(con, kind="case", citation="Zqro v. Made, 1 Test 1 (2000)", who="H")["authority_id"]
    with pytest.raises(ArepoError, match="was not read|say it was read|say so"):
        au.check_authority(con, aid, says="Zq", how_checked="did not read it; no copy kept", who="H")
    au.check_authority(con, aid, says="Zq", how_checked="read on the court's site, no copy kept", who="H")
    assert run_check(con, files=False)[1] == 0


# ---- breaks 9, 10, 12: one row per authority however the citation is dressed; the owner's name however it is dressed
@pytest.mark.parametrize("variant", ["Zqdup v.\u200b Made, 1 Test 1\u20135 (2000)", "ZQDUP v. Made, 1 Test 1\u20145 (2000)", "Zqdup v. Made, 1 Test 1\u22125 (2000)", "Zqdup\u00ad v. Made, 1 Test 1-5 (2000)",
                                     "Zqdup v. Made, 1 Test 1\u20105 (2000)", "Z\u0301qdup v. Made, 1 Test 1-5 (2000)"])
def test_the_same_citation_in_other_dress_is_one_authority(lanes_db, variant):
    from arepo.tables import authorities as au
    con = open_case(lanes_db)
    au.add_authority(con, kind="case", citation="Zqdup v. Made, 1 Test 1-5 (2000)", who="H")
    with pytest.raises(ArepoError, match="already holds"):
        au.add_authority(con, kind="case", citation=variant, who="H")


def test_two_different_citations_stay_two_authorities(lanes_db):
    from arepo.tables import authorities as au
    con = open_case(lanes_db)
    au.add_authority(con, kind="case", citation="Zqdup v. Made, 1 Test 1-5 (2000)", who="H")
    au.add_authority(con, kind="case", citation="Zqdup v. Made, 1 Test 1-6 (2000)", who="H")
    au.add_authority(con, kind="case", citation="Zqdup v. Made, 2 Test 1-5 (2000)", who="H")


def test_a_dropped_authority_comes_back_only_if_no_live_row_holds_its_citation(lanes_db):
    from arepo.tables import authorities as au
    con = open_case(lanes_db)
    first = au.add_authority(con, kind="case", citation="Zqbk v. Made, 1 Test 1 (2000)", who="H")["authority_id"]
    au.update_authority(con, first, who="H", why="drop", status="dropped", ticked=True)
    second = au.add_authority(con, kind="case", citation="zqbk v. made, 1 test 1 (2000)", who="H")["authority_id"]
    with pytest.raises(ArepoError, match=second):
        au.update_authority(con, first, who="H", why="back", status="not checked")
    au.update_authority(con, second, who="H", why="drop", status="dropped", ticked=True)
    au.update_authority(con, first, who="H", why="back", status="not checked")
    assert run_check(con, files=False)[1] == 0


@pytest.mark.parametrize("who", ["\uff21\uff4e\uff44\uff59", "An\u200bdy", "And\u2060y", "\ufeffAndy", "Hermes for \uff21ndy", "A\u00adndy"])
def test_a_name_that_only_looks_like_the_owners_is_the_owners(lanes_db, who):
    from arepo.tables import authorities as au
    con = open_case(lanes_db)
    aid = au.add_authority(con, kind="case", citation="Zqwho v. Made, 1 Test 1 (2000)", who="H")["authority_id"]
    with pytest.raises(ArepoError):
        au.check_authority(con, aid, says="Zq", how_checked="read on the court's site, no copy kept", who=who)
    assert con.execute("SELECT checked_by FROM authorities WHERE authority_id = ?", (aid,)).fetchone()[0] is None
    au.check_authority(con, aid, says="Zq", how_checked="read on the court's site, no copy kept", who="Hermes (not Anders)")


# ---- breaks 6 and 7: a date is ASCII digits, a real day in range; anything else is refused in Arepo's own words
@pytest.mark.parametrize("bad", ["２０２６-１１-０２", "2026-11-0٢", "9999-12-31", "0001-01-01", "2026-13-01", "2026-02-30", "2026-1-2", "", "tomorrow"])
def test_check_date_refuses_what_is_not_a_plain_real_day(bad):
    with pytest.raises(ArepoError):
        clk.check_date(bad)


def test_check_date_still_takes_a_plain_day():
    assert clk.check_date(" 2026-12-03 ") == "2026-12-03" and clk.check_date("2999-12-31") == "2999-12-31"


@pytest.mark.parametrize("kw", [dict(served_on="2999-12-31", days=36500), dict(served_on="2026-11-02", days=36501), dict(served_on="2026-11-02", days=1, extra_days=-1),
                                dict(served_on="2026-11-02", days=True), dict(served_on="２０２６-１１-０２", days=3)])
def test_a_count_off_the_calendar_is_refused_as_an_arepo_error(kw):
    with pytest.raises(ArepoError):
        dv.count_due(**kw)


# ---- the tighter date rule is for what is written now: a day a record ALREADY holds never stops the format step or the check
def test_a_format_11_record_holding_a_clock_dated_9999_12_31_still_comes_up_to_12_and_checks_as_before(lanes_db, tmp_path):
    from arepo.db import migrate
    from conftest import make_old_db
    import sqlite3
    old = make_old_db(lanes_db, str(tmp_path / "v11.db"), "11")
    raw = sqlite3.connect(old)
    raw.execute("INSERT INTO clocks(clock_id, label, due_text, source_status, legacy_ref, due_date) VALUES ('K9', 'Zq old far day', '31 December 9999', 'old timeline', 'L9', '9999-12-31')")
    raw.execute("INSERT INTO clocks(clock_id, label, due_text, source_status, legacy_ref, due_date) VALUES ('K8', 'Zq old early day', '1 January 0001', 'old timeline', 'L8', '0001-01-01')")
    raw.commit()
    raw.close()
    migrate(old, who="test")
    con = connect(old)
    assert con.execute("SELECT due_date FROM clocks WHERE clock_id IN ('K9', 'K8') ORDER BY clock_id").fetchall()[0][0] == "0001-01-01"
    text, blocking, _ = run_check(con, files=False)
    assert blocking == 0 and "9999-12-31" not in text.split("things to know")[0]
    assert verify_audit(con)[1] is None


def test_check_date_for_a_day_already_kept_has_no_range_but_still_wants_ordinary_digits():
    assert clk.check_date("9999-12-31", stored=True) == "9999-12-31" and clk.check_date("0001-01-01", stored=True) == "0001-01-01"
    for bad in ("２０２６-１１-０２", "2026-02-30"):
        with pytest.raises(ArepoError):
            clk.check_date(bad, stored=True)


def test_a_change_to_an_old_window_clock_is_not_refused_for_a_day_it_already_holds(lanes_db):
    import sqlite3
    from arepo import proposals as pr
    con = open_case(lanes_db)
    con.execute("PRAGMA foreign_keys = OFF")
    con.execute("INSERT INTO clocks(clock_id, label, due_text, source_status, legacy_ref, kind, starts_on, ends_on, due_date, status) "
                "VALUES ('K9', 'Zq old window', 'a window', 'old', 'L9', 'window', '0001-01-01', '0001-02-01', '0001-01-01', 'open')")
    con.commit()
    p = pr.propose_change(con, row_id="K9", changes={"ends_on": "2026-03-01"}, why="moved", sources=[PROOF], proposed_by="H")
    assert p["proposal_id"]
    with pytest.raises(ArepoError):
        pr.propose_change(con, row_id="K9", changes={"ends_on": "9999-01-01"}, why="moved", sources=[PROOF], proposed_by="H")


# ---- breaks 18 and 19: a bulk row that is malformed is refused naming the row, and words that are not text are not stored as Python's text
@pytest.mark.parametrize("bad", [dict(entry_text=["a"]), dict(entry_text={"k": 1}), dict(entry_text=5), dict(entry_text="Zq\ud800x"), dict(party=["x"]), dict(doc_id=7), dict(filed_on=20250101)])
def test_a_docket_row_with_words_that_are_not_text_is_refused_naming_the_entry_and_the_field(lanes_db, bad):
    from arepo.tables import docket as dk
    con = open_case(lanes_db)
    good = dict(entry_text="Zq fine", filed_on="2025-03-01", doc_id="DOC0002")
    with pytest.raises(ArepoError, match=r"Entry 2: .*(must be text|can't be written)"):
        dk.add_entries(con, [dict(good, roa_no="1"), dict(good, roa_no="2", **bad), dict(good, roa_no="3")], who="H")
    with pytest.raises(ArepoError):
        dk.add_entry(con, who="H", **{**good, **bad})
    assert con.execute("SELECT count(*) FROM docket").fetchone()[0] == 0


@pytest.mark.parametrize("bad", [dict(description=["a"]), dict(proof_doc={"a": 1}), dict(description="Zq\ud800x"), dict(links="DK1"), dict(category=5), dict(payee=["x"])])
def test_a_cost_row_with_words_that_are_not_text_is_refused_naming_the_row(lanes_db, bad):
    from arepo.tables import costs as ct
    con = open_case(lanes_db)
    good = dict(direction="paid by us", category="filing fee", description="Zq fee", amount="1.00", incurred_on="2025-03-02", proof_doc="DOC0002")
    with pytest.raises(ArepoError, match="Row 2"):
        ct.add_costs(con, [dict(good), dict(good, **bad), dict(good)], who="H")
    assert con.execute("SELECT count(*) FROM costs").fetchone()[0] == 0


# ---- the check says each table's counts once, in plain words: no code-style key (claimed_open) anywhere in it
def test_no_table_count_line_in_the_check_shows_a_code_style_key(lanes_db):
    import re
    from arepo.tables import authorities as au
    con = open_case(lanes_db)
    ids = seed(con)
    r = serve(con, ids["discovery"])
    from arepo.tables import costs as ct
    ct.add_cost(con, direction="claimed from other side", category="c", description="Zq", amount="2.00", incurred_on="2025-03-04", proof_doc="DOC0002", who="H")
    con.commit()
    text, _, _ = run_check(con, files=False)
    lines = [ln for ln in text.splitlines() if re.match(r"\s*•\s*(docket|discovery|authorities|costs):", ln)]
    assert len(lines) == 4 and [ln.split(":")[0].split()[-1] for ln in lines].count("costs") == 1, lines
    assert not re.search(r"\b[a-z]+_[a-z_]+\b", "\n".join(lines)), lines
    assert not re.search(r"\b(claimed_open|served_no_clock|clocks_waiting_for_tick|awaiting_response|not_checked)\b", text)


# ---- every reader of a clock's label gives the discovery title while the row is in view, and not while it is out
def test_the_brief_and_progress_and_the_other_readers_show_the_title_only_while_the_row_is_in_view(lanes_db):
    from arepo import fronts as fr, joins, lanes, progress, record
    con = open_case(lanes_db)
    ids = seed(con)
    r = serve(con, ids["discovery"])
    tick(con, r["proposal_id"])
    k = con.execute("SELECT clock_id FROM clocks WHERE from_proposal = ?", (r["proposal_id"],)).fetchone()[0]
    f = fr.add_front(con, title="Zq front", position="p", who="Hermes")
    lanes.link(con, f, [k], "Hermes")
    con.commit()

    def seen():
        return {"brief": json.dumps(joins.brief(con), default=str), "progress": json.dumps(progress.progress(con, who="Andy", mark=False), default=str),
                "rendered": progress.render_progress(progress.progress(con, who="Andy", mark=False)), "clocks": json.dumps(record.clocks(con), default=str)}
    for name, text in seen().items():
        assert "zqdisc" in text.lower(), name
    out(con, ids["discovery"])
    for name, text in seen().items():
        assert "zqdisc" not in text.lower(), name
    hidden.bring_back(con, ids["discovery"], who="Andy", why="back")
    con.commit()
    for name, text in seen().items():
        assert "zqdisc" in text.lower(), name
