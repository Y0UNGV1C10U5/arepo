"""The third source for a contested mark (the INTAKE module's rule, built in stage D).

When two readings of a load-bearing mark differ, neither reader looking again settles it. So: find another instance of the
same mark elsewhere in the record (the same signature, stamp, initial or hand, on another document), make a close-up of it,
and measure the two. The measurement is the module's, and it's a measurement, not a view:
- each mark's ink box in pixels, its shape (width over height) and its ink pixel count;
- the best overlap of the two shapes once each is scaled to the same size, over a small shift search (intersection over
  union: the ink both share, over the ink either has).
A reused image overlaps at or near 1.0 with ink counts alike; two executions by one hand overlap far less (in the run that
wrote the rule, 0.177, with ink counts 1.88 apart). The numbers go in the log; the person decides, and resolve_mark records
which reading stands and how. Going back to another page's picture is a re-scan, allowed for a mark close-up and logged as
one (RE-SCAN TRIPPED). Pictures are kept in the case folder like intake's."""
from __future__ import annotations

import hashlib
import io
import os
import re

from .db import ArepoError, audit, begin_write, next_id, now
from .drafts import confined
from .hidden import not_hidden

GROUPS = {"signature": ("signature",), "stamp": ("stamp", "seal"), "handwriting": ("handwrit", "initial", "handwritten"),
          "tick": ("checkbox", "tick", "check box", "checkmark"), "circled token": ("circl",), "redaction": ("redact",)}
SIDE = 200          # each mark's ink is scaled so its longer side is this many pixels
PAD = 24            # room around it on the canvas, so a shift never pushes ink off the edge
SHIFT = 12          # the shift search: up to this many pixels each way
LOCATOR_DPI = 100
RULE = ("A reused image overlaps at or near 1.0 with ink counts alike; two executions by one hand overlap far less (in the run "
        "that wrote the rule, 0.177, with ink counts 1.88 apart). This is a measurement, not a view: say what the numbers are, and let "
        "the person decide which reading stands (resolve_mark, naming the other instance and the numbers).")
LOW_RES = ("Below 300 dpi at the source, stroke weight, clean edges or neutral colour are not evidence that a mark is a placed image "
           "rather than ink: report the numbers and draw no conclusion about how either mark was made.")


def groups_of(marks: str) -> set:
    m = (marks or "").lower()
    return {g for g, words in GROUPS.items() if any(w in m for w in words)}


def candidates(con, stamp: str, limit: int = 20) -> dict:
    """Pages elsewhere in the record whose looks record a mark of the same kind as the contested one: same document first,
    then pages whose file the record holds (so a close-up can be made), then the rest."""
    from .hidden import refuse_if_hidden
    refuse_if_hidden(con, (stamp or "").strip())
    p = con.execute("SELECT p.*, d.file_name FROM pages p JOIN documents d USING(doc_id) WHERE p.stamp = ?", ((stamp or "").strip(),)).fetchone()
    if not p:
        raise ArepoError(f"There's no page stamped {stamp}.")
    looks = con.execute("SELECT marks_present, mark_status FROM page_reviews WHERE page_id = ? ORDER BY review_id DESC", (p["page_id"],)).fetchall()
    want = set().union(*(groups_of(r["marks_present"]) for r in looks)) if looks else set()
    if not want:
        raise ArepoError(f"{stamp}'s looks don't record a signature, stamp, handwriting, tick, circled token or redaction, so there's "
                         "nothing to look for elsewhere.")
    found = {}
    for r in con.execute("SELECT r.marks_present, p.stamp, p.page_num, p.doc_id, d.file_name, d.held_at, d.file_path FROM page_reviews r "
                         "JOIN pages p USING(page_id) JOIN documents d USING(doc_id) WHERE p.page_id != ? AND r.marks_present IS NOT NULL AND "
                         + not_hidden("p.stamp") + " AND " + not_hidden("p.doc_id"),
                         (p["page_id"],)):
        shared = groups_of(r["marks_present"]) & want
        if not shared or r["stamp"] in found:
            continue
        held = bool(r["held_at"] and (" → " in r["held_at"] or os.path.isfile(r["held_at"]) or
                                      os.path.isfile(os.path.join(os.path.dirname(_db_path(con)), r["held_at"]))))
        found[r["stamp"]] = {"stamp": r["stamp"], "document": r["file_name"], "doc_id": r["doc_id"], "page": r["page_num"],
                             "marks_as_recorded": r["marks_present"], "same_kind": sorted(shared), "same_document": r["doc_id"] == p["doc_id"],
                             "file_held": held}
    ranked = sorted(found.values(), key=lambda c: (not c["same_document"], not c["file_held"], c["stamp"]))
    return {"stamp": p["stamp"], "looking_for": sorted(want), "count": len(ranked), "candidates": ranked[:max(1, min(int(limit), 100))],
            "how": ("Look at the likeliest (compare_marks with no box shows the whole page small, to find the mark), then compare_marks with "
                    "the mark's box. The same signer, stamp or hand is what counts; the kind of mark only narrows the search.")}


def _db_path(con) -> str:
    return con.execute("PRAGMA database_list").fetchone()[2]


def _otsu(gray) -> int:
    hist = gray.histogram()[:256]
    total = sum(hist)
    sum_all = sum(i * h for i, h in enumerate(hist))
    best, cut, w_b, sum_b = -1.0, 128, 0, 0
    for t in range(256):
        w_b += hist[t]
        if w_b == 0:
            continue
        w_f = total - w_b
        if w_f == 0:
            break
        sum_b += t * hist[t]
        m_b, m_f = sum_b / w_b, (sum_all - sum_b) / w_f
        between = w_b * w_f * (m_b - m_f) ** 2
        if between > best:
            best, cut = between, t
    return cut


def ink(image) -> dict:
    """The ink in a close-up: its box in pixels, its shape and its pixel count, from a threshold the picture itself sets."""
    from PIL import Image
    gray = image.convert("L")
    t = _otsu(gray)
    mask = gray.point(lambda v: 255 if v <= t else 0).convert("1")
    box = mask.getbbox()
    count = mask.histogram()[-1] if box else 0
    if not box or count == 0:
        return {"threshold": t, "box": None, "count": 0, "mask": mask}
    w, h = box[2] - box[0], box[3] - box[1]
    return {"threshold": t, "box": box, "width_px": w, "height_px": h, "shape": round(w / h, 3), "count": count,
            "mask": mask.crop(box), "fill": round(count / (w * h), 4)}


def _rows(mask, size) -> list:
    """The scaled ink as rows of bits on a padded square canvas, ready for the shift search."""
    from PIL import Image
    w, h = mask.size
    k = SIDE / max(w, h)
    scaled = mask.convert("L").resize((max(1, round(w * k)), max(1, round(h * k))), Image.BILINEAR).point(lambda v: 255 if v >= 128 else 0)
    canvas = Image.new("L", (size, size), 0)
    canvas.paste(scaled, ((size - scaled.size[0]) // 2, (size - scaled.size[1]) // 2))
    bits = canvas.convert("1")
    stride = (size + 7) // 8
    raw = bits.tobytes()
    return [int.from_bytes(raw[i * stride:(i + 1) * stride], "big") for i in range(size)]


def overlap(mask_a, mask_b) -> dict:
    """The best intersection over union of two ink shapes scaled to the same size, over a shift of up to SHIFT pixels each way."""
    size = SIDE + 2 * PAD
    a, b = _rows(mask_a, size), _rows(mask_b, size)
    best, at = -1.0, (0, 0)
    for dy in range(-SHIFT, SHIFT + 1):
        for dx in range(-SHIFT, SHIFT + 1):
            both = either = 0
            for y in range(size):
                yb = y - dy
                rb = b[yb] if 0 <= yb < size else 0
                rb = rb << dx if dx >= 0 else rb >> -dx
                ra = a[y]
                both += (ra & rb).bit_count()
                either += (ra | rb).bit_count()
            iou = both / either if either else 0.0
            if iou > best:
                best, at = iou, (dx, dy)
    return {"iou": round(best, 3), "best_shift_px": {"right": at[0], "down": at[1]}, "scaled_to_px": SIDE}


def measure(image_a, image_b) -> dict:
    """The module's measurement of two close-ups of a mark."""
    A, B = ink(image_a), ink(image_b)
    if not A["box"] or not B["box"]:
        which = "the contested mark's" if not A["box"] else "the other instance's"
        raise ArepoError(f"No ink was found in {which} close-up: check the box covers the mark. Nothing was measured.")
    o = overlap(A["mask"], B["mask"])
    ratio = round(max(A["count"], B["count"]) / max(1, min(A["count"], B["count"])), 2)
    pick = lambda d: {k: d[k] for k in ("box", "width_px", "height_px", "shape", "count", "fill", "threshold")}
    return {"contested": pick(A), "other": pick(B), "overlap_iou": o["iou"], "best_shift_px": o["best_shift_px"],
            "ink_count_ratio": ratio, "shape_ratio": round(max(A["shape"], B["shape"]) / min(A["shape"], B["shape"]), 3),
            "scaled_to_px": o["scaled_to_px"]}


def _held_doc(con, doc_id: str):
    from .intake import _doc, source_path, what_it_is
    d = _doc(con, doc_id)
    path = source_path(con, d)
    if not os.path.isfile(path):
        raise ArepoError(f"The record doesn't hold the file for {d['doc_id']} ({d['file_name']}) where it says ({path}), so no close-up "
                         "can be made from it. Pick another instance, or find the file.")
    return d, {"container": what_it_is(path)["container"], "bytes": os.path.getsize(path)}


def _close_up(con, stamp: str, box, who: str):
    """A close-up of a box on any page whose file the record holds (or the whole page, small, to find the mark), kept as a
    render. Logged; a page whose words are already banked prints RE-SCAN TRIPPED, as the module requires."""
    from .intake import LOOK_DPI, MARK_DPI, _kept, _new_file, _picture, _render_dir
    from .hidden import refuse_if_hidden
    refuse_if_hidden(con, (stamp or "").strip())
    p = con.execute("SELECT * FROM pages WHERE stamp = ?", ((stamp or "").strip(),)).fetchone()
    if not p:
        raise ArepoError(f"There's no page stamped {stamp}.")
    if box is not None:
        try:
            box = [float(x) for x in box]
        except (TypeError, ValueError):
            box = None
        if not box or len(box) != 4 or not (0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1):
            raise ArepoError("A close-up's box is four numbers from 0 to 1: left, top, right, bottom, as shares of the page's width and height.")
    doc, it = _held_doc(con, p["doc_id"])
    im, how, works_out = _picture(con, doc, it, p["page_num"], MARK_DPI if box else LOOK_DPI)
    if box:
        w, h = im.size
        im = im.crop((int(box[0] * w), int(box[1] * h), max(int(box[2] * w), int(box[0] * w) + 1), max(int(box[3] * h), int(box[1] * h) + 1)))
        how += f"; close-up of {', '.join(f'{x:.2f}' for x in box)}"
    else:
        k = LOCATOR_DPI / max(works_out, 1)
        if k < 1:
            im = im.resize((max(1, int(im.size[0] * k)), max(1, int(im.size[1] * k))))
        how += f"; shown small ({LOCATOR_DPI} dpi) to find the mark"
    banked = bool(p["bank_id"] or con.execute("SELECT 1 FROM page_reviews WHERE page_id = ? AND bank_id IS NOT NULL", (p["page_id"],)).fetchone())
    tripped = f"RE-SCAN TRIPPED: {doc['file_name']} p{p['page_num']} — mark crop" if banked else None
    buf = io.BytesIO()
    im.save(buf, "PNG")
    data = buf.getvalue()
    folder = _render_dir(con, doc)
    confined(con, os.path.join(folder, "x"))
    os.makedirs(folder, exist_ok=True)
    why = "third source" if box else "third source: finding the mark"
    begin_write(con)
    try:
        path = _new_file(os.path.join(folder, f"{p['stamp']} {'third source close-up' if box else 'third source page'} {works_out if box else LOCATOR_DPI}dpi.png"), data)
        rid = next_id(con, "renders", "render_id", "IMG")
        con.execute("INSERT INTO renders(render_id, page_id, dpi, how, box, why, file_path, sha256, width_px, height_px, made_at, made_by) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (rid, p["page_id"], works_out if box else LOCATOR_DPI, how, ",".join(f"{x:.4f}" for x in box) if box else None, why,
                     _kept(con, path), hashlib.sha256(data).hexdigest(), im.size[0], im.size[1], now(), who))
        audit(con, who, "intake-render", p["stamp"], {"render_id": rid, "why": why, "dpi": works_out, "sha256": hashlib.sha256(data).hexdigest(),
                                                     "re_scan": tripped})
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {"render_id": rid, "stamp": p["stamp"], "on_disk": path, "file": _kept(con, path), "how": how, "dpi": works_out,
            "re_scan_tripped": tripped, "image": im}


def compare(con, stamp: str, other_stamp: str, *, who: str, other_box=None) -> dict:
    """Measure the contested mark on stamp (its latest close-up) against another instance of the same mark on other_stamp.
    With no box, the other page is shown small so the mark can be found; then call again with its box."""
    from PIL import Image
    from .intake import _latest_look, _on_disk, _page, _renders
    who = (who or "").strip()
    if not who:
        raise ArepoError("Say who is comparing the marks: a person's name, or the AI's.")
    p, _ = _page(con, stamp)
    if (other_stamp or "").strip() == p["stamp"]:
        raise ArepoError("The third source is another instance of the mark, on another page.")
    lk = _latest_look(con, p["page_id"])
    if not lk or lk["contested_flag"] != "yes":
        raise ArepoError(f"{p['stamp']}'s look doesn't mark anything as contested, so there's no mark to compare.")
    ups = _renders(con, p["page_id"], box=True)
    if not ups:
        raise ArepoError(f"{p['stamp']} has no close-up of its mark yet: make one with render_page and a box first.")
    other = _close_up(con, other_stamp, other_box, who)
    if other_box is None:
        return {"stamp": p["stamp"], "other": other["stamp"], "picture": other["file"], "re_scan_tripped": other["re_scan_tripped"],
                "image": other["image"], "next": "Find the mark on this page, then call compare_marks again with its box (left, top, right, bottom as shares of the page)."}
    mine = ups[-1]
    with Image.open(_on_disk(con, mine["file_path"])) as im:
        a = im.copy()
    m = measure(a, other["image"])
    out = {"stamp": p["stamp"], "contested_close_up": mine["render_id"], "other": other["stamp"], "other_close_up": other["render_id"],
           "measurement": m, "what_the_rule_says": RULE, "re_scan_tripped": other["re_scan_tripped"], "image": other["image"],
           "readings": {"first": lk["mark_read_primary"], "second": lk["mark_read_independent"], "status": lk["mark_status"]},
           "next": "Tell the person the numbers and the rule's two reference points; they decide which reading stands, recorded with resolve_mark."}
    if mine["dpi"] < 300 or other["dpi"] < 300:
        out["low_resolution"] = LOW_RES
    begin_write(con)
    try:
        audit(con, who, "mark-compare", p["stamp"], {"review_id": lk["review_id"], "other": other["stamp"], "renders": [mine["render_id"], other["render_id"]],
                                                     "iou": m["overlap_iou"], "ink_count_ratio": m["ink_count_ratio"], "shape_ratio": m["shape_ratio"]})
        con.commit()
    except Exception:
        con.rollback()
        raise
    return out
