"""#32: the owner puts two places into one building and reads their sales together, on a laptop and on a phone."""

from __future__ import annotations

import uuid

import httpx
import pytest
from playwright.sync_api import expect

from test_accounting_month_ui import books, ok, signed_in  # noqa: F401  (a fixture)
from test_office_live_ui import sell
from test_server_auth import auth_server, login, open_drawer, till  # noqa: F401  (fixtures)


@pytest.mark.parametrize("width", [1366, 390])
def test_two_places_of_one_building_are_read_together(browser, books, till, width):  # noqa: F811
    login(till, "Kati", "4829")
    open_drawer(till)
    sell(till)                                                                  # one coffee, 2,50, at the first place
    first = ok(httpx.get(f"{books.base}/api/v1/admin/locations", headers=books.owner_headers))["locations"][0]
    for code, name in (("SADAM", "Sadama kohvik"), ("AED", "Aiakohvik")):
        r = httpx.post(f"{books.base}/api/v1/admin/locations", json={"code": code, "name": name},
                       headers={**books.owner_headers, "Idempotency-Key": str(uuid.uuid4())})
        assert r.status_code == 201, r.text
    p = signed_in(browser, books, "raamat", width)

    def view(words, name):
        p.fill("#office-search", words)
        p.locator("#office-search-hits").get_by_text(name, exact=True).first.click()

    def put(code, building):
        box = p.locator(f'.place-box[data-location="{code}"]')
        box.locator(".building-edit").click()
        name = box.locator(".place-building-name")
        expect(name).to_be_focused()
        name.fill(building)
        name.press("Enter")
        return p.locator(f'.place-box[data-location="{code}"] .place-building')

    view("müügikohad", "Müügikohad ja kassad")
    expect(p.locator(".place-box").first).to_contain_text("Hoonet pole määratud.")
    expect(p.locator("#building-list")).to_have_count(0)
    expect(put(first["code"], "Peamja")).to_contain_text("Hoone: Peamja")
    expect(put("SADAM", "peamja")).to_contain_text("Hoone: Peamja")
    row = p.locator('#building-list [data-building="Peamja"]')
    expect(row).to_contain_text("Sadama kohvik")
    row.locator(".building-rename").click()                                     # a typing mistake is put right once
    p.fill("#building-list .building-new-name", "Peamaja")
    p.click("#building-list .building-rename-save")
    expect(p.locator('.place-box[data-location="SADAM"]')).to_contain_text("Hoone: Peamaja")
    expect(put("AED", "Väravamaja")).to_contain_text("Hoone: Väravamaja")
    p.locator('#building-list [data-building="Väravamaja"] .building-rename').click()
    p.fill("#building-list .building-new-name", "Peamaja")
    p.click("#building-list .building-rename-save")
    expect(p.locator("#building-list")).to_contain_text("Sellise nimega hoone on juba olemas")
    p.locator("#building-list").get_by_text("Loobu").click()
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")

    view("müügiaruanded", "Müügiaruanded")
    total = p.locator('#sales-totals [data-fig="net"] dd')
    expect(total).to_have_text("2,50 €")
    p.select_option("#sales-place", label="Peamaja")
    expect(p.locator("#sales-out")).not_to_contain_text("Laadin")
    expect(total).to_have_text("2,50 €")
    p.click("#sales-by-place")
    expect(p.locator("#sales-table")).to_contain_text(first["name"])
    p.select_option("#sales-place", label="Väravamaja")
    expect(p.locator("#sales-out")).to_contain_text("müüki pole")
    p.select_option("#sales-place", label="Peamaja")
    expect(total).to_have_text("2,50 €")
    with p.expect_request(lambda r: "format=csv" in r.url) as asked:
        p.click("#sales-csv")
    assert "building_id=" in asked.value.url
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")

    view("müügiarved", "Müügiarved")                                            # the same house in the invoice log
    count = p.locator('#invoices-summary [data-fig="count"] dd')
    expect(count).to_have_text("1")
    tills = p.locator("#invoices-register option")
    everywhere = tills.count()
    p.select_option("#invoices-location", label="Väravamaja")
    expect(p.locator("#office-body")).to_contain_text("arveid pole")
    expect(tills).to_have_count(1)                                              # only „Kõik kassad“: that place has no till
    p.select_option("#invoices-location", label="Peamaja")
    expect(count).to_have_text("1")
    expect(tills).to_have_count(everywhere)                                     # every till there is stands in this house
    till_id = tills.nth(1).get_attribute("value")
    p.select_option("#invoices-register", till_id)
    expect(p.locator("#invoices-register")).to_have_value(till_id)
    expect(p.locator("#invoices-location option:checked")).to_have_text("Peamaja")
    with p.expect_request(lambda r: "/admin/sales?" in r.url and "format=csv" in r.url) as asked:
        p.click("#invoices-csv")
    assert "building_id=" in asked.value.url and "location_id=" not in asked.value.url
    p.select_option("#invoices-location", label="Väravamaja")                   # another house: the till of the first is let go
    expect(p.locator("#office-body")).to_contain_text("arveid pole")
    expect(p.locator("#invoices-register")).to_have_value("")
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")

    view("müügikohad", "Müügikohad ja kassad")
    expect(put("AED", "")).to_contain_text("Hoonet pole määratud.")
    expect(p.locator('#building-list [data-building="Väravamaja"]')).to_have_count(0)
    view("müügiarved", "Müügiarved")                                            # left on a house that is empty by now: all places again
    expect(p.locator("#invoices-location")).to_have_value("")
    expect(count).to_have_text("1")
    assert p.wrong == [], p.wrong
