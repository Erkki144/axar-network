"""Offline-first O1b, CENTRAL side: ingest of device journals (ADR-0012 §7).

A till (edge node) pushes its journal entries in strict ``seq`` order. For
each entry, in ONE transaction:

    lock the device cursor -> check seq / chain / payload hash
      -> apply (create the sale with idempotency key ``edge:<entry id>``)
         or quarantine with a reason
      -> write the inbox row + advance the cursor -> commit

Guarantees (tested in tests/test_offline_sync.py):
- exactly once: a re-sent entry is ``duplicate`` (same hash) and changes
  nothing; the sale's idempotency key makes even a re-application a no-op;
- order: an entry that does not follow the cursor is a ``gap`` - nothing after
  it in the batch is processed, the device resends from ``acked_through``;
- integrity: a broken hash chain or payload hash stops the stream
  (``chain_broken``); a different entry for an already used seq is a
  ``conflict``. Neither is applied; both are audited;
- nothing is dropped: an entry that cannot be applied (unknown register or
  product, shift not open here, price differs from what the till charged, a bill
  with a bank transfer, a discount nobody was allowed to give) is acknowledged as ``quarantined`` so the stream moves
  on, and waits for a manager to ``retry`` (same idempotency key) or
  ``dismiss`` it with a note. Money taken at the till is never silently lost.

A document keeps the time it was made on the till, not the time it arrived:
business date, VAT rate, price, recipe and stock moment all follow it
(``_made_at``). A business day that already has its Z report is never changed:
an entry for it waits in quarantine.

A sale is applied at the CENTRAL prices valid when it was made; if they differ
from what the till charged, it is quarantined, never recorded "as sold". When
the total is exactly what the centre's own earlier approved prices give, the
new price had not reached the till (``older_price``). Such a sale is accepted
at those prices at once, in its own shift, if the change was no older than a
till may work without a line; otherwise a manager may accept it
(``accept_older_price``). Nobody can type an amount.

A refund whose goods the centre cannot move as the till said waits as well; a
manager may record its money and leave stock as it is (``accept_money_only``).
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import or_, and_, exists, func, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import auth, authority, card_refunds, catalog, combos, discounts, drawer_sync, journal, offline, orders, payments, services, time_prices
from .journal import GENESIS, wire_hash_ok
from .models import CardRefundAttempt, ComboVersion, Device, DeviceCursor, DeviceInbox, DrawerSession, Location, PermissionSnapshot, PriceVersion, Product, Register, Staff
from .money import round_cash

MAX_CENTS = 100_000_000
MONEY_TYPES = ("sale", "refund", "cash_move")      # entries that say cash or revenue moved
TERMINAL_STOP = {"gap", "chain_broken", "conflict"}


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


@dataclass
class Item:
    entry: dict
    payload: str
    payload_hash: str


def _lock_cursor(s: Session, tenant_id: str, device_id: str, now: datetime) -> DeviceCursor:
    ins = (postgresql.insert if s.get_bind().dialect.name == "postgresql" else sqlite.insert)(DeviceCursor)
    s.execute(ins.values(tenant_id=tenant_id, device_id=device_id, last_seq=0, last_hash=GENESIS,
                         updated_at=now).on_conflict_do_nothing())
    return s.scalar(select(DeviceCursor).where(DeviceCursor.tenant_id == tenant_id,
                                               DeviceCursor.device_id == device_id)
                    .with_for_update().execution_options(populate_existing=True))


def _audit(s: Session, now, tenant_id, device_id, event, detail) -> None:
    auth.audit(s, now, event, "refused", tenant_id=tenant_id, device_id=device_id, detail=json.dumps(detail))


# ---------------------------------------------------------------- applying


class _Quarantine(Exception):
    pass


def _integer(value, field: str, *, minimum: int, maximum: int | None = None) -> int:
    """The journal is outside the normal strict API schema. Never coerce
    amounts, quantities or line references before they reach the money path."""
    if type(value) is not int:
        raise _Quarantine(f"invalid payload: {field} must be an integer")
    if value < minimum or (maximum is not None and value > maximum):
        raise _Quarantine(f"invalid payload: {field} integer outside permitted range")
    return value


def _expect_money(payload: dict, cash_key: str) -> tuple[int, int | None]:
    fields = payload.get("expect")
    if not isinstance(fields, dict):
        raise _Quarantine("invalid payload: expect must be an object")
    total = _integer(fields.get("total_cents"), "total_cents", minimum=0)
    # Older journal fixtures did not include physical cash; do not invent it.
    # Current till entries include it and it must match, even if total matches.
    cash = (_integer(fields[cash_key], cash_key, minimum=0)
            if cash_key in fields else None)
    return total, cash


def _line_rows(payload: dict, key: str) -> list:
    rows = payload.get(key)
    if not isinstance(rows, list) or not 1 <= len(rows) <= 200:
        raise _Quarantine(f"invalid payload: {key} must contain 1–200 rows")
    return rows


def _entry_register(s: Session, tenant_id: str, device_id: str, payload: dict, settings) -> Register:
    """A journal cannot choose its register. Check the enrolled device on both
    initial ingest and quarantine retry; revoked/unbound devices fail closed.
    Isolated demo fixtures deliberately use unenrolled synthetic device IDs."""
    device = s.scalar(select(Device).where(Device.tenant_id == tenant_id, Device.id == device_id)
                      .with_for_update(read=True).execution_options(populate_existing=True))
    if device is None and not settings.demo_identity:
        raise _Quarantine("device_binding: device is not enrolled")
    if device is not None and (device.revoked_at is not None or device.register_id is None):
        raise _Quarantine("device_binding: device is revoked or unbound")

    reg = s.scalar(select(Register).where(Register.tenant_id == tenant_id, Register.code == payload.get("register_code"),
                                          Register.active.is_(True)))
    if reg is None:
        raise _Quarantine(f"unknown register {payload.get('register_code')!r}")
    if device is not None and (reg.id != device.register_id or reg.location_id != device.location_id):
        raise _Quarantine("device_binding: entry does not belong to this device's register")
    return reg


def _entry_at(w: dict) -> datetime | None:
    try:
        at = datetime.fromisoformat(w["at"])
    except (KeyError, TypeError, ValueError):
        return None
    return at if at.tzinfo is not None else None


def _require_authority(s: Session, tenant_id: str, device_id: str, w: dict, payload: dict, settings, now) -> None:
    """#81 O2b: the names, role and time in an entry are the till's claim; check
    them against the permission versions issued to this device. Same demo
    exception as ``_entry_register``: only devices that were never enrolled."""
    if settings.demo_identity and s.scalar(select(Device.id).where(Device.tenant_id == tenant_id,
                                                                    Device.id == device_id)) is None:
        return
    why = authority.problem(s, tenant_id=tenant_id, device_id=device_id, seq=int(w["seq"]), entry_at=_entry_at(w),
                            payload=payload, now=now, refund=w["type"] == "refund",
                            permission="drawer" if w["type"] in drawer_sync.TYPES else "sale",
                            manager=drawer_sync.needs_manager(w["type"], payload))
    if why:
        raise _Quarantine(f"authority: {why}")


def _made_at(s: Session, tenant_id: str, location_id: int, w: dict, settings, now: datetime) -> datetime:
    """When the till made this document. For an enrolled device the time was
    checked by ``authority.problem``; it is part of the entry's hash. The shared
    lock on the place keeps a Z of that day from being made until we commit."""
    from . import closing

    at = _entry_at(w)
    if at is None:
        raise _Quarantine("entry has no valid time")
    at = min(at.astimezone(timezone.utc), now)          # a till clock slightly ahead of ours is not the future
    day = services.business_date_for(at, settings)
    closing.lock_place(s, tenant_id, location_id, shared=True)
    if closing.is_closed(s, tenant_id, location_id, day):
        raise _Quarantine(f"day_closed: {day.isoformat()} already has its Z report, which cannot change; "
                          "review and decide how to record this entry")
    return at


def _held_prices(s: Session, tenant_id: str, location_id: int, payload: dict, made_at: datetime) -> dict:
    """{line_no: (cents, when)} of a till bill whose goods were put on it before a price change (F62).
    The till only claims it: each price must be one the centre itself had approved at that moment."""
    rows = payload.get("held")
    if rows is None:
        return {}
    lines, out = payload.get("lines"), {}
    if payload.get("kind") != "bill" or not isinstance(rows, list) or not isinstance(lines, list):
        raise _Quarantine("invalid payload: held prices")
    hours = offline.offline_limit_hours(s, tenant_id)
    for row in rows:
        if not isinstance(row, list) or len(row) != 3 or not isinstance(row[2], str):
            raise _Quarantine("invalid payload: held prices")
        no = _integer(row[0], "held line", minimum=1, maximum=len(lines))
        cents = _integer(row[1], "held price", minimum=0, maximum=10_000_000)
        try:
            at = datetime.fromisoformat(row[2])
        except ValueError:
            at = None
        if at is None or at.tzinfo is None or no in out or not isinstance(lines[no - 1], list) or len(lines[no - 1]) != 2:
            raise _Quarantine("invalid payload: held prices")
        at = min(at.astimezone(timezone.utc), made_at)      # a till clock slightly ahead, as in _made_at
        p = s.scalar(select(Product).where(Product.tenant_id == tenant_id, Product.sku == lines[no - 1][0]))
        if (p is None or at < made_at - timedelta(hours=hours)
                or not catalog.was_price(s, tenant_id, p, location_id, cents, at, hours)):
            raise _Quarantine(f"price_mismatch: line {no} was charged {cents}, not an approved price when it was put on the bill")
        out[no] = (cents, at)
    return out


def _goes_with(dish, extra) -> bool:
    if not extra.discount_pct:
        return True
    return bool(dish.discount_pct) and extra.discount_pct <= dish.discount_pct and (
        (dish.discount_reason, dish.discount_name) == (extra.discount_reason, extra.discount_name))


def _extra_lines(payload: dict, lines: list) -> dict[int, int]:
    """{line_no: the dish's line_no} of a till's sale: right after the dish, a whole number on each unit, and with
    the dish's discount or a smaller one (its product may take less). Nothing else is asked: the goods, their prices and the total are proved as for every line."""
    rows, out = payload.get("extra_of"), {}
    if rows is None:
        return out
    if not isinstance(rows, list):
        raise _Quarantine("invalid payload: extras")
    for row in rows:
        if not isinstance(row, list) or len(row) != 2:
            raise _Quarantine("invalid payload: extras")
        no = _integer(row[0], "extra line", minimum=2, maximum=len(lines))
        dish = _integer(row[1], "extra of line", minimum=1, maximum=no - 1)
        a, b = lines[dish - 1], lines[no - 1]
        if (no in out or dish in out or any(out.get(k) != dish for k in range(dish + 1, no)) or b.quantity % a.quantity
                or b.unit_price_cents is not None or not _goes_with(a, b)):
            raise _Quarantine("invalid payload: extras")
        out[no] = dish
    return out


def _combo_rows(payload: dict, n: int) -> dict[int, combos.Part]:
    """{line_no: its part of a combo} as the till says it; ``version_id`` names the approved words it sold by."""
    rows, out = payload.get("combos"), {}
    if rows is None:
        return out
    if not isinstance(rows, list) or not all(isinstance(r, list) and len(r) == 4 and isinstance(r[2], str) for r in rows):
        raise _Quarantine("invalid payload: combos")
    for line_no, no, version, off in rows:
        line_no = _integer(line_no, "combo line", minimum=1, maximum=n)
        if line_no in out:
            raise _Quarantine("invalid payload: combos")
        out[line_no] = combos.Part(_integer(no, "combo number", minimum=1, maximum=1_000_000), None, version[:36], None,
                                   _integer(off, "combo cents", minimum=0, maximum=MAX_CENTS))
    return out


def _combo_lines(s: Session, tenant_id: str, payload: dict, lines: list, location_id: int, at: datetime, day) -> list:
    """The lines with their combos: each one approved, sold here on that day and known to the till then. That the cents
    follow from its price is proved with the prices of the lines (``combos.proved``)."""
    said = _combo_rows(payload, len(lines))
    known = {v: combos.was_sold(s, tenant_id, v, location_id, at, day, offline.offline_limit_hours(s, tenant_id))
             for v in {p.version_id for p in said.values()}}
    if None in known.values():
        raise _Quarantine("combo: the centre has not approved this combo for this place and time")
    if any(lines[no - 1].extra_of or lines[no - 1].discount_pct for no in said):
        raise _Quarantine("invalid payload: combos")
    return [dataclasses.replace(ln, combo=dataclasses.replace(said[no], name=known[said[no].version_id].name)) if no in said else ln
            for no, ln in enumerate(lines, start=1)]


def _plan_sale(s: Session, tenant_id: str, device_id: str, w: dict, payload: dict, settings, now,
               prices_before: datetime | None = None, discounts: dict[int, payments.TillDiscount] | None = None,
               accepted_by: tuple[str, frozenset[int]] | None = None) -> tuple[Register, list, datetime, datetime | None, list[int]]:
    reg = _entry_register(s, tenant_id, device_id, payload, settings)
    _require_authority(s, tenant_id, device_id, w, payload, settings, now)
    # Before the price: whoever then accepts an older price has seen the discount too.
    accepted = _check_discounts(s, tenant_id, device_id, w, payload, discounts or {}, settings, accepted_by)
    made_at = _made_at(s, tenant_id, reg.location_id, w, settings, now)
    lines = []
    for row in _line_rows(payload, "lines"):
        if not isinstance(row, list) or len(row) not in (2, 3) or not isinstance(row[0], str):
            raise _Quarantine("invalid payload: malformed sale line")
        sku = row[0]
        qty = _integer(row[1], "quantity", minimum=1, maximum=999)
        typed = (_integer(row[2], "unit_price_cents", minimum=1, maximum=10_000_000)
                 if len(row) == 3 else None)
        pid = s.scalar(select(Product.id).where(Product.tenant_id == tenant_id, Product.sku == sku,
                                                Product.active.is_(True)))
        if pid is None:
            raise _Quarantine(f"unknown or inactive product {sku!r}")
        off = (discounts or {}).get(len(lines) + 1)
        lines.append(services.LineRequest(pid, qty, typed, discount_pct=off and off.pct, discount_reason=off and off.reason,
                                          discount_name=off and off.name))
    if not lines:
        raise _Quarantine("sale without lines")
    for no, dish in _extra_lines(payload, lines).items():
        lines[no - 1] = dataclasses.replace(lines[no - 1], extra_of=dish)
    held = _held_prices(s, tenant_id, reg.location_id, payload, made_at)
    lines = [dataclasses.replace(ln, held_price_cents=held[i][0], priced_at=held[i][1]) if i in held else ln
             for i, ln in enumerate(lines, start=1)]
    day = services.business_date_for(made_at, settings)
    lines = _combo_lines(s, tenant_id, payload, lines, reg.location_id, made_at, day)
    try:
        priced = services._price_lines(s, tenant_id, lines, day, None,
                                       location_id=reg.location_id, at=made_at, prices_before=prices_before)
    except combos.ComboRefused as e:        # waits for a person; the entries after it go on
        raise _Quarantine(f"combo: {e}") from e
    central_total = sum(x.gross_cents for x in priced)
    expected, _ = _expect_money(payload, "cash_due_cents")
    if central_total != expected or not _same_discounts(priced, discounts) or not combos.proved(s, tenant_id, priced):
        proof = None if prices_before else older_price(s, DeviceInbox(
            tenant_id=tenant_id, entry_type="sale", entry_at=made_at, received_at=now, payload=json.dumps(payload)))
        limit = timedelta(hours=offline.offline_limit_hours(s, tenant_id))
        if proof is None or made_at - proof["replaced_at"] > limit:
            raise _Quarantine(f"price_mismatch: till charged {expected}, central prices give {central_total}")
        prices_before = proof["replaced_at"]
    return reg, lines, made_at, prices_before, accepted


DISCOUNT_LOG_LINES = 30          # line numbers in one log row
_LABEL = re.compile(r"[A-Z0-9]{1,8}-(\d{6,8})")


def own_shift(s: Session, tenant_id: str, device_id: str, seq: int) -> DrawerSession | None:
    """The shift an entry was made in: the last opening before it in the till's
    own chain. None = the centre has no such opening (a till from before shifts
    travelled, or the opening itself waits): then the register's open drawer."""
    row = s.scalar(select(DeviceInbox).where(
        DeviceInbox.tenant_id == tenant_id, DeviceInbox.device_id == device_id, DeviceInbox.seq < seq,
        DeviceInbox.entry_type == drawer_sync.OPEN).order_by(DeviceInbox.seq.desc()).limit(1))
    if row is None or row.status not in ("accepted", "resolved") or not row.sale_id:
        return None
    return services.get_drawer(s, tenant_id, int(row.sale_id))


def _closed_shift(s: Session, tenant_id: str, device_id: str, w: dict, late: bool) -> int | None:
    """None = its shift is open (or not known). A closed one is changed only
    when a manager retries the entry, never by the till's own sending."""
    d = own_shift(s, tenant_id, device_id, int(w["seq"]))
    if d is None or d.status == "open":
        return None
    if not late:
        raise _Quarantine(f"shift_closed: shift #{d.id} of this entry is already closed at the centre; "
                          "retry adds the entry to that shift")
    return d.id


def _printed_receipt(payload: dict) -> tuple[int, str | None] | None:
    """The receipt number the customer holds. None = the entry names none."""
    expect = payload.get("expect")
    if not isinstance(expect, dict) or expect.get("register_receipt_no") is None:
        return None
    number = _integer(expect["register_receipt_no"], "register_receipt_no", minimum=1, maximum=journal.MAX_RECEIPT_NO)
    label = expect.get("receipt_label")
    if label is not None:
        m = _LABEL.fullmatch(label) if isinstance(label, str) and label.isascii() else None
        if m is None or int(m.group(1)) != number:
            raise _Quarantine("invalid payload: receipt_label does not match register_receipt_no")
    return number, label


_REFUND_LABEL = re.compile(_LABEL.pattern + r"/T[1-9][0-9]{0,3}")


def _printed_refund(payload: dict) -> str | None:
    """The refund number the customer holds. None = the entry names none."""
    expect = payload.get("expect")
    label = expect.get("refund_label") if isinstance(expect, dict) else None
    if label is not None and not (isinstance(label, str) and label.isascii() and _REFUND_LABEL.fullmatch(label)):
        raise _Quarantine("invalid payload: malformed refund_label")
    return label


def _apply(s: Session, *, tenant_id: str, device_id: str, w: dict, payload: dict, settings, now,
           on_success, prices_before: datetime | None = None, late: bool = False, money_only: bool = False,
           discounts_by: tuple[str, frozenset[int]] | None = None) -> str:
    """Apply one entry; ``on_success(sess, sale_id)`` runs inside the same
    transaction just before commit. Returns the sale id. Raises _Quarantine.
    ``late``: a manager's retry, which may add to the entry's own closed shift.
    ``discounts_by``: the manager who accepts the bill's unapproved discounts, and the lines they were shown."""
    if not isinstance(payload, dict):
        raise _Quarantine("invalid payload: expected object")
    if w["type"] == "refund":
        return _apply_refund(s, tenant_id=tenant_id, device_id=device_id, w=w, payload=payload, settings=settings, now=now,
                             on_success=on_success, late=late, money_only=money_only)
    if w["type"] in drawer_sync.TYPES:
        return drawer_sync.apply(s, tenant_id=tenant_id, device_id=device_id, w=w, payload=payload, settings=settings,
                                 now=now, on_success=on_success, late=late)
    if w["type"] != "sale":
        raise _Quarantine(f"unknown entry type {w['type']!r}")
    bill = payload.get("kind") == "bill"
    if bill:
        _bill_supported(payload)
    discounts = _bill_discounts(payload) if bill else {}
    reg, lines, made_at, prices_before, accepted = _plan_sale(
        s, tenant_id, device_id, w, payload, settings, now, prices_before, discounts, discounts_by)
    from . import reporting_groups
    group_paths = reporting_groups.received(s, tenant_id, payload.get("reporting_group_paths"), len(lines))
    tendered = None if bill else _integer(payload.get("tendered_cents"), "tendered_cents", minimum=0, maximum=MAX_CENTS)
    expected_total, expected_cash = _expect_money(payload, "cash_due_cents")
    printed = _printed_receipt(payload)
    away = payload.get("away", False)
    if not isinstance(away, bool):
        raise _Quarantine("invalid payload: away")
    closed_shift = _closed_shift(s, tenant_id, device_id, w, late)

    def check_then_record(sess: Session, sale) -> None:
        # The preliminary quote is not proof: pricing is computed again when
        # creating the sale, and a concurrent publication may have changed it.
        if (sale.total_cents != expected_total or not _same_discounts(sale.lines, discounts)
                or not combos.proved(sess, tenant_id, sale.lines)):
            raise _Quarantine("price_mismatch: till total differs from central sale")
        if expected_cash is not None and sale.cash_due_cents != expected_cash:
            raise _Quarantine("cash_mismatch: till cash due differs from central sale")
        on_success(sess, sale.id)
        if accepted:
            # The log keeps 300 characters of a row: a long bill takes several, each whole, so no line is lost.
            for i in range(0, len(accepted), DISCOUNT_LOG_LINES):
                auth.audit(sess, now, "sync.discount_accepted", "ok", tenant_id=tenant_id, device_id=device_id, staff_id=discounts_by[0],
                           detail=json.dumps({"seq": int(w["seq"]), "sale": sale.id, "of": len(accepted),
                                              "lines": accepted[i:i + DISCOUNT_LOG_LINES]}))
        if prices_before is not None:
            note = f"older_price: {expected_total} at the prices before {prices_before.isoformat()}"
            row = sess.scalar(select(DeviceInbox).where(DeviceInbox.tenant_id == tenant_id, DeviceInbox.entry_id == w["id"]))
            row.reason = row.reason or note
            auth.audit(sess, now, "sync.older_price_accepted", "ok", tenant_id=tenant_id, device_id=device_id,
                       staff_id=row.resolved_by, detail=json.dumps({"seq": row.seq, "sale": sale.id, "note": note}))

    cashier = str(payload.get("cashier_id") or "edge")[:64]
    try:
        if bill:
            sale, replayed = _record_bill(
                s, tenant_id, device_id, payload, reg, lines, late, idempotency_key=f"edge:{w['id']}", settings=settings, now=now,
                made_at=made_at, total_cents=expected_total, cashier_id=cashier, before_commit=check_then_record,
                discounts=discounts,
                printed_receipt=printed, prices_before=prices_before, closed_shift_id=closed_shift,
                actor_device_id=device_id if not settings.demo_identity else None, reporting_group_paths=group_paths,
                away=away)
        else:
            sale, replayed = services.create_cash_sale(
                s, tenant_id=tenant_id, register_id=reg.id, cashier_id=cashier,
                idempotency_key=f"edge:{w['id']}", lines=lines, tendered_cents=tendered,
                settings=settings, now=now, occurred_at=made_at, before_commit=check_then_record,
                printed_receipt=printed, prices_before=prices_before, closed_shift_id=closed_shift, hash_extra={"edge_device": device_id},
                actor_device_id=device_id if not settings.demo_identity else None, reporting_group_paths=group_paths,
                away=away)
    except services.DomainError as e:
        s.rollback()
        raise _Quarantine(f"{e.code}: {e}") from None
    if replayed:                       # already applied earlier (e.g. a manager retry): record, don't resell
        check_then_record(s, sale)
        s.commit()
    return sale.id


def _bill_supported(payload: dict) -> None:
    """A bill settled in cash and / or by card is recorded. The rest waits, and says why."""
    rows = payload.get("payments")
    if rows is None:
        raise _Quarantine("bill_not_described: this till's version did not say how the bill was paid; "
                          "review and record it manually")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 50 or not all(isinstance(r, dict) for r in rows):
        raise _Quarantine("invalid payload: payments must contain 1–50 rows")
    if any(r.get("method") == "transfer" for r in rows):
        raise _Quarantine("bill_transfer: part of this bill is an invoice for a bank transfer, which cannot be "
                          "recorded from a till yet; review and record it manually")


def _bill_discounts(payload: dict) -> dict[int, payments.TillDiscount]:
    """Line number -> the discount the till says it gave, held to the rules the till itself gives one by."""
    rows, lines, out = payload.get("discounts"), payload.get("lines"), {}
    if rows is None:
        return out
    if not isinstance(rows, list) or not isinstance(lines, list) or len(rows) > len(lines):
        raise _Quarantine("invalid payload: discounts")
    if any(isinstance(r, list) for r in rows):
        raise _Quarantine("bill_discount: this till's version did not say who gave the discount; "
                          "review and record it manually")
    for r in rows:
        if not isinstance(r, dict):
            raise _Quarantine("invalid payload: discounts")
        no = _integer(r.get("line_no"), "discount line_no", minimum=1, maximum=len(lines))
        reason, text, by, approved_by, name = (r.get(k) for k in ("reason", "text", "by", "approved_by", "name"))
        if (no in out or reason not in services.DISCOUNT_REASONS or not isinstance(by, str) or not 1 <= len(by) <= 64
                or not (text is None or isinstance(text, str) and len(text) <= 140)
                or not (approved_by is None or isinstance(approved_by, str) and 1 <= len(approved_by) <= 64)
                or not (name is None or isinstance(name, str) and 1 <= len(name) <= 40)
                or (reason == "OTHER" and len((text or "").strip()) < 3)):
            raise _Quarantine("invalid payload: discounts")
        out[no] = payments.TillDiscount(_integer(r.get("pct"), "discount pct", minimum=1, maximum=100),
                                        _integer(r.get("discount_cents"), "discount_cents", minimum=0, maximum=MAX_CENTS),
                                        reason, text, by, approved_by, name)
    return out


def _same_discounts(lines, discounts: dict[int, payments.TillDiscount] | None) -> bool:
    """Every line has exactly the discount the till gave, to the cent (a bill's total may hide two differences)."""
    return ({ln.line_no: (ln.discount_pct, ln.discount_cents) for ln in lines if ln.discount_pct}
            == {no: (d.pct, d.cents) for no, d in (discounts or {}).items()})


def _unapproved(s: Session, tenant_id: str, device_id: str, entry_at: datetime | None, payload: dict,
                given: dict[int, payments.TillDiscount], settings) -> dict[int, str]:
    """Discounts that no manager is proven to stand behind though one should: line number -> why. Also one that is
    more than OFFICE lets the product take now: the till may not have heard of it, so a manager looks at it."""
    if settings.demo_identity or not given:
        return {}
    free, limits, out = orders.discount_free_pct(s, tenant_id), discounts.Limits(s, tenant_id), {}
    code = payload.get("register_code")
    place = s.scalar(select(Register.location_id).where(Register.tenant_id == tenant_id, Register.code == code)) if isinstance(code, str) else None
    rows, links = payload["lines"], payload.get("extra_of")
    dish_of = {x[0]: x[1] for x in links if isinstance(x, list) and len(x) == 2 and all(type(i) is int for i in x)} if isinstance(links, list) else {}

    def sold(no: int) -> Product | None:
        row = rows[no - 1] if 1 <= no <= len(rows) else None
        return (s.scalar(select(Product).where(Product.tenant_id == tenant_id, Product.sku == row[0]))
                if isinstance(row, list) and row and isinstance(row[0], str) else None)
    for no, d in given.items():
        p, dish = sold(no), sold(dish_of.get(no, no))           # an extra has the discount of its dish
        alone = (discounts.given_alone(s, tenant_id, place, name=d.name, pct=d.pct, product_id=dish.id, free_pct=free)
                 if dish is not None else d.pct <= free)
        who = None if alone else authority.discount_manager(s, tenant_id=tenant_id, device_id=device_id, version=payload.get("authority_version"),
                                                            entry_at=entry_at, by=d.by, approved_by=d.approved_by)
        most = _most(s, limits, p, place, payload, no, entry_at) if p is not None else discounts.NO_LIMIT
        if d.pct > most:
            out[no] = f"{d.pct} % off line {no}, but this product takes at most {most} %"
        elif not alone and who is None:
            out[no] = (f"{d.pct} % off line {no} is above the limit of {free} % and no manager or owner is proven to have approved it"
                       if d.name is None else f"{d.name} ({d.pct} %) on line {no} needs a manager and none is proven to have approved it")
        else:
            d.approved_by = who             # the proven one; None when nobody had to approve it
    return out


def _most(s: Session, limits: discounts.Limits, p: Product, place: int | None, payload: dict, no: int, at: datetime | None) -> int:
    """The most this line takes: nothing at a time price, by the moment it was put on the bill."""
    held = payload.get("held")
    for row in held if isinstance(held, list) else []:
        if isinstance(row, list) and len(row) == 3 and row[0] == no and isinstance(row[2], str):
            try:
                then = datetime.fromisoformat(row[2])
            except ValueError:
                break
            return 0 if then.tzinfo and catalog.at_time_price(s, p.tenant_id, p.id, place, then, row[1]) else limits.of(p)
    return 0 if catalog.at_time_price(s, p.tenant_id, p.id, place, at) else limits.of(p)


def _check_discounts(s: Session, tenant_id: str, device_id: str, w: dict, payload: dict,
                     discounts: dict[int, payments.TillDiscount], settings,
                     accepted_by: tuple[str, frozenset[int]] | None) -> list[int]:
    """Every discount was given by somebody of this till, and above the limit a manager stands behind it:
    the till's, or the one who accepts it in OFFICE (``accepted_by``: who, and the lines they were shown;
    the limit is read again here, and any other set of lines waits). Returns the lines accepted there."""
    if not settings.demo_identity:
        for d in discounts.values():
            if d.by != payload.get("cashier_id") and not authority.ever_on_till(s, tenant_id, device_id, d.by):
                raise _Quarantine("authority: a discount names a person who was never allowed on this register")
    open_ = _unapproved(s, tenant_id, device_id, _entry_at(w), payload, discounts, settings)
    if open_ and accepted_by is None:
        raise _Quarantine("discount_approval: " + "; ".join(open_.values()))
    if accepted_by is not None and set(open_) != accepted_by[1]:
        raise _Quarantine("discount_approval: the discounts that need approval have changed; reload the list")
    for no in open_:
        discounts[no].approved_by = accepted_by[0]
    return sorted(open_)


def _uuid(value, field: str) -> str:
    try:
        ok = isinstance(value, str) and str(uuid.UUID(value)) == value
    except ValueError:
        ok = False
    if not ok:
        raise _Quarantine(f"invalid payload: {field}")
    return value


def _bill_tenders(s: Session, tenant_id: str, device_id: str, payload: dict, reg: Register, settings, made_at: datetime,
                  total: int, own_drawer: int | None) -> list[payments.TillTender]:
    """What the till says it took, held to the rules the till itself pays by: the tenders make up the
    bill exactly, only cash is rounded and only as the rounding rule gives, change is what was handed
    over minus what was due. The shift of a cash tender must be one the centre opened for this till."""
    out = []
    for r in payload["payments"]:
        method, by = r.get("method"), r.get("by")
        if method not in ("cash", "card") or r.get("status") != "captured":
            raise _Quarantine("invalid payload: a bill payment must be captured cash or card")
        # Nothing is taken only for a bill that is wholly on the house.
        amount = _integer(r.get("amount_cents"), "amount_cents", maximum=MAX_CENTS,
                          minimum=0 if total == 0 and method == "cash" and len(payload["payments"]) == 1 else 1)
        rounding = _integer(r.get("rounding_cents"), "rounding_cents", minimum=-MAX_CENTS, maximum=MAX_CENTS)
        tendered, change = (_integer(r.get(k), k, minimum=0, maximum=MAX_CENTS) for k in ("tendered_cents", "change_cents"))
        if not isinstance(by, str) or not 1 <= len(by) <= 64:
            raise _Quarantine("invalid payload: payment without the person who took it")
        if not settings.demo_identity and by != payload.get("cashier_id") \
                and not authority.ever_on_till(s, tenant_id, device_id, by):
            raise _Quarantine("authority: a payment names a person who was never allowed on this register")
        ref = r.get("provider_ref")
        if ref is not None and (not isinstance(ref, str) or len(ref) > 64):
            raise _Quarantine("invalid payload: provider_ref")
        at = _entry_at(r)
        if at is None or at > made_at + authority.TOLERANCE:
            raise _Quarantine("invalid payload: payment time")
        drawer_id = None
        if method == "cash":
            if tendered - change != amount + rounding:
                raise _Quarantine("cash_mismatch: rounding or change of a cash payment does not add up")
            drawer_id = own_drawer
            if r.get("shift") is not None:
                drawer_id = drawer_sync._opened_by_entry(s, tenant_id, device_id, r["shift"])
            if drawer_id is None:
                raise services.NoOpenDrawer("open this register's cash drawer first")
            if services.get_drawer(s, tenant_id, drawer_id).register_id != reg.id:
                raise _Quarantine("device_binding: a payment belongs to another register's shift")
        elif (rounding, tendered, change) != (0, 0, 0):
            raise _Quarantine("cash_mismatch: a card payment has no rounding or change")
        out.append(payments.TillTender(_uuid(r.get("id"), "payment id"), method, amount, rounding, tendered, change,
                                       drawer_id, ref, by, min(at.astimezone(timezone.utc), made_at)))
    if sum(t.amount for t in out) != total:
        raise _Quarantine(f"payment_mismatch: the payments are {sum(t.amount for t in out)}, the bill is {total}")
    if sum(1 for t in out if t.rounding) > 1:
        raise _Quarantine("cash_mismatch: only the payment that finishes a bill is rounded")
    # The bill's cash is rounded once and as a whole. Without a card the last payment was in cash, so it has to be there.
    cash = sum(t.amount for t in out if t.method == "cash")
    off = round_cash(cash, settings.cash_rounding_step_cents) - cash
    rounded = next((t for t in out if t.rounding), None)
    if (rounded is not None and rounded.rounding != max(off, -rounded.amount)) \
            or (rounded is None and off and all(t.method == "cash" for t in out)):
        raise _Quarantine("cash_mismatch: rounding or change of a cash payment does not add up")
    return out


def _record_bill(s: Session, tenant_id: str, device_id: str, payload: dict, reg: Register, lines: list, late: bool, *,
                 now: datetime, made_at: datetime, settings, total_cents: int, closed_shift_id: int | None, before_commit, **kw):
    """One bill of a till with its tenders. A shift that took part of the cash and is closed at the
    centre changes only on a manager's retry, like every closed shift."""
    order_id = _uuid(payload.get("order_id"), "order_id")
    table = payload.get("table")
    code = table.get("code") if isinstance(table, dict) and table.get("kind") == "table" else None
    if code is not None and not isinstance(code, str):
        raise _Quarantine("invalid payload: table")
    here = closed_shift_id
    if here is None:
        d = services.get_open_drawer(s, tenant_id, reg.id)
        here = d.id if d is not None else None
    tenders = _bill_tenders(s, tenant_id, device_id, payload, reg, settings, made_at, total_cents, here)
    earlier = sorted({t.drawer_id for t in tenders if t.drawer_id not in (None, here)
                      and services.get_drawer(s, tenant_id, t.drawer_id).status != "open"})
    if earlier and not late:
        raise _Quarantine(f"shift_closed: part of this bill was paid in shift #{earlier[0]}, which is already closed at "
                          "the centre; retry adds the payment to that shift")

    def done(sess: Session, sale) -> None:
        before_commit(sess, sale)
        for d_id in earlier:        # the bill's own shift is logged by ``retry``
            by = sess.scalar(select(DeviceInbox.resolved_by).where(DeviceInbox.tenant_id == tenant_id,
                                                                   DeviceInbox.sale_id == sale.id))
            auth.audit(sess, now, "sync.added_to_closed_shift", "ok", tenant_id=tenant_id, staff_id=by, device_id=device_id,
                       detail=json.dumps({"drawer": d_id, "sale": sale.id, "type": "bill_payment"}))

    try:
        return payments.record_till_bill(
            s, tenant_id=tenant_id, register=reg, order_id=order_id, table_code=code, lines=lines, tenders=tenders,
            total_cents=total_cents, settings=settings, now=now, made_at=made_at, closed_shift_id=closed_shift_id,
            before_commit=done, **kw)
    except IntegrityError:
        s.rollback()
        raise _Quarantine("bill_duplicate: the centre already has this bill or one of its payments") from None


class _RefundMismatch(services.DomainError):
    code = "price_mismatch"


def _original_sale(s: Session, tenant_id: str, device_id: str, payload: dict):
    """The central copy of the sale a till's refund belongs to."""
    orig_entry = payload.get("original_entry_id")
    if not orig_entry or not isinstance(orig_entry, str):
        raise _Quarantine("refund of a sale that was not made on this till offline; review manually")
    orig = s.scalar(select(DeviceInbox).where(DeviceInbox.tenant_id == tenant_id, DeviceInbox.entry_id == orig_entry))
    if orig is None:
        raise _Quarantine("the original sale has not been received yet")
    if orig.device_id != device_id or orig.entry_type != "sale":
        raise _Quarantine("device_binding: original sale belongs to another device or is not a sale")
    if orig.status not in ("accepted", "resolved") or not orig.sale_id:
        raise _Quarantine(f"the original sale is {orig.status} (resolve it first, then retry this refund)")
    try:
        return services.get_sale(s, tenant_id, orig.sale_id)
    except services.DomainError as exc:
        raise _Quarantine(f"{exc.code}: {exc}") from None


def _refund_lines(payload: dict, modes: dict[int, str | None], money_only: bool) -> tuple[list, list, list]:
    """(lines to refund, not moved, given up). *Not moved*: the sale took nothing from stock here, so nothing
    can come back. *Given up*: only with ``money_only`` - the centre's own plan of the sale rules out what the
    till said (or the till did not say); without it such a line waits. Both are ``[line_no, quantity, said]``."""
    lines, not_moved, given_up = [], [], []
    for row in _line_rows(payload, "sale_lines"):
        if not isinstance(row, list) or len(row) not in (2, 4):
            raise _Quarantine("invalid payload: malformed refund line")
        no = _integer(row[0], "line_no", minimum=1)
        qty = _integer(row[1], "quantity", minimum=1, maximum=999)
        mode = modes.get(no)
        if len(row) == 2:
            # The legacy format did not say what happened to the item.
            # Only a proven non-stock line can safely be treated as money-only.
            if mode != "none":
                if not money_only:
                    raise _Quarantine("stock disposition missing from legacy refund; original sale needs review")
                given_up.append([no, qty, None])
            disposition, reason = "none", None
        else:
            disposition, reason = row[2], row[3]
            if not isinstance(disposition, str) or disposition not in services.DISPOSITIONS:
                raise _Quarantine("invalid payload: unknown stock disposition")
            if reason is not None and (not isinstance(reason, str) or len(reason) > 200):
                raise _Quarantine("invalid payload: invalid waste reason")
            if disposition != "none" and mode == "none":
                # OFFICE unlinked the product before the sale arrived: it took nothing from stock here,
                # so nothing can come back or be written off. The money is recorded all the same.
                not_moved.append([no, qty, disposition])
                disposition, reason = "none", None
            elif money_only and disposition != "none" and (mode is None or (disposition == "restock" and mode != "item")):
                given_up.append([no, qty, disposition])
                disposition, reason = "none", None
        lines.append(services.RefundLineRequest(no, qty, disposition, reason))
    return lines, not_moved, given_up


def _refund_card(payload: dict, original) -> dict | None:
    """What the till says went back to the card. None = a sale paid without a card."""
    card = payload.get("card")
    if original.payment_method not in ("card", "mixed"):
        if card is not None:
            raise _Quarantine("card_refund_mismatch: the sale was not paid by card")
        return None
    if card is None:
        raise _Quarantine("card_refund_not_described: this till's version did not say what went back to the card; "
                          "review and record it manually")
    if not isinstance(card, dict):
        raise _Quarantine("invalid payload: card")
    out = {"amount": _integer(card.get("amount_cents"), "card amount_cents", minimum=0, maximum=MAX_CENTS)}
    if out["amount"]:
        ref = card.get("provider_ref")
        if ref is not None and (not isinstance(ref, str) or len(ref) > 64):
            raise _Quarantine("invalid payload: provider_ref")
        out |= {"attempt_id": _uuid(card.get("attempt_id"), "attempt_id"),
                "payment_id": _uuid(card.get("payment_id"), "payment_id"), "provider_ref": ref}
    return out


def _check_card(s: Session, tenant_id: str, original, card: dict, total: int) -> None:
    """The money went back to the very charge of this sale, once, and card first as the rule says."""
    services.lock_refunds(s, tenant_id, original.id)
    if card_refunds.open_attempt(s, tenant_id, original.id):
        raise _Quarantine("card_refund_open: the centre is itself sending money of this sale back to the card; "
                          "finish that refund first, then retry")
    charge, amount = card_refunds.till_card_part(s, tenant_id, original, total)
    if card["amount"] != amount:
        raise _Quarantine(f"card_refund_mismatch: the till sent {card['amount']} to the card, by the centre's records "
                          f"it should be {amount}; if an earlier refund of this sale waits, resolve that first")
    if amount and card["payment_id"] != charge:
        raise _Quarantine("card_refund_mismatch: the money went back to another card payment")
    if amount and s.get(CardRefundAttempt, card["attempt_id"]) is not None:
        raise _Quarantine("card_refund_duplicate: the centre already has this card refund")


def _apply_refund(s: Session, *, tenant_id: str, device_id: str, w: dict, payload: dict, settings, now, on_success,
                  late: bool = False, money_only: bool = False) -> str:
    """O3: a refund made on the till is applied to the CENTRAL copy of its
    original sale (found through the sale's journal entry), with idempotency
    key ``edge:<refund entry id>``. Anything that does not match exactly goes
    to the review queue. Returns the refund id."""
    original = _original_sale(s, tenant_id, device_id, payload)
    if payload.get("role") not in services.REFUND_ROLES:
        raise _Quarantine(f"refund role {payload.get('role')!r} is not allowed to refund")
    reg = _entry_register(s, tenant_id, device_id, payload, settings)
    _require_authority(s, tenant_id, device_id, w, payload, settings, now)
    made_at = _made_at(s, tenant_id, reg.location_id, w, settings, now)
    lines, not_moved, given_up = _refund_lines(payload, services.refund_stock_modes(s, tenant_id, original), money_only)
    expected, expected_cash = _expect_money(payload, "cash_paid_cents")
    printed = _printed_refund(payload)
    closed_shift = _closed_shift(s, tenant_id, device_id, w, late)
    card = _refund_card(payload, original)
    key = f"edge:{w['id']}"
    recorded = services._find_refund_by_key(s, tenant_id, key) is not None

    def check_then_record(sess: Session, refund) -> None:
        if refund.total_cents != expected:
            raise _RefundMismatch(f"till refunded {expected}, central sale gives {refund.total_cents}")
        if expected_cash is not None and refund.cash_paid_cents != expected_cash:
            raise _RefundMismatch("till cash payout differs from central refund")
        if card is not None and refund.card_refund_cents != card["amount"]:
            raise _RefundMismatch(f"till sent {card['amount']} to the card, central refund gives {refund.card_refund_cents}")
        if card is not None and card["amount"] and not recorded:
            card_refunds.till_attempt(sess, refund, attempt_id=card["attempt_id"], payment_id=card["payment_id"],
                                      provider_ref=card["provider_ref"], now=now)
        on_success(sess, refund.id)
        if not_moved:
            auth.audit(sess, now, "sync.refund_without_stock", "ok", tenant_id=tenant_id, device_id=device_id,
                       detail=json.dumps({"seq": int(w["seq"]), "refund": refund.id, "lines": not_moved}))
        if given_up:
            by = sess.scalar(select(DeviceInbox.resolved_by).where(DeviceInbox.tenant_id == tenant_id, DeviceInbox.entry_id == w["id"]))
            auth.audit(sess, now, "sync.refund_money_only", "ok", tenant_id=tenant_id, device_id=device_id, staff_id=by,
                       detail=json.dumps({"seq": int(w["seq"]), "refund": refund.id, "lines": given_up}))

    try:
        if card is not None and not recorded:
            _check_card(s, tenant_id, original, card, expected)
        refund, replayed = services.create_cash_refund(
            s, tenant_id=tenant_id, register_id=reg.id, cashier_id=str(payload.get("cashier_id") or "edge")[:64],
            role=payload["role"], sale_id=original.id, idempotency_key=key, lines=lines,
            method=original.payment_method if card is not None else "cash", card_cents=card["amount"] if card is not None else None,
            reason=str(payload.get("reason") or "offline refund")[:200], settings=settings, now=now, occurred_at=made_at,
            approved_by=str(payload.get("approved_by") or "")[:64] or None, before_commit=check_then_record,
            printed_label=printed, closed_shift_id=closed_shift,
            actor_device_id=device_id if not settings.demo_identity else None)
    except services.DomainError as e:
        s.rollback()
        raise _Quarantine(f"{e.code}: {e}") from None
    if replayed:                       # applied earlier (e.g. manager retry): record, never refund twice
        try:
            check_then_record(s, refund)
        except _RefundMismatch as e:
            s.rollback()
            raise _Quarantine(f"{e.code}: {e}") from None
        s.commit()
    return refund.id


# ------------------------------------------------------------------ ingest


def ingest(s: Session, *, tenant_id: str, device_id: str, items: list[Item], settings, now: datetime) -> dict:
    results = []
    for it in sorted(items, key=lambda i: int(i.entry.get("seq", 0))):
        r = _ingest_one(s, tenant_id, device_id, it, settings, now)
        results.append(r)
        if r["status"] in TERMINAL_STOP:
            break
    cur = s.scalar(select(DeviceCursor).where(DeviceCursor.tenant_id == tenant_id, DeviceCursor.device_id == device_id))
    s.commit()
    return {"device_id": device_id, "acked_through": cur.last_seq if cur else 0, "results": results}


def _ingest_one(s: Session, tenant_id: str, device_id: str, it: Item, settings, now: datetime) -> dict:
    w = it.entry
    seq = int(w["seq"])
    out = {"seq": seq, "entry_id": w.get("id")}
    cur = _lock_cursor(s, tenant_id, device_id, now)
    last_hash = cur.last_hash
    if seq <= cur.last_seq:
        prior = s.scalar(select(DeviceInbox).where(DeviceInbox.tenant_id == tenant_id,
                                                   DeviceInbox.device_id == device_id, DeviceInbox.seq == seq))
        s.rollback()
        if (prior is not None and prior.entry_hash == w.get("hash")
                and prior.payload_hash == it.payload_hash and _sha(it.payload) == it.payload_hash):
            return {**out, "status": "duplicate", "server_status": prior.status, "sale_id": prior.sale_id}
        _audit(s, now, tenant_id, device_id, "sync.conflict", {"seq": seq, "entry": w.get("id")})
        s.commit()
        return {**out, "status": "conflict", "reason": "this seq was already received with different content"}
    if seq != cur.last_seq + 1:
        expected = cur.last_seq + 1                         # read before rollback expires the row
        s.rollback()
        return {**out, "status": "gap", "reason": f"expected seq {expected}"}
    problem = None
    if w.get("stream") != f"device:{device_id}":
        problem = "entry belongs to another stream"
    elif w.get("prev_hash") != last_hash:
        problem = "prev_hash does not link to the last received entry"
    elif not wire_hash_ok(w):
        problem = "entry hash does not match its content"
    elif _sha(it.payload) != it.payload_hash:
        problem = "payload hash mismatch"
    if problem:
        s.rollback()
        _audit(s, now, tenant_id, device_id, "sync.chain_broken", {"seq": seq, "problem": problem})
        s.commit()
        return {**out, "status": "chain_broken", "reason": problem}

    def record(sess: Session, status: str, sale_id: str | None, reason: str | None) -> None:
        c = sess.scalar(select(DeviceCursor).where(DeviceCursor.tenant_id == tenant_id,
                                                   DeviceCursor.device_id == device_id))
        c.last_seq, c.last_hash, c.updated_at = seq, w["hash"], now
        sess.add(DeviceInbox(tenant_id=tenant_id, device_id=device_id, seq=seq, entry_id=w["id"],
                             entry_type=w["type"], entry_hash=w["hash"], payload=it.payload,
                             payload_hash=it.payload_hash, status=status, reason=reason, sale_id=sale_id,
                             entry_at=_entry_at(w), received_at=now))

    try:
        payload = json.loads(it.payload)
        sale_id = _apply(s, tenant_id=tenant_id, device_id=device_id, w=w, payload=payload, settings=settings,
                         now=now, on_success=lambda sess, sid: record(sess, "accepted", sid, None))
        return {**out, "status": "accepted", "sale_id": sale_id}
    except (_Quarantine, ValueError, KeyError, TypeError) as e:
        s.rollback()
        reason = str(e)[:300] if isinstance(e, _Quarantine) else f"invalid payload: {type(e).__name__}"
        again = _lock_cursor(s, tenant_id, device_id, now)   # re-take the lock after rollback
        if again.last_seq != seq - 1:                       # a parallel push of this device moved on
            s.rollback()
            return {**out, "status": "gap", "reason": f"expected seq {again.last_seq + 1}"}
        record(s, "quarantined", None, reason)
        s.commit()
        return {**out, "status": "quarantined", "reason": reason}


# --------------------------------------------------------------- quarantine


def _review_scope(query, tenant_id: str, location_ids: frozenset[int | None] | None):
    """Location-limited office managers review only their own enrolled devices.
    Never derive scope from an untrusted payload. Unknown/legacy devices are
    visible only to a tenant-wide manager or owner. Revoked devices retain their
    location so outstanding entries remain visible for investigation."""
    if location_ids is None:
        return query
    return query.where(DeviceInbox.device_id.in_(select(Device.id).where(
        Device.tenant_id == tenant_id, Device.location_id.in_(location_ids))))


def review_payload(row: DeviceInbox) -> dict:
    """A quarantined payload may be malformed; the original bytes stay intact."""
    def invalid_constant(value):
        raise ValueError(f"non-JSON constant {value}")

    try:
        payload = json.loads(row.payload, parse_constant=invalid_constant)
        json.dumps(payload, allow_nan=False, ensure_ascii=False).encode("utf-8")  # JSON-safe UI
    except (ValueError, TypeError, RecursionError):
        return {}
    return payload if isinstance(payload, dict) else {}


_DRAWER_CASH = {"drawer_open": "opening_float_cents", "cash_move": "amount_cents", "drawer_close": "counted_cents"}


def money_claim(row: DeviceInbox) -> dict:
    """Device assertions only, never ledger evidence. Unknown is not zero.
    Bound the display to integers that retain precision in the browser."""
    payload = review_payload(row)
    fields = payload.get("expect")
    if row.entry_type in _DRAWER_CASH:
        fields = payload
    if not isinstance(fields, dict):
        fields = {}

    def cents(key):
        value = fields.get(key)
        return value if type(value) is int and 0 <= value <= 2**53 - 1 else None

    cash_key = {"sale": "cash_due_cents", "refund": "cash_paid_cents", **_DRAWER_CASH}.get(row.entry_type)
    return {"claimed_total_cents": cents("total_cents"),
            "claimed_cash_cents": cents(cash_key) if cash_key else None}


def dismissed_money(row: DeviceInbox) -> bool:
    return row.status == "dismissed" and row.entry_type in MONEY_TYPES


def current_money_review_counts(s: Session, tenant_id: str, location_id: int, *,
                                include_unassigned: bool = False) -> dict:
    """Live exceptions, not evidence of a particular business date or cash sum.

    Only actual device enrollment can associate a claim with a location.
    Unassigned devices are visible only to a tenant-wide office principal.
    Do not infer either the register or the business date from journal claims.
    """
    query = select(func.count()).select_from(DeviceInbox).where(
        DeviceInbox.tenant_id == tenant_id, DeviceInbox.entry_type.in_(MONEY_TYPES),
        DeviceInbox.status.in_(("quarantined", "dismissed")))
    location_count = s.scalar(_review_scope(query, tenant_id, frozenset({location_id})))
    unassigned = None
    if include_unassigned:
        known = select(Device.id).where(Device.tenant_id == tenant_id)
        unassigned = s.scalar(query.where(~DeviceInbox.device_id.in_(known)))
    return {"location_count": location_count, "unassigned_count": unassigned}


SILENT_AFTER = timedelta(minutes=15)      # a till with its own database reports every 5 minutes


def silent_tills(s: Session, tenant_id: str, last: date, now: datetime, settings, location_ids=None,
                 register_id: int | None = None) -> list[dict]:
    """F211: tills with their own database that have not been in touch since business day ``last`` ended (or for a
    quarter of an hour while it goes on). What they sold meanwhile is in no sum here and the centre cannot know of it.

    Contact is proof of being in touch, not of every entry: one the centre refused is counted in ``quarantine``.
    A revoked till is not waited for, it can deliver nothing."""
    ends = datetime.combine(last + timedelta(days=1), time(settings.business_day_cutoff_hour), tzinfo=ZoneInfo(settings.business_timezone))
    q = (select(Device, Location.name).join(Location, Location.id == Device.location_id)
         .where(Device.tenant_id == tenant_id, Device.revoked_at.is_(None), Device.register_id.is_not(None), Device.created_at < ends,
                or_(Device.last_seen_at.is_(None), Device.last_seen_at < min(ends, now - SILENT_AFTER)),
                # only a till's own node is given a signed list of who may work on it
                exists().where(PermissionSnapshot.tenant_id == tenant_id, PermissionSnapshot.device_id == Device.id)))
    if location_ids is not None:
        q = q.where(Device.location_id.in_(location_ids))
    if register_id is not None:
        q = q.where(Device.register_id == register_id)
    return [{"name": d.name, "place": place, "last_seen_at": d.last_seen_at.isoformat() if d.last_seen_at else None}
            for d, place in s.execute(q.order_by(Location.name, Device.name, Device.id))]


def quarantine(s: Session, tenant_id: str, *,
               location_ids: frozenset[int | None] | None = None,
               include_dismissed: bool = False) -> list[DeviceInbox]:
    status = DeviceInbox.status == "quarantined"
    if include_dismissed:
        status = or_(status, and_(DeviceInbox.status == "dismissed",
                                  DeviceInbox.entry_type.in_(MONEY_TYPES)))
    q = select(DeviceInbox).where(DeviceInbox.tenant_id == tenant_id, status)
    return list(s.scalars(_review_scope(q, tenant_id, location_ids)
                          .order_by(DeviceInbox.device_id, DeviceInbox.seq)))


def _locked_row(s: Session, tenant_id: str, row_id: int,
                location_ids: frozenset[int | None] | None) -> DeviceInbox:
    q = select(DeviceInbox).where(DeviceInbox.id == row_id, DeviceInbox.tenant_id == tenant_id)
    row = s.scalar(_review_scope(q, tenant_id, location_ids)
                   .with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise services.NotFound("quarantine entry not found")
    if row.status != "quarantined":
        raise services.Conflict(f"entry is already {row.status}")
    return row


OLDER_PRICE_STEPS = 50       # how many past price changes of the sold products are tried, newest first


def older_price(s: Session, row: DeviceInbox) -> dict | None:
    """Proof, from the centre's own approved prices only, that the till charged
    the prices it had before a change reached it. For each approval that applied
    when the sale was made: what did a till sell at that had not heard of it?
    None = the total is right, nothing gives it exactly, or two different sets
    of prices do (then nobody can tell what the customer paid per product)."""
    if row.entry_type != "sale" or row.entry_at is None:
        return None
    payload = review_payload(row)
    lines, fields = payload.get("lines"), payload.get("expect")
    charged = fields.get("total_cents") if isinstance(fields, dict) else None
    bill = payload.get("kind") == "bill"
    try:
        off = _bill_discounts(payload) if bill else {}
    except _Quarantine:
        return None
    if (bill and not isinstance(payload.get("payments"), list)
            or type(charged) is not int or not isinstance(lines, list) or not 1 <= len(lines) <= 200
            or not all(isinstance(x, list) and len(x) in (2, 3) and isinstance(x[0], str)
                       and all(type(n) is int for n in x[1:]) for x in lines)):
        return None
    code = payload.get("register_code")
    place = s.scalar(select(Location).join(Register, Register.location_id == Location.id).where(
        Register.tenant_id == row.tenant_id, Register.code == code)) if isinstance(code, str) else None
    goods = {p.sku: p for p in s.scalars(select(Product).where(
        Product.tenant_id == row.tenant_id, Product.sku.in_({x[0] for x in lines})))}
    if place is None or any(x[0] not in goods for x in lines):
        return None
    at = min(row.entry_at, row.received_at)
    try:
        held = _held_prices(s, row.tenant_id, place.id, payload, at)
        parts = _combo_rows(payload, len(lines))
    except _Quarantine:
        return None
    together = combos.groups_in([parts.get(no) for no in range(1, len(lines) + 1)])
    cost = {v.id: v.price_cents for v in s.scalars(select(ComboVersion).where(
        ComboVersion.tenant_id == row.tenant_id, ComboVersion.id.in_({p.version_id for p in parts.values()})))} if parts else {}
    if any(p.version_id not in cost for p in parts.values()):
        return None
    fixed = {x[0] for i, x in enumerate(lines, start=1) if len(x) == 2 and i not in held}

    def units(before: datetime | None) -> list[int | None]:
        now_at = {sku: catalog.resolve(s, row.tenant_id, goods[sku], place.id, at, before=before)[0] for sku in fixed}
        return [held[i][0] if i in held else x[2] if len(x) == 3 else now_at[x[0]] for i, x in enumerate(lines, start=1)]

    def taken_off(prices) -> list[int]:
        out = [services.discount_cents(u * x[1], off[no].pct) if no in off else 0
               for no, (u, x) in enumerate(zip(prices, lines), start=1)]
        for at_ in together.values():
            try:
                each = combos.shares([(goods[lines[i][0]].id, prices[i]) for i in at_], cost[parts[at_[0] + 1].version_id])
            except combos.ComboRefused:
                each = [-1] * len(at_)                       # with these prices nobody could have sold it
            for i, cents in zip(at_, each):
                out[i] = cents * lines[i][1]
        return out

    said = [off[no].cents if no in off else parts[no].off_cents * lines[no - 1][1] if no in parts else 0
            for no in range(1, len(lines) + 1)]

    def total(prices) -> int | None:
        return None if None in prices else sum(u * x[1] for u, x in zip(prices, lines)) - sum(taken_off(prices))

    def proves(prices) -> bool:
        return total(prices) == charged and taken_off(prices) == said

    central = units(None)
    if proves(central):
        return None
    changes = s.scalars(select(PriceVersion.decided_at).where(
        PriceVersion.tenant_id == row.tenant_id, PriceVersion.product_id.in_([goods[x].id for x in fixed]),
        PriceVersion.status == "approved", PriceVersion.valid_from <= at, PriceVersion.valid_from != catalog.LEGACY_FROM,
        or_(PriceVersion.price_list_id.is_(None), PriceVersion.price_list_id == place.price_list_id))
        .distinct().order_by(PriceVersion.decided_at.desc()).limit(OLDER_PRICE_STEPS)).all()
    rows = time_prices.load(s, row.tenant_id, [goods[x].id for x in fixed])
    if heard := {t for v in rows.values() for t in time_prices.news(v, at)}:
        changes = sorted({*changes, *heard}, reverse=True)[:OLDER_PRICE_STEPS]
    found = None
    for before in changes:
        prices = units(before)
        if not proves(prices):
            continue
        if found is not None and prices != found[1]:
            return None
        found = found or (before, prices)
    if found is None:
        return None
    return {"replaced_at": found[0], "charged_cents": charged, "central_cents": total(central),
            "lines": [{"sku": x[0], "name": goods[x[0]].name, "quantity": x[1], "charged_unit_cents": u, "central_unit_cents": c}
                      for x, u, c in zip(lines, found[1], central)]}


def accept_older_price(s: Session, *, tenant_id: str, row_id: int, actor: str, replaced_at: datetime, settings, now: datetime,
                       location_ids: frozenset[int | None] | None = None) -> DeviceInbox:
    """A manager confirms the proof shown to them (``replaced_at`` names it).
    Every other check of a normal retry still applies."""
    proof = older_price(s, _locked_row(s, tenant_id, row_id, location_ids))
    if proof is None or proof["replaced_at"] != replaced_at:
        s.rollback()
        raise services.Conflict("the till's total is not proved by an earlier approved price; reload the list")
    return retry(s, tenant_id=tenant_id, row_id=row_id, actor=actor, settings=settings, now=now, location_ids=location_ids,
                 prices_before=replaced_at)


def money_only(s: Session, row: DeviceInbox) -> dict | None:
    """What a manager may accept as money only: a refund whose goods the centre can never move as the till
    said, because its own plan of the sale is fixed and rules it out. None = nothing to give up: a normal
    retry decides, and a disposition that is possible is never taken away."""
    if row.entry_type != "refund":
        return None
    payload = review_payload(row)
    try:
        sale = _original_sale(s, row.tenant_id, row.device_id, payload)
        modes = services.refund_stock_modes(s, row.tenant_id, sale)
        given_up = _refund_lines(payload, modes, True)[2]
    except _Quarantine:
        return None
    names = {ln.line_no: ln.name for ln in sale.lines}
    if not given_up or any(no not in names for no, _, _ in given_up):
        return None
    return {"lines": [{"name": names[no], "quantity": qty, "said": said, "sold_as": modes.get(no)} for no, qty, said in given_up]}


def accept_money_only(s: Session, *, tenant_id: str, row_id: int, actor: str, settings, now: datetime,
                      location_ids: frozenset[int | None] | None = None) -> DeviceInbox:
    """A manager records the refund's money; stock stays as it is for the lines shown (``money_only``), the
    others move as the till said. The entry and the plan of the sale never change, so neither does what was
    shown. Every other check of a normal retry still applies."""
    if money_only(s, _locked_row(s, tenant_id, row_id, location_ids)) is None:
        s.rollback()
        raise services.Conflict("this entry has no goods to leave out of stock; reload the list")
    return retry(s, tenant_id=tenant_id, row_id=row_id, actor=actor, settings=settings, now=now, location_ids=location_ids,
                 without_goods=True)


def open_discounts(s: Session, row: DeviceInbox, settings) -> dict | None:
    """The discounts of a waiting bill that need a manager's word, as the till described them.
    ``proof`` names exactly this entry, limit and set of lines: an approval holds for nothing else."""
    if row.entry_type != "sale" or row.entry_at is None:
        return None
    payload = review_payload(row)
    try:
        if payload.get("kind") != "bill":
            return None
        given = _bill_discounts(payload)
        waits = _unapproved(s, row.tenant_id, row.device_id, row.entry_at, payload, given, settings)
        sold = {no: payload["lines"][no - 1] for no in waits}
        if not waits or not all(isinstance(x, list) and len(x) in (2, 3) and isinstance(x[0], str) and type(x[1]) is int
                                for x in sold.values()):
            return None
    except _Quarantine:
        return None
    goods = dict(s.execute(select(Product.sku, Product.name).where(
        Product.tenant_id == row.tenant_id, Product.sku.in_({x[0] for x in sold.values()}))).all())
    people = dict(s.execute(select(Staff.id, Staff.display_name).where(
        Staff.tenant_id == row.tenant_id, Staff.id.in_({given[no].by for no in waits}))).all())
    limit, limits = orders.discount_free_pct(s, row.tenant_id), discounts.Limits(s, row.tenant_id)
    known = {p.sku: p for p in s.scalars(select(Product).where(Product.tenant_id == row.tenant_id, Product.sku.in_({x[0] for x in sold.values()})))}
    place = s.scalar(select(Register.location_id).where(Register.tenant_id == row.tenant_id, Register.code == payload.get("register_code")))
    most = {no: _most(s, limits, known[x[0]], place, payload, no, row.entry_at) for no, x in sold.items() if x[0] in known}
    over = {no: most[no] for no in waits if given[no].pct > most.get(no, discounts.NO_LIMIT)}
    shown = [[no, given[no].pct, given[no].cents, *([over[no]] if no in over else [])] for no in sorted(waits)]
    proof = hashlib.sha256(json.dumps([row.entry_id, row.payload_hash, limit, shown]).encode()).hexdigest()
    return {"limit_pct": limit, "proof": proof,
            "lines": [{"line_no": no, "name": goods.get(sold[no][0], sold[no][0]), "quantity": sold[no][1], "pct": given[no].pct,
                       "discount_cents": given[no].cents, "reason_code": given[no].reason, "reason_text": given[no].text,
                       **({"discount_name": given[no].name} if given[no].name else {}),
                       **({"takes_at_most_pct": over[no]} if no in over else {}), "given_by": people.get(given[no].by)} for no in sorted(waits)]}


class DiscountsChanged(services.Conflict):
    code = "discounts_changed"


def accept_discounts(s: Session, *, tenant_id: str, row_id: int, actor: str, proof: str, settings, now: datetime,
                     replaced_at: datetime | None = None, location_ids: frozenset[int | None] | None = None) -> DeviceInbox:
    """A manager approves, afterwards and in their own name, the discounts shown to them (``proof``, from
    ``open_discounts``) and no others. ``replaced_at``: the older price shown with them (``older_price``). Every other check of a normal retry still applies."""
    row = _locked_row(s, tenant_id, row_id, location_ids)
    older = older_price(s, row) if replaced_at is not None else None
    waits = open_discounts(s, row, settings)
    if waits is None or waits["proof"] != proof or (older["replaced_at"] if older else None) != replaced_at:
        s.rollback()
        raise DiscountsChanged("the discounts to approve are not the ones that were shown; reload the list")
    return retry(s, tenant_id=tenant_id, row_id=row_id, actor=actor, settings=settings, now=now, location_ids=location_ids,
                 prices_before=replaced_at, discount_lines=frozenset(x["line_no"] for x in waits["lines"]))


def retry(s: Session, *, tenant_id: str, row_id: int, actor: str, settings, now: datetime,
          location_ids: frozenset[int | None] | None = None, prices_before: datetime | None = None,
          without_goods: bool = False, discount_lines: frozenset[int] | None = None) -> DeviceInbox:
    """Apply a quarantined entry again (after fixing the cause, e.g. opening
    the drawer or adding the product). Same idempotency key: never sells twice.
    It is recorded in the shift it was made in, also when that one is closed."""
    row = _locked_row(s, tenant_id, row_id, location_ids)
    w = {"id": row.entry_id, "type": row.entry_type, "seq": row.seq,
         "at": row.entry_at.isoformat() if row.entry_at else None}

    shift = own_shift(s, tenant_id, row.device_id, row.seq) if row.entry_type in MONEY_TYPES else None
    closed = shift.id if shift is not None and shift.status != "open" else None

    note = "discount accepted" if discount_lines else "older price accepted" if prices_before else "accepted as money only" if without_goods else "applied on retry"

    def done(sess: Session, sale_id: str) -> None:
        if closed is not None:
            auth.audit(sess, now, "sync.added_to_closed_shift", "ok", tenant_id=tenant_id, staff_id=actor,
                       device_id=row.device_id, detail=json.dumps({"drawer": closed, "seq": row.seq, "type": row.entry_type}))
        r = sess.get(DeviceInbox, row.id)
        r.status, r.sale_id, r.resolved_by, r.resolved_at, r.resolution_note = \
            "resolved", sale_id, actor, now, note

    try:
        _apply(s, tenant_id=tenant_id, device_id=row.device_id, w=w, payload=json.loads(row.payload),
               settings=settings, now=now, on_success=done, prices_before=prices_before, late=True,
               money_only=without_goods, discounts_by=(actor, discount_lines) if discount_lines else None)
    except _Quarantine as e:
        s.rollback()
        raise services.Conflict(f"still cannot be applied: {e}") from None
    return s.get(DeviceInbox, row_id)


def dismiss(s: Session, *, tenant_id: str, row_id: int, actor: str, note: str, now: datetime,
            location_ids: frozenset[int | None] | None = None) -> DeviceInbox:
    if len(note.strip()) < 5:
        raise services.DomainError("a reason (at least 5 characters) is required")
    row = _locked_row(s, tenant_id, row_id, location_ids)
    row.status, row.resolved_by, row.resolved_at, row.resolution_note = "dismissed", actor, now, note.strip()[:300]
    auth.audit(s, now, "sync.quarantine_dismissed", "ok", tenant_id=tenant_id, staff_id=actor,
               detail=json.dumps({"device": row.device_id, "seq": row.seq, "note": note[:200]}))
    s.commit()
    return row
