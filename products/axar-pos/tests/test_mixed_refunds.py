"""#48 slice 3: a mixed (cash + card) sale is refunded CARD FIRST, the rest in cash.

Hand-worked figures (prices include 24 % VAT; cash rounds to 5 cents):

  A  2 x Kohv 2,50 = 5,00 paid 2,00 card + 3,00 cash
     refund 1 Kohv 2,50  -> card 2,00 + cash 0,50
     refund 1 Kohv 2,50  -> card 0 (used up, terminal not asked) + cash 2,50
     totals: card 2,00 = card paid, cash 3,00 = cash paid
  B  Kohv 2,50 + Saiake 1,99 = 4,49 paid 1,00 card + 3,49 cash (rounded to 3,50 due)
     refund Saiake 1,99 -> card 1,00 + cash part 0,99 rounded to 1,00 (rounding +0,01)
     refund Kohv 2,50   -> cash part 2,50; cumulative round(0,99 + 2,50) = 3,50 - 1,00 = 2,50
     totals: card 1,00, cash 3,50 = the sale's cash due
Runs on SQLite and PostgreSQL (RLS)."""

import uuid

from sqlalchemy import select

from axar_pos.models import CardRefundAttempt, Refund
from test_card_refunds import provider_refunds, recon_ok, refund, refunds_of
from test_payments import open_bill, pay
from test_sold_out_open_price import add_open_product


def mixed_sale(a, lines, card, cash, tendered=None):
    total = card + cash
    o = open_bill(a, lines)
    rc = pay(a, o["id"], "card", card, total)
    assert rc.status_code == 201, rc.text
    r = pay(a, o["id"], "cash", cash, total, tendered_cents=tendered or cash)
    assert r.status_code == 201, r.text
    sale_id = r.json()["bill"]["sale_id"]
    assert a.get(f"/api/v1/sales/{sale_id}").json()["payment_method"] == "mixed"
    return sale_id, rc.json()["payment"]["id"]


def split(r):
    j = r.json()
    return j["payment_method"], j["total_cents"], j["card_refund_cents"], j["cash_paid_cents"], j["cash_rounding_cents"]


def test_A_card_first_then_cash_until_both_are_back(a, app):
    d = a.open_drawer(5000)
    sale_id, pid = mixed_sale(a, [("KOHV", 2)], 200, 300)
    assert a.drawer()["expected_cents"] == 5300
    r1 = refund(a, sale_id, [(1, 1)])
    assert r1.status_code == 201, r1.text
    assert split(r1) == ("mixed", 250, 200, 50, 0)
    assert provider_refunds(app, pid) == [("approved", 200)]
    assert a.drawer()["expected_cents"] == 5300 - 50
    receipt = a.get(f"/api/v1/refunds/{r1.json()['id']}/receipt.txt").text
    assert "Kaardile tagasi" in receipt and "2,00" in receipt and "Sularahas välja" in receipt and "0,50" in receipt
    r2 = refund(a, sale_id, [(1, 1)])
    assert split(r2) == ("mixed", 250, 0, 250, 0)
    assert provider_refunds(app, pid) == [("approved", 200)]                 # card used up: not asked
    with app.state.session_factory() as s:
        assert len(list(s.scalars(select(CardRefundAttempt)))) == 1
    assert a.drawer()["expected_cents"] == 5000
    x = a.get(f"/api/v1/drawer/{d['id']}/x-report").json()
    assert x["refund_by_method"] == {"cash": 300, "card": 200, "transfer": 0}
    assert x["refund_cents"] == 500 and x["net_cents"] == 0 and x["vat_cents"] == 0
    over = refund(a, sale_id, [(1, 1)])
    assert over.status_code == 409 and over.json()["error"] == "over_refund"
    recon_ok(a)
    close = a.post(f"/api/v1/drawer/{d['id']}/close", {"counted_cents": 5000})
    assert close.status_code == 200 and close.json()["variance_cents"] == 0


def test_B_cash_part_is_rounded_cumulatively_and_ends_at_the_cash_due(a, app):
    a.open_drawer(5000)
    sale_id, pid = mixed_sale(a, [("KOHV", 1), ("SAI", 1)], 100, 349, tendered=350)
    with app.state.session_factory() as s:
        assert s.get(__import__("axar_pos.models", fromlist=["Sale"]).Sale, sale_id).cash_due_cents == 350
    lines = {ln["sku"]: ln["line_no"] for ln in a.get(f"/api/v1/sales/{sale_id}").json()["lines"]}
    r1 = refund(a, sale_id, [(lines["SAI"], 1)])
    assert split(r1) == ("mixed", 199, 100, 100, 1)
    r2 = refund(a, sale_id, [(lines["KOHV"], 1)])
    assert split(r2) == ("mixed", 250, 0, 250, 0)
    rs = refunds_of(app, sale_id)
    assert sum(x.cash_paid_cents for x in rs) == 350 and sum(x.card_refund_cents for x in rs) == 100
    assert a.drawer()["expected_cents"] == 5000
    recon_ok(a)


def test_cash_taken_to_the_cent_goes_back_to_the_cent(a, app):
    """4,49 = 2,37 in cash + 2,12 by card (owner 30.12): back in two parts, in all exactly 2,37 and 2,12."""
    a.open_drawer(5000)
    o = open_bill(a, [("KOHV", 1), ("SAI", 1)])
    assert pay(a, o["id"], "cash", 237, 449, tendered_cents=237).status_code == 201
    sale_id = pay(a, o["id"], "card", 212, 449).json()["bill"]["sale_id"]
    assert a.drawer()["expected_cents"] == 5237
    lines = {ln["sku"]: ln["line_no"] for ln in a.get(f"/api/v1/sales/{sale_id}").json()["lines"]}
    assert split(refund(a, sale_id, [(lines["KOHV"], 1)])) == ("mixed", 250, 212, 40, 2)      # 0,38 in coins is 0,40
    assert split(refund(a, sale_id, [(lines["SAI"], 1)])) == ("mixed", 199, 0, 197, -2)
    assert a.drawer()["expected_cents"] == 5000
    recon_ok(a)


def test_a_part_of_the_goods_never_brings_more_coins_than_were_taken(a, app):
    """2,50 + 0,01 paid 1,24 in cash + 1,27 by card. The coffee back is 1,23 in coins: rounded 1,25, but only 1,24 came in."""
    a.open_drawer(5000)
    o = open_bill(a, [("KOHV", 1)])
    free = add_open_product(app)
    r = a.c.put(f"/api/v1/orders/{o['id']}/lines", headers=a.h, json={"version": o["version"], "lines": [
        {"product_id": a.product_id("KOHV"), "quantity": 1}, {"product_id": free, "quantity": 1, "unit_price_cents": 1}]})
    assert r.status_code == 200, r.text
    assert pay(a, o["id"], "cash", 124, 251, tendered_cents=124).status_code == 201
    sale_id = pay(a, o["id"], "card", 127, 251).json()["bill"]["sale_id"]
    lines = {ln["sku"]: ln["line_no"] for ln in a.get(f"/api/v1/sales/{sale_id}").json()["lines"]}
    assert split(refund(a, sale_id, [(lines["KOHV"], 1)]))[:4] == ("mixed", 250, 127, 124)
    assert split(refund(a, sale_id, [(lines["VABA24"], 1)]))[3] == 0
    assert a.drawer()["expected_cents"] == 5000
    recon_ok(a)


def test_lost_card_answer_books_nothing_and_the_retry_books_card_and_cash_once(a, app):
    a.open_drawer(5000)
    sale_id, pid = mixed_sale(a, [("KOHV", 2)], 200, 300)
    r = refund(a, sale_id, [(1, 2)], key="mixed-refund-lost", simulate="timeout")
    assert r.status_code == 409 and r.json()["error"] == "card_refund_unknown"
    assert refunds_of(app, sale_id) == [] and a.drawer()["expected_cents"] == 5300   # no cash moved yet
    ok = refund(a, sale_id, [(1, 2)], key="mixed-refund-lost")
    assert ok.status_code == 201 and split(ok) == ("mixed", 500, 200, 300, 0)
    assert provider_refunds(app, pid) == [("approved", 200)]
    assert a.drawer()["expected_cents"] == 5000
    recon_ok(a)


def test_declined_card_part_pays_no_cash_either(a, app):
    a.open_drawer(5000)
    sale_id, pid = mixed_sale(a, [("KOHV", 2)], 200, 300)
    r = refund(a, sale_id, [(1, 2)], simulate="declined")
    assert r.status_code == 422 and r.json()["error"] == "card_refund_declined"
    assert refunds_of(app, sale_id) == [] and a.drawer()["expected_cents"] == 5300
    recon_ok(a)


def test_not_enough_cash_for_the_cash_part_is_refused_before_the_terminal(a, app):
    d = a.open_drawer(0)
    sale_id, pid = mixed_sale(a, [("KOHV", 2)], 200, 300)

    def move(direction, cents):
        r = a.as_role("manager").post(f"/api/v1/drawer/{d['id']}/movements", {
            "direction": direction, "amount_cents": cents, "reason_code": "SAFE_DROP" if direction == "out"
            else "FLOAT_TOPUP", "reason_text": "seifi üleandmine"}, headers={"Idempotency-Key": str(uuid.uuid4())})
        assert r.status_code == 201, r.text

    move("out", 300)
    assert a.drawer()["expected_cents"] == 0
    for qty in (2, 1):                         # 5,00 = 2,00 card + 3,00 cash; 2,50 = 2,00 + 0,50 cash
        r = refund(a, sale_id, [(1, qty)])
        assert r.status_code == 409 and r.json()["error"] == "insufficient_drawer_cash"
    assert provider_refunds(app, pid) == []                                   # the card was not refunded
    with app.state.session_factory() as s:
        assert s.scalar(select(CardRefundAttempt.id)) is None
    move("in", 50)
    ok = refund(a, sale_id, [(1, 1)])
    assert ok.status_code == 201 and split(ok) == ("mixed", 250, 200, 50, 0)
    assert a.drawer()["expected_cents"] == 0
    recon_ok(a)


def test_cash_and_transfer_sale_is_still_refused(a, app):
    a.open_drawer(5000)
    o = open_bill(a, [("KOHV", 2)])
    pay(a, o["id"], "cash", 300, 500, tendered_cents=300)
    r = pay(a, o["id"], "transfer", 200, 500, customer_name="OÜ Klient")
    assert r.status_code == 201, r.text
    sale_id = r.json()["bill"]["sale_id"]
    rr = refund(a, sale_id, [(1, 1)])
    assert rr.status_code == 422 and rr.json()["error"] == "invalid_refund"
    with app.state.session_factory() as s:
        assert s.scalar(select(Refund.id)) is None
