"""Catering C1: read-only event menu estimate using Product Core.

No reservation, sale, stock move, invoice or accepted proposal is created.
Money is integer cents and stock quantities are integer micro-units.
A missing source, price or cost is never treated as zero.
"""
from __future__ import annotations

from collections import defaultdict
import hashlib
import json
from datetime import date, datetime, time
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, model_serializer
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import availability, catalog, inventory, services
from .models import Item, Product, StockBalance, Warehouse
from .money import vat_from_gross

Id = Annotated[int, Field(strict=True, ge=1, le=2**31 - 1)]
Cents = Annotated[int, Field(strict=True, ge=0, le=100_000_000)]
Count = Annotated[int, Field(strict=True, ge=1, le=10_000)]
COST_CATEGORIES = ("labour", "transport", "rental", "packaging", "other", "overhead")
SECTIONS = ("welcome", "starter", "main", "side", "dessert", "drinks", "other")      # the order on the offer
MAX_EXACT_BROWSER_INT = 2**53 - 1


def estimate_hash(estimate) -> str:
    """Same economic evidence across different calculation timestamps."""
    known = {k:v for k,v in estimate.items() if k not in ("priced_at","price_at","estimate_hash")}
    raw = json.dumps(known,sort_keys=True,separators=(",",":"),ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def _browser_int(number: int | None) -> int | None:
    if number is not None and abs(number) > MAX_EXACT_BROWSER_INT:
        raise inventory.InvalidInventory("estimate outside exact display range")
    return number


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MenuLine(Strict):
    product_id: Id
    count: Count
    basis: Literal["per_guest", "fixed"] = "per_guest"
    proposed_unit_gross_cents: Cents | None = None
    section: Literal["welcome", "starter", "main", "side", "dessert", "drinks", "other"] | None = None


class Costs(Strict):
    labour: Cents | None = None
    transport: Cents | None = None
    rental: Cents | None = None
    packaging: Cents | None = None
    other: Cents | None = None
    overhead: Cents | None = None


class WorkLine(Strict):
    """Planned work of one stage: how many people, how long each, what an hour costs us with taxes. Nobody's own pay."""
    stage: Literal["preparing", "cooking", "packing", "driving", "serving", "cleaning"]
    people: Annotated[int, Field(strict=True, ge=1, le=500)]
    seconds: Annotated[int, Field(strict=True, ge=1, le=86400)]
    hourly_cents: Annotated[int, Field(strict=True, ge=0, le=100_000)] | None = None


class PreviewIn(Strict):
    warehouse_id: Id
    event_date: date
    guests: Count
    lines: Annotated[list[MenuLine], Field(min_length=1, max_length=100)]
    costs: Costs = Field(default_factory=Costs)
    work: Annotated[list[WorkLine], Field(max_length=20)] = Field(default_factory=list)

    @model_serializer(mode="wrap")
    def _as_before(self, plain):
        """An event without planned hours is written as it always was: saved requests and their marks stay the same."""
        out = plain(self)
        if not self.work:
            out.pop("work", None)
        return out


def planned_work(lines: list[WorkLine]) -> dict | None:
    """The hours and the cost of the planned work. An hour without a price leaves the cost unknown, never nothing."""
    if not lines:
        return None
    rows = [{**x.model_dump(), "total_seconds": x.people * x.seconds, "cost_cents": None if x.hourly_cents is None
             else inventory.muldiv(x.people * x.seconds, x.hourly_cents, 3600)} for x in lines]
    unknown = any(r["cost_cents"] is None for r in rows)
    return {"lines": rows, "seconds": sum(r["total_seconds"] for r in rows),
            "cost_cents": None if unknown else sum(r["cost_cents"] for r in rows)}


def preview(s: Session, tenant_id: str, *, body: PreviewIn, warehouse: Warehouse,
            now: datetime, timezone: str) -> dict:
    if warehouse.tenant_id != tenant_id or warehouse.id != body.warehouse_id:
        raise services.NotFound("warehouse not found")
    if body.event_date < now.astimezone(ZoneInfo(timezone)).date():
        raise inventory.InvalidInventory("estimate only supports today and future events")
    local_now = now.astimezone(ZoneInfo(timezone))
    # C1a has a date, not yet a service time. For today use no earlier than now;
    # for a future date noon is a clearly labeled estimate. No offline history cutoff.
    day = max(datetime.combine(body.event_date, time(12), ZoneInfo(timezone)), local_now)
    ids = {line.product_id for line in body.lines}
    products = {p.id: p for p in s.scalars(select(Product).where(
        Product.tenant_id == tenant_id, Product.id.in_(ids), Product.active.is_(True)))}
    if set(products) != ids:
        raise services.NotFound("product not found")
    if catalog.variant_bases(s, tenant_id, warehouse.location_id, ids, day):
        raise availability.VariantRequired("choose a variant: this product is sold as its variants")
    menu, demand = [], defaultdict(int)
    unpriced = False
    unsourced = False
    for line in body.lines:
        p = products[line.product_id]
        qty = line.count * (body.guests if line.basis == "per_guest" else 1)
        if qty > 100_000:
            raise inventory.InvalidInventory("too many servings on one menu line")
        gross, price_source, price_version = catalog.usual(s, tenant_id, p, warehouse.location_id, day)
        if p.kind == "open_price":
            gross, price_source, price_version = None, "none", None
        if line.proposed_unit_gross_cents is not None:
            gross, price_source, price_version = line.proposed_unit_gross_cents, "manual_estimate", None
        rate = services.tax_rate_for(s, p.tax_category, body.event_date)
        line_gross = _browser_int(gross * qty if gross is not None else None)
        vat = vat_from_gross(line_gross, rate) if line_gross is not None else None
        plan = inventory.resolve_consumption_plan(s, tenant_id, warehouse_id=warehouse.id, business_date=body.event_date,
                                                  register_id=0, lines=[(p.sku, qty)], sold_at=now)
        if not plan:
            unsourced = True
        item_refs = []
        for _, item, q, recipe, version in plan or []:
            demand[item] += q
            if demand[item] > 10**15:
                raise inventory.InvalidInventory("ingredient amount exceeds estimate limit")
            item_refs.append({"item_id": item, "qty_micro": q, "recipe_id": recipe, "recipe_version": version})
        unpriced |= line_gross is None
        menu.append({"product_id": p.id, "name": p.name, "section": line.section, "quantity": qty, "basis": line.basis,
                     "count": line.count, "unit_gross_cents": gross, "price_source": price_source,
                     "price_version": price_version, "vat_rate_bp": rate, "gross_cents": line_gross,
                     "vat_cents": vat, "net_cents": None if vat is None else line_gross - vat,
                     "source_missing": not plan, "components": item_refs})
    items = {i.id: i for i in s.scalars(select(Item).where(Item.tenant_id == tenant_id, Item.id.in_(demand)))}
    if set(items) != set(demand):
        raise inventory.InvalidInventory("recipe has unknown ingredient")
    balances = {b.item_id: b for b in s.scalars(select(StockBalance).where(
        StockBalance.tenant_id == tenant_id, StockBalance.warehouse_id == warehouse.id,
        StockBalance.item_id.in_(demand)))}
    goods = []
    for item_id, need in sorted(demand.items()):
        item = items[item_id]
        b = balances.get(item_id)
        have = _browser_int(b.qty_micro if b else 0)
        shortage = _browser_int(max(need - max(have, 0), 0))
        cost = None
        # A non-zero carrying value or last unit cost is the available evidence.
        # Valuation is the exact current aggregate demand estimate, not recorded consumption.
        if b and have > 0 and have >= need and b.value_cents > 0:
            cost = inventory.muldiv(b.value_cents, need, have)
        elif b and shortage and b.last_unit_cost_micro > 0 and (have <= 0 or b.value_cents > 0):
            cost = (b.value_cents if have > 0 else 0) + inventory.muldiv(
                b.last_unit_cost_micro, shortage, inventory.QTY_SCALE**2)
        if cost is not None and not 0 <= cost <= 10**12:
            raise inventory.InvalidInventory("ingredient estimate outside supported range")
        goods.append({"item_id": item_id, "name": item.name, "uom": item.uom, "required_micro": need,
                      "on_hand_micro": have, "shortage_micro": shortage, "estimated_cost_cents": cost,
                      "direct_allergen_mark": item.allergens, "active": item.active})
    cost_lines = body.costs.model_dump()
    work = planned_work(body.work)
    if work:
        if cost_lines["labour"] is not None:
            raise inventory.InvalidInventory("planned hours already give the cost of work")
        cost_lines["labour"] = work["cost_cents"]
    missing = (["stock_source"] if unsourced else []) + [
        category for category in COST_CATEGORIES if cost_lines[category] is None]
    if any(row["estimated_cost_cents"] is None for row in goods):
        missing.append("ingredient_cost")
    if any(not row["active"] for row in goods):
        missing.append("inactive_ingredient")
    food = None if unsourced or any(row["estimated_cost_cents"] is None for row in goods) else sum(
        row["estimated_cost_cents"] for row in goods)
    food = _browser_int(food)
    gross_total = None if unpriced else _browser_int(sum(row["gross_cents"] for row in menu))
    vat_total = None if unpriced else _browser_int(sum(row["vat_cents"] for row in menu))
    net = None if unpriced else gross_total - vat_total
    estimate = None if missing else _browser_int(food + sum(cost_lines.values()))
    result = None if net is None or estimate is None else net - estimate
    margin = None if result is None or not net else inventory.muldiv(result, 10_000, net)
    # Browser consumers must not silently round an extremely large basis-point value.
    margin_out_of_range = margin is not None and abs(margin) > MAX_EXACT_BROWSER_INT
    if margin_out_of_range:
        margin = None
    # What part of the sale the goods take: 25,00 % = 2500. Left out where a screen could not show it exactly.
    food_share = inventory.muldiv(food, 10_000, net) if food is not None and net else None
    if food_share is not None and food_share > 1_000_000:
        food_share = None
    out = {"status": "estimate_only", "priced_at": now.isoformat(), "price_at": day.isoformat(), "event_date": body.event_date.isoformat(),
            "warehouse_id": warehouse.id, "guests": body.guests, "menu": menu, "goods": goods,
            "gross_cents": gross_total, "vat_cents": vat_total, "net_cents": net, "food_cost_cents": food,
            "other_costs_cents": cost_lines, "missing_costs": missing, "total_cost_cents": estimate,
            "estimated_result_cents": result, "margin_bp": margin, "margin_out_of_range": margin_out_of_range,
            "food_cost_bp": food_share,
            "gross_per_guest_cents": None if gross_total is None else inventory.muldiv(gross_total, 1, body.guests),
            "capacity_checked": False, "allergen_lineage_checked": False, "reserved": False}
    if work:
        out["work"] = work
    out["estimate_hash"] = estimate_hash(out)
    return out
