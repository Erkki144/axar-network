"""Stable component references for sale consumption and expanded write-offs.

Existing direct and 1..99 ingredient references remain byte-for-byte unchanged.
The reserved extended range cannot overlap any valid compact reference.
Decode only canonical references; recipe provenance resolves legacy ambiguity.
"""
from collections import defaultdict

from .models import QTY_SCALE

COMPACT_STRIDE = 100
EXTENDED_BASE = 10_000_000
EXTENDED_STRIDE = 10_000
MAX_LINE = 99_999
MAX_INGREDIENT = EXTENDED_STRIDE - 1


class StockReferenceError(ValueError):
    pass


def component_ref(line_no: int, ingredient_no: int = 0) -> int:
    if (type(line_no) is not int or type(ingredient_no) is not int
            or not 1 <= line_no <= MAX_LINE or not 0 <= ingredient_no <= MAX_INGREDIENT):
        raise StockReferenceError("stock component reference outside supported range")
    if ingredient_no < COMPACT_STRIDE:
        return line_no * COMPACT_STRIDE + ingredient_no
    return EXTENDED_BASE + line_no * EXTENDED_STRIDE + ingredient_no


def decode_component(ref: int) -> tuple[int, int]:
    if type(ref) is not int or ref < 0:
        raise StockReferenceError("invalid stock component reference")
    if ref < EXTENDED_BASE:
        line_no, ingredient_no = divmod(ref, COMPACT_STRIDE)
    else:
        line_no, ingredient_no = divmod(ref - EXTENDED_BASE, EXTENDED_STRIDE)
    if component_ref(line_no, ingredient_no) != ref:
        raise StockReferenceError("noncanonical stock component reference")
    return line_no, ingredient_no


def plan_modes(rows, quantities: dict[int, int], warehouse_id: int | None) -> dict[int, str]:
    """Validate frozen provenance; return item/recipe/none by original line.

    A legacy recipe's 100th component was encoded as the next line's direct
    reference. The recipe id makes it inconsistent even without a duplicate.
    Do not silently interpret or rewrite such a stored plan.
    """
    modes = dict.fromkeys(quantities, "none")
    refs = set()
    recipe_keys = {}
    ingredients = defaultdict(set)
    for p in rows:
        number, offset = decode_component(p.ref_line)
        if (number not in quantities or p.ref_line in refs or p.qty_micro <= 0
                or p.warehouse_id != warehouse_id):
            raise StockReferenceError("ambiguous or inconsistent sale component source")
        refs.add(p.ref_line)
        if offset == 0:
            if (p.recipe_id is not None or p.recipe_version is not None
                    or p.qty_micro != quantities[number] * QTY_SCALE
                    or modes[number] != "none"):
                raise StockReferenceError("direct component provenance is inconsistent")
            modes[number] = "item"
        else:
            if p.recipe_id is None or p.recipe_version is None or modes[number] == "item":
                raise StockReferenceError("recipe component provenance is inconsistent")
            key = (p.recipe_id, p.recipe_version)
            if recipe_keys.setdefault(number, key) != key:
                raise StockReferenceError("conflicting frozen recipe versions")
            modes[number] = "recipe"
            ingredients[number].add(offset)
    for offsets in ingredients.values():
        if offsets != set(range(1, max(offsets) + 1)):
            raise StockReferenceError("missing recipe component ordinal")
    return modes
