"""The goods an event really took from the stock, and what of them came back (#415 W2, #408).

Goods leave the event's own place's warehouse once, at average cost, and are a cost of the event: they are no sale and no loss, so
they stand in the stock ledger under a kind of their own (``event_use``). What was left comes back at the very cost it left with.
Rows and movements are only added. What the plan asks for is only offered to the person; nothing is ever taken without them. An
event whose dishes were sold at the till has its goods in those sales already, and nothing here may take them again by itself.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from typing import Annotated, Callable
from uuid import uuid4

from pydantic import Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import catering_drafts, inventory, people_admin as pa, services
from .models import CateringDraft, CateringGoodsEntry as Entry, Item, Location, Staff, StockMovement, Warehouse

KIND, REF = "event_use", "event_goods"


class GoodsLine(pa.BaseModel):
    model_config = pa.ConfigDict(extra="forbid")
    item_id: Annotated[int, Field(strict=True, ge=1, le=2**31 - 1)]
    qty_micro: Annotated[int, Field(strict=True, ge=1, le=10**15)]


class _Lines(pa.Input):
    lines: Annotated[list[GoodsLine], Field(min_length=1, max_length=300)]
    happened_at: datetime | None = None                                    # booked later than it happened
    seen: Annotated[int, Field(strict=True, ge=0, le=2**31 - 1)]           # how many rows the person had before them

    @field_validator("lines")
    @classmethod
    def _once_each(cls, lines):
        if len({x.item_id for x in lines}) != len(lines):
            raise ValueError("the same goods stand on two lines")
        return lines


class TakeIn(_Lines):
    warehouse_id: Annotated[int, Field(strict=True, ge=1, le=2**31 - 1)]


class BackIn(_Lines):
    pass


def _replay(s: Session, who, body, draft_id: str, returns_id: str | None) -> bool:
    old = s.scalar(select(Entry).where(Entry.tenant_id == who.tenant_id, Entry.request_key == body.request_key))
    if old is not None and (old.request_hash, old.draft_id, old.returns_id, old.created_by) != (pa._hash(body), draft_id, returns_id, who.staff_id):
        raise services.Conflict("event goods request key already used")
    return old is not None


def _next(s: Session, who, body, draft_id: str, returns_id: str | None, location_id: int) -> bool:
    """Whether this is new work. Two people at one place wait for each other, and the second is told what the first did.
    The lock lets rows that only name the place be written: a sale that already holds the goods must not wait for us."""
    if _replay(s, who, body, draft_id, returns_id):
        return False
    s.scalar(select(Location.id).where(Location.tenant_id == who.tenant_id, Location.id == location_id).with_for_update(key_share=True))
    if _replay(s, who, body, draft_id, returns_id):
        return False
    if s.scalar(select(func.count()).select_from(Entry).where(Entry.tenant_id == who.tenant_id, Entry.draft_id == draft_id)) != body.seen:
        raise services.Conflict("event goods changed meanwhile")
    return True


def _write(s: Session, who, body, ident: str, draft_id: str, warehouse_id: int, returns_id: str | None, value: int,
           moment: datetime, bdate: date, now: datetime, unpriced: tuple | list = ()) -> None:
    s.add(Entry(id=ident, tenant_id=who.tenant_id, draft_id=draft_id, warehouse_id=warehouse_id, returns_id=returns_id, value_cents=value, unpriced_items=json.dumps(sorted(unpriced)),
                happened_at=moment, business_date=bdate, request_key=body.request_key, request_hash=pa._hash(body),
                created_by=who.staff_id, created_at=now))
    inventory._stock_changed(s, who.tenant_id, warehouse_id, [x.item_id for x in body.lines], REF, ident, now)
    s.flush()


def take(s: Session, who, draft_id: str, body: TakeIn, now: datetime, day_of: Callable[[datetime], date]) -> bool:
    """Whether goods left the stock now; the same request again takes nothing."""
    event = catering_drafts.draft(s, who, draft_id)
    if not _next(s, who, body, draft_id, None, event.location_id):
        return False
    wh = s.scalar(select(Warehouse).where(Warehouse.tenant_id == who.tenant_id, Warehouse.id == body.warehouse_id))
    if wh is None:
        raise services.NotFound("warehouse not found")
    if wh.location_id != event.location_id:
        raise inventory.InvalidInventory("event goods come from the warehouse of the event's own place")
    moment = inventory.moment_of(body.happened_at, now)
    for x in body.lines:
        inventory._item(s, who.tenant_id, x.item_id)
    bals = inventory._lock_balances(s, who.tenant_id, [(x.item_id, wh.id) for x in body.lines])
    ident, bdate = str(uuid4()), day_of(moment)
    unpriced = [x.item_id for x in body.lines if inventory.known_cost(bals[(x.item_id, wh.id)], x.qty_micro) is None]
    value = sum(inventory._consume(s, bals[(x.item_id, wh.id)], x.qty_micro, kind=KIND, ref_type=REF, ref_id=ident, ref_line=n,
                                   bdate=bdate, now=moment, to_cogs=False) for n, x in enumerate(body.lines, 1))
    _write(s, who, body, ident, draft_id, wh.id, None, value, moment, bdate, now, unpriced)
    return True


def entry_of(s: Session, who, entry_id: str) -> tuple[Entry, CateringDraft]:
    row = s.scalar(select(Entry).where(Entry.tenant_id == who.tenant_id, Entry.id == entry_id))
    if row is None:
        raise services.NotFound("event goods not found")
    return row, catering_drafts.draft(s, who, row.draft_id)


def bring_back(s: Session, who, entry_id: str, body: BackIn, now: datetime, day_of: Callable[[datetime], date]) -> tuple[str, bool]:
    """What was left (or taken by mistake) goes back to the shelf it came from, never more than was taken."""
    row, event = entry_of(s, who, entry_id)
    if row.returns_id:
        raise services.Conflict("event goods can only come back from a taking")
    if not _next(s, who, body, row.draft_id, row.id, event.location_id):
        return row.draft_id, False
    moment = inventory.moment_of(body.happened_at, now)
    if moment < row.happened_at:
        raise inventory.InvalidInventory("event goods cannot come back before they were taken")
    out = _lines(s, who.tenant_id, [row.id])[row.id]
    for x in body.lines:
        if x.item_id not in out or x.qty_micro > out[x.item_id]["qty"] - out[x.item_id]["back"]:
            raise inventory.InvalidInventory("more event goods come back than were taken")
    bals = inventory._lock_balances(s, who.tenant_id, [(x.item_id, row.warehouse_id) for x in body.lines])
    ident, bdate, total = str(uuid4()), day_of(moment), 0
    for n, x in enumerate(body.lines, 1):
        o = out[x.item_id]                                                  # of the whole so far, so the last cent comes back too
        value = inventory.muldiv(o["value"], o["back"] + x.qty_micro, o["qty"]) - o["back_value"]
        inventory._move(s, bals[(x.item_id, row.warehouse_id)], kind=KIND, qty=x.qty_micro, value=value, ref_type=REF, ref_id=ident,
                        ref_line=n, bdate=bdate, now=moment)
        total += value
    _write(s, who, body, ident, row.draft_id, row.warehouse_id, row.id, -total, moment, bdate, now)
    return row.draft_id, True


def _lines(s: Session, tenant: str, takes: list[str]) -> dict[str, dict[int, dict]]:
    """What each taking took of every item and what of it is back: quantities and cost, all positive."""
    back_of = dict(s.execute(select(Entry.id, Entry.returns_id).where(Entry.tenant_id == tenant, Entry.returns_id.in_(takes))).all())
    out: dict[str, dict[int, dict]] = {t: {} for t in takes}
    for m in s.scalars(select(StockMovement).where(StockMovement.tenant_id == tenant, StockMovement.ref_type == REF,
                                                   StockMovement.ref_id.in_([*takes, *back_of])).order_by(StockMovement.id)):
        if m.ref_id in out:
            out[m.ref_id][m.item_id] = {"qty": -m.qty_micro, "value": -m.value_cents, "back": 0, "back_value": 0, "id": m.id, "negative": m.negative_stock}
        else:                                                               # a coming back is always written after its taking
            o = out[back_of[m.ref_id]][m.item_id]
            o["back"] += m.qty_micro
            o["back_value"] += m.value_cents
    return out


def of_event(s: Session, tenant: str, draft: CateringDraft, estimate: dict) -> dict:
    """Every taking with its goods, what the plan still asks for, and the cost. Goods whose price nobody knows leave the cost unknown."""
    rows = list(s.scalars(select(Entry).where(Entry.tenant_id == tenant, Entry.draft_id == draft.id)))
    takes = [r for r in rows if not r.returns_id]
    lines = _lines(s, tenant, [r.id for r in takes])
    takes.sort(key=lambda r: min(o["id"] for o in lines[r.id].values()))       # as they happened to be booked, also in one second
    items = {i.id: i for i in s.scalars(select(Item).where(Item.tenant_id == tenant, Item.id.in_({k for v in lines.values() for k in v})))}
    names = dict(s.execute(select(Staff.id, Staff.display_name).where(Staff.tenant_id == tenant, Staff.id.in_({r.created_by for r in rows}))).all())
    houses = list(s.scalars(select(Warehouse).where(Warehouse.tenant_id == tenant, Warehouse.location_id == draft.location_id)
                            .order_by(Warehouse.is_default.desc(), Warehouse.name, Warehouse.id)))
    used: dict[int, int] = {}
    unpriced: set[str] = set()
    for r in takes:
        nobody_knew = json.loads(r.unpriced_items)
        for item_id, o in lines[r.id].items():
            left = o["qty"] - o["back"]
            used[item_id] = used.get(item_id, 0) + left
            if left and item_id in nobody_knew:
                unpriced.add(items[item_id].name)
    took = any(used.values())
    return {"seen": len(rows), "planned_cents": estimate["food_cost_cents"], "unpriced": sorted(unpriced),
            "done_cents": sum(r.value_cents for r in rows) if took and not unpriced else None, "took": took,
            "warehouses": [{"id": w.id, "name": w.name} for w in houses], "warehouse_id": draft.warehouse_id,
            "plan": [{"item_id": g["item_id"], "name": g["name"], "uom": g["uom"], "planned_micro": g["required_micro"],
                      "taken_micro": used.get(g["item_id"], 0)} for g in estimate.get("goods", [])],
            "takes": [{"entry_id": r.id, "warehouse_id": r.warehouse_id, "at": r.happened_at.isoformat(), "by": names.get(r.created_by),
                       "value_cents": sum(o["value"] - o["back_value"] for o in lines[r.id].values()),
                       "lines": [{"item_id": k, "name": items[k].name, "uom": items[k].uom, "qty_micro": o["qty"], "back_micro": o["back"],
                                  "value_cents": o["value"] - o["back_value"], "negative_stock": o["negative"]} for k, o in lines[r.id].items()]}
                      for r in takes]}


def mismatches(s: Session, tenant: str) -> list[dict]:
    """The cost of every row equals its own movements, and no movement stands without its row."""
    moved = {r: (int(v), int(n)) for r, v, n in s.execute(select(StockMovement.ref_id, func.sum(StockMovement.value_cents), func.count()).where(
        StockMovement.tenant_id == tenant, StockMovement.ref_type == REF).group_by(StockMovement.ref_id))}
    out = []
    for ident, value in s.execute(select(Entry.id, Entry.value_cents).where(Entry.tenant_id == tenant)):
        v, n = moved.pop(ident, (0, 0))
        if -v != value or not n:
            out.append({"event_goods": ident, "value_cents": value, "movements": [n, -v]})
    return out + [{"event_goods": ident, "value_cents": None, "movements": [n, -v]} for ident, (v, n) in sorted(moved.items())]
