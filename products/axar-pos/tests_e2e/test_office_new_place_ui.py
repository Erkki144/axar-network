"""Button audit 13.12: a place added in "Kohad ja kassad" is usable in every office tab
BEFORE its first till exists.

Found: "Lauad", "Köögid" and "Töötajad" built their list of places from the working tills,
so a new place without tills was missing there - its tables, kitchens and staff could not be
set up in the browser. They now read the places themselves (GET /api/v1/admin/locations).

The office adds the place, then a table, a kitchen and a staff member for it; each survives a
reload and is on the server. A switched-off till is not offered for kitchen routes.
"""

from __future__ import annotations

import re

import httpx
from playwright.sync_api import expect

from conftest import Server
from test_golden_journey_ui import CODE, KEY, OWNER_PW, _office_login, _page
from test_office_admin import MANAGER, office, open_office  # noqa: F401  (fixture)


def add_place(p, code, name):
    p.click("#office-tab-places")
    p.locator("#place-create summary").click()
    p.fill("#place-create .place-new-code", code)
    p.fill("#place-create .place-new-name", name)
    p.click("#place-add")
    expect(p.locator(f'.place-box[data-location="{code}"]')).to_contain_text("Kassasid pole veel")


def get(srv, path):
    r = httpx.get(f"{srv.base}{path}", headers=MANAGER, timeout=5)
    assert r.status_code == 200, r.text
    return r.json()


def test_place_without_tills_gets_tables_and_a_kitchen_that_survive_reload(office):  # noqa: F811
    p, srv = office, office.srv
    open_office(p)
    add_place(p, "RAND", "Rannakohvik")
    loc = next(x for x in get(srv, "/api/v1/admin/locations")["locations"] if x["code"] == "RAND")
    lid = str(loc["id"])

    # Lauad: the place is on the floor map even with no till; add a table on row 1, column 1.
    p.click("#office-tab-tables")
    place = p.locator(f'.floor-place[data-location="{lid}"]')
    expect(place.locator("h3")).to_have_text("Rannakohvik")
    place.locator('.floor-cell.empty[data-row="1"][data-col="1"]').click()
    place.locator(".table-new-name").fill("Terrass 1")
    place.locator(".table-new-seats").fill("4")
    place.locator(".table-add").click()
    expect(p.locator(f'.floor-place[data-location="{lid}"] .floor-cell.table')).to_have_text("Terrass 1 · 4")

    # Köögid: add a kitchen with its printer; no till yet, so only the place default route.
    p.click("#office-tab-kitchens")
    place = p.locator(f'.kitchen-place[data-location="{lid}"]')
    place.locator(".kitchen-create summary").click()
    place.locator(".kitchen-new-name").fill("Grill")
    place.locator(".kitchen-new-printer").fill("Grilli printer")
    place.locator(".kitchen-add").click()
    place = p.locator(f'.kitchen-place[data-location="{lid}"]')
    expect(place.locator(".kitchen-list")).to_contain_text("Grill")
    expect(place.locator(".route-table tr[data-register]")).to_have_count(1)        # "Vaikimisi" only

    # Everything is on the server ...
    assert [(t["name"], t["seats"], t["map_row"], t["map_col"]) for t in get(srv, "/api/v1/admin/tables")
            if t["location_id"] == loc["id"]] == [("Terrass 1", 4, 1, 1)]
    k = get(srv, "/api/v1/admin/kitchens")["kitchens"]
    assert [(x["name"], x["printer_name"]) for x in k if x["location_id"] == loc["id"]] == [("Grill", "Grilli printer")]

    # ... and in the browser after a reload (the office reopens on the last tab).
    p.reload()
    expect(p.locator(".kitchen-place").first).to_be_visible()                     # reopens on "Köögid"
    p.click("#office-tab-tables")
    expect(p.locator(f'.floor-place[data-location="{lid}"] .floor-cell.table')).to_have_text("Terrass 1 · 4")
    p.click("#office-tab-kitchens")
    expect(p.locator(f'.kitchen-place[data-location="{lid}"] .kitchen-list')).to_contain_text("Grill")


def test_kitchen_routes_offer_only_working_tills_of_the_place(office):  # noqa: F811
    p, srv = office, office.srv
    open_office(p)
    add_place(p, "MAJAK", "Majaka baar")
    box = p.locator('.place-box[data-location="MAJAK"]')
    for code, name in (("M1", "Majaka kassa"), ("M2", "Vana kassa")):
        box.locator(".register-create summary").click()
        box.locator(".register-new-code").fill(code)
        box.locator(".register-new-name").fill(name)
        box.locator(".register-add").click()
        box = p.locator('.place-box[data-location="MAJAK"]')
        expect(box.locator(f'[data-register="{code}"]')).to_contain_text("töös")
    box.locator('[data-register="M2"] .register-toggle').click()
    expect(p.locator('[data-register="M2"]')).to_contain_text("välja lülitatud")
    lid = str(next(x for x in get(srv, "/api/v1/admin/locations")["locations"] if x["code"] == "MAJAK")["id"])

    p.click("#office-tab-kitchens")
    place = p.locator(f'.kitchen-place[data-location="{lid}"]')
    place.locator(".kitchen-create summary").click()
    place.locator(".kitchen-new-name").fill("Baar")
    place.locator(".kitchen-add").click()
    rows = p.locator(f'.kitchen-place[data-location="{lid}"] .route-table tr[data-register]')
    expect(rows).to_have_count(2)
    assert [rows.nth(i).get_attribute("data-register") for i in range(2)] == ["default", "M1"]


def test_owner_adds_a_cashier_to_a_place_that_has_no_till_yet(browser, tmp_path):
    """Real identity (a PIN needs the server key, which the demo identity cannot have)."""
    srv = Server(tmp_path, {"AXAR_POS_DEMO_IDENTITY": None, "AXAR_POS_SEED_DEMO": None,
                            "AXAR_POS_SECRET_KEY": KEY, "AXAR_POS_SETUP_CODE": CODE})
    errors: list[str] = []
    try:
        p = _page(browser, errors)
        p.goto(f"{srv.base}/")
        for sel, value in (("#setup-code", CODE), ("#setup-company", "Ranna OÜ"), ("#setup-location", "Kesklinn"),
                           ("#setup-tills", "Kassa 1"), ("#setup-owner", "Mari Kask"), ("#setup-login", "mari"),
                           ("#setup-password", OWNER_PW), ("#setup-password2", OWNER_PW)):
            p.fill(sel, value)
        p.click("#setup-submit")
        secret = p.locator("#setup-totp-secret").inner_text().replace(" ", "")
        tenant = p.locator("#setup-open-office").get_attribute("href").split("tenant=")[1]
        _office_login(p, srv.base, tenant, "mari", OWNER_PW, secret)
        add_place(p, "RAND", "Rannakohvik")

        p.click("#office-tab-staff")
        p.locator("#staff-create summary").click()
        assert p.locator("#staff-new-location option").all_inner_texts() == ["Kesklinn", "Rannakohvik", "Kõik asukohad"]
        p.fill("#staff-new-name", "Rannakassa Jaan")
        p.select_option("#staff-new-location", label="Rannakohvik")
        p.click("#staff-new-save")
        expect(p.locator("#staff-pin-value")).to_have_text(re.compile(r"^\d{4,}$"))
        row = p.locator("#staff-list li", has_text="Rannakassa Jaan")
        expect(row).to_contain_text("kassapidaja · Rannakohvik")
        expect(row.locator(".staff-info")).to_contain_text("PIN korras · Kassad: mitte ühtegi")   # no till to grant yet
        # Kesklinn's till is NOT granted to a Rannakohvik cashier (#81: explicit, place-bound).
        row.locator(".staff-edit-grants").click()
        expect(p.locator("#staff-grants")).to_contain_text("Tal pole rolli üheski kassaga asukohas.")
        assert errors == [], errors
    finally:
        srv.stop()
