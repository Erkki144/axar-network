"""CAT-3: the offer a client gets (#408): options side by side, extra fees, advance, versions, acceptance."""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from axar_pos.models import CateringOfferMark, CateringOfferRevision
from test_catering_drafts import P, counts, request
from test_inventory import deliver, inv, recipe  # noqa:F401

TERMS = {"valid_until": "2026-03-18", "advance_bp": 3000, "advance_until": "2026-03-15"}


def event(inv, n=1, price=4340, guests=96, **more):
    r = inv["m"].post(P + "/drafts", request(inv, key=f"offer-draft-{n:03}", guests=guests,
        lines=[{"product_id": inv["supp"], "count": 1, "section": "main", "proposed_unit_gross_cents": price}], **{"event_date": "2026-03-20", **more}))
    assert r.status_code == 201, r.text
    return r.json()


def ask(*events, key="offer-request-1", **more):
    return {"request_key": key, "expected_revision": 0, "options": [{"draft_id": d["draft_id"], "revision": d["revision"]} for d in events],
            "client": {"name": "Näidis OÜ", "contact": "Mari Näidis"}, "seller": {"name": "Demo kohvik OÜ", "vat_no": "EE000000000"},
            "fees": [{"name": "Teenindus", "gross_cents": 29760}], **TERMS, **more}


def said(kind, revision=1, key="offer-mark-1", on="2026-03-10", **more):
    return {"revision": revision, "request_key": key, "kind": kind, "on_date": on, **more}


@pytest.fixture
def goods(inv):
    deliver(inv); recipe(inv)
    return inv


def saved(goods, *events, **more):
    r = goods["m"].post(P + "/offers", ask(*events, **more))
    assert r.status_code == 201, r.text
    return r.json()


def test_the_sums_of_the_reference_event(goods):
    """#408: 96 guests at 35 € net and 240 € of service = 3 600 € net, 4 464 € with VAT, 30 % in advance."""
    before, d = counts(goods), event(goods)
    out = saved(goods, d)
    [o] = out["sheet"]["options"]
    assert (o["net_cents"], o["vat_cents"], o["gross_cents"]) == (360000, 86400, 446400)
    assert (o["advance_cents"], o["balance_cents"]) == (133920, 312480)
    assert sum(v["net_cents"] + v["vat_cents"] for v in o["vat"]) == o["gross_cents"]
    assert o["menu_gross_cents"] + sum(f["gross_cents"] for f in out["sheet"]["fees"]) == o["gross_cents"]
    assert out["internal"]["options"][0]["result_cents"] == d["estimate"]["estimated_result_cents"] + 24000
    assert (out["number"], out["revision"], out["state"]) == ("P2026-0001", 1, "draft")
    assert counts(goods) == before                                      # no sale, no stock, no event
    # What the client reads is named key by key: a new one is a decision, not an accident.
    assert set(out["sheet"]) == {"client", "seller", "valid_until", "starts", "ends", "venue", "service", "intro", "terms", "advance_bp",
                                 "advance_until", "balance_days", "company", "place", "event_date", "fees", "options"}
    assert set(o) == {"draft_id", "title", "guests", "sections", "menu_gross_cents", "menu_gross_per_guest_cents", "vat", "gross_cents",
                      "vat_cents", "net_cents", "advance_cents", "balance_cents"}
    text = json.dumps(out["sheet"])
    assert not [w for w in ("cost", "margin", "result", "goods", "recipe", "created_by", "missing") if w in text]


def test_two_options_stand_side_by_side_and_the_client_takes_one(goods):
    a, b = event(goods, 1), event(goods, 2, price=5000, title="Rikkalikum")
    out = saved(goods, a, b, fees=[])
    assert [o["gross_cents"] for o in out["sheet"]["options"]] == [96 * 4340, 96 * 5000]
    url = P + f"/offers/{out['offer_id']}/marks"
    assert goods["m"].post(url, said("sent")).json()["state"] == "sent"
    for wrong in ({}, {"draft_id": a["draft_id"]}, {"draft_id": "0" * 36, "person": "Mari"}):
        assert goods["m"].post(url, said("accepted", key="offer-mark-2", **wrong)).status_code == 409
    yes = said("accepted", key="offer-mark-3", draft_id=b["draft_id"], person="Mari Näidis")
    r = goods["m"].post(url, yes)
    assert (r.status_code, r.json()["state"], r.json()["marks"][0]["person"]) == (201, "accepted", "Mari Näidis")
    assert goods["m"].post(url, yes).status_code == 200                 # the same press
    assert goods["m"].post(url, {**yes, "request_key": "offer-mark-4"}).status_code == 200      # said again: still one acceptance
    assert goods["m"].post(url, said("accepted", key="offer-mark-5", draft_id=a["draft_id"], person="Mari")).status_code == 409
    assert goods["m"].post(url, said("declined", key="offer-mark-6")).status_code == 409
    with goods["app"].state.session_factory() as s:
        assert s.query(CateringOfferMark).filter_by(kind="accepted").count() == 1
    rows = {x["draft_id"]: x["offer"] for x in goods["m"].get(P + "/drafts").json()}
    assert rows[a["draft_id"]]["client"] == rows[b["draft_id"]]["client"] == out["sheet"]["client"]["name"]
    listed = {x["draft_id"]: x["gross_cents"] for x in goods["m"].get(P + "/drafts").json()}
    assert [listed[a["draft_id"]], listed[b["draft_id"]]] == [o["gross_cents"] for o in out["sheet"]["options"]]        # no fees: the same sum
    assert (rows[b["draft_id"]]["state"], rows[b["draft_id"]]["chosen"], rows[a["draft_id"]]["chosen"]) == ("accepted", True, False)
    k = goods["m"].get(P + f"/offers/{out['offer_id']}/kitchen?draft_id={b['draft_id']}").json()
    assert k["confirmed"] and k["sections"][0]["lines"][0]["quantity"] == 96
    assert not [w for w in ("cents", "cost", "seller", "terms") if w in json.dumps(k)]


def test_what_was_accepted_stays_and_a_change_needs_a_reason_and_a_new_yes(goods):
    first = event(goods, guests=80)
    out = saved(goods, first)
    url = P + f"/offers/{out['offer_id']}"
    assert goods["m"].post(url + "/marks", said("accepted", draft_id=first["draft_id"], person="Mari")).status_code == 201
    was = goods["m"].get(url + "?revision=1").json()
    r = goods["m"].post(P + "/drafts", request(goods, key="offer-draft-more", ident=first["draft_id"], revision=1, guests=96, event_date="2026-03-20",
        lines=[{"product_id": goods["supp"], "count": 1, "section": "main", "proposed_unit_gross_cents": 4340}]))
    more = r.json()
    assert goods["m"].get(url).json()["internal"]["newer"] == [{"draft_id": first["draft_id"], "revision": 2}]
    change = ask(more, key="offer-request-2", offer_id=out["offer_id"]) | {"expected_revision": 1}
    refused = goods["m"].post(P + "/offers", change)
    assert refused.status_code == 409 and "with a reason" in refused.text
    now = goods["m"].post(P + "/offers", {**change, "change_reason": "Külalisi 96"})
    assert now.status_code == 201, now.text
    now = now.json()
    assert (now["number"], now["revision"], now["state"]) == (out["number"], 2, "draft")
    assert now["sheet"]["options"][0]["gross_cents"] == 446400
    old = goods["m"].get(url + "?revision=1").json()
    assert old["state"] == "accepted" and old["sheet"] == was["sheet"] and old["sheet"]["options"][0]["guests"] == 80
    # The kitchen is not told that the new version is confirmed.
    assert goods["m"].get(url + f"/kitchen?draft_id={first['draft_id']}").json()["confirmed"] is False
    assert goods["m"].post(url + "/marks", said("accepted", 1, "offer-mark-9", draft_id=first["draft_id"], person="Mari")).status_code == 409


def test_an_offer_out_of_date_or_out_of_place_is_refused(goods, clock):
    d = event(goods)
    post = lambda **more: goods["m"].post(P + "/offers", ask(d, **more))
    assert post(valid_until="2026-03-09").status_code == 409             # over already
    assert post(valid_until="2026-03-21").status_code == 409             # after the event
    assert post(advance_until=None).status_code == 409
    assert post(options=[{"draft_id": d["draft_id"], "revision": 1}] * 2).status_code == 409
    assert post(options=[{"draft_id": d["draft_id"], "revision": 7}]).status_code == 404
    assert post(advance_bp=10001).status_code == 422
    assert post(starts="25:00").status_code == 422
    assert post(fees=[{"name": "Miinus", "gross_cents": -5}]).status_code == 422
    other = event(goods, 2, event_date="2026-03-19")
    assert goods["m"].post(P + "/offers", ask(d, other)).status_code == 409
    out = saved(goods, d)
    url = P + f"/offers/{out['offer_id']}/marks"
    yes = said("accepted", draft_id=d["draft_id"], person="Mari")
    assert goods["m"].post(url, {**yes, "on_date": "2026-03-11"}).status_code == 409     # tomorrow's answer
    clock.at += timedelta(days=30)
    assert goods["m"].post(url, {**yes, "on_date": "2026-03-19"}).status_code == 409     # answered after its last day
    assert goods["m"].post(url, {**yes, "on_date": "2026-03-17"}).status_code == 201     # answered in time, written down later


def test_the_same_press_makes_one_offer_and_two_people_do_not_overwrite(goods):
    d = event(goods)
    one = saved(goods, d)
    again = goods["m"].post(P + "/offers", ask(d))
    assert (again.status_code, again.json()) == (200, one)
    assert goods["m"].post(P + "/offers", ask(d, intro="Teine")).status_code == 409      # same key, other content
    asks = [ask(d, key=f"offer-at-once-{i}", offer_id=one["offer_id"], intro=f"Tekst {i}") | {"expected_revision": 1} for i in (1, 2)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        got = list(pool.map(lambda x: goods["m"].post(P + "/offers", x).status_code, asks))
    assert sorted(got) == [201, 409]
    with goods["app"].state.session_factory() as s:
        assert s.query(CateringOfferRevision).count() == 2
    assert saved(goods, d, key="offer-request-8")["number"] == "P2026-0002"


def test_a_new_offer_starts_with_the_seller_and_terms_of_the_last_one(goods):
    d = event(goods)
    start = lambda x: goods["m"].get(P + f"/drafts/{x['draft_id']}/offer-start").json()
    assert start(d)["seller"] == {"name": start(d)["seller"]["name"]} and start(d)["offer"] is None
    out = saved(goods, d, terms="Tühistamine 7 päeva ette.")
    b = event(goods, 2, title="Teine")
    new = start(b)
    assert new["seller"]["vat_no"] == "EE000000000" and new["terms"] == "Tühistamine 7 päeva ette." and new["advance_bp"] == 3000
    assert "client" not in new                                          # one client's name is not offered to the next
    assert [x["draft_id"] for x in new["same_day"]] == [d["draft_id"]]
    assert start(d)["offer"]["offer_id"] == out["offer_id"]


def test_allergens_are_said_only_when_checked_and_a_later_change_is_told(goods):
    d = event(goods)
    known = lambda x: x["sheet"]["options"][0]["sections"][0]["lines"][0]["allergens"]
    out = saved(goods, d)
    assert known(out) == {"contains": [], "known": False}               # nobody checked the potato: not "free of"
    item = goods["potato"]
    r = goods["m"].put(f"/api/v1/inventory/items/{item}/allergens", {"was": None, "now": ["celery"]})
    assert r.status_code == 200, r.text
    later = goods["m"].get(P + f"/offers/{out['offer_id']}").json()
    assert known(later) == known(out) and later["internal"]["allergens_changed"]
    fresh = saved(goods, d, key="offer-request-3")
    assert known(fresh) == {"contains": ["celery"], "known": True} and not fresh["internal"]["allergens_changed"]


def test_offer_storage_grants_isolation_and_protected_downgrade(goods, database_urls):
    if not database_urls[1]:
        pytest.skip("actual PostgreSQL grants/RLS require PostgreSQL")
    from sqlalchemy import text
    from sqlalchemy.exc import ProgrammingError
    from test_offline_authority import _migrate
    from test_postgres import app_conn
    d = event(goods)
    out = saved(goods, d)
    assert goods["m"].post(P + f"/offers/{out['offer_id']}/marks", said("sent")).status_code == 201
    for table in ("catering_offer_revisions", "catering_offer_marks"):
        with app_conn(goods["app"], "t-a") as conn:
            assert conn.scalar(text(f"SELECT count(*) FROM {table}")) == 1
        with app_conn(goods["app"], "t-b") as conn:
            assert conn.scalar(text(f"SELECT count(*) FROM {table}")) == 0
        for change in (f"UPDATE {table} SET revision=1", f"DELETE FROM {table}"):
            with app_conn(goods["app"], "t-a") as conn, pytest.raises(ProgrammingError, match="permission denied"):
                conn.execute(text(change))
    with pytest.raises(RuntimeError):
        _migrate(database_urls[1], "0102", down=True)


def test_the_sums_while_writing_are_the_sums_that_are_saved(goods, b):
    before, d, big = counts(goods), event(goods), event(goods, 2, price=5000)
    whole = ask(d, big)
    sums = {k: whole[k] for k in ("options", "fees", "advance_bp")}
    r = goods["m"].post(P + "/offers/look", sums)
    assert r.status_code == 200, r.text
    kept = goods["m"].post(P + "/offers", whole).json()["sheet"]
    assert r.json() == {k: kept[k] for k in ("options", "fees", "event_date")}
    assert counts(goods) == before and "result" not in r.text and "missing" not in r.text
    assert b.post(P + "/offers/look", sums).status_code == 404
    assert goods["m"].post(P + "/offers/look", {**sums, "client": {"name": "x"}}).status_code == 422


def test_an_earlier_client_and_the_course_of_a_dish_are_known_the_next_time(goods, b, clock):
    d = event(goods)
    saved(goods, d, client={"name": "Näidis OÜ", "phone": "555 0101"})
    clock.at += timedelta(minutes=1)
    saved(goods, event(goods, 2), key="offer-request-2", client={"name": "näidis oü", "phone": "555 0202"})
    begun = goods["m"].get(P + f"/drafts/{d['draft_id']}/offer-start").json()
    assert [(c["name"], c["phone"]) for c in begun["clients"]] == [("näidis oü", "555 0202")]             # one name, as it was last
    assert goods["m"].get(P + "/meta").json()["sections"] == {str(goods["supp"]): "main"}
    assert b.get(P + "/meta").json()["sections"] == {}


def test_the_picture_the_client_saw_stays_in_the_saved_offer(goods, b):
    from test_dish_cards import add, photo
    d, soup = event(goods), goods["supp"]
    line = lambda sheet: sheet["options"][0]["sections"][0]["lines"][0]  # noqa: E731
    sums = {k: ask(d)[k] for k in ("options", "fees")}
    look = lambda: line(goods["m"].post(P + "/offers/look", sums).json())["picture"]  # noqa: E731
    assert look() is None
    first = add(goods["m"], photo(1), product_id=soup).json()["pictures"][0]
    out = saved(goods, d)
    second = next(p for p in add(goods["m"], photo(2), product_id=soup).json()["pictures"] if p != first)
    assert goods["m"].post(f"/api/v1/inventory/dish-pictures/{second}/first", json={}).status_code == 200
    assert look() == second                                                                # a new offer shows today's first picture
    assert line(goods["m"].get(f"{P}/offers/{out['offer_id']}").json()["sheet"])["picture"] == first
