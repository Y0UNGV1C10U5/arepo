"""R117: an email the owner SENT arrives like any other .eml. What a Sent-folder copy has that a received copy doesn't
(Bcc, no Received lines) must not make one message go in twice, and must not be lost from the page. Made-up data only."""
import email.message
import json
import os
from pathlib import Path

from arepo import arrivals
from arepo.arrivals import arrive
from arepo.db import connect
from test_arrivals_r116 import stand_in  # noqa: F401

MID = "<sent-0001@mail.example.com>"


def _sent(case, name, bcc=None, received=False, body="Please confirm the inspection for Thursday at 9.", mid=MID, to="Manager <manager@example.com>"):
    m = email.message.EmailMessage()
    if received:
        m["Received"] = "from mx.example.com by inbound.example.org; Tue, 10 Nov 2026 09:15:04 -0800"
        m["Delivered-To"] = "tenant@example.com"
    m["From"], m["To"], m["Cc"] = "Tenant <tenant@example.com>", to, "Tenant <tenant@example.com>"
    if bcc:
        m["Bcc"] = bcc
    m["Date"], m["Subject"] = "Tue, 10 Nov 2026 09:15:00 -0800", "Boiler inspection on Thursday"
    if mid:
        m["Message-ID"] = mid
    m.set_content(body)
    p = Path(case) / "Inbox" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(bytes(m))
    return p


def _page_of(con, folder, res):
    """The words of the page Arepo made from the email (the stand-in maker keeps the page's markup inside the made-up PDF)."""
    return (Path(folder) / res["in_tray"][0]["file"]).read_bytes().decode("utf-8", "replace")


def test_a_sent_email_goes_in_and_its_page_shows_who_it_was_sent_and_blind_copied_to(lanes_db, stand_in):
    folder = os.path.dirname(lanes_db)
    _sent(folder, "sent.eml", bcc="Adviser <adviser@example.net>")
    con = connect(lanes_db)
    res = arrive(con, "Inbox/sent.eml", who="Hermes")
    assert len(res["in_tray"]) == 1
    page = _page_of(con, folder, res)
    for want in ("tenant@example.com", "manager@example.com", "adviser@example.net", "Bcc", "sent-0001@mail.example.com"):
        assert want in page, want


def test_the_sent_copy_and_the_copy_that_came_back_to_me_go_in_once_whichever_is_first(lanes_db, stand_in):
    for first, second in (("sent.eml", "came-back.eml"), ("came-back.eml", "sent.eml")):
        folder = os.path.dirname(lanes_db)
        for n in ("sent.eml", "came-back.eml"):
            (Path(folder) / "Inbox" / n).unlink(missing_ok=True)
        mid = f"<{first}-0002@mail.example.com>"
        _sent(folder, "sent.eml", bcc="Adviser <adviser@example.net>", mid=mid, body=f"Made-up words for {first}.")
        _sent(folder, "came-back.eml", received=True, mid=mid, body=f"Made-up words for {first}.")
        con = connect(lanes_db)
        docs = con.execute("SELECT count(*) FROM documents").fetchone()[0]
        one = arrive(con, f"Inbox/{first}", who="Hermes")
        two = arrive(con, f"Inbox/{second}", who="Hermes")
        assert len(one["in_tray"]) == 1 and two["in_tray"] == [] and two["copy_of"]["original"] == f"Inbox/{first}", (first, two)
        assert con.execute("SELECT count(*) FROM documents").fetchone()[0] == docs + 1


def test_my_reply_and_the_email_it_answers_are_two_documents(lanes_db, stand_in):
    folder = os.path.dirname(lanes_db)
    _sent(folder, "theirs.eml", mid="<theirs-0003@mail.example.com>", body="Can you do Thursday at 9?", received=True)
    _sent(folder, "mine.eml", mid="<mine-0003@mail.example.com>", body="Yes.\n\n> Can you do Thursday at 9?")
    con = connect(lanes_db)
    a, b = arrive(con, "Inbox/theirs.eml", who="Hermes"), arrive(con, "Inbox/mine.eml", who="Hermes")
    assert len(a["in_tray"]) == 1 and len(b["in_tray"]) == 1 and "copy_of" not in b
