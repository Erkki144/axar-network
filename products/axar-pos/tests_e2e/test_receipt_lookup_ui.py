"""#48 in the browser: a customer brings yesterday's receipt back; the till finds it by number.

At a till on a phone (Kohv 2,50 incl. 24 % VAT):

  float 50,00 · sale A: 1 x Kohv, cash 5,00 → moved to yesterday (business day and time)
  sale B today: 1 x Kohv
  Vahetus: today's list shows B only; "Leia tšekk" with A's number shows A with yesterday's date
  refund A's Kohv from the search result → "Välja 2,50 €"
  the drawer expects 50,00 + 2,50 + 2,50 − 2,50 = 52,50; A has 1 unit refunded
  an unknown number says so in Estonian and shows no row

Each figure is compared with the value worked out by hand above.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta

from playwright.sync_api import expect

from test_cashier_ui import add, open_drawer, pay, sales


def sell_one(phone):
    add(phone, "Kohv")
    pay(phone, "5,00")
    expect(phone.locator("#receipt")).to_contain_text("2,50")
    phone.click("#next-customer")


def test_yesterdays_receipt_is_found_by_number_and_refunded(phone, server, tmp_path):
    open_drawer(phone, "50,00")
    sell_one(phone)
    a = sales(server)[0]
    old_day = date.fromisoformat(a["business_date"]) - timedelta(days=1)
    old_at = datetime.fromisoformat(a["created_at"]) - timedelta(days=1)
    with sqlite3.connect(tmp_path / "e2e.db") as db:
        db.execute("UPDATE sales SET business_date = ?, created_at = ? WHERE id = ?",
                   (old_day.isoformat(), old_at.replace(tzinfo=None).isoformat(sep=" "), a["id"]))
    sell_one(phone)
    b = next(s for s in sales(server) if s["id"] != a["id"])

    phone.click('[data-mode="manager"]')
    today = phone.locator("#sales-list")
    expect(today.locator(f'tr[data-sale="{b["id"]}"]')).to_have_count(1)
    expect(today.locator(f'tr[data-sale="{a["id"]}"]')).to_have_count(0)          # not in today's list

    phone.fill("#receipt-find", str(a["receipt_no"]))
    phone.click("#receipt-find-go")
    found = phone.locator(f'#receipt-found tr[data-sale="{a["id"]}"]')
    expect(found).to_have_count(1)
    expect(found).to_contain_text(old_day.strftime("%d.%m.%Y"))
    expect(found).to_contain_text("2,50")
    found.locator("button", has_text="Tagasta").click()
    phone.locator('button[aria-label="Tagasta veel: Kohv"]').click()
    phone.fill("#refund-reason", "tõi eilse tšekiga tagasi")
    phone.click("#confirm-refund")
    expect(phone.locator("#refund-paid")).to_have_text("Välja 2,50 €")

    reg = server.api("/api/v1/registers")[0]["id"]
    drawer = server.api(f"/api/v1/registers/{reg}/drawer")["drawer"]
    assert (drawer["cash_sales_cents"], drawer["cash_refunds_cents"], drawer["expected_cents"]) == (500, 250, 5250)
    assert server.api(f"/api/v1/sales/{a['id']}")["lines"][0]["refunded_quantity"] == 1
    assert phone.errors == []


def test_unknown_receipt_number_is_said_plainly(phone, server):
    open_drawer(phone, "50,00")
    sell_one(phone)
    phone.click('[data-mode="manager"]')
    phone.fill("#receipt-find", "9999")
    phone.press("#receipt-find", "Enter")
    expect(phone.locator("#receipt-found")).to_contain_text("Tšekki „9999“ ei leitud")
    expect(phone.locator("#receipt-found tr")).to_have_count(0)
    phone.fill("#receipt-find", "")
    phone.click("#receipt-find-go")
    expect(phone.locator("#receipt-found")).to_have_text("Sisesta tšeki number.")
    box = phone.locator("#receipt-find").bounding_box()
    go = phone.locator("#receipt-find-go").bounding_box()
    assert box["height"] >= 48 and go["height"] >= 48 and go["x"] + go["width"] <= 390
    assert phone.errors == []
