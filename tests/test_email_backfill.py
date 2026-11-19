"""R119 part 4: the backfill (DESIGN sections 11, 12, 13). Made-up data only: every email comes from tests/email_world.py.

The world here is built the way an arrival leaves a record: the email's own file kept in the Inbox, a page for it in the tray
(a made-up PDF, not a real mail page), and one 'arrive' log line that names them both. One test uses the real `arrive`.
"""
import hashlib
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import email_world as ew                      # noqa: E402
from arepo import emailbackfill as bf          # noqa: E402
from arepo.db import audit, connect, now, sha256_file      # noqa: E402
from arepo.intake import add_document          # noqa: E402

FOLDER = "Inbox/2026-11-19 arrivals"


def _pdf(path, text):
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(path)
    c.drawString(72, 700, text)
    c.save()


class World:
    """A made-up case folder and record, with emails put in the way an arrival puts them."""

    def __init__(self, tmp_path):
        self.root = os.path.realpath(str(tmp_path / "case"))
        os.makedirs(os.path.join(self.root, *FOLDER.split("/")))
        self.db = os.path.join(self.root, "case.db")
        self.con = connect(self.db, create=True)
        self.con.execute("INSERT INTO cases(case_id, title, stamp_prefix, created_at) VALUES ('c', 'Made up', 'MU', ?)", (now(),))
        self.con.commit()
        self.n = 0
        self.eml = {}            # doc id of an email page -> the eml's path relative to the case folder

    def _write(self, rel, data):
        p = os.path.join(self.root, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def email(self, raw=None, *, state="in record", attachment=False, who="Hermes", name=None):
        """Put one email in the record; returns its page's document id."""
        self.n += 1
        raw = raw if raw is not None else ew.ordinary(self.n)
        name = name or f"mail{self.n}"
        eml_rel = f"{FOLDER}/{name}.eml"
        self._write(eml_rel, raw)
        sha = hashlib.sha256(raw).hexdigest()
        page_rel = f"{FOLDER}/{name} email.pdf"
        page = os.path.join(self.root, *page_rel.split("/"))
        _pdf(page, f"made-up page {self.n}")
        made = [{"file": page_rel, "sha256": sha256_file(page), "made_by": "test", "from_file": eml_rel, "from_sha256": sha}]
        in_tray = []
        self.con.execute("BEGIN IMMEDIATE")
        res = add_document(self.con, page, who=who, source="made up", commit=False)
        in_tray.append(res["doc_id"])
        if attachment:
            att_rel = f"{FOLDER}/{name} attachment notes.pdf"
            att = os.path.join(self.root, *att_rel.split("/"))
            _pdf(att, f"made-up attachment {self.n}")
            in_tray.append(add_document(self.con, att, who=who, source="made up", commit=False)["doc_id"])
            made.append({"file": att_rel, "sha256": sha256_file(att), "made_by": "test", "from_file": att_rel, "from_sha256": sha256_file(att)})
        audit(self.con, who, "arrive", in_tray[0], {"original": eml_rel, "sha256": sha, "made": made, "in_tray": in_tray, "not_taken": [],
                                                    "message_id": f"<m{self.n}@example.org>", "content_sha256": "c" * 64})
        if state == "in record":
            from arepo.prints import vouch
            for d in in_tray:
                self.con.execute("UPDATE documents SET status = 'in record' WHERE doc_id = ?", (d,))
            vouch(self.con, [("document", d) for d in in_tray], who, "test-setup")
        self.con.commit()
        self.eml[in_tray[0]] = eml_rel
        self.attachments = in_tray[1:]
        return in_tray[0]

    def second_copy(self, of_doc):
        """What the arrival writes for the same message coming again: a line that names the first, and no document."""
        rel = f"{FOLDER}/copy{self.n}.eml"
        self.n += 1
        self.con.execute("BEGIN IMMEDIATE")
        audit(self.con, "Hermes", "arrive", None, {"original": rel, "sha256": "d" * 64, "same_as": self.eml[of_doc], "copy_of": [of_doc],
                                                   "why": "the same message", "made": [], "in_tray": [], "not_taken": []})
        self.con.commit()

    def path(self, doc):
        return os.path.join(self.root, *self.eml[doc].split("/"))

    def lines(self, action="email-headers"):
        return [(r["seq"], r["object_id"], r["actor"], json.loads(r["detail_json"]))
                for r in self.con.execute("SELECT * FROM audit WHERE action = ? ORDER BY seq", (action,))]

    def file_bytes(self):
        out = {}
        for suffix in ("", "-wal", "-shm", "-journal"):
            if os.path.exists(self.db + suffix):
                with open(self.db + suffix, "rb") as f:
                    out[suffix] = f.read()
        return out

    def all_rows(self, skip=("audit",)):
        """Every row of every table (but the log and, by name, what is given), as plain lists, so two moments can be compared."""
        out = {}
        for (t,) in self.con.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
                                     "AND name NOT LIKE 'search_index_%' ORDER BY name").fetchall():
            if t in skip:
                continue
            out[t] = sorted((tuple(r) for r in self.con.execute(f"SELECT * FROM {t}")), key=repr)
        return out


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def _mixed(w):
    """One of every kind of document the backfill meets. Returns {name: doc id}."""
    d = {}
    d["good1"] = w.email()
    d["good2"] = w.email(attachment=True)
    d["attachment"] = w.attachments[0]
    d["hidden"] = w.email()
    d["tray"] = w.email(state="received")
    d["missing"] = w.email()
    d["changed"] = w.email()
    d["refused"] = w.email(b"\x00\x01\x02 not an email at all \xff\xfe")
    d["good3"] = w.email()
    w.second_copy(d["good1"])
    from erase_helpers import hide
    hide(w.con, d["hidden"])
    os.remove(w.path(d["missing"]))
    with open(w.path(d["changed"]), "ab") as f:
        f.write(b"\r\nchanged after arrival\r\n")
    return d


# --------------------------------------------------------------------------------------------- the planner and the preview
def test_the_preview_writes_nothing_at_all(world):
    _mixed(world)
    before, rows = world.file_bytes(), world.all_rows(skip=())
    log_before = world.con.execute("SELECT count(*) FROM audit").fetchone()[0]
    out = bf.preview(world.con)
    assert out["would_record"] == 3, out                      # it saw the work it would do ...
    assert world.file_bytes() == before                         # ... and the record file is byte for byte what it was
    assert world.all_rows(skip=()) == rows
    assert world.con.execute("SELECT count(*) FROM audit").fetchone()[0] == log_before
    assert world.lines() == [] and world.lines("email-headers-backfill") == []
    assert not world.con.in_transaction


def test_the_preview_cannot_write_even_by_mistake(world, monkeypatch):
    """The preview sets the connection read-only while it works, so a stray write would raise, and puts it back as it was."""
    world.email()
    real = bf._plan
    tried = []

    def writes(con, **kw):
        for item in real(con, **kw):
            try:
                con.execute("INSERT INTO audit(at, actor, action, detail_json, prev_hash, hash) VALUES ('x','x','x','{}','x','x')")
                tried.append("wrote")
            except Exception as e:                         # noqa: BLE001
                tried.append(type(e).__name__)
            yield item

    monkeypatch.setattr(bf, "_plan", writes)
    bf.preview(world.con)
    assert tried == ["OperationalError"]
    assert world.con.execute("PRAGMA query_only").fetchone()[0] == 0


def test_the_preview_counts_each_reason_it_skips(world):
    d = _mixed(world)
    out = bf.preview(world.con)
    assert out["mode"] == "preview"
    assert out["skipped"] == {"copy": 1, "not_email_page": 1, "document_gone": 0, "out_of_view": 1, "in_tray": 1,
                              "original_not_logged": 0, "file_missing": 1, "file_changed": 1, "file_refused": 1}, out["skipped"]
    assert out["would_record"] == 3 and out["already_have_line"] == 0 and out["replacing"] == 0
    assert out["refused_by"] == {"no_headers": 1}
    # every email page is counted once: recorded, already done, or skipped for one reason
    skipped_pages = sum(n for r, n in out["skipped"].items() if r not in ("copy", "not_email_page"))
    assert out["emails_considered"] == out["would_record"] + out["already_have_line"] + skipped_pages == 8
    assert out["arrivals_seen"] == 9 and out["documents_seen"] == 9
    assert out["ids"]["out_of_view"] == [d["hidden"]] and out["ids"]["in_tray"] == [d["tray"]]
    assert out["ids"]["file_missing"] == [d["missing"]] and out["ids"]["file_changed"] == [d["changed"]]
    assert out["ids"]["not_email_page"] == [d["attachment"]] and out["ids"]["file_refused"] == [d["refused"]]
    assert out["ids"]["would_record"] == [d["good1"], d["good2"], d["good3"]]


def test_a_changed_original_is_never_read(world, monkeypatch):
    """The fingerprint is checked on the very bytes that would be read; a file that no longer matches goes to the reader never."""
    d = world.email()
    with open(world.path(d), "ab") as f:
        f.write(b"X-Added-Later: yes\r\n")
    from arepo import emailheaders
    called = []
    monkeypatch.setattr(emailheaders, "build_line", lambda *a, **kw: called.append(1))
    monkeypatch.setattr(bf, "build_line", lambda *a, **kw: called.append(1), raising=False)
    out = bf.preview(world.con)
    assert out["skipped"]["file_changed"] == 1 and out["would_record"] == 0
    assert called == []


def test_a_second_copy_gets_no_line(world):
    a = world.email()
    world.second_copy(a)
    out = bf.preview(world.con)
    assert out["skipped"]["copy"] == 1 and out["would_record"] == 1


def test_an_email_filed_away_is_found_where_filing_put_it(world):
    d = world.email()
    old = world.eml[d]
    new = "Filed/letters/2026-11-19 made up.eml"
    dest = os.path.join(world.root, *new.split("/"))
    os.makedirs(os.path.dirname(dest))
    os.rename(world.path(d), dest)
    world.con.execute("BEGIN IMMEDIATE")
    audit(world.con, "Hermes", "file-away", d, {"companions": [{"from": old, "to": new}]})
    world.con.commit()
    out = bf.preview(world.con)
    assert out["would_record"] == 1 and out["skipped"]["file_missing"] == 0


def test_an_email_whose_page_was_erased_is_passed_over(world):
    from erase_helpers import erase_now
    a = world.email(attachment=True)
    att = world.attachments[0]
    b = world.email()
    erase_now(world.con, [a])
    out = bf.preview(world.con)
    assert out["would_record"] == 1 and out["ids"]["would_record"] == [b]
    assert a not in sum(out["ids"].values(), [])
    assert out["skipped"]["original_not_logged"] == 1 and out["ids"]["original_not_logged"] == [att]


def test_the_preview_says_what_a_run_would_cost_in_counts_only(world):
    world.email(ew.ordinary(1, hops=4))
    world.email(ew.make_email([("From", "x@example.org"), ("Date", ew.EXAMPLE_DATE)]))          # no Message-ID, no sender checks
    world.email(ew.ordinary(2, refs=range(100, 400)))                                            # a long References: cut
    world.email(ew.ordinary(1))                                                                  # the same Message-ID as the first
    out = bf.preview(world.con)
    x = out["extras"]
    assert out["would_record"] == 4
    assert x["no_message_id"] == 1 and x["same_message_id_as_another"] == 2 and x["with_sender_checks"] == 3
    assert x["cut_by_a_cap"] == 1 and x["bytes_to_add"] > 4 * 400 and x["bytes_read"] > 0
    assert isinstance(x["estimate_seconds"], float)
    assert set(x) == {"no_message_id", "same_message_id_as_another", "with_sender_checks", "cut_by_a_cap", "bytes_to_add", "bytes_read",
                      "estimate_seconds"}


@pytest.mark.parametrize("batch", [1, 2, 3, 1000])
def test_the_batch_size_changes_nothing_about_the_answer(world, batch):
    _mixed(world)
    whole = bf.preview(world.con, batch_size=1000)
    again = bf.preview(world.con, batch_size=batch)
    for key in ("would_record", "skipped", "refused_by", "emails_considered", "ids", "arrivals_seen", "done", "next_after_seq"):
        assert again[key] == whole[key], key
    assert again["done"] is True and whole["would_record"] == 3


def test_stop_after_n_stops_the_preview_after_n_emails_and_says_where(world):
    d = [world.email() for _ in range(5)]
    out = bf.preview(world.con, stop_after=2)
    assert out["would_record"] == 2 and out["ids"]["would_record"] == d[:2]
    assert out["stopped"] == "limit" and out["done"] is False
    rest = bf.preview(world.con, after_seq=out["next_after_seq"])
    assert rest["ids"]["would_record"] == d[2:] and rest["done"] is True


def test_settings_that_make_no_sense_are_refused_before_anything_is_read(world):
    world.email()
    for bad in ({"batch_size": 0}, {"batch_size": -3}, {"stop_after": 0}, {"stop_after": -1}, {"after_seq": -1}, {"batch_size": True}):
        with pytest.raises(ValueError):
            bf.preview(world.con, **bad)
