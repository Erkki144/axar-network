"""F84: a scan never changes a sum of money. one/scan.mjs knows a sum by inputmode="decimal", so a new sum field
without it would be unprotected. The behaviour itself is proved in tests_e2e/test_till_barcode_ui.py."""

import re
from pathlib import Path

ONE = Path(__file__).resolve().parents[1] / "axar_pos/static/one"
TILL = (ONE / "app.mjs").read_text(encoding="utf-8")


def test_every_sum_typed_at_the_till_is_known_to_the_scanner_guard():
    lines = TILL.splitlines()
    checked = set()
    for no, line in enumerate(lines):
        for expr in re.findall(r"parseEuroInput\(([\w.]+)\)", line):
            holder, _, prop = expr.partition(".")
            # A value kept in the state (m.amount) is written by the field that says "m.amount = <field>.value".
            if prop != "value":
                (holder,) = set(re.findall(rf"{re.escape(expr)} = (\w+)\.value", TILL))
            made = next(x for x in reversed(lines[:no]) if re.search(rf"\b{holder} = el\('input'", x))
            assert f"{holder}.inputMode = 'decimal'" in made, f"line {no + 1}: {made.strip()}"
            checked.add(re.search(r"\.id = '([\w-]+)'", made).group(1))
    assert checked == {"free-amount", "float-input", "counted-input", "cash-move-amount", "tender-input",
                       "bill-amount", "bill-tendered"}
