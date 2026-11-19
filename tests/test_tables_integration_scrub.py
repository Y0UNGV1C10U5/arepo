"""The backup scrub with the four tables (the integration part): a format-12 backup that held a document with a docket, a discovery and
a cost row resting on it is scrubbed; an authority's cleared copy is the scrub's own known side change (its own gate rule); a backup
made before a row's paper was corrected is refused and left alone, and the preview says so. Made-up data only."""
import json
import os
import shutil

import pytest

from arepo import erase, hidden, scrub
from arepo.check import run_check
from arepo.db import connect, verify_audit, verify_backup
from arepo.tables import authorities as au
from arepo.tables import costs as ct
from erase_helpers import WHY, hide
from scrub_helpers import SCRUB_WHY, count, do_scrub, everywhere, folder_of, make_backup, restore, snapshot
from tables_world import open_case, seed, out

pytestmark = pytest.mark.skipif(not shutil.which("pdftoppm") or not shutil.which("tesseract"), reason="needs Poppler and Tesseract")

DOC, STAMP = "DOC0003", "SMP000004"
WORDS = ("zqdkt", "zqdisc", "zqcost", "zqparty")


def _backups(db):
    return folder_of(db)


def clean_db(path):
    c = connect(path)
    try:
        return run_check(c, files=False)[1] == 0 and erase.problems(c, files=False) == [] and verify_audit(c)[1] is None
    finally:
        c.close()


def world(lanes_db, copy=False, extra=None):
    """b1: made while the rows rest on the document in view. b2: made after the document and its rows went out of view. Then erase all."""
    con = open_case(lanes_db)
    ids = seed(con, doc=DOC, stamp=STAMP, copy=copy)
    w = type("W", (), {})()
    w.con, w.db, w.ids = con, lanes_db, ids
    w.extra = extra(con) if extra else None
    con.commit()
    w.rows = [ids["docket"], ids["discovery"], ids["cost"]]
    w.all = [DOC] + w.rows
    w.folder = folder_of(lanes_db)
    w.b1 = os.path.basename(make_backup(con, "nightly1"))
    hide(con, [DOC])                                                    # the cascade takes the three rows out with it
    w.b2 = os.path.basename(make_backup(con, "nightly2"))
    return w


def erase_all(w):
    fp = erase.preview(w.con, w.all)["preview_sha256"]
    w.result = erase.erase(w.con, w.all, who="Andy", why=WHY, preview_sha256=fp)
    w.before, w.after = w.result["backups"]
    return w


def scrub_all(w, **kw):
    p = scrub.preview(w.con, w.all, **kw)
    return scrub.scrub(w.con, w.all, who="Andy", why=SCRUB_WHY, preview_sha256=p["preview_sha256"], **kw)


def test_a_format_12_backup_that_held_a_document_with_three_rows_on_it_is_scrubbed(lanes_db, tmp_path):
    w = erase_all(world(lanes_db))
    for name in (w.b1, w.b2):
        assert any(count(os.path.join(w.folder, name), word) for word in WORDS)
    r = scrub_all(w)
    assert {w.b1, w.b2} <= set(r["scrubbed"])
    for name in (w.b1, w.b2, w.before):
        p = os.path.join(w.folder, name)
        assert all(count(p, word) == 0 for word in WORDS), name
        c = restore(p, tmp_path, name + ".restored.db")
        for t in ("docket", "discovery", "costs"):
            assert c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM taken_out WHERE change = 'erased'").fetchone()[0] == 4
        c.close()
        assert clean_db(str(tmp_path / (name + ".restored.db"))), name
        assert verify_backup(w.db, p)["problems"] == [], name
    assert everywhere(os.path.dirname(w.db), "zqdkt") == [] and clean_db(w.db)



def test_a_backup_is_scrubbed_when_the_erase_cleared_an_authoritys_copy_and_it_is_its_own_known_side_change(lanes_db, tmp_path):
    w = world(lanes_db, copy=True)
    aid = w.ids["authority"]
    erase_all(w)
    live = au.open_authority(w.con, aid)
    assert live["copy_doc"] is None and live["version"] == 2
    r = scrub_all(w)
    assert {w.b1, w.b2} <= set(r["scrubbed"]), r["not_scrubbed"]
    for name in (w.b1, w.b2, w.before):
        p = os.path.join(w.folder, name)
        assert all(count(p, word) == 0 for word in WORDS), name
        c = restore(p, tmp_path, name + ".restored.db")
        a = au.open_authority(c, aid)
        assert a["copy_doc"] is None and a["copy_stamp"] is None and a["version"] == 2 and a["status"] == live["status"]
        assert a["citation"] == live["citation"] and a["says"] == live["says"] and a["changed_by"] == live["changed_by"]
        c.close()
        assert clean_db(str(tmp_path / (name + ".restored.db"))), name
        assert verify_backup(w.db, p)["problems"] == [], name
    assert clean_db(w.db)


def test_a_checked_authority_drops_to_needs_re_check_in_the_scrubbed_backup_too(lanes_db, tmp_path):
    from authorities_helpers import checked

    def make(con):
        a = checked(con, citation="Zqchk v. Copy, 2 Test 2 (2002)", copy_doc=DOC, copy_stamp=STAMP)
        return a if isinstance(a, str) else a["authority_id"]
    w = world(lanes_db, extra=make)
    aid = w.extra
    w.b0 = w.b1                                  # made after the authority was checked, while the document was still in view
    erase_all(w)
    r = scrub_all(w)
    assert {w.b1, w.b2} <= set(r["scrubbed"]), r["not_scrubbed"]
    c = restore(os.path.join(w.folder, w.b0), tmp_path, "b0.restored.db")
    got = au.open_authority(c, aid)
    assert got["status"] == "needs re-check" and got["copy_doc"] is None and got["checked_by"] and got["version"] == 3
    c.close()
    assert clean_db(str(tmp_path / "b0.restored.db"))


def test_a_response_whose_request_was_erased_is_cleared_in_the_backup_the_same_way(lanes_db, tmp_path):
    from tables_world import serve
    from arepo.tables import discovery as dv
    con = open_case(lanes_db)
    req = dv.add_discovery(con, role="request", kind="interrogatories", direction="ours to them", title="Zqdisc set one", who="Hermes")["discovery_id"]
    resp = dv.add_discovery(con, role="response", kind="interrogatories", direction="theirs to us", title="Zqanswer", who="Hermes", in_reply_to=req)["discovery_id"]
    con.commit()
    w = type("W", (), {})()
    w.con, w.db, w.all, w.folder = con, lanes_db, [req], folder_of(lanes_db)
    w.b1 = os.path.basename(make_backup(con, "nightly1"))
    hide(con, [req])
    w.b2 = os.path.basename(make_backup(con, "nightly2"))
    erase_all(w)
    r = scrub_all(w)
    assert {w.b1, w.b2} <= set(r["scrubbed"]), r["not_scrubbed"]
    for name in (w.b1, w.b2):
        c = restore(os.path.join(w.folder, name), tmp_path, name + ".restored.db")
        row = c.execute("SELECT in_reply_to, version FROM discovery WHERE discovery_id = ?", (resp,)).fetchone()
        assert (row[0], row[1]) == (None, 2)
        c.close()
        assert clean_db(str(tmp_path / (name + ".restored.db")))


def _faulty_clear(extra_sql):
    real = erase._clear_what_names_them

    def faulty(con, ids, who):
        real(con, ids, who)
        from conftest import force
        force(con, extra_sql)
    return faulty


@pytest.mark.parametrize("fault", ["a changed citation", "a changed status", "a field of another authority", "a made-up use"])
def test_a_scrub_that_changes_more_than_the_clearing_is_refused_and_the_backup_is_left_byte_for_byte(lanes_db, monkeypatch, fault):
    w = world(lanes_db, copy=True)
    other = au.add_authority(w.con, kind="rule", citation="Zqother rule 9", who="Hermes")["authority_id"]
    w.con.commit()
    w.b1 = os.path.basename(make_backup(w.con, "nightly1"))
    sql = {"a changed citation": f"UPDATE authorities SET citation = 'Zqforged' WHERE authority_id = '{w.ids['authority']}'",
           "a changed status": f"UPDATE authorities SET good_law = 'good law' WHERE authority_id = '{w.ids['authority']}'",
           "a field of another authority": f"UPDATE authorities SET says = 'Zqforged' WHERE authority_id = '{other}'",
           "a made-up use": "INSERT INTO authority_uses(authority_id, used_in, where_text, added_at, added_by) VALUES "
                            f"('{other}', 'FR1', 'Zqforged', '2026-01-01T00:00:00+00:00', 'x')"}[fault]
    erase_all(w)
    before = snapshot(w.folder)
    real = erase._clear_what_names_them
    monkeypatch.setattr(erase, "_clear_what_names_them", _faulty_clear(sql))
    r = scrub_all(w, backups=[w.b1])
    monkeypatch.setattr(erase, "_clear_what_names_them", real)
    assert r["scrubbed"] == [] and w.b1 in r["not_scrubbed"]
    assert "don't add up" in r["not_scrubbed"][w.b1], r["not_scrubbed"][w.b1]
    assert sha_of(w.folder, w.b1) == before[w.b1]


def sha_of(folder, name):
    from arepo.db import sha256_file
    return sha256_file(os.path.join(folder, name))


def test_a_scrub_that_clears_a_copy_that_names_something_not_erased_is_refused(lanes_db, monkeypatch):
    w = world(lanes_db, copy=True)
    keep = au.add_authority(w.con, kind="rule", citation="Zqkeep rule 1", who="Hermes", copy_doc="DOC0001", copy_stamp="SMP000001")["authority_id"]
    w.con.commit()
    w.b1 = os.path.basename(make_backup(w.con, "nightly1"))
    erase_all(w)
    before = sha_of(w.folder, w.b1)
    real = erase._clear_what_names_them

    def greedy(con, ids, who):
        real(con, ids, who)
        from arepo import lanes
        lanes.update(con, lanes.AUTHORITY, keep, {"copy_doc": lanes.CLEAR, "copy_stamp": lanes.CLEAR}, who=who, why="the copy it pointed at was erased for good")
    monkeypatch.setattr(erase, "_clear_what_names_them", greedy)
    r = scrub_all(w, backups=[w.b1])
    assert r["scrubbed"] == [] and sha_of(w.folder, w.b1) == before


# ----------------------------------------------------------------------- P4: a backup made before a row's paper was corrected
def test_a_backup_made_before_a_cost_was_corrected_is_refused_and_left_alone_and_the_preview_says_so(lanes_db, tmp_path):
    con = open_case(lanes_db)
    cid = ct.add_cost(con, direction="paid by us", category="copying", description="Zqonce copies", amount="5.00", incurred_on="2025-03-05",
                      proof_doc=DOC, proof_stamp=STAMP, who="Hermes")
    con.commit()
    w = type("W", (), {})()
    w.con, w.db, w.folder, w.all = con, lanes_db, folder_of(lanes_db), [DOC]
    w.before_fix = os.path.basename(make_backup(con, "beforefix"))
    ct.update_cost(con, cid, who="Hermes", why="wrong receipt", proof_doc="DOC0001", proof_stamp="SMP000001")
    con.commit()
    w.after_fix = os.path.basename(make_backup(con, "afterfix"))
    erase_all(hide_first(w))
    p = scrub.preview(con, w.all)
    states = {b["name"]: b for b in p["backups"]}
    old = states[w.before_fix]
    assert old["state"] == "not scrubbed" and cid in old["reason"] and "left exactly as it is" in old["reason"]
    assert "corrected" in old["reason"] and "no longer rests on it" in old["reason"]            # the preview says why: the live row moved on
    assert states[w.after_fix]["state"] == "holds it"
    keep = snapshot(w.folder)[w.before_fix]
    r = scrub.scrub(con, w.all, who="Andy", why=SCRUB_WHY, preview_sha256=p["preview_sha256"])
    assert w.after_fix in r["scrubbed"] and w.before_fix not in r["scrubbed"]
    assert snapshot(w.folder)[w.before_fix] == keep and count(os.path.join(w.folder, w.before_fix), "zqonce") > 0
    c = restore(os.path.join(w.folder, w.after_fix), tmp_path, "fixed.restored.db")
    assert ct.open_cost(c, cid)["proof_doc"] == "DOC0001" and c.execute("SELECT count(*) FROM documents WHERE doc_id = ?", (DOC,)).fetchone()[0] == 0
    c.close()
    assert clean_db(str(tmp_path / "fixed.restored.db")) and clean_db(lanes_db)
    assert verify_backup(lanes_db, os.path.join(w.folder, w.before_fix))["problems"] == []          # still a good, whole backup of the record as it was


def hide_first(w):
    hide(w.con, w.all)
    return w
