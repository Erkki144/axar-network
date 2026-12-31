"""What an event really cost beside work and goods, each with its source (#415 W2). Two places, two companies, two people."""
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select, text

from axar_pos.models import AppendOnlyViolation, CateringCostEntry, OutboxEvent, Payment, StockMovement, SupplierDocument
from test_event_result import COST, estimate, planned, result, wedding  # noqa: F401
from test_people_admin import ok, people  # noqa: F401

A = "/api/v1/admin/catering"


def write(api, event, key, kind="transport", cents=18000, code=201, **more):
    r = api.post(f"{A}/drafts/{event}/costs", {"request_key": key, "kind": kind, "amount_cents": cents, "cost_date": "2026-03-10",
                                               "source": "Kiirvedu, arve 17", **more})
    assert r.status_code == code, r.text
    return r.json()


def take_back(api, entry, key="void-key-01", reason="vale sündmus", code=201, said=""):
    r = api.post(f"{A}/costs/{entry}/void", {"request_key": key, "reason": reason})
    assert r.status_code == code and said in r.text, r.text
    return r.json()


GONE = "event cost is already taken back"


def done(got):
    return {c["kind"]: c["done_cents"] for c in got["costs"] if c["done_cents"] is not None}


def test_a_written_cost_stands_for_its_kind_and_the_rest_stays_as_planned(wedding, app):  # noqa: F811
    m, *_rest, ident = wedding
    before = result(m, ident)
    assert before["cost_rows"] == [] and done(before) == {}                               # nobody wrote: not nothing
    assert {c["kind"]: c["planned_cents"] for c in before["costs"]} == {k: v for k, v in COST.items() if k != "labour"}
    write(m, ident, "cost-key-01", cost_date="2026-03-09")
    got = write(m, ident, "cost-key-02", cents=4000, source="Takso  tagasi ")
    assert done(got) == {"transport": 22000} and got["planned"] == before["planned"]
    assert [(r["source"], r["amount_cents"], r["cost_date"], r["taken_back"]) for r in got["cost_rows"]] == [
        ("Kiirvedu, arve 17", 18000, "2026-03-09", None), ("Takso tagasi", 4000, "2026-03-10", None)]
    assert got == result(m, ident)                                                        # the answer is what is read afterwards
    planned(app, "t-a", ident, estimate(other_costs_cents={**COST, "transport": 99900}), 3)      # a new plan does not touch what was written
    assert done(result(m, ident)) == {"transport": 22000}
    with app.state.session_factory() as s:                                                # nothing is bought, paid, moved or told elsewhere
        assert not any(s.scalar(select(t).limit(1)) for t in (SupplierDocument, Payment, StockMovement, OutboxEvent))


def test_the_actual_result_takes_the_written_costs_and_the_work_once(wedding, app):  # noqa: F811
    from test_people_admin import term, work
    from test_people_work_shares import H, by_name, costs, divide, for_event
    m, x, _y, _f, ident = wedding
    ok(term(m, "term-owner01", amount=1000))
    shift = ok(work(m, "work-share01", x, "kokk", 1, 9))
    ok(divide(m, "share-key-01", shift, [for_event(ident, 8 * H)]))
    before = by_name(costs(m))
    for n, (kind, cents) in enumerate((("transport", 22000), ("rental", 1500), ("packaging", 0), ("other", 20000), ("overhead", 0))):
        got = write(m, ident, f"cost-key-0{n}", kind, cents)
    assert got["actual"] == {"labour_cents": 10000, "total_cost_cents": 143500, "result_cents": 206500, "margin_bp": 5900}
    assert done(got)["packaging"] == 0 and by_name(costs(m)) == before


def test_no_cost_can_be_called_labour_or_goods(wedding):  # noqa: F811
    m, *_rest, ident = wedding
    for kind in ("labour", "goods", "food", ""):
        write(m, ident, "cost-key-01", kind, code=422)
    for bad in ({"cents": -1}, {"cents": 1.5}, {"cents": 100_000_001}, {"source": ""}, {"source": "x" * 201}, {"tenant_id": "t-b"}):
        write(m, ident, "cost-key-01", code=422, **bad)
    for bad, code in (({"source": "   "}, 422), ({"cost_date": "2026-03-11"}, 422), ({"source": "a\x00b"}, 400), ({"cost_date": "1999-01-01"}, 400)):
        write(m, ident, "cost-key-01", code=code, **bad)
    assert result(m, ident)["cost_rows"] == []


def test_a_second_press_writes_nothing_and_the_same_cost_again_is_asked_about(wedding):  # noqa: F811
    m, *_rest, ident = wedding
    first = write(m, ident, "cost-key-01")
    assert write(m, ident, "cost-key-01", code=200) == first
    write(m, ident, "cost-key-01", cents=18001, code=409)
    write(m, ident, "cost-key-02", source="kiirvedu,  ARVE 17", code=409)
    assert done(write(m, ident, "cost-key-02", twice=True)) == {"transport": 36000}
    write(m, ident, "cost-key-03", "rental")                                              # another kind is another cost
    write(m, ident, "cost-key-04", "transport", 0, source="ei olnud", code=409)          # nothing and a sum cannot both be true
    write(m, ident, "cost-key-05", "other", 0, source="ei olnud")
    write(m, ident, "cost-key-06", "other", 500, code=409)


def test_a_mistake_is_taken_back_and_both_stay(wedding, app):  # noqa: F811
    m, *_rest, ident = wedding
    write(m, ident, "cost-key-01", cost_date="2026-03-09")
    row = write(m, ident, "cost-key-02", "rental", 5000)["cost_rows"][1]
    got = take_back(m, row["entry_id"])
    assert done(got) == {"transport": 18000} and len(got["cost_rows"]) == 2               # rental is unknown again, not nothing
    [gone] = [r for r in got["cost_rows"] if r["taken_back"]]
    assert (gone["amount_cents"], gone["taken_back"]["reason"]) == (5000, "vale sündmus")
    assert take_back(m, row["entry_id"], code=200) == got
    take_back(m, row["entry_id"], "void-key-02", code=409, said=GONE)
    take_back(m, got["cost_rows"][0]["entry_id"], code=409)                               # that key took back another one
    take_back(m, "nothing-here", "void-key-03", code=404)
    with app.state.session_factory() as s:
        entry = s.scalar(select(CateringCostEntry).where(CateringCostEntry.reverses_id.is_not(None)))
        assert (entry.reverses_id, entry.amount_cents) == (row["entry_id"], -5000)
        back = entry.id
        entry.source = "muu"
        with pytest.raises(AppendOnlyViolation):
            s.flush()
    take_back(m, back, "void-key-04", code=409, said=GONE)          # a taking back is not taken back
    assert done(write(m, ident, "cost-key-03", "rental", 5000)) == {"transport": 18000, "rental": 5000}    # written right the second time


def test_another_company_sees_and_writes_nothing(wedding, b):  # noqa: F811
    m, *_rest, ident = wedding
    row = write(m, ident, "cost-key-01")["cost_rows"][0]
    write(b, ident, "cost-key-02", code=404)
    take_back(b, row["entry_id"], code=404)
    write(m, "nothing-here", "cost-key-03", code=404)
    assert len(result(m, ident)["cost_rows"]) == 1


def test_two_presses_and_two_people_at_once(wedding, database_urls):  # noqa: F811
    if not database_urls[1]:
        pytest.skip("two at once need PostgreSQL")
    m, *_rest, ident = wedding
    path = f"{A}/drafts/{ident}/costs"
    body = {"kind": "transport", "amount_cents": 100, "cost_date": "2026-03-10", "source": "arve 1"}
    for keys, codes in ((["cost-same-01"] * 6, {200: 5, 201: 1}), ([f"cost-diff-0{n}" for n in range(6)], {409: 6})):
        with ThreadPoolExecutor(6) as pool:
            got = [r.status_code for r in pool.map(lambda k: m.post(path, {**body, "request_key": k}), keys)]
        assert {c: got.count(c) for c in got} == codes, got
    with ThreadPoolExecutor(6) as pool:                                                   # nobody had written this one yet
        got = [r.status_code for r in pool.map(lambda n: m.post(path, {**body, "source": "arve 2", "request_key": f"cost-new-0{n}"}), range(6))]
    assert sorted(got) == [201] + [409] * 5
    entry = result(m, ident)["cost_rows"][0]["entry_id"]
    with ThreadPoolExecutor(6) as pool:
        got = [r.status_code for r in pool.map(lambda n: m.post(f"{A}/costs/{entry}/void", {"request_key": f"void-once-0{n}", "reason": "topelt"}), range(6))]
    assert sorted(got) == [201] + [409] * 5 and done(result(m, ident)) == {"transport": 100}


def test_storage_keeps_companies_apart_and_what_was_written(wedding, app, database_urls):  # noqa: F811
    if not database_urls[1]:
        pytest.skip("actual PostgreSQL grants/RLS require PostgreSQL")
    from sqlalchemy.exc import ProgrammingError
    from test_offline_authority import _migrate
    from test_postgres import app_conn
    m, *_rest, ident = wedding
    write(m, ident, "cost-key-01")
    t = "catering_cost_entries"
    for tenant, rows in (("t-a", 1), ("t-b", 0)):
        with app_conn(app, tenant) as conn:
            assert conn.scalar(text(f"SELECT count(*) FROM {t}")) == rows
    for change in (f"UPDATE {t} SET amount_cents=1", f"DELETE FROM {t}"):
        with app_conn(app, "t-a") as conn, pytest.raises(ProgrammingError, match="permission denied"):
            conn.execute(text(change))
    with pytest.raises(RuntimeError):
        _migrate(database_urls[1], "0115", down=True)
