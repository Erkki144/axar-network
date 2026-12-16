"""AION review on #171 (16.12, P1): a ticket action stays locked while its request is in flight,
even when the kitchen screen re-draws the cards meanwhile, and a late list reply cannot undo it.

Before: ``ticketAction`` disabled only the tapped DOM button. A poll / live refresh that arrived
during the POST ran ``renderTicketGrid`` -> ``replaceChildren()``, which drew new, enabled
buttons for the same ticket, so a second "ready" or "start" could be sent. A list (GET) that the
server answered before the POST but that reached the screen after it put the old status back.

Real server identity: the till and the kitchen screen are enrolled devices, PIN-only login.
Network is shaped with Playwright routes on the kitchen screen only:

A. "Märgi valmis" on #1 is held; a new order (#2) re-draws the grid. #1's "ready" and "start"
   stay locked in the new DOM (a scripted click sends nothing), #2 stays usable. Released:
   exactly one ready POST for #1 and no start POST.
B. The first "Märgi valmis" on #2 fails on the network: the error names #2, the button is
   enabled again and the retry succeeds.
C. A ticket list fetched before "ready" on #3 is delivered after it: #3 stays ready, and the
   rest of that list (new order #4) is still shown.
"""

from __future__ import annotations

import re

from playwright.sync_api import expect

from test_cashier_ui import wait_quote
from test_kitchen_workflow_ui import KATI, LIIS, add_cook, device, pin_login, server_tickets
from test_server_auth import auth_server  # noqa: F401  (fixture)

LIST = re.compile(r"/api/v1/kitchen/tickets(\?.*)?$")
ACTION = re.compile(r"/api/v1/kitchen/tickets/([0-9a-f-]+)/(ready|start)$")


def sell_sandwich(till, no):
    till.click('#product-grid button[aria-label^="Lisa ostukorvi: Võileib,"]')
    wait_quote(till)
    till.click("#pay-button")
    till.click("#confirm-payment")
    expect(till.locator("#order-number")).to_have_text(f"#{no}")
    till.click("#next-customer")


def test_ticket_action_stays_locked_across_redraw_and_late_list(browser, auth_server):  # noqa: F811
    srv = auth_server
    add_cook(srv)
    errors: list[str] = []
    till = device(browser, srv, "KASSA1", "Kassa 1", {"width": 1024, "height": 768}, errors)
    kitchen = device(browser, srv, "KASSA2", "Köögiekraan", {"width": 1280, "height": 800}, errors)
    pin_login(till, KATI)
    till.click("#open-drawer"); till.click("#confirm-open-drawer")
    expect(till.locator("#drawer-status")).to_contain_text("avatud")
    pin_login(kitchen, LIIS)
    expect(kitchen.locator("#kds-grid")).to_contain_text("Köögipileteid pole.")

    posts: list[tuple[str, str]] = []          # (ticket id, action) of every action POST sent
    kitchen.on("request", lambda r: posts.append(ACTION.search(r.url).groups())
               if r.method == "POST" and ACTION.search(r.url) else None)
    held: dict[str, list] = {"post": [], "get": []}
    mode = {"post": None, "get": False}       # post: None | "hold" | "abort" (first one only)

    def on_action(route):
        if mode["post"] == "hold":
            mode["post"] = None
            held["post"].append(route)
        elif mode["post"] == "abort":
            mode["post"] = None
            route.abort("internetdisconnected")
        else:
            route.continue_()

    def on_list(route):
        if route.request.method == "GET" and mode["get"]:
            held["get"].append(route)
        else:
            route.continue_()

    kitchen.route(ACTION, on_action)
    kitchen.route(LIST, on_list)
    card = lambda no: kitchen.locator(f'.ticket[data-ticket="{no}"]')  # noqa: E731

    # -- A. lock survives a re-draw while "ready" on #1 is in flight ---------------------
    sell_sandwich(till, 1)
    expect(card(1)).to_have_attribute("data-status", "new", timeout=10_000)
    mode["post"] = "hold"
    card(1).locator(".ticket-ready").click()
    kitchen.wait_for_timeout(200)
    assert len(held["post"]) == 1, "the ready POST was not intercepted"
    t1 = ACTION.search(held["post"][0].request.url).group(1)
    sell_sandwich(till, 2)                                         # live refresh re-draws the grid
    expect(card(2)).to_be_visible(timeout=7_000)
    for sel in (".ticket-ready", ".ticket-start"):
        expect(card(1).locator(sel)).to_be_disabled()
        card(1).locator(sel).evaluate("b => b.click()")           # a tap that reaches the new DOM
    expect(card(2).locator(".ticket-ready")).to_be_enabled()      # another ticket is not locked
    card(2).locator(".ticket-start").click()
    expect(card(2)).to_have_attribute("data-status", "in_progress")
    expect(card(1).locator(".ticket-ready")).to_be_disabled()     # still in flight
    held["post"].pop().continue_()
    expect(card(1)).to_have_attribute("data-status", "ready")
    assert [p for p in posts if p[0] == t1] == [(t1, "ready")], posts

    # -- B. a failed tap unlocks; the same button is the retry --------------------------
    mode["post"] = "abort"
    card(2).locator(".ticket-ready").click()
    err = kitchen.locator("#kds-grid .pay-state.error")
    expect(err).to_contain_text("Pilet #2")
    expect(err).to_contain_text("ei märgitud valmis")
    expect(card(2)).to_have_attribute("data-status", "in_progress")
    expect(card(2).locator(".ticket-ready")).to_be_enabled()
    card(2).locator(".ticket-ready").click()
    expect(card(2)).to_have_attribute("data-status", "ready")
    expect(err).to_have_count(0)

    # -- C. a list answered before "ready" but delivered after it does not undo it -------
    sell_sandwich(till, 3)
    expect(card(3)).to_have_attribute("data-status", "new", timeout=10_000)
    mode["get"] = True
    sell_sandwich(till, 4)                                         # the screen asks for the list …
    kitchen.wait_for_timeout(300)
    for _ in range(40):
        if held["get"]:
            break
        kitchen.wait_for_timeout(100)
    assert held["get"], "no ticket list request after the new order"
    first = held["get"].pop(0)
    stale = first.fetch()                                          # … the server answers now (#3 new)
    card(3).locator(".ticket-ready").click()
    expect(card(3)).to_have_attribute("data-status", "ready")
    first.fulfill(response=stale)                                  # … and the answer arrives late
    expect(card(4)).to_be_visible()                                # the late list was applied
    expect(card(3)).to_have_attribute("data-status", "ready")      # but not over the newer ready
    mode["get"] = False
    for r in held["get"]:
        r.continue_()
    held["get"].clear()

    # -- independent check on the server ----------------------------------------------
    r = server_tickets(kitchen)
    assert r["status"] == 200, r
    st = {t["ticket_no"]: t["status"] for t in r["body"]}
    assert st == {1: "ready", 2: "ready", 3: "ready", 4: "new"}, st
    acts = [a for _, a in posts]
    assert acts.count("ready") == 4 and acts.count("start") == 1, posts   # #1, #2 failed + retry, #3
    assert errors == [], errors
    for p in (till, kitchen):
        p.context.close()
