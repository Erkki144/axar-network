"""F119 (owner 26.12): the manager of one place sees how much goods the other places have, but not what they cost.

The manager runs L1. The harbour and the island are other places; their goods cost sums that appear nowhere else, so
any of them in an answer is a leak. ``test_no_answer_...`` asks every address the server has, also one added later."""

from __future__ import annotations

import re
import uuid

import pytest
from sqlalchemy import select

from axar_pos.events import run_consumer
from axar_pos.models import StockBalance, StockMovement
from test_auth import open_drawer, settings, shop, world  # noqa: F401  (fixtures)
from test_office_places import manager_office

KG = 1_000_000
I = "/api/v1/inventory"  # noqa: E741
# Not asked: the live stream never ends. What it carries is checked in the outbox below.
SKIP = {"/api/v1/events/stream"}


def ok(r):
    assert r.status_code in (200, 201), r.text
    return r.json()


def key():
    return {"Idempotency-Key": str(uuid.uuid4())}


@pytest.fixture
def three(shop, world):  # noqa: F811
    adm = shop["adm"]
    k = {"adm": adm, "world": world, "docs": [], "own": ok(adm.post(f"{I}/warehouses", {
        "location_id": shop["loc"], "code": "W1", "name": "Oma ladu", "is_default": True}))["id"]}
    for name, code in (("far", "SADAM"), ("isle", "SAAR")):
        place = ok(adm.post("/api/v1/admin/locations", {"code": code, "name": code.title()}))
        k[name], k[name + "_loc"] = place["warehouses"][0]["id"], place["id"]
    k["supplier"] = ok(adm.post(f"{I}/suppliers", {"code": "TALU", "name": "Talu"}))["id"]
    k["meat"] = ok(adm.post(f"{I}/items", {"sku": "LIHA", "name": "Liha", "kind": "ingredient", "uom": "kg"}))["id"]
    k["pie"] = ok(adm.post(f"{I}/items", {"sku": "PIRUKAS", "name": "Pirukas", "kind": "finished", "uom": "pcs"}))["id"]
    buy(k, "own", 10, 50_00)                                     # 5 euros a kilo at home
    buy(k, "far", 13, 9_7331)                                    # about 74.87 in the harbour
    ok(adm.post(f"{I}/recipes", {"output_item_id": k["pie"], "valid_from": "2026-01-01", "yield_micro": 10 * KG,
                                 "lines": [{"item_id": k["meat"], "qty_micro": KG}]}))
    k["product"] = next(p["id"] for p in ok(adm.get(f"{I}/offers")) if p["sku"] == "KOHV")
    ok(adm.post(f"{I}/recipes", {"product_id": k["product"], "valid_from": "2026-01-01", "yield_micro": KG,
                                 "lines": [{"item_id": k["meat"], "qty_micro": KG // 5}]}))
    k["batch_own"], k["batch_far"] = (ok(adm.post(f"{I}/production", {
        "output_item_id": k["pie"], "warehouse_id": k[w], "batches": 2}, key()))["id"] for w in ("own", "far"))
    k["away"] = ok(adm.post(f"{I}/transfers", {"from_warehouse_id": k["far"], "to_warehouse_id": k["isle"],
                                               "lines": [{"item_id": k["meat"], "qty_micro": 3 * KG}]}, key()))["id"]
    ok(adm.post(f"{I}/write-offs", {"warehouse_id": k["far"], "reason": "spoiled",
                                    "lines": [{"item_id": k["meat"], "qty_micro": KG}]}, key()))
    # In the harbour one coffee was sold, and the goods were counted.
    reg = ok(adm.post("/api/v1/admin/registers", {"location_id": k["far_loc"], "code": "SR1", "name": "Sadama kassa"}))["id"]
    world.ids[("t-a", "SADAM")], world.ids[("t-a", "SADAM", "R1")] = k["far_loc"], reg
    kai = world.staff(adm, "Kai", [("cashier", k["far_loc"])], "5162")
    till = world.till(world.device(adm, loc="SADAM", reg="R1"), kai, "5162")
    k["drawer"], k["till"] = open_drawer(till, reg)["id"], reg
    k["sale"] = ok(till.sell(reg))["id"]
    run_consumer(world.app.state.request_factory, "stock.consume", "t-a", worker="proof", now=world.clock())
    count = ok(adm.post(f"{I}/counts", {"warehouse_id": k["far"]}))["id"]
    ok(adm.put(f"{I}/counts/{count}/lines", {"lines": [{"item_id": k["meat"], "counted_qty_micro": 2 * KG}]}))
    ok(adm.post(f"{I}/counts/{count}/post", {}))
    k["count"] = count
    k["m"] = manager_office(shop, world, shop["manager"])
    return k


def buy(k, wh, kilos, net):
    d = ok(k["adm"].post(f"{I}/documents", {
        "supplier_id": k["supplier"], "doc_type": "invoice", "doc_no": f"{wh}-{kilos}", "doc_date": "2026-03-10",
        "warehouse_id": k[wh], "lines": [{"item_id": k["meat"], "qty_micro": kilos * KG, "net_cents": net, "vat_rate_bp": 2400}]}))
    ok(k["adm"].post(f"{I}/documents/{d['id']}/post"))
    k["docs"].append(d["id"])


def secrets(k):
    """Every sum that belongs to the other places, and the sums of all places together."""
    away = (k["far"], k["isle"])
    with k["world"].app.state.session_factory() as s:
        m = s.scalars(select(StockMovement).where(StockMovement.warehouse_id.in_(away))).all()
        b = s.scalars(select(StockBalance)).all()
        out = {x for r in m for x in (r.value_cents, r.cogs_cents)}
        out |= {x for r in b if r.warehouse_id in away for x in (r.value_cents, r.last_unit_cost_micro)}
        out.add(sum(r.value_cents for r in b))
    out = {abs(x) for x in out}
    assert len(out) > 6 and all(x == 0 or x > 1000 for x in out), out      # nothing that could be an id by chance
    return out - {0}


def found(answer, sums):
    text = answer.text
    whole = {int(x) for x in re.findall(r"\d+", text)}
    money = {int(a + b) for a, b in re.findall(r"(\d+)[.,](\d\d)\b", text)}
    return sums & (whole | money)


def test_no_answer_to_a_place_manager_carries_a_cost_of_another_place(three):
    k, sums = three, secrets(three)
    ids = {"item_id": [k["meat"], k["pie"]], "document_id": k["docs"], "batch_id": [k["batch_own"], k["batch_far"]],
           "product_id": [k["product"]], "supplier_id": [k["supplier"]], "warehouse_id": [k["own"], k["far"]],
           "location_id": [k["far_loc"]], "count_id": [k["count"]], "sale_id": [k["sale"]], "drawer_id": [k["drawer"]],
           "register_id": [k["till"]]}
    asked, leaks, owner_sees = set(), [], set()
    for path, way in k["world"].app.openapi()["paths"].items():
        if "get" not in way or path in SKIP:
            continue
        holes = re.findall(r"{(\w+)}", path)
        if any(h not in ids for h in holes):
            continue
        need = [p["name"] for p in way["get"].get("parameters", []) if p["in"] == "query" and p["name"] in ids]
        urls = [path]
        for h in holes:
            urls = [u.replace("{%s}" % h, str(x)) for u in urls for x in ids[h]]
        urls += [f"{u}?{n}={x}" for u in list(urls) for n in need for x in ids[n]]
        for u in urls:
            r = k["m"].get(u)
            assert r.status_code < 500, (u, r.text)
            if r.status_code == 200:
                asked.add(path)
                if hit := found(r, sums):
                    leaks.append((u, sorted(hit)))
            if found(k["adm"].get(u), sums):
                owner_sees.add(path)
    assert not leaks
    assert {f"{I}/{x}" for x in ("stock", "items/{item_id}/card", "transfers", "production")} <= asked
    # The search does find them: the owner is told every one of these sums.
    assert {f"{I}/{x}" for x in ("stock", "items/{item_id}/card", "transfers", "production", "reconciliation",
                                 "write-offs", "documents", "counts/{count_id}")} <= owner_sees
    assert "/api/v1/admin/trace/sales/{sale_id}" in owner_sees


def test_the_quantities_of_the_other_places_stay_and_the_own_costs_too(three):
    k = three
    mine, all_ = ok(k["m"].get(f"{I}/stock")), ok(k["adm"].get(f"{I}/stock"))
    part = ("item_id", "warehouse_id", "qty_micro", "negative")
    assert [[r[x] for x in part] for r in mine] == [[r[x] for x in part] for r in all_] and len(mine) == 5
    for a, b in zip(mine, all_):
        assert a == (b if a["warehouse_id"] == k["own"] else {**b, "value_cents": None, "unit_cost_micro": None})
    mine, all_ = (ok(k[w].get(f"{I}/items/{k['meat']}/card")) for w in ("m", "adm"))
    assert {r["warehouse_id"] for r in mine} == {k["own"], k["far"], k["isle"]}
    for a, b in zip(mine, all_, strict=True):
        assert a == (b if a["warehouse_id"] == k["own"] else {**b, "value_cents": None, "cogs_cents": None})
    batches = {b["id"]: (b["cost_cents"], b["unit_cost_cents"]) for b in ok(k["m"].get(f"{I}/production"))}
    assert batches == {k["batch_own"]: (1000, 50), k["batch_far"]: (None, None)}


def test_goods_that_came_from_or_went_to_another_place_are_the_managers_own_business(three):
    """What arrived is worth that sum in the own warehouse now; only a move between two other places is not theirs."""
    k = three
    came = ok(k["adm"].post(f"{I}/transfers", {"from_warehouse_id": k["isle"], "to_warehouse_id": k["own"],
                                               "lines": [{"item_id": k["meat"], "qty_micro": KG}]}, key()))
    went = ok(k["m"].post(f"{I}/transfers", {"from_warehouse_id": k["own"], "to_warehouse_id": k["far"],
                                             "lines": [{"item_id": k["meat"], "qty_micro": KG}]}, key()))
    assert came["value_cents"] and went["value_cents"]
    rows = {t["id"]: t for t in ok(k["m"].get(f"{I}/transfers"))}
    assert (rows[came["id"]], rows[went["id"]]) == (came, went)
    hidden = rows[k["away"]]
    assert hidden["value_cents"] is None and [(x["qty_micro"], x["value_cents"]) for x in hidden["lines"]] == [(3 * KG, None)]


def test_the_live_cost_of_a_recipe_is_counted_with_the_own_warehouse(three):
    k = three
    body = {"product_id": k["product"], "lines": [{"item_id": k["meat"], "qty_micro": KG // 5}]}
    assert ok(k["m"].post(f"{I}/recipes/preview", body))["cost_per_unit_cents"] == 100          # 0.2 kg x 5 euros
    assert ok(k["adm"].post(f"{I}/recipes/preview", body))["cost_per_unit_cents"] > 1000        # the dearest place
    used, = [x for x in ok(k["m"].get(f"{I}/items/{k['meat']}/used-in"))["recipes"] if x["product_id"]]
    same = {"lines": [{"recipe_id": used["recipe_id"], "item_id": k["meat"], "qty_micro": KG // 5}]}
    assert ok(k["m"].post(f"{I}/items/{k['meat']}/used-in/preview", same))[0]["then"]["cost_cents"] == 100
    assert ok(k["adm"].post(f"{I}/items/{k['meat']}/used-in/preview", same))[0]["then"]["cost_cents"] > 1000
    only_there = ok(k["adm"].post(f"{I}/items", {"sku": "KALA", "name": "Kala", "kind": "ingredient", "uom": "kg"}))["id"]
    k["meat"] = only_there
    buy(k, "far", 7, 8_8887)
    line = ok(k["m"].post(f"{I}/recipes/preview", {"lines": [{"item_id": only_there, "qty_micro": KG}]}))["lines"][0]
    assert (line["cost_cents"], line["unit_cost_micro"], line["no_cost_yet"]) == (0, 0, True)


def test_sums_of_the_whole_company_are_for_the_whole_company(three):
    k = three
    for what in ("reconciliation", "margin"):
        assert k["m"].get(f"{I}/{what}").status_code == 403
        assert k["adm"].get(f"{I}/{what}").status_code == 200


def test_the_bank_and_the_invoices_of_the_company_are_not_for_a_place_manager(shop, world):
    """F127 (owner 27.12): every address of the tab "Ülekanded", also one added later."""
    adm = shop["adm"]
    m = manager_office(shop, world, shop["manager"])
    line = {"bank_tx_id": "TX-1", "booked_date": "2026-03-10", "amount_cents": 700, "reference": "", "payer": "Naaber"}
    ok(adm.post("/api/v1/receivables/bank-import", {"lines": [line]}))
    row = ok(adm.get("/api/v1/receivables/bank-transactions"))[0]
    body = {"bank-import": {"lines": [{**line, "bank_tx_id": "TX-2"}]},
            "decisions": {"version": row["version"], "note": "Tagastatud"}}
    asked = 0
    for route in list(world.app.routes):
        path = getattr(route, "path", "")
        if not path.startswith("/api/v1/receivables/"):
            continue
        url, last = path.replace("{line_id}", str(row["id"])), path.rsplit("/", 1)[-1]
        for method in route.methods - {"HEAD"}:
            r = m.get(url) if method == "GET" else m.post(url, body[last], key())
            assert (r.status_code, r.json()["message"]) == (403, "bank money is for the owner or a tenant-wide manager"), path
            asked += 1
    assert asked >= 6
    assert ok(adm.get("/api/v1/receivables/bank-transactions")) == [row]           # nothing was decided or imported
    ok(adm.post(f"/api/v1/receivables/bank-transactions/{row['id']}/decisions", body["decisions"], key()))
    chief = adm.post("/api/v1/admin/staff", {"display_name": "Juhataja", "roles": [{"role": "manager", "location_id": None}]}).json()["id"]
    assert manager_office(shop, world, chief, login="juhataja").get("/api/v1/receivables/summary").status_code == 200
