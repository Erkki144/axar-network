"""Bill payments (C3 on #15): open bills, mixed tenders, card terminal (MOCK),
bank-transfer receivables and bank matching.

Separate lifecycles — never "sale == payment":
- Bill (``orders``): open -> partially_paid -> paid | invoiced (the rest is a
  receivable) ; voided.
- Payment: cash captured at once; card pending -> captured | declined |
  unknown (answer lost -> reconcile with the provider); transfer pending until
  a bank line is matched -> captured.
- Sale (receipt, immutable): issued ONCE when payments + issued invoices
  cover the bill. VAT/revenue are recognized at the sale, not at cash receipt.
- Customer invoice: issued -> partially_paid -> paid (bank matching).

Money rules:
- Integer cents. A part in cash is any amount, to the cent (owner 30.12).
  Cash rounding (5 c) applies ONLY to the cash that settles the final
  remainder, and to the bill's cash as a whole: parts never add up to more
  than one rounding. Change comes only from cash tendered.
- Every operation locks the bill row first (then the drawer), so parallel
  devices serialize; ``expected_total_cents`` from the client protects
  against paying a bill that changed (409 ``bill_changed``).
- Every payment has an Idempotency-Key bound to its request hash; a retry
  returns the original payment.
- Invariant (tested): captured + pending transfer + reserved (card in flight)
  + remaining == bill total; never negative remaining, never overpaid.

NO real card processing: card goes through ``terminals.flow`` to the SIMULATED recorded sandbox (``terminals/recorded.py``). Bank lines are
imported (sandbox), never fetched from a real bank here.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import case, exists, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, object_session

from . import events, services
from .config import Settings
from .models import (
    BankLineDecision,
    BankTransaction,
    CustomerInvoice,
    DiningTable,
    DrawerSession,
    Location,
    Order,
    OrderLine,
    Payment,
    Product,
    Register,
    Sale,
)
from .money import format_eur, round_cash
from .services import Conflict, DomainError, IdempotencyConflict, NotFound
from .search_text import literal_contains


class BillChanged(Conflict):
    code = "bill_changed"


class BillClosed(Conflict):
    code = "bill_closed"


class BankLineChanged(Conflict):
    code = "bank_line_changed"


class Overpayment(DomainError):
    status_code = 422
    code = "overpayment"


class InvalidPayment(DomainError):
    status_code = 422
    code = "invalid_payment"


OPEN_STATES = ("open", "partially_paid")


# ------------------------------------------------------------ bill read model


@dataclass
class BillState:
    total: int
    captured: int
    pending_transfer: int
    reserved: int            # card payments pending/unknown
    remaining: int
    rounding: int
    payments: list[Payment]


def _lines(order: Order) -> list[services.LineRequest]:
    return services.with_extras([services.line_request(ln) for ln in order.lines])


def bill_state(s: Session, tenant_id: str, order: Order, now: datetime, settings: Settings) -> BillState:
    if order.sale_id is not None:   # issued: the sale is the authority, prices never change afterwards
        total = s.scalar(select(Sale.total_cents).where(Sale.id == order.sale_id))
    elif order.lines:
        bdate = services.business_date_for(now, settings)
        total = sum(x.gross_cents for x in services._price_lines(s, tenant_id, _lines(order), bdate, None,
                                                                  location_id=order.location_id, at=now))
    else:
        total = 0
    pays = list(s.scalars(select(Payment).where(Payment.order_id == order.id, Payment.tenant_id == tenant_id)
                          .order_by(Payment.created_at, Payment.id).execution_options(populate_existing=True)))
    captured = sum(p.amount_cents for p in pays if p.status == "captured")
    pend_tr = sum(p.amount_cents for p in pays if p.method == "transfer" and p.status == "pending")
    reserved = sum(p.amount_cents for p in pays if p.method == "card" and p.status in IN_FLIGHT)
    rounding = sum(p.rounding_cents for p in pays if p.status == "captured")
    return BillState(total, captured, pend_tr, reserved, total - captured - pend_tr - reserved, rounding, pays)


def last_cash(st: BillState, step: int) -> int:
    """What the client hands over when the remainder is settled in cash: all the bill's cash rounded, less what is in."""
    before = sum(p.amount_cents for p in st.payments if p.method == "cash" and p.status == "captured")
    return max(0, round_cash(before + st.remaining, step) - before)


def each_owes(order: Order, st: BillState) -> int | None:
    """What each guest pays when the whole bill is shared evenly, up to a whole cent; None when nobody counted, something
    is paid or somebody already has a bill of their own. For the eye: nothing is charged by it."""
    from . import orders
    s, n = object_session(order), order.guests
    if order.part_of is not None or not n or n < 2 or st.total <= 0 or st.remaining != st.total:
        return None
    if len(orders.bills_at(s, order.tenant_id, [order.table_id]).get(order.table_id, [])) > 1 or orders.somebody_left(s, order):
        return None
    return -(-st.total // n)


def bill_out(order: Order, st: BillState) -> dict:
    return {"guests": order.guests, "each_cents": each_owes(order, st), "order_id": order.id, "status": order.status, "version": order.version, "sale_id": order.sale_id,
            "total_cents": st.total, "paid_cents": st.captured, "pending_transfer_cents": st.pending_transfer,
            "in_flight_cents": st.reserved, "remaining_cents": st.remaining,
            "cash_rounding_cents": st.rounding,
            "payments": [{"id": p.id, "method": p.method, "status": p.status, "amount_cents": p.amount_cents,
                          "rounding_cents": p.rounding_cents, "tendered_cents": p.tendered_cents,
                          "change_cents": p.change_cents, "invoice_id": p.invoice_id}
                         for p in st.payments]}


def render_bill_text(s: Session, settings: Settings, order: Order, tenant_name: str, now: datetime) -> str:
    """The bill the guest sees before paying: the same goods and sums the sale would have now, never a receipt."""
    if order.sale_id is not None or order.status not in OPEN_STATES:
        raise BillClosed(f"bill is {order.status}")
    if not order.lines:
        raise InvalidPayment("the bill is empty")
    width = 40
    lines = services._price_lines(s, order.tenant_id, _lines(order), services.business_date_for(now, settings), None,
                                  location_id=order.location_id, at=now)
    st = bill_state(s, order.tenant_id, order, now, settings)
    place = s.get(Location, order.location_id)

    def row(label: str, cents: int) -> str:
        return f"{label}{format_eur(cents):>{width - len(label)}}"
    out = [tenant_name.center(width), "ARVE ENNE MAKSMIST – EI OLE TŠEKK".center(width), "-" * width,
           f"{place.name} · {order.table.name}"[:width], f"Aeg {now.astimezone(ZoneInfo(settings.business_timezone)):%d.%m.%Y %H:%M}",
           "-" * width, *services.goods_rows(lines, width), "-" * width, row("KOKKU", st.total), *services._vat_rows(lines, row)]
    if st.captured or st.pending_transfer:
        out.append(row("Tasutud", st.captured + st.pending_transfer))
    if st.reserved:
        out.append(row("Kaardimakse ootab vastust", st.reserved))
    if st.remaining != st.total:
        out.append(row("Jääk", st.remaining))
    due = last_cash(st, settings.cash_rounding_step_cents)
    if due != st.remaining and not st.reserved:
        out.append(row("Sularahas", due))
    each = each_owes(order, st)
    if each is not None:
        out.append(row(f"{order.guests} külalist, igaüks", each))
    return "\n".join(out)


# ------------------------------------------------------------------ helpers


def _lock_bill(s: Session, tenant_id: str, order_id: str) -> Order:
    """Bill row FIRST (lock order: bill -> its parts at the table -> drawer -> counters)."""
    o = s.scalar(select(Order).where(Order.id == order_id, Order.tenant_id == tenant_id).with_for_update(key_share=True)
                 .execution_options(populate_existing=True))
    if o is None:
        raise NotFound("bill not found")
    from . import orders
    orders.lock_parts(s, tenant_id, o.id)
    return o


def _hash(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _existing(s: Session, tenant_id: str, key: str, req_hash: str) -> Payment | None:
    p = s.scalar(select(Payment).where(Payment.tenant_id == tenant_id, Payment.idempotency_key == key))
    if p is not None and p.request_hash != req_hash:
        raise IdempotencyConflict("Idempotency-Key was already used for a different payment")
    return p


def _open_drawer(s: Session, tenant_id: str, register_id: int) -> DrawerSession:
    services.get_register(s, tenant_id, register_id)
    d = services.get_open_drawer(s, tenant_id, register_id)
    if d is None:
        raise services.NoOpenDrawer("open this register's cash drawer first")
    return d


def _claim_cash(s: Session, tenant_id: str, drawer_id: int, cents: int) -> None:
    """Cash into an OPEN drawer (conditional UPDATE, like sales)."""
    res = s.execute(update(DrawerSession).where(DrawerSession.id == drawer_id, DrawerSession.tenant_id == tenant_id,
                                                DrawerSession.status == "open")
                    .values(cash_sales_cents=DrawerSession.cash_sales_cents + cents,
                            sale_count=DrawerSession.sale_count + 1)  # = cash takings (see ledger_cash_sales)
                    .execution_options(synchronize_session=False))
    if res.rowcount != 1:
        raise services.NoOpenDrawer("the cash drawer was closed; payment not recorded")


def reference_number(base: int) -> str:
    """Estonian payment reference (viitenumber), 7-3-1 check digit."""
    digits = str(base)
    if len(digits) < 2:
        digits = digits.rjust(2, "0")
    weights = (7, 3, 1)
    total = sum(int(d) * weights[i % 3] for i, d in enumerate(reversed(digits)))
    return digits + str((10 - total % 10) % 10)


def valid_reference(ref: str) -> bool:
    return ref.isdigit() and 2 <= len(ref) <= 20 and reference_number(int(ref[:-1] or "0")) == ref


# ----------------------------------------------------------------- payments


def _common(s: Session, tenant_id: str, order_id: str, expected_total_cents: int, amount_cents: int, now: datetime,
            settings: Settings, key: str, req_hash: str, actor: str) -> tuple[Order, BillState, Payment | None]:
    order = _lock_bill(s, tenant_id, order_id)
    # Re-check the key under the bill lock: a parallel request with the same
    # key that committed first must be replayed, not judged as overpayment.
    if (p := _existing(s, tenant_id, key, req_hash)) is not None:
        s.rollback()
        return order, None, p
    from . import offline  # edge node: no NEW bill payments past the offline limit (replays above still work)
    offline.guard(s, settings, tenant_id, now, staff_id=actor)
    if order.status not in OPEN_STATES:
        raise BillClosed(f"bill is {order.status}")
    if not order.lines:
        raise InvalidPayment("the bill is empty")
    from . import orders
    orders.require_prices_of_now(s, tenant_id, order, now)
    st = bill_state(s, tenant_id, order, now, settings)
    if st.total != expected_total_cents:
        raise BillChanged(f"the bill changed on another device (total now {st.total})")
    if amount_cents <= 0:
        raise InvalidPayment("amount must be positive")
    if amount_cents > st.remaining:
        raise Overpayment(f"amount exceeds the remaining {st.remaining} cents")
    return order, st, None


def _new_payment(order: Order, *, method: str, status: str, amount: int, register_id: int, key: str, req_hash: str,
                 actor: str, now: datetime, **kw) -> Payment:
    return Payment(id=str(uuid.uuid4()), tenant_id=order.tenant_id, order_id=order.id, method=method, status=status,
                   amount_cents=amount, register_id=register_id, idempotency_key=key, request_hash=req_hash,
                   created_by=actor, created_at=now, updated_at=now, **kw)


def _commit_payment(s: Session, tenant_id: str, order: Order, p: Payment, key: str, req_hash: str,
                    settings: Settings, now: datetime) -> tuple[Payment, bool]:
    s.add(p)
    s.flush()
    _after_change(s, tenant_id, order, now, settings, register_id=p.register_id, actor=p.created_by)
    try:
        s.commit()
    except IntegrityError:  # same key raced: return the winner
        s.rollback()
        again = _existing(s, tenant_id, key, req_hash)
        if again is None:
            raise
        return again, True
    return s.scalar(select(Payment).where(Payment.id == p.id).execution_options(populate_existing=True)), False


def pay_cash(s: Session, *, tenant_id: str, order_id: str, register_id: int, expected_total_cents: int,
             amount_cents: int, tendered_cents: int, idempotency_key: str, actor: str, settings: Settings,
             now: datetime) -> tuple[Payment, bool]:
    req = _hash({"op": "cash", "order": order_id, "register": register_id, "total": expected_total_cents,
                 "amount": amount_cents, "tendered": tendered_cents})
    if (p := _existing(s, tenant_id, idempotency_key, req)) is not None:
        return p, True
    order, st, again = _common(s, tenant_id, order_id, expected_total_cents, amount_cents, now, settings,
                               idempotency_key, req, actor)
    if again is not None:
        return again, True
    final = amount_cents == st.remaining and st.reserved == 0
    due = last_cash(st, settings.cash_rounding_step_cents) if final else amount_cents
    if tendered_cents < due:
        raise services.InsufficientTender(f"tendered {tendered_cents} < due {due}")
    drawer = _open_drawer(s, tenant_id, register_id)
    _claim_cash(s, tenant_id, drawer.id, due)
    p = _new_payment(order, method="cash", status="captured", amount=amount_cents, register_id=register_id,
                     key=idempotency_key, req_hash=req, actor=actor, now=now, rounding_cents=due - amount_cents,
                     tendered_cents=tendered_cents, change_cents=tendered_cents - due, drawer_session_id=drawer.id)
    return _commit_payment(s, tenant_id, order, p, idempotency_key, req, settings, now)


SIMULATE_TO_SCRIPT = {"approved": "approve", "declined": "decline", "timeout": "timeout_after_approve",
                      "offline": "offline"}


def card_terminal(s: Session, tenant_id: str, simulate: str = "approved"):
    """The card terminal adapter (#25 contract). Today only the SIMULATED,
    recorded sandbox exists; a real provider adapter plugs in here after the
    owner's provider choice (roadmap P2-4). The POS never calls a provider
    directly: only ``terminals.flow``."""
    from .terminals.recorded import RecordedSandboxTerminal

    return RecordedSandboxTerminal(s.get_bind(), tenant_id, SIMULATE_TO_SCRIPT[simulate])


class CardTerminalMissing(Conflict):
    code = "card_terminal_missing"


def require_card_terminal(settings: Settings) -> None:
    """F82: only the simulated terminal exists so far. With real customers its "approved" would close a
    bill nobody paid, so the pilot profile takes no new card payment or card refund until a real one is here."""
    if settings.profile == "pilot":
        raise CardTerminalMissing("Kaarditerminali ei ole veel ühendatud. Võta sularaha või tee ülekandearve.")


DISPATCH_LEASE = timedelta(minutes=2)          # how long a dispatcher owns a "sending" attempt
IN_FLIGHT = ("sending", "pending", "unknown")   # card states that reserve their amount on the bill


class DispatchInProgress(Conflict):
    code = "dispatch_in_progress"


def pay_card(s: Session, *, tenant_id: str, order_id: str, register_id: int, expected_total_cents: int,
             amount_cents: int, simulate: str, idempotency_key: str, actor: str, settings: Settings,
             now: datetime) -> tuple[Payment, bool]:
    """Card tender through the provider-neutral terminal flow (SIMULATED provider).

    1. The attempt is recorded FIRST as ``sending`` (it reserves its amount on
       the bill; this request OWNS the dispatch for ``DISPATCH_LEASE``) and
       committed, so its id exists before the terminal is asked.
    2. ``terminals.flow.charge`` talks to the terminal OUTSIDE any POS
       transaction; our payment id is the provider's idempotency key.
    3. The answer is recorded: captured / declined; a lost answer becomes
       ``unknown`` (released to ``reconcile_card``). A request that provably
       never reached the provider is ``declined``. A provider answer for another
       attempt id or amount is never trusted: it stays ``unknown`` and is audited.
    A crash between 1 and 3 leaves ``sending``; after the lease, reconciliation
    asks the provider and, if the provider has not seen the attempt, CANCELS it
    there first, so a late arrival of the original request can no longer charge."""
    from .terminals import PaymentRequest, flow

    if simulate not in SIMULATE_TO_SCRIPT:
        raise InvalidPayment("simulate must be approved, declined, timeout or offline")
    req = _hash({"op": "card", "order": order_id, "register": register_id, "total": expected_total_cents,
                 "amount": amount_cents, "simulate": simulate})
    if (p := _existing(s, tenant_id, idempotency_key, req)) is not None:
        return p, True
    require_card_terminal(settings)
    order, st, again = _common(s, tenant_id, order_id, expected_total_cents, amount_cents, now, settings,
                               idempotency_key, req, actor)
    if again is not None:
        return again, True
    reg = services.get_register(s, tenant_id, register_id)
    terminal_id = reg.code
    if amount_cents == st.remaining and st.reserved == 0:
        # This tender completes the bill, and completing issues the receipt on this
        # register's open drawer: check that BEFORE the terminal takes any money.
        _open_drawer(s, tenant_id, register_id)
    p = _new_payment(order, method="card", status="sending", amount=amount_cents, register_id=register_id,
                     key=idempotency_key, req_hash=req, actor=actor, now=now)
    p, replayed = _commit_payment(s, tenant_id, order, p, idempotency_key, req, settings, now)
    if replayed:
        return p, True
    s.commit()                       # end the read transaction: never hold the database while the terminal works
    outcome = flow.charge(card_terminal(s, tenant_id, simulate),
                          PaymentRequest(attempt_id=p.id, terminal_id=terminal_id, amount_cents=amount_cents,
                                         reference=f"bill:{order_id}"))
    status = {"captured": "captured", "declined": "declined", "not_sent": "declined"}.get(outcome.pos_status, "unknown")
    return _record_card_outcome(s, tenant_id, p.id, status, outcome, now, settings, owner_states=("sending",)), False


def _trusted(s: Session, tenant_id: str, p: Payment, status: str, outcome, now: datetime) -> str:
    """A provider answer must be about THIS attempt and THIS amount; otherwise
    it is not used to decide anything (stays unknown) and is audited."""
    res = outcome.result if outcome is not None else None
    if res is None or status not in ("captured", "declined"):
        return status
    if res.attempt_id == p.id and (res.amount_cents == p.amount_cents or status == "declined"):
        return status
    from . import auth

    auth.audit(s, now, "card.provider_mismatch", "fail", tenant_id=tenant_id, staff_id=p.created_by,
               detail=json.dumps({"payment": p.id, "provider_attempt": res.attempt_id,
                                  "expected_cents": p.amount_cents, "provider_cents": res.amount_cents,
                                  "provider_status": res.status.value}))
    return "unknown"


def _record_card_outcome(s: Session, tenant_id: str, payment_id: str, status: str, outcome, now: datetime,
                         settings: Settings, *, owner_states: tuple[str, ...]) -> Payment:
    """Apply a provider answer. Only a holder of the attempt (``owner_states``)
    may move it, EXCEPT that money the provider took is never discarded: an
    approval for an attempt already recorded as declined is recorded as captured
    (late approval), audited, and left for reconciliation if it overpays."""
    order_id = s.scalar(select(Payment.order_id).where(Payment.id == payment_id, Payment.tenant_id == tenant_id))
    order = _lock_bill(s, tenant_id, order_id)
    p = s.scalar(select(Payment).where(Payment.id == payment_id).execution_options(populate_existing=True))
    status = _trusted(s, tenant_id, p, status, outcome, now)     # may add an audit row (kept below)
    late_approval = status == "captured" and p.status == "declined"
    if status == p.status or (p.status not in owner_states and not late_approval):
        s.commit()                   # nothing new, or someone else already resolved it (keeps any audit row)
        return p
    ref = outcome.result.provider_ref[:64] if outcome is not None and outcome.result is not None \
        and outcome.result.provider_ref else None

    def record(sess: Session, pay: Payment) -> None:
        pay.status, pay.updated_at = status, now
        if ref:
            pay.provider_ref = ref
        if late_approval:
            from . import auth

            auth.audit(sess, now, "card.late_approval", "fail", tenant_id=tenant_id, staff_id=pay.created_by,
                       detail=json.dumps({"payment": pay.id, "amount_cents": pay.amount_cents}))
        sess.flush()

    record(s, p)
    try:
        _after_change(s, tenant_id, order, now, settings, register_id=p.register_id, actor=p.created_by)
        s.commit()
    except services.DomainError:
        # The provider already decided (money may be taken): the payment is ALWAYS
        # recorded. Only issuing the receipt failed (drawer closed meanwhile, or a
        # late approval overpays the bill); reconciliation R11 names the bill and
        # ``settle_bill`` (or a refund) finishes it.
        s.rollback()
        _lock_bill(s, tenant_id, order_id)
        p = s.scalar(select(Payment).where(Payment.id == payment_id).execution_options(populate_existing=True))
        record(s, p)
        s.commit()
    return s.scalar(select(Payment).where(Payment.id == payment_id).execution_options(populate_existing=True))


def settle_bill(s: Session, *, tenant_id: str, order_id: str, register_id: int, actor: str, settings: Settings,
                now: datetime) -> Order:
    """Issue the receipt for a bill whose tenders already cover it (after a
    failed issue, see ``_record_card_outcome``). Idempotent."""
    order = _lock_bill(s, tenant_id, order_id)
    _after_change(s, tenant_id, order, now, settings, register_id=register_id, actor=actor)
    s.commit()
    return order


def get_payment(s: Session, tenant_id: str, payment_id: str) -> Payment:
    p = s.scalar(select(Payment).where(Payment.id == payment_id, Payment.tenant_id == tenant_id))
    if p is None:
        raise NotFound("payment not found")
    return p


def reconcile_card(s: Session, *, tenant_id: str, payment_id: str, settings: Settings, now: datetime) -> Payment:
    """Ask the provider (``terminals.flow.resolve``) what really happened to a
    card attempt whose answer is missing.

    - While its dispatcher still owns it (``sending`` within ``DISPATCH_LEASE``)
      the attempt is refused: 409 ``dispatch_in_progress``.
    - "Not found" at the provider is NOT taken as "no money": the request may
      still be on its way. The attempt is first CANCELLED at the provider by
      its id (idempotent), so a late arrival is answered "cancelled" and can
      never charge. Only then is it declined. A provider that cannot cancel
      leaves it ``unknown`` for a person to decide."""
    from .terminals import CapabilityNotSupported, Status, flow

    p = s.scalar(select(Payment).where(Payment.id == payment_id, Payment.tenant_id == tenant_id))
    if p is None or p.method != "card":
        raise NotFound("card payment not found")
    if p.status not in IN_FLIGHT:
        return p
    if p.status == "sending" and now - _aware(p.updated_at) < DISPATCH_LEASE:
        raise DispatchInProgress("the terminal is still processing this payment; try again shortly")
    s.rollback()                     # never hold a POS transaction while talking to the provider
    adapter = card_terminal(s, tenant_id)
    outcome = flow.resolve(adapter, payment_id, max_polls=1)
    if outcome.result is not None and outcome.result.status == Status.NOT_FOUND:
        try:
            from .terminals.flow import _outcome

            outcome = _outcome(payment_id, adapter.cancel(payment_id))   # fence off a late arrival
        except CapabilityNotSupported:
            return _record_card_outcome(s, tenant_id, payment_id, "unknown", None, now, settings,
                                        owner_states=IN_FLIGHT)
    status = {"captured": "captured", "declined": "declined"}.get(outcome.pos_status, "unknown")
    return _record_card_outcome(s, tenant_id, payment_id, status, outcome, now, settings, owner_states=IN_FLIGHT)


def _aware(dt: datetime) -> datetime:
    from datetime import timezone

    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def pay_transfer(s: Session, *, tenant_id: str, order_id: str, register_id: int, expected_total_cents: int,
                 amount_cents: int, customer_name: str, customer_code: str | None, due_days: int,
                 idempotency_key: str, actor: str, settings: Settings, now: datetime) -> tuple[Payment, bool]:
    """Bank transfer = receivable. Nothing is 'paid' until a bank line matches."""
    req = _hash({"op": "transfer", "order": order_id, "register": register_id, "total": expected_total_cents,
                 "amount": amount_cents, "customer": customer_name, "code": customer_code, "due": due_days})
    if (p := _existing(s, tenant_id, idempotency_key, req)) is not None:
        return p, True
    if len(customer_name.strip()) < 2:
        raise InvalidPayment("customer name is required for an invoice")
    order, st, again = _common(s, tenant_id, order_id, expected_total_cents, amount_cents, now, settings,
                               idempotency_key, req, actor)
    if again is not None:
        return again, True
    services.get_register(s, tenant_id, register_id)
    no = services.next_number(s, tenant_id, "customer_invoice", CustomerInvoice, CustomerInvoice.invoice_no)
    inv = CustomerInvoice(id=str(uuid.uuid4()), tenant_id=tenant_id, invoice_no=no, reference_no=reference_number(1000 + no),
                          order_id=order.id, customer_name=customer_name.strip(), customer_code=customer_code,
                          amount_cents=amount_cents, paid_cents=0, status="issued",
                          due_date=services.business_date_for(now, settings) + timedelta(days=due_days),
                          created_by=actor, created_at=now)
    s.add(inv)
    p = _new_payment(order, method="transfer", status="pending", amount=amount_cents, register_id=register_id,
                     key=idempotency_key, req_hash=req, actor=actor, now=now, invoice_id=inv.id)
    return _commit_payment(s, tenant_id, order, p, idempotency_key, req, settings, now)


# ------------------------------------------------------------ settle -> sale


def _after_change(s: Session, tenant_id: str, order: Order, now: datetime, settings: Settings, *,
                  register_id: int, actor: str) -> None:
    """Recompute the bill; issue the sale when fully covered; update status."""
    st = bill_state(s, tenant_id, order, now, settings)
    if st.remaining < 0:
        raise Overpayment("payments exceed the bill")  # defensive; rolls back the transaction
    issued = False
    if order.sale_id is None and st.remaining == 0 and st.reserved == 0:
        sale = _issue_sale(s, tenant_id, order, st, register_id, actor, now, settings)
        order.sale_id = sale.id
        issued = True
        for p in st.payments:
            if p.status in ("captured", "pending") and p.sale_id is None:
                p.sale_id = sale.id
        s.execute(update(CustomerInvoice).where(CustomerInvoice.order_id == order.id,
                                                CustomerInvoice.sale_id.is_(None)).values(sale_id=sale.id)
                  .execution_options(synchronize_session=False))
        if order.table.kind == "express":   # #68 P0: counter order -> kitchen ticket in the same transaction
            from . import orders
            orders.counter_ticket_in_tx(s, tenant_id, sale.id, now)
    new_status = ("paid" if order.sale_id and st.pending_transfer == 0 else
                  "invoiced" if order.sale_id else
                  "partially_paid" if st.captured or st.pending_transfer or st.reserved else "open")
    if new_status != order.status or issued:
        order.status = new_status
        order.version += 1
        order.updated_at = now
        # v2: bill lifecycle statuses (v1 knew only open / paid).
        events.emit(s, tenant_id=tenant_id, type="order.closed" if issued else "order.changed", version=2,
                    payload={"order_id": order.id, "table_id": order.table_id, "status": new_status,
                             "version": order.version, **({"sale_id": order.sale_id} if order.sale_id else {})},
                    aggregate_type="order", aggregate_id=order.id, aggregate_version=order.version, now=now,
                    location_id=order.location_id)
        if issued:
            from . import orders
            s.flush()
            orders.hand_over(s, tenant_id, order.id, now)


def _issue_sale(s: Session, tenant_id: str, order: Order, st: BillState, register_id: int, actor: str,
                now: datetime, settings: Settings, *, made_at: datetime | None = None, drawer: DrawerSession | None = None,
                printed_receipt: tuple[int, str | None] | None = None, prices_before: datetime | None = None,
                key: str | None = None, device_id: str | None = None,
                reporting_group_paths: list[str | None] | None = None) -> Sale:
    """The immutable receipt for the whole bill (VAT recognized here). The keywords are for a till's
    own bill that arrives later (``record_till_bill``); see ``services.create_cash_sale``."""
    drawer = drawer or _open_drawer(s, tenant_id, register_id)
    made_at = made_at or now
    bdate = services.business_date_for(made_at, settings)
    sale_id = str(uuid.uuid4())
    lines = services._price_lines(s, tenant_id, _lines(order), bdate, sale_id, location_id=order.location_id, at=made_at,
                                  prices_before=prices_before)
    from . import reporting_groups
    reporting_groups.attach(s, tenant_id, lines, reporting_group_paths)
    described = bill_entry(s, settings, order, lines, [p for p in st.payments if p.status in ("captured", "pending")],
                           made_at, prices_before)
    total = sum(x.gross_cents for x in lines)
    if total != st.total:
        raise BillChanged("prices changed while settling; reload the bill")
    vat = sum(x.vat_cents for x in lines)
    tenders = sorted({p.method for p in st.payments if p.status in ("captured", "pending")})
    cash = [p for p in st.payments if p.method == "cash" and p.status == "captured"]
    # #69: sales warehouse and (part 2) the consumption plan are read BEFORE the receipt counter
    # lock; inside the window only rows are written (#60 11.12).
    from .inventory import resolve_consumption_plan, store_consumption_plan

    stock_wh = services.sales_warehouse_id(s, tenant_id, services.get_register(s, tenant_id, register_id).location_id, made_at)
    consumption = resolve_consumption_plan(s, tenant_id, warehouse_id=stock_wh, business_date=bdate,
                                           register_id=register_id, lines=[(ln.sku, ln.quantity) for ln in lines], sold_at=made_at)
    stock_modes = services.entry_stock_modes(s, tenant_id, settings, consumption, stock_wh, [ln.sku for ln in lines])
    receipt_no = services.next_number(s, tenant_id, "receipt", Sale, Sale.receipt_no)
    from . import journal

    # Same numbering + journal as every other sale (O1a): per-register series,
    # hash-chained journal entry in this transaction.
    till = services.get_register(s, tenant_id, register_id)
    register_receipt_no, receipt_label = (
        journal.next_register_receipt(s, tenant_id, till) if printed_receipt is None
        else journal.keep_register_receipt(s, tenant_id, till, *printed_receipt))
    sale = Sale(id=sale_id, tenant_id=tenant_id, receipt_no=receipt_no, register_id=register_id,
                register_receipt_no=register_receipt_no, receipt_label=receipt_label,
                stock_warehouse_id=stock_wh,  # #69
                away=order.away,
                drawer_session_id=drawer.id, cashier_id=actor, idempotency_key=key or f"bill:{order.id}", device_id=device_id,
                request_hash=_hash({"bill": order.id}), correlation_id=str(uuid.uuid4()), created_at=made_at,
                business_date=bdate, payment_method=tenders[0] if len(tenders) == 1 else "mixed",
                net_cents=total - vat, vat_cents=vat, total_cents=total, cash_rounding_cents=st.rounding,
                # cash part only (amount + rounding of cash legs); the drawer
                # ledger counts the cash payments themselves, not this sale.
                cash_due_cents=sum(p.amount_cents + p.rounding_cents for p in cash), tendered_cents=sum(p.tendered_cents for p in cash),
                change_cents=sum(p.change_cents for p in cash))
    store_consumption_plan(s, tenant_id, sale, consumption, now)  # #69 part 2: writes only
    s.add(sale)
    s.add_all(lines)
    s.flush()
    # Same path as cash sales (O1b): on an edge node this also queues the entry for
    # sync. The centre records it from ``payments`` (``record_till_bill``).
    journal.record(s, settings, tenant_id=tenant_id, register_id=register_id, entry_type="sale",
                   entity_id=sale_id, summary=journal.sale_summary(sale, lines), now=now,
                   payload={**described, "register_code": services.get_register(s, tenant_id, register_id).code,
                            "cashier_id": actor, "local_time": now.isoformat(),
                            "lines": [[ln.sku, ln.quantity] + ([rq.unit_price_cents] if rq.unit_price_cents is not None
                                                              else []) for ln, rq in zip(lines, _lines(order))],
                            **stock_modes, **services.extra_lines(lines),
                            **({"away": True} if order.away else {}),
                            "reporting_group_paths": reporting_groups.wire(lines),
                            "expect": {"total_cents": total, "cash_due_cents": sale.cash_due_cents,
                                       "register_receipt_no": register_receipt_no,
                                       "receipt_label": receipt_label}})
    from .models import RefundAllocation, SaleRefundState

    s.add_all(RefundAllocation(sale_line_id=ln.id, tenant_id=tenant_id, sale_id=sale_id, original_quantity=ln.quantity,
                               refunded_quantity=0, refunded_gross_cents=0, refunded_vat_cents=0) for ln in lines)
    s.add(SaleRefundState(sale_id=sale_id, tenant_id=tenant_id, refunded_gross_cents=0, refunded_cash_cents=0))
    payload = {
        "sale_id": sale.id, "receipt_no": sale.receipt_no, "register_id": register_id,
        "drawer_session_id": drawer.id, "order_id": order.id, "business_date": bdate.isoformat(),
        "currency": "EUR", "simulated": True, "payment_method": sale.payment_method,
        "total_cents": total, "vat_cents": vat, "net_cents": total - vat,
        "cash_due_cents": sale.cash_due_cents, "cash_rounding_cents": st.rounding,
        "tenders": [{"payment_id": p.id, "method": p.method, "status": p.status, "amount_cents": p.amount_cents,
                     "rounding_cents": p.rounding_cents, "invoice_id": p.invoice_id}
                    for p in st.payments if p.status in ("captured", "pending")],
        "lines": [{"sku": ln.sku, "quantity": ln.quantity, "unit_price_cents": ln.unit_price_cents,
                   "gross_cents": ln.gross_cents, "vat_rate_bp": ln.vat_rate_bp, "vat_cents": ln.vat_cents}
                  for ln in lines],
    }
    events.emit(s, tenant_id=tenant_id, type="pos.sale.completed", version=2, payload=payload,
                aggregate_type="sale", aggregate_id=sale.id, aggregate_version=1, now=made_at,
                correlation_id=sale.correlation_id, location_id=order.location_id)
    return sale


# ------------------------------------------------------- a bill settled on a till


def bill_entry(s: Session, settings: Settings, order: Order, lines: list, paid: list[Payment], made_at: datetime,
               prices_before: datetime | None = None) -> dict:
    """What a journal entry says of a bill beside its goods, however it was paid: the table, the tenders, the prices
    held from before a change and every discount with the people behind it. The centre records the bill from this."""
    from . import catalog

    # F62: lines sold at an earlier price than today's; the centre proves each one from its own prices.
    held = [[ln.line_no, rq.held_price_cents, rq.priced_at.isoformat()] for ln, rq in zip(lines, _lines(order))
            if rq.held_price_cents is not None and rq.unit_price_cents is None and rq.priced_at is not None
            and catalog.resolve(s, order.tenant_id, s.get(Product, ln.product_id), order.location_id, made_at,
                                before=prices_before)[0] != rq.held_price_cents]
    # The bill's own line each receipt line comes from: a dish and its extras come from one.
    on_bill: list[OrderLine] = []
    dishes = iter(order.lines)
    for ln in lines:
        on_bill.append(on_bill[-1] if ln.extra_of else next(dishes))
    off = [_till_discount(ln, ol) for ln, ol in zip(lines, on_bill, strict=True) if ln.discount_pct]
    return {"kind": "bill", "order_id": order.id,
            "table": {"kind": order.table.kind, "code": order.table.code, "name": order.table.name},
            "tenders": [[p.method, p.amount_cents] for p in paid],
            "payments": [_till_payment(s, settings, p) for p in paid],
            **({"held": held} if held else {}), **({"discounts": off} if off else {})}


def _till_payment(s: Session, settings: Settings, p: Payment) -> dict:
    """EDGE: one settling tender as the centre needs it. ``shift`` is the journal entry that
    opened the drawer the cash went into: a bill may be paid over two shifts."""
    from . import journal
    from .drawer_sync import OPEN

    return {"id": p.id, "method": p.method, "status": p.status, "amount_cents": p.amount_cents,
            "rounding_cents": p.rounding_cents, "tendered_cents": p.tendered_cents, "change_cents": p.change_cents,
            "provider_ref": p.provider_ref, "by": p.created_by, "at": _aware(p.created_at).isoformat(),
            "shift": journal.entry_id_for(s, p.tenant_id, settings, str(p.drawer_session_id), OPEN)
            if p.drawer_session_id is not None else None}


def _till_discount(ln, ol: OrderLine) -> dict:
    """EDGE: one discounted line as the centre needs it: how much, why, who gave it and who approved it."""
    return {"line_no": ln.line_no, "pct": ln.discount_pct, "discount_cents": ln.discount_cents, "reason": ln.discount_reason,
            "text": ol.discount_text, **({"name": ln.discount_name} if ln.discount_name else {}), "by": ol.discount_by, "approved_by": ol.discount_approved_by}


@dataclass
class TillDiscount:
    pct: int
    cents: int                      # what the till took off; the centre computes it again
    reason: str
    text: str | None
    by: str
    approved_by: str | None
    name: str | None = None         # OFFICE's named discount, as the till knew it


@dataclass
class TillTender:
    id: str
    method: str                     # cash | card, always captured
    amount: int
    rounding: int
    tendered: int
    change: int
    drawer_id: int | None           # cash only
    provider_ref: str | None
    by: str
    at: datetime


def _till_table(s: Session, tenant_id: str, register: Register, code: str | None) -> int:
    """The real table with this code in the register's place, else the register's hidden counter
    table (made here if missing; no commit, unlike ``orders.express_table``)."""
    from sqlalchemy.dialects import postgresql, sqlite

    if code is not None:
        found = s.scalar(select(DiningTable.id).where(
            DiningTable.tenant_id == tenant_id, DiningTable.location_id == register.location_id,
            DiningTable.kind == "table", DiningTable.code == code))
        if found is not None:
            return found
    ins = (postgresql.insert if s.get_bind().dialect.name == "postgresql" else sqlite.insert)(DiningTable)
    s.execute(ins.values(tenant_id=tenant_id, location_id=register.location_id, code=f"EXPRESS-{register.id}",
                         name=f"Kiirmüük · {register.name}", kind="express", register_id=register.id, active=True)
              .on_conflict_do_nothing())
    return s.scalar(select(DiningTable.id).where(DiningTable.tenant_id == tenant_id, DiningTable.kind == "express",
                                                 DiningTable.register_id == register.id))


def record_till_bill(s: Session, *, tenant_id: str, register: Register, order_id: str, table_code: str | None,
                     lines: list[services.LineRequest], tenders: list[TillTender], total_cents: int, cashier_id: str,
                     idempotency_key: str, settings: Settings, now: datetime, made_at: datetime,
                     closed_shift_id: int | None, before_commit, printed_receipt=None,
                     discounts: dict[int, TillDiscount] | None = None,       # by line number, from 1: a product may be on two lines
                     prices_before: datetime | None = None, actor_device_id: str | None = None,
                     reporting_group_paths: list[str | None] | None = None, away: bool = False) -> tuple[Sale, bool]:
    """CENTRAL (only ``sync``): a bill that a till already settled in cash and / or by card, recorded
    as one closed bill with its tenders and its receipt, in one transaction. Nothing is asked from a
    terminal. Each cash tender goes into the shift that took it; the receipt into ``closed_shift_id``
    or the register's open drawer. A closed shift changes only as ``add_to_closed_shift`` allows."""
    if (done := services._find_by_key(s, tenant_id, idempotency_key)) is not None:
        return done, True
    drawer = (_open_drawer(s, tenant_id, register.id) if closed_shift_id is None
              else services.get_drawer(s, tenant_id, closed_shift_id))
    off = discounts or {}

    def given(line_no: int) -> dict:
        d = off.get(line_no)
        return {} if d is None else {"discount_pct": d.pct, "discount_reason": d.reason, "discount_text": d.text, "discount_name": d.name,
                                     "discount_by": d.by, "discount_approved_by": d.approved_by}

    def with_it(line_no: int) -> str | None:
        dish = lines[line_no - 1].discount_pct
        return extras.dump([extras.Extra(x.product_id, names[x.product_id], x.held_price_cents, x.priced_at,
                                         None if x.discount_pct == dish else x.discount_pct or 0)
                            for x in lines if x.extra_of == line_no for _ in range(x.quantity // lines[line_no - 1].quantity)])

    from . import combos, extras
    names = dict(s.execute(select(Product.id, Product.name).where(
        Product.tenant_id == tenant_id, Product.id.in_({x.product_id for x in lines if x.extra_of}))).all())
    order = Order(id=order_id, tenant_id=tenant_id, location_id=register.location_id,
                  table_id=_till_table(s, tenant_id, register, table_code), status="paid", version=1,
                  opened_by=cashier_id, created_at=made_at, updated_at=made_at, away=away,
                  lines=[OrderLine(tenant_id=tenant_id, product_id=ln.product_id, quantity=ln.quantity,
                                   unit_price_cents=ln.unit_price_cents, held_price_cents=ln.held_price_cents,
                                   priced_at=ln.priced_at, extras=with_it(no), **given(no), **combos.on_line(ln.combo))
                         for no, ln in enumerate(lines, start=1) if not ln.extra_of])
    s.add(order)
    s.flush()
    for d_id in sorted({drawer.id, *(t.drawer_id for t in tenders if t.method == "cash")}):
        cash = [t.amount + t.rounding for t in tenders if t.method == "cash" and t.drawer_id == d_id]
        if services.get_drawer(s, tenant_id, d_id).status == "open":
            for cents in cash:
                _claim_cash(s, tenant_id, d_id, cents)
        else:                       # also without cash: a shift in a Z report takes no receipt either
            services.add_to_closed_shift(s, tenant_id, d_id, now, cash_sales_cents=sum(cash), sale_count=len(cash))
    pays = [Payment(id=t.id, tenant_id=tenant_id, order_id=order.id, method=t.method, status="captured",
                    amount_cents=t.amount, rounding_cents=t.rounding, tendered_cents=t.tendered, change_cents=t.change,
                    register_id=register.id, drawer_session_id=t.drawer_id, provider_ref=t.provider_ref,
                    idempotency_key=f"{idempotency_key}:{i}", request_hash=_hash([t.id, t.method, t.amount]),
                    created_by=t.by, created_at=t.at, updated_at=t.at) for i, t in enumerate(tenders, start=1)]
    paid, rounding = sum(t.amount for t in tenders), sum(t.rounding for t in tenders)
    sale = _issue_sale(s, tenant_id, order, BillState(total_cents, paid, 0, 0, total_cents - paid, rounding, pays),
                       register.id, cashier_id, now, settings, made_at=made_at, drawer=drawer,
                       printed_receipt=printed_receipt, prices_before=prices_before, key=idempotency_key,
                       device_id=actor_device_id, reporting_group_paths=reporting_group_paths)
    order.sale_id = sale.id
    for p in pays:
        p.sale_id = sale.id
    s.add_all(pays)
    events.emit(s, tenant_id=tenant_id, type="order.closed", version=2,
                payload={"order_id": order.id, "table_id": order.table_id, "status": "paid", "version": 1, "sale_id": sale.id},
                aggregate_type="order", aggregate_id=order.id, aggregate_version=1, now=made_at,
                location_id=order.location_id)
    s.flush()
    before_commit(s, sale)
    s.commit()
    return sale, False


# ------------------------------------------------------------- bank matching


@dataclass
class BankLine:
    bank_tx_id: str
    booked_date: date
    amount_cents: int
    reference: str
    payer: str


def _lock_invoice(s: Session, tenant_id: str, inv: CustomerInvoice) -> tuple[Order, CustomerInvoice]:
    """Same lock order as tenders (bill FIRST, then its invoices), so bank money and a settlement
    of the same bill cannot deadlock."""
    order = _lock_bill(s, tenant_id, inv.order_id)
    return order, s.scalar(select(CustomerInvoice).where(CustomerInvoice.id == inv.id).with_for_update()
                           .execution_options(populate_existing=True))


def _receive(s: Session, tenant_id: str, order: Order, inv: CustomerInvoice, cents: int, now: datetime,
             settings: Settings, actor: str) -> None:
    """Bank money reaches a locked invoice; a fully paid one settles its transfer payment and bill."""
    inv.paid_cents += cents
    inv.status = invoice_status(inv)
    if inv.status == "paid":
        s.execute(update(Payment).where(Payment.invoice_id == inv.id, Payment.status == "pending")
                  .values(status="captured", updated_at=now).execution_options(synchronize_session=False))
        s.flush()
        if order.sale_id:
            _after_change(s, tenant_id, order, now, settings, register_id=0, actor=actor)


def import_bank_lines(s: Session, *, tenant_id: str, lines: list[BankLine], settings: Settings,
                      now: datetime) -> list[dict]:
    """Sandbox bank statement import. A line is applied once (unique bank
    transaction id); it matches an invoice only by its exact reference
    number. Partial payments leave the rest outstanding; a surplus is kept
    as 'overpaid' for a manager, never silently absorbed."""
    out = []
    for ln in lines:
        if s.scalar(select(BankTransaction.id).where(BankTransaction.tenant_id == tenant_id,
                                                     BankTransaction.bank_tx_id == ln.bank_tx_id)) is not None:
            out.append({"bank_tx_id": ln.bank_tx_id, "status": "duplicate"})
            continue
        inv = None
        if ln.amount_cents > 0 and valid_reference(ln.reference.strip()):
            inv = s.scalar(select(CustomerInvoice).where(CustomerInvoice.tenant_id == tenant_id,
                                                         CustomerInvoice.reference_no == ln.reference.strip()))
        order = None
        if inv is not None:
            order, inv = _lock_invoice(s, tenant_id, inv)
        allocated, status = 0, "unmatched"
        if inv is not None and invoice_open(inv) > 0:
            # #48: a credited part is not owed any more; money for it is a surplus for a person.
            allocated = min(ln.amount_cents, invoice_open(inv))
            _receive(s, tenant_id, order, inv, allocated, now, settings, "bank")
            status = "overpaid" if ln.amount_cents > allocated else ("matched" if inv.status == "paid" else "partial")
        elif inv is not None:
            status = "overpaid"
        s.add(BankTransaction(tenant_id=tenant_id, bank_tx_id=ln.bank_tx_id, booked_date=ln.booked_date,
                              amount_cents=ln.amount_cents, reference=ln.reference.strip()[:35], payer=ln.payer[:200],
                              invoice_id=inv.id if inv else None, allocated_cents=allocated, status=status,
                              created_at=now))
        try:
            s.commit()
        except IntegrityError:  # concurrent import of the same bank line
            s.rollback()
            out.append({"bank_tx_id": ln.bank_tx_id, "status": "duplicate"})
            continue
        out.append({"bank_tx_id": ln.bank_tx_id, "status": status, "allocated_cents": allocated,
                    "invoice_id": inv.id if inv else None})
    return out


def invoice_open(inv: CustomerInvoice) -> int:
    """What the customer still owes: amount − paid − credited (credit notes, #48)."""
    return inv.amount_cents - inv.paid_cents - inv.credited_cents


def invoice_status(inv: CustomerInvoice) -> str:
    """Status follows the money: fully credited → credited; nothing left to pay → paid;
    something paid → partially_paid; else issued (also after a part was credited)."""
    if inv.credited_cents == inv.amount_cents:
        return "credited"
    if invoice_open(inv) == 0:
        return "paid"
    return "partially_paid" if inv.paid_cents else "issued"


def _outstanding():
    return CustomerInvoice.amount_cents - CustomerInvoice.paid_cents - CustomerInvoice.credited_cents


# Statement lines a person has to look at: money that no invoice took, or not all of it.
BANK_REVIEW = ("overpaid", "unmatched")


def _needs_a_person():
    """Money of the line no invoice took, and nobody has yet put on one or closed with a reason."""
    mine = (BankLineDecision.bank_transaction_id == BankTransaction.id) & (
        BankLineDecision.tenant_id == BankTransaction.tenant_id)
    placed = select(func.coalesce(func.sum(BankLineDecision.amount_cents), 0)).where(mine).correlate(
        BankTransaction).scalar_subquery()
    closed = exists().where(mine, BankLineDecision.kind == "closed").correlate(BankTransaction)
    return (BankTransaction.status.in_(BANK_REVIEW) & ~closed
            & (BankTransaction.amount_cents - BankTransaction.allocated_cents - placed != 0))


def receivables_summary(s: Session, tenant_id: str, today: date) -> dict:
    """Full tenant-wide read model, independent of any document page."""
    due = _outstanding()
    open_ = due > 0
    overdue = open_ & (CustomerInvoice.due_date < today)
    row = s.execute(select(
        func.coalesce(func.sum(case((open_, due), else_=0)), 0),
        func.count(case((open_, 1))),
        func.coalesce(func.sum(case((overdue, due), else_=0)), 0),
        func.count(case((overdue, 1))),
        func.count(case((due <= 0, 1))),
    ).where(CustomerInvoice.tenant_id == tenant_id)).one()
    review = s.scalar(select(func.count()).select_from(BankTransaction).where(
        BankTransaction.tenant_id == tenant_id, _needs_a_person()))
    return dict(zip(("open_cents", "open_count", "overdue_cents", "overdue_count", "closed_count"), row)) | {
        "bank_review_count": review, "today": today.isoformat()}


def invoices(s: Session, tenant_id: str, *, view: str = "all", before: int | None = None,
             limit: int = 200) -> list[CustomerInvoice]:
    q = select(CustomerInvoice).where(CustomerInvoice.tenant_id == tenant_id)
    if view == "open":
        q = q.where(_outstanding() > 0)
    elif view == "closed":
        q = q.where(_outstanding() <= 0)
    if before is not None:
        q = q.where(CustomerInvoice.invoice_no < before)
    return list(s.scalars(q.order_by(CustomerInvoice.invoice_no.desc()).limit(limit)))


def bank_transactions(s: Session, tenant_id: str, limit: int = 200, *, before: int | None = None,
                      review_only: bool = False) -> list[tuple[BankTransaction, str | None]]:
    """Imported statement lines, newest first, with the number of the invoice each one paid (if any)."""
    q = (select(BankTransaction, CustomerInvoice.invoice_no)
         .outerjoin(CustomerInvoice, (CustomerInvoice.id == BankTransaction.invoice_id)
                    & (CustomerInvoice.tenant_id == tenant_id))
         .where(BankTransaction.tenant_id == tenant_id))
    if review_only:
        q = q.where(_needs_a_person())
    if before is not None:
        q = q.where(BankTransaction.id < before)
    return [(t, no) for t, no in s.execute(q.order_by(BankTransaction.id.desc()).limit(limit))]


def line_decisions(s: Session, tenant_id: str, line_ids: list[int]) -> dict[int, list[tuple[BankLineDecision, int | None]]]:
    """Every decision of these lines in order, each with the number of the invoice it paid (if any)."""
    out: dict[int, list[tuple[BankLineDecision, int | None]]] = {i: [] for i in line_ids}
    for d, no in s.execute(select(BankLineDecision, CustomerInvoice.invoice_no)
                           .outerjoin(CustomerInvoice, (CustomerInvoice.id == BankLineDecision.invoice_id)
                                      & (CustomerInvoice.tenant_id == tenant_id))
                           .where(BankLineDecision.tenant_id == tenant_id,
                                  BankLineDecision.bank_transaction_id.in_(line_ids))
                           .order_by(BankLineDecision.bank_transaction_id, BankLineDecision.seq)):
        out[d.bank_transaction_id].append((d, no))
    return out


def line_left(t: BankTransaction, decisions: list[tuple[BankLineDecision, int | None]]) -> int:
    """Money of the line that is on no invoice (a closed line keeps it: closing moves no money)."""
    return t.amount_cents - t.allocated_cents - sum(d.amount_cents for d, _ in decisions)


def line_open(t: BankTransaction, decisions: list[tuple[BankLineDecision, int | None]]) -> bool:
    """The same rule as ``_needs_a_person`` for a line already read."""
    return (t.status in BANK_REVIEW and line_left(t, decisions) != 0
            and not any(d.kind == "closed" for d, _ in decisions))


def bank_line(s: Session, tenant_id: str, line_id: int) -> BankTransaction:
    t = s.scalar(select(BankTransaction).where(BankTransaction.id == line_id, BankTransaction.tenant_id == tenant_id))
    if t is None:
        raise NotFound(f"bank line {line_id} not found")
    return t


def invoice_no_of(s: Session, tenant_id: str, invoice_id: str | None) -> int | None:
    return s.scalar(select(CustomerInvoice.invoice_no).where(CustomerInvoice.id == invoice_id,
                                                             CustomerInvoice.tenant_id == tenant_id))


def invoices_for_line(s: Session, tenant_id: str, line_id: int, text: str = "", limit: int = 20) -> list[CustomerInvoice]:
    """Unpaid invoices this money may be for, likeliest first: exactly this sum, then the payer's name,
    then the oldest due date. ``text`` narrows by invoice number, reference number or customer."""
    t = bank_line(s, tenant_id, line_id)
    left = line_left(t, line_decisions(s, tenant_id, [t.id])[t.id])
    q = select(CustomerInvoice).where(CustomerInvoice.tenant_id == tenant_id, _outstanding() > 0)
    if text := text.strip():
        by = [literal_contains(s, CustomerInvoice.customer_name, text), CustomerInvoice.reference_no == text]
        if text.isascii() and text.isdigit() and int(text) < 2 ** 31:
            by.append(CustomerInvoice.invoice_no == int(text))
        q = q.where(or_(*by))
    named = func.lower(CustomerInvoice.customer_name) == func.lower(t.payer.strip())
    return list(s.scalars(q.order_by(case((_outstanding() == left, 0), else_=1), case((named, 0), else_=1),
                                     CustomerInvoice.due_date, CustomerInvoice.invoice_no).limit(limit)))


def decide_bank_line(s: Session, *, tenant_id: str, line_id: int, version: int, invoice_id: str | None,
                     amount_cents: int, note: str, idempotency_key: str, actor: str, settings: Settings,
                     now: datetime, on_decided) -> tuple[BankLineDecision, bool]:
    """A person puts the left-over money of a bank line on an unpaid invoice, or (no ``invoice_id``)
    closes the line with a reason; closing moves no money. ``version`` (decisions seen) and
    ``amount_cents`` are what the person saw: if the line or the invoice moved meanwhile, nothing is
    written. ``on_decided`` writes the audit row in the same transaction."""
    note = note.strip()
    req = _hash({"op": "bank_line", "line": line_id, "version": version, "invoice": invoice_id,
                 "amount": amount_cents, "note": note})

    def earlier() -> BankLineDecision | None:
        d = s.scalar(select(BankLineDecision).where(BankLineDecision.tenant_id == tenant_id,
                                                    BankLineDecision.idempotency_key == idempotency_key))
        if d is not None and d.request_hash != req:
            raise IdempotencyConflict("bank line key already used for a different request")
        return d

    if (d := earlier()) is not None:
        return d, True
    t = bank_line(s, tenant_id, line_id)
    order = inv = None
    if invoice_id is not None:
        inv = s.scalar(select(CustomerInvoice).where(CustomerInvoice.id == invoice_id,
                                                     CustomerInvoice.tenant_id == tenant_id))
        if inv is None:
            raise NotFound("invoice not found")
        order, inv = _lock_invoice(s, tenant_id, inv)
    elif len(note) < 3:
        raise InvalidPayment("a reason is required to close a bank line")
    # Read after the invoice lock. A decision committed later than this read takes the same seq and
    # is refused by uq_bank_line_decision_seq (the statement line itself is append-only: no row lock).
    done = line_decisions(s, tenant_id, [t.id])[t.id]
    if len(done) != version or not line_open(t, done):
        if (d := earlier()) is not None:       # the same press, answered while this one waited
            return d, True
        raise BankLineChanged("the bank line was decided meanwhile")
    if inv is not None:
        fits = min(line_left(t, done), invoice_open(inv))
        if fits <= 0 or fits != amount_cents:
            raise BankLineChanged(f"this bank line and invoice now fit {max(fits, 0)} cents, not {amount_cents}")
        _receive(s, tenant_id, order, inv, amount_cents, now, settings, actor)
    d = BankLineDecision(tenant_id=tenant_id, bank_transaction_id=t.id, seq=version + 1,
                         kind="invoice" if inv is not None else "closed", invoice_id=invoice_id,
                         amount_cents=amount_cents if inv is not None else 0, note=note[:200],
                         idempotency_key=idempotency_key, request_hash=req, created_by=actor, created_at=now)
    on_decided(t, inv)
    s.add(d)
    try:
        s.commit()
    except IntegrityError:
        s.rollback()
        if (d := earlier()) is not None:
            return d, True
        raise BankLineChanged("the bank line was decided meanwhile") from None
    return d, False
