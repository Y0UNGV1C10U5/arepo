"""What the plug sends back, and how much of it arrives. Hermes shows an MCP answer whole only up to a set size and files
anything longer away behind a short preview. The plug's library sent every answer indented, which made the session start
a third bigger than its words and past that size on the live record (Fable's report, 10 November 2026), so every chat
fell back to seven reads; and things could only be opened one per call, which filled a long chat. Made-up data only."""
import asyncio
import json

import pydantic_core


def _raw(server, tool, **args):
    return asyncio.run(server.call_tool(tool, args)).content[0].text


def _call(server, tool, **args):
    return json.loads(_raw(server, tool, **args))


def test_every_answer_goes_out_compact(sample_db):
    from arepo import plug
    db, _ = sample_db
    srv = plug.build_server(db)
    for tool, args in (("session_start", {"given_to": "Andy", "mark": False}), ("fronts_now", {}),
                       ("open_by_number", {"item_id": "C1"}), ("clocks", {}), ("open_register", {})):
        text = _raw(srv, tool, **args)
        answer = json.loads(text)
        assert "result" in answer, (tool, answer)
        assert "\n" not in text, tool                                         # one line of JSON, no indenting
        assert len(text) < len(pydantic_core.to_json(answer, indent=2).decode()), tool   # what the library would have sent


def test_session_start_leaves_out_whole_parts_to_arrive_whole_and_says_which(sample_db, monkeypatch):
    from arepo import plug
    db, _ = sample_db
    full = _call(plug.build_server(db), "session_start", given_to="Andy", mark=False)["result"]
    assert "left_out" not in full                                             # a small record comes whole
    # Against a window a little too small for all of it, the first spare goes, whole, and only that.
    budget = len(plug._text(full)) - 1
    fitted = plug._within(full, budget=budget)
    assert fitted["left_out"] == ["brief"] and len(plug._text(fitted)) <= budget
    assert "Read it with brief" in fitted["brief"]["left_out"]
    assert all(fitted[k] == full[k] for k in full if k != "brief")
    two = plug._within(full, budget=len(plug._text(full)) - len(plug._text(full["brief"])))
    assert two["left_out"] == ["brief", "open_register"]
    assert two["open_register"]["footer"] == full["open_register"]["footer"]          # the footer line still comes
    # Against a tiny window every spare goes, in order, each saying how to read it; what's left out isn't read.
    monkeypatch.setattr(plug, "ANSWER_CHARS", 1_000)
    srv = plug.build_server(db)
    small = _call(srv, "session_start", given_to="Andy", mark=False)["result"]
    assert small["left_out"] == ["brief", "open_register", "review", "progress", "clocks", "handovers"]
    assert "Read it with clocks" in small["clocks"]["left_out"] and small["case_info"] == full["case_info"]
    _call(srv, "open_fact", fact_id="F0001")
    refused = _call(srv, "propose_clock", label="Hearing", due_date="2026-12-03", sources=["K1", "F0001"], proposed_by="Hermes")
    assert "K1 (see it with clocks)" in refused["error"]
    _call(srv, "clocks")
    ok = _call(srv, "propose_clock", label="Hearing", due_date="2026-12-03", sources=["K1", "F0001"], proposed_by="Hermes")
    assert ok["result"]["status"] == "pending"


def test_fronts_now_keeps_whole_fronts_and_names_the_rest():
    from arepo import plug
    out = {"top_of_lane": [{"front_id": "FR0", "position": "ground rules"}],
           "fronts": [{"front_id": f"FR{i}", "position": "made up " * 60} for i in range(1, 6)], "what_this_is": "x"}
    assert plug._fronts_within(out, budget=100_000) == out
    budget = len(plug._text({**out, "fronts": out["fronts"][:2]})) + 500
    cut = plug._fronts_within(out, budget=budget)
    assert cut["fronts"] == out["fronts"][:2] and len(plug._text(cut)) <= budget      # whole fronts, in order
    assert "FR3, FR4, FR5" in cut["not_shown_here"] and "open_front" in cut["not_shown_here"]


def test_open_many_opens_each_in_full_and_marks_each_read(sample_db, monkeypatch):
    from arepo import plug
    db, _ = sample_db
    one = _call(plug.build_server(db), "open_by_number", item_id="C1")["result"]
    srv = plug.build_server(db)                                               # a fresh session: nothing read yet
    got = _call(srv, "open_many", item_ids=["K2", "C1", "D1", "C1", "L99"])["result"]
    assert [r.get("clock_id") or r.get("corr_id") or r.get("d_id") for r in got["opened"]] == ["K2", "C1", "D1"]
    assert got["opened"][1] == one                                            # each exactly as open_by_number gives it
    assert got["problems"][0]["id"] == "L99" and got["not_opened"] == []
    ok = _call(srv, "propose_change", row_id="K2", changes={"owner": "the court"}, why="made up", sources=["C1"], proposed_by="m")
    assert ok["result"]["kind"] == "change"                                   # what it opened counts as read
    assert "At most 20" in _call(srv, "open_many", item_ids=[f"C{i}" for i in range(1, 23)])["error"]
    # A window with room for one letter: the rest are named, not opened, and not counted as read.
    monkeypatch.setattr(plug, "ANSWER_CHARS", 2_000 + len(plug._text(one)) + 10)
    srv = plug.build_server(db)
    part = _call(srv, "open_many", item_ids=["C1", "C2", "D1"])["result"]
    assert [r["corr_id"] for r in part["opened"]] == ["C1"] and part["not_opened"] == ["C2", "D1"]
    assert "open_many again" in part["note"]
    refused = _call(srv, "propose_change", row_id="K2", changes={"owner": "the court"}, why="made up", sources=["C2"],
                    proposed_by="m")
    assert "C2" in refused["error"]
