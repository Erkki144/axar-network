"""Buildings (#32): which places of a company stand under one roof, and the scope of a report over one of them.

A place is in at most one building, so its sales are in a building's sum once. The link is the present one, without
dates: a place moved to another building takes its earlier sales along in the building's sums. Every move is audited.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import services
from .models import Building, Location


def _clean(name: str) -> tuple[str, str]:
    name = " ".join(name.split())
    return name, name.casefold()


def named(s: Session, tenant_id: str, name: str) -> Building:
    """The building of this name (letter case does not matter), made when there is none yet."""
    name, key = _clean(name)
    find = select(Building).where(Building.tenant_id == tenant_id, Building.name_key == key)
    found = s.scalar(find)
    if found is None:
        found = Building(tenant_id=tenant_id, name=name, name_key=key)
        try:
            with s.begin_nested():
                s.add(found)
        except IntegrityError:              # somebody made the same one at this very moment
            found = s.scalars(find).one()
    return found


def rename(s: Session, tenant_id: str, building_id: int, name: str) -> tuple[Building, str]:
    b = s.scalar(select(Building).where(Building.id == building_id, Building.tenant_id == tenant_id).with_for_update())
    if b is None:
        raise services.NotFound("building not found")
    before = b.name
    b.name, b.name_key = _clean(name)
    try:
        s.flush()
    except IntegrityError:
        s.rollback()
        raise services.Conflict("a building with this name already exists") from None
    return b, before


def listed(s: Session, tenant_id: str, visible: frozenset[int | None] | None) -> list[dict]:
    """Buildings that have a place. A manager gets only those whose every place is theirs: a part is not the building."""
    places: dict[int, list[int]] = {}
    for place, building in s.execute(select(Location.id, Location.building_id).where(
            Location.tenant_id == tenant_id, Location.building_id.is_not(None)).order_by(Location.code)):
        places.setdefault(building, []).append(place)
    return [{"id": b.id, "name": b.name, "location_ids": places[b.id]}
            for b in s.scalars(select(Building).where(Building.tenant_id == tenant_id, Building.id.in_(places))
                               .order_by(Building.name_key))
            if visible is None or visible.issuperset(places[b.id])]


def places_of(s: Session, tenant_id: str, building_id: int, scope: set[int] | None) -> set[int]:
    """The places of a building for a report. Never silently fewer than all of them."""
    if s.scalar(select(Building.id).where(Building.id == building_id, Building.tenant_id == tenant_id)) is None:
        raise services.NotFound("building not found")
    found = set(s.scalars(select(Location.id).where(Location.tenant_id == tenant_id, Location.building_id == building_id)))
    if scope is not None and not (found and found <= scope):
        raise services.Forbidden("managers may view only their own locations")
    return found
