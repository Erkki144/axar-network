"""Button audit G9 (14.12.2026): the losses of a period, read back in the office.

Written-off returns (refund lines with disposition "waste") and items voided after the kitchen had
them were stored with reasons and approvers, but no screen or report showed them together.
GET /api/v1/admin/losses lists both for business days date_from..date_to. Runs on SQLite and PostgreSQL.
"""

from __future__ import annotations

from axar_pos.models import Location
from test_order_void import sent_soup, void
from test_refund_disposition import refund, shop  # noqa: F401 - shop is a fixture

DAY = "2026-03-10"


def test_written_off_returns_and_kitchen_voids_are_listed_with_reasons_and_people(shop):
    a, m = shop["a"], shop["m"]
    assert refund(shop, [(1, 1, "restock", None), (2, 2, "waste", "kukkus maha"), (3, 1, "none", None)]).status_code == 201
    o = sent_soup(a, 3)
    assert void(a, o, a.product_id("SAI"), 2, "KITCHEN_ERROR", "kõrbes").status_code == 201

    rep = m.get(f"/api/v1/admin/losses?date_from={DAY}&date_to={DAY}").json()
    assert (rep["from"], rep["to"]) == (DAY, DAY)
    assert [(w["name"], w["quantity"], w["gross_cents"], w["reason"]) for w in rep["waste"]] == [
        ("Kartulisupp", 2, 2 * 1240, "kukkus maha")]                     # restock and "none" are not losses
    w = rep["waste"][0]
    assert w["refund_reason"] == "klient tagastas" and w["register"] and w["location"] and w["approved_by"]
    assert [(v["name"], v["quantity"], v["reason_code"], v["reason_text"]) for v in rep["voids"]] == [
        ("Saiake", 2, "KITCHEN_ERROR", "kõrbes")]
    assert rep["voids"][0]["business_date"] == DAY and rep["voids"][0]["table"]
    assert rep["totals"] == {"waste_lines": 1, "waste_qty": 2, "waste_cents": 2480, "voids": 1, "void_qty": 2}
    assert [(p["name"], p["waste_qty"], p["void_qty"]) for p in rep["by_product"]] == [
        ("Kartulisupp", 2, 0), ("Saiake", 0, 2)]

    other = m.get("/api/v1/admin/losses?date_from=2026-03-11&date_to=2026-03-12").json()
    assert other["waste"] == [] and other["voids"] == [] and other["totals"]["waste_cents"] == 0
    assert m.get(f"/api/v1/admin/losses?date_from={DAY}").json()["totals"]["voids"] == 1   # one day


def test_bad_periods_are_refused(shop):
    m = shop["m"]
    assert m.get("/api/v1/admin/losses?date_from=2026-03-10&date_to=2026-03-09").status_code == 422
    assert m.get("/api/v1/admin/losses?date_from=2026-01-01&date_to=2026-06-30").status_code == 422
    assert m.get("/api/v1/admin/losses?date_from=2026-01-01&date_to=2026-04-01").status_code == 200   # 91 days
    assert m.get("/api/v1/admin/losses?date_from=nonsense").status_code == 422


def test_another_company_sees_none_of_it(shop, b):
    assert refund(shop, [(2, 1, "waste", "kukkus maha")]).status_code == 201
    rep = b.as_role("manager").get(f"/api/v1/admin/losses?date_from={DAY}&date_to={DAY}").json()
    assert rep["waste"] == [] and rep["voids"] == []


def test_losses_of_the_chosen_places_and_of_each_on_its_own(app, shop):
    a, m = shop["a"], shop["m"]
    assert refund(shop, [(2, 2, "waste", "kukkus maha")]).status_code == 201
    here = a.get("/api/v1/registers").json()[0]["location"]["id"]
    with app.state.session_factory.begin() as s:
        two = Location(tenant_id="t-a", code="L2", name="Aiakohvik")
        s.add(two)
        s.flush()
        there = two.id
    ask = lambda *ids: m.get("/api/v1/admin/losses", params={"date_from": DAY, "location_id": list(ids)}).json()      # noqa: E731
    everything = ask()
    assert [(p["location_id"], p["waste_qty"], p["waste_cents"]) for p in everything["by_place"]] == [
        (there, 0, 0), (here, 2, 2480)]
    assert ask(here)["totals"] == ask(here, there)["totals"] == everything["totals"]
    assert ask(there)["totals"]["waste_cents"] == 0 and [p["name"] for p in ask(there)["by_place"]] == ["Aiakohvik"]
