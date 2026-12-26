"""What goods last cost, per supplier: the number shown beside the price a person types on a purchase."""

from datetime import timedelta

from test_inventory import KG, inv  # noqa: F401  (fixture)
from test_receiving_checks import check, note, post, rc, stock  # noqa: F401


def last(inv, item="potato"):  # noqa: F811
    r = inv["m"].get(f"/api/v1/inventory/items/{inv[item]}/last-prices")
    assert r.status_code == 200, r.text
    return [(x["supplier_id"], x["doc_no"], x["unit_cost_micro"]) for x in r.json()]


def purchase(inv, no, day, net, *, qty=10 * KG, sup=None, post=True, freight=0):  # noqa: F811
    r = inv["m"].post("/api/v1/inventory/documents", {
        "supplier_id": sup or inv["sup"], "doc_type": "invoice", "doc_no": no, "doc_date": day, "warehouse_id": inv["wh"],
        "freight_cents": freight, "lines": [{"item_id": inv["potato"], "qty_micro": qty, "net_cents": net, "vat_rate_bp": 2400}]})
    assert r.status_code == 201, r.text
    if post:
        assert inv["m"].post(f"/api/v1/inventory/documents/{r.json()['id']}/post").status_code == 200


def test_the_newest_paper_of_each_supplier_newest_first(inv):  # noqa: F811
    other = inv["m"].post("/api/v1/inventory/suppliers", {"code": "TEINE", "name": "Teine Tarnija"}).json()["id"]
    assert last(inv) == []
    purchase(inv, "A-2", "2026-03-05", 2000, freight=700)              # 2,00 €/kg; the freight is not the price
    purchase(inv, "A-1", "2026-03-01", 9000)                           # an older paper entered later
    purchase(inv, "B-1", "2026-03-03", 1500, sup=other)
    assert last(inv) == [(inv["sup"], "A-2", 200_000_000), (other, "B-1", 150_000_000)]


def test_drafts_and_goods_for_nothing_say_nothing(inv):  # noqa: F811
    purchase(inv, "A-1", "2026-03-01", 2000)
    purchase(inv, "A-2", "2026-03-08", 9999, post=False)
    purchase(inv, "A-3", "2026-03-07", 0)
    assert last(inv) == [(inv["sup"], "A-1", 200_000_000)]


def test_two_papers_of_one_day_the_one_posted_last(inv):  # noqa: F811
    purchase(inv, "A-1", "2026-03-01", 2000)
    inv["settings"].clock.at += timedelta(minutes=1)
    purchase(inv, "A-2", "2026-03-01", 3000)
    assert last(inv) == [(inv["sup"], "A-2", 300_000_000)]


def test_goods_that_never_came_are_not_a_purchase(rc):  # noqa: F811
    """F108: a checked paper says what was ordered; what arrived is in the check."""
    purchase(rc, "ENNE", "2026-03-01", 5000)
    d = note(rc, freight=0)                                            # potatoes 100 kg for 200 €, dated later
    assert check(rc, d, 1, status="short", received_qty_micro=0).status_code == 200
    assert check(rc, d, 2, status="ok").status_code == 200
    assert post(rc, d).status_code == 200
    assert stock(rc, rc["potato"]) == (10 * KG, 5000)
    assert last(rc) == [(rc["sup"], "ENNE", 500_000_000)]


def test_the_price_is_what_was_received_by_the_last_check(rc):  # noqa: F811
    d = note(rc, freight=0)
    assert check(rc, d, 1, status="short", received_qty_micro=40 * KG, received_net_cents=4000).status_code == 200
    assert check(rc, d, 1, status="short", received_qty_micro=50 * KG, received_net_cents=15000).status_code == 200
    assert check(rc, d, 2, status="ok").status_code == 200
    assert last(rc) == []  # reviewed draft is not yet a purchase
    assert post(rc, d).status_code == 200
    assert stock(rc, rc["potato"]) == (50 * KG, 15000)
    assert last(rc, item="milk") == [(rc["sup"], "SL-S2", 100_000_000)]
    assert last(rc) == [(rc["sup"], "SL-S2", 300_000_000)]             # as booked: 50 kg for 150 €
