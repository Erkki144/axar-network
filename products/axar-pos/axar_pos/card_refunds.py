"""Card refunds: money back to the card through the terminal adapter (#48 slices 2-3).

A card sale goes back to the card in full. A mixed (cash + card) sale goes back
CARD FIRST, up to what is still unrefunded on the card; the rest is paid in cash
from this register's drawer (cumulative cash rounding), in the same refund. Once
the card part is used up, a mixed refund is cash only and the terminal is not asked.

SIMULATED provider only (``terminals.recorded``); no real card processing.

    1. Plan + attempt (one transaction): the request is validated and priced with
       the SAME plan as a cash refund (lines, VAT, counters), the step-up approval
       is consumed and a ``CardRefundAttempt`` is committed as ``sending``. At most
       one open attempt per sale (database index), so two managers can never send
       the same units back twice.
    2. Terminal (no database transaction held): ``terminals.flow.refund`` with the
       attempt id as the provider's idempotency key.
    3. Outcome:
       - approved -> the ``Refund`` is written exactly like a cash refund but with
         ``payment_method="card"`` and no cash leaving the drawer; the attempt is
         marked ``done`` in the same transaction;
       - declined / never sent -> nothing is refunded and nothing is written but
         the attempt's final state (422 ``card_refund_declined``);
       - no answer -> ``unknown`` (409 ``card_refund_unknown``): the SAME request
         with the SAME Idempotency-Key asks the provider again under the same
         attempt id, which refunds at most once.
    An approval the POS could not record (e.g. the drawer was closed meanwhile)
    stays ``approved``; the same request again records it (409
    ``card_refund_unrecorded`` until then).

A refund that a till already sent to the card (``for_entry``) is recorded at the centre
by ``sync`` with the till's own attempt (``till_attempt``); no terminal is asked there.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import services
from .config import Settings
from .models import CardRefundAttempt, DrawerSession, Payment, Refund, Sale, SaleRefundState
from .services import Conflict, DomainError, IdempotencyConflict, InvalidRefund, NoOpenDrawer

DISPATCH_LEASE = timedelta(minutes=2)   # how long a request owns a "sending" attempt


class CardRefundDeclined(DomainError):
    status_code = 422
    code = "card_refund_declined"


class CardRefundUnknown(Conflict):
    code = "card_refund_unknown"


class CardRefundInProgress(Conflict):
    code = "card_refund_in_progress"


class CardRefundUnrecorded(Conflict):
    code = "card_refund_unrecorded"


def attempt_by_key(s: Session, tenant_id: str, key: str) -> CardRefundAttempt | None:
    return s.scalar(select(CardRefundAttempt).where(CardRefundAttempt.tenant_id == tenant_id,
                                                    CardRefundAttempt.idempotency_key == key)
                    .execution_options(populate_existing=True))


def create_card_refund(s: Session, **kw) -> tuple[Refund, bool]:
    try:
        return _create_card_refund(s, **kw)
    except DomainError:
        s.rollback()
        raise


def _create_card_refund(
    s: Session, *, tenant_id: str, register_id: int, cashier_id: str, role: str, sale_id: str,
    idempotency_key: str, lines: list[services.RefundLineRequest], reason: str, settings: Settings,
    now: datetime, simulate: str = "approved", approved_by: str | None = None,
    actor_device_id: str | None = None, actor_session_id: str | None = None, before_commit=None,
) -> tuple[Refund, bool]:
    from .payments import SIMULATE_TO_SCRIPT, card_terminal, require_card_terminal
    from .terminals import RefundRequest, flow

    if role not in services.REFUND_ROLES:
        raise services.Forbidden("refunds require the manager or owner role")
    if simulate not in SIMULATE_TO_SCRIPT:
        raise InvalidRefund("simulate must be approved, declined, timeout or offline")
    req_hash = services._refund_request_hash(sale_id, register_id, lines, reason)
    done = services._find_refund_by_key(s, tenant_id, idempotency_key)
    if done is not None:
        return services._refund_replay_or_conflict(done, req_hash)
    if attempt_by_key(s, tenant_id, idempotency_key) is None:   # one already sent out must still get its answer
        require_card_terminal(settings)

    att, fresh = _attempt(s, tenant_id, register_id, cashier_id, role, approved_by, sale_id, idempotency_key,
                          req_hash, lines, settings, now, before_commit)
    if att is None:                  # mixed sale, card part already used up: a plain cash refund
        return services.create_cash_refund(
            s, tenant_id=tenant_id, register_id=register_id, cashier_id=cashier_id, role=role, sale_id=sale_id,
            idempotency_key=idempotency_key, lines=lines, reason=reason, settings=settings, now=now,
            approved_by=approved_by, actor_device_id=actor_device_id, actor_session_id=actor_session_id,
            before_commit=before_commit, method="mixed", card_cents=0)
    if att.status != "approved":
        prev = att.status
        s.commit()                   # never hold the database while the terminal works
        outcome = flow.refund(card_terminal(s, tenant_id, simulate),
                              RefundRequest(refund_id=att.id, original_attempt_id=att.payment_id,
                                            amount_cents=att.amount_cents))
        status = {"refunded": "approved", "declined": "declined"}.get(outcome.pos_status, "unknown")
        if outcome.pos_status == "not_sent" and fresh:
            status = "declined"      # provably never reached the provider: nothing was refunded
        ref = (outcome.result.provider_ref or "")[:64] or None if outcome.result is not None else None
        res = s.execute(update(CardRefundAttempt)
                        .where(CardRefundAttempt.id == att.id, CardRefundAttempt.status == prev)
                        .values(status=status, updated_at=now, provider_ref=ref,
                                detail=(outcome.detail or None) and outcome.detail[:300])
                        .execution_options(synchronize_session=False))
        s.commit()
        if res.rowcount != 1:        # another request resolved it meanwhile: use its answer
            att = attempt_by_key(s, tenant_id, idempotency_key)
            status = att.status
            if status == "done":
                return services._refund_replay_or_conflict(
                    services._find_refund_by_key(s, tenant_id, idempotency_key), req_hash)
        if status == "declined":
            raise CardRefundDeclined("the terminal declined the refund; nothing was refunded")
        if status != "approved":
            raise CardRefundUnknown("no answer from the card terminal; retry with the same Idempotency-Key "
                                    "(the same refund is never sent back twice)")
    return _record(s, tenant_id, att, lines, reason, settings, now, actor_device_id, actor_session_id)


def _attempt(s: Session, tenant_id: str, register_id: int, cashier_id: str, role: str, approved_by: str | None,
             sale_id: str, key: str, req_hash: str, lines, settings: Settings, now: datetime,
             before_commit) -> tuple[CardRefundAttempt | None, bool]:
    """The existing attempt for this key (retry), or a new one committed as
    ``sending`` (returns ``fresh=True``). ``None``: a mixed sale whose card part
    is already refunded, nothing goes to the terminal."""
    att = attempt_by_key(s, tenant_id, key)
    if att is None:
        sale = services.get_sale(s, tenant_id, sale_id)      # 404 across tenants
        if sale.payment_method not in ("card", "mixed"):
            raise InvalidRefund("only card and mixed sales are refunded to the card; transfer refunds "
                                "are a later slice")
        s.execute(select(SaleRefundState.sale_id).where(
            SaleRefundState.sale_id == sale.id, SaleRefundState.tenant_id == tenant_id).with_for_update())
        att = attempt_by_key(s, tenant_id, key)
    if att is not None:
        if att.request_hash != req_hash:
            raise IdempotencyConflict("Idempotency-Key was already used for a different refund request")
        if att.status == "declined":
            raise CardRefundDeclined("the terminal declined this refund; start a new refund")
        if att.status == "sending" and now - _aware(att.updated_at, now) < DISPATCH_LEASE:
            raise CardRefundInProgress("this refund is being sent to the terminal; retry in a moment")
        return att, False

    from . import offline
    offline.guard(s, settings, tenant_id, now, staff_id=cashier_id, permission="refund.request")
    services.get_register(s, tenant_id, register_id)
    if services.get_open_drawer(s, tenant_id, register_id) is None:
        raise NoOpenDrawer("open this register's cash drawer before refunding")
    tenders = s.scalars(select(Payment).where(Payment.tenant_id == tenant_id, Payment.sale_id == sale.id,
                                              Payment.status.in_(("captured", "pending")))).all()
    if any(p.method not in ("cash", "card") for p in tenders):
        raise InvalidRefund("a sale paid partly by bank transfer cannot be refunded yet (later slice)")
    cards = [p for p in tenders if p.method == "card"]
    if len(cards) != 1:
        raise InvalidRefund("a sale paid with several card payments cannot be refunded to the card yet")
    total = sum(gross for *_, gross, _vat in services.refund_plan(s, tenant_id, sale, lines))
    if total <= 0:
        raise InvalidRefund("nothing to refund")
    # Card first, up to what is still unrefunded on the card; the rest in cash.
    amount = min(total, cards[0].amount_cents - services.card_refunded_cents(s, tenant_id, sale.id))
    cash_paid = services.refund_cash_due(s, tenant_id, sale, total - amount, settings)
    drawer = services.get_open_drawer(s, tenant_id, register_id)
    if cash_paid and s.scalar(select(services._expected_cash_expr()).where(DrawerSession.id == drawer.id)) < cash_paid:
        raise services.InsufficientDrawerCash("not enough cash in this drawer for the cash part of the refund")
    if amount <= 0:
        if sale.payment_method == "card":
            raise services.LedgerMismatch("card sale with nothing left on the card")
        return None, False
    att = CardRefundAttempt(id=str(uuid.uuid4()), tenant_id=tenant_id, sale_id=sale.id, payment_id=cards[0].id,
                            register_id=register_id, idempotency_key=key, request_hash=req_hash,
                            amount_cents=amount, status="sending", cashier_id=cashier_id,
                            approved_by=approved_by or cashier_id, approver_role=role, created_at=now,
                            updated_at=now)
    s.add(att)
    if before_commit is not None:    # e.g. consume the step-up approval with the attempt
        before_commit(s, None)
    try:
        s.flush()
    except IntegrityError:
        s.rollback()
        again = attempt_by_key(s, tenant_id, key)
        if again is not None:        # the same request raced us: treat as its retry
            return _attempt(s, tenant_id, register_id, cashier_id, role, approved_by, sale_id, key, req_hash,
                            lines, settings, now, None)
        raise CardRefundInProgress("another card refund of this sale is in progress; finish it first") from None
    return att, True


def _record(s: Session, tenant_id: str, att: CardRefundAttempt, lines, reason: str, settings: Settings,
            now: datetime, device_id: str | None, session_id: str | None) -> tuple[Refund, bool]:
    """The terminal approved: book the refund (same counters and VAT as a cash
    refund, no cash) and close the attempt in ONE transaction."""
    def close_attempt(sess: Session, refund: Refund) -> None:
        if refund.card_refund_cents != att.amount_cents:
            raise services.LedgerMismatch(
                f"card refunded {att.amount_cents}, refund books {refund.card_refund_cents} to the card")
        res = sess.execute(update(CardRefundAttempt)
                           .where(CardRefundAttempt.id == att.id, CardRefundAttempt.status == "approved")
                           .values(status="done", refund_id=refund.id, updated_at=now)
                           .execution_options(synchronize_session=False))
        if res.rowcount != 1:
            raise Conflict("card refund attempt changed meanwhile; retry with the same Idempotency-Key")

    method = services.get_sale(s, tenant_id, att.sale_id).payment_method
    try:
        refund, replayed = services.create_cash_refund(
            s, tenant_id=tenant_id, register_id=att.register_id, cashier_id=att.cashier_id,
            role=att.approver_role, sale_id=att.sale_id, idempotency_key=att.idempotency_key, lines=lines,
            reason=reason, settings=settings, now=now, approved_by=att.approved_by, actor_device_id=device_id,
            actor_session_id=session_id, before_commit=close_attempt, method=method, card_cents=att.amount_cents)
    except DomainError as e:
        raise CardRefundUnrecorded(
            f"the terminal refunded {att.amount_cents / 100:.2f} € to the card but it could not be recorded "
            f"({e.code}: {e}); fix it and retry with the same Idempotency-Key") from None
    return refund, replayed


# ------------------------------------------------------- a refund made on a till


def for_entry(s: Session, refund: Refund) -> dict:
    """What the refund's journal entry says about the card: the charge it went back to and the terminal's
    answer. ``amount_cents`` 0 = the card part of a mixed sale was already used up; no terminal was asked."""
    if not refund.card_refund_cents:
        return {"amount_cents": 0}
    att = s.scalar(select(CardRefundAttempt).where(CardRefundAttempt.tenant_id == refund.tenant_id,
                                                   CardRefundAttempt.refund_id == refund.id))
    if att is None:
        raise services.LedgerMismatch("card refund without its terminal attempt")
    return {"amount_cents": att.amount_cents, "attempt_id": att.id, "payment_id": att.payment_id,
            "provider_ref": att.provider_ref}


def till_card_part(s: Session, tenant_id: str, sale: Sale, total: int) -> tuple[str | None, int]:
    """CENTRAL: (the sale's one card charge, what a refund of ``total`` sends back to it): card first, up to
    what is still unrefunded on the card - the rule the till itself refunds by."""
    tenders = s.scalars(select(Payment).where(Payment.tenant_id == tenant_id, Payment.sale_id == sale.id,
                                              Payment.status.in_(("captured", "pending")))).all()
    cards = [p for p in tenders if p.method == "card"]
    if len(cards) != 1 or any(p.method not in ("cash", "card") for p in tenders):
        raise InvalidRefund("the sale does not have exactly one card payment")
    left = cards[0].amount_cents - services.card_refunded_cents(s, tenant_id, sale.id)
    return cards[0].id, max(0, min(total, left))


def open_attempt(s: Session, tenant_id: str, sale_id: str) -> bool:
    return s.scalar(select(CardRefundAttempt.id).where(
        CardRefundAttempt.tenant_id == tenant_id, CardRefundAttempt.sale_id == sale_id,
        CardRefundAttempt.status.in_(("sending", "unknown", "approved"))).limit(1)) is not None


def till_attempt(s: Session, refund: Refund, *, attempt_id: str, payment_id: str, provider_ref: str | None,
                 now: datetime) -> None:
    """CENTRAL (only ``sync``): the till's finished attempt, written with its refund in one transaction."""
    s.flush()                        # the attempt points at the refund, which must be there first
    s.add(CardRefundAttempt(
        id=attempt_id, tenant_id=refund.tenant_id, sale_id=refund.original_sale_id, payment_id=payment_id,
        register_id=refund.register_id, idempotency_key=refund.idempotency_key, request_hash=refund.request_hash,
        amount_cents=refund.card_refund_cents, status="done", refund_id=refund.id, cashier_id=refund.cashier_id,
        approved_by=refund.approved_by, approver_role=refund.approver_role, provider_ref=provider_ref,
        detail="made on a till", created_at=refund.created_at, updated_at=now))


def _aware(t: datetime, like: datetime) -> datetime:
    if t.tzinfo is None and like.tzinfo is not None:
        return t.replace(tzinfo=like.tzinfo)
    return t
