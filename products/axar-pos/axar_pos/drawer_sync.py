"""#81 / #252: a till's shift (cash drawer) reaches the centre with its sales.

EDGE: opening, cash in / out and closing each append a journal entry in the
transaction that changes the drawer (``hook``), so they travel in the same strict
order as the sales between them. The later entries name the opening entry.

CENTRAL (``apply``, called by ``sync``): the opening opens this register's drawer
at the till's own time; the rest acts on exactly the drawer that opening made.

- The drawer was already opened at the centre by hand: the opening is joined to it
  only if the float is the same and nothing has happened in it yet. Any other open
  drawer makes the opening wait for a manager; two are never open at once.
- Closing records what was counted. What was expected is always recomputed from the
  centre's own ledger; if the till expected something else (a sale of this shift
  waits for review), the drawer's note says so. The close does not wait for that:
  an open shift would take in the next day's sales.
"""

from __future__ import annotations

from sqlalchemy import String, cast, select
from sqlalchemy.orm import Session

from . import journal, services
from .models import Device, DeviceInbox, DrawerSession
from .money import format_eur

OPEN, MOVE, CLOSE = "drawer_open", "cash_move", "drawer_close"
TYPES = (OPEN, MOVE, CLOSE)
MAX_CENTS = 100_000_000


# ---------------------------------------------------------------------- edge


def hook(settings, entry_type: str, *, actor: str, now, approved_by=None):
    """``before_commit`` for the drawer services; None at the centre."""
    if not settings.edge_device_id:
        return None

    def write(s: Session, row) -> None:
        moved = entry_type == MOVE
        drawer = services.get_drawer(s, row.tenant_id, row.drawer_session_id) if moved else row
        payload = {"register_code": drawer.register.code, "cashier_id": actor, "local_time": now.isoformat()}
        if entry_type == OPEN:
            payload["opening_float_cents"] = row.opening_float_cents
        else:
            payload["drawer_entry_id"] = journal.entry_id_for(s, row.tenant_id, settings, str(drawer.id), OPEN)
            payload["approved_by"] = approved_by() if approved_by is not None else None
        if moved:
            payload.update(direction=row.direction, amount_cents=row.amount_cents, reason_code=row.reason_code,
                           reason_text=row.reason_text)
        if entry_type == CLOSE:
            payload.update(counted_cents=row.counted_cents, note=row.note,
                           expect={"expected_cents": row.expected_cents, "variance_cents": row.variance_cents})
        journal.record(s, settings, tenant_id=row.tenant_id, register_id=drawer.register_id, entry_type=entry_type,
                       entity_id=str(row.id), summary=journal.drawer_summary(entry_type, row), payload=payload, now=now)
    return write


# ------------------------------------------------------------------- central


def needs_manager(entry_type: str, payload: dict) -> bool:
    """The same two operations that need a manager on the till itself."""
    if entry_type == MOVE:
        return payload.get("direction") != "in"
    return entry_type == CLOSE and _variance(payload) != 0


def _variance(payload: dict) -> int:
    from . import sync

    fields = payload.get("expect")
    if not isinstance(fields, dict):
        raise sync._Quarantine("invalid payload: expect must be an object")
    counted = sync._integer(payload.get("counted_cents"), "counted_cents", minimum=0, maximum=MAX_CENTS)
    expected = sync._integer(fields.get("expected_cents"), "expected_cents", minimum=-MAX_CENTS, maximum=2**53)
    if fields.get("variance_cents") != counted - expected:
        raise sync._Quarantine("invalid payload: variance is not counted minus expected")
    return counted - expected


def _text(payload: dict, field: str, limit: int, *, optional: bool = False) -> str | None:
    from . import sync

    value = payload.get(field)
    if value is None and optional:
        return None
    if not isinstance(value, str) or len(value) > limit or not (value.strip() or optional):
        raise sync._Quarantine(f"invalid payload: {field}")
    return value


def _opened_by_entry(s: Session, tenant_id: str, device_id: str, entry_id) -> int:
    from . import sync

    row = s.scalar(select(DeviceInbox).where(DeviceInbox.tenant_id == tenant_id, DeviceInbox.device_id == device_id,
                                             DeviceInbox.entry_type == OPEN, DeviceInbox.entry_id == entry_id)) \
        if isinstance(entry_id, str) else None
    if row is None:
        raise sync._Quarantine("shift_unknown: the centre has no opening of this shift from this till")
    if row.status not in ("accepted", "resolved") or not row.sale_id:
        raise sync._Quarantine(f"shift_not_opened: the opening of this shift is {row.status} "
                               "(resolve it first, then retry this entry)")
    return int(row.sale_id)


def stranded(s: Session, tenant_id: str, drawer_ids) -> set[int]:
    """Of these drawers, the open ones whose till will never close them: the shift came
    from a till's journal and that device is revoked (lost, broken or set up again).
    A revoked device never becomes active again and nothing more is taken from it."""
    return {int(x) for x in s.scalars(
        select(DeviceInbox.sale_id)
        .join(Device, (Device.id == DeviceInbox.device_id) & (Device.tenant_id == DeviceInbox.tenant_id))
        .where(DeviceInbox.tenant_id == tenant_id, DeviceInbox.entry_type == OPEN,
               DeviceInbox.status.in_(("accepted", "resolved")), Device.revoked_at.is_not(None),
               DeviceInbox.sale_id.in_(select(cast(DrawerSession.id, String)).where(
                   DrawerSession.tenant_id == tenant_id, DrawerSession.status == "open",
                   DrawerSession.id.in_(drawer_ids)))))}


def _join(s: Session, tenant_id: str, register_id: int, float_cents: int) -> DrawerSession | None:
    """The drawer opened at the centre by hand for this same shift, if there is one."""
    from . import sync

    d = s.scalar(select(DrawerSession).where(
        DrawerSession.tenant_id == tenant_id, DrawerSession.register_id == register_id,
        DrawerSession.status == "open").with_for_update(of=DrawerSession)
        .execution_options(populate_existing=True))
    if d is None:
        return None
    used = d.sale_count or d.refund_count or d.cash_in_cents or d.cash_out_cents
    taken = s.scalar(select(DeviceInbox.id).where(DeviceInbox.tenant_id == tenant_id, DeviceInbox.entry_type == OPEN,
                                                  DeviceInbox.sale_id == str(d.id)).limit(1))
    if used or taken is not None or d.opening_float_cents != float_cents:
        raise sync._Quarantine(f"drawer_already_open: shift #{d.id} of this register is still open at the centre; "
                               "close it first, then retry")
    return d


def apply(s: Session, *, tenant_id: str, device_id: str, w: dict, payload: dict, settings, now, on_success,
          late: bool = False) -> str:
    """Apply one entry; the inbox row is written in the same transaction."""
    from . import sync

    reg = sync._entry_register(s, tenant_id, device_id, payload, settings)
    sync._require_authority(s, tenant_id, device_id, w, payload, settings, now)
    made_at = sync._made_at(s, tenant_id, reg.location_id, w, settings, now)
    actor = str(payload.get("cashier_id") or "edge")[:64]
    done = []

    def commit_with(sess: Session, row) -> None:
        on_success(sess, str(row.id))
        done.append(str(row.id))

    try:
        if w["type"] == OPEN:
            cents = sync._integer(payload.get("opening_float_cents"), "opening_float_cents", minimum=0,
                                  maximum=MAX_CENTS)
            joined = _join(s, tenant_id, reg.id, cents)
            if joined is None:
                services.open_drawer(s, tenant_id, reg.id, actor, cents, made_at, before_commit=commit_with)
            else:
                commit_with(s, joined)
                s.commit()
            return done[0]
        drawer_id = _opened_by_entry(s, tenant_id, device_id, payload.get("drawer_entry_id"))
        if w["type"] == MOVE:
            closed = services.get_drawer(s, tenant_id, drawer_id).status != "open"
            if closed and not late:
                raise sync._Quarantine(f"shift_closed: shift #{drawer_id} of this entry is already closed at the centre; "
                                       "retry adds the entry to that shift")
            amount = sync._integer(payload.get("amount_cents"), "amount_cents", minimum=1, maximum=MAX_CENTS)
            row = services.record_cash_movement(
                s, tenant_id, drawer_id, direction=payload.get("direction"), amount_cents=amount,
                reason_code=_text(payload, "reason_code", 32), reason_text=_text(payload, "reason_text", 300),
                actor=actor, idempotency_key=f"edge:{w['id']}", now=made_at, before_commit=commit_with,
                closed_shift=closed)
            if not done:                    # already recorded earlier: only say so
                commit_with(s, row)
                s.commit()
            return done[0]
        _close(s, tenant_id, drawer_id, payload, actor, made_at, commit_with)
        return done[0]
    except services.DomainError as e:
        s.rollback()
        raise sync._Quarantine(f"{e.code}: {e}") from None


def _close(s: Session, tenant_id: str, drawer_id: int, payload: dict, actor: str, made_at, commit_with) -> None:
    variance = _variance(payload)               # also checks counted_cents
    counted = payload["counted_cents"]
    note = _text(payload, "note", 500, optional=True)

    def explain(sess: Session, d: DrawerSession) -> None:
        if d.expected_cents != counted - variance:
            differs = (f"Kassa järgi pidi sahtlis olema {format_eur(counted - variance)}, "
                       f"keskserveri järgi {format_eur(d.expected_cents)}. Vaata kontoris „Ootel kassakirjed“.")
            d.note = f"{d.note} · {differs}" if d.note else differs
        commit_with(sess, d)

    services.close_drawer(s, tenant_id, drawer_id, actor, counted, note, made_at, before_commit=explain)
