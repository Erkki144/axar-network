"""Owner 30.12: a recipe has pictures and steps, and the cook sees them on the phone together with the goods."""

from __future__ import annotations

import base64
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select

from axar_pos.models import AuthEvent, OutboxEvent
from test_allergens import I, KG, k, mark, ok, recipe  # noqa: F401  (k: a fixture)
from test_auth import settings, shop, world  # noqa: F401  (fixtures)
from test_office_places import manager_office

K = "/api/v1/kitchen"
JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDABsSFBcUERsXFhceHBsgKEIrKCUlKFE6PTBCYFVlZF9VXVtqeJmBanGQc1tdhbWGkJ6jq62rZ4C8ybqmx5moq6T/wAALCAAMABAB"
    "AREA/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcY"
    "GRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ"
    "2uHi4+Tl5ufo6erx8vP09fb3+Pn6/9oACAEBAAA/AL9FFFf/2Q==")


def part(kind: int, body: bytes) -> bytes:
    return bytes((0xFF, kind)) + (len(body) + 2).to_bytes(2) + body


def photo(n: int = 0) -> bytes:
    """A different picture for each number."""
    return JPEG[:2] + part(0xEE, bytes([n])) + JPEG[2:]


def add(cl, raw=None, thumb=JPEG, **dish):
    b = lambda x: base64.b64encode(x).decode()  # noqa: E731
    return cl.post(f"{I}/dish-pictures", {**dish, "content_b64": b(JPEG if raw is None else raw), "thumb_b64": b(thumb)})


def words(cl, version=0, steps="Keeda vesi\n\n Lisa kohv ", minutes=4, **dish):
    return cl.post(f"{I}/dish-card", {**dish, "version": version, "minutes": minutes, "steps": steps})


@pytest.fixture
def cook(shop, world):  # noqa: F811
    return world.till(shop["dev"], shop["cook"], "9164")


def dish(cl, times=1, **what):
    return ok(cl.get(f"{K}/dish?times={times}&" + "&".join(f"{a}={b}" for a, b in what.items())))


def test_the_office_writes_it_and_the_cook_sees_it_with_the_goods(k, cook):  # noqa: F811
    a, p = k["a"], {"product_id": k["product"]}
    assert ok(cook.get(f"{K}/dishes")) == []                          # nothing to show yet
    recipe(a, [k["flour"], k["butter"]], output_item_id=k["dough"], yield_micro=2 * KG)
    ok(a.post(f"{I}/recipes", {"valid_from": "2026-01-01", "yield_micro": KG, **p, "lines": [
        {"item_id": k["dough"], "qty_micro": 80_000}, {"item_id": k["salt"], "qty_micro": 5_000, "loss_bp": 2000}]}))
    saved = ok(words(a, **p))
    assert (saved["version"], saved["steps"], saved["minutes"]) == (1, "Keeda vesi\nLisa kohv", 4)
    first, second = ok(add(a, photo(1), **p))["pictures"], ok(add(a, photo(2), **p))["pictures"]
    assert second == [*first, second[1]]

    d = dish(cook, 12, **p)
    assert (d["name"], d["times"], d["minutes"], d["steps"], d["pictures"]) == ("Kohv", 12, 4, ["Keeda vesi", "Lisa kohv"], second)
    assert [(g["name"], g["qty_micro"], g["take_micro"], g["made"]) for g in d["goods"]] == [
        ("Tainas", 960_000, None, True), ("Sool", 48_000, 60_000, False)]           # 5 g is taken for each portion, 4 g of it is clean
    assert d["allergens"] == {"contains": [], "known": False}         # nobody has checked the goods: never shown as free
    for g in ("flour", "salt"):
        ok(mark(a, k[g], []))
    ok(mark(a, k["butter"], ["milk"]))
    assert dish(cook, **p)["allergens"] == {"contains": ["milk"], "known": True}
    assert not [w for w in ("cost", "price", "cents", "margin") if w in json.dumps(d)]

    dough = dish(cook, 3, output_item_id=k["dough"])                  # from the dish to what is made for it
    assert (dough["name"], dough["makes_micro"], dough["makes_uom"], dough["allergens"]) == (
        "Tainas", 6 * KG, "kg", {"contains": ["milk"], "known": True})
    assert [(g["name"], g["qty_micro"]) for g in dough["goods"]] == [("Jahu", 300_000), ("Või", 300_000)]
    assert [(x["name"], x["picture"], x["steps"]) for x in ok(cook.get(f"{K}/dishes"))] == [("Kohv", second[0], True), ("Tainas", None, False)]


def test_the_picture_a_phone_took_loses_what_the_phone_wrote_beside_it(k, cook):  # noqa: F811
    a, p = k["a"], {"product_id": k["product"]}
    raw = JPEG[:2] + part(0xE1, b"Exif\0\0SECRET-PLACE") + part(0xFE, b"SECRET-OWNER") + JPEG[2:] + b"SECRET-TAIL"
    [one] = ok(add(a, raw, raw, **p))["pictures"]
    for cl, base in ((cook, f"{K}/pictures"), (a, f"{I}/dish-pictures")):
        for small in ("false", "true"):
            r = cl.get(f"{base}/{one}?small={small}")
            assert (r.status_code, r.content, r.headers["content-type"]) == (200, JPEG, "image/jpeg")
            assert r.headers["x-content-type-options"] == "nosniff" and "private" in r.headers["cache-control"]


@pytest.mark.parametrize("raw", [b"", b"<svg onload=alert(1)>", b"\x89PNG\r\n\x1a\n" + b"0" * 40, JPEG[:-2], b"\xff\xd8\xff\xd9",
                                 JPEG[:2] + b"\xff\xe1\xff\xff" + JPEG[2:], JPEG[:2] + JPEG[-60:], b"\xff\xd8" + b"\xff" * 5000 + b"\xff\xd9",
                                 JPEG.replace(b"\x00\x0c\x00\x10", b"\x20\x00\x20\x00")])
def test_what_is_not_a_picture_is_refused(k, raw):  # noqa: F811
    p = {"product_id": k["product"]}
    assert add(k["a"], raw, **p).status_code == 422
    assert add(k["a"], JPEG, raw, **p).status_code == 422
    assert ok(k["a"].get(f"{I}/dish-card?product_id={k['product']}"))["pictures"] == []


def test_a_double_press_two_people_and_the_order_of_pictures(k, world):  # noqa: F811
    a, p = k["a"], {"product_id": k["product"]}
    ids = ok(add(a, photo(1), **p))["pictures"]
    again = add(a, photo(1), **p)
    assert (again.status_code, again.json()["pictures"]) == (200, ids)              # sent again after a lost answer
    for n in range(2, 9):
        ids = ok(add(a, photo(n), **p))["pictures"]
    assert len(ids) == 8 and add(a, photo(9), **p).status_code == 409
    ok(a.post(f"{I}/dish-pictures/{ids[5]}/first", {}))
    ok(a.post(f"{I}/dish-pictures/{ids[5]}/first", {}))
    ok(a.post(f"{I}/dish-pictures/{ids[0]}/remove", {}))
    assert a.post(f"{I}/dish-pictures/{ids[0]}/remove", {}).status_code == 404
    assert ok(a.get(f"{I}/dish-card?product_id={k['product']}"))["pictures"] == [ids[5], *ids[1:5], *ids[6:]]

    assert ok(words(a, **p))["version"] == 1
    assert ok(words(a, **p))["version"] == 1                                        # the same words again
    assert words(a, steps="Teisiti", **p).status_code == 409                        # written over what somebody else wrote
    assert ok(words(a, 1, "Teisiti", None, **p))["version"] == 2
    with world.app.state.session_factory() as s:
        events = list(s.scalars(select(AuthEvent.event).where(AuthEvent.event.like("stock.dish_%")).order_by(AuthEvent.id)))
    assert events == ["stock.dish_picture_added"] * 8 + ["stock.dish_picture_first"] * 2 + ["stock.dish_picture_removed"] + ["stock.dish_card_saved"] * 2


def test_who_may(k, shop, world, cook):  # noqa: F811
    a, p = k["a"], {"product_id": k["product"]}
    [one] = ok(add(a, **p))["pictures"]
    place = manager_office(shop, world, shop["manager"])
    assert ok(place.get(f"{I}/dish-card?product_id={k['product']}"))["pictures"] == [one]
    for cl, code in ((place, 403), (cook, 403), (shop["till"], 403), (world.admin(tenant="t-b"), 404)):
        assert add(cl, photo(3), **p).status_code == code
        assert words(cl, **p).status_code == code
        assert cl.post(f"{I}/dish-pictures/{one}/first", {}).status_code == code
        assert cl.post(f"{I}/dish-pictures/{one}/remove", {}).status_code == code
    other = world.admin(tenant="t-b")
    assert other.get(f"{I}/dish-pictures/{one}").status_code == 404
    assert other.get(f"{I}/dish-card?product_id={k['product']}").status_code == 404
    assert cook.get(f"{K}/dish").status_code == cook.get(f"{K}/dish?product_id=1&output_item_id=1").status_code == 422
    assert cook.get(f"{K}/dish?product_id=999999").status_code == 404
    assert ok(cook.get(f"{K}/events")) == []


def test_a_variant_is_made_as_its_base_until_it_has_its_own(k, cook):  # noqa: F811
    a, base = k["a"], k["product"]
    recipe(a, [k["salt"]], product_id=base)
    ok(words(a, product_id=base))
    r = a.post(f"/api/v1/catalog/products/{base}/variants", {"label": "väike", "base_price_cents": 150})
    v = ok(r)["product"]["id"]
    d = dish(cook, product_id=v)
    assert (d["steps"], [g["name"] for g in d["goods"]]) == (["Keeda vesi", "Lisa kohv"], ["Sool"])
    ok(words(a, steps="Omamoodi", product_id=v))
    assert dish(cook, product_id=v)["steps"] == ["Omamoodi"]
    assert len(ok(cook.get(f"{K}/dishes"))) == 2


def test_two_people_add_the_first_picture_at_the_same_moment(k):  # noqa: F811
    p = {"product_id": k["product"]}
    with ThreadPoolExecutor(4) as pool:
        codes = [r.status_code for r in pool.map(lambda n: add(k["a"], photo(n), **p), range(4))]
    assert codes == [201] * 4
    assert len(set(ok(k["a"].get(f"{I}/dish-card?product_id={k['product']}"))["pictures"])) == 4


def test_the_picture_stands_on_the_button_of_every_till_and_the_tills_are_told(k, shop, world, cook):  # noqa: F811
    a, base, till = k["a"], k["product"], shop["till"]
    tile = lambda pid=base: next(p for p in ok(till.get("/api/v1/products")) if p["id"] == pid)["picture"]  # noqa: E731

    def told():
        with world.app.state.session_factory() as s:
            return sum(json.loads(e.payload)["product_id"] == base if isinstance(e.payload, str) else e.payload["product_id"] == base
                       for e in s.scalars(select(OutboxEvent).where(OutboxEvent.type == "catalog.product.changed")))
    assert tile() is None
    n = told()
    one, two = ok(add(a, photo(1), product_id=base))["pictures"][0], ok(add(a, photo(2), product_id=base))["pictures"][1]
    assert (tile(), told()) == (one, n + 2)
    add(a, photo(1), product_id=base)                                              # the same press again changes nothing
    assert told() == n + 2
    assert till.get(f"{K}/pictures/{one}?small=true").content == JPEG              # the till itself may read it
    ok(a.post(f"{I}/dish-pictures/{two}/first", {}))
    assert (tile(), told()) == (two, n + 3)
    ok(a.post(f"{I}/dish-pictures/{two}/remove", {}))
    assert (tile(), told()) == (one, n + 4)
    ok(a.post(f"{I}/dish-pictures/{one}/remove", {}))
    assert (tile(), told()) == (None, n + 5)
