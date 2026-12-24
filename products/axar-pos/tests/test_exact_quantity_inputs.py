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
    assert used.count(("inventory.mjs", "inputQty")) == 4      # ingredient, batch yield, stock count, draft invoice
    assert not [x for x in used if x[1] == "formatQty"]
