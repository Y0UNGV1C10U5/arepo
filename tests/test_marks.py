"""Stage D: the third source for a contested mark, measured the INTAKE module's way. Made-up documents only."""
import json
import os
import shutil

import pytest

from arepo import intake as ik
from arepo import marks
from arepo.db import ArepoError, connect

pytestmark = pytest.mark.skipif(not all(shutil.which(t) for t in ik.TOOLS), reason="needs Poppler and Tesseract")
BOX = [0.08, 0.50, 0.55, 0.72]


def _signed(path, curve):
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(str(path), pagesize=letter)
    c.setFont("Helvetica", 14)
    c.drawString(72, 700, "Signed on the line below.")
    c.setLineWidth(2)
    c.bezier(*curve)
    c.line(72, 290, 300, 290)
    c.showPage()
    c.save()
    return str(path)


def _taken_to_a_mark(con, path, who="Hermes"):
    doc = ik.add_document(con, path, who=who)["doc_id"]
    stamp = ik.start(con, doc, who=who)["stamps"][0]
    ik.render(con, stamp, who=who)
    ik.look(con, stamp, who=who, page_type="native_text", marks=["signature_ink"], contested=True, note="A short typed page signed over a line.")
    ik.render(con, stamp, who=who, box=BOX)
    return stamp


def test_measuring_two_marks():
    from PIL import Image, ImageDraw
    a = Image.new("L", (400, 200), 255)
    ImageDraw.Draw(a).line([(20, 150), (80, 40), (140, 160), (220, 50), (300, 140)], fill=0, width=6)
    same = a.resize((800, 400))                                  # the same image, enlarged: a reused picture
    other = Image.new("L", (400, 200), 255)
    ImageDraw.Draw(other).line([(20, 60), (90, 150), (150, 40), (240, 160), (330, 70)], fill=0, width=4)
    m_same, m_other = marks.measure(a, same), marks.measure(a, other)
    assert m_same["overlap_iou"] > 0.85 and m_same["shape_ratio"] < 1.05
    assert m_other["overlap_iou"] < 0.5 < m_same["overlap_iou"]
    with pytest.raises(ArepoError, match="No ink"):
        marks.measure(a, Image.new("L", (100, 100), 255))


def test_the_third_source_finds_another_instance_and_measures_it(lanes_db):
    con = connect(lanes_db)
    inbox = os.path.join(os.path.dirname(lanes_db), "Inbox", "new")
    os.makedirs(inbox)
    curve = (90, 300, 140, 360, 180, 250, 240, 320)
    contested = _taken_to_a_mark(con, _signed(os.path.join(inbox, "notice.pdf"), curve))
    ik.read_mark(con, contested, who="Hermes", reading="J. Smith", load_bearing=True)
    assert ik.read_mark(con, contested, who="Andy", reading="J. Smyth", independent=True, ticked=True)["mark_status"].startswith("UNRESOLVED")
    twin = _taken_to_a_mark(con, _signed(os.path.join(inbox, "earlier letter.pdf"), curve))
    other = _taken_to_a_mark(con, _signed(os.path.join(inbox, "another letter.pdf"), (90, 330, 120, 250, 200, 360, 260, 270)))

    c = marks.candidates(con, contested)
    assert c["looking_for"] == ["signature"] and {x["stamp"] for x in c["candidates"]} == {twin, other}
    assert all(x["file_held"] for x in c["candidates"])

    look = marks.compare(con, contested, twin, who="Hermes")              # no box: the page, small, to find the mark
    assert "measurement" not in look and look["image"].size[0] < 1000 and "call compare_marks again" in look["next"]
    with pytest.raises(ArepoError, match="another page"):
        marks.compare(con, contested, contested, who="Hermes", other_box=BOX)

    near = marks.compare(con, contested, twin, who="Hermes", other_box=BOX)["measurement"]
    far = marks.compare(con, contested, other, who="Hermes", other_box=BOX)["measurement"]
    assert near["overlap_iou"] > 0.9 and near["ink_count_ratio"] < 1.1          # the same drawing: as a reused image would be
    assert far["overlap_iou"] < near["overlap_iou"] - 0.2
    logged = [json.loads(r[0]) for r in con.execute("SELECT detail_json FROM audit WHERE action = 'mark-compare' ORDER BY seq")]
    assert [d["other"] for d in logged] == [twin, other] and logged[0]["iou"] == near["overlap_iou"]
    res = ik.resolve_mark(con, contested, who="Andy", keep="primary", ticked=True,
                          how=f"compared with {twin} (overlap {near['overlap_iou']}, ink counts {near['ink_count_ratio']}x apart)")
    assert res["mark_status"].startswith("resolved by a third source")
    from arepo.check import run_check
    assert run_check(con)[1] == 0


def test_the_plug_shows_the_other_mark_and_its_measurement(lanes_db):
    import asyncio
    from arepo.plug import build_server
    con = connect(lanes_db)
    inbox = os.path.join(os.path.dirname(lanes_db), "Inbox", "new")
    os.makedirs(inbox)
    curve = (90, 300, 140, 360, 180, 250, 240, 320)
    contested = _taken_to_a_mark(con, _signed(os.path.join(inbox, "notice.pdf"), curve))
    twin = _taken_to_a_mark(con, _signed(os.path.join(inbox, "twin.pdf"), curve))
    srv = build_server(lanes_db)
    found = json.loads(asyncio.run(srv.call_tool("mark_candidates", {"stamp": contested})).content[0].text)["result"]
    assert found["candidates"][0]["stamp"] == twin
    content = asyncio.run(srv.call_tool("compare_marks", {"stamp": contested, "other_stamp": twin, "filed_by": "Hermes", "other_box": BOX})).content
    out = json.loads(content[0].text)["result"]
    assert out["measurement"]["overlap_iou"] > 0.9 and "image" not in out and content[1].type == "image"
