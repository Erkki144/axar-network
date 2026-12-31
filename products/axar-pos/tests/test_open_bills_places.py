"""Who sees which open bills: a till and a place's manager only their own place's (real sign-in). See test_open_bills.py."""

from test_auth import MGR_PW, settings, shop, world  # noqa: F401

HERE, OFFICE = "/api/v1/open-bills", "/api/v1/admin/open-bills"


def test_each_sees_the_bills_of_their_own_place(shop):  # noqa: F811
    w, adm, loc = shop["w"], shop["adm"], shop["loc"]
    far = w.ids[("t-a", "L2")]
    waiter = w.staff(adm, "Tiina", [("waiter", far)], "6258")
    there = w.till(w.device(adm, loc="L2"), waiter, "6258")
    for till in (shop["till"], there):
        t = till.get("/api/v1/tables").json()[0]
        o = till.post(f"/api/v1/tables/{t['id']}/order", {}).json()
        coffee = next(p["id"] for p in till.get("/api/v1/products").json() if p["sku"] == "KOHV")
        r = till.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "lines": [{"product_id": coffee, "quantity": 1}]})
        assert r.status_code == 200, r.text
    assert [r["location_id"] for r in shop["till"].get(HERE).json()["bills"]] == [loc]
    assert [(r["location_id"], r["opened_by"]) for r in there.get(HERE).json()["bills"]] == [(far, "Tiina")]
    assert {r["location_id"] for r in adm.get(OFFICE).json()["bills"]} == {loc, far}
    login = adm.put(f"/api/v1/admin/staff/{shop['manager']}/credentials", {"login": "mart", "password": MGR_PW}).json()
    mgr = w.admin(login="mart", password=MGR_PW, secret=login["totp_secret"])
    assert [r["location_id"] for r in mgr.get(OFFICE).json()["bills"]] == [loc]
    assert mgr.get("/api/v1/admin/today").json()["open_bills"]["count"] == 1
    assert shop["till"].get(OFFICE).status_code == 403
    cook = w.till(shop["dev"], shop["cook"], "9164")
    assert cook.get(HERE).status_code == 403
