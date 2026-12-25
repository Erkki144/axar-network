"""Prices of the price lists from a CSV file. Always two lists and two places: with one, a mixed-up column would pass.
Runs on SQLite and PostgreSQL."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from test_catalog_import import pending, state
from test_catalog_pricing import JAAN, MARI, approve, mgr, propose, till, two_outlets  # noqa: F401

API = "/api/v1/pricing/lists/import"
HEAD = "Tootenumber;Nimi;Põhihind;Hinnakiri: Sadam;Hinnakiri: Terrass\n"


@pytest.fixture
def lists(a):
    m = mgr(a, MARI)
    return {n: m.post("/api/v1/pricing/lists", {"name": n}).json()["id"] for n in ("Sadam", "Terrass")}


def look(a, text, who=MARI, expect=200):
    r = mgr(a, who).post(f"{API}/preview", {"text": text})
    assert r.status_code == expect, r.text
    return r.json()


def load(a, text, who=MARI, expect=200, seen=None):
    r = mgr(a, who).post(API, {"text": text, "hash": seen or look(a, text, who)["hash"]})
    assert r.status_code == expect, r.text
    return r.json()


def export(a):
    return mgr(a, MARI).get("/api/v1/pricing/lists/export").text


def cents(a):
    return sorted((v["product_name"], v["price_list_name"], v["price_cents"]) for v in pending(a))


def test_each_column_reaches_its_own_places_after_a_second_person_approves(app, a, lists, two_outlets):  # noqa: F811
    outlets = mgr(a, MARI).get("/api/v1/pricing/outlets").json()
    assert len(outlets) == 2
    for o, name in zip(outlets, ("Sadam", "Terrass")):
        r = mgr(a, JAAN).put(f"/api/v1/pricing/outlets/{o['id']}", {"price_list_id": lists[name]})
        assert r.status_code == 200, r.text
    text = HEAD + "kohv;Kohv;2,50;3,10;3,40\nSAI;;;ei müüda;\n"
    before = state(app)
    p = look(a, text)
    assert state(app) == before                                              # looking writes nothing
    assert p["counts"] == {"new": 0, "change": 2, "same": 0, "error": 0} and p["prices"] == 3
    assert p["rows"][0]["changes"] == [
        {"field": f"Sadam ({outlets[0]['name']})", "before": "põhihind 2,50 €", "after": "3,10 €"},
        {"field": f"Terrass ({outlets[1]['name']})", "before": "põhihind 2,50 €", "after": "3,40 €"}]
    assert load(a, text)["prices"] == 3
    assert cents(a) == [("Kohv", "Sadam", 310), ("Kohv", "Terrass", 340), ("Saiake", "Sadam", None)]
    ids = [v["id"] for v in pending(a)]
    assert mgr(a, MARI).post("/api/v1/pricing/prices/approve", {"version_ids": ids}).status_code == 403     # four eyes
    assert mgr(a, JAAN).post("/api/v1/pricing/prices/approve", {"version_ids": ids}).status_code == 200
    reg = {o["name"]: "R3" if o["name"] == "Kohvik A sadam" else "R1" for o in outlets}
    first, second = (till(a, reg[o["name"]]) for o in outlets)               # what each place really sells at
    assert (first["KOHV"]["price_cents"], second["KOHV"]["price_cents"]) == (310, 340)
    assert "SAI" not in first and second["SAI"]["price_cents"] == 199         # the empty cell: still the base price


def test_the_file_goes_out_and_comes_back_unchanged(a, lists):
    for sku, name, price in (("KOHV", "Sadam", 310), ("SAI", "Terrass", None)):
        approve(a, propose(a, a.product_id(sku), price, price_list_id=lists[name])["id"])
    text = export(a)
    got = {r.split(";")[0]: r.split(";")[1:] for r in text.removeprefix("\ufeff").split("\r\n")}
    assert got["Tootenumber"] == ["Nimi", "Põhihind", "Hinnakiri: Sadam", "Hinnakiri: Terrass"]
    assert got["KOHV"][1:] == ["2,50", "3,10", ""] and got["SAI"][1:] == ["1,99", "", "ei müüda"]
    p = look(a, text)
    assert p["counts"]["same"] == len(p["rows"]) >= 3 and not any(r["notes"] for r in p["rows"])
    back = look(a, HEAD + "SAI;;;;2,20\n")["rows"][0]["changes"]
    assert back == [{"field": "Terrass (ükski müügikoht seda ei kasuta)", "before": "ei müüda", "after": "2,20 €"}]


@pytest.mark.parametrize("row,word", [
    ("POLE;;;3,00;", "sellise numbriga toodet ei ole"),
    (";Kohv;;3,00;", "tootenumber puudub"),
    ("KOHV;Saiake;;3,00;", "tootenumber KOHV on tootel „Kohv“"),
    ("KOHV;;;kolm;", "Sadam: hind „kolm“"),
    ("KOHV;;;;-1", "Terrass: hind „-1“"),
    ("KOHV;;;;0", "Terrass: hind on 0"),
    ("KOHV;;;3,00;\nkohv;;;;3,00", "juba real 2"),
])
def test_one_bad_row_and_nothing_is_loaded(app, a, lists, row, word):
    text = HEAD + row + "\nSAI;;;2,20;\n"
    before = state(app)
    p = look(a, text)
    assert p["counts"]["error"] == 1 and word in " | ".join(e for r in p["rows"] for e in r["errors"])
    load(a, text, expect=422)
    assert state(app) == before


@pytest.mark.parametrize("head,word", [
    ("Tootenumber;Sadamm", "Sellist hinnakirja ei ole: „Sadamm“. Olemas on „Sadam“, „Terrass“."),
    ("Tootenumber;Sadam;Hinnakiri: Sadam", "kaks korda"),
    ("Tootenumber;Nimi", "pole ühtegi hinnakirja veergu"),
    ("Nimi;Sadam", "puudub veerg „Tootenumber“"),
])
def test_a_wrong_column_never_loses_prices_silently(a, lists, head, word):
    assert word in str(look(a, f"{head}\nKOHV;3,00;3,00\n", expect=422))


def test_lists_that_look_the_same_in_a_file_are_not_guessed(a, lists):
    mgr(a, MARI).post("/api/v1/pricing/lists", {"name": "sadam"})
    assert "on mitu" in str(look(a, HEAD + "KOHV;;;3,00;\n", expect=422))


def test_a_list_called_like_a_column_needs_its_full_title(a, lists):
    mgr(a, MARI).post("/api/v1/pricing/lists", {"name": "Hind"})
    p = look(a, "Tootenumber;Hind;Hinnakiri: Hind;Käibemaks\nKOHV;2,50;3,00;24\n")
    assert [c["after"] for c in p["rows"][0]["changes"]] == ["3,00 €"] and p["ignored_columns"] == ["Käibemaks"]


def test_without_a_price_list_the_file_says_so(a):
    assert "Ühtegi hinnakirja pole" in str(look(a, HEAD + "KOHV;;;3,00;\n", expect=422))


def test_the_base_price_is_not_changed_and_the_person_is_told(a, lists):
    p = look(a, HEAD + "KOHV;;2,70;;\n")
    assert p["counts"]["same"] == 1 and "põhihind selle failiga ei muutu" in p["rows"][0]["notes"][0]
    assert look(a, HEAD + "KOHV;;2,50;;\n")["rows"][0]["notes"] == []


def test_waiting_proposals_are_judged_by_their_own_list(a, lists):
    kohv = a.product_id("KOHV")
    propose(a, kohv, 300, who=JAAN, price_list_id=lists["Sadam"])
    propose(a, kohv, 320, who=MARI, price_list_id=lists["Terrass"])
    propose(a, kohv, 260, who=JAAN)                                          # the base price is nobody's obstacle here
    assert "Sadam: teise inimese hinnaettepanek (3,00 €)" in look(a, HEAD + "KOHV;;;3,10;\n")["rows"][0]["errors"][0]
    assert look(a, HEAD + "KOHV;;;3,00;3,20\n")["counts"]["same"] == 1       # both wait already
    text = HEAD + "KOHV;;;;3,30\n"
    assert look(a, text)["rows"][0]["notes"] == ["Terrass: sinu varasem ettepanek (3,20 €) võetakse tagasi"]
    load(a, text)
    assert cents(a) == [("Kohv", "Põhihind", 260), ("Kohv", "Sadam", 300), ("Kohv", "Terrass", 330)]


def test_a_free_price_product_takes_no_list_price(a, lists):
    mgr(a, MARI).post("/api/v1/catalog/products", {"sku": "VABA", "name": "Vaba", "base_price_cents": 0, "kind": "open_price"})
    assert "vaba summaga" in look(a, HEAD + "VABA;;;2,00;\n")["rows"][0]["errors"][0]


def test_what_was_shown_is_what_happens_and_only_once(a, lists):
    text = HEAD + "KOHV;;;3,10;3,40\n"
    seen = look(a, text)["hash"]
    with ThreadPoolExecutor(4) as pool:
        codes = sorted(pool.map(lambda _: mgr(a, MARI).post(API, {"text": text, "hash": seen}).status_code, range(4)))
    assert codes == [200, 409, 409, 409] and len(pending(a)) == 2
    seen = look(a, HEAD + "SAI;;;2,20;\n")["hash"]
    propose(a, a.product_id("SAI"), 230, who=JAAN, price_list_id=lists["Sadam"])
    load(a, HEAD + "SAI;;;2,20;\n", expect=409, seen=seen)


def test_companies_do_not_see_each_other(a, b, lists):
    other = b.as_role("manager")
    assert "Sadam" not in other.get("/api/v1/pricing/lists/export").text
    r = other.post(f"{API}/preview", {"text": HEAD + "KOHV;;;3,00;\n"})
    assert r.status_code == 422 and "Ühtegi hinnakirja pole" in r.text
