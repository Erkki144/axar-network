"""The dish card: how a dish is made, how long it takes and what it looks like, for the person who makes it.

What goes into the dish is never written here: it is the recipe of the day, so the cook sees what stock is taken by.
A cook sees no cost. A card holds in every place, as the recipe does.
"""

import base64
import binascii
import hashlib
import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import allergens, catalog, inventory, services
from .models import DishCard, DishPicture, Item, Product, ProductGroup, Recipe

PICTURES = 8
MAX_PICTURE = 1_500_000
MAX_THUMB = 100_000
MAX_SIDE = 4096


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


Id = Annotated[int, Field(strict=True, ge=1, le=2_147_483_647)]


class Dish(Strict):
    """A dish on the menu, or what the kitchen makes in batches."""
    product_id: Id | None = None
    output_item_id: Id | None = None


class CardIn(Dish):
    version: Annotated[int, Field(strict=True, ge=0)]                       # the version the person had open; 0 = none
    minutes: Annotated[int, Field(strict=True, ge=1, le=2880)] | None = None
    steps: Annotated[str, Field(max_length=8000)] = ""


class PictureIn(Dish):
    content_b64: Annotated[str, Field(min_length=1, max_length=MAX_PICTURE * 4 // 3 + 4, repr=False)]
    thumb_b64: Annotated[str, Field(min_length=1, max_length=MAX_THUMB * 4 // 3 + 4, repr=False)]


def clean_jpeg(raw: bytes, max_bytes: int, max_side: int) -> tuple[bytes, int, int]:
    """The picture without what a phone writes beside it (place, owner, device), and its size.
    Only what is a JPEG from its first byte to its last is taken."""
    bad = inventory.InvalidInventory("not a JPEG picture")
    end = raw.rfind(b"\xff\xd9")
    if len(raw) > max_bytes:
        raise inventory.InvalidInventory("the picture is too large")
    if not raw.startswith(b"\xff\xd8") or end < 0:
        raise bad
    out, at, size = bytearray(b"\xff\xd8"), 2, None
    while True:
        if at + 4 > end or raw[at] != 0xFF:
            raise bad
        kind, length = raw[at + 1], int.from_bytes(raw[at + 2:at + 4])
        if kind == 0xFF:                                       # filling between the parts
            at += 1
            continue
        if length < 2 or at + 2 + length > end or kind in (0x00, 0x01, 0xD8, 0xD9) or 0xD0 <= kind <= 0xD7:
            raise bad
        part = raw[at:at + 2 + length]
        if 0xC0 <= kind <= 0xCF and kind not in (0xC4, 0xC8, 0xCC):
            if length < 8:
                raise bad
            size = (int.from_bytes(part[7:9]), int.from_bytes(part[5:7]))
        if kind == 0xDA:
            break
        if not (0xE1 <= kind <= 0xEF and kind != 0xEE) and kind != 0xFE:
            out += part
        at += 2 + length
    if size is None or min(size) < 1:
        raise bad
    if max(size) > max_side:
        raise inventory.InvalidInventory("the picture is too large")
    return bytes(out) + raw[at:end + 2], *size


def _bytes(text: str) -> bytes:
    try:
        return base64.b64decode(text, validate=True)
    except (ValueError, binascii.Error):
        raise inventory.InvalidInventory("not a JPEG picture") from None


def _owner(s: Session, tenant_id: str, d: Dish, lock: bool = False) -> Product | Item:
    if (d.product_id is None) == (d.output_item_id is None):
        raise inventory.InvalidInventory("one dish or one batch product")
    model, ident = (Product, d.product_id) if d.product_id is not None else (Item, d.output_item_id)
    stmt = select(model).where(model.tenant_id == tenant_id, model.id == ident)
    # two people opening a card at the same moment make one card, not two
    owner = s.scalar(stmt.with_for_update(key_share=True) if lock else stmt)
    if owner is None:
        raise services.NotFound("dish not found")
    return owner


def _card(s: Session, tenant_id: str, d: Dish) -> DishCard | None:
    key = DishCard.product_id == d.product_id if d.product_id is not None else DishCard.output_item_id == d.output_item_id
    return s.scalar(select(DishCard).where(DishCard.tenant_id == tenant_id, key).execution_options(populate_existing=True))


def _pictures(s: Session, tenant_id: str, card_ids) -> dict[int, list[DishPicture]]:
    out: dict[int, list[DishPicture]] = {}
    for p in s.scalars(select(DishPicture).where(DishPicture.tenant_id == tenant_id, DishPicture.card_id.in_(card_ids))
                       .order_by(DishPicture.position, DishPicture.id)):
        out.setdefault(p.card_id, []).append(p)
    return out


def _ids(s: Session, c: DishCard | None) -> list[str]:
    return [p.id for p in _pictures(s, c.tenant_id, [c.id]).get(c.id, [])] if c else []


def steps_of(text: str) -> list[str]:
    """One line is one step; the numbers are written by the page."""
    return [x.strip() for x in text.splitlines() if x.strip()]


def card(s: Session, tenant_id: str, d: Dish) -> dict:
    owner, c = _owner(s, tenant_id, d), _card(s, tenant_id, d)
    return {"product_id": d.product_id, "output_item_id": d.output_item_id, "name": owner.name, "version": c.version if c else 0,
            "minutes": c.minutes if c else None, "steps": c.steps if c else "", "pictures": _ids(s, c)}


def _own_card(s: Session, who, d: Dish, now: datetime) -> DishCard:
    _owner(s, who.tenant_id, d, lock=True)
    c = _card(s, who.tenant_id, d)
    if c is None:
        c = DishCard(tenant_id=who.tenant_id, product_id=d.product_id, output_item_id=d.output_item_id, version=0, steps="",
                     updated_by=who.staff_id, updated_at=now)
        s.add(c)
        s.flush()
    return c


def save(s: Session, who, body: CardIn, now: datetime) -> bool:
    """True when something changed."""
    c, steps = _own_card(s, who, body, now), "\n".join(steps_of(body.steps))
    if (c.minutes, c.steps) == (body.minutes, steps):
        return False                                           # the same words again, also after a lost answer
    if c.version != body.version:
        raise services.Conflict("the dish card was changed meanwhile")
    c.minutes, c.steps, c.version, c.updated_by, c.updated_at = body.minutes, steps, c.version + 1, who.staff_id, now
    s.flush()
    return True


def add_picture(s: Session, who, body: PictureIn, now: datetime) -> tuple[str, bool]:
    raw, width, height = clean_jpeg(_bytes(body.content_b64), MAX_PICTURE, MAX_SIDE)
    thumb, _w, _h = clean_jpeg(_bytes(body.thumb_b64), MAX_THUMB, 640)
    c, digest = _own_card(s, who, body, now), hashlib.sha256(raw).hexdigest()
    have = _pictures(s, who.tenant_id, [c.id]).get(c.id, [])
    same = next((p for p in have if p.sha256 == digest), None)
    if same is not None:
        return same.id, False                                  # pressed twice, or sent again after a lost answer
    if len(have) >= PICTURES:
        raise services.Conflict("a dish has enough pictures")
    p = DishPicture(id=str(uuid.uuid4()), tenant_id=who.tenant_id, card_id=c.id, position=max((x.position for x in have), default=0) + 1,
                    sha256=digest, width=width, height=height, content=raw, thumb=thumb, created_by=who.staff_id, created_at=now)
    s.add(p)
    s.flush()
    _tell_tills(s, who.tenant_id, c.id, now)
    return p.id, True


def _tell_tills(s: Session, tenant_id: str, card_id: int, now: datetime) -> None:
    """The picture stands on the button of the till: every till reads its menu again."""
    p = s.scalar(select(Product).join(DishCard, DishCard.product_id == Product.id).where(
        DishCard.tenant_id == tenant_id, DishCard.id == card_id, Product.tenant_id == tenant_id))
    if p is not None:
        catalog.emit_product(s, p, now, "updated")


def _picture(s: Session, tenant_id: str, ident: str) -> DishPicture:
    p = s.scalar(select(DishPicture).where(DishPicture.tenant_id == tenant_id, DishPicture.id == ident))
    if p is None:
        raise services.NotFound("picture not found")
    return p


def remove_picture(s: Session, tenant_id: str, ident: str, now: datetime) -> DishPicture:
    p = _picture(s, tenant_id, ident)
    s.delete(p)
    s.flush()
    _tell_tills(s, tenant_id, p.card_id, now)
    return p


def first_picture(s: Session, tenant_id: str, ident: str, now: datetime) -> DishPicture:
    """The first picture is the one lists show."""
    p = _picture(s, tenant_id, ident)
    s.scalar(select(DishCard.id).where(DishCard.tenant_id == tenant_id, DishCard.id == p.card_id).with_for_update(key_share=True))
    lowest = s.scalar(select(func.min(DishPicture.position)).where(DishPicture.tenant_id == tenant_id, DishPicture.card_id == p.card_id))
    p.position = lowest - 1
    s.flush()
    _tell_tills(s, tenant_id, p.card_id, now)
    return p


def picture(s: Session, tenant_id: str, ident: str, small: bool) -> bytes:
    p = _picture(s, tenant_id, ident)
    return p.thumb if small else p.content


# ------------------------------------------------------------------ the cook


def _base(s: Session, p: Product) -> Product | None:
    return s.get(Product, p.variant_of_id) if p.variant_of_id is not None else None


def for_cook(s: Session, tenant_id: str, d: Dish, times: int, on: date) -> dict:
    """What it looks like, what goes into ``times`` portions (or batches), and how it is made. No price and no cost."""
    owner, c = _owner(s, tenant_id, d), _card(s, tenant_id, d)
    recipe = inventory.recipe_for(s, tenant_id, product_id=d.product_id, output_item_id=d.output_item_id, on=on)
    base = _base(s, owner) if d.product_id is not None else None
    if base is not None:                                       # a variant with nothing of its own is made as its base
        c = c or _card(s, tenant_id, Dish(product_id=base.id))
        recipe = recipe or inventory.recipe_for(s, tenant_id, product_id=base.id, on=on)
    lines = recipe.lines if recipe else []
    goods = {i.id: i for i in s.scalars(select(Item).where(Item.tenant_id == tenant_id, Item.id.in_([ln.item_id for ln in lines])))}
    made = set(s.scalars(select(Recipe.output_item_id).where(Recipe.tenant_id == tenant_id, Recipe.output_item_id.in_(goods),
                                                             Recipe.valid_from <= on)))
    # a recipe of a dish is for one portion; a recipe of a batch product is for one batch
    whole = recipe.yield_micro if recipe and d.product_id is not None else inventory.QTY_SCALE

    def much(q: int) -> int:
        return (q * times * inventory.QTY_SCALE + whole // 2) // whole

    if d.product_id is not None:
        seen = next((p for p in allergens.overview(s, tenant_id, on)["products"] if p["product_id"] == d.product_id), None)
        linked, contains, unchecked = (seen["linked"], seen["contains"], seen["unchecked"]) if seen else (False, [], [])
    else:
        linked, (contains, unchecked) = recipe is not None, allergens.of_batch(s, tenant_id, owner.id, on)
    return {"product_id": d.product_id, "output_item_id": d.output_item_id, "name": owner.name, "times": times,
            "minutes": c.minutes if c else None, "steps": steps_of(c.steps) if c else [], "pictures": _ids(s, c),
            "makes_micro": recipe.yield_micro * times if recipe and d.product_id is None else None,
            "makes_uom": owner.uom if d.product_id is None else None,
            "goods": [{"item_id": ln.item_id, "name": goods[ln.item_id].name, "uom": goods[ln.item_id].uom, "made": ln.item_id in made,
                       "qty_micro": much(inventory.clean_qty(ln.qty_micro, ln.loss_bp)),
                       "take_micro": much(ln.qty_micro) if ln.loss_bp else None} for ln in lines],
            "allergens": {"contains": [x["code"] for x in contains], "known": linked and not unchecked}}


def first_pictures(s: Session, tenant_id: str, product_ids) -> dict[int, str]:
    """The picture that stands for each dish. A variant with none of its own is shown as its base."""
    base = dict(s.execute(select(Product.id, Product.variant_of_id).where(Product.tenant_id == tenant_id, Product.id.in_(product_ids))).all())
    cards = dict(s.execute(select(DishCard.product_id, DishCard.id).where(
        DishCard.tenant_id == tenant_id, DishCard.product_id.in_({*base, *(b for b in base.values() if b)}))).all())
    shown = _pictures(s, tenant_id, cards.values())
    out = {}
    for pid, of in base.items():
        have = shown.get(cards.get(pid)) or shown.get(cards.get(of))
        if have:
            out[pid] = have[0].id
    return out


def book(s: Session, tenant_id: str, on: date) -> list[dict]:
    """Every dish that has something to show the cook: a recipe that holds today or a card."""
    has = {(p, i) for p, i in s.execute(select(Recipe.product_id, Recipe.output_item_id).where(
        Recipe.tenant_id == tenant_id, Recipe.valid_from <= on).distinct())}
    cards = {(c.product_id, c.output_item_id): c for c in s.scalars(select(DishCard).where(DishCard.tenant_id == tenant_id))}
    shown = _pictures(s, tenant_id, [c.id for c in cards.values()])
    rows = [((p.id, None), (p.variant_of_id, None) if p.variant_of_id else None, p.name, g) for p, g in s.execute(
        select(Product, ProductGroup.name).outerjoin(ProductGroup, ProductGroup.id == Product.group_id).where(
            Product.tenant_id == tenant_id, Product.active.is_(True), Product.kind != "open_price"))]
    rows += [((None, i.id), None, i.name, None) for i in s.scalars(select(Item).where(
        Item.tenant_id == tenant_id, Item.active.is_(True), Item.kind == "finished"))]
    out = []
    for key, base, name, group in rows:
        c = cards.get(key) or cards.get(base)
        pictures = shown.get(c.id, []) if c else []
        if key in has or base in has or pictures or (c and c.steps):
            out.append({"product_id": key[0], "output_item_id": key[1], "name": name, "group": group,
                        "picture": pictures[0].id if pictures else None, "minutes": c.minutes if c else None, "steps": bool(c and c.steps)})
    return sorted(out, key=lambda x: (x["product_id"] is None, x["name"].casefold(), x["product_id"] or x["output_item_id"]))
