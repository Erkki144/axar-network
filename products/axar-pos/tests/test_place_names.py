"""F144: a place or a till gets a new name; what was printed and signed before it stays as it was."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from sqlalchemy import select
from test_auth import approve, open_drawer, refund, refund_body, settings, shop, sold, world  # noqa: F401
from test_day_closing import close

from axar_pos.models import AuthEvent, Location


def rename(adm, clock, loc=None, reg=None):
    """(id, new name) of a place, of a till, or of both."""
    clock.at += timedelta(minutes=1)
    for what, new in (("locations", loc), ("registers", reg)):
        if new:
            r = adm.put(f"/api/v1/admin/{what}/{new[0]}", {"name": new[1]})
            assert r.status_code == 200, r.text
    clock.at += timedelta(minutes=1)


def test_receipts_printed_again_keep_the_names_of_their_day(shop, sold):  # noqa: F811
    till, adm, clock = shop["till"], shop["adm"], shop["w"].clock
    body = refund_body(shop, sold)
    back = refund(shop, sold["id"], body, approve(shop, sold["id"], body).json()["approval_id"])
    assert back.status_code == 201, back.text
    papers = [f"/api/v1/sales/{sold['id']}/receipt.txt", f"/api/v1/refunds/{back.json()['id']}/receipt.txt"]
    before = [till.get(p).text for p in papers]
    assert all("t-a L1 · Kassa L1R1" in text for text in before)
    for loc, reg in (('Uus "Aia" koht', "Terrassi kassa"), ("Kolmas koht", "Kolmas kassa")):
        rename(adm, clock, (shop["loc"], loc), (shop["reg"], reg))
        assert [till.get(p).text for p in papers] == before
        new = till.sell(shop["reg"])
        assert new.status_code == 201, new.text
        papers.append(f"/api/v1/sales/{new.json()['id']}/receipt.txt")
        before.append(till.get(papers[-1]).text)
        assert f"{loc} · {reg}" in before[-1]                       # the new name from its own moment on


def test_switching_a_till_off_and_on_is_not_a_new_name(shop, sold):  # noqa: F811
    till, adm, clock = shop["till"], shop["adm"], shop["w"].clock
    url = f"/api/v1/sales/{sold['id']}/receipt.txt"
    before = adm.get(url).text                    # the office reads it: a switched-off till lets nobody work on it
    assert "t-a L1 · Kassa L1R1" in before
    drawer = till.get(f"/api/v1/registers/{shop['reg']}/drawer").json()["drawer"]
    close(till, drawer["id"], drawer["expected_cents"])
    for change in ({"active": False}, {"active": True}, {"name": "Uus kassa"}):
        clock.at += timedelta(minutes=1)
        assert adm.put(f"/api/v1/admin/registers/{shop['reg']}", change).status_code == 200
        assert adm.get(url).text == before


def test_two_new_names_at_once_each_log_the_name_they_replaced(shop):  # noqa: F811
    """Without taking turns both would log the first name, and a receipt between them would print the wrong one."""
    adm = shop["adm"]
    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(lambda n: adm.put(f"/api/v1/admin/locations/{shop['loc']}", {"name": f"Koht {n}"}).status_code,
                              range(24)))
    assert codes == [200] * 24
    with shop["w"].app.state.session_factory() as s:
        log = [json.loads(d) for d in s.scalars(select(AuthEvent.detail).where(
            AuthEvent.tenant_id == "t-a", AuthEvent.event == "location.changed").order_by(AuthEvent.id))]
        assert [x["before"] for x in log] == ["t-a L1"] + [x["after"] for x in log[:-1]]
        assert s.get(Location, shop["loc"]).name == log[-1]["after"]
