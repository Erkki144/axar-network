"""Device journal and per-register receipt series (ADR-0012 stage O1a, #29).

Every money operation appends one entry, in the SAME transaction, to the
journal stream of its register:

    seq        strictly increasing, gap-free per stream (locked counter row)
    summary    sha256 of a canonical summary of the business record
    hash       sha256(prev_hash + canonical(entry))  -> a tamper-evident chain

``verify`` recomputes everything from the database: a missing or reordered
entry, an edited hash, or a later change to the sale/refund itself is
reported. This is tamper EVIDENCE (detection), not prevention; prevention is
the append-only guard + PostgreSQL grants.

Nothing is synced yet (that is O1b); the same journal will be written by the
offline edge node with ``stream_id = device:<id>``.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from datetime import datetime

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from .models import (DeviceJournalEntry, DrawerCashMovement, DrawerSession, Refund, Register, Sale, SyncOutbox,
                     TenantCounter)
from .services import DomainError


class JournalBroken(DomainError):
    """The stream's chain is broken (entry missing). Money operations on this
    register stop until a person investigates - never extend it silently."""

    status_code = 500
    code = "journal_broken"

GENESIS = "0" * 64
MAX_SYNC_PAYLOAD = 150_000    # the API's SyncEntryIn uses it too: the longest bill a till may make is about 112 000
MAX_RECEIPT_NO = 99_999_999       # as OFFICE allows for a series
_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def ulid(now_ms: int | None = None) -> str:
    """26-char ULID: 48-bit millisecond time + 80 random bits (sortable)."""
    ms = int(time.time() * 1000) if now_ms is None else now_ms
    value = (ms << 80) | int.from_bytes(os.urandom(10), "big")
    return "".join(_CROCKFORD[(value >> (5 * i)) & 31] for i in reversed(range(26)))


def _canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def stream_for_register(register_id: int) -> str:
    return f"register:{register_id}"


# ------------------------------------------------------------------ summaries


def sale_summary(sale: Sale, lines) -> dict:
    groups = sorted([ln.line_no, ln.reporting_group_path, ln.reporting_group_source] for ln in lines)
    # A legacy receipt had no group evidence; its historical summary must remain identical.
    return {"type": "sale", "id": sale.id, "receipt_no": sale.receipt_no,
            "register_receipt_no": sale.register_receipt_no, "receipt_label": sale.receipt_label,
            "register_id": sale.register_id, "total_cents": sale.total_cents, "vat_cents": sale.vat_cents,
            "cash_due_cents": sale.cash_due_cents, "payment_method": sale.payment_method,
            "lines": sorted([ln.line_no, ln.sku, ln.quantity, ln.gross_cents, ln.vat_rate_bp] for ln in lines),
            # only when there is one: entries written before it existed must still verify
            **({"marker": sale.marker} if sale.marker else {}),
            **({"reporting_groups": groups} if any(x[1] is not None for x in groups) else {})}


def refund_summary(refund: Refund, lines) -> dict:
    return {"type": "refund", "id": refund.id, "refund_no": refund.refund_no,
            "original_sale_id": refund.original_sale_id, "register_id": refund.register_id,
            "total_cents": refund.total_cents, "vat_cents": refund.vat_cents,
            "cash_paid_cents": refund.cash_paid_cents,
            # only when there is one: entries written before the label existed must still verify
            **({"refund_label": refund.refund_label} if refund.refund_label else {}),
            "lines": sorted([ln.line_no, ln.sku, ln.quantity, ln.gross_cents, ln.vat_cents] for ln in lines)}


def drawer_summary(entry_type: str, row) -> dict:
    """One step of a shift; only what that step fixed for good."""
    out = {"type": entry_type, "id": str(row.id), "register_id": row.register_id}
    if entry_type == "drawer_open":
        return {**out, "opened_by": row.opened_by, "opened_at": row.opened_at.isoformat(),
                "opening_float_cents": row.opening_float_cents}
    if entry_type == "drawer_close":
        return {**out, "closed_by": row.closed_by, "closed_at": row.closed_at.isoformat() if row.closed_at else None,
                "expected_cents": row.expected_cents, "counted_cents": row.counted_cents,
                "variance_cents": row.variance_cents}
    return {**out, "drawer_id": row.drawer_session_id, "direction": row.direction, "amount_cents": row.amount_cents,
            "reason_code": row.reason_code, "reason_text": row.reason_text, "actor": row.actor}


def _entry_body(e: DeviceJournalEntry) -> dict:
    return {"id": e.id, "stream": e.stream_id, "seq": e.seq, "type": e.entry_type, "entity": e.entity_id,
            "summary": e.summary_hash, "at": e.created_at.isoformat()}


# -------------------------------------------------------------------- writing


def _counter(s: Session, tenant_id: str, name: str, seed, floor: int = 1) -> int:
    """Next value of a per-tenant named counter, never below ``floor``. The
    upsert holds the row lock until commit (gap-free; rollback returns it)."""
    from sqlalchemy.dialects import postgresql, sqlite

    ins = (postgresql.insert if s.get_bind().dialect.name == "postgresql" else sqlite.insert)(TenantCounter)
    nxt = TenantCounter.value + 1
    stmt = ins.values(tenant_id=tenant_id, name=name, value=seed).on_conflict_do_update(
        index_elements=[TenantCounter.tenant_id, TenantCounter.name],
        set_={"value": case((nxt >= floor, nxt), else_=floor)},
    ).returning(TenantCounter.value)
    return s.execute(stmt).scalar_one()


def next_register_receipt(s: Session, tenant_id: str, register: Register) -> tuple[int, str | None]:
    """(number, label) from the register's own series. Lock order: drawer,
    tenant receipt counter, register counter, journal counter."""
    floor = register.receipt_floor or 1
    seed = select(func.max(func.coalesce(func.max(Sale.register_receipt_no), 0) + 1, floor)) \
        .where(Sale.tenant_id == tenant_id, Sale.register_id == register.id).scalar_subquery() \
        if s.get_bind().dialect.name == "sqlite" else \
        select(func.greatest(func.coalesce(func.max(Sale.register_receipt_no), 0) + 1, floor)) \
        .where(Sale.tenant_id == tenant_id, Sale.register_id == register.id).scalar_subquery()
    n = _counter(s, tenant_id, f"rcpt:{register.id}", seed, floor)
    label = f"{register.receipt_prefix}-{n:06d}" if register.receipt_prefix else None
    return n, label


def keep_register_receipt(s: Session, tenant_id: str, register: Register, number: int,
                          label: str | None) -> tuple[int | None, str | None]:
    """The number a till already printed for a sale it made itself: kept, not given anew.
    The register's series moves past it. If another sale here holds that number, the money is
    recorded all the same, with the printed label but without a place in the series; the
    reconciliation (R5) names both. Same lock order as ``next_register_receipt``."""
    from sqlalchemy.dialects import postgresql, sqlite

    ins = (postgresql.insert if s.get_bind().dialect.name == "postgresql" else sqlite.insert)(TenantCounter)
    name = f"rcpt:{register.id}"
    last = s.scalar(select(func.max(Sale.register_receipt_no)).where(
        Sale.tenant_id == tenant_id, Sale.register_id == register.id)) or 0
    s.execute(ins.values(tenant_id=tenant_id, name=name, value=max(last, number)).on_conflict_do_update(
        index_elements=[TenantCounter.tenant_id, TenantCounter.name],
        set_={"value": case((TenantCounter.value >= number, TenantCounter.value), else_=number)}))
    # The counter row is locked now: nobody else can take the number between this look and our commit.
    taken = s.scalar(select(Sale.id).where(Sale.tenant_id == tenant_id, Sale.register_id == register.id,
                                           Sale.register_receipt_no == number))
    return (None if taken else number), label


def append(s: Session, *, tenant_id: str, stream_id: str, entry_type: str, entity_id: str,
           summary: dict, now: datetime) -> DeviceJournalEntry:
    seed = select(func.coalesce(func.max(DeviceJournalEntry.seq), 0) + 1).where(
        DeviceJournalEntry.tenant_id == tenant_id, DeviceJournalEntry.stream_id == stream_id).scalar_subquery()
    seq = _counter(s, tenant_id, f"jrnl:{stream_id}"[:32], seed)
    prev = GENESIS if seq == 1 else s.scalar(select(DeviceJournalEntry.hash).where(
        DeviceJournalEntry.tenant_id == tenant_id, DeviceJournalEntry.stream_id == stream_id,
        DeviceJournalEntry.seq == seq - 1))
    if prev is None:
        raise JournalBroken(f"journal {stream_id}: entry {seq - 1} missing; refusing to extend a broken chain")
    e = DeviceJournalEntry(id=ulid(int(now.timestamp() * 1000)), tenant_id=tenant_id, stream_id=stream_id,
                           seq=seq, entry_type=entry_type, entity_id=entity_id,
                           summary_hash=_sha(_canonical(summary)), prev_hash=prev, created_at=now, hash="")
    e.hash = _sha(prev + _canonical(_entry_body(e)))
    s.add(e)
    return e


def entry_id_for(s: Session, tenant_id: str, settings, entity_id: str, entry_type: str = "sale") -> str | None:
    """The journal entry that recorded ``entity_id`` on THIS node's device
    stream (edge only; None centrally or if the document was not journaled here)."""
    if not settings.edge_device_id:
        return None
    return s.scalar(select(DeviceJournalEntry.id).where(
        DeviceJournalEntry.tenant_id == tenant_id, DeviceJournalEntry.entity_id == entity_id,
        DeviceJournalEntry.entry_type == entry_type,
        DeviceJournalEntry.stream_id == f"device:{settings.edge_device_id}"))


def till_stock_modes(s: Session, sale: Sale) -> dict[int, str] | None:
    """#48 on a till's own node: what each line of ``sale`` was (item, recipe or none), as frozen in the
    sale's own entry. None = the sale was not made on this node, or its entry does not say."""
    body = s.scalar(select(SyncOutbox.payload).join(DeviceJournalEntry, DeviceJournalEntry.id == SyncOutbox.entry_id)
                    .where(SyncOutbox.tenant_id == sale.tenant_id, DeviceJournalEntry.tenant_id == sale.tenant_id,
                           DeviceJournalEntry.entry_type == "sale", DeviceJournalEntry.entity_id == sale.id))
    modes = json.loads(body).get("stock") if body is not None else None
    return dict(enumerate(modes, start=1)) if modes is not None else None


def stock_kept_by_centre(s: Session, sale: Sale) -> bool:
    """A sale of a till whose node has no warehouse: its stock moves at the centre, when the entry arrives."""
    return sale.stock_warehouse_id is None and not sale.consumption_planned and s.scalar(
        select(SyncOutbox.entry_id).join(DeviceJournalEntry, DeviceJournalEntry.id == SyncOutbox.entry_id)
        .where(SyncOutbox.tenant_id == sale.tenant_id, DeviceJournalEntry.tenant_id == sale.tenant_id,
               DeviceJournalEntry.entry_type == "sale", DeviceJournalEntry.entity_id == sale.id)) is not None


def stream_for(settings, register_id: int) -> str:
    """Central server: one stream per register. Edge node: one per device."""
    return f"device:{settings.edge_device_id}" if settings.edge_device_id else stream_for_register(register_id)


def record(s: Session, settings, *, tenant_id: str, register_id: int, entry_type: str, entity_id: str,
           summary: dict, payload: dict, now: datetime) -> DeviceJournalEntry:
    """Journal a money operation; on an edge node ALSO queue it for sync, in
    the same transaction (ADR-0012 §2: business row + journal + outbox commit
    together or not at all)."""
    e = append(s, tenant_id=tenant_id, stream_id=stream_for(settings, register_id), entry_type=entry_type,
               entity_id=entity_id, summary=summary, now=now)
    if settings.edge_device_id:
        from . import authority

        version = authority.current_version(s, tenant_id, settings.edge_device_id)
        document = payload if version is None else {**payload, "authority_version": version}
        body = _canonical(document)
        group_proof_status = "not_needed"
        if entry_type == "sale" and len(body) > MAX_SYNC_PAYLOAD and "reporting_group_paths" in document:
            # Optional metadata must never strand a previously sendable money
            # entry. The local receipt retains its complete path. The centre
            # will explicitly classify this receipt as unknown, not guess.
            document = {k: v for k, v in document.items() if k != "reporting_group_paths"}
            body = _canonical(document)
            group_proof_status = "pending"
        s.add(SyncOutbox(entry_id=e.id, tenant_id=tenant_id, device_id=settings.edge_device_id, seq=e.seq,
                         entry_type=entry_type, payload=body, payload_hash=_sha(body), status="pending",
                         attempts=0, created_at=now, group_proof_status=group_proof_status))
    return e


def entry_wire(e: DeviceJournalEntry) -> dict:
    """What the server needs to re-verify the chain link of one entry."""
    return {**_entry_body(e), "prev_hash": e.prev_hash, "hash": e.hash}


def wire_hash_ok(w: dict) -> bool:
    body = {k: w[k] for k in ("id", "stream", "seq", "type", "entity", "summary", "at")}
    return _sha(w["prev_hash"] + _canonical(body)) == w["hash"]


# ------------------------------------------------------------------ verifying


def verify(s: Session, tenant_id: str, stream_id: str) -> dict:
    """Recompute the chain and every summary from the current records."""
    entries = list(s.scalars(select(DeviceJournalEntry).where(
        DeviceJournalEntry.tenant_id == tenant_id, DeviceJournalEntry.stream_id == stream_id)
        .order_by(DeviceJournalEntry.seq)))
    problems: list[str] = []
    prev = GENESIS
    for i, e in enumerate(entries, start=1):
        if e.seq != i:
            problems.append(f"seq {i} missing (found {e.seq})")
            break
        if e.prev_hash != prev:
            problems.append(f"seq {e.seq}: prev_hash does not link to seq {e.seq - 1}")
        if _sha(e.prev_hash + _canonical(_entry_body(e))) != e.hash:
            problems.append(f"seq {e.seq}: entry hash does not match its content")
        current = _current_summary(s, tenant_id, e)
        if current is None:
            problems.append(f"seq {e.seq}: {e.entry_type} {e.entity_id} no longer exists")
        elif _sha(_canonical(current)) != e.summary_hash:
            problems.append(f"seq {e.seq}: {e.entry_type} {e.entity_id} was changed after it was journaled")
        prev = e.hash
    return {"stream_id": stream_id, "entries": len(entries), "head_hash": prev, "ok": not problems,
            "problems": problems}


def _current_summary(s: Session, tenant_id: str, e: DeviceJournalEntry) -> dict | None:
    if e.entry_type == "sale":
        sale = s.scalar(select(Sale).where(Sale.id == e.entity_id, Sale.tenant_id == tenant_id))
        return None if sale is None else sale_summary(sale, sale.lines)
    if e.entry_type == "refund":
        rf = s.scalar(select(Refund).where(Refund.id == e.entity_id, Refund.tenant_id == tenant_id))
        return None if rf is None else refund_summary(rf, rf.lines)
    if e.entry_type in ("drawer_open", "drawer_close"):
        d = s.scalar(select(DrawerSession).where(DrawerSession.id == int(e.entity_id),
                                                 DrawerSession.tenant_id == tenant_id))
        return None if d is None else drawer_summary(e.entry_type, d)
    if e.entry_type == "cash_move":
        m = s.scalar(select(DrawerCashMovement).where(DrawerCashMovement.id == e.entity_id,
                                                      DrawerCashMovement.tenant_id == tenant_id))
        return None if m is None else drawer_summary(e.entry_type, m)
    return None
