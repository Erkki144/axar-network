"""Owner 07.12 ("allahindlus") with real sessions: up to the POS limit (default 10 %) a
waiter decides; above it a DIFFERENT manager approves exactly this line, % and reason,
once. A manager decides alone. Removing a discount needs nobody. SQLite and PostgreSQL.
"""

from test_auth import Client, open_drawer, settings, shop, world  # noqa: F401  (fixtures)


def table_bill(shop):
    till = shop["till"]
    tables = till.get("/api/v1/tables").json()
    o = till.post(f"/api/v1/tables/{tables[0]['id']}/order").json()
    pid = next(p["id"] for p in till.get("/api/v1/products").json())
    o = till.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"],
                                                    "lines": [{"product_id": pid, "quantity": 2}]}).json()
    return o, pid


def give(cl, o, pid, pct, reason="STAFF", approval=None):
    body = {"version": o["version"], "pct": pct, **({"reason_code": reason} if reason else {})}
    h = {**cl.h, **({"X-Approval-Id": approval} if approval else {})}
    return cl.c.put(f"/api/v1/orders/{o['id']}/lines/{pid}/discount", json=body, headers=h)


def approve(shop, o, pid, pct, reason="STAFF", pin="7351"):
    return shop["till"].post("/api/v1/auth/approvals", {
        "action": "discount", "approver_id": shop["manager"], "pin": pin,
        "request": {"order_id": o["id"], "product_id": pid, "pct": pct, "reason_code": reason}})


def test_up_to_the_limit_the_waiter_decides_above_it_another_manager(shop):
    o, pid = table_bill(shop)
    r = give(shop["till"], o, pid, 10)
    assert r.status_code == 200, r.text
    o = r.json()
    assert o["discount_free_pct"] == 10
    r = give(shop["till"], o, pid, 15)
    assert r.status_code == 403 and r.json()["error"] == "approval_invalid"
    assert approve(shop, o, pid, 15, pin="0000").status_code == 401           # wrong PIN
    a = approve(shop, o, pid, 15).json()["approval_id"]
    assert give(shop["till"], o, pid, 20, approval=a).status_code == 403     # approved 15, asked 20
    assert give(shop["till"], o, pid, 15, "PROMO", approval=a).status_code == 403   # other reason
    r = give(shop["till"], o, pid, 15, approval=a)
    assert r.status_code == 200, r.text
    o = r.json()
    assert o["lines"][0]["discount_pct"] == 15
    assert give(shop["till"], o, pid, 15, approval=a).status_code == 403     # one approval, one discount
    r = give(shop["till"], o, pid, None, reason=None)                         # removing needs nobody
    assert r.status_code == 200 and r.json()["lines"][0]["discount_pct"] is None


def test_a_manager_gives_any_discount_alone(shop, world):
    o, pid = table_bill(shop)
    mgr = world.till(shop["dev"], shop["manager"], "7351")
    r = give(mgr, o, pid, 100, "COMPLAINT")
    assert r.status_code == 200, r.text


def test_the_kitchen_cannot_discount(shop, world):
    o, pid = table_bill(shop)
    cook = world.till(shop["dev"], shop["cook"], "9164")
    assert give(cook, o, pid, 5).status_code == 403


def test_the_owner_sets_the_limit_and_zero_means_always_ask(shop):
    adm = shop["adm"]
    body = {"offline_limit_hours": 72, "discount_free_pct": 0}
    assert shop["till"].put("/api/v1/admin/pos-settings", body).status_code in (401, 403)
    r = adm.put("/api/v1/admin/pos-settings", body)
    assert r.status_code == 200 and r.json()["discount_free_pct"] == 0
    assert adm.put("/api/v1/admin/pos-settings", {"offline_limit_hours": 72, "discount_free_pct": 101}).status_code == 422
    o, pid = table_bill(shop)
    assert o["discount_free_pct"] == 0
    r = give(shop["till"], o, pid, 5)
    assert r.status_code == 403 and r.json()["error"] == "approval_invalid"
