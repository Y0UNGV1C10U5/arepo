"""Part PA of the four tables: the docket, one row per entry in the court's register of actions. Made-up data only.

A docket row is workbench-class: every version kept, fingerprinted in the log, never a fact's source. It POINTS at the record: a document
(in the record, not in the tray) and pages of it, or a page of a register copy. These tests cover what the docket's own module does:
adding, updating, bulk all-or-none, the CSV load (its dry run equals its real run), the rules about the paper, the checker's findings,
and the plug and command-line surfaces. Taking out of view and erasing a docket row are in test_docket_erase.py."""
import asyncio
import csv
import json
import re
import sqlite3

import pytest

from arepo import lanes, search
from arepo.check import run_check
from arepo.db import ArepoError, connect
from arepo.movein import move_in
from arepo.tables import docket as dk
from conftest import force

# the made-up case: DOC0001 (pages SMP000001-2), DOC0002 (SMP000003), DOC0003 (SMP000004), DOC0004 (SMP000005, SMP000006)


@pytest.fixture
def con(lanes_db):
    c = connect(lanes_db)
    move_in(c, who="Andy")
    c.commit()
    return c


def add(con, **kw):
    base = dict(entry_text="Zqdock made-up register line.", filed_on="2025-03-01", who="Hermes", doc_id="DOC0001")
    return dk.add_entry(con, **{**base, **kw})


def row(con, rid):
    return lanes.get(con, lanes.DOCKET, rid)


def audit_rows(con, action, obj=None):
    sql, args = "SELECT * FROM audit WHERE action = ?", [action]
    if obj:
        sql, args = sql + " AND object_id = ?", args + [obj]
    return con.execute(sql + " ORDER BY seq", args).fetchall()


def blocking(con):
    return run_check(con, files=False)[1]


# ------------------------------------------------------------------------------------------------------------- adding
def test_the_module_keeps_the_four_tables_interface():
    assert dk.LANE is lanes.DOCKET
    for name in ("problems", "counts", "moved", "workbench", "register_tools", "add_parsers", "open_one"):
        assert callable(getattr(dk, name))


def test_adding_an_entry_writes_version_one_logs_its_fingerprint_and_puts_it_in_search(con):
    rid = add(con, roa_no="12", entry_kind="filing", party="Plaintiff", first_stamp="SMP000001", last_stamp="SMP000002", came_from="a made-up portal read")
    assert rid == "DK1"
    r = row(con, rid)
    assert (r["version"], r["state"], r["doc_id"], r["roa_no"], r["entry_kind"]) == (1, "paper held", "DOC0001", "12", "filing")
    assert r["entry_text"] == "Zqdock made-up register line." and r["changed_by"] == "Hermes"
    log = audit_rows(con, "docket-add", rid)
    assert len(log) == 1 and json.loads(log[0]["detail_json"])["sha256"] == lanes.version_sha(lanes.DOCKET, r)
    assert [h["id"] for h in search.search(con, "Zqdock")] == [rid]
    assert "a working record: kept and checked, not a fact" in search.search(con, "Zqdock")[0]["note"]
    assert blocking(con) == 0


def test_the_entry_text_is_kept_as_written(con):
    text = "  ORDER: Motion for “summary judgment” — set for hearing  (see Doc. 14-2)\n second line  "
    rid = add(con, entry_text=text)
    assert row(con, rid)["entry_text"] == text.strip()


def test_state_is_worked_out_on_write(con):
    held = add(con, doc_id="DOC0001")
    not_held = add(con, doc_id=None, register_stamp="SMP000003", entry_text="Zqnotheld")
    no_paper = add(con, doc_id=None, register_stamp="SMP000003", state="no paper", entry_text="Zqnopaper")
    assert [row(con, i)["state"] for i in (held, not_held, no_paper)] == ["paper held", "paper not held", "no paper"]
    # a person may say what the derivation would say anyway
    assert row(con, add(con, doc_id="DOC0002", state="paper held", entry_text="Zqsame"))["state"] == "paper held"


@pytest.mark.parametrize("kw, word", [
    (dict(doc_id="DOC0001", state="no paper"), "has a paper in the record"),
    (dict(doc_id=None, register_stamp="SMP000003", state="paper held"), "no document"),
    (dict(doc_id=None, register_stamp="SMP000003", state="held"), "paper held, paper not held, no paper"),
])
def test_a_state_that_disagrees_with_the_paper_is_refused(con, kw, word):
    with pytest.raises(ArepoError, match=word):
        add(con, **kw)
    con.rollback()
    assert con.execute("SELECT count(*) FROM docket").fetchone()[0] == 0


def test_a_new_entry_cannot_start_set_aside(con):
    with pytest.raises(ArepoError, match="set aside"):
        add(con, state="set aside")
    con.rollback()


def test_each_entry_needs_a_document_or_a_register_page_and_a_no_paper_entry_still_needs_the_page(con):
    for kw in (dict(doc_id=None), dict(doc_id=None, state="no paper"), dict(doc_id="  ", register_stamp=" ")):
        with pytest.raises(ArepoError, match="register_stamp") as e:
            add(con, **kw)
        assert "doc_id" in str(e.value) and "no paper" in str(e.value) or kw.get("state") is None
        con.rollback()
    assert con.execute("SELECT count(*) FROM docket").fetchone()[0] == 0
    add(con, doc_id=None, register_stamp="SMP000005", state="no paper")        # the page of the register copy is what it points at
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):                  # and the schema says the same, whatever the code does
        con.execute("INSERT INTO docket(docket_id, filed_on, entry_text, entry_kind, state, version, changed_at, changed_by) "
                    "VALUES ('DK9','2025-01-01','x','filing','no paper',1,'t','w')")
    con.rollback()


def test_the_paper_must_be_a_document_in_the_record(con):
    con.execute("INSERT INTO documents(doc_id, case_id, file_name, file_path, added_at, status) "
                "SELECT 'DOC0090', case_id, 'tray.pdf', 'Inbox/tray.pdf', 't', 'received' FROM cases")
    con.commit()
    with pytest.raises(ArepoError, match="DOC0099 isn't a document in this record"):
        add(con, doc_id="DOC0099")
    with pytest.raises(ArepoError, match="DOC0090 is still in the intake tray"):
        add(con, doc_id="DOC0090")
    with pytest.raises(ArepoError, match="isn't a document"):
        add(con, doc_id="a note, N1")                      # a note, front or draft is never the paper
    con.rollback()
    assert con.execute("SELECT count(*) FROM docket").fetchone()[0] == 0


def test_a_stamp_must_belong_to_the_document_it_is_given_with(con):
    for kw, word in ((dict(first_stamp="SMP000003"), "SMP000003 is a page of DOC0002, not of DOC0001"),
                     (dict(last_stamp="SMP000004"), "SMP000004 is a page of DOC0003, not of DOC0001"),
                     (dict(first_stamp="SMP999999"), "SMP999999 isn't a page stamp in the record"),
                     (dict(first_stamp="SMP000002", last_stamp="SMP000001"), "starts after"),
                     (dict(doc_id=None, register_stamp="SMP000003", first_stamp="SMP000003"), "give the doc_id"),
                     (dict(register_stamp="SMP999999"), "isn't a page stamp in the record")):
        with pytest.raises(ArepoError, match=word):
            add(con, **kw)
        con.rollback()
    assert con.execute("SELECT count(*) FROM docket").fetchone()[0] == 0
    ok = add(con, first_stamp="SMP000001", last_stamp="SMP000002", register_stamp="SMP000003")      # a register page of another document is fine
    assert row(con, ok)["register_stamp"] == "SMP000003"


def test_a_register_page_must_be_a_page_of_a_document_in_the_record(con):
    con.execute("INSERT INTO documents(doc_id, case_id, file_name, file_path, added_at, status) "
                "SELECT 'DOC0090', case_id, 'tray.pdf', 'Inbox/tray.pdf', 't', 'received' FROM cases")
    con.execute("INSERT INTO pages(page_id, doc_id, page_num, stamp) VALUES ('PG90', 'DOC0090', 1, 'SMP000090')")
    con.commit()
    with pytest.raises(ArepoError, match="SMP000090.*intake tray"):
        add(con, doc_id=None, register_stamp="SMP000090")
    con.rollback()


def test_the_courts_entry_number_is_unique(con):
    first = add(con, roa_no="12")
    with pytest.raises(ArepoError, match=f"entry number 12 is already {first}"):
        add(con, roa_no="12", entry_text="Zqother")
    with pytest.raises(ArepoError, match="already"):
        add(con, roa_no=" 12 ", entry_text="Zqother")                         # spacing is not a difference
    con.rollback()
    a = add(con, roa_no="A-7", entry_text="Zqseven")
    with pytest.raises(ArepoError, match="already"):
        add(con, roa_no="a-7", entry_text="Zqseven again")                    # nor is case
    con.rollback()
    add(con, roa_no=None, entry_text="Zqno number one")
    add(con, roa_no=None, entry_text="Zqno number two")                        # several with no number are fine
    second = add(con, roa_no="13", entry_text="Zqthirteen")
    with pytest.raises(ArepoError, match=f"entry number 12 is already {first}"):
        dk.update_entry(con, second, who="Hermes", why="renumbered", roa_no="12")
    con.rollback()
    assert a == "DK2" and row(con, second)["roa_no"] == "13"


def test_a_number_held_by_an_entry_out_of_view_is_still_taken_and_names_nothing_of_it(con):
    from erase_helpers import hide
    first = add(con, roa_no="12")
    hide(con, first)
    con.commit()
    with pytest.raises(ArepoError, match="entry number 12 is already used by an entry that was taken out of view") as e:
        add(con, roa_no="12", entry_text="Zqother")
    assert first not in str(e.value)
    con.rollback()


def test_the_date_and_kind_and_words_are_checked(con):
    for kw, word in ((dict(filed_on="2025-02-30"), "real calendar day"), (dict(filed_on="1 March 2025"), "real calendar day"),
                     (dict(filed_on=""), "real calendar day"), (dict(entry_kind="verdict"), "filing, order, minute order"),
                     (dict(entry_text="  "), "register's words"), (dict(who=" "), "who")):
        with pytest.raises(ArepoError, match=word):
            add(con, **kw)
        con.rollback()
    assert row(con, add(con, entry_kind="minute order", entry_text="Zqminute"))["entry_kind"] == "minute order"
    assert row(con, add(con, entry_kind=None, entry_text="Zqdefault"))["entry_kind"] == "not sorted"


def test_links_go_to_things_the_entry_relates_to_and_are_logged_as_links(con):
    fr = con.execute("SELECT front_id FROM fronts WHERE kind = 'front' LIMIT 1").fetchone()[0]
    clock = con.execute("SELECT clock_id FROM clocks LIMIT 1").fetchone()[0]
    rid = add(con, links=[fr, clock])
    assert {r[0] for r in con.execute("SELECT target_id FROM lane_links WHERE from_id = ?", (rid,))} == {fr, clock}
    assert json.loads(audit_rows(con, "docket-link", rid)[0]["detail_json"])["targets"] == [fr, clock]
    assert blocking(con) == 0
    for bad, word in (("ZZ99", "Can't link"), ("DOC0001", "Can't link"), (rid, "itself"), ("SMP000001", "Can't link")):
        with pytest.raises(ArepoError, match=word):
            dk.update_entry(con, rid, who="Hermes", why="more", add_links=[bad])
        con.rollback()
    other = add(con, entry_text="Zqother entry")
    with pytest.raises(ArepoError, match="another docket entry"):
        dk.update_entry(con, rid, who="Hermes", why="more", add_links=[other])
    con.rollback()


# ----------------------------------------------------------------------------------------------------------- updating
def test_updating_adds_a_version_and_keeps_every_earlier_one(con):
    rid = add(con, roa_no="12", party="Plaintiff")
    out = dk.update_entry(con, rid, who="Hermes", why="the register names the other side", party="Defendant")
    assert out["version"] == 2 and out["docket_id"] == rid
    assert row(con, rid)["party"] == "Defendant"
    vs = con.execute("SELECT version, party, why FROM docket_versions WHERE docket_id = ? ORDER BY version", (rid,)).fetchall()
    assert [(v[0], v[1]) for v in vs] == [(1, "Plaintiff"), (2, "Defendant")] and vs[1][2] == "the register names the other side"
    assert json.loads(audit_rows(con, "docket-edit", rid)[0]["detail_json"])["sha256"] == lanes.version_sha(lanes.DOCKET, row(con, rid))
    assert dk.open_one(con, rid, history=True)["versions"][0]["party"] == "Plaintiff"
    assert blocking(con) == 0


def test_an_update_that_changes_nothing_is_refused_and_a_why_is_needed(con):
    rid = add(con)
    with pytest.raises(ArepoError, match="Nothing to change"):
        dk.update_entry(con, rid, who="Hermes", why="same again", party=None)
    with pytest.raises(ArepoError, match="why"):
        dk.update_entry(con, rid, who="Hermes", why=" ", party="X")
    with pytest.raises(ArepoError, match="who"):
        dk.update_entry(con, rid, who="", why="x", party="X")
    with pytest.raises(ArepoError, match="no docket entry DK99"):
        dk.update_entry(con, "DK99", who="Hermes", why="x", party="X")
    con.rollback()
    assert row(con, rid)["version"] == 1


def test_changing_the_paper_works_out_the_state_again(con):
    rid = add(con, doc_id=None, register_stamp="SMP000003")
    assert row(con, rid)["state"] == "paper not held"
    dk.update_entry(con, rid, who="Hermes", why="the paper came in", doc_id="DOC0002", first_stamp="SMP000003")
    assert (row(con, rid)["state"], row(con, rid)["doc_id"]) == ("paper held", "DOC0002")
    dk.update_entry(con, rid, who="Hermes", why="that was the wrong paper", doc_id="", first_stamp="")
    assert (row(con, rid)["state"], row(con, rid)["doc_id"], row(con, rid)["first_stamp"]) == ("paper not held", None, None)
    dk.update_entry(con, rid, who="Hermes", why="the court never put a paper behind it", state="no paper")
    assert row(con, rid)["state"] == "no paper"
    dk.update_entry(con, rid, who="Hermes", why="a paper after all", doc_id="DOC0003")
    assert row(con, rid)["state"] == "paper held"                              # a no-paper entry that gets a paper is held
    assert [v[0] for v in con.execute("SELECT version FROM docket_versions WHERE docket_id = ?", (rid,))] == [1, 2, 3, 4, 5]
    assert blocking(con) == 0


def test_an_update_cannot_leave_an_entry_with_nothing_behind_it_or_a_stamp_on_the_wrong_paper(con):
    rid = add(con, first_stamp="SMP000001")
    with pytest.raises(ArepoError, match="register_stamp"):
        dk.update_entry(con, rid, who="Hermes", why="clear it", doc_id="", first_stamp="")
    with pytest.raises(ArepoError, match="SMP000001 is a page of DOC0001, not of DOC0002"):
        dk.update_entry(con, rid, who="Hermes", why="another paper", doc_id="DOC0002")        # the old stamp stays on the old paper
    with pytest.raises(ArepoError, match="give the doc_id"):
        dk.update_entry(con, rid, who="Hermes", why="no doc", doc_id="", register_stamp="SMP000003")
    con.rollback()
    dk.update_entry(con, rid, who="Hermes", why="another paper, its own page", doc_id="DOC0002", first_stamp="SMP000003")
    assert row(con, rid)["first_stamp"] == "SMP000003"
    assert [r["doc_id"] for r in con.execute("SELECT doc_id FROM docket_versions WHERE docket_id = ? ORDER BY version", (rid,))] == ["DOC0001", "DOC0002"]


def test_setting_an_entry_aside_is_not_done_from_the_plug_but_only_with_andys_yes(con):
    rid = add(con)
    with pytest.raises(ArepoError, match=rf"arepo docket-edit {rid} --state \"set aside\"") as e:
        dk.update_entry(con, rid, who="Hermes", why="the court struck it", state="set aside")
    assert "Andy" in str(e.value)
    con.rollback()
    assert row(con, rid)["state"] == "paper held" and row(con, rid)["version"] == 1
    dk.update_entry(con, rid, who="Andy", why="the court struck it", state="set aside", ticked=True)
    assert row(con, rid)["state"] == "set aside"
    dk.update_entry(con, rid, who="Hermes", why="the register's words corrected", party="Defendant")      # a set-aside entry stays set aside
    assert row(con, rid)["state"] == "set aside"
    dk.update_entry(con, rid, who="Hermes", why="put back into play", state="paper held")                # bringing back needs no yes
    assert row(con, rid)["state"] == "paper held"
    assert blocking(con) == 0


def test_a_set_aside_entry_is_listed_apart_and_not_counted_as_a_live_entry(con):
    a, b = add(con), add(con, entry_text="Zqsecond")
    dk.update_entry(con, b, who="Andy", why="struck", state="set aside", ticked=True)
    live = dk.list_docket(con, state="live")
    assert [e["docket_id"] for e in live["entries"]] == [a]
    assert {e["docket_id"] for e in dk.list_docket(con, state="all")["entries"]} == {a, b}
    assert dk.list_docket(con)["counts"] == {"paper held": 1, "set aside": 1}


# --------------------------------------------------------------------------------------------------- the list and the page
def test_the_list_is_in_date_order_filtered_and_leaves_out_what_is_out_of_view(con):
    from erase_helpers import hide
    c = add(con, filed_on="2025-05-01", roa_no="3", entry_text="Zqthird")
    a = add(con, filed_on="2025-03-01", roa_no="1", entry_text="Zqfirst")
    b = add(con, filed_on="2025-03-01", roa_no="2", entry_text="Zqsecond", doc_id=None, register_stamp="SMP000003")
    assert [e["docket_id"] for e in dk.list_docket(con)["entries"]] == [a, b, c]
    assert [e["docket_id"] for e in dk.list_docket(con, from_date="2025-03-02")["entries"]] == [c]
    assert [e["docket_id"] for e in dk.list_docket(con, to_date="2025-03-01")["entries"]] == [a, b]
    assert [e["docket_id"] for e in dk.list_docket(con, state="paper not held")["entries"]] == [b]
    with pytest.raises(ArepoError, match="paper held, paper not held, no paper, set aside"):
        dk.list_docket(con, state="zzz")
    with pytest.raises(ArepoError, match="real calendar day"):
        dk.list_docket(con, from_date="March")
    hide(con, a)
    con.commit()
    assert [e["docket_id"] for e in dk.list_docket(con)["entries"]] == [b, c]
    assert dk.list_docket(con)["entries"][0]["entry_text"] == "Zqsecond"
    assert "not a fact" in dk.list_docket(con)["note"]


def test_the_page_of_an_entry_says_what_it_rests_on_and_that_it_is_not_a_fact(con):
    fr = con.execute("SELECT front_id FROM fronts WHERE kind = 'front' LIMIT 1").fetchone()[0]
    rid = add(con, first_stamp="SMP000001", links=[fr], roa_no="5")
    page = dk.open_one(con, rid)
    assert page["docket_id"] == rid and page["version"] == 1 and "not a fact" in page["note"]
    assert page["paper"] == {"doc_id": "DOC0001", "in_the_record": True, "file_name": "letter_one.pdf"}
    assert [l["id"] for l in page["links"]] == [fr] and page["links"][0]["is"] == "front"
    assert [v["version"] for v in page["versions"]] == [1]
    with pytest.raises(ArepoError, match="no docket entry DK99"):
        dk.open_one(con, "DK99")


# ------------------------------------------------------------------------------------------------------ bulk: all or none
def entries(n=3, start=100, **over):
    return [{"entry_text": f"Zqbulk line {i}", "filed_on": f"2025-04-0{i}", "roa_no": str(start + i), "doc_id": "DOC0001", **over} for i in range(1, n + 1)]


def test_a_bulk_add_writes_every_entry_or_none(con):
    out = dk.add_entries(con, entries(3), who="Hermes")
    assert out["added"] == ["DK1", "DK2", "DK3"] and out["states"] == {"paper held": 3}
    assert [row(con, i)["roa_no"] for i in out["added"]] == ["101", "102", "103"]
    assert blocking(con) == 0
    n_audit = con.execute("SELECT count(*) FROM audit").fetchone()[0]
    bad = entries(5, start=200)
    bad[1]["filed_on"] = "2025-13-45"
    bad[3]["doc_id"] = "DOC0099"
    bad[4]["roa_no"] = "101"                                                  # also taken already
    with pytest.raises(ArepoError, match="Nothing was added") as e:
        dk.add_entries(con, bad, who="Hermes")
    msg = str(e.value)
    assert "Entry 2" in msg and "Entry 4" in msg and "Entry 5" in msg and "Entry 1" not in msg and "Entry 3" not in msg   # every bad one is named
    assert con.execute("SELECT count(*) FROM docket").fetchone()[0] == 3
    assert con.execute("SELECT count(*) FROM audit").fetchone()[0] == n_audit
    assert dk.add_entries(con, entries(1, start=700), who="Hermes")["added"] == ["DK4"]       # no number was used up by the failure


def test_a_bulk_add_refuses_a_repeated_court_number_inside_the_batch_and_over_a_hundred(con):
    rows = entries(3)
    rows[2]["roa_no"] = rows[0]["roa_no"]
    with pytest.raises(ArepoError, match="Entry 3.*already entry 1 of this batch|Entry 3.*twice"):
        dk.add_entries(con, rows, who="Hermes")
    with pytest.raises(ArepoError, match="101 at once is more than 100"):
        dk.add_entries(con, [{"entry_text": f"x{i}", "filed_on": "2025-01-01", "doc_id": "DOC0001", "roa_no": str(i)} for i in range(101)], who="Hermes")
    with pytest.raises(ArepoError, match="Nothing to add"):
        dk.add_entries(con, [], who="Hermes")
    with pytest.raises(ArepoError, match="Entry 1.*unknown|Entry 1.*roman"):
        dk.add_entries(con, [{"entry_text": "x", "filed_on": "2025-01-01", "doc_id": "DOC0001", "roman_no": "iii"}], who="Hermes")
    assert con.execute("SELECT count(*) FROM docket").fetchone()[0] == 0
    ok = dk.add_entries(con, [{"entry_text": f"x{i}", "filed_on": "2025-01-01", "doc_id": "DOC0001", "roa_no": str(i)} for i in range(100)], who="Hermes")
    assert len(ok["added"]) == 100


def test_a_bulk_add_logs_one_line_with_only_ids_and_fingerprints(con):
    out = dk.add_entries(con, entries(2, party="Zqparty name"), who="Hermes")
    lines = audit_rows(con, "docket-load")
    assert len(lines) == 1
    d = json.loads(lines[0]["detail_json"])
    assert set(d["sha256"]) == set(out["added"]) == set(d["stamps"])
    for i in out["added"]:
        assert d["sha256"][i] == lanes.version_sha(lanes.DOCKET, row(con, i))
    assert "Zqbulk" not in lines[0]["detail_json"] and "Zqparty" not in lines[0]["detail_json"]
    assert not audit_rows(con, "docket-add")                                    # one line for the lot, as drafts-seed does
    assert blocking(con) == 0


# --------------------------------------------------------------------------------------------------------------- the CSV
HEADER = ["roa_no", "filed_on", "entry_text", "entry_kind", "party", "doc_id", "first_stamp", "last_stamp", "register_stamp", "state", "came_from"]


def write_csv(path, rows, header=HEADER, bom=False):
    with open(path, "w", newline="", encoding="utf-8-sig" if bom else "utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    return str(path)


GOOD = [["1", "2025-03-01", "Zqcsv complaint filed", "filing", "Plaintiff", "DOC0001", "SMP000001", "SMP000002", "", "", "from a made-up portal read"],
        ["2", "2025-03-05", "Zqcsv summons issued", "notice", "", "", "", "", "SMP000003", "", ""],
        ["3", "2025-03-09", "Zqcsv minute order", "minute order", "Court", "", "", "", "SMP000003", "no paper", ""]]


def snapshot(con):
    return {t: [tuple(r) for r in con.execute(f"SELECT * FROM {t} ORDER BY 1, 2")] for t in ("docket", "docket_versions", "audit", "lane_links", "search_index")}


def test_the_csv_dry_run_changes_nothing_and_says_exactly_what_the_real_run_does(con, tmp_path):
    path = write_csv(tmp_path / "register.csv", GOOD)
    before = snapshot(con)
    dry = dk.load_csv(con, path, who="Andy", dry_run=True)
    assert snapshot(con) == before and not con.in_transaction
    real = dk.load_csv(con, path, who="Andy")
    assert dry["dry_run"] is True and real["dry_run"] is False
    assert {k: v for k, v in dry.items() if k != "dry_run"} == {k: v for k, v in real.items() if k != "dry_run"}
    assert real["added"] == ["DK1", "DK2", "DK3"] and real["states"] == {"paper held": 1, "paper not held": 1, "no paper": 1}
    assert [row(con, i)["entry_text"] for i in real["added"]] == ["Zqcsv complaint filed", "Zqcsv summons issued", "Zqcsv minute order"]
    assert row(con, "DK2")["doc_id"] is None and row(con, "DK2")["party"] is None and row(con, "DK1")["came_from"] == "from a made-up portal read"
    assert blocking(con) == 0


def test_the_csv_dry_run_and_the_real_run_refuse_the_same_file_in_the_same_words_and_write_nothing(con, tmp_path):
    rows = [list(r) for r in GOOD]
    rows[0][1] = "2025-02-30"
    rows[1][5], rows[1][8] = "", ""                    # neither a document nor a register page
    rows[2][0] = "1"                                   # the court number of line 2 again
    path = write_csv(tmp_path / "bad.csv", rows)
    before = snapshot(con)
    msgs = []
    for dry in (True, False):
        with pytest.raises(ArepoError) as e:
            dk.load_csv(con, path, who="Andy", dry_run=dry)
        msgs.append(str(e.value))
        assert snapshot(con) == before and not con.in_transaction
    assert msgs[0] == msgs[1]
    for line in ("Line 2", "Line 3", "Line 4"):                  # line 1 is the header
        assert line in msgs[0]
    assert "Nothing was recorded" in msgs[0]


def test_a_csv_with_the_wrong_columns_or_nothing_in_it_is_refused(con, tmp_path):
    for header, rows, word in ((HEADER + ["colour"], [], "colour"), (["filed_on", "doc_id"], [["2025-01-01", "DOC0001"]], "entry_text"),
                               (HEADER, [], "no entries"), (HEADER + ["entry_text"], [], "twice")):
        path = write_csv(tmp_path / "x.csv", rows, header=header)
        for dry in (True, False):
            with pytest.raises(ArepoError, match=word):
                dk.load_csv(con, path, who="Andy", dry_run=dry)
    with pytest.raises(ArepoError, match="isn't there|No such"):
        dk.load_csv(con, str(tmp_path / "missing.csv"), who="Andy")
    assert con.execute("SELECT count(*) FROM docket").fetchone()[0] == 0


def test_a_csv_row_cannot_be_set_aside_and_a_byte_order_mark_is_fine(con, tmp_path):
    rows = [list(r) for r in GOOD[:1]]
    rows[0][9] = "set aside"
    with pytest.raises(ArepoError, match="set aside"):
        dk.load_csv(con, write_csv(tmp_path / "a.csv", rows), who="Andy")
    path = write_csv(tmp_path / "b.csv", GOOD, bom=True)
    assert dk.load_csv(con, path, who="Andy")["added"] == ["DK1", "DK2", "DK3"]


def test_the_load_log_line_carries_only_ids_and_fingerprints_never_the_entry_text(con, tmp_path):
    path = write_csv(tmp_path / "register.csv", GOOD)
    rep = dk.load_csv(con, path, who="Andy")
    lines = audit_rows(con, "docket-load")
    assert len(lines) == 1
    detail = lines[0]["detail_json"]
    d = json.loads(detail)
    assert set(d["sha256"]) == set(rep["added"]) and d["count"] == 3
    assert all(re.fullmatch(r"[0-9a-f]{64}", v) for v in list(d["sha256"].values()) + list(d["stamps"].values()) + [d["csv_sha256"]])
    for word in ("Zqcsv", "Plaintiff", "portal", "summons", "register.csv", "SMP0000", "DOC000"):
        assert word not in detail, word
    allowed = {"count", "csv_sha256", "sha256", "stamps"}
    assert set(d) == allowed
    assert lines[0]["object_id"] is None and lines[0]["actor"] == "Andy"
    for i in rep["added"]:                                                    # each row's version 1 is vouched for by this one line
        assert d["sha256"][i] == lanes.version_sha(lanes.DOCKET, row(con, i))
    assert blocking(con) == 0


def test_a_csv_entry_changed_behind_arepos_back_is_caught_against_the_load_line(con, tmp_path):
    rep = dk.load_csv(con, write_csv(tmp_path / "r.csv", GOOD), who="Andy")
    force(con, "UPDATE docket SET entry_text = 'Zqaltered' WHERE docket_id = ?", (rep["added"][0],))
    force(con, "UPDATE docket_versions SET entry_text = 'Zqaltered' WHERE docket_id = ?", (rep["added"][0],))
    text, n, _ = run_check(con, files=False)
    assert n >= 1 and rep["added"][0] in text


# --------------------------------------------------------------------------------------------------------- the checker
def test_the_check_catches_a_row_changed_behind_arepos_back(con):
    rid = add(con)
    assert blocking(con) == 0
    force(con, "UPDATE docket SET party = 'Somebody else' WHERE docket_id = ?", (rid,))
    text, n, _ = run_check(con, files=False)
    assert n >= 1 and rid in text
    force(con, "UPDATE docket_versions SET party = 'Somebody else' WHERE docket_id = ?", (rid,))
    text, n, _ = run_check(con, files=False)
    assert n >= 1 and rid in text                                             # both tables agree with each other; the log does not


def test_the_check_catches_a_stamp_that_is_not_a_page_of_the_document(con):
    rid = add(con, first_stamp="SMP000001")
    assert blocking(con) == 0
    force(con, "UPDATE docket SET first_stamp = 'SMP000003' WHERE docket_id = ?", (rid,), revouch=())
    assert any(rid in p and "SMP000003" in p and "DOC0002" in p for p in dk.problems(con))
    text, n, _ = run_check(con, files=False)
    assert n >= 1 and "SMP000003" in text


def test_the_check_reports_the_doc_and_stamp_problems_each_in_plain_words(con):
    a = add(con, first_stamp="SMP000001", last_stamp="SMP000002", entry_text="Zqa")
    b = add(con, doc_id=None, register_stamp="SMP000003", entry_text="Zqb")
    c = add(con, doc_id="DOC0002", entry_text="Zqc")
    d = add(con, entry_text="Zqd", doc_id="DOC0003")
    e = add(con, entry_text="Zqe", doc_id="DOC0004")
    assert dk.problems(con) == [] and blocking(con) == 0
    force(con, "UPDATE docket SET doc_id = 'DOC0099' WHERE docket_id = ?", (a,))                      # a paper that isn't there
    force(con, "UPDATE docket SET register_stamp = 'SMP999999' WHERE docket_id = ?", (b,))            # a register page that isn't a page
    force(con, "UPDATE docket SET state = 'paper not held' WHERE docket_id = ?", (c,))                # a state that disagrees with the paper
    force(con, "UPDATE documents SET status = 'received' WHERE doc_id = 'DOC0003'")                   # a paper gone back to the tray
    force(con, "UPDATE docket SET first_stamp = 'SMP000006', last_stamp = 'SMP000005' WHERE docket_id = ?", (e,))  # backwards
    p = dk.problems(con)
    joined = "\n".join(p)
    assert re.search(rf"{a}.*DOC0099.*isn't a document in the record", joined)
    assert re.search(rf"{b}.*SMP999999.*isn't a page", joined)
    assert re.search(rf"{c}.*paper not held.*DOC0002.*paper held", joined)
    assert re.search(rf"{d}.*DOC0003.*intake tray|{d}.*DOC0003.*isn't a document in the record", joined)
    assert re.search(rf"{e}.*starts after", joined)
    text, n, _ = run_check(con, files=False)
    assert n >= len(p) and all(x in text for x in (a, b, c, d, e))


def test_the_check_reports_an_entry_with_neither_a_document_nor_a_register_page(con):
    rid = add(con)
    con.execute("PRAGMA ignore_check_constraints = ON")
    force(con, "UPDATE docket SET doc_id = NULL, state = 'paper not held' WHERE docket_id = ?", (rid,))
    con.execute("PRAGMA ignore_check_constraints = OFF")
    p = dk.problems(con)
    assert any(rid in x and "neither" in x and "register_stamp" in x for x in p)
    assert blocking(con) >= 1


def test_the_check_finds_a_court_number_used_twice_and_a_date_that_is_not_one(con):
    a, b = add(con, roa_no="12", entry_text="Zqa"), add(con, roa_no="13", entry_text="Zqb")
    force(con, "DROP INDEX docket_roa_no")                                     # whoever holds the file can do this
    force(con, "UPDATE docket SET roa_no = ' 12' WHERE docket_id = ?", (b,))
    force(con, "UPDATE docket SET filed_on = '2025-02-31' WHERE docket_id = ?", (a,))
    joined = "\n".join(dk.problems(con))
    assert re.search(rf"{a}.*{b}.*entry number 12|{b}.*{a}.*entry number 12", joined)
    assert re.search(rf"{a}.*2025-02-31.*calendar day", joined)


def test_things_to_know_count_entries_with_no_paper_held_and_hearings_with_no_clock(con):
    assert dk.counts(con) == {}                                                # nothing to say about an empty docket
    clock = con.execute("SELECT clock_id FROM clocks LIMIT 1").fetchone()[0]
    add(con, entry_text="Zqfiled")
    add(con, entry_text="Zqwaiting", doc_id=None, register_stamp="SMP000003")
    h1 = add(con, entry_text="Zqhearing one", entry_kind="hearing set")
    add(con, entry_text="Zqhearing two", entry_kind="hearing set", links=[clock])
    assert dk.counts(con) == {"entries": 4, "paper not held": 1, "hearing set with no clock linked": 1}
    text, n, reported = run_check(con, files=False)
    assert n == 0 and reported["tables"]["docket"]["entries"] == 4
    assert "docket: 4 entries, 1 paper not held, 1 hearing set with no clock linked" in text
    s = dk.summary(con)
    assert s == {"entries": 4, "paper_not_held": 1, "latest_filed_on": "2025-03-01"}
    assert h1


# ----------------------------------------------------------------------------------------------------- since last time
def test_what_moved_buckets_every_docket_action_and_progress_lists_them(con, tmp_path):
    from arepo import progress
    rep = dk.load_csv(con, write_csv(tmp_path / "r.csv", GOOD), who="Andy")
    one = add(con, entry_text="Zqone more")
    dk.update_entry(con, one, who="Hermes", why="x", party="Defendant")
    clock = con.execute("SELECT clock_id FROM clocks LIMIT 1").fetchone()[0]
    dk.update_entry(con, rep["added"][0], who="Hermes", why="hung on a clock", add_links=[clock])
    moved = progress._what_moved(con, 0)["tables"]
    assert set(moved["docket"]) == set(rep["added"]) | {one}
    prog = progress.progress(con, who="Andy", mark=False)
    changed = prog["workbench"]["docket_changed"]
    assert changed["count"] == 4 and {i["docket_id"] for i in changed["items"]} == set(rep["added"]) | {one}
    assert all("entry_text" not in i for i in changed["items"])


def test_nothing_moved_says_nothing(con):
    from arepo import progress
    assert "docket_changed" not in progress.progress(con, who="Andy", mark=False)["workbench"]


# ------------------------------------------------------------------------------------------------------------- the plug
def call(server, tool, **args):
    return json.loads(asyncio.run(server.call_tool(tool, args)).content[0].text)


@pytest.fixture
def server(lanes_db):
    from arepo import plug
    c = connect(lanes_db)
    move_in(c, who="Andy")
    c.commit()
    c.close()
    return plug.build_server(lanes_db)


def test_the_plug_has_the_docket_tools_with_the_agreed_names(server):
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert {"list_docket", "open_docket_entry", "add_docket_entry", "add_docket_entries", "update_docket_entry"} <= names


def test_the_plug_adds_lists_opens_and_updates_an_entry(server):
    out = call(server, "add_docket_entry", entry_text="Zqplug register line", filed_on="2025-06-01", filed_by="Hermes", roa_no="9",
               entry_kind="order", doc_id="DOC0002", first_stamp="SMP000003")["result"]
    assert out["docket_id"] == "DK1" and out["state"] == "paper held" and "not a fact" in out["message"]
    listed = call(server, "list_docket")["result"]
    assert [e["docket_id"] for e in listed["entries"]] == ["DK1"] and listed["counts"] == {"paper held": 1}
    opened = call(server, "open_docket_entry", docket_id="DK1")["result"]
    assert opened["entry_text"] == "Zqplug register line" and opened["paper"]["in_the_record"] is True
    upd = call(server, "update_docket_entry", docket_id="DK1", why="register's party added", filed_by="Hermes", party="Plaintiff")["result"]
    assert upd["version"] == 2
    assert call(server, "open_docket_entry", docket_id="DK1", history=True)["result"]["versions"][0]["entry_text"] == "Zqplug register line"
    via = call(server, "open_by_number", item_id="DK1")["result"]
    assert via["docket_id"] == "DK1" and "not a fact" in via["note"]
    assert call(server, "list_docket", from_date="2025-07-01")["result"]["entries"] == []


def test_the_plug_refuses_in_plain_words_and_changes_nothing(server, lanes_db):
    err = call(server, "add_docket_entry", entry_text="Zq", filed_on="2025-06-01", filed_by="Hermes")["error"]
    assert "register_stamp" in err
    err = call(server, "add_docket_entry", entry_text="Zq", filed_on="2025-06-01", filed_by="Hermes", doc_id="DOC0001", state="set aside")["error"]
    assert "set aside" in err
    call(server, "add_docket_entry", entry_text="Zq", filed_on="2025-06-01", filed_by="Hermes", doc_id="DOC0001")
    err = call(server, "update_docket_entry", docket_id="DK1", why="x", filed_by="Hermes", state="set aside")["error"]
    assert "arepo docket-edit DK1" in err and "Andy" in err
    assert connect(lanes_db).execute("SELECT state, version FROM docket").fetchall()[0][:] == ("paper held", 1)


def test_the_plug_bulk_add_is_all_or_none(server, lanes_db):
    good = [{"entry_text": "Zqa", "filed_on": "2025-06-01", "doc_id": "DOC0001", "roa_no": "1"},
            {"entry_text": "Zqb", "filed_on": "2025-06-02", "register_stamp": "SMP000003", "roa_no": "2"}]
    err = call(server, "add_docket_entries", entries=good + [{"entry_text": "Zqc", "filed_on": "nope", "doc_id": "DOC0001"}], filed_by="Hermes")["error"]
    assert "Nothing was added" in err and "Entry 3" in err
    assert connect(lanes_db).execute("SELECT count(*) FROM docket").fetchone()[0] == 0
    out = call(server, "add_docket_entries", entries=good, filed_by="Hermes")["result"]
    assert out["added"] == ["DK1", "DK2"] and out["states"] == {"paper held": 1, "paper not held": 1}


# ---------------------------------------------------------------------------------------------- the command-line verbs
def run_cli(db, *argv):
    from arepo.cli import main
    return main([argv[0], "--db", db, *argv[1:]])


def test_the_command_line_adds_lists_loads_and_sets_aside(lanes_db, tmp_path, capsys):
    c = connect(lanes_db)
    move_in(c, who="Andy")
    c.commit()
    c.close()
    assert run_cli(lanes_db, "docket-add", "--entry-text", "Zqcli register line", "--filed-on", "2025-06-01", "--doc", "DOC0001",
                   "--first-stamp", "SMP000001", "--kind", "filing", "--roa-no", "50", "--who", "Hermes") == 0
    assert "Added DK1" in capsys.readouterr().out
    path = write_csv(tmp_path / "r.csv", GOOD)
    assert run_cli(lanes_db, "docket-load", "--csv", path, "--dry-run", "--who", "Andy") == 0
    out = capsys.readouterr().out
    assert "Dry run, nothing recorded" in out and "3 entries" in out
    assert connect(lanes_db).execute("SELECT count(*) FROM docket").fetchone()[0] == 1
    assert run_cli(lanes_db, "docket-load", "--csv", path, "--who", "Andy") == 0
    assert "Recorded 3 entries" in capsys.readouterr().out
    assert run_cli(lanes_db, "docket") == 0
    out = capsys.readouterr().out
    assert " DK1  " in out and " DK4  " in out and "Zqcli register line" in out and "not a fact" in out
    assert run_cli(lanes_db, "docket", "--state", "no paper") == 0
    out = capsys.readouterr().out
    assert " DK4  " in out and " DK1  " not in out
    assert run_cli(lanes_db, "docket-edit", "DK1", "--state", "set aside", "--why", "the court struck it", "--who", "Andy") == 0
    assert connect(lanes_db).execute("SELECT state FROM docket WHERE docket_id = 'DK1'").fetchone()[0] == "set aside"
    assert run_cli(lanes_db, "docket-edit", "DK2", "--party", "Zqdefendant", "--first-stamp", "", "--why", "party added", "--who", "Hermes", "--link", "FR1") == 0
    r = connect(lanes_db).execute("SELECT party, first_stamp, version FROM docket WHERE docket_id = 'DK2'").fetchone()
    assert tuple(r) == ("Zqdefendant", None, 2)
    assert run_cli(lanes_db, "docket-add", "--entry-text", "Zq", "--filed-on", "2025-06-01", "--who", "Hermes") == 2        # refused, in words
    assert "register_stamp" in capsys.readouterr().err


# --------------------------------------------------------------------------------------- the module stays on the workbench
def test_the_docket_module_never_writes_a_clock():
    import inspect
    src = inspect.getsource(dk)
    assert not re.search(r"INSERT\s+INTO\s+clocks|UPDATE\s+clocks|propose_clock|accept\(", src, re.I)


def test_a_docket_row_cannot_be_the_source_of_a_fact(con):
    from arepo import record
    rid = add(con)
    with pytest.raises(ArepoError, match="not part of the record|aren't in this record"):
        record.propose_fact(con, date_text="2025-01-01", title="T", body="B", sources=[rid], proposed_by="Hermes")
    con.rollback()
