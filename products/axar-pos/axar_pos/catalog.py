"""Catalog and pricing (P1-1a, ADR-0016, docs/discovery/catalog.md §8).

Registers owned here (single writer):
- product groups (tree), the product card and barcodes;
- price lists (one per outlet: ``Location.price_list_id``);
- price versions: every price is a row with ``valid_from``; a change is a
  new row, never an edit. draft -> approved | rejected | withdrawn.

Price resolution (``price_for``), the ONLY place a sale price comes from:
1. the outlet's price list: latest approved version valid at ``at``.
   ``price_cents`` NULL there = "not sold at this outlet" (NotSoldHere);
2. otherwise the product's base price: latest approved base version;
3. otherwise, only for a product that has never had any price version, the
   legacy ``Product.price_cents`` (data created before P1-1a / demo seed).
A product whose only versions are undecided drafts has no price yet and is
not sold anywhere.

Four eyes (owner answer 26.11.2026): the person who proposes a price can
never approve it. Approving needs ``pricing.approve``.

Every change emits an event in the same transaction:
``catalog.group.changed``, ``catalog.product.changed``, ``pricing.price.published``,
``pricing.outlet.changed``. Tills re-read the catalog on these (SSE).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, null, or_, select
from sqlalchemy.orm import Session

from . import discounts, events, time_prices
from .search_text import literal_contains
from .models import (
    Device,
    Item,
    Location,
    Order,
    OrderLine,
    PriceList,
    PriceVersion,
    Product,
    ProductBarcode,
    ProductGroup,
    Recipe,
)
from .services import Conflict, DomainError, Forbidden, NotFound, set_stock_mode, tax_rate_for

PRODUCT_KINDS = ("standard", "system", "gift_card", "open_price", "extra")   # open_price: the cashier types the amount
STOCK_MODES = ("none", "item", "recipe")
TAX_CATEGORIES = ("standard", "reduced", "zero")
MAX_PRICE_CENTS = 10_000_000  # 100 000 € per unit: a typo guard, not a business rule


class NotSoldHere(DomainError):
    status_code = 409


class InvalidCatalog(DomainError):
    status_code = 422


class FourEyes(Forbidden):
    """The proposer of a price may not approve it."""


# ------------------------------------------------------------------ pricing


def _latest_approved(s: Session, tenant_id: str, product_id: int, price_list_id: int | None,
                     at: datetime, before: datetime | None = None) -> PriceVersion | None:
    q = select(PriceVersion).where(
        PriceVersion.tenant_id == tenant_id, PriceVersion.product_id == product_id,
        PriceVersion.status == "approved", PriceVersion.valid_from <= at,
        PriceVersion.price_list_id.is_(None) if price_list_id is None
        else PriceVersion.price_list_id == price_list_id,
        *([] if before is None else [or_(PriceVersion.decided_at < before, PriceVersion.valid_from == LEGACY_FROM)]),
    ).order_by(PriceVersion.valid_from.desc(), PriceVersion.decided_at.desc()).limit(1)
    return s.scalar(q)


LEGACY_FROM = datetime(2000, 1, 1, tzinfo=timezone.utc)


def _legacy_applies(s: Session, tenant_id: str, product: Product) -> bool:
    """A product from before P1-1a (seeded / migrated) sells at its legacy
    ``price_cents`` until its first base version is approved. Products made
    through the catalog start at 0 with a draft and never use this path."""
    return product.price_cents > 0 and s.scalar(select(PriceVersion.id).where(
        PriceVersion.tenant_id == tenant_id, PriceVersion.product_id == product.id,
        PriceVersion.price_list_id.is_(None), PriceVersion.status == "approved").limit(1)) is None


def _outlet_list(s: Session, tenant_id: str, location_id: int | None) -> int | None:
    if location_id is None:
        return None
    return s.scalar(select(Location.price_list_id).where(Location.tenant_id == tenant_id, Location.id == location_id))


def resolve(s: Session, tenant_id: str, product: Product, location_id: int | None, at: datetime, *,
            before: datetime | None = None, timed: dict | None = None) -> tuple[int | None, str, str | None]:
    """What the product is sold at: its time price while one holds (source ``time``), else its ``usual`` price. A product
    that is not sold at the place stays unsold. ``timed``: ``time_prices.load`` for a caller with many products."""
    cents, source, version = usual(s, tenant_id, product, location_id, at, before=before)
    if cents is None:
        return cents, source, version
    rows = (time_prices.load(s, tenant_id, [product.id]) if timed is None else timed).get(product.id, [])
    now = time_prices.holds(rows, location_id, at, before) if rows else None
    return (cents, source, version) if now is None else (now.price_cents, "time", now.id)


def at_time_price(s: Session, tenant_id: str, product_id: int, location_id: int | None, at: datetime | None, cents: int | None = None) -> bool:
    """Was this product at a time price at ``at`` (and is ``cents`` that price)? Such a line takes no discount."""
    if at is None or not (rows := time_prices.load(s, tenant_id, [product_id]).get(product_id)):
        return False
    now = time_prices.holds(rows, location_id, at)
    return now is not None and cents in (None, now.price_cents)


def usual(s: Session, tenant_id: str, product: Product, location_id: int | None,
          at: datetime, *, before: datetime | None = None) -> tuple[int | None, str, str | None]:
    """``(price_cents | None, source, version_id)``; source = list | base | legacy | none.
    ``None`` price = not sold at this outlet (or no approved price yet). No time price is looked at.
    ``before``: only prices approved before that moment, i.e. what a till that has not heard of
    later approvals sells at ``at`` (sync.older_price)."""
    list_id = _outlet_list(s, tenant_id, location_id)
    if list_id is not None:
        v = _latest_approved(s, tenant_id, product.id, list_id, at, before)
        if v is not None and not v.follows_base:
            return v.price_cents, "list", v.id
    v = _latest_approved(s, tenant_id, product.id, None, at, before)
    if v is not None:
        return v.price_cents, "base", v.id
    if _legacy_applies(s, tenant_id, product):
        return product.price_cents, "legacy", None
    return None, "none", None


def current_prices(s: Session, tenant_id: str, at: datetime, price_list_id: int | None = None) -> dict[int, int | None]:
    """``{product_id: price}`` of the whole base (or of one price list) at ``at``: ``product_card`` for
    all products at once. A product without a price there is not in the answer."""
    out: dict[int, int | None] = {}
    if price_list_id is None:
        decided = select(PriceVersion.product_id).where(
            PriceVersion.tenant_id == tenant_id, PriceVersion.price_list_id.is_(None), PriceVersion.status == "approved")
        out = dict(s.execute(select(Product.id, Product.price_cents).where(      # _legacy_applies
            Product.tenant_id == tenant_id, Product.price_cents > 0, Product.id.not_in(decided))).all())
    for pid, cents, base_again in s.execute(select(PriceVersion.product_id, PriceVersion.price_cents, PriceVersion.follows_base).where(
            PriceVersion.tenant_id == tenant_id, PriceVersion.status == "approved", PriceVersion.valid_from <= at,
            PriceVersion.price_list_id.is_(None) if price_list_id is None
            else PriceVersion.price_list_id == price_list_id)
            .order_by(PriceVersion.valid_from, PriceVersion.decided_at)):
        out[pid] = cents                                                        # the latest one stays
        if base_again:
            del out[pid]
    return out


def price_for(s: Session, tenant_id: str, product: Product, location_id: int | None, at: datetime, *,
              before: datetime | None = None) -> int:
    price, _src, _vid = resolve(s, tenant_id, product, location_id, at, before=before)
    if price is None:
        raise NotSoldHere(f"product {product.sku} is not sold here (no approved price)")
    return price


def was_price(s: Session, tenant_id: str, product: Product, location_id: int | None, cents: int, at: datetime,
              hours: int) -> bool:
    """Was ``cents`` an approved price of this product here at ``at`` (F62, a bill line's held price)?
    Also yes for the price before a change approved in the last ``hours``: a till may not have heard of it."""
    if resolve(s, tenant_id, product, location_id, at, before=at + timedelta(microseconds=1))[0] == cents:
        return True
    changes = s.scalars(select(PriceVersion.decided_at).where(
        PriceVersion.tenant_id == tenant_id, PriceVersion.product_id == product.id, PriceVersion.status == "approved",
        PriceVersion.valid_from != LEGACY_FROM, PriceVersion.decided_at <= at,
        PriceVersion.decided_at >= at - timedelta(hours=hours)).order_by(PriceVersion.decided_at.desc()).limit(50))
    heard = {t for t in time_prices.news(time_prices.load(s, tenant_id, [product.id]).get(product.id, []), at) if t >= at - timedelta(hours=hours)}
    return any(resolve(s, tenant_id, product, location_id, at, before=c)[0] == cents for c in {*changes, *heard})


def till_catalog(s: Session, tenant_id: str, location_id: int | None, at: datetime, *,
                 product_ids: set[int] | None = None) -> list[dict]:
    """What a till may sell: active, not hidden, with an approved price here
    (an open-price product needs none: the cashier types the amount).
    ``sold_out``: marked "otsas" at this place."""
    from . import availability, dishes, extras

    gone = availability.sold_out_ids(s, tenant_id, location_id)
    limit = availability.open_price_limit(s, tenant_id)
    place = group_places(s, tenant_id)
    out = []
    product_rows = select(Product).where(Product.tenant_id == tenant_id, Product.active.is_(True))
    if product_ids is not None:
        # Keep the canonical resolver (including chooser prices and inherited
        # stock mode). Load only the requested products, children and bases.
        bases = select(Product.variant_of_id).where(Product.tenant_id == tenant_id, Product.id.in_(product_ids))
        product_rows = product_rows.where(or_(Product.id.in_(product_ids), Product.variant_of_id.in_(product_ids),
                                              Product.id.in_(bases)))
    rows = list(s.scalars(product_rows.order_by(Product.name)))
    group_rows = select(ProductGroup).where(ProductGroup.tenant_id == tenant_id)
    if product_ids is not None:
        group_rows = group_rows.where(ProductGroup.id.in_({p.group_id for p in rows if p.id in product_ids}))
    groups = {g.id: g.name for g in s.scalars(group_rows)}
    # Owner 08.12: a base product with a variant sold HERE is a chooser on the till, "from" the
    # lowest variant price; it is never sold itself (availability.require_available).
    # A variant whose price is still a draft changes nothing: the base sells as itself until then.
    timed = time_prices.load(s, tenant_id)
    found = {p.id: resolve(s, tenant_id, p, location_id, at, timed=timed) for p in rows if p.kind != availability.OPEN_PRICE}
    prices = {pid: cents for pid, (cents, _source, _id) in found.items()}
    ends = {pid: time_prices.at_till(v, location_id, at) for pid, v in timed.items()}
    sellable = {}
    for p in rows:
        if p.variant_of_id is not None and not p.hidden_at_till and prices.get(p.id) is not None:
            sellable.setdefault(p.variant_of_id, []).append(prices[p.id])
    has_variants = set(sellable)
    by_id = {p.id: p for p in rows}
    codes: dict[int, list[str]] = {}
    barcode_rows = select(ProductBarcode.product_id, ProductBarcode.code).where(ProductBarcode.tenant_id == tenant_id)
    if product_ids is not None:
        barcode_rows = barcode_rows.where(ProductBarcode.product_id.in_(product_ids))
    for pid, code in s.execute(barcode_rows.order_by(ProductBarcode.id)):
        codes.setdefault(pid, []).append(code)

    courses, limits = group_courses(s, tenant_id), discounts.Limits(s, tenant_id)
    # An extra without an approved price here, hidden, or itself a choice of variants is not offered.
    rows_x = extras.links(s, tenant_id)
    offered = extras.offered(rows, rows_x, extras.group_parents(s, tenant_id)) if rows_x else {}
    here = {p.id for p in rows if not p.hidden_at_till and prices.get(p.id) is not None and p.id not in has_variants}
    if product_ids is not None and offered:
        more = {x for xs in offered.values() for x in xs} - set(by_id)
        here |= {p.id for p in s.scalars(select(Product).where(Product.tenant_id == tenant_id, Product.id.in_(more), Product.active.is_(True)))
                 if not p.hidden_at_till and p.kind != availability.OPEN_PRICE and resolve(s, tenant_id, p, location_id, at)[0] is not None}

    def stock_mode_of(p: Product) -> str:
        """A variant without stock settings of its own follows its base (services.stock_source)."""
        if p.stock_mode == "none" and p.variant_of_id in by_id:
            return by_id[p.variant_of_id].stock_mode
        return p.stock_mode
    pictures = dishes.first_pictures(s, tenant_id, list(by_id))
    for p in rows:
        if p.hidden_at_till or (product_ids is not None and p.id not in product_ids):
            continue
        open_price = p.kind == availability.OPEN_PRICE
        chooser = p.id in has_variants
        price = min(sellable[p.id]) if chooser else prices.get(p.id)
        if price is None and not open_price:
            continue
        out.append({"id": p.id, "sku": p.sku, "name": p.name, "short_name": p.short_name,
                    "extra": p.kind == extras.EXTRA, "extras": [x for x in offered.get(p.id, []) if x in here],
                    "course": courses.get(p.group_id), "discount_max_pct": limits.of(p),
                    "variants": chooser, "variant_of_id": p.variant_of_id, "variant_label": p.variant_label,
                    "open_price": open_price, "sold_out": p.id in gone,
                    "open_price_max_cents": limit if open_price else None,
                    "price_cents": price, "price_until": ends[p.id][0] if not chooser and found.get(p.id, (0, ""))[1] == "time" else None,
                    "at_time_price": not chooser and found.get(p.id, (0, ""))[1] == "time",
                    "price_changes_in_s": ends.get(p.id, (None, None))[1], "tax_category": p.tax_category, "barcodes": codes.get(p.id, []),
                    "category": groups.get(p.group_id) or p.category, "category_place": place.get(p.group_id), "version": p.version, "picture": pictures.get(p.id),
                    "stock_mode": stock_mode_of(p), "prep_station": p.prep_station})   # #48: the refund dialog offers only allowed dispositions
    return out


# ------------------------------------------------------------------ groups


def _turn(s: Session, tenant_id: str, what: str) -> None:
    """One at a time per company until the commit (PostgreSQL; SQLite has one writer anyway)."""
    if s.get_bind().dialect.name == "postgresql":
        s.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"catalog-{what}:{tenant_id}", 0))))


def _group(s: Session, tenant_id: str, group_id: int) -> ProductGroup:
    g = s.scalar(select(ProductGroup).where(ProductGroup.tenant_id == tenant_id, ProductGroup.id == group_id))
    if g is None:
        raise NotFound(f"product group {group_id} not found")
    return g


def group_defaults(groups: dict[int, ProductGroup], group_id: int | None) -> dict:
    """``{"tax", "tax_from", "station", "station_from"}`` a new product of this group starts with: each from
    the nearest group, going up, that says it. ``*_from`` = that group's id; None = no group says anything."""
    out = {"tax": None, "tax_from": None, "station": None, "station_from": None}
    seen: set[int] = set()
    node = groups.get(group_id)
    while node is not None and node.id not in seen:
        seen.add(node.id)
        for key, own in (("tax", node.default_tax), ("station", node.default_station)):
            if out[key] is None and own is not None:
                out[key], out[f"{key}_from"] = own, node.id
        node = groups.get(node.parent_id)
    return out


def group_courses(s: Session, tenant_id: str) -> dict[int, int]:
    """{group: 2-4}: the course its food waits for, from the nearest group going up that says it. At once = not here."""
    rows = {i: (parent, course) for i, parent, course in s.execute(
        select(ProductGroup.id, ProductGroup.parent_id, ProductGroup.course).where(ProductGroup.tenant_id == tenant_id))}
    out = {}
    if not any(course for _p, course in rows.values()):
        return out
    for gid in rows:
        at, seen = gid, set()
        while at in rows and at not in seen and rows[at][1] is None:
            seen.add(at)
            at = rows[at][0]
        if at in rows and at not in seen and rows[at][1] > 1:
            out[gid] = rows[at][1]
    return out


def groups_by_id(s: Session, tenant_id: str) -> dict[int, ProductGroup]:
    return {g.id: g for g in s.scalars(select(ProductGroup).where(ProductGroup.tenant_id == tenant_id)
                                      .execution_options(populate_existing=True))}


def _active_group_path(known: dict[int, ProductGroup], group_id: int) -> None:
    """An active product or child needs an active, tenant-scoped ancestor chain."""
    seen: set[int] = set()
    gid: int | None = group_id
    while gid is not None:
        if gid in seen:
            raise InvalidCatalog("a group cannot be moved under itself")
        seen.add(gid)
        g = known.get(gid)
        if g is None:
            raise NotFound("product group not found")
        if not g.active:
            raise InvalidCatalog("the product group is archived")
        gid = g.parent_id


def group_out(g: ProductGroup) -> dict:
    return {"id": g.id, "name": g.name, "parent_id": g.parent_id, "sort": g.sort, "active": g.active,
            "default_tax": g.default_tax, "default_station": g.default_station, "course": g.course,
            "discount_max_pct": g.discount_max_pct}


def group_paths(s: Session, tenant_id: str) -> dict[int, str]:
    """„Joogid › Kohv“ of every group: what a list is grouped by."""
    known = groups_by_id(s, tenant_id)
    out = {}
    for gid in known:
        names, at, seen = [], gid, set()
        while at in known and at not in seen:              # a damaged tree ends here instead of going round
            seen.add(at)
            names.insert(0, known[at].name)
            at = known[at].parent_id
        out[gid] = " › ".join(names)
    return out


def group_places(s: Session, tenant_id: str) -> dict[int, int]:
    """Where each group stands when the tree is read from top to bottom, as the office shows it."""
    known = groups_by_id(s, tenant_id)
    below: dict[int | None, list[ProductGroup]] = {}
    for g in known.values():
        below.setdefault(g.parent_id if g.parent_id in known else None, []).append(g)
    out: dict[int, int] = {}

    def walk(at: int | None) -> None:
        for g in sorted(below.get(at, ()), key=lambda g: (g.sort, g.name.lower(), g.id)):
            if g.id not in out:
                out[g.id] = len(out)
                walk(g.id)
    walk(None)
    return out


PLAIN = "Muud"                                 # what the till calls a product that is in no group


def shown_group(groups: dict[int, str], p: Product) -> str | None:
    """The group a list puts the product under: its group, else the old till heading; None = in no group."""
    return groups.get(p.group_id) or (p.category if p.category != PLAIN else None)


def _below(known: dict[int, ProductGroup], group_id: int) -> set[int]:
    """The group and every group under it."""
    out, todo = set(), [group_id]
    while todo:
        at = todo.pop()
        if at not in out:
            out.add(at)
            todo += [g.id for g in known.values() if g.parent_id == at]
    return out


def order_groups(s: Session, tenant_id: str, parent_id: int | None, ids: list[int], *, now: datetime) -> list[int]:
    """The groups beside each other, in the order the office and the tills show them. ``ids`` names all of them:
    a group that somebody added meanwhile is a conflict, not a group that jumps somewhere."""
    _turn(s, tenant_id, "groups")
    known = groups_by_id(s, tenant_id)
    beside = {g.id for g in known.values() if g.parent_id == parent_id}
    if len(ids) != len(set(ids)) or set(ids) != beside:
        raise Conflict("the groups changed meanwhile; reload them")
    was = [g.id for g in sorted((known[i] for i in ids), key=lambda g: (g.sort, g.name.lower(), g.id))]
    if was != ids:
        for n, gid in enumerate(ids, 1):
            if known[gid].sort != n:
                known[gid].sort = n
                _emit_group(s, known[gid], now, "ordered")
        s.flush()
    return was


def regroup_products(s: Session, tenant_id: str, product_ids: list[int], group_id: int | None, *, now: datetime,
                     preview: bool) -> list[dict]:
    """Put products into ``group_id`` (None = no group). Only the group changes: not the price, the VAT class or
    where it is made. ``preview`` returns the same list and writes nothing."""
    ids = list(dict.fromkeys(product_ids))
    _turn(s, tenant_id, "groups")
    if group_id is not None:
        _active_group_path(groups_by_id(s, tenant_id), group_id)
    rows = list(s.scalars(select(Product).where(Product.tenant_id == tenant_id, Product.id.in_(ids))
                          .order_by(Product.id).with_for_update().execution_options(populate_existing=True)))
    if len(rows) != len(ids):
        raise NotFound("product not found")
    moved = [p for p in rows if p.group_id != group_id]
    changes = [{"item": p.id, "sku": p.sku, "name": p.name, "from": p.group_id, "to": group_id} for p in moved]
    if not preview:
        for p in moved:
            p.group_id = group_id
            p.version += 1
            emit_product(s, p, now, "updated")
        s.flush()
    return changes


def old_headings(s: Session, tenant_id: str) -> list[dict]:
    """Till headings that are only words on products, not groups: they cannot be ordered, renamed or filled."""
    rows = s.execute(select(Product.category, func.count(Product.id))
                     .where(Product.tenant_id == tenant_id, Product.active.is_(True), Product.group_id.is_(None),
                            Product.category != PLAIN).group_by(Product.category).order_by(Product.category)).all()
    return [{"name": name, "product_count": n} for name, n in rows]


def adopt_headings(s: Session, tenant_id: str, *, now: datetime) -> list[dict]:
    """Make groups of the old headings and put their products in: the till shows the same as before."""
    _turn(s, tenant_id, "groups")
    out = []
    for h in old_headings(s, tenant_id):
        g = next((g for g in groups_by_id(s, tenant_id).values()
                  if g.parent_id is None and g.name.lower() == h["name"].lower()), None)
        if g is None:
            g = save_group(s, tenant_id, now=now, name=h["name"])
        elif not g.active:
            raise InvalidCatalog("the product group is archived")
        ids = list(s.scalars(select(Product.id).where(Product.tenant_id == tenant_id, Product.active.is_(True),
                                                      Product.group_id.is_(None), Product.category == h["name"])))
        regroup_products(s, tenant_id, ids, g.id, now=now, preview=False)
        out.append({"group": g.id, "name": g.name, "products": ids})
    return out


def _last_place(known: dict[int, ProductGroup], parent_id: int | None) -> int:
    """A group that comes to groups put in order stands after them; where nobody ordered, names decide (0)."""
    top = max((g.sort for g in known.values() if g.parent_id == parent_id), default=0)
    return top + 1 if top else 0


def list_groups(s: Session, tenant_id: str) -> list[dict]:
    known = groups_by_id(s, tenant_id)
    counts = dict(s.execute(select(Product.group_id, func.count(Product.id))
                            .where(Product.tenant_id == tenant_id, Product.active.is_(True))
                            .group_by(Product.group_id)).all())
    return [{**group_out(g), "product_count": counts.get(g.id, 0), "for_new": group_defaults(known, g.id)}
            for g in sorted(known.values(), key=lambda g: (g.sort, g.name.lower(), g.id))]


def _emit_group(s: Session, g: ProductGroup, now: datetime, change: str) -> None:
    events.emit(s, tenant_id=g.tenant_id, type="catalog.group.changed",
                payload={"group_id": g.id, "parent_id": g.parent_id, "name": g.name, "active": g.active,
                         "change": change},
                aggregate_type="product_group", aggregate_id=str(g.id), aggregate_version=1, now=now)


def save_group(s: Session, tenant_id: str, *, now: datetime, name: str, parent_id: int | None = None,
               sort: int = 0, active: bool = True, group_id: int | None = None, **defaults) -> ProductGroup:
    """``defaults``: default_tax / default_station / course / discount_max_pct; one that is left out stays as it is."""
    name = (name or "").strip()
    if not name:
        raise InvalidCatalog("group name is required")
    if set(defaults) - {"default_tax", "default_station", "course", "discount_max_pct"}:
        raise InvalidCatalog(f"unknown fields: {sorted(defaults)}")
    _validate({k: v for k, v in (("tax_category", defaults.get("default_tax")),
                                 ("prep_station", defaults.get("default_station"))) if v is not None})
    _turn(s, tenant_id, "groups")
    known = groups_by_id(s, tenant_id)
    old = known.get(group_id)
    if old is None or (old.name.lower(), old.parent_id) != (name.lower(), parent_id):   # an old pair may be edited
        if any(g.name.lower() == name.lower() and g.parent_id == parent_id and g.id != group_id for g in known.values()):
            raise Conflict(f"there is already a group {name[:100]} here")
    if parent_id is not None:
        if active:
            _active_group_path(known, parent_id)
        # No cycles; every ancestor must belong to this tenant.
        gid, seen = parent_id, set()
        while gid is not None:
            if gid == group_id or gid in seen:
                raise InvalidCatalog("a group cannot be moved under itself")
            seen.add(gid)
            node = known.get(gid)
            if node is None:
                raise NotFound("product group not found")
            gid = node.parent_id
    if group_id is None:
        sort = sort or _last_place(known, parent_id)
        g = ProductGroup(tenant_id=tenant_id, name=name[:100], parent_id=parent_id, sort=sort, active=active, **defaults)
        s.add(g)
        s.flush()
        change = "created"
    else:
        g = _group(s, tenant_id, group_id)
        if not active and g.active:
            n = s.scalar(select(func.count(Product.id)).where(Product.tenant_id == tenant_id,
                                                              Product.group_id == g.id, Product.active.is_(True)))
            if n:
                raise Conflict(f"the group still has {n} active products; move or deactivate them first")
            # Refuse archived parents with active children, including an
            # inconsistent legacy branch. Do not silently hide any child.
            descendants, visited = [g.id], set()
            while descendants:
                parent = descendants.pop()
                if parent in visited:
                    continue
                visited.add(parent)
                for child in known.values():
                    if child.parent_id == parent:
                        if child.active:
                            raise Conflict("the group still has active subgroups; archive or move them first")
                        descendants.append(child.id)
        g.name, g.parent_id, g.sort, g.active = name[:100], parent_id, sort, active
        for k, v in defaults.items():
            setattr(g, k, v)
        change = "updated"
    _emit_group(s, g, now, change)
    return g


# ------------------------------------------------------------------ products


def _product(s: Session, tenant_id: str, product_id: int) -> Product:
    p = s.scalar(select(Product).where(Product.tenant_id == tenant_id, Product.id == product_id))
    if p is None:
        raise NotFound(f"product {product_id} not found")
    return p


def _barcodes(s: Session, tenant_id: str, product_id: int) -> list[str]:
    return list(s.scalars(select(ProductBarcode.code).where(ProductBarcode.tenant_id == tenant_id,
                                                           ProductBarcode.product_id == product_id)
                          .order_by(ProductBarcode.id)))


def product_card(s: Session, tenant_id: str, product_id: int, now: datetime) -> dict:
    p = _product(s, tenant_id, product_id)
    lists = list(s.scalars(select(PriceList).where(PriceList.tenant_id == tenant_id).order_by(PriceList.name)))
    base = _latest_approved(s, tenant_id, p.id, None, now)
    prices = [{"price_list_id": None, "name": "Põhihind", "price_cents": base.price_cents if base else (
        p.price_cents if _legacy_applies(s, tenant_id, p) else None),
               "version_id": base.id if base else None}]
    for pl in lists:
        v = _latest_approved(s, tenant_id, p.id, pl.id, now)
        own = v is not None and not v.follows_base
        prices.append({"price_list_id": pl.id, "name": pl.name, "override": own,
                       "price_cents": v.price_cents if own else None, "version_id": v.id if own else None})
    variants = [_product_out(v) for v in s.scalars(select(Product).where(
        Product.tenant_id == tenant_id, Product.variant_of_id == p.id).order_by(Product.id))]
    return {**_product_out(p), "barcodes": _barcodes(s, tenant_id, p.id), "prices": prices, "variants": variants,
            "extras": card_extras(s, tenant_id, p, now), "discount_max_now": discounts.Limits(s, tenant_id).of(p),
            "places": place_prices(s, tenant_id, p, now),
            "pending": [version_out(v) for v in s.scalars(
                select(PriceVersion).where(PriceVersion.tenant_id == tenant_id, PriceVersion.product_id == p.id,
                                           PriceVersion.status == "draft").order_by(PriceVersion.created_at))],
            "history": [version_out(v) for v in s.scalars(
                select(PriceVersion).where(PriceVersion.tenant_id == tenant_id, PriceVersion.product_id == p.id,
                                           PriceVersion.status != "draft")
                .order_by(PriceVersion.valid_from.desc(), PriceVersion.decided_at.desc()).limit(50))]}


def _product_out(p: Product) -> dict:
    return {"id": p.id, "sku": p.sku, "name": p.name, "short_name": p.short_name, "group_id": p.group_id,
            "kind": p.kind, "tax_category": p.tax_category, "stock_mode": p.stock_mode, "active": p.active,
            "hidden_at_till": p.hidden_at_till, "description": p.description, "version": p.version,
            "prep_station": p.prep_station or "none", "variant_of_id": p.variant_of_id,
            "variant_label": p.variant_label, "discount_max_pct": p.discount_max_pct}


def list_products(s: Session, tenant_id: str, *, group_id: int | None = None, ungrouped: bool = False,
                  include_inactive: bool = False, query: str | None = None) -> list[dict]:
    q = select(Product).where(Product.tenant_id == tenant_id)
    if not include_inactive:
        q = q.where(Product.active.is_(True))
    if group_id is not None:
        q = q.where(Product.group_id.in_(_below(groups_by_id(s, tenant_id), group_id)))
    elif ungrouped:
        q = q.where(Product.group_id.is_(None))
    if query:
        q = q.where(literal_contains(s, Product.name, query) | literal_contains(s, Product.sku, query))
    groups = group_paths(s, tenant_id)
    return [{**_product_out(p), "group": shown_group(groups, p)} for p in s.scalars(q.order_by(Product.name).limit(500))]


def _validate(fields: dict) -> None:
    if "name" in fields and not (fields["name"] or "").strip():
        raise InvalidCatalog("product name is required")
    if "kind" in fields and fields["kind"] not in PRODUCT_KINDS:
        raise InvalidCatalog(f"kind must be one of {PRODUCT_KINDS}")
    if "stock_mode" in fields and fields["stock_mode"] not in STOCK_MODES:
        raise InvalidCatalog(f"stock_mode must be one of {STOCK_MODES}")
    if "tax_category" in fields and fields["tax_category"] not in TAX_CATEGORIES:
        raise InvalidCatalog(f"tax_category must be one of {TAX_CATEGORIES}")
    if "prep_station" in fields and fields["prep_station"] not in PREP_STATIONS:
        raise InvalidCatalog(f"prep_station must be one of {PREP_STATIONS}")


PREP_STATIONS = ("kitchen", "bar", "none")     # "none": handed over at the counter, never on a ticket


def _station(value: str) -> str | None:
    return None if value == "none" else value


def _set_barcodes(s: Session, tenant_id: str, product_id: int, codes: list[str]) -> None:
    clean = []
    for c in codes:
        c = (c or "").strip()
        if not c:
            continue
        if not (c.isdigit() and c.isascii()) or len(c) > 32:   # a scanner types plain digits
            raise InvalidCatalog(f"barcode {c!r} must be digits only (max 32)")
        if c not in clean:
            clean.append(c)
    taken = s.scalar(select(ProductBarcode.product_id).where(
        ProductBarcode.tenant_id == tenant_id, ProductBarcode.code.in_(clean) if clean else False,
        ProductBarcode.product_id != product_id).limit(1)) if clean else None
    if taken is not None:
        other = s.get(Product, taken)
        raise Conflict(f"a barcode is already used by product {other.sku} · {other.name}")
    for row in s.scalars(select(ProductBarcode).where(ProductBarcode.tenant_id == tenant_id,
                                                     ProductBarcode.product_id == product_id)):
        s.delete(row)
    s.flush()
    for c in clean:
        s.add(ProductBarcode(tenant_id=tenant_id, product_id=product_id, code=c))


def emit_product(s: Session, p: Product, now: datetime, change: str) -> None:
    events.emit(s, tenant_id=p.tenant_id, type="catalog.product.changed",
                payload={"product_id": p.id, "sku": p.sku, "name": p.name, "group_id": p.group_id, "kind": p.kind,
                         "active": p.active, "hidden_at_till": p.hidden_at_till, "tax_category": p.tax_category,
                         "version": p.version, "change": change},
                aggregate_type="product", aggregate_id=str(p.id), aggregate_version=p.version, now=now)


def _next_sku(s: Session, tenant_id: str) -> str:
    """The next free number after the highest one in use (products and stock goods, which may share it).
    Longer digit strings are barcodes somebody used as a number, not a count."""
    _turn(s, tenant_id, "sku")
    used = {x for m in (Product, Item) for x in s.scalars(select(m.sku).where(m.tenant_id == tenant_id))}
    return next_number(used)


def next_number(used: set[str]) -> str:
    """The highest plain number of up to six digits, plus one; the first is 1001."""
    n = max((int(x) for x in used if x.isascii() and x.isdigit() and len(x) <= 6), default=1000) + 1
    while str(n) in used:
        n += 1
    return str(n)


def create_product(s: Session, tenant_id: str, *, actor: str, now: datetime, name: str, base_price_cents: int,
                   sku: str | None = None, group_id: int | None = None, tax_category: str | None = None,
                   kind: str = "standard", short_name: str | None = None, description: str | None = None,
                   hidden_at_till: bool = False, stock_mode: str = "none", barcodes: list[str] | None = None,
                   reason: str | None = None, prep_station: str | None = None) -> tuple[Product, PriceVersion | None]:
    """A new product starts with a base-price DRAFT: it is sold nowhere until a
    second person approves that price. No number given = the next free one. No VAT class or station
    given = the group's (group_defaults), else the standard rate and the kitchen."""
    sku = (sku or "").strip().upper()
    if not sku:
        sku = _next_sku(s, tenant_id)
        # The number used to stop the same product from being added twice (a repeated request, a second person).
        twin = s.scalar(select(Product.sku).where(Product.tenant_id == tenant_id, Product.active.is_(True),
                                                  Product.name == (name or "").strip()[:200])
                        .order_by(Product.id).limit(1))
        if twin is not None:
            raise Conflict(f"a product with this name exists already: {twin}")
    known = {}
    if group_id is not None:
        # SKU first, group second: same order as automatic number issuance.
        # Group archive and assignment serialize in PostgreSQL.
        _turn(s, tenant_id, "groups")
        known = groups_by_id(s, tenant_id)
        _active_group_path(known, group_id)
    if tax_category is None or prep_station is None:
        given = group_defaults(known, group_id)
        tax_category = tax_category or given["tax"] or "standard"
        prep_station = prep_station or given["station"] or "kitchen"
    if len(sku) > 64:
        raise InvalidCatalog("product number (sku) is max 64 characters")
    _validate({"name": name, "kind": kind, "tax_category": tax_category, "stock_mode": stock_mode,
               "prep_station": prep_station})
    if stock_mode == "item":
        raise InvalidCatalog("link the product to a stock item after creating it (inventory, sell-item)")
    if s.scalar(select(Product.id).where(Product.tenant_id == tenant_id, Product.sku == sku)) is not None:
        raise Conflict(f"product number {sku} is already used")
    p = Product(tenant_id=tenant_id, sku=sku, name=name.strip()[:200], price_cents=0, tax_category=tax_category,
                category="Muud", group_id=group_id, kind=kind, short_name=(short_name or None),
                description=(description or None), hidden_at_till=hidden_at_till, stock_mode=stock_mode, version=1,
                prep_station=_station(prep_station) or null())  # NULL, not the column default
    s.add(p)
    s.flush()
    _set_barcodes(s, tenant_id, p.id, barcodes or [])
    # an open-price product has no price to approve: the cashier types it, within the POS limit
    v = None if kind == "open_price" else propose_price(
        s, tenant_id, actor=actor, now=now, product_id=p.id, price_list_id=None,
        price_cents=base_price_cents, reason=reason or "uus toode")
    emit_product(s, p, now, "created")
    return p, v


def variant_bases(s: Session, tenant_id: str, location_id: int | None, product_ids, at: datetime) -> set[int]:
    """Those of ``product_ids`` that have an active variant with an approved price at this place."""
    ids = set(product_ids)
    if not ids:
        return set()
    out = set()
    for v in s.scalars(select(Product).where(Product.tenant_id == tenant_id, Product.active.is_(True),
                                             Product.variant_of_id.in_(ids))):
        if v.variant_of_id not in out and resolve(s, tenant_id, v, location_id, at)[0] is not None:
            out.add(v.variant_of_id)
    return out


def create_variant(s: Session, tenant_id: str, base_id: int, *, actor: str, now: datetime, label: str,
                   price_cents: int, sku: str | None = None) -> tuple[Product, PriceVersion | None]:
    """Owner 08.12: "Latte" → "Latte · kaerapiim". A normal product (own SKU, barcode, price
    with four eyes) that takes VAT, group and kitchen station from its base. One level only."""
    base = _product(s, tenant_id, base_id)
    label = " ".join((label or "").split())
    if not label or len(label) > 60:
        raise InvalidCatalog("variant name is required, max 60 characters")
    if base.variant_of_id is not None:
        raise InvalidCatalog("a variant cannot have variants of its own")
    if base.kind != "standard":
        raise InvalidCatalog("only a standard product can have variants")
    siblings = list(s.scalars(select(Product).where(Product.tenant_id == tenant_id, Product.variant_of_id == base.id)))
    if any((v.variant_label or "").lower() == label.lower() for v in siblings):
        raise Conflict("this product already has a variant with this name")
    if not sku:
        n = len(siblings) + 1
        while s.scalar(select(Product.id).where(Product.tenant_id == tenant_id,
                                                Product.sku == f"{base.sku}-V{n}")) is not None:
            n += 1
        sku = f"{base.sku}-V{n}"
    p, v = create_product(s, tenant_id, actor=actor, now=now, sku=sku, name=f"{base.name} · {label}"[:200],
                          base_price_cents=price_cents, group_id=base.group_id, tax_category=base.tax_category,
                          short_name=None, stock_mode="none", reason=f"variant: {label}",
                          prep_station=base.prep_station or "none")
    p.variant_of_id, p.variant_label = base.id, label
    s.flush()
    return p, v


def card_extras(s: Session, tenant_id: str, p: Product, now: datetime) -> dict:
    """The card's part about extras. A dish: what is offered with it and why (``product_id`` / ``group_id`` = where it
    was said). An extra: with what it is offered."""
    from . import extras

    rows, parents = extras.links(s, tenant_id), extras.group_parents(s, tenant_id)
    goods = {x.id: x for x in s.scalars(select(Product).where(
        Product.tenant_id == tenant_id, Product.id.in_({i for r in rows for i in (r.extra_id, r.product_id) if i})))}
    paths = group_paths(s, tenant_id)
    base = goods.get(p.variant_of_id) or (_product(s, tenant_id, p.variant_of_id) if p.variant_of_id else None)

    def row(r) -> dict:
        x = goods[r.extra_id]
        v = _latest_approved(s, tenant_id, x.id, None, now)
        return {"link_id": r.id, "id": x.id, "name": x.name, "active": x.active, "kind": x.kind, "price_cents": v.price_cents if v else
                x.price_cents if _legacy_applies(s, tenant_id, x) else None,
                "product_id": r.product_id, "group_id": r.group_id,
                "where": goods[r.product_id].name if r.product_id else paths.get(r.group_id, "")}
    if p.kind == extras.EXTRA:
        return {"with_it": [], "offered_with": [row(r) for r in rows if r.extra_id == p.id]}
    places = [("product", p.id), *([("product", base.id)] if base else [])]
    node, seen = p.group_id, set()
    while node is not None and node not in seen:
        seen.add(node)
        places.append(("group", node))
        node = parents.get(node)
    mine = {place: [] for place in places}
    for r in rows:
        place = ("product", r.product_id) if r.product_id else ("group", r.group_id)
        if place in mine and r.extra_id != p.id:
            mine[place].append(row(r))
    return {"with_it": [r for place in places for r in mine[place]],
            "offered_with": [row(r) for r in rows if r.extra_id == p.id]}


def add_extra(s: Session, tenant_id: str, product_id: int, *, actor: str, now: datetime, extra_id: int | None = None,
              name: str | None = None, price_cents: int | None = None, group_id: int | None = None) -> tuple[Product, PriceVersion | None]:
    """Offer an extra with this product, or (``group_id``) with every product of that group. A new one takes the
    dish's VAT and group; its price is a draft (four eyes). Saying the same again changes nothing."""
    from . import extras
    from .models import ProductExtra

    dish = _product(s, tenant_id, product_id)
    if dish.kind == extras.EXTRA:
        raise InvalidCatalog("an extra has no extras of its own")
    if group_id is not None:
        _group(s, tenant_id, group_id)
    _turn(s, tenant_id, "extras")
    rows, version = extras.links(s, tenant_id), None
    if extra_id is None:
        name = " ".join((name or "").split())
        if not name or len(name) > 60:
            raise InvalidCatalog("extra name is required, max 60 characters")
        here = {x["id"] for x in card_extras(s, tenant_id, dish, now)["with_it"]}
        if any(x.lower() == name.lower() for x in s.scalars(select(Product.name).where(Product.tenant_id == tenant_id, Product.id.in_(here)))):
            raise Conflict("this product already has an extra with this name")
        x, version = create_product(s, tenant_id, actor=actor, now=now, name=name, base_price_cents=price_cents or 0, kind=extras.EXTRA,
                                    group_id=dish.group_id, tax_category=dish.tax_category, prep_station="none", reason="lisand")
    else:
        x = _product(s, tenant_id, extra_id)
        if x.kind not in ("standard", extras.EXTRA) or x.id == dish.id or variant_children(s, tenant_id, x.id):
            raise InvalidCatalog("this product cannot be an extra")
    place = {"product_id": None, "group_id": group_id} if group_id is not None else {"product_id": dish.id, "group_id": None}
    if not any((r.extra_id, r.product_id, r.group_id) == (x.id, place["product_id"], place["group_id"]) for r in rows):
        s.add(ProductExtra(tenant_id=tenant_id, extra_id=x.id, **place))
        s.flush()
        emit_product(s, dish, now, "updated")               # the tills read their menu again
    return x, version


def variant_children(s: Session, tenant_id: str, product_id: int) -> bool:
    return s.scalar(select(Product.id).where(Product.tenant_id == tenant_id, Product.variant_of_id == product_id).limit(1)) is not None


def remove_extra(s: Session, tenant_id: str, link_id: int, *, now: datetime) -> dict:
    """No longer offered there. Open bills keep what they have; the extra itself and its sales stay."""
    from .models import ProductExtra

    r = s.scalar(select(ProductExtra).where(ProductExtra.tenant_id == tenant_id, ProductExtra.id == link_id))
    if r is None:
        raise NotFound(f"extra link {link_id} not found")
    was = {"extra": r.extra_id, "product": r.product_id, "group": r.group_id}
    s.delete(r)
    s.flush()
    emit_product(s, _product(s, tenant_id, was["extra"]), now, "updated")
    return was


def preview_product_change(s: Session, tenant_id: str, product_id: int) -> dict:
    """Open bills that hold the product (shown before deactivating it)."""
    n = s.scalar(select(func.count(func.distinct(Order.id))).join(OrderLine, OrderLine.order_id == Order.id)
                 .where(Order.tenant_id == tenant_id, Order.status.in_(("open", "partially_paid")),
                        OrderLine.product_id == product_id, OrderLine.quantity > 0))
    return {"open_orders": int(n or 0)}


def update_product(s: Session, tenant_id: str, product_id: int, *, now: datetime, expected_version: int,
                   fields: dict, barcodes: list[str] | None = None) -> Product:
    """Card fields only; prices never change here (propose_price). Optimistic
    lock on ``version``. Deactivating never touches stock (discovery L2)."""
    if "group_id" in fields or "active" in fields:
        _turn(s, tenant_id, "groups")
    p = _product(s, tenant_id, product_id)
    if "stock_mode" in fields:                             # as sell_item and set_recipe: the product, then its goods
        s.refresh(p, with_for_update={"key_share": True})
    if p.version != expected_version:
        raise Conflict("someone else changed this product; reload it")
    allowed = {"name", "short_name", "group_id", "kind", "tax_category", "description", "hidden_at_till",
               "active", "stock_mode", "prep_station", "discount_max_pct"}
    unknown = set(fields) - allowed
    if unknown:
        raise InvalidCatalog(f"unknown fields: {sorted(unknown)}")
    _validate(fields)
    target = fields.get("group_id", p.group_id)
    if target is not None and ("group_id" in fields or fields.get("active") is True):
        _active_group_path(groups_by_id(s, tenant_id), target)
    if "kind" in fields and (fields["kind"] == "open_price") != (p.kind == "open_price"):
        from .models import SaleLine
        if s.scalar(select(SaleLine.id).where(SaleLine.tenant_id == tenant_id, SaleLine.product_id == p.id).limit(1)):
            raise Conflict("this product has been sold: create a new product instead of switching it "
                           "to or from an open price (the sale history must keep its meaning)")
    was_active = p.active
    fields = dict(fields)
    if (mode := fields.pop("stock_mode", None)) is not None and mode != p.stock_mode:
        if mode == "item" and p.stock_item_id is None:
            raise InvalidCatalog("link the product to a stock item first (inventory, sell-item)")
        if mode == "recipe" and s.scalar(select(Recipe.id).where(Recipe.tenant_id == tenant_id,
                                                                 Recipe.product_id == p.id).limit(1)) is None:
            # its sales would have nothing to take, and the stock queue would stop at the first one (like F70)
            raise InvalidCatalog("write the recipe first (inventory, recipes)")
        from . import inventory

        if mode == "item":
            inventory._usable(s, tenant_id, [p.stock_item_id])
        elif mode == "recipe":
            inventory.recipe_usable(s, tenant_id, p.id, now.date())
        set_stock_mode(s, tenant_id, p, mode, p.stock_item_id, now)
    for k, v in fields.items():
        if k == "name":
            v = v.strip()[:200]
        if k == "prep_station":
            v = _station(v)
        setattr(p, k, v)
    if barcodes is not None:
        _set_barcodes(s, tenant_id, p.id, barcodes)
    p.version += 1
    change = "deactivated" if was_active and not p.active else "activated" if not was_active and p.active else "updated"
    emit_product(s, p, now, change)
    return p


# ------------------------------------------------------------------ price lists


def list_price_lists(s: Session, tenant_id: str) -> list[dict]:
    outlets: dict[int, list[dict]] = {}
    for loc in s.scalars(select(Location).where(Location.tenant_id == tenant_id).order_by(Location.name)):
        if loc.price_list_id is not None:
            outlets.setdefault(loc.price_list_id, []).append({"id": loc.id, "name": loc.name})
    return [{"id": pl.id, "name": pl.name, "active": pl.active, "outlets": outlets.get(pl.id, [])}
            for pl in s.scalars(select(PriceList).where(PriceList.tenant_id == tenant_id).order_by(PriceList.name))]


def create_price_list(s: Session, tenant_id: str, *, name: str) -> PriceList:
    name = (name or "").strip()
    if not name:
        raise InvalidCatalog("price list name is required")
    if s.scalar(select(PriceList.id).where(PriceList.tenant_id == tenant_id, PriceList.name == name)) is not None:
        raise Conflict(f"price list {name} already exists")
    pl = PriceList(tenant_id=tenant_id, name=name[:100], active=True)
    s.add(pl)
    s.flush()
    return pl


def assign_outlet(s: Session, tenant_id: str, *, location_id: int, price_list_id: int | None, now: datetime,
                  actor: str) -> Location:
    """Point an outlet at a price list (or back to base prices). Only approved
    versions are ever effective, so this switches between approved prices."""
    loc = s.scalar(select(Location).where(Location.tenant_id == tenant_id, Location.id == location_id))
    if loc is None:
        raise NotFound(f"outlet {location_id} not found")
    if price_list_id is not None and s.scalar(select(PriceList.id).where(
            PriceList.tenant_id == tenant_id, PriceList.id == price_list_id)) is None:
        raise NotFound(f"price list {price_list_id} not found")
    loc.price_list_id = price_list_id
    events.emit(s, tenant_id=tenant_id, type="pricing.outlet.changed",
                payload={"location_id": loc.id, "price_list_id": price_list_id, "changed_by": actor},
                aggregate_type="location", aggregate_id=str(loc.id), aggregate_version=1, now=now,
                location_id=loc.id)
    return loc


# ------------------------------------------------------------------ price versions


def version_out(v: PriceVersion) -> dict:
    return {"id": v.id, "product_id": v.product_id, "price_list_id": v.price_list_id, "price_cents": v.price_cents,
            "follows_base": bool(v.follows_base), "valid_from": v.valid_from.isoformat(), "status": v.status, "reason": v.reason,
            "created_by": v.created_by, "created_at": v.created_at.isoformat(), "decided_by": v.decided_by,
            "decided_at": v.decided_at.isoformat() if v.decided_at else None, "decision_note": v.decision_note}


def propose_price(s: Session, tenant_id: str, *, actor: str, now: datetime, product_id: int,
                  price_list_id: int | None, price_cents: int | None, valid_from: datetime | None = None,
                  reason: str | None = None, follows_base: bool = False) -> PriceVersion:
    p = _product(s, tenant_id, product_id)
    if follows_base and (price_list_id is None or price_cents is not None):
        raise InvalidCatalog("only a price list goes back to the base price, and then it has no price of its own")
    if price_list_id is None and price_cents is None:
        raise InvalidCatalog("the base price cannot be 'not sold'; deactivate the product instead")
    if price_list_id is not None and s.scalar(select(PriceList.id).where(
            PriceList.tenant_id == tenant_id, PriceList.id == price_list_id)) is None:
        raise NotFound(f"price list {price_list_id} not found")
    if price_cents is not None and not (0 <= price_cents <= MAX_PRICE_CENTS):
        raise InvalidCatalog("price must be between 0 and 100 000 €")
    v = PriceVersion(id=str(uuid.uuid4()), tenant_id=tenant_id, product_id=p.id, price_list_id=price_list_id,
                     price_cents=price_cents, follows_base=follows_base, valid_from=valid_from or now, status="draft",
                     reason=(reason or None) and reason[:200], created_by=actor, created_at=now)
    s.add(v)
    s.flush()
    return v


# ------------------------------------------------------------------ prices by place


def _tills(s: Session, tenant_id: str) -> dict[int, list[Device]]:
    """The tills of each place that sell from a database of their own: they take prices over by themselves."""
    out: dict[int, list[Device]] = {}
    for d in s.scalars(select(Device).where(Device.tenant_id == tenant_id, Device.revoked_at.is_(None),
                                            Device.goods_at.is_not(None)).order_by(Device.name, Device.id)):
        out.setdefault(d.location_id, []).append(d)
    return out


def place_prices(s: Session, tenant_id: str, p: Product, now: datetime) -> list[dict]:
    """What the product costs at every place, why, what comes next, and which tills have not heard of it yet.
    Places that share a price list share its prices: they are one row, so nobody changes another place unknowingly."""
    names = {pl.id: pl.name for pl in s.scalars(select(PriceList).where(PriceList.tenant_id == tenant_id))}
    rows: dict[str, dict] = {}
    tills = _tills(s, tenant_id)
    for loc in s.scalars(select(Location).where(Location.tenant_id == tenant_id).order_by(Location.name, Location.id)):
        key = f"place-{loc.id}" if loc.price_list_id is None else f"list-{loc.price_list_id}"
        if key not in rows:
            cents, source, _ = usual(s, tenant_id, p, loc.id, now)
            rows[key] = {"price_list_id": loc.price_list_id, "list_name": names.get(loc.price_list_id), "places": [],
                         "price_cents": cents, "own": source == "list", "late_tills": []}
        rows[key]["places"].append({"id": loc.id, "name": loc.name})
        lists = [PriceVersion.price_list_id.is_(None)] + ([PriceVersion.price_list_id == loc.price_list_id] if loc.price_list_id else [])
        told = s.scalar(select(func.max(PriceVersion.decided_at)).where(
            PriceVersion.tenant_id == tenant_id, PriceVersion.product_id == p.id, PriceVersion.status == "approved", or_(*lists)))
        rows[key]["late_tills"] += [{"name": d.name, "place": loc.name, "goods_at": d.goods_at.isoformat()}
                                    for d in tills.get(loc.id, []) if told is not None and d.goods_at < told]
    for pid, name in names.items():
        if f"list-{pid}" not in rows:                      # prices prepared before a place opens
            v = _latest_approved(s, tenant_id, p.id, pid, now)
            own = v is not None and not v.follows_base
            rows[f"list-{pid}"] = {"price_list_id": pid, "list_name": name, "places": [], "own": own, "late_tills": [],
                                   "price_cents": v.price_cents if own else usual(s, tenant_id, p, None, now)[0]}
    for key, row in rows.items():
        v = s.scalar(select(PriceVersion).where(
            PriceVersion.tenant_id == tenant_id, PriceVersion.product_id == p.id, PriceVersion.status == "approved",
            PriceVersion.valid_from > now, PriceVersion.price_list_id == row["price_list_id"])
            .order_by(PriceVersion.valid_from).limit(1)) if row["price_list_id"] else None
        row["key"] = key
        row["next"] = {"price_cents": v.price_cents, "follows_base": bool(v.follows_base),
                       "valid_from": v.valid_from.isoformat()} if v else None
    return list(rows.values())


def _new_list(s: Session, tenant_id: str, name: str) -> PriceList:
    """A price list named after its place; "Sadam 2" when the name is taken."""
    taken = {x.lower() for x in s.scalars(select(PriceList.name).where(PriceList.tenant_id == tenant_id))}
    n, free = 1, name[:100]
    while free.lower() in taken:
        n += 1
        free = f"{name[:95]} {n}"
    return create_price_list(s, tenant_id, name=free)


def own_list(s: Session, tenant_id: str, location_id: int, *, actor: str, now: datetime) -> PriceList:
    """The price list that only this place uses. Making one changes no price at any moment, past or future: a place
    without a list gets an empty one (base prices go on), a place that shares one gets a copy of every decided price."""
    _turn(s, tenant_id, "prices")
    loc = s.scalar(select(Location).where(Location.tenant_id == tenant_id, Location.id == location_id)
                   .with_for_update().execution_options(populate_existing=True))
    if loc is None:
        raise NotFound(f"outlet {location_id} not found")
    old = loc.price_list_id
    if old is not None:
        if s.scalar(select(func.count(Location.id)).where(Location.tenant_id == tenant_id, Location.price_list_id == old)) == 1:
            return s.get(PriceList, old)
        if s.scalar(select(func.count(PriceVersion.id)).where(PriceVersion.tenant_id == tenant_id, PriceVersion.price_list_id == old,
                                                              PriceVersion.status == "draft")):
            raise Conflict("prices of the shared list wait for a decision; decide them first")
    pl = _new_list(s, tenant_id, loc.name)
    if old is not None:
        for v in list(s.scalars(select(PriceVersion).where(PriceVersion.tenant_id == tenant_id, PriceVersion.price_list_id == old,
                                                           PriceVersion.status == "approved"))):
            s.add(PriceVersion(id=str(uuid.uuid4()), tenant_id=tenant_id, product_id=v.product_id, price_list_id=pl.id,
                               price_cents=v.price_cents, follows_base=v.follows_base, valid_from=v.valid_from, status="approved",
                               reason=v.reason, created_by=v.created_by, created_at=v.created_at, decided_by=v.decided_by,
                               decided_at=v.decided_at, decision_note=v.decision_note))
        s.flush()
    assign_outlet(s, tenant_id, location_id=loc.id, price_list_id=pl.id, now=now, actor=actor)
    return pl


def _only_theirs(s: Session, tenant_id: str, wanted: list[dict], places: frozenset) -> None:
    """Owner 28.12: the manager of a place may propose what that place charges, and nothing that reaches further:
    not the base price, not another place, not a price list that another place uses too or that nobody uses."""
    for w in wanted:
        if w.get("price_list_id") is not None:
            used_at = set(s.scalars(select(Location.id).where(Location.tenant_id == tenant_id,
                                                              Location.price_list_id == w["price_list_id"])))
        else:
            used_at = {w["location_id"]} if w.get("location_id") is not None else set()
        if not used_at or not used_at <= places:
            raise Forbidden("the manager of a place proposes prices of the own place only")


def propose_product_prices(s: Session, tenant_id: str, product_id: int, wanted: list[dict], *, actor: str, now: datetime,
                           valid_from: datetime | None = None, reason: str | None = None,
                           places: frozenset | None = None) -> list[PriceVersion]:
    """Several prices of one product, all or none. Each of ``wanted`` is for the base (neither id), for a list
    (``price_list_id``) or for a place that has no list yet (``location_id``), and says ``price_cents``, "not sold"
    (None) or ``follows_base``. The person's own waiting proposal for the same place is replaced; another person's
    must be decided first. Nothing here changes what a till charges: that takes the second person's approval.
    ``places``: the places of a place manager; None = the whole company."""
    _turn(s, tenant_id, "prices")
    if places is not None:
        _only_theirs(s, tenant_id, wanted, places)
    p = _product(s, tenant_id, product_id)
    out: list[PriceVersion] = []
    seen: set[int | None] = set()
    for w in wanted:
        list_id = w.get("price_list_id")
        if w.get("location_id") is not None:
            if list_id is not None:
                raise InvalidCatalog("a price is for a list or for a place, not for both")
            loc = s.scalar(select(Location).where(Location.tenant_id == tenant_id, Location.id == w["location_id"])
                           .execution_options(populate_existing=True))
            if loc is None:
                raise NotFound(f"outlet {w['location_id']} not found")
            if loc.price_list_id is not None:                # somebody gave it a list after this page was opened
                raise Conflict("the place has got a price list meanwhile; open the product again")
            list_id = own_list(s, tenant_id, loc.id, actor=actor, now=now).id
        if list_id in seen:
            raise InvalidCatalog("the same price is there twice")
        seen.add(list_id)
        start = valid_from or now
        for v in s.scalars(select(PriceVersion).where(
                PriceVersion.tenant_id == tenant_id, PriceVersion.product_id == p.id, PriceVersion.status == "draft",
                PriceVersion.price_list_id.is_(None) if list_id is None else PriceVersion.price_list_id == list_id)
                .with_for_update()).all():
            if max(v.valid_from, now) != max(start, now):
                continue                                       # today's price and next month's are two decisions
            if v.created_by != actor:
                raise Conflict("another person's proposal for this price waits for a decision")
            reject_price(s, tenant_id, v.id, actor=actor, now=now, note="asendatud uue ettepanekuga", withdraw=True)
        out.append(propose_price(s, tenant_id, actor=actor, now=now, product_id=p.id, price_list_id=list_id,
                                 price_cents=w.get("price_cents"), follows_base=bool(w.get("follows_base")),
                                 valid_from=valid_from, reason=reason))
    return out


def _draft(s: Session, tenant_id: str, version_id: str) -> PriceVersion:
    v = s.scalar(select(PriceVersion).where(PriceVersion.tenant_id == tenant_id, PriceVersion.id == version_id)
                 .with_for_update())
    if v is None:
        raise NotFound(f"price version {version_id} not found")
    if v.status != "draft":
        raise Conflict(f"this price was already {v.status}")
    return v


def preview_price(s: Session, tenant_id: str, version_id: str, now: datetime, *, day_of: Callable[[datetime], date]) -> dict:
    """Impact before approving: the price each outlet charges now vs after."""
    v = s.scalar(select(PriceVersion).where(PriceVersion.tenant_id == tenant_id, PriceVersion.id == version_id))
    if v is None:
        raise NotFound(f"price version {version_id} not found")
    p = _product(s, tenant_id, v.product_id)
    effective = max(v.valid_from, now)
    after = usual(s, tenant_id, p, None, effective)[0] if v.follows_base else v.price_cents
    rows = []
    for loc in s.scalars(select(Location).where(Location.tenant_id == tenant_id).order_by(Location.name)):
        before, src, _ = usual(s, tenant_id, p, loc.id, effective)
        affected = (v.price_list_id is None and src in ("base", "legacy", "none")) or \
            (v.price_list_id is not None and loc.price_list_id == v.price_list_id)
        rows.append({"location_id": loc.id, "outlet": loc.name, "before_cents": before,
                     "after_cents": after if affected else before, "affected": affected})
    rate = tax_rate_for(s, p.tax_category, day_of(effective))        # the day the till will sell it on
    return {"version": version_out(v), "product": _product_out(p), "effective_from": effective.isoformat(),
            "vat_rate_bp": rate, "outlets": rows, **preview_product_change(s, tenant_id, p.id)}


def approve_price(s: Session, tenant_id: str, version_id: str, *, approver: str, now: datetime,
                  note: str | None = None) -> PriceVersion:
    v = _draft(s, tenant_id, version_id)
    if approver == v.created_by:
        raise FourEyes("four eyes: the person who proposed a price cannot approve it")
    if v.valid_from < now:  # never back-date: history already sold at the old price
        v.valid_from = now
    p = _product(s, tenant_id, v.product_id)
    if v.price_list_id is None and _legacy_applies(s, tenant_id, p):
        # First base price of a pre-P1-1a product: write down what it sold at
        # until now, so every past sale still matches a version (R14).
        s.add(PriceVersion(id=str(uuid.uuid4()), tenant_id=tenant_id, product_id=p.id, price_list_id=None,
                           price_cents=p.price_cents, valid_from=LEGACY_FROM, status="approved",
                           reason="hind enne hinnaversioone (P1-1a)", created_by="system:legacy", created_at=now,
                           decided_by="system:legacy", decided_at=now))
        s.flush()
    v.status, v.decided_by, v.decided_at, v.decision_note = "approved", approver, now, (note or None)
    seq = s.scalar(select(func.count(PriceVersion.id)).where(
        PriceVersion.tenant_id == tenant_id, PriceVersion.product_id == p.id, PriceVersion.status == "approved"))
    s.flush()
    events.emit(s, tenant_id=tenant_id, type="pricing.price.published",
                payload={"version_id": v.id, "product_id": p.id, "sku": p.sku, "price_list_id": v.price_list_id,
                         "price_cents": v.price_cents, "follows_base": bool(v.follows_base), "valid_from": v.valid_from.isoformat(),
                         "proposed_by": v.created_by, "approved_by": approver},
                aggregate_type="product_price", aggregate_id=str(p.id), aggregate_version=int(seq or 1), now=now)
    return v


def approve_prices(s: Session, tenant_id: str, version_ids: list[str], *, approver: str, now: datetime,
                   note: str | None = None) -> list[PriceVersion]:
    """Several proposals at once, all or none: each by the rules of ``approve_price``."""
    ids = sorted(set(version_ids))                       # one order for everybody: no deadlock
    rows = s.execute(select(PriceVersion.product_id, PriceVersion.price_list_id).where(
        PriceVersion.tenant_id == tenant_id, PriceVersion.id.in_(ids))).all()
    if len(set(rows)) != len(rows):
        raise Conflict("two proposals for the price of the same product: decide them one by one")
    return [approve_price(s, tenant_id, i, approver=approver, now=now, note=note) for i in ids]


def reject_price(s: Session, tenant_id: str, version_id: str, *, actor: str, now: datetime,
                 note: str | None = None, withdraw: bool = False) -> PriceVersion:
    """Reject (a reviewer) or withdraw (the proposer). Nothing is published."""
    v = _draft(s, tenant_id, version_id)
    if withdraw and actor != v.created_by:
        raise Forbidden("only the proposer can withdraw a draft; reject it instead")
    v.status = "withdrawn" if withdraw else "rejected"
    v.decided_by, v.decided_at, v.decision_note = actor, now, (note or None)
    return v


def pending_prices(s: Session, tenant_id: str, *, now: datetime, viewer: str) -> list[dict]:
    """``current_cents``: what the same list charges now (None: nothing). ``own``: the viewer may not approve it."""
    names = dict(s.execute(select(Product.id, Product.name).where(Product.tenant_id == tenant_id)).all())
    lists = dict(s.execute(select(PriceList.id, PriceList.name).where(PriceList.tenant_id == tenant_id)).all())
    from .models import Staff   # who proposed it, by name (the approver must know who the other person is)

    people = dict(s.execute(select(Staff.id, Staff.display_name).where(Staff.tenant_id == tenant_id)).all())
    drafts = sorted(s.scalars(select(PriceVersion).where(PriceVersion.tenant_id == tenant_id,
                                                         PriceVersion.status == "draft")),
                    key=lambda v: (v.created_at, names.get(v.product_id, "").lower(), v.id))   # a file: all at one moment
    prices = {i: current_prices(s, tenant_id, now, i) for i in {None, *(v.price_list_id for v in drafts)}}
    at = {pl["id"]: [o["name"] for o in pl["outlets"]] for pl in list_price_lists(s, tenant_id)}
    return [{**version_out(v), "product_name": names.get(v.product_id), "own": v.created_by == viewer,
             "current_cents": prices[v.price_list_id].get(v.product_id), "base_cents": prices[None].get(v.product_id),
             "places": at.get(v.price_list_id, []),
             "created_by_name": people.get(v.created_by, v.created_by),
             "price_list_name": lists.get(v.price_list_id) if v.price_list_id else "Põhihind"}
            for v in drafts]


def list_outlets(s: Session, tenant_id: str) -> list[dict]:
    return [{"id": loc.id, "code": loc.code, "name": loc.name, "price_list_id": loc.price_list_id}
            for loc in s.scalars(select(Location).where(Location.tenant_id == tenant_id).order_by(Location.name))]
