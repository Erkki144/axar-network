"""#48 / #72: a refund whose goods the centre cannot move as the till said. Before: it waited for ever ("Proovi uuesti"
gave the same answer), although the money had left the drawer. Now a manager records the money; stock stays as it is."""

from datetime import datetime, timezone
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from test_auth import settings, shop, world  # noqa: F401 - fixtures
from test_drawer_sync import approve, close, deliver, set_price, waiting
from test_edge_setup import central, make_till, till  # noqa: F401 - fixtures
from test_inventory import KG, stock_of
from test_offline_authority import forge  # noqa: F401 - fixture
from test_offline_refund_stock import central_stock
from test_till_refund_stock import arrive, pid, r, recipe, refund, sold, start, stocked, work  # noqa: F401 - fixtures

from axar_pos.models import (SalesWarehouseSetting, AuthEvent, DeviceInbox, DrawerSession, Product, Refund, RefundLine, Register, StockMovement, Warehouse)

URL = "/api/v1/sync/quarantine"


def queue(shop):
    return shop["w"].admin().get(URL).json()


def accept(shop, row, client=None):
    return (client or shop["w"].admin()).post(f"{URL}/{row['id']}/accept-money-only")


def r10(shop):
    checks = shop["w"].admin().get("/api/v1/admin/reconciliation").json()["checks"]
    return next(x for x in checks if x["check"] == "R10.stock_ledger")


def dispositions(shop):
    return [(x.disposition, x.waste_reason) for x in sorted(central(shop, RefundLine), key=lambda x: x.id)]


@pytest.fixture
def became_recipe(shop, till, start, stocked, settings):
    """Three sold as a stocked item, one put back to stock; OFFICE made the product a recipe before that arrived."""
    kati = start()
    sale = sold(kati, till)
    refund(kati, till, sale, "refund-back-1", "restock")
    recipe(shop["adm"], pid(shop))
    arrive(shop, till, settings)
    assert waiting(shop) == [("refund", "invalid_refund")]
    return kati, sale


def test_the_money_is_recorded_and_stock_stays_as_it_is(shop, till, became_recipe, stocked, settings):
    [q] = queue(shop)
    assert q["money_only"] == {"lines": [{"name": "Kohv", "quantity": 1, "said": "restock", "sold_as": "recipe"}]}
    assert shop["w"].admin().post(f"{URL}/{q['id']}/retry").status_code == 409
    assert central(shop, Refund) == []
    ledger = r10(shop)
    assert [x["reason"] for x in ledger["pending"]] == ["negative stock"] and ledger["problem_count"] == 0
    before = [(m.kind, m.qty_micro) for m in central(shop, StockMovement)]
    done = accept(shop, q)
    assert done.status_code == 200 and done.json()["status"] == "resolved", done.text
    assert done.json()["resolution_note"] == "accepted as money only"
    work(shop["w"].app, settings)
    assert [(x.total_cents, x.cash_paid_cents) for x in central(shop, Refund)] == [(250, 250)]
    assert dispositions(shop) == [("none", None)]
    assert [(m.kind, m.qty_micro) for m in central(shop, StockMovement)] == before
    [d] = central(shop, DrawerSession)
    assert (d.cash_sales_cents, d.cash_refunds_cents) == (750, 250)
    [row] = central(shop, DeviceInbox, DeviceInbox.status == "resolved")
    assert json.loads(row.payload)["sale_lines"] == [[1, 1, "restock", None]]          # what the till said is kept
    [log] = central(shop, AuthEvent, AuthEvent.event == "sync.refund_money_only")
    assert log.staff_id == row.resolved_by and log.staff_id and log.device_id == row.device_id
    assert json.loads(log.detail) == {"seq": row.seq, "refund": row.sale_id, "lines": [[1, 1, "restock"]]}
    assert queue(shop) == [] and r(shop, "R1", "R9", "R13") == dict.fromkeys(("R1", "R9", "R13"), "ok")
    assert r10(shop) == ledger                                    # only the beans the recipe took without a delivery
    assert accept(shop, q).status_code == 409 and len(central(shop, Refund)) == 1      # once


def test_the_other_goods_of_the_same_refund_go_back(shop, till, start, stocked, settings):
    """Only the line the centre cannot move is left out; the tea goes back to stock as the cashier said."""
    adm = shop["adm"]
    with shop["w"].app.state.session_factory.begin() as s:
        s.add(Product(tenant_id="t-a", sku="TEE", name="Tee", price_cents=180))
    [tea] = central(shop, Product, Product.sku == "TEE", Product.tenant_id == "t-a")
    pack = adm.post("/api/v1/inventory/items", {"sku": "TPAKK", "name": "Teepakk", "kind": "resale", "uom": "pcs"}).json()["id"]
    assert adm.post("/api/v1/inventory/sell-item", {"product_id": tea.id, "item_id": pack}).status_code == 200
    kati = start()
    ids = {p.sku: p.id for p in till.rows(Product)}
    reg = till.rows(Register)[0].id
    sale = kati.post("/api/v1/sales/cash", {"register_id": reg, "tendered_cents": 5_000, "lines": [
        {"product_id": ids["KOHV"], "quantity": 2}, {"product_id": ids["TEE"], "quantity": 2}]}, {"Idempotency-Key": "basket-0001"})
    assert sale.status_code == 201, sale.text
    sale = sale.json()["id"]
    body = {"register_id": reg, "reason": "klient tagastas", "lines": [
        {"line_no": n, "quantity": 1, "disposition": "restock"} for n in (1, 2)]}
    back = kati.post(f"/api/v1/sales/{sale}/refunds", body,
                     {"Idempotency-Key": "both-0001", **approve(kati, "refund", {"sale_id": sale, **body})})
    assert back.status_code == 201, back.text
    recipe(adm, pid(shop))
    arrive(shop, till, settings)
    [q] = queue(shop)
    assert [x["name"] for x in q["money_only"]["lines"]] == ["Kohv"]
    assert accept(shop, q).status_code == 200
    work(shop["w"].app, settings)
    assert [x.total_cents for x in central(shop, Refund)] == [250 + 180]
    assert dispositions(shop) == [("none", None), ("restock", None)]
    assert [(m.item_id, m.qty_micro) for m in central(shop, StockMovement, StockMovement.kind == "refund_restock")] == [(pack, KG)]


def test_two_managers_press_at_once_one_refund(shop, became_recipe):
    [q] = queue(shop)
    clients = [shop["w"].admin(), shop["w"].admin()]
    with ThreadPoolExecutor(2) as pool:
        codes = sorted(x.status_code for x in pool.map(lambda c: accept(shop, q, c), clients))
    assert codes == [200, 409] and len(central(shop, Refund)) == 1


def test_a_shift_closed_meanwhile_comes_out_right(shop, till, became_recipe):
    kati, _ = became_recipe
    d = till.rows(DrawerSession)[0]
    assert close(kati, d.id, 10_500).status_code == 200                                 # 100,00 + 7,50 − 2,50
    deliver(till)
    assert [(x.expected_cents, x.variance_cents) for x in central(shop, DrawerSession)] == [(10_750, -250)]
    assert accept(shop, queue(shop)[0]).status_code == 200
    assert [(x.expected_cents, x.variance_cents) for x in central(shop, DrawerSession)] == [(10_500, 0)]
    assert r(shop, "R1") == {"R1": "ok"}


@pytest.mark.parametrize("said", ["restock", "waste"])
def test_a_place_without_a_warehouse(shop, till, start, stocked, settings, said):
    kati = start()
    sale = sold(kati, till)
    refund(kati, till, sale, "refund-1", said)
    with shop["w"].app.state.session_factory.begin() as s:
        w = s.get(Warehouse, stocked["wh"])
        w.is_default = False                     # and its history says so (the office cannot do this)
        s.add(SalesWarehouseSetting(tenant_id="t-a", location_id=w.location_id, since=datetime(1970, 1, 2, tzinfo=timezone.utc)))
    till.up = True
    deliver(till)
    [q] = queue(shop)
    assert q["money_only"]["lines"] == [{"name": "Kohv", "quantity": 1, "said": said, "sold_as": None}]
    assert accept(shop, q).status_code == 200
    assert dispositions(shop) == [("none", None)] and central(shop, StockMovement, StockMovement.ref_type == "refund") == []


def test_a_refund_that_waits_for_another_reason_keeps_its_goods(shop, till, start, stocked, settings):
    """The goods can go back: nobody may leave them out of stock with this button."""
    kati = start()
    sale = sold(kati, till)
    refund(kati, till, sale, "refund-back-1", "restock")
    set_price(shop, 300)                                                                # the sale waits, so its refund waits too
    till.up = True
    deliver(till)
    set_price(shop, 250)
    rows = {x["entry_type"]: x for x in queue(shop)}
    assert set(rows) == {"sale", "refund"} and all(x["money_only"] is None for x in rows.values())
    for kind in ("sale", "refund"):
        assert accept(shop, rows[kind]).status_code == 409
    assert central(shop, Refund) == []
    for x in queue(shop):                                                               # in the till's own order
        done = shop["w"].admin().post(f"{URL}/{x["id"]}/retry")
        assert done.status_code == 200, (x["entry_type"], x["reason"], done.text)
    assert dispositions(shop) == [("restock", None)]


# ------------------------------------------------- entries a till did not write like this


@pytest.fixture
def forged(forge, shop, settings):
    inv, _, _ = central_stock(shop)
    assert forge()[0] == "accepted"
    work(shop["w"].app, settings)
    base = {"register_code": "L1R1", "cashier_id": shop["cashier"], "approved_by": shop["manager"], "role": "manager",
            "reason": "return test", "original_entry_id": forge.state["id"], "sale_lines": [[1, 1]],
            "expect": {"total_cents": 250, "cash_paid_cents": 250}}

    def send(**change):
        assert forge(change, kind="refund", base=base)[0] == "quarantined"
        return queue(shop)[-1]
    send.inv = inv
    return send


def test_an_old_till_that_did_not_say_what_became_of_the_goods(shop, forged):
    q = forged()
    assert q["money_only"]["lines"] == [{"name": "Kohv", "quantity": 1, "said": None, "sold_as": "item"}]
    assert accept(shop, q).status_code == 200
    assert dispositions(shop) == [("none", None)] and stock_of(forged.inv, forged.inv["potato"])["qty_micro"] == 9 * KG


@pytest.mark.parametrize("change", [
    {"sale_lines": [[1, 1, "waste", None]]},             # possible here, only its reason is missing
    {"sale_lines": [[2, 1, "restock", None]]},           # no such line
    {"sale_lines": [[1, 1.0]]},
    {"sale_lines": [[1, 1, ["restock"], None]]},
    {"sale_lines": []},
    {"original_entry_id": ["x"]},
    {"original_entry_id": "missing"},
], ids=["no-reason", "no-line", "float", "nested", "empty", "list-id", "unknown-sale"])
def test_a_broken_entry_offers_nothing(shop, forged, change):
    q = forged(**change)
    assert q["money_only"] is None
    assert accept(shop, q).status_code == 409 and central(shop, Refund) == []


@pytest.mark.parametrize("change", [
    {"expect": {"total_cents": 249, "cash_paid_cents": 250}},
    {"expect": {"total_cents": 250, "cash_paid_cents": 240}},
    {"expect": None},
    {"sale_lines": [[1, 9]], "expect": {"total_cents": 2250, "cash_paid_cents": 2250}},
    {"role": "cashier"},
], ids=["total", "cash", "no-expect", "more-than-sold", "role"])
def test_the_manager_cannot_wave_the_money_through(shop, forged, change):
    q = forged(**change)
    assert accept(shop, q).status_code == 409 and central(shop, Refund) == []


def test_only_a_manager_of_the_office_and_only_the_own_company(shop, became_recipe):
    [q] = queue(shop)
    assert accept(shop, q, shop["till"]).status_code == 403                             # a till's session
    assert accept(shop, {"id": q["id"] + 1000}).status_code == 404
    assert central(shop, Refund) == []
