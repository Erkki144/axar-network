"""The office's first page (owner 27.12): today, what waits for a person, what is sold out.

The money is compared with the sales report of the same day; the week before counts only up to the same time.
Who may see it: tests/test_auth.py. Runs on SQLite and PostgreSQL."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from axar_pos.models import Location, Register
from conftest import Api
from test_day_closing import close

URL = "/api/v1/admin/today"


def today(api):
    r = api.get(URL)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def week(app, a, clock):
    """Tuesday 3 March: 5.00 at 10:00 and 2.50 at 20:00. Tuesday 10 March: 7.50 at 9:00, seen at 12:00."""
    app.state.settings.business_day_cutoff_hour = 4
    with app.state.session_factory.begin() as s:
        two = Location(tenant_id="t-a", code="L2", name="Rannakohvik")
        s.add(two)
        s.flush()
        s.add(Register(tenant_id="t-a", location_id=two.id, code="R3", name="Kassa 3"))
        ids = {"L2": two.id, "L1": s.scalar(select(Location.id).where(Location.tenant_id == "t-a",
                                                                      Location.code == "L1"))}
    anna = Api(a.c, "t-a", "anna")

    def at(day, hour, minute=0):
        clock.at = datetime(2026, 3, day, hour, minute, tzinfo=timezone.utc)          # Tallinn is two hours ahead

    def sell(qty, register="R1"):
        r = anna.sell([("KOHV", qty)], 5000, register=register)
        assert r.status_code == 201, r.text
        return r.json()

    at(3, 7)
    old = anna.open_drawer(register="R1")
    at(3, 8)
    sell(2)
    at(3, 18)
    sell(1)
    close(anna, old["id"], 5750)
    at(10, 6)
    shift = anna.open_drawer(register="R1")
    at(10, 7)
    sale = sell(3)
    at(10, 10)
    return {**ids, "anna": anna, "at": at, "sell": sell, "sale": sale, "shift": shift}


def test_today_is_compared_with_the_same_weekday_up_to_the_same_time(a, week):
    d = today(a)
    assert (d["business_date"], d["week_before"]["business_date"]) == ("2026-03-10", "2026-03-03")
    assert d["totals"]["net_cents"] == 750
    assert (d["week_before"]["same_time_cents"], d["week_before"]["whole_day_cents"]) == (500, 750)
    assert (d["week_before"]["change_cents"], d["week_before"]["change_pct"]) == (250, 50)
    week["at"](10, 18)                                      # the evening sale of last week counts from its own minute
    assert today(a)["week_before"]["same_time_cents"] == 750


def test_the_same_money_as_the_sales_report_also_after_a_refund_and_midnight(a, week):
    assert a.as_role("manager").refund(week["sale"]["id"], [(1, 1)]).status_code == 201
    week["at"](10, 23)                                      # 01:00 of the 11th: still the 10th
    week["sell"](1)
    d = today(a)
    rep = a.get("/api/v1/admin/sales-report", params={"date_from": "2026-03-10"}).json()
    assert d["business_date"] == "2026-03-10"
    assert d["totals"] == {k: rep["totals"][k] for k in d["totals"]}
    assert d["totals"]["net_cents"] == 750 and d["totals"]["refund_count"] == 1
    assert {p["location_id"]: p["net_cents"] for p in d["places"]} == {week["L1"]: 750, week["L2"]: 0}


def test_shifts_left_open_and_days_without_z_wait_until_they_are_done(a, week):
    d = today(a)
    assert d["waiting"]["old_shifts"] == []                 # today's own shift is just open
    assert [(x["business_date"], x["place"]) for x in d["waiting"]["unclosed_days"]] == [("2026-03-03", d["places"][0]["name"])]
    assert {p["location_id"]: p["open_shifts"] for p in d["places"]} == {week["L1"]: 1, week["L2"]: 0}
    r = a.post("/api/v1/admin/day-closures", {"location_id": week["L1"], "business_date": "2026-03-03"})
    assert r.status_code == 201, r.text
    assert today(a)["waiting"]["unclosed_days"] == []
    week["at"](11, 6)
    late = today(a)
    assert [(x["business_date"], x["register"]) for x in late["waiting"]["old_shifts"]] == [("2026-03-10", "Kassa 1")]
    assert [x["business_date"] for x in late["waiting"]["unclosed_days"]] == ["2026-03-10"]
    close(week["anna"], week["shift"]["id"], 5750)
    assert today(a)["waiting"]["old_shifts"] == []


def test_the_same_clock_time_also_when_the_clocks_changed_in_between(a, week):
    """29 March 2026 the clocks go forward: 12:00 on 31 March is 09:00 UTC, 12:00 on 24 March was 10:00 UTC."""
    week["at"](24, 9, 30)                                   # 11:30 on the wall
    week["sell"](4)
    week["at"](31, 9, 0)                                    # 12:00 on the wall, 168 hours after 11:00
    assert today(a)["week_before"]["same_time_cents"] == 1000


def test_sold_out_shows_with_its_place_until_it_is_back(a, week):
    path = f"/api/v1/registers/{a.register_id('R3')}/sold-out"
    assert a.put(path, {"product_id": a.product_id("SAI"), "sold_out": True}).status_code == 200
    assert [x["place"] for x in today(a)["sold_out"]] == ["Rannakohvik"]
    assert a.put(path, {"product_id": a.product_id("SAI"), "sold_out": False}).status_code == 200
    assert today(a)["sold_out"] == []


def test_another_company_sees_nothing_of_it(a, week):
    d = today(Api(a.c, "t-b", "bert"))
    assert d["totals"]["net_cents"] == 0 and d["week_before"]["whole_day_cents"] == 0
    assert d["waiting"]["unclosed_days"] == d["waiting"]["old_shifts"] == d["sold_out"] == []
    assert {p["location_id"] for p in d["places"]}.isdisjoint({week["L1"], week["L2"]})


def test_only_the_chosen_places_are_counted_and_listed(a, week):
    week["anna"].open_drawer(register="R3")
    week["sell"](1, "R3")
    both, one, two = (a.get(URL, params={"location_id": x}).json() for x in ([week["L1"], week["L2"]], week["L1"], week["L2"]))
    assert (both["totals"]["net_cents"], one["totals"]["net_cents"], two["totals"]["net_cents"]) == (1000, 750, 250)
    assert [p["location_id"] for p in two["places"]] == [week["L2"]] and len(both["places"]) == 2
    assert len(one["waiting"]["unclosed_days"]) == 1 and two["waiting"]["unclosed_days"] == []
