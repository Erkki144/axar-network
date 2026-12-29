"""One press for a week: the same rules as one shift, each row on its own (docs/discovery/people-office.md)."""
from test_inventory import inv, deliver, recipe, run_worker, GROSS_10_NET  # noqa: F401
from test_people_admin import P, ok, people, term, work  # noqa: F401

B = P + "/work-batch"


def row(n, place, start, end, day="2026-03-16", **more):
    return {"request_key": f"batch-row-{n}", "staff_id": "people-1", "location_id": place, "position": "kokk",
            "create_position": True, "kind": "plan", "status": "draft", "starts_at": f"{day}T{start}:00Z",
            "ends_at": f"{day}T{end}:00Z", **more}


def plans(api, monday="2026-03-16"):
    rows = ok(api.get(P + "/work", params={"business_date": monday, "days": 7, "calendar": True}), 200)
    return [r for r in rows if r["kind"] == "plan"]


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
    assert week["people"] == [{"staff_id": "people-1", "paid_seconds": 19800, "over_week": False, "short_rest": []}]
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
    m, x, *_ = people
    ok(m.post(B, {"items": [row(1, x, "12:00", "21:00", "2026-03-22"), row(2, x, "05:00", "12:00", "2026-03-23")]}))
    assert len(ok(m.get(P + "/week", params={"monday": "2026-03-16"}), 200)["people"][0]["short_rest"]) == 1
