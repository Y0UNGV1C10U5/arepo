"""R101: the plug's own rules (what every AI connected to the record is told) say that Andy can take things out, that it is
never the AI's to do, and never that nothing can come out."""
from arepo import plug


def test_the_rules_say_things_can_come_out_and_never_by_the_ai():
    rules = plug.RULES
    assert "Nothing is ever deleted." not in rules
    twelve = [l for l in rules.split("\n") if l.startswith("12. ")]
    assert len(twelve) == 1 and "take-out" in twelve[0] and "never yours" in twelve[0] and "no tool here does it" in twelve[0]
    last = [l for l in rules.split("\n") if l.startswith("35. ")]
    assert len(last) == 1
    for words in ("take-out-preview", "out of view", "bring-back", "never tell the person that something can't come out"):
        assert words in last[0], words
    numbers = [int(l.split(".")[0]) for l in rules.split("\n") if l[:1].isdigit() and ". " in l[:4]]
    assert sorted(numbers) == list(range(1, 43)), numbers              # every rule once, nothing renumbered (19 to 23 sit under Intake; 36 to 39 are the four tables; 40 is the email headers; 41 is the hand-over tray; 42 is the case journal)


def test_the_plug_still_has_no_tool_that_takes_out_or_brings_back():
    import inspect
    src = inspect.getsource(plug)
    for name in ("def take_out", "def bring_back", "def erase", "def taken_out"):
        assert name not in src, name
