"""Paper (owner 29.12: what needs printing in the office must be printable): one document alone, a part of a list named as a part."""
import pytest
from playwright.sync_api import expect
from test_inventory_ui import page  # noqa: F401

def on_paper(p, look):
    p.set_viewport_size({"width": 720, "height": 1000})         # about the width of A4 between its margins
    p.evaluate("dispatchEvent(new Event('beforeprint'))")      # the browser says it before the paper's look applies
    p.emulate_media(media="print")
    out = p.evaluate(look)
    p.evaluate("dispatchEvent(new Event('afterprint'))")
    p.emulate_media(media="screen")
    p.set_viewport_size({"width": 1366, "height": 768})
    return out


def test_a_searched_list_and_a_closed_group_say_that_they_are_a_part(page):  # noqa: F811
    page.goto(page.srv.base + "/office/#kontor/catalog")
    page.fill("#cat-search", "Kohv")
    expect(page.locator(".cat-open", has_text="Latte")).to_have_count(0)
    head = "() => document.querySelector('.print-head').innerText"
    assert "Otsing: Kohv" in on_paper(page, head)
    page.fill("#cat-search", "")
    expect(page.locator(".cat-open", has_text="Latte")).to_have_count(1)
    assert "Otsing" not in on_paper(page, head) and "Valik" not in on_paper(page, head)
    page.locator(".list-group-name", has_text="Kohv").click()
    assert "Valik: " in on_paper(page, head)


@pytest.mark.parametrize("key", ["paper", "ctrl+p"])
def test_an_offer_prints_alone_whichever_way_it_is_asked(page, key):  # noqa: F811
    from test_catering_offer_ui import two_events
    two_events(page)
    page.fill("#offer-client-name", "Näidis OÜ")
    page.click("#offer-save")
    page.wait_for_selector("#offer-sheet")
    page.evaluate("""() => { window.print = () => { dispatchEvent(new Event('beforeprint'));
        window.title = document.title; window.left = [...document.querySelectorAll('.print-skip')].length; }; }""")
    page.emulate_media(media="print")
    if key == "paper":
        page.evaluate("document.querySelector('#catering-offer-print').click()")
    else:
        page.evaluate("window.print()")
    assert page.evaluate("window.title").startswith("Pakkumine P") and page.evaluate("window.left") > 0
    expect(page.locator("#offer-sheet")).to_be_visible()
    for gone in (".office-bar", "#offer-history", "#catering-offer-print", ".print-head"):
        expect(page.locator(gone)).to_be_hidden() if page.locator(gone).count() else None
    page.evaluate("dispatchEvent(new Event('afterprint'))")
    page.emulate_media(media="screen")
    expect(page.locator("#catering-offer-print")).to_be_visible()
