"""#48 / #72: goods returned at a till that was set up with a code go back to stock at the centre.

Such a till knows the products but no warehouse. Before: every refund of a stocked product could only be
"money only", so the goods never came back to stock and a write-off was never recorded; and the till's own
stock consumer stopped at its first stocked sale."""

import json

import pytest
from sqlalchemy import select
from test_auth import open_drawer, settings, shop, world  # noqa: F401 - fixtures
from test_drawer_sync import approve, deliver, waiting
from test_edge_login import KATI, MART
from test_edge_setup import central, code_for, make_till, till  # noqa: F401 - fixtures
from test_inventory import KG, stock_of
from test_offline_refund_stock import setup_stock

from axar_pos import edge_catalog, worker
from axar_pos.models import AuthEvent, EventConsumer, Product, Refund, RefundLine, Register, Sale, SyncOutbox


def pid(shop):
    [p] = central(shop, Product, Product.tenant_id == "t-a", Product.sku == "KOHV")
    return p.id


def unlink(adm, product_id):
    card = adm.get(f"/api/v1/catalog/products/{product_id}").json()
    done = adm.put(f"/api/v1/catalog/products/{product_id}", {"version": card["version"], "stock_mode": "none"})
    assert done.status_code == 200, done.text


def recipe(adm, product_id):
    unlink(adm, product_id)                             # it was a stocked item until now
    item = adm.post("/api/v1/inventory/items", {"sku": "UBA", "name": "Oad", "kind": "ingredient", "uom": "kg"})
    assert item.status_code == 201, item.text
    r = adm.post("/api/v1/inventory/recipes", {"product_id": product_id, "valid_from": "2026-01-01",
                                               "lines": [{"item_id": item.json()["id"], "qty_micro": KG}]})
    assert r.status_code == 201, r.text


@pytest.fixture
def stocked(shop):
    return setup_stock(shop["adm"], shop["loc"], pid(shop))[0]


@pytest.fixture
def start(shop, till):
    def go():
        assert till.enroll(code_for(shop)).status_code == 201
        till.unlock(MART)                               # the manager is known here from now on
        kati = till.unlock(KATI)
        open_drawer(kati, till.rows(Register)[0].id, 10_000)
        till.up = False
        return kati
    return go


def sold(kati, till, qty=3):
    r = kati.sell(till.rows(Register)[0].id, qty)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def mode(kati, sale_id):
    return [x["refund_stock_mode"] for x in kati.get(f"/api/v1/sales/{sale_id}").json()["lines"]]


def refund(kati, till, sale_id, key, disposition="none", status=201, qty=1):
    line = {"line_no": 1, "quantity": qty, "disposition": disposition}
    if disposition == "waste":
        line["waste_reason"] = "katki"
    body = {"register_id": till.rows(Register)[0].id, "lines": [line], "reason": "klient tagastas"}
    r = kati.post(f"/api/v1/sales/{sale_id}/refunds", body,
                  {"Idempotency-Key": key, **approve(kati, "refund", {"sale_id": sale_id, **body})})
    assert r.status_code == status, r.text
    return r.json()


def work(app, settings):
    for _ in range(2):                                  # a second round moves nothing twice
        worker.run_once(app.state.request_factory, settings, "w")


def arrive(shop, till, settings):
    till.up = True
    deliver(till)
    work(shop["w"].app, settings)


def r(shop, *names):
    report = shop["w"].admin().get("/api/v1/admin/reconciliation").json()
    return {x["check"].split(".")[0]: x["status"] for x in report["checks"] if x["check"].split(".")[0] in names}


def test_returned_goods_go_back_to_stock_and_broken_ones_are_written_off(shop, till, start, stocked, settings):
    kati = start()
    sale = sold(kati, till)
    assert mode(kati, sale) == ["item"]
    refund(kati, till, sale, "refund-back-1", "restock")
    refund(kati, till, sale, "refund-waste-1", "waste")
    arrive(shop, till, settings)
    assert waiting(shop) == []
    stocked["m"] = shop["w"].admin()
    st = stock_of(stocked, stocked["potato"])
    assert (st["qty_micro"], st["value_cents"]) == (8 * KG, 800)      # 10 − 3 + 1; the broken one is gone
    assert [(x.disposition, x.waste_reason) for x in sorted(central(shop, RefundLine), key=lambda x: x.id)] == \
        [("restock", None), ("waste", "katki")]
    assert [x.cash_paid_cents for x in central(shop, Refund)] == [250, 250]
    assert r(shop, "R1", "R9", "R10", "R13") == dict.fromkeys(("R1", "R9", "R10", "R13"), "ok")


def test_the_tills_own_stock_worker_does_not_stop(shop, till, start, stocked, settings):
    kati = start()
    sale = sold(kati, till)
    refund(kati, till, sale, "refund-back-1", "restock")
    work(till.app, till.settings)
    [c] = [x for x in till.rows(EventConsumer) if x.name == "stock.consume"]
    assert (c.attempts, c.last_error, c.blocked_at) == (0, None, None)


def test_a_sale_from_before_the_upgrade_stays_money_only(shop, till, start, stocked, settings):
    kati = start()
    sale = sold(kati, till)
    with till.f.begin() as s:                           # what the older till wrote
        row = s.scalar(select(SyncOutbox).where(SyncOutbox.entry_type == "sale"))
        row.payload = json.dumps({k: v for k, v in json.loads(row.payload).items() if k != "stock"})
    assert mode(kati, sale) == [None]
    refund(kati, till, sale, "refund-back-1", "restock", status=422)
    refund(kati, till, sale, "refund-money-1")
    work(till.app, till.settings)
    assert [x.last_error for x in till.rows(EventConsumer) if x.name == "stock.consume"] == [None]


def test_prepared_food_is_written_off_but_never_restocked(shop, till, start, stocked, settings):
    recipe(shop["adm"], pid(shop))
    kati = start()
    sale = sold(kati, till)
    assert mode(kati, sale) == ["recipe"]
    refund(kati, till, sale, "refund-back-1", "restock", status=422)
    refund(kati, till, sale, "refund-waste-1", "waste")
    arrive(shop, till, settings)
    assert waiting(shop) == [] and [x.disposition for x in central(shop, RefundLine)] == ["waste"]


def test_a_product_without_stock_asks_nothing(shop, till, start, settings):
    kati = start()
    sale = sold(kati, till)
    assert mode(kati, sale) == ["none"]
    refund(kati, till, sale, "refund-back-1", "restock", status=422)
    refund(kati, till, sale, "refund-money-1")
    arrive(shop, till, settings)
    assert waiting(shop) == [] and [x.disposition for x in central(shop, RefundLine)] == ["none"]


def test_a_variant_follows_its_base(shop, till, start, stocked):
    with shop["w"].app.state.session_factory.begin() as s:
        base = s.get(Product, pid(shop))
        # the products list is sorted by category and name: this one is sold by the test client
        s.add(Product(tenant_id="t-a", sku="AAA", name="Aa", price_cents=250, variant_of_id=base.id,
                      variant_label="suur", category=base.category))
    kati = start()
    first = kati.get("/api/v1/products").json()[0]
    sale = sold(kati, till)
    line = kati.get(f"/api/v1/sales/{sale}").json()["lines"][0]
    assert (first["sku"], line["sku"], line["refund_stock_mode"]) == ("AAA", "AAA", "item")


def test_a_later_change_of_the_product_does_not_change_the_sale(shop, till, start, stocked, settings):
    kati = start()
    sale = sold(kati, till)
    recipe(shop["adm"], pid(shop))
    till.up = True
    news = edge_catalog.Refresher(till.app.state.request_factory, till.settings, lambda: 0.0)
    assert news.round() > 0 and [x.stock_mode for x in till.rows(Product) if x.sku == "KOHV"] == ["recipe"]
    assert mode(kati, sale) == ["item"]


def test_unlinked_in_office_before_the_sale_arrived_the_money_is_still_recorded(shop, till, start, stocked, settings):
    kati = start()
    sale = sold(kati, till)
    refund(kati, till, sale, "refund-back-1", "restock")
    unlink(shop["adm"], pid(shop))
    arrive(shop, till, settings)
    assert waiting(shop) == []
    assert [x.cash_paid_cents for x in central(shop, Refund)] == [250]
    assert [(x.disposition, x.waste_reason) for x in central(shop, RefundLine)] == [("none", None)]
    stocked["m"] = shop["w"].admin()
    assert stock_of(stocked, stocked["potato"])["qty_micro"] == 10 * KG      # nothing left, nothing came back
    [log] = central(shop, AuthEvent, AuthEvent.event == "sync.refund_without_stock")
    assert json.loads(log.detail)["lines"] == [[1, 1, "restock"]]
    assert r(shop, "R1", "R9", "R10", "R13") == dict.fromkeys(("R1", "R9", "R10", "R13"), "ok")


def test_the_centre_never_reads_what_a_sale_was_from_the_till(shop, till, start, stocked, settings):
    """The till's note is for the till. The centre fixes its own plan when the sale arrives."""
    kati = start()
    sold(kati, till)
    with till.f() as s:
        body = json.loads(s.scalar(select(SyncOutbox.payload).where(SyncOutbox.entry_type == "sale")))
    assert body["stock"] == ["item"]
    arrive(shop, till, settings)
    [sale] = central(shop, Sale)
    assert sale.consumption_planned and sale.stock_warehouse_id == stocked["wh"]
    assert central(shop, SyncOutbox) == []
