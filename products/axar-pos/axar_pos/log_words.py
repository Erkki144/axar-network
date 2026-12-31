"""The stored detail of an activity-log entry, in words a person reads: names instead of numbers.

Only what is understood is said. The record itself is never changed, and the office shows it beside the words.
"""

import json
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Item, Product, Supplier, Warehouse

_KINDS = {"product": Product, "item": Item, "supplier": Supplier, "warehouse": Warehouse}
_NAMED = {  # key -> (what it is called, whose name it holds)
    "product": ("toode", "product"), "product_id": ("toode", "product"),
    "item": ("kaup", "item"), "output_item": ("valmib", "item"),
    "supplier": ("tarnija", "supplier"), "warehouse": ("ladu", "warehouse"),
}
_MONEY = {"value_cents": "väärtus", "cost_cents": "maksumus", "net_cents": "summa km-ta", "cents": "summa",
          "gain_cents": "ülejääk", "loss_cents": "puudujääk"}
_PLAIN = {"z_no": "Z nr", "name": "nimi", "code": "kood", "sku": "kood", "doc_no": "dokument", "credit_no": "kreeditarve",
          "invoice": "arve", "lines": "ridu", "version": "versioon", "revision": "versioon", "batches": "partiisid",
          "counted": "loetud kaupu", "note": "märkus", "reason": "põhjus", "prices": "hindu", "new_groups": "uusi rühmi"}


def euro(cents: int) -> str:
    return f"{'−' if cents < 0 else ''}{abs(cents) // 100},{abs(cents) % 100:02d} €"


def parse(detail: str | None) -> dict | None:
    """The detail as a record, or None when it is not one (older entries are plain text or key=value)."""
    if not detail or not detail.startswith("{"):
        return None
    try:
        d = json.loads(detail)
    except ValueError:                             # a long detail may be stored cut short
        return None
    return d if isinstance(d, dict) else None


def names(s: Session, tenant_id: str, details: list[dict]) -> dict[tuple[str, int], str]:
    """The names of everything these entries mention, asked once for each kind."""
    wanted: dict[str, set[int]] = {k: set() for k in _KINDS}
    for d in details:
        for key, (_, kind) in _NAMED.items():
            if type(d.get(key)) is int:
                wanted[kind].add(d[key])
        if "transfer" in d:
            wanted["warehouse"] |= {d[k] for k in ("from", "to") if type(d.get(k)) is int}
    return {(kind, i): name for kind, ids in wanted.items() if ids
            for i, name in s.execute(select(_KINDS[kind].id, _KINDS[kind].name).where(
                _KINDS[kind].tenant_id == tenant_id, _KINDS[kind].id.in_(ids)))}


def say(d: dict, known: dict[tuple[str, int], str], places: dict[int, str], tills: dict[int, str]) -> str | None:
    out = []
    for key, v in d.items():
        if v is None or isinstance(v, (dict, list, bool)):
            continue
        if key in _NAMED:
            label, kind = _NAMED[key]
            if type(v) is int:
                out.append(f"{label}: {known.get((kind, v), f'nr {v}')}")
        elif key in ("from", "to") and "transfer" in d:
            out.append(f"{'laost' if key == 'from' else 'lattu'}: {known.get(('warehouse', v), f'nr {v}')}")
        elif key in ("location", "location_id") and type(v) is int:
            out.append(f"koht: {places.get(v, f'nr {v}')}")
        elif key in ("register", "register_id") and type(v) is int:
            out.append(f"kassa: {tills.get(v, f'nr {v}')}")
        elif key == "business_date":
            try:
                out.append(f"päev: {date.fromisoformat(str(v)):%d.%m.%Y}")
            except ValueError:
                continue
        elif key in _MONEY and type(v) is int:
            out.append(f"{_MONEY[key]}: {euro(v)}")
        elif key in ("was", "now"):
            out.append(f"{'enne' if key == 'was' else 'nüüd'}: {v}")
        elif key in _PLAIN:
            out.append(f"{_PLAIN[key]}: {v}")
    return " · ".join(out) or None
