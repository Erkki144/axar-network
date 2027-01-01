"""Offline limit (ADR-0012 §6, owner decision 2026-11-25): a till may sell
without the central server for at most ``offline_limit_hours`` (1-72, set by a
manager in the POS settings; default and maximum 72).

- CENTRAL keeps the setting (``pos_settings``) and returns it in every sync
  answer, so the till always works with the current value.
- EDGE records each successful contact (``edge_sync_state``). When nothing is
  pending, the sync agent still checks in, which renews the contact.
- Every new sale or refund on the till goes through ``guard``: past the limit,
  or with the clock set back, it is refused. Nothing already sold is touched;
  the queue syncs as soon as the connection is back, and that contact lifts
  the block.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from . import auth
from .models import EdgeSyncState, PosSettings, SyncOutbox
from .services import DomainError

MAX_OFFLINE_HOURS = 72
DEFAULT_OFFLINE_HOURS = 72
CLOCK_TOLERANCE = timedelta(minutes=5)
REVOKED = -1                                 # ``EdgeSyncState.offline_limit_hours``: the centre said this till is revoked
REVOKED_TEXT = "a manager revoked this till; it can no longer sell or refund"
OVERDUE_AFTER = timedelta(hours=1)           # a sale normally reaches the centre in seconds


class OfflineLimitExceeded(DomainError):
    status_code = 423
    code = "offline_limit_exceeded"


class TillRevoked(DomainError):
    status_code = 423
    code = "till_revoked"


class ClockMovedBack(DomainError):
    status_code = 423
    code = "clock_moved_back"


# ------------------------------------------------------------------ central


def offline_limit_hours(s: Session, tenant_id: str) -> int:
    row = s.get(PosSettings, tenant_id)
    return row.offline_limit_hours if row else DEFAULT_OFFLINE_HOURS


def set_offline_limit(s: Session, *, tenant_id: str, hours: int, actor: str, now: datetime,
                      open_price_max_cents: int | None = None, discount_free_pct: int | None = None,
                      refund_free_cents: int | None = None, refund_free_staff_cents_24h: int | None = None) -> int:
    if not isinstance(hours, int) or not 1 <= hours <= MAX_OFFLINE_HOURS:
        raise DomainError(f"offline limit must be a whole number of hours from 1 to {MAX_OFFLINE_HOURS}")
    row = s.get(PosSettings, tenant_id)
    before = row.offline_limit_hours if row else DEFAULT_OFFLINE_HOURS
    if row is None:
        row = PosSettings(tenant_id=tenant_id, offline_limit_hours=hours, updated_at=now, updated_by=actor,
                          open_price_max_cents=20000, discount_free_pct=10, refund_free_cents=0,
                          refund_free_staff_cents_24h=0)
        s.add(row)
    else:
        row.offline_limit_hours, row.updated_at, row.updated_by = hours, now, actor
    change = {"offline_limit_hours": {"before": before, "after": hours}}
    if open_price_max_cents is not None and open_price_max_cents != row.open_price_max_cents:
        change["open_price_max_cents"] = {"before": row.open_price_max_cents, "after": open_price_max_cents}
        row.open_price_max_cents = open_price_max_cents
    if discount_free_pct is not None and discount_free_pct != row.discount_free_pct:
        change["discount_free_pct"] = {"before": row.discount_free_pct, "after": discount_free_pct}
        row.discount_free_pct = discount_free_pct
    if refund_free_cents is not None and refund_free_cents != row.refund_free_cents:
        change["refund_free_cents"] = {"before": row.refund_free_cents, "after": refund_free_cents}
        row.refund_free_cents = refund_free_cents
    if refund_free_staff_cents_24h is not None and refund_free_staff_cents_24h != row.refund_free_staff_cents_24h:
        change["refund_free_staff_cents_24h"] = {"before": row.refund_free_staff_cents_24h,
                                                 "after": refund_free_staff_cents_24h}
        row.refund_free_staff_cents_24h = refund_free_staff_cents_24h
    auth.audit(s, now, "pos_settings.changed", "ok", tenant_id=tenant_id, staff_id=actor,
               detail=json.dumps(change))
    s.commit()
    return hours


# --------------------------------------------------------------------- edge


def record_contact(s: Session, *, tenant_id: str, device_id: str, now: datetime, limit_hours: int) -> None:
    """A successful exchange with the central server (in its own transaction)."""
    limit_hours = max(1, min(int(limit_hours), MAX_OFFLINE_HOURS))   # never trust more than the policy maximum
    ins = (postgresql.insert if s.get_bind().dialect.name == "postgresql" else sqlite.insert)(EdgeSyncState)
    s.execute(ins.values(tenant_id=tenant_id, device_id=device_id, last_contact_at=now, max_seen_at=now,
                         offline_limit_hours=limit_hours).on_conflict_do_nothing())
    st = s.scalar(select(EdgeSyncState).where(EdgeSyncState.tenant_id == tenant_id,
                                              EdgeSyncState.device_id == device_id)
                  .with_for_update().execution_options(populate_existing=True))
    st.last_contact_at = max(st.last_contact_at, now)
    st.max_seen_at = max(st.max_seen_at, now)
    st.offline_limit_hours = limit_hours
    s.commit()


def record_revoked(s: Session, *, tenant_id: str, device_id: str) -> None:
    """The central server said a manager revoked this till: it takes nothing from it any more and lets other
    tills refund its sales, so new sales and refunds here stop at once instead of at the offline limit. What was
    sold stays readable and an open drawer can be counted. A till that never connected cannot sell anyway."""
    st = s.scalar(select(EdgeSyncState).where(EdgeSyncState.tenant_id == tenant_id, EdgeSyncState.device_id == device_id)
                  .with_for_update().execution_options(populate_existing=True))
    if st is not None and st.offline_limit_hours != REVOKED:
        st.offline_limit_hours = REVOKED
    s.commit()


def take_contact(s: Session, *, tenant_id: str, device_id: str, data: dict, now: datetime,
                 public: str | None) -> None:
    """The central server answered (a sync or a PIN login): take over its staff
    permissions, then renew the offline window with its policy. Permissions it
    did not sign make the whole answer untrusted: nothing is acked or renewed."""
    from . import authority

    if data.get("authority") is not None:
        authority.store(s, tenant_id=tenant_id, device_id=device_id, answer=data["authority"], public=public, now=now)
    hours = (data.get("policy") or {}).get("offline_limit_hours", DEFAULT_OFFLINE_HOURS)
    record_contact(s, tenant_id=tenant_id, device_id=device_id, now=now, limit_hours=hours)


def refuse_if_blocked(s: Session, *, tenant_id: str, device_id: str, now: datetime) -> None:
    """Without the centre nobody new unlocks a till that may not sell anyway:
    its staff permissions are only good for the offline limit (#81)."""
    st = status(s, tenant_id=tenant_id, device_id=device_id, now=now)
    if st["reason"] == "till_revoked":
        raise TillRevoked(REVOKED_TEXT)
    if st["reason"] == "clock_moved_back":
        raise ClockMovedBack("the till's clock is behind the last time it used; fix the clock")
    if st["blocked"]:
        raise OfflineLimitExceeded("no contact with the central server within the offline limit; "
                                   "reconnect to sign in")


def status(s: Session, *, tenant_id: str, device_id: str, now: datetime) -> dict:
    st = s.get(EdgeSyncState, (tenant_id, device_id))
    if st is None:
        return {"connected_once": False, "blocked": True, "reason": "never_connected",
                "last_contact_at": None, "limit_hours": None, "deadline": None, "remaining_s": 0}
    if st.offline_limit_hours == REVOKED:
        return {"connected_once": True, "blocked": True, "reason": "till_revoked",
                "last_contact_at": st.last_contact_at.isoformat(), "limit_hours": None, "deadline": None, "remaining_s": 0}
    deadline = st.last_contact_at + timedelta(hours=st.offline_limit_hours)
    reason = ("clock_moved_back" if now < st.max_seen_at - CLOCK_TOLERANCE
              else "offline_limit_exceeded" if now > deadline else None)
    return {"connected_once": True, "blocked": reason is not None, "reason": reason,
            "last_contact_at": st.last_contact_at.isoformat(), "limit_hours": st.offline_limit_hours,
            "deadline": deadline.isoformat(), "remaining_s": max(0, int((deadline - now).total_seconds()))}


def queue(s: Session, *, tenant_id: str, device_id: str, now: datetime) -> dict:
    """What still has to reach the centre. ``stopped``: the centre refused an
    entry (broken chain, conflict); nothing more is sent until a person looks.
    ``overdue``: sales have waited too long. PIN logins renew the offline limit
    by themselves, so the limit alone would never tell that only sales fail."""
    mine = (SyncOutbox.tenant_id == tenant_id, SyncOutbox.device_id == device_id)
    pending, oldest = s.execute(select(func.count(), func.min(SyncOutbox.created_at))
                                .where(*mine, SyncOutbox.status == "pending")).one()
    stopped = s.scalar(select(SyncOutbox.entry_id).where(*mine, SyncOutbox.status == "rejected").limit(1))
    return {"pending": pending, "oldest_pending_at": oldest.isoformat() if oldest else None,
            "stopped": stopped is not None, "overdue": oldest is not None and now - oldest > OVERDUE_AFTER}


def guard(s: Session, settings, tenant_id: str, now: datetime, *, staff_id: str, permission: str = "sale") -> None:
    """Call before a NEW money operation on an edge node (no-op centrally).
    Runs inside the operation's transaction; it also advances ``max_seen_at``.
    Also refuses a person the till's signed permissions do not allow (#81 O2b)."""
    if not settings.edge_device_id:
        return
    # Use the same row lock as record_contact: a parallel sale/refund or contact
    # must not check an outdated clock watermark and then overwrite it. Refresh
    # even if this session already loaded the row (PostgreSQL READ COMMITTED).
    st = s.scalar(select(EdgeSyncState).where(EdgeSyncState.tenant_id == tenant_id,
                                              EdgeSyncState.device_id == settings.edge_device_id)
                  .with_for_update().execution_options(populate_existing=True))
    if st is None:
        raise OfflineLimitExceeded("this till has not connected to the central server yet; "
                                   "connect it once before selling")
    if st.offline_limit_hours == REVOKED:
        raise TillRevoked(REVOKED_TEXT)
    if now < st.max_seen_at - CLOCK_TOLERANCE:
        raise ClockMovedBack("the till's clock is behind the last time it used; fix the clock "
                             "(selling is blocked so the offline limit cannot be bypassed)")
    deadline = st.last_contact_at + timedelta(hours=st.offline_limit_hours)
    if now > deadline:
        raise OfflineLimitExceeded(f"no contact with the central server for more than "
                                   f"{st.offline_limit_hours} h; reconnect to continue selling "
                                   f"(sales made so far are kept and will sync)")
    if now > st.max_seen_at:
        st.max_seen_at = now
    from . import authority
    authority.guard(s, settings, tenant_id, staff_id=staff_id, permission=permission)
