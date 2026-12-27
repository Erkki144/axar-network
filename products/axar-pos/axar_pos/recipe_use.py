"""Where goods are used, and one change for all those recipes when the goods or their quantity change.

A recipe is never edited: each change is its next version, so what was sold or made before stays as it was.
"""

from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import inventory
from .inventory import Conflict, InvalidInventory
from .models import Item, Product, Recipe


def _owner(s: Session, r: Recipe) -> Product | Item:
    return s.get(Product, r.product_id) if r.product_id is not None else s.get(Item, r.output_item_id)


def _followed(owner: Product | Item) -> bool:
    """Sales or the kitchen follow this recipe now; saving the recipe of another offer would switch it on."""
    return owner.stock_mode == "recipe" if isinstance(owner, Product) else owner.active


def used_in(s: Session, tenant_id: str, item_id: int, today: date) -> dict:
    """The recipes that hold today or will some day, with the quantity of these goods; and the offers that sell them as is."""
    inventory._item(s, tenant_id, item_id)
    rows = []
    for r in inventory._recipes_ahead(s, tenant_id, today):
        qty = sum(ln.qty_micro for ln in r.lines if ln.item_id == item_id)
        if not qty:
            continue
        owner = _owner(s, r)
        rows.append({"recipe_id": r.id, "version": r.version, "valid_from": r.valid_from.isoformat(), "later": r.valid_from > today,
                     "product_id": r.product_id, "output_item_id": r.output_item_id, "name": owner.name,
                     "output_uom": None if r.product_id is not None else owner.uom,
                     "yield_micro": r.yield_micro, "qty_micro": qty, "in_use": _followed(owner),
                     "others": [{"item_id": ln.item_id, "qty_micro": ln.qty_micro} for ln in r.lines if ln.item_id != item_id]})
    rows.sort(key=lambda x: (x["product_id"] is None, x["name"].lower(), x["valid_from"], x["recipe_id"]))
    offers = s.scalars(select(Product.name).where(Product.tenant_id == tenant_id, Product.stock_mode == "item",
                                                  Product.stock_item_id == item_id).order_by(Product.name))
    return {"item_id": item_id, "recipes": rows, "offers": list(offers)}


def change_use(s: Session, tenant_id: str, item_id: int, lines: list[dict], *, today: date, now: datetime) -> list[Recipe]:
    """``lines``: recipe, the goods that take the place of ``item_id`` in it (or itself) and the quantity.
    All of them or none. Returns the new versions; does not commit."""
    inventory._item(s, tenant_id, item_id)
    want = {x["recipe_id"]: x for x in lines}
    if len(want) != len(lines):
        raise InvalidInventory("the same recipe is given twice")
    seen = s.scalars(select(Recipe).where(Recipe.tenant_id == tenant_id, Recipe.id.in_(want))).all()
    # Offers first, then goods, each by number: the order of set_recipe, for many at once.
    for product_id in sorted({r.product_id for r in seen if r.product_id is not None}):
        s.scalar(select(Product).where(Product.id == product_id, Product.tenant_id == tenant_id)
                 .with_for_update(key_share=True).execution_options(populate_existing=True))
    made = {r.output_item_id for r in seen if r.output_item_id is not None}
    for i in sorted(made | {x["item_id"] for x in lines} | {ln.item_id for r in seen for ln in r.lines if ln.item_id != item_id}):
        if i in made:
            inventory._item(s, tenant_id, i, lock=True)
        else:
            inventory._usable(s, tenant_id, [i])
    ahead = {r.id: r for r in inventory._recipes_ahead(s, tenant_id, today)}
    saved = []
    for recipe_id, x in want.items():
        r = ahead.get(recipe_id)
        if r is None or all(ln.item_id != item_id for ln in r.lines):
            raise Conflict("a recipe was changed meanwhile")
        if not _followed(_owner(s, r)):
            raise Conflict(f"nobody follows this recipe now: {_owner(s, r).name}")
        new: dict[int, int] = {}                           # in the old order; the same goods twice become one line
        for ln in r.lines:
            if ln.item_id != item_id:
                new[ln.item_id] = new.get(ln.item_id, 0) + ln.qty_micro
            elif x is not None:
                new[x["item_id"]] = new.get(x["item_id"], 0) + x["qty_micro"]
                x = None
        if list(new.items()) == [(ln.item_id, ln.qty_micro) for ln in r.lines]:
            continue
        saved.append(inventory.set_recipe(s, tenant_id, product_id=r.product_id, output_item_id=r.output_item_id,
                                          lines=list(new.items()), yield_micro=r.yield_micro,
                                          valid_from=max(r.valid_from, today), now=now, today=today))
    return saved
