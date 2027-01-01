"""The dish's photo on its button at the till (owner 31.12: "arenda ja seda seksikalt").

A sale never waits for a picture, nothing moves under the finger when one arrives, and without one the button is as before.
"""

from __future__ import annotations

import base64

import httpx
import pytest
from playwright.sync_api import expect

from conftest import HEADERS
from test_cashier_ui import add, open_drawer, wait_quote

I = "/api/v1/inventory"
MGR = {**HEADERS, "X-Role": "manager"}
# a white plate on dark wood, and a photo that is nothing but white: the hardest one to write on
PAINT = """async (white) => { const { shrink } = await import('/ui-shared/pictures.mjs');
  const c = document.createElement('canvas'); c.width = 900; c.height = 600; const g = c.getContext('2d');
  g.fillStyle = white ? '#ffffff' : '#5b3a26'; g.fillRect(0, 0, 900, 600);
  if (!white) for (const [r, f] of [[250, '#f4efe6'], [190, '#d8662b'], [60, '#f3c46a']]) { g.fillStyle = f; g.beginPath(); g.arc(450, 270, r, 0, 7); g.fill(); }
  return shrink(await new Promise((done) => c.toBlob(done, 'image/png'))); }"""


def give(p, server, name, white=False):
    """The office gives the dish a photo."""
    pid = next(x["id"] for x in httpx.get(f"{server.base}/api/v1/products", headers=HEADERS).json() if x["name"] == name)
    r = httpx.post(f"{server.base}{I}/dish-pictures", headers=MGR, json={"product_id": pid, **p.evaluate(PAINT, white)})
    assert r.status_code == 201, r.text
    return pid, r.json()["pictures"][0]


def tile(p, name):
    return p.locator("#product-grid .product", has=p.locator(".product-name", has_text=name)).first


def worst_contrast(p, button):
    """The contrast of white words with what is really drawn behind them (the words taken away), at its worst pixel."""
    button.evaluate("b => b.querySelectorAll('.product-name, .product-price').forEach(n => { n.style.color = 'transparent'; })")
    seen = base64.b64encode(button.screenshot(animations="disabled")).decode()
    out = button.evaluate("""async (b, png) => {
      const bytes = Uint8Array.from(atob(png), (x) => x.charCodeAt(0)), m = await createImageBitmap(new Blob([bytes], { type: 'image/png' }));
      const c = document.createElement('canvas'); c.width = m.width; c.height = m.height; const g = c.getContext('2d'); g.drawImage(m, 0, 0);
      const r = b.getBoundingClientRect(), k = m.width / r.width, lin = (v) => { v /= 255; return v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; };
      let worst = 99;
      for (const n of b.querySelectorAll('.product-name, .product-price')) {
        const x = n.getBoundingClientRect(), z = getComputedStyle(n), [top, side, foot] = ['paddingTop', 'paddingLeft', 'paddingBottom'].map((y) => parseFloat(z[y]));
        const d = g.getImageData((x.x - r.x + side) * k, (x.y - r.y + top) * k, (x.width - 2 * side) * k, (x.height - top - foot) * k).data;
        for (let i = 0; i < d.length; i += 4) worst = Math.min(worst, 1.05 / (.2126 * lin(d[i]) + .7152 * lin(d[i + 1]) + .0722 * lin(d[i + 2]) + .05));
        n.style.color = '';
      }
      return worst; }""", seen)
    return out


@pytest.mark.parametrize("view", ["phone", "tablet", "laptop"])
def test_a_photo_given_in_the_office_comes_onto_the_open_till(view, request, server):
    p = request.getfixturevalue(view)
    open_drawer(p)
    add(p, "Kohv")
    soup, water = tile(p, "Päevasupp"), tile(p, "Mineraalvesi")
    before = water.bounding_box()["height"]
    give(p, server, "Päevasupp", white=True)                                      # the open till hears of it by itself
    expect(soup).to_have_class("product has-photo", timeout=15000)
    assert p.locator(".cart-row").count() >= 1                        # the basket stayed
    assert water.locator(".tile-photo").count() == 0 and water.bounding_box()["height"] >= before - 1
    # the words stand on the dark foot, inside the button, whole, and leave the photo itself in sight
    assert soup.evaluate("""b => { const r = b.getBoundingClientRect();
      return ['.product-name', '.product-price'].every(s => { const x = b.querySelector(s).getBoundingClientRect(); return x.top >= r.top + 24 && x.bottom <= r.bottom; }); }""")
    assert soup.locator(".product-name").evaluate("n => getComputedStyle(n).color") == "rgb(255, 255, 255)"
    assert worst_contrast(p, soup) >= 4.5                                          # on a photo that is nothing but white
    soup.click()
    wait_quote(p)
    assert p.evaluate("() => document.documentElement.scrollWidth <= document.documentElement.clientWidth")


def test_a_sale_does_not_wait_and_nothing_moves_when_the_photo_comes(tablet, server):
    p = tablet
    give(p, server, "Päevasupp")
    held = []
    p.route("**/api/v1/kitchen/pictures/**", lambda r: held.append(r))
    p.reload()
    p.wait_for_selector("#product-grid .product")
    open_drawer(p)
    soup = tile(p, "Päevasupp")
    was = soup.bounding_box()
    assert "has-photo" not in soup.get_attribute("class")
    soup.click()                                                                   # sells while its photo is still on the way
    wait_quote(p)
    p.wait_for_function("() => true")
    assert held, "the photo was not asked for"
    held[0].continue_()
    expect(soup).to_have_class("product has-photo")
    assert soup.bounding_box() == was


def test_without_the_photo_the_button_is_as_before_and_small_buttons_carry_none(tablet, server):
    p = tablet
    give(p, server, "Päevasupp")
    p.route("**/api/v1/kitchen/pictures/**", lambda r: r.fulfill(status=503, json={"detail": "x"}))
    with p.expect_response("**/api/v1/kitchen/pictures/**"):
        p.reload()
    soup = tile(p, "Päevasupp")
    expect(soup).to_be_visible()
    expect(soup.locator(".tile-photo")).to_have_count(0)
    assert soup.locator(".product-name").evaluate("n => getComputedStyle(n).color") != "rgb(255, 255, 255)"
    p.unroute("**/api/v1/kitchen/pictures/**")
    p.reload()
    expect(soup).to_have_class("product has-photo")
    for _ in range(3):
        if p.locator("#product-grid").get_attribute("data-size") == "small":
            break
        p.click("#tile-size")
    expect(p.locator("#product-grid")).to_have_attribute("data-size", "small")
    expect(soup.locator(".tile-photo")).to_be_hidden()
    assert soup.locator(".product-name").evaluate("n => getComputedStyle(n).color") != "rgb(255, 255, 255)"


def test_a_sold_out_dish_with_a_photo_says_so(tablet, server):
    p = tablet
    pid, _ = give(p, server, "Päevasupp")
    soup = tile(p, "Päevasupp")
    expect(soup).to_have_class("product has-photo", timeout=15000)
    p.click("#sold-out-mode")
    tile(p, "Päevasupp").click()
    p.click("#sold-out-mode")
    soup = tile(p, "Päevasupp")
    expect(soup).to_have_class("product has-photo sold-out")
    expect(soup.locator(".product-price")).to_contain_text("OTSAS")
    assert "grayscale" in soup.locator(".tile-photo").evaluate("c => getComputedStyle(c).filter")
