"""Button audit G3 (13.12): bank-transfer invoices and the bank statement in the office.

Found: a bill paid "Ülekandega" at the till becomes an invoice that is paid only when a bank line with its
reference number arrives - but the invoices and the statement import existed only as an API. Nobody could
see what was still owed, nor import a statement, nor see a payment that matched nothing. Now the office
"Ülekanded" tab shows open and overdue invoices, imports a pasted statement (SANDBOX: no bank connection)
and lists what each bank line did; everything is read back from the server after a reload.
"""

from __future__ import annotations

import uuid

import httpx
from playwright.sync_api import expect

from test_office_admin import MANAGER, office, open_office, registers  # noqa: F401 - office is a fixture

SUSPECT = "Ülemakse – vaata üle"


def call(srv, method, path, body=None):
    h = {**MANAGER, "Idempotency-Key": str(uuid.uuid4())}
    r = httpx.request(method, f"{srv.base}{path}", json=body, headers=h, timeout=5)
    assert r.status_code in (200, 201), r.text
    return r.json()


def transfer_invoice(srv, customer="OÜ Puuviljad", qty=4):
    """A table bill paid by bank transfer at the till -> one invoice with a reference number."""
    reg = registers(srv)["KASSA1"]
    call(srv, "POST", "/api/v1/drawer/open", {"register_id": reg, "opening_float_cents": 5000})
    table = srv.api("/api/v1/tables")[0]["id"]
    order = call(srv, "POST", f"/api/v1/tables/{table}/order")
    coffee = next(p for p in srv.api("/api/v1/products") if p["name"] == "Kohv")
    order = call(srv, "PUT", f"/api/v1/orders/{order['id']}/lines",
                 {"version": order["version"], "lines": [{"product_id": coffee["id"], "quantity": qty}]})
    total = call(srv, "GET", f"/api/v1/orders/{order['id']}/bill")["total_cents"]
    call(srv, "POST", f"/api/v1/orders/{order['id']}/payments",
         {"method": "transfer", "register_id": reg, "expected_total_cents": total, "amount_cents": total,
          "customer_name": customer})
    return next(i for i in call(srv, "GET", "/api/v1/receivables/invoices") if i["customer_name"] == customer)


def open_tab(p):
    open_office(p)
    p.click("#office-tab-receivables")
    expect(p.locator("#receivables-summary")).to_be_visible()


def fig(p, key):
    return p.locator(f'#receivables-summary [data-fig="{key}"] dd')


def test_owed_invoice_is_paid_from_a_pasted_statement_and_stays_visible_after_reload(office):
    p, srv = office, office.srv
    inv = transfer_invoice(srv)
    half = inv["amount_cents"] // 2
    euro = lambda c: f"{c // 100},{c % 100:02d}"                                     # noqa: E731
    open_tab(p)
    row = p.locator(f'#invoice-list [data-invoice="{inv["invoice_no"]}"]')
    expect(row).to_contain_text("OÜ Puuviljad")
    expect(row).to_contain_text(inv["reference_no"])
    expect(row.locator('[data-fig="due"] dd')).to_have_text(f"{euro(inv['amount_cents'])} €")
    expect(fig(p, "open")).to_have_text(f"{euro(inv['amount_cents'])} € (1)")

    # A statement with a column-title row: half of the invoice, and a payment with a wrong reference.
    p.fill("#bank-statement", "Tehingu id;Kuupäev;Summa;Viide;Maksja\n"
                              f"TX-1;11.12.2026;{euro(half)};{inv['reference_no']};OÜ Puuviljad\n"
                              "TX-2;11.12.2026;12,00;12345678901;Mari Maasikas")
    p.click("#bank-import-save")
    expect(p.locator("#bank-import-result")).to_contain_text("Loetud sisse 2 rida")
    expect(row).to_contain_text("Osaliselt tasutud")
    expect(row.locator('[data-fig="due"] dd')).to_have_text(f"{euro(inv['amount_cents'] - half)} €")
    expect(p.locator('#bank-line-list [data-bank-tx="TX-2"]')).to_contain_text("Ei leidnud arvet")
    expect(fig(p, "review")).to_have_text("1")

    p.reload()
    p.click("#office-tab-receivables")
    expect(row.locator('[data-fig="due"] dd')).to_have_text(f"{euro(inv['amount_cents'] - half)} €")
    expect(p.locator("#bank-line-list li")).to_have_count(2)
    expect(p.locator('#bank-line-list [data-bank-tx="TX-1"]')).to_contain_text(f"arve {inv['invoice_no']}")

    # The rest, one euro too much, and the same first line again: paid, surplus kept, nothing counted twice.
    rest = inv["amount_cents"] - half + 100
    p.fill("#bank-statement", f"TX-3;2026-12-12;{euro(rest)};{inv['reference_no']};OÜ Puuviljad\n"
                              f"TX-1;11.12.2026;{euro(half)};{inv['reference_no']};OÜ Puuviljad")
    p.click("#bank-import-save")
    expect(p.locator("#bank-import-result")).to_contain_text("juba sisse loetud 1")
    expect(p.locator('#bank-line-list [data-bank-tx="TX-3"]')).to_contain_text(SUSPECT)
    expect(p.locator('#bank-line-list [data-bank-tx="TX-3"]')).to_contain_text("arvele mitte kantud 1,00 €")
    expect(row).to_have_count(0)                                                   # paid: off the owed list
    expect(fig(p, "open")).to_have_text("0,00 € (0)")
    p.click("#invoice-show-paid")
    expect(row).to_contain_text("Tasutud")
    got = call(srv, "GET", "/api/v1/receivables/invoices")[0]
    assert (got["status"], got["paid_cents"]) == ("paid", inv["amount_cents"])
    assert len(call(srv, "GET", "/api/v1/receivables/bank-transactions")) == 3


def test_a_bad_statement_is_refused_before_anything_is_sent(office):
    p, srv = office, office.srv
    transfer_invoice(srv)
    open_tab(p)
    for text, said in (("TX-1;32.12.2026;5,00;1", "Rida 1: kuupäev „32.12.2026“ ei sobi"),
                       ("TX-1;11.12.2026;5,00;1\nTX-2;11.12.2026;viis;1", "Rida 2: summa „viis“ ei sobi"),
                       ("TX-1;11.12.2026;0,00;1", "summa „0,00“ ei sobi"),
                       ("   ", "Väljavõttes pole ühtegi rida")):
        p.fill("#bank-statement", text)
        p.click("#bank-import-save")
        expect(p.locator("#bank-import-msg")).to_contain_text(said)
    assert call(srv, "GET", "/api/v1/receivables/bank-transactions") == []
    expect(p.locator("#bank-line-list")).to_have_count(0)


def test_old_unpaid_invoice_stays_visible_after_200_paid(office):
    """The actual Office screen must not turn a paginated zero into a zero balance."""
    import sqlite3
    p, srv = office, office.srv
    inv = transfer_invoice(srv, customer="Old outstanding")
    # Synthetic historical documents, not real bank transactions. Copy the
    # already-issued test invoice to exercise the exact production read model.
    with sqlite3.connect(srv.env["AXAR_POS_DATABASE_URL"].removeprefix("sqlite:///")) as db:
        db.executemany("""INSERT INTO customer_invoices
            (id, tenant_id, invoice_no, reference_no, order_id, customer_name,
             amount_cents, paid_cents, credited_cents, status, due_date, created_by, created_at)
            SELECT ?, tenant_id, ?, ?, order_id, 'Synthetic paid', amount_cents,
             amount_cents, 0, 'paid', due_date, created_by, created_at
            FROM customer_invoices WHERE id = ?""",
            [(str(uuid.uuid4()), inv["invoice_no"] + n, str(900000 + n), inv["id"])
             for n in range(1, 201)])
        db.executemany("""INSERT INTO bank_transactions
            (tenant_id, bank_tx_id, booked_date, amount_cents, reference, payer,
             allocated_cents, status, created_at)
            VALUES ('demo', ?, '2026-03-10', 100, '', 'Synthetic', ?, ?, '2026-03-10 10:00:00')""",
            [(f"synthetic-bank-{n}", 0 if n == 0 else 100,
              "unmatched" if n == 0 else "matched") for n in range(201)])
    open_tab(p)
    expect(fig(p, "review")).to_have_text("1")
    older_line = p.locator('#bank-line-list [data-bank-tx="synthetic-bank-0"]')
    expect(older_line).to_have_count(0)
    p.click("#bank-line-more")
    expect(older_line).to_contain_text("Ei leidnud arvet")
    row = p.locator(f'#invoice-list [data-invoice="{inv["invoice_no"]}"]')
    expect(row).to_contain_text("Old outstanding")
    expect(fig(p, "open")).to_have_text("10,00 € (1)")
    p.click("#invoice-show-paid")
    expect(p.locator("#invoice-list li")).to_have_count(200)
    expect(row).to_have_count(0)
    expect(fig(p, "open")).to_have_text("10,00 € (1)")
    p.click("#invoice-more")
    expect(p.locator("#invoice-list li")).to_have_count(201)
    expect(row).to_contain_text("Old outstanding")
    p.click("#invoice-show-paid")
    expect(p.locator("#invoice-list li")).to_have_count(1)
    expect(row).to_contain_text("Old outstanding")


def synthetic_lines(srv, count, review=(0,)):
    """Imported statement lines straight into the test database (the import itself takes 1000 at a time)."""
    import sqlite3
    with sqlite3.connect(srv.env["AXAR_POS_DATABASE_URL"].removeprefix("sqlite:///")) as db:
        db.executemany("""INSERT INTO bank_transactions
            (tenant_id, bank_tx_id, booked_date, amount_cents, reference, payer,
             allocated_cents, status, created_at)
            VALUES ('demo', ?, '2026-03-10', 100, '', 'Synthetic', ?, ?, '2026-03-10 10:00:00')""",
                       [(f"line-{n}", 0 if n in review else 100, "unmatched" if n in review else "matched")
                        for n in range(count)])


def test_the_lines_to_look_at_are_one_press_away_however_old(office):
    p, srv = office, office.srv
    synthetic_lines(srv, 450)
    open_tab(p)
    expect(fig(p, "review")).to_have_text("1")
    lines = p.locator("#bank-line-list li")
    expect(lines).to_have_count(200)
    p.click("#bank-line-review")
    expect(lines).to_have_count(1)
    expect(lines).to_contain_text("Ei leidnud arvet")
    expect(p.locator("#bank-line-more")).to_have_count(0)
    p.click("#bank-line-review")                                     # and back to all of them
    expect(lines).to_have_count(200)
    p.click("#bank-line-more")
    expect(lines).to_have_count(400)
    p.click("#bank-line-more")
    expect(lines).to_have_count(450)
    expect(p.locator("#bank-line-more")).to_have_count(0)


def test_a_failed_page_says_so_once_and_can_be_pressed_again(office):
    p, srv = office, office.srv
    synthetic_lines(srv, 201)
    open_tab(p)
    lines = p.locator("#bank-line-list li")
    down = lambda route: route.abort()                                                 # noqa: E731
    p.route("**/receivables/bank-transactions?*", down)
    errors = p.locator("#office-body [role=alert]")
    for _ in range(2):
        p.click("#bank-line-more")
        expect(p.locator("#bank-line-more")).to_be_enabled()
        expect(errors).to_have_count(1)
    p.click("#bank-line-review")
    expect(p.locator("#bank-line-review")).to_be_enabled()
    expect(p.locator("#bank-line-review")).to_have_text("Näita ainult üle vaadatavaid (1)")
    expect(lines).to_have_count(200)                                 # nothing on the screen was lost
    p.unroute("**/receivables/bank-transactions?*", down)
    p.click("#bank-line-more")
    expect(lines).to_have_count(201)
    p.click("#bank-line-review")
    expect(lines).to_have_count(1)


def test_a_slow_filter_never_mixes_two_lists(office):
    """The filter waits for its answer while "older lines" is pressed: the page asked for is of the list shown."""
    p, srv = office, office.srv
    synthetic_lines(srv, 201, review=(0, 5))
    open_tab(p)
    held, lines = [], p.locator("#bank-line-list li")
    p.route("**/receivables/bank-transactions?view=review*", lambda route: held.append(route))
    p.click("#bank-line-review")
    p.click("#bank-line-more")
    expect(lines).to_have_count(201)
    assert len(held) == 1                                            # the older page was not of the filtered list
    with p.expect_response("**/receivables/bank-transactions?view=review*"):
        held[0].continue_()
    expect(lines).to_have_count(201)                                 # the late answer belongs to a list that is gone
    expect(p.locator("#bank-line-review")).to_have_text("Näita ainult üle vaadatavaid (2)")
    p.unroute("**/receivables/bank-transactions?view=review*")
    p.click("#bank-line-review")                                     # and it left nothing behind: this press filters
    expect(lines).to_have_count(2)
