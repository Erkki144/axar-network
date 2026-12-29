"""C1: actual recipe/stock input, exact estimate, no ledger effect."""

from axar_pos import catering_preview
from axar_pos.models import Sale, StockMovement, ProductionBatch, OutboxEvent, FormAnswer
from sqlalchemy import select, func
from test_inventory import inv, deliver, recipe, stock_of  # noqa:F401

KG = 1_000_000


def body(inv, **changes):
    return {"warehouse_id": inv["wh"], "event_date": "2026-03-10", "guests": 20,
            "lines": [{"product_id": inv["supp"], "count": 1, "basis": "per_guest"}],
            "costs": {k: 0 for k in catering_preview.COST_CATEGORIES}, **changes}


def test_catering_menu_actual_recipe_and_cost_scope(inv):
    deliver(inv)
    recipe(inv)
    recipe(inv, per_portion=100_000, product="supp2")
    data = body(inv, lines=[{"product_id": inv["supp"], "count": 1},
                            {"product_id": inv["supp2"], "count": 10, "basis": "fixed"}],
                costs={**{k: 0 for k in catering_preview.COST_CATEGORIES}, "labour": 1200, "transport": 500})
    before = stock_of(inv, inv["potato"])
    def counts():
        with inv["app"].state.session_factory() as s:
            return tuple(s.scalar(select(func.count()).select_from(m)) for m in
                         (Sale, StockMovement, ProductionBatch, OutboxEvent, FormAnswer))
    ledgers_before = counts()
    # The server route is the actual Office entry point.
    response = inv["m"].post("/api/v1/inventory/catering/preview", data)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["status"] == "estimate_only"
    assert result["goods"][0]["required_micro"] == 5 * KG
    assert result["goods"][0]["shortage_micro"] == 0
    assert result["food_cost_cents"] == 2500
    assert result["net_cents"] == 30000 and result["vat_cents"] == 7200
    assert result["total_cost_cents"] == 4200 and result["estimated_result_cents"] == 25800
    assert not result["reserved"] and not result["capacity_checked"]
    assert stock_of(inv, inv["potato"]) == before
    assert inv["m"].post("/api/v1/inventory/catering/preview", data, headers={"X-Form-Key":"catering-preview-test"}).json() == result
    assert counts() == ledgers_before


def test_catering_missing_cost_is_not_zero(inv):
    recipe(inv)
    response = inv["m"].post("/api/v1/inventory/catering/preview", body(inv, costs={}))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["goods"][0]["shortage_micro"] == 4 * KG
    assert result["food_cost_cents"] is None
    assert result["estimated_result_cents"] is None and result["total_cost_cents"] is None
    assert set(result["missing_costs"]) == {*catering_preview.COST_CATEGORIES, "ingredient_cost"}


def test_catering_tenant_and_strict_input(inv, b):
    endpoint = "/api/v1/inventory/catering/preview"
    assert b.as_role("manager").post(endpoint, body(inv)).status_code == 404
    assert inv["m"].post(endpoint, body(inv, guests=1.5)).status_code == 422
    assert inv["m"].post(endpoint, body(inv, guests=True)).status_code == 422
    assert inv["m"].post(endpoint, body(inv, event_date="2020-03-10")).status_code == 422


def test_catering_future_recipe_current_stock_and_line_pricing(inv):
    deliver(inv)
    recipe(inv)
    changed=inv["m"].post("/api/v1/inventory/recipes", {
        "product_id":inv["supp"], "valid_from":"2026-03-11",
        "lines":[{"item_id":inv["potato"],"qty_micro":300000}]})
    assert changed.status_code==201,changed.text
    data=body(inv,event_date="2026-03-11",guests=96,lines=[
        {"product_id":inv["supp"],"count":1,"proposed_unit_gross_cents":4340}])
    response=inv["m"].post("/api/v1/inventory/catering/preview",data)
    assert response.status_code==200,response.text
    r=response.json()
    assert r["menu"][0]["components"][0]["recipe_version"]==2
    assert r["menu"][0]["quantity"]==96
    assert r["goods"][0]["required_micro"]==28_800_000
    assert r["goods"][0]["shortage_micro"]==18_800_000
    assert r["food_cost_cents"]==14400
    assert r["net_cents"]==336000
    assert r["gross_cents"]==416640
    assert r["menu"][0]["price_source"]=="manual_estimate"
    assert stock_of(inv,inv["potato"])["qty_micro"]==10*KG


def test_catering_no_stock_source_cannot_assert_profit(inv):
    r=inv["m"].post("/api/v1/inventory/catering/preview",body(inv))
    assert r.status_code==200,r.text
    r=r.json()
    assert r["menu"][0]["source_missing"]
    assert r["goods"]==[] and r["food_cost_cents"] is None
    assert r["estimated_result_cents"] is None
    assert r["missing_costs"]==["stock_source"]


def test_catering_current_price_approved_at_exact_clock_is_available(a, inv, clock):
    from test_catalog_pricing import approve, propose
    from datetime import timedelta
    # The current clock is also the approval moment; no offline historic cutoff.
    deliver(inv)
    recipe(inv)
    clock.at += timedelta(hours=1)  # 13:00 local, after default noon
    price=propose(a,inv["supp"],2480)
    assert approve(a,price["id"]).status_code==200
    r=inv["m"].post("/api/v1/inventory/catering/preview",body(inv))
    assert r.status_code==200,r.text
    result=r.json()
    assert result["menu"][0]["price_version"]==price["id"]
    assert result["gross_cents"]==49600 and result["net_cents"]==40000
    from zoneinfo import ZoneInfo
    assert result["price_at"]==clock.at.astimezone(ZoneInfo("Europe/Tallinn")).isoformat()


def test_catering_requires_choice_of_real_variant(a, inv):
    from test_product_variants import variant
    from test_catalog_pricing import approve
    deliver(inv)
    recipe(inv)
    v=variant(a,"SUPP","Väike portsjon",1240)
    assert v.status_code==201,v.text
    assert approve(a,v.json()["price_draft"]["id"]).status_code==200
    endpoint="/api/v1/inventory/catering/preview"
    r=inv["m"].post(endpoint,body(inv))
    assert r.status_code==422 and r.json()["error"]=="variant_required",r.text
    r=inv["m"].post(endpoint,body(inv,lines=[{"product_id":v.json()["product"]["id"],"count":1}]))
    assert r.status_code==200,r.text
    assert r.json()["menu"][0]["product_id"]==v.json()["product"]["id"]


def test_catering_refuses_to_round_display_quantity_outside_exact_range(inv):
    from axar_pos.models import StockBalance
    deliver(inv)
    recipe(inv)
    with inv["app"].state.session_factory.begin() as s:
        bal=s.scalar(select(StockBalance).where(StockBalance.tenant_id=="t-a",StockBalance.item_id==inv["potato"]))
        bal.qty_micro=2**53+1
    r=inv["m"].post("/api/v1/inventory/catering/preview",body(inv))
    assert r.status_code==422,r.text

def test_catering_meta_and_exact_display_contract(inv):
    from pytest import raises
    from axar_pos.inventory import InvalidInventory
    result=inv["m"].get("/api/v1/inventory/catering/meta")
    assert result.status_code==200 and {k:result.json()[k] for k in ("today","timezone","whole_company")}=={"today":"2026-03-10","timezone":"Europe/Tallinn","whole_company":True}
    assert catering_preview._browser_int(2**53-1)==2**53-1
    with raises(InvalidInventory):
        catering_preview._browser_int(2**53)
