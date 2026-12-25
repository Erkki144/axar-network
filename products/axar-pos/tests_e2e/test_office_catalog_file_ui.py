"""Office „Tooted ja hinnad“: products from a file and several prices approved at once, in the browser."""

from __future__ import annotations

import uuid

import httpx
from playwright.sync_api import expect

from test_catalog_ui import SECOND, pending, second, shop, tile  # noqa: F401  (fixture)

HEAD = "Tootenumber;Nimi;Hind KM-ga;Rühm;Käibemaks;Valmistatakse;Triipkoodid\r\n"


def open_catalog(p):
    p.goto(f"{p.srv.base}/office/")
    p.click("#office-tab-catalog")
    expect(p.locator("#cat-file-input")).to_be_visible()


def choose(p, text, encoding="utf-8", name="tooted.csv"):
    p.set_input_files("#cat-file-input", {"name": name, "mimeType": "text/csv", "buffer": text.encode(encoding)})


def rows(p):
    return p.locator("#cat-file-plan tbody tr")


def test_download_change_load_approve_and_sell(shop, tmp_path):  # noqa: F811
    p, srv = shop, shop.srv
    open_catalog(p)
    with p.expect_download() as d:
        p.click("#cat-file-download")
    d.value.save_as(tmp_path / "tooted.csv")
    text = (tmp_path / "tooted.csv").read_bytes().decode("utf-8-sig")
    choose(p, text)                                                          # unchanged: nothing to do
    expect(p.locator("#cat-file-out")).to_contain_text("Midagi pole sisse lugeda")
    expect(p.locator("#cat-file-apply")).to_have_count(0)

    menu = HEAD + "SELJ;Seljanka õlleleivaga;6,50;Supid;Tavamäär;Köök;\r\nXMAHL;Kasemahl;2,20;Joogid;Tavamäär;Ei kuhugi;4740012345678\r\n"
    choose(p, menu + "VIGA;Vigane;kuus;;Tavamäär;;\r\n")
    expect(rows(p).first).to_contain_text("hind „kuus“")                      # the problem comes first
    expect(p.locator("#cat-file-apply")).to_have_count(0)
    choose(p, menu, encoding="windows-1257")                                 # as a spreadsheet in Estonian Windows saves it
    expect(rows(p)).to_have_count(2)
    expect(rows(p).first).to_contain_text("Seljanka õlleleivaga")
    assert not pending(srv)
    p.click("#cat-file-apply")
    expect(p.locator("#cat-file-out")).to_contain_text("uusi 2, muudetud 0. Teise inimese kinnitust ootab 2 hinda")
    expect(p.locator("#cat-pending li[data-version]")).to_have_count(2)
    expect(p.locator(".cat-pick")).to_have_count(0)                          # own proposals cannot be picked
    choose(p, menu)
    expect(p.locator("#cat-file-out")).to_contain_text("Midagi pole sisse lugeda")

    # The other person proposes three; this browser approves two of them at once.
    products = {x["sku"]: x for x in second(srv, "GET", "/api/v1/catalog/products")}
    old = {x["sku"]: x["price_cents"] for x in srv.api("/api/v1/products")}
    skus = [k for k in old if k in products][:3]
    for sku in skus:
        second(srv, "POST", "/api/v1/pricing/prices", {"product_id": products[sku]["id"], "price_cents": 777})
    open_catalog(p)
    expect(p.locator(".cat-pick")).to_have_count(3)
    expect(p.locator("#cat-approve-many")).to_be_disabled()
    p.check("#cat-pick-all")
    expect(p.locator("#cat-approve-many")).to_have_text("Kinnita valitud (3)")
    line = p.locator("#cat-pending li[data-version]", has_text=products[skus[0]]["name"])
    expect(line).to_contain_text("praegu")
    line.locator(".cat-pick").uncheck()
    expect(p.locator("#cat-pick-all")).not_to_be_checked()
    p.click("#cat-approve-many")
    expect(p.locator("#cat-pending")).to_contain_text("Kinnitatud 2 hinda")
    now = {x["sku"]: x["price_cents"] for x in srv.api("/api/v1/products")}
    assert [now[k] for k in skus] == [old[skus[0]], 777, 777]

    for v in pending(srv):
        if v["reason"] == "failist":
            second(srv, "POST", f"/api/v1/pricing/prices/{v['id']}/approve", {})
    p.goto(f"{srv.base}/one/")
    expect(tile(p, "Kasemahl")).to_contain_text("2,20 €", timeout=10_000)


def test_a_change_in_between_shows_the_plan_again_and_loads_nothing(shop):  # noqa: F811
    p, srv = shop, shop.srv
    open_catalog(p)
    choose(p, HEAD + "XTEE;Tee;1,50;;Tavamäär;Köök;\r\n")
    expect(p.locator("#cat-file-apply")).to_be_visible()
    second(srv, "POST", "/api/v1/catalog/products", {"sku": "XTEE", "name": "Roheline tee", "base_price_cents": 180})
    p.click("#cat-file-apply")
    expect(p.locator("#cat-file-out")).to_contain_text("Midagi ei loetud sisse")
    expect(rows(p).first).to_contain_text("teise inimese hinnaettepanek 1,80 €")
    assert [v["price_cents"] for v in pending(srv)] == [180]


def test_a_spreadsheet_file_a_lost_connection_and_a_phone(shop):  # noqa: F811
    p = shop
    p.set_viewport_size({"width": 360, "height": 740})
    open_catalog(p)
    choose(p, "PK", name="tooted.xlsx")
    expect(p.locator("#cat-file-out [role=alert]")).to_contain_text("CSV-failina")
    choose(p, HEAD + "XTEE;" + "Väga pikk toote nimi " * 6 + ";1,50;Joogid > Kuumad joogid;Tavamäär;Köök;" + "4740012345678\r\n")
    expect(p.locator("#cat-file-apply")).to_be_visible()
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    p.route("**/api/v1/catalog/import", lambda r: (r.fetch(), r.abort()))    # done, but the answer is lost
    p.click("#cat-file-apply")
    expect(p.locator("#cat-file-out [role=alert]")).to_contain_text("tulemus pole teada")
    p.unroute("**/api/v1/catalog/import")
    choose(p, HEAD + "XTEE;;1,50;;;;\r\n")
    expect(p.locator("#cat-file-out")).to_contain_text("juba ootab kinnitust")
    assert httpx.get(f"{p.srv.base}/api/v1/catalog/products?q=XTEE", headers=SECOND, timeout=5).json()[0]["sku"] == "XTEE"
