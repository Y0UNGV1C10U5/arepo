"""The court_docket tool: the court's live docket, read from one fixed public address. No live network: urlopen is replaced."""
import asyncio
import io
import json
import pathlib
import urllib.error

import pytest

from arepo import courtdocket as cd
from arepo import plug

FIX = pathlib.Path(__file__).parent / "fixtures" / "court-docket-probe.json"


@pytest.fixture
def data():
    return json.loads(FIX.read_text())


def _call(srv, **args):
    return json.loads(asyncio.run(srv.call_tool("court_docket", args)).content[0].text)


class _Resp(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): return False


def _serve_fixture(monkeypatch, seen=None):
    def fake(req, timeout=None):
        if seen is not None:
            seen.append((req.full_url, dict(req.header_items()), timeout))
        return _Resp(FIX.read_bytes())
    monkeypatch.setattr(cd.urllib.request, "urlopen", fake)


def test_fixture_counts_and_latest_hearing(data):
    out = cd.summarise(data)
    assert len(out["hearings"]) == 13 and len(out["documents"]) == 35 and out["parties"]
    last = out["hearings"][-1]
    assert last["date"] == "2027-04-13" and last["what"] == "Jury Trial"
    assert [h["date"] for h in out["hearings"]] == sorted(h["date"] for h in out["hearings"])
    assert [d["date"] for d in out["documents"]] == sorted(d["date"] for d in out["documents"])


def test_since_filter(data):
    out = cd.summarise(data, since="2026-01-01")
    assert out["hearings"] and all(h["date"] >= "2026-01-01" for h in out["hearings"])
    assert all(d["date"] >= "2026-01-01" for d in out["documents"])
    assert len(out["hearings"]) < 13 and len(out["documents"]) < 35


def test_what_filter(data):
    assert set(cd.summarise(data, what="hearings")) >= {"hearings"} and "documents" not in cd.summarise(data, what="hearings")
    o = cd.summarise(data, what="parties")
    assert "parties" in o and "hearings" not in o and "documents" not in o
    assert "documents" in cd.summarise(data, what="documents") and "parties" not in cd.summarise(data, what="documents")
    with pytest.raises(cd.DocketError):
        cd.summarise(data, what="everything")
    with pytest.raises(cd.DocketError):
        cd.summarise(data, since="last week")


def test_no_case_id_says_so_and_does_not_fetch(monkeypatch):
    monkeypatch.setattr(cd.urllib.request, "urlopen", lambda *a, **k: pytest.fail("fetched with no case id"))
    out = cd.docket("")
    assert "No court case id" in out["error"]
    assert "No court case id" in cd.docket(None)["error"]


def test_url_only_fixed_host_and_digits():
    assert cd.url_for("5973374").startswith("https://cap.lacourt.ca.gov/bff/case-details/5973374?includeProperties=")
    for bad in ("../x", "5973374/../../a", "59 73", "5973374?x=1", "http://evil/1", "１２３", "-1"):
        with pytest.raises(cd.DocketError):
            cd.url_for(bad)
    assert "digits only" in cd.docket("abc")["error"]


def test_docket_fetches_with_provider_header(monkeypatch):
    seen = []
    _serve_fixture(monkeypatch, seen)
    out = cd.docket("5973374", what="hearings")
    url, headers, timeout = seen[0]
    assert url == cd.url_for("5973374") and headers["Provider"] == "ECourt" and timeout == 30
    assert out["source"] == url and out["fetched_at"].endswith("Z") and len(out["hearings"]) == 13


@pytest.mark.parametrize("exc", [urllib.error.URLError("timed out"), urllib.error.HTTPError("u", 503, "x", {}, None), TimeoutError("slow")])
def test_network_error_is_plain(monkeypatch, exc):
    def boom(*a, **k): raise exc
    monkeypatch.setattr(cd.urllib.request, "urlopen", boom)
    err = cd.docket("5973374")["error"]
    assert err.startswith("The court's portal didn't answer (") and "try again or ask Andy to check the case page https://cap.lacourt.ca.gov/" in err


def test_oversize_and_garbage(monkeypatch):
    monkeypatch.setattr(cd.urllib.request, "urlopen", lambda *a, **k: _Resp(b"x" * (cd.MAX_BYTES + 5)))
    assert "larger than 5 MB" in cd.docket("1")["error"]
    monkeypatch.setattr(cd.urllib.request, "urlopen", lambda *a, **k: _Resp(b"not json"))
    assert "didn't answer" in cd.docket("1")["error"]
    monkeypatch.setattr(cd.urllib.request, "urlopen", lambda *a, **k: _Resp(b"[]"))
    assert "not with a case I can read" in cd.docket("1")["error"]


def test_tool_through_the_plug(sample_db, monkeypatch):
    db, _ = sample_db
    monkeypatch.setattr(cd.urllib.request, "urlopen", lambda *a, **k: pytest.fail("fetched with no case id"))
    assert "No court case id" in _call(plug.build_server(db))["error"]
    _serve_fixture(monkeypatch)
    out = _call(plug.build_server(db, court_case_id="5973374"), since="2027-01-01", what="hearings")
    assert out["hearings"][-1]["what"] == "Jury Trial" and "documents" not in out
    tool = next(t for t in asyncio.run(plug.build_server(db).list_tools()) if t.name == "court_docket")
    assert set(tool.input_schema["properties"]) == {"since", "what"}          # no URL or case id can be passed in


def test_plug_flag_reaches_serve(monkeypatch):
    from arepo import cli
    seen = {}
    monkeypatch.setattr(plug, "serve", lambda db, **kw: seen.update(db=db, **kw))
    assert cli.main(["plug", "--db", "x.db", "--court-case-id", "5973374"]) == 0
    assert seen["court_case_id"] == "5973374"
    assert cli.main(["plug", "--db", "x.db"]) == 0 and seen["court_case_id"] is None


def test_guard_classes_it_read_only():
    import importlib.util, sys
    spec = importlib.util.spec_from_file_location("rg_docket", pathlib.Path(__file__).parent.parent / "hermes" / "record_guard.py")
    rg = importlib.util.module_from_spec(spec); sys.modules["rg_docket"] = rg; spec.loader.exec_module(rg)
    assert "court_docket" in rg.PLUG_READS
    assert not any("court_docket" in c for c in (rg.PLUG_RECORD, rg.PLUG_PROPOSE, rg.PLUG_WORKBENCH))



def test_court_case_id_case_setting(sample_db):
    sample_db = sample_db[0] if isinstance(sample_db, tuple) else sample_db
    """The case id can be kept as a case setting (digits only); the plug falls back to it."""
    import sqlite3
    from arepo import cli
    from arepo.db import ArepoError
    with pytest.raises(ArepoError):
        cli.cmd_setting(type("A", (), {"db": sample_db, "name": "court_case_id", "value": "59x", "who": "test"})())
    cli.cmd_setting(type("A", (), {"db": sample_db, "name": "court_case_id", "value": "5973374", "who": "test"})())
    v = json.loads(sqlite3.connect(sample_db).execute("SELECT settings_json FROM cases").fetchone()[0])
    assert v["court_case_id"] == "5973374"
    assert plug.build_server(sample_db) is not None
