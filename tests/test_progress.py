"""Stage D: record behind, the open register and its footer, and the progress update with its bookmark. Made-up data only."""
import asyncio
import json
import os

import pytest

from arepo import progress as pg
from arepo import proposals, record
from arepo.db import ArepoError, connect, get_meta


def _call(server, tool, **args):
    res = asyncio.run(server.call_tool(tool, args))
    return json.loads(res.content[0].text)


def _arrive(db, name="new letter.pdf", data=b"%PDF-1.4 made-up"):
    from arepo.intake import add_document
    path = os.path.join(os.path.dirname(db), name)
    with open(path, "wb") as f:
        f.write(data)
    return add_document(connect(db), path, who="Hermes", source="emailed, made up")["doc_id"]


def test_record_behind_counts_the_tray_and_the_ticks_waiting(sample_db):
    db, _ = sample_db
    con = connect(db)
    assert pg.behind(con)["line"] is None
    _arrive(db)
    proposals.propose_clock(con, label="Hearing", due_date="2026-12-03", sources=["K1"], proposed_by="Hermes")
    record.propose_fact(con, date_text="2026-11-10", title="t", body="b", sources=["SMP000004"], proposed_by="Hermes")
    record.propose_fact(con, date_text="2026-11-10", title="t2", body="b2", sources=["SMP000004"], proposed_by="Hermes")
    b = pg.behind(connect(db))
    assert b["line"] == "record behind: 1 in the tray · 3 waiting for your tick (1 clock, 2 facts)"


def test_the_open_register_states_the_state_and_its_footer_drops_empty_fields(sample_db):
    db, _ = sample_db
    con = connect(db)
    r = pg.open_register(con, as_of="2025-01-05T12:00:00+00:00")
    assert r["footer"].startswith("open: 1 contradiction to sort · next clock K1 Responses due: Friday 10 January 2025")
    assert r["footer"].endswith("(5 days)")
    assert r["contradictions_to_sort"]["items"][0]["d_id"] == "D1"   # D2 is closed; D1 isn't sorted, so it's no defect yet
    assert r["live_defects"]["count"] == 0
    assert r["clocks_inside_14_days"]["count"] == 1
    from arepo.proposals import propose_change
    pid = propose_change(con, row_id="D1", changes={"status": "resolved"}, why="Made up: the two sides now agree.",
                         sources=["SMP000004"], proposed_by="Hermes")["proposal_id"]
    record.decide_proposal(con, pid, accept=True, who="Andy")       # a contradiction is resolved by a ticked change
    con.commit()
    assert pg.open_register(con, as_of="2026-11-10T00:00:00+00:00")["footer"] == "open: none"   # every clock has passed
    _arrive(db)
    from arepo.record import raise_item
    raise_item(con, "Check the made-up thing", who="Andy")
    con.commit()
    assert pg.open_register(con, as_of="2026-11-10T00:00:00+00:00")["footer"] == "open: 1 arrival · 1 with you"


def test_a_contradiction_counts_as_a_defect_only_once_sorted_as_ours(sample_db, capsys):
    """Fable, 11 November 2026: the footer called every contradiction nobody had sorted a defect, and the court's own papers
    disagreeing had no side of their own. Now: ours is a defect; not sorted is counted apart; theirs and the court's are
    listed apart and kept out of the footer's defects."""
    from arepo.cli import main
    from arepo.proposals import propose_change
    db, _ = sample_db
    con = connect(db)
    def sort(side):
        pid = propose_change(con, row_id="D1", changes={"side": side}, why="Made up.", sources=["SMP000004"], proposed_by="Hermes")
        record.decide_proposal(con, pid["proposal_id"], accept=True, who="Andy")
        con.commit()
        return pg.open_register(con, as_of="2025-01-05T12:00:00+00:00")
    r = sort("The court’s papers")                                  # a curly apostrophe is read as the plain one
    assert "contradiction" not in r["footer"] and "defect" not in r["footer"]
    assert r["contradictions_in_the_courts_papers"]["items"][0]["d_id"] == "D1" and r["contradictions_to_sort"]["count"] == 0
    main(["register", "--db", db])
    assert "Contradictions in the court's papers (open contradictions inside the court's own papers" in capsys.readouterr().out
    r = sort("our record")
    assert r["footer"].startswith("open: 1 defect · ") and r["live_defects"]["items"][0]["d_id"] == "D1"
    with pytest.raises(ArepoError, match="'the court's papers' \\(the court's own papers disagreeing"):
        propose_change(con, row_id="D1", changes={"side": "the judge"}, why="x", sources=["SMP000004"], proposed_by="Hermes")


def test_progress_reports_what_moved_since_last_time_and_moves_the_bookmark(lanes_db):
    from arepo.movein import move_in
    from arepo.notes import add_note
    db = lanes_db
    con = connect(db)
    move_in(con, who="Andy")
    first = pg.progress(con, who="Andy")
    # Before the first update it starts at the import's log entry (written as the import ends, so it can be a second or
    # more after imported_at, which is when the import began).
    assert first["since"] == con.execute("SELECT at FROM audit WHERE action = 'import' ORDER BY seq LIMIT 1").fetchone()[0]
    assert first["since"] >= get_meta(con, "imported_at")
    assert first["workbench"]["new_notes"]["count"] > 0          # everything the move-in filed
    assert json.loads(get_meta(con, pg.BOOKMARK))["by"] == "Andy"
    again = pg.progress(con, who="Andy")
    assert again["entered_the_record"]["total"] == 0 and again["workbench"]["new_notes"]["count"] == 0 and not again["fronts_moved"]
    # Things move: a fact ticked, a note filed on a front, a memory (counted, not listed), a contradiction ticked in.
    pid = record.propose_fact(con, date_text="2026-11-10", title="A thing happened", body="b", sources=["SMP000004"], proposed_by="Hermes")["proposal_id"]
    record.decide_proposal(con, pid, accept=True, who="Andy")
    con.commit()
    add_note(con, kind="lead", title="Ask the plumber", body="b", who="Hermes", links=["FR1"], next_move="call him")
    add_note(con, kind="memory", title="I recall the van", body="b", who="Andy")
    d = proposals.propose_contradiction(con, title="Two dates", evidence="a and b", why="w", sources=["SMP000001", "F0001"], proposed_by="Hermes")
    record.decide_proposal(con, d["proposal_id"], accept=True, who="Andy")
    con.commit()
    look = pg.progress(con, who="Andy", mark=False)
    assert look["entered_the_record"]["facts_ticked"]["items"][0]["title"] == "A thing happened"
    assert look["entered_the_record"]["contradictions_ticked_in"]["count"] == 1 and look["entered_the_record"]["total"] == 2
    assert [n["title"] for n in look["workbench"]["new_notes"]["items"]] == ["Ask the plumber"]
    assert "1 new memory" in look["workbench"]["memories"]
    assert [f["front_id"] for f in look["fronts_moved"]] == ["FR1"]
    assert look["bookmark"].startswith("Not moved")
    assert pg.progress(con, who="Andy", mark=False)["workbench"]["new_notes"]["count"] == 1   # a look doesn't move it
    pg.progress(con, who="Andy")
    assert pg.progress(con, who="Andy")["entered_the_record"]["total"] == 0
    assert con.execute("SELECT count(*) FROM audit WHERE action = 'progress'").fetchone()[0] == 4
    assert "Progress since" in pg.render_progress(look)


def test_every_plug_result_says_what_s_waiting_when_something_is(sample_db):
    from arepo.plug import build_server
    db, _ = sample_db
    srv = build_server(db)
    assert "record_behind" not in _call(srv, "case_info")
    _arrive(db)
    out = _call(srv, "case_info")
    assert out["record_behind"] == "record behind: 1 in the tray"
    err = _call(srv, "open_fact", fact_id="F9999")
    assert "error" in err and err["record_behind"] == "record behind: 1 in the tray"
    p = _call(srv, "progress", given_to="Andy")["result"]
    assert p["pending"]["in_tray"] == 1 and p["pending"]["arrived_since"]["count"] == 1
    assert _call(srv, "open_register")["result"]["footer"].startswith("open: 1 arrival")


def test_the_register_prints_as_plain_lines_and_says_when_a_list_is_cut_short(sample_db, capsys):
    """The outside review's C27: 'arepo register' crashed once the register's lists said how much of them was shown."""
    from arepo.cli import main
    from arepo.progress import open_register, render_register
    from arepo.record import raise_item
    con = connect(sample_db[0])
    for i in range(3):
        raise_item(con, f"Made-up open item {i}", who="Owner", area="files")
    con.commit()
    text = render_register(open_register(con, limit=2))
    assert "With you" in text and "1 more not shown" in text
    assert main(["register", "--db", sample_db[0]]) == 0 and "Made-up open item" in capsys.readouterr().out
