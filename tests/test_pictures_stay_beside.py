"""Andy's blanket rule, 18 November 2026: "images ignored ... text in the record not images". A picture inside an email stays on
file beside the email and is not made a document. Made-up data only."""
import io
import os
import time
from pathlib import Path

import pytest

from arepo import arrivals
from arepo.arrivals import arrive, arrive_inbox
from arepo.check import run_check
from arepo.db import connect
from arepo.filing import inbox_left
from test_arrivals_r116 import _logs, _mail, _noisy_png_att, _png_att, _text_att, stand_in      # noqa: the made-up emails and the stand-in PDF maker


@pytest.fixture(autouse=True)
def the_rule_as_it_is_live(monkeypatch):
    monkeypatch.setattr(arrivals, "PICTURES", False)


def test_a_picture_inside_an_email_stays_on_file_beside_it_and_is_not_made_a_document(lanes_db, stand_in):
    folder = os.path.dirname(lanes_db)
    _mail(folder, name="pics.eml", subject="Two pictures and a note", mid="<pics@example.com>",
          attachments=[_png_att("logo.png", "red"), _noisy_png_att("big.png"), _text_att("notes.txt", "Made-up notes.\n")])
    con = connect(lanes_db)
    had = con.execute("SELECT count(*) FROM documents").fetchone()[0]
    res = arrive(con, "Inbox/pics.eml", who="Hermes")
    files = sorted(os.path.basename(d["file"]) for d in res["in_tray"])
    assert files == ["pics attachment notes.pdf", "pics email.pdf"], files                      # the email and its text; no picture
    assert con.execute("SELECT count(*) FROM documents").fetchone()[0] == had + 2
    assert sorted(n["file"] for n in res["not_taken"]) == ["pics attachment big.png", "pics attachment logo.png"]
    assert all("is a picture" in n["why"] and "kept on file beside the email" in n["why"] for n in res["not_taken"])
    assert sorted(k["group"] for k in res["kept_beside"]) == ["picture", "picture"]
    kept = [l for l in _logs(con) if l.get("kept_beside")][-1]["kept_beside"]
    assert len(kept) == 2 and all(os.path.isfile(os.path.join(folder, *k["at"].split("/"))) for k in kept)     # on file, and logged
    assert run_check(con)[1] == 0
    assert not [r for r in inbox_left(con)["items"] if r["file"].endswith(".png") and r["what"] == "not in the record"]


def test_a_picture_that_arrives_on_its_own_is_still_taken(lanes_db, stand_in):
    from PIL import Image
    folder = os.path.dirname(lanes_db)
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), "blue").save(buf, "PNG")
    (Path(folder) / "Inbox").mkdir(exist_ok=True)
    (Path(folder) / "Inbox" / "a screenshot.png").write_bytes(buf.getvalue())
    con = connect(lanes_db)
    assert len(arrive(con, "Inbox/a screenshot.png", who="Hermes")["in_tray"]) == 1


def test_the_whole_inbox_run_and_its_dry_run_agree_and_count_the_pictures(lanes_db, stand_in):
    folder = os.path.dirname(lanes_db)
    for i, atts in enumerate(([_png_att("badge.png", "green")], [_noisy_png_att("photo.png"), _text_att("list.txt", "Made-up list.\n")], [])):
        p = _mail(folder, name=f"m{i}.eml", subject=f"Made-up message {i}", mid=f"<m{i}@example.com>", attachments=atts)
        os.utime(p, (time.time() - 3600,) * 2)
    con = connect(lanes_db)
    dry = arrive_inbox(con, who="Hermes", dry_run=True)["counts"]
    assert dry["attachments"]["picture"] == 2 and dry["attachments"]["document"] == 0 and dry["documents"] == 4
    real = arrive_inbox(con, who="Hermes")["counts"]
    for key in ("taken", "documents", "copies", "kept_beside", "failed"):
        assert dry[key] == real[key], key
    assert real["kept_beside"]["picture"] == 2 and real["documents"] == 4 and real["failed"] == 0 and run_check(con)[1] == 0


def test_the_switch_takes_pictures_again(lanes_db, stand_in, monkeypatch):
    monkeypatch.setattr(arrivals, "PICTURES", True)
    folder = os.path.dirname(lanes_db)
    _mail(folder, name="pics.eml", subject="One picture", mid="<one@example.com>", attachments=[_noisy_png_att("big.png")])
    con = connect(lanes_db)
    res = arrive(con, "Inbox/pics.eml", who="Hermes")
    assert sorted(os.path.basename(d["file"]) for d in res["in_tray"]) == ["pics attachment big.png", "pics email.pdf"]
