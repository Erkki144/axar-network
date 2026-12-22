"""#48: a sale paid by bank transfer is refunded by crediting its invoice (kreeditarve).

No money moves: the customer owes less. Worked by hand (KOHV 2,50 incl. 24 % VAT):

  bill 4 x KOHV = 10,00 on invoice (transfer)          open 10,00
  A  credit all 4                    → credited 10,00, open 0,00, status credited
     later bank line 10,00 with its reference          → allocated 0, kept as surplus (overpaid)
  B  credit 1 (2,50)                  → open 7,50, status issued; bank 7,50 → paid, payment captured
  C  bank 10,00 first (paid)          → credit refused 409 invoice_already_paid, nothing changes
  D  bank 6,00 (partially paid)       → open 4,00; credit 1 (2,50) → open 1,50;
     credit 1 more (2,50 > 1,50)      → 409; bank 1,50 → paid
  the drawer never moves (expected stays at the float); X report: refund under transfer,
  pending transfer = what is still open

Reconciliation R12 stays clean, and finds a credited amount that differs from the refunds.
Runs on SQLite and PostgreSQL (RLS)."""

import uuid
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import select, update

from axar_pos.models import CustomerInvoice, Payment, Refund
from test_payments import bill, open_bill, pay


def transfer_sale(a, qty=4):
    o = open_bill(a, [("KOHV", qty)])
    r = pay(a, o["id"], "transfer", 250 * qty, 250 * qty, customer_name="OÜ Klient")
    assert r.status_code == 201, r.text
    sale_id = r.json()["bill"]["sale_id"]
    assert sale_id and a.get(f"/api/v1/sales/{sale_id}").json()["payment_method"] == "transfer"
    return o, sale_id


def invoice(a):
    return a.as_role("manager").get("/api/v1/receivables/invoices").json()[0]


def bank(a, cents, tx=None):
    inv = invoice(a)
    line = {"bank_tx_id": tx or f"TX-{uuid.uuid4().hex[:8]}", "booked_date": "2026-12-17", "amount_cents": cents,
            "reference": inv["reference_no"], "payer": "OÜ Klient"}
    return a.as_role("manager").post("/api/v1/receivables/bank-import", {"lines": [line]}).json()[0]


def credit(a, sale_id, lines, key=None):
    return a.as_role("manager").refund(sale_id, lines, key=key)


def r12(a):
    rep = a.as_role("manager").get("/api/v1/admin/reconciliation").json()
    return next(c for c in rep["checks"] if c["check"] == "R12.receivables")


def recon_ok(a):
    rep = a.as_role("manager").get("/api/v1/admin/reconciliation").json()
    assert rep["ok"] is True, [c for c in rep["checks"] if c["status"] == "fail"]


def money(inv):
    return inv["amount_cents"], inv["paid_cents"], inv["credited_cents"], inv["outstanding_cents"], inv["status"]


def test_a_full_credit_of_an_unpaid_invoice_moves_no_money(a, app):
    d = a.open_drawer(5000)
    _o, sale_id = transfer_sale(a)
    x = a.get(f"/api/v1/drawer/{d['id']}/x-report").json()
    assert x["transfer_pending_cents"] == 1000
    r = credit(a, sale_id, [(1, 4)], key="credit-full-0001")
    assert r.status_code == 201, r.text
    out = r.json()
    assert (out["payment_method"], out["total_cents"], out["cash_paid_cents"], out["cash_rounding_cents"]) \
        == ("transfer", 1000, 0, 0)
    assert money(invoice(a)) == (1000, 0, 1000, 0, "credited")
    dr = a.drawer()
    assert (dr["cash_refunds_cents"], dr["expected_cents"]) == (0, 5000)
    x = a.get(f"/api/v1/drawer/{d['id']}/x-report").json()
    assert x["refund_by_method"] == {"cash": 0, "card": 0, "transfer": 1000}
    assert (x["transfer_pending_cents"], x["net_cents"]) == (0, 0)       # nothing more is owed
    receipt = a.get(f"/api/v1/refunds/{out['id']}/receipt.txt").text
    assert "Arvelt maha (kreedit)" in receipt and "10,00" in receipt and "Sularahas välja" not in receipt
    again = credit(a, sale_id, [(1, 4)], key="credit-full-0001")       # replay: same refund, no second credit
    assert again.status_code == 200 and again.json()["id"] == out["id"]
    assert money(invoice(a)) == (1000, 0, 1000, 0, "credited")
    recon_ok(a)
    # The customer pays anyway: the money is kept for a person, the invoice is not "paid".
    got = bank(a, 1000)
    assert (got["status"], got["allocated_cents"]) == ("overpaid", 0)
    assert money(invoice(a)) == (1000, 0, 1000, 0, "credited")
    recon_ok(a)
    close = a.post(f"/api/v1/drawer/{d['id']}/close", {"counted_cents": 5000})
    assert close.status_code == 200 and close.json()["variance_cents"] == 0


def test_b_partial_credit_then_the_bank_pays_the_rest(a, app):
    d = a.open_drawer(5000)
    o, sale_id = transfer_sale(a)
    r = credit(a, sale_id, [(1, 1)], key="credit-part-0001")
    assert r.status_code == 201 and r.json()["total_cents"] == 250
    assert money(invoice(a)) == (1000, 0, 250, 750, "issued")
    assert a.get(f"/api/v1/drawer/{d['id']}/x-report").json()["transfer_pending_cents"] == 750
    got = bank(a, 750)
    assert (got["status"], got["allocated_cents"]) == ("matched", 750)
    assert money(invoice(a)) == (1000, 750, 250, 0, "paid")
    assert bill(a, o["id"])["status"] == "paid"
    with app.state.session_factory() as s:
        assert s.scalar(select(Payment.status).where(Payment.method == "transfer")) == "captured"
    assert a.get(f"/api/v1/drawer/{d['id']}/x-report").json()["transfer_pending_cents"] == 0
    # A lost answer retried after the invoice got paid: the key is looked up FIRST, so the till gets
    # its recorded credit back (200), never invoice_already_paid. That is why the till may treat
    # invoice_already_paid as "nothing recorded with this key".
    again = credit(a, sale_id, [(1, 1)], key="credit-part-0001")
    assert again.status_code == 200 and again.json()["id"] == r.json()["id"], again.text
    assert money(invoice(a)) == (1000, 750, 250, 0, "paid")
    recon_ok(a)


def test_c_a_paid_invoice_is_not_credited_and_nothing_changes(a, app):
    a.open_drawer(5000)
    _o, sale_id = transfer_sale(a)
    assert bank(a, 1000)["status"] == "matched"
    r = credit(a, sale_id, [(1, 1)])
    assert r.status_code == 409 and r.json()["error"] == "invoice_already_paid", r.text
    assert money(invoice(a)) == (1000, 1000, 0, 0, "paid")
    assert [ln["refunded_quantity"] for ln in a.get(f"/api/v1/sales/{sale_id}").json()["lines"]] == [0]
    with app.state.session_factory() as s:
        assert s.scalars(select(Refund)).all() == []
    assert a.drawer()["expected_cents"] == 5000
    recon_ok(a)


def test_d_partly_paid_invoice_credits_only_what_is_open(a):
    a.open_drawer(5000)
    _o, sale_id = transfer_sale(a)
    assert bank(a, 600)["status"] == "partial"
    assert credit(a, sale_id, [(1, 1)]).status_code == 201
    assert money(invoice(a)) == (1000, 600, 250, 150, "partially_paid")
    r = credit(a, sale_id, [(1, 1)])                                   # 2,50 > 1,50 still open
    assert r.status_code == 409 and r.json()["error"] == "invoice_already_paid"
    assert money(invoice(a)) == (1000, 600, 250, 150, "partially_paid")
    assert [ln["refunded_quantity"] for ln in a.get(f"/api/v1/sales/{sale_id}").json()["lines"]] == [1]
    assert bank(a, 150)["status"] == "matched"
    assert money(invoice(a)) == (1000, 750, 250, 0, "paid")
    recon_ok(a)


def test_r12_finds_a_credit_that_differs_from_the_refunds(a, app):
    a.open_drawer(5000)
    _o, sale_id = transfer_sale(a)
    assert credit(a, sale_id, [(1, 1)]).status_code == 201
    assert r12(a)["status"] == "ok"
    with app.state.session_factory() as s:                              # a bug that forgets the credit
        s.execute(update(CustomerInvoice).values(credited_cents=0)); s.commit()
    f = r12(a)
    assert f["status"] == "fail"
    assert any(p.get("transfer_refunds_cents") == 250 for p in f["problems"]), f
    with app.state.session_factory() as s:                              # status not following the money
        s.execute(update(CustomerInvoice).values(credited_cents=250, status="paid")); s.commit()
    f = r12(a)
    assert f["status"] == "fail" and f["problems"][0]["expected_status"] == "issued", f


def test_parallel_credits_never_credit_more_than_the_invoice(a, app):
    a.open_drawer(5000)
    _o, sale_id = transfer_sale(a)
    m = a.as_role("manager")
    with ThreadPoolExecutor(4) as pool:
        rs = list(pool.map(lambda i: m.refund(sale_id, [(1, 4)], key=f"par-credit-{i:04d}"), range(4)))
    assert sorted(r.status_code for r in rs).count(201) == 1, [r.text for r in rs]
    assert all(r.status_code in (201, 409, 422) for r in rs), [r.text for r in rs]
    assert money(invoice(a)) == (1000, 0, 1000, 0, "credited")
    recon_ok(a)


def test_mixed_cash_and_transfer_sale_is_still_refused(a):
    a.open_drawer(5000)
    o = open_bill(a, [("KOHV", 2)])
    pay(a, o["id"], "cash", 200, 500, tendered_cents=200)
    sale_id = pay(a, o["id"], "transfer", 300, 500, customer_name="OÜ Klient").json()["bill"]["sale_id"]
    r = a.as_role("manager").refund(sale_id, [(1, 1)])
    assert r.status_code == 422 and r.json()["error"] == "invalid_refund"
