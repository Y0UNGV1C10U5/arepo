"""Made-up records at EARLIER formats, made by the code that really wrote those formats (never a hand-written old schema).

The two commits are pinned here, in one place: the code of each is unpacked with `git archive` into a folder of its own and run in a
subprocess with PYTHONPATH set to it. It makes a made-up record, files notes with a rare made-up word, takes its backups the nightly
job's way (a copy made by that code's own `arepo backup`, packed with gzip, with NAME.sha256 beside it); then THIS code migrates the
live made-up record forward and carries on (hides, erases, takes a fresh backup).

The tests need the history: they look in AREPO_OLD_CODE_REPO (a folder with a .git) if it is set, else in the clone the tests sit in.
"""
import atexit
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace as World

import pytest

OLD_COMMITS = {"9": "1d2933e", "10": "b851786", "11": "02ad7e8"}      # the commits that made a format-9, a format-10 and a format-11 record
TESTS = os.path.dirname(os.path.abspath(__file__))
WHY = "Andy asked for it to go for good: it was filed by mistake."

OLD_SIDE = r'''
import gzip, hashlib, json, os, sys
import arepo
from arepo import cli, hidden
from arepo import notes as wb
from arepo.db import connect
args = json.loads(sys.argv[1])
db, folder, version = args["db"], args["folder"], args["version"]
assert arepo.__file__.startswith(args["code"]), arepo.__file__
os.makedirs(folder, exist_ok=True)

def backup(tag):
    plain = os.path.join(folder, f"case_{tag}.db")
    assert cli.main(["backup", "--db", db, "--to", plain]) == 0
    data = open(plain, "rb").read()
    os.remove(plain)
    gz = plain + ".gz"
    with gzip.GzipFile(gz, "wb", mtime=0) as g:
        g.write(data)
    sha = hashlib.sha256(open(gz, "rb").read()).hexdigest()
    open(gz + ".sha256", "w").write(f"{sha}  case_{tag}.db.gz\n")
    return os.path.basename(gz)

con = connect(db, create=True)
out = {"version": version}
if args.get("legacy"):                       # a made-up old section no fingerprint was ever taken of (only a migrate vouches for it)
    con.execute("INSERT INTO legacy_sections(section_id, heading, text) VALUES ('LS1', 'Zqleg heading', 'A made-up old section.')")
    con.commit()
wb.add_note(con, kind="lead", title="Zqbase unrelated note", body="Nothing to do with the rare word.", who="Hermes")
out["x"] = wb.add_note(con, kind="memory", title="Zqolda boat at the pier", body="I remember the zqolda boat leaving.", who="Hermes")
con.commit()
out["b_plain"] = backup("old_plain")                      # X in view, nothing rests on it
out["s"] = wb.settle(con, out["x"], who="Andy", given_by="Zqwit", text="I saw the zqstmo boat leave at nine.")
wb.add_note(con, kind="lead", title="A lead on the pier", body="Look at the pier.", who="Hermes", links=[out["x"]])
con.commit()
out["b_rests"] = backup("old_rests")                      # the statement rests on X there
if version in ("10", "11"):
    ids = [out["x"], out["s"]]
    hidden.take_out(con, ids, who="Andy", why="Andy put them out of view first.", preview_sha256=hidden.preview(con, ids)["preview_sha256"])
    out["b_hidden"] = backup("old_hidden")                # both already out of view there
    if args.get("erase_old") and version == "11":         # the format-11 code itself erases them for good, and leaves one more thing out of view
        from arepo import erase
        for i in (out["s"], out["x"]):
            erase.erase(con, [i], who="Andy", why="Andy asked for it to go for good: it was filed by mistake.", preview_sha256=erase.preview(con, [i])["preview_sha256"])
        out["kept"] = wb.add_note(con, kind="lead", title="Zqkept note left out of view", body="Only out of view, never erased.", who="Hermes")
        con.commit()
        hidden.take_out(con, [out["kept"]], who="Andy", why="Andy put it out of view.", preview_sha256=hidden.preview(con, [out["kept"]])["preview_sha256"])
        out["b_erased"] = backup("old_erased")            # a format-11 backup made after the erase
        from arepo.check import run_check
        _text, out["blocking"], _summ = run_check(con, files=False)      # what the format-11 checker says of it, to compare after the step
        out["check"] = json.loads(json.dumps(_summ, default=str))
con.close()
print("RESULT " + json.dumps(out))
'''

_code_cache = {}


def old_code(version):
    """The folder holding the code that made a record of this format (unpacked once per test session)."""
    if version in _code_cache:
        return _code_cache[version]
    repo = os.environ.get("AREPO_OLD_CODE_REPO") or os.path.dirname(TESTS)
    if not os.path.exists(os.path.join(repo, ".git")):
        pytest.fail(f"the earlier-format tests need the git history ({repo} has no .git): set AREPO_OLD_CODE_REPO to a clone")
    dest = tempfile.mkdtemp(prefix=f"arepo-old{version}-", dir=os.environ.get("TEST_SCRATCH") or None)
    arch = subprocess.run(["git", "-C", repo, "archive", OLD_COMMITS[version]], capture_output=True, check=True).stdout
    subprocess.run(["tar", "-x", "-C", dest], input=arch, check=True)
    _code_cache[version] = dest
    atexit.register(shutil.rmtree, dest, True)
    return dest


def run_old(version, args):
    code = old_code(version)
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.update(PYTHONPATH=code, PYTHONDONTWRITEBYTECODE="1")
    p = subprocess.run([sys.executable, "-c", OLD_SIDE, json.dumps({**args, "code": code})], capture_output=True, text=True, env=env, timeout=120, cwd=code)
    assert p.returncode == 0, p.stderr[-2000:]
    return json.loads([ln for ln in p.stdout.splitlines() if ln.startswith("RESULT ")][-1][7:])


def old_world(tmp_path, version, *, erase_it=True, legacy=False):
    """A made-up record that began at `version`, with backups made at that format; then the live record migrated forward with this
    code and the statement and then the note erased for good in it (as two erases), and a fresh backup made."""
    from arepo import erase, hidden
    from arepo.db import connect, migrate
    from erase_helpers import hide
    case = tmp_path / "case"
    case.mkdir(parents=True)
    db = str(case / "case.db")
    folder = str(case / "Backups" / "arepo")
    r = run_old(version, {"db": db, "folder": folder, "version": version, "legacy": legacy})
    migrate(db)
    con = connect(db)
    w = World(con=con, db=db, folder=folder, root=str(case), x=r["x"], s=r["s"], tok="zqolda", stok="zqstmo", version=version,
              b_plain=r["b_plain"], b_rests=r["b_rests"], b_hidden=r.get("b_hidden"))
    if erase_it:
        to_hide = [i for i in (w.x, w.s) if not hidden.is_hidden(con, i)]
        if to_hide:
            hide(con, to_hide)
        for i in (w.s, w.x):
            erase.erase(con, [i], who="Andy", why=WHY, preview_sha256=erase.preview(con, [i])["preview_sha256"])
        w.after = os.path.basename(erase._backup(con, "fresh"))
    return w


def do_scrub_old(w, ids=None, **kw):
    from arepo import scrub
    from scrub_helpers import SCRUB_WHY
    ids = ids or [w.x]
    extra = {k: kw[k] for k in ("backups", "records", "bring_up_older_records") if k in kw}
    p = scrub.preview(w.con, ids, **extra)
    return scrub.scrub(w.con, ids, who="Andy", why=SCRUB_WHY, preview_sha256=kw.get("fp", p["preview_sha256"]), **extra)
