"""The office sales report: by product, hour, person and place (ROADMAP_ONE part 3, row 2).

The same money is shown in four other places, so every split is compared with all of them: the daily
report, the Z of each place, the invoice log and its CSV. Two places, three tills, two people, a new
price and name in the middle of the day, a sale after midnight and a refund on the next day.
Runs on SQLite and PostgreSQL."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from axar_pos.models import Location, Product, Register
from conftest import Api
from test_credit_note_period import total
from test_day_closing import close
from test_invoice_log import log

BEFORE, DAY, NEXT = "2026-03-03", "2026-03-10", "2026-03-11"            # Tuesday, Tuesday, Wednesday


def report(api, first=DAY, last=None, **extra):
    r = api.get("/api/v1/admin/sales-report", params={"date_from": first, "date_to": last or first, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def sheet(api, first=DAY, last=None, **extra):
    r = api.get("/api/v1/admin/sales-report",
                params={"date_from": first, "date_to": last or first, "format": "csv", **extra})
    assert r.status_code == 200 and r.text.startswith("\ufeff"), r.text
    return list(csv.DictReader(io.StringIO(r.text.lstrip("\ufeff")), delimiter=";"))


@pytest.fixture
def days(app, a, clock):
    app.state.settings.business_day_cutoff_hour = 4
    with app.state.session_factory.begin() as s:
        two = Location(tenant_id="t-a", code="L2", name="=Rannakohvik")          # a name a spreadsheet would run
        s.add(two)
        s.flush()
        s.add(Register(tenant_id="t-a", location_id=two.id, code="R3", name="Kassa 3"))
        ids = {"L2": two.id, "L1": s.scalar(select(Location.id).where(Location.tenant_id == "t-a",
                                                                      Location.code == "L1"))}
    anna, mart = Api(a.c, "t-a", "anna"), Api(a.c, "t-a", "mart")

    def at(day, hour, minute=0):                                                  # UTC; Tallinn is two hours ahead
        clock.at = datetime(2026, 3, day, hour, minute, tzinfo=timezone.utc)

    def sell(who, lines, register):
        r = who.sell(lines, 5000, register=register)
        assert r.status_code == 201, r.text
        return r.json()

    at(3, 8)
    d = anna.open_drawer(register="R1")
    sell(anna, [("KOHV", 2)], "R1")                                               # a week earlier: 5.00
    close(anna, d["id"], 5500)
    at(10, 7, 15)
    d1, d3 = anna.open_drawer(register="R1"), mart.open_drawer(register="R3")
    first = sell(anna, [("KOHV", 2)], "R1")                                       # 09:15 5.00
    at(10, 10, 30)
    sell(mart, [("KOHV", 1), ("SAI", 1)], "R3")                                   # 12:30 4.49
    with app.state.session_factory.begin() as s:
        coffee = s.scalar(select(Product).where(Product.tenant_id == "t-a", Product.sku == "KOHV"))
        coffee.name, coffee.price_cents = "Kohv, suur", 300
    at(10, 23)
    sell(mart, [("KOHV", 1)], "R3")                                               # 01:00, still the 10th: 3.00
    close(anna, d1["id"], 5500)
    close(mart, d3["id"], 5750)
    at(11, 8)
    d2 = anna.open_drawer(register="R2")
    assert a.as_role("manager").refund(first["id"], [(1, 1)], register="R2").status_code == 201    # 10:00 -2.50
    close(anna, d2["id"], 4750)
    return ids


def split(rep, by, key="name"):
    return [(r[key], r["net_cents"]) for r in rep[f"by_{by}"]]


def test_a_day_by_product_hour_person_and_place(a, days):
    rep = report(a.as_role("manager"))
    t = rep["totals"]
    assert (t["net_cents"], t["sale_count"], t["refund_count"], t["average_sale_cents"]) == (1249, 3, 0, 416)
    assert [(r["sku"], r["name"], r["qty"], r["net_cents"]) for r in rep["by_product"]] == [
        ("KOHV", "Kohv, suur", 4, 1050), ("SAI", "Saiake", 1, 199)]               # one row over two prices and names
    assert split(rep, "hour", "hour") == [(9, 500), (12, 449), (1, 300)]           # the night belongs to the evening
    assert split(rep, "person") == [("mart", 749), ("anna", 500)]
    assert split(rep, "place") == [("=Rannakohvik", 749), ("Kohvik A kesklinn", 500)]
    p = rep["previous"]
    assert (p["from"], p["to"], p["totals"]["net_cents"], p["change_cents"], p["change_pct"]) == (BEFORE, BEFORE, 500, 749, 150)


def test_a_refund_belongs_to_the_day_the_person_and_the_till_that_paid_it(a, days):
    m = a.as_role("manager")
    rep = report(m, NEXT)
    assert (rep["totals"]["net_cents"], rep["totals"]["refund_count"], rep["totals"]["average_sale_cents"]) == (-250, 1, None)
    [coffee] = rep["by_product"]
    assert (coffee["sold_qty"], coffee["refunded_qty"], coffee["qty"], coffee["net_cents"]) == (0, 1, -1, -250)
    assert split(rep, "hour", "hour") == [(10, -250)]
    assert split(rep, "person") == [("juhataja", -250)] and split(rep, "place") == [("Kohvik A kesklinn", -250)]
    assert rep["previous"]["change_pct"] is None                                  # nothing sold a week earlier
    assert report(m, DAY, NEXT)["totals"]["net_cents"] == 1249 - 250


@pytest.mark.parametrize("first,last", [(DAY, DAY), (NEXT, NEXT), (DAY, NEXT), (BEFORE, NEXT), ("2026-03-04", "2026-03-05")])
def test_every_split_adds_up_to_the_daily_report_the_invoice_log_and_both_csv_files(a, days, first, last):
    m = a.as_role("manager")
    rep, shown = report(m, first, last), log(m, date_from=first, date_to=last)["totals"]
    t = rep["totals"]
    assert (t["sales_cents"], t["refunds_cents"], t["sale_count"], t["refund_count"]) == \
        (shown["total_cents"], shown["refunded_cents"], shown["count"], shown["refund_count"])
    daily = [m.get("/api/v1/reports/daily", params={"business_date": f"2026-03-{d:02d}"}).json()
             for d in range(int(first[-2:]), int(last[-2:]) + 1)]
    assert (t["net_cents"], t["net_vat_cents"]) == \
        (sum(d["net_total_cents"] for d in daily), sum(d["net_vat_cents"] for d in daily))
    accountant = list(csv.DictReader(io.StringIO(m.get("/api/v1/admin/sales", params={
        "date_from": first, "date_to": last, "format": "csv"}).text.lstrip("\ufeff")), delimiter=";"))
    assert total(accountant) == t["net_cents"]
    for by in ("product", "group", "hour", "person", "place", "register"):
        rows = rep[f"by_{by}"]
        for key in ("sales_cents", "refunds_cents", "net_cents", "sales_vat_cents", "refunds_vat_cents", "net_vat_cents"):
            assert sum(r[key] for r in rows) == t[key], (by, key)
        if by not in ("product", "group"):
            assert sum(r["sale_count"] for r in rows) == t["sale_count"]
        *lines, last_row = sheet(m, first, last, by=by)
        assert total(lines) == total([last_row]) == t["net_cents"]
        assert total(lines, "sh käibemaks €") == total([last_row], "sh käibemaks €") == t["net_vat_cents"]


def test_each_place_matches_its_own_z(a, days):
    m = a.as_role("manager")
    for day in (DAY, NEXT):
        for place in days.values():
            z = m.post("/api/v1/admin/day-closures", {"location_id": place, "business_date": day})
            assert z.status_code == 201, z.text
            z, t = z.json()["report"], report(m, day, location_id=place)["totals"]
            assert (t["sales_cents"], t["refunds_cents"], t["net_cents"], t["net_vat_cents"], t["sale_count"]) == \
                (z["gross_cents"], z["refund_cents"], z["net_cents"], z["vat_cents"], z["sale_count"])
            by = {r["method"]: r for r in report(m, day, location_id=place)["by_method"]}
            for method, amount in z["by_method"].items():
                row = by.get(method, {"received_cents": 0, "refunded_cents": 0, "sale_count": 0})
                assert (row["received_cents"], row["refunded_cents"], row["sale_count"]) == \
                    (amount, z["refund_by_method"][method], z["count_by_method"][method]), (day, place, method)


def test_one_place_only_also_in_the_comparison(a, days):
    rep = report(a.as_role("manager"), location_id=days["L2"])
    assert rep["totals"]["net_cents"] == 749 and split(rep, "person") == [("mart", 749)]
    assert split(rep, "product", "sku") == [("KOHV", 550), ("SAI", 199)]
    assert rep["previous"]["totals"]["net_cents"] == 0
    assert sum(x["net_cents"] for x in rep["by_group"]) == 749


def test_goods_bought_in_one_place_and_returned_in_another_count_where_the_money_was_paid(a, days):
    m = a.as_role("manager")
    [there] = [x for x in log(m, date_from=DAY, date_to=DAY)["sales"] if x["total_cents"] == 449]     # sold in L2
    a.open_drawer(register="R2")
    assert m.refund(there["id"], [(2, 1)], register="R2").status_code == 201                          # paid in L1
    one, two = (report(m, NEXT, location_id=days[k]) for k in ("L1", "L2"))
    assert split(one, "product", "sku") == [("SAI", -199), ("KOHV", -250)]
    assert one["totals"]["net_cents"] == -449 and two["totals"]["net_cents"] == 0 and two["by_product"] == []
    assert sum(x["net_cents"] for x in one["by_group"]) == -449 and two["by_group"] == []


def test_the_file_keeps_a_name_that_looks_like_a_formula_as_text(a, days):
    rows = sheet(a.as_role("manager"), by="place")
    assert [r["Müügikoht"] for r in rows] == ["'=Rannakohvik", "Kohvik A kesklinn", "KOKKU"]
    rows = sheet(a.as_role("manager"), by="hour")
    assert [(r["Tund"], r["Müüke"], r["Kokku €"]) for r in rows] == [
        ("09:00", "1", "5,00"), ("12:00", "1", "4,49"), ("01:00", "1", "3,00"), ("KOKKU", "3", "12,49")]


@pytest.mark.parametrize("first,last,back", [(DAY, "2026-03-16", "2026-03-03"), ("2026-03-01", "2026-03-30", "2026-01-25")])
def test_the_comparison_starts_on_the_same_weekday_and_never_overlaps(a, first, last, back):
    p = report(a.as_role("manager"), first, last)["previous"]
    assert p["from"] == back and p["to"] < first
    assert datetime.fromisoformat(back).weekday() == datetime.fromisoformat(first).weekday()


def test_bad_questions_are_refused_and_another_company_sees_nothing(a, b, days):
    m = a.as_role("manager")
    for q in ("date_from=2026-03-10&date_to=2026-03-09", "date_from=2026-01-01&date_to=2026-06-30", "date_from=x",
              "by=secret", "format=xlsx"):
        assert m.get(f"/api/v1/admin/sales-report?{q}").status_code == 422, q
    other = b.as_role("manager")
    assert other.get(f"/api/v1/admin/sales-report?location_id={days['L1']}").status_code == 404
    rep = report(other)
    assert rep["totals"]["net_cents"] == 0 and rep["by_product"] == rep["by_person"] == rep["by_place"] == rep["by_group"] == []


def test_today_is_marked_as_unfinished(a, days):
    m = a.as_role("manager")
    assert report(m, NEXT)["complete"] is False and report(m, DAY)["complete"] is True


def test_some_places_together_or_side_by_side(app, a, days):
    m = a.as_role("manager")
    with app.state.session_factory.begin() as s:
        third = Location(tenant_id="t-a", code="L3", name="Aiakohvik")                    # has sold nothing
        s.add(third)
        s.flush()
        three = third.id
    one, two, both = (report(m, location_id=x) for x in (days["L1"], days["L2"], [days["L1"], days["L2"]]))
    assert both["totals"]["net_cents"] == one["totals"]["net_cents"] + two["totals"]["net_cents"] == 1249
    assert report(m, location_id=[three, days["L2"]])["totals"] == two["totals"] and "separate" not in both
    rep = report(m, separate="true")
    assert [p["name"] for p in rep["separate"]] == ["=Rannakohvik", "Aiakohvik", "Kohvik A kesklinn"]
    by = {p["location_id"]: p for p in rep["separate"]}
    assert by[three]["totals"]["net_cents"] == 0 and by[three]["by_product"] == []
    for split, key in (("product", "product_id"), ("group", "group_key"), ("hour", "hour"), ("person", "staff_id"),
                       ("method", "method"), ("register", "register_id")):
        for row in rep[f"by_{split}"]:
            assert row["net_cents"] == sum(r["net_cents"] for p in by.values() for r in p[f"by_{split}"]
                                           if r[key] == row[key]), (split, row)
    assert rep["money_cents"] == sum(p["money_cents"] for p in by.values())
    assert [p["location_id"] for p in report(m, separate="true", location_id=[days["L1"]])["separate"]] == [days["L1"]]
    rows = sheet(m, by="product", separate="true")
    assert [(r["Kood"], r["'=Rannakohvik"], r["Aiakohvik"], r["Kohvik A kesklinn"], r["Kokku €"]) for r in rows] == [
        ("KOHV", "5,50", "0,00", "5,00", "10,50"), ("SAI", "1,99", "0,00", "0,00", "1,99"), ("", "7,49", "0,00", "5,00", "12,49")]
    for split in ("group", "profit", "method", "hour", "person", "place", "register"):
        assert sheet(m, by=split, separate="true")[-1][{"group": "Müügirühm müügihetkel", "profit": "Toode", "method": "Makseviis",
                                                        "hour": "Tund", "person": "Inimene", "place": "Müügikoht",
                                                        "register": "Kassa"}[split]] == "KOKKU"


def test_one_strange_place_among_the_chosen_refuses_the_whole_question(a, b, days):
    assert b.as_role("manager").get("/api/v1/admin/sales-report", params={"location_id": [days["L1"]]}).status_code == 404
    with_none = a.as_role("manager").get("/api/v1/admin/sales-report", params={"location_id": [days["L1"], 999999]})
    assert with_none.status_code == 404


def test_group_report_preserves_original_path_after_rename_move_and_refund(a):
    from test_group_defaults import group, put, card
    m=a.as_role("manager")
    root=group(a,"Joogid")
    leaf=group(a,"Kuumad",parent_id=root["id"])
    other=group(a,"Toit")
    pid=a.product_id("KOHV")
    def move(to):
        p=card(a,pid)
        r=m.put(f"/api/v1/catalog/products/{pid}",{"version":p["version"],"group_id":to})
        assert r.status_code==200,r.text
    move(leaf["id"])
    a.open_drawer()
    first=a.sell([("KOHV",2)],500).json()
    assert first["total_cents"]==500
    assert first["lines"][0]["reporting_group_path"]==[[root["id"],"Joogid"],[leaf["id"],"Kuumad"]]
    assert first["lines"][0]["reporting_group_source"]=="receipt"
    put(a,root,name="Uus nimi")
    move(other["id"])
    assert a.sell([("KOHV",1)],250).status_code==201
    assert m.refund(first["id"],[(1,1)]).status_code==201
    rep=report(m)
    got={r["name"]:(r["sales_cents"],r["refunds_cents"],r["net_cents"],r["qty"]) for r in rep["by_group"]}
    assert got=={"Joogid › Kuumad":(500,250,250,1),"Toit":(250,0,250,1)}
    assert sum(r["net_cents"] for r in rep["by_group"])==rep["totals"]["net_cents"]==500
    *rows,all_=sheet(m,by="group")
    assert total(rows)==total([all_])==500
    old=a.get(f"/api/v1/sales/{first['id']}").json()["lines"][0]
    assert old["reporting_group_path"]==first["lines"][0]["reporting_group_path"]


@pytest.mark.skipif(not __import__("os").environ.get("AXAR_TEST_PG"),reason="PostgreSQL READ COMMITTED concurrency")
def test_group_and_other_splits_share_one_report_snapshot(a,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from axar_pos import sales_report
    a.open_drawer()
    assert a.sell([("KOHV",1)],250).status_code==201
    original=sales_report._by_product
    def concurrent_sale(*args,**kw):
        # The report read totals before this split. A new sale commits in
        # between the SQL statements, not before or after the whole report.
        with ThreadPoolExecutor(1) as pool:
            result=pool.submit(a.sell,[("KOHV",1)],250).result(timeout=10)
        assert result.status_code==201,result.text
        return original(*args,**kw)
    monkeypatch.setattr(sales_report,"_by_product",concurrent_sale)
    rep=report(a.as_role("manager"))
    assert rep["totals"]["net_cents"]==250
    for by in ("group","product","person","hour","place"):
        assert sum(r["net_cents"] for r in rep[f"by_{by}"])==250,by
    monkeypatch.setattr(sales_report,"_by_product",original)
    assert report(a.as_role("manager"))["totals"]["net_cents"]==500
