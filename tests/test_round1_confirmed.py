"""Recheck the non-MCP parts of two prior fixes whose original tests also invoke the hanging plug dispatcher."""
from pathlib import Path

import pytest

from arepo import drafts, evidence, fronts, lanes
from arepo.db import ArepoError, connect
from arepo.movein import move_in
from arepo.review import review


def test_stage_a_file_scope_and_unchanged_kind_still_hold(lanes_db, tmp_path):
    con = connect(lanes_db)
    case = Path(lanes_db).parent
    outside = tmp_path / "outside.txt"
    outside.write_text("Fictional contents")
    messages = []
    for p in (outside, tmp_path / "absent.txt"):
        with pytest.raises(ArepoError) as exc:
            drafts.locate(con, str(p), allow_outside=False)
        messages.append(str(exc.value).replace(str(p), "PATH"))
    assert messages[0] == messages[1]
    with pytest.raises(ArepoError, match="case database"):
        drafts.locate(con, lanes_db, allow_outside=False)
    one, two = case / "one.txt", case / "two.txt"
    one.write_text("First version")
    two.write_text("Second version")
    shortcut = case / "shortcut.txt"
    shortcut.symlink_to(one)
    with pytest.raises(ArepoError, match="shortcut"):
        drafts.locate(con, str(shortcut), allow_outside=False)
    did = drafts.add_draft(con, title="Letter", kind="letter", file_path="one.txt", who="Owner")["draft_id"]
    assert drafts.add_draft_file(con, did, file_path="two.txt", kind="letter", why="Revised", who="Owner")["file_no"] == 2


def test_stage_a_front_recency_includes_evidence_and_drafts(lanes_db, monkeypatch):
    con = connect(lanes_db)
    move_in(con, who="Owner")
    fronts.hang_on_front(con, "FR1", ["L2"], who="Owner")
    did = drafts.add_draft(con, title="Letter", kind="letter", front_id="FR2", who="Owner")["draft_id"]
    monkeypatch.setattr(lanes, "now", lambda: "2027-03-01T00:00:00+00:00")
    evidence.update_evidence(con, "L2", state="asked for", why="Requested", who="Owner")
    drafts.update_draft(con, did, status="sent", why="Sent", who="Owner", ticked=True)   # the owner's yes (his rule, 11 November 2026)
    result = {f["front_id"]: f for f in review(con, as_of="2027-03-02T00:00:00+00:00")["fronts"]}
    assert "L2" in result["FR1"]["moved_recently"]
    assert did in result["FR2"]["moved_recently"]
    assert not any("has moved" in flag for f in result.values() for flag in f["flags"])
