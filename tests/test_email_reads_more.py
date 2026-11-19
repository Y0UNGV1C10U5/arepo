"""R119 P3: more on the reads: they write nothing, they survive damaged lines, and the search row has one shape. Made-up data only."""
import json

import email_world as ew
from email_reads_world import World, words_of
from email_world import make_email, mid, ordinary, reply_chain

from arepo import emailreads
from arepo.db import audit
from arepo.emailreads import headers_of, thread_of


def _fingerprint(con):
    out = {}
    for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'search_index_%'"):
        out[t] = sorted(map(tuple, con.execute(f"SELECT * FROM {t}").fetchall()), key=repr)
    return out


def test_the_reads_write_nothing(lanes_db):
    w = World(lanes_db)
    ids = w.numbered(reply_chain(4))
    from erase_helpers import hide
    hide(w.con, ids[2])
    w.con.commit()
    before = _fingerprint(w.con)
    for d in ids.values():
        try:
            headers_of(w.con, d)
            thread_of(w.con, d)
        except Exception:
            pass
    assert not w.con.in_transaction
    assert _fingerprint(w.con) == before


def test_damaged_lines_do_not_crash_the_reads(lanes_db):
    w = World(lanes_db)
    good = w.add(ordinary(1))
    odd = w.doc()
    for detail in ([], "just words", {"v": 99}, {"message_id_key": 5, "answers": "x", "thread": [1, None, "k"], "hops": "no", "auth": [3]},
                   {"hops": [None, 5], "auth": [None], "answers": [None]}):
        audit(w.con, "Hermes", "email-headers", odd, detail)
        w.con.commit()
        a = headers_of(w.con, odd)
        assert a["ok"] is True
        t = thread_of(w.con, odd)
        assert t["ok"] is True and odd in [e["doc_id"] for e in t["emails"]]
    assert thread_of(w.con, good)["conversation"]["emails"] == 1


def test_the_search_row_is_the_row_fill_search_writes(lanes_db):
    w = World(lanes_db)
    raw = ordinary(3, answers=2, refs=[1, 2])
    d = w.add(raw)
    kind, oid, title, text = emailreads.search_row(d, ew.line_of(raw))
    assert (kind, oid, title) == ("email", d, f"Email headers of {d}") and mid(3) in text
    emailreads.fill_search(w.con)
    [row] = w.con.execute("SELECT kind, object_id, title, text FROM search_index WHERE kind = 'email'").fetchall()
    assert tuple(row) == (kind, oid, title, text)


def test_an_email_page_with_no_line_in_a_thread_of_others_is_left_out(lanes_db):
    w = World(lanes_db)
    a = w.add(ordinary(1))
    bare = w.doc()                                      # in the record, no line
    r = w.add(ordinary(2, answers=1, refs=[1]))
    t = thread_of(w.con, a)
    assert sorted(e["doc_id"] for e in t["emails"]) == sorted([a, r]) and bare not in words_of(t)
    assert thread_of(w.con, bare)["ok"] is False


def test_nothing_is_printed(lanes_db, capsys):
    w = World(lanes_db)
    d = w.add(make_email([("Message-ID", "<zzword@example.org>"), ("Return-Path", "<zzword2@example.org>")]))
    headers_of(w.con, d)
    thread_of(w.con, d)
    emailreads.fill_search(w.con)
    out = capsys.readouterr()
    assert out.out == "" and out.err == ""
