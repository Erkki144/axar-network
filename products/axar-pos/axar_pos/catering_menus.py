"""Named catering menus ("Kohvipaus", "Rootsi laud"): what is offered, by course. No price list, no stock, no money.

A menu belongs to one place or, saved by somebody who answers for the whole company, to all of them.
Every change is a new revision; an event keeps its own copy of the lines, so a changed menu never
changes an offer already made.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Annotated
from uuid import uuid4

from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import catering_preview, services
from .catering_drafts import canonical, digest
from .models import CateringMenuRevision, Location, Product


class MenuIn(catering_preview.Strict):
    menu_id: Annotated[str, Field(min_length=36, max_length=36)] | None = None
    expected_revision: Annotated[int, Field(strict=True, ge=0, le=2**31 - 2)]
    request_key: Annotated[str, Field(min_length=8, max_length=64, pattern=r"^[a-zA-Z0-9-]+$")]
    location_id: catering_preview.Id | None = None
    name: Annotated[str, Field(min_length=1, max_length=120, pattern=r"^[^\x00-\x1f\x7f]*\S[^\x00-\x1f\x7f]*$")]
    active: bool = True
    lines: Annotated[list[catering_preview.MenuLine], Field(min_length=1, max_length=100)]


def _newest(tenant_id: str):
    R = CateringMenuRevision
    top = select(R.menu_id, func.max(R.revision).label("revision")).where(
        R.tenant_id == tenant_id).group_by(R.menu_id).subquery()
    return select(R).join(top, (top.c.menu_id == R.menu_id) & (top.c.revision == R.revision)).where(
        R.tenant_id == tenant_id)


def _shown(s: Session, who, rows) -> list[dict]:
    lines = {r.id: json.loads(r.lines_json) for r in rows}
    wanted = {ln["product_id"] for found in lines.values() for ln in found}
    products = {p.id: p for p in s.scalars(select(Product).where(
        Product.tenant_id == who.tenant_id, Product.id.in_(wanted)))}
    places = dict(s.execute(select(Location.id, Location.name).where(Location.tenant_id == who.tenant_id)).all())
    whole = who.visible_locations() is None
    return [{"menu_id": r.menu_id, "revision": r.revision, "name": r.name, "active": r.active,
             "location_id": r.location_id, "location_name": places.get(r.location_id),
             "may_change": whole or r.location_id is not None,
             "created_at": r.created_at.isoformat(),
             "lines": [{**ln, "name": products[ln["product_id"]].name, "sold": products[ln["product_id"]].active}
                       for ln in lines[r.id]]} for r in rows]


def _sees(who, location_id: int | None) -> bool:
    visible = who.visible_locations()
    return location_id is None or visible is None or location_id in visible


def listing(s: Session, who) -> list[dict]:
    rows = [r for r in s.scalars(_newest(who.tenant_id)) if r.active and _sees(who, r.location_id)]
    return _shown(s, who, sorted(rows, key=lambda r: (r.name.casefold(), r.menu_id)))


def _replay(s: Session, who, body: MenuIn, request_hash: str) -> dict | None:
    row = s.scalar(select(CateringMenuRevision).where(CateringMenuRevision.tenant_id == who.tenant_id,
                                                      CateringMenuRevision.request_key == body.request_key))
    if row is None:
        return None
    if not _sees(who, row.location_id) or row.request_hash != request_hash or row.created_by != who.staff_id:
        raise services.Conflict("catering menu request key already used")
    return _shown(s, who, [row])[0]


def save(s: Session, who, body: MenuIn, now: datetime) -> tuple[dict, bool]:
    name = body.name.strip()
    if body.location_id is None:
        if who.visible_locations() is not None:
            raise services.Forbidden("a menu for the whole company is saved by the owner or a tenant-wide manager")
    elif not _sees(who, body.location_id):
        raise services.Forbidden("save the menu in your own location")
    elif s.scalar(select(Location.id).where(Location.tenant_id == who.tenant_id, Location.id == body.location_id)) is None:
        raise services.NotFound("location not found")
    request_hash = digest({**body.model_dump(mode="json", exclude={"request_key"}), "name": name})
    old = _replay(s, who, body, request_hash)
    if old is not None:
        return old, False
    newest = list(s.scalars(_newest(who.tenant_id)))
    current = next((r for r in newest if r.menu_id == body.menu_id), None) if body.menu_id else None
    if body.menu_id:
        if current is None or not _sees(who, current.location_id):
            raise services.NotFound("catering menu not found")
        if current.location_id != body.location_id:
            raise services.Conflict("the place of a saved menu cannot be changed; save it under a new name")
        if current.revision != body.expected_revision:
            raise services.Conflict("catering menu changed; refresh")
    elif body.expected_revision != 0:
        raise services.Conflict("catering menu changed; refresh")
    if body.active and any(r.active and r.menu_id != body.menu_id and r.location_id == body.location_id
                           and r.name.casefold() == name.casefold() for r in newest):
        raise services.Conflict("a catering menu with this name already exists")
    ids = {ln.product_id for ln in body.lines}
    if set(s.scalars(select(Product.id).where(Product.tenant_id == who.tenant_id, Product.id.in_(ids)))) != ids:
        raise services.NotFound("product not found")
    row = CateringMenuRevision(
        id=str(uuid4()), tenant_id=who.tenant_id, menu_id=body.menu_id or str(uuid4()), location_id=body.location_id,
        revision=current.revision + 1 if current else 1, name=name, active=body.active,
        lines_json=canonical([ln.model_dump(mode="json") for ln in body.lines]),
        request_key=body.request_key, request_hash=request_hash, created_by=who.staff_id, created_at=now)
    try:
        s.add(row)
        s.flush()
    except IntegrityError:                      # the same press twice, or two people at once
        s.rollback()
        old = _replay(s, who, body, request_hash)
        if old is not None:
            return old, False
        raise services.Conflict("catering menu changed; refresh") from None
    return _shown(s, who, [row])[0], True
