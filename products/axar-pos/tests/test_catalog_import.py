"""Products and prices from a CSV file (ROADMAP_ONE part 3, row 1).

The file is shown before it is loaded; what was shown is what happens, all of it or nothing; a price
is only a proposal until a second person approves it. Runs on SQLite and PostgreSQL."""

from __future__ import annotations

import csv
import io

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import event, func, select

from axar_pos.models import AuthEvent, OutboxEvent, PriceVersion, Product, ProductBarcode, ProductGroup
from test_catalog_pricing import JAAN, MARI, approve, mgr, new_product, propose, recon, till, two_outlets  # noqa: F401

HEAD = "Tootenumber;Nimi;Hind KM-ga;Rühm;Käibemaks;Valmistatakse;Triipkoodid\n"
API = "/api/v1/catalog/import"
MENU = HEAD + ("SUPP;Päevasupp;5,50;Köök > Supid;Tavamäär;Köök;\n"
               "vesi;Vesi 0,5 l;2.00 €;Joogid;24%;Ei kuhugi;4740012345678 4740012345685\n"
               "KOHV;;2,80;joogid;;;\n")


def preview(a, text, who=MARI):
    r = mgr(a, who).post(f"{API}/preview", {"text": text})
    assert r.status_code == 200, r.text
    return r.json()


def load(a, text, who=MARI, expect=200, seen=None):
    r = mgr(a, who).post(API, {"text": text, "hash": seen or preview(a, text, who)["hash"]})
    assert r.status_code == expect, r.text
    return r.json()


def problems(a, *rows, head=HEAD):
    p = preview(a, head + "\n".join(rows) + "\n")
    return {r["line"]: " | ".join(r["errors"]) for r in p["rows"] if r["errors"]}


def export(a):
    return mgr(a, MARI).get("/api/v1/catalog/export").text


def state(app):
    with app.state.session_factory() as s:
        return [s.scalar(select(func.count()).select_from(m)) for m in
                (Product, ProductGroup, ProductBarcode, PriceVersion, OutboxEvent, AuthEvent)]


def pending(a, who=JAAN):
    return mgr(a, who).get("/api/v1/pricing/prices/pending").json()


def test_a_menu_is_shown_loaded_and_sold_after_a_second_person_approves(app, a):
    before = state(app)
    p = preview(a, MENU)
    assert state(app) == before                                              # looking writes nothing
    assert p["counts"] == {"new": 2, "change": 1, "same": 0, "error": 0} and p["prices"] == 3
    assert p["new_groups"] == ["Köök", "Köök > Supid", "Joogid"]
    coffee = p["rows"][2]
    assert (coffee["name"], coffee["price_before_cents"], coffee["price_after_cents"]) == ("Kohv", 250, 280)
    assert coffee["changes"] == [{"field": "rühm", "before": "", "after": "joogid"}]

    assert load(a, MENU)["prices"] == 3
    assert "SUPP" not in till(a) and till(a)["KOHV"]["price_cents"] == 250    # nothing sells by one person's word
    waiting = pending(a)
    assert [(v["product_name"], v["price_cents"], v["current_cents"], v["own"]) for v in waiting] == [
        ("Kohv", 280, 250, False), ("Päevasupp", 550, None, False), ("Vesi 0,5 l", 200, None, False)]
    assert all(v["own"] for v in pending(a, MARI))
    r = mgr(a, JAAN).post("/api/v1/pricing/prices/approve", {"version_ids": [v["id"] for v in waiting]})
    assert r.status_code == 200 and r.json() == {"approved": 3}
    sold = till(a)
    assert (sold["SUPP"]["price_cents"], sold["VESI"]["price_cents"], sold["KOHV"]["price_cents"]) == (550, 200, 280)
    assert (sold["SUPP"]["category"], sold["SUPP"]["prep_station"]) == ("Supid", "kitchen")
    assert (sold["VESI"]["category"], sold["KOHV"]["category"], sold["VESI"]["prep_station"]) == ("Joogid", "Joogid", None)
    assert sold["VESI"]["barcodes"] == ["4740012345678", "4740012345685"]
    a.open_drawer()
    assert a.sell([("SUPP", 1), ("KOHV", 1)], 1000).json()["total_cents"] == 830
    assert recon(app)["R14.sale_prices"]["status"] == "ok"


def test_the_file_the_office_gives_changes_nothing_when_read_back(a):
    load(a, MENU)
    new_product(a, sku="007", name="=2+2; \"soodne\"", price=100)
    mgr(a, JAAN).post("/api/v1/pricing/prices/approve", {"version_ids": [v["id"] for v in pending(a)]})
    out = export(a)
    rows = {r["Nimi"]: r for r in csv.DictReader(io.StringIO(out.lstrip("\ufeff")), delimiter=";")}
    assert rows["Vesi 0,5 l"]["Triipkoodid"] == '="4740012345678 4740012345685"'      # a spreadsheet keeps the digits
    assert rows["'=2+2; \"soodne\""]["Tootenumber"] == '="007"'                      # and runs no name as a formula
    assert rows["Päevasupp"]["Rühm"] == "Köök > Supid" and rows["Päevasupp"]["Hind KM-ga"] == "5,50"
    p = preview(a, out)
    assert p["counts"] == {"new": 0, "change": 0, "same": len(rows), "error": 0} and p["new_groups"] == []
    assert len(rows) == 6
    p = preview(a, out.replace("5,50", "5,9"))                                        # one price changed in the sheet
    assert [(r["sku"], r["price_after_cents"]) for r in p["rows"] if r["action"] == "change"] == [("SUPP", 590)]


def test_a_repeated_or_outdated_load_does_nothing(app, a):
    seen = preview(a, MENU)["hash"]
    load(a, MENU, seen=seen)
    after = state(app)
    load(a, MENU, seen=seen, expect=409)                                     # the second press / a lost answer
    assert state(app) == after
    p = preview(a, MENU)
    assert p["counts"]["same"] == 3 and p["rows"][0]["notes"] == ["see hind juba ootab kinnitust"]

    text = HEAD + "SAI;Sai;;;;;\n"
    seen = preview(a, text)["hash"]
    pid = a.product_id("SAI")
    card = mgr(a, JAAN).get(f"/api/v1/catalog/products/{pid}").json()
    assert mgr(a, JAAN).put(f"/api/v1/catalog/products/{pid}", {"version": card["version"], "name": "Kuklid"}).status_code == 200
    load(a, text, seen=seen, expect=409)                                     # someone changed it after the preview
    assert mgr(a, MARI).get(f"/api/v1/catalog/products/{pid}").json()["name"] == "Kuklid"


def test_the_same_file_sent_twice_at_once_is_loaded_once(app, a):
    seen = preview(a, MENU)["hash"]
    with ThreadPoolExecutor(2) as pool:
        codes = list(pool.map(lambda _: mgr(a, MARI).post(API, {"text": MENU, "hash": seen}).status_code, range(2)))
    assert sorted(codes) == [200, 409]
    with app.state.session_factory() as s:
        assert s.scalar(select(func.count(ProductGroup.id))) == 3 and s.scalar(select(func.count(PriceVersion.id))) == 3


def test_a_file_takes_the_shared_event_counter_once(app, a):
    """Every sale of the company waits for that counter. Taken once per event, a file of a thousand
    products held the tills up for seconds."""
    with app.state.session_factory() as s:
        before = s.scalar(select(func.coalesce(func.max(OutboxEvent.recorded_seq), 0)).where(OutboxEvent.tenant_id == "t-a"))
    taken = []

    @event.listens_for(app.state.engine, "before_cursor_execute")
    def note(_conn, _cur, statement, *_rest):
        if "INTO tenant_counters" in statement:
            taken.append(statement)

    load(a, MENU)
    assert len(taken) == 1
    with app.state.session_factory() as s:
        rows = s.execute(select(OutboxEvent.recorded_seq, OutboxEvent.type).where(
            OutboxEvent.tenant_id == "t-a", OutboxEvent.recorded_seq > before).order_by(OutboxEvent.recorded_seq)).all()
    assert [r[0] for r in rows] == list(range(before + 1, before + 1 + len(rows)))      # no gap, in the order made
    assert [r[1] for r in rows] == ["catalog.group.changed"] * 3 + ["catalog.product.changed"] * 3


def test_one_bad_row_and_nothing_is_loaded(app, a):
    text = MENU + "LEIB;Leib;;;Tavamäär;;\n"
    before = state(app)
    p = preview(a, text)
    assert p["counts"]["error"] == 1 and p["rows"][3]["errors"] == ["uuel tootel puudub hind"]
    load(a, text, expect=422)
    assert state(app) == before


def test_every_problem_is_named_by_its_line(a):
    new_product(a, sku="VEIN", name="Vein", price=500, barcodes=["111"])
    got = problems(a, ";Nimeta;1,00;;Tavamäär;;", "A;A;1,00;;Tavamäär;;111", "B;B;1.234,50;;Tavamäär;;",
                   "C;C;0;;Tavamäär;;", "D;D;1;;22%;;", "E;E;1;;Tavamäär;Ahi;", "F;F;1;;Tavamäär;;4,74E+12",
                   "G;G;1;;Tavamäär;;222", "H;H;1;;Tavamäär;;222", "g;G2;1;;Tavamäär;;", "I;;;;;;", "J;J;-1;;Tavamäär;;",
                   "K;\"a\nb\";1;;Tavamäär;;", "L;" + "x" * 201 + ";1;;Tavamäär;;", "M;M;1;A > ;Tavamäär;;")
    # the line where the row ends: K takes two
    words = {2: "tootenumber puudub", 3: "triipkood 111 on juba tootel VEIN", 4: "hind „1.234,50“", 5: "hind on 0",
             6: "käibemaks „22%“", 7: "„Ahi“ ei sobi", 8: "ainult numbrid", 10: "triipkood 222 on juba real 9",
             11: "sama tootenumber on juba real 9", 12: "puudub nimi | uuel tootel puudub hind | uuel tootel puudub käibemaks",
             13: "hind „-1“", 15: "reavahetus", 16: "pikem kui 200", 17: "rühma nimi"}
    assert set(got) == set(words)
    assert all(w in got[line] for line, w in words.items()), got


@pytest.mark.parametrize("text,word", [
    ("", None), ("\n\n", "tühi"), ("Nimi;Hind\nA;1\n", "Tootenumber"), (HEAD, "pole ühtegi"),
    ("Tootenumber;Hind;Hind KM-ga\nA;1;2\n", "kaks korda"), ('Tootenumber;Nimi\nA;"katki\n', "jutumärgid"),
    (HEAD + "".join(f"X{i};x;1;;Tavamäär;;\n" for i in range(501)), "mahub 500")])
def test_a_file_that_cannot_be_read_says_why(a, text, word):
    r = mgr(a, MARI).post(f"{API}/preview", {"text": text})
    assert r.status_code == 422 and (word is None or word in r.json()["message"]), r.text


def test_commas_tabs_and_unknown_columns(a):
    p = preview(a, "\ufeffsku\tNimetus\tPrice\tVAT\tLaoseis\r\nTEE\tTee\t1 2,5\tstandard\t7\r\n")
    assert p["ignored_columns"] == ["Laoseis"] and p["rows"][0]["price_after_cents"] == 1250
    p = preview(a, 'Kood,Nimi,Hind,KM\nTEE,"Tee, must",3.5,0 %\n')
    assert p["rows"][0]["name"] == "Tee, must" and p["rows"][0]["price_after_cents"] == 350
    assert {"field": "käibemaks", "before": "", "after": "0 %"} in p["rows"][0]["changes"]


def test_somebody_elses_waiting_price_is_not_overwritten_and_the_own_one_is_replaced(a):
    kohv, sai = a.product_id("KOHV"), a.product_id("SAI")
    propose(a, kohv, 300, who=JAAN)
    propose(a, sai, 220, who=MARI)
    text = HEAD + "KOHV;;3,10;;;;\n"
    assert "teise inimese hinnaettepanek 3,00 €" in preview(a, text)["rows"][0]["errors"][0]
    assert preview(a, HEAD + "KOHV;;3,00;;;;\n")["counts"]["same"] == 1

    text = HEAD + "SAI;;2,40;;;;\n"
    assert preview(a, text)["rows"][0]["notes"] == ["sinu varasem ettepanek 2,20 € võetakse tagasi"]
    load(a, text)
    assert [(v["product_id"], v["price_cents"]) for v in pending(a)] == [(kohv, 300), (sai, 240)]
    load(a, HEAD + "SAI;;1,99;;;;\n")                                          # back to today's price: no proposal at all
    assert [v["product_id"] for v in pending(a)] == [kohv]


def test_groups_are_found_by_name_or_path_and_never_guessed(a):
    m = mgr(a, MARI)
    drinks = m.post("/api/v1/catalog/groups", {"name": "Joogid"}).json()["id"]
    for name, parent in (("Kuumad", drinks), ("Toidud", None), ("Vana", None)):
        m.post("/api/v1/catalog/groups", {"name": name, "parent_id": parent})
    ids = {g["name"]: g["id"] for g in m.get("/api/v1/catalog/groups").json()}
    m.post("/api/v1/catalog/groups", {"name": "Kuumad", "parent_id": ids["Toidud"]})
    m.put(f"/api/v1/catalog/groups/{ids['Vana']}", {"name": "Vana", "active": False})
    got = problems(a, "A;A;1;Kuumad;Tavamäär;;", "B;B;1;Vana;Tavamäär;;", "C;C;1;Vana > Uus;Tavamäär;;")
    assert "on mitu" in got[2] and "ei ole kasutusel" in got[3] and "ei ole kasutusel" in got[4]
    text = HEAD + "A;A;1;joogid >  kuumad;Tavamäär;;\nB;B;1;Joogid > Külmad;Tavamäär;;\nC;C;1;JOOGID > külmad;Tavamäär;;\n"
    assert preview(a, text)["new_groups"] == ["Joogid > Külmad"]
    load(a, text)
    groups = m.get("/api/v1/catalog/groups").json()
    cold = [g for g in groups if g["name"].lower() == "külmad"]
    assert len(cold) == 1 and cold[0]["parent_id"] == drinks and cold[0]["product_count"] == 2


def test_several_prices_are_approved_together_or_not_at_all(a, two_outlets):  # noqa: F811
    kohv, sai = a.product_id("KOHV"), a.product_id("SAI")
    v1, v2 = propose(a, kohv, 300), propose(a, sai, 250)
    own = propose(a, a.product_id("RAAMAT"), 1700, who=JAAN)

    def together(*versions, who=JAAN):
        return mgr(a, who).post("/api/v1/pricing/prices/approve", {"version_ids": [v["id"] for v in versions]}).status_code

    assert together(v1, v2, own) == 403                                      # four eyes for each of them
    assert together(v1, {"id": "missing"}) == 404
    again = propose(a, kohv, 310)
    assert together(v1, again) == 409                                        # which one would stay?
    pl = mgr(a, MARI).post("/api/v1/pricing/lists", {"name": "Sadam"}).json()
    listed = propose(a, kohv, 350, price_list_id=pl["id"])
    assert till(a)["KOHV"]["price_cents"] == 250 and till(a)["SAI"]["price_cents"] == 199    # nothing by halves
    assert together(v1, v2, listed) == 200                                   # base and list prices are different prices
    assert till(a)["KOHV"]["price_cents"] == 300 and till(a)["SAI"]["price_cents"] == 250
    assert together(v1, own, who=MARI) == 409 and till(a)["RAAMAT"]["price_cents"] == 1599   # one already decided
    left = {v["id"]: v["current_cents"] for v in pending(a)}
    assert left == {own["id"]: 1599, again["id"]: 300}


def test_the_waiting_list_shows_the_price_of_the_same_list(a):
    kohv = a.product_id("KOHV")
    pl = mgr(a, MARI).post("/api/v1/pricing/lists", {"name": "Sadam"}).json()["id"]
    propose(a, kohv, 350, price_list_id=pl)
    assert pending(a)[0]["current_cents"] is None                            # the list has no price of its own yet
    approve(a, pending(a)[0]["id"])
    propose(a, kohv, 390, price_list_id=pl)
    propose(a, kohv, 260)
    assert sorted((v["price_cents"], v["current_cents"]) for v in pending(a)) == [(260, 250), (390, 350)]


def test_companies_do_not_see_each_other(a, b):
    load(a, MENU)
    other = b.as_role("manager")
    assert "SUPP" not in other.get("/api/v1/catalog/export").text and "B-SECRET" in other.get("/api/v1/catalog/export").text
    p = other.post(f"{API}/preview", {"text": MENU}).json()
    assert p["counts"]["new"] == 2 and p["counts"]["error"] == 1             # KOHV is not a product of theirs
    v = pending(a)[0]["id"]
    assert other.post("/api/v1/pricing/prices/approve", {"version_ids": [v]}).status_code == 404


def test_a_free_price_product_keeps_having_no_price(a):
    r = mgr(a, MARI).post("/api/v1/catalog/products", {"sku": "VABA", "name": "Vaba", "base_price_cents": 0, "kind": "open_price"})
    assert r.status_code == 201
    assert "vaba summaga" in problems(a, "VABA;;2,00;;;;")[2]
    assert preview(a, HEAD + "VABA;;;;;;\n")["counts"]["same"] == 1
