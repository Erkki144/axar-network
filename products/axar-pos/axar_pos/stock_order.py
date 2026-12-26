"""What to order (roadmap 3.6): a minimum and a target per goods and warehouse, and the list of what is below.

Only advice: nothing here orders, books or moves anything. The supplier, the pack and the price are those of
the last posted purchase; nothing is guessed when there was none.
"""

from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import inventory
from .inventory import QTY_SCALE, Conflict, InvalidInventory, muldiv
from .models import Item, ItemPack, StockBalance, StockLevel, SupplierDocument, SupplierDocumentLine, Warehouse


def levels(s: Session, tenant_id: str, warehouse_id: int) -> list[dict]:
    """Every goods in use, with what the warehouse holds and its minimum and target (or None)."""
    rows = s.execute(
        select(Item, StockBalance.qty_micro, StockLevel)
        .outerjoin(StockBalance, (StockBalance.item_id == Item.id) & (StockBalance.warehouse_id == warehouse_id))
        .outerjoin(StockLevel, (StockLevel.item_id == Item.id) & (StockLevel.warehouse_id == warehouse_id))
        .where(Item.tenant_id == tenant_id, Item.active.is_(True)).order_by(func.lower(Item.name), Item.id))
    return [{"item_id": it.id, "sku": it.sku, "name": it.name, "uom": it.uom, "qty_micro": qty or 0,
             "min_qty_micro": lv.min_qty_micro if lv else None,
             "target_qty_micro": lv.target_qty_micro if lv else None} for it, qty, lv in rows]


def set_levels(s: Session, tenant_id: str, warehouse_id: int, lines: list[dict], *, actor: str,
               now: datetime) -> list[dict]:
    """All the lines or none. ``was_*`` is what the person saw: a line somebody changed since is refused.
    Does not commit; returns the changed lines with what was before."""
    from . import catalog

    if len({x["item_id"] for x in lines}) != len(lines):
        raise InvalidInventory("the same goods are given twice")
    for x in lines:
        low, target = x["min_qty_micro"], x["target_qty_micro"]
        if target is not None and low is None:
            raise InvalidInventory("a target needs its minimum")
        if target is not None and target < low:
            raise InvalidInventory("the target is below the minimum")
    catalog._turn(s, tenant_id, "levels")                  # two people saving the same goods: one after the other
    inventory._usable(s, tenant_id, [x["item_id"] for x in lines])
    have = {lv.item_id: lv for lv in s.scalars(
        select(StockLevel).where(StockLevel.tenant_id == tenant_id, StockLevel.warehouse_id == warehouse_id)
        .execution_options(populate_existing=True))}
    changed = []
    for x in lines:
        lv = have.get(x["item_id"])
        old = (lv.min_qty_micro, lv.target_qty_micro) if lv else (None, None)
        new = (x["min_qty_micro"], x["target_qty_micro"])
        if old == new:                                     # nothing to do, or the same save sent twice
            continue
        if old != (x["was_min"], x["was_target"]):
            raise Conflict("somebody changed this meanwhile")
        if lv is None:
            lv = StockLevel(tenant_id=tenant_id, item_id=x["item_id"], warehouse_id=warehouse_id)
            s.add(lv)
        lv.min_qty_micro, lv.target_qty_micro = new
        lv.changed_by, lv.changed_at = actor, now
        changed.append({"item": x["item_id"], "warehouse": warehouse_id, "was": list(old), "now": list(new)})
    s.flush()
    return changed


def _bought_last(s: Session, tenant_id: str, item_ids: list[int], warehouse_ids: set[int] | None) -> dict[int, tuple]:
    """item -> (supplier, pack) of the newest posted paper it really came with, also one without prices."""
    check, came, _ = inventory._as_received(tenant_id)
    nth = func.row_number().over(partition_by=SupplierDocumentLine.item_id, order_by=(
        SupplierDocument.doc_date.desc(), SupplierDocument.posted_at.desc(), SupplierDocument.id.desc(),
        SupplierDocumentLine.line_no.desc())).label("nth")
    rows = (select(SupplierDocumentLine.item_id, SupplierDocument.supplier_id, SupplierDocumentLine.pack_id, nth)
            .join(SupplierDocument, SupplierDocument.id == SupplierDocumentLine.document_id).outerjoin(*check)
            .where(SupplierDocument.tenant_id == tenant_id, SupplierDocumentLine.tenant_id == tenant_id,
                   SupplierDocument.status == "posted", came > 0, SupplierDocumentLine.item_id.in_(item_ids),
                   *inventory._bought_for(tenant_id, warehouse_ids)).subquery())
    return {r.item_id: (r.supplier_id, r.pack_id) for r in s.execute(select(rows).where(rows.c.nth == 1))}


def _on_drafts(s: Session, tenant_id: str, item_ids: list[int]) -> dict[tuple, int]:
    """(item, warehouse) -> on papers not posted yet. An invoice for a delivery note brings no new goods;
    a line checked already counts what arrived."""
    check, came, _ = inventory._as_received(tenant_id)
    return {(r.item_id, r.warehouse_id): int(r.qty) for r in s.execute(
        select(SupplierDocumentLine.item_id, SupplierDocument.warehouse_id,
               func.sum(func.coalesce(came, SupplierDocumentLine.qty_micro)).label("qty"))
        .join(SupplierDocument, SupplierDocument.id == SupplierDocumentLine.document_id).outerjoin(*check)
        .where(SupplierDocument.tenant_id == tenant_id, SupplierDocument.status == "draft",
               SupplierDocument.matches_document_id.is_(None), SupplierDocumentLine.item_id.in_(item_ids))
        .group_by(SupplierDocumentLine.item_id, SupplierDocument.warehouse_id))}


def to_order(s: Session, tenant_id: str, *, today: date, locations: frozenset | set | None = None) -> dict:
    """What is below its minimum in the warehouses of ``locations`` (None = all): how much brings it to the target,
    in whole packs when it was last bought in a pack. Stock below zero counts as none: a receipt is missing there."""
    places = select(Warehouse.id).where(Warehouse.tenant_id == tenant_id).order_by(Warehouse.id)
    if locations is not None:
        places = places.where(Warehouse.location_id.in_(locations))
    ids = list(s.scalars(places))
    qty = func.coalesce(StockBalance.qty_micro, 0)
    low = s.execute(
        select(Item, StockLevel, qty.label("qty"))
        .join(StockLevel, StockLevel.item_id == Item.id)
        .outerjoin(StockBalance, (StockBalance.item_id == Item.id)
                   & (StockBalance.warehouse_id == StockLevel.warehouse_id))
        .where(Item.tenant_id == tenant_id, StockLevel.tenant_id == tenant_id, Item.active.is_(True),
               StockLevel.warehouse_id.in_(ids), qty < StockLevel.min_qty_micro)
        .order_by(StockLevel.warehouse_id, func.lower(Item.name), Item.id)).all()
    items = sorted({it.id for it, _, _ in low})
    if not items:
        return {"warehouses": ids, "lines": []}
    scope = None if locations is None else set(ids)          # a place never sees where another place buys, or for how much
    bought, drafts = _bought_last(s, tenant_id, items, scope), _on_drafts(s, tenant_id, items)
    made = {r.output_item_id for r in inventory._recipes_ahead(s, tenant_id, today)
            if r.output_item_id is not None and r.valid_from <= today}
    prices = {(p["item_id"], p["supplier_id"]): p["unit_cost_micro"]
              for p in inventory.last_prices_of(s, tenant_id, items, warehouse_ids=scope)}
    packs = {p.id: p for p in s.scalars(select(ItemPack).where(
        ItemPack.tenant_id == tenant_id, ItemPack.active.is_(True),
        ItemPack.id.in_({p for _, p in bought.values() if p is not None})))}
    lines = []
    for it, lv, have in low:
        supplier, pack_id = (None, None) if it.id in made else bought.get(it.id, (None, None))
        need = (lv.target_qty_micro or lv.min_qty_micro) - max(have, 0)
        pack = packs.get(pack_id)
        count = -(-need // pack.qty_micro) if pack else None
        order = count * pack.qty_micro if pack else need
        unit = prices.get((it.id, supplier))
        lines.append({
            "item_id": it.id, "sku": it.sku, "name": it.name, "uom": it.uom, "warehouse_id": lv.warehouse_id,
            "qty_micro": have, "min_qty_micro": lv.min_qty_micro, "target_qty_micro": lv.target_qty_micro,
            "order_qty_micro": order, "pack_name": pack.name if pack else None, "pack_count": count,
            "supplier_code": pack.supplier_sku if pack and pack.supplier_id == supplier else None,
            "made": it.id in made, "supplier_id": supplier, "unit_cost_micro": unit,
            "net_cents": muldiv(unit, order, QTY_SCALE * QTY_SCALE) if unit else None,
            "draft_qty_micro": drafts.get((it.id, lv.warehouse_id), 0)})
    return {"warehouses": ids, "lines": lines}
