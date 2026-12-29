"""The prices of the price lists from a CSV file and back (ROADMAP_ONE part 3, row 1).

One row is one product, one column is one price list ("Hinnakiri: Sadam"). A cell is a price, "ei müüda"
(not sold at the places of that list) or empty: leave as it is. The rules are those of ``catalog_import``:
the file is shown first, one bad row refuses all of it, a price is only PROPOSED and a second person approves it.

- A column that is no known price list refuses the file: a mistyped name must not lose a column of prices.
- When the product's name is in the file, it must be the name of that product number.
- Base prices are in the file to compare with. They are changed by the products file only; a different one is told.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import catalog
from .catalog import InvalidCatalog
from .catalog_import import _HEADER, _Bad, _as_text, _cell, _price, _read
from .invoice_log import _csv_text, _euro
from .models import PriceVersion, Product
from .services import Conflict

PREFIX = "Hinnakiri: "
NOT_SOLD = "ei müüda"
_BASE = {"sku": "Tootenumber", "name": "Nimi", "price": "Põhihind"}


def _title(text: str) -> str:
    """As ``catalog_import._read`` reads the name of a column."""
    return " ".join(text.replace("€", "").replace("(", "").replace(")", "").lower().split())


def _low(text: str) -> str:
    return " ".join(text.casefold().split())


def _cents(text: str) -> int | None:
    return None if _low(text) == NOT_SOLD else _price(text)


def _show(cents: int | None) -> str:
    return NOT_SOLD if cents is None else f"{_euro(cents)} €"


def _said(v: PriceVersion) -> str:
    return "põhihind" if v.follows_base else _show(v.price_cents)


def _columns(lists: list[dict]) -> tuple[dict[str, str], dict[str, str]]:
    """({key: name to show}, {column title: key}). A list is found by "Hinnakiri: Sadam" or by "Sadam" alone."""
    columns = dict(_BASE)
    header = {t: k for t, k in _HEADER.items() if k in _BASE}
    for pl in lists:
        key = f"list:{pl['id']}"
        columns[key] = pl["name"]
        for title in (_title(PREFIX + pl["name"]), _title(pl["name"])):
            if title in _HEADER:
                continue                                    # a list called "Hind" needs its full title
            if title in header:
                raise InvalidCatalog(f"Hinnakirju nimega „{pl['name']}“ on mitu ja failis ei saa neil vahet teha.")
            header[title] = key
    return columns, header


def _work_out(s: Session, tenant_id: str, text: str, *, actor: str, now: datetime) -> tuple[dict, list[dict]]:
    lists = catalog.list_price_lists(s, tenant_id)
    if not lists:
        raise InvalidCatalog("Ühtegi hinnakirja pole. Lisa see enne kontoris.")
    columns, header = _columns(lists)
    rows, unknown = _read(text, columns=columns, header=header)
    ignored = [t for t in unknown if _title(t) in _HEADER]              # the other columns of the products file
    if wrong := [t for t in unknown if t not in ignored]:
        raise InvalidCatalog("Sellist hinnakirja ei ole: " + ", ".join(f"„{t}“" for t in wrong)
                             + ". Olemas on " + ", ".join(f"„{pl['name']}“" for pl in lists) + ".")
    used = [pl for pl in lists if f"list:{pl['id']}" in rows[0][2]]
    if not used:
        raise InvalidCatalog("Failis pole ühtegi hinnakirja veergu. Laadi fail kontorist alla ja täida see.")
    products = {p.sku: p for p in s.scalars(select(Product).where(Product.tenant_id == tenant_id))}
    base = catalog.current_prices(s, tenant_id, now)
    prices = {pl["id"]: catalog.current_prices(s, tenant_id, now, pl["id"]) for pl in used}
    waiting: dict[tuple[int, int], list[PriceVersion]] = {}
    for v in s.scalars(select(PriceVersion).where(
            PriceVersion.tenant_id == tenant_id, PriceVersion.status == "draft",
            PriceVersion.price_list_id.in_([pl["id"] for pl in used]), PriceVersion.valid_from <= now)
            .order_by(PriceVersion.created_at, PriceVersion.id)):
        waiting.setdefault((v.product_id, v.price_list_id), []).append(v)

    lines: dict[str, int] = {}
    shown, todo = [], []
    for line, cells, where in rows:
        errors: list[str] = []
        notes: list[str] = []
        changes: list[dict] = []
        propose: list[tuple[int, int | None]] = []
        withdraw: list[PriceVersion] = []

        def take(key: str, read=lambda t: t):
            """(is there anything, what)"""
            try:
                raw = _cell(cells[where[key]]) if key in where and where[key] < len(cells) else ""
                return (True, read(raw)) if raw else (False, None)
            except _Bad as e:
                errors.append(f"{columns[key]}: {e}")
                return False, None

        sku = (take("sku")[1] or "").upper()
        name = take("name")[1]
        p = products.get(sku)
        if not sku:
            if not errors:
                errors.append("tootenumber puudub")
        elif p is None:
            errors.append("sellise numbriga toodet ei ole; lisa see enne toodete failist")
        elif sku in lines:
            errors.append(f"sama tootenumber on juba real {lines[sku]}")
        elif name and _low(name) != _low(p.name):
            errors.append(f"tootenumber {sku} on tootel „{p.name}“, failis on „{name[:60]}“")
        lines.setdefault(sku, line)
        there, cents = take("price", _price)
        if p is not None and there and cents != base.get(p.id):
            notes.append("põhihind selle failiga ei muutu; muuda seda toodete failis")
        for pl in used:
            there, cents = take(f"list:{pl['id']}", _cents)
            if not there or p is None:
                continue
            current = prices[pl["id"]]
            same = p.id in current and current[p.id] == cents
            drafts = waiting.get((p.id, pl["id"]), [])
            others = [v for v in drafts if v.created_by != actor]
            if len(drafts) == 1 and drafts[0].price_cents == cents and not drafts[0].follows_base:
                notes.append(f"{pl['name']}: see hind juba ootab kinnitust")
                continue
            if not same and cents is not None and p.kind == "open_price":
                errors.append(f"{pl['name']}: see on vaba summaga toode; jäta hind tühjaks")
                continue
            if others and not same:
                errors.append(f"{pl['name']}: teise inimese hinnaettepanek ({_said(others[0])}) ootab otsust; "
                              "kinnita või lükka see enne tagasi")
                continue
            if mine := [v for v in drafts if v.created_by == actor]:
                withdraw += mine
                notes.append(f"{pl['name']}: sinu varasem ettepanek ({', '.join(_said(v) for v in mine)}) võetakse tagasi")
            if not same:
                propose.append((pl["id"], cents))
                at = ", ".join(o["name"] for o in pl["outlets"]) or "ükski müügikoht seda ei kasuta"
                before = _show(current[p.id]) if p.id in current else \
                    f"põhihind {_show(base[p.id])}" if p.id in base else ""
                changes.append({"field": f"{pl['name']} ({at})", "before": before, "after": _show(cents)})
        if p is not None and not p.active:
            notes.append("toode ei ole kasutusel; see jääb nii")
        action = "error" if errors else "change" if propose or withdraw else "same"
        shown.append({"line": line, "sku": sku, "name": p.name if p else name or "", "action": action,
                      "price_before_cents": None, "price_after_cents": None, "changes": changes, "errors": errors,
                      "notes": notes})
        todo.append({"product": p, "propose": propose, "withdraw": withdraw})
    plan = {"rows": shown, "counts": {k: sum(r["action"] == k for r in shown) for k in ("new", "change", "same", "error")},
            "new_groups": [], "prices": sum(len(r["propose"]) for r in todo), "ignored_columns": ignored}
    seen = [plan, [[r["propose"], [v.id for v in r["withdraw"]]] for r in todo]]
    plan["hash"] = hashlib.sha256(json.dumps(seen, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return plan, todo


def plan(s: Session, tenant_id: str, text: str, *, actor: str, now: datetime) -> dict:
    return _work_out(s, tenant_id, text, actor=actor, now=now)[0]


def apply(s: Session, tenant_id: str, text: str, *, seen_hash: str, actor: str, now: datetime) -> dict:
    """Do exactly what the person saw, all of it or nothing. The caller commits."""
    if s.get_bind().dialect.name == "postgresql":      # the same lock as catalog_import: one file of a company at a time
        s.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"catalog-import:{tenant_id}", 0))))
    shown, todo = _work_out(s, tenant_id, text, actor=actor, now=now)
    if shown["hash"] != seen_hash:
        raise Conflict("Hinnad on vahepeal muutunud. Vaata eelvaade uuesti üle.")
    if shown["counts"]["error"]:
        raise InvalidCatalog("Failis on vigaseid ridu; midagi ei loetud sisse.")
    for r in todo:
        for v in r["withdraw"]:
            catalog.reject_price(s, tenant_id, v.id, actor=actor, now=now, note="asendatud failist", withdraw=True)
        for list_id, cents in r["propose"]:
            catalog.propose_price(s, tenant_id, actor=actor, now=now, product_id=r["product"].id, price_list_id=list_id,
                                  price_cents=cents, reason="failist")
    return {"counts": shown["counts"], "prices": shown["prices"]}


def export_csv(s: Session, tenant_id: str, now: datetime) -> str:
    """The products in use with the prices of every list, in the form ``plan`` reads."""
    lists = catalog.list_price_lists(s, tenant_id)
    base = catalog.current_prices(s, tenant_id, now)
    prices = [catalog.current_prices(s, tenant_id, now, pl["id"]) for pl in lists]
    buf = io.StringIO()
    buf.write("\ufeff")
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow([*_BASE.values(), *(PREFIX + pl["name"] for pl in lists)])
    for p in s.scalars(select(Product).where(Product.tenant_id == tenant_id, Product.active.is_(True))
                       .order_by(Product.name, Product.id)):
        w.writerow([_as_text(p.sku), _csv_text(p.name), _euro(base[p.id]) if base.get(p.id) else "",
                    *("" if p.id not in c else NOT_SOLD if c[p.id] is None else _euro(c[p.id]) for c in prices)])
    return buf.getvalue()
