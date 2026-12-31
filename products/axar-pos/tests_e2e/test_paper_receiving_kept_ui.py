"""A paper that is being received waits while its user looks elsewhere: the file, the words and the rows. Synthetic papers only."""
import time

import httpx
import pytest
from playwright.sync_api import expect

from axar_pos import auth
from test_ai_intelligence_ui import _seed_stock
from test_server_auth import OWNER_PW, auth_server  # noqa: F401


def signs_in(p, srv, name="owner", word=OWNER_PW, code=None):
    for f, v in (("tenant", "demo"), ("user", name), ("password", word), ("totp", code or auth.totp_at(srv.env["_TOTP"], int(time.time()) // 30 + 1))):
        p.fill(f"#login-{f}", v)
    p.click("#login-submit")
    expect(p.locator("#office-logout")).to_be_visible()


def view(p, tab):
    p.evaluate("t => document.querySelector(`#office-tab-${t}`).click()", tab)


@pytest.fixture
def paper(browser, auth_server):  # noqa: F811
    auth_server.wh = _seed_stock(auth_server)
    ctx = browser.new_context(viewport={"width": 1366, "height": 768})
    p = ctx.new_page()
    p.wrong = []
    p.on("pageerror", lambda e: p.wrong.append(str(e)))
    p.route("**/ocr-local/manifest.json", lambda r: r.fulfill(status=404, body="not installed"))
    p.goto(f"{auth_server.base}/office/")
    signs_in(p, auth_server)
    note = ctx.new_page()
    note.set_viewport_size({"width": 400, "height": 200})
    note.set_content("<h2>SAATELEHT · NÄIDIS</h2>")
    p.raw = note.screenshot()
    note.close()
    view(p, "intelligence")
    p.locator("#ai-source-review > summary").click()
    expect(p.locator("#source-file")).to_be_enabled()
    yield p
    assert p.wrong == [], p.wrong
    ctx.close()


def fill(p, srv):
    p.locator("#source-file").set_input_files({"name": "naidis.png", "mimeType": "image/png", "buffer": p.raw})
    expect(p.locator("#source-image-preview")).to_be_visible()
    p.select_option("#source-warehouse", str(srv.wh))
    for at, text in {"#source-no": "OOTAB-1", "#source-date": "2026-03-10", "#source-net": "50,00", "#source-freight": "0,00",
                     "#source-raw-1": "Näidiskartul 10 kg 50,00 24%", "#source-name-1": "Näidiskartul", "#source-qty-1": "10",
                     "#source-value-1": "50,00", "#source-vat-1": "24"}.items():
        p.fill(at, text)
    p.select_option("#source-unit-1", "kg")


def to_the_last_press(p):
    p.click("#source-preview")
    expect(p.locator("#source-message")).to_contain_text("Summad kontrollitud")
    p.click("#source-find-1")
    p.select_option("#source-item-1", label="Näidiskartul · AI-POT · kg")
    p.check("#source-row-confirm-1")
    p.select_option("#source-recover-1", "yes")
    p.click("#source-prepare")
    expect(p.locator("#source-selection")).to_contain_text("10 kg")
    p.check("#source-confirm")


def test_a_new_supplier_is_added_in_the_middle_of_a_paper(paper, auth_server):  # noqa: F811
    p = paper
    fill(p, auth_server)
    view(p, "today")
    expect(p.locator("#today-figures")).to_be_visible()
    r = httpx.post(auth_server.base + "/api/v1/inventory/suppliers", headers=auth_server.owner_headers, json={"code": "UUS", "name": "Uus tarnija"})
    assert r.status_code == 201, r.text
    view(p, "intelligence")
    expect(p.locator("#ai-source-review .inv-kept")).to_contain_text("Sinu pooleli töö on alles")
    expect(p.locator("#source-image-preview")).to_be_visible()                      # the picture stands too, without choosing it again
    expect(p.locator("#source-no")).to_have_value("OOTAB-1")
    expect(p.locator("#source-warehouse")).to_have_value(str(auth_server.wh))
    p.select_option("#source-supplier", label="Uus tarnija · UUS")                  # read again on the way back
    to_the_last_press(p)
    view(p, "today")
    view(p, "intelligence")
    expect(p.locator("#source-save")).to_be_enabled()                               # also what was checked already
    with p.expect_response(lambda r: r.url.endswith("/receiving/archive")) as saved:
        p.click("#source-save")
    assert saved.value.status in (200, 201)
    expect(p.locator("#source-message")).to_contain_text("Originaal salvestatud")
    view(p, "today")
    view(p, "intelligence")
    expect(p.locator("#ai-source-review .inv-kept")).to_have_count(0)               # stored: the next paper begins empty
    expect(p.locator("#source-no")).to_have_value("")


def test_an_answer_that_comes_while_looking_elsewhere_is_told_on_the_way_back(paper, auth_server):  # noqa: F811
    p = paper
    fill(p, auth_server)
    p.select_option("#source-supplier", label="Näidistarnija · AI-SUP")
    to_the_last_press(p)
    p.evaluate("""() => { const f = window.fetch; window.fetch = async (...x) => { const r = await f(...x);
        if (String(x[0]).includes('/receiving/archive')) await new Promise((k) => { window.letGo = k; }); return r; }; }""")
    p.click("#source-save")
    p.wait_for_function("Boolean(window.letGo)")
    view(p, "today")
    expect(p.locator("#today-figures")).to_be_visible()
    p.evaluate("window.letGo()")
    p.wait_for_timeout(300)
    view(p, "intelligence")
    expect(p.locator("#source-message")).to_contain_text("Originaal salvestatud")
    expect(p.locator("#ai-source-review .inv-kept")).to_have_count(0)
    expect(p.locator("#source-file")).to_be_enabled()                               # not locked for ever


def test_starting_again_and_the_next_person_begin_empty(paper, auth_server):  # noqa: F811
    p, b, h = paper, auth_server.base, auth_server.owner_headers
    fill(p, auth_server)
    view(p, "today")
    view(p, "intelligence")
    p.locator("#ai-source-review .inv-kept button").click()
    expect(p.locator("#source-no")).to_have_value("")
    p.locator("#ai-source-review > summary").click()
    expect(p.locator("#source-file")).to_be_enabled()
    fill(p, auth_server)
    who = httpx.post(f"{b}/api/v1/admin/staff", headers=h, json={"display_name": "Kaasomanik", "roles": [{"role": "owner"}]}).json()["id"]
    word = "salasona-1234-abcd"
    secret = httpx.put(f"{b}/api/v1/admin/staff/{who}/credentials", headers=h, json={"login": "kaas", "password": word}).json()["totp_secret"]
    p.click("#office-logout")
    expect(p.locator("#office-login-form")).to_be_visible()
    signs_in(p, auth_server, "kaas", word, auth.totp_at(secret, int(time.time()) // 30))
    view(p, "intelligence")
    expect(p.locator("#ai-status, .ai-status")).not_to_contain_text("Kontrollin")
    expect(p.locator("#source-no")).to_have_value("")
    expect(p.locator("#ai-source-review .inv-kept")).to_have_count(0)
    expect(p.locator("#source-image-preview")).to_have_count(0)
