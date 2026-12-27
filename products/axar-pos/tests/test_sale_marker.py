"""Owner 27.12: the table or stand number typed at the counter ("Laud / tunnus") is on the receipt and on the kitchen
ticket, whichever way the sale is paid. The way from an offline till to the centre: ``test_till_bills``. SQLite and PostgreSQL."""

import uuid

import pytest
from test_express_card import express
from test_express_card import set_lines as express_lines
from test_orders import open_order, set_lines
from test_payments import pay

from axar_pos import services


def cash(api, marker, key=None, lines=(("SAI", 1),)):
    return api.post("/api/v1/sales/cash", {**api.sale_body(list(lines), 500), "marker": marker},
                    headers={"Idempotency-Key": key or str(uuid.uuid4())})


def receipt(api, sale_id):
    return api.get(f"/api/v1/sales/{sale_id}/receipt.txt").text.splitlines()


def ticket(api, sale_id):
    [t] = [t for t in api.get("/api/v1/kitchen/tickets").json() if t["sale_id"] == sale_id]
    return t


def test_a_cash_sale_carries_its_number_to_the_receipt_and_the_kitchen(a):
    a.open_drawer()
    r = cash(a, " A12 ")
    assert (r.status_code, r.json()["marker"]) == (201, "A12"), r.text
    assert "Laud / tunnus A12" in receipt(a, r.json()["id"])
    t = ticket(a, r.json()["id"])
    assert (t["marker"], t["table_name"], t["express"]) == ("A12", "A12", True)


def test_without_a_number_nothing_is_added(a):
    a.open_drawer()
    r = a.sell([("SAI", 1)], 500).json()
    assert r["marker"] is None
    assert not [x for x in receipt(a, r["id"]) if x.startswith("Laud")]
    t = ticket(a, r["id"])
    assert t["marker"] is None and t["table_name"].startswith("Leti tellimus")


def test_a_retry_is_the_same_sale_and_another_number_is_not(a):
    a.open_drawer()
    key = str(uuid.uuid4())
    first = cash(a, "7", key)
    assert (first.status_code, cash(a, "7", key).status_code) == (201, 200)
    assert cash(a, "8", key).status_code == 409


@pytest.mark.parametrize("bad", ["", "   ", "x" * 21, "1\n2", "1\x002", 7])
def test_what_cannot_be_printed_is_refused_and_sells_nothing(a, bad):
    a.open_drawer()
    assert cash(a, bad).status_code == 422
    assert a.get("/api/v1/sales").json() == []


def test_a_counter_order_paid_by_card_keeps_it_and_the_next_customer_starts_without(a):
    a.open_drawer()
    o = express(a)
    r = a.c.put(f"/api/v1/orders/{o['id']}/lines", headers=a.h, json={"version": o["version"], "marker": "Laud 4", "lines": [
        {"product_id": a.product_id("SAI"), "quantity": 1}]})
    assert r.status_code == 200, r.text
    sale_id = pay(a, o["id"], "card", 199, 199).json()["bill"]["sale_id"]
    assert "Laud 4" in receipt(a, sale_id)                              # not "Laud / tunnus Laud 4"
    assert ticket(a, sale_id)["marker"] == "Laud 4"
    o = express_lines(a, express(a), [("SAI", 1)])
    sale_id = pay(a, o["id"], "card", 199, 199).json()["bill"]["sale_id"]
    assert a.get(f"/api/v1/sales/{sale_id}").json()["marker"] is None


def test_a_number_taken_off_before_the_payment_is_gone(a):
    a.open_drawer()
    o = express(a)
    for body in ({"marker": "9"}, {}):
        o = a.c.put(f"/api/v1/orders/{o['id']}/lines", headers=a.h, json={"version": o["version"], **body, "lines": [
            {"product_id": a.product_id("SAI"), "quantity": 1}]}).json()
    sale_id = pay(a, o["id"], "card", 199, 199).json()["bill"]["sale_id"]
    assert a.get(f"/api/v1/sales/{sale_id}").json()["marker"] is None


@pytest.mark.parametrize("way", ["card", "cash"])
def test_a_table_bill_says_its_table(a, way):
    a.open_drawer()
    o = set_lines(a, open_order(a), [("SAI", 1)]).json()
    if way == "card":
        sale_id = pay(a, o["id"], "card", 199, 199).json()["bill"]["sale_id"]
    else:
        r = a.post(f"/api/v1/orders/{o['id']}/pay-cash", {"version": o["version"], "register_id": a.register_id("R1"),
                                                          "tendered_cents": 500}, headers={"Idempotency-Key": str(uuid.uuid4())})
        assert r.status_code == 201, r.text
        sale_id = r.json()["id"]
    assert a.get(f"/api/v1/sales/{sale_id}").json()["marker"] == o["table_name"]
    assert services.marker_text(o["table_name"]) in receipt(a, sale_id)


@pytest.mark.parametrize("value,kept", [(" 5 ", "5"), ("", None), (None, None), (5, None), ("a\nb", None), ("x" * 101, None)])
def test_a_strange_number_from_a_till_never_holds_up_money_already_taken(value, kept):
    assert services.clean_marker(value) == kept
