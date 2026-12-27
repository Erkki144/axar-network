"""Sales of a period for the office: by product, hour, person and place (ROADMAP_ONE part 3, row 2).

The same money as the daily report, the day closing (Z) and the invoice log, only split differently:
a sale counts on its own business day, a refund on the day it was paid back (F76), and cash rounding
is not sales. Every split adds up to the same totals; ``tests/test_sales_report.py`` compares them
all. A refund is counted for the person, hour and place that paid it back.

The comparison is the same length of time a whole number of weeks earlier, so that a Monday is
compared with a Monday. Read only; a location manager sees only their own places.
"""

from __future__ import annotations

import csv
import io
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import Settings
from .invoice_log import _csv_text, _euro
from .models import Location, Product, Refund, RefundLine, Register, Sale, SaleLine

MAX_DAYS = 92
SPLITS = {"product": "Toode", "hour": "Tund", "person": "Inimene", "place": "Müügikoht"}
_ZERO = {"sale_count": 0, "refund_count": 0, "sales_cents": 0, "sales_vat_cents": 0, "refunds_cents": 0,
         "refunds_vat_cents": 0}


def _in(doc, tenant_id: str, first: date, last: date, places: set[int] | None) -> list:
    """Documents (Sale or Refund, joined to their Register) of these business days and places."""
    out = [doc.tenant_id == tenant_id, doc.business_date >= first, doc.business_date <= last]
    if places is not None:
        out.append(Register.location_id.in_(places))
    return out


def _finish(row: dict) -> dict:
    row["net_cents"] = row["sales_cents"] - row["refunds_cents"]
    row["net_vat_cents"] = row["sales_vat_cents"] - row["refunds_vat_cents"]
    return row


def _documents(s: Session, tenant_id: str, first: date, last: date, places: set[int] | None):
    """(is it a sale, when, who, place, total, VAT) of every sale and refund, without loading their lines."""
    for doc, sale in ((Sale, True), (Refund, False)):
        q = (select(doc.created_at, doc.cashier_id, Register.location_id, doc.total_cents, doc.vat_cents)
             .join(Register, Register.id == doc.register_id).where(*_in(doc, tenant_id, first, last, places)))
        for row in s.execute(q):
            yield (sale, *row)


def _add(row: dict, sale: bool, total: int, vat: int) -> None:
    kind = "sales" if sale else "refunds"
    row["sale_count" if sale else "refund_count"] += 1
    row[f"{kind}_cents"] += total
    row[f"{kind}_vat_cents"] += vat


def change_pct(now_cents: int, before_cents: int) -> int | None:
    """Whole per cent, half away from zero; nothing to compare with = no per cent."""
    diff = now_cents - before_cents
    if before_cents <= 0:
        return None
    return (1 if diff >= 0 else -1) * ((200 * abs(diff) + before_cents) // (2 * before_cents))


def _by_product(s: Session, tenant_id: str, first: date, last: date, places: set[int] | None) -> list[dict]:
    rows: dict[int, dict] = {}

    def take(q, kind: str) -> None:
        for product_id, qty, gross, vat in s.execute(q):
            row = rows.setdefault(product_id, {
                "sold_qty": 0, "refunded_qty": 0, "sales_cents": 0, "sales_vat_cents": 0,
                "refunds_cents": 0, "refunds_vat_cents": 0})
            row["sold_qty" if kind == "sales" else "refunded_qty"] += int(qty)
            row[f"{kind}_cents"] += int(gross)
            row[f"{kind}_vat_cents"] += int(vat)

    take(select(SaleLine.product_id, func.sum(SaleLine.quantity), func.sum(SaleLine.gross_cents),
                func.sum(SaleLine.vat_cents))
         .join(Sale, Sale.id == SaleLine.sale_id).join(Register, Register.id == Sale.register_id)
         .where(*_in(Sale, tenant_id, first, last, places)).group_by(SaleLine.product_id), "sales")
    take(select(SaleLine.product_id, func.sum(RefundLine.quantity), func.sum(RefundLine.gross_cents),
                func.sum(RefundLine.vat_cents))
         .join(Refund, Refund.id == RefundLine.refund_id).join(SaleLine, SaleLine.id == RefundLine.sale_line_id)
         .join(Register, Register.id == Refund.register_id)
         .where(*_in(Refund, tenant_id, first, last, places)).group_by(SaleLine.product_id), "refunds")
    # One row per product also when it was renamed or repriced in between: the name it has now.
    known = {p.id: p for p in s.scalars(select(Product).where(Product.tenant_id == tenant_id, Product.id.in_(rows)))}
    out = [_finish({"product_id": k, "sku": known[k].sku, "name": known[k].name,
                    "qty": v["sold_qty"] - v["refunded_qty"], **v}) for k, v in rows.items()]
    return sorted(out, key=lambda r: (-r["net_cents"], r["name"], r["product_id"]))


def _totals(s: Session, tenant_id: str, first: date, last: date, places: set[int] | None) -> dict:
    row = dict(_ZERO)
    for sale, _at, _who, _place, total, vat in _documents(s, tenant_id, first, last, places):
        _add(row, sale, total, vat)
    return _finish(row)


def sales_report(s: Session, tenant_id: str, first: date, last: date, settings: Settings,
                 places: set[int] | None, names: dict[str, str]) -> dict:
    tz = ZoneInfo(settings.business_timezone)
    known = {x.id: x.name for x in s.scalars(select(Location).where(Location.tenant_id == tenant_id))}
    totals, hours, people, outlets = dict(_ZERO), {}, {}, {}
    for sale, at, who, place, total, vat in _documents(s, tenant_id, first, last, places):
        for row in (totals, hours.setdefault(at.astimezone(tz).hour, dict(_ZERO)),
                    people.setdefault(who, dict(_ZERO)), outlets.setdefault(place, dict(_ZERO))):
            _add(row, sale, total, vat)
    _finish(totals)
    # The day starts at the cut-off hour: 01:00 belongs to the end of the evening, not to the morning.
    starts = settings.business_day_cutoff_hour
    by_net = lambda r: (-r["net_cents"], r["name"])      # noqa: E731

    days = (last - first).days + 1
    back = timedelta(days=(days + 6) // 7 * 7)
    before = _totals(s, tenant_id, first - back, last - back, places)
    return {
        "from": first.isoformat(), "to": last.isoformat(),
        "totals": {**totals, "average_sale_cents":
                   (2 * totals["sales_cents"] + totals["sale_count"]) // (2 * totals["sale_count"])
                   if totals["sale_count"] else None},
        "by_product": _by_product(s, tenant_id, first, last, places),
        "by_hour": [{"hour": h, **_finish(hours[h])} for h in sorted(hours, key=lambda h: (h - starts) % 24)],
        "by_person": sorted(({"staff_id": k, "name": names.get(k, k), **_finish(v)} for k, v in people.items()),
                            key=by_net),
        "by_place": sorted(({"location_id": k, "name": known.get(k, ""), **_finish(v)} for k, v in outlets.items()),
                           key=by_net),
        "previous": {"from": (first - back).isoformat(), "to": (last - back).isoformat(), "totals": before,
                     "change_cents": totals["net_cents"] - before["net_cents"],
                     "change_pct": change_pct(totals["net_cents"], before["net_cents"])},
    }


def sales_report_csv(data: dict, split: str) -> str:
    """One split as a semicolon CSV (UTF-8 with BOM), with the totals as its last row."""
    buf = io.StringIO()
    buf.write("\ufeff")
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    product = split == "product"
    w.writerow([SPLITS[split], *(["Kood", "Müüdud tk", "Tagastatud tk"] if product else ["Müüke", "Tagastusi"]),
                "Müük €", "Tagastused €", "Kokku €", "sh käibemaks €"])

    def row(name: str, r: dict, counts: list) -> None:
        w.writerow([name, *counts, _euro(r["sales_cents"]), _euro(-r["refunds_cents"]), _euro(r["net_cents"]),
                    _euro(r["net_vat_cents"])])

    rows = data[f"by_{split}"]
    for r in rows:
        name = f"{r['hour']:02d}:00" if split == "hour" else _csv_text(r["name"])
        row(name, r, [_csv_text(r["sku"]), r["sold_qty"], r["refunded_qty"]] if product
            else [r["sale_count"], r["refund_count"]])
    t = data["totals"]
    row("KOKKU", t, ["", sum(r["sold_qty"] for r in rows), sum(r["refunded_qty"] for r in rows)] if product
        else [t["sale_count"], t["refund_count"]])
    return buf.getvalue()
