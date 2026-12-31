"""AXAR INTELLIGENCE R1: one hosted planner, deterministic read-only business tools.

No database records are sent to the model. The user question and static tool
schema are the only provider input. Planning and execution are separate requests:
authorization is checked again for every read, and a DB transaction never waits
on the provider. No money, ledger, rights, payroll or stock writes are exposed.
"""
from datetime import date, datetime, time, timedelta, timezone
import json
import re
from typing import Annotated, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select

from . import auth, inventory, people_admin, services, stock_order, stock_rebalance
from .models import AuthEvent, Location, Warehouse

OPENAI_RESPONSES = "https://api.openai.com/v1/responses"
ATTEMPT = "ai.plan.reserve"
MAX_OUTPUT = 500
MAX_ROWS = 200
Tool = Literal["sales","site_result","stock","staffing","order_advice"]
Day = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]
Id = Annotated[int, Field(strict=True,ge=1)]
Query = Annotated[str, Field(min_length=1,max_length=100)]


class Input(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)


class Question(Input):
    question: Annotated[str, Field(min_length=1,max_length=1000)]


class Sales(Input):
    date_from: Day | None
    date_to: Day | None


class PlaceDay(Input):
    day: Day | None
    location_id: Id | None


class Stock(Input):
    warehouse_id: Id | None
    item_query: Query | None


class OrderAdvice(Input):
    location_id: Id | None


class ReadPlan(Input):
    tool: Tool
    arguments: dict


TOOLS={
    "sales": (Sales,"Recorded company-wide sales and refunds by day, VAT and cents; at most 31 days."),
    "site_result": (PlaceDay,"Site revenue, COGS, labour, rent, other expenses and management result. Null means missing."),
    "stock": (Stock,"Current recorded stock by warehouse and SKU/name in base-unit millionths, not forecast."),
    "staffing": (PlaceDay,"Current observed staffing, approved/draft plans and actual labour cost evidence."),
    "order_advice": (OrderAdvice,"Goods below configured replenishment minimums; read-only advice, never order."),
}


class ProviderUnavailable(services.DomainError):
    status_code=503
    code="ai_provider_disabled_or_unavailable"


class BudgetExhausted(services.DomainError):
    status_code=429
    code="ai_daily_budget_exhausted"


def require_owner(who,settings=None):
    auth.require_admin(who)
    # The explicitly seeded local demo can inspect synthetic read results.
    # It never enables external planning (ready refuses all demo identity).
    local_demo=(who.demo and settings is not None and settings.demo_identity and settings.seed_demo_data)
    if "owner" not in who.roles and not local_demo:
        raise services.Forbidden("AXAR Intelligence R1 needs the company owner")


def ready(settings):
    # Explicit config only, never demo identity or an offline till.
    return bool(settings.ai_external_enabled and settings.ai_api_key and settings.ai_model
        and re.fullmatch(r"[a-zA-Z0-9._:-]{1,80}",settings.ai_model)
        and 1<=settings.ai_daily_attempt_limit<=1000 and not settings.demo_identity
        and not settings.edge_device_id and not settings.edge_state)


def schemas():
    return [{"type":"function","name":name,"description":description,
             "parameters":cls.model_json_schema(),"strict":True}
            for name,(cls,description) in TOOLS.items()]


def status(settings):
    return {"provider":"openai","external_enabled":ready(settings),
        "model":settings.ai_model if ready(settings) else None,"read_tools":list(TOOLS),
        "daily_attempt_limit":settings.ai_daily_attempt_limit if ready(settings) else 0,
        "business_data_sent_to_provider":False,"writes_allowed":False}


def parsed(plan: ReadPlan):
    try:
        cls=TOOLS[plan.tool][0]
        return cls.model_validate(plan.arguments)
    except (ValidationError,KeyError) as exc:
        raise services.DomainError("invalid or unrecognized AI read arguments") from None


def reserve(s,who,settings,now):
    """Durably reserve one attempt before any network call, even on failure.

    This is a per-tenant UTC-calendar-day attempt bound; token/vendor spend
    ceilings remain a deployment requirement. No reset/retry on lost reply.
    """
    require_owner(who,settings)
    if not ready(settings):
        raise ProviderUnavailable("AI external connection is disabled")
    if s.get_bind().dialect.name=="postgresql":
        s.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"ai-plan-budget:{who.tenant_id}",0))))
    first=datetime.combine(now.astimezone(timezone.utc).date(),time.min,tzinfo=timezone.utc)
    stop=first+timedelta(days=1)
    used=s.scalar(select(func.count(AuthEvent.id)).where(AuthEvent.tenant_id==who.tenant_id,
         AuthEvent.event==ATTEMPT,AuthEvent.at>=first,AuthEvent.at<stop))
    if used>=settings.ai_daily_attempt_limit:
        raise BudgetExhausted("configured daily AI attempt limit reached")
    auth.audit(s,now,ATTEMPT,"ok",tenant_id=who.tenant_id,staff_id=who.staff_id,
               session_id=who.session_id,detail="provider=openai; purpose=read_plan")
    s.commit()  # permits other cashiers/queries while network is slow


def provider_plan(settings,question: str, *, transport=None):
    if not ready(settings):
        raise ProviderUnavailable("AI external connection is disabled")
    payload={"model":settings.ai_model,"input":question.strip(),
        "instructions":"Choose exactly one provided read-only AXAR tool. Never invent business values. "
                       "No tenant, SQL, write, approval or payment tools exist. Use null for unspecified date/location.",
        "tools":schemas(),"tool_choice":"required","parallel_tool_calls":False,
        "max_output_tokens":MAX_OUTPUT,"store":False}
    try:
        with httpx.Client(timeout=12,follow_redirects=False,trust_env=False,transport=transport) as client:
            response=client.post(OPENAI_RESPONSES,json=payload,
               headers={"Authorization":"Bearer "+settings.ai_api_key})
            response.raise_for_status()
            raw=response.json()
        calls=[x for x in raw.get("output",[]) if x.get("type")=="function_call"]
        if raw.get("status")!="completed" or len(calls)!=1:
            raise ValueError("provider did not return one completed tool call")
        plan=ReadPlan.model_validate({"tool":calls[0]["name"],"arguments":json.loads(calls[0]["arguments"])})
        parsed(plan)
        return plan
    except (httpx.HTTPError,ValueError,TypeError,KeyError,AttributeError,services.DomainError):
        # Don't return provider errors, URL queries, credentials or model text.
        # A failed attempt still consumes the reserved count; no automatic retry.
        raise ProviderUnavailable("AI could not produce a valid read plan; use manual reports") from None


def _day(value,today):
    try: result=date.fromisoformat(value) if value else today
    except ValueError: raise services.DomainError("invalid calendar date") from None
    if result>today or (today-result).days>3660:
        raise services.DomainError("read date outside allowed historical period")
    return result


def _scope(s,tenant,model,ident):
    if ident is not None and s.scalar(select(model.id).where(model.tenant_id==tenant,model.id==ident)) is None:
        raise services.NotFound("requested location or warehouse not found")


def _limited(rows):
    return {"rows":rows[:MAX_ROWS],"total_rows":len(rows),"truncated":len(rows)>MAX_ROWS}


def execute(s,who,settings,plan:ReadPlan,now):
    require_owner(who,settings)
    if settings.edge_device_id or settings.edge_state:
        raise services.Forbidden("Intelligence reads central company evidence only")
    args=parsed(plan)
    today=services.business_date_for(now,settings)
    tenant=who.tenant_id
    source=""
    if plan.tool=="sales":
        first=_day(args.date_from or args.date_to,today)
        last=_day(args.date_to or args.date_from,today)
        if last<first or (last-first).days>=31:
            raise services.DomainError("at most 31 consecutive business days")
        rows=[]
        for n in range((last-first).days+1):
            report=services.daily_summary(s,tenant,first+timedelta(days=n))
            rows.append({**{k:report[k] for k in ("business_date","sale_count","refund_count","net_total_cents","net_vat_cents","net_cash_cents")},
                         "net_revenue_cents":report["net_total_cents"]-report["net_vat_cents"]})
        data={"rows":rows,"status":"recorded_sales_and_refunds_not_profit"}
        source="GET /api/v1/reports/daily"
    elif plan.tool in ("site_result","staffing"):
        day=_day(args.day,today);_scope(s,tenant,Location,args.location_id)
        report=people_admin.day_profit(s,tenant,day,now,settings)
        places=[r for r in report["places"] if args.location_id is None or r["location_id"]==args.location_id]
        if plan.tool=="site_result":
            fields=("location_id","name","net_revenue_cents","cogs_cents","labour_cents","rent_cents","other_cents",
                "stock_loss_cents","event_goods_cents","operating_result_cents","labour_status","ready_to_confirm","review_hash",
                "sale_event_ids","work_revision_ids","stock_movement_ids","rent_evidence_id","other_evidence_id","last_close")
            data={"rows":[{k:r[k] for k in fields} for r in places],"business_date":day.isoformat(),
                  "settlement":report["settlement"],"shared_unallocated":report["shared_unallocated"]}
        else:
            data={"business_date":day.isoformat(),"live_available":day==today,
                "staffing":[r for r in report["staffing"] if args.location_id is None or r["location_id"]==args.location_id],
                "rows":[{k:r[k] for k in ("location_id","name","staff_count","paid_seconds","labour_cents","labour_status",
                           "planned_paid_seconds","planned_labour_cents","planned_to_now_seconds")} for r in places]}
        source="GET /api/v1/admin/people/day-result"
    elif plan.tool=="stock":
        _scope(s,tenant,Warehouse,args.warehouse_id)
        part=(args.item_query or "").strip().casefold()
        rows=[r for r in inventory.stock(s,tenant) if (args.warehouse_id is None or r["warehouse_id"]==args.warehouse_id)
              and (not part or part in r["sku"].casefold() or part in r["name"].casefold())]
        data={**_limited(rows),"quantity_scale":1000000,"status":"recorded_current_balances"}
        source="GET /api/v1/inventory/stock"
    else:
        _scope(s,tenant,Location,args.location_id)
        advice=stock_order.to_order(s,tenant,today=today,locations={args.location_id} if args.location_id else None)
        data={**_limited(advice["lines"]),"warehouse_ids":advice["warehouses"],"status":"advice_only_no_order_sent",
              "internal_transfer":stock_rebalance.recommend(s,tenant,advice["lines"])}
        data["internal_transfer"]["remaining"]=data["internal_transfer"]["remaining"][:MAX_ROWS]
        source="GET /api/v1/inventory/to-order"
    return {"tool":plan.tool,"source":source,"as_of":now.isoformat(),"data":data,
            "model_calculated_values":False,"writes_performed":False}
