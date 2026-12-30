"""#48 in the browser with real logins: the cashier refunds alone up to the POS limit per receipt;
above it the manager's PIN is asked. Worked by hand (Latte 3,80, sale of 2 = 7,60, cash):

  owner sets "tagastus ilma juhatajata" 5,00
  1st Latte (3,80 ≤ 5,00): no PIN field, "Välja 3,80 €", receipt says "kassapiir, ilma juhatajata"
  2nd Latte (3,80 > 5,00 − 3,80 = 1,20 left): the PIN field is shown; Mart's PIN → "Välja 3,80 €"
  X report: Tagastused (2) −7,60; "sh ilma juhatajata, kassapiiris (1)" −3,80
  the limit lowered to 0 while a dialog is open: the server refuses (approval_required), nothing
  is paid, the till asks for the PIN in the same dialog and the refund then goes through
"""

from __future__ import annotations

import time

import httpx
from playwright.sync_api import expect

from axar_pos import auth
from test_cashier_ui import add, drawer_action, open_drawer, pay
from test_full_day_ui import cells
from test_server_auth import OWNER_PW, auth_server, login, till  # noqa: F401  (fixtures)


def owner_token(srv):
    """One back-office login per server: the fixture already used this 30 s code (no replay)."""
    if not getattr(srv, "owner_token", None):
        for step in (1, 2):
            totp = auth.totp_at(srv.env["_TOTP"], int(time.time()) // 30 + step)
            r = httpx.post(f"{srv.base}/api/v1/auth/login", json={"tenant_id": "demo", "login": "owner",
                                                                  "password": OWNER_PW, "totp": totp})
            if r.status_code == 200:
                srv.owner_token = r.json()["token"]
                break
        assert getattr(srv, "owner_token", None), r.text
    return srv.owner_token


def set_limit(srv, cents):
    tok = owner_token(srv)
    r = httpx.put(f"{srv.base}/api/v1/admin/pos-settings", headers={"Authorization": f"Bearer {tok}"},
                  json={"offline_limit_hours": 72, "refund_free_cents": cents,
                        "refund_free_staff_cents_24h": 100_000})
    assert r.status_code == 200 and r.json()["refund_free_cents"] == cents, r.text


def sell_two_lattes(till):
    open_drawer(till)
    add(till, "Latte", 2)
    pay(till, "10,00")
    expect(till.locator("#change-due")).to_have_text("Tagasi 2,40 €")
    till.click("#next-customer")
    till.click('[data-mode="manager"]')


def start_refund(till, reason="klient tagastas"):
    till.locator("#sales-list button", has_text="Tagasta").first.click()
    till.locator('#modal-content button[aria-label^="Tagasta veel"]').first.click()
    till.fill("#refund-reason", reason)


def test_cashier_refunds_alone_within_the_limit_and_the_manager_above_it(till, auth_server):
    set_limit(auth_server, 500)
    login(till, "Kati", "4829")
    sell_two_lattes(till)

    start_refund(till)
    expect(till.locator("#refund-how")).to_contain_text("saad ise tagastada kuni 5,00 €")
    expect(till.locator("#approver-pin")).to_have_count(0)                     # no PIN within the limit
    till.click("#confirm-refund")
    expect(till.locator("#refund-paid")).to_have_text("Välja 3,80 €")
    expect(till.locator("#refund-receipt")).to_contain_text("kassapiir, ilma juhatajata")
    till.locator("#modal-content button", has_text="Valmis").click()

    start_refund(till, "teine tagastus")
    expect(till.locator("#refund-how")).to_contain_text("kuni 1,20 €")
    expect(till.locator("#approver-pin")).to_be_visible()                      # 3,80 > 1,20 left
    expect(till.locator("#confirm-refund")).to_be_disabled()
    till.fill("#approver-pin", "7351")
    till.click("#confirm-refund")
    expect(till.locator("#refund-paid")).to_have_text("Välja 3,80 €")
    expect(till.locator("#refund-receipt")).to_contain_text("Kinnitas")
    till.locator("#modal-content button", has_text="Valmis").click()

    drawer_action(till, "x-report")
    x = till.locator("#closing-report")
    cells(x, "refunds", "−7,60 €")
    cells(x, "refunds-free", "−3,80 €")
    expect(x.locator('[data-row="refunds-free"]')).to_contain_text("sh ilma juhatajata, kassapiiris (1)")


def test_limit_lowered_meanwhile_the_server_refuses_and_the_till_asks_for_the_pin(till, auth_server):
    set_limit(auth_server, 500)
    login(till, "Kati", "4829")
    sell_two_lattes(till)
    start_refund(till)
    expect(till.locator("#approver-pin")).to_have_count(0)
    set_limit(auth_server, 0)                                                   # changed in the office now
    till.click("#confirm-refund")
    expect(till.locator("#modal-content")).to_contain_text("summa ületab kassapidaja piiri")
    expect(till.locator("#approver-pin")).to_be_visible()
    till.fill("#approver-pin", "7351")
    till.click("#confirm-refund")
    expect(till.locator("#refund-paid")).to_have_text("Välja 3,80 €")
