"""#27 first slice: OFFICE creates and edits places (locations) and their tills (registers).

Real identity (password + TOTP, PIN tills), SQLite and PostgreSQL with the non-owner RLS role.
A new place is tenant-wide (owner / tenant-wide manager); a place's manager may rename it and
add / rename / switch off its tills. Codes are permanent and unique per tenant (case-insensitive);
a till is switched off, never deleted, and not while its drawer is open. Every change is audited.
"""

from __future__ import annotations

import json

from sqlalchemy import select

from axar_pos.models import AuthEvent, Location, Register
from test_auth import MGR_PW, open_drawer, settings, shop, world  # noqa: F401  (fixtures)


def manager_office(shop, world, staff_id, login="mart"):
    secret = shop["adm"].put(f"/api/v1/admin/staff/{staff_id}/credentials",
                             {"login": login, "password": MGR_PW}).json()["totp_secret"]
    return world.admin(login=login, password=MGR_PW, secret=secret)


def audits(world, event):
    with world.app.state.session_factory() as s:
        return [json.loads(a.detail) for a in s.scalars(select(AuthEvent).where(AuthEvent.event == event)
                                                        .order_by(AuthEvent.id))]


def test_owner_sets_up_a_new_place_with_tills_and_sells_there(shop, world):
    adm = shop["adm"]
    r = adm.post("/api/v1/admin/locations", {"code": "L3", "name": "Sadama kohvik"})
    assert r.status_code == 201, r.text
    loc = r.json()["id"]
    r1 = adm.post("/api/v1/admin/registers", {"location_id": loc, "code": "L3R1", "name": "Sadama kassa 1"})
    r2 = adm.post("/api/v1/admin/registers", {"location_id": loc, "code": "L3R2", "name": "Sadama kassa 2"})
    assert r1.status_code == r2.status_code == 201, (r1.text, r2.text)
    assert r1.json() == {"id": r1.json()["id"], "code": "L3R1", "name": "Sadama kassa 1", "active": True,
                         "location_id": loc, "receipt_prefix": None}

    places = adm.get("/api/v1/admin/locations").json()
    assert places["can_add_location"] is True
    mine = next(p for p in places["locations"] if p["id"] == loc)
    assert [(x["code"], x["name"]) for x in mine["registers"]] == [("L3R1", "Sadama kassa 1"),
                                                                   ("L3R2", "Sadama kassa 2")]
    assert {x["code"] for x in adm.get("/api/v1/admin/registers").json()} >= {"L3R1", "L3R2"}

    # The new till really works: a cashier there, a device enrolled on it, a cash sale, reload.
    world.ids[("t-a", "L3")], world.ids[("t-a", "L3", "R1")] = loc, r1.json()["id"]
    kai = world.staff(adm, "Kai", [("cashier", loc)], "5162")
    till = world.till(world.device(adm, loc="L3", reg="R1"), kai, "5162")
    open_drawer(till, r1.json()["id"])
    sale = till.sell(r1.json()["id"], qty=2, tendered=500)
    assert sale.status_code == 201, sale.text
    assert sale.json()["total_cents"] == 500

    assert audits(world, "location.created") == [{"location_id": loc, "code": "L3", "name": "Sadama kohvik",
                                                 "warehouse": "L3-LADU"}]
    assert [a["code"] for a in audits(world, "register.created")] == ["L3R1", "L3R2"]


def test_codes_are_unique_per_tenant_case_insensitive_but_free_across_tenants(shop, world):
    adm = shop["adm"]
    assert adm.post("/api/v1/admin/locations", {"code": "l1", "name": "Topelt"}).status_code == 409
    assert adm.post("/api/v1/admin/registers", {"location_id": shop["loc"], "code": "l1r1",
                                                "name": "Topelt"}).status_code == 409
    b = world.admin(tenant="t-b")
    assert b.post("/api/v1/admin/locations", {"code": "L2", "name": "B teine koht"}).status_code == 201
    # Input rules: blank names, odd codes and unknown fields are refused, nothing written.
    for body in ({"code": "", "name": "x"}, {"code": "L 9", "name": "x"}, {"code": "L9", "name": "   "},
                 {"code": "L9", "name": "x\ny"}, {"code": "L9", "name": "x", "price_list_id": 1},
                 {"code": "X" * 33, "name": "x"}):
        assert adm.post("/api/v1/admin/locations", body).status_code == 422, body
    with world.app.state.session_factory() as s:
        assert s.scalar(select(Location).where(Location.code == "L9")) is None


def test_rename_place_and_till_and_switch_a_till_off_and_on(shop, world):
    adm, loc = shop["adm"], shop["loc"]
    r2 = world.ids[("t-a", "L1", "R2")]
    assert adm.put(f"/api/v1/admin/locations/{loc}", {"name": "Vanalinna kohvik"}).json()["name"] == "Vanalinna kohvik"
    r = adm.put(f"/api/v1/admin/registers/{r2}", {"name": "Terrassi kassa"})
    assert r.status_code == 200 and r.json()["name"] == "Terrassi kassa" and r.json()["active"] is True
    assert adm.put(f"/api/v1/admin/registers/{r2}", {"active": False}).json()["active"] is False
    # A switched-off till is gone from the floor and the grant list, but stays in the office list.
    assert r2 not in [x["id"] for x in adm.get("/api/v1/admin/registers").json()]
    l1 = next(p for p in adm.get("/api/v1/admin/locations").json()["locations"] if p["id"] == loc)
    assert {x["id"]: x["active"] for x in l1["registers"]}[r2] is False
    assert adm.put(f"/api/v1/admin/registers/{r2}", {"active": True}).json()["active"] is True
    assert r2 in [x["id"] for x in adm.get("/api/v1/admin/registers").json()]
    changed = audits(world, "register.changed")
    assert [(c["before"]["active"], c["after"]["active"]) for c in changed] == [(True, True), (True, False),
                                                                                (False, True)]
    assert audits(world, "location.changed")[0]["after"] == "Vanalinna kohvik"


def test_a_till_with_an_open_drawer_cannot_be_switched_off(shop, world):
    adm, reg = shop["adm"], shop["reg"]
    open_drawer(shop["till"], reg)
    r = adm.put(f"/api/v1/admin/registers/{reg}", {"active": False})
    assert r.status_code == 409, r.text
    with world.app.state.session_factory() as s:
        assert s.get(Register, reg).active is True
    assert shop["till"].sell(reg).status_code == 201                    # the till keeps selling


def test_location_manager_may_run_own_place_but_not_add_places_or_touch_others(shop, world):
    mgr = manager_office(shop, world, shop["manager"])                  # manager of L1 only
    loc1, loc2 = shop["loc"], world.ids[("t-a", "L2")]
    assert mgr.post("/api/v1/admin/locations", {"code": "L7", "name": "Uus"}).status_code == 403
    assert mgr.post("/api/v1/admin/registers", {"location_id": loc2, "code": "L2R9", "name": "x"}).status_code == 403
    assert mgr.put(f"/api/v1/admin/locations/{loc2}", {"name": "x"}).status_code == 403
    assert mgr.put(f"/api/v1/admin/registers/{world.ids[('t-a', 'L2', 'R1')]}", {"active": False}).status_code == 403
    own = mgr.post("/api/v1/admin/registers", {"location_id": loc1, "code": "L1R3", "name": "Kassa 3"})
    assert own.status_code == 201, own.text
    assert mgr.put(f"/api/v1/admin/locations/{loc1}", {"name": "Minu koht"}).status_code == 200
    view = mgr.get("/api/v1/admin/locations").json()
    assert view["can_add_location"] is False and [p["id"] for p in view["locations"]] == [loc1]
    with world.app.state.session_factory() as s:
        assert s.scalar(select(Location).where(Location.code == "L7")) is None
        assert s.get(Location, loc2).name == "t-a L2"


def test_tenant_wide_manager_may_add_a_place(shop, world):
    mart = world.staff(shop["adm"], "Mari", [("manager", None)], "6274")
    office = manager_office(shop, world, mart, login="mari")
    assert office.post("/api/v1/admin/locations", {"code": "L5", "name": "Viies"}).status_code == 201


def test_till_and_other_tenant_cannot_touch_places(shop, world):
    till, loc, reg = shop["till"], shop["loc"], shop["reg"]
    for call in (lambda c: c.post("/api/v1/admin/locations", {"code": "L8", "name": "x"}),
                 lambda c: c.post("/api/v1/admin/registers", {"location_id": loc, "code": "Z1", "name": "x"}),
                 lambda c: c.put(f"/api/v1/admin/registers/{reg}", {"active": False}),
                 lambda c: c.get("/api/v1/admin/locations")):
        assert call(till).status_code in (401, 403), "the till (PIN) realm never runs the office"
    b = world.admin(tenant="t-b")
    assert b.put(f"/api/v1/admin/locations/{loc}", {"name": "x"}).status_code == 404
    assert b.put(f"/api/v1/admin/registers/{reg}", {"active": False}).status_code == 404
    assert b.post("/api/v1/admin/registers", {"location_id": loc, "code": "BX", "name": "x"}).status_code == 404
    assert all(p["id"] != loc for p in b.get("/api/v1/admin/locations").json()["locations"])
    with world.app.state.session_factory() as s:
        assert s.get(Register, reg).active is True and s.get(Location, loc).name == "t-a L1"


# ------------------------------------------------ the place's own warehouse (#27 slice 2)

def test_a_new_place_gets_its_own_default_warehouse_and_sells_stock_from_it(shop, world):
    """Without it a stock-tracked sale at the new place cannot be consumed (InvalidInventory)."""
    from axar_pos import worker
    from axar_pos.models import Product, StockBalance

    adm = shop["adm"]
    place = adm.post("/api/v1/admin/locations", {"code": "L3", "name": "Sadama kohvik"}).json()
    assert [(w["code"], w["name"], w["is_default"]) for w in place["warehouses"]] == [
        ("L3-LADU", "Sadama kohvik ladu", True)]
    wh = place["warehouses"][0]["id"]
    listed = next(p for p in adm.get("/api/v1/admin/locations").json()["locations"] if p["id"] == place["id"])
    assert [w["id"] for w in listed["warehouses"]] == [wh]
    reg = adm.post("/api/v1/admin/registers", {"location_id": place["id"], "code": "L3R1", "name": "Kassa"}).json()

    # 10 pcs of coffee beans delivered into the new place's warehouse, € 1.00 net each.
    item = adm.post("/api/v1/inventory/items", {"sku": "KOHVIOAD", "name": "Kohv tass", "kind": "resale",
                                                "uom": "pcs"}).json()
    sup = adm.post("/api/v1/inventory/suppliers", {"code": "ROST", "name": "Röstikoda"}).json()
    doc = adm.post("/api/v1/inventory/documents", {
        "supplier_id": sup["id"], "doc_type": "delivery_note", "doc_no": "R-1", "doc_date": "2026-03-10",
        "warehouse_id": wh, "freight_cents": 0, "matches_document_id": None,
        "lines": [{"item_id": item["id"], "qty_micro": 10 * 1_000_000, "net_cents": 1000, "vat_rate_bp": 2400}]})
    assert doc.status_code == 201, doc.text
    assert adm.post(f"/api/v1/inventory/documents/{doc.json()['id']}/post").status_code == 200
    with world.app.state.session_factory() as s:                 # KOHV is sold straight from that item
        p = s.scalar(select(Product).where(Product.tenant_id == "t-a", Product.sku == "KOHV"))
        p.stock_mode, p.stock_item_id = "item", item["id"]
        s.commit()

    world.ids[("t-a", "L3")], world.ids[("t-a", "L3", "R1")] = place["id"], reg["id"]
    kai = world.staff(adm, "Kai", [("cashier", place["id"])], "5162")
    till = world.till(world.device(adm, loc="L3", reg="R1"), kai, "5162")
    open_drawer(till, reg["id"])
    assert till.sell(reg["id"], qty=3, tendered=750).status_code == 201
    worker.run_once(world.app.state.request_factory, world.app.state.settings, "places")
    worker.run_once(world.app.state.request_factory, world.app.state.settings, "places")   # stock.changed
    with world.app.state.session_factory() as s:
        bal = s.get(StockBalance, {"item_id": item["id"], "warehouse_id": wh})
        assert (bal.qty_micro, bal.value_cents) == (7 * 1_000_000, 700)       # 10 - 3 pcs, 3 × 100 to COGS
    rec = adm.get("/api/v1/admin/reconciliation").json()
    bad = {c["check"] for c in rec["checks"] if c["status"] != "ok"}
    assert bad <= {"R8.books_export"}, [c for c in rec["checks"] if c["status"] != "ok"]


def test_warehouse_codes_never_collide_and_duplicates_are_409(shop, world):
    adm = shop["adm"]
    taken = adm.post("/api/v1/inventory/warehouses", {"location_id": shop["loc"], "code": "L4-LADU", "name": "x"})
    assert taken.status_code == 201, taken.text
    place = adm.post("/api/v1/admin/locations", {"code": "L4", "name": "Neljas"}).json()
    assert [w["code"] for w in place["warehouses"]] == ["L4-LADU2"]
    dup = adm.post("/api/v1/inventory/warehouses", {"location_id": shop["loc"], "code": "L4-LADU", "name": "y"})
    assert dup.status_code == 409, dup.text                                    # was an unhandled 500


def test_location_manager_adds_a_warehouse_only_at_own_place(shop, world):
    mgr = manager_office(shop, world, shop["manager"])                  # manager of L1 only
    other = mgr.post("/api/v1/inventory/warehouses", {"location_id": world.ids[("t-a", "L2")], "code": "W2",
                                                      "name": "Võõras"})
    assert other.status_code == 403, other.text
    own = mgr.post("/api/v1/inventory/warehouses", {"location_id": shop["loc"], "code": "W1B", "name": "Oma"})
    assert own.status_code == 201, own.text


def test_a_place_manager_gets_the_tills_of_the_own_place_only(shop, world):
    """F118: the shifts and the day closing ask for them; refused, a place manager could not close the day."""
    local, wide = manager_office(shop, world, shop["manager"]), shop["adm"]
    all_ = wide.get("/api/v1/admin/registers").json()
    assert {r["location"]["id"] for r in all_} > {shop["loc"]}
    r = local.get("/api/v1/admin/registers")
    assert r.status_code == 200, r.text
    assert [x["code"] for x in r.json()] == [x["code"] for x in all_ if x["location"]["id"] == shop["loc"]] != []
    assert (local.get("/api/v1/auth/me").json()["whole_company"], wide.get("/api/v1/auth/me").json()["whole_company"]) == (False, True)
    assert shop["till"].get("/api/v1/admin/registers").status_code == 403
