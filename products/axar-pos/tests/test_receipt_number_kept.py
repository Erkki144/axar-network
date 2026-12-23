"""#252 p3: the number on the customer's receipt finds the same sale at the centre.

Before: the centre numbered a till's sales itself, so the customer's no 2 became no 1 when no 1 still waited;
and a till without a prefix printed a plain count that started at 1 again after a lost database."""

import pytest
from sqlalchemy import select
from test_auth import open_drawer, settings, shop, world  # noqa: F401 - fixtures
from test_drawer_sync import deliver, retry
from test_edge_login import KATI
from test_edge_setup import central, code_for, lose_the_database, make_till, till  # noqa: F401 - fixtures

from axar_pos import journal, reconcile, sync
from axar_pos.models import DeviceInbox, Product, Register, Sale


def start(shop, till, reg="R1", floor=1_000):
    assert till.enroll(code_for(shop, reg=reg)).status_code == 201
    kati = till.unlock(KATI)
    open_drawer(kati, till.rows(Register)[0].id, floor)
    return kati


def sell(kati, till, qty=1):
    """The number printed on the customer's paper."""
    r = kati.sell(till.rows(Register)[0].id, qty)
    assert r.status_code == 201, r.text
    text = kati.get(f"/api/v1/sales/{r.json()['id']}/receipt.txt").text
    return next(x.removeprefix("Tšekk nr ") for x in text.splitlines() if x.startswith("Tšekk nr "))


def at_centre(shop):
    return {x.receipt_label: (x.total_cents, x.register_receipt_no) for x in central(shop, Sale)}


def found(shop, number):
    return [x["total_cents"] for x in shop["w"].admin().get(
        f"/api/v1/admin/sales?receipt={number}").json()["sales"]]


def price(shop, cents):
    with shop["w"].app.state.session_factory.begin() as s:
        s.scalar(select(Product).where(Product.tenant_id == "t-a", Product.sku == "KOHV")).price_cents = cents


def r5(shop):
    with shop["w"].app.state.session_factory() as s:
        return reconcile._numbering(s, "t-a").out()


def label(shop, n, reg="reg"):
    return f"K{shop[reg]}-{n:06d}"


def test_the_customers_number_is_the_centres_also_when_an_earlier_sale_waits(shop, till):
    kati = start(shop, till)
    price(shop, 300)                                         # the till still sells for 2,50: the first one waits
    first = sell(kati, till)
    deliver(till)
    price(shop, 250)
    second = sell(kati, till, 2)
    deliver(till)
    assert (first, second) == (label(shop, 1), label(shop, 2))
    assert at_centre(shop) == {second: (500, 2)}
    assert found(shop, second) == [500] and found(shop, first) == []
    assert r5(shop)["status"] == "ok"
    third = sell(kati, till, 3)
    deliver(till)
    assert retry(shop, "sale")["status"] == "resolved"       # the first one, last of all
    assert at_centre(shop) == {first: (250, 1), second: (500, 2), third: (750, 3)}
    assert r5(shop)["status"] == "ok"


def test_the_paper_goes_on_counting_after_a_lost_database(shop, till):
    kati = start(shop, till)
    assert [sell(kati, till) for _ in range(2)] == [label(shop, 1), label(shop, 2)]
    deliver(till)
    lose_the_database(till)
    assert sell(start(shop, till), till) == label(shop, 3)


def test_two_receipts_with_one_number_are_both_recorded_and_named(shop, till, make_till):
    """The till's no 1 is not sent yet when a second machine is set up for the same register: it prints no 1 too."""
    one = sell(start(shop, till), till)
    second = make_till("second")
    kati = start(shop, second)
    assert sell(kati, second, 2) == one == label(shop, 1)
    deliver(second)
    deliver(till)
    sales = sorted((x.total_cents, x.register_receipt_no, x.receipt_label) for x in central(shop, Sale))
    assert sales == [(250, None, one), (500, 1, one)]        # no money is lost and no number is made up
    assert sorted(found(shop, one)) == [250, 500]
    out = r5(shop)
    assert (out["status"], out["pending"][0]["receipt_label"], out["pending"][0]["count"]) == ("warning", one, 2)


def test_the_centres_own_count_goes_on_past_the_tills_numbers(shop):
    with shop["w"].app.state.session_factory() as s:
        reg = s.get(Register, shop["reg"])
        assert journal.keep_register_receipt(s, "t-a", reg, 7, None) == (7, None)
        assert journal.next_register_receipt(s, "t-a", reg)[0] == 8
        assert journal.keep_register_receipt(s, "t-a", reg, 5, None) == (5, None)       # an older one that waited
        assert journal.next_register_receipt(s, "t-a", reg)[0] == 9                     # does not pull it back
        s.rollback()


def test_every_till_has_its_own_prefix_and_offices_choice_stays(shop, till, make_till):
    w = shop["w"]
    r2 = w.ids[("t-a", "L1", "R2")]
    with w.app.state.session_factory.begin() as s:           # OFFICE gave R1's natural prefix to R2
        s.get(Register, r2).receipt_prefix = f"K{shop['reg']}"
    till.enroll(code_for(shop))
    other = make_till("other")
    other.enroll(code_for(shop, reg="R2"))
    assert till.rows(Register)[0].receipt_prefix == f"T{shop['reg']}"
    assert other.rows(Register)[0].receipt_prefix == f"K{shop['reg']}"
    assert central(shop, Register, Register.id == shop["reg"])[0].receipt_prefix == f"T{shop['reg']}"
    lose_the_database(till)
    till.enroll(code_for(shop))
    assert till.rows(Register)[0].receipt_prefix == f"T{shop['reg']}"        # the same one again


@pytest.mark.parametrize("number,text", [
    ("1", None), (True, None), (0, None), (-1, None), (100_000_000, None), (1.0, None), (2, "K1-000001"),
    (1, "K1-1"), (1, "k1-000001"), (1, "K1-000001\n"), (1, "K1-00000１"), (1, 5), (1, "TOOLONGXX-000001"), (1, "")])
def test_a_false_number_is_refused(number, text):
    with pytest.raises(sync._Quarantine, match="invalid payload"):
        sync._printed_receipt({"expect": {"register_receipt_no": number, "receipt_label": text}})


def test_a_number_may_be_missing_and_the_refund_paper_names_the_customers_one(shop, till):
    assert sync._printed_receipt({"expect": {}}) is None and sync._printed_receipt({}) is None
    assert sync._printed_receipt({"expect": {"register_receipt_no": 7}}) == (7, None)
    kati = start(shop, till)
    till.unlock("7351")                                      # the till learns the manager's PIN
    one = sell(kati, till)
    sale = till.rows(Sale)[0]
    body = {"register_id": shop["reg"], "lines": [{"line_no": 1, "quantity": 1}], "reason": "klient tagastas"}
    ap = kati.post("/api/v1/auth/approvals", {"action": "refund", "pin": "7351", "request": {"sale_id": sale.id, **body}})
    assert ap.status_code == 201, ap.text
    r = kati.post(f"/api/v1/sales/{sale.id}/refunds", body, {"Idempotency-Key": "refund-0001",
                                                              "X-Approval-Id": ap.json()["approval_id"]})
    assert r.status_code == 201, r.text
    assert f"Algne tšekk nr {one}" in kati.get(f"/api/v1/refunds/{r.json()['id']}/receipt.txt").text
    assert deliver(till) == ["acked"] * 3 and central(shop, DeviceInbox)[-1].status == "accepted"
