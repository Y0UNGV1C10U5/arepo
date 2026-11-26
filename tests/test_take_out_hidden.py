"""Taking things out of view, step (d): the one filter (R101).

A thing that is out of view appears in NO answer: not from any plug tool, on any page of any paged list, not in the session start,
the review, the progress update, the brief, the waiting list, the register, the fronts, search, the intake tray, the Inbox listing,
the written reports, nor from the command line's reads. Opening it by its number says only that it was taken out of view, when,
and on whose word. Bringing it back puts it back exactly as it was.

The sweep plants a made-up word in every kind of thing, proves each one is seen before (so the sweep isn't empty), takes them all
out of view, and reads everything again. Every tool the plug has must be named in READS or WRITES below, so a new reader can't be
added without being swept. Made-up data only."""
import asyncio
import io
import json
import os
import shutil

import pytest

from arepo import drafts as dr
from arepo import evidence as ev
from arepo import fronts as fr
from arepo import intake as ik
from arepo import joins
from arepo import notes as wb
from arepo import proposals as pr
from arepo import record
from arepo.check import run_check
from arepo.cli import main
from arepo.db import ArepoError, connect
from arepo.movein import move_in
from arepo.plug import build_server
from arepo.tables import docket as dk

pytestmark = pytest.mark.skipif(not all(shutil.which(t) for t in ik.TOOLS), reason="needs Poppler and Tesseract")

WHY = "Andy asked for these to go out of view."


def _call(server, tool, **args):
    res = asyncio.run(server.call_tool(tool, args))
    return json.loads(res.content[0].text)


def _pdf(path, words):
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(str(path), pagesize=letter)
    c.drawString(72, 700, words)
    c.showPage()
    c.save()
    return str(path)


@pytest.fixture
def planted(lanes_db, monkeypatch):
    """The made-up case with one thing of every kind, each carrying a word of its own that is nowhere else."""
    con = connect(lanes_db)
    move_in(con, who="Andy")
    monkeypatch.setenv("AREPO_DB", lanes_db)
    folder = os.path.dirname(lanes_db)
    ids, words = {}, {}

    def plant(kind, item_id, word):
        ids[kind], words[kind] = item_id, word

    plant("working note", wb.add_note(con, kind="lead", title="Zqnote harbour ledger", body="The zqnote tide table was altered.", who="Hermes", links=["FR1"]), "zqnote")
    plant("evidence-wanted item", ev.add_evidence(con, title="Zqevid mooring log", body="The zqevid mooring log for the harbour.", who="Hermes", links=["FR1"]), "zqevid")
    plant("front", fr.add_front(con, title="Zqfront dockside claim", position="The zqfront claim rests on the pier.", who="Hermes", aim="Win the zqfront claim."), "zqfront")
    plant("ruling", joins.add_ruling(con, title="Zqruling no calls", words="Nothing is said by phone about zqruling.", who="Hermes", status="waiting on Andy", fronts=["FR1"])["ruling_id"], "zqruling")
    plant("decision owed", joins.add_decision(con, question="Whether to answer the zqdecision letter?", who="Hermes", fronts=["FR1"])["decision_id"], "zqdecision")
    with open(os.path.join(folder, "zqdraft motion.txt"), "w") as f:
        f.write("a made-up draft file")
    plant("draft", dr.add_draft(con, title="Zqdraft motion to the harbourmaster", kind="motion", who="Hermes", file_path="zqdraft motion.txt", front_id="FR1")["draft_id"], "zqdraft")
    from arepo.tables import authorities as au
    aid = au.add_authority(con, kind="case", citation="Zqauth v. Pier Co, 1 Test 1 (2000)", who="Hermes", says="The zqauth case on piers.")["authority_id"]
    au.use_authority(con, aid, ids["draft"], "motion, zqauth argument II", who="Hermes")
    plant("authority", aid, "zqauth")
    from arepo.tables import discovery as dv
    plant("discovery item", dv.add_discovery(con, role="request", kind="interrogatories", direction="ours to them", title="Zqdisc set one",
                                             body="The zqdisc questions about the harbour.", who="Hermes", links=["FR1"])["discovery_id"], "zqdisc")
    plant("open item", record.raise_item(con, "Chase the zqitem berth fee.", who="Hermes"), "zqitem")
    plant("suggestion", record.propose_fact(con, date_text="2025-02-01", title="Zqsugg berth was empty", body="The zqsugg berth stood empty.", sources=["C1"], proposed_by="Hermes")["proposal_id"], "zqsugg")
    fp = record.propose_fact(con, date_text="2025-02-02", title="Zqfact berth fee paid", body="The zqfact fee was paid.", sources=["C1"], proposed_by="Hermes")["proposal_id"]
    record.decide_proposal(con, fp, accept=True, who="Andy", note="ok")
    plant("fact", con.execute("SELECT fact_id FROM facts WHERE title LIKE 'Zqfact%'").fetchone()[0], "zqfact")
    cp = pr.propose_clock(con, label="Zqclock pier inspection", due_date="2027-03-01", sources=["C1"], proposed_by="Hermes")["proposal_id"]
    record.decide_proposal(con, cp, accept=True, who="Andy", note="ok")
    plant("clock", con.execute("SELECT clock_id FROM clocks WHERE label LIKE 'Zqclock%'").fetchone()[0], "zqclock")
    lp = pr.propose_letter(con, date="2025-02-03", channel="email", parties="Zqletter Pier Co to Tenant", content="The zqletter notice of works.", status="received", sources=["C1"], proposed_by="Hermes")["proposal_id"]
    record.decide_proposal(con, lp, accept=True, who="Andy", note="ok")
    plant("letter", con.execute("SELECT corr_id FROM correspondence WHERE parties LIKE 'Zqletter%'").fetchone()[0], "zqletter")
    dp = pr.propose_contradiction(con, title="Zqcontra dates disagree", evidence="C1 says one day, F0001 another: zqcontra.", why="It matters for zqcontra.", sources=["C1", "F0001"], proposed_by="Hermes")["proposal_id"]
    record.decide_proposal(con, dp, accept=True, who="Andy", note="ok")
    plant("contradiction", con.execute("SELECT d_id FROM contradictions WHERE title LIKE 'Zqcontra%'").fetchone()[0], "zqcontra")
    plant("docket entry", dk.add_entry(con, entry_text="Zqdkt order setting the berth hearing.", filed_on="2025-02-04", who="Hermes", roa_no="14",
                                       doc_id="DOC0001", party="Zqdkt Pier Co"), "zqdkt")
    from arepo.tables import costs as ct
    plant("cost", ct.add_cost(con, direction="paid by us", category="Zqcost filing fee", description="Zqcost fee for the berth hearing", amount="123.45",
                              incurred_on="2025-02-05", proof_doc="DOC0001", payee="Zqcost Clerk", who="Hermes"), "zqcost")
    src = wb.add_note(con, kind="memory", title="A memory of the pier", body="I remember the pier.", who="Hermes")
    plant("settled statement", None, "zqstmt")
    sid = wb.settle(con, src, who="Andy", given_by="Zqwitness", text="I saw the zqstmt boat leave the pier at nine.")
    ids["settled statement"], words["settled statement"] = sid, "zqstmt"
    os.makedirs(os.path.join(folder, "Inbox"), exist_ok=True)
    pdf = _pdf(os.path.join(folder, "Inbox", "zqdoc survey.pdf"), "A made-up survey of the pier")
    plant("document", ik.add_document(con, pdf, who="Hermes", source="emailed by the harbourmaster")["doc_id"], "zqdoc")
    con.commit()
    return con, lanes_db, ids, words


# What the plug does. Every tool is named here: READS are swept, WRITES change something and are not.
READS = {"case_info", "search", "open_fact", "open_bank", "open_page", "timeline", "clocks", "contradictions", "correspondence",
         "open_statement", "check", "waiting_on_you", "report_to_file", "list_open_items", "list_proposals", "progress", "session_start",
         "fronts_now", "open_by_number", "open_many", "brief", "list_rulings", "list_decisions", "list_dependencies", "open_register",
         "review", "list_notes", "open_note", "list_fronts", "open_front", "list_evidence_wanted", "open_evidence", "intake_tray",
         "intake_status", "inbox_left", "list_drafts", "open_draft", "mark_candidates", "list_docket", "open_docket_entry",
         "list_costs", "open_cost"}
WRITES = {"propose_fact", "propose_clock", "propose_letter", "propose_contradiction", "propose_changes", "propose_change", "add_ruling",
          "add_rulings", "update_ruling", "add_decision", "update_decision", "add_dependency", "add_dependencies", "end_dependency",
          "record_channel_read", "add_note", "update_note", "merge_notes", "add_front", "update_front", "hang_on_front", "add_evidence",
          "update_evidence", "add_document", "add_arrival", "intake_start", "render_page", "record_look", "read_mark", "resolve_mark",
          "compare_marks", "extract_page", "page_done", "intake_done", "file_away", "add_draft", "update_draft", "add_docket_entry",
          "add_docket_entries", "update_docket_entry",
          "add_cost", "add_costs", "update_cost"}
READS |= {"list_authorities", "open_authority"}                      # part PC: the authorities tools (a read each; the rest write)
WRITES |= {"add_authority", "update_authority", "check_authority", "use_authority"}
READS |= {"email_headers", "email_thread"}                         # R119: the two email-header reads (no tool writes headers)
READS |= {"list_handovers"}                                     # R143: the hand-over tray (a hand-over is an open item, so it is out of view when the item is)
WRITES |= {"hand_over", "close_handover"}
READS |= {"read_journal", "journal_start"}                        # R170: the case journal (an entry is an open-items row; one out of view, or naming something out of view, is in no answer)
READS |= {"court_docket"}                                        # the court's live docket: read from the court, never from the record, so nothing planted can reach it
READS |= {"list_discovery", "open_discovery"}                      # part PB: the discovery tools
WRITES |= {"add_discovery", "update_discovery", "log_discovery_served", "propose_discovery_clock"}


def _paged(server, tool, **args):
    """Every page of a list, as the plug gives them."""
    out, offset = [], 0
    while True:
        a = _call(server, tool, **({"offset": offset} if offset else {}), **args)
        out.append(a)
        nxt = (a.get("page") or {}).get("next_offset")
        if not nxt:
            return out
        offset = nxt


def _sweep(db, ids, words, who="Andy") -> list:
    """Everything every reader says about this record: (what was asked, the answer as text)."""
    server = build_server(db)
    listed = {t.name for t in asyncio.run(server.list_tools())}
    assert listed == READS | WRITES, f"a tool isn't named in the sweep: {sorted(listed ^ (READS | WRITES))}"
    said = []

    def add(label, x):
        said.append((label, x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)))

    for tool in ("case_info", "check", "timeline", "brief", "open_register", "fronts_now", "list_fronts", "intake_tray", "inbox_left",
                 "clocks", "contradictions", "correspondence", "list_dependencies", "list_notes", "list_evidence_wanted", "list_drafts",
                 "waiting_on_you", "list_rulings", "list_decisions", "list_docket", "list_authorities", "list_discovery", "list_costs"):
        for a in _paged(server, tool):
            add(tool, a)
    for status in ("pending", "accepted", "rejected"):
        for a in _paged(server, "list_proposals", status=status):
            add("list_proposals " + status, a)
    for status in ("open", "closed", "all"):
        for a in _paged(server, "list_open_items", status=status):
            add("list_open_items " + status, a)
    add("clocks within", _call(server, "clocks", within_days=4000))
    add("review", _call(server, "review", limit=100))
    add("progress", _call(server, "progress", given_to=who, mark=False))
    add("session_start", _call(server, "session_start", given_to=who, mark=False))
    add("journal_start", _call(server, "journal_start"))
    for a in _paged(server, "read_journal"):
        add("read_journal", a)
    for what in ("waiting on you", "open register"):
        r = _call(server, "report_to_file", what=what, filed_by="Hermes")
        add("report_to_file " + what, r)
        res = r.get("result") or {}
        path = next((v for v in res.values() if isinstance(v, str) and v.endswith(".md") and os.path.isfile(v)), None)
        if path:
            add("the file report_to_file wrote: " + what, open(path, encoding="utf-8").read())
    for i in ids:
        for tool, key in (("open_by_number", "item_id"), ("open_note", "note_id"), ("open_front", "front_id"), ("open_evidence", "item_id"),
                          ("open_draft", "draft_id"), ("open_statement", "statement_id"), ("open_fact", "fact_id"), ("open_page", "page"),
                          ("open_bank", "bank_id"), ("intake_status", "doc_id"), ("open_docket_entry", "docket_id"),
                          ("open_authority", "authority_id"),
                          ("open_discovery", "discovery_id"), ("open_cost", "cost_id"),
                          ("email_headers", "doc_id"), ("email_thread", "doc_id")):
            add(f"{tool} {i}", _call(server, tool, **{key: i}))
        add(f"open_by_number history {i}", _call(server, "open_by_number", item_id=i, history=True))
    add("open_many", _call(server, "open_many", item_ids=list(ids)[:20]))
    for q in set(words.values()):
        add("search", _call(server, "search", query=q))
    return said


def _cli_sweep(db, capsys, words, ids) -> list:
    said = []
    for argv in [["items", "--status", "all"], ["check"], ["notes"], ["review"], ["fronts"], ["evidence"], ["drafts"], ["docket"], ["authorities"], ["discovery", "--status", "all"], ["costs"], ["tray"], ["register"],
                 ["clocks"], ["proposals", "--status", "pending"], ["proposals", "--status", "accepted"], ["waiting"], ["inbox-left"], ["journal"], ["journal", "--start-page"]] \
            + [["search", w] for w in words] + [["open", i] for i in ids]:
        capsys.readouterr()
        try:
            main(argv + ["--db", db])
        except SystemExit:
            pass
        out = capsys.readouterr()
        said.append(("arepo " + argv[0], out.out + out.err))
    return said


def test_a_word_planted_in_every_kind_is_seen_before_and_in_no_answer_after(planted, capsys):
    from arepo.hidden import hidden_ids, preview, take_out
    con, db, ids, words = planted
    before = "\n".join(t for _, t in _sweep(db, ids.values(), words) + _cli_sweep(db, capsys, words.values(), ids.values())).lower()
    unseen = [k for k, w in words.items() if w not in before]
    assert not unseen, f"the sweep never saw these, so it proves nothing for them: {unseen}"
    everything = sorted(ids.values())
    con.close()
    con = connect(db)
    take_out(con, everything, who="Andy", why=WHY, preview_sha256=preview(con, everything)["preview_sha256"])
    assert set(everything) <= hidden_ids(con)
    after = _sweep(db, ids.values(), words) + _cli_sweep(db, capsys, words.values(), ids.values())
    leaked = {w: sorted({label for label, text in after if w in text.lower()}) for w in words.values()}
    leaked = {w: where for w, where in leaked.items() if where}
    assert not leaked, f"these words are still in an answer: {leaked}"
    assert run_check(connect(db))[1] == 0
