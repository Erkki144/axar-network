"""New Year at two places of one company (#415, #32; the owner's example of 31.12): one sells with the centre, the other
has no connection. Real sign-in, a till of its own with the real sync agent, simulated card. Every cent is written out.

31.12  Söökla (L2, at the centre)     10,00 cash + 15,00 card = 25,00
31.12  Kohvik (L1, no connection)     12,00 cash, delivered on 01.01 and sent three times
01.01  Söökla gives 5,00 of the December card sale back to the card"""

import csv
import io
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from conftest import Api, Clock
from sqlalchemy import select
from test_auth import MGR_PW, open_drawer, settings, shop, world  # noqa: F401 - fixtures
from test_offline_authority import Till, inbox, till  # noqa: F401 - fixture

from axar_pos.models import Product

DEC, JAN = "2026-12-31", "2027-01-01"


@pytest.fixture
def clock():
    return Clock(datetime(2026, 12, 31, 9, 0, tzinfo=timezone.utc))          # 11:00 in Tallinn


def ok(r, code=200):
    assert r.status_code == code, r.text
    return r.json()


def key():
    return {"Idempotency-Key": str(uuid.uuid4())}


class Company:
    def __init__(self, shop, till):
        self.shop, self.w, self.till = shop, shop["w"], till
        self.b, self.a = shop["loc"], self.w.ids[("t-a", "L2")]
        adm = shop["adm"]
        self.reg_a = self.w.ids[("t-a", "L2", "R1")]
        self.cashier = self.w.staff(adm, "Liis", [("cashier", self.a), ("waiter", self.a)], "6382")
        self.manager = self.w.staff(adm, "Rein", [("manager", self.a)], "9517")
        self.dev = self.w.device(adm, loc="L2", name="Söökla kassa")
        for app in (self.w.app, till.app):
            with app.state.session_factory.begin() as s:
                s.add(Product(tenant_id="t-a", sku="PRAAD", name="Praad", price_cents=1200))
        self.pushed, self.owner = [], None
        send = till.agent.send
        till.agent.send = lambda body: (self.pushed.append(body), send(body))[1]

    def at_a(self):
        return self.w.till(self.dev, self.cashier, "6382")

    def office(self):
        """The owner's sign-in, made again when the day has moved on (a session ends, and logins are limited)."""
        if self.owner is None or self.w.clock() - self.owner[1] > timedelta(minutes=10):
            self.owner = self.w.admin(), self.w.clock()
        return self.owner[0]

    def z(self, place, day):
        return ok(self.office().get(f"/api/v1/admin/day-closures/preview?location_id={place}&business_date={day}"))

    def report(self, first, last=None, place=None):
        q = f"/api/v1/admin/sales-report?date_from={first}&date_to={last or first}"
        return ok(self.office().get(q + (f"&location_id={place}" if place else "")))

    def month(self, month):
        return ok(self.office().get(f"/api/v1/admin/accounting-month?month={month}"))

    def file(self, query):
        r = self.office().get(f"/api/v1/admin/{query}&format=csv")
        assert r.status_code == 200, r.text
        return r

    def csv(self, day, **extra):
        q = "".join(f"&{k}={v}" for k, v in extra.items())
        r = self.file(f"sales?date_from={day}&date_to={day}{q}")
        return list(csv.DictReader(io.StringIO(r.text.lstrip("\ufeff")), delimiter=";"))


def called(r):
    """The name of a file and how many tills it says are missing."""
    return r.headers["content-disposition"].split('"')[1], r.headers.get("x-axar-silent-tills")


def cents(rows, column="Kokku €"):
    return sum(int(Decimal(x[column].replace(",", ".")) * 100) for x in rows)


def sell_at_a(co):
    """4 coffees for cash, 6 coffees by card through a table's bill."""
    c = co.at_a()
    drawer = open_drawer(c, co.reg_a, 0)
    ok(c.sell(co.reg_a, qty=4, tendered=1000), 201)
    coffee = next(p["id"] for p in c.get("/api/v1/products").json() if p["sku"] == "KOHV")
    table = next(t["id"] for t in c.get("/api/v1/tables").json() if t["name"] == "Laud L2")
    o = c.post(f"/api/v1/tables/{table}/order").json()
    ok(c.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "lines": [{"product_id": coffee, "quantity": 6}]}))
    paid = ok(c.post(f"/api/v1/orders/{o['id']}/payments", {"method": "card", "register_id": co.reg_a, "expected_total_cents": 1500,
                                                             "amount_cents": 1500}, key()), 201)
    ok(c.post(f"/api/v1/drawer/{drawer['id']}/close", {"counted_cents": 1000}))
    return paid["bill"]["sale_id"]


def refund_at_a(co, sale_id):
    c = co.at_a()
    drawer = open_drawer(c, co.reg_a, 0)
    body = {"register_id": co.reg_a, "lines": [{"line_no": 1, "quantity": 2}], "reason": "klient tagastas"}
    seen = ok(c.post("/api/v1/auth/approvals", {"action": "refund", "approver_id": co.manager, "pin": "9517",
                                                "request": {"sale_id": sale_id, **body}}), 201)
    ok(c.post(f"/api/v1/sales/{sale_id}/refunds", body, {**key(), "X-Approval-ID": seen["approval_id"]}), 201)
    ok(c.post(f"/api/v1/drawer/{drawer['id']}/close", {"counted_cents": 0}))


@pytest.fixture
def company(shop, till):  # noqa: F811
    return Company(shop, till)


def names(found):
    return [(x["name"], x["place"]) for x in found]


def test_a_day_is_not_whole_until_every_till_has_reported_after_it(company, clock):
    co = company
    assert co.till.contact()[-1].detail == "heartbeat"                       # the café's till is known and was in touch in the morning
    kati = Api(co.till.http, "t-a", co.shop["cashier"])                      # its shift is delivered too
    kati.open_drawer(0, register="L1R1")
    co.till.up = False
    ok(kati.sell([("PRAAD", 1)], 1200, register="L1R1"), 201)
    card_sale = sell_at_a(co)
    clock.at = datetime(2027, 1, 1, 6, 0, tzinfo=timezone.utc)               # 08:00 on New Year's Day, still no word from the café

    assert co.z(co.a, DEC)["net_cents"] == 2500 and co.z(co.b, DEC)["net_cents"] == 0
    late = [("Kassa", "t-a L1")]
    assert names(co.z(co.b, DEC)["silent_tills"]) == names(co.report(DEC)["silent_tills"]) == late
    assert names(co.report(DEC, place=co.b)["silent_tills"]) == names(co.month("2026-12")["open"]["silent_tills"]) == late
    assert co.z(co.a, DEC)["silent_tills"] == co.report(DEC, place=co.a)["silent_tills"] == []    # Söökla works at the centre

    co.till.up = True
    co.till.session = co.w.till(co.shop["dev"], co.shop["cashier"], "4829")
    co.till.contact()
    [sale] = [x for x in co.pushed if x["entries"] and any(e["entry"]["type"].startswith("sale") for e in x["entries"])][-1:]
    for _ in range(2):                                                       # the answer was lost: the same bytes come again, and again
        status, _data = co.till.send(sale)
        assert status == 200
    assert {(x.status, x.reason) for x in inbox(co.shop)} == {("accepted", None)}

    refund_at_a(co, card_sale)

    # December: 25,00 + 12,00; the two places together and one of them again are not 62,00
    whole, at_a, at_b = co.report(DEC), co.report(DEC, place=co.a), co.report(DEC, place=co.b)
    assert [x["totals"]["net_cents"] for x in (whole, at_a, at_b)] == [3700, 2500, 1200]
    assert {x["location_id"]: x["net_cents"] for x in whole["by_place"]} == {co.a: 2500, co.b: 1200}
    za, zb = co.z(co.a, DEC), co.z(co.b, DEC)
    assert za["by_method"] == {"cash": 1000, "card": 1500, "transfer": 0}
    assert zb["by_method"] == {"cash": 1200, "card": 0, "transfer": 0}
    assert (za["net_cents"], zb["net_cents"], za["refund_count"], zb["refund_count"]) == (2500, 1200, 0, 0)
    dec, jan = co.month("2026-12"), co.month("2027-01")
    assert (dec["sales"]["totals"]["gross_cents"], jan["sales"]["totals"]["gross_cents"]) == (3700, -500)
    # VAT 24 %, by hand and per line: 10,00 -> 1,94; 15,00 -> 2,90; 12,00 -> 2,32; 2/6 of 2,90 back -> 0,97
    assert (dec["sales"]["totals"]["vat_cents"], jan["sales"]["totals"]["vat_cents"]) == (194 + 290 + 232, -97)

    # January has its own credit note and December's file did not move
    assert (cents(co.csv(DEC)), cents(co.csv(JAN)), cents(co.csv(DEC, location_id=co.b))) == (3700, -500, 1200)
    [note] = co.csv(JAN)
    assert (note["Dokument"], note["Kokku €"], note["Äripäev"]) == ("Kreeditarve", "-5,00", "01.01.2027")
    z_jan = co.z(co.a, JAN)
    assert z_jan["refund_by_method"] == {"cash": 0, "card": 500, "transfer": 0} and z_jan["net_cents"] == -500

    # nobody is waited for any more
    assert zb["silent_tills"] == whole["silent_tills"] == dec["open"]["silent_tills"] == []


def test_who_is_waited_for(company, clock):
    co = company
    co.till.contact()
    quiet = lambda day=DEC: names(co.z(co.b, day)["silent_tills"])           # noqa: E731
    assert quiet() == []                                                     # in touch minutes ago, the day still goes on
    clock.at += timedelta(hours=2)
    [t] = co.z(co.b, DEC)["silent_tills"]                                    # already today: two hours without a word
    assert datetime.fromisoformat(t["last_seen_at"]) < clock.at - timedelta(hours=1)
    clock.at = datetime(2026, 12, 31, 21, 50, tzinfo=timezone.utc)
    co.till.session = co.w.till(co.shop["dev"], co.shop["cashier"], "4829")
    co.till.contact()                                                        # 23:56: something may still be sold before midnight
    clock.at = datetime(2027, 1, 1, 6, 0, tzinfo=timezone.utc)
    assert quiet() == [("Kassa", "t-a L1")]
    assert quiet("2026-12-30") == []                                         # the day before is whole
    assert co.month("2026-11")["open"]["silent_tills"] == []

    other = co.w.admin(tenant="t-b")                                         # another company hears nothing of it
    assert ok(other.get(f"/api/v1/admin/sales-report?date_from={DEC}&date_to={DEC}"))["silent_tills"] == []

    co.till.session = co.w.till(co.shop["dev"], co.shop["cashier"], "4829")
    co.till.contact()                                                        # New Year's morning: December is whole ...
    clock.at += timedelta(hours=8)
    assert (quiet(), quiet(JAN)) == ([], [("Kassa", "t-a L1")])              # ... and stays so when the till is quiet later

    ok(co.office().post(f"/api/v1/admin/devices/{co.till.device}/revoke"))   # taken out of use: nothing can come from it
    assert quiet(JAN) == []


def test_a_file_that_may_lack_sales_says_so_in_its_name(company, clock):
    co = company
    co.till.contact()
    sell_at_a(co)
    clock.at = datetime(2027, 1, 1, 6, 0, tzinfo=timezone.utc)
    days = f"date_from={DEC}&date_to={DEC}"
    sales, vat = f"sales?{days}", f"sales-report?{days}&by=vat"
    before = {q: co.file(q).content for q in (sales, vat)}
    assert called(co.file(sales)) == (f"arved-{DEC}-{DEC}-poolik.csv", "1")
    assert called(co.file(vat)) == (f"myyk-vat-{DEC}-{DEC}-poolik.csv", "1")
    whole = (f"arved-{DEC}-{DEC}.csv", "0")
    silent_register = co.w.ids[("t-a", "L1", "R1")]
    assert called(co.file(f"{sales}&location_id={co.b}"))[1] == called(co.file(f"{sales}&register_id={silent_register}"))[1] == "1"
    assert called(co.file(f"{sales}&location_id={co.a}")) == called(co.file(f"{sales}&register_id={co.reg_a}")) == whole
    assert called(co.file(f"{sales}&receipt=1")) == ("arved-otsing.csv", "0")   # one number, not a period
    assert "poolik" not in called(co.file("accounting-month?month=2026-12"))[0]  # purchases do not come from tills

    co.till.session = co.w.till(co.shop["dev"], co.shop["cashier"], "4829")
    co.till.contact()
    assert called(co.file(sales)) == whole and called(co.file(vat)) == (f"myyk-vat-{DEC}-{DEC}.csv", "0")
    assert {q: co.file(q).content for q in (sales, vat)} == before              # nothing was sold there: the same rows


def test_the_manager_of_one_place_hears_only_of_its_own_tills(company, clock):
    co = company
    co.till.contact()
    clock.at = datetime(2027, 1, 1, 6, 0, tzinfo=timezone.utc)
    days = f"sales?date_from={DEC}&date_to={DEC}&format=csv"
    said = {}
    for login, who in (("rein", co.manager), ("mart", co.shop["manager"])):      # Söökla, the café with the silent till
        secret = ok(co.office().put(f"/api/v1/admin/staff/{who}/credentials", {"login": login, "password": MGR_PW}))["totp_secret"]
        r = co.w.admin(login=login, password=MGR_PW, secret=secret).get(f"/api/v1/admin/{days}")
        assert r.status_code == 200, r.text
        said[login] = called(r)[1]
    assert said == {"rein": "0", "mart": "1"}


def test_it_does_not_enter_the_frozen_z(company, clock):
    co = company
    co.till.contact()
    clock.at = datetime(2027, 1, 1, 6, 0, tzinfo=timezone.utc)
    assert co.z(co.b, DEC)["silent_tills"]
    z = ok(co.office().post("/api/v1/admin/day-closures", {"location_id": co.b, "business_date": DEC}), 201)
    assert "silent_tills" not in z["report"]
