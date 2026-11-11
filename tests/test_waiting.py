"""What's waiting on Andy in one list, in plain words, written to a file he reads when he chooses and answers by number
(Andy, 11 November 2026: "if i can avoid doing the 65 eyes on things today"); and the batches that let a tidy-up be a few
calls, not hundreds. Made-up data only."""
import asyncio
import json
import os
import re

import pytest

from arepo import evidence as ev
from arepo import joins
from arepo import proposals as pr
from arepo import reports
from arepo.check import run_check
from arepo.cli import main
from arepo.db import ArepoError, connect
from arepo.movein import move_in
from arepo.waiting import waiting_on_you

CODE = re.compile(r"\b(PR-[0-9a-f]+|D\d+|K\d+|C\d+|RU\d+|Q\d+|L\d+|FR\d+|SMP\d+|F\d{4})\b")


def _call(server, tool, **args):
    res = asyncio.run(server.call_tool(tool, args))
    return json.loads(res.content[0].text)


def _stopped(capsys, argv) -> str:
    """Run a command that should stop, and return why it stopped."""
    capsys.readouterr()
    assert main(argv) == 2
    return capsys.readouterr().err


@pytest.fixture
def waiting(lanes_db, monkeypatch):
    """The made-up case with something of each kind waiting on Andy."""
    con = connect(lanes_db)
    move_in(con, who="Andy")
    monkeypatch.setenv("AREPO_DB", lanes_db)
    sides = pr.propose_changes(con, proposed_by="Hermes", changes=[
        {"row_id": "D1", "changes": {"side": "our record"}, "why": "Made up: both dates are in our own papers.", "sources": ["SMP000001"]},
        {"row_id": "D2", "changes": {"side": "their evidence"}, "why": "Made up: their two notices.", "sources": ["SMP000005"]}])
    owner = pr.propose_change(con, row_id="K1", changes={"owner": "the other side"}, why="Made up: theirs to serve.",
                              sources=["SMP000004"], proposed_by="Hermes")
    q = joins.add_decision(con, question="Made up: move the hearing?", who="Hermes", blocks="the mediation date")["decision_id"]
    ru = joins.add_ruling(con, title="No numbers first", words="Made up: never name a number first.", who="Hermes",
                          status="waiting on Andy")["ruling_id"]
    ev.update_evidence(con, "L2", who="Hermes", why="the lease came", settled_by="SMP000004")
    return {"con": con, "db": lanes_db, "sides": [p["proposal_id"] for p in sides["proposed"]], "owner": owner["proposal_id"],
            "q": q, "ru": ru}


def test_everything_waiting_is_one_list_in_plain_words(waiting):
    con = waiting["con"]
    w = waiting_on_you(con)
    groups = {g["group"]: g for g in w["groups"]}
    assert [g["group"] for g in w["groups"]] == ["sides", "changes", "questions", "rulings", "evidence settled", "evidence unsorted"]
    assert (groups["sides"]["first"], groups["sides"]["last"], groups["changes"]["first"]) == (1, 2, 3)
    assert [it["n"] for it in w["items"]] == list(range(1, w["count"] + 1))          # numbered once, across the list
    first = w["items"][0]
    assert first["id"] == waiting["sides"][0] and first["lines"][0] == (
        'Sort the contradiction "Two dates disagree" as a defect in our own record, to fix.')
    assert any(line.startswith("Rests on: page 1 of ") for line in first["lines"])
    change = w["items"][2]["lines"]
    assert change[0].startswith('Change the clock "Responses due"') and change[1] == 'whose move: (nothing) becomes "the other side"'
    unsorted = [it for it in w["items"] if it["group"] == "evidence unsorted"]
    assert {it["id"] for it in unsorted} == {"L1", "L3", "L4–L5", "L6"}
    assert any("The old record said: HELD" in line for it in unsorted for line in it["lines"])
    for it in w["items"]:            # no record numbers in what Arepo says (an item's own old words are his, as written)
        if not it["group"].startswith("evidence"):
            assert not CODE.search(" ".join(it["lines"])), it["lines"]
    settled = next(it for it in w["items"] if it["group"] == "evidence settled")
    assert settled["lines"][0] == '"The plumber\'s invoice"' and settled["lines"][-1] == "Settled by: page 1 of photo.jpg"
    assert w["facts_not_reticked"] == con.execute("SELECT count(*) FROM facts WHERE status = 'imported'").fetchone()[0]


def test_the_list_goes_to_a_new_file_he_answers_by_number(waiting, capsys):
    con, db = waiting["con"], waiting["db"]
    res = reports.write_report(con, "waiting on you", who="Hermes")
    path = os.path.join(os.path.dirname(db), res["file"])
    assert res["file"].startswith("Outputs/Waiting on you ") and res["file"].endswith(".md") and res["count"] == 10
    text = open(path, encoding="utf-8").read()
    assert text.startswith("# Waiting on you\n") and "\n1. Sort the contradiction" in text
    assert not CODE.search(text.split("## Evidence")[0])                    # Arepo's own words carry no record numbers
    assert '6. "The plumber\'s invoice" (Hermes, ' in text and "\n    Item: The plumber's invoice\n" in text
    again = reports.write_report(con, "waiting on you", who="Hermes")["file"]
    assert again != res["file"] and open(path, encoding="utf-8").read() == text      # a second list never goes over the first

    with pytest.raises(ArepoError, match="nothing is recorded as his without his yes"):
        reports.answer(con, res["file"], yes="1,3,5-6", no="2", who="Andy")          # only the command line records his answers
    assert "Number 4: a yes or no doesn't settle it: it needs your words" in _stopped(capsys, ["answer", "--list", res["file"], "--yes", "1,4", "--who", "Andy"])
    assert con.execute("SELECT count(*) FROM proposals WHERE status = 'pending'").fetchone()[0] == 3    # nothing was answered
    assert "has no 11" in _stopped(capsys, ["answer", "--list", res["file"], "--yes", "11", "--who", "Andy"])
    main(["answer", "--list", os.path.basename(path), "--yes", "1, 3 and 5 to 6", "--no", "2", "--who", "Andy"])
    out = capsys.readouterr().out
    assert "Answered 5 on " in out and "4 yes, 1 no, signed by Andy" in out
    status = dict(con.execute("SELECT proposal_id, status FROM proposals").fetchall())
    assert [status[p] for p in waiting["sides"]] == ["accepted", "rejected"] and status[waiting["owner"]] == "accepted"
    assert con.execute("SELECT side FROM contradictions WHERE d_id = 'D1'").fetchone()[0] == "our record"
    assert joins.open_ruling(con, waiting["ru"])["status"] == "in force" and ev.open_evidence(con, "L2")["state"] == "held"
    assert "number 6 on Outputs/Waiting on you" in ev.open_evidence(con, "L2")["why"]
    assert "Number 1: it was already accepted" in _stopped(capsys, ["answer", "--list", res["file"], "--yes", "1", "--who", "Andy"])
    open(path, "a", encoding="utf-8").write("\nan edit\n")
    assert "has changed since Arepo wrote it" in _stopped(capsys, ["answer", "--list", res["file"], "--no", "2", "--who", "Andy"])
    other = os.path.join(os.path.dirname(path), "my own list.md")
    open(other, "w").write(text)
    assert "isn't a list of what's waiting that Arepo wrote" in _stopped(capsys, ["answer", "--list", other, "--yes", "1", "--who", "Andy"])
    assert run_check(con)[1] == 0


def test_numbers_and_ranges():
    assert reports.numbers("1 to 3, 7 and 9-10") == {1, 2, 3, 7, 9, 10} and reports.numbers("4–6") == {4, 5, 6}
    assert reports._ranges({1, 2, 3, 7, 9, 10}) == "1-3,7,9-10"
    with pytest.raises(ArepoError, match="isn't a number"):
        reports.numbers("1, two")


# ------------------------------------------------------------------------------------------------------------- batches
def test_batches_do_all_or_nothing(waiting):
    con = waiting["con"]
    before = con.execute("SELECT count(*) FROM proposals").fetchone()[0]
    with pytest.raises(ArepoError, match="Changes 1 and 2 both change D1"):
        pr.propose_changes(con, proposed_by="Hermes", changes=[
            {"row_id": "D1", "changes": {"status": "closed"}, "why": "x", "sources": ["SMP000001"]},
            {"row_id": "d1", "changes": {"title": "y"}, "why": "x", "sources": ["SMP000001"]}])
    with pytest.raises(ArepoError, match=r"Change 2 \(K1\): .*None of the 2 was proposed"):
        pr.propose_changes(con, proposed_by="Hermes", changes=[
            {"row_id": "D1", "changes": {"status": "closed"}, "why": "Made up.", "sources": ["SMP000001"]},
            {"row_id": "K1", "changes": {"colour": "red"}, "why": "x", "sources": ["SMP000001"]}])
    assert con.execute("SELECT count(*) FROM proposals").fetchone()[0] == before

    with pytest.raises(ArepoError, match=r"Ruling 2 \(no title\).*None of the 2 was filed"):
        joins.add_rulings(con, who="Hermes", rulings=[{"title": "A", "words": "Made up: a."}, {"words": "Made up: b."}])
    made = joins.add_rulings(con, who="Hermes", rulings=[{"title": "A", "words": "Made up: a.", "fronts": ["FR1"]},
                                                        {"title": "B", "words": "Made up: b."}])
    assert made["count"] == 2 and {joins.open_ruling(con, r)["status"] for r in made["rulings"]} == {"waiting on Andy"}
    assert "FR1" in joins.open_ruling(con, made["rulings"][0])["fronts"]

    a, b = made["rulings"]
    with pytest.raises(ArepoError, match=r"Dependency 2 .*None of the 2 was recorded"):
        joins.add_dependencies(con, who="Hermes", links=[{"from_id": a, "kind": "follows", "on_id": b, "why": "Made up."},
                                                         {"from_id": a, "kind": "follows", "on_id": "NOPE", "why": "x"}])
    assert con.execute("SELECT count(*) FROM depends").fetchone()[0] == 0
    joins.add_dependency(con, from_id=a, kind="follows", on_id=b, who="Hermes", why="Made up.")
    res = joins.add_dependencies(con, who="Hermes", links=[{"from_id": a, "kind": "follows", "on_id": b, "why": "Made up."},
                                                          {"from_id": "K1", "kind": "waits on", "on_id": waiting["q"], "why": "Made up."}])
    assert res["count"] == 1 and res["already"] == [f"{a} follows {b}"] and run_check(con)[1] == 0


def test_the_plug_lists_writes_and_batches(waiting):
    from arepo.plug import INSTRUCTIONS, build_server
    db = waiting["db"]
    waiting["con"].close()
    srv = build_server(db)
    w = _call(srv, "waiting_on_you", limit=2)["result"]
    assert w["count"] == 10 and w["shown"] == 2 and w["items"][0]["id"] == waiting["sides"][0]
    out = _call(srv, "report_to_file", what="waiting on you", filed_by="Hermes")["result"]
    assert out["file"].startswith("Outputs/") and "arepo answer --list" in out["message"] and "lines" not in json.dumps(out)
    refused = _call(srv, "propose_changes", proposed_by="Hermes", changes=[
        {"row_id": "K1", "changes": {"owner": "Andy"}, "why": "Made up.", "sources": ["SMP000004"]}])
    assert "Read these in full before proposing" in refused["error"]           # read first, as for one change
    _call(srv, "open_page", page="SMP000004")
    _call(srv, "clocks")
    done = _call(srv, "propose_changes", proposed_by="Hermes", changes=[
        {"row_id": "K1", "changes": {"owner": "Andy"}, "why": "Made up.", "sources": ["SMP000004"]}])["result"]
    assert done["count"] == 1 and done["proposed"][0]["row_id"] == "K1"
    assert _call(srv, "add_rulings", filed_by="Hermes", rulings=[{"title": "C", "words": "Made up: c."}])["result"]["count"] == 1
    assert "33. What's waiting on the person is one list" in INSTRUCTIONS and "34. Many of one thing at once" in INSTRUCTIONS
