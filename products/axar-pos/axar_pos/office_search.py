"""One search box over the whole office (owner 27.12: everything easy to reach).

Only names and codes, a few of each kind, and only what the person may open: the answer leads to a view
which checks the rights again. Read only.
"""

from __future__ import annotations

from sqlalchemy import case, exists, func, select
from sqlalchemy.orm import Session

from .models import Item, ItemPack, Location, Product, ProductBarcode, Register, Staff
from .search_text import folded, literal_contains

LEAST = 2              # letters; one letter would find almost everything
EACH = 6               # rows of one kind: more is a list, and every list has its own search


def _match(s: Session, part: str, *columns):
    found = [literal_contains(s, c, part) for c in columns]
    out = found[0]
    for x in found[1:]:
        out = out | x
    return out


def _best(s: Session, part: str, name, *codes):
    """The exact code first, then names that begin with it, then the rest."""
    begins = folded(s, name, part).startswith(part, autoescape=True)
    exact = [(folded(s, c, part) == part, 0) for c in codes]
    return case(*exact, (begins, 1), else_=2)


def search(s: Session, tenant_id: str, text: str, places: set[int] | None) -> dict:
    """``places``: None = the whole company, else the manager's own places."""
    part = text.strip().lower()
    out: dict[str, list] = {"products": [], "items": [], "people": [], "places": [], "registers": []}
    if len(part) < LEAST:
        return out

    barcode = exists().where(ProductBarcode.product_id == Product.id, ProductBarcode.tenant_id == tenant_id,
                             ProductBarcode.code == part)
    out["products"] = [
        {"id": p.id, "sku": p.sku, "name": p.name, "active": p.active} for p in s.scalars(
            select(Product).where(Product.tenant_id == tenant_id, _match(s, part, Product.name, Product.sku) | barcode)
            .order_by(Product.active.desc(), case((barcode, 0), else_=1), _best(s, part, Product.name, Product.sku),
                      func.lower(Product.name), Product.id).limit(EACH))]

    pack = exists().where(ItemPack.item_id == Item.id, ItemPack.tenant_id == tenant_id, ItemPack.barcode == part)
    out["items"] = [
        {"id": i.id, "sku": i.sku, "name": i.name, "active": i.active} for i in s.scalars(
            select(Item).where(Item.tenant_id == tenant_id, _match(s, part, Item.name, Item.sku) | pack)
            .order_by(Item.active.desc(), case((pack, 0), else_=1), _best(s, part, Item.name, Item.sku),
                      func.lower(Item.name), Item.id).limit(EACH))]

    if places is None:                     # the list of people is for the whole company's manager only (F117)
        out["people"] = [{"id": x.id, "name": x.display_name, "active": x.active} for x in s.scalars(
            select(Staff).where(Staff.tenant_id == tenant_id, _match(s, part, Staff.display_name))
            .order_by(Staff.active.desc(), _best(s, part, Staff.display_name), func.lower(Staff.display_name), Staff.id)
            .limit(EACH))]

    here = select(Location).where(Location.tenant_id == tenant_id, _match(s, part, Location.name, Location.code))
    tills = (select(Register, Location.name).join(Location, Location.id == Register.location_id)
             .where(Register.tenant_id == tenant_id, _match(s, part, Register.name, Register.code)))
    if places is not None:
        here, tills = here.where(Location.id.in_(places)), tills.where(Register.location_id.in_(places))
    out["places"] = [{"id": x.id, "code": x.code, "name": x.name} for x in s.scalars(
        here.order_by(_best(s, part, Location.name, Location.code), func.lower(Location.name), Location.id).limit(EACH))]
    out["registers"] = [{"id": r.id, "code": r.code, "name": r.name, "place": place} for r, place in s.execute(
        tills.order_by(_best(s, part, Register.name, Register.code), func.lower(Register.name), Register.id).limit(EACH))]
    return out
