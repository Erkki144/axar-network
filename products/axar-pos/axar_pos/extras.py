"""Paid extras ("lisandid", owner 08.12 "variandid + lisandid"): "+ Kaerapiim 0,50" on one coffee.

An extra is a product of its own: its price needs two people, it has its own VAT, recipe and stock. The office
says which products it is offered with. On a bill it belongs to its line exactly as the kitchen note does, so a
line is split, merged, moved and voided together with its extras. On the receipt every extra is a sale line of
its own (``SaleLine.extra_of``), so VAT, stock, refunds and reports count it like any other product. The kitchen
reads the extras in the note of the item they go into; an extra never makes a ticket line of its own."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .models import Product, ProductExtra
from .services import Conflict, DomainError, NotFound

MAX_ON_LINE = 10
MAX_OFFERED = 30


class NotOffered(DomainError):
    status_code = 422
    code = "extra_not_offered"


@dataclass(frozen=True)
class Extra:
    """One of it goes with every unit of the line. ``held_price_cents`` / ``priced_at``: F62, as on the line."""
    product_id: int
    held_price_cents: int | None = None
    priced_at: datetime | None = None
    name: str = ""


def load(text: str | None) -> tuple[Extra, ...]:
    return tuple(Extra(x["id"], x["cents"], datetime.fromisoformat(x["at"]) if x["at"] else None, x["name"])
                 for x in json.loads(text)) if text else ()


def dump(extras) -> str | None:
    return json.dumps([{"id": x.product_id, "cents": x.held_price_cents, "at": x.priced_at and x.priced_at.isoformat(),
                        "name": x.name} for x in extras], ensure_ascii=False) if extras else None


def ids(text: str | None) -> tuple[int, ...]:
    return tuple(x.product_id for x in load(text))


def kitchen_note(names, note: str | None) -> str | None:
    """What the cook reads under the item: "+ Kaerapiim + Siirup · ilma suhkruta"."""
    return " · ".join(x for x in (" ".join(f"+ {n[:40]}" for n in names), note) if x) or None


def line_note(ln) -> str | None:
    """The kitchen note of a bill line, the same text each time: the ticket is found again by it."""
    return kitchen_note([x.name for x in load(ln.extras)], ln.note)


# ------------------------------------------------------------------ what is offered


def offered(s: Session, tenant_id: str, products) -> dict[int, list[int]]:
    """{product id: its extras in order}. A variant has those of its base and its own."""
    products = list(products)
    wanted = {p.id for p in products} | {p.variant_of_id for p in products if p.variant_of_id is not None}
    rows: dict[int, list[int]] = {}
    for pid, xid in s.execute(select(ProductExtra.product_id, ProductExtra.extra_id).where(
            ProductExtra.tenant_id == tenant_id, ProductExtra.product_id.in_(wanted))
            .order_by(ProductExtra.product_id, ProductExtra.sort, ProductExtra.extra_id)):
        rows.setdefault(pid, []).append(xid)
    return {p.id: list(dict.fromkeys(rows.get(p.variant_of_id, []) + rows.get(p.id, []))) for p in products}


def require(s: Session, tenant_id: str, chosen: dict[int, set[int]]) -> None:
    """Refuse an extra the office does not offer with this product. ``chosen``: {product id: extra ids}."""
    chosen = {pid: xs for pid, xs in chosen.items() if xs}
    if not chosen:
        return
    products = list(s.scalars(select(Product).where(Product.tenant_id == tenant_id, Product.id.in_(chosen))))
    may = offered(s, tenant_id, products)
    if any(xs - set(may.get(pid, ())) for pid, xs in chosen.items()):
        raise NotOffered("this extra is not offered with this product")


def save(s: Session, tenant_id: str, product_id: int, extra_ids: list[int]) -> tuple[list[int], list[int]]:
    """The extras offered with a product, in this order. Returns (before, after); no commit."""
    p = s.scalar(select(Product).where(Product.id == product_id, Product.tenant_id == tenant_id).with_for_update())
    if p is None:
        raise NotFound(f"product {product_id} not found")
    if len(set(extra_ids)) != len(extra_ids) or product_id in extra_ids:
        raise Conflict("an extra is listed twice, or the product is its own extra")
    found = {x.id: x for x in s.scalars(select(Product).where(Product.tenant_id == tenant_id, Product.id.in_(extra_ids)))}
    bases = set(s.scalars(select(Product.variant_of_id).where(Product.tenant_id == tenant_id,
                                                              Product.variant_of_id.in_(extra_ids))))
    before = list(s.scalars(select(ProductExtra.extra_id).where(
        ProductExtra.tenant_id == tenant_id, ProductExtra.product_id == product_id).order_by(ProductExtra.sort)))
    for x in extra_ids:
        if x not in found:
            raise NotFound(f"product {x} not found")
        if x not in before and (found[x].kind != "standard" or not found[x].active or x in bases):
            raise Conflict("only a product with one price of its own can be an extra")
    s.execute(delete(ProductExtra).where(ProductExtra.tenant_id == tenant_id, ProductExtra.product_id == product_id))
    s.add_all(ProductExtra(tenant_id=tenant_id, product_id=product_id, extra_id=x, sort=i) for i, x in enumerate(extra_ids))
    s.flush()
    return before, extra_ids
