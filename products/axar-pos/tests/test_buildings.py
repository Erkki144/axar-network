"""#32: the places of one building together in the sales report. The New Year company of test_year_end_offline.py:
Söökla 25,00 at the centre, Kohvik 12,00 from a till without connection, both in one house. SQLite and PostgreSQL."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from conftest import Api
from sqlalchemy import func, select
from test_auth import settings, shop, world  # noqa: F401 - fixtures
from test_office_places import audits, manager_office
from test_offline_authority import till  # noqa: F401 - fixture
from test_year_end_offline import DEC, JAN, called, clock, company, names, ok, refund_at_a, sell_at_a  # noqa: F401 - fixtures

from axar_pos.models import Building, Location


def put_in(adm, place, name, code=200):
    return ok(adm.put(f"/api/v1/admin/locations/{place}/building", {"building": name}), code)


def houses(adm):
    return {b["name"]: b for b in ok(adm.get("/api/v1/admin/locations"))["buildings"]}


def report(adm, q, day=DEC, code=200):
    return ok(adm.get(f"/api/v1/admin/sales-report?date_from={day}&date_to={day}&{q}"), code)


def test_a_building_is_the_sum_of_its_places_each_counted_once(company, clock):  # noqa: F811
    co = company
    co.till.contact()
    kiosk = ok(co.office().post("/api/v1/admin/locations", {"code": "L7", "name": "Kiosk"}), 201)["id"]
    put_in(co.office(), co.a, "Peamaja")
    put_in(co.office(), co.b, "  peamaja ")                                   # the same house, typed differently
    put_in(co.office(), kiosk, "Väravamaja")
    got = houses(co.office())
    assert {k: set(v["location_ids"]) for k, v in got.items()} == {"Peamaja": {co.a, co.b}, "Väravamaja": {kiosk}}
    main, gate = (f"building_id={got[n]['id']}" for n in ("Peamaja", "Väravamaja"))

    kati = Api(co.till.http, "t-a", co.shop["cashier"])
    kati.open_drawer(0, register="L1R1")
    co.till.up = False
    ok(kati.sell([("PRAAD", 1)], 1200, register="L1R1"), 201)
    card_sale = sell_at_a(co)
    clock.at = datetime(2027, 1, 1, 6, 0, tzinfo=timezone.utc)
    early = report(co.office(), main)                                         # the café has not delivered: said, not hidden
    assert early["totals"]["net_cents"] == 2500 and names(early["silent_tills"]) == [("Kassa", "t-a L1")]
    assert report(co.office(), gate)["silent_tills"] == []

    co.till.up = True
    co.till.session = co.w.till(co.shop["dev"], co.shop["cashier"], "4829")
    co.till.contact()
    refund_at_a(co, card_sale)

    whole = report(co.office(), main)
    assert whole["totals"]["net_cents"] == 3700 and whole["silent_tills"] == []
    assert {x["location_id"]: x["net_cents"] for x in whole["by_place"]} == {co.a: 2500, co.b: 1200}
    for split in ("product", "group", "hour", "person", "dining", "vat"):
        assert sum(x["net_cents"] for x in whole[f"by_{split}"]) == 3700, split
    assert report(co.office(), f"{main}&location_id={co.a}")["totals"]["net_cents"] == 3700      # not 62,00
    assert report(co.office(), f"{gate}&location_id={co.a}")["totals"]["net_cents"] == 2500
    assert report(co.office(), gate)["totals"]["net_cents"] == 0                                 # never "everything"
    assert report(co.office(), main, JAN)["totals"]["net_cents"] == -500
    week = ok(co.office().get(f"/api/v1/admin/sales-report?date_from=2027-01-07&date_to=2027-01-07&{main}"))
    assert week["previous"]["from"] == DEC and week["previous"]["totals"]["net_cents"] == 3700   # the comparison is of the house too
    file = co.file(f"sales-report?date_from={DEC}&date_to={DEC}&by=place&{main}")
    assert called(file) == (f"myyk-place-{DEC}-{DEC}.csv", "0")
    assert file.text.splitlines()[-1].startswith("KOKKU;3;0;37,00;")

    put_in(co.office(), co.b, None)                                           # moved out: the house is one place smaller, the place the same
    assert report(co.office(), main)["totals"]["net_cents"] == 2500
    assert report(co.office(), f"location_id={co.b}")["totals"]["net_cents"] == 1200
    put_in(co.office(), kiosk, None)                                          # a screen left open on a house now empty: nothing, not everything
    assert report(co.office(), gate)["totals"]["net_cents"] == 0


def test_names_moves_and_what_is_written_down(shop, world):  # noqa: F811
    adm, a, b = shop["adm"], shop["loc"], world.ids[("t-a", "L2")]
    assert houses(adm) == {} and ok(adm.get("/api/v1/admin/locations"))["locations"][0]["building"] is None
    put_in(adm, a, "Õueaia maja")
    put_in(adm, b, "ÕUEAIA  MAJA")
    put_in(adm, b, "Õueaia maja")                                             # no change: nothing is written
    put_in(adm, b, "Tall")
    got = houses(adm)
    assert set(got) == {"Õueaia maja", "Tall"}
    r = adm.put(f"/api/v1/admin/buildings/{got['Tall']['id']}", {"name": "õueaia maja"})
    assert r.status_code == 409 and "already exists" in r.text
    assert ok(adm.put(f"/api/v1/admin/buildings/{got['Tall']['id']}", {"name": "Vana  tall"}))["name"] == "Vana tall"
    assert ok(adm.put(f"/api/v1/admin/buildings/{got['Tall']['id']}", {"name": "Vana tall"}))["name"] == "Vana tall"   # pressed again
    put_in(adm, b, None)
    assert set(houses(adm)) == {"Õueaia maja"}                                # an empty house is not offered
    for bad in ("", "   ", "x" * 121, "a\nb", 7):
        put_in(adm, a, bad, 422)
    assert [(x["before"], x["after"]) for x in audits(world, "location.building")] == [
        (None, "Õueaia maja"), (None, "Õueaia maja"), ("Õueaia maja", "Tall"), ("Vana tall", None)]
    assert [(x["before"], x["after"]) for x in audits(world, "building.changed")] == [("Tall", "Vana tall")]


def test_who_may_see_and_change_a_building(shop, world):  # noqa: F811
    adm, a, b = shop["adm"], shop["loc"], world.ids[("t-a", "L2")]
    put_in(adm, a, "Peamaja")
    house = houses(adm)["Peamaja"]["id"]
    mgr = manager_office(shop, world, shop["manager"])                        # of place a only
    assert set(houses(mgr)) == {"Peamaja"} and report(mgr, f"building_id={house}")["by_place"] == []
    put_in(mgr, a, "Minu maja", 403)
    assert mgr.put(f"/api/v1/admin/buildings/{house}", {"name": "Minu maja"}).status_code == 403
    put_in(adm, b, "Peamaja")                                                 # now a part of the house is not the manager's
    assert houses(mgr) == {}
    report(mgr, f"building_id={house}", code=403)
    report(mgr, f"building_id={house}&location_id={a}", code=403)
    report(mgr, f"building_id={house}&location_id={b}", code=403)

    other = world.admin(tenant="t-b")
    assert houses(other) == {}
    report(other, f"building_id={house}", code=404)
    assert other.put(f"/api/v1/admin/buildings/{house}", {"name": "Võõras"}).status_code == 404
    put_in(other, a, "Võõras", 404)
    report(adm, "building_id=999999", code=404)
    put_in(other, world.ids[("t-b", "L1")], "Peamaja")                        # the same name in another company is another house
    assert houses(other)["Peamaja"]["id"] != house and len(houses(adm)["Peamaja"]["location_ids"]) == 2


def test_two_people_naming_the_same_new_building_make_one(shop, world):  # noqa: F811
    adm, places = shop["adm"], [shop["loc"], world.ids[("t-a", "L2")]]
    with ThreadPoolExecutor(2) as pool:
        for n in range(5):
            assert [r["building"] for r in pool.map(lambda p: put_in(adm, p, f"Maja {n}"), places)] == [f"Maja {n}"] * 2  # noqa: B023
    with world.app.state.session_factory() as s:
        assert s.scalar(select(func.count()).select_from(Building)) == 5
        assert len(set(s.scalars(select(Location.building_id).where(Location.id.in_(places))))) == 1
    assert json.dumps(houses(adm)["Maja 4"]["location_ids"]) == json.dumps(places)
