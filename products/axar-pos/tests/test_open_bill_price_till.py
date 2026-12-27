"""F62 on a till without the centre: a bill opened before a price change and paid after it reaches the
centre at its own price, and only when the centre can prove that price from its own approvals."""

from datetime import timedelta

import pytest
from test_auth import settings, shop, world  # noqa: F401 - fixtures
from test_drawer_sync import deliver, waiting
from test_edge_catalog import kati, news, publish  # noqa: F401 - fixtures
from test_edge_setup import central, make_till, till  # noqa: F401 - fixtures
from test_till_bills import failed_checks, start_bill, tender

from axar_pos import sync
from axar_pos.models import OrderLine, Sale


def paid_after_a_change(shop, till, kati, news, *, heard_late=False):  # noqa: F811
    clock = shop["w"].clock
    if heard_late:                     # approved before the bill was opened, heard of only after
        clock.at += timedelta(minutes=5)
        publish(shop, 300)
        clock.at += timedelta(minutes=5)
    bill_id = start_bill(kati, till)
    clock.at += timedelta(minutes=5)
    if not heard_late:
        publish(shop, 300)
    clock.at += timedelta(minutes=5)
    news.round()
    tender(kati, till, bill_id, "card", 500, 500)


@pytest.mark.parametrize("heard_late", [False, True])
def test_a_till_bill_at_its_own_price_is_recorded_at_the_centre(shop, till, kati, news, heard_late):  # noqa: F811
    paid_after_a_change(shop, till, kati, news, heard_late=heard_late)
    deliver(till)
    assert waiting(shop) == [] and [s.total_cents for s in central(shop, Sale)] == [500]
    assert [ln.held_price_cents for ln in central(shop, OrderLine)] == [250]
    assert failed_checks(shop) == []


@pytest.mark.parametrize("spoil", [
    lambda h: h[0].__setitem__(1, 100),                                    # never an approved price
    lambda h: h[0].__setitem__(2, "2020-01-01T00:00:00+00:00"),            # far too long ago
    lambda h: h[0].__setitem__(2, "yesterday"),
    lambda h: h.append(list(h[0])),
    lambda h: h[0].__setitem__(0, 9),
])
def test_the_centre_does_not_believe_a_price_it_cannot_prove(shop, till, kati, news, monkeypatch, spoil):  # noqa: F811
    paid_after_a_change(shop, till, kati, news)
    real = sync._held_prices

    def spoiled(s, tenant, place, payload, at):
        spoil(payload["held"])
        try:
            got = real(s, tenant, place, payload, at)
        except sync._Quarantine:
            refused.append(True)
            raise
        return got
    refused = []
    monkeypatch.setattr(sync, "_held_prices", spoiled)
    deliver(till)
    assert refused, "stopped only by the total: a till that lies about both would get through"
    assert central(shop, Sale) == [] and len(waiting(shop)) == 1
