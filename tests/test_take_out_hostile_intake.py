"""R101 verify: the machine intake step and the intake / filing functions with a hidden document waiting, part-way and complete.
Nothing about it changes, moves or is said; a visible one beside it is still taken in. Made-up files only."""
import glob
import hashlib
import json
import os
import shutil

import pytest

from arepo import filing
from arepo import intake as ik
from arepo.check import run_check
from arepo.cli import main
from arepo.db import ArepoError, connect
from arepo.hidden import bring_back, hidden_ids, preview, take_out
from arepo.machine_intake import WHO, machine_intake
from arepo.movein import move_in
from test_take_out_hidden import _pdf
from test_take_out_hostile_doors import _snapshot, cli

pytestmark = pytest.mark.skipif(not all(shutil.which(t) for t in ik.TOOLS), reason="needs Poppler and Tesseract")
WHY = "Andy asked for these to go out of view."


def _tree(folder):
    out = {}
    for p in glob.glob(os.path.join(folder, "**", "*"), recursive=True):
        if os.path.isfile(p) and not p.endswith((".db", "-wal", "-shm", "-journal", ".lock")) and "Outputs" not in p:
            out[os.path.relpath(p, folder)] = hashlib.sha256(open(p, "rb").read()).hexdigest()
    return out


def _stage(lanes_db, monkeypatch):
    con = connect(lanes_db)
    move_in(con, who="Andy")
    monkeypatch.setenv("AREPO_DB", lanes_db)
    folder = os.path.dirname(lanes_db)
    inbox = os.path.join(folder, "Inbox")
    os.makedirs(inbox, exist_ok=True)
    docs = {}
    for label, word in (("waiting", "zqwait"), ("part", "zqpartway"), ("complete", "zqcomplete"), ("visible", "zqvisible")):
        pdf = _pdf(os.path.join(inbox, f"{word} paper.pdf"), f"A made-up paper about the {word} berth")
        os.utime(pdf, (1, 1))
        docs[label] = ik.add_document(con, pdf, who=WHO)["doc_id"]
    for label in ("part", "complete"):
        st = ik.start(con, docs[label], who=WHO)["stamps"][0]
        ik.render(con, st, who=WHO)
        ik.look(con, st, who=WHO, page_type="native_text", marks=["none"], contested=False, note="A typed page.")
        ik.extract(con, st, who=WHO)
        if label == "complete":
            ik.page_done(con, st, who=WHO, disagreement="none")
            ik.finish(con, docs[label], who=WHO)
    con.commit()
    return con, folder, docs


def test_machine_intake_never_starts_carries_on_or_files_a_hidden_document_and_still_takes_in_the_visible_one(lanes_db, monkeypatch):
    con, folder, docs = _stage(lanes_db, monkeypatch)
    gone = [docs["waiting"], docs["part"], docs["complete"]]
    take_out(con, gone, who="Andy", why=WHY, preview_sha256=preview(con, gone)["preview_sha256"])
    tree = _tree(folder)
    keep = {t: rows for t, rows in _snapshot(lanes_db).items() if t not in ("meta", "audit", "documents", "pages", "intakes", "bank", "search_index", "page_reviews", "renders", "prints")}
    def hidden_rows():
        c = connect(lanes_db)
        return [tuple(r) for t in ("documents", "intakes", "pages") for r in c.execute(f"SELECT * FROM {t} WHERE doc_id IN (?,?,?)", gone)]
    before_rows = hidden_rows()
    for dry in (True, False):
        res = machine_intake(connect(lanes_db), who=WHO, dry_run=dry)
        assert dry or res["counts"]["out_of_view_left_alone"] == 2, res["counts"]       # the part-way and the complete one: a hidden waiting one is not in the tray to be counted
        text = json.dumps(res, default=str).lower()
        for w in ("zqwait", "zqpartway", "zqcomplete"):
            assert w not in text, (dry, w)
    assert hidden_rows() == before_rows                                    # not one row of a hidden document changed
    now = _tree(folder)
    for f, sha in tree.items():
        if any(w in f for w in ("zqwait", "zqpartway", "zqcomplete")):
            assert now.get(f) == sha, f"a hidden document's file moved or changed: {f}"
    rc, out = cli(lanes_db, "intake-by-machine")
    assert not any(w in out.lower() for w in ("zqwait", "zqpartway", "zqcomplete")), out
    for p in glob.glob(os.path.join(folder, "Outputs", "**", "*"), recursive=True):
        if os.path.isfile(p):
            body = open(p, encoding="utf-8", errors="replace").read().lower()
            assert not any(w in body for w in ("zqwait", "zqpartway", "zqcomplete")), p
    c = connect(lanes_db)
    assert c.execute("SELECT status FROM intakes WHERE doc_id = ?", (docs["visible"],)).fetchone() is not None   # the visible one was started
    assert run_check(c)[1] == 0
    # and bringing them back leaves every one of them as it was
    for d in gone:
        bring_back(c, d, who="Andy", why="Andy changed his mind about it.")
    assert hidden_rows() == before_rows
    assert run_check(connect(lanes_db))[1] == 0


@pytest.mark.parametrize("which", ["waiting", "part", "complete"])
def test_every_intake_and_filing_function_refuses_a_hidden_document_by_number_saying_nothing_of_it(lanes_db, monkeypatch, which):
    con, folder, docs = _stage(lanes_db, monkeypatch)
    d = docs[which]
    pages = [r[0] for r in con.execute("SELECT stamp FROM pages WHERE doc_id = ?", (d,))] or ["SMP999999"]
    take_out(con, [d], who="Andy", why=WHY, preview_sha256=preview(con, [d])["preview_sha256"])
    before, tree = _snapshot(lanes_db), _tree(folder)
    calls = [lambda: ik.start(con, d, who="Hermes"), lambda: ik.status(con, d), lambda: ik.finish(con, d, who="Hermes"),
             lambda: filing.file_away(con, d, kind="evidence", title="A plain title", who="Hermes")]
    for s in pages:
        calls += [lambda s=s: ik.render(con, s, who="Hermes"), lambda s=s: ik.extract(con, s, who="Hermes"),
                  lambda s=s: ik.look(con, s, who="Hermes", page_type="native_text", marks=["none"], contested=False, note="n"),
                  lambda s=s: ik.page_done(con, s, who="Hermes", disagreement="none"), lambda s=s: ik.read_mark(con, s, who="Hermes", reading="x"),
                  lambda s=s: ik.resolve_mark(con, s, who="Andy", keep="primary", how="x")]
    said = []
    for call in calls:
        try:
            r = call()
        except ArepoError as e:
            said.append(str(e))
        else:
            said.append("WENT THROUGH: " + json.dumps(r, default=str)[:200])
    assert not [t for t in said if t.startswith("WENT")], said
    assert not any(w in " ".join(said).lower() for w in ("zqwait", "zqpartway", "zqcomplete")), said
    assert _snapshot(lanes_db) == before and _tree(folder) == tree
    for cmd in (["file-away", d, "--kind", "evidence", "--title", "A plain title", "--who", "Hermes"], ["intake-done", d, "--who", "Hermes"],
                ["intake-start", d, "--who", "Hermes"], ["intake-status", d]):
        rc, out = cli(lanes_db, *cmd)
        assert not any(w in out.lower() for w in ("zqwait", "zqpartway", "zqcomplete")), (cmd, out)
    assert _snapshot(lanes_db) == before and _tree(folder) == tree
