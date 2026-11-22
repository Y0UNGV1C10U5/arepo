"""R45: long lists come in pages. Hermes shows an MCP answer whole only up to a set size (100,000 characters in the case's
profile) and files anything longer away behind a 1,500-character preview. A list that grows past that (the contradictions,
the letters) would have arrived as that preview, while the plug counted every row in it as read and so citable. Now a list
too long for one answer comes in pages of whole rows and says where the next one starts, and only the rows sent count as
read. A list that fits comes exactly as before. Made-up data only."""
import asyncio
import json
import os

import pytest

# Every list tool that pages, the arguments that list everything, and where its rows sit in the answer (None: the answer
# is the list itself).
PAGED = (("contradictions", {}, None), ("correspondence", {}, None), ("clocks", {}, None),
         ("list_open_items", {"status": "all"}, None), ("list_proposals", {}, None),
         ("list_rulings", {}, "items"), ("list_decisions", {"status": "all"}, "items"),
         ("list_dependencies", {}, "items"), ("list_drafts", {}, "drafts"), ("list_evidence_wanted", {}, "items"),
         ("list_handovers", {"status": "all"}, "handovers"))


def _raw(srv, tool, **args):
    return asyncio.run(srv.call_tool(tool, args)).content[0].text


def _call(srv, tool, **args):
    return json.loads(_raw(srv, tool, **args))


def _rows(answer, key):
    return answer["result"] if key is None else answer["result"][key]


@pytest.fixture
def busy_db(sample_db):
    """The made-up record with at least two of everything a list tool lists."""
    from arepo import plug, record
    from arepo.db import connect
    db, _ = sample_db
    srv = plug.build_server(db)
    _call(srv, "open_fact", fact_id="F0001")
    _call(srv, "open_fact", fact_id="F0002")
    for i in range(3):
        for tool, args in (("propose_contradiction", {"title": f"Made-up clash {i}", "evidence": "F0001 and F0002", "why": "a test",
                                                      "sources": ["F0001", "F0002"], "proposed_by": "test"}),
                           ("add_ruling", {"title": f"Made-up ruling {i}", "words": "Keep it short.", "filed_by": "test"}),
                           ("add_decision", {"question": f"Made-up question {i}?", "filed_by": "test"}),
                           ("add_draft", {"title": f"Made-up draft {i}", "kind": "letter", "filed_by": "test"}),
                           ("add_evidence", {"title": f"Made-up evidence {i}", "filed_by": "test"})):
            answer = _call(srv, tool, **args)
            assert "result" in answer, (tool, answer)
    for a, b in (("Q2", "Q1"), ("Q3", "Q2")):
        answer = _call(srv, "add_dependency", from_id=a, kind="waits on", on_id=b, why="a test", filed_by="test")
        assert "result" in answer, answer
    os.makedirs(os.path.join(os.path.dirname(db), "Lanes", "Strategy"), exist_ok=True)        # R143: the hand-over tray needs a lane to hand to
    for i in range(3):
        answer = _call(srv, "hand_over", to_lane="strategy", what=f"Made-up hand-over {i}", handed_by="Hermes, Discovery lane")
        assert "result" in answer, answer
    con = connect(db)
    for i in range(3):
        record.raise_item(con, f"Made-up open item {i}", who="test")
    con.commit()
    con.close()
    srv = plug.build_server(db)
    for tool, args, key in PAGED:
        assert len(_rows(_call(srv, tool, **args), key)) >= 2, tool
    return db


def test_a_list_that_fits_comes_whole_as_before(busy_db):
    from arepo import plug
    srv = plug.build_server(busy_db)
    for tool, args, key in PAGED:
        whole = _call(srv, tool, **args)
        assert "page" not in whole, tool
        assert _call(srv, tool, offset=0, **args) == whole, tool


def test_a_long_list_comes_in_pages_of_whole_rows_and_nothing_is_lost(busy_db, monkeypatch):
    from arepo import plug
    srv = plug.build_server(busy_db)
    for tool, args, key in PAGED:
        monkeypatch.setattr(plug, "ANSWER_CHARS", 100_000)
        text = _raw(srv, tool, **args)
        whole = _rows(json.loads(text), key)
        for budget in (len(text) - 1, 300):               # just too small; and smaller than one row
            monkeypatch.setattr(plug, "ANSWER_CHARS", budget)
            got, offset, pages = [], 0, 0
            while offset is not None:
                raw = _raw(srv, tool, offset=offset, **args)
                answer = json.loads(raw)
                page = answer["page"]
                assert page["from"] == offset and page["total"] == len(whole), (tool, page)
                rows = _rows(answer, key)
                assert page["shown"] == len(rows) >= 1, (tool, page)
                assert len(raw) <= budget or len(rows) == 1, (tool, budget, len(raw))   # a row too big still comes, alone
                if page["next_offset"] is not None:
                    assert f"offset={page['next_offset']}" in page["rest"] and tool in page["rest"], page
                else:
                    assert "rest" not in page
                got += rows
                offset, pages = page["next_offset"], pages + 1
                assert pages <= len(whole), tool                 # always moves on
            assert got == whole and pages >= 2, (tool, budget, pages)


def test_only_the_rows_sent_count_as_read(sample_db, monkeypatch):
    from arepo import plug
    db, _ = sample_db
    srv = plug.build_server(db)
    first_d = _call(srv, "contradictions")["result"]
    first_c = _call(plug.build_server(db), "correspondence")["result"]
    d1, d2 = first_d[0]["d_id"], first_d[1]["d_id"]
    c1, c2 = first_c[0]["corr_id"], first_c[1]["corr_id"]
    monkeypatch.setattr(plug, "ANSWER_CHARS", 300)                # one row a page
    srv = plug.build_server(db)
    assert [r["d_id"] for r in _call(srv, "contradictions")["result"]] == [d1]
    assert [r["corr_id"] for r in _call(srv, "correspondence")["result"]] == [c1]
    propose = dict(label="A made-up hearing", due_date="2026-12-03", proposed_by="test")
    refused = _call(srv, "propose_clock", sources=[d1, d2, c1, c2], **propose)
    assert f"{d2} (see it with contradictions)" in refused["error"] and f"{c2} (see it with correspondence)" in refused["error"]
    assert d1 not in refused["error"].replace(d2, "") and f"{c1} (" not in refused["error"]
    _call(srv, "contradictions", offset=1)
    _call(srv, "correspondence", offset=1)
    assert "result" in _call(srv, "propose_clock", sources=[d1, d2, c1, c2], **propose)


def test_every_list_tool_says_it_comes_in_pages(sample_db):
    from arepo import plug
    tools = {t.name: t for t in asyncio.run(plug.build_server(sample_db[0]).list_tools())}
    for tool, _, _ in PAGED:
        assert "offset" in json.dumps(tools[tool].input_schema), tool
        assert "comes in pages" in (tools[tool].description or ""), tool


def test_a_tray_of_1200_documents_comes_in_pages_and_every_one_is_reached(sample_db):
    """Claude's second review of 17 November 2026, problem 3: the tray came whole however long it was, so after hundreds of
    emails are put in it Hermes would have shown a 1,500-character preview of it as if that were the tray."""
    from arepo import plug
    from arepo.db import connect
    db, _ = sample_db
    con = connect(db)
    case_id = con.execute("SELECT case_id FROM cases LIMIT 1").fetchone()[0]
    said = "attachment 'a made-up attachment name.pdf' to the email 'A made-up subject line of ordinary length, re: something' "
    for i in range(1200):
        p = f"/made-up/Inbox/2026-11-17 arrivals/made-up email {i:04d}.pdf"
        con.execute("INSERT INTO documents(doc_id, case_id, file_name, file_path, sha256, added_at, status, held_at, held_how, "
                    "source_location) VALUES (?,?,?,?,?,'2026-11-17','received',?,'copied in',?)",
                    (f"DOC9{i:04d}", case_id, f"made-up email {i:04d}.pdf", p, f"{i:064d}", p, said + f"({i})"))
    con.commit()
    con.close()
    srv = plug.build_server(db)
    got, offset, pages = [], 0, 0
    while offset is not None:
        raw = _raw(srv, "intake_tray", offset=offset)
        assert len(raw) <= plug.ANSWER_CHARS, (pages, len(raw))          # every page is one Hermes shows whole
        answer = json.loads(raw)
        page = answer["page"]
        assert page["total"] >= 1200 and page["from"] == offset
        got += [r["doc_id"] for r in answer["result"]["waiting"]]
        offset, pages = page["next_offset"], pages + 1
        assert pages <= 1200
    assert pages >= 2 and {f"DOC9{i:04d}" for i in range(1200)} <= set(got) and len(got) == len(set(got))
    tools = {t.name: t.description for t in asyncio.run(srv.list_tools())}
    assert "offset=next_offset" in tools["intake_tray"]
