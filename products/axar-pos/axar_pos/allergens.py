"""The 14 allergens of EU 1169/2011: a person marks them on goods, an offer gets them from its recipe.

Nothing is guessed. Goods nobody has checked (NULL) are not the same as goods with none (""): an offer that takes
unchecked goods names them, and is never shown as free of allergens.
"""

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import inventory
from .inventory import Conflict, InvalidInventory
from .models import Item, Product

CODES = ("gluten", "crustaceans", "eggs", "fish", "peanuts", "soy", "milk", "nuts", "celery", "mustard", "sesame",
         "sulphites", "lupin", "molluscs")


def marked(it: Item) -> list[str] | None:
    return None if it.allergens is None else [c for c in it.allergens.split(",") if c]


def _text(codes: list[str] | None) -> str | None:
    if codes is None:
        return None
    if set(codes) - set(CODES):
        raise InvalidInventory("unknown allergen")
    return ",".join(c for c in CODES if c in codes)


def mark(s: Session, tenant_id: str, item_id: int, *, was: list[str] | None, now: list[str] | None) -> tuple[Item, dict]:
    """``None`` = not checked. ``was`` is what the person saw. Does not commit; returns the item and {field: [before, after]}."""
    before, after = _text(was), _text(now)
    it = inventory._item(s, tenant_id, item_id, lock=True)
    if it.allergens == after:                              # nothing to do, or the same save sent twice
        return it, {}
    if it.allergens != before:
        raise Conflict("somebody changed this meanwhile")
    it.allergens = after
    s.flush()
    return it, {"allergens": [before, after]}


def _inside(goods: dict, batch: dict, first: list[int]) -> tuple[list[Item], list[dict], list[str]]:
    """These goods and all that goes into the batches they come from, with their allergens and what nobody has checked."""
    seen, todo = set(), list(first)
    while todo:                                    # a circle of batches ends too
        i = todo.pop()
        if i not in seen:
            seen.add(i)
            todo += [ln.item_id for ln in batch[i].lines] if i in batch else []
    parts = sorted((goods[i] for i in seen), key=lambda i: (i.name.casefold(), i.id))
    return (parts, [{"code": c, "from": names} for c in CODES if (names := [i.name for i in parts if c in (marked(i) or [])])],
            # what is made here is known by what goes into it; a box is not eaten
            [i.name for i in parts if i.allergens is None and i.id not in batch and i.kind != "packaging"])


def of_batch(s: Session, tenant_id: str, item_id: int, today: date) -> tuple[list[dict], list[str]]:
    """What a batch product contains, and its goods nobody has checked yet."""
    goods = {i.id: i for i in s.scalars(select(Item).where(Item.tenant_id == tenant_id))}
    batch = {r.output_item_id: r for r in inventory._recipes_ahead(s, tenant_id, today) if r.valid_from <= today and r.output_item_id is not None}
    return _inside(goods, batch, [item_id])[1:]


def overview(s: Session, tenant_id: str, today: date) -> dict:
    """Every offer on sale with what it contains, from which goods, and the goods nobody has checked yet."""
    goods = {i.id: i for i in s.scalars(select(Item).where(Item.tenant_id == tenant_id))}
    valid = [r for r in inventory._recipes_ahead(s, tenant_id, today) if r.valid_from <= today]
    of_offer = {r.product_id: r for r in valid if r.product_id is not None}
    batch = {r.output_item_id: r for r in valid if r.output_item_id is not None}
    offers = {p.id: p for p in s.scalars(select(Product).where(Product.tenant_id == tenant_id))}

    def takes(p: Product) -> list[int] | None:
        """What a sale takes from stock now; a variant with nothing of its own follows its base."""
        if p.stock_mode == "item":
            return [p.stock_item_id]
        if p.stock_mode == "recipe" and p.id in of_offer:
            return [ln.item_id for ln in of_offer[p.id].lines]
        return takes(offers[p.variant_of_id]) if p.variant_of_id is not None else None

    used, products = set(), []
    for p in sorted(offers.values(), key=lambda p: (p.name.casefold(), p.id)):
        if not p.active or p.kind == "open_price":
            continue
        first = takes(p)
        parts, contains, unchecked = _inside(goods, batch, first or [])
        used |= {i.id for i in parts}
        products.append({
            "product_id": p.id, "sku": p.sku, "name": p.name, "linked": first is not None,
            "contains": contains, "unchecked": unchecked})
    return {"products": products,
            "goods": [{"item_id": i.id, "sku": i.sku, "name": i.name, "allergens": marked(i), "used": i.id in used, "made": i.id in batch}
                      for i in sorted(goods.values(), key=lambda i: (i.name.casefold(), i.id)) if i.active and i.kind != "packaging"]}
