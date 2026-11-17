"""R101 erase for good, part 2: the record things (documents with their pages, banked words, pictures and Arepo's own copies of files;
facts; settled statements; clocks, letters and contradictions). Design B2, B4 and B7 items 7 to 14 for these kinds, and the use
that must work: a document an email's arrival put in the tray, erased by its document id. Made-up data only."""
import email.message
import hashlib
import io
import json
import os
import shutil
import subprocess
import time

import pytest

from arepo import intake as ik
from arepo import notes as wb
from arepo import proposals as pr
from arepo import record
from arepo.arrivals import arrive_inbox
from arepo.check import run_check
from arepo.db import ArepoError, connect, verify_audit
from arepo.movein import move_in
from erase_helpers import WHY, blanked_lines, erase_now, hide, places, tables_naming
from test_take_out_hidden import _cli_sweep, _sweep, planted  # noqa: F401
from test_intake import _pdf, _read_page

pytestmark = pytest.mark.skipif(not all(shutil.which(t) for t in ik.TOOLS), reason="needs Poppler and Tesseract")

RECORD = ["fact", "clock", "letter", "contradiction", "settled statement", "document"]


def _clean(db, files=True):
    text, blocking, summ = run_check(connect(db), files=files)
    assert blocking == 0, text
    return text, summ


@pytest.mark.parametrize("kind", RECORD)
def test_an_erased_record_thing_leaves_none_of_its_words_anywhere(planted, capsys, kind):
    con, db, ids, words = planted
    item, word = ids[kind], words[kind]
    assert places(db, word) > 0
    originals = []
    if kind == "document":                  # its file is Andy's own, in his Inbox: it stays unless named, and its name is words
        hide(con, item)
        originals = [o["place"] for o in __import__("arepo.erase", fromlist=["x"]).preview(con, [item])["items"][0]["originals"]]
        assert originals and os.path.isfile(os.path.join(os.path.dirname(db), originals[0]))
    erase_now(con, item, originals=originals, hidden_first=kind != "document")
    con.close()
    con = connect(db)
    assert places(db, word) == 0, f"{word} is still in the database file"
    assert tables_naming(con, item) == []
    assert con.execute("SELECT count(*) FROM search_index WHERE object_id = ?", (item,)).fetchone()[0] == 0
    assert con.execute("SELECT count(*) FROM audit WHERE lower(detail_json) LIKE ? OR lower(object_id) LIKE ?", (f"%{word}%",) * 2).fetchone()[0] == 0
    row = con.execute("SELECT * FROM taken_out WHERE item_id = ? AND change = 'erased'", (item,)).fetchone()
    assert row and row["kind"] == kind and row["why"] == WHY
    line = con.execute("SELECT * FROM audit WHERE action = 'take-out' AND json_extract(detail_json, '$.change') = 'erased'").fetchone()
    assert word not in line["detail_json"].lower() and json.loads(line["detail_json"])["blanked"]
    for r in blanked_lines(con):
        assert json.loads(r["detail_json"]) == {"taken out": line["seq"]}
    after = _sweep(db, ids.values(), words) + _cli_sweep(db, capsys, words.values(), ids.values())
    assert not sorted({label for label, text in after if word in text.lower()})
    assert "erased" in [t for label, t in after if label == f"open_by_number {item}"][0].lower()
    assert verify_audit(con)[1] is None
    text, summ = _clean(db)
    assert summ["things_erased"] >= 1
    # the thing's fingerprint is kept, so the check can tell "erased on Andy's word" from "lost"
    if kind in ("fact", "document"):
        assert con.execute("SELECT count(*) FROM prints WHERE object_id = ?", (item,)).fetchone()[0] >= 1


def test_the_proposal_that_made_a_thing_goes_with_it_and_its_words_too(planted):
    con, db, ids, words = planted
    pid = con.execute("SELECT proposal_id FROM proposals WHERE payload_json LIKE '%zqfact%'").fetchone()[0]
    erase_now(con, ids["fact"])
    assert con.execute("SELECT count(*) FROM proposals WHERE proposal_id = ?", (pid,)).fetchone()[0] == 0
    assert places(db, "zqfact") == 0


# ---------------------------------------------------------------------------------------------- what rests on it
def test_what_rests_on_a_record_thing_stops_the_erase_until_it_goes_in_the_same_command(planted):
    from arepo import erase
    con, db, ids, words = planted
    fact = ids["fact"]
    cp = pr.propose_clock(con, label="Zqrest follow-up", due_date="2027-04-01", sources=[fact], proposed_by="Hermes")["proposal_id"]
    record.decide_proposal(con, cp, accept=True, who="Andy", note="ok")
    clock = con.execute("SELECT clock_id FROM clocks WHERE label LIKE 'Zqrest%'").fetchone()[0]
    hide(con, fact)
    p = erase.preview(con, [fact])
    assert any(r["id"] == clock and r["side"] == "record" for r in p["items"][0]["rests_on_it"])
    with pytest.raises(ArepoError, match=clock):
        erase.erase(con, [fact], who="Andy", why=WHY, preview_sha256=p["preview_sha256"])
    assert con.execute("SELECT count(*) FROM facts WHERE fact_id = ?", (fact,)).fetchone()[0] == 1
    with pytest.raises(ArepoError, match="out of view"):                          # included, but not out of view itself
        erase.preview(con, [fact, clock])
    hide(con, clock)
    p = erase.preview(con, [fact, clock])
    erase.erase(con, [fact, clock], who="Andy", why=WHY, preview_sha256=p["preview_sha256"])
    assert places(db, "zqrest") == 0 and places(db, "zqfact") == 0
    _clean(db)


def test_a_note_and_the_statement_settled_from_it_go_together_or_not_at_all(planted):
    from arepo import erase
    con, db, ids, words = planted
    st = ids["settled statement"]
    note = con.execute("SELECT from_note FROM statements WHERE statement_id = ?", (st,)).fetchone()[0]
    hide(con, note)
    with pytest.raises(ArepoError, match=st):
        erase.erase(con, [note], who="Andy", why=WHY, preview_sha256=erase.preview(con, [note])["preview_sha256"])
    hide(con, st)
    erase.erase(con, [note, st], who="Andy", why=WHY, preview_sha256=erase.preview(con, [note, st])["preview_sha256"])
    assert places(db, "zqstmt") == 0
    _clean(db)


# ------------------------------------------------------------------------------------------ a document taken in, read, erased
def _taken_in(con, folder, word="zxqword"):
    inbox = os.path.join(folder, "Inbox", "new")
    os.makedirs(inbox, exist_ok=True)
    pdf = _pdf(os.path.join(inbox, "Survey of the pier.pdf"), [["A SURVEY", f"The {word} berth ledger shows the pier was empty.", "Signed on the line below."]])
    doc = ik.add_document(con, pdf, who="Hermes", source="emailed by the harbourmaster")["doc_id"]
    stamp = ik.start(con, doc, who="Hermes")["stamps"][0]
    _read_page(con, stamp)
    ik.extract(con, stamp, who="Hermes")
    ik.page_done(con, stamp, who="Hermes", disagreement="none", flags=[])
    ik.finish(con, doc, who="Hermes")
    return doc, stamp, pdf


def test_a_document_read_at_intake_is_erased_with_its_pages_pictures_and_banked_words(lanes_db):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    folder = os.path.dirname(lanes_db)
    doc, stamp, pdf = _taken_in(con, folder)
    pdf_sha = hashlib.sha256(open(pdf, "rb").read()).hexdigest()
    pics = [os.path.join(folder, r[0]) for r in con.execute("SELECT file_path FROM renders")]
    assert pics and all(os.path.isfile(p) for p in pics)
    assert places(lanes_db, "zxqword") > 0 and con.execute("SELECT count(*) FROM search_index WHERE object_id LIKE 'O%'").fetchone()[0] >= 1
    banked = [r[0] for r in con.execute("SELECT bank_id FROM bank WHERE kind IN ('ocr_file', 'ocr_page')")]
    page_ids = [r[0] for r in con.execute("SELECT page_id FROM pages WHERE doc_id = ?", (doc,))]
    erase_now(con, doc)
    con.close()
    con = connect(lanes_db)
    assert places(lanes_db, "zxqword") == 0
    for sql in ("SELECT count(*) FROM documents WHERE doc_id = '%s'" % doc, "SELECT count(*) FROM pages WHERE doc_id = '%s'" % doc, "SELECT count(*) FROM page_reviews WHERE intake_doc = '%s'" % doc,
                "SELECT count(*) FROM renders", "SELECT count(*) FROM intakes WHERE doc_id = '%s'" % doc):
        assert con.execute(sql).fetchone()[0] == 0, sql
    assert con.execute("SELECT count(*) FROM bank WHERE bank_id IN (%s)" % ",".join("?" * len(banked)), banked).fetchone()[0] == 0
    assert tables_naming(con, doc) == [] and tables_naming(con, stamp) == []
    assert not any(os.path.exists(p) for p in pics)
    assert hashlib.sha256(open(pdf, "rb").read()).hexdigest() == pdf_sha                  # Andy's original is untouched
    assert not [r for r in con.execute("SELECT key FROM meta WHERE key LIKE 'intake:%'") if doc in r[0]]
    # fingerprints kept, so the check can tell erased from lost
    assert con.execute("SELECT count(*) FROM prints WHERE object_id = ?", (doc,)).fetchone()[0] >= 1
    _clean(lanes_db)
    # numbers never come back: the next document, page stamp and banked entry are new
    doc2, stamp2, _ = _taken_in(con, folder, word="zxqother")
    assert doc2 != doc and stamp2 != stamp and int(stamp2[3:]) > int(stamp[3:])
    new_banked = [r[0] for r in con.execute("SELECT bank_id FROM bank WHERE kind IN ('ocr_file')")]
    assert not set(new_banked) & set(banked)
    _clean(lanes_db)


def test_a_document_erased_with_its_original_named_takes_the_original_too(lanes_db):
    from arepo import erase
    con = connect(lanes_db)
    move_in(con, who="Andy")
    folder = os.path.dirname(lanes_db)
    doc, stamp, pdf = _taken_in(con, folder)
    hide(con, doc)
    p = erase.preview(con, [doc])
    place = os.path.relpath(pdf, folder)
    assert place in [o["place"] for o in p["items"][0]["originals"]]
    erase.erase(con, [doc], who="Andy", why=WHY, preview_sha256=p["preview_sha256"], and_originals=[place])
    assert not os.path.exists(pdf)
    _clean(lanes_db)


# ----------------------------------------------------------------- the use that must work: a document an email put in the tray
def _png(color=(200, 30, 30)):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(buf, "PNG")
    return buf.getvalue()


def _email(folder):
    m = email.message.EmailMessage()
    m["From"], m["To"], m["Date"], m["Subject"] = ("Zqquay Harbour Office <office@example.com>", "Tenant <tenant@example.com>",
                                                    "Tue, 10 Nov 2026 09:15:00 -0800", "Mooring notice")
    m.set_content("The zqquay mooring fee changes on Friday. Nothing here is real.")
    m.add_attachment(_png(), maintype="image", subtype="png", filename="berth photo.png")
    os.makedirs(os.path.join(folder, "Inbox"), exist_ok=True)
    eml = os.path.join(folder, "Inbox", "mooring notice.eml")
    with open(eml, "wb") as f:
        f.write(bytes(m))
    os.utime(eml, (time.time() - 3600,) * 2)
    return eml


def _tree(folder):
    out = {}
    for d, _, fs in os.walk(folder):
        for f in fs:
            p = os.path.join(d, f)
            if not f.endswith(".db") and "-wal" not in f and "-shm" not in f and "Backups" not in p and ".taking-out" not in p:
                out[os.path.relpath(p, folder)] = hashlib.sha256(open(p, "rb").read()).hexdigest()
    return out


def test_a_document_an_emails_arrival_put_in_the_tray_is_erased_by_its_document_id(lanes_db, monkeypatch):
    from arepo import erase
    from arepo.filing import inbox_left
    from arepo.intake import tray
    con = connect(lanes_db)
    move_in(con, who="Andy")
    monkeypatch.setenv("AREPO_DB", lanes_db)
    folder = os.path.dirname(lanes_db)
    eml = _email(folder)
    arrive_inbox(con, who="Hermes")
    waiting = tray(con)["waiting"]
    assert len(waiting) == 2                                               # the email as a PDF, and the picture attached to it
    mail_doc = [d for d in waiting if d.get("file_name", "").lower().endswith("email.pdf")]
    assert len(mail_doc) == 1
    doc_id, other = mail_doc[0]["doc_id"], [d["doc_id"] for d in waiting if d is not mail_doc[0]][0]
    made = [r[0] for r in con.execute("SELECT file_path FROM documents WHERE doc_id = ?", (doc_id,))][0]
    assert os.path.isfile(made) and places(lanes_db, "zqquay") > 0
    before = _tree(folder)
    eml_sha = before["Inbox/mooring notice.eml"]
    other_file = con.execute("SELECT file_path FROM documents WHERE doc_id = ?", (other,)).fetchone()[0]

    hide(con, doc_id)
    p = erase.preview(con, [doc_id])
    assert any(f["what"] == "Arepo's own copy" for f in p["items"][0]["files"])
    assert [o["place"] for o in p["items"][0]["originals"]] == ["Inbox/mooring notice.eml"]
    erase.erase(con, [doc_id], who="Andy", why=WHY, preview_sha256=p["preview_sha256"])
    con.close()
    con = connect(lanes_db)

    assert places(lanes_db, "zqquay") == 0                                  # in no place in the database file's bytes
    assert tables_naming(con, doc_id) == []
    after = _tree(folder)
    assert not os.path.exists(made)                                         # Arepo's own copy of its file is gone
    assert after["Inbox/mooring notice.eml"] == eml_sha                     # the email's own original is untouched
    assert os.path.isfile(other_file) and [d["doc_id"] for d in tray(con)["waiting"]] == [other]      # the other document is untouched
    assert set(before) - set(after) == {os.path.relpath(made, folder)}      # nothing else on disk went
    left = inbox_left(con, look_for_missing=False)
    assert "zqquay" not in json.dumps(left).lower()
    server_said = _sweep(lanes_db, [doc_id, other], {"x": "zqquay"})
    assert not [label for label, text in server_said if "zqquay" in text.lower()]
    _clean(lanes_db)

    # a later run: the same email is known by its fingerprint as one whose document was erased, and is not put in again
    docs = con.execute("SELECT count(*) FROM documents").fetchone()[0]
    again = arrive_inbox(con, who="Hermes")
    assert again["counts"]["documents"] == 0 and con.execute("SELECT count(*) FROM documents").fetchone()[0] == docs
    assert [d["doc_id"] for d in tray(con)["waiting"]] == [other]
    assert places(lanes_db, "zqquay") == 0
    _clean(lanes_db)
    # and a new arrival is numbered after the erased one
    m2 = email.message.EmailMessage()
    m2["From"], m2["Subject"], m2["Date"] = "Someone <s@example.com>", "A different notice", "Wed, 11 Nov 2026 09:15:00 -0800"
    m2.set_content("Entirely different made-up words.")
    with open(os.path.join(folder, "Inbox", "second notice.eml"), "wb") as f:
        f.write(bytes(m2))
    os.utime(os.path.join(folder, "Inbox", "second notice.eml"), (time.time() - 3600,) * 2)
    arrive_inbox(con, who="Hermes")
    new = [d["doc_id"] for d in tray(con)["waiting"] if d["doc_id"] != other]
    assert new and doc_id not in new and int(new[0][3:]) > int(doc_id[3:])


def test_the_emails_original_can_be_erased_with_it_when_named_and_the_check_stays_clean(lanes_db):
    from arepo import erase
    from arepo.intake import tray
    con = connect(lanes_db)
    move_in(con, who="Andy")
    folder = os.path.dirname(lanes_db)
    eml = _email(folder)
    arrive_inbox(con, who="Hermes")
    waiting = tray(con)["waiting"]
    doc_id = [d["doc_id"] for d in waiting if d.get("file_name", "").lower().endswith("email.pdf")][0]
    hide(con, doc_id)
    p = erase.preview(con, [doc_id])
    erase.erase(con, [doc_id], who="Andy", why=WHY, preview_sha256=p["preview_sha256"], and_originals=["Inbox/mooring notice.eml"])
    assert not os.path.exists(eml)
    assert places(lanes_db, "zqquay") == 0
    _clean(lanes_db)
    # the email's fingerprint is still known: the same message put back is not taken in again
    shutil.copy(os.path.join(os.path.dirname(__file__), "..", "tests", "erase_helpers.py"), os.path.join(folder, "noise.txt")) if False else None
    _email(folder)
    docs = con.execute("SELECT count(*) FROM documents").fetchone()[0]
    arrive_inbox(con, who="Hermes")
    assert con.execute("SELECT count(*) FROM documents").fetchone()[0] == docs
    _clean(lanes_db)


# ----------------------------------------------------------------------------------------- interrupted, for a document
@pytest.mark.parametrize("phase", ["held", "deleted", "log written", "committed", "vacuumed"])
def test_a_document_erase_stopped_part_way_is_whole_or_finishable(lanes_db, monkeypatch, phase):
    from arepo import erase
    con = connect(lanes_db)
    move_in(con, who="Andy")
    folder = os.path.dirname(lanes_db)
    doc, stamp, pdf = _taken_in(con, folder)
    pics = [os.path.join(folder, r[0]) for r in con.execute("SELECT file_path FROM renders")]
    hide(con, doc)
    fp = erase.preview(con, [doc])["preview_sha256"]

    class Killed(BaseException):
        pass

    def stop(name):
        if name == phase:
            raise Killed(name)
    monkeypatch.setattr(erase, "_phase", stop)
    with pytest.raises(Killed):
        erase.erase(con, [doc], who="Andy", why=WHY, preview_sha256=fp)
    con.close()
    monkeypatch.setattr(erase, "_phase", lambda n: None)
    con = connect(lanes_db)
    _, blocking, _ = run_check(con)
    assert blocking >= 1 or phase == "vacuumed"
    erase.finish(con)
    con.close()
    _clean(lanes_db)
    con = connect(lanes_db)
    done = con.execute("SELECT count(*) FROM taken_out WHERE change = 'erased'").fetchone()[0]
    if phase in ("held", "deleted", "log written"):
        assert done == 0 and all(os.path.isfile(p) for p in pics) and places(lanes_db, "zxqword") > 0
    else:
        assert done == 1 and not any(os.path.exists(p) for p in pics) and places(lanes_db, "zxqword") == 0
