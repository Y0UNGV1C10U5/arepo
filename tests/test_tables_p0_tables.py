"""Part P0 of the four tables: the schema, the lanes, the registries and the empty hooks. Made-up data only.

The four tables are workbench-class (versioned, fingerprinted in the log, never a source): each is built like evidence wanted. Nothing
here tests what a table's own lane DOES (that is the later parts); it tests what P0 owns: the tables and their triggers, the lanes in
lanes.LANES, taking out of view and erasing each kind, an erased document taking the rows that rest on it with it (decision 1), the
generic reader, search, and the hooks the parts will fill."""
import json
import os
import re
import sqlite3

import pytest

from arepo import erase, hidden, lanes, notes, record, search
from arepo import proposals as pr
from arepo.check import run_check
from arepo.db import ArepoError, connect, next_id, verify_audit
from arepo.movein import move_in
from erase_helpers import WHY, erase_now, hide, tables_naming

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# the fields of each lane, in fingerprint order: this order is part of the record format and is frozen once shipped (DESIGN R7)
FIELDS = {
    "docket": ("roa_no", "filed_on", "entry_text", "entry_kind", "party", "doc_id", "first_stamp", "last_stamp", "register_stamp", "state", "came_from"),
    "discovery": ("role", "direction", "kind", "set_no", "title", "party", "in_reply_to", "draft_id", "paper_doc", "transcript_doc", "proof_stamp",
                  "served_on", "served_how", "due_on", "rule_text", "event_on", "clock_proposal", "status", "body", "came_from"),
    "authority": ("kind", "citation", "name", "pinpoint", "says", "quote", "copy_doc", "copy_stamp", "status", "good_law", "checked_by",
                  "checked_at", "how_checked", "good_law_note", "came_from"),
    "cost": ("direction", "category", "description", "amount_cents", "currency", "incurred_on", "payee", "proof_doc", "proof_stamp", "status",
             "allowed_cents", "ruling_stamp", "paid_on", "came_from"),
}
NAMES = {"docket": ("docket", "docket_versions", "docket_id", "DK", "docket entry"),
         "discovery": ("discovery", "discovery_versions", "discovery_id", "DV", "discovery item"),
         "authority": ("authorities", "authority_versions", "authority_id", "AU", "authority"),
         "cost": ("costs", "cost_versions", "cost_id", "CT", "cost")}


def sample(name, **over):
    """A made-up row's versioned values."""
    base = {
        "docket": dict(roa_no="12", filed_on="2025-03-01", entry_text="Zqdock made-up register line.", entry_kind="filing", party="Plaintiff",
                       doc_id="DOC0001", first_stamp="SMP000001", last_stamp="SMP000002", state="paper held"),
        "discovery": dict(role="request", direction="ours to them", kind="interrogatories", title="Zqdisc set one", status="planned", paper_doc="DOC0002"),
        "authority": dict(kind="case", citation="Zqauth v. Made, 1 Test 1 (2000)", status="not checked", good_law="not known", copy_doc="DOC0003", copy_stamp="SMP000004"),
        "cost": dict(direction="paid by us", category="filing fee", description="Zqcost fee", amount_cents=12500, currency="USD",
                     incurred_on="2025-03-02", proof_doc="DOC0002", status="paid"),
    }[name]
    return {**base, **over}


LANE = {"docket": lambda: lanes.DOCKET, "discovery": lambda: lanes.DISCOVERY, "authority": lambda: lanes.AUTHORITY, "cost": lambda: lanes.COST}


def add_row(con, name, rid=None, **over):
    table, _, idc, prefix, _ = NAMES[name]
    rid = rid or next_id(con, table, idc, prefix)
    lanes.insert(con, LANE[name](), rid, sample(name, **over), who="Hermes", why="made up for a test")
    search.reindex(con, rid)
    con.commit()
    return rid


def link_row(con, name, rid, targets):
    """Hang a row on other things and log it the way every lane does (`<name>-link`, with the targets), so the check can compare both ways."""
    from arepo.db import audit
    added = lanes.link(con, rid, targets, "Hermes")
    audit(con, "Hermes", f"{name}-link", rid, {"targets": added})
    con.commit()


@pytest.fixture
def con(lanes_db):
    c = connect(lanes_db)
    move_in(c, who="Andy")
    c.commit()
    return c


# ------------------------------------------------------------------------------------------------------- the lanes
@pytest.mark.parametrize("name", FIELDS)
def test_each_table_is_a_registered_lane_with_its_fields_in_the_frozen_order(name, con):
    lane = LANE[name]()
    table, versions, idc, _, what = NAMES[name]
    assert lane in lanes.LANES and lane.name == name
    assert (lane.table, lane.versions, lane.id_col, lane.what) == (table, versions, idc, what)
    assert lane.fields == FIELDS[name]
    main = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
    ver = [r[1] for r in con.execute(f"PRAGMA table_info({versions})")]
    assert main == [idc, *lane.fields, "version", "changed_at", "changed_by", "why"]      # nothing escapes the fingerprint
    assert ver == [idc, "version", *lane.fields, "changed_at", "changed_by", "why"]


def test_the_bulk_load_of_the_docket_is_a_bulk_action_of_its_lane():
    assert lanes.BULK_ACTIONS["docket-load"] is lanes.DOCKET
    assert {"fronts-from-legacy", "evidence-from-legacy", "drafts-seed"} <= set(lanes.BULK_ACTIONS)
    assert "docket-load" in erase.LEAVE


def test_lane_names_are_unique_and_the_old_five_come_first():
    names = [ln.name for ln in lanes.LANES]
    assert len(names) == len(set(names)) and names[:5] == ["front", "evidence", "draft", "ruling", "decision"]
    assert names[5:] == ["docket", "discovery", "authority", "cost"]


# ------------------------------------------------------------------------------------------------------- the triggers
def _norm(sql, table, versions, idc, prefix, evidence=False):
    s = re.sub(r"'(?:[^']|'')*'", "'_'", sql).replace("FROM erasing WHERE item_id", "FROM erasing WHERE EID")
    s = re.sub(r"INSERT INTO (\w+)\([^)]*\)\s*VALUES \([^)]*\)", r"INSERT INTO \1(...)", s)
    s = re.sub(r"TRIGGER (IF NOT EXISTS )?%s_" % prefix, "TRIGGER P_", s)
    if evidence:
        s = s.replace(" OR NEW.place != OLD.place", "")
    s = re.sub(r"\b%s\b" % versions, "V", s)
    s = re.sub(r"\b%s\b" % table, "T", s)
    return re.sub(r"\b%s\b" % idc, "ID", s)


@pytest.mark.parametrize("name", FIELDS)
def test_every_table_has_the_same_trigger_set_as_the_evidence_template(name, con):
    table, versions, idc, _, _ = NAMES[name]
    prefix = name
    trig = {r[0]: r[1] for r in con.execute("SELECT name, sql FROM sqlite_master WHERE type = 'trigger'")}
    want = {n[len("evidence_"):]: _norm(sql, "evidence_wanted", "evidence_versions", "item_id", "evidence", True)
            for n, sql in trig.items() if n.startswith("evidence_")}
    got = {n[len(prefix) + 1:]: _norm(sql, table, versions, idc, prefix) for n, sql in trig.items()
           if n.startswith(prefix + "_") and not n.startswith("authority_uses")}
    assert set(got) == set(want) and len(want) == 9
    for k in want:
        assert got[k] == want[k], (name, k)


@pytest.mark.parametrize("name", FIELDS)
def test_a_row_starts_at_one_changes_one_version_at_a_time_and_keeps_every_version(name, con):
    table, versions, idc, _, _ = NAMES[name]
    rid = add_row(con, name)
    assert con.execute(f"SELECT version FROM {table}").fetchone()[0] == 1
    assert con.execute(f"SELECT count(*) FROM {versions}").fetchone()[0] == 1
    change = {"docket": {"party": "Defendant"}, "discovery": {"title": "Zqdisc set two"}, "authority": {"name": "Zqauth"},
              "cost": {"description": "Zqcost fee, copy"}}[name]
    assert lanes.update(con, LANE[name](), rid, change, who="Hermes", why="a second version") == 2
    con.commit()
    assert [r[0] for r in con.execute(f"SELECT version FROM {versions} ORDER BY version")] == [1, 2]
    assert lanes.update(con, LANE[name](), rid, change, who="Hermes", why="nothing new") is None      # nothing would change: no version
    with pytest.raises(sqlite3.IntegrityError, match="version"):
        con.execute(f"UPDATE {table} SET why = 'x' WHERE {idc} = ?", (rid,))                          # a change without a new version
    con.rollback()
    with pytest.raises(sqlite3.IntegrityError, match="version 1"):
        con.execute(f"INSERT INTO {table}({idc}, {', '.join(LANE[name]().fields)}, version, changed_at, changed_by) "
                    f"SELECT 'X9', {', '.join(LANE[name]().fields)}, 2, changed_at, changed_by FROM {table}")
    con.rollback()
    for sql, word in ((f"DELETE FROM {table} WHERE {idc} = ?", "kept"), (f"DELETE FROM {versions} WHERE {idc} = ?", "kept"),
                      (f"UPDATE {versions} SET why = 'x' WHERE {idc} = ?", "kept"),
                      (f"INSERT OR REPLACE INTO {table} SELECT * FROM {table} WHERE {idc} = ?", "written over"),
                      (f"INSERT OR REPLACE INTO {versions} SELECT * FROM {versions} WHERE {idc} = ?", "kept")):
        with pytest.raises(sqlite3.IntegrityError, match=word):
            con.execute(sql, (rid,) if "?" in sql else ())
        con.rollback()
    assert con.execute(f"SELECT count(*) FROM {versions}").fetchone()[0] == 2


def test_the_audit_log_holds_every_versions_fingerprint_and_the_check_finds_a_row_changed_behind_its_back(con):
    from conftest import force
    ids = {n: add_row(con, n) for n in FIELDS}
    assert run_check(con, files=False)[1] == 0
    for n, rid in ids.items():
        v = con.execute("SELECT detail_json FROM audit WHERE action = ? AND object_id = ?", (f"{n}-add", rid)).fetchone()
        assert json.loads(v[0])["sha256"] == lanes.version_sha(LANE[n](), lanes.get(con, LANE[n](), rid))
    force(con, "UPDATE costs SET amount_cents = 99999 WHERE cost_id = ?", (ids["cost"],))
    force(con, "UPDATE cost_versions SET amount_cents = 99999 WHERE cost_id = ?", (ids["cost"],))
    text, blocking, _ = run_check(con, files=False)
    assert blocking >= 1 and ids["cost"] in text                 # both tables agree with each other; the log does not
    n = blocking
    force(con, "UPDATE docket SET entry_text = 'changed' WHERE docket_id = ?", (ids["docket"],))
    assert run_check(con, files=False)[1] > n


@pytest.mark.parametrize("sql, word", [
    ("INSERT INTO docket(docket_id, filed_on, entry_text, entry_kind, state, version, changed_at, changed_by) VALUES ('DK1','2025-01-01','x','verdict','paper held',1,'t','w')", "CHECK"),
    ("INSERT INTO docket(docket_id, filed_on, entry_text, entry_kind, state, version, changed_at, changed_by) VALUES ('DK1','2025-01-01','x','filing','held',1,'t','w')", "CHECK"),
    ("INSERT INTO discovery(discovery_id, role, direction, kind, title, status, version, changed_at, changed_by) VALUES ('DV1','answer','ours to them','other','t','planned',1,'t','w')", "CHECK"),
    ("INSERT INTO discovery(discovery_id, role, direction, kind, title, status, version, changed_at, changed_by) VALUES ('DV1','request','ours to them','other','t','sent',1,'t','w')", "CHECK"),
    ("INSERT INTO authorities(authority_id, kind, citation, status, good_law, version, changed_at, changed_by) VALUES ('AU1','book','c','not checked','not known',1,'t','w')", "CHECK"),
    ("INSERT INTO authorities(authority_id, kind, citation, status, good_law, version, changed_at, changed_by) VALUES ('AU1','case','c','checked','fine',1,'t','w')", "CHECK"),
    ("INSERT INTO costs(cost_id, direction, category, description, amount_cents, currency, incurred_on, proof_doc, status, version, changed_at, changed_by) VALUES ('CT1','paid by us','c','d',-1,'USD','2025-01-01','DOC0001','paid',1,'t','w')", "CHECK"),
    ("INSERT INTO costs(cost_id, direction, category, description, amount_cents, currency, incurred_on, proof_doc, status, version, changed_at, changed_by) VALUES ('CT1','paid by us','c','d',5,'USD','2025-01-01','DOC0001','allowed',1,'t','w')", "CHECK"),
    ("INSERT INTO costs(cost_id, direction, category, description, amount_cents, currency, incurred_on, status, version, changed_at, changed_by) VALUES ('CT1','paid by us','c','d',5,'USD','2025-01-01','paid',1,'t','w')", "NOT NULL"),
])
def test_the_tables_refuse_words_outside_their_lists_and_a_cost_with_no_proof(con, sql, word):
    with pytest.raises(sqlite3.IntegrityError, match=word):
        con.execute(sql)


def test_a_court_entry_number_is_unique_when_set_and_costs_agree_with_their_direction(con):
    add_row(con, "docket", roa_no="12")
    with pytest.raises(sqlite3.IntegrityError):
        add_row(con, "docket", roa_no="12")
    con.rollback()
    add_row(con, "docket", roa_no=None)
    add_row(con, "docket", roa_no=None)                         # several with no number are fine
    add_row(con, "cost", direction="claimed from other side", status="claimed")
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        add_row(con, "cost", direction="claimed from other side", status="paid")
    con.rollback()


def test_a_use_of_an_authority_is_kept_as_made_and_ended_once(con):
    au = add_row(con, "authority")
    con.execute("INSERT INTO authority_uses(authority_id, used_in, where_text, added_at, added_by) VALUES (?, 'DR1', 'motion, argument II', 't', 'Hermes')", (au,))
    with pytest.raises(sqlite3.IntegrityError, match="kept as it was made"):
        con.execute("UPDATE authority_uses SET where_text = 'elsewhere'")
    with pytest.raises(sqlite3.IntegrityError, match="kept as it was made"):
        con.execute("DELETE FROM authority_uses")
    con.execute("UPDATE authority_uses SET ended_at = 't2', ended_by = 'Andy', ended_why = 'cut'")
    with pytest.raises(sqlite3.IntegrityError, match="kept as it was made"):
        con.execute("UPDATE authority_uses SET ended_why = 'again'")
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("INSERT INTO authority_uses(authority_id, used_in, where_text, added_at, added_by) VALUES (?, 'DR1', 'motion, argument II', 't', 'x')", (au,))
    con.rollback()


# ------------------------------------------------------------------------------------------------------- the registries
@pytest.mark.parametrize("name, kind", [("docket", "docket entry"), ("discovery", "discovery item"), ("authority", "authority"), ("cost", "cost")])
def test_each_kind_is_in_the_take_out_registry_and_is_known_by_its_number(con, name, kind):
    table, versions, idc, prefix, _ = NAMES[name]
    t, col, extra, children = hidden.KINDS[kind]
    assert (t, col, extra) == (table, idc, "") and (versions, idc) in children
    assert (("authority_uses", "authority_id") in children) == (name == "authority")
    rid = add_row(con, name)
    assert rid == f"{prefix}1" and hidden.kind_of(con, rid) == kind
    assert notes.what_is(con, rid) is not None and notes.described(notes.what_is(con, rid))


@pytest.mark.parametrize("name", FIELDS)
def test_none_of_the_four_can_be_a_source_for_a_fact_or_a_clock(con, name):
    rid = add_row(con, name)
    for call in (lambda: record.propose_fact(con, date_text="2025-01-01", title="T", body="B", sources=[rid], proposed_by="Hermes"),
                 lambda: pr.propose_clock(con, label="L", due_date="2027-01-01", sources=[rid], proposed_by="Hermes")):
        with pytest.raises(ArepoError, match="not part of the record|aren't in this record"):
            call()
        con.rollback()


@pytest.mark.parametrize("name", FIELDS)
def test_open_by_number_reads_each_kind_and_says_it_is_not_a_fact(con, name):
    rid = add_row(con, name)
    lanes.update(con, LANE[name](), rid, {"came_from": "a second version"}, who="Hermes", why="more")
    con.commit()
    r = record.open_any(con, rid)
    assert r[LANE[name]().id_col] == rid and r["version"] == 2
    assert "not a fact" in r["note"] and [v["version"] for v in r["versions"]] == [1, 2]
    assert "came_from" in record.open_any(con, rid, history=True)["versions"][0]
    with pytest.raises(ArepoError, match=r"no (docket entry|discovery item|authority|cost) "):
        record.open_any(con, NAMES[name][3] + "99")


@pytest.mark.parametrize("name", FIELDS)
def test_taking_a_row_out_of_view_hides_it_everywhere_and_it_comes_back_whole(con, name):
    rid = add_row(con, name)
    kind = NAMES[name][4]
    assert [h["id"] for h in search.search(con, rid)] == [rid]
    sha = hidden.words_sha(con, kind, rid)
    hide(con, rid)
    con.commit()
    assert hidden.is_hidden(con, rid) and search.search(con, rid) == []
    with pytest.raises(ArepoError, match="taken out of view"):
        record.open_any(con, rid)
    with pytest.raises(ArepoError, match="taken out of view"):
        lanes.must_get(con, LANE[name](), rid, "")
    assert run_check(con, files=False)[1] == 0
    hidden.bring_back(con, rid, who="Andy", why="put it back")
    assert hidden.words_sha(con, kind, rid) == sha and record.open_any(con, rid)["version"] == 1
    assert run_check(con, files=False)[1] == 0


@pytest.mark.parametrize("name", FIELDS)
def test_erasing_a_row_takes_its_versions_links_and_search_entries_and_never_gives_its_number_again(con, name):
    table, versions, idc, prefix, kind = NAMES[name]
    rid = add_row(con, name)
    lanes.update(con, LANE[name](), rid, {"came_from": "Zqwords for good"}, who="Hermes", why="more")
    link_row(con, name, rid, ["FR1"])
    if name == "authority":
        from arepo.tables.authorities import use_authority      # through the module, so the use is in the log too (part PC's both-ways check)
        use_authority(con, rid, "FR1", "argument", who="Hermes")
    con.commit()
    erase_now(con, [rid])
    assert con.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0 and con.execute(f"SELECT count(*) FROM {versions}").fetchone()[0] == 0
    assert con.execute("SELECT count(*) FROM lane_links WHERE from_id = ?", (rid,)).fetchone()[0] == 0
    assert con.execute("SELECT count(*) FROM authority_uses").fetchone()[0] == 0
    assert tables_naming(con, rid) == []
    assert con.execute("SELECT change FROM taken_out WHERE item_id = ? ORDER BY seq DESC", (rid,)).fetchone()[0] == "erased"
    assert next_id(con, table, idc, prefix) == f"{prefix}2"
    assert verify_audit(con)[1] is None and erase.problems(con) == [] and run_check(con, files=False)[1] == 0
    seq = con.execute("SELECT max(seq) FROM audit WHERE action = 'take-out'").fetchone()[0]
    for r in con.execute("SELECT detail_json FROM audit WHERE object_id = ? AND action NOT IN ('take-out', 'bring-back')", (rid,)):
        assert json.loads(r[0]) == {"taken out": seq}


def test_search_finds_each_kind_with_the_label_that_says_it_is_not_a_fact_and_leaves_money_out(con):
    ids = {n: add_row(con, n) for n in FIELDS}
    for n, word in (("docket", "Zqdock"), ("discovery", "Zqdisc"), ("authority", "Zqauth"), ("cost", "Zqcost")):
        hits = [h for h in search.search(con, word) if h["id"] == ids[n]]
        assert len(hits) == 1, n
        assert hits[0]["kind"] == n and "a working record: kept and checked, not a fact" in hits[0]["note"]
    assert not search.search(con, "12500") and not search.search(con, "125.00")
    assert set(FIELDS) <= set(search.KINDS)
    assert [h["id"] for h in search.search(con, "Zqdock", kinds=["docket"])] == [ids["docket"]]


# ------------------------------------------------------------------------------------------------------- decision 1
def _seed_resting_on_doc3(con):
    """Rows resting on DOC0003 (page SMP000004) of every kind, plus rows that rest on other things."""
    ids = {
        "dk_doc": add_row(con, "docket", roa_no="1", doc_id="DOC0003", first_stamp="SMP000004", last_stamp="SMP000004"),
        "dk_reg": add_row(con, "docket", roa_no="2", doc_id=None, first_stamp=None, last_stamp=None, register_stamp="SMP000004", state="no paper"),
        "dv_paper": add_row(con, "discovery", paper_doc="DOC0003"),
        "dv_proof": add_row(con, "discovery", paper_doc="DOC0002", proof_stamp="SMP000004", title="Zqdisc proof elsewhere"),
        "ct_doc": add_row(con, "cost", proof_doc="DOC0003"),
        "ct_rule": add_row(con, "cost", proof_doc="DOC0002", direction="claimed from other side", status="allowed", allowed_cents=100, ruling_stamp="SMP000004"),
        "au": add_row(con, "authority", copy_doc="DOC0003", copy_stamp="SMP000004", status="checked", checked_by="Hermes", checked_at="2025-02-01",
                      says="It says made-up things.", how_checked="read the copy"),
        "dk_other": add_row(con, "docket", roa_no="3"),
        "dv_other": add_row(con, "discovery", paper_doc="DOC0002", title="Zqdisc other"),
        "ct_other": add_row(con, "cost"),
        "au_other": add_row(con, "authority", citation="Zqauth other v. Made, 2 Test 2 (2001)", copy_doc="DOC0002", copy_stamp="SMP000003"),
    }
    link_row(con, "docket", ids["dk_doc"], ["FR1", ids["dv_paper"]])
    con.commit()
    return ids


def _taken(con, i):
    r = con.execute("SELECT * FROM taken_out WHERE item_id = ? ORDER BY seq DESC", (i,)).fetchone()
    return r


def test_taking_a_document_out_of_view_takes_the_rows_resting_on_it_with_it_each_listed_counted_and_logged(con):
    ids = _seed_resting_on_doc3(con)
    goes = {ids[k] for k in ("dk_doc", "dk_reg", "dv_paper", "dv_proof", "ct_doc", "ct_rule")}
    rests = {r["id"]: r for r in hidden._rests_on(con, "document", "DOC0003", {"DOC0003"})}
    assert [r for r in rests.values() if r["side"] == "record"] == []
    assert goes <= set(rests) and all(rests[i]["side"] == "table" for i in goes) and rests[ids["au"]]["side"] == "workbench"
    p = hidden.preview(con, ["DOC0003"])
    shown = {i["id"]: i for i in p["items"]}
    assert set(shown) == {"DOC0003"} | goes                                    # every row is listed in the preview Andy is shown
    assert {i for i, it in shown.items() if it.get("with") == "DOC0003"} == goes
    assert {e["id"]: e["kind"] for e in shown["DOC0003"]["with_it"]} == {ids["dk_doc"]: "docket entry", ids["dk_reg"]: "docket entry",
                                                                       ids["dv_paper"]: "discovery item", ids["dv_proof"]: "discovery item",
                                                                       ids["ct_doc"]: "cost", ids["ct_rule"]: "cost"}
    assert ids["au"] not in shown and not [r for r in shown["DOC0003"]["rests_on_it"] if r["id"] in goes]
    assert "Zqdock" not in json.dumps(p) and "Zqcost" not in json.dumps(p)     # ids and kinds only, never their words
    assert hidden.preview(con, ["DOC0003"])["preview_sha256"] == p["preview_sha256"]
    add_row(con, "cost", proof_doc="DOC0003")                                  # a new row resting on it: the fingerprint counts it
    with pytest.raises(ArepoError, match="out of date"):
        hidden.take_out(con, ["DOC0003"], who="Andy", why="put it out of view", preview_sha256=p["preview_sha256"])
    con.rollback()
    p = hidden.preview(con, ["DOC0003"])
    new_ct = [i["id"] for i in p["items"] if i.get("with") and i["id"] not in goes]
    assert len(new_ct) == 1
    out = hidden.take_out(con, ["DOC0003"], who="Andy", why="put it out of view", preview_sha256=p["preview_sha256"])
    goes |= set(new_ct)
    assert {t["id"] for t in out["taken_out"]} == {"DOC0003"} | goes
    for i in goes | {"DOC0003"}:
        assert hidden.is_hidden(con, i) and _taken(con, i)["change"] == "out of view"            # each has its own take-out row
        assert con.execute("SELECT count(*) FROM audit WHERE action = 'take-out' AND object_id = ?", (i,)).fetchone()[0] == 1
    assert json.loads(_taken(con, ids["dk_doc"])["detail_json"])["with"] == "DOC0003"
    doc_line = json.loads(con.execute("SELECT detail_json FROM audit WHERE action = 'take-out' AND object_id = 'DOC0003'").fetchone()[0])
    assert sorted(doc_line["with_it"]) == sorted(goes)                         # the take-out line records which rows went with it
    assert not hidden.is_hidden(con, ids["au"]) and not hidden.is_hidden(con, ids["dk_other"]) and not hidden.is_hidden(con, ids["ct_other"])
    assert search.search(con, "Zqdisc proof elsewhere") == [] and [h["id"] for h in search.search(con, "Zqdisc other")] == [ids["dv_other"]]
    assert run_check(con, files=False)[1] == 0
    # bringing the document back brings back exactly the rows that went with it
    out = hidden.bring_back(con, "DOC0003", who="Andy", why="put it back")
    assert not any(hidden.is_hidden(con, i) for i in goes | {"DOC0003"}) and set(out.get("brought_back_with", [])) == goes
    assert [h["id"] for h in search.search(con, "Zqdisc proof elsewhere")] == [ids["dv_proof"]]
    assert run_check(con, files=False)[1] == 0


def test_a_row_taken_out_on_its_own_stays_out_when_the_document_it_rests_on_comes_back(con):
    ids = _seed_resting_on_doc3(con)
    hide(con, ids["ct_doc"])                                                   # Andy took this one out first, on its own
    hide(con, "DOC0003")
    con.commit()
    assert json.loads(_taken(con, "DOC0003")["detail_json"]).get("with_it") and ids["ct_doc"] not in json.loads(_taken(con, "DOC0003")["detail_json"])["with_it"]
    with pytest.raises(ArepoError, match="DOC0003"):                           # one cascaded row can't come back alone onto the paper still out (hostile review, break 15)
        hidden.bring_back(con, ids["dk_doc"], who="Andy", why="this one back alone")
    hidden.bring_back(con, "DOC0003", who="Andy", why="put it back")
    assert hidden.is_hidden(con, ids["ct_doc"]) and not hidden.is_hidden(con, ids["dk_doc"])      # the one taken out by hand stays out; the cascaded one is back
    assert not hidden.is_hidden(con, ids["dv_paper"]) and not hidden.is_hidden(con, ids["dk_reg"]) and not hidden.is_hidden(con, "DOC0003")
    assert run_check(con, files=False)[1] == 0


def test_erasing_a_document_names_its_rows_which_are_already_out_of_view_and_erases_them_as_named_items(con):
    ids = _seed_resting_on_doc3(con)
    goes = {ids[k] for k in ("dk_doc", "dk_reg", "dv_paper", "dv_proof", "ct_doc", "ct_rule")}
    hide(con, "DOC0003")
    con.commit()
    p = erase.preview(con, ["DOC0003"])
    assert {b["id"] for b in p["blocked_by"]} == goes and {b["side"] for b in p["blocked_by"]} == {"table"}   # the two-yes rule is untouched
    with pytest.raises(ArepoError, match="can't be erased yet"):
        erase.erase(con, ["DOC0003"], who="Andy", why=WHY, preview_sha256=p["preview_sha256"])
    con.rollback()
    every = ["DOC0003"] + sorted(goes)
    p = erase.preview(con, every)
    assert p["blocked_by"] == [] and {i["id"] for i in p["items"]} == set(every)
    n_log = con.execute("SELECT count(*) FROM audit").fetchone()[0]
    out = erase.erase(con, every, who="Andy", why=WHY, preview_sha256=p["preview_sha256"])
    assert set(out["erased"]) == set(every)
    left = lambda sql: {r[0] for r in con.execute(sql)}
    assert left("SELECT docket_id FROM docket") == {ids["dk_other"]} and left("SELECT discovery_id FROM discovery") == {ids["dv_other"]}
    assert left("SELECT cost_id FROM costs") == {ids["ct_other"]} and left("SELECT authority_id FROM authorities") == {ids["au"], ids["au_other"]}
    assert {r[0]: r[1] for r in con.execute("SELECT item_id, kind FROM taken_out WHERE change = 'erased'")}.keys() == set(every)
    # the authority is not erased: its copy link is cleared and it drops to needs re-check, as a new version
    au = con.execute("SELECT * FROM authorities WHERE authority_id = ?", (ids["au"],)).fetchone()
    assert (au["copy_doc"], au["copy_stamp"], au["status"], au["version"]) == (None, None, "needs re-check", 2)
    assert au["says"] == "It says made-up things." and au["checked_by"] == "Hermes"     # what was checked stays; only the copy and the status move
    assert con.execute("SELECT copy_doc FROM authority_versions WHERE authority_id = ? AND version = 1", (ids["au"],)).fetchone()[0] == "DOC0003"
    other = con.execute("SELECT status, version FROM authorities WHERE authority_id = ?", (ids["au_other"],)).fetchone()
    assert (other[0], other[1]) == ("not checked", 1)
    assert set(tables_naming(con, "DOC0003")) == {("authority_versions", "copy_doc")}          # the one history that may still name it
    assert set(tables_naming(con, "SMP000004")) == {("authority_versions", "copy_stamp")}
    assert con.execute("SELECT count(*) FROM lane_links WHERE from_id IN (?, ?)", (ids["dk_doc"], ids["dv_paper"])).fetchone()[0] == 0
    assert verify_audit(con)[1] is None and erase.problems(con) == [] and run_check(con, files=False)[1] == 0
    assert next_id(con, "docket", "docket_id", "DK") == "DK4" and con.execute("SELECT count(*) FROM audit").fetchone()[0] > n_log


def test_the_erase_of_a_document_and_its_rows_is_all_or_none(con, monkeypatch):
    ids = _seed_resting_on_doc3(con)
    every = ["DOC0003"] + sorted(ids[k] for k in ("dk_doc", "dk_reg", "dv_paper", "dv_proof", "ct_doc", "ct_rule"))
    hide(con, "DOC0003")
    con.commit()
    fp = erase.preview(con, every)["preview_sha256"]
    tabs = ("docket", "discovery", "costs", "authorities", "authority_versions", "documents", "taken_out")
    before = {t: sorted(tuple(r) for r in con.execute(f"SELECT * FROM {t}")) for t in tabs}
    n_log = con.execute("SELECT count(*) FROM audit").fetchone()[0]

    def boom(name):
        if name == "before commit":
            raise RuntimeError("stopped here")
    monkeypatch.setattr(erase, "_phase", boom)
    with pytest.raises(RuntimeError):
        erase.erase(con, every, who="Andy", why=WHY, preview_sha256=fp)
    con.rollback()
    assert {t: sorted(tuple(r) for r in con.execute(f"SELECT * FROM {t}")) for t in tabs} == before
    assert con.execute("SELECT count(*) FROM audit").fetchone()[0] == n_log and con.execute("SELECT count(*) FROM erasing").fetchone()[0] == 0
    assert run_check(con, files=False)[1] == 0


@pytest.mark.parametrize("name, col, doc_col_value", [
    ("docket", "first_stamp", {"doc_id": None, "register_stamp": "SMP000001", "first_stamp": "SMP000004", "last_stamp": None, "state": "no paper"}),
    ("docket", "last_stamp", {"doc_id": None, "register_stamp": "SMP000001", "first_stamp": None, "last_stamp": "SMP000004", "state": "no paper"}),
    ("discovery", "transcript_doc", {"transcript_doc": "DOC0003", "role": "deposition", "kind": "deposition notice"}),
    ("cost", "proof_stamp", {"proof_stamp": "SMP000004"}),
])
def test_every_paper_column_of_the_four_tables_counts_as_resting_on_the_document(con, name, col, doc_col_value):
    rid = add_row(con, name, **doc_col_value)
    hit = [r for r in hidden._rests_on(con, "document", "DOC0003", {"DOC0003"}) if r["id"] == rid]
    assert len(hit) == 1 and hit[0]["side"] == "table"


def test_a_docket_entry_must_name_a_paper_or_a_register_page(con):
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        add_row(con, "docket", doc_id=None, first_stamp=None, last_stamp=None, register_stamp=None, state="no paper")
    con.rollback()
    add_row(con, "docket", doc_id=None, first_stamp=None, last_stamp=None, register_stamp="SMP000001", state="no paper", roa_no="7")


def test_a_discovery_clock_proposal_blocks_the_erase_of_that_proposal_until_the_row_is_named(con):
    r = pr.propose_clock(con, label="Response due: made up", due_date="2027-02-01", sources=["C1"], proposed_by="Hermes")
    dv = add_row(con, "discovery", clock_proposal=r["proposal_id"], due_on="2027-02-01", rule_text="30 days")
    rest = [x for x in hidden._rests_on(con, "suggestion", r["proposal_id"], {r["proposal_id"]}) if x["id"] == dv]
    assert len(rest) == 1 and rest[0]["side"] == "table"


def test_a_request_that_a_response_names_is_cleared_from_the_response_when_erased(con):
    req = add_row(con, "discovery", title="Zqdisc request")
    resp = add_row(con, "discovery", role="response", direction="theirs to us", title="Zqdisc response", in_reply_to=req, status="responded")
    erase_now(con, [req])
    r = con.execute("SELECT in_reply_to, version FROM discovery WHERE discovery_id = ?", (resp,)).fetchone()
    assert (r["in_reply_to"], r["version"]) == (None, 2)
    assert set(tables_naming(con, req)) == {("discovery_versions", "in_reply_to")}
    assert verify_audit(con)[1] is None and erase.problems(con) == [] and run_check(con, files=False)[1] == 0


def test_an_erased_draft_is_cleared_from_a_discovery_row_that_names_it_and_its_uses_go(con):
    from arepo import drafts as dr
    with open(os.path.join(os.path.dirname(con.execute("PRAGMA database_list").fetchone()[2]), "zqd.txt"), "w") as f:
        f.write("a made-up draft")
    d = dr.add_draft(con, title="Zqdraft set", kind="discovery set", who="Hermes", file_path="zqd.txt", front_id="FR1")["draft_id"]
    dv = add_row(con, "discovery", draft_id=d)
    au = add_row(con, "authority")
    from arepo.tables.authorities import use_authority          # through the module, so the use is in the log too (part PC's both-ways check)
    use_authority(con, au, d, "motion", who="Hermes")
    con.commit()
    erase_now(con, [d])
    assert con.execute("SELECT draft_id FROM discovery WHERE discovery_id = ?", (dv,)).fetchone()[0] is None
    assert con.execute("SELECT count(*) FROM authority_uses").fetchone()[0] == 0
    assert con.execute("SELECT count(*) FROM authorities").fetchone()[0] == 1               # the authority itself is never erased by it
    assert set(tables_naming(con, d)) == {("discovery_versions", "draft_id")}
    assert verify_audit(con)[1] is None and erase.problems(con) == [] and run_check(con, files=False)[1] == 0


# ------------------------------------------------------------------------------------------------------- the hooks
def test_the_tables_package_has_four_stub_modules_with_the_same_small_interface():
    from arepo import tables
    names = [m.__name__.rsplit(".", 1)[1] for m in tables.MODULES]
    assert names == ["docket", "discovery", "authorities", "costs"]
    for m, lane in zip(tables.MODULES, (lanes.DOCKET, lanes.DISCOVERY, lanes.AUTHORITY, lanes.COST)):
        assert m.LANE is lane
        for fn in ("problems", "counts", "moved", "register_tools", "add_parsers", "workbench"):
            assert callable(getattr(m, fn)), (names, fn)


def test_empty_hooks_change_nothing_in_the_check_the_progress_or_the_summary_line(con):
    from arepo import progress, tables
    text, blocking, summ = run_check(con, files=False)
    assert blocking == 0 and "tables" not in summ
    assert tables.problems(con) == [] and tables.counts(con) == {} and tables.moved(con, []) == {}
    assert "tables" not in progress._what_moved(con, 0)


def test_the_checker_takes_a_tables_problems_as_blocking_and_its_counts_as_things_to_know(con, monkeypatch):
    from arepo import tables
    monkeypatch.setattr(tables.docket, "problems", lambda c: ["DK1 doesn't agree with its paper"])
    monkeypatch.setattr(tables.costs, "counts", lambda c: {"rows": 3})
    text, blocking, summ = run_check(con, files=False)
    assert blocking == 1 and "DK1 doesn't agree with its paper" in text
    assert summ["tables"] == {"costs": {"rows": 3}}


def test_what_a_table_says_it_moved_reaches_since_last_time(con, monkeypatch):
    from arepo import progress, tables
    monkeypatch.setattr(tables.docket, "moved", lambda c, rows: {"docket": ["DK1"]} if rows else {})
    m = progress._what_moved(con, 0)
    assert m["tables"] == {"docket": ["DK1"]}
    monkeypatch.setattr(tables.docket, "workbench", lambda c, moved, listing, pick: {"docket_changed": listing(moved.get("docket", []))})
    out = progress.progress(con, who="Test", mark=False)
    assert out["workbench"]["docket_changed"] == {"count": 1, "items": ["DK1"]}


def test_the_plug_gives_each_table_its_turn_to_register_tools(lanes_db, monkeypatch):
    from arepo import plug, tables
    seen = []
    monkeypatch.setattr(tables.costs, "register_tools", lambda server, tool, run, log: seen.append((server, tool, run, log)))
    server = plug.build_server(lanes_db)
    assert len(seen) == 1 and seen[0][0] is server and all(callable(x) for x in seen[0][1:3])


def test_the_command_line_gives_each_table_its_turn_to_add_verbs(monkeypatch):
    from arepo import cli, tables
    seen = []
    monkeypatch.setattr(tables.authorities, "add_parsers", lambda sub, db_arg: seen.append((sub, db_arg)))
    with pytest.raises(SystemExit):
        cli.main(["--version"])
    assert len(seen) == 1 and seen[0][1] is cli._db_arg


def test_propose_clock_can_be_left_for_the_caller_to_commit(con):
    r = pr.propose_clock(con, label="Response due: made up", due_date="2027-02-01", sources=["C1"], proposed_by="Hermes", commit=False)
    assert con.in_transaction and con.execute("SELECT status FROM proposals WHERE proposal_id = ?", (r["proposal_id"],)).fetchone()[0] == "pending"
    con.rollback()
    assert con.execute("SELECT count(*) FROM proposals WHERE proposal_id = ?", (r["proposal_id"],)).fetchone()[0] == 0
    r2 = pr.propose_clock(con, label="Response due: made up", due_date="2027-02-01", sources=["C1"], proposed_by="Hermes")
    con.rollback()
    assert con.execute("SELECT count(*) FROM proposals WHERE proposal_id = ?", (r2["proposal_id"],)).fetchone()[0] == 1      # the default still commits


def test_nothing_but_a_tick_writes_a_clock():
    """DESIGN 4: no code path outside proposals.accept inserts into clocks (the one other is the old timeline's import)."""
    root = os.path.join(CODE, "arepo")
    found = set()
    n = 0
    for dp, _, fs in os.walk(root):
        for f in fs:
            if f.endswith(".py"):
                n += 1
                if re.search(r"INSERT\s+(OR\s+\w+\s+)?INTO\s+clocks\b", open(os.path.join(dp, f), encoding="utf-8").read(), re.I):
                    found.add(os.path.relpath(os.path.join(dp, f), root))
    assert n > 30 and os.path.isdir(os.path.join(root, "tables"))
    assert found == {"proposals.py", os.path.join("importers", "legacy_spine.py")}, found
    for f in os.listdir(os.path.join(root, "tables")):
        if f.endswith(".py"):
            src = open(os.path.join(root, "tables", f), encoding="utf-8").read()
            assert not re.search(r"\b(INSERT|UPDATE|DELETE)\b[^\"']{0,40}\bclocks\b", src, re.I), f
