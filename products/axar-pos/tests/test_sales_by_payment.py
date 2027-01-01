"""#32: the sales report by how it was paid. Worked by hand (coffee 2,50, bun 1,99, cash rounds to 5 cents).

  10.03, Kohvik A, till R1                     cash     card   invoice
  1  coffee + bun at the counter   4,49        4,50                       rounded up by 0,01
  2  4 coffees on a bill          10,00        6,00     4,00
  3  4 coffees on an invoice      10,00                         10,00
  4  34 coffees, three ways       85,00       20,00    45,00    20,00
     1 coffee back from 1          2,50        2,50
     1 coffee back from 2          2,50                 2,50              card first
     1 coffee credited on 3        2,50                          2,50
     together                    101,99       28,00    46,50    27,50     102,00 less the rounding 0,01
  Another place sells one coffee for cash.   11.03: one more coffee back from 2: card 1,50 + cash 1,00.

Runs on SQLite and PostgreSQL."""

from datetime import datetime, timezone

import pytest

from axar_pos.models import Location, Register
from test_card_refunds import refund
from test_day_closing import close
from test_invoice_credit import credit
from test_payments import open_bill, pay
from test_sales_report import DAY, NEXT, report, sheet


@pytest.fixture
def paid(app, a, clock):
    with app.state.session_factory.begin() as s:
        two = Location(tenant_id="t-a", code="L2", name="Rannakohvik")
        s.add(two)
        s.flush()
        s.add(Register(tenant_id="t-a", location_id=two.id, code="R3", name="Kassa 3"))
        l2 = two.id
    l1 = next(r["location"]["id"] for r in a.get("/api/v1/registers").json() if r["code"] == "R1")
    d1, d3 = a.open_drawer(5000, register="R1"), a.open_drawer(5000, register="R3")

    def bill(coffees, *parts):
        o = open_bill(a, [("KOHV", coffees)])
        for method, cents in parts:
            extra = {"customer_name": "OÜ Klient"} if method == "transfer" else {"tendered_cents": cents} if method == "cash" else {}
            r = pay(a, o["id"], method, cents, 250 * coffees, **extra)
            assert r.status_code == 201, r.text
        return r.json()["bill"]["sale_id"]
    first = a.sell([("KOHV", 1), ("SAI", 1)], 450).json()
    mixed, invoiced = bill(4, ("card", 400), ("cash", 600)), bill(4, ("transfer", 1000))
    bill(34, ("cash", 2000), ("card", 4500), ("transfer", 2000))
    assert a.sell([("KOHV", 1)], 250, register="R3").status_code == 201
    for r in (a.as_role("manager").refund(first["id"], [(1, 1)]), refund(a, mixed, [(1, 1)]), credit(a, invoiced, [(1, 1)])):
        assert r.status_code == 201, r.text
    close(a, d1["id"], 5000 + 2800)
    close(a, d3["id"], 5250)
    clock.at = datetime(2026, 3, 11, 10, 0, tzinfo=timezone.utc)
    a.open_drawer(5000, register="R1")
    r = refund(a, mixed, [(1, 1)])
    assert r.status_code == 201, r.text
    return {"L1": l1, "L2": l2}


def rows(rep):
    return {r["method"]: (r["sale_count"], r["sales_cents"], r["refund_count"], r["refunds_cents"], r["net_cents"], r["unpaid_cents"])
            for r in rep["by_payment"]}


def adds_up(rep):
    off = rep["payment_rounding"]
    for key in ("sales_cents", "refunds_cents", "net_cents"):
        assert sum(r[key] for r in rep["by_payment"]) - off[key] == rep["totals"][key], key


def test_every_way_of_paying_as_worked_by_hand(a, paid):
    m = a.as_role("manager")
    here = report(m, location_id=paid["L1"])
    assert rows(here) == {"cash": (3, 3050, 1, 250, 2800, 0), "card": (2, 4900, 1, 250, 4650, 0),
                          "transfer": (2, 3000, 1, 250, 2750, 2750)}
    assert here["payment_rounding"] == {"sales_cents": 1, "refunds_cents": 0, "net_cents": 1}
    assert (here["totals"]["net_cents"], here["totals"]["sale_count"]) == (10199, 4)          # a sale paid in two ways is one sale
    assert rows(report(m, location_id=paid["L2"])) == {"cash": (1, 250, 0, 0, 250, 0)}
    assert rows(report(m))["cash"] == (4, 3300, 1, 250, 3050, 0)
    later = report(m, NEXT)                                                                   # the day it was paid back, in both ways
    assert rows(later) == {"cash": (0, 0, 1, 100, -100, 0), "card": (0, 0, 1, 150, -150, 0)}
    assert later["totals"]["refund_count"] == 1
    for rep in (here, later, report(m), report(m, DAY, NEXT)):
        adds_up(rep)


def test_the_same_money_as_the_z_of_the_place(a, paid):
    m = a.as_role("manager")
    for place in paid.values():
        z = m.post("/api/v1/admin/day-closures", {"location_id": place, "business_date": DAY})
        assert z.status_code == 201, z.text
        z, got = z.json()["report"], rows(report(m, location_id=place))
        none = (0,) * 6
        for method in ("cash", "card", "transfer"):
            n, sold, _, back, _, unpaid = got.get(method, none)
            assert (n, sold, back) == (z["count_by_method"][method], z["by_method"][method], z["refund_by_method"][method]), method
        assert got.get("transfer", none)[5] == z["transfer_pending_cents"]


def test_money_from_the_bank_lowers_only_what_is_unpaid(a, paid):
    m = a.as_role("manager")
    inv = next(i for i in m.get("/api/v1/receivables/invoices").json() if i["amount_cents"] == 1000)
    for cents, left in ((300, 2450), (450, 2000)):                                            # in two parts; 2,50 was credited before
        r = m.post("/api/v1/receivables/bank-import", {"lines": [{"bank_tx_id": f"TX-{cents}", "booked_date": "2026-03-12",
                   "amount_cents": cents, "reference": inv["reference_no"], "payer": "OÜ Klient"}]})
        assert r.status_code in (200, 201), r.text
        assert rows(report(m, location_id=paid["L1"]))["transfer"] == (2, 3000, 1, 250, 2750, left)


def test_the_file_adds_up_to_the_sales_and_another_company_sees_nothing(a, b, paid):
    got = [list(r.values()) for r in sheet(a.as_role("manager"), by="payment", location_id=paid["L1"])]
    assert got == [["Sularaha", "3", "1", "30,50", "-2,50", "28,00", "0,00"],
                   ["Kaart", "2", "1", "49,00", "-2,50", "46,50", "0,00"],
                   ["Arvega (ülekanne)", "2", "1", "30,00", "-2,50", "27,50", "27,50"],
                   ["Sularaha ümardus", "", "", "-0,01", "0,00", "-0,01", "0,00"],
                   ["KOKKU", "4", "3", "109,49", "-7,50", "101,99", "27,50"]]
    assert report(b.as_role("manager"))["by_payment"] == []


def test_a_bill_paid_in_two_cash_parts_is_one_sale_with_its_rounding(a):
    a.open_drawer(5000)
    o = open_bill(a, [("KOHV", 1), ("SAI", 1)])                                               # 4,49 = 2,00 + 2,49, the last handed over as 2,50
    for cents, handed in ((200, 200), (249, 250)):
        assert pay(a, o["id"], "cash", cents, 449, tendered_cents=handed).status_code == 201
    rep = report(a.as_role("manager"))
    assert rows(rep) == {"cash": (1, 450, 0, 0, 450, 0)} and rep["payment_rounding"]["net_cents"] == 1
    adds_up(rep)
