"""P1 (#60 product chain): item packs and supplier codes. SQLite and PostgreSQL (AXAR_TEST_PG).

A pack is one way an item is bought: "Kott 25 kg" holds 25 kg of potatoes. A document line can
name the pack and how many packs came; the server then derives the base quantity (25 kg x 4 =
100 kg) so nobody converts by hand. A quantity sent alongside must agree; it never overrides.
Numbers are worked out here from the inputs: 4 bags at € 200.00 net -> 100 kg at 200 cents/kg.
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from axar_pos.models import AuthEvent, SupplierDocumentLine
from test_inventory import KG, inv  # noqa: F401  (inv is a fixture)

BAG = 25 * KG


@pytest.fixture
def pk(inv):
    m = inv["m"]
    r = m.post(f"/api/v1/inventory/items/{inv['potato']}/packs",
               {"name": "Kott 25 kg", "qty_micro": BAG, "barcode": "4740000000017",
                "supplier_id": inv["sup"], "supplier_sku": "KART-25"})
    assert r.status_code == 201, r.text
    return {**inv, "bag": r.json()["id"]}


def doc(inv, lines, doc_no="SL-P1", supplier=None):
    return inv["m"].post("/api/v1/inventory/documents", {
        "supplier_id": supplier or inv["sup"], "doc_type": "delivery_note", "doc_no": doc_no,
        "doc_date": "2026-03-10", "warehouse_id": inv["wh"], "freight_cents": 0, "lines": lines})


def line(pk, **kw):
    return {"item_id": pk["potato"], "net_cents": 20_000, "vat_rate_bp": 2400, **kw}


def stock(inv):
    return next(((x["qty_micro"], x["value_cents"]) for x in inv["m"].get("/api/v1/inventory/stock").json()
                 if x["item_id"] == inv["potato"]), (0, 0))


def test_four_bags_become_one_hundred_kilos_and_post_at_the_line_value(pk):
    r = doc(pk, [line(pk, pack_id=pk["bag"], pack_count=4)])
    assert r.status_code == 201, r.text
    ln = r.json()["lines"][0]
    assert (ln["qty_micro"], ln["pack_id"], ln["pack_count"]) == (100 * KG, pk["bag"], 4)
    assert pk["m"].post(f"/api/v1/inventory/documents/{r.json()['id']}/post").status_code == 200
    assert stock(pk) == (100 * KG, 20_000)


def test_a_matching_quantity_is_accepted_and_a_different_one_is_refused(pk):
    assert doc(pk, [line(pk, pack_id=pk["bag"], pack_count=2, qty_micro=50 * KG)], "A").status_code == 201
    r = doc(pk, [line(pk, pack_id=pk["bag"], pack_count=2, qty_micro=49 * KG)], "B")
    assert r.status_code == 422 and "pack size" in r.json()["message"]
    assert stock(pk) == (0, 0)


def test_a_plain_line_is_unchanged(pk):
    r = doc(pk, [line(pk, qty_micro=3 * KG)])
    assert r.status_code == 201
    assert (r.json()["lines"][0]["qty_micro"], r.json()["lines"][0]["pack_id"]) == (3 * KG, None)


@pytest.mark.parametrize("extra, why", [
    ({}, "a quantity or a pack"),
    ({"pack_count": 2}, "both the pack"),
])
def test_a_line_without_enough_to_know_its_quantity_is_refused(pk, extra, why):
    r = doc(pk, [line(pk, **extra)])
    assert r.status_code == 422 and why in r.json()["message"], r.text


def test_a_pack_without_a_count_is_refused(pk):
    r = doc(pk, [line(pk, pack_id=pk["bag"])])
    assert r.status_code == 422 and "both the pack" in r.json()["message"]


@pytest.mark.parametrize("count", [0, -1, 1_000_001, "4"])
def test_the_schema_refuses_a_bad_pack_count(pk, count):
    assert doc(pk, [line(pk, pack_id=pk["bag"], pack_count=count)]).status_code == 422


def test_a_pack_of_another_item_is_refused(pk):
    m = pk["m"]
    onion = m.post("/api/v1/inventory/items", {"sku": "ONION", "name": "Sibul", "kind": "ingredient", "uom": "kg"})
    r = doc(pk, [{"item_id": onion.json()["id"], "net_cents": 100, "vat_rate_bp": 2400, "pack_id": pk["bag"],
                  "pack_count": 1}])
    assert r.status_code == 422 and "another item" in r.json()["message"]


def test_a_pack_tied_to_one_supplier_is_refused_on_another_suppliers_document(pk):
    other = pk["m"].post("/api/v1/inventory/suppliers", {"code": "HULGI", "name": "Hulgi AS"}).json()["id"]
    r = doc(pk, [line(pk, pack_id=pk["bag"], pack_count=1)], supplier=other)
    assert r.status_code == 422 and "another supplier" in r.json()["message"]


def test_a_pack_without_a_supplier_fits_every_supplier(pk):
    m = pk["m"]
    net = m.post(f"/api/v1/inventory/items/{pk['potato']}/packs", {"name": "Võrk 2 kg", "qty_micro": 2 * KG})
    other = m.post("/api/v1/inventory/suppliers", {"code": "HULGI", "name": "Hulgi AS"}).json()["id"]
    r = doc(pk, [line(pk, pack_id=net.json()["id"], pack_count=3)], supplier=other)
    assert r.status_code == 201 and r.json()["lines"][0]["qty_micro"] == 6 * KG


def test_a_retired_pack_cannot_be_used_on_a_new_line_but_old_lines_keep_it(pk):
    m = pk["m"]
    old = doc(pk, [line(pk, pack_id=pk["bag"], pack_count=1)], "OLD")
    assert m.put(f"/api/v1/inventory/packs/{pk['bag']}", {"active": False}).status_code == 200
    r = doc(pk, [line(pk, pack_id=pk["bag"], pack_count=1)], "NEW")
    assert r.status_code == 422 and "no longer in use" in r.json()["message"]
    lines = next(d for d in m.get("/api/v1/inventory/documents").json() if d["id"] == old.json()["id"])["lines"]
    assert (lines[0]["pack_id"], lines[0]["qty_micro"]) == (pk["bag"], BAG)


def test_a_derived_quantity_obeys_the_same_ceiling_as_a_typed_one(pk):
    huge = pk["m"].post(f"/api/v1/inventory/items/{pk['potato']}/packs", {"name": "Rong", "qty_micro": 10**15})
    assert huge.status_code == 201
    r = doc(pk, [line(pk, pack_id=huge.json()["id"], pack_count=2)])
    assert r.status_code == 422 and "too large" in r.json()["message"]


# --- the pack register itself ---------------------------------------------------------------------

def test_lookup_by_scan_or_by_supplier_code_finds_the_pack_and_its_item(pk):
    m = pk["m"]
    by_scan = m.get("/api/v1/inventory/packs/lookup", params={"barcode": "4740000000017"})
    by_code = m.get("/api/v1/inventory/packs/lookup", params={"supplier_id": pk["sup"], "supplier_sku": "KART-25"})
    assert by_scan.status_code == by_code.status_code == 200
    assert by_scan.json() == by_code.json()
    assert (by_scan.json()["item_id"], by_scan.json()["qty_micro"]) == (pk["potato"], BAG)
    assert m.get("/api/v1/inventory/packs/lookup", params={"barcode": "999"}).status_code == 404
    assert m.get("/api/v1/inventory/packs/lookup").status_code == 422


def test_a_retired_pack_is_not_found_by_a_scan_and_hidden_from_the_list_by_default(pk):
    m = pk["m"]
    m.put(f"/api/v1/inventory/packs/{pk['bag']}", {"active": False})
    assert m.get("/api/v1/inventory/packs/lookup", params={"barcode": "4740000000017"}).status_code == 404
    assert m.get(f"/api/v1/inventory/items/{pk['potato']}/packs").json() == []
    assert [p["active"] for p in m.get(f"/api/v1/inventory/items/{pk['potato']}/packs",
                                       params={"include_inactive": True}).json()] == [False]


@pytest.mark.parametrize("body, status", [
    ({"name": "Teine", "qty_micro": KG, "barcode": "4740000000017"}, 409),
    ({"name": "Teine", "qty_micro": KG, "supplier_id": "SUP", "supplier_sku": "KART-25"}, 409),
    ({"name": "Teine", "qty_micro": KG, "supplier_sku": "X1"}, 422),
    ({"name": "Teine", "qty_micro": KG, "barcode": "47A0"}, 422),
    ({"name": "Teine", "qty_micro": KG, "barcode": "４７"}, 422),  # full-width digits are not ASCII
    ({"name": "   ", "qty_micro": KG}, 422),
    ({"name": "Teine", "qty_micro": 0}, 422),
    ({"name": "Teine", "qty_micro": KG, "supplier_id": 999_999}, 404),
])
def test_a_bad_or_duplicate_pack_is_refused(pk, body, status):
    if body.get("supplier_id") == "SUP":
        body = {**body, "supplier_id": pk["sup"]}
    r = pk["m"].post(f"/api/v1/inventory/items/{pk['potato']}/packs", body)
    assert r.status_code == status, r.text


def test_the_same_supplier_code_is_fine_at_another_supplier(pk):
    m = pk["m"]
    other = m.post("/api/v1/inventory/suppliers", {"code": "HULGI", "name": "Hulgi AS"}).json()["id"]
    r = m.post(f"/api/v1/inventory/items/{pk['potato']}/packs",
               {"name": "Kott 25 kg (Hulgi)", "qty_micro": BAG, "supplier_id": other, "supplier_sku": "KART-25"})
    assert r.status_code == 201
    for sup, pack in ((pk["sup"], pk["bag"]), (other, r.json()["id"])):   # each supplier's code finds its own pack
        found = m.get("/api/v1/inventory/packs/lookup", params={"supplier_id": sup, "supplier_sku": "KART-25"})
        assert found.json()["id"] == pack


def test_the_size_and_codes_cannot_be_changed_only_the_name_and_active_flag(pk):
    m = pk["m"]
    for body in ({"qty_micro": KG}, {"barcode": "1"}, {"item_id": 1}, {"supplier_sku": "X"}):
        assert m.put(f"/api/v1/inventory/packs/{pk['bag']}", body).status_code == 422
    r = m.put(f"/api/v1/inventory/packs/{pk['bag']}", {"name": "Kartulikott 25 kg"})
    assert r.status_code == 200 and (r.json()["name"], r.json()["qty_micro"]) == ("Kartulikott 25 kg", BAG)


def test_changes_are_audited_in_the_same_transaction_and_a_no_op_is_not(pk):
    m = pk["m"]
    m.put(f"/api/v1/inventory/packs/{pk['bag']}", {"name": "Kott 25 kg"})       # same name: nothing changed
    m.put(f"/api/v1/inventory/packs/{pk['bag']}", {"active": False})
    with pk["app"].state.session_factory() as s:
        ev = [(e.event, e.staff_id) for e in s.scalars(select(AuthEvent).where(
            AuthEvent.event.in_(("stock.pack_created", "stock.pack_changed"))).order_by(AuthEvent.id))]
    assert ev == [("stock.pack_created", "juhataja"), ("stock.pack_changed", "juhataja")]


def test_another_tenant_sees_and_uses_nothing(pk, b):
    mb = b.as_role("manager")
    assert mb.get("/api/v1/inventory/packs/lookup", params={"barcode": "4740000000017"}).status_code == 404
    assert mb.put(f"/api/v1/inventory/packs/{pk['bag']}", {"active": False}).status_code == 404
    assert mb.get(f"/api/v1/inventory/items/{pk['potato']}/packs").status_code == 404
    item = mb.post("/api/v1/inventory/items", {"sku": "POTATO", "name": "Kartul", "kind": "ingredient", "uom": "kg"})
    sup = mb.post("/api/v1/inventory/suppliers", {"code": "FARM", "name": "Talu"}).json()["id"]
    loc = next(r for r in b.get("/api/v1/registers").json() if r["code"] == "R1")["location"]["id"]
    wh = mb.post("/api/v1/inventory/warehouses", {"location_id": loc, "code": "W1", "name": "Ladu",
                                                  "is_default": True}).json()["id"]
    r = mb.post("/api/v1/inventory/documents", {
        "supplier_id": sup, "doc_type": "delivery_note", "doc_no": "B-1", "doc_date": "2026-03-10",
        "warehouse_id": wh, "freight_cents": 0,
        "lines": [{"item_id": item.json()["id"], "net_cents": 1, "vat_rate_bp": 0, "pack_id": pk["bag"],
                   "pack_count": 1}]})
    assert r.status_code == 404, r.text
    # the same barcode is free in another tenant
    assert mb.post(f"/api/v1/inventory/items/{item.json()['id']}/packs",
                   {"name": "Kott", "qty_micro": BAG, "barcode": "4740000000017"}).status_code == 201


def test_the_database_refuses_a_pack_line_without_its_count(pk):
    d = doc(pk, [line(pk, qty_micro=KG)]).json()["id"]
    with pk["app"].state.session_factory() as s:
        s.add(SupplierDocumentLine(tenant_id="t-a", document_id=d, line_no=2, item_id=pk["potato"],
                                   qty_micro=KG, net_cents=1, vat_rate_bp=0, vat_recoverable=True,
                                   pack_id=pk["bag"], pack_count=None))
        with pytest.raises(IntegrityError):
            s.commit()


@pytest.mark.skipif(not os.environ.get("AXAR_TEST_PG"), reason="PostgreSQL only (set AXAR_TEST_PG)")
def test_the_app_role_cannot_resize_recode_or_delete_a_pack(pk):
    from sqlalchemy.exc import ProgrammingError

    from test_postgres import app_conn

    for sql in ("UPDATE item_packs SET qty_micro = 1", "UPDATE item_packs SET barcode = '1'",
                "UPDATE item_packs SET item_id = item_id", "UPDATE item_packs SET supplier_sku = 'X'",
                "DELETE FROM item_packs"):
        with app_conn(pk["app"], "t-a") as c:
            with pytest.raises(ProgrammingError, match="permission denied"):
                c.execute(text(sql))
    with app_conn(pk["app"], "t-a") as c:   # what the office may change, it can
        assert c.execute(text("UPDATE item_packs SET name = name, active = active")).rowcount == 1
