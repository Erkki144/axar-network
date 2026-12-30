"""An offer from the form to the client's answer: options, fees, terms, a lost answer, a change after yes, the kitchen's paper."""
import httpx
import pytest
from playwright.sync_api import expect
from test_catering_whole_job_ui import MGR, P, dish, new_event, start
from test_inventory_ui import page  # noqa:F401


def saved(page, version=1):
    page.click("#catering-draft-save")
    expect(page.locator("#catering-result")).to_contain_text(f"v{version} salvestatud")


def two_events(page):
    start(page)
    new_event(page, "Kase pidu", 80)
    dish(page, "Kohv", "drinks")
    dish(page, "Päevasupp", "main")
    saved(page)
    page.click("#catering-copy")
    page.fill("#catering-title", "Kase pidu suurem")
    page.fill("#catering-guests", "96")
    saved(page)
    page.click("#catering-offer-open")
    page.wait_for_selector("#offer-form")


def offers(page):
    with httpx.Client(base_url=page.srv.base, headers=MGR) as c:
        return {d["title"]: d["offer"] for d in c.get(P + "/catering/drafts").json()}


@pytest.mark.parametrize("w,h", [(1366, 768), (390, 844)], ids=["laptop", "phone"])
def test_an_offer_of_two_options_is_accepted_changed_and_cooked(page, w, h):
    page.set_viewport_size({"width": w, "height": h})
    two_events(page)
    page.fill("#offer-client-name", "Näidis OÜ")
    page.fill("#offer-starts", "18:00")
    page.locator("#offer-options input:not([disabled])").check()
    page.click("#offer-fee-add")
    page.keyboard.type("Teenindus")                            # the new row waits for its name
    page.click("#offer-save")
    expect(page.locator("#offer-msg")).to_contain_text("Teenindus: kontrolli summat")
    page.locator(".offer-fee input").nth(1).fill("297,60")
    page.fill("#offer-advance", "30")
    page.fill("#offer-terms", "Külaliste arvu saab muuta 3 päeva enne.")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    # The server saves it, the answer is lost: the second press makes no second offer.
    lost = []

    def lose(route):
        if route.request.method == "POST" and not lost:
            lost.append(route.fetch().status)
            return route.abort()
        route.continue_()
    page.route("**/catering/offers", lose)
    page.click("#offer-save")
    expect(page.locator("#offer-msg")).to_contain_text("topelt midagi ei teki")
    page.locator("#offer-save").dblclick()
    sheet = page.locator("#offer-sheet")
    expect(sheet).to_contain_text("-0001")
    assert lost == [201]
    for text in ("Näidis OÜ", "Variant A", "Variant B", "1104,00 €", "969,60 €", "331,20 €", "772,80 €", "3 päeva enne"):
        expect(sheet).to_contain_text(text)                    # 96 and 80 × 8,40 + 297,60; 30 % of 1104
    assert not [x for x in ("kulu", "marginaal", "laos", "tulemus") if x in sheet.inner_text().lower()]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    page.click("#offer-accept")
    page.click("#offer-mark-save")
    expect(page.locator(".offer-mark-form")).to_contain_text("Vali, millise variandi")
    page.select_option("#offer-mark-option", index=1)
    page.click("#offer-mark-save")
    expect(page.locator(".offer-mark-form")).to_contain_text("Kirjuta, kes kinnitas")
    page.fill("#offer-mark-person", "Mari Näidis")
    page.locator("#offer-mark-save").dblclick()
    expect(page.locator("#offer-state")).to_have_text("Klient kinnitas")
    expect(page.locator("[id^=offer-kitchen]")).to_have_count(1)                     # only what the client took is cooked

    page.click("[id^=offer-kitchen]")
    paper = page.locator("#kitchen-sheet")
    expect(paper).to_contain_text("Klient kinnitas")
    expect(paper).to_contain_text("KONTROLLIMATA")
    assert "€" not in paper.inner_text()
    page.click("#kitchen-back")

    page.click("#offer-change")
    expect(page.locator("#offer-client-name")).to_have_value("Näidis OÜ")
    expect(page.locator(".offer-fee input").nth(1)).to_have_value("297,60")
    page.fill("#offer-client-phone", "555 0101")
    page.click("#offer-save")
    expect(page.locator("#offer-msg")).to_contain_text("Kirjuta muutmise põhjus")
    page.fill("#offer-reason", "Lisandus telefon")
    page.click("#offer-save")
    expect(page.locator("#offer-state")).to_have_text("Saatmata")                    # a new version waits for a new answer
    page.click("#offer-history summary")
    page.click("#offer-version-1")
    expect(page.locator("#offer-state")).to_have_text("Klient kinnitas")
    expect(page.locator("#offer-change")).to_have_count(0)
    both = offers(page)
    assert {o["number"][-5:] for o in both.values()} == {"-0001"} and {o["revision"] for o in both.values()} == {2}


def test_a_changed_event_says_so_on_its_offer(page):
    two_events(page)
    page.fill("#offer-client-name", "Näidis OÜ")
    page.click("#offer-save")
    page.wait_for_selector("#offer-sheet")
    page.click("#catering-offer-back")
    expect(page.locator("#catering-guests")).to_have_value("96")          # loaded; until then the form is locked (inert),
    page.fill("#catering-guests", "100")                                  # which stops a person but not ``fill``
    saved(page, 2)
    page.click("#catering-offer-open")
    expect(page.locator("#catering-offer")).to_contain_text("Sündmust on pärast seda pakkumist muudetud")
    expect(page.locator("#offer-sheet")).to_contain_text("96 külalist")               # what was offered stays
    page.click("#offer-change")
    page.click("#offer-save")
    expect(page.locator("#offer-sheet")).to_contain_text("100 külalist")
    expect(page.locator("#catering-offer")).not_to_contain_text("Sündmust on pärast")
