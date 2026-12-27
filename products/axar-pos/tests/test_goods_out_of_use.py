"""Goods out of use: they leave the lists people choose from, everything booked stays. The rule holds from
both sides: nothing in use is hidden, and nothing hidden is taken into use. Runs on SQLite and PostgreSQL."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import select

from axar_pos.models import AuthEvent
from test_inventory import KG, deliver, inv, recipe, recon  # noqa: F401  (inv is a fixture)
from test_refund_disposition import recon as checks, refund, run as refund_run, shop, stock as left  # noqa: F401  (shop is a fixture)


def add(m, name, uom="kg", kind="ingredient", **more):
    r = m.post("/api/v1/inventory/items", {"name": name, "kind": kind, "uom": uom, **more})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def use(m, item_id, active):
    return m.put(f"/api/v1/inventory/items/{item_id}/in-use", {"active": active})


def names(m, **params):
    return [x["name"] for x in m.get("/api/v1/inventory/items", params=params).json()]


def make(k, goods, *, day=0, **owner):
    start = k["settings"].clock().date() + timedelta(days=day)
    return k["m"].post("/api/v1/inventory/recipes", {"valid_from": start.isoformat(), "yield_micro": KG, **owner,
                                                     "lines": [{"item_id": goods, "qty_micro": KG}]})


def draft(k, goods, no, **more):
    return k["m"].post("/api/v1/inventory/documents", {
        "supplier_id": k["sup"], "doc_type": "delivery_note", "doc_no": no, "doc_date": "2026-03-10", "warehouse_id": k["wh"],
        "freight_cents": 0, "lines": [{"item_id": goods, "qty_micro": KG, "net_cents": 100, "vat_rate_bp": 2400}], **more})


def test_goods_go_out_of_use_and_come_back(inv):  # noqa: F811
    m = inv["m"]
    salt = add(m, "Sool")
    for _ in range(2):                                                             # the same press twice: one change
        r = use(m, salt, False)
        assert r.status_code == 200 and r.json()["active"] is False, r.text
    assert "Sool" not in names(m, in_use=True) and names(m, in_use=False) == ["Sool"] and "Sool" in names(m)
    assert "Sool" not in m.get("/api/v1/inventory/items/export").text
    assert use(m, salt, True).status_code == 200 and "Sool" in names(m, in_use=True)
    with inv["app"].state.session_factory() as s:
        assert len(list(s.scalars(select(AuthEvent).where(AuthEvent.event == "stock.item_changed")))) == 2


def test_goods_with_stock_stay_until_the_last_warehouse_is_empty(inv):  # noqa: F811
    m = inv["m"]
    deliver(inv)
    r = use(m, inv["potato"], False)
    assert r.status_code == 409 and "there is still stock of these goods" in r.text
    r = m.post("/api/v1/inventory/write-offs", {"warehouse_id": inv["wh"], "reason": "spoiled",
                                                "lines": [{"item_id": inv["potato"], "qty_micro": 10 * KG}]},
               headers={"Idempotency-Key": "koik-maha-1"})
    assert r.status_code == 201, r.text
    assert use(m, inv["potato"], False).status_code == 200
    late = draft(inv, inv["potato"], "A-1", doc_type="invoice",
                 matches_document_id=m.get("/api/v1/inventory/documents").json()[0]["id"],
                 lines=[{"item_id": inv["potato"], "qty_micro": 10 * KG, "net_cents": 5500, "vat_rate_bp": 2400}])
    assert late.status_code == 201, late.text                                      # the invoice of what came still comes
    assert m.post(f"/api/v1/inventory/documents/{late.json()['id']}/post").status_code == 200
    assert recon(inv)["ok"]


def test_goods_something_uses_stay(inv):  # noqa: F811
    m = inv["m"]
    recipe(inv)
    r = use(m, inv["potato"], False)
    assert r.status_code == 409 and "a recipe still uses these goods: Kartulisupp" in r.text
    salt, stock, pie = add(m, "Sool"), add(m, "Supipõhi", "l", "finished"), add(m, "Pirukas", "pcs", "finished")
    assert make(inv, salt, output_item_id=stock).status_code == 201
    assert "a recipe still uses these goods: Supipõhi" in use(m, salt, False).text
    assert m.post("/api/v1/inventory/sell-item", {"product_id": inv["supp2"], "item_id": pie}).status_code == 200
    assert "an offer still sells these goods" in use(m, pie, False).text
    paper = add(m, "Salvrätik", "pcs", "packaging")
    d = draft(inv, paper, "SL-9")
    assert "these goods are on a draft document: SL-9" in use(m, paper, False).text
    assert m.post(f"/api/v1/inventory/documents/{d.json()['id']}/cancel").status_code == 200
    assert use(m, paper, False).status_code == 200


def test_only_recipes_from_today_on_hold_their_goods(inv):  # noqa: F811
    m = inv["m"]
    salt, soon, never = add(m, "Sool"), add(m, "Pipar"), add(m, "Suhkur")
    owner = {"product_id": inv["supp"], "yield_micro": KG}
    assert make(inv, salt, **owner).status_code == 201
    assert make(inv, never, day=5, **owner).status_code == 201
    assert make(inv, soon, day=5, **owner).status_code == 201                      # takes the place of the one before it
    assert use(m, never, False).status_code == 200
    assert use(m, salt, False).status_code == 409 == use(m, soon, False).status_code
    old = add(m, "Loorber")
    assert make(inv, old, output_item_id=(pie := add(m, "Pirukas", kind="finished")), day=-3).status_code == 201
    assert make(inv, inv["potato"], output_item_id=pie).status_code == 201          # what held until yesterday holds nothing
    assert use(m, old, False).status_code == 200
    assert make(inv, inv["potato"], **owner).status_code == 201
    assert use(m, salt, False).status_code == 200


def test_goods_out_of_use_are_not_taken_into_anything_new(inv):  # noqa: F811
    m = inv["m"]
    out, bottle, stock = add(m, "Sool"), add(m, "Vesi", "pcs", "resale"), add(m, "Supipõhi", "l", "finished")
    assert make(inv, inv["potato"], output_item_id=stock).status_code == 201
    for i in (out, bottle, stock):
        assert use(m, i, False).status_code == 200
    wanted = "these goods are out of use"
    for r in (make(inv, out, product_id=inv["supp"]), make(inv, out, output_item_id=add(m, "Kaste", "l", "finished")),
              make(inv, inv["potato"], output_item_id=stock), draft(inv, out, "SL-1"),
              m.post("/api/v1/inventory/sell-item", {"product_id": inv["supp"], "item_id": bottle}),
              m.post("/api/v1/inventory/production", {"output_item_id": stock, "warehouse_id": inv["wh"], "batches": 1},
                     headers={"Idempotency-Key": "partii-valja-1"})):
        assert r.status_code == 409 and wanted in r.text, r.text
    assert use(m, inv["potato"], False).status_code == 200                         # only goods out of use are made of it
    assert wanted in use(m, stock, True).text                                      # ... and they do not come back without it
    assert use(m, inv["potato"], True).status_code == 200 and use(m, stock, True).status_code == 200


def test_a_recipe_put_aside_does_not_come_back_with_goods_out_of_use(inv):  # noqa: F811
    m, card = inv["m"], f"/api/v1/catalog/products/{inv['supp']}"
    recipe(inv)
    assert m.put(card, {"version": m.get(card).json()["version"], "stock_mode": "none"}).status_code == 200
    assert use(m, inv["potato"], False).status_code == 200
    r = m.put(card, {"version": m.get(card).json()["version"], "stock_mode": "recipe"})
    assert r.status_code == 409 and "these goods are out of use" in r.text
    pie = add(m, "Pirukas", "pcs", "finished")
    link = {"product_id": inv["supp"], "item_id": pie}
    assert m.post("/api/v1/inventory/sell-item", link).status_code == 200
    assert m.put(card, {"version": m.get(card).json()["version"], "stock_mode": "none"}).status_code == 200
    assert use(m, pie, False).status_code == 200
    r = m.put(card, {"version": m.get(card).json()["version"], "stock_mode": "item"})       # the card remembers its goods
    assert r.status_code == 409 and "these goods are out of use" in r.text
    assert use(m, pie, True).status_code == 200
    assert m.post("/api/v1/inventory/sell-item", link).status_code == 200
    r = m.post("/api/v1/inventory/sell-item", {**link, "item_id": None})
    assert r.status_code == 409 and "these goods are out of use" in r.text


def test_coming_back_meets_the_names_and_groups_of_today(inv):  # noqa: F811
    m = inv["m"]
    g = m.post("/api/v1/inventory/item-groups", {"name": "Vanad", "parent_id": None}).json()
    old = add(m, "Sool", group_id=g["id"])
    assert use(m, old, False).status_code == 200
    r = m.put(f"/api/v1/inventory/item-groups/{g['id']}", {"name": "Vanad", "parent_id": None, "sort": g["sort"], "active": False})
    assert r.status_code == 200, r.text
    new = add(m, "sool")
    assert "goods with this name exist already" in use(m, old, True).text
    assert use(m, new, False).status_code == 200
    r = use(m, old, True)
    assert r.status_code == 200 and r.json()["group_id"] is None                   # an archived group holds nothing in use


def test_a_refund_still_puts_back_what_left_before(shop):  # noqa: F811
    """A sale is history: its goods come back also when nobody chooses them any more."""
    m, bottle = shop["m"], shop["bottle"]
    wh = m.get("/api/v1/inventory/warehouses").json()[0]["id"]
    assert m.post("/api/v1/inventory/write-offs", {"warehouse_id": wh, "reason": "spoiled", "lines": [{"item_id": bottle, "qty_micro": 21 * KG}]},
                  headers={"Idempotency-Key": "pudelid-maha"}).status_code == 201
    assert m.post("/api/v1/inventory/sell-item", {"product_id": shop["a"].product_id("COLA"), "item_id": None}).status_code == 200
    assert use(m, bottle, False).status_code == 200
    refund(shop, [(1, 1, "restock", None)])
    refund_run(shop["app"], shop["settings"])
    assert left(shop, bottle)["qty_micro"] == KG and checks(shop)[0]["ok"]


@pytest.mark.parametrize("what", ["recipe", "document", "sell"])
def test_taking_out_and_taking_into_use_at_the_same_moment(inv, what):  # noqa: F811
    m = inv["m"]
    for i in range(8):
        it = add(m, f"Kaup {i}", "pcs", "resale")
        do = {"recipe": lambda: make(inv, it, product_id=inv["supp"]), "document": lambda: draft(inv, it, f"D-{i}"),
              "sell": lambda: m.post("/api/v1/inventory/sell-item", {"product_id": inv["supp2"], "item_id": it})}[what]
        with ThreadPoolExecutor(2) as pool:
            a, b_ = pool.submit(use, m, it, False), pool.submit(do)
            codes = (a.result().status_code, b_.result().status_code)
        assert sorted(codes) in ([200, 409], [201, 409]), codes


def together(*calls):
    with ThreadPoolExecutor(len(calls)) as pool:
        return [f.result() for f in [pool.submit(c) for c in calls]]


def test_a_batch_file_and_a_recipe_by_hand_do_not_wait_for_each_other_forever(inv):  # noqa: F811
    m = inv["m"]
    base, soup = add(m, "Puljong", sku="A1", kind="finished"), add(m, "Supp", sku="A2", kind="finished")
    head = "Valmiva kauba kood;Valmib;Valmib kogus;Valmib ühik;Kaubakood;Koostisosa;Kogus;Ühik\n"
    for i in range(12):                                                            # the soup is made of the stock, the pie of the soup
        add(m, f"Pirukas {i}", sku=f"P{i}", kind="finished")
        text = head + f"A2;;1;kg;;Kartul;{i + 1};kg\nP{i};;1;kg;A1;;1;kg\n"
        seen = m.post("/api/v1/inventory/batch-recipes/import/preview", {"text": text}).json()["hash"]
        f, h = together(lambda: m.post("/api/v1/inventory/batch-recipes/import", {"text": text, "hash": seen}),
                        lambda: make(inv, soup, output_item_id=base))
        assert f.status_code == 200 and h.status_code == 201, (f.text, h.text)


def test_the_card_and_the_stock_link_do_not_wait_for_each_other_forever(inv):  # noqa: F811
    m, card = inv["m"], f"/api/v1/catalog/products/{inv['supp']}"
    link = {"product_id": inv["supp"], "item_id": add(m, "Vesi", "pcs", "resale")}
    assert m.post("/api/v1/inventory/sell-item", link).status_code == 200
    for _ in range(12):
        v = m.get(card).json()["version"]
        r = m.put(card, {"version": v, "stock_mode": "none"})
        assert r.status_code == 200, r.text
        a, b = together(lambda: m.put(card, {"version": r.json()["version"], "stock_mode": "item"}),
                        lambda: m.post("/api/v1/inventory/sell-item", link))
        assert a.status_code in (200, 409) and b.status_code == 200, (a.text, b.text)


def test_a_known_code_of_goods_out_of_use_says_so(inv):  # noqa: F811
    m = inv["m"]
    salt = add(m, "Sool")
    r = m.post(f"/api/v1/inventory/items/{salt}/packs", {"name": "Kott", "qty_micro": KG, "barcode": "4740000000017",
                                                         "supplier_id": inv["sup"], "supplier_sku": "S-1"})
    assert r.status_code == 201, r.text
    assert use(m, salt, False).status_code == 200
    r = m.get("/api/v1/inventory/packs/lookup", params={"barcode": "4740000000017"})
    assert r.status_code == 409 and "these goods are out of use: Sool" in r.text
    r = m.post("/api/v1/inventory/receiving/match", {"supplier_id": inv["sup"], "lines": [{"name": "x", "code": "S-1"}]})
    line = r.json()[0]
    assert line["status"] == "unknown" and "supplier_code:item_inactive" in line["notes"], r.text
