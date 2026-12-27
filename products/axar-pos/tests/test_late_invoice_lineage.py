"""Owner gate 18.12: a late invoice price difference follows the goods (SQLite + PostgreSQL).

PRIME 18.12 (issue #60, comment 7833997958) found: 10 kg received at € 10.00, then 4 kg moved to a
second warehouse, 3 kg made into a semi-finished product, 3 kg left; nothing sold. The invoice says
€ 20.00. AXAR put € 3 on the 3 kg left and named the other € 7 cost of goods sold - 13 € stock and
7 € COGS without a sale. Expected (owner 09:41): 20 € stock value, 0 COGS, because the origin of every
kilogram is provable. When it is NOT provable (mixed stock going several ways, goods returned to the
supplier) the share is kept as an open price variance for a finance decision - never COGS, never a guess.

Every case also checks conservation: stock adjustment + COGS adjustment + open variance == difference.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from axar_pos.models import OutboxEvent, PriceVariance, StockBalance, StockMovement
from test_auth import settings, shop, world  # noqa: F401  (fixtures)

KG = 1_000_000
RECEIVED, NOTE_NET = 10 * KG, 1_000              # € 1.00 / kg on the delivery note
MOVED, INTO_BATCH, YIELD = 4 * KG, 3 * KG, 6 * KG  # 4 kg to the kiosk; 3 kg -> 6 pcs semi-finished


@pytest.fixture
def k(shop, world):
    adm = shop["adm"]
    w1 = adm.post("/api/v1/inventory/warehouses", {"location_id": shop["loc"], "code": "W1", "name": "Köögi ladu",
                                                   "is_default": True}).json()["id"]
    kiosk = adm.post("/api/v1/admin/locations", {"code": "KIOSK", "name": "Kiosk"}).json()
    pot = adm.post("/api/v1/inventory/items", {"sku": "KARTUL", "name": "Kartul", "kind": "ingredient",
                                               "uom": "kg"}).json()["id"]
    semi = adm.post("/api/v1/inventory/items", {"sku": "PUDER", "name": "Kartulipuder (pooltoode)",
                                                "kind": "finished", "uom": "pcs"}).json()["id"]
    sup = adm.post("/api/v1/inventory/suppliers", {"code": "TALU", "name": "Talu OÜ"}).json()["id"]
    r = adm.post("/api/v1/inventory/recipes", {"output_item_id": semi, "valid_from": "2026-01-01",
                                               "yield_micro": YIELD, "lines": [{"item_id": pot, "qty_micro": INTO_BATCH}]})
    assert r.status_code == 201, r.text
    return {"adm": adm, "w1": w1, "w2": kiosk["warehouses"][0]["id"], "pot": pot, "semi": semi, "sup": sup,
            "app": world.app}


def doc(k, no, qty, net, doc_type="delivery_note", matches=None):
    r = k["adm"].post("/api/v1/inventory/documents", {
        "supplier_id": k["sup"], "doc_type": doc_type, "doc_no": no, "doc_date": "2026-03-10",
        "warehouse_id": k["w1"], "freight_cents": 0, "matches_document_id": matches,
        "lines": [{"item_id": k["pot"], "qty_micro": qty, "net_cents": net, "vat_rate_bp": 2400}]})
    assert r.status_code == 201, r.text
    p = k["adm"].post(f"/api/v1/inventory/documents/{r.json()['id']}/post")
    assert p.status_code == 200, p.text
    return r.json()["id"]


def move(k, qty=MOVED, src="w1", dst="w2"):
    r = k["adm"].post("/api/v1/inventory/transfers", {"from_warehouse_id": k[src], "to_warehouse_id": k[dst],
                                                      "lines": [{"item_id": k["pot"], "qty_micro": qty}]},
                      {"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text


def produce(k):
    r = k["adm"].post("/api/v1/inventory/production", {"output_item_id": k["semi"], "warehouse_id": k["w1"],
                                                       "batches": 1}, {"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text


def bal(k, item, wh):
    with k["app"].state.session_factory() as s:
        b = s.get(StockBalance, {"item_id": k[item], "warehouse_id": k[wh]})
        return (b.qty_micro, b.value_cents) if b else (0, 0)


def effects(k, invoice):
    """(to stock, to COGS, open variance) written by the invoice, and the reconciliation."""
    with k["app"].state.session_factory() as s:
        mv = s.execute(select(func.coalesce(func.sum(StockMovement.value_cents), 0),
                              func.coalesce(func.sum(StockMovement.cogs_cents), 0))
                       .where(StockMovement.ref_id == invoice)).one()
        var = s.scalar(select(func.coalesce(func.sum(PriceVariance.amount_cents), 0))
                       .where(PriceVariance.document_id == invoice))
    r = k["adm"].get("/api/v1/inventory/reconciliation").json()
    assert r["ok"], r
    return int(mv[0]), int(mv[1]), int(var), r


def test_prime_case_moved_and_produced_goods_carry_the_difference_and_nothing_is_cogs(k):
    note = doc(k, "SL-1", RECEIVED, NOTE_NET)
    move(k)
    produce(k)
    assert bal(k, "pot", "w1") == (3 * KG, 300) and bal(k, "pot", "w2") == (4 * KG, 400)
    assert bal(k, "semi", "w1") == (YIELD, 300)
    inv = doc(k, "ARVE-1", RECEIVED, 2 * NOTE_NET, "invoice", note)               # € 20.00 in the end
    assert bal(k, "pot", "w1") == (3 * KG, 600)                                   # +3 € on the 3 kg left
    assert bal(k, "pot", "w2") == (4 * KG, 800)                                   # +4 € followed the transfer
    assert bal(k, "semi", "w1") == (YIELD, 600)                                   # +3 € into the semi-finished
    to_stock, to_cogs, open_var, r = effects(k, inv)
    assert (to_stock, to_cogs, open_var) == (1000, 0, 0)
    assert (r["stock_value_cents"], r["cogs_cents"], r["price_variance_open_cents"]) == (2000, 0, 0)
    assert k["adm"].get("/api/v1/inventory/price-variances").json() == []
    with k["app"].state.session_factory() as s:                                   # the kiosk screen is told
        ev = [e.payload for e in s.scalars(select(OutboxEvent).where(OutboxEvent.type == "stock.changed"))]
    assert any(f'"ref_id":"{inv}"' in p and f'"warehouse_id":{k["w2"]}' in p for p in ev), ev


def test_cheaper_invoice_is_split_to_the_cent_and_history_is_kept(k):
    note = doc(k, "SL-1", RECEIVED, NOTE_NET)
    move(k)
    produce(k)
    inv = doc(k, "ARVE-1", RECEIVED, NOTE_NET + 333, "invoice", note)             # odd cents: rounding
    to_stock, to_cogs, open_var, r = effects(k, inv)
    assert (to_stock, to_cogs, open_var) == (333, 0, 0)                            # nothing lost or created
    assert r["stock_value_cents"] == NOTE_NET + 333
    kinds = [x["kind"] for x in k["adm"].get(f"/api/v1/inventory/items/{k['pot']}/card").json()]
    assert kinds[:3] == ["receipt", "transfer_out", "transfer_in"] and "invoice_adjustment" in kinds


def test_mixed_stock_going_two_ways_is_an_open_variance_never_cogs(k):
    doc(k, "SL-0", 2 * KG, 200)                                                   # older stock was there
    note = doc(k, "SL-1", RECEIVED, NOTE_NET)
    move(k)
    produce(k)
    inv = doc(k, "ARVE-1", RECEIVED, 2 * NOTE_NET, "invoice", note)
    to_stock, to_cogs, open_var, r = effects(k, inv)
    # 5 kg still at W1 -> 5/10 of 10 € stays there; the other 5 € went two ways from mixed stock
    assert (to_stock, to_cogs, open_var) == (500, 0, 500)
    assert (r["cogs_cents"], r["price_variance_open_cents"]) == (0, 500)
    v = k["adm"].get("/api/v1/inventory/price-variances").json()
    assert [(x["document_id"], x["item_id"], x["amount_cents"], x["reason"]) for x in v] == [
        (inv, k["pot"], 500, "mixed_stock")]


def test_mixed_stock_going_one_way_is_followed(k):
    doc(k, "SL-0", 2 * KG, 200)
    note = doc(k, "SL-1", RECEIVED, NOTE_NET)
    move(k)                                                                       # the only way out: transfer
    inv = doc(k, "ARVE-1", RECEIVED, 2 * NOTE_NET, "invoice", note)
    to_stock, to_cogs, open_var, _ = effects(k, inv)
    assert (to_stock, to_cogs, open_var) == (1000, 0, 0)
    assert bal(k, "pot", "w1") == (8 * KG, 800 + 800)                            # 12-4 kg at avg 1 €; +8 € stays
    assert bal(k, "pot", "w2") == (4 * KG, 400 + 200)                             # 2 kg's share followed


def test_goods_returned_to_the_supplier_are_not_cogs(k):
    note = doc(k, "SL-1", RECEIVED, NOTE_NET)
    ret = k["adm"].post(f"/api/v1/inventory/documents/{note}/returns",
                        {"item_id": k["pot"], "qty_micro": 2 * KG, "return_no": "TAG-1"})
    assert ret.status_code == 201, ret.text
    inv = doc(k, "ARVE-1", RECEIVED, 2 * NOTE_NET, "invoice", note)
    to_stock, to_cogs, open_var, _ = effects(k, inv)
    assert (to_stock, to_cogs, open_var) == (800, 0, 200)
    assert k["adm"].get("/api/v1/inventory/price-variances").json()[0]["reason"] == "supplier_return"


def test_posting_the_invoice_again_writes_nothing_more(k):
    note = doc(k, "SL-1", RECEIVED, NOTE_NET)
    move(k)
    produce(k)
    inv = doc(k, "ARVE-1", RECEIVED, 2 * NOTE_NET, "invoice", note)
    again = k["adm"].post(f"/api/v1/inventory/documents/{inv}/post")
    assert again.status_code == 409 and again.json()["error"] == "already_posted"
    assert effects(k, inv)[:3] == (1000, 0, 0)


def test_open_variances_are_office_only_with_real_identities(k, shop):
    """Real PIN till session (not the header demo identity): the variance list is not for the till."""
    doc(k, "SL-0", 2 * KG, 200)
    note = doc(k, "SL-1", RECEIVED, NOTE_NET)
    move(k)
    produce(k)
    invoice = doc(k, "ARVE-1", RECEIVED, 2 * NOTE_NET, "invoice", note)
    assert [v["doc_no"] for v in k["adm"].get("/api/v1/inventory/price-variances").json()] == ["ARVE-1"]
    assert shop["till"].get("/api/v1/inventory/price-variances").status_code == 403
    path = f"/api/v1/inventory/documents/{invoice}/stock-entries?include_cost_evidence=true"
    assert k["adm"].get(path).json()["cost_evidence"]["status"] == "balanced_open"
    assert shop["till"].get(path).status_code == 403


def test_goods_moved_away_and_partly_back_carry_the_difference_per_warehouse(k):
    """PRIME 18.12 (#198 @ d7275d6): 10 kg / 10 € into W1, all 10 kg to W2, 4 kg back to W1, invoice 20 €, no sale.
    Oracle per warehouse: W1 4 kg / 8 €, W2 6 kg / 12 €. The old code put 4 € on W1 directly (its current 4 kg)
    and another 2.40 € via the return leg: W1 10.40 €, W2 9.60 € - the 20 € total and 0 COGS hid it."""
    note = doc(k, "SL-1", RECEIVED, NOTE_NET)
    move(k, RECEIVED)
    move(k, 4 * KG, "w2", "w1")
    assert bal(k, "pot", "w1") == (4 * KG, 400) and bal(k, "pot", "w2") == (6 * KG, 600)
    inv = doc(k, "ARVE-1", RECEIVED, 2 * NOTE_NET, "invoice", note)
    assert bal(k, "pot", "w1") == (4 * KG, 800)
    assert bal(k, "pot", "w2") == (6 * KG, 1200)
    to_stock, to_cogs, open_var, r = effects(k, inv)
    assert (to_stock, to_cogs, open_var) == (1000, 0, 0)
    assert (r["stock_value_cents"], r["cogs_cents"], r["price_variance_open_cents"]) == (2000, 0, 0)


def test_a_replacement_delivery_next_to_moved_goods_keeps_its_own_value(k):
    """PRIME 18.12: the invoiced 10 kg all went to W2, then another delivery of 4 kg / 4 € arrived at W1.
    The 4 kg at W1 are not the invoiced goods: W1 stays 4 kg / 4 €, W2 gets the whole +10 € (10 kg / 20 €)."""
    note = doc(k, "SL-1", RECEIVED, NOTE_NET)
    move(k, RECEIVED)
    doc(k, "SL-2", 4 * KG, 400)
    inv = doc(k, "ARVE-1", RECEIVED, 2 * NOTE_NET, "invoice", note)
    assert bal(k, "pot", "w1") == (4 * KG, 400)
    assert bal(k, "pot", "w2") == (RECEIVED, 2000)
    to_stock, to_cogs, open_var, r = effects(k, inv)
    assert (to_stock, to_cogs, open_var) == (1000, 0, 0)
    assert r["stock_value_cents"] == 2400
