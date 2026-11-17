"""Taking things out of view, step (b) (R101): the preview is a plain read. The database file is the same afterwards, and it lists
the rows, what rests on them, the files and a fingerprint. Made-up data only."""
import hashlib
import os

import pytest

from arepo import drafts as dr
from arepo import notes as wb
from arepo.cli import main
from arepo.db import ArepoError, connect
from arepo.movein import move_in


@pytest.fixture
def kept(lanes_db, monkeypatch):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    monkeypatch.setenv("AREPO_DB", lanes_db)
    return con, lanes_db


def _file_sha(path) -> str:
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def _note(con, title="Quokka ferry theory", body="The zorblax ferry schedule was altered after the tenant's complaint was received.", **kw):
    return wb.add_note(con, kind="lead", title=title, body=body, who="Hermes", **kw)


# ------------------------------------------------------------------------------------------------------------------ (b) the preview
def test_the_preview_changes_nothing_and_says_what_would_be_touched(kept, capsys):
    from arepo.hidden import preview
    con, db = kept
    n = _note(con, links=["FR1"])
    other = _note(con, title="Follow up", body="Ask about it.", links=[n])
    folder = os.path.dirname(db)
    with open(os.path.join(folder, "Draft.txt"), "w") as f:
        f.write("a made-up draft file")
    d = dr.add_draft(con, title="Letter to the manager", kind="letter", who="Hermes", file_path="Draft.txt")["draft_id"]
    con.commit()
    con.close()
    before = _file_sha(db)
    con = connect(db)
    p = preview(con, [n, d])
    con.close()
    items = {i["id"]: i for i in p["items"]}
    assert items[n]["kind"] == "working note" and items[n]["rows"]["notes"] == 1 and items[n]["rows"]["note_versions"] >= 1
    assert [r["id"] for r in items[n]["rests_on_it"]] == [other] and items[n]["rests_on_it"][0]["side"] == "workbench"
    assert items[d]["kind"] == "draft" and items[d]["files"] and items[d]["files"][0]["there"] is True
    assert len(p["preview_sha256"]) == 64
    assert _file_sha(db) == before                                                  # not one byte of the database changed
    assert main(["take-out-preview", n, d]) == 0 and _file_sha(db) == before        # nor from the command line
    printed = capsys.readouterr().out
    assert p["preview_sha256"] in printed and "working note" in printed and "zorblax" not in printed   # no words of it
    con = connect(db)
    with pytest.raises(ArepoError, match="nothing numbered N9999"):
        preview(con, ["N9999"])


def test_a_page_goes_out_with_its_document_not_alone(kept):
    from arepo.hidden import preview
    con, db = kept
    stamp = con.execute("SELECT stamp FROM pages LIMIT 1").fetchone()[0]
    with pytest.raises(ArepoError, match="goes out of view with its document"):
        preview(con, [stamp])
