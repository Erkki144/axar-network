"""Server-side identity and authorization (issue #2, RFC-0002).

Model:
- A device (till/tablet) is ENROLLED once with a single-use code created by a
  manager/owner. It receives a random device token; only its SHA-256 is stored.
- Staff unlock a till with a PIN that is valid only on an enrolled device of
  their tenant and location. PINs are argon2id hashes; repeated failures lock
  the staff member AND the device with exponential backoff.
- Managers/owners log in to the back office with password (argon2id) + TOTP
  (RFC 6238). Only such MFA sessions may administer staff and devices.
- Sessions are opaque 256-bit bearer tokens, stored as SHA-256, checked on
  every request (idle + absolute expiry), revoked at once on logout, staff
  deactivation or device revocation. Till sessions are bound to their device:
  the device token must accompany every request.
- Refunds and non-zero drawer variances need a step-up approval: a DIFFERENT
  manager/owner enters their PIN on the same device; the approval is single
  use, short-lived and bound to the exact request (hash).
- Roles come only from the database. Request headers never grant anything.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import struct
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, object_session

from .config import Settings
from .models import (
    Approval,
    AuthEvent,
    AuthSession,
    Device,
    EnrollmentCode,
    Location,
    Register,
    Staff,
    StaffRegisterGrant,
    StaffRole,
    Tenant,
)
from .services import Conflict, DomainError, Forbidden, NotFound

ENDED = "ended"                 # a role taken away (F112): not a role anybody can be given
ROLES = ("cashier", "waiter", "kitchen", "manager", "owner")
MANAGER_ROLES = ("manager", "owner")

# Permission -> roles allowed. Scope (tenant / location / register) is checked
# separately by the caller.
PERMISSIONS: dict[str, tuple[str, ...]] = {
    "catalog.read": ROLES,
    "sale": ("cashier", "waiter", "manager", "owner"),
    "sales.read": ("cashier", "waiter", "manager", "owner"),
    "drawer": ("cashier", "manager", "owner"),
    "refund.request": ("cashier", "manager", "owner"),
    "reports": MANAGER_ROLES,
    "orders": ("waiter", "cashier", "manager", "owner"),
    "kitchen.read": ROLES,
    "kitchen.update": ("kitchen", "manager", "owner"),
    "admin": MANAGER_ROLES,
    "inventory": MANAGER_ROLES,  # receipts, recipes, production, stock & margin reports
    "receivables": MANAGER_ROLES,  # customer invoices, bank statement import/matching (C3)
    "catalog.write": MANAGER_ROLES,    # groups, product card, price DRAFTS (P1-1a)
    "pricing.approve": MANAGER_ROLES,  # approve / reject drafts; never one's own (four eyes)
    "ai.review": MANAGER_ROLES,        # see AI proposals; approving also needs the intent's own permission
}

PIN_MIN, PIN_MAX = 4, 8    # read-only compatibility with existing credentials
NEW_PIN_LENGTH = 4        # owner decision 22.12.2026: all new and reset PINs
PASSWORD_MIN = 12
LOCK_AFTER = 5                      # failures before backoff starts
LOCK_BASE = timedelta(seconds=30)   # 30 s, 60 s, 120 s ... capped
LOCK_MAX = timedelta(hours=1)
PIN_BUDGET, PIN_WINDOW = 20, timedelta(hours=24)   # wrong PINs per till that a correct one in between forgives
APPROVAL_TTL = timedelta(seconds=60)
ENROLL_TTL = timedelta(minutes=15)
TOUCH_EVERY = timedelta(seconds=30)  # last_seen write throttle

_hasher = PasswordHasher(time_cost=2, memory_cost=19 * 1024, parallelism=1)  # OWASP argon2id
_DUMMY_HASH = _hasher.hash("timing-equalizer-not-a-secret")


# ------------------------------------------------------------------ errors


class Unauthorized(DomainError):
    status_code = 401
    code = "unauthorized"


class InvalidCredentials(Unauthorized):
    code = "invalid_credentials"


class Locked(DomainError):
    status_code = 429
    code = "locked"


class DeviceRequired(Forbidden):
    code = "device_required"


class MfaRequired(Forbidden):
    code = "mfa_required"


class InvalidApproval(Forbidden):
    code = "approval_invalid"


class WeakSecret(DomainError):
    status_code = 422
    code = "weak_secret"


class PinUnavailable(Conflict):
    """#81: the PIN is taken by another active staff member of this tenant.
    Deliberately does not say whose; prefer the server-generated PIN."""
    code = "pin_unavailable"


class PinOnlyMode(Forbidden):
    code = "pin_only_mode"


class InvalidGrant(DomainError):
    status_code = 422
    code = "invalid_grant"


# ---------------------------------------------------------- primitives


def token() -> str:
    return secrets.token_urlsafe(32)  # 256 bits


def token_hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def hash_secret(value: str) -> str:
    return _hasher.hash(value)


def verify_secret(stored: str | None, value: str) -> bool:
    """Constant work whether or not a hash exists (no user enumeration)."""
    try:
        return _hasher.verify(stored or _DUMMY_HASH, value) and stored is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def check_pin(pin: str) -> None:
    if not (pin.isascii() and pin.isdigit() and len(pin) == NEW_PIN_LENGTH):
        raise WeakSecret(f"PIN must be exactly {NEW_PIN_LENGTH} digits")
    if len(set(pin)) == 1 or pin in "0123456789012" or pin in "9876543210987":
        raise WeakSecret("PIN is too easy to guess")


# #81 blind PIN index. The pepper is derived from the server key (env, never
# in the database), so a database dump alone cannot map index -> PIN. The key
# id prefix allows a later rotation (docs/runbooks/PIN_INDEX_KEY_ROTATION.md).
PIN_INDEX_KID = "v1"


def pin_pepper(secret_key: str | None) -> bytes | None:
    if not secret_key:
        return None
    key = base64.urlsafe_b64decode(secret_key)
    return hmac.new(key, b"axar-pos/pin-index/" + PIN_INDEX_KID.encode(), hashlib.sha256).digest()


def pin_index(pepper: bytes, tenant_id: str, pin: str) -> str:
    mac = hmac.new(pepper, tenant_id.encode() + b"\x00" + pin.encode(), hashlib.sha256).hexdigest()
    return f"{PIN_INDEX_KID}:{mac}"


def _pin_conflict(e: IntegrityError) -> bool:
    return "pin_index" in str(getattr(e, "orig", e))


def check_password(pw: str) -> None:
    if len(pw) < PASSWORD_MIN or len(pw) > 200:
        raise WeakSecret(f"password must be {PASSWORD_MIN}-200 characters")


# ----------------------------------------------------------------- TOTP


def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def totp_at(secret_b32: str, step: int) -> str:
    key = base64.b32decode(secret_b32 + "=" * (-len(secret_b32) % 8))
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    off = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[off:off + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def totp_match(secret_b32: str, code: str, now: datetime, last_step: int | None) -> int | None:
    """Matching time step within ±1 (30 s) that is newer than the last used
    one (replay protection), else None."""
    if not (code.isdigit() and len(code) == 6):
        return None
    current = int(now.timestamp()) // 30
    # Six-digit outputs can collide across accepted clock windows. Treat the
    # displayed value as already used if ANY matching window was consumed;
    # otherwise consume through the newest matching window atomically.
    matches = [step for step in (current - 1, current, current + 1)
               if hmac.compare_digest(totp_at(secret_b32, step), code)]
    if not matches or (last_step is not None and min(matches) <= last_step):
        return None
    return max(matches)


def provisioning_uri(secret_b32: str, account: str, issuer: str = "AXAR POS") -> str:
    from urllib.parse import quote

    return (f"otpauth://totp/{quote(issuer)}:{quote(account)}?secret={secret_b32}"
            f"&issuer={quote(issuer)}&algorithm=SHA1&digits=6&period=30")


class SecretBox:
    """AES-256-GCM for secrets that must be recoverable (TOTP seeds)."""

    def __init__(self, key_b64: str):
        key = base64.urlsafe_b64decode(key_b64 + "=" * (-len(key_b64) % 4))
        if len(key) != 32:
            raise ValueError("AXAR_POS_SECRET_KEY must be 32 bytes, urlsafe base64")
        self._aes = AESGCM(key)

    def seal(self, plaintext: str, aad: str) -> str:
        nonce = os.urandom(12)
        ct = self._aes.encrypt(nonce, plaintext.encode(), aad.encode())
        return "v1:" + base64.urlsafe_b64encode(nonce + ct).decode()

    def open(self, sealed: str, aad: str) -> str:
        if not sealed.startswith("v1:"):
            raise ValueError("unknown secret format")
        raw = base64.urlsafe_b64decode(sealed[3:])
        return self._aes.decrypt(raw[:12], raw[12:], aad.encode()).decode()


# ------------------------------------------------------------- throttling


class RateLimiter:
    """In-process sliding window for unauthenticated endpoints (enrol,
    password login). A per-process limit; the per-account lockouts in the
    database are the durable defence."""

    def __init__(self, limit: int, window_s: float):
        self.limit, self.window = limit, window_s
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            hits = [t for t in self._hits.get(key, []) if now - t < self.window]
            hits.append(now)
            self._hits[key] = hits
            return len(hits) <= self.limit


def _backoff(failures: int) -> timedelta:
    over = min(failures - LOCK_AFTER, 16)      # far past LOCK_MAX already; more would overflow (F194)
    return min(LOCK_BASE * (2 ** over), LOCK_MAX)


def _recent_wrong_pins(s: Session, device: Device, now: datetime) -> int:
    """PINs this till checked and refused within ``PIN_WINDOW``, read from the append-only audit: no login clears it."""
    return s.scalar(select(func.count()).select_from(AuthEvent).where(
        AuthEvent.tenant_id == device.tenant_id, AuthEvent.device_id == device.id, AuthEvent.outcome == "fail",
        AuthEvent.at > now - PIN_WINDOW, or_(AuthEvent.event == "login.pin", AuthEvent.event.like("approval.%")),
        func.coalesce(AuthEvent.detail, "").not_like("%refused: pin_only"))) or 0      # no PIN was checked there


def pin_budget_spent(s: Session, device: Device, now: datetime) -> bool:
    return _recent_wrong_pins(s, device, now) > PIN_BUDGET


def _count_wrong_pin(s: Session, device: Device, now: datetime) -> None:
    """One more wrong PIN on this till (its row is locked by the caller, who writes the audit row afterwards).

    Two waits, the longer one holds: the row of failures since the last correct PIN, and everything wrong within
    ``PIN_WINDOW``. The second is there because the person guessing a manager's PIN usually has a PIN of their
    own, and with it ended the first one whenever they liked (F193)."""
    device.failed_pin_attempts += 1
    over = _recent_wrong_pins(s, device, now) + 1 - PIN_BUDGET
    for failures in (device.failed_pin_attempts, LOCK_AFTER - 1 + over):
        if failures >= LOCK_AFTER:
            device.pin_locked_until = max(device.pin_locked_until or now, now + _backoff(failures))


# ---------------------------------------------------------------- identity


@dataclass(frozen=True)
class Principal:
    tenant_id: str
    tenant_name: str
    staff_id: str
    staff_name: str
    roles: frozenset[str]           # roles valid in this session's scope
    session_id: str | None = None
    device_id: str | None = None
    location_id: int | None = None
    register_id: int | None = None
    kind: str = "demo"              # demo | till | admin
    mfa: bool = False
    demo: bool = False
    location_ids: frozenset[int | None] = field(default_factory=frozenset)  # admin scope

    @property
    def cashier_id(self) -> str:   # name used by the existing services
        return self.staff_id

    @property
    def role(self) -> str:         # strongest role, for display/legacy checks
        for r in ("owner", "manager", "cashier", "waiter", "kitchen"):
            if r in self.roles:
                return r
        return "none"

    def visible_locations(self) -> frozenset[int | None] | None:
        """Locations whose data this principal may see; None = whole tenant."""
        if self.demo or "owner" in self.roles:
            return None
        if self.location_id is not None:
            return frozenset({self.location_id})
        if None in self.location_ids:  # tenant-wide manager
            return None
        return frozenset(self.location_ids)

    def can(self, permission: str) -> bool:
        return self.demo or bool(self.roles & set(PERMISSIONS[permission]))


MAX_DETAIL = 8000            # a guard against a runaway row, not a size anything is written to


def whole_detail(detail: str | None) -> str | None:
    """The text as it is. Past the ceiling a JSON row gives up its biggest parts and names them, so that
    what is left still reads (F147: a row cut in the middle of its JSON could not be read at all)."""
    if not detail or len(detail) <= MAX_DETAIL:
        return detail or None
    try:
        d = json.loads(detail)
    except ValueError:
        d = None
    if not isinstance(d, dict):
        return detail[:MAX_DETAIL]
    out: list[str] = []
    for k in sorted(d, key=lambda k: -len(json.dumps(d[k]))):
        del d[k]
        out.append(k)
        if len(text := json.dumps({**d, "left_out": out}, ensure_ascii=False)) <= MAX_DETAIL:
            return text
    return detail[:MAX_DETAIL]


def audit(s: Session, now: datetime, event: str, outcome: str, *, tenant_id=None, staff_id=None,
          device_id=None, session_id=None, ip=None, detail=None) -> None:
    row = dict(tenant_id=tenant_id, at=now, event=event, outcome=outcome, staff_id=staff_id,
               device_id=device_id, session_id=session_id, ip=(ip or "")[:64] or None,
               detail=whole_detail(detail) if tenant_id else (detail or "")[:300] or None)    # a stranger writes little
    if tenant_id is None:
        # Row-level security lets the app role write a row of no company but never read it, and
        # the id an ORM insert asks back is a read: on PostgreSQL that refused the whole request.
        s.execute(AuthEvent.__table__.insert().inline().values(**row))
    else:
        s.add(AuthEvent(**row))


def roles_at(staff: Staff, location_id: int | None) -> frozenset[str]:
    """Roles that apply at a location (tenant-wide roles apply everywhere)."""
    return frozenset(r.role for r in staff.roles if r.location_id is None or r.location_id == location_id)


def may_work_on(staff: Staff, device: Device) -> bool:
    """#81, fail-closed. All of these must hold, checked on login AND on every
    till request (``resolve_session``):

    - the staff member is active, in the device's tenant, with a role at the
      device's location;
    - the device is bound to a register (an unbound device sells nothing);
    - that register is active and belongs to the device's tenant and location;
    - the register is EXPLICITLY granted to the staff member. No grants = no
      till. There is no implicit "all registers", so a register added later is
      never granted without an office decision.

    The DEVICE decides the register; the client never names it."""
    if not staff.active or staff.tenant_id != device.tenant_id or not roles_at(staff, device.location_id):
        return False
    if device.register_id is None:
        return False
    s = object_session(device) or object_session(staff)
    reg = s.get(Register, device.register_id) if s is not None else None
    if reg is None or not reg.active or reg.tenant_id != device.tenant_id or reg.location_id != device.location_id:
        return False
    return any(g.register_id == device.register_id and g.tenant_id == device.tenant_id
               for g in staff.register_grants)


def device_by_token(s: Session, raw: str | None) -> Device | None:
    if not raw or len(raw) > 200:
        return None
    d = s.scalar(select(Device).where(Device.token_hash == token_hash(raw)))
    return d if d is not None and d.revoked_at is None else None


def is_revoked(s: Session, raw: str | None) -> bool:
    """Whoever asks holds the token of a device that a manager revoked."""
    if not raw or len(raw) > 200:
        return False
    return s.scalar(select(Device.revoked_at).where(Device.token_hash == token_hash(raw))) is not None


def device_seen(s: Session, device: Device, now: datetime) -> tuple[str, str]:
    """(tenant, device) of a till's node that works without a person; keeps
    "last seen" in OFFICE true for it (same throttle as a session's)."""
    who = device.tenant_id, device.id
    if device.last_seen_at is None or now - device.last_seen_at >= TOUCH_EVERY:
        s.execute(update(Device).where(Device.id == device.id).values(last_seen_at=now)
                  .execution_options(synchronize_session=False))
        s.commit()
    return who


def _new_session(s: Session, *, staff: Staff, device: Device | None, kind: str, mfa: bool,
                 settings: Settings, now: datetime) -> tuple[AuthSession, str]:
    raw = token()
    absolute = timedelta(hours=settings.session_absolute_hours if kind == "till" else settings.admin_absolute_hours)
    sess = AuthSession(id=str(uuid.uuid4()), tenant_id=staff.tenant_id, token_hash=token_hash(raw),
                       staff_id=staff.id, device_id=device.id if device else None, kind=kind, mfa=mfa,
                       created_at=now, last_seen_at=now, expires_at=now + absolute)
    s.add(sess)
    if device is not None:
        device.last_seen_at = now  # office "last used" (button audit G4): a login counts
    return sess, raw


def resolve_session(s: Session, *, bearer: str | None, device_token: str | None,
                    settings: Settings, now: datetime, touch: bool = True) -> Principal:
    """Bearer session -> Principal, or Unauthorized. Checks expiry, idle time,
    revocation, staff active, device binding and device revocation."""
    if not bearer or len(bearer) > 200:
        raise Unauthorized("login required")
    sess = s.scalar(select(AuthSession).where(AuthSession.token_hash == token_hash(bearer)))
    if sess is None or sess.revoked_at is not None or now >= sess.expires_at:
        raise Unauthorized("session expired or revoked")
    idle = timedelta(minutes=settings.till_idle_minutes if sess.kind == "till" else settings.admin_idle_minutes)
    if now - sess.last_seen_at > idle:
        raise Unauthorized("session locked after inactivity")
    from .db import bind_tenant  # local import: db imports models only

    bind_tenant(s, sess.tenant_id)
    staff = s.get(Staff, sess.staff_id)
    if staff is None or not staff.active or staff.tenant_id != sess.tenant_id:
        raise Unauthorized("staff member is not active")
    device = None
    if sess.device_id is not None:
        device = device_by_token(s, device_token)
        if device is None or device.id != sess.device_id or device.tenant_id != sess.tenant_id:
            raise Unauthorized("this session belongs to another device")
    if sess.kind == "till" and (device is None or not may_work_on(staff, device)):
        # #81: a grant or role removed in OFFICE ends the till session at the
        # very next request, not at the next login.
        s.execute(update(AuthSession).where(AuthSession.id == sess.id, AuthSession.revoked_at.is_(None))
                  .values(revoked_at=now))
        audit(s, now, "session.revoked", "grant", tenant_id=sess.tenant_id, staff_id=staff.id,
              device_id=sess.device_id, session_id=sess.id)
        s.commit()
        raise Unauthorized("you may no longer work on this till")
    # touch=False for background traffic (the realtime stream): only real
    # staff actions keep a session from locking after inactivity.
    if touch and now - sess.last_seen_at >= TOUCH_EVERY:
        s.execute(update(AuthSession).where(AuthSession.id == sess.id).values(last_seen_at=now))
        if device is not None:
            s.execute(update(Device).where(Device.id == device.id).values(last_seen_at=now))
        s.commit()  # the next transaction re-applies the tenant (after_begin hook)
    tenant = s.get(Tenant, sess.tenant_id)
    location = device.location_id if device else None
    roles = frozenset() if sess.kind == "people" else (roles_at(staff, location) if device else frozenset(r.role for r in staff.roles))
    return Principal(
        tenant_id=tenant.id, tenant_name=tenant.name, staff_id=staff.id, staff_name=staff.display_name,
        roles=roles, session_id=sess.id, device_id=device.id if device else None,
        location_id=location, register_id=device.register_id if device else None,
        kind=sess.kind, mfa=sess.mfa,
        location_ids=frozenset() if sess.kind == "people" else frozenset(r.location_id for r in staff.roles if r.role in MANAGER_ROLES),
    )


# ------------------------------------------------------------ enrolment


def create_enrollment_code(s: Session, who: Principal, *, location_id: int, register_id: int | None,
                           device_name: str, now: datetime) -> tuple[EnrollmentCode, str]:
    require_admin(who, location_id)
    loc = s.scalar(select(Location).where(Location.id == location_id, Location.tenant_id == who.tenant_id))
    if loc is None:
        raise NotFound("location not found")
    if register_id is not None:
        reg = s.scalar(select(Register).where(Register.id == register_id, Register.tenant_id == who.tenant_id))
        if reg is None or reg.location_id != location_id:
            raise NotFound("register not found at this location")
    # 16 chars of base32 = 80 bits; single use; 15 minutes.
    raw = base64.b32encode(secrets.token_bytes(10)).decode()
    code = "-".join(raw[i:i + 4] for i in range(0, 16, 4))
    ec = EnrollmentCode(id=str(uuid.uuid4()), tenant_id=who.tenant_id, code_hash=token_hash(_norm_code(code)),
                        location_id=location_id, register_id=register_id, device_name=device_name,
                        created_by=who.staff_id, created_at=now, expires_at=now + ENROLL_TTL)
    s.add(ec)
    audit(s, now, "enroll_code.create", "ok", tenant_id=who.tenant_id, staff_id=who.staff_id,
          session_id=who.session_id, detail=f"location={location_id} register={register_id}")
    s.commit()
    return ec, code


def _norm_code(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isalnum())


class NodeNeedsRegister(Conflict):
    code = "node_needs_register"


class NodeOtherRegister(Conflict):
    code = "node_other_register"


class TillRevoked(Unauthorized):
    """The centre's answer to a till's own node: not "I do not know you" but "a manager ended this till"."""
    code = "device_revoked"


class DeviceRevoked(Conflict):
    code = "device_revoked"


def enroll_device(s: Session, *, code: str, ip: str | None, now: datetime,
                  node_token: str | None = None) -> tuple[Device, str]:
    """``node_token``: a till's own node (``edge_setup``) brings the token it made
    itself. The same code with the same token gives the same device again (the
    first answer got lost), and a new code for the same register lets a till that
    is already set up in again; neither makes a second device."""
    h = token_hash(_norm_code(code))
    ec = s.scalar(select(EnrollmentCode).where(EnrollmentCode.code_hash == h))
    mine = None
    if ec is not None and node_token is not None:
        mine = s.scalar(select(Device).where(Device.token_hash == token_hash(node_token)))
        if mine is not None and mine.tenant_id != ec.tenant_id:
            ec = mine = None                       # another company's code: as good as no code
        elif mine is not None and mine.revoked_at is not None:
            raise DeviceRevoked("this device was revoked")
        elif mine is not None and mine.register_id != ec.register_id:
            if ec.used_at is None and now < ec.expires_at:       # a good code, but not for this till; it stays unused
                raise NodeOtherRegister("this code is for another register than the one this till is bound to")
            mine = None
        elif mine is not None and ec.used_at is not None and ec.device_id == mine.id:
            return mine, node_token
    if ec is None or ec.used_at is not None or now >= ec.expires_at:
        if ec is not None:
            from .db import bind_tenant

            bind_tenant(s, ec.tenant_id)
        audit(s, now, "device.enroll", "fail", ip=ip, tenant_id=ec.tenant_id if ec else None)
        s.commit()
        raise InvalidCredentials("enrolment code is invalid, used or expired")
    from .db import bind_tenant

    bind_tenant(s, ec.tenant_id)
    if node_token is not None:
        reg = s.get(Register, ec.register_id) if ec.register_id is not None else None
        if reg is None or not reg.active:
            raise NodeNeedsRegister("a till's node needs a code made for an active register")
    raw = node_token or token()
    dev = mine or Device(id=str(uuid.uuid4()), tenant_id=ec.tenant_id, location_id=ec.location_id,
                 register_id=ec.register_id, name=ec.device_name, token_hash=token_hash(raw),
                 enrolled_by=ec.created_by, created_at=now, last_seen_at=now)
    # Single use under concurrency: conditional UPDATE claims the code.
    res = s.execute(update(EnrollmentCode).where(EnrollmentCode.id == ec.id, EnrollmentCode.used_at.is_(None))
                    .values(used_at=now, device_id=dev.id).execution_options(synchronize_session=False))
    if res.rowcount != 1:
        s.rollback()
        raise InvalidCredentials("enrolment code is invalid, used or expired")
    s.add(dev)
    audit(s, now, "device.enroll", "ok", tenant_id=ec.tenant_id, device_id=dev.id, staff_id=ec.created_by, ip=ip,
          detail=None if node_token is None else "node=again" if mine else "node=new")
    s.commit()
    return dev, raw


def revoke_device(s: Session, who: Principal, device_id: str, now: datetime) -> Device:
    dev = s.scalar(select(Device).where(Device.id == device_id, Device.tenant_id == who.tenant_id))
    if dev is None:
        raise NotFound("device not found")
    require_admin(who, dev.location_id)
    if dev.revoked_at is None:
        dev.revoked_at = now
    s.execute(update(AuthSession).where(AuthSession.device_id == dev.id, AuthSession.revoked_at.is_(None))
              .values(revoked_at=now))
    audit(s, now, "device.revoke", "ok", tenant_id=who.tenant_id, staff_id=who.staff_id, device_id=dev.id,
          session_id=who.session_id)
    s.commit()
    return dev


# --------------------------------------------------------------- PIN login


def pin_staff_list(s: Session, device: Device) -> list[Staff]:
    from .db import bind_tenant

    bind_tenant(s, device.tenant_id)
    staff = s.scalars(select(Staff).where(Staff.tenant_id == device.tenant_id, Staff.active.is_(True),
                                          Staff.pin_hash.is_not(None)).order_by(Staff.display_name))
    return [x for x in staff if roles_at(x, device.location_id)]


def _locked(until: datetime | None, now: datetime) -> bool:
    return until is not None and now < until


def _verify_pin_for(s: Session, *, device: Device, staff_id: str, pin: str, now: datetime,
                    ip: str | None, event: str, need_grant: bool = False) -> Staff:
    """Shared by PIN login and step-up approval: lockouts + audit.

    The device row and then the staff row are locked (``FOR UPDATE``, always
    in this order) and re-read before the lockout check. Parallel guesses are
    therefore serialized per device: none can pass the lockout check on a
    stale counter, and no failure increment is lost (AION review on #21).
    SQLite serializes writers anyway; ``FOR UPDATE`` is a no-op there.
    """
    locked_dev = s.scalar(select(Device).where(Device.id == device.id).with_for_update()
                          .execution_options(populate_existing=True))
    if locked_dev is None or locked_dev.revoked_at is not None:
        raise Unauthorized("this device is not enrolled (or was revoked)")
    device = locked_dev
    staff = s.scalar(select(Staff).where(Staff.id == staff_id, Staff.tenant_id == device.tenant_id)
                     .with_for_update().execution_options(populate_existing=True))
    if _locked(device.pin_locked_until, now) or (staff is not None and _locked(staff.pin_locked_until, now)):
        audit(s, now, event, "locked", tenant_id=device.tenant_id, staff_id=staff_id, device_id=device.id, ip=ip)
        s.commit()
        raise Locked("too many wrong PINs; try again later")
    ok = verify_secret(staff.pin_hash if staff is not None and staff.active else None, pin)
    allowed = staff is not None and (may_work_on(staff, device) if need_grant
                                     else bool(roles_at(staff, device.location_id)))
    if ok and allowed:
        staff.failed_pin_attempts, staff.pin_locked_until = 0, None
        device.failed_pin_attempts, device.pin_locked_until = 0, None
        return staff
    # Count failures against the device always and the staff member if known.
    _count_wrong_pin(s, device, now)
    if staff is not None:
        staff.failed_pin_attempts += 1
        if staff.failed_pin_attempts >= LOCK_AFTER:
            staff.pin_locked_until = now + _backoff(staff.failed_pin_attempts)
    audit(s, now, event, "fail", tenant_id=device.tenant_id, staff_id=staff_id, device_id=device.id, ip=ip)
    s.commit()
    raise InvalidCredentials("wrong PIN")


def _lock_device(s: Session, device: Device) -> Device:
    d = s.scalar(select(Device).where(Device.id == device.id).with_for_update()
                 .execution_options(populate_existing=True))
    if d is None or d.revoked_at is not None:
        raise Unauthorized("this device is not enrolled (or was revoked)")
    return d


def _identify_by_pin(s: Session, *, device: Device, pin: str, pepper: bytes | None, now: datetime,
                     ip: str | None, event: str = "login.pin", allowed=None, secret=None) -> Staff:
    """#81 PIN-only login: one blind-index lookup + one Argon2 verification.

    Never iterates over staff hashes. Missing, unknown, inactive or not
    granted all give the same error and count against the DEVICE (durable
    lockout in the database), so the till cannot be used as a PIN oracle.
    The PIN itself is never stored or logged.

    ``secret`` (edge only, ``edge_login.binder``): what the stored hash covers
    for this person; None from it = nobody vouches for them, so no match.
    """
    device = _lock_device(s, device)
    if _locked(device.pin_locked_until, now):
        audit(s, now, event, "locked", tenant_id=device.tenant_id, device_id=device.id, ip=ip,
              detail="mode=pin_only")
        s.commit()
        raise Locked("too many wrong PINs; try again later")
    staff = None
    if pepper is not None and pin.isdigit() and PIN_MIN <= len(pin) <= PIN_MAX:
        staff = s.scalar(select(Staff).where(Staff.tenant_id == device.tenant_id,
                                             Staff.pin_index == pin_index(pepper, device.tenant_id, pin))
                         .with_for_update().execution_options(populate_existing=True))
    checked = secret(staff, pin) if secret is not None and staff is not None else pin
    ok = verify_secret(staff.pin_hash if staff is not None and checked is not None else None,
                       checked or pin)  # constant work either way
    usable = ok and staff is not None and not _locked(staff.pin_locked_until, now)
    if usable and (allowed or (lambda x: may_work_on(x, device)))(staff):
        staff.failed_pin_attempts, staff.pin_locked_until = 0, None
        device.failed_pin_attempts, device.pin_locked_until = 0, None
        return staff
    _count_wrong_pin(s, device, now)
    reason = "not_granted" if usable else ("staff_locked" if ok and staff is not None else "no_match")
    audit(s, now, event, "fail", tenant_id=device.tenant_id, device_id=device.id, ip=ip,
          staff_id=staff.id if ok and staff is not None else None, detail=f"mode=pin_only reason={reason}")
    s.commit()
    raise InvalidCredentials("wrong PIN")


def pin_login(s: Session, *, device: Device, staff_id: str | None, pin: str, settings: Settings, now: datetime,
              ip: str | None, pepper: bytes | None = None) -> tuple[AuthSession, str, Staff]:
    """staff_id None = #81 PIN-only (the server finds the person).

    A client-named staff_id (the pre-#81 name grid) is accepted ONLY when PIN
    identity is not configured (no pepper: demo / legacy installs). With a
    pepper, the server never trusts a staff id from the till: it is refused
    before any PIN is checked, so it cannot be used to bypass PIN-only mode or
    to aim guesses at one person. Legacy PINs without an index get a new PIN
    in OFFICE (the staff list warns about them)."""
    from .db import bind_tenant

    bind_tenant(s, device.tenant_id)
    if staff_id is not None and pepper is not None:
        audit(s, now, "login.pin", "fail", tenant_id=device.tenant_id, device_id=device.id, ip=ip,
              detail="mode=staff_select refused: pin_only")
        s.commit()
        raise PinOnlyMode("this till signs in with the PIN only")
    if staff_id is None:
        staff = _identify_by_pin(s, device=device, pin=pin, pepper=pepper, now=now, ip=ip)
    else:
        staff = _verify_pin_for(s, device=device, staff_id=staff_id, pin=pin, now=now, ip=ip, event="login.pin",
                                need_grant=True)
    sess, raw = _new_session(s, staff=staff, device=device, kind="till", mfa=False, settings=settings, now=now)
    audit(s, now, "login.pin", "ok", tenant_id=device.tenant_id, staff_id=staff.id, device_id=device.id,
          session_id=sess.id, ip=ip, detail="mode=pin_only" if staff_id is None else "mode=staff_select")
    s.commit()
    return sess, raw, staff


# ------------------------------------------------------- password + TOTP


def password_login(s: Session, *, tenant_id: str, login: str, password: str, totp: str, box: SecretBox,
                   settings: Settings, now: datetime, ip: str | None, kind: str = "admin") -> tuple[AuthSession, str, Staff]:
    if kind not in ("admin", "people"):
        raise ValueError("invalid login realm")
    from .db import bind_tenant

    bind_tenant(s, tenant_id)
    # Row lock + fresh read: parallel guesses cannot all pass the lockout
    # check on a stale counter, and no failure is lost.
    staff = s.scalar(select(Staff).where(Staff.tenant_id == tenant_id, Staff.login == login)
                     .with_for_update().execution_options(populate_existing=True))
    if staff is not None and _locked(staff.login_locked_until, now):
        audit(s, now, "login.password", "locked", tenant_id=tenant_id, staff_id=staff.id, ip=ip)
        s.commit()
        raise Locked("too many failed logins; try again later")
    pw_ok = verify_secret(staff.password_hash if staff is not None else None, password)
    step = None
    if pw_ok and staff.active and staff.totp_secret_enc:
        secret = box.open(staff.totp_secret_enc, aad=staff.id)
        step = totp_match(secret, totp, now, staff.totp_last_step)
    manager = staff is not None and bool({r.role for r in staff.roles} & set(MANAGER_ROLES))
    allowed = staff is not None and ((kind == "admin" and manager and staff.credential_kind == "admin") or kind == "people")
    if not (pw_ok and step is not None and allowed and staff.active):
        if staff is not None:
            staff.failed_login_attempts += 1
            if staff.failed_login_attempts >= LOCK_AFTER:
                staff.login_locked_until = now + _backoff(staff.failed_login_attempts)
            audit(s, now, "login.password", "fail", tenant_id=tenant_id, staff_id=staff.id, ip=ip)
            s.commit()
        raise InvalidCredentials("wrong login, password or code")
    # Replay protection: the step is consumed with a conditional UPDATE.
    res = s.execute(update(Staff).where(Staff.id == staff.id, (Staff.totp_last_step.is_(None)) |
                                        (Staff.totp_last_step < step))
                    .values(totp_last_step=step, failed_login_attempts=0, login_locked_until=None)
                    .execution_options(synchronize_session=False))
    if res.rowcount != 1:
        s.rollback()
        raise InvalidCredentials("wrong login, password or code")
    sess, raw = _new_session(s, staff=staff, device=None, kind=kind, mfa=True, settings=settings, now=now)
    audit(s, now, "login.password", "ok", tenant_id=tenant_id, staff_id=staff.id, session_id=sess.id, ip=ip)
    s.commit()
    return sess, raw, staff


def logout(s: Session, who: Principal, now: datetime) -> None:
    s.execute(update(AuthSession).where(AuthSession.id == who.session_id).values(revoked_at=now))
    audit(s, now, "logout", "ok", tenant_id=who.tenant_id, staff_id=who.staff_id, session_id=who.session_id,
          device_id=who.device_id)
    s.commit()


# ------------------------------------------------------------- step-up


def create_approval(s: Session, who: Principal, *, device: Device, action: str, request_hash: str,
                    approver_id: str | None, pin: str, now: datetime, ip: str | None,
                    pepper: bytes | None = None, secret=None) -> Approval:
    """approver_id None = #81: the manager types only their PIN; the server
    finds them. A PIN that is wrong, not a manager's at this location, or the
    requester's own gives one generic 401 and counts against the device, so
    the step-up can never be used to discover colleagues' PINs."""
    if who.device_id != device.id:
        raise DeviceRequired("approvals are given on the requesting device")
    if approver_id is None:
        def is_other_manager(st: Staff) -> bool:
            return (st.active and st.id != who.staff_id
                    and bool(roles_at(st, device.location_id) & set(MANAGER_ROLES)))
        approver = _identify_by_pin(s, device=device, pin=pin, pepper=pepper, now=now, ip=ip,
                                    event=f"approval.{action}", allowed=is_other_manager, secret=secret)
    else:
        approver = _verify_pin_for(s, device=device, staff_id=approver_id, pin=pin, now=now, ip=ip,
                                   event=f"approval.{action}")
    roles = roles_at(approver, device.location_id) & set(MANAGER_ROLES)
    if not roles or approver.id == who.staff_id:
        audit(s, now, f"approval.{action}", "denied", tenant_id=who.tenant_id, staff_id=approver.id,
              device_id=device.id, session_id=who.session_id,
              detail="same person" if approver.id == who.staff_id else "not a manager here")
        s.commit()
        raise InvalidApproval("approval needs a different manager or owner at this location")
    a = Approval(id=str(uuid.uuid4()), tenant_id=who.tenant_id, action=action, request_hash=request_hash,
                 approver_id=approver.id, approver_role="owner" if "owner" in roles else "manager",
                 requested_by=who.staff_id, session_id=who.session_id, device_id=device.id,
                 created_at=now, expires_at=now + APPROVAL_TTL)
    s.add(a)
    audit(s, now, f"approval.{action}", "ok", tenant_id=who.tenant_id, staff_id=approver.id,
          device_id=device.id, session_id=who.session_id, detail=f"approval={a.id}")
    s.commit()
    return a


def peek_approval(s: Session, who: Principal, approval_id: str | None, action: str, request_hash: str,
                  now: datetime) -> Approval:
    """Validate (without consuming) an approval for this exact request."""
    a = s.scalar(select(Approval).where(Approval.id == (approval_id or ""), Approval.tenant_id == who.tenant_id))
    if (a is None or a.action != action or a.request_hash != request_hash or a.used_at is not None
            or now >= a.expires_at or a.session_id != who.session_id or a.device_id != who.device_id):
        raise InvalidApproval("a valid manager approval for exactly this request is required")
    return a


def consume_approval(s: Session, approval_id: str, now: datetime) -> None:
    """Single use under concurrency; call inside the business transaction."""
    res = s.execute(update(Approval).where(Approval.id == approval_id, Approval.used_at.is_(None),
                                           Approval.expires_at > now)
                    .values(used_at=now).execution_options(synchronize_session=False))
    if res.rowcount != 1:
        raise InvalidApproval("approval was already used or expired")


# ------------------------------------------------------------------- admin


def require_admin(who: Principal, location_id: int | None = None) -> None:
    if who.demo:
        return
    if who.kind != "admin" or not who.mfa:
        raise MfaRequired("back-office actions need a password + TOTP login")
    if "owner" in who.roles:
        return
    if "manager" not in who.roles:
        raise Forbidden("manager or owner role required")
    if None in who.location_ids:  # tenant-wide manager
        return
    if location_id is None or location_id not in who.location_ids:
        raise Forbidden("managers may administer only their own locations")


def _check_roles(s: Session, who: Principal, roles: list[tuple[str, int | None]],
                 have: set[tuple[str, int | None]] = frozenset()) -> None:
    """``have`` is what the person holds already. Being a manager, and where, is given and taken only by the owner
    (owner's decision 31.12): otherwise a manager could make a second person of their own (F213)."""
    for role, loc in roles:
        if role not in ROLES:
            raise WeakSecret(f"unknown role {role}")
        if loc is not None and s.scalar(select(Location.id).where(Location.id == loc,
                                                                 Location.tenant_id == who.tenant_id)) is None:
            raise NotFound("location not found")
        if role == "owner" and "owner" not in who.roles:
            raise Forbidden("only an owner can grant the owner role")
        require_admin(who, loc)
    if not who.demo and "owner" not in who.roles and ({x for x in roles if x[0] == "manager"}
                                                      != {x for x in have if x[0] == "manager"}):
        raise Forbidden("only an owner can give or take the manager role")


def create_staff(s: Session, who: Principal, *, display_name: str, roles: list[tuple[str, int | None]],
                 pin: str | None, now: datetime, pepper: bytes | None = None) -> Staff:
    _check_roles(s, who, roles)
    if not roles:
        raise WeakSecret("at least one role is required")
    if pin is not None:
        check_pin(pin)
    st = Staff(id=str(uuid.uuid4()), tenant_id=who.tenant_id, display_name=display_name, created_at=now)
    if pin:
        _assign_pin(st, pin, pepper)
    st.roles = [StaffRole(tenant_id=who.tenant_id, role=r, location_id=loc) for r, loc in roles]
    s.add(st)
    audit(s, now, "staff.create", "ok", tenant_id=who.tenant_id, staff_id=who.staff_id,
          session_id=who.session_id, detail=f"new={st.id} roles={sorted(r for r, _ in roles)}")
    try:
        s.commit()
    except IntegrityError as e:  # unique name or PIN
        s.rollback()
        if _pin_conflict(e):
            raise PinUnavailable("this PIN cannot be used; choose another or let the system generate one") from e
        raise Conflict("a staff member with this name already exists") from e
    return st


def create_staff_ready(s: Session, who: Principal, *, display_name: str, roles: list[tuple[str, int | None]],
                       register_ids: list[int], now: datetime, pepper: bytes | None) -> tuple[Staff, str]:
    """Button audit 13.12: "Lisa töötaja" in ONE transaction - the person, their roles, their
    till grants (#81, explicit) and a server-generated PIN (shown once). Either all of it is
    saved or nothing: no person without a PIN or without the grants the manager chose."""
    if pepper is None:
        raise InvalidGrant("PIN identity needs AXAR_POS_SECRET_KEY on the server")
    _check_roles(s, who, roles)
    if not roles:
        raise WeakSecret("at least one role is required")
    ids = sorted(set(register_ids))
    regs = s.scalars(select(Register).where(Register.tenant_id == who.tenant_id, Register.id.in_(ids))).all() \
        if ids else []
    if len(regs) != len(ids):
        raise NotFound("register not found")
    for reg in regs:
        require_admin(who, reg.location_id)
        if not reg.active:
            raise InvalidGrant(f"register {reg.code} is not active")
        if not any(loc is None or loc == reg.location_id for _, loc in roles):
            raise InvalidGrant("give the staff member a role at this register's location first")
    for _ in range(25):
        pin = "".join(secrets.choice("0123456789") for _ in range(NEW_PIN_LENGTH))
        try:
            check_pin(pin)
        except WeakSecret:
            continue
        st = Staff(id=str(uuid.uuid4()), tenant_id=who.tenant_id, display_name=display_name, created_at=now)
        _assign_pin(st, pin, pepper)
        st.roles = [StaffRole(tenant_id=who.tenant_id, role=r, location_id=loc) for r, loc in roles]
        st.register_grants = [StaffRegisterGrant(tenant_id=who.tenant_id, register_id=r.id, created_by=who.staff_id,
                                                 created_at=now) for r in regs]
        s.add(st)
        audit(s, now, "staff.create", "ok", tenant_id=who.tenant_id, staff_id=who.staff_id,
              session_id=who.session_id,
              detail=f"new={st.id} roles={sorted(r for r, _ in roles)} registers={ids or 'none'} pin=generated")
        try:
            s.commit()
            return st, pin
        except IntegrityError as e:
            s.rollback()
            if _pin_conflict(e):
                continue                     # another person holds it: draw again, nothing was saved
            raise Conflict("a staff member with this name already exists") from e
    raise Conflict("could not find a free PIN; try again")


def _managed_staff(s: Session, who: Principal, staff_id: str) -> Staff:
    st = s.scalar(select(Staff).where(Staff.id == staff_id, Staff.tenant_id == who.tenant_id))
    if st is None:
        raise NotFound("staff member not found")
    for r in st.roles:
        if r.role == "owner" and "owner" not in who.roles:
            raise Forbidden("only an owner can manage an owner")
        require_admin(who, r.location_id)
    if not st.roles:
        require_admin(who, None)
    return st


def may_set_pin(who: Principal, st: Staff) -> bool:
    """F213 (owner's decision 31.12): a manager's PIN is a second person's word for a refund or a cash-out, so only the
    owner and that manager may change it. A cashier's, waiter's and cook's PIN is given by their manager as before."""
    return (who.demo or "owner" in who.roles or st.id == who.staff_id
            or not any(r.role in MANAGER_ROLES for r in st.roles))


def _require_pin_right(who: Principal, st: Staff) -> None:
    if not may_set_pin(who, st):
        raise Forbidden("only an owner or the manager themself can change the PIN of a manager")


def _assign_pin(st: Staff, pin: str, pepper: bytes | None) -> None:
    st.pin_hash, st.failed_pin_attempts, st.pin_locked_until = hash_secret(pin), 0, None
    st.pin_index = pin_index(pepper, st.tenant_id, pin) if pepper is not None else None


def end_till_sessions(s: Session, tenant_id: str, staff_ids: set[str], now: datetime) -> None:
    """Lock every till these people have open (office sessions rest on a password, not on the PIN)."""
    s.execute(update(AuthSession).where(AuthSession.tenant_id == tenant_id, AuthSession.staff_id.in_(staff_ids),
                                        AuthSession.kind == "till", AuthSession.revoked_at.is_(None))
              .values(revoked_at=now).execution_options(synchronize_session=False))


def set_pin(s: Session, who: Principal, staff_id: str, pin: str, now: datetime, pepper: bytes | None = None) -> None:
    """Uniqueness among the tenant's staff is the DATABASE's job
    (uq_staff_pin_index): two parallel assignments of one PIN cannot both win.

    Tills opened with the old PIN are locked (F197): a PIN is often replaced because somebody else knows it."""
    check_pin(pin)
    st = _managed_staff(s, who, staff_id)
    _require_pin_right(who, st)
    _assign_pin(st, pin, pepper)
    audit(s, now, "staff.pin_set", "ok", tenant_id=who.tenant_id, staff_id=who.staff_id,
          session_id=who.session_id, detail=f"target={st.id}")
    try:
        # First the person's row, then the sessions: a login with the old PIN holds that row until its session is saved.
        s.flush()
        end_till_sessions(s, st.tenant_id, {st.id}, now)
        s.commit()
    except IntegrityError as e:
        s.rollback()
        if not _pin_conflict(e):
            raise
        audit(s, now, "staff.pin_set", "conflict", tenant_id=who.tenant_id, staff_id=who.staff_id,
              session_id=who.session_id, detail=f"target={staff_id}")
        s.commit()
        raise PinUnavailable("this PIN cannot be used; choose another or let the system generate one") from e


def generate_pin(s: Session, who: Principal, staff_id: str, now: datetime, pepper: bytes | None) -> str:
    """#81 recommended path: the server picks a random unique PIN and returns it
    ONCE. Nobody learns which PINs colleagues hold (no 'taken' oracle)."""
    if pepper is None:
        raise InvalidGrant("PIN identity needs AXAR_POS_SECRET_KEY on the server")
    for _ in range(25):
        pin = "".join(secrets.choice("0123456789") for _ in range(NEW_PIN_LENGTH))
        try:
            check_pin(pin)
        except WeakSecret:
            continue
        try:
            set_pin(s, who, staff_id, pin, now, pepper)
            return pin
        except PinUnavailable:
            continue
    raise Conflict("could not find a free PIN; try again")


def set_register_grants(s: Session, who: Principal, staff_id: str, register_ids: list[int],
                        now: datetime) -> Staff:
    """Replace the registers a staff member may work on (#81, explicit).
    An empty list means NO till at all (not "all"). Only active registers at
    a location where the person holds a role can be granted. Takes effect at
    the next request of an open till session (``resolve_session``)."""
    from . import authority

    st = _managed_staff(s, who, staff_id)
    ids = sorted(set(register_ids))
    regs = s.scalars(select(Register).where(Register.tenant_id == who.tenant_id, Register.id.in_(ids))).all() \
        if ids else []
    if len(regs) != len(ids):
        raise NotFound("register not found")
    for reg in regs:
        require_admin(who, reg.location_id)
        if not reg.active:
            raise InvalidGrant(f"register {reg.code} is not active")
        if not roles_at(st, reg.location_id):
            raise InvalidGrant("give the staff member a role at this register's location first")
    # Diff, not replace: re-saving a register that is already granted must not
    # insert a duplicate row before the old one is deleted.
    keep = set(ids)
    for g in list(st.register_grants):
        if g.register_id not in keep:
            st.register_grants.remove(g)
    s.flush()
    have = {g.register_id for g in st.register_grants}
    for r in regs:
        if r.id not in have:
            st.register_grants.append(StaffRegisterGrant(tenant_id=who.tenant_id, register_id=r.id,
                                                         created_by=who.staff_id, created_at=now))
    audit(s, now, "staff.registers_set", "ok", tenant_id=who.tenant_id, staff_id=who.staff_id,
          session_id=who.session_id, detail=f"target={st.id} registers={ids or 'none'}")
    authority.refresh(s, who.tenant_id, now)   # #81 O2b: tills' permission snapshots date this change
    s.commit()
    return st


def set_back_office_credentials(s: Session, who: Principal, staff_id: str, *, login: str, password: str,
                                box: SecretBox, now: datetime) -> str:
    """Owner only. Returns the new TOTP secret ONCE (show as QR, never stored in clear)."""
    if "owner" not in who.roles and not who.demo:
        raise Forbidden("only an owner can set back-office credentials")
    require_admin(who)
    check_password(password)
    st = _managed_staff(s, who, staff_id)
    if not {r.role for r in st.roles} & set(MANAGER_ROLES):
        raise Forbidden("back-office login is only for managers and owners")
    secret = new_totp_secret()
    st.login, st.password_hash = login, hash_secret(password)
    st.credential_kind = "admin"
    st.totp_secret_enc, st.totp_last_step = box.seal(secret, aad=st.id), None
    st.failed_login_attempts, st.login_locked_until = 0, None
    s.execute(update(AuthSession).where(AuthSession.staff_id == st.id, AuthSession.kind.in_(("admin", "people")),
                                        AuthSession.revoked_at.is_(None)).values(revoked_at=now))
    audit(s, now, "staff.credentials_set", "ok", tenant_id=who.tenant_id, staff_id=who.staff_id,
          session_id=who.session_id, detail=f"target={st.id}")
    try:
        s.commit()
    except Exception as e:
        s.rollback()
        raise Conflict("this login is already used") from e
    return secret


def staff_version(st: Staff) -> str:
    """What the office saw of a person; a change based on an older picture is refused (F112)."""
    seen = [st.display_name, st.active, sorted((r.role, r.location_id or 0) for r in st.roles),
            sorted(g.register_id for g in st.register_grants)]
    return hashlib.sha256(json.dumps(seen).encode()).hexdigest()[:16]


def _lock_managed(s: Session, who: Principal, staff_id: str) -> Staff:
    """``_managed_staff`` with both people's rows held until the commit, always in id order. The manager's own
    roles are read again under the lock: two owners who remove each other at once cannot both succeed."""
    _managed_staff(s, who, staff_id)
    held = {x.id: x for x in s.scalars(
        select(Staff).where(Staff.tenant_id == who.tenant_id, Staff.id.in_({who.staff_id, staff_id}))
        .order_by(Staff.id).with_for_update().execution_options(populate_existing=True))}
    me = held.get(who.staff_id)
    if not who.demo and (me is None or not me.active or frozenset(r.role for r in me.roles) != who.roles
                         or frozenset(r.location_id for r in me.roles if r.role in MANAGER_ROLES) != who.location_ids):
        raise Forbidden("your own rights just changed")
    return _managed_staff(s, who, staff_id)


def _set_roles(s: Session, st: Staff, gone: list[StaffRole], new: set[tuple[str, int | None]]) -> None:
    """Give the ``new`` roles and take the ``gone`` ones without deleting a row (see ``StaffRole``)."""
    free = gone + list(s.scalars(select(StaffRole).where(StaffRole.staff_id == st.id, StaffRole.role == ENDED)
                                 .order_by(StaffRole.id)))
    for role, loc in sorted(new, key=lambda x: (x[0], x[1] or 0)):
        if free:
            row = free.pop(0)
            row.role, row.location_id = role, loc
        else:
            s.add(StaffRole(tenant_id=st.tenant_id, staff_id=st.id, role=role, location_id=loc))
    for row in free:
        row.role, row.location_id = ENDED, None
    s.flush()
    s.expire(st, ["roles"])


def change_staff(s: Session, who: Principal, staff_id: str, *, display_name: str,
                 roles: list[tuple[str, int | None]], register_ids: list[int], version: str, now: datetime) -> Staff:
    """F112: name, roles with places and tills of a person who stays the same person (PIN, history).

    The manager needs the right over the roles the person has AND over the ones they get, as when adding
    somebody. Open sessions follow at their next request (``resolve_session`` reads the roles)."""
    from . import authority

    name = " ".join(display_name.split())
    if not name or not name.isprintable():
        raise WeakSecret("a staff member needs a readable name")
    st = _lock_managed(s, who, staff_id)
    if not st.active:
        raise InvalidGrant("this staff member is deactivated")
    if (name, set(roles), set(register_ids)) == (st.display_name, {(r.role, r.location_id) for r in st.roles},
                                                 {g.register_id for g in st.register_grants}):
        return st                              # as it is already, also when the answer to the first try was lost
    if staff_version(st) != version:
        raise Conflict("this staff member was changed meanwhile")
    want, have = set(roles), {(r.role, r.location_id) for r in st.roles}
    _check_roles(s, who, sorted(want, key=lambda x: (x[0], x[1] or 0)), have)
    if not want:
        raise WeakSecret("at least one role is required")
    if want != have and st.id == who.staff_id:
        raise Forbidden("you cannot change your own roles")

    ids, held = set(register_ids), {g.register_id: g for g in st.register_grants}
    regs = {r.id: r for r in s.scalars(select(Register).where(Register.tenant_id == who.tenant_id,
                                                              Register.id.in_(ids | set(held))))}
    if ids - set(regs):
        raise NotFound("register not found")
    for n in sorted(ids):
        if n not in held:
            require_admin(who, regs[n].location_id)
            if not regs[n].active:
                raise InvalidGrant(f"register {regs[n].code} is not active")
        if not any(loc is None or loc == regs[n].location_id for _, loc in want):
            raise InvalidGrant("give the staff member a role at this register's location first")

    def record(event: str, detail: str) -> None:
        audit(s, now, event, "ok", tenant_id=who.tenant_id, staff_id=who.staff_id, session_id=who.session_id,
              detail=detail)

    def listed(pairs) -> str:
        return "[" + ",".join(sorted(f"{role}@{loc or 'all'}" for role, loc in pairs)) + "]"

    if name != st.display_name:
        # Only the old name: a receipt printed again finds in it who served then (``name_at``).
        was = "".join(c if c.isprintable() else " " for c in st.display_name)     # whole JSON within 300 characters
        record("staff.renamed", json.dumps({"target": st.id, "was": was}, ensure_ascii=False))
        st.display_name = name
        try:
            s.flush()
        except IntegrityError as e:
            s.rollback()
            raise Conflict("a staff member with this name already exists") from e
    if want != have:
        record("staff.roles_set", f"target={st.id} before={listed(have)} roles={listed(want)}")
        _set_roles(s, st, [r for r in st.roles if (r.role, r.location_id) not in want], want - have)
        from . import people_access
        people_access.invalidate(s,st,who.staff_id,now)
        if st.login is not None and st.credential_kind == "admin" and not {r for r, _ in want} & set(MANAGER_ROLES):
            # No office any more: the login ends and does not come back by itself with a later promotion.
            st.login = st.password_hash = st.totp_secret_enc = st.totp_last_step = None
            st.credential_kind = "admin"
            s.execute(update(AuthSession).where(AuthSession.staff_id == st.id, AuthSession.kind.in_(("admin", "people")),
                                                AuthSession.revoked_at.is_(None)).values(revoked_at=now))
    if ids != set(held):
        record("staff.registers_set", f"target={st.id} registers={sorted(ids) or 'none'}")
        for n in set(held) - ids:
            st.register_grants.remove(held[n])
        st.register_grants += [StaffRegisterGrant(tenant_id=who.tenant_id, register_id=n, created_by=who.staff_id,
                                                  created_at=now) for n in sorted(ids - set(held))]
    authority.refresh(s, who.tenant_id, now)   # #81 O2b: tills' permission snapshots date this change
    s.commit()
    return st


def name_at(s: Session, st: Staff, at: datetime) -> str:
    """The person's name at that moment: a receipt printed again must not change after a renaming (F112)."""
    for e in s.scalars(select(AuthEvent).where(AuthEvent.tenant_id == st.tenant_id, AuthEvent.event == "staff.renamed",
                                               AuthEvent.at > at).order_by(AuthEvent.id)):
        was = json.loads(e.detail)
        if was["target"] == st.id:
            return was["was"]
    return st.display_name


def deactivate_staff(s: Session, who: Principal, staff_id: str, now: datetime) -> Staff:
    from . import authority

    st = _lock_managed(s, who, staff_id)
    if st.id == who.staff_id:
        raise Forbidden("you cannot deactivate yourself")
    if "owner" not in who.roles and not who.demo and any(r.role in MANAGER_ROLES for r in st.roles):
        raise Forbidden("only an owner can take a manager out of work")      # owner's decision 01.01
    st.active = False
    from . import people_access
    people_access.invalidate(s,st,who.staff_id,now)
    from .models import PeoplePortalInvite
    s.execute(update(PeoplePortalInvite).where(PeoplePortalInvite.tenant_id==who.tenant_id,
        PeoplePortalInvite.staff_id==st.id,PeoplePortalInvite.used_at.is_(None),
        PeoplePortalInvite.revoked_at.is_(None)).values(revoked_at=now))
    st.pin_index = None  # #81: the PIN is free again; the hash stays for the record
    s.execute(update(AuthSession).where(AuthSession.staff_id == st.id, AuthSession.revoked_at.is_(None))
              .values(revoked_at=now))
    audit(s, now, "staff.deactivate", "ok", tenant_id=who.tenant_id, staff_id=who.staff_id,
          session_id=who.session_id, detail=f"target={st.id}")
    authority.refresh(s, who.tenant_id, now)   # #81 O2b: tills' permission snapshots date this change
    s.commit()
    return st


def return_staff(s: Session, who: Principal, staff_id: str, now: datetime, pepper: bytes | None) -> tuple[Staff, str]:
    """F124: somebody who left works here again as the same person, with the roles and tills they had.

    The old PIN may be a colleague's by now, so there is always a new one (shown once). An old office password and
    authenticator key do not come back to life: the owner gives office access again."""
    from . import authority

    if pepper is None:
        raise InvalidGrant("PIN identity needs AXAR_POS_SECRET_KEY on the server")
    for _ in range(25):
        pin = "".join(secrets.choice("0123456789") for _ in range(NEW_PIN_LENGTH))
        try:
            check_pin(pin)
        except WeakSecret:
            continue
        st = _lock_managed(s, who, staff_id)         # again after a rollback: the locks went with it
        if st.active:
            raise Conflict("this staff member already works here")
        _require_pin_right(who, st)                  # coming back always means a new PIN
        st.active = True
        _assign_pin(st, pin, pepper)
        st.login = st.password_hash = st.totp_secret_enc = st.totp_last_step = None
        st.credential_kind = "admin"
        st.failed_login_attempts, st.login_locked_until = 0, None
        audit(s, now, "staff.return", "ok", tenant_id=who.tenant_id, staff_id=who.staff_id,
              session_id=who.session_id, detail=f"target={st.id}")
        try:
            s.flush()
        except IntegrityError as e:
            s.rollback()
            if _pin_conflict(e):
                continue                             # another person holds it: draw again, nothing was saved
            raise
        authority.refresh(s, who.tenant_id, now)     # #81 O2b: tills' permission snapshots date this change
        s.commit()
        return st, pin
    raise Conflict("could not find a free PIN; try again")


# --------------------------------------------------------------- bootstrap


def bootstrap_owner(s: Session, *, tenant_id: str, tenant_name: str, owner_name: str, login: str,
                    password: str, pin: str | None, box: SecretBox, now: datetime,
                    pepper: bytes | None = None) -> tuple[Staff, str]:
    """First owner of a tenant (admin CLI, owner DB connection). Refuses if the
    tenant already has an owner, so it cannot be used to take over a tenant."""
    check_password(password)
    if pin is not None:
        check_pin(pin)
    tenant = s.get(Tenant, tenant_id)
    if tenant is None:
        tenant = Tenant(id=tenant_id, name=tenant_name)
        s.add(tenant)
        s.flush()
    has_owner = s.scalar(select(StaffRole.id).where(StaffRole.tenant_id == tenant_id, StaffRole.role == "owner"))
    if has_owner is not None:
        raise Conflict("this tenant already has an owner; use the back office")
    st = Staff(id=str(uuid.uuid4()), tenant_id=tenant_id, display_name=owner_name, login=login,
               password_hash=hash_secret(password), created_at=now)
    if pin:
        _assign_pin(st, pin, pepper)
    secret = new_totp_secret()
    st.totp_secret_enc = box.seal(secret, aad=st.id)
    st.roles = [StaffRole(tenant_id=tenant_id, role="owner", location_id=None)]
    s.add(st)
    audit(s, now, "bootstrap.owner", "ok", tenant_id=tenant_id, staff_id=st.id)
    s.commit()
    return st, secret
