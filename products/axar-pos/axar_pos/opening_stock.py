"""One reviewed opening balance per previously unused warehouse.

Opening is not a purchase, stocktake gain, revenue or COGS. The existing
inventory ledger is the sole source of quantities and values; immutable
intent + decision provide the original cutover evidence. No external GL
posting is claimed here; the accounting entry remains a proposal.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from . import inventory
from .models import QTY_SCALE, Sale, StockMovement, StockOpeningIntent, StockOpeningDecision, Warehouse
from .services import Conflict, NotFound

MAX_VALUE = 10**12
MAX_I64 = 2**63 - 1


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def _hash(value):
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _intent(s, tenant, intent_id):
    row = s.scalar(select(StockOpeningIntent).where(StockOpeningIntent.tenant_id == tenant, StockOpeningIntent.id == intent_id))
    if row is None:
        raise NotFound('opening stock document not found')
    return row


def _decision(s, tenant, intent_id):
    return s.scalar(select(StockOpeningDecision).where(StockOpeningDecision.tenant_id == tenant, StockOpeningDecision.intent_id == intent_id))


def _posted(s, tenant, warehouse):
    return s.scalar(select(StockOpeningDecision.intent_id).where(StockOpeningDecision.tenant_id == tenant,
        StockOpeningDecision.warehouse_id == warehouse, StockOpeningDecision.state == 'posted'))


def _unused(s, tenant, wh, now):
    if _posted(s, tenant, wh.id):
        raise Conflict('this warehouse already has an opening balance')
    if s.scalar(select(StockMovement.id).where(StockMovement.tenant_id == tenant,
                                               StockMovement.warehouse_id == wh.id).order_by(StockMovement.id).limit(1)) is not None:
        raise Conflict('opening stock requires a warehouse with no existing movements; use a normal stocktake instead')
    if inventory._pending_stock_events(s, tenant, wh, now):
        raise Conflict('stock events are pending; finish synchronization before opening stock')


def _not_counted(s, tenant, warehouse, as_of, item_ids):
    """A count says what was on the shelf at its moment; an opening before it would be booked away at once (F156)."""
    for item_id in item_ids:
        bal = inventory.StockBalance(tenant_id=tenant, warehouse_id=warehouse, item_id=item_id)
        if inventory._counted_after(s, bal, as_of) is not None:
            raise Conflict(f'these goods were counted after the opening moment: {inventory._item(s, tenant, item_id).name}')


def _validated(s, tenant, lines):
    if not 1 <= len(lines) <= 1000 or len({x['item_id'] for x in lines}) != len(lines):
        raise inventory.InvalidInventory('each item once; opening stock must contain 1–1000 items')
    out = []
    for raw in sorted(lines, key=lambda x: x['item_id']):
        item = inventory._item(s, tenant, raw['item_id'])
        qty, val = raw['qty_micro'], raw['value_cents']
        if (type(qty) is not int or type(val) is not int or not 1 <= qty <= 10**15 or not 0 <= val <= MAX_VALUE
                or (val == 0 and not raw['confirm_zero_value'])):
            raise inventory.InvalidInventory('enter positive base quantity and explicit value; confirm a genuinely zero value')
        if item.uom == 'pcs' and qty % QTY_SCALE:
            raise inventory.InvalidInventory('piece quantities must be whole')
        if not item.active or inventory._unit_cost_micro(val, qty) > MAX_I64:
            raise inventory.InvalidInventory('item must be active and cost must fit the stock ledger')
        out.append({**raw, 'sku': item.sku, 'name': item.name, 'uom': item.uom})
    if sum(x['value_cents'] for x in out) > MAX_VALUE:
        raise inventory.InvalidInventory('opening stock value exceeds the document limit')
    return out


def prepare(s, tenant, *, warehouse_id, as_of, source, lines, key, actor, now, audit):
    wh = inventory._warehouse(s, tenant, warehouse_id)
    source = source.strip()
    if not source or len(source) > 300 or as_of.tzinfo is None or as_of > now:
        raise inventory.InvalidInventory('enter source and a cutover time no later than now')
    as_of = as_of.astimezone(timezone.utc)
    want = _hash({'warehouse_id': warehouse_id, 'as_of': as_of.isoformat(), 'source': source,
                  'lines': sorted(lines, key=lambda x: x['item_id'])})
    existing = s.scalar(select(StockOpeningIntent).where(StockOpeningIntent.tenant_id == tenant,
                                                        StockOpeningIntent.request_key == key))
    if existing is not None:
        if existing.request_hash != want:
            raise Conflict('this opening request was used for another document')
        return existing, False
    _unused(s, tenant, wh, now)
    proof = _validated(s, tenant, lines)
    _not_counted(s, tenant, warehouse_id, as_of, [x['item_id'] for x in proof])
    row = StockOpeningIntent(id=str(uuid.uuid4()), tenant_id=tenant, warehouse_id=warehouse_id,
        request_key=key, request_hash=want, as_of=as_of, source=source, lines_json=_canonical(proof),
        total_cents=sum(x['value_cents'] for x in proof), created_by=actor, created_at=now)
    s.add(row)
    try:
        s.flush(); audit('stock.opening_prepared', row); s.commit()
    except IntegrityError:
        s.rollback()
        row = s.scalar(select(StockOpeningIntent).where(StockOpeningIntent.tenant_id == tenant,
                                                        StockOpeningIntent.request_key == key))
        if row is None or row.request_hash != want:
            raise Conflict('opening request conflict') from None
        return row, False
    return row, True


def decide(s, tenant, intent_id, *, action, actor, now, bdate_for, audit):
    row = _intent(s, tenant, intent_id)
    prior = _decision(s, tenant, intent_id)
    if prior:
        if prior.state != action:
            raise Conflict('opening stock was already decided')
        return row, False
    if action not in ('posted', 'cancelled'):
        raise ValueError('invalid opening decision')
    # Serialize opening decisions before touching balances. NO KEY UPDATE on
    # PostgreSQL is compatible with FK key-share references by other ledger
    # operations; competing openings on disjoint items cannot deadlock when
    # attempting to upgrade concurrent FK locks.
    proof = json.loads(row.lines_json)
    wh = s.scalar(select(Warehouse).where(Warehouse.tenant_id == tenant,
        Warehouse.id == row.warehouse_id).with_for_update(key_share=True).execution_options(populate_existing=True))
    prior = _decision(s, tenant, intent_id)
    if prior:
        if prior.state != action:
            raise Conflict('opening stock was already decided')
        return row, False
    if action == 'posted':
        bals = inventory._lock_balances(s, tenant, [(x['item_id'], wh.id) for x in proof])
        checked = _validated(s, tenant, [{k: x[k] for k in ('item_id','qty_micro','value_cents','confirm_zero_value')} for x in proof])
        if any((a['item_id'], a['uom']) != (b['item_id'], b['uom']) for a,b in zip(proof,checked)):
            raise Conflict('opening stock item identity changed; prepare a new document')
        if sum(x['value_cents'] for x in proof) != row.total_cents:
            raise Conflict('opening stock document total differs from its stored lines')
        _unused(s, tenant, wh, now)
        _not_counted(s, tenant, wh.id, row.as_of, [x['item_id'] for x in proof])
        if any(b.qty_micro or b.value_cents or b.last_unit_cost_micro for b in bals.values()):
            raise Conflict('opening stock requires empty balances')
        for i, x in enumerate(proof, 1):
            inventory._move(s, bals[(x['item_id'], wh.id)], kind='opening_balance', qty=x['qty_micro'],
                value=x['value_cents'], ref_type='stock_opening', ref_id=row.id, ref_line=i,
                bdate=bdate_for(row.as_of), now=row.as_of)
        inventory._stock_changed(s, tenant, wh.id, [x['item_id'] for x in proof], 'stock_opening', row.id, now)
    s.add(StockOpeningDecision(intent_id=row.id, tenant_id=tenant, warehouse_id=wh.id, state=action,
                              decided_by=actor, decided_at=now))
    try:
        s.flush(); audit('stock.opening_'+action, row); s.commit()
    except IntegrityError:
        s.rollback()
        prior = _decision(s, tenant, intent_id)
        if prior and prior.state == action:
            return _intent(s,tenant,intent_id), False
        raise Conflict('opening stock was already decided or warehouse was initialized') from None
    return row, True


def out(s, row):
    d = _decision(s, row.tenant_id, row.id)
    state = d.state if d else ('superseded' if _posted(s,row.tenant_id,row.warehouse_id) else 'draft')
    return {'id':row.id,'warehouse_id':row.warehouse_id,'as_of':row.as_of.isoformat(),'source':row.source,
        'lines':json.loads(row.lines_json),'total_cents':row.total_cents,'status':state,
        'created_by':row.created_by,'created_at':row.created_at.isoformat(),
        'decided_by':d.decided_by if d else None,'decided_at':d.decided_at.isoformat() if d else None,
        'accounting_status':'opening_entry_pending' if state=='posted' else 'not_posted',
        'accounting_proposal':{'inventory_debit_cents':row.total_cents,'opening_clearing_credit_cents':row.total_cents} if state=='posted' else None}


def list_openings(s, tenant, locations):
    q = select(StockOpeningIntent).join(Warehouse, StockOpeningIntent.warehouse_id==Warehouse.id).where(StockOpeningIntent.tenant_id==tenant)
    if locations is not None:
        q = q.where(Warehouse.location_id.in_(locations))
    return [out(s,row) for row in s.scalars(q.order_by(StockOpeningIntent.created_at.desc(),StockOpeningIntent.id).limit(100))]


def mismatches(s, tenant):
    """Prove each opening movement against the exact confirmed document, not only balance sums."""
    actual = {}
    for m in s.scalars(select(StockMovement).where(StockMovement.tenant_id==tenant,StockMovement.ref_type=='stock_opening')):
        actual.setdefault(m.ref_id,[]).append((m.ref_line,m.item_id,m.warehouse_id,m.qty_micro,m.value_cents,m.cogs_cents,m.kind))
    errors=[]
    decisions={d.intent_id:d for d in s.scalars(select(StockOpeningDecision).where(StockOpeningDecision.tenant_id==tenant))}
    for row in s.scalars(select(StockOpeningIntent).where(StockOpeningIntent.tenant_id==tenant)):
        d = decisions.get(row.id)
        lines=json.loads(row.lines_json)
        if sum(x['value_cents'] for x in lines)!=row.total_cents:
            errors.append({'opening_stock':row.id,'reason':'document_total_mismatch'})
        expected = [(i,x['item_id'],row.warehouse_id,x['qty_micro'],x['value_cents'],0,'opening_balance')
                    for i,x in enumerate(lines,1)] if d and d.state=='posted' else []
        if sorted(actual.pop(row.id,[])) != expected:
            errors.append({'opening_stock':row.id,'reason':'document_movement_mismatch'})
        if d and d.state=='posted':
            # A device may report a pre-cutover sale only after opening was
            # confirmed. Never erase the sale or guess an adjustment: mark the
            # evidence inconsistent for an explicit stock/finance decision.
            late=s.scalar(select(Sale.id).join(StockMovement, (Sale.id==StockMovement.ref_id)&
                (Sale.tenant_id==StockMovement.tenant_id)).where(Sale.tenant_id==tenant,
                    StockMovement.warehouse_id==row.warehouse_id,StockMovement.ref_type=='sale',
                    Sale.created_at<row.as_of).order_by(Sale.id).limit(1))
            if late:errors.append({'opening_stock':row.id,'reason':'sale_precedes_opening_cutover'})
    errors.extend({'opening_stock':k,'reason':'missing_document'} for k in actual)
    return errors
