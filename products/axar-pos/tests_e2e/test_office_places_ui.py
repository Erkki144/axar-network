"""#27 first slice: a place and its tills are set up in the office browser, no SQL.

1. The office adds a place and two tills, renames one, switches it off and on; everything
   survives a reload, and the new till is offered for device enrolment (Seadmed).
2. A duplicate code and switching off a till with an open drawer are refused with a visible
   Estonian reason, and nothing changes on the server.
"""

from __future__ import annotations

import httpx
from playwright.sync_api import expect

from test_office_admin import MANAGER, office, open_office, post, registers  # noqa: F401  (fixture)
from test_office_invoices_ui import sale


def places(srv):
    r = httpx.get(f"{srv.base}/api/v1/admin/locations", headers=MANAGER, timeout=5)
    assert r.status_code == 200, r.text
    return {p["code"]: p for p in r.json()["locations"]}


def add_register(box, code, name):
    box.locator(".register-create summary").click()
    box.locator(".register-new-code").fill(code)
    box.locator(".register-new-name").fill(name)
    box.locator(".register-add").click()


def test_office_sets_up_a_place_with_tills_that_survives_reload(office):  # noqa: F811
    p, srv = office, office.srv
    open_office(p)
    p.click("#office-tab-places")
    p.locator("#place-create summary").click()
    p.fill("#place-create .place-new-code", "SADAM")
    p.fill("#place-create .place-new-name", "Sadama kohvik")
    p.click("#place-add")
    box = p.locator('.place-box[data-location="SADAM"]')
    expect(box).to_contain_text("Kassasid pole veel")
    expect(box.locator(".place-warehouse")).to_contain_text("Sadama kohvik ladu (SADAM-LADU)")   # own stock
    add_register(box, "S1", "Sadama kassa 1")
    expect(p.locator("#office-body")).to_contain_text("See müüb, kui sellele on seotud seade")
    box = p.locator('.place-box[data-location="SADAM"]')
    add_register(box, "S2", "Sadama kassa 2")
    row = p.locator('.place-box[data-location="SADAM"] [data-register="S2"]')
    expect(row).to_contain_text("töös")
    row.locator(".register-edit").click()
    p.locator('[data-register="S2"] .register-edit-name').fill("Terrassi kassa")
    p.locator('[data-register="S2"] .register-save').click()
    row = p.locator('[data-register="S2"]')
    expect(row).to_contain_text("Terrassi kassa")
    row.locator(".register-toggle").click()
    expect(p.locator('[data-register="S2"]')).to_contain_text("välja lülitatud")

    got = places(srv)["SADAM"]
    assert got["name"] == "Sadama kohvik"
    assert [(r["code"], r["name"], r["active"]) for r in got["registers"]] == [
        ("S1", "Sadama kassa 1", True), ("S2", "Terrassi kassa", False)]

    p.reload()                                          # the office reopens on the same tab
    p.wait_for_selector('.place-box[data-location="SADAM"]')
    expect(p.locator('[data-register="S2"]')).to_contain_text("välja lülitatud")
    p.locator('[data-register="S2"] .register-toggle').click()
    expect(p.locator('[data-register="S2"]')).to_contain_text("töös")

    # The new tills are offered where a device is enrolled.
    p.click("#office-tab-devices")
    p.locator("#device-create summary").click()
    opts = p.locator("#device-new-register option").all_inner_texts()
    assert "Sadama kohvik · Sadama kassa 1" in opts and "Sadama kohvik · Terrassi kassa" in opts, opts


def test_duplicate_code_and_open_drawer_are_refused_with_a_reason(office):  # noqa: F811
    p, srv = office, office.srv
    reg = registers(srv)["KASSA1"]
    post(srv, "/api/v1/drawer/open", {"register_id": reg, "opening_float_cents": 5000}, key=False)
    before = places(srv)
    open_office(p)
    p.click("#office-tab-places")
    code = next(iter(before))
    box = p.locator(f'.place-box[data-location="{code}"]')
    add_register(box, "kassa1", "Topelt")               # codes are unique case-insensitively
    expect(box.locator(".register-create [role=status]")).to_contain_text("juba olemas")
    p.locator('[data-register="KASSA1"] .register-toggle').click()
    expect(p.locator('[data-register="KASSA1"] [role=status]')).to_contain_text("sahtel on avatud")
    assert places(srv) == before


def test_new_names_do_not_change_an_old_receipt_or_a_closed_day(office):  # noqa: F811
    """F144: the office renames a place and a till; the old receipt reads as printed, a new one has the new names."""
    p, srv = office, office.srv
    reg = registers(srv)["KASSA1"]
    place = next(x for x in places(srv).values() if any(r["id"] == reg for r in x["registers"]))
    till = next(r for r in place["registers"] if r["id"] == reg)
    post(srv, "/api/v1/drawer/open", {"register_id": reg, "opening_float_cents": 5000}, key=False)
    old = sale(srv, "KOHV", 1)

    def receipt(x):
        p.click("#office-tab-invoices")
        p.fill("#invoices-search", str(x["receipt_no"]))
        p.press("#invoices-search", "Enter")
        p.click(f"#invoice-receipt-btn-{x['receipt_no']}")
        text = p.locator(f'[data-detail="{x["id"]}"] pre')
        expect(text).to_contain_text("Kohv")
        return text.inner_text()

    open_office(p)
    before = receipt(old)
    assert f"{place['name']} · {till['name']}"[:40] in before
    p.click("#office-tab-places")
    box = p.locator(f'.place-box[data-location="{place["code"]}"]')
    box.locator(".place-edit").click()
    p.locator(".place-edit-name").fill("Uus koht")
    p.locator(".place-save").click()
    expect(p.locator(f'.place-box[data-location="{place["code"]}"]')).to_contain_text("Uus koht")
    p.locator('[data-register="KASSA1"] .register-edit').click()
    p.locator('[data-register="KASSA1"] .register-edit-name').fill("Uus kassa")
    p.locator('[data-register="KASSA1"] .register-save').click()
    expect(p.locator('[data-register="KASSA1"]')).to_contain_text("Uus kassa")
    new = sale(srv, "KOHV", 1)
    p.reload()
    assert receipt(old) == before
    assert "Uus koht · Uus kassa" in receipt(new)
