"""#72 / #81 (P1-1d): what changes in OFFICE after a till was set up reaches the till by itself.

Products, prices, barcodes, groups, VAT rates, POS limits and the receipt
series of a till's node are copies of the centre's. The node asks every
``EVERY_S`` whether they are still the same and takes the whole set over when
they are not: in one transaction, or not at all. Selling never waits for it.

The set is signed for this till, like the staff permissions, so nothing but the
centre can change a price here. A product missing from it is a fault, not a
deletion (OFFICE only hides products): then the till keeps what it has.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from datetime import date, datetime, timedelta, timezone
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import authority, combos, discounts, edge_setup, edge_sync, events, menu_studio, time_prices
from .models import (Device, Location, MenuPublication, PosSettings, PriceList, PriceVersion, Product, ProductBarcode, ProductExtra, ProductGroup,
                     Register, TaxRate)

log = logging.getLogger("axar.edge_catalog")

EVERY_S = 30.0
TIMEOUT_S = 30.0
GOODS_AT_EVERY = timedelta(minutes=5)
KIND = "catalog/v1"

# (device token, version this till has) -> (HTTP status, JSON); an exception = no answer
Ask = Callable[[str, "str | None"], "tuple[int, dict | None]"]


class NotUsable(Exception):
    """The centre answered, but not with something this till may sell by."""


# ------------------------------------------------------------------- central


def answer(s: Session, device: Device, have: str | None, secret_key: str, now: datetime | None = None) -> dict:
    goods = edge_setup.goods(s, device)
    # One immutable publication for the bound location, never Office drafts.
    # It travels in the same authenticated, device-bound catalogue body.
    menu = menu_studio._publication(s, device.tenant_id, device.location_id)
    goods["menu_publication"] = edge_setup._out(menu, ("id", "tenant_id", "location_id", "revision",
                                                       "layout", "layout_hash", "published_by",
                                                       "published_at")) if menu else None
    text = authority._canonical({"kind": KIND, "device_id": device.id, "goods": goods})
    version = hashlib.sha256(text.encode()).hexdigest()
    if version == have:
        now = now or datetime.now(timezone.utc)
        told = max((datetime.fromisoformat(t) for r in goods["prices"] + goods["time_prices"] for t in (r["decided_at"], r.get("ended_at")) if t),
                   default=None)
        if (device.goods_at is None or now - device.goods_at >= GOODS_AT_EVERY      # not a write every half minute
                or (told is not None and device.goods_at < told)):                  # but at once after a new price
            device.goods_at = now
        return {"device_id": device.id, "version": version, "body": None, "signature": None}
    return {"device_id": device.id, "version": version, "body": text, "signature": authority._sign(secret_key, text)}


# ---------------------------------------------------------------------- edge


def over_http(url: str) -> Ask:
    connect, prefix = edge_sync.connector(url, TIMEOUT_S)

    def ask(device_token: str, have: str | None) -> tuple[int, dict | None]:
        conn = connect()
        try:
            conn.request("POST", prefix + "/api/v1/sync/catalog", json.dumps({"have": have}),
                         {"Content-Type": "application/json", "X-Device-Token": device_token})
            r = conn.getresponse()
            raw = r.read(edge_setup.MAX_ANSWER)
        finally:
            conn.close()
        return r.status, json.loads(raw) if r.status == 200 else None
    return ask


def ack_over_http(url: str):
    connect, prefix = edge_sync.connector(url, TIMEOUT_S)

    def ack(token: str, body: dict) -> tuple[int, dict | None]:
        conn = connect()
        try:
            conn.request("POST", prefix + "/api/v1/sync/menu-applied", json.dumps(body),
                         {"Content-Type": "application/json", "X-Device-Token": token})
            r = conn.getresponse()
            raw = r.read(4096)
            return r.status, json.loads(raw) if r.status == 200 else None
        finally:
            conn.close()
    return ack


def _put(s: Session, model, tenant_id: str, rows: list[dict], links: tuple[str, ...] = ()) -> int:
    """Insert or update by the centre's id; returns how many rows changed. ``links``
    (a parent in the same table) are set last: a parent may come after its child."""
    have = {x.id: x for x in s.scalars(select(model).where(model.tenant_id == tenant_id))}
    changed = set()
    for r in rows:
        row = have.get(r["id"])
        if row is None:
            row = have[r["id"]] = model(tenant_id=tenant_id, **{k: v for k, v in r.items() if k not in links})
            s.add(row)
            changed.add(r["id"])
    s.flush()
    for r in rows:
        for k, v in r.items():
            if getattr(have[r["id"]], k) != v:
                setattr(have[r["id"]], k, v)
                changed.add(r["id"])
    s.flush()
    return len(changed)


def _set(row, values: dict) -> int:
    n = 0
    for k, v in values.items():
        if getattr(row, k) != v:
            setattr(row, k, v)
            n = 1
    return n


def _store_menu(s: Session, device: Device, goods: dict) -> int:
    """Take a signed publication into the local append-only history.

    A legacy centre omitting the field is not an instruction to erase a menu.
    Once known, neither an older signed payload nor a conflicting same revision
    may change the live pointer. A rollback is a *new* central revision.
    """
    if "menu_publication" not in goods:
        return 0
    tid, lid = device.tenant_id, device.location_id
    current = menu_studio._publication(s, tid, lid)
    row = goods["menu_publication"]
    if row is None:
        if current is not None:
            raise NotUsable("known menu publication is missing")
        return 0
    fields = {"id", "tenant_id", "location_id", "revision", "layout", "layout_hash", "published_by", "published_at"}
    if not isinstance(row, dict) or set(row) != fields:
        raise NotUsable("invalid menu publication")
    if row["tenant_id"] != tid or type(row["location_id"]) is not int or row["location_id"] != lid:
        raise NotUsable("menu belongs to another location")
    if any(type(row[k]) is not int or row[k] < 1 for k in ("id", "revision")):
        raise NotUsable("invalid menu identity")
    if not isinstance(row["layout"], str) or not isinstance(row["published_by"], str) or not 1 <= len(row["published_by"]) <= 64:
        raise NotUsable("invalid menu publication data")
    raw = menu_studio.canonical(menu_studio.LayoutIn.model_validate_json(row["layout"]))
    if raw != row["layout"] or hashlib.sha256(raw.encode()).hexdigest() != row["layout_hash"]:
        raise NotUsable("invalid menu layout hash")
    ids = menu_studio._ids(raw)
    if not ids or not ids.issubset({p["id"] for p in goods["products"]}):
        raise NotUsable("menu refers to missing products")
    at = datetime.fromisoformat(row["published_at"])
    if at.utcoffset() is None:
        raise NotUsable("menu publication has no time zone")
    if current is not None:
        if row["revision"] < current.revision:
            raise NotUsable("older menu publication")
        if row["revision"] == current.revision:
            old = edge_setup._out(current, tuple(fields))
            if old != row:
                raise NotUsable("conflicting menu revision")
            return 0
    # ID comes from the centre; no edge-local menu edits/IDs.
    s.add(MenuPublication(**{**row, "published_at": at}))
    s.flush()
    return 1



def store(s: Session, *, device: Device, goods: dict, now: datetime) -> int:
    """Take the centre's set over, in the caller's transaction. Returns how many rows changed."""
    tid = device.tenant_id
    loc, reg = s.get(Location, device.location_id), s.get(Register, device.register_id)
    if (goods["tenant"]["id"], goods["location"]["id"], goods["register"]["id"]) != (tid, loc.id, reg.id):
        raise NotUsable("it is for another register")
    if set(s.scalars(select(Product.id).where(Product.tenant_id == tid))) - {p["id"] for p in goods["products"]}:
        raise NotUsable("products are missing from it")

    n = _put(s, PriceList, tid, [goods["price_list"]] if goods["price_list"] else [])
    n += _put(s, ProductGroup, tid, goods["groups"], ("parent_id",))
    n += _put(s, Product, tid, goods["products"], ("variant_of_id",))

    wanted = {b["code"]: b for b in goods["barcodes"]}      # a code may have moved to another product
    for old in list(s.scalars(select(ProductBarcode).where(ProductBarcode.tenant_id == tid))):
        b = wanted.get(old.code)
        if b is not None and (b["id"], b["product_id"]) == (old.id, old.product_id):
            del wanted[old.code]
        else:
            s.delete(old)
            n += 1
    s.flush()
    s.expire_all()
    s.add_all(ProductBarcode(tenant_id=tid, **b) for b in wanted.values())
    n += len(wanted)

    if "extras" in goods:                                    # an older centre does not speak of them
        links = {r["id"]: r for r in goods["extras"]}
        for old in list(s.scalars(select(ProductExtra).where(ProductExtra.tenant_id == tid))):
            if links.pop(old.id, None) is None:
                s.delete(old)
                n += 1
        s.flush()
        s.add_all(ProductExtra(tenant_id=tid, **r) for r in links.values())
        n += len(links)

    n += edge_setup.put_courses(s, tid, goods)
    n += discounts.take_from_centre(s, tid, goods)
    n += combos.take_from_centre(s, tid, goods)
    n += time_prices.take_from_centre(s, tid, goods)

    # A decided price never changes, so only new ones are added; prices of a list this place no longer uses do no harm.
    known = set(s.scalars(select(PriceVersion.id).where(PriceVersion.tenant_id == tid)))
    new = [edge_setup.price_row(tid, r) for r in goods["prices"] if r["id"] not in known]
    s.add_all(new)
    n += len(new)

    rates = [(r["category"], r["rate_bp"], date.fromisoformat(r["valid_from"]),
              date.fromisoformat(r["valid_to"]) if r["valid_to"] else None) for r in goods["tax_rates"]]
    if not rates:
        raise NotUsable("VAT rates are missing from it")
    old_rates = list(s.scalars(select(TaxRate)))
    if {(x.category, x.rate_bp, x.valid_from, x.valid_to) for x in old_rates} != set(rates):
        for x in old_rates:
            s.delete(x)
        s.flush()
        s.add_all(TaxRate(category=c, rate_bp=bp, valid_from=a, valid_to=b) for c, bp, a, b in rates)
        n += 1

    if goods["limits"]:
        row = s.get(PosSettings, tid)
        if row is None:
            s.add(PosSettings(tenant_id=tid, updated_at=now, updated_by="central", **goods["limits"]))
            n += 1
        elif _set(row, goods["limits"]):
            row.updated_at, row.updated_by = now, "central"
            n += 1
    n += _set(loc, goods["location"])
    floor = max(reg.receipt_floor or 1, goods["register"]["receipt_floor"] or 1)      # numbers never go back
    n += _set(reg, {**goods["register"], "receipt_floor": floor if floor > 1 else reg.receipt_floor})
    n += _store_menu(s, device, goods)
    if n:       # the till's open page reads products and prices again
        events.emit(s, tenant_id=tid, type="catalog.synced", payload={"changed": n}, aggregate_type="register",
                    aggregate_id=str(reg.id), aggregate_version=int(now.timestamp()), now=now)
    s.flush()
    return n


class Refresher:
    """Asks at most every ``EVERY_S``; what this till last took over is only
    remembered in memory: after a restart the same set is read and changes nothing."""

    def __init__(self, factory, settings, timer: Callable[[], float] = time.monotonic):
        self.factory, self.settings, self.timer = factory, settings, timer
        self.version: str | None = None
        self.problem: str | None = None         # the centre answered, but this till cannot use it
        self._next = 0.0

    def due(self) -> bool:
        return (self.settings.central_catalog is not None and self.settings.edge_state is not None
                and self.settings.edge_device_id is not None and self.timer() >= self._next)

    def round(self) -> int | None:
        """Rows changed; None = no answer or not usable (the till keeps what it has)."""
        self._next = self.timer() + EVERY_S
        try:
            status, data = self.settings.central_catalog(self.settings.edge_state.device_token, self.version)
        except Exception as e:                  # no line, or a page that is not the centre's
            log.debug("no catalogue answer: %s", type(e).__name__)
            return None
        if status == 404:                       # an older centre: nothing to take over yet
            return None
        try:
            changed = self._take(status, data)
        except Exception as e:                  # one transaction: nothing was changed
            if self.problem is None:
                log.error("products and prices from the centre were not taken over: %s: %s", type(e).__name__,
                          e if isinstance(e, NotUsable) else "")
            self.problem = type(e).__name__
            return None
        self.problem = None
        self._ack_applied()
        return changed

    def _ack_applied(self) -> None:
        # A fresh transaction sees only committed local data. No claim follows
        # rejected/failed storage. ACK failure cannot roll back a durable menu;
        # next round (even unchanged, or after restart) re-reports it.
        if self.settings.central_menu_ack is None:
            return
        try:
            with self.factory() as s:
                device = s.get(Device, self.settings.edge_device_id)
                publication = menu_studio._publication(s, device.tenant_id, device.location_id)
                if publication is None:
                    return
                body = {"publication_id": publication.id, "location_id": publication.location_id,
                        "revision": publication.revision, "layout_hash": publication.layout_hash}
            status, _ = self.settings.central_menu_ack(self.settings.edge_state.device_token, body)
            if status not in (200, 404):
                log.warning("device menu acknowledgement refused: HTTP %s", status)
        except Exception as e:
            log.debug("device menu acknowledgement not delivered: %s", type(e).__name__)

    def _take(self, status: int, data: dict | None) -> int:
        device_id = self.settings.edge_device_id
        if status != 200 or not isinstance(data, dict) or data.get("device_id") != device_id:
            raise NotUsable(f"HTTP {status}")
        body = data.get("body")
        if body is None and self.version is not None and data.get("version") == self.version:
            return 0
        if not isinstance(body, str) or not authority._signature_ok(self.settings.central_public_key, body,
                                                                   data.get("signature")):
            raise NotUsable("not signed by this till's centre")
        b = json.loads(body)
        if (b.get("kind"), b.get("device_id")) != (KIND, device_id):
            raise NotUsable("it is for another till")
        with self.factory.begin() as s:
            changed = store(s, device=s.get(Device, device_id), goods=b["goods"], now=self.settings.clock())
        self.version = hashlib.sha256(body.encode()).hexdigest()
        if changed:
            log.info("products and prices taken over from the centre: %d rows", changed)
        return changed
