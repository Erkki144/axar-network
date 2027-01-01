"""The goods an event takes from the stock, taken and brought back where the event is (#415 W2). Synthetic goods and events only.

A cup of coffee is 8 g of beans (10 €/kg) and 0,1 l of milk (1 €/l). A hundred cups: 0,8 kg and 10 l, 8 € and 10 €."""
import uuid
from datetime import timedelta

import pytest
from playwright.sync_api import expect

from test_event_result_ui import cost, open_event, table
from test_inventory_ui import page  # noqa: F401
from test_people_shares_ui import C, P, fits, shop, shot  # noqa: F401

KG = 1_000_000


@pytest.fixture
def cafe(shop):  # noqa: F811
    inv = "/api/v1/inventory"
    c = shop.c
    wh = c.get(inv + "/warehouses").json()[0]
    n = uuid.uuid4().hex[:6]
    shop.item = {name: shop.post(inv + "/items", {"sku": f"{name}-{n}", "name": name, "kind": "ingredient", "uom": uom})["id"]
                 for name, uom in (("Kohvioad", "kg"), ("Piim", "l"), ("Salvrätid", "pcs"))}
    sup = shop.post(inv + "/suppliers", {"code": f"EV{n}", "name": "Sündmuse hulgi OÜ"})["id"]
    lines = [(shop.item["Kohvioad"], 5 * KG, 5000), (shop.item["Piim"], 20 * KG, 2000), (shop.item["Salvrätid"], 100 * KG, 500)]
    doc = shop.post(inv + "/documents", {"supplier_id": sup, "doc_type": "delivery_note", "doc_no": f"EV-{n}", "doc_date": str(shop.day), "warehouse_id": wh["id"],
                                         "freight_cents": 0, "matches_document_id": None,
                                         "lines": [{"item_id": i, "qty_micro": q, "net_cents": net, "vat_rate_bp": 2400} for i, q, net in lines]})["id"]
    assert c.post(f"{inv}/documents/{doc}/post").status_code == 200
    dish = next(p["id"] for p in c.get("/api/v1/products").json() if p["name"] == "Kohv")
    shop.post(inv + "/recipes", {"product_id": dish, "valid_from": "2026-01-01", "lines": [
        {"item_id": shop.item["Kohvioad"], "qty_micro": 8000}, {"item_id": shop.item["Piim"], "qty_micro": KG // 10}]})
    ident = shop.ids["Kase pulmad"]
    asked = {**c.get(f"{C}/drafts/{ident}").json()["request"], "lines": [{"product_id": dish, "count": 100, "basis": "fixed"}],
             "costs": {"labour": 0, "transport": 0, "rental": 0, "packaging": 0, "other": 0, "overhead": 0}}
    seen = shop.post(C + "/preview", asked, 200)
    shop.post(C + "/drafts", {"draft_id": ident, "expected_revision": 1, "request_key": str(uuid.uuid4()), "title": "Kase pulmad", "preview": asked, "estimate_hash": seen["estimate_hash"]})
    shop.wh = wh
    shop.shelf = lambda name: next(x["qty_micro"] for x in c.get(inv + "/stock").json() if x["item_id"] == shop.item[name] and x["warehouse_id"] == wh["id"])
    shop.take = lambda seen, *lines: shop.post(f"/api/v1/admin/catering/drafts/{ident}/goods", {
        "request_key": str(uuid.uuid4()), "warehouse_id": wh["id"], "seen": seen, "lines": [{"item_id": shop.item[k], "qty_micro": q} for k, q in lines]})
    return shop


def qty(page, name):  # noqa: F811
    return page.get_by_label(f"{name}: kogus", exact=True)


SIZES = pytest.mark.parametrize("w,h", [(1366, 768), (820, 1180), (390, 844)], ids=["laptop", "tablet", "phone"])


@SIZES
def test_the_plan_fills_the_form_and_what_is_left_comes_back(cafe, w, h):
    page = cafe.page  # noqa: F811
    page.set_viewport_size({"width": w, "height": h})
    open_event(page, "Kase pulmad")
    page.click("#event-goods-take")
    expect(qty(page, "Kohvioad")).to_be_focused()
    expect(qty(page, "Kohvioad")).to_have_value("800")                             # grams: nobody counts naughts
    expect(qty(page, "Piim")).to_have_value("10")
    form = page.locator(".event-goods .event-cost-form")
    expect(form).to_contain_text("Laos 5 kg · plaanis 0,8 kg")
    page.keyboard.type("1000")
    expect(form).to_contain_text("= 1 kg")
    page.keyboard.press("Enter")
    expect(qty(page, "Piim")).to_be_focused()
    page.select_option("#event-goods-more", label="Salvrätid (tk)")
    expect(qty(page, "Salvrätid")).to_be_focused()
    page.keyboard.type("x")
    page.click("#event-goods-save")
    expect(form).to_contain_text("Kirjuta kogus arvuna: Salvrätid")
    qty(page, "Salvrätid").fill("20")
    expect(form.locator("[role=alert]")).to_be_empty()
    form.scroll_into_view_if_needed()
    fits(page)
    shot(page, f"event-goods-form-{w}")
    page.keyboard.press("Enter")                                                   # the last field leads to the button; the next Enter takes
    expect(page.locator("#event-goods-save")).to_be_focused()
    page.keyboard.press("Enter")
    row = page.locator(".event-goods .event-cost-list > li")
    expect(row).to_have_count(1)
    expect(row).to_contain_text("21,00")                                           # 10 + 10 + 1 €
    assert (cafe.shelf("Kohvioad"), cafe.shelf("Piim"), cafe.shelf("Salvrätid")) == (4 * KG, 10 * KG, 80 * KG)
    assert table(page)["Kaup"] == ["18,00 €", "21,00 €"]
    page.get_by_role("button", name="Too tagasi: Kohvioad, Piim, Salvrätid").click()
    page.click("#event-goods-save")
    expect(form).to_contain_text("Kirjuta, kui palju tagasi tuli")
    qty(page, "Piim").fill("11")
    page.click("#event-goods-save")
    expect(form).to_contain_text("Tagasi ei saa tuua rohkem, kui võeti")
    qty(page, "Piim").fill("4")
    form.scroll_into_view_if_needed()
    fits(page)
    shot(page, f"event-goods-back-{w}")
    page.click("#event-goods-save")
    expect(row).to_contain_text("Piim 10 l, tagasi 4 l")
    assert table(page)["Kaup"] == ["18,00 €", "17,00 €"] and cafe.shelf("Piim") == 14 * KG
    page.locator("#catering-done").scroll_into_view_if_needed()
    fits(page)
    shot(page, f"event-goods-{w}")
    page.get_by_role("button", name="Too tagasi: Kohvioad, Piim, Salvrätid").click()
    page.click("#event-goods-all")                                                 # the party was called off
    page.click("#event-goods-save")
    expect(row).to_have_class("gone")
    assert (cafe.shelf("Kohvioad"), cafe.shelf("Piim"), cafe.shelf("Salvrätid")) == (5 * KG, 20 * KG, 100 * KG)
    expect(page.locator("#event-goods-take")).to_have_text("Võta kaup laost")


def test_a_lost_answer_takes_once_and_a_colleague_is_seen(cafe):
    page = cafe.page  # noqa: F811
    open_event(page, "Kase pulmad")
    page.click("#event-goods-take")
    form = page.locator(".event-goods .event-cost-form")
    page.route("**/goods", lambda r: (r.fetch(), r.abort()))                       # taken, but the answer was lost
    page.locator("#event-goods-save").evaluate("(b) => { b.click(); b.click(); }")
    expect(form).to_contain_text("Vastus jäi saamata")
    page.unroute("**/goods")
    cost(page, "transport", "10", "Kiirvedu, arve 1")                              # the list is drawn anew in between
    expect(page.locator(".event-goods .event-cost-list > li")).to_have_count(1)
    page.click("#event-goods-save")
    expect(form).to_have_count(0)
    assert (cafe.shelf("Kohvioad"), cafe.shelf("Piim")) == (42 * KG // 10, 10 * KG)
    page.click("#event-goods-take")                                                # the plan is taken: nothing is offered twice
    expect(qty(page, "Kohvioad")).to_have_value("")
    page.click("#event-goods-save")
    expect(form).to_contain_text("Kirjuta vähemalt ühe kauba kogus")
    qty(page, "Piim").fill("1")
    cafe.take(1, ("Kohvioad", KG))                                                 # at the same time a colleague takes a kilo
    page.click("#event-goods-save")
    expect(form).to_contain_text("Vahepeal võeti")
    expect(page.locator(".event-goods .event-cost-list > li")).to_have_count(2)
    expect(form).to_contain_text("juba võetud 1,8 kg")
    expect(qty(page, "Piim")).to_have_value("1")
    page.click("#event-goods-save")
    expect(page.locator(".event-goods .event-cost-list > li")).to_have_count(3)
    assert cafe.shelf("Piim") == 9 * KG


def test_two_people_with_the_same_plan_open_take_it_once(cafe):
    page = cafe.page  # noqa: F811
    open_event(page, "Kase pulmad")
    page.click("#event-goods-take")
    expect(qty(page, "Piim")).to_have_value("10")
    cafe.take(0, ("Kohvioad", 800_000), ("Piim", 10 * KG))
    page.click("#event-goods-save")
    expect(page.locator(".event-goods .event-cost-form")).to_contain_text("Vahepeal võeti")
    expect(qty(page, "Piim")).to_have_value("")                                    # untouched lines follow what is still to be taken
    page.click("#event-goods-save")
    expect(page.locator(".event-goods .event-cost-form")).to_contain_text("Kirjuta vähemalt ühe kauba kogus")
    assert cafe.shelf("Piim") == 10 * KG


def test_typed_goods_are_not_lost_and_earlier_goods_get_their_time(cafe):
    page = cafe.page  # noqa: F811
    open_event(page, "Kase pulmad")
    page.route("**/api/v1/inventory/stock", lambda r: r.abort())
    page.click("#event-goods-take")
    expect(page.locator(".event-goods")).to_contain_text("Laoseis jäi lugemata")
    page.unroute("**/api/v1/inventory/stock")
    page.click("#event-goods-take")
    qty(page, "Piim").fill("3")
    page.click("#catering-back")
    expect(page.locator("#catering")).to_contain_text("Lahkumiseks vajuta")
    expect(qty(page, "Piim")).to_have_value("3")
    page.fill("#catering-guests", "120")                                           # saving the event keeps the open form
    expect(page.locator("#catering-draft-save")).to_be_enabled()
    with page.expect_response(lambda r: r.url.endswith("/result")):
        page.click("#catering-draft-save")
    expect(qty(page, "Piim")).to_have_value("3")
    page.click("#event-goods-earlier")
    page.fill("#event-goods-at", str(cafe.day + timedelta(days=5)) + "T10:00")
    page.click("#event-goods-save")
    expect(page.locator(".event-goods .event-cost-form > [role=alert]")).not_to_be_empty()
    page.fill("#event-goods-at", str(cafe.day) + "T10:00")
    page.click("#event-goods-save")
    expect(page.locator(".event-goods .event-cost-list > li")).to_contain_text("10:00")
    assert cafe.shelf("Piim") == 17 * KG


def test_the_day_shows_the_goods_of_events_and_not_as_a_loss(cafe):
    page = cafe.page  # noqa: F811
    cafe.take(0, ("Piim", 10 * KG))
    today = cafe.c.get("/api/v1/admin/today").json()["business_date"]
    place = next(p for p in cafe.c.get(P + "/day-result", params={"business_date": today}).json()["places"] if p["location_id"] == cafe.x)
    assert (place["event_goods_cents"], place["stock_loss_cents"]) == (1000, 0)
    page.goto(page.srv.base + "/office/")
    page.click("#office-tab-people-costs")
    page.click("#people-nav-result")
    box = page.locator("#people-result")
    expect(box).to_contain_text("Sündmuste kaup")
    expect(box).to_contain_text("10,00")
    page.fill("#people-date", str(cafe.day))
    page.locator("#people-date").dispatch_event("change")
    expect(box).not_to_contain_text("Sündmuste kaup")
