"""Owner 08.12 (modifikaatorid, otsus „variandid + lisandid“): a forced choice is a variant.

"Latte" gets variants "tavaline piim" / "kaerapiim": products of their own (SKU, price with
four eyes, VAT and kitchen station of the base). The till shows "Latte" as a chooser "from"
the lowest variant price; the server never sells the base product while it has variants.
Bills, kitchen tickets, receipts and R11/R14 stay one line per product. SQLite and PostgreSQL.
"""

from test_catalog_pricing import JAAN, MARI, approve, mgr, recon, till
from test_orders import open_order, send, set_lines


def variant(a, base_sku, label, price, who=MARI, **kw):
    pid = next(p["id"] for p in mgr(a, who).get(f"/api/v1/catalog/products?q={base_sku}").json() if p["sku"] == base_sku)
    return mgr(a, who).post(f"/api/v1/catalog/products/{pid}/variants",
                            {"label": label, "base_price_cents": price, **kw})


def make_oat_latte(a):
    """KOHV → KOHV-V1 "tavaline piim" 250, KOHV-V2 "kaerapiim" 300, both approved."""
    out = []
    for label, price in (("tavaline piim", 250), ("kaerapiim", 300)):
        r = variant(a, "KOHV", label, price)
        assert r.status_code == 201, r.text
        assert approve(a, r.json()["price_draft"]["id"]).status_code == 200
        out.append(r.json()["product"])
    return out


def test_a_variant_is_sold_only_after_its_price_is_approved_and_the_base_becomes_a_chooser(a):
    r = variant(a, "KOHV", "kaerapiim", 300)
    assert r.status_code == 201, r.text
    v = r.json()["product"]
    base_tax = till(a)["KOHV"]["tax_category"]
    assert (v["sku"], v["name"], v["variant_label"]) == ("KOHV-V1", f"{till(a)['KOHV']['name']} · kaerapiim", "kaerapiim")
    assert v["tax_category"] == base_tax and v["variant_of_id"] == a.product_id("KOHV")
    assert "KOHV-V1" not in till(a)                                     # draft price: sold nowhere
    assert till(a)["KOHV"]["variants"] is False                         # nothing to choose yet...
    assert approve(a, r.json()["price_draft"]["id"], who=MARI).status_code == 403   # four eyes
    assert approve(a, r.json()["price_draft"]["id"], who=JAAN).status_code == 200
    t = till(a)
    assert t["KOHV-V1"]["price_cents"] == 300 and t["KOHV-V1"]["variant_of_id"] == a.product_id("KOHV")
    assert t["KOHV"]["variants"] is True and t["KOHV"]["price_cents"] == 300   # "from" the variants
    card = mgr(a, MARI).get(f"/api/v1/catalog/products/{a.product_id('KOHV')}").json()
    assert [x["variant_label"] for x in card["variants"]] == ["kaerapiim"]


def test_the_base_is_refused_and_a_variant_sells_on_a_counter_sale_and_a_bill(a, app):
    tav, kaer = make_oat_latte(a)
    assert till(a)["KOHV"]["price_cents"] == 250                        # the lowest variant
    a.open_drawer()
    r = a.sell([("KOHV", 1)], 1000)
    assert r.status_code == 422 and r.json()["error"] == "variant_required"
    r = a.sell([("KOHV-V2", 2), ("SAI", 1)], 2000)
    assert r.status_code == 201, r.text
    assert {ln["name"] for ln in r.json()["lines"]} >= {kaer["name"]}
    o = open_order(a, "A1")
    r = set_lines(a, o, [("KOHV", 1)])
    assert r.status_code == 422 and r.json()["error"] == "variant_required"
    o = set_lines(a, a.get(f"/api/v1/orders/{o['id']}").json(), [("KOHV-V1", 1), ("KOHV-V2", 1)]).json()
    t = send(a, o).json()["ticket"]
    assert sorted(ln["name"] for ln in t["lines"]) == sorted([tav["name"], kaer["name"]])   # the cook sees it
    checks = recon(app)
    assert checks["R14.sale_prices"]["status"] == "ok", checks["R14.sale_prices"]


def test_a_bill_that_already_holds_the_base_stays_payable(a):
    o = set_lines(a, open_order(a, "A1"), [("KOHV", 1)]).json()          # before the variants existed
    make_oat_latte(a)
    from test_payments import bill, pay
    a.open_drawer()
    due = bill(a, o["id"])["total_cents"]
    assert pay(a, o["id"], "card", due, due).status_code == 201
    o2 = set_lines(a, open_order(a, "A2"), [("SAI", 1)]).json()
    r = set_lines(a, o2, [("SAI", 1), ("KOHV", 1)])                     # but no MORE of the base
    assert r.status_code == 422 and r.json()["error"] == "variant_required"


def test_bad_variants_are_refused(a):
    assert variant(a, "KOHV", "kaerapiim", 300).status_code == 201
    r = variant(a, "KOHV", "  KAERAPIIM ", 310)
    assert r.status_code == 409                                         # same name (case, spaces)
    assert variant(a, "KOHV", "", 300).status_code == 422
    assert variant(a, "KOHV", "x" * 61, 300).status_code == 422
    assert variant(a, "KOHV-V1", "suur", 400).status_code == 422        # no variants of a variant
    r = variant(a, "KOHV", "sojapiim", 300, sku="SAI")                   # an SKU already in use
    assert r.status_code == 409
    r = mgr(a, MARI).post("/api/v1/catalog/products/999999/variants", {"label": "x", "base_price_cents": 1})
    assert r.status_code == 404
    card = mgr(a, MARI).get(f"/api/v1/catalog/products/{a.product_id('KOHV')}").json()
    assert [x["variant_label"] for x in card["variants"]] == ["kaerapiim"]


def test_another_tenant_cannot_add_a_variant(a, b):
    """A till token never reaches it either (test_realms: wrong_realm)."""
    pid = a.product_id("KOHV")
    r = mgr(b, MARI).post(f"/api/v1/catalog/products/{pid}/variants", {"label": "kaerapiim", "base_price_cents": 300})
    assert r.status_code == 404
    assert mgr(a, MARI).get(f"/api/v1/catalog/products/{pid}").json()["variants"] == []
