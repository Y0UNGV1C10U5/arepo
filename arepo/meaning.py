"""Meaning search beside the record (R138, 20 November 2026).

Word search (search.py) finds a thing only when every word asked for is in it. This adds a second index, kept by LanceDB,
that also finds a thing by what it means, so a question asked in the person's own words finds the page that answers it.

How it is kept honest:
  * The record is the truth. The index is a COPY of what word search holds (the search_index table) and of nothing else. It
    never writes to the record; it can be deleted and built again from the record at any time (`arepo meaning build`).
  * It is off until the case's owner sets it up (`arepo meaning setup`). Off, or broken in any way, search answers with exact
    words as it always did and says why.
  * A hit is shown only if word search holds that thing, with the same words, at this moment. So a thing taken out of view or
    erased is never returned, even from an index that is behind.
  * Before each search the index is brought up to date with the record. What has gone from word search is taken out of the
    index and off the disk (casesearch rewrites its files and checks its own work).
  * No AI is in the copy: text goes in as the record has it. Each hit carries the thing's own id, and its document and page
    where the record knows them.

The engine is the `casesearch` package beside this file. It imports nothing from Arepo and knows nothing about it, so the folder
can be lifted out whole into another program. This module is the adapter between the two.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sqlite3
import unicodedata
import urllib.parse
import urllib.request

from .db import ArepoError, audit, begin_write

SETTING = "meaning_search"
PART_CHARS = 1500        # a long thing is cut into parts about this long, so each part fits the model and a hit points at a place
PART_OVERLAP = 200       # each part starts this far back into the one before, so a sentence across the cut is whole in one of them
# A search brings the index up to date itself when no more than this many things have changed. More than that would keep the
# person waiting (the local model turned about 1.7 page-length texts a second into numbers on 20 November 2026), so the plug
# does it in the background instead and the search says how many things are not in yet.
INLINE_SYNC_MAX = 40
SNIPPET_CHARS = 300
DESCRIBE_BATCH = 256     # descriptions read into the index per write, so an interrupted import keeps what it finished
DESCRIPTION_CHARS = 600
MODE_BOTH, MODE_WORDS = "words and meaning", "exact words"


def _casesearch():
    from . import casesearch
    return casesearch


# ---- the case's setting ---------------------------------------------------------------------------------------------------------

def _settings(con: sqlite3.Connection):
    row = con.execute("SELECT case_id, settings_json FROM cases LIMIT 1").fetchone()
    try:
        return row["case_id"], json.loads(row["settings_json"] or "{}")
    except ValueError:
        return row["case_id"], {}


def _db_path(con: sqlite3.Connection) -> str:
    return next(r[2] for r in con.execute("PRAGMA database_list") if r[1] == "main")


def config(con: sqlite3.Connection):
    """The case's meaning-search settings when it is switched on, with the index folder worked out; else None."""
    cfg = _settings(con)[1].get(SETTING)
    if not isinstance(cfg, dict) or not cfg.get("on"):
        return None
    return {**cfg, "dir": cfg.get("dir") or _db_path(con) + ".meaning"}


def _write_setting(con: sqlite3.Connection, who: str, new) -> None:
    if not (who or "").strip():
        raise ArepoError("Say who is changing the setting.")
    begin_write(con)
    case_id, s = _settings(con)
    old = s.get(SETTING)
    s[SETTING] = new
    con.execute("UPDATE cases SET settings_json = ? WHERE case_id = ?", (json.dumps(s, ensure_ascii=False), case_id))
    audit(con, who.strip(), "setting", SETTING, {"from": old, "to": new})
    con.commit()


def setup(con: sqlite3.Connection, *, who: str, base_url: str, model: str, index_dir=None, query_prefix: str = "", dim=None) -> dict:
    """Switch meaning search on for this case and say where its model is. Builds nothing: `build` does that."""
    if not (who or "").strip():
        raise ArepoError("Say who is changing the setting.")
    if not (base_url or "").strip() or not (model or "").strip():
        raise ArepoError("Give the embeddings address (--base-url) and the model's name (--model).")
    cfg = {"on": True, "base_url": base_url.strip().rstrip("/"), "model": model.strip(), "query_prefix": query_prefix or ""}
    if index_dir:
        cfg["dir"] = os.path.abspath(index_dir)
    try:
        cfg["dim"] = int(dim) if dim else int(_embedder(cfg).dim)
    except Exception as e:
        raise ArepoError(f"The model didn't answer, so nothing was changed. {e}") from e
    _write_setting(con, who, cfg)
    return config(con)


def switch_off(con: sqlite3.Connection, *, who: str) -> None:
    """Switch meaning search off. The index folder is left where it is; search goes back to exact words."""
    cfg = _settings(con)[1].get(SETTING)
    _write_setting(con, who, {**cfg, "on": False} if isinstance(cfg, dict) else {"on": False})


def set_rerank(con: sqlite3.Connection, *, who: str, base_url: str, model: str, top: int = 30, chars: int = 2000) -> dict:
    """Add (or replace) the reranker block of the case's meaning-search setting, after one live probe. Every other key stays."""
    cfg = _need(con)
    if not (who or "").strip():
        raise ArepoError("Say who is changing the setting.")
    try:
        block = _rerank_settings({"base_url": base_url, "model": model, "top": top, "chars": chars})
    except ValueError as e:
        raise ArepoError(f"Nothing was changed: {e}.") from e
    try:
        scores = _rerank_scores(block["base_url"], block["model"], "a leaking tap in the kitchen",
                                ["The kitchen tap has been dripping for a week.", "The garden fence was painted green."])
    except Exception as e:
        raise ArepoError(f"The reranker didn't answer with two scores, so nothing was changed. ({type(e).__name__}: {e})") from e
    if len(scores) != 2:
        raise ArepoError("The reranker didn't answer with two scores, so nothing was changed.")
    raw = _settings(con)[1].get(SETTING)
    _write_setting(con, who, {**raw, "rerank": block})
    return config(con)


def clear_rerank(con: sqlite3.Connection, *, who: str) -> None:
    """Remove the reranker block. Every other key of the setting stays."""
    _need(con)
    raw = _settings(con)[1].get(SETTING)
    _write_setting(con, who, {k: v for k, v in raw.items() if k != "rerank"})


# ---- the engine -----------------------------------------------------------------------------------------------------------------

def _embedder(cfg: dict):
    return _casesearch().HttpEmbedder(cfg["base_url"], cfg["model"], query_prefix=cfg.get("query_prefix", ""), dim=cfg.get("dim"),
                                      batch=int(cfg.get("batch", 32)), timeout=int(cfg.get("timeout", 120)))


def _index(cfg: dict):
    cs = _casesearch()
    return cs.Index(cs.Settings(index_dir=cfg["dir"]), _embedder(cfg))


@contextlib.contextmanager
def _lock(cfg: dict, wait: bool):
    """One writer at a time on the index folder. Yields False (and changes nothing) when it is busy and wait is False."""
    import fcntl
    os.makedirs(cfg["dir"], exist_ok=True)
    with open(os.path.join(cfg["dir"], ".lock"), "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


# ---- what the record holds, as passages ----------------------------------------------------------------------------------------

def _things(con: sqlite3.Connection) -> dict:
    """Everything word search holds now: group -> (kind, id, title, text, fingerprint). The fingerprint changes when a word does."""
    out = {}
    for r in con.execute("SELECT kind, object_id, title, text FROM search_index ORDER BY rowid"):
        g = f"{r[0]}:{r[1]}"
        if g in out:
            k, i, t, x, _ = out[g]
            out[g] = (k, i, t, x + "\n" + (r[3] or ""), None)
        else:
            out[g] = (r[0], r[1], r[2] or "", r[3] or "", None)
    for g, (k, i, t, x, _) in out.items():
        out[g] = (k, i, t, x, hashlib.sha1(f"{k}\0{i}\0{t}\0{x}".encode("utf-8", "surrogatepass")).hexdigest())
    return out


def _parts(text: str) -> list:
    """Cut a long text into overlapping parts, each ending at a paragraph, line or sentence where there is one."""
    text = text.strip()
    if len(text) <= PART_CHARS:
        return [text] if text else []
    out, start = [], 0
    while start < len(text):
        end = min(len(text), start + PART_CHARS)
        if end < len(text):
            window = text[start + PART_CHARS // 2:end]
            for sep in ("\n\n", "\n", ". ", " "):
                cut = window.rfind(sep)
                if cut != -1:
                    end = start + PART_CHARS // 2 + cut + len(sep)
                    break
        out.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - PART_OVERLAP, start + 1)
    return [p for p in out if p]


def _where(con: sqlite3.Connection, kind: str, object_id: str):
    """The document, page and stamp a banked thing came from, as far as the record knows them. Never a guess."""
    if kind not in ("bank", "ocr"):
        return "", None, ""
    b = con.execute("SELECT kind, page_num, parent_id FROM bank WHERE bank_id = ?", (object_id,)).fetchone()
    if b is None:
        return "", None, ""
    if b["kind"] == "ocr_page":
        parent = con.execute("SELECT label FROM bank WHERE bank_id = ?", (b["parent_id"],)).fetchone()
        doc = parent["label"] if parent else ""
        rows = con.execute("SELECT p.stamp FROM pages p JOIN documents d USING (doc_id) WHERE d.file_name = ? AND p.page_num = ?",
                           (doc, b["page_num"])).fetchall() if doc and b["page_num"] else []
        return doc, b["page_num"], rows[0][0] if len(rows) == 1 else ""
    rows = con.execute("SELECT p.stamp, p.page_num, d.file_name FROM pages p JOIN documents d USING (doc_id) WHERE p.bank_id = ?",
                       (object_id,)).fetchall()
    exact = bool(rows)
    if not rows and b["parent_id"]:
        rows = con.execute("SELECT p.stamp, p.page_num, d.file_name FROM pages p JOIN documents d USING (doc_id) WHERE p.bank_id = ?",
                           (b["parent_id"],)).fetchall()
    files = {r[2] for r in rows}
    if len(files) != 1:
        return "", None, ""
    if exact and len(rows) == 1:
        return rows[0][2], rows[0][1], rows[0][0]
    return rows[0][2], None, ""


def _passages(con: sqlite3.Connection, things: dict, groups) -> list:
    cs = _casesearch()
    out = []
    for g in groups:
        kind, oid, title, text, fp = things[g]
        doc, page, stamp = _where(con, kind, oid)
        parts = _parts(text) or ([title] if title.strip() else [])
        for n, part in enumerate(parts, 1):
            out.append(cs.Passage(kind=kind, item_id=oid if len(parts) == 1 else f"{oid}#{n}", title=title, text=part,
                                  document=doc or "", page=page, stamp=stamp or "", group=g, fingerprint=fp))
    return out


# ---- building and keeping up ---------------------------------------------------------------------------------------------------

def _need(con: sqlite3.Connection):
    cfg = config(con)
    if cfg is None:
        raise ArepoError("Meaning search isn't set up for this case. Set it up first with: arepo meaning setup")
    return cfg


def build(con: sqlite3.Connection) -> dict:
    """Throw the index away and make it again from what word search holds now."""
    cfg = _need(con)
    things = _things(con)
    with _lock(cfg, wait=True):
        meta = _index(cfg).build(_passages(con, things, list(things)))
    return {"things": len(things), "passages": meta["rows"], "dir": cfg["dir"]}


def _plan(things: dict, have: dict):
    add = [g for g, t in things.items() if have.get(g) != t[4]]
    remove = [g for g in have if g not in things or have[g] != things[g][4]]
    return add, remove


def sync(con: sqlite3.Connection, wait: bool = True, things=None) -> dict:
    """Bring the index up to date: take out what word search no longer holds (or holds with other words), put in what is new."""
    cfg = _need(con)
    things = _things(con) if things is None else things
    with _lock(cfg, wait=wait) as mine:
        if not mine:
            return {"added": 0, "removed": 0, "busy": True}
        ix = _index(cfg)
        add, remove = _plan(things, ix.groups())               # read again inside the lock: another search may have just done it
        if not add and not remove:
            return {"added": 0, "removed": 0}
        ix.change(add=_passages(con, things, add), remove_groups=remove)
    return {"added": len(add), "removed": len(remove)}


def status(con: sqlite3.Connection) -> dict:
    cfg = config(con)
    if cfg is None:
        return {"on": False}
    things = _things(con)
    out = {"on": True, "dir": cfg["dir"], "model": cfg["model"], "address": cfg["base_url"], "things_in_word_search": len(things)}
    rc = cfg.get("rerank")
    out["rerank"] = (({"address": rc.get("base_url"), "model": rc.get("model"), "top": rc.get("top", 30)} if isinstance(rc, dict) else {"address": "?", "model": "?", "top": "?"})
                     if rc is not None else None)
    try:
        ix = _index(cfg)
        have = ix.groups()
        add, remove = _plan(things, have)
        out.update(things_in_index=len(have), behind=len(set(add) | set(remove)), passages=ix.count(), health=ix.health())
        dc = ix.description_counts("ocr")
        out["descriptions"] = None if dc is None else {"described": dc[0], "of": dc[1]}
    except ImportError:
        out.update(things_in_index=None, behind=len(things), note="LanceDB isn't installed where Arepo runs.")
    except Exception as e:                                           # the index is a copy: whatever is wrong with it, say so
        out.update(things_in_index=None, behind=len(things), note=str(e))
    return out


# ---- page descriptions ----------------------------------------------------------------------------------------------------------
# An AI writes one or two plain sentences about each machine-read page. They are searched together with the page's words (so a
# question that says 'leak' finds a page that says 'water intrusion'), but they are never shown as the page and never a source.
# A description belongs to the exact words it described (a sha1 of them); if the words change, the description goes.

def clean_description(text) -> str:
    """Control, bidi and zero-width characters out, whitespace collapsed to single spaces, at most DESCRIPTION_CHARS long."""
    t = re.sub(r"\s+", " ", text if isinstance(text, str) else "")
    t = "".join(c for c in t if unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Cn"))
    return re.sub(r"\s+", " ", t).strip()[:DESCRIPTION_CHARS].strip()


def describe_import(con: sqlite3.Connection, path: str) -> dict:
    """Read a JSON-lines file of {key, ctx, sha1} and put each description into the index where its passage is still there with
    exactly the words it described. Changes the index only, never the record. Writes in batches, so a run that stops can be run again."""
    cfg = _need(con)
    counts = {"applied": 0, "already_there": 0, "gone": 0, "words_changed": 0, "malformed": 0}
    with _lock(cfg, wait=True):
        ix = _index(cfg)
        ix.meta()
        known = ix.contexts()                                   # key -> (sha1 of its words, its description now)
        todo, now = {}, {k: v[1] for k, v in known.items()}     # todo: key -> the description waiting for the next write
        batch = max(1, min(int(DESCRIBE_BATCH), 256))
        ix_ready = ix.has_context()
        try:
            def flush():
                nonlocal ix_ready
                if not todo:
                    return
                if not ix_ready:
                    ix.upgrade()
                    ix_ready = True
                ix.set_contexts(dict(todo))
                todo.clear()

            with open(path, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if not line.strip():
                        continue
                    try:
                        d = json.loads(line)
                    except ValueError:
                        d = None
                    if not isinstance(d, dict) or not all(isinstance(d.get(k), str) for k in ("key", "ctx", "sha1")):
                        counts["malformed"] += 1
                        continue
                    ctx = clean_description(d["ctx"])
                    if not ctx or not d["key"]:
                        counts["malformed"] += 1
                        continue
                    k = d["key"]
                    if k not in known:
                        counts["gone"] += 1
                    elif known[k][0] != d["sha1"].strip().lower():
                        counts["words_changed"] += 1
                    elif now[k] == ctx:
                        counts["already_there"] += 1
                    else:
                        if k not in todo:
                            counts["applied"] += 1
                        todo[k] = now[k] = ctx
                        if len(todo) >= batch:
                            flush()
            flush()
        finally:
            if ix.has_context():
                ix.finish()                                     # also after an interrupted run: nothing replaced is left in the files
    return counts


def describe_export(con: sqlite3.Connection, path: str) -> int:
    """Write every described passage as {key, ctx, sha1}. Refuses to overwrite a file."""
    ix = _index(_need(con))
    rows = [r for r in ix.passages() if r["context"]]
    _write_new(path, [{"key": r["key"], "ctx": r["context"], "sha1": _casesearch().words_sha1(r["text"])} for r in rows])
    return len(rows)


def describe_todo(con: sqlite3.Connection, path: str, kind: str = "ocr") -> int:
    """Write the passages of one kind that have no description, in key order, for a describing job. Refuses to overwrite a file."""
    ix = _index(_need(con))
    sha = _casesearch().words_sha1
    rows = [r for r in ix.passages(kind) if not r["context"]]
    _write_new(path, [{"key": r["key"], "kind": r["kind"], "document": r["document"], "page": r["page"], "title": r["title"],
                       "text": r["text"], "sha1": sha(r["text"])} for r in rows])
    return len(rows)


def _write_new(path: str, objs: list) -> None:
    try:
        f = open(path, "x", encoding="utf-8")
    except FileExistsError:
        raise ArepoError(f"{path} already exists. Nothing was written; give a new file name.") from None
    with f:
        for o in objs:
            f.write(json.dumps(o, ensure_ascii=False) + "\n")


def catch_up(con: sqlite3.Connection) -> str:
    """After something left or came back to search: bring the index up to date now. Never raises; returns a line to show, or ''."""
    if config(con) is None:
        return ""
    try:
        r = sync(con)
        return f"Meaning search is up to date ({r['removed']} taken out, {r['added']} put in)." if r["added"] or r["removed"] else ""
    except Exception as e:
        return (f"Meaning search could NOT be brought up to date ({e}). Nothing that left search will be shown by it, but its "
                "index still holds the old words until this runs clean: arepo meaning sync")


# ---- searching ------------------------------------------------------------------------------------------------------------------

def _snippet(passage: str, query: str) -> str:
    flat = re.sub(r"\s+", " ", passage).strip()
    if len(flat) <= SNIPPET_CHARS:
        return flat
    low, at = flat.lower(), 0
    for w in sorted(set(re.findall(r"[\w'’-]{4,}", query.lower())), key=len, reverse=True):
        i = low.find(w)
        if i != -1:
            at = max(0, i - SNIPPET_CHARS // 3)
            break
    cut = flat[at:at + SNIPPET_CHARS]
    return ("… " if at else "") + cut + (" …" if at + SNIPPET_CHARS < len(flat) else "")


_catching_up = {}        # index folder -> the thread bringing it up to date in this program, so there is never more than one


def catch_up_in_background(con: sqlite3.Connection):
    """Start bringing the index up to date without making anyone wait (the plug stays running, so it can). One at a time."""
    import threading
    cfg = config(con)
    if cfg is None:
        return None
    running = _catching_up.get(cfg["dir"])
    if running is not None and running.is_alive():
        return running
    db_path = _db_path(con)

    def work():
        from .db import connect
        try:
            own = connect(db_path)
            try:
                sync(own, wait=False)
            finally:
                own.close()
        except Exception:
            pass                                   # the next search sees the index is still behind and says so

    t = threading.Thread(target=work, name="arepo-meaning-catch-up", daemon=True)
    _catching_up[cfg["dir"]] = t
    t.start()
    return t


def find(con: sqlite3.Connection, query: str, kinds, limit: int, state: dict, labels: dict, default_label: str):
    """Hits by words and meaning together, in the shape search gives; or None when meaning search is off or can't answer
    (state then says why, and the caller answers with exact words)."""
    cfg = config(con)
    if cfg is None:
        return None

    def cant(why: str):
        state.update(mode=MODE_WORDS, note=f"Meaning search couldn't answer, so these are exact-word matches only. {why}")
        return None

    try:
        cs = _casesearch()
    except ImportError:
        return cant("LanceDB isn't installed where Arepo runs.")
    try:
        ix = _index(cfg)
        try:
            ix.meta()
        except cs.IndexError_:
            return cant("Its index hasn't been built yet. Build it with: arepo meaning build")
        things = _things(con)
        have = ix.groups()
        add, remove = _plan(things, have)
        behind = len(set(add) | set(remove))
        if behind:
            note = ""
            if behind <= INLINE_SYNC_MAX:
                try:
                    if sync(con, wait=False, things=things).get("busy"):
                        note = f"The index is being brought up to date by another search; {behind} thing(s) may be missing from these results."
                except Exception as e:
                    note = (f"The index is {behind} thing(s) behind the record and couldn't be brought up to date ({e}). "
                            "New things may be missing from these results. Run: arepo meaning sync")
            elif state.get("in_background"):
                catch_up_in_background(con)
                note = (f"{behind} thing(s) that changed in the record are still being read into meaning search, so they may be "
                        "missing from these results for now. Exact names and numbers in them can be found by their id or by opening them.")
            else:
                note = (f"The index is {behind} thing(s) behind the record, so new things may be missing from these results. "
                        "Run: arepo meaning sync")
            if note:
                state.update(behind=behind, note=note)
        want = max(1, min(int(limit), 100))
        rcfg = cfg.get("rerank")
        fetch = 100 if rcfg is not None else min(100, want * 3 + 10)
        try:
            rows = ix.search(query, limit=fetch, mode="blend", kinds=kinds)
        except cs.IndexError_:
            raise
        except Exception:                                            # the word half couldn't read the question as typed
            rows = ix.search(query, limit=fetch, mode="meaning", kinds=kinds)
    except cs.IndexError_ as e:
        return cant(str(e))
    except Exception as e:
        return cant(f"({type(e).__name__}: {e})")

    from .hidden import is_hidden
    cands, seen, same = [], set(), {}       # cands: (hit, what the reranker reads); same: words key -> the kept hit's list of other copies
    for r in rows:
        g = r["group"]
        t = things.get(g)
        if g in seen or t is None or t[4] != r["fingerprint"] or is_hidden(con, t[1]):
            continue                                                 # shown only if word search holds it, with these words, now
        seen.add(g)
        key = _same_words_key(r["passage"])
        if key and key in same:                                      # the same words as a better-ranked hit: say so there, don't repeat it
            if len(same[key]) < SAME_WORDS_MAX:
                other = {"id": t[1]}
                if r.get("document"):
                    other["document"] = r["document"]
                same[key].append(other)
            continue
        hit = {"kind": t[0], "id": t[1], "title": t[2], "snippet": _snippet(r["passage"], query), "note": labels.get(t[0], default_label)}
        if r.get("document"):
            hit["document"] = r["document"]
        if r.get("page"):
            hit["page"] = r["page"]
        if key:
            same[key] = hit.setdefault("same_words_in", [])
        # the reranker reads the description with the words; the hit and its snippet are the words alone
        cands.append((hit, f"{r['context']}\n\n{r['passage']}" if r.get("context") else r["passage"]))
    for hit, _ in cands:                                             # no empty lists: the key is there only when other copies exist
        if not hit.get("same_words_in"):
            hit.pop("same_words_in", None)
    if rcfg is not None and cands:
        cands = _rerank_candidates(rcfg, query, cands, state)
    state["mode"] = MODE_BOTH
    return [h for h, _ in cands[:want]]


# ---- duplicates and the optional reranker ---------------------------------------------------------------------------------------

SAME_WORDS_MAX = 5
SAME_WORDS_CHARS = 400
RERANK_TIMEOUT = 15              # seconds; a module setting so a test can shorten it
RERANK_MAX_BYTES = 2 * 1024 * 1024


def _same_words_key(passage: str) -> str:
    """Two passages are the same words when this is equal: lower case, a-z only, the first 400 characters of that."""
    return re.sub(r"[^a-z]", "", (passage or "").lower())[:SAME_WORDS_CHARS]


def _rerank_settings(rc) -> dict:
    """The case's rerank block, checked. Raises ValueError saying what is wrong."""
    if not isinstance(rc, dict):
        raise ValueError("its setting isn't a block")
    base, model = rc.get("base_url"), rc.get("model")
    top, chars = rc.get("top", 30), rc.get("chars", 2000)
    if not isinstance(base, str) or urllib.parse.urlsplit(base.strip()).scheme not in ("http", "https") or not urllib.parse.urlsplit(base.strip()).netloc:
        raise ValueError("its address isn't an http or https address")
    if not isinstance(model, str) or not model.strip():
        raise ValueError("it has no model name")
    if isinstance(top, bool) or not isinstance(top, int) or not 1 <= top <= 100:
        raise ValueError("'top' isn't a whole number from 1 to 100")
    if isinstance(chars, bool) or not isinstance(chars, int) or not 200 <= chars <= 8000:
        raise ValueError("'chars' isn't a whole number from 200 to 8000")
    return {"base_url": base.strip().rstrip("/"), "model": model.strip(), "top": top, "chars": chars}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None                                                  # a redirect is refused, never followed


def _rerank_scores(base_url: str, model: str, query: str, docs: list, timeout=None) -> list:
    """One score per document, in the documents' own order. Raises on any failure or any answer of the wrong shape."""
    body = json.dumps({"model": model, "query": query, "documents": docs}).encode("utf-8")
    req = urllib.request.Request(base_url + "/rerank", data=body, headers={"Content-Type": "application/json"}, method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
    with opener.open(req, timeout=RERANK_TIMEOUT if timeout is None else timeout) as resp:
        raw = resp.read(RERANK_MAX_BYTES + 1)
    if len(raw) > RERANK_MAX_BYTES:
        raise ValueError("the answer was too large")
    data = json.loads(raw.decode("utf-8"))
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list) or len(results) != len(docs):
        raise ValueError("the answer had the wrong shape")
    scores = [None] * len(docs)
    for item in results:
        if not isinstance(item, dict):
            raise ValueError("the answer had the wrong shape")
        i, sc = item.get("index"), item.get("relevance_score")
        if isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < len(docs) or scores[i] is not None:
            raise ValueError("the answer had a bad index")
        if isinstance(sc, bool) or not isinstance(sc, (int, float)) or sc != sc or sc in (float("inf"), float("-inf")):
            raise ValueError("the answer had a bad score")
        scores[i] = float(sc)
    return scores


def _rerank_candidates(rcfg, query: str, cands: list, state: dict) -> list:
    """Re-order the first `top` candidates by the reranker's score; the rest stay after them in fused order. Never raises:
    on any failure the fused order stands and state says so."""
    try:
        rs = _rerank_settings(rcfg)
        head, tail = cands[:rs["top"]], cands[rs["top"]:]
        scores = _rerank_scores(rs["base_url"], rs["model"], query, [p[:rs["chars"]] for _, p in head])
        order = sorted(range(len(head)), key=lambda i: (-scores[i], i))      # highest first; ties keep fused order
        state["rerank"] = "used"
        return [head[i] for i in order] + tail
    except Exception:
        state["rerank"] = "failed"
        sentence = "The reranker didn't answer, so these results are in the ordinary order."
        state["note"] = (state["note"] + " " + sentence) if state.get("note") else sentence
        return cands
