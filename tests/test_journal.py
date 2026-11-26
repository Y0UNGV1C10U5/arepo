"""R170: the case journal. A turn-by-turn condensed account of the chats, kept in the record beside it and brought up at the start of
every chat. An entry is a row of open_items with its own number (JE1) and area 'journal: <chat>:<turn>:<start>'; it is never a fact,
never waits on anyone, and is replaced, not added again, when the same turn is condensed again. Made-up data only."""
import datetime as dt
import json
import os
import subprocess
import sys

import pytest

from arepo import hidden, journal, plug, progress, record
from arepo.check import run_check
from arepo.db import ArepoError, connect, verify_audit
from erase_helpers import erase_now, hide, places
from tables_world import call, open_case

JOB = "case journal job (test)"
CHAT_A = "aaaa1111bbbb2222"
CHAT_B = "cccc3333dddd4444"
T0 = dt.datetime(2026, 11, 24, 13, 19, 0, tzinfo=dt.timezone.utc)       # 23:19 Brisbane, 05:19 Los Angeles


def entry(turn=1, chat=CHAT_A, minutes=0, **over):
    start = T0 + dt.timedelta(minutes=minutes)
    e = {"chat": chat, "chat_title": "Zqchat about the berth papers", "lane": "", "turn": turn,
         "started": start.isoformat(), "ended": (start + dt.timedelta(minutes=2)).isoformat(), "through": 100 + turn,
         "andy": "Asked where the zqmooring papers stand.", "hillside": "Checked the drafts and listed them.",
         "gist": "Zqgist the mooring papers were checked.",
         "andy_did": [], "agreed": [], "ideas": [], "open": [], "touched": {"papers": [], "saved": [], "changed": []},
         "mentions": [], "model": "test-model", "condensed": True, "over": {}}
    e.update(over)
    return e


@pytest.fixture
def case(lanes_db):
    con = open_case(lanes_db)
    yield con, lanes_db
    con.close()


def add(con, *entries):
    r = journal.add_entries(con, list(entries), who=JOB)
    con.commit()
    return r


# ------------------------------------------------------------------------------------------------------------ writing
def test_an_entry_is_written_as_its_own_kind_of_open_item_and_read_back(case):
    con, db = case
    r = add(con, entry(andy_did=["Filed the zqproof through the portal, number 16657356"]))
    assert r["added"] == ["JE1"] and r["replaced"] == [] and r["unchanged"] == []
    row = con.execute("SELECT * FROM open_items WHERE item_id = 'JE1'").fetchone()
    assert row["area"] == f"journal: {CHAT_A[:12]}:1:{int(T0.timestamp())}"
    assert row["status"] == "closed" and row["raised_by"] == JOB and row["closed_by"] == JOB      # it never waits on anyone
    assert "16657356" in row["text"] and "Andy did" in row["text"]
    got = journal.entries(con)["entries"]
    assert [e["item_id"] for e in got] == ["JE1"] and got[0]["andy_did"] == ["Filed the zqproof through the portal, number 16657356"]
    assert got[0]["key"] == row["area"][len("journal: "):] and got[0]["turn"] == 1
    assert verify_audit(con)[1] is None
    line = con.execute("SELECT actor, action, object_id, detail_json FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
    assert (line["actor"], line["action"], line["object_id"]) == (JOB, "journal-add", "JE1")
    assert "zqmooring" not in line["detail_json"] and "16657356" not in line["detail_json"]      # the log holds a fingerprint, never the words


def test_the_same_turn_again_replaces_and_never_duplicates(case):
    con, _ = case
    add(con, entry(), entry(turn=2, minutes=5))
    r = add(con, entry(hillside="Checked the drafts, then built version two.", through=150))
    assert r == {"added": [], "replaced": ["JE1"], "unchanged": []}
    assert con.execute(f"SELECT count(*) FROM open_items WHERE {journal.JOURNAL_SQL}").fetchone()[0] == 2
    e = [x for x in journal.entries(con)["entries"] if x["item_id"] == "JE1"][0]
    assert e["hillside"].endswith("version two.") and e["through"] == 150
    assert add(con, entry(hillside="Checked the drafts, then built version two.", through=150)) == {"added": [], "replaced": [], "unchanged": ["JE1"]}
    actions = [r[0] for r in con.execute("SELECT action FROM audit WHERE object_id = 'JE1' ORDER BY seq")]
    assert actions == ["journal-add", "journal-replace"]                                    # an unchanged rerun writes nothing
    assert journal.keys(con)[f"{CHAT_A[:12]}:1:{int(T0.timestamp())}"] == {"item_id": "JE1", "through": 150}
    assert verify_audit(con)[1] is None


def test_a_different_start_time_or_chat_is_a_different_entry(case):
    con, _ = case
    add(con, entry())
    r = add(con, entry(minutes=1), entry(chat=CHAT_B))
    assert r["added"] == ["JE2", "JE3"]


@pytest.mark.parametrize("bad, says", [
    ({"chat": ""}, "which chat"), ({"turn": 0}, "turn"), ({"started": "yesterday"}, "started"),
    ({"andy": "x" * 2000}, "too long"), ({"andy_did": "filed it"}, "a list"), ({"open": ["a"] * 9}, "too many"),
    ({"andy": "", "hillside": "", "gist": ""}, "no words")])
def test_a_malformed_entry_is_refused_whole_and_nothing_is_written(case, bad, says):
    con, _ = case
    with pytest.raises(ArepoError) as e:
        journal.add_entries(con, [entry(turn=2, minutes=3), entry(**bad)], who=JOB)
    con.rollback()
    assert says in str(e.value) and "Nothing was written" in str(e.value)
    assert con.execute(f"SELECT count(*) FROM open_items WHERE {journal.JOURNAL_SQL}").fetchone()[0] == 0


def test_a_card_with_many_answers_fits(case):
    con, _ = case
    add(con, entry(agreed=[f"Zqchoice {n}? → Yes" for n in range(1, 13)]))
    assert len(journal.entries(con)["entries"][0]["agreed"]) == 12
    with pytest.raises(ArepoError):
        journal.add_entries(con, [entry(turn=2, minutes=4, agreed=[f"Zqchoice {n}? → Yes" for n in range(1, 14)])], who=JOB)


def test_never_under_the_persons_own_name(case):
    con, _ = case
    with pytest.raises(ArepoError) as e:
        journal.add_entries(con, [entry()], who="Andy")
    assert "person's own name" in str(e.value)


def test_control_characters_are_taken_out_of_the_words(case):
    con, _ = case
    add(con, entry(andy="Asked\x00 about\x1b[31m the zqmooring‮ papers."))
    e = journal.entries(con)["entries"][0]
    assert e["andy"] == "Asked about[31m the zqmooring papers."


# ------------------------------------------------------------------------- it is not an open item in any count or list
def test_entries_are_in_no_count_or_list_of_open_items(case):
    con, db = case
    before_info, before_check = record.case_info(con), run_check(con)
    before_register = progress.open_register(con)
    before_prog = progress.progress(con, who="Andy", mark=False)
    add(con, entry(), entry(turn=2, minutes=5))
    assert record.open_items(con, "all") == [] or all(not r["item_id"].startswith("JE") for r in record.open_items(con, "all"))
    assert all(not r["item_id"].startswith("JE") for r in record.open_items(con, "closed"))
    assert record.case_info(con) == before_info
    after_check = run_check(con)
    same = lambda c: {k: v for k, v in c.items() if k != "log_fingerprint"}       # the log has two more lines; every count is as it was
    assert after_check[1] == before_check[1] == 0 and same(after_check[2]) == same(before_check[2])
    assert progress.open_register(con) == before_register
    after = progress.progress(con, who="Andy", mark=False)
    assert after["waiting"] == before_prog["waiting"] if "waiting" in before_prog else True
    assert "JE1" not in json.dumps(after)
    srv = plug.build_server(db)
    assert "JE1" not in json.dumps(call(srv, "list_open_items", status="all"))
    assert "JE1" not in json.dumps(call(srv, "waiting_on_you"))
    assert "Zqgist" not in json.dumps(call(srv, "search", query="Zqgist mooring"))            # not in search: a hit reads as the record


def test_open_by_number_reads_an_entry_and_says_what_it_is(case):
    con, db = case
    add(con, entry(open=["Andy: say whether to serve the zqmooring set"]))
    r = record.open_any(con, "JE1")
    assert r["item_id"] == "JE1" and r["kind"] == "journal entry" and "never a case fact" in r["what_this_is"]
    assert r["entry"]["open"] == ["Andy: say whether to serve the zqmooring set"]
    assert call(plug.build_server(db), "open_by_number", item_id="JE1")["result"]["kind"] == "journal entry"


# -------------------------------------------------------------------------------------------- reading and filtering
def test_reading_filters_by_day_chat_and_words_newest_first(case):
    con, _ = case
    add(con, entry(turn=1), entry(turn=2, minutes=60 * 26, andy="Asked for the zqanchor list."),
        entry(chat=CHAT_B, minutes=60 * 30, chat_title="Zqother chat", andy="Asked about costs."))
    all_ = journal.entries(con)
    assert [e["item_id"] for e in all_["entries"]] == ["JE3", "JE2", "JE1"] and all_["count"] == 3
    assert set(all_["chats"]) == {CHAT_A[:4], CHAT_B[:4]} and all_["chats"][CHAT_B[:4]]["title"] == "Zqother chat"
    assert [e["item_id"] for e in journal.entries(con, chat=CHAT_A[:4])["entries"]] == ["JE2", "JE1"]
    assert [e["item_id"] for e in journal.entries(con, contains="ZQANCHOR")["entries"]] == ["JE2"]
    assert [e["item_id"] for e in journal.entries(con, since="2026-11-25")["entries"]] == ["JE3", "JE2"]
    assert [e["item_id"] for e in journal.entries(con, until="2026-11-24")["entries"]] == ["JE1"]
    with pytest.raises(ArepoError):
        journal.entries(con, since="last week")
    e = all_["entries"][-1]
    assert e["when"] == "2026-11-24 05:19 Pacific" and e["day"] == "2026-11-24"          # this made-up case has one time zone
    two = journal.render_entry(e, ["America/Los_Angeles", "Australia/Brisbane"]).split("\n")[0]
    assert two == f"2026-11-24 23:19 Brisbane (11-24 05:19 Pacific) · chat {CHAT_A[:4]} · turn 1"   # the person's own zone first, as on the page he approved


def test_the_ids_an_entry_names_are_worked_out_from_the_record_not_trusted(case):
    con, _ = case
    add(con, entry(andy="Asked about DOC0002 and FR1 and XX999.", mentions=["SMP000003", "NOPE77"], ids=["F9999"]))
    e = journal.entries(con)["entries"][0]
    assert set(e["ids"]) == {"DOC0002", "FR1", "SMP000003"}
    assert journal.naming(con, {"DOC0002"}) == ["JE1"] and journal.naming(con, {"DOC0001"}) == []


# ------------------------------------------------------------------------------------------- take-out, erase
def test_an_entry_goes_out_of_view_and_comes_back(case):
    con, db = case
    add(con, entry(andy="Asked about the zqsecret plan."), entry(turn=2, minutes=5))
    hide(con, "JE1"); con.commit()
    got = journal.entries(con)
    assert [e["item_id"] for e in got["entries"]] == ["JE2"]
    assert "zqsecret" not in json.dumps(journal.start_page(con, now=T0 + dt.timedelta(hours=1)))
    with pytest.raises(ArepoError) as e:
        record.open_any(con, "JE1")
    assert "taken out of view" in str(e.value)
    hidden.bring_back(con, "JE1", who="Andy", why="Andy wants it back.")
    assert [e["item_id"] for e in journal.entries(con)["entries"]] == ["JE2", "JE1"]


def test_an_entry_out_of_view_is_in_no_answer_of_the_plug(case):
    con, db = case
    add(con, entry(andy="Asked about the zqsecret plan.", gist="The zqsecret turn."), entry(turn=2, minutes=5))
    srv = plug.build_server(db)
    asks = (("session_start", {"given_to": "Andy"}), ("journal_start", {}), ("read_journal", {}), ("read_journal", {"contains": "zqsecret"}),
            ("list_open_items", {"status": "all"}), ("open_by_number", {"item_id": "JE1"}), ("open_many", {"item_ids": ["JE1", "JE2"]}),
            ("search", {"query": "zqsecret"}), ("waiting_on_you", {}), ("progress", {"given_to": "Andy"}))
    assert any("zqsecret" in json.dumps(call(srv, t, **a)) for t, a in asks)                  # seen before, so the sweep isn't empty
    hide(con, "JE1"); con.commit()
    for t, a in asks:
        assert "zqsecret" not in json.dumps(call(srv, t, **a)), t


def test_an_entry_naming_something_out_of_view_is_left_out_and_counted(case):
    con, db = case
    add(con, entry(andy="Asked what DOC0002 says about the zqharbour fee."), entry(turn=2, minutes=5))
    hide(con, "DOC0002"); con.commit()
    got = journal.entries(con)
    assert [e["item_id"] for e in got["entries"]] == ["JE2"] and got["left_out_naming_something_out_of_view"] == 1
    page = journal.start_page(con, now=T0 + dt.timedelta(hours=1))
    assert "zqharbour" not in page["page"]
    srv = plug.build_server(db)
    assert "zqharbour" not in json.dumps(call(srv, "read_journal")) and "zqharbour" not in json.dumps(call(srv, "session_start", given_to="Andy"))
    with pytest.raises(ArepoError):                          # opening it by number would show the words: refused the same way
        record.open_any(con, "JE1")
    hidden.bring_back(con, "DOC0002", who="Andy", why="Andy wants it back.")
    assert len(journal.entries(con)["entries"]) == 2          # nothing was written at take-out, so it is simply back


def test_an_entry_is_erased_for_good_and_none_of_its_words_stay(case):
    con, db = case
    add(con, entry(andy="Asked about the zqvanish plan.", hillside="Wrote the zqvanish note.", gist="The zqvanish turn."), entry(turn=2, minutes=5))
    assert places(db, "zqvanish") > 0
    erase_now(con, "JE1")
    assert places(db, "zqvanish") == 0
    assert [e["item_id"] for e in journal.entries(con)["entries"]] == ["JE2"]
    assert verify_audit(con)[1] is None and run_check(con)[1] == 0
    assert add(con, entry(turn=3, minutes=9))["added"] == ["JE3"]            # an erased number is never given out again
    # the same turn condensed again after its entry was erased is NOT written again: Andy erased it
    r = add(con, entry(andy="Asked about the zqvanish plan."))
    assert r == {"added": [], "replaced": [], "unchanged": [], "left_erased": [f"{CHAT_A[:12]}:1:{int(T0.timestamp())}"]}
    assert places(db, "zqvanish") == 0


def test_erasing_a_document_is_refused_until_the_entries_naming_it_go_too(case):
    from arepo import erase
    con, db = case
    add(con, entry(andy="Asked what DOC0002 says: the zqquoted words of it."), entry(turn=2, minutes=5))
    pre = hidden.preview(con, ["DOC0002"])
    assert {"id": "JE1", "kind": "open item", "side": "table", "how": "a journal entry names it"} in pre["items"][0]["rests_on_it"]
    hide(con, "DOC0002"); con.commit()
    p = erase.preview(con, ["DOC0002"])
    assert any(b["id"] == "JE1" and b["how"] == "a journal entry names it" for b in p["blocked_by"])
    with pytest.raises(ArepoError):
        erase.erase(con, ["DOC0002"], who="Andy", why="Andy wants it gone for good.", preview_sha256=p["preview_sha256"])
    hide(con, "JE1"); con.commit()
    still = [b for b in erase.preview(con, ["DOC0002", "JE1"])["blocked_by"] if b["id"] == "JE1"]
    assert still == []
    assert places(db, "zqquoted") > 0


# ------------------------------------------------------------------------------------------------- the start page
def _dr3_world(con, db):
    """The failure that prompted the journal: he said 'filed' in one chat; the next chat must know."""
    from arepo import drafts as dr
    d = dr.add_draft(con, title="Zqproof of service of the motion for leave", kind="other", who="Hermes", why="filed")
    con.commit()
    did = d["draft_id"] if isinstance(d, dict) else d
    add(con,
        entry(turn=1, andy="Asked for the zqproof of service to be drafted.", hillside="Drafted it and recorded it.", gist="Zqproof drafted.",
              touched={"papers": [did], "saved": ["proof v1.pdf"], "changed": ["draft recorded"]},
              open=["Andy: file the zqproof through the portal"]),
        entry(turn=2, minutes=120, andy='Said "filed" and gave both numbers.', hillside="Noted the filing.", gist="Zqproof filed by Andy.",
              andy_did=["Filed the zqproof of service through the portal", "Gave 16657356 as the portal's number and 26LA02546786 as the court's envelope number"],
              agreed=["Put the service email into Gmail drafts? → No"], open=["The court: accept or reject the filing"]),
        entry(chat=CHAT_B, chat_title="Zqother chat", turn=1, minutes=200, andy="Asked about the zqcosts table.", hillside="Listed it.",
              gist="Costs listed.", ideas=["Ask for costs at the hearing"], open=["Andy: say whether to claim the zqcosts"]))
    return did


def test_the_start_page_tells_a_new_chat_what_was_done_agreed_and_left_open(case):
    con, db = case
    did = _dr3_world(con, db)
    p = journal.start_page(con, now=T0 + dt.timedelta(hours=5))
    page = p["page"]
    assert p["chars"] == len(page) <= journal.START_CAP
    assert "never a case fact" in page.split("\n")[1]
    done = page.split("## What Andy has done")[1].split("##")[0]
    assert "Filed the zqproof of service through the portal" in done and "16657356" in done and "26LA02546786" in done
    assert "Put the service email into Gmail drafts? → No" in page.split("## Agreed")[1].split("##")[0]
    still = page.split("## Still open")[1].split("##")[0]
    assert "The court: accept or reject the filing" in still and "Andy: say whether to claim the zqcosts" in still
    assert "file the zqproof through the portal" not in still            # only the newest entry of each chat: the stale task is gone
    papers = page.split("## Papers in play")[1].split("##")[0]
    assert did in papers and "draft" in papers                          # each paper's status comes from the drafts lane, not the journal
    entries_part = page.split("## Entries since")[1]
    assert "Zqproof filed by Andy." in entries_part and f"[{CHAT_A[:4]}]" in entries_part and f"[{CHAT_B[:4]}]" in entries_part
    assert f"{CHAT_A[:4]} = Zqchat about the berth papers" in page and "read_journal" in page


def test_the_start_page_keeps_under_its_cap_by_dropping_whole_old_lines(case):
    con, _ = case
    big = [entry(turn=n, minutes=n * 7, gist=f"Zqturn {n} " + "word " * 10, andy_did=[f"Sent zqletter number {1000 + n} to the other side by post"],
                 agreed=[f"Send zqletter {n} by post? → Yes, by post today"], open=[f"Andy: answer zqcard {n}"]) for n in range(1, 61)]
    add(con, *big)
    p = journal.start_page(con, now=T0 + dt.timedelta(hours=9))
    page = p["page"]
    assert len(page) <= journal.START_CAP and p["lines_left_out"] > 0
    assert "…" not in page                                              # whole lines only, never a cut one
    assert "zqletter number 1060" in page and "zqletter number 1001" not in page      # newest kept, oldest dropped
    assert "Andy: answer zqcard 60" in page
    assert f"{p['lines_left_out']} older lines left out" in page
    for line in page.split("\n"):
        assert not line.startswith("- ") or len(line) < 400


def test_the_start_page_with_no_entries_says_so_shortly(case):
    con, _ = case
    p = journal.start_page(con, now=T0)
    assert p["entries_in_journal"] == 0 and len(p["page"]) < 700 and "no entries yet" in p["page"].lower()


def test_session_start_carries_the_start_page_first_and_never_leaves_it_out(case, monkeypatch):
    con, db = case
    _dr3_world(con, db)
    srv = plug.build_server(db)
    full = call(srv, "session_start", given_to="Andy", mark=False)["result"]
    assert list(full)[0] == "journal"
    assert "Filed the zqproof of service through the portal" in full["journal"]["start_page"] and "never a case fact" in full["journal"]["what_this_is"]
    assert all(k != "journal" for k, _ in plug.SESSION_START_SPARES)
    monkeypatch.setattr(plug, "ANSWER_CHARS", 3000)
    small = call(srv, "session_start", given_to="Andy", mark=False)["result"]
    assert "journal" not in small["left_out"] and "Filed the zqproof" in small["journal"]["start_page"]


# ------------------------------------------------------------------------------------------------- the plug tools
def test_the_plug_reads_the_journal_and_its_start_page(case):
    con, db = case
    _dr3_world(con, db)
    srv = plug.build_server(db)
    r = call(srv, "read_journal")["result"]
    assert r["count"] == 3 and r["entries"][0]["item_id"] == "JE3" and "never a case fact" in r["what_this_is"]
    assert set(r["entries"][0]) == {"item_id", "day", "chat", "turn", "text"}                 # each entry once, as its own lines
    assert "Asked about the zqcosts table." in r["entries"][0]["text"] and r["chats"][CHAT_B[:4]]["title"] == "Zqother chat"
    assert call(srv, "read_journal", contains="16657356")["result"]["count"] == 1
    assert call(srv, "read_journal", chat=CHAT_B[:4])["result"]["count"] == 1
    assert "error" in call(srv, "read_journal", since="soon")
    s = call(srv, "journal_start")["result"]
    assert "## What Andy has done" in s["start_page"]
    names = {t.name for t in __import__("asyncio").run(srv.list_tools())}
    assert {"read_journal", "journal_start"} <= names
    assert not any("journal" in n and n not in ("read_journal", "journal_start") for n in names)      # no plug tool WRITES the journal


def test_the_rules_tell_every_chat_what_the_journal_is():
    last = [l for l in plug.RULES.split("\n") if l.startswith("42. ")]
    assert len(last) == 1 and "journal" in last[0] and "never" in last[0] and "read_journal" in last[0]


# ------------------------------------------------------------------------------------------------- the command line
def _cli(db, *args, stdin=None):
    env = {**os.environ, "PYTHONPATH": os.path.dirname(os.path.dirname(os.path.abspath(journal.__file__)))}
    return subprocess.run([sys.executable, "-m", "arepo", *args, "--db", db], capture_output=True, text=True, env=env, input=stdin)


def test_the_command_line_adds_from_a_file_and_reads(case, tmp_path):
    con, db = case
    con.close()
    f = tmp_path / "entries.json"
    f.write_text(json.dumps([entry(andy_did=["Filed the zqproof, number 16657356"]), entry(turn=2, minutes=5)]), encoding="utf-8")
    r = _cli(db, "journal-add", "--file", str(f), "--who", JOB)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {"added": ["JE1", "JE2"], "replaced": [], "unchanged": []}
    again = _cli(db, "journal-add", "--file", str(f), "--who", JOB)
    assert json.loads(again.stdout)["unchanged"] == ["JE1", "JE2"]
    keys = json.loads(_cli(db, "journal", "--keys").stdout)
    assert keys[f"{CHAT_A[:12]}:1:{int(T0.timestamp())}"] == {"item_id": "JE1", "through": 101}
    out = _cli(db, "journal").stdout
    assert "16657356" in out and "Andy did" in out and "never a case fact" in out
    assert "## What Andy has done" in _cli(db, "journal", "--start-page").stdout
    assert _cli(db, "journal", "--names", "DOC0002").stdout.strip() == "No journal entry names DOC0002."
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    r = _cli(db, "journal-add", "--file", str(bad), "--who", JOB)
    assert r.returncode != 0 and "Nothing was written" in (r.stderr + r.stdout)
    con2 = connect(db)
    assert verify_audit(con2)[1] is None and run_check(con2)[1] == 0
    con2.close()


