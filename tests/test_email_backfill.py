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
                              "original_not_logged": 0, "file_missing": 1, "file_changed": 1, "file_refused": 1,
                              "header_removed": 0}, out["skipped"]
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


# ================================================================================================================== the run
WHO = "backfill-run-test"


def _fake_index(con, doc_id, line):
    """Stands in for the integration part's search entry: one row in search_index, in the email's own transaction."""
    assert con.in_transaction                                  # it is called inside the email's transaction, never outside
    con.execute("INSERT INTO search_index(kind, object_id, title, text) VALUES ('email', ?, ?, ?)",
                (doc_id, f"Email headers of {doc_id}", " ".join(h.get("by") or "" for h in line["hops"])))


def _emails(con):
    return con.execute("SELECT object_id FROM search_index WHERE kind = 'email' ORDER BY object_id").fetchall()


def test_the_preview_and_the_run_use_the_same_planner(world, monkeypatch):
    world.email()
    seen = []
    real = bf._plan

    def spy(*a, **kw):
        seen.append("plan")
        return real(*a, **kw)

    monkeypatch.setattr(bf, "_plan", spy)
    bf.preview(world.con)
    assert seen == ["plan"]
    bf.run(world.con, who=WHO)
    assert seen == ["plan", "plan"]


def test_the_runs_counts_equal_the_previews_for_every_reason(world):
    _mixed(world)
    pre = bf.preview(world.con)
    out = bf.run(world.con, who=WHO)
    assert out["mode"] == "run" and out["recorded"] == pre["would_record"] == 3
    for key in ("skipped", "refused_by", "emails_considered", "arrivals_seen", "documents_seen", "already_have_line", "replacing",
                "failed", "done", "next_after_seq", "stopped"):
        assert out[key] == pre[key], key
    ids = dict(out["ids"])
    assert ids.pop("recorded") == pre["ids"]["would_record"]
    assert ids == {k: v for k, v in pre["ids"].items() if k != "would_record"}


def test_the_run_writes_one_line_per_email_with_the_actor_it_was_given(world):
    d = _mixed(world)
    out = bf.run(world.con, who=WHO)
    lines = world.lines()
    assert [l[1] for l in lines] == [d["good1"], d["good2"], d["good3"]] == out["ids"]["recorded"]
    assert {l[2] for l in lines} == {WHO}                                       # every line carries the actor, so it can be found later
    assert {l[3]["source"] for l in lines} == {"backfill"}
    for _, doc, _, line in lines:
        assert line == ew.line_of(open(world.path(doc), "rb").read(), source="backfill")
    found = world.con.execute("SELECT object_id FROM audit WHERE actor = ? AND action = 'email-headers' ORDER BY seq", (WHO,)).fetchall()
    assert [r[0] for r in found] == out["ids"]["recorded"]


def test_a_run_that_did_something_leaves_one_summary_line_of_counts_only(world):
    d = _mixed(world)
    bf.run(world.con, who=WHO)
    rows = world.lines("email-headers-backfill")
    assert len(rows) == 1 and rows[0][1] is None and rows[0][2] == WHO
    body = rows[0][3]
    assert body["recorded"] == 3 and body["skipped"]["file_missing"] == 1 and body["failed"] == 0
    flat = json.dumps(body)
    assert not any(doc in flat for doc in d.values())                          # counts only: no ids, so erase has nothing to blank
    assert all(isinstance(v, (int, str, type(None), dict)) for v in body.values())


def test_running_it_again_adds_nothing_at_all(world):
    _mixed(world)
    bf.run(world.con, who=WHO, index=_fake_index)
    log, rows = world.con.execute("SELECT seq, hash FROM audit ORDER BY seq").fetchall(), world.all_rows(skip=())
    again = bf.run(world.con, who=WHO, index=_fake_index)
    assert again["recorded"] == 0 and again["already_have_line"] == 3 and again["failed"] == 0 and again["done"] is True
    assert [tuple(r) for r in world.con.execute("SELECT seq, hash FROM audit ORDER BY seq")] == [tuple(r) for r in log]   # not one log line
    assert world.all_rows(skip=()) == rows
    assert bf.preview(world.con)["would_record"] == 0


def test_a_line_that_equals_the_new_one_by_fingerprint_is_not_written_again_whoever_wrote_it(world):
    """An arrival's line (source 'intake') for the same file has the same fingerprint as the backfill's: nothing to add."""
    d = world.email()
    raw = open(world.path(d), "rb").read()
    world.con.execute("BEGIN IMMEDIATE")
    audit(world.con, "Hermes", "email-headers", d, ew.line_of(raw, source="intake"))
    world.con.commit()
    out = bf.run(world.con, who=WHO)
    assert out["recorded"] == 0 and out["already_have_line"] == 1
    assert len(world.lines()) == 1 and world.lines()[0][3]["source"] == "intake"


def test_a_latest_line_that_differs_is_replaced_by_a_new_one_and_the_old_one_stays(world):
    d = world.email()
    old = ew.line_of(ew.ordinary(99), source="intake")                          # a line for other bytes: as an older parser's would be
    world.con.execute("BEGIN IMMEDIATE")
    audit(world.con, "Hermes", "email-headers", d, old)
    world.con.commit()
    out = bf.run(world.con, who=WHO)
    assert out["recorded"] == 1 and out["replacing"] == 1
    lines = world.lines()
    assert len(lines) == 2 and lines[0][3] == old and lines[1][3]["eml_sha256"] == hashlib.sha256(open(world.path(d), "rb").read()).hexdigest()
    assert bf.run(world.con, who=WHO)["recorded"] == 0                          # and now the latest equals what would be written


def test_the_backfills_line_equals_what_an_arrival_would_write_for_the_same_file(world):
    d = world.email(ew.ordinary(7, answers=3, refs=(1, 2, 3)))
    bf.run(world.con, who=WHO)
    raw = open(world.path(d), "rb").read()
    mine, theirs = world.lines()[0][3], ew.line_of(raw, source="intake")
    assert mine["sha256"] == theirs["sha256"] and mine["source"] != theirs["source"]
    assert {k: v for k, v in mine.items() if k != "source"} == {k: v for k, v in theirs.items() if k != "source"}


@pytest.mark.parametrize("phase", ["after_audit", "before_commit"])
def test_one_email_is_all_or_none_and_the_ones_before_it_stay(world, monkeypatch, phase):
    docs = [world.email() for _ in range(5)]
    third = docs[2]

    def fail_midway(name, doc_id):
        if name == phase and doc_id == third:
            raise RuntimeError("forced failure midway through one email")

    monkeypatch.setattr(bf, "_phase", fail_midway)
    out = bf.run(world.con, who=WHO, index=_fake_index)
    assert out["failed"] == 1 and out["recorded"] == 4 and out["ids"]["failed"] == [third]
    assert [l[1] for l in world.lines()] == [docs[0], docs[1], docs[3], docs[4]]            # the third got nothing ...
    assert [r[0] for r in _emails(world.con)] == sorted([docs[0], docs[1], docs[3], docs[4]])   # ... not its search entry either
    assert not world.con.in_transaction
    from arepo.db import verify_audit
    assert verify_audit(world.con)[1] is None                                         # the log's chain still proves
    monkeypatch.setattr(bf, "_phase", lambda *a: None)
    again = bf.run(world.con, who=WHO, index=_fake_index)                               # a re-run finishes only the one that failed
    assert again["recorded"] == 1 and again["ids"]["recorded"] == [third] and len(world.lines()) == 5


def test_a_failure_in_the_search_entry_leaves_no_line_either(world):
    d = world.email()

    def broken(con, doc_id, line):
        con.execute("INSERT INTO search_index(kind, object_id, title, text) VALUES ('email', ?, 't', 'x')", (doc_id,))
        raise RuntimeError("the search entry failed")

    out = bf.run(world.con, who=WHO, index=broken)
    assert out["failed"] == 1 and out["recorded"] == 0 and world.lines() == [] and _emails(world.con) == []


def test_a_run_stopped_hard_after_7_of_20_leaves_7_whole_and_a_rerun_finishes_13(world, monkeypatch):
    docs = [world.email() for _ in range(20)]
    count = []

    def killed(name, doc_id):
        if name == "before_commit":
            count.append(doc_id)
            if len(count) == 8:                         # the 8th email is the one cut off
                raise KeyboardInterrupt

    monkeypatch.setattr(bf, "_phase", killed)
    with pytest.raises(KeyboardInterrupt):
        bf.run(world.con, who=WHO, index=_fake_index)
    assert not world.con.in_transaction
    assert [l[1] for l in world.lines()] == docs[:7] and len(_emails(world.con)) == 7
    monkeypatch.setattr(bf, "_phase", lambda *a: None)
    out = bf.run(world.con, who=WHO, index=_fake_index)
    assert out["recorded"] == 13 and out["already_have_line"] == 7 and len(world.lines()) == 20


def test_three_failures_in_a_row_stop_the_run_and_nothing_is_half_done(world, monkeypatch):
    docs = [world.email() for _ in range(6)]
    monkeypatch.setattr(bf, "_phase", lambda name, doc: (_ for _ in ()).throw(RuntimeError("x")) if name == "after_audit" and doc in docs[1:5] else None)
    out = bf.run(world.con, who=WHO)
    assert out["stopped"] == "failures" and out["done"] is False and out["failed"] == 3 and out["recorded"] == 1
    assert [l[1] for l in world.lines()] == [docs[0]]
    assert out["next_after_seq"] < world.con.execute("SELECT seq FROM audit WHERE object_id = ? AND action = 'arrive'", (docs[1],)).fetchone()[0] + 1


def test_a_failure_then_a_success_does_not_count_toward_the_three_in_a_row(world, monkeypatch):
    docs = [world.email() for _ in range(6)]
    bad = {docs[0], docs[2], docs[4]}
    monkeypatch.setattr(bf, "_phase", lambda name, doc: (_ for _ in ()).throw(RuntimeError("x")) if name == "after_audit" and doc in bad else None)
    out = bf.run(world.con, who=WHO)
    assert out["stopped"] is None and out["failed"] == 3 and out["recorded"] == 3


def test_stop_after_n_and_the_run_is_resumable_from_where_it_stopped(world):
    docs = [world.email() for _ in range(7)]
    first = bf.run(world.con, who=WHO, stop_after=3, batch_size=2)
    assert first["recorded"] == 3 and first["stopped"] == "limit" and first["done"] is False
    assert [l[1] for l in world.lines()] == docs[:3]
    second = bf.run(world.con, who=WHO, stop_after=3, after_seq=first["next_after_seq"], batch_size=2)
    assert second["recorded"] == 3 and second["ids"]["recorded"] == docs[3:6] and second["already_have_line"] == 0
    third = bf.run(world.con, who=WHO, after_seq=second["next_after_seq"])
    assert third["recorded"] == 1 and third["done"] is True
    plain = bf.run(world.con, who=WHO)                                                 # and without the cursor too: still nothing to add
    assert plain["recorded"] == 0 and plain["already_have_line"] == 7


@pytest.mark.parametrize("batch", [1, 3, 1000])
def test_the_batch_size_changes_what_is_written_not_at_all(tmp_path, batch):
    w = World(tmp_path / str(batch))
    _mixed(w)
    out = bf.run(w.con, who=WHO, batch_size=batch)
    assert out["recorded"] == 3 and out["skipped"]["file_missing"] == 1 and len(w.lines()) == 3


def test_the_actor_name_is_a_setting_and_a_bad_one_is_refused_before_anything_is_written(world):
    world.email()
    for bad in ("", "   ", None, 5, "x" * 200, "tab\there", "line\nbreak"):
        with pytest.raises(ValueError):
            bf.run(world.con, who=bad)
    assert world.lines() == [] and world.lines("email-headers-backfill") == []
    bf.run(world.con, who="  Night job  ")
    assert world.lines()[0][2] == "Night job"
    assert bf.DEFAULT_WHO == "email-headers-backfill"


def test_it_never_changes_any_other_row(world):
    _mixed(world)
    log_before = [tuple(r) for r in world.con.execute("SELECT * FROM audit ORDER BY seq")]
    rows_before = world.all_rows(skip=("audit", "search_index"))
    bf.run(world.con, who=WHO, index=_fake_index)
    log_after = [tuple(r) for r in world.con.execute("SELECT * FROM audit ORDER BY seq")]
    assert log_after[:len(log_before)] == log_before                             # every old log line is exactly as it was
    new = log_after[len(log_before):]
    assert sorted({r[3] for r in new}) == ["email-headers", "email-headers-backfill"]      # and the only additions are the new lines
    assert world.all_rows(skip=("audit", "search_index")) == rows_before         # every other table: the same rows
    assert {r["kind"] for r in world.con.execute("SELECT kind FROM search_index")} == {"email"}


def test_a_document_taken_out_of_view_between_the_plan_and_the_write_is_not_written(world, monkeypatch):
    from erase_helpers import hide
    a, b = world.email(), world.email()
    real = bf._plan

    def hides(con, **kw):
        for item in real(con, **kw):
            if item["doc_id"] == b:
                hide(con, b)
            yield item

    monkeypatch.setattr(bf, "_plan", hides)
    out = bf.run(world.con, who=WHO)
    assert [l[1] for l in world.lines()] == [a] and out["recorded"] == 1 and out["skipped"]["out_of_view"] == 1


def test_a_document_brought_back_or_a_file_that_returns_is_picked_up_by_the_next_run(world):
    from erase_helpers import hide
    a, b = world.email(), world.email()
    hide(world.con, a)
    keep = open(world.path(b), "rb").read()
    os.rename(world.path(b), world.path(b) + ".away")
    out = bf.run(world.con, who=WHO)
    assert out["recorded"] == 0 and out["skipped"]["out_of_view"] == 1 and out["skipped"]["file_missing"] == 1 and world.lines() == []
    from arepo.hidden import bring_back
    bring_back(world.con, a, who="Andy", why="Andy put it back for the test.")
    os.rename(world.path(b) + ".away", world.path(b))
    assert open(world.path(b), "rb").read() == keep
    out = bf.run(world.con, who=WHO)
    assert out["recorded"] == 2 and sorted(l[1] for l in world.lines()) == [a, b]


def test_a_locked_record_gives_the_plain_busy_message_and_no_half_email(world, monkeypatch):
    world.email()
    tries = []

    def locked(con):
        tries.append(1)
        raise sqlite3.OperationalError("database is locked")

    import sqlite3
    monkeypatch.setattr(bf, "begin_write", locked)
    monkeypatch.setattr(bf, "LOCK_WAIT", 0)
    out = bf.run(world.con, who=WHO)
    assert out["stopped"] == "busy" and out["recorded"] == 0 and out["failed"] == 0 and len(tries) == bf.LOCK_RETRIES + 1
    assert out["message"] == bf.LOCKED_SAID.format(n=bf.LOCK_RETRIES) and "locked" in out["message"]
    assert world.lines() == [] and world.lines("email-headers-backfill") == [] and not world.con.in_transaction


def test_a_record_locked_once_is_waited_for(world, monkeypatch):
    world.email()
    import sqlite3
    real, tries = bf.begin_write, []

    def once(con):
        tries.append(1)
        if len(tries) == 1:
            raise sqlite3.OperationalError("database is locked")
        return real(con)

    monkeypatch.setattr(bf, "begin_write", once)
    monkeypatch.setattr(bf, "LOCK_WAIT", 0)
    assert bf.run(world.con, who=WHO)["recorded"] == 1


def test_the_search_entry_is_made_in_the_emails_own_transaction_and_only_for_what_is_written(world):
    d = _mixed(world)
    calls = []

    def hook(con, doc_id, line):
        calls.append(doc_id)
        _fake_index(con, doc_id, line)

    bf.run(world.con, who=WHO, index=hook)
    assert calls == [d["good1"], d["good2"], d["good3"]]
    calls.clear()
    bf.run(world.con, who=WHO, index=hook)
    assert calls == []


def test_the_record_check_is_clean_before_and_after(world):
    from arepo.check import run_check
    from arepo.db import verify_audit
    _mixed(world)
    text, _, summary = run_check(world.con, files=False)
    assert summary["blocking"] == 0 and "| CLEAN |" in text
    assert bf.run(world.con, who=WHO, index=_fake_index)["recorded"] == 3                 # it did write, and the check still passes
    text, _, summary = run_check(world.con, files=False)
    assert summary["blocking"] == 0 and "| CLEAN |" in text
    assert verify_audit(world.con)[1] is None


# ------------------------------------------------------------------------------------------------------------------ privacy
MARK = "zqplantedwordzq"


def _marked(w):
    """Emails whose headers carry the made-up marker in every place a header's words are kept, and ones that are skipped or refused."""
    ok = w.email(ew.make_email([("Received", ew.received(frm=f"{MARK}.example.org", by="mx.example.net")), ("Return-Path", f"<{MARK}@example.org>"),
                                ("Message-ID", f"<{MARK}.1@example.org>"), ("In-Reply-To", f"<{MARK}.0@example.org>"),
                                ("Authentication-Results", f"mx.example.net; dkim=pass header.d={MARK}.org"), ("Date", ew.EXAMPLE_DATE),
                                ("From", "a@example.org")]))
    bad = w.email(f"{MARK} binary \x00\x01".encode() + b"\xff\xfe")
    gone = w.email(ew.make_email([("Message-ID", f"<{MARK}.2@example.org>"), ("Date", ew.EXAMPLE_DATE)]))
    os.remove(w.path(gone))
    changed = w.email(ew.make_email([("Message-ID", f"<{MARK}.3@example.org>"), ("Date", ew.EXAMPLE_DATE)]))
    with open(w.path(changed), "ab") as f:
        f.write(f"X-More: {MARK}\r\n".encode())
    broken = w.email(ew.make_email([("Message-ID", f"<{MARK}.4@example.org>"), ("Date", ew.EXAMPLE_DATE)]))
    return ok, bad, gone, changed, broken


def test_a_headers_words_are_in_no_output_and_no_log_text_but_the_header_line(world, capsys, caplog, monkeypatch):
    import logging
    ok, bad, gone, changed, broken = _marked(world)
    caplog.set_level(logging.DEBUG)

    def blow_up(name, doc_id):
        if name == "after_audit" and doc_id == broken:
            raise RuntimeError(f"the failure text names {MARK} on purpose")

    monkeypatch.setattr(bf, "_phase", blow_up)

    def hook(con, doc_id, line):
        _fake_index(con, doc_id, line)
        if doc_id == broken:
            raise RuntimeError(f"search failure naming {MARK}")

    seen = [bf.preview(world.con), bf.run(world.con, who=WHO, index=hook), bf.run(world.con, who=WHO, index=hook)]
    printed = capsys.readouterr()
    assert printed.out == "" and printed.err == ""
    assert MARK not in json.dumps(seen) and MARK not in caplog.text
    assert seen[1]["failed"] == 1 and seen[1]["recorded"] == 1 and seen[1]["refused_by"] == {"no_headers": 1}
    # the word is in the log only inside the one header line it was planted in
    for r in world.con.execute("SELECT seq, action, object_id, actor, detail_json FROM audit ORDER BY seq"):
        has = MARK in " ".join(str(x) for x in tuple(r))
        assert has == (r["action"] == "email-headers" and r["object_id"] == ok), (r["seq"], r["action"])
    # ... and nowhere in the other tables (the search entry is the one other place a header's words go)
    for t, rows in world.all_rows(skip=("audit", "search_index")).items():
        assert MARK not in repr(rows), t


def test_the_reasons_a_file_is_refused_are_words_of_the_reader_never_the_files(world):
    world.email(b"\x00\x01 binary \xff")
    world.email(b"")
    out = bf.preview(world.con)
    assert out["skipped"]["file_refused"] == 2 and set(out["refused_by"]) <= {"no_headers", "header_unreadable"}


def test_the_headers_are_read_by_the_one_reader_part_one_built(world, monkeypatch):
    d = world.email()
    from arepo import emailheaders
    calls = []
    real = emailheaders.build_line
    monkeypatch.setattr(emailheaders, "build_line", lambda raw, **kw: calls.append(kw) or real(raw, **kw))
    bf.run(world.con, who=WHO, keep_addresses=False)
    assert calls == [{"source": "backfill", "keep_addresses": False}]
    assert "ip" not in world.lines()[0][3]["hops"][0]


# ------------------------------------------------------------------------------------------- the real arrival, and a bigger one
MAKERS = ("soffice", "libreoffice", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "wkhtmltopdf")


@pytest.mark.skipif(not any(__import__("shutil").which(m) for m in MAKERS), reason="needs a program that makes PDFs")
def test_an_email_the_real_arrival_took_in_gets_the_line_an_arrival_would_write(world):
    from unittest import mock
    from arepo import arrivals
    from arepo.arrivals import arrive
    raw = ew.ordinary(5, answers=2, refs=(1, 2))
    src = world.root + "/Inbox/real.eml"
    with open(src, "wb") as f:
        f.write(raw)
    # an email taken in with no line (as before the feature): the reader is made to fail, which the arrival answers with "not recorded"
    with mock.patch.object(arrivals, "_header_line", lambda raw: (None, "header_unreadable")):
        res = arrive(world.con, "Inbox/real.eml", who="Hermes", source="made up")
    assert res["headers"] == "not recorded"
    page = res["in_tray"][0]["doc_id"]
    out = bf.run(world.con, who=WHO)
    assert out["recorded"] == 0 and out["skipped"]["in_tray"] == 1                  # still in the tray: left alone
    world.con.execute("UPDATE documents SET status = 'in record' WHERE doc_id = ?", (page,))
    from arepo.prints import vouch
    vouch(world.con, [("document", page)], "Hermes", "test-setup")
    world.con.commit()
    out = bf.run(world.con, who=WHO)
    assert out["recorded"] == 1
    line = world.lines()[0]
    assert line[1] == page and line[3]["sha256"] == ew.line_of(raw, source="intake")["sha256"]
    assert line[3]["eml_sha256"] == hashlib.sha256(raw).hexdigest()


def test_an_email_whose_arrival_already_wrote_the_line_is_already_done_for_the_backfill(world):
    from arepo.arrivals import arrive
    raw = ew.ordinary(5, answers=2, refs=(1, 2))
    with open(world.root + "/Inbox/real.eml", "wb") as f:
        f.write(raw)
    res = arrive(world.con, "Inbox/real.eml", who="Hermes", source="made up")
    assert res["headers"] == "recorded"
    page = res["in_tray"][0]["doc_id"]
    world.con.execute("UPDATE documents SET status = 'in record' WHERE doc_id = ?", (page,))
    from arepo.prints import vouch
    vouch(world.con, [("document", page)], "Hermes", "test-setup")
    world.con.commit()
    before = world.con.execute("SELECT count(*) FROM audit WHERE action = 'email-headers'").fetchone()[0]
    out = bf.run(world.con, who=WHO)
    assert before == 1 and out["recorded"] == 0 and out["already_have_line"] == 1      # the arrival's line is the line the backfill would write
    assert world.con.execute("SELECT count(*) FROM audit WHERE action = 'email-headers'").fetchone()[0] == 1
