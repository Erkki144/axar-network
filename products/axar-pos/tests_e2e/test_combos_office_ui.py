"""Combos (owner 30.12, docs/KOMPLEKTID_K6.md) in the office. Who: the owner or a manager, at a laptop or with a phone.
Ordinary work: a name, a price, two products; another person approves; the till sells. The office of the demo is one
person („kassa1“); the other one speaks to the server. Päevasupp 5,90, Kohv 2,50, Võileib 4,99, Mineraalvesi 1,80."""

import os

import httpx
import pytest
from playwright.sync_api import expect
from test_combos_ui import make
from test_extras_ui import dish, fits, second

SHOTS = os.environ.get("SHOTS")


def shot(p, name):
    if SHOTS:
        p.screenshot(path=f"{SHOTS}/{name}.png", full_page=True)


def opened(p, srv):
    p.goto(f"{srv.base}/office/")
    p.wait_for_selector("#office-menu [aria-current]", state="attached")
    p.evaluate("document.querySelector('#office-tab-combos').click()")
    expect(p.locator("#combo-form")).to_be_visible()


def take(p, no, words, name):
    p.fill(f"#combo-find-{no}", words)
    p.locator("#combo-parts fieldset").nth(no).locator(".combo-found button", has_text=name).click()


def fill(p, name="Lõuna", price="7,20"):
    p.fill("#combo-name", name)
    p.fill("#combo-price", price)
    take(p, 0, "supp", "Päevasupp")
    take(p, 1, "koh", "Kohv")


def waiting(p, name):
    return p.locator(f"#combo-pending [data-waits='{name}']")


def rows(srv):
    return second(srv, "GET", "/api/v1/catalog/combos")


def at_till(srv):
    return {c["name"]: c["price_cents"] for c in srv.api("/api/v1/combos")}


@pytest.mark.parametrize("size", [(390, 844), (1366, 650)])
def test_a_combo_is_put_together_another_person_approves_and_the_till_sells_it(browser, server, size):
    p = browser.new_page(viewport={"width": size[0], "height": size[1]})
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    opened(p, server)
    expect(p.locator("#combo-sum")).to_contain_text("Vali igale osale toode")
    p.fill("#combo-name", "Lõuna")
    p.fill("#combo-price", "7,20")
    take(p, 0, "supp", "Päevasupp")
    expect(p.locator("#combo-find-1")).to_be_focused()                      # the hand goes on with the next part
    p.fill("#combo-find-1", "koh")
    p.press("#combo-find-1", "Enter")                                       # the first hit
    expect(p.locator("#combo-sum")).to_have_text("Eraldi 8,40 €. Klient võidab 1,20 €.")
    take(p, 1, "vesi", "Mineraalvesi")                                      # a choice: 5,90 + 1,80 = 7,70
    expect(p.locator("#combo-sum")).to_have_text("Eraldi 7,70 € kuni 8,40 €. Klient võidab 0,50 € kuni 1,20 €.")
    p.fill("#combo-part-1", "Jook")
    fits(p)
    shot(p, f"form{size[0]}")
    p.click("#combo-save")
    expect(p.locator("#combos > [role=status]").first).to_contain_text("ootab teise inimese kinnitust")
    mine = waiting(p, "Lõuna")
    expect(mine).to_contain_text("Päevasupp + Kohv või Mineraalvesi")
    expect(mine).to_contain_text("esitas sina")
    expect(mine.get_by_role("button", name="Kinnita")).to_have_count(0)
    assert at_till(server) == {}                                            # nothing is sold before the other person
    [c] = rows(server)
    assert c["waits"]["parts"][1] == {"name": "Jook", "products": [dish(server, "Kohv")["id"], dish(server, "Mineraalvesi 0,5 l")["id"]]}
    second(server, "POST", f"/api/v1/catalog/combos/versions/{c['waits']['id']}/approve", {})
    assert at_till(server) == {"Lõuna": 720}
    p.get_by_role("button", name="Uued andmed · Värskenda").click(timeout=15000)      # told without a reload; nothing moves by itself
    expect(p.locator("#combo-list [data-combo='Lõuna']")).to_contain_text("7,20 €")
    fits(p)
    shot(p, f"list{size[0]}")
    assert not errors


def test_somebody_elses_proposal_is_approved_or_turned_down_here(browser, server, laptop):
    p = laptop
    ids = [dish(server, x)["id"] for x in ("Päevasupp", "Kohv")]
    for name in ("Üks", "Teine"):
        second(server, "POST", "/api/v1/catalog/combos", {"name": name, "price_cents": 700, "days": 31, "parts": [{"products": [i]} for i in ids]})
    opened(p, server)
    expect(waiting(p, "Üks")).to_contain_text("E T K N R")
    shot(p, "waits")
    waiting(p, "Üks").get_by_role("button", name="Kinnita").click()
    expect(p.locator("#combo-list [data-combo='Üks']")).to_be_visible()
    waiting(p, "Teine").get_by_role("button", name="Lükka tagasi").click()
    expect(p.locator("#combo-pending")).to_have_count(0)
    assert [(c["now"] and c["now"]["name"], c["waits"]) for c in rows(server) if c["now"] or c["waits"]] == [("Üks", None)]


def test_a_change_waits_and_the_till_goes_on_as_before_and_the_own_one_is_taken_back(server, laptop):
    make(server, "Lõuna", 720, ("", ["Päevasupp"]), ("Jook", ["Kohv", "Mineraalvesi 0,5 l"]))
    p = laptop
    opened(p, server)
    p.locator("#combo-list").get_by_role("button", name="Lõuna").click()
    expect(p.locator("#combo-name")).to_have_value("Lõuna")
    expect(p.locator("#combo-price")).to_have_value("7,20")
    expect(p.locator("#combo-part-1")).to_have_value("Jook")
    expect(p.locator("#combo-place")).to_be_disabled()
    p.fill("#combo-price", "6,90")
    p.click("#combo-save")
    expect(waiting(p, "Lõuna")).to_contain_text("praegu 7,20 €")
    assert at_till(server) == {"Lõuna": 720}
    p.locator("#combo-list").get_by_role("button", name="Lõuna").click()    # goes on with the own waiting change
    expect(p.locator("#combo-price")).to_have_value("6,90")
    p.click("#combo-cancel")
    waiting(p, "Lõuna").get_by_role("button", name="Võta tagasi").click()
    expect(p.locator("#combo-pending")).to_have_count(0)
    assert at_till(server) == {"Lõuna": 720}
    p.locator("#combo-list").get_by_role("button", name="Võta müügilt").click()
    expect(p.locator("#combo-list")).to_contain_text("pole müügil")
    assert at_till(server) == {}
    p.locator("#combo-list").get_by_role("button", name="Pane müüki").click()
    expect(p.locator("#combo-list")).not_to_contain_text("pole müügil")
    assert at_till(server) == {"Lõuna": 720}


def test_what_is_missing_or_refused_is_said_in_estonian_and_nothing_typed_is_lost(server, laptop):
    p = laptop
    opened(p, server)
    msg = p.locator("#combo-msg")
    p.click("#combo-save")
    expect(msg).to_contain_text("Kirjuta komplekti nimi")
    expect(p.locator("#combo-name")).to_be_focused()
    p.fill("#combo-name", "Lõuna")
    p.click("#combo-save")
    expect(msg).to_contain_text("Kirjuta komplekti hind")
    p.fill("#combo-price", "9")
    take(p, 0, "supp", "Päevasupp")
    p.click("#combo-save")
    expect(msg).to_contain_text("Vali 2. osale toode")
    take(p, 1, "koh", "Kohv")
    expect(p.locator("#combo-sum")).to_contain_text("kallim kui osad eraldi")
    p.click("#combo-save")
    expect(msg).to_contain_text("osad maksavad eraldi vähem kui komplekt")
    p.fill("#combo-price", "7,20")
    for day in p.locator(".combo-days button").all():
        day.click()
    p.click("#combo-save")
    expect(msg).to_contain_text("vähemalt üks müügipäev")
    p.get_by_role("button", name="reede").click()
    soup = second(server, "GET", f"/api/v1/catalog/products/{dish(server, 'Päevasupp')['id']}")       # meanwhile somebody forbids it
    second(server, "PUT", f"/api/v1/catalog/products/{soup['id']}", {"version": soup["version"], "discount_max_pct": 0})
    p.click("#combo-save")
    expect(msg).to_contain_text("Päevasupp ei luba soodustust")
    expect(p.locator("#combo-price")).to_have_value("7,20")
    assert rows(server) == []


def test_only_what_fits_a_combo_is_offered_and_a_part_comes_and_goes(server, laptop):
    soup = second(server, "GET", f"/api/v1/catalog/products/{dish(server, 'Päevasupp')['id']}")
    second(server, "PUT", f"/api/v1/catalog/products/{soup['id']}", {"version": soup["version"], "discount_max_pct": 0})
    p = laptop
    opened(p, server)
    p.fill("#combo-find-0", "päevasupp")
    expect(p.locator(".combo-found").first).to_contain_text("Ei leidnud")
    take(p, 0, "võil", "Võileib")
    p.click("#combo-more")
    expect(p.locator("#combo-parts fieldset")).to_have_count(3)
    expect(p.locator("#combo-find-2")).to_be_focused()
    p.locator("#combo-parts fieldset").nth(2).get_by_role("button", name="Eemalda osa").click()
    expect(p.locator("#combo-parts fieldset")).to_have_count(2)
    p.get_by_role("button", name="Eemalda: Võileib").click()
    expect(p.locator("#combo-sum")).to_contain_text("Vali igale osale toode")


def test_a_double_press_sends_one_proposal(server, laptop):
    p = laptop
    opened(p, server)
    fill(p)
    p.evaluate("const b = document.querySelector('#combo-save'); b.click(); b.click();")
    expect(waiting(p, "Lõuna")).to_have_count(1)
    assert len(rows(server)) == 1


def test_the_same_name_twice_is_refused(server, laptop):
    make(server, "Lõuna", 720, ("", ["Päevasupp"]), ("", ["Kohv"]))
    p = laptop
    opened(p, server)
    fill(p)
    p.click("#combo-save")
    expect(p.locator("#combo-msg")).to_contain_text("Komplekt „Lõuna“ on juba olemas")
    assert httpx.get(f"{server.base}/api/v1/combos", headers={"X-Tenant-ID": "demo", "X-Cashier-ID": "kassa1"}).status_code == 200
