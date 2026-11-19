"""R119 part 8 (integration): the places the parts meet. Made-up emails only, all through the real arrival.

B  one search text, whichever door writes it          D  the backfill never puts back a line an erase blanked
E  headers_of says whether the kept original still matches   F  the wiring: search kind, plug tools, commands, check, dry run
"""
import asyncio
import builtins
import hashlib
import json
import os

import pytest

from arepo import arrivals, emailbackfill as bf, emailreads, erase, hidden, search
from arepo.check import run_check
from arepo.cli import main
from arepo.db import ArepoError, placeholder_of
from arepo.plug import build_server
from erase_helpers import erase_now, hide
from test_email_takeout import MailWorld, blocking, mail_world, raw_mail, search_hits, words_of  # noqa: F401

NOT_IN_RECORD = "an earlier email, not in the record"


def email_rows(con, doc=None):
    sql = "SELECT object_id, title, text FROM search_index WHERE kind = 'email'" + (" AND object_id = ?" if doc else "") + " ORDER BY object_id, rowid"
    return [tuple(r) for r in con.execute(sql, (doc,) if doc else ())]


def call(db, tool, **args):
    server = build_server(db)
    res = asyncio.run(server.call_tool(tool, args))
    return json.loads(res.content[0].text)


def cli(db, capsys, *argv):
    capsys.readouterr()
    try:
        code = main(list(argv) + ["--db", db])
    except SystemExit as e:
        code = e.code
    out = capsys.readouterr()
    return code, out.out, out.err


# ------------------------------------------------------------------------------------------------------- B: one search text
def _latest_line(con, doc):
    return json.loads(con.execute("SELECT detail_json FROM audit WHERE action = 'email-headers' AND object_id = ? ORDER BY seq DESC",
                                  (doc,)).fetchone()[0])


def test_B_the_arrival_the_backfill_and_the_rebuild_store_byte_identical_title_and_text_for_the_same_line(mail_world):
    w = mail_world()
    a = w.arrive("alpha")                                  # path 1: the arrival wrote this row itself
    b = w.arrive("bravo", no_line=True)                    # path 2: the backfill writes bravo's line and row (the `index` the command passes)
    w.settle("alpha", "bravo")
    assert bf.run(w.con, who="Hermes", index=emailreads.index_line)["recorded"] == 1
    arrival_row, backfill_row = email_rows(w.con, a), email_rows(w.con, b)
    assert len(arrival_row) == 1 and len(backfill_row) == 1
    line_b = _latest_line(w.con, b)
    # the arrival's own function, run on the backfill's line, gives the backfill's text, byte for byte
    assert arrivals._header_search(line_b) == (backfill_row[0][2], None)
    assert backfill_row[0][1] == emailreads.search_title(b) == f"Email headers of {b}"
    before = email_rows(w.con)
    assert search.rebuild(w.con) > 0                       # path 3: the search source
    assert email_rows(w.con) == before                     # a rebuild changes nothing
    # and there is one function: the arrival's name for it is the reader's
    assert arrivals._search_text is emailreads.search_text
    assert backfill_row[0][2] == emailreads.search_text(line_b) and arrival_row[0][2] == emailreads.search_text(_latest_line(w.con, a))


def test_B_the_text_holds_the_servers_names_addresses_and_checks_and_no_stamp(mail_world):
    w = mail_world()
    a = w.arrive("alpha")
    text = email_rows(w.con, a)[0][2]
    for k in ("mid", "host", "frm", "ip", "ret", "auth"):
        assert words_of("alpha")[k] in text, k
    assert "dkim=pass" in text and "spf=pass" in text and "dmarc=pass" in text
    line = _latest_line(w.con, a)
    assert line["message_id_key"] not in text and line["sha256"] not in text


def test_B_a_new_line_for_a_document_first_removes_its_old_search_row(mail_world):
    w = mail_world()
    a = w.arrive("alpha", extra_hops=[("zqoldfrom.example.org", "zqoldby.example.net", "198.51.100.91")])
    assert "zqoldby.example.net" in email_rows(w.con, a)[0][2]
    w.headers("alpha", raw=raw_mail("alpha"), source="backfill")          # a newer line, written through the one search function
    rows = email_rows(w.con, a)
    assert len(rows) == 1 and "zqoldby" not in rows[0][2]
    assert w.con.execute("SELECT count(*) FROM audit WHERE action = 'email-headers' AND object_id = ?", (a,)).fetchone()[0] == 2


def test_B_a_blanked_line_is_never_indexed_by_a_rebuild_or_a_reindex(mail_world):
    w = mail_world()
    x = w.arrive("alpha")
    c = w.arrive("bravo", ret=f"<{x}@example.org>")
    w.settle("alpha", "bravo")
    erase_now(w.con, [x])
    w.reopen()
    seq = w.line_rows(c)[0][0]
    assert placeholder_of(w.con.execute("SELECT detail_json FROM audit WHERE seq = ?", (seq,)).fetchone()[0]) is not None
    search.rebuild(w.con)
    assert email_rows(w.con) == []                         # alpha is erased, bravo's only line is blanked
    assert search.reindex(w.con, c) == 0


# --------------------------------------------------------------------------- D: the backfill never puts back a blanked line
def _blanked_world(mail_world):
    w = mail_world()
    x = w.arrive("alpha")
    c = w.arrive("bravo", ret=f"<{x}@example.org>")        # bravo's header line holds alpha's record number as a word
    d = w.arrive("charlie", answers="alpha")               # charlie answers alpha by a stamp only
    w.settle("alpha", "bravo", "charlie")
    return w, x, c, d


def test_D_the_planner_counts_a_document_whose_line_an_erase_blanked_and_never_writes_for_it(mail_world):
    w, x, c, d = _blanked_world(mail_world)
    erase_now(w.con, [x])
    w.reopen()
    lines_before = w.con.execute("SELECT count(*) FROM audit WHERE action = 'email-headers'").fetchone()[0]
    p = bf.preview(w.con)
    assert p["skipped"]["header_removed"] == 1 and p["ids"]["header_removed"] == [c]
    assert p["would_record"] == 0 and p["skipped"]["document_gone"] == 0
    r = bf.run(w.con, who="Hermes", index=emailreads.index_line)
    assert r["recorded"] == 0 and r["skipped"]["header_removed"] == 1 and r["failed"] == 0
    assert w.con.execute("SELECT count(*) FROM audit WHERE action = 'email-headers'").fetchone()[0] == lines_before
    # the erased number is in no new line, and the check, the record check and the erase check say nothing
    assert w.con.execute("SELECT count(*) FROM audit WHERE action = 'email-headers' AND detail_json LIKE ?", (f"%{x}%",)).fetchone()[0] == 0
    assert erase.problems(w.con) == [] and blocking(w.con) == 0
    again = bf.run(w.con, who="Hermes", index=emailreads.index_line)
    assert again["recorded"] == 0 and again["skipped"]["header_removed"] == 1


def test_D_a_line_written_after_the_blanked_one_is_the_latest_and_is_not_skipped(mail_world):
    """The rule is about the LATEST line: if a real line stands after a blanked one, the document is not 'header_removed'."""
    w, x, c, d = _blanked_world(mail_world)
    erase_now(w.con, [x])
    w.reopen()
    w.headers("bravo", raw=raw_mail("bravo"), source="backfill")      # a later, real line (as only a hand could write now)
    assert bf.preview(w.con)["skipped"]["header_removed"] == 0


def test_D_the_readers_say_the_same_of_a_line_an_erase_blanked_as_of_an_email_never_read(mail_world):
    """The reviewer's ruling after part 8: an email whose header line an erase blanked must read EXACTLY like an email whose details
    were never recorded, so no reader of the record can tell from it that something was erased. (The owner's own backfill output
    still counts it apart, as `header_removed`.)"""
    w, x, c, d = _blanked_world(mail_world)
    erase_now(w.con, [x])
    w.reopen()
    plain = w.arrive("golf", no_line=True)                            # an email whose details were simply never recorded
    w.settle("golf")
    for read in (emailreads.headers_of, emailreads.thread_of):
        ans, same = read(w.con, c), read(w.con, plain)
        assert ans.pop("doc_id") == c and same.pop("doc_id") == plain
        assert ans["ok"] is False and ans == same, (ans, same)          # but for the document number, word for word the same
        assert ans["reason"] == "delivery details are not recorded for this email"
        assert "erase" not in json.dumps(ans).lower() and "removed" not in json.dumps(ans).lower() and "backfill" not in json.dumps(ans).lower()
        assert x not in json.dumps(ans) and "zqret" not in json.dumps(ans)
    # a reply to the ERASED email reads exactly as a reply to one never taken in
    never = w.arrive("delta", answers="echo")                         # echo was never taken in
    w.settle("delta")
    erased_reply = emailreads.thread_of(w.con, d)["emails"][0]["parent"]
    never_reply = emailreads.thread_of(w.con, never)["emails"][0]["parent"]
    assert erased_reply == never_reply == {"state": "not_in_record", "text": NOT_IN_RECORD}
    assert emailreads.headers_of(w.con, d)["answers"]["text"] == emailreads.headers_of(w.con, never)["answers"]["text"]
    # the document that was ITSELF erased answers as it did (it is not there)
    with pytest.raises(ArepoError) as e:
        emailreads.headers_of(w.con, x)
    assert "removed" not in str(e.value) or str(e.value) == str(_err(emailreads.thread_of, w.con, x))
    assert str(e.value) == str(_err(emailreads.thread_of, w.con, x))


def _err(fn, *a):
    try:
        fn(*a)
    except ArepoError as e:
        return e
    raise AssertionError("no error")


# ------------------------------------------------------------------------------------------ E: is the kept original still there
def test_E_headers_of_says_whether_the_kept_original_still_matches_or_changed_or_is_gone(mail_world):
    w = mail_world()
    a = w.arrive("alpha")
    w.settle("alpha")
    path = os.path.join(w.root, w.eml["alpha"])
    assert emailreads.headers_of(w.con, a)["original_file"]["state"] == "matches"
    original = open(path, "rb").read()
    with open(path, "wb") as f:
        f.write(original + b"X-Changed: yes\r\n")
    assert emailreads.headers_of(w.con, a)["original_file"]["state"] == "changed"
    os.remove(path)
    ans = emailreads.headers_of(w.con, a)
    assert ans["ok"] is True and ans["original_file"]["state"] == "gone" and "gone" in ans["original_file"]["text"]
    assert w.eml["alpha"] not in json.dumps(ans) and os.path.basename(path) not in json.dumps(ans)


def test_E_the_file_is_read_only_on_that_call_and_never_for_a_document_out_of_view(mail_world, monkeypatch):
    w = mail_world()
    a, b = w.arrive("alpha"), w.arrive("bravo")
    w.settle("alpha", "bravo")
    opened = []
    real = builtins.open
    monkeypatch.setattr(builtins, "open", lambda f, *x, **k: opened.append(str(f)) or real(f, *x, **k))
    emailreads.thread_of(w.con, a)
    assert not [p for p in opened if p.endswith(".eml")]                      # a thread opens no file
    emailreads.headers_of(w.con, a)
    assert [p for p in opened if p.endswith(".eml")] == [os.path.join(w.root, w.eml["alpha"])]       # one, its own
    opened.clear()
    hide(w.con, b)
    with pytest.raises(ArepoError):
        emailreads.headers_of(w.con, b)
    assert not [p for p in opened if p.endswith(".eml")]                      # a document out of view: nothing is opened


def test_E_a_file_that_cannot_be_read_says_so_with_no_word_of_the_file(mail_world, monkeypatch):
    w = mail_world()
    a = w.arrive("alpha")
    w.settle("alpha")
    real = builtins.open

    def refuse(f, *x, **k):
        if str(f).endswith(".eml"):
            raise PermissionError(13, "denied for zqfilewords", str(f))
        return real(f, *x, **k)
    monkeypatch.setattr(builtins, "open", refuse)
    ans = emailreads.headers_of(w.con, a)
    assert ans["original_file"]["state"] == "unreadable"
    assert "zqfilewords" not in json.dumps(ans) and "mail-alpha" not in json.dumps(ans["original_file"])


def test_E_a_line_with_no_known_original_place_says_unknown(lanes_db):
    from email_reads_world import World
    import email_world as ew
    w = World(lanes_db)
    d = w.add(ew.ordinary(1))
    assert emailreads.headers_of(w.con, d)["original_file"]["state"] == "unknown"


# ------------------------------------------------------------------------------------------------------------- F: the wiring
def test_F_the_email_kind_is_a_search_kind_with_its_label_and_a_search_finds_it_by_a_server_name(mail_world):
    w = mail_world()
    a = w.arrive("alpha")
    w.settle("alpha")
    assert "email" in search.KINDS and search.LABELS["email"].startswith("email headers: what the file says about its delivery")
    hits = search.search(w.con, words_of("alpha")["host"], kinds=["email"])
    assert [h["id"] for h in hits] == [a] and hits[0]["note"] == search.LABELS["email"]
    assert [h["id"] for h in search.search(w.con, words_of("alpha")["ip"])] == [a]          # an address finds it too
    assert [h["id"] for h in search.search(w.con, "dmarc=pass", kinds=["email"])] == [a]


def test_F_taking_the_email_out_removes_the_row_and_bringing_it_back_puts_it_back(mail_world):
    w = mail_world()
    a = w.arrive("alpha")
    before = email_rows(w.con, a)
    hide(w.con, a)
    assert email_rows(w.con, a) == []
    hidden.bring_back(w.con, a, who="Andy", why="Andy put it back in view.")
    assert email_rows(w.con, a) == before


def test_F_the_plug_has_exactly_two_email_tools_and_both_only_read(mail_world):
    w = mail_world()
    a, b = w.arrive("alpha"), w.arrive("bravo", answers="alpha")
    w.settle("alpha", "bravo")
    tools = {t.name: t for t in asyncio.run(build_server(w.db).list_tools())}
    assert sorted(n for n in tools if "email" in n or "header" in n) == ["email_headers", "email_thread"]    # no plug tool writes headers
    for n in ("email_headers", "email_thread"):
        assert "writes nothing" in tools[n].description
    log_before = w.con.execute("SELECT count(*) FROM audit").fetchone()[0]
    h = call(w.db, "email_headers", doc_id=b)["result"]
    assert h["ok"] and h["message_id"] == f"<{words_of('bravo')['mid']}@example.org>" and h["claims"].startswith("These values are copied")
    assert h["answers"]["in_record"] == [a]
    t = call(w.db, "email_thread", doc_id=b)["result"]
    assert t["ok"] and [e["doc_id"] for e in t["emails"]] == [a, b] or sorted(e["doc_id"] for e in t["emails"]) == [a, b]
    assert call(w.db, "email_thread", doc_id=b, offset=1)["result"]["offset"] == 1
    assert w.con.execute("SELECT count(*) FROM audit").fetchone()[0] == log_before          # reading wrote nothing


def test_F_the_plug_tools_refuse_the_tray_and_say_only_the_taken_out_notice_for_a_hidden_email(mail_world):
    w = mail_world()
    a, b = w.arrive("alpha"), w.arrive("bravo")
    w.settle("bravo")                                          # alpha is still in the tray
    for tool in ("email_headers", "email_thread"):
        ans = call(w.db, tool, doc_id=a)
        assert "result" not in ans and "tray" in ans["error"] and words_of("alpha")["mid"] not in json.dumps(ans)
    hide(w.con, b)
    for tool in ("email_headers", "email_thread"):
        ans = call(w.db, tool, doc_id=b)
        assert ans["error"] == hidden.notice(w.con, b) and not [x for x in words_of("bravo").values() if x in json.dumps(ans)]


def test_F_the_rules_text_says_what_the_two_tools_are_and_that_nothing_writes(mail_world):
    from arepo import plug
    rule = [l for l in plug.RULES.splitlines() if l.startswith("40. ")]
    assert len(rule) == 1
    for word in ("email_headers", "email_thread", "claims", "not an instruction" if False else "instruction", "never by subject", "Nothing here writes"):
        assert word in rule[0], word
    assert plug.RULES.count("\n") and "an earlier email, not in the record" in rule[0]


def test_F_the_commands_read_and_the_backfill_needs_who_and_prints_ids_and_counts_only(mail_world, capsys):
    w = mail_world()
    a, b = w.arrive("alpha"), w.arrive("bravo", answers="alpha", no_line=True)
    w.settle("alpha", "bravo")
    code, out, err = cli(w.db, capsys, "email-headers", a)
    assert code == 0 and json.loads(out)["message_id"] == f"<{words_of('alpha')['mid']}@example.org>"
    code, out, err = cli(w.db, capsys, "email-thread", a, "--offset", "0")
    assert code == 0 and json.loads(out)["emails"][0]["doc_id"] == a
    code, out, err = cli(w.db, capsys, "email-headers", "DOC9999")
    assert code == 2 and "no document" in err.lower() or "There's no document" in err
    # the preview: counts and ids, no header word, no change
    log = w.con.execute("SELECT count(*) FROM audit").fetchone()[0]
    code, out, err = cli(w.db, capsys, "email-headers-preview", "--batch", "50", "--limit", "5", "--after-seq", "0")
    prev = json.loads(out)
    assert code == 0 and prev["would_record"] == 1 and prev["ids"]["would_record"] == [b]
    assert not [x for x in w.all_words("alpha", "bravo") if x in (out + err).lower()]
    assert w.con.execute("SELECT count(*) FROM audit").fetchone()[0] == log
    # --who is required
    code, out, err = cli(w.db, capsys, "email-headers-backfill")
    assert code == 2 and "--who" in err
    code, out, err = cli(w.db, capsys, "email-headers-backfill", "--who", "Hermes", "--batch", "10", "--limit", "1", "--after-seq", "0")
    done = json.loads(out)
    assert code == 0 and done["recorded"] == 1 and done["ids"]["recorded"] == [b] and err == ""
    assert not [x for x in w.all_words("alpha", "bravo") if x in (out + err).lower()]
    assert email_rows(w.con, b)                                   # the command passes the search hook: the row is there
    code, out, err = cli(w.db, capsys, "email-headers-backfill", "--who", "Hermes")
    assert code == 0 and json.loads(out)["recorded"] == 0


def test_F_the_backfill_command_exits_1_when_stopped_busy_or_when_an_email_failed(mail_world, capsys, monkeypatch):
    w = mail_world()
    w.arrive("alpha", no_line=True)
    w.settle("alpha")
    real = bf.run
    for stop, extra in (({"stopped": "busy", "message": bf.LOCKED_SAID.format(n=3)}, ""), ({"stopped": "failures", "failed": 3}, ""),
                        ({"stopped": None, "failed": 1}, "")):
        monkeypatch.setattr(bf, "run", lambda con, **kw: {"recorded": 0, "failed": 0, "stopped": None, **stop})
        code, out, err = cli(w.db, capsys, "email-headers-backfill", "--who", "Hermes")
        assert code == 1, stop
        assert json.loads(out)["stopped"] == stop["stopped"]
    monkeypatch.setattr(bf, "run", real)
    code, out, err = cli(w.db, capsys, "email-headers-backfill", "--who", "Hermes")
    assert code == 0 and json.loads(out)["recorded"] == 1


def test_F_the_record_check_shows_the_email_headers_as_one_bullet_and_a_broken_line_turns_it_red(mail_world):
    w = mail_world()
    a = w.arrive("alpha")
    b = w.arrive("bravo", no_line=True)
    w.settle("alpha", "bravo")
    text, blocking_n, summary = run_check(w.con, files=True)
    bullets = [l for l in text.splitlines() if "Email headers" in l]
    assert blocking_n == 0 and len(bullets) == 1 and bullets[0].startswith("  • Email headers: 1 of 2 emails")
    assert summary["email_headers"]["with_lines"] == 1 and summary["email_headers"]["without_lines"] == 1
    summary_line = [l for l in text.splitlines() if l.startswith("RECORD CHECK:")][0]
    assert "email" not in summary_line.lower()                                           # the summary line is as it was
    assert not [x for x in w.all_words("alpha", "bravo") if x in text.lower()]            # counts only
    bad = dict(_latest_line(w.con, a))
    bad["message_id_key"] = "0" * 64
    from arepo.db import audit
    audit(w.con, "Hermes", "email-headers", a, bad)
    w.con.commit()
    text, blocking_n, summary = run_check(w.con, files=False)
    assert blocking_n >= 1 and any(l.startswith("  ✗ Email headers: ") and a in l for l in text.splitlines())


def test_F_the_dry_run_of_arrive_inbox_says_how_many_emails_would_have_their_headers_recorded(mail_world, capsys):
    w = mail_world()
    os.makedirs(os.path.join(w.root, "Inbox"), exist_ok=True)
    for tag in ("charlie", "delta"):
        path = os.path.join(w.root, "Inbox", f"new-{tag}.eml")
        with open(path, "wb") as f:
            f.write(raw_mail(tag))
        os.utime(path, (1.7e9, 1.7e9))                    # long enough ago that it is not "still arriving"
    code, out, err = cli(w.db, capsys, "arrive-inbox", "--who", "Hermes", "--dry-run")
    assert code == 0 and "delivery details (header lines) would be recorded: 2." in out
    assert not [x for x in w.all_words("alpha", "bravo") if x in (out + err).lower()]
