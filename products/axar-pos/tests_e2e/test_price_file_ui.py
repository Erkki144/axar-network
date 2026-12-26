"""Office „Müügikohtade hinnad failist“: every price list is a column; two places end up with their own prices."""

from __future__ import annotations

from playwright.sync_api import expect

from test_catalog_ui import pending, second, shop, tile  # noqa: F401  (fixture)


def choose(p, text):
    p.set_input_files("#cat-listfile-input", {"name": "hinnad.csv", "mimeType": "text/csv", "buffer": text.encode("windows-1257")})


def test_two_places_get_their_own_prices_from_one_file(shop, tmp_path):  # noqa: F811
    p, srv = shop, shop.srv
    p.goto(f"{srv.base}/office/")
    p.click("#office-tab-catalog")
    expect(p.locator("#cat-lists")).to_be_visible()
    expect(p.locator("#cat-listfile")).to_have_count(0)                       # no price list yet: nothing to fill in
    for name in ("Kesklinn", "Sadam"):
        p.fill("#list-name", name)
        p.press("#list-name", "Enter")
        expect(p.locator("tr[data-outlet] option", has_text=name)).to_have_count(2)
    lists = {x["name"]: x["id"] for x in second(srv, "GET", "/api/v1/pricing/lists")}
    for o in second(srv, "GET", "/api/v1/pricing/outlets"):
        second(srv, "PUT", f"/api/v1/pricing/outlets/{o['id']}", {"price_list_id": lists["Sadam" if o["code"] == "SADAM" else "Kesklinn"]})
    with p.expect_download() as d:
        p.click("#cat-listfile-download")
    d.value.save_as(tmp_path / "h.csv")
    lines = (tmp_path / "h.csv").read_bytes().decode("utf-8-sig").split("\r\n")
    assert lines[0] == "Tootenumber;Nimi;Põhihind;Hinnakiri: Kesklinn;Hinnakiri: Sadam"
    one, two = [r.split(";") for r in lines[1:] if r and r.split(";")[2]][:2]        # two products that have a base price
    names = [x[1] for x in (one, two)]
    one[3:], two[3:] = ["7,10", "7,70"], ["", "ei müüda"]

    choose(p, lines[0].replace("Sadam", "Sadamm") + "\r\n" + ";".join(one))
    expect(p.locator("#cat-listfile-out")).to_contain_text("Sellist hinnakirja ei ole: „Hinnakiri: Sadamm“")
    expect(p.locator("#cat-listfile-apply")).to_have_count(0)
    choose(p, "\r\n".join([lines[0], ";".join(one), ";".join(two)]))
    plan = p.locator("#cat-listfile-plan tbody tr")
    expect(plan).to_have_count(2)
    expect(plan.first).to_contain_text("7,10 €")
    expect(plan.nth(1)).to_contain_text("Sadam (Sadama kohvik): põhihind")
    p.set_viewport_size({"width": 360, "height": 740})
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    p.set_viewport_size({"width": 1280, "height": 900})
    assert not pending(srv)
    p.click("#cat-listfile-apply")
    expect(p.locator("#cat-listfile-out")).to_contain_text("Teise inimese kinnitust ootab 3 hinda")
    expect(p.locator("#cat-pending li[data-version]")).to_have_count(3)
    second(srv, "POST", "/api/v1/pricing/prices/approve", {"version_ids": [v["id"] for v in pending(srv)]})

    for till, price, sold in (("KASSA1", "7,10 €", 1), ("SADAM1", "7,70 €", 0)):
        p.goto(f"{srv.base}/one/?kassa={till}")
        p.wait_for_selector("#product-grid .product")
        expect(tile(p, names[0]).first).to_contain_text(price, timeout=10_000)
        expect(p.locator("#product-grid .product").filter(has=p.get_by_text(names[1], exact=True))).to_have_count(sold)
