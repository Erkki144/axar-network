"""The way back in the office (#415 N2). Who: the owner with a laptop or a phone, going from a long list to something
else and back. Ordinary work: the page stands where it was left; a combo, a discount or a group half written waits for
its record and is not lost by a press on another view, another record or a refresh; nothing wrong is said about it."""

import time

import httpx
import pytest
from playwright.sync_api import expect
from test_combos_office_ui import fill, opened, shot, waiting
from test_combos_ui import make
from test_extras_ui import dish, fits, second
from test_inventory_ui import page  # noqa: F401
from test_server_auth import OWNER_PW, auth_server  # noqa: F401

from axar_pos import auth

KEPT = "Sinu pooleli töö on alles"


def view(p, tab):
    p.evaluate(f"document.querySelector('#office-tab-{tab}').click()")


def height(p):
    return p.evaluate("Math.round(scrollY)")


def stands(p, y):
    p.wait_for_function("y => Math.abs(scrollY - y) < 3", arg=y)


def long_catalog(srv):
    for i in range(30):
        second(srv, "POST", "/api/v1/catalog/products", {"name": f"Toode {i:02d}", "base_price_cents": 100 + i})


@pytest.mark.parametrize("w,h", [(1280, 600), (390, 844)])
def test_back_brings_the_person_to_the_same_row(page, w, h):  # noqa: F811
    long_catalog(page.srv)
    page.set_viewport_size({"width": w, "height": h})
    page.goto(f"{page.srv.base}/office/#kontor/catalog")
    row = page.get_by_role("button", name="Toode 17", exact=False).first
    row.scroll_into_view_if_needed()
    page.evaluate("scrollBy(0, 60)")
    y = height(page)
    assert y > 200
    row.click()
    expect(page.locator("#cat-card")).to_be_visible()
    page.go_back()
    expect(row).to_be_visible(); stands(page, y)
    page.go_forward()
    expect(page.locator("#cat-card")).to_be_visible()
    page.go_back(); stands(page, y)
    # another view starts from its top, and Back from there is the same row again
    view(page, "invoices")
    expect(page.locator("#invoices-search")).to_be_visible(); stands(page, 0)
    page.go_back(); expect(row).to_be_visible(); stands(page, y)


def test_the_page_never_moves_under_the_hands(page):  # noqa: F811
    long_catalog(page.srv)
    page.set_viewport_size({"width": 1280, "height": 600})
    page.goto(f"{page.srv.base}/office/#kontor/catalog")
    expect(page.locator("#cat-tree")).to_be_visible()
    page.get_by_role("button", name="Toode 17", exact=False).first.scroll_into_view_if_needed()
    view(page, "invoices"); expect(page.locator("#invoices-search")).to_be_visible()
    slow = []
    page.route("**/api/v1/catalog/products*", lambda r: slow.append(r))
    page.go_back()
    page.wait_for_function("location.hash === '#kontor/catalog'")
    page.mouse.move(700, 300); page.mouse.wheel(0, 1)                        # the person has begun to do something
    page.unroute("**/api/v1/catalog/products*")
    for r in slow:
        r.continue_()
    expect(page.locator("#cat-tree")).to_be_visible(); page.wait_for_timeout(300)
    assert height(page) < 60


@pytest.mark.parametrize("w,h", [(1280, 800), (820, 1180), (390, 844)])
def test_a_combo_half_written_waits(page, w, h):  # noqa: F811
    page.set_viewport_size({"width": w, "height": h})
    opened(page, page.srv)
    fill(page)
    page.locator(".combo-days button", has_text="P").last.click()
    view(page, "today"); expect(page.locator("#today-figures")).to_be_visible()
    assert "pooleli" in page.locator("#office-menu").text_content()
    page.go_back()
    expect(page.locator("#combo-form")).to_contain_text(KEPT)
    expect(page.locator("#combo-name")).to_have_value("Lõuna"); expect(page.locator("#combo-price")).to_have_value("7,20")
    expect(page.locator("#combo-parts")).to_contain_text("Päevasupp"); expect(page.locator("#combo-parts")).to_contain_text("Kohv")
    fits(page); shot(page, f"way-back-combo-{w}")
    page.click("#combo-save")
    expect(waiting(page, "Lõuna")).to_be_visible()
    got = second(page.srv, "GET", "/api/v1/catalog/combos")
    assert [(c["waits"]["name"], c["waits"]["price_cents"], len(c["waits"]["parts"])) for c in got] == [("Lõuna", 720, 2)]
    # saved is saved: an empty form, and nothing is called unfinished
    expect(page.locator("#combo-name")).to_have_value(""); expect(page.locator(".inv-kept")).to_have_count(0)
    view(page, "today"); expect(page.locator("#today-figures")).to_be_visible()
    assert "pooleli" not in page.locator("#office-menu").text_content()


def test_each_combo_keeps_its_own_unsaved_change(page):  # noqa: F811
    for name, cents in (("Lõuna", 720), ("Paar", 710)):
        make(page.srv, name, cents, ("", ["Päevasupp"]), ("", ["Kohv"]))
    opened(page, page.srv)
    def change(name):
        page.locator("#combo-list").get_by_role("button", name=name, exact=True).click()
        expect(page.locator("#combo-form")).to_contain_text(f"Muuda: {name}")

    change("Lõuna"); page.fill("#combo-price", "6,90")
    change("Paar"); expect(page.locator("#combo-price")).to_have_value("7,10")
    page.click("#combo-cancel")
    expect(page.locator("#combo-form")).to_contain_text("Uus komplekt"); expect(page.locator("#combo-name")).to_have_value("")
    change("Lõuna")
    expect(page.locator("#combo-price")).to_have_value("6,90"); expect(page.locator("#combo-form")).to_contain_text(KEPT)
    page.get_by_role("button", name="Alusta uuesti").click()
    expect(page.locator("#combo-price")).to_have_value("7,20"); expect(page.locator(".inv-kept")).to_have_count(0)
    # changed and put back to how it was: nothing waits
    page.fill("#combo-price", "6"); page.fill("#combo-price", "7,20")
    view(page, "today"); expect(page.locator("#today-figures")).to_be_visible()
    assert "pooleli" not in page.locator("#office-menu").text_content()


def test_a_decision_and_a_refresh_leave_the_form_alone(page):  # noqa: F811
    opened(page, page.srv)
    page.fill("#combo-name", "Pooleli")
    body = {"name": "Ootab", "price_cents": 700, "parts": [{"name": "", "products": [dish(page.srv, x)["id"]]} for x in ("Päevasupp", "Kohv")]}
    second(page.srv, "POST", "/api/v1/catalog/combos", body)
    make(page.srv, "Teise oma", 700, ("", ["Võileib"]), ("", ["Kohv"]))              # approved: this is what the office is told
    news = page.locator("#office-news")
    expect(news).to_be_visible(); news.click()
    expect(page.locator("#combo-list [data-combo='Teise oma']")).to_be_visible(); expect(news).to_be_hidden()
    expect(page.locator("#combo-name")).to_have_value("Pooleli"); expect(page.locator("#combo-form")).to_contain_text(KEPT)
    waiting(page, "Ootab").get_by_role("button", name="Kinnita", exact=True).click()
    expect(page.locator("#combo-list [data-combo='Ootab']")).to_be_visible()
    expect(page.locator("#combo-name")).to_have_value("Pooleli")


def test_a_save_that_ends_while_the_person_is_elsewhere(page):  # noqa: F811
    opened(page, page.srv); fill(page)
    held = []
    page.route("**/api/v1/catalog/combos", lambda r: held.append(r) if r.request.method == "POST" else r.continue_())
    page.click("#combo-save"); expect(page.locator("#combo-save")).to_have_attribute("aria-busy", "true")
    view(page, "today"); expect(page.locator("#today-figures")).to_be_visible()
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/catalog/combos")):
        held[0].continue_()
    page.go_back()
    expect(waiting(page, "Lõuna")).to_be_visible()
    expect(page.locator("#combo-name")).to_have_value(""); expect(page.locator(".inv-kept")).to_have_count(0)
    assert len(second(page.srv, "GET", "/api/v1/catalog/combos")) == 1


@pytest.mark.parametrize("w,h", [(1280, 800), (390, 844)])
def test_a_discount_half_written_waits(page, w, h):  # noqa: F811
    page.set_viewport_size({"width": w, "height": h})
    page.goto(f"{page.srv.base}/office/#kontor/discounts")
    page.fill("#disc-name", "Tudeng"); page.fill("#disc-pct", "15"); page.select_option("#disc-what", "some")
    page.locator("#disc-scope label", has_text="Kohv").first.click()
    view(page, "today"); expect(page.locator("#today-figures")).to_be_visible(); page.go_back()
    expect(page.locator("#discount-form")).to_contain_text(KEPT)
    expect(page.locator("#disc-pct")).to_have_value("15"); expect(page.locator("#disc-scope")).to_contain_text("Valitud 1.")
    fits(page)
    page.click("#disc-save")
    expect(page.locator("#discount-list")).to_contain_text("Tudeng"); expect(page.locator(".inv-kept")).to_have_count(0)
    [d] = httpx.get(f"{page.srv.base}/api/v1/catalog/discounts", headers={"X-Tenant-ID": "demo", "X-Cashier-ID": "jaan", "X-Role": "manager"}).json()
    assert d["pct"] == 15 and not d["everything"] and len(d["product_ids"]) + len(d["group_ids"]) == 1


def test_a_group_half_written_waits_and_another_group_does_not_take_it(page):  # noqa: F811
    page.goto(f"{page.srv.base}/office/#kontor/catalog")
    page.locator("#group-new summary").click()
    page.fill("#group-name", "Suvejoogid")
    page.locator("#cat-tree button").nth(1).click()
    expect(page.locator("#group-name")).to_have_value("Suvejoogid")
    view(page, "today"); expect(page.locator("#today-figures")).to_be_visible(); page.go_back()
    expect(page.locator("#group-form")).to_contain_text(KEPT); expect(page.locator("#group-name")).to_have_value("Suvejoogid")
    page.click("#group-submit")
    expect(page.locator("#cat-tree")).to_contain_text("Suvejoogid"); expect(page.locator("#group-name")).to_have_value("")


def test_work_half_done_is_never_shown_to_the_next_person(browser, auth_server):  # noqa: F811
    b, h, pw = auth_server.base, auth_server.owner_headers, "salasona-1234-abcd"
    who = httpx.post(f"{b}/api/v1/admin/staff", headers=h, json={"display_name": "Teine", "roles": [{"role": "manager"}]}).json()["id"]
    secret = httpx.put(f"{b}/api/v1/admin/staff/{who}/credentials", headers=h, json={"login": "teine", "password": pw}).json()["totp_secret"]
    p = browser.new_context(viewport={"width": 1280, "height": 800}).new_page()

    def signs_in(name, word, code):
        for f, v in (("tenant", "demo"), ("user", name), ("password", word), ("totp", code)):
            p.fill(f"#login-{f}", v)
        p.click("#login-submit"); expect(p.locator("#office-logout")).to_be_visible()

    p.goto(f"{b}/office/#kontor/combos")
    signs_in("owner", OWNER_PW, auth.totp_at(auth_server.env["_TOTP"], int(time.time()) // 30 + 1))
    p.fill("#combo-name", "Minu saladus"); view(p, "discounts"); p.fill("#disc-name", "Minu allahindlus")
    view(p, "catalog"); p.locator("#group-new summary").click(); p.fill("#group-name", "Minu rühm")
    p.click("#office-logout"); expect(p.locator("#office-login-form")).to_be_visible()
    signs_in("teine", pw, auth.totp_at(secret, int(time.time()) // 30))
    for tab, field in (("combos", "#combo-name"), ("discounts", "#disc-name"), ("catalog", "#group-name")):
        view(p, tab); expect(p.locator(field)).to_have_value("")
        expect(p.locator(".inv-kept")).to_have_count(0)
