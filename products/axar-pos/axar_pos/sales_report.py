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
import json
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from .config import Settings
from .invoice_log import _csv_text, _euro
from .models import CustomerInvoice, DiningTable, Location, Order, Payment, Product, Refund, RefundLine, Register, Sale, SaleGroupProof, SaleGroupReceiptProof, SaleLine

MAX_DAYS = 92
SPLITS = {"product": "Toode", "group": "Müügirühm müügihetkel", "hour": "Tund", "person": "Inimene", "place": "Müügikoht",
          "dining": "Kohapeal või kaasa", "discount": "Soodustus", "vat": "Käibemaksumäär",
          "payment": "Makseviis"}
METHODS = {"cash": "Sularaha", "card": "Kaart", "transfer": "Arvega (ülekanne)"}
LIVE = ("open", "partially_paid")
REASONS = {"STAFF": "Töötaja", "REGULAR": "Püsiklient", "COMPLAINT": "Heastamine", "PROMO": "Kampaania"}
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
    """(is it a sale, when, who, place, total, VAT, taken along) of every sale and refund, without loading their
    lines. A refund counts where its sale did."""
    for doc, sale in ((Sale, True), (Refund, False)):
        q = (select(doc.created_at, doc.cashier_id, Register.location_id, doc.total_cents, doc.vat_cents, Sale.away)
             .select_from(doc).join(Register, Register.id == doc.register_id).where(*_in(doc, tenant_id, first, last, places)))
        if not sale:
            q = q.join(Sale, (Sale.id == Refund.original_sale_id) & (Sale.tenant_id == tenant_id))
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
        out.append(_finish({"path": path, "name": name, "qty": row["sold_qty"] - row["refunded_qty"], **row}))
    return sorted(out, key=lambda r: (-r["net_cents"], r["name"], json.dumps(r["path"])))



def _by_vat(s: Session, tenant_id: str, first: date, last: date, places: set[int] | None) -> list[dict]:
    """By the rate printed on the receipt. A refund goes under the rate its goods were sold with, on the day of the refund."""
    rows: dict[int, dict] = {}
    for kind, rate, q in (
        ("sales", SaleLine.vat_rate_bp, select(SaleLine.vat_rate_bp, func.sum(SaleLine.gross_cents), func.sum(SaleLine.vat_cents))
         .join(Sale, Sale.id == SaleLine.sale_id).join(Register, Register.id == Sale.register_id).where(*_in(Sale, tenant_id, first, last, places))),
        ("refunds", RefundLine.vat_rate_bp, select(RefundLine.vat_rate_bp, func.sum(RefundLine.gross_cents), func.sum(RefundLine.vat_cents))
         .join(Refund, Refund.id == RefundLine.refund_id).join(Register, Register.id == Refund.register_id).where(*_in(Refund, tenant_id, first, last, places)))):
        for bp, gross, vat in s.execute(q.group_by(rate)):
            row = rows.setdefault(bp, {"sales_cents": 0, "sales_vat_cents": 0, "refunds_cents": 0, "refunds_vat_cents": 0})
            row[f"{kind}_cents"] += int(gross)
            row[f"{kind}_vat_cents"] += int(vat)
    return [{"vat_rate_bp": bp, "name": f"{bp / 100:g} %".replace(".", ","), **_finish(rows[bp]),
             "untaxed_cents": rows[bp]["net_cents"] - rows[bp]["net_vat_cents"]} for bp in sorted(rows, reverse=True)]


def _payments(s: Session, tenant_id: str, first: date, last: date, places: set[int] | None) -> dict:
    """By how it was paid, the same money as ``by_method`` of the Z (``closing._figures``), added up by the database.

    Cash is what really changed hands, so it differs from the sales by the cash rounding, which is its own number: the
    methods less the rounding are the sales. A sale or refund paid in two ways counts once under each. What is invoiced is
    a sale but not yet money: ``unpaid_cents`` is what the customers of these sales owe now, not at the end of the period."""
    rows: dict[str, dict] = {}

    def row(method: str) -> dict:
        return rows.setdefault(method, {"sale_count": 0, "refund_count": 0, "sales_cents": 0, "refunds_cents": 0, "unpaid_cents": 0})

    sold, back = _in(Sale, tenant_id, first, last, places), _in(Refund, tenant_id, first, last, places)
    taken = (Payment.tenant_id == tenant_id, Payment.sale_id == Sale.id, Payment.status.in_(("captured", "pending")))
    for method, count, cents in s.execute(
            select(Payment.method, func.count(Payment.sale_id.distinct()),
                   func.sum(Payment.amount_cents + case((Payment.method == "cash", Payment.rounding_cents), else_=0)))
            .select_from(Sale).join(Payment, and_(*taken)).join(Register, Register.id == Sale.register_id)
            .where(*sold).group_by(Payment.method)):
        row(method)["sale_count"] += count
        row(method)["sales_cents"] += int(cents)
    # A quick sale at the counter has no payments of its own: it is cash.
    count, cents = s.execute(select(func.count(), func.coalesce(func.sum(Sale.cash_due_cents), 0)).select_from(Sale)
                             .join(Register, Register.id == Sale.register_id)
                             .where(*sold, ~select(Payment.id).where(*taken).correlate(Sale).exists())).one()
    if count:
        row("cash")["sale_count"] += count
        row("cash")["sales_cents"] += int(cents)
    unpaid = s.scalar(select(func.sum(CustomerInvoice.amount_cents - CustomerInvoice.paid_cents - CustomerInvoice.credited_cents))
                      .select_from(Sale).join(Payment, and_(*taken)).join(Register, Register.id == Sale.register_id)
                      .join(CustomerInvoice, CustomerInvoice.id == Payment.invoice_id)
                      .where(*sold, CustomerInvoice.tenant_id == tenant_id, Payment.method == "transfer", Payment.status == "pending"))
    if unpaid:
        row("transfer")["unpaid_cents"] = int(unpaid)
    invoiced = Refund.payment_method == "transfer"
    for method, which, amount in (("cash", and_(~invoiced, or_(Refund.cash_paid_cents != 0, Refund.card_refund_cents == 0)), Refund.cash_paid_cents),
                                  ("card", Refund.card_refund_cents != 0, Refund.card_refund_cents),
                                  ("transfer", invoiced, Refund.total_cents)):
        count, cents = s.execute(select(func.count(), func.coalesce(func.sum(amount), 0)).select_from(Refund)
                                 .join(Register, Register.id == Refund.register_id).where(*back, which)).one()
        if count:
            row(method)["refund_count"] += count
            row(method)["refunds_cents"] += int(cents)
    rounding = {kind: int(s.scalar(select(func.coalesce(func.sum(doc.cash_rounding_cents), 0)).select_from(doc)
                                   .join(Register, Register.id == doc.register_id).where(*where)))
                for kind, doc, where in (("sales_cents", Sale, sold), ("refunds_cents", Refund, back))}
    return {"by_payment": [{"method": m, "name": METHODS[m], **rows[m], "net_cents": rows[m]["sales_cents"] - rows[m]["refunds_cents"]}
                           for m in METHODS if m in rows],
            "payment_rounding": {**rounding, "net_cents": rounding["sales_cents"] - rounding["refunds_cents"]}}


def _discounts(s: Session, tenant_id: str, first: date, last: date, places: set[int] | None, names: dict[str, str]) -> dict:
    """What was given away: by the discount and by the person who sold. Not a part of the sales, so it has its own sum.

    A discount paid back with its goods is taken off on the day of the refund and from the person who gave it, not from
    the one at the till that paid it back. A price that holds between two times is a price, not a discount."""
    label = (SaleLine.combo_name, SaleLine.discount_name, SaleLine.discount_reason)
    given = select(Sale.id, Sale.cashier_id, *label, func.sum(SaleLine.discount_cents)).join(Sale, Sale.id == SaleLine.sale_id) \
        .join(Register, Register.id == Sale.register_id).where(SaleLine.discount_cents > 0, *_in(Sale, tenant_id, first, last, places))
    back = select(Sale.id, Sale.cashier_id, *label, func.sum(RefundLine.unit_price_cents * RefundLine.quantity - RefundLine.gross_cents)) \
        .select_from(RefundLine).join(Refund, Refund.id == RefundLine.refund_id).join(SaleLine, SaleLine.id == RefundLine.sale_line_id) \
        .join(Sale, Sale.id == SaleLine.sale_id).join(Register, Register.id == Refund.register_id) \
        .where(SaleLine.discount_cents > 0, *_in(Refund, tenant_id, first, last, places))
    kinds, people, total = {}, {}, {"sales": set(), "given_cents": 0, "returned_cents": 0}
    for what, q in (("given_cents", given), ("returned_cents", back)):
        for sale_id, who, combo, named, reason, cents in s.execute(q.group_by(Sale.id, Sale.cashier_id, *label)):
            key = ("combo", combo) if combo else ("named", named) if named else ("reason", reason)
            for row in (total, kinds.setdefault(key, {"sales": set(), "given_cents": 0, "returned_cents": 0}),
                        people.setdefault(who, {"sales": set(), "given_cents": 0, "returned_cents": 0})):
                row[what] += int(cents)
                if what == "given_cents":
                    row["sales"].add(sale_id)

    def done(row: dict) -> dict:
        return {"sale_count": len(row["sales"]), "given_cents": row["given_cents"], "returned_cents": row["returned_cents"],
                "net_cents": row["given_cents"] - row["returned_cents"]}

    def said(kind: str, name: str | None) -> str:
        return f"Komplekt: {name}" if kind == "combo" else name if kind == "named" else f"{REASONS.get(name, 'Muu põhjus')} · käsitsi"

    by = lambda r: (-r["net_cents"], r["name"])      # noqa: E731
    return {"totals": done(total),
            "by_discount": sorted(({"name": said(*k), "kind": k[0], **done(v)} for k, v in kinds.items()), key=by),
            "by_person": sorted(({"staff_id": k, "name": names.get(k, k), **done(v)} for k, v in people.items()), key=by)}


def _totals(s: Session, tenant_id: str, first: date, last: date, places: set[int] | None) -> dict:
    row = dict(_ZERO)
    for sale, _at, _who, _place, total, vat, _away in _documents(s, tenant_id, first, last, places):
        _add(row, sale, total, vat)
    return _finish(row)


def _companies(s: Session, tenant_id: str, ids: set[str]) -> list[list]:
    """The bills of each company at a table: split ones and those put together belong to one. From some of a company's
    bills it finds the others, also those paid on another day or not paid yet."""
    found, ask = {}, set(ids)
    cols = (Order.id, Order.visit_of, Order.merged_into, Order.status, Order.guests, Order.updated_at, Order.sale_id)
    while ask:
        some = sorted(ask)
        ask = set()
        for i in range(0, len(some), 500):
            here = some[i:i + 500]
            for col in (Order.id, Order.visit_of, Order.merged_into):
                for o in s.execute(select(*cols).where(Order.tenant_id == tenant_id, col.in_(here))):
                    found[o.id] = o
                    ask |= {x for x in (o.id, o.visit_of, o.merged_into) if x}
        ask -= set(some) | set(ids)
        ids = set(ids) | ask
    first = {i: i for i in found}

    def of(i: str) -> str:
        while first[i] != i:
            i = first[i]
        return i
    for o in found.values():
        for other in (o.visit_of, o.merged_into):
            if other:
                first[of(o.id)] = of(other)
    out: dict[str, list] = {}
    for o in found.values():
        out.setdefault(of(o.id), []).append(o)
    return list(out.values())


def _guests(s: Session, tenant_id: str, first: date, last: date, places: set[int] | None) -> dict:
    """How many people sat at the tables and what one of them spent, before refunds like the average sale. Counting is up
    to the waiter: money is divided only among the tables where somebody counted, and it is said how many those were.

    A company counts once, on the day and at the place of its first paid bill, when it has paid everything."""
    seeds = set(s.scalars(select(Order.id).join(Sale, Sale.id == Order.sale_id).join(Register, Register.id == Sale.register_id)
                          .join(DiningTable, DiningTable.id == Order.table_id)
                          .where(Order.tenant_id == tenant_id, DiningTable.kind == "table", *_in(Sale, tenant_id, first, last, places))))
    companies = [c for c in _companies(s, tenant_id, seeds) if not any(o.status in LIVE for o in c)]
    want, sales = sorted({o.sale_id for c in companies for o in c if o.sale_id}), {}
    for i in range(0, len(want), 500):
        for x in s.execute(select(Sale.id, Sale.created_at, Sale.business_date, Sale.total_cents, Register.location_id)
                           .join(Register, Register.id == Sale.register_id).where(Sale.tenant_id == tenant_id, Sale.id.in_(want[i:i + 500]))):
            sales[x.id] = x
    out = {"guests": 0, "counted_tables": 0, "tables": 0, "counted_sales_cents": 0}
    for c in companies:
        paid = sorted((sales[o.sale_id] for o in c if o.sale_id), key=lambda x: (x.created_at, x.id))
        if not first <= paid[0].business_date <= last or (places is not None and paid[0].location_id not in places):
            continue
        out["tables"] += 1
        # Counted anew after somebody had paid and left: the last count is the right one.
        counted = [o for o in c if o.guests and o.status != "merged"]
        if counted:
            closed = max(counted, key=lambda o: (sales[o.sale_id].created_at if o.sale_id else o.updated_at, o.id))
            out["guests"] += closed.guests
            out["counted_tables"] += 1
            out["counted_sales_cents"] += sum(x.total_cents for x in paid)
    n = out["guests"]
    return {**out, "per_guest_cents": (2 * out["counted_sales_cents"] + n) // (2 * n) if n else None}


def sales_report(s: Session, tenant_id: str, first: date, last: date, settings: Settings,
                 places: set[int] | None, names: dict[str, str]) -> dict:
    tz = ZoneInfo(settings.business_timezone)
    known = {x.id: x.name for x in s.scalars(select(Location).where(Location.tenant_id == tenant_id))}
    totals, hours, people, outlets, dining = dict(_ZERO), {}, {}, {}, {}
    for sale, at, who, place, total, vat, away in _documents(s, tenant_id, first, last, places):
        for row in (totals, hours.setdefault(at.astimezone(tz).hour, dict(_ZERO)),
                    people.setdefault(who, dict(_ZERO)), outlets.setdefault(place, dict(_ZERO)),
                    dining.setdefault(away, dict(_ZERO))):
            _add(row, sale, total, vat)
    _finish(totals)
    # The day starts at the cut-off hour: 01:00 belongs to the end of the evening, not to the morning.
    starts = settings.business_day_cutoff_hour
    by_net = lambda r: (-r["net_cents"], r["name"])      # noqa: E731

    days = (last - first).days + 1
    back = timedelta(days=(days + 6) // 7 * 7)
    before = _totals(s, tenant_id, first - back, last - back, places)
    discounts = _discounts(s, tenant_id, first, last, places, names)
    full = totals["net_cents"] + discounts["totals"]["net_cents"]            # what the same goods cost without any discount
    discounts["totals"]["share_bp"] = (20_000 * discounts["totals"]["net_cents"] + full) // (2 * full) if full > 0 else None
    return {
        "from": first.isoformat(), "to": last.isoformat(),
        "totals": {**totals, "average_sale_cents":
                   (2 * totals["sales_cents"] + totals["sale_count"]) // (2 * totals["sale_count"])
                   if totals["sale_count"] else None},
        "guests": _guests(s, tenant_id, first, last, places),
        "by_product": _by_product(s, tenant_id, first, last, places),
        "by_group": _by_group(s, tenant_id, first, last, places),
        "by_hour": [{"hour": h, **_finish(hours[h])} for h in sorted(hours, key=lambda h: (h - starts) % 24)],
        "by_person": sorted(({"staff_id": k, "name": names.get(k, k), **_finish(v)} for k, v in people.items()),
                            key=by_net),
        "by_place": sorted(({"location_id": k, "name": known.get(k, ""), **_finish(v)} for k, v in outlets.items()),
                           key=by_net),
        "by_dining": [{"away": k, "name": "Kaasa" if k else "Kohapeal", **_finish(dining[k])} for k in sorted(dining)],
        "by_vat": _by_vat(s, tenant_id, first, last, places), "day_starts_hour": starts,
        **_payments(s, tenant_id, first, last, places),
        "discounts": discounts,
        "previous": {"from": (first - back).isoformat(), "to": (last - back).isoformat(), "totals": before,
                     "change_cents": totals["net_cents"] - before["net_cents"],
                     "change_pct": change_pct(totals["net_cents"], before["net_cents"])},
    }


def sales_report_csv(data: dict, split: str) -> str:
    """One split as a semicolon CSV (UTF-8 with BOM), with the totals as its last row."""
    buf = io.StringIO()
    buf.write("\ufeff")
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    if split == "discount":
        w.writerow([SPLITS[split], "Müüke", "Antud €", "Tagastustega tagasi €", "Kokku €"])
        for name, r in (*((_csv_text(x["name"]), x) for x in data["discounts"]["by_discount"]), ("KOKKU", data["discounts"]["totals"])):
            w.writerow([name, r["sale_count"], _euro(r["given_cents"]), _euro(-r["returned_cents"]), _euro(r["net_cents"])])
        return buf.getvalue()
    if split == "vat":
        w.writerow([SPLITS[split], "Ilma käibemaksuta €", "Käibemaks €", "Kokku €", "sh tagastused €"])
        t = data["totals"]
        for r in (*data["by_vat"], {**t, "name": "KOKKU", "untaxed_cents": t["net_cents"] - t["net_vat_cents"]}):
            w.writerow([r["name"], _euro(r["untaxed_cents"]), _euro(r["net_vat_cents"]), _euro(r["net_cents"]), _euro(-r["refunds_cents"])])
        return buf.getvalue()
    if split == "payment":
        # The rounding has the opposite sign here, so that the rows add up to the sales of the last one.
        w.writerow([SPLITS[split], "Müüke", "Tagastusi", "Müük €", "Tagastused €", "Kokku €", "sh praegu laekumata €"])
        t, off = data["totals"], data["payment_rounding"]
        for r in data["by_payment"]:
            w.writerow([r["name"], r["sale_count"], r["refund_count"], _euro(r["sales_cents"]), _euro(-r["refunds_cents"]), _euro(r["net_cents"]),
                        _euro(r["unpaid_cents"])])
        w.writerow(["Sularaha ümardus", "", "", _euro(-off["sales_cents"]), _euro(off["refunds_cents"]), _euro(-off["net_cents"]), _euro(0)])
        w.writerow(["KOKKU", t["sale_count"], t["refund_count"], _euro(t["sales_cents"]), _euro(-t["refunds_cents"]), _euro(t["net_cents"]),
                    _euro(sum(r["unpaid_cents"] for r in data["by_payment"]))])
        return buf.getvalue()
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
