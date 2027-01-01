"""#81 O2b (first slice): who may work on a till, as a signed, versioned snapshot.

CENTRAL issues one snapshot per enrolled, register-bound device: the staff who
may work on that register, their roles there, the managers who may approve
there, and the offline limit. It holds staff ids, roles and a mark that changes
with the person's PIN (``edge_login.credential``) - no names, no PIN, no PIN
hash or index. A new version is written when the content changes:
at once when OFFICE deactivates a person or changes their registers, otherwise
at the device's next contact.

EDGE verifies the Ed25519 signature with the central public key it was set up
with, never goes back to an older version, refuses a sale or refund by anyone
the snapshot does not list, and stamps the version on every journal entry.

INGEST never trusts the names in a journal entry. For an enrolled device it
checks the version the till claims, whether that version had run out, whether
the person was still allowed when the entry was made, the approver of a refund
and the entry's time. What does not hold is quarantined, never dropped.

The snapshot says WHO may work; that the person at the till IS that one is
checked by ``edge_login``. Not covered: a till whose own software has been
replaced - it can still backdate an entry as far as its previous accepted entry,
and name any allowed person.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import datetime, timedelta

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import auth
from .models import Device, DeviceInbox, PermissionSnapshot, Staff
from .services import REFUND_ROLES, DomainError

TOLERANCE = timedelta(minutes=5)        # same clock tolerance as offline.guard
_VOLATILE = ("version", "issued_at")


class AuthorityMissing(DomainError):
    status_code = 423
    code = "authority_missing"


class AuthorityDenied(DomainError):
    status_code = 403
    code = "authority_denied"


class UntrustedSnapshot(ValueError):
    pass


def _canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


# ------------------------------------------------------------------- signing


def _private_key(secret_key: str) -> Ed25519PrivateKey:
    root = base64.urlsafe_b64decode(secret_key + "=" * (-len(secret_key) % 4))
    return Ed25519PrivateKey.from_private_bytes(hmac.new(root, b"axar-pos/authority/v1", hashlib.sha256).digest())


def public_key(secret_key: str) -> str:
    """What a till is set up with (AXAR_POS_CENTRAL_PUBLIC_KEY). Not a secret."""
    raw = _private_key(secret_key).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return base64.urlsafe_b64encode(raw).decode()


def _sign(secret_key: str, body: str) -> str:
    return base64.urlsafe_b64encode(_private_key(secret_key).sign(body.encode())).decode()


def _signature_ok(public: str | None, body: str, signature: str | None) -> bool:
    try:
        key = Ed25519PublicKey.from_public_bytes(base64.urlsafe_b64decode(public or ""))
        key.verify(base64.urlsafe_b64decode(signature or ""), body.encode())
        return True
    except (InvalidSignature, ValueError):
        return False


# ------------------------------------------------------------------- central


def _latest(s: Session, tenant_id: str, device_id: str) -> PermissionSnapshot | None:
    return s.scalar(select(PermissionSnapshot).where(
        PermissionSnapshot.tenant_id == tenant_id, PermissionSnapshot.device_id == device_id)
        .order_by(PermissionSnapshot.version.desc()).limit(1))


def _content(s: Session, device: Device) -> dict:
    from . import edge_login, offline

    staff = {}
    for st in s.scalars(select(Staff).where(Staff.tenant_id == device.tenant_id, Staff.active.is_(True))
                        .execution_options(populate_existing=True)):
        roles = auth.roles_at(st, device.location_id)
        till = auth.may_work_on(st, device)
        if till or roles & set(REFUND_ROLES):      # a manager approves without a till grant of their own
            staff[st.id] = {"roles": sorted(roles), "till": till, "credential": edge_login.credential(st.pin_hash)}
    return {"tenant_id": device.tenant_id, "device_id": device.id, "register_id": device.register_id,
            "location_id": device.location_id, "staff": staff,
            "offline_limit_hours": offline.offline_limit_hours(s, device.tenant_id)}


def _same(row: PermissionSnapshot | None, content: dict) -> bool:
    return row is not None and {k: v for k, v in json.loads(row.body).items() if k not in _VOLATILE} == content


def _issue_if_changed(s: Session, device: Device, now: datetime) -> PermissionSnapshot:
    from .journal import _counter

    s.flush()
    last = _latest(s, device.tenant_id, device.id)
    if _same(last, _content(s, device)):
        return last
    # The tenant counter row is held until commit: issuers take turns, and what
    # is read after taking it includes everything an earlier issuer committed.
    seed = select(func.coalesce(func.max(PermissionSnapshot.version), 0) + 1).where(
        PermissionSnapshot.tenant_id == device.tenant_id).scalar_subquery()
    version = _counter(s, device.tenant_id, "authority", seed)
    last, content = _latest(s, device.tenant_id, device.id), _content(s, device)
    if _same(last, content):
        return last
    row = PermissionSnapshot(tenant_id=device.tenant_id, version=version, device_id=device.id, issued_at=now,
                             body=_canonical({**content, "version": version, "issued_at": now.isoformat()}))
    s.add(row)
    s.flush()
    return row


def for_device(s: Session, *, tenant_id: str, device_id: str, secret_key: str | None, now: datetime) -> dict | None:
    """The current snapshot for a sync answer; None for a device that is not
    enrolled, bound and active (such a device may not sell at all)."""
    device = s.scalar(select(Device).where(Device.tenant_id == tenant_id, Device.id == device_id))
    if secret_key is None or device is None or device.revoked_at is not None or device.register_id is None:
        return None
    row = _issue_if_changed(s, device, now)
    out = {"body": row.body, "signature": _sign(secret_key, row.body)}
    s.commit()
    return out


def refresh(s: Session, tenant_id: str, now: datetime) -> None:
    """Call in the transaction that takes a person's permission away: the new
    version dates the change, so entries made after it can be told apart.
    Only snapshots issued here count (one received from a centre is signed)."""
    for device in s.scalars(select(Device).where(Device.tenant_id == tenant_id, Device.revoked_at.is_(None),
                                                 Device.register_id.is_not(None)).order_by(Device.id)).all():
        last = _latest(s, tenant_id, device.id)
        if last is not None and last.signature is None:
            _issue_if_changed(s, device, now)


def problem(s: Session, *, tenant_id: str, device_id: str, seq: int, entry_at: datetime | None, payload: dict,
            now: datetime, refund: bool, permission: str = "sale", manager: bool = False) -> str | None:
    """Why this journal entry of an ENROLLED device is not proven allowed.
    ``manager``: the person must be one here, or a different one approved it."""
    if entry_at is None:
        return "entry has no valid time"
    if entry_at > now + TOLERANCE:
        return "entry is dated in the future"
    version = payload.get("authority_version")
    if type(version) is not int or not 0 < version < 2**31:
        return "entry names no permission version"
    snap = s.get(PermissionSnapshot, (tenant_id, version))
    if snap is None or snap.device_id != device_id:
        return f"permission version {version} was never issued to this device"
    if entry_at < snap.issued_at - TOLERANCE:
        return f"entry is older than its permission version {version}"
    prior = s.scalar(select(DeviceInbox).where(
        DeviceInbox.tenant_id == tenant_id, DeviceInbox.device_id == device_id, DeviceInbox.seq < seq,
        DeviceInbox.status.in_(("accepted", "resolved"))).order_by(DeviceInbox.seq.desc()).limit(1))
    if prior is not None:
        if prior.entry_at is not None and entry_at < prior.entry_at - TOLERANCE:
            return "entry is dated before the previous entry of this device"
        before = json.loads(prior.payload).get("authority_version")
        if type(before) is int and version < before:
            return f"permission version went back from {before} to {version}"
    mine = select(PermissionSnapshot).where(PermissionSnapshot.tenant_id == tenant_id,
                                            PermissionSnapshot.device_id == device_id)
    newer = s.scalar(mine.where(PermissionSnapshot.version > version).order_by(PermissionSnapshot.version).limit(1))
    body = json.loads(snap.body)
    if newer is not None and entry_at > newer.issued_at + timedelta(hours=body["offline_limit_hours"]) + TOLERANCE:
        return f"permission version {version} had expired"
    in_force = json.loads(_in_force(s, snap, entry_at).body)
    for b, when in ((body, "in the till's permission version"), (in_force, "when the entry was made")):
        why = _denied(b, payload.get("cashier_id"), "refund.request" if refund else permission)
        if why is None and refund:
            why = _approver_denied(b, payload.get("cashier_id"), payload.get("approved_by"), payload.get("role"))
        if why:
            return f"{why} {when}"
    if manager and _manager_in_all((body, in_force), payload.get("cashier_id"), payload.get("approved_by")) is None:
        return "no manager or owner approved this in both the till's permission version and the one when the entry was made"
    return None


def discount_manager(s: Session, *, tenant_id: str, device_id: str, version, entry_at: datetime | None, by: str,
                     approved_by: str | None) -> str | None:
    """The one person proven to be the manager behind a discount above the limit, by the same two versions as
    the entry itself (``problem``, which checked the version and the time): the till's own and the one in force."""
    snap = s.get(PermissionSnapshot, (tenant_id, version)) if type(version) is int and 0 < version < 2**31 else None
    if snap is None or snap.device_id != device_id or entry_at is None:
        return None
    return _manager_in_all((json.loads(snap.body), json.loads(_in_force(s, snap, entry_at).body)), by, approved_by)


def _in_force(s: Session, snap: PermissionSnapshot, at: datetime) -> PermissionSnapshot:
    """The newest version issued to the device by ``at``, at least ``snap``."""
    return s.scalar(select(PermissionSnapshot).where(
        PermissionSnapshot.tenant_id == snap.tenant_id, PermissionSnapshot.device_id == snap.device_id,
        PermissionSnapshot.issued_at <= at, PermissionSnapshot.version >= snap.version)
        .order_by(PermissionSnapshot.version.desc()).limit(1)) or snap


def ever_on_till(s: Session, tenant_id: str, device_id: str, staff_id: str) -> bool:
    """Did any version issued to this device let the person work on it?"""
    return any(json.loads(b)["staff"].get(staff_id, {}).get("till") for b in s.scalars(select(PermissionSnapshot.body).where(
        PermissionSnapshot.tenant_id == tenant_id, PermissionSnapshot.device_id == device_id)))


def _denied(body: dict, staff_id, permission: str) -> str | None:
    person = body["staff"].get(staff_id) if isinstance(staff_id, str) else None
    if person is None or not person["till"]:
        return "staff member was not allowed on this register"
    if not set(person["roles"]) & set(auth.PERMISSIONS[permission]):
        return f"staff member's role did not allow {permission}"
    return None


def _approver_denied(body: dict, staff_id, approver_id, role) -> str | None:
    person = body["staff"].get(approver_id) if isinstance(approver_id, str) else None
    if approver_id == staff_id:
        return "refund was approved by the person who made it, not by a different manager"
    if person is None or role not in REFUND_ROLES or role not in person["roles"]:
        return "refund approver was not a manager or owner here"
    return None


def _manager_in_all(bodies: tuple[dict, ...], staff_id, approver_id) -> str | None:
    """The approver, else the person who acted, who is a manager in EVERY version. One person must be:
    two people who swapped roles between the versions do not add up to a manager."""
    for who in (approver_id, staff_id):
        if isinstance(who, str) and all(
                set(b["staff"].get(who, {}).get("roles", ())) & set(auth.MANAGER_ROLES) for b in bodies):
            return who
    return None


# ---------------------------------------------------------------------- edge


def store(s: Session, *, tenant_id: str, device_id: str, answer: dict, public: str | None,
          now: datetime) -> None:
    """Keep a snapshot from a sync answer. Raises UntrustedSnapshot unless the
    centre signed it for exactly this till. An older one than the till already
    has is ignored (a late or replayed answer)."""
    body = answer.get("body") if isinstance(answer, dict) else None
    if not isinstance(body, str) or not _signature_ok(public, body, answer.get("signature")):
        raise UntrustedSnapshot("permission snapshot is not signed by the central server of this till")
    b = json.loads(body)
    if b["tenant_id"] != tenant_id or b["device_id"] != device_id:
        raise UntrustedSnapshot("permission snapshot belongs to another till")
    last = _latest(s, tenant_id, device_id)
    if last is not None and b["version"] <= last.version:
        return
    s.add(PermissionSnapshot(tenant_id=tenant_id, version=b["version"], device_id=device_id, body=body,
                             issued_at=datetime.fromisoformat(b["issued_at"]), signature=answer["signature"]))
    from . import edge_login
    edge_login.mirror(s, tenant_id, b)
    if last is not None:
        # F197: a till opened with a PIN that has been replaced since, or by somebody who left since, is locked.
        # Whoever left is compared too: they may come back before their old session runs out.
        before = {who: p["credential"] for who, p in json.loads(last.body)["staff"].items() if "credential" in p}
        auth.end_till_sessions(s, tenant_id, {who for who, mark in before.items()
                                              if mark != b["staff"].get(who, {}).get("credential")}, now)
    s.commit()


def current_version(s: Session, tenant_id: str, device_id: str) -> int | None:
    row = _latest(s, tenant_id, device_id)
    return row.version if row else None


def trusted(s: Session, settings, tenant_id: str) -> dict:
    """The till's current permissions, after checking the centre's signature again."""
    row = _latest(s, tenant_id, settings.edge_device_id)
    if row is None:
        raise AuthorityMissing("this till has not received its staff permissions yet; connect it to the "
                               "central server once before selling")
    if not _signature_ok(settings.central_public_key, row.body, row.signature):
        raise AuthorityMissing("the staff permissions on this till are not signed by its central server")
    return json.loads(row.body)


def guard(s: Session, settings, tenant_id: str, *, staff_id: str, permission: str = "sale") -> None:
    """EDGE, before a new money operation, next to the offline limit."""
    if settings.demo_identity and _latest(s, tenant_id, settings.edge_device_id) is None:
        return                                     # tests/dev: a synthetic till that was never enrolled
    why = _denied(trusted(s, settings, tenant_id), staff_id, permission)
    if why:
        raise AuthorityDenied(why)
