"""Filling the office set-up forms (owner 25.12): Enter goes on, a mistake is shown at its field in Estonian, and
saving one form never wipes what is typed in another. Always with two places: one alone would hide a mix-up."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from test_kitchen_routes_ui import call
from test_office_admin import office, open_office  # noqa: F401  (fixture)


@pytest.fixture
def two(office):  # noqa: F811
    p, srv = office, office.srv
    first = call(srv, "GET", "/api/v1/admin/locations")["locations"][0]["id"]
    second = call(srv, "POST", "/api/v1/admin/locations", {"code": "SADAM", "name": "Sadama kohvik"})["id"]
    for loc in (first, second):
        for name in ("Grill", "Baar"):
            call(srv, "POST", "/api/v1/admin/kitchens", {"location_id": loc, "name": name})
    open_office(p)
    p.places = (first, second)
    return p


def focused(p, selector):
    p.wait_for_function("s => document.activeElement?.matches(s)", arg=selector)


def place(p, i):
    return p.locator(f'.kitchen-place[data-location="{p.places[i]}"]')


def route(p, i, station="kitchen"):
    return place(p, i).locator(f'tr[data-register="default"] select[data-station="{station}"]')


def test_saving_one_place_keeps_the_unsaved_routes_and_timer_of_the_other(two):
    p = two
    p.click("#office-tab-kitchens")
    mark = place(p, 1).locator(".kitchen-routes .unsaved-mark")
    expect(mark).to_be_hidden()
    route(p, 1).select_option(label="Grill")
    expect(mark).to_be_visible()
    place(p, 1).locator(".timer-warn").fill("5")
    route(p, 0).select_option(label="Baar")
    place(p, 0).locator(".route-save").click()
    expect(place(p, 0)).to_contain_text("Marsruudid salvestatud")
    expect(place(p, 0).locator(".kitchen-routes .unsaved-mark")).to_be_hidden()
    expect(route(p, 0).locator("option:checked")).to_have_text("Baar")
    expect(route(p, 1).locator("option:checked")).to_have_text("Grill")                    # it used to jump back
    expect(place(p, 1).locator(".timer-warn")).to_have_value("5")
    expect(mark).to_be_visible()
    p.click("#office-tab-devices")                                                         # and another tab in between
    p.click("#office-tab-kitchens")
    expect(route(p, 1).locator("option:checked")).to_have_text("Grill")
    place(p, 1).locator(".route-save").click()
    expect(place(p, 1)).to_contain_text("Marsruudid salvestatud")
    expect(place(p, 1).locator(".timer-warn")).to_have_value("5")                          # a form of its own
    place(p, 1).locator(".timer-late").fill("4")
    place(p, 1).locator(".timer-late").press("Enter")
    expect(place(p, 1)).to_contain_text("väiksem kui punane")
    place(p, 1).locator(".timer-late").fill("9")
    place(p, 1).locator(".timer-late").press("Enter")
    expect(place(p, 1)).to_contain_text("Taimer salvestatud: kollane 5 min, punane 9 min.")
    data = call(p.srv, "GET", "/api/v1/admin/kitchens")
    name = {k["id"]: k["name"] for k in data["kitchens"]}
    assert sorted((p.places.index(r["location_id"]), r["station"], name[r["kitchen_id"]]) for r in data["routes"]) == [
        (0, "kitchen", "Baar"), (1, "kitchen", "Grill")]
    assert {t["location_id"]: (t["warn_min"], t["late_min"]) for t in data["timers"]}[p.places[1]] == (5, 9)
    # what is saved is the new starting point: going back to the old value is a change again
    route(p, 1).select_option("")
    expect(mark).to_be_visible()


def test_a_kitchen_is_added_and_renamed_with_the_keyboard(two):
    p = two
    p.click("#office-tab-kitchens")
    box = place(p, 1)
    box.locator(".kitchen-create summary").click()
    box.locator(".kitchen-new-name").fill("Grill")
    box.locator(".kitchen-new-name").press("Enter")
    focused(p, ".kitchen-new-printer")                                                     # the empty field first
    box.locator(".kitchen-new-printer").press("Enter")
    expect(box).to_contain_text("Sellise nimega köök on siin kohas juba olemas.")
    focused(p, ".kitchen-new-name")
    expect(box.locator(".kitchen-new-name")).to_have_attribute("aria-invalid", "true")
    box.locator(".kitchen-new-name").fill("Jäätis")
    expect(box.locator(".kitchen-new-name")).not_to_have_attribute("aria-invalid", "true")
    box.locator('[data-kitchen="Baar"] .kitchen-edit').click()                             # look at another one meanwhile
    focused(p, ".kitchen-edit-name")
    expect(box.locator(".kitchen-new-name")).to_have_value("Jäätis")
    expect(box.locator(".kitchen-new-name")).to_be_visible()                               # the form stays open
    box.locator(".kitchen-edit-name").fill("Suur baar")
    box.locator(".kitchen-edit-printer").fill("P2")
    box.locator(".kitchen-edit-printer").press("Enter")
    expect(box.locator('[data-kitchen="Suur baar"]')).to_contain_text("Printer: P2")
    box.locator(".kitchen-new-printer").fill("P3")
    box.locator(".kitchen-new-printer").press("Enter")
    expect(box.locator('[data-kitchen="Jäätis"]')).to_contain_text("Printer: P3")
    expect(place(p, 0).locator('[data-kitchen="Jäätis"]')).to_have_count(0)


def test_tills_are_added_with_enter_and_the_code_is_marked_when_taken(two):
    p = two
    p.click("#office-tab-places")
    box = p.locator('.place-box[data-location="SADAM"]')
    box.locator(".register-create summary").click()
    code, name = box.locator(".register-new-code"), box.locator(".register-new-name")
    code.fill("KASSA1")                                                                    # the first place's till
    code.press("Enter")
    focused(p, ".register-new-name")
    name.fill("Sadama kassa")
    p.locator(".place-edit").first.click()
    focused(p, ".place-edit-name")
    p.locator(".place-edit-name").fill("Kesklinna kohvik")
    expect(name).to_have_value("Sadama kassa")
    name.press("Enter")
    expect(box).to_contain_text("Kassa koodiga KASSA1 on juba olemas")
    focused(p, ".register-new-code")
    code.fill("S1")
    code.press("Enter")                                                                    # the name stands already: save
    expect(box.locator('[data-register="S1"]')).to_contain_text("Sadama kassa")
    expect(p.locator(".place-edit-name")).to_have_value("Kesklinna kohvik")                # the other form waited
    expect(box.locator(".register-new-code")).to_have_value("SADAMK1")                     # the next free code stands ready
    p.locator(".place-edit-name").press("Enter")
    expect(p.locator(".place-name").filter(has_text="Kesklinna kohvik")).to_be_visible()


def test_a_row_of_tables_is_added_without_the_mouse(two):
    p = two
    p.click("#office-tab-tables")
    room = p.locator(f'.floor-place[data-location="{p.places[1]}"]')
    room.locator('.floor-cell.empty[data-row="2"][data-col="1"]').click()
    assert p.evaluate("document.activeElement.className") == "table-new-name"              # at once: nothing typed is lost
    for name, seats in (("Rõdu 1", "4"), ("Rõdu 2", "2")):
        focused(p, ".table-new-name")
        p.keyboard.type(name)
        p.keyboard.press("Enter")
        focused(p, ".table-new-seats")
        p.keyboard.type(seats)
        p.keyboard.press("Enter")
        expect(room.locator(".floor-cell.table", has_text=name)).to_contain_text(f"{name} · {seats}")
        expect(room.locator(".table-new-name")).to_have_value("")
    p.keyboard.type("Rõdu 3")
    room.locator('.floor-cell.empty[data-row="1"][data-col="1"]').click()                  # another square, the same name
    expect(room.locator(".table-new-name")).to_have_value("Rõdu 3")
    room.locator(".table-new-seats").fill("99")
    room.locator(".table-new-seats").press("Enter")
    expect(room).to_contain_text("Kohti on 1–50")
    focused(p, ".table-new-seats")
    room.locator(".table-new-seats").fill("")
    room.locator(".table-new-code").fill("L01")                                            # a table of the first place
    room.locator(".table-new-code").press("Enter")
    expect(room).to_contain_text("Sellise koodiga laud on juba olemas")
    focused(p, ".table-new-code")
    room.locator(".table-new-code").fill("")
    room.locator(".table-add").click()
    expect(room.locator(".floor-cell.table", has_text="Rõdu 3")).to_be_visible()
    got = {t["name"]: (t["location_id"], t["map_row"], t["map_col"], t["seats"]) for t in call(p.srv, "GET", "/api/v1/admin/tables")}
    b = p.places[1]
    assert {k: v for k, v in got.items() if k.startswith("Rõdu")} == {
        "Rõdu 1": (b, 2, 1, 4), "Rõdu 2": (b, 2, 2, 2), "Rõdu 3": (b, 1, 1, None)}


def test_the_till_settings_wait_and_lead_to_the_wrong_field(two):
    p = two
    p.click("#office-tab-settings")
    p.fill("#offline-limit", "48")
    p.fill("#discount-free-pct", "120")
    p.click("#office-tab-kitchens")
    p.click("#office-tab-settings")
    expect(p.locator("#offline-limit")).to_have_value("48")
    expect(p.locator(".unsaved-mark")).to_be_visible()
    p.press("#offline-limit", "Enter")
    expect(p.locator("#settings-msg")).to_contain_text("Soodustuse piir")
    focused(p, "#discount-free-pct")
    p.fill("#discount-free-pct", "15")
    p.press("#discount-free-pct", "Enter")
    expect(p.locator("#settings-msg")).to_contain_text(re.compile("Salvestatud: 48 h.*15 %"))
    expect(p.locator(".unsaved-mark")).to_be_hidden()
    s = call(p.srv, "GET", "/api/v1/admin/pos-settings")
    assert (s["offline_limit_hours"], s["discount_free_pct"]) == (48, 15)
