"""Products and prices from a CSV file (ROADMAP_ONE part 3, row 1).

The same file goes both ways: ``export_csv`` gives today's products, the owner changes them in a
spreadsheet, ``plan`` shows what the file would change and ``apply`` does exactly that.

- Nothing is guessed: one bad row and the whole file is refused, every problem named by its line.
- An empty cell of an existing product means "leave as it is". A new product needs a name, a price
  and a VAT class; the VAT class and the station may come from its group (catalog.group_defaults).
- A price is only PROPOSED here; a second person approves it (catalog.approve_price). A waiting
  proposal of somebody else is never overwritten; the person's own is replaced, and the plan says so.
- ``apply`` gets the hash of the plan the person saw and refuses when the outcome would now differ.
  So a second press or a repeated request changes nothing.

Base prices only; the price lists of single outlets are not in the file.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import catalog
from .catalog import InvalidCatalog
from .invoice_log import _csv_text, _euro
from .models import PriceVersion, Product, ProductBarcode, ProductGroup
from .services import Conflict, tax_rate_for

MAX_ROWS = 500
MAX_CHARS = 1_000_000
MAX_NAME = 200

COLUMNS = {"sku": "Tootenumber", "name": "Nimi", "price": "Hind KM-ga", "group": "Rühm", "tax": "Käibemaks",
           "station": "Valmistatakse", "barcodes": "Triipkoodid"}
_ALIASES = {"sku": ("tootenumber", "kood", "sku"), "name": ("nimi", "nimetus", "name"),
            "price": ("hind", "hind km-ga", "põhihind", "price"), "group": ("rühm", "tooterühm", "group"),
            "tax": ("käibemaks", "km", "vat"), "station": ("valmistatakse", "station"),
            "barcodes": ("triipkoodid", "triipkood", "vöötkood", "vöötkoodid", "ean", "barcode")}
_HEADER = {a: k for k, names in _ALIASES.items() for a in names}
TAX_ET = {"standard": "Tavamäär", "reduced": "Vähendatud määr", "zero": "0 %"}
STATION_ET = {"kitchen": "Köök", "bar": "Baar", "none": "Ei kuhugi"}
FIELD_ET = {"name": "nimi", "group_id": "rühm", "tax_category": "käibemaks", "prep_station": "valmistatakse",
            "barcodes": "triipkoodid"}
_PRICE = re.compile(r"(\d{1,6})(?:[.,](\d{1,2}))?")
_AS_TEXT = re.compile(r'="([^"]*)"')


class _Bad(Exception):
    """A problem of one row, in the words shown to the person."""


# ------------------------------------------------------------------ reading


def _cell(value: str | None) -> str:
    text = (value or "").strip()
    if m := _AS_TEXT.fullmatch(text):                      # our own export writes numbers as text for spreadsheets
        text = m[1].strip()
    if text[:1] == "'" and text[1:].lstrip()[:1] in ("=", "+", "-", "@"):      # invoice_log._csv_text
        text = text[1:]
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise _Bad("lahtris on reavahetus või muu nähtamatu märk")
    return text


def _read(text: str, *, columns: dict[str, str] = COLUMNS, header: dict[str, str] = _HEADER, need: tuple[str, ...] = ("sku",),
          max_rows: int = MAX_ROWS, what: str = "toodet") -> tuple[list[tuple[int, list[str], dict[str, int]]], list[str]]:
    """The rows as (line, cells, which column is where). ``need``: at least one of these columns must be there."""
    text = text.removeprefix("\ufeff")
    if len(text) > MAX_CHARS:
        raise InvalidCatalog("Fail on liiga suur. Jaga see väiksemateks failideks.")
    head = text.lstrip("\r\n").split("\n", 1)[0]
    delimiter = max(";\t,", key=head.count)
    try:
        reader = csv.reader(io.StringIO(text), delimiter=delimiter, strict=True)
        rows = [(reader.line_num, r) for r in reader if any(c.strip() for c in r)]
    except csv.Error as e:
        raise InvalidCatalog("Faili ei saa lugeda: jutumärgid või veerud on katki. Salvesta tabel uuesti CSV-failina.") from e
    if not rows:
        raise InvalidCatalog("Fail on tühi.")
    where: dict[str, int] = {}
    ignored = []
    for i, title in enumerate(rows[0][1]):
        key = header.get(" ".join(title.replace("€", "").replace("(", "").replace(")", "").lower().split()))
        if key is None:
            if title.strip():
                ignored.append(title.strip()[:60])
        elif key in where:
            raise InvalidCatalog(f"Veerg „{columns[key]}“ on failis kaks korda.")
        else:
            where[key] = i
    if not any(k in where for k in need):
        raise InvalidCatalog("Failis puudub veerg " + " või ".join(f"„{columns[k]}“" for k in need) + ". Esimesel real peavad olema veergude nimed.")
    if len(rows) == 1:
        raise InvalidCatalog(f"Failis pole ühtegi {what}.")
    if len(rows) - 1 > max_rows:
        raise InvalidCatalog(f"Failis on {len(rows) - 1} {what}, korraga mahub {max_rows}. Jaga see osadeks.")
    return [(line, r, where) for line, r in rows[1:]], ignored


def _price(text: str) -> int:
    clean = re.sub(r"[\s\u00a0\u202f]", "", text.replace("€", ""))
    m = _PRICE.fullmatch(clean)
    if not m:
        raise _Bad(f"hind „{text[:30]}“ ei ole arusaadav; kirjuta näiteks 6,50")
    cents = int(m[1]) * 100 + int((m[2] or "0").ljust(2, "0"))
    if cents == 0:
        raise _Bad("hind on 0; tasuta toode lisa käsitsi")
    if cents > catalog.MAX_PRICE_CENTS:
        raise _Bad("hind on üle 100 000 €")
    return cents


def _tax(text: str, rates: dict[str, int]) -> str:
    low = " ".join(text.lower().split())
    for key, label in TAX_ET.items():
        if low in (key, label.lower()):
            return key
    if m := re.fullmatch(r"(\d{1,2})(?:[.,](\d))?\s*%?", low):
        bp = int(m[1]) * 100 + int(m[2] or 0) * 10
        found = [k for k, r in rates.items() if r == bp]
        if len(found) == 1:
            return found[0]
    raise _Bad(f"käibemaks „{text[:30]}“ ei ole kehtiv määr; sobivad "
               + ", ".join(f"{TAX_ET[k]} ({r / 100:g} %)" if k != "zero" else TAX_ET[k] for k, r in rates.items()))


def _station(text: str) -> str:
    low = " ".join(text.lower().split())
    for key, label in STATION_ET.items():
        if low in (key, label.lower()):
            return key
    raise _Bad(f"„Valmistatakse“ väärtus „{text[:30]}“ ei sobi; vali Köök, Baar või Ei kuhugi")


def _codes(text: str) -> list[str]:
    out = []
    for code in re.split(r"[\s,;|/]+", text):
        if not code:
            continue
        if not (code.isdigit() and code.isascii()) or len(code) > 32:
            raise _Bad(f"triipkood „{code[:32]}“ peab olema ainult numbrid; "
                       "tabelis vorminda see veerg tekstiks, muidu läheb kood katki")
        if code not in out:
            out.append(code)
    return out


# ------------------------------------------------------------------ groups


class _Groups:
    """Product groups by name or by path ("Joogid > Kuumad joogid"), with those the file would add."""

    def __init__(self, rows: list[ProductGroup]):
        self.by_id = {g.id: g for g in rows}
        self.path = {g.id: self._path(g) for g in rows}
        self.new: list[tuple[str, ...]] = []

    def _path(self, g: ProductGroup) -> tuple[str, ...]:
        names, seen = [], set()
        node = g
        while node is not None and node.id not in seen:
            seen.add(node.id)
            names.append(node.name)
            node = self.by_id.get(node.parent_id)
        return tuple(reversed(names))

    def text(self, group_id: int | None) -> str:
        return " > ".join(self.path[group_id]) if group_id in self.path else ""

    def find(self, text: str, current: int | None) -> int | tuple[str, ...]:
        """The id of the group, or the path of one to be made."""
        want = " ".join(text.lower().split())
        if current is not None and want in (self.text(current).lower(), self.by_id[current].name.lower()):
            return current
        hits = [i for i in self.by_id if self.text(i).lower() == want] or \
            [i for i, g in self.by_id.items() if g.name.lower() == want]
        if len(hits) > 1:
            raise _Bad(f"rühmi nimega „{text[:60]}“ on mitu; kirjuta ülemrühm ette, näiteks Joogid > Kuumad")
        if hits:
            if not self.by_id[hits[0]].active:
                raise _Bad(f"rühm „{text[:60]}“ ei ole kasutusel")
            return hits[0]
        parts = tuple(" ".join(p.split()) for p in text.split(">"))
        if not all(parts) or any(len(p) > 100 for p in parts) or len(parts) > 5:
            raise _Bad(f"rühma nimi „{text[:60]}“ ei sobi")
        for depth in range(1, len(parts) + 1):
            part = parts[:depth]
            there = self.existing(part)
            if there is not None and not self.by_id[there].active:
                raise _Bad(f"rühm „{' > '.join(part)}“ ei ole kasutusel")
            if there is None and all(self._low(p) != self._low(part) for p in self.new):
                self.new.append(part)
        return parts

    def defaults(self, group: int | tuple[str, ...] | None) -> dict:
        """catalog.group_defaults, also for a group the file would add: it starts with what stands above it."""
        while isinstance(group, tuple):
            group = self.existing(group) or group[:-1] or None
        return catalog.group_defaults(self.by_id, group)

    @staticmethod
    def _low(path: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(p.lower() for p in path)

    def existing(self, path: tuple[str, ...]) -> int | None:
        hits = [i for i, p in self.path.items() if self._low(p) == self._low(path)]
        if len(hits) > 1:
            raise _Bad(f"rühmi nimega „{' > '.join(path)}“ on mitu; muuda kontoris üks nimi ära")
        return hits[0] if hits else None


# ------------------------------------------------------------------ what the file would do


def _work_out(s: Session, tenant_id: str, text: str, *, actor: str, now: datetime, today: date) -> tuple[dict, list[dict]]:
    """(the plan as shown, the same rows with what to write)."""
    rows, ignored = _read(text)
    products = {p.sku: p for p in s.scalars(select(Product).where(Product.tenant_id == tenant_id))}
    groups = _Groups(list(s.scalars(select(ProductGroup).where(ProductGroup.tenant_id == tenant_id)
                                    .order_by(ProductGroup.id))))
    codes: dict[int, list[str]] = {}
    owner_of: dict[str, int] = {}
    for pid, code in s.execute(select(ProductBarcode.product_id, ProductBarcode.code)
                               .where(ProductBarcode.tenant_id == tenant_id).order_by(ProductBarcode.id)):
        codes.setdefault(pid, []).append(code)
        owner_of[code] = pid
    sku_of = {p.id: p.sku for p in products.values()}
    prices = catalog.current_prices(s, tenant_id, now)
    waiting: dict[int, list[PriceVersion]] = {}
    for v in s.scalars(select(PriceVersion).where(
            PriceVersion.tenant_id == tenant_id, PriceVersion.status == "draft", PriceVersion.price_list_id.is_(None),
            PriceVersion.valid_from <= now).order_by(PriceVersion.created_at, PriceVersion.id)):
        waiting.setdefault(v.product_id, []).append(v)
    rates = {k: tax_rate_for(s, k, today) for k in TAX_ET}

    sku_lines: dict[str, int] = {}
    code_lines: dict[str, int] = {}
    shown, todo = [], []
    for line, cells, where in rows:
        errors: list[str] = []
        notes: list[str] = []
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

        take("sku", str.upper)
        sku = got["sku"]
        p = products.get(sku) if sku else None
        take("name")
        take("price", _price)
        take("group", lambda t: groups.find(t, p.group_id if p else None))
        take("tax", lambda t: _tax(t, rates))
        take("station", _station)
        take("barcodes", _codes)

        if not sku and not errors:
            errors.append("tootenumber puudub")
        elif sku and len(sku) > 64:
            errors.append("tootenumber on pikem kui 64 märki")
        elif sku and sku in sku_lines:
            errors.append(f"sama tootenumber on juba real {sku_lines[sku]}")
        elif sku:
            sku_lines[sku] = line
        if got["name"] and len(got["name"]) > MAX_NAME:
            errors.append(f"nimi on pikem kui {MAX_NAME} märki")
        for code in got["barcodes"] or []:
            if code in code_lines:
                errors.append(f"triipkood {code} on juba real {code_lines[code]}")
            elif code in owner_of and (p is None or owner_of[code] != p.id):
                errors.append(f"triipkood {code} on juba tootel {sku_of[owner_of[code]]}")
            else:
                code_lines[code] = line

        changes: list[dict] = []
        fields: dict = {}
        price = None
        withdraw: list[PriceVersion] = []

        def change(key: str, before: str, after: str) -> None:
            changes.append({"field": FIELD_ET[key], "before": before, "after": after})

        def group_text(g) -> str:
            return " > ".join(g) if isinstance(g, tuple) else groups.text(g)

        if p is None:
            given = groups.defaults(got["group"])
            for key, text in (("tax", TAX_ET), ("station", STATION_ET)):
                if got[key] is None and key not in unread and given[key] is not None:
                    got[key] = given[key]
                    notes.append(f"{COLUMNS[key].lower()} „{text[given[key]]}“ rühmalt {groups.text(given[f'{key}_from'])}")
            for key in ("name", "price", "tax"):
                if got[key] is None and key not in unread:
                    errors.append(f"uuel tootel puudub {COLUMNS[key].split()[0].lower()}")
            fields = {"name": got["name"], "group_id": got["group"], "tax_category": got["tax"],
                      "prep_station": got["station"] or "kitchen", "barcodes": got["barcodes"] or []}
            price = got["price"]
            if not errors:
                change("group_id", "", group_text(got["group"]) or "rühmata")
                change("tax_category", "", TAX_ET[got["tax"]])
                change("prep_station", "", STATION_ET[fields["prep_station"]])
                if fields["barcodes"]:
                    change("barcodes", "", ", ".join(fields["barcodes"]))
        else:
            now_station = p.prep_station or "none"
            for key, value, was, show in (
                    ("name", got["name"], p.name, str), ("group_id", got["group"], p.group_id, group_text),
                    ("tax_category", got["tax"], p.tax_category, TAX_ET.get),
                    ("prep_station", got["station"], now_station, STATION_ET.get),
                    ("barcodes", got["barcodes"], codes.get(p.id, []), ", ".join)):
                if value is not None and value != was and not (key == "barcodes" and sorted(value) == sorted(was)):
                    fields[key] = value
                    change(key, show(was) or "", show(value))
            if got["price"] is not None and p.kind == "open_price":
                errors.append("see on vaba summaga toode; jäta hind tühjaks")
            elif got["price"] is not None:
                drafts = waiting.get(p.id, [])
                others = [v for v in drafts if v.created_by != actor]
                mine = [v for v in drafts if v.created_by == actor]
                same = [v for v in drafts if v.price_cents == got["price"]]
                if same and len(drafts) == 1:
                    notes.append("see hind juba ootab kinnitust")
                elif others and got["price"] != prices.get(p.id):
                    errors.append(f"teise inimese hinnaettepanek {_euro(others[0].price_cents)} € ootab otsust; "
                                  "kinnita või lükka see enne tagasi")
                else:
                    withdraw = mine
                    if got["price"] != prices.get(p.id):
                        price = got["price"]
                    if mine:
                        notes.append("sinu varasem ettepanek " + ", ".join(f"{_euro(v.price_cents)} €" for v in mine)
                                     + " võetakse tagasi")
            if not p.active:
                notes.append("toode ei ole kasutusel; see jääb nii")
        action = "error" if errors else "new" if p is None else \
            "change" if fields or price is not None or withdraw else "same"
        shown.append({"line": line, "sku": sku or "", "name": got["name"] or (p.name if p else ""), "action": action,
                      "price_before_cents": prices.get(p.id) if p else None,
                      "price_after_cents": price if action in ("new", "change") else None,
                      "changes": changes, "errors": errors, "notes": notes})
        todo.append({"product": p, "sku": sku, "fields": fields, "price": price, "withdraw": withdraw,
                     "action": action})
    counts = {k: sum(r["action"] == k for r in shown) for k in ("new", "change", "same", "error")}
    plan = {"rows": shown, "counts": counts, "new_groups": [" > ".join(g) for g in groups.new],
            "prices": sum(r["price"] is not None and r["action"] != "error" for r in todo),
            "ignored_columns": ignored}
    seen = [plan, [[v.id for v in r["withdraw"]] for r in todo], [r["product"].version if r["fields"] and r["product"]
                                                                 else None for r in todo]]
    plan["hash"] = hashlib.sha256(json.dumps(seen, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return {**plan, "_new_groups": groups.new, "_groups": groups}, todo


def plan(s: Session, tenant_id: str, text: str, *, actor: str, now: datetime, today: date) -> dict:
    shown, _todo = _work_out(s, tenant_id, text, actor=actor, now=now, today=today)
    return {k: v for k, v in shown.items() if not k.startswith("_")}


def apply(s: Session, tenant_id: str, text: str, *, seen_hash: str, actor: str, now: datetime, today: date) -> dict:
    """Do exactly what the person saw, all of it or nothing. The caller commits."""
    if s.get_bind().dialect.name == "postgresql":      # one import of a company at a time (SQLite: one writer)
        s.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"catalog-import:{tenant_id}", 0))))
    shown, todo = _work_out(s, tenant_id, text, actor=actor, now=now, today=today)
    if shown["hash"] != seen_hash:
        raise Conflict("Tooted või hinnad on vahepeal muutunud. Vaata eelvaade uuesti üle.")
    if shown["counts"]["error"]:
        raise InvalidCatalog("Failis on vigaseid ridu; midagi ei loetud sisse.")
    groups: _Groups = shown["_groups"]
    made: dict[tuple[str, ...], int] = {}

    def group_id(g) -> int | None:
        return made[groups._low(g)] if isinstance(g, tuple) else g

    for path in shown["_new_groups"]:                   # parents come before their children
        parent = None
        if len(path) > 1:
            up = path[:-1]
            parent = made.get(groups._low(up)) or groups.existing(up)
        made[groups._low(path)] = catalog.save_group(s, tenant_id, now=now, name=path[-1], parent_id=parent).id
    reason = "failist"
    for r in todo:
        p, fields = r["product"], dict(r["fields"])
        if "group_id" in fields:
            fields["group_id"] = group_id(fields["group_id"])
        if r["action"] == "new":
            catalog.create_product(s, tenant_id, actor=actor, now=now, sku=r["sku"], base_price_cents=r["price"],
                                   reason=reason, **fields)
        elif r["action"] == "change":
            for v in r["withdraw"]:
                catalog.reject_price(s, tenant_id, v.id, actor=actor, now=now, note="asendatud failist", withdraw=True)
            if fields:
                codes = fields.pop("barcodes", None)
                catalog.update_product(s, tenant_id, p.id, now=now, expected_version=p.version, fields=fields,
                                       barcodes=codes)
            if r["price"] is not None:
                catalog.propose_price(s, tenant_id, actor=actor, now=now, product_id=p.id, price_list_id=None,
                                      price_cents=r["price"], reason=reason)
    return {"counts": shown["counts"], "prices": shown["prices"], "new_groups": shown["new_groups"]}


# ------------------------------------------------------------------ the same file out


def _as_text(value: str) -> str:
    """Digits as a text formula: a spreadsheet would turn 4740012345678 into 4,74E+12 and 007 into 7."""
    return f'="{value}"' if re.fullmatch(r"[\d ]+", value) else _csv_text(value)


def export_csv(s: Session, tenant_id: str, now: datetime) -> str:
    """The products in use, in the form ``plan`` reads. Read back unchanged it changes nothing."""
    groups = _Groups(list(s.scalars(select(ProductGroup).where(ProductGroup.tenant_id == tenant_id))))
    codes: dict[int, list[str]] = {}
    for pid, code in s.execute(select(ProductBarcode.product_id, ProductBarcode.code)
                               .where(ProductBarcode.tenant_id == tenant_id).order_by(ProductBarcode.id)):
        codes.setdefault(pid, []).append(code)
    prices = catalog.current_prices(s, tenant_id, now)
    buf = io.StringIO()
    buf.write("\ufeff")
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow(COLUMNS.values())
    for p in s.scalars(select(Product).where(Product.tenant_id == tenant_id, Product.active.is_(True))
                       .order_by(Product.name, Product.id)):
        price = None if p.kind == "open_price" else prices.get(p.id)
        w.writerow([_as_text(p.sku), _csv_text(p.name), _euro(price) if price else "",
                    _csv_text(groups.text(p.group_id)), TAX_ET[p.tax_category], STATION_ET[p.prep_station or "none"],
                    _as_text(" ".join(codes.get(p.id, [])))])
    return buf.getvalue()
