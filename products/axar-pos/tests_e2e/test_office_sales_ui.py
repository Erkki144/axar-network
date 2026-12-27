"""Office „Müük“: sales of a period by product, hour, person and place, read in the browser.

Two tills and two people sell, one coffee is paid back. The screen must show the same money as the
„Arved“ tab, keep only the answer to the last question, give the shown split as a file and fit a phone."""

from __future__ import annotations

import os
import re
import uuid

import httpx
from playwright.sync_api import expect

from conftest import HEADERS
from test_inventory_ui import page  # noqa: F401 - fixture (server with the event worker)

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
                                                          "lines": [{"line_no": 1, "quantity": 1}]}, "juht", "manager")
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


def test_a_late_answer_does_not_replace_the_period_asked_last(page):
    made = sold(page.srv)
    open_sales(page)
    held = []
    page.route(re.compile(r"/admin/sales-report"), lambda r: held.append(r))
    page.click("#sales-yesterday")
    expect(page.locator("#sales-out")).to_contain_text("Laadin")
    page.click("#sales-today")
    page.wait_for_timeout(200)
    assert len(held) == 2
    held[1].continue_()                                                 # today answers first
    net = page.locator('#sales-totals [data-fig="net"] dd')
    expect(net).to_have_text(euro(made["rep"]["totals"]["net_cents"]))
    with page.expect_response(re.compile(r"/admin/sales-report")):
        held[0].continue_()                                             # yesterday comes late
    page.wait_for_timeout(200)
    expect(net).to_have_text(euro(made["rep"]["totals"]["net_cents"]))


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


def test_groups_profit_and_payment_methods_are_read_from_the_same_page(page):
    srv = page.srv
    made = sold(srv)
    rep = made["rep"]
    open_sales(page)
    page.click("#sales-by-group")
    shown = page.locator("#sales-table tbody td:last-child").all_inner_texts()
    assert shown == [euro(r["net_cents"]) for r in rep["by_group"]]
    page.click("#sales-by-method")
    expect(page.locator('#sales-table tr[data-row="Sularaha"] td').last).to_have_text(euro(rep["by_method"][0]["net_cents"]))
    expect(page.locator("#sales-out")).to_contain_text("ümardatud")
    # Nothing is tied to the stock here: no cost is known, and that is said, not shown as pure profit.
    page.click("#sales-by-profit")
    expect(page.locator('#sales-profit [data-fig="profit"] dd')).to_have_text(euro(0))
    expect(page.locator('#sales-profit [data-fig="uncosted"] dd')).to_have_text(euro(rep["profit"]["uncosted_net_cents"]))
    expect(page.locator(f'#sales-table tr[data-row="{made["first"]["name"]}"]')).to_contain_text("omahind puudub")
    # With a cost the same row shows it.
    row = rep["by_profit"][0]
    row.update(costed_net_cents=1000, cost_cents=300, profit_cents=700, margin_pct=70, uncosted_net_cents=0)
    rep["profit"].update(costed_net_cents=1000, cost_cents=300, profit_cents=700, margin_pct=70)
    page.route(re.compile(r"/admin/sales-report"), lambda r: r.fulfill(json=rep))
    page.click("#sales-today")
    expect(page.locator('#sales-profit [data-fig="profit"] dd')).to_have_text("7,00 € (70 %)")
    cells = page.locator(f'#sales-table tr[data-row="{row["name"]}"] td')
    expect(cells).to_have_text(["3,00 €", "7,00 €"])
    for width in (390, 1280):
        page.set_viewport_size({"width": width, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        if os.environ.get("AXAR_SHOTS"):
            page.screenshot(path=f"{os.environ['AXAR_SHOTS']}/profit-{width}.png", full_page=True)


def test_places_are_chosen_one_or_many_and_seen_together_or_side_by_side(page):
    srv = page.srv
    sold(srv)
    for code, name in (("L-A", "Aiakohvik"), ("L-R", "Rannakohvik")):
        r = httpx.post(f"{srv.base}/api/v1/admin/locations", headers=MGR, json={"code": code, "name": name}, timeout=10)
        assert r.status_code == 201, r.text
    places = {p["name"]: p["id"] for p in httpx.get(f"{srv.base}/api/v1/admin/locations", headers=MGR).json()["locations"]}
    old = next(n for n in places if n not in ("Aiakohvik", "Rannakohvik"))
    net = euro(httpx.get(f"{srv.base}/api/v1/admin/sales-report", headers=MGR).json()["totals"]["net_cents"])
    open_sales(page)
    expect(page.locator("#place-all")).to_have_attribute("aria-pressed", "true")
    page.click("#sales-separate")
    expect(page.locator("#sales-table thead th")).to_have_text(
        ["Toode", *sorted(places, key=str.lower), "Kokku"])
    foot = dict(zip(sorted(places, key=str.lower) + ["Kokku"], page.locator("#sales-table tfoot td").all_inner_texts()))
    assert foot == {"Aiakohvik": euro(0), "Rannakohvik": euro(0), old: net, "Kokku": net}
    for by in ("profit", "group", "method", "hour", "person", "place", "register"):
        page.click(f"#sales-by-{by}")
        expect(page.locator("#sales-table tbody tr").first).to_be_visible()
    page.click("#sales-by-product")
    for width in (390, 1280):                                            # the table slides, never the page
        page.set_viewport_size({"width": width, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        if os.environ.get("AXAR_SHOTS"):
            page.screenshot(path=f"{os.environ['AXAR_SHOTS']}/places-{width}.png", full_page=True)
    page.click(f"#place-{places[old]}")                            # one: nothing to set side by side
    expect(page.locator("#sales-separate")).to_have_count(0)
    expect(page.locator('#sales-totals [data-fig="net"] dd')).to_have_text(net)
    page.click(f"#place-{places['Aiakohvik']}")                    # two of the three
    expect(page.locator("#sales-table thead th")).to_have_text(["Toode", *sorted(["Aiakohvik", old], key=str.lower), "Kokku"])
    with page.expect_request(re.compile(r"format=csv")) as asked, page.expect_download():
        page.click("#sales-csv")
    assert "separate=true" in asked.value.url and asked.value.url.count("location_id=") == 2
    page.click(f"#place-{places[old]}")                            # only the one without sales
    expect(page.locator("#sales-out")).to_contain_text("müüki pole")
    page.click("#place-all")
    page.click("#sales-together")
    expect(page.locator("#sales-table thead th")).to_have_count(3)


def test_the_places_chosen_in_one_view_hold_in_the_others(page):
    srv = page.srv
    sold(srv)
    r = httpx.post(f"{srv.base}/api/v1/admin/locations", headers=MGR, json={"code": "L-A", "name": "Aiakohvik"}, timeout=10)
    assert r.status_code == 201, r.text
    new = r.json()["id"]
    old = next(p["id"] for p in httpx.get(f"{srv.base}/api/v1/admin/locations", headers=MGR).json()["locations"] if p["id"] != new)
    open_sales(page)
    page.click(f"#place-{new}")
    expect(page.locator("#sales-out")).to_contain_text("müüki pole")
    for tab in ("today", "invoices", "losses", "shifts"):
        page.click(f"#office-tab-{tab}")
        expect(page.locator(f"#place-{new}")).to_have_attribute("aria-pressed", "true")
        expect(page.locator("#place-all")).to_have_attribute("aria-pressed", "false")
    expect(page.locator("#office-body")).to_contain_text("ei avatud ühtegi kassasahtlit")
    expect(page.locator(f'.z-place[data-location="{old}"]')).to_have_count(0)
    page.click(f"#place-{old}")                                          # both of them, chosen here
    expect(page.locator("#shift-list [data-drawer]")).to_have_count(2)
    expect(page.locator(f"#place-{old}")).to_be_focused()
    page.click("#office-tab-losses")
    expect(page.locator("#place-pick")).to_be_visible()
    page.click("#office-tab-today")
    expect(page.locator('#today-figures [data-fig="count"] dd')).to_have_text("2")
    page.click(f"#place-{old}")
    expect(page.locator('#today-figures [data-fig="count"] dd')).to_have_text("0")
    page.fill("#office-search", "#1")                                    # a number is looked for in every place
    page.locator(".search-hit", has_text="#1").click()
    expect(page.locator("#place-all")).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#invoice-log > li")).to_have_count(1)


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
