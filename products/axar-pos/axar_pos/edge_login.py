"""#81 O2b (second slice), EDGE: unlock a till with a PIN when the centre does not answer.

The centre stays the only place where a PIN is set and checked. The till never
receives a PIN list, a PIN hash or an index:

1. Every PIN login on the till asks the centre first. Its "yes" names the
   person and carries this till's signed staff permissions.
2. Only then does the till keep its OWN verifier of the PIN just typed here: an
   Argon2id hash with a salt of its own and a blind index under the till's own
   key. So a till knows only people who unlocked THIS till while it was online.
3. When the centre does not answer, that verifier decides, but only within the
   offline limit and only for a person the current signed permissions list.

A verifier is bound to the ``credential`` mark of the person in the signed
permissions. The mark changes with the PIN, so after a PIN change in OFFICE the
old PIN stops working here at the till's next contact, like a deactivation.

A definite "no" from the centre is final; the till never falls back after it.

Known limit: new PINs have exactly 4 digits (legacy credentials may be longer). Whoever takes the till's disk AND its key can
try them all and learn the PINs of the people in point 2. Disk encryption and
revoking the device belong to the edge packaging work (#72)."""

from __future__ import annotations

import hashlib
import http.client
import json
from datetime import datetime
from typing import Callable
from urllib.parse import urlsplit

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import auth, authority, offline
from .models import AuthSession, Device, Staff, StaffRegisterGrant, StaffRole
from .services import Forbidden

# (pin, device token) -> (HTTP status, JSON) of the centre's PIN login, or an
# exception when there is no answer. ``over_http`` is the real one.
CentralPinLogin = Callable[[str, str], "tuple[int, dict | None]"]

NO_ANSWER = None
TIMEOUT_S = 3.0          # a person is waiting; the till's own page gives up after 8 s


def over_http(url: str) -> CentralPinLogin:
    """AXAR_POS_CENTRAL_URL. HTTPS only (the PIN travels in it), except to this machine itself."""
    u = urlsplit(url)
    local = u.hostname in ("127.0.0.1", "localhost", "::1")
    if not u.hostname or not (u.scheme == "https" or (u.scheme == "http" and local)):
        raise ValueError("AXAR_POS_CENTRAL_URL must be an https:// address")
    kind = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection

    def ask(pin: str, device_token: str) -> tuple[int, dict | None]:
        conn = kind(u.hostname, u.port, timeout=TIMEOUT_S)
        try:
            conn.request("POST", u.path.rstrip("/") + "/api/v1/auth/pin-login",
                         json.dumps({"pin": pin, "with_authority": True}),
                         {"Content-Type": "application/json", "X-Device-Token": device_token})
            r = conn.getresponse()
            return r.status, json.loads(r.read(1_000_000))
        finally:
            conn.close()
    return ask


class PinNotKnownHere(auth.InvalidCredentials):
    """No match on the till itself. One answer for every PIN, so it tells nothing about whose it is."""
    code = "pin_not_known_here"

    def __init__(self):
        super().__init__("See kassa seda PIN-i ei tunne. Kontrolli PIN-i. Ilma keskserveri ühenduseta toimib ainult "
                         "PIN, millega on selles kassas varem ühendusega sisse logitud.")


def credential(pin_hash: str | None) -> str | None:
    """A mark that changes whenever the PIN is set. Not a verifier: the hash
    string holds a random 128-bit salt, which never leaves the centre."""
    return hashlib.sha256(b"axar-pos/credential/v1\x00" + pin_hash.encode()).hexdigest()[:32] if pin_hash else None


def _bound(pin: str, mark: str) -> str:
    return f"{pin}\x00{mark}"


def binder(s: Session, settings, tenant_id: str) -> Callable[[Staff, str], str | None]:
    """For ``auth``: the text whose hash the till keeps for this person now,
    or None when the current signed permissions do not vouch for them."""
    people = authority.trusted(s, settings, tenant_id)["staff"]

    def secret(st: Staff, pin: str) -> str | None:
        mark = (people.get(st.id) or {}).get("credential")
        return _bound(pin, mark) if mark else None
    return secret


def _ask(central: CentralPinLogin | None, pin: str, device_token: str) -> tuple[int, dict] | None:
    if central is None:
        return NO_ANSWER
    try:
        status, data = central(pin, device_token)
    except Exception:  # network down, timeout: no answer (never log the request, it holds the PIN)
        return NO_ANSWER
    if not isinstance(data, dict):
        return NO_ANSWER          # a proxy or captive portal, not the centre
    if status == 200:
        person = data.get("staff")
        ok = (isinstance(person, dict) and isinstance(person.get("id"), str) and
              isinstance(person.get("display_name"), str) and isinstance(data.get("credential"), str)
              and isinstance(data.get("authority"), dict))
        return (status, data) if ok else NO_ANSWER
    return (status, data) if status in (401, 403, 429) and isinstance(data.get("error"), str) else NO_ANSWER


def _refused(s: Session, device: Device, pin: str, pepper: bytes, answer: tuple[int, dict],
             now: datetime, ip: str | None) -> None:
    """The centre said no: forget what this till kept, then say the same."""
    status, data = answer
    device = auth._lock_device(s, device)
    if status == 429:
        # The central lock must survive a broken connection and a process restart.
        # The wire does not report its remaining duration. Use the maximum central
        # backoff locally; a subsequent verified central YES can clear it sooner.
        device.failed_pin_attempts = max(device.failed_pin_attempts, auth.LOCK_AFTER)
        device.pin_locked_until = max(device.pin_locked_until or now, now + auth.LOCK_MAX)
        auth.audit(s, now, "login.pin", "locked", tenant_id=device.tenant_id,
                   device_id=device.id, ip=ip, detail="mode=edge_central")
        s.commit()
        raise auth.Locked("too many wrong PINs; try again later")
    if data["error"] == "invalid_credentials":
        # One budget for this till, across both online and offline guesses.
        device.failed_pin_attempts += 1
        if device.failed_pin_attempts >= auth.LOCK_AFTER:
            device.pin_locked_until = max(device.pin_locked_until or now,
                                          now + auth._backoff(device.failed_pin_attempts))
        auth.audit(s, now, "login.pin", "fail", tenant_id=device.tenant_id,
                   device_id=device.id, ip=ip, detail="mode=edge_central reason=no_match")
    kept = update(Staff).where(Staff.tenant_id == device.tenant_id).values(pin_hash=None, pin_index=None)
    if data["error"] != "unauthorized":                  # this PIN; "unauthorized" = the till itself (revoked)
        kept = kept.where(Staff.pin_index == auth.pin_index(pepper, device.tenant_id, pin))
    s.execute(kept.execution_options(synchronize_session=False))
    s.commit()
    if data["error"] == "invalid_credentials":
        raise auth.InvalidCredentials("wrong PIN")
    if status == 401:
        raise auth.Unauthorized("the central server does not accept this till")
    raise Forbidden("the central server refused this login")


def _learn(s: Session, settings, device: Device, pin: str, pepper: bytes, data: dict, now: datetime) -> Staff:
    person = data["staff"]
    index = auth.pin_index(pepper, device.tenant_id, pin)
    s.execute(update(Staff).where(Staff.tenant_id == device.tenant_id, Staff.pin_index == index,
                                  Staff.id != person["id"]).values(pin_hash=None, pin_index=None)
              .execution_options(synchronize_session=False))
    st = s.get(Staff, person["id"], populate_existing=True)
    if st is None:
        st = Staff(id=person["id"], tenant_id=device.tenant_id, display_name=person["display_name"], created_at=now)
        s.add(st)
    st.display_name = person["display_name"]
    st.pin_hash, st.pin_index = auth.hash_secret(_bound(pin, data["credential"])), index
    st.failed_pin_attempts = device.failed_pin_attempts = 0
    st.pin_locked_until = device.pin_locked_until = None
    s.flush()
    mirror(s, device.tenant_id, authority.trusted(s, settings, device.tenant_id))
    return st


def mirror(s: Session, tenant_id: str, body: dict) -> None:
    """Bring the people this till knows in line with its signed permissions.
    ``auth.resolve_session`` reads these rows on every request, so a withdrawn
    permission ends an open session too."""
    device = s.get(Device, body["device_id"])
    if device is None:
        return                                            # a till without its own identity (tests/dev)
    for st in s.scalars(select(Staff).where(Staff.tenant_id == tenant_id).execution_options(populate_existing=True)):
        person = body["staff"].get(st.id)
        st.active = person is not None
        roles = set(person["roles"]) if person else set()
        till = bool(person and person["till"] and device.register_id is not None)
        # Diff, not replace: a kept role must not be inserted again before the old row is deleted.
        have = {r.role: r for r in st.roles}
        for role in have.keys() - roles:
            st.roles.remove(have[role])
        for role in sorted(roles - have.keys()):
            st.roles.append(StaffRole(tenant_id=tenant_id, role=role, location_id=device.location_id))
        if {g.register_id for g in st.register_grants} != ({device.register_id} if till else set()):
            st.register_grants = [StaffRegisterGrant(
                tenant_id=tenant_id, register_id=device.register_id, created_by="central",
                created_at=datetime.fromisoformat(body["issued_at"]))] if till else []
    s.flush()


def pin_login(s: Session, *, device: Device, device_token: str, pin: str, settings, now: datetime, ip: str | None,
              pepper: bytes) -> tuple[AuthSession, str, Staff]:
    from .db import bind_tenant

    tenant_id = device.tenant_id
    if device.id != settings.edge_device_id:
        raise auth.Unauthorized("this device is not the till this node was set up for")
    s.rollback()                                          # no open transaction while the network is asked
    answer = _ask(settings.central_pin_login, pin, device_token)
    bind_tenant(s, tenant_id)
    if answer is not NO_ANSWER and answer[0] != 200:
        _refused(s, device, pin, pepper, answer, now, ip)
    if answer is not NO_ANSWER:
        try:
            offline.take_contact(s, tenant_id=tenant_id, device_id=device.id, data=answer[1], now=now,
                                 public=settings.central_public_key)
        except authority.UntrustedSnapshot:
            answer = NO_ANSWER                            # not our centre: as if nobody had answered
    device = auth._lock_device(s, device)
    if answer is not NO_ANSWER:
        st, mode = _learn(s, settings, device, pin, pepper, answer[1], now), "central"
    else:
        offline.refuse_if_blocked(s, tenant_id=tenant_id, device_id=device.id, now=now)
        try:
            st = auth._identify_by_pin(s, device=device, pin=pin, pepper=pepper, now=now, ip=ip,
                                       secret=binder(s, settings, tenant_id))
        except auth.InvalidCredentials as e:
            raise PinNotKnownHere() from e
        mode = "offline"
    if not auth.may_work_on(st, device):
        s.rollback()
        raise authority.AuthorityDenied("staff member is not allowed on this register")
    sess, raw = auth._new_session(s, staff=st, device=device, kind="till", mfa=False, settings=settings, now=now)
    auth.audit(s, now, "login.pin", "ok", tenant_id=tenant_id, staff_id=st.id, device_id=device.id,
               session_id=sess.id, ip=ip, detail=f"mode=edge_{mode}")
    s.commit()
    return sess, raw, st
