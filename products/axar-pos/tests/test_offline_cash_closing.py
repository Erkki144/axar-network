"""One synthetic cash day: central postings, physical count and unverified claims."""
from test_offline_authority import till, shop, world, settings, inbox  # noqa: F401
from test_offline_device_binding import _documents
from test_auth import open_drawer, MGR_PW
from test_offline_money_review import report
from test_inventory import deliver, stock_of, KG
from sqlalchemy import select
from axar_pos import worker
from axar_pos.db import bind_tenant
from axar_pos.models import DeviceJournalEntry, ExportQueue, StockMovement


def preview(shop, day, loc=None, adm=None):
    r = (adm or shop["adm"]).get(f"/api/v1/admin/day-closures/preview?location_id={loc or shop['loc']}&business_date={day}")
    assert r.status_code == 200, r.text
    return r.json()


def ledger_snapshot(shop):
    with shop["w"].app.state.request_factory() as s:
        bind_tenant(s, "t-a")
        journal = s.execute(select(DeviceJournalEntry.id, DeviceJournalEntry.hash).where(
            DeviceJournalEntry.tenant_id == "t-a").order_by(DeviceJournalEntry.id)).all()
        stock = s.execute(select(StockMovement.id, StockMovement.qty_micro, StockMovement.value_cents).where(
            StockMovement.tenant_id == "t-a").order_by(StockMovement.id)).all()
        books = s.execute(select(ExportQueue.id, ExportQueue.event_id, ExportQueue.payload_hash, ExportQueue.status).where(
            ExportQueue.tenant_id == "t-a", ExportQueue.destination == "books").order_by(ExportQueue.id)).all()
        return journal, stock, books


def test_cash_count_and_quarantined_claim_stay_distinct_through_z(till, shop, settings):
    centre = shop["w"].app
    adm = shop["adm"]

    def created(path, data):
        result = adm.post(path, data)
        assert result.status_code == 201, result.text
        return result.json()["id"]

    wh = created("/api/v1/inventory/warehouses",
                 {"location_id": shop["loc"], "code": "W1", "name": "Kohviku ladu", "is_default": True})
    item = created("/api/v1/inventory/items",
                   {"sku": "PACK", "name": "Kohvipakk", "kind": "resale", "uom": "pcs"})
    supplier = created("/api/v1/inventory/suppliers", {"code": "SUP", "name": "Tarnija"})
    pid = next(p["id"] for p in shop["till"].get("/api/v1/products").json() if p["sku"] == "KOHV")
    assert adm.post("/api/v1/inventory/sell-item", {"product_id": pid, "item_id": item}).status_code == 200
    inv = {"m": adm, "wh": wh, "potato": item, "sup": supplier}
    deliver(inv, qty=10 * KG, net=1000)
    assert till.contact()[-1].detail == "heartbeat"
    cashier = till.as_staff(shop["cashier"])
    cashier.open_drawer(0, register="L1R1")
    central = open_drawer(shop["till"], shop["reg"], 0)
    till.up = False
    sale = cashier.sell([("KOHV", 2)], 1000, register="L1R1")
    assert sale.status_code == 201
    till.refund(sale.json()["id"], shop["cashier"], shop["manager"])
    till.up = True
    till.contact()
    [accepted], [refund] = _documents(shop["w"])
    day = accepted.business_date.isoformat()
    assert (accepted.total_cents, refund.total_cents) == (500, 250)
    worker.run_once(centre.state.request_factory, settings, "close-money")
    stock = stock_of(inv, item)
    assert (stock["qty_micro"], stock["value_cents"]) == (8 * KG, 800)
    original = ledger_snapshot(shop)
    assert tuple(map(len, original)) == (2, 2, 2)

    # Real till has another simulated cash receipt, which the central ledger
    # cannot accept after permission withdrawal. A count is separate evidence.
    adm = shop["adm"]
    till.up = False
    assert adm.post(f"/api/v1/admin/staff/{shop['cashier']}/deactivate").status_code == 200
    assert cashier.sell([("KOHV", 1)], 1000, register="L1R1").status_code == 201
    till.session = shop["w"].till(shop["dev"], shop["manager"], "7351")
    till.up = True
    till.contact()
    row = inbox(shop)[-1]
    assert row.status == "quarantined"
    assert adm.post(f"/api/v1/sync/quarantine/{row.id}/dismiss", {"note": "Check actual drawer"}).status_code == 200

    before = preview(shop, day)
    # Independent arithmetic: 5.00 accepted - 2.50 payout = 2.50 expected.
    assert before["expected_cash_cents"] == before["net_cents"] == 250
    assert before["counted_cents"] is None and before["variance_cents"] is None
    assert not before["cash_count_complete"]
    assert before["offline_review"] == {"location_count": 1, "unassigned_count": 0}
    assert preview(shop, day, loc=shop["w"].ids[("t-a", "L2")])["offline_review"]["location_count"] == 0
    other = shop["w"].admin(tenant="t-b")
    assert preview(shop, day, loc=shop["w"].ids[("t-b", "L1")], adm=other)["offline_review"] == {
        "location_count": 0, "unassigned_count": 0}
    secret = adm.put(f"/api/v1/admin/staff/{shop['manager']}/credentials",
                     {"login": "mart", "password": MGR_PW}).json()["totp_secret"]
    manager = shop["w"].admin(login="mart", password=MGR_PW, secret=secret)
    assert preview(shop, day, adm=manager)["offline_review"] == {"location_count": 1, "unassigned_count": None}

    # Count 5.00 independently. The 2.50 surplus is not a new sale or a
    # reconciliation of the rejected claim; matching amounts alone prove nothing.
    d = till.session.post(f"/api/v1/drawer/{central['id']}/close",
                          {"counted_cents": 500, "note": "Synthetic independent count"})
    assert d.status_code == 200, d.text
    assert (d.json()["expected_cents"], d.json()["counted_cents"], d.json()["variance_cents"]) == (250, 500, 250)
    after = preview(shop, day)
    assert after["cash_count_complete"]
    assert (after["counted_cents"], after["expected_cash_cents"], after["variance_cents"]) == (500, 250, 250)
    z = adm.post("/api/v1/admin/day-closures", {"location_id": shop["loc"], "business_date": day})
    assert z.status_code == 201, z.text
    z = z.json()
    assert z["report"]["sale_count"] == z["report"]["refund_count"] == 1
    assert z["report"]["variance_cents"] == 250
    assert "offline_review" not in z["report"] and "cash_count_complete" not in z["report"]
    till.contact()
    assert adm.post(f"/api/v1/sync/quarantine/{row.id}/retry").status_code == 409
    assert [len(x) for x in _documents(shop["w"])] == [1, 1]
    worker.run_once(centre.state.request_factory, settings, "close-money")
    assert ledger_snapshot(shop) == original
    stock = stock_of(inv, item)
    assert (stock["qty_micro"], stock["value_cents"]) == (8 * KG, 800)
    assert adm.get(f"/api/v1/admin/day-closures/{z['id']}").json() == z
    current = preview(shop, day)
    assert current["closure"]["report_hash"] == z["report_hash"]
    assert current["offline_review"]["location_count"] == 1
    global_report, r13 = report(shop)
    assert r13["status"] == "warning" and not global_report["complete"]
    assert next(x for x in global_report["checks"] if x["check"] == "R15.day_closures")["status"] == "ok"
