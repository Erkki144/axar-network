"""Owner 07.12 ("tühistus") with real sessions: a waiter needs a DIFFERENT manager's PIN
approval bound to exactly this void; a manager voids alone; the kitchen cannot void.
Runs on SQLite and PostgreSQL (RLS).
"""

import uuid

from sqlalchemy import select

from axar_pos.models import OrderVoid
from test_auth import Client, open_drawer, settings, shop, world  # noqa: F401  (fixtures)
from test_order_void import void

def table_with_sent_item(shop):
    till = shop["till"]
    tables = till.get("/api/v1/tables").json()
    o = till.post(f"/api/v1/tables/{tables[0]['id']}/order").json()
    pid = next(p["id"] for p in till.get("/api/v1/products").json())
    o = till.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"],
                                                    "lines": [{"product_id": pid, "quantity": 2}]}).json()
    r = till.post(f"/api/v1/orders/{o['id']}/kitchen", {"version": o["version"]},
                  headers={"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text
    return r.json()["order"], pid


def approve_void(shop, order, pid, qty=1, reason="CUSTOMER_CHANGED", approver=None, pin="7351"):
    return shop["till"].post("/api/v1/auth/approvals", {
        "action": "order_void", "approver_id": approver or shop["manager"], "pin": pin,
        "request": {"order_id": order["id"], "product_id": pid, "quantity": qty, "reason_code": reason}})


def test_a_waiter_needs_a_different_managers_approval_for_exactly_this_void(shop, world):
    o, pid = table_with_sent_item(shop)
    r = void(shop["till"], o, pid)
    assert r.status_code == 403 and r.json()["error"] == "approval_invalid"
    assert approve_void(shop, o, pid, approver=shop["cashier"], pin="4829").status_code == 403   # not a manager
    a = approve_void(shop, o, pid, qty=1).json()["approval_id"]
    assert void(shop["till"], o, pid, qty=2, approval=a).status_code == 403   # approved 1, asked 2
    assert void(shop["till"], o, pid, 1, "WRONG_ITEM", approval=a).status_code == 403   # other reason
    r = void(shop["till"], o, pid, 1, approval=a, key="void-real-0001")
    assert r.status_code == 201, r.text
    v = r.json()["void"]
    assert (v["voided_by"], v["approved_by"]) == (shop["cashier"], shop["manager"])
    again = void(shop["till"], o, pid, 1, approval=a, key="void-real-0001")   # replay after the approval was used
    assert again.status_code == 200 and again.json()["void"]["id"] == v["id"]
    o = again.json()["order"]
    assert void(shop["till"], o, pid, 1, approval=a).status_code == 403       # one approval, one void
    with world.app.state.session_factory() as s:
        rows = s.scalars(select(OrderVoid)).all()
    assert len(rows) == 1 and rows[0].approval_id == a


def test_a_manager_voids_without_a_second_person(shop, world):
    o, pid = table_with_sent_item(shop)
    mgr = world.till(shop["dev"], shop["manager"], "7351")
    r = void(mgr, o, pid, 1, "KITCHEN_ERROR")
    assert r.status_code == 201, r.text
    assert r.json()["void"]["approved_by"] == shop["manager"]


def test_the_kitchen_role_cannot_void(shop, world):
    o, pid = table_with_sent_item(shop)
    cook = world.till(shop["dev"], shop["cook"], "9164")
    assert void(cook, o, pid, 1).status_code == 403
