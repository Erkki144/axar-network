"""An invoice for several delivery notes and a manager of one place (real identity)."""

from test_auth import settings, shop, world  # noqa: F401  (fixtures)
from test_collective_invoice import DOCS, I, line, ok, paper, posted
from test_office_places import manager_office
from test_production import KG, kitchen  # noqa: F401  (fixture)


def test_a_place_never_sees_or_touches_an_invoice_that_has_goods_of_another(kitchen, shop, world):  # noqa: F811
    adm, local = kitchen["adm"], manager_office(shop, world, shop["manager"])
    sup, w1, w2, pot = ok(adm.get(f"{I}/suppliers"))[0]["id"], kitchen["w1"], kitchen["w2"], kitchen["pot"]
    here, here2, there = [posted(adm, paper(adm, sup, w, no, [line(pot, KG, 500)], doc_date="2026-03-09")) for w, no in ((w1, "S-1"), (w1, "S-2"), (w2, "S-3"))]
    assert [d["doc_no"] for d in ok(local.get(f"{DOCS}/open-notes?supplier_id={sup}"))] == ["S-1", "S-2", "K-1"]
    lines = lambda *n: [line(pot, KG, 700, x) for x in n]  # noqa: E731
    for notes in ([here, there], [there, here]):
        assert paper(local, sup, w1, "X", lines(*notes), notes).status_code == 403
    mixed = ok(paper(adm, sup, w1, "SEGA", lines(here, there), [here, there]))["id"]
    for path in ("post", "cancel"):
        assert local.post(f"{DOCS}/{mixed}/{path}").status_code == 403
    ok(adm.post(f"{DOCS}/{mixed}/post"))
    seen = next(d for d in ok(local.get(DOCS)) if d["id"] == mixed)
    assert seen["source_restricted"] and seen["matches_document_ids"] == [] and seen["linked_no"] is None
    assert there not in str(seen) and all(x["note_id"] is None for x in seen["lines"])
    prices = lambda who: [x["doc_no"] for x in ok(who.get(f"{I}/items/{pot}/last-prices"))]  # noqa: E731
    assert "SEGA" in prices(adm) and "SEGA" not in prices(local)
    own = posted(local, paper(local, sup, w1, "OMA", [line(pot, KG, 600)], [here2]))
    assert ok(local.get(f"{DOCS}/{own}"))["matches_document_id"] == here2
