"""R120 fix: a page the machine step took in with nobody looking can later be given a real look by a person or an AI.

The new look is a NEW row and a NEW log line; the machine's look stays as it was and is told as replaced. From then on the new
look is the page's look for every reader and for the mark rules. Made-up data only (tray built with the helpers of
tests/test_machine_intake.py; the machine step is the real one under its own name, machine_intake.WHO)."""
import io
import json
import os
import signal

import pytest

from arepo import intake, machine_intake, progress, record
from arepo.arrivals import arrive_inbox
from arepo.check import run_check
from arepo.db import ArepoError, connect
from arepo.machine_intake import machine_intake as take_in
from test_machine_intake import (_inbox, _mail, _put, _scanned_pdf, _snapshot, _text_pdf, _wrap, stand_in)  # noqa: F401  (stand_in is autouse)
from conftest import force

MACHINE = machine_intake.WHO
PERSON, ANOTHER, AN_AI = "A. Person (made up)", "B. Person (made up)", "An AI (made up)"
LOOK = dict(page_type="scan", marks=["stamp"], contested=False, note="A made-up page with one round stamp in the corner.")
CONTESTED = dict(page_type="native_text", marks=["signature_ink"], contested=True, note="A made-up page with a signature at the bottom that is disputed.")


def _photo(text):
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new("RGB", (1700, 2200), "white")
    d = ImageDraw.Draw(im)
    try:
        font = ImageFont.load_default(size=44)
    except TypeError:
        font = None
    for n, line in enumerate(_wrap(text, 40)):
        d.text((100, 100 + n * 80), line, fill="black", font=font)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def _hand_intake(con, doc_id, who):
    """A whole document taken in the ordinary way, page by page, by a person or an AI."""
    pages = intake.start(con, doc_id, who=who)["stamps"]
    for st in pages:
        intake.render(con, st, who=who)
        intake.look(con, st, who=who, page_type="native_text", marks=["none"], contested=False, note="A made-up page of ordinary text.")
        intake.extract(con, st, who=who)
        intake.page_done(con, st, who=who, disagreement="none")
    intake.finish(con, doc_id, who=who)
    return pages


@pytest.fixture
def tray(lanes_db):
    """Made-up tray: five documents from three emails (a text page each; one attachment of two pages), a scanned notice and a photo.
    A person's whole intake of one document and an AI's of another are done by hand first. Then the machine takes in the rest."""
    con, folder = _inbox(lanes_db)
    _put(folder, "Inbox/scanned notice.pdf", _scanned_pdf("A MADE-UP SCANNED NOTICE. The tenant is asked to leave the bicycles in the shed and not in the hall. "
                                                         "The shed key is kept with the manager."))
    _put(folder, "Inbox/notice photo.png", _photo("A MADE-UP PHOTOGRAPH OF A NOTICE. The notice says the bins go out on Monday and the gate stays shut all week."))
    arrive_inbox(con, who="Test", report=False)
    waiting = {w["file_name"]: w["doc_id"] for w in intake.tray(con)["waiting"]}
    return con, folder, waiting


def _take_in_the_tray(con, hand_docs=()):
    res = take_in(con)           # the real step, under its own name
    assert res["counts"]["failed"] == 0 and not res["stopped_early"], res["message"]
    return res


def _doc_of(con, like):
    return con.execute("SELECT doc_id FROM documents WHERE file_name LIKE ? ORDER BY doc_id", (like,)).fetchone()[0]


def _stamp(con, doc_id, page=1):
    return con.execute("SELECT stamp FROM pages WHERE doc_id = ? AND page_num = ?", (doc_id, page)).fetchone()[0]


def _everything(con):
    """Every row of every table, in rowid order (the search index's own shadow tables left out), as plain tuples."""
    out = {}
    for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'search_index_%' ORDER BY name").fetchall():
        out[name] = [tuple(r) for r in con.execute(f'SELECT * FROM "{name}" ORDER BY rowid').fetchall()]
    return out


def _only_added(before, after, added: dict):
    """No row that existed is changed or gone; rows were added only where named, and as many as named."""
    for t, rows in before.items():
        assert after[t][:len(rows)] == rows, f"a row of {t} changed"
        assert len(after[t]) - len(rows) == added.get(t, 0), f"{t}: {len(after[t]) - len(rows)} rows added, expected {added.get(t, 0)}"


def _clean(con, doc_id=None):
    assert run_check(con)[1] == 0
    for (d,) in con.execute("SELECT doc_id FROM intakes"):
        assert intake.checks(con, d)["counts"] == {"order": 0, "marks_unresolved": 0, "flags": {}, "unbanked": 0}, d


# ---------------------------------------------------------------------------------------------------- the three kinds of page
@pytest.mark.parametrize("kind", ["text page", "scanned page", "picture page"])
def test_a_person_gives_a_machine_page_a_real_look_and_every_reader_shows_it(tray, kind):
    con, folder, waiting = tray
    _take_in_the_tray(con)
    seen = {"text page": "native_text", "scanned page": "scan", "picture page": "image_only"}[kind]
    doc = con.execute("SELECT intake_doc FROM page_reviews WHERE reviewer = ? AND page_type_seen = ? ORDER BY review_id", (MACHINE, seen)).fetchone()[0]
    stamp = _stamp(con, doc)
    assert intake._intake(con, doc)["status"] == "complete"
    _clean(con)
    machine_row = con.execute("SELECT * FROM page_reviews WHERE page_id = (SELECT page_id FROM pages WHERE stamp = ?)", (stamp,)).fetchone()
    assert machine_row["reviewer"] == MACHINE
    docs_before, files_before, log_before = con.execute("SELECT * FROM documents WHERE doc_id = ?", (doc,)).fetchone(), _snapshot(folder), \
        con.execute("SELECT count(*) FROM audit WHERE action = 'intake-look'").fetchone()[0]
    before = _everything(con)

    out = intake.look(con, stamp, who=PERSON, **LOOK)

    after = _everything(con)
    _only_added(before, after, {"page_reviews": 1, "audit": 1})            # one new look row, one new log line, nothing else touched
    assert tuple(con.execute("SELECT * FROM page_reviews WHERE review_id = ?", (machine_row["review_id"],)).fetchone()) == tuple(machine_row)
    assert con.execute("SELECT * FROM documents WHERE doc_id = ?", (doc,)).fetchone()[:] == docs_before[:]
    assert _snapshot(folder) == files_before                                # nothing filed, moved or written
    new = con.execute("SELECT * FROM page_reviews WHERE review_id = ?", (out["review_id"],)).fetchone()
    assert out["replaces"] == [machine_row["review_id"]] and new["review_id"] > machine_row["review_id"]
    assert (new["reviewer"], new["page_type_seen"], new["marks_present"], new["contested_flag"], new["intake_doc"]) == (PERSON, "scan", "stamp", "no", doc)
    assert new["eyes_on_note"] == LOOK["note"] and new["extract_methods"] is None and new["disagreement_note"] is None
    line = con.execute("SELECT * FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
    assert (line["action"], line["actor"], line["object_id"]) == ("intake-look", PERSON, stamp)
    assert json.loads(line["detail_json"])["review_id"] == new["review_id"] and json.loads(line["detail_json"])["replaces"] == [machine_row["review_id"]]
    assert con.execute("SELECT count(*) FROM audit WHERE action = 'intake-look'").fetchone()[0] == log_before + 1

    # every reader that shows a look shows the person's as the page's look
    the = intake._latest_look(con, new["page_id"])
    assert (the["reviewer"], the["marks_present"], the["page_type_seen"], the["eyes_on_note"], the["review_id"]) == (PERSON, "stamp", "scan", LOOK["note"], new["review_id"])
    assert the["bank_id"] and the["disagreement_note"] and the["text_review_id"] == machine_row["review_id"]      # its words and comparison stand
    st = [p for p in intake.status(con, doc)["pages"] if p["stamp"] == stamp][0]
    assert (st["step"], st["look_by"], st["machine_look_replaced"]) == ("done", PERSON, True)
    shown = record.open_page(con, stamp)
    assert [(l["review_id"], l["reviewer"], l["replaced_by"]) for l in shown["looks"]] == [(machine_row["review_id"], MACHINE, new["review_id"]), (new["review_id"], PERSON, None)]
    assert shown["looks"][-1]["marks_present"] == "stamp" and shown["words_banked_in"]["id"] == machine_row["bank_id"]
    assert intake.status(con, doc)["intake"] == "complete" and intake.tray(con)["in_progress"] == []
    _clean(con)

    # a second hand after that: refused as today, and so is the machine's own name
    for who in (ANOTHER, PERSON, AN_AI):
        with pytest.raises(ArepoError, match="already taken in"):           # the document is complete: the rule as it is for any page already looked at
            intake.look(con, stamp, who=who, **LOOK)
    with pytest.raises(ArepoError):
        intake.look(con, stamp, who=MACHINE, **LOOK)
    _only_added(before, _everything(con), {"page_reviews": 1, "audit": 1})
    _clean(con)


def test_the_machine_step_never_replaces_its_own_look(tray):
    con, folder, waiting = tray
    _take_in_the_tray(con)
    stamp = _stamp(con, _doc_of(con, "scanned notice%"))
    before = _everything(con)
    with pytest.raises(ArepoError, match="machine step never replaces"):
        intake.look(con, stamp, who=MACHINE, **LOOK)
    assert _everything(con) == before


def test_a_page_whose_first_look_was_a_persons_or_an_ais_keeps_todays_rule(tray):
    con, folder, waiting = tray
    people = [d for d in waiting.values()][:2]
    hand = {PERSON: people[0], AN_AI: people[1]}
    stamps = {who: _hand_intake(con, doc, who)[0] for who, doc in hand.items()}
    _take_in_the_tray(con)                                   # the machine takes in the rest and leaves these two alone
    before = _everything(con)
    for who, stamp in stamps.items():
        for by in (PERSON, ANOTHER, AN_AI):
            with pytest.raises(ArepoError, match="already taken in"):
                intake.look(con, stamp, who=by, **LOOK)
    assert _everything(con) == before
    _clean(con)


def test_a_look_that_says_something_is_contested_is_read_like_a_normal_intake(tray):
    con, folder, waiting = tray
    _take_in_the_tray(con)
    doc = _doc_of(con, "scanned notice%")
    stamp = _stamp(con, doc)
    machine_row = con.execute("SELECT * FROM page_reviews WHERE page_id = (SELECT page_id FROM pages WHERE stamp = ?)", (stamp,)).fetchone()
    out = intake.look(con, stamp, who=PERSON, **{**LOOK, "marks": ["signature_ink"], "contested": True, "note": "A made-up page, a disputed signature at the bottom."})
    assert "read_mark" in out["next"] and "stay as they were read" in out["next"]
    assert intake.checks(con, doc)["counts"]["marks_unresolved"] == 1
    assert [p["step"] for p in intake.status(con, doc)["pages"]] == ["mark to read"]
    assert [m["stamp"] for m in progress._marks_waiting(con)] == []        # nothing waits for a second reading yet: the first is not made
    with pytest.raises(ArepoError, match="already taken in"):
        intake.look(con, stamp, who=ANOTHER, **LOOK)                   # refused as today (and a contested look stands until its mark is read)
    with pytest.raises(ArepoError, match="close-up"):
        intake.read_mark(con, stamp, who=PERSON, reading="made-up name")
    pic = intake.render(con, stamp, who=PERSON, box=[0.1, 0.8, 0.5, 0.9], why="mark close-up")
    assert pic["re_scan_tripped"].startswith("RE-SCAN TRIPPED")        # a close-up of a page already read is logged as a re-scan, as ever
    got = intake.read_mark(con, stamp, who=PERSON, reading="a made-up name, as written", load_bearing=True)
    assert got["mark_status"] == "awaiting a second read"
    assert [m["stamp"] for m in progress._marks_waiting(con)] == [stamp]  # the readers of waiting marks see the person's look as the page's
    got = intake.read_mark(con, stamp, who=ANOTHER, reading="a made-up name, as written", independent=True, ticked=True)
    assert got["mark_status"] == "resolved"
    row = con.execute("SELECT * FROM page_reviews WHERE page_id = (SELECT page_id FROM pages WHERE stamp = ?) ORDER BY review_id DESC", (stamp,)).fetchone()
    assert (row["mark_read_primary"], row["mark_reader_primary"], row["mark_reader_independent"], row["reviewer"]) == ("a made-up name, as written", PERSON, ANOTHER, PERSON)
    assert tuple(con.execute("SELECT * FROM page_reviews WHERE review_id = ?", (machine_row["review_id"],)).fetchone()) == tuple(machine_row)
    assert [p["step"] for p in intake.status(con, doc)["pages"]] == ["done"]
    _clean(con)


def test_a_contested_mark_with_two_readings_that_differ_is_resolved_by_a_third_source(tray):
    con, folder, waiting = tray
    _take_in_the_tray(con)
    doc = _doc_of(con, "scanned notice%")
    stamp = _stamp(con, doc)
    intake.look(con, stamp, who=PERSON, **{**LOOK, "marks": ["signature_ink"], "contested": True})
    intake.render(con, stamp, who=PERSON, box=[0.1, 0.8, 0.5, 0.9], why="mark close-up")
    intake.read_mark(con, stamp, who=PERSON, reading="one reading", load_bearing=True)
    got = intake.read_mark(con, stamp, who=ANOTHER, reading="a different reading", independent=True, ticked=True)
    assert got["mark_status"].startswith("UNRESOLVED")
    assert intake.checks(con, doc)["counts"]["marks_unresolved"] == 1
    intake.resolve_mark(con, stamp, who=PERSON, keep="primary", how="compared with another instance of the made-up mark", ticked=True)
    _clean(con)


# ------------------------------------------------------------------------------------------------- a document still part-way
def test_it_also_works_on_a_page_of_a_document_still_part_way_and_the_document_can_then_be_finished(tray, monkeypatch):
    con, folder, waiting = tray
    two_pages = _doc_of(con, "%inspection report%")
    real = intake.page_done
    seen = []

    def stop_after_two(*a, **k):
        out = real(*a, **k)
        seen.append(a[1])
        if len(seen) == 2:
            os.kill(os.getpid(), signal.SIGTERM)
        return out
    monkeypatch.setattr(intake, "page_done", stop_after_two)
    first = take_in(con)
    monkeypatch.setattr(intake, "page_done", real)
    assert first["stopped_early"] and intake._intake(con, two_pages)["status"] == "open"
    done_page, other_page = _stamp(con, two_pages, 1), _stamp(con, two_pages, 2)
    states = {p["stamp"]: p["step"] for p in intake.status(con, two_pages)["pages"]}
    assert states[done_page] == "done" and states[other_page] == "not rendered"
    before = _everything(con)

    out = intake.look(con, done_page, who=PERSON, **LOOK)               # a page of a document still part-way

    _only_added(before, _everything(con), {"page_reviews": 1, "audit": 1})
    assert intake._intake(con, two_pages)["status"] == "open"
    st = {p["stamp"]: p for p in intake.status(con, two_pages)["pages"]}
    assert (st[done_page]["step"], st[done_page]["look_by"], st[done_page]["machine_look_replaced"]) == ("done", PERSON, True)
    assert st[other_page]["step"] == "not rendered" and not st[other_page]["machine_look_replaced"]
    # the person (not the machine step's) finishes the rest: the page's own words and comparison stand through finish
    intake.render(con, other_page, who=PERSON)
    intake.look(con, other_page, who=PERSON, page_type="native_text", marks=["none"], contested=False, note="A made-up page of text.")
    intake.extract(con, other_page, who=PERSON)
    intake.page_done(con, other_page, who=PERSON, disagreement="none")
    fin = intake.finish(con, two_pages, who=PERSON)
    assert "INTAKE COMPLETE" in fin["lines"][-1] and "2 extracted" in fin["lines"][-1]
    assert intake._intake(con, two_pages)["status"] == "complete"
    _clean(con)
    the = intake._latest_look(con, con.execute("SELECT page_id FROM pages WHERE stamp = ?", (done_page,)).fetchone()[0])
    assert the["reviewer"] == PERSON and the["review_id"] == out["review_id"]


def test_the_machines_own_next_run_leaves_a_part_way_document_a_person_has_looked_at_alone(tray, monkeypatch):
    con, folder, waiting = tray
    two_pages = _doc_of(con, "%inspection report%")
    real = intake.page_done
    seen = []

    def stop_after_two(*a, **k):
        out = real(*a, **k)
        seen.append(a[1])
        if len(seen) == 2:
            os.kill(os.getpid(), signal.SIGTERM)
        return out
    monkeypatch.setattr(intake, "page_done", stop_after_two)
    take_in(con)
    monkeypatch.setattr(intake, "page_done", real)
    intake.look(con, _stamp(con, two_pages, 1), who=PERSON, **LOOK)
    res = take_in(con)
    assert res["counts"]["left_alone_started_by_someone_else"] == 1 and intake._intake(con, two_pages)["status"] == "open"


# --------------------------------------------------------------------------------------------- what the check still catches
def test_the_check_still_catches_text_with_no_look_and_a_look_the_log_never_saw(tray):
    con, folder, waiting = tray
    _take_in_the_tray(con)
    stamp = _stamp(con, _doc_of(con, "scanned notice%"))
    intake.look(con, stamp, who=PERSON, **LOOK)
    _clean(con)
    page_id, doc = con.execute("SELECT page_id, doc_id FROM pages WHERE stamp = ?", (stamp,)).fetchone()
    # text read with no look at all (an empty note on a row that holds text)
    force(con, "UPDATE page_reviews SET eyes_on_note = '' WHERE review_id = (SELECT max(review_id) FROM page_reviews WHERE page_id = ? AND extract_methods IS NOT NULL)", (page_id,))
    report, blocking, _ = run_check(con)
    assert blocking > 0 and ("ORDER CHECK" in report or "don't match the log" in report)
    force(con, "UPDATE page_reviews SET eyes_on_note = ? WHERE review_id = (SELECT max(review_id) FROM page_reviews WHERE page_id = ? AND extract_methods IS NOT NULL)",
          ("Taken in by machine with nobody looking at the picture, on Andy's rule of 18 November 2026 (text in the record, not images).", page_id))
    _clean(con)
    # a look put in behind Arepo's back, with no line in the log
    force(con, "INSERT INTO page_reviews(review_id, page_id, page_type_seen, eyes_on_note, marks_present, contested_flag, reviewer, intake_doc) "
               "VALUES ('R999999', ?, 'scan', 'A look nobody logged.', 'none', 'no', 'Somebody', ?)", (page_id, doc))
    report, blocking, _ = run_check(con)
    assert blocking > 0 and "R999999" in report


def test_a_look_cannot_be_put_on_a_page_that_is_out_of_view(tray):
    con, folder, waiting = tray
    _take_in_the_tray(con)
    doc = _doc_of(con, "scanned notice%")
    stamp = _stamp(con, doc)
    from arepo import hidden
    from test_machine_intake import _take_out
    _take_out(con, doc)
    with pytest.raises(ArepoError):
        intake.look(con, stamp, who=PERSON, **LOOK)


def test_the_plug_tool_record_look_reaches_it_and_the_rules_say_so(tray):
    import asyncio
    from arepo import plug
    con, folder, waiting = tray
    _take_in_the_tray(con)
    doc = _doc_of(con, "scanned notice%")
    stamp = _stamp(con, doc)
    db = con.execute("PRAGMA database_list").fetchone()[2]
    con.commit()
    assert "replaces the machine's" in plug.RULES
    srv = plug.build_server(db)

    def call(tool, **args):
        res = asyncio.run(srv.call_tool(tool, args))
        return json.loads(res.content[0].text)
    out = call("record_look", stamp=stamp, page_type="scan", marks=["stamp"], contested=False, note="A made-up page with one round stamp.", filed_by=AN_AI)
    assert out["result"]["replaces"] and "words stay as they were read" in out["result"]["next"]
    again = call("record_look", stamp=stamp, page_type="scan", marks=["stamp"], contested=False, note="Another made-up look.", filed_by=PERSON)
    assert "already taken in" in again["error"]
    st = call("intake_status", doc_id=doc)["result"]["pages"][0]
    assert (st["step"], st["look_by"], st["machine_look_replaced"]) == ("done", AN_AI, True)
