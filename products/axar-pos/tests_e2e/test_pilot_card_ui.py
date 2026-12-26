"""F82: with real customers the server refuses the simulated card; the cashier sees why and takes cash.

The pilot profile needs PostgreSQL, so its answer (tests/test_pilot_card.py) is given here by the test."""

from playwright.sync_api import expect

from axar_pos.payments import CardTerminalMissing, require_card_terminal
from axar_pos.config import Settings
from test_bill_payments_ui import PENDING, table_with, tender
from test_cashier_ui import open_drawer, sales


def test_a_refused_card_is_explained_and_the_bill_is_paid_in_cash(phone, server):
    try:
        require_card_terminal(Settings(profile="pilot"))
    except CardTerminalMissing as e:
        answer = {"error": e.code, "message": e.message}

    def server_in_pilot(route):
        if (route.request.post_data_json or {}).get("method") == "card":
            route.fulfill(status=409, json=answer)
        else:
            route.continue_()

    phone.route("**/api/v1/orders/*/payments", server_in_pilot)
    open_drawer(phone)
    table_with(phone, "Laud 01", "Kohv", 2)
    phone.click("#split-button")
    tender(phone, "card", "5,00")
    expect(phone.get_by_text(answer["message"])).to_be_visible()
    assert phone.evaluate(f"localStorage.getItem('{PENDING}')") is None      # nothing left to recover
    assert sales(server) == []
    tender(phone, "cash", "5,00")
    expect(phone.locator("#receipt")).to_contain_text("5,00")
    (sale,) = sales(server)
    assert (sale["payment_method"], sale["total_cents"]) == ("cash", 500)
