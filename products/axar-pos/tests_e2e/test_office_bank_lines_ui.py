"""F106: the bank lines to look at can be finished in the office - put on an invoice, or closed with a reason."""

from __future__ import annotations

from playwright.sync_api import expect

from test_office_admin import office  # noqa: F401 - office is a fixture
from test_office_receivables_ui import call, fig, open_tab, transfer_invoice

BANK = "/api/v1/receivables/bank-transactions"


def bring(srv, *lines):
    call(srv, "POST", "/api/v1/receivables/bank-import", {"lines": [
        {"bank_tx_id": tx, "booked_date": "2026-12-11", "amount_cents": cents, "reference": "", "payer": payer}
        for tx, cents, payer in lines]})


def row(p, tx):
    return p.locator(f'#bank-line-list [data-bank-tx="{tx}"]')


def test_a_payment_without_a_reference_is_put_on_its_invoice_in_two_presses(office):
    p, srv = office, office.srv
    inv = transfer_invoice(srv)                                                        # 4 x 2,50 = 10,00
    bring(srv, ("TX-1", 1250, "Mari Maasikas"))
    open_tab(p)
    expect(fig(p, "review")).to_have_text("1")
    row(p, "TX-1").get_by_role("button", name="Lahenda").click()
    offer = row(p, "TX-1").locator(f'[data-candidate="{inv["invoice_no"]}"]')
    expect(offer).to_contain_text("OÜ Puuviljad")
    expect(offer).to_contain_text("pangareale jääb üle 2,50 €")
    offer.get_by_role("button", name=f"Kanna 10,00 € arvele {inv['invoice_no']}").click()
    expect(fig(p, "open")).to_have_text("0,00 € (0)")
    expect(row(p, "TX-1")).to_contain_text(f"10,00 € kantud arvele {inv['invoice_no']}")
    expect(fig(p, "review")).to_have_text("1")                                         # 2,50 is still nobody's

    row(p, "TX-1").get_by_role("button", name="Lahenda").click()
    expect(row(p, "TX-1")).to_contain_text("Arvele kandmata 2,50 €")
    expect(row(p, "TX-1")).to_contain_text("Tasumata arveid ei ole.")
    row(p, "TX-1").get_by_role("button", name="Märgi üle vaadatuks").click()           # a reason first
    expect(row(p, "TX-1")).to_contain_text("Kirjuta põhjus.")
    row(p, "TX-1").get_by_role("button", name="Raha tagastatud maksjale").click()
    p.keyboard.press("Enter")
    expect(fig(p, "review")).to_have_text("0")
    p.reload()
    p.click("#office-tab-receivables")
    expect(row(p, "TX-1")).to_contain_text("Üle vaadatud: Raha tagastatud maksjale")
    expect(row(p, "TX-1")).to_contain_text("arvele mitte kantud 2,50 €")
    expect(row(p, "TX-1").get_by_role("button")).to_have_count(0)
    got = call(srv, "GET", "/api/v1/receivables/invoices")[0]
    assert (got["status"], got["paid_cents"]) == ("paid", 1000)


def test_a_lost_answer_pressed_again_puts_the_money_on_once(office):
    p, srv = office, office.srv
    transfer_invoice(srv)
    bring(srv, ("TX-1", 400, "Mari"))
    open_tab(p)
    row(p, "TX-1").get_by_role("button", name="Lahenda").click()
    go = row(p, "TX-1").get_by_role("button", name="Kanna 4,00 €")
    keys = []

    def lose(route):
        keys.append(route.request.headers["idempotency-key"])
        route.fetch()                                                                 # the server did it ...
        route.abort()                                                                 # ... and nobody heard
    p.route("**/decisions", lose)
    go.click()
    expect(row(p, "TX-1").get_by_role("alert")).to_be_visible()
    p.unroute("**/decisions", lose)
    p.on("request", lambda r: keys.append(r.headers["idempotency-key"]) if r.url.endswith("/decisions") else None)
    go.click()
    expect(row(p, "TX-1")).to_contain_text("4,00 € kantud arvele")
    assert len(keys) == 2 and keys[0] == keys[1]
    assert call(srv, "GET", "/api/v1/receivables/invoices")[0]["paid_cents"] == 400
    assert len(call(srv, "GET", BANK)[0]["decisions"]) == 1


def test_somebody_else_decided_first_and_the_office_says_so(office):
    p, srv = office, office.srv
    transfer_invoice(srv)
    bring(srv, ("TX-1", 400, "Mari"), ("TX-2", -300, "Pank"))
    open_tab(p)
    p.click("#bank-line-review")
    expect(p.locator("#bank-line-review")).to_have_text("Näita kõiki pangaridu")
    row(p, "TX-1").get_by_role("button", name="Lahenda").click()
    expect(row(p, "TX-1").get_by_role("button", name="Kanna 4,00 €")).to_be_visible()   # offered before the other person decides
    line = next(x for x in call(srv, "GET", BANK) if x["bank_tx_id"] == "TX-1")
    call(srv, "POST", f"{BANK}/{line['id']}/decisions", {"version": 0, "note": "Ei ole arve makse"})
    row(p, "TX-1").get_by_role("button", name="Kanna 4,00 €").click()
    expect(row(p, "TX-1").get_by_role("alert")).to_contain_text("Keegi lahendas selle pangarea vahepeal")
    p.click("#receivables-refresh")
    expect(row(p, "TX-1")).to_have_count(0)                                           # the list still shows only open ones
    row(p, "TX-2").get_by_role("button", name="Lahenda").click()                     # money out: no invoice is offered
    expect(row(p, "TX-2").get_by_role("button", name="Kanna")).to_have_count(0)
    row(p, "TX-2").get_by_label("Põhjus").fill("Panga teenustasu")
    row(p, "TX-2").get_by_role("button", name="Märgi üle vaadatuks").click()
    expect(p.locator("#office-body")).to_contain_text("Kõik pangaread on üle vaadatud.")
    assert call(srv, "GET", "/api/v1/receivables/invoices")[0]["paid_cents"] == 0


def test_the_right_invoice_is_found_by_name_and_a_late_answer_changes_nothing(office):
    p, srv = office, office.srv
    p.set_viewport_size({"width": 390, "height": 844})
    inv = transfer_invoice(srv)
    bring(srv, ("TX-1", 400, "Mari"))
    open_tab(p)
    row(p, "TX-1").get_by_role("button", name="Lahenda").click()
    offers = row(p, "TX-1").locator("[data-candidate]")
    expect(offers).to_have_count(1)
    find = row(p, "TX-1").get_by_label("Otsi tasumata arvet")
    held = []
    p.route("**/invoices?q=zzz", lambda route: held.append(route))
    with p.expect_request("**/invoices?q=zzz"):
        find.fill("zzz")
    with p.expect_response("**/invoices?q=puuviljad"):
        find.fill("puuviljad")
    expect(offers).to_have_count(1)
    with p.expect_response("**/invoices?q=zzz"):
        held[0].continue_()
    expect(offers).to_have_attribute("data-candidate", str(inv["invoice_no"]))        # the older question lost
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    find.fill("sellist pole")
    expect(row(p, "TX-1")).to_contain_text("Sellist tasumata arvet ei leitud.")


def test_pending_bank_filter_does_not_eat_decision_press(office):
    p,srv=office,office.srv
    transfer_invoice(srv)
    bring(srv,("TX-1",400,"Mari"),("TX-2",-300,"Pank"))
    open_tab(p)
    held=[];pattern="**/receivables/bank-transactions?view=review*"
    def hold(route):held.append(route)
    p.route(pattern,hold)
    try:
        with p.expect_request(pattern):p.click("#bank-line-review")
        expect(row(p,"TX-1").get_by_role("button",name="Lahenda")).to_be_disabled(timeout=1500)
        assert len(held)==1
        held.pop(0).fulfill(status=503,content_type="application/json",body='{"detail":"Synthetic temporary error"}')
        expect(row(p,"TX-1").get_by_role("button",name="Lahenda")).to_be_enabled()
    finally:
        p.unroute(pattern,hold)
        for route in held:
            try:route.abort()
            except Exception:pass
    p.click("#bank-line-review")
    expect(p.locator("#bank-line-review")).to_have_text("Näita kõiki pangaridu")
    row(p,"TX-1").get_by_role("button",name="Lahenda").click()
    expect(row(p,"TX-1").get_by_role("button",name="Kanna 4,00 €")).to_be_visible()
    row(p,"TX-1").get_by_role("button",name="Kanna 4,00 €").click()
    expect(row(p,"TX-1")).to_have_count(0)
    assert call(srv,"GET","/api/v1/receivables/invoices")[0]["paid_cents"]==400
    assert len(next(x for x in call(srv,"GET",BANK) if x["bank_tx_id"]=="TX-1")["decisions"])==1
