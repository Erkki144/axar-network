"""#72 / #81: a bill settled on a till without the centre (card, split; counter or table) is recorded at the
centre with its payments. Before: every card sale of such a till waited for review and could never be accepted.

Two real nodes with real identity. Every expected sum is written out here, not read back from the till."""

import json
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select
from test_auth import open_drawer, settings, shop, world  # noqa: F401 - fixtures
from test_drawer_sync import close, deliver, retry, set_price, waiting
from test_edge_catalog import publish
from test_edge_login import KATI, MART
from test_edge_setup import central, code_for, make_till, till  # noqa: F401 - fixtures
from test_inventory import KG, stock_of
from test_offline_device_binding import _wire
from test_offline_refund_stock import setup_stock
from test_till_refund_stock import pid, work

from axar_pos import reconcile, services
from axar_pos.models import (AuthEvent, DeviceInbox, DiningTable, DrawerSession, Order, OrderLine, OutboxEvent, Payment, Product, Register,
                             Sale, SyncOutbox)


@pytest.fixture
def kati(shop, till):
    assert till.enroll(code_for(shop)).status_code == 201
    till.unlock(MART)
    return till.unlock(KATI)


def reg(till):
    return till.rows(Register)[0].id


def start_bill(cl, till, qty=2):
    o = cl.post(f"/api/v1/registers/{reg(till)}/express-order", {})
    assert o.status_code in (200, 201), o.text
    r = cl.put(f"/api/v1/orders/{o.json()['id']}/lines", {"version": o.json()["version"], "lines": [
        {"product_id": next(p.id for p in till.rows(Product) if p.sku == "KOHV"), "quantity": qty}]})
    assert r.status_code == 200, r.text
    return o.json()["id"]


def tender(cl, till, order, method, amount, total, **kw):
    if method == "cash":
        kw.setdefault("tendered_cents", amount)
    r = cl.post(f"/api/v1/orders/{order}/payments", {"method": method, "register_id": reg(till), "amount_cents": amount,
                                                     "expected_total_cents": total, **kw},
                {"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text
    return r.json()


def by_card(cl, till, qty=2, total=500):
    order = start_bill(cl, till, qty)
    assert tender(cl, till, order, "card", total, total)["bill"]["status"] == "paid"
    return order


def failed_checks(shop):
    with shop["w"].app.state.session_factory() as s:
        return [c["check"] for c in reconcile.check(s, "t-a")["checks"] if c["status"] == "fail"]


def drawers(shop):
    return sorted(central(shop, DrawerSession), key=lambda d: d.id)


def test_a_card_sale_made_without_the_centre_is_recorded_there(shop, till, kati):
    open_drawer(kati, reg(till), 1_000)
    till.up = False
    order = by_card(kati, till)
    [there] = till.rows(Sale)
    [paid] = till.rows(Payment)
    made = shop["w"].clock()
    shop["w"].clock.at += timedelta(hours=3)
    till.up = True
    assert deliver(till) == ["acked"] * 2
    assert waiting(shop) == []
    [s] = central(shop, Sale)
    assert (s.total_cents, s.payment_method, s.cash_due_cents, s.tendered_cents, s.cashier_id, s.created_at) == \
        (500, "card", 0, 0, shop["cashier"], made)
    assert (s.receipt_label, s.vat_cents) == (there.receipt_label, there.vat_cents)
    assert s.device_id == till.settings.edge_device_id
    [p] = central(shop, Payment)
    assert (p.id, p.order_id, p.sale_id, p.method, p.status, p.amount_cents, p.provider_ref) == \
        (paid.id, order, s.id, "card", "captured", 500, paid.provider_ref)      # a refund must find this very charge
    [o] = central(shop, Order)
    assert (o.id, o.status, o.sale_id, o.table.kind) == (order, "paid", s.id, "express")
    [d] = drawers(shop)
    assert (d.cash_sales_cents, d.sale_count) == (0, 0)
    assert sorted(e.type for e in central(shop, OutboxEvent) if e.type in ("pos.sale.completed", "order.closed")) == \
        ["order.closed", "pos.sale.completed"]
    assert failed_checks(shop) == []


def test_a_split_bill_puts_only_its_cash_in_the_drawer(shop, till, kati):
    """3 coffees at 2,51 = 7,53: 5,00 by card, the last 2,53 in cash is 2,55 after rounding."""
    set_price(shop, 251)
    with till.f.begin() as s:
        s.scalar(select(Product).where(Product.sku == "KOHV")).price_cents = 251
    d = open_drawer(kati, reg(till), 1_000)["id"]
    till.up = False
    order = start_bill(kati, till, 3)
    tender(kati, till, order, "card", 500, 753)
    tender(kati, till, order, "cash", 253, 753, tendered_cents=300)
    assert close(kati, d, 1_255).status_code == 200
    till.up = True
    deliver(till)
    assert waiting(shop) == []
    [s] = central(shop, Sale)
    assert (s.payment_method, s.total_cents, s.cash_due_cents, s.cash_rounding_cents, s.tendered_cents, s.change_cents) == \
        ("mixed", 753, 255, 2, 300, 45)
    assert sorted((p.method, p.amount_cents, p.rounding_cents) for p in central(shop, Payment)) == \
        [("card", 500, 0), ("cash", 253, 2)]
    [c] = drawers(shop)
    assert (c.status, c.cash_sales_cents, c.sale_count, c.expected_cents, c.counted_cents, c.variance_cents, c.note) == \
        ("closed", 255, 1, 1_255, 1_255, 0, None)
    assert failed_checks(shop) == []


def test_sending_it_again_records_nothing_twice(shop, till, kati):
    open_drawer(kati, reg(till), 1_000)
    by_card(kati, till)
    deliver(till)
    with till.f.begin() as s:                                   # the till never heard the answer
        for row in s.scalars(select(SyncOutbox)):
            row.status = "pending"
    deliver(till)
    assert [len(central(shop, m)) for m in (Sale, Order, Payment)] == [1, 1, 1]


def test_a_retry_of_a_recorded_bill_finds_it(shop, till, kati):
    """The entry is marked as waiting although its bill is there (a restored inbox): it is linked, not recorded again."""
    open_drawer(kati, reg(till), 1_000)
    order = start_bill(kati, till)
    tender(kati, till, order, "cash", 500, 500)
    deliver(till)
    [s] = central(shop, Sale)
    with shop["w"].app.state.session_factory.begin() as x:
        row = x.scalar(select(DeviceInbox).where(DeviceInbox.entry_type == "sale"))
        row.status, row.sale_id = "quarantined", None
    assert retry(shop, "sale")["sale_id"] == s.id
    assert [len(central(shop, m)) for m in (Sale, Order, Payment)] == [1, 1, 1]
    assert [(d.cash_sales_cents, d.sale_count) for d in drawers(shop)] == [(500, 1)]


def test_a_second_bill_uses_the_same_hidden_table(shop, till, kati):
    open_drawer(kati, reg(till), 1_000)
    by_card(kati, till)
    by_card(kati, till, 1, 250)
    deliver(till)
    assert waiting(shop) == [] and sorted(s.total_cents for s in central(shop, Sale)) == [250, 500]
    assert len(central(shop, DiningTable, DiningTable.kind == "express")) == 1
    assert failed_checks(shop) == []


def test_each_payment_keeps_the_person_who_took_it(shop, till, kati):
    mart = till.unlock(MART)
    open_drawer(mart, reg(till), 1_000)
    order = start_bill(mart, till)
    tender(mart, till, order, "cash", 200, 500)
    tender(till.unlock(KATI), till, order, "card", 300, 500)
    deliver(till)
    assert waiting(shop) == []
    [s] = central(shop, Sale)
    by = {p.method: p.created_by for p in central(shop, Payment)}
    assert by["card"] == s.cashier_id == shop["cashier"] != by["cash"]
    assert by["cash"] == next(p.created_by for p in till.rows(Payment) if p.method == "cash")


def test_a_cash_refund_of_a_split_cash_bill_follows_it(shop, till, kati):
    """Two guests pay one bill in cash: it is a cash sale and its refund is taken as any other."""
    from test_drawer_sync import approve
    open_drawer(kati, reg(till), 1_000)
    order = start_bill(kati, till)
    tender(kati, till, order, "cash", 200, 500)
    sale = tender(kati, till, order, "cash", 300, 500)["bill"]["sale_id"]
    body = {"register_id": reg(till), "lines": [{"line_no": 1, "quantity": 1, "disposition": "none"}], "reason": "külm kohv"}
    r = kati.post(f"/api/v1/sales/{sale}/refunds", body,
                  {"Idempotency-Key": "refund-bill-1", **approve(kati, "refund", {"sale_id": sale, **body})})
    assert r.status_code == 201, r.text
    deliver(till)
    assert waiting(shop) == []
    [d] = drawers(shop)
    assert (d.cash_sales_cents, d.sale_count, d.cash_refunds_cents, d.refund_count) == (500, 2, 250, 1)
    assert failed_checks(shop) == []


def test_one_item_on_two_lines_is_recorded_as_it_was_paid(shop, till, kati):
    """0054: "one plain, one in a big cup". An older centre sent such a bill to review."""
    open_drawer(kati, reg(till), 1_000)
    till.up = False
    coffee = next(p.id for p in till.rows(Product) if p.sku == "KOHV")
    o = kati.post(f"/api/v1/registers/{reg(till)}/express-order", {}).json()
    r = kati.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "lines": [
        {"product_id": coffee, "quantity": 2}, {"product_id": coffee, "quantity": 1, "note": "suur tass"}]})
    assert r.status_code == 200, r.text
    assert tender(kati, till, o["id"], "card", 750, 750)["bill"]["status"] == "paid"
    till.up = True
    deliver(till)
    assert waiting(shop) == []
    [s] = central(shop, Sale)
    assert (s.total_cents, [(ln.line_no, ln.quantity, ln.gross_cents) for ln in s.lines]) == (750, [(1, 2, 500), (2, 1, 250)])
    assert sorted(ln.quantity for ln in central(shop, OrderLine)) == [1, 2]
    assert failed_checks(shop) == []


def test_goods_sold_by_card_leave_the_centres_stock_once(shop, till, settings):  # noqa: F811
    stocked = setup_stock(shop["adm"], shop["loc"], pid(shop))[0]               # 10 kg; a coffee takes one
    assert till.enroll(code_for(shop)).status_code == 201
    cl = till.unlock(KATI)
    open_drawer(cl, reg(till), 1_000)
    till.up = False
    by_card(cl, till)
    till.up = True
    deliver(till)
    work(shop["w"].app, settings)
    stocked["m"] = shop["w"].admin()
    assert stock_of(stocked, stocked["potato"])["qty_micro"] == 8 * KG
    assert waiting(shop) == [] and failed_checks(shop) == []


# ------------------------------------------------------------------ two shifts


def paid_over_two_shifts(shop, till, kati):
    first = open_drawer(kati, reg(till), 1_000)["id"]
    order = start_bill(kati, till)
    tender(kati, till, order, "cash", 200, 500)
    assert close(kati, first, 1_200).status_code == 200
    open_drawer(kati, reg(till), 500)
    tender(kati, till, order, "cash", 300, 500)
    deliver(till)


def test_cash_taken_in_an_earlier_shift_goes_to_that_shift(shop, till, kati):
    paid_over_two_shifts(shop, till, kati)
    assert waiting(shop) == [("sale", "shift_closed")] and central(shop, Payment) == []
    assert [(d.status, d.variance_cents) for d in drawers(shop)] == [("closed", 200), ("open", None)]
    retry(shop, "sale")
    first, second = drawers(shop)
    assert (first.expected_cents, first.counted_cents, first.variance_cents, first.sale_count) == (1_200, 1_200, 0, 1)
    assert (second.cash_sales_cents, second.sale_count) == (300, 1)
    [s] = central(shop, Sale)
    assert (s.drawer_session_id, s.cash_due_cents) == (second.id, 500)
    [log] = central(shop, AuthEvent, AuthEvent.event == "sync.added_to_closed_shift")
    assert json.loads(log.detail)["drawer"] == first.id and log.staff_id
    assert failed_checks(shop) == []


def test_a_z_of_the_earlier_shift_keeps_the_whole_bill_out(shop, till, kati):
    w = shop["w"]
    day = w.clock().date().isoformat()
    first = open_drawer(kati, reg(till), 1_000)["id"]
    order = start_bill(kati, till)
    tender(kati, till, order, "cash", 200, 500)
    assert close(kati, first, 1_200).status_code == 200
    w.clock.at += timedelta(days=1)
    kati = till.unlock(KATI)
    open_drawer(kati, reg(till), 500)
    tender(kati, till, order, "cash", 300, 500)
    deliver(till)
    z = w.admin().post("/api/v1/admin/day-closures", {"location_id": shop["loc"], "business_date": day})
    assert z.status_code == 201, z.text
    assert "shift_final" in retry(shop, "sale", 409)["message"]
    assert [len(central(shop, m)) for m in (Sale, Order, Payment)] == [0, 0, 0]     # nothing half recorded
    assert [d.cash_sales_cents for d in drawers(shop)] == [0, 0]


def test_a_card_receipt_of_a_closed_shift_waits_for_a_manager(shop, till, kati):
    d = open_drawer(kati, reg(till), 1_000)["id"]
    by_card(kati, till)
    assert close(kati, d, 1_000).status_code == 200
    set_price(shop, 300)
    deliver(till)
    set_price(shop, 250)
    retry(shop, "sale")
    [c] = drawers(shop)
    assert (c.status, c.expected_cents, c.variance_cents, c.sale_count) == ("closed", 1_000, 0, 0)
    assert [s.drawer_session_id for s in central(shop, Sale)] == [c.id] and failed_checks(shop) == []


def test_a_card_receipt_does_not_enter_a_shift_that_is_in_a_z(shop, till, kati):
    """No cash moves, but the Z lists the receipts of its shifts. The shift goes over midnight, the sale is of the next day."""
    w = shop["w"]
    w.clock.at = w.clock.at.replace(hour=21, minute=30)
    k = till.unlock(KATI)
    d = open_drawer(k, reg(till), 1_000)["id"]
    opened = services.business_date_for(w.clock(), w.app.state.settings)
    w.clock.at += timedelta(hours=8)
    k = till.unlock(KATI)
    by_card(k, till)
    assert close(k, d, 1_000).status_code == 200
    set_price(shop, 300)
    deliver(till)
    set_price(shop, 250)
    z = w.admin().post("/api/v1/admin/day-closures", {"location_id": shop["loc"], "business_date": opened.isoformat()})
    assert z.status_code == 201, z.text
    assert "shift_final" in retry(shop, "sale", 409)["message"] and central(shop, Sale) == []


def test_the_receipt_keeps_its_number_when_an_earlier_one_waits(shop, till, kati):
    open_drawer(kati, reg(till), 1_000)
    first = start_bill(kati, till)
    tender(kati, till, first, "transfer", 500, 500, customer_name="OÜ Klient")
    by_card(kati, till)
    deliver(till)
    assert waiting(shop) == [("sale", "bill_transfer")]
    [s] = central(shop, Sale)
    printed = next(x.receipt_label for x in till.rows(Sale) if x.payment_method == "card")
    assert s.receipt_label == printed and printed.endswith("-000002") and s.register_receipt_no == 2


def test_a_card_sale_at_the_price_before_a_change_is_recorded(shop, till, kati):
    open_drawer(kati, reg(till), 1_000)
    shop["w"].clock.at += timedelta(minutes=1)
    publish(shop, 300)
    shop["w"].clock.at += timedelta(minutes=1)
    by_card(kati, till)                                         # the till still sells at 2,50
    deliver(till)
    assert waiting(shop) == [] and [s.total_cents for s in central(shop, Sale)] == [500]
    assert failed_checks(shop) == []


# ----------------------------------------------------------- what is not taken


def test_a_bank_transfer_still_waits_and_says_why(shop, till, kati):
    open_drawer(kati, reg(till), 1_000)
    order = start_bill(kati, till)
    tender(kati, till, order, "transfer", 500, 500, customer_name="OÜ Klient")
    deliver(till)
    assert waiting(shop) == [("sale", "bill_transfer")] and central(shop, Sale) == []


def payment(p, which, **kw):
    next(x for x in p["payments"] if x["method"] == which).update(kw)


def five_cents_less(p):
    """Rounding, change and total agree with each other, but no rule rounds 3,00 to 2,95."""
    payment(p, "cash", rounding_cents=-5, change_cents=5)
    p["expect"]["cash_due_cents"] = 295


def twice(p):
    p["payments"][1]["id"] = p["payments"][0]["id"]


@pytest.mark.parametrize("change, reason", [
    (lambda p: p.pop("payments"), "bill_not_described"),
    (lambda p: p.update(payments=[]), "invalid payload"),
    (lambda p: p.update(payments=["card"]), "invalid payload"),
    (lambda p: p.update(discounts=[[1, 10, "STAFF"]]), "bill_discount"),       # written before the till said who gave it
    (lambda p: payment(p, "card", amount_cents=199), "payment_mismatch"),
    (lambda p: payment(p, "card", amount_cents=200.0), "invalid payload"),
    (lambda p: payment(p, "card", status="unknown"), "invalid payload"),
    (lambda p: payment(p, "card", method="voucher"), "invalid payload"),
    (lambda p: payment(p, "card", rounding_cents=1), "cash_mismatch"),
    (lambda p: payment(p, "card", id="1"), "invalid payload"),
    (lambda p: payment(p, "cash", rounding_cents=-5), "cash_mismatch"),
    (five_cents_less, "cash_mismatch"),
    (lambda p: payment(p, "cash", tendered_cents=299), "cash_mismatch"),
    (lambda p: payment(p, "cash", shift="nobody"), "shift_unknown"),
    (lambda p: payment(p, "cash", by="stranger"), "authority"),
    (lambda p: payment(p, "cash", at="2099-01-01T00:00:00+00:00"), "invalid payload"),
    (lambda p: p["expect"].update(cash_due_cents=295), "cash_mismatch"),
    (lambda p: p.update(lines=[["KOHV", 1], ["KOHV", 2]]), "price_mismatch"),
    (lambda p: p.update(order_id="1"), "invalid payload"),
    (twice, "bill_duplicate"),
], ids=["old-till", "none", "not-rows", "discount", "sum", "float", "unknown-card", "method", "card-rounding", "card-id",
        "cash-rounding", "five-cents-less", "short", "shift", "person", "future", "cash-due", "one-too-many", "order-id", "one-id-twice"])
def test_a_bill_that_does_not_add_up_waits_and_leaves_nothing(shop, till, kati, change, reason):
    open_drawer(kati, reg(till), 1_000)
    order = start_bill(kati, till)
    tender(kati, till, order, "card", 200, 500)
    tender(kati, till, order, "cash", 300, 500)
    [row] = [x for x in till.rows(SyncOutbox) if x.entry_type == "sale"]
    p = json.loads(row.payload)
    change(p)
    from axar_pos import journal
    with till.f.begin() as s:
        r = s.get(SyncOutbox, row.entry_id)
        r.payload = journal._canonical(p)
        r.payload_hash = journal._sha(r.payload)
    deliver(till)
    assert waiting(shop) == [("sale", reason)]
    assert [len(central(shop, m)) for m in (Sale, Order, Payment)] == [0, 0, 0]
    assert [d.cash_sales_cents for d in drawers(shop)] == [0]


def test_a_payment_the_centre_already_has_is_not_taken_again(shop, till, kati):
    """Another entry that names the same charge (a till whose software was replaced)."""
    open_drawer(kati, reg(till), 1_000)
    by_card(kati, till)
    deliver(till)
    row = max(till.rows(SyncOutbox), key=lambda x: x.seq)
    p = {**json.loads(row.payload), "order_id": str(uuid.uuid4())}
    last = max(central(shop, DeviceInbox), key=lambda x: x.seq)
    device = till.settings.edge_device_id
    forged = _wire(device, shop["w"].clock, p, seq=last.seq + 1, prev=last.entry_hash)
    out = shop["w"].c.post("/api/v1/sync/push", json={"device_id": device, "entries": [forged]},
                           headers={"X-Device-Token": till.token}).json()
    assert out["results"][0]["status"] == "quarantined" and out["results"][0]["reason"].startswith("bill_duplicate")
    assert [len(central(shop, m)) for m in (Sale, Order, Payment)] == [1, 1, 1]


def test_sales_made_without_the_centre_arrive_with_their_numbers(shop, till, kati):
    open_drawer(kati, reg(till), 1_000)
    till.up = False
    coffee = [{"product_id": next(p.id for p in till.rows(Product) if p.sku == "KOHV"), "quantity": 1}]
    r = kati.post("/api/v1/sales/cash", {"register_id": reg(till), "lines": coffee, "tendered_cents": 500, "marker": "B3"},
                  {"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text
    o = kati.post(f"/api/v1/registers/{reg(till)}/express-order", {}).json()
    r = kati.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "marker": "12", "lines": coffee})
    assert r.status_code == 200, r.text
    tender(kati, till, o["id"], "card", 250, 250)
    till.up = True
    deliver(till)
    assert waiting(shop) == []
    assert sorted(s.marker for s in central(shop, Sale)) == ["12", "B3"]
    assert failed_checks(shop) == []


def test_extras_sold_without_the_centre_come_back_to_their_items(shop, till, kati):
    from axar_pos.edge_catalog import Refresher
    from axar_pos.models import ProductExtra

    with shop["w"].app.state.session_factory.begin() as s:
        coffee = s.scalar(select(Product.id).where(Product.tenant_id == "t-a", Product.sku == "KOHV"))
        milk = Product(tenant_id="t-a", sku="PIIM", name="Kaerapiim", price_cents=50, hidden_at_till=True)
        s.add(milk)
        s.flush()
        s.add(ProductExtra(tenant_id="t-a", product_id=coffee, extra_id=milk.id, sort=0))
        ids = {"KOHV": coffee, "PIIM": milk.id}
    assert Refresher(till.app.state.request_factory, till.settings).round() > 0
    [offer] = [p for p in kati.get("/api/v1/products").json() if p["sku"] == "KOHV"]
    assert [(x["id"], x["price_cents"]) for x in offer["extras"]] == [(ids["PIIM"], 50)]
    open_drawer(kati, reg(till), 1_000)
    till.up = False
    line = [{"product_id": ids["KOHV"], "quantity": 2, "extras": [ids["PIIM"]]}, {"product_id": ids["KOHV"], "quantity": 1, "extras": []}]
    r = kati.post("/api/v1/sales/cash", {"register_id": reg(till), "lines": line, "tendered_cents": 5_000},
                  {"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text
    total = r.json()["total_cents"]
    o = kati.post(f"/api/v1/registers/{reg(till)}/express-order", {}).json()
    r = kati.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "lines": line})
    assert r.status_code == 200, r.text
    tender(kati, till, o["id"], "card", total, total)
    till.up = True
    deliver(till)
    assert waiting(shop) == []
    for s in central(shop, Sale):
        assert [(x.sku, x.quantity, x.extra_of) for x in s.lines] == [("KOHV", 2, None), ("PIIM", 2, 1), ("KOHV", 1, None)]
        assert s.total_cents == total
    assert failed_checks(shop) == []


@pytest.mark.parametrize("rows", ["x", [[2]], [[1, 1]], [[2, 2]], [[3, 1]], [[2, 1], [2, 1]], [[4, 3]], [[9, 1]]])
def test_extras_that_do_not_fit_their_items_wait_for_a_person(rows):
    from axar_pos import sync

    flat = [services.LineRequest(1, 2), services.LineRequest(5, 2), services.LineRequest(1, 1), services.LineRequest(5, 2)]
    with pytest.raises(sync._Quarantine):
        sync._with_extras({"extra_of": rows}, flat)
    assert [len(x.extras) for x in sync._with_extras({"extra_of": [[2, 1]]}, flat)] == [1, 0, 0]
