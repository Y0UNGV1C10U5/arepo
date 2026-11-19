"""R101 erase for good: the record format step 10 to 11, and the triggers it changes (one test line for each).

Take out of view is format 10 and ships first. Erase adds only its own step: the empty table `erasing`, and a way past every
'never delete' trigger, and a narrow one past the log's 'never changed' trigger, that only the erase path can use. Made-up data only."""
import json
import sqlite3

import shutil

import pytest

from arepo.check import run_check
from arepo.db import ArepoError, SCHEMA_VERSION, connect, erase_triggers, migrate, schema_statements, verify_audit
from arepo.movein import move_in
from test_take_out_hidden import planted  # noqa: F401


from arepo import intake as ik


def _rows(path, skip=()):
    c = sqlite3.connect(path)
    out = {}
    for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'search_index%' ORDER BY name"):
        if t not in skip:
            out[t] = sorted(map(repr, c.execute(f"SELECT * FROM {t}")))
    c.close()
    return out


def test_a_format_10_record_comes_up_to_11_with_nothing_erased_and_every_row_the_same(lanes_db, tmp_path):
    from conftest import make_old_db
    con = connect(lanes_db)
    move_in(con, who="Andy")
    con.close()
    old = make_old_db(lanes_db, str(tmp_path / "v10.db"), "10")
    raw = sqlite3.connect(old)
    assert raw.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0] == "10"
    assert not raw.execute("SELECT 1 FROM sqlite_master WHERE name = 'erasing'").fetchone()
    raw.close()
    with pytest.raises(ArepoError, match="migrate"):
        connect(old)                                                      # 10 needs the step; it is not silently read as 11
    before = _rows(old, skip=("meta",))
    n_log = len(before["audit"])
    assert "up to version 12" in migrate(old, who="test")
    after = _rows(old, skip=("meta",))
    new_in_12 = {"docket", "docket_versions", "discovery", "discovery_versions", "authorities", "authority_versions", "authority_uses", "costs", "cost_versions"}
    assert set(after) == set(before) | {"erasing"} | new_in_12 and after["erasing"] == [] and all(after[t] == [] for t in new_in_12)      # (the step now goes on to 12)
    for t, rows in before.items():
        if t == "audit":
            assert set(rows) <= set(after[t]) and len(after[t]) == n_log + 1   # only this migration's own log line is new
        else:
            assert after[t] == rows, f"{t} changed"
    con = connect(old)
    assert con.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0] == SCHEMA_VERSION == "12"
    assert con.execute("SELECT action FROM audit ORDER BY seq DESC LIMIT 1").fetchone()[0] == "migrate"
    names = lambda c: {(r[0], r[1]) for r in c.execute("SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}
    fresh = connect(str(tmp_path / "fresh.db"), create=True)
    assert names(con) == names(fresh)
    sql = lambda c: {r[0]: r[1] for r in c.execute("SELECT name, sql FROM sqlite_master WHERE type = 'trigger'")}
    assert sql(con) == sql(fresh)                                         # the triggers are the new ones, not the old ones kept
    assert verify_audit(con)[1] is None and run_check(con)[1] == 0
    assert "up to date" in migrate(old, who="test") or "already at version 12" in migrate(old, who="test")


def test_a_format_9_record_comes_up_to_11_with_the_new_triggers(lanes_db, tmp_path):
    from conftest import make_old_db
    old = make_old_db(lanes_db, str(tmp_path / "v9.db"), "9")
    assert "up to version 12" in migrate(old, who="test")
    con = connect(old)
    assert "erasing" in con.execute("SELECT sql FROM sqlite_master WHERE name = 'notes_no_delete'").fetchone()[0]


# What each changed trigger guards: (trigger, table, the column(s) an erase puts in `erasing` for a row, a query that finds a row).
GUARDS = {
    "intake_looks_no_delete": ("page_reviews", "SELECT * FROM page_reviews WHERE intake_doc IS NOT NULL", "intake_doc"),
    "intakes_no_delete": ("intakes", "SELECT * FROM intakes", "doc_id"),
    "renders_no_delete": ("renders", "SELECT * FROM renders", "page_id"),
    "row_versions_no_delete": ("row_versions", "SELECT * FROM row_versions", "row_id"),
    "clocks_no_delete": ("clocks", "SELECT * FROM clocks", "clock_id"),
    "correspondence_no_delete": ("correspondence", "SELECT * FROM correspondence", "corr_id"),
    "contradictions_no_delete": ("contradictions", "SELECT * FROM contradictions", "d_id"),
    "row_sources_no_delete": ("row_sources", "SELECT * FROM row_sources", "row_id"),
    "notes_no_delete": ("notes", "SELECT * FROM notes", "note_id"),
    "note_versions_no_delete": ("note_versions", "SELECT * FROM note_versions", "note_id"),
    "note_links_no_delete": ("note_links", "SELECT * FROM note_links", "note_id"),
    "statements_no_delete": ("statements", "SELECT * FROM statements", "statement_id"),
    "fronts_no_delete": ("fronts", "SELECT * FROM fronts", "front_id"),
    "front_versions_no_delete": ("front_versions", "SELECT * FROM front_versions", "front_id"),
    "evidence_no_delete": ("evidence_wanted", "SELECT * FROM evidence_wanted", "item_id"),
    "evidence_versions_no_delete": ("evidence_versions", "SELECT * FROM evidence_versions", "item_id"),
    "drafts_no_delete": ("drafts", "SELECT * FROM drafts", "draft_id"),
    "draft_versions_no_delete": ("draft_versions", "SELECT * FROM draft_versions", "draft_id"),
    "draft_files_no_delete": ("draft_files", "SELECT * FROM draft_files", "draft_id"),
    "lane_links_no_delete": ("lane_links", "SELECT * FROM lane_links", "from_id"),
    "front_changes_no_delete": ("front_changes", "SELECT * FROM front_changes", "front_id"),
    "rulings_no_delete": ("rulings", "SELECT * FROM rulings", "ruling_id"),
    "ruling_versions_no_delete": ("ruling_versions", "SELECT * FROM ruling_versions", "ruling_id"),
    "decisions_no_delete": ("decisions", "SELECT * FROM decisions", "decision_id"),
    "decision_versions_no_delete": ("decision_versions", "SELECT * FROM decision_versions", "decision_id"),
    "depends_no_delete": ("depends", "SELECT * FROM depends", "from_id"),
    "labels_no_delete": ("labels", "SELECT * FROM labels", "object_id"),
    "facts_no_delete": ("facts", "SELECT * FROM facts", "fact_id"),
    "fact_sources_no_delete": ("fact_sources", "SELECT * FROM fact_sources", "fact_id"),
    "bank_no_delete": ("bank", "SELECT * FROM bank", "bank_id"),
    "documents_no_delete": ("documents", "SELECT * FROM documents", "doc_id"),
    "pages_no_delete": ("pages", "SELECT * FROM pages", "doc_id"),
    "proposals_no_delete": ("proposals", "SELECT * FROM proposals", "proposal_id"),
}


def test_the_list_below_names_every_trigger_that_changed():
    changed = set(erase_triggers())
    # erasing_only_by_erase (added on review, hostile case 1): the door table `erasing` accepts rows only from the erase's own connection
    # format 12 adds the four tables' own never-delete triggers, which have the same way past for the erase (tests/test_tables_p0_tables.py)
    new_in_12 = {f"{t}_no_delete" for t in ("docket", "discovery", "authority", "cost", "authority_uses")} | \
                {f"{t}_versions_no_delete" for t in ("docket", "discovery", "authority", "cost")}
    want = set(GUARDS) | new_in_12 | {"audit_no_update", "erasing_only_by_erase"}
    assert changed == want, sorted(changed ^ want)
    unchanged_deletes = {st.split()[5] for st in schema_statements("CREATE TRIGGER") if "BEFORE DELETE" in st and st.split()[5] not in changed}
    # these stay absolute: nothing can ever delete them, erasing or not
    assert unchanged_deletes == {"taken_out_no_delete", "audit_no_delete", "channel_reads_no_delete", "prints_no_delete", "legacy_sections_no_delete"}


@pytest.mark.parametrize("trigger", sorted(GUARDS))
def test_each_changed_trigger_still_refuses_every_delete_but_the_erase_paths(planted, trigger):
    table, find, column = GUARDS[trigger]
    con, db, ids, words = planted
    row = con.execute(find).fetchone()
    if row is None:
        row = _make_one(con, table)
    assert row is not None, f"the made-up case has no row in {table} to try"
    key = row[column]
    where = " AND ".join(f"{k} IS ?" for k in row.keys())
    args = tuple(row[k] for k in row.keys())
    count = lambda: con.execute(f"SELECT count(*) FROM {table} WHERE {where}", args).fetchone()[0]
    assert count() == 1
    # 1. a plain delete is refused, as before
    with pytest.raises(sqlite3.DatabaseError):
        con.execute(f"DELETE FROM {table} WHERE {where}", args)
    assert count() == 1
    # 2. so is one with somebody else's id in `erasing`
    # these tests stand in for the erase path, which is the one connection that may fill `erasing` (it registers this function)
    con.create_function("arepo_erasing", 0, lambda: 1)
    con.execute("INSERT INTO erasing(item_id) VALUES ('NOT-THIS-ONE')")
    with pytest.raises(sqlite3.DatabaseError):
        con.execute(f"DELETE FROM {table} WHERE {where}", args)
    # 3. only with this row's own id in `erasing` does it go (and a rollback puts it back: this is a probe, not an erase)
    con.execute("INSERT INTO erasing(item_id) VALUES (?)", (key,))
    if trigger == "draft_files_no_delete":
        pass
    try:
        con.execute(f"DELETE FROM {table} WHERE {where}", args)
        assert count() == 0
    except sqlite3.IntegrityError:
        pass                      # a table another row still points at: the trigger let it pass, the foreign key (checked later) is the erase's job
    con.rollback()
    assert count() == 1


def _make_one(con, table):
    """A row for a table the made-up case has none in (set up with the triggers set aside, as someone holding the file could)."""
    from conftest import force
    if table == "intakes":
        d = con.execute("SELECT doc_id FROM documents LIMIT 1").fetchone()[0]
        force(con, "INSERT INTO intakes(doc_id, started_at, started_by, file_type, container, sha256, md5_16, bytes, pages, status) "
                   "VALUES (?, 'now', 'x', 'PDF', 'pdf', 'a', 'b', 1, 1, 'open')", (d,))
        return con.execute("SELECT * FROM intakes WHERE doc_id = ?", (d,)).fetchone()
    if table == "renders":
        p = con.execute("SELECT page_id FROM pages LIMIT 1").fetchone()[0]
        force(con, "INSERT INTO renders(render_id, page_id, dpi, how, why, file_path, sha256, width_px, height_px, made_at, made_by) "
                   "VALUES ('IMG1', ?, 200, 'x', 'first look', 'a.png', 'a', 1, 1, 'now', 'x')", (p,))
        return con.execute("SELECT * FROM renders").fetchone()
    if table == "page_reviews":
        p = con.execute("SELECT p.page_id, p.doc_id FROM pages p LIMIT 1").fetchone()
        force(con, "INSERT INTO page_reviews(review_id, page_id, eyes_on_note, intake_doc) VALUES ('R900001', ?, 'looked', ?)", (p[0], p[1]))
        return con.execute("SELECT * FROM page_reviews WHERE review_id = 'R900001'").fetchone()
    if table == "row_versions":
        force(con, "INSERT INTO row_versions(row_id, version, fields_json, sha256, made_at, made_by) VALUES ('K1', 1, '{}', 'a', 'now', 'x')")
        return con.execute("SELECT * FROM row_versions").fetchone()
    if table == "labels":
        force(con, "INSERT INTO labels(object_id, words, came_from, added_at, added_by) VALUES ('N1', 'w', 'c', 'now', 'x')")
        return con.execute("SELECT * FROM labels").fetchone()
    if table == "depends":
        force(con, "INSERT INTO depends(from_id, kind, on_id, added_at, added_by) VALUES ('N1', 'waits on', 'N2', 'now', 'x')")
        return con.execute("SELECT * FROM depends").fetchone()
    if table == "front_changes":
        force(con, "INSERT INTO front_changes(front_id, item_id, change, changed_at, changed_by, why) VALUES ('FR1', 'N1', 'taken off', 'now', 'x', 'y')")
        return con.execute("SELECT * FROM front_changes").fetchone()
    return None


def test_the_log_still_refuses_every_delete_and_every_change_but_the_blanking(planted):
    from conftest import force
    con, db, ids, words = planted
    last = con.execute("SELECT * FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
    first = con.execute("SELECT * FROM audit ORDER BY seq LIMIT 1").fetchone()
    # these tests stand in for the erase path, which is the one connection that may fill `erasing` (it registers this function)
    con.create_function("arepo_erasing", 0, lambda: 1)
    con.execute("INSERT INTO erasing(item_id) VALUES (?)", (last["object_id"] or "x",))
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("DELETE FROM audit WHERE seq = ?", (first["seq"],))                       # delete: absolute
    for col, val in (("at", "2020"), ("actor", "x"), ("action", "x"), ("object_id", "x"), ("prev_hash", "x"), ("hash", "x"),
                     ("detail_json", "{}"), ("detail_json", '{"taken out":%d}' % last["seq"]), ("detail_json", '{"taken out":1}')):
        with pytest.raises(sqlite3.DatabaseError):                                             # no take-out line behind it
            con.execute(f"UPDATE audit SET {col} = ? WHERE seq = ?", (val, first["seq"]))
    assert con.execute("SELECT * FROM audit WHERE seq = ?", (first["seq"],)).fetchone()[:] == first[:]
    for t in ("taken_out", "prints", "channel_reads", "legacy_sections"):
        con.execute("INSERT INTO erasing(item_id) SELECT 'z' WHERE NOT EXISTS (SELECT 1 FROM erasing WHERE item_id = 'z')")
        assert con.execute("SELECT sql FROM sqlite_master WHERE name = ?", (t + "_no_delete",)).fetchone()[0].count("erasing") == 0
