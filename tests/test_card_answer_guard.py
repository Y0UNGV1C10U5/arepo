"""R162: a decision-edit that records, as Andy's, exactly what he answered on a decision card in the same chat needs no second card.

Andy, 24 November 2026: he answered a decision card ("Record your two answers in the record? Yes"), then got the guard's approval
card for each decision-edit as well: "ill approve if u can fix the problem". The guard reads the chat's own saved copy (the WebUI's
<session id>.json, which the AI's box can't reach) and lets the call through only when the card's code, the item, its question and
his answer all match, --who names him, and the call changes nothing else. Anything else keeps the card. Made-up chats only.
"""
import copy
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
GUARD = ROOT / "hermes" / "record_guard.py"
spec = importlib.util.spec_from_file_location("card_answer_guard_under_test", GUARD)
core = importlib.util.module_from_spec(spec)
sys.modules["card_answer_guard_under_test"] = core
spec.loader.exec_module(core)

SID = "abc123chat"
CARD = ("Decision card 1xr0zop (Broader strategy, 24 November):\n"
        "1 — Serve Set Three this week, by email to Burke and Musick Peeler?\n"
        "↳ Answer: Yes\n"
        "2 — Mediation: ask Cameron for a February date instead of chasing the January ones?\n"
        "↳ Answer: Ask for February\n"
        "3 — Start planning deposition notices for early February?\n"
        "↳ Answer: Yes")
LONG = ("Decision card wb2mkl (Set Three: next choices):\n"
        "3 — The three requests about specific events (the 9 November police call, the balcony entry): keep in Set…\n"
        "↳ Answer: Hold for depositions\n"
        "4 — Mediator's note?\n"
        "↳ Answer: Yes · note: only after the January rulings")

ONE = ('arepo decision-edit Q6 --answer "Decision card 1xr0zop (Broader strategy, 24 November), item 1 — '
       '\\"Serve Set Three this week, by email to Burke and Musick Peeler?\\" Answer: Yes" --who "Andy" '
       '--why "Andy answered on the decision card of 24 November 2026."')
TWO = ('arepo decision-edit Q7 --answer "Decision card 1xr0zop (Broader strategy, 24 November), item 2 — '
       '\\"Mediation: ask Cameron for a February date instead of chasing the January ones?\\" Answer: Ask for February" '
       '--who Andy --why card')
THREE_LONG = ('arepo decision-edit Q9 --answer "Decision card wb2mkl, item 3 — The three requests about specific events '
              '(the 9 November police call, the balcony entry): keep in Set Three, or hold them for the depositions? '
              'Answer: Hold for depositions" --who Andy --why card')


@pytest.fixture
def chats(tmp_path):
    folder = tmp_path / "sessions"
    folder.mkdir()
    (folder / f"{SID}.json").write_text(json.dumps({
        "session_id": SID,
        "messages": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": CARD},
                     {"role": "user", "content": CARD}],
        "pending_user_message": LONG}), encoding="utf-8")
    (folder / "otherchat99.json").write_text(json.dumps({"messages": [{"role": "user", "content": "hello"}]}), encoding="utf-8")
    return folder


def settings(tmp_path, chats=None):
    case = tmp_path / "case"
    case.mkdir(exist_ok=True)
    (case / "CASE.db").write_bytes(b"")
    profile = tmp_path / "profile"
    (profile / "skills").mkdir(parents=True, exist_ok=True)
    (profile / "config.yaml").write_text(
        "model:\n  default: x\napprovals:\n  mode: smart\n"
        f"mcp_servers:\n  arepo:\n    command: arepo\n    args: [plug, --db, {json.dumps(str(case / 'CASE.db'))}]\n", encoding="utf-8")
    raw = {"case_roots": [str(case)], "profile_dir": str(profile), "state_dir": str(tmp_path / "state"),
           "log": str(tmp_path / "guard.log")}
    if chats is not None:
        raw["chat_files"] = str(chats)
    return core.Settings(copy.deepcopy(raw))


def answer(s, command, session=SID):
    got, _ = core.decide({"tool_name": "terminal", "tool_input": {"command": command}, "session_id": session,
                          "approvals_bypassed": False}, s, {})
    return (got or {}).get("action", "none")


@pytest.mark.parametrize("command", [ONE, TWO, THREE_LONG, ONE + " && " + TWO, ONE + "; " + TWO,
                                     ONE.replace('--who "Andy"', "--who=Andy"), ONE + " --status answered"])
def test_his_card_answer_recorded_word_for_word_needs_no_card(tmp_path, chats, command):
    s = settings(tmp_path, chats)
    assert answer(s, command) == "none"
    log = (tmp_path / "guard.log").read_text(encoding="utf-8")
    assert "let decision-edit through with no card" in log and "decision card" in log


@pytest.mark.parametrize("command", [
    ONE.replace("Answer: Yes", "Answer: No"),                        # not what he said
    ONE.replace("1xr0zop", "1xr0zoq"),                               # another card
    ONE.replace("item 1 ", "item 3 "),                               # another item (its question differs)
    ONE.replace("Serve Set Three", "Drop Set Three"),                # another question
    ONE + ' --question "something else"',                            # rewrites the question too
    ONE + " --blocks D9",                                            # rewrites what it holds up
    ONE + " --status dropped",                                       # drops it
    ONE.replace('--who "Andy"', '--who "Hermes"'),                   # not recorded as his
    ONE.replace("arepo decision-edit", "A=decision-edit; arepo $A"), # the verb worked out as it runs
    ONE + " && " + ONE.replace("Answer: Yes", "Answer: No"),         # one right, one wrong
    ONE + " && arepo accept PR-12 --who Andy --why x",               # a tick rides along
    'arepo decision-edit Q10 --answer "Decision card wb2mkl, item 4 — Mediator\'s note? Answer: Yes" --who Andy --why card',  # his note
    'arepo decision-edit Q6 --answer "Andy said yes" --who Andy --why card',                                                 # no card named
])
def test_anything_else_keeps_the_card(tmp_path, chats, command):
    assert answer(settings(tmp_path, chats), command) == "approve"


def test_another_chat_or_no_chat_file_keeps_the_card(tmp_path, chats):
    s = settings(tmp_path, chats)
    assert answer(s, ONE, session="otherchat99") == "approve"
    assert answer(s, ONE, session="nochatfile1") == "approve"
    assert answer(s, ONE, session="../" + SID) == "approve"


def test_off_without_the_setting(tmp_path, chats):
    assert answer(settings(tmp_path), ONE) == "approve"


def test_answers_with_approvals_off_still_refused(tmp_path, chats):
    s = settings(tmp_path, chats)
    got, _ = core.decide({"tool_name": "terminal", "tool_input": {"command": ONE + " && arepo accept PR-1 --who Andy --why x"},
                          "session_id": SID, "approvals_bypassed": True}, s, {})
    assert got["action"] == "block"


def test_a_card_answer_the_ai_wrote_itself_does_not_count(tmp_path, chats):
    """The assistant's own text carrying the card's words is not Andy's: only user turns count."""
    folder = chats
    (folder / "aionly1234.json").write_text(json.dumps({"messages": [{"role": "assistant", "content": CARD}]}), encoding="utf-8")
    assert answer(settings(tmp_path, chats), ONE, session="aionly1234") == "approve"
