"""What goods have cost, purchase by purchase (inventory T14): the same prices as "last prices", none twice."""

from datetime import timedelta

from test_inventory import KG, inv  # noqa: F401  (fixture)
from test_last_purchase_price import last, purchase


def history(inv, item="potato"):  # noqa: F811
    r = inv["m"].get(f"/api/v1/inventory/items/{inv[item]}/price-history")
    assert r.status_code == 200, r.text
    return [(x["doc_no"], x["unit_cost_micro"], x["change_bp"]) for x in r.json()["rows"]]


def paper(inv, kind, no, day, lines, **more):  # noqa: F811
    m = inv["m"]
    r = m.post("/api/v1/inventory/documents", {
        "supplier_id": inv["sup"], "doc_type": kind, "doc_no": no, "doc_date": day, "warehouse_id": inv["wh"], "freight_cents": 0,
        "lines": [{"item_id": inv["potato"], "qty_micro": q * KG, "net_cents": c, "vat_rate_bp": 2400} for q, c in lines], **more})
    assert r.status_code == 201, r.text
    assert m.post(f"/api/v1/inventory/documents/{r.json()['id']}/post").status_code == 200
    inv["settings"].clock.at += timedelta(minutes=1)
    return r.json()["id"]


def test_each_supplier_is_compared_with_itself(inv):  # noqa: F811
    other = inv["m"].post("/api/v1/inventory/suppliers", {"code": "TEINE", "name": "Teine"}).json()["id"]
    assert history(inv) == []
    purchase(inv, "A-1", "2026-03-01", 2000)                    # 2,00 a kilo
    purchase(inv, "B-1", "2026-03-02", 1000, sup=other)         # 1,00
    purchase(inv, "A-2", "2026-03-03", 2500, freight=900)       # 2,50: a quarter dearer; the freight is not the price
    purchase(inv, "B-2", "2026-03-04", 900, sup=other)
    purchase(inv, "A-3", "2026-03-05", 2500)
    purchase(inv, "A-0", "2026-02-01", 4000)                    # an older paper entered last stands in its own place
    purchase(inv, "A-9", "2026-03-06", 9999, post=False)
    assert history(inv) == [("A-3", 250_000_000, 0), ("B-2", 90_000_000, -1000), ("A-2", 250_000_000, 2500),
                            ("B-1", 100_000_000, None), ("A-1", 200_000_000, -5000), ("A-0", 400_000_000, None)]
    assert [x[2] for x in last(inv)] == [250_000_000, 90_000_000]


def test_a_note_and_its_invoice_are_one_purchase(inv):  # noqa: F811
    n = paper(inv, "delivery_note", "SL-1", "2026-03-01", [(10, 2000)])
    assert history(inv) == [("SL-1", 200_000_000, None)]
    paper(inv, "invoice", "AR-1", "2026-03-02", [(10, 2200)], matches_document_id=n)
    assert history(inv) == [("AR-1", 220_000_000, None)]


def test_one_invoice_of_two_notes_and_two_lines_of_one_paper(inv):  # noqa: F811
    a = paper(inv, "delivery_note", "SL-1", "2026-03-01", [(10, 2000)])
    b = paper(inv, "delivery_note", "SL-2", "2026-03-02", [(5, 1000)])
    m = inv["m"]
    r = m.post("/api/v1/inventory/documents", {
        "supplier_id": inv["sup"], "doc_type": "invoice", "doc_no": "AR", "doc_date": "2026-03-03", "warehouse_id": inv["wh"], "freight_cents": 0,
        "matches_document_ids": [a, b], "lines": [
            {"item_id": inv["potato"], "qty_micro": q * KG, "net_cents": c, "vat_rate_bp": 2400, "note_id": n} for q, c, n in ((10, 2000, a), (5, 1300, b))]})
    assert r.status_code == 201, r.text
    assert m.post(f"/api/v1/inventory/documents/{r.json()['id']}/post").status_code == 200
    assert history(inv) == [("AR", 220_000_000, None)]          # 33,00 for 15 kg


def test_a_long_history_says_that_there_is_more(inv, monkeypatch):  # noqa: F811
    from axar_pos import inventory
    monkeypatch.setattr(inventory, "PRICE_HISTORY", 2)
    for i in range(3):
        purchase(inv, f"A-{i}", f"2026-03-0{i + 1}", 2000 + 100 * i)
    r = inv["m"].get(f"/api/v1/inventory/items/{inv['potato']}/price-history").json()
    assert [x["doc_no"] for x in r["rows"]] == ["A-2", "A-1"] and r["more"] and r["rows"][1]["change_bp"] == 500
    assert inv["m"].get("/api/v1/inventory/items/999999/price-history").status_code == 404
