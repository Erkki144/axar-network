"""Owner 09.12 ("saalikaart"): the office places tables on a grid; the till shows them there,
coloured by what is going on at the table."""

from __future__ import annotations

from playwright.sync_api import expect

from test_cashier_ui import add, open_drawer, wait_quote
from test_kitchen_routes_ui import call
from test_office_admin import office, open_office  # noqa: F401  (fixture)


def test_office_places_and_adds_tables(office):  # noqa: F811
    p, srv = office, office.srv
    open_office(p)
    p.click("#office-tab-tables")
    place = p.locator(".floor-place").first
    place.locator(".floor-chip", has_text="Laud 01").click()              # not on the map yet
    place.locator('.floor-cell.empty[data-row="1"][data-col="2"]').click()
    expect(p.locator("#office-body")).to_contain_text("Laud 01 tõstetud: rida 1, veerg 2")
    expect(p.locator('.floor-cell.table[data-row="1"][data-col="2"]')).to_contain_text("Laud 01")
    p.locator('.floor-cell.empty[data-row="2"][data-col="1"]').click()
    p.locator(".table-new-name").fill("Terrass 5"); p.locator(".table-new-seats").fill("6")     # code: the server's
    p.locator(".table-add").click()
    expect(p.locator('.floor-cell.table[data-row="2"][data-col="1"]')).to_contain_text("Terrass 5 · 6")
    p.locator('.floor-cell.table[data-row="1"][data-col="2"]').click()
    p.locator(".table-edit-seats").fill("0"); p.locator(".table-save").click()
    expect(p.locator(".floor-edit")).to_contain_text("Kohti on 1–50")       # refused before the server
    tables = {t["code"]: t for t in call(srv, "GET", "/api/v1/admin/tables")}
    assert (tables["L01"]["map_row"], tables["L01"]["map_col"], tables["L01"]["seats"]) == (1, 2, None)
    new = next(t for t in tables.values() if t["name"] == "Terrass 5")
    assert (new["map_row"], new["seats"], new["code"]) == (2, 6, f"P{new['location_id']}-1")


def test_the_till_shows_the_map_and_a_ready_table(phone, server):
    a2 = next(t["id"] for t in call(server, "GET", "/api/v1/admin/tables") if t["code"] == "L02")
    call(server, "PUT", f"/api/v1/admin/tables/{a2}", {"map_row": 1, "map_col": 2, "seats": 4})
    open_drawer(phone)
    phone.click('[data-mode="tables"]')
    card = phone.locator('#table-grid .table-card[data-table="L02"]')
    expect(card).to_contain_text("Vaba · 4 kohta")
    expect(phone.locator("#table-grid")).to_have_class("table-grid floor-map")
    card.click()
    add(phone, "Päevasupp"); wait_quote(phone)
    phone.click("#send-button")
    expect(phone.locator("#send-button")).to_contain_text("kööki saadetud")
    tk = server.api("/api/v1/kitchen/tickets")[0]
    call(server, "POST", f"/api/v1/kitchen/tickets/{tk['id']}/ready", {})
    phone.click('[data-mode="tables"]')
    expect(card).to_have_attribute("data-state", "ready", timeout=10000)
    expect(card).to_contain_text("Valmis – vii lauda")


def test_the_waiter_marks_the_food_taken_and_the_table_is_calm(phone, server):
    """F67: the button is there only while something is ready, and the map follows at once."""
    open_drawer(phone)
    phone.click('[data-mode="tables"]')
    card = phone.locator('#table-grid .table-card[data-table="L02"]')
    card.click()
    add(phone, "Päevasupp"); wait_quote(phone)
    button = phone.locator("#table-delivered-button")
    expect(button).to_be_hidden()
    phone.click("#send-button")
    expect(phone.locator("#send-button")).to_contain_text("kööki saadetud")
    expect(button).to_be_hidden()                                         # still being made
    tk = server.api("/api/v1/kitchen/tickets")[0]
    call(server, "POST", f"/api/v1/kitchen/tickets/{tk['id']}/ready", {})
    expect(button).to_have_text("Märgi toit lauda viiduks", timeout=10000)
    expect(button).to_be_visible()
    button.click()
    expect(phone.locator("#order-message")).to_contain_text("toit on lauas")
    expect(button).to_be_hidden()
    expect(card).to_have_attribute("data-state", "open")
    assert server.api("/api/v1/kitchen/tickets")[0]["status"] == "served"
