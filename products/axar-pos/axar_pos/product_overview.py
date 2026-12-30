"""One product at a glance (owner 30.12): what it earns, what is in stock, how it sells and which discounts it has.

Nothing is worked out here a second time: the cost is the one of „Toorainekulu ja müügikate“, the sales are the sales
report's, stock and minimums are the ordering page's. A place manager sees sums, suppliers and costs of the own
places only (F117, F119); quantities of every place, as in the stock view.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import discounts, margin_guard, sales_report, stock_order
from .models import Item, Product, StockBalance, StockLevel, Supplier, Warehouse
from .services import NotFound

DAYS = 7


def overview(s: Session, tenant_id: str, product_id: int, *, now: datetime, day: date, places: set[int] | None,
             with_stock: bool) -> dict:
    p = s.scalar(select(Product).where(Product.tenant_id == tenant_id, Product.id == product_id))
    if p is None:
        raise NotFound("product not found")
    family = {p.id: p, **{v.id: v for v in s.scalars(select(Product).where(
        Product.tenant_id == tenant_id, Product.variant_of_id == p.id))}}
    first = day - timedelta(days=DAYS - 1)
    sold = [r for r in sales_report._by_product(s, tenant_id, first, day, places) if r["product_id"] in family]
    margins = margin_guard.page(s, tenant_id, now=now, day=day, places=places, only=p.id)
    return {"product_id": p.id,
            "margins": [{**{k: r[k] for k in ("product_id", "name", "price_list_id", "price_list", "place", "price_cents", "price_net_cents",
                                             "cost_cents", "cost_bp", "no_price", "limit", "over")},
                         "earns_cents": None if r["cost_cents"] is None else r["price_net_cents"] - r["cost_cents"]}
                        for r in margins["rows"]],
            "sales": {"from": first.isoformat(), "to": day.isoformat(), "qty": sum(r["qty"] for r in sold),
                      "net_cents": sum(r["net_cents"] for r in sold),
                      "rows": [{k: r[k] for k in ("product_id", "name", "qty", "net_cents")} for r in sold]},
            "discounts": discounts.of_product(s, tenant_id, p),
            "stock": _stock(s, tenant_id, p, day, places) if with_stock else None}


def _stock(s: Session, tenant_id: str, p: Product, day: date, places: set[int] | None) -> list[dict]:
    """Per goods one sale takes: how much of it, and every warehouse with what it holds, its minimum and supplier."""
    lines, made = margin_guard._takes(s, tenant_id, p, margin_guard._Goods(s, tenant_id, day, places), day)
    ids = list(dict.fromkeys(i for i, _ in lines))
    if not ids:
        return []
    goods = {i.id: i for i in s.scalars(select(Item).where(Item.tenant_id == tenant_id, Item.id.in_(ids)))}
    houses = list(s.scalars(select(Warehouse).where(Warehouse.tenant_id == tenant_id).order_by(Warehouse.name, Warehouse.id)))
    own = {w.id for w in houses if places is None or w.location_id in places}
    have = {(b.item_id, b.warehouse_id): b.qty_micro for b in s.scalars(select(StockBalance).where(
        StockBalance.tenant_id == tenant_id, StockBalance.item_id.in_(ids)))}
    levels = {(x.item_id, x.warehouse_id): x for x in s.scalars(select(StockLevel).where(
        StockLevel.tenant_id == tenant_id, StockLevel.item_id.in_(ids)))}
    way = stock_order._on_way(s, tenant_id)
    rows = [(goods[i], w.id, levels.get((i, w.id)), have.get((i, w.id), 0), way.get((i, w.id), 0)) for i in ids for w in houses]
    known = {(x["item_id"], x["warehouse_id"]): x for x in stock_order._known(
        s, tenant_id, rows, today=day, scope=None if places is None else own)}
    suppliers = {x.id: x.name for x in s.scalars(select(Supplier).where(Supplier.tenant_id == tenant_id))}
    need: dict[int, int] = {}
    for i, qty in lines:
        need[i] = need.get(i, 0) + qty

    def house(i: int, w: Warehouse) -> dict:
        x, mine = known[i, w.id], w.id in own
        return {"warehouse_id": w.id, "name": w.name, "yours": mine, "sells": w.is_default, "qty_micro": x["qty_micro"],
                "min_qty_micro": x["min_qty_micro"] if mine else None, "target_qty_micro": x["target_qty_micro"] if mine else None,
                "on_way_qty_micro": x["on_way_qty_micro"] if mine else 0,
                "supplier": suppliers.get(x["supplier_id"]) if mine else None}
    return [{"item_id": i, "name": goods[i].name, "uom": goods[i].uom, "takes_micro": need[i], "for_micro": made,
             "warehouses": [house(i, w) for w in houses]} for i in ids]
