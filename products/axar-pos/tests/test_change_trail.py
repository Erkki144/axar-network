"""AION 17.12 (#60): every stock / price-list master-data change says who did it, or did not happen.

Real identity, two people, SQLite + PostgreSQL. Before, items, suppliers, recipes and price lists left
no name at all, and warehouse / transfer / production audits were written in a second transaction."""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import func, select

from axar_pos import auth
from axar_pos.models import (AuthEvent, Item, PriceList, Product, ProductionBatch, Recipe, RecipeLine, StockMovement,
                             Supplier, Warehouse)
from test_auth import settings, shop, world  # noqa: F401  (fixtures)
from test_office_places import MGR_PW

KG = 1_000_000
EVENTS = ("stock.item_created", "stock.supplier_created", "stock.recipe_saved", "pricing.list_created",
          "stock.warehouse_created", "stock.transferred", "stock.produced")


@pytest.fixture
def two(shop, world):  # noqa: F811
    """The owner and a company-wide manager, each in an own office session."""
    adm = shop["adm"]
    leena = world.staff(adm, "Leena", [("manager", None)], "6284")
    secret = adm.put(f"/api/v1/admin/staff/{leena}/credentials", {"login": "leena", "password": MGR_PW}).json()["totp_secret"]
    with world.app.state.session_factory() as s:
        owner = s.scalar(select(AuthEvent.staff_id).where(AuthEvent.event == "login.password").order_by(AuthEvent.id))
        product = s.scalar(select(Product.id).where(Product.tenant_id == "t-a", Product.sku == "KOHV"))
    return {"a": adm, "a_id": owner, "b": world.admin(login="leena", password=MGR_PW, secret=secret), "b_id": leena,
            "loc": shop["loc"], "till": shop["till"], "product": product, "world": world}


def trail(two):
    with two["world"].app.state.session_factory() as s:
        return [(e.event, e.staff_id, e.tenant_id, json.loads(e.detail)) for e in s.scalars(
            select(AuthEvent).where(AuthEvent.event.in_(EVENTS)).order_by(AuthEvent.id))]


def make(cl, path, body, status=201, **h):
    r = cl.post(path, body, h or None)
    assert r.status_code == status, r.text
    return r.json()


def test_each_change_has_exactly_one_row_with_its_author(two):
    a, b = two["a"], two["b"]
    item = make(a, "/api/v1/inventory/items", {"sku": "OAD", "name": "Oad", "kind": "ingredient", "uom": "kg"})
    sup = make(b, "/api/v1/inventory/suppliers", {"code": "ROST", "name": "Röstikoda"})
    body = {"product_id": two["product"], "valid_from": "2026-01-01", "lines": [{"item_id": item["id"], "qty_micro": 8000}]}
    r1, r2 = make(a, "/api/v1/inventory/recipes", body), make(b, "/api/v1/inventory/recipes", body)
    pl = make(b, "/api/v1/pricing/lists", {"name": "Sadam"})
    assert two["a_id"] != two["b_id"]
    assert [(e, who, t) for e, who, t, _ in trail(two)] == [
        ("stock.item_created", two["a_id"], "t-a"), ("stock.supplier_created", two["b_id"], "t-a"),
        ("stock.recipe_saved", two["a_id"], "t-a"), ("stock.recipe_saved", two["b_id"], "t-a"),
        ("pricing.list_created", two["b_id"], "t-a")]
    d = [x[3] for x in trail(two)]
    assert (d[0]["item"], d[1]["supplier"], d[4]["price_list"]) == (item["id"], sup["id"], pl["id"])
    assert [(x["recipe"], x["version"]) for x in d[2:4]] == [(r1["id"], 1), (r2["id"], 2)]


def test_a_refused_change_leaves_no_trail(two):
    body = {"sku": "OAD", "name": "Oad", "kind": "ingredient", "uom": "kg"}
    make(two["a"], "/api/v1/inventory/items", body)
    make(two["a"], "/api/v1/inventory/items", body, 409)
    assert two["till"].post("/api/v1/inventory/items", {**body, "sku": "X"}).status_code in (401, 403)
    make(two["a"], "/api/v1/inventory/recipes", {"product_id": two["product"], "valid_from": "2026-01-01",
                                                 "lines": [{"item_id": 9999, "qty_micro": 1}]}, 404)
    assert [x[0] for x in trail(two)] == ["stock.item_created"]


def test_when_the_trail_cannot_be_written_nothing_changes(two, monkeypatch):
    a = two["a"]
    item = make(a, "/api/v1/inventory/items", {"sku": "OAD", "name": "Oad", "kind": "ingredient", "uom": "kg"})["id"]
    soup = make(a, "/api/v1/inventory/items", {"sku": "SUPP", "name": "Supp", "kind": "finished", "uom": "pcs"})["id"]
    w1 = make(a, "/api/v1/inventory/warehouses", {"location_id": two["loc"], "code": "W1", "name": "Ladu",
                                                  "is_default": True})["id"]
    w2 = make(a, "/api/v1/inventory/warehouses", {"location_id": two["loc"], "code": "W2", "name": "Külm",
                                                  "is_default": False})["id"]
    sup = make(a, "/api/v1/inventory/suppliers", {"code": "S", "name": "S"})["id"]
    doc = make(a, "/api/v1/inventory/documents", {
        "supplier_id": sup, "doc_type": "delivery_note", "doc_no": "1", "doc_date": "2026-03-10", "warehouse_id": w1,
        "freight_cents": 0, "matches_document_id": None,
        "lines": [{"item_id": item, "qty_micro": 10 * KG, "net_cents": 5000, "vat_rate_bp": 2400}]})["id"]
    assert a.post(f"/api/v1/inventory/documents/{doc}/post").status_code == 200
    make(a, "/api/v1/inventory/recipes", {"output_item_id": soup, "valid_from": "2026-01-01", "yield_micro": KG,
                                          "lines": [{"item_id": item, "qty_micro": KG}]})

    def state():
        with two["world"].app.state.session_factory() as s:
            return ([s.scalar(select(func.count()).select_from(m)) for m in
                     (Item, Supplier, Warehouse, Recipe, RecipeLine, PriceList, StockMovement, ProductionBatch)],
                    s.get(Product, two["product"]).stock_mode,
                    sorted(s.execute(select(Warehouse.code, Warehouse.is_default)).all()))

    before, real = state(), auth.audit

    def broken(s, now, event, *args, **kw):
        if event in EVENTS:
            raise RuntimeError("audit store down")
        return real(s, now, event, *args, **kw)

    monkeypatch.setattr(auth, "audit", broken)
    key = {"Idempotency-Key": str(uuid.uuid4())}
    for path, body, h in (
            ("inventory/items", {"sku": "N", "name": "N", "kind": "ingredient", "uom": "kg"}, None),
            ("inventory/suppliers", {"code": "N", "name": "N"}, None),
            ("inventory/warehouses", {"location_id": two["loc"], "code": "N", "name": "N", "is_default": True}, None),
            ("inventory/recipes", {"product_id": two["product"], "valid_from": "2026-01-01",
                                   "lines": [{"item_id": item, "qty_micro": 1}]}, None),
            ("pricing/lists", {"name": "N"}, None),
            ("inventory/transfers", {"from_warehouse_id": w1, "to_warehouse_id": w2,
                                     "lines": [{"item_id": item, "qty_micro": KG}]}, key),
            ("inventory/production", {"output_item_id": soup, "warehouse_id": w1, "batches": 1}, key)):
        with pytest.raises(RuntimeError, match="audit store down"):
            a.post(f"/api/v1/{path}", body, h)
        assert state() == before, path
    monkeypatch.setattr(auth, "audit", real)
    make(a, "/api/v1/inventory/production", {"output_item_id": soup, "warehouse_id": w1, "batches": 1}, 201, **key)
    assert [x[0] for x in trail(two)].count("stock.produced") == 1        # the same key works afterwards, once
