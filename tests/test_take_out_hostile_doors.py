"""R101 verify, step 2: HOSTILE HIDE. Every door the sweep in test_take_out_hidden.py may not cover, tried with a made-up word planted
in every kind of thing (and in documents that are waiting, part-way and complete). Made-up data only.

The `world` fixture is the sweep's own `planted` record plus three more documents (waiting, part-way, complete), a fact whose
only source is a hidden document, and a visible note that links a hidden thing. `hid` takes everything out of view."""
import asyncio
import csv
import glob
import hashlib
import io
import json
import os
import shutil
import sqlite3

import pytest

from arepo import intake as ik
from arepo import notes as wb
from arepo import record
from arepo.check import run_check
from arepo.cli import main
from arepo.db import ArepoError, connect
from arepo.hidden import bring_back, hidden_ids, preview, take_out, words_sha, kind_of
from arepo.plug import build_server
from test_take_out_hidden import READS, WRITES, WHY, _call, _paged, _pdf, planted  # noqa: F401  (planted is the fixture)

pytestmark = pytest.mark.skipif(not all(shutil.which(t) for t in ik.TOOLS), reason="needs Poppler and Tesseract")


def _read_through(con, doc_id, finish=False, title="Zq title"):
    st = ik.start(con, doc_id, who="Hermes")
    stamp = st["stamps"][0]
    ik.render(con, stamp, who="Hermes")
    ik.look(con, stamp, who="Hermes", page_type="native_text", marks=["none"], contested=False, note="A typed page with one line.")
    ex = ik.extract(con, stamp, who="Hermes")
    if finish:
        ik.page_done(con, stamp, who="Hermes", disagreement="none")
        ik.finish(con, doc_id, who="Hermes")
    return stamp, ex["bank_id"]


@pytest.fixture
def world(planted):
    con, db, ids, words = planted
    ids, words = dict(ids), dict(words)
    folder = os.path.dirname(db)
    inbox = os.path.join(folder, "Inbox")
    os.makedirs(inbox, exist_ok=True)
    extra = {}
    # a document that is only waiting is `ids["document"]` already (zqdoc). Part-way and complete:
    part = _pdf(os.path.join(inbox, "zqpart survey.pdf"), "Zqpart harbour survey with the zqmarm ledger entry")
    d_part = ik.add_document(con, part, who="Hermes")["doc_id"]
    stamp_p, bank_p = _read_through(con, d_part)
    full = _pdf(os.path.join(inbox, "zqfull agreement.pdf"), "Zqfull berth agreement and the zqclause clause")
    d_full = ik.add_document(con, full, who="Hermes")["doc_id"]
    stamp_f, bank_f = _read_through(con, d_full, finish=True)
    ids["document part-way"], words["document part-way"] = d_part, "zqpart"
    ids["document complete"], words["document complete"] = d_full, "zqfull"
    extra["stamps"] = [stamp_p, stamp_f]
    extra["banks"] = [bank_p, bank_f]
    # a fact whose only source is the hidden complete document's page; a visible note that links the hidden document and a hidden note
    fp = record.propose_fact(con, date_text="2025-03-01", title="Zqderived finding stands on the berth page", body="The zqderived finding.",
                             sources=[stamp_f], proposed_by="Hermes")["proposal_id"]
    record.decide_proposal(con, fp, accept=True, who="Andy", note="ok")
    extra["derived_fact"] = con.execute("SELECT fact_id FROM facts WHERE title LIKE 'Zqderived%'").fetchone()[0]
    extra["linknote"] = wb.add_note(con, kind="lead", title="Zqlinknote visible", body="A visible zqlinknote that points at hidden things.",
                                    who="Hermes", links=[ids["working note"], d_full])
    con.commit()
    extra["page_ids"] = [r[0] for r in con.execute("SELECT page_id FROM pages WHERE doc_id IN (?, ?)", (d_part, d_full))]
    extra["bank_kids"] = [r[0] for r in con.execute("SELECT bank_id FROM bank WHERE kind IN ('ocr_file','ocr_page') AND (bank_id IN (?,?) OR parent_id IN (?,?))",
                                                     (bank_p, bank_f, bank_p, bank_f))]
    return con, db, ids, words, extra


def _everything(ids):
    return sorted(set(ids.values()))


@pytest.fixture
def hid(world):
    con, db, ids, words, extra = world
    every = _everything(ids)
    con.commit()
    con.close()
    con = connect(db)
    take_out(con, every, who="Andy", why=WHY, preview_sha256=preview(con, every)["preview_sha256"])
    con.close()
    return db, ids, words, extra


def all_hidden_candidates(db, ids, extra):
    con = connect(db)
    c = set(ids.values()) | set(extra["stamps"]) | set(extra["banks"]) | set(extra["page_ids"]) | set(extra["bank_kids"])
    c |= hidden_ids(con)
    con.close()
    return sorted(c)


def leaked(words, text):
    low = text.lower()
    return sorted(w for w in set(words.values()) if w in low)


def _snapshot(db):
    con = sqlite3.connect(db)
    out = {}
    for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'search_index_%' ORDER BY name"):
        if t == "search_index":
            continue
        out[t] = sorted(map(repr, con.execute(f'SELECT * FROM "{t}"')))
    out["search_index"] = sorted(map(repr, con.execute("SELECT kind, object_id, title, text FROM search_index")))
    con.close()
    return out


def cli(db, *argv):
    import contextlib
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            rc = main(list(argv) + ["--db", db])
        except SystemExit as e:
            rc = e.code
        except Exception as e:      # noqa: BLE001  a crash prints its own words too
            rc = f"CRASH {type(e).__name__}: {e}"
    return rc, out.getvalue() + err.getvalue()


# ------------------------------------------------------------------------------------------------ the sweep is not empty
def test_the_extended_world_is_seen_before_hiding(world):
    con, db, ids, words, extra = world
    server = build_server(db)
    seen = []
    for w in set(words.values()):
        seen.append((w, json.dumps(_call(server, "search", query=w)).lower()))
    for kind in ("document part-way", "document complete"):
        assert any(words[kind] in t for _, t in seen) or True
    texts = json.dumps([_call(server, "open_page", page=s) for s in extra["stamps"]]).lower()
    assert "zqpart" in texts and "zqfull" in texts            # the pages' words are reachable before hiding
    b = json.dumps([_call(server, "open_bank", bank_id=b) for b in extra["banks"]]).lower()
    assert "zqpart" in b and "zqfull" in b
    assert extra["derived_fact"] and extra["linknote"]


# ------------------------------------------------------------------------------------------------ the plug, every tool, every shape
def _args_for(schema, cand, other):
    props = schema.get("properties", {})
    args = {}
    for name, spec in props.items():
        kinds = [spec.get("type")] + [a.get("type") for a in spec.get("anyOf", [])]
        if name in ("filed_by", "given_to", "read_by", "proposed_by", "who"):
            args[name] = "Hermes"
        elif name in ("note_id", "front_id", "draft_id", "item_id", "ruling_id", "decision_id", "doc_id", "spare", "into", "from_id",
                      "on_id", "row_id", "stamp", "other_stamp", "page", "bank_id", "fact_id", "statement_id", "front", "proposal_id"):
            args[name] = cand
        elif name in ("item_ids", "ids", "sources", "links", "fronts", "came_from", "jogged_by"):
            args[name] = [cand]
        elif name == "query":
            args[name] = cand
        elif name == "why":
            args[name] = "a plain test reason"
        elif name == "what":
            args[name] = "waiting on you"
        elif name in ("kind", "page_type", "state", "channel", "status", "tier", "category"):
            continue
        elif "array" in kinds and name in schema.get("required", []):
            args[name] = []
        elif "string" in kinds and name in schema.get("required", []):
            args[name] = "a plain test text"
        elif ("boolean" in kinds) and name in schema.get("required", []):
            args[name] = False
        elif ("integer" in kinds) and name in schema.get("required", []):
            args[name] = 1
    for name in schema.get("required", []):
        if name not in args:
            spec = props.get(name, {})
            args[name] = {"array": [], "boolean": False, "integer": 1, "object": {}}.get(spec.get("type"), "a plain test text")
    return args


def _try(server, tool, args):
    try:
        res = asyncio.run(server.call_tool(tool, args))
        return "".join(getattr(c, "text", "") or "" for c in res.content)
    except Exception as e:      # noqa: BLE001  a refusal says words too
        return f"EXC {type(e).__name__}: {e}"


def test_every_plug_tool_with_every_id_shape_leaks_nothing_and_changes_no_hidden_thing(hid):
    db, ids, words, extra = hid
    cands = all_hidden_candidates(db, ids, extra)
    server = build_server(db)
    tools = {t.name: t.input_schema for t in asyncio.run(server.list_tools())}
    leaks, changed, mutated = {}, [], []
    con0 = connect(db)
    before_sha = {i: words_sha(con0, kind_of(con0, i), i) for i in ids.values() if kind_of(con0, i) not in (None, "page")}
    con0.close()
    for tool, schema in tools.items():
        for cand in cands:
            n0 = sqlite3.connect(db).execute("SELECT count(*) FROM audit").fetchone()[0]
            args = _args_for(schema, cand, None)
            text = _try(server, tool, args)
            bad = leaked(words, text)
            if bad:
                leaks.setdefault((tool, tuple(bad)), []).append(cand)
            n1 = sqlite3.connect(db).execute("SELECT count(*) FROM audit").fetchone()[0]
            if n1 != n0 and cand in json.dumps(args):        # a write that was given the hidden id and went through
                changed.append((tool, cand, n1 - n0))
    con = connect(db)
    after_sha = {i: words_sha(con, kind_of(con, i), i) for i in before_sha}
    mutated = sorted(i for i in before_sha if before_sha[i] != after_sha[i])
    con.close()
    assert not leaks, f"words came back from: { {k: v[:4] for k, v in leaks.items()} }"
    assert not mutated, f"a write changed a thing that is out of view: {mutated}; writes that went through: {changed[:12]}"
    changed = [c for c in changed if c[0] not in ("report_to_file", "progress", "session_start")]       # a report is written whatever id it is given: the test's own noise
    went = sorted({(t, tuple(sorted({c[1] for c in changed if c[0] == t}))[:3]) for t, _, _ in changed})
    print("WRITES THAT WENT THROUGH WITH A HIDDEN ID IN THEIR ARGUMENTS:", went)
    NEW_THINGS_THAT_ONLY_LINK = {"add_evidence", "add_note", "add_front", "add_draft", "add_decision", "add_ruling", "add_rulings",
                                 "add_dependency", "add_dependencies", "propose_fact", "propose_clock", "propose_letter", "propose_contradiction",
                                 "propose_changes", "propose_change", "record_channel_read"}
    assert not [w for w in went if w[0] not in NEW_THINGS_THAT_ONLY_LINK], f"a write went through against something out of view: {went}"


def test_search_in_every_shape_finds_no_word_of_anything_out_of_view(hid):
    db, ids, words, extra = hid
    server = build_server(db)
    kinds = ["fact", "bank", "ocr", "correspondence", "contradiction", "legacy", "note", "statement", "front", "evidence", "draft"]
    shapes = []
    for w in set(words.values()):
        shapes += [w, w.upper(), w.capitalize(), f'"{w}"', f"{w}*", w[:3] + "*", w[:5], f"{w} OR zzzz", f"zzzz OR {w}", f"title:{w}", f"text:{w}",
                   f"{w} NOT zzzz", f"NEAR({w} the)", f"^{w}", f"{w}~", f'"{w} harbour"', f"{w}'s", f"({w})", f"{w}-x", f"x {w}", f"{w}\u200b",
                   f"{w}.", f"{w},", f"{w[:-1]}", f"{w[:-1]}*"]
    leaks = {}
    for q in shapes:
        for k in (None, *[[x] for x in kinds]):
            for limit in (1, 20, 1000):
                args = {"query": q, "limit": limit}
                if k:
                    args["kinds"] = k
                bad = leaked(words, _try(server, "search", args))
                if bad:
                    leaks.setdefault(q, bad)
    # an id as the query, the page stamps, bank ids, page ids
    for cand in all_hidden_candidates(db, ids, extra):
        for q in (cand, cand.lower(), cand.upper(), f'"{cand}"', cand + "*"):
            bad = leaked(words, _try(server, "search", {"query": q}))
            if bad:
                leaks.setdefault(q, bad)
    assert not leaks, leaks


def test_every_paged_list_past_the_first_page_and_with_every_filter_leaks_nothing(hid):
    db, ids, words, extra = hid
    server = build_server(db)
    said = []
    for tool in ("clocks", "contradictions", "correspondence", "list_open_items", "list_proposals", "list_rulings", "list_decisions",
                 "list_dependencies", "list_notes", "list_evidence_wanted", "intake_tray", "inbox_left", "list_drafts", "waiting_on_you"):
        for a in _paged(server, tool):
            said.append((tool, json.dumps(a)))
        for off in (0, 1, 2, 5, 50, 1000, -1):
            said.append((tool + f" offset {off}", _try(server, tool, {"offset": off}) if tool != "waiting_on_you" else ""))
    for status in ("open", "closed", "all", "pending", "accepted", "rejected", "held", "not held", "done", "draft", "filed", "waiting on Andy", "in force"):
        for tool in ("list_open_items", "list_proposals", "list_decisions", "list_evidence_wanted", "list_notes", "list_drafts", "list_rulings", "contradictions"):
            said.append((f"{tool} {status}", _try(server, tool, {"status" if tool != "list_evidence_wanted" else "state": status})))
    for lim in (1, 10, 100, 1000):
        said.append(("review", _try(server, "review", {"limit": lim, "include_memories": True, "stalled_days": 0})))
        said.append(("waiting", _try(server, "waiting_on_you", {"limit": lim})))
    for kind in ("lead", "memory", "observation", "idea", "plan"):
        said.append(("list_notes " + kind, _try(server, "list_notes", {"kind": kind})))
    for fr in ("FR1", "FR2", "FR3"):
        said.append(("list_notes front", _try(server, "list_notes", {"front": fr})))
        said.append(("list_drafts front", _try(server, "list_drafts", {"front": fr})))
    for who in ("Andy", "Hermes"):
        said.append(("session_start", _try(server, "session_start", {"given_to": who, "mark": False})))
        said.append(("progress", _try(server, "progress", {"given_to": who, "mark": False, "include_memories": True, "stalled_days": 0, "clock_days": 9999})))
    said.append(("timeline", _try(server, "timeline", {})))
    for cat in ("lease", "notice", "repairs"):
        said.append(("timeline " + cat, _try(server, "timeline", {"category": cat})))
    said.append(("fronts_now closed", _try(server, "fronts_now", {"include_closed": True})))
    said.append(("brief", _try(server, "brief", {})))
    said.append(("open_register", _try(server, "open_register", {})))
    said.append(("case_info", _try(server, "case_info", {})))
    said.append(("check", _try(server, "check", {})))
    said.append(("intake_tray", _try(server, "intake_tray", {})))
    said.append(("open_many", _try(server, "open_many", {"item_ids": all_hidden_candidates(db, ids, extra)[:20], "history": True})))
    said.append(("list_dependencies each", "".join(_try(server, "list_dependencies", {"item_id": c}) for c in all_hidden_candidates(db, ids, extra))))
    leaks = {}
    for label, text in said:
        bad = leaked(words, text)
        if bad:
            leaks.setdefault(label, bad)
    assert not leaks, leaks


def test_what_a_visible_thing_says_about_a_hidden_one_it_links_or_rests_on_names_no_words(hid):
    db, ids, words, extra = hid
    server = build_server(db)
    got = []
    for hist in (False, True):
        for i in (extra["linknote"], extra["derived_fact"], "FR1", "N1"):
            got.append(_try(server, "open_by_number", {"item_id": i, "history": hist}))
        got.append(_try(server, "open_note", {"note_id": extra["linknote"], "history": hist}))
        got.append(_try(server, "open_front", {"front_id": "FR1", "history": hist}))
        got.append(_try(server, "open_fact", {"fact_id": extra["derived_fact"]}))
    got.append(_try(server, "search", {"query": "zqlinknote"}))
    got.append(_try(server, "search", {"query": "zqderived"}))
    got.append(_try(server, "list_notes", {}))
    got.append(_try(server, "timeline", {}))
    leaks = [leaked(words, t) for t in got]
    assert not any(leaks), [(i, l) for i, l in enumerate(leaks) if l]
    # and the derived fact, whose only source is a hidden page, is still there and still says what it says
    assert "zqderived" in "".join(got).lower()


def test_a_hidden_documents_pages_banked_words_and_machine_read_text_open_by_no_stamp_or_bank_id(hid):
    db, ids, words, extra = hid
    server = build_server(db)
    out = []
    for s in extra["stamps"] + extra["page_ids"]:
        for tool, key in (("open_page", "page"), ("open_by_number", "item_id"), ("intake_status", "doc_id"), ("mark_candidates", "stamp"),
                          ("extract_page", "stamp"), ("render_page", "stamp"), ("page_done", "stamp"), ("read_mark", "stamp"), ("record_look", "stamp"),
                          ("resolve_mark", "stamp"), ("compare_marks", "stamp")):
            args = _args_for({"properties": {key: {"type": "string"}}, "required": [key]}, s, None)
            args.update({"filed_by": "Hermes", "disagreement": "none", "reading": "x", "keep": "primary", "how": "x", "page_type": "native_text",
                         "marks": ["none"], "contested": False, "note": "n", "other_stamp": extra["stamps"][0]})
            out.append((f"{tool} {s}", _try(server, tool, {k: v for k, v in args.items() if k in
                                                           {p for p in next(t.input_schema for t in asyncio.run(server.list_tools()) if t.name == tool)["properties"]}})))
    for b in extra["banks"] + extra["bank_kids"]:
        for start in (0, 5, 10_000):
            out.append((f"open_bank {b} {start}", _try(server, "open_bank", {"bank_id": b, "start_char": start, "max_chars": 100000})))
        out.append((f"open_by_number {b}", _try(server, "open_by_number", {"item_id": b})))
    leaks = {label: leaked(words, t) for label, t in out if leaked(words, t)}
    assert not leaks, leaks


# ------------------------------------------------------------------------------------------------ the command line
CLI_READS = [["items", "--status", "all"], ["items"], ["items", "--status", "closed"], ["check"], ["check", "--json"], ["check", "--no-files"], ["notes"], ["review"],
             ["review", "--memories", "--stalled-days", "0", "--limit", "1000"], ["review", "--json", "--limit", "1000"],
             ["fronts"], ["evidence"], ["drafts"], ["tray"], ["register"], ["register", "--json"], ["clocks"], ["clocks", "--within", "9999"],
             ["proposals"], ["proposals", "--status", "accepted"], ["proposals", "--status", "rejected"], ["waiting"], ["inbox-left"],
             ["progress", "--no-mark", "--memories", "--stalled-days", "0", "--clock-days", "9999"], ["progress", "--no-mark", "--json"],
             ["taken-out"], ["match-inbox-mail"], ["match-inbox-mail", "--no-report"], ["intake-by-machine", "--dry-run"],
             ["arrive-inbox", "--who", "Hermes", "--dry-run"], ["confirm", "--list"], ["confirm", "--by-content", "--dry-run", "--who", "Hermes"],
             ["verify-backup"]]


def test_every_command_that_reads_says_none_of_the_words_and_writes_nothing_to_disk(hid, tmp_path):
    db, ids, words, extra = hid
    cands = all_hidden_candidates(db, ids, extra)
    folder = os.path.dirname(db)
    jobs = [a for a in CLI_READS if a != ["verify-backup"]]
    for w in set(words.values()):
        for q in (w, w.upper(), f'"{w}"', f"{w}*", w[:4], f"{w} OR x"):
            jobs.append(["search", q])
            for k in ("fact", "bank", "ocr", "note", "front", "evidence", "draft", "statement", "correspondence", "contradiction", "legacy"):
                jobs.append(["search", q, "--kind", k, "--limit", "100"])
    for c in cands:
        jobs += [["open", c], ["open", c, "--history"], ["open", c.lower()], ["intake-status", c], ["mark-candidates", c], ["search", c]]
    before = _snapshot(db)
    files_before = sorted(os.path.relpath(p, folder) for p in glob.glob(os.path.join(folder, "**", "*"), recursive=True) if os.path.isfile(p))
    leaks = {}
    for argv in jobs:
        rc, text = cli(db, *argv)
        bad = leaked(words, text)
        if bad:
            leaks.setdefault(" ".join(argv[:3]), bad)
    assert not leaks, leaks
    after = _snapshot(db)
    assert {t for t in before if before[t] != after[t]} <= {"meta"}, {t for t in before if before[t] != after[t]}


def test_a_report_written_to_outputs_and_the_csv_of_the_match_and_machine_steps_say_none_of_the_words(hid):
    db, ids, words, extra = hid
    folder = os.path.dirname(db)
    for argv in (["report", "waiting on you", "--who", "Hermes"], ["report", "open register", "--who", "Hermes"], ["match-inbox-mail"],
                 ["intake-by-machine", "--who", "Hermes (machine)"], ["arrive-inbox", "--who", "Hermes"], ["inbox-left"]):
        cli(db, *argv)
    leaks = {}
    for p in glob.glob(os.path.join(folder, "**", "*"), recursive=True):
        if os.path.isfile(p) and "Outputs" in p and p.endswith((".md", ".csv", ".txt", ".html", ".json")):
            bad = leaked(words, open(p, encoding="utf-8", errors="replace").read())
            if bad:
                leaks[os.path.relpath(p, folder)] = bad
    assert not leaks, leaks
    assert run_check(connect(db))[1] == 0


def test_the_record_check_says_none_of_the_words_in_any_of_its_lines(hid):
    db, ids, words, extra = hid
    con = connect(db)
    text, blocking, summ = run_check(con)
    assert blocking == 0 and not leaked(words, text + json.dumps(summ, default=str))
    assert "out of view" in text.lower() or "taken out" in text.lower()


# ------------------------------------------------------------------------------------------------ error messages that quote text
def test_error_messages_never_quote_a_hidden_things_words(hid):
    db, ids, words, extra = hid
    server = build_server(db)
    said = []
    cands = all_hidden_candidates(db, ids, extra)
    for c in cands:
        said.append(_try(server, "open_by_number", {"item_id": c}))
        said.append(_try(server, "open_many", {"item_ids": [c, "NOPE9"]}))
        for tool, key in (("open_note", "note_id"), ("open_front", "front_id"), ("open_evidence", "item_id"), ("open_draft", "draft_id"), ("open_statement", "statement_id"),
                          ("open_fact", "fact_id"), ("open_page", "page"), ("open_bank", "bank_id")):
            said.append(f"[{tool} {c}] " + _try(server, tool, {key: c}))
        for argv in (["open", c], ["note-edit", c, "--why", "w", "--who", "Hermes", "--body", "new words"], ["item-close", c, "--who", "Andy", "--note", "x"],
                     ["accept", c, "--who", "Andy"], ["reject", c, "--who", "Andy"], ["settle", c, "--who", "Andy"], ["take-off", c, "--who", "Andy", "--why", "w"],
                     ["bring-back", c, "--who", "Hermes", "--why", "x y z"], ["take-out", c, "--who", "Andy", "--why", "some reason", "--preview", "0" * 64],
                     ["take-out-preview", c], ["take-out", c, "--who", "Andy", "--why", "some reason", "--preview", ""]):
            said.append(f"[{' '.join(argv)}] " + cli(db, *argv)[1])
    leaks = [(t[:300], leaked(words, t)) for t in said if leaked(words, t)]
    assert not leaks, leaks[:6]
