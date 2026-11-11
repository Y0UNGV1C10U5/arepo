"""Andy, 11 November 2026, asked "Should things Hermes records in your name need your Allow?": yes.

Nothing is recorded as his without his yes: his reading of a contested mark, his decision on which of two readings stands, a
ruling in force (its words, and when and where it was made), his answer to a decision owed, and a paper marked sent, served or
filed. The plug refuses each with the exact command that does it; that command runs as given, and the record guard puts it to
him first. Everything else about these stays free. Made-up data only."""
import asyncio
import json
import shlex

import pytest

from arepo import drafts as dr
from arepo import joins
from arepo.check import run_check
from arepo.cli import main
from arepo.db import ArepoError, connect
from arepo.movein import move_in

YOURS = "nothing is recorded as his without his yes"


def _call(server, tool, **args):
    res = asyncio.run(server.call_tool(tool, args))
    return json.loads(res.content[0].text)


def _command(err) -> list:
    """The command a refusal gives, as words for main()."""
    text = str(err.value) if hasattr(err, "value") else str(err)
    words = shlex.split(text.split("run `", 1)[1].split("`", 1)[0])
    assert words[0] == "arepo"
    return words[1:]


@pytest.fixture
def moved(lanes_db, monkeypatch):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    monkeypatch.setenv("AREPO_DB", lanes_db)        # as in Hermes's box: the command line finds the record the plug reads
    return con, lanes_db


# ------------------------------------------------------------------------------------------------------------- rulings
def test_a_ruling_is_his_only_on_his_yes(moved):
    con, db = moved
    words = 'Made up: never name a number first, "even in a draft".'
    with pytest.raises(ArepoError, match=YOURS) as e:
        joins.add_ruling(con, title="No numbers first", words=words, who="Hermes", fronts=["FR1"], ruled_on="10 Nov 2026")
    assert con.execute("SELECT count(*) FROM rulings").fetchone()[0] == 0
    main(_command(e))                                                         # the command it gives runs as given
    r = joins.open_ruling(con, "RU1")
    assert (r["status"], r["words"], r["ruled_on"], r["fronts"]) == ("in force", words, "10 Nov 2026", ["FR1"])

    proposed = joins.add_ruling(con, title="Mediation first", words="Made up: mediate before any motion.", who="Hermes",
                                status="waiting on Andy")
    assert "ruling-edit RU2 --status \"in force\"" in proposed["message"]     # how it becomes his
    joins.update_ruling(con, "RU2", who="Hermes", why="tighter", words="Made up: mediate before any new motion.")   # a proposal: free
    with pytest.raises(ArepoError, match=YOURS) as e:
        joins.update_ruling(con, "RU2", who="Hermes", why="his word in chat", status="in force")
    assert joins.open_ruling(con, "RU2")["status"] == "waiting on Andy"
    main(_command(e))
    assert joins.open_ruling(con, "RU2")["status"] == "in force"

    for change in ({"words": "Made up: name a number only after the hearing."}, {"ruled_on": "9 Nov 2026"}, {"source": "a note"}):
        with pytest.raises(ArepoError, match=YOURS):                          # what it says, when, where: his
            joins.update_ruling(con, "RU1", who="Hermes", why="reworded", **change)
    assert joins.open_ruling(con, "RU1")["version"] == 1
    joins.update_ruling(con, "RU1", who="Hermes", why="shorter title", title="Numbers last", add_fronts=["FR2"])   # free
    with pytest.raises(ArepoError, match="nothing leaves his sight") as e:     # out of force: out of play
        joins.update_ruling(con, "RU1", who="Hermes", why="unsure", status="waiting on Andy")
    assert 'arepo ruling-edit RU1 --status "waiting on Andy"' in str(e.value)
    assert joins.open_ruling(con, "RU1")["status"] == "in force"
    assert run_check(con)[1] == 0


# ---------------------------------------------------------------------------------------------------- decisions owed
def test_an_answer_is_his_only_on_his_yes(moved):
    con, db = moved
    q = joins.add_decision(con, question="Made up: move the hearing?", who="Hermes")["decision_id"]
    for change in ({"answer": "Made up: yes, ask to move it."}, {"status": "answered", "answer": "Made up: yes."}):
        with pytest.raises(ArepoError, match=YOURS) as e:
            joins.update_decision(con, q, who="Hermes", why="he said so in chat", **change)
        assert joins.open_decision(con, q)["status"] == "open"
    main(_command(e))
    d = joins.open_decision(con, q)
    assert (d["status"], d["answer"]) == ("answered", "Made up: yes.")
    with pytest.raises(ArepoError, match=YOURS):                              # a new answer is his too
        joins.update_decision(con, q, who="Hermes", why="changed his mind", answer="Made up: no.")
    joins.update_decision(con, q, who="Hermes", why="the date moved", status="open")          # back into play: free
    joins.update_decision(con, q, who="Hermes", why="sharper", question="Made up: move the hearing to May?")   # rewording: free
    assert joins.open_decision(con, q)["answer"] == "Made up: yes." and run_check(con)[1] == 0


# ---------------------------------------------------------------------------------------------------------------- papers
def test_what_he_did_with_a_paper_is_his_to_say(moved, tmp_path):
    con, db = moved
    folder = dr.case_folder(con)
    v1, v2, v3 = (f"{folder}/letter v{i}.txt" for i in (1, 2, 3))
    for i, path in enumerate((v1, v2, v3), start=1):
        open(path, "w").write(f"Made up: letter, version {i}.")
    with pytest.raises(ArepoError, match=YOURS) as e:
        dr.add_draft(con, title="Letter to the manager", kind="letter", who="Hermes", status="filed", file_path="letter v1.txt",
                     why="filed 10 Nov 2026")
    assert con.execute("SELECT count(*) FROM drafts").fetchone()[0] == 0
    assert '--file "' + v1 + '"' in str(e.value)                              # a whole path: the command runs from anywhere
    main(_command(e))
    d = dr.open_draft(con, "DR1")
    assert (d["status"], d["current_file"], d["versions"][-1]["why"]) == ("filed", 1, "filed 10 Nov 2026")

    dr.update_draft(con, "DR1", who="Hermes", why="sorted", kind="motion", front_id="FR1")    # free on a filed paper
    with pytest.raises(ArepoError, match="usually a new paper"):              # which paper he filed: his
        dr.add_draft_file(con, "DR1", file_path=v2, who="Hermes", why="v2")
    with pytest.raises(ArepoError, match=YOURS) as e:                         # taking 'filed' off: his
        dr.update_draft(con, "DR1", who="Hermes", why="not filed after all", status="draft")
    assert "Taking 'filed' off DR1" in str(e.value)
    d = dr.open_draft(con, "DR1")
    assert (d["status"], len(d["files"])) == ("filed", 1)

    late = dr.add_draft(con, title="Letter to the owner", kind="letter", who="Hermes", file_path=v2)["draft_id"]
    dr.add_draft_file(con, late, file_path=v3, who="Hermes", why="v3")         # a draft's versions: free
    dr.update_draft(con, late, who="Hermes", why="back to v2", current_file=1)
    with pytest.raises(ArepoError, match=YOURS) as e:
        dr.update_draft(con, late, who="Hermes", why="served by hand 11 Nov 2026", status="served")
    main(_command(e))
    with pytest.raises(ArepoError, match=YOURS) as e:                         # which file was served: his
        dr.update_draft(con, late, who="Hermes", why="it was v3", current_file=2)
    assert f"arepo draft-edit {late} --file-no 2" in str(e.value)
    assert dr.open_draft(con, late)["current_file"] == 1 and run_check(con)[1] == 0


# ------------------------------------------------------------------------------------------------------------- the plug
def test_the_plug_refuses_each_and_files_a_ruling_as_proposed(moved):
    from arepo.plug import INSTRUCTIONS, build_server
    con, db = moved
    q = joins.add_decision(con, question="Made up: move the hearing?", who="Hermes")["decision_id"]
    con.close()
    srv = build_server(db)
    out = _call(srv, "add_ruling", title="No numbers first", words="Made up: never name a number first.", filed_by="Hermes")
    assert out["result"]["status"] == "waiting on Andy"                       # the plug files a ruling as proposed
    for tool, args in (("add_ruling", {"title": "T", "words": "W", "status": "in force"}),
                       ("update_ruling", {"ruling_id": "RU1", "why": "x", "status": "in force"}),
                       ("update_decision", {"decision_id": q, "why": "x", "answer": "Made up: yes."}),
                       ("add_draft", {"title": "Letter", "kind": "letter", "status": "sent"})):
        out = _call(srv, tool, filed_by="Hermes", **args)
        assert "result" not in out and YOURS in out["error"] and "run `arepo " in out["error"], tool
    assert "32. Nothing is recorded as the person's without their yes." in INSTRUCTIONS
    assert "update its status and put the date" not in INSTRUCTIONS and "Mark any evidence-wanted item it settles as held" not in INSTRUCTIONS
