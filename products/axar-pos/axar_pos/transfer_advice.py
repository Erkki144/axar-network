"""AXAR smart transfers: read-only projection, explicit atomic confirmation.

A conversational or locally typed proposal is never stock. Resolve exact
tenant-bound names and units, simulate ordered legs at existing moving-average
cost, bind the preview to actual initial balances. Confirmation rechecks under
the same balance locks used by ordinary single transfers. Every leg uses the
shared inventory stage_transfer; there is no second ledger.
"""
from fractions import Fraction
from hashlib import sha256
import json
import re
import unicodedata
import uuid
from typing import Annotated
from pydantic import Field
from sqlalchemy import select,tuple_
from sqlalchemy.exc import IntegrityError
from . import ai_gateway,auth,catalog,inventory,receiving,services,stock_order
from .models import Item,Location,Warehouse,StockBalance,StockTransferBatch,StockTransferIntent,StockLevel

Name=Annotated[str,Field(min_length=1,max_length=200)]
Digest=Annotated[str,Field(pattern=r"^[a-f0-9]{64}$")]


class Leg(ai_gateway.Input):
    source:Name
    destination:Name
    item:Name
    quantity:Annotated[str,Field(min_length=1,max_length=24)]
    unit:Annotated[str,Field(min_length=1,max_length=12)]


class Plan(ai_gateway.Input):
    legs:Annotated[list[Leg],Field(min_length=1,max_length=100)]
    protect_reserve:bool=False


class TextPlan(ai_gateway.Input):
    text:Annotated[str,Field(min_length=1,max_length=20000)]


RequestKey=Annotated[str,Field(pattern=r"^[A-Za-z0-9-]{8,64}$")]


class IntentConfirmation(ai_gateway.Input):
    request_key:RequestKey
    confirmed:bool


class Confirm(ai_gateway.Input):
    plan:Plan
    preview_hash:Digest
    request_key:RequestKey
    confirmed:bool


def _canonical(data):
    return json.dumps(data,sort_keys=True,ensure_ascii=False,separators=(",",":"))


def _hash(data):
    return sha256(_canonical(data).encode()).hexdigest()


def key(text):
    return " ".join(unicodedata.normalize("NFKC",text).casefold().split())


def parse_text(who,settings,body):
    """Locally typed constrained format; no inference from pronouns or omitted goods."""
    ai_gateway.require_owner(who,settings)
    legs=[];issues=[]
    for n,line in enumerate(body.text.splitlines(),1):
        if not line.strip():continue
        m=re.fullmatch(r"\s*(.*?)\s*(?:→|->)\s*(.*?)\s*;\s*(.*?)\s*;\s*([0-9]{1,12}(?:[.,][0-9]{1,6})?)\s+([^\s;]{1,12})\s*",line)
        if not m or len(legs)>=100 or any(not v or len(v)>200 for v in m.groups()[:3]):
            issues.append({"line":n,"text":line,"reason":"explicit source, destination, item, quantity and unit required"});continue
        legs.append(dict(zip(("source","destination","item","quantity","unit"),m.groups())))
    return {"legs":legs,"issues":issues,"confirmed":False,"status":"review_required"}


def _quantity(q,u):
    if not re.fullmatch(r"[0-9]{1,12}(?:[.,][0-9]{1,6})?",q):return None
    factor=receiving.UNITS.get(u.casefold())
    if not factor or factor[0]=="pct":return None
    qty=Fraction(q.replace(",","."))*factor[1]*1_000_000
    if qty.denominator!=1 or not 1<=qty<=10**15:return None
    return {"qty_micro":int(qty),"uom":{"mass":"kg","vol":"l","count":"pcs"}[factor[0]]}


def _resolve(s,tenant,plan):
    # Explicit casefolded names/codes; a duplicate/ambiguous match is held.
    # Cache only this request's reference lookup, never historic identity.
    warehouses={}
    wl={}
    for w,l in s.execute(select(Warehouse,Location).join(Location,Location.id==Warehouse.location_id).where(
            Warehouse.tenant_id==tenant,Location.tenant_id==tenant)):
        desc={"id":w.id,"code":w.code,"name":w.name,"location_id":l.id,"location_name":l.name}
        words={key(w.code),key(w.name)}
        if w.is_default:words|={key(l.code),key(l.name)}
        warehouses[w.id]=desc
        for word in words:wl.setdefault(word,set()).add(w.id)
    il={};items={}
    for i in s.scalars(select(Item).where(Item.tenant_id==tenant,Item.active.is_(True))):
        desc={"id":i.id,"sku":i.sku,"name":i.name,"uom":i.uom};items[i.id]=desc
        for word in {key(i.name),key(i.sku)}:il.setdefault(word,set()).add(i.id)
    def lookup(text,groups,entities):
        k=key(text);ids=groups.get(k,set())
        if len(ids)==1:return entities[next(iter(ids))],[]
        if ids:return None,[entities[x] for x in sorted(ids)[:8]]
        candidates=set()
        # Suggestions, never resolving fuzzy names automatically.
        for term,group in groups.items():
            if k and (k in term or term in k):candidates.update(group)
        return None,[entities[x] for x in sorted(candidates)[:8]]
    rows=[];issues=[]
    for n,leg in enumerate(plan.legs,1):
        src,sc=lookup(leg.source,wl,warehouses);dst,dc=lookup(leg.destination,wl,warehouses)
        item,ic=lookup(leg.item,il,items);q=_quantity(leg.quantity,leg.unit)
        problem=[]
        if src is None:problem.append("source_unresolved")
        if dst is None:problem.append("destination_unresolved")
        if item is None:problem.append("item_unresolved")
        if src and dst and src["id"]==dst["id"]:problem.append("same_warehouse")
        if q is None or item and q["uom"]!=item["uom"]:problem.append("unit_or_quantity_unresolved")
        if q and item and item["uom"]=="pcs" and q["qty_micro"]%1_000_000:problem.append("fractional_piece_requires_explicit_item_policy")
        rows.append({"leg_no":n,"input":leg.model_dump(),"source":src,"destination":dst,"item":item,"quantity":q,
                     "suggestions":{"source":sc,"destination":dc,"item":ic},"issues":problem})
        if problem:issues.extend(f"{n}:{x}" for x in problem)
    if plan.protect_reserve:
        policy_keys={(r["item"]["id"],r[side]["id"]) for r in rows for side in ("source","destination") if r["item"] and r[side]}
        levels={(i,w):(target or minimum) for i,w,minimum,target in s.execute(
            select(StockLevel.item_id,StockLevel.warehouse_id,StockLevel.min_qty_micro,StockLevel.target_qty_micro)
            .where(StockLevel.tenant_id==tenant,tuple_(StockLevel.item_id,StockLevel.warehouse_id).in_(policy_keys)))}
        incoming=stock_order._on_way(s,tenant)
        for r in rows:
            if not r["item"]:continue
            for side,field,problem in (("source","protected_reserve_micro","reserve_unconfigured"),
                                      ("destination","protected_target_micro","target_unconfigured")):
                if not r[side]:continue
                k=(r["item"]["id"],r[side]["id"])
                val=levels.get(k);r[field]=val
                if side=="destination":r["destination_on_way_micro"]=incoming.get(k,0)
                if val is None:
                    r["issues"].append(problem);issues.append(f"{r['leg_no']}:{problem}")
    return rows,issues


def _keys(rows):
    return sorted({(r["item"]["id"],w["id"]) for r in rows for w in (r["source"],r["destination"])})


def _values(s,tenant,keys):
    current={(i,w):(0,0) for i,w in keys}
    for b in s.scalars(select(StockBalance).where(StockBalance.tenant_id==tenant,
                     tuple_(StockBalance.item_id,StockBalance.warehouse_id).in_(keys))):
        current[(b.item_id,b.warehouse_id)]=(b.qty_micro,b.value_cents)
    return current


def _simulate(rows,current):
    before=[{"item_id":i,"warehouse_id":w,"qty_micro":q,"value_cents":v} for (i,w),(q,v) in sorted(current.items())]
    balances=dict(current);projected=[];issues=[]
    for row in rows:
        i,w,d,q=row["item"]["id"],row["source"]["id"],row["destination"]["id"],row["quantity"]["qty_micro"]
        have,value=balances[(i,w)];there,dval=balances[(i,d)]
        if have<q:
            issues.append(f"{row['leg_no']}:insufficient_stock")
            break
        reserve=row.get("protected_reserve_micro")
        if reserve is not None and have-q<reserve:
            issues.append(f"{row['leg_no']}:reserve_violation")
            break
        target=row.get("protected_target_micro")
        if target is not None and (there<0 or there+q+row["destination_on_way_micro"]>target):
            issues.append(f"{row['leg_no']}:target_violation")
            break
        cost=value if q==have else inventory.muldiv(value,q,have)
        balances[(i,w)]=(have-q,value-cost);balances[(i,d)]=(there+q,dval+cost)
        projected.append({**row,"source_before_micro":have,"source_after_micro":have-q,
            "destination_before_micro":there,"destination_after_micro":there+q,"value_cents":cost})
    if issues:return {"legs":rows,"issues":issues,"status":"blocked","preview_hash":None,"posted":False}
    after=[{"item_id":i,"warehouse_id":w,"qty_micro":q,"value_cents":v} for (i,w),(q,v) in sorted(balances.items())]
    data={"legs":projected,"before":before,"after":after,"issues":[],"status":"review_required","posted":False}
    return {**data,"preview_hash":_hash(data)}


def preview(s,who,settings,plan):
    ai_gateway.require_owner(who,settings)
    rows,issues=_resolve(s,who.tenant_id,plan)
    if issues:return {"legs":rows,"issues":issues,"status":"blocked","preview_hash":None,"posted":False}
    return _simulate(rows,_values(s,who.tenant_id,_keys(rows)))


def confirm(s,who,settings,body):
    ai_gateway.require_owner(who,settings)
    if not body.confirmed:raise services.Conflict("human confirmation required")
    tenant=who.tenant_id;request_hash=_hash(body.model_dump(exclude_defaults=True))
    prepared=s.get(StockTransferIntent,(tenant,body.request_key))
    if prepared is not None and (prepared.created_by!=who.staff_id or prepared.request_hash!=request_hash):
        raise services.Conflict("transfer intent belongs to another request")
    def replay():
        row=s.scalar(select(StockTransferBatch).where(StockTransferBatch.tenant_id==tenant,
                     StockTransferBatch.request_key==body.request_key))
        if row is None:return None
        if row.request_hash!=request_hash or row.created_by!=who.staff_id:raise services.Conflict("transfer batch key reused for different content")
        return json.loads(row.evidence_json)
    known=replay()
    if known is not None:return known,False
    rows,issues=_resolve(s,tenant,body.plan)
    if issues:raise services.Conflict("unresolved transfer plan")
    keys=_keys(rows)
    if body.plan.protect_reserve:
        # Same tenant-level turn as stock_order.set_levels, BEFORE balance
        # locks; reserve configuration cannot race the durable posting.
        catalog._turn(s,tenant,"levels")
        catalog._turn(s,tenant,"orders")
    bals=inventory._lock_balances(s,tenant,keys)
    # Exact replay after a competing request released balance locks.
    known=replay()
    if known is not None:return known,False
    # After locking all touched balances check current identities and values
    # against the exact preview the user saw.
    current,issues=_resolve(s,tenant,body.plan)
    if issues or _keys(current)!=keys:
        s.rollback();raise services.Conflict("transfer identities changed, review again")
    result=_simulate(current,{k:(b.qty_micro,b.value_cents) for k,b in bals.items()})
    if result["preview_hash"]!=body.preview_hash:
        s.rollback();raise services.Conflict("stock or transfer plan changed, review again")
    batch_id=str(uuid.uuid4());now=settings.clock();done=[]
    try:
        for leg in result["legs"]:
            i=leg["item"]["id"];w=leg["source"]["id"];d=leg["destination"]["id"];q=leg["quantity"]["qty_micro"]
            ref=f"{batch_id}:{leg['leg_no']}"
            value=inventory.stage_transfer(s,from_warehouse_id=w,to_warehouse_id=d,
                   lines=[inventory.TransferLine(i,q)],key=ref,now=now,bals=bals,
                   bdate=services.business_date_for(now,settings))
            if value!=leg["value_cents"]:raise services.Conflict("transfer amount changed")
            inventory._stock_changed(s,tenant,w,[i],"transfer_out",ref,now)
            inventory._stock_changed(s,tenant,d,[i],"transfer_in",ref,now)
            done.append({**leg,"transfer_id":ref})
        evidence={**result,"legs":done,"batch_id":batch_id,"created_at":now.isoformat(),
                   "created_by":who.staff_id,"status":"posted","posted":True}
        s.add(StockTransferBatch(id=batch_id,tenant_id=tenant,request_key=body.request_key,
                 request_hash=request_hash,preview_hash=body.preview_hash,evidence_json=_canonical(evidence),
                 created_by=who.staff_id,created_at=now))
        auth.audit(s,now,"stock.transfer_batch","ok",tenant_id=tenant,staff_id=who.staff_id,
                   session_id=who.session_id,device_id=who.device_id,detail=_canonical({"batch":batch_id,"legs":len(done)}))
        s.commit()
        return evidence,True
    except IntegrityError:
        s.rollback()
        known=replay()
        if known is not None:return known,False
        raise services.Conflict("transfer batch conflict, review stock again") from None


def history(s,who,settings):
    ai_gateway.require_owner(who,settings)
    rows=s.scalars(select(StockTransferBatch).where(StockTransferBatch.tenant_id==who.tenant_id)
                   .order_by(StockTransferBatch.created_at.desc(),StockTransferBatch.id.desc()).limit(20))
    return {"batches":[json.loads(r.evidence_json) for r in rows]}



def intent_status(s,who,settings,request_key):
    ai_gateway.require_owner(who,settings)
    intent=s.get(StockTransferIntent,(who.tenant_id,request_key))
    if intent is None or intent.created_by!=who.staff_id:
        return {"status":"not_found"}
    batch=s.scalar(select(StockTransferBatch).where(StockTransferBatch.tenant_id==who.tenant_id,
                   StockTransferBatch.request_key==request_key))
    if batch is not None:
        if batch.created_by!=who.staff_id or batch.request_hash!=intent.request_hash:
            raise services.Conflict("transfer evidence mismatch")
        return {"status":"posted","result":json.loads(batch.evidence_json)}
    return {"status":"prepared","preview":json.loads(intent.preview_json)}


def prepare_intent(s,who,settings,body):
    """Separate durable receipt; this command never reserves or posts stock."""
    ai_gateway.require_owner(who,settings)
    if not body.confirmed:raise services.Conflict("human confirmation required")
    tenant=who.tenant_id;digest=_hash(body.model_dump(exclude_defaults=True))
    def replay():
        old=s.get(StockTransferIntent,(tenant,body.request_key))
        if old is None:return None
        if old.created_by!=who.staff_id or old.request_hash!=digest:
            raise services.Conflict("transfer intent key reused")
        return intent_status(s,who,settings,body.request_key)
    old=replay()
    if old is not None:return old,False
    batch=s.scalar(select(StockTransferBatch).where(StockTransferBatch.tenant_id==tenant,
                  StockTransferBatch.request_key==body.request_key))
    if batch is not None:
        if batch.created_by!=who.staff_id or batch.request_hash!=digest:
            raise services.Conflict("transfer key already used")
        return {"status":"posted","result":json.loads(batch.evidence_json)},False
    value=preview(s,who,settings,body.plan)
    if value["preview_hash"]!=body.preview_hash:
        raise services.Conflict("stock or transfer plan changed, review again")
    s.add(StockTransferIntent(tenant_id=tenant,request_key=body.request_key,request_hash=digest,
            preview_hash=body.preview_hash,plan_json=_canonical(body.plan.model_dump(exclude_defaults=True)),preview_json=_canonical(value),
            created_by=who.staff_id,created_at=settings.clock()))
    try:s.commit()
    except IntegrityError:
        s.rollback();old=replay()
        if old is not None:return old,False
        raise services.Conflict("transfer intent conflict") from None
    return {"status":"prepared","preview":value},True


def confirm_intent(s,who,settings,body):
    ai_gateway.require_owner(who,settings)
    if not body.confirmed:raise services.Conflict("human confirmation required")
    intent=s.get(StockTransferIntent,(who.tenant_id,body.request_key))
    if intent is None or intent.created_by!=who.staff_id:
        raise services.NotFound("transfer intent not found")
    original=Confirm(plan=Plan.model_validate_json(intent.plan_json),preview_hash=intent.preview_hash,
                     request_key=body.request_key,confirmed=True)
    if _hash(original.model_dump(exclude_defaults=True))!=intent.request_hash:
        raise services.Conflict("prepared transfer evidence mismatch")
    return confirm(s,who,settings,original)
