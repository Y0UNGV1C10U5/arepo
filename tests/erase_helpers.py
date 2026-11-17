"""Shared by the erase tests (R101, the second strength: erase for good). Made-up data only."""
import glob
import json
import os
import re
import sqlite3

WHY = "Andy asked for it to go for good: it was filed by mistake."
OLD_WHY = "Andy asked for it to go out of view first."


def places(db: str, word: str) -> int:
    """How many places the word is in the database file's own bytes (and in any journal beside it), ignoring case."""
    n = 0
    for p in [db] + glob.glob(db + "-*"):
        data = open(p, "rb").read().lower()
        n += len(re.findall(re.escape(word.lower().encode()), data))
    return n


def hide(con, ids, why=OLD_WHY):
    from arepo.hidden import preview, take_out
    ids = [ids] if isinstance(ids, str) else list(ids)
    return take_out(con, ids, who="Andy", why=why, preview_sha256=preview(con, ids)["preview_sha256"])


def erase_now(con, ids, why=WHY, who="Andy", originals=(), hidden_first=True):
    """Hide them (decision 2: only what is already out of view can be erased), preview, erase."""
    from arepo import erase
    ids = [ids] if isinstance(ids, str) else list(ids)
    if hidden_first:
        hide(con, ids)
    fp = erase.preview(con, ids)["preview_sha256"]
    return erase.erase(con, ids, who=who, why=why, preview_sha256=fp, and_originals=list(originals))


def blanked_lines(con):
    return [r for r in con.execute("SELECT * FROM audit ORDER BY seq") if (json.loads(r["detail_json"]).keys() == {"taken out"})]


def tables_naming(con, item_id, skip=("taken_out", "audit", "prints")):
    """Every (table, column) where some row still holds exactly this id, outside the places that are meant to keep it."""
    out = []
    for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
                            "AND name NOT LIKE 'search_index%'").fetchall():
        if t in skip:
            continue
        for c in [r[1] for r in con.execute(f"PRAGMA table_info({t})")]:
            if con.execute(f"SELECT 1 FROM {t} WHERE CAST({c} AS TEXT) = ? LIMIT 1", (item_id,)).fetchone():
                out.append((t, c))
    return out


def old_chain_breaks(con):
    """The chain check exactly as it was before erasing existed: None if it proves, else the first bad seq."""
    from arepo.db import GENESIS, _row_hash
    prev = GENESIS
    for row in con.execute("SELECT * FROM audit ORDER BY seq"):
        if row["prev_hash"] != prev or row["hash"] != _row_hash(prev, row["at"], row["actor"], row["action"], row["object_id"], row["detail_json"]):
            return row["seq"]
        prev = row["hash"]
    return None
