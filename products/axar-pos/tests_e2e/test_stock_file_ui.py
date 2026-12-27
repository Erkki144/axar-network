"""Office „Ladu“: goods, their groups and recipes from a file, in the browser."""

from __future__ import annotations

from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)


def choose(p, box, text, encoding="utf-8", name="ladu.csv"):
    p.set_input_files(f"#{box}-input", {"name": name, "mimeType": "text/csv", "buffer": text.encode(encoding)})


def test_goods_then_recipes_from_files(page, tmp_path):  # noqa: F811
    p = page
    open_inventory(p)
    p.click('[data-tab="items"]')
    goods = "Nimi;Ühik;Lao rühm\r\nNisujahu;kg;Kuivained > Jahud\r\nPiim;l;Piimatooted\r\n"
    choose(p, "goods-file", goods + "Sool;g;\r\n")
    expect(p.locator("#goods-file-plan tbody tr").first).to_contain_text("ühik „g“ ei sobi")       # the problem comes first
    expect(p.locator("#goods-file-apply")).to_have_count(0)
    choose(p, "goods-file", goods, encoding="windows-1257")                                       # as Estonian Excel saves it
    expect(p.locator("#goods-file-out")).to_contain_text("Lisatakse rühmad: Kuivained, Kuivained > Jahud, Piimatooted.")
    p.dblclick("#goods-file-apply")
    expect(p.locator("#goods-file-out")).to_contain_text("Sisse loetud: uusi 2, muudetud 0.")
    expect(p.locator("#grp-tree")).to_contain_text("Jahud (1)")
    expect(p.locator(".grp-items")).to_contain_text("Nisujahu")

    p.click('[data-tab="recipes"]')
    choose(p, "recipe-file", "Toode;Koostisosa;Kogus;Ühik\r\nPäevasupp;Nisujahu;20;g\r\n;Piim;1;dl\r\n")
    row = p.locator("#recipe-file-plan tbody tr")
    expect(row).to_have_count(1)
    expect(row).to_contain_text("Nisujahu: 20 g")
    expect(row).to_contain_text("Piim: 100 ml")
    p.click("#recipe-file-apply")
    expect(p.locator("#recipe-file-out")).to_contain_text("Sisse loetud: uusi 1, muudetud 0.")
    soup = p.locator('.inv-offer[data-offer="Päevasupp"]')
    expect(soup).to_contain_text("retsept")
    soup.click()                                                                                   # the ordinary editor shows it
    expect(p.locator("#recipe-lines .recipe-line")).to_have_count(2)
    for box, tab in (("recipe-file", "recipes"), ("goods-file", "items")):
        p.click(f'[data-tab="{tab}"]')
        with p.expect_download() as d:
            p.click(f"#{box}-download")
        d.value.save_as(tmp_path / f"{box}.csv")
        choose(p, box, (tmp_path / f"{box}.csv").read_bytes().decode("utf-8"))
        expect(p.locator(f"#{box}-out")).to_contain_text("Midagi pole sisse lugeda")


def test_batch_recipes_from_a_file_are_seen_where_they_are_made(page, tmp_path):  # noqa: F811
    p = page
    open_inventory(p)
    p.click('[data-tab="items"]')
    choose(p, "goods-file", "Nimi;Liik;Ühik\r\nKartul;tooraine;kg\r\nSupipõhi;valmistoode;l\r\n")
    p.click("#goods-file-apply")
    expect(p.locator("#goods-file-out")).to_contain_text("Sisse loetud: uusi 2")
    p.click('[data-tab="production"]')
    head = "Valmib;Valmib kogus;Valmib ühik;Koostisosa;Kogus;Ühik\r\n"
    choose(p, "batch-file", head + "Supipõhi;;;Kartul;2;kg\r\n")
    expect(p.locator("#batch-file-plan tbody tr")).to_contain_text("kui palju ühest partiist valmib")
    expect(p.locator("#batch-file-apply")).to_have_count(0)
    choose(p, "batch-file", head + "Supipõhi;5;l;Kartul;2;kg\r\n")
    row = p.locator("#batch-file-plan tbody tr")
    expect(row).to_contain_text("Partiist valmib: 5 l")
    expect(row).to_contain_text("Kartul: 2 kg")
    p.dblclick("#batch-file-apply")
    expect(p.locator("#batch-file-out")).to_contain_text("Sisse loetud: uusi 1, muudetud 0.")
    p.select_option("#prod-item", label="Supipõhi (l)")                                            # the ordinary editor shows it
    expect(p.locator("#prod-yield")).to_have_value("5")
    expect(p.locator("#prod-editor")).to_contain_text("Kehtiv versioon 1")
    with p.expect_download() as d:
        p.click("#batch-file-download")
    d.value.save_as(tmp_path / "partiid.csv")
    choose(p, "batch-file", (tmp_path / "partiid.csv").read_bytes().decode("utf-8"))
    expect(p.locator("#batch-file-out")).to_contain_text("Midagi pole sisse lugeda")
    p.locator("#batch-file").scroll_into_view_if_needed()
    p.screenshot(path=str(tmp_path / "partiid.png"), full_page=True)


def test_recipe_file_refuses_conflicting_product_name_and_code(page):
    p = page
    open_inventory(p)
    p.click('[data-tab="items"]')
    choose(p, "goods-file", "Kaubakood;Nimi;Ühik\r\nJAHU;Nisujahu;kg\r\n")
    p.click("#goods-file-apply")
    expect(p.locator("#goods-file-out")).to_contain_text("Sisse loetud: uusi 1")
    p.click('[data-tab="recipes"]')
    head = "Tootenumber;Toode;Kaubakood;Koostisosa;Kogus;Ühik\r\n"
    choose(p, "recipe-file", head + "SUPP;Vale toode;JAHU;Nisujahu;200;g\r\n")
    expect(p.locator("#recipe-file-plan")).to_contain_text("number SUPP on „Päevasupp“, aga failis on nimi „Vale toode“")
    expect(p.locator("#recipe-file-apply")).to_have_count(0)
    choose(p, "recipe-file", head + "SUPP;Päevasupp;JAHU;Nisujahu;200;g\r\n")
    expect(p.locator("#recipe-file-plan")).to_contain_text("Nisujahu: 200 g")
    p.click("#recipe-file-apply")
    expect(p.locator("#recipe-file-out")).to_contain_text("Sisse loetud: uusi 1")


def test_goods_import_asks_for_code_when_name_is_repeated(page):
    p = page
    open_inventory(p)
    p.click('[data-tab="items"]')
    head = "Kaubakood;Nimi;Ühik\r\n"
    choose(p, "goods-file", head + "X42;Maitseaine;kg\r\n;Maitseaine;kg\r\n")
    expect(p.locator("#goods-file-plan")).to_contain_text("kirjuta siia ka kaubakood")
    expect(p.locator("#goods-file-apply")).to_have_count(0)
    choose(p, "goods-file", head + "X42;Maitseaine;kg\r\nX43;Maitseaine;kg\r\n")
    expect(p.locator("#goods-file-apply")).to_be_visible()
    p.click("#goods-file-apply")
    expect(p.locator("#goods-file-out")).to_contain_text("Sisse loetud: uusi 2")
