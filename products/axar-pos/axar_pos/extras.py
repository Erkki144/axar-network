"""Paid extras ("lisandid", owner 29.12): bacon on a burger, a double shot in a coffee.

An extra is a product of its own: own price (four eyes), VAT, stock and place in the reports. Office says with
which product or product group it is offered. On a bill it is not a line but a part of the dish's line, so it
goes wherever the dish goes: another table, a split, a void, the kitchen. When the bill is priced or sold, every
extra becomes a line of its own right after its dish (``services.with_extras``); from there on it is an ordinary
sale line for VAT, stock, refunds, reports and a till without connection.

A product of kind ``extra`` is sold only with a dish and has no button of its own. An ordinary product (a sauce
that is also sold alone) can be an extra too.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Product, ProductExtra, ProductGroup
from .services import DomainError

EXTRA = "extra"
MAX_EXTRAS = 10          # on one dish


class ExtraRefused(DomainError):
    status_code = 422
    code = "extra_refused"


@dataclass(frozen=True)
class Extra:
    """One extra of a bill line, as it was when it was put there. The same one twice = two of them."""
    product_id: int
    name: str
    held_price_cents: int | None = None
    priced_at: datetime | None = None
    pct: int | None = None      # its own discount when its limit is smaller than the dish's (0 = none); None = the dish's


def dump(extras: list[Extra]) -> str | None:
    rows = [[x.product_id, x.name, x.held_price_cents, x.priced_at.isoformat() if x.priced_at else None,
             *([] if x.pct is None else [x.pct])]
            for x in sorted(extras, key=lambda x: x.product_id)]
    return json.dumps(rows, ensure_ascii=False) if rows else None


def load(raw: str | None) -> list[Extra]:
    return [Extra(i, n, c, datetime.fromisoformat(at) if at else None, *pct) for i, n, c, at, *pct in json.loads(raw)] if raw else []


def ids(raw: str | None) -> tuple[int, ...]:
    return tuple(x.product_id for x in load(raw))


def words(names: list[str]) -> str | None:
    """What the kitchen reads under the dish: "+ Peekon, + 2 × Juust"."""
    return ", ".join(f"+ {n} × {name}" if n > 1 else f"+ {name}" for name, n in Counter(names).items()) or None


def on_line(raw: str | None) -> str | None:
    return words([x.name for x in load(raw)])


def links(s: Session, tenant_id: str) -> list[ProductExtra]:
    return list(s.scalars(select(ProductExtra).where(ProductExtra.tenant_id == tenant_id).order_by(ProductExtra.id)))


def offered(products: list[Product], rows: list[ProductExtra], parents: dict[int, int | None]) -> dict[int, list[int]]:
    """{product id: extras offered with it}: its own first, then its base product's, then its groups', nearest first."""
    of_product: dict[int, list[int]] = {}
    of_group: dict[int, list[int]] = {}
    for r in rows:
        (of_product if r.product_id is not None else of_group).setdefault(r.product_id or r.group_id, []).append(r.extra_id)
    out = {}
    for p in products:
        if p.kind == EXTRA:
            continue
        found = of_product.get(p.id, []) + (of_product.get(p.variant_of_id, []) if p.variant_of_id else [])
        node, seen = p.group_id, set()
        while node is not None and node not in seen:
            seen.add(node)
            found = found + of_group.get(node, [])
            node = parents.get(node)
        if found := [x for x in dict.fromkeys(found) if x != p.id]:
            out[p.id] = found
    return out


def group_parents(s: Session, tenant_id: str) -> dict[int, int | None]:
    return dict(s.execute(select(ProductGroup.id, ProductGroup.parent_id).where(ProductGroup.tenant_id == tenant_id)).all())


def require_offered(s: Session, tenant_id: str, wanted: list[tuple[int, int, tuple[int, ...]]]) -> None:
    """``[(product, quantity, extras)]`` as a till wants to sell it now."""
    with_some = {pid for pid, _q, xs in wanted if xs}
    goods = {p.id: p for p in s.scalars(select(Product).where(
        Product.tenant_id == tenant_id, Product.id.in_({pid for pid, _q, _x in wanted})))}
    alone = [p.name for p in goods.values() if p.kind == EXTRA]
    if alone:
        raise ExtraRefused("sold only with a dish: " + ", ".join(sorted(alone)))
    if not with_some:
        return
    can = offered([goods[pid] for pid in with_some if pid in goods], links(s, tenant_id), group_parents(s, tenant_id))
    for pid, quantity, xs in wanted:
        if len(xs) > MAX_EXTRAS or any(quantity * n > 999 for n in Counter(xs).values()):
            raise ExtraRefused(f"at most {MAX_EXTRAS} extras on one item")
        if set(xs) - set(can.get(pid, [])):
            raise ExtraRefused("this extra is not offered with this item")
