"""Internal accounting recovery boundary. No sender, network client or HTTP route.

A future trusted mapping worker freezes one exact journal before any delivery
attempt. A recovery worker can only look up that existing journal. No result,
partial lookup, transport failure or conflicting receipt is permission to resend.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import asdict, replace
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .books_readback import Candidate, Journal, JournalLine, Readback, _normalized_lines, verify_readback
from .consumers import BOOKS_EVENTS
from .db import bind_tenant
from .models import BooksDelivery, ExportQueue, OutboxEvent

Lookup = Callable[[str, str, str], tuple[Sequence[Candidate], bool]]


def _queue(s, tenant_id: str, event_id: str, *, lock: bool = False) -> ExportQueue | None:
    stmt = select(ExportQueue).where(
        ExportQueue.tenant_id == tenant_id, ExportQueue.event_id == event_id, ExportQueue.destination == "books")
    row = s.scalar(stmt.with_for_update() if lock else stmt)
    if row is None or (row.event_type, row.event_version) not in BOOKS_EVENTS:
        return None
    event = s.scalar(select(OutboxEvent).where(OutboxEvent.id == row.event_id, OutboxEvent.tenant_id == tenant_id))
    if event is None or (event.type, event.version, event.recorded_seq, event.payload, event.payload_hash) != (
        row.event_type, row.event_version, row.recorded_seq, row.payload, row.payload_hash
    ) or hashlib.sha256(row.payload.encode()).hexdigest() != row.payload_hash:
        return None
    return row


def _delivery(s, row: ExportQueue) -> BooksDelivery | None:
    return s.scalar(select(BooksDelivery).where(
        BooksDelivery.tenant_id == row.tenant_id, BooksDelivery.export_id == row.id))


def _encode(journal: Journal, *, pos_mapping: dict | None = None) -> str:
    data = {**asdict(journal), "business_date": journal.business_date.isoformat()}
    if pos_mapping is not None:
        data["pos_mapping"] = pos_mapping  # internal provenance, not part of provider readback
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _decode(data: str) -> Journal:
    values = json.loads(data)
    values.pop("pos_mapping", None)
    values["business_date"] = date.fromisoformat(values["business_date"])
    values["lines"] = tuple(
        JournalLine(**{**line, "dimensions": tuple(map(tuple, line["dimensions"]))}) for line in values["lines"])
    return Journal(**values)


def freeze(factory, tenant_id: str, event_id: str, provider: str, journal: Journal) -> Journal:
    """Store the mapped plan before delivery. The immutable reference is ours."""
    with factory.begin() as s:
        bind_tenant(s, tenant_id)
        row = _queue(s, tenant_id, event_id, lock=True)
        if row is None:
            raise ValueError("invalid accounting export")
        return _freeze_locked(s, row, provider, journal)


def _freeze_locked(s, row: ExportQueue, provider: str, journal: Journal, *,
                   pos_mapping: dict | None = None) -> Journal:
    if not provider.strip() or len(provider) > 32 or not journal.company.strip() or len(journal.company) > 128:
        raise ValueError("invalid accounting provider or company")
    if journal.currency != "EUR" or not journal.outlet.strip() or _normalized_lines(journal) is None:
        raise ValueError("invalid accounting journal")
    journal = replace(journal, reference=f"AXAR:{row.event_id}")
    data = _encode(journal, pos_mapping=pos_mapping)
    if json.loads(row.payload).get("business_date") != journal.business_date.isoformat():
        raise ValueError("accounting date does not match source event")
    stored = _delivery(s, row)
    if stored is not None:
        if (stored.provider, stored.company, stored.source_hash, stored.journal) != (
            provider, journal.company, row.payload_hash, data
        ):
            raise ValueError("accounting plan already frozen")
    elif row.status == "pending" and row.receipt_id is None:
        s.add(BooksDelivery(export_id=row.id, tenant_id=row.tenant_id, provider=provider,
                            company=journal.company, source_hash=row.payload_hash, journal=data))
    else:
        raise ValueError("export is not pending")
    return journal


def recover(factory, tenant_id: str, event_id: str, lookup: Lookup, *, now: datetime) -> Readback:
    unknown = Readback("unknown")
    with factory.begin() as s:
        bind_tenant(s, tenant_id)
        row = _queue(s, tenant_id, event_id)
        proof = _delivery(s, row) if row is not None else None
        if proof is None or proof.source_hash != row.payload_hash:
            return unknown
        if row.status == "acknowledged":
            return _existing(row, proof)
        if row.status != "pending" or row.receipt_id is not None or proof.receipt_id is not None:
            return unknown
        pinned = (row.id, proof.provider, proof.company, proof.source_hash, proof.journal)

    # Read-only adapter I/O outside the database transaction.
    expected = _decode(pinned[4])
    if expected.company != pinned[2] or expected.reference != f"AXAR:{event_id}":
        return unknown
    try:
        candidates, complete = lookup(pinned[1], pinned[2], expected.reference)
    except OSError:
        return unknown
    result = verify_readback(expected, candidates, lookup_complete=complete)
    if result.receipt_id is None:
        return unknown

    with factory.begin() as s:
        bind_tenant(s, tenant_id)
        row = _queue(s, tenant_id, event_id, lock=True)
        proof = _delivery(s, row) if row is not None else None
        if proof is None or pinned != (row.id, proof.provider, proof.company, row.payload_hash, proof.journal):
            return unknown
        if proof.source_hash != row.payload_hash:
            return unknown
        if row.status == "acknowledged":
            return result if _existing(row, proof) == result else unknown
        if row.status != "pending" or row.receipt_id is not None or proof.receipt_id is not None:
            return unknown
        try:
            with s.begin_nested():
                proof.receipt_id = result.receipt_id
                proof.verified_at = now
                s.flush()  # provider+company may already have this receipt on another export
        except IntegrityError as exc:
            diag = getattr(exc.orig, "diag", None)
            if getattr(diag, "constraint_name", None) != "uq_books_provider_receipt" and (
                "UNIQUE constraint failed: books_deliveries.provider, books_deliveries.company, "
                "books_deliveries.receipt_id"
            ) not in str(exc.orig):
                raise
            return unknown
        row.receipt_id = result.receipt_id
        row.status = "acknowledged"
    return result


def _existing(row: ExportQueue, proof: BooksDelivery) -> Readback:
    if row.receipt_id and row.receipt_id == proof.receipt_id and proof.verified_at is not None:
        return Readback("verified", row.receipt_id)
    return Readback("unknown")
