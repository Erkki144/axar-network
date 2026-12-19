"""PRODUCT CORE G1: the stock classification tree (raw materials, semi-finished, resale, packaging).

Deterministic master-data rules, no AI:
- a group has a name (1..100 after trimming); sibling names are unique (case-insensitive);
- a group is never moved under itself or its own subtree; the tree is at most MAX_DEPTH deep;
- a group is archived, never deleted, and only when no active item and no active subgroup is in it;
  a group is re-activated only under an active parent;
- an item sits in at most one group; moving items is master data only: no stock movement, no value,
  SKU unchanged; a preview returns exactly what a move would change and writes nothing;
- the caller writes the audit row (was/now) and commits, like every other inventory service;
- concurrency (PRIME 19.12): a tree change (create, rename, re-parent, archive) holds the tenant's tree
  lock exclusively, putting items into a group holds it shared - so an archive and a move into the
  same group, or two opposite re-parents, run one after the other and the second sees the first.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select, text

from .inventory import InvalidInventory
from .models import Item, ItemGroup
from .services import Conflict, NotFound

MAX_DEPTH = 6
MAX_MOVE = 1000
_TREE_LOCK = 0x4731                      # advisory lock class "G1"; the object is hashtext(tenant)


def tree_lock(s, tenant_id: str, *, shared: bool) -> None:
    """Transaction-scoped tree lock (PostgreSQL). Exclusive for tree changes, shared for putting items
    into groups. Taken BEFORE the rules are checked; the checks then read committed state. SQLite
    serialises writers itself (one writer at a time, a stale reader cannot commit a write)."""
    if s.get_bind().dialect.name != "postgresql":
        return
    fn = "pg_advisory_xact_lock_shared" if shared else "pg_advisory_xact_lock"
    s.execute(text(f"SELECT {fn}(:c, hashtext(:t))"), {"c": _TREE_LOCK, "t": tenant_id})


def active_group_for_items(s, tenant_id: str, group_id: int) -> ItemGroup:
    """The group items are about to be put into, checked under the shared tree lock."""
    tree_lock(s, tenant_id, shared=True)
    g = s.scalar(select(ItemGroup).where(ItemGroup.tenant_id == tenant_id, ItemGroup.id == group_id)
                 .execution_options(populate_existing=True))
    if g is None:
        raise NotFound("item group not found")
    if not g.active:
        raise InvalidInventory("the group is archived")
    return g


def _all(s, tenant_id: str) -> dict[int, ItemGroup]:
    return {g.id: g for g in s.scalars(select(ItemGroup).where(ItemGroup.tenant_id == tenant_id)
                                       .execution_options(populate_existing=True))}


def _path(groups: dict[int, ItemGroup], gid: int | None) -> list[ItemGroup]:
    out, seen = [], set()
    while gid is not None and gid not in seen:
        seen.add(gid)
        g = groups[gid]
        out.append(g)
        gid = g.parent_id
    return list(reversed(out))


def subtree(s, tenant_id: str, group_id: int) -> set[int]:
    groups = _all(s, tenant_id)
    if group_id not in groups:
        raise NotFound("item group not found")
    kids: dict[int | None, list[int]] = {}
    for g in groups.values():
        kids.setdefault(g.parent_id, []).append(g.id)
    out, todo = set(), [group_id]
    while todo:
        gid = todo.pop()
        if gid not in out:
            out.add(gid)
            todo.extend(kids.get(gid, []))
    return out


def list_groups(s, tenant_id: str) -> list[dict]:
    groups = _all(s, tenant_id)
    counts = dict(s.execute(select(Item.group_id, func.count(Item.id))
                            .where(Item.tenant_id == tenant_id, Item.active.is_(True), Item.group_id.is_not(None))
                            .group_by(Item.group_id)).all())
    rows = []
    for g in groups.values():
        rows.append({"id": g.id, "parent_id": g.parent_id, "name": g.name, "sort": g.sort, "active": g.active,
                     "path": " › ".join(x.name for x in _path(groups, g.id)), "item_count": counts.get(g.id, 0)})
    return sorted(rows, key=lambda r: (r["path"].casefold(), r["id"]))


def group_out(g: ItemGroup) -> dict:
    return {"id": g.id, "parent_id": g.parent_id, "name": g.name, "sort": g.sort, "active": g.active}


def save_group(s, tenant_id: str, *, name: str, parent_id: int | None, sort: int = 0, active: bool = True,
               group_id: int | None = None, actor: str, now: datetime) -> tuple[ItemGroup, dict | None]:
    """Create or change a group. Returns (group, what it was before or None for a new one)."""
    name = (name or "").strip()
    if not name or len(name) > 100:
        raise InvalidInventory("a group name is 1 to 100 characters")
    tree_lock(s, tenant_id, shared=False)
    groups = _all(s, tenant_id)
    g = None
    if group_id is not None:
        g = groups.get(group_id)
        if g is None:
            raise NotFound("item group not found")
    if parent_id is not None:
        if parent_id not in groups:
            raise NotFound("parent group not found")
        chain = _path(groups, parent_id)
        if g is not None and any(x.id == g.id for x in chain):
            raise InvalidInventory("a group cannot be moved under itself")
        if active and not groups[parent_id].active:
            raise InvalidInventory("the parent group is archived")
        depth_below = 0
        if g is not None:                                    # the moved group brings its subtree along
            sub = subtree(s, tenant_id, g.id)
            depth_below = max(len(_path(groups, x)) - len(_path(groups, g.id)) for x in sub)
        if len(chain) + 1 + depth_below > MAX_DEPTH:
            raise InvalidInventory(f"groups go at most {MAX_DEPTH} levels deep")
    key = name.casefold()
    for other in groups.values():
        if other.parent_id == parent_id and other.name.casefold() == key and (g is None or other.id != g.id):
            raise Conflict("a group with this name already exists here")
    was = None
    if g is None:
        g = ItemGroup(tenant_id=tenant_id, parent_id=parent_id, name=name, sort=sort, active=active,
                      changed_by=actor, changed_at=now)
        s.add(g)
    else:
        was = group_out(g)
        if g.active and not active:
            n = s.scalar(select(func.count(Item.id)).where(Item.tenant_id == tenant_id, Item.group_id == g.id,
                                                          Item.active.is_(True)))
            if n:
                raise Conflict(f"the group still has {n} active items; move them first")
            if any(x.parent_id == g.id and x.active for x in groups.values()):
                raise Conflict("the group still has active subgroups; archive or move them first")
        g.parent_id, g.name, g.sort, g.active, g.changed_by, g.changed_at = parent_id, name, sort, active, actor, now
    s.flush()
    return g, was


def move_items(s, tenant_id: str, item_ids: list[int], group_id: int | None, *, preview: bool) -> list[dict]:
    """Put items into ``group_id`` (None = ungrouped). Returns the changes {item, sku, name, from, to};
    items already there are left out. ``preview`` returns the same list and writes nothing."""
    ids = list(dict.fromkeys(item_ids))
    if not ids or len(ids) > MAX_MOVE:
        raise InvalidInventory(f"choose 1 to {MAX_MOVE} items")
    if group_id is not None:
        try:
            active_group_for_items(s, tenant_id, group_id)
        except InvalidInventory:
            raise InvalidInventory("the target group is archived") from None
    items = list(s.scalars(select(Item).where(Item.tenant_id == tenant_id, Item.id.in_(ids)).with_for_update()))
    if len(items) != len(ids):
        raise NotFound("item not found")
    changes = [{"item": it.id, "sku": it.sku, "name": it.name, "from": it.group_id, "to": group_id}
               for it in sorted(items, key=lambda x: x.id) if it.group_id != group_id]
    if not preview:
        for it in items:
            it.group_id = group_id
        s.flush()
    return changes


def check_new_item_group(s, tenant_id: str, group_id: int | None) -> None:
    if group_id is not None:
        active_group_for_items(s, tenant_id, group_id)
