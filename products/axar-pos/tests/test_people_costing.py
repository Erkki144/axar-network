from datetime import datetime, timedelta, timezone
from fractions import Fraction
from zoneinfo import ZoneInfo
import pytest

from axar_pos.people_costing import (PaySnapshot, WorkSegment, CostEvidence, allocate_cents,
    daily_labour, operating_result, paid_in_window)

U = timezone.utc
D = datetime(2026, 12, 27, tzinfo=U)


def at(hours): return D + timedelta(hours=hours)


def rate(key, cents, burden=12500):
    return PaySnapshot(key, "hourly", cents, burden)


def segment(key, place, job, start, end, pay, *, staff="p1", breaks=(), approved=True):
    return WorkSegment(key, staff, place, job, at(start), at(end) if end is not None else None,
                       breaks, pay, approved)


def test_one_person_two_locations_different_jobs_and_rates():
    # 4h at 8€/h; 3h at 10€/h. 125% is synthetic, not a legal rate.
    a = segment("a", "Illu", "teenindaja", 8, 12, rate("r1", 800))
    b = segment("b", "Tiiger", "kokk", 13, 16, rate("r2", 1000))
    data = daily_labour([a, b], D, at(24), at(24))
    assert data["Illu"]["gross_cents"] == 3200
    assert data["Tiiger"]["gross_cents"] == 3000
    assert data["Illu"]["employer_cost_cents"] == 4000
    assert data["Tiiger"]["employer_cost_cents"] == 3750
    assert sum(x["employer_cost_cents"] for x in data.values()) == 7750
    assert data["Illu"]["staff_count"] == data["Tiiger"]["staff_count"] == 1
    assert all(x["status"] == "confirmed_input" for x in data.values())
    # Changed effective wage only affects newly created work, never old snapshots.
    c = segment("c", "Illu", "teenindaja", 17, 18, rate("r3", 1200))
    assert daily_labour([a, b, c], D, at(24), at(24))["Illu"]["gross_cents"] == 4400
    assert a.rate.gross_cents == 800


def test_open_work_and_open_break_are_live_estimates():
    a = segment("a", "Illu", "teenindaja", 8, None, rate("r", 1000),
                breaks=((at(10), at(10.5)), (at(12), None)), approved=False)
    data = daily_labour([a], D, at(24), at(13))["Illu"]
    assert data["paid_seconds"] == 3.5 * 3600
    assert data["gross_cents"] == 3500
    assert data["status"] == "estimate"
    assert daily_labour([a], D, at(24), at(10.25))["Illu"]["gross_cents"] == 2000


def test_employee_cannot_work_two_overlapping_locations_or_replay():
    a = segment("a", "Illu", "teenindaja", 8, 12, rate("r", 800))
    b = segment("b", "Tiiger", "kokk", 11, 14, rate("r2", 1000))
    with pytest.raises(ValueError, match="overlapping"):
        daily_labour([a,b], D, at(24), at(24))
    with pytest.raises(ValueError, match="duplicate"):
        daily_labour([a,a], D, at(24), at(24))


def test_unpaid_break_overlap_is_rejected():
    with pytest.raises(ValueError, match="overlapping"):
        segment("a","Illu","kokk",8,15,rate("r",800),
                breaks=((at(10),at(12)),(at(11),at(13))))


def test_monthly_pay_is_one_pool_not_duplicate_at_each_location():
    p = PaySnapshot("monthly-1","monthly",160000,12500,160*60)
    a = segment("a","Illu","teenindaja",8,12,p)
    b = segment("b","Tiiger","kokk",12,16,p)
    data = daily_labour([a,b],D,at(24),at(24))
    assert sum(x["gross_cents"] for x in data.values()) == 8000
    assert sum(x["employer_cost_cents"] for x in data.values()) == 10000
    assert all(x["status"] == "estimate" for x in data.values())
    # Full approved period allocation conserves the entire single monthly pool.
    assert allocate_cents(160000,{"Illu": 3, "Tiiger": 1}) == {"Illu":120000,"Tiiger":40000}
    assert sum(allocate_cents(200000,{"Illu":3,"Tiiger":1}).values()) == 200000
    with pytest.raises(ValueError,match="no allocation evidence"):
        allocate_cents(160000, {"Illu":0,"Tiiger":0})


def test_rounding_across_locations_not_per_punch():
    p = rate("r", 100, 10000)
    a = segment("a","Illu","kokk",8,8+1/60,p)
    b = segment("b","Tiiger","kokk",9,9+1/60,p)
    data = daily_labour([a,b],D,at(24),at(24))
    assert sum(x["gross_cents"] for x in data.values()) == 3
    assert sum(x["employer_cost_cents"] for x in data.values()) == 3
    assert sum(allocate_cents(100000,{str(i):1 for i in range(31)}).values()) == 100000
    assert sum(allocate_cents(-100000,{str(i):1 for i in range(31)}).values()) == -100000
    for total in range(-100,101):
        out=allocate_cents(total,{"a":1,"b":2,"c":3})
        assert sum(out.values())==total
        assert all(abs(Fraction(out[k])-Fraction(total*w,6))<1 for k,w in (("a",1),("b",2),("c",3)))


def test_business_day_split_and_daylight_saving_use_elapsed_time():
    z=ZoneInfo("Europe/Tallinn")
    start=datetime(2026,3,29,1,0,tzinfo=z)
    end=datetime(2026,3,29,5,0,tzinfo=z)
    a=WorkSegment("a","p","Tiiger","kokk",start,end,(),rate("r",1000),True)
    # Spring forward: 1 to 5 local time is three paid real hours.
    assert paid_in_window(a,start,end,end)==3*3600
    midnight=at(24)
    b=segment("b","Tiiger","kokk",23,25,rate("r",1000))
    assert paid_in_window(b,D,midnight,at(25))==3600
    assert paid_in_window(b,midnight,at(48),at(25))==3600


def test_missing_wage_and_employer_cost_are_not_zero():
    a=segment("a","Illu","kokk",8,10,None)
    b=segment("b","Tiiger","kokk",10,12,rate("r",1000,None))
    d=daily_labour([a,b],D,at(24),at(24))
    assert d["Illu"]["gross_cents"] is None
    assert d["Tiiger"]["gross_cents"] == 2000
    assert d["Tiiger"]["employer_cost_cents"] is None
    assert all(x["status"]=="missing" for x in d.values())


def test_location_profit_uses_net_revenue_and_all_costs():
    e=lambda n:CostEvidence(n,"confirmed")
    result=operating_result(revenue_net_vat=e(100000),cogs=e(35000),labour=e(22000),
                            rent=e(6000),other=e(5000),confirmed_day=True)
    assert result=={"gross_margin_cents":65000,"operating_result_cents":32000,
                    "missing":[],"status":"confirmed"}
    result=operating_result(revenue_net_vat=e(100000),cogs=e(35000),labour=e(22000),
                            rent=CostEvidence(None,"missing"),other=e(0),confirmed_day=True)
    assert result["gross_margin_cents"]==65000
    assert result["operating_result_cents"] is None and result["missing"]==["rent"]
    result=operating_result(revenue_net_vat=e(100000),cogs=e(35000),labour=CostEvidence(22000,"estimated"),
                            rent=e(6000),other=e(5000),confirmed_day=True)
    assert result["operating_result_cents"]==32000 and result["status"]=="estimated"
    with pytest.raises(ValueError):CostEvidence(0,"missing")


def test_calendar_rent_accrual_conserves_every_month_and_leap_day():
    from calendar import monthrange
    from datetime import date
    from axar_pos.people_costing import monthly_daily_amount
    for year in (2026,2028):
        for month in range(1,13):
            n=monthrange(year,month)[1]
            values=[monthly_daily_amount(100000,date(year,month,d)) for d in range(1,n+1)]
            assert sum(values)==100000
            assert max(values)-min(values)<=1
