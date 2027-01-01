"""Issue #11 backend support: server price quote and the AXAR ONE UI assets."""

import re
from pathlib import Path

import pytest
from sqlalchemy import func, select

from axar_pos.models import OutboxEvent, Sale

STATIC_ONE = Path(__file__).resolve().parents[1] / "axar_pos" / "static" / "one"
STATIC_OFFICE = STATIC_ONE.parent / "office"   # #76: separate office application


def quote(api, lines):
    return api.post("/api/v1/sales/quote",
                    {"lines": [{"product_id": api.product_id(sku), "quantity": q} for sku, q in lines]})


def test_quote_matches_the_real_sale_exactly(a):
    a.open_drawer()
    q = quote(a, [("KOHV", 2), ("SAI", 1), ("RAAMAT", 1)])
    assert q.status_code == 200, q.text
    q = q.json()
    sale = a.sell([("KOHV", 2), ("SAI", 1), ("RAAMAT", 1)], 3000).json()
    for k in ("total_cents", "vat_cents", "net_cents", "cash_rounding_cents", "cash_due_cents"):
        assert q[k] == sale[k], k
    assert [(x["gross_cents"], x["vat_cents"], x["vat_rate_bp"]) for x in q["lines"]] == \
        [(x["gross_cents"], x["vat_cents"], x["vat_rate_bp"]) for x in sale["lines"]]
    assert q["binding"] is False


def test_quote_writes_nothing_and_needs_no_open_drawer(a, app):
    r = quote(a, [("KOHV", 1)])  # drawer closed: quoting is still allowed
    assert r.status_code == 200
    with app.state.session_factory() as s:
        assert s.scalar(select(func.count()).select_from(Sale)) == 0
        assert s.scalar(select(func.count()).select_from(OutboxEvent)) == 0


def test_quote_is_tenant_scoped(a, b):
    r = a.post("/api/v1/sales/quote",
               {"lines": [{"product_id": b.product_id("B-SECRET"), "quantity": 1}]})
    assert r.status_code == 404


@pytest.mark.parametrize("body", [
    {"lines": []},
    {"lines": [{"product_id": 1, "quantity": 0}]},
    {"lines": [{"product_id": 1, "quantity": 1.0}]},
    {"lines": [{"product_id": 1, "quantity": 1, "price_cents": 1}]},
    {"lines": [{"product_id": 1, "quantity": 1}], "total_cents": 1},
])
def test_quote_rejects_bad_input(a, body):
    assert a.post("/api/v1/sales/quote", body).status_code == 422


def test_quote_requires_identity(client):
    assert client.post("/api/v1/sales/quote", json={"lines": [{"product_id": 1, "quantity": 1}]}).status_code == 401


def test_products_expose_menu_category(a):
    cats = {p["sku"]: p["category"] for p in a.get("/api/v1/products").json()}
    assert cats["KOHV"] == "Muud"  # fixture products use the default category


def test_ui_assets_served_with_safe_headers(client):
    r = client.get("/one/app.mjs")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/javascript")
    assert r.headers["cache-control"] == "no-store"
    assert client.get("/one/").status_code == 200
    assert client.get("/one/styles.css").status_code == 200


def test_ui_has_no_client_side_money_authority():
    """Guard against re-introducing browser-side VAT/rounding (AION contract)."""
    src = "\n".join(p.read_text(encoding="utf-8") for p in [*STATIC_ONE.glob("*.mjs"), *STATIC_OFFICE.glob("*.mjs")])
    for forbidden in ("vatIncluded", "cashRounded", "cartSummary", "rateBp", "vat_from_gross"):
        assert forbidden not in src, forbidden
    # Every money POST goes through one function that always sends the
    # journaled Idempotency-Key: sale, bill tender (C3), refund, cash move and recovery.
    assert "'Idempotency-Key': rec.key" in src
    assert src.count("await runMoneyOperation(") == 5  # #68 physical cash move uses the same durable journal
    # Every other write is a NON-money endpoint; money paths are only ever sent
    # as rec.path from the journal (sale, bill payment, refund, cash movement).
    writes = re.findall(r"(?:api|call)\((`[^`]*`|'[^']*'|[\w.]+), \{ method: '(POST|PUT)'", src)
    paths = sorted(p for p, _ in writes)
    assert paths == sorted([
        "rec.path",
        # what an event really cost, and taking it back (catering-costs.mjs): written down with its source, nothing is paid
        "path",
        # goods out of the stock for an event, and back (catering-goods.mjs): the server counts their cost, no money moves
        "path",
        # catering offers: a version, or what became of it (the sender takes its path; no money moves)
        "path",
        # the till's buttons: a draft of how they stand, and its publication
        "menu", "`${path()}/publish`",
        "'/api/v1/sales/quote'", "'/api/v1/drawer/open'", "`/api/v1/drawer/${d.id}/close`",
        "`/api/v1/tables/${id}/order`", "`/api/v1/orders/${order.id}/lines`",
        "`/api/v1/orders/${o.id}/kitchen`",
        # S1 express card: get the register's hidden express bill, put the basket on it (no money)
        "`/api/v1/registers/${S.registerId}/express-order`",
        # sold-out mark ("otsas") at this till's place: no money
        "`/api/v1/registers/${S.registerId}/sold-out`", "`/api/v1/orders/${order.id}/lines`", "`/api/v1/kitchen/tickets/${tk.id}/lines/${line.line_id}/done`", "`/api/v1/kitchen/tickets/${tk.id}/ready`", "`/api/v1/kitchen/tickets/${tk.id}/recall`", "`/api/v1/kitchen/tickets/${tk.id}/served`", "`/api/v1/kitchen/tickets/${tk.id}/start`",
        # CATERING (#408): figures to look at, an event's estimate, named menus; no money, stock or booking
        # a dish's steps and pictures (30.12): no stock, no money
        "`${P}/dish-card`", "`${P}/dish-pictures`", "`${P}/dish-pictures/${p}/${what}`",
        "`${P}/offers/look`", "`${P}/preview`", "`${P}/drafts`", "`${P}/menus`", "`${P}/menus`",
        # PEOPLE office (API = /api/v1/admin/people): shifts, clock time, a new job name; working time, no money
        "`${API}/clock-approve`", "`${API}/clock-review`", "`${API}/positions`", "`${API}/work-batch`", "`${API}/work-batch`", "`${API}/work-shares`", "`${API}/work`", "`${API}/work`",
        # identity (RFC-0002): enrol, PIN login, logout, two step-up approvals
        "'/api/v1/auth/devices/enroll'", "'/api/v1/auth/pin-login'", "'/api/v1/auth/logout'",
        "'/api/v1/auth/approvals'",  # 29.12: a manager's word for a whole bill's discount
        "'/api/v1/auth/approvals'", "'/api/v1/auth/approvals'", "'/api/v1/auth/approvals'",
        "'/api/v1/auth/approvals'",
        # inventory screens (#14): master data, invoice draft/post, recipes
        "'/api/v1/inventory/suppliers'", "'/api/v1/inventory/items'", "'/api/v1/inventory/documents'",
        "`/api/v1/inventory/documents/${d.id}/post`", "`/api/v1/inventory/documents/${d.id}/returns`",
        "'/api/v1/inventory/credits'", "`/api/v1/inventory/credits/${c.id}/cancel`",  # G8: stock back to supplier, keyed by return no
        "'/api/v1/inventory/production'",  # G8: batch production (keyed; own place's warehouse; audited)
        # P1 packs: made on an invoice line or on the stock card, retired/renamed there (no money; audited)
        "`/api/v1/inventory/items/${g.item_id}/allergens`",      # what the goods contain (P2)
        "`/api/v1/inventory/items/${itemId}/packs`", "`/api/v1/inventory/items/${r.item_id}/packs`",
        "`/api/v1/inventory/packs/${x.id}`", "'/api/v1/inventory/receiving/match'",
        "'/api/v1/inventory/suppliers'",  # a new supplier typed on the order page
        "'/api/v1/inventory/orders'", "`/api/v1/inventory/orders/${o.id}`",  # what was asked from a supplier (audited; no money, no stock)
        "'/api/v1/inventory/levels'", "'/api/v1/inventory/levels'",  # when goods are ordered, per warehouse (audited; no money, no stock)
        # PRODUCT CORE S2: what arrived per line (append-only, audited; the invoice posts only that)
        "`/api/v1/inventory/documents/${d.id}/cancel`", "`/api/v1/inventory/documents/${d.id}/lines/${lineNo}/check`",
        # PRODUCT CORE G1: stock item groups and moving items between them (master data, audited, no stock)
        "'/api/v1/inventory/item-groups'", "`/api/v1/inventory/item-groups/${g.id}`", "`/api/v1/inventory/item-groups/${g.id}`",
        "'/api/v1/inventory/items'", "'/api/v1/inventory/items/regroup'",
        # G8 Tootmine: a new finished good, its batch recipe and the batch recipe's live cost
        "'/api/v1/inventory/items'", "'/api/v1/inventory/recipes'", "'/api/v1/inventory/recipes/preview'",
        # G8 Laod: add a warehouse; rename it / make it the one the place's sales take stock from (audited)
        "'/api/v1/inventory/warehouses'", "`/api/v1/inventory/warehouses/${w.id}`",
        # goods and suppliers that exist are corrected (names, numbers, kind, group; audited, no stock, no money)
        "`/api/v1/inventory/items/${r.id}`", "`/api/v1/inventory/items/${r.id}/in-use`", "`/api/v1/inventory/suppliers/${r.id}`",
        "'/api/v1/inventory/recipes'",
        "`/api/v1/inventory/items/${r.id}/used-in/preview`",  # what the recipes cost now and after; saves nothing
        "`/api/v1/inventory/items/${r.id}/used-in`",  # other goods or another quantity in many recipes: new versions, audited
        "'/api/v1/inventory/sell-item'",  # G8: which stock item an offer takes (no money moves)
        # the product card's stock part: a new ingredient or a ready item, its group, "takes nothing from stock"
        "'/api/v1/inventory/items'", "'/api/v1/inventory/item-groups'", "'/api/v1/inventory/sell-item'",
        "`/api/v1/catalog/discounts/${d.id}`",  # 30.12: change a named discount or take it out of use
        "`/api/v1/catalog/products/${product.id}`",
        "'/api/v1/inventory/transfers'",  # #14 goods between warehouses (keyed, no money moves)
        # #60 S1: write-off (keyed; own place's warehouse; audited) and stocktake draft/lines/post/cancel
        "'/api/v1/inventory/write-offs'", "'/api/v1/inventory/counts'", "`/api/v1/inventory/counts/${c.id}/lines${blind ? '?blind=true' : ''}`",
        "`/api/v1/inventory/counts/${c.id}/post`", "`/api/v1/inventory/counts/${c.id}/cancel`",
        # G3 sandbox bank statement: each line is applied once by its bank transaction id (server-side)
        "'/api/v1/receivables/bank-import'",
        # F106: a person says what a bank line was for (keyed; the server finds the sum and refuses any other)
        "`/api/v1/receivables/bank-transactions/${line.id}/decisions`",
        # C3: ask the (mock) provider about a lost card answer; creates no money
        "`/api/v1/payments/${paymentId}/reconcile`",
        # office (#60 P0-2): back-office login / logout, POS settings, offline review queue
        "'/api/v1/auth/login'", "'/api/v1/auth/logout'", "'/api/v1/admin/pos-settings'",
        # office application (#76): its own login / logout
        "'/api/v1/auth/login'", "'/api/v1/auth/logout'",
        "`/api/v1/sales/${sale.id}/kitchen`",  # 07.12: paid counter sale -> kitchen ticket (no money moves)
        "`/api/v1/orders/${o.id}/void`",  # 07.12: void a sent item on an OPEN bill (no money moves)
        "`/api/v1/orders/${o.id}/discount`",  # 29.12: % off every line of an OPEN bill, also the counter's
        "`/api/v1/orders/${order.id}/discount`",  # the same discount again after the counter basket was written anew
        "`/api/v1/orders/${order.id}/lines/${ln.product_id}/discount`",  # a counter line's own discount onto the hidden bill
        "`/api/v1/orders/${o.id}/lines/${d.product.id}/discount`",  # 07.12: % off a line of an OPEN bill
        "`/api/v1/orders/${o.id}/move`", "`/api/v1/orders/${o.id}/merge`",  # 07.12: tables; no money moves
        "`/api/v1/orders/${o.id}/guests`",  # how many sit at the table: no money depends on it
        "`/api/v1/orders/${o.id}/release`",  # F63: an EMPTY bill is closed; the server refuses goods or money
        "`/api/v1/orders/${o.id}/delivered`",  # F67: ready food is at the table; repeatable, no money moves
        "`/api/v1/orders/${o.id}/split`",  # 08.12: some items to another table; no money moves
        # 29.12: onto a bill of their own at the same table (first only what each would owe), and back; no money moves
        "`/api/v1/orders/${b.orderId}/split`", "`/api/v1/orders/${b.orderId}/split/preview`", "`/api/v1/orders/${o.id}/merge`",
        "`/api/v1/sync/quarantine/${r.id}/retry`", "`/api/v1/sync/quarantine/${r.id}/dismiss`",
        "`/api/v1/sync/quarantine/${r.id}/accept-older-price`",      # the server proves the amount; only the change is named
        "`/api/v1/sync/quarantine/${r.id}/accept-discounts`",        # approves only what the till already gave
        "`/api/v1/sync/quarantine/${r.id}/accept-money-only`",       # the till's own amount; only what cannot move is left out
        # catalog + prices (P1-1a): card fields and price PROPOSALS; approval is a second person's
        "'/api/v1/catalog/products'", "`/api/v1/catalog/products/${p.id}`", "`/api/v1/catalog/products/${p.id}/variants`",
        "`/api/v1/catalog/products/${p.id}/extras`", "`/api/v1/catalog/extras/${x.link_id}/remove`",   # offered or not; a new one's price is a proposal
        "'/api/v1/catalog/combos'", "`/api/v1/catalog/combos/${c.id}`", "`/api/v1/catalog/combos/${c.id}/active`",
        "`/api/v1/catalog/combos/versions/${v.id}/${what}`",    # 30.12: a combo is proposed; its price holds once another person approves
        "'/api/v1/catalog/discounts'",  # 30.12: a named discount for the tills
        # 30.12, the product's card: a discount put on it or taken off, a shelf counted (a count like any other), a setting changed in the list
        "`/api/v1/catalog/products/${p.id}/discounts/${x.id}`", "`/api/v1/inventory/items/${x.item_id}/count`", "`/api/v1/catalog/products/${p.id}`",
        "'/api/v1/catalog/groups'", "'/api/v1/catalog/groups'", "`/api/v1/catalog/groups/${g.id}`",   # its own form, and beside a new product
        # products between groups (a look, then the same), the groups' order, headings made into groups: no price changes
        "'/api/v1/catalog/products/regroup'", "'/api/v1/catalog/groups/order'", "'/api/v1/catalog/old-headings/adopt'",
        # products from a file: a look (writes nothing), then exactly what was seen; prices stay proposals
        "'/api/v1/catalog/import/preview'", "'/api/v1/catalog/import'",
        "'/api/v1/pricing/lists/import/preview'", "'/api/v1/pricing/lists/import'",
        "'/api/v1/inventory/items/import/preview'", "'/api/v1/inventory/items/import'",
        "'/api/v1/inventory/recipes/import/preview'", "'/api/v1/inventory/recipes/import'",
        "'/api/v1/inventory/batch-recipes/import/preview'", "'/api/v1/inventory/batch-recipes/import'",
        "'/api/v1/pricing/prices/approve'",  # several proposals of somebody else at once (four eyes)
        # the prices of one product at its places (proposals, all or none); a place leaves a shared list, no price changes
        # K7: a price by the hour is proposed; another person's yes, a refusal and the end are steps of it (no money moves)
        "`/api/v1/pricing/products/${p.id}/time-prices`", "`/api/v1/pricing/time-prices/${v.id}/${what}`",
        "`/api/v1/pricing/products/${p.id}/prices`", "`/api/v1/pricing/outlets/${x.id}/own-list`",
        "`/api/v1/pricing/prices/${v.id}/approve`",
        "`/api/v1/pricing/prices/${v.id}/reject`", "`/api/v1/pricing/prices/${v.id}/withdraw`",
        # margins: a price PROPOSAL (four eyes) and how much of a price the ingredients may cost (advice; audited)
        "'/api/v1/pricing/prices'", "'/api/v1/pricing/cost-limits'",
        "'/api/v1/pricing/lists'", "`/api/v1/pricing/outlets/${o.id}`",
        # staff, PINs and till grants (#81): the server generates the PIN; grants are office-only
        "'/api/v1/admin/staff'",  # button audit 13.12: person + grants + generated PIN in ONE call
        "`/api/v1/admin/staff/${s.id}/pin/generate`", "`/api/v1/admin/staff/${s.id}/registers`",
        "`/api/v1/admin/staff/${s.id}`",  # F112: name, roles and tills of the same person; refused on an older picture
        # button audit G4/G7: devices (one-time enrolment code, revoke) and leaving staff
        "'/api/v1/admin/enrollment-codes'", "`/api/v1/admin/devices/${d.id}/revoke`",
        "`/api/v1/admin/staff/${s.id}/deactivate`",
        "`/api/v1/admin/staff/${s.id}/return`",  # F124: the same person again, with a PIN the server draws
        "`/api/v1/admin/staff/${s.id}/pin/generate`",  # F124: when the answer with that PIN was lost
        "`/api/v1/admin/staff/${me.staff_id}/pin/generate`",  # F213: a manager's own PIN
        "`/api/v1/admin/staff/${created.id}/pin/generate`",  # F116: the answer with the PIN was lost, so a new one
        "`/api/v1/admin/staff/${s.id}/credentials`",  # #60: owner gives a manager office access
        # Z report: closes a business day (office, freezes figures; moves no money)
        "'/api/v1/admin/day-closures'",
        # #81 the shift of a till that is gone: a count, once only (a second one is 409)
        "`/api/v1/admin/drawers/${d.id}/close`",
        # 08.12 kitchens + till->kitchen routes (office only; no money moves)
        "'/api/v1/admin/kitchens'", "`/api/v1/admin/kitchens/${k.id}`", "`/api/v1/admin/kitchens/${k.id}`",
        "'/api/v1/admin/kitchen-routes'", "'/api/v1/admin/kitchen-timers'",
        # #27 places and tills from the office (no money moves; a till with an open drawer stays on)
        "'/api/v1/admin/locations'", "`/api/v1/admin/locations/${p.id}`", "'/api/v1/admin/registers'",
        "`/api/v1/admin/registers/${r.id}`", "`/api/v1/admin/registers/${r.id}`",
        # #32 buildings: which place stands in which house, and its name (no money moves; audited)
        "`/api/v1/admin/locations/${p.id}/building`", "`/api/v1/admin/buildings/${b.id}`",
        # 09.12 tables + floor map (office only; no money moves)
        "'/api/v1/admin/tables'", "`/api/v1/admin/tables/${sel.id}`", "`/api/v1/admin/tables/${t.id}`",
        # P1-6 invoice log: per-register receipt series (prefix + next number); audited, moves no money
        "`/api/v1/admin/registers/${r.id}/receipt-series`",
    ]), paths
    assert src.count("method: 'POST'") + src.count("method: 'PUT'") == len(writes)
    for money in ("/api/v1/sales/cash'", "/pay-cash`", "/refunds`", "/payments`"):
        assert all(money not in p for p in paths), money
    # No silent success: the only "Makse kinnitatud" is rendered from the server response.
    assert len(re.findall(r"Makse kinnitatud", src)) >= 1


def test_till_and_office_are_separate_applications():
    """#76: the till bundle has no office code or navigation; the office bundle
    has no till money operations. Shared: design system, format helpers and the
    read-only X/Z report view."""
    till_html = (STATIC_ONE / "index.html").read_text(encoding="utf-8")
    till_js = "\n".join(p.read_text(encoding="utf-8") for p in STATIC_ONE.glob("*.mjs"))
    for forbidden in ('data-mode="office"', 'data-mode="inventory"'):
        assert forbidden not in till_html, forbidden
    for forbidden in ("office.mjs", "office-catalog.mjs", "inventory.mjs", "createOffice", "createInventory",
                      "/api/v1/catalog/", "/api/v1/pricing/", "/api/v1/inventory/", "/api/v1/admin/"):
        assert forbidden not in till_js, forbidden
    assert not (STATIC_ONE / "office.mjs").exists() and not (STATIC_ONE / "inventory.mjs").exists()
    office_js = "\n".join(p.read_text(encoding="utf-8") for p in STATIC_OFFICE.glob("*.mjs"))
    for forbidden in ("/api/v1/sales/cash", "/pay-cash", "/movements", "/api/v1/drawer/open", "runMoneyOperation",
                      "/api/v1/auth/pin-login", "/api/v1/tables"):
        assert forbidden not in office_js, forbidden
    imports = [l for l in office_js.splitlines() if l.startswith("import ")]
    # Only individually approved, realm-neutral presentation helpers may cross app paths.
    shared = ("'../one/format.mjs'", "'../one/dates.mjs'", "'../one/closing-report.mjs'", "'../one/press.mjs'",
              "'../ui-shared/safe-draft.mjs'", "'../ui-shared/allergen-words.mjs'", "'../ui-shared/pictures.mjs'", "'../ui-shared/menu-tones.mjs'")
    assert all("'./" in l or any(s in l for s in shared) for l in imports), imports
    people_js = "\n".join(p.read_text(encoding="utf-8") for p in (STATIC_ONE.parent / "people").glob("*.mjs"))
    people_imports = [l for l in people_js.splitlines() if l.startswith("import ")]
    assert all("'./" in l or "'../ui-shared/safe-draft.mjs'" in l or "'../ui-shared/dates.mjs'" in l for l in people_imports), people_imports
    # The neutral helpers are a DOM-only, memory-only presentation guard and the one way to write a day and a time.
    # They may not import an application, invoke API/network code or persist credentials.
    neutral = STATIC_ONE.parent / "shared"
    assert {p.name for p in neutral.iterdir() if p.is_file()} == {"safe-draft.mjs", "dates.mjs", "allergen-words.mjs", "pictures.mjs", "menu-tones.mjs"}
    helper = "\n".join((neutral / name).read_text(encoding="utf-8") for name in ("safe-draft.mjs", "dates.mjs", "allergen-words.mjs", "pictures.mjs", "menu-tones.mjs"))
    assert not re.search(r"\b(import|fetch|XMLHttpRequest|WebSocket|EventSource|sendBeacon|localStorage|sessionStorage|indexedDB|document\s*\.\s*cookie|eval)\b", helper)
    assert "/api/" not in helper and "Authorization" not in helper
    assert "ui-shared/safe-draft.mjs" not in till_js


def test_office_and_pos_urls(client):
    assert client.get("/office/").status_code == 200
    assert "AXAR ONE — kontor" in client.get("/office/").text
    shared = client.get("/ui-shared/safe-draft.mjs")
    assert shared.status_code == 200 and "export async function safeWrite" in shared.text
    assert shared.headers.get("cache-control") == "no-store"
    assert client.get("/ui-shared/people.mjs").status_code == 404
    r = client.get("/pos/", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/one/"


def test_browser_tests_reach_the_parts_of_a_people_view_as_a_person_does():
    """These buttons stand inside a view, so a test opens the view first: ``people_views.go`` (seven SAFE tests did not)."""
    short_cut = re.compile(r"""click\(["']#people-nav-(portal|contracts|shared|clock)""")
    tests = Path(__file__).parents[1] / "tests_e2e"
    assert [f.name for f in tests.glob("*.py") if short_cut.search(f.read_text(encoding="utf-8"))] == []
