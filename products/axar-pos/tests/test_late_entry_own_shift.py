"""#81: an entry that waited for review is recorded in the shift it was made in. Before: a retry put yesterday's
sale in the drawer open now, so one shift was over and the next one short by the same money."""

import json
from datetime import timedelta

import pytest
from test_auth import open_drawer, settings, shop, world  # noqa: F401 - fixtures
from test_drawer_sync import close, deliver, move, retry, set_price, waiting
from test_edge_login import KATI
from test_edge_setup import central, code_for, make_till, till  # noqa: F401 - fixtures
from test_refund_number_kept import give_back

from axar_pos import reconcile, services
from axar_pos.models import AuthEvent, DrawerSession, OutboxEvent, Refund, Sale


@pytest.fixture
def kati(shop, till):
    assert till.enroll(code_for(shop)).status_code == 201
    k = till.unlock(KATI)
    till.unlock("7351")                                      # the till learns the manager's PIN
    return k


EARLIER = ("closed", 700, 700, 0)


def drawers(shop):
    return sorted(central(shop, DrawerSession), key=lambda x: x.id)


def shifts(shop):
    return [(x.status, x.expected_cents, x.counted_cents, x.variance_cents) for x in drawers(shop)]


def r1(shop):
    with shop["w"].app.state.session_factory() as s:
        return reconcile._drawers(s, "t-a").out()["status"]


def waiting_sale(shop, till, kati, *, next_shift=True):
    """An earlier shift without sales; one shift whose only sale waits, closed and counted right on the till; then the next shift is open."""
    earlier = open_drawer(kati, shop["reg"], 700)["id"]
    assert close(kati, earlier, 700).status_code == 200
    d = open_drawer(kati, shop["reg"], 1_000)["id"]
    kati.sell(shop["reg"])
    assert close(kati, d, 1_250).status_code == 200
    if next_shift:
        open_drawer(kati, shop["reg"], 500)
    set_price(shop, 300)                                     # as if the centre always had 3,00: no proof
    deliver(till)
    set_price(shop, 250)
    assert waiting(shop) == [("sale", "price_mismatch")]
    assert shifts(shop)[:2] == [EARLIER, ("closed", 1_000, 1_250, 250)]


def test_a_late_sale_goes_to_its_own_shift_and_not_to_the_open_one(shop, till, kati):
    waiting_sale(shop, till, kati)
    retry(shop, "sale")
    assert shifts(shop) == [EARLIER, ("closed", 1_250, 1_250, 0), ("open", None, None, None)]
    _, first, second = drawers(shop)
    assert (first.cash_sales_cents, first.sale_count, second.cash_sales_cents, second.sale_count) == (250, 1, 0, 0)
    assert first.note.endswith(services.LATE_NOTE)
    assert [x.drawer_session_id for x in central(shop, Sale)] == [first.id] and r1(shop) == "ok"
    [log] = central(shop, AuthEvent, AuthEvent.event == "sync.added_to_closed_shift")
    assert json.loads(log.detail)["drawer"] == first.id and log.staff_id
    ev = [x for x in central(shop, OutboxEvent, OutboxEvent.type == "drawer.closed") if x.aggregate_id == str(first.id)]
    assert [(x.aggregate_version, json.loads(x.payload)["variance_cents"]) for x in ev] == [(2, 250), (3, 0)]
    assert r1(shop) == "ok"


def test_it_can_still_be_recorded_when_no_shift_is_open(shop, till, kati):
    waiting_sale(shop, till, kati, next_shift=False)
    retry(shop, "sale")
    assert shifts(shop) == [EARLIER, ("closed", 1_250, 1_250, 0)]


def test_a_refund_waits_for_its_sale_and_both_go_to_their_shift(shop, till, kati):
    d = open_drawer(kati, shop["reg"], 0)["id"]
    kati.sell(shop["reg"])
    give_back(kati, till, till.rows(Sale)[0].receipt_label, 1)
    assert close(kati, d, 0).status_code == 200
    open_drawer(kati, shop["reg"], 500)
    set_price(shop, 300)
    deliver(till)
    set_price(shop, 250)
    retry(shop, "refund", 409)
    retry(shop, "sale")
    assert shifts(shop)[0] == ("closed", 250, 0, -250)
    retry(shop, "refund")
    first, second = drawers(shop)
    assert shifts(shop)[0] == ("closed", 0, 0, 0) and (first.refund_count, second.refund_count) == (1, 0)
    assert [x.drawer_session_id for x in central(shop, Refund)] == [first.id]
    assert first.note.count(services.LATE_NOTE) == 1 and r1(shop) == "ok"


def office_close(shop, cents):
    """The office closes the till's shift while the till is still working."""
    [d] = central(shop, DrawerSession, DrawerSession.status == "open")
    with shop["w"].app.state.session_factory() as s:
        services.close_drawer(s, "t-a", d.id, "x", cents, None, shop["w"].clock())
    return d.id


def test_the_tills_own_sending_never_changes_a_closed_shift(shop, till, kati):
    d = open_drawer(kati, shop["reg"], 1_000)["id"]
    deliver(till)
    office_close(shop, 1_000)
    kati.sell(shop["reg"])
    move(kati, d, "in", 300)
    deliver(till)
    assert waiting(shop) == [("sale", "shift_closed"), ("cash_move", "shift_closed")]
    assert shifts(shop) == [("closed", 1_000, 1_000, 0)]
    retry(shop, "sale")
    retry(shop, "cash_move")
    assert shifts(shop) == [("closed", 1_550, 1_000, -550)] and r1(shop) == "ok"


def test_a_closed_shift_never_paid_out_more_than_it_held(shop, till, kati):
    open_drawer(kati, shop["reg"], 100)
    deliver(till)
    d = office_close(shop, 100)
    with shop["w"].app.state.session_factory() as s:
        with pytest.raises(services.InsufficientDrawerCash):
            services.add_to_closed_shift(s, "t-a", d, shop["w"].clock(), cash_out_cents=101)
        s.rollback()
        services.add_to_closed_shift(s, "t-a", d, shop["w"].clock(), cash_out_cents=100)
        s.rollback()


def test_a_shift_in_a_z_is_final_even_if_the_sale_is_of_the_next_day(shop, till, kati):
    """A shift over midnight is in the Z of its first day; its sale after midnight belongs to a day still open."""
    w = shop["w"]
    day = w.clock().date()
    w.clock.at = w.clock.at.replace(hour=21, minute=30)      # 23.30 in Tallinn, or 0.30 in summer
    k = till.unlock(KATI)
    d = open_drawer(k, shop["reg"], 1_000)["id"]
    opened = services.business_date_for(w.clock(), w.app.state.settings)
    w.clock.at += timedelta(hours=8)
    k = till.unlock(KATI)
    k.sell(shop["reg"])
    assert close(k, d, 1_250).status_code == 200
    set_price(shop, 300)
    deliver(till)
    set_price(shop, 250)
    assert w.admin().post("/api/v1/admin/day-closures", {"location_id": shop["loc"], "business_date": opened.isoformat()}).status_code == 201
    r = retry(shop, "sale", 409)
    assert "shift_final" in r["message"] and central(shop, Sale) == []
    assert shifts(shop) == [("closed", 1_000, 1_250, 250)]
    with w.app.state.session_factory() as s:
        assert all(x["status"] == "ok" for x in [reconcile._day_closures(s, "t-a").out()])


def test_a_second_retry_changes_nothing(shop, till, kati):
    waiting_sale(shop, till, kati)
    retry(shop, "sale")
    from axar_pos.models import DeviceInbox
    [row] = central(shop, DeviceInbox, DeviceInbox.status == "resolved")
    assert shop["w"].admin().post(f"/api/v1/sync/quarantine/{row.id}/retry").status_code == 409
    assert shifts(shop)[1] == ("closed", 1_250, 1_250, 0) and len(central(shop, Sale)) == 1
