"""Batch recipes ("2 kg of potatoes make 10 portions") from a file and back. What was shown is what happens,
all of it or nothing. Runs on SQLite and PostgreSQL."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import update

from axar_pos import stock_import
from axar_pos.models import Item
from test_inventory import KG, deliver, inv  # noqa: F401  (inv is a fixture)
from test_stock_import import errors, items, load, look, size

WHAT = "batch-recipes"
HEAD = "Valmiva kauba kood;Valmib;Valmib kogus;Valmib ühik;Kaubakood;Koostisosa;Kogus;Ühik\n"


@pytest.fixture
def kitchen(inv):  # noqa: F811
    m = inv["m"]
    load(m, "items", "Kaubakood;Nimi;Liik;Ühik\nPOHI;Supipõhi;valmistoode;l\nPORTS;Supp portsjon;valmistoode;tk\n;Sool;;kg\nPUDEL;Vesi;müügikaup;tk\n")
    return inv | {n: i["id"] for n, i in items(m).items()}


def now_used(m, item_id):
    return m.get(f"/api/v1/inventory/recipes?output_item_id={item_id}").json()


def by_hand(k, output, qty=KG, gives=KG):
    today = k["settings"].clock().date().isoformat()
    return k["m"].post("/api/v1/inventory/recipes", {"output_item_id": output, "valid_from": today, "yield_micro": gives,
                                                     "lines": [{"item_id": k["potato"], "qty_micro": qty}]})


def test_two_batches_from_a_file_are_what_the_kitchen_makes(kitchen):
    k, m = kitchen, kitchen["m"]
    deliver(k)                                                                     # 5,00 € a kilo
    text = HEAD + "POHI;;5;l;;Kartul;2;kg\n;;;;;Sool;50;g\n;Supp portsjon;10;;;Kartul;2;kg\n"
    before = size(k["app"])
    p = look(m, WHAT, text)
    assert size(k["app"]) == before and p["counts"] == {"new": 2, "change": 0, "same": 0, "error": 0}
    assert [(c["field"], c["after"]) for c in p["rows"][0]["changes"]] == [("Partiist valmib", "5 l"), ("Kartul", "2 kg"), ("Sool", "50 g")]
    load(m, WHAT, text)
    r = now_used(m, k["Supipõhi"])
    assert r["yield_micro"] == 5 * KG and [x["qty_micro"] for x in r["lines"]] == [2 * KG, 50_000]
    assert now_used(m, k["Supp portsjon"])["yield_micro"] == 10 * KG
    wh = m.get("/api/v1/inventory/warehouses").json()[0]["id"]
    r = m.post("/api/v1/inventory/production", {"output_item_id": k["Supp portsjon"], "warehouse_id": wh, "batches": 2},
               headers={"Idempotency-Key": "partii-failist-1"})
    assert r.status_code == 201 and (r.json()["output_qty_micro"], r.json()["cost_cents"]) == (20 * KG, 2000), r.text


def test_the_file_comes_back_unchanged(kitchen):
    k, m = kitchen, kitchen["m"]
    load(m, WHAT, HEAD + "POHI;;750;ml;;Kartul;1,25;kg\n;;;;;Sool;1;g\nPORTS;;12000;tk;;Kartul;20000;kg\n")
    out = m.get("/api/v1/inventory/batch-recipes/export").text
    assert "POHI;Supipõhi;750;ml;POTATO;Kartul;1,25;kg" in out and out.count("\n") == 4
    p = look(m, WHAT, out)
    assert p["counts"] == {"new": 0, "change": 0, "same": 2, "error": 0} and p["ignored_columns"] == []
    assert "Supipõhi" not in m.get("/api/v1/inventory/recipes/export").text         # the products' file is another one


def test_only_the_amount_that_comes_out_changes(kitchen):
    k, m = kitchen, kitchen["m"]
    assert by_hand(k, k["Supipõhi"]).status_code == 201 and by_hand(k, k["Supp portsjon"]).status_code == 201
    text = HEAD + "POHI;;1,5;l;;Kartul;1;kg\n"
    p = look(m, WHAT, text)
    assert p["rows"][0]["changes"] == [{"field": "Partiist valmib", "before": "1 l", "after": "1,5 l"}]
    load(m, WHAT, text)
    r = now_used(m, k["Supipõhi"])
    assert (r["version"], r["yield_micro"]) == (2, 1_500_000) and now_used(m, k["Supp portsjon"])["version"] == 1


@pytest.mark.parametrize("rows,says", [
    ("POHI;;;;;Kartul;1;kg", "kui palju ühest partiist valmib"),
    ("POHI;;5;;;Kartul;1;kg", "rida 2: valmib: kaubal „Supipõhi“ puudub ühik"),
    ("POHI;;5;kg;;Kartul;1;kg", "arvestatakse ühikus l"),
    ("POHI;;0;l;;Kartul;1;kg", "suurem kui 0"),
    ("POHI;;5;l;;Kartul;1;kg\n;;6;l;;Sool;1;g", "rida 3: partiist valmib siin 6 l, eespool 5 l"),
    ("POHI;;5;l;;Supipõhi;1;l", "iseenda valmistamiseks"),
    ("PUDEL;;5;tk;;Kartul;1;kg", "müügikaup, mida ostetakse valmis"),
    ("PUUDU;;5;l;;Kartul;1;kg", "valmivat kaupa „PUUDU“ ei ole"),
    ("POHI;Supp portsjon;5;l;;Kartul;1;kg", "kood POHI on „Supipõhi“"),
    (";;5;l;;Kartul;1;kg", "valmiv kaup puudub"),
    ("POHI;;5;l;;Kartul;1;kg\n;;;;;Kartul;2;kg", "juba real 2")])
def test_a_wrong_row_is_named_and_nothing_is_written(kitchen, rows, says):
    m, app = kitchen["m"], kitchen["app"]
    text = HEAD + rows + "\nPORTS;;10;tk;;Kartul;2;kg\n"
    before = size(app)
    p = look(m, WHAT, text)
    assert says in errors(p) and p["counts"]["error"] == 1 and len(p["rows"][0]["errors"]) == 1, errors(p)
    load(m, WHAT, text, expect=422)
    assert size(app) == before


def test_goods_out_of_use_and_a_products_file_are_refused(kitchen):
    m = kitchen["m"]
    with kitchen["app"].state.session_factory.begin() as s:
        s.get(Item, kitchen["Supipõhi"]).active = False
    assert "ei ole kasutusel" in errors(look(m, WHAT, HEAD + "POHI;;5;l;;Kartul;1;kg\n"))
    r = m.post(f"/api/v1/inventory/{WHAT}/import/preview", {"text": "Tootenumber;Toode;Koostisosa;Kogus;Ühik\nSUPP;;Kartul;1;kg\n"})
    assert r.status_code == 422 and "Valmiva kauba kood" in r.text
    r = m.post("/api/v1/inventory/recipes/import/preview", {"text": HEAD + "POHI;;5;l;;Kartul;1;kg\n"})
    assert r.status_code == 422 and "Tootenumber" in r.text


def test_what_changed_after_the_look_is_not_overwritten(kitchen):
    k, m = kitchen, kitchen["m"]
    text = HEAD + "POHI;;5;l;;Kartul;1;kg\n"
    seen = look(m, WHAT, text)["hash"]
    assert by_hand(k, k["Supipõhi"], qty=3 * KG).status_code == 201
    load(m, WHAT, text, seen=seen, expect=409)
    assert now_used(m, k["Supipõhi"])["lines"][0]["qty_micro"] == 3 * KG


def test_a_file_and_a_hand_at_the_same_moment(kitchen):
    """Whoever is second sees the first: the file never lands on a recipe its reader did not see."""
    k, m = kitchen, kitchen["m"]
    for i in range(8):
        kg = i + 2
        text = HEAD + f"POHI;;5;l;;Kartul;{kg};kg\n"
        seen = look(m, WHAT, text)["hash"]
        with ThreadPoolExecutor(2) as pool:
            f = pool.submit(m.post, f"/api/v1/inventory/{WHAT}/import", {"text": text, "hash": seen})
            h = pool.submit(by_hand, k, k["Supipõhi"], qty=100 * KG + i)
            assert h.result().status_code == 201 and f.result().status_code in (200, 409)
        last = now_used(m, k["Supipõhi"])["lines"][0]["qty_micro"]
        assert last == 100 * KG + i, f.result().text


def test_the_same_file_from_two_people_is_loaded_once(kitchen):
    k, m = kitchen, kitchen["m"]
    text = HEAD + "POHI;;5;l;;Kartul;1;kg\nPORTS;;10;tk;;Kartul;2;kg\n"
    seen = look(m, WHAT, text)["hash"]
    with ThreadPoolExecutor(4) as pool:
        codes = sorted(r.status_code for r in pool.map(
            lambda _: m.post(f"/api/v1/inventory/{WHAT}/import", {"text": text, "hash": seen}), range(4)))
    assert codes == [200, 409, 409, 409] and now_used(m, k["Supipõhi"])["version"] == 1


def test_another_company_sees_nothing_of_it(kitchen, b):
    load(kitchen["m"], WHAT, HEAD + "POHI;;5;l;;Kartul;1;kg\n")
    other = b.as_role("manager")
    assert "Supipõhi" not in other.get("/api/v1/inventory/batch-recipes/export").text
    assert "valmivat kaupa „POHI“ ei ole" in errors(look(other, WHAT, HEAD + "POHI;;5;l;;Kartul;1;kg\n"))


@pytest.mark.parametrize("name, other", [("Supipõhi", "Supp portsjon"), ("Kartul", "Sool")], ids=["made", "goes-in"])
def test_a_name_that_moves_while_the_file_is_read_writes_nothing(kitchen, monkeypatch, name, other):
    """The goods are locked by what the first reading found. A name that meant other goods at that moment, and is
    back for the second reading, left the real ones unlocked although the preview matched (PRIME on #337 and #339)."""
    k, m, real, calls = kitchen, kitchen["m"], stock_import._recipes, []
    text = HEAD + ";Supipõhi;5;l;;Kartul;2;kg\n"
    seen = look(m, WHAT, text)["hash"]
    ids = {n: k["potato" if n == "Kartul" else n] for n in (name, other)}

    def rename(s, item, to):
        s.execute(update(Item).where(Item.id == ids[item]).values(name=to).execution_options(synchronize_session=False))
        s.expire_all()

    def moved(s, *a, **kw):
        calls.append(1)
        if len(calls) > 1:
            return real(s, *a, **kw)
        rename(s, name, "Ajutine")
        rename(s, other, name)
        out = real(s, *a, **kw)
        rename(s, other, other)
        rename(s, name, name)
        return out
    monkeypatch.setattr(stock_import, "_recipes", moved)
    before = size(k["app"])
    r = m.post(f"/api/v1/inventory/{WHAT}/import", {"text": text, "hash": seen})
    assert r.status_code == 409 and "vahepeal muutunud" in r.text and len(calls) == 2
    monkeypatch.undo()
    assert size(k["app"]) == before
    assert m.post(f"/api/v1/inventory/{WHAT}/import", {"text": text, "hash": seen}).status_code == 200
