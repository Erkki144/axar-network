"""One press for a week: the same rules as one shift, each row on its own (docs/discovery/people-office.md)."""
import pytest
from sqlalchemy import update

from axar_pos import people_week
from axar_pos.models import Register
from test_inventory import inv, deliver, recipe, run_worker, GROSS_10_NET  # noqa: F401
from test_people_admin import P, ok, people, term, work  # noqa: F401

B = P + "/work-batch"


def row(n, place, start, end, day="2026-03-16", **more):
    return {"request_key": f"batch-row-{n}", "staff_id": "people-1", "location_id": place, "position": "kokk",
            "create_position": True, "kind": "plan", "status": "draft", "starts_at": f"{day}T{start}:00Z",
            "ends_at": f"{day}T{end}:00Z", **more}


def plans(api, monday="2026-03-16"):
    rows = ok(api.get(P + "/work", params={"business_date": monday, "days": 7, "calendar": True}), 200)
    return [r for r in rows if r["kind"] == "plan" and r["status"] != "cancelled"]


def test_a_refused_row_is_named_and_the_others_are_kept(people):  # noqa: F811
    m, x, y, foreign = people
    out = ok(m.post(B, {"items": [row(1, x, "08:00", "12:00"), row(2, y, "11:00", "15:00"), row(3, y, "12:00", "16:00"),
                                  row(4, foreign, "17:00", "18:00")]}))
    assert [r["index"] for r in out["saved"]] == [0, 2]
    assert [(r["index"], r["reason"]) for r in out["refused"]] == [
        (1, "one person cannot work overlapping locations/jobs"), (3, "location not found")]
    assert len(plans(m)) == 2


def test_the_same_press_twice_makes_nothing_new_and_a_changed_row_is_refused(people):  # noqa: F811
    m, x, *_ = people
    items = [row(1, x, "08:00", "12:00"), row(2, x, "13:00", "15:00")]
    first = ok(m.post(B, {"items": items}))
    assert ok(m.post(B, {"items": items})) == first and len(plans(m)) == 2
    changed = ok(m.post(B, {"items": [{**items[0], "ends_at": "2026-03-16T12:30:00Z"}]}))
    assert changed["saved"] == [] and "different PEOPLE evidence" in changed["refused"][0]["reason"]
    assert m.post(B, {"items": [items[0], items[0]]}).status_code == 400


def test_publishing_a_week_publishes_only_what_the_person_saw(people):  # noqa: F811
    m, x, *_ = people
    made = ok(m.post(B, {"items": [row(1, x, "08:00", "12:00"), row(2, x, "13:00", "15:00")]}))["saved"]

    def publish(r, n):
        return {k: r[k] for k in ("staff_id", "location_id", "position", "position_id", "kind", "starts_at", "ends_at",
                                  "breaks", "series_id")} | {
            "status": "approved", "expected_revision": r["revision"], "request_key": f"publish-{n}"}
    ok(m.post(P + "/work", {**publish(made[1], "meanwhile"), "status": "draft", "ends_at": "2026-03-16T16:00:00Z"}))
    out = ok(m.post(B, {"items": [publish(r, n) for n, r in enumerate(made)]}))
    assert [r["index"] for r in out["saved"]] == [0]
    assert out["refused"] == [{"index": 1, "reason": "work changed; refresh before saving"}]
    assert sorted(r["status"] for r in plans(m)) == ["approved", "draft"]


def test_the_week_counts_hours_cost_and_last_weeks_sales(a, inv, people):  # noqa: F811
    m, x, y, _ = people
    ok(term(m, "week-term-1"))                                    # 8,00 €/h × 125 % = 10,00 €/h
    pause = [{"start": "2026-03-17T10:00:00Z", "end": "2026-03-17T10:30:00Z", "paid": False}]
    ok(m.post(B, {"items": [row(1, x, "08:00", "12:00", "2026-03-17", breaks=pause), row(2, y, "13:00", "15:00", "2026-03-17")]}))
    deliver(inv)
    recipe(inv)
    a.open_drawer()
    assert a.sell([("SUPP", 2)], 2 * GROSS_10_NET).status_code == 201
    run_worker(inv)
    week = ok(m.get(P + "/week", params={"monday": "2026-03-16"}), 200)
    tuesday = {p["location_id"]: p for p in week["days"][1]["places"]}
    assert (tuesday[x]["paid_seconds"], tuesday[x]["cost_cents"]) == (12600, 3500)
    assert (tuesday[y]["paid_seconds"], tuesday[y]["cost_cents"]) == (7200, 2000)
    sold = {r["location_id"]: r["net_revenue_cents"] for r in ok(m.get(P + "/day-result", params={"business_date": "2026-03-10"}), 200)["places"]}
    assert sold[x] > 0 and tuesday[x]["sales_before_cents"] == sold[x]           # one number in two places: always the same
    assert tuesday[y]["sales_before_cents"] is None                              # nothing sold is not known to be zero
    assert week["people"] == [{"staff_id": "people-1", "paid_seconds": 19800, "over_week": False, "short_rest": [], "rest_after": {}}]
    assert m.get(P + "/week", params={"monday": "2026-03-17"}).status_code == 422


def test_an_unknown_pay_leaves_the_cost_unknown(people):  # noqa: F811
    m, x, *_ = people
    ok(m.post(B, {"items": [row(1, x, "08:00", "12:00")]}))
    assert ok(m.get(P + "/week", params={"monday": "2026-03-16"}), 200)["days"][0]["places"][0]["cost_cents"] is None


def test_short_rest_and_a_long_week_are_pointed_out(people):  # noqa: F811
    m, x, y, _ = people
    late = ok(m.post(B, {"items": [row(1, x, "14:00", "22:00", "2026-03-16"), row(2, y, "07:00", "15:00", "2026-03-17")]}))["saved"]
    split = [row(3, x, "08:00", "11:00", "2026-03-19"), row(4, x, "16:00", "20:00", "2026-03-19"), row(5, x, "08:00", "12:00", "2026-03-20")]
    ok(m.post(B, {"items": split}))
    who = ok(m.get(P + "/week", params={"monday": "2026-03-16"}), 200)["people"][0]
    assert who["short_rest"] == [late[0]["series_id"]]                            # a split day with a long night is fine
    assert who["over_week"] is False
    ok(m.post(B, {"items": [row(9, x, "08:00", "23:00", "2026-03-21"), row(10, x, "08:00", "23:00", "2026-03-22")]}))
    assert ok(m.get(P + "/week", params={"monday": "2026-03-16"}), 200)["people"][0]["over_week"] is True


def test_the_sunday_night_before_counts_for_mondays_rest(people):  # noqa: F811
    """Whoever plans either week sees it: on the late Sunday and on the early Monday."""
    m, x, *_ = people
    sunday, monday = ok(m.post(B, {"items": [row(1, x, "12:00", "21:00", "2026-03-22"), row(2, x, "05:00", "12:00", "2026-03-23")]}))["saved"]

    def seen(day):
        return ok(m.get(P + "/week", params={"monday": day}), 200)["people"][0]
    assert (seen("2026-03-16")["short_rest"], seen("2026-03-16")["rest_after"]) == ([sunday["series_id"]], {})
    planned = seen("2026-03-23")
    assert planned["short_rest"] == [] and list(planned["rest_after"]) == [monday["series_id"]]
    before = planned["rest_after"][monday["series_id"]]
    assert before["location_id"] == x and before["starts_at"].startswith("2026-03-22T12:00") and before["ends_at"].startswith("2026-03-22T21:00")


def move(r, start, end, n, **more):
    return row(n, r["location_id"], start, end, series_id=r["series_id"], expected_revision=r["revision"], **more)


def test_the_order_of_the_rows_does_not_refuse_a_valid_week(people):  # noqa: F811
    m, x, *_ = people
    a1, a2 = ok(m.post(B, {"items": [row(1, x, "08:00", "12:00"), row(2, x, "12:00", "16:00")]}))["saved"]
    later = ok(m.post(B, {"items": [move(a1, "12:00", "16:00", "m1"), move(a2, "16:00", "20:00", "m2")]}))   # the whole day four hours later
    assert later["refused"] == [] and [r["revision"] for r in later["saved"]] == [2, 2]
    b1 = later["saved"][0]
    out = ok(m.post(B, {"items": [row("new", x, "11:00", "15:00"), move(b1, "12:00", "16:00", "gone", status="cancelled")]}))
    assert out["refused"] == []                                                   # the new one stands where the cancelled one was


def test_two_shifts_trade_places_draft_and_published(people):  # noqa: F811
    m, x, y, _ = people
    for status, more in (("draft", {}), ("approved", {"correction_note": "vahetus"})):
        n = status[:1]
        a1, a2 = ok(m.post(B, {"items": [row(n + "1", x, "08:00", "12:00", status=status), row(n + "2", y, "12:00", "16:00", status=status)]}))["saved"]
        items = [move(a1, "12:00", "16:00", n + "3", status=status, **more), move(a2, "08:00", "12:00", n + "4", status=status, **more)]
        out = ok(m.post(B, {"items": items}))
        assert out["refused"] == [], status
        assert ok(m.post(B, {"items": items})) == out                             # a lost answer: the same press again
        assert sorted((r["location_id"], r["starts_at"][11:13]) for r in plans(m)) == sorted([(x, "12"), (y, "08")])
        # Three that would only half fit are refused by name, all of them, and nothing moves.
        c1, c2 = out["saved"]
        bad = ok(m.post(B, {"items": [move(c1, "08:00", "12:30", n + "5", status=status, **more), move(c2, "12:00", "16:00", n + "6", status=status, **more)]}))
        assert [r["index"] for r in bad["refused"]] == [0, 1] and all("overlapping" in r["reason"] for r in bad["refused"])
        assert sorted((r["location_id"], r["starts_at"][11:13]) for r in plans(m)) == sorted([(x, "12"), (y, "08")])
        ok(m.post(B, {"items": [move(r, r["starts_at"][11:16], r["ends_at"][11:16], f"{n}c{i}", status="cancelled", **more) for i, r in enumerate((c1, c2))]}))


def test_only_shifts_that_need_each_other_go_together(people):  # noqa: F811
    """A trade is not spoilt by a third shift that cannot move, and the room it makes is there for a new one."""
    m, x, y, _ = people
    a1, a2, _d, c = ok(m.post(B, {"items": [row(1, x, "08:00", "12:00"), row(2, y, "12:00", "16:00"), row(3, x, "18:00", "20:00"), row(4, x, "21:00", "22:00")]}))["saved"]
    out = ok(m.post(B, {"items": [move(a1, "12:00", "16:00", 5), move(a2, "08:00", "11:00", 6), move(c, "19:00", "21:00", 7), row(8, x, "11:00", "12:00")]}))
    assert [r["index"] for r in out["saved"]] == [0, 1, 3]
    assert [(r["index"], "overlapping" in r["reason"]) for r in out["refused"]] == [(2, True)]
    assert sorted(r["starts_at"][11:13] for r in plans(m)) == ["08", "11", "12", "18", "21"]


def test_three_shifts_go_round_and_a_fourth_waits_for_them(people):  # noqa: F811
    m, x, *_ = people
    made = ok(m.post(B, {"items": [row(h, x, f"{h:02d}:00", f"{h + 2:02d}:00") for h in (8, 10, 12, 14)]}))["saved"]
    out = ok(m.post(B, {"items": [move(r, a, b, f"r{n}") for n, (r, (a, b)) in enumerate(zip(made, (
        ("10:00", "12:00"), ("12:00", "13:00"), ("08:00", "10:00"), ("13:00", "15:00"))))]}))
    assert out["refused"] == [] and {r["revision"] for r in out["saved"]} == {2}


def test_actual_hours_that_trade_places_are_refused_with_what_to_do(people):  # noqa: F811
    m, x, y, _ = people
    done = {"day": "2026-03-09", "kind": "attendance", "status": "approved"}
    a1, a2 = ok(m.post(B, {"items": [row(1, x, "08:00", "10:00", **done), row(2, y, "10:00", "12:00", **done)]}))["saved"]
    out = ok(m.post(B, {"items": [move(a1, "10:00", "12:00", 3, correction_note="x", **done), move(a2, "08:00", "10:00", 4, correction_note="x", **done)]}))
    assert out["saved"] == [] and all(r["reason"].startswith("shifts trade places") for r in out["refused"])


@pytest.mark.parametrize("more,why", [
    ({"starts_at": "0001-01-01T00:00:00+14:00", "ends_at": "0001-01-01T01:00:00+14:00"}, "date is outside the calendar in use"),
    ({"starts_at": "9999-12-31T22:00:00Z", "ends_at": "9999-12-31T23:59:00-12:00"}, "date is outside the calendar in use"),
    ({"correction_note": "a\x00b"}, "text holds a sign that cannot be stored"),
    ({"location_id": 10 ** 12}, "number is too large to be stored"),
    ({"position": "ko\x00kk"}, "text holds a sign that cannot be stored"),
    ({"breaks": [{"start": "0001-01-01T00:00:00+14:00", "end": "2026-03-16T10:30:00Z", "paid": False}]}, "date is outside the calendar in use")])
def test_what_cannot_be_stored_is_refused_by_name_and_the_others_are_kept(people, more, why):  # noqa: F811
    m, x, *_ = people
    bad = {**row("bad", x, "10:00", "11:00"), **more}
    out = ok(m.post(B, {"items": [row(1, x, "08:00", "09:00"), bad]}))
    assert [r["index"] for r in out["saved"]] == [0] and out["refused"] == [{"index": 1, "reason": why}]
    alone = m.post(P + "/work", {**bad, "request_key": "alone-bad-1"})
    assert alone.status_code == 400 and why in alone.text


@pytest.mark.parametrize("monday", ["0001-01-01", "9999-12-27"])
def test_a_week_at_the_edge_of_the_calendar_is_refused(people, monday):  # noqa: F811
    assert people[0].get(P + "/week", params={"monday": monday}).status_code == 422


def test_a_till_that_moved_takes_no_old_sales_along(a, app, inv, people):  # noqa: F811
    m, x, y, _ = people
    deliver(inv)
    recipe(inv)
    a.open_drawer()
    assert a.sell([("SUPP", 2)], 2 * GROSS_10_NET).status_code == 201
    run_worker(inv)
    with app.state.session_factory.begin() as s:
        s.execute(update(Register).where(Register.tenant_id == "t-a").values(location_id=y))
    sold = {r["location_id"]: r["net_revenue_cents"] for r in ok(m.get(P + "/day-result", params={"business_date": "2026-03-10"}), 200)["places"]}
    week = {p["location_id"]: p["sales_before_cents"] for p in ok(m.get(P + "/week", params={"monday": "2026-03-16"}), 200)["days"][1]["places"]}
    assert sold[x] > 0 and week[x] == sold[x] and not week.get(y)


def test_the_right_that_ends_meanwhile_stops_the_rest(app, people, monkeypatch):  # noqa: F811
    m, x, *_ = people
    asked = []
    monkeypatch.setattr(people_week, "may_go_on", lambda s, who, now: asked.append(1) or len(asked) < 2)
    out = ok(m.post(B, {"items": [row(1, x, "08:00", "09:00"), row(2, x, "10:00", "11:00")]}))
    assert len(out["saved"]) == 1 and out["refused"] == [{"index": 1, "reason": "your right to do this ended meanwhile"}]
