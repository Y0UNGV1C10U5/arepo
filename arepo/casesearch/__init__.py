"""casesearch: a search index that sits beside a record.

Built to be lifted into an app later, so:
  * it knows nothing about where its passages come from (a "source" hands it Passage rows);
  * every setting is in Settings (a folder, a table name, an embeddings endpoint): no paths or names are written into the code;
  * the embedder is anything with .name, .dim and .embed(texts); the one shipped speaks the OpenAI-compatible /embeddings shape,
    which local servers (Ollama, vLLM, LM Studio) and cloud ones all answer;
  * the index is a COPY. It never writes to the record, and it can be deleted and rebuilt from the record at any time.
"""
from __future__ import annotations

import dataclasses
import datetime
import hashlib
import json
import math
import os
import re
import urllib.request
from typing import Iterable, Optional, Protocol, Sequence

import lancedb
import pyarrow as pa

__all__ = ["Settings", "Passage", "Embedder", "HttpEmbedder", "PlumbingEmbedder", "Index", "IndexError_"]


class IndexError_(Exception):
    """Something the caller can act on, said in plain words."""


@dataclasses.dataclass(frozen=True)
class Settings:
    index_dir: str
    table: str = "passages"
    embed_base_url: Optional[str] = None      # e.g. http://localhost:11434/v1
    embed_model: Optional[str] = None         # e.g. bge-m3
    embed_api_key_env: Optional[str] = None   # the NAME of an environment variable, never the key itself
    embed_batch: int = 32
    embed_query_prefix: str = ""              # some models want an instruction in front of each QUESTION (never each passage)
    # How 'blend' joins the word half and the meaning half. Two measurements point opposite ways, so both are kept here:
    #  * 20 November 2026, 1,560 made-up pages, 13 reworded questions: LanceDB's rank fusion put the right page in the top 3 for
    #    5 of 13 when 70 hits were asked for, and its order changed with the number asked for; the linear blend (weight 0.7, its
    #    own default) gave 11 of 13 at every number asked for, and kept every name and code first. That favoured linear.
    #  * 22 November 2026, a copy of the real record, 14 questions worded without the answer page's key words, right page in the
    #    top 5: linear 0.7 = 8/14; rank fusion = 10/14. The real record holds several copies of the same papers, which crowd
    #    the top. That reversed it, so rank fusion ("rrf") is the default.
    #  * Same day, the same 14 questions through meaning.find on every kind of thing (what a search really returns), a hit
    #    being the pinned words under any kind: linear 9/14, rank fusion 12/14; with the reranker on, both 12/14 and 11 first.
    # "linear" (LinearCombinationReranker, weight blend_meaning_weight) stays reachable so the two can be compared again.
    blend: str = "rrf"
    blend_meaning_weight: float = 0.7

    @classmethod
    def from_env(cls, prefix: str = "CASESEARCH_") -> "Settings":
        g = lambda k, d=None: os.environ.get(prefix + k, d)
        if not g("INDEX_DIR"):
            raise IndexError_(f"Set {prefix}INDEX_DIR to the folder the index lives in.")
        return cls(index_dir=g("INDEX_DIR"), table=g("TABLE", "passages"), embed_base_url=g("EMBED_BASE_URL"),
                   embed_model=g("EMBED_MODEL"), embed_api_key_env=g("EMBED_API_KEY_ENV"), embed_batch=int(g("EMBED_BATCH", "32")),
                   embed_query_prefix=g("EMBED_QUERY_PREFIX", "").replace("\\n", "\n"),
                   blend=g("BLEND", "rrf").strip().lower(),
                   blend_meaning_weight=float(g("BLEND_MEANING_WEIGHT", "0.7")))


@dataclasses.dataclass(frozen=True)
class Passage:
    """One searchable thing, with where it came from. `page` and `stamp` are empty for things that are not a page."""
    kind: str
    item_id: str
    title: str
    text: str
    document: str = ""
    page: Optional[int] = None
    stamp: str = ""
    group: str = ""          # the thing this passage is a part of, when a long thing is cut into several passages
    fingerprint: str = ""    # the source's own mark for the group's words, so a sync can tell what changed
    context: str = ""        # an optional short description of this passage (AI-written, so never a source): searched with the words, never shown as them

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.item_id}"


class Embedder(Protocol):
    name: str
    dim: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class HttpEmbedder:
    """Any OpenAI-compatible embeddings endpoint. Nothing here decides whether that endpoint is local or cloud: the settings do."""

    def __init__(self, base_url: str, model: str, api_key_env: Optional[str] = None, batch: int = 32, timeout: int = 120, query_prefix: str = "",
                 dim: Optional[int] = None):
        self.base_url, self.model, self.api_key_env, self.batch, self.timeout = base_url.rstrip("/"), model, api_key_env, batch, timeout
        self.query_prefix = query_prefix
        self.name = f"http:{model}"
        self._dim = dim

    @property
    def dim(self) -> int:
        """The size of the model's vectors: as told, or asked of the endpoint once."""
        if self._dim is None:
            self._dim = len(self._call(["dimension probe"])[0])
        return self._dim

    def _call(self, texts: Sequence[str]) -> list[list[float]]:
        headers = {"Content-Type": "application/json"}
        if self.api_key_env and os.environ.get(self.api_key_env):
            headers["Authorization"] = "Bearer " + os.environ[self.api_key_env]
        req = urllib.request.Request(self.base_url + "/embeddings", data=json.dumps({"model": self.model, "input": list(texts)}).encode(),
                                     headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = json.load(r)["data"]
        except (OSError, ValueError, KeyError) as e:
            raise IndexError_(f"The embeddings endpoint at {self.base_url} didn't answer ({type(e).__name__}).") from e
        return [d["embedding"] for d in sorted(data, key=lambda d: d.get("index", 0))]

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self.batch):
            out += self._call(texts[i:i + self.batch])
        return out

    def embed_query(self, text: str) -> list[float]:
        return self._call([self.query_prefix + text])[0]


class PlumbingEmbedder:
    """NOT a meaning model. It turns words into numbers by hashing them, so two texts are 'close' only when they share words.
    It exists to prove the pipes (build, blended search, sources, delete) with no model on the machine. Never use it for real."""
    name = "plumbing-only:hashed-words (NOT a meaning model)"

    def __init__(self, dim: int = 256):
        self.dim = dim

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        out = []
        for t in texts:
            v = [0.0] * self.dim
            for w in re.findall(r"[a-z0-9']+", t.lower()):
                v[int.from_bytes(hashlib.sha256(w.encode()).digest()[:4], "big") % self.dim] += 1.0
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out


def embedder_from(settings: Settings) -> Embedder:
    if not (settings.embed_base_url and settings.embed_model):
        raise IndexError_("No embeddings endpoint is set (embed_base_url and embed_model). The index can't be built or searched by meaning without one.")
    return HttpEmbedder(settings.embed_base_url, settings.embed_model, settings.embed_api_key_env, settings.embed_batch,
                        query_prefix=settings.embed_query_prefix)


def words_sha1(text: str) -> str:
    """The mark that ties a description to the exact words it described."""
    return hashlib.sha1((text or "").encode("utf-8", "surrogatepass")).hexdigest()


def search_text(context: str, text: str) -> str:
    """What word search reads for a passage: its description and its words, or just its words."""
    return f"{context}\n\n{text}" if context else text


def embed_input(title: str, context: str, text: str) -> str:
    """What the embedder reads for a passage. Without a description it is exactly what it always was."""
    return f"{title}\n{context}\n\n{text}" if context else f"{title}\n{text}"


def _q(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


class Index:
    FIELDS = ("key", "kind", "item_id", "document", "page", "stamp", "title", "text", "group", "fingerprint")

    def __init__(self, settings: Settings, embedder: Embedder):
        self.s, self.e = settings, embedder
        os.makedirs(settings.index_dir, exist_ok=True)
        self.db = lancedb.connect(settings.index_dir)
        self._meta_path = os.path.join(settings.index_dir, settings.table + ".meta.json")

    # ---- building -------------------------------------------------------------------------------------------------------------
    def build(self, passages: Iterable[Passage]) -> dict:
        """Throw the index away and make it again from the passages given. This is the only way it is ever filled from scratch.
        A description already in the index is carried over to a passage with the same key and exactly the same words (and to
        no other); a passage the caller gave its own description keeps that one."""
        passages = self._carry_descriptions(list(passages))
        rows = self._rows(passages, True)
        schema = pa.schema([("key", pa.string()), ("kind", pa.string()), ("item_id", pa.string()), ("document", pa.string()),
                            ("page", pa.int32()), ("stamp", pa.string()), ("title", pa.string()), ("text", pa.string()),
                            ("group", pa.string()), ("fingerprint", pa.string()), ("context", pa.string()), ("stext", pa.string()),
                            ("vector", pa.list_(pa.float32(), self.e.dim))])
        tbl = self.db.create_table(self.s.table, data=rows or None, schema=schema, mode="overwrite")
        if rows:
            self._word_index(tbl)
        self._tidy(tbl)
        meta = {"embedder": self.e.name, "dim": self.e.dim, "rows": len(rows), "built_at": datetime.datetime.now().isoformat(timespec="seconds")}
        with open(self._meta_path, "w") as f:
            json.dump(meta, f)
        return meta

    def _carry_descriptions(self, passages: list) -> list:
        """Give each passage the description the old table holds for the same key, only where the words are identical."""
        try:
            old = self.contexts()
        except Exception:                                  # no table yet, or one that can't be read: nothing to carry
            return passages
        return [dataclasses.replace(p, context=old[p.key][1]) if not p.context and p.key in old and old[p.key][0] == words_sha1(p.text) else p
                for p in passages]

    def _rows(self, passages: Iterable[Passage], with_context: bool = True) -> list[dict]:
        """with_context False is for a table made before descriptions existed: no description is used and its columns are not written."""
        ps = [p for p in passages if (p.text or "").strip()]
        if not with_context:
            ps = [dataclasses.replace(p, context="") for p in ps]
        keys = [p.key for p in ps]
        if len(set(keys)) != len(keys):
            raise IndexError_("Two passages have the same kind and id. Nothing was changed.")
        vecs = self.e.embed([embed_input(p.title, p.context, p.text) for p in ps]) if ps else []
        if len(vecs) != len(ps):
            raise IndexError_(f"The embeddings endpoint gave {len(vecs)} answers for {len(ps)} texts. Nothing was changed.")
        rows = [{"key": p.key, "kind": p.kind, "item_id": p.item_id, "document": p.document, "page": p.page, "stamp": p.stamp,
                 "title": p.title, "text": p.text, "group": p.group or p.key, "fingerprint": p.fingerprint, "vector": v}
                for p, v in zip(ps, vecs)]
        if with_context:
            for r, p in zip(rows, ps):
                r["context"], r["stext"] = p.context, search_text(p.context, p.text)
        return rows

    def change(self, add: Iterable[Passage] = (), remove_groups: Sequence[str] = ()) -> dict:
        """Bring the index up to date in one go: take whole groups out (and off the disk), then put passages in. The new
        passages are turned into numbers BEFORE anything is touched, so an endpoint that is down changes nothing."""
        tbl = self._table()
        add = list(add)
        if add and self._has_context(tbl):
            # a thing whose TITLE changed is taken out and put back with the same words: its pages keep their descriptions
            # (same key, exactly the same words). A page whose words changed gets none.
            keys, old = [p.key for p in add if not p.context], {}
            for i in range(0, len(keys), 500):
                for r in tbl.search().where("key IN (" + ",".join(_q(k) for k in keys[i:i + 500]) + ")", prefilter=True) \
                        .select(["key", "text", "context"]).limit(600).to_list():
                    if r.get("context"):
                        old[r["key"]] = (words_sha1(r["text"]), r["context"])
            add = [dataclasses.replace(p, context=old[p.key][1]) if p.key in old and old[p.key][0] == words_sha1(p.text) else p for p in add]
        rows = self._rows(add, self._has_context(tbl))
        before = tbl.count_rows()
        gone = 0
        groups = list(dict.fromkeys(remove_groups))
        for i in range(0, len(groups), 500):
            tbl.delete("`group` IN (" + ",".join(_q(g) for g in groups[i:i + 500]) + ")")
        if groups:
            gone = before - tbl.count_rows()
        if rows:
            tbl.add(rows)
        if rows or gone:
            self._word_index(tbl)
            self._tidy(tbl)
            h = self.health()
            if h["marked_removed"] or h["removal_files"] or h["versions"] != 1:
                raise IndexError_(f"The change didn't finish cleanly ({h}). Rebuild the index from the record.")
        return {"added": len(rows), "removed": gone, "rows": tbl.count_rows()}

    def groups(self) -> dict:
        """Every group in the index with its fingerprint: what a sync compares with the source."""
        t = self._table().search().select(["group", "fingerprint"]).limit(10_000_000).to_arrow()
        return dict(zip(t.column("group").to_pylist(), t.column("fingerprint").to_pylist()))

    def meta(self) -> dict:
        if not os.path.exists(self._meta_path):
            raise IndexError_("The search index hasn't been built yet.")
        with open(self._meta_path) as f:
            return json.load(f)

    def _table(self):
        m = self.meta()
        if m["embedder"] != self.e.name or m["dim"] != self.e.dim:
            raise IndexError_(f"The index was built with '{m['embedder']}' and this search is set to '{self.e.name}'. Rebuild the index.")
        return self.db.open_table(self.s.table)

    @staticmethod
    def _has_context(tbl) -> bool:
        """True when the table has the description columns. A table made before descriptions existed has neither."""
        names = set(tbl.schema.names)
        return "context" in names and "stext" in names

    def _word_index(self, tbl) -> None:
        """(Re)make the word index with LanceDB's own settings for English: over `stext` (description and words) when the table
        has it, else over `text`. Any word index on the other column is dropped, so no old one is left holding old words."""
        from lancedb.index import FTS
        col = "stext" if self._has_context(tbl) else "text"
        tbl.create_index(col, config=FTS(), replace=True)
        for i in tbl.list_indices():
            if i.index_type == "FTS" and list(i.columns) != [col]:
                tbl.drop_index(i.name)

    # ---- descriptions ---------------------------------------------------------------------------------------------------------
    def has_context(self) -> bool:
        return self._has_context(self._table())

    def upgrade(self) -> bool:
        """Add the description columns to a table made before they existed (every row starts with no description), and move the
        word index onto them. Vectors are not touched. Returns True if it changed anything."""
        tbl = self._table()
        if self._has_context(tbl):
            return False
        tbl.add_columns({"context": "cast('' as string)", "stext": "text"})
        self._word_index(tbl)
        self._tidy(tbl)
        return True

    def contexts(self) -> dict:
        """key -> (sha1 of the passage's words, its description) for every passage of the table. Empty description: ''."""
        tbl = self.db.open_table(self.s.table)
        cols = ["key", "text"] + (["context"] if self._has_context(tbl) else [])
        t = tbl.search().select(cols).limit(10_000_000).to_arrow()
        keys, texts = t.column("key").to_pylist(), t.column("text").to_pylist()
        ctx = t.column("context").to_pylist() if "context" in cols else [""] * len(keys)
        return {k: (words_sha1(x), c or "") for k, x, c in zip(keys, texts, ctx)}

    def set_contexts(self, wanted: dict) -> int:
        """Give each key in `wanted` (key -> description) that description and re-read it into the index: its meaning vector, made
        from title, description and words, and its word-search text. The words themselves are never changed. One batch, one write.
        Needs the description columns (upgrade first)."""
        tbl = self._table()
        if not self._has_context(tbl):
            raise IndexError_("The index has no place for descriptions yet.")
        if not wanted:
            return 0
        rows = tbl.search().where("key IN (" + ",".join(_q(k) for k in wanted) + ")", prefilter=True).limit(len(wanted) + 10).to_list()
        rows = [r for r in rows if r["key"] in wanted]
        vecs = self.e.embed([embed_input(r["title"], wanted[r["key"]], r["text"]) for r in rows]) if rows else []
        if len(vecs) != len(rows):
            raise IndexError_(f"The embeddings endpoint gave {len(vecs)} answers for {len(rows)} texts. Nothing was changed.")
        out = []
        for r, v in zip(rows, vecs):
            c = wanted[r["key"]]
            out.append({**{k: r[k] for k in self.FIELDS}, "context": c, "stext": search_text(c, r["text"]), "vector": v})
        tbl.merge_insert("key").when_matched_update_all().execute(pa.Table.from_pylist(out, schema=tbl.schema))
        return len(out)

    def finish(self) -> None:
        """After a run of writes: remake the word index and clean the files, so nothing that was replaced is left lying."""
        tbl = self._table()
        self._word_index(tbl)
        self._tidy(tbl)

    def passages(self, kind: Optional[str] = None) -> list[dict]:
        """Every passage (optionally of one kind) with its description, in key order, for export and for the describing job."""
        tbl = self._table()
        cols = list(self.FIELDS) + (["context"] if self._has_context(tbl) else [])
        t = tbl.search().select(cols).limit(10_000_000)
        if kind:
            t = t.where("kind = " + _q(kind), prefilter=True)
        rows = t.to_arrow().to_pylist()
        for r in rows:
            r["context"] = r.get("context") or ""
        return sorted(rows, key=lambda r: r["key"])

    def description_counts(self, kind: str = "ocr") -> Optional[tuple]:
        """(passages of this kind with a description, passages of this kind), or None when no passage has a description yet."""
        rows = self.passages()
        if not any(r["context"] for r in rows):
            return None
        of_kind = [r for r in rows if r["kind"] == kind]
        return sum(1 for r in of_kind if r["context"]), len(of_kind)

    def _tidy(self, tbl) -> None:
        """Rewrite any file that still holds a removed row, then drop every older version of the table from disk, so text
        that was removed is not left lying in old files. Without materialize_deletions at threshold 0, LanceDB only MARKS a row
        as deleted and leaves its words in the data file until a tenth of that file is deleted (found by trial 001, check 8c)."""
        tbl.optimize(cleanup_older_than=datetime.timedelta(seconds=0), delete_unverified=True,
                     compaction_options={"materialize_deletions": True, "materialize_deletions_threshold": 0.0})

    def _qvec(self, q: str) -> list[float]:
        f = getattr(self.e, "embed_query", None)
        return f(q) if f else self.e.embed([q])[0]

    # ---- searching ------------------------------------------------------------------------------------------------------------
    def search(self, query: str, limit: int = 10, mode: str = "blend", kinds: Optional[Sequence[str]] = None) -> list[dict]:
        """mode: 'blend' (words and meaning together), 'words', or 'meaning'. Every hit says what it is and where it came from."""
        q = (query or "").strip()
        if not q:
            return []
        tbl = self._table()
        if mode == "words":
            b = tbl.search(q, query_type="fts")
        elif mode == "meaning":
            b = tbl.search(self._qvec(q))
        elif mode == "blend":
            from lancedb.rerankers import LinearCombinationReranker, RRFReranker
            if self.s.blend not in ("rrf", "linear"):
                raise IndexError_("blend is 'rrf' or 'linear'.")
            rr = LinearCombinationReranker(weight=self.s.blend_meaning_weight) if self.s.blend == "linear" else RRFReranker()
            b = tbl.search(query_type="hybrid").vector(self._qvec(q)).text(q).rerank(rr)
        else:
            raise IndexError_("mode is 'blend', 'words' or 'meaning'.")
        if kinds:
            b = b.where("kind IN (" + ",".join(_q(k) for k in kinds) + ")", prefilter=True)
        out = []
        for r in b.limit(max(1, min(int(limit), 100))).to_list():
            score = r.get("_relevance_score", r.get("_score", r.get("_distance")))
            out.append({**{k: r[k] for k in self.FIELDS if k != "text"}, "passage": r["text"], "context": r.get("context") or "",
                        "score": None if score is None else round(float(score), 4)})
        return out

    # ---- removing -------------------------------------------------------------------------------------------------------------
    def remove(self, keys: Sequence[str]) -> int:
        """Take these out of the index and off the disk. Returns how many rows went. Checks its own work: if anything removed
        is still only MARKED as removed, it says so and stops, because marked rows keep their words in the files."""
        if not keys:
            return 0
        tbl = self._table()
        before = tbl.count_rows()
        tbl.delete("key IN (" + ",".join(_q(k) for k in keys) + ")")
        self._word_index(tbl)
        self._tidy(tbl)
        h = self.health()
        if h["marked_removed"] or h["removal_files"] or h["versions"] != 1:
            raise IndexError_(f"The removal didn't finish cleanly ({h}). Rebuild the index from the record.")
        return before - tbl.count_rows()

    def health(self) -> dict:
        """Facts about what is on disk. A clean index has no rows that are only marked as removed, no removal files, one version."""
        tbl = self._table()
        st = tbl.stats()
        ddir = os.path.join(self.s.index_dir, self.s.table + ".lance", "_deletions")
        return {"rows": tbl.count_rows(), "marked_removed": int(st.get("num_deleted_rows", 0)),
                "removal_files": len(os.listdir(ddir)) if os.path.isdir(ddir) else 0, "versions": len(tbl.list_versions())}

    def count(self) -> int:
        return self._table().count_rows()
