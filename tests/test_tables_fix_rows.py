"""Fixes for the hostile review's breaks in the four tables (docket, discovery, authorities, costs). One extra test per promise,
beside the hostile file's own. Made-up data only."""
import json

import pytest

from arepo import clocks as clk
from arepo import erase, hidden
from arepo.check import run_check
from arepo.db import ArepoError, connect, verify_audit
from arepo.tables import discovery as dv
from erase_helpers import WHY, hide, places
from tables_world import PROOF, RULE, call, open_case, out, seed, serve, server_for, tick


# ---- breaks 13 and 14: a clock made from a discovery row never holds the row's title
def test_a_clock_made_from_a_discovery_row_holds_its_number_not_its_title(lanes_db):
    con = open_case(lanes_db)
    ids = seed(con)
    r = serve(con, ids["discovery"])
    tick(con, r["proposal_id"])
    label = con.execute("SELECT label FROM clocks WHERE from_proposal = ?", (r["proposal_id"],)).fetchone()[0]
    assert "zqdisc" not in label.lower() and ids["discovery"] in label
    payload = con.execute("SELECT payload_json FROM proposals WHERE proposal_id = ?", (r["proposal_id"],)).fetchone()[0]
    assert "zqdisc" not in payload.lower()



def test_the_title_is_read_with_the_clock_while_the_row_is_in_view_and_comes_back_with_it(lanes_db):
    con = open_case(lanes_db)
    ids = seed(con)
    r = serve(con, ids["discovery"])
    tick(con, r["proposal_id"])
    s = server_for(lanes_db)
    seen = lambda: json.dumps([call(s, "clocks"), call(s, "list_proposals", status="accepted")]).lower()
    assert "zqdisc" in seen()
    out(con, ids["discovery"])
    assert "zqdisc" not in seen()
    hidden.bring_back(con, ids["discovery"], who="Andy", why="back in view")
    con.commit()
    assert "zqdisc" in seen()


def test_the_waiting_card_for_a_discovery_clock_names_the_row_in_words(lanes_db):
    con = open_case(lanes_db)
    ids = seed(con)
    serve(con, ids["discovery"])
    from arepo import waiting
    text = json.dumps(waiting.waiting_on_you(con) if hasattr(waiting, "waiting_on_you") else waiting.items(con)).lower()
    assert "zqdisc" in text


def test_the_erase_of_a_served_row_leaves_the_chain_proving_and_the_check_clean(lanes_db):
    con = open_case(lanes_db)
    ids = seed(con, doc="DOC0003", stamp="SMP000004")
    r = serve(con, ids["discovery"])
    tick(con, r["proposal_id"])
    hide(con, [ids["discovery"]])
    ep = erase.preview(con, [ids["discovery"]])
    erase.erase(con, [ids["discovery"]], who="Andy", why=WHY, preview_sha256=ep["preview_sha256"])
    con.commit()
    con.close()
    con = connect(lanes_db)
    assert places(lanes_db, "zqdisc") == 0
    assert verify_audit(con)[1] is None and run_check(con, files=False)[1] == 0 and erase.problems(con, files=False) == []
    assert clk.shown_label(con, con.execute("SELECT label FROM clocks WHERE from_proposal IS NOT NULL").fetchone()[0]).count("zq") == 0


# ---- break 17: a CSV line with more or fewer cells than the header is refused, naming the line, all or none
@pytest.mark.parametrize("bad", ["DOC0002,2025-03-01,Order, setting the hearing,Zqparty", "DOC0002,2025-03-01,Order setting the hearing", "DOC0002,2025-03-01,Order,Zqparty,extra,more"])
def test_a_csv_line_with_the_wrong_number_of_cells_is_refused_naming_the_line_and_nothing_is_loaded(lanes_db, tmp_path, bad):
    from arepo.tables import docket as dk
    con = open_case(lanes_db)
    p = tmp_path / "r.csv"
    p.write_text(f"doc_id,filed_on,entry_text,party\nDOC0002,2025-03-01,Fine entry,Zqp\n{bad}\nDOC0002,2025-03-02,Another,Zqp\n", encoding="utf-8")
    for dry in (True, False):
        with pytest.raises(ArepoError, match="Line 3"):
            dk.load_csv(con, str(p), who="H", dry_run=dry)
        assert con.execute("SELECT count(*) FROM docket").fetchone()[0] == 0 and con.execute("SELECT count(*) FROM docket_versions").fetchone()[0] == 0
    p.write_text('doc_id,filed_on,entry_text,party\nDOC0002,2025-03-01,"Order, setting the hearing",Zqp\n', encoding="utf-8")
    assert dk.load_csv(con, str(p), who="H")["entries"] == 1
