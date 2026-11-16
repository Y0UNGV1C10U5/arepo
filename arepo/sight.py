"""Andy's rule, 11 November 2026: nothing leaves his sight without his yes.

In his words: "unfilled means gone ... anything that is never mentioned again that lives in a database that i dont look at is
gone". So nothing done through the plug can take an item out of play: marking a note parked, a dead end, done, in the record or
merged; marking evidence held; changing a front's aim or state; superseding a ruling; dropping a decision. Each of those runs
only from the command line (arepo note-edit, note-merge, evidence-edit, front-edit, ruling-edit, decision-edit), which the record
guard puts to Andy before it runs, and only after the AI has shown him the item in full. Taking anything off a front is the same
(arepo take-off, or draft-edit to move a draft to another front): recorded as its own change, the link kept. Bringing something
back into play is never held up.

The second rule, his yes the same day: nothing is recorded as his without his yes. His reading of a contested mark, his
decision between two readings, a ruling in force (its words, when and where he made it), his answer to a decision owed, and a
paper marked sent, served or filed each say what Andy saw, decided, said or did. The plug files a ruling as 'waiting on
Andy' and a draft as a draft; anything that would make it his runs only from the command line, which the guard puts to him."""
from .db import ArepoError

RULE = "Andy's rule: nothing leaves his sight without his yes."
YOURS = "Andy's rule: nothing is recorded as his without his yes."


def refuse(change: str, item_id: str, command: str, effect: str = "") -> None:
    """Stop a change that would take item_id out of play (or change what a front is for), and say exactly how it can be done
    with Andy's yes."""
    effect = effect or f"takes {item_id} out of play"
    raise ArepoError(f"{RULE} {change} {effect}, so it isn't done from here, and nothing was changed. Show Andy "
                     f"{item_id} in full, in its actual words, and say what the change would do. If he says yes, run `{command}` in "
                     "the terminal; the record guard asks him before it runs.")


def not_his_yet(clause: str, item_id: str, command: str) -> None:
    """Stop a change that would record something as Andy's (clause says what it would record), and say exactly how it can be
    done with his yes."""
    raise ArepoError(f"{YOURS} {clause}, so it isn't done from here, and nothing was changed. Show Andy exactly what would be "
                     f"recorded for {item_id}, in its actual words. If he says it's right, run `{command}` in the terminal; the "
                     "record guard asks him before it runs.")


def quoted(s: str) -> str:
    """A command-line argument, quoted for the shell."""
    return '"' + (s or "").replace("\\", "\\\\").replace('"', '\\"') + '"'
