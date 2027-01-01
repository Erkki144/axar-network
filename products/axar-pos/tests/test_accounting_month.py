"""One month for the accountant: VAT of sales and purchases, the papers behind it and what is still open.

All amounts are worked out by hand; the frozen day is 10.03.2026. Bottles: "10 PCS" is ten of them."""

from __future__ import annotations

import csv
import io

import pytest

from test_collective_invoice import DOCS, b, line, ok, paper, posted  # noqa: F401  (fixture)
from test_late_invoice_refund import PCS, k, refund, sell  # noqa: F401  (fixture)
from test_supplier_credit import CR, back, credit, owed

URL = "/api/v1/admin/accounting-month"


def month(k, m="2026-03"):  # noqa: F811
    return ok(k["m"].get(f"{URL}?month={m}"))


def item(k, sku, name):  # noqa: F811
    return ok(k["m"].post("/api/v1/inventory/items", {"sku": sku, "name": name, "kind": "resale", "uom": "pcs"}))["id"]


def bill(k, no, lines, day="2026-03-05", **more):  # noqa: F811
    return paper(k["m"], k["sup"], k["wh"], no, lines, doc_type="invoice", doc_date=day, **more)


def taxed(goods, net, bp, back=True):
    return {**line(goods, PCS, net), "vat_rate_bp": bp, "vat_recoverable": back}


@pytest.fixture
def shop(b):  # noqa: F811
    b["milk"], b["gift"] = item(b, "PIIM", "Piim"), item(b, "KINK", "Kingitus")
    return b


def test_purchases_go_by_rate_and_what_has_no_rate_stands_apart(shop):
    posted(shop["m"], bill(shop, "A-1", [taxed(shop["bottle"], 1_000, 2400), taxed(shop["milk"], 500, 900),
                                         taxed(shop["gift"], 200, 2400, back=False)], freight_cents=100))
    posted(shop["m"], bill(shop, "A-0", [taxed(shop["bottle"], 700, 2400)], day="2026-02-28"))
    d = month(shop)
    assert [(r["name"], r["net_cents"], r["vat_cents"], r["blocked_vat_cents"]) for r in d["purchases"]["by_vat"]] == [
        ("24 %", 1_200, 240, 48), ("9 %", 500, 45, 0)]
    assert d["purchases"]["totals"] == {"net_cents": 1_700, "vat_cents": 285, "blocked_vat_cents": 48, "unknown_vat_net_cents": 100}
    [p] = d["purchases"]["papers"]
    assert (p["no"], p["supplier"], p["unknown_vat_net_cents"], p["gross_cents"]) == ("A-1", "Joogid OÜ", 100, None)   # not 21,33 as if freight had no VAT
    assert d["vat_complete"] is False and d["vat_difference_cents"] == -285
    feb = month(shop, "2026-02")
    assert (feb["to"], feb["purchases"]["totals"]["vat_cents"], feb["vat_complete"]) == ("2026-02-28", 168, True)


def test_sales_are_the_sales_report_and_a_refund_takes_its_vat_back(shop):
    sale = sell(shop, 4)                                                     # 10,00 with 24 %: 8,06 + 1,94
    refund(shop, sale, 1)                                                    # 2,50 back: 7,50 stays sold, and of it 1,45 is VAT
    d = month(shop)
    rep = ok(shop["m"].get("/api/v1/admin/sales-report?date_from=2026-03-01&date_to=2026-03-31"))
    assert d["sales"]["by_vat"] == rep["by_vat"]
    assert d["sales"]["totals"] == {"net_cents": 605, "vat_cents": 145, "gross_cents": 750}
    assert (rep["totals"]["net_cents"], rep["totals"]["net_vat_cents"]) == (750, 145)
    assert d["vat_difference_cents"] == 145


def test_a_credit_note_lowers_the_month_it_is_dated_in_and_a_taken_back_one_does_not(shop):
    inv = posted(shop["m"], bill(shop, "A-1", [taxed(shop["bottle"], 1_000, 2400)], day="2026-02-20"))
    c = ok(credit(shop, [(f"discount:{inv}", 200)]))
    d = month(shop)
    assert d["purchases"]["totals"] == {"net_cents": -200, "vat_cents": -48, "blocked_vat_cents": 0, "unknown_vat_net_cents": 0}
    assert [(p["kind"], p["no"], p["gross_cents"]) for p in d["purchases"]["papers"]] == [("credit", "KR-1", -248)]
    assert month(shop, "2026-02")["purchases"]["totals"]["vat_cents"] == 240                  # the invoice stays as it was
    ok(shop["m"].post(f"{CR}/{c['id']}/cancel"))
    assert month(shop)["purchases"]["papers"] == []


def test_goods_sent_back_take_the_rate_of_their_invoice_not_of_the_note(shop):
    note = shop["came"]("SL-1", 10 * PCS, 1_000)                             # the note said 24 %, the invoice 9 %
    posted(shop["m"], bill(shop, "A-1", [{**line(shop["bottle"], 10 * PCS, 1_000), "vat_rate_bp": 900}], matches_document_id=note))
    back(shop, note, 4 * PCS)
    [x] = owed(shop)
    ok(credit(shop, [(x["source"], 400)]))
    assert month(shop)["purchases"]["totals"]["vat_cents"] == 90 - 36


def test_a_credit_for_goods_bought_at_two_rates_is_not_guessed(shop):
    inv = posted(shop["m"], bill(shop, "A-1", [taxed(shop["bottle"], 1_000, 2400), taxed(shop["bottle"], 1_000, 900)]))
    ok(credit(shop, [(f"discount:{inv}:{shop['bottle']}", 300)]))
    d = month(shop)
    assert d["purchases"]["totals"] == {"net_cents": 2_000, "vat_cents": 330, "blocked_vat_cents": 0, "unknown_vat_net_cents": -300}
    assert d["vat_complete"] is False


def test_an_unknown_that_cancels_out_is_still_unknown(shop):
    """Freight of 3,00 and a credit of 3,00 with no known rate: the sum is nought, the VAT is not known all the same."""
    inv = posted(shop["m"], bill(shop, "A-1", [taxed(shop["bottle"], 1_000, 2400), taxed(shop["bottle"], 1_000, 900)], freight_cents=300))
    ok(credit(shop, [(f"discount:{inv}:{shop['bottle']}", 300)]))
    d = month(shop)
    assert d["purchases"]["totals"]["unknown_vat_net_cents"] == 0 and d["vat_complete"] is False


def test_what_is_open_is_named_once(shop):
    shop["came"]("SL-1", PCS, 100)                                           # no invoice yet
    n2, n3 = shop["came"]("SL-2", PCS, 100), shop["came"]("SL-3", PCS, 100)
    ok(bill(shop, "A-2", [line(shop["bottle"], PCS, 100)], matches_document_id=n2))            # its invoice is a draft
    posted(shop["m"], bill(shop, "A-3", [line(shop["bottle"], PCS, 100)], matches_document_id=n3))
    d = month(shop)
    assert [x["no"] for x in d["purchases"]["papers"]] == ["A-3"]             # a draft is in no sum
    o = d["open"]
    assert [x["no"] for x in o["drafts"]] == ["A-2"] and [x["no"] for x in o["notes_without_invoice"]] == ["SL-1"]
    assert (o["month_over"], o["shifts"], o["unclosed_days"], o["till_entries"]) == (False, [], [], 0)       # today's work is not late
    early = month(shop, "2026-02")["open"]
    assert early["month_over"] is True and early["drafts"] == early["notes_without_invoice"] == []


def test_the_file_has_one_row_per_paper_and_rate_and_adds_up(shop):
    ok(shop["m"].post("/api/v1/inventory/suppliers", {"code": "X", "name": "=1+1"}))
    evil = next(x["id"] for x in ok(shop["m"].get("/api/v1/inventory/suppliers")) if x["code"] == "X")
    posted(shop["m"], bill(shop, "A-1", [taxed(shop["bottle"], 1_000, 2400), taxed(shop["milk"], 500, 900)], freight_cents=100))
    posted(shop["m"], paper(shop["m"], evil, shop["wh"], "B-1", [taxed(shop["milk"], 100, 900)], doc_type="invoice", doc_date="2026-03-06"))
    r = shop["m"].get(f"{URL}?month=2026-03&format=csv")
    assert r.status_code == 200 and 'filename="ostuarved-2026-03.csv"' in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.text.lstrip("\ufeff")), delimiter=";"))[1:]
    assert [x[2:] for x in rows] == [
        ["A-1", "JOOK", "Joogid OÜ", "24 %", "10,00", "2,40", "0,00", "12,40"],
        ["A-1", "JOOK", "Joogid OÜ", "9 %", "5,00", "0,45", "0,00", "5,45"],
        ["A-1", "JOOK", "Joogid OÜ", "määr teadmata", "1,00", "", "", ""],
        ["B-1", "X", "'=1+1", "9 %", "1,00", "0,09", "0,00", "1,09"]]


@pytest.mark.parametrize("bad", ["2026-13", "2026/03", "2026-3", "märts26", "2026-04", "2026-W1"])
def test_a_month_that_is_none_or_has_not_begun_is_refused(shop, bad):
    assert shop["m"].get(URL, params={"month": bad}).status_code == 422
    assert shop["m"].get(URL, params={"month": "2026-03", "format": "pdf"}).status_code == 422

