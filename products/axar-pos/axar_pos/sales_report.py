"""Sales of a period for the office: by product, group, profit, payment method, hour, person and place
(ROADMAP_ONE part 3, row 2).

The same money as the daily report, the day closing (Z) and the invoice log, only split differently:
a sale counts on its own business day, a refund on the day it was paid back (F76), and cash rounding
is not sales. Every split adds up to the same totals; ``tests/test_sales_report.py`` compares them
all. A refund is counted for the person, hour and place that paid it back.

The payment methods show the money itself, so they differ from the sales by the cash rounding. The profit is
counted without VAT and only from the sales whose cost is known; the rest is shown beside it, never as profit.

The comparison is the same length of time a whole number of weeks earlier, so that a Monday is
compared with a Monday. Read only; a location manager sees only their own places.
"""

from __future__ import annotations

import csv
import io
import json
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from .closing import METHODS
from .config import Settings
from .invoice_log import _csv_text, _euro
from .models import (Location, Payment, Product, Refund, RefundLine, Register, Sale, SaleGroupProof, SaleGroupReceiptProof, SaleLine,
                     StockMovement, Warehouse)
from .stock_refs import COMPACT_STRIDE, EXTENDED_BASE, EXTENDED_STRIDE

MAX_DAYS = 92
RETURNED = ("refund_restock", "refund_late_cost")
SPLITS = {"product": "Toode", "group": "Müügirühm müügihetkel", "profit": "Toode", "method": "Makseviis", "hour": "Tund", "person": "Inimene", "place": "Müügikoht", "register": "Kassa"}
ROW = {"product": "product_id", "group": "group_key", "profit": "product_id", "method": "method", "hour": "hour",
       "person": "staff_id", "place": "location_id", "register": "register_id"}      # what tells two rows of a split apart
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
    """(is it a sale, when, who, place, till, total, VAT) of every sale and refund, without loading their lines."""
    for doc, sale in ((Sale, True), (Refund, False)):
        q = (select(doc.created_at, doc.cashier_id, Register.location_id, Register.id, doc.total_cents, doc.vat_cents)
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
    return _per_cent(now_cents - before_cents, before_cents)


def _per_cent(part: int, whole: int) -> int | None:
    if whole <= 0:
        return None
    return (1 if part >= 0 else -1) * ((200 * abs(part) + whole) // (2 * whole))


def _line_costs(tenant_id: str, sales):
    """What each sold line of ``sales`` (a query of sale ids) took from the stock, in cents: (sale, line, cost).
    A line that took nothing, or goods whose price is not known yet, is not here: its cost is unknown, not zero."""
    M = StockMovement
    line = case((M.ref_line < EXTENDED_BASE, M.ref_line // COMPACT_STRIDE),
                else_=(M.ref_line - EXTENDED_BASE) // EXTENDED_STRIDE)
    return (select(M.ref_id.label("sale_id"), line.label("line_no"), func.sum(M.cogs_cents).label("cost"))
            .where(M.tenant_id == tenant_id, M.kind == "sale_consumption", M.ref_type == "sale", M.ref_id.in_(sales))
            .group_by(M.ref_id, line).having(func.sum(M.cogs_cents) > 0).subquery())


def _by_product(s: Session, tenant_id: str, first: date, last: date, places: set[int] | None) -> list[dict]:
    """Money with and without VAT, and the cost of the goods. ``costed_net_cents``: the part of the sales (without
    VAT, refunds taken off) whose cost is known; the profit is counted from that part only."""
    rows: dict[int, dict] = {}

    def take(q, kind: str) -> None:
        for product_id, qty, gross, vat, costed, cost in s.execute(q):
            row = rows.setdefault(product_id, {
                "sold_qty": 0, "refunded_qty": 0, "sales_cents": 0, "sales_vat_cents": 0,
                "refunds_cents": 0, "refunds_vat_cents": 0, "costed_net_cents": 0, "cost_cents": 0})
            sign = 1 if kind == "sales" else -1
            row["sold_qty" if kind == "sales" else "refunded_qty"] += int(qty)
            row[f"{kind}_cents"] += int(gross)
            row[f"{kind}_vat_cents"] += int(vat)
            row["costed_net_cents"] += sign * int(costed)
            row["cost_cents"] += int(cost)

    sold = _in(Sale, tenant_id, first, last, places)
    paid_back = _in(Refund, tenant_id, first, last, places)
    known_cost = _line_costs(tenant_id, select(Sale.id).join(Register, Register.id == Sale.register_id).where(*sold))
    take(select(SaleLine.product_id, func.sum(SaleLine.quantity), func.sum(SaleLine.gross_cents),
                func.sum(SaleLine.vat_cents),
                func.sum(case((known_cost.c.cost.is_not(None), SaleLine.net_cents), else_=0)),
                func.coalesce(func.sum(known_cost.c.cost), 0))
         .join(Sale, Sale.id == SaleLine.sale_id).join(Register, Register.id == Sale.register_id)
         .outerjoin(known_cost, (known_cost.c.sale_id == SaleLine.sale_id) & (known_cost.c.line_no == SaleLine.line_no))
         .where(*sold).group_by(SaleLine.product_id), "sales")
    # Goods put back into the stock give their cost back; what was thrown away stays a cost.
    was_cost = _line_costs(tenant_id, select(Refund.original_sale_id).join(Register, Register.id == Refund.register_id)
                           .where(*paid_back))
    M = StockMovement
    back = (select(M.ref_id.label("refund_id"), M.ref_line.label("line_no"), func.sum(M.cogs_cents).label("cost"))
            .where(M.tenant_id == tenant_id, M.ref_type == "refund", M.kind.in_(RETURNED),
                   M.ref_id.in_(select(Refund.id).join(Register, Register.id == Refund.register_id).where(*paid_back)))
            .group_by(M.ref_id, M.ref_line).subquery())
    take(select(SaleLine.product_id, func.sum(RefundLine.quantity), func.sum(RefundLine.gross_cents),
                func.sum(RefundLine.vat_cents),
                func.sum(case((was_cost.c.cost.is_not(None), RefundLine.net_cents), else_=0)),
                func.coalesce(func.sum(back.c.cost), 0))
         .join(Refund, Refund.id == RefundLine.refund_id).join(SaleLine, SaleLine.id == RefundLine.sale_line_id)
         .join(Register, Register.id == Refund.register_id)
         .outerjoin(was_cost, (was_cost.c.sale_id == SaleLine.sale_id) & (was_cost.c.line_no == SaleLine.line_no))
         .outerjoin(back, (back.c.refund_id == RefundLine.refund_id) & (back.c.line_no == RefundLine.line_no))
         .where(*paid_back).group_by(SaleLine.product_id), "refunds")
    # One row per product also when it was renamed or repriced in between: the name it has now.
    known = {p.id: p for p in s.scalars(select(Product).where(Product.tenant_id == tenant_id, Product.id.in_(rows)))}
    out = [_profit(_finish({"product_id": k, "sku": known[k].sku, "name": known[k].name, "group_id": known[k].group_id,
                            "qty": v["sold_qty"] - v["refunded_qty"], **v})) for k, v in rows.items()]
    return sorted(out, key=lambda r: (-r["net_cents"], r["name"], r["product_id"]))


def _profit(row: dict) -> dict:
    row["uncosted_net_cents"] = row["net_cents"] - row["net_vat_cents"] - row["costed_net_cents"]
    row["profit_cents"] = row["costed_net_cents"] - row["cost_cents"]
    row["margin_pct"] = _per_cent(row["profit_cents"], row["costed_net_cents"])
    return row


def _by_group(s: Session, tenant_id: str, first: date, last: date, places: set[int] | None) -> list[dict]:
    # The original sale line is authoritative for both a sale and its refund.
    # Group by whole recorded path (including IDs/names), never current tree.
    rows = {}
    late = SaleGroupReceiptProof.inbox_id.is_not(None)
    path = func.coalesce(SaleLine.reporting_group_path, case((late, SaleGroupProof.path), else_=None))
    def evidence(q):
        return q.outerjoin(SaleGroupProof, (SaleGroupProof.sale_line_id == SaleLine.id)
                           & (SaleGroupProof.tenant_id == tenant_id)
                           & (SaleLine.reporting_group_path.is_(None))).outerjoin(
                               SaleGroupReceiptProof, (SaleGroupReceiptProof.inbox_id == SaleGroupProof.inbox_id)
                               & (SaleGroupReceiptProof.tenant_id == tenant_id)).group_by(path, late)
    for kind, q in (
        ("sales", evidence(select(path, late, func.sum(SaleLine.quantity),
                         func.sum(SaleLine.gross_cents), func.sum(SaleLine.vat_cents),
                         func.max(SaleGroupReceiptProof.received_at))
         .join(Sale, Sale.id == SaleLine.sale_id).join(Register, Register.id == Sale.register_id)
         .where(SaleLine.tenant_id == tenant_id, *_in(Sale, tenant_id, first, last, places)))),
        ("refunds", evidence(select(path, late, func.sum(RefundLine.quantity),
                           func.sum(RefundLine.gross_cents), func.sum(RefundLine.vat_cents),
                           func.max(SaleGroupReceiptProof.received_at))
         .join(Refund, Refund.id == RefundLine.refund_id).join(SaleLine, SaleLine.id == RefundLine.sale_line_id)
         .join(Register, Register.id == Refund.register_id)
         .where(SaleLine.tenant_id == tenant_id, RefundLine.tenant_id == tenant_id,
                *_in(Refund, tenant_id, first, last, places)))),
    ):
        for raw, supplemented, qty, gross, vat, received_at in s.execute(q):
            row = rows.setdefault(raw, {"sold_qty": 0, "refunded_qty": 0, "sales_cents": 0,
                                         "sales_vat_cents": 0, "refunds_cents": 0, "refunds_vat_cents": 0,
                                         "late_sales_cents": 0, "late_refunds_cents": 0,
                                         "late_evidence": False, "last_evidence_at": None})
            row["sold_qty" if kind == "sales" else "refunded_qty"] += int(qty)
            row[f"{kind}_cents"] += int(gross)
            row[f"{kind}_vat_cents"] += int(vat)
            if supplemented:
                row[f"late_{kind}_cents"] += int(gross)
                row["late_evidence"] = True
                at = received_at.isoformat()
                row["last_evidence_at"] = max(row["last_evidence_at"] or at, at)
    out = []
    for raw, row in rows.items():
        path = json.loads(raw) if raw is not None else None
        name = "Rühm teadmata (ajalooline viide puudub)" if path is None else (
            "Rühmata" if not path else " › ".join(part[1] for part in path))
        out.append(_finish({"path": path, "group_key": raw or "", "name": name, "qty": row["sold_qty"] - row["refunded_qty"], **row}))
    return sorted(out, key=lambda r: (-r["net_cents"], r["name"], json.dumps(r["path"])))


def _by_method(s: Session, tenant_id: str, first: date, last: date, places: set[int] | None) -> list[dict]:
    """Money received and paid back per payment method, as in the day closing (``closing.tender_split``) but added
    up by the database: a bill's own payments, and a quick sale by its one method. Cash is after rounding."""
    sold = _in(Sale, tenant_id, first, last, places)
    rows = {m: {"method": m, "sale_count": 0, "refund_count": 0, "received_cents": 0, "refunded_cents": 0}
            for m in METHODS}
    paid = (Payment.tenant_id == tenant_id, Payment.status.in_(("captured", "pending")))
    for method, n, amount in s.execute(
            select(Payment.method, func.count(func.distinct(Payment.sale_id)),
                   func.sum(Payment.amount_cents + case((Payment.method == "cash", Payment.rounding_cents), else_=0)))
            .join(Sale, Sale.id == Payment.sale_id).join(Register, Register.id == Sale.register_id)
            .where(*paid, *sold).group_by(Payment.method)):
        rows[method]["sale_count"] += n
        rows[method]["received_cents"] += int(amount)
    one = case((Sale.payment_method.in_(METHODS), Sale.payment_method), else_="cash")
    for method, n, due, total in s.execute(
            select(one, func.count(), func.sum(Sale.cash_due_cents), func.sum(Sale.total_cents))
            .join(Register, Register.id == Sale.register_id)
            .where(*sold, ~select(Payment.id).where(*paid, Payment.sale_id == Sale.id).exists()).group_by(one)):
        rows[method]["sale_count"] += n
        rows[method]["received_cents"] += int(due if method == "cash" else total)
    transfer = case((Refund.payment_method == "transfer", Refund.total_cents), else_=0)
    parts = {"cash": Refund.cash_paid_cents, "card": Refund.card_refund_cents, "transfer": transfer}
    got = s.execute(select(*[x for part in parts.values() for x in (
        func.coalesce(func.sum(part), 0), func.coalesce(func.sum(case((part > 0, 1), else_=0)), 0))])
        .join(Register, Register.id == Refund.register_id).where(*_in(Refund, tenant_id, first, last, places))).one()
    for i, method in enumerate(parts):
        rows[method]["refunded_cents"], rows[method]["refund_count"] = int(got[2 * i]), int(got[2 * i + 1])
    return [{**r, "net_cents": r["received_cents"] - r["refunded_cents"]} for r in rows.values()
            if r["sale_count"] or r["refund_count"]]


def _later_cost(s: Session, tenant_id: str, first: date, last: date, places: set[int] | None) -> int:
    """Cost booked in these days that is not from these days' sales: an invoice that came later with another price."""
    M = StockMovement
    q = (select(func.coalesce(func.sum(M.cogs_cents), 0)).join(Warehouse, Warehouse.id == M.warehouse_id)
         .where(M.tenant_id == tenant_id, M.business_date >= first, M.business_date <= last,
                M.kind.not_in(("sale_consumption", *RETURNED))))
    return int(s.scalar(q if places is None else q.where(Warehouse.location_id.in_(places))))


def _totals(s: Session, tenant_id: str, first: date, last: date, places: set[int] | None) -> dict:
    row = dict(_ZERO)
    for doc, sale in ((Sale, True), (Refund, False)):          # added up by the database: nothing else is needed of them
        n, total, vat = s.execute(select(func.count(), func.coalesce(func.sum(doc.total_cents), 0),
                                         func.coalesce(func.sum(doc.vat_cents), 0)).select_from(doc)
                                  .join(Register, Register.id == doc.register_id)
                                  .where(*_in(doc, tenant_id, first, last, places))).one()
        kind = "sales" if sale else "refunds"
        row["sale_count" if sale else "refund_count"] = int(n)
        row[f"{kind}_cents"], row[f"{kind}_vat_cents"] = int(total), int(vat)
    return _finish(row)


def sales_report(s: Session, tenant_id: str, first: date, last: date, settings: Settings,
                 places: set[int] | None, names: dict[str, str], documents: list | None = None) -> dict:
    """``documents``: these places' sales and refunds when they are read already (``side_by_side``)."""
    tz = ZoneInfo(settings.business_timezone)
    known = {x.id: x.name for x in s.scalars(select(Location).where(Location.tenant_id == tenant_id))}
    tills = {r.id: f"{r.name} · {known.get(r.location_id, '')}" for r in s.scalars(select(Register).where(
        Register.tenant_id == tenant_id))}
    totals, hours, people, outlets, registers = dict(_ZERO), {}, {}, {}, {}
    if documents is None:
        documents = _documents(s, tenant_id, first, last, places)
    for sale, at, who, place, till, total, vat in documents:
        for row in (totals, hours.setdefault(at.astimezone(tz).hour, dict(_ZERO)),
                    people.setdefault(who, dict(_ZERO)), outlets.setdefault(place, dict(_ZERO)),
                    registers.setdefault(till, dict(_ZERO))):
            _add(row, sale, total, vat)
    _finish(totals)
    # The day starts at the cut-off hour: 01:00 belongs to the end of the evening, not to the morning.
    starts = settings.business_day_cutoff_hour
    by_net = lambda r: (-r["net_cents"], r["name"])      # noqa: E731

    days = (last - first).days + 1
    back = timedelta(days=(days + 6) // 7 * 7)
    before = _totals(s, tenant_id, first - back, last - back, places)
    products = _by_product(s, tenant_id, first, last, places)
    methods = _by_method(s, tenant_id, first, last, places)
    profit = _profit({k: sum(r[k] for r in products) for k in ("net_cents", "net_vat_cents", "costed_net_cents",
                                                               "cost_cents")})
    return {
        "from": first.isoformat(), "to": last.isoformat(),
        "totals": {**totals, "average_sale_cents":
                   (2 * totals["sales_cents"] + totals["sale_count"]) // (2 * totals["sale_count"])
                   if totals["sale_count"] else None},
        "profit": {**profit, "later_cost_cents": _later_cost(s, tenant_id, first, last, places)},
        "by_product": products,
        "by_group": _by_group(s, tenant_id, first, last, places),
        "by_profit": sorted(products, key=lambda r: (-r["profit_cents"], r["name"], r["product_id"])),
        "by_method": methods,
        "money_cents": sum(r["net_cents"] for r in methods),
        "by_hour": [{"hour": h, **_finish(hours[h])} for h in sorted(hours, key=lambda h: (h - starts) % 24)],
        "by_person": sorted(({"staff_id": k, "name": names.get(k, k), **_finish(v)} for k, v in people.items()),
                            key=by_net),
        "by_place": sorted(({"location_id": k, "name": known.get(k, ""), **_finish(v)} for k, v in outlets.items()),
                           key=by_net),
        "by_register": sorted(({"register_id": k, "name": tills.get(k, ""), **_finish(v)}
                               for k, v in registers.items()), key=by_net),
        "previous": {"from": (first - back).isoformat(), "to": (last - back).isoformat(), "totals": before,
                     "change_cents": totals["net_cents"] - before["net_cents"],
                     "change_pct": change_pct(totals["net_cents"], before["net_cents"])},
    }


def side_by_side(s: Session, tenant_id: str, first: date, last: date, settings: Settings, places: set[int] | None,
                 names: dict[str, str]) -> list[dict]:
    """The same report of each place on its own, in the order of their names; also a place that sold nothing."""
    q = select(Location.id, Location.name).where(Location.tenant_id == tenant_id)
    # Ordered here: a database orders names by its own language settings, and the columns must stand alike everywhere.
    chosen = sorted(((k, n) for k, n in s.execute(q) if places is None or k in places),
                    key=lambda x: (x[1].casefold(), x[0]))
    # Read once and dealt out: with ten places the same month was read ten times.
    documents: dict[int, list] = {k: [] for k, _ in chosen}
    for row in _documents(s, tenant_id, first, last, set(documents)):
        documents[row[3]].append(row)

    def short(split: str, rows: list[dict]) -> list[dict]:
        """What a column shows of a row; the whole row stands in the common report."""
        keep = (ROW[split], "name", "net_cents", *(("profit_cents", "costed_net_cents", "cost_cents") if split == "profit" else ()))
        return [{key: r[key] for key in keep if key in r} for r in rows]

    out = []
    for k, n in chosen:
        rep = sales_report(s, tenant_id, first, last, settings, {k}, names, documents[k])
        out.append({"location_id": k, "name": n, **{x: rep[x] for x in ("totals", "profit", "money_cents")},
                    **{f"by_{split}": short(split, rep[f"by_{split}"]) for split in SPLITS}})
    return out


def _separate_csv(data: dict, split: str) -> str:
    """One amount for every place, and all of them together in the last column."""
    amount, key = "profit_cents" if split == "profit" else "net_cents", ROW[split]
    each = [{r[key]: r[amount] for r in p[f"by_{split}"]} for p in data["separate"]]
    rows = []
    for r in data[f"by_{split}"]:
        name = f"{r['hour']:02d}:00" if split == "hour" else METHOD_ET[r["method"]] if split == "method" else _csv_text(r["name"])
        rows.append([name, _csv_text(r.get("sku", "")), *(_euro(x.get(r[key], 0)) for x in each), _euro(r[amount])])
    rows.append(["KOKKU", "", *(_euro(sum(x.values())) for x in each), _euro(sum(r[amount] for r in data[f"by_{split}"]))])
    return _sheet([SPLITS[split], "Kood", *(_csv_text(p["name"]) for p in data["separate"]),
                   "Kasum kokku €" if split == "profit" else "Kokku €"], rows)


def sales_report_csv(data: dict, split: str) -> str:
    """One split as a semicolon CSV (UTF-8 with BOM), with the totals as its last row."""
    buf = io.StringIO()
    buf.write("\ufeff")
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    if "separate" in data:
        return buf.getvalue() + _separate_csv(data, split)
    if split == "profit":
        return buf.getvalue() + _profit_csv(data)
    if split == "method":
        return buf.getvalue() + _method_csv(data)
    product = split == "product"
    quantity = split in ("product", "group")
    w.writerow([SPLITS[split], *(["Kood" if product else "Rühma ID-ahel", "Müüdud tk", "Tagastatud tk"] if quantity else ["Müüke", "Tagastusi"]),
                "Müük €", "Tagastused €", "Kokku €", "sh käibemaks €", *(["Hilisem rühmatõend"] if split == "group" else [])])

    def row(name: str, r: dict, counts: list) -> None:
        w.writerow([name, *counts, _euro(r["sales_cents"]), _euro(-r["refunds_cents"]), _euro(r["net_cents"]),
                    _euro(r["net_vat_cents"]), *([r.get("last_evidence_at") or ""] if split == "group" else [])])

    rows = data[f"by_{split}"]
    for r in rows:
        name = f"{r['hour']:02d}:00" if split == "hour" else _csv_text(r["name"])
        row(name, r, [_csv_text(r["sku"]) if product else (">".join(str(part[0]) for part in r["path"]) if r["path"] else ""), r["sold_qty"], r["refunded_qty"]] if quantity
            else [r["sale_count"], r["refund_count"]])
    t = data["totals"]
    row("KOKKU", t, ["", sum(r["sold_qty"] for r in rows), sum(r["refunded_qty"] for r in rows)] if quantity
        else [t["sale_count"], t["refund_count"]])
    return buf.getvalue()


def _sheet(head: list[str], rows: list[list]) -> str:
    buf = io.StringIO()
    csv.writer(buf, delimiter=";", lineterminator="\r\n").writerows([head, *rows])
    return buf.getvalue()


def _profit_csv(data: dict) -> str:
    def line(name: str, sku: str, r: dict) -> list:
        return [name, sku, _euro(r["costed_net_cents"]), _euro(r["cost_cents"]), _euro(r["profit_cents"]),
                "" if r["margin_pct"] is None else r["margin_pct"], _euro(r["uncosted_net_cents"])]

    return _sheet(["Toode", "Kood", "Müük km-ta €", "Omahind €", "Kasum €", "Kate %", "Müük km-ta, omahind puudub €"],
                  [*(line(_csv_text(r["name"]), _csv_text(r["sku"]), r) for r in data["by_profit"]),
                   line("KOKKU", "", data["profit"])])


METHOD_ET = {"cash": "Sularaha", "card": "Kaart", "transfer": "Ülekanne"}


def _method_csv(data: dict) -> str:
    rows = data["by_method"]
    keys = ("sale_count", "refund_count", "received_cents", "refunded_cents", "net_cents")

    def line(name: str, r: dict) -> list:
        return [name, r["sale_count"], r["refund_count"], _euro(r["received_cents"]), _euro(-r["refunded_cents"]),
                _euro(r["net_cents"])]

    total = {k: sum(r[k] for r in rows) for k in keys}
    # One sale paid in two ways stands on both rows, so the counts have no total of their own.
    return _sheet(["Makseviis", "Müüke", "Tagastusi", "Laekus €", "Tagastati €", "Kokku €"],
                  [*(line(METHOD_ET[r["method"]], r) for r in rows),
                   ["KOKKU", "", "", *line("", total)[3:]]])
