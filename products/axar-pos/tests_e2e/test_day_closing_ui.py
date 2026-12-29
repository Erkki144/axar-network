"""X and Z reports in the real browser.

Till: the open shift's interim report (X) from the top-row Kassa menu, by
payment method, printable. Office: Vahetused -> Päeva sulgemine (Z): blocked
while a shift is open; after closing the shift, two-step close; the frozen Z
is shown and printable; the till can no longer open a shift for that day.
"""

from __future__ import annotations

import os
import re

from playwright.sync_api import expect

from test_cashier_ui import add, drawer_action, open_drawer, pay

SHOTS = os.environ.get("AXAR_SHOT_DIR")


def shot(page, name):
    if SHOTS:
        page.screenshot(path=os.path.join(SHOTS, f"{name}.png"), full_page=True)


def test_x_report_on_the_till_and_z_close_in_the_office(phone, server, browser):
    open_drawer(phone)
    add(phone, "Kohv", 2)
    pay(phone, "10,00")
    phone.click("#next-customer")

    drawer_action(phone, "x-report")
    rep = phone.locator("#closing-report")
    expect(rep).to_have_attribute("data-kind", "X")
    expect(rep).to_contain_text("X-aruanne (vahearuanne)")
    expect(rep.locator('[data-row="m-cash"]')).to_contain_text("Sularaha")
    expect(rep.locator('[data-row="count"]')).to_contain_text("1")
    expect(rep).to_contain_text("Oodatud kassas")
    expect(phone.locator("#x-print")).to_be_visible()
    shot(phone, "till-x-report")
    phone.click("#x-back")
    expect(phone.locator("#menu-close-drawer")).to_be_visible()

    office_ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    office = office_ctx.new_page()
    errors: list[str] = []
    office.on("pageerror", lambda e: errors.append(str(e)))
    office.goto(f"{server.base}/office/")
    office.click("#office-tab-shifts")
    place = office.locator("#z-section .z-place").first
    expect(place).to_contain_text("Päeva ei saa veel sulgeda")
    expect(place.locator(".z-blockers li")).to_have_count(1)

    # the cashier closes the shift (exact count) from the Kassa menu still open ...
    phone.click("#menu-close-drawer")
    expected = server.api(f"/api/v1/registers/{server.api('/api/v1/registers')[0]['id']}/drawer")["drawer"]
    phone.fill("#counted-input", f"{expected['expected_cents'] // 100},{expected['expected_cents'] % 100:02d}")
    phone.click("#close-next")
    phone.click("#confirm-close")
    expect(phone.locator("#modal-content")).to_contain_text("Kassa suletud")

    # ... and the manager closes the day: preview, two steps, frozen report
    office.click("#office-tab-shifts")
    loc = place.get_attribute("data-location")
    office.click(f"#z-preview-{loc}")
    expect(office.locator("#closing-report")).to_contain_text("eelvaade")
    office.click(f"#z-close-{loc}")
    expect(office.locator(f"#z-confirm-{loc}")).to_be_visible()
    shot(office, "office-z-confirm")
    office.click(f"#z-confirm-{loc}")
    z = office.locator("#closing-report")
    expect(z).to_contain_text("Z-aruanne nr 1")
    expect(z.locator('[data-row="m-cash"]')).to_contain_text("Sularaha")
    expect(office.locator(f"#z-print-{loc}")).to_be_visible()
    shot(office, "office-z-report")

    # no shift can be opened on that day any more
    phone.keyboard.press("Escape")
    phone.goto(f"{server.base}/one/")
    phone.click("#open-drawer")
    phone.click("#confirm-open-drawer")
    expect(phone.locator("#modal-content .dialog-error")).to_contain_text("päev on juba suletud (Z)")
    assert errors == [], errors
    office_ctx.close()


def test_a_shift_counted_in_another_days_z_shows_where_and_raises_no_alarm(phone, server, browser):
    """F74: the server marks a night shift of the day before; the office shows no sums for it and no warning."""
    open_drawer(phone)
    drawer = server.api(f"/api/v1/registers/{server.api('/api/v1/registers')[0]['id']}/drawer")["drawer"]
    office = browser.new_context(viewport={"width": 1280, "height": 900}).new_page()
    shift = {"drawer_id": drawer["id"], "register": "Kassa 1", "sale_count": 2, "expected_cents": 5750,
             "counted_cents": 5650, "variance_cents": -100}
    marked = {"value": True}

    def answer(route):
        body = route.fetch().json()
        body.update(blockers=[], cash_count_complete=True, expected_cash_cents=0, counted_cents=0, variance_cents=0,
                    shifts=[{**shift, "cash_day": "2026-03-10"} if marked["value"] else shift])
        route.fulfill(json=body)
    office.route("**/api/v1/admin/day-closures/preview*", answer)
    office.goto(f"{server.base}/office/")
    office.click("#office-tab-shifts")
    place = office.locator("#z-section .z-place").first
    expect(place).to_be_visible()
    expect(place).not_to_have_class(re.compile("warning"))
    place.locator("[id^=z-preview-]").click()
    row = office.locator(f'[data-row="shift-{drawer["id"]}"]')
    expect(row).to_contain_text("raha 10.03.2026 aruandes")
    expect(row).not_to_contain_text("56,50")
    marked["value"] = False                                     # the same shift, counted here: sums and a warning
    office.reload()
    office.click("#office-tab-shifts")
    expect(office.locator("#z-section .z-place").first).to_have_class(re.compile("warning"))
