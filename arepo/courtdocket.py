"""The court's own live docket, read from the court's public case portal. Read-only; nothing goes into the record.

The address is fixed: one host, one path, and a case id made only of digits. Nothing here takes a URL.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from datetime import datetime, timezone

HOST = "cap.lacourt.ca.gov"
PATH = "/bff/case-details/"
PROPERTIES = "CaseParties,hearings,events,documents"
TIMEOUT = 30
MAX_BYTES = 5 * 1024 * 1024
WHATS = ("all", "hearings", "documents", "parties")
NO_ID = ("No court case id is set for this case, so nothing was fetched. Ask Andy to add --court-case-id <number> "
         "to the arepo plug's arguments in Hillside's config.")


class DocketError(Exception):
    pass


def valid_id(case_id) -> str:
    s = str(case_id or "").strip()
    if not (s.isascii() and s.isdigit()):
        raise DocketError("The court case id must be digits only.")
    return s


def url_for(case_id) -> str:
    return f"https://{HOST}{PATH}{valid_id(case_id)}?includeProperties={PROPERTIES}"


def public_page(case_id) -> str:
    return f"https://{HOST}/"


def fetch(case_id) -> dict:
    url = url_for(case_id)
    req = urllib.request.Request(url, headers={"Provider": "ECourt", "Accept": "application/json", "User-Agent": "arepo-plug/1"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            raw = r.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise DocketError("the answer was larger than 5 MB")
        data = json.loads(raw.decode("utf-8"))
    except DocketError as e:
        why = str(e)
    except urllib.error.HTTPError as e:
        why = f"HTTP {e.code}"
    except (urllib.error.URLError, OSError, ValueError) as e:
        why = str(getattr(e, "reason", None) or e)
    else:
        return data
    raise DocketError(f"The court's portal didn't answer ({why}); try again or ask Andy to check the case page {public_page(case_id)}")


def _case(data) -> dict:
    try:
        return data[0]["result"][0]
    except (KeyError, IndexError, TypeError):
        raise DocketError("The court's portal answered, but not with a case I can read. Ask Andy to check the case page.")


def _day(s) -> str:
    return (s or "")[:10]


def summarise(data, since: str | None = None, what: str = "all") -> dict:
    if what not in WHATS:
        raise DocketError(f"what must be one of: {', '.join(WHATS)}.")
    if since is not None and not (len(since) == 10 and since[4] == "-" and since[7] == "-" and since.replace("-", "").isdigit()):
        raise DocketError("since must be a date, YYYY-MM-DD.")
    c = _case(data)
    out = {"case_number": c.get("number"), "title": c.get("title")}
    if what in ("all", "hearings"):
        hs = sorted(c.get("hearings") or [], key=lambda h: h.get("time") or "")
        out["hearings"] = [
            {"date": _day(h.get("time")), "time": (h.get("time") or "")[11:16], "what": (h.get("type") or {}).get("description"),
             "department": h.get("department"), "comment": h.get("comment"), "status": (h.get("status") or {}).get("description"),
             "result": (h.get("result") or {}).get("description"), "canceled": bool(h.get("isCanceled"))}
            for h in hs if not since or _day(h.get("time")) >= since]
        out["times_are"] = "Pacific (as the court gives them)"
    if what in ("all", "documents"):
        ds = sorted(c.get("documents") or [], key=lambda d: d.get("fileDate") or "")
        out["documents"] = [
            {"date": _day(d.get("fileDate")), "name": d.get("name"), "filed_by": d.get("filedBy"), "id": d.get("documentId")}
            for d in ds if not since or _day(d.get("fileDate")) >= since]
    if what in ("all", "parties"):
        out["parties"] = [
            {"name": (p.get("names") or [{}])[0].get("fullName"), "type": (p.get("type") or {}).get("description"),
             "firm": ", ".join((p.get("agencyNumbers") or {}).values()) or None}
            for p in c.get("caseParties") or []]
    return out


def docket(case_id, since=None, what="all") -> dict:
    if not str(case_id or "").strip():
        return {"error": NO_ID}
    try:
        out = summarise(fetch(case_id), since, what or "all")
    except DocketError as e:
        return {"error": str(e)}
    out["fetched_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    out["source"] = url_for(case_id)
    return out
