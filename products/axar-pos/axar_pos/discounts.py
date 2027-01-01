"""Which products take a discount and how much, and the discounts a till may choose from (owner 30.12).

Two things set in OFFICE, both kept by the server whoever asks and however:

* ``discount_max_pct`` of a product or its group: the most this product may ever be put down. 0 = never, nothing said =
  as the group above, no group says anything = no limit. Nobody at a till goes over it, a manager neither.
* a named discount ("Tudeng 10 %"): its size, what it holds for, where, and whether a manager must stand behind it.

A line has one discount at a time. A discount on a whole bill gives each line what that line takes: a product without
discounts is passed by, one with a smaller limit gets its limit. Each line keeps its own per cent and cents, the name
and the people, so refunds, splits, reports and a till without connection work as with any other line discount.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import events
from .models import Discount, DiscountScope, Location, Product, ProductGroup
from .services import DISCOUNT_REASONS, Conflict, DomainError, InvalidDiscount, NotFound

NO_LIMIT = 100


class DiscountRefused(DomainError):
    status_code = 422
    code = "discount_refused"


class Limits:
    """The most each product may be put down, in per cent."""

    def __init__(self, s: Session, tenant_id: str, location_id: int | None = None, now: datetime | None = None):
        self.s, self.tenant_id, self.place, self.now = s, tenant_id, location_id, now
        self.groups = {i: (parent, pct) for i, parent, pct in s.execute(select(
            ProductGroup.id, ProductGroup.parent_id, ProductGroup.discount_max_pct).where(ProductGroup.tenant_id == tenant_id))}
        self._base: dict[int, Product | None] = {}

    def above(self, group_id: int | None) -> int:
        """What the group says, or the nearest one above it that says anything."""
        seen: set[int] = set()
        while group_id in self.groups and group_id not in seen:
            seen.add(group_id)
            group_id, pct = self.groups[group_id]
            if pct is not None:
                return pct
        return NO_LIMIT

    def of(self, p: Product) -> int:
        """Its own word, then its base product's (a variant), then the groups'."""
        if p.discount_max_pct is not None:
            return p.discount_max_pct
        if p.variant_of_id is not None:
            if p.variant_of_id not in self._base:
                self._base[p.variant_of_id] = self.s.get(Product, p.variant_of_id)
            base = self._base[p.variant_of_id]
            if base is not None and base.discount_max_pct is not None:
                return base.discount_max_pct
        return self.above(p.group_id)

    def of_id(self, product_id: int) -> int:
        p = self.s.get(Product, product_id)
        return self.of(p) if p is not None and p.tenant_id == self.tenant_id else NO_LIMIT

    def timed(self, x) -> bool:
        """Is a line or an extra at a time price? By the moment it was put on the bill, or now for a counter sale. Such
        a price is already the lower one: it takes nothing more off (owner 30.12)."""
        from .catalog import at_time_price

        return at_time_price(self.s, self.tenant_id, x.product_id, self.place, x.priced_at or self.now, x.held_price_cents)


@dataclass
class Scope:
    products: set[int] = field(default_factory=set)
    groups: set[int] = field(default_factory=set)

    def holds(self, p: Product, parents: dict[int, tuple[int | None, int | None]]) -> bool:
        if p.id in self.products or p.variant_of_id in self.products:
            return True
        gid, seen = p.group_id, set()
        while gid is not None and gid not in seen:
            if gid in self.groups:
                return True
            seen.add(gid)
            gid = parents.get(gid, (None, None))[0]
        return False


def _scopes(s: Session, tenant_id: str) -> dict[int, Scope]:
    out: dict[int, Scope] = {}
    for r in s.scalars(select(DiscountScope).where(DiscountScope.tenant_id == tenant_id)):
        x = out.setdefault(r.discount_id, Scope())
        (x.products if r.product_id is not None else x.groups).add(r.product_id or r.group_id)
    return out


@dataclass(frozen=True)
class Asked:
    """A discount as somebody asks for it: by name, or a per cent with a reason."""
    pct: int
    reason_code: str
    reason_text: str | None = None
    name: str | None = None
    needs_manager: bool | None = None       # None = by the company's free limit
    everything: bool = True
    scope: Scope = field(default_factory=Scope)


def rows(s: Session, tenant_id: str, *, location_id: int | None = None, active_only: bool = False) -> list[Discount]:
    q = select(Discount).where(Discount.tenant_id == tenant_id).order_by(func.lower(Discount.name), Discount.id)
    if active_only:
        q = q.where(Discount.active.is_(True))
    if location_id is not None:
        q = q.where((Discount.location_id.is_(None)) | (Discount.location_id == location_id))
    return list(s.scalars(q))


def asked(s: Session, tenant_id: str, location_id: int, *, discount_id: int | None, pct: int, reason_code: str | None,
          reason_text: str | None) -> Asked:
    """What the till asks for. A named one is read from OFFICE's words now; the till names only it and the per cent."""
    if discount_id is None:
        text = (reason_text or "").strip() or None
        if not 1 <= pct <= 100 or reason_code not in DISCOUNT_REASONS:
            raise InvalidDiscount("a discount is 1-100 % with a known reason")
        if reason_code == "OTHER" and (text is None or len(text) < 3):
            raise InvalidDiscount("describe the reason (at least 3 characters)")
        return Asked(pct, reason_code, text)
    d = s.scalar(select(Discount).where(Discount.tenant_id == tenant_id, Discount.id == discount_id))
    if d is None or not d.active or d.location_id not in (None, location_id):
        raise DiscountRefused("this discount is not in use here any more")
    if pct > d.pct or (pct != d.pct and not d.up_to) or pct < 1:
        raise DiscountRefused(f"the discount {d.name} is {'at most ' if d.up_to else ''}{d.pct} %")
    # OTHER always says why in words: here the name does.
    return Asked(pct, d.reason_code, d.name if d.reason_code == "OTHER" else None, d.name, d.needs_manager, d.everything,
                 _scopes(s, tenant_id).get(d.id, Scope()))


class Giver:
    """Gives one asked discount to lines: how much each product takes of it."""

    def __init__(self, s: Session, tenant_id: str, ask: Asked, location_id: int, now: datetime | None = None):
        self.s, self.tenant_id, self.ask, self.limits = s, tenant_id, ask, Limits(s, tenant_id, location_id, now)

    def holds(self, product_id: int) -> bool:
        p = self.s.get(Product, product_id)
        return p is not None and p.tenant_id == self.tenant_id and (self.ask.everything or self.ask.scope.holds(p, self.limits.groups))

    def share(self, line) -> int:
        """Per cent for this line; 0 = none."""
        return min(self.ask.pct, self.limits.of_id(line.product_id)) if self.holds(line.product_id) and not self.limits.timed(line) else 0

    def exactly(self, line) -> int:
        """The per cent asked for one line. More than the product takes is refused, never quietly made smaller."""
        if not self.holds(line.product_id):
            raise DiscountRefused("this discount is not for this product")
        if self.limits.timed(line):
            raise DiscountRefused("a time price takes no other discount")
        if (share := self.share(line)) < self.ask.pct:
            raise DiscountRefused(f"this product takes at most {share} % off" if share else "this product takes no discount")
        return share


def previewed(s: Session, tenant_id: str, lines: list, whole: Asked | None, own: dict[int, Asked | None], *,
              location_id: int, now: datetime) -> list:
    """A counter sale's lines as its discounts would leave them. Nothing is written. ``own``: by the line's place, a
    discount in place of the whole sale's (None = without any), refused like ``orders.set_discount`` refuses it."""
    everyone = Giver(s, tenant_id, whole, location_id, now) if whole else None
    out = []
    for i, ln in enumerate(lines):
        ask = own.get(i, whole)
        if ln.combo is not None and own.get(i) is not None:
            raise DiscountRefused("a part of a combo takes no other discount")
        if ask is None or ln.combo is not None:
            out.append(ln)
            continue
        giver = everyone if i not in own else Giver(s, tenant_id, ask, location_id, now)
        pct = (giver.exactly(ln) if i in own else giver.share(ln)) or None
        out.append(dataclasses.replace(ln, discount_pct=pct, discount_reason=pct and ask.reason_code, discount_name=pct and ask.name,
                                       extras=tuple(with_shares(giver.limits, list(ln.extras), pct))))
    return out


def with_shares(limits: Limits, xs: list, dish_pct: int | None) -> list:
    """The paid extras of a line go with their dish's discount, each within its own limit: ``pct`` says it when it differs."""
    def own(x) -> int | None:
        pct = (0 if limits.timed(x) else min(dish_pct, limits.of_id(x.product_id))) if dish_pct else None
        return None if pct == dish_pct else pct
    return [dataclasses.replace(x, pct=own(x)) for x in xs]


def given_alone(s: Session, tenant_id: str, location_id: int | None, *, name: str | None, pct: int, product_id: int,
                free_pct: int) -> bool:
    """May a seller have given this without a manager? A named one as OFFICE says now, any other up to the free limit."""
    if name is not None:
        for d in rows(s, tenant_id, location_id=location_id, active_only=True):
            if d.name == name and pct <= d.pct:
                p = s.get(Product, product_id)
                if d.everything or _scopes(s, tenant_id).get(d.id, Scope()).holds(p, Limits(s, tenant_id).groups):
                    return not d.needs_manager
    return pct <= free_pct


# ------------------------------------------------------------------ OFFICE


def out(d: Discount, scope: Scope) -> dict:
    return {"id": d.id, "name": d.name, "pct": d.pct, "up_to": d.up_to, "reason_code": d.reason_code,
            "needs_manager": d.needs_manager, "location_id": d.location_id, "everything": d.everything, "active": d.active,
            "product_ids": sorted(scope.products), "group_ids": sorted(scope.groups)}


def listed(s: Session, tenant_id: str) -> list[dict]:
    scopes = _scopes(s, tenant_id)
    return [out(d, scopes.get(d.id, Scope())) for d in rows(s, tenant_id)]


def at_till(s: Session, tenant_id: str, location_id: int | None) -> list[dict]:
    """What a till of this place may choose from. ``product_ids``: None = every product."""
    found = rows(s, tenant_id, location_id=location_id, active_only=True)
    if not found:
        return []
    scopes, limits = _scopes(s, tenant_id), Limits(s, tenant_id)
    goods = [] if all(d.everything for d in found) else list(s.scalars(select(Product).where(
        Product.tenant_id == tenant_id, Product.active.is_(True)).order_by(Product.id)))
    return [{"id": d.id, "name": d.name, "pct": d.pct, "up_to": d.up_to, "needs_manager": d.needs_manager,
             "product_ids": None if d.everything else [p.id for p in goods if scopes.get(d.id, Scope()).holds(p, limits.groups)]}
            for d in found]


def save(s: Session, tenant_id: str, *, now: datetime, discount_id: int | None = None, name: str, pct: int, up_to: bool = False,
         reason_code: str = "PROMO", needs_manager: bool = False, location_id: int | None = None, everything: bool = True,
         active: bool = True, product_ids: tuple[int, ...] = (), group_ids: tuple[int, ...] = ()) -> dict:
    """One discount as OFFICE writes it. It is never deleted: bills and receipts keep its name."""
    from .catalog import _turn

    name = " ".join((name or "").split())
    if not name:
        raise DiscountRefused("discount name is required")
    products, groups = set(product_ids), set(group_ids)
    if everything:
        products, groups = set(), set()
    elif not products and not groups:
        raise DiscountRefused("choose the products or groups this discount is for")
    _turn(s, tenant_id, "discounts")
    known = rows(s, tenant_id)
    if any(d.name.lower() == name.lower() and d.id != discount_id for d in known):
        raise Conflict(f"there is already a discount {name}")
    for model, ids, what in ((Product, products, "product"), (ProductGroup, groups, "product group"),
                             (Location, {location_id} - {None}, "location")):
        if len(set(s.scalars(select(model.id).where(model.tenant_id == tenant_id, model.id.in_(ids))))) != len(ids):
            raise NotFound(f"{what} not found")
    if discount_id is None:
        d = Discount(tenant_id=tenant_id)
        s.add(d)
    else:
        d = next((x for x in known if x.id == discount_id), None)
        if d is None:
            raise NotFound("discount not found")
    d.name, d.pct, d.up_to, d.reason_code, d.needs_manager = name, pct, up_to, reason_code, needs_manager
    d.location_id, d.everything, d.active = location_id, everything, active
    s.flush()
    _put_scope(s, tenant_id, d.id, products, groups)
    events.emit(s, tenant_id=tenant_id, type="catalog.discount.changed", aggregate_type="discount", aggregate_id=str(d.id),
                aggregate_version=1, now=now,
                payload={"discount_id": d.id, "active": d.active, "change": "created" if discount_id is None else "updated"})
    return out(d, Scope(products, groups))


def of_product(s: Session, tenant_id: str, p: Product) -> list[dict]:
    """The discounts in use as the product card tells them. ``by``: all | product | base | group; None = not for it."""
    scopes, limits = _scopes(s, tenant_id), Limits(s, tenant_id)

    def by(d: Discount) -> str | None:
        scope = scopes.get(d.id, Scope())
        if d.everything:
            return "all"
        if p.id in scope.products:
            return "product"
        if p.variant_of_id in scope.products:
            return "base"
        return "group" if scope.holds(p, limits.groups) else None
    return [{"id": d.id, "name": d.name, "pct": d.pct, "up_to": d.up_to, "needs_manager": d.needs_manager,
             "location_id": d.location_id, "by": by(d)} for d in rows(s, tenant_id, active_only=True)]


def set_for_product(s: Session, tenant_id: str, discount_id: int, product_id: int, on: bool, *, now: datetime) -> tuple[dict, dict]:
    """Adds one product to a discount or takes it off, whatever somebody else does to the rest of it meanwhile.
    (before, after); the same when there was nothing to do."""
    from .catalog import _turn

    _turn(s, tenant_id, "discounts")
    d = s.scalar(select(Discount).where(Discount.tenant_id == tenant_id, Discount.id == discount_id)
                 .execution_options(populate_existing=True))
    p = s.scalar(select(Product).where(Product.tenant_id == tenant_id, Product.id == product_id))
    if d is None or p is None:
        raise NotFound("discount or product not found")
    if d.everything:
        raise Conflict("this discount holds for every product")
    scope = _scopes(s, tenant_id).get(d.id, Scope())
    was = out(d, scope)
    products = scope.products | {p.id} if on else scope.products - {p.id}
    if products == scope.products:
        return was, was
    if not products and not scope.groups:
        raise DiscountRefused("this is the only product of the discount")
    _put_scope(s, tenant_id, d.id, products, scope.groups)
    events.emit(s, tenant_id=tenant_id, type="catalog.discount.changed", aggregate_type="discount", aggregate_id=str(d.id),
                aggregate_version=1, now=now, payload={"discount_id": d.id, "active": d.active, "change": "updated"})
    return was, out(d, Scope(products, scope.groups))


def _put_scope(s: Session, tenant_id: str, discount_id: int, products: set[int], groups: set[int]) -> int:
    want, n = {("p", i) for i in products} | {("g", i) for i in groups}, 0
    for r in list(s.scalars(select(DiscountScope).where(DiscountScope.tenant_id == tenant_id,
                                                        DiscountScope.discount_id == discount_id))):
        key = ("p", r.product_id) if r.product_id is not None else ("g", r.group_id)
        if key in want:
            want.discard(key)
        else:
            s.delete(r)
            n += 1
    s.add_all(DiscountScope(tenant_id=tenant_id, discount_id=discount_id, product_id=i if k == "p" else None,
                            group_id=i if k == "g" else None) for k, i in sorted(want))
    s.flush()
    return n + len(want)


# ------------------------------------------------------- a till with its own database

_FIELDS = ("name", "pct", "up_to", "reason_code", "needs_manager", "location_id", "everything", "active")


def for_edge(s: Session, tenant_id: str, location_id: int) -> dict:
    """CENTRAL: beside the goods, not in them, so that a till of an older version takes the goods as before."""
    scopes = _scopes(s, tenant_id)
    return {"list": [out(d, scopes.get(d.id, Scope())) for d in sorted(rows(s, tenant_id, location_id=location_id), key=lambda d: d.id)],
            "limits": {key: [[i, pct] for i, pct in s.execute(select(model.id, model.discount_max_pct).where(
                model.tenant_id == tenant_id, model.discount_max_pct.is_not(None)).order_by(model.id))]
                for key, model in (("groups", ProductGroup), ("products", Product))}}


def take_from_centre(s: Session, tenant_id: str, goods: dict) -> int:
    """EDGE: the centre's discounts and limits in place of what was here; an older centre does not speak of them."""
    if "discounts" not in goods:
        return 0
    said, n = goods["discounts"], 0
    s.flush()
    for key, model in (("groups", ProductGroup), ("products", Product)):
        want = dict(said["limits"][key])
        for x in s.scalars(select(model).where(model.tenant_id == tenant_id)):
            if x.discount_max_pct != want.get(x.id):
                x.discount_max_pct, n = want.get(x.id), n + 1
    here = {d.id: d for d in rows(s, tenant_id)}
    for r in said["list"]:
        d = here.pop(r["id"], None)
        if d is None:
            d = Discount(id=r["id"], tenant_id=tenant_id)
            s.add(d)
        if any(getattr(d, f) != r[f] for f in _FIELDS):
            for f in _FIELDS:
                setattr(d, f, r[f])
            n += 1
        s.flush()
        n += _put_scope(s, tenant_id, d.id, set(r["product_ids"]), set(r["group_ids"]))
    for d in here.values():                 # not for this place any more
        n += d.active
        d.active = False
    return n
