"""One working day by role with real sign-in (#415): how many presses each person needs, and what they must not see."""

from __future__ import annotations

import httpx
import pytest
from playwright.sync_api import expect

from test_server_auth import auth_server, login  # noqa: F401  (auth_server: a fixture)

P = "/api/v1/inventory/catering"


def ok(r):
    assert r.status_code in (200, 201), r.text
    return r.json()


@pytest.fixture
def confirmed(auth_server):  # noqa: F811
    """The owner writes one event for today at this place and one at another place; both clients say yes."""
    with httpx.Client(base_url=auth_server.base, headers=auth_server.owner_headers) as c:
        here = ok(c.get("/api/v1/admin/locations"))["locations"][0]["id"]
        far = ok(c.post("/api/v1/admin/locations", json={"code": "KAUGE", "name": "Aia kohvik"}))["id"]
        today = ok(c.get("/api/v1/admin/today"))["business_date"]
        product = next(x["id"] for x in ok(c.get("/api/v1/catalog/products")) if x["name"] == "Päevasupp")
        houses = {w["location_id"]: w["id"] for w in ok(c.get("/api/v1/inventory/warehouses"))}
        if here not in houses:
            houses[here] = ok(c.post("/api/v1/inventory/warehouses", json={"location_id": here, "code": "KOOK", "name": "Köögi ladu", "is_default": True}))["id"]
        for n, (place, title) in enumerate(((here, "Kase pidu"), (far, "Võõras pidu")), 1):
            what = {"warehouse_id": houses[place], "event_date": today, "guests": 80, "costs": {}, "lines": [{"product_id": product, "count": 1, "section": "main"}]}
            seal = ok(c.post(P + "/preview", json=what))["estimate_hash"]
            d = ok(c.post(P + "/drafts", json={"request_key": f"journey-draft-{n}", "title": title, "expected_revision": 0, "preview": what, "estimate_hash": seal}))
            o = ok(c.post(P + "/offers", json={"request_key": f"journey-offer-{n}", "expected_revision": 0, "fees": [], "advance_bp": 0,
                "options": [{"draft_id": d["draft_id"], "revision": d["revision"]}], "client": {"name": "Salajane OÜ", "contact": "Mari Salajane"},
                "seller": {"name": "Demo OÜ"}, "valid_until": today}))
            ok(c.post(P + f"/offers/{o['offer_id']}/marks", json={"revision": 1, "request_key": f"journey-yes-{n}", "kind": "accepted",
                "on_date": today, "draft_id": d["draft_id"], "person": "Mari Salajane"}))
        cook = ok(c.post("/api/v1/admin/staff", json={"display_name": "Kokk", "pin": "6284", "roles": [{"role": "kitchen", "location_id": here}]}))["id"]
        regs = [x["id"] for x in ok(c.get("/api/v1/admin/registers"))]
        ok(c.put(f"/api/v1/admin/staff/{cook}/registers", json={"register_ids": regs}))
    return auth_server


def test_the_cook_signs_in_and_sees_todays_event_without_a_press(browser, confirmed):
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True)
    p = ctx.new_page()
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.goto(f"{confirmed.base}/one/")
    p.fill("#enroll-code", confirmed.enroll_code())
    p.click("#enroll-submit")
    login(p, "Kokk", "6284")
    near = p.locator("#kds-events .kds-event")
    expect(near).to_have_count(1)                              # the other place's event is not the cook's
    expect(near).to_contain_text("Täna")
    expect(near).to_contain_text("Kase pidu · 80 külalist")
    near.click()                                               # first press: what is made
    soup = p.locator("[data-event='Kase pidu'] .dish-order")
    expect(soup).to_contain_text("Päevasupp")
    soup.click()                                               # second press: how it is made, for this many
    expect(p.locator("#dish-times")).to_have_text("80 portsjonit")
    for word in ("Salajane", "Võõras"):
        expect(p.locator("body")).not_to_contain_text(word)
    assert "€" not in p.locator("body").inner_text()           # what stands on the screen: no price, no cost
    p.click("#close-modal")

    p.click("#lock-top")                                       # the next person on the same phone sees nothing of it
    expect(p.locator("#auth-title")).to_have_text("Sisselogimine")
    p.route("**/api/v1/kitchen/events", lambda route: route.abort())
    login(p, "Mart", "7351")
    p.click('[data-mode="kitchen"]')
    expect(p.locator("#kds-events")).to_contain_text("Üritusi ei saanud laadida")
    expect(p.locator("body")).not_to_contain_text("Kase pidu")
    assert errors == [], errors
    ctx.close()
