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
    assert "newForm ??= newProductBox();" in FORM and FORM.count("newProductBox()") == 2
    calls = re.findall(r"openProduct\(body, [\w.]+(.*?)\);", FORM)
    redraws = [c for c in calls if "keep: true" in c]
    assert len(redraws) == 2, "render() and a new variant only redraw the card"


def _refusals(name):
    """The words of every refusal in a module, numbers in place of what is filled in."""
    import ast
    out = []
    for node in ast.walk(ast.parse((ROOT / name).read_text(encoding="utf-8"))):
        if not (isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and node.exc.args):
            continue
        a = node.exc.args[0]
        if node.exc.func.id == "ValueError":
            continue
        parts = a.values if isinstance(a, ast.JoinedStr) else [a]
        out.append((node.lineno, "".join(p.value if isinstance(p, ast.Constant) else "7" for p in parts)))
    return out


# Raised by the background worker or told to the till, never to a person filling a stock form.
WORKER = ("sale 7:", "sale:", "restock:", "no default warehouse for the location", "no recipe valid on 7 for 7")
ESTONIAN = ("esimene retsept",)


def test_every_refusal_of_the_stock_is_said_in_estonian():
    """A new refusal in the server without its Estonian words fails here, not in front of the person."""
    words = (ROOT / "static/office/stock-words.mjs").read_text(encoding="utf-8")
    said = re.findall(r"^  \[/(.+?)/, \(", words, re.M)
    assert len(said) > 60
    server = _refusals("inventory.py") + _refusals("item_groups.py")
    english = [(n, w) for n, w in server if not w.startswith(WORKER + ESTONIAN) and not any(re.search(r, w) for r in said)]
    assert not english, english
    lost = [r for r in said if r != "^Viga 422$" and not any(re.search(r, w) for _, w in server)]
    assert not lost, f"the server no longer says: {lost}"


def test_a_stock_form_never_shows_the_raw_refusal_and_never_loses_its_key():
    form = (ROOT / "static/office/inventory.mjs").read_text(encoding="utf-8")
    raw = [ln.strip()[:120] for ln in form.splitlines() if re.search(r"(?<!test\()\be(?:rror)?\.message\b", ln)]
    assert not raw, raw
    # F93: a refused form set its key to null and every later press sent the word "null" ("Viga 422").
    assert not re.search(r"refused\(e\)\) \w+Key = null", form)
    assert len(re.findall(r"if \(refused\(e\)\) \w+Key = crypto\.randomUUID\(\)", form)) == 3
