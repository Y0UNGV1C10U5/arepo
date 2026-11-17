"""R116: 'arepo match-inbox-mail' says which emails waiting in the Inbox the record may already hold in another form (a printout,
an export). It only reads. Made-up data only."""
import csv
import email.message
import os
import subprocess
import sys
import time

import pytest

from arepo.db import connect
from arepo.mailmatch import match_inbox_mail

OLD = time.time() - 3600
SUBJECT = "Quarterly boiler inspection booked"


def _put(folder, rel, data):
    p = os.path.join(folder, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    os.utime(p, (OLD, OLD))
    return p


def _mail(subject, date="Tue, 10 Nov 2026 09:15:00 -0800", sender="Manager <Manager@Example.com>"):
    m = email.message.EmailMessage()
    m["From"], m["To"], m["Subject"] = sender, "Tenant <tenant@example.com>", subject
    if date:
        m["Date"] = date
    m.set_content("Nothing here is real.")
    return bytes(m)


def _doc(con, n, name="a printout.pdf", source=None):
    con.execute("INSERT INTO documents(doc_id, case_id, file_name, file_path, source_location, added_at) VALUES (?,?,?,?,?,?)",
                (f"D{n:04d}", "sample", name, f"/nowhere/{n}-{name}", source, "2026-01-01T00:00:00+00:00"))
    return f"D{n:04d}"


def _page(con, n, doc, name, text, page=1, link="note"):
    """Bank a page of text for a document: linked by the 'intake of' note (default), by the file's name, or by pages.bank_id."""
    if not con.execute("SELECT 1 FROM bank WHERE bank_id = ?", (f"O{n:04d}",)).fetchone():
        con.execute("INSERT INTO bank(bank_id, kind, label, title, text, grade, legacy_ref) VALUES (?, 'ocr_file', ?, ?, '', 'machine-read', ?)",
                    (f"O{n:04d}", name, name, f"intake of {doc}" if link == "note" else None))
    con.execute("INSERT INTO bank(bank_id, kind, label, title, text, parent_id, grade, page_num) VALUES (?, 'ocr_page', ?, ?, ?, ?, 'machine-read', ?)",
                (f"O{n:04d}.{page}", f"{name} p{page}", f"{name} p{page}", text, f"O{n:04d}", page))
    if link == "pages":
        con.execute("INSERT INTO pages(page_id, doc_id, page_num, stamp, bank_id) VALUES (?,?,?,?,?)",
                    (f"PG{n:03d}{page}", doc, page, f"STAMP-{n}-{page}", f"O{n:04d}.{page}"))
    con.commit()


def _folder(db):
    return os.path.dirname(db)


def _grades(res_report_rows):
    return {r["file"]: (r["grade"], r["candidate documents"]) for r in res_report_rows}


def _rows(folder, rel):
    with open(os.path.join(folder, *rel.split("/")), newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _one(db, text_has, subject=SUBJECT, date="Tue, 10 Nov 2026 09:15:00 -0800"):
    """One made-up old printout holding text_has; one email; returns (grade, candidates)."""
    con = connect(db)
    d = _doc(con, 1)
    _page(con, 1, d, "a printout.pdf", text_has, link="name")
    _put(_folder(db), "Inbox/one.eml", _mail(subject, date))
    res = match_inbox_mail(con)
    row = _rows(_folder(db), res["report"])[0]
    return row["grade"], row["candidate documents"], res


def test_subject_and_day_in_old_text_is_strong_and_names_the_document(lanes_db):
    g, cand, res = _one(lanes_db, f"Printed page.\nSubject:  {SUBJECT.upper()}\nSent: 2026-11-10 09:15")
    assert (g, cand) == ("strong", "D0001")
    assert res["counts"]["strong"] == 1 and res["counts"]["emails"] == 1


@pytest.mark.parametrize("day", ["2026-11-10", "10 November 2026", "November 10, 2026", "10 Nov 2026", "Nov 10, 2026", "10/11/2026",
                                 "11/10/2026", "10.11.2026", "11/10/2026", "10 nov 2026"])
def test_every_accepted_way_of_writing_the_day(lanes_db, day):
    assert _one(lanes_db, f"Re: {SUBJECT}  sent {day} by post")[:2] == ("strong", "D0001")


@pytest.mark.parametrize("day", ["2026-11-9", "9 November 2026", "9/11/2026", "11/9/2026", "9.11.2026", "2026-11-11", "11 Nov 2026"])
def test_a_day_either_side_is_still_strong(lanes_db, day):
    assert _one(lanes_db, f"{SUBJECT} printed {day}")[0] == "strong"


def test_no_leading_zero_forms(lanes_db):
    assert _one(lanes_db, f"{SUBJECT} 5/3/2026", date="Thu, 05 Mar 2026 10:00:00 +0000")[0] == "strong"
    assert _one_again(lanes_db)


def _one_again(db):
    con = connect(db)
    for n, form in enumerate(["2026-3-5", "5.3.2026", "05.03.2026"], start=10):
        d = _doc(con, n)
        _page(con, n, d, f"p{n}.pdf", f"{SUBJECT} {form}")
    res = match_inbox_mail(con, report=False)
    return res["counts"]["strong"] == 1


def test_a_day_two_off_or_another_month_is_weak(lanes_db):
    assert _one(lanes_db, f"{SUBJECT} 2026-12-10")[:2] == ("weak", "D0001")


def test_a_day_two_days_off_is_weak(lanes_db):
    assert _one(lanes_db, f"{SUBJECT} 2026-11-12")[0] == "weak"


def test_a_digit_run_is_not_a_day(lanes_db):
    assert _one(lanes_db, f"{SUBJECT} ref 12026-11-100")[0] == "weak"


def test_re_and_fwd_prefixes_are_taken_off(lanes_db):
    assert _one(lanes_db, f"{SUBJECT} 2026-11-10", subject=f"Re: RE: Fwd: FW: Fw:   {SUBJECT}")[:2] == ("strong", "D0001")


def test_nothing_found_is_none(lanes_db):
    g, cand, res = _one(lanes_db, "Something else altogether. 2026-11-10")
    assert (g, cand) == ("none", "") and res["counts"]["none"] == 1


def test_a_short_subject_is_none_and_counted(lanes_db):
    g, cand, res = _one(lanes_db, "Hi there. Hi. 2026-11-10", subject="Re: Hi")
    assert (g, cand) == ("none", "")
    assert res["counts"]["subject_too_short"] == 1 and res["counts"]["none"] == 1


def test_an_empty_subject_is_none_and_counted(lanes_db):
    g, cand, res = _one(lanes_db, "text 2026-11-10", subject="")
    assert g == "none" and res["counts"]["subject_too_short"] == 1


def test_found_only_in_correspondence(lanes_db):
    con = connect(lanes_db)
    con.execute("INSERT INTO correspondence(corr_id, date_text, channel, parties, content) VALUES ('C900', '10 Nov 2026', 'email', 'A to B', ?)",
                (f"Email about: {SUBJECT}",))
    con.commit()
    _put(_folder(lanes_db), "Inbox/c.eml", _mail(SUBJECT))
    res = match_inbox_mail(con)
    row = _rows(_folder(lanes_db), res["report"])[0]
    assert row["grade"] == "strong" and row["candidate documents"] == "C900"


def test_found_only_in_name_and_source_location(lanes_db):
    con = connect(lanes_db)
    _doc(con, 2, name=f"{SUBJECT}.pdf", source="printed from the old mail program on 10/11/2026")
    _doc(con, 3, name="2026-11-10 export.pdf", source=f"export of the mail: {SUBJECT}")
    con.commit()
    _put(_folder(lanes_db), "Inbox/s.eml", _mail(SUBJECT))
    row = _rows(_folder(lanes_db), match_inbox_mail(con)["report"])[0]
    assert row["grade"] == "strong" and row["candidate documents"].split() == ["D0002", "D0003"]


def test_day_and_subject_must_be_for_the_same_document(lanes_db):
    con = connect(lanes_db)
    a, b = _doc(con, 1), _doc(con, 2)
    _page(con, 1, a, "a.pdf", f"{SUBJECT}")
    _page(con, 2, b, "b.pdf", "nothing but 2026-11-10")
    _put(_folder(lanes_db), "Inbox/x.eml", _mail(SUBJECT))
    row = _rows(_folder(lanes_db), match_inbox_mail(con)["report"])[0]
    assert (row["grade"], row["candidate documents"]) == ("weak", "D0001")


def test_pages_of_one_file_are_read_together(lanes_db):
    con = connect(lanes_db)
    a = _doc(con, 1)
    _page(con, 1, a, "a.pdf", SUBJECT, 1)
    _page(con, 1, a, "a.pdf", "dated 10 November 2026", 2)
    _put(_folder(lanes_db), "Inbox/x.eml", _mail(SUBJECT))
    assert _rows(_folder(lanes_db), match_inbox_mail(con)["report"])[0]["grade"] == "strong"


def test_at_most_ten_candidates_strongest_first(lanes_db):
    con = connect(lanes_db)
    for n in range(1, 16):
        d = _doc(con, n)
        _page(con, n, d, f"f{n}.pdf", SUBJECT + (" 2026-11-10" if n > 12 else ""))
    _put(_folder(lanes_db), "Inbox/x.eml", _mail(SUBJECT))
    row = _rows(_folder(lanes_db), match_inbox_mail(con)["report"])[0]
    c = row["candidate documents"].split()
    assert len(c) == 10 and c[:3] == ["D0013", "D0014", "D0015"] and row["grade"] == "strong"


def test_an_unreadable_email_is_graded_and_the_rest_run(lanes_db):
    con = connect(lanes_db)
    d = _doc(con, 1)
    _page(con, 1, d, "a.pdf", f"{SUBJECT} 2026-11-10")
    f = _folder(lanes_db)
    _put(f, "Inbox/a bad.eml", bytes(range(256)) * 4)
    _put(f, "Inbox/empty.eml", b"")
    _put(f, "Inbox/good.eml", _mail(SUBJECT))
    res = match_inbox_mail(con)
    g = _grades(_rows(f, res["report"]))
    assert g["Inbox/a bad.eml"][0] == "unreadable" and g["Inbox/empty.eml"][0] == "unreadable" and g["Inbox/good.eml"][0] == "strong"
    assert res["counts"]["unreadable"] == 2 and res["counts"]["emails"] == 3


def test_emails_in_folders_are_left_alone_unless_asked(lanes_db):
    con = connect(lanes_db)
    f = _folder(lanes_db)
    _put(f, "Inbox/top.eml", _mail(SUBJECT))
    _put(f, "Inbox/My sorted/in.eml", _mail(SUBJECT))
    _put(f, "Inbox/My sorted/deeper/in2.eml", _mail(SUBJECT))
    _put(f, "Inbox/note.txt", "not an email")
    res = match_inbox_mail(con, report=False)
    assert res["counts"]["emails"] == 1 and res["counts"]["in_folders_left_alone"] == 2 and res["report"] is None
    res = match_inbox_mail(con, folders=True)
    assert res["counts"]["emails"] == 3 and res["counts"]["in_folders_left_alone"] == 0
    assert [r["file"] for r in _rows(f, res["report"])] == sorted(["Inbox/top.eml", "Inbox/My sorted/in.eml", "Inbox/My sorted/deeper/in2.eml"])


def test_a_delivery_folder_is_never_looked_at(lanes_db, tmp_path):
    from arepo.receive import receive
    f = _folder(lanes_db)
    _put(str(tmp_path / "deliv"), "m.eml", _mail(SUBJECT))
    receive(lanes_db, str(tmp_path / "deliv"), f, batch="MADE-UP", keep_in="Inbox/MADE-UP", who="test")
    res = match_inbox_mail(connect(lanes_db), folders=True)
    assert res["counts"]["emails"] == 0


def test_an_email_already_in_the_record_is_not_looked_at(lanes_db):
    con = connect(lanes_db)
    f = _folder(lanes_db)
    p = _put(f, "Inbox/known.eml", _mail(SUBJECT))
    con.execute("INSERT INTO documents(doc_id, case_id, file_name, file_path, held_at, added_at) VALUES ('D0900','sample','known.eml',?,?,'2026-01-01T00:00:00+00:00')",
                (p, p))
    con.commit()
    assert match_inbox_mail(con)["counts"]["emails"] == 0


def test_a_document_this_arrival_made_is_left_out(lanes_db):
    import json
    con = connect(lanes_db)
    d = _doc(con, 1)
    _page(con, 1, d, "a.pdf", f"{SUBJECT} 2026-11-10")
    _put(_folder(lanes_db), "Inbox/x.eml", _mail(SUBJECT))
    from arepo.db import audit
    audit(con, "t", "arrive", d, {"original": "Inbox/x.eml", "in_tray": [d]})
    con.commit()
    row = _rows(_folder(lanes_db), match_inbox_mail(con)["report"])[0]
    assert row["grade"] == "none"


def test_nothing_is_changed_and_the_report_is_new(lanes_db):
    con = connect(lanes_db)
    d = _doc(con, 1)
    _page(con, 1, d, "a.pdf", f"{SUBJECT} 2026-11-10")
    f = _folder(lanes_db)
    _put(f, "Inbox/x.eml", _mail(SUBJECT))
    _put(f, "Inbox/y.eml", _mail("Something else entirely here"))
    con.close()
    con = connect(lanes_db)

    def snap():
        out = {}
        for dp, _, fs in os.walk(f):
            for n in fs:
                if n.startswith("lanes.db"):
                    continue
                p = os.path.join(dp, n)
                out[p] = (os.path.getsize(p), os.stat(p).st_mtime_ns, open(p, "rb").read())
        return out
    before, db_before = snap(), open(lanes_db, "rb").read()
    res = match_inbox_mail(con)
    assert open(lanes_db, "rb").read() == db_before
    after = snap()
    new = set(after) - set(before)
    assert len(new) == 1 and next(iter(new)).startswith(os.path.join(f, "Outputs", "match-inbox-mail "))
    assert all(after[p] == before[p] for p in before)
    rows = _rows(f, res["report"])
    with open(os.path.join(f, *res["report"].split("/")), newline="", encoding="utf-8") as fh:
        assert next(csv.reader(fh)) == ["file", "grade", "candidate documents"]
    assert [(r["file"], r["grade"]) for r in rows] == [("Inbox/x.eml", "strong"), ("Inbox/y.eml", "none")]
    assert res["report"].startswith("Outputs/match-inbox-mail ") and res["report"].endswith(".csv")
    res2 = match_inbox_mail(con)                       # the same minute: a second report beside it, never over it
    assert res2["report"] != res["report"] and open(os.path.join(f, *res["report"].split("/")), "rb").read()


def test_counts_and_message_hold_no_names(lanes_db):
    con = connect(lanes_db)
    f = _folder(lanes_db)
    _put(f, "Inbox/secret-name.eml", _mail("Zebra crossing grievance", sender="Zed <zed@elsewhere.test>"))
    res = match_inbox_mail(con)
    blob = repr(res["counts"]) + res["message"]
    for bad in ("secret-name", "Zebra", "zed@", "elsewhere", "Inbox/"):
        assert bad not in blob
    assert set(res["counts"]) == {"emails", "strong", "weak", "none", "unreadable", "subject_too_short", "in_folders_left_alone"}
    assert res["message"].count(".") == 1 and "1" in res["message"]


def test_300_emails_against_2000_text_rows_is_quick(lanes_db):
    con = connect(lanes_db)
    f = _folder(lanes_db)
    for n in range(400):
        d = _doc(con, n + 1, name=f"scan {n}.pdf")
        for p in range(1, 6):
            _page(con, n + 1, d, f"scan {n}.pdf", f"Made-up page {p} of scan {n}. " + "lorem ipsum dolor sit amet " * 60 +
                  (f"Topic number {n} gets discussed 2026-11-{1 + n % 28:02d}" if p == 3 else ""), p)
    for n in range(300):
        _put(f, f"Inbox/m{n:03d}.eml", _mail(f"Topic number {n} gets discussed", date=f"Tue, {1 + n % 28} Nov 2026 09:15:00 +0000"))
    t0 = time.perf_counter()
    res = match_inbox_mail(con)
    took = time.perf_counter() - t0
    assert took < 20, took
    assert res["counts"]["emails"] == 300 and res["counts"]["strong"] >= 290


def test_the_command_exits_0_and_prints_counts(lanes_db):
    con = connect(lanes_db)
    _put(_folder(lanes_db), "Inbox/x.eml", _mail(SUBJECT))
    con.close()
    r = subprocess.run([sys.executable, "-m", "arepo.cli", "match-inbox-mail", "--db", lanes_db], capture_output=True, text=True,
                       env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert r.returncode == 0, r.stderr
    assert "1 email" in r.stdout and "Outputs/match-inbox-mail " in r.stdout and "x.eml" not in r.stdout
    r = subprocess.run([sys.executable, "-m", "arepo.cli", "match-inbox-mail", "--db", lanes_db, "--no-report"], capture_output=True, text=True,
                       env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert r.returncode == 0 and "Outputs/" not in r.stdout


def test_text_is_tied_to_its_document_through_pages_too(lanes_db):
    con = connect(lanes_db)
    d = _doc(con, 1, name="one name.pdf")
    _page(con, 1, d, "a different label.pdf", f"{SUBJECT} 2026-11-10", link="pages")
    _put(_folder(lanes_db), "Inbox/x.eml", _mail(SUBJECT))
    row = _rows(_folder(lanes_db), match_inbox_mail(con)["report"])[0]
    assert (row["grade"], row["candidate documents"]) == ("strong", "D0001")
