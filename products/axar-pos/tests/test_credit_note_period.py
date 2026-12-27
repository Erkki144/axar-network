"""F76: a refund belongs to the period it was made in. The accountant's CSV must add up to the Z reports."""
import csv
import io
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from test_day_closing import close, location_id
from test_invoice_log import log

MAR, APR = "2026-03-31", "2026-04-01"


def rows(api, day, last=None, **extra):
    r = api.get("/api/v1/admin/sales", params={"date_from": day, "date_to": last or day, "format": "csv", **extra})
    assert r.status_code == 200, r.text
    return list(csv.DictReader(io.StringIO(r.text.lstrip("\ufeff")), delimiter=";"))


def total(found, column="Kokku €"):
    return sum(int(Decimal(x[column].replace(",", ".")) * 100) for x in found)


@pytest.fixture
def months(a, clock):
    """31 March: sold 5.00 and 2.50 on R1, 2.50 refunded. 1 April: 2.50 of the March sale refunded on R2, 2.50 sold."""
    m = a.as_role("manager")
    clock.at = datetime(2026, 3, 31, 9, 0, tzinfo=timezone.utc)
    d1, d2 = a.open_drawer(5000), a.open_drawer(5000, register="R2")
    old = a.sell([("KOHV", 2)], 500).json()
    same = a.sell([("KOHV", 1)], 250).json()
    assert m.refund(same["id"], [(1, 1)]).status_code == 201
    close(a, d1["id"], 5500)
    close(a, d2["id"], 5000)
    clock.at += timedelta(days=1)
    d = a.open_drawer(5000, register="R2")
    assert m.refund(old["id"], [(1, 1)], register="R2").status_code == 201
    a.sell([("KOHV", 1)], 250, register="R2")
    close(a, d["id"], 5000)
    return old, same


def test_each_period_has_its_own_documents_and_adds_up_to_its_z(a, months):
    old, same = months
    m = a.as_role("manager")
    for day, gross, back in ((MAR, 750, 250), (APR, 250, 250)):
        z = m.post("/api/v1/admin/day-closures", {"location_id": location_id(a), "business_date": day}).json()["report"]
        daily = m.get("/api/v1/reports/daily", params={"business_date": day}).json()
        found, shown = rows(m, day), log(m, date_from=day, date_to=day)["totals"]
        assert total(found) == z["net_cents"] == daily["net_total_cents"] == gross - back
        assert total(found, "Käibemaks €") == z["vat_cents"] == daily["net_vat_cents"]
        assert (shown["total_cents"], shown["refunded_cents"], shown["refund_count"]) == \
            (z["gross_cents"], z["refund_cents"], z["refund_count"]) == (gross, back, 1)
    assert total(rows(m, MAR, APR)) == 500
    [note] = [x for x in rows(m, APR) if x["Dokument"] == "Kreeditarve"]
    assert (note["Algne arve"], note["Kokku €"], note["Kassa"], note["Äripäev"], note["Olek"]) == \
        (str(old["receipt_no"]), "-2,50", "Kassa 2", "01.04.2026", "")


def test_a_later_refund_does_not_change_the_amounts_of_an_exported_period(a, clock, months):
    m = a.as_role("manager")
    before = rows(m, MAR)
    clock.at += timedelta(days=1)
    a.open_drawer(5000)
    assert m.refund(months[0]["id"], [(1, 1)]).status_code == 201
    amounts = ("Dokument", "Arve number", "Neto €", "Käibemaks €", "Kokku €")
    assert [[x[k] for k in amounts] for x in rows(m, MAR)] == [[x[k] for k in amounts] for x in before]


def test_filters_apply_to_credit_notes_too(a, months):
    m = a.as_role("manager")
    ids = {r["code"]: r["id"] for r in m.get("/api/v1/registers").json()}
    assert [len(rows(m, APR, register_id=ids[k])) for k in ("R1", "R2")] == [0, 2]            # where the refund was made
    assert [len(rows(m, APR, payment_method=k)) for k in ("cash", "card")] == [2, 0]
    assert [total(rows(m, APR, status=k)) for k in ("paid", "partially_refunded", "refunded")] == [250, -250, 0]
    found = rows(m, APR, receipt=str(months[0]["receipt_no"]))                                # a number: all of its documents
    assert [x["Kokku €"] for x in found] == ["-2,50", "5,00"]


def test_the_screen_names_the_credit_notes_whose_invoice_is_of_another_period(a, b, months):
    shown = log(a.as_role("manager"), date_from=APR, date_to=APR)
    [note] = shown["credit_notes"]
    assert note["original"] == {"sale_id": months[0]["id"], "receipt_no": months[0]["receipt_no"], "receipt_label": None,
                                "business_date": MAR}
    assert note["original"]["sale_id"] not in [x["id"] for x in shown["sales"]]
    assert log(b.as_role("manager"), date_from=APR, date_to=APR)["credit_notes"] == []


def test_too_many_credit_notes_give_no_partial_file(a, months, monkeypatch):
    from axar_pos import invoice_log
    monkeypatch.setattr(invoice_log, "EXPORT_MAX", 1)
    m, params = a.as_role("manager"), {"date_from": APR, "date_to": APR, "format": "csv"}
    assert m.get("/api/v1/admin/sales", params=params).status_code == 200                     # one invoice, one credit note
    a.open_drawer(5000, register="R1")
    assert m.refund(months[0]["id"], [(1, 1)]).status_code == 201                             # one invoice, two credit notes
    assert m.get("/api/v1/admin/sales", params=params).status_code == 413
