"""One event from the call to the client's page: a menu, the price beside it, a saved menu for next time, an offer to print."""
from datetime import date, timedelta
import httpx
from playwright.sync_api import expect
from conftest import HEADERS
from test_inventory_ui import page  # noqa:F401

MGR = {**HEADERS, "X-Role": "manager"}
P = "/api/v1/inventory"


def dish(page, name, course=None):
    if course:
        page.locator(f'#catering-picker [data-key="{course}"]').click()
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

    # The offer is of the saved version: with changes on the screen it is not opened.
    page.fill("#catering-guests", "96")
    page.click("#catering-offer-open")
    expect(page.locator("#catering-msg")).to_contain_text("Salvesta enne")
    page.click("#catering-draft-save")
    expect(page.locator("#catering-result")).to_contain_text("v2 salvestatud")
    page.click("#catering-offer-open")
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
    expect(row).to_contain_text("Puudub:")
    expect(row).to_contain_text("-0001 · Saatmata")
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
    page.get_by_role("button", name="Uus sündmus selle menüüga").click()
    expect(page.locator(".catering-line[data-product]")).to_have_count(2)
    page.fill("#catering-title", "Koolitus")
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
    page.get_by_role("button", name="Võta kasutusest").click()
    page.get_by_role("button", name="Kinnita: võta kasutusest").click()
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
