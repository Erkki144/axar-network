"""F132: literal Estonian searches independent of database default collation."""
from sqlalchemy import select
from axar_pos.models import Item, Product
from axar_pos.search_text import literal_contains

INV = "/api/v1/inventory"
CAT = "/api/v1/catalog/products"


def new(r):
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_product_goods_and_paper_search_is_literal_and_case_insensitive(a, b, app):
    m, other = a.as_role("manager"), b.as_role("manager")
    names = [("PR-LIT", "Õunamahl 100%"), ("PR-FAKE", "Õunamahl 100X"),
             ("PR-UND", "Šokolaad_1"), ("PR-BARE", "ŠokolaadX1"),
             ("PR-AC", "ÄÖÜŽ")]
    item_ids = {}
    for sku, name in names:
        item_ids[sku] = new(m.post(INV + "/items", {
            "sku": sku, "name": name, "kind": "resale", "uom": "pcs"}))
        assert m.post(CAT, {"sku": sku, "name": name, "base_price_cents": 250}).status_code == 201
    new(other.post(INV + "/items", {
        "sku": "OTHER", "name": "Õunamahl 100%", "kind": "resale", "uom": "pcs"}))
    assert other.post(CAT, {"sku": "OTHER", "name": "Õunamahl 100%", "base_price_cents": 250}).status_code == 201
    for path in (INV + "/items", CAT):
        def found(q):
            r = m.get(path, params={"q":q})
            assert r.status_code == 200, r.text
            return {x["sku"] for x in r.json()}
        assert found("ÕUNA") == found("õuna") == {"PR-LIT","PR-FAKE"}
        assert found("šOKOLAAD") == {"PR-UND","PR-BARE"}
        assert found("äöüž") == {"PR-AC"}
        assert found("%") == {"PR-LIT"}
        assert found("_") == {"PR-UND"}
        assert found("PR-LIT") == {"PR-LIT"}
        assert found("OTHER") == set()
    place = a.get("/api/v1/registers").json()[0]["location"]["id"]
    warehouse = new(m.post(INV + "/warehouses", {
        "location_id": place, "code":"SEARCH-W", "name":"Testladu","is_default":True}))
    supplier = new(m.post(INV + "/suppliers", {"code":"SEARCH-S","name":"Äri_Õli"}))
    new(m.post(INV + "/documents", {
        "supplier_id":supplier,"doc_type":"delivery_note","doc_no":"ÕUNA%_1","doc_date":"2026-03-10",
        "warehouse_id":warehouse,"lines":[{"item_id":item_ids["PR-LIT"],"qty_micro":1_000_000,
                                           "net_cents":100,"vat_rate_bp":2400}]}))
    for q in ("õuna%_1", "ÄRI_ÕLI", "õunamahl 100%", "%", "_"):
        r = m.get(INV + "/documents", params={"q":q})
        assert r.status_code == 200 and [x["doc_no"] for x in r.json()] == ["ÕUNA%_1"], r.text

    # Even on CI with a Unicode locale, explicitly force the plain C collation
    # to prove this is independent of the database's default locale.
    with app.state.session_factory() as s:
        if s.get_bind().dialect.name == "postgresql":
            for model in (Item, Product):
                found = set(s.scalars(select(model.sku).where(
                    model.tenant_id == "t-a", literal_contains(s, model.name.collate("C"), "ÕUNA"))))
                assert found == {"PR-LIT", "PR-FAKE"}


def test_the_search_of_the_whole_office_finds_estonian_capitals_too(a, app):
    """Written after F132: on a database in the plain C locale the office search missed „ÕUNAMAHL“ for „õuna“."""
    m = a.as_role("owner")
    if app.state.admin_engine.dialect.name == "postgresql":
        with app.state.admin_engine.begin() as c:
            for table in ("products", "items"):
                c.exec_driver_sql(f'ALTER TABLE {table} ALTER COLUMN name TYPE varchar(120) COLLATE "C"')
    new(m.post(INV + "/items", {"sku": "K-1", "name": "Hapu ÕUNAMAHL", "kind": "resale", "uom": "pcs"}))
    for sku, name in (("T-1", "Hapu ÕUNAMAHL"), ("T-2", "ÕUNAMAHL")):
        assert m.post(CAT, {"sku": sku, "name": name, "base_price_cents": 250}).status_code == 201
    found = m.get("/api/v1/admin/search", params={"q": "õuna"}).json()
    assert [x["sku"] for x in found["products"]] == ["T-2", "T-1"]                 # begins with it first
    assert [x["sku"] for x in found["items"]] == ["K-1"]
