"""Owner 28.12: a price of one place reaches a till that sells from its own database, and the office sees when."""

from datetime import timedelta

from sqlalchemy import select

from axar_pos import catalog
from axar_pos.models import Location, Register
from test_auth import settings, shop, world  # noqa: F401 - fixtures
from test_edge_catalog import coffee, kati, menu, news, office  # noqa: F401 - fixtures
from test_edge_setup import central, make_till, till  # noqa: F401 - fixtures


def test_a_till_with_its_own_database_takes_the_place_price_over_and_the_office_sees_it(shop, till, kati, news):  # noqa: F811
    now = shop["w"].clock()
    with office(shop) as s:
        p = coffee(s)
        loc = s.scalar(select(Location).where(Location.id == p_place(s, shop)))
        v, = catalog.propose_product_prices(s, "t-a", p.id, [{"location_id": loc.id, "price_cents": 330}], actor="a", now=now)
        list_id = v.price_list_id
    assert news.round() is not None and news.round() == 0                                                  # it says: I have it all
    shop["w"].clock.at += timedelta(minutes=1)
    with office(shop) as s:
        catalog.approve_price(s, "t-a", v.id, approver="b", now=shop["w"].clock())
    late = lambda: [t["name"] for r in card_of(shop) for t in r["late_tills"]]  # noqa: E731
    assert len(late()) == 1
    shop["w"].clock.at += timedelta(seconds=30)
    assert news.round() > 0
    assert menu(kati, shop["reg"])["KOHV"]["price_cents"] == 330
    assert len(late()) == 1                                                                                 # sent is not received
    news.round()
    assert late() == []
    with office(shop) as s:
        back, = catalog.propose_product_prices(s, "t-a", coffee(s).id, [{"price_list_id": list_id, "follows_base": True}], actor="a", now=shop["w"].clock())
        catalog.approve_price(s, "t-a", back.id, approver="b", now=shop["w"].clock())
    assert news.round() > 0
    assert menu(kati, shop["reg"])["KOHV"]["price_cents"] == 250


def p_place(s, shop):
    return s.get(Register, shop["reg"]).location_id


def card_of(shop):
    with office(shop) as s:
        return catalog.place_prices(s, "t-a", coffee(s), shop["w"].clock())
