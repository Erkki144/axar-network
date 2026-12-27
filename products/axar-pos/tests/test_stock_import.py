"""Stock goods, their groups and recipes from a file (owner 25.12). What was shown is what happens, all of it
or nothing; nothing is guessed. Runs on SQLite and PostgreSQL."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import func, select

from axar_pos import worker
from axar_pos.models import AuthEvent, Item, ItemGroup, Product, Recipe, StockBalance
from test_inventory import KG, deliver, inv, recipe  # noqa: F401  (inv is a fixture)

GOODS = "Kaubakood;Nimi;Liik;Ühik;Lao rühm\n"
RECIPES = "Tootenumber;Toode;Kaubakood;Koostisosa;Kogus;Ühik\n"
START = GOODS + (";Nisujahu;tooraine;kg;Kuivained > Jahud\n"
                 ";Piim;;l;Piimatooted\n"
                 "MUNA;Muna;Tooraine;tk;Piimatooted\n")


def look(m, what, text):
    r = m.post(f"/api/v1/inventory/{what}/import/preview", {"text": text})
    assert r.status_code == 200, r.text
    return r.json()


def load(m, what, text, expect=200, seen=None):
    r = m.post(f"/api/v1/inventory/{what}/import", {"text": text, "hash": seen or look(m, what, text)["hash"]})
    assert r.status_code == expect, r.text
    return r.json()


def errors(plan):
    return " | ".join(e for r in plan["rows"] for e in r["errors"])


def items(m):
    return {i["name"]: i for i in m.get("/api/v1/inventory/items").json()}


def paths(m):
    return {g["id"]: g["path"] for g in m.get("/api/v1/inventory/item-groups").json()}


def current(m, product_id):
    return m.get(f"/api/v1/inventory/recipes?product_id={product_id}").json()


def size(app):
    with app.state.session_factory() as s:
        return [s.scalar(select(func.count()).select_from(t)) for t in (Item, ItemGroup, Recipe, AuthEvent)]


def test_goods_with_groups_and_numbers_come_from_a_file(inv):
    m, app = inv["m"], inv["app"]
    before = size(app)
    p = look(m, "items", START)
    assert size(app) == before                                                    # looking writes nothing
    assert p["counts"] == {"new": 3, "change": 0, "same": 0, "error": 0}
    assert p["new_groups"] == ["Kuivained", "Kuivained > Jahud", "Piimatooted"]
    assert [r["sku"] for r in p["rows"]] == ["1001", "1002", "MUNA"]              # the number that will be given is seen
    load(m, "items", START)
    got, path = items(m), paths(m)
    assert {n: (got[n]["sku"], got[n]["kind"], got[n]["uom"], path[got[n]["group_id"]]) for n in ("Nisujahu", "Piim", "Muna")} == {
        "Nisujahu": ("1001", "ingredient", "kg", "Kuivained › Jahud"), "Piim": ("1002", "ingredient", "l", "Piimatooted"),
        "Muna": ("MUNA", "ingredient", "pcs", "Piimatooted")}
    assert look(m, "items", START)["counts"] == {"new": 0, "change": 0, "same": 3, "error": 0}      # once more: nothing
    with app.state.session_factory() as s:
        assert not s.scalars(select(Product.id).where(Product.group_id.is_not(None))).all()          # sales groups untouched


def test_an_existing_item_is_renamed_and_moved_but_keeps_its_unit_and_stock(inv):
    m, app = inv["m"], inv["app"]
    deliver(inv)
    long = "Kartul " + "x" * 190
    load(m, "items", GOODS + f"potato;{long};;;Köögiviljad\n")                    # the case of a number does not matter
    it = items(m)[long]
    assert (it["id"], it["sku"], it["uom"], paths(m)[it["group_id"]]) == (inv["potato"], "POTATO", "kg", "Köögiviljad")
    with app.state.session_factory() as s:
        assert s.scalar(select(StockBalance.qty_micro).where(StockBalance.item_id == inv["potato"])) == 10 * KG
        row = s.scalars(select(AuthEvent.detail).where(AuthEvent.event == "stock.item_renamed")).one()
        assert json.loads(row)["was"] == "Kartul"
    p = look(m, "items", GOODS + "POTATO;;pakend;tk;\n")
    assert "ühik on kg ja seda ei saa muuta" in errors(p) and "liik on „tooraine“" in errors(p)
    load(m, "items", GOODS + "POTATO;;pakend;tk;\n", expect=422)
    assert look(m, "items", GOODS + "POTATO;;;;\n")["counts"]["same"] == 1        # empty cells leave it as it is


@pytest.mark.parametrize("row,says", [
    (";;;kg;", "kirjuta kaubakood või nimi"), (";Sool;;;", "puudub ühik"), (";Sool;;g;", "ühik „g“ ei sobi"),
    (";Sool;maitse;kg;", "liik „maitse“ ei sobi"), ("X1;;;kg;", "puudub nimi"), ("X1;Sool;;kg;\nx1;Suhkur;;kg;", "juba real 2"),
    (";Sool;;kg;\n;SOOL;;kg;", "juba real 2"), ("POTATO;;;;\n;kartul;;;", "juba real 2"), (";Sool;;kg;A >  > B", "ei sobi")])
def test_a_bad_goods_row_names_its_problem_and_nothing_is_written(inv, row, says):
    m, app = inv["m"], inv["app"]
    before = size(app)
    text = GOODS + row + "\n"
    assert says in errors(look(m, "items", text))
    load(m, "items", text, expect=422)
    assert size(app) == before


def test_a_free_number_never_meets_one_written_further_down(inv):
    m = inv["m"]
    load(m, "items", GOODS + ";Sool;;kg;\n1001;Suhkur;;kg;\n;Pipar;;kg;\n")
    got = items(m)
    assert (got["Sool"]["sku"], got["Suhkur"]["sku"], got["Pipar"]["sku"]) == ("1002", "1001", "1003")


def test_two_goods_with_one_name_need_a_number(inv):
    m = inv["m"]
    load(m, "items", GOODS + "K2;Kartul;;kg;\n")
    assert "on mitu; kirjuta ka number: POTATO, K2" in errors(look(m, "items", GOODS + ";Kartul;;;X\n"))
    assert "on mitu" in errors(look(m, "recipes", RECIPES + "SUPP;;;Kartul;200;g\n"))


def test_recipes_in_everyday_units_are_used_by_the_next_sale(inv, a):
    m = inv["m"]
    load(m, "items", START)
    deliver(inv)
    text = RECIPES + ("SUPP;Kartulisupp;POTATO;Kartul;0,2;kg\n;;;Piim;5;cl\n;;MUNA;;1;\n"         # the product once
                      ";Supp (partii);;Kartul;150 g;\n")                                          # found by its name
    p = look(m, "recipes", text)
    assert p["counts"] == {"new": 2, "change": 0, "same": 0, "error": 0}, p
    assert [(c["field"], c["after"]) for c in p["rows"][0]["changes"]] == [("Kartul", "200 g"), ("Piim", "50 ml"), ("Muna", "1 tk")]
    assert p["rows"][0]["notes"] == ["müük hakkab laost võtma retsepti järgi"]
    load(m, "recipes", text)
    got = items(m)
    assert {ln["item_id"]: ln["qty_micro"] for ln in current(m, inv["supp"])["lines"]} == {
        got["Kartul"]["id"]: 200_000, got["Piim"]["id"]: 50_000, got["Muna"]["id"]: 1_000_000}
    a.open_drawer()
    assert a.sell([("SUPP", 2)], 5000).status_code == 201
    worker.run_once(inv["app"].state.request_factory, inv["settings"], "test-worker")
    with inv["app"].state.session_factory() as s:
        assert s.scalar(select(StockBalance.qty_micro).where(StockBalance.item_id == inv["potato"])) == 10 * KG - 400_000


def test_a_recipe_in_the_file_replaces_todays_and_others_stay(inv):
    m = inv["m"]
    load(m, "items", START)
    recipe(inv)
    recipe(inv, product="supp2")
    old2 = current(m, inv["supp2"])
    p = look(m, "recipes", RECIPES + "SUPP;;;Nisujahu;10;g\n")
    assert p["rows"][0]["action"] == "change"
    assert [(c["field"], c["before"], c["after"]) for c in p["rows"][0]["changes"]] == [
        ("Nisujahu", "", "10 g"), ("Kartul", "200 g", "läheb välja")]
    load(m, "recipes", RECIPES + "SUPP;;;Nisujahu;10;g\n")
    now = current(m, inv["supp"])
    assert now["version"] == 2 and [ln["qty_micro"] for ln in now["lines"]] == [10_000]
    assert current(m, inv["supp2"]) == old2
    assert look(m, "recipes", RECIPES + "SUPP;;;nisujahu;0,01;kg\n")["counts"]["same"] == 1       # the same amount


@pytest.mark.parametrize("rows,says", [
    ("PUUDUB;;;Kartul;1;kg", "toodet „PUUDUB“ ei ole"), ("SUPP;;;Kapsas;1;kg", "laokaupade seas ei ole"),
    ("SUPP;;;Kartul;200;", "puudub ühik"), ("SUPP;;;Kartul;200;ml", "arvestatakse ühikus kg"),
    ("SUPP;;;Kartul;;g", "puudub kogus"), ("SUPP;;;Kartul;0;g", "suurem kui 0"), ("SUPP;;;Kartul;palju;g", "ei ole arusaadav"),
    ("SUPP;;;Kartul;0,0001;g", "liiga täpne"), ("SUPP;;;Kartul;200 g;kg", "ühiku lahtris kg"),
    ("SUPP;;POTATO;Porgand;200;g", "on „Kartul“, aga failis on nimi „Porgand“"), (";;;Kartul;200;g", "esimesel real peab olema"),
    ("SUPP;;;Kartul;200;g\nSUPP2;;;Kartul;1;g\nSUPP;;POTATO;;1;g", "juba real 2")])
def test_a_bad_recipe_row_names_its_line_and_nothing_is_written(inv, rows, says):
    m, app = inv["m"], inv["app"]
    before = size(app)
    text = RECIPES + rows + "\n"
    found = errors(look(m, "recipes", text))
    assert says in found and "rida " in found
    load(m, "recipes", text, expect=422)
    assert size(app) == before


def test_grams_written_as_kilos_are_pointed_out(inv):
    p = look(inv["m"], "recipes", RECIPES + "SUPP;;;Kartul;200;kg\n")
    assert p["rows"][0]["notes"][0] == "kontrolli: Kartul 200 kg ühe portsjoni kohta"


def test_a_product_that_sells_a_stock_item_is_not_silently_turned(inv):
    m = inv["m"]
    load(m, "items", GOODS + "PUDEL;Vesi;müügikaup;tk;\n")
    r = m.post("/api/v1/inventory/sell-item", {"product_id": inv["supp"], "item_id": items(m)["Vesi"]["id"]})
    assert r.status_code == 200, r.text
    assert "müüb laokaupa otse" in errors(look(m, "recipes", RECIPES + "SUPP;;;Kartul;1;g\n"))


def test_the_files_the_office_gives_change_nothing_when_read_back(inv):
    m = inv["m"]
    load(m, "items", START + "007;'=2+2;;kg;\n")
    load(m, "recipes", RECIPES + "SUPP;;;Kartul;1,25;kg\n;;;Piim;7,5;ml\n;;007;;1;g\nSUPP2;;MUNA;;2;tk\n")
    for what, n in (("items", 5), ("recipes", 2)):
        out = m.get(f"/api/v1/inventory/{what}/export").text
        assert '"=""007"""' in out and "'=2+2" in out                                   # digits kept, no formula run
        assert look(m, what, out)["counts"] == {"new": 0, "change": 0, "same": n, "error": 0}, out


def test_a_repeated_outdated_or_foreign_load_does_nothing(inv, b):
    m, app = inv["m"], inv["app"]
    seen = look(m, "items", START)["hash"]
    load(m, "items", START, seen=seen)
    text = RECIPES + "SUPP;;;Kartul;200;g\n"
    seen_r = look(m, "recipes", text)["hash"]
    recipe(inv, per_portion=100_000)                                               # somebody saved one meanwhile
    after = size(app)
    load(m, "items", START, seen=seen, expect=409)
    load(m, "recipes", text, seen=seen_r, expect=409)
    assert size(app) == after
    other = b.as_role("manager")
    assert "toodet „SUPP“ ei ole" in errors(look(other, "recipes", text))
    assert "POTATO" not in other.get("/api/v1/inventory/items/export").text


def test_two_people_loading_at_once_load_it_once(inv):
    m = inv["m"]
    seen = look(m, "items", START)["hash"]
    with ThreadPoolExecutor(4) as pool:
        codes = sorted(r.status_code for r in pool.map(
            lambda _: m.post("/api/v1/inventory/items/import", {"text": START, "hash": seen}), range(4)))
    assert codes == [200, 409, 409, 409]
    text = RECIPES + "SUPP;;;Kartul;200;g\n"
    seen = look(m, "recipes", text)["hash"]
    with ThreadPoolExecutor(4) as pool:
        codes = sorted(r.status_code for r in pool.map(
            lambda _: m.post("/api/v1/inventory/recipes/import", {"text": text, "hash": seen}), range(4)))
    assert codes == [200, 409, 409, 409] and current(m, inv["supp"])["version"] == 1


@pytest.mark.parametrize("what,text,says", [
    ("items", "Liik;Ühik\nx;kg\n", "Kaubakood“ või „Nimi"), ("recipes", "Toode;Kogus\nSupp;1\n", "Koostisosa"),
    ("recipes", RECIPES, "pole ühtegi rida"), ("items", GOODS + ";X;;kg;\n" * 1001, "korraga mahub 1000")])
def test_a_file_without_its_columns_or_too_long_is_refused(inv, what, text, says):
    r = inv["m"].post(f"/api/v1/inventory/{what}/import/preview", {"text": text})
    assert r.status_code == 422 and says in r.json()["message"], r.text


def test_a_recipe_put_aside_comes_back_into_use(inv):
    m = inv["m"]
    recipe(inv)
    card = m.get(f"/api/v1/catalog/products/{inv['supp']}").json()
    r = m.put(f"/api/v1/catalog/products/{inv['supp']}", {"version": card["version"], "stock_mode": "none"})
    assert r.status_code == 200, r.text
    text = RECIPES + "SUPP;;;Kartul;200;g\n"                                       # the same amounts, no longer used by sales
    assert look(m, "recipes", text)["rows"][0]["action"] == "change"
    load(m, "recipes", text)
    assert m.get(f"/api/v1/catalog/products/{inv['supp']}").json()["stock_mode"] == "recipe"


def test_an_unknown_product_is_named_once_and_goods_out_of_use_are_refused(inv):
    m = inv["m"]
    assert len(look(m, "recipes", RECIPES + "PUUDUB;;;Kartul;1;g\nPUUDUB;;;Kartul;2;g\n")["rows"]) == 1
    with inv["app"].state.session_factory.begin() as s:
        s.get(Item, inv["potato"]).active = False
    assert "ei ole kasutusel" in errors(look(m, "recipes", RECIPES + "SUPP;;;Kartul;1;g\n"))


def test_another_companys_goods_are_not_found(inv, b):
    other = b.as_role("manager")
    assert other.post("/api/v1/catalog/products", {"sku": "OMA", "name": "Oma", "base_price_cents": 100}).status_code == 201
    assert "laokaupade seas ei ole" in errors(look(other, "recipes", RECIPES + "OMA;;POTATO;;1;g\n"))


@pytest.mark.parametrize("rows", [
    "SUPP;Supp (partii);;Kartul;200;g", "SUPP;Kartulisupp;;Kartul;200;g\nSUPP;Supp (partii);;MUNA;1;tk",
    "SUPP;Hernesupp;;Kartul;200;g"])
def test_a_product_number_and_name_that_disagree_are_refused(inv, rows):
    """PRIME review 25.12: the number won silently, so the recipe could go to a product nobody meant."""
    m, app = inv["m"], inv["app"]
    before = size(app)
    text = RECIPES + rows + "\n"
    assert "number SUPP on „Kartulisupp“, aga failis on nimi" in errors(look(m, "recipes", text))
    load(m, "recipes", text, expect=422)
    assert size(app) == before
    assert look(m, "recipes", RECIPES + "SUPP;  kartulisupp ;;Kartul;200;g\n")["counts"]["new"] == 1    # case and spaces do not matter


@pytest.mark.parametrize("rows,line", [
    ("S1;Sool;;kg;\n;sool;;kg;", 3), (";Sool;;kg;\nS1;SOOL;;kg;", 2), ("POTATO;Sool;;;\n;Sool;;kg;", 3), (";Kartul;;;X\nK2;Kartul;;kg;", 2)])
def test_a_name_without_a_number_never_becomes_a_second_item(inv, rows, line):
    """PRIME review 25.12: „S1;Sool“ and „;Sool“ in one file made two goods called Sool."""
    m, app = inv["m"], inv["app"]
    before = size(app)
    p = look(m, "items", GOODS + rows + "\n")
    bad = [r for r in p["rows"] if r["action"] == "error"]
    assert [r["line"] for r in bad] == [line] and "kirjuta siia ka kaubakood" in bad[0]["errors"][0]
    load(m, "items", GOODS + rows + "\n", expect=422)
    assert size(app) == before


def test_a_recipe_file_and_a_hand_at_the_same_moment(inv):
    """F105: the file landed on top of a recipe saved by hand that its reader never saw, and both took one version number."""
    m, today = inv["m"], inv["settings"].clock().date().isoformat()
    for i in range(8):
        text = RECIPES + f"SUPP;;;Kartul;{i + 1};g\n"
        seen = look(m, "recipes", text)["hash"]
        with ThreadPoolExecutor(2) as pool:
            f = pool.submit(m.post, "/api/v1/inventory/recipes/import", {"text": text, "hash": seen})
            h = pool.submit(m.post, "/api/v1/inventory/recipes", {
                "product_id": inv["supp"], "valid_from": today, "lines": [{"item_id": inv["potato"], "qty_micro": 2 * KG + i}]})
            assert h.result().status_code == 201 and f.result().status_code in (200, 409)
        assert current(m, inv["supp"])["lines"][0]["qty_micro"] == 2 * KG + i, f.result().text
    with inv["app"].state.session_factory() as s:
        versions = list(s.scalars(select(Recipe.version).where(Recipe.product_id == inv["supp"])))
    assert sorted(versions) == list(range(1, len(versions) + 1))


@pytest.mark.parametrize("rows", [
    "SUPP;Supp (partii);POTATO;Kartul;300;g\n",
    "SUPP;Kartulisupp;POTATO;Kartul;300;g\nSUPP;Supp (partii);MUNA;Muna;1;tk\n",
])
def test_recipe_product_code_and_name_must_identify_the_same_product(inv, rows):
    m, app = inv["m"], inv["app"]
    load(m, "items", START)
    deliver(inv)
    recipe(inv)
    before = size(app)
    original = current(m, inv["supp"])
    p = look(m, "recipes", RECIPES + rows)
    assert p["counts"]["error"] == 1
    assert "number SUPP" in errors(p) and "Supp (partii)" in errors(p)
    load(m, "recipes", RECIPES + rows, expect=422)
    assert size(app) == before
    assert current(m, inv["supp"]) == original


def test_imported_recipe_changes_only_future_sales_even_before_worker_runs(inv, a):
    from axar_pos.models import StockMovement
    from test_inventory import stock_of, recon
    m, app = inv["m"], inv["app"]
    deliver(inv)
    recipe(inv)
    a.open_drawer()
    first = a.sell([("SUPP", 2)], 5000)
    assert first.status_code == 201
    text = RECIPES + "SUPP;Kartulisupp;POTATO;Kartul;300;g\n"
    preview = look(m, "recipes", text)
    assert preview["rows"][0]["changes"][0]["before"] == "200 g"
    load(m, "recipes", text, seen=preview["hash"])
    second = a.sell([("SUPP", 1)], 5000)
    assert second.status_code == 201
    for _ in range(3):
        worker.run_once(app.state.request_factory, inv["settings"], "test-worker")
    st = stock_of(inv, inv["potato"])
    assert (st["qty_micro"], st["value_cents"]) == (9_300_000, 4650)
    with app.state.session_factory() as s:
        rows = list(s.scalars(select(StockMovement).where(StockMovement.kind == "sale_consumption")))
        assert {r.ref_id: (r.qty_micro, r.cogs_cents, r.warehouse_id) for r in rows} == {
            first.json()["id"]: (-400_000, 200, inv["wh"]),
            second.json()["id"]: (-300_000, 150, inv["wh"]),
        }
    r = recon(inv)
    assert (r["stock_value_cents"], r["cogs_cents"]) == (4650, 350)


def test_same_goods_name_with_two_explicit_codes_is_not_a_guessed_duplicate(inv):
    m = inv["m"]
    file = GOODS + "X42;Maitseaine;;kg;\nX43;Maitseaine;;kg;\n"
    assert look(m, "items", file)["counts"]["new"] == 2
    load(m, "items", file)
    assert {x["sku"] for x in m.get("/api/v1/inventory/items").json() if x["name"] == "Maitseaine"} == {"X42", "X43"}
