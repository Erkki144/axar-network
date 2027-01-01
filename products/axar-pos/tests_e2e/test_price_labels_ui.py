"""Price labels (T12): whose labels, how big, and only the labels on paper."""
import os

import pytest
from playwright.sync_api import expect
from test_office_margins_ui import api, approve

SIZES = {"phone": (390, 844), "tablet": (820, 1180), "laptop": (1366, 768), "computer": (1440, 900)}


@pytest.fixture
def p(browser, server):  # noqa: F811
    context = browser.new_context(viewport={"width": 1366, "height": 768}, locale="et-EE")
    page = context.new_page()
    page.goto(server.base + "/office/#kontor/labels")
    page.wait_for_selector("#label-sheet")
    page.srv = server
    yield page
    context.close()


def shot(page, name):
    if os.environ.get("SHOTS"):
        page.screenshot(path=f"{os.environ['SHOTS']}/{name}.png", full_page=True)


def test_every_product_of_the_till_gets_its_label_with_the_same_price(p):
    expect(p.locator("#labels-print")).to_be_disabled()                       # nothing is new: nothing is chosen
    p.click("#labels-all")
    place = api(p.srv, "GET", "/api/v1/pricing/labels")["location_id"]
    reg = next(r["id"] for loc in api(p.srv, "GET", "/api/v1/admin/locations")["locations"] if loc["id"] == place for r in loc["registers"])
    sold = {x["id"]: x for x in api(p.srv, "GET", f"/api/v1/products?register_id={reg}")
            if not (x["open_price"] or x["extra"] or x["variants"])}
    shown = p.evaluate("""[...document.querySelectorAll('.price-label')].map((x) => [Number(x.dataset.product),
        x.querySelector('.label-price').textContent])""")
    assert {k: v.replace("\xa0", " ") for k, v in shown} == {
        k: f"{x['price_cents'] // 100},{x['price_cents'] % 100:02} €" for k, x in sold.items()}
    expect(p.locator("#labels-print")).to_have_text(f"Prindi {len(sold)} silti")


def test_only_the_labels_are_on_paper_three_in_a_row(p):
    p.click("#labels-all")
    p.evaluate("""() => { window.print = () => { dispatchEvent(new Event('beforeprint')); window.title = document.title; }; }""")
    p.set_viewport_size({"width": 703, "height": 1000})                       # 186 mm
    p.emulate_media(media="print")
    p.evaluate("document.querySelector('#labels-print').click()")
    assert p.evaluate("window.title").startswith("Hinnasildid ")
    for gone in (".office-bar", "#labels-find", "#labels-print", ".label-picks", "#labels-warn"):
        expect(p.locator(gone)).to_be_hidden()
    for size, across in (("small", 3), ("middle", 2), ("large", 1)):
        p.evaluate("(v) => { const s = document.querySelector('#labels-size'); s.value = v; s.dispatchEvent(new Event('change')); }", size)
        got = p.evaluate("""() => { const all = [...document.querySelectorAll('.price-label')].map((x) => x.getBoundingClientRect());
            return { across: all.filter((r) => Math.abs(r.top - all[0].top) < 2).length, right: Math.max(...all.map((r) => r.right)),
              tall: all[0].height, out: [...document.querySelectorAll('.price-label *')].filter((x) => x.scrollWidth > x.clientWidth + 1 && x.clientWidth).length }; }""")
        assert got["across"] == across and got["right"] <= 704 and not got["out"], (size, got)
        shot(p, f"lab-paper-{size}")
    p.evaluate("dispatchEvent(new Event('afterprint'))")
    p.emulate_media(media="screen")
    expect(p.locator("#labels-print")).to_be_visible()


def test_a_search_keeps_what_was_chosen_and_unchecked_food_says_ask(p):
    p.fill("#labels-find", "latte")
    box = p.locator(".label-picks label:visible")
    expect(box).to_have_count(1)
    box.click()
    p.fill("#labels-find", "")
    expect(p.locator(".price-label")).to_have_count(1)
    expect(p.locator(".price-label")).to_contain_text("küsi teenindajalt")
    expect(p.locator("#labels-warn")).to_contain_text("ei ole kõik kontrollitud")
    p.click("text=Allergeenid sildile")
    expect(p.locator(".price-label")).not_to_contain_text("teenindajalt")
    expect(p.locator("#labels-warn")).to_have_text("")
    p.click("text=Allergeenid sildile")
    p.locator("#labels-warn .row-link").click()
    expect(p.locator("#cat-card .card-title")).to_contain_text("Latte")


def test_another_place_and_another_day_choose_their_own(p):
    new = api(p.srv, "POST", "/api/v1/admin/locations", {"code": "S2", "name": "Sadama kohvik"})["id"]
    soup = next(x["product_id"] for x in api(p.srv, "GET", "/api/v1/pricing/labels")["labels"] if x["name"] == "Päevasupp")
    api(p.srv, "POST", f"/api/v1/pricing/products/{soup}/prices", {"prices": [{"location_id": new, "price_cents": 690}]})
    approve(p.srv)
    p.reload()
    p.select_option("#labels-place", str(new))
    expect(p.locator("#labels-print")).to_have_text("Prindi 1 silt")                 # the one that changed there
    expect(p.locator(".price-label .label-price")).to_have_text("6,90 €")
    expect(p.locator(".label-picks")).to_contain_text("enne 5,90 €")
    day = p.evaluate("(() => { const d = new Date(Date.now() + 3 * 864e5); return d.toISOString().slice(0, 10); })()")
    p.fill("#labels-day", day)
    p.locator("#labels-day").dispatch_event("change")
    expect(p.locator("#labels")).to_contain_text("Ära pane neid välja varem")


@pytest.mark.parametrize("screen", SIZES)
def test_it_fits_every_screen(p, screen):
    p.set_viewport_size(dict(zip(("width", "height"), SIZES[screen])))
    p.click("#labels-all")
    for size in ("small", "middle", "large"):
        p.select_option("#labels-size", size)
        assert p.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0, size
        small = p.evaluate("""[...document.querySelectorAll('#labels :is(button:not(.row-link), select, input[type=date], label.cat-check)')]
            .filter((x) => x.checkVisibility() && x.getBoundingClientRect().height < 44).map((x) => x.id || x.textContent)""")
        assert screen in ("laptop", "computer") or not small, (size, small[:4])        # a mouse needs less than a finger
    p.select_option("#labels-size", "small")
    shot(p, f"lab-{screen}")


def test_after_a_price_is_approved_its_label_is_one_press_away(p):
    soup = next(x["product_id"] for x in api(p.srv, "GET", "/api/v1/pricing/labels")["labels"] if x["name"] == "Päevasupp")
    api(p.srv, "POST", f"/api/v1/pricing/products/{soup}/prices", {"prices": [{"price_cents": 650}]}, who="teine")
    p.goto(p.srv.base + "/office/#kontor/catalog")
    p.locator("#cat-pending .cat-approve").click()
    p.click("#cat-to-labels")
    expect(p.locator("#labels-print")).to_have_text("Prindi 1 silt")
    expect(p.locator(".price-label .label-price")).to_have_text("6,50 €")
    expect(p.locator(".label-picks")).to_contain_text("enne 5,90 €")
    p.locator(".label-picks label", has_text="Päevasupp").click()                   # not this one
    p.click("#office-tab-catalog")
    p.click("#office-tab-labels")
    expect(p.locator("#labels-print")).to_have_text("Prindi 0 silti")               # and it is not chosen again
