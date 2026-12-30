"""Button audit G8 (15.12): batch production from the office (real identity; SQLite + PostgreSQL).

Expected numbers are computed here from the inputs: 10 kg potatoes delivered into the L1 warehouse
at € 50.00 net (€ 5.00 / kg). The batch recipe of "Supp portsjon": 2 kg potatoes -> 10 portions.
Producing 2 batches takes 4 kg (€ 20.00) off the potatoes and books 20 portions worth exactly
€ 20.00 (€ 1.00 each). Stock value is unchanged and nothing reaches COGS.
"""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import func, select

from axar_pos.models import AuthEvent, StockBalance, StockMovement
from test_auth import settings, shop, world  # noqa: F401  (fixtures)
from test_office_places import manager_office

KG = 1_000_000
DELIVERED, NET = 10 * KG, 5_000
PER_BATCH, YIELD = 2 * KG, 10 * KG             # 2 kg -> 10 portions (pcs use the same micro scale)
BATCHES = 2
COST = NET * PER_BATCH * BATCHES // DELIVERED  # 2 000 cents


@pytest.fixture
def kitchen(shop, world):
    adm = shop["adm"]
    w1 = adm.post("/api/v1/inventory/warehouses", {"location_id": shop["loc"], "code": "W1", "name": "Köögi ladu",
                                                   "is_default": True}).json()["id"]
    place = adm.post("/api/v1/admin/locations", {"code": "SADAM", "name": "Sadama kohvik"}).json()
    w2 = place["warehouses"][0]["id"]
    pot = adm.post("/api/v1/inventory/items", {"sku": "KARTUL", "name": "Kartul", "kind": "ingredient",
                                               "uom": "kg"}).json()["id"]
    soup = adm.post("/api/v1/inventory/items", {"sku": "SUPP-P", "name": "Supp portsjon", "kind": "finished",
                                                "uom": "pcs"}).json()["id"]
    sup = adm.post("/api/v1/inventory/suppliers", {"code": "TALU", "name": "Talu OÜ"}).json()["id"]
    doc = adm.post("/api/v1/inventory/documents", {
        "supplier_id": sup, "doc_type": "delivery_note", "doc_no": "K-1", "doc_date": "2026-03-10",
        "warehouse_id": w1, "freight_cents": 0, "matches_document_id": None,
        "lines": [{"item_id": pot, "qty_micro": DELIVERED, "net_cents": NET, "vat_rate_bp": 2400}]}).json()
    assert adm.post(f"/api/v1/inventory/documents/{doc['id']}/post").status_code == 200
    r = adm.post("/api/v1/inventory/recipes", {"output_item_id": soup, "valid_from": "2026-01-01",
                                               "yield_micro": YIELD, "lines": [{"item_id": pot, "qty_micro": PER_BATCH}]})
    assert r.status_code == 201, r.text
    return {"adm": adm, "w1": w1, "w2": w2, "pot": pot, "soup": soup}


def produce(cl, k, batches=BATCHES, key=None, wh="w1", item="soup"):
    return cl.post("/api/v1/inventory/production",
                   {"output_item_id": k[item], "warehouse_id": k[wh], "batches": batches},
                   {"Idempotency-Key": key or str(uuid.uuid4())})


def bal(world, k, item, wh="w1"):
    with world.app.state.session_factory() as s:
        b = s.get(StockBalance, {"item_id": k[item], "warehouse_id": k[wh]})
        return (b.qty_micro, b.value_cents) if b else (0, 0)


def produced_moves(world):
    with world.app.state.session_factory() as s:
        return s.scalar(select(func.count()).select_from(StockMovement).where(StockMovement.ref_type == "production"))


def test_a_batch_moves_the_ingredients_into_the_output_at_their_cost(kitchen, world):
    r = produce(kitchen["adm"], kitchen)
    assert r.status_code == 201, r.text
    b = r.json()
    assert (b["name"], b["batches"], b["output_qty_micro"], b["cost_cents"], b["unit_cost_cents"],
            b["short_ingredients"], b["warehouse_id"]) == ("Supp portsjon", BATCHES, YIELD * BATCHES, COST, 100, 0,
                                                           kitchen["w1"])
    assert bal(world, kitchen, "pot") == (DELIVERED - PER_BATCH * BATCHES, NET - COST)
    assert bal(world, kitchen, "soup") == (YIELD * BATCHES, COST)
    inv = kitchen["adm"].get("/api/v1/inventory/reconciliation").json()
    assert (inv["ok"], inv["stock_value_cents"], inv["cogs_cents"]) == (True, NET, 0)
    assert [x["id"] for x in kitchen["adm"].get("/api/v1/inventory/production").json()] == [b["id"]]
    with world.app.state.session_factory() as s:
        ev = s.scalars(select(AuthEvent).where(AuthEvent.event == "stock.produced")).all()
        assert len(ev) == 1 and json.loads(ev[0].detail)["cost_cents"] == COST


def test_the_same_key_is_one_batch_and_another_body_is_refused(kitchen, world):
    key = str(uuid.uuid4())
    first, again = produce(kitchen["adm"], kitchen, key=key), produce(kitchen["adm"], kitchen, key=key)
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json() == first.json()
    assert produce(kitchen["adm"], kitchen, batches=3, key=key).status_code == 409     # another quantity
    assert produce(kitchen["adm"], kitchen, wh="w2", key=key).status_code == 409       # another warehouse
    assert bal(world, kitchen, "soup") == (YIELD * BATCHES, COST)                       # produced once
    assert produced_moves(world) == 2                                                   # 1 consumption + 1 output
    with world.app.state.session_factory() as s:
        assert s.scalar(select(func.count()).select_from(AuthEvent).where(AuthEvent.event == "stock.produced")) == 1


def test_refusals_move_nothing(kitchen, world):
    adm = kitchen["adm"]
    assert produce(adm, kitchen, item="pot").status_code == 422          # potatoes have no batch recipe
    assert adm.post("/api/v1/inventory/production", {"output_item_id": 999_999, "warehouse_id": kitchen["w1"],
                                                     "batches": 1},
                    {"Idempotency-Key": str(uuid.uuid4())}).status_code == 404
    assert produce(adm, kitchen, batches=0).status_code == 422
    assert adm.post("/api/v1/inventory/production", {"output_item_id": kitchen["soup"], "warehouse_id": kitchen["w1"],
                                                     "batches": 1}).status_code == 422   # no Idempotency-Key
    assert produced_moves(world) == 0 and adm.get("/api/v1/inventory/production").json() == []


def test_only_the_own_place_produces_in_its_warehouse(kitchen, shop, world):
    mgr = manager_office(shop, world, shop["manager"])                  # manager of L1 only
    assert produce(mgr, kitchen, batches=1).status_code == 201
    there = produce(mgr, kitchen, batches=1, wh="w2")
    assert there.status_code == 403, there.text                         # the harbour's kitchen is not L1's
    assert produce(world.admin(tenant="t-b"), kitchen).status_code == 404
    assert produce(shop["till"], kitchen).status_code in (401, 403)
    assert bal(world, kitchen, "soup", "w2") == (0, 0)
    assert bal(world, kitchen, "soup") == (YIELD, COST // BATCHES)


def test_short_ingredients_are_produced_and_flagged(kitchen, world):
    """6 batches need 12 kg; 10 kg are there. Like a sale, production is not stopped (the soup is
    cooked), but the batch says so and the potatoes show a negative balance to fix."""
    r = produce(kitchen["adm"], kitchen, batches=6)
    assert r.status_code == 201 and r.json()["short_ingredients"] == 1
    assert bal(world, kitchen, "pot")[0] == DELIVERED - 6 * PER_BATCH
    assert kitchen["adm"].get("/api/v1/inventory/production").json()[0]["short_ingredients"] == 1


def test_batch_stock_entries_stay_on_original_recipe_and_warehouse(kitchen, shop, world):
    k, adm = kitchen, kitchen["adm"]
    first = produce(adm, k).json()
    path = f"/api/v1/inventory/production/{first['id']}/stock-entries"
    v2 = adm.post("/api/v1/inventory/recipes", {
        "output_item_id": k["soup"], "valid_from": "2026-01-01", "yield_micro": 8 * KG,
        "lines": [{"item_id": k["pot"], "qty_micro": KG}],
    })
    assert v2.status_code == 201 and v2.json()["version"] == 2, v2.text
    second = produce(adm, k, batches=1).json()
    remote = produce(adm, k, batches=1, wh="w2")
    assert remote.status_code == 201, remote.text
    mgr = manager_office(shop, world, shop["manager"])
    response = mgr.get(path)
    assert response.status_code == 200, response.text
    entries = response.json()
    assert [(m["kind"], m["item_id"], m["qty_micro"], m["value_cents"], m["cogs_cents"], m["warehouse_id"])
            for m in entries] == [
        ("production_consumption", k["pot"], -4 * KG, -2000, 0, k["w1"]),
        ("production_output", k["soup"], 20 * KG, 2000, 0, k["w1"]),
    ]
    assert [m["qty_micro"] for m in
            adm.get(f"/api/v1/inventory/production/{second['id']}/stock-entries").json()] == [-KG, 8 * KG]
    assert mgr.get(f"/api/v1/inventory/production/{remote.json()['id']}/stock-entries").status_code == 403
    assert world.admin(tenant="t-b").get(path).status_code == 404
    assert shop["till"].get(path).status_code in (401, 403)
    assert adm.get("/api/v1/inventory/production/missing/stock-entries").status_code == 404

    first_source = f"/api/v1/inventory/production/{first['id']}"
    got = mgr.get(first_source)
    assert got.status_code == 200, got.text
    data = got.json()
    assert (data["id"], data["recipe_version"], data["cost_cents"], data["output_qty_micro"]) == (
        first["id"], 1, 2000, 20 * KG)
    assert data["stock_entries"] == entries
    for item in ("pot", "soup"):
        card = adm.get(f"/api/v1/inventory/items/{k[item]}/card").json()
        refs = {m["ref_id"] for m in card if m["ref_type"] == "production" and m["warehouse_id"] == k["w1"]}
        assert refs == {first["id"], second["id"]}
    assert mgr.get(f"/api/v1/inventory/production/{remote.json()['id']}").status_code == 403
    assert world.admin(tenant="t-b").get(first_source).status_code == 404
    assert shop["till"].get(first_source).status_code in (401, 403)


# ------------------------------------------------ a batch whose cost is not known (28.12: it was shown as „0,00 €")

def _deliver(k, item, qty, net, no):
    adm = k["adm"]
    sup = adm.get("/api/v1/inventory/suppliers").json()[0]["id"]
    doc = adm.post("/api/v1/inventory/documents", {
        "supplier_id": sup, "doc_type": "delivery_note", "doc_no": no, "doc_date": "2026-03-10", "warehouse_id": k["w1"],
        "freight_cents": 0, "matches_document_id": None,
        "lines": [{"item_id": item, "qty_micro": qty, "net_cents": net, "vat_rate_bp": 2400}]}).json()
    assert adm.post(f"/api/v1/inventory/documents/{doc['id']}/post").status_code == 200


def _recipe_with(k, name, qty):
    adm = k["adm"]
    x = adm.post("/api/v1/inventory/items", {"sku": name.upper(), "name": name, "kind": "ingredient", "uom": "kg"}).json()["id"]
    r = adm.post("/api/v1/inventory/recipes", {"output_item_id": k["soup"], "valid_from": "2026-01-02", "yield_micro": YIELD,
                                               "lines": [{"item_id": k["pot"], "qty_micro": PER_BATCH}, {"item_id": x, "qty_micro": qty}]})
    assert r.status_code == 201, r.text
    return x


def test_a_batch_names_the_ingredients_that_had_no_price(kitchen):
    salt = _recipe_with(kitchen, "Sool", KG)
    _deliver(kitchen, salt, 10 * KG, 0, "K-2")                         # a delivery note without a price
    b = produce(kitchen["adm"], kitchen, 1).json()
    assert b["no_price"] == ["Sool"] and b["cost_cents"] == COST // BATCHES
    _deliver(kitchen, salt, 10 * KG, 1_000, "K-3")                     # the price comes later: only new batches know it
    assert produce(kitchen["adm"], kitchen, 1).json()["no_price"] == []
    first = [x for x in kitchen["adm"].get("/api/v1/inventory/production").json() if x["id"] == b["id"]][0]
    assert first["no_price"] == ["Sool"]


def test_a_pinch_that_rounds_to_nothing_has_a_price(kitchen):
    pepper = _recipe_with(kitchen, "Pipar", 100)                       # 0,1 g of 10 €/kg = 0,1 cents
    _deliver(kitchen, pepper, KG, 1_000, "K-4")
    assert produce(kitchen["adm"], kitchen, 1).json()["no_price"] == []


def test_a_price_known_only_in_another_warehouse_is_not_this_ones(kitchen, world):
    _recipe_with(kitchen, "Sool", KG)
    b = produce(kitchen["adm"], kitchen, 1).json()                     # never bought at all: short and without a price
    assert (b["no_price"], b["short_ingredients"]) == (["Sool"], 1)
