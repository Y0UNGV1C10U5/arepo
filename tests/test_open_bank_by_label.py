"""A letter's banked words open from the reference its register row carries. The registers write a bank reference by its
label ("6.3.1", "§6.3.1"); the entry's id is P6.3.1 (a pinpoint) or S6.3 (a section). Hillside asked for "S6.139.2", was told
"I can't find the page", and had to reach the words through search (its note for the builder, 23 November 2026).
Made-up data only."""
import pytest

from arepo import record
from arepo.db import ArepoError, connect


@pytest.fixture
def con(sample_db):
    c = connect(sample_db[0])
    yield c
    c.close()


def _ids(con):
    pin = con.execute("SELECT bank_id, label FROM bank WHERE kind = 'pinpoint' ORDER BY bank_id LIMIT 1").fetchone()
    sec = con.execute("SELECT bank_id, label FROM bank WHERE kind = 'section' AND label GLOB '[0-9]*' ORDER BY bank_id LIMIT 1").fetchone()
    assert pin and sec and pin["bank_id"] == "P" + pin["label"] and sec["bank_id"] == "S" + sec["label"]
    return pin, sec


def test_a_bank_reference_opens_as_the_register_writes_it(con):
    pin, sec = _ids(con)
    by_id = record.open_any(con, pin["bank_id"])
    for written in (pin["label"], "§" + pin["label"], "§ " + pin["label"], "[" + pin["label"] + "]", " " + pin["label"] + " "):
        assert record.open_any(con, written) == by_id, written
    assert record.open_any(con, sec["label"]) == record.open_any(con, sec["bank_id"])
    assert record.open_any(con, "§" + sec["label"]) == record.open_any(con, sec["bank_id"])


def test_the_right_label_behind_the_wrong_letter_opens(con):
    pin, sec = _ids(con)
    assert record.open_any(con, "S" + pin["label"]) == record.open_any(con, pin["bank_id"])       # what Hillside tried
    assert record.open_any(con, "P" + sec["label"]) == record.open_any(con, sec["bank_id"])


def test_a_label_nothing_carries_is_still_not_found(con):
    for written in ("6.999.9", "§6.999.9", "S6.999.9", "register-only", "6.3/6.4", "§"):
        with pytest.raises(ArepoError):
            record.open_any(con, written)
    assert record.bank_id_for_label(con, "") is None and record.bank_id_for_label(con, "preamble") is None


def test_other_ids_open_as_before(con):
    fact = con.execute("SELECT fact_id FROM facts LIMIT 1").fetchone()
    if fact:
        assert record.open_any(con, fact[0])["fact_id"] == fact[0]
    letter = con.execute("SELECT corr_id FROM correspondence LIMIT 1").fetchone()
    assert record.open_any(con, letter[0])["corr_id"] == letter[0]
    stamp = con.execute("SELECT stamp FROM pages WHERE stamp IS NOT NULL LIMIT 1").fetchone()
    if stamp:
        assert record.open_any(con, stamp[0])


def test_a_banked_entry_taken_out_of_view_stays_out_by_label_too(con, monkeypatch):
    pin, _ = _ids(con)
    from arepo import hidden
    monkeypatch.setattr(hidden, "is_hidden", lambda c, i: str(i) == pin["bank_id"])
    monkeypatch.setattr(record, "is_hidden", lambda c, i: str(i) == pin["bank_id"], raising=False)
    with pytest.raises(ArepoError):
        record.open_any(con, pin["bank_id"])
    with pytest.raises(ArepoError):
        record.open_any(con, pin["label"])
