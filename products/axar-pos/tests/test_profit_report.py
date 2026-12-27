"""Profit, product groups and payment methods in the sales report (owner 27.12).

The cost is what the stock ledger booked, so everything known adds up to ``inventory/margin`` to the cent, and what
has no cost is shown as such. Runs on SQLite and PostgreSQL."""

from __future__ import annotations

import csv
import io

from axar_pos.models import Product, ProductGroup
from test_inventory import deliver, inv, recipe, run_worker  # noqa: F401  (fixture)
from test_sales_report import report, sheet

DAY = "2026-03-10"


def by(rep, split, key="sku"):
    return {r[key]: r for r in rep[f"by_{split}"]}


def cogs(inv, day=DAY):  # noqa: F811
    return inv["m"].get(f"/api/v1/inventory/margin?business_date={day}").json()


def test_profit_is_counted_only_from_sales_with_a_known_cost(a, inv):  # noqa: F811
    deliver(inv)                                                           # 10 kg for 50.00
    recipe(inv)                                                            # 0.2 kg = 1.00 a portion
    a.open_drawer()
    assert a.sell([("SUPP", 4), ("KOHV", 2)], 10000).status_code == 201
    run_worker(inv)
    rep = report(inv["m"])
    soup, coffee = by(rep, "profit")["SUPP"], by(rep, "profit")["KOHV"]
    assert (soup["costed_net_cents"], soup["cost_cents"], soup["profit_cents"], soup["margin_pct"]) == (4000, 400, 3600, 90)
    assert (coffee["costed_net_cents"], coffee["cost_cents"], coffee["profit_cents"], coffee["margin_pct"]) == (0, 0, 0, None)
    p, t = rep["profit"], rep["totals"]
    assert (p["profit_cents"], p["uncosted_net_cents"]) == (3600, coffee["net_cents"] - coffee["net_vat_cents"])
    assert p["costed_net_cents"] + p["uncosted_net_cents"] == t["net_cents"] - t["net_vat_cents"] == cogs(inv)["net_revenue_cents"]
    assert p["cost_cents"] + p["later_cost_cents"] == cogs(inv)["cogs_cents"] == 400
    rows = {r["Toode"]: r for r in sheet(inv["m"], by="profit")}
    assert (rows["Kartulisupp"]["Kasum €"], rows["Kartulisupp"]["Kate %"]) == ("36,00", "90")
    assert rows["KOKKU"]["Kasum €"] == "36,00" and rows["Kohv"]["Kate %"] == ""


def test_before_the_stock_is_booked_the_cost_is_missing_not_zero(a, inv):  # noqa: F811
    deliver(inv)
    recipe(inv)
    a.open_drawer()
    assert a.sell([("SUPP", 1)], 5000).status_code == 201
    soup = by(report(inv["m"]), "profit")["SUPP"]
    assert (soup["profit_cents"], soup["uncosted_net_cents"], soup["margin_pct"]) == (0, 1000, None)
    run_worker(inv)
    soup = by(report(inv["m"]), "profit")["SUPP"]
    assert (soup["profit_cents"], soup["uncosted_net_cents"]) == (900, 0)


def test_a_dish_paid_back_loses_its_sale_and_keeps_its_cost(a, inv):  # noqa: F811
    deliver(inv)
    recipe(inv)
    a.open_drawer()
    sale = a.sell([("SUPP", 3)], 10000).json()
    run_worker(inv)
    assert a.as_role("manager").refund(sale["id"], [(1, 1)]).status_code == 201
    run_worker(inv)
    rep = report(inv["m"])
    soup = by(rep, "profit")["SUPP"]
    assert (soup["costed_net_cents"], soup["cost_cents"], soup["profit_cents"]) == (2000, 300, 1700)
    assert rep["profit"]["cost_cents"] + rep["profit"]["later_cost_cents"] == cogs(inv)["cogs_cents"]


def test_a_later_invoice_with_another_price_is_told_apart(a, inv):  # noqa: F811
    note = deliver(inv)
    recipe(inv)
    a.open_drawer()
    assert a.sell([("SUPP", 10)], 20000).status_code == 201                # 2 of the 10 kg are sold
    run_worker(inv)
    deliver(inv, "A-1", net=6000, doc_type="invoice", matches=note)        # it was 60.00: 2.00 belongs to what is sold
    p = report(inv["m"])["profit"]
    assert (p["cost_cents"], p["later_cost_cents"]) == (1000, 200)
    assert p["cost_cents"] + p["later_cost_cents"] == cogs(inv)["cogs_cents"]


def test_groups_are_named_by_their_path_and_add_up(app, a, inv):  # noqa: F811
    coffee = a.product_id("KOHV")
    with app.state.session_factory.begin() as s:
        top = ProductGroup(tenant_id="t-a", name="Joogid")
        s.add(top)
        s.flush()
        hot = ProductGroup(tenant_id="t-a", name="Kuumad", parent_id=top.id)
        s.add(hot)
        s.flush()
        s.get(Product, coffee).group_id = hot.id
    a.open_drawer()
    assert a.sell([("KOHV", 2), ("SAI", 1), ("SUPP", 1)], 5000).status_code == 201
    rep = report(inv["m"])
    rows = by(rep, "group", "name")
    assert {k: (v["qty"], v["net_cents"]) for k, v in rows.items()} == {"Joogid › Kuumad": (2, 500), "Rühmata": (2, 1439)}
    assert [r["Müügirühm müügihetkel"] for r in sheet(inv["m"], by="group")] == ["Rühmata", "Joogid › Kuumad", "KOKKU"]
    text = inv["m"].get("/api/v1/admin/sales-report", params={"date_from": DAY, "format": "csv", "by": "method"}).text
    money = list(csv.DictReader(io.StringIO(text.lstrip("\ufeff")), delimiter=";"))
    assert [(r["Makseviis"], r["Kokku €"]) for r in money] == [("Sularaha", "19,40"), ("KOKKU", "19,40")]    # 19.39 rounded


def test_goods_of_another_day_or_company_do_not_count(a, b, inv, clock):  # noqa: F811
    deliver(inv)
    recipe(inv)
    a.open_drawer()
    assert a.sell([("SUPP", 1)], 5000).status_code == 201
    run_worker(inv)
    rep = report(inv["m"], "2026-03-09")
    assert rep["profit"]["cost_cents"] == rep["profit"]["later_cost_cents"] == 0 and rep["by_method"] == []
    assert report(b.as_role("manager"))["profit"]["cost_cents"] == 0
