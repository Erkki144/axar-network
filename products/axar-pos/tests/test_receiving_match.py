"""PRODUCT CORE slice 1: supplier names, codes and learned mappings in receiving.
SQLite and PostgreSQL (AXAR_TEST_PG).

Rules under test (expected results are worked out from the rules, not read from the code):
- known = active pack barcode, the supplier's own code, or a name a PERSON confirmed: "matched";
- two different known answers = "conflict", nothing prefilled;
- similar names are only "suggested", never stored, never matched;
- "Piim 2,5%" is NOT "Piim 3,5%": the quantity difference is reported, the candidate marked "differs";
- learning happens only when a saved line says remember_name, is audited in the same
  transaction, and never changes a document that already exists.
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import func, select, text

from axar_pos import receiving
from axar_pos.models import AuthEvent, SupplierItemName
from test_inventory import KG, inv  # noqa: F401  (inv is a fixture)

BAG = 25 * KG


@pytest.fixture
def rv(inv):
    m = inv["m"]
    milk25 = m.post("/api/v1/inventory/items", {"sku": "MILK25", "name": "Piim 2,5% 1 l", "kind": "ingredient",
                                                 "uom": "l"}).json()["id"]
    milk35 = m.post("/api/v1/inventory/items", {"sku": "MILK35", "name": "Piim 3,5% 1 l", "kind": "ingredient",
                                                 "uom": "l"}).json()["id"]
    bag = m.post(f"/api/v1/inventory/items/{inv['potato']}/packs",
                 {"name": "Kott 25 kg", "qty_micro": BAG, "barcode": "4740000000017",
                  "supplier_id": inv["sup"], "supplier_sku": "KART-25"}).json()["id"]
    other = m.post("/api/v1/inventory/suppliers", {"code": "OTHER", "name": "Teine OÜ"}).json()["id"]
    return {**inv, "milk25": milk25, "milk35": milk35, "bag": bag, "other": other}


def match(rv, *lines, supplier=None):
    r = rv["m"].post("/api/v1/inventory/receiving/match", {"supplier_id": supplier or rv["sup"], "lines": list(lines)})
    assert r.status_code == 200, r.text
    return r.json()


def doc(rv, lines, doc_no="SL-R1", supplier=None):
    return rv["m"].post("/api/v1/inventory/documents", {
        "supplier_id": supplier or rv["sup"], "doc_type": "delivery_note", "doc_no": doc_no,
        "doc_date": "2026-03-10", "warehouse_id": rv["wh"], "freight_cents": 0, "lines": lines})


def bag_line(rv, name="KARTUL PESTUD 25KG", remember=True, **kw):
    return {"item_id": rv["potato"], "net_cents": 4000, "vat_rate_bp": 2400, "pack_id": rv["bag"], "pack_count": 1,
            "supplier_name": name, "remember_name": remember, **kw}


def names(rv):
    with rv["app"].state.session_factory() as s:
        return [(n.supplier_id, n.name_key, n.item_id, n.pack_id) for n in
                s.scalars(select(SupplierItemName).order_by(SupplierItemName.id))]


# ------------------------------------------------------------------ normalising (pure)


@pytest.mark.parametrize("raw, key", [
    ("KARTUL PESTUD 25KG", "kartul pestud 25 kg"),
    ("Kartul,  pestud 25 kg.", "kartul pestud 25 kg"),
    ("Piim 2,5% 1L", "piim 2.5 % 1 l"),
    ("6x1L Coca-Cola", "6 x 1 l coca cola"),
    ("ＫＡＲＴＵＬ", "kartul"),
    ("Piim 35,% 1L", "piim 35 sep % 1 l"),     # L11: was it 3,5 % or 35 %? never equal to "35%"
    ("Jahu 1 kg.", "jahu 1 kg"),                 # full-width letters (NFKC)
    ("", ""), ("  ...  ", ""), (None, ""),
])
def test_name_key(raw, key):
    assert receiving.name_key(raw) == key


def test_quantities_compare_exactly_across_units():
    q = receiving.quantities
    assert q(receiving.name_key("Juust 500 g")) == q(receiving.name_key("Juust 0,5 kg"))
    assert q(receiving.name_key("Vesi 33 cl")) == q(receiving.name_key("Vesi 0.33 l"))
    assert q(receiving.name_key("Piim 2,5%")) != q(receiving.name_key("Piim 3,5%"))


# ------------------------------------------------------------------ known matches


def test_barcode_code_and_confirmed_name_each_match_the_same_pack(rv):
    assert doc(rv, [bag_line(rv)]).status_code == 201       # a person confirms the name once
    res = match(rv, {"barcode": "4740000000017"}, {"code": "KART-25"}, {"name": "kartul pestud 25 kg"},
                {"name": "Kartul Pestud 25KG", "code": "KART-25", "barcode": "4740000000017"})
    for r in res:
        assert (r["status"], r["item_id"], r["pack_id"]) == ("matched", rv["potato"], rv["bag"]), r
    assert [r["by"] for r in res] == [["barcode"], ["supplier_code"], ["learned_name"],
                                      ["barcode", "supplier_code", "learned_name"]]


def test_a_learned_name_belongs_to_its_supplier_only(rv):
    doc(rv, [bag_line(rv)])
    r = match(rv, {"name": "KARTUL PESTUD 25KG"}, supplier=rv["other"])[0]
    assert r["status"] == "suggested" and r["item_id"] is None       # only a suggestion elsewhere
    assert r["candidates"][0]["item_id"] == rv["potato"]


def test_a_learned_item_only_name_belongs_to_its_supplier_only(rv):
    # (mutation R03 survived the pack case: the pack's own supplier check hid the leak)
    doc(rv, [{"item_id": rv["milk25"], "qty_micro": KG, "net_cents": 100, "vat_rate_bp": 900,
              "supplier_name": "Täispiim erikoht", "remember_name": True}])
    assert match(rv, {"name": "Täispiim erikoht"})[0]["status"] == "matched"
    assert match(rv, {"name": "Täispiim erikoht"}, supplier=rv["other"])[0]["status"] == "suggested"


def test_a_supplier_code_of_another_supplier_is_not_known(rv):
    r = match(rv, {"code": "KART-25"}, supplier=rv["other"])[0]
    assert r["status"] == "unknown" and r["candidates"] == []


def test_two_different_known_answers_are_a_conflict_and_nothing_is_prefilled(rv):
    # the supplier's code says potato bag, but a person had confirmed this name means milk
    assert doc(rv, [{"item_id": rv["milk25"], "qty_micro": KG, "net_cents": 100, "vat_rate_bp": 900,
                     "supplier_name": "Segane rida", "remember_name": True}]).status_code == 201
    r = match(rv, {"name": "Segane rida", "code": "KART-25"})[0]
    assert (r["status"], r["item_id"], r["pack_id"]) == ("conflict", None, None)
    assert {(c["item_id"], c["pack_id"]) for c in r["candidates"]} == {(rv["potato"], rv["bag"]), (rv["milk25"], None)}


def test_a_retired_pack_is_not_matched_but_explained(rv):
    doc(rv, [bag_line(rv)])
    rv["m"].put(f"/api/v1/inventory/packs/{rv['bag']}", {"active": False})
    r = match(rv, {"name": "KARTUL PESTUD 25KG", "barcode": "4740000000017"})[0]
    assert r["status"] != "matched" and r["pack_id"] is None
    assert "learned_name:pack_inactive" in r["notes"]


# ------------------------------------------------------------------ suggestions


def test_a_typo_is_suggested_never_matched(rv):
    r = match(rv, {"name": "kartlu"})[0]
    assert (r["status"], r["item_id"]) == ("suggested", None)
    assert r["candidates"][0]["item_id"] == rv["potato"]
    assert names(rv) == []                                    # nothing learned from a suggestion


def test_similar_milk_with_another_fat_percentage_is_marked_differs(rv):
    r = match(rv, {"name": "PIIM 3,5% 1L"})[0]
    assert r["status"] == "suggested"
    top, second = r["candidates"][:2]
    assert (top["item_id"], top["relation"]) == (rv["milk35"], "same_name")
    assert (second["item_id"], second["relation"]) == (rv["milk25"], "differs")
    assert second["differs"] == [{"line": "3.5%", "ours": "2.5%"}]
    raw = receiving._score(receiving.name_key("PIIM 3,5% 1L"), receiving.name_key("Piim 2,5% 1 l"))
    assert second["score"] == raw - receiving.DIFFERS_PENALTY            # the mismatch costs exactly the penalty


def test_a_new_item_is_suggested_right_after_it_is_created_cache_or_not(rv):
    assert match(rv, {"name": "Hapukoor 20%"})[0]["status"] == "unknown"
    new = rv["m"].post("/api/v1/inventory/items", {"sku": "SOUR", "name": "Hapukoor 20% 0,5 kg", "kind": "ingredient",
                                                    "uom": "kg"}).json()["id"]
    assert match(rv, {"name": "Hapukoor 20%"})[0]["candidates"][0]["item_id"] == new


def test_an_ambiguous_number_is_never_a_known_match(rv):
    doc(rv, [{"item_id": rv["milk35"], "qty_micro": KG, "net_cents": 100, "vat_rate_bp": 900,
              "supplier_name": "PIIM 35% 1L", "remember_name": True}])
    assert match(rv, {"name": "PIIM 35% 1L"})[0]["status"] == "matched"
    assert match(rv, {"name": "PIIM 35,% 1L"})[0]["status"] == "suggested"


def test_nothing_close_is_unknown(rv):
    assert match(rv, {"name": "Šokolaadikook"})[0]["status"] == "unknown"


def test_the_same_input_gives_the_same_answer(rv):
    lines = [{"name": n} for n in ("kartlu", "piim 3.5", "Piim", "Kartul 25 kg", "xyz")]
    assert match(rv, *lines) == match(rv, *lines)


# ------------------------------------------------------------------ learning


def test_learning_is_audited_in_the_same_transaction_and_a_repeat_is_not(rv):
    assert doc(rv, [bag_line(rv)], "A").status_code == 201
    assert doc(rv, [bag_line(rv, name="Kartul pestud 25 KG")], "B").status_code == 201   # same key
    assert names(rv) == [(rv["sup"], "kartul pestud 25 kg", rv["potato"], rv["bag"])]
    with rv["app"].state.session_factory() as s:
        ev = [(e.event, e.staff_id) for e in s.scalars(select(AuthEvent).where(
            AuthEvent.event == "stock.supplier_name_learned"))]
    assert ev == [("stock.supplier_name_learned", "juhataja")]


def test_without_remember_nothing_is_learned_but_the_line_keeps_the_supplier_text(rv):
    r = doc(rv, [bag_line(rv, remember=False, supplier_code="KART-25")])
    assert r.status_code == 201
    ln = r.json()["lines"][0]
    assert (ln["supplier_name"], ln["supplier_code"]) == ("KARTUL PESTUD 25KG", "KART-25")
    assert names(rv) == []


def test_re_pointing_a_name_changes_the_next_match_not_the_old_document(rv):
    first = doc(rv, [{"item_id": rv["milk25"], "qty_micro": KG, "net_cents": 100, "vat_rate_bp": 900,
                      "supplier_name": "PIIM", "remember_name": True}], "A").json()
    doc(rv, [{"item_id": rv["milk35"], "qty_micro": KG, "net_cents": 100, "vat_rate_bp": 900,
              "supplier_name": "PIIM", "remember_name": True}], "B")
    assert match(rv, {"name": "piim"})[0]["item_id"] == rv["milk35"]
    old = rv["m"].get("/api/v1/inventory/documents").json()
    assert next(d for d in old if d["id"] == first["id"])["lines"][0]["item_id"] == rv["milk25"]
    with rv["app"].state.session_factory() as s:
        ev = [e.detail for e in s.scalars(select(AuthEvent).where(AuthEvent.event == "stock.supplier_name_learned")
                                          .order_by(AuthEvent.id))]
    assert '"was": null' in ev[0] and f'"was": {{"item": {rv["milk25"]}, "pack": null}}' in ev[1]


@pytest.mark.parametrize("bad, why", [
    ({"supplier_name": "", "remember_name": True}, "needs that name"),
    ({"supplier_name": " .. ", "remember_name": True}, "needs that name"),
    ({"remember_name": True}, "needs that name"),
])
def test_remembering_needs_a_real_name(rv, bad, why):
    r = doc(rv, [{"item_id": rv["potato"], "qty_micro": KG, "net_cents": 1, "vat_rate_bp": 0, **bad}])
    assert r.status_code == 422 and why in r.json()["message"], r.text
    assert names(rv) == []


def test_two_lines_teaching_one_name_two_things_are_refused_and_nothing_is_saved(rv):
    r = doc(rv, [bag_line(rv), bag_line(rv, pack_id=None, pack_count=None, qty_micro=KG)])
    assert r.status_code == 422 and "different items" in r.json()["message"]
    assert names(rv) == [] and rv["m"].get("/api/v1/inventory/documents").json() == []


def test_a_duplicate_document_teaches_nothing(rv):
    assert doc(rv, [bag_line(rv, remember=False)], "X").status_code == 201
    assert doc(rv, [bag_line(rv)], "X").status_code == 409
    assert names(rv) == []


@pytest.mark.parametrize("field, size", [("supplier_name", 201), ("supplier_code", 65)])
def test_the_schema_refuses_too_long_supplier_text(rv, field, size):
    assert doc(rv, [bag_line(rv, remember=False, **{field: "x" * size})]).status_code == 422


def test_match_input_limits(rv):
    m = rv["m"]
    assert m.post("/api/v1/inventory/receiving/match", {"supplier_id": rv["sup"], "lines": []}).status_code == 422
    assert m.post("/api/v1/inventory/receiving/match",
                  {"supplier_id": rv["sup"], "lines": [{"name": "x"}] * 2001}).status_code == 422
    assert m.post("/api/v1/inventory/receiving/match",
                  {"supplier_id": 999_999, "lines": [{"name": "x"}]}).status_code == 404


def test_the_supplier_name_list_shows_who_confirmed_what(rv):
    doc(rv, [bag_line(rv)])
    out = rv["m"].get(f"/api/v1/inventory/suppliers/{rv['sup']}/names").json()
    assert [(x["key"], x["item_id"], x["pack_id"], x["confirmed_by"]) for x in out] == [
        ("kartul pestud 25 kg", rv["potato"], rv["bag"], "juhataja")]


def test_another_tenant_sees_and_learns_nothing_from_us(rv, b):
    doc(rv, [bag_line(rv)])
    mb = b.as_role("manager")
    assert mb.post("/api/v1/inventory/receiving/match",
                   {"supplier_id": rv["sup"], "lines": [{"name": "KARTUL PESTUD 25KG"}]}).status_code == 404
    assert mb.get(f"/api/v1/inventory/suppliers/{rv['sup']}/names").status_code == 404
    sup = mb.post("/api/v1/inventory/suppliers", {"code": "FARM", "name": "Talu"}).json()["id"]
    r = mb.post("/api/v1/inventory/receiving/match", {"supplier_id": sup, "lines": [
        {"name": "KARTUL PESTUD 25KG", "barcode": "4740000000017", "code": "KART-25"}]}).json()[0]
    assert (r["status"], r["candidates"]) == ("unknown", [])


def test_the_database_refuses_an_empty_key_and_a_second_row_for_one_name(rv):
    from datetime import datetime, timezone

    from sqlalchemy.exc import IntegrityError

    now = datetime(2026, 3, 10, tzinfo=timezone.utc)
    with rv["app"].state.session_factory() as s:
        s.add(SupplierItemName(tenant_id="t-a", supplier_id=rv["sup"], name_key="", name="x", item_id=rv["potato"],
                               confirmed_by="x", confirmed_at=now))
        with pytest.raises(IntegrityError):
            s.commit()
    with rv["app"].state.session_factory() as s:
        for _ in range(2):
            s.add(SupplierItemName(tenant_id="t-a", supplier_id=rv["sup"], name_key="k", name="k",
                                   item_id=rv["potato"], confirmed_by="x", confirmed_at=now))
        with pytest.raises(IntegrityError):
            s.commit()


@pytest.mark.skipif(not os.environ.get("AXAR_TEST_PG"), reason="PostgreSQL only (set AXAR_TEST_PG)")
def test_the_app_role_cannot_rename_rekey_or_delete_a_learned_name(rv):
    from sqlalchemy.exc import ProgrammingError

    from test_postgres import app_conn

    doc(rv, [bag_line(rv)])
    for sql in ("UPDATE supplier_item_names SET name_key = 'x'", "UPDATE supplier_item_names SET supplier_id = 1",
                "UPDATE supplier_item_names SET confirmed_by = 'x'", "DELETE FROM supplier_item_names"):
        with app_conn(rv["app"], "t-a") as c:
            with pytest.raises(ProgrammingError, match="permission denied"):
                c.execute(text(sql))
    with app_conn(rv["app"], "t-a") as c:
        assert c.execute(text("UPDATE supplier_item_names SET item_id = item_id, pack_id = pack_id")).rowcount == 1
    with app_conn(rv["app"], "t-b") as c:   # RLS: another tenant's session sees no rows
        assert c.execute(select(func.count()).select_from(SupplierItemName)).scalar() == 0
