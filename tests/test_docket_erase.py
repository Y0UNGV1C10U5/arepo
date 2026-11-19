"""Part PA: taking a docket row out of view and erasing it for good, end to end, with rows made by the docket module itself.

P0 built the registries (hidden.KINDS, the paper columns, erase's blockers); these tests prove the docket honours them: a row taken out
leaves its paper alone; a paper taken out takes its rows with it (each its own take-out row, each in the preview); bringing the paper
back brings them back; an erase of a paper is refused until its rows are named, and then they go as named items, with their words gone
from every table, from search and from the file's own bytes. Made-up data only."""
import json

import pytest

from arepo import erase, hidden, lanes, search
from arepo.check import run_check
from arepo.db import ArepoError, connect, next_id, verify_audit
from arepo.movein import move_in
from arepo.tables import docket as dk
from erase_helpers import WHY, erase_now, hide, places, tables_naming


@pytest.fixture
def con(lanes_db):
    c = connect(lanes_db)
    move_in(c, who="Andy")
    c.commit()
    return c


def add(con, **kw):
    base = dict(entry_text="Zqerase made-up register line.", filed_on="2025-03-01", who="Hermes", doc_id="DOC0003")
    return dk.add_entry(con, **{**base, **kw})


def clean(con):
    return run_check(con, files=False)[1] == 0 and erase.problems(con) == [] and verify_audit(con)[1] is None


# ----------------------------------------------------------------------------------------- taking a row out of view
def test_taking_a_docket_row_out_leaves_its_document_and_pages_untouched_and_it_comes_back_whole(con):
    rid = add(con, first_stamp="SMP000004", roa_no="7")
    other = add(con, entry_text="Zqother stays", doc_id="DOC0003", roa_no="8")
    sha = hidden.words_sha(con, "docket entry", rid)
    p = hidden.preview(con, [rid])
    assert [i["id"] for i in p["items"]] == [rid] and "Zqerase" not in json.dumps(p)       # the row alone; ids and kinds, never its words
    hide(con, rid)
    con.commit()
    assert hidden.is_hidden(con, rid) and not hidden.is_hidden(con, "DOC0003") and not hidden.is_hidden(con, "SMP000004")
    assert con.execute("SELECT status FROM documents WHERE doc_id = 'DOC0003'").fetchone()[0] == "in record"
    assert search.search(con, "Zqerase") == [] and [h["id"] for h in search.search(con, "Zqother")] == [other]
    assert [e["docket_id"] for e in dk.list_docket(con)["entries"]] == [other]
    assert dk.counts(con)["entries"] == 1
    for call in (lambda: dk.open_one(con, rid), lambda: dk.update_entry(con, rid, who="Hermes", why="x", party="X")):
        with pytest.raises(ArepoError, match="taken out of view"):
            call()
    con.rollback()
    with pytest.raises(ArepoError, match="already used by an entry that was taken out of view"):      # its number is still held
        add(con, roa_no="7", entry_text="Zqagain")
    con.rollback()
    assert clean(con)
    hidden.bring_back(con, rid, who="Andy", why="put it back")
    con.commit()
    assert hidden.words_sha(con, "docket entry", rid) == sha and dk.open_one(con, rid)["version"] == 1
    assert [h["id"] for h in search.search(con, "Zqerase")] == [rid] and clean(con)


def test_a_row_edited_before_it_went_out_comes_back_at_its_latest_version(con):
    rid = add(con)
    dk.update_entry(con, rid, who="Hermes", why="party added", party="Zqparty")
    hide(con, rid)
    hidden.bring_back(con, rid, who="Andy", why="back")
    con.commit()
    assert dk.open_one(con, rid)["party"] == "Zqparty" and dk.open_one(con, rid)["version"] == 2 and clean(con)


# ---------------------------------------------------------------------------- taking the paper out takes its rows with it
def seed(con):
    ids = {"held": add(con, roa_no="1", first_stamp="SMP000004", last_stamp="SMP000004", entry_text="Zqheld row"),
           "register": add(con, roa_no="2", doc_id=None, register_stamp="SMP000004", state="no paper", entry_text="Zqregister row"),
           "elsewhere": add(con, roa_no="3", doc_id="DOC0002", entry_text="Zqelsewhere row"),
           "reg_elsewhere": add(con, roa_no="4", doc_id="DOC0002", register_stamp="SMP000003", entry_text="Zqother register row")}
    con.commit()
    return ids


def test_taking_a_document_out_lists_the_docket_rows_resting_on_it_and_takes_each_out_with_its_own_row(con):
    ids = seed(con)
    goes = {ids["held"], ids["register"]}
    p = hidden.preview(con, ["DOC0003"])
    assert {i["id"] for i in p["items"]} == {"DOC0003"} | goes
    assert {e["id"]: e["kind"] for e in next(i for i in p["items"] if i["id"] == "DOC0003")["with_it"]} == {i: "docket entry" for i in goes}
    assert "Zqheld" not in json.dumps(p) and "Zqregister" not in json.dumps(p)
    out = hidden.take_out(con, ["DOC0003"], who="Andy", why="put out of view", preview_sha256=p["preview_sha256"])
    con.commit()
    assert {t["id"] for t in out["taken_out"]} == {"DOC0003"} | goes
    for i in goes:
        row = con.execute("SELECT * FROM taken_out WHERE item_id = ? ORDER BY seq DESC", (i,)).fetchone()
        assert row["change"] == "out of view" and json.loads(row["detail_json"])["with"] == "DOC0003"
        assert hidden.is_hidden(con, i) and search.search(con, i) == []
    assert not hidden.is_hidden(con, ids["elsewhere"]) and not hidden.is_hidden(con, ids["reg_elsewhere"])
    assert {e["docket_id"] for e in dk.list_docket(con)["entries"]} == {ids["elsewhere"], ids["reg_elsewhere"]}
    assert search.search(con, "Zqheld") == [] and search.search(con, "Zqregister") == []
    assert clean(con)
    back = hidden.bring_back(con, "DOC0003", who="Andy", why="put it back")
    con.commit()
    assert set(back.get("brought_back_with", [])) == goes
    assert {e["docket_id"] for e in dk.list_docket(con)["entries"]} == set(ids.values())
    assert [h["id"] for h in search.search(con, "Zqheld")] == [ids["held"]] and clean(con)


def test_a_row_made_after_the_preview_is_not_swept_out_unseen(con):
    ids = seed(con)
    p = hidden.preview(con, ["DOC0003"])
    add(con, roa_no="9", entry_text="Zqlate row")
    with pytest.raises(ArepoError, match="out of date"):
        hidden.take_out(con, ["DOC0003"], who="Andy", why="put out of view", preview_sha256=p["preview_sha256"])
    con.rollback()
    assert not any(hidden.is_hidden(con, i) for i in ids.values())


def test_a_new_row_cannot_be_made_on_a_document_that_is_out_of_view(con):
    hide(con, "DOC0003")
    con.commit()
    with pytest.raises(ArepoError, match="taken out of view"):
        add(con, doc_id="DOC0003")
    with pytest.raises(ArepoError, match="taken out of view"):
        add(con, doc_id=None, register_stamp="SMP000004")
    con.rollback()


# ------------------------------------------------------------------------------------------------------ erasing for good
def test_erasing_a_document_is_refused_until_its_docket_rows_are_named_and_then_they_go_as_named_items(con):
    ids = seed(con)
    goes = {ids["held"], ids["register"]}
    hide(con, "DOC0003")
    con.commit()
    p = erase.preview(con, ["DOC0003"])
    assert {b["id"] for b in p["blocked_by"]} == goes and {b["side"] for b in p["blocked_by"]} == {"table"}
    with pytest.raises(ArepoError, match="can't be erased yet"):
        erase.erase(con, ["DOC0003"], who="Andy", why=WHY, preview_sha256=p["preview_sha256"])
    con.rollback()
    every = ["DOC0003"] + sorted(goes)
    p = erase.preview(con, every)
    assert p["blocked_by"] == []
    erase.erase(con, every, who="Andy", why=WHY, preview_sha256=p["preview_sha256"])
    left = {r[0] for r in con.execute("SELECT docket_id FROM docket")}
    assert left == {ids["elsewhere"], ids["reg_elsewhere"]}
    assert con.execute("SELECT count(*) FROM docket_versions WHERE docket_id IN (?, ?)", tuple(goes)).fetchone()[0] == 0
    assert tables_naming(con, "DOC0003") == [] and tables_naming(con, "SMP000004") == []
    for i in goes:
        assert tables_naming(con, i) == [] and con.execute("SELECT change FROM taken_out WHERE item_id = ? ORDER BY seq DESC", (i,)).fetchone()[0] == "erased"
    assert clean(con)
    assert next_id(con, "docket", "docket_id", "DK") == "DK5"                         # DK1 and DK2 are never given out again
    new = add(con, roa_no="1", doc_id="DOC0002", entry_text="Zqnew")
    assert new == "DK5"


def test_the_words_of_an_erased_row_are_gone_from_every_table_search_the_log_and_the_file(con, lanes_db, tmp_path):
    import csv
    path = tmp_path / "r.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["roa_no", "filed_on", "entry_text", "party", "doc_id", "came_from"])
        w.writerow(["21", "2025-03-01", "Zqloadedword register line", "Zqpartyword", "DOC0003", "Zqcamefromword"])
    rep = dk.load_csv(con, str(path), who="Andy")
    rid = rep["added"][0]
    dk.update_entry(con, rid, who="Hermes", why="the register's other words", entry_text="Zqeditedword register line", add_links=["FR1"])
    con.commit()
    assert places(lanes_db, "Zqloadedword") >= 1                                       # the first version's words are kept in the versions table
    erase_now(con, ["DOC0003", rid])
    con.commit()
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    for word in ("Zqloadedword", "Zqeditedword", "Zqpartyword", "Zqcamefromword"):
        assert places(lanes_db, word) == 0, word
    assert search.search(con, "Zqeditedword") == [] and tables_naming(con, rid) == []
    lines = [r for r in con.execute("SELECT * FROM audit WHERE object_id = ? OR detail_json LIKE ?", (rid, f'%"{rid}"%'))]
    load = [r for r in lines if r["action"] == "docket-load"]
    assert len(load) == 1 and rid in json.loads(load[0]["detail_json"])["sha256"]       # the load line stays: ids and fingerprints only
    for r in lines:
        if r["action"] not in ("docket-load", "take-out", "bring-back"):
            assert json.loads(r["detail_json"]).keys() == {"taken out"}                 # every other line of the row is blanked
    assert clean(con)


def test_erasing_a_row_alone_leaves_its_document_and_its_other_rows(con):
    ids = seed(con)
    erase_now(con, [ids["held"]])
    con.commit()
    assert {r[0] for r in con.execute("SELECT docket_id FROM docket")} == set(ids.values()) - {ids["held"]}
    assert con.execute("SELECT count(*) FROM documents WHERE doc_id = 'DOC0003'").fetchone()[0] == 1
    assert tables_naming(con, ids["held"]) == [] and clean(con)


def test_a_row_that_names_a_register_page_blocks_the_erase_of_that_document_too(con):
    ids = seed(con)                      # ids["reg_elsewhere"] rests on DOC0002 and also names SMP000003, a page of DOC0002
    hide(con, "DOC0002")
    con.commit()
    p = erase.preview(con, ["DOC0002"])
    assert {b["id"] for b in p["blocked_by"] if b["side"] == "table"} == {ids["elsewhere"], ids["reg_elsewhere"]}


def test_a_row_that_once_named_a_document_and_now_names_another_does_not_stop_the_first_erasing(con):
    """Claude's P4: the cascade looks only at what a row says now; old versions hold the id and no words."""
    rid = add(con, doc_id="DOC0003", first_stamp="SMP000004", entry_text="Zqmoved row")
    dk.update_entry(con, rid, who="Hermes", why="it was the other paper", doc_id="DOC0002", first_stamp="SMP000003")
    con.commit()
    assert [r[0] for r in con.execute("SELECT doc_id FROM docket_versions WHERE docket_id = ? ORDER BY version", (rid,))] == ["DOC0003", "DOC0002"]
    p = hidden.preview(con, ["DOC0003"])
    assert [i["id"] for i in p["items"]] == ["DOC0003"]                                # the row rests on DOC0002 now, so it stays in view
    erase_now(con, ["DOC0003"])
    con.commit()
    row = lanes.get(con, lanes.DOCKET, rid)
    assert row["doc_id"] == "DOC0002" and clean(con)
    assert set(tables_naming(con, "DOC0003")) <= {("docket_versions", "doc_id")}       # only the old version's id may remain


def test_the_check_is_clean_and_reads_the_row_again_after_a_document_it_names_is_brought_back(con):
    ids = seed(con)
    hide(con, "DOC0003")
    hidden.bring_back(con, "DOC0003", who="Andy", why="back")
    con.commit()
    assert dk.problems(con) == [] and clean(con)
    assert dk.counts(con)["entries"] == 4 and ids


@pytest.mark.parametrize("columns", [dict(doc_id="DOC0003", first_stamp="SMP000004", last_stamp="SMP000004", register_stamp="SMP000005"),
                                     dict(doc_id="DOC0002", first_stamp="SMP000003", last_stamp="SMP000003", register_stamp="SMP000004")],
                         ids=["doc_id, first_stamp, last_stamp", "register_stamp"])
def test_for_every_paper_column_erasing_what_it_names_is_refused_naming_the_row_or_leaves_the_check_clean(con, columns):
    """Claude's P3, for the docket: doc_id, first_stamp, last_stamp and register_stamp each name something that can be erased (DOC0003)."""
    target = "DOC0003"
    rid = add(con, roa_no="30", **columns)
    other = add(con, doc_id="DOC0004", roa_no="31", entry_text="Zqunrelated")
    con.commit()
    its_pages = [r[0] for r in con.execute("SELECT stamp FROM pages WHERE doc_id = ?", (target,))]
    hide(con, target)
    con.commit()
    assert hidden.is_hidden(con, rid)                                              # the cascade took it out with the paper
    p = erase.preview(con, [target])
    assert [b["id"] for b in p["blocked_by"] if b["side"] == "table"] == [rid]    # refused, and it names the row
    with pytest.raises(ArepoError, match="can't be erased yet"):
        erase.erase(con, [target], who="Andy", why=WHY, preview_sha256=p["preview_sha256"])
    con.rollback()
    p = erase.preview(con, [target, rid])
    erase.erase(con, [target, rid], who="Andy", why=WHY, preview_sha256=p["preview_sha256"])
    assert {r[0] for r in con.execute("SELECT docket_id FROM docket")} == {other}
    assert tables_naming(con, target) == [] and tables_naming(con, rid) == [] and clean(con)
    assert its_pages and all(tables_naming(con, st) == [] for st in its_pages)
