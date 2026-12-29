"""Stock goods with their groups, and recipes, from CSV files (owner 25.12).

The same promise as the product file (catalog_import): the person sees what a file would change, one bad
row refuses the whole file with its line named, and ``apply`` does exactly what was seen or nothing.

Goods: one row is one item. The number may be left empty: the name then finds the item, and a new item gets
the next free number. The unit and the kind of an existing item are never changed from a file, because its
stock and recipes are counted in that unit.

Recipes: one row is one ingredient of one portion. The rows of a product ARE its recipe: what is not in the
file leaves it. A product that is not in the file is not touched. The number and the name may stand on the
first row of the product only. The new version is valid from today; past sales keep theirs.

Batch recipes ("2 kg of potatoes make 10 portions"): the same, for goods made in the kitchen. The rows also
say how much one batch gives; that too may stand on the first row only.

Stock groups are their own tree: product groups never make them.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import catalog, inventory, item_groups
from .catalog import InvalidCatalog
from .catalog_import import MAX_NAME, _as_text, _Bad, _cell, _Groups, _read
from .invoice_log import _csv_text
from .models import QTY_SCALE, Item, ItemGroup, Product, Recipe
from .services import Conflict

MAX_GOODS = 1000
MAX_RECIPE_ROWS = 3000
MAX_LINES = 100                    # as the recipe form (api.RecipeIn)
MAX_MICRO = 10_000 * QTY_SCALE
MAX_BATCH_MICRO = 10**15           # as the batch form (api.MicroQty)
MUCH = 5 * QTY_SCALE               # more than 5 kg or l in one portion is usually g written as kg

KIND_ET = {"ingredient": "tooraine", "finished": "valmistoode / pooltoode", "resale": "müügikaup", "packaging": "pakend"}
_KINDS = {**{v: k for k, v in KIND_ET.items()}, "valmistoode": "finished", "pooltoode": "finished",
          "edasimüük": "resale", "kaup": "resale", "taara": "packaging"}
UOM_ET = {"kg": "kg", "l": "l", "pcs": "tk"}
_UOMS = {"kg": "kg", "l": "l", "liiter": "l", "tk": "pcs", "tükk": "pcs", "pcs": "pcs"}
_UNITS = {"kg": ("kg", 1_000_000), "g": ("kg", 1_000), "l": ("l", 1_000_000), "dl": ("l", 100_000),
          "cl": ("l", 10_000), "ml": ("l", 1_000), "tk": ("pcs", 1_000_000), "pcs": ("pcs", 1_000_000)}
_QTY = re.compile(r"(\d{1,7}(?:[.,]\d{1,6})?)\s*([a-z]*)")

GOODS = {"sku": "Kaubakood", "name": "Nimi", "kind": "Liik", "uom": "Ühik", "group": "Lao rühm"}
_GOODS_HEAD = {"kaubakood": "sku", "kood": "sku", "sku": "sku", "nimi": "name", "kaup": "name", "nimetus": "name",
               "liik": "kind", "ühik": "uom", "lao rühm": "group", "laorühm": "group", "kaubarühm": "group", "rühm": "group"}
RECIPES = {"sku": "Tootenumber", "name": "Toode", "item": "Kaubakood", "item_name": "Koostisosa", "qty": "Kogus", "unit": "Ühik"}
_RECIPES_HEAD = {"tootenumber": "sku", "toode": "name", "toote nimi": "name", "kaubakood": "item", "koostisosa": "item_name",
                 "kogus": "qty", "ühik": "unit"}
BATCHES = {"sku": "Valmiva kauba kood", "name": "Valmib", "yield": "Valmib kogus", "yield_unit": "Valmib ühik",
           "item": "Kaubakood", "item_name": "Koostisosa", "qty": "Kogus", "unit": "Ühik"}
_BATCHES_HEAD = {"valmiva kauba kood": "sku", "valmib": "name", "valmiv kaup": "name", "valmistoode": "name", "valmib kogus": "yield",
                 "valmib ühik": "yield_unit", "kaubakood": "item", "koostisosa": "item_name", "kogus": "qty", "ühik": "unit"}


def qty_text(micro: int, uom: str) -> str:
    """Exact, in g or ml below one kilo or litre: "200 g", "1,25 kg"."""
    small = {"kg": "g", "l": "ml"}.get(uom) if micro < QTY_SCALE else None
    n = f"{Decimal(micro) / (1000 if small else QTY_SCALE):f}"
    n = n.rstrip("0").rstrip(".") if "." in n else n
    return f"{n.replace('.', ',')} {small or UOM_ET[uom]}"


def _pick(text: str, table: dict[str, str], what: str, fits: str) -> str:
    key = table.get(" ".join(text.lower().split()))
    if key is None:
        raise _Bad(f"{what} „{text[:30]}“ ei sobi; vali {fits}")
    return key


def _hash(*seen) -> str:
    return hashlib.sha256(json.dumps(seen, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _counts(rows: list[dict]) -> dict[str, int]:
    return {k: sum(r["action"] == k for r in rows) for k in ("new", "change", "same", "error")}


def _low(text: str) -> str:
    return " ".join(text.casefold().split())


class _Named:
    """Things with a number and a name (products, stock goods), found the way people write them."""

    def __init__(self, rows, one: str):
        self.rows, self.one = rows, one
        self.by_sku: dict[str, list] = {}
        self.by_name: dict[str, list] = {}
        for x in rows:
            self.by_sku.setdefault(x.sku.casefold(), []).append(x)
            self.by_name.setdefault(_low(x.name), []).append(x)

    def number(self, sku: str):
        hits = self.by_sku.get(sku.casefold(), [])
        exact = [x for x in hits if x.sku == sku]
        if not exact and len(hits) > 1:
            raise _Bad(f"numbreid „{sku[:64]}“ on mitu, erinevad ainult suured ja väikesed tähed; kirjuta täpselt")
        return (exact or hits or [None])[0]

    def name(self, name: str):
        hits = self.by_name.get(_low(name), [])
        hits = [x for x in hits if x.active] or hits
        if len(hits) > 1:
            raise _Bad(f"{self.one} nimega „{name[:60]}“ on mitu; kirjuta ka number: " + ", ".join(x.sku for x in hits[:5]))
        return hits[0] if hits else None


CHANGED = "Andmed on vahepeal muutunud. Vaata eelvaade uuesti üle."


def _done(s: Session, tenant_id: str, shown: dict, seen_hash: str) -> None:
    if shown["hash"] != seen_hash:
        raise Conflict(CHANGED)
    if shown["counts"]["error"]:
        raise InvalidCatalog("Failis on vigaseid ridu; midagi ei loetud sisse.")


# ------------------------------------------------------------------ goods


def _goods(s: Session, tenant_id: str, text: str) -> tuple[dict, list[dict], _Groups]:
    rows, ignored = _read(text, columns=GOODS, header=_GOODS_HEAD, need=("sku", "name"), max_rows=MAX_GOODS, what="kaupa")
    items = list(s.scalars(select(Item).where(Item.tenant_id == tenant_id).order_by(Item.id)))
    known = _Named(items, "kaupu")
    groups = _Groups(list(s.scalars(select(ItemGroup).where(ItemGroup.tenant_id == tenant_id).order_by(ItemGroup.id))))
    used = {x.sku for x in items} | set(s.scalars(select(Product.sku).where(Product.tenant_id == tenant_id)))
    seen_at: dict[object, int] = {}
    shown, todo, named = [], [], []
    for line, cells, where in rows:
        errors: list[str] = []
        notes: list[str] = []
        changes: list[dict] = []
        got: dict = {}
        unread: set[str] = set()

        def take(key: str, read=lambda t: t):
            try:
                raw = _cell(cells[where[key]]) if key in where and where[key] < len(cells) else ""
                got[key] = read(raw) if raw else None
            except _Bad as e:
                errors.append(str(e))
                unread.add(key)
                got[key] = None

        take("sku")
        take("name", lambda t: " ".join(t.split()))
        it = None
        try:
            if got["sku"]:
                it = known.number(got["sku"])
            elif got["name"] and "sku" not in unread:
                it = known.name(got["name"])
        except _Bad as e:
            errors.append(str(e))
        take("kind", lambda t: _pick(t, _KINDS, "liik", ", ".join(KIND_ET.values())))
        take("uom", lambda t: _pick(t, _UOMS, "ühik", "kg, l või tk"))
        take("group", lambda t: groups.find(t, it.group_id if it else None))

        if not got["sku"] and not got["name"] and not errors:
            errors.append("kirjuta kaubakood või nimi")
        if got["sku"] and len(got["sku"]) > 64:
            errors.append("kaubakood on pikem kui 64 märki")
        if got["name"] and len(got["name"]) > MAX_NAME:
            errors.append(f"nimi on pikem kui {MAX_NAME} märki")
        me = ("id", it.id) if it else ("sku", got["sku"].casefold()) if got["sku"] else ("name", (got["name"] or "").casefold())
        if me in seen_at:
            errors.append(f"sama kaup on juba real {seen_at[me]}")
        elif me != ("name", ""):
            seen_at[me] = line

        def group_text(g) -> str:
            return " > ".join(g) if isinstance(g, tuple) else groups.text(g)

        fields: dict = {}
        if it is None:
            for key, what in (("name", "nimi"), ("uom", "ühik (kg, l või tk)")):
                if got[key] is None and key not in unread:
                    errors.append(f"uuel kaubal puudub {what}")
            if got["kind"] is None and "kind" not in unread:
                got["kind"] = "ingredient"
                notes.append("liik puudub failis; lisatakse toorainena")
            if got["sku"] and got["name"] and _low(got["name"]) in known.by_name:
                notes.append("sellise nimega kaup on teise koodiga juba olemas")
            fields = {"sku": got["sku"], "name": got["name"], "kind": got["kind"], "uom": got["uom"], "group_id": got["group"]}
            if not errors:
                changes = [{"field": "liik", "before": "", "after": KIND_ET[got["kind"]]},
                           {"field": "ühik", "before": "", "after": UOM_ET[got["uom"]]},
                           {"field": "lao rühm", "before": "", "after": group_text(got["group"]) or "rühmata"}]
        else:
            if got["uom"] and got["uom"] != it.uom:
                errors.append(f"ühik on {UOM_ET[it.uom]} ja seda ei saa muuta: laoseis ja retseptid on selles ühikus")
            if got["kind"] and got["kind"] != it.kind:
                errors.append(f"liik on „{KIND_ET.get(it.kind, it.kind)}“ ja seda failist ei muudeta")
            if got["name"] and got["name"] != it.name and got["sku"]:
                fields["name"] = got["name"]
                changes.append({"field": "nimi", "before": it.name, "after": got["name"]})
            if got["group"] is not None and got["group"] != it.group_id:
                fields["group_id"] = got["group"]
                changes.append({"field": "lao rühm", "before": groups.text(it.group_id), "after": group_text(got["group"])})
            if not it.active:
                notes.append("kaup ei ole kasutusel; see jääb nii")
        action = "error" if errors else "new" if it is None else "change" if fields else "same"
        shown.append({"line": line, "sku": it.sku if it else got["sku"] or "", "name": got["name"] or (it.name if it else ""),
                      "action": action, "changes": changes, "errors": errors, "notes": notes})
        todo.append({"item": it, "fields": fields, "action": action})
        named.append((None if got["sku"] or not got["name"] else _low(got["name"]), _low(got["name"] or "")))
    # A row without a number stands for its name: the same name on another row leaves open which one is meant.
    for i, (alone, _name) in enumerate(named):
        other = next((j for j, (_alone, n) in enumerate(named) if alone and j != i and n == alone), None)
        if other is not None and shown[i]["action"] != "error":
            shown[i].update(action="error", changes=[], errors=[
                f"sama nimi on ka real {shown[other]['line']}; kirjuta siia ka kaubakood"])
            todo[i]["action"] = "error"
    used |= {r["fields"]["sku"] for r in todo if r["item"] is None and r["fields"].get("sku")}
    for row, r in zip(shown, todo):                       # numbers last: none may meet one written further down
        if r["action"] == "new" and not r["fields"]["sku"]:
            r["fields"]["sku"] = row["sku"] = catalog.next_number(used)
            used.add(row["sku"])
            row["notes"].append(f"kaubakood tuleb ise: {row['sku']}")
    plan = {"rows": shown, "counts": _counts(shown), "new_groups": [" > ".join(g) for g in groups.new],
            "ignored_columns": ignored}
    plan["hash"] = _hash(plan)
    return plan, todo, groups


def plan_goods(s: Session, tenant_id: str, text: str) -> dict:
    return _goods(s, tenant_id, text)[0]


def apply_goods(s: Session, tenant_id: str, text: str, *, seen_hash: str, actor: str, now: datetime) -> dict:
    """The caller writes the audit row and commits."""
    catalog._turn(s, tenant_id, "sku")                        # nobody else takes a number meanwhile
    item_groups.tree_lock(s, tenant_id, shared=False)
    shown, todo, groups = _goods(s, tenant_id, text)
    _done(s, tenant_id, shown, seen_hash)
    made: dict[tuple[str, ...], int] = {}
    for path in groups.new:                                   # parents come before their children
        up = path[:-1]
        parent = (made.get(groups._low(up)) or groups.existing(up)) if up else None
        g, _was = item_groups.save_group(s, tenant_id, name=path[-1], parent_id=parent, actor=actor, now=now)
        made[groups._low(path)] = g.id
    renamed = []
    for r in todo:
        fields = dict(r["fields"])
        if isinstance(fields.get("group_id"), tuple):
            fields["group_id"] = made[groups._low(fields["group_id"])]
        if r["action"] == "new":
            inventory.create_item(s, tenant_id, number_checked=True, **fields)
        elif r["action"] == "change":
            if "name" in fields:
                renamed.append({"item": r["item"].id, "was": r["item"].name, "now": fields["name"]})
            for key, value in fields.items():
                setattr(r["item"], key, value)
    s.flush()
    return {"counts": shown["counts"], "new_groups": shown["new_groups"], "renamed": renamed}


# ------------------------------------------------------------------ recipes


def _qty(text: str, unit: str | None, it: Item, limit: int = MAX_MICRO) -> int:
    clean = re.sub(r"[\u00a0\u202f]", " ", text).strip().lower()
    m = _QTY.fullmatch(clean)
    if not m:
        raise _Bad(f"kogus „{text[:30]}“ ei ole arusaadav; kirjuta näiteks 200 ja ühikuks g")
    said = {x for x in (m[2], (unit or "").strip().lower().rstrip(".")) if x}
    if len(said) > 1:
        raise _Bad(f"koguse juures on ühik {m[2]}, ühiku lahtris {unit}")
    if not said and it.uom != "pcs":
        raise _Bad(f"kaubal „{it.name}“ puudub ühik; kirjuta {'g või kg' if it.uom == 'kg' else 'ml või l'}")
    name = said.pop() if said else "tk"
    if name not in _UNITS:
        raise _Bad(f"ühik „{name[:20]}“ ei sobi; vali g, kg, ml, cl, dl, l või tk")
    uom, factor = _UNITS[name]
    if uom != it.uom:
        raise _Bad(f"kaupa „{it.name}“ arvestatakse ühikus {UOM_ET[it.uom]}, failis on {name}")
    micro = Decimal(m[1].replace(",", ".")) * factor
    if micro != int(micro):
        raise _Bad(f"kogus „{text[:30]}“ on liiga täpne")
    if not 0 < micro <= limit:
        raise _Bad("kogus peab olema suurem kui 0" if micro <= 0 else "kogus on liiga suur")
    return int(micro)


def _empty(line: int, made, sku: str, name: str) -> dict:
    return {"line": line, "made": made, "sku": sku, "name": name, "lines": {}, "at": {}, "yield": None, "errors": [], "notes": []}


def _recipes(s: Session, tenant_id: str, text: str, today: date, *, batch: bool = False) -> tuple[dict, list[dict]]:
    """``made``: what a recipe is for, a product (one portion) or, with ``batch``, goods made in the kitchen."""
    rows, ignored = _read(text, columns=BATCHES if batch else RECIPES, header=_BATCHES_HEAD if batch else _RECIPES_HEAD, need=("sku", "name"), max_rows=MAX_RECIPE_ROWS, what="rida")
    if rows and not ("qty" in rows[0][2] and ("item" in rows[0][2] or "item_name" in rows[0][2])):
        raise InvalidCatalog("Failis peavad olema veerud „Kogus“ ja „Koostisosa“ või „Kaubakood“.")
    goods = _Named(list(s.scalars(select(Item).where(Item.tenant_id == tenant_id).order_by(Item.id))), "kaupu")
    owners = goods if batch else _Named(list(s.scalars(
        select(Product).where(Product.tenant_id == tenant_id).order_by(Product.id))), "tooteid")
    item_by_id = {x.id: x for x in goods.rows}

    blocks: list[dict] = []
    block_of: dict[int, dict] = {}
    block: dict | None = None
    for line, cells, where in rows:
        def cell(key: str) -> str:
            return _cell(cells[where[key]]) if key in where and where[key] < len(cells) else ""

        def problem(text_: str) -> None:
            block["errors"].append(f"rida {line}: {text_}")

        try:
            sku, name = cell("sku"), cell("name")
            p, why = None, None
            if sku or name:
                try:
                    p = owners.number(sku) if sku else owners.name(name)
                    if p is None:
                        why = f"{'valmivat kaupa' if batch else 'toodet'} „{(sku or name)[:60]}“ ei ole; lisa see enne"
                    elif sku and name and _low(name) != _low(p.name):     # which one was meant is not ours to guess
                        why = f"{'kood' if batch else 'number'} {p.sku} on „{p.name}“, aga failis on nimi „{name[:60]}“"
                except _Bad as e:
                    why = str(e)
                same = block is not None and (p is not None and block["made"] is p
                                              or p is None and (block["sku"], block["name"]) == (sku, name))
                if not same:
                    block = block_of.get(p.id) if p else None
                if block is None:
                    block = _empty(line, p, p.sku if p else sku, p.name if p else name)
                    blocks.append(block)
                    if p:
                        block_of[p.id] = block
                if why:
                    problem(why)
            elif block is None:
                block = _empty(line, None, "", "")
                blocks.append(block)
                problem("valmiv kaup puudub; esimesel real peab olema selle kood või nimi" if batch else
                        "toode puudub; esimesel real peab olema tootenumber või toote nimi")
            made = block["made"]
            if made is not None and (gives := cell("yield")):
                try:
                    y = _qty(gives, cell("yield_unit"), made, MAX_BATCH_MICRO)
                    if block["yield"] not in (None, y):
                        problem(f"partiist valmib siin {qty_text(y, made.uom)}, eespool {qty_text(block['yield'], made.uom)}")
                    block["yield"] = block["yield"] or y
                except _Bad as e:
                    block["yield"] = block["yield"] or 0             # said here; not "missing" as well
                    problem(f"valmib: {e}")
            code, item_name = cell("item"), cell("item_name")
            if not code and not item_name:
                raise _Bad("koostisosa puudub")
            it = goods.number(code) if code else goods.name(item_name)
            if it is None:
                raise _Bad(f"kaupa „{(code or item_name)[:60]}“ laokaupade seas ei ole; lisa see enne")
            if code and item_name and _low(item_name) != _low(it.name):
                raise _Bad(f"kood {code} on „{it.name}“, aga failis on nimi „{item_name[:60]}“")
            if not it.active:
                raise _Bad(f"kaup „{it.name}“ ei ole kasutusel")
            if batch and it is made:
                raise _Bad(f"„{it.name}“ ei saa kuluda iseenda valmistamiseks")
            if it.id in block["at"]:
                raise _Bad(f"„{it.name}“ on selles retseptis juba real {block['at'][it.id]}")
            block["at"][it.id] = line
            if not (raw := cell("qty")):
                raise _Bad(f"kaubal „{it.name}“ puudub kogus")
            q = _qty(raw, cell("unit"), it, MAX_BATCH_MICRO if batch else MAX_MICRO)
            block["lines"][it.id] = q
            if not batch and it.uom != "pcs" and q > MUCH:
                block["notes"].append(f"kontrolli: {it.name} {qty_text(q, it.uom)} ühe portsjoni kohta")
        except _Bad as e:
            if block is None:
                block = _empty(line, None, "", "")
                blocks.append(block)
            problem(str(e))

    later: dict[int, date] = {}
    of = Recipe.output_item_id if batch else Recipe.product_id
    for pid, day in s.execute(select(of, func.min(Recipe.valid_from)).where(
            Recipe.tenant_id == tenant_id, of.is_not(None), Recipe.valid_from > today).group_by(of)):
        later[pid] = day
    shown, todo, seen = [], [], []
    for b in blocks:
        p, changes, notes, action, current = b["made"], [], b["notes"], "error", None
        idle = p is not None and not batch and p.stock_mode != "recipe"      # sales do not use its recipe yet
        if p is not None:
            if batch and p.kind == "resale":
                b["errors"].append("see on müügikaup, mida ostetakse valmis; muuda enne kauba liiki")
            if batch and not p.active:
                b["errors"].append("kaup ei ole kasutusel")
            if batch and b["yield"] is None:
                b["errors"].append("kirjuta, kui palju ühest partiist valmib")
            if not batch and p.stock_mode == "item":
                b["errors"].append("toode müüb laokaupa otse; vali tootekaardil enne „Retsept“")
            if len(b["lines"]) > MAX_LINES:
                b["errors"].append(f"retseptis on üle {MAX_LINES} koostisosa")
            current = inventory.recipe_for(s, tenant_id, **_key(p, batch), on=today)
        if not b["errors"]:
            was = {ln.item_id: 0 for ln in current.lines} if current else {}
            for ln in current.lines if current else ():
                was[ln.item_id] += ln.qty_micro
            if batch and (before := current.yield_micro if current else None) != b["yield"]:
                changes.append({"field": "Partiist valmib", "before": qty_text(before, p.uom) if before else "",
                                "after": qty_text(b["yield"], p.uom)})
            for i, q in b["lines"].items():
                if was.get(i) != q:
                    u = item_by_id[i].uom
                    changes.append({"field": item_by_id[i].name, "before": qty_text(was[i], u) if i in was else "", "after": qty_text(q, u)})
            for i in [x for x in was if x not in b["lines"]]:
                changes.append({"field": item_by_id[i].name, "before": qty_text(was[i], item_by_id[i].uom), "after": "läheb välja"})
            # in the order of the file; what leaves the recipe comes last
            action = "new" if current is None else "change" if changes or idle else "same"
            if idle:
                notes.append("müük hakkab laost võtma retsepti järgi")
            if p.id in later and action != "same":
                notes.append(f"alates {later[p.id]:%d.%m.%Y} kehtib juba varem sisestatud järgmine retsept")
            if not p.active:
                notes.append("toode ei ole kasutusel; see jääb nii")
        shown.append({"line": b["line"], "sku": b["sku"], "name": b["name"], "action": action, "changes": changes,
                      "errors": b["errors"], "notes": notes})
        todo.append({"made": p, "was": current, "lines": list(b["lines"].items()), "yield": b["yield"] if batch else QTY_SCALE, "action": action})
        seen.append([p.id if p else None, (p.kind if batch else p.stock_mode) if p else None, current.id if current else None,
                     list(b["lines"].items()), b["yield"]])
    plan = {"rows": shown, "counts": _counts(shown), "new_groups": [], "ignored_columns": ignored}
    plan["hash"] = _hash(plan, seen, today.isoformat())
    return plan, todo


def _key(made: Product | Item, batch: bool) -> dict:
    return {"product_id": None, "output_item_id": made.id} if batch else {"product_id": made.id, "output_item_id": None}


def plan_recipes(s: Session, tenant_id: str, text: str, *, today: date, batch: bool = False) -> dict:
    return _recipes(s, tenant_id, text, today, batch=batch)[0]


def _locks(todo: list[dict], batch: bool) -> set[int]:
    """Whose rows the file holds while it writes: what is made and, in the kitchen's own recipes, what goes in."""
    return {r["made"].id for r in todo if r["made"]} | ({i for r in todo for i, _ in r["lines"]} if batch else set())


def apply_recipes(s: Session, tenant_id: str, text: str, *, seen_hash: str, now: datetime, today: date,
                  batch: bool = False) -> dict:
    """The caller writes the audit row and commits."""
    catalog._turn(s, tenant_id, "recipes-file")
    # F105: a recipe or a kind saved by hand meanwhile waits for us, or is seen below. set_recipe takes this lock too.
    of = Item if batch else Product
    todo = _recipes(s, tenant_id, text, today, batch=batch)[1]
    ids = _locks(todo, batch)
    s.scalars(select(of).where(of.tenant_id == tenant_id, of.id.in_(ids)).order_by(of.id)
              .with_for_update(key_share=True).execution_options(populate_existing=True)).all()
    shown, todo = _recipes(s, tenant_id, text, today, batch=batch)
    if not _locks(todo, batch) <= ids:                  # a name moved to other goods between the two readings
        raise Conflict(CHANGED)
    _done(s, tenant_id, shown, seen_hash)
    for r in todo:
        if r["action"] in ("new", "change"):
            inventory.set_recipe(s, tenant_id, **_key(r["made"], batch), lines=inventory.keep_loss(r["lines"], r["was"]), yield_micro=r["yield"],
                                 valid_from=today, now=now, today=today)
    return {"counts": shown["counts"], "new_groups": []}


# ------------------------------------------------------------------ the same files out


def _csv(head, rows) -> str:
    buf = io.StringIO()
    buf.write("\ufeff")
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow(head)
    w.writerows(rows)
    return buf.getvalue()


def export_goods(s: Session, tenant_id: str) -> str:
    groups = _Groups(list(s.scalars(select(ItemGroup).where(ItemGroup.tenant_id == tenant_id))))
    return _csv(GOODS.values(), (
        [_as_text(i.sku), _csv_text(i.name), KIND_ET[i.kind], UOM_ET[i.uom], _csv_text(groups.text(i.group_id))]
        for i in s.scalars(select(Item).where(Item.tenant_id == tenant_id, Item.active.is_(True)).order_by(Item.name, Item.id))))


def _ingredients(r: Recipe | None, items: dict[int, Item]) -> list[list[str]]:
    total: dict[int, int] = {}
    for ln in r.lines if r else ():
        total[ln.item_id] = total.get(ln.item_id, 0) + ln.qty_micro
    return [[_as_text(items[i].sku), _csv_text(items[i].name), *qty_text(q, items[i].uom).split(" ")] for i, q in total.items()]


def export_recipes(s: Session, tenant_id: str, *, today: date) -> str:
    """The recipes sales use today, in the form ``plan_recipes`` reads."""
    items = {i.id: i for i in s.scalars(select(Item).where(Item.tenant_id == tenant_id))}
    rows = []
    for p in s.scalars(select(Product).where(Product.tenant_id == tenant_id, Product.active.is_(True), Product.stock_mode == "recipe")
                       .order_by(Product.name, Product.id)):
        r = inventory.recipe_for(s, tenant_id, product_id=p.id, on=today)
        rows += [[_as_text(p.sku), _csv_text(p.name), *x] for x in _ingredients(r, items)]
    return _csv(RECIPES.values(), rows)


def export_batches(s: Session, tenant_id: str, *, today: date) -> str:
    """The batch recipes the kitchen uses today, in the form ``plan_recipes(batch=True)`` reads."""
    items = {i.id: i for i in s.scalars(select(Item).where(Item.tenant_id == tenant_id).order_by(Item.name, Item.id))}
    made = set(s.scalars(select(Recipe.output_item_id).where(Recipe.tenant_id == tenant_id, Recipe.output_item_id.is_not(None))))
    rows = []
    for it in [x for x in items.values() if x.id in made and x.active]:
        if r := inventory.recipe_for(s, tenant_id, output_item_id=it.id, on=today):
            gives = qty_text(r.yield_micro, it.uom).split(" ")
            rows += [[_as_text(it.sku), _csv_text(it.name), *gives, *x] for x in _ingredients(r, items)]
    return _csv(BATCHES.values(), rows)
