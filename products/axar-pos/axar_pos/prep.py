"""What to make for today or tomorrow, and how many batches of it. Reads only; a person makes and books it.

Plain arithmetic a cook can check: what this warehouse used of a made good on the same weekday of the last four weeks,
on average, less what is made already, rounded up to whole batches. The days and their numbers are returned with the
answer. With fewer than two such days the last open days are used instead, and with fewer than two of those nothing
is advised: a guess would look like knowledge.
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import inventory
from .models import DrawerSession, Item, Register, StockBalance, StockMovement, Warehouse

WEEKS, RECENT, ENOUGH = 4, 7, 2
USED = ("sale_consumption", "production_consumption", "transfer_out")     # a central kitchen's use is what it sends on


def plan(s: Session, tenant_id: str, wh: Warehouse, day: date, *, today: date) -> dict:
    """``day`` is today or tomorrow; what the rest of today still takes is counted before it."""
    recipes = {r.output_item_id: r for r in inventory._recipes_ahead(s, tenant_id, today, product_id=None) if r.valid_from <= today}
    made = {i.id: i for i in s.scalars(select(Item).where(Item.tenant_id == tenant_id, Item.active.is_(True), Item.id.in_(recipes)))}
    M, first_day = StockMovement, day - timedelta(days=7 * WEEKS)
    here = (M.tenant_id == tenant_id, M.warehouse_id == wh.id)
    open_days = sorted(d for d in s.scalars(select(M.business_date).where(*here, M.kind.in_(USED), M.business_date >= first_day,
                                                                       M.business_date < today).distinct()))
    began = {None: s.scalar(select(func.min(M.business_date)).where(*here, M.kind.in_(USED))),
             **dict(s.execute(select(M.item_id, func.min(M.business_date)).where(*here, M.item_id.in_(made)).group_by(M.item_id)).all())}
    used: dict[tuple[int, date], int] = {(i, d): -int(q) for i, d, q in s.execute(
        select(M.item_id, M.business_date, func.sum(M.qty_micro)).where(
            *here, M.kind.in_(USED), M.item_id.in_(made), M.business_date >= first_day, M.business_date <= today)
        .group_by(M.item_id, M.business_date))}
    have = {i: int(q) for i, q in s.execute(select(StockBalance.item_id, StockBalance.qty_micro).where(
        StockBalance.tenant_id == tenant_id, StockBalance.warehouse_id == wh.id))}
    over = day != today and _over(s, tenant_id, wh, today)

    rows, unknown, short = [], [], {}
    for it in sorted(made.values(), key=lambda x: (x.name.lower(), x.id)):
        usual = _usual(it.id, day, open_days, used, began)
        if usual is None:
            unknown.append({"item_id": it.id, "name": it.name})
            continue
        rest = 0
        if day != today and not over:
            now = _usual(it.id, today, open_days, used, began)
            rest = max(now["qty_micro"] - used.get((it.id, today), 0), 0) if now else 0
        gone = used.get((it.id, today), 0) if day == today else 0
        on_hand, size = have.get(it.id, 0), recipes[it.id].yield_micro
        need = max(max(usual["qty_micro"] - gone, 0) + rest - max(on_hand, 0), 0)
        batches = -(-need // size)
        rows.append({"item_id": it.id, "name": it.name, "uom": it.uom, "have_micro": on_hand, "usual_micro": usual["qty_micro"],
                     "basis": usual["basis"], "days": usual["days"], "used_today_micro": gone, "rest_of_today_micro": rest,
                     "need_micro": need, "yield_micro": size, "batches": batches})
        for ln in recipes[it.id].lines if batches else ():
            short[ln.item_id] = short.get(ln.item_id, 0) + ln.qty_micro * batches
    names = {i.id: i for i in s.scalars(select(Item).where(Item.tenant_id == tenant_id, Item.id.in_(short)))}
    return {"warehouse_id": wh.id, "day": day, "make": rows, "unknown": unknown, "short": sorted((
        {"item_id": i, "name": names[i].name, "uom": names[i].uom, "need_micro": q, "have_micro": have.get(i, 0),
         "short_micro": q - max(have.get(i, 0), 0), "made_here": i in made}
        for i, q in short.items() if q > max(have.get(i, 0), 0)), key=lambda x: (x["name"].lower(), x["item_id"]))}


def _usual(item: int, day: date, open_days: list[date], used: dict, began: dict) -> dict | None:
    """The average use of one good on such a day. A day before the good existed here is no evidence of a small use."""
    since = began.get(item)
    if since is None:
        return None
    same = [day - timedelta(days=7 * n) for n in range(WEEKS, 0, -1)]
    was_open = [d for d in same if d in open_days]
    if not was_open and sum(d >= began[None] for d in same if began[None]) >= ENOUGH:
        return {"qty_micro": 0, "basis": "closed", "days": []}              # the place does not work on this weekday
    days, basis = [d for d in was_open if d >= since], "weekday"
    if len(days) < ENOUGH:
        days, basis = [d for d in open_days if d >= since][-RECENT:], "recent"
    if len(days) < ENOUGH:
        return None
    took = [used.get((item, d), 0) for d in days]
    return {"qty_micro": -(-sum(took) // len(took)), "basis": basis,
            "days": [{"date": d, "qty_micro": q} for d, q in zip(days, took)]}


def _over(s: Session, tenant_id: str, wh: Warehouse, today: date) -> bool:
    """Sold today and every drawer of the place is closed: today takes nothing more."""
    if s.scalar(select(StockMovement.id).where(StockMovement.tenant_id == tenant_id, StockMovement.warehouse_id == wh.id,
                                               StockMovement.kind == "sale_consumption", StockMovement.business_date == today).limit(1)) is None:
        return False
    return s.scalar(select(DrawerSession.id).join(Register, Register.id == DrawerSession.register_id).where(
        DrawerSession.tenant_id == tenant_id, Register.location_id == wh.location_id, DrawerSession.status == "open").limit(1)) is None
