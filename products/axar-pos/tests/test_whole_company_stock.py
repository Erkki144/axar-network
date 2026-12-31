"""F125 (owner 27.12: managers belong to a place): what holds in every place is changed only by a whole-company manager.

``test_every_stock_write_is_sorted`` makes whoever adds a new save decide whose it is."""

from __future__ import annotations

import inspect
import re

from axar_pos import catering_drafts, catering_menus, catering_offers
from test_auth import settings, shop, world  # noqa: F401  (fixtures)
from test_office_places import manager_office
from test_own_place_costs import KG, I, ok, three  # noqa: F401  (fixture)

# These check whose warehouse or paper it is,
OWN_PLACE = re.compile(r"_own_(warehouse|count|purchase_document|credit)\(|who\.visible_locations\(\)")
# these add something new and change nothing for the others,
NEW = {"POST /items", "POST /item-groups", "POST /items/{item_id}/packs", "POST /suppliers"}
# and these only ask.
ASKS = {"POST /receiving/match", "POST /recipes/preview", "POST /items/{item_id}/used-in/preview"}
# Catering asks the same in its own files: the place of the event, or the whole company.
IN_FILE = {"POST /catering/menus": catering_menus.save, "POST /catering/offers": catering_offers.save,
           "POST /catering/offers/look": catering_drafts._scope,           # only asks, about events of the own place
           "POST /catering/offers/{offer_id}/marks": catering_offers.mark}


def writes(app):
    for r in app.routes:
        for method in getattr(r, "methods", None) or ():
            if method not in ("GET", "HEAD") and r.path.startswith(I + "/"):
                yield f"{method} {r.path.removeprefix(I)}", inspect.getsource(r.endpoint)


def test_every_stock_write_is_sorted(world):  # noqa: F811
    left = {name for name, code in writes(world.app) if "tenant_wide(who)" not in code and not OWN_PLACE.search(code)}
    for path, work in IN_FILE.items():
        assert re.search(r"visible_locations\(\)|_seen\(s, who", inspect.getsource(work)), path
    assert left == NEW | ASKS | set(IN_FILE), "is it for one place or for all? all: tenant_wide(who); else add it above"


def shared(k):
    a = k["adm"]
    k["salt"] = ok(a.post(f"{I}/items", {"name": "Sool", "kind": "ingredient", "uom": "kg"}))["id"]
    k["group"] = ok(a.post(f"{I}/item-groups", {"name": "Lihad", "parent_id": None}))["id"]
    k["pack"] = ok(a.post(f"{I}/items/{k['meat']}/packs", {"name": "Kast", "qty_micro": 5 * KG}))["id"]
    used = ok(a.get(f"{I}/items/{k['meat']}/used-in"))["recipes"]
    line = {"recipe_id": used[0]["recipe_id"], "item_id": k["salt"], "qty_micro": KG}
    lines = [{"item_id": k["salt"], "qty_micro": KG}]
    return [("post", f"/items/{k['meat']}/used-in", {"lines": [line]}),     # first: the others make new recipes
            ("post", "/recipes", {"product_id": k["product"], "valid_from": "2026-01-01", "yield_micro": KG, "lines": lines}),
            ("post", "/recipes", {"output_item_id": k["pie"], "valid_from": "2026-01-01", "yield_micro": KG, "lines": lines}),
            ("put", f"/item-groups/{k['group']}", {"name": "Muu", "parent_id": None}),
            ("post", "/items/regroup", {"item_ids": [k["meat"]], "group_id": k["group"]}),
            ("put", f"/packs/{k['pack']}", {"active": False})]


def seen(k):
    a = k["adm"]
    return [ok(a.get(I + x)) for x in (f"/recipes?product_id={k['product']}", f"/recipes?output_item_id={k['pie']}",
                                       f"/items/{k['meat']}/used-in", "/item-groups", "/items",
                                       f"/items/{k['meat']}/packs?include_inactive=true")]


def test_a_place_manager_reads_but_does_not_change_what_holds_everywhere(three, shop, world):  # noqa: F811
    k = three
    calls = shared(k)
    before = seen(k)
    for method, path, body in calls:
        r = getattr(k["m"], method)(I + path, body)
        assert r.status_code == 403, (path, r.text)
    assert seen(k) == before
    assert ok(k["m"].get(f"{I}/recipes?product_id={k['product']}"))["lines"]
    assert len(ok(k["m"].get(f"{I}/items/{k['meat']}/used-in"))["recipes"]) == 2
    # new things are still added on the spot, and a manager of all places changes everything
    group = ok(k["m"].post(f"{I}/item-groups", {"name": "Kalad", "parent_id": None}))["id"]
    fish = ok(k["m"].post(f"{I}/items", {"name": "Lõhe", "kind": "ingredient", "uom": "kg", "group_id": group}))["id"]
    ok(k["m"].post(f"{I}/items/{fish}/packs", {"name": "Karp", "qty_micro": KG}))
    wide = manager_office(shop, world, world.staff(k["adm"], "Mari", [("manager", None)], "6274"), login="mari")
    for method, path, body in calls:
        r = getattr(wide, method)(I + path, body)
        assert r.status_code in (200, 201), (path, r.text)
