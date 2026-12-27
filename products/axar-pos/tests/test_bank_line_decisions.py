"""F106: bank money no invoice took by itself is put on an invoice, or closed with a reason, by a person.

Before: a payment with a wrong reference stayed "look at this" for ever and its paid invoice stayed
owed. Rules: the money goes on once, never more than the line has or the invoice owes; the
statement line itself never changes; closing moves no money. Sums below are counted by hand.
"""
import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text

from axar_pos.models import AppendOnlyViolation, AuthEvent, BankLineDecision, BankTransaction, CustomerInvoice, Payment
from test_invoice_credit import money, r12, recon_ok
from test_payments import bill, open_bill, pay

API = "/api/v1/receivables"


def get(a, n):
    return a.as_role("manager").get(f"{API}/invoices").json()[n]


def owed(a, cents=1000, table="A1", customer="OÜ Klient"):
    """A table bill (coffee 2,50) paid by transfer -> (order id, invoice)."""
    o = open_bill(a, [("KOHV", cents // 250)], table=table)
    r = pay(a, o["id"], "transfer", cents, cents, customer_name=customer)
    assert r.status_code == 201, r.text
    return o["id"], get(a, 0)


def line(a, tx):
    return next(x for x in a.as_role("manager").get(f"{API}/bank-transactions").json() if x["bank_tx_id"] == tx)


def bank(a, cents, ref="", payer="Mari Maasikas"):
    tx = f"TX-{uuid4().hex[:8]}"
    r = a.as_role("manager").post(f"{API}/bank-import", {"lines": [
        {"bank_tx_id": tx, "booked_date": "2026-03-10", "amount_cents": cents, "reference": ref, "payer": payer}]})
    assert r.status_code == 200, r.text
    return line(a, tx)


def decide(a, ln, inv=None, cents=0, note="", key=None):
    body = {"version": ln["version"], "note": note}
    if inv:
        body |= {"invoice_id": inv["id"], "amount_cents": cents}
    return a.as_role("manager").post(f"{API}/bank-transactions/{ln['id']}/decisions", body,
                                headers={"Idempotency-Key": key or uuid4().hex})


def to_review(a):
    n = a.as_role("manager").get(f"{API}/summary").json()["bank_review_count"]
    assert n == len(a.as_role("manager").get(f"{API}/bank-transactions?view=review").json())
    return n


def test_a_payment_without_a_reference_pays_the_invoice_a_person_names(a, app):
    a.open_drawer(5000)
    order, inv = owed(a)
    ln = bank(a, 1000)
    assert (ln["status"], ln["needs_review"], to_review(a), bill(a, order)["status"]) == ("unmatched", True, 1, "invoiced")
    r = decide(a, ln, inv, 1000)
    assert r.status_code == 201, r.text
    out = r.json()
    assert (out["needs_review"], out["unallocated_cents"], out["version"]) == (False, 0, 1)
    assert [(d["kind"], d["invoice_no"], d["amount_cents"]) for d in out["decisions"]] == [("invoice", inv["invoice_no"], 1000)]
    assert money(get(a, 0)) == (1000, 1000, 0, 0, "paid")
    assert (bill(a, order)["status"], to_review(a)) == ("paid", 0)
    with app.state.session_factory() as s:
        assert s.scalar(select(Payment.status).where(Payment.invoice_id == inv["id"])) == "captured"
        t = s.scalars(select(BankTransaction)).one()
        assert (t.status, t.allocated_cents, t.invoice_id) == ("unmatched", 0, None)      # the statement never changes
        log = s.scalars(select(AuthEvent).where(AuthEvent.event == "bank.line_decided")).one()
        assert json.loads(log.detail) == {"line": ln["id"], "invoice": inv["invoice_no"], "cents": 1000, "note": ""}
    recon_ok(a)


def test_one_payment_covers_two_invoices_and_the_rest_is_closed(a):
    """17,50 for invoices of 10,00 and 5,00: 10 + 5 on the invoices, 2,50 is returned to the payer."""
    a.open_drawer(5000)
    _, one = owed(a, 1000, "A1")
    _, two = owed(a, 500, "A2")
    ln = bank(a, 1750)
    for inv, cents, left in ((one, 1000, 750), (two, 500, 250)):
        ln = decide(a, ln, inv, cents).json()
        assert (ln["unallocated_cents"], ln["needs_review"], to_review(a)) == (left, True, 1)
    assert decide(a, ln, note="  ").status_code == 422
    out = decide(a, ln, note=" Raha tagastatud maksjale ").json()
    assert (out["needs_review"], out["unallocated_cents"], out["decisions"][-1]["note"]) == \
        (False, 250, "Raha tagastatud maksjale")                                        # closing hides no money
    assert to_review(a) == 0 and [get(a, n)["status"] for n in (0, 1)] == ["paid", "paid"]
    _, three = owed(a, 1000, "A1")
    assert decide(a, out, three, 250).status_code == 409                                # closed is closed
    recon_ok(a)


def test_a_surplus_goes_to_another_invoice_and_a_part_payment_leaves_the_rest_owed(a):
    a.open_drawer(5000)
    _, one = owed(a, 1000, "A1")
    ln = bank(a, 1300, one["reference_no"])
    assert (ln["status"], ln["unallocated_cents"]) == ("overpaid", 300)
    _, two = owed(a, 1000, "A2")
    assert decide(a, ln, two, 300).status_code == 201
    assert money(get(a, 0)) == (1000, 300, 0, 700, "partially_paid")
    assert a.as_role("manager").get(f"{API}/summary").json()["open_cents"] == 700
    bank(a, 700, two["reference_no"])
    assert money(get(a, 0)) == (1000, 1000, 0, 0, "paid")
    recon_ok(a)


def test_money_going_out_is_only_closed_never_put_on_an_invoice(a):
    a.open_drawer(5000)
    _, inv = owed(a)
    ln = bank(a, -1000)
    assert ln["needs_review"] is True
    assert decide(a, ln, inv, 1000).status_code == 409
    assert decide(a, ln, note="Meie enda väljaminek").status_code == 201
    assert to_review(a) == 0 and money(get(a, 0))[1] == 0
    recon_ok(a)


def test_what_the_person_saw_must_still_be_true(a):
    a.open_drawer(5000)
    _, inv = owed(a)
    ln = bank(a, 1000)
    for cents in (999, 1001, 5000):                                  # not the sum the server finds
        assert decide(a, ln, inv, cents).json()["error"] == "bank_line_changed"
    assert decide(a, ln | {"version": 5}, inv, 1000).status_code == 409    # decisions nobody has made
    bank(a, 400, inv["reference_no"])                                # the customer paid a part meanwhile
    r = decide(a, ln, inv, 1000)
    assert (r.status_code, r.json()["error"]) == (409, "bank_line_changed")
    assert money(get(a, 0)) == (1000, 400, 0, 600, "partially_paid")
    assert decide(a, ln, inv, 600).status_code == 201
    assert decide(a, ln, note="hiline otsus").status_code == 409     # the version seen is gone
    matched = bank(a, 1000, owed(a, 1000, "A2")[1]["reference_no"])
    assert matched["status"] == "matched"
    assert decide(a, matched, note="pole vaja").status_code == 409   # nothing to decide on a matched line
    recon_ok(a)


def test_the_same_press_twice_counts_once_and_a_key_belongs_to_one_choice(a, app):
    a.open_drawer(5000)
    _, inv = owed(a)
    ln = bank(a, 400)
    first, again = decide(a, ln, inv, 400, key="same-press-1"), decide(a, ln, inv, 400, key="same-press-1")
    assert [first.status_code, again.status_code, again.headers["Idempotent-Replayed"]] == [201, 200, "true"]
    assert first.json() == again.json() and get(a, 0)["paid_cents"] == 400
    r = decide(a, ln, note="muu valik", key="same-press-1")
    assert (r.status_code, r.json()["error"]) == (409, "idempotency_key_reused")
    with app.state.session_factory() as s:
        assert len(s.scalars(select(BankLineDecision)).all()) == 1


@pytest.mark.parametrize("same_key", [True, False])
def test_many_at_once_spend_the_money_once(a, same_key):
    """Two people (or one impatient press) put one 5,00 line on two different 10,00 invoices."""
    a.open_drawer(5000)
    invs = [owed(a, 1000, t)[1] for t in ("A1", "A2")]
    ln = bank(a, 500)
    m = a.as_role("manager")

    def press(n):
        inv = invs[0 if same_key else n % 2]
        return m.post(f"{API}/bank-transactions/{ln['id']}/decisions",
                      {"version": 0, "invoice_id": inv["id"], "amount_cents": 500},
                      headers={"Idempotency-Key": "one-press-001" if same_key else f"press-{n}-xxxx"})
    with ThreadPoolExecutor(6) as pool:
        got = sorted(r.status_code for r in pool.map(press, range(6)))
    assert got == ([200] * 5 + [201] if same_key else [201] + [409] * 5)
    assert sum(get(a, n)["paid_cents"] for n in (0, 1)) == 500
    recon_ok(a)


def test_another_companys_line_and_invoice_do_not_exist(a, b):
    a.open_drawer(5000)
    b.open_drawer(5000)
    _, inv = owed(a)
    ln = bank(a, 1000)
    o = open_bill(b, [("B-SECRET", 1)], table="B1")
    due = bill(b, o["id"])["total_cents"]
    assert pay(b, o["id"], "transfer", due, due, customer_name="Teine").status_code == 201
    foreign = get(b, 0)
    assert decide(b, ln, note="võõras rida").status_code == 404
    assert b.as_role("manager").get(f"{API}/bank-transactions/{ln['id']}/invoices").status_code == 404
    assert decide(a, ln, foreign, 1000).status_code == 404
    assert get(a, 0)["paid_cents"] == 0 and get(b, 0)["paid_cents"] == 0


def test_the_likeliest_invoice_is_first_and_every_unpaid_one_can_be_found(a, app):
    a.open_drawer(5000)
    old = owed(a, 500, "A1", "Vana Võlg")[1]
    named = owed(a, 750, "A2", "mari maasikas")[1]
    ln = bank(a, 1000)
    exact = owed(a, 1000, "A1", "OÜ Täpne")[1]
    m = a.as_role("manager")
    url = f"{API}/bank-transactions/{ln['id']}/invoices"
    nos = lambda q="": [i["invoice_no"] for i in m.get(f"{url}?q={q}").json()]                      # noqa: E731
    assert nos() == [exact["invoice_no"], named["invoice_no"], old["invoice_no"]]
    assert nos("täpne") == nos(exact["reference_no"]) == [exact["invoice_no"]]
    assert nos(str(old["invoice_no"])) == [old["invoice_no"]]
    assert nos("%25") == nos("²") == nos("9" * 40) == []
    decide(a, ln, exact, 1000)
    assert exact["invoice_no"] not in nos()                          # a paid invoice is not offered
    with app.state.session_factory.begin() as s:                     # more than one answer holds
        row = s.get(CustomerInvoice, old["id"])
        base = {c.name: getattr(row, c.name) for c in CustomerInvoice.__table__.columns}
        for n in range(1, 31):
            s.add(CustomerInvoice(**base | {"id": str(uuid4()), "invoice_no": 1000 + n, "reference_no": f"9{n:04}",
                                            "customer_name": f"Klient {n:02}"}))
    assert len(nos()) == 20 and nos("klient 30") == [1030]


def test_bad_requests_write_nothing(a):
    a.open_drawer(5000)
    _, inv = owed(a)
    ln = bank(a, 1000)
    url = f"{API}/bank-transactions/{ln['id']}/decisions"
    m = a.as_role("manager")
    key = {"Idempotency-Key": "bad-request-1"}
    for body in ({}, {"version": 0, "invoice_id": inv["id"]}, {"version": 0, "amount_cents": 100, "note": "põhjus"},
                 {"version": 0, "invoice_id": inv["id"], "amount_cents": -5}, {"version": "0", "note": "põhjus"},
                 {"version": 0, "note": "x" * 201}, {"version": 0, "note": "ab"}):
        assert m.post(url, body, headers=key).status_code == 422, body
    assert m.post(url, {"version": 0, "note": "põhjus"}).status_code == 422                          # no key
    for n in (0, 2**31, 2**63):
        r = m.post(f"{API}/bank-transactions/{n}/decisions", {"version": 0, "note": "põhjus"}, headers=key)
        assert r.status_code == 422, n
    assert line(a, ln["bank_tx_id"]) == ln and get(a, 0)["paid_cents"] == 0


def test_a_decision_is_never_changed_afterwards(a, app):
    a.open_drawer(5000)
    _, inv = owed(a)
    assert decide(a, bank(a, 600), inv, 600).status_code == 201
    with app.state.session_factory() as s:
        s.scalars(select(BankLineDecision)).one().amount_cents = 1
        with pytest.raises(AppendOnlyViolation):
            s.flush()


@pytest.mark.parametrize("broken", ["UPDATE bank_line_decisions SET amount_cents = 700",
                                    "UPDATE bank_line_decisions SET amount_cents = 500",
                                    "UPDATE customer_invoices SET paid_cents = 500",
                                    "UPDATE bank_line_decisions SET amount_cents = 700; UPDATE customer_invoices SET paid_cents = 700",
                                    "DELETE FROM bank_line_decisions"])
def test_r12_names_money_that_does_not_add_up(a, broken, database_urls):
    a.open_drawer(5000)
    _, inv = owed(a)
    assert decide(a, bank(a, 600), inv, 600).status_code == 201
    assert r12(a)["status"] == "ok"
    engine = create_engine(database_urls[1] or database_urls[0])     # past the app role and its grants
    with engine.begin() as c:
        for sql in broken.split("; "):
            c.execute(text(sql))
    engine.dispose()
    assert r12(a)["status"] == "fail"
