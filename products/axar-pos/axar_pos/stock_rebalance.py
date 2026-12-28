"""Read-only internal stock replenishment before buying.

Use existing to_order lines, today's ledger quantities and configured safety
targets. Do not count unreceived goods as transferable stock or reserve a
balance. All proposed legs still require the ordinary reviewed transfer flow.
"""
from collections import defaultdict
from sqlalchemy import and_,select
from .models import StockBalance,StockLevel,Warehouse

MAX_LEGS=100
SCALE=1_000_000


def recommend(s,tenant_id,low):
    if not low:return {"legs":[],"remaining":[],"limit_reached":False}
    item_ids=sorted({x["item_id"] for x in low})
    warehouses={w.id:w for w in s.scalars(select(Warehouse).where(Warehouse.tenant_id==tenant_id))}
    # A configured target (or minimum) is the donor's protected reserve.
    # No policy => no automatic suggestion. Incoming stock is never a donor.
    donors=defaultdict(list)
    for start in range(0,len(item_ids),500):
        rows=s.execute(select(StockLevel,StockBalance.qty_micro).join(StockBalance,and_(
            StockBalance.tenant_id==StockLevel.tenant_id,StockBalance.item_id==StockLevel.item_id,
            StockBalance.warehouse_id==StockLevel.warehouse_id)).where(
            StockLevel.tenant_id==tenant_id,StockLevel.min_qty_micro.is_not(None),
            StockLevel.item_id.in_(item_ids[start:start+500])))
        for lv,have in rows:
            reserve=lv.target_qty_micro or lv.min_qty_micro
            if lv.warehouse_id in warehouses and have>reserve:
                donors[lv.item_id].append({"warehouse_id":lv.warehouse_id,"balance":have,
                                           "reserve":reserve,"remaining":have-reserve})
    needs=[]
    for r in low:
        if r["warehouse_id"] not in warehouses:continue
        physical=max(r["qty_micro"],0)+r["on_way_qty_micro"]
        needs.append({"row":r,"minimum_gap":max(r["min_qty_micro"]-physical,0),
                      "target_gap":max((r["target_qty_micro"] or r["min_qty_micro"])-physical,0),
                      "allocated":0,"hold":r["qty_micro"]<0})
    # Two passes: no target is topped up at the expense of another outlet's
    # configured minimum, within this run. Largest minimum shortage first,
    # stable IDs for ties; largest transferable reserve surplus first.
    legs={};limit=False
    for phase in ("minimum_gap","target_gap"):
        for n in sorted(needs,key=lambda x:(-x[phase],x["row"]["warehouse_id"],x["row"]["item_id"])):
            if n["hold"]:continue
            r=n["row"];dest=r["warehouse_id"];item=r["item_id"]
            need=max(0,n[phase]-n["allocated"])
            quantum=SCALE if r["uom"]=="pcs" else 1
            for d in sorted(donors[item],key=lambda x:(-x["remaining"],x["warehouse_id"])):
                source=d["warehouse_id"]
                if not need or source==dest:continue
                q=min(need,d["remaining"])//quantum*quantum
                if not q:continue
                k=(item,source,dest)
                if k not in legs and len(legs)>=MAX_LEGS:
                    limit=True;continue
                if k not in legs:
                    legs[k]={"item_id":item,"sku":r["sku"],"name":r["name"],"uom":r["uom"],
                             "source_id":source,"source_code":warehouses[source].code,"source_name":warehouses[source].name,
                             "destination_id":dest,"destination_code":warehouses[dest].code,"destination_name":warehouses[dest].name,
                             "qty_micro":0,"source_reserve_micro":d["reserve"]}
                legs[k]["qty_micro"]+=q
                d["remaining"]-=q;n["allocated"]+=q;need-=q
    # Remaining purchase/production need is counterfactual, never an actual
    # purchase order. Preserve existing rounded actual order advice separately.
    remaining=[]
    for n in needs:
        r=n["row"];gap=max(0,n["target_gap"]-n["allocated"])
        pack=r.get("pack_qty_micro")
        rounded=(-(-gap//pack)*pack) if pack else gap
        remaining.append({"item_id":r["item_id"],"warehouse_id":r["warehouse_id"],"sku":r["sku"],"name":r["name"],
            "uom":r["uom"],"qty_micro":r["qty_micro"],"on_way_qty_micro":r["on_way_qty_micro"],
            "proposed_transfer_micro":n["allocated"],"remaining_need_micro":gap,
            "remaining_purchase_micro":None if r["made"] or n["hold"] else rounded,
            "draft_qty_micro":r.get("draft_qty_micro",0),"hold_reason":"negative_stock" if n["hold"] else None})
    return {"legs":list(legs.values()),"remaining":remaining,"limit_reached":limit}
