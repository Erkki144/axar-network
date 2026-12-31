"""#72 / #81: set up a till's own node with the one-time code from OFFICE.

The installer gives the node two things: where the centre is
(``AXAR_POS_CENTRAL_URL``) and a file of its own (``AXAR_POS_EDGE_STATE``).
Whoever opens the till types the code OFFICE made for that register. The node
passes it on to the centre and takes over everything a sale needs: the company,
the place, the register, VAT rates, products, approved prices, the POS limits
and the centre's public key. People are not part of it: each one is learnt at
their first PIN login (``edge_login``).

The node makes its device token itself and saves it BEFORE it asks. When the
answer gets lost, the same code with the same token gives the same device
again, so a cut line never uses up a code or leaves a second till behind.

The file and the database belong together:

* device named, database has it     -> the till works;
* database empty, ``ready`` not set -> not set up yet, or interrupted: enter a code;
* database empty, ``ready`` set     -> the database was lost. Its journal cannot be
  continued, so the node starts over as a NEW device; the old file is kept;
* database in use, file unknown     -> refused: it may hold sales not sent yet.
"""

from __future__ import annotations

import base64
import binascii
import http.client
import json
import logging
import os
import secrets
import threading
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from cryptography.exceptions import InvalidTag
from sqlalchemy import func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from . import auth, authority, combos, discounts, edge_sync, journal, local_key, sync, time_prices
from .models import (Device, DeviceInbox, Location, PosSettings, PriceList, PriceVersion, Product, ProductBarcode, ProductExtra,
                     ProductGroup, Register, Sale, TaxRate, Tenant)
from .services import Conflict, DomainError

log = logging.getLogger("axar.edge_setup")

TIMEOUT_S = 6.0                   # the till's page gives up after 8 s; trying again is safe
MAX_ANSWER = 30_000_000
FORMAT = 1
_ONE = threading.Lock()           # a double tap must not set the node up twice

# (code, device token) -> (HTTP status, JSON); an exception = no answer
CentralEnroll = Callable[[str, str], "tuple[int, dict | None]"]


class CentreUnreachable(DomainError):
    status_code = 503
    code = "centre_unreachable"


class SetupRefused(Conflict):
    code = "edge_setup_refused"


# ------------------------------------------------------------------- central

_GROUP = ("id", "parent_id", "name", "sort", "active")
_PRODUCT = ("id", "sku", "name", "price_cents", "tax_category", "category", "active", "stock_mode", "group_id",
            "short_name", "kind", "hidden_at_till", "description", "version", "prep_station", "variant_of_id",
            "variant_label")
_EXTRA = ("id", "extra_id", "product_id", "group_id")
_PRICE = ("id", "product_id", "price_list_id", "price_cents", "valid_from", "decided_at")
_TAX = ("category", "rate_bp", "valid_from", "valid_to")
_LIMITS = ("offline_limit_hours", "open_price_max_cents", "discount_free_pct", "refund_free_cents",
           "refund_free_staff_cents_24h")
_RULES = ("business_timezone", "business_day_cutoff_hour", "cash_rounding_step_cents")


def put_courses(s: Session, tid: str, goods: dict) -> int:
    """What the centre says of the courses; an older centre does not speak of them and nothing changes."""
    if "courses" not in goods:
        return 0
    said, n = {r["id"]: r["course"] for r in goods["courses"]}, 0
    s.flush()
    for g in s.scalars(select(ProductGroup).where(ProductGroup.tenant_id == tid)):
        if g.course != said.get(g.id):
            g.course, n = said.get(g.id), n + 1
    return n


def _out(row, fields) -> dict:
    values = ((f, getattr(row, f)) for f in fields)
    return {f: v.isoformat() if isinstance(v, date) else v for f, v in values}


def _price(v: PriceVersion) -> dict:
    """``follows_base`` is there only when it is so: an older till reads every other price as before."""
    return {**_out(v, _PRICE), **({"follows_base": True} if v.follows_base else {})}


def _last_claimed_number(s: Session, tenant_id: str, register_id: int) -> int:
    """The highest receipt number the tills of this register printed, by their own journals. An entry that
    waits for review or was dismissed has no sale row here, and a recorded one may have another number here."""
    last = 0
    for device_id in s.scalars(select(Device.id).where(Device.tenant_id == tenant_id,
                                                       Device.register_id == register_id)).all():
        before = None
        while True:                                 # a till's numbers only grow: its newest readable one is enough
            q = select(DeviceInbox).where(DeviceInbox.tenant_id == tenant_id, DeviceInbox.device_id == device_id,
                                          DeviceInbox.entry_type == "sale")
            row = s.scalar((q if before is None else q.where(DeviceInbox.seq < before))
                           .order_by(DeviceInbox.seq.desc()).limit(1))
            if row is None:
                break
            before, expect = row.seq, sync.review_payload(row).get("expect")
            n = expect.get("register_receipt_no") if isinstance(expect, dict) else None
            if type(n) is int and 1 <= n <= journal.MAX_RECEIPT_NO:
                last = max(last, n)
                break
    return last


def _give_prefix(s: Session, reg: Register) -> None:
    """A till with its own database must print numbers that are unique in the whole company and go on
    after a lost database. Without a prefix it would print a plain count that starts at 1 on every
    till. The register gets "K<id>" (K1-000123) unless OFFICE chose one; it stays on the register."""
    if reg.receipt_prefix is None:
        taken = set(s.scalars(select(Register.receipt_prefix).where(Register.tenant_id == reg.tenant_id,
                                                                    Register.receipt_prefix.is_not(None))))
        reg.receipt_prefix = next(p for p in (f"{c}{reg.id}"[:8] for c in "KTRABCDEFGH") if p not in taken)


def goods(s: Session, device: Device) -> dict:
    """CENTRAL: what the node of this device sells and by which limits. No people, no costs, no stock.
    The same answer until something changes in OFFICE (``edge_catalog`` compares it)."""
    tid = device.tenant_id
    loc, reg = s.get(Location, device.location_id), s.get(Register, device.register_id)

    def rows(model, fields, *where):
        return [_out(r, fields) for r in s.scalars(select(model).where(model.tenant_id == tid, *where)
                                                   .order_by(model.id))]
    _give_prefix(s, reg)
    limits = s.get(PosSettings, tid)
    # Every approved price, also future ones: they start at their own time without a connection.
    here = or_(PriceVersion.price_list_id.is_(None), PriceVersion.price_list_id == loc.price_list_id)
    return {
        "tenant": {"id": tid, "name": s.get(Tenant, tid).name},
        "location": _out(loc, ("id", "code", "name", "price_list_id", "kds_warn_min", "kds_late_min")),
        "register": _out(reg, ("id", "code", "name", "receipt_prefix", "receipt_floor")),
        "tax_rates": [_out(r, _TAX) for r in s.scalars(select(TaxRate).order_by(TaxRate.id))],
        "price_list": _out(s.get(PriceList, loc.price_list_id), ("id", "name", "active"))
        if loc.price_list_id else None,
        "groups": rows(ProductGroup, _GROUP),
        "products": rows(Product, _PRODUCT),
        "barcodes": rows(ProductBarcode, ("id", "product_id", "code")),
        "extras": rows(ProductExtra, _EXTRA),
        # beside the groups, not in them: a till of an older version takes a group's fields as they come
        "courses": [{"id": i, "course": c} for i, c in s.execute(select(ProductGroup.id, ProductGroup.course).where(
            ProductGroup.tenant_id == tid, ProductGroup.course.is_not(None)).order_by(ProductGroup.id))],
        "discounts": discounts.for_edge(s, tid, loc.id),      # beside the goods for the same reason
        "combos": combos.for_edge(s, tid, loc.id),
        "time_prices": time_prices.for_edge(s, tid, loc.id),
        "prices": [_price(v) for v in s.scalars(select(PriceVersion).where(
            PriceVersion.tenant_id == tid, PriceVersion.status == "approved", here).order_by(PriceVersion.id))],
        "limits": _out(limits, _LIMITS) if limits else None,
    }


def package(s: Session, device: Device, settings) -> dict:
    """CENTRAL: everything a new node needs, with a receipt series that goes on after the last known number."""
    out = goods(s, device)
    reg = out["register"]
    last = s.scalar(select(func.max(Sale.register_receipt_no)).where(Sale.tenant_id == device.tenant_id,
                                                                     Sale.register_id == reg["id"])) or 0
    last = max(last, _last_claimed_number(s, device.tenant_id, reg["id"]))
    return {**out, "register": {**reg, "receipt_floor": max(last + 1, reg["receipt_floor"] or 1)},
            "format": FORMAT,
            "public_key": authority.public_key(settings.secret_key),
            "rules": {k: getattr(settings, k) for k in _RULES}}


# ------------------------------------------------------------- edge: the file


_NOT_IN_FILE = ("path", "local_key")
_SEAL = "axar till identity v1"


def _box(key: bytes) -> auth.SecretBox:
    return auth.SecretBox(base64.urlsafe_b64encode(local_key.derived(key, "identity")).decode())


@dataclass
class State:
    """The node's own secrets and what the centre told it (AXAR_POS_EDGE_STATE)."""
    path: str
    secret_key: str
    device_token: str
    ready: bool = False                      # the database really received the setup
    device_id: str | None = None
    central_public_key: str | None = None
    rules: dict | None = None
    local_key: bytes | None = field(default=None, repr=False)     # with it the file is written only encrypted (F204)

    def save(self) -> None:
        """All or nothing, readable only by the till's own user."""
        path = Path(self.path)
        tmp = path.with_name(path.name + ".new")
        tmp.unlink(missing_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            said = json.dumps({k: v for k, v in asdict(self).items() if k not in _NOT_IN_FILE})
            f.write(said if self.local_key is None
                    else json.dumps({"sealed": _box(self.local_key).seal(said, _SEAL)}))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)


def _new_state(path: str, key: bytes | None = None) -> State:
    st = State(path=path, local_key=key, secret_key=base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
               device_token=auth.token())
    st.save()
    return st


def load(path: str, key: bytes | None = None) -> State:
    """The node's file; made on the first start. A damaged one is never replaced:
    the till's identity is in it."""
    if not Path(path).exists():
        return _new_state(path, key)
    try:
        said = json.loads(Path(path).read_text(encoding="utf-8"))
        sealed = "sealed" in said
        if sealed:
            if key is None:
                raise local_key.LocalKeyError(f"AXAR_POS_EDGE_STATE ({path}) is encrypted; set {local_key.ENV} to its key file")
            try:
                said = json.loads(_box(key).open(said["sealed"], _SEAL))
            except InvalidTag:
                raise local_key.LocalKeyError(f"the key in {local_key.ENV} does not open AXAR_POS_EDGE_STATE ({path}): it "
                                              "is another till's key, or the file is damaged. Do not delete it") from None
        st = State(path=path, local_key=key, **said)
        if not isinstance(st.secret_key, str) or not isinstance(st.device_token, str):
            raise ValueError("no identity in it")
        auth.SecretBox(st.secret_key)
    except (ValueError, TypeError) as e:
        raise RuntimeError(f"AXAR_POS_EDGE_STATE ({path}) is damaged; restore it from a backup. It holds this "
                           "till's identity, so it is not made again by itself") from e
    if key is not None and not sealed:
        st.save()                                   # from before the key
    return st


def _use(settings, st: State) -> None:
    for k, v in (st.rules or {}).items():
        setattr(settings, k, v)
    settings.central_public_key = st.central_public_key
    settings.edge_device_id = st.device_id          # last: from here on this node is that till


def restore(settings, factory) -> None:
    """At start-up: go on as the till this node was set up as, if it was."""
    st: State = settings.edge_state
    with factory() as s:
        known = st.device_id is not None and s.get(Device, st.device_id) is not None
        empty = s.scalar(select(Tenant.id).limit(1)) is None
    if known:
        if not st.ready:                            # stopped between the database and the file
            st.ready = True
            st.save()
        _use(settings, st)
    elif st.ready and empty:
        kept = f"{st.path}.lost-{settings.clock():%Y%m%dT%H%M%S}-{secrets.token_hex(2)}"
        os.replace(st.path, kept)
        log.error("this till's database is gone; it must be set up again as a new device. The old identity is kept "
                  "in %s: put it back if the database is found", kept)
        fresh = _new_state(st.path, st.local_key)
        settings.edge_state = fresh
        settings.secret_key = fresh.secret_key
        settings.central_sync = settings.central_sync_for(fresh.device_token) if settings.central_sync_for else None


# ---------------------------------------------------------------- edge: setup


def over_http(url: str) -> CentralEnroll:
    connect, prefix = edge_sync.connector(url, TIMEOUT_S)

    def ask(code: str, device_token: str) -> tuple[int, dict | None]:
        conn: http.client.HTTPConnection = connect()
        try:
            conn.request("POST", prefix + "/api/v1/auth/devices/enroll",
                         json.dumps({"code": code, "device_token": device_token}),
                         {"Content-Type": "application/json"})
            r = conn.getresponse()
            return r.status, json.loads(r.read(MAX_ANSWER))
        finally:
            conn.close()
    return ask


def _ask(settings, code: str) -> dict:
    """The centre's yes, or its no in words a person at the till understands."""
    try:
        status, data = settings.central_enroll(code, settings.edge_state.device_token)
    except Exception:                               # never log the request: it holds the code and the token
        status, data = 0, None
    if isinstance(data, dict) and status == 201 and isinstance(data.get("device"), dict) \
            and isinstance(data["device"].get("id"), str) and isinstance(data.get("node"), dict):
        return data
    error = data.get("error") if isinstance(data, dict) else None
    if status == 401 and error == "invalid_credentials":
        raise auth.InvalidCredentials("Kood on vale, aegunud või juba kasutatud. Küsi juhatajalt uus kood.")
    if status == 429 and error == "locked":
        raise auth.Locked("Liiga palju katseid. Oota mõni minut ja proovi uuesti.")
    if error == "node_needs_register":
        raise SetupRefused("See kood ei ole seotud ühegi kassaga. Palu juhatajal teha kontoris kood, kus kassa on valitud.")
    if error == "node_other_register":
        raise SetupRefused("See kood on teise kassa jaoks. See seade on kontoris juba teise kassaga seotud. Küsi "
                           "juhatajalt kood sellele kassale, millega seade on seotud. Kui seade peab minema teise kassasse, "
                           "tuleb see kontoris tühistada ja uuesti paigaldada.")
    if error == "device_revoked":
        raise SetupRefused("See kassa on kontoris tühistatud. Kassa tuleb uuesti paigaldada.")
    if status == 422:
        raise SetupRefused("Keskserver ei saanud kassast aru: kassa ja keskserveri versioon on erinevad.")
    raise CentreUnreachable("Keskserver ei vasta. Kontrolli internetiühendust ja proovi sama koodiga uuesti.")


def price_row(tenant_id: str, r: dict) -> PriceVersion:
    return PriceVersion(tenant_id=tenant_id, status="approved", created_by="central", decided_by="central",
                        created_at=datetime.fromisoformat(r["decided_at"] or r["valid_from"]),
                        **{**r, "valid_from": datetime.fromisoformat(r["valid_from"]),
                           "decided_at": datetime.fromisoformat(r["decided_at"]) if r["decided_at"] else None})


def _store(s: Session, *, device: dict, node: dict, token: str, now: datetime) -> None:
    """The whole setup in one transaction. Ids stay the centre's."""
    tid = node["tenant"]["id"]
    s.add(Tenant(id=tid, name=node["tenant"]["name"]))
    s.flush()
    if node["price_list"]:
        s.add(PriceList(tenant_id=tid, **node["price_list"]))
        s.flush()
    s.add(Location(tenant_id=tid, **node["location"]))
    s.flush()
    s.add(Register(tenant_id=tid, location_id=node["location"]["id"], active=True, **node["register"]))
    s.flush()
    for old in s.scalars(select(TaxRate)):          # the centre's rates, not the ones built into this version
        s.delete(old)
    s.flush()
    for r in node["tax_rates"]:
        s.add(TaxRate(category=r["category"], rate_bp=r["rate_bp"], valid_from=date.fromisoformat(r["valid_from"]),
                      valid_to=date.fromisoformat(r["valid_to"]) if r["valid_to"] else None))
    for model, rows, parent in ((ProductGroup, node["groups"], "parent_id"), (Product, node["products"], "variant_of_id")):
        made = {r["id"]: model(tenant_id=tid, **{**r, parent: None}) for r in rows}
        s.add_all(made.values())
        s.flush()
        for r in rows:                              # a parent may come after its child
            if r[parent] is not None:
                setattr(made[r["id"]], parent, r[parent])
            if model is Product and r["prep_station"] is None:
                made[r["id"]].prep_station = None   # an insert would fill in the default kitchen
        s.flush()
    s.add_all(ProductBarcode(tenant_id=tid, **r) for r in node["barcodes"])
    s.add_all(ProductExtra(tenant_id=tid, **r) for r in node.get("extras", []))
    put_courses(s, tid, node)
    discounts.take_from_centre(s, tid, node)
    combos.take_from_centre(s, tid, node)
    time_prices.take_from_centre(s, tid, node)
    s.add_all(price_row(tid, r) for r in node["prices"])
    if node["limits"]:
        s.add(PosSettings(tenant_id=tid, updated_at=now, updated_by="central", **node["limits"]))
    s.add(Device(id=device["id"], tenant_id=tid, location_id=node["location"]["id"], register_id=node["register"]["id"],
                 name=device["name"], token_hash=auth.token_hash(token), enrolled_by="central", created_at=now))
    s.flush()


def _checked(settings, data: dict) -> dict:
    """The centre's settings this node will work by; nothing is stored unless they make sense."""
    node, rules = data["node"], data["node"]["rules"]
    if node["format"] != FORMAT:
        raise ValueError("another version")
    if len(base64.urlsafe_b64decode(node["public_key"])) != 32:
        raise ValueError("not a public key")
    if node["public_key"] == authority.public_key(settings.secret_key):
        raise ValueError("the centre has this node's own key")
    if (data["device"]["register_id"], data["device"]["location_id"]) != (node["register"]["id"], node["location"]["id"]):
        raise ValueError("another register")
    ZoneInfo(rules["business_timezone"])
    if type(rules["business_day_cutoff_hour"]) is not int or type(rules["cash_rounding_step_cents"]) is not int:
        raise ValueError("rules")
    return {k: rules[k] for k in _RULES}


def run(settings, factory, code: str) -> tuple[str, Device]:
    """Set this node up, or let another browser on it in again. Returns
    ``(device token, device)`` like the centre's own enrolment does."""
    with _ONE:
        st: State = settings.edge_state
        with factory() as s:
            if settings.edge_device_id is None and s.scalar(select(Tenant.id).limit(1)) is not None:
                raise SetupRefused("Selle kassa andmebaas on juba kasutusel, kuid seadistusfail ei kuulu selle juurde. "
                                   "Taasta fail varukoopiast. Ära kustuta andmebaasi: seal võib olla saatmata müüke.")
        data = _ask(settings, code)
        if settings.edge_device_id is not None:     # already this till; the centre has just checked the code
            if data["device"]["id"] != settings.edge_device_id:
                raise SetupRefused("Keskserver ei tunne seda kassat.")
        else:
            try:
                rules = _checked(settings, data)
                st.device_id, st.central_public_key, st.rules = data["device"]["id"], data["node"]["public_key"], rules
                st.save()
                with factory.begin() as s:
                    _store(s, device=data["device"], node=data["node"], token=st.device_token, now=settings.clock())
            except (KeyError, TypeError, ValueError, AttributeError, binascii.Error, SQLAlchemyError) as e:
                # one transaction: the database is still empty, and the same code works again
                log.error("setup answer could not be stored: %s", type(e).__name__)
                raise SetupRefused("Keskserveri vastust ei saanud salvestada. Midagi ei muudetud; proovi sama koodiga "
                                   "uuesti. Kui viga kordub, on kassa ja keskserveri versioon erinevad.") from e
            st.ready = True
            st.save()
            _use(settings, st)
            log.info("this node is now till %s", st.device_id)
        with factory() as s:
            return st.device_token, s.get(Device, settings.edge_device_id)
