"""The office's views on a hard day (owner 27.12: everything must work in every reality): the line is dead and comes
back, two people arrange the same menu, the manager of one place works on a phone, the session ends in the middle."""

from __future__ import annotations

import re
import sqlite3

import httpx
import pytest
from playwright.sync_api import expect

from test_inventory_ui import page  # noqa: F401 - fixture (server with the event worker)
from test_office_menu_ui import open_menu, state, version
from test_office_sales_ui import MGR, sold
from test_office_whole_job_ui import Work
from test_server_auth import auth_server  # noqa: F401  (fixture)

VIEWS = {"today": "#today-figures", "sales": "#sales-totals", "invoices": "#invoices-summary", "losses": "#losses-totals",
         "shifts": "#shift-list", "menu": "#menu-version"}


@pytest.mark.parametrize("answer", ["dead", 503])
def test_every_view_says_what_is_wrong_and_goes_on_when_the_line_is_back(page, answer):
    sold(page.srv)
    page.goto(f"{page.srv.base}/office/")
    broken = lambda r: r.abort() if answer == "dead" else r.fulfill(status=503, json={"message": "Server ei vasta"})      # noqa: E731
    for tab, content in VIEWS.items():
        page.click("#office-tab-kitchens")
        expect(page.locator("#office-body .place-box, #office-body .kitchen-place").first).to_be_visible()
        page.route("**/api/v1/**", broken)
        page.click(f"#office-tab-{tab}")
        body = page.locator("#office-body")
        expect(body.locator("[role=alert]").first).to_be_visible()
        expect(body).not_to_contain_text("Laadin")                       # nothing is left spinning
        page.unroute("**/api/v1/**")
        body.get_by_role("button", name=re.compile("Proovi uuesti")).click()
        expect(page.locator(content)).to_be_visible()
        expect(body.locator("[role=alert]:visible")).to_have_count(0)


def test_two_people_arrange_one_menu_and_nobody_overwrites_the_other(page):
    open_menu(page)
    page.click("#menu-from-groups")
    version(page, 1)
    loc, draft = page.locator("#menu-outlet").input_value(), state(page)["draft"]["layout"]
    r = httpx.put(f"{page.srv.base}/api/v1/catalog/menu/{loc}", headers=MGR, timeout=10, json={
        "expected_version": 1, "layout": {**draft, "groups": [*draft["groups"], {"key": "x", "label": "Teise inimese rühm"}]}})
    assert r.status_code == 200, r.text
    page.fill("#menu-group-label", "Minu rühm")
    page.keyboard.press("Enter")
    expect(page.locator("#menu-studio [role=alert]")).to_contain_text("Keegi teine muutis seda menüüd samal ajal")
    page.click("#menu-newer")
    version(page, 2)
    expect(page.locator("#menu-tree")).to_contain_text("Teise inimese rühm")
    expect(page.locator("#menu-group-label")).to_have_value("Minu rühm")  # what was typed is still there
    page.keyboard.press("Enter")
    version(page, 3)
    names = [g["label"] for g in state(page)["draft"]["layout"]["groups"]]
    assert names[-2:] == ["Teise inimese rühm", "Minu rühm"]


def test_the_manager_of_one_place_on_a_phone(browser, auth_server):  # noqa: F811
    """Mart runs one place of two: every new view works, and nothing of the other place is seen or offered."""
    w = Work(browser, auth_server, "manager")
    p = w.p
    try:
        w.visit()
        refused = []
        p.on("response", lambda r: refused.append(f"{r.status} {r.url}") if r.status in (401, 403, 404, 422, 500) else None)
        for tab, content in VIEWS.items():
            p.click(f"#office-tab-{tab}")
            expect(p.locator("#office-body")).not_to_contain_text("Laadin")
            if tab in ("today", "menu", "losses", "invoices"):
                expect(p.locator(content)).to_be_visible()
            expect(p.locator("#office-body")).not_to_contain_text("Aia kohvik")
            expect(p.locator("#place-pick .category-btn")).to_have_count(2 if tab == "sales" and p.locator("#sales-together").count() else 0)
            assert p.evaluate("document.documentElement.scrollWidth <= innerWidth"), tab
        p.click("#office-search")                                        # the whole menu, without what is refused to Mart
        hits = p.locator(".search-hit").all_inner_texts()
        assert "Kassamenüü" in hits and not {"Töötajad", "Seadmed", "Kassa seaded", "Ülekanded"} & set(hits)
        p.fill("#office-search", "aia kohvik")
        expect(p.locator("#office-search-hits")).to_contain_text("ei leitud midagi")
        p.keyboard.press("Escape")
        p.click("#office-tab-menu")
        p.click("#menu-from-groups")
        version(p, 1)
        p.click("#menu-publish")
        expect(p.locator("#menu-version")).to_contain_text("kassas on see menüü")
        assert refused == [] and w.errors == []
    finally:
        w.ctx.close()


def test_the_session_ends_in_the_middle_and_the_same_view_opens_again(browser, auth_server):  # noqa: F811
    w = Work(browser, auth_server, "owner")
    p = w.p
    try:
        w.visit()
        p.click("#office-tab-menu")
        version(p, 0)
        db = sqlite3.connect(w.db)
        db.execute("UPDATE auth_sessions SET expires_at = '2020-01-01 00:00:00' WHERE kind = 'admin'")
        db.commit()
        db.close()
        p.fill("#menu-group-label", "Hommik")
        p.keyboard.press("Enter")
        expect(p.locator("#office-login-form")).to_contain_text("Sessioon lõppes")
        expect(p.locator("#office-search-box")).to_be_hidden()
        assert p.url.endswith("#office/menu")                            # after signing in the work goes on here
        assert w.errors == []
    finally:
        w.ctx.close()
