"""R119 P3: a made-up record for the reads: documents made by the existing arrival code (add_document, the step `arrive` calls
for every file it makes), each given the header line the reader would write, with the code's own log function. Made-up data only."""
from __future__ import annotations

import json
import os
from pathlib import Path

from arepo.db import audit, connect, now

import email_world as ew


class World:
    def __init__(self, db: str):
        self.db = db
        self.con = connect(db)
        self.case = Path(db).parent
        (self.case / "Inbox").mkdir(exist_ok=True)
        self.k = 0
        self.by_n = {}

    def doc(self, status: str = "in record") -> str:
        """One new document, taken in by add_document (as arrive does), set 'in record' unless told 'received'."""
        from arepo.intake import add_document
        self.k += 1
        p = self.case / "Inbox" / f"w{self.k}.txt"
        p.write_text(f"made-up file number {self.k}\n", encoding="utf-8")
        did = add_document(self.con, f"Inbox/w{self.k}.txt", who="Hermes", source="made up")["doc_id"]
        if status != "received":
            from arepo.prints import vouch
            self.con.execute("UPDATE documents SET status = 'in record' WHERE doc_id = ?", (did,))
            vouch(self.con, [("document", did)], "Hermes", "intake-done", did, {"made": "up"})      # the log vouches for it as it now stands
            self.con.commit()
        return did

    def put(self, did: str, line: dict, who: str = "Hermes") -> None:
        audit(self.con, who, "email-headers", did, line)
        self.con.commit()

    def add(self, raw: bytes, n=None, status: str = "in record", keep_addresses: bool = True, line: bool = True) -> str:
        did = self.doc(status)
        if line:
            self.put(did, ew.line_of(raw, keep_addresses=keep_addresses))
        if n is not None:
            self.by_n[n] = did
        return did

    def add_real(self, raw: bytes) -> str:
        """One email taken in by the REAL arrival (its page, its `arrive` line, its own header line and search row), then put in the
        record as a finished intake leaves it. A record made this way passes the record check, which `add` (a plain text document
        with a line laid on it by hand) does not: use it where the record is erased or backed up (the erase proves its backup by the check).
        The page is made by a stand-in converter (a made-up PDF), as the check's tests do."""
        from unittest import mock
        from arepo import arrivals
        from arepo.prints import vouch
        self.k += 1
        rel = f"Inbox/real{self.k}.eml"
        (self.case / rel).write_bytes(raw)
        with mock.patch.object(arrivals, "page_to_pdf", lambda markup, name: (b"%PDF-1.4 made up " + markup.encode("utf-8"), "test converter")):
            res = arrivals.arrive(self.con, rel, who="Hermes", source="made up")
        did = res["in_tray"][0]["doc_id"]
        self.con.execute("UPDATE documents SET status = 'in record' WHERE doc_id = ?", (did,))
        vouch(self.con, [("document", did)], "Hermes", "intake-done", did, {"made": "up"})
        self.con.commit()
        return did

    def numbered(self, raws, skip=()):
        """raws: the list from reply_chain etc. (email k is number k). Returns {number: doc_id}; numbers in skip are not taken in."""
        out = {}
        for k, raw in enumerate(raws, 1):
            if k in skip:
                continue
            out[k] = self.add(raw, k)
        return out

    def bulk(self, raws, status: str = "in record"):
        """Many documents fast: direct rows (for the paging and the speed tests only)."""
        con = self.con
        case_id = con.execute("SELECT case_id FROM cases LIMIT 1").fetchone()[0]
        first = int(con.execute("SELECT max(CAST(substr(doc_id, 4) AS INTEGER)) FROM documents").fetchone()[0]) + 1
        ids = []
        for i, raw in enumerate(raws):
            did = f"DOC{first + i:04d}"
            con.execute("INSERT INTO documents(doc_id, case_id, file_name, file_path, sha256, container_type, source_location, page_total, "
                        "added_at, legacy_ref, status, held_at, held_sha256, held_how) VALUES (?,?,?,?,?,?,?,NULL,?,NULL,?,NULL,NULL,NULL)",
                        (did, case_id, f"b{first + i}.pdf", f"/made/up/b{first + i}.pdf", f"{first + i:064x}", "pdf", "made up", now(), status))
            audit(con, "Hermes", "email-headers", did, ew.line_of(raw) if not isinstance(raw, dict) else raw)
            ids.append(did)
        con.commit()
        return ids


def words_of(answer) -> str:
    """Every string in an answer, keys included, in one text."""
    return json.dumps(answer, ensure_ascii=False, sort_keys=True)
