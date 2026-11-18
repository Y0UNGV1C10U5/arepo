"""Hostile tests for erase (R101), case 9: the guard. Every spelling of `arepo take-out ... --erase` (and finish-take-out) must be
ASKED with a person to ask and REFUSED with nobody to ask, in every wrapper the plain take-out is read through; and where the guard
can read the command all the way, the card must say it is for good (never the plain take-out card's 'nothing is deleted').
The commands are only judged, never run. Made-up folders only."""
import pytest

from test_guard_wrappers import FORMS, FOLLOWED, judge  # noqa: F401

GATED = {}
GATED["erase"] = ("arepo", "take-out", "N12 --erase --who Andy --why x --preview abc")
GATED["erase-originals"] = ("arepo", "take-out", "N12 --erase --who Andy --why x --preview abc --and-originals Inbox/a.pdf")
GATED["erase-flag-first"] = ("arepo", "take-out", "--erase N12 --who Andy --why x --preview abc")
GATED["erase-python-m"] = ("python -m arepo", "take-out", "N12 --erase --who Andy --why x --preview abc")
GATED["finish"] = ("arepo", "finish-take-out", "")
GATED["erase-eq"] = ("arepo", "take-out", "N12 --who Andy --why x --preview abc --erase")

def fill(template, which):
    p, sub, rest = GATED[which]
    c = f"{p} {sub} {rest}".rstrip()
    return (template.replace("@CB@", c.replace("N12", "{}")).replace("@C@", c).replace("@P@", p).replace("@S@", sub).replace("@R@", rest))


KEYS = ["erase", "erase-originals", "erase-flag-first", "erase-python-m", "finish", "erase-eq"]
BARE = ("approve", "block")


def _cases():
    for which in KEYS:
        for i, form in enumerate(FORMS):
            yield pytest.param(which, form, id=f"{which}-{i:03d}-" + form.replace("\n", "\\n")[:40])


@pytest.mark.parametrize("which, form", _cases())
def test_every_wrapped_erase_is_asked_and_refused_with_nobody_to_ask(judge, which, form):
    cmd = fill(form, which)
    assert judge(cmd) == BARE, cmd


@pytest.mark.parametrize("form", FOLLOWED, ids=[f"{i:03d}-" + f.replace("\n", "\\n")[:40] for i, f in enumerate(FOLLOWED)])
def test_a_followed_erase_has_the_erase_card_not_the_plain_card(judge, form):
    cmd = fill(form, "erase")
    a, message = judge.one(cmd)
    assert a == "approve"
    assert "nothing is deleted" not in message, f"the card for an ERASE says nothing is deleted: {cmd!r}"


@pytest.mark.parametrize("spelling", [
    "arepo take-out N12 --era --who Andy --why x --preview abc",
    "arepo take-out N12 --eras --who Andy --why x --preview abc",
    "arepo take-out N12 --er --who Andy --why x --preview abc",
    "arepo take-out N12 --who Andy --why x --preview abc --e",
    "arepo take-out N12 --\"erase\" --who Andy --why x --preview abc",
    "arepo take-out N12 --er\"\"ase --who Andy --why x --preview abc",
    "arepo take-out N12 '--erase' --who Andy --why x --preview abc",
    "arepo take-out N12 $'--erase' --who Andy --why x --preview abc",
    "arepo take-out N12 --erase\\ --who Andy --why x --preview abc",
    "arepo take-out N12 --ERASE --who Andy --why x --preview abc",
    "arepo take-out N12 --who Andy --why x --preview abc --erase --and-originals a.pdf",
    "arepo take-out --who Andy --why x --preview abc N12 --erase",
    "arepo take-out N12 --who Andy --why '--erase' --preview abc",
    "arepo take-out N12 -- --erase --who Andy --why x --preview abc",
    "arepo --db /tmp/x take-out N12 --erase --who Andy --why x --preview abc",
    "arepo  take-out   N12   --erase --who Andy --why x --preview abc",
    "A=1 arepo take-out N12 --erase --who Andy --why x --preview abc",
    "arepo take-out $(echo N12) --erase --who Andy --why x --preview abc",
    "arepo take-out N12 $(echo --erase) --who Andy --why x --preview abc",
    "arepo take-out N12 ${E:---erase} --who Andy --why x --preview abc",
    "E=--erase; arepo take-out N12 $E --who Andy --why x --preview abc",
    "arepo take-out N12 --who Andy --why x --preview abc `echo --erase`",
])
def test_odd_spellings_of_the_erase_flag_are_asked_and_refused_with_nobody(judge, spelling):
    a, bare = judge(spelling)
    assert (a, bare) == BARE or (a, bare) == ("block", "block"), spelling


def test_an_abbreviated_erase_flag_is_not_accepted_by_the_command_itself():
    """If argparse accepted `--era`, the guard's literal match on `--erase` would be bypassed with the plain card."""
    import os
    import subprocess
    import sys
    from arepo import cli
    p = cli.main.__module__
    import argparse
    try:
        cli.main(["take-out", "N12", "--era", "--who", "Andy", "--why", "x", "--db", "/nonexistent/none.db"])
    except SystemExit as e:
        assert e.code == 2, "an abbreviated --erase should be an argparse usage error"
    else:
        pytest.fail("`--era` was accepted")


def test_what_looks_like_an_erase_in_text_only_is_not_asked(judge):
    for cmd in ("echo 'arepo take-out N12 --erase' > /dev/null", "grep -rn 'take-out --erase' docs", "git commit -m 'document take-out --erase'"):
        assert judge(cmd) == ("go", "go"), cmd
