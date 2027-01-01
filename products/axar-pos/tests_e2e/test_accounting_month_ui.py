"""The accountant's month with real sign-in (#415): two presses to the month that is over, what is open, the VAT, the files."""

from __future__ import annotations

import datetime as dt
import os
import time

import httpx
import pytest
from playwright.sync_api import expect

from axar_pos import auth
from test_server_auth import auth_server  # noqa: F401  (a fixture)

PW = "salasona-1234-abcd"                                      # synthetic, for this test server only
NAMES = ["Jaanuar", "Veebruar", "Märts", "Aprill", "Mai", "Juuni", "Juuli", "August", "September", "Oktoober", "November", "Detsember"]


def ok(r):
    assert r.status_code in (200, 201), r.text
    return r.json()


@pytest.fixture
def books(auth_server):  # noqa: F811
    """Last month: an invoice with two rates and freight, a delivery note without its invoice, and an invoice still a draft."""
    with httpx.Client(base_url=auth_server.base, headers=auth_server.owner_headers) as c:
        here = ok(c.get("/api/v1/admin/locations"))["locations"][0]["id"]
        end = dt.date.fromisoformat(ok(c.get("/api/v1/admin/today"))["business_date"]).replace(day=1) - dt.timedelta(days=1)
        wh = ok(c.post("/api/v1/inventory/warehouses", json={"location_id": here, "code": "KUU", "name": "Kuu ladu", "is_default": False}))["id"]
        sup = ok(c.post("/api/v1/inventory/suppliers", json={"code": "TALU", "name": "Metsaääre Talu ja Aiandusühistu OÜ"}))["id"]
        goods = [ok(c.post("/api/v1/inventory/items", json={"sku": f"KUU-{n}", "name": n, "kind": "ingredient", "uom": "kg"}))["id"] for n in ("Kartul", "Piim")]

        def paper(kind, no, nets, post=True, freight=0):
            d = ok(c.post("/api/v1/inventory/documents", json={"supplier_id": sup, "doc_type": kind, "doc_no": no, "doc_date": end.isoformat(),
                "warehouse_id": wh, "freight_cents": freight, "lines": [{"item_id": g, "qty_micro": 1_000_000, "net_cents": n, "vat_rate_bp": bp}
                                                                       for g, (n, bp) in zip(goods, nets)]}))["id"]
            if post:
                ok(c.post(f"/api/v1/inventory/documents/{d}/post"))
        paper("invoice", "A-100", [(123_456, 2400), (50_000, 900)], freight=1_500)
        paper("delivery_note", "SL-7", [(10_000, 2400)])
        paper("invoice", "A-101", [(20_000, 2400)], post=False)
        auth_server.end, auth_server.secret = end, {}
        for login, place in (("raamat", None), ("koht", here)):
            who = ok(c.post("/api/v1/admin/staff", json={"display_name": login, "roles": [{"role": "manager", "location_id": place}]}))["id"]
            auth_server.secret[login] = ok(c.put(f"/api/v1/admin/staff/{who}/credentials", json={"login": login, "password": PW}))["totp_secret"]
    return auth_server


def signed_in(browser, srv, who, width):
    p = browser.new_context(viewport={"width": width, "height": 900}).new_page()
    p.wrong = []
    p.on("pageerror", lambda e: p.wrong.append(str(e)))
    p.goto(f"{srv.base}/office/")
    for f, v in (("tenant", "demo"), ("user", who), ("password", PW), ("totp", auth.totp_at(srv.secret[who], int(time.time()) // 30))):
        p.fill(f"#login-{f}", v)
    p.click("#login-submit")
    expect(p.locator("#today-figures")).to_be_visible()
    return p


@pytest.mark.parametrize("width", [1366, 820, 390])
def test_the_month_that_is_over_opens_with_what_is_open_then_the_vat_then_the_files(browser, books, width):
    p = signed_in(browser, books, "raamat", width)
    p.fill("#office-search", "käibemaks")                      # found by what it is for
    expect(p.locator("#office-search-hits")).to_contain_text("Raamatupidaja kuu")
    p.locator("#office-search-hits").get_by_text("Raamatupidaja kuu").click()
    end = books.end
    expect(p.locator("#month-name")).to_have_text(f"{NAMES[end.month - 1]} {end.year}")
    left = p.locator("#month-open")
    expect(left).to_contain_text("1 ostudokument on kinnitamata")
    expect(left).to_contain_text("1 saatelehel pole veel arvet")
    figures = p.locator("#month-figures")
    expect(figures).to_contain_text("341,29 €")                # 1234,56 at 24 % = 296,29; 500 at 9 % = 45
    expect(figures).to_contain_text("Vahe teadaoleva järgi")
    expect(p.locator("#month-unknown")).to_contain_text("15,00 €")
    total = p.locator("#month-purchases tfoot")
    expect(p.locator("#month-purchases tbody")).to_contain_text("Määr teadmata")
    expect(total).to_contain_text("1749,56 €")                # the rows add up to the papers
    p.click("#month-papers summary")
    row = p.locator("#month-paper-list tbody tr")
    expect(row).to_have_count(1)
    expect(row).to_contain_text("vaata arvelt")
    assert p.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
    if os.environ.get("SHOTS"):
        p.wait_for_timeout(300)
        p.screenshot(path=f"{os.environ['SHOTS']}/kuu-{width}.png", full_page=True)
    for kind, name, holds in (("purchases", "ostuarved", "A-100"), ("invoices", "muugiarved", "€"), ("vat", "myyk-kaibemaks", "KOKKU")):
        with p.expect_download() as got:
            p.click(f"#month-csv-{kind}")
        assert got.value.suggested_filename == f"{name}-{end.isoformat()[:7]}.csv"
        with open(got.value.path(), encoding="utf-8-sig") as f:
            assert holds in f.read()
    p.click("#month-open-drafts")                              # from the line to where it is settled
    expect(p.locator("tr", has_text="A-101").first).to_be_visible()
    assert p.wrong == [], p.wrong


def test_the_months_are_walked_with_the_keyboard_and_a_lost_answer_is_said(browser, books):
    p = signed_in(browser, books, "raamat", 1366)
    p.click("#office-search")
    p.fill("#office-search", "raamatupidaja")
    p.locator("#office-search-hits").get_by_text("Raamatupidaja kuu").click()
    expect(p.locator("#month-figures")).to_be_visible()
    p.focus("#month-next")
    p.keyboard.press("Enter")
    expect(p.locator("#month-open")).to_contain_text("Kuu on pooleli")
    expect(p.locator("#month-next")).to_be_disabled()          # what has not begun is not offered
    p.route("**/accounting-month*", lambda r: r.abort())
    p.focus("#month-before")
    p.keyboard.press("Enter")
    expect(p.locator("#month-again")).to_be_visible()
    expect(p.locator("#month-before")).to_be_focused()
    expect(p.locator("#month-figures")).to_have_count(0)       # no old month under a new name
    p.unroute("**/accounting-month*")
    p.click("#month-again")
    expect(p.locator("#month-figures")).to_contain_text("341,29 €")
    assert p.wrong == [], p.wrong


def test_a_slow_answer_of_another_month_never_lands_under_this_one(browser, books):
    p = signed_in(browser, books, "raamat", 1366)
    p.fill("#office-search", "raamatupidaja")
    p.locator("#office-search-hits").get_by_text("Raamatupidaja kuu").click()
    expect(p.locator("#month-figures")).to_contain_text("341,29 €")
    held = []
    before = (books.end.replace(day=1) - dt.timedelta(days=1)).isoformat()[:7]
    p.route(f"**/accounting-month?month={before}", lambda r: held.append(r))
    p.click("#month-before")
    p.wait_for_timeout(200)
    p.click("#month-next")
    expect(p.locator("#month-figures")).to_contain_text("341,29 €")
    assert len(held) == 1
    held[0].continue_()
    p.wait_for_timeout(500)
    expect(p.locator("#month-figures")).to_contain_text("341,29 €")
    expect(p.locator("#month-name")).to_contain_text(NAMES[books.end.month - 1])


def test_the_manager_of_one_place_is_not_offered_it(browser, books):
    p = signed_in(browser, books, "koht", 1366)
    expect(p.locator("#office-menu")).to_contain_text("Müük ja finantsid")
    expect(p.locator("#office-tab-month")).to_have_count(0)
    p.goto(f"{books.base}/office/#kontor/month")
    expect(p.locator("body")).not_to_contain_text("Laoostude käibemaks")
