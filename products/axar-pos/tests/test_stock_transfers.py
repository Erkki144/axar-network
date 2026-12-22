"""#14: goods move between two warehouses of the company (real identity; SQLite + PostgreSQL).

Expected numbers are computed here from the inputs: 10 kg of coffee delivered at € 50.00 net into the
L1 warehouse (€ 5.00 / kg); 4 kg moved to the new harbour place's warehouse -> € 20.00 moves with it.
Total stock value is unchanged, nothing reaches COGS, and the source can never go negative.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from axar_pos.models import AuthEvent, StockBalance, StockMovement
from test_auth import settings, shop, world  # noqa: F401  (fixtures)
from test_office_places import manager_office

KG = 1_000_000
DELIVERED, NET = 10 * KG, 5_000
MOVED = 4 * KG
MOVED_VALUE = NET * MOVED // DELIVERED            # 2 000 cents


@pytest.fixture
def two(shop, world):
    adm = shop["adm"]
    w1 = adm.post("/api/v1/inventory/warehouses", {"location_id": shop["loc"], "code": "W1", "name": "Kohviku ladu",
                                                   "is_default": True}).json()["id"]
    place = adm.post("/api/v1/admin/locations", {"code": "SADAM", "name": "Sadama kohvik"}).json()
    w2 = place["warehouses"][0]["id"]
    item = adm.post("/api/v1/inventory/items", {"sku": "OAD", "name": "Kohvioad", "kind": "ingredient",
                                                "uom": "kg"}).json()["id"]
    sup = adm.post("/api/v1/inventory/suppliers", {"code": "ROST", "name": "Röstikoda"}).json()["id"]
    doc = adm.post("/api/v1/inventory/documents", {
        "supplier_id": sup, "doc_type": "delivery_note", "doc_no": "R-1", "doc_date": "2026-03-10",
        "warehouse_id": w1, "freight_cents": 0, "matches_document_id": None,
        "lines": [{"item_id": item, "qty_micro": DELIVERED, "net_cents": NET, "vat_rate_bp": 2400}]}).json()
    assert adm.post(f"/api/v1/inventory/documents/{doc['id']}/post").status_code == 200
    return {"adm": adm, "w1": w1, "w2": w2, "item": item, "place": place["id"]}


def move(cl, two, qty=MOVED, key=None, src="w1", dst="w2", item=None):
    return cl.post("/api/v1/inventory/transfers",
                   {"from_warehouse_id": two[src], "to_warehouse_id": two[dst],
                    "lines": [{"item_id": item or two["item"], "qty_micro": qty}]},
                   {"Idempotency-Key": key or str(uuid.uuid4())})


def balances(world, two):
    with world.app.state.session_factory() as s:
        b = {w: s.get(StockBalance, {"item_id": two["item"], "warehouse_id": two[w]}) for w in ("w1", "w2")}
        return {w: (x.qty_micro, x.value_cents) if x else (0, 0) for w, x in b.items()}


def test_transfer_moves_quantity_and_value_and_nothing_to_cogs(two, world):
    r = move(two["adm"], two)
    assert r.status_code == 201, r.text
    t = r.json()
    assert (t["from_warehouse_id"], t["to_warehouse_id"], t["value_cents"]) == (two["w1"], two["w2"], MOVED_VALUE)
    assert [(x["sku"], x["qty_micro"], x["value_cents"]) for x in t["lines"]] == [("OAD", MOVED, MOVED_VALUE)]
    assert balances(world, two) == {"w1": (DELIVERED - MOVED, NET - MOVED_VALUE), "w2": (MOVED, MOVED_VALUE)}
    inv = two["adm"].get("/api/v1/inventory/reconciliation").json()
    assert (inv["ok"], inv["stock_value_cents"], inv["cogs_cents"]) == (True, NET, 0)
    assert [x["id"] for x in two["adm"].get("/api/v1/inventory/transfers").json()] == [t["id"]]
    card = two["adm"].get(f"/api/v1/inventory/items/{two['item']}/card").json()
    assert [(m["kind"], m["warehouse_id"], m["qty_micro"]) for m in card][-2:] == [
        ("transfer_out", two["w1"], -MOVED), ("transfer_in", two["w2"], MOVED)]
    with world.app.state.session_factory() as s:
        assert s.scalar(select(func.count()).select_from(AuthEvent)
                        .where(AuthEvent.event == "stock.transferred")) == 1


def test_same_key_is_one_transfer_and_another_body_is_refused(two, world):
    key = str(uuid.uuid4())
    first = move(two["adm"], two, key=key)
    again = move(two["adm"], two, key=key)
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json() == first.json()
    assert move(two["adm"], two, qty=KG, key=key).status_code == 409
    assert balances(world, two)["w2"] == (MOVED, MOVED_VALUE)                 # moved once


def test_a_transfer_never_makes_the_source_negative_and_refusals_write_nothing(two, world):
    assert move(two["adm"], two, qty=DELIVERED + 1).status_code == 422       # 10 kg + 1 mg is too much
    assert move(two["adm"], two, dst="w1").status_code == 422                # same warehouse
    two_lines = two["adm"].post("/api/v1/inventory/transfers", {
        "from_warehouse_id": two["w1"], "to_warehouse_id": two["w2"],
        "lines": [{"item_id": two["item"], "qty_micro": KG}, {"item_id": two["item"], "qty_micro": KG}]},
        {"Idempotency-Key": str(uuid.uuid4())})
    assert two_lines.status_code == 422                                      # each item once
    assert move(two["adm"], two, qty=0).status_code == 422
    assert two["adm"].post("/api/v1/inventory/transfers", {"from_warehouse_id": two["w1"], "to_warehouse_id": two["w2"],
                                                           "lines": [{"item_id": two["item"], "qty_micro": KG}]}
                           ).status_code == 422                              # no Idempotency-Key
    assert balances(world, two) == {"w1": (DELIVERED, NET), "w2": (0, 0)}
    with world.app.state.session_factory() as s:
        assert s.scalar(select(func.count()).select_from(StockMovement)
                        .where(StockMovement.ref_type == "transfer")) == 0
    # The whole quantity may go; then the source is exactly empty, never below.
    assert move(two["adm"], two, qty=DELIVERED).status_code == 201
    assert balances(world, two) == {"w1": (0, 0), "w2": (DELIVERED, NET)}


def test_only_the_sending_place_moves_its_goods(two, shop, world):
    mgr = manager_office(shop, world, shop["manager"])                   # manager of L1 only
    assert move(mgr, two, qty=KG).status_code == 201                     # L1 -> harbour: own goods
    back = move(mgr, two, qty=KG, src="w2", dst="w1")
    assert back.status_code == 403, back.text                            # harbour's goods are not L1's
    b = world.admin(tenant="t-b")
    assert move(b, two, qty=KG).status_code == 404                       # other company: unknown warehouse
    assert shop["till"].post("/api/v1/inventory/transfers", {
        "from_warehouse_id": two["w1"], "to_warehouse_id": two["w2"], "lines": [{"item_id": two["item"],
                                                                                 "qty_micro": KG}]},
        {"Idempotency-Key": str(uuid.uuid4())}).status_code in (401, 403)
    assert balances(world, two)["w2"] == (KG, NET * KG // DELIVERED)


def test_two_racing_transfers_cannot_overdraw_the_source(two, world):
    """Both want 6 kg of the 10 kg: the balance row lock lets exactly one through."""
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(f.result().status_code for f in [pool.submit(move, two["adm"], two, 6 * KG) for _ in range(2)])
    assert codes == [201, 422], codes
    assert balances(world, two) == {"w1": (4 * KG, NET * 4 // 10), "w2": (6 * KG, NET * 6 // 10)}
