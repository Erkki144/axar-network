"""A till's offline document keeps the time it was MADE, not the time it arrived.

Found in the 22.12 review: a sale made offline on one day and synced on the next
got the later business date and VAT rate at the centre, without any warning.
Two independent apps (till and centre), simulated money only."""

import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError

from axar_pos import closing, reconcile, services, sync
from axar_pos.catalog import approve_price, propose_price
from axar_pos.db import bind_tenant
from axar_pos.models import (DayClosure, DeviceInbox, EdgeSyncState, OutboxEvent, Product, Refund, Register, Sale)
from test_offline_sync import DEVICE, Net, agent, central, edge, sell_on_edge  # noqa: F401 - fixtures

SOLD = datetime(2026, 3, 10, 10, 0, tzinfo=timezone.utc)      # the fixture clock
DAY, NEXT = "2026-03-10", "2026-03-11"


def docs(app, model=Sale):
    with app.state.session_factory() as s:
        return list(s.scalars(select(model).where(model.tenant_id == "t-a").order_by(model.created_at)))


def inbox(app):
    with app.state.session_factory() as s:
        return list(s.scalars(select(DeviceInbox).order_by(DeviceInbox.seq)))


def sync_after(edge, central, clock, hours):
    clock.at += timedelta(hours=hours)
    agent(edge, Net(central.c), clock).run_until_idle()


def failed_checks(app, tenant="t-a"):
    with app.state.session_factory() as s:
        return [c for c in reconcile.check(s, tenant)["checks"] if c["status"] == "fail"]


def location_id(app):
    with app.state.session_factory() as s:
        return s.scalar(select(Register.location_id).where(Register.tenant_id == "t-a", Register.code == "R1"))


def z(central, app, day):
    return central.as_role("manager").post("/api/v1/admin/day-closures",
                                           {"location_id": location_id(app), "business_date": day})


def next_shift(central, clock):
    """Close the shift of the sale's day at the centre and open the next day's."""
    d = central.drawer()
    assert central.post(f"/api/v1/drawer/{d['id']}/close", {"counted_cents": d["expected_cents"]}).status_code == 200
    clock.at += timedelta(hours=24)
    return central.open_drawer(0)


def test_sale_and_refund_synced_next_day_keep_their_own_day_and_moment(edge, central, app, clock):
    edge.open_drawer(0)
    sale = edge.sell([("KOHV", 2)], 1000).json()
    clock.at += timedelta(hours=1)
    assert edge.as_role("manager").refund(sale["id"], [(1, 1)]).status_code == 201
    sync_after(edge, central, clock, 25)
    assert [x.status for x in inbox(app)] == ["accepted", "accepted"]
    [s], [r] = docs(app), docs(app, Refund)
    assert (s.created_at, s.business_date.isoformat()) == (SOLD, DAY)
    assert (r.created_at, r.business_date.isoformat()) == (SOLD + timedelta(hours=1), DAY)
    [mine], [my_refund] = docs(edge.app), docs(edge.app, Refund)           # till and centre tell the same story
    assert (mine.created_at, mine.business_date, mine.vat_cents) == (s.created_at, s.business_date, s.vat_cents)
    assert (my_refund.created_at, my_refund.business_date) == (r.created_at, r.business_date)
    with app.state.session_factory() as db:
        events = {e.type: e for e in db.scalars(select(OutboxEvent).where(
            OutboxEvent.type.in_(("pos.sale.completed", "pos.refund.completed"))))}
        assert len(events) == 2
        for doc, kind in ((s, "sale"), (r, "refund")):                      # what stock and Books are told
            e = events[f"pos.{kind}.completed"]
            assert e.occurred_at == doc.created_at and json.loads(e.payload)["business_date"] == DAY
        today, late = (services.daily_summary(db, "t-a", datetime.fromisoformat(d).date()) for d in (NEXT, DAY))
    assert today["sale_count"] == 0 and late["sale_count"] == 1
    assert inbox(app)[0].received_at == SOLD + timedelta(hours=26)         # the arrival is still on record
    assert failed_checks(app) == []


def test_vat_rate_is_the_one_of_the_sale_day(edge, central, app, clock):
    """22 % until 30.06.2025, 24 % from 01.07.2025; the price includes VAT, so no total differs."""
    clock.at = made = datetime(2025, 6, 30, 18, 0, tzinfo=timezone.utc)
    with edge.app.state.session_factory.begin() as s:
        st = s.get(EdgeSyncState, ("t-a", DEVICE))
        st.last_contact_at = st.max_seen_at = made
    edge.open_drawer(0)
    sell_on_edge(edge, 1)
    sync_after(edge, central, clock, 12)
    [s] = docs(app)
    assert (s.business_date.isoformat(), s.total_cents, s.vat_cents) == ("2025-06-30", 250, 45)   # 250*22/122
    assert [ln.vat_rate_bp for ln in s.lines] == [2200]


def test_price_approved_after_the_sale_does_not_quarantine_it(edge, central, app, clock):
    edge.open_drawer(0)
    sell_on_edge(edge, 1)
    clock.at += timedelta(hours=2)
    with app.state.session_factory() as s:
        pid = s.scalar(select(Product.id).where(Product.tenant_id == "t-a", Product.sku == "KOHV"))
        v = propose_price(s, "t-a", actor="mari", now=clock(), product_id=pid, price_list_id=None, price_cents=270)
        approve_price(s, "t-a", v.id, approver="jaan", now=clock())
        s.commit()
    assert central.sell([("KOHV", 1)], 1000).json()["total_cents"] == 270
    sync_after(edge, central, clock, 1)
    assert [(x.status, x.reason) for x in inbox(app)] == [("accepted", None)]
    assert [x.total_cents for x in docs(app)] == [250, 270]
    assert failed_checks(app) == []


def test_a_day_with_a_z_report_never_changes_and_the_sale_waits_visibly(edge, central, app, clock):
    edge.open_drawer(0)
    sale = edge.sell([("KOHV", 1)], 1000).json()
    next_shift(central, clock)
    assert z(central, app, DAY).status_code == 201
    before = docs(app, DayClosure)[0].report_hash
    assert edge.as_role("manager").refund(sale["id"], [(1, 1)]).status_code == 201     # made on the NEXT day
    sync_after(edge, central, clock, 1)
    first, second = inbox(app)
    assert first.status == "quarantined" and first.reason.startswith(f"day_closed: {DAY}")
    assert second.status == "quarantined" and "original sale is quarantined" in second.reason
    m = central.as_role("manager")
    r = m.post(f"/api/v1/sync/quarantine/{first.id}/retry")
    assert r.status_code == 409 and "day_closed" in r.text
    assert docs(app) == [] and docs(app, Refund) == []
    assert docs(app, DayClosure)[0].report_hash == before
    loc = location_id(app)
    with app.state.session_factory() as s:                                 # still shown as open money (demo till: no place)
        assert sync.current_money_review_counts(s, "t-a", loc, include_unassigned=True) == {
            "location_count": 0, "unassigned_count": 2}
    assert failed_checks(app) == []


def test_refund_made_on_a_closed_day_waits_too(edge, central, app, clock):
    edge.open_drawer(0)
    sale = edge.sell([("KOHV", 1)], 1000).json()
    agent(edge, Net(central.c), clock).run_until_idle()                    # the sale arrives in time
    assert edge.as_role("manager").refund(sale["id"], [(1, 1)]).status_code == 201
    next_shift(central, clock)
    assert z(central, app, DAY).status_code == 201
    sync_after(edge, central, clock, 1)
    assert [x.status for x in inbox(app)] == ["accepted", "quarantined"]
    assert inbox(app)[1].reason.startswith("day_closed") and docs(app, Refund) == []
    assert failed_checks(app) == []


def test_z_waits_for_the_open_shift_that_took_in_the_late_sale(edge, central, app, clock):
    """The late sale sits in the NEXT day's shift. A Z made while that shift is
    open would freeze an expected cash that still changes."""
    edge.open_drawer(0)
    sell_on_edge(edge, 1)
    shift = next_shift(central, clock)
    sync_after(edge, central, clock, 1)
    [s] = docs(app)
    assert (s.business_date.isoformat(), s.drawer_session_id) == (DAY, shift["id"])
    r = z(central, app, DAY)
    assert r.status_code == 409 and r.json()["error"] == "day_not_ready"
    assert central.sell([("SAI", 1)], 1000).status_code == 201
    assert central.post(f"/api/v1/drawer/{shift['id']}/close", {"counted_cents": 450}).status_code == 200
    for day, total in ((DAY, 250), (NEXT, 199)):
        r = z(central, app, day)
        assert r.status_code == 201 and r.json()["report"]["gross_cents"] == total, r.text
    assert failed_checks(app) == []


def test_business_day_follows_the_cutoff_hour(edge, central, app, clock):
    """00:30 in Tallinn belongs to the day before when the day ends at 04:00."""
    app.state.settings.business_day_cutoff_hour = edge.app.state.settings.business_day_cutoff_hour = 4
    clock.at = datetime(2026, 3, 10, 22, 30, tzinfo=timezone.utc)
    edge.open_drawer(0)
    sell_on_edge(edge, 1)
    sync_after(edge, central, clock, 12)
    assert docs(app)[0].business_date.isoformat() == DAY


def _changed_time(edge, clock, value):
    """The till's next pushed entry, with another time and a matching hash."""
    from test_offline_device_binding import _digest
    body = {}
    agent(edge, type("N", (), {"send": lambda self, b: (body.update(b), (503, None))[1]})(), clock).run_once()
    w = body["entries"][0]["entry"]
    w["at"] = value
    plain = {k: w[k] for k in ("id", "stream", "seq", "type", "entity", "summary", "at")}
    w["hash"] = _digest(w["prev_hash"] + json.dumps(plain, sort_keys=True, separators=(",", ":"), ensure_ascii=False))
    return body


@pytest.mark.parametrize("value,status", [("", "quarantined"), ("2026-03-10T10:00:00", "quarantined"),
                                          ("2026-03-10T10:03:00+00:00", "accepted")])
def test_time_must_be_valid_and_is_never_in_the_future(edge, central, app, clock, value, status):
    edge.open_drawer(0)
    sell_on_edge(edge, 1)
    r = central.c.post("/api/v1/sync/push", json=_changed_time(edge, clock, value),
                       headers={"X-Tenant-ID": "t-a", "X-Cashier-ID": "sync"})
    assert r.json()["results"][0]["status"] == status, r.text
    assert [x.created_at for x in docs(app)] == ([SOLD] if status == "accepted" else [])


def test_z_and_a_late_document_take_turns_on_postgresql(central, app, clock):
    if app.state.engine.dialect.name != "postgresql":
        pytest.skip("PostgreSQL row-lock regression")
    loc, cfg = location_id(app), app.state.settings
    with app.state.request_factory() as a, app.state.request_factory() as b, app.state.request_factory() as c:
        for s in (a, b, c):
            bind_tenant(s, "t-a")
        entry = {"at": (SOLD - timedelta(days=1)).isoformat()}
        sync._made_at(a, "t-a", loc, entry, cfg, clock())                  # a late sale is being recorded
        sync._made_at(b, "t-a", loc, entry, cfg, clock())                  # another till's does not wait
        c.execute(text("SET LOCAL lock_timeout = '400ms'"))
        with pytest.raises(OperationalError, match="lock timeout"):
            closing.close_day(c, "t-a", loc, SOLD.date() - timedelta(days=1), "mart", clock(), cfg)
        for s in (a, b, c):
            s.rollback()
        closing.close_day(c, "t-a", loc, SOLD.date() - timedelta(days=1), "mart", clock(), cfg)
        a.execute(text("SET LOCAL lock_timeout = '400ms'"))
        with pytest.raises(OperationalError, match="lock timeout"):
            sync._made_at(a, "t-a", loc, entry, cfg, clock())
        a.rollback()
        c.commit()
        with pytest.raises(sync._Quarantine, match="day_closed"):
            sync._made_at(a, "t-a", loc, entry, cfg, clock())
