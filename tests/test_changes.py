"""Stage D (schema 7): a clock, letter or contradiction already in the record changes only by a ticked change, and every
version is kept. Andy's yes of 10 November to "Hermes proposes changes to existing clocks, letters and divergences".
Made-up data only."""
import asyncio
import json
import sqlite3

import pytest

from arepo import proposals, record
from arepo.check import run_check
from arepo.clocks import upcoming
from arepo.db import ArepoError, connect, verify_audit
from arepo.progress import behind, open_register


def _tick(con, pid, who="Andy"):
    msg = record.decide_proposal(con, pid, accept=True, who=who)
    con.commit()
    return msg


def test_a_vacated_hearing_changes_only_when_ticked_and_its_first_version_is_kept(sample_db):
    db, _ = sample_db
    con = connect(db)
    before = dict(con.execute("SELECT * FROM clocks WHERE clock_id = 'K2'").fetchone())
    p = proposals.propose_change(con, row_id="K2", changes={"status": "vacated"}, why="Made up: the court took the hearing off calendar.",
                                 sources=["SMP000004"], proposed_by="Hermes")
    assert p["kind"] == "change" and "waits for a person's tick" in p["message"]
    assert dict(con.execute("SELECT * FROM clocks WHERE clock_id = 'K2'").fetchone()) == before      # nothing changed yet
    assert "1 change" in behind(con)["line"]
    assert "version 2" in _tick(con, p["proposal_id"])
    k2 = con.execute("SELECT * FROM clocks WHERE clock_id = 'K2'").fetchone()
    assert k2["status"] == "vacated" and k2["version"] == 2 and k2["label"] == before["label"]
    kept = proposals.versions(con, "K2")
    assert [v["version"] for v in kept] == [1, 2]
    assert kept[0]["fields"]["status"] is None and kept[0]["fields"]["due_text"] == before["due_text"]
    assert kept[1]["why"].startswith("Made up") and kept[1]["rests_on"] == ["SMP000004"] and kept[1]["made_by"] == "Andy"
    opened = record.open_any(con, "K2")
    assert opened["version"] == 2 and len(opened["versions"]) == 2 and "every earlier version is kept" in opened["note"].lower()
    # A vacated clock is off the live clocks: the next clock, the 21-day check and the register skip it.
    assert [c["clock_id"] for c in upcoming(con, as_of="2025-01-20T00:00:00+00:00")["clocks"]] == []
    assert "K2" not in open_register(con, as_of="2025-01-20T00:00:00+00:00")["footer"]
    text, blocking, s = run_check(con)
    assert blocking == 0, text
    assert s["changes_ticked"] == 1 and "Every change ticked" in text
    assert verify_audit(con)[1] is None
    log = json.loads(con.execute("SELECT detail_json FROM audit WHERE action = 'accept' ORDER BY seq DESC LIMIT 1").fetchone()[0])
    sha2 = con.execute("SELECT sha256 FROM row_versions WHERE row_id = 'K2' AND version = 2").fetchone()[0]
    assert log["kind"] == "change" and log["row_id"] == "K2" and log["version"] == 2 and log["sha256"] == sha2


def test_a_moved_date_rewrites_the_words_from_the_day_and_both_zones(sample_db):
    db, _ = sample_db
    con = connect(db)
    pid = proposals.propose_change(con, row_id="K1", changes={"due_date": "2025-01-17"}, why="Made up: the parties agreed a week more.",
                                   sources=["C1"], proposed_by="Hermes")["proposal_id"]
    _tick(con, pid)
    k1 = con.execute("SELECT * FROM clocks WHERE clock_id = 'K1'").fetchone()
    assert k1["due_date"] == "2025-01-17" and k1["due_text"] == "Friday 17 January 2025" and k1["version"] == 2
    assert open_register(con, as_of="2025-01-12T12:00:00+00:00")["footer"].startswith("open: 1 contradiction to sort · next clock K1 Responses due: Friday 17 January 2025")
    # Words that name a plain day carry the day with them; words that don't must come with a day, or with none.
    pid = proposals.propose_change(con, row_id="K1", changes={"due_text": "Mon 1/20/2025"}, why="Made up: moved again.",
                                   sources=["C1"], proposed_by="Hermes")["proposal_id"]
    _tick(con, pid)
    assert con.execute("SELECT due_date, version FROM clocks WHERE clock_id = 'K1'").fetchone()[:] == ("2025-01-20", 3)
    with pytest.raises(ArepoError, match="don't name a plain day"):
        proposals.propose_change(con, row_id="K1", changes={"due_text": "to be set at the next hearing"}, why="w", sources=["C1"], proposed_by="m")
    pid = proposals.propose_change(con, row_id="K1", changes={"due_text": "to be set at the next hearing", "due_date": None},
                                   why="Made up: off until reset.", sources=["C1"], proposed_by="m")["proposal_id"]
    _tick(con, pid)
    assert con.execute("SELECT due_date FROM clocks WHERE clock_id = 'K1'").fetchone()[0] is None
    assert [v["version"] for v in proposals.versions(con, "K1")] == [1, 2, 3, 4]
    assert run_check(con)[1] == 0


def test_what_a_change_may_not_do(sample_db):
    db, _ = sample_db
    con = connect(db)
    for row_id, changes, sources, match in (
            ("K9", {"status": "done"}, ["C1"], "no clock K9"),
            ("X1", {"status": "done"}, ["C1"], "isn't a clock"),
            ("K1", {"legacy_ref": "x"}, ["C1"], "can't be changed"),
            ("K1", {}, ["C1"], "Say what changes"),
            ("K1", {"status": "done"}, [], "rest on at least one thing"),
            ("K1", {"status": "done"}, ["K1"], "can't rest on K1 itself"),
            ("D2", {"status": "closed"}, ["C1"], "already says that")):
        with pytest.raises(ArepoError, match=match):
            proposals.propose_change(con, row_id=row_id, changes=changes, why="w", sources=sources, proposed_by="m")
    from arepo.notes import add_note
    nid = add_note(con, kind="observation", title="A thought", body="b", who="Hermes")
    with pytest.raises(ArepoError, match="not part of the record"):
        proposals.propose_change(con, row_id="K1", changes={"status": "done"}, why="w", sources=[nid], proposed_by="m")
    assert con.execute("SELECT count(*) FROM proposals").fetchone()[0] == 0


def test_a_change_proposed_against_an_older_version_cant_be_ticked(sample_db):
    db, _ = sample_db
    con = connect(db)
    first = proposals.propose_change(con, row_id="D1", changes={"status": "resolved"}, why="Made up: agreed.", sources=["C1"], proposed_by="m")
    second = proposals.propose_change(con, row_id="D1", changes={"why": "Made up: it matters less now."}, why="w", sources=["C1"], proposed_by="m")
    _tick(con, first["proposal_id"])
    with pytest.raises(ArepoError, match="has changed since this was proposed"):
        record.decide_proposal(con, second["proposal_id"], accept=True, who="Andy")
    con.rollback()
    assert con.execute("SELECT version, status FROM contradictions WHERE d_id = 'D1'").fetchone()[:] == (2, "resolved")


def test_a_corrected_letter_is_found_by_its_new_words_and_keeps_its_old_ones(sample_db):
    from arepo.search import search
    db, _ = sample_db
    con = connect(db)
    old = con.execute("SELECT content FROM correspondence WHERE corr_id = 'C2'").fetchone()[0]
    pid = proposals.propose_change(con, row_id="C2", changes={"content": "A corrected line about the zebra deposit"},
                                   why="Made up: the register misdescribed it.", sources=["SMP000004"], proposed_by="m")["proposal_id"]
    _tick(con, pid)
    hits = [h["id"] for h in search(con, "zebra", kinds=["correspondence"])]
    assert "C2" in hits
    assert proposals.versions(con, "C2")[0]["fields"]["content"] == old
    assert run_check(con)[1] == 0


def test_a_row_ticked_in_and_then_changed_still_checks_as_ticked(sample_db):
    db, _ = sample_db
    con = connect(db)
    pid = proposals.propose_clock(con, label="Reply due", due_date="2026-12-04", sources=["C1"], proposed_by="m")["proposal_id"]
    _tick(con, pid)
    pid = proposals.propose_change(con, row_id="K3", changes={"status": "met"}, why="Made up: the reply went in.", sources=["C2"],
                                   proposed_by="m")["proposal_id"]
    _tick(con, pid)
    text, blocking, s = run_check(con)
    assert blocking == 0, text
    assert s["ticked_in"]["clock"] == 1 and s["changes_ticked"] == 1


def test_the_checker_catches_versions_and_rows_changed_outside_arepo(sample_db):
    db, _ = sample_db
    con = connect(db)
    pid = proposals.propose_change(con, row_id="K2", changes={"status": "vacated"}, why="w", sources=["C1"], proposed_by="m")["proposal_id"]
    _tick(con, pid)
    assert run_check(con)[1] == 0
    with pytest.raises(sqlite3.DatabaseError, match="changes only by a ticked change"):
        con.execute("UPDATE clocks SET status = NULL WHERE clock_id = 'K2'")
    with pytest.raises(sqlite3.DatabaseError, match="kept as made"):
        con.execute("UPDATE row_versions SET why = 'x' WHERE row_id = 'K2'")
    # Someone with the database file in hand takes the guards off:
    con.execute("DROP TRIGGER clocks_changed_by_tick")
    con.execute("UPDATE clocks SET status = 'open' WHERE clock_id = 'K2'")
    con.commit()
    assert "K2 (not as its last ticked change left it)" in run_check(con)[0]
    con.execute("DROP TRIGGER row_versions_no_update")
    con.execute("UPDATE row_versions SET fields_json = replace(fields_json, 'Hearing', 'Something') WHERE row_id = 'K2' AND version = 1")
    con.commit()
    assert "K2 version 1 (not as made)" in run_check(con)[0]
    con.execute("UPDATE clocks SET version = 5 WHERE clock_id = 'K1'")
    con.commit()
    assert "K1 (it's at version 5, with no versions kept)" in run_check(con)[0]


def test_the_plug_proposes_a_change_only_to_a_row_it_has_read(sample_db):
    from arepo.plug import build_server
    db, _ = sample_db
    srv = build_server(db)

    def call(tool, **args):
        return json.loads(asyncio.run(srv.call_tool(tool, args)).content[0].text)
    refused = call("propose_change", row_id="K2", changes={"status": "vacated"}, why="w", sources=["C1"], proposed_by="Hermes")
    assert "Read these in full" in refused["error"] and "K2" in refused["error"]
    call("clocks")
    call("correspondence")
    ok = call("propose_change", row_id="K2", changes={"status": "vacated"}, why="w", sources=["C1"], proposed_by="Hermes")
    assert ok["result"]["kind"] == "change" and "1 change" in ok["record_behind"]
    assert call("list_proposals", kind="change")["result"][0]["payload"]["row_id"] == "K2"
    assert connect(db).execute("SELECT version FROM clocks WHERE clock_id = 'K2'").fetchone()[0] == 1     # the plug never ticks


def test_a_version_6_database_comes_up_to_7_with_the_new_guards(sample_db, tmp_path):
    from conftest import make_old_db
    from arepo.db import migrate
    db, _ = sample_db
    con = connect(db)
    pid = proposals.propose_letter(con, date="2026-11-10", channel="email", parties="a → b", content="c", status="sent", sources=["C1"],
                                   proposed_by="m")["proposal_id"]
    _tick(con, pid)
    old = make_old_db(db, str(tmp_path / "v6.db"), "6")
    raw = sqlite3.connect(old)
    assert raw.execute("SELECT count(*) FROM sqlite_master WHERE type = 'trigger' AND name LIKE '%ticked_kept'").fetchone()[0] == 3
    raw.close()
    assert "up to version 10" in migrate(old, who="test")
    con = connect(old)
    names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")}
    assert "clocks_changed_by_tick" in names and "row_versions_no_delete" in names and not any("ticked_kept" in n for n in names)
    assert con.execute("SELECT version FROM correspondence WHERE corr_id = 'C3'").fetchone()[0] == 1
    text, blocking, _ = run_check(con)
    assert blocking == 0, text
    pid = proposals.propose_change(con, row_id="C3", changes={"status": "received"}, why="w", sources=["C1"], proposed_by="m")["proposal_id"]
    _tick(con, pid)
    assert run_check(con)[1] == 0


def test_the_progress_update_and_the_review_see_a_ticked_change(sample_db):
    from arepo.progress import progress, render_progress
    from arepo.review import _since_items
    db, _ = sample_db
    con = connect(db)
    progress(con, who="Andy")                       # the bookmark: now
    pid = proposals.propose_change(con, row_id="K2", changes={"status": "vacated"}, why="Made up: off calendar.", sources=["C1"],
                                   proposed_by="Hermes")["proposal_id"]
    _tick(con, pid)
    p = progress(con, who="Andy")
    assert p["entered_the_record"]["changes_ticked"]["count"] == 1
    assert "K2 is now version 2: Made up: off calendar." in render_progress(p)
    news = [i for i in _since_items(con, "2000-01-01T00:00:00+00:00") if i["id"] == "K2"]
    assert news and news[0]["what"] == "clock changed (version 2)" and "C1" in news[0]["anchors"]
