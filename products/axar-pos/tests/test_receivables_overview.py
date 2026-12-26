"""I01/I04/I09: paging is not the scope of a receivables balance."""
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest

from axar_pos.db import bind_tenant
from axar_pos.models import BankTransaction, CustomerInvoice
from test_payments import open_bill, pay


def seed(s, tenant, order, now):
    # One old outstanding invoice with a part payment and a credit; one
    # due today; 200 recent paid invoices make the old invoices invisible
    # in the legacy recent-document list. No money-changing API is mocked.
    for no in range(1, 203):
        owed = no <= 2
        s.add(CustomerInvoice(
            id=str(uuid4()), tenant_id=tenant, invoice_no=no, reference_no=str(no),
            order_id=order, customer_name=f"Synthetic {no}", amount_cents=1000,
            paid_cents=300 if no == 1 else 0 if owed else 1000,
            credited_cents=200 if no == 1 else 0,
            status="partially_paid" if no == 1 else "issued" if owed else "paid",
            due_date=date(2026, 3, 9 if no == 1 else 10), created_by="test", created_at=now,
        ))
    for n in range(201):
        s.add(BankTransaction(tenant_id=tenant, bank_tx_id=f"synthetic-{n}",
                              booked_date=date(2026, 3, 10), amount_cents=100,
                              reference="", payer="Synthetic", allocated_cents=0 if n == 0 else 100,
                              status="unmatched" if n == 0 else "matched", created_at=now))


def test_overview_includes_old_unpaid_invoices_and_review_rows(a, b, app, clock):
    oa = open_bill(a, [("KOHV", 1)])
    ob = open_bill(b, [("B-SECRET", 1)], table="B1")
    for tenant, order in (("t-a", oa), ("t-b", ob)):
        with app.state.session_factory.begin() as s:
            bind_tenant(s, tenant)
            seed(s, tenant, order["id"], clock())
    m = a.as_role("manager")
    # Prove the original defect on the existing response.
    recent = m.get("/api/v1/receivables/invoices").json()
    assert len(recent) == 200 and all(i["outstanding_cents"] == 0 for i in recent)
    r = m.get("/api/v1/receivables/summary")
    assert r.status_code == 200, r.text
    assert r.json() == {"open_cents": 1500, "open_count": 2, "overdue_cents": 500,
                        "overdue_count": 1, "closed_count": 200, "bank_review_count": 1,
                        "today": "2026-03-10"}
    # All open, not only the recent 200. Keyset paging has no duplicate or skipped rows.
    p = m.get("/api/v1/receivables/invoices?view=open&limit=1").json()
    assert [i["invoice_no"] for i in p] == [2]
    p2 = m.get("/api/v1/receivables/invoices?view=open&limit=1&before=2").json()
    assert [i["invoice_no"] for i in p2] == [1]
    assert m.get("/api/v1/receivables/invoices?view=open&before=1").json() == []
    closed = m.get("/api/v1/receivables/invoices?view=closed").json()
    assert len(closed) == 200 and {i["invoice_no"] for i in closed} == set(range(3, 203))
    assert m.get("/api/v1/receivables/invoices?limit=201").status_code == 422
    bank = m.get("/api/v1/receivables/bank-transactions").json()
    assert len(bank) == 200 and all(l["status"] == "matched" for l in bank)
    older = m.get(f"/api/v1/receivables/bank-transactions?before={bank[-1]['id']}").json()
    assert [l["bank_tx_id"] for l in older] == ["synthetic-0"]


def test_overview_empty_and_tallinn_calendar_day(a, app, clock):
    clock.at = datetime(2026, 3, 10, 22, 30, tzinfo=timezone.utc)
    r = a.as_role("manager").get("/api/v1/receivables/summary")
    assert r.status_code == 200
    assert r.json() == {"open_cents": 0, "open_count": 0, "overdue_cents": 0,
                        "overdue_count": 0, "closed_count": 0, "bank_review_count": 0,
                        "today": "2026-03-11"}


def test_every_bank_line_behind_the_review_count_is_listed(a, b, app, clock):
    """The count is over all lines; the review view returns exactly those lines, however old, page by page."""
    oa = open_bill(a, [("KOHV", 1)])
    ob = open_bill(b, [("B-SECRET", 1)], table="B1")
    for tenant, order in (("t-a", oa), ("t-b", ob)):
        with app.state.session_factory.begin() as s:
            bind_tenant(s, tenant)
            seed(s, tenant, order["id"], clock())
            s.add(BankTransaction(tenant_id=tenant, bank_tx_id=f"surplus-{tenant}", booked_date=date(2026, 3, 10),
                                  amount_cents=500, reference="", payer="Synthetic", allocated_cents=300,
                                  status="overpaid", created_at=clock()))
            s.add(BankTransaction(tenant_id=tenant, bank_tx_id=f"part-{tenant}", booked_date=date(2026, 3, 10),
                                  amount_cents=100, reference="", payer="Synthetic", allocated_cents=100,
                                  status="partial", created_at=clock()))
    m = a.as_role("manager")
    path = "/api/v1/receivables/bank-transactions?view=review"
    lines = m.get(path).json()
    assert [x["bank_tx_id"] for x in lines] == ["surplus-t-a", "synthetic-0"]
    assert len(lines) == m.get("/api/v1/receivables/summary").json()["bank_review_count"]
    first = m.get(f"{path}&limit=1").json()
    assert [x["bank_tx_id"] for x in m.get(f"{path}&limit=1&before={first[0]['id']}").json()] == ["synthetic-0"]
    assert m.get("/api/v1/receivables/bank-transactions?view=other").status_code == 422


@pytest.mark.parametrize("path", ["invoices", "bank-transactions"])
def test_a_page_cursor_the_database_cannot_hold_is_refused(a, path):
    """Found in review of #293: 2**63 reached the driver and came back as a server error."""
    m = a.as_role("manager")
    assert m.get(f"/api/v1/receivables/{path}?before={2**31 - 1}").status_code == 200
    for n in (0, -1, 2**31, 2**63, 10**30):
        assert m.get(f"/api/v1/receivables/{path}?before={n}").status_code == 422, n


def test_the_balance_follows_part_payment_surplus_and_credit(a, clock):
    """Real API path, hand-counted: two invoices of 4 x 2,50 = 10,00 each."""
    m = a.as_role("manager")
    a.open_drawer(5000)
    invoices = []
    for table in ("A1", "A2"):
        o = open_bill(a, [("KOHV", 4)], table=table)
        r = pay(a, o["id"], "transfer", 1000, 1000, customer_name=f"Ostja {table}", due_days=7)
        assert r.status_code == 201, r.text
        invoices.append((m.get("/api/v1/receivables/invoices").json()[0], r.json()["bill"]["sale_id"]))
    figures = lambda: [m.get("/api/v1/receivables/summary").json()[k]                              # noqa: E731
                       for k in ("open_cents", "open_count", "overdue_cents", "closed_count", "bank_review_count")]
    bank = lambda tx, cents, ref: m.post("/api/v1/receivables/bank-import", {"lines": [                # noqa: E731
        {"bank_tx_id": tx, "booked_date": "2026-03-10", "amount_cents": cents, "reference": ref, "payer": "Ostja"}]})
    (one, sale_one), (two, _) = invoices
    assert figures() == [2000, 2, 0, 0, 0]
    assert m.refund(sale_one, [(1, 1)], key="credit-one-0001").status_code == 201                    # - 2,50
    assert figures() == [1750, 2, 0, 0, 0]
    for _ in range(2):                                                 # the same statement twice counts once
        assert bank("TX-1", 500, one["reference_no"]).status_code == 200
        assert figures() == [1250, 2, 0, 0, 0]
    assert bank("TX-2", 1040, two["reference_no"]).status_code == 200                                # 0,40 too much
    assert figures() == [250, 1, 0, 1, 1]
    clock.at += timedelta(days=8)
    assert figures() == [250, 1, 250, 1, 1]
