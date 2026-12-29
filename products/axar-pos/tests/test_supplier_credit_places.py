"""A supplier's credit note and a manager of one place (real identity)."""

from test_auth import settings, shop, world  # noqa: F401  (fixtures)
from test_collective_invoice import DOCS, I, line, ok, paper, posted
from test_office_places import manager_office
from test_production import KG, kitchen  # noqa: F401  (fixture)

CR = f"{I}/credits"


def test_a_place_settles_only_what_is_its_own(kitchen, shop, world):  # noqa: F811
    adm, local = kitchen["adm"], manager_office(shop, world, shop["manager"])
    sup, pot = ok(adm.get(f"{I}/suppliers"))[0]["id"], kitchen["pot"]
    for w, no in ((kitchen["w1"], "S-1"), (kitchen["w2"], "S-2")):
        d = posted(adm, paper(adm, sup, w, no, [line(pot, KG, 500)]))
        ok(adm.post(f"{DOCS}/{d}/returns", {"item_id": pot, "qty_micro": KG // 2, "return_no": f"T-{no}"}))
    every = {x["doc_no"]: x["source"] for x in ok(adm.get(f"{CR}/owed"))}
    assert set(every) == {"S-1", "S-2"} and [x["doc_no"] for x in ok(local.get(f"{CR}/owed"))] == ["S-1"]
    new = lambda who, no, *papers: who.post(CR, {"supplier_id": sup, "credit_no": no, "credit_date": "2026-03-10",  # noqa: E731
                                                 "lines": [{"source": every[x], "net_cents": 250} for x in papers]})
    for papers in (("S-2",), ("S-1", "S-2"), ("S-2", "S-1")):
        assert new(local, "X", *papers).status_code == 403
    both = ok(new(adm, "SEGA", "S-1", "S-2"))["id"]
    assert ok(local.get(CR)) == [] and "SEGA" not in local.get(f"{CR}/owed").text
    assert local.post(f"{CR}/{both}/cancel").status_code == 403
    stranger = world.admin(tenant="t-b")
    assert stranger.post(f"{CR}/{both}/cancel").status_code == 404 and new(stranger, "X", "S-1").status_code in (403, 404)
    assert shop["till"].get(CR).status_code in (401, 403)
    ok(adm.post(f"{CR}/{both}/cancel"))
    ok(new(local, "OMA", "S-1"))
    assert [x["credit_no"] for x in ok(local.get(CR))] == ["OMA"]


def test_a_place_puts_down_only_the_price_of_its_own_invoices(kitchen, shop, world):  # noqa: F811
    adm, local = kitchen["adm"], manager_office(shop, world, shop["manager"])
    sup, pot = ok(adm.get(f"{I}/suppliers"))[0]["id"], kitchen["pot"]
    d = {no: posted(adm, paper(adm, sup, w, no, [line(pot, KG, 500)], doc_type="invoice"))
         for w, no in ((kitchen["w1"], "A-1"), (kitchen["w2"], "A-2"))}
    n1, n2 = (posted(adm, paper(adm, sup, w, no, [line(pot, KG, 500)])) for w, no in ((kitchen["w1"], "S-1"), (kitchen["w2"], "S-2")))
    d["SEGA"] = posted(adm, paper(adm, sup, kitchen["w1"], "SEGA", [line(pot, KG, 500, n1), line(pot, KG, 500, n2)], [n1, n2]))
    seen = lambda who: {x["doc_no"] for x in ok(who.get(f"{CR}/discountable?supplier_id={sup}"))}  # noqa: E731
    assert seen(adm) == set(d) and seen(local) == {"A-1"}
    new = lambda who, x: who.post(CR, {"supplier_id": sup, "credit_no": f"K-{x}", "credit_date": "2026-03-10",  # noqa: E731
                                       "lines": [{"source": f"discount:{d[x]}", "net_cents": 50}]})
    assert [new(local, x).status_code for x in ("A-2", "SEGA", "A-1")] == [403, 403, 201]
    far = ok(new(adm, "SEGA"))["id"]
    assert local.post(f"{CR}/{far}/cancel").status_code == 403
    assert new(world.admin(tenant="t-b"), "A-1").status_code == 404
