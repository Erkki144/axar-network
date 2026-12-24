"""I01/I04/I09: paging is not the scope of a receivables balance."""
from datetime import date, datetime, timezone
from uuid import uuid4

from axar_pos.db import bind_tenant
from axar_pos.models import BankTransaction, CustomerInvoice
from test_payments import open_bill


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
