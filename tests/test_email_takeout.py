"""R119 part 7 (E-tests, DESIGN 7.1 and 15): an email's header line can be taken out of view and brought back. Made-up data only.

This file also holds the made-up world the other two P7 files share (test_email_erase.py, test_email_scrub.py import `mail_world`
and a few helpers from here, the way other test files import `planted` from test_take_out_hidden).

How the world is made: real emails (bytes from tests/email_world.py) are put through the EXISTING arrival code (`arepo.arrivals.arrive`),
so each email has its real document, page and `arrive` line. The real arrival (part 2) writes the header line and its search row. A test that needs an email with NO line arrives it with
`no_line=True` (the reader made to fail), and one that needs a second line writes it by hand with `headers()`.

Each email carries planted words (made up, none a substring of another): in its own Message-ID (`zqmid<tag>`), a hop's host name
(`zqhost<tag>`), another hop's `from` host (`zqfrom<tag>`), a hop's address (198.51.100.<n>), Return-Path (`zqret<tag>`) and an
Authentication-Results line (`zqauth<tag>`).

READ PATHS THIS FILE COULD REACH: the plug's tools (case_info, check, brief, intake_tray, inbox_left, waiting_on_you, review, progress,
session_start, list_notes, open_by_number (and its history), intake_status, open_many, search) and the command line (tray, check, review,
waiting, inbox-left, register, items, search, open).
NOT REACHED, because other parts own them: the two new readers `email_headers` / `email_thread` (part 3, registered by part 8), the `email`
search source that rebuilds and re-fills a search entry (parts 3 and 8), the record check's C1-C7 header checks (part 5), and the hook that
writes the line at intake (part 2).
"""
import asyncio
import json
from unittest import mock
import os
import shutil
import subprocess
import sys

import pytest

from arepo import arrivals
from arepo import intake as ik
from arepo.arrivals import arrive
from arepo.check import run_check
from arepo.cli import main
from arepo.db import audit, connect, verify_audit
from arepo.emailheaders import build_line, key_of
from arepo.emailreads import index_line
from arepo.movein import move_in
from arepo.plug import build_server
from email_world import EXAMPLE_DATE, make_email
from erase_helpers import hide

MAKERS = ("soffice", "libreoffice", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "wkhtmltopdf")
pytestmark = pytest.mark.skipif(
    not all(shutil.which(t) for t in ik.TOOLS) or not any(shutil.which(m) for m in MAKERS) or not shutil.which("pdftotext"),
    reason="needs Poppler, Tesseract and a program that makes PDFs")

# one tag per email; each tag has its own address, so no planted word is a substring of another
TAGS = {"alpha": 21, "bravo": 22, "charlie": 23, "delta": 24, "echo": 25, "foxtrot": 26, "golf": 27, "hotel": 28}
WHY = "Andy asked for these to go out of view."


def words_of(tag) -> dict:
    n = TAGS.get(tag, 90)
    return {"mid": f"zqmid{tag}", "host": f"zqhost{tag}", "frm": f"zqfrom{tag}", "ip": f"198.51.100.{n}", "ret": f"zqret{tag}",
            "auth": f"zqauth{tag}"}


def raw_mail(tag, answers=None, extra_hops=(), ret=None, mid=None) -> bytes:
    """A made-up email whose headers carry the tag's planted words. `answers`: the tag of the email this one replies to."""
    w = words_of(tag)
    h = []
    for frm, by, ip in extra_hops:
        h.append(("Received", f"from {frm} ({frm} [{ip}]) by {by} with ESMTP id Y1; Tue, 17 Nov 2026 10:05:00 +1000"))
    h.append(("Received", f"from {w['frm']}.example.org ({w['frm']}.example.org [{w['ip']}]) by {w['host']}.example.net with ESMTPS id X1; "
                          "Tue, 17 Nov 2026 10:00:00 +1000"))
    h.append(("Received", "from relay.example.org (relay.example.org [203.0.113.7]) by edge.example.org with ESMTP id X0; "
                          "Tue, 17 Nov 2026 09:59:55 +1000"))
    h.append(("Authentication-Results", f"{w['auth']}.example.net; dkim=pass header.d=example.org; spf=pass smtp.mailfrom=x@example.org; "
                                         "dmarc=pass header.from=example.org"))
    h.append(("Return-Path", ret if ret is not None else f"<{w['ret']}@example.org>"))
    h.append(("From", "Pat Example <pat@example.org>"))
    h.append(("To", "Sam <sam@example.net>"))
    h.append(("Subject", f"Topic about {tag}"))
    h.append(("Date", EXAMPLE_DATE))
    h.append(("Message-ID", mid if mid is not None else f"<{w['mid']}@example.org>"))
    if answers:
        parent = f"<{words_of(answers)['mid']}@example.org>"
        h.append(("In-Reply-To", parent))
        h.append(("References", parent))
    return make_email(h, body=f"A made-up message about {tag}, nothing more.\r\n".encode())


class MailWorld:
    """A made-up case whose emails came in by the real arrival code."""

    def __init__(self, db):
        self.db = db
        self.root = os.path.dirname(db)
        self.con = connect(db)
        move_in(self.con, who="Andy")
        self.docs, self.raw, self.eml = {}, {}, {}

    def reopen(self):
        self.con.close()
        self.con = connect(self.db)
        return self.con

    def arrive(self, tag, no_line=False, **kw) -> str:
        """The real arrival of a made-up email; returns the document id of its page (the first made, the email itself).
        The real arrival writes the email's header line (and its search row) itself (part 2). `no_line=True` makes the reader fail,
        which the arrival answers with "headers not recorded": the email comes in with NO line, as one from before the feature."""
        raw = raw_mail(tag, **kw)
        rel = f"Inbox/mail-{tag}.eml"
        os.makedirs(os.path.join(self.root, "Inbox"), exist_ok=True)
        with open(os.path.join(self.root, rel), "wb") as f:
            f.write(raw)
        if no_line:
            with mock.patch.object(arrivals, "_header_line", lambda raw: (None, "header_unreadable")):
                res = arrive(self.con, rel, who="Hermes", source="emailed by a made-up sender")
            assert res["headers"] == "not recorded", res
        else:
            res = arrive(self.con, rel, who="Hermes", source="emailed by a made-up sender")
            assert res["headers"] == "recorded", res
        assert len(res["in_tray"]) == 1, res
        self.docs[tag], self.raw[tag], self.eml[tag] = res["in_tray"][0]["doc_id"], raw, rel
        return self.docs[tag]

    def settle(self, *tags):
        """Put these emails' pages in the record (as a finished intake leaves them), so the readers and the backfill take them."""
        from arepo.prints import vouch
        for t in tags:
            self.con.execute("UPDATE documents SET status = 'in record' WHERE doc_id = ?", (self.docs[t],))
            vouch(self.con, [("document", self.docs[t])], "Hermes", "test-setup")
        self.con.commit()

    def line_of(self, tag) -> int:
        """The seq of the header line the real arrival wrote for this email (there is exactly one, and one search row)."""
        rows = self.line_rows(self.docs[tag])
        assert len(rows) == 1, rows
        return rows[0][0]

    def headers(self, tag, raw=None, source="intake", doc=None, line=None) -> int:
        """Write ANOTHER header line by hand (the log's own `audit`, part 1's build_line) and one more search row: a newer line, as a
        backfill re-run would leave, or the only line of an email that came in with `no_line=True`. Returns the line's seq."""
        doc = doc or self.docs[tag]
        line = line if line is not None else build_line(raw if raw is not None else self.raw[tag], source=source)
        audit(self.con, "Hermes", "email-headers", doc, line)
        seq = self.con.execute("SELECT max(seq) FROM audit").fetchone()[0]
        index_line(self.con, doc, line)                  # the one search function: it removes the document's old `email` row first
        self.con.commit()
        return seq

    def line_rows(self, doc) -> list:
        """Every column of every header line of one document, oldest first (what must stay byte for byte)."""
        return [tuple(r) for r in self.con.execute("SELECT * FROM audit WHERE action = 'email-headers' AND object_id = ? ORDER BY seq", (doc,))]

    def all_words(self, *tags) -> list:
        return [v.lower() for t in tags for v in words_of(t).values()]


@pytest.fixture
def mail_world(lanes_db, monkeypatch):
    monkeypatch.setenv("AREPO_DB", lanes_db)
    made = []

    def make():
        w = MailWorld(lanes_db)
        made.append(w)
        return w
    yield make
    for w in made:
        try:
            w.con.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------------------------------------- what the readers say
def _call(server, tool, **args):
    res = asyncio.run(server.call_tool(tool, args))
    return json.loads(res.content[0].text)


PLUG_READS = ("case_info", "check", "brief", "intake_tray", "inbox_left", "waiting_on_you", "review", "list_notes", "list_open_items",
              "list_proposals", "open_register")


def sweep(db, capsys, docs, search_words, who="Andy") -> list:
    """Everything the readers I can reach say: (what was asked, the answer as text). Plug tools first, then the command line."""
    server = build_server(db)
    listed = {t.name for t in asyncio.run(server.list_tools())}
    said = []

    def add(label, x):
        said.append((label, x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)))

    def ask(label, tool, **a):
        assert tool in listed, tool
        try:
            add(label, _call(server, tool, **a))
        except Exception as e:          # an answer that is an error still counts as something the reader said
            add(label + " (error)", repr(e))
    for tool in PLUG_READS:
        ask(tool, tool)
    ask("progress", "progress", given_to=who, mark=False)
    ask("session_start", "session_start", given_to=who, mark=False)
    for d in docs:
        ask(f"open_by_number {d}", "open_by_number", item_id=d)
        ask(f"open_by_number history {d}", "open_by_number", item_id=d, history=True)
        ask(f"intake_status {d}", "intake_status", doc_id=d)
    ask("open_many", "open_many", item_ids=list(docs)[:20])
    for q in search_words:
        ask(f"search {q}", "search", query=q)
    for argv in ([["tray"], ["check"], ["review"], ["waiting"], ["inbox-left"], ["register"], ["items", "--status", "all"]]
                 + [["search", q] for q in search_words] + [["open", d] for d in docs]):
        capsys.readouterr()
        try:
            main(argv + ["--db", db])
        except SystemExit:
            pass
        out = capsys.readouterr()
        said.append(("arepo " + " ".join(argv), out.out + out.err))
    return said


def said_words(said, words) -> dict:
    """{word: [what was asked]} for every word found in some answer (words are made-up, so this is safe to print)."""
    out = {}
    for label, text in said:
        low = text.lower()
        for w in words:
            if w in low:
                out.setdefault(w, []).append(label)
    return out


def search_hits(con, doc) -> int:
    return con.execute("SELECT count(*) FROM search_index WHERE object_id = ?", (doc,)).fetchone()[0]


def has_email_search_source() -> bool:
    from arepo import search
    return any("'email'" in sql for sql, _ in search._SOURCES)


def blocking(con) -> int:
    return run_check(con, files=False)[1]


# ------------------------------------------------------------------------------------------------------------------ the tests
def test_take_out_hides_the_headers_from_every_reader_and_bring_back_restores_them(mail_world, capsys):
    w = mail_world()
    a = w.arrive("alpha")
    seq = w.line_of("alpha")                                 # the arrival's own line
    words = w.all_words("alpha")
    rows_before = w.line_rows(a)
    assert len(rows_before) == 1 and rows_before[0][0] == seq
    searchable = [words_of("alpha")[k] for k in ("mid", "host", "frm", "ret", "auth")]

    # a positive control: with the email in view, a search for its words finds it, so the sweep below is not looking at nothing
    seen = said_words(sweep(w.db, capsys, [a], searchable), [s.lower() for s in searchable])
    assert set(seen) == {s.lower() for s in searchable}, f"the readers never showed these words in view, so the sweep proves nothing: {sorted(seen)}"
    assert search_hits(w.con, a) == 1

    hide(w.con, a, why=WHY)

    # the line is still in the log, whole, and still holds its words (take-out keeps everything)
    assert w.line_rows(a) == rows_before
    detail = w.con.execute("SELECT detail_json FROM audit WHERE seq = ?", (seq,)).fetchone()[0].lower()
    assert all(x in detail for x in words)
    assert search_hits(w.con, a) == 0
    # but no reader shows any of them
    after = sweep(w.db, capsys, [a], searchable)
    assert said_words(after, words) == {}
    assert any("taken out" in t.lower() or "out of view" in t.lower() for label, t in after if label == f"open_by_number {a}")
    assert blocking(w.con) == 0 and verify_audit(w.con)[1] is None

    # bring it back: the line is the very same row, the document reads again, the check is clean
    from arepo.hidden import bring_back, hidden_ids
    bring_back(w.con, a, who="Andy", why="Andy put it back in view.")
    assert a not in hidden_ids(w.con)
    assert w.line_rows(a) == rows_before
    back = sweep(w.db, capsys, [a], searchable)
    assert any(a in t for label, t in back if label == f"intake_status {a}") and not any("taken out" in t.lower() for label, t in back if label == f"intake_status {a}")
    assert blocking(w.con) == 0 and verify_audit(w.con)[1] is None


def test_bring_back_puts_the_emails_search_entry_back(mail_world, capsys):
    w = mail_world()
    a = w.arrive("alpha")
    w.con.execute("DELETE FROM search_index WHERE object_id = ?", (a,))
    w.con.commit()
    hide(w.con, a, why=WHY)
    from arepo.hidden import bring_back
    bring_back(w.con, a, who="Andy", why="Andy put it back in view.")
    assert search_hits(w.con, a) >= 1


def test_take_out_of_one_email_leaves_the_other_emails_headers_readable(mail_world, capsys):
    w = mail_world()
    a, b = w.arrive("alpha"), w.arrive("bravo")
    rows_b = w.line_rows(b)
    hide(w.con, a, why=WHY)
    assert w.line_rows(b) == rows_b and search_hits(w.con, b) == 1
    seen = said_words(sweep(w.db, capsys, [a, b], [words_of("bravo")["mid"], words_of("alpha")["mid"]]), w.all_words("alpha") + w.all_words("bravo"))
    assert words_of("bravo")["mid"] in seen                         # bravo is still found by its own search
    assert not set(seen) & set(w.all_words("alpha")), seen          # and not one word of alpha is shown


def test_taking_out_the_email_and_its_line_survives_a_search_rebuild_without_the_words(mail_world, capsys):
    from arepo import search
    w = mail_world()
    a = w.arrive("alpha")
    hide(w.con, a, why=WHY)
    search.rebuild(w.con)
    w.con.commit()
    assert search_hits(w.con, a) == 0
    assert said_words(sweep(w.db, capsys, [a], [words_of("alpha")["mid"]]), w.all_words("alpha")) == {}
