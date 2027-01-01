"""One event from the call to the client's page: a menu, the price beside it, a saved menu for next time, an offer to print."""
import re
import os
from datetime import date, timedelta
import httpx
import pytest
from playwright.sync_api import expect
from conftest import HEADERS
from test_inventory_ui import page  # noqa:F401

MGR = {**HEADERS, "X-Role": "manager"}
P = "/api/v1/inventory"


def dish(page, name, course=None):
    page.select_option("#catering-into", course or "")
    page.fill("#catering-search", name)
    page.locator("#catering-matches button").first.click()


def new_event(page, title, guests, days=10):
    page.click("#catering-draft-new")
    page.fill("#catering-title", title)
    page.fill("#catering-day", (date.today() + timedelta(days=days)).isoformat())
    page.fill("#catering-guests", str(guests))


def start(page):
    page.goto(page.srv.base + "/office/#kontor/catering")
    page.wait_for_selector("#catering-draft-new")


def test_from_the_call_to_the_clients_page(page):
    start(page)
    expect(page.locator("#catering-events")).to_contain_text("Tulevasi sündmusi ei ole")
    new_event(page, "Kase pidu", 80)
    dish(page, "Kohv", "drinks")
    dish(page, "Päevasupp", "main")
    # The menu stands in the order of the meal, whatever was typed first.
    assert page.locator(".catering-course:visible h3").all_inner_texts() == ["Pearoad", "Joogid"]
    page.click("#catering-draft-save")                         # one press: it works the figures out itself if needed
    expect(page.locator("#catering-result")).to_contain_text("v1 salvestatud")

    page.click("#catering-menu-keep summary")
    page.fill("#catering-menu-name", "Kohv ja supp")
    page.locator("#catering-menu-save").dblclick()
    expect(page.locator("#catering-menu-said")).to_contain_text("salvestatud")
    expect(page.locator("#catering-menu-save")).to_have_text("Uuenda malli")

    # The offer is of the saved version: with changes on the screen the same press saves them first.
    page.fill("#catering-guests", "96")
    expect(page.locator("#catering-offer-open")).to_have_text("Salvesta ja tee pakkumine")
    page.click("#catering-offer-open")
    expect(page.locator("#offer-draft")).to_contain_text("96 külalist")
    page.click("#offer-save")                                  # nobody is it for yet
    expect(page.locator("#offer-msg")).to_contain_text("Kirjuta kliendi nimi")
    page.fill("#offer-client-name", "Näidis OÜ")
    page.click("#catering-offer-back")                         # one press does not lose what was typed
    expect(page.locator("#offer-msg")).to_contain_text("salvestamata")
    expect(page.locator("#offer-client-name")).to_have_value("Näidis OÜ")
    page.click("#offer-save")
    sheet = page.locator("#offer-sheet")
    expect(sheet).to_contain_text("96 külalist")
    expect(sheet).to_contain_text("806,40 €")                  # 96 × (5,90 + 2,50)
    text = sheet.inner_text().lower()
    assert not [w for w in ("kulu", "tulemus", "marginaal", "laos", "retsept", "puudu") if w in text]
    page.uncheck("#offer-line-prices")
    expect(sheet.locator("td.line-price").first).to_be_hidden()
    expect(sheet).to_contain_text("806,40 €")
    page.evaluate("() => { window.printed = 0; window.print = () => { window.printed += 1; }; }")
    page.click("#catering-offer-print")
    assert page.evaluate("window.printed") == 1
    page.emulate_media(media="print")
    expect(page.locator("#office-tab-catering")).to_be_hidden()
    expect(sheet).to_be_visible()
    page.emulate_media(media="screen")

    page.click("#catering-offer-back")
    expect(page.locator("#catering-guests")).to_have_value("96")
    page.click("#catering-back")                               # nothing was changed: no question
    row = page.locator(".catering-event", has_text="Kase pidu")
    expect(row).to_contain_text("96 külalist")
    expect(row).to_contain_text("8,40 € inimene")
    expect(row).to_contain_text("Tulemus arvutamata")          # what is missing is said in the event, not shouted in the list
    expect(row.locator(".event-ours")).to_have_attribute("title", re.compile("Puudub:"))
    expect(row).to_contain_text("Saatmata")
    expect(row).to_contain_text("-0001")
    with httpx.Client(base_url=page.srv.base, headers=MGR) as c:
        assert [m["name"] for m in c.get(P + "/catering/menus").json()] == ["Kohv ja supp"]


def test_a_menu_starts_the_next_event_and_a_changed_menu_leaves_the_event_alone(page):
    with httpx.Client(base_url=page.srv.base, headers=MGR) as c:
        ids = {p["name"]: p["id"] for p in c.get(P + "/offers").json()}
        r = c.post(P + "/catering/menus", json={"request_key": "menu-e2e-001", "expected_revision": 0, "name": "Kohvipaus",
            "lines": [{"product_id": ids["Kohv"], "count": 2, "section": "drinks"}, {"product_id": ids["Võileib"], "count": 1, "section": "welcome"}]})
        assert r.status_code == 201, r.text
        menu = r.json()
    start(page)
    page.click("#catering-menus summary")
    page.get_by_role("button", name="Alusta sündmust menüüga: Kohvipaus").click()
    expect(page.locator(".catering-line[data-product]")).to_have_count(2)
    page.fill("#catering-title", "Koolitus")
    page.fill("#catering-day", (date.today() + timedelta(days=5)).isoformat())
    page.fill("#catering-guests", "10")
    page.click("#catering-draft-save")
    expect(page.locator("#catering-result")).to_contain_text("v1 salvestatud")
    expect(page.locator("#catering-result")).to_contain_text("99,90 €")    # 10 × (2 × 2,50 + 4,99)
    with httpx.Client(base_url=page.srv.base, headers=MGR) as c:
        r = c.post(P + "/catering/menus", json={"request_key": "menu-e2e-002", "menu_id": menu["menu_id"], "expected_revision": 1,
            "name": "Kohvipaus", "lines": [{"product_id": ids["Kohv"], "count": 1, "section": "drinks"}]})
        assert r.status_code == 201, r.text
    page.click("#catering-copy")                               # another version for the same client: a new event
    expect(page.locator("#catering-title")).to_have_value("Koolitus – variant")
    page.click("#catering-draft-save")
    expect(page.locator("#catering-result")).to_contain_text("v1 salvestatud")
    page.click("#catering-back")
    expect(page.locator(".catering-event [data-open]")).to_have_count(2)
    page.locator("[data-open]", has_text="variant").click()
    expect(page.locator(".catering-line[data-product]")).to_have_count(2)
    page.click("#catering-back")
    page.click("#catering-menus summary")
    page.get_by_role("button", name="Eemalda mall: Kohvipaus").click()
    page.get_by_role("button", name="Jäta alles").click()                # a slip takes nothing away
    expect(page.get_by_role("button", name="Alusta sündmust menüüga: Kohvipaus")).to_be_visible()
    page.get_by_role("button", name="Eemalda mall: Kohvipaus").click()
    page.get_by_role("button", name="Eemalda mall", exact=True).click()
    expect(page.locator("#catering-menus summary")).to_have_text("Menüümallid (0)")


def test_somebody_else_saved_first_and_unsaved_work_is_not_lost_by_a_slip(page):
    start(page)
    new_event(page, "Ühine pidu", 20)
    dish(page, "Kohv")
    page.click("#catering-draft-save")
    expect(page.locator("#catering-result")).to_contain_text("v1 salvestatud")
    with httpx.Client(base_url=page.srv.base, headers=MGR) as c:
        d = c.get(P + "/catering/drafts").json()[0]
        d = c.get(P + f"/catering/drafts/{d['draft_id']}").json()
        ask = {**d["request"], "guests": 25}
        h = c.post(P + "/catering/preview", json=ask).json()["estimate_hash"]
        r = c.post(P + "/catering/drafts", json={"draft_id": d["draft_id"], "expected_revision": 1, "request_key": "other-person-1",
                                                 "title": d["title"], "preview": ask, "estimate_hash": h})
        assert r.status_code == 201, r.text
    page.fill("#catering-guests", "30")
    page.click("#catering-draft-save")
    expect(page.locator("#catering-msg")).to_contain_text("Keegi salvestas vahepeal versiooni v2")
    expect(page.locator("#catering-guests")).to_have_value("30")
    page.click("#catering-back")
    expect(page.locator("#catering-msg")).to_contain_text("salvestamata")
    expect(page.locator("#catering-guests")).to_have_value("30")
    page.click("#catering-back")
    expect(page.locator(".catering-event")).to_contain_text("25 külalist")


@pytest.mark.parametrize("width", [1366, 820, 390])
def test_the_list_says_for_whom_how_much_and_goes_straight_to_the_offer(page, width):
    page.set_viewport_size({"width": width, "height": 844})
    start(page)
    new_event(page, "Kase pidu väga pika nimega terve pere jaoks", 80)
    dish(page, "Kohv")
    page.click("#catering-draft-save")
    expect(page.locator("#catering-result")).to_contain_text("salvestatud")
    page.click("#catering-back")
    row = page.locator(".event-row")
    expect(row).to_contain_text("200,00 €")
    expect(row).to_contain_text("2,50 € inimene")
    row.get_by_role("button", name="Tee pakkumine").click()    # one press, not through the event
    page.fill("#offer-client-name", "Näidis OÜ")
    page.click("#offer-save")
    expect(page.locator("#offer-sheet")).to_contain_text("200,00 €")
    page.click("#catering-offer-back")                         # back to where the person came from
    expect(row).to_contain_text("Näidis OÜ · 80 külalist")
    expect(row.locator(".offer-state")).to_have_text("Saatmata")
    row.get_by_role("button", name="Ava pakkumine").click()
    expect(page.locator("#offer-sheet")).to_contain_text("Näidis OÜ")
    page.click("#catering-offer-back")
    expect(row).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    # nothing of the row stands outside it or on top of its neighbour
    boxes = row.evaluate("(r) => [...r.children].map((x) => x.getBoundingClientRect()).filter((b) => b.width).map((b) => [b.left, b.top, b.right, b.bottom])")
    edge = row.bounding_box()
    for i, a in enumerate(boxes):
        assert a[0] >= edge["x"] - 1 and a[2] <= edge["x"] + edge["width"] + 1, boxes
        assert not [b for b in boxes[i + 1:] if a[0] < b[2] - 1 and b[0] < a[2] - 1 and a[1] < b[3] - 1 and b[1] < a[3] - 1], boxes


@pytest.mark.parametrize("width", [1366, 820, 390], ids=["laptop", "tablet", "phone"])
def test_the_saved_menus_say_what_is_in_them(page, width):
    page.set_viewport_size({"width": width, "height": 900})
    with httpx.Client(base_url=page.srv.base, headers=MGR) as c:
        goods = c.get(P + "/offers").json()
        ids = {p["name"]: p["id"] for p in goods}
        long = [p["id"] for p in goods if p["name"] not in ("Kohv", "Tee")][:7]
        assert len(long) == 7
        for key, name, lines in (("one", "Kohvipaus", [ids["Kohv"], ids["Tee"]]), ("two", "Suur rootsi laud", long)):
            r = c.post(P + "/catering/menus", json={"request_key": f"menu-list-{key}", "expected_revision": 0, "name": name,
                                                    "lines": [{"product_id": i, "count": 1, "section": "main"} for i in lines]})
            assert r.status_code == 201, r.text
    start(page)
    page.click("#catering-menus summary")
    rows = page.locator(".saved-menu")
    expect(rows).to_have_count(2)
    expect(rows.nth(0)).to_contain_text("Kohv · Tee")
    expect(rows.nth(1)).to_contain_text("ja veel 1")
    rows.nth(1).scroll_into_view_if_needed()
    left = [rows.nth(n).locator("strong").bounding_box()["x"] for n in range(2)]
    assert left == [rows.nth(0).bounding_box()["x"]] * 2                  # every name starts at the same edge
    # both at one moment: the page above still grows while it loads, and the whole list moves down with it
    acts = rows.nth(0).evaluate("(r) => [...r.querySelectorAll('button')].slice(0, 2).map((b) => b.getBoundingClientRect().y)")
    assert len(acts) == 2
    assert acts[0] == acts[1]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    if os.environ.get("SHOTS"):
        page.screenshot(path=f"{os.environ['SHOTS']}/menus-{width}.png")
    # Lost on the way: it is said, the menu stays, and the same press works.
    lost = []
    page.route("**/catering/menus", lambda r: (lost.append(1), r.abort()) if r.request.method == "POST" and not lost else r.continue_())
    page.get_by_role("button", name="Eemalda mall: Kohvipaus").click()
    page.get_by_role("button", name="Eemalda mall", exact=True).click()
    expect(rows.nth(0).get_by_role("alert")).not_to_be_empty()
    page.get_by_role("button", name="Eemalda mall", exact=True).click()
    expect(page.locator("#catering-menus summary")).to_have_text("Menüümallid (1)")
    expect(rows).to_have_count(1)
    expect(rows).to_be_visible()                                          # the list stays open where the person was
