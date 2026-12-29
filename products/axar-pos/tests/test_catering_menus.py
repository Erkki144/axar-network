"""CAT-2: named menus by course and what the client may see of a saved event."""
import json
from concurrent.futures import ThreadPoolExecutor

from axar_pos.models import CateringMenuRevision
from test_catering_drafts import P, counts, request
from test_inventory import deliver, inv, recipe  # noqa:F401


def lines(inv, **more):
    return [{"product_id": inv["supp"], "count": 1, "section": "main", **more}]


def menu(inv, **changes):
    return {"request_key": "menu-request-1", "expected_revision": 0, "name": "Rootsi laud", "lines": lines(inv), **changes}


def test_a_menu_is_saved_once_changed_as_a_new_version_and_put_away(inv):
    before = counts(inv)
    first = inv["m"].post(P + "/menus", menu(inv))
    assert first.status_code == 201, first.text
    first = first.json()
    assert (first["revision"], first["name"], first["location_id"]) == (1, "Rootsi laud", None)
    assert [(x["section"], x["count"], x["sold"]) for x in first["lines"]] == [("main", 1, True)]
    again = inv["m"].post(P + "/menus", menu(inv))                             # the same press once more
    assert (again.status_code, again.json()) == (200, first)
    assert inv["m"].post(P + "/menus", menu(inv, name="Teine")).status_code == 409      # same key, other content
    assert inv["m"].post(P + "/menus", menu(inv, request_key="menu-request-2", name="ROOTSI LAUD")).status_code == 409
    change = menu(inv, request_key="menu-request-3", menu_id=first["menu_id"], expected_revision=1, lines=lines(inv, count=2))
    assert inv["m"].post(P + "/menus", change).json()["revision"] == 2
    assert inv["m"].post(P + "/menus", {**change, "request_key": "menu-request-4"}).status_code == 409   # was based on version 1
    [now] = inv["m"].get(P + "/menus").json()
    assert (now["revision"], now["lines"][0]["count"]) == (2, 2)
    away = {**change, "request_key": "menu-request-5", "expected_revision": 2, "active": False}
    assert inv["m"].post(P + "/menus", away).status_code == 201
    assert inv["m"].get(P + "/menus").json() == []
    with inv["app"].state.session_factory() as s:
        assert s.query(CateringMenuRevision).count() == 3                      # nothing was written over
    assert counts(inv) == before


def test_two_people_change_a_menu_at_once_one_is_refused(inv):
    ident = inv["m"].post(P + "/menus", menu(inv)).json()["menu_id"]
    asks = [menu(inv, request_key=f"menu-at-once-{i}", menu_id=ident, expected_revision=1, lines=lines(inv, count=i)) for i in (2, 3)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        got = list(pool.map(lambda ask: inv["m"].post(P + "/menus", ask).status_code, asks))
    assert sorted(got) == [201, 409]
    assert inv["m"].get(P + "/menus").json()[0]["revision"] == 2


def test_a_menu_refuses_unknown_goods_courses_and_other_companies(inv, b):
    assert inv["m"].post(P + "/menus", menu(inv, lines=[{"product_id": 999999, "count": 1}])).status_code == 404
    assert inv["m"].post(P + "/menus", menu(inv, lines=lines(inv, section="snack"))).status_code == 422
    assert inv["m"].post(P + "/menus", menu(inv, name="  ")).status_code == 422
    ident = inv["m"].post(P + "/menus", menu(inv)).json()["menu_id"]
    theirs = b.as_role("manager") if hasattr(b, "as_role") else b
    listed = theirs.get(P + "/menus")
    assert listed.status_code in (200, 403) and (listed.status_code == 403 or listed.json() == [])
    r = theirs.post(P + "/menus", menu(inv, request_key="menu-theirs-1", menu_id=ident, expected_revision=1))
    assert r.status_code in (403, 404)


def test_the_client_offer_adds_up_and_tells_nothing_of_our_costs(inv):
    deliver(inv); recipe(inv)
    body = [{"product_id": inv["supp"], "count": 1, "section": "main"},
            {"product_id": inv["supp"], "count": 3, "basis": "fixed", "section": "welcome", "proposed_unit_gross_cents": 333}]
    saved = inv["m"].post(P + "/drafts", request(inv, lines=body))
    assert saved.status_code == 201, saved.text
    saved = saved.json()
    offer = inv["m"].get(P + f"/drafts/{saved['draft_id']}/offer")
    assert offer.status_code == 200, offer.text
    offer = offer.json()
    assert [s["section"] for s in offer["sections"]] == ["welcome", "main"]    # the order of the meal, not of the typing
    rows = [r for s in offer["sections"] for r in s["lines"]]
    e = saved["estimate"]
    assert sum(r["gross_cents"] for r in rows) == offer["gross_cents"] == e["gross_cents"]
    assert sum(v["net_cents"] + v["vat_cents"] for v in offer["vat"]) == offer["gross_cents"]
    assert (offer["net_cents"], offer["vat_cents"]) == (e["net_cents"], e["vat_cents"])
    # Every key is named here: a new one on the offer is a decision, not an accident.
    assert set(offer) == {"company", "place", "title", "event_date", "guests", "revision", "saved_at", "status", "sections",
                          "vat", "net_cents", "vat_cents", "gross_cents", "gross_per_guest_cents"}
    assert {k for r in rows for k in r} == {"name", "count", "basis", "quantity", "unit_gross_cents", "gross_cents"}
    text = json.dumps(offer)
    assert not [w for w in ("cost", "margin", "result", "goods", "recipe", "created_by") if w in text]
    # An older version stays as it was offered.
    request2 = request(inv, key="draft-request-009", revision=1, ident=saved["draft_id"], lines=body, guests=33)
    assert inv["m"].post(P + "/drafts", request2).status_code == 201
    assert inv["m"].get(P + f"/drafts/{saved['draft_id']}/offer?revision=1").json() == offer
    assert inv["m"].get(P + f"/drafts/{saved['draft_id']}/offer").json()["guests"] == 33


def test_events_are_listed_by_their_day_and_say_what_is_missing(inv, clock):
    from datetime import timedelta
    today = clock.at.date()
    for i, (title, days) in enumerate((("Kaugem", 9), ("Lähim", 2), ("Täna", 0))):
        r = inv["m"].post(P + "/drafts", request(inv, key=f"draft-by-day-{i}", title=title,
                                                 event_date=(today + timedelta(days=days)).isoformat(), costs={}))
        assert r.status_code == 201, r.text
    names = lambda when: [d["title"] for d in inv["m"].get(P + f"/drafts?when={when}").json()]
    assert (names("upcoming"), names("past")) == (["Täna", "Lähim", "Kaugem"], [])
    clock.at += timedelta(days=3)
    assert (names("upcoming"), names("past")) == (["Kaugem"], ["Lähim", "Täna"])
    row = inv["m"].get(P + "/drafts?when=upcoming").json()[0]
    assert row["gross_per_guest_cents"] and "labour" in row["missing_costs"]


def test_catering_menu_storage_grants_isolation_and_protected_downgrade(inv, database_urls):
    import pytest
    if not database_urls[1]:
        pytest.skip("actual PostgreSQL grants/RLS require PostgreSQL")
    from sqlalchemy import text
    from sqlalchemy.exc import ProgrammingError
    from test_offline_authority import _migrate
    from test_postgres import app_conn
    r = inv["m"].post(P + "/menus", {"request_key": "pg-menu-0001", "expected_revision": 0, "name": "Kohvipaus",
                                          "lines": [{"product_id": inv["supp"], "count": 1}]})
    assert r.status_code == 201, r.text
    with app_conn(inv["app"], "t-a") as conn:
        assert conn.scalar(text("SELECT count(*) FROM catering_menu_revisions")) == 1
    with app_conn(inv["app"], "t-b") as conn:
        assert conn.scalar(text("SELECT count(*) FROM catering_menu_revisions")) == 0
    for change in ("UPDATE catering_menu_revisions SET name='changed'", "DELETE FROM catering_menu_revisions"):
        with app_conn(inv["app"], "t-a") as conn, pytest.raises(ProgrammingError, match="permission denied"):
            conn.execute(text(change))
    with pytest.raises(RuntimeError):
        _migrate(database_urls[1], "0101", down=True)
