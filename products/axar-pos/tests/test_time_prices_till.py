"""Time prices on a till with its own database (K7, docs/AJAHINNAD_K7.md): it gets them beforehand and changes the price
by its own clock without the centre; the centre records a sale only at a price that held then. The till's clock is
10.03.2026 12.00 in Tallinn; Kohv is 2,50 and by the window 1,90."""

from datetime import datetime, timedelta, timezone

import pytest
from test_auth import settings, shop, world  # noqa: F401 - fixtures
from test_drawer_sync import deliver, waiting
from test_edge_catalog import kati, news, office  # noqa: F401 - fixtures
from test_edge_setup import central, make_till, till  # noqa: F401 - fixtures
from test_till_bill_discounts import give, rewrite
from test_till_bills import failed_checks, reg, start_bill, tender

from axar_pos import discounts, time_prices
from axar_pos.models import Location, OrderLine, Product, Sale, TimePrice


def goto(shop, hour, minute, day=10):
    shop["w"].clock.at = datetime(2026, 3, day, hour, minute, tzinfo=timezone(timedelta(hours=2))).astimezone(timezone.utc)


def lunch(shop, cents=190, location=None, frm=13 * 60, to=14 * 60, **kw):
    with office(shop) as s:
        now = shop["w"].clock()
        pid = next(p.id for p in s.query(Product).filter_by(tenant_id="t-a") if p.sku == "KOHV")
        v = time_prices.propose(s, "t-a", actor="a", now=now, zone="Europe/Tallinn", product_id=pid, price_cents=cents, days=127,
                                from_minute=frm, to_minute=to, location_id=location, **kw)
        time_prices.decide(s, "t-a", v.id, actor="b", now=now, approve=True)
        return v.id


def price(kati, till):  # noqa: F811
    p = next(p for p in kati.get(f"/api/v1/products?register_id={reg(till)}").json() if p["sku"] == "KOHV")
    return p["price_cents"], p["price_until"]


def test_the_price_begins_and_ends_without_the_centre(shop, till, kati, news):  # noqa: F811
    lunch(shop, frm=12 * 60 + 8, to=12 * 60 + 15)
    shop["w"].clock.at += timedelta(minutes=2)
    news.round()
    till.up = False
    seen = []
    for h, mi in ((12, 7), (12, 8), (12, 14), (12, 15)):
        goto(shop, h, mi)
        seen.append(price(kati, till))
        cents = seen[-1][0]
        tender(kati, till, start_bill(kati, till, 1), "card", cents, cents)
    assert seen == [(250, None), (190, "12.15"), (190, "12.15"), (250, None)]
    till.up = True
    deliver(till)
    assert waiting(shop) == [] and [s.total_cents for s in central(shop, Sale)] == [250, 190, 190, 250] and failed_checks(shop) == []


def test_a_change_and_an_end_reach_the_till_once(shop, till, kati, news):  # noqa: F811
    old = lunch(shop, frm=11 * 60)
    shop["w"].clock.at += timedelta(minutes=2)
    news.round()
    assert price(kati, till) == (190, "14.00")
    new = lunch(shop, cents=200, frm=11 * 60, replaces_id=old)
    shop["w"].clock.at += timedelta(minutes=2)
    till.clock_s += 1_000
    news.round()
    assert price(kati, till) == (200, "14.00")
    with office(shop) as s:
        time_prices.end(s, "t-a", new, actor="a", now=shop["w"].clock())
    shop["w"].clock.at += timedelta(minutes=2)
    till.clock_s += 1_000
    news.round()
    assert price(kati, till) == (250, None) and len(till.rows(TimePrice)) == 2


def test_a_till_that_has_not_heard_of_the_end_is_believed_for_a_while(shop, till, kati, news):  # noqa: F811
    tid = lunch(shop, frm=11 * 60)
    shop["w"].clock.at += timedelta(minutes=2)
    news.round()
    till.up = False
    with office(shop) as s:
        time_prices.end(s, "t-a", tid, actor="a", now=shop["w"].clock())
    shop["w"].clock.at += timedelta(minutes=5)
    tender(kati, till, start_bill(kati, till, 1), "card", 190, 190)
    till.up = True
    deliver(till)
    assert waiting(shop) == [] and [s.total_cents for s in central(shop, Sale)] == [190] and failed_checks(shop) == []


def test_only_the_prices_of_the_place_are_sent(shop, till, kati, news):  # noqa: F811
    with office(shop) as s:
        far = Location(tenant_id="t-a", code="SADAM", name="Sadam")
        s.add(far)
        s.flush()
        far = far.id
    lunch(shop, cents=100, location=far, frm=11 * 60)
    here = lunch(shop, frm=11 * 60)
    shop["w"].clock.at += timedelta(minutes=2)
    news.round()
    assert [v.id for v in till.rows(TimePrice)] == [here] and price(kati, till)[0] == 190


def test_a_sum_at_a_price_of_another_hour_waits_at_the_centre(shop, till, kati, news):  # noqa: F811
    """A till with a wrong clock or a changed file: 1,90 two minutes before it held."""
    lunch(shop, frm=12 * 60 + 5, to=12 * 60 + 7)
    shop["w"].clock.at += timedelta(minutes=2)
    news.round()
    till.up = False
    goto(shop, 12, 6)
    order = start_bill(kati, till, 1)
    tender(kati, till, order, "card", 100, 190)                         # part paid: its price stays after the window
    goto(shop, 12, 8)
    tender(kati, till, order, "card", 90, 190)
    early = datetime(2026, 3, 10, 10, 3, tzinfo=timezone.utc).isoformat()

    def spoil(p):
        for row in p["held"]:
            row[2] = early
    rewrite(till, spoil)
    till.up = True
    deliver(till)
    assert central(shop, Sale) == [] and len(waiting(shop)) == 1 and central(shop, OrderLine) == []


@pytest.mark.parametrize("paid_at", [(12, 6), (12, 8)])                      # while the price holds, and from a bill it was held on
def test_the_centre_takes_no_discount_on_a_time_price_either(shop, till, kati, news, monkeypatch, paid_at):  # noqa: F811
    """The till refuses it; a till of another version may not. The centre does not record what the rule forbids."""
    lunch(shop, frm=12 * 60 + 5, to=12 * 60 + 7)
    shop["w"].clock.at += timedelta(minutes=2)
    news.round()
    till.up = False
    goto(shop, 12, 6)
    order = start_bill(kati, till, 1)
    with monkeypatch.context() as another_version:
        another_version.setattr(discounts.Limits, "timed", lambda self, x: False)
        give(kati, till, order, 10)
        tender(kati, till, order, "card", 71, 171)                      # part paid: the rest may be paid after the window
        goto(shop, *paid_at)
        tender(kati, till, order, "card", 100, 171)
    till.up = True
    deliver(till)
    assert central(shop, Sale) == [] and len(waiting(shop)) == 1


@pytest.mark.parametrize("missing", [True, False])
def test_an_older_centre_does_not_speak_of_them(shop, till, kati, news, missing):  # noqa: F811
    lunch(shop, frm=11 * 60)
    shop["w"].clock.at += timedelta(minutes=2)
    news.round()
    with till.app.state.session_factory.begin() as s:
        assert time_prices.take_from_centre(s, "t-a", {} if missing else {"time_prices": []}) == 0
    assert price(kati, till)[0] == 190
