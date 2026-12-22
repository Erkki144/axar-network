"""#48: a customer brings a receipt back on a later day; the till finds it by the printed number.

  day 1: sale #1 (KOHV 2,50, cash 5,00)       → moved to yesterday (business_date − 1)
  day 2: sale #2                              → today's list shows only #2
  ?receipt=1 / #1 / " 1 "                     → exactly sale #1 (yesterday)
  it is refunded today: 1 x KOHV = 2,50 cash out of today's drawer, sale #1 refunded_quantity 1
  register series K1: next sale prints "Tšekk nr K1-000100"; ?receipt=k1-000100 finds it
  unknown number, garbage, too long, other tenant → nothing (never another tenant's sale)
"""

from datetime import date, timedelta

from sqlalchemy import update

from axar_pos.models import Sale
from test_device_journal import series


def find(api, text):
    r = api.get("/api/v1/sales", params={"receipt": text})
    assert r.status_code == 200, r.text
    return [x["receipt_no"] for x in r.json()]


def yesterday_sale(a, app):
    a.open_drawer(5000)
    old = a.sell([("KOHV", 1)], 500).json()
    with app.state.session_factory() as s:
        s.execute(update(Sale).where(Sale.id == old["id"])
                  .values(business_date=date.fromisoformat(old["business_date"]) - timedelta(days=1)))
        s.commit()
    return old


def test_receipt_from_yesterday_is_found_by_number_and_refunded_today(a, app):
    old = yesterday_sale(a, app)
    today = a.sell([("KOHV", 1)], 500).json()
    listed = a.get("/api/v1/sales", params={"business_date": today["business_date"]}).json()
    assert [x["receipt_no"] for x in listed] == [today["receipt_no"]]          # today's list misses it
    for text in (str(old["receipt_no"]), f"#{old['receipt_no']}", f" {old['receipt_no']} "):
        assert find(a, text) == [old["receipt_no"]], text
    hit = a.get("/api/v1/sales", params={"receipt": str(old["receipt_no"])}).json()[0]
    assert (hit["id"], hit["business_date"], hit["total_cents"]) == \
        (old["id"], (date.fromisoformat(old["business_date"]) - timedelta(days=1)).isoformat(), 250)

    before = a.drawer()["cash_refunds_cents"]
    r = a.as_role("manager").refund(old["id"], [(1, 1)])
    assert r.status_code == 201, r.text
    assert (r.json()["total_cents"], r.json()["cash_paid_cents"]) == (250, 250)
    assert a.drawer()["cash_refunds_cents"] - before == 250
    assert a.get(f"/api/v1/sales/{old['id']}").json()["lines"][0]["refunded_quantity"] == 1


def test_register_label_is_found_case_insensitively(a):
    a.open_drawer(register="R1")
    assert series(a, "R1", prefix="K1", next_number=100).status_code == 200
    sale = a.sell([("KOHV", 1)], 500, register="R1").json()
    assert sale["receipt_label"] == "K1-000100"
    assert "Tšekk nr K1-000100" in a.get(f"/api/v1/sales/{sale['id']}/receipt.txt").text
    for text in ("K1-000100", "k1-000100", " K1-000100 "):
        assert find(a, text) == [sale["receipt_no"]], text
    assert find(a, "K1-000101") == []
    for text in ("K1-%", "K1-00010_", "%", "K1-000100%"):                    # no wildcard matching
        assert find(a, text) == [], text


def test_unknown_or_malformed_text_finds_nothing(a, client):
    a.open_drawer()
    a.sell([("KOHV", 1)], 500)
    for text in ("999", "0", "", "  ", "1; DROP TABLE sales", "%", "_", "K1-%", "1.0", "-1", "1 2"):
        assert find(a, text) == [], text
    r = a.get("/api/v1/sales", params={"receipt": "x" * 33})
    assert r.status_code == 422                                                  # bounded input


def test_another_tenants_receipt_is_never_found(a, b):
    a.open_drawer()
    mine = a.sell([("KOHV", 1)], 500).json()
    assert find(b, str(mine["receipt_no"])) == []
    assert find(a, str(mine["receipt_no"])) == [mine["receipt_no"]]


def test_without_receipt_the_day_filter_is_unchanged(a, app):
    old = yesterday_sale(a, app)
    today = a.sell([("KOHV", 1)], 500).json()
    by_day = lambda d: [x["receipt_no"] for x in a.get("/api/v1/sales", params={"business_date": d}).json()]
    assert by_day(today["business_date"]) == [today["receipt_no"]]
    prev = (date.fromisoformat(today["business_date"]) - timedelta(days=1)).isoformat()
    assert by_day(prev) == [old["receipt_no"]]
    assert sorted(x["receipt_no"] for x in a.get("/api/v1/sales").json()) == [old["receipt_no"], today["receipt_no"]]
