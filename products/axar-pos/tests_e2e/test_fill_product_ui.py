"""Adding products quickly in the office (owner 25.12: every field easy and logical to fill).

The group fills VAT and station, Enter and a scanner work, the next product starts at once,
an error leads to its field, and nothing typed is lost when the page redraws itself."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from test_catalog_ui import pending, second, shop  # noqa: F401


def catalog(p):
    p.goto(f"{p.srv.base}/office/")
    p.click("#office-tab-catalog")
    expect(p.locator("#new-name")).to_be_visible()


def by_name(srv):
    return {x["name"]: x for x in second(srv, "GET", "/api/v1/catalog/products")}


def node(p, name):
    return p.locator("#cat-tree .grp-node", has_text=re.compile(rf"^{name}( \(|$)"))


def add_group(p, name, parent=None, tax=None, station=None):
    if not p.locator("#group-name").is_visible():
        p.click("#group-new summary")
    p.fill("#group-name", name)
    if parent:
        p.select_option("#group-parent", label=parent)
    if tax:
        p.select_option("#group-tax", tax)
    if station:
        p.select_option("#group-station", station)
    p.press("#group-name", "Enter")
    expect(node(p, name)).to_be_visible()
    expect(p.locator("#group-name")).to_be_focused()


def test_a_row_of_drinks_is_added_with_the_keyboard_and_a_scanner(shop):  # noqa: F811
    p, srv = shop, shop.srv
    catalog(p)
    add_group(p, "Pudelid", tax="reduced", station="none")
    add_group(p, "Kuumad", parent="Pudelid", station="bar")
    node(p, "Kuumad").click()
    expect(p.locator("#group-gives")).to_contain_text(re.compile(r"Vähendatud määr \(\d+ %\) · Baar"))

    p.select_option("#new-group", label="Pudelid")
    expect(p.locator("#new-tax")).to_have_value("reduced")
    expect(p.locator("#new-station")).to_have_value("none")
    expect(p.locator("#new-from-group")).to_contain_text("käibemaks ja valmistamise koht")
    p.fill("#new-name", "Limonaad")
    p.fill("#new-price", "2,5")
    p.focus("#new-barcodes")
    for code in ("4740012345678", "4740012345685"):                    # a scanner types and presses Enter
        p.keyboard.type(code)
        p.keyboard.press("Enter")
    assert "Limonaad" not in by_name(srv)                              # a scan saves nothing
    p.click("#new-submit-next")
    expect(p.locator("#new-msg")).to_contain_text("Limonaad lisati. Hind 2,50 €")
    expect(p.locator("#new-name")).to_be_focused()                     # the next one, in the same group
    expect(p.locator("#new-name")).to_have_value("")
    expect(p.locator("#new-group option:checked")).to_have_text("Pudelid")

    p.select_option("#new-group", label="Pudelid › Kuumad")
    expect(p.locator("#new-station")).to_have_value("bar")
    p.select_option("#new-station", "kitchen")                         # a choice of one's own is not overwritten
    p.select_option("#new-group", label="Pudelid")
    expect(p.locator("#new-station")).to_have_value("kitchen")
    p.fill("#new-name", "Kakao")
    p.fill("#new-price", "3,20")
    p.press("#new-price", "Enter")                                     # Enter adds and opens the card
    expect(p.locator("#cat-card")).to_contain_text("Kakao lisati. Hind 3,20 €")
    expect(p.locator("#card-name")).to_have_value("Kakao")

    got = by_name(srv)
    assert (got["Limonaad"]["tax_category"], got["Limonaad"]["prep_station"]) == ("reduced", "none")
    assert (got["Kakao"]["tax_category"], got["Kakao"]["prep_station"]) == ("reduced", "kitchen")
    assert int(got["Kakao"]["sku"]) == int(got["Limonaad"]["sku"]) + 1
    card = second(srv, "GET", f"/api/v1/catalog/products/{got['Limonaad']['id']}")
    assert card["barcodes"] == ["4740012345678", "4740012345685"]


def test_an_error_leads_to_its_field_and_nothing_is_lost(shop):  # noqa: F811
    p, srv = shop, shop.srv
    catalog(p)
    p.click("#new-submit")
    expect(p.locator("#new-msg")).to_contain_text("Sisesta toote nimi")
    expect(p.locator("#new-name")).to_be_focused()
    expect(p.locator("#new-name")).to_have_attribute("aria-invalid", "true")
    p.keyboard.type("Seljanka")
    expect(p.locator("#new-name")).not_to_have_attribute("aria-invalid", "true")
    p.fill("#new-price", "kuus")
    p.press("#new-price", "Enter")
    expect(p.locator("#new-msg")).to_contain_text("Vigane hind: kuus")
    expect(p.locator("#new-price")).to_be_focused()
    p.fill("#new-price", "6,50")
    p.select_option("#new-group", "new")                               # a new group beside the product
    p.fill("#new-group-name", "Supid")
    sku = second(srv, "GET", "/api/v1/catalog/products")[0]["sku"]
    p.fill("#new-sku", sku)
    p.press("#new-sku", "Enter")
    expect(p.locator("#new-msg")).to_contain_text(f"Tootenumber {sku} on juba kasutusel")
    expect(p.locator("#new-sku")).to_be_focused()
    expect(p.locator("#new-group option:checked")).to_have_text("Supid")       # made once, chosen, not made again

    # the page redraws because of something else: what is typed stays
    second(srv, "POST", "/api/v1/catalog/groups", {"name": "Muu asi"})
    add_group(p, "Hooaeg")
    expect(p.locator("#new-name")).to_have_value("Seljanka")
    expect(p.locator("#new-price")).to_have_value("6,50")
    p.fill("#new-sku", "")
    p.dblclick("#new-submit")
    expect(p.locator("#card-name")).to_have_value("Seljanka")
    names = [x["name"] for x in second(srv, "GET", "/api/v1/catalog/products")]
    assert names.count("Seljanka") == 1
    assert [g["name"] for g in second(srv, "GET", "/api/v1/catalog/groups")].count("Supid") == 1

    p.click("#card-to-new")                                             # from the open card to the next one
    expect(p.locator("#new-name")).to_be_focused()
    p.fill("#new-name", "Seljanka")                                    # the same again
    p.fill("#new-price", "6,50")
    p.press("#new-price", "Enter")
    expect(p.locator("#new-msg")).to_contain_text("Sama nimega toode on juba olemas")


def test_the_card_keeps_what_is_typed_and_a_group_offers_its_values(shop):  # noqa: F811
    p, srv = shop, shop.srv
    g = second(srv, "POST", "/api/v1/catalog/groups", {"name": "Baarikaup", "default_tax": "reduced", "default_station": "bar"})
    latte = next(x for n, x in by_name(srv).items() if n == "Latte")
    was = (latte["tax_category"], latte["prep_station"])
    assert was != ("reduced", "bar")
    catalog(p)
    p.fill("#cat-search", "Latte")
    p.locator(".cat-open", has_text="Latte").first.click()
    p.fill("#card-short", "Late")
    p.select_option("#card-group", str(g["id"]))
    expect(p.locator("#card-group-hint")).to_contain_text("Sellel tootel jääb nii, nagu on")
    assert (p.input_value("#card-tax"), p.input_value("#card-station")) == was        # nothing by itself
    p.fill('#cat-prices tr[data-list="base"] .cat-new-price', "4,90")
    p.press('#cat-prices tr[data-list="base"] .cat-new-price', "Enter")
    expect(p.locator("#cat-pending")).to_contain_text("Latte · Põhihind: 4,90 €")     # the page was drawn again
    expect(p.locator("#card-short")).to_have_value("Late")
    expect(p.locator("#card-group option:checked")).to_have_text("Baarikaup")
    p.click("#card-take-group")
    expect(p.locator("#card-group-hint")).to_be_empty()
    p.press("#card-short", "Enter")
    expect(p.locator("#announcer")).to_have_text("Tootekaart salvestati")
    now = second(srv, "GET", f"/api/v1/catalog/products/{latte['id']}")
    assert (now["short_name"], now["group_id"], now["tax_category"], now["prep_station"]) == ("Late", g["id"], "reduced", "bar")


def test_a_group_is_changed_on_a_phone(shop):  # noqa: F811
    p, srv = shop, shop.srv
    p.set_viewport_size({"width": 390, "height": 844})
    catalog(p)
    add_group(p, "Joogid", tax="reduced")
    add_group(p, "Veinid", parent="Joogid")
    node(p, "Joogid").click()
    p.click("#group-edit")
    expect(p.locator("#gedit-name")).to_be_focused()
    assert "Veinid" not in p.locator("#gedit-parent").inner_text()     # never under its own branch
    p.select_option("#gedit-tax", "standard")
    p.press("#gedit-name", "Enter")
    expect(p.locator("#gedit-form")).to_have_count(0)
    node(p, "Veinid").click()
    p.click("#group-edit")
    expect(p.locator("#gedit-tax option:checked")).to_have_text("Nagu ülemrühmal: Tavamäär (24 %)")
    p.fill("#gedit-name", "Punased veinid")
    p.click("#gedit-submit")
    groups = {g["name"]: g for g in second(srv, "GET", "/api/v1/catalog/groups")}
    assert groups["Punased veinid"]["default_tax"] is None and groups["Punased veinid"]["for_new"]["tax"] == "standard"
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_a_product_at_the_end_of_a_long_list_opens_in_sight(shop):  # noqa: F811
    p, srv = shop, shop.srv
    for i in range(40):
        second(srv, "POST", "/api/v1/catalog/products", {"name": f"Zz {i:02}", "base_price_cents": 100})
    catalog(p)
    p.locator(".cat-open", has_text="Zz 39").click()
    expect(p.locator("#card-name")).to_have_value("Zz 39")
    expect(p.locator("#card-name")).to_be_in_viewport()
    p.click("#card-to-new")
    expect(p.locator("#new-name")).to_be_in_viewport()
    expect(p.locator("#new-name")).to_be_focused()


def test_a_fast_typist_loses_no_key_and_no_product(shop):  # noqa: F811
    """The page redraws after each product; on a slow connection the next one is typed meanwhile."""
    p, srv = shop, shop.srv
    catalog(p)
    p.evaluate("""() => { const f = window.fetch; window.fetch = async (u, o) => {      // every redraw is slow
        if (String(u).includes('/pricing/lists')) await new Promise((r) => setTimeout(r, 300)); return f(u, o); }; }""")
    p.focus("#new-name")
    names = ["Esimene", "Teine", "Kolmas"]
    for n in names:
        p.keyboard.type(n, delay=15)
        p.keyboard.press("Tab")
        p.keyboard.type("1,50", delay=15)
        with p.expect_response(lambda r: r.url.endswith("/catalog/products") and r.request.method == "POST"):
            p.click("#new-submit-next")
        expect(p.locator("#new-name")).to_be_focused()
        expect(p.locator("#new-name")).to_have_value("")
    assert set(names) <= set(by_name(srv))


def test_a_half_filled_product_survives_a_look_at_another_tab(shop):  # noqa: F811
    p, srv = shop, shop.srv
    catalog(p)
    p.fill("#new-name", "Pooleli")
    p.click("#office-tab-staff")
    p.click("#office-tab-catalog")
    expect(p.locator("#new-name")).to_have_value("Pooleli")
    p.fill("#new-price", "2,00")
    p.click("#new-submit")
    expect(p.locator("#cat-pending")).to_contain_text("Pooleli · Põhihind: 2,00 €")   # drawn on the page in sight
    expect(p.locator("#card-name")).to_have_value("Pooleli")


def test_product_group_archive_keeps_active_children_visible(shop):
    p = shop
    catalog(p)
    add_group(p, "Joogid")
    add_group(p, "Kuumad", parent="Joogid")
    node(p, "Joogid").click()
    p.click("#group-edit")
    p.uncheck("#gedit-active")
    p.click("#gedit-submit")
    expect(p.locator("#gedit-msg")).to_contain_text("Rühmas on kasutusel alamrühmi")
    expect(node(p, "Kuumad")).to_be_visible()
    expect(p.locator('#new-group option', has_text="Joogid › Kuumad")).to_have_count(1)
