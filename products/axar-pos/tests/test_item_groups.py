"""PRODUCT CORE G1: the stock classification tree. SQLite and PostgreSQL (AXAR_TEST_PG).

Rules checked here (item_groups.py docstring): names, sibling uniqueness, no cycles, depth, archive
only when empty, re-activation only under an active parent, new item straight into a group, move with
an exact preview, no stock movement or value change, subtree listing, search, audit, tenant isolation.
"""

from __future__ import annotations

import json
import os

import pytest
from sqlalchemy import func, select, text

from axar_pos.models import AuthEvent, Item, ItemGroup, StockBalance, StockMovement
from test_inventory import KG, deliver, inv  # noqa: F401  (inv is a fixture)


def grp(m, name, parent=None, **kw):
    return m.post("/api/v1/inventory/item-groups", {"name": name, "parent_id": parent, **kw})


@pytest.fixture
def g(inv):
    m = inv["m"]
    dry = grp(m, "Kuivained").json()["id"]
    flour = grp(m, "Jahu", dry).json()["id"]
    dairy = grp(m, "Piimatooted").json()["id"]
    wheat = m.post("/api/v1/inventory/items", {"sku": "NISU", "name": "Nisujahu", "kind": "ingredient", "uom": "kg",
                                               "group_id": flour})
    assert wheat.status_code == 201, wheat.text
    return {**inv, "dry": dry, "flour": flour, "dairy": dairy, "wheat": wheat.json()["id"]}


def names(m, **params):
    q = "&".join(f"{k}={v}" for k, v in params.items())
    return [x["name"] for x in m.get(f"/api/v1/inventory/items?{q}").json()]


def test_tree_with_paths_counts_and_a_new_item_straight_into_its_group(g):
    rows = {r["name"]: r for r in g["m"].get("/api/v1/inventory/item-groups").json()}
    assert rows["Jahu"]["path"] == "Kuivained › Jahu"
    assert (rows["Jahu"]["item_count"], rows["Kuivained"]["item_count"]) == (1, 0)    # direct items only
    assert names(g["m"], group_id=g["dry"]) == ["Nisujahu"]                            # subtree listing
    assert names(g["m"], group_id=g["dairy"]) == []
    assert names(g["m"], ungrouped="true") == ["Kartul"]
    assert names(g["m"], q="nisu") == ["Nisujahu"]


@pytest.mark.parametrize("body, code, why", [
    ({"name": "   "}, 422, "1 to 100"),
    ({"name": "jahu", "parent": "dry"}, 409, "already exists"),                       # case-insensitive sibling
    ({"name": "X", "parent": 999_999}, 404, "parent group not found"),
])
def test_a_bad_group_is_refused(g, body, code, why):
    parent = g.get(body.get("parent"), body.get("parent"))
    r = grp(g["m"], body["name"], parent)
    assert r.status_code == code and why in r.json()["message"], r.text


def test_the_same_name_is_fine_under_another_parent(g):
    assert grp(g["m"], "Jahu", g["dairy"]).status_code == 201


def test_no_cycles_and_at_most_six_levels(g):
    m = g["m"]
    r = m.put(f"/api/v1/inventory/item-groups/{g['dry']}", {"name": "Kuivained", "parent_id": g["flour"]})
    assert r.status_code == 422 and "under itself" in r.json()["message"]
    r = m.put(f"/api/v1/inventory/item-groups/{g['dry']}", {"name": "Kuivained", "parent_id": g["dry"]})
    assert r.status_code == 422 and "under itself" in r.json()["message"]
    parent = g["flour"]                                                                 # level 2
    for lvl in range(3, 7):
        parent = grp(m, f"L{lvl}", parent).json()["id"]
    r = grp(m, "L7", parent)
    assert r.status_code == 422 and "6 levels" in r.json()["message"]
    # moving a 2-level subtree (Kuivained > Jahu > ...) under Piimatooted would make 7 levels
    r = m.put(f"/api/v1/inventory/item-groups/{g['dry']}", {"name": "Kuivained", "parent_id": g["dairy"]})
    assert r.status_code == 422 and "6 levels" in r.json()["message"]


def test_archive_only_when_empty_and_reactivate_only_under_an_active_parent(g):
    m = g["m"]
    r = m.put(f"/api/v1/inventory/item-groups/{g['flour']}", {"name": "Jahu", "parent_id": g["dry"], "active": False})
    assert r.status_code == 409 and "1 active items" in r.json()["message"]
    r = m.put(f"/api/v1/inventory/item-groups/{g['dry']}", {"name": "Kuivained", "active": False})
    assert r.status_code == 409 and "subgroups" in r.json()["message"]
    m.post("/api/v1/inventory/items/regroup", {"item_ids": [g["wheat"]], "group_id": g["dairy"]})
    for gid, name, parent in ((g["flour"], "Jahu", g["dry"]), (g["dry"], "Kuivained", None)):
        r = m.put(f"/api/v1/inventory/item-groups/{gid}", {"name": name, "parent_id": parent, "active": False})
        assert r.status_code == 200, r.text
    r = m.put(f"/api/v1/inventory/item-groups/{g['flour']}", {"name": "Jahu", "parent_id": g["dry"], "active": True})
    assert r.status_code == 422 and "archived" in r.json()["message"]
    assert grp(m, "Uus", g["dry"]).status_code == 422                          # nothing new under an archive
    r = m.post("/api/v1/inventory/items", {"sku": "RUKIS", "name": "Rukkijahu", "kind": "ingredient", "uom": "kg",
                                           "group_id": g["dry"]})
    assert r.status_code == 422 and "archived" in r.json()["message"]
    r = m.post("/api/v1/inventory/items/regroup", {"item_ids": [g["wheat"]], "group_id": g["dry"]})
    assert r.status_code == 422 and "archived" in r.json()["message"]
    assert names(m, group_id=g["dairy"]) == ["Nisujahu"]                        # the item is never lost


def test_move_preview_is_exact_and_writes_nothing_then_the_move_moves_no_stock(g):
    m = g["m"]
    deliver(g, qty=10 * KG, net=5000)                                           # stock of the potato
    with g["app"].state.session_factory() as s:
        before = (s.scalar(select(func.count(StockMovement.id))),
                  [(b.item_id, b.qty_micro, b.value_cents) for b in s.scalars(select(StockBalance))])
    body = {"item_ids": [g["potato"], g["wheat"], g["potato"]], "group_id": g["dry"]}
    pv = m.post("/api/v1/inventory/items/regroup", {**body, "preview": True})
    assert pv.status_code == 200, pv.text
    expected = [{"item": g["potato"], "sku": "POTATO", "name": "Kartul", "from": None, "to": g["dry"]},
                {"item": g["wheat"], "sku": "NISU", "name": "Nisujahu", "from": g["flour"], "to": g["dry"]}]
    assert pv.json() == {"preview": True, "changes": expected}
    assert names(m, ungrouped="true") == ["Kartul"]                             # preview wrote nothing
    done = m.post("/api/v1/inventory/items/regroup", body)
    assert done.json() == {"preview": False, "changes": expected}
    assert m.post("/api/v1/inventory/items/regroup", body).json()["changes"] == []   # again: nothing to do
    with g["app"].state.session_factory() as s:
        after = (s.scalar(select(func.count(StockMovement.id))),
                 [(b.item_id, b.qty_micro, b.value_cents) for b in s.scalars(select(StockBalance))])
        skus = {i.id: i.sku for i in s.scalars(select(Item))}
    assert after == before and skus[g["potato"]] == "POTATO"
    out = m.post("/api/v1/inventory/items/regroup", {"item_ids": [g["wheat"]], "group_id": None})
    assert out.json()["changes"][0]["to"] is None and names(m, ungrouped="true") == ["Nisujahu"]


def test_every_change_is_audited_with_what_it_was(g):
    m = g["m"]
    m.put(f"/api/v1/inventory/item-groups/{g['flour']}", {"name": "Jahud", "parent_id": g["dry"]})
    m.post("/api/v1/inventory/items/regroup", {"item_ids": [g["wheat"]], "group_id": g["dairy"]})
    m.post("/api/v1/inventory/items/regroup", {"item_ids": [g["wheat"]], "group_id": g["dairy"], "preview": True})
    pv = m.post("/api/v1/inventory/items/regroup", {"item_ids": [g["wheat"]], "group_id": g["dry"], "preview": True})
    assert len(pv.json()["changes"]) == 1                                     # a preview WITH a change ...
    with g["app"].state.session_factory() as s:
        ev = [(e.event, json.loads(e.detail)) for e in s.scalars(
            select(AuthEvent).where(AuthEvent.event.in_(("stock.item_group_saved", "stock.items_regrouped")))
            .order_by(AuthEvent.id))]
    saved = [d for e, d in ev if e == "stock.item_group_saved"]
    assert [d["now"]["name"] for d in saved] == ["Kuivained", "Jahu", "Piimatooted", "Jahud"]
    assert saved[-1]["was"]["name"] == "Jahu" and saved[0]["was"] is None
    moved = [d for e, d in ev if e == "stock.items_regrouped"]
    assert moved == [{"to": g["dairy"], "items": [{"item": g["wheat"], "was": g["flour"]}]}]   # ... writes no row


def test_bad_move_requests_are_refused(g):
    m = g["m"]
    assert m.post("/api/v1/inventory/items/regroup", {"item_ids": [], "group_id": g["dry"]}).status_code == 422
    assert m.post("/api/v1/inventory/items/regroup", {"item_ids": [999_999], "group_id": g["dry"]}).status_code == 404
    assert m.post("/api/v1/inventory/items/regroup", {"item_ids": [g["wheat"]], "group_id": 999_999}).status_code == 404


def test_another_tenant_sees_and_moves_nothing(g, b):
    mb = b.as_role("manager")
    assert mb.get("/api/v1/inventory/item-groups").json() == []
    assert mb.post("/api/v1/inventory/items/regroup", {"item_ids": [g["wheat"]], "group_id": None}).status_code == 404
    assert mb.put(f"/api/v1/inventory/item-groups/{g['dry']}", {"name": "X"}).status_code == 404
    assert mb.post("/api/v1/inventory/item-groups", {"name": "B", "parent_id": g["dry"]}).status_code == 404
    other = mb.post("/api/v1/inventory/item-groups", {"name": "B-ryhm"}).json()["id"]
    assert g["m"].post("/api/v1/inventory/items/regroup",
                       {"item_ids": [g["wheat"]], "group_id": other}).status_code == 404


def test_the_database_refuses_an_empty_name_and_a_group_as_its_own_parent(g):
    from sqlalchemy.exc import IntegrityError

    with g["app"].state.session_factory() as s:
        s.add(ItemGroup(tenant_id="t-a", name="  "))
        with pytest.raises(IntegrityError):
            s.commit()
    with g["app"].state.session_factory() as s:
        grp_row = s.get(ItemGroup, g["dry"])
        grp_row.parent_id = g["dry"]
        with pytest.raises(IntegrityError):
            s.commit()


@pytest.mark.skipif(not os.environ.get("AXAR_TEST_PG"), reason="PostgreSQL only (set AXAR_TEST_PG)")
def test_the_app_role_cannot_delete_a_group_or_rewrite_its_tenant(g):
    from sqlalchemy.exc import ProgrammingError

    from test_postgres import app_conn

    for sql in ("DELETE FROM item_groups", "UPDATE item_groups SET tenant_id = 't-b'"):
        with app_conn(g["app"], "t-a") as c:
            with pytest.raises(ProgrammingError, match="permission denied"):
                c.execute(text(sql))
    with app_conn(g["app"], "t-b") as c:                                      # RLS: another tenant sees none
        assert c.execute(text("SELECT count(*) FROM item_groups")).scalar() == 0


def test_the_service_preview_itself_writes_nothing(g):
    """Not only the API's rollback: the preview path must not touch the rows at all."""
    from axar_pos import item_groups

    with g["app"].state.session_factory() as s:
        changes = item_groups.move_items(s, "t-a", [g["wheat"]], g["dairy"], preview=True)
        assert changes and s.get(Item, g["wheat"]).group_id == g["flour"]
        s.rollback()


# ---- PRIME 19.12 (#200): two office users at once must not break the tree rules (PostgreSQL) ----

pg_only = pytest.mark.skipif(not os.environ.get("AXAR_TEST_PG"),
                             reason="row locks and concurrent transactions are PostgreSQL behaviour")


def _race(app, first, second):
    """``first`` runs in transaction 1 and is flushed, not committed. ``second`` then runs in
    transaction 2 (another thread, its own connection) and commits; transaction 1 commits 0.5 s later.
    Returns (second had to wait for the first, the error the second got or None)."""
    import time
    from concurrent.futures import ThreadPoolExecutor

    from axar_pos.db import bind_tenant

    def run_second():
        with app.state.request_factory() as s2:
            bind_tenant(s2, "t-a")
            s2.execute(text("SET LOCAL lock_timeout = '15s'"))
            try:
                second(s2)
                s2.commit()
                return None
            except Exception as e:                       # noqa: BLE001 - the error IS the result
                s2.rollback()
                return e

    with app.state.request_factory() as s1:
        bind_tenant(s1, "t-a")
        first(s1)
        s1.flush()
        with ThreadPoolExecutor(1) as ex:
            f = ex.submit(run_second)
            time.sleep(0.5)
            waited = not f.done()
            s1.commit()
            return waited, f.result(timeout=30)


def _now():
    from datetime import datetime, timezone
    return datetime(2026, 3, 10, 10, 0, tzinfo=timezone.utc)


def _archive(gid, name, parent=None):
    from axar_pos import item_groups
    return lambda s: item_groups.save_group(s, "t-a", group_id=gid, name=name, parent_id=parent, active=False,
                                            actor="test", now=_now())


def _reparent(gid, name, parent):
    from axar_pos import item_groups
    return lambda s: item_groups.save_group(s, "t-a", group_id=gid, name=name, parent_id=parent, actor="test",
                                            now=_now())


def _move(item, gid):
    from axar_pos import item_groups
    return lambda s: item_groups.move_items(s, "t-a", [item], gid, preview=False)


def _no_active_item_in_an_archived_group(app):
    with app.state.session_factory() as s:
        bad = s.execute(select(Item.sku, ItemGroup.name).join(ItemGroup, ItemGroup.id == Item.group_id)
                        .where(Item.active.is_(True), ItemGroup.active.is_(False))).all()
    assert bad == []


@pg_only
def test_archive_first_then_a_concurrent_move_into_it_is_refused(g):
    from axar_pos.inventory import InvalidInventory

    waited, err = _race(g["app"], _archive(g["dairy"], "Piimatooted"), _move(g["wheat"], g["dairy"]))
    assert waited and isinstance(err, InvalidInventory) and "archived" in str(err)
    _no_active_item_in_an_archived_group(g["app"])


@pg_only
def test_move_first_then_a_concurrent_archive_of_the_target_is_refused(g):
    from axar_pos.services import Conflict

    waited, err = _race(g["app"], _move(g["wheat"], g["dairy"]), _archive(g["dairy"], "Piimatooted"))
    assert waited and isinstance(err, Conflict) and "active items" in str(err)
    _no_active_item_in_an_archived_group(g["app"])
    assert names(g["m"], group_id=g["dairy"]) == ["Nisujahu"]


@pg_only
def test_a_new_item_cannot_land_in_a_group_archived_at_the_same_moment(g):
    from axar_pos import inventory
    from axar_pos.inventory import InvalidInventory

    def create(s):
        inventory.create_item(s, "t-a", sku="KOOR", name="Koor", kind="ingredient", uom="kg", group_id=g["dairy"])

    waited, err = _race(g["app"], _archive(g["dairy"], "Piimatooted"), create)
    assert waited and isinstance(err, InvalidInventory) and "archived" in str(err)
    _no_active_item_in_an_archived_group(g["app"])


@pg_only
def test_two_opposite_reparents_at_once_never_make_a_cycle(g):
    from axar_pos.inventory import InvalidInventory

    waited, err = _race(g["app"], _reparent(g["dry"], "Kuivained", g["dairy"]),
                        _reparent(g["dairy"], "Piimatooted", g["dry"]))
    assert waited and isinstance(err, InvalidInventory) and "under itself" in str(err)
    with g["app"].state.session_factory() as s:
        parent = dict(s.execute(select(ItemGroup.id, ItemGroup.parent_id)).all())
    for start in parent:                                   # walk up from every group: the root is reached
        seen, x = set(), start
        while x is not None:
            assert x not in seen, f"cycle through group {x}"
            seen.add(x)
            x = parent[x]
