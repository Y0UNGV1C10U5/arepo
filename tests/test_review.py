"""The workbench review: the code finds things, the AI judges them, the person decides. On a small made-up case."""
import pytest

from arepo import drafts as dr
from arepo import evidence as ev
from arepo import fronts as fr
from arepo import notes as wb
from arepo import record
from arepo.db import connect
from arepo.movein import move_in
from arepo.review import render, review

EARLY = "2026-01-01T00:00:00+00:00"


@pytest.fixture
def moved(lanes_db):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    return con


def test_the_review_goes_front_by_front(moved):
    con = moved
    r = review(con)
    f = {x["front_id"]: x for x in r["fronts"]}
    assert set(f) == {"FR1", "FR2"} and r["top_of_lane"] == 3
    assert "no live next step" in f["FR1"]["flags"] and any(x.startswith("not written yet") for x in f["FR1"]["flags"])
    step = wb.add_note(con, kind="next step", title="Ask the plumber", body="By email.", who="Andy", links=["FR1"])
    fr.update_front(con, "FR1", who="Andy", why="written up", aim="Fix the water", win_if="A repair order", lose_if="No notice proof", ticked=True)
    f = {x["front_id"]: x for x in review(con)["fronts"]}
    assert f["FR1"]["flags"] == [] and f["FR1"]["live_next_steps"] == 1 and step in f["FR1"]["moved_recently"]
    later = review(con, as_of="2027-06-01T00:00:00+00:00")
    assert any("nothing on it has moved" in x for x in {x["front_id"]: x for x in later["fronts"]}["FR1"]["flags"])


def test_stalled_notes_come_as_a_one_line_call_and_memories_stay_off_the_list(moved, monkeypatch):
    con = moved
    monkeypatch.setattr(wb, "now", lambda: EARLY)
    old = wb.add_note(con, kind="lead", title="An old lead", body="Something to chase.", who="Andy", next_move="Ask")
    mem = wb.add_note(con, kind="memory", title="I remember the van", body="A white van.", who="Andy")
    monkeypatch.undo()
    r = review(con, as_of="2026-03-01T00:00:00+00:00")
    stalled = {x["note_id"] for x in r["stalled"]["items"]}
    assert old in stalled and mem not in stalled and "push it forward, park it, or call it a dead end" in r["stalled"]["call"]
    assert isinstance(r["memories"], str) and mem not in str(r)
    assert mem in {x["note_id"] for x in review(con, include_memories=True)["memories"]["items"]}
    wb.update_note(con, old, who="Andy", why="parked until the summer", status="parked", ticked=True)
    assert old not in {x["note_id"] for x in review(con, as_of="2026-03-01T00:00:00+00:00")["stalled"]["items"]}


def test_notes_without_a_next_move_and_things_not_on_a_front_are_listed(moved):
    con = moved
    bare = wb.add_note(con, kind="theory", title="A bare theory", body="No next move yet.", who="Andy")
    obs = wb.add_note(con, kind="observation", title="Seen in the lease", body="Odd clause.", who="Andy")
    d = dr.add_draft(con, title="A letter", kind="letter", who="Andy")["draft_id"]
    r = review(con, limit=50)
    assert bare in {x["note_id"] for x in r["no_next_move"]["items"]} and obs not in {x["note_id"] for x in r["no_next_move"]["items"]}
    nf = r["not_on_a_front"]
    assert bare in {x["note_id"] for x in nf["notes"]["items"]} and obs not in {x["note_id"] for x in nf["notes"]["items"]}
    # L1's row says HELD, but the ledger has no status column, so it stays in play and shows here too (Andy, 11 November 2026).
    assert {"L1", "L2", "L3", "L4–L5", "L6"} <= {x["item_id"] for x in nf["evidence_wanted"]["items"]}
    assert [x["draft_id"] for x in nf["drafts"]["items"]] == [d]
    fr.hang_on_front(con, "FR1", [bare, "L2", d], who="Andy")
    nf = review(con, limit=50)["not_on_a_front"]
    assert bare not in {x["note_id"] for x in nf["notes"]["items"]} and "L2" not in {x["item_id"] for x in nf["evidence_wanted"]["items"]}
    assert nf["drafts"]["count"] == 0
    r = review(con, limit=1)
    assert len(r["no_next_move"]["items"]) <= 1 and r["no_next_move"]["count"] >= 1      # lists are short; counts are whole


def test_something_new_in_the_record_is_matched_to_the_open_work_it_bears_on(moved, monkeypatch):
    con = moved
    words = wb.add_note(con, kind="lead", title="The quartermaster's marmalade ledger",
                        body="The zebrafish invoices and the quartermaster's marmalade ledger should show the backdating.", who="Andy",
                        next_move="Find the marmalade ledger")
    linked = wb.add_note(con, kind="lead", title="Something on the lease page", body="Look again at page one.", who="Andy",
                         next_move="Re-read it", links=["SMP000004"])
    assert review(con)["new_in_the_record"]["count"] == 0          # everything in the record came before these notes
    monkeypatch.setattr(record, "now", lambda: "2099-01-01T00:00:00+00:00")   # the facts below are ticked later
    p = record.propose_fact(con, date_text="2024-05-01", title="The quartermaster produced the marmalade ledger",
                            body="The zebrafish invoices sit inside the marmalade ledger.", sources=["SMP000001"], proposed_by="a model")
    record.decide_proposal(con, p["proposal_id"], accept=True, who="Andy")
    p2 = record.propose_fact(con, date_text="2024-05-02", title="A page fact", body="Something on the page.", sources=["SMP000004"], proposed_by="a model")
    record.decide_proposal(con, p2["proposal_id"], accept=True, who="Andy")
    con.commit()
    got = {(m["watcher"], m["new"]): m for m in review(con, limit=50)["new_in_the_record"]["matches"]}
    assert (words, "F0005") in got and "marmalade" in got[(words, "F0005")]["why"]
    assert (linked, "F0006") in got and "SMP000004" in got[(linked, "F0006")]["why"]
    assert (linked, "F0005") not in got


def test_likely_duplicates_and_the_theories_to_work(moved):
    con = moved
    a = wb.add_note(con, kind="lead", title="The boiler service log", body="The boiler service log shows the engineer skipped the annual check.", who="Andy")
    b = wb.add_note(con, kind="idea", title="Boiler service log", body="Check whether the boiler service log shows a skipped annual engineer check.", who="Hermes")
    wb.add_note(con, kind="memory", title="The boiler", body="The boiler service log shows the engineer skipped the annual check.", who="Andy")
    pairs = [set(p["notes"]) for p in review(con)["likely_duplicates"]["pairs"]]
    assert {a, b} in pairs and not any(len(p - {a, b}) for p in pairs if a in p or b in p)   # the memory is never offered for merging
    top = review(con)["theories_to_work"]["items"]
    assert top[0]["title"].startswith("T1") and top[0]["rating"] == 72       # rated 8·9; the rejected and parked theories aren't live


def test_the_review_reads_in_plain_english(moved):
    con = moved
    ev.add_evidence(con, title="The phone records", who="Andy", state="asked for")
    text = render(review(con))
    for words in ("Workbench review", "Fronts (2; plus 3 entries at the top of the lane", "FR1 REPAIRS [active]", "no live next step",
                  "Stalled: 0", "Evidence wanted:", "1 asked for", "not sorted yet", "Not listed: memories"):
        assert words in text, words
