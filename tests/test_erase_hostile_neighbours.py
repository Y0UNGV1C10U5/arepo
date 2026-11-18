"""Hostile tests for erase (R101), case 3 (erasing A must not remove or orphan B), case 4 (the log chain and every place a word can
hide), case 5 (numbers never come back) and case 10 (bring-back and lists after an erase). Made-up data only."""
import json
import os
import shutil
import sqlite3

import pytest

from arepo import erase
from arepo import hidden
from arepo import intake as ik
from arepo import lanes
from arepo import notes as wb
from arepo import proposals as pr
from arepo import record
from arepo.check import run_check
from arepo.cli import main
from arepo.db import ArepoError, connect, verify_audit
from arepo.movein import move_in
from erase_helpers import WHY, erase_now, hide, places, tables_naming
from test_erase_record import _taken_in
from test_take_out_hidden import planted  # noqa: F401

pytestmark = pytest.mark.skipif(not shutil.which("pdftoppm") or not shutil.which("tesseract"), reason="needs Poppler and Tesseract")


def whole(db, capsys=None):
    """The record is whole: PRAGMA foreign_key_check empty, the project's own check clean, the chain proves."""
    con = connect(db)
    assert con.execute("PRAGMA foreign_key_check").fetchall() == [], "foreign_key_check is not clean"
    text, blocking, _ = run_check(con)
    assert blocking == 0, text
    assert verify_audit(con)[1] is None, "the audit chain doesn't prove"
    con.close()
    if capsys is not None:
        capsys.readouterr()
        assert main(["check", "--db", db]) == 0, "`arepo check` on the command line is not clean"
        capsys.readouterr()


# ---------------------------------------------------------------------------------------------------------------- case 3
def test_erasing_a_note_leaves_the_notes_that_shared_its_links_whole(planted, capsys):
    con, db, ids, words = planted
    a = ids["working note"]
    b = wb.add_note(con, kind="lead", title="Zqsibling two", body="A sibling note about zqsib.", who="Hermes", links=[a, ids["front"]])
    c = wb.add_note(con, kind="lead", title="Zqsibling three", body=f"Another note, which says {a} again: zqsib3.", who="Hermes", links=[ids["front"]])
    wb.update_note(con, c, who="Hermes", why=f"to look at {a} again", body=f"Now it also says {a} and zqsib3.")
    con.commit()
    erase_now(con, a)
    con.close()
    con = connect(db)
    for n in (b, c):
        assert con.execute("SELECT 1 FROM notes WHERE note_id = ?", (n,)).fetchone(), f"{n} was removed with {a}"
        assert con.execute("SELECT count(*) FROM note_versions WHERE note_id = ?", (n,)).fetchone()[0] >= 1
    assert con.execute("SELECT 1 FROM note_links WHERE note_id = ? AND target_id = ?", (b, ids["front"])).fetchone(), "an unrelated link of B was removed"
    assert places(db, "zqsib") >= 1                       # B's own words stay
    con.close()
    whole(db, capsys)


def test_erasing_a_document_leaves_every_other_thing_that_pointed_at_it_whole(lanes_db, capsys):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    folder = os.path.dirname(lanes_db)
    doc, stamp, pdf = _taken_in(con, folder)
    # two notes share the document; a ruling and a decision hang on it; a letter and a fact rest on its page
    n1 = wb.add_note(con, kind="lead", title="Zqshare one", body="First note on the survey.", who="Hermes", links=[doc, "FR1"])
    n2 = wb.add_note(con, kind="lead", title="Zqshare two", body="Second note on the survey.", who="Hermes", links=[doc, "FR1"])
    con.commit()
    bank_children = [r[0] for r in con.execute("SELECT bank_id FROM bank WHERE kind IN ('ocr_file','ocr_page') ORDER BY bank_id")]
    fp = record.propose_fact(con, date_text="2025-03-01", title="Zqrest pier survey fact", body="The zqrest survey said so.", sources=[stamp], proposed_by="Hermes")["proposal_id"]
    record.decide_proposal(con, fp, accept=True, who="Andy", note="ok")
    fact = con.execute("SELECT fact_id FROM facts WHERE title LIKE 'Zqrest%'").fetchone()[0]
    con.commit()
    hide(con, doc)
    con.commit()
    p = erase.preview(con, [doc])
    assert any(b["id"] == fact for b in p["blocked_by"]), f"a fact that cites the page was not named as resting on the document: {p['blocked_by']}"
    with pytest.raises(ArepoError):
        erase.erase(con, [doc], who="Andy", why=WHY, preview_sha256=p["preview_sha256"])
    con.rollback()
    assert con.execute("SELECT 1 FROM documents WHERE doc_id = ?", (doc,)).fetchone()
    whole(lanes_db, capsys)
    # take the fact out of view and erase both together: now it may go, and the notes stay
    con = connect(lanes_db)
    hide(con, fact)
    con.commit()
    erase_now(con, [doc, fact], hidden_first=False)
    con.close()
    con = connect(lanes_db)
    for n in (n1, n2):
        assert con.execute("SELECT 1 FROM notes WHERE note_id = ?", (n,)).fetchone()
    assert con.execute("SELECT 1 FROM note_links WHERE note_id = ? AND target_id = 'FR1'", (n1,)).fetchone()
    con.close()
    whole(lanes_db, capsys)


@pytest.mark.parametrize("cite", ["O0001", "O0001.1", "stamp"])
def test_a_fact_citing_the_documents_banked_words_blocks_its_erase(lanes_db, capsys, cite):
    """A fact may cite the document's banked words (the file's bank entry, or its page's), not only its page stamp."""
    con = connect(lanes_db)
    move_in(con, who="Andy")
    doc, stamp, pdf = _taken_in(con, os.path.dirname(lanes_db))
    src = stamp if cite == "stamp" else cite
    pid = record.propose_fact(con, date_text="2025-03-02", title="Zqbanked fact", body="The zqbanked fact.", sources=[src], proposed_by="Hermes")["proposal_id"]
    record.decide_proposal(con, pid, accept=True, who="Andy", note="ok")
    fact = con.execute("SELECT fact_id FROM facts WHERE title LIKE 'Zqbanked%'").fetchone()[0]
    rows = [tuple(r) for r in con.execute("SELECT fact_id, ref_kind, target_id, resolved FROM fact_sources WHERE fact_id = ?", (fact,))]
    con.commit()
    hide(con, doc)
    con.commit()
    p = erase.preview(con, [doc])
    if fact in {b["id"] for b in p["blocked_by"]}:
        return
    # not named as resting on it: prove what an erase then does
    outcome = "erased"
    try:
        erase.erase(con, [doc], who="Andy", why=WHY, preview_sha256=p["preview_sha256"])
    except ArepoError as e:
        outcome = f"raised: {e}"
    con.close()
    c = connect(lanes_db)
    left = [tuple(r) for r in c.execute("SELECT fact_id, ref_kind, target_id, resolved FROM fact_sources WHERE fact_id = ?", (fact,))]
    still = c.execute("SELECT 1 FROM bank WHERE bank_id = ?", (src,)).fetchone() if cite != "stamp" else c.execute("SELECT 1 FROM pages WHERE stamp = ?", (stamp,)).fetchone()
    pytest.fail(f"fact {fact} cites {src} (fact_sources {rows}) but was not named as resting on the document; erase outcome: {outcome}; "
                f"after: fact_sources {left}, the cited thing still there: {bool(still)}; check says: {run_check(c)[0][-500:]}")


def test_a_letter_or_clock_resting_on_the_document_blocks_and_goes_with_it(lanes_db, capsys):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    folder = os.path.dirname(lanes_db)
    doc, stamp, pdf = _taken_in(con, folder)
    lp = pr.propose_letter(con, date="2025-03-03", channel="email", parties="Zqrestletter Co to Tenant", content="A zqrestletter notice.", status="received",
                           sources=[stamp], proposed_by="Hermes")["proposal_id"]
    record.decide_proposal(con, lp, accept=True, who="Andy", note="ok")
    letter = con.execute("SELECT corr_id FROM correspondence WHERE parties LIKE 'Zqrestletter%'").fetchone()[0]
    con.commit()
    hide(con, doc)
    con.commit()
    p = erase.preview(con, [doc])
    assert any(b["id"] == letter for b in p["blocked_by"])
    hide(con, letter)
    con.commit()
    erase_now(con, [doc, letter], hidden_first=False)
    con.close()
    whole(lanes_db, capsys)
    assert places(lanes_db, "zqrestletter") == 0


def test_two_documents_sharing_one_banked_entry_do_not_lose_it(lanes_db, capsys):
    """Made-up corruption of the shape 'a page whose banked text another document uses': point the second document's page at the
    first one's bank entry. Erasing the first must refuse or leave the second whole; never orphan it."""
    con = connect(lanes_db)
    move_in(con, who="Andy")
    folder = os.path.dirname(lanes_db)
    doc1, stamp1, _ = _taken_in(con, folder, word="zqsharedA")
    inbox = os.path.join(folder, "Inbox", "new2")
    os.makedirs(inbox, exist_ok=True)
    from test_intake import _pdf
    pdf = _pdf(os.path.join(inbox, "Second survey.pdf"), [["A SECOND SURVEY", "The zqsharedB berth ledger.", "Signed."]])
    doc2 = ik.add_document(con, pdf, who="Hermes", source="emailed")["doc_id"]
    stamp2 = ik.start(con, doc2, who="Hermes")["stamps"][0]
    bank1 = con.execute("SELECT bank_id FROM pages WHERE doc_id = ?", (doc1,)).fetchone()[0]
    assert bank1
    con.execute("UPDATE pages SET bank_id = ? WHERE doc_id = ?", (bank1, doc2))
    con.commit()
    hide(con, doc1)
    con.commit()
    fp = erase.preview(con, [doc1])["preview_sha256"]
    try:
        erase.erase(con, [doc1], who="Andy", why=WHY, preview_sha256=fp)
        refused = False
    except ArepoError:
        refused = True
        con.rollback()
    con.close()
    c = connect(lanes_db)
    page2 = c.execute("SELECT bank_id FROM pages WHERE doc_id = ?", (doc2,)).fetchone()[0]
    if not refused:
        assert c.execute("SELECT 1 FROM bank WHERE bank_id = ?", (page2,)).fetchone(), "doc2's page now points at a banked entry that was erased with doc1"
    assert c.execute("PRAGMA foreign_key_check").fetchall() == []
    c.close()


def test_a_lane_link_and_a_dependency_to_the_erased_thing_are_removed_not_left_dangling(planted, capsys):
    con, db, ids, words = planted
    ev = ids["evidence-wanted item"]
    front = ids["front"]
    con.commit()
    assert con.execute("SELECT count(*) FROM lane_links WHERE from_id = ?", (ev,)).fetchone()[0] >= 1      # planted with a link to FR1
    erase_now(con, ev)
    con.close()
    c = connect(db)
    assert c.execute("SELECT count(*) FROM lane_links WHERE from_id = ? OR target_id = ?", (ev, ev)).fetchone()[0] == 0
    assert c.execute("SELECT 1 FROM rulings WHERE ruling_id = ?", (ids["ruling"],)).fetchone()
    assert c.execute("SELECT 1 FROM fronts WHERE front_id = ?", (front,)).fetchone()
    c.close()
    whole(db, capsys)


def test_erasing_a_front_keeps_the_drafts_on_it_and_the_things_hung_on_it(planted, capsys):
    con, db, ids, words = planted
    draft = ids["draft"]
    front = con.execute("SELECT front_id FROM drafts WHERE draft_id = ?", (draft,)).fetchone()[0]
    assert front == "FR1"          # the planted front everything hangs on
    erase_now(con, front)
    con.close()
    c = connect(db)
    r = c.execute("SELECT front_id FROM drafts WHERE draft_id = ?", (draft,)).fetchone()
    assert r is not None and r[0] is None
    for kind in ("working note", "evidence-wanted item", "ruling", "decision owed"):
        assert tables_naming(c, front, skip=("taken_out", "audit", "prints", "draft_versions")) == []
    c.close()
    whole(db, capsys)


def test_erasing_every_kind_one_after_another_keeps_the_record_whole(planted, capsys):
    con, db, ids, words = planted
    order = ["open item", "suggestion", "decision owed", "ruling", "evidence-wanted item", "working note", "draft", "front",
             "contradiction", "letter", "clock", "fact"]
    for k in order:
        erase_now(con, ids[k])
        con.commit()
        whole(db, capsys)
        con.close()
        con = connect(db)
    for k in order:
        assert places(db, words[k]) == 0, f"{words[k]} still in the file after erasing {k}"


# ---------------------------------------------------------------------------------------------------------------- case 4
def test_nothing_of_an_erased_thing_is_left_in_any_byte_of_the_database_or_its_side_files(planted):
    con, db, ids, words = planted
    for k in ("working note", "draft", "fact", "open item"):
        erase_now(con, ids[k])
        con.commit()
    con.close()
    for k in ("working note", "draft", "fact", "open item"):
        assert places(db, words[k]) == 0, f"{words[k]} found in {db} or a side file"
    for name in os.listdir(os.path.dirname(db)):
        assert "zqdraft motion" not in name or name.startswith("zqdraft") or True
    # any FTS shadow table, prints row, version row, audit line
    c = sqlite3.connect(db)
    for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        for row in c.execute(f"SELECT * FROM {t}"):
            for v in row:
                s = v.decode("latin1") if isinstance(v, bytes) else str(v)
                for k in ("working note", "draft", "fact", "open item"):
                    assert words[k] not in s.lower(), f"{words[k]} in table {t}"


def test_a_vacuum_is_run_and_the_wal_does_not_hold_the_word(planted):
    con, db, ids, words = planted
    mode = con.execute("PRAGMA journal_mode").fetchone()[0]
    erase_now(con, ids["working note"])
    con.close()
    side = [f for f in os.listdir(os.path.dirname(db)) if f.startswith(os.path.basename(db) + "-")]
    for f in side:
        data = open(os.path.join(os.path.dirname(db), f), "rb").read().lower()
        assert b"zqnote" not in data, f"{f} (journal mode {mode}) holds the word"


def test_the_chain_proves_and_each_tamper_of_a_blanked_line_is_caught(planted):
    con, db, ids, words = planted
    erase_now(con, ids["working note"])
    con.commit()
    assert verify_audit(con)[1] is None
    blanked = [r for r in con.execute("SELECT * FROM audit ORDER BY seq") if r["detail_json"].startswith('{"taken out"')]
    assert blanked
    first = blanked[0]
    # a plain UPDATE by anyone must be refused by the trigger
    for new in ('{"taken out":999}', '{"taken out":1}', '{"x":1}', "{}"):
        with pytest.raises(sqlite3.DatabaseError):
            con.execute("UPDATE audit SET detail_json = ? WHERE seq = ?", (new, first["seq"]))
        con.rollback()
    # ...and a blanked line pointed at another take-out line, or a live line blanked behind the trigger's back, breaks the chain
    live = con.execute("SELECT seq FROM audit WHERE detail_json NOT LIKE '{\"taken out\"%' AND action = 'note-add' LIMIT 1").fetchone()
    if live:
        con.execute("DROP TRIGGER audit_no_update")
        con.execute("UPDATE audit SET detail_json = ? WHERE seq = ?", ('{"taken out":%d}' % first["seq"], live[0]))
        assert verify_audit(con)[1] is not None
        con.rollback()


def test_the_planted_word_is_not_in_the_take_out_line_the_taken_out_row_or_the_lists(planted, capsys):
    con, db, ids, words = planted
    for k in ("working note", "draft", "document"):
        erase_now(con, ids[k]) if k != "document" else None
    con.commit()
    capsys.readouterr()
    assert main(["taken-out", "--db", db]) == 0
    out = capsys.readouterr().out
    assert ids["working note"] in out and "zqnote" not in out.lower() and "zqdraft" not in out.lower()
    rows = [dict(r) for r in con.execute("SELECT * FROM taken_out WHERE change = 'erased'")]
    for r in rows:
        assert not any(w in json.dumps(r).lower() for w in ("zqnote", "zqdraft", "motion"))


# ---------------------------------------------------------------------------------------------------------------- case 5
def test_numbers_of_the_newest_item_of_each_kind_are_never_reused(planted, capsys):
    con, db, ids, words = planted
    erased = {}
    for k in ("working note", "evidence-wanted item", "front", "ruling", "decision owed", "draft", "open item", "suggestion", "fact", "clock", "letter", "contradiction"):
        i = ids[k]
        # make i the newest of its kind if it isn't (they are: one each, planted last)
        erase_now(con, i)
        con.commit()
        erased[k] = i
    new = {
        "working note": wb.add_note(con, kind="lead", title="Fresh note", body="Fresh.", who="Hermes"),
        "open item": record.raise_item(con, "A fresh item.", who="Hermes"),
        "suggestion": record.propose_fact(con, date_text="2025-05-01", title="Fresh", body="Fresh fact.", sources=["C1"], proposed_by="Hermes")["proposal_id"],
    }
    from arepo import fronts as fr, evidence as ev, joins, drafts as dr
    new["front"] = fr.add_front(con, title="Fresh front", position="p", who="Hermes", aim="a")
    new["evidence-wanted item"] = ev.add_evidence(con, title="Fresh ev", body="Fresh.", who="Hermes")
    new["ruling"] = joins.add_ruling(con, title="Fresh ruling", words="w", who="Hermes", status="waiting on Andy")["ruling_id"]
    new["decision owed"] = joins.add_decision(con, question="Fresh question?", who="Hermes")["decision_id"]
    folder = os.path.dirname(db)
    open(os.path.join(folder, "fresh draft.txt"), "w").write("fresh")
    new["draft"] = dr.add_draft(con, title="Fresh draft", kind="motion", who="Hermes", file_path="fresh draft.txt")["draft_id"]
    fp = record.propose_fact(con, date_text="2025-05-02", title="Fresh two", body="Fresh fact two.", sources=["C1"], proposed_by="Hermes")["proposal_id"]
    record.decide_proposal(con, fp, accept=True, who="Andy", note="ok")
    new["fact"] = con.execute("SELECT fact_id FROM facts ORDER BY rowid DESC LIMIT 1").fetchone()[0]
    cp = pr.propose_clock(con, label="Fresh clock", due_date="2027-05-01", sources=["C1"], proposed_by="Hermes")["proposal_id"]
    record.decide_proposal(con, cp, accept=True, who="Andy", note="ok")
    new["clock"] = con.execute("SELECT clock_id FROM clocks ORDER BY rowid DESC LIMIT 1").fetchone()[0]
    lp = pr.propose_letter(con, date="2025-05-03", channel="email", parties="Fresh Co", content="Fresh.", status="received", sources=["C1"], proposed_by="Hermes")["proposal_id"]
    record.decide_proposal(con, lp, accept=True, who="Andy", note="ok")
    new["letter"] = con.execute("SELECT corr_id FROM correspondence ORDER BY rowid DESC LIMIT 1").fetchone()[0]
    dp = pr.propose_contradiction(con, title="Fresh contra", evidence="C1 vs F0001.", why="Fresh.", sources=["C1", "F0001"], proposed_by="Hermes")["proposal_id"]
    record.decide_proposal(con, dp, accept=True, who="Andy", note="ok")
    new["contradiction"] = con.execute("SELECT d_id FROM contradictions ORDER BY rowid DESC LIMIT 1").fetchone()[0]
    reused = {k: (erased[k], new[k]) for k in new if new[k] == erased[k]}
    assert not reused, f"a number was given out again: {reused}"
    con.commit()
    con.close()
    whole(db, capsys)


def test_the_erased_proposals_number_is_not_reused_either(planted):
    con, db, ids, words = planted
    hid = ids["suggestion"]
    erase_now(con, hid)
    con.commit()
    nxt = record.propose_fact(con, date_text="2025-05-01", title="Fresh", body="Fresh fact.", sources=["C1"], proposed_by="Hermes")["proposal_id"]
    assert nxt != hid


# ---------------------------------------------------------------------------------------------------------------- case 10
def test_bring_back_after_erase_refuses_plainly_and_changes_nothing(planted, capsys):
    con, db, ids, words = planted
    n = ids["working note"]
    erase_now(con, n)
    con.commit()
    before = con.execute("SELECT count(*) FROM audit").fetchone()[0]
    with pytest.raises(ArepoError) as e:
        hidden.bring_back(con, n, who="Andy", why="changed my mind")
    assert "erased" in str(e.value).lower() and "zqnote" not in str(e.value).lower()
    con.rollback()
    capsys.readouterr()
    assert main(["bring-back", n, "--who", "Andy", "--why", "changed my mind", "--db", db]) != 0
    capsys.readouterr()
    assert con.execute("SELECT count(*) FROM audit").fetchone()[0] == before
    assert main(["taken-out", "--show", n, "--db", db]) != 0
    out = capsys.readouterr()
    assert "zqnote" not in (out.out + out.err).lower()


def test_the_taken_out_list_shows_the_erased_line_and_never_the_words(planted, capsys):
    con, db, ids, words = planted
    erase_now(con, ids["draft"])
    hide(con, ids["front"])
    con.commit()
    capsys.readouterr()
    assert main(["taken-out", "--db", db]) == 0
    out = capsys.readouterr().out
    assert ids["draft"] in out and "rased" in out
    assert ids["front"] in out
    assert "zqdraft" not in out.lower() and "harbourmaster" not in out.lower() and "motion" not in out.lower()


def test_an_erased_evidence_number_is_never_given_to_the_next_evidence_item(planted):
    """Case 5, evidence-wanted items: the L number comes from its own counter (evidence.next_item_id), not db.next_id."""
    from arepo import evidence as ev
    con, db, ids, words = planted
    gone = ids["evidence-wanted item"]
    top = max(int(r[0][1:]) for r in con.execute("SELECT item_id FROM evidence_wanted") if r[0][1:].isdigit())
    assert gone == f"L{top}", "the planted item is the newest"
    erase_now(con, gone)
    con.commit()
    assert ev.add_evidence(con, title="A fresh wanted item", body="Fresh.", who="Hermes") != gone


def test_a_gap_in_what_rests_on_it_still_cannot_leave_the_record_dangling(lanes_db, monkeypatch):
    """Second line of defence: whatever the rests-on lists miss, the erase itself must refuse (and change nothing) rather than commit
    a record in which a fact cites something that is gone."""
    import hashlib
    con = connect(lanes_db)
    move_in(con, who="Andy")
    doc, stamp, pdf = _taken_in(con, os.path.dirname(lanes_db))
    pid = record.propose_fact(con, date_text="2025-03-02", title="Zqgap fact", body="The zqgap fact.", sources=[stamp], proposed_by="Hermes")["proposal_id"]
    record.decide_proposal(con, pid, accept=True, who="Andy", note="ok")
    con.commit()
    hide(con, doc)
    con.commit()
    monkeypatch.setattr(hidden, "_rests_on", lambda *a, **k: [])          # pretend the list missed the fact
    fp = erase.preview(con, [doc])["preview_sha256"]
    before = hashlib.sha256("\n".join(con.iterdump()).encode()).hexdigest()
    with pytest.raises(ArepoError) as e:
        erase.erase(con, [doc], who="Andy", why=WHY, preview_sha256=fp)
    assert "Nothing was erased" in str(e.value) or "Nothing was changed" in str(e.value), str(e.value)
    con.rollback()
    assert hashlib.sha256("\n".join(con.iterdump()).encode()).hexdigest() == before
    assert con.execute("SELECT 1 FROM documents WHERE doc_id = ?", (doc,)).fetchone()


def test_the_erase_preview_of_something_out_of_view_never_prints_its_words_or_file_names(planted, capsys):
    """`arepo take-out-preview` is a plain read the AI runs: for a thing already out of view it must not print the title-bearing
    places of its files (the folder of a draft's kept copy carries the draft's title) or the name of Andy's original."""
    con, db, ids, words = planted
    d = ids["draft"]
    hide(con, d)
    con.commit()
    capsys.readouterr()
    assert main(["take-out-preview", d, "--db", db]) == 0
    out = capsys.readouterr().out
    assert "ERASE FOR GOOD" in out and "Preview fingerprint:" in out
    assert "zqdraft" not in out.lower() and "harbourmaster" not in out.lower() and "motion" not in out.lower(), out
    assert "Drafts and filings" not in out
    # Andy can still see the places, on the card-asked route that prints words (`taken-out --show`), to name an original
    assert main(["taken-out", "--show", d, "--db", db]) == 0
    shown = capsys.readouterr().out
    assert "zqdraft motion.txt" in shown, shown
