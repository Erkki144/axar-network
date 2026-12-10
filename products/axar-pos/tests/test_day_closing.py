"""X (interim shift) and Z (day closure) reports.

X: one shift, read-only, by payment method. Z: one place and business day,
once, only when every shift is closed; frozen with a hash, numbered per place,
and no drawer may be opened for that day afterwards. Reconciliation R15
recomputes every Z. Runs on SQLite and PostgreSQL (RLS).
"""

from datetime import datetime, timezone

from sqlalchemy import select

from axar_pos import reconcile
from axar_pos.models import AuthEvent, DayClosure
from test_payments import open_bill, pay

DAY = "2026-03-10"


def location_id(api, register="R1"):
    return next(r["location"]["id"] for r in api.get("/api/v1/registers").json() if r["code"] == register)


def close(api, drawer_id, counted):
    r = api.post(f"/api/v1/drawer/{drawer_id}/close", {"counted_cents": counted})
    assert r.status_code == 200, r.text
    return r.json()


def r15(app, tenant="t-a"):
    with app.state.session_factory() as s:
        rep = reconcile.check(s, tenant)
    return next(c for c in rep["checks"] if c["check"] == "R15.day_closures"), rep


def test_x_report_splits_cash_card_and_refunds_and_writes_nothing(a, app):
    d = a.open_drawer(5000)
    s1 = a.sell([("KOHV", 2), ("SAI", 1)], 1000).json()          # cash 7.00 (6.99 rounded)
    a.sell([("KOHV", 1)], 250)                                      # cash 2.50
    o = open_bill(a, [("RAAMAT", 1)])
    assert pay(a, o["id"], "card", 1599, 1599).status_code == 201   # card 15.99
    assert a.as_role("manager").refund(s1["id"], [(1, 1)]).status_code == 201
    r = a.get(f"/api/v1/drawer/{d['id']}/x-report")
    assert r.status_code == 200, r.text
    x = r.json()
    assert x["kind"] == "X" and x["drawer"]["status"] == "open"
    assert x["sale_count"] == 3
    assert x["by_method"] == {"cash": 950, "card": 1599, "transfer": 0}
    assert x["count_by_method"] == {"cash": 2, "card": 1, "transfer": 0}
    assert x["refund_count"] == 1 and x["refund_by_method"]["cash"] > 0
    assert x["net_cents"] == x["gross_cents"] - x["refund_cents"]
    assert sum(v["gross_cents"] for v in x["vat_breakdown"]) == x["net_cents"]
    assert x["cash"]["expected_cents"] == a.drawer()["expected_cents"]
    assert x["cash"]["opening_float_cents"] == 5000
    assert x["register"]["name"] == "Kassa 1" and x["drawer"]["opened_by_name"]
    with app.state.session_factory() as s:
        assert s.scalar(select(DayClosure.id)) is None                    # X writes nothing
    # another tenant never sees this shift
    from conftest import Api
    assert Api(a.c, "t-b").get(f"/api/v1/drawer/{d['id']}/x-report").status_code == 404


def test_z_is_blocked_by_an_open_shift_then_closes_once_and_blocks_reopening(a, app):
    loc = location_id(a)
    d1 = a.open_drawer(5000, register="R1")
    d2 = a.open_drawer(2000, register="R2")
    a.sell([("KOHV", 1)], 250, register="R1")
    a.sell([("SAI", 1)], 500, register="R2")
    m = a.as_role("manager")
    pv = m.get("/api/v1/admin/day-closures/preview", params={"location_id": loc, "business_date": DAY}).json()
    assert len(pv["blockers"]) == 2 and pv["closure"] is None
    close(a, d1["id"], 5250)
    r = m.post("/api/v1/admin/day-closures", {"location_id": loc, "business_date": DAY})
    assert r.status_code == 409 and r.json()["error"] == "day_not_ready"
    close(a, d2["id"], 2400)                                           # counted short: variance shows in Z
    pv = m.get("/api/v1/admin/day-closures/preview", params={"location_id": loc, "business_date": DAY}).json()
    assert pv["blockers"] == []
    r = m.post("/api/v1/admin/day-closures", {"location_id": loc, "business_date": DAY})
    assert r.status_code == 201, r.text
    z = r.json()
    assert z["z_no"] == 1 and len(z["report_hash"]) == 64
    rep = z["report"]
    assert rep["sale_count"] == 2 and len(rep["shifts"]) == 2
    assert rep["by_method"]["cash"] == pv["by_method"]["cash"]
    assert rep["expected_cash_cents"] == sum(x["expected_cents"] for x in rep["shifts"])
    assert rep["variance_cents"] == sum(x["variance_cents"] for x in rep["shifts"])
    # once only
    again = m.post("/api/v1/admin/day-closures", {"location_id": loc, "business_date": DAY})
    assert again.status_code == 409 and again.json()["error"] == "day_closed"
    # nothing may be sold "after the closing": no drawer opens for that day
    r = a.post("/api/v1/drawer/open", {"register_id": a.register_id("R1"), "opening_float_cents": 0})
    assert r.status_code == 409 and r.json()["error"] == "day_closed"
    # list, detail, audit, reconciliation
    lst = m.get("/api/v1/admin/day-closures").json()
    assert [x["z_no"] for x in lst] == [1]
    assert m.get(f"/api/v1/admin/day-closures/{z['id']}").json()["report_hash"] == z["report_hash"]
    with app.state.session_factory() as s:
        assert s.scalar(select(AuthEvent.id).where(AuthEvent.event == "day.closed"))
    f, full = r15(app)
    assert f["status"] == "ok" and f["checked"] == 1, f
    assert full["ok"], full


def test_next_day_gets_the_next_z_number_and_other_places_are_separate(a, b, app, clock):
    loc = location_id(a)
    m = a.as_role("manager")
    close(a, a.open_drawer(0)["id"], 0)
    assert m.post("/api/v1/admin/day-closures", {"location_id": loc, "business_date": DAY}).json()["z_no"] == 1
    clock.at = datetime(2026, 3, 11, 10, 0, tzinfo=timezone.utc)
    d = a.open_drawer(0)                                                # the new day opens normally
    a.sell([("KOHV", 1)], 250)
    close(a, d["id"], 250)
    z2 = m.post("/api/v1/admin/day-closures", {"location_id": loc, "business_date": "2026-03-11"}).json()
    assert z2["z_no"] == 2 and z2["report"]["sale_count"] == 1
    # tenant b has its own numbering and cannot see tenant a's Z
    mb = b.as_role("manager")
    assert mb.get("/api/v1/admin/day-closures").json() == []
    assert mb.get(f"/api/v1/admin/day-closures/{z2['id']}").status_code == 404
    r = mb.post("/api/v1/admin/day-closures", {"location_id": loc, "business_date": DAY})
    assert r.status_code == 404


def test_future_day_is_refused_and_an_empty_day_can_be_closed(a):
    loc = location_id(a)
    m = a.as_role("manager")
    r = m.post("/api/v1/admin/day-closures", {"location_id": loc, "business_date": "2026-03-11"})
    assert r.status_code == 400
    z = m.post("/api/v1/admin/day-closures", {"location_id": loc, "business_date": DAY}).json()
    assert z["report"]["sale_count"] == 0 and z["report"]["shifts"] == []


def test_r15_fails_when_a_closed_day_changes_afterwards(a, app):
    loc = location_id(a)
    m = a.as_role("manager")
    d = a.open_drawer(0)
    a.sell([("KOHV", 1)], 250)
    close(a, d["id"], 250)
    assert m.post("/api/v1/admin/day-closures", {"location_id": loc, "business_date": DAY}).status_code == 201
    # a closed shift's count is altered after the Z: R15 must show it
    from axar_pos.models import DrawerSession
    with app.state.session_factory() as s:
        s.execute(DrawerSession.__table__.update().where(DrawerSession.id == d["id"]).values(counted_cents=999))
        s.commit()
    f, _ = r15(app)
    assert f["status"] == "fail" and f["problems"][0]["what"] == "documents changed after closing", f


def test_day_closure_rows_are_append_only(a, app):
    loc = location_id(a)
    a.as_role("manager").post("/api/v1/admin/day-closures", {"location_id": loc, "business_date": DAY})
    from axar_pos.models import AppendOnlyViolation
    import pytest
    with app.state.session_factory() as s:
        c = s.scalar(select(DayClosure))
        c.report_hash = "0" * 64
        with pytest.raises(AppendOnlyViolation):
            s.flush()
