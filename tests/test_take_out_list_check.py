"""R101 steps (e) and (f): the list of what is out of view (kind, number, when, who, why: never its words), and the record
check, which stays clean after a hide, counts what is out of view, and compares the kept rows with the log both ways."""
import json

import pytest

from arepo import notes as wb
from arepo.check import run_check
from arepo.cli import main
from arepo.db import audit, connect
from arepo.hidden import bring_back, preview, take_out, taken_out_list
from arepo.movein import move_in

WHY = "Andy asked for it to go out of view: it was filed by mistake."


@pytest.fixture
def kept(lanes_db, monkeypatch):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    monkeypatch.setenv("AREPO_DB", lanes_db)
    return con, lanes_db


def _note(con):
    return wb.add_note(con, kind="lead", title="Quokka ferry theory", body="The zorblax ferry schedule was altered after the complaint.", who="Hermes")


def _out(con, i, why=WHY):
    return take_out(con, [i], who="Andy", why=why, preview_sha256=preview(con, [i])["preview_sha256"])


def test_the_list_says_what_is_out_but_never_its_words(kept, capsys):
    con, db = kept
    n = _note(con)
    capsys.readouterr()
    assert main(["taken-out", "--db", db]) == 0 and "Nothing is out of view." in capsys.readouterr().out
    _out(con, n)
    got = taken_out_list(con)
    assert got["count"] == 1 and set(got["out_of_view"][0]) == {"kind", "id", "when", "who", "why"} and got["out_of_view"][0]["id"] == n
    capsys.readouterr()
    assert main(["taken-out", "--db", db]) == 0
    said = capsys.readouterr().out
    assert n in said and "Andy" in said and WHY in said and "quokka" not in said.lower() and "zorblax" not in said.lower()
    bring_back(con, n, who="Andy", why="Andy changed his mind about it.")
    assert taken_out_list(con)["count"] == 0


def test_show_prints_the_words_of_one_thing_that_is_out(kept, capsys):
    con, db = kept
    n = _note(con)
    _out(con, n)
    capsys.readouterr()
    assert main(["taken-out", "--show", n, "--db", db]) == 0
    said = capsys.readouterr().out
    assert "Quokka ferry theory" in said and "zorblax" in said and WHY in said
    assert main(["taken-out", "--show", "N9999", "--db", db]) == 2           # not out of view: refused, nothing printed


def test_the_check_is_clean_after_a_hide_and_counts_what_is_out(kept):
    con, db = kept
    n = _note(con)
    assert "out of view" not in run_check(con)[0]                              # nothing out: the check reads as it did
    _out(con, n)
    report, blocking, reported = run_check(con)
    assert blocking == 0 and "1 thing out of view" in report and reported["things_out_of_view"] == 1
    bring_back(con, n, who="Andy", why="Andy changed his mind about it.")
    report, blocking, reported = run_check(con)
    assert blocking == 0 and reported["things_out_of_view"] == 0 and "out of view" not in report


def test_the_check_compares_the_rows_with_the_log_both_ways(kept):
    con, db = kept
    n = _note(con)
    _out(con, n)
    assert run_check(con)[1] == 0
    # a row written behind Arepo's back: in the table, not in the log
    con.execute("INSERT INTO taken_out(item_id, kind, change, at, by, why, words_sha256, detail_json) "
                "VALUES (?, 'note', 'brought back', '2026-11-16T00:00:00+00:00', 'Andy', 'Made up: not through Arepo', 'x', '{}')", (n,))
    con.commit()
    report, blocking, _ = run_check(con)
    assert blocking and f"{n} brought back" in report and "not in the log" in report


def test_a_log_line_with_no_row_is_caught(kept):
    con, db = kept
    n = _note(con)
    _out(con, n)
    audit(con, "Andy", "bring-back", n, {"change": "brought back", "changes": {"77": "0" * 64}})
    con.commit()
    report, blocking, _ = run_check(con)
    assert blocking and "change 77 to what is out of view (gone)" in report
