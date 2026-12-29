"""A menu refresh (the office renamed a product or added one: the tiles are built anew) must not wipe
what the cashier is typing in the product search."""

from playwright.sync_api import expect

from test_cashier_ui import open_drawer, wait_quote

# Hold back every menu read after the two of the page load until the test lets it go; by then a product has another name
# (the same menu again leaves everything standing, test_menu_stays_current_ui.py).
HOLD = """(() => { const f = window.fetch; let n = 0; window.held = 0;
  const gate = new Promise((r) => { window.release = r; });
  window.fetch = async (u, o) => { const r = await f(u, o);
    if (String(u).includes('/api/v1/products?') && ++n >= 3) { window.held++; await gate;
      return Response.json((await r.json()).map((p) => (p.name === 'Kohv' ? { ...p, name: 'Kohv uus' } : p))); } return r; }; })()"""


def test_menu_refresh_keeps_the_typed_search_its_focus_and_caret(browser, server):
    ctx = browser.new_context(viewport={"width": 390, "height": 844})
    page = ctx.new_page()
    page.add_init_script(HOLD)
    page.goto(f"{server.base}/one/")
    page.wait_for_selector("#product-grid .product")
    open_drawer(page)
    expect(page.locator("#modal")).to_be_hidden()
    page.wait_for_function("window.held > 0")            # a refresh is on its way
    search = page.locator("#product-search")
    search.fill("RAMAT")
    search.evaluate("(i) => { i.dataset.before = '1'; i.setSelectionRange(2, 2); }")
    page.evaluate("window.release()")
    expect(page.locator("#product-search[data-before]")).to_have_count(0)     # the menu was redrawn
    expect(search).to_have_value("RAMAT")
    expect(search).to_be_focused()
    page.keyboard.type("A")                              # typing goes on where it was
    expect(search).to_have_value("RAAMAT")
    expect(page.locator("#product-grid .product:visible")).to_have_count(1)
    page.keyboard.press("Enter")
    wait_quote(page)
    expect(page.locator("#mini-total")).to_have_text("15,99 €")
    ctx.close()


def test_changing_the_view_still_starts_with_an_empty_search(phone):
    phone.fill("#product-search", "Koh")
    phone.click('[data-mode="tables"]')
    phone.click('[data-mode="express"]')
    expect(phone.locator("#product-search")).to_have_value("")
