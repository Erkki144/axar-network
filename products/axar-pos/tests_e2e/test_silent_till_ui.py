"""F211: a till with its own database has not been in touch since the day ended. The office says so wherever that day's sums stand."""

from __future__ import annotations

import datetime as dt
import sqlite3

import httpx
import pytest
from playwright.sync_api import expect

from test_accounting_month_ui import books, ok, signed_in  # noqa: F401  (a fixture)
from test_server_auth import auth_server  # noqa: F401  (a fixture)


@pytest.fixture
def quiet(books):  # noqa: F811
    """The till's node was in touch once; the test moves that moment to noon of the last day of last month."""
    token = ok(httpx.post(f"{books.base}/api/v1/auth/devices/enroll", json={"code": books.enroll_code()}))["device_token"]
    me = {"X-Device-Token": token}
    [device] = ok(httpx.get(f"{books.base}/api/v1/admin/devices", headers=books.owner_headers))
    books.beat = lambda: ok(httpx.post(f"{books.base}/api/v1/sync/push", headers=me, json={"device_id": device["id"], "entries": []}))
    books.beat()
    noon = dt.datetime.combine(books.end, dt.time(10)).strftime("%Y-%m-%d %H:%M:%S.%f")
    with sqlite3.connect(books.env["AXAR_POS_DATABASE_URL"].removeprefix("sqlite:///")) as c:
        assert c.execute("UPDATE devices SET created_at = ?, last_seen_at = ?", (noon, noon)).rowcount == 1
    return books


@pytest.mark.parametrize("width", [1366, 390])
def test_a_till_that_is_out_of_touch_is_named_beside_the_sums(browser, quiet, width):
    p = signed_in(browser, quiet, "raamat", width)

    def view(words, name):
        p.fill("#office-search", words)
        p.locator("#office-search-hits").get_by_text(name, exact=True).first.click()

    view("raamatupidaja", "Raamatupidaja kuu")
    month = quiet.end.isoformat()[:7]

    def named(button):
        with p.expect_download() as got:
            p.click(button)
        return got.value.suggested_filename

    row = p.locator("#month-open-silent")
    expect(row).to_contain_text("1 kassa ei ole ühendust võtnud, müügid võivad puududa")
    expect(row).to_contain_text("Kassa 1")
    assert named("#month-csv-invoices") == f"muugiarved-{month}-poolik.csv"
    expect(p.locator("#announcer")).to_contain_text("müügid võivad puududa: 1 kassa ei ole ühendust võtnud")
    assert named("#month-csv-purchases") == f"ostuarved-{month}.csv"                # purchases do not come from tills
    view("müügiaruanded", "Müügiaruanded")
    p.click("#sales-last-month")
    expect(p.locator("#sales-silent")).to_contain_text("Summad ei pruugi olla lõplikud")
    expect(p.locator("#sales-silent")).to_contain_text("Kassa 1")
    view("kassavahetused", "Kassavahetused")
    p.fill("#shift-day", quiet.end.isoformat())
    expect(p.locator(".z-review").first).to_contain_text("müügid võivad siit puududa: Kassa 1")
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")

    quiet.beat()                                               # the till is back: nothing is missing any more
    view("raamatupidaja", "Raamatupidaja kuu")
    expect(p.locator("#month-figures")).to_be_visible()
    expect(p.locator("#month-open-silent")).to_have_count(0)
    assert named("#month-csv-invoices") == f"muugiarved-{month}.csv" and named("#month-csv-vat") == f"myyk-kaibemaks-{month}.csv"
    assert p.wrong == [], p.wrong
