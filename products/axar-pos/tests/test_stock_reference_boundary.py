"""One 100-entry recipe plus a direct sale: exact source, no reference collision."""
from sqlalchemy import select, text

from axar_pos import worker
from axar_pos.models import SaleConsumptionPlan, StockMovement
from test_inventory import inv, deliver, run_worker, stock_of, KG  # noqa: F401
from test_purchase_cost_evidence import evidence


def setup_recipe(inv, size=100, same_item=True):
    m = inv["m"]
    bottle = m.post("/api/v1/inventory/items",
                    {"sku":"BOTTLE", "name":"Pudel", "kind":"resale", "uom":"pcs"})
    assert bottle.status_code == 201, bottle.text
    bottle = bottle.json()["id"]
    linked = m.post("/api/v1/inventory/sell-item", {"product_id":inv["supp2"], "item_id":bottle})
    assert linked.status_code == 200, linked.text
    lines = [{"item_id":inv["potato"], "qty_micro":10_000} for _ in range(size-1)]
    lines.append({"item_id":bottle if same_item else inv["potato"], "qty_micro":KG if same_item else 10_000})
    recipe = m.post("/api/v1/inventory/recipes", {
        "product_id":inv["supp"], "valid_from":"2026-03-10", "lines":lines})
    assert recipe.status_code == 201, recipe.text
    receipt = deliver(inv, extra_lines=[{"item_id":bottle, "qty_micro":10 * KG, "net_cents":1000,
                                        "vat_rate_bp":2400}])
    return bottle, receipt


def test_hundredth_recipe_component_and_same_direct_item_have_distinct_sources(a, inv):
    bottle, receipt = setup_recipe(inv)
    a.open_drawer(10000)
    sale = a.sell([("SUPP",1),("SUPP2",1)], 2480)
    assert sale.status_code == 201, sale.text
    sale_id = sale.json()["id"]
    run_worker(inv)
    assert stock_of(inv, bottle)["qty_micro"] == 8 * KG
    with inv["app"].state.request_factory() as s:
        from axar_pos.db import bind_tenant
        bind_tenant(s,"t-a")
        rows = list(s.scalars(select(StockMovement).where(StockMovement.tenant_id=="t-a",
            StockMovement.ref_id==sale_id, StockMovement.kind=="sale_consumption")))
    assert len(rows) == 101 and len({r.ref_line for r in rows}) == 101
    trace = inv["m"].get(f"/api/v1/admin/trace/sales/{sale_id}").json()
    bottle_sources = [r for r in trace["stock_movements"] if r["item_id"]==bottle]
    assert {(r["sale_line_no"],r["recipe_component_no"]) for r in bottle_sources} == {(1,100),(2,0)}
    assert trace["stock_cost_evidence"][0]["status"] == "verified_movements"

    # A late invoice covers both paths; refund exactly the direct item.
    invoice = deliver(inv, doc_no="INV", doc_type="invoice", matches=receipt,
        extra_lines=[{"item_id":bottle,"qty_micro":10*KG,"net_cents":2000,"vat_rate_bp":2400}])
    q = evidence(inv, invoice)
    assert (q["status"], q["stock_cents"],q["cogs_cents"],q["open_cents"]) == ("balanced",800,200,0)
    assert stock_of(inv,bottle)["value_cents"] == 1600
    body = {"register_id":a.register_id(), "reason":"avamata kaup",
            "lines":[{"line_no":2,"quantity":1,"disposition":"restock"}]}
    refund = inv["m"].post(f"/api/v1/sales/{sale_id}/refunds",body,headers={"Idempotency-Key":"return-probe-1"})
    assert refund.status_code == 201, refund.text
    run_worker(inv)
    run_worker(inv)
    st = stock_of(inv,bottle)
    assert (st["qty_micro"],st["value_cents"]) == (9*KG,1800)
    report = inv["m"].get("/api/v1/admin/reconciliation").json()
    r = next(x for x in report["checks"] if x["check"]=="R9.stock_consumption")
    assert r["status"]=="ok"
    trace = inv["m"].get(f"/api/v1/admin/trace/sales/{sale_id}").json()
    assert trace["late_cost"]["current_cogs_cents"] == 695


def test_component_reference_encoding_is_injective_at_document_and_recipe_boundaries():
    from axar_pos.stock_refs import component_ref, decode_component, MAX_LINE, MAX_INGREDIENT
    pairs = [(line,part) for line in range(1,101) for part in (0,1,99,100,101,9999)]
    pairs.extend([(200,0),(200,100),(MAX_LINE,99),(MAX_LINE,MAX_INGREDIENT)])
    keys = [component_ref(*pair) for pair in pairs]
    assert len(set(keys)) == len(keys)
    assert [decode_component(key) for key in keys] == pairs
    assert max(keys) < 2**31
    assert component_ref(1,99)==199 and component_ref(2,0)==200


def test_expanded_write_off_uses_distinct_component_references(a, inv):
    bottle, _ = setup_recipe(inv)
    body = {"warehouse_id":inv["wh"], "reason":"damaged",
            "lines":[{"product_id":inv["supp"],"quantity":1},{"item_id":bottle,"qty_micro":KG}]}
    r=inv["m"].post("/api/v1/inventory/write-offs",body,headers={"Idempotency-Key":"writeoff-100"})
    assert r.status_code==201,r.text
    data=r.json()
    assert data["value_cents"]==695
    assert len(data["lines"])==101 and len({ln["line_no"] for ln in data["lines"]})==101
    again=inv["m"].post("/api/v1/inventory/write-offs",body,headers={"Idempotency-Key":"writeoff-100"})
    assert again.status_code==200 and again.json()["id"]==data["id"]
    st=stock_of(inv,bottle)
    assert (st["qty_micro"],st["value_cents"])==(8*KG,800)


def old_collision(inv,sale_id,applied):
    """Simulate a legacy plan with the 100th ingredient at the next direct ref.
    Use different items: the old DB could store both and still appear balanced.
    """
    from axar_pos.stock_refs import component_ref
    old=component_ref(1,100)
    with inv["app"].state.admin_engine.begin() as s:
        s.execute(text("UPDATE sale_consumption_plans SET ref_line=200 WHERE sale_id=:sale AND ref_line=:old"),
                  {"sale":sale_id,"old":old})
        if applied:
            s.execute(text("UPDATE stock_movements SET ref_line=200 WHERE ref_id=:sale AND ref_line=:old "
                           "AND kind='sale_consumption'"),{"sale":sale_id,"old":old})


def test_legacy_colliding_plan_holds_unapplied_stock(a, inv):
    bottle,_=setup_recipe(inv,same_item=False)
    a.open_drawer(10000)
    sale=a.sell([("SUPP",1),("SUPP2",1)],2480).json()
    old_collision(inv,sale["id"],applied=False)
    outcomes=worker.run_once(inv["app"].state.request_factory,inv["settings"],"legacy-boundary")
    result=outcomes[("stock.consume","t-a")]
    assert result.failed or result.blocked
    assert stock_of(inv,bottle)["qty_micro"]==10*KG
    report=inv["m"].get("/api/v1/admin/reconciliation").json()
    check=next(c for c in report["checks"] if c["check"]=="R9.stock_consumption")
    assert check["status"]=="fail"
    assert any("ambiguous" in x["reason"] for x in check["problems"])


def test_already_applied_legacy_collision_is_not_credited_as_proven(a,inv):
    bottle,receipt=setup_recipe(inv,same_item=False)
    a.open_drawer(10000)
    sale_id=a.sell([("SUPP",1),("SUPP2",1)],2480).json()["id"]
    run_worker(inv)
    old_collision(inv,sale_id,applied=True)
    report=inv["m"].get("/api/v1/admin/reconciliation").json()
    check=next(c for c in report["checks"] if c["check"]=="R9.stock_consumption")
    assert check["status"]=="fail"
    trace=inv["m"].get(f"/api/v1/admin/trace/sales/{sale_id}").json()
    assert trace["stock_cost_evidence"][0]["status"]=="held"
    assert all(r["sale_line_no"] is None for r in trace["stock_movements"])
    # The actual stock remainder receives its share. Sold portion cannot be
    # attributed without unambiguous original provenance: retain open variance.
    invoice=deliver(inv,doc_no="LATE",net=6000,doc_type="invoice",matches=receipt,
        extra_lines=[{"item_id":bottle,"qty_micro":10*KG,"net_cents":2000,"vat_rate_bp":2400}])
    p=evidence(inv,invoice)
    assert (p["status"],p["stock_cents"],p["cogs_cents"],p["open_cents"])==("balanced_open",1800,0,200)
