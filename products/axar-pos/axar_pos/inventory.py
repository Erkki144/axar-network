"""Inventory and costing (#14): supplier documents → stock → recipe/production
→ sale consumption → COGS, with reconciliation.

Rules (each has a test in ``tests/test_inventory.py``):
- Quantities are integer MICRO base units (``QTY_SCALE``); values are integer
  cents, net of recoverable VAT. No floats anywhere.
- Costing policy: moving weighted average (accepted by the owner 25 Nov, ADR-0011).
  Consuming ``q`` of ``Q`` on hand with value ``V`` costs
  ``half_up(V * q / Q)``; consuming everything costs exactly ``V`` (no
  rounding residue is ever left on an empty balance).
- Stock movements are append-only; a balance row is the locked running total
  of its movements (``reconcile`` proves it). Balances are locked FOR UPDATE
  in a fixed order (item id, warehouse id) to avoid deadlocks.
- A supplier document is posted once: unique (supplier, type, number) plus a
  draft -> posted compare-and-swap. A late invoice never re-posts quantities;
  it posts the price difference, split between the part still in stock and
  the part already consumed (COGS adjustment) — history is never rewritten.
- A menu offer consumes EITHER its recipe ingredients (made to order) OR a
  finished/resale item (e.g. batch-produced) — never both.
- Sales consume stock asynchronously via the ``stock.consume`` event consumer
  (block policy): a sale is never refused because of stock, and stock is
  never consumed twice (inbox + unique movement reference). Negative stock is
  allowed but flagged for reconciliation.
- Refunds do NOT restock automatically (food); explicit disposition later.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from .models import (
    QTY_SCALE,
    Item,
    ItemGroup,
    ItemPack,
    LateCostShare,
    Location,
    PriceVariance,
    Product,
    ProductBarcode,
    ProductionBatch, PurchaseOrder,
    ReceivingCheck,
    Recipe,
    RecipeLine,
    Register,
    SaleConsumptionPlan,
    SalesWarehouseSetting,
    StockBalance,
    StockCount,
    StockCountLine,
    StockMovement,
    StockWriteOff,
    Supplier,
    SupplierDocument,
    SupplierDocumentLine,
    SupplierInvoiceNote,
    SupplierReturn,
    Warehouse,
)
from .journal import stock_kept_by_centre
from .services import Conflict, DomainError, NotFound, keep_setting, set_stock_mode, stock_source, stock_source_at
from .stock_refs import component_ref, plan_modes, StockReferenceError
from .search_text import literal_contains

ITEM_KINDS = ("ingredient", "finished", "resale", "packaging")
UOMS = ("kg", "l", "pcs")


def muldiv(a: int, b: int, c: int) -> int:
    """``a * b / c`` rounded half away from zero; exact integers, any sign."""
    if c <= 0:
        raise ValueError("divisor must be positive")
    n = a * b
    q, r = divmod(abs(n), c)
    if 2 * r >= c:
        q += 1
    return q if n >= 0 else -q


class InvalidInventory(DomainError):
    status_code = 422
    code = "invalid_inventory"


class DuplicateDocument(Conflict):
    code = "duplicate_document"


class AlreadyPosted(Conflict):
    code = "already_posted"


class NotADraft(Conflict):
    """The document is no longer a draft: posted, or cancelled / corrected by somebody else."""
    code = "not_a_draft"


class NoteHasInvoice(Conflict):
    """The delivery note is not cancelled or corrected while an invoice stands on it."""
    code = "note_has_invoice"


# ------------------------------------------------------------- master data


def create_item(s: Session, tenant_id: str, *, sku: str | None, name: str, kind: str, uom: str,
                group_id: int | None = None, number_checked: bool = False) -> Item:
    """``number_checked``: a file has compared all its numbers with all the goods, under the same turn."""
    if kind not in ITEM_KINDS or uom not in UOMS:
        raise InvalidInventory("unknown item kind or unit")
    if not (sku or "").strip():            # the next free number, as for products (the lock comes before the tree's)
        from . import catalog

        sku = catalog._next_sku(s, tenant_id)
        low = " ".join(name.casefold().split())            # it also stops the same goods from being added twice
        twin = next((x for x in s.execute(select(Item.sku, Item.name).where(
            Item.tenant_id == tenant_id, Item.active.is_(True)).order_by(Item.id))
            if " ".join(x.name.casefold().split()) == low), None)
        if twin is not None:
            raise Conflict(f"goods with this name exist already: {twin.sku}")
    elif not number_checked:
        from . import catalog

        catalog._turn(s, tenant_id, "sku")
        sku = sku.strip()
        _number_is_free(s, tenant_id, None, sku)
    if group_id is not None:               # G1: a new item goes straight into the chosen (active) group
        from .item_groups import active_group_for_items      # (item_groups imports this module)

        active_group_for_items(s, tenant_id, group_id)       # under the shared tree lock (PRIME 19.12)
    it = Item(tenant_id=tenant_id, sku=sku, name=name, kind=kind, uom=uom, group_id=group_id)
    s.add(it)
    try:
        s.flush()          # the caller commits, together with its audit row
    except IntegrityError:
        s.rollback()
        raise Conflict("an item with this SKU exists") from None
    return it


def create_warehouse(s: Session, tenant_id: str, *, location_id: int, code: str, name: str,
                     is_default: bool, now: datetime) -> Warehouse:
    was = _sales_warehouse_lock(s, tenant_id, location_id)
    if is_default:
        s.execute(update(Warehouse).where(Warehouse.tenant_id == tenant_id, Warehouse.location_id == location_id)
                  .values(is_default=False))
    w = Warehouse(tenant_id=tenant_id, location_id=location_id, code=code, name=name, is_default=is_default)
    s.add(w)
    try:
        s.flush()          # the caller commits, together with its audit row
    except IntegrityError:
        s.rollback()
        raise Conflict("a warehouse with this code exists") from None
    if is_default:
        _sales_warehouse_kept(s, w, was, now)
    return w


def _sales_warehouse_lock(s: Session, tenant_id: str, location_id: int) -> int | None:
    """One change of a place's sales warehouse after another; returns the warehouse it has now."""
    if s.scalar(select(Location.id).where(Location.id == location_id, Location.tenant_id == tenant_id)
                .with_for_update(key_share=True)) is None:
        raise NotFound("location not found")
    return s.scalar(select(Warehouse.id).where(Warehouse.tenant_id == tenant_id, Warehouse.location_id == location_id,
                                               Warehouse.is_default.is_(True)))


def _sales_warehouse_kept(s: Session, w: Warehouse, was: int | None, now: datetime) -> None:
    keep_setting(s, SalesWarehouseSetting, w.tenant_id, {"location_id": w.location_id}, now,
                 {"warehouse_id": was}, {"warehouse_id": w.id})


def update_warehouse(s: Session, tenant_id: str, warehouse_id: int, *, name: str | None,
                     make_default: bool, now: datetime) -> tuple[Warehouse, dict]:
    """Rename a warehouse and/or make it the one its place's sales take stock from (the others
    of that place stop being it). A place always keeps exactly one such warehouse, so "not
    the default any more" is said by making another one the default. Returns (warehouse, was)."""
    w = _warehouse(s, tenant_id, warehouse_id)
    if make_default:
        before = _sales_warehouse_lock(s, tenant_id, w.location_id)
        s.refresh(w)
    was = {"name": w.name, "is_default": w.is_default}
    if name is not None:
        w.name = name
    if make_default and not w.is_default:
        s.execute(update(Warehouse).where(Warehouse.tenant_id == tenant_id, Warehouse.location_id == w.location_id,
                                          Warehouse.id != w.id).values(is_default=False))
        w.is_default = True
        _sales_warehouse_kept(s, w, before, now)
    s.flush()
    return w, was


def _low(text: str) -> str:
    return " ".join(text.casefold().split())


def _number_is_free(s: Session, tenant_id: str, but: int | None, sku: str) -> None:
    """Under the "sku" turn. "S-2" and "s-2" are one number: adding, correcting and a file read them alike."""
    for item_id, other in s.execute(select(Item.id, Item.sku).where(Item.tenant_id == tenant_id).order_by(Item.id)):
        if item_id != but and other.casefold() == sku.casefold():
            raise Conflict("an item with this SKU exists")


def _made_in_batches(s: Session, tenant_id: str, item_id: int) -> bool:
    """Read with the item's row locked: a batch recipe is saved under the same lock."""
    return bool(s.scalar(select(func.count()).select_from(Recipe).where(
        Recipe.tenant_id == tenant_id, Recipe.output_item_id == item_id)))


def update_item(s: Session, tenant_id: str, item_id: int, *, was: dict, now: dict) -> tuple[Item, dict]:
    """Correct the name, the number, the kind or the group of goods. The unit stays: stock and recipes are
    counted in it. ``was`` is what the person saw: if somebody changed it since, nothing is written.
    Nothing booked changes, documents point at the goods and not at the name. Does not commit; returns
    the item and {field: [before, after]}."""
    from . import catalog
    from .item_groups import active_group_for_items

    new = {**now, "sku": now["sku"].strip(), "name": now["name"].strip()}
    if not new["name"]:
        raise InvalidInventory("the item needs a name")
    if not new["sku"]:
        raise InvalidInventory("the item needs a number")
    catalog._turn(s, tenant_id, "sku")                     # the same order as in create_item: number, tree, row
    if new["group_id"] is not None and new["group_id"] != was["group_id"]:
        active_group_for_items(s, tenant_id, new["group_id"])
    it = _item(s, tenant_id, item_id, lock=True)
    if all(getattr(it, f) == v for f, v in new.items()):       # nothing to do, or the same save sent twice
        return it, {}
    if any(getattr(it, f) != was[f] for f in new):
        raise Conflict("somebody changed this meanwhile")
    changed = {f: [was[f], v] for f, v in new.items() if v != was[f]}
    if "sku" in changed:
        _number_is_free(s, tenant_id, item_id, new["sku"])
    if "name" in changed:
        for x in s.execute(select(Item.sku, Item.name).where(Item.tenant_id == tenant_id, Item.id != item_id,
                                                             Item.active.is_(True)).order_by(Item.id)):
            if _low(x.name) == _low(new["name"]) != _low(was["name"]):
                raise Conflict(f"goods with this name exist already: {x.sku}")
    if "kind" in changed:
        seller = s.scalar(select(Product.name).where(Product.tenant_id == tenant_id, Product.stock_mode == "item",
                                                     Product.stock_item_id == item_id).order_by(Product.id).limit(1))
        if seller is not None and new["kind"] not in ("finished", "resale"):
            raise InvalidInventory(f"these goods are sold directly: {seller}")
        if new["kind"] == "resale" and _made_in_batches(s, tenant_id, item_id):
            raise InvalidInventory("these goods are made by a batch recipe")
    for f, (_before, after) in changed.items():
        setattr(it, f, after)
    s.flush()
    return it, changed


def update_supplier(s: Session, tenant_id: str, supplier_id: int, *, was: dict, now: dict) -> tuple[Supplier, dict]:
    """Correct a supplier's name or code; the same rules as ``update_item``."""
    from . import catalog

    new = {f: now[f].strip() for f in ("code", "name")}
    if not all(new.values()):
        raise InvalidInventory("a supplier needs a name and a code")
    catalog._turn(s, tenant_id, "supplier")
    sp = s.scalar(select(Supplier).where(Supplier.id == supplier_id, Supplier.tenant_id == tenant_id)
                  .with_for_update().execution_options(populate_existing=True))
    if sp is None:
        raise NotFound("supplier not found")
    if all(getattr(sp, f) == v for f, v in new.items()):       # nothing to do, or the same save sent twice
        return sp, {}
    if any(getattr(sp, f) != was[f] for f in new):
        raise Conflict("somebody changed this meanwhile")
    changed = {f: [was[f], v] for f, v in new.items() if v != was[f]}
    _supplier_is_free(s, tenant_id, sp.id, code=new["code"] if "code" in changed else None,
                      name=new["name"] if "name" in changed and _low(new["name"]) != _low(was["name"]) else None)
    for f, (_before, after) in changed.items():
        setattr(sp, f, after)
    s.flush()
    return sp, changed


def _supplier_is_free(s: Session, tenant_id: str, but: int | None, *, code: str | None, name: str | None) -> None:
    for x in s.execute(select(Supplier.id, Supplier.code, Supplier.name).where(Supplier.tenant_id == tenant_id)
                       .order_by(Supplier.id)):
        if x.id != but and code is not None and x.code.casefold() == code.casefold():
            raise Conflict("a supplier with this code exists")
        if x.id != but and name is not None and _low(x.name) == _low(name):
            raise Conflict("a supplier with this name exists")


def create_supplier(s: Session, tenant_id: str, *, code: str, name: str) -> Supplier:
    from . import catalog

    catalog._turn(s, tenant_id, "supplier")
    _supplier_is_free(s, tenant_id, None, code=code, name=name)
    sp = Supplier(tenant_id=tenant_id, code=code, name=name)
    s.add(sp)
    try:
        s.flush()          # the caller commits, together with its audit row
    except IntegrityError:
        s.rollback()
        raise Conflict("a supplier with this code exists") from None
    return sp


def set_item_use(s: Session, tenant_id: str, item_id: int, *, active: bool, today: date) -> tuple[Item, dict]:
    """Take goods out of use, or back. They leave the lists people choose from; everything booked stays, and a
    late sale or a refund still moves them. Refused while there is stock, or something that would use them.
    The other side is ``_usable``: nothing new is tied to goods out of use, whichever comes first.
    Does not commit; returns the item and {field: [before, after]}."""
    from . import catalog, stock_order

    catalog._turn(s, tenant_id, "sku")                     # as update_item: number, tree, row
    it = _item(s, tenant_id, item_id, lock=True)
    if it.active == active:
        return it, {}
    changed = {"active": [it.active, active]}
    if active:
        for x in s.execute(select(Item.sku, Item.name).where(Item.tenant_id == tenant_id, Item.id != item_id,
                                                             Item.active.is_(True)).order_by(Item.id)):
            if _low(x.name) == _low(it.name):
                raise Conflict(f"goods with this name exist already: {x.sku}")
        for r in _recipes_ahead(s, tenant_id, today, output_item_id=item_id):
            _usable(s, tenant_id, [ln.item_id for ln in r.lines])
        group = s.get(ItemGroup, it.group_id) if it.group_id is not None else None
        if group is not None and not group.active:         # archived meanwhile: an archived group holds nothing in use
            changed["group_id"] = [it.group_id, None]
            it.group_id = None
    else:
        left = s.scalar(select(Warehouse.name).join(StockBalance, StockBalance.warehouse_id == Warehouse.id).where(
            StockBalance.tenant_id == tenant_id, StockBalance.item_id == item_id,
            or_(StockBalance.qty_micro != 0, StockBalance.value_cents != 0)).order_by(Warehouse.id).limit(1))
        if left is not None:
            raise Conflict(f"there is still stock of these goods: {left}")
        seller = s.scalar(select(Product.name).where(Product.tenant_id == tenant_id, Product.stock_mode == "item",
                                                     Product.stock_item_id == item_id).order_by(Product.id).limit(1))
        if seller is not None:
            raise Conflict(f"an offer still sells these goods: {seller}")
        for r in _recipes_ahead(s, tenant_id, today):
            if all(ln.item_id != item_id for ln in r.lines):
                continue
            user = s.get(Product, r.product_id) if r.product_id is not None else s.get(Item, r.output_item_id)
            if (user.stock_mode == "recipe") if r.product_id is not None else user.active:
                raise Conflict(f"a recipe still uses these goods: {user.name}")
        draft = s.scalar(select(SupplierDocument.doc_no).join(
            SupplierDocumentLine, SupplierDocumentLine.document_id == SupplierDocument.id).where(
            SupplierDocument.tenant_id == tenant_id, SupplierDocument.status == "draft",
            SupplierDocumentLine.item_id == item_id).order_by(SupplierDocument.created_at, SupplierDocument.id).limit(1))
        if draft is not None:
            raise Conflict(f"these goods are on a draft document: {draft}")
        ordered = stock_order.still_ordered(s, tenant_id, item_id)
        if ordered is not None:
            raise Conflict(f"these goods are ordered and on their way: {ordered}")
    it.active = active
    s.flush()
    return it, changed


def _recipes_ahead(s: Session, tenant_id: str, today: date, **owner) -> list[Recipe]:
    """The recipes that are, or will be, the valid one some day from ``today`` on: of one product, one made item, or all."""
    q = select(Recipe).where(Recipe.tenant_id == tenant_id).order_by(Recipe.valid_from, Recipe.version, Recipe.id)
    valid: dict[tuple, dict[date, Recipe]] = {}
    for r in s.scalars(q.filter_by(**owner)):
        days = valid.setdefault((r.product_id, r.output_item_id), {})
        if r.valid_from <= today:                          # each later one takes over from those before it
            days.clear()
        days[r.valid_from] = r
    return [r for days in valid.values() for r in days.values()]


def recipe_goods(s: Session, tenant_id: str, today: date) -> dict[int, set[int]]:
    """The goods in the recipes of each product, today's and those to come: „what is made of flour“."""
    out: dict[int, set[int]] = {}
    for r in _recipes_ahead(s, tenant_id, today):
        if r.product_id is not None:
            out.setdefault(r.product_id, set()).update(ln.item_id for ln in r.lines)
    return out


def _usable(s: Session, tenant_id: str, item_ids, *, besides=()) -> None:
    """These goods are ours and in use, and stay so until we commit (set_item_use waits for this lock)."""
    for item_id in sorted(set(item_ids)):
        it = s.scalar(select(Item).where(Item.id == item_id, Item.tenant_id == tenant_id)
                      .with_for_update(read=True).execution_options(populate_existing=True))
        if it is None:
            raise NotFound(f"item {item_id} not found")
        if not it.active and item_id not in besides:
            raise Conflict(f"these goods are out of use: {it.name}")


def recipe_usable(s: Session, tenant_id: str, product_id: int, today: date) -> None:
    """Before sales start to follow the recipe of an offer again."""
    for r in _recipes_ahead(s, tenant_id, today, product_id=product_id):
        _usable(s, tenant_id, [ln.item_id for ln in r.lines])


def _item(s: Session, tenant_id: str, item_id: int, *, lock: bool = False) -> Item:
    q = select(Item).where(Item.id == item_id, Item.tenant_id == tenant_id)
    it = s.scalar(q.with_for_update(key_share=True).execution_options(populate_existing=True) if lock else q)
    if it is None:
        raise NotFound(f"item {item_id} not found")
    return it


def _warehouse(s: Session, tenant_id: str, warehouse_id: int) -> Warehouse:
    w = s.scalar(select(Warehouse).where(Warehouse.id == warehouse_id, Warehouse.tenant_id == tenant_id))
    if w is None:
        raise NotFound("warehouse not found")
    return w


# ---------------------------------------------------------- balances (core)


def _lock_balances(s: Session, tenant_id: str, keys: list[tuple[int, int]]) -> dict[tuple[int, int], StockBalance]:
    """Get-or-create and lock balance rows, always in (item, warehouse) order."""
    out = {}
    ins = (postgresql.insert if s.get_bind().dialect.name == "postgresql" else sqlite.insert)(StockBalance)
    for item_id, wh_id in sorted(set(keys)):
        s.execute(ins.values(tenant_id=tenant_id, item_id=item_id, warehouse_id=wh_id, qty_micro=0, value_cents=0,
                             last_unit_cost_micro=0).on_conflict_do_nothing())
        out[(item_id, wh_id)] = s.scalar(
            select(StockBalance).where(StockBalance.item_id == item_id, StockBalance.warehouse_id == wh_id,
                                       StockBalance.tenant_id == tenant_id)
            .with_for_update().execution_options(populate_existing=True))
    return out


def _unit_cost_micro(value_cents: int, qty_micro: int) -> int:
    """Average cost in cents per BASE unit, scaled by 1e6 (e.g. 5 €/kg -> 500_000_000).
    cents/unit = value / (qty_micro / 1e6); scaled by 1e6 -> value * 1e12 / qty_micro."""
    return muldiv(value_cents * QTY_SCALE * QTY_SCALE, 1, qty_micro) if qty_micro > 0 else 0


def _move(s: Session, bal: StockBalance, *, kind: str, qty: int, value: int, cogs: int = 0, ref_type: str,
          ref_id: str, ref_line: int, bdate: date, now: datetime, negative: bool = False) -> StockMovement:
    """Book one movement that happened at ``now``. If the goods were counted at that moment or later and the count is
    posted, the counted number already has it: see ``_counted_after``."""
    counted = _counted_after(s, bal, now) if qty and kind not in COUNT_KINDS else None
    if counted is not None and qty < 0:
        negative = bal.qty_micro < 0                                     # booked back below: the shelf never went under zero
    m = _book(s, bal, kind=kind, qty=qty, value=value, cogs=cogs, ref_type=ref_type, ref_id=ref_id,
              ref_line=ref_line, bdate=bdate, now=now, negative=negative)
    if counted is not None:
        ref = {"ref_type": LATE, "ref_id": ref_id, "ref_line": ref_line, "bdate": bdate, "now": counted}
        if qty < 0:
            _book(s, bal, kind="count_gain", qty=-qty, value=-value, **ref)
        else:
            _consume(s, bal, qty, kind="count_loss", to_cogs=False, **ref)
    return m


COUNT_KINDS = ("count_gain", "count_loss")
LATE = "stock_count_late"                     # ref_type of the movement that settles a late arrival with a count


def _counted_after(s: Session, bal: StockBalance, at: datetime) -> datetime | None:
    """F156: a count says „at this moment there were X“. What happened before that moment is in X, whenever it reaches
    the books (a till that sold offline, a paper typed in later). So the same quantity is booked back at the moment of
    the FIRST posted count after it: the count's difference becomes what it really was, X stays X, and the late
    movement keeps its own cost. The confirmed count itself is not rewritten."""
    when = func.coalesce(StockCountLine.counted_at, StockCount.as_of)
    return s.scalar(select(func.min(when)).join(StockCount, StockCount.id == StockCountLine.count_id).where(
        StockCount.tenant_id == bal.tenant_id, StockCount.warehouse_id == bal.warehouse_id,
        StockCount.status == "posted", StockCountLine.tenant_id == bal.tenant_id,
        StockCountLine.item_id == bal.item_id, StockCountLine.counted_qty_micro.is_not(None), when >= at))


def _book(s: Session, bal: StockBalance, *, kind: str, qty: int, value: int, cogs: int = 0, ref_type: str,
          ref_id: str, ref_line: int, bdate: date, now: datetime, negative: bool = False) -> StockMovement:
    bal.qty_micro += qty
    bal.value_cents += value
    if bal.qty_micro > 0:
        bal.last_unit_cost_micro = _unit_cost_micro(bal.value_cents, bal.qty_micro)
    m = StockMovement(tenant_id=bal.tenant_id, item_id=bal.item_id, warehouse_id=bal.warehouse_id, kind=kind,
                      qty_micro=qty, value_cents=value, cogs_cents=cogs, ref_type=ref_type, ref_id=ref_id,
                      ref_line=ref_line, negative_stock=negative, business_date=bdate, created_at=now)
    s.add(m)
    return m


def _consume(s: Session, bal: StockBalance, qty: int, *, kind: str, ref_type: str, ref_id: str, ref_line: int,
             bdate: date, now: datetime, to_cogs: bool) -> int:
    """Remove ``qty`` at moving-average cost; returns the cost (cents)."""
    if qty <= 0:
        raise InvalidInventory("quantity must be positive")
    on_hand, value = bal.qty_micro, bal.value_cents
    if on_hand >= qty:
        cost = value if on_hand == qty else muldiv(value, qty, on_hand)
        negative = False
    else:  # allowed, flagged: the available part at average, the rest at last known cost
        cost = _negative_cost(bal, qty)
        negative = True
    _move(s, bal, kind=kind, qty=-qty, value=-cost, cogs=cost if to_cogs else 0, ref_type=ref_type, ref_id=ref_id,
          ref_line=ref_line, bdate=bdate, now=now, negative=negative)
    return cost


def known_cost(bal: StockBalance | None, need: int) -> int | None:
    """What ``need`` of these goods costs now (cents), or None when nobody knows their price. A tiny dose may cost 0."""
    if bal is None:
        return None
    if bal.qty_micro >= need:
        return muldiv(bal.value_cents, need, bal.qty_micro) if bal.value_cents > 0 else None
    if bal.last_unit_cost_micro > 0 and (bal.qty_micro <= 0 or bal.value_cents > 0):
        return _negative_cost(bal, need)
    return None


def _negative_cost(bal: StockBalance, qty: int) -> int:
    avail = max(bal.qty_micro, 0)
    cost = bal.value_cents if avail > 0 else 0
    short = qty - avail
    # last known unit cost (cents per base unit * 1e6) * short (micro units) / 1e12
    cost += muldiv(bal.last_unit_cost_micro, short, QTY_SCALE * QTY_SCALE)
    return cost


def _stock_changed(s: Session, tenant_id: str, warehouse_id: int, item_ids, ref_type: str, ref_id: str,
                   now: datetime) -> None:
    """Realtime invalidation (same transaction as the movements): screens
    showing these items re-read them through the API."""
    from . import events

    wh = s.get(Warehouse, warehouse_id)
    events.emit(s, tenant_id=tenant_id, type="stock.changed", payload={
        "warehouse_id": warehouse_id, "item_ids": sorted(set(item_ids)), "ref_type": ref_type, "ref_id": ref_id},
        aggregate_type="stock_change", aggregate_id=f"{ref_type}:{ref_id}"[:36], aggregate_version=1, now=now,
        location_id=wh.location_id if wh else None)


# ------------------------------------------------------- supplier documents


@dataclass
class DocLine:
    """One document line. With ``pack_id`` + ``pack_count`` the server derives ``qty_micro``
    (pack size x count); a ``qty_micro`` sent alongside must agree with it, never override it."""
    item_id: int
    qty_micro: int | None
    net_cents: int
    vat_rate_bp: int
    vat_recoverable: bool = True
    pack_id: int | None = None
    pack_count: int | None = None
    # PRODUCT CORE slice 1: the line as the supplier wrote it, and whether a person confirmed
    # that this supplier name means this item/pack (learned for the next delivery)
    supplier_name: str | None = None
    supplier_code: str | None = None
    remember_name: bool = False
    note_id: str | None = None                      # invoice of several delivery notes: the one these goods came with


# --- packs (P1, #60 product chain) -------------------------------------------------------------

MAX_LINE_QTY_MICRO = 10**15  # the API's MicroQty ceiling; a derived quantity obeys it too

def _pack_out(p: ItemPack) -> dict:
    return {"id": p.id, "item_id": p.item_id, "name": p.name, "qty_micro": p.qty_micro, "barcode": p.barcode,
            "supplier_id": p.supplier_id, "supplier_sku": p.supplier_sku, "active": p.active}


def create_pack(s: Session, tenant_id: str, *, item_id: int, name: str, qty_micro: int, barcode: str | None = None,
                supplier_id: int | None = None, supplier_sku: str | None = None, actor: str,
                now: datetime) -> ItemPack:
    """A way an item is bought: "kast 6 x 1 l" = 6 000 000 micro-litres. The size is fixed once
    created, so lines that used the pack stay true; a new size is a new pack."""
    _item(s, tenant_id, item_id)
    name = (name or "").strip()
    barcode = (barcode or "").strip() or None
    supplier_sku = (supplier_sku or "").strip() or None
    if not name or len(name) > 60:
        raise InvalidInventory("a pack needs a name (max 60 characters)")
    if qty_micro <= 0:
        raise InvalidInventory("a pack must hold a positive quantity")
    if barcode is not None and not (barcode.isdigit() and barcode.isascii() and len(barcode) <= 32):
        raise InvalidInventory("a barcode must be digits only (max 32)")
    if supplier_sku is not None and (supplier_id is None or len(supplier_sku) > 64):
        raise InvalidInventory("a supplier code needs its supplier (max 64 characters)")
    if supplier_id is not None and s.scalar(select(Supplier.id).where(Supplier.id == supplier_id,
                                                                      Supplier.tenant_id == tenant_id)) is None:
        raise NotFound("supplier not found")
    if barcode is not None and s.scalar(select(ItemPack.id).where(ItemPack.tenant_id == tenant_id,
                                                                  ItemPack.barcode == barcode)) is not None:
        raise Conflict("this barcode is already used by another pack")
    if supplier_sku is not None and s.scalar(select(ItemPack.id).where(
            ItemPack.tenant_id == tenant_id, ItemPack.supplier_id == supplier_id,
            ItemPack.supplier_sku == supplier_sku)) is not None:
        raise Conflict("this supplier code is already used by another pack")
    p = ItemPack(tenant_id=tenant_id, item_id=item_id, name=name, qty_micro=qty_micro, barcode=barcode,
                 supplier_id=supplier_id, supplier_sku=supplier_sku, active=True, created_by=actor, created_at=now)
    s.add(p)
    try:
        s.flush()  # the caller commits, together with its audit row
    except IntegrityError:  # a concurrent create took the same code between the check and the insert
        s.rollback()
        raise Conflict("this barcode or supplier code is already used by another pack") from None
    return p


def list_packs(s: Session, tenant_id: str, item_id: int, *, include_inactive: bool = False) -> list[dict]:
    _item(s, tenant_id, item_id)
    q = select(ItemPack).where(ItemPack.tenant_id == tenant_id, ItemPack.item_id == item_id)
    if not include_inactive:
        q = q.where(ItemPack.active.is_(True))
    return [_pack_out(p) for p in s.scalars(q.order_by(ItemPack.id))]


def _as_received(tenant_id: str):
    """(join, quantity, net) of a document line as it is booked (``received_lines``) for a query over
    SupplierDocumentLine and SupplierDocument: a document checked line by line counts what its last check says
    arrived, not what the paper says. F108."""
    last = (select(func.max(ReceivingCheck.id)).where(
        ReceivingCheck.tenant_id == tenant_id, ReceivingCheck.document_id == SupplierDocumentLine.document_id,
        ReceivingCheck.line_no == SupplierDocumentLine.line_no)
        .correlate(SupplierDocumentLine).scalar_subquery())
    checked = SupplierDocument.review.is_(True)
    return ((ReceivingCheck, ReceivingCheck.id == last),
            case((checked, ReceivingCheck.received_qty_micro), else_=SupplierDocumentLine.qty_micro),
            case((checked, ReceivingCheck.received_net_cents), else_=SupplierDocumentLine.net_cents))


def _bought_for(tenant_id: str, warehouse_ids: set[int] | None) -> list:
    """Conditions: the purchase was for one of these warehouses (None = any). An invoice of a delivery note is a
    price for the goods of that note, so the note must be in scope as well (F111)."""
    if warehouse_ids is None:
        return []
    notes = select(SupplierDocument.id).where(SupplierDocument.tenant_id == tenant_id,
                                              SupplierDocument.warehouse_id.in_(warehouse_ids))
    return [SupplierDocument.warehouse_id.in_(warehouse_ids),
            or_(SupplierDocument.matches_document_id.is_(None), SupplierDocument.matches_document_id.in_(notes)),
            SupplierDocument.id.not_in(_with_a_note_elsewhere(tenant_id, warehouse_ids))]


def _with_a_note_elsewhere(tenant_id: str, warehouse_ids: set[int]):
    """Invoices of several delivery notes, one of them of another warehouse than these."""
    note = aliased(SupplierDocument)
    return select(SupplierInvoiceNote.invoice_id).join(note, note.id == SupplierInvoiceNote.note_id).where(
        SupplierInvoiceNote.tenant_id == tenant_id, note.warehouse_id.not_in(warehouse_ids))


def last_prices(s: Session, tenant_id: str, item_id: int, *, warehouse_ids: set[int] | None = None) -> list[dict]:
    """What these goods last cost on a posted document, before VAT and without the freight: one row per supplier,
    the newest first. What did not arrive was not bought (F108), and goods that came for nothing (a note without
    prices, a gift) say nothing about the price."""
    _item(s, tenant_id, item_id)
    return [{k: v for k, v in x.items() if k != "item_id"}
            for x in last_prices_of(s, tenant_id, [item_id], warehouse_ids=warehouse_ids)]


def last_prices_of(s: Session, tenant_id: str, item_ids: list[int], *,
                   warehouse_ids: set[int] | None = None) -> list[dict]:
    """``last_prices`` of several goods at once (the order list shows the same price as the purchase form)."""
    newest = (SupplierDocument.doc_date.desc(), SupplierDocument.posted_at.desc(), SupplierDocument.id.desc(),
              SupplierDocumentLine.line_no.desc())
    check, qty, net = _as_received(tenant_id)
    rows = (select(SupplierDocumentLine.item_id, SupplierDocument.supplier_id, SupplierDocument.doc_no, SupplierDocument.doc_date,
                   net.label("net_cents"), qty.label("qty_micro"),
                   func.row_number().over(partition_by=(SupplierDocumentLine.item_id, SupplierDocument.supplier_id),
                                              order_by=newest).label("nth"),
                   func.row_number().over(order_by=newest).label("place"))
            .join(SupplierDocumentLine, SupplierDocumentLine.document_id == SupplierDocument.id)
            .outerjoin(*check)
            .where(SupplierDocument.tenant_id == tenant_id, SupplierDocumentLine.tenant_id == tenant_id,
                   SupplierDocument.status == "posted", SupplierDocumentLine.item_id.in_(item_ids),
                   net > 0, qty > 0, *_bought_for(tenant_id, warehouse_ids)).subquery())
    return [{"item_id": r.item_id, "supplier_id": r.supplier_id, "doc_no": r.doc_no, "doc_date": r.doc_date.isoformat(),
             "unit_cost_micro": _unit_cost_micro(r.net_cents, r.qty_micro)}
            for r in s.execute(select(rows).where(rows.c.nth == 1).order_by(rows.c.place))]


PRICE_HISTORY = 60


def price_history(s: Session, tenant_id: str, item_id: int, *, warehouse_ids: set[int] | None = None) -> dict:
    """Every purchase of these goods with a price, the newest first: the same prices as ``last_prices`` shows. A delivery
    note and its invoice are one purchase (the invoice says the price). ``change_bp`` is against the purchase before from
    the same supplier: two suppliers of the same goods do not make each other dearer."""
    _item(s, tenant_id, item_id)
    check, qty, net = _as_received(tenant_id)
    rows = s.execute(select(SupplierDocument.id, SupplierDocument.matches_document_id, SupplierDocument.supplier_id, SupplierDocument.doc_no,
                            SupplierDocument.doc_date, func.sum(net).label("net_cents"), func.sum(qty).label("qty_micro"))
                     .join(SupplierDocumentLine, SupplierDocumentLine.document_id == SupplierDocument.id).outerjoin(*check)
                     .where(SupplierDocument.tenant_id == tenant_id, SupplierDocumentLine.tenant_id == tenant_id,
                            SupplierDocument.status == "posted", SupplierDocumentLine.item_id == item_id, net > 0, qty > 0,
                            *_bought_for(tenant_id, warehouse_ids))
                     .group_by(SupplierDocument.id)
                     .order_by(SupplierDocument.doc_date.desc(), SupplierDocument.posted_at.desc(), SupplierDocument.id.desc())
                     .limit(10 * PRICE_HISTORY)).all()
    billed = {r.matches_document_id for r in rows} | set(s.scalars(select(SupplierInvoiceNote.note_id).where(
        SupplierInvoiceNote.tenant_id == tenant_id, SupplierInvoiceNote.invoice_id.in_([r.id for r in rows]))))
    out: list[dict] = []
    before: dict[int, int] = {}
    for r in reversed([r for r in rows if r.id not in billed]):
        cost, old = _unit_cost_micro(r.net_cents, r.qty_micro), before.get(r.supplier_id)
        out.append({"document_id": r.id, "supplier_id": r.supplier_id, "doc_no": r.doc_no, "doc_date": r.doc_date.isoformat(),
                    "qty_micro": int(r.qty_micro), "net_cents": int(r.net_cents), "unit_cost_micro": cost,
                    "change_bp": None if not old else round((cost - old) * 10_000 / old)})
        before[r.supplier_id] = cost
    out.reverse()
    return {"rows": out[:PRICE_HISTORY], "more": len(out) > PRICE_HISTORY or len(rows) == 10 * PRICE_HISTORY}


def update_pack(s: Session, tenant_id: str, pack_id: int, *, name: str | None = None,
                active: bool | None = None) -> ItemPack:
    """Only the label and the active flag change; size, codes and item are history."""
    p = s.scalar(select(ItemPack).where(ItemPack.id == pack_id, ItemPack.tenant_id == tenant_id))
    if p is None:
        raise NotFound("pack not found")
    if name is not None:
        name = name.strip()
        if not name or len(name) > 60:
            raise InvalidInventory("a pack needs a name (max 60 characters)")
        p.name = name
    if active is not None:
        p.active = active
    s.flush()  # the caller commits, together with its audit row
    return p


def find_pack(s: Session, tenant_id: str, *, barcode: str | None = None, supplier_id: int | None = None,
              supplier_sku: str | None = None) -> dict:
    """Scan or supplier code -> the active pack and its item (for receiving)."""
    q = select(ItemPack).where(ItemPack.tenant_id == tenant_id, ItemPack.active.is_(True))
    if barcode:
        q = q.where(ItemPack.barcode == barcode.strip())
    elif supplier_id is not None and supplier_sku:
        q = q.where(ItemPack.supplier_id == supplier_id, ItemPack.supplier_sku == supplier_sku.strip())
    else:
        raise InvalidInventory("give a barcode, or a supplier and its code")
    p = s.scalar(q)
    if p is None:
        raise NotFound("no active pack with this code")
    it = _item(s, tenant_id, p.item_id)
    if not it.active:
        raise Conflict(f"these goods are out of use: {it.name}")
    return _pack_out(p)


def _resolve_line_qty(s: Session, tenant_id: str, supplier_id: int, ln: DocLine) -> int:
    if ln.pack_id is None and ln.pack_count is None:
        if ln.qty_micro is None:
            raise InvalidInventory("a line needs a quantity or a pack and a pack count")
        return ln.qty_micro
    if ln.pack_id is None or ln.pack_count is None or ln.pack_count <= 0:
        raise InvalidInventory("a pack line needs both the pack and a positive pack count")
    p = s.scalar(select(ItemPack).where(ItemPack.id == ln.pack_id, ItemPack.tenant_id == tenant_id))
    if p is None:
        raise NotFound("pack not found")
    if p.item_id != ln.item_id:
        raise InvalidInventory("this pack belongs to another item")
    if not p.active:
        raise InvalidInventory("this pack is no longer in use")
    if p.supplier_id is not None and p.supplier_id != supplier_id:
        raise InvalidInventory("this pack belongs to another supplier")
    qty = p.qty_micro * ln.pack_count
    if qty > MAX_LINE_QTY_MICRO:
        raise InvalidInventory("the pack count is too large")
    if ln.qty_micro is not None and ln.qty_micro != qty:
        raise InvalidInventory("the quantity does not match the pack size times the pack count")
    return qty


# A cancelled draft's live number; nobody may type it on a real document.
CANCELLED_KEY = "tühistatud:"


def invoices_of(s: Session, tenant_id: str, note_ids) -> list[tuple[str, str]]:
    """(delivery note, its live invoice): the draft or posted invoice that names the note, alone or among others."""
    D, L = SupplierDocument, SupplierInvoiceNote
    ids = list(note_ids)
    return sorted({*s.execute(select(D.matches_document_id, D.id).where(D.tenant_id == tenant_id, D.matches_document_id.in_(ids)))
                   .tuples(), *s.execute(select(L.note_id, L.invoice_id).where(
                       L.tenant_id == tenant_id, L.active.is_(True), L.note_id.in_(ids))).tuples()})


def open_notes(s: Session, tenant_id: str, supplier_id: int, *, invoice_id: str | None = None,
               warehouse_ids: set[int] | None = None) -> list[SupplierDocument]:
    """The supplier's posted delivery notes no invoice has come for, and those of the draft ``invoice_id`` itself."""
    D, L = SupplierDocument, SupplierInvoiceNote
    taken = [select(D.matches_document_id).where(D.tenant_id == tenant_id, D.matches_document_id.is_not(None), D.id != (invoice_id or "")),
             select(L.note_id).where(L.tenant_id == tenant_id, L.active.is_(True), L.invoice_id != (invoice_id or ""))]
    return sorted(s.scalars(select(D).where(
        D.tenant_id == tenant_id, D.supplier_id == supplier_id, D.doc_type == "delivery_note", D.status == "posted",
        *(D.id.not_in(x) for x in taken), *([] if warehouse_ids is None else [D.warehouse_id.in_(warehouse_ids)]))
        .order_by(D.doc_date.desc(), D.doc_no).limit(MAX_NOTES)), key=lambda d: (d.doc_date, d.doc_no))


MAX_NOTES = 60                   # delivery notes on one invoice: every day of a month, twice


def cancel_draft(s: Session, tenant_id: str, document_id: str) -> dict:
    """draft -> cancelled exactly once (compare-and-swap, so it can never race a posting). The caller
    commits, together with its audit row.

    Nothing is deleted: the document and its lines stay as history (lines are INSERT-only for the app).
    Its number, link and replacement are kept whole in their own columns; the live number becomes a
    reserved key, which frees the number and a claimed delivery note for the correct document.
    A note that has an invoice is not cancelled: the invoice could then never be posted. The update
    below holds the note's row, and linking an invoice locks the same row, so the two cannot cross.
    Returns what it was, for the audit row."""
    doc = s.scalar(select(SupplierDocument).where(SupplierDocument.id == document_id,
                                                  SupplierDocument.tenant_id == tenant_id))
    if doc is None:
        raise NotFound("document not found")
    was = {"document": doc.id, "doc_no": doc.doc_no, "doc_type": doc.doc_type}
    res = s.execute(update(SupplierDocument).where(SupplierDocument.id == document_id,
                    SupplierDocument.tenant_id == tenant_id, SupplierDocument.status == "draft")
                    .values(status="cancelled", doc_no=CANCELLED_KEY + doc.id, matches_document_id=None,
                            cancelled_doc_no=SupplierDocument.doc_no,
                            cancelled_matches_id=SupplierDocument.matches_document_id)
                    .execution_options(synchronize_session=False))
    if res.rowcount != 1:
        s.rollback()
        raise NotADraft("this document is no longer a draft")
    s.execute(update(SupplierInvoiceNote).where(SupplierInvoiceNote.invoice_id == document_id,
                                                SupplierInvoiceNote.tenant_id == tenant_id)
              .values(active=False).execution_options(synchronize_session=False))
    if doc.doc_type == "delivery_note" and invoices_of(s, tenant_id, [document_id]):
        s.rollback()
        raise NoteHasInvoice("this delivery note has an invoice: remove the invoice draft first")
    s.expire(doc)
    return was


def create_document(s: Session, tenant_id: str, *, supplier_id: int, doc_type: str, doc_no: str, doc_date: date,
                    warehouse_id: int, lines: list[DocLine], freight_cents: int, actor: str, now: datetime,
                    matches_document_id: str | None = None, note_ids: list[str] | None = None,
                    on_learned: Callable[[dict], None] | None = None, review: bool = False,
                    replaces_document_id: str | None = None,
                    on_replaced: Callable[[dict, str], None] | None = None,
                    paper_net_cents: int | None = None, order_id: str | None = None,
                    before_commit: Callable[[SupplierDocument], None] | None = None) -> SupplierDocument:
    """``on_learned`` is called for every supplier name a person confirmed on this document (new or
    re-pointed), BEFORE the single commit, so the caller's audit row joins the same transaction.
    ``replaces_document_id``: this is the corrected version of that draft. The old one is cancelled in
    the same transaction, or - if this one is refused - stays exactly as it was.
    ``note_ids``: an invoice for these delivery notes; with more than one, every line names its note.
    ``paper_net_cents``: the total before VAT the person read from the paper; the lines must add up to it."""
    from . import receiving
    if note_ids is not None:
        if matches_document_id is not None or len(set(note_ids)) != len(note_ids) or not 1 <= len(note_ids) <= MAX_NOTES:
            raise InvalidInventory("name each delivery note of the invoice once")
        matches_document_id = note_ids[0]
    notes = note_ids if note_ids is not None and len(note_ids) > 1 else []       # one note is an ordinary invoice of a note
    if {ln.note_id for ln in lines} != (set(notes) or {None}):
        raise InvalidInventory("every line of an invoice for several delivery notes names one of them, and each has a line")
    if doc_type not in ("delivery_note", "invoice"):
        raise InvalidInventory("doc_type must be delivery_note or invoice")
    if s.scalar(select(Supplier.id).where(Supplier.id == supplier_id, Supplier.tenant_id == tenant_id)) is None:
        raise NotFound("supplier not found")
    _warehouse(s, tenant_id, warehouse_id)
    if not lines or freight_cents < 0:
        raise InvalidInventory("a document needs lines; freight cannot be negative")
    if doc_no.strip().startswith(CANCELLED_KEY):
        raise InvalidInventory("this document number is reserved")
    # the invoice of goods already received only adjusts their cost: it comes also after they went out of use
    _usable(s, tenant_id, [ln.item_id for ln in lines], besides=() if matches_document_id is None else set(s.scalars(
        select(SupplierDocumentLine.item_id).where(SupplierDocumentLine.tenant_id == tenant_id,
                                                   SupplierDocumentLine.document_id.in_(notes or [matches_document_id])))))
    qtys = []
    for ln in lines:
        qty = _resolve_line_qty(s, tenant_id, supplier_id, ln)
        if qty <= 0 or ln.net_cents < 0 or not 0 <= ln.vat_rate_bp <= 10000:
            raise InvalidInventory("invalid line quantity, amount or VAT rate")
        if ln.supplier_name is not None and len(ln.supplier_name) > receiving.MAX_NAME:
            raise InvalidInventory("a supplier line name is at most 200 characters")
        if ln.supplier_code is not None and len(ln.supplier_code) > 64:
            raise InvalidInventory("a supplier line code is at most 64 characters")
        if ln.remember_name and not receiving.name_key(ln.supplier_name):
            raise InvalidInventory("to remember a supplier name, the line needs that name")
        qtys.append(qty)
    if order_id is not None:                        # also a closed one: goods that did come are never refused
        o = s.scalar(select(PurchaseOrder).where(PurchaseOrder.id == order_id, PurchaseOrder.tenant_id == tenant_id))
        if o is None:
            raise NotFound("order not found")
        if matches_document_id is not None or (o.supplier_id, o.warehouse_id) != (supplier_id, warehouse_id):
            raise InvalidInventory("this order was for another supplier or warehouse, or its goods came with the note")
    elif replaces_document_id is not None and matches_document_id is None:      # a corrected paper stays with its order
        order_id = s.scalar(select(SupplierDocument.order_id)
                            .join(PurchaseOrder, PurchaseOrder.id == SupplierDocument.order_id)
                            .where(SupplierDocument.id == replaces_document_id, SupplierDocument.tenant_id == tenant_id,
                                   PurchaseOrder.supplier_id == supplier_id, PurchaseOrder.warehouse_id == warehouse_id))
    if paper_net_cents is not None and paper_net_cents != sum(ln.net_cents for ln in lines) + freight_cents:
        raise InvalidInventory("the lines and the freight do not add up to the paper")
    replaced = cancel_draft(s, tenant_id, replaces_document_id) if replaces_document_id is not None else None
    if replaced is not None and replaced["doc_type"] != doc_type:
        s.rollback()
        raise InvalidInventory("a corrected document stays of the same type")
    if review and matches_document_id is not None:
        raise InvalidInventory("an invoice for a received delivery note only adjusts prices; check the delivery note")
    if matches_document_id is not None:
        if doc_type != "invoice":
            raise InvalidInventory("only an invoice can match a delivery note")
        # Serialize distinct invoice numbers against the SAME delivery note. An ordinary
        # duplicate-number constraint cannot protect this link. SQLite starts with
        # BEGIN IMMEDIATE; PostgreSQL holds the note row until the insert commits.
        # Several notes: always in the order of their ids, so two such invoices never wait for each other.
        wanted = notes or [matches_document_id]
        bases = list(s.scalars(select(SupplierDocument).where(SupplierDocument.id.in_(wanted), SupplierDocument.tenant_id == tenant_id)
                               .order_by(SupplierDocument.id).with_for_update().execution_options(populate_existing=True)))
        if len(bases) != len(wanted) or any(b.doc_type != "delivery_note" or b.supplier_id != supplier_id for b in bases):
            raise InvalidInventory("an invoice can only match a delivery note of the same supplier")
        if any(b.status == "cancelled" for b in bases):
            s.rollback()
            raise NotADraft("this delivery note was cancelled")
        if invoices_of(s, tenant_id, wanted):
            raise DuplicateDocument("this delivery note already has an invoice")
    doc = SupplierDocument(id=str(uuid.uuid4()), tenant_id=tenant_id, supplier_id=supplier_id, doc_type=doc_type,
                           doc_no=doc_no.strip(), doc_date=doc_date, warehouse_id=warehouse_id, status="draft",
                           freight_cents=freight_cents, created_by=actor, created_at=now,
                           matches_document_id=matches_document_id, order_id=order_id, review=review)
    doc.lines = [SupplierDocumentLine(tenant_id=tenant_id, line_no=i, item_id=ln.item_id, qty_micro=qty,
                                      net_cents=ln.net_cents, vat_rate_bp=ln.vat_rate_bp,
                                      vat_recoverable=ln.vat_recoverable, pack_id=ln.pack_id,
                                      pack_count=ln.pack_count,
                                      supplier_name=(ln.supplier_name or "").strip() or None,
                                      supplier_code=(ln.supplier_code or "").strip() or None, note_id=ln.note_id)
                 for i, (ln, qty) in enumerate(zip(lines, qtys), start=1)]
    s.add(doc)
    try:
        s.flush()
        s.add_all(SupplierInvoiceNote(tenant_id=tenant_id, invoice_id=doc.id, note_id=n) for n in notes)
        s.flush()
    except IntegrityError as exc:
        # Keep the application lock for useful concurrency behaviour but the
        # database now also rejects a duplicate even if a writer misses the lock.
        name = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        duplicate_link = name in ("uq_supplier_document_note_link", "uq_supplier_invoice_note") or any(
            f"UNIQUE constraint failed: {x}" in str(exc.orig) for x in (
                "supplier_documents.tenant_id, supplier_documents.matches_document_id",
                "supplier_invoice_notes.tenant_id, supplier_invoice_notes.note_id"))
        s.rollback()
        if duplicate_link:
            raise DuplicateDocument("this delivery note already has an invoice") from None
        raise DuplicateDocument("this supplier document number is already registered") from None
    # Two lines of one document may not teach the same name two different things.
    taught: dict[str, tuple[int, int | None]] = {}
    for ln in lines:
        if ln.remember_name:
            k = receiving.name_key(ln.supplier_name)
            if taught.setdefault(k, (ln.item_id, ln.pack_id)) != (ln.item_id, ln.pack_id):
                s.rollback()
                raise InvalidInventory("two lines give the same supplier name different items or packs")
    for ln in lines:
        if ln.remember_name:
            change = receiving.remember_name(s, tenant_id, supplier_id=supplier_id, name=ln.supplier_name,
                                             item_id=ln.item_id, pack_id=ln.pack_id, actor=actor, now=now)
            if change is not None and on_learned is not None:
                on_learned(change)
    if replaced is not None:
        s.execute(update(SupplierDocument).where(SupplierDocument.id == replaces_document_id,
                                                 SupplierDocument.tenant_id == tenant_id)
                  .values(replaced_by_id=doc.id).execution_options(synchronize_session=False))
        if on_replaced is not None:
            on_replaced(replaced, doc.id)
    if before_commit is not None:
        before_commit(doc)
    s.commit()
    return doc


@dataclass
class Received:
    """A document line as it counts for stock: the paper line, or - on a document received line by
    line (``review``) - its newest check."""
    line_no: int
    item_id: int
    qty_micro: int
    net_cents: int
    vat_rate_bp: int
    vat_recoverable: bool


CHECK_STATUSES = ("ok", "short", "damaged", "extra")


def latest_checks(s: Session, tenant_id: str, document_ids) -> dict[str, dict[int, ReceivingCheck]]:
    out: dict[str, dict[int, ReceivingCheck]] = {}
    ids = list(document_ids)
    if not ids:
        return out
    for c in s.scalars(select(ReceivingCheck).where(ReceivingCheck.tenant_id == tenant_id,
                                                    ReceivingCheck.document_id.in_(ids))
                       .order_by(ReceivingCheck.id)):
        out.setdefault(c.document_id, {})[c.line_no] = c       # the newest wins
    return out


def received_lines(s: Session, doc: SupplierDocument, *,
                   checks_by_line: dict[int, ReceivingCheck] | None = None) -> list[Received]:
    # The bulk evidence check preloads the latest immutable checks. Both
    # individual document and whole-tenant reconciliation use this same logic.
    checks = (latest_checks(s, doc.tenant_id, [doc.id]).get(doc.id, {})
              if checks_by_line is None else checks_by_line) if doc.review else {}
    out = []
    for ln in doc.lines:
        c = checks.get(ln.line_no)
        qty, net = (c.received_qty_micro, c.received_net_cents) if c is not None else (ln.qty_micro, ln.net_cents)
        out.append(Received(ln.line_no, ln.item_id, qty, net, ln.vat_rate_bp, ln.vat_recoverable))
    return out


def check_line(s: Session, tenant_id: str, document_id: str, line_no: int, *, status: str,
               received_qty_micro: int | None, received_pack_count: int | None, received_net_cents: int | None,
               note: str | None, actor: str, now: datetime) -> tuple[ReceivingCheck, ReceivingCheck | None]:
    """Record what actually arrived for one line of a draft document received line by line.

    - ok: exactly the paper line (quantity and value are taken from it; nothing else may be sent);
    - short / damaged: less than the paper (0 allowed), damaged needs a note;
    - extra: more than the paper.
    Without an explicit value the received value is the paper value at the paper unit price,
    ``half_up(net x received / paper qty)`` - one deterministic rule, shown back to the person.
    Returns (new check, previous check or None).

    The document row is held until the caller commits: posting and cancelling change the same row, so a
    check is either seen by the posting or refused after it, never written beside what was booked."""
    doc = s.scalar(select(SupplierDocument).where(SupplierDocument.id == document_id,
                                                  SupplierDocument.tenant_id == tenant_id).with_for_update()
                   .execution_options(populate_existing=True))
    if doc is None:
        raise NotFound("document not found")
    if not doc.review:
        raise InvalidInventory("this document is not received line by line")
    if doc.status == "cancelled":
        raise NotADraft("this document is no longer a draft")
    if doc.status != "draft":
        raise InvalidInventory("a posted document cannot be checked again")
    ln = next((x for x in doc.lines if x.line_no == line_no), None)
    if ln is None:
        raise NotFound("line not found")
    if status not in CHECK_STATUSES:
        raise InvalidInventory("unknown check status")
    note = (note or "").strip() or None
    if note is not None and len(note) > 200:
        raise InvalidInventory("a note is at most 200 characters")
    if received_pack_count is not None:
        if received_qty_micro is not None:
            raise InvalidInventory("give the received quantity or the received packs, not both")
        if ln.pack_id is None:
            raise InvalidInventory("this line was not bought in packs")
        if received_pack_count < 0:
            raise InvalidInventory("a pack count cannot be negative")
        size = s.scalar(select(ItemPack.qty_micro).where(ItemPack.id == ln.pack_id))
        received_qty_micro = size * received_pack_count
    if status == "ok":
        if received_qty_micro not in (None, ln.qty_micro) or received_net_cents not in (None, ln.net_cents):
            raise InvalidInventory("an OK line is exactly the paper line; use short, damaged or extra")
        qty, net = ln.qty_micro, ln.net_cents
    else:
        if received_qty_micro is None:
            raise InvalidInventory("say how much actually arrived")
        qty = received_qty_micro
        if qty < 0 or qty > MAX_LINE_QTY_MICRO:
            raise InvalidInventory("invalid received quantity")
        if status in ("short", "damaged") and qty >= ln.qty_micro:
            raise InvalidInventory("short or damaged means less than the paper says")
        if status == "extra" and qty <= ln.qty_micro:
            raise InvalidInventory("extra means more than the paper says")
        if status == "damaged" and note is None:
            raise InvalidInventory("write what is damaged")
        net = muldiv(ln.net_cents, qty, ln.qty_micro) if received_net_cents is None else received_net_cents
        if net < 0:
            raise InvalidInventory("a value cannot be negative")
        if qty == 0 and net != 0:
            raise InvalidInventory("nothing arrived, so nothing can be booked to stock")
    was = latest_checks(s, tenant_id, [document_id]).get(document_id, {}).get(line_no)
    c = ReceivingCheck(tenant_id=tenant_id, document_id=document_id, line_no=line_no, status=status,
                       received_qty_micro=qty, received_net_cents=net, note=note, checked_by=actor, checked_at=now)
    s.add(c)
    s.flush()  # the caller commits, together with its audit row
    return c, was


def _line_costs(doc: SupplierDocument, lines=None) -> list[int]:
    """Stock cost per line: net (+ non-recoverable VAT) + freight allocated by
    net value with the largest-remainder method (sums exactly). ``lines`` = what counts for
    stock (``received_lines``); default the paper lines."""
    lines = doc.lines if lines is None else lines
    base = []
    for ln in lines:
        cost = ln.net_cents
        if not ln.vat_recoverable:
            cost += muldiv(ln.net_cents, ln.vat_rate_bp, 10000)
        base.append(cost)
    total = sum(ln.net_cents for ln in lines)
    if not doc.freight_cents or total == 0:
        return base
    shares = [doc.freight_cents * ln.net_cents // total for ln in lines]
    rema = sorted(range(len(shares)), key=lambda i: -(doc.freight_cents * lines[i].net_cents % total))
    for i in rema[: doc.freight_cents - sum(shares)]:
        shares[i] += 1
    return [b + f for b, f in zip(base, shares)]


def post_document(s: Session, tenant_id: str, document_id: str, *, actor: str, now: datetime,
                  happened_at: datetime | None = None, day_of=None) -> SupplierDocument:
    """draft -> posted exactly once (compare-and-swap), then stock effects. ``happened_at`` = when the goods arrived,
    if that was earlier. It must be given when the goods were counted on or after the document's date (F156)."""
    arrived = moment_of(happened_at, now)
    doc = s.scalar(select(SupplierDocument).where(SupplierDocument.id == document_id,
                                                  SupplierDocument.tenant_id == tenant_id))
    if doc is None:
        raise NotFound("document not found")
    if doc.matches_document_id is not None and doc.doc_type != "invoice":
        raise InvalidInventory("only an invoice can match a delivery note")
    counted = counted_since(s, doc, day_of or (lambda at: at.date())) if happened_at is None else []
    if counted:
        raise CountedSince(f"counted since: {', '.join(sorted(x['name'] for x in counted))}")
    res = s.execute(update(SupplierDocument).where(SupplierDocument.id == document_id,
                    SupplierDocument.tenant_id == tenant_id, SupplierDocument.status == "draft")
                    .values(status="posted", posted_by=actor, posted_at=now)
                    .execution_options(synchronize_session=False))
    if res.rowcount != 1:
        s.rollback()
        now_is = s.scalar(select(SupplierDocument.status).where(SupplierDocument.id == document_id,
                                                                SupplierDocument.tenant_id == tenant_id))
        if now_is == "cancelled":
            raise NotADraft("this document is no longer a draft")
        raise AlreadyPosted("this document is already posted")
    bdate = doc.doc_date
    lines = received_lines(s, doc)
    if doc.review:
        checked = latest_checks(s, tenant_id, [doc.id]).get(doc.id, {})
        if len(checked) != len(doc.lines):
            s.rollback()
            raise InvalidInventory(f"check every line first ({len(checked)} of {len(doc.lines)} checked)")
    if doc.freight_cents and not any(ln.net_cents for ln in lines):
        s.rollback()
        # The existing allocation is by net value. No arbitrary quantity allocation
        # and no silently dropped freight on zero-value goods or a matching invoice.
        raise InvalidInventory("freight cannot be allocated without a positive received net value")
    costs = _line_costs(doc, lines)
    # Invoice-based flow (owner decision): an invoice WITHOUT a delivery note is
    # the receipt itself. A delivery note is optional; when an invoice matches
    # a posted delivery note, only the price difference is posted.
    if doc.doc_type == "delivery_note" or doc.matches_document_id is None:
        bals = _lock_balances(s, tenant_id, [(ln.item_id, doc.warehouse_id) for ln in lines])
        for ln, cost in zip(lines, costs):
            if ln.qty_micro == 0:  # checked: nothing of this line arrived
                continue
            _move(s, bals[(ln.item_id, doc.warehouse_id)], kind="receipt", qty=ln.qty_micro, value=cost,
                  ref_type="supplier_document", ref_id=doc.id, ref_line=ln.line_no, bdate=bdate, now=arrived)
    else:
        for wh_id, item_ids in _post_invoice(s, tenant_id, doc, costs, bdate, now).items():
            if wh_id != doc.warehouse_id:          # goods the invoice followed into another warehouse
                _stock_changed(s, tenant_id, wh_id, item_ids, "supplier_document", doc.id, now)
    _stock_changed(s, tenant_id, doc.warehouse_id, [ln.item_id for ln in doc.lines], "supplier_document", doc.id, now)
    s.commit()
    return s.scalar(select(SupplierDocument).where(SupplierDocument.id == document_id)
                    .execution_options(populate_existing=True))


def inflow_groups(s: Session, tenant_id: str, item_id: int, notes: list[SupplierDocument]) -> list[tuple[int, list[str], list[int]]]:
    """(warehouse, delivery notes, their receipts of the goods) to be followed as one inflow.

    Goods of the next note that came while there still was some in that warehouse cannot be told apart from the
    earlier ones: followed one by one, each would claim the units left there. A note that came to an empty
    shelf begins anew, so the difference of goods already sold stays with what was sold."""
    here = (StockMovement.tenant_id == tenant_id, StockMovement.item_id == item_id)
    came = []
    for n in notes:
        ins = list(s.scalars(select(StockMovement.id).where(
            *here, StockMovement.kind == "receipt", StockMovement.ref_type == "supplier_document",
            StockMovement.ref_id == n.id, StockMovement.warehouse_id == n.warehouse_id).order_by(StockMovement.id)))
        came.append((n.warehouse_id, ins[0] if ins else 0, n.id, ins))
    out: list[tuple[int, list[str], list[int]]] = []
    for wh_id, first, note_id, ins in sorted(came):
        if out and out[-1][0] == wh_id and out[-1][2] and ins and (s.scalar(select(func.sum(StockMovement.qty_micro)).where(
                *here, StockMovement.warehouse_id == wh_id, StockMovement.id < first)) or 0) > 0:
            out[-1][1].append(note_id)
            out[-1][2].extend(ins)
        else:
            out.append((wh_id, [note_id], ins))
    return out


def _post_invoice(s: Session, tenant_id: str, inv: SupplierDocument, costs: list[int], bdate: date,
                  now: datetime) -> dict[int, list[int]]:
    """An invoice for an already received delivery note: quantities are NOT
    posted again. The cost difference per item follows the received goods
    (owner gate 18.12, ADR-0011): the share still on hand stays in that stock,
    goods moved to another warehouse or into a semi-finished product carry their
    share there, sold goods carry it to COGS. A share that cannot be followed
    with certainty is kept as an open ``PriceVariance`` - never named COGS.
    Past movements are never rewritten. Returns {warehouse: items} whose stock value changed."""
    notes = list(s.scalars(select(SupplierDocument).where(SupplierDocument.id.in_(inv.note_ids),
        SupplierDocument.tenant_id == tenant_id).order_by(SupplierDocument.id).with_for_update()))
    if len(notes) != len(inv.note_ids) or any(n.doc_type != "delivery_note" or n.supplier_id != inv.supplier_id for n in notes):
        raise InvalidInventory("an invoice can only match a delivery note of the same supplier")
    if any(n.status != "posted" for n in notes):
        raise InvalidInventory("post the delivery note first")
    # Also stop legacy duplicates already created before the lock was added.
    # Do not silently choose which of two conflicting invoices is authoritative.
    if any(i != inv.id for _, i in invoices_of(s, tenant_id, inv.note_ids)):
        raise DuplicateDocument("this delivery note has conflicting invoice links")
    received = {}                    # (note, item) -> (quantity, cost)
    for note in notes:
        note_lines = received_lines(s, note)
        for ln, cost in zip(note_lines, _line_costs(note, note_lines)):
            q, c = received.get((note.id, ln.item_id), (0, 0))
            received[note.id, ln.item_id] = (q + ln.qty_micro, c + cost)
    invoiced = {}
    for ln, cost in zip(inv.lines, costs):
        key = (ln.note_id or inv.matches_document_id, ln.item_id)
        q, c = invoiced.get(key, (0, 0))
        invoiced[key] = (q + ln.qty_micro, c + cost)
    # nothing of an item arrived (a checked zero line) is the same as the item not being on the note:
    # the supplier bills only what came, and the zero line's claim stays on the note (PRIME 17:21)
    received = {k: v for k, v in received.items() if v[0]}
    if {k: v[0] for k, v in invoiced.items()} != {k: v[0] for k, v in received.items()}:
        raise InvalidInventory("invoice quantities differ from the delivery note (credit note flow not built yet)")

    def todo():
        for item_id in sorted({i for _, i in invoiced}):
            for wh_id, ids, ins in inflow_groups(s, tenant_id, item_id, [n for n in notes if (n.id, item_id) in invoiced]):
                yield (item_id, wh_id, ins, sum(received[n, item_id][0] for n in ids),
                       sum(invoiced[n, item_id][1] - received[n, item_id][1] for n in ids))

    return _book_difference(s, tenant_id, todo, document_id=inv.id, bdate=bdate, now=now)


def _book_difference(s: Session, tenant_id: str, todo, *, document_id: str, bdate: date, now: datetime,
                     credit_id: int = 0, seq: int = 0) -> dict[int, list[int]]:
    """Put differences of price where the goods are now. ``todo()`` gives (item, warehouse, receipts, quantity,
    cents) of each inflow; it is asked again under the locks. ``credit_id``: a later discount of the invoice,
    whose rows are kept apart from the invoice's own. Returns {warehouse: items} whose stock value changed."""
    ref = ("supplier_credit", str(credit_id)) if credit_id else ("supplier_document", document_id)

    def plan(bal_of) -> list[tuple]:
        out: list[tuple] = []
        reference_proofs = {}
        for item_id, wh_id, ins, qty, diff in todo():
            if diff:
                _trace_difference(s, tenant_id, item_id, item_id, wh_id, ins, qty, diff, bal_of, out, depth=0,
                                  reference_proofs=reference_proofs)
        return out

    # 1) find every balance the difference reaches, 2) lock them in one ordered call, 3) plan again
    # under the locks; if the trail moved in between, the posting is refused (retry), never guessed.
    first = plan(lambda i, w: s.get(StockBalance, (i, w)) or StockBalance(qty_micro=0, value_cents=0))
    keys = sorted({(p[2], p[3]) for p in first if p[0] in ("stock", "cogs")})
    bals = _lock_balances(s, tenant_id, keys) if keys else {}
    postings = plan(lambda i, w: bals.get((i, w)) or StockBalance(qty_micro=0, value_cents=0))
    if sorted({(p[2], p[3]) for p in postings if p[0] in ("stock", "cogs")}) != keys:
        s.rollback()
        raise Conflict("stock moved while the price was put right; retry")
    for kind, origin, item_id, wh_id, cents, reason, *per_sale in postings:
        if kind == "stock":
            if credit_id and cents < -max(bals[(item_id, wh_id)].value_cents, 0):      # a discount never makes goods worth less than nothing
                left = cents + max(bals[(item_id, wh_id)].value_cents, 0)
                cents -= left
                s.add(PriceVariance(tenant_id=tenant_id, document_id=document_id, credit_id=credit_id, seq=seq, item_id=origin,
                                    at_item_id=item_id, warehouse_id=wh_id, amount_cents=left, reason="below_zero",
                                    business_date=bdate, created_at=now))
                seq += 1
                if not cents:
                    continue
            _move(s, bals[(item_id, wh_id)], kind="invoice_adjustment", qty=0, value=cents,
                  ref_type=ref[0], ref_id=ref[1], ref_line=seq, bdate=bdate, now=now)
        elif kind == "cogs":
            _move(s, bals[(item_id, wh_id)], kind="cogs_adjustment", qty=0, value=0, cogs=cents,
                  ref_type=ref[0], ref_id=ref[1], ref_line=seq, bdate=bdate, now=now)
            # #198 (PRIME 19.12): remember which sale line carries which part, so a later refund back
            # into stock brings that part back with the goods (restock_for_refund).
            for sale_id, ref_line, ours, others, part in (per_sale[0] if per_sale else []):
                s.add(LateCostShare(tenant_id=tenant_id, document_id=document_id, credit_id=credit_id, refund_id="", sale_id=sale_id,
                                    sale_ref_line=ref_line, part=seq, item_id=item_id, warehouse_id=wh_id, qty_micro=ours,
                                    others_micro=others, amount_cents=part, created_at=now))
        else:
            s.add(PriceVariance(tenant_id=tenant_id, document_id=document_id, credit_id=credit_id, seq=seq, item_id=origin, at_item_id=item_id,
                                warehouse_id=wh_id, amount_cents=cents, reason=reason, business_date=bdate,
                                created_at=now))
        seq += 1
    touched: dict[int, set[int]] = {}
    for p in postings:
        if p[0] == "stock":
            touched.setdefault(p[3], set()).add(p[2])
    return {w: sorted(i) for w, i in touched.items()}


_TRACE_DEPTH = 4


def _split(amount: int, weights: list[int]) -> list[int]:
    """``amount`` split by ``weights`` with the largest-remainder method (sums exactly, any sign)."""
    total = sum(weights)
    sign = -1 if amount < 0 else 1
    base = [abs(amount) * w // total for w in weights]
    order = sorted(range(len(weights)), key=lambda i: -(abs(amount) * weights[i] % total))
    for i in order[: abs(amount) - sum(base)]:
        base[i] += 1
    return [sign * b for b in base]


def _restocked_sale_line(s: Session, tenant_id: str, m: StockMovement) -> tuple | None:
    """The (sale, ref_line) of the sale movement a ``refund_restock`` movement puts back (#48)."""
    from .models import RefundLine, SaleLine

    row = s.execute(select(SaleLine.sale_id, SaleLine.line_no).join(
        RefundLine, RefundLine.sale_line_id == SaleLine.id).where(
        RefundLine.tenant_id == tenant_id, RefundLine.refund_id == m.ref_id,
        RefundLine.line_no == m.ref_line)).first()
    return (row[0], component_ref(row[1])) if row else None


def _load_sale_reference_proofs(s: Session, tenant_id: str, sale_ids, cache: dict) -> None:
    """Batch read frozen component provenance, reused across items/transfers.
    No extra query per sale movement; legacy/ambiguous plans remain unproven.
    """
    from .models import Sale, SaleLine
    ids = sorted(set(sale_ids) - set(cache))
    for start in range(0, len(ids), 200):
        batch = ids[start:start + 200]
        sale_info = {sid: (wh, planned) for sid, wh, planned in s.execute(select(
            Sale.id, Sale.stock_warehouse_id, Sale.consumption_planned).where(
            Sale.tenant_id == tenant_id, Sale.id.in_(batch)))}
        quantities = {}
        for sid, no, qty in s.execute(select(SaleLine.sale_id, SaleLine.line_no, SaleLine.quantity).where(
                SaleLine.tenant_id == tenant_id, SaleLine.sale_id.in_(batch))):
            quantities.setdefault(sid, {})[no] = qty
        plans = {}
        for p in s.scalars(select(SaleConsumptionPlan).where(SaleConsumptionPlan.tenant_id == tenant_id,
                                                             SaleConsumptionPlan.sale_id.in_(batch))):
            plans.setdefault(p.sale_id, []).append(p)
        for sid in batch:
            cache[sid] = None
            if sid not in sale_info or not sale_info[sid][1]:
                continue
            rows = plans.get(sid, [])
            try:
                plan_modes(rows, quantities.get(sid, {}), sale_info[sid][0])
            except StockReferenceError:
                continue
            cache[sid] = {p.ref_line: (p.item_id, p.warehouse_id, p.qty_micro) for p in rows}


def _trace_difference(s: Session, tenant_id: str, origin: int, item_id: int, wh_id: int, in_ids: list[int],
                      qty_in: int, amount: int, bal_of, out: list[tuple], depth: int,
                      reference_proofs: dict) -> None:
    """Place ``amount`` (the price difference of ``qty_in`` units that entered (item, wh) through the
    movements ``in_ids``) where those units are now. Appends (kind, origin, item, wh, cents, reason).

    The movements of (item, wh) from the first inflow on are replayed in order, keeping apart the
    units of this inflow ("ours") and any other stock ("others"):

    - an outflow while there is no other stock is certainly ours; while none of ours is left it is
      certainly not ours (review 18.12: A sold to zero before B arrived -> A's difference is COGS,
      not B's stock value; goods moved away and partly back are counted where they are now, per
      warehouse, not by the current balance);
    - an outflow from mixed stock takes the other stock first (ours stays on hand as long as the
      quantity allows), but is marked uncertain;
    - the share of ours still on hand stays in this stock (ADR-0011). The rest follows the outflows
      that took ours: sales -> COGS, a transfer -> the same rule at the other warehouse, a
      production batch -> the same rule on its output. When an uncertain (mixed) outflow took part,
      it is followed only if all of ours left one way;
    - anything else (mixed stock going several ways, supplier return, unexplained quantity, too
      deep) is an open variance with the reason - never a guess, never COGS by default."""
    if amount == 0:
        return
    if not in_ids or qty_in <= 0:
        out.append(("variance", origin, item_id, wh_id, amount, "no_inflow"))
        return
    first = min(in_ids)
    inflows = set(in_ids)
    here = (StockMovement.tenant_id == tenant_id, StockMovement.item_id == item_id,
            StockMovement.warehouse_id == wh_id)
    others = int(s.scalar(select(func.coalesce(func.sum(StockMovement.qty_micro), 0)).where(
        *here, StockMovement.id < first)) or 0)       # PostgreSQL SUM is NUMERIC -> Decimal
    ours = 0
    mixed = False
    unsure_back = False
    dest: dict[tuple, int] = {}
    sold: dict[tuple, list[int]] = {}      # (sale, ref_line) -> [ours taken, others taken, ours back, others back]
    _load_sale_reference_proofs(s, tenant_id, s.scalars(select(StockMovement.ref_id).where(
        *here, StockMovement.id >= first, StockMovement.kind == "sale_consumption").distinct()), reference_proofs)
    for m in s.scalars(select(StockMovement).where(*here, StockMovement.id >= first).order_by(StockMovement.id)):
        q = m.qty_micro
        if q == 0:
            continue
        if m.id in inflows:
            ours += q
            continue
        if q > 0:
            rec = sold.get(_restocked_sale_line(s, tenant_id, m)) if m.kind == "refund_restock" else None
            if rec is None:              # not from a sale of ours (or before this inflow): other stock
                others += q
                continue
            # AION 20:29 (#198): a refund puts the sale's own units back. Which ones is certain only
            # when that sale took ours alone or others alone; from a mixed sale only the lower bound
            # of ours is counted back, and the rest of the difference stays open ("mixed_refund").
            if rec[0] and rec[1]:
                unsure_back = True
            back_others = min(q, rec[1] - rec[3])
            back_ours = min(q - back_others, rec[0] - rec[2])
            rec[2] += back_ours
            rec[3] += q - back_ours
            ours += back_ours
            others += q - back_ours
            if back_ours:
                dest[("cogs",)] -= back_ours
                if not dest[("cogs",)]:
                    del dest[("cogs",)]
            continue
        take = -q
        if others > 0 and ours > 0:
            mixed = True
        from_others = min(take, max(others, 0))
        from_ours = min(take - from_others, ours)
        others -= take - from_ours                 # beyond ours it is other (or negative) stock
        ours -= from_ours
        if m.kind == "sale_consumption":
            proof = reference_proofs.get(m.ref_id)
            if proof is None or proof.get(m.ref_line) != (m.item_id, m.warehouse_id, take):
                if from_ours:
                    key = ("other", "ambiguous_sale_ref")
                    dest[key] = dest.get(key, 0) + from_ours
                continue
            rec = sold.setdefault((m.ref_id, m.ref_line), [0, 0, 0, 0])
            rec[0] += from_ours
            rec[1] += take - from_ours
            if from_ours == 0:
                continue
            key = ("cogs",)
        elif from_ours == 0:
            continue
        elif m.kind == "transfer_out":
            key = ("transfer", m.ref_id)
        elif m.kind == "production_consumption":
            key = ("production", m.ref_id)
        else:
            key = ("other", m.kind)
        dest[key] = dest.get(key, 0) + from_ours
    still = min(max(ours, 0), qty_in)
    to_stock = amount if still == qty_in else muldiv(amount, still, qty_in)
    if to_stock:
        out.append(("stock", origin, item_id, wh_id, to_stock, ""))
    rest = amount - to_stock
    if rest == 0:
        return
    if unsure_back:
        out.append(("variance", origin, item_id, wh_id, rest, "mixed_refund"))
        return
    if depth >= _TRACE_DEPTH:
        out.append(("variance", origin, item_id, wh_id, rest, "too_deep"))
        return
    if not dest or sum(dest.values()) != qty_in - still:
        out.append(("variance", origin, item_id, wh_id, rest, "unexplained"))
        return
    if not mixed or len(dest) == 1:
        keys = sorted(dest)
        shares = dict(zip(keys, _split(rest, [dest[k] for k in keys])))
    else:
        out.append(("variance", origin, item_id, wh_id, rest, "mixed_stock"))
        return
    for key, cents in shares.items():
        if cents == 0:
            continue
        if key[0] == "cogs":
            # the sale lines that still hold units of ours, each with its exact part (sums to ``cents``)
            lines = sorted((k, r[0] - r[2], r[1] - r[3]) for k, r in sold.items() if r[0] - r[2] > 0)
            parts = _split(cents, [ours for _, ours, _ in lines])
            out.append(("cogs", origin, item_id, wh_id, cents, "",
                        [(k[0], k[1], ours, others, part) for (k, ours, others), part in zip(lines, parts)]))
        elif key[0] == "transfer":
            legs = list(s.scalars(select(StockMovement).where(
                StockMovement.tenant_id == tenant_id, StockMovement.kind == "transfer_in",
                StockMovement.ref_type == "transfer", StockMovement.ref_id == key[1],
                StockMovement.item_id == item_id)))
            to_wh = legs[0].warehouse_id if legs else wh_id
            _trace_difference(s, tenant_id, origin, item_id, to_wh, [m.id for m in legs],
                              sum(m.qty_micro for m in legs), cents, bal_of, out, depth + 1, reference_proofs)
        elif key[0] == "production":
            made = list(s.scalars(select(StockMovement).where(
                StockMovement.tenant_id == tenant_id, StockMovement.kind == "production_output",
                StockMovement.ref_type == "production", StockMovement.ref_id == key[1])))
            if len(made) != 1:
                out.append(("variance", origin, item_id, wh_id, cents, "production_output"))
                continue
            m = made[0]
            _trace_difference(s, tenant_id, origin, m.item_id, m.warehouse_id, [m.id], m.qty_micro, cents,
                              bal_of, out, depth + 1, reference_proofs)
        else:
            out.append(("variance", origin, item_id, wh_id, cents, key[1][:32]))


def price_variances(s: Session, tenant_id: str, warehouse_ids: set[int] | None = None) -> list[dict]:
    """Open late-invoice differences that need a finance decision (never COGS by default).
    With ``warehouse_ids``: only when both the invoice and its delivery note are papers of these warehouses (F115)."""
    note = aliased(SupplierDocument)
    scope = [] if warehouse_ids is None else [
        SupplierDocument.warehouse_id.in_(warehouse_ids), or_(note.id.is_(None), note.warehouse_id.in_(warehouse_ids)),
        SupplierDocument.id.not_in(_with_a_note_elsewhere(tenant_id, warehouse_ids))]
    rows = s.execute(select(PriceVariance, SupplierDocument.doc_no)
                     .join(SupplierDocument, SupplierDocument.id == PriceVariance.document_id)
                     .outerjoin(note, (note.id == SupplierDocument.matches_document_id) & (note.tenant_id == tenant_id))
                     .where(PriceVariance.tenant_id == tenant_id, SupplierDocument.tenant_id == tenant_id, *scope)
                     .order_by(PriceVariance.id))
    return [{"id": v.id, "document_id": v.document_id, "doc_no": doc_no, "seq": v.seq, "item_id": v.item_id,
             "at_item_id": v.at_item_id, "warehouse_id": v.warehouse_id, "amount_cents": v.amount_cents,
             "reason": v.reason, "business_date": v.business_date.isoformat()} for v, doc_no in rows]


def return_to_supplier(s: Session, tenant_id: str, document_id: str, *, item_id: int, qty_micro: int,
                       return_no: str, now: datetime, actor: str | None = None,
                       bdate: date | None = None) -> tuple[SupplierReturn, bool]:
    """Partial return of received goods at current average cost.

    The return note number is stored and is the idempotency key: the same (document, number,
    item) again returns the first return (created=False) and moves nothing; the same number
    with another quantity is refused."""
    return_no = return_no.strip()
    if not return_no:
        raise InvalidInventory("return number is required")
    doc = s.scalar(select(SupplierDocument).where(SupplierDocument.id == document_id,
                                                  SupplierDocument.tenant_id == tenant_id))
    if doc is None or doc.status != "posted" or (doc.doc_type == "invoice" and doc.matches_document_id):
        raise InvalidInventory("returns are made against the posted receipt document")

    def same() -> SupplierReturn | None:
        return s.scalar(select(SupplierReturn).where(
            SupplierReturn.tenant_id == tenant_id, SupplierReturn.document_id == document_id,
            SupplierReturn.return_no == return_no, SupplierReturn.item_id == item_id))

    def replay(r: SupplierReturn) -> tuple[SupplierReturn, bool]:
        if r.qty_micro != qty_micro:
            raise Conflict("this return number is already used for this item with another quantity")
        return r, False

    if (r := same()) is not None:
        return replay(r)
    received = sum(ln.qty_micro for ln in received_lines(s, doc) if ln.item_id == item_id)
    returned = s.scalar(select(func.coalesce(func.sum(-StockMovement.qty_micro), 0)).where(
        StockMovement.tenant_id == tenant_id, StockMovement.kind == "supplier_return",
        StockMovement.ref_type == "supplier_document", StockMovement.ref_id == document_id,
        StockMovement.item_id == item_id)) or 0
    if qty_micro <= 0 or returned + qty_micro > received:
        raise InvalidInventory("cannot return more than was received on this document")
    bal = _lock_balances(s, tenant_id, [(item_id, doc.warehouse_id)])[(item_id, doc.warehouse_id)]
    n = s.scalar(select(func.count()).select_from(StockMovement).where(
        StockMovement.tenant_id == tenant_id, StockMovement.kind == "supplier_return",
        StockMovement.ref_id == document_id)) or 0
    day = bdate or now.date()
    cost = _consume(s, bal, qty_micro, kind="supplier_return", ref_type="supplier_document", ref_id=document_id,
                    ref_line=1000 + n, bdate=day, now=now, to_cogs=False)
    r = SupplierReturn(tenant_id=tenant_id, document_id=document_id, return_no=return_no, item_id=item_id,
                       qty_micro=qty_micro, value_cents=cost, ref_line=1000 + n, business_date=day,
                       returned_by=actor, created_at=now)
    s.add(r)
    _stock_changed(s, tenant_id, doc.warehouse_id, [item_id], "supplier_return", document_id, now)
    try:
        s.commit()
    except IntegrityError:
        s.rollback()
        if (r := same()) is not None:       # the same return arrived twice at once: one of them wins
            return replay(r)
        raise Conflict("concurrent return; retry") from None
    return r, True


def supplier_returns(s: Session, tenant_id: str, document_ids: set[str] | None = None) -> dict[str, list[dict]]:
    """Returns for the selected receipt documents, oldest first."""
    q = select(SupplierReturn, Item).join(Item, Item.id == SupplierReturn.item_id).where(
        SupplierReturn.tenant_id == tenant_id, Item.tenant_id == tenant_id)
    if document_ids is not None:
        q = q.where(SupplierReturn.document_id.in_(document_ids))
    rows = s.execute(q.order_by(SupplierReturn.id)).all()
    out: dict[str, list[dict]] = {}
    for r, it in rows:
        out.setdefault(r.document_id, []).append(
            {"return_no": r.return_no, "item_id": r.item_id, "name": it.name, "uom": it.uom,
             "qty_micro": r.qty_micro, "value_cents": r.value_cents, "business_date": r.business_date.isoformat(),
             "returned_by": r.returned_by})
    return out


# ------------------------------------------------------------- transfers (#14)


@dataclass
class TransferLine:
    item_id: int
    qty_micro: int


def _transfer_out(s: Session, tenant_id: str, key: str) -> dict | None:
    rows = s.execute(select(StockMovement, Item).join(Item, Item.id == StockMovement.item_id).where(
        StockMovement.tenant_id == tenant_id, StockMovement.ref_type == "transfer", StockMovement.ref_id == key)
        .order_by(StockMovement.ref_line, StockMovement.qty_micro)).all()
    if not rows:
        return None
    outs = [m for m, _ in rows if m.kind == "transfer_out"]
    ins = [m for m, _ in rows if m.kind == "transfer_in"]
    names = {it.id: (it.sku, it.name, it.uom) for _, it in rows}
    return {"id": key, "from_warehouse_id": outs[0].warehouse_id, "to_warehouse_id": ins[0].warehouse_id,
            "business_date": outs[0].business_date.isoformat(), "created_at": outs[0].created_at.isoformat(),
            "value_cents": sum(-m.value_cents for m in outs),
            "lines": [{"line_no": m.ref_line, "item_id": m.item_id, "sku": names[m.item_id][0],
                       "name": names[m.item_id][1], "uom": names[m.item_id][2], "qty_micro": -m.qty_micro,
                       "value_cents": -m.value_cents} for m in outs]}


def stage_transfer(s: Session, *, from_warehouse_id: int, to_warehouse_id: int,
                   lines: list[TransferLine], key: str, now: datetime, bals: dict, bdate: date | None = None) -> int:
    """Shared paired ledger mutation on already locked balances. Never commits.
    Caller owns the transaction and audit/event recording. ``now`` = when the goods moved (F156), ``bdate`` = the
    day of the books it belongs to (after midnight a UTC day is still yesterday's)."""
    bdate = bdate or now.date()
    short = [ln.item_id for ln in lines if bals[(ln.item_id, from_warehouse_id)].qty_micro < ln.qty_micro
             # counted after they left: the number on the shelf is already without them
             and _counted_after(s, bals[(ln.item_id, from_warehouse_id)], now) is None]
    if short:
        raise InvalidInventory(f"not enough stock to move for item(s) {', '.join(map(str, short))}")
    total = 0
    for i, ln in enumerate(lines, start=1):
        cost = _consume(s, bals[(ln.item_id, from_warehouse_id)], ln.qty_micro, kind="transfer_out",
                        ref_type="transfer", ref_id=key, ref_line=i, bdate=bdate, now=now, to_cogs=False)
        _move(s, bals[(ln.item_id, to_warehouse_id)], kind="transfer_in", qty=ln.qty_micro, value=cost,
              ref_type="transfer", ref_id=key, ref_line=i, bdate=bdate, now=now)
        total += cost
    return total


def transfer(s: Session, tenant_id: str, *, from_warehouse_id: int, to_warehouse_id: int,
             lines: list[TransferLine], key: str, now: datetime, happened_at: datetime | None = None,
             before_commit: Callable[[int], None] | None = None, bdate: date | None = None) -> tuple[dict, bool]:
    """#14: move goods between two warehouses of the tenant at moving-average cost.

    Both legs are written in one transaction; stock value is conserved and nothing goes to COGS.
    A transfer never makes the source negative. Idempotent per key (the movements' ref_id):
    the same key with the same body returns the first result, with another body it is refused.
    Returns (transfer, created)."""
    want = sorted((ln.item_id, ln.qty_micro) for ln in lines)
    done = _transfer_out(s, tenant_id, key)
    if done is not None:
        same = (done["from_warehouse_id"], done["to_warehouse_id"],
                sorted((x["item_id"], x["qty_micro"]) for x in done["lines"]))
        if same != (from_warehouse_id, to_warehouse_id, want):
            raise Conflict("this Idempotency-Key was used for another transfer")
        return done, False
    if from_warehouse_id == to_warehouse_id:
        raise InvalidInventory("choose two different warehouses")
    if not lines or len({ln.item_id for ln in lines}) != len(lines) or any(ln.qty_micro <= 0 for ln in lines):
        raise InvalidInventory("each item once, with a positive quantity")
    moved = moment_of(happened_at, now)
    _warehouse(s, tenant_id, from_warehouse_id)
    _warehouse(s, tenant_id, to_warehouse_id)
    for ln in lines:
        _item(s, tenant_id, ln.item_id)
    bals = _lock_balances(s, tenant_id, [(ln.item_id, w) for ln in lines for w in (from_warehouse_id, to_warehouse_id)])
    try:
        total = stage_transfer(s, from_warehouse_id=from_warehouse_id, to_warehouse_id=to_warehouse_id,
                               lines=lines, key=key, now=moved, bals=bals, bdate=bdate)
    except InvalidInventory:
        s.rollback()
        raise
    if before_commit:
        before_commit(total)          # e.g. the audit row: same transaction as the movements
    ids = [ln.item_id for ln in lines]
    _stock_changed(s, tenant_id, from_warehouse_id, ids, "transfer_out", key, now)
    _stock_changed(s, tenant_id, to_warehouse_id, ids, "transfer_in", key, now)
    try:
        s.commit()
    except IntegrityError:
        s.rollback()          # the same key won a race: answer with that transfer
        again = _transfer_out(s, tenant_id, key)
        if again is None:
            raise
        return transfer(s, tenant_id, from_warehouse_id=from_warehouse_id, to_warehouse_id=to_warehouse_id,
                        lines=lines, key=key, now=now, happened_at=happened_at, before_commit=before_commit, bdate=bdate)
    return _transfer_out(s, tenant_id, key), True


def list_transfers(s: Session, tenant_id: str, limit: int = 50) -> list[dict]:
    keys = s.execute(select(StockMovement.ref_id, func.max(StockMovement.id).label("m")).where(
        StockMovement.tenant_id == tenant_id, StockMovement.kind == "transfer_out")
        .group_by(StockMovement.ref_id).order_by(func.max(StockMovement.id).desc()).limit(limit)).all()
    return [_transfer_out(s, tenant_id, k) for k, _ in keys]


# ------------------------------------------- write-offs and stocktake (#60 S1, gap G1)

WRITE_OFF_REASONS = ("spoiled", "damaged", "expired", "staff", "sample", "other")
SALE_STOCK_EVENTS = ("pos.sale.completed", "pos.refund.completed")


class PendingStockEvents(Conflict):
    code = "pending_stock_events"


class CountOrder(Conflict):
    code = "count_order"


class CountedSince(Conflict):
    """Goods of a document were counted on or after its date: whoever books it says whether they were already there."""
    code = "counted_since"


HAPPENED_DAYS = 92


def moment_of(happened_at: datetime | None, now: datetime) -> datetime:
    """When the goods really moved: now, or a moment a person gives because it is booked later."""
    if happened_at is None:
        return now
    if happened_at.tzinfo is None:
        raise InvalidInventory("happened_at needs a time zone")
    if happened_at > now:
        raise InvalidInventory("goods cannot move at a moment in the future")
    if happened_at < now - timedelta(days=HAPPENED_DAYS):
        raise InvalidInventory(f"happened_at is more than {HAPPENED_DAYS} days ago")
    return happened_at


def counted_since(s: Session, doc: SupplierDocument, day_of) -> list[dict]:
    """Goods this document would bring in that a posted count of its warehouse counted on or after the document's date:
    [{item_id, name, counted_at}], the first such count of each. Empty = nothing to ask."""
    if doc.matches_document_id is not None or doc.status != "draft":
        return []                                       # an invoice of a delivery note moves no goods
    when = func.coalesce(StockCountLine.counted_at, StockCount.as_of)
    found = {}
    for item_id, name, at in s.execute(
            select(StockCountLine.item_id, Item.name, when).join(StockCount, StockCount.id == StockCountLine.count_id)
            .join(Item, Item.id == StockCountLine.item_id)
            .where(StockCount.tenant_id == doc.tenant_id, StockCount.warehouse_id == doc.warehouse_id,
                   StockCount.status == "posted", StockCountLine.tenant_id == doc.tenant_id,
                   StockCountLine.counted_qty_micro.is_not(None),
                   StockCountLine.item_id.in_({ln.item_id for ln in doc.lines})).order_by(when, StockCountLine.id)):
        if day_of(at) >= doc.doc_date:
            found.setdefault(item_id, {"item_id": item_id, "name": name, "counted_at": at.isoformat()})
    return list(found.values())


class CountNotDraft(Conflict):
    code = "count_not_draft"


@dataclass
class WriteOffLine:
    item_id: int | None = None
    qty_micro: int | None = None
    product_id: int | None = None
    quantity: int | None = None


def _write_off_out(s: Session, w: StockWriteOff) -> dict:
    rows = s.execute(select(StockMovement, Item).join(Item, Item.id == StockMovement.item_id).where(
        StockMovement.tenant_id == w.tenant_id, StockMovement.ref_type == "write_off",
        StockMovement.ref_id == w.id).order_by(StockMovement.ref_line, StockMovement.item_id)).all()
    return {"id": w.id, "warehouse_id": w.warehouse_id, "reason": w.reason, "note": w.note,
            "value_cents": w.value_cents, "business_date": w.business_date.isoformat(),
            "created_by": w.created_by, "created_at": w.created_at.isoformat(),
            "lines": [{"line_no": m.ref_line, "item_id": m.item_id, "sku": it.sku, "name": it.name, "uom": it.uom,
                       "qty_micro": -m.qty_micro, "value_cents": -m.value_cents,
                       "negative_stock": m.negative_stock} for m, it in rows]}


def _write_off_plan(s: Session, tenant_id: str, lines: list[WriteOffLine], on: date) -> list[tuple[int, int, int]]:
    """[(ref_line, item_id, qty_micro)]: an item line as is; a menu offer as what one sale of it
    takes from stock (its recipe valid ``on``, or its stocked item)."""
    plan = []
    for n, ln in enumerate(lines, start=1):
        if (ln.item_id is None) == (ln.product_id is None):
            raise InvalidInventory("each line is either an item with qty_micro or a menu offer with quantity")
        if ln.item_id is not None:
            if ln.qty_micro is None or ln.qty_micro <= 0 or ln.quantity is not None:
                raise InvalidInventory("an item line needs a positive qty_micro")
            _item(s, tenant_id, ln.item_id)
            plan.append((component_ref(n), ln.item_id, ln.qty_micro))
            continue
        if ln.quantity is None or ln.quantity <= 0 or ln.qty_micro is not None:
            raise InvalidInventory("a menu offer line needs a positive quantity")
        p = s.scalar(select(Product).where(Product.id == ln.product_id, Product.tenant_id == tenant_id))
        if p is None:
            raise NotFound(f"product {ln.product_id} not found")
        p = stock_source(s, tenant_id, p)
        if p.stock_mode == "item" and p.stock_item_id is not None:
            plan.append((component_ref(n), p.stock_item_id, ln.quantity * QTY_SCALE))
        elif p.stock_mode == "recipe":
            r = recipe_for(s, tenant_id, product_id=p.id, on=on)
            if r is None:
                raise InvalidInventory(f"no recipe valid on {on} for {p.sku}")
            plan.extend((component_ref(n, j), rl.item_id, rl.qty_micro * ln.quantity) for j, rl in enumerate(r.lines, 1))
        else:
            raise InvalidInventory(f"{p.sku} takes nothing from stock: write off its items instead")
    return plan


def write_off(s: Session, tenant_id: str, *, warehouse_id: int, reason: str, note: str | None,
              lines: list[WriteOffLine], key: str, actor: str, now: datetime, bdate: date,
              happened_at: datetime | None = None) -> tuple[dict, bool]:
    """Take goods off the stock without a sale, at moving-average cost. The value is an expense
    (``write_off`` movements, not COGS). Idempotent per key: the same key and body answer with the
    first document (created False); the same key with another body is refused (409)."""
    import hashlib
    import json

    from .services import IdempotencyConflict

    note = (note or "").strip() or None
    body = json.dumps({"w": warehouse_id, "r": reason, "n": note, **({"at": happened_at.isoformat()} if happened_at else {}),
                       "l": [[ln.item_id, ln.qty_micro, ln.product_id, ln.quantity] for ln in lines]},
                      sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(body.encode()).hexdigest()

    def replay() -> tuple[dict, bool] | None:
        w = s.scalar(select(StockWriteOff).where(StockWriteOff.tenant_id == tenant_id,
                                                 StockWriteOff.idempotency_key == key))
        if w is None:
            return None
        if w.request_hash != digest:
            raise IdempotencyConflict("this Idempotency-Key was used for another write-off")
        return _write_off_out(s, w), False

    done = replay()
    if done is not None:
        return done
    if reason not in WRITE_OFF_REASONS:
        raise InvalidInventory(f"reason must be one of {', '.join(WRITE_OFF_REASONS)}")
    if reason == "other" and note is None:
        raise InvalidInventory("say what happened: a note is required for reason 'other'")
    if not lines:
        raise InvalidInventory("a write-off needs at least one line")
    _warehouse(s, tenant_id, warehouse_id)
    gone = moment_of(happened_at, now)
    plan = _write_off_plan(s, tenant_id, lines, bdate)
    wid = str(uuid.uuid4())
    bals = _lock_balances(s, tenant_id, [(item_id, warehouse_id) for _, item_id, _ in plan])
    total = 0
    for ref_line, item_id, q in plan:
        total += _consume(s, bals[(item_id, warehouse_id)], q, kind="write_off", ref_type="write_off", ref_id=wid,
                          ref_line=ref_line, bdate=bdate, now=gone, to_cogs=False)
    w = StockWriteOff(id=wid, tenant_id=tenant_id, warehouse_id=warehouse_id, reason=reason, note=note,
                      value_cents=total, idempotency_key=key, request_hash=digest, business_date=bdate,
                      created_by=actor, created_at=now)
    # Everything that can flush the document row (the event's queries autoflush) is inside the try:
    # when the same key won a race, the rollback also undoes this request's stock movements.
    try:
        s.add(w)
        _stock_changed(s, tenant_id, warehouse_id, [i for _, i, _ in plan], "write_off", wid, now)
        s.commit()
    except IntegrityError:
        s.rollback()
        again = replay()
        if again is None:
            raise
        return again
    return _write_off_out(s, w), True


def list_write_offs(s: Session, tenant_id: str, location_ids: set[int] | None = None, limit: int = 50) -> list[dict]:
    q = select(StockWriteOff).where(StockWriteOff.tenant_id == tenant_id)
    if location_ids is not None:
        q = q.join(Warehouse, Warehouse.id == StockWriteOff.warehouse_id).where(Warehouse.location_id.in_(location_ids))
    return [_write_off_out(s, w) for w in s.scalars(q.order_by(StockWriteOff.created_at.desc()).limit(limit))]


def _last_posted_as_of(s: Session, tenant_id: str, warehouse_id: int, *, besides: str | None = None):
    q = select(StockCount.as_of).where(StockCount.tenant_id == tenant_id, StockCount.warehouse_id == warehouse_id,
                                       StockCount.status == "posted")
    if besides is not None:
        q = q.where(StockCount.id != besides)
    return s.scalar(q.order_by(StockCount.as_of.desc()).limit(1))


def _book_at(s: Session, tenant_id: str, warehouse_id: int, as_of: datetime,
             item_ids: list[int] | None = None) -> dict[int, int]:
    """Book quantity of each item in the warehouse at the moment ``as_of``: the sum of its
    movements that happened by then (sales carry the sale time, so a sale after ``as_of``
    is not in it even if it was consumed before the count is posted)."""
    q = (select(StockMovement.item_id, func.sum(StockMovement.qty_micro))
         .where(StockMovement.tenant_id == tenant_id, StockMovement.warehouse_id == warehouse_id,
                StockMovement.created_at <= as_of).group_by(StockMovement.item_id))
    if item_ids is not None:
        q = q.where(StockMovement.item_id.in_(item_ids))
    return {i: int(qty) for i, qty in s.execute(q)}


def _book_when_counted(s: Session, c: StockCount) -> dict[int, int]:
    """Book quantity of each COUNTED item at the moment that item was counted: what the tills sold between the
    start of the count and that shelf is already gone from both sides."""
    at = func.coalesce(StockCountLine.counted_at, c.as_of)
    return {i: int(qty) for i, qty in s.execute(
        select(StockMovement.item_id, func.sum(StockMovement.qty_micro))
        .join(StockCountLine, and_(StockCountLine.count_id == c.id, StockCountLine.tenant_id == c.tenant_id,
                                   StockCountLine.item_id == StockMovement.item_id))
        .where(StockMovement.tenant_id == c.tenant_id, StockMovement.warehouse_id == c.warehouse_id,
               StockCountLine.counted_qty_micro.is_not(None), StockMovement.created_at <= at)
        .group_by(StockMovement.item_id))}


def _counted_later(s: Session, c: StockCount, lines: list[StockCountLine]) -> list[int]:
    """Items another POSTED count of this warehouse counted at the same moment or after: its difference is already
    in stock, so an older number would be booked on top of it."""
    last = dict(s.execute(
        select(StockCountLine.item_id, func.max(func.coalesce(StockCountLine.counted_at, StockCount.as_of)))
        .join(StockCount, StockCount.id == StockCountLine.count_id)
        .where(StockCount.tenant_id == c.tenant_id, StockCount.warehouse_id == c.warehouse_id,
               StockCount.status == "posted", StockCount.id != c.id, StockCountLine.tenant_id == c.tenant_id,
               StockCountLine.counted_qty_micro.is_not(None)).group_by(StockCountLine.item_id)).all())
    return [ln.item_id for ln in lines if ln.item_id in last and last[ln.item_id] >= (ln.counted_at or c.as_of)]


def _count(s: Session, tenant_id: str, count_id: str, *, lock: bool = False) -> StockCount:
    q = select(StockCount).where(StockCount.id == count_id, StockCount.tenant_id == tenant_id)
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    c = s.scalar(q)
    if c is None:
        raise NotFound("stock count not found")
    return c


def create_count(s: Session, tenant_id: str, *, warehouse_id: int, as_of: datetime | None, note: str | None,
                 actor: str, now: datetime) -> StockCount:
    """A draft count of one warehouse. Without ``as_of`` the shelves are counted as you go, each item at its own
    moment. ``as_of`` = everything was counted then (typed in from paper): not in the future and after the last
    posted count of that warehouse."""
    _warehouse(s, tenant_id, warehouse_id)
    as_you_go = as_of is None
    as_of = as_of or now
    if as_of.tzinfo is None:
        raise InvalidInventory("as_of needs a time zone")
    if as_of > now:
        raise InvalidInventory("a count cannot be at a moment in the future")
    last = _last_posted_as_of(s, tenant_id, warehouse_id)
    if last is not None and as_of <= last:
        raise CountOrder(f"a count of this warehouse at {last.isoformat()} is already posted: count after it")
    c = StockCount(id=str(uuid.uuid4()), tenant_id=tenant_id, warehouse_id=warehouse_id, status="draft",
                   as_of=as_of, as_you_go=as_you_go, note=(note or "").strip() or None, gain_cents=0, loss_cents=0, created_by=actor,
                   created_at=now)
    s.add(c)
    s.commit()
    return c


def set_count_lines(s: Session, tenant_id: str, count_id: str, lines: list[tuple],
                    *, now: datetime) -> StockCount:
    """Enter counted quantities [(item_id, counted_qty_micro or None, confirm_zero[, seconds since counted])] on a
    draft. A number sent again unchanged keeps the moment it was counted."""
    c = _count(s, tenant_id, count_id, lock=True)
    if c.status != "draft":
        raise CountNotDraft(f"this count is {c.status}: it cannot be changed")
    if len({ln[0] for ln in lines}) != len(lines):
        raise InvalidInventory("each item once")
    existing = {ln.item_id: ln for ln in s.scalars(select(StockCountLine).where(
        StockCountLine.tenant_id == tenant_id, StockCountLine.count_id == c.id))}
    for item_id, counted, zero, *ago in lines:
        if counted is not None and counted < 0:
            raise InvalidInventory("a counted quantity cannot be negative")
        _item(s, tenant_id, item_id)
        ln = existing.get(item_id)
        if ln is None:
            ln = StockCountLine(tenant_id=tenant_id, count_id=c.id, item_id=item_id)
            s.add(ln)
        if counted != ln.counted_qty_micro:
            ln.counted_at = max(now - timedelta(seconds=sum(ago)), c.as_of) if c.as_you_go and counted is not None else None
        ln.counted_qty_micro = counted
        ln.confirm_zero = bool(zero)
    s.commit()
    return c


def cancel_count(s: Session, tenant_id: str, count_id: str) -> StockCount:
    c = _count(s, tenant_id, count_id, lock=True)
    if c.status == "cancelled":
        return c
    if c.status != "draft":
        raise CountNotDraft("a posted count cannot be cancelled")
    c.status = "cancelled"
    s.commit()
    return c


def _pending_stock_events(s: Session, tenant_id: str, wh: Warehouse, as_of: datetime) -> int:
    """Sales/refunds that happened by ``as_of`` but whose stock effect is not booked yet."""
    from sqlalchemy import or_

    from .models import EventConsumer, OutboxEvent

    cursor = s.scalar(select(EventConsumer.cursor).where(EventConsumer.tenant_id == tenant_id,
                                                         EventConsumer.name == "stock.consume")) or 0
    return s.scalar(select(func.count()).select_from(OutboxEvent).where(
        OutboxEvent.tenant_id == tenant_id, OutboxEvent.type.in_(SALE_STOCK_EVENTS),
        OutboxEvent.recorded_seq > cursor, OutboxEvent.occurred_at <= as_of,
        or_(OutboxEvent.location_id.is_(None), OutboxEvent.location_id == wh.location_id))) or 0


def post_count(s: Session, tenant_id: str, count_id: str, *, actor: str, now: datetime,
               bdate_for) -> tuple[StockCount, bool]:
    """Book the counted differences. For each counted item: adjustment = counted - book at
    the moment it was counted, applied to the CURRENT balance (movements after that stay). Gains are valued
    at the warehouse's moving-average cost (``last_unit_cost_micro``: the average after the last
    movement that left a positive balance, so an empty or negative stock uses the last known
    average; ADR-0011). It is NOT a last purchase price - nothing stores one. Losses leave at
    moving-average cost (expense, not COGS); see STOCKTAKE_WRITE_OFF.md. Movements carry
    that moment as ``created_at``. Uncounted items change nothing. Returns (count, posted now)."""
    c = _count(s, tenant_id, count_id, lock=True)
    if c.status == "posted":
        return c, False
    if c.status != "draft":
        raise CountNotDraft(f"this count is {c.status}")
    wh = s.scalar(select(Warehouse).where(Warehouse.id == c.warehouse_id, Warehouse.tenant_id == tenant_id)
                  .with_for_update().execution_options(populate_existing=True))
    last = _last_posted_as_of(s, tenant_id, c.warehouse_id, besides=c.id)
    if not c.as_you_go and last is not None and c.as_of <= last:
        s.rollback()
        raise CountOrder(f"a count of this warehouse at {last.isoformat()} is already posted: count again after it")
    lines = [ln for ln in s.scalars(select(StockCountLine).where(
        StockCountLine.tenant_id == tenant_id, StockCountLine.count_id == c.id).order_by(StockCountLine.item_id))
        if ln.counted_qty_micro is not None]
    when = {ln.item_id: ln.counted_at or c.as_of for ln in lines}
    pending = _pending_stock_events(s, tenant_id, wh, max(when.values(), default=c.as_of))
    if pending:
        s.rollback()
        raise PendingStockEvents(f"{pending} sale(s)/refund(s) up to the count moment are not in stock yet: "
                                 "try again in a moment")
    later = _counted_later(s, c, lines)
    if later:
        s.rollback()
        raise CountOrder(f"counted later in a count that is already posted: {', '.join(sorted(_item(s, tenant_id, i).name for i in later))}")
    zero = [ln.item_id for ln in lines if ln.counted_qty_micro == 0 and not ln.confirm_zero]
    if zero:
        s.rollback()
        raise InvalidInventory(f"confirm that nothing is left of item(s) {', '.join(map(str, zero))}")
    bals = _lock_balances(s, tenant_id, [(ln.item_id, c.warehouse_id) for ln in lines])
    book = _book_when_counted(s, c)               # read under the lock: nothing can be booked in between
    gain = loss = 0
    for n, ln in enumerate(lines, start=1):
        bal = bals[(ln.item_id, c.warehouse_id)]
        b, at = book.get(ln.item_id, 0), when[ln.item_id]
        adj = ln.counted_qty_micro - b
        value = 0
        if adj > 0:
            value = muldiv(bal.last_unit_cost_micro, adj, QTY_SCALE * QTY_SCALE)
            _move(s, bal, kind="count_gain", qty=adj, value=value, ref_type="stock_count", ref_id=c.id, ref_line=n,
                  bdate=bdate_for(at), now=at)
            gain += value
        elif adj < 0:
            value = -_consume(s, bal, -adj, kind="count_loss", ref_type="stock_count", ref_id=c.id, ref_line=n,
                              bdate=bdate_for(at), now=at, to_cogs=False)
            loss -= value
        ln.book_qty_micro, ln.adjustment_qty_micro, ln.adjustment_value_cents = b, adj, value
    done = s.execute(update(StockCount).where(StockCount.id == c.id, StockCount.tenant_id == tenant_id,
                                              StockCount.status == "draft")
                     .values(status="posted", posted_by=actor, posted_at=now, gain_cents=gain, loss_cents=loss))
    if done.rowcount != 1:
        s.rollback()
        return _count(s, tenant_id, count_id, lock=False), False
    changed = [ln.item_id for ln in lines if ln.adjustment_qty_micro]
    if changed:
        _stock_changed(s, tenant_id, c.warehouse_id, changed, "stock_count", c.id, now)
    s.commit()
    return _count(s, tenant_id, count_id, lock=False), True


def _count_helps(s: Session, tenant_id: str, items: dict[int, Item]) -> tuple[dict, dict, dict]:
    """What finds the goods at the shelf: their cases (the largest first), the codes on them, their group."""
    from .item_groups import list_groups
    packs, codes = defaultdict(list), defaultdict(list)
    for p in s.scalars(select(ItemPack).where(ItemPack.tenant_id == tenant_id, ItemPack.item_id.in_(items), ItemPack.active)
                       .order_by(ItemPack.qty_micro.desc(), ItemPack.id)):
        packs[p.item_id].append({"name": p.name, "qty_micro": p.qty_micro, "barcode": p.barcode})
    for item_id, code in s.execute(select(Product.stock_item_id, ProductBarcode.code)
                                   .join(ProductBarcode, and_(ProductBarcode.product_id == Product.id, ProductBarcode.tenant_id == tenant_id))
                                   .where(Product.tenant_id == tenant_id, Product.stock_mode == "item", Product.stock_item_id.in_(items))
                                   .order_by(ProductBarcode.code)):
        codes[item_id].append(code)
    return packs, codes, {g["id"]: g["path"] for g in list_groups(s, tenant_id)}


def _late_of(s: Session, c: StockCount) -> dict[int, tuple[int, int]]:
    """What reached the books after this count although it happened before it: item -> (quantity, value) by which the
    confirmed difference is smaller (or, for goods that came in, larger)."""
    at = func.coalesce(StockCountLine.counted_at, c.as_of)
    return {i: (int(q), int(v)) for i, q, v in s.execute(
        select(StockMovement.item_id, func.sum(StockMovement.qty_micro), func.sum(StockMovement.value_cents))
        .join(StockCountLine, and_(StockCountLine.count_id == c.id, StockCountLine.tenant_id == c.tenant_id,
                                   StockCountLine.item_id == StockMovement.item_id))
        .where(StockMovement.tenant_id == c.tenant_id, StockMovement.warehouse_id == c.warehouse_id,
               StockMovement.ref_type == LATE, StockMovement.created_at == at).group_by(StockMovement.item_id))}


def count_out(s: Session, c: StockCount, *, blind: bool = False) -> dict:
    """A count with one line per item that has stock in the warehouse (or was entered).
    ``blind`` hides the book quantities and differences, so the counter is not led by them."""
    s.refresh(c)
    stored = {ln.item_id: ln for ln in s.scalars(select(StockCountLine).where(
        StockCountLine.tenant_id == c.tenant_id, StockCountLine.count_id == c.id))}
    bals = {b.item_id: b for b in s.scalars(select(StockBalance).where(
        StockBalance.tenant_id == c.tenant_id, StockBalance.warehouse_id == c.warehouse_id))}
    ids = sorted(set(stored) | set(bals))
    items = {it.id: it for it in s.scalars(select(Item).where(Item.tenant_id == c.tenant_id, Item.id.in_(ids)))} \
        if ids else {}
    # Read before the book: a sale booked in between then shows as still pending, never as final.
    pending = 0
    if c.status == "draft":
        wh = s.scalar(select(Warehouse).where(Warehouse.id == c.warehouse_id, Warehouse.tenant_id == c.tenant_id))
        pending = _pending_stock_events(s, c.tenant_id, wh, max(
            (ln.counted_at or c.as_of for ln in stored.values() if ln.counted_qty_micro is not None), default=c.as_of))
    book = {}
    if c.status == "draft":                 # goods not counted yet: what the book says now (as you go) or then
        book = {i: b.qty_micro for i, b in bals.items()} if c.as_you_go \
            else _book_at(s, c.tenant_id, c.warehouse_id, c.as_of)
        book.update({i: 0 for i, ln in stored.items() if ln.counted_qty_micro is not None})
        book.update(_book_when_counted(s, c))
    late = _late_of(s, c) if c.status == "posted" else {}
    packs, codes, groups = _count_helps(s, c.tenant_id, items)
    out_lines, gain, loss, counted = [], 0, 0, 0
    for i in sorted(ids, key=lambda i: (items[i].name.lower(), i)):
        ln, it, bal = stored.get(i), items[i], bals.get(i)
        row = {"item_id": i, "sku": it.sku, "name": it.name, "uom": it.uom,
               "counted_qty_micro": ln.counted_qty_micro if ln else None,
               "confirm_zero": bool(ln.confirm_zero) if ln else False,
               "counted_at": ln.counted_at.isoformat() if ln and ln.counted_at else None,
               "group": groups.get(it.group_id), "packs": packs.get(i, []), "barcodes": codes.get(i, [])}
        if row["counted_qty_micro"] is not None:
            counted += 1
        if not blind:
            if c.status == "posted":
                b, adj, val = (ln.book_qty_micro, ln.adjustment_qty_micro, ln.adjustment_value_cents) if ln \
                    else (None, None, None)
            else:
                b, adj, val = book.get(i, 0), None, None
                if row["counted_qty_micro"] is not None:
                    adj = row["counted_qty_micro"] - b
                    if adj > 0:
                        val = muldiv(bal.last_unit_cost_micro if bal else 0, adj, QTY_SCALE * QTY_SCALE)
                    elif adj < 0 and bal is not None:
                        val = -(muldiv(bal.value_cents, -adj, bal.qty_micro) if bal.qty_micro >= -adj
                                else _negative_cost(bal, -adj))
                    else:
                        val = 0
            row.update({"book_qty_micro": b, "adjustment_qty_micro": adj, "adjustment_value_cents": val})
            row["late_qty_micro"], row["late_value_cents"] = late.get(i, (0, 0))
            if val:
                gain, loss = (gain + val, loss) if val > 0 else (gain, loss - val)
        out_lines.append(row)
    summary = {"lines": len(out_lines), "counted": counted, "uncounted": len(out_lines) - counted}
    if not blind:
        if c.status == "posted":
            gain, loss = c.gain_cents, c.loss_cents
        summary.update({"gain_cents": gain, "loss_cents": loss, "net_cents": gain - loss,
                        "late_cents": sum(v for _, v in late.values())})
    return {"id": c.id, "warehouse_id": c.warehouse_id, "status": c.status, "as_of": c.as_of.isoformat(),
            "as_you_go": c.as_you_go, "note": c.note, "created_by": c.created_by, "created_at": c.created_at.isoformat(),
            "posted_by": c.posted_by, "posted_at": c.posted_at.isoformat() if c.posted_at else None,
            "blind": blind, "pending_stock_events": pending, "summary": summary, "lines": out_lines}


def list_counts(s: Session, tenant_id: str, location_ids: set[int] | None = None, limit: int = 50) -> list[dict]:
    q = select(StockCount).where(StockCount.tenant_id == tenant_id)
    if location_ids is not None:
        q = q.join(Warehouse, Warehouse.id == StockCount.warehouse_id).where(Warehouse.location_id.in_(location_ids))
    return [{"id": c.id, "warehouse_id": c.warehouse_id, "status": c.status, "as_of": c.as_of.isoformat(),
             "note": c.note, "gain_cents": c.gain_cents, "loss_cents": c.loss_cents, "created_by": c.created_by,
             "posted_by": c.posted_by, "posted_at": c.posted_at.isoformat() if c.posted_at else None}
            for c in s.scalars(q.order_by(StockCount.as_of.desc(), StockCount.created_at.desc()).limit(limit))]


# ------------------------------------------------------------- recipes


def with_loss(clean_micro: int, loss_bp: int) -> int:
    """What is taken from stock so that ``clean_micro`` is left once ``loss_bp`` of it is thrown away."""
    return muldiv(clean_micro, 10_000, 10_000 - loss_bp)


def clean_qty(qty_micro: int, loss_bp: int | None) -> int:
    return muldiv(qty_micro, 10_000 - (loss_bp or 0), 10_000)


def keep_loss(lines, before: Recipe | None) -> list[tuple[int, int, int | None]]:
    """A file or a change of goods says only what is taken from stock: goods that stay in the recipe keep their loss."""
    was: dict[int, set] = {}
    for ln in before.lines if before else ():
        was.setdefault(ln.item_id, set()).add(ln.loss_bp)
    return [(i, q, next(iter(was[i])) if len(was.get(i, ())) == 1 else None) for i, q in lines]


def set_recipe(s: Session, tenant_id: str, *, product_id: int | None, output_item_id: int | None,
               lines: list[tuple], yield_micro: int, valid_from: date, now: datetime, today: date) -> Recipe:
    """New version of a menu-offer recipe (per portion) or a batch recipe. ``today`` = the running business day.
    ``lines``: goods, what is taken from stock and, if some of it is thrown away, that share."""
    losses = [ln[2] if len(ln) > 2 else None for ln in lines]
    lines = [(ln[0], ln[1]) for ln in lines]
    if (product_id is None) == (output_item_id is None):
        raise InvalidInventory("a recipe is either for a menu offer or produces an item")
    if not lines or yield_micro <= 0 or any(q <= 0 for _, q in lines):
        raise InvalidInventory("recipe lines and yield must be positive")
    if output_item_id is not None and any(i == output_item_id for i, _ in lines):
        raise InvalidInventory("a recipe cannot consume its own output")
    if product_id is not None:
        p = s.scalar(select(Product).where(Product.id == product_id, Product.tenant_id == tenant_id)
                     .with_for_update(key_share=True).execution_options(populate_existing=True))      # F105: one after another
        if p is None:
            raise NotFound("product not found")
        if p.stock_mode == "item":
            raise InvalidInventory("this offer sells a stocked item; it cannot also consume a recipe")
        if valid_from > today and recipe_for(s, tenant_id, product_id=product_id, on=today) is None:
            # F70: until then its sales would have nothing to take, and the stock queue would stop at the first one.
            raise InvalidInventory("esimene retsept peab kehtima juba täna; hilisema algusega saab lisada järgmise")
        if p.stock_mode != "recipe":
            set_stock_mode(s, tenant_id, p, "recipe", None, now)
        key = Recipe.product_id == product_id
    else:
        # one order for everybody (by id), or two recipes made of each other's goods wait for each other forever
        _usable(s, tenant_id, [i for i, _ in lines if i < output_item_id])
        out = _item(s, tenant_id, output_item_id, lock=True)
        if out.kind == "resale":                           # the other side: update_item
            raise InvalidInventory("these goods are bought and sold as they are")
        if not out.active:
            raise Conflict(f"these goods are out of use: {out.name}")
        key = Recipe.output_item_id == output_item_id
    _usable(s, tenant_id, [i for i, _ in lines])           # after the product, as sell_item
    version = (s.scalar(select(func.coalesce(func.max(Recipe.version), 0)).where(
        Recipe.tenant_id == tenant_id, key)) or 0) + 1
    r = Recipe(tenant_id=tenant_id, product_id=product_id, output_item_id=output_item_id, version=version,
               valid_from=valid_from, yield_micro=yield_micro, created_at=now)
    r.lines = [RecipeLine(tenant_id=tenant_id, item_id=i, qty_micro=q, loss_bp=x or None)
               for (i, q), x in zip(lines, losses, strict=True)]
    s.add(r)
    s.flush()              # the caller commits, together with its audit row
    return r


def new_sold_item(s: Session, tenant_id: str, *, product_id: int, name: str, group_id: int | None) -> Item:
    """The stock item of an offer sold as it is bought (a bottle): counted in pieces, under the offer's own
    number. So the same request sent twice, or two people at once, make one item: the second gets a 409."""
    from . import catalog

    catalog._turn(s, tenant_id, "sku")                     # before the product's row, as a file with products does
    sku = s.scalar(select(Product.sku).where(Product.id == product_id, Product.tenant_id == tenant_id).with_for_update())
    if sku is None:
        raise NotFound("product not found")
    if not name.strip():
        raise InvalidInventory("the item needs a name")
    return create_item(s, tenant_id, sku=sku, name=name.strip(), kind="resale", uom="pcs", group_id=group_id)


def sell_item(s: Session, tenant_id: str, *, product_id: int, item_id: int | None, now: datetime,
              as_resale: bool = False) -> tuple[Product, dict | None]:
    """The offer consumes ONE piece of a finished/resale item per sale unit.

    ``item_id`` None removes the link: the offer goes back to its recipe, if it has one, else to
    "not tracked". ``as_resale`` also turns an ingredient into resale goods (the office made every
    new item an ingredient before 15.12). Does not commit; returns the product and what changed
    (None when it was already so)."""
    from . import catalog

    p = s.scalar(select(Product).where(Product.id == product_id, Product.tenant_id == tenant_id).with_for_update())
    if p is None:
        raise NotFound("product not found")
    before = {"mode": p.stock_mode, "item": p.stock_item_id}
    if item_id is None:
        if p.stock_mode != "item":
            return p, None
        has_recipe = s.scalar(select(Recipe.id).where(Recipe.tenant_id == tenant_id,
                                                      Recipe.product_id == product_id).limit(1)) is not None
        if has_recipe:
            recipe_usable(s, tenant_id, product_id, now.date())
        set_stock_mode(s, tenant_id, p, "recipe" if has_recipe else "none", None, now)
    else:
        it = _item(s, tenant_id, item_id, lock=True)       # its kind does not change under this link
        if not it.active:
            raise Conflict(f"these goods are out of use: {it.name}")
        if it.uom != "pcs":
            raise InvalidInventory("only items counted in pieces can be sold one to one; use a recipe instead")
        if it.kind not in ("finished", "resale"):
            if not (as_resale and it.kind == "ingredient"):
                raise InvalidInventory("only finished or resale items can be sold directly")
            it.kind = "finished" if _made_in_batches(s, tenant_id, item_id) else "resale"
        if before == {"mode": "item", "item": item_id}:
            return p, None
        set_stock_mode(s, tenant_id, p, "item", item_id, now)
    p.version += 1
    catalog.emit_product(s, p, now, "updated")        # the tills re-read it (refund choices depend on it)
    return p, {"product_id": p.id, "before": before, "after": {"mode": p.stock_mode, "item": p.stock_item_id}}


def recipe_for(s: Session, tenant_id: str, *, product_id: int | None = None, output_item_id: int | None = None,
               on: date, known_at: datetime | None = None) -> Recipe | None:
    """The recipe of the day. ``known_at``: a version written only after that moment counts only if there is
    no earlier one (F107: a till's late sale was made by the recipe that stood when it was made)."""
    key = Recipe.product_id == product_id if product_id is not None else Recipe.output_item_id == output_item_id
    q = (select(Recipe).where(Recipe.tenant_id == tenant_id, key, Recipe.valid_from <= on)
         .order_by(Recipe.valid_from.desc(), Recipe.version.desc()).limit(1))
    then = s.scalar(q.where(Recipe.created_at <= known_at)) if known_at is not None else None
    return then if then is not None else s.scalar(q)


def has_recipe(s: Session, tenant_id: str, product_id: int) -> bool:
    return s.scalar(select(Recipe.id).where(Recipe.tenant_id == tenant_id,
                                            Recipe.product_id == product_id).limit(1)) is not None


def source_on(s: Session, tenant_id: str, p: Product, on: date, *, mode: str | None = None,
              known_at: datetime | None = None) -> tuple[int | None, Recipe | None]:
    """(stocked item, recipe) a sale of the stocked offer ``p`` made on ``on`` takes from; (None, None) = neither.

    F103: on a day before a variant's own first recipe the variant still followed its base, so the base
    answers. A stocked item has no dates of its own: the base's counts only if the base has been stocked
    without a break since then (the variant took over its ``stock_since``, see ``set_stock_mode``).
    This is for changes made before their history was kept (F107); later ones are read from it."""
    if (mode or p.stock_mode) == "item":
        return p.stock_item_id, None
    r = recipe_for(s, tenant_id, product_id=p.id, on=on, known_at=known_at)
    if r is None and p.variant_of_id is not None and has_recipe(s, tenant_id, p.id):
        base = s.scalar(select(Product).where(Product.id == p.variant_of_id, Product.tenant_id == tenant_id))
        if base is not None and base.stock_mode == "item":
            return (base.stock_item_id, None) if base.stock_since == p.stock_since else (None, None)
        r = recipe_for(s, tenant_id, product_id=base.id, on=on, known_at=known_at) if base is not None else None
    return None, r


# ----------------------------------------------------------- production


def _same_batch(s: Session, b: ProductionBatch, output_item_id: int, warehouse_id: int, batches: int) -> bool:
    r = s.get(Recipe, b.recipe_id)
    return (b.output_item_id, b.warehouse_id, b.output_qty_micro) == (output_item_id, warehouse_id,
                                                                      r.yield_micro * batches)


def produce(s: Session, tenant_id: str, *, output_item_id: int, warehouse_id: int, batches: int,
            idempotency_key: str, actor: str, now: datetime,
            bdate: date | None = None, happened_at: datetime | None = None,
            before_commit: Callable[[ProductionBatch], None] | None = None) -> tuple[ProductionBatch, bool]:
    """Consume ingredients and book the output at exactly their cost, in one
    transaction. Idempotent per key: the same key and body answer with the first batch
    (``created`` False); the same key with another body is refused (409), never booked."""
    bdate = bdate or now.date()
    existing = s.scalar(select(ProductionBatch).where(ProductionBatch.tenant_id == tenant_id,
                                                      ProductionBatch.idempotency_key == idempotency_key))
    if existing is not None:
        if not _same_batch(s, existing, output_item_id, warehouse_id, batches):
            raise Conflict("this Idempotency-Key was used for another production batch")
        return existing, False
    if batches <= 0:
        raise InvalidInventory("batches must be positive")
    made = moment_of(happened_at, now)
    _warehouse(s, tenant_id, warehouse_id)
    _usable(s, tenant_id, [output_item_id])
    recipe = recipe_for(s, tenant_id, output_item_id=output_item_id, on=bdate)
    if recipe is None:
        raise InvalidInventory("no batch recipe for this item")
    batch_id = str(uuid.uuid4())
    keys = [(ln.item_id, warehouse_id) for ln in recipe.lines] + [(output_item_id, warehouse_id)]
    bals = _lock_balances(s, tenant_id, keys)
    cost = 0
    for i, ln in enumerate(recipe.lines, start=1):
        cost += _consume(s, bals[(ln.item_id, warehouse_id)], ln.qty_micro * batches, kind="production_consumption",
                         ref_type="production", ref_id=batch_id, ref_line=i, bdate=bdate, now=made,
                         to_cogs=False)
    out_qty = recipe.yield_micro * batches
    _move(s, bals[(output_item_id, warehouse_id)], kind="production_output", qty=out_qty, value=cost,
          ref_type="production", ref_id=batch_id, ref_line=0, bdate=bdate, now=made)
    b = ProductionBatch(id=batch_id, tenant_id=tenant_id, recipe_id=recipe.id, warehouse_id=warehouse_id,
                        output_item_id=output_item_id, output_qty_micro=out_qty, cost_cents=cost,
                        idempotency_key=idempotency_key, created_by=actor, created_at=now)
    s.add(b)
    if before_commit:
        before_commit(b)              # e.g. the audit row: same transaction as the movements
    _stock_changed(s, tenant_id, warehouse_id, [k[0] for k in keys], "production", batch_id, now)
    try:
        s.commit()
    except IntegrityError:
        s.rollback()
        again = s.scalar(select(ProductionBatch).where(ProductionBatch.tenant_id == tenant_id,
                                                       ProductionBatch.idempotency_key == idempotency_key))
        if again is None:
            raise
        if not _same_batch(s, again, output_item_id, warehouse_id, batches):
            raise Conflict("this Idempotency-Key was used for another production batch") from None
        return again, False
    return b, True


def _batch_no_price(s: Session, b: ProductionBatch) -> list[str]:
    """Ingredients that had no price when the batch was made: their cost went in as 0, so the batch's cost is not
    known. A pinch that rounds to 0 cents is no missing price: something of it had a value in this warehouse."""
    own = (StockMovement.tenant_id == b.tenant_id, StockMovement.ref_type == "production", StockMovement.ref_id == b.id)
    used = select(StockMovement.item_id).where(*own, StockMovement.kind == "production_consumption",
                                               StockMovement.value_cents == 0)
    first = select(func.min(StockMovement.id)).where(*own).scalar_subquery()       # the order of booking, not the clock
    priced = select(StockMovement.item_id).where(
        StockMovement.tenant_id == b.tenant_id, StockMovement.warehouse_id == b.warehouse_id,
        StockMovement.value_cents != 0, StockMovement.id < first)
    return list(s.scalars(select(Item.name).where(Item.tenant_id == b.tenant_id, Item.id.in_(used),
                                                  Item.id.not_in(priced)).order_by(Item.name)))


def batch_out(s: Session, b: ProductionBatch) -> dict:
    it, r = s.get(Item, b.output_item_id), s.get(Recipe, b.recipe_id)
    short = s.scalar(select(func.count()).select_from(StockMovement).where(
        StockMovement.tenant_id == b.tenant_id, StockMovement.ref_type == "production",
        StockMovement.ref_id == b.id, StockMovement.negative_stock.is_(True))) or 0
    return {"id": b.id, "output_item_id": b.output_item_id, "name": it.name, "uom": it.uom,
            "warehouse_id": b.warehouse_id, "batches": b.output_qty_micro // r.yield_micro,
            "recipe_version": r.version, "output_qty_micro": b.output_qty_micro, "cost_cents": b.cost_cents,
            "unit_cost_cents": muldiv(b.cost_cents, QTY_SCALE, b.output_qty_micro),
            "short_ingredients": short, "no_price": _batch_no_price(s, b), "created_by": b.created_by, "created_at": b.created_at.isoformat()}


def list_production(s: Session, tenant_id: str, limit: int = 50) -> list[dict]:
    rows = s.scalars(select(ProductionBatch).where(ProductionBatch.tenant_id == tenant_id)
                     .order_by(ProductionBatch.created_at.desc(), ProductionBatch.id).limit(limit))
    return [batch_out(s, b) for b in rows]


def production_batch_entries(s: Session, batch: ProductionBatch) -> list[dict]:
    """The posted inputs and output, not a reconstruction from today's recipe."""
    rows = s.scalars(select(StockMovement).where(
        StockMovement.tenant_id == batch.tenant_id, StockMovement.warehouse_id == batch.warehouse_id,
        StockMovement.ref_type == "production", StockMovement.ref_id == batch.id,
        StockMovement.kind.in_(("production_consumption", "production_output")),
    ).order_by(StockMovement.id))
    return [{"kind": m.kind, "item_id": m.item_id, "warehouse_id": m.warehouse_id,
             "qty_micro": m.qty_micro, "value_cents": m.value_cents, "cogs_cents": m.cogs_cents,
             "negative_stock": m.negative_stock, "business_date": m.business_date.isoformat()} for m in rows]


# ------------------------------------------------- sale consumption (consumer)


def consume_for_sale(s: Session, tenant_id: str, *, sale_id: str, register_id: int, business_date: date,
                     lines: list[tuple[str, int]], now: datetime) -> int:
    """Called by the ``stock.consume`` consumer inside its transaction.
    ``lines`` = [(sku, quantity)]. Returns the COGS posted (cents)."""
    from .models import Sale

    reg = s.scalar(select(Register).where(Register.id == register_id, Register.tenant_id == tenant_id))
    sale = s.scalar(select(Sale).where(Sale.id == sale_id, Sale.tenant_id == tenant_id))
    if sale is not None and sale.stock_warehouse_id is not None:
        # #69: the sale fixed its source when it was made; a later „Müük võtab siit“ change
        # (or a retry after one) does not decide again. It must still be this company's
        # warehouse at the register's place, otherwise stop instead of moving the wrong stock.
        wh = s.scalar(select(Warehouse).where(Warehouse.id == sale.stock_warehouse_id,
                                              Warehouse.tenant_id == tenant_id))
        if wh is None or reg is None or wh.location_id != reg.location_id:
            raise InvalidInventory(f"sale {sale_id}: its warehouse {sale.stock_warehouse_id} "
                                   f"is not at the place of register {register_id}")
    else:  # sales made before 0033, or when the place had no sales warehouse yet
        wh = s.scalar(select(Warehouse).where(Warehouse.tenant_id == tenant_id,
                                              Warehouse.location_id == reg.location_id,
                                              Warehouse.is_default.is_(True))) if reg else None
        if wh is None and sale is not None and stock_kept_by_centre(s, sale):
            return 0
    if sale is not None and sale.consumption_planned:
        # #69 part 2 (V03): the sale fixed item, quantity, recipe version and warehouse in its own
        # transaction. Apply exactly that; a later recipe, stock-mode or variant change does not count.
        rows = s.scalars(select(SaleConsumptionPlan).where(SaleConsumptionPlan.tenant_id == tenant_id,
                                                           SaleConsumptionPlan.sale_id == sale_id)
                         .order_by(SaleConsumptionPlan.ref_line, SaleConsumptionPlan.item_id)).all()
        if not rows:
            return 0
        whs = {r.warehouse_id for r in rows}
        wh = s.scalar(select(Warehouse).where(Warehouse.id == rows[0].warehouse_id, Warehouse.tenant_id == tenant_id))
        if (len(whs) != 1 or wh is None or wh.id != sale.stock_warehouse_id or reg is None
                or wh.location_id != reg.location_id):
            # the plan must agree with the sale's own warehouse and the register's place
            raise InvalidInventory(f"sale {sale_id}: its consumption plan does not match its warehouse "
                                   f"{sale.stock_warehouse_id} at the place of register {register_id}")
        try:
            plan_modes(rows, {ln.line_no: ln.quantity for ln in sale.lines}, sale.stock_warehouse_id)
        except StockReferenceError as exc:
            raise InvalidInventory("sale: ambiguous frozen stock reference; review required") from exc
        plan = [(r.ref_line, r.item_id, r.qty_micro) for r in rows]
    else:
        plan = [(ref, item, q) for ref, item, q, _r in _resolve_consumption(
            s, tenant_id, lines=lines, business_date=business_date, wh=wh, register_id=register_id,
            sold_at=sale.created_at if sale is not None else now)]
    if not plan:
        return 0
    bals = _lock_balances(s, tenant_id, [(item_id, wh.id) for _, item_id, _ in plan])
    total = 0
    for ref_line, item_id, q in plan:
        total += _consume(s, bals[(item_id, wh.id)], q, kind="sale_consumption", ref_type="sale", ref_id=sale_id,
                          ref_line=ref_line, bdate=business_date, now=now, to_cogs=True)
    _stock_changed(s, tenant_id, wh.id, [i for _, i, _ in plan], "sale", sale_id, now)
    return total


def _resolve_consumption(s: Session, tenant_id: str, *, lines: list[tuple[str, int]], business_date: date,
                         wh, register_id: int, sold_at: datetime,
                         planning: bool = False) -> list[tuple[int, int, int, "Recipe | None"]]:
    """What the sale lines take from stock: [(ref_line, item_id, qty_micro, recipe or None)].
    Component references are encoded canonically; direct and 1..99 stay compact.
    Raises InvalidInventory when stock source cannot be decided."""
    plan: list[tuple[int, int, int, Recipe | None]] = []
    for line_no, (sku, qty) in enumerate(lines, start=1):
        p = s.scalar(select(Product).where(Product.tenant_id == tenant_id, Product.sku == sku))
        if p is None:
            continue
        # a variant without its own recipe follows its base; both as they were when the sale was made (F107)
        p, mode, item_id = stock_source_at(s, tenant_id, p, sold_at)
        if mode == "none":
            continue
        if wh is None:
            raise InvalidInventory(f"no default warehouse for the location of register {register_id}")
        r = None
        if mode == "recipe":
            item_id, r = source_on(s, tenant_id, p, business_date, mode=mode, known_at=sold_at)
        if item_id is not None:
            plan.append((component_ref(line_no), item_id, qty * QTY_SCALE, None))
        else:
            if r is None and p.stock_since is not None and sold_at < p.stock_since:
                continue       # F70: sold before its stock was kept at all (a till that was offline)
            if r is None and not planning and p.variant_of_id is not None and has_recipe(s, tenant_id, p.id):
                continue       # F103: its base is not stocked any more; without a plan R9 shows the sale for review
            if r is None:
                raise InvalidInventory(f"no recipe valid on {business_date} for {sku}")
            for j, rl in enumerate(r.lines, start=1):
                plan.append((component_ref(line_no, j), rl.item_id, rl.qty_micro * qty, r))
    return plan


def resolve_consumption_plan(s: Session, tenant_id: str, *, warehouse_id: int | None, business_date: date,
                             register_id: int, lines: list[tuple[str, int]], sold_at: datetime) -> list[tuple] | None:
    """#69 part 2 (V03), step 1 - READS ONLY, called by the sale BEFORE it takes the drawer and
    receipt-counter locks (#60 11.12: nothing is read inside that window).

    Resolves what the sale will take from stock with the setup of ``sold_at`` (stock mode, variant
    source, recipe version; F107: a till's late sale keeps those of its own moment) from the sale's warehouse: [(ref_line, item_id, qty_micro, recipe_id,
    recipe_version)]. None when it cannot be decided now (no recipe valid yet, no sales warehouse):
    the sale is NOT blocked, it stays unplanned and the consumer resolves as before."""
    try:
        plan = _resolve_consumption(s, tenant_id, lines=lines, business_date=business_date,
                                    wh=warehouse_id, register_id=register_id, sold_at=sold_at, planning=True)
    except InvalidInventory:
        return None
    return [(ref, item, q, r.id if r else None, r.version if r else None) for ref, item, q, r in plan]


def store_consumption_plan(s: Session, tenant_id: str, sale, plan: list[tuple] | None, now: datetime) -> bool:
    """Step 2 - WRITES ONLY, inside the sale transaction before the sale is flushed: the plan rows
    (append-only) and ``sale.consumption_planned``. The stock consumer later applies exactly these."""
    if plan is None:
        return False
    # Each canonical component reference is unique; historical references remain unchanged.
    s.add_all(SaleConsumptionPlan(tenant_id=tenant_id, sale_id=sale.id, ref_line=ref, item_id=item,
                                  warehouse_id=sale.stock_warehouse_id, qty_micro=q, recipe_id=rid,
                                  recipe_version=rver, created_at=now)
              for ref, item, q, rid, rver in plan if q > 0)
    sale.consumption_planned = True
    return True

def restock_for_refund(s: Session, tenant_id: str, *, refund_id: str, now: datetime) -> int:
    """#48: refund lines with disposition "restock" (sealed resale goods only,
    enforced when the refund is made) go back into the warehouse they left,
    at the cost they left with, and that cost leaves COGS again.

    Called by the ``stock.consume`` consumer for ``pos.refund.completed``.
    Events are applied in commit order, so the sale's consumption is already
    there. Idempotent: the unique movement reference (refund, line, item).
    An absent or contradictory outgoing movement is not a zero-cost
    return: hold the ordered stock consumer for review, with no new movement.
    Returns the value restocked (cents)."""
    from .models import Refund, RefundLine, Sale, SaleLine
    from .services import refund_stock_modes

    refund = s.scalar(select(Refund).where(Refund.id == refund_id, Refund.tenant_id == tenant_id))
    if refund is None:
        return 0
    rows = s.execute(select(RefundLine, SaleLine).join(SaleLine, SaleLine.id == RefundLine.sale_line_id)
                     .where(RefundLine.refund_id == refund_id, RefundLine.tenant_id == tenant_id,
                            RefundLine.disposition == "restock").order_by(RefundLine.line_no)).all()
    if not rows:
        return 0
    sale = s.scalar(select(Sale).where(Sale.tenant_id == tenant_id, Sale.id == refund.original_sale_id))
    if sale is None:
        raise InvalidInventory("restock: original sale missing")
    if stock_kept_by_centre(s, sale):
        return 0
    modes = refund_stock_modes(s, tenant_id, sale)
    refs = {component_ref(sl.line_no) for _, sl in rows}
    plans = {p.ref_line: p for p in s.scalars(select(SaleConsumptionPlan).where(
        SaleConsumptionPlan.tenant_id == tenant_id, SaleConsumptionPlan.sale_id == sale.id,
        SaleConsumptionPlan.ref_line.in_(refs), SaleConsumptionPlan.recipe_id.is_(None)))}
    outgoing = {}
    for mov in s.scalars(select(StockMovement).where(
            StockMovement.tenant_id == tenant_id, StockMovement.kind == "sale_consumption",
            StockMovement.ref_type == "sale", StockMovement.ref_id == sale.id,
            StockMovement.ref_line.in_(refs))):
        outgoing.setdefault(mov.ref_line, []).append(mov)
    total, touched = 0, {}
    for rl, sl in rows:
        ref = component_ref(sl.line_no)
        expected, found = plans.get(ref), outgoing.get(ref, [])
        if (sl.sale_id != sale.id or sl.tenant_id != tenant_id or modes.get(sl.line_no) != "item"
                or expected is None or len(found) != 1):
            raise InvalidInventory("restock: original direct-item movement is unresolved")
        out = found[0]
        if ((out.item_id, out.warehouse_id, -out.qty_micro) !=
                (expected.item_id, expected.warehouse_id, expected.qty_micro)
                or out.qty_micro >= 0 or out.cogs_cents < 0 or out.value_cents != -out.cogs_cents):
            raise InvalidInventory("restock: outgoing movement does not match original plan")
        qty = rl.quantity * QTY_SCALE
        # Cumulative, not per refund (PRIME 18.12, #60): rounding each partial refund on its own
        # lets 3 x 1 unit of a 1000-cent line come back as 999 (or 1001 -> 1002). The value is
        # the rounded right for everything restocked so far from this sale line, minus what
        # earlier restocks already put back. Only quantities actually restocked count.
        prev_q, prev_v = s.execute(
            select(func.coalesce(func.sum(StockMovement.qty_micro), 0),
                   func.coalesce(func.sum(StockMovement.value_cents), 0))
            .join(RefundLine, (RefundLine.tenant_id == StockMovement.tenant_id)
                  & (RefundLine.refund_id == StockMovement.ref_id) & (RefundLine.line_no == StockMovement.ref_line))
            .where(StockMovement.tenant_id == tenant_id, StockMovement.kind == "refund_restock",
                   StockMovement.ref_type == "refund", StockMovement.item_id == out.item_id,
                   RefundLine.sale_line_id == sl.id)).one()
        prior_q, prior_v = int(prev_q), int(prev_v)
        if qty <= 0 or prior_q < 0 or prior_q + qty > -out.qty_micro or not 0 <= prior_v <= out.cogs_cents:
            raise InvalidInventory("restock: cumulative quantity or cost exceeds original")
        cost = muldiv(out.cogs_cents, prior_q + qty, -out.qty_micro) - prior_v
        if cost < 0:
            raise InvalidInventory("restock: prior cost does not match original quantity")
        bal = _lock_balances(s, tenant_id, [(out.item_id, out.warehouse_id)])[(out.item_id, out.warehouse_id)]
        _move(s, bal, kind="refund_restock", qty=qty, value=cost, cogs=-cost, ref_type="refund", ref_id=refund_id,
              ref_line=rl.line_no, bdate=refund.business_date, now=now)
        late = _late_cost_back(s, tenant_id, refund_id=refund_id, sale_id=sl.sale_id, ref_line=out.ref_line,
                               qty=qty, item_id=out.item_id, wh_id=out.warehouse_id, now=now)
        if late:
            _move(s, bal, kind="refund_late_cost", qty=0, value=late, cogs=-late, ref_type="refund",
                  ref_id=refund_id, ref_line=rl.line_no, bdate=refund.business_date, now=now)
        touched.setdefault(out.warehouse_id, []).append(out.item_id)
        total += cost + late
    for wh_id, items in touched.items():
        _stock_changed(s, tenant_id, wh_id, items, "refund", refund_id, now)
    return total


def _late_cost_back(s: Session, tenant_id: str, *, refund_id: str, sale_id: str, ref_line: int, qty: int,
                    item_id: int, wh_id: int, now: datetime) -> int:
    """#198 (PRIME 19.12): a late invoice booked part of its difference as COGS on this sale line
    (``LateCostShare``). ``qty`` units of the line come back into stock: bring their part back.

    Per invoice and part of it (two ingredients of one soup: F146), the units back are counted against the other units the line took first, so from a
    mixed sale only what is certainly the invoiced goods comes back (the same rule as the invoice
    trace); the rest stays where the invoice put it. Rounding is cumulative (#195): after n of the N
    units the total back is round(share * n / N), so the last unit closes the share to the cent, also
    for a negative difference. Appends one row per share; returns the cents back."""
    acc: dict[tuple, list[int]] = {}     # (invoice, discount, part) -> [ours sold, others taken, amount, ours back, others back, back]
    for r in s.scalars(select(LateCostShare).where(LateCostShare.tenant_id == tenant_id,
                                                   LateCostShare.sale_id == sale_id,
                                                   LateCostShare.sale_ref_line == ref_line)
                       .order_by(LateCostShare.id)):
        x = acc.setdefault((r.document_id, r.credit_id, r.part), [0, 0, 0, 0, 0, 0])
        if r.refund_id:
            x[3] -= r.qty_micro
            x[4] -= r.others_micro
            x[5] -= r.amount_cents
        else:
            x[0] += r.qty_micro
            x[1] += r.others_micro
            x[2] += r.amount_cents
    total = 0
    for document_id, credit_id, part_no in sorted(acc):
        ours, others, amount, ours_back, others_back, back = acc[document_id, credit_id, part_no]
        back_others = min(qty, max(others - others_back, 0))
        back_ours = min(qty - back_others, ours - ours_back)
        if ours <= 0 or (back_ours <= 0 and back_others <= 0):
            continue
        # cumulative rounding (#195): after n of N units the total back is round(amount * n / N)
        n = ours_back + back_ours
        part = (amount if n == ours else muldiv(amount, n, ours)) - back
        s.add(LateCostShare(tenant_id=tenant_id, document_id=document_id, credit_id=credit_id, refund_id=refund_id, sale_id=sale_id,
                            sale_ref_line=ref_line, part=part_no, item_id=item_id, warehouse_id=wh_id, qty_micro=-back_ours,
                            others_micro=-back_others, amount_cents=-part, created_at=now))
        total += part
    return total


# ------------------------------------------------------ reports & reconciliation


def stock(s: Session, tenant_id: str) -> list[dict]:
    from .item_groups import list_groups

    groups = {g["id"]: g["path"] for g in list_groups(s, tenant_id)}
    rows = s.execute(select(StockBalance, Item).join(Item, Item.id == StockBalance.item_id)
                     .where(StockBalance.tenant_id == tenant_id).order_by(Item.sku, StockBalance.warehouse_id))
    return [{"item_id": it.id, "sku": it.sku, "name": it.name, "uom": it.uom, "warehouse_id": b.warehouse_id,
             "qty_micro": b.qty_micro, "value_cents": b.value_cents,
             "unit_cost_micro": b.last_unit_cost_micro, "negative": b.qty_micro < 0, "group": groups.get(it.group_id)} for b, it in rows]


def stock_card(s: Session, tenant_id: str, item_id: int) -> list[dict]:
    _item(s, tenant_id, item_id)
    rows = s.scalars(select(StockMovement).where(StockMovement.tenant_id == tenant_id,
                                                 StockMovement.item_id == item_id).order_by(StockMovement.id))
    return [{"id": m.id, "kind": m.kind, "qty_micro": m.qty_micro, "value_cents": m.value_cents,
             "cogs_cents": m.cogs_cents, "ref_type": m.ref_type, "ref_id": m.ref_id, "ref_line": m.ref_line,
             "negative_stock": m.negative_stock, "business_date": m.business_date.isoformat(),
             "warehouse_id": m.warehouse_id, "at": m.created_at.isoformat()} for m in rows]


def supplier_document_movements(s: Session, tenant_id: str, document_id: str) -> list[dict]:
    """Only recorded movements directly referenced to this supplier document."""
    exists = s.scalar(select(SupplierDocument.id).where(
        SupplierDocument.tenant_id == tenant_id, SupplierDocument.id == document_id))
    if exists is None:
        raise NotFound("document not found")
    rows = s.scalars(select(StockMovement).where(
        StockMovement.tenant_id == tenant_id, StockMovement.ref_type == "supplier_document",
        StockMovement.ref_id == document_id,
        StockMovement.kind.in_(("receipt", "supplier_return", "invoice_adjustment", "cogs_adjustment")),
    ).order_by(StockMovement.id))
    return [{"kind": m.kind, "item_id": m.item_id, "warehouse_id": m.warehouse_id,
             "qty_micro": m.qty_micro, "value_cents": m.value_cents, "cogs_cents": m.cogs_cents,
             "business_date": m.business_date.isoformat()} for m in rows]


def cogs(s: Session, tenant_id: str, business_date: date | None = None) -> int:
    q = select(func.coalesce(func.sum(StockMovement.cogs_cents), 0)).where(StockMovement.tenant_id == tenant_id)
    if business_date is not None:
        q = q.where(StockMovement.business_date == business_date)
    return s.scalar(q) or 0


def reconcile(s: Session, tenant_id: str) -> dict:
    """Every balance must equal the sum of its movements; flags negative stock.

    Both sides are compared (AION 17.12): balances are never deleted, so movements without a
    balance row are a fault even when they sum to zero ("balance": None); a balance without
    movements is a fault unless it is an untouched zero row (locked, then nothing moved)."""
    sums = {(i, w): (q, v) for i, w, q, v in s.execute(
        select(StockMovement.item_id, StockMovement.warehouse_id, func.sum(StockMovement.qty_micro),
               func.sum(StockMovement.value_cents))
        .where(StockMovement.tenant_id == tenant_id).group_by(StockMovement.item_id, StockMovement.warehouse_id))}
    mismatches, negative, seen = [], [], set()
    for b in s.scalars(select(StockBalance).where(StockBalance.tenant_id == tenant_id)):
        seen.add((b.item_id, b.warehouse_id))
        q, v = sums.get((b.item_id, b.warehouse_id), (0, 0))
        if (int(q), int(v)) != (b.qty_micro, b.value_cents):
            mismatches.append({"item_id": b.item_id, "warehouse_id": b.warehouse_id,
                               "balance": [b.qty_micro, b.value_cents], "movements": [int(q), int(v)]})
        if b.qty_micro < 0:
            negative.append({"item_id": b.item_id, "warehouse_id": b.warehouse_id, "qty_micro": b.qty_micro})
    for (i, w), (q, v) in sorted(sums.items()):
        if (i, w) not in seen:
            mismatches.append({"item_id": i, "warehouse_id": w, "balance": None, "movements": [int(q), int(v)]})
    # #60 S1: a write-off's value and a posted count's gain/loss equal their own movements.
    moved = {(t, r): (int(v), int(n)) for t, r, v, n in s.execute(
        select(StockMovement.ref_type, StockMovement.ref_id, func.sum(StockMovement.value_cents), func.count())
        .where(StockMovement.tenant_id == tenant_id, StockMovement.ref_type.in_(("write_off", "stock_count")))
        .group_by(StockMovement.ref_type, StockMovement.ref_id))}
    for w in s.scalars(select(StockWriteOff).where(StockWriteOff.tenant_id == tenant_id)):
        v, n = moved.get(("write_off", w.id), (0, 0))
        if -v != w.value_cents or n == 0:
            mismatches.append({"write_off": w.id, "value_cents": w.value_cents, "movements": [n, -v]})
    for c in s.scalars(select(StockCount).where(StockCount.tenant_id == tenant_id)):
        v, n = moved.get(("stock_count", c.id), (0, 0))
        if c.status != "posted" and n:
            mismatches.append({"stock_count": c.id, "status": c.status, "movements": n})
        elif c.status == "posted" and v != c.gain_cents - c.loss_cents:
            mismatches.append({"stock_count": c.id, "net_cents": c.gain_cents - c.loss_cents, "movements": [n, v]})
    value = s.scalar(select(func.coalesce(func.sum(StockBalance.value_cents), 0))
                     .where(StockBalance.tenant_id == tenant_id)) or 0
    open_variance = s.scalar(select(func.coalesce(func.sum(PriceVariance.amount_cents), 0))
                             .where(PriceVariance.tenant_id == tenant_id)) or 0
    # A stock balance can still sum exactly when an entire invoice adjustment
    # or two equal/opposite variance rows are missing. Reuse the same source
    # proof as the purchase-document detail; no separate accounting truth.
    from .purchase_cost_evidence import inspect_all, inspect_discounts
    purchase = inspect_all(s, tenant_id)
    mismatches.extend(purchase["held"])
    mismatches.extend(inspect_discounts(s, tenant_id))
    from .opening_stock import mismatches as opening_mismatches
    mismatches.extend(opening_mismatches(s, tenant_id))
    from .event_goods import mismatches as event_mismatches
    mismatches.extend(event_mismatches(s, tenant_id))
    return {"ok": not mismatches, "mismatches": mismatches, "negative_stock": negative,
            "stock_value_cents": value, "cogs_cents": cogs(s, tenant_id),
            "price_variance_open_cents": int(open_variance), "purchase_cost_evidence": purchase}


# ------------------------------------------------------------- read models for the UI


def document_total(doc: SupplierDocument) -> dict:
    net = sum(ln.net_cents for ln in doc.lines)
    vat = sum(muldiv(ln.net_cents, ln.vat_rate_bp, 10000) for ln in doc.lines)
    return {"net_cents": net, "vat_cents": vat, "gross_cents": net + vat, "freight_cents": doc.freight_cents}


LISTED = 200                 # documents in one answer; older ones are found by searching


def list_documents(s: Session, tenant_id: str, status: str | None = None, *, q: str | None = None,
                   date_from: date | None = None, date_to: date | None = None,
                   warehouse_ids: set[int] | None = None) -> list[SupplierDocument]:
    """Without ``status``: the live documents. Cancelled drafts are history, listed only when asked for.
    ``q`` is part of a document number, of a supplier's name or of the name of goods on the document."""
    D = SupplierDocument
    stmt = select(D).where(D.tenant_id == tenant_id, D.status == status if status else D.status != "cancelled")
    if warehouse_ids is not None:
        stmt = stmt.where(D.warehouse_id.in_(warehouse_ids))
    if q and q.strip():
        def has(column):
            return literal_contains(s, column, q)

        goods = select(SupplierDocumentLine.document_id).join(Item, Item.id == SupplierDocumentLine.item_id).where(
            SupplierDocumentLine.tenant_id == tenant_id, Item.tenant_id == tenant_id, has(Item.name))
        stmt = stmt.where(has(func.coalesce(D.cancelled_doc_no, D.doc_no)) | D.id.in_(goods) | D.supplier_id.in_(
            select(Supplier.id).where(Supplier.tenant_id == tenant_id, has(Supplier.name))))
    if date_from is not None:
        stmt = stmt.where(D.doc_date >= date_from)
    if date_to is not None:
        stmt = stmt.where(D.doc_date <= date_to)
    return list(s.scalars(stmt.order_by(D.status, D.created_at.desc(), D.id).limit(LISTED)))


def linked_numbers(s: Session, tenant_id: str, docs: list[SupplierDocument],
                   warehouse_ids: set[int] | None = None) -> dict[str, str | None]:
    """Document -> linked paper number. A key with None means linked but outside scope.

    Presence is important: an inaccessible invoice is not a missing invoice.
    Never expose its number to a location-scoped manager.
    """
    D = SupplierDocument
    of = {d.id: d.note_ids for d in docs if d.matches_document_id}
    def visible(no, wh):
        return no if warehouse_ids is None or wh in warehouse_ids else None
    invoices = dict(invoices_of(s, tenant_id, [d.id for d in docs if d.doc_type == "delivery_note"]))
    ids = {*invoices.values(), *(n for notes in of.values() for n in notes)}
    number = {i: visible(no, wh) for i, no, wh in s.execute(select(D.id, D.doc_no, D.warehouse_id).where(
        D.tenant_id == tenant_id, D.id.in_(ids)))}
    out = {note: number[invoice] for note, invoice in invoices.items()}
    for invoice, notes in of.items():
        said = [number.get(n) for n in notes]
        out[invoice] = None if None in said else ", ".join(sorted(said))
    return out


def offer_gross_price(s: Session, tenant_id: str, product: Product, on: date) -> int:
    """Base price valid at the end of ``on`` (catalog.usual, P1-1a); 0 if none is approved yet."""
    from datetime import datetime, time, timezone

    from . import catalog

    at = datetime.combine(on, time(23, 59, 59), tzinfo=timezone.utc)
    return catalog.usual(s, tenant_id, product, None, at)[0] or 0


def offer_net_price(s: Session, tenant_id: str, product: Product, on: date) -> int:
    from .money import vat_from_gross
    from .services import tax_rate_for

    gross = offer_gross_price(s, tenant_id, product, on)
    return gross - vat_from_gross(gross, tax_rate_for(s, product.tax_category, on))


def preview_recipe(s: Session, tenant_id: str, *, product_id: int | None, lines: list[tuple[int, int]],
                   yield_micro: int, on: date, warehouse_ids: set[int] | None = None) -> dict:
    """Live cost while editing: cost per portion at current average costs,
    food cost % of the NET selling price, and contribution margin.
    ``warehouse_ids``: a place manager's own warehouses; other places' costs are not used (F119)."""
    if yield_micro <= 0:
        raise InvalidInventory("yield must be positive")
    # F71: what a sale would cost, so the warehouses sales take from decide; of several places the dearest
    # one, not to overstate the margin. Goods lying only in a back store are valued there.
    best: dict[int, tuple[bool, int]] = {}
    for item, sells, unit_cost in s.execute(
            select(StockBalance.item_id, Warehouse.is_default, StockBalance.last_unit_cost_micro)
            .join(Warehouse, Warehouse.id == StockBalance.warehouse_id)
            .where(StockBalance.tenant_id == tenant_id, StockBalance.last_unit_cost_micro > 0,
                   *([] if warehouse_ids is None else [StockBalance.warehouse_id.in_(warehouse_ids)]))):
        best[item] = max(best.get(item, (False, 0)), (sells, unit_cost))
    wh_costs = {item: unit_cost for item, (_sells, unit_cost) in best.items()}
    out_lines, total = [], 0
    for item_id, qty in lines:
        it = _item(s, tenant_id, item_id)
        unit = wh_costs.get(item_id, 0)
        cost = muldiv(unit, qty, QTY_SCALE * QTY_SCALE)
        total += cost
        out_lines.append({"item_id": item_id, "name": it.name, "uom": it.uom, "qty_micro": qty,
                          "unit_cost_micro": unit, "cost_cents": cost, "no_cost_yet": unit == 0})
    per_unit = muldiv(total, QTY_SCALE, yield_micro)
    res = {"lines": out_lines, "batch_cost_cents": total, "cost_per_unit_cents": per_unit}
    if product_id is not None:
        p = s.scalar(select(Product).where(Product.id == product_id, Product.tenant_id == tenant_id))
        if p is None:
            raise NotFound("product not found")
        net = offer_net_price(s, tenant_id, p, on)
        res.update({"price_gross_cents": offer_gross_price(s, tenant_id, p, on), "price_net_cents": net,
                    "food_cost_bp": muldiv(per_unit, 10000, net) if net else None,
                    "margin_cents": net - per_unit})
    return res
