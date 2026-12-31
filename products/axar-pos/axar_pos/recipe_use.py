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
                     "yield_micro": r.yield_micro, "qty_micro": qty, "loss_bp": max((ln.loss_bp or 0 for ln in r.lines if ln.item_id == item_id), default=0),
                     "in_use": _followed(owner),
                     "others": [{"item_id": ln.item_id, "qty_micro": ln.qty_micro} for ln in r.lines if ln.item_id != item_id]})
    rows.sort(key=lambda x: (x["product_id"] is None, x["name"].lower(), x["valid_from"], x["recipe_id"]))
    offers = s.execute(select(Product.id, Product.name).where(Product.tenant_id == tenant_id, Product.stock_mode == "item",
                                                  Product.stock_item_id == item_id).order_by(Product.name)).all()
    return {"item_id": item_id, "recipes": rows, "offers": [name for _, name in offers],
            "sold_as": [{"product_id": i, "name": name} for i, name in offers]}


def _lines_with(r: Recipe, item_id: int, x: dict) -> list[tuple[int, int]]:
    """The lines of ``r`` after the change, in the old order; the same goods twice become one line."""
    new: dict[int, int] = {}
    put = False
    for ln in r.lines:
        if ln.item_id != item_id:
            new[ln.item_id] = new.get(ln.item_id, 0) + ln.qty_micro
        elif not put:
            new[x["item_id"]] = new.get(x["item_id"], 0) + x["qty_micro"]
            put = True
    return list(new.items())


def cost_of_change(s: Session, tenant_id: str, item_id: int, lines: list[dict], *, today: date,
                   warehouse_ids: set[int] | None = None) -> list[dict]:
    """What one portion (or one unit of the batch) costs now and after the change, counted as on the page of the
    recipe. Goods with no purchase price yet are named instead of making the sum too small. Saves nothing."""
    inventory._item(s, tenant_id, item_id)
    ahead = {r.id: r for r in inventory._recipes_ahead(s, tenant_id, today)}

    def cost(r: Recipe, ingredients: list[tuple[int, int]]) -> dict:
        c = inventory.preview_recipe(s, tenant_id, product_id=r.product_id, lines=ingredients, yield_micro=r.yield_micro,
                                     on=max(r.valid_from, today), warehouse_ids=warehouse_ids)
        missing = [x["name"] for x in c["lines"] if x["no_cost_yet"]]
        return {"no_price": missing, "cost_cents": None if missing else c["cost_per_unit_cents"],
                "food_cost_bp": None if missing else c.get("food_cost_bp")}

    out = []
    for x in lines:
        r = ahead.get(x["recipe_id"])
        if r is None or all(ln.item_id != item_id for ln in r.lines):
            raise Conflict("a recipe was changed meanwhile")
        out.append({"recipe_id": r.id, "now": cost(r, [(ln.item_id, ln.qty_micro) for ln in r.lines]),
                    "then": cost(r, _lines_with(r, item_id, x))})
    return out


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
        new = _lines_with(r, item_id, x)
        if new == [(ln.item_id, ln.qty_micro) for ln in r.lines]:
            continue
        saved.append(inventory.set_recipe(s, tenant_id, product_id=r.product_id, output_item_id=r.output_item_id,
                                          lines=inventory.keep_loss(new, r), yield_micro=r.yield_micro,
                                          valid_from=max(r.valid_from, today), now=now, today=today))
    return saved
