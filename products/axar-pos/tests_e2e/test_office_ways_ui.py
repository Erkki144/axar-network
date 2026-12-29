"""The office opens things where a person meets them, and Back, Forward, a reload and a saved link lead where they should."""

from __future__ import annotations

import re
import time

import httpx
import pytest
from playwright.sync_api import expect

from axar_pos import auth
from test_inventory_ui import page  # noqa: F401 - fixture (server with the event worker)
from test_office_sales_ui import MGR, sold
from test_server_auth import OWNER_PW, auth_server  # noqa: F401
from test_stock_forms_ui import add_goods


def start(page, at=""):
    page.goto(f"{page.srv.base}/office/{at}")
    expect(page.locator("#office-search")).to_be_visible()


def at(page, address):
    expect(page).to_have_url(re.compile(re.escape(address) + "$"))


def tab(page, key):
    return page.locator(f"#office-tab-{key}")


def test_back_and_forward_walk_the_views_and_a_reload_stays(page):
    start(page)
    at(page, "#kontor/today")
    tab(page, "sales").click(); at(page, "#kontor/sales")
    page.click('[data-tab="invoices"]'); at(page, "#ladu/invoices")
    page.click('[data-tab="stock"]'); at(page, "#ladu/stock")
    page.click('[data-tab="stock"]')                                      # the same view again is not a new step
    page.go_back(); at(page, "#ladu/invoices")
    expect(page.locator('[data-tab="invoices"]')).to_have_attribute("aria-current", "page")
    page.go_back()
    expect(tab(page, "sales")).to_have_attribute("aria-current", "page")
    page.go_forward(); page.go_forward()
    expect(page.locator('[data-tab="stock"]')).to_have_attribute("aria-current", "page")
    page.reload()
    expect(page.locator('[data-tab="stock"]')).to_have_attribute("aria-current", "page")
    expect(page).to_have_title(re.compile("^Laoseis · "))


@pytest.mark.parametrize("wrong", ["#kontor/puudub", "#ladu/puudub", "#ladu/stock/999999", "#kontor/<b>", "#mujal/1"])
def test_an_address_that_leads_nowhere_opens_an_ordinary_view(page, wrong):
    start(page, wrong)
    expect(page.locator("#office-menu [aria-current]")).to_have_count(1)
    expect(page.locator("#office-root")).not_to_contain_text("Laadin")


def test_the_numbers_of_today_lead_to_what_they_are_made_of(page):
    srv = page.srv
    r = httpx.post(f"{srv.base}/api/v1/admin/locations", headers=MGR, json={"code": "SADAM", "name": "Sadam"}, timeout=10)
    assert r.status_code == 201, r.text
    facts = sold(srv)
    start(page)
    page.click("#today-fig-net")
    expect(page.locator("#sales-totals")).to_be_visible(); at(page, "#kontor/sales")
    page.go_back()
    first = facts["rep"]["by_place"][0]["location_id"]
    page.click(f"#today-place-{first}")
    expect(page.locator("#sales-place")).to_have_value(str(first))
    page.go_back()
    page.click("#today-fig-count")
    expect(page.locator("#invoices-from")).to_be_visible(); at(page, "#kontor/invoices")
    page.go_back()
    page.click("#today-fig-net")                                          # the place chosen a moment ago does not stay behind
    expect(page.locator("#sales-place")).to_have_value("")


def test_a_sold_product_opens_its_card_and_back_returns_to_the_sales(page):
    facts = sold(page.srv); first = facts["first"]
    start(page, "#kontor/sales")
    page.click(f"#sales-open-{first['id']}")
    expect(page.locator("#card-name")).to_have_value(first["name"]); at(page, f"#kontor/catalog/{first['id']}")
    page.fill("#card-short", "Pooleli")                                   # typed, not saved
    page.go_back()
    expect(page.locator("#sales-table")).to_be_visible()
    page.go_forward()
    expect(page.locator("#card-short")).to_have_value("Pooleli")
    page.reload()
    expect(page.locator("#card-name")).to_have_value(first["name"])


def test_a_shift_opens_the_invoices_of_its_own_till(page):
    sold(page.srv)
    start(page, "#kontor/shifts")
    expect(page.locator(".shift-invoices")).to_have_count(2)
    row = page.locator("[data-drawer]").nth(1)
    till = row.locator("strong").first.inner_text().split(" · ")[0]
    row.locator(".shift-invoices").click()
    expect(page.locator("#invoices-register option:checked")).to_contain_text(till)
    expect(page.locator("[data-sale]")).to_have_count(1)


def test_goods_open_their_card_from_every_list_and_unsaved_work_waits(page):
    start(page)
    page.click('[data-tab="invoices"]')
    add_goods(page, "Jahu", "Kartul")
    page.click('[data-tab="items"]')
    page.get_by_role("button", name="Laokaart: Jahu").click()
    expect(page.locator("#inv-body")).to_contain_text("Laokaart: Jahu"); at_jahu = page.url
    page.locator("#inv-packs summary").click()
    page.fill("#pack-name", "Kott 25 kg")
    page.go_back()
    expect(page.locator("tr[data-item]").first).to_be_visible()
    page.get_by_role("button", name="Laokaart: Kartul").click()           # another card is not covered by the unfinished one
    expect(page.locator("#inv-body")).to_contain_text("Laokaart: Kartul")
    expect(page.locator("#pack-name")).to_have_value("")
    page.go_back(); page.go_back()
    page.goto(at_jahu)
    expect(page.locator("#pack-name")).to_have_value("Kott 25 kg")


def test_a_saved_link_waits_for_the_sign_in_and_the_log_is_read_in_words(browser, auth_server):  # noqa: F811
    page = browser.new_context(viewport={"width": 1366, "height": 768}).new_page()
    page.goto(f"{auth_server.base}/office/#kontor/places")
    page.fill("#login-tenant", "demo"); page.fill("#login-user", "owner"); page.fill("#login-password", OWNER_PW)
    page.fill("#login-totp", auth.totp_at(auth_server.env["_TOTP"], int(time.time()) // 30 + 1))
    page.click("#login-submit")
    page.locator("#place-create summary").click()                         # the view of the link, not the first page
    page.locator(".place-new-name").fill("Sadam")
    page.click("#place-add")
    expect(page.locator("#office-body")).to_contain_text("Koht Sadam lisatud")
    page.click("#places-staff"); at(page, "#kontor/staff")
    page.click("#office-tab-log")
    row = page.locator('[data-event="location.created"]').first
    expect(row).to_contain_text("Koht lisatud")
    expect(row.locator(".log-info")).to_contain_text("Sadam")
    expect(row.locator(".log-info")).not_to_contain_text("{")
    row.locator("summary").click()
    expect(row.locator("code")).to_contain_text("{")
    page.click("#office-logout")                                          # the next person starts from the beginning
    expect(page.locator("#office-login-form")).to_be_visible()
    assert "#" not in page.url
