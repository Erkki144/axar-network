"""How many more of an offer the goods here are enough for ("Jääb 4"), told on the till. Reads only.

What the place's sales warehouse holds, less what is already promised: open bills of every table, paid sales whose
goods the stock consumer has not taken yet, and the basket on the asking till. A sale takes from stock exactly this
way (``inventory._resolve_consumption``), so made goods count as made, never as ingredients that could become more.

It is advice. A delivery may stand in the kitchen before anyone has entered it, so nothing is refused here: that is
what the mark "otsas" is for. Goods never received in this warehouse are not known, and nothing is said about them.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import extras, inventory
from .models import QTY_SCALE, DiningTable, EventConsumer, Order, OrderLine, OutboxEvent, Product, SaleConsumptionPlan, StockBalance, Warehouse


SHOWN = 10                                    # above this a cashier does not need the number


def left(s: Session, tenant_id: str, location_id: int | None, basket: Iterable[tuple[int, int]], *, day: date,
         register_id: int | None = None) -> dict[int, int]:
    """{product id: how many more}, only where it is ``SHOWN`` or fewer. While a counter sale is paid by card, its
    basket also stands on the till's own hidden table (``register_id``): it is counted once, as the basket."""
    wh = s.scalar(select(Warehouse.id).where(Warehouse.tenant_id == tenant_id, Warehouse.location_id == location_id,
                                             Warehouse.is_default.is_(True))) if location_id is not None else None
    if wh is None:
        return {}
    have = {item: qty for item, qty in s.execute(select(StockBalance.item_id, StockBalance.qty_micro).where(
        StockBalance.tenant_id == tenant_id, StockBalance.warehouse_id == wh,
        (StockBalance.qty_micro > 0) | (StockBalance.last_unit_cost_micro > 0)))}
    if not have:
        return {}
    takes = _takes(s, tenant_id, day)
    promised = list(basket) + [(p, q) for p, q in s.execute(
        select(OrderLine.product_id, func.sum(OrderLine.quantity)).join(Order, Order.id == OrderLine.order_id)
        .join(DiningTable, DiningTable.id == Order.table_id)
        .where(Order.tenant_id == tenant_id, OrderLine.tenant_id == tenant_id, Order.location_id == location_id,
               Order.status.in_(("open", "partially_paid")),
               (DiningTable.register_id.is_(None)) | (DiningTable.register_id != register_id)).group_by(OrderLine.product_id))]
    for raw, count in s.execute(select(OrderLine.extras, OrderLine.quantity).join(Order, Order.id == OrderLine.order_id)
                                .join(DiningTable, DiningTable.id == Order.table_id)
                                .where(Order.tenant_id == tenant_id, Order.location_id == location_id, OrderLine.extras.is_not(None),
                                       Order.status.in_(("open", "partially_paid")),
                                       (DiningTable.register_id.is_(None)) | (DiningTable.register_id != register_id))):
        promised += [(x, count) for x in extras.ids(raw)]
    for product, count in promised:
        for item, qty in takes.get(product, {}).items():
            if item in have:
                have[item] -= qty * int(count)
    for item, qty in _sold_not_taken(s, tenant_id, wh):
        if item in have:
            have[item] -= int(qty)
    out = {}
    for product, goods in takes.items():
        known = [max(have[item], 0) // qty for item, qty in goods.items() if item in have]
        if known and min(known) <= SHOWN:
            out[product] = min(known)
    return out


def _takes(s: Session, tenant_id: str, day: date) -> dict[int, dict[int, int]]:
    """What one sale of each offer takes from stock today: {product: {goods: quantity}}."""
    products = {p.id: p for p in s.execute(select(Product.id, Product.stock_mode, Product.stock_item_id, Product.stock_since,
                                             Product.variant_of_id).where(
        Product.tenant_id == tenant_id, Product.active.is_(True)))}
    recipes, later = {}, set()
    for r in inventory._recipes_ahead(s, tenant_id, day, output_item_id=None):
        if r.valid_from <= day:
            recipes[r.product_id] = r
        else:
            later.add(r.product_id)
    out: dict[int, dict[int, int]] = {}
    for p in products.values():
        base = products.get(p.variant_of_id)
        # A variant follows its base until it has goods of its own, or until its own first recipe holds.
        at = base if base is not None and (p.stock_mode == "none" or
                                           p.stock_mode == "recipe" and p.id not in recipes and p.id in later) else p
        if at.stock_mode == "item" and at.stock_item_id is not None:
            if at is not p and p.stock_mode == "recipe" and at.stock_since != p.stock_since:
                continue                                    # as ``inventory.source_on``: nothing is decided for it yet
            out[p.id] = {at.stock_item_id: QTY_SCALE}
        elif at.stock_mode == "recipe" and at.id in recipes:
            goods: dict[int, int] = {}
            for ln in recipes[at.id].lines:
                goods[ln.item_id] = goods.get(ln.item_id, 0) + ln.qty_micro
            out[p.id] = goods
    return out


def _sold_not_taken(s: Session, tenant_id: str, wh: int) -> list[tuple[int, int]]:
    """Paid a moment ago: the consumer has not moved these goods yet. Without them the number would jump up and back."""
    done = s.scalar(select(EventConsumer.cursor).where(EventConsumer.tenant_id == tenant_id, EventConsumer.name == "stock.consume")) or 0
    P = SaleConsumptionPlan
    return [tuple(r) for r in s.execute(
        select(P.item_id, func.sum(P.qty_micro)).join(OutboxEvent, OutboxEvent.aggregate_id == P.sale_id)
        .where(P.tenant_id == tenant_id, P.warehouse_id == wh, OutboxEvent.tenant_id == tenant_id, OutboxEvent.recorded_seq > done,
               OutboxEvent.type == "pos.sale.completed").group_by(P.item_id))]
