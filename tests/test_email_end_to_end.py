"""R119 part 8 (G): the email-header feature end to end, through the real doors only. Made-up emails only.

In:   `arrive` (the command), `arrive-inbox` (the command, no AI) and the plug's `add_arrival` tool.
Read: the plug tools `email_headers` and `email_thread`, and the commands `email-headers` and `email-thread`.
Then: a thread of replies; one email taken out and brought back; one erased for good with the real preview and its fingerprint; the
      backups scrubbed; the backfill run on a record whose emails came in BEFORE the feature (made by the code of the commit before
      the feature, b43379a, and by an arrival whose reader failed). The record check is clean at every step. Every planted word is in
      zero places after the erase and the scrub; no command prints a header's words (the read commands do, by design: they are reads).
"""
import asyncio
import io
import json
import os
import subprocess
import sys
import tarfile
from types import SimpleNamespace

import pytest

from arepo import arrivals, emailbackfill as bf, emailreads, erase, hidden, search
from arepo.check import run_check
from arepo.cli import main
from arepo.db import ArepoError, verify_audit
from arepo.plug import build_server
from erase_helpers import erase_now, hide, places
from scrub_helpers import count, do_scrub, everywhere, folder_of, make_backup
from test_email_takeout import MailWorld, mail_world, raw_mail, words_of  # noqa: F401

NOT_IN_RECORD = "an earlier email, not in the record"
BEFORE_THE_FEATURE = "b43379a"                 # the commit the feature was built on: its `arrive` writes no header line


def cli(db, capsys, *argv):
    capsys.readouterr()
    try:
        code = main(list(argv) + ["--db", db])
    except SystemExit as e:
        code = e.code
    out = capsys.readouterr()
    return code, out.out, out.err


def plug(db, tool, **args):
    res = asyncio.run(build_server(db).call_tool(tool, args))
    return json.loads(res.content[0].text)


def clean(w, files=True):
    """The record check, the chain, and erase's own check, all clean."""
    w.reopen()
    text, blocking, summary = run_check(w.con, files=files)
    assert blocking == 0, [l for l in text.splitlines() if "✗" in l]
    assert verify_audit(w.con)[1] is None
    assert erase.problems(w.con) == []
    return summary


def drop_in_inbox(w, tag, **kw):
    """A made-up email as a file waiting in the Inbox (old enough not to be 'still arriving')."""
    rel = f"Inbox/in-{tag}.eml"
    p = os.path.join(w.root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(raw_mail(tag, **kw))
    os.utime(p, (1.7e9, 1.7e9))
    return rel


def doc_of(w, tag):
    """The document of the email page made from this email: the one whose arrival's original is its file."""
    for (detail,) in w.con.execute("SELECT detail_json FROM audit WHERE action = 'arrive'"):
        d = json.loads(detail)
        if d.get("original", "").endswith(f"-{tag}.eml") and d.get("in_tray"):
            return d["in_tray"][0]
    raise AssertionError(tag)


def old_code(tmp_path):
    """The code as it was before the feature, unpacked beside the test (needs the git history, like the earlier-format tests)."""
    repo = os.environ.get("AREPO_OLD_CODE_REPO") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if not os.path.isdir(os.path.join(repo, ".git")):
        pytest.fail(f"needs the git history ({repo} has no .git): set AREPO_OLD_CODE_REPO to a clone")
    dest = tmp_path / "oldcode"
    dest.mkdir()
    tar = subprocess.run(["git", "-C", repo, "archive", "--format=tar", BEFORE_THE_FEATURE], capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(tar)) as t:
        t.extractall(dest)
    assert not (dest / "arepo" / "emailheaders.py").exists()
    return str(dest)


def old_arrive(code, db, rels, tmp_path):
    """Arrive these files by the OLD code, in a fresh Python, as the record was before the feature."""
    prog = ("import sys\nfrom arepo.db import connect\nfrom arepo.arrivals import arrive\ncon = connect(sys.argv[1])\n"
            "for rel in sys.argv[2:]:\n    arrive(con, rel, who='Hermes', source='emailed by a made-up sender')\n")
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "AREPO_DB")}
    env.update(PYTHONPATH=code, PYTHONDONTWRITEBYTECODE="1")
    done = subprocess.run([sys.executable, "-c", prog, db] + list(rels), capture_output=True, env=env, timeout=600, cwd=os.path.dirname(db))
    assert done.returncode == 0, f"the old code failed: {done.stderr.decode('utf-8', 'replace')[-300:]}"


def test_end_to_end_in_through_the_three_doors_read_thread_take_out_erase_scrub(mail_world, capsys, caplog, tmp_path):
    w = mail_world()
    printed = []                                   # everything the writing commands print, to look for header words in

    # ---- in, by the three real doors ------------------------------------------------------------------------------------------
    os.makedirs(os.path.join(w.root, "Inbox"), exist_ok=True)
    rel = drop_in_inbox(w, "alpha")
    code, out, err = cli(w.db, capsys, "arrive", "--file", os.path.join(w.root, rel), "--who", "Hermes", "--source", "emailed by a made-up sender")
    printed.append(out + err)
    assert code == 0 and "Headers recorded." in out                                       # door 1: `arrive`
    for tag, answers in (("bravo", "alpha"), ("charlie", "bravo")):                       # door 2: `arrive-inbox`, no AI
        drop_in_inbox(w, tag, answers=answers)
    code, out, err = cli(w.db, capsys, "arrive-inbox", "--who", "Hermes")
    printed.append(out + err)
    assert code == 0 and "Taken: 2 arrivals" in out
    rel_d = drop_in_inbox(w, "delta", answers="charlie")                                  # door 3: the plug's add_arrival
    ans = plug(w.db, "add_arrival", file_path=rel_d, filed_by="Hermes", source="emailed by a made-up sender")
    printed.append(json.dumps(ans))
    assert ans["result"]["headers"] == "recorded"
    w.reopen()
    docs = {t: doc_of(w, t) for t in ("alpha", "bravo", "charlie", "delta")}
    w.docs.update(docs)
    # each has its line and its one search row, written by its own arrival
    for t, d in docs.items():
        n = w.con.execute("SELECT count(*) FROM audit WHERE action = 'email-headers' AND object_id = ?", (d,)).fetchone()[0]
        assert n == 1 and search.search(w.con, words_of(t)["host"], kinds=["email"])[0]["id"] == d, t
    # still in the tray: the readers refuse (rule 22), and the check is clean
    assert "tray" in plug(w.db, "email_headers", doc_id=docs["alpha"])["error"]
    clean(w)
    w.settle("alpha", "bravo", "charlie", "delta")                                        # a finished intake puts them in the record
    clean(w)

    # ---- read, by the plug tools and the commands -----------------------------------------------------------------------------
    h = plug(w.db, "email_headers", doc_id=docs["charlie"])["result"]
    assert h["ok"] and h["answers"]["in_record"] == [docs["bravo"]] and h["original_file"]["state"] == "matches"
    assert h["hops"][0]["by"] == f"{words_of('charlie')['host']}.example.net" and h["hops"][0]["ip"] == [words_of("charlie")["ip"]]
    t = plug(w.db, "email_thread", doc_id=docs["delta"])["result"]
    assert [e["doc_id"] for e in t["emails"]] == [docs["alpha"], docs["bravo"], docs["charlie"], docs["delta"]]
    assert [e["depth"] for e in t["emails"]] == [0, 1, 2, 3] and t["conversation"]["not_in_record"] == 0
    assert [e["parent"].get("doc_id") for e in t["emails"]] == [None, docs["alpha"], docs["bravo"], docs["charlie"]]
    code, out, err = cli(w.db, capsys, "email-thread", docs["alpha"])
    assert code == 0 and [e["doc_id"] for e in json.loads(out)["emails"]] == list(docs.values())
    code, out, err = cli(w.db, capsys, "email-headers", docs["bravo"])
    assert code == 0 and json.loads(out)["answers"]["in_record"] == [docs["alpha"]]
    clean(w)

    # ---- take one out, bring it back ------------------------------------------------------------------------------------------
    b = docs["bravo"]
    before_rows = w.line_rows(b)
    hide(w.con, b)
    t = plug(w.db, "email_thread", doc_id=docs["charlie"])["result"]
    p = t["emails"][0]["parent"] if t["emails"][0]["doc_id"] == docs["charlie"] else [e for e in t["emails"] if e["doc_id"] == docs["charlie"]][0]["parent"]
    assert p["text"] == "an earlier email, out of view" and b not in json.dumps(t) and t["conversation"]["out_of_view"] == 1
    assert plug(w.db, "email_headers", doc_id=b)["error"] == hidden.notice(w.con, b)
    assert search.search(w.con, words_of("bravo")["host"]) == [] and not any(words_of("bravo")["host"] in l for l in [json.dumps(t)])
    clean(w)
    hidden.bring_back(w.con, b, who="Andy", why="Andy put it back in view.")
    assert w.line_rows(b) == before_rows
    assert [h["id"] for h in search.search(w.con, words_of("bravo")["host"], kinds=["email"])] == [b]
    assert plug(w.db, "email_thread", doc_id=docs["charlie"])["result"]["emails"][2]["parent"]["doc_id"] == b
    clean(w)

    # ---- a backup, then erase alpha for good by the real preview and its fingerprint, then scrub the backups -----------------
    a = docs["alpha"]
    folder = folder_of(w.db)
    old_backup = os.path.basename(make_backup(w.con, "nightly1"))
    words_a = list(words_of("alpha").values())
    assert all(places(w.db, x) for x in words_a)                                           # in the record file to begin with
    hide(w.con, a)
    pre = erase.preview(w.con, [a])
    assert pre["items"][0]["log_lines"] >= 2
    originals = [o["place"] for o in pre["items"][0]["originals"]]
    res = erase.erase(w.con, [a], who="Andy", why="Andy asked for it to go for good: it was filed by mistake.",
                      preview_sha256=pre["preview_sha256"], and_originals=originals)
    assert res["blanked_lines"] >= 2
    w.reopen()
    clean(w)
    scrubbed = do_scrub(SimpleNamespace(con=w.con, x=a))
    assert old_backup in scrubbed["scrubbed"]
    clean(w)
    # zero places for every planted word of alpha: the record file and its journals, and every backup (raw or unpacked)
    assert {x: places(w.db, x) for x in words_a if places(w.db, x)} == {}
    held = {n: [x for x in words_a if count(os.path.join(folder, n), x)] for n in os.listdir(folder) if os.path.isfile(os.path.join(folder, n))}
    assert {n: v for n, v in held.items() if v} == {}
    # in the case folder only bravo's own kept original (a different email, kept whole) still names alpha's id: the known limit
    for x in words_a:
        left = everywhere(w.root, x)
        if x == words_of("alpha")["mid"]:
            assert left and all("bravo" in f for f in left), left        # only the reply's own kept original (DESIGN 16 item 4)
        else:
            assert left == [], (x, left)
    # a reply to the erased email reads exactly as a reply to one never taken in; the reply's own line is untouched
    t = plug(w.db, "email_thread", doc_id=docs["bravo"])["result"]
    mine = [e for e in t["emails"] if e["doc_id"] == docs["bravo"]][0]
    assert mine["parent"] == {"state": "not_in_record", "text": NOT_IN_RECORD}
    assert plug(w.db, "email_headers", doc_id=a)["error"] and words_of("alpha")["host"] not in json.dumps(plug(w.db, "email_headers", doc_id=a))
    assert search.search(w.con, words_of("alpha")["host"]) == [] and search.search(w.con, words_of("alpha")["mid"]) == []
    assert search.rebuild(w.con) > 0
    w.con.commit()
    assert search.search(w.con, words_of("alpha")["ip"]) == [] and {x: places(w.db, x) for x in words_a if places(w.db, x)} == {}
    clean(w)

    # ---- nothing but ids and counts printed by the writing commands ----------------------------------------------------------
    everything = " ".join(printed + [caplog.text]).lower()
    assert not [x for t_ in ("alpha", "bravo", "charlie", "delta") for x in w.all_words(t_) if x in everything], \
        "a planted word was printed by a writing command"


def test_end_to_end_the_backfill_on_a_record_whose_emails_came_in_before_the_feature(mail_world, capsys, caplog, tmp_path):
    w = mail_world()
    os.makedirs(os.path.join(w.root, "Inbox"), exist_ok=True)
    # two emails taken in by the code of the commit before the feature (no line, no search row), and one by today's code whose
    # reader failed (the arrival answers "not recorded"), and one ordinary new one.
    rels = [drop_in_inbox(w, "echo"), drop_in_inbox(w, "foxtrot", answers="echo")]
    old_arrive(old_code(tmp_path), w.db, rels, tmp_path)
    w.reopen()
    w.docs.update({t: doc_of(w, t) for t in ("echo", "foxtrot")})
    assert w.con.execute("SELECT count(*) FROM audit WHERE action = 'email-headers'").fetchone()[0] == 0
    assert w.con.execute("SELECT count(*) FROM search_index WHERE kind = 'email'").fetchone()[0] == 0
    w.arrive("golf", answers="foxtrot", no_line=True)
    w.arrive("hotel", answers="golf")                                                   # today's code: its line is written by its arrival
    w.settle("echo", "foxtrot", "golf", "hotel")
    clean(w)
    assert emailreads.headers_of(w.con, w.docs["echo"])["reason"] == "delivery details are not recorded for this email"

    # the dry run first: counts and ids only
    log_before = w.con.execute("SELECT count(*) FROM audit").fetchone()[0]
    code, out, err = cli(w.db, capsys, "email-headers-preview")
    prev = json.loads(out)
    assert code == 0 and prev["would_record"] == 3 and prev["already_have_line"] == 1
    assert prev["ids"]["would_record"] == [w.docs["echo"], w.docs["foxtrot"], w.docs["golf"]]
    assert w.con.execute("SELECT count(*) FROM audit").fetchone()[0] == log_before
    texts = [out + err]
    # the run, one at a time and then the rest (a stop at any moment leaves whole emails)
    code, out, err = cli(w.db, capsys, "email-headers-backfill", "--who", "Hermes", "--limit", "1")
    texts.append(out + err)
    first = json.loads(out)
    assert code == 0 and first["recorded"] == 1 and first["stopped"] == "limit"
    clean(w)
    code, out, err = cli(w.db, capsys, "email-headers-backfill", "--who", "Hermes", "--batch", "1")
    texts.append(out + err)
    rest = json.loads(out)
    assert code == 0 and rest["recorded"] == 2 and rest["already_have_line"] == 2 and rest["failed"] == 0 and rest["done"] is True
    code, out, err = cli(w.db, capsys, "email-headers-backfill", "--who", "Hermes")
    texts.append(out + err)
    assert json.loads(out)["recorded"] == 0 and code == 0                                  # re-running adds nothing
    summary = clean(w)
    assert summary["email_headers"]["with_lines"] == 4 and summary["email_headers"]["without_lines"] == 0
    # the lines the backfill wrote are the lines an arrival would have written, and are searchable like them
    for t in ("echo", "foxtrot", "golf"):
        d = w.docs[t]
        line = json.loads(w.con.execute("SELECT detail_json FROM audit WHERE action = 'email-headers' AND object_id = ?", (d,)).fetchone()[0])
        arrival = [json.loads(x[0]) for x in w.con.execute("SELECT detail_json FROM audit WHERE action = 'arrive' AND object_id = ?", (d,))][0]
        assert line["source"] == "backfill" and line["eml_sha256"] == arrival["sha256"]
        assert [h["id"] for h in search.search(w.con, words_of(t)["host"], kinds=["email"])] == [d], t
    thread = plug(w.db, "email_thread", doc_id=w.docs["echo"])["result"]
    assert [e["doc_id"] for e in thread["emails"]] == [w.docs[t] for t in ("echo", "foxtrot", "golf", "hotel")]
    assert [e["depth"] for e in thread["emails"]] == [0, 1, 2, 3] and thread["conversation"]["not_in_record"] == 0
    # nothing but ids and counts printed
    everything = " ".join(texts + [caplog.text]).lower()
    assert not [x for t_ in ("echo", "foxtrot", "golf", "hotel") for x in w.all_words(t_) if x in everything]
    # a backfilled record erases and scrubs like any other: take out, erase, scrub, zero places
    e = w.docs["echo"]
    words_e = list(words_of("echo").values())
    make_backup(w.con, "nightly1")
    erase_now(w.con, [e])
    w.reopen()
    do_scrub(SimpleNamespace(con=w.con, x=e))
    clean(w)
    assert {x: places(w.db, x) for x in words_e if places(w.db, x)} == {}
    assert {n: x for n in os.listdir(folder_of(w.db)) for x in words_e if os.path.isfile(os.path.join(folder_of(w.db), n)) and count(os.path.join(folder_of(w.db), n), x)} == {}
    reply = [x for x in plug(w.db, "email_thread", doc_id=w.docs["foxtrot"])["result"]["emails"] if x["doc_id"] == w.docs["foxtrot"]][0]
    assert reply["parent"] == {"state": "not_in_record", "text": NOT_IN_RECORD}
    # the backfill still does not put back what was blanked
    assert bf.preview(w.con)["would_record"] == 0
