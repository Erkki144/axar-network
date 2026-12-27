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
