"""Combos (owner 30.12, docs/KOMPLEKTID_K6.md): several products sold together at one approved price.

Every part is an ordinary line of the bill at its own approved price. What the combo is cheaper by is a reduction in
cents on those lines, fixed when the combo is put on the bill: stock, VAT, kitchen, refunds and reports work with the
lines as always. ``combo_no`` tells the lines of one combo on one bill; a line whose combo was ended keeps the number
and has nothing taken off."""

from __future__ import annotations

import dataclasses
import json
import uuid
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import events
from .models import Combo, ComboVersion, Location, Product
from .services import Conflict, DomainError, Forbidden, NotFound

EVERY_DAY = 127                  # bit 0 = Monday
MAX_PARTS, MAX_CHOICES = 6, 60


class ComboRefused(DomainError):
    status_code = 422
    code = "combo_refused"


class ComboChanged(Conflict):
    code = "combo_changed"


@dataclasses.dataclass(frozen=True)
class Part:
    """What a line says of its combo. ``off_cents`` (each unit) None = not worked out yet: only ``combo_id`` is known."""
    no: int
    combo_id: int | None = None
    version_id: str | None = None
    name: str | None = None
    off_cents: int | None = None


def of_line(ln) -> Part | None:
    """A bill's or a sale's line: its combo, while it has one."""
    return Part(ln.combo_no, None, ln.combo_version_id, ln.combo_name, ln.combo_off_cents) if ln.combo_version_id else None


def on_line(part: Part | None) -> dict:
    """The columns of a bill's or a sale's line."""
    return {"combo_no": part and part.no, "combo_version_id": part and part.version_id,
            "combo_name": part and part.name, "combo_off_cents": part and part.off_cents}


def split(units: list[int], price: int) -> list[int]:
    """What each part gives up of its own price so that together they cost ``price``: by their prices, the leftover
    cents to the largest remainders, the first one when they are equal."""
    whole = sum(units)
    off = whole - price
    if off < 0 or price < 1:
        raise ComboRefused("the combo costs more than its parts")
    if not whole:
        return [0] * len(units)
    out = [off * u // whole for u in units]
    for i in sorted(range(len(units)), key=lambda i: (-(off * units[i] % whole), i))[:off - sum(out)]:
        out[i] += 1
    return out


def parts_of(v: ComboVersion) -> list[dict]:
    return json.loads(v.parts)


def _current(s: Session, tenant_id: str, combo_ids=None) -> dict[int, ComboVersion]:
    """The approved words of each combo, the last ones."""
    q = select(ComboVersion).where(ComboVersion.tenant_id == tenant_id, ComboVersion.status == "approved")
    if combo_ids is not None:
        q = q.where(ComboVersion.combo_id.in_(combo_ids))
    return {v.combo_id: v for v in s.scalars(q.order_by(ComboVersion.turn))}


def shares(lines: list[tuple[int, int]], price: int) -> list[int]:
    """``split`` for lines of (product, unit price) in any order: a bill, a receipt and a repeat list them differently,
    and the leftover cent may not depend on that."""
    order = sorted(range(len(lines)), key=lambda i: (lines[i], i))
    out = [0] * len(lines)
    for i, off in zip(order, split([lines[i][1] for i in order], price)):
        out[i] = off
    return out


def fits(v: ComboVersion, product_ids: list[int]) -> bool:
    """One product for each part, whatever the order they are named in."""
    def seat(parts: list[set], left: list[int]) -> bool:
        return not parts or any(pid in parts[0] and seat(parts[1:], left[:i] + left[i + 1:]) for i, pid in enumerate(left)
                                if pid not in left[:i])
    parts = sorted((set(p["products"]) for p in parts_of(v)), key=len)
    return len(parts) == len(product_ids) and seat(parts, list(product_ids))


def ids_of(s: Session, tenant_id: str, version_ids: set[str]) -> dict[str, int]:
    return dict(s.execute(select(ComboVersion.id, ComboVersion.combo_id).where(
        ComboVersion.tenant_id == tenant_id, ComboVersion.id.in_(version_ids))).all()) if version_ids else {}


def groups_in(parts: list[Part | None]) -> dict[int, list[int]]:
    """{combo_no: the places of its lines}."""
    out: dict[int, list[int]] = {}
    for i, part in enumerate(parts):
        if part is not None:
            out.setdefault(part.no, []).append(i)
    return out


def work_out(s: Session, tenant_id: str, rows: list[tuple[Part | None, int, int, int]], *, location_id: int | None,
             day: date) -> list[Part | None]:
    """``rows``: (part, product_id, unit price, quantity) in the order of the lines. A part that names only its combo
    gets the approved combo of now with its cents; one that has them keeps them (F62). Lines of one combo go together."""
    from .discounts import Limits

    out = [r[0] for r in rows]
    limits = None
    for no, at in groups_in(out).items():
        mine = [rows[i] for i in at]
        if len({r[3] for r in mine}) != 1:
            raise ComboRefused("the lines of a combo go together: the same quantity on each")
        if all(r[0].off_cents is not None for r in mine):
            continue
        ids = {r[0].combo_id for r in mine}
        if len(ids) != 1 or any(r[0].off_cents is not None for r in mine):
            raise ComboRefused("two combos under one number")
        combo_id = ids.pop()
        c = s.scalar(select(Combo).where(Combo.tenant_id == tenant_id, Combo.id == combo_id))
        v = _current(s, tenant_id, [combo_id]).get(combo_id) if c is not None else None
        if v is None or not c.active or c.location_id not in (None, location_id) or not v.days >> day.weekday() & 1:
            raise ComboChanged("this combo is not sold here now")
        if not fits(v, [r[1] for r in mine]):
            raise ComboChanged(f"the combo {v.name} has changed: choose its parts again")
        limits = limits or Limits(s, tenant_id)
        if any(limits.of_id(r[1]) == 0 for r in mine):
            raise ComboRefused("a product that takes no discount is not sold in a combo")
        for i, off in zip(at, shares([(r[1], r[2]) for r in mine], v.price_cents)):
            out[i] = Part(no, combo_id, v.id, v.name, off)
    return out


def proved(s: Session, tenant_id: str, lines) -> bool:
    """Do the cents on a sale's lines follow from the approved combo and the prices of the lines?"""
    parts = [of_line(ln) for ln in lines]
    for at in groups_in(parts).values():
        mine = [lines[i] for i in at]
        v = s.scalar(select(ComboVersion).where(ComboVersion.tenant_id == tenant_id, ComboVersion.id == mine[0].combo_version_id))
        if (v is None or v.status != "approved" or len({(ln.combo_version_id, ln.quantity) for ln in mine}) != 1
                or not fits(v, [ln.product_id for ln in mine]) or sum(ln.unit_price_cents for ln in mine) < v.price_cents
                or sorted((ln.product_id, ln.unit_price_cents, ln.combo_off_cents) for ln in mine)
                != sorted((ln.product_id, ln.unit_price_cents, off) for ln, off in zip(mine, shares(
                    [(ln.product_id, ln.unit_price_cents) for ln in mine], v.price_cents)))):
            return False
    return True


def was_sold(s: Session, tenant_id: str, version_id: str, location_id: int, at: datetime, day: date, hours: int) -> ComboVersion | None:
    """CENTRAL: the combo as a till without a connection sold it at ``at``: approved by then, meant for this place and
    day, and not replaced longer ago than a till may be alone."""
    v = s.scalar(select(ComboVersion).where(ComboVersion.tenant_id == tenant_id, ComboVersion.id == version_id))
    if v is None or v.status != "approved" or v.decided_at > at or not v.days >> day.weekday() & 1:
        return None
    if s.get(Combo, v.combo_id).location_id not in (None, location_id):
        return None
    gone = s.scalar(select(ComboVersion.decided_at).where(
        ComboVersion.tenant_id == tenant_id, ComboVersion.combo_id == v.combo_id, ComboVersion.status == "approved",
        ComboVersion.turn > v.turn).order_by(ComboVersion.turn).limit(1))
    return None if gone is not None and at - gone > timedelta(hours=hours) else v


# ------------------------------------------------------------------ the till


def at_till(s: Session, tenant_id: str, location_id: int | None, now: datetime, day: date) -> list[dict]:
    """What a till of this place sells today. A choice without a price here or without discounts is left out; a combo
    is ``offered`` while each part has a choice and even the cheapest ones cost no less than the combo."""
    from . import catalog
    from .discounts import Limits

    rows = [(c, v) for c, v in _rows(s, tenant_id, location_id=location_id) if v.days >> day.weekday() & 1 and c.active]
    wanted = {pid for _c, v in rows for part in parts_of(v) for pid in part["products"]}
    limits, prices = Limits(s, tenant_id) if rows else None, {}
    for p in s.scalars(select(Product).where(Product.tenant_id == tenant_id, Product.id.in_(wanted), Product.active.is_(True),
                                             Product.hidden_at_till.is_(False))) if wanted else ():
        cents = catalog.resolve(s, tenant_id, p, location_id, now)[0]
        if cents is not None and limits.of(p) > 0:
            prices[p.id] = cents
    out = []
    for c, v in rows:
        parts = [{"name": part["name"], "products": [pid for pid in part["products"] if pid in prices]} for part in parts_of(v)]
        least = sum(min((prices[pid] for pid in part["products"]), default=0) for part in parts)
        out.append({"id": c.id, "name": v.name, "price_cents": v.price_cents, "parts": parts,
                    "offered": all(part["products"] for part in parts) and least >= v.price_cents})
    return out


def _rows(s: Session, tenant_id: str, *, location_id: int | None = None) -> list[tuple[Combo, ComboVersion]]:
    q = select(Combo).where(Combo.tenant_id == tenant_id)
    if location_id is not None:
        q = q.where(Combo.location_id.is_(None) | (Combo.location_id == location_id))
    now = _current(s, tenant_id)
    return sorted(((c, now[c.id]) for c in s.scalars(q) if c.id in now), key=lambda x: (x[1].name.lower(), x[0].id))


# ------------------------------------------------------------------ OFFICE


def _version_out(v: ComboVersion | None) -> dict | None:
    return v and {"id": v.id, "name": v.name, "price_cents": v.price_cents, "parts": parts_of(v), "days": v.days, "status": v.status,
                  "created_by": v.created_by, "created_at": v.created_at.isoformat(), "decided_by": v.decided_by}


def listed(s: Session, tenant_id: str, *, viewer: str | None, places: frozenset | None) -> list[dict]:
    """Every combo this person may see: what is sold now and what waits for the second person. ``own``: the viewer
    proposed it and may not approve it."""
    from .models import Staff

    people = dict(s.execute(select(Staff.id, Staff.display_name).where(Staff.tenant_id == tenant_id)).all())
    now = _current(s, tenant_id)
    waits = {v.combo_id: v for v in s.scalars(select(ComboVersion).where(
        ComboVersion.tenant_id == tenant_id, ComboVersion.status == "draft"))}
    out = []
    for c in s.scalars(select(Combo).where(Combo.tenant_id == tenant_id).order_by(Combo.id)):
        if places is not None and c.location_id is not None and c.location_id not in places:
            continue
        if c.id not in now and c.id not in waits:                # its only proposal was turned down
            continue
        w = waits.get(c.id)
        out.append({"id": c.id, "location_id": c.location_id, "active": c.active, "now": _version_out(now.get(c.id)),
                    "waits": w and {**_version_out(w), "own": w.created_by == viewer, "by": people.get(w.created_by, w.created_by)}})
    return sorted(out, key=lambda x: ((x["now"] or x["waits"])["name"].lower(), x["id"]))


def _combo(s: Session, tenant_id: str, combo_id: int, places: frozenset | None) -> Combo:
    c = s.scalar(select(Combo).where(Combo.tenant_id == tenant_id, Combo.id == combo_id).execution_options(populate_existing=True))
    if c is None or (places is not None and c.location_id is not None and c.location_id not in places):
        raise NotFound("combo not found")
    if places is not None and c.location_id is None:
        raise Forbidden("a combo of every place is changed by the whole company's manager")
    return c


def _bases(s: Session, tenant_id: str) -> set[int]:
    """Products sold only by their variants: „Latte“ asks which milk."""
    return set(s.scalars(select(Product.variant_of_id).where(Product.tenant_id == tenant_id, Product.active.is_(True),
                                                             Product.variant_of_id.is_not(None))))


def for_form(s: Session, tenant_id: str, *, now: datetime, places: frozenset | None) -> dict:
    """What the office form offers: the goods that ``_checked`` lets into a combo, at their usual price, and the places;
    ``yours``: this person sets the combos of it."""
    from . import catalog
    from .discounts import Limits

    limits, bases, prices = Limits(s, tenant_id), _bases(s, tenant_id), catalog.current_prices(s, tenant_id, now)
    goods = s.scalars(select(Product).where(Product.tenant_id == tenant_id, Product.active.is_(True),
                                            Product.kind.not_in(("open_price", "extra"))).order_by(Product.name, Product.id))
    return {"goods": [{"id": p.id, "name": p.name, "price_cents": prices.get(p.id)} for p in goods if p.id not in bases and limits.of(p) > 0],
            "places": [{"id": i, "name": n, "yours": places is None or i in places} for i, n in s.execute(
                select(Location.id, Location.name).where(Location.tenant_id == tenant_id).order_by(Location.name))]}


def _checked(s: Session, tenant_id: str, parts: list[dict], price_cents: int, location_id: int | None, now: datetime) -> list[dict]:
    """The parts as they are kept, or why they can not be: known goods at a price of their own, which take a discount,
    and in every place of the combo no choice of them cheaper than the combo."""
    from . import catalog
    from .discounts import Limits

    if not 2 <= len(parts) <= MAX_PARTS:
        raise ComboRefused(f"a combo has 2 to {MAX_PARTS} parts")
    out = [{"name": " ".join((p.get("name") or "").split())[:40], "products": list(dict.fromkeys(p["products"]))} for p in parts]
    if any(not 1 <= len(p["products"]) <= MAX_CHOICES for p in out):
        raise ComboRefused("each part needs a product")
    wanted = {pid for p in out for pid in p["products"]}
    goods = {p.id: p for p in s.scalars(select(Product).where(Product.tenant_id == tenant_id, Product.id.in_(wanted)))}
    if len(goods) != len(wanted):
        raise NotFound("product not found")
    limits, bases = Limits(s, tenant_id), _bases(s, tenant_id)
    for p in goods.values():
        if not p.active:
            raise ComboRefused(f"{p.name}: not on sale")
        if p.kind in ("open_price", "extra"):
            raise ComboRefused(f"{p.name}: has no price of its own")
        if p.id in bases:
            raise ComboRefused(f"{p.name}: choose one of its variants")
        if limits.of(p) == 0:
            raise ComboRefused(f"{p.name}: takes no discount")
    places = list(s.scalars(select(Location).where(Location.tenant_id == tenant_id,
                                                   *([Location.id == location_id] if location_id else []))))
    if location_id and not places:
        raise NotFound("location not found")
    for loc in places:
        cents = {pid: catalog.resolve(s, tenant_id, p, loc.id, now)[0] for pid, p in goods.items()}
        choices = [[cents[pid] for pid in p["products"] if cents[pid] is not None] for p in out]
        if not all(choices):
            if location_id:
                raise ComboRefused(f"{loc.name}: a part of the combo is not sold there")
            continue
        if sum(map(min, choices)) < price_cents:
            raise ComboRefused(f"{loc.name}: the parts cost less than the combo")
    return out


def propose(s: Session, tenant_id: str, *, actor: str, now: datetime, name: str, price_cents: int, parts: list[dict],
            days: int = EVERY_DAY, location_id: int | None = None, combo_id: int | None = None,
            places: frozenset | None = None) -> ComboVersion:
    """A new combo, or new words for one. Nothing changes at a till before a second person approves it. The person's
    own waiting proposal is replaced; somebody else's is decided first."""
    from .catalog import _turn

    name = " ".join(name.split())
    if not name:
        raise ComboRefused("the combo needs a name")
    if places is not None and combo_id is None and location_id not in places:
        raise Forbidden("the manager of a place sets the combos of the own place")
    _turn(s, tenant_id, "combos")
    c = _combo(s, tenant_id, combo_id, places) if combo_id is not None else None
    place = c.location_id if c else location_id
    kept = _checked(s, tenant_id, parts, price_cents, place, now)
    for other in s.scalars(select(ComboVersion).where(ComboVersion.tenant_id == tenant_id, ComboVersion.combo_id != (combo_id or 0),
                                                      ComboVersion.status.in_(("draft", "approved")))):
        o = s.get(Combo, other.combo_id)
        if other.name.lower() == name.lower() and o.active and (o.location_id is None or place is None or o.location_id == place):
            raise Conflict(f"there is already a combo {name}")
    if c is None:
        c = Combo(tenant_id=tenant_id, location_id=location_id, active=True)
        s.add(c)
        s.flush()
    for w in s.scalars(select(ComboVersion).where(ComboVersion.tenant_id == tenant_id, ComboVersion.combo_id == c.id,
                                                  ComboVersion.status == "draft")):
        if w.created_by != actor:
            raise Conflict("somebody else's proposal for this combo waits: decide it first")
        w.status, w.decided_by, w.decided_at = "withdrawn", actor, now
    v = ComboVersion(id=str(uuid.uuid4()), tenant_id=tenant_id, combo_id=c.id, name=name, price_cents=price_cents,
                     parts=json.dumps(kept, ensure_ascii=False), days=days, status="draft", created_by=actor, created_at=now)
    s.add(v)
    s.flush()
    return v


def decide(s: Session, tenant_id: str, version_id: str, *, actor: str, now: datetime, approve: bool, places: frozenset | None = None) -> ComboVersion:
    """Four eyes, as with a price. Turning down one's own proposal takes it back."""
    from .catalog import FourEyes, _turn

    _turn(s, tenant_id, "combos")
    v = s.scalar(select(ComboVersion).where(ComboVersion.tenant_id == tenant_id, ComboVersion.id == version_id)
                 .execution_options(populate_existing=True))
    if v is None:
        raise NotFound("combo proposal not found")
    c = _combo(s, tenant_id, v.combo_id, places)
    if v.status != "draft":
        raise Conflict("this proposal is already decided")
    own = v.created_by == actor
    if approve:
        if own:
            raise FourEyes("four eyes: the person who proposed a combo cannot approve it")
        _checked(s, tenant_id, parts_of(v), v.price_cents, c.location_id, now)       # prices may have moved meanwhile
    v.status = "approved" if approve else "withdrawn" if own else "rejected"
    v.decided_by, v.decided_at = actor, now
    if approve:
        v.turn = 1 + (s.scalar(select(func.max(ComboVersion.turn)).where(ComboVersion.combo_id == c.id)) or 0)
    s.flush()
    if approve:
        _changed(s, tenant_id, c, now)
    return v


def set_active(s: Session, tenant_id: str, combo_id: int, active: bool, *, now: datetime, places: frozenset | None = None) -> Combo:
    c = _combo(s, tenant_id, combo_id, places)
    if c.active != active:
        c.active = active
        s.flush()
        _changed(s, tenant_id, c, now)
    return c


def _changed(s: Session, tenant_id: str, c: Combo, now: datetime) -> None:
    events.emit(s, tenant_id=tenant_id, type="catalog.combo.changed", aggregate_type="combo", aggregate_id=str(c.id),
                aggregate_version=1, now=now, payload={"combo_id": c.id, "active": c.active})


# ------------------------------------------------------- a till with its own database

_FIELDS = ("name", "price_cents", "days", "turn", "status", "created_by", "decided_by")


def for_edge(s: Session, tenant_id: str, location_id: int) -> list[dict]:
    """CENTRAL: the approved combos of this place, beside the goods as the discounts are."""
    return [{"id": c.id, "location_id": c.location_id, "active": c.active, "version": {
        "id": v.id, "parts": parts_of(v), "created_at": v.created_at.isoformat(), "decided_at": v.decided_at.isoformat(),
        **{f: getattr(v, f) for f in _FIELDS}}} for c, v in sorted(_rows(s, tenant_id, location_id=location_id), key=lambda x: x[0].id)]


def take_from_centre(s: Session, tenant_id: str, goods: dict) -> int:
    """EDGE: the centre's combos in place of what was here. Old words stay: an open bill may name them."""
    if "combos" not in goods:
        return 0
    n = 0
    here = {c.id: c for c in s.scalars(select(Combo).where(Combo.tenant_id == tenant_id))}
    for r in goods["combos"]:
        c = here.pop(r["id"], None)
        if c is None:
            c = Combo(id=r["id"], tenant_id=tenant_id, location_id=r["location_id"], active=r["active"])
            s.add(c)
            n += 1
        elif (c.location_id, c.active) != (r["location_id"], r["active"]):
            c.location_id, c.active, n = r["location_id"], r["active"], n + 1
        s.flush()
        v = r["version"]
        if s.get(ComboVersion, v["id"]) is None:
            s.add(ComboVersion(id=v["id"], tenant_id=tenant_id, combo_id=c.id, parts=json.dumps(v["parts"], ensure_ascii=False),
                               created_at=datetime.fromisoformat(v["created_at"]), decided_at=datetime.fromisoformat(v["decided_at"]),
                               **{f: v[f] for f in _FIELDS}))
            n += 1
            s.flush()
    for c in here.values():                 # not for this place any more
        n += c.active
        c.active = False
    return n
