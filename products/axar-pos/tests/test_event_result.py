"""An event's plan beside the work really done for it (#415 W2). The owner's figures: 100 guests × 35 €, food 900,
work 672, other 460 → 1468 € and 41,94 %; with 728 € of work 1412 €. Two places, two companies."""
from datetime import date, timedelta

import pytest

from axar_pos.catering_drafts import canonical, digest
from axar_pos.catering_preview import estimate_hash
from axar_pos.event_result import with_labour
from axar_pos.models import CateringDraft, CateringDraftRevision
from test_people_admin import DAY, P, ok, people, term, ts, work  # noqa: F401
from test_people_work_shares import H, by_name, costs, divide, event, for_event, for_place

COST = {"labour": 67200, "transport": 20000, "rental": 0, "packaging": 6000, "other": 20000, "overhead": 0}


def estimate(**changes):
    out = {"net_cents": 350000, "gross_cents": 434000, "gross_per_guest_cents": 4340, "food_cost_cents": 90000, "other_costs_cents": dict(COST), "missing_costs": [],
           "total_cost_cents": 203200, "estimated_result_cents": 146800, **changes}
    return {**out, "estimate_hash": estimate_hash(out)}


def planned(app, tenant, ident, est, revision=1):
    """A saved version with these figures, whole enough for its own seal."""
    payload = {"title": "Pulmad", "request": {"event_date": "2026-03-12", "guests": 100}, "estimate": est}
    with app.state.session_factory.begin() as s:
        s.add(CateringDraftRevision(id=f"{ident}-p{revision}", tenant_id=tenant, draft_id=ident, revision=revision, title="Pulmad",
                                    title_search="pulmad", event_date=date(2026, 3, 12), payload_json=canonical(payload), payload_hash=digest(payload),
                                    request_key=f"{ident}-p{revision}", request_hash="0" * 64, created_by="x", created_at=app.state.settings.clock()))


def result(api, ident, code=200):
    return ok(api.get(f"/api/v1/admin/catering/drafts/{ident}/result"), code)


@pytest.fixture
def wedding(app, people):  # noqa: F811
    m, x, y, foreign = people
    ident = event(app, "t-a", "ev-wedding")
    planned(app, "t-a", ident, estimate(), 2)
    return m, x, y, foreign, ident


def test_the_owners_figures():
    plan, done = with_labour(estimate(), 67200), with_labour(estimate(), 72800)
    assert (plan["total_cost_cents"], plan["result_cents"], plan["margin_bp"]) == (203200, 146800, 4194)
    assert (done["total_cost_cents"], done["result_cents"]) == (208800, 141200)
    assert with_labour(estimate(), None)["result_cents"] is None
    for hole in ({"food_cost_cents": None}, {"net_cents": None}, {"other_costs_cents": {**COST, "transport": None}}):
        assert with_labour(estimate(**hole), 72800)["result_cents"] is None


def test_plan_stays_and_the_work_done_is_counted_once(wedding):
    m, x, _y, _f, ident = wedding
    ok(term(m, "term-owner01", amount=1000))
    shift = ok(work(m, "work-share01", x, "kokk", 1, 9))                             # 8 h, 100 € with taxes
    empty = result(m, ident)
    assert empty["paid_seconds"] is None and empty["actual"]["labour_cents"] is None and not empty["pay_missing"]    # nobody said: not nothing
    assert empty["planned"] == {"labour_cents": 67200, "total_cost_cents": 203200, "result_cents": 146800, "margin_bp": 4194}
    ok(divide(m, "share-key-01", shift, [for_event(ident, 3 * H, "cooking"), for_place(x, 2 * H), for_event(ident, 3 * H, "serving")]))
    got = result(m, ident)
    assert (got["revision"], got["paid_seconds"], got["actual"]["labour_cents"]) == (2, 6 * H, 7500)
    assert got["actual"]["result_cents"] == 350000 - 136000 - 7500 and got["planned"] == empty["planned"]
    assert by_name(costs(m))["event", "Pulmad"] == (6 * H, 7500)                      # the same sum as in „Milleks kulus“
    assert [c["seconds"] for c in got["crew"]] == [6 * H]


def test_cents_agree_with_the_costs_view_when_a_day_is_divided_oddly(wedding, app):
    m, x, y, _f, ident = wedding
    ok(term(m, "term-owner01", amount=1001))
    one, two = ok(work(m, "work-share01", x, "kokk", 1, 4)), ok(work(m, "work-share02", y, "kokk", 5, 8))
    third = ok(work(m, "work-share03", x, "kokk", 9, 10))
    other = event(app, "t-a", "ev-other", title="Teine")
    ok(divide(m, "share-key-01", one, [for_event(ident, 3601), for_event(other, 3599)]))
    ok(divide(m, "share-key-02", two, [for_event(ident, 1234), for_place(y, 77)]))
    ok(divide(m, "share-key-03", third, [for_event(other, 1000)]))
    got = result(m, ident)
    assert (got["paid_seconds"], got["actual"]["labour_cents"]) == by_name(costs(m))["event", "Pulmad"] and got["paid_seconds"] == 4835


def test_a_half_cent_of_the_day_goes_where_the_costs_view_puts_it(wedding):
    m, x, _y, _f, ident = wedding
    ok(term(m, "term-owner01", amount=1001))                                         # two hours cost 25,025 €
    one = ok(work(m, "work-share01", x, "kokk", 1, 3))
    ok(work(m, "work-share02", x, "kokk", 5, 7))                                     # the same day, for nothing named
    ok(divide(m, "share-key-01", one, [for_event(ident, 2 * H)]))
    assert result(m, ident)["actual"]["labour_cents"] == by_name(costs(m))["event", "Pulmad"][1] == 2502


def test_a_missing_rate_and_a_shift_corrected_afterwards_are_said(wedding):
    m, x, _y, _f, ident = wedding
    shift = ok(work(m, "work-share01", x, "kokk", 1, 9))                             # nobody has said what this person is paid
    ok(divide(m, "share-key-01", shift, [for_event(ident, 8 * H)]))
    got = result(m, ident)
    assert got["pay_missing"] and got["paid_seconds"] == 8 * H and got["actual"]["labour_cents"] is None and got["actual"]["result_cents"] is None
    ok(work(m, "work-share02", x, "kokk", 1, 3, series=shift["series_id"], rev=1, reason="läks varem"))
    got = result(m, ident)
    assert got["paid_seconds"] is None and got["crew"] == [] and [r["business_date"] for r in got["to_review"]] == [str(DAY)]


def test_another_company_and_an_unknown_event(wedding, b):
    ident = wedding[-1]
    result(b, ident, 404)
    result(wedding[0], "nothing-here", 404)


def test_planned_and_done_hours_stand_side_by_side_by_stage(wedding, app):
    m, x, _y, _f, ident = wedding
    ok(term(m, "term-owner01", amount=1000))
    assert (result(m, ident)["planned_seconds"], result(m, ident)["stages"]) == (None, [])      # planned as a sum only
    lines = [{"stage": s, "people": 2, "seconds": n * H, "hourly_cents": 1400, "total_seconds": 2 * n * H, "cost_cents": 2 * n * 1400}
             for s, n in (("serving", 10), ("cooking", 5), ("cooking", 1), ("driving", 8))]
    planned(app, "t-a", ident, estimate(work={"lines": lines, "seconds": 48 * H, "cost_cents": 67200}), 3)
    shift = ok(work(m, "work-share01", x, "kokk", 1, 9))
    ok(divide(m, "share-key-01", shift, [for_event(ident, 3 * H, "cooking"), for_event(ident, H, "cleaning"), for_event(ident, 2 * H), for_place(x, 2 * H)]))
    second = ok(work(m, "work-share02", x, "kokk", 9, 10))
    ok(divide(m, "share-key-02", second, [for_event(ident, H, "cooking")]))                    # another shift, the same stage
    got = result(m, ident)
    assert (got["planned_seconds"], got["paid_seconds"]) == (48 * H, 7 * H)
    assert [(s["stage"], s["planned_seconds"], s["done_seconds"]) for s in got["stages"]] == [
        ("cooking", 12 * H, 4 * H), ("driving", 16 * H, None), ("serving", 20 * H, None), ("cleaning", None, H), ("", None, 2 * H)]
    assert sum(s["done_seconds"] or 0 for s in got["stages"]) == got["paid_seconds"]
    assert sum(s["planned_seconds"] or 0 for s in got["stages"]) == got["planned_seconds"]
