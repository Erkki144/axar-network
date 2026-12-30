"""Owner 30.12: a recipe is written together with pictures, also from a catering menu, and the cook sees them on the phone."""

from __future__ import annotations

import json
import os
import struct
import zlib
from datetime import date, timedelta

import httpx
from playwright.sync_api import expect

from conftest import HEADERS
from test_catering_whole_job_ui import dish, new_event, start
from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_stock_forms_ui import add_goods, tab

MGR = {**HEADERS, "X-Role": "manager"}
P = "/api/v1/inventory"


def photo(name="supp.png", w=2400, h=1800, color=(214, 120, 40)):
    def part(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    rows = zlib.compress((b"\0" + bytes(color) * w) * h)
    return {"name": name, "mimeType": "image/png", "buffer": b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + part(b"IDAT", rows) + part(b"IEND", b"")}


def no_sideways(p):
    assert p.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0


def write_soup(p):
    open_inventory(p)
    add_goods(p, "Kartul", "Sool")
    tab(p, "recipes")
    p.click(".inv-offer[data-offer='Päevasupp']")
    row = p.locator("#recipe-lines .recipe-line").first
    row.locator(".inv-item").select_option(label="Kartul (kg)")
    row.locator(".inv-qty").fill("200")


def test_written_in_the_office_seen_by_the_cook_on_a_phone(page):  # noqa: F811
    p = page
    write_soup(p)
    p.set_input_files("#dish-file", [photo(), photo("teine.png", color=(40, 120, 60))])
    expect(p.locator("#dish-msg")).to_contain_text("2 pilti salvestatud")
    expect(p.locator("#dish-pictures canvas")).to_have_count(2)
    p.fill("#dish-steps", "Koori kartulid\n\nKeeda pehmeks\nPüreesta")
    p.fill("#dish-minutes", "ruttu")
    p.click("#recipe-save")                                    # one press for both; the wrong time stops both
    expect(p.locator("#dish-msg")).to_contain_text("Aeg on täisarv minutites")
    expect(p.locator("#recipe-editor .dialog-error").first).to_contain_text("salvestamata")
    p.fill("#dish-minutes", "35")
    expect(p.locator("#dish-msg")).to_have_text("")
    p.click("#recipe-save")
    expect(p.locator("#recipe-editor")).to_contain_text("Kehtiv versioon 1")
    expect(p.locator("#dish-steps")).to_have_value("Koori kartulid\nKeeda pehmeks\nPüreesta")
    p.locator(".dish-one").nth(1).get_by_text("Esimeseks").click()
    expect(p.locator("#announcer")).to_have_text("Pilt on nüüd esimene")
    second = p.locator(".dish-one").nth(1)
    second.get_by_text("Eemalda").click()                      # asked once more: a picture is not lost by one press
    expect(p.locator(".dish-one")).to_have_count(2)
    second.get_by_text("Eemalda kindlasti").click()
    expect(p.locator(".dish-one")).to_have_count(1)

    # The waiter's order: three soups, one of them without salt.
    api, post = p.srv.base + "/api/v1", {"headers": HEADERS, "timeout": 20}
    soup = next(x["id"] for x in httpx.get(api + "/products", headers=HEADERS).json() if x["name"] == "Päevasupp")
    table = httpx.get(api + "/tables", headers=HEADERS).json()[0]["id"]
    o = httpx.post(f"{api}/tables/{table}/order", json={}, **post).json()
    r = httpx.put(f"{api}/orders/{o['id']}/lines", json={"version": o["version"], "lines": [{"product_id": soup, "quantity": 3, "note": "ilma soolata"}]}, **post)
    assert r.status_code == 200, r.text
    r = httpx.post(f"{api}/orders/{o['id']}/kitchen", json={"version": r.json()["version"]},
                   headers={**HEADERS, "Idempotency-Key": "soup-for-three"}, timeout=20)
    assert r.status_code in (200, 201), r.text

    p.set_viewport_size({"width": 390, "height": 844})
    p.goto(p.srv.base + "/one/")
    p.click('[data-mode="kitchen"]')
    p.click(".ticket-dish")
    expect(p.locator("#dialog-title")).to_have_text("Päevasupp")
    expect(p.locator("#dish-show canvas")).to_be_visible()
    size = p.evaluate("() => { const c = document.querySelector('#dish-show canvas'); return [c.width, c.height]; }")
    assert size == [1600, 1200]                                # the phone's 2400 × 1800 was made smaller before it was sent
    expect(p.locator("#dish-times")).to_have_text("3 portsjonit")
    expect(p.locator("[data-good='Kartul'] strong")).to_have_text("600 g")
    expect(p.locator(".dish-note")).to_have_text("ilma soolata")
    expect(p.locator("#dish-allergens")).to_contain_text("KONTROLLIMATA")
    expect(p.locator("#dish-steps li")).to_have_text(["Koori kartulid", "Keeda pehmeks", "Püreesta"])
    for _ in range(2):
        p.click("#dish-more")
    expect(p.locator("[data-good='Kartul'] strong")).to_have_text("1 kg")
    p.locator(".dish-step").first.click()                      # crossed off while cooking
    expect(p.locator(".dish-step").first).to_have_attribute("aria-pressed", "true")
    assert "€" not in p.locator("#modal-content").inner_text()
    no_sideways(p)
    for x in ("#dish-more", ".dish-step", "#close-modal"):
        assert p.locator(x).first.bounding_box()["height"] >= 44
    p.click("#close-modal")
    p.click("#dish-book")
    p.fill("#dish-find", "supp")
    p.click("[data-dish='Päevasupp']")
    expect(p.locator("#dish-times")).to_have_text("1 portsjon")
    p.click("#dish-back")
    expect(p.locator("#dish-find")).to_have_value("supp")


def test_a_recipe_is_written_inside_a_catering_menu_and_the_cook_gets_the_event(page):  # noqa: F811
    p = page
    open_inventory(p)
    add_goods(p, "Kartul")
    start(p)
    new_event(p, "Kase pidu", 80)
    dish(p, "Päevasupp", "main")
    p.click("#catering-draft-save")
    expect(p.locator("#catering-result")).to_contain_text("v1 salvestatud")
    p.click("[data-recipe]")
    row = p.locator("#dish-dialog .recipe-line").first
    row.locator(".inv-item").select_option(label="Kartul (kg)")
    row.locator(".inv-qty").fill("200")
    p.click("#dish-dialog-close")                              # one press does not lose what was typed
    expect(p.locator("#dish-dialog")).to_contain_text("salvestamata muudatusi")
    p.set_input_files("#dish-file", photo())
    expect(p.locator("#dish-msg")).to_contain_text("Pilt salvestatud")
    p.fill("#dish-steps", "Keeda")
    p.click("#recipe-save")
    expect(p.locator("#dish-dialog")).to_contain_text("Retsept salvestatud")
    p.click("#dish-dialog-close")
    expect(p.locator("#dish-dialog")).to_have_count(0)
    expect(p.locator("#catering-title")).to_have_value("Kase pidu")      # the menu being written is as it was
    p.click("#catering-draft-save")
    expect(p.locator("#catering-result")).to_contain_text("v2 salvestatud")

    b = p.srv.base
    d = httpx.get(b + P + "/catering/drafts?when=upcoming&q=", headers=MGR).json()[0]
    today = date.fromisoformat(httpx.get(b + P + "/catering/meta", headers=MGR).json()["today"])
    offer = httpx.post(b + P + "/catering/offers", headers=MGR, json={"request_key": "cook-event-1", "expected_revision": 0,
        "options": [{"draft_id": d["draft_id"], "revision": d["revision"]}], "client": {"name": "Salajane OÜ"}, "fees": [],
        "seller": {"name": "Demo OÜ"}, "valid_until": (today + timedelta(days=5)).isoformat(), "advance_bp": 0})
    assert offer.status_code == 201, offer.text
    r = httpx.post(b + P + f"/catering/offers/{offer.json()['offer_id']}/marks", headers=MGR, json={"revision": 1, "request_key": "cook-event-2",
        "kind": "accepted", "on_date": today.isoformat(), "draft_id": d["draft_id"], "person": "Mari"})
    assert r.status_code == 201, r.text
    p.set_viewport_size({"width": 390, "height": 844})
    p.goto(b + "/one/")
    p.click('[data-mode="kitchen"]')
    p.click("#dish-book")
    p.click("[data-event='Kase pidu'] summary")
    expect(p.locator("#dish-events")).not_to_contain_text("Salajane")
    p.click("[data-event='Kase pidu'] .dish-order")
    expect(p.locator("#dish-times")).to_have_text("80 portsjonit")
    expect(p.locator("[data-good='Kartul'] strong")).to_have_text("16 kg")
    no_sideways(p)


def test_a_recipe_is_drawn_whole_also_when_its_instructions_come_late(page):  # noqa: F811
    """The heading stood there without a single ingredient until the instructions had arrived (30.12)."""
    p = page
    write_soup(p)
    p.click("#recipe-save")
    expect(p.locator("#recipe-editor")).to_contain_text("Kehtiv versioon 1")
    p.evaluate("""() => { window.halves = 0; new MutationObserver(() => {
        const e = document.querySelector('#recipe-editor');
        if (e && e.textContent.includes('Kehtiv versioon') && !e.querySelector('.recipe-line')) window.halves += 1;
    }).observe(document.body, { childList: true, subtree: true }); }""")
    asked = []
    def late(route):
        asked.append(route.request.url)
        p.wait_for_timeout(300)
        route.continue_()
    p.route("**/dish-card*", late)
    tab(p, "items")
    tab(p, "recipes")
    expect(p.locator("#recipe-editor")).to_contain_text("Kehtiv versioon 1")
    expect(p.locator("#recipe-lines .recipe-line .inv-qty").first).to_have_value("200")
    assert asked and p.evaluate("window.halves") == 0


def _cook_events(p, first, second, later):
    """What the server says: one event today, one tomorrow, one later. Only the reading is made up here."""
    def one(number, title, day, starts, changing=False):
        return {"number": number, "title": title, "event_date": day, "starts": starts, "guests": 40, "changing": changing, "sections": []}
    return [one("P-1", "Lõunasöök", first, "12:00"), one("P-2", "Kase pidu", second, "", True), one("P-3", "Hilisem", later, "18:00")]


def test_the_kitchen_screen_itself_says_what_is_to_be_made_today_and_tomorrow(page):  # noqa: F811
    p = page
    said = {"now": "2027-03-10T10:00:00+02:00", "fail": False, "asked": 0}
    p.clock.install(time=said["now"])
    rows = _cook_events(p, "2027-03-10", "2027-03-11", "2027-03-12")

    def answer(route):
        said["asked"] += 1
        if said["fail"]:
            route.abort()
        else:
            route.fulfill(content_type="application/json", body=json.dumps(rows))
    p.route("**/api/v1/kitchen/events", lambda route: answer(route))
    p.set_viewport_size({"width": 390, "height": 844})
    p.goto(p.srv.base + "/one/")
    p.click('[data-mode="kitchen"]')
    near = p.locator("#kds-events .kds-event")
    expect(near).to_have_count(2)
    expect(near.nth(0)).to_contain_text("Täna kell 12:00")
    expect(near.nth(0)).to_contain_text("Lõunasöök · 40 külalist")
    expect(near.nth(1)).to_contain_text("Homme")
    expect(near.nth(1)).to_contain_text("Kontor muudab, küsi üle")
    no_sideways(p)
    if os.environ.get("SHOTS"):
        for name, w, h in (("telefon", 390, 844), ("tahvel", 820, 1180), ("arvuti", 1366, 768)):
            p.set_viewport_size({"width": w, "height": h})
            p.screenshot(path=f"{os.environ['SHOTS']}/kook-{name}.png")
        p.set_viewport_size({"width": 390, "height": 844})
    assert all(h >= 44 for h in near.evaluate_all("(xs) => xs.map((x) => x.getBoundingClientRect().height)"))

    near.nth(1).click()                                        # one press: this event is open, the others are not
    expect(p.locator("[data-event='Kase pidu']")).to_have_attribute("open", "")
    expect(p.locator("[data-event='Lõunasöök']")).not_to_have_attribute("open", "")
    p.click("#close-modal")

    # The connection is gone and comes back: what was read stays, and an unchanged row stays the same button.
    near.nth(0).evaluate("(x) => { x.kept = true; }")
    said["fail"], before = True, said["asked"]
    p.clock.run_for(400_000)
    p.wait_for_timeout(300)
    assert said["asked"] > before
    expect(near).to_have_count(2)
    assert near.nth(0).evaluate("(x) => x.kept === true")

    # After midnight tomorrow's event is today's.
    said["fail"] = False
    p.clock.set_system_time("2027-03-11T06:00:00+02:00")
    p.clock.run_for(400_000)
    expect(near).to_have_count(2)
    expect(near.nth(0)).to_contain_text("Täna")
    expect(near.nth(0)).to_contain_text("Kase pidu")


def test_without_events_the_kitchen_screen_is_as_it_was_and_a_failure_is_said(page):  # noqa: F811
    p = page
    p.goto(p.srv.base + "/one/")
    p.click('[data-mode="kitchen"]')
    expect(p.locator("#kds-grid")).to_be_visible()
    expect(p.locator("#kds-events")).to_be_hidden()
    p.route("**/api/v1/kitchen/events", lambda route: route.abort())
    p.reload()
    p.click('[data-mode="kitchen"]')
    expect(p.locator("#kds-events")).to_contain_text("Üritusi ei saanud laadida")
