"""What the working time was for, kept and read back (#415 W1): two places, two companies, the owner's own sums."""
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest
from sqlalchemy import select, text

from axar_pos.models import AppendOnlyViolation, CateringDraft, CateringDraftRevision, Location, PeopleWorkShare, Warehouse
from test_people_admin import DAY, P, ok, people, term, ts, work  # noqa: F401

SHARES, COSTS, H = P + "/work-shares", P + "/work-costs", 3600


def event(app, tenant, ident, title="Pulmad", day=date(2026, 3, 12)):
    with app.state.session_factory.begin() as s:
        wh = s.scalar(select(Warehouse).where(Warehouse.tenant_id == tenant, Warehouse.name == "Peoladu"))
        if wh is None:
            wh = Warehouse(tenant_id=tenant, code="PEO", name="Peoladu", location_id=s.scalar(select(Location.id).where(Location.tenant_id == tenant)))
            s.add(wh)
            s.flush()
        at = app.state.settings.clock()
        s.add(CateringDraft(id=ident, tenant_id=tenant, location_id=wh.location_id, warehouse_id=wh.id, created_by="x", created_at=at))
        s.flush()
        s.add(CateringDraftRevision(id=ident + "-r", tenant_id=tenant, draft_id=ident, revision=1, title=title, title_search=title.casefold(),
                                    event_date=day, payload_json="{}", payload_hash="0" * 64, request_key=ident + "-key", request_hash="0" * 64,
                                    created_by="x", created_at=at))
    return ident


def for_event(ident, seconds, activity=""):
    return {"kind": "event", "draft_id": ident, "activity": activity, "seconds": seconds}


def for_place(place, seconds, kind="sales_place"):
    return {"kind": kind, "location_id": place, "seconds": seconds}


def divide(api, key, shift, shares, rev=0):
    return api.post(SHARES, {"request_key": key, "series_id": shift["series_id"], "work_revision": shift["revision"],
                             "expected_revision": rev, "shares": shares})


def costs(api, days=1, day=DAY):
    return ok(api.get(COSTS, params={"date_from": day, "days": days}), 200)


def by_name(report):
    return {(c["kind"], c["name"]): (c["paid_seconds"], c["employer_cost_cents"]) for c in report["carriers"]}


@pytest.fixture
def day(app, people):  # noqa: F811
    m, x, y, foreign = people
    ok(term(m, "term-owner01", amount=1000))
    shift = ok(work(m, "work-share01", x, "kokk", 1, 9))                                # eight hours, 10,00 €/h and 12,50 €/h
    return m, x, y, foreign, shift, event(app, "t-a", "ev-wedding")


def test_the_owners_eight_hours(day):
    m, x, _y, _f, shift, wedding = day
    before = costs(m)
    assert by_name(before) == {("unallocated", None): (8 * H, 10000)}
    parts = [for_event(wedding, 3 * H, "cooking"), for_place(x, 2 * H), for_event(wedding, 3 * H, "serving")]
    saved = ok(divide(m, "share-key-01", shift, parts))
    assert ok(divide(m, "share-key-01", shift, parts)) == saved and saved["revision"] == 1      # a second press writes nothing
    now = costs(m)
    names = {c["location_id"]: c["name"] for c in now["carriers"]}
    assert by_name(now) == {("event", "Pulmad"): (6 * H, 7500), ("sales_place", names[x]): (2 * H, 2500)}
    [row] = now["shifts"]
    assert (row["share_revision"], row["left_seconds"], row["to_review"], len(row["shares"])) == (1, 0, False, 3)
    assert (now["events"], row["shares"][0]["activity"]) == ([{"draft_id": wedding, "title": "Pulmad", "event_date": "2026-03-12"}], "cooking")


def test_the_days_result_is_the_same_before_and_after(day):
    m, x, _y, _f, shift, wedding = day
    from test_people_admin import result
    before = result(m)
    ok(divide(m, "share-key-01", shift, [for_event(wedding, 8 * H)]))
    assert result(m) == before and before[x]["labour_cents"] == 10000


def test_a_change_is_a_new_version_and_an_old_view_does_not_write_over_it(day):
    m, x, _y, _f, shift, wedding = day
    ok(divide(m, "share-key-01", shift, [for_event(wedding, 8 * H)]))
    assert divide(m, "share-key-02", shift, [for_place(x, H)]).status_code == 409
    assert divide(m, "share-key-01", shift, [for_place(x, H)]).status_code == 409                # the same key for other parts
    assert ok(divide(m, "share-key-03", shift, [for_event(wedding, 2 * H)], rev=1))["revision"] == 2
    assert by_name(costs(m)) == {("event", "Pulmad"): (2 * H, 2500), ("unallocated", None): (6 * H, 7500)}
    ok(divide(m, "share-key-04", shift, [], rev=2))
    assert by_name(costs(m)) == {("unallocated", None): (8 * H, 10000)}


def test_a_corrected_shift_asks_for_a_new_look(day):
    m, x, _y, _f, shift, wedding = day
    ok(divide(m, "share-key-01", shift, [for_event(wedding, 6 * H), for_place(x, 2 * H)]))
    shorter = ok(work(m, "work-share02", x, "kokk", 1, 8, series=shift["series_id"], rev=1, reason="Lahkus varem"))
    now = costs(m)
    assert by_name(now) == {("unallocated", None): (7 * H, 8750)} and now["shifts"][0]["to_review"]
    assert divide(m, "share-key-02", shift, [for_event(wedding, 7 * H)], rev=1).status_code == 409    # still looks at eight hours
    ok(divide(m, "share-key-03", shorter, [for_event(wedding, 6 * H), for_place(x, H)], rev=1))
    assert not costs(m)["shifts"][0]["to_review"]


def test_what_is_refused(app, day, b):
    m, x, _y, foreign, shift, wedding = day
    other = event(app, "t-b", "ev-other", "Võõras")
    for n, (parts, code) in enumerate([
            ([for_event(wedding, 8 * H + 1)], 400), ([for_event(wedding, 5 * H), for_place(x, 4 * H)], 400),
            ([for_event(wedding, H), for_event(wedding, H)], 400), ([for_event(other, H)], 404), ([for_event("puudub", H)], 404),
            ([for_place(foreign, H)], 404), ([{"kind": "event", "location_id": x, "seconds": H}], 400),
            ([{"kind": "sales_place", "draft_id": wedding, "seconds": H}], 400), ([for_event(wedding, 0)], 422),
            ([{"kind": "event", "draft_id": wedding, "location_id": x, "seconds": H}], 400), ([for_event(wedding, 1.5)], 422)]):
        r = divide(m, f"refused-key-{n}", shift, parts)
        assert r.status_code == code, (n, r.text)
    assert divide(m, "refused-key-x", {**shift, "series_id": "puudub"}, []).status_code == 404
    assert costs(m)["shifts"][0]["share_revision"] == 0
    assert "Võõras" not in str(costs(m))
    theirs = b.as_role("owner")
    assert divide(theirs, "refused-key-b", shift, []).status_code == 404
    assert costs(theirs)["shifts"] == [] and "Pulmad" not in str(costs(theirs))


def test_open_and_cancelled_work_is_not_divided(day):
    m, x, y, _f, shift, wedding = day
    going = ok(work(m, "work-open001", y, "kokk", 9, None, status="draft"))
    assert divide(m, "open-key-0001", going, [for_event(wedding, H)]).status_code == 400
    row = next(r for r in costs(m)["shifts"] if r["series_id"] == going["series_id"])
    assert (row["paid_seconds"], row["left_seconds"]) == (None, None)
    gone = ok(work(m, "work-gone001", x, "kokk", 1, 9, status="cancelled", series=shift["series_id"], rev=1, reason="Viga"))
    assert divide(m, "gone-key-0001", gone, []).status_code == 409
    assert [r["series_id"] for r in costs(m)["shifts"]] == [going["series_id"]]         # and costs nothing any more


def test_a_period_adds_up_and_the_dates_are_checked(day):
    m, x, _y, _f, shift, wedding = day
    ok(divide(m, "share-key-01", shift, [for_event(wedding, 6 * H)]))
    whole = costs(m, 7, "2026-03-07")
    assert sum(c["employer_cost_cents"] for c in whole["carriers"]) == 10000
    assert costs(m, 1, "2026-03-09")["shifts"] == []
    for bad in ({"date_from": "1999-12-31"}, {"date_from": "2100-01-01"}, {"date_from": DAY, "days": 32}, {}):
        assert m.get(COSTS, params=bad).status_code == 422


def test_what_was_said_is_not_rewritten(app, day):
    m, *_rest, shift, wedding = day
    ok(divide(m, "share-key-01", shift, [for_event(wedding, H)]))
    with pytest.raises(AppendOnlyViolation), app.state.session_factory.begin() as s:
        s.scalar(select(PeopleWorkShare)).seconds = 1


@pytest.mark.skipif(not os.environ.get("AXAR_TEST_PG"), reason="needs PostgreSQL")
def test_two_people_divide_the_same_shift_at_once(app, day):
    m, x, _y, _f, shift, wedding = day
    with ThreadPoolExecutor(2) as pool:
        got = list(pool.map(lambda n: divide(m, f"race-key-000{n}", shift, [for_event(wedding, n * H)]).status_code, (1, 2)))
    assert sorted(got) == [201, 409]
    assert costs(m)["shifts"][0]["share_revision"] == 1


def test_postgres_keeps_companies_apart_and_what_was_said(app, day, database_urls):
    if not database_urls[1]:
        pytest.skip("needs PostgreSQL")
    from sqlalchemy.exc import IntegrityError, ProgrammingError

    from test_offline_authority import _migrate
    from test_postgres import app_conn
    m, *_rest, shift, wedding = day
    other = event(app, "t-b", "ev-other")
    ok(divide(m, "share-key-01", shift, [for_event(wedding, H)]))
    for table in ("people_work_share_revisions", "people_work_shares"):
        for tenant, seen in (("t-a", 1), ("t-b", 0)):
            with app_conn(app, tenant) as conn:
                assert conn.scalar(text(f"SELECT count(*) FROM {table}")) == seen
        for change in (f"UPDATE {table} SET tenant_id = tenant_id", f"DELETE FROM {table}"):
            with app_conn(app, "t-a") as conn, pytest.raises(ProgrammingError, match="permission denied"):
                conn.execute(text(change))
    with app_conn(app, "t-a") as conn, pytest.raises(IntegrityError):                    # another company's event, past the program
        conn.execute(text("INSERT INTO people_work_shares SELECT 'x', tenant_id, revision_id, 9, 'event', :o, NULL, '', 60 "
                          "FROM people_work_shares"), {"o": other})
    with pytest.raises(RuntimeError, match="Working time is divided"):
        _migrate(database_urls[1], "0114", down=True)
