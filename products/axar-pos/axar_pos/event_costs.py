"""What an event really cost beside work and goods: rent, transport, packaging and the like, each with its source (#415 W2).

Append-only: a mistake is taken back by a row of its own, with a reason, and both stay to be read. Nothing is posted, bought or
paid here; the place's own accounts do not change. Work comes only from approved working time and is refused here. A cost that
nobody wrote is unknown; a cost that a person says there was not is written as nothing.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import catering_drafts, inventory, people_admin as pa, services
from .models import CateringCostEntry as Entry, CateringDraft, Location, Staff

KINDS = ("transport", "rental", "packaging", "other", "overhead")


class CostIn(pa.Input):
    kind: Literal["transport", "rental", "packaging", "other", "overhead"]
    amount_cents: Annotated[int, Field(strict=True, ge=0, le=100_000_000)]          # without VAT, as the plan
    cost_date: date
    source: Annotated[str, Field(min_length=1, max_length=200)]                     # whose invoice, or why there was no cost
    twice: Annotated[bool, Field(strict=True)] = False                              # "yes, the same cost once more"


class VoidIn(pa.Input):
    reason: Annotated[str, Field(min_length=1, max_length=200)]


def _text(value: str) -> str:
    value = " ".join(value.split())
    if not value:
        raise inventory.InvalidInventory("event cost needs words")
    return value


def _replay(s: Session, who, body, draft_id: str) -> Entry | None:
    old = s.scalar(select(Entry).where(Entry.tenant_id == who.tenant_id, Entry.request_key == body.request_key))
    if old is not None and (old.request_hash, old.draft_id, old.created_by) != (pa._hash(body), draft_id, who.staff_id):
        raise services.Conflict("event cost request key already used")
    return old


def _rows(s: Session, tenant: str, draft_id: str) -> list[Entry]:
    return list(s.scalars(select(Entry).where(Entry.tenant_id == tenant, Entry.draft_id == draft_id)
                          .order_by(Entry.cost_date, Entry.created_at, Entry.id)))


def _one_at_a_time(s: Session, tenant: str, location_id: int) -> None:
    """Two people writing for one place wait for each other; the same row that saving an event waits on."""
    s.scalar(select(Location.id).where(Location.tenant_id == tenant, Location.id == location_id).with_for_update())


def add(s: Session, who, draft_id: str, body: CostIn, now: datetime, today: date) -> bool:
    """Whether a new row was written; the same request again writes nothing."""
    pa.storable(body)
    event = catering_drafts.draft(s, who, draft_id)
    if _replay(s, who, body, draft_id):
        return False
    source = _text(body.source)
    if body.cost_date > today:
        raise inventory.InvalidInventory("event cost is dated in the future")
    _one_at_a_time(s, who.tenant_id, event.location_id)
    if _replay(s, who, body, draft_id):
        return False
    rows = _rows(s, who.tenant_id, draft_id)
    gone = {r.reverses_id for r in rows if r.reverses_id}
    live = [r for r in rows if not r.reverses_id and r.id not in gone and r.kind == body.kind]
    if not body.twice and any((r.amount_cents, r.source.casefold()) == (body.amount_cents, source.casefold()) for r in live):
        raise services.Conflict("same event cost is already written")
    if body.amount_cents == 0 and any(r.amount_cents for r in live) or body.amount_cents and any(r.amount_cents == 0 for r in live):
        raise services.Conflict("event cost is written both as nothing and as a sum")
    s.add(Entry(id=str(uuid4()), tenant_id=who.tenant_id, draft_id=draft_id, kind=body.kind, amount_cents=body.amount_cents,
                cost_date=body.cost_date, source=source, reverses_id=None, request_key=body.request_key,
                request_hash=pa._hash(body), created_by=who.staff_id, created_at=now))
    s.flush()
    return True


def event_of(s: Session, who, entry_id: str) -> tuple[Entry, CateringDraft]:
    row = s.scalar(select(Entry).where(Entry.tenant_id == who.tenant_id, Entry.id == entry_id))
    if row is None:
        raise services.NotFound("event cost not found")
    return row, catering_drafts.draft(s, who, row.draft_id)


def void(s: Session, who, entry_id: str, body: VoidIn, now: datetime, today: date) -> tuple[str, bool]:
    pa.storable(body)
    row, event = event_of(s, who, entry_id)
    if (old := _replay(s, who, body, row.draft_id)) is not None:
        if old.reverses_id != row.id:
            raise services.Conflict("event cost request key already used")
        return row.draft_id, False
    reason = _text(body.reason)
    _one_at_a_time(s, who.tenant_id, event.location_id)
    if _replay(s, who, body, row.draft_id):
        return row.draft_id, False
    if row.reverses_id or any(r.reverses_id == row.id for r in _rows(s, who.tenant_id, row.draft_id)):
        raise services.Conflict("event cost is already taken back")
    s.add(Entry(id=str(uuid4()), tenant_id=who.tenant_id, draft_id=row.draft_id, kind=row.kind, amount_cents=-row.amount_cents,
                cost_date=today, source=reason, reverses_id=row.id, request_key=body.request_key,
                request_hash=pa._hash(body), created_by=who.staff_id, created_at=now))
    s.flush()
    return row.draft_id, True


def of_event(s: Session, tenant: str, draft_id: str) -> dict:
    """The sum of each kind that somebody wrote (a kind without a row is not here) and every row, the ones taken back too."""
    rows = _rows(s, tenant, draft_id)
    names = dict(s.execute(select(Staff.id, Staff.display_name).where(Staff.tenant_id == tenant, Staff.id.in_({r.created_by for r in rows}))).all())
    back = {r.reverses_id: r for r in rows if r.reverses_id}
    sums: dict[str, int] = {}
    for r in rows:
        if not r.reverses_id and r.id not in back:
            sums[r.kind] = sums.get(r.kind, 0) + r.amount_cents
    return {"sums": sums, "rows": [
        {"entry_id": r.id, "kind": r.kind, "amount_cents": r.amount_cents, "cost_date": r.cost_date.isoformat(), "source": r.source,
         "by": names.get(r.created_by), "at": r.created_at.isoformat(),
         "taken_back": None if (b := back.get(r.id)) is None else {"reason": b.source, "by": names.get(b.created_by), "at": b.created_at.isoformat()}}
        for r in rows if not r.reverses_id]}
