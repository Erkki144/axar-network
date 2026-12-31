"""Bills that are open now: what each table still owes (owner 30.12: „kas avatud arved on ka olemas?“).

Read only. The sums are the bill's own (``payments.bill_state``), so this list and the bill never tell two amounts.
A bill opened for a table where nothing was ordered or paid yet owes nothing and is not listed.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import auth, orders, payments, services
from .models import DiningTable, Location, Order, Product


def rows(s: Session, tenant_id: str, now: datetime, settings, places: set[int] | None) -> list[dict]:
    """Oldest first. A bill whose price cannot be worked out is shown without a sum: it must not hide the others."""
    q = (select(Order).where(Order.tenant_id == tenant_id, Order.status.in_(orders.LIVE))
         .order_by(Order.created_at, Order.id))
    if places is not None:
        q = q.where(Order.location_id.in_(places))
    live = list(s.scalars(q))
    states = orders.floor_states(s, tenant_id, live)
    names = dict(s.execute(select(Product.id, Product.name).where(
        Product.tenant_id == tenant_id, Product.id.in_({ln.product_id for o in live for ln in o.lines}))).all())
    people = dict(s.execute(select(auth.Staff.id, auth.Staff.display_name).where(auth.Staff.tenant_id == tenant_id)).all())
    where = dict(s.execute(select(Location.id, Location.name).where(Location.tenant_id == tenant_id)).all())
    today = services.business_date_for(now, settings)
    out = []
    for o in live:
        try:
            st = payments.bill_state(s, tenant_id, o, now, settings)
        except services.DomainError:
            st = None
        if not o.lines and st is not None and not st.payments:
            continue
        table: DiningTable = o.table
        opened = services.business_date_for(o.created_at, settings)
        out.append({
            "order_id": o.id, "table_id": table.id, "table": table.name, "counter": table.kind != "table",
            "guest_bill": o.part_of is not None, "guests": o.guests, "location_id": o.location_id, "place": where.get(o.location_id),
            "opened_at": o.created_at.isoformat(), "opened_by": people.get(o.opened_by), "business_date": opened.isoformat(),
            "old": opened < today, "state": states[o.id]["state"], "item_count": sum(ln.quantity for ln in o.lines),
            "lines": [{"name": names.get(ln.product_id), "quantity": ln.quantity} for ln in o.lines],
            "total_cents": st.total if st else None, "paid_cents": st.captured if st else None,
            "waiting_cents": st.pending_transfer + st.reserved if st else None, "remaining_cents": st.remaining if st else None})
    return out


def out(rows_: list[dict]) -> dict:
    """The list with its sum; the sum says how many bills it does not know."""
    known = [r["remaining_cents"] for r in rows_ if r["remaining_cents"] is not None]
    return {"bills": rows_, "count": len(rows_), "remaining_cents": sum(known), "unknown": len(rows_) - len(known),
            "old": sum(r["old"] for r in rows_)}
