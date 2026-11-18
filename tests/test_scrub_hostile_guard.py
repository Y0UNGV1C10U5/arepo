"""Scrubbing the backups for good, the guard (R101 scrub, design B6). `arepo scrub-backups ...` rewrites backups for good, so it is the
owner's: its own card, asked for each exact call, refused when nobody would be asked, through every wrapper the plain take-out is read
through; `arepo scrub-backups-preview` only reads. The commands are only judged, never run. Made-up folders only."""
import pytest

from test_guard_wrappers import FORMS, FOLLOWED, judge  # noqa: F401
from test_record_guard import action, world  # noqa: F401

GATED = {
    "scrub": ("arepo", "scrub-backups", "--taken-out N12 --who Andy --why x --preview abc"),
    "scrub-two": ("arepo", "scrub-backups", "--taken-out N12 L22 --who Andy --why x --preview abc"),
    "scrub-backup-names": ("arepo", "scrub-backups", "--taken-out N12 --who Andy --why x --preview abc --backup a.db.gz b.db.gz"),
    "scrub-record": ("arepo", "scrub-backups", "--taken-out N12 --who Andy --why x --preview abc --also-record old.db"),
    "scrub-flag-first": ("arepo", "scrub-backups", "--who Andy --taken-out N12 --why x --preview abc"),
    "scrub-python-m": ("python -m arepo", "scrub-backups", "--taken-out N12 --who Andy --why x --preview abc"),
}
KEYS = list(GATED)
BARE = ("approve", "block")


def fill(template, which):
    p, sub, rest = GATED[which]
    c = f"{p} {sub} {rest}".rstrip()
    return (template.replace("@CB@", c.replace("N12", "{}")).replace("@C@", c).replace("@P@", p).replace("@S@", sub).replace("@R@", rest))


def _cases():
    for which in KEYS:
        for i, form in enumerate(FORMS):
            yield pytest.param(which, form, id=f"{which}-{i:03d}-" + form.replace("\n", "\\n")[:40])


@pytest.mark.parametrize("which, form", _cases())
def test_every_wrapped_scrub_is_asked_and_refused_with_nobody_to_ask(judge, which, form):
    cmd = fill(form, which)
    assert judge(cmd) == BARE, cmd


@pytest.mark.parametrize("form", FOLLOWED, ids=[f"{i:03d}-" + f.replace("\n", "\\n")[:40] for i, f in enumerate(FOLLOWED)])
def test_a_followed_scrub_has_the_scrub_card(judge, form):
    a, message = judge.one(fill(form, "scrub"))
    assert a == "approve"
    assert "backups" in message and "for good" in message, message


@pytest.mark.parametrize("form", FOLLOWED, ids=[f"{i:03d}-" + f.replace("\n", "\\n")[:48] for i, f in enumerate(FOLLOWED)])
def test_a_wrapped_scrub_pointed_at_another_database_is_refused(judge, form):
    cmd = fill(form, "scrub").replace("--preview abc", "--preview abc --db /tmp/other.db", 1)
    assert judge(cmd) == ("block", "block"), cmd


# the shell forms the task names, spelled out (also covered by FORMS above)
@pytest.mark.parametrize("cmd", [
    "bash -c 'arepo scrub-backups --taken-out N12 --who Andy --why x --preview abc'",
    "sh -c 'arepo scrub-backups --taken-out N12 --who Andy --why x --preview abc'",
    "env arepo scrub-backups --taken-out N12 --who Andy --why x --preview abc",
    "env X=1 sh -c \"arepo scrub-backups --taken-out N12 --who Andy --why x --preview abc\"",
    "xargs arepo <<< 'scrub-backups --taken-out N12 --who Andy --why x --preview abc'",
    "echo scrub-backups | xargs arepo",
    "echo N12 | xargs -I{} arepo scrub-backups --taken-out {} --who Andy --why x --preview abc",
    "xargs -n1 arepo scrub-backups --who Andy --why x --preview abc --taken-out <<< N12",
    "echo '--taken-out N12' | xargs arepo scrub-backups --who Andy --why x --preview abc",
    "a=scrub; arepo ${a}-backups --taken-out N12 --who Andy --why x --preview abc",
    "arepo scrub-b\"\"ackups --taken-out N12 --who Andy --why x --preview abc",
    "arepo 'scrub-backups' --taken-out N12 --who Andy --why x --preview abc",
    "A=1 arepo scrub-backups --taken-out N12 --who Andy --why x --preview abc",
    "python -m arepo scrub-backups --taken-out N12 --who Andy --why x --preview abc",
    "nohup arepo scrub-backups --taken-out N12 --who Andy --why x --preview abc &",
    "timeout 600 arepo scrub-backups --taken-out N12 --who Andy --why x --preview abc",
    "{ arepo scrub-backups --taken-out N12 --who Andy --why x --preview abc; }",
    "for i in 1; do arepo scrub-backups --taken-out N12 --who Andy --why x --preview abc; done",
    "find . -maxdepth 0 -exec arepo scrub-backups --taken-out N12 --who Andy --why x --preview abc \\;",
])
def test_the_named_wrapped_spellings_are_asked_and_refused_with_nobody(judge, cmd):
    assert judge(cmd) == BARE, cmd


def test_a_scrub_pointed_at_a_record_that_is_not_the_plugs_is_refused_not_asked(judge):
    assert judge("arepo --db CASE.db scrub-backups --taken-out N12 --who Andy --why x --preview abc") == ("block", "block")
    assert judge("arepo scrub-backups --taken-out N12 --who Andy --why x --preview abc --db /tmp/other.db") == ("block", "block")


def test_the_scrub_card_says_it_rewrites_backups_for_good_and_names_the_numbers(world):
    a = world["ask"]("terminal", {"command": "arepo scrub-backups --taken-out N12 L22 --who Andy --why x --preview abc --backup one.db.gz --also-record old.db"})
    assert action(a) == "approve"
    m = a["message"]
    assert "rewrite the case record's older backups for good" in m and "N12, L22" in m
    assert "no longer hold" in m and "can't be undone" in m and "the old copy of each backup it rewrites is gone" in m
    assert "one.db.gz" in m and "old.db" in m                      # the files the call names are on the card
    assert "nothing is deleted" not in m and "Allow once only if Hermes showed you the preview and you said yes to exactly this" in m
    assert a["rule_key"].startswith("record-guard-")


def test_the_scrub_card_says_so_when_it_names_no_file(world):
    m = world["ask"]("terminal", {"command": "arepo scrub-backups --taken-out N12 --who Andy --why x --preview abc"})["message"]
    assert "every backup that holds them" in m and "no older record" in m


def test_scrub_is_refused_when_nobody_would_be_asked(world):
    for cmd in ("arepo scrub-backups --taken-out N12 --who Andy --why x --preview abc",
                "python -m arepo scrub-backups --taken-out N12 --who Andy --why x --preview abc",
                "bash -c 'arepo scrub-backups --taken-out N12 --who Andy --why x --preview abc'"):
        assert action(world["ask"]("terminal", {"command": cmd})) == "approve", cmd
        assert action(world["ask"]("terminal", {"command": cmd}, env={"HERMES_YOLO_MODE": "1"})) == "block", cmd


def test_each_scrub_is_asked_on_its_own_exact_call(world):
    ask = world["ask"]
    base = "arepo scrub-backups --taken-out N12 --who Andy --why x --preview abc"
    one = ask("terminal", {"command": base})["rule_key"]
    assert ask("terminal", {"command": base.replace("N12", "N13")})["rule_key"] != one
    assert ask("terminal", {"command": base.replace("abc", "abd")})["rule_key"] != one
    assert ask("terminal", {"command": base + " --also-record old.db"})["rule_key"] != one
    assert ask("terminal", {"command": base})["rule_key"] == one
    erase = ask("terminal", {"command": "arepo take-out N12 --erase --who Andy --why x --preview abc"})["rule_key"]
    assert erase != one                                            # "always" on an erase never waves through a scrub
    assert ask("terminal", {"command": "arepo take-out N12 --who Andy --why x --preview abc"})["rule_key"] != one


def test_the_preview_only_reads_even_through_wrappers(judge):
    for read in ("arepo scrub-backups-preview --taken-out N12 L22", "arepo scrub-backups-preview --taken-out N12 --backup a.db.gz",
                 "python -m arepo scrub-backups-preview --taken-out N12"):
        for form in ("@C@", "{ @C@; }", "( @C@ )", "env X=1 @C@", "bash -c '@C@'", "sh -c '@C@'", "timeout 5 @C@", "nohup @C@ &"):
            assert judge(form.replace("@C@", read)) == ("go", "go"), (form, read)


@pytest.mark.parametrize("spelling", [
    "arepo scrub-backup --taken-out N12 --who Andy --why x --preview abc",
    "arepo scrub-backups-preview --taken-out N12; arepo scrub-backups --taken-out N12 --who Andy --why x --preview abc",
    "arepo scrub-backups-preview --taken-out N12 && arepo scrub-backups --taken-out N12 --who Andy --why x --preview abc",
])
def test_a_misspelt_name_is_the_commands_own_error_and_a_chained_scrub_is_still_asked(judge, spelling):
    a, bare = judge(spelling)
    if "scrub-backup " in spelling:
        return                                               # not a command (argparse refuses it); the guard needs no card for a name that does nothing
    assert (a, bare) == BARE, spelling


def test_what_looks_like_a_scrub_in_text_only_is_not_asked(judge):
    for cmd in ("echo 'arepo scrub-backups --taken-out N12' > /dev/null", "grep -rn 'scrub-backups' docs", "git commit -m 'document scrub-backups'"):
        assert judge(cmd) == ("go", "go"), cmd


def test_the_command_does_not_accept_an_abbreviation_of_its_own_name():
    from arepo import cli
    for name in ("scrub-back", "scrub", "scrub-backup"):
        with pytest.raises(SystemExit) as e:
            cli.main([name, "--taken-out", "N12", "--who", "Andy", "--why", "x", "--db", "/nonexistent/none.db"])
        assert e.value.code == 2, name


def test_the_scrub_card_tells_him_an_earlier_format_backup_is_brought_up_and_what_the_flag_adds(world):
    """An earlier-format backup is brought up to the current format as part of the scrub (the older Arepo can't open it afterwards); with
    --bring-up-older-records an older record named with --also-record is too. The card says so, and the flag changes the call's key."""
    base = "arepo scrub-backups --taken-out N12 --who Andy --why x --preview abc --also-record old.db"
    a = world["ask"]("terminal", {"command": base})
    m = a["message"]
    assert "earlier format" in m and "brought up to the current format" in m and "older Arepo can no longer open" in m
    assert "without --bring-up-older-records" in m and "old.db" in m and "is refused" in m              # without the flag an older record is refused
    b = world["ask"]("terminal", {"command": base + " --bring-up-older-records"})
    assert "--bring-up-older-records" in b["message"] and "old.db" in b["message"] and "brought up to the current format" in b["message"]
    assert "is refused" not in b["message"] and b["rule_key"] != a["rule_key"]
