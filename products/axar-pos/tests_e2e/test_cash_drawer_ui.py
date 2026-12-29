"""#68 real browser + API test: cashier sees cash in/out and posts immutable movements."""
from playwright.sync_api import expect


def test_cash_in_out_buttons_update_only_physical_cash(phone, server):
    phone.click("#open-drawer")
    phone.fill("#float-input", "100,00")
    phone.click("#confirm-open-drawer")
    expect(phone.locator("#cash-in")).to_have_count(0)        # the order panel is only for the order
    phone.click("#drawer-menu")                                  # top row: Kassa ja vahetus
    expect(phone.locator("#dialog-title")).to_have_text("Kassa ja vahetus")
    expect(phone.locator("#cash-out")).to_be_visible()
    expect(phone.locator("#menu-close-drawer")).to_be_visible()
    phone.click("#cash-in")
    phone.fill("#cash-move-amount", "20,00")
    phone.fill("#cash-move-reason", "Vahetusraha täiendamine")
    expect(phone.locator("#confirm-cash-movement")).to_be_enabled()
    phone.click("#confirm-cash-movement")
    expect(phone.locator("#dialog-title")).to_have_text("Kassaliikumine kinnitatud")
    phone.get_by_role("button", name="Valmis").click()
    expect(phone.locator("#drawer-status")).to_contain_text("120,00 €")

    phone.click("#drawer-menu"); phone.click("#cash-out")
    phone.fill("#cash-move-amount", "40,00")
    phone.fill("#cash-move-reason", "Seifi üleandmine")
    phone.click("#confirm-cash-movement")
    expect(phone.locator("#dialog-title")).to_have_text("Kassaliikumine kinnitatud")
    phone.get_by_role("button", name="Valmis").click()
    expect(phone.locator("#drawer-status")).to_contain_text("80,00 €")

    rid = server.api("/api/v1/registers")[0]["id"]
    d = server.api(f"/api/v1/registers/{rid}/drawer")["drawer"]
    assert d["cash_in_cents"] == 2000
    assert d["cash_out_cents"] == 4000
    assert d["expected_cents"] == 8000
    assert server.api("/api/v1/reports/daily")["total_cents"] == 0


def test_unknown_cash_out_reply_retries_same_command(phone, server):
    phone.click("#open-drawer")
    phone.fill("#float-input", "100,00")
    phone.click("#confirm-open-drawer")
    requests = []

    def drop_once(route):
        requests.append(route.request.headers.get("idempotency-key"))
        if len(requests) == 1:
            route.fetch()  # Server commits; caller loses the response.
            route.abort("connectionreset")
        else:
            route.continue_()

    phone.route("**/api/v1/drawer/*/movements", drop_once)
    phone.click("#drawer-menu"); phone.click("#cash-out")
    phone.fill("#cash-move-amount", "20,00")
    phone.fill("#cash-move-reason", "Seifi üleandmine")
    phone.click("#confirm-cash-movement")
    expect(phone.locator("#modal-content")).to_contain_text("tulemus pole teada")
    phone.click("#confirm-cash-movement")   # Must re-send same key, NOT pay twice.
    expect(phone.locator("#dialog-title")).to_have_text("Kassaliikumine kinnitatud")
    assert len(requests) == 2 and requests[0] == requests[1]
    rid = server.api("/api/v1/registers")[0]["id"]
    assert server.api(f"/api/v1/registers/{rid}/drawer")["drawer"]["expected_cents"] == 8000


def test_a_closed_shift_and_its_cash_movements_are_viewable_in_office_after_reload(phone, server):
    """Button audit: what the till did with cash is stored and viewable later
    in OFFICE (Vahetused), also after a page reload."""
    from test_cashier_ui import add, pay

    phone.click("#open-drawer")
    phone.fill("#float-input", "50,00")
    phone.click("#confirm-open-drawer")
    phone.click("#drawer-menu"); phone.click("#cash-in")
    phone.fill("#cash-move-amount", "10,00")
    phone.fill("#cash-move-reason", "Vahetusraha")
    phone.click("#confirm-cash-movement")
    phone.get_by_role("button", name="Valmis").click()
    add(phone, "Kohv", 2)
    pay(phone, "5,00")
    phone.click("#next-customer")
    phone.click("#drawer-menu"); phone.click("#cash-out")
    phone.fill("#cash-move-amount", "20,00")
    phone.fill("#cash-move-reason", "Seifi")
    phone.click("#confirm-cash-movement")
    phone.get_by_role("button", name="Valmis").click()
    phone.click('[data-mode="manager"]')
    phone.click("#close-drawer")
    phone.fill("#counted-input", "45,00")                      # 50 + 10 + 5 - 20 = 45,00
    phone.click("#close-next")
    phone.click("#confirm-close")
    expect(phone.locator("#modal-content")).to_contain_text("Kassa suletud")

    office = phone.context.new_page()
    office.goto(f"{server.base}/office/")
    office.wait_for_selector("#office-tab-shifts", state="attached")
    office.reload()                                            # viewable after a reload, not only in memory
    office.click("#office-tab-shifts")
    row = office.locator("#shift-list .recon-row").first
    expect(row).to_have_class("recon-row ok")                  # closed without a variance
    for fig, text in (("float", "50,00 €"), ("sales", "5,00 € (1)"), ("in", "10,00 €"), ("out", "20,00 €"),
                      ("expected", "45,00 €"), ("counted", "45,00 €"), ("variance", "0,00 €")):
        expect(row.locator(f'.shift-figures [data-fig="{fig}"] dd')).to_have_text(text)
    row.locator(".shift-open").click()
    mv = office.locator("#shift-movements li")
    expect(mv).to_have_count(2)
    expect(mv.nth(0)).to_contain_text("Sisse 10,00 € · Vahetusraha täiendamine (Vahetusraha)")
    expect(mv.nth(1)).to_contain_text("Välja 20,00 €")
    office.close()


def test_office_shift_day_buttons_move_one_day_and_back_to_today(phone, server):
    """Usability: the manager steps through days without typing a date."""
    office = phone.context.new_page()
    office.goto(f"{server.base}/office/")
    office.click("#office-tab-shifts")
    today = office.locator("#shift-day").input_value()
    office.click("#shift-prev")
    assert office.locator("#shift-day").input_value() < today
    expect(office.locator("#office-body")).to_contain_text("Sel päeval ei avatud ühtegi kassasahtlit.")
    office.click("#shift-today")
    assert office.locator("#shift-day").input_value() == today
    expect(office.locator("#shift-today")).to_have_count(0)
    office.reload()                                                    # the office reopens on the last tab
    expect(office.locator("#office-tab-shifts")).to_have_attribute("aria-current", "page")
    office.close()
