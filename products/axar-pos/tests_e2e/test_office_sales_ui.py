"""Office „Müük“: sales of a period by product, hour, person and place, read in the browser.

Two tills and two people sell, one coffee is paid back. The screen must show the same money as the
„Arved“ tab, keep only the answer to the last question, give the shown split as a file and fit a phone."""

from __future__ import annotations

import os
import re
import uuid

import httpx
import pytest
from playwright.sync_api import expect

from conftest import HEADERS
from test_inventory_ui import page  # noqa: F401 - fixture (server with the event worker)

SHOTS = os.environ.get("SHOTS")
MGR = {**HEADERS, "X-Role": "manager"}


def post(srv, path, body, who="anna", role="cashier"):
    r = httpx.post(f"{srv.base}{path}", json=body, timeout=10, headers={
        **HEADERS, "X-Cashier-ID": who, "X-Role": role, "Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code in (200, 201), r.text
    return r.json()


def sold(srv) -> dict:
    regs = srv.api("/api/v1/registers")[:2]
    assert len(regs) == 2
    first, second = srv.api("/api/v1/products")[:2]
    sales = []
    for reg, who, lines in ((regs[0], "anna", [(first, 3), (second, 1)]), (regs[1], "mart", [(second, 2)])):
        post(srv, "/api/v1/drawer/open", {"register_id": reg["id"], "opening_float_cents": 5000}, who)
        sales.append(post(srv, "/api/v1/sales/cash", {"register_id": reg["id"], "tendered_cents": 50000, "lines": [
            {"product_id": p["id"], "quantity": q} for p, q in lines]}, who))
    post(srv, f"/api/v1/sales/{sales[0]['id']}/refunds", {"register_id": regs[0]["id"], "reason": "klient tagastas",
                                                          "lines": [{"line_no": 1, "quantity": 1}]}, "juhataja", "manager")
    rep = httpx.get(f"{srv.base}/api/v1/admin/sales-report", headers=MGR, timeout=10).json()
    assert rep["totals"]["net_cents"] == 2 * first["price_cents"] + 3 * second["price_cents"]
    return {"rep": rep, "first": first, "second": second}


def euro(cents: int) -> str:
    return f"{'−' if cents < 0 else ''}{abs(cents) // 100},{abs(cents) % 100:02d} €"


def open_sales(page):
    page.goto(f"{page.srv.base}/office/")
    page.click("#office-tab-sales")
    expect(page.locator("#sales-out")).not_to_contain_text("Laadin")


def test_the_same_money_by_product_hour_person_and_place_and_in_the_invoice_tab(page, tmp_path):
    made = sold(page.srv)
    rep, first = made["rep"], made["first"]
    open_sales(page)
    net = euro(rep["totals"]["net_cents"])
    expect(page.locator('#sales-totals [data-fig="net"] dd')).to_have_text(net)
    expect(page.locator('#sales-totals [data-fig="count"] dd')).to_have_text("2")
    row = page.locator(f'#sales-table tr[data-row="{first["name"]}"]')
    expect(row.locator("td").nth(0)).to_have_text("2 tk")
    expect(row).to_contain_text("tagastatud 1 tk")
    expect(page.locator("#sales-compare")).to_contain_text("müüki polnud")

    for by, rows in (("hour", rep["by_hour"]), ("person", rep["by_person"]), ("place", rep["by_place"])):
        page.click(f"#sales-by-{by}")
        expect(page.locator(f"#sales-by-{by}")).to_have_attribute("aria-pressed", "true")
        expect(page.locator("#sales-table tbody tr")).to_have_count(len(rows))
        shown = page.locator("#sales-table tbody td:last-child").all_inner_texts()
        assert shown == [euro(r["net_cents"]) for r in rows], by

    page.click("#sales-by-person")
    with page.expect_download() as d:
        page.click("#sales-csv")
    d.value.save_as(tmp_path / "x.csv")
    text = (tmp_path / "x.csv").read_text(encoding="utf-8-sig")
    assert d.value.suggested_filename.startswith("myyk-person-")
    assert text.startswith("Inimene;") and net[:-2] in text.splitlines()[-1]

    page.click("#office-tab-invoices")                                  # the same number in another place
    figures = page.locator("#invoices-summary").inner_text()
    total, back = rep["totals"]["sales_cents"], rep["totals"]["refunds_cents"]
    assert euro(total) in figures and euro(back) in figures.replace("-", "−"), figures

    page.click("#office-tab-sales")
    page.click("#sales-yesterday")
    expect(page.locator("#sales-out")).to_contain_text("müüki pole")
    page.click("#sales-week")
    expect(page.locator('#sales-totals [data-fig="net"] dd')).to_have_text(net)


@pytest.mark.parametrize("news", [False, True, "between"])
def test_a_late_answer_does_not_replace_the_period_asked_last(page, news):
    """``news``: a sale is heard of just before the clicks, and the page rightly asks for today once more on its own.
    That happened by itself now and then (the sales above are seconds old), so requests are told apart by their day.
    ``between``: the same comes between the two answers, so the two requests are named before either is answered."""
    made = sold(page.srv)
    open_sales(page)
    today = page.input_value("#sales-from")
    held = []
    page.route(re.compile(r"/admin/sales-report"), lambda r: held.append(r))

    def one_more():
        had = len(held)
        reg = page.srv.api("/api/v1/registers")[0]
        post(page.srv, "/api/v1/sales/cash", {"register_id": reg["id"], "tendered_cents": 50000, "lines": [
            {"product_id": made["first"]["id"], "quantity": 1}]}, "anna")
        made["rep"] = httpx.get(f"{page.srv.base}/api/v1/admin/sales-report", headers=MGR, timeout=10).json()
        for _ in range(50):
            if len(held) > had:
                break
            page.wait_for_timeout(200)
        assert len(held) > had
    if news is True:
        one_more()
    before = len(held)
    page.click("#sales-yesterday")
    expect(page.locator("#sales-out")).to_contain_text("Laadin")
    page.click("#sales-today")
    page.wait_for_timeout(200)
    clicked = [f"date_from={today}&" in r.request.url for r in held[before:]]
    assert clicked[-2:] == [False, True] and clicked.count(False) == 1  # yesterday, then today
    yesterday, now = held[-2:]
    now.continue_()                                                     # today answers first
    net = page.locator('#sales-totals [data-fig="net"] dd')
    expect(net).to_have_text(euro(made["rep"]["totals"]["net_cents"]))
    shown = euro(made["rep"]["totals"]["net_cents"])
    if news == "between":
        one_more()
    with page.expect_response(re.compile(r"/admin/sales-report")):
        yesterday.continue_()                                           # yesterday comes late
    page.wait_for_timeout(200)
    expect(net).to_have_text(shown)


def test_a_failure_is_said_and_the_screen_fits_a_phone(page):
    sold(page.srv)
    page.set_viewport_size({"width": 360, "height": 740})
    open_sales(page)
    for by in ("product", "hour", "person", "place"):
        page.click(f"#sales-by-{by}")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), by
        assert page.evaluate("(e => e.scrollWidth <= e.clientWidth)(document.querySelector('.report-scroll'))"), by
    page.route(re.compile(r"/admin/sales-report"), lambda r: r.abort())
    page.click("#sales-today")
    expect(page.locator("#sales-out [role=alert]")).to_be_visible()


def test_reporting_group_view_keeps_sale_time_path_after_regrouping(page,tmp_path):
    srv=page.srv
    first=srv.api("/api/v1/products")[0]
    def group(name,parent=None):
        return post(srv,"/api/v1/catalog/groups",{"name":name,"parent_id":parent},role="manager")
    root=group("Joogid")
    leaf=group("Kuumad",root["id"])
    other=group("Teine müügirühm")
    def move(to):
        p=httpx.get(f"{srv.base}/api/v1/catalog/products/{first['id']}",headers=MGR).json()
        r=httpx.put(f"{srv.base}/api/v1/catalog/products/{first['id']}",headers=MGR,
                    json={"version":p["version"],"group_id":to})
        assert r.status_code==200,r.text
    move(leaf["id"])
    made=sold(srv)
    move(other["id"])
    r=httpx.put(f"{srv.base}/api/v1/catalog/groups/{root['id']}",headers=MGR,
                json={"name":"Muudetud joogid","active":True})
    assert r.status_code==200,r.text
    open_sales(page)
    page.click("#sales-by-group")
    row=page.locator('#sales-table tr[data-row="Joogid › Kuumad"]')
    expect(row).to_contain_text("tagastatud 1 tk")
    expect(row.locator("td").nth(0)).to_have_text("2 tk")
    expect(row.locator("td").nth(1)).to_have_text(euro(2*first["price_cents"]))
    expect(page.locator("#sales-table")).not_to_contain_text("Muudetud joogid")
    expect(page.locator("#sales-table")).not_to_contain_text("Teine müügirühm")
    with page.expect_download() as downloaded:
        page.click("#sales-csv")
    path=tmp_path/"groups.csv"; downloaded.value.save_as(path)
    content=path.read_text(encoding="utf-8-sig")
    assert "Joogid › Kuumad" in content and "Rühma ID-ahel" in content
    assert euro(made["rep"]["totals"]["net_cents"])[:-2] in content.splitlines()[-1]


def at_table(srv, table, guests, pays=True):
    """Two soups for 11,80 at a table; ``guests`` None = nobody counted."""
    soup = next(p for p in srv.api("/api/v1/products") if p["name"].startswith("Päevasupp"))
    o = post(srv, f"/api/v1/tables/{table['id']}/order", {})

    def put(path, body):
        r = httpx.put(f"{srv.base}/api/v1/orders/{o['id']}/{path}", json=body, headers=HEADERS, timeout=10)
        assert r.status_code == 200, r.text
        return r.json()
    now = put("lines", {"version": o["version"], "lines": [{"product_id": soup["id"], "quantity": 2}]})
    if guests:
        now = put("guests", {"version": now["version"], "guests": guests})
    post(srv, f"/api/v1/orders/{o['id']}/pay-cash", {"version": now["version"], "register_id": srv.api("/api/v1/registers")[0]["id"],
                                                     "tendered_cents": 5000})


@pytest.mark.parametrize("width", [1366, 390])
def test_guests_and_what_one_spent_say_how_many_tables_were_counted(page, width):
    srv = page.srv
    post(srv, "/api/v1/drawer/open", {"register_id": srv.api("/api/v1/registers")[0]["id"], "opening_float_cents": 5000})
    one, two = srv.api("/api/v1/tables")[:2]
    page.set_viewport_size({"width": width, "height": 800})
    at_table(srv, two, None)
    open_sales(page)
    expect(page.locator('#sales-totals [data-fig="net"] dd')).to_have_text("11,80 €")
    expect(page.locator('#sales-totals [data-fig="guests"]')).to_have_count(0)            # nobody counted: nothing is guessed
    at_table(srv, one, 4)
    expect(page.locator('#sales-totals [data-fig="guests"] dd')).to_have_text("4", timeout=15000)   # by itself, at most once in 5 s
    expect(page.locator('#sales-totals [data-fig="per-guest"] dd')).to_have_text("2,95 €")
    expect(page.locator("#sales-guests-some")).to_contain_text("loetud 1 lauas 2-st")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if SHOTS:
        page.screenshot(path=f"{SHOTS}/sales_guests_{width}.png")


def by_payment_on_screen(page):
    return {r.get_attribute("data-row"): r.locator("td").all_inner_texts() for r in page.locator("#sales-table tbody tr").all()}


@pytest.mark.parametrize("width", [1366, 360])
def test_sales_by_how_they_were_paid_add_up_to_the_sales(page, width, tmp_path):
    """Two soups 11,80 by card; two soups 11,80 on an invoice; one thing for cash with its cents rounded."""
    srv = page.srv
    reg = srv.api("/api/v1/registers")[0]["id"]
    post(srv, "/api/v1/drawer/open", {"register_id": reg, "opening_float_cents": 5000})
    items = srv.api("/api/v1/products")
    soup = next(p for p in items if p["name"].startswith("Päevasupp"))
    odd = next(p for p in items if p["price_cents"] % 5)
    quick = post(srv, "/api/v1/sales/cash", {"register_id": reg, "tendered_cents": 50000, "lines": [{"product_id": odd["id"], "quantity": 1}]})
    for table, method, extra in zip(srv.api("/api/v1/tables"), ("card", "transfer"), ({}, {"customer_name": "OÜ Klient"})):
        o = post(srv, f"/api/v1/tables/{table['id']}/order", {})
        r = httpx.put(f"{srv.base}/api/v1/orders/{o['id']}/lines", headers=HEADERS, timeout=10,
                      json={"version": o["version"], "lines": [{"product_id": soup["id"], "quantity": 2}]})
        assert r.status_code == 200, r.text
        post(srv, f"/api/v1/orders/{o['id']}/payments", {"method": method, "register_id": reg, "expected_total_cents": 1180,
                                                         "amount_cents": 1180, **extra})
    page.set_viewport_size({"width": width, "height": 800})
    open_sales(page)
    page.click("#sales-by-payment")
    expect(page.locator("#sales-by-payment")).to_have_attribute("aria-pressed", "true")
    off = quick["cash_due_cents"] - quick["total_cents"]
    assert off != 0
    assert by_payment_on_screen(page) == {"cash": ["1", euro(quick["cash_due_cents"])], "card": ["1", "11,80 €"],
                                          "transfer": ["1", "11,80 €"], "rounding": ["", euro(-off)]}
    expect(page.locator('#sales-table tr[data-row="transfer"]')).to_contain_text("praegu laekumata 11,80 €")
    net = euro(2360 + quick["total_cents"])
    expect(page.locator("#sales-table tfoot td").last).to_have_text(net)
    expect(page.locator('#sales-totals [data-fig="net"] dd')).to_have_text(net)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert page.evaluate("(e => e.scrollWidth <= e.clientWidth)(document.querySelector('.report-scroll'))")
    with page.expect_download() as d:
        page.click("#sales-csv")
    d.value.save_as(tmp_path / "x.csv")
    assert d.value.suggested_filename.startswith("myyk-payment-")
    assert (tmp_path / "x.csv").read_text(encoding="utf-8-sig").splitlines()[-1].endswith(f";{net[:-2]};11,80")

    post(srv, f"/api/v1/sales/{quick['id']}/refunds", {"register_id": reg, "reason": "klient tagastas",
                                                       "lines": [{"line_no": 1, "quantity": 1}]}, "juhataja", "manager")
    cash = page.locator('#sales-table tr[data-row="cash"]')                     # by itself; the chosen split stays
    expect(cash).to_contain_text(f"tagastusi 1, {euro(quick['cash_due_cents'])}", timeout=15000)
    expect(cash.locator("td").last).to_have_text("0,00 €")
    expect(page.locator('#sales-table tr[data-row="rounding"]')).to_have_count(0)
    if SHOTS:
        page.screenshot(path=f"{SHOTS}/sales_payment_{width}.png")
