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
             for m in re.findall(r"raise (?:Conflict|Forbidden|InvalidCatalog|NotFound)\((.+?)\)\n", source, re.S)]
    lost = [r for r in said if not any(re.search(r, w) for w in words)]
    assert not lost, f"catalog.py no longer says: {lost}"


def test_a_redraw_never_starts_the_forms_over():
    """F92: a price approved or a group added redraws the page; what the person had typed was gone."""
    assert "newForm ??= newProductBox();" in FORM and FORM.count("newProductBox()") == 2
    calls = re.findall(r"openProduct\(body, [\w.]+(.*?)\);", FORM)
    redraws = [c for c in calls if "keep: true" in c]
    assert len(redraws) == 6, "render() (for the whole company and for one place), another group, a new variant and an extra added or removed only redraw the card"


def _refusals(name):
    """The words of every refusal in a module, numbers in place of what is filled in."""
    import ast
    out = []
    for node in ast.walk(ast.parse((ROOT / name).read_text(encoding="utf-8"))):
        if not (isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and node.exc.args):
            continue
        a = node.exc.args[0]
        if getattr(node.exc.func, "id", None) == "ValueError":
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
    server = _refusals("inventory.py") + _refusals("item_groups.py") + _refusals("stock_order.py") + _refusals("recipe_use.py") + _refusals("allergens.py") + _refusals("supplier_credits.py") + _refusals("opening_stock.py") + _refusals("dishes.py")
    english = [(n, w) for n, w in server if not w.startswith(WORKER + ESTONIAN) and not any(re.search(r, w) for r in said)]
    assert not english, english
    lost = [r for r in said if r != "^Viga 422$" and not any(re.search(r, w) for _, w in server)]
    assert not lost, f"the server no longer says: {lost}"


def test_a_stock_form_never_shows_the_raw_refusal_and_never_loses_its_key():
    form = (ROOT / "static/office/inventory.mjs").read_text(encoding="utf-8")
    raw = [ln.strip()[:120] for ln in form.splitlines() if re.search(r"(?<!test\()\be(?:rror)?\.message\b", ln)]
    assert not raw, raw
    # F94: a refused form set its key to null and every later press sent the word "null" ("Viga 422").
    assert not re.search(r"refused\(e\)\) \w+Key = null", form)
    assert len(re.findall(r"if \(refused\(e\)\) \w+Key = newKey\(\)", form)) == 2
    # Both ways to book made batches share one function: only a refusal, or the answer itself, ends the key.
    book = form[form.index('function bookBatches('):form.index('function produceForm(')]
    assert book.count('key.drop()') == 2 and 'if (refused(e)) key.drop()' in book and 'newKey' not in book


def _said_in(name, functions):
    """Refusals raised or returned inside these functions: (line, words, class)."""
    import ast
    out, found = [], set()
    for fn in ast.walk(ast.parse((ROOT / name).read_text(encoding="utf-8"))):
        if not isinstance(fn, ast.FunctionDef) or fn.name not in functions:
            continue
        found.add(fn.name)
        for node in ast.walk(fn):
            if not (isinstance(node, ast.Call) and node.args):
                continue
            kind = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if kind not in ("Conflict", "NotFound", "Forbidden", "InvalidGrant", "InvalidCredentials", "Locked", "WeakSecret",
                            "BadMapCell", "InvalidRoute", "TableBusy", "BankLineChanged", "InvalidPayment", "IdempotencyConflict",
                            "InvalidInventory", "VariantRequired"):
                continue
            arms = [node.args[0].body, node.args[0].orelse] if isinstance(node.args[0], ast.IfExp) else [node.args[0]]
            for a in arms:
                parts = a.values if isinstance(a, ast.JoinedStr) else [a]
                out.append((node.lineno, "".join(p.value if isinstance(p, ast.Constant) else "7" for p in parts), kind))
    assert found == set(functions), f"renamed or gone: {set(functions) - found}"
    return out


SETUP = {
    "buildings.py": ["rename", "places_of"],
    "auth.py": ["password_login", "create_enrollment_code", "revoke_device", "require_admin", "_check_roles", "check_password",
                "create_staff_ready", "_managed_staff", "_require_pin_right", "generate_pin", "set_register_grants", "set_back_office_credentials",
                "change_staff", "_lock_managed",
                "deactivate_staff", "return_staff"],
    "api.py": ["admin_location_create", "admin_location_update", "admin_location_building", "admin_building_rename",
               "admin_register_create", "admin_register_update", "_admin_kitchen",
               "admin_kitchen_create", "admin_kitchen_update", "_cell_conflict", "_table_race", "admin_table_create",
               "admin_table_update", "admin_kitchen_timers", "admin_kitchen_routes", "pos_settings_put"],
    "orders.py": ["set_table_active"],
    "payments.py": ["decide_bank_line", "bank_line"],
    "catering_drafts.py": ["_scope", "draft", "_verified_payload", "_replay", "save", "detail"],
    "catering_preview.py": ["_browser_int", "preview"],
    "catering_menus.py": ["save"],
    "event_costs.py": ["_text", "_replay", "add", "event_of", "void"],
    "event_goods.py": ["_replay", "_next", "take", "entry_of", "bring_back"],
    "catering_offer.py": ["offer"],
    "catering_offers.py": ["_seen", "_payload", "_sums", "_sheet", "_replay", "save", "mark"],
}


def test_every_refusal_of_the_set_up_and_of_the_sign_in_is_said_in_estonian():
    words = (ROOT / "static/office/office-words.mjs").read_text(encoding="utf-8")
    said = re.findall(r"^  \[/(.+?)/, \(", words, re.M)
    server = [(f, *x) for f, fns in SETUP.items() for x in _said_in(f, fns)]
    assert len(server) > 35
    english = [x for x in server if not any(re.search(r, x[2]) for r in said)]
    assert not english, english
    lost = [r for r in said if r != "^Viga 422$" and not any(re.search(r, x[2]) for x in server)]
    assert not lost, f"the server no longer says: {lost}"


def test_nothing_of_one_person_is_left_in_the_office_for_the_next():
    """F97: a PIN, an authenticator key and an enrolment code live in the office module. It starts anew for another person."""
    app = (ROOT / "static/office/app.mjs").read_text(encoding="utf-8")
    assert "function forgetPerson() { forgetLists(); inventoryUi.forget(); officeUi = newOffice(); }" in app
    assert app.count("forgetPerson();") == 2


def test_every_field_of_the_set_up_forms_keeps_what_is_typed_when_the_page_is_drawn_again():
    """F98: saving one place wiped the unsaved routes, timer and names of another. A new field must be held as well."""
    lost, seen = [], 0
    for name in ("places", "kitchens", "tables", "devices", "staff"):
        src = (ROOT / f"static/office/office-{name}.mjs").read_text(encoding="utf-8")
        held = set(re.findall(r"drafts\.hold\((\w+),", src)) | set(re.findall(r"(\w+) = drafts\.hold\(", src))
        held |= {v.split(":")[-1].strip() for m in re.findall(r"Object\.entries\(\{ (.+?) \}\)\) drafts\.hold", src) for v in m.split(",")}
        for f in re.findall(r"\bfield\((?:'[^']*'|`[^`]*`), (\w+)\)", src):
            seen += 1
            if f not in held and (name, f) not in {("staff", "login"), ("staff", "pw"), ("staff", "pw2")}:      # never a password
                lost.append((name, f))
    assert seen >= 20 and not lost, (seen, lost)
