"""What to order (roadmap 3.6): a minimum and a target per goods and warehouse, the list of what is below, and the
orders a person has sent.

Nothing here books or moves anything. The supplier, the pack and the price of the list are those of the last posted
purchase; nothing is guessed when there was none. What is on its way counts as there, so it is not advised twice.
"""

import uuid
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import inventory
from .inventory import QTY_SCALE, Conflict, InvalidInventory, NotFound, muldiv
from .models import (Item, ItemPack, PurchaseOrder, PurchaseOrderLine, StockBalance, StockLevel, Supplier,
                     SupplierDocument, SupplierDocumentLine, Warehouse)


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
    a line checked already counts what arrived. What an open order still waits for is said as on its way, not
    here; what its papers bring besides that is said here (F121)."""
    check, came, _ = inventory._as_received(tenant_id)
    missing, out = _missing(s, tenant_id), {}
    for r in s.execute(
        select(SupplierDocument.order_id, SupplierDocumentLine.item_id, SupplierDocument.warehouse_id,
               func.sum(func.coalesce(came, SupplierDocumentLine.qty_micro)).label("qty"))
        .join(SupplierDocument, SupplierDocument.id == SupplierDocumentLine.document_id).outerjoin(*check)
        .where(SupplierDocument.tenant_id == tenant_id, SupplierDocument.status == "draft",
               SupplierDocument.matches_document_id.is_(None), SupplierDocumentLine.item_id.in_(item_ids))
        .group_by(SupplierDocument.order_id, SupplierDocumentLine.item_id, SupplierDocument.warehouse_id)):
        more = int(r.qty) - missing.get((r.order_id, r.item_id, r.warehouse_id), 0)
        if more > 0:
            out[r.item_id, r.warehouse_id] = out.get((r.item_id, r.warehouse_id), 0) + more
    return out


def _arrived(s: Session, tenant_id: str, order_ids) -> dict[tuple, int]:
    """(order, item) -> what its posted papers brought. The invoice of a note brings nothing new and names no order."""
    check, came, _ = inventory._as_received(tenant_id)
    return {(r.order_id, r.item_id): int(r.qty) for r in s.execute(
        select(SupplierDocument.order_id, SupplierDocumentLine.item_id, func.sum(came).label("qty"))
        .join(SupplierDocument, SupplierDocument.id == SupplierDocumentLine.document_id).outerjoin(*check)
        .where(SupplierDocument.tenant_id == tenant_id, SupplierDocument.status == "posted",
               SupplierDocument.order_id.in_(order_ids))
        .group_by(SupplierDocument.order_id, SupplierDocumentLine.item_id))}


def _missing(s: Session, tenant_id: str) -> dict[tuple, int]:
    """(order, item, warehouse) -> ordered and not here yet, in the orders nobody closed."""
    rows = s.execute(select(PurchaseOrder.id, PurchaseOrder.warehouse_id, PurchaseOrderLine.item_id, PurchaseOrderLine.qty_micro)
                     .join(PurchaseOrderLine, PurchaseOrderLine.order_id == PurchaseOrder.id)
                     .where(PurchaseOrder.tenant_id == tenant_id, PurchaseOrder.closed_at.is_(None))).all()
    came = _arrived(s, tenant_id, {r.id for r in rows})
    left = {(r.id, r.item_id, r.warehouse_id): r.qty_micro - came.get((r.id, r.item_id), 0) for r in rows}
    return {k: qty for k, qty in left.items() if qty > 0}  # too much of one order does not eat into another


def _on_way(s: Session, tenant_id: str) -> dict[tuple, int]:
    """(item, warehouse) -> ordered and not here yet, over all orders."""
    out: dict[tuple, int] = {}
    for (_, item_id, warehouse_id), qty in _missing(s, tenant_id).items():
        out[item_id, warehouse_id] = out.get((item_id, warehouse_id), 0) + qty
    return out


def still_ordered(s: Session, tenant_id: str, item_id: int) -> str | None:
    """The supplier of an open order these goods have not come from yet: they stay in use until then (F120)."""
    waits = [order_id for order_id, item, _ in _missing(s, tenant_id) if item == item_id]
    return s.scalar(select(Supplier.name).join(PurchaseOrder, PurchaseOrder.supplier_id == Supplier.id).where(
        PurchaseOrder.tenant_id == tenant_id, PurchaseOrder.id.in_(waits))
        .order_by(PurchaseOrder.created_at, PurchaseOrder.id).limit(1)) if waits else None


def place_order(s: Session, tenant_id: str, *, supplier_id: int, warehouse_id: int, lines: list[dict], actor: str,
                now: datetime) -> PurchaseOrder:
    """``was_on_way_micro`` is what the person saw on its way: somebody else may have ordered it meanwhile.
    Does not commit."""
    from . import catalog

    if len({x["item_id"] for x in lines}) != len(lines):
        raise InvalidInventory("the same goods are given twice")
    if s.scalar(select(Supplier.id).where(Supplier.id == supplier_id, Supplier.tenant_id == tenant_id)) is None:
        raise NotFound("supplier not found")
    catalog._turn(s, tenant_id, "orders")                  # two people ordering the same goods: one after the other
    inventory._usable(s, tenant_id, [x["item_id"] for x in lines])
    coming = _on_way(s, tenant_id)
    if any(coming.get((x["item_id"], warehouse_id), 0) != x["was_on_way_micro"] for x in lines):
        raise Conflict("these goods were ordered or arrived meanwhile")
    o = PurchaseOrder(id=str(uuid.uuid4()), tenant_id=tenant_id, supplier_id=supplier_id, warehouse_id=warehouse_id,
                      created_by=actor, created_at=now)
    for n, x in enumerate(lines, start=1):
        qty = inventory._resolve_line_qty(s, tenant_id, supplier_id, inventory.DocLine(
            x["item_id"], x["qty_micro"], 0, 0, pack_id=x["pack_id"], pack_count=x["pack_count"]))
        o.lines.append(PurchaseOrderLine(tenant_id=tenant_id, line_no=n, item_id=x["item_id"], qty_micro=qty,
                                         pack_id=x["pack_id"], pack_count=x["pack_count"]))
    s.add(o)
    s.flush()
    return o


FINISHED = 20                # orders arrived or closed in one answer; the open ones are always all there


def orders(s: Session, tenant_id: str, *, warehouse_ids: set[int] | None = None, order_id: str | None = None) -> list[dict]:
    """The newest first: all that are still coming, and the last finished ones. No prices: nothing is agreed here."""
    stmt = select(PurchaseOrder).where(PurchaseOrder.tenant_id == tenant_id)
    if warehouse_ids is not None:
        stmt = stmt.where(PurchaseOrder.warehouse_id.in_(warehouse_ids))
    if order_id is not None:
        stmt = stmt.where(PurchaseOrder.id == order_id)
    found = s.scalars(stmt.order_by(PurchaseOrder.created_at.desc(), PurchaseOrder.id)
                      .execution_options(populate_existing=True)).all()
    ids = [o.id for o in found]
    came = _arrived(s, tenant_id, ids)
    papers: dict[str, list[dict]] = {}
    for d in s.scalars(select(SupplierDocument).where(
            SupplierDocument.tenant_id == tenant_id, SupplierDocument.order_id.in_(ids), SupplierDocument.status != "cancelled")
            .order_by(SupplierDocument.created_at, SupplierDocument.id)):
        papers.setdefault(d.order_id, []).append({"id": d.id, "doc_no": d.doc_no, "doc_type": d.doc_type, "status": d.status})
    packs = {p.id: p for p in s.scalars(select(ItemPack).where(
        ItemPack.tenant_id == tenant_id, ItemPack.id.in_({x.pack_id for o in found for x in o.lines if x.pack_id})))}
    items = {i.id: i for i in s.scalars(select(Item).where(
        Item.tenant_id == tenant_id, Item.id.in_({x.item_id for o in found for x in o.lines})))}
    out, finished = [], 0
    for o in found:
        rows = []
        for x in o.lines:
            pack, got = packs.get(x.pack_id), came.get((o.id, x.item_id), 0)
            rows.append({"item_id": x.item_id, "name": items[x.item_id].name, "uom": items[x.item_id].uom,
                         "qty_micro": x.qty_micro, "arrived_qty_micro": got, "left_qty_micro": max(x.qty_micro - got, 0),
                         "pack_id": x.pack_id, "pack_name": pack.name if pack else None, "pack_count": x.pack_count,
                         "pack_qty_micro": pack.qty_micro if pack and pack.active else None,
                         "supplier_code": pack.supplier_sku if pack and pack.supplier_id == o.supplier_id else None})
        state = "closed" if o.closed_at else "open" if any(r["left_qty_micro"] for r in rows) else "arrived"
        finished += state != "open"
        if state == "open" or finished <= FINISHED:
            out.append({"id": o.id, "supplier_id": o.supplier_id, "warehouse_id": o.warehouse_id, "state": state,
                        "ordered_at": o.created_at.isoformat(), "lines": rows, "papers": papers.get(o.id, [])})
    return out


def set_closed(s: Session, tenant_id: str, order_id: str, closed: bool, *, actor: str, now: datetime) -> bool:
    """Nothing more comes, or that was a mistake. Returns whether it changed; does not commit."""
    from . import catalog
    catalog._turn(s, tenant_id, "orders")  # same on-way policy lock as placing/transfer review
    o = s.scalar(select(PurchaseOrder).where(PurchaseOrder.id == order_id, PurchaseOrder.tenant_id == tenant_id)
                 .with_for_update().execution_options(populate_existing=True))
    if o is None:
        raise NotFound("order not found")
    if (o.closed_at is not None) == closed:
        return False
    o.closed_at, o.closed_by = (now, actor) if closed else (None, None)
    s.flush()
    if not closed:                                         # what comes after all must be goods in use (F120)
        inventory._usable(s, tenant_id, [item for order, item, _ in _missing(s, tenant_id) if order == order_id])
    return True


def to_order(s: Session, tenant_id: str, *, today: date, locations: frozenset | set | None = None) -> dict:
    """What is below its minimum in the warehouses of ``locations`` (None = all): how much brings it to the target,
    in whole packs when it was last bought in a pack. Stock below zero counts as none: a receipt is missing there.
    What is on its way counts as if it were there."""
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
    coming = _on_way(s, tenant_id)
    low = [(it, lv.warehouse_id, lv, have, coming.get((it.id, lv.warehouse_id), 0)) for it, lv, have in low]
    low = [x for x in low if max(x[3], 0) + x[4] < x[2].min_qty_micro]
    return {"warehouses": ids, "lines": _known(s, tenant_id, low, today=today, scope=None if locations is None else set(ids))}


def orderable(s: Session, tenant_id: str, warehouse_id: int, *, today: date, scope: set[int] | None = None) -> dict:
    """All goods in use that are bought, for an order to one warehouse: the same words as in ``to_order``.
    The quantity is what brings it to its target; 0 when it has none or is there already."""
    coming = _on_way(s, tenant_id)
    rows = s.execute(
        select(Item, StockLevel, func.coalesce(StockBalance.qty_micro, 0))
        .outerjoin(StockLevel, (StockLevel.item_id == Item.id) & (StockLevel.warehouse_id == warehouse_id))
        .outerjoin(StockBalance, (StockBalance.item_id == Item.id) & (StockBalance.warehouse_id == warehouse_id))
        .where(Item.tenant_id == tenant_id, Item.active.is_(True)).order_by(func.lower(Item.name), Item.id)).all()
    found = _known(s, tenant_id, [(it, warehouse_id, lv, have, coming.get((it.id, warehouse_id), 0)) for it, lv, have in rows],
                   today=today, scope=scope)
    return {"warehouse_id": warehouse_id, "lines": [x for x in found if not x["made"]]}


def _known(s: Session, tenant_id: str, rows: list[tuple], *, today: date, scope: set[int] | None) -> list[dict]:
    """(goods, warehouse, level, stock, on its way) -> what is known for ordering it. ``scope``: the own warehouses;
    a place never sees where another place buys, or for how much."""
    items = sorted({x[0].id for x in rows})
    if not items:
        return []
    bought, drafts = _bought_last(s, tenant_id, items, scope), _on_drafts(s, tenant_id, items)
    made = {r.output_item_id for r in inventory._recipes_ahead(s, tenant_id, today)
            if r.output_item_id is not None and r.valid_from <= today}
    prices = {(p["item_id"], p["supplier_id"]): p["unit_cost_micro"]
              for p in inventory.last_prices_of(s, tenant_id, items, warehouse_ids=scope)}
    packs = {p.id: p for p in s.scalars(select(ItemPack).where(
        ItemPack.tenant_id == tenant_id, ItemPack.active.is_(True),
        ItemPack.id.in_({p for _, p in bought.values() if p is not None})))}
    lines = []
    for it, wh, lv, have, way in rows:
        supplier, pack_id = (None, None) if it.id in made else bought.get(it.id, (None, None))
        need = max((lv.target_qty_micro or lv.min_qty_micro or 0) - max(have, 0) - way, 0) if lv else 0
        pack = packs.get(pack_id)
        count = -(-need // pack.qty_micro) if pack else None
        order = count * pack.qty_micro if pack else need
        unit = prices.get((it.id, supplier))
        lines.append({
            "item_id": it.id, "sku": it.sku, "name": it.name, "uom": it.uom, "warehouse_id": wh,
            "qty_micro": have, "min_qty_micro": lv.min_qty_micro if lv else None,
            "target_qty_micro": lv.target_qty_micro if lv else None,
            "order_qty_micro": order, "on_way_qty_micro": way, "pack_id": pack.id if pack else None, "pack_qty_micro": pack.qty_micro if pack else None,
            "pack_name": pack.name if pack else None, "pack_count": count,
            "supplier_code": pack.supplier_sku if pack and pack.supplier_id == supplier else None,
            "made": it.id in made, "supplier_id": supplier, "unit_cost_micro": unit,
            "net_cents": muldiv(unit, order, QTY_SCALE * QTY_SCALE) if unit else None,
            "draft_qty_micro": drafts.get((it.id, wh), 0)})
    return lines
