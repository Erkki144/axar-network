"""What was given away, by the discount and by who sold (inventory K8). Kohv 2,50 and Saiake 1,99.

Every cent is written out and compared with the receipts. SQLite and PostgreSQL."""

import csv
import io
import uuid
from datetime import datetime, timezone

from conftest import Api
from test_bill_same_item_twice import ok
from test_combos import a, make as combo  # noqa: F401 - fixture and helpers
from test_discounts import discount
from test_named_discounts import make, named

DAY = "2026-03-10"


def report(c, first=DAY, last=None, **kw):
    r = c.as_role("manager").get("/api/v1/admin/sales-report", params={"date_from": first, "date_to": last or first, **kw})
    assert r.status_code == 200, r.text
    return r


def given(c, *args):
    return report(c, *args).json()["discounts"]


def pay(c, lines, register="R1"):
    """[(sku, quantity, more)] at the counter: ``pct`` with a ``reason`` or a named discount ``by``, or a ``combo``."""
    o = ok(c.post(f"/api/v1/registers/{c.register_id(register)}/express-order"))
    o = ok(c.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "lines": [
        {"product_id": c.product_id(sku), "quantity": n, **({"combo": more["combo"]} if "combo" in more else {})} for sku, n, more in lines]}))
    for sku, _n, more in lines:
        if "pct" in more:
            o = ok(named(c, o, more["by"], sku=sku) if "by" in more else discount(c, o, sku, more["pct"], reason=more["reason"], text="sünnipäev" if more["reason"] == "OTHER" else None))
    return ok(c.post(f"/api/v1/orders/{o['id']}/pay-cash", {"version": o["version"], "register_id": c.register_id(register), "tendered_cents": 50_000},
                     headers={"Idempotency-Key": str(uuid.uuid4())}), 201)


def rows(part_):
    return {r["name"]: (r["sale_count"], r["given_cents"], r["returned_cents"], r["net_cents"]) for r in part_}


def test_a_day_without_discounts(a):  # noqa: F811
    a.open_drawer()
    pay(a, [("KOHV", 1, {})])
    d = given(a)
    assert d["by_discount"] == d["by_person"] == []
    assert d["totals"] == {"sale_count": 0, "given_cents": 0, "returned_cents": 0, "net_cents": 0, "share_bp": 0}
    assert given(a, "2026-03-01")["totals"]["share_bp"] is None                       # nothing sold, nothing to divide by


def test_each_discount_and_each_person(a):  # noqa: F811
    a.open_drawer()
    student = ok(make(a.as_role("manager"), "Tudeng", 10), 201)
    mart = Api(a.c, "t-a", "mart")
    mart.open_drawer(register="R2")
    sales = [pay(a, [("KOHV", 2, {"pct": 10, "by": student}),              # 5,00 -> 4,50
                     ("SAI", 1, {"pct": 10, "by": student})]),            # 1,99 -> 1,79 (0,199 = 0,20)
             pay(a, [("KOHV", 1, {"pct": 5, "reason": "REGULAR"}), ("SAI", 1, {})]),   # 2,50 -> 2,37 (0,125 = 0,13)
             pay(mart, [("SAI", 1, {"pct": 10, "reason": "STAFF"})], "R2"),
             pay(mart, [("KOHV", 1, {})], "R2")]
    d = given(a)
    assert rows(d["by_discount"]) == {"Tudeng": (1, 70, 0, 70), "Töötaja · käsitsi": (1, 20, 0, 20), "Püsiklient · käsitsi": (1, 13, 0, 13)}
    assert [r["sale_count"] for r in d["by_person"]] == [2, 1] and [r["net_cents"] for r in d["by_person"]] == [83, 20]
    full = 3 * 250 + 250 + 3 * 199
    assert sum(x["total_cents"] for x in sales) == full - 103 == report(a).json()["totals"]["net_cents"]
    assert d["totals"] == {"sale_count": 3, "given_cents": 103, "returned_cents": 0, "net_cents": 103, "share_bp": 645}      # 103 / 1597


def test_a_combo_counts_as_one_sale_and_stands_under_its_own_name(a):  # noqa: F811
    a.open_drawer()
    c = combo(a)                                                                                    # Kohv + Saiake 4,49 for 4,00
    pay(a, [("KOHV", 1, {"combo": {"id": c, "no": 1}}), ("SAI", 1, {"combo": {"id": c, "no": 1}})])
    assert rows(given(a)["by_discount"]) == {"Komplekt: Hommik": (1, 49, 0, 49)}


def test_two_discounts_on_one_receipt_are_one_sale(a):  # noqa: F811
    a.open_drawer()
    pay(a, [("KOHV", 1, {"pct": 10, "reason": "STAFF"}), ("SAI", 1, {"pct": 5, "reason": "OTHER"})])
    d = given(a)
    assert rows(d["by_discount"]) == {"Töötaja · käsitsi": (1, 25, 0, 25), "Muu põhjus · käsitsi": (1, 10, 0, 10)}
    assert d["totals"]["sale_count"] == d["by_person"][0]["sale_count"] == 1


def test_goods_paid_back_take_their_discount_with_them_on_the_day_and_from_the_giver(a, clock):  # noqa: F811
    a.open_drawer()
    sale = pay(a, [("KOHV", 3, {"pct": 5, "reason": "PROMO"})])                      # 7,50 - 0,38
    clock.at = datetime(2026, 3, 11, 10, tzinfo=timezone.utc)
    boss = a.as_role("manager", cashier="juhataja")
    for n in (1, 2):
        assert boss.refund(sale["id"], [(1, n)]).status_code == 201                                    # in two parts: the same 0,38
    assert given(a)["totals"]["net_cents"] == 38                                                       # the day of the sale stays
    d = given(a, "2026-03-11")
    assert rows(d["by_discount"]) == {"Kampaania · käsitsi": (0, 0, 38, -38)}
    assert [r["staff_id"] for r in d["by_person"]] == ["kassa1"]
    assert given(a, DAY, "2026-03-11")["totals"]["net_cents"] == 0


def test_the_file_and_the_places(a, b):  # noqa: F811
    a.open_drawer()
    d = ok(make(a.as_role("manager"), "=Sõber", 10), 201)
    pay(a, [("KOHV", 2, {"pct": 10, "by": d})])
    text = report(a, by="discount", format="csv").text
    first, last = csv.DictReader(io.StringIO(text.lstrip("\ufeff")), delimiter=";")
    assert first["Soodustus"] != "=Sõber" and first["Soodustus"].endswith("=Sõber")                    # a spreadsheet does not run it
    assert (first["Kokku €"], last["Kokku €"], last["Müüke"]) == ("0,50", "0,50", "1")
    assert given(b)["by_discount"] == []                                                               # another company sees nothing
