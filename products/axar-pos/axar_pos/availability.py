"""Sold-out marks ("otsas") and open-price products ("vaba summa").

Sold out: a cashier marks a product sold out at the till's place; every till
of that place then shows it greyed out and the server refuses to put MORE of
it on a sale or bill (a bill that already holds it can still be paid). One row
while sold out; making it available again deletes the row. No money.

Open price: a product of kind ``open_price`` has no fixed price. The cashier
types the amount (e.g. "other goods 24 %"); the server takes it only for such
a product, only from 0,01 EUR to the POS limit (owner decision: limits are set
in the POS settings), and computes VAT itself.
"""

from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import auth, events
from .models import PosSettings, Product, ProductAvailability
from .services import Conflict, DomainError, NotFound

OPEN_PRICE = "open_price"
DEFAULT_OPEN_PRICE_MAX_CENTS = 20000          # 200,00 EUR
OPEN_PRICE_CEILING_CENTS = 10_000_000         # hard technical ceiling for the setting


class SoldOut(Conflict):
    code = "sold_out"


class OpenPriceRequired(DomainError):
    status_code = 422
    code = "open_price_required"


class OpenPriceOverLimit(DomainError):
    status_code = 422
    code = "open_price_over_limit"


class PriceNotEditable(DomainError):
    status_code = 422
    code = "price_not_editable"


# ---------------------------------------------------------------- open price


def open_price_limit(s: Session, tenant_id: str) -> int:
    row = s.get(PosSettings, tenant_id)
    return row.open_price_max_cents if row and row.open_price_max_cents else DEFAULT_OPEN_PRICE_MAX_CENTS


def check_open_price(s: Session, tenant_id: str, p: Product, unit_price_cents: int | None) -> int | None:
    """The unit price to use for this line, or None = the product's own price."""
    if p.kind != OPEN_PRICE:
        if unit_price_cents is not None:
            raise PriceNotEditable(f"{p.name}: the price is fixed; only an open-price product takes an amount")
        return None
    if unit_price_cents is None or unit_price_cents < 1:
        raise OpenPriceRequired(f"{p.name}: type the amount (open-price product)")
    limit = open_price_limit(s, tenant_id)
    if unit_price_cents > limit:
        raise OpenPriceOverLimit(f"{p.name}: {unit_price_cents} cents is over the limit {limit} set in the POS settings")
    return unit_price_cents


# ----------------------------------------------------------------- sold out


def sold_out_ids(s: Session, tenant_id: str, location_id: int | None) -> set[int]:
    if location_id is None:
        return set()
    return set(s.scalars(select(ProductAvailability.product_id).where(
        ProductAvailability.tenant_id == tenant_id, ProductAvailability.location_id == location_id)))


class VariantRequired(DomainError):
    """Owner 08.12: "Latte" has variants (milk): the till must say which one."""
    status_code = 422
    code = "variant_required"


def require_available(s: Session, tenant_id: str, location_id: int | None, product_ids,
                       at: datetime | None = None) -> None:
    from datetime import timezone

    from . import catalog
    ids = set(product_ids)
    if catalog.variant_bases(s, tenant_id, location_id, ids, at or datetime.now(timezone.utc)):
        raise VariantRequired("choose a variant: this product is sold as its variants")
    gone = sold_out_ids(s, tenant_id, location_id) & ids
    if gone:
        names = sorted(s.scalars(select(Product.name).where(Product.id.in_(gone))))
        raise SoldOut("sold out here: " + ", ".join(names))


def set_sold_out(s: Session, *, tenant_id: str, location_id: int, product_id: int, sold_out: bool, actor: str,
                 now: datetime, device_id: str | None = None, session_id: str | None = None) -> bool:
    p = s.scalar(select(Product).where(Product.id == product_id, Product.tenant_id == tenant_id,
                                       Product.active.is_(True)))
    if p is None:
        raise NotFound(f"product {product_id} not found")
    current = s.scalar(select(ProductAvailability).where(
        ProductAvailability.tenant_id == tenant_id, ProductAvailability.location_id == location_id,
        ProductAvailability.product_id == product_id))
    if sold_out and current is None:
        s.add(ProductAvailability(tenant_id=tenant_id, location_id=location_id, product_id=product_id,
                                  sold_out_at=now, sold_out_by=actor))
    elif not sold_out and current is not None:
        s.execute(delete(ProductAvailability).where(ProductAvailability.id == current.id))
    else:
        return sold_out                     # already so: nothing to change, nothing to log
    auth.audit(s, now, "product.sold_out" if sold_out else "product.available", "ok", tenant_id=tenant_id,
               staff_id=actor, device_id=device_id, session_id=session_id,
               detail=json.dumps({"product_id": p.id, "sku": p.sku, "location_id": location_id}))
    # The other tills of the place read their menu again (F79). There is no row version: the time orders the marks.
    events.emit(s, tenant_id=tenant_id, type="catalog.availability.changed",
                payload={"product_id": p.id, "location_id": location_id, "sold_out": sold_out},
                aggregate_type="product", aggregate_id=str(p.id), aggregate_version=int(now.timestamp()), now=now,
                location_id=location_id)
    try:
        s.commit()
    except Exception:                       # a concurrent identical mark: the result is the same
        s.rollback()
    return sold_out
