"""Filling the office forms (owner 25.12). The behaviour is proved in tests_e2e/test_fill_product_ui.py;
here: what would silently stop working when somebody changes the other side."""

import re
from pathlib import Path

import axar_pos

ROOT = Path(axar_pos.__file__).parent
FORM = (ROOT / "static/office/office-catalog.mjs").read_text(encoding="utf-8")


def test_every_refusal_the_product_form_translates_is_one_the_server_says():
    """The form knows a refusal by its words. If the server's words change, the person would see English."""
    said = re.findall(r"^  \[/(.+?)/, \(", FORM, re.M)
    assert len(said) >= 8
    source = (ROOT / "catalog.py").read_text(encoding="utf-8")
    words = [re.sub(r"\{[^}]*\}", "7", "".join(re.findall(r'"([^"]*)"', m)))
             for m in re.findall(r"raise (?:Conflict|InvalidCatalog)\((.+?)\)\n", source, re.S)]
    lost = [r for r in said if not any(re.search(r, w) for w in words)]
    assert not lost, f"catalog.py no longer says: {lost}"


def test_a_redraw_never_starts_the_forms_over():
    """F92: a price approved or a group added redraws the page; what the person had typed was gone."""
    assert "newForm ??= newProductBox(body);" in FORM and FORM.count("newProductBox(body)") == 2
    calls = re.findall(r"openProduct\(body, [\w.]+(.*?)\);", FORM)
    redraws = [c for c in calls if "keep: true" in c]
    assert len(redraws) == 2, "render() and a new variant only redraw the card"
