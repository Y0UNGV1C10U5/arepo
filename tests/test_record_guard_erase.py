"""R101 erase for good, part 3: the guard (design B6 and B7 item 1). Erasing for good is the owner's: its own card, asked for each exact
call, refused when nobody would be asked; the preview and the plain list still only read. Made-up folders only. The first strength's
test (take out of view and bring back) is in test_record_guard.py and is not changed."""
import json

import pytest

from test_record_guard import action, world  # noqa: F401  (the made-up case folder and the guard's ask())

ERASE = 'arepo take-out N12 L22 --erase --who Andy --why "made-up reason" --preview abc'
ORIGINALS = ERASE + " --and-originals 'Inbox/letter one.pdf' Inbox/note.txt"


def test_erasing_for_good_has_its_own_card_that_says_what_goes_and_cannot_be_undone(world):
    a = world["ask"]("terminal", {"command": ERASE})
    assert action(a) == "approve"
    m = a["message"]
    assert "erase N12, L22 from the case record for good" in m
    assert "can't be brought back" in m and "the log keeps only a line saying what kind of thing was erased, when and why" in m
    assert "Allow once only if Hermes showed you the preview and you said yes to exactly this" in m
    assert "Your own original files are left alone" in m
    assert "nothing is deleted" not in m                                 # not the out-of-view card
    assert a["rule_key"].startswith("record-guard-")
    plain = world["ask"]("terminal", {"command": 'arepo take-out N12 --who Andy --why "x" --preview abc'})["message"]
    assert "nothing is deleted" in plain and "for good" not in plain      # taking out of view keeps its own, unchanged card


def test_the_originals_a_call_names_are_on_the_card(world):
    m = world["ask"]("terminal", {"command": ORIGINALS})["message"]
    assert "delete your own original files, named in the call: Inbox/letter one.pdf, Inbox/note.txt" in m
    assert "N12, L22" in m and "--who" not in m.split("The call:")[0]


def test_erase_is_refused_when_nobody_would_be_asked(world):
    for cmd in (ERASE, ORIGINALS, "arepo finish-take-out", 'python -m arepo take-out N12 --erase --who Andy --why "x" --preview abc'):
        assert action(world["ask"]("terminal", {"command": cmd})) == "approve", cmd
        for env in ({"HERMES_YOLO_MODE": "1"},):
            assert action(world["ask"]("terminal", {"command": cmd}, env=env)) == "block", cmd


def test_each_erase_is_asked_on_its_own_exact_call(world):
    ask = world["ask"]
    one = ask("terminal", {"command": ERASE})["rule_key"]
    assert ask("terminal", {"command": ERASE.replace("N12", "N13")})["rule_key"] != one            # another number: another approval
    assert ask("terminal", {"command": ORIGINALS})["rule_key"] != one                             # naming originals: another approval
    assert ask("terminal", {"command": ERASE.replace("abc", "abd")})["rule_key"] != one            # another preview fingerprint: another
    assert ask("terminal", {"command": ERASE})["rule_key"] == one                                  # the same call, the same key
    plain = ask("terminal", {"command": 'arepo take-out N12 L22 --who Andy --why "made-up reason" --preview abc'})["rule_key"]
    assert plain != one                                    # "always" on a take-out of view never waves through an erase


def test_the_flag_in_any_place_or_with_the_database_named_is_still_the_erase_card(world):
    for cmd in ('arepo take-out --erase N12 --who Andy --why "x" --preview abc',
                'arepo --db CASE.db take-out N12 --who Andy --why "x" --preview abc --erase'):
        a = world["ask"]("terminal", {"command": cmd})
        assert action(a) in ("approve", "block"), cmd
        if action(a) == "approve":
            assert "for good" in a["message"], cmd


def test_finishing_a_stopped_erase_is_asked_and_the_preview_and_plain_list_still_only_read(world):
    a = world["ask"]("terminal", {"command": "arepo finish-take-out"})
    assert action(a) == "approve" and "finish an erase that was stopped part-way" in a["message"] and "case record" in a["message"]
    for cmd in ("arepo take-out-preview N12 L22", "arepo taken-out"):
        assert action(world["ask"]("terminal", {"command": cmd})) == "go", cmd
    assert action(world["ask"]("terminal", {"command": "arepo taken-out --show N12"})) == "approve"      # unchanged: asked


def test_other_ways_to_reach_the_same_command_are_asked_too(world):
    for cmd in ("bash -c 'arepo take-out N12 --erase --who Andy --why x --preview abc'",
                "echo go; arepo take-out N12 --erase --who Andy --why x --preview abc && arepo check"):
        a = world["ask"]("terminal", {"command": cmd})
        assert action(a) == "approve" and "for good" in a["message"], cmd
    a = world["ask"]("terminal", {"command": "arepo take-out 'N12 --erase --who Andy --why \"unclosed"})
    assert action(a) in ("approve", "block")                                  # an unreadable call is never waved through
    assert action(world["ask"]("terminal", {"command": "arepo take-out 'N12 --erase", }, env={"HERMES_YOLO_MODE": "1"})) == "block"


def test_a_take_out_aimed_at_another_record_is_refused_not_asked(world):
    a = world["ask"]("terminal", {"command": ERASE + " --db /tmp/other.db"})
    assert action(a) == "block"


def test_the_plug_has_no_erase_tool_and_the_command_line_is_the_one_route(lanes_db):
    """B7 item 1: the plug (the AI's tool list) offers no take-out, erase or finish of any kind."""
    import asyncio
    from arepo.plug import build_server
    names = {t.name for t in asyncio.run(build_server(lanes_db).list_tools())}
    assert names and not [n for n in names if any(w in n for w in ("erase", "take_out", "takeout", "finish_take", "bring_back"))], names
