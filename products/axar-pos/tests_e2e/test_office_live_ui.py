"""What is done at the till or by another person reaches an office view that is already open (both signed in for real)."""
import re
import time

import httpx
import pytest
from playwright.sync_api import expect

from axar_pos import auth
from test_server_auth import OWNER_PW, add, auth_server, login, open_drawer, pay, till  # noqa: F401


@pytest.fixture
def office(browser, auth_server):  # noqa: F811
    ctx = browser.new_context(viewport={"width": 1366, "height": 650})
    page = ctx.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{auth_server.base}/office/")
    page.fill("#login-tenant", "demo")
    page.fill("#login-user", "owner")
    page.fill("#login-password", OWNER_PW)
    page.fill("#login-totp", auth.totp_at(auth_server.env["_TOTP"], int(time.time()) // 30 + 1))
    page.click("#login-submit")
    expect(page.locator("#today-figures")).to_be_visible()
    yield page
    assert errors == [], errors
    ctx.close()


def sell(page):
    add(page, "Kohv")
    pay(page, "5,00")
    expect(page.locator("#change-due")).to_have_text("Tagasi 2,50 €")
    page.keyboard.press("Escape")


def test_a_sale_and_a_clock_press_reach_the_office_by_themselves(office, till):  # noqa: F811
    news = office.locator("#office-news")
    count = office.locator('#today-figures [data-fig="count"] dd')
    expect(count).to_have_text("0")
    office.locator("#today-refresh").focus()
    login(till, "Kati", "4829")
    open_drawer(till)
    sell(till)
    expect(count).to_have_text("1", timeout=15000)
    expect(office.locator("#today-refresh")).to_be_focused()                 # the keyboard stays where it was
    expect(news).to_be_hidden()

    office.click("#office-tab-sales")
    office.click("#sales-by-hour")
    total = office.locator('#sales-totals [data-fig="count"] dd')
    expect(total).to_have_text("1")
    sell(till)
    expect(total).to_have_text("2", timeout=15000)
    expect(office.locator("#sales-by-hour")).to_have_attribute("aria-pressed", "true")
    expect(office.locator("#sales-place")).to_have_count(0)

    office.click("#office-tab-shifts")
    expect(office.locator("#office-body")).to_contain_text("2")
    sell(till)
    expect(news).to_be_visible(timeout=15000)
    news.click()
    expect(news).to_be_hidden()
    office.click("#office-tab-people-costs")
    expect(office.locator("#people-week")).to_be_visible()
    till.click('[data-mode="manager"]')
    till.click("#clock-start")
    expect(news).to_be_visible(timeout=15000)


def test_what_is_being_typed_is_never_taken_away(office, auth_server):  # noqa: F811
    """Another person changes a product. Nothing moves until the button is pressed, and that asks before it throws away."""
    news = office.locator("#office-news")
    h = auth_server.owner_headers
    office.click("#office-tab-catalog")
    office.click("#cat-to-new")
    box = office.locator("#cat-new input[type=text], #cat-new input:not([type])").first
    box.fill("Pooleli toode")
    group = httpx.post(f"{auth_server.base}/api/v1/catalog/groups", headers=h, json={"name": "Teise inimese rühm"})
    assert group.status_code == 201, group.text
    expect(news).to_be_visible(timeout=15000)
    expect(box).to_have_value("Pooleli toode")
    news.click()
    expect(news).to_have_text(re.compile("Sisestus kaob"))
    expect(box).to_have_value("Pooleli toode")
    for size in ((1366, 650), (1024, 700), (390, 844)):                      # the news never moves the page
        office.set_viewport_size({"width": size[0], "height": size[1]})
        tall = "document.querySelector('.office-bar').offsetHeight"
        with_news = office.evaluate(tall)
        assert news.evaluate(f"n => {{ n.hidden = true; const h = {tall}; n.hidden = false; return h; }}") == with_news
        assert news.evaluate("n => { const r = n.getBoundingClientRect(); return n.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)); }")
        assert office.evaluate("document.documentElement.scrollWidth <= innerWidth")
    office.set_viewport_size({"width": 1366, "height": 650})
    news.click()
    expect(news).to_be_hidden()
    expect(office.locator("#office-body")).to_contain_text("Teise inimese rühm")


def test_what_this_person_saves_is_not_news_to_them(office, auth_server):  # noqa: F811
    office.click("#office-tab-catalog")
    office.locator("#group-new > summary").click()
    office.locator("#group-new input").first.fill("Minu enda rühm")
    office.locator("#group-new button.primary-btn, #group-new button.secondary-btn").first.click()
    expect(office.locator("#cat-tree")).to_contain_text("Minu enda rühm")
    office.wait_for_timeout(2500)                                             # the feed is read once a second
    expect(office.locator("#office-news")).to_be_hidden()
    r = httpx.post(f"{auth_server.base}/api/v1/catalog/groups", headers=auth_server.owner_headers, json={"name": "Teise oma"})
    assert r.status_code == 201, r.text
    expect(office.locator("#office-news")).to_be_visible(timeout=15000)       # and the feed was alive all the time
