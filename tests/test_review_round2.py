"""Review round 2 (9 November 2026). Each test reproduces a finding, then proves the fix."""
import asyncio
import json
import os
import threading
import time

import pytest

from arepo import record
from arepo.check import run_check
from arepo.db import ArepoError, connect, verify_audit


# Finding 1: an intake stopped after the record was written can be finished, and nothing deletes its files meanwhile.
def test_an_intake_stopped_after_the_record_is_written_can_be_finished(sample_db, tmp_path, monkeypatch):
    import arepo.receive as rc
    db, _ = sample_db
    case, dl = tmp_path / "case", tmp_path / "dl"
    case.mkdir()
    dl.mkdir()
    (dl / "new.pdf").write_bytes(b"new file")

    def power_cut(a, b):
        raise OSError("power cut")
    monkeypatch.setattr(rc.os, "rename", power_cut)
    with pytest.raises(ArepoError, match="finish-intake"):
        rc.receive(db, str(dl), str(case), batch="P", keep_in="Inbox/P", who="t")
    monkeypatch.undo()
    staging, keep = case / "Inbox" / "P.incoming", case / "Inbox" / "P"
    assert staging.exists() and not keep.exists()
    text, blocking, _ = run_check(connect(db))
    assert blocking >= 1 and "finish-intake" in text
    with pytest.raises(ArepoError, match="finish-intake"):
        rc.receive(db, str(dl), str(case), batch="P2", keep_in="Inbox/P", who="t")
    assert staging.exists(), "a new intake must never delete files a recorded intake is waiting to move"
    rc.finish_intake(db, "P", who="t")
    assert (keep / "new.pdf").exists() and not staging.exists() and not (keep / ".arepo-incoming").exists()
    assert run_check(connect(db))[1] == 0
    assert "already finished" in rc.finish_intake(db, "P", who="t")


# Finding 2: name-only matches show on the one-line summary until a person confirms them, and confirming is a signed step.
def test_name_only_matches_show_on_the_summary_until_a_person_confirms_them(sample_db, tmp_path):
    from arepo.receive import receive
    db, _ = sample_db
    case, dl = tmp_path / "case", tmp_path / "dl"
    case.mkdir()
    dl.mkdir()
    (dl / "Notice.PDF").write_bytes(b"the notice as scanned")
    receive(db, str(dl), str(case), batch="N", keep_in="Inbox/N", who="t")
    con = connect(db)
    text, blocking, s = run_check(con)
    assert blocking == 0 and "1 file to confirm" in text.splitlines()[-1]
    todo = record.to_confirm(con)
    assert [r["file_name"] for r in todo] == ["notice.pdf"]
    msg = record.confirm_held(con, [todo[0]["doc_id"]], who="Andy", note="opened it, it's the notice")
    con.commit()
    assert "Confirmed 1" in msg
    assert con.execute("SELECT held_how FROM documents WHERE file_name = 'notice.pdf'").fetchone()[0] == "confirmed by a person"
    assert con.execute("SELECT action, actor FROM audit ORDER BY seq DESC LIMIT 1").fetchone()[:] == ("confirm-held", "Andy")
    text, _, s = run_check(con)
    assert "to confirm" not in text.splitlines()[-1] and s["documents_located_by_name_only"] == 0
    with pytest.raises(ArepoError):
        record.confirm_held(con, ["DOC9999"], who="Andy")


# Finding 3: the plug won't let an AI propose a fact from something it hasn't read in full.
def _call(server, tool, **args):
    res = asyncio.run(server.call_tool(tool, args))
    return json.loads(res.content[0].text)


def test_the_plug_refuses_a_proposal_from_sources_not_read_in_full(sample_db):
    from arepo.plug import build_server
    db, _ = sample_db
    con = connect(db)
    con.execute("INSERT INTO bank(bank_id, kind, label, title, text) VALUES ('S6.9', 'section', '6.9', 'A long entry', ?)", ("word " * 1500,))
    con.commit()
    srv = build_server(db)
    fact = dict(date_text="2024-06-01", title="t", body="b", proposed_by="a model")
    refused = _call(srv, "propose_fact", sources=["S6.9", "SMP000001"], **fact)
    assert "error" in refused and "S6.9" in refused["error"] and "SMP000001" in refused["error"]
    part = _call(srv, "open_bank", bank_id="S6.9", max_chars=1000)["result"]
    assert part["next_start"] and part["note"].startswith("PARTIAL READ")
    _call(srv, "open_page", page="SMP000001")
    still = _call(srv, "propose_fact", sources=["S6.9", "SMP000001"], **fact)
    assert "error" in still and "S6.9" in still["error"] and "SMP000001" not in still["error"]
    start = part["next_start"]
    while start is not None:
        start = _call(srv, "open_bank", bank_id="S6.9", start_char=start, max_chars=1000)["result"]["next_start"]
    ok = _call(srv, "propose_fact", sources=["S6.9", "SMP000001"], **fact)
    assert ok["result"]["status"] == "pending"


# Finding 5: two ticks at the same moment get different fact numbers and the log stays one chain.
def test_two_ticks_at_the_same_moment_get_different_fact_numbers(sample_db):
    db, _ = sample_db
    con = connect(db)
    ids = [record.propose_fact(con, date_text="2024-07-01", title=f"t{n}", body="b", sources=["SMP000001"], proposed_by="m")["proposal_id"]
           for n in range(4)]
    holder = connect(db)
    holder.execute("BEGIN IMMEDIATE")
    holder.execute("INSERT INTO meta(key, value) VALUES ('lock-test', '1')")
    errors = []

    def tick(pid):
        try:
            c = connect(db)
            record.decide_proposal(c, pid, accept=True, who="Andy")
            c.commit()
            c.close()
        except Exception as e:
            errors.append(e)
    workers = [threading.Thread(target=tick, args=(p,)) for p in ids]
    for w in workers:
        w.start()
    time.sleep(0.5)
    holder.commit()
    for w in workers:
        w.join()
    assert not errors
    new = [r[0] for r in connect(db).execute("SELECT fact_id FROM facts WHERE status = 'approved'")]
    assert len(new) == 4 and len(set(new)) == 4
    assert verify_audit(connect(db))[1] is None
