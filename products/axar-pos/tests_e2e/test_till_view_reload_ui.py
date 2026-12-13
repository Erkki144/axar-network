"""Button audit 13.12: a reload puts the waiter back on the same screen and table.

Found: the till's mode (Lauad, Köök, Väljastus, Vahetus) and the open table lived in memory only.
After a reload the till opened on the counter screen, so a waiter with a table bill open had to find
the table again. The bill itself was safe (it lives on the server). Now this tab remembers the
screen (sessionStorage, like the staff session). A saved table is re-opened only while it still has
an open bill: a reload never creates a bill, and another register's or another person's record is
ignored.
"""

from __future__ import annotations

import json

from playwright.sync_api import expect

from test_cashier_ui import add, open_drawer, wait_quote

VIEW = "axar.one.view.v1"   # the sessionStorage entry name (not a secret)


def mode(page):
    return page.locator(".nav-item.active").get_attribute("data-mode")


def selected(page):
    return page.locator("#table-grid .table-card.selected")


def reload(page):
    page.reload()
    page.wait_for_function("""() => { const r = document.getElementById('view-root');
        return r.children.length && !r.textContent.includes('Laadin tooteid ja kassasid'); }""")


def tables(server):
    data = server.api("/api/v1/tables")
    return data["data"] if isinstance(data, dict) else data


def table_bill(server, name):
    return next(t for t in tables(server) if t["name"] == name)["open_order"]


def test_an_open_table_bill_is_back_on_screen_after_a_reload(tablet, server):
    p = tablet
    open_drawer(p)
    p.click('[data-mode="tables"]')
    p.locator("#table-grid .table-card", has_text="Laud 02").click()
    add(p, "Kohv", 2); add(p, "Võileib")
    for _ in range(50):                                # the bill is on the server before the reload
        if (table_bill(server, "Laud 02") or {}).get("item_count") == 3:
            break
        p.wait_for_timeout(100)
    wait_quote(p)
    before = (p.locator("#basket-items").inner_text(), p.locator("#total").inner_text())

    reload(p)
    assert mode(p) == "tables"
    expect(selected(p)).to_contain_text("Laud 02")
    wait_quote(p)
    assert (p.locator("#basket-items").inner_text(), p.locator("#total").inner_text()) == before
    add(p, "Kohv")                                     # and the waiter can carry on with the same bill
    expect(p.locator("#basket-count")).to_contain_text("4")
    assert table_bill(server, "Laud 02")["item_count"] == 4


def test_the_other_screens_are_remembered_too(tablet, server):
    p = tablet
    for m in ("kitchen", "pickup", "express"):
        p.click(f'[data-mode="{m}"]')
        reload(p)
        assert mode(p) == m


def test_a_reload_never_opens_a_bill_and_ignores_other_records(tablet, server):
    p = tablet
    reg = p.evaluate(f"JSON.parse(sessionStorage.getItem('{VIEW}')).registerId")
    assert table_bill(server, "Laud 03") is None
    t3 = next(t for t in tables(server) if t["name"] == "Laud 03")["id"]

    # A table that has no open bill: the till opens on the table screen, nothing selected, no bill made.
    p.evaluate("([k, v]) => sessionStorage.setItem(k, v)",
               [VIEW, json.dumps({"v": 1, "registerId": reg, "staff": None, "at": p.evaluate("Date.now()"),
                                  "mode": "tables", "tableId": t3})])
    reload(p)
    assert mode(p) == "tables"
    expect(p.locator("#table-grid .table-card").first).to_be_visible()
    expect(selected(p)).to_have_count(0)
    assert table_bill(server, "Laud 03") is None

    now = p.evaluate("Date.now()")
    for bad in ({"v": 1, "registerId": reg + 999, "staff": None, "at": now, "mode": "kitchen"},   # other till
                {"v": 1, "registerId": reg, "staff": 42, "at": now, "mode": "kitchen"},          # other person
                {"v": 1, "registerId": reg, "staff": None, "at": now - 13 * 3600 * 1000, "mode": "kitchen"},
                {"v": 1, "registerId": reg, "staff": None, "at": now, "mode": "admin"},
                {"v": 2, "registerId": reg, "staff": None, "at": now, "mode": "kitchen"}):
        p.evaluate("([k, v]) => sessionStorage.setItem(k, v)", [VIEW, json.dumps(bad)])
        reload(p)
        assert mode(p) == "express", bad
    p.evaluate("([k]) => sessionStorage.setItem(k, '{not json')", [VIEW])
    reload(p)
    assert mode(p) == "express"
