"""Synthetic AXAR hospitality shift. Run inside products/axar-pos/tests on PR #196.
API/worker only; mock terminal, no production data or external accounting calls.
"""
from datetime import timedelta
import json

from sqlalchemy import select

from axar_pos.models import ExportQueue
from test_inventory import KG, GROSS_10_NET, inv, recipe, run_worker, stock_of  # noqa: F401
from test_payments import open_bill, pay


def test_prime_shift_from_supplier_pack_through_next_day_refund_and_waste(a, inv, clock):
    manager, wh, potato = inv["m"], inv["wh"], inv["potato"]

    def post(path, body=None, code=201, key=None):
        response = manager.post("/api/v1/" + path, body, headers={"Idempotency-Key": key} if key else {})
        assert response.status_code == code, (path, response.text)
        return response.json()

    def stock(item):
        row = stock_of(inv, item)
        assert row["warehouse_id"] == wh
        return row["qty_micro"], row["value_cents"]

    def pack(label, qty, supplier_sku):
        return post(f"inventory/items/{potato}/packs",
                    {"name": label, "qty_micro": qty, "supplier_id": inv["sup"],
                     "supplier_sku": supplier_sku})["id"]

    def document(number, pack_id):
        return {"supplier_id": inv["sup"], "doc_type": "delivery_note", "doc_no": number,
                "doc_date": "2026-03-10", "warehouse_id": wh, "lines": [
                    {"item_id": potato, "pack_id": pack_id, "pack_count": 2, "net_cents": 2500, "vat_rate_bp": 0}
                ]}

    bag = pack("Kott 2,5 kg", 2_500_000, "SHIFT-25")
    note = post("inventory/documents", document("SHIFT-001", bag))
    assert note["lines"][0]["qty_micro"] == 5 * KG
    post(f"inventory/documents/{note['id']}/post", code=200)
    post(f"inventory/documents/{note['id']}/post", code=409)
    changed = manager.put(f"/api/v1/inventory/packs/{bag}", {"active": False})
    assert changed.status_code == 200, changed.text
    pack("Kott 3 kg", 3 * KG, "SHIFT-30")
    post("inventory/documents", document("SHIFT-002", bag), code=422)
    saved = next(x for x in manager.get("/api/v1/inventory/documents").json() if x["id"] == note["id"])
    assert saved["lines"][0]["qty_micro"] == 5 * KG and stock(potato) == (5 * KG, 2500)

    semi = post("inventory/items", {"sku": "SHIFT-PREP", "name": "Eeltöödeldud kartul",
                                   "kind": "finished", "uom": "kg"})["id"]
    finished = post("inventory/items", {"sku": "SHIFT-FOOD", "name": "Valmis portsjon",
                                       "kind": "finished", "uom": "pcs"})["id"]

    def batch(output, component, used, made, suffix, cents):
        post("inventory/recipes", {"output_item_id": output, "valid_from": "2026-01-01",
                                  "yield_micro": made, "lines": [{"item_id": component, "qty_micro": used}]})
        body = {"output_item_id": output, "warehouse_id": wh, "batches": 1}
        key = "prime-shift-" + suffix
        first = post("inventory/production", body, key=key)
        replay = manager.post("/api/v1/inventory/production", body, headers={"Idempotency-Key": key})
        assert replay.status_code in (200, 201) and replay.json() == first and first["cost_cents"] == cents

    batch(semi, potato, 2 * KG, 1_600_000, "prep", 1000)
    batch(finished, semi, 800_000, 4 * KG, "cook", 500)
    post("inventory/sell-item", {"product_id": inv["supp2"], "item_id": finished}, code=200)
    recipe(inv, per_portion=200_000, product="supp")

    drawer = a.open_drawer(5000)
    order = open_bill(a, [("SUPP2", 2), ("SUPP", 1)])
    total = 3 * GROSS_10_NET
    assert pay(a, order["id"], "card", 2500, total, key="prime-shift-card", simulate="approved").status_code == 201
    tender = pay(a, order["id"], "cash", 1220, total, key="prime-shift-cash", tendered_cents=1220)
    assert tender.status_code == 201, tender.text
    sale_id = tender.json()["bill"]["sale_id"]
    # Simulate the asynchronous consumer being stopped until tills have accepted payment.
    assert stock(finished) == (4 * KG, 500)
    run_worker(inv)
    run_worker(inv)
    assert [stock(i) for i in [potato, semi, finished]] == [(2_800_000, 1400), (800_000, 500), (2 * KG, 250)]
    margin = manager.get("/api/v1/inventory/margin?business_date=2026-03-10").json()
    assert (margin["net_revenue_cents"], margin["cogs_cents"], margin["gross_margin_cents"]) == (3000, 350, 2650)
    closed = a.post(f"/api/v1/drawer/{drawer['id']}/close", {"counted_cents": 6220})
    assert closed.status_code == 200 and closed.json()["variance_cents"] == 0, closed.text
    loc = next(r for r in a.get("/api/v1/registers").json() if r["code"] == "R1")["location"]["id"]
    run_worker(inv)
    z = post("admin/day-closures", {"location_id": loc, "business_date": "2026-03-10"})
    assert z["report"]["expected_cash_cents"] == z["report"]["counted_cents"] == 6220

    clock.at += timedelta(days=1)
    a.open_drawer(4000)
    # A returned finished stock item and a different spoiled portion.
    # This fixture represents a prepared, sealed resale unit allowed to be restocked.
    refund = {"register_id": a.register_id(), "reason": "Suletud portsjon tagastati",
              "lines": [{"line_no": 1, "quantity": 1, "disposition": "restock"}], "simulate": "approved"}
    url = f"sales/{sale_id}/refunds"
    r = post(url, refund, key="prime-shift-refund")
    assert (r["card_refund_cents"], r["cash_paid_cents"]) == (1240, 0)
    for _ in range(3):
        assert post(url, refund, code=200, key="prime-shift-refund")["id"] == r["id"]
        run_worker(inv)
    assert stock(finished) == (3 * KG, 375)
    waste = post("inventory/write-offs", {"warehouse_id": wh, "reason": "spoiled",
                                          "lines": [{"item_id": finished, "qty_micro": KG}]},
                 key="prime-shift-waste")
    assert waste["value_cents"] == 125
    run_worker(inv)
    assert stock(finished) == (2 * KG, 250) and a.drawer()["expected_cents"] == 4000
    day2 = manager.get("/api/v1/inventory/margin?business_date=2026-03-11").json()
    assert day2["cogs_cents"] == -125   # stock reversal, not the spoilage expense
    assert sum(stock(i)[1] for i in [potato, semi, finished]) + (350 - 125) + 125 == 2500
    assert manager.get(f"/api/v1/admin/day-closures/{z['id']}").json() == z
    report = manager.get("/api/v1/admin/reconciliation").json()
    by_check = {c["check"]: c["status"] for c in report["checks"]}
    assert by_check["R9.stock_consumption"] == by_check["R10.stock_ledger"] == "ok"

    # Explicitly record the tested limit: no actual expense export or external ACK.
    with inv["app"].state.session_factory() as session:
        queued = session.scalars(select(ExportQueue).where(ExportQueue.destination == "books")).all()
        assert {x.event_type for x in queued} == {"pos.sale.completed", "pos.refund.completed"}
        assert len(queued) == 2 and all(x.status == "pending" and x.receipt_id is None for x in queued)
        assert all("cogs_cents" not in json.loads(x.payload) for x in queued)
