"""G2 / #40 slice 1: a versioned outlet-specific presentation tree.

One canonical product may appear in many display groups. No menu creates a
price, stock source, sale, or reporting classification. Drafts are optimistic;
publications are append-only and exact retries have no side effects. An
unavailable product in a historical publication is not offered for sale.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import catalog, events
from .models import Device, Location, MenuDeviceAck, MenuDraft, MenuPublication, Product
from .services import Conflict, Forbidden, NotFound

Key = Annotated[str, Field(min_length=1, max_length=64, pattern=r'^[A-Za-z0-9_-]+$')]
Label = Annotated[str, Field(min_length=1, max_length=100, pattern=r'^[^\x00-\x1f\x7f]*\S[^\x00-\x1f\x7f]*$')]
Id = Annotated[int, Field(strict=True, ge=1)]
Version = Annotated[int, Field(strict=True, ge=0)]


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')


class GroupIn(Strict):
    key: Key
    parent_key: Key | None = None
    label: Label


class PlacementIn(Strict):
    key: Key
    group_key: Key
    product_id: Id
    label: Label


class LayoutIn(Strict):
    groups: Annotated[list[GroupIn], Field(max_length=300)]
    placements: Annotated[list[PlacementIn], Field(max_length=3000)]


class SaveIn(Strict):
    expected_version: Version
    layout: LayoutIn


class PublishIn(Strict):
    version: Annotated[int, Field(strict=True, ge=1)]


def canonical(layout: LayoutIn) -> str:
    # Preserve list order: it is the user's intended display order. Keys
    # survive label edits. Comparison ignores JSON object key order only.
    raw = layout.model_dump()
    known = {}
    sibling_names = set()
    for g in raw['groups']:
        g['label'] = g['label'].strip()
        name = (g['parent_key'], ' '.join(g['label'].casefold().split()))
        if g['key'] in known or name in sibling_names:
            raise catalog.InvalidCatalog('Menüürühma tunnus või nimi kordub samal tasandil.')
        known[g['key']] = g
        sibling_names.add(name)
    for key in known:
        seen = set()
        node = key
        while node is not None:
            if node in seen or node not in known or len(seen) >= 6:
                raise catalog.InvalidCatalog('Menüürühma ülemrühm puudub, tekib ring või sügavus ületab kuut tasandit.')
            seen.add(node)
            node = known[node]['parent_key']
    placements, pairs = set(), set()
    for p in raw['placements']:
        p['label'] = p['label'].strip()
        pair = p['group_key'], p['product_id']
        if p['group_key'] not in known or p['key'] in placements or pair in pairs:
            raise catalog.InvalidCatalog('Menüünupu rühm puudub või sama toode/nupp kordub ühes rühmas.')
        placements.add(p['key'])
        pairs.add(pair)
    return json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _ids(raw: str) -> set[int]:
    return {p['product_id'] for p in json.loads(raw)['placements']}


def _products(s: Session, tenant_id: str, raw: str) -> None:
    ids = _ids(raw)
    if not ids:
        return
    products = list(s.scalars(select(Product).where(Product.tenant_id == tenant_id, Product.id.in_(ids))))
    if {p.id for p in products} != ids:
        raise NotFound('Toodet ei leitud.')
    if any(not p.active or p.hidden_at_till for p in products):
        raise catalog.InvalidCatalog('Menüüsse saab lisada ainult aktiivse kassas nähtava toote.')


def _draft(s: Session, tenant_id: str, location_id: int) -> MenuDraft | None:
    return s.scalar(select(MenuDraft).where(MenuDraft.tenant_id == tenant_id, MenuDraft.location_id == location_id)
                    .execution_options(populate_existing=True))


def _publication(s: Session, tenant_id: str, location_id: int, revision: int | None = None) -> MenuPublication | None:
    q = select(MenuPublication).where(MenuPublication.tenant_id == tenant_id, MenuPublication.location_id == location_id)
    if revision is not None:
        q = q.where(MenuPublication.revision == revision)
    return s.scalar(q.order_by(MenuPublication.revision.desc()).limit(1))


def _draft_out(d: MenuDraft | None) -> dict:
    if d is None:
        return {'version': 0, 'layout': {'groups': [], 'placements': []}}
    return {'version': d.version, 'layout': json.loads(d.layout)}


def _publication_out(p: MenuPublication | None) -> dict | None:
    if p is None:
        return None
    return {'id': p.id, 'revision': p.revision, 'layout': json.loads(p.layout), 'layout_hash': p.layout_hash,
            'published_by': p.published_by, 'published_at': p.published_at}


def ensure_location(s: Session, tenant_id: str, location_id: int) -> None:
    if s.scalar(select(Location.id).where(Location.tenant_id == tenant_id, Location.id == location_id)) is None:
        raise NotFound('Müügikohta ei leitud.')


def save(s: Session, tenant_id: str, location_id: int, body: SaveIn, actor: str, now: datetime) -> tuple[dict, bool]:
    ensure_location(s, tenant_id, location_id)
    raw = canonical(body.layout)
    catalog._turn(s, tenant_id, f'menu:{location_id}')  # same per-outlet lock in publish; SQLite BEGIN IMMEDIATE
    _products(s, tenant_id, raw)
    d = _draft(s, tenant_id, location_id)
    current = d.version if d else 0
    if d and d.layout == raw and body.expected_version in (current, current - 1):
        return _draft_out(d), False  # lost save response or exact no-op
    if body.expected_version != current:
        raise Conflict('Menüü mustand on vahepeal muutunud. Ava uuesti ja võrdle.')
    if d is None:
        d = MenuDraft(tenant_id=tenant_id, location_id=location_id, version=1, layout=raw,
                      updated_by=actor, updated_at=now)
        s.add(d)
    else:
        d.version += 1
        d.layout, d.updated_by, d.updated_at = raw, actor, now
    s.flush()
    return _draft_out(d), True


def publish(s: Session, tenant_id: str, location_id: int, revision: int, actor: str, now: datetime) -> tuple[dict, bool]:
    ensure_location(s, tenant_id, location_id)
    catalog._turn(s, tenant_id, f'menu:{location_id}')
    already = _publication(s, tenant_id, location_id, revision)
    if already:
        return _publication_out(already), False  # old retry must never roll back a newer publication
    d = _draft(s, tenant_id, location_id)
    if d is None or d.version != revision:
        raise Conflict('Mustandi versioon ei ole enam kehtiv.')
    _products(s, tenant_id, d.layout)
    if not _ids(d.layout):
        raise catalog.InvalidCatalog('Tühja menüüd ei avaldata. Lisa vähemalt üks toode.')
    sellable = {p['id'] for p in catalog.till_catalog(s, tenant_id, location_id, now)}
    if _ids(d.layout) - sellable:
        raise catalog.InvalidCatalog('Mõnel menüütootel puudub selles müügikohas kinnitatud hind.')
    p = MenuPublication(tenant_id=tenant_id, location_id=location_id, revision=revision, layout=d.layout,
                        layout_hash=hashlib.sha256(d.layout.encode()).hexdigest(), published_by=actor, published_at=now)
    s.add(p)
    s.flush()
    events.emit(s, tenant_id=tenant_id, type='catalog.menu.published',
                payload={'location_id': location_id, 'revision': revision},
                aggregate_type='menu', aggregate_id=str(location_id), aggregate_version=revision,
                now=now, location_id=location_id)
    return _publication_out(p), True


def publication_version(s: Session, tenant_id: str, location_id: int, revision: int) -> dict:
    p = _publication(s, tenant_id, location_id, revision)
    if p is None:
        raise NotFound("Menüüversiooni ei leitud.")
    return _publication_out(p)


class ReuseIn(Strict):
    source_location_id: Id
    source_revision: Id


class ReuseConfirmIn(ReuseIn):
    expected_version: Version
    preview_hash: Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]


def reuse_preview(s: Session, tenant_id: str, target_id: int, body: ReuseIn, now: datetime) -> dict:
    """Preview a copy of one immutable publication, not inherited settings.

    API must authorize the source AND target first. The same canonical product
    IDs are used; local prices are observations, never copied into the draft.
    """
    ensure_location(s, tenant_id, target_id)
    ensure_location(s, tenant_id, body.source_location_id)
    if target_id == body.source_location_id:
        raise catalog.InvalidCatalog("Vali teine müügikoht; sama koha ajalugu saab taastada.")
    pub = _publication(s, tenant_id, body.source_location_id, body.source_revision)
    if pub is None:
        raise NotFound("Menüüversiooni ei leitud.")
    raw = pub.layout
    ids = _ids(raw)
    products = {p.id: p for p in s.scalars(select(Product).where(
        Product.tenant_id == tenant_id, Product.id.in_(ids)))}
    local = {p['id']: p for p in catalog.till_catalog(s, tenant_id, target_id, now, product_ids=ids)}
    offers = []
    for pid in sorted(ids):
        p, offer = products.get(pid), local.get(pid)
        status = ('missing' if p is None else 'inactive' if not p.active else
                  'hidden' if p.hidden_at_till else 'no_offer' if offer is None else
                  'sold_out' if offer['sold_out'] else 'available')
        offers.append({'product_id': pid, 'name': p.name if p else None, 'sku': p.sku if p else None,
                       'status': status, 'price_cents': offer['price_cents'] if offer else None,
                       'open_price': offer['open_price'] if offer else False,
                       'variants': offer['variants'] if offer else False})
    plan = {'source_location_id': body.source_location_id, 'source_revision': body.source_revision,
            'target_location_id': target_id, 'source': {'id': pub.id, 'layout_hash': pub.layout_hash,
                                                        'layout': json.loads(raw)},
            'target': _draft_out(_draft(s, tenant_id, target_id)), 'offers': offers,
            'can_apply': not any(x['status'] in ('missing', 'inactive', 'hidden') for x in offers)}
    fingerprint = json.dumps([tenant_id, plan], ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return {**plan, 'preview_hash': hashlib.sha256(fingerprint.encode()).hexdigest()}


def reuse(s: Session, tenant_id: str, target_id: int, body: ReuseConfirmIn,
          actor: str, now: datetime) -> tuple[dict, bool]:
    # Same lock as ordinary draft editing and publication. Re-evaluate the exact
    # preview under that lock; strict CAS intentionally refuses a lost-response
    # retry after a changed draft, requiring a fresh preview rather than guessing.
    catalog._turn(s, tenant_id, f'menu:{target_id}')
    plan = reuse_preview(s, tenant_id, target_id, body, now)
    if plan['target']['version'] != body.expected_version or plan['preview_hash'] != body.preview_hash:
        raise Conflict("Menüü või sihtkoha pakkumine on muutunud. Koosta uus eelvaade.")
    if not plan['can_apply']:
        raise catalog.InvalidCatalog("Menüüs on puuduvaid, mitteaktiivseid või peidetud tooteid.")
    return save(s, tenant_id, target_id, SaveIn(expected_version=body.expected_version,
                layout=LayoutIn.model_validate(plan['source']['layout'])), actor, now)


class AppliedIn(Strict):
    publication_id: Id
    location_id: Id
    revision: Id
    layout_hash: Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]


def acknowledge(s: Session, tenant_id: str, device_id: str, body: AppliedIn, now: datetime) -> dict:
    # Serialize claims for a device, including revoke on the device row. Re-read
    # after locking: an identity cached before a concurrent revoke is not authority.
    device = s.scalar(select(Device).where(Device.tenant_id == tenant_id, Device.id == device_id)
                      .with_for_update().execution_options(populate_existing=True))
    if not device or device.revoked_at or device.register_id is None:
        raise Forbidden("device is no longer bound")
    if body.location_id != device.location_id:
        raise NotFound("menu publication not found")
    publication = _publication(s, tenant_id, device.location_id, body.revision)
    if not publication or publication.id != body.publication_id or publication.layout_hash != body.layout_hash:
        raise NotFound("menu publication not found")
    latest = s.execute(select(MenuDeviceAck, MenuPublication.revision)
                       .join(MenuPublication, MenuPublication.id == MenuDeviceAck.publication_id)
                       .where(MenuDeviceAck.tenant_id == tenant_id, MenuDeviceAck.location_id == device.location_id,
                              MenuDeviceAck.device_id == device.id, MenuPublication.tenant_id == tenant_id,
                              MenuPublication.location_id == device.location_id)
                       .order_by(MenuPublication.revision.desc()).limit(1)).first()
    if latest and latest[1] > body.revision:
        raise Conflict("older device menu acknowledgement")
    if not latest or latest[1] != body.revision:
        s.add(MenuDeviceAck(device_id=device.id, publication_id=publication.id, tenant_id=tenant_id,
                            location_id=device.location_id, received_at=now))
        s.flush()
    return {"revision": body.revision, "layout_hash": body.layout_hash}


def device_acks(s: Session, tenant_id: str, location_id: int) -> list[dict]:
    # The timestamp is the first receipt for this revision, NOT recent contact
    # or proof of a currently open browser. Unconfirmed devices have nulls.
    ranked = select(MenuDeviceAck.device_id, MenuDeviceAck.received_at,
                    MenuPublication.revision, MenuPublication.layout_hash,
                    func.row_number().over(partition_by=MenuDeviceAck.device_id,
                                           order_by=MenuPublication.revision.desc()).label("rank")).join(
        MenuPublication, MenuPublication.id == MenuDeviceAck.publication_id).where(
        MenuDeviceAck.tenant_id == tenant_id, MenuDeviceAck.location_id == location_id,
        MenuPublication.tenant_id == tenant_id, MenuPublication.location_id == location_id).subquery()
    rows = s.execute(select(Device, ranked.c.received_at, ranked.c.revision, ranked.c.layout_hash)
                     .outerjoin(ranked, (ranked.c.device_id == Device.id) & (ranked.c.rank == 1))
                     .where(Device.tenant_id == tenant_id, Device.location_id == location_id,
                            Device.register_id.is_not(None)).order_by(Device.name, Device.id))
    return [{"device_id": d.id, "name": d.name, "register_id": d.register_id,
             "revoked": d.revoked_at is not None, "revision": revision, "layout_hash": digest,
             "received_at": at} for d, at, revision, digest in rows]


def office_state(s: Session, tenant_id: str, location_id: int, now: datetime) -> dict:
    history = s.execute(select(MenuPublication.revision, MenuPublication.published_at).where(
        MenuPublication.tenant_id == tenant_id, MenuPublication.location_id == location_id)
        .order_by(MenuPublication.revision.desc()).limit(30))
    return {'history': [{'revision': rev, 'published_at': at} for rev, at in history],
            'draft': _draft_out(_draft(s, tenant_id, location_id)),
            'device_acks': device_acks(s, tenant_id, location_id),
            'published': _publication_out(_publication(s, tenant_id, location_id)),
            'products': catalog.till_catalog(s, tenant_id, location_id, now)}


def till_state(s: Session, tenant_id: str, location_id: int, now: datetime) -> dict:
    p = _publication(s, tenant_id, location_id)
    if not p:
        return {'published': None, 'products': [], 'unavailable_product_ids': []}
    ids = _ids(p.layout)
    # Product identity, price and availability come from the authoritative catalog,
    # never from group names or menu revision. One canonical row per product.
    # Include eligible variants for placed base choosers (choices use same IDs).
    available = catalog.till_catalog(s, tenant_id, location_id, now)
    products = [x for x in available if x['id'] in ids or x['variant_of_id'] in ids]
    return {'published': _publication_out(p), 'products': products,
            'unavailable_product_ids': sorted(ids - {x['id'] for x in products})}


def _placements(raw: str | None, product_id: int) -> list[dict]:
    """Only direct canonical placements; the saved menu is already tree-validated."""
    if raw is None:
        return []
    layout = json.loads(raw)
    groups = {g['key']: g for g in layout['groups']}
    result = []
    for p in layout['placements']:
        if p['product_id'] != product_id:
            continue
        path, key = [], p['group_key']
        while key is not None:
            group = groups[key]
            path.append(group['label'])
            key = group['parent_key']
        result.append({'key': p['key'], 'group_key': p['group_key'], 'label': p['label'],
                       'group_path': path[::-1]})
    return result


def product_usage(s: Session, tenant_id: str, product_id: int,
                  visible: frozenset[int | None] | None, now: datetime) -> dict:
    """One read-only view over the authorized outlets, not a second catalog.

    Draft and latest publication come from one statement (no historic revision
    scan in Python; no per-placement queries). An offer is today's canonical
    server catalog, not proof of device receipt or a physical stock count.
    """
    product = catalog._product(s, tenant_id, product_id)
    latest = select(MenuPublication.location_id.label('location_id'),
                    func.max(MenuPublication.revision).label('revision')).where(
                        MenuPublication.tenant_id == tenant_id)
    locations = select(Location).where(Location.tenant_id == tenant_id)
    if visible is not None:
        locations = locations.where(Location.id.in_(visible))
        latest = latest.where(MenuPublication.location_id.in_(visible))
    latest = latest.group_by(MenuPublication.location_id).subquery()
    # Restrict both joins even on SQLite/demo (no reliance on RLS).
    locs = locations.subquery()
    from sqlalchemy.orm import aliased
    loc = aliased(Location, locs)
    q = select(loc, MenuDraft.version, MenuDraft.layout, MenuPublication.revision, MenuPublication.layout).outerjoin(
        MenuDraft, (MenuDraft.location_id == loc.id) & (MenuDraft.tenant_id == tenant_id)).outerjoin(
        latest, latest.c.location_id == loc.id).outerjoin(
        MenuPublication, (MenuPublication.location_id == loc.id) & (MenuPublication.tenant_id == tenant_id)
        & (MenuPublication.revision == latest.c.revision)).order_by(loc.code)
    rows = []
    for outlet, draft_version, draft, revision, published in s.execute(q):
        offer = next(iter(catalog.till_catalog(s, tenant_id, outlet.id, now, product_ids={product_id})), None)
        status = ('inactive' if not product.active else 'hidden' if product.hidden_at_till else
                  'no_offer' if offer is None else 'sold_out' if offer['sold_out'] else 'available')
        rows.append({'location_id': outlet.id, 'location_code': outlet.code, 'location_name': outlet.name,
                     'draft_version': draft_version or 0, 'published_revision': revision,
                     'draft_placements': _placements(draft, product_id),
                     'published_placements': _placements(published, product_id),
                     'offer': {'status': status, 'price_cents': offer['price_cents'] if offer else None,
                               'open_price': bool(offer and offer['open_price']),
                               'variants': bool(offer and offer['variants'])}})
    return {'product_id': product_id, 'locations': rows}
