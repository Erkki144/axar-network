"""Owner 08.12: the office decides which till sends to which kitchen (and its printer).

1. The office adds kitchens with printers and sets the place's routes in the browser.
2. A kitchen screen picks "Grill": it sees only the grill's lines, finishing them leaves the
   bar's line open, and the order keeps one number.
"""

from __future__ import annotations

import httpx
from playwright.sync_api import expect

from conftest import HEADERS
from test_cross_device_orders import device  # noqa: F401  (fixture)
from test_cashier_ui import add
from test_cross_device_orders import open_table
from test_office_admin import office, open_office  # noqa: F401  (fixture)

MANAGER = {**HEADERS, "X-Role": "manager"}


def call(srv, method, path, body=None):
    r = httpx.request(method, f"{srv.base}{path}", json=body, headers=MANAGER, timeout=5)
    assert r.status_code in (200, 201), r.text
    return r.json()


def test_office_adds_kitchens_and_routes_a_place(office):  # noqa: F811
    p, srv = office, office.srv
    open_office(p)
    p.click("#office-tab-kitchens")
    place = p.locator(".kitchen-place").first
    expect(place).to_contain_text("Köökide pole veel lisatud")
    for name, printer in (("Grill", "Grilli printer"), ("Baar", "Baari printer")):
        place = p.locator(".kitchen-place").first
        place.locator(".kitchen-create summary").click()
        place.locator(".kitchen-new-name").fill(name)
        place.locator(".kitchen-new-printer").fill(printer)
        place.locator(".kitchen-add").click()
        expect(p.locator(f'.kitchen-list [data-kitchen="{name}"]')).to_contain_text(f"Printer: {printer}")
    place = p.locator(".kitchen-place").first
    place.locator('tr[data-register="default"] select[data-station="kitchen"]').select_option(label="Grill")
    place.locator('tr[data-register="default"] select[data-station="bar"]').select_option(label="Baar")
    place.locator(".route-save").click()
    expect(p.locator(".kitchen-place").first).to_contain_text("Marsruudid salvestatud")
    data = call(srv, "GET", "/api/v1/admin/kitchens")
    ids = {k["name"]: k["id"] for k in data["kitchens"]}
    assert sorted((r["register_id"], r["station"], r["kitchen_id"]) for r in data["routes"]) == \
        [(None, "bar", ids["Baar"]), (None, "kitchen", ids["Grill"])]
    # A duplicate name is refused with a visible reason, nothing new is stored.
    place = p.locator(".kitchen-place").first
    place.locator(".kitchen-create summary").click()
    place.locator(".kitchen-new-name").fill("grill")
    place.locator(".kitchen-add").click()
    expect(place.locator(".kitchen-create [role=status]")).not_to_be_empty()
    assert len(call(srv, "GET", "/api/v1/admin/kitchens")["kitchens"]) == 2


def test_grill_screen_sees_and_finishes_only_its_lines(device, server):  # noqa: F811
    loc = httpx.get(f"{server.base}/api/v1/admin/registers", headers=MANAGER).json()[0]["location"]["id"]
    grill = call(server, "POST", "/api/v1/admin/kitchens", {"location_id": loc, "name": "Grill", "printer_name": "Grill-80"})
    bar = call(server, "POST", "/api/v1/admin/kitchens", {"location_id": loc, "name": "Baar"})
    call(server, "PUT", "/api/v1/admin/kitchen-routes", {"location_id": loc, "routes": [
        {"register_id": None, "station": "kitchen", "kitchen_id": grill["id"]},
        {"register_id": None, "station": "bar", "kitchen_id": bar["id"]}]})
    waiter, kitchen = device(), device()
    kitchen.click('[data-mode="kitchen"]')
    kitchen.locator('#kds-kitchens [data-kitchen="Grill"]').click()
    expect(kitchen.locator('#kds-kitchens [data-kitchen="Grill"]')).to_have_attribute("aria-pressed", "true")
    open_table(waiter, "Terrass 01")
    add(waiter, "Päevasupp", 1)
    add(waiter, "Latte", 1)
    waiter.click("#send-button")
    expect(waiter.locator("#order-message")).to_contain_text("Köögipilet #1 saadetud")
    ticket = kitchen.locator(".ticket", has_text="Terrass 01")
    expect(ticket).to_contain_text("1 × Päevasupp", timeout=10_000)
    expect(ticket).not_to_contain_text("Latte")                      # the bar's line is not on the grill screen
    ticket.locator(".ticket-ready").click()
    expect(ticket).to_contain_text("VALMIS")
    t = httpx.get(f"{server.base}/api/v1/kitchen/tickets", headers=HEADERS).json()[0]
    assert t["status"] == "in_progress" or t["status"] == "new"      # the bar has not finished the Latte
    assert {ln["name"]: ln["ready"] for ln in t["lines"]} == {"Päevasupp": True, "Latte": False}
    # The choice survives a reload (this device is the grill screen).
    kitchen.reload()
    kitchen.click('[data-mode="kitchen"]')
    expect(kitchen.locator('#kds-kitchens [data-kitchen="Grill"]')).to_have_attribute("aria-pressed", "true")


def test_office_sets_the_kitchen_timer(office):  # noqa: F811
    """Owner 08.12: yellow / red minutes per place, set in the office; a bad pair is refused."""
    p, srv = office, office.srv
    open_office(p)
    p.click("#office-tab-kitchens")
    place = p.locator(".kitchen-place").first
    expect(place.locator(".timer-warn")).to_have_value("8")
    expect(place.locator(".timer-late")).to_have_value("15")
    place.locator(".timer-warn").fill("20")
    place.locator(".timer-late").fill("10")
    place.locator(".timer-save").click()
    expect(place.locator(".kitchen-timers [role=status]")).to_contain_text("väiksem kui punane")
    place.locator(".timer-warn").fill("6")
    place.locator(".timer-save").click()
    expect(p.locator(".kitchen-place").first).to_contain_text("kollane 6 min, punane 10 min")
    expect(p.locator(".kitchen-place").first.locator(".timer-warn")).to_have_value("6")
    assert httpx.get(f"{srv.base}/api/v1/kitchen/timers", headers=HEADERS).json()["warn_min"] == 6


def test_cook_starts_a_ticket_and_the_waiter_sees_it_in_progress(device, server):  # noqa: F811
    """Owner 08.12 ("töös"): new → TÖÖS → valmis on the kitchen screen."""
    waiter, kitchen = device(), device()
    kitchen.click('[data-mode="kitchen"]')
    open_table(waiter, "Terrass 01")
    add(waiter, "Päevasupp", 1)
    waiter.click("#send-button")
    expect(waiter.locator("#order-message")).to_contain_text("Köögipilet #1 saadetud")
    ticket = kitchen.locator(".ticket", has_text="Terrass 01")
    expect(ticket).to_have_attribute("data-status", "new", timeout=10_000)
    ticket.locator(".ticket-start").click()
    expect(ticket).to_have_attribute("data-status", "in_progress")
    expect(ticket).to_contain_text("TÖÖS")
    expect(ticket.locator(".ticket-start")).to_have_count(0)
    assert httpx.get(f"{server.base}/api/v1/kitchen/tickets", headers=HEADERS).json()[0]["status"] == "in_progress"
    ticket.locator(".ticket-ready").click()
    expect(ticket).to_contain_text("VALMIS")
    expect(ticket).not_to_contain_text("TÖÖS")
