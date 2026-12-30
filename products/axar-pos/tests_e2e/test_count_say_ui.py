"""Counting the shelves by writing or saying it (T9): the box shows at once what was understood, one press puts it into
the count, and what is not clear waits for the person. On the shelf: Limonaad (a case is 6), Jahu, Meresool."""

import os

import pytest
from playwright.sync_api import expect
from test_easy_count_ui import SAVED, call, counted, page, shelf  # noqa: F401  (fixtures)

SHOTS = os.environ.get("SHOTS")
LINES = "**/api/v1/inventory/counts/*/lines*"


def say(p, text):
    if not p.locator("#cnt-say").get_attribute("open") and not p.locator("#cnt-say-text").is_visible():
        p.locator("#cnt-say > summary").click()
    p.fill("#cnt-say-text", text)


def heard(p, words):
    return p.locator(".cnt-heard li", has_text=words)


def test_a_whole_shelf_in_one_breath(shelf):  # noqa: F811
    p = shelf
    say(p, "limonaad kolm kasti viis jahu üheksa koma viis kilo")
    expect(heard(p, "limonaad")).to_contain_text("Limonaad: 23 tk")
    expect(heard(p, "jahu")).to_contain_text("Jahu: 9,5 kg")
    assert counted(p, p.lemon) is None                                     # shown only: nothing is counted before the press
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if SHOTS:
        p.screenshot(path=f"{SHOTS}/count_say_{p.viewport_size['width']}.png")
    p.click("#cnt-say-go")
    expect(p.locator("#cnt-say-done")).to_have_text("2 kaupa kantud loendusse.")
    expect(p.locator("#cnt-say-text")).to_have_value("")
    expect(p.locator("#cnt-saved")).to_have_text(SAVED)
    assert (counted(p, p.lemon), counted(p, p.flour)) == (23_000_000, 9_500_000)
    expect(p.locator('tr[data-item="LIMPS"] .cnt-qty')).to_have_value("23")
    p.click("#cnt-check")
    expect(p.locator("#cnt-review")).to_contain_text("Loetud 2 kaupa")


def test_what_is_not_clear_waits_and_the_clear_goes_in(shelf):  # noqa: F811
    p = shelf
    say(p, "jahu 3 kasti, riiul 2, limonaad 0, limonaad")
    expect(heard(p, "jahu")).to_contain_text("Jahu. Seda ühikut või pakendit sel kaubal ei ole. Sobib: kg.")
    expect(heard(p, "riiul")).to_contain_text("Sellist kaupa ei leidnud")
    expect(p.locator("#cnt-say-go")).to_be_hidden()
    if SHOTS:
        p.screenshot(path=f"{SHOTS}/count_say_waits_{p.viewport_size['width']}.png")
    heard(p, "limonaad 0").get_by_label("jah, seda ei ole").check()
    expect(p.locator("#cnt-say-go")).to_have_text("Kanna loendusse (1)")
    p.click("#cnt-say-go")
    expect(p.locator("#cnt-say-text")).to_have_value("jahu 3 kasti\nriiul 2\nlimonaad")
    expect(p.locator("#cnt-saved")).to_have_text(SAVED)
    assert (counted(p, p.lemon), counted(p, p.flour)) == (0, None)


def test_goods_counted_already_are_not_overwritten_silently(shelf):  # noqa: F811
    p = shelf
    p.locator('tr[data-item="LIMPS"] .cnt-qty').fill("5")
    p.keyboard.press("Tab")
    expect(p.locator("#cnt-saved")).to_have_text(SAVED)
    say(p, "limonaad 3, limonaad 4")                                        # two more shelves
    expect(heard(p, "limonaad 3")).to_contain_text("kokku 7 tk")
    expect(p.locator("#cnt-say-go")).to_be_hidden()
    p.get_by_label("Juba loetud: Limonaad").select_option(label="Liida: 12 tk")
    p.click("#cnt-say-go")
    expect(p.locator("#cnt-saved")).to_have_text(SAVED)
    expect(p.locator('tr[data-item="LIMPS"] .cnt-qty')).to_have_value("12")
    assert counted(p, p.lemon) == 12_000_000
    say(p, "limonaad 9")
    p.get_by_label("Juba loetud: Limonaad").select_option(label="Kirjuta asemele: 9 tk")
    p.locator("#cnt-say-go").dblclick()
    expect(p.locator("#cnt-saved")).to_have_text(SAVED)
    assert counted(p, p.lemon) == 9_000_000


def test_goods_the_book_does_not_know_here_are_found_too(shelf):  # noqa: F811
    p = shelf
    say(p, "meresoola 2")
    expect(heard(p, "meresoola")).to_contain_text("Meresool: 2 kg")
    p.click("#cnt-say-go")
    expect(p.locator("#cnt-saved")).to_have_text(SAVED)
    assert counted(p, p.salt) == 2_000_000


def test_without_the_connection_the_amounts_wait_like_typed_ones(shelf):  # noqa: F811
    p = shelf
    p.route(LINES, lambda route: route.abort())
    say(p, "jahu 9, limonaad 24")
    p.click("#cnt-say-go")
    expect(p.locator("#cnt-saved")).to_contain_text("2 kaupa ootab")
    p.unroute(LINES)
    expect(p.locator("#cnt-saved")).to_have_text(SAVED, timeout=10_000)
    assert (counted(p, p.lemon), counted(p, p.flour)) == (24_000_000, 9_000_000)


def test_the_words_stay_while_the_view_changes(shelf):  # noqa: F811
    p = shelf
    say(p, "jahu 8")
    p.locator("#cnt-blind").click()
    expect(p.locator("#cnt-say-text")).to_have_value("jahu 8")
    p.click("#cnt-say-go")
    expect(p.locator("#cnt-saved")).to_have_text(SAVED)
    assert counted(p, p.flour) == 8_000_000
