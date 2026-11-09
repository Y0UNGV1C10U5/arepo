"""Moving the old timeline's working sections into Arepo, in one go: next actions, standing items and the theory bank onto
the workbench; strategy by front into the fronts lane; the held vs not-held ledger into evidence wanted. Theories are then
hung on their fronts by their Front column. Everything is word for word, every line is proved to have arrived before
anything is written, and the old sections stay kept (marked as moved, and out of search so nothing shows twice)."""
from __future__ import annotations

import sqlite3

from .db import ArepoError
from .evidence import LEDGER_HEADING, evidence_from_legacy
from .fronts import fronts_from_legacy, hang_theories_by_front_column
from .notes import SECTION_KINDS, heading_key, notes_from_legacy


def pending(con: sqlite3.Connection) -> dict:
    """Which of the old sections are still waiting to be moved in."""
    rows = con.execute("SELECT section_id, heading FROM legacy_sections WHERE converted_to IS NULL").fetchall()
    up = lambda r: heading_key(r["heading"])
    return {"notes": [r["section_id"] for r in rows if any(w in up(r) for w, _ in SECTION_KINDS)],
            "fronts": [r["section_id"] for r in rows if "STRATEGY BY FRONT" in up(r)],
            "evidence": [r["section_id"] for r in rows if LEDGER_HEADING.search(r["heading"])]}


def move_in(con: sqlite3.Connection, *, who: str, dry_run: bool = False) -> dict:
    who = (who or "").strip()
    if not who:
        raise ArepoError("Say who is moving the old sections in.")
    todo = pending(con)
    if not any(todo.values()):
        raise ArepoError("Nothing is left to move in: the next actions, standing items, theory bank, strategy by front and held vs not-held "
                         "ledger have all been moved (or the old timeline had none).")
    report = {"dry_run": dry_run}
    try:
        if todo["notes"]:
            report["workbench"] = notes_from_legacy(con, who=who, dry_run=dry_run, commit=False)
        if todo["fronts"]:
            report["fronts"] = fronts_from_legacy(con, who=who, dry_run=dry_run, commit=False)
        if todo["evidence"]:
            report["evidence_wanted"] = evidence_from_legacy(con, who=who, dry_run=dry_run, commit=False)
        if not dry_run:
            last = hang_theories_by_front_column(con, who=who)
            earlier = [r.get("theories_hung_on_fronts") for r in (report.get("workbench") or {}, report.get("fronts") or {})]
            report["theories_hung_on_fronts"] = {"hung": last["hung"] + sum(e["hung"] for e in earlier if e), "unmatched": last["unmatched"]}
            con.commit()
    except Exception:
        con.rollback()
        raise
    return report


def render(rep: dict) -> str:
    L = [("Dry run, nothing changed. " if rep["dry_run"] else "") + "Moving the old timeline's working sections in:"]
    w = rep.get("workbench")
    if w:
        for s in w["sections"].values():
            states = ", ".join(f"{v} {k}" for k, v in s["states"].items())
            L.append(f"  {s['notes']:>4} {s['kind']} notes ({states})" + (f", {s['with_next_move']} with a next move" if s["with_next_move"] else "")
                     + f" from {s['heading'][:70]}")
    f = rep.get("fronts")
    if f:
        L.append(f"  {len(f['fronts'])} fronts ({', '.join(f['fronts'])}) and {len(f['top_of_lane'])} entries at the top of the lane, from strategy by front")
        if f.get("note"):
            L.append(f"    {f['note']}")
    e = rep.get("evidence_wanted")
    if e:
        states = ", ".join(f"{v} {k}" for k, v in sorted(e["states"].items()))
        L.append(f"  {e['items']} evidence-wanted items ({states}) and {e['top_of_list']} note(s) at the top of the list, from held vs not held")
    h = rep.get("theories_hung_on_fronts")
    if h:
        L.append(f"  {h['hung']} theories hung on their fronts by their Front column" + (f"; {len(h['unmatched'])} name no front that exists" if h["unmatched"] else ""))
    if not rep["dry_run"]:
        L.append("The old sections are kept word for word, out of search so nothing shows twice. Run 'arepo check', then 'arepo review'.")
    return "\n".join(L)
