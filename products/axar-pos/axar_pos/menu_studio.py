"""G2 / #40 slice 1: a versioned outlet-specific presentation tree.

One canonical product may appear in many display groups. No menu creates a
price, stock source, sale, or reporting classification. Drafts are optimistic;
publications are append-only and exact retries have no side effects. An
unavailable product in a historical publication is not offered for sale.
"""
from __future__ import annotations

import hashlib
import heapq
import json
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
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


# A colour of the till (static/shared/menu-tones.mjs). Left out: a button follows its group, a group the one above it.
Tone = Literal['sand', 'rose', 'sky', 'mint', 'lilac', 'plain']


class GroupIn(Strict):
    key: Key
    parent_key: Key | None = None
    label: Label
    tone: Tone | None = None


class PlacementIn(Strict):
    key: Key
    group_key: Key
    product_id: Id
    label: Label
    tone: Tone | None = None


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
    for row in raw['groups'] + raw['placements']:
        if row['tone'] is None:                          # a layout without colours keeps the hash it always had
            del row['tone']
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


def _products(s: Session, tenant_id: str, raw: str, before: str | None = None) -> None:
    """Only what is put into the menu now must be sellable: a product taken out of use later must not stop the
    work on the rest of the draft. Publishing asks it of every button."""
    ids = _ids(raw) - (_ids(before) if before else set())
    if not ids:
        return
    products = list(s.scalars(select(Product).where(Product.tenant_id == tenant_id, Product.id.in_(ids))))
    if {p.id for p in products} != ids:
        raise NotFound('Toodet ei leitud.')
    bad = sorted(p.name for p in products if not p.active or p.hidden_at_till or p.kind == 'extra')
    if bad:
        raise catalog.InvalidCatalog(f'Menüüsse saab lisada ainult aktiivse kassas nähtava toote. Ei sobi: {_few(bad)}.')


def _few(names: list[str]) -> str:
    return ', '.join(names[:5]) + (f' ja veel {len(names) - 5}' if len(names) > 5 else '')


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


_KEEP_SOURCE = object()


def save(s: Session, tenant_id: str, location_id: int, body: SaveIn, actor: str, now: datetime,
         *, source_id: int | None | object = _KEEP_SOURCE) -> tuple[dict, bool]:
    ensure_location(s, tenant_id, location_id)
    raw = canonical(body.layout)
    catalog._turn(s, tenant_id, f'menu:{location_id}')  # same per-outlet lock in publish; SQLite BEGIN IMMEDIATE
    d = _draft(s, tenant_id, location_id)
    _products(s, tenant_id, raw, d.layout if d else None)
    current = d.version if d else 0
    basis = (d.source_publication_id if d else None) if source_id is _KEEP_SOURCE else source_id
    if d and d.layout == raw and d.source_publication_id == basis and body.expected_version in (current, current - 1):
        return _draft_out(d), False  # lost save response or exact no-op
    if body.expected_version != current:
        raise Conflict('Menüü mustand on vahepeal muutunud. Ava uuesti ja võrdle.')
    if d is None:
        d = MenuDraft(tenant_id=tenant_id, location_id=location_id, version=1, layout=raw,
                      updated_by=actor, updated_at=now, source_publication_id=basis)
        s.add(d)
    else:
        d.version += 1
        d.layout, d.updated_by, d.updated_at, d.source_publication_id = raw, actor, now, basis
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
    unpriced = _ids(d.layout) - sellable
    if unpriced:
        names = sorted(s.scalars(select(Product.name).where(Product.tenant_id == tenant_id, Product.id.in_(unpriced))))
        raise catalog.InvalidCatalog(f'Mõnel menüütootel puudub selles müügikohas kinnitatud hind: {_few(names)}.')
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
    mode: Literal["copy", "link", "rebase"] = "copy"


class ReuseConfirmIn(ReuseIn):
    expected_version: Version
    preview_hash: Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]


def _basis(s: Session, tenant_id: str, draft: MenuDraft | None) -> MenuPublication | None:
    if draft is None or draft.source_publication_id is None:
        return None
    return s.scalar(select(MenuPublication).where(MenuPublication.tenant_id == tenant_id,
                    MenuPublication.id == draft.source_publication_id,
                    MenuPublication.location_id != draft.location_id))


def _merge_rows(kind: str, base: list[dict], local: list[dict], incoming: list[dict],
                conflicts: list[dict]) -> list[dict]:
    """Three-way keyed merge. Never guess at a conflicting value or ordering.

    Baseline ordering can be changed by one side (or identically by both).
    New keys retain the adjacency constraints of their own side; incompatible
    insertion anchors/cycles require an explicit human choice.
    """
    b, l, n = ({x['key']: x for x in rows} for rows in (base, local, incoming))
    selected = {}
    def conflict(key, field, old, ours, theirs):
        conflicts.append({'kind': kind, 'key': key, 'field': field,
                          'base': old, 'local': ours, 'incoming': theirs})
    for key in sorted(b.keys() | l.keys() | n.keys()):
        old, ours, theirs = b.get(key), l.get(key), n.get(key)
        if ours == old:
            value = theirs
        elif theirs == old or ours == theirs:
            value = ours
        elif old is not None and ours is not None and theirs is not None:
            value = {}
            for field in sorted(old.keys() | ours.keys() | theirs.keys()):          # the colour may be left out
                was, mine, new = old.get(field), ours.get(field), theirs.get(field)
                if mine == was:
                    value[field] = new
                elif new == was or mine == new:
                    value[field] = mine
                else:
                    conflict(key, field, was, mine, new)
        else:
            conflict(key, 'row', old, ours, theirs)
            value = None
        if value is not None:
            selected[key] = value
    if conflicts:
        return []
    old_order, local_order, incoming_order = ([x['key'] for x in rows if x['key'] in selected]
                                              for rows in (base, local, incoming))
    old_keys = set(old_order)
    lo = [k for k in local_order if k in old_keys]
    ni = [k for k in incoming_order if k in old_keys]
    if lo != old_order and ni != old_order and lo != ni:
        conflict('*', 'order', old_order, lo, ni)
        return []
    chosen = lo if ni == old_order else ni
    successors = {k: set() for k in selected}
    degree = dict.fromkeys(selected, 0)
    def edge(a, b):
        if b not in successors[a]:
            successors[a].add(b)
            degree[b] += 1
    for a, b in zip(chosen, chosen[1:]):
        edge(a, b)
    for order in (local_order, incoming_order):
        for a, b in zip(order, order[1:]):
            if a not in old_keys or b not in old_keys:
                edge(a, b)
    priority = {k: i for i, k in enumerate(dict.fromkeys(incoming_order + local_order))}
    queue = [(priority[k], k) for k, count in degree.items() if not count]
    heapq.heapify(queue)
    result = []
    while queue:
        _, key = heapq.heappop(queue)
        result.append(selected[key])
        for child in successors[key]:
            degree[child] -= 1
            if not degree[child]:
                heapq.heappush(queue, (priority[child], child))
    if len(result) != len(selected):
        conflict('*', 'order', old_order, local_order, incoming_order)
        return []
    return result


def rebase_layout(base: dict, local: dict, incoming: dict) -> tuple[dict | None, list[dict]]:
    conflicts: list[dict] = []
    candidate = {kind: _merge_rows(kind, base[kind], local[kind], incoming[kind], conflicts)
                 for kind in ('groups', 'placements')}
    if conflicts:
        return None, conflicts
    # A structurally invalid combination (e.g. deleted parent with local child)
    # is also a conflict; no partial application and no automatic parent move.
    try:
        return json.loads(canonical(LayoutIn.model_validate(candidate))), []
    except (catalog.InvalidCatalog, ValidationError):
        return None, [{'kind': 'layout', 'key': '*', 'field': 'structure',
                       'base': None, 'local': None, 'incoming': None}]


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
    draft = _draft(s, tenant_id, target_id)
    basis = _basis(s, tenant_id, draft)
    candidate = json.loads(pub.layout)
    conflicts = []
    if body.mode == 'rebase':
        if basis is None or basis.location_id != body.source_location_id or pub.revision <= basis.revision:
            raise Conflict("Vali seotud alusmenüü uuem avaldatud versioon.")
        candidate, conflicts = rebase_layout(json.loads(basis.layout), json.loads(draft.layout), candidate)
    raw = json.dumps(candidate, ensure_ascii=False, sort_keys=True, separators=(',', ':')) if candidate else None
    ids = _ids(raw) if raw is not None else set()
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
            'target_location_id': target_id, 'mode': body.mode, 'source': {'id': pub.id, 'layout_hash': pub.layout_hash,
                                                        'layout': json.loads(pub.layout)},
            'target': _draft_out(draft), 'candidate': candidate, 'conflicts': conflicts, 'offers': offers,
            'can_apply': candidate is not None and not any(x['status'] in ('missing', 'inactive', 'hidden') for x in offers)}
    fingerprint = json.dumps([tenant_id, draft.source_publication_id if draft else None, plan], ensure_ascii=False, sort_keys=True, separators=(',', ':'))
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
        raise catalog.InvalidCatalog("Eelvaates on lahendamata vastuolud või sobimatud tooted.")
    return save(s, tenant_id, target_id, SaveIn(expected_version=body.expected_version,
                layout=LayoutIn.model_validate(plan['candidate'])), actor, now,
                source_id=plan['source']['id'] if body.mode != 'copy' else None)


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


def office_state(s: Session, tenant_id: str, location_id: int, now: datetime,
                 visible: frozenset[int | None] | None = None) -> dict:
    history = s.execute(select(MenuPublication.revision, MenuPublication.published_at).where(
        MenuPublication.tenant_id == tenant_id, MenuPublication.location_id == location_id)
        .order_by(MenuPublication.revision.desc()).limit(30))
    draft = _draft(s, tenant_id, location_id)
    basis = _basis(s, tenant_id, draft)
    link = {'location_id': basis.location_id, 'revision': basis.revision} if (
        basis is not None and (visible is None or basis.location_id in visible)) else None
    return {'history': [{'revision': rev, 'published_at': at} for rev, at in history],
            'draft': _draft_out(draft), 'basis': link,
            'device_acks': device_acks(s, tenant_id, location_id),
            'published': _publication_out(_publication(s, tenant_id, location_id)),
            'products': [x for x in catalog.till_catalog(s, tenant_id, location_id, now) if not x['extra']]}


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
    with_it = {i for x in products for i in x['extras']} - {x['id'] for x in products}
    products += [{**x, 'extra': True} for x in available if x['id'] in with_it]       # no button of their own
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
