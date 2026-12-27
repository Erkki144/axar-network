"""F74: a shift that runs over the end of a day is in both Z reports, but its counted cash in one: its first day's."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from axar_pos.closing import _canonical
from axar_pos.models import DayClosure
from test_day_closing import close, location_id, r15

ONE, TWO = "2026-03-10", "2026-03-11"


def z(a, day):
    r = a.as_role("manager").post("/api/v1/admin/day-closures", {"location_id": location_id(a), "business_date": day})
    assert r.status_code == 201, r.text
    return r.json()["report"]


def preview(a, day):
    return a.as_role("manager").get("/api/v1/admin/day-closures/preview",
                                    params={"location_id": location_id(a), "business_date": day}).json()


@pytest.fixture
def night(a, clock):
    """Opened on the 10th with 50.00, sold on both days, counted 1.00 short on the 11th; then a shift of the 11th."""
    clock.at = datetime(2026, 3, 10, 20, 0, tzinfo=timezone.utc)
    d = a.open_drawer(5000)
    a.sell([("KOHV", 1)], 250)
    clock.at += timedelta(hours=4)
    a.sell([("KOHV", 2)], 500)
    close(a, d["id"], 5650)
    clock.at += timedelta(hours=8)
    other = a.open_drawer(3000)
    a.sell([("KOHV", 1)], 250)
    close(a, other["id"], 3250)
    return d["id"], other["id"]


@pytest.mark.parametrize("order", [(ONE, TWO), (TWO, ONE)])
def test_the_cash_of_a_night_shift_is_counted_in_one_z(a, app, night, order):
    shown = {day: preview(a, day) for day in order}
    reports = {day: z(a, day) for day in order}
    for x in (shown, reports):
        assert [x[d]["gross_cents"] for d in (ONE, TWO)] == [250, 750]                      # sales stay with their day
        assert [(x[d]["expected_cash_cents"], x[d]["counted_cents"], x[d]["variance_cents"]) for d in (ONE, TWO)] == \
            [(5750, 5650, -100), (3250, 3250, 0)]
        assert [(s["drawer_id"], s.get("cash_day")) for s in x[TWO]["shifts"]] == [(night[0], ONE), (night[1], None)]
        assert ["cash_day" in s for s in x[ONE]["shifts"]] == [False]
    assert r15(app)[0]["status"] == "ok"


def test_a_z_made_before_this_rule_still_proves_itself(a, app, night):
    """Frozen reports are never rewritten: one that counted the shift twice stays as signed, and R15 stays ok."""
    from axar_pos import closing

    z(a, ONE)
    z(a, TWO)
    with app.state.admin_engine.begin() as c:
        rows = c.exec_driver_sql("SELECT id, report_json FROM day_closures").all()
    [(cid, body)] = [(i, json.loads(t)) for i, t in rows if json.loads(t)["business_date"] == TWO]
    for s in body["shifts"]:
        s.pop("cash_day", None)
    body.update(expected_cash_cents=9000, counted_cents=8900, variance_cents=-100)
    with app.state.session_factory() as s:
        old = s.get(DayClosure, cid)
        s.expunge(old)
        old.report_json = _canonical(body)
        assert len(set(closing.recompute(s, "t-a", old))) == 1


def test_a_shift_opened_after_midnight_belongs_to_the_day_that_still_runs(a, app, clock):
    app.state.settings.business_day_cutoff_hour = 4
    clock.at = datetime(2026, 3, 10, 23, 0, tzinfo=timezone.utc)                            # 01.00 on the 11th
    d = a.open_drawer(1000)
    close(a, d["id"], 900)
    assert [(s["drawer_id"], s["variance_cents"]) for s in preview(a, ONE)["shifts"]] == [(d["id"], -100)]
    assert preview(a, TWO)["shifts"] == []
