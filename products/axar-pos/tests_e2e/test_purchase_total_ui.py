"""Filling a purchase: the sum grows with the lines, the paper is compared, and the list shows the same numbers."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_stock_forms_ui import add_goods, tab


def line(p, i, goods, qty, net, vat):
    row = p.locator(".inv-line").nth(i)
    row.locator(".inv-item").select_option(label=goods)
    row.locator(".inv-qty").fill(qty)
    row.locator(".inv-net").fill(net)
    row.locator(".inv-vat").select_option(vat)


def test_the_paper_is_compared_while_the_invoice_is_filled(page):  # noqa: F811
    p = page
    open_inventory(p)
    add_goods(p, "Jahu", "Kartul")
    tab(p, "invoices")
    p.click("#new-invoice")
    sums, fits = p.locator("#inv-sums"), p.locator("#inv-fits")
    expect(sums).to_contain_text("Kokku km-ta 0,00")
    p.select_option("#inv-supplier", "new")
    p.fill("#inv-new-supplier", "Talu OÜ")
    p.fill("#inv-no", "T-77")
    line(p, 0, "Jahu (kg)", "10", "10,02", "2400")               # VAT 2,4048 -> 2,40
    p.click("#inv-add-line")
    line(p, 1, "Kartul (kg)", "5", "0,52", "2400")               # VAT 0,1248 -> 0,12; on the sum it would be 2,53
    p.fill("#inv-freight", "3,50")
    expect(sums).to_have_text("Kokku km-ta 14,04 € · sh transport 3,50 € · kaubad km-ga 13,06 €", use_inner_text=True)

    p.fill("#inv-paper", "15,04")
    expect(fits).to_have_text("Paberil on 1,00 € rohkem", use_inner_text=True)
    p.click("#inv-save")
    expect(p.locator(".dialog-error")).to_contain_text("Paranda summa")
    expect(p.locator("#inv-paper")).to_be_focused()
    p.click("#inv-add-line")
    line(p, 2, "Kartul (kg)", "1", "1,00", "2400")
    expect(fits).to_have_text("✓ Klapib")
    p.locator(".inv-line").nth(2).get_by_role("button", name="Eemalda rida").click()       # the sum follows a line taken away
    expect(fits).to_have_text("Paberil on 1,00 € rohkem", use_inner_text=True)
    p.fill("#inv-freight", "3,x")
    expect(sums).to_contain_text("ei ole loetav")
    expect(fits).to_have_text("")
    p.fill("#inv-freight", "3,50")
    p.fill("#inv-paper", "14,04")
    expect(fits).to_have_text("✓ Klapib")
    p.click("#inv-save")

    row = p.locator("tr", has_text="T-77").first
    expect(row).to_contain_text("14,04")                          # the list adds up as the form did
    expect(row).to_contain_text("sh transport 3,50")
    expect(row).to_contain_text("13,06")


def test_the_last_price_stands_beside_the_new_one(page):  # noqa: F811
    p = page
    open_inventory(p)
    add_goods(p, "Jahu", "Kartul")
    tab(p, "invoices")

    def start(no, supplier):
        p.click("#new-invoice")
        if p.locator("#inv-supplier option", has_text=supplier).count():
            p.select_option("#inv-supplier", label=supplier)
        else:
            p.select_option("#inv-supplier", "new")
            p.fill("#inv-new-supplier", supplier)
        p.fill("#inv-no", no)

    price = p.locator(".inv-line .inv-price")
    start("T-1", "Talu OÜ")
    line(p, 0, "Jahu (kg)", "10", "20,00", "2400")
    expect(price).to_have_text("Ühiku hind 2,00 €/kg", use_inner_text=True)
    p.click("#inv-save")
    p.get_by_role("button", name="Kinnita ja võta lattu").click()
    expect(p.locator("tr", has_text="T-1").first).to_contain_text("Kinnitatud")

    start("T-2", "Talu OÜ")
    line(p, 0, "Jahu (kg)", "10", "21,00", "2400")
    expect(price).to_contain_text("Ühiku hind 2,10")
    expect(price).to_contain_text("eelmine ost 2,00")
    expect(price).not_to_contain_text("kontrolli")
    p.fill(".inv-line .inv-net", "210,00")                         # the comma in the wrong place
    expect(price).to_contain_text("Hind erineb palju: kontrolli kogust ja summat.")
    p.fill(".inv-line .inv-net", "2,10")
    expect(price).to_contain_text("kontrolli kogust")
    line(p, 0, "Kartul (kg)", "10", "21,00", "2400")               # other goods: nothing known, nothing to compare
    expect(price).to_have_text("Ühiku hind 2,10 €/kg", use_inner_text=True)
    line(p, 0, "Jahu (kg)", "10", "21,00", "2400")
    expect(price).to_contain_text("eelmine ost 2,00")
    p.route("**/last-prices", lambda r: r.abort())                 # no answer: the price of the flour does not stay
    line(p, 0, "Kartul (kg)", "10", "21,00", "2400")
    expect(price).to_have_text("Ühiku hind 2,10 €/kg", use_inner_text=True)
    p.unroute("**/last-prices")
    line(p, 0, "Jahu (kg)", "10", "21,00", "2400")
    expect(price).to_contain_text("eelmine ost 2,00")
    p.select_option("#inv-supplier", "new")                        # another supplier: whose price it was
    expect(price).to_contain_text(", Talu OÜ)")
    p.locator(".inv-line .inv-unit").select_option("new-pack")     # 2 bags of 5 kg: still the price of a kilo
    p.fill(".inv-line .inv-new-pack", "Kott")
    p.fill(".inv-line .inv-new-pack-size", "5")
    p.fill(".inv-line .inv-qty", "2")
    expect(price).to_contain_text("Ühiku hind 2,10")


@pytest.mark.parametrize("old_error", [False, True])
def test_a_late_answer_never_puts_another_goods_pack_on_the_line(page, old_error):  # noqa: F811
    from test_stock_forms_ui import api

    p = page
    open_inventory(p)
    add_goods(p, "Jahu", "Kartul")
    status, data = api(p, "/api/v1/inventory/items")
    assert status == 200
    ids = {x["name"]: x["id"] for x in data}
    for name, size in (("Jahu", 5), ("Kartul", 10)):
        code, _ = api(p, f"/api/v1/inventory/items/{ids[name]}/packs",
                      {"name": f"{name} kott", "qty_micro": size * 1_000_000})
        assert code == 201
    tab(p, "invoices")
    p.click("#new-invoice")
    held = []
    p.route(f"**/inventory/items/{ids['Jahu']}/packs", lambda route: held.append(route))
    row = p.locator(".inv-line").first
    row.locator(".inv-item").select_option(label="Kartul (kg)")
    expect(row.locator(".inv-unit")).to_contain_text("Kartul kott")
    row.locator(".inv-item").select_option(label="Jahu (kg)")
    expect(row.locator(".inv-unit option")).to_have_text(["kg"])
    row.locator(".inv-item").select_option(label="Kartul (kg)")
    expect(row.locator(".inv-unit")).to_contain_text("Kartul kott")
    assert held
    row.locator(".inv-unit").select_option(label="Kartul kott (10 kg)")
    row.locator(".inv-qty").fill("2")
    row.locator(".inv-net").fill("40,00")
    expect(row.locator(".inv-price")).to_contain_text("2,00 €/kg")
    with p.expect_response(lambda r: r.url.endswith(f"/inventory/items/{ids['Jahu']}/packs")):
        if old_error:
            held[0].fulfill(status=503, content_type="application/json", body='{"message":"Vana pakendipäring ebaõnnestus"}')
        else:
            held[0].fulfill(response=held[0].fetch())
    p.wait_for_timeout(250)   # give the released fetch/json continuation time to run
    expect(row.locator(".inv-unit")).to_contain_text("Kartul kott", timeout=1000)
    expect(row.locator(".inv-unit")).not_to_contain_text("Jahu kott")
    expect(row.locator(".inv-qty-hint")).to_have_text("= 20 kg")
    expect(row.locator(".inv-price")).to_contain_text("2,00 €/kg")


from test_server_auth import auth_server  # noqa: E402,F401


def test_location_manager_receives_only_in_own_warehouse(browser,auth_server):
    import httpx,time
    from axar_pos import auth
    from test_refund_limit_ui import owner_token
    srv=auth_server; h={"Authorization":f"Bearer {owner_token(srv)}"}
    def api(method,path,body=None,status=200):
        r=httpx.request(method,srv.base+path,headers=h,json=body,timeout=10)
        assert r.status_code==status,r.text
        return r.json()
    locations=api("GET","/api/v1/admin/locations")["locations"]
    loc=locations[0]["id"]
    w1=api("POST","/api/v1/inventory/warehouses",{"location_id":loc,"code":"OWN-R","name":"Lubatud ladu"},201)["id"]
    remote=api("POST","/api/v1/admin/locations",{"code":"REMOTE-R","name":"Teine koht"},201)["warehouses"][0]["id"]
    supplier=api("POST","/api/v1/inventory/suppliers",{"code":"FARM-R","name":"Testtalu"},201)["id"]
    goods=api("POST","/api/v1/inventory/items",{"sku":"KART-R","name":"Testkartul","kind":"ingredient","uom":"kg"},201)["id"]
    def doc(number,wh,kind="delivery_note",matches=None):
        body={"supplier_id":supplier,"doc_type":kind,"doc_no":number,"doc_date":"2026-03-10","warehouse_id":wh,
              "lines":[{"item_id":goods,"qty_micro":1_000_000,"net_cents":500,"vat_rate_bp":2400}]}
        if matches is not None: body["matches_document_id"]=matches
        return api("POST","/api/v1/inventory/documents",body,201)["id"]
    own=doc("OWN-NOTE",w1); api("POST",f"/api/v1/inventory/documents/{own}/post")
    foreign=doc("OTHER-NOTE",remote); api("POST",f"/api/v1/inventory/documents/{foreign}/post")
    doc("OTHER-INVOICE",remote,"invoice",own)
    doc("OWN-LINKED",w1,"invoice",foreign)
    staff=api("POST","/api/v1/admin/staff",{"display_name":"Kohajuht","roles":[{"role":"manager","location_id":loc}]},201)["id"]
    secret=api("PUT",f"/api/v1/admin/staff/{staff}/credentials",{"login":"kohajuht","password":"test-local-manager-123"})["totp_secret"]
    ctx=browser.new_context(viewport={"width":1280,"height":900})
    p=ctx.new_page()
    errors=[]; p.on("pageerror",lambda e: errors.append(str(e)))
    try:
        p.goto(srv.base+"/office/")
        p.fill("#login-tenant","demo");p.fill("#login-user","kohajuht")
        p.fill("#login-password","test-local-manager-123")
        p.fill("#login-totp",auth.totp_at(secret,int(time.time())//30))
        p.click("#login-submit");p.click('[data-tab="invoices"]')
        expect(p.locator("tr[data-doc='OWN-NOTE']")).to_be_visible()
        expect(p.locator("tr[data-doc='OTHER-NOTE']")).to_have_count(0)
        expect(p.locator("tr[data-doc='OTHER-INVOICE']")).to_have_count(0)
        note=p.locator("tr[data-doc='OWN-NOTE']")
        expect(note).to_contain_text("seotud arve teise lao õigustes")
        expect(note.locator(".inv-from-note")).to_have_count(0)
        linked=p.locator("tr[data-doc='OWN-LINKED']")
        expect(linked).to_contain_text("saateleht teise lao õigustes")
        expect(linked.locator(".inv-post,.inv-edit,.inv-cancel,.inv-return")).to_have_count(0)
        p.click("#new-invoice")
        expect(p.locator("#inv-warehouse option[value='"+str(remote)+"']")).to_have_count(0)
        p.select_option("#inv-warehouse",str(w1))
        p.select_option("#inv-supplier",str(supplier));p.fill("#inv-no","OWN-FROM-UI")
        line(p,0,"Testkartul (kg)","2","10,00","2400")
        p.click("#inv-save")
        row=p.locator("tr[data-doc='OWN-FROM-UI']");expect(row).to_contain_text("Mustand")
        row.locator(".inv-post").click();expect(row).to_contain_text("Kinnitatud")
        d=next(x for x in api("GET","/api/v1/inventory/documents") if x["doc_no"]=="OWN-FROM-UI")
        assert d["warehouse_id"]==w1 and d["status"]=="posted"
        assert not errors,errors
    finally:
        ctx.close()


def test_the_stock_forms_offer_a_manager_their_own_warehouse(browser, auth_server):  # noqa: F811
    """F114: another place's warehouse is older, so it used to be the first choice, and the server refused it."""
    import time

    import httpx

    from axar_pos import auth
    from test_refund_limit_ui import owner_token
    srv = auth_server
    h = {"Authorization": f"Bearer {owner_token(srv)}"}

    def api(method, path, body=None, status=201):
        r = httpx.request(method, srv.base + "/api/v1" + path, headers=h, json=body, timeout=10)
        assert r.status_code == status, r.text
        return r.json()

    far = api("GET", "/inventory/warehouses", status=200)[0]
    place = api("POST", "/admin/locations", {"code": "SADAM", "name": "Sadama kohvik"})
    own = place["warehouses"][0]["id"]
    second = api("POST", "/inventory/warehouses", {"location_id": place["id"], "code": "KYLM", "name": "Külmladu"})["id"]
    assert far["id"] < own < second and far["location_id"] != place["id"]
    goods = api("POST", "/inventory/items", {"sku": "KART-O", "name": "Testkartul", "kind": "ingredient", "uom": "kg"})["id"]
    soup = api("POST", "/inventory/items", {"sku": "SUPP-O", "name": "Testsupp", "kind": "finished", "uom": "pcs"})["id"]
    api("POST", "/inventory/recipes", {"output_item_id": soup, "valid_from": "2026-01-01", "yield_micro": 1_000_000,
                                       "lines": [{"item_id": goods, "qty_micro": 1_000_000}]})
    sup = api("POST", "/inventory/suppliers", {"code": "TALU-O", "name": "Testtalu"})["id"]
    doc = api("POST", "/inventory/documents", {
        "supplier_id": sup, "doc_type": "delivery_note", "doc_no": "O-1", "doc_date": "2026-03-10", "warehouse_id": own,
        "lines": [{"item_id": goods, "qty_micro": 10_000_000, "net_cents": 1000, "vat_rate_bp": 2400}]})["id"]
    api("POST", f"/inventory/documents/{doc}/post", status=200)
    staff = api("POST", "/admin/staff", {"display_name": "Kohajuht", "roles": [{"role": "manager", "location_id": place["id"]}]})["id"]
    secret = api("PUT", f"/admin/staff/{staff}/credentials", {"login": "sadamajuht", "password": "test-local-manager-123"},
                 200)["totp_secret"]
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    p = ctx.new_page()
    try:
        p.goto(srv.base + "/office/")
        p.fill("#login-tenant", "demo")
        p.fill("#login-user", "sadamajuht")
        p.fill("#login-password", "test-local-manager-123")
        p.fill("#login-totp", auth.totp_at(secret, int(time.time()) // 30))
        p.click("#login-submit")
        p.click('[data-tab="invoices"]')

        def choices(box):
            expect(p.locator(box)).to_have_value(str(own))
            return [int(o.get_attribute("value")) for o in p.locator(f"{box} option").all()]

        tab(p, "transfers")
        assert choices("#tr-from") == [own, second]
        expect(p.locator(f"#tr-to option[value='{far['id']}']")).to_have_count(1)     # goods may be sent to another place
        assert p.locator("#tr-to").input_value() != str(own)
        tab(p, "counts")
        assert choices("#cnt-wh") == [own, second]
        tab(p, "production")
        p.select_option("#prod-item", str(soup))
        assert choices("#prod-wh") == [own, second]
        tab(p, "writeoffs")                                       # and nobody has to touch it: the write-off is booked
        assert choices("#wo-wh") == [own, second]
        p.select_option("#wo-item", f"i{goods}")
        p.fill("#wo-qty", "2")
        p.click("#wo-save")
        for _ in range(20):
            done = api("GET", "/inventory/write-offs", status=200)
            if done:
                break
            p.wait_for_timeout(100)
        assert [x["warehouse_id"] for x in done] == [own], done
    finally:
        ctx.close()
