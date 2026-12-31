"""An event's result with the work that was really done for it (#415 W2).

The plan is the newest saved version of the event and never changes here. The cost of work comes from the approved working
time that somebody said was for this event, the goods from what was taken from the stock for it (``event_goods``), and the other costs
from what was written with a source (``event_costs``). What nobody wrote or took stays as it was planned, and that is said beside the
figure. Nothing is posted here; the place's own result keeps the same work and goods, so the two are not added up.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from . import catering_drafts, event_costs, event_goods, inventory, people_work_shares

STAGES = ("preparing", "cooking", "packing", "driving", "serving", "cleaning")     # the order of the work


def with_labour(estimate: dict, labour: int | None, told: dict[str, int | None] | None = None) -> dict:
    """The estimate's own sums with this cost of work and the goods and other costs that were told; what cannot be known is None, never nothing."""
    told = told or {}
    parts = [told.get("goods", estimate["food_cost_cents"]), *(told.get(k, estimate["other_costs_cents"][k]) for k in event_costs.KINDS), labour]
    total = None if any(x is None for x in parts) else sum(parts)
    net = estimate["net_cents"]
    left = None if total is None or net is None else net - total
    return {"labour_cents": labour, "total_cost_cents": total, "result_cents": left,
            "margin_bp": inventory.muldiv(left, 10_000, net) if left is not None and net else None}


def result(s: Session, who, draft_id: str, now: datetime, settings, *, money: bool) -> dict:
    saved = catering_drafts.detail(s, who, draft_id, None)
    costs = event_costs.of_event(s, who.tenant_id, draft_id)
    goods = event_goods.of_event(s, who.tenant_id, catering_drafts.draft(s, who, draft_id), saved["estimate"])
    done = people_work_shares.of_event(s, who.tenant_id, draft_id, now, settings)
    sums, estimate = done["totals"], saved["estimate"]
    said = bool(done["crew"])
    plan = estimate.get("work")                                          # only when the hours were planned
    hours = {}
    for x in plan["lines"] if plan else []:
        hours[x["stage"]] = hours.get(x["stage"], 0) + x["total_seconds"]
    cost = None
    if said and not sums["missing_rate_segments"] and not sums["missing_burden_segments"]:
        cost = sums["known_employer_cost_cents"]
    out = {"draft_id": draft_id, "revision": saved["revision"], "event_date": saved["event_date"],
           "paid_seconds": sums["paid_seconds"] if said else None, "crew": done["crew"],
           "planned_seconds": plan["seconds"] if plan else None,
           "stages": [{"stage": k, "planned_seconds": hours.get(k), "done_seconds": done["stages"].get(k)}
                      for k in (*STAGES, "") if k in hours or k in done["stages"]],
           "to_review": done["to_review"], "cost_rows": costs["rows"], "goods": goods,
           "costs": [{"kind": k, "planned_cents": estimate["other_costs_cents"][k], "done_cents": costs["sums"].get(k)} for k in event_costs.KINDS],
           "money": money, "net_cents": estimate["net_cents"], "planned": with_labour(estimate, estimate["other_costs_cents"]["labour"])}
    if money:
        out.update(actual=with_labour(estimate, cost, {**costs["sums"], **({"goods": goods["done_cents"]} if goods["took"] else {})}), pay_missing=said and cost is None,
                   estimated=bool(sums["estimated_segments"]) or bool(done["to_review"]))
    return out
