"""Office invoice log (P1-6): every invoice with its number, filters, status, credit notes,
transfer invoice link and CSV. Read-only: the invoice itself is never changed by a refund.
Runs on SQLite and PostgreSQL."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import update

from axar_pos.models import Sale
from test_device_journal import series

DAY = "2026-03-10"


def log(api, **params):
    r = api.get("/api/v1/admin/sales", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def open_bill(a, sku="KOHV", qty=4):
    table = a.get("/api/v1/tables").json()[0]["id"]
    o = a.post(f"/api/v1/tables/{table}/order").json()
    o = a.put(f"/api/v1/orders/{o['id']}/lines",
              {"version": o["version"], "lines": [{"product_id": a.product_id(sku), "quantity": qty}]}).json()
    return o


def test_invoice_log_lists_the_days_invoices_with_numbers_people_and_totals(a):
    m = a.as_role("manager")
    a.open_drawer(register="R1"); a.open_drawer(register="R2")
    s1 = a.sell([("KOHV", 2)], 1000, register="R1").json()
    s2 = a.sell([("RAAMAT", 1)], 2000, register="R2").json()
    rep = log(m, date_from=DAY, date_to=DAY)
    assert (rep["date_from"], rep["date_to"], rep["receipt"]) == (DAY, DAY, None)
    assert rep["total"] == 2 and rep["has_more"] is False and len(rep["sales"]) == 2
    assert [x["receipt_no"] for x in rep["sales"]] == [s2["receipt_no"], s1["receipt_no"]]   # newest first
    x = next(v for v in rep["sales"] if v["id"] == s1["id"])
    assert (x["receipt_label"], x["register_receipt_no"], x["receipt_no"]) == (None, 1, s1["receipt_no"])
    assert (x["register"]["code"], x["register"]["name"]) == ("R1", "Kassa 1")
    assert x["location"]["name"] == "Kohvik A kesklinn"
    assert (x["cashier_id"], x["cashier_name"]) == ("kassa1", "kassa1")
    assert (x["payment_method"], x["status"], x["refunds"], x["customer_invoices"]) == ("cash", "paid", [], [])
    assert [(ln["name"], ln["quantity"], ln["gross_cents"], ln["vat_rate_bp"]) for ln in x["lines"]] == [
        ("Kohv", 2, 500, 2400)]
    daily = a.get("/api/v1/reports/daily", params={"business_date": DAY}).json()
    assert rep["totals"] == {"count": daily["sale_count"], "net_cents": daily["net_cents"],
                             "vat_cents": daily["vat_cents"], "total_cents": daily["total_cents"],
                             "refunded_cents": 0, "refund_count": 0}
    assert rep["totals"]["count"] == 2


def test_series_label_is_printed_and_found_from_any_day(a, app):
    m = a.as_role("manager")
    a.open_drawer()
    assert series(a, "R1", prefix="K1", next_number=100).status_code == 200
    sale = a.sell([("KOHV", 1)], 500).json()
    assert sale["receipt_label"] == "K1-000100"
    with app.state.session_factory() as s:
        s.execute(update(Sale).where(Sale.id == sale["id"])
                  .values(business_date=date.fromisoformat(DAY) - timedelta(days=1)))
        s.commit()
    assert log(m, date_from=DAY, date_to=DAY)["sales"] == []                   # yesterday is not today's log
    for q in ("K1-000100", "k1-000100", " K1-000100 ", "1", "#1"):
        rep = log(m, receipt=q)
        assert [x["id"] for x in rep["sales"]] == [sale["id"]], q
        assert (rep["date_from"], rep["date_to"], rep["receipt"]) == (None, None, q.strip())
        assert rep["sales"][0]["receipt_label"] == "K1-000100"
    for q in ("K1-000101", "999", "%", "_", "1; DROP TABLE sales", "1 2"):
        assert log(m, receipt=q)["sales"] == [], q
    assert m.get("/api/v1/admin/sales", params={"receipt": "x" * 33}).status_code == 422


def test_refunds_are_credit_notes_linked_to_the_original_invoice(a):
    m = a.as_role("manager")
    a.open_drawer()
    sale = a.sell([("KOHV", 2), ("SAI", 1)], 1000).json()
    r1 = m.refund(sale["id"], [(1, 1)])
    assert r1.status_code == 201, r1.text
    rep = log(m, date_from=DAY, date_to=DAY)
    x = rep["sales"][0]
    assert x["status"] == "partially_refunded" and x["total_cents"] == sale["total_cents"]
    assert [(r["refund_no"], r["total_cents"], r["reason"], r["payment_method"]) for r in x["refunds"]] == [
        (r1.json()["refund_no"], 250, "klient tagastas", "cash")]
    assert (x["refunded_cents"], rep["totals"]["refunded_cents"], rep["totals"]["refund_count"]) == (250, 250, 1)
    assert [s["id"] for s in log(m, date_from=DAY, date_to=DAY, status="partially_refunded")["sales"]] == [sale["id"]]
    assert log(m, date_from=DAY, date_to=DAY, status="paid")["sales"] == []
    r2 = m.refund(sale["id"], [(1, 1), (2, 1)])
    assert r2.status_code == 201, r2.text
    rep = log(m, date_from=DAY, date_to=DAY, status="refunded")
    x = rep["sales"][0]
    assert x["status"] == "refunded" and len(x["refunds"]) == 2
    assert x["refunded_cents"] == sum(r["total_cents"] for r in x["refunds"]) == 250 + 449
    assert x["total_cents"] == sale["total_cents"]                             # the original invoice never changes
    assert log(m, date_from=DAY, date_to=DAY, status="partially_refunded")["sales"] == []
    assert log(m, date_from=DAY, date_to=DAY, status="paid")["sales"] == []


def test_transfer_invoice_is_linked_and_found_by_invoice_or_reference(a):
    m = a.as_role("manager")
    a.open_drawer()
    o = open_bill(a)
    bill = a.get(f"/api/v1/orders/{o['id']}/bill").json()
    r = a.post(f"/api/v1/orders/{o['id']}/payments",
               {"method": "transfer", "register_id": a.register_id(), "expected_total_cents": bill["total_cents"],
                "amount_cents": bill["total_cents"], "customer_name": "OÜ Puuviljad", "customer_code": "12345678"},
               headers={"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text
    sale_id = r.json()["bill"]["sale_id"]
    assert sale_id
    inv = next(i for i in m.get("/api/v1/receivables/invoices").json() if i["customer_name"] == "OÜ Puuviljad")
    rep = log(m, date_from=DAY, date_to=DAY)
    x = next(v for v in rep["sales"] if v["id"] == sale_id)
    assert x["payment_method"] == "transfer" and x["status"] == "paid"
    assert [(i["invoice_no"], i["reference_no"], i["status"], i["outstanding_cents"], i["customer_name"])
            for i in x["customer_invoices"]] == [
        (inv["invoice_no"], inv["reference_no"], "issued", inv["amount_cents"], "OÜ Puuviljad")]
    for q in (str(inv["invoice_no"]), inv["reference_no"], inv["reference_no"].lower()):
        found = log(m, receipt=q)
        assert [v["id"] for v in found["sales"]] == [sale_id], q
        assert found["sales"][0]["customer_invoices"][0]["invoice_no"] == inv["invoice_no"]


def test_filters_paging_and_bad_input(a):
    m = a.as_role("manager")
    a.open_drawer(register="R1"); a.open_drawer(register="R2")
    s1 = a.sell([("KOHV", 1)], 500, register="R1").json()
    s2 = a.sell([("KOHV", 2)], 1000, register="R1").json()
    s3 = a.sell([("RAAMAT", 1)], 2000, register="R2").json()
    r1 = a.register_id("R1")
    loc1 = a.get("/api/v1/registers").json()[0]["location"]["id"]
    assert [x["id"] for x in log(m, date_from=DAY, date_to=DAY, register_id=r1)["sales"]] == [s2["id"], s1["id"]]
    # Both tills of the fixture are at the same place, so the place filter keeps all three.
    assert [x["id"] for x in log(m, date_from=DAY, date_to=DAY, location_id=loc1)["sales"]] == [
        s3["id"], s2["id"], s1["id"]]
    assert [x["id"] for x in log(m, date_from=DAY, date_to=DAY, payment_method="cash")["sales"]] == [
        s3["id"], s2["id"], s1["id"]]
    assert log(m, date_from=DAY, date_to=DAY, payment_method="card")["sales"] == []

    page1 = log(m, date_from=DAY, date_to=DAY, limit=2)
    assert (page1["total"], len(page1["sales"]), page1["has_more"]) == (3, 2, True)
    page2 = log(m, date_from=DAY, date_to=DAY, limit=2, offset=2)
    assert (page2["total"], len(page2["sales"]), page2["has_more"]) == (3, 1, False)
    assert [x["id"] for x in page1["sales"] + page2["sales"]] == [s3["id"], s2["id"], s1["id"]]
    assert page1["totals"]["count"] == 3 and page2["totals"]["count"] == 3    # totals cover the whole filter

    for params in ({"date_from": DAY, "date_to": "2026-03-09"},
                   {"date_from": "2025-01-01", "date_to": DAY},
                   {"date_from": "nonsense"},
                   {"date_from": DAY, "date_to": DAY, "payment_method": "bitcoin"},
                   {"date_from": DAY, "date_to": DAY, "status": "open"},
                   {"date_from": DAY, "date_to": DAY, "format": "xml"},
                   {"date_from": DAY, "date_to": DAY, "limit": 501},
                   {"date_from": DAY, "date_to": DAY, "offset": -1}):
        assert m.get("/api/v1/admin/sales", params=params).status_code == 422, params
    assert m.get("/api/v1/admin/sales", params={"date_from": "2026-01-01", "date_to": "2026-04-01"}).status_code == 200
    assert m.get("/api/v1/admin/sales", params={"date_from": DAY, "date_to": DAY, "register_id": 9999}).status_code == 404
    assert m.get("/api/v1/admin/sales", params={"date_from": DAY, "date_to": DAY, "location_id": 9999}).status_code == 404


def test_csv_export_has_numbers_totals_and_credit_notes(a):
    m = a.as_role("manager")
    a.open_drawer()
    assert series(a, "R1", prefix="K1", next_number=7).status_code == 200
    sale = a.sell([("KOHV", 2)], 1000).json()                                  # 5,00 €
    assert m.refund(sale["id"], [(1, 1)]).status_code == 201                   # credit note 2,50 €
    r = m.get("/api/v1/admin/sales", params={"date_from": DAY, "date_to": DAY, "format": "csv"})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    assert "arved-2026-03-10-2026-03-10.csv" in r.headers["content-disposition"]
    lines = r.text.lstrip("\ufeff").splitlines()
    assert lines[0].split(";")[:4] == ["Arve number", "Üldnumber", "Kuupäev", "Kellaaeg"]
    cols = lines[1].split(";")
    assert cols[:3] == ["K1-000007", str(sale["receipt_no"]), "10.03.2026"]
    assert cols[4:8] == ["Kohvik A kesklinn", "Kassa 1", "kassa1", "Sularaha"]
    assert cols[8:13] == ["4,03", "0,97", "5,00", "Osaliselt tagastatud", ""]
    assert cols[13] == str(m.get(f"/api/v1/sales/{sale['id']}/refunds").json()[0]["refund_label"]) == "K1-000007/T1"
    assert (cols[17], cols[18]) == ("Arve", "10.03.2026")
    note = lines[2].split(";")                                                 # the credit note is a row of its own
    assert (note[0], note[8:13], note[17:]) == ("K1-000007/T1", ["-2,01", "-0,49", "-2,50", "", "K1-000007"],
                                                ["Kreeditarve", "10.03.2026"])
    assert len(lines) == 3


def test_another_company_sees_none_of_it(a, b):
    a.open_drawer()
    a.sell([("KOHV", 1)], 500)
    assert log(a.as_role("manager"), date_from=DAY, date_to=DAY)["total"] == 1
    other = log(b.as_role("manager"), date_from=DAY, date_to=DAY)
    assert other["total"] == 0 and other["sales"] == [] and other["totals"]["total_cents"] == 0


def test_csv_keeps_formula_like_labels_literal_and_amounts_numeric():
    import csv
    import io

    from axar_pos.invoice_log import invoice_log_csv

    sale = dict(created_at="2026-03-10T09:00:00+00:00", business_date="2026-03-10", receipt_label="=1+1", receipt_no=17,
                location={"name": "  +2"}, register={"name": "-3"}, cashier_name="\t@nimi",
                payment_method="cash", net_cents=-100, vat_cents=-24, total_cents=-124,
                status="paid", refunded_cents=0, refunds=[],
                customer_invoices=[dict(invoice_no="=4", reference_no="+5", status="issued")])
    for name in ("\t@nimi", 'Mari; "Kassa"\nÕhtu', "Erkki", None):
        sale["cashier_name"] = name
        raw = invoice_log_csv({"sales": [sale], "credit_notes": []}, ZoneInfo("Europe/Tallinn"))
        header, row = list(csv.reader(io.StringIO(raw), delimiter=";"))
        assert len(row) == len(header) == 19
        assert row[:2] == ["'=1+1", "17"]
        assert row[4:6] == ["'  +2", "'-3"]
        assert row[6] == ("'\t@nimi" if name == "\t@nimi" else (name or ""))
        assert row[8:11] == ["-1,00", "-0,24", "-1,24"]
        assert row[14:16] == ["'=4", "'+5"]
        assert sale["cashier_name"] == name


def test_csv_rejects_partial_export_but_keeps_exact_limit_and_json(a, monkeypatch):
    from axar_pos import invoice_log

    monkeypatch.setattr(invoice_log, "EXPORT_MAX", 1)
    manager = a.as_role("manager")
    a.open_drawer()
    params = {"date_from": DAY, "date_to": DAY, "format": "csv"}
    path = "/api/v1/admin/sales"
    a.sell([("KOHV", 2)], 1000)
    exact = manager.get(path, params=params)
    assert exact.status_code == 200 and len(exact.text.splitlines()) == 2
    a.sell([("KOHV", 2)], 1000)
    over = manager.get(path, params=params)
    assert over.status_code == 413
    assert "content-disposition" not in over.headers
    page = manager.get(path, params={"date_from": DAY, "date_to": DAY, "limit": 1}).json()
    assert page["total"] == 2 and page["has_more"]


def test_csv_avoids_unused_orm_details_and_preserves_json(a, app, monkeypatch):
    from sqlalchemy import event
    from axar_pos import invoice_log
    from axar_pos.models import SaleLine, RefundLine, Refund, CustomerInvoice

    m = a.as_role("manager")
    a.open_drawer()
    sale = a.sell([("KOHV", 2), ("SAI", 1)], 1000).json()
    assert m.refund(sale["id"], [(1, 1)]).status_code == 201
    assert a.sell([("KOHV", 1)], 500).status_code == 201
    params = {"date_from": DAY, "date_to": DAY}
    expected = log(m, **params)
    assert all(row["lines"] for row in expected["sales"])
    loaded = []

    def record(obj, context):
        loaded.append(type(obj).__name__)

    models = (SaleLine, RefundLine, Refund, CustomerInvoice)
    for model in models:
        event.listen(model, "load", record)
    try:
        for cap in (2, 1):
            monkeypatch.setattr(invoice_log, "EXPORT_MAX", cap)
            loaded.clear()
            response = m.get("/api/v1/admin/sales", params={**params, "format": "csv", "offset": 1, "limit": 1})
            if cap == 2:
                assert response.status_code == 200
                assert response.content == invoice_log.invoice_log_csv(expected, ZoneInfo("Europe/Tallinn")).encode()
                assert loaded == ["Refund"]
            else:
                assert response.status_code == 413
                assert loaded == []
    finally:
        for model in models:
            event.remove(model, "load", record)
    assert log(m, **params) == expected
