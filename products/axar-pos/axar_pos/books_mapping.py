"""Translate completed POS events into frozen EUR journals, without delivering.

These are revenue, output VAT and tender/receivable entries, not inventory,
COGS, bank settlements or an accountant-approved chart of accounts.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import date

from sqlalchemy import select

from . import books_delivery as delivery
from .books_readback import Journal, JournalLine
from .db import bind_tenant
from .models import OutboxEvent, Payment, Refund, RefundLine, Register, Sale, SaleLine


class MappingError(ValueError):
    """Stop preparation: the existing export row stays pending."""


@dataclass(frozen=True)
class AccountMap:
    provider: str
    company: str
    location_id: int
    outlet: str
    cash: str
    card_clearing: str
    receivable: str
    revenue: str
    rounding: str
    vat_accounts: tuple[tuple[int, str], ...]


@dataclass(frozen=True)
class Tender:
    method: str
    amount: int                  # amount applied to the bill, before cash rounding
    rounding: int = 0
    invoice: str | None = None


def _integer(value, field: str, *, signed: bool = False) -> int:
    if type(value) is not int or (not signed and value < 0):
        raise MappingError(f"invalid {field}")
    return value


def _label(value, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise MappingError(f"invalid {field}")
    return value


def _sale_tenders(payload: dict, version: int) -> list[Tender]:
    reported = payload.get("payment_method")
    if version == 1:
        if reported != "cash" or "tenders" in payload:
            raise MappingError("version 1 is an express cash sale")
        return [Tender("cash", _integer(payload.get("total_cents"), "total"),
                       _integer(payload.get("cash_rounding_cents"), "rounding", signed=True))]
    if version != 2 or not isinstance(payload.get("tenders"), list) or not payload["tenders"]:
        raise MappingError("missing version 2 tenders")
    result = []
    ids = set()
    invoices = set()
    for leg in payload["tenders"]:
        if not isinstance(leg, dict):
            raise MappingError("invalid tender")
        key = _label(leg.get("payment_id"), "payment reference")
        if key in ids:
            raise MappingError("duplicate tender")
        ids.add(key)
        method, status, invoice = leg.get("method"), leg.get("status"), leg.get("invoice_id")
        amount = _integer(leg.get("amount_cents"), "tender amount")
        rounding = _integer(leg.get("rounding_cents"), "tender rounding", signed=True)
        if not amount or (method != "cash" and rounding != 0):
            raise MappingError("invalid tender amount or rounding")
        if method == "transfer" and status in ("pending", "captured"):
            _label(invoice, "receivable invoice")
            if invoice in invoices:
                raise MappingError("duplicate receivable invoice")
            invoices.add(invoice)
        elif method in ("cash", "card") and status == "captured" and invoice is None:
            pass
        else:
            raise MappingError("unconfirmed or unsupported tender")
        result.append(Tender(method, amount, rounding, invoice))
    methods = {t.method for t in result}
    if reported != (next(iter(methods)) if len(methods) == 1 else "mixed"):
        raise MappingError("tenders do not match reported payment method")
    return result


def _journal(mapping: AccountMap, source: dict, tenders: list[Tender], *, refund=False) -> Journal:
    total = _integer(source.get("total_cents"), "total")
    total_tax = _integer(source.get("vat_cents"), "VAT")
    net = _integer(source.get("net_cents"), "net")
    rounding = _integer(source.get("cash_rounding_cents"), "rounding", signed=True)
    physical_cash = _integer(source.get("cash_paid_cents" if refund else "cash_due_cents"), "cash")
    if (total, rounding, physical_cash) != (
        sum(p.amount for p in tenders), sum(p.rounding for p in tenders),
        sum(p.amount + p.rounding for p in tenders if p.method == "cash"),
    ) or any(p.amount + p.rounding < 0 for p in tenders):
        raise MappingError("tender, cash or rounding totals do not match")
    if not total:
        raise MappingError("zero-value document has no posting in this mapping")
    if source.get("currency", "EUR") != "EUR":
        raise MappingError("unsupported currency")
    if not isinstance(source.get("lines"), list) or not source["lines"]:
        raise MappingError("missing source lines")

    rates: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    for line in source["lines"]:
        if not isinstance(line, dict):
            raise MappingError("invalid source line")
        gross = _integer(line.get("gross_cents"), "line gross")
        tax = _integer(line.get("vat_cents"), "line VAT")
        rate = _integer(line.get("vat_rate_bp"), "historical VAT rate")
        if tax > gross or (rate == 0 and tax):
            raise MappingError("invalid gross/VAT relationship")
        rates[rate][0] += gross - tax
        rates[rate][1] += tax
    if sum(n for n, _ in rates.values()) != net or sum(t for _, t in rates.values()) != total_tax or net + total_tax != total:
        raise MappingError("line and document totals do not match")

    rows = []
    direction = -1 if refund else 1

    def add(account, signed_debit, dims=()):
        if signed_debit:
            delta = direction * signed_debit
            rows.append(JournalLine(_label(account, "account mapping"), max(delta, 0), max(-delta, 0), dims))

    accounts = {"cash": mapping.cash, "card": mapping.card_clearing, "transfer": mapping.receivable}
    # Sorting avoids remapping the same immutable document if tender ordering changes.
    for p in sorted(tenders, key=lambda x: (x.method, x.invoice or "", x.amount, x.rounding)):
        dims = (("invoice_id", p.invoice),) if p.invoice is not None else ()
        add(accounts[p.method], p.amount + p.rounding, dims)
    vat = dict(mapping.vat_accounts)
    if len(vat) != len(mapping.vat_accounts):
        raise MappingError("duplicate VAT account mapping")
    for rate, (base, tax) in sorted(rates.items()):
        dims = (("vat_rate_bp", str(rate)),)
        add(mapping.revenue, -base, dims)
        add(vat.get(rate), -tax, dims)
    add(mapping.rounding, -rounding)
    raw_date = _label(source.get("business_date"), "date")
    return Journal(mapping.company, mapping.outlet, "", date.fromisoformat(raw_date), "EUR", tuple(rows))


def _line_proof(s, tenant_id: str, document_id: str, source: dict, *, refund=False) -> None:
    model, key = (RefundLine, RefundLine.refund_id) if refund else (SaleLine, SaleLine.sale_id)
    fields = ("sku", "quantity", "gross_cents", "vat_rate_bp", "vat_cents")
    if not refund:
        fields += ("unit_price_cents",)
    posted = s.execute(select(*(getattr(model, f) for f in fields)).where(
        key == document_id, model.tenant_id == tenant_id))
    lines = source.get("lines")
    if not isinstance(lines, list) or not all(isinstance(line, dict) for line in lines):
        raise MappingError("invalid event lines")
    if Counter(tuple(row) for row in posted) != Counter(tuple(line.get(f) for f in fields) for line in lines):
        raise MappingError("event lines do not match the recorded POS lines")


def _sale_plan(s, tenant_id: str, event: OutboxEvent, source: dict) -> list[Tender]:
    tenders = _sale_tenders(source, event.version)
    r = s.execute(select(
        Sale.payment_method, Sale.total_cents, Sale.net_cents, Sale.vat_cents, Sale.cash_due_cents,
        Sale.cash_rounding_cents, Sale.register_id, Sale.receipt_no, Sale.business_date,
    ).where(Sale.tenant_id == tenant_id, Sale.id == event.aggregate_id)).one_or_none()
    if r is None or tuple(r)[:-1] != tuple(source.get(k) for k in (
        "payment_method", "total_cents", "net_cents", "vat_cents", "cash_due_cents",
        "cash_rounding_cents", "register_id", "receipt_no",
    )) or r.business_date.isoformat() != source.get("business_date"):
        raise MappingError("sale event does not match the recorded sale")
    _line_proof(s, tenant_id, event.aggregate_id, source)
    if event.version == 2:
        posted = s.execute(select(Payment.id, Payment.method, Payment.amount_cents,
                                  Payment.rounding_cents, Payment.invoice_id).where(
            Payment.tenant_id == tenant_id, Payment.sale_id == event.aggregate_id,
            ((Payment.status == "captured") | ((Payment.method == "transfer") & (Payment.status == "pending")))))
        fields = ("payment_id", "method", "amount_cents", "rounding_cents", "invoice_id")
        if Counter(tuple(row) for row in posted) != Counter(
            tuple(leg.get(f) for f in fields) for leg in source["tenders"]
        ):
            raise MappingError("event tenders do not match the recorded payments")
    return tenders


def _snapshot(m: AccountMap) -> dict:
    return {**asdict(m), "vat_accounts": tuple(sorted(m.vat_accounts))}


def _event(s, tenant_id: str, event_id: str) -> OutboxEvent | None:
    return s.scalar(select(OutboxEvent).where(OutboxEvent.id == event_id, OutboxEvent.tenant_id == tenant_id))


def _refund_plan(s, tenant_id: str, event: OutboxEvent, source: dict,
                 mapping: AccountMap) -> tuple[AccountMap, list[Tender]]:
    # The v1 event does not have the recorded card/cash split. Never infer it
    # from the original split or today’s card balances; use the actual refund.
    r = s.execute(select(
        Refund.original_sale_id, Refund.payment_method, Refund.total_cents, Refund.net_cents,
        Refund.vat_cents, Refund.cash_paid_cents, Refund.cash_rounding_cents, Refund.card_refund_cents,
        Refund.business_date, Refund.register_id, Register.location_id,
    ).join(Register, (Register.id == Refund.register_id) & (Register.tenant_id == tenant_id))
     .where(Refund.tenant_id == tenant_id, Refund.id == event.aggregate_id)).one_or_none()
    if r is None or tuple(r)[:7] != tuple(source.get(k) for k in (
        "original_sale_id", "payment_method", "total_cents", "net_cents", "vat_cents", "cash_paid_cents",
        "cash_rounding_cents",
    )) or r.business_date.isoformat() != source.get("business_date") or r.register_id != source.get("register_id"):
        raise MappingError("refund event does not match the recorded refund")
    _line_proof(s, tenant_id, event.aggregate_id, source, refund=True)
    if r.location_id != mapping.location_id:
        raise MappingError("cross-location refund requires an explicit cash-custody mapping")
    original_events = list(s.scalars(select(OutboxEvent).where(
        OutboxEvent.tenant_id == tenant_id, OutboxEvent.type == "pos.sale.completed",
        OutboxEvent.aggregate_id == r.original_sale_id)))
    if len(original_events) != 1 or original_events[0].location_id != mapping.location_id:
        raise MappingError("original sale event is not uniquely mapped to this outlet")
    original = original_events[0]
    sale = json.loads(original.payload)
    sale_tenders = _sale_plan(s, tenant_id, original, sale)
    original_row = delivery._queue(s, tenant_id, original.id)
    frozen = delivery._delivery(s, original_row) if original_row is not None else None
    if frozen is None or frozen.source_hash != original.payload_hash:
        raise MappingError("refund requires the original frozen sale")
    data = json.loads(frozen.journal).get("pos_mapping")
    if not isinstance(data, dict):
        raise MappingError("original frozen sale has no POS mapping snapshot")
    try:
        historic = AccountMap(**{**data, "vat_accounts": tuple(map(tuple, data["vat_accounts"]))})
    except (TypeError, KeyError) as exc:
        raise MappingError("invalid original account mapping snapshot") from exc
    if (historic.provider, historic.company, historic.location_id, historic.outlet) != (
        mapping.provider, mapping.company, mapping.location_id, mapping.outlet,
    ) or (frozen.provider, frozen.company) != (historic.provider, historic.company):
        raise MappingError("refund must target the original frozen sale's provider, company and outlet")
    expected = replace(_journal(historic, sale, sale_tenders), reference=f"AXAR:{original.id}")
    if frozen.journal != delivery._encode(expected, pos_mapping=_snapshot(historic)):
        raise MappingError("original frozen sale and its account mapping do not match")
    total = _integer(r.total_cents, "refund gross")
    card = _integer(r.card_refund_cents, "recorded card refund")
    method = source.get("payment_method")
    if method != sale.get("payment_method"):
        raise MappingError("refund method differs from original sale")
    if method == "transfer":
        if len(sale_tenders) != 1 or any((card, r.cash_paid_cents, r.cash_rounding_cents)):
            raise MappingError("credit note needs one invoice, no cash or card")
        return historic, [Tender("transfer", total, invoice=sale_tenders[0].invoice)]
    if not 0 <= card <= min(total, sum(t.amount for t in sale_tenders if t.method == "card")):
        raise MappingError("card refund exceeds original card portion")
    if method == "card":
        if card != total or r.cash_paid_cents or r.cash_rounding_cents:
            raise MappingError("card refund cannot move cash")
        return historic, [Tender("card", card)]
    if method in ("cash", "mixed") and not any(t.method == "transfer" for t in sale_tenders):
        parts = [Tender("card", card)] if card else []
        parts.append(Tender("cash", total - card, _integer(r.cash_rounding_cents, "refund rounding", signed=True)))
        return historic, parts
    raise MappingError("unsupported refund tender")


def freeze_pos(factory, tenant_id: str, event_id: str, mapping: AccountMap) -> Journal:
    """Prepare a scoped, exact export from committed sale/refund data only."""
    with factory.begin() as s:
        bind_tenant(s, tenant_id)
        row = delivery._queue(s, tenant_id, event_id, lock=True)
        event = _event(s, tenant_id, event_id) if row is not None else None
        if event is None or event.location_id is None or event.location_id != mapping.location_id:
            raise MappingError("accounting export or its outlet does not match")
        source = json.loads(row.payload)
        refund = event.type == "pos.refund.completed"
        if event.aggregate_type != ("refund" if refund else "sale") or not event.aggregate_id or (
            source.get("refund_id" if refund else "sale_id") != event.aggregate_id
        ):
            raise MappingError("event and document identity do not match")
        if refund:
            mapping, tenders = _refund_plan(s, tenant_id, event, source, mapping)
        else:
            tenders = _sale_plan(s, tenant_id, event, source)
        return delivery._freeze_locked(s, row, mapping.provider, _journal(mapping, source, tenders, refund=refund),
                                       pos_mapping=_snapshot(mapping))
