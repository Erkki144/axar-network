"""Independent fixed-amount acceptance oracle for the #60 synthetic trading day.

Do not calculate expected amounts using any AXAR money helpers, reports,
database queries or response totals: a shared accounting error could pass
all of those comparisons. All numbers are hand-worked from the fixture's
catalog, quantities, opening floats and payment instructions.

This is a test of simulated transactions, not a financial/tax sign-off.
"""

import csv
import io
from decimal import Decimal

from test_e2e_chain_reconciliation import day  # noqa: F401  (pytest fixture)


def test_independent_financial_oracle(day):
    """3 sales, one duplicate replay, card/cash/transfer, one refund, 2 tills."""
    m, a = day["m"], day["a"]
    params = {"date_from": "2026-03-10", "date_to": "2026-03-10"}
    # Gross/VAT/net (integer cents), 24% inclusive VAT rounded per line:
    # cash: 3 x 1240 + 2 x 250 = 4220; VAT 720 + 97 = 817.
    # mixed: 2 x 1240 + 4 x 199 = 3276; VAT 480 + 154 = 634.
    # transfer: 4 x 250 = 1000; VAT 194.
    # Credit note: one soup = 1240; VAT 240, net 1000.
    expected = {
        "cash": (4220, 817, 3403, 4220, 1240),
        "mixed": (3276, 634, 2642, 2275, 0),  # cash 2276 rounds to 2275
        "transfer": (1000, 194, 806, 0, 0),
    }
    log = m.get("/api/v1/admin/sales", params=params)
    assert log.status_code == 200, log.text
    data = log.json()
    assert data["total"] == 3 and not data["has_more"]
    assert data["totals"] == {
        "count": 3, "total_cents": 8496, "vat_cents": 1645, "net_cents": 6851,
        "refunded_cents": 1240, "refund_count": 1,
    }
    fields = ("total_cents", "vat_cents", "net_cents", "cash_due_cents", "refunded_cents")
    assert len(data["sales"]) == 3
    assert {s["payment_method"]: tuple(s[k] for k in fields) for s in data["sales"]} == expected
    cash = next(s for s in data["sales"] if s["payment_method"] == "cash")
    credit, = cash["refunds"]
    assert (credit["total_cents"], credit["vat_cents"], credit["net_cents"],
            credit["cash_paid_cents"]) == (1240, 240, 1000, 1240)

    rpt = m.get("/api/v1/reports/daily", params={"business_date": "2026-03-10"})
    assert rpt.status_code == 200, rpt.text
    report_expected = {
        "sale_count": 3, "total_cents": 8496, "vat_cents": 1645, "net_cents": 6851,
        "cash_collected_cents": 6495, "cash_rounding_cents": -1,
        "refund_count": 1, "refund_total_cents": 1240, "refund_vat_cents": 240,
        "refund_net_cents": 1000, "cash_refunded_cents": 1240,
        "net_total_cents": 7256, "net_vat_cents": 1405, "net_cash_cents": 5255,
    }
    assert {k: rpt.json()[k] for k in report_expected} == report_expected

    # Accounting CSV is another projection: check amounts independently rather
    # than compare the CSV against the JSON projection.
    export = m.get("/api/v1/admin/sales", params={**params, "format": "csv"})
    assert export.status_code == 200, export.text
    assert export.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(export.text.lstrip("\ufeff")), delimiter=";"))
    assert len(rows) == 4                                       # 3 invoices and 1 credit note
    def cents(value):
        return int(Decimal(value.replace(",", ".")) * 100)

    assert {r["Makseviis"]: tuple(cents(r[k]) for k in
            ("Kokku €", "Käibemaks €", "Neto €")) for r in rows if r["Dokument"] == "Arve"} == {
        "Sularaha": (4220, 817, 3403),
        "Segamakse": (3276, 634, 2642),
        "Ülekanne": (1000, 194, 806),
    }
    assert [tuple(cents(r[k]) for k in ("Kokku €", "Käibemaks €", "Neto €"))
            for r in rows if r["Dokument"] == "Kreeditarve"] == [(-1240, -240, -1000)]
    assert (sum(cents(r["Kokku €"]) for r in rows), sum(cents(r["Käibemaks €"]) for r in rows)) == (7256, 1405)

    invoices = m.get("/api/v1/receivables/invoices")
    assert invoices.status_code == 200, invoices.text
    inv, = invoices.json()
    assert (inv["amount_cents"], inv["paid_cents"], inv["outstanding_cents"], inv["status"]) == (
        1000, 1000, 0, "paid")

    stock = m.get("/api/v1/inventory/stock")
    assert stock.status_code == 200, stock.text
    balances = {s["item_id"]: (s["qty_micro"], s["value_cents"]) for s in stock.json()}
    # 10 kg / 5000 cents minus 1 kg / 500 cents; 20 buns / 2000 cents
    # minus four / 400 cents. Refund has no restock instruction.
    assert balances[day["inv"]["potato"]] == (9_000_000, 4500)
    assert balances[day["bun"]] == (16_000_000, 1600)

    # Count actual expected cash from external tender instructions, NOT from
    # the system's expected_cents. The drawer must close with zero variance.
    for register, d, counted in (("R1", day["d1"], 7980), ("R2", day["d2"], 4275)):
        assert a.drawer(register)["expected_cents"] == counted
        close = a.post(f"/api/v1/drawer/{d['id']}/close", {"counted_cents": counted})
        assert close.status_code == 200, close.text
        assert close.json()["variance_cents"] == 0
