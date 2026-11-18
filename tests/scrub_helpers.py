"""Shared by the scrub-backups tests (R101, scrubbing the older backups of what was erased for good). Made-up data only."""
import gzip
import hashlib
import json
import os
import re
import sqlite3

from arepo import erase, hidden
from arepo import notes as wb
from arepo.db import connect, sha256_file

SCRUB_WHY = "Andy wants the older backups cleaned of what he erased for good."


def folder_of(db):
    return os.path.join(os.path.dirname(db), "Backups", "arepo")


def sha(path):
    return sha256_file(path)


def snapshot(folder):
    """{file name: sha256} of every file in the backups folder (hidden ones too): for 'untouched, byte for byte' and 'nothing left over'."""
    return {n: sha256_file(os.path.join(folder, n)) for n in sorted(os.listdir(folder)) if os.path.isfile(os.path.join(folder, n))}


def raw(path):
    data = open(path, "rb").read()
    if data[:2] == b"\x1f\x8b":
        try:
            return gzip.decompress(data)
        except (OSError, EOFError):
            return data
    return data


def count(path, token):
    return len(re.findall(re.escape(token.lower().encode()), raw(path).lower())) + len(re.findall(re.escape(token.lower().encode()), open(path, "rb").read().lower()))


def everywhere(root, token):
    """Every file under root (the whole made-up case folder, hidden ones too) that holds the token, raw or after gunzip."""
    out = []
    for dp, dn, fs in os.walk(root):
        for f in fs:
            p = os.path.join(dp, f)
            if count(p, token):
                out.append(os.path.relpath(p, root))
    return out


def unpack(gz, to):
    with open(to, "wb") as f:
        f.write(raw(gz))
    return to


def restore(gz, tmp_path, name="restored.db"):
    """A backup used as a restore: unpacked to a file and opened as a record the way the program opens one."""
    p = str(tmp_path / name)
    unpack(gz, p)
    return connect(p)


def make_backup(con, tag):
    return erase._backup(con, tag)


def live_seq_hash(db):
    c = sqlite3.connect(db)
    try:
        return c.execute("SELECT seq, hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
    finally:
        c.close()


def scrub_lines(db):
    c = sqlite3.connect(db)
    try:
        return c.execute("SELECT seq, detail_json FROM audit WHERE action = 'scrub' ORDER BY seq").fetchall()
    finally:
        c.close()


from types import SimpleNamespace as World   # b1: made while X was in view. b2: made after X went out of view, before the erase. before/after: the erase's own two backups


def build(planted, kind="working note"):
    con, db, ids, words = planted
    x, tok = ids[kind], words[kind]
    w = World()
    w.con, w.db, w.ids, w.words, w.x, w.tok = con, db, ids, words, x, tok
    w.folder = folder_of(db)
    w.root = os.path.dirname(db)
    w.b1 = os.path.basename(make_backup(con, "nightly1"))
    hidden_by = hidden.take_out(con, [x], who="Andy", why="Andy put it out of view first.", preview_sha256=hidden.preview(con, [x])["preview_sha256"])
    w.b2 = os.path.basename(make_backup(con, "nightly2"))
    fp = erase.preview(con, [x])["preview_sha256"]
    w.result = erase.erase(con, [x], who="Andy", why="Andy asked for it to go for good: it was filed by mistake.", preview_sha256=fp)
    w.before, w.after = w.result["backups"]
    return w


def do_scrub(w, ids=None, **kw):
    from arepo import scrub
    ids = ids or [w.x]
    p = scrub.preview(w.con, ids, backups=kw.get("backups"), records=kw.get("records", ()))
    return scrub.scrub(w.con, ids, who=kw.pop("who", "Andy"), why=kw.pop("why", SCRUB_WHY), preview_sha256=kw.pop("fp", p["preview_sha256"]),
                       backups=kw.get("backups"), records=kw.get("records", ()))
