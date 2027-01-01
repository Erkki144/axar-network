"""F52: an office input is never filled with the display text of a quantity.

``formatQty`` cuts to three decimals, which is fine to look at but not to save again: 7.5 g became 7 g.
The behaviour itself is proved in the browser (tests_e2e/test_exact_quantity_ui.py)."""

import re
from pathlib import Path

OFFICE = Path(__file__).resolve().parents[1] / "axar_pos" / "static" / "office"
FILLED = re.compile(r"\.value\s*=(?!=)[^;]*\b(formatQty|inputQty)\(")


def test_no_office_input_is_filled_with_a_shortened_quantity():
    used = [(f.name, m.group(1)) for f in sorted(OFFICE.glob("*.mjs"))
            for m in FILLED.finditer(f.read_text(encoding="utf-8"))]
    assert used.count(("inventory.mjs", "inputQty")) == 8      # where used, ingredient, batch yield, stock count (typed and said), draft invoice, minimum, order
    assert not [x for x in used if x[1] == "formatQty"]


def test_a_cost_preview_goes_only_through_the_guard_against_late_answers():
    """F59: ``costPreview`` drops an answer to an earlier input; a second, unguarded call would not.
    The behaviour itself is proved in tests_e2e/test_kitchen_units_ui.py."""
    source = (OFFICE / "inventory.mjs").read_text(encoding="utf-8")
    assert source.count("/recipes/preview") == 1 and source.count("costPreview(") == 5   # defined; recipe and batch, each filled in or only read
