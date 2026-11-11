"""Schema 8 calendar and brief regression proofs; all events are fictional."""
import pytest

from arepo import proposals
from arepo.check import run_check
from arepo.clocks import upcoming
from arepo.db import ArepoError, connect
from test_round1_integrity import tick


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="B6: a date-only change can move a window's due date outside its own window")
def test_window_date_change_must_preserve_its_first_day(sample_db):
    con = connect(sample_db[0])
    tick(con, proposals.propose_clock(con, label="Inspection window", kind="window", starts_on="2026-12-01",
                                      ends_on="2026-12-10", sources=["C1"], proposed_by="AI"))
    try:
        p = proposals.propose_change(con, row_id="K3", changes={"due_date": "2026-12-20"}, why="Moved",
                                     sources=["C2"], proposed_by="AI")
        tick(con, p)
    except ArepoError:
        return
    assert run_check(con)[1] == 0
    r = con.execute("SELECT due_date, starts_on FROM clocks WHERE clock_id='K3'").fetchone()
    assert r[0] == r[1], "CLEAN although the calendar sorts and alarms on a day outside the approved window"


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="B7: a new clock accepts words with multiple dates alongside an arbitrary single due date")
def test_new_clock_must_not_accept_ambiguous_due_words(sample_db):
    con = connect(sample_db[0])
    try:
        p = proposals.propose_clock(con, label="Hearing", due_date="2026-12-04", due_text="2026-12-04 or 2026-12-05",
                                   sources=["C1"], proposed_by="AI")
    except ArepoError:
        return
    tick(con, p)
    assert run_check(con)[1] > 0, "CLEAN with two possible dates in the words and only one in the calendar"


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="B8: the brief reduces governing rulings to titles and omits their operative words")
def test_brief_must_include_the_rule_needed_to_plan(lanes_db):
    from arepo.fronts import add_front
    from arepo.joins import add_ruling, brief
    con = connect(lanes_db)
    fid = add_front(con, title="Settlement", position="Negotiations open", aim="Resolve", who="Owner")
    add_ruling(con, title="Timing decision", words="Do not make an offer until the inspection has finished.",
               fronts=[fid], who="Owner")
    result = brief(con)
    import json
    assert "Do not make an offer until the inspection has finished." in json.dumps(result), result


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="B9: channel freshness sorts ISO strings rather than instants across time zones")
def test_channel_freshness_must_compare_actual_times(sample_db):
    from arepo.progress import record_channel_read, channels_last_read
    con = connect(sample_db[0])
    record_channel_read(con, channel="Gmail", read_by="Owner", read_at="2026-11-11T00:30:00+10:00")  # 14:30Z on 10th
    record_channel_read(con, channel="Gmail", read_by="Owner", read_at="2026-11-10T20:00:00+00:00")  # newer
    row = next(r for r in channels_last_read(con)["channels"] if r["channel"] == "Gmail")
    assert row["last_read"] == "2026-11-10T20:00:00+00:00", row


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="B27: the order check omits dependency cycles unless a dated clock is in the cycle")
def test_order_check_must_report_an_undated_deadlock(sample_db):
    from arepo.joins import add_decision, add_dependency, order_check
    con = connect(sample_db[0])
    a = add_decision(con, question="Which route?", who="Owner")["decision_id"]
    b = add_decision(con, question="Which paper?", who="Owner")["decision_id"]
    add_dependency(con, from_id=a, kind="waits on", on_id=b, who="Owner", why="Need paper first")
    result = add_dependency(con, from_id=b, kind="waits on", on_id=a, who="Owner", why="Need route first")
    assert "closes a loop" in result["message"]
    assert order_check(con)["loops"], "The saved plan deadlocks, but subsequent brief/order checks report no loop"
