"""Domain services. All functions take an explicit ``tenant_id`` and every query
filters on it — there is no code path that reads business rows unscoped."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
import dataclasses
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, object_session
from sqlalchemy.orm.attributes import set_committed_value

from . import events, place_names
from .config import Settings
from .models import (
    Device,
    DeviceInbox,
    DrawerSession,
    DrawerCashMovement,
    OutboxEvent,
    Payment,
    Product,
    Refund,
    RefundAllocation,
    RefundLine,
    Register,
    Sale,
    TenantCounter,
    SaleLine,
    ProductStockSetting,
    SaleConsumptionPlan,
    SaleRefundState,
    TaxRate,
)
from .money import allocate_half_up, format_eur, round_cash, vat_from_gross


class DomainError(Exception):
    status_code = 400
    code = "domain_error"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class NotFound(DomainError):
    status_code = 404
    code = "not_found"


class Conflict(DomainError):
    status_code = 409
    code = "conflict"


class IdempotencyConflict(Conflict):
    code = "idempotency_key_reused"


class NoOpenDrawer(Conflict):
    code = "no_open_drawer"


class ShiftFinal(Conflict):
    code = "shift_final"


class DrawerAlreadyOpen(Conflict):
    code = "drawer_already_open"


class InsufficientTender(DomainError):
    status_code = 422
    code = "insufficient_tender"


class TaxRateMissing(DomainError):
    status_code = 500
    code = "tax_rate_missing"


class LedgerMismatch(DomainError):
    status_code = 500
    code = "ledger_mismatch"


class Forbidden(DomainError):
    status_code = 403
    code = "forbidden"


class ApprovalRequired(Forbidden):
    code = "approval_required"


class InvalidRefund(DomainError):
    status_code = 422
    code = "invalid_refund"


class OverRefund(Conflict):
    code = "over_refund"


class RefundAtItsTill(Conflict):
    code = "refund_at_its_till"


class InsufficientDrawerCash(Conflict):
    code = "insufficient_drawer_cash"


class InvoiceAlreadyPaid(Conflict):
    """#48: a transfer sale is refunded by crediting its invoice; what the customer already
    paid cannot be credited (money back to the customer's bank account is a later slice)."""
    code = "invoice_already_paid"


ROLES = ("cashier", "manager", "owner")
REFUND_ROLES = ("manager", "owner")
CASH_REFUND_METHODS = ("cash", "mixed")   # refunds that pay cash out of the drawer (and count there)


# --------------------------------------------------------------------------- time



def stock_source(s: Session, tenant_id: str, p: Product) -> Product:
    """Owner 08.12 variants: "Latte · kaerapiim" without stock settings of its own
    follows its base ("Latte"): the base's recipe or stocked item is consumed until
    the variant gets a recipe or item of its own (then that one, e.g. oat milk).
    Without this a new variant would sell without consuming anything (#60)."""
    if p.stock_mode == "none" and p.variant_of_id is not None:
        base = s.scalar(select(Product).where(Product.id == p.variant_of_id, Product.tenant_id == tenant_id))
        if base is not None:
            return base
    return p


def entry_stock_modes(s: Session, tenant_id: str, settings: Settings, plan: list | None, warehouse_id: int | None,
                      skus: list[str]) -> dict:
    """#48: a till's own node knows the products but not the warehouses, so it cannot fix a consumption plan.
    It writes into the sale's entry what each line was, so that a refund can say what became of the goods.
    Read before the drawer and counter locks, like the plan itself."""
    if not settings.edge_device_id or plan is not None or warehouse_id is not None:
        return {}
    have = {p.sku: p for p in s.scalars(select(Product).where(Product.tenant_id == tenant_id, Product.sku.in_(skus)))}
    return {"stock": [stock_source(s, tenant_id, have[sku]).stock_mode for sku in skus]}


def set_stock_mode(s: Session, tenant_id: str, p: Product, mode: str, item_id: int | None, now: datetime) -> None:
    """The only way a saved offer changes what a sale of it consumes; keeps ``stock_since`` true
    (a variant that so far followed its stocked base has been consuming since the base did)."""
    if mode != "none":
        before = stock_source(s, tenant_id, p)
        p.stock_since = before.stock_since if before.stock_mode != "none" else now
    keep_setting(s, ProductStockSetting, tenant_id, {"product_id": p.id}, now,
                 {"mode": p.stock_mode, "item_id": p.stock_item_id}, {"mode": mode, "item_id": item_id})
    p.stock_mode, p.stock_item_id = mode, item_id


def keep_setting(s: Session, model, tenant_id: str, owner: dict, now: datetime, was: dict, new: dict) -> None:
    """F107: one more row of a stock setting's history. The caller holds the lock of the owner's row, so the rows
    stand in the order of the changes; a clock read before waiting for that lock never puts one before the last."""
    last = s.scalar(select(model.since).filter_by(tenant_id=tenant_id, **owner).order_by(model.id.desc()).limit(1))
    if last is None:
        last = datetime(1970, 1, 1, tzinfo=timezone.utc)
        s.add(model(tenant_id=tenant_id, **owner, **was, since=last))
        s.flush()
    s.add(model(tenant_id=tenant_id, **owner, **new, since=max(now, last)))


def kept_setting(s: Session, model, tenant_id: str, owner: dict, at: datetime):
    """The row in force at ``at``; before the first one, the first (R9 then says it is not proven); None = no rows."""
    q = select(model).filter_by(tenant_id=tenant_id, **owner)
    return (s.scalar(q.where(model.since <= at).order_by(model.id.desc()).limit(1))
            or s.scalar(q.order_by(model.id).limit(1)))


def stock_source_at(s: Session, tenant_id: str, p: Product, at: datetime) -> tuple[Product, str, int | None]:
    """F107: (offer, mode, stocked item) a sale of ``p`` made at ``at`` takes from: like ``stock_source``,
    but as it was set up then."""
    def then(x: Product) -> tuple[str, int | None]:
        row = kept_setting(s, ProductStockSetting, tenant_id, {"product_id": x.id}, at)
        return (row.mode, row.item_id) if row else (x.stock_mode, x.stock_item_id)

    mode, item_id = then(p)
    if mode == "none" and p.variant_of_id is not None:
        base = s.scalar(select(Product).where(Product.id == p.variant_of_id, Product.tenant_id == tenant_id))
        if base is not None:
            return (base, *then(base))
    return p, mode, item_id


def business_date_for(moment: datetime, settings: Settings) -> date:
    local = moment.astimezone(ZoneInfo(settings.business_timezone))
    return (local - timedelta(hours=settings.business_day_cutoff_hour)).date()


def next_number(s: Session, tenant_id: str, name: str, model, column, count: int = 1) -> int:
    """Next per-tenant document number (see ``TenantCounter``); with ``count`` the last of that many in a row.

    The first use seeds the counter from the existing documents, so databases
    created before counters existed continue their numbering.

    F89: on PostgreSQL the tills first queue for the counter in an advisory lock, held until commit like the
    row itself. A row alone keeps no order: when it is freed, whoever comes by takes it, and one till could
    wait for seconds while the others went past again and again.
    """
    from sqlalchemy.dialects import postgresql, sqlite

    if s.get_bind().dialect.name == "postgresql":
        s.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"counter:{tenant_id}:{name}", 0))))
    ins = (postgresql.insert if s.get_bind().dialect.name == "postgresql" else sqlite.insert)(TenantCounter)
    seed = (select(func.coalesce(func.max(column), 0) + count).where(model.tenant_id == tenant_id)
            .scalar_subquery())
    stmt = ins.values(tenant_id=tenant_id, name=name, value=seed).on_conflict_do_update(
        index_elements=[TenantCounter.tenant_id, TenantCounter.name],
        set_={"value": TenantCounter.value + count},
    ).returning(TenantCounter.value)
    return s.execute(stmt).scalar_one()


def _canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------------- catalog


def list_products(s: Session, tenant_id: str) -> list[Product]:
    return list(
        s.scalars(
            select(Product)
            .where(Product.tenant_id == tenant_id, Product.active.is_(True))
            .order_by(Product.name)
        )
    )


def tax_rate_for(s: Session, category: str, on: date) -> int:
    rate = s.scalar(
        select(TaxRate.rate_bp)
        .where(
            TaxRate.category == category,
            TaxRate.valid_from <= on,
            (TaxRate.valid_to.is_(None)) | (TaxRate.valid_to >= on),
        )
        .order_by(TaxRate.valid_from.desc())
        .limit(1)
    )
    if rate is None:
        raise TaxRateMissing(f"no VAT rate for category '{category}' on {on}")
    return rate


# -------------------------------------------------------------------------- drawer


def list_registers(s: Session, tenant_id: str) -> list[Register]:
    return list(
        s.scalars(
            select(Register)
            .where(Register.tenant_id == tenant_id, Register.active.is_(True))
            .order_by(Register.code)
        )
    )


def get_register(s: Session, tenant_id: str, register_id: int) -> Register:
    r = s.scalar(
        select(Register).where(
            Register.id == register_id,
            Register.tenant_id == tenant_id,
            Register.active.is_(True),
        )
    )
    if r is None:
        raise NotFound("register not found")
    return r


def get_open_drawer(s: Session, tenant_id: str, register_id: int) -> DrawerSession | None:
    return s.scalar(
        select(DrawerSession).where(
            DrawerSession.tenant_id == tenant_id,
            DrawerSession.register_id == register_id,
            DrawerSession.status == "open",
        )
    )


def open_drawer(
    s: Session,
    tenant_id: str,
    register_id: int,
    cashier_id: str,
    float_cents: int,
    now: datetime,
    before_commit=None,
) -> DrawerSession:
    """``before_commit(s, drawer)`` (here, in the close and in cash movements) runs in
    the same transaction: the till's journal entry, or the centre's inbox row."""
    reg = get_register(s, tenant_id, register_id)
    if get_open_drawer(s, tenant_id, register_id) is not None:
        raise DrawerAlreadyOpen("this register already has an open drawer session")
    d = DrawerSession(
        tenant_id=tenant_id,
        register_id=register_id,
        opened_by=cashier_id,
        opened_at=now,
        opening_float_cents=float_cents,
        cash_sales_cents=0,
        sale_count=0,
        status="open",
    )
    s.add(d)
    try:
        s.flush()
        events.emit(s, tenant_id=tenant_id, type="drawer.opened", payload={
            "drawer_id": d.id, "register_id": register_id, "opening_float_cents": float_cents},
            aggregate_type="drawer_session", aggregate_id=str(d.id), aggregate_version=1, now=now,
            location_id=reg.location_id)
        if before_commit is not None:
            before_commit(s, d)
        s.commit()
    except IntegrityError:  # concurrent open on the same register lost the race
        s.rollback()
        raise DrawerAlreadyOpen("this register already has an open drawer session") from None
    return d


def ledger_cash_sales(s: Session, tenant_id: str, drawer_id: int) -> tuple[int, int]:
    """(Σ cash in, count of cash takings) recomputed from immutable records.

    Direct cash sales count with their ``cash_due``. A bill settled with
    payments (C3) takes its cash through each captured cash *payment* (which
    may happen at different registers), so its sale is excluded here and the
    payments are counted instead.
    """
    from .models import Payment

    bill_sale = select(Payment.id).where(Payment.sale_id == Sale.id).exists()
    total, n = s.execute(
        select(func.coalesce(func.sum(Sale.cash_due_cents), 0), func.count(Sale.id)).where(
            Sale.tenant_id == tenant_id,
            Sale.drawer_session_id == drawer_id,
            Sale.payment_method == "cash",
            ~bill_sale,
        )
    ).one()
    p_total, p_n = s.execute(
        select(func.coalesce(func.sum(Payment.amount_cents + Payment.rounding_cents), 0), func.count(Payment.id))
        .where(Payment.tenant_id == tenant_id, Payment.drawer_session_id == drawer_id,
               Payment.method == "cash", Payment.status == "captured")
    ).one()
    return int(total) + int(p_total), int(n) + int(p_n)


def ledger_cash_refunds(s: Session, tenant_id: str, drawer_id: int) -> tuple[int, int]:
    """(Σ cash_paid, count) recomputed from the immutable refunds ledger."""
    total, n = s.execute(
        select(func.coalesce(func.sum(Refund.cash_paid_cents), 0), func.count(Refund.id)).where(
            Refund.tenant_id == tenant_id,
            Refund.drawer_session_id == drawer_id,
            Refund.payment_method.in_(CASH_REFUND_METHODS),
        )
    ).one()
    return int(total), int(n)


def _expected_cash_expr():
    return (
        DrawerSession.opening_float_cents
        + DrawerSession.cash_sales_cents
        - DrawerSession.cash_refunds_cents
        + DrawerSession.cash_in_cents
        - DrawerSession.cash_out_cents
    )


def cash_movement_hash(drawer_id: int, direction: str, amount_cents: int,
                       reason_code: str, reason_text: str) -> str:
    """Server-bound step-up proof and idempotency payload fingerprint."""
    return _sha256(_canonical({"drawer_id": drawer_id, "direction": direction,
                               "amount_cents": amount_cents, "reason_code": reason_code,
                               "reason_text": reason_text.strip()}))


def list_drawers_for_day(s: Session, tenant_id: str, day: date, settings: Settings) -> list[DrawerSession]:
    """Drawer sessions opened on a local business day, by register then time."""
    from datetime import time as dtime
    from zoneinfo import ZoneInfo

    tz = ZoneInfo(settings.business_timezone)
    begins = dtime(settings.business_day_cutoff_hour)      # F74: as in business_date_for, not at midnight
    start = datetime.combine(day, begins, tzinfo=tz)
    end = datetime.combine(day + timedelta(days=1), begins, tzinfo=tz)
    return list(s.scalars(select(DrawerSession).where(
        DrawerSession.tenant_id == tenant_id, DrawerSession.opened_at >= start, DrawerSession.opened_at < end)
        .order_by(DrawerSession.register_id, DrawerSession.opened_at)))


def list_cash_movements(s: Session, tenant_id: str, drawer_id: int) -> list[DrawerCashMovement]:
    get_drawer(s, tenant_id, drawer_id)
    return list(s.scalars(select(DrawerCashMovement)
                          .where(DrawerCashMovement.tenant_id == tenant_id,
                                 DrawerCashMovement.drawer_session_id == drawer_id)
                          .order_by(DrawerCashMovement.sequence_no).limit(1000)))


def record_cash_movement(s: Session, tenant_id: str, drawer_id: int, *,
                         direction: str, amount_cents: int, reason_code: str,
                         reason_text: str, actor: str, idempotency_key: str,
                         now: datetime, approval_id: str | None = None,
                         before_commit=None, closed_shift: bool = False) -> DrawerCashMovement:
    """Append a physical cash-custody movement, never revenue.

    Insertion and the guarded drawer counter update share one transaction.
    A repeated command key returns the same movement. Concurrent duplicate
    inserts arbitrate on the database unique index (not a SELECT race).
    """
    reason_text = reason_text.strip()
    if direction not in ("in", "out") or amount_cents <= 0:
        raise DomainError("cash movement needs an in/out direction and positive amount")
    if not reason_text:
        raise DomainError("cash movement reason is required")
    req_hash = cash_movement_hash(drawer_id, direction, amount_cents, reason_code, reason_text)
    old = s.scalar(select(DrawerCashMovement).where(
        DrawerCashMovement.tenant_id == tenant_id, DrawerCashMovement.idempotency_key == idempotency_key))
    if old is not None:
        if old.request_hash != req_hash:
            raise IdempotencyConflict("the movement key was already used for a different operation")
        return old

    d = get_drawer(s, tenant_id, drawer_id)
    from sqlalchemy.dialects import postgresql, sqlite
    ins = (postgresql.insert if s.get_bind().dialect.name == "postgresql" else sqlite.insert)(DrawerCashMovement)
    mid = str(uuid.uuid4())
    seq = next_number(s, tenant_id, "drawer_cash", DrawerCashMovement, DrawerCashMovement.sequence_no)
    stmt = ins.values(id=mid, tenant_id=tenant_id, register_id=d.register_id, sequence_no=seq,
                      drawer_session_id=drawer_id, direction=direction, amount_cents=amount_cents,
                      reason_code=reason_code, reason_text=reason_text, actor=actor,
                      approval_id=approval_id, idempotency_key=idempotency_key,
                      request_hash=req_hash, created_at=now).on_conflict_do_nothing(
                          index_elements=[DrawerCashMovement.tenant_id, DrawerCashMovement.idempotency_key]
                      ).returning(DrawerCashMovement.id)
    inserted = s.execute(stmt).scalar_one_or_none()
    if inserted is None:
        old = s.scalar(select(DrawerCashMovement).where(
            DrawerCashMovement.tenant_id == tenant_id, DrawerCashMovement.idempotency_key == idempotency_key))
        if old is None or old.request_hash != req_hash:
            raise IdempotencyConflict("the movement key was already used for a different operation")
        return old

    conditions = [DrawerSession.id == drawer_id,
                  DrawerSession.tenant_id == tenant_id,
                  DrawerSession.status == "open"]
    if direction == "out":
        conditions.append(_expected_cash_expr() >= amount_cents)
    values = ({"cash_in_cents": DrawerSession.cash_in_cents + amount_cents}
              if direction == "in" else
              {"cash_out_cents": DrawerSession.cash_out_cents + amount_cents})
    if closed_shift:                # a till's own entry, see add_to_closed_shift
        add_to_closed_shift(s, tenant_id, drawer_id, now, **{f"cash_{direction}_cents": amount_cents})
    elif s.execute(update(DrawerSession).where(*conditions).values(**values)
                   .execution_options(synchronize_session=False)).rowcount != 1:
        s.rollback()
        if direction == "out" and d.status == "open":
            raise InsufficientDrawerCash("not enough physical cash in the drawer")
        raise NoOpenDrawer("the drawer is closed or unavailable")

    # Reconcile the cached physical movement totals against the immutable ledger.
    # These are physical cash custody events, NOT pos.sale.completed or VAT.
    events.emit(s, tenant_id=tenant_id, type="drawer.cash.moved", payload={
        "movement_id": mid, "drawer_id": drawer_id, "register_id": d.register_id,
        "direction": direction, "amount_cents": amount_cents, "reason_code": reason_code,
        "actor": actor, "approval_id": approval_id
    }, aggregate_type="drawer_cash_movement", aggregate_id=mid, aggregate_version=1, now=now,
       location_id=d.register.location_id)
    if before_commit is not None:
        before_commit(s, s.get(DrawerCashMovement, mid))
    s.commit()
    return s.get(DrawerCashMovement, mid)


def get_drawer(s: Session, tenant_id: str, drawer_id: int) -> DrawerSession:
    d = s.scalar(
        select(DrawerSession).where(
            DrawerSession.id == drawer_id, DrawerSession.tenant_id == tenant_id
        )
    )
    if d is None:
        raise NotFound("drawer session not found")
    return d


def _claim_drawer(s: Session, tenant_id: str, drawer_id: int, cash_due: int) -> bool:
    """Atomically add a sale to a drawer *only if it is still open*.

    This single conditional UPDATE is the concurrency guard between sales and
    close: on PostgreSQL it takes the row lock and, under READ COMMITTED,
    re-evaluates ``status='open'`` after a concurrent close commits, so it
    matches 0 rows. On SQLite writers are already serialized (BEGIN
    IMMEDIATE). Either way a sale can never land in a closed drawer.
    """
    res = s.execute(
        update(DrawerSession)
        .where(
            DrawerSession.id == drawer_id,
            DrawerSession.tenant_id == tenant_id,
            DrawerSession.status == "open",
        )
        .values(
            cash_sales_cents=DrawerSession.cash_sales_cents + cash_due,
            sale_count=DrawerSession.sale_count + 1,
        )
        .execution_options(synchronize_session=False)
    )
    return res.rowcount == 1


LATE_NOTE = "Pärast sulgemist lisati selle vahetuse kassa kirjeid; oodatud summa ja vahe on uuendatud."


def add_to_closed_shift(s: Session, tenant_id: str, drawer_id: int, now: datetime, **cents: int) -> None:
    """A till's own entry that waited for review is recorded in the shift it was made in, although
    that shift is closed (only ``sync.retry``, a manager's act). What was counted never changes; what
    was expected, and so the difference, does. A shift that is in a Z report is final."""
    from . import closing

    d = get_drawer(s, tenant_id, drawer_id)
    if closing.shift_in_z(s, tenant_id, d):
        raise ShiftFinal(f"shift #{d.id} is in a Z report, which cannot change; review and decide how to record this entry")
    delta = (cents.get("cash_sales_cents", 0) + cents.get("cash_in_cents", 0)
             - cents.get("cash_refunds_cents", 0) - cents.get("cash_out_cents", 0))
    res = s.execute(update(DrawerSession).where(
        DrawerSession.id == drawer_id, DrawerSession.tenant_id == tenant_id, DrawerSession.status == "closed",
        *([] if delta >= 0 else [DrawerSession.expected_cents + delta >= 0])).values(
        expected_cents=DrawerSession.expected_cents + delta, variance_cents=DrawerSession.variance_cents - delta,
        **{k: getattr(DrawerSession, k) + v for k, v in cents.items()}).execution_options(synchronize_session=False))
    if res.rowcount != 1:
        raise InsufficientDrawerCash("this shift did not hold that much cash; retry its waiting sales first")
    d = s.scalar(select(DrawerSession).where(DrawerSession.id == drawer_id).execution_options(populate_existing=True))
    if LATE_NOTE not in (d.note or ""):
        d.note = f"{d.note} · {LATE_NOTE}" if d.note else LATE_NOTE
    version = s.scalar(select(func.max(OutboxEvent.aggregate_version)).where(
        OutboxEvent.tenant_id == tenant_id, OutboxEvent.aggregate_type == "drawer_session",
        OutboxEvent.aggregate_id == str(d.id))) or 2
    events.emit(s, tenant_id=tenant_id, type="drawer.closed", payload={
        "drawer_id": d.id, "register_id": d.register_id, "expected_cents": d.expected_cents,
        "counted_cents": d.counted_cents, "variance_cents": d.variance_cents},
        aggregate_type="drawer_session", aggregate_id=str(d.id), aggregate_version=version + 1, now=now,
        location_id=d.register.location_id)


def close_drawer(
    s: Session,
    tenant_id: str,
    drawer_id: int,
    cashier_id: str,
    counted_cents: int,
    note: str | None,
    now: datetime,
    variance_allowed=None,
    before_commit=None,
) -> DrawerSession:
    """``variance_allowed(s, drawer) -> bool`` is asked, inside the closing
    transaction, only when the counted cash differs from expected; False
    rolls the close back with ``ApprovalRequired`` (step-up, RFC-0002)."""
    get_drawer(s, tenant_id, drawer_id)  # 404 for other tenants
    # Atomic close: expected is computed from the running total *inside* the
    # same UPDATE that flips the status, so no sale can slip in between.
    res = s.execute(
        update(DrawerSession)
        .where(
            DrawerSession.id == drawer_id,
            DrawerSession.tenant_id == tenant_id,
            DrawerSession.status == "open",
        )
        .values(
            status="closed",
            closed_by=cashier_id,
            closed_at=now,
            note=note,
            counted_cents=counted_cents,
            expected_cents=_expected_cash_expr(),
            variance_cents=counted_cents - _expected_cash_expr(),
        )
        .execution_options(synchronize_session=False)
    )
    if res.rowcount != 1:
        s.rollback()
        raise Conflict("drawer session is already closed")

    d = s.scalar(
        select(DrawerSession)
        .where(DrawerSession.id == drawer_id)
        .execution_options(populate_existing=True)
    )
    # Invariant: running total must equal the immutable ledger. If not, refuse
    # to close (rollback) — a human must investigate.
    ledger_total, ledger_n = ledger_cash_sales(s, tenant_id, drawer_id)
    if (ledger_total, ledger_n) != (d.cash_sales_cents, d.sale_count):
        s.rollback()
        raise LedgerMismatch(
            f"drawer running total {d.cash_sales_cents}/{d.sale_count} != "
            f"ledger {ledger_total}/{ledger_n}"
        )
    ref_total, ref_n = ledger_cash_refunds(s, tenant_id, drawer_id)
    if (ref_total, ref_n) != (d.cash_refunds_cents, d.refund_count):
        s.rollback()
        raise LedgerMismatch(
            f"drawer refund total {d.cash_refunds_cents}/{d.refund_count} != "
            f"ledger {ref_total}/{ref_n}"
        )
    # Physical cash IN/OUT is a distinct immutable ledger; do not close if
    # somebody altered the cached drawer counters or dropped a movement.
    for direction, expected in (("in", d.cash_in_cents), ("out", d.cash_out_cents)):
        posted = s.scalar(select(func.coalesce(func.sum(DrawerCashMovement.amount_cents), 0))
                          .where(DrawerCashMovement.tenant_id == tenant_id,
                                 DrawerCashMovement.drawer_session_id == drawer_id,
                                 DrawerCashMovement.direction == direction)) or 0
        if int(posted) != int(expected):
            s.rollback()
            raise LedgerMismatch("physical cash custody movements disagree with drawer counters")

    variance = d.variance_cents
    if variance and variance_allowed is not None and not variance_allowed(s, d):
        s.rollback()
        raise ApprovalRequired(
            f"counted cash differs from expected by {format_eur(variance)}; "
            "a manager must approve this close"
        )
    events.emit(s, tenant_id=tenant_id, type="drawer.closed", payload={
        "drawer_id": d.id, "register_id": d.register_id, "expected_cents": d.expected_cents,
        "counted_cents": d.counted_cents, "variance_cents": d.variance_cents},
        aggregate_type="drawer_session", aggregate_id=str(d.id), aggregate_version=2, now=now,
        location_id=d.register.location_id)
    if before_commit is not None:
        before_commit(s, d)
    s.commit()
    return d


# --------------------------------------------------------------------------- sales


@dataclass
class LineRequest:
    product_id: int
    quantity: int
    unit_price_cents: int | None = None   # open-price product only ("vaba summa")
    note: str | None = None               # kitchen note ("ilma sibulata"), not a price input
    discount_pct: int | None = None       # owner 07.12: % off this line (1..100), with a reason
    discount_reason: str | None = None
    discount_name: str | None = None      # OFFICE's named discount
    held_price_cents: int | None = None   # F62: a bill line's own price; set by the server, never by a client
    priced_at: datetime | None = None
    extras: tuple = ()                    # extras.Extra on each unit; ``with_extras`` makes them lines
    extra_of: int | None = None           # such a line: the number of its dish's line, from 1
    combo: object | None = None           # combos.Part: this line is a part of a combo


def with_extras(lines: list[LineRequest]) -> list[LineRequest]:
    """Every extra as a line of its own right after its dish, with the dish's discount (or its own smaller one).
    Already flat lines stay."""
    out: list[LineRequest] = []

    def off(ln: LineRequest, x) -> dict:
        pct = ln.discount_pct if x.pct is None or not ln.discount_pct else x.pct
        return {"discount_pct": pct, "discount_reason": ln.discount_reason, "discount_name": ln.discount_name} if pct else {}
    for ln in lines:
        out.append(dataclasses.replace(ln, extras=()) if ln.extras else ln)
        no, each = len(out), {}
        for x in ln.extras:
            each.setdefault(x.product_id, []).append(x)
        out += [LineRequest(pid, ln.quantity * len(xs), **off(ln, xs[0]),
                            held_price_cents=xs[0].held_price_cents, priced_at=xs[0].priced_at, extra_of=no)
                for pid, xs in each.items()]
    return out


class PriceMoved(Conflict):
    """The till shows an older sum than the goods cost now: the cashier says the new one first."""
    code = "price_changed"


DISCOUNT_REASONS = ("STAFF", "REGULAR", "COMPLAINT", "PROMO", "OTHER")
DISCOUNT_LABELS = {"STAFF": "töötaja", "REGULAR": "püsiklient", "COMPLAINT": "heastamine",
                   "PROMO": "kampaania", "OTHER": ""}


class InvalidDiscount(DomainError):
    status_code = 422
    code = "invalid_discount"


def discount_cents(base_cents: int, pct: int | None) -> int:
    """Half-up share of the line base (unit × qty); 100 % takes it all."""
    if not pct:
        return 0
    return (base_cents * pct + 50) // 100


def line_request(ln) -> "LineRequest":
    """The pricing request for an order line (one place: payments, close, reconcile)."""
    from . import combos, extras
    return LineRequest(ln.product_id, ln.quantity, ln.unit_price_cents, ln.note,
                       getattr(ln, "discount_pct", None), getattr(ln, "discount_reason", None), getattr(ln, "discount_name", None),
                       getattr(ln, "held_price_cents", None), getattr(ln, "priced_at", None),
                       extras=tuple(extras.load(getattr(ln, "extras", None))), combo=combos.of_line(ln))


def _request_hash(register_id: int, lines: list[LineRequest], tendered_cents: int,
                  extra: dict | None = None) -> str:
    body = {
        "register_id": register_id,
        "payment_method": "cash",
        "tendered_cents": tendered_cents,
        # an open-price line adds its typed amount; other lines keep their old shape
        "lines": [[ln.product_id, ln.quantity] + ([ln.unit_price_cents] if ln.unit_price_cents is not None else [])
                  + ([{"note": ln.note}] if ln.note else [])   # only when present: old hashes unchanged
                  + ([{"discount": [ln.discount_pct, ln.discount_reason]}] if ln.discount_pct else [])
                  + ([{"extra_of": ln.extra_of}] if ln.extra_of else [])
                  # what was asked for, not the cents worked out from it: a repeat after a new price is still the same request
                  + ([{"combo": [ln.combo.no, ln.combo.combo_id or ln.combo.version_id]}] if ln.combo else [])
                  for ln in lines],
    }
    if extra:  # only added when present, so existing hashes are unchanged
        body["extra"] = extra
    return _sha256(_canonical(body))


def _price_lines(s: Session, tenant_id: str, lines: list[LineRequest], bdate: date,
                 sale_id: str | None, *, location_id: int | None = None,
                 at: datetime | None = None, prices_before: datetime | None = None) -> list[SaleLine]:
    """Server-side pricing: outlet price × quantity, VAT by business date.

    Single source of truth for both real sales and quotes. The unit price is
    the approved price valid at ``at`` for the outlet ``location_id``
    (``catalog.price_for``, P1-1a); ``at`` None = now. A bill line that holds its
    price (F62) is sold at that. Returns unsaved
    SaleLine snapshots (never added to the session here).
    """
    from . import availability, catalog, combos  # local: they import this module

    lines = with_extras(lines)
    at = at or datetime.now(timezone.utc)
    out: list[SaleLine] = []
    goods: list[tuple] = []
    for i, req in enumerate(lines, start=1):
        p = s.scalar(
            select(Product).where(
                Product.id == req.product_id,
                Product.tenant_id == tenant_id,
                Product.active.is_(True),
            )
        )
        if p is None:
            # Same response for "missing" and "belongs to another tenant".
            raise NotFound(f"product {req.product_id} not found")
        rate = tax_rate_for(s, p.tax_category, bdate)
        typed = availability.check_open_price(s, tenant_id, p, req.unit_price_cents)
        unit = (typed if typed is not None else req.held_price_cents if req.held_price_cents is not None
                else catalog.price_for(s, tenant_id, p, location_id, at, before=prices_before))
        goods.append((req, p, rate, unit))
    parts = combos.work_out(s, tenant_id, [(req.combo, p.id, unit, req.quantity) for req, p, _rate, unit in goods],
                            location_id=location_id, day=bdate) if any(req.combo for req in lines) else [None] * len(goods)
    for i, ((req, p, rate, unit), part) in enumerate(zip(goods, parts), start=1):
        pct = req.discount_pct or None
        if pct is not None:
            if not (isinstance(pct, int) and 1 <= pct <= 100) or req.discount_reason not in DISCOUNT_REASONS:
                raise InvalidDiscount("a discount is 1-100 % with a known reason")
            if part is not None:
                raise InvalidDiscount("a part of a combo takes no other discount")
        if part is not None and not 0 <= part.off_cents <= unit:
            raise combos.ComboRefused("the combo takes more off than the part costs")
        off = part.off_cents * req.quantity if part is not None else discount_cents(unit * req.quantity, pct)
        gross = unit * req.quantity - off
        vat = vat_from_gross(gross, rate)
        out.append(SaleLine(
            sale_id=sale_id,
            tenant_id=tenant_id,
            line_no=i,
            product_id=p.id,
            sku=p.sku,
            name=p.name,
            unit_price_cents=unit,
            quantity=req.quantity,
            note=req.note or None,
            extra_of=req.extra_of,
            discount_pct=pct,
            discount_reason=req.discount_reason if pct else None,
            discount_name=req.discount_name if pct else None,
            discount_cents=off,
            **combos.on_line(part),
            gross_cents=gross,
            tax_category=p.tax_category,
            vat_rate_bp=rate,
            vat_cents=vat,
            net_cents=gross - vat,
        ))
    return out


def quote_cash_sale(s: Session, *, tenant_id: str, lines: list[LineRequest],
                    settings: Settings, now: datetime, location_id: int | None = None) -> dict:
    """Read-only price preview with exactly the sale's pricing; writes nothing.

    The UI shows these server numbers instead of computing VAT/rounding itself.
    The authoritative amounts are still the ones returned by the sale.
    """
    bdate = business_date_for(now, settings)
    priced = _price_lines(s, tenant_id, lines, bdate, None, location_id=location_id, at=now)
    s.rollback()  # nothing to persist; release the transaction
    total = sum(ln.gross_cents for ln in priced)
    vat_total = sum(ln.vat_cents for ln in priced)
    cash_due = round_cash(total, settings.cash_rounding_step_cents)
    return {
        "business_date": bdate.isoformat(),
        "total_cents": total,
        "vat_cents": vat_total,
        "net_cents": total - vat_total,
        "cash_rounding_cents": cash_due - total,
        "cash_due_cents": cash_due,
        "lines": [
            {"line_no": ln.line_no, "product_id": ln.product_id, "sku": ln.sku,
             "name": ln.name, "unit_price_cents": ln.unit_price_cents,
             "quantity": ln.quantity, "gross_cents": ln.gross_cents,
             "discount_pct": ln.discount_pct, "discount_name": ln.discount_name, "discount_cents": ln.discount_cents,
             "vat_rate_bp": ln.vat_rate_bp, "vat_cents": ln.vat_cents, "extra_of": ln.extra_of, "combo_no": ln.combo_no,
             "combo_name": ln.combo_name}
            for ln in priced
        ],
        "binding": False,
    }


def extra_lines(lines) -> dict:
    """For a till's journal: which lines are extras of which and which are parts of a combo, with the cents each unit
    gave up. Only when there are any: old entries keep their shape."""
    rows = [[ln.line_no, ln.extra_of] for ln in lines if ln.extra_of]
    parts = [[ln.line_no, ln.combo_no, ln.combo_version_id, ln.combo_off_cents] for ln in lines if ln.combo_version_id]
    return {**({"extra_of": rows} if rows else {}), **({"combos": parts} if parts else {})}


def _find_by_key(s: Session, tenant_id: str, key: str) -> Sale | None:
    return s.scalar(
        select(Sale).where(Sale.tenant_id == tenant_id, Sale.idempotency_key == key)
    )


def _replay_or_conflict(existing: Sale, req_hash: str) -> tuple[Sale, bool]:
    if existing.request_hash != req_hash:
        raise IdempotencyConflict(
            "Idempotency-Key was already used for a different sale request"
        )
    return existing, True


def create_cash_sale(
    s: Session,
    *,
    tenant_id: str,
    register_id: int,
    cashier_id: str,
    idempotency_key: str,
    lines: list[LineRequest],
    tendered_cents: int,
    settings: Settings,
    now: datetime,
    before_commit=None,
    hash_extra: dict | None = None,
    actor_device_id: str | None = None,
    actor_session_id: str | None = None,
    refuse_sold_out: bool = False,
    occurred_at: datetime | None = None,
    printed_receipt: tuple[int, str | None] | None = None,
    prices_before: datetime | None = None,
    closed_shift_id: int | None = None,
    reporting_group_paths: list[str | None] | None = None,
    away: bool = False,
    entry=None,
    expected_total_cents: int | None = None,
) -> tuple[Sale, bool]:
    """Create a cash sale on one register. Returns ``(sale, replayed)``.

    ``before_commit(s, sale)`` runs inside the same transaction just before
    commit (e.g. to close an order atomically with its sale); a DomainError
    it raises rolls back everything. ``hash_extra`` is bound into the
    idempotency request hash (e.g. the order id being paid).

    ``occurred_at``: when the sale was really made, for a till's offline sale
    that arrives later (only ``sync`` passes it, after checking the time). It
    decides the business date, VAT rate, price, recipe and stock moment;
    ``now`` stays the time of recording. None = made now.

    ``entry(sale, lines)``: what the journal entry says beside the sale itself (a bill: its table, tenders, discounts).

    ``expected_total_cents``: what the till showed. Another total now (a time price began or ended) takes no money.

    ``printed_receipt``: (number, label) the till already gave the customer for such a sale.
    ``prices_before``: price it as a till that knew only the prices approved before this moment
    (only ``sync``, after it proved the total).

    ``closed_shift_id``: record it in this closed shift (see ``add_to_closed_shift``).

    A retry with the same key and identical body returns the original sale and
    creates nothing. The same key with a different body is a 409.
    """
    ordered, lines = lines, with_extras(lines)
    req_hash = _request_hash(register_id, lines, tendered_cents, {**(hash_extra or {}), "away": True} if away else hash_extra)

    existing = _find_by_key(s, tenant_id, idempotency_key)
    if existing is not None:
        return _replay_or_conflict(existing, req_hash)

    from . import offline  # edge node: refuse NEW sales past the offline limit (replays above still work)
    offline.guard(s, settings, tenant_id, now, staff_id=cashier_id)

    register = get_register(s, tenant_id, register_id)
    if refuse_sold_out:             # a new express sale; a bill already holding the product stays payable
        from . import availability, extras
        extras.require_offered(s, tenant_id, [(ln.product_id, ln.quantity, tuple(x.product_id for x in ln.extras)) for ln in ordered])
        availability.require_available(s, tenant_id, register.location_id, [ln.product_id for ln in lines], now)
    drawer = (get_open_drawer(s, tenant_id, register_id) if closed_shift_id is None
              else get_drawer(s, tenant_id, closed_shift_id))
    if drawer is None:
        raise NoOpenDrawer("open this register's cash drawer before selling")

    made_at = occurred_at or now
    bdate = business_date_for(made_at, settings)
    sale_id = str(uuid.uuid4())
    correlation_id = str(uuid.uuid4())

    sale_lines = _price_lines(s, tenant_id, lines, bdate, sale_id, location_id=register.location_id, at=made_at,
                              prices_before=prices_before)
    from . import reporting_groups
    reporting_groups.attach(s, tenant_id, sale_lines, reporting_group_paths)
    total = sum(ln.gross_cents for ln in sale_lines)
    vat_total = sum(ln.vat_cents for ln in sale_lines)
    if expected_total_cents not in (None, total):
        raise PriceMoved(f"the total is {total} now, not {expected_total_cents}")
    cash_due = round_cash(total, settings.cash_rounding_step_cents)
    if tendered_cents < cash_due:
        raise InsufficientTender(
            f"tendered {format_eur(tendered_cents)} < due {format_eur(cash_due)}"
        )

    # #69: the sales warehouse and (part 2) what the sale takes from stock are decided NOW, read
    # before the drawer and receipt-counter locks; inside them only rows are written (#60 11.12).
    from .inventory import resolve_consumption_plan, store_consumption_plan

    stock_wh = sales_warehouse_id(s, tenant_id, register.location_id, made_at)
    consumption = resolve_consumption_plan(s, tenant_id, warehouse_id=stock_wh, business_date=bdate,
                                           register_id=register_id,
                                           lines=[(ln.sku, ln.quantity) for ln in sale_lines], sold_at=made_at)
    stock_modes = entry_stock_modes(s, tenant_id, settings, consumption, stock_wh, [ln.sku for ln in sale_lines])

    # The read above may be stale (another request may have closed the drawer
    # since). The conditional UPDATE is authoritative.
    if closed_shift_id is not None:
        add_to_closed_shift(s, tenant_id, drawer.id, now, cash_sales_cents=cash_due, sale_count=1)
    elif not _claim_drawer(s, tenant_id, drawer.id, cash_due):
        s.rollback()
        raise NoOpenDrawer("the cash drawer was closed; sale not recorded")
    # Lock order everywhere: drawer row, then counter rows (tenant receipt,
    # register series, journal) - no deadlock cycle.
    receipt_no = next_number(s, tenant_id, "receipt", Sale, Sale.receipt_no)
    from . import journal

    register_receipt_no, receipt_label = (
        journal.next_register_receipt(s, tenant_id, register) if printed_receipt is None
        else journal.keep_register_receipt(s, tenant_id, register, *printed_receipt))

    sale = Sale(
        id=sale_id,
        tenant_id=tenant_id,
        receipt_no=receipt_no,
        register_id=register_id,
        drawer_session_id=drawer.id,
        cashier_id=cashier_id,
        device_id=actor_device_id,
        session_id=actor_session_id,
        idempotency_key=idempotency_key,
        request_hash=req_hash,
        correlation_id=correlation_id,
        created_at=made_at,
        business_date=bdate,
        payment_method="cash",
        net_cents=total - vat_total,
        vat_cents=vat_total,
        total_cents=total,
        cash_rounding_cents=cash_due - total,
        cash_due_cents=cash_due,
        tendered_cents=tendered_cents,
        change_cents=tendered_cents - cash_due,
        register_receipt_no=register_receipt_no,
        receipt_label=receipt_label,
        stock_warehouse_id=stock_wh,
        away=away,
    )
    store_consumption_plan(s, tenant_id, sale, consumption, now)  # #69 part 2: writes only
    s.add(sale)
    s.add_all(sale_lines)
    _sale_completed_event(s, sale, sale_lines, made_at, register.location_id)
    try:
        s.flush()  # assigns sale line ids; a concurrent same-key sale fails HERE (handled below)
        # The lines are known: mark the collection loaded so before_commit hooks read it without SQL.
        set_committed_value(sale, "lines", sorted(sale_lines, key=lambda ln: ln.line_no))
        journal.record(s, settings, tenant_id=tenant_id, register_id=register_id, entry_type="sale",
                       entity_id=sale_id, summary=journal.sale_summary(sale, sale_lines), now=now,
                       payload={"register_code": register.code, "cashier_id": cashier_id,
                                "tendered_cents": tendered_cents, "local_time": now.isoformat(),
                                "lines": [[ln.sku, ln.quantity] + ([rq.unit_price_cents] if rq.unit_price_cents is not None
                                                                  else []) for ln, rq in zip(sale_lines, lines)],
                                **stock_modes, **extra_lines(sale_lines), **({"away": True} if away else {}), **(entry(sale, sale_lines) if entry else {}),
                                "reporting_group_paths": reporting_groups.wire(sale_lines),
                                "expect": {"total_cents": total, "cash_due_cents": cash_due,
                                           "register_receipt_no": register_receipt_no,
                                           "receipt_label": receipt_label}})
        s.add_all(
            RefundAllocation(
                sale_line_id=ln.id,
                tenant_id=tenant_id,
                sale_id=sale_id,
                original_quantity=ln.quantity,
                refunded_quantity=0,
                refunded_gross_cents=0,
                refunded_vat_cents=0,
            )
            for ln in sale_lines
        )
        s.add(SaleRefundState(sale_id=sale_id, tenant_id=tenant_id,
                              refunded_gross_cents=0, refunded_cash_cents=0))
        if before_commit is not None:
            try:
                before_commit(s, sale)
            except DomainError:
                s.rollback()
                raise
        s.commit()
    except IntegrityError:
        # Concurrent request with the same key (or receipt number) won.
        s.rollback()
        existing = _find_by_key(s, tenant_id, idempotency_key)
        if existing is not None:
            return _replay_or_conflict(existing, req_hash)
        raise Conflict("concurrent sale conflict; retry with the same Idempotency-Key")
    s.refresh(sale)
    return sale, False


def sales_warehouse_id(s: Session, tenant_id: str, location_id: int, at: datetime) -> int | None:
    """#69: the place's sales warehouse when the sale was made (F107: a till's late sale), fixed on the sale."""
    from .models import SalesWarehouseSetting, Warehouse

    row = kept_setting(s, SalesWarehouseSetting, tenant_id, {"location_id": location_id}, at)
    if row is not None:
        return row.warehouse_id

    return s.scalar(select(Warehouse.id).where(Warehouse.tenant_id == tenant_id, Warehouse.location_id == location_id,
                                               Warehouse.is_default.is_(True)))


def _sale_completed_event(s: Session, sale: Sale, lines: list[SaleLine], now: datetime,
                          location_id: int) -> OutboxEvent:
    payload = {
        "sale_id": sale.id,
        "receipt_no": sale.receipt_no,
        "register_id": sale.register_id,
        "drawer_session_id": sale.drawer_session_id,
        "business_date": sale.business_date.isoformat(),
        "payment_method": sale.payment_method,
        "total_cents": sale.total_cents,
        "vat_cents": sale.vat_cents,
        "net_cents": sale.net_cents,
        "cash_due_cents": sale.cash_due_cents,
        "cash_rounding_cents": sale.cash_rounding_cents,
        "lines": [
            {
                "sku": ln.sku,
                "quantity": ln.quantity,
                "unit_price_cents": ln.unit_price_cents,
                "gross_cents": ln.gross_cents,
                "vat_rate_bp": ln.vat_rate_bp,
                "vat_cents": ln.vat_cents,
            }
            for ln in lines
        ],
    }
    return events.emit(s, tenant_id=sale.tenant_id, type="pos.sale.completed", version=1, payload=payload,
                       aggregate_type="sale", aggregate_id=sale.id, aggregate_version=1, now=now,
                       correlation_id=sale.correlation_id, location_id=location_id)


def get_sale(s: Session, tenant_id: str, sale_id: str) -> Sale:
    sale = s.scalar(select(Sale).where(Sale.id == sale_id, Sale.tenant_id == tenant_id))
    if sale is None:
        raise NotFound("sale not found")
    return sale


def list_sales(s: Session, tenant_id: str, business_date: date | None = None) -> list[Sale]:
    q = select(Sale).where(Sale.tenant_id == tenant_id)
    if business_date is not None:
        q = q.where(Sale.business_date == business_date)
    return list(s.scalars(q.order_by(Sale.receipt_no)))


_RECEIPT_NO = re.compile(r"#?(\d{1,9})")


def find_sales_by_receipt(s: Session, tenant_id: str, text: str) -> list[Sale]:
    """#48: find a sale by the number printed on its receipt, on any business day.

    "123" / "#123" is the tenant-wide receipt number; anything else is a till's own label
    (e.g. "K1-000123", case-insensitive); a refund's number ("K1-000123/T1") finds its sale.
    Unknown or malformed text finds nothing."""
    text = sale_number(text or "")
    m = _RECEIPT_NO.fullmatch(text)
    q = select(Sale).where(Sale.tenant_id == tenant_id)
    if m:
        q = q.where(Sale.receipt_no == int(m.group(1)))
    elif 0 < len(text) <= 24:
        q = q.where(func.upper(Sale.receipt_label) == text.upper())
    else:
        return []
    return list(s.scalars(q.order_by(Sale.receipt_no)))


# ------------------------------------------------------------------------- refunds


@dataclass
class RefundLineRequest:
    line_no: int
    quantity: int
    disposition: str = "none"          # #48: restock | waste | none
    waste_reason: str | None = None


DISPOSITIONS = ("restock", "waste", "none")


def refund_state(s: Session, tenant_id: str, sale_id: str) -> dict[int, RefundAllocation]:
    """sale_line_id -> allocation (refunded so far)."""
    rows = s.scalars(
        select(RefundAllocation).where(
            RefundAllocation.tenant_id == tenant_id, RefundAllocation.sale_id == sale_id
        ).execution_options(populate_existing=True)
    )
    return {r.sale_line_id: r for r in rows}


def refund_stock_modes(s: Session, tenant_id: str, sale: Sale) -> dict[int, str | None]:
    """Sale-time stock source for each original line, never today's catalogue.

    Unknown/unplanned or ambiguous old references must not authorize a physical
    return. A duplicate/boundary reference can overlap another recipe line.
    Read the frozen plan once and preserve the existing movement reference
    contract; do not guess a line from the current product or recipe.
    """
    from .stock_refs import StockReferenceError, plan_modes

    quantities = {ln.line_no: ln.quantity for ln in sale.lines}
    unknown = dict.fromkeys(quantities, None)
    if sale.tenant_id != tenant_id:
        return unknown
    if not sale.consumption_planned:
        from .journal import till_stock_modes

        return till_stock_modes(s, sale) or unknown      # a till's node without a warehouse
    rows = list(s.scalars(select(SaleConsumptionPlan).where(
        SaleConsumptionPlan.tenant_id == tenant_id, SaleConsumptionPlan.sale_id == sale.id)))
    try:
        return plan_modes(rows, quantities, sale.stock_warehouse_id)
    except StockReferenceError:
        return unknown


def _check_disposition(req: RefundLineRequest, mode: str | None) -> None:
    """#48: the original sale, not a later edit, decides physical treatment."""
    if req.disposition not in DISPOSITIONS:
        raise InvalidRefund(f"line {req.line_no}: disposition must be restock, waste or none")
    if req.disposition == "none":
        return
    if mode is None:
        raise InvalidRefund(f"line {req.line_no}: original stock source is unresolved; only money-only refund is available")
    if req.disposition == "restock" and mode != "item":
        raise InvalidRefund(f"line {req.line_no}: only sealed stocked goods can go back to stock"
                            + (" (prepared food is written off, never restocked as ingredients)"
                               if mode == "recipe" else ""))
    if req.disposition == "waste":
        if mode not in ("item", "recipe"):
            raise InvalidRefund(f"line {req.line_no}: this product is not stock-tracked; use disposition none")
        if len((req.waste_reason or "").strip()) < 3:
            raise InvalidRefund(f"line {req.line_no}: a write-off needs a reason")


def _refund_request_hash(sale_id: str, register_id: int, lines: list[RefundLineRequest],
                         reason: str) -> str:
    return _sha256(_canonical({
        "sale_id": sale_id,
        "register_id": register_id,
        "payment_method": "cash",
        "reason": reason,
        # #48: the disposition is part of the request (an approval for "restock"
        # does not authorise "waste"); "none" keeps the pre-#48 hash unchanged.
        "lines": sorted([ln.line_no, ln.quantity] + ([] if ln.disposition == "none" and not ln.waste_reason
                                                      else [ln.disposition, ln.waste_reason or ""])
                        for ln in lines),
    }))


def _find_refund_by_key(s: Session, tenant_id: str, key: str) -> Refund | None:
    return s.scalar(
        select(Refund).where(Refund.tenant_id == tenant_id, Refund.idempotency_key == key)
    )


def _refund_replay_or_conflict(existing: Refund, req_hash: str) -> tuple[Refund, bool]:
    if existing.request_hash != req_hash:
        raise IdempotencyConflict(
            "Idempotency-Key was already used for a different refund request"
        )
    return existing, True


REFUND_METHODS = ("cash", "card", "mixed", "transfer")


def card_refunded_cents(s: Session, tenant_id: str, sale_id: str) -> int:
    """Σ already sent back to the card for this sale (immutable refunds ledger)."""
    return int(s.scalar(select(func.coalesce(func.sum(Refund.card_refund_cents), 0)).where(
        Refund.tenant_id == tenant_id, Refund.original_sale_id == sale_id)) or 0)


def refund_cash_due(s: Session, tenant_id: str, sale: Sale, cash_part: int, settings: Settings) -> int:
    """Cash to pay out for ``cash_part`` of gross refunded in cash, with the
    cumulative per-sale cash rounding: round(Σ cash gross after) − Σ cash paid.
    Card parts never take part in the rounding."""
    state = s.scalar(select(SaleRefundState).where(
        SaleRefundState.sale_id == sale.id, SaleRefundState.tenant_id == tenant_id)
        .execution_options(populate_existing=True))
    if state is None:
        raise LedgerMismatch(f"no refund state for sale {sale.id}")
    cash_gross_before = state.refunded_gross_cents - card_refunded_cents(s, tenant_id, sale.id)
    if cash_part == 0:
        return 0
    # A part in cash is taken to the cent: the last refund gives back exactly what was handed over, an earlier one no more.
    gross, handed = cash_gross_before + cash_part, sale.cash_due_cents
    taken = handed - sale.cash_rounding_cents
    target = round_cash(gross, settings.cash_rounding_step_cents)
    if gross <= taken:
        target = handed if gross == taken else min(target, handed)
    return target - state.refunded_cash_cents


def refund_till(s: Session, tenant_id: str, sale: Sale) -> str | None:
    """The till that alone may refund this sale, or None = it may be refunded here.

    A till that keeps its own database refunds its sales without asking the centre and is not told what the
    centre refunded. If both could refund, the customer would be paid twice for the same goods. When office
    revokes the device (lost, broken, replaced), nobody can refund there any more and the centre takes over."""
    device_id = s.scalar(select(DeviceInbox.device_id).where(DeviceInbox.tenant_id == tenant_id,
                                                             DeviceInbox.sale_id == sale.id, DeviceInbox.entry_type == "sale"))
    if device_id is None:
        return None
    revoked = s.scalar(select(Device.revoked_at).where(Device.tenant_id == tenant_id, Device.id == device_id))
    return None if revoked is not None else sale.register.name


def require_refund_here(s: Session, tenant_id: str, sale: Sale) -> None:
    till = refund_till(s, tenant_id, sale)
    if till is not None:
        raise RefundAtItsTill(f"this sale is refunded at the till that made it ({till}); if that till is gone, "
                              "revoke its device in office first")


def refund_plan(s: Session, tenant_id: str, sale: Sale, lines: list[RefundLineRequest]) -> list[tuple]:
    """Validate a refund request and price it, WITHOUT changing anything.
    Returns ``(sale_line, request, refunded_before, gross, vat)`` per line, in
    line order. Cash and card refunds use the same plan; a card refund asks the
    terminal for exactly its total before anything is written."""
    seen = set()
    for ln in lines:
        if ln.line_no in seen:
            raise InvalidRefund(f"line {ln.line_no} listed twice")
        seen.add(ln.line_no)
    by_no = {ln.line_no: ln for ln in sale.lines}
    allocations = refund_state(s, tenant_id, sale.id)
    modes = refund_stock_modes(s, tenant_id, sale) if any(r.disposition != "none" for r in lines) else {}
    plan = []
    for req in sorted(lines, key=lambda x: x.line_no):
        sl = by_no.get(req.line_no)
        if sl is None:
            raise InvalidRefund(f"sale has no line {req.line_no}")
        alloc = allocations.get(sl.id)
        if alloc is None:
            raise LedgerMismatch(f"no refund allocation for sale line {sl.id}")
        _check_disposition(req, modes.get(req.line_no))
        seen_qty = alloc.refunded_quantity
        remaining = alloc.original_quantity - seen_qty
        if req.quantity > remaining:
            raise OverRefund(
                f"line {req.line_no}: requested {req.quantity}, refundable {remaining}"
            )
        # Cumulative pro-rata allocation from the immutable original line:
        # VAT refunded after k of n units = half_up(line_vat * k / n). Each
        # refund takes (target after) − (already refunded). Monotonic, exact at
        # 100 %, and never front- or back-loads VAT onto one refund.
        # Gross the same way as VAT: a discounted line refunds what was really paid
        # (without a discount this is exactly unit × qty, as before).
        gross = allocate_half_up(sl.gross_cents, seen_qty + req.quantity, sl.quantity) - alloc.refunded_gross_cents
        vat = allocate_half_up(sl.vat_cents, seen_qty + req.quantity,
                               sl.quantity) - alloc.refunded_vat_cents
        if not 0 <= vat <= gross:
            raise LedgerMismatch(
                f"line {req.line_no}: refund VAT {vat} outside [0, {gross}]"
            )
        plan.append((sl, req, seen_qty, gross, vat))
    return plan


def _credit_invoice(s: Session, tenant_id: str, sale: Sale, cents: int) -> None:
    """Credit ``cents`` of the transfer sale's invoice (row-locked; a concurrent bank import of the
    same invoice waits). Only what is still open can be credited: a paid part is money the customer
    must get back, which is not done here."""
    from . import payments
    from .models import CustomerInvoice

    invs = list(s.scalars(select(CustomerInvoice).where(CustomerInvoice.tenant_id == tenant_id,
                                                        CustomerInvoice.sale_id == sale.id)
                          .with_for_update().execution_options(populate_existing=True)))
    if len(invs) != 1:
        raise LedgerMismatch(f"transfer sale {sale.id} has {len(invs)} invoices")
    inv = invs[0]
    if cents > payments.invoice_open(inv):
        raise InvoiceAlreadyPaid(
            f"invoice {inv.invoice_no}: {payments.invoice_open(inv)} cents still open, refund needs {cents}; "
            "a paid invoice is refunded to the customer's bank account (later slice)")
    inv.credited_cents += cents
    inv.status = payments.invoice_status(inv)


# #48 owner rule: the cashier requests, a manager approves above a configurable limit.
FREE_REFUND_ROLE = "cashier_limit"      # approver_role of a refund made within the limit
FREE_REFUND_METHODS = ("cash", "transfer")   # a card refund always needs a manager


FREE_REFUND_WINDOW = timedelta(hours=24)


def refund_free_limits(s: Session, tenant_id: str, *, locked: bool = False) -> tuple[int, int]:
    """(per sale, per staff member in any rolling 24 h). Manager-less refunds need both > 0.

    locked=True (inside a refund): read the committed row afresh (not the session's cached
    object) and hold it FOR SHARE, so an owner lowering the limit either commits first and is
    seen here, or waits until this refund has committed."""
    from .models import PosSettings

    if locked:
        row = s.scalar(select(PosSettings).where(PosSettings.tenant_id == tenant_id)
                       .with_for_update(read=True).execution_options(populate_existing=True))
    else:
        row = s.get(PosSettings, tenant_id)
    if row is None:
        return 0, 0
    return row.refund_free_cents or 0, row.refund_free_staff_cents_24h or 0


def refund_free_cents(s: Session, tenant_id: str) -> int:
    """The per-sale limit if manager-less refunds are on at all (both limits set), else 0."""
    per_sale, per_staff = refund_free_limits(s, tenant_id)
    return per_sale if per_sale > 0 and per_staff > 0 else 0


def free_refunded_cents(s: Session, tenant_id: str, sale_id: str) -> int:
    """What was already refunded on this sale without a manager (committed rows)."""
    return s.scalar(select(func.coalesce(func.sum(Refund.total_cents), 0)).where(
        Refund.tenant_id == tenant_id, Refund.original_sale_id == sale_id,
        Refund.approver_role == FREE_REFUND_ROLE)) or 0


def free_refunded_by_staff(s: Session, tenant_id: str, staff_id: str, now: datetime) -> int:
    """What this staff member refunded without a manager in the last 24 h (any sale, till, shift)."""
    return s.scalar(select(func.coalesce(func.sum(Refund.total_cents), 0)).where(
        Refund.tenant_id == tenant_id, Refund.approved_by == staff_id,
        Refund.approver_role == FREE_REFUND_ROLE, Refund.created_at > now - FREE_REFUND_WINDOW)) or 0


def free_refund_left(s: Session, tenant_id: str, sale_id: str, staff_id: str | None, now: datetime) -> int:
    """What this person may still refund alone on this sale right now (for the till's PIN prompt)."""
    per_sale, per_staff = refund_free_limits(s, tenant_id)
    if per_sale <= 0 or per_staff <= 0 or not staff_id:
        return 0
    return max(0, min(per_sale - free_refunded_cents(s, tenant_id, sale_id),
                      per_staff - free_refunded_by_staff(s, tenant_id, staff_id, now)))


def check_free_refund(s: Session, refund: Refund) -> None:
    """Inside the refund's transaction, both limits hold with this refund included:
    - per sale: two refunds of one sale cannot commit concurrently (the per-sale refund
      state is a compare-and-swap);
    - per staff member in any rolling 24 h: the staff row is locked (FOR UPDATE), so two
      tills of the same person are serialised here and the second one sees the first.
    A new shift does not reset either sum."""
    from .models import Staff

    # lock order: settings (FOR SHARE) -> staff row (FOR UPDATE); nothing else takes them reversed
    per_sale, per_staff = refund_free_limits(s, refund.tenant_id, locked=True)
    if refund.payment_method not in FREE_REFUND_METHODS or per_sale <= 0 or per_staff <= 0:
        raise ApprovalRequired("this refund needs a manager's approval")
    staff = s.execute(select(Staff.id).where(Staff.id == refund.approved_by, Staff.tenant_id == refund.tenant_id)
                      .with_for_update()).first()
    if staff is None:   # fail closed: no person to hold the budget against
        raise ApprovalRequired("this refund needs a manager's approval")
    s.flush()
    if free_refunded_cents(s, refund.tenant_id, refund.original_sale_id) > per_sale:    # includes this one
        raise ApprovalRequired(f"refunds above {per_sale} cents per sale need a manager's approval")
    if free_refunded_by_staff(s, refund.tenant_id, refund.approved_by, refund.created_at) > per_staff:
        raise ApprovalRequired(f"more than {per_staff} cents in 24 h without a manager needs an approval")


REFUND_SUFFIX = re.compile(r"/T([1-9][0-9]{0,3})", re.IGNORECASE)


def sale_number(text: str) -> str:
    """What to look a sale up by: the number on a refund's paper names its sale too."""
    text = text.strip()
    m = REFUND_SUFFIX.search(text)
    return text[:m.start()] if m and m.end() == len(text) else text


def _next_refund_label(s: Session, tenant_id: str, sale: Sale) -> str | None:
    """``K1-000123/T1``: the sale's label and which refund of it this is. No counter of its own, so a lost
    database cannot start it again. The caller holds the sale's refund lock. A label kept from a till may
    be higher than the number of refunds here (an earlier one still waits), hence the highest one."""
    if not sale.receipt_label:
        return None
    last = 0
    for label in s.scalars(select(Refund.refund_label).where(
            Refund.tenant_id == tenant_id, Refund.original_sale_id == sale.id, Refund.refund_label.is_not(None))):
        m = REFUND_SUFFIX.search(label)
        last = max(last, int(m.group(1)) if m else 0)
    return f"{sale.receipt_label}/T{last + 1}"


def lock_refunds(s: Session, tenant_id: str, sale_id: str) -> None:
    """One refund of a sale at a time, until this transaction ends."""
    s.execute(select(SaleRefundState.sale_id).where(
        SaleRefundState.sale_id == sale_id, SaleRefundState.tenant_id == tenant_id).with_for_update())


def create_cash_refund(s: Session, **kw) -> tuple[Refund, bool]:
    """All-or-nothing wrapper: any domain error rolls back every counter
    already moved in this transaction (e.g. line 1 claimed, line 2 invalid)."""
    try:
        return _create_cash_refund(s, **kw)
    except DomainError:
        s.rollback()
        raise


def _create_cash_refund(
    s: Session,
    *,
    tenant_id: str,
    register_id: int,
    cashier_id: str,
    role: str,
    sale_id: str,
    idempotency_key: str,
    lines: list[RefundLineRequest],
    reason: str,
    settings: Settings,
    now: datetime,
    approved_by: str | None = None,
    actor_device_id: str | None = None,
    actor_session_id: str | None = None,
    before_commit=None,
    method: str = "cash",
    card_cents: int | None = None,
    occurred_at: datetime | None = None,
    printed_label: str | None = None,
    closed_shift_id: int | None = None,
) -> tuple[Refund, bool]:
    """Simulated cash refund against an existing sale. Returns ``(refund, replayed)``.

    Guarantees:
    - never refunds more units than were sold (per line, under concurrency);
    - the original sale, its lines and its outbox event are never modified;
    - the last unit of a line refunds exactly the remaining VAT, so a fully
      refunded line nets to zero VAT with no rounding drift;
    - cash is paid out of an *open* drawer that holds enough expected cash.

    ``method="card"`` / ``"mixed"`` are used ONLY by ``card_refunds`` and ``sync`` after the
    terminal approved the card part (``card_cents``): same lines, VAT and
    counters. A card refund moves no cash (it is still booked on this register's
    open drawer session); a mixed refund pays the rest (total − card_cents) in
    cash from the drawer, with the cumulative cash rounding.

    ``occurred_at``: when a till's offline refund was really made (see
    ``create_cash_sale``). VAT always follows the original sale.

    ``printed_label``: the number that till already printed; kept as it is.

    ``closed_shift_id``: record it in this closed shift (see ``add_to_closed_shift``).
    """
    if role not in REFUND_ROLES and not (role == FREE_REFUND_ROLE and method in FREE_REFUND_METHODS):
        raise Forbidden("refunds require the manager or owner role")

    req_hash = _refund_request_hash(sale_id, register_id, lines, reason)
    existing = _find_refund_by_key(s, tenant_id, idempotency_key)
    if existing is not None:
        return _refund_replay_or_conflict(existing, req_hash)

    sale = get_sale(s, tenant_id, sale_id)  # 404 across tenants
    if method not in REFUND_METHODS:
        raise InvalidRefund("refund method must be cash, card, mixed or transfer")
    if sale.payment_method != method:
        raise InvalidRefund("only cash sales can be refunded in cash; card and mixed sales go back to the card "
                            "first; transfer sales are refunded by crediting their invoice")
    # Serialize refunds of ONE sale: on PostgreSQL concurrent refunds would
    # otherwise lose the compare-and-swap below (false "over_refund") or
    # deadlock on line rows taken in different orders. Everything read after
    # this lock is fresh (READ COMMITTED + populate_existing). SQLite already
    # serializes writers, FOR UPDATE is a no-op there.
    lock_refunds(s, tenant_id, sale.id)
    existing = _find_refund_by_key(s, tenant_id, idempotency_key)
    if existing is not None:  # a concurrent same-key request committed first
        return _refund_replay_or_conflict(existing, req_hash)
    from . import offline
    offline.guard(s, settings, tenant_id, now, staff_id=cashier_id, permission="refund.request")
    register = get_register(s, tenant_id, register_id)
    drawer = (get_open_drawer(s, tenant_id, register_id) if closed_shift_id is None
              else get_drawer(s, tenant_id, closed_shift_id))
    if drawer is None:
        raise NoOpenDrawer("open this register's cash drawer before refunding")

    refund_id = str(uuid.uuid4())
    refund_lines: list[RefundLine] = []
    for i, (sl, req, seen_qty, gross, vat) in enumerate(refund_plan(s, tenant_id, sale, lines), start=1):
        # Compare-and-swap on the counter: fails if anyone refunded this line
        # since we read it (stale read / concurrent refund). Never over-refunds.
        res = s.execute(
            update(RefundAllocation)
            .where(
                RefundAllocation.sale_line_id == sl.id,
                RefundAllocation.tenant_id == tenant_id,
                RefundAllocation.refunded_quantity == seen_qty,
                RefundAllocation.refunded_quantity + req.quantity
                <= RefundAllocation.original_quantity,
            )
            .values(
                refunded_quantity=RefundAllocation.refunded_quantity + req.quantity,
                refunded_gross_cents=RefundAllocation.refunded_gross_cents + gross,
                refunded_vat_cents=RefundAllocation.refunded_vat_cents + vat,
            )
            .execution_options(synchronize_session=False)
        )
        if res.rowcount != 1:
            s.rollback()
            raise OverRefund(
                f"line {req.line_no} was refunded concurrently; reload and retry"
            )
        refund_lines.append(RefundLine(
            refund_id=refund_id,
            tenant_id=tenant_id,
            line_no=i,
            sale_line_id=sl.id,
            sku=sl.sku,
            name=sl.name,
            unit_price_cents=sl.unit_price_cents,
            quantity=req.quantity,
            gross_cents=gross,
            vat_rate_bp=sl.vat_rate_bp,
            vat_cents=vat,
            net_cents=gross - vat,
            disposition=req.disposition,
            waste_reason=(req.waste_reason or "").strip()[:200] or None,
        ))

    total = sum(x.gross_cents for x in refund_lines)
    vat_total = sum(x.vat_cents for x in refund_lines)

    # Cumulative cash rounding per sale (compare-and-swap on the sale row):
    # cash paid = round(Σ gross refunded after) − Σ cash already paid out.
    # After a full refund Σ cash paid == sale.cash_due for ANY split/order.
    state = s.scalar(select(SaleRefundState).where(
        SaleRefundState.sale_id == sale.id, SaleRefundState.tenant_id == tenant_id)
        .execution_options(populate_existing=True))
    if state is None:
        raise LedgerMismatch(f"no refund state for sale {sale.id}")
    gross_before, cash_before = state.refunded_gross_cents, state.refunded_cash_cents
    if method == "transfer":                 # #48: a credit note on the sale's unpaid invoice, no money moves
        _credit_invoice(s, tenant_id, sale, total)
        card_part, cash_paid = 0, 0
    else:
        card_part = {"cash": 0, "card": total}.get(method, card_cents)
        if card_part is None or not 0 <= card_part <= total:
            raise LedgerMismatch(f"card part {card_part} outside [0, {total}]")
        cash_paid = refund_cash_due(s, tenant_id, sale, total - card_part, settings)
    cash_after = cash_before + cash_paid
    if cash_paid < 0:
        raise LedgerMismatch("negative cumulative cash refund")
    res = s.execute(
        update(SaleRefundState)
        .where(
            SaleRefundState.sale_id == sale.id,
            SaleRefundState.tenant_id == tenant_id,
            SaleRefundState.refunded_gross_cents == gross_before,
            SaleRefundState.refunded_cash_cents == cash_before,
        )
        .values(refunded_gross_cents=gross_before + total, refunded_cash_cents=cash_after)
        .execution_options(synchronize_session=False)
    )
    if res.rowcount != 1:
        s.rollback()
        raise OverRefund("sale was refunded concurrently; reload and retry")

    # Pay out of the drawer only if it is still open and holds enough cash.
    # A card refund moves no cash: it only needs the drawer session still open.
    paid_in_cash = (dict(cash_refunds_cents=DrawerSession.cash_refunds_cents + cash_paid,
                         refund_count=DrawerSession.refund_count + 1) if method in CASH_REFUND_METHODS
                    else dict(status=DrawerSession.status))
    if closed_shift_id is not None:
        add_to_closed_shift(s, tenant_id, drawer.id, now, cash_refunds_cents=cash_paid,
                            refund_count=1 if method in CASH_REFUND_METHODS else 0)
    elif s.execute(
        update(DrawerSession)
        .where(
            DrawerSession.id == drawer.id,
            DrawerSession.tenant_id == tenant_id,
            DrawerSession.status == "open",
            _expected_cash_expr() >= cash_paid,
        )
        .values(**paid_in_cash)
        .execution_options(synchronize_session=False)
    ).rowcount != 1:
        s.rollback()
        current = get_drawer(s, tenant_id, drawer.id)
        if current.status != "open":
            raise NoOpenDrawer("the cash drawer was closed; refund not recorded")
        raise InsufficientDrawerCash("not enough cash in this drawer for the refund")

    refund_no = next_number(s, tenant_id, "refund", Refund, Refund.refund_no)
    refund = Refund(
        id=refund_id,
        tenant_id=tenant_id,
        refund_no=refund_no,
        refund_label=printed_label or _next_refund_label(s, tenant_id, sale),
        original_sale_id=sale.id,
        register_id=register_id,
        drawer_session_id=drawer.id,
        cashier_id=cashier_id,
        approved_by=approved_by or cashier_id,
        approver_role=role,
        device_id=actor_device_id,
        session_id=actor_session_id,
        reason=reason,
        idempotency_key=idempotency_key,
        request_hash=req_hash,
        correlation_id=str(uuid.uuid4()),
        created_at=occurred_at or now,
        business_date=business_date_for(occurred_at or now, settings),
        payment_method=method,
        total_cents=total,
        vat_cents=vat_total,
        net_cents=total - vat_total,
        cash_rounding_cents=cash_paid - (total - card_part) if method in CASH_REFUND_METHODS else 0,
        card_refund_cents=card_part,
        cash_paid_cents=cash_paid,
    )
    s.add(refund)
    s.add_all(refund_lines)
    _refund_completed_event(s, refund, refund_lines, sale)
    from . import card_refunds, journal

    if before_commit is not None:  # e.g. consume the step-up approval atomically
        before_commit(s, refund)  # a DomainError rolls back (create_cash_refund)
    try:
        s.flush()  # a concurrent same-key refund fails HERE (handled below), before the journal
        original_numbers = {ln.id: ln.line_no for ln in sale.lines}
        journal.record(s, settings, tenant_id=tenant_id, register_id=register_id, entry_type="refund",
                       entity_id=refund.id, summary=journal.refund_summary(refund, refund_lines), now=now,
                       payload={"original_sale_id": sale.id,
                                # O3: lets the central server find ITS copy of the sale
                                "original_entry_id": journal.entry_id_for(s, tenant_id, settings, sale.id),
                                "register_code": register.code, "cashier_id": cashier_id,
                                "approved_by": approved_by or cashier_id, "role": role, "reason": reason,
                                "local_time": now.isoformat(),
                                # Explicit per-line physical treatment, including "none".
                                # Old receivers reject the four-field row rather than silently posting money-only.
                                "sale_lines": [[original_numbers[ln.sale_line_id], ln.quantity,
                                                ln.disposition, ln.waste_reason] for ln in refund_lines],
                                "lines": [[ln.sku, ln.quantity, ln.gross_cents] for ln in refund_lines],
                                **({"card": card_refunds.for_entry(s, refund)} if method in ("card", "mixed") else {}),
                                "expect": {"total_cents": total, "cash_paid_cents": cash_paid,
                                           "refund_label": refund.refund_label}})
        s.commit()
    except IntegrityError:
        s.rollback()
        existing = _find_refund_by_key(s, tenant_id, idempotency_key)
        if existing is not None:
            return _refund_replay_or_conflict(existing, req_hash)
        raise Conflict("concurrent refund conflict; retry with the same Idempotency-Key")
    s.refresh(refund)
    return refund, False


def _refund_completed_event(s: Session, refund: Refund, lines: list[RefundLine], sale: Sale) -> OutboxEvent:
    payload = {
        "refund_id": refund.id,
        "refund_no": refund.refund_no,
        "original_sale_id": sale.id,
        "original_receipt_no": sale.receipt_no,
        "original_correlation_id": sale.correlation_id,
        "register_id": refund.register_id,
        "drawer_session_id": refund.drawer_session_id,
        "business_date": refund.business_date.isoformat(),
        "payment_method": refund.payment_method,
        "simulated": True,
        "total_cents": refund.total_cents,
        "vat_cents": refund.vat_cents,
        "net_cents": refund.net_cents,
        "cash_paid_cents": refund.cash_paid_cents,
        "cash_rounding_cents": refund.cash_rounding_cents,
        "approver_role": refund.approver_role,
        "lines": [
            {"sku": ln.sku, "quantity": ln.quantity, "gross_cents": ln.gross_cents,
             "vat_rate_bp": ln.vat_rate_bp, "vat_cents": ln.vat_cents}
            for ln in lines
        ],
    }
    return events.emit(s, tenant_id=refund.tenant_id, type="pos.refund.completed", version=1, payload=payload,
                       aggregate_type="refund", aggregate_id=refund.id, aggregate_version=1, now=refund.created_at,
                       correlation_id=refund.correlation_id, causation_id=None,
                       location_id=sale.register.location.id)


def get_refund(s: Session, tenant_id: str, refund_id: str) -> Refund:
    r = s.scalar(select(Refund).where(Refund.id == refund_id, Refund.tenant_id == tenant_id))
    if r is None:
        raise NotFound("refund not found")
    return r


def list_refunds(s: Session, tenant_id: str, *, sale_id: str | None = None,
                 business_date: date | None = None) -> list[Refund]:
    q = select(Refund).where(Refund.tenant_id == tenant_id)
    if sale_id is not None:
        q = q.where(Refund.original_sale_id == sale_id)
    if business_date is not None:
        q = q.where(Refund.business_date == business_date)
    return list(s.scalars(q.order_by(Refund.refund_no)))


# ------------------------------------------------------------------------- reports


def daily_summary(s: Session, tenant_id: str, business_date: date) -> dict:
    sales = list_sales(s, tenant_id, business_date)
    by_rate: dict[int, dict[str, int]] = {}
    by_register: dict[int, dict[str, int]] = {}
    for sale in sales:
        r = by_register.setdefault(sale.register_id, {"sale_count": 0, "total_cents": 0,
                                                      "cash_collected_cents": 0})
        r["sale_count"] += 1
        r["total_cents"] += sale.total_cents
        r["cash_collected_cents"] += sale.cash_due_cents if sale.payment_method in ("cash", "mixed") else 0
        for ln in sale.lines:
            b = by_rate.setdefault(ln.vat_rate_bp, {"gross_cents": 0, "vat_cents": 0, "net_cents": 0})
            b["gross_cents"] += ln.gross_cents
            b["vat_cents"] += ln.vat_cents
            b["net_cents"] += ln.net_cents

    refunds = list_refunds(s, tenant_id, business_date=business_date)
    refund_by_rate: dict[int, dict[str, int]] = {}
    for rf in refunds:
        r = by_register.setdefault(rf.register_id, {"sale_count": 0, "total_cents": 0,
                                                    "cash_collected_cents": 0})
        r["refund_count"] = r.get("refund_count", 0) + 1
        r["cash_refunded_cents"] = r.get("cash_refunded_cents", 0) + rf.cash_paid_cents
        for ln in rf.lines:
            b = refund_by_rate.setdefault(ln.vat_rate_bp,
                                          {"gross_cents": 0, "vat_cents": 0, "net_cents": 0})
            b["gross_cents"] += ln.gross_cents
            b["vat_cents"] += ln.vat_cents
            b["net_cents"] += ln.net_cents
    for r in by_register.values():
        r.setdefault("refund_count", 0)
        r.setdefault("cash_refunded_cents", 0)

    sales_total = sum(x.total_cents for x in sales)
    sales_vat = sum(x.vat_cents for x in sales)
    # cash_due of a bill sale (C3) is the cash part only, so this is cash in.
    cash_in = sum(x.cash_due_cents for x in sales if x.payment_method in ("cash", "mixed"))
    refund_total = sum(x.total_cents for x in refunds)
    refund_vat = sum(x.vat_cents for x in refunds)
    cash_out = sum(x.cash_paid_cents for x in refunds if x.payment_method in CASH_REFUND_METHODS)
    return {
        "refund_count": len(refunds),
        "refund_total_cents": refund_total,
        "refund_vat_cents": refund_vat,
        "refund_net_cents": refund_total - refund_vat,
        "refund_cash_rounding_cents": sum(x.cash_rounding_cents for x in refunds),
        "cash_refunded_cents": cash_out,
        "refund_vat_breakdown": [{"vat_rate_bp": r, **v} for r, v in sorted(refund_by_rate.items())],
        # Sales minus refunds recorded on this business day.
        "net_total_cents": sales_total - refund_total,
        "net_vat_cents": sales_vat - refund_vat,
        "net_cash_cents": cash_in - cash_out,
        "business_date": business_date.isoformat(),
        "sale_count": len(sales),
        "total_cents": sum(x.total_cents for x in sales),
        "net_cents": sum(x.net_cents for x in sales),
        "vat_cents": sum(x.vat_cents for x in sales),
        "cash_rounding_cents": sum(x.cash_rounding_cents for x in sales),
        "cash_collected_cents": cash_in,
        "first_receipt_no": sales[0].receipt_no if sales else None,
        "last_receipt_no": sales[-1].receipt_no if sales else None,
        "vat_breakdown": [{"vat_rate_bp": r, **v} for r, v in sorted(by_rate.items())],
        "by_register": [{"register_id": r, **v} for r, v in sorted(by_register.items())],
    }


# ------------------------------------------------------------------------- receipt


def goods_rows(lines, width: int) -> list[str]:
    """The goods of a receipt or of a bill shown before paying, each with its discount under it."""
    out = []
    for ln in lines:
        out.append((f"+ {ln.name}" if ln.extra_of else ln.name)[:width])
        qty = f"  {ln.quantity} x {format_eur(ln.unit_price_cents)}"
        off = ln.discount_cents or 0
        out.append(f"{qty}{format_eur(ln.gross_cents + off):>{width - len(qty)}}")
        if off:   # owner 07.12: the discount is shown, with its reason, under the line
            why = (f"  Komplekt {ln.combo_name}" if ln.combo_version_id else
                   f"  Soodustus {ln.discount_pct}% {ln.discount_name or DISCOUNT_LABELS.get(ln.discount_reason, '')}").rstrip()[:width - 12]
            out.append(f"{why}{format_eur(-off):>{width - len(why)}}")
    return out


def render_receipt_text(sale: Sale, tenant_name: str, settings: Settings, cashier_name: str | None = None) -> str:
    """``cashier_name``: the staff member's display name. The customer sees a
    name, never the internal staff ID (the ID stays on the sale for audit)."""
    local = sale.created_at.astimezone(ZoneInfo(settings.business_timezone))
    width = 40
    out = [
        tenant_name.center(width),
        "SIMULEERITUD TŠEKK / DEMO".center(width),
        "-" * width,
        f"Tšekk nr {sale.receipt_label or sale.receipt_no}",
        place_names.line_at(sale.register, sale.created_at, object_session(sale))[:width],
        f"Aeg {local:%d.%m.%Y %H:%M}",
        f"Kassiir {cashier_name or sale.cashier_id}"[:width],
        *(["KAASA"] if sale.away else []),
        "-" * width,
    ]
    out += goods_rows(sale.lines, width) + ["-" * width]

    def row(label: str, cents: int) -> str:
        return f"{label}{format_eur(cents):>{width - len(label)}}"

    out.append(row("KOKKU", sale.total_cents))
    out += _vat_rows(sale.lines, row)
    if sale.cash_rounding_cents:
        out.append(row("Ümardus", sale.cash_rounding_cents))
        out.append(row("Tasuda" if sale.payment_method == "cash" else "Tasuda sularahas", sale.cash_due_cents))
    # How it was paid. A bill has its tenders in ``payments``; a quick sale has none and is cash.
    # A declined or unanswered card is not money and never printed.
    paid: dict[str, int] = {}
    if sale.payment_method != "cash":
        for method, cents in object_session(sale).execute(
                select(Payment.method, func.sum(Payment.amount_cents)).where(
                    Payment.tenant_id == sale.tenant_id, Payment.sale_id == sale.id,
                    Payment.status.in_(("captured", "pending"))).group_by(Payment.method)):
            paid[method] = int(cents)
    if paid.get("card"):
        out.append(row("Kaart", paid["card"]))
    if paid.get("transfer"):
        out.append(row("Ülekanne (arvega)", paid["transfer"]))
    if sale.payment_method == "cash" or "cash" in paid:
        out.append(row("Sularaha", sale.tendered_cents))
        out.append(row("Tagasi", sale.change_cents))
    out.append("-" * width)
    out.append(f"ID {sale.id}")
    return "\n".join(out)


def _vat_rows(lines, row) -> list[str]:
    rates: dict[int, list[int]] = {}
    for ln in lines:
        r = rates.setdefault(ln.vat_rate_bp, [0, 0])
        r[0] += ln.net_cents
        r[1] += ln.vat_cents
    out = []
    for bp, (net, vat) in sorted(rates.items()):
        pct = f"{bp // 100}%" if bp % 100 == 0 else f"{bp / 100:.2f}%"
        out.append(row(f"KM {pct} (neto {format_eur(net)})", vat))
    return out


def render_refund_receipt_text(refund: Refund, tenant_name: str, settings: Settings) -> str:
    local = refund.created_at.astimezone(ZoneInfo(settings.business_timezone))
    width = 40

    def row(label: str, cents: int) -> str:
        return f"{label}{format_eur(cents):>{width - len(label)}}"

    out = [
        tenant_name.center(width),
        "TAGASTUS — SIMULEERITUD / DEMO".center(width),
        "-" * width,
        f"Tagastus nr {refund.refund_label or refund.refund_no}",
        f"Algne tšekk nr {refund.original_sale.receipt_label or refund.original_sale.receipt_no}",
        place_names.line_at(refund.register, refund.created_at, object_session(refund))[:width],
        f"Aeg {local:%d.%m.%Y %H:%M}",
        ("Kinnitus: kassapiir, ilma juhatajata" if refund.approver_role == FREE_REFUND_ROLE
         else f"Kinnitas {refund.approved_by} ({refund.approver_role})")[:width],
        f"Põhjus: {refund.reason}"[:width],
        "-" * width,
    ]
    for ln in refund.lines:
        out.append(ln.name[:width])
        qty = f"  -{ln.quantity} x {format_eur(ln.unit_price_cents)}"
        out.append(f"{qty}{format_eur(-ln.gross_cents):>{width - len(qty)}}")
    out.append("-" * width)
    out.append(row("TAGASTATUD KOKKU", refund.total_cents))
    out.extend(_vat_rows(refund.lines, row))
    if refund.cash_rounding_cents:
        out.append(row("Ümardus", refund.cash_rounding_cents))
    if refund.card_refund_cents:             # #48: money back to the card first
        out.append(row("Kaardile tagasi", refund.card_refund_cents))
    if refund.payment_method == "transfer":  # #48: credit note, the invoice is reduced, no money moves
        out.append(row("Arvelt maha (kreedit)", refund.total_cents))
    elif refund.payment_method != "card":
        out.append(row("Sularahas välja", refund.cash_paid_cents))
    out.append("-" * width)
    out.append(f"ID {refund.id}")
    return "\n".join(out)
