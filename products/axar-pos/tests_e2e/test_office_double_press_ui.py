"""F86: an impatient second press on a slow connection must not do the work twice."""

from __future__ import annotations

import httpx
import pytest
from playwright.sync_api import expect

from test_office_admin import MANAGER, office, open_office, post  # noqa: F401  (fixture)

# Every write takes 400 ms on its way, as on a poor connection; the page itself is not changed.
SLOW = """(() => { const real = window.fetch; window.sent = [];
  window.fetch = async (url, o = {}) => {
    const m = (o.method || 'GET').toUpperCase();
    if (m !== 'GET') { window.sent.push(m + ' ' + new URL(url, location.href).pathname); await new Promise((r) => setTimeout(r, 400)); }
    return real(url, o);
  }; })()"""


def group(p):
    p.click("#office-tab-catalog"); p.click("#group-new summary"); p.fill("#group-name", "Hooaeg"); return "#group-submit"


def table(p):
    p.click("#office-tab-tables"); p.locator(".floor-cell.empty").first.click()
    p.fill(".table-new-name", "Terrass 9"); return ".table-add"


def pin(p):
    post(p.srv, "/api/v1/admin/staff", {"display_name": "Mari", "roles": [{"role": "cashier"}]}, key=False)
    p.click("#office-tab-staff"); return ".staff-gen-pin >> nth=0"


def price_list(p):
    p.click("#office-tab-catalog"); p.fill("#list-name", "Suvi"); return "#list-submit"


def item(p):
    p.click("[data-area=inventory]"); p.click("[data-tab=items]"); p.fill("#item-new-name", "Nisujahu"); return "#item-new-add"


def item_group(p):
    p.click("[data-area=inventory]"); p.click("[data-tab=items]"); p.fill("#grp-new-name", "Kuivained"); return "#grp-add"


def named(srv, path, name):
    """How many rows the server now has with that name, whatever the shape of the list."""
    r = httpx.get(srv.base + path, headers=MANAGER, timeout=5)
    assert r.status_code == 200, r.text
    todo, n = [r.json()], 0
    while todo:
        x = todo.pop()
        if isinstance(x, dict):
            n += x.get("name") == name
            todo += x.values()
        elif isinstance(x, list):
            todo += x
    return n


FORMS = [(group, "/api/v1/catalog/groups", "Hooaeg"), (table, "/api/v1/admin/tables", "Terrass 9"), (pin, None, None),
         (price_list, "/api/v1/pricing/lists", "Suvi"), (item, "/api/v1/inventory/items", "Nisujahu"),
         (item_group, "/api/v1/inventory/item-groups", "Kuivained")]


@pytest.mark.parametrize("form, path, name", FORMS, ids=[f[0].__name__ for f in FORMS])
def test_a_second_press_while_the_first_is_on_its_way_does_nothing(office, form, path, name):  # noqa: F811
    p = office
    p.add_init_script(SLOW)
    open_office(p)
    button = p.locator(form(p))
    expect(button).to_be_enabled()
    button.evaluate("(b) => { b.click(); setTimeout(() => b.click(), 120); }")
    p.wait_for_timeout(1500)
    sent = p.evaluate("window.sent")
    rows = named(p.srv, path, name) if path else 1
    assert (len(sent), rows) == (1, 1), sent


def test_the_guard_lets_the_next_press_through_after_a_refusal(office):  # noqa: F811
    p = office
    p.add_init_script(SLOW)
    open_office(p)
    p.click("[data-area=inventory]"); p.click("[data-tab=items]")
    p.click("#item-new-add")                                       # no name yet: refused on the page
    expect(p.locator("#grp-msg")).to_contain_text("Sisesta kauba nimi")
    p.fill("#item-new-name", "Nisujahu")
    p.locator("#item-new-add").dblclick()                          # as people do
    expect(p.locator("#item-new-add")).to_have_attribute("aria-busy", "true")
    expect(p.locator(".grp-items")).to_contain_text("Nisujahu")
    assert named(p.srv, "/api/v1/inventory/items", "Nisujahu") == 1
