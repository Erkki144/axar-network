"""The goods an event really took: out of the stock once, at average cost, neither a sale nor a loss; what is left comes back at
the cost it left with (#415 W2). Ten kilos of potatoes stand at 50,00 €; twenty guests eat 0,2 kg each: 4 kg, 20,00 €."""
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import select, text

from axar_pos.models import AppendOnlyViolation, CateringGoodsEntry, OutboxEvent, Payment, Sale, StockMovement
from test_catering_drafts import request
from test_people_admin import people  # noqa: F401
from test_inventory import KG, deliver, inv, recipe, recon, stock_of  # noqa: F401


def ok(r):
    assert r.status_code in (200, 201), r.text
    return r.json()


A, P = "/api/v1/admin/catering", "/api/v1/inventory/catering"


@pytest.fixture
def party(inv, a):  # noqa: F811
    deliver(inv)
    recipe(inv)
    k = {**inv, "o": a.as_role("owner"), "a": a}
    k["event"] = ok(inv["m"].post(P + "/drafts", request(inv)))["draft_id"]
    return k


def result(k, event=None):
    return ok(k["o"].get(f"{A}/drafts/{event or k['event']}/result"))


def take(k, lines, seen=0, key=None, code=201, said="", event=None, api=None, **more):
    r = (api or k["o"]).post(f"{A}/drafts/{event or k['event']}/goods", {
        "request_key": key or str(uuid.uuid4()), "warehouse_id": k["wh"], "seen": seen, "lines": [{"item_id": i, "qty_micro": q} for i, q in lines], **more})
    assert r.status_code == code and said in r.text, r.text
    return r.json()


def back(k, entry, lines, seen=1, key=None, code=201, said="", api=None, **more):
    r = (api or k["o"]).post(f"{A}/goods/{entry}/back", {
        "request_key": key or str(uuid.uuid4()), "seen": seen, "lines": [{"item_id": i, "qty_micro": q} for i, q in lines], **more})
    assert r.status_code == code and said in r.text, r.text
    return r.json()


def shelf(k, item="potato"):
    row = stock_of(k, k[item])
    return row["qty_micro"], row["value_cents"]


def item(k, sku, name="Sool"):
    return ok(k["m"].post("/api/v1/inventory/items", {"sku": sku, "name": name, "kind": "ingredient", "uom": "kg"}))["id"]


def test_nothing_leaves_until_somebody_takes_it_and_then_once(party):
    k = party
    before = result(k)
    g = before["goods"]
    assert shelf(k) == (10 * KG, 5000) and (g["took"], g["done_cents"], g["planned_cents"], g["takes"], g["seen"]) == (False, None, 2000, [], 0)
    assert [(x["item_id"], x["planned_micro"], x["taken_micro"]) for x in g["plan"]] == [(k["potato"], 4 * KG, 0)]
    assert g["warehouse_id"] == k["wh"] in [w["id"] for w in g["warehouses"]]
    key = str(uuid.uuid4())
    got = take(k, [(k["potato"], 5 * KG)], key=key)
    assert shelf(k) == (5 * KG, 2500) and got["goods"]["done_cents"] == 2500 and got["goods"]["plan"][0]["taken_micro"] == 5 * KG
    assert take(k, [(k["potato"], 5 * KG)], key=key, code=200) == got == result(k)       # a lost answer asked again
    take(k, [(k["potato"], 6 * KG)], key=key, code=409)                                  # the same key for something else
    assert shelf(k) == (5 * KG, 2500) and got["planned"] == before["planned"]            # the plan is as it was
    assert got["actual"]["total_cost_cents"] is None                                     # nobody has said what the work was
    recon(k)
    with k["app"].state.session_factory() as s:
        assert not any(s.scalar(select(t).limit(1)) for t in (Sale, Payment))
        [m] = s.scalars(select(StockMovement).where(StockMovement.kind == "event_use"))
        assert (m.qty_micro, m.value_cents, m.cogs_cents) == (-5 * KG, -2500, 0)         # a cost of the event, not of goods sold
        assert sum(1 for e in s.scalars(select(OutboxEvent)) if e.type == "stock.changed" and '"event_goods"' in str(e.payload)) == 1


def test_the_second_person_is_told_what_the_first_did(party):
    k = party
    first = take(k, [(k["potato"], 4 * KG)])
    take(k, [(k["potato"], 4 * KG)], code=409, said="event goods changed meanwhile")     # their screen was from before
    assert shelf(k)[0] == 6 * KG
    got = take(k, [(k["potato"], KG)], seen=first["goods"]["seen"])                      # one more kilo, knowingly
    assert got["goods"]["done_cents"] == 2500 and [t["value_cents"] for t in got["goods"]["takes"]] == [2000, 500]


def test_what_is_left_comes_back_at_the_cost_it_left_with(party):
    k = party
    third = 3_333_333
    t = take(k, [(k["potato"], 3 * third + 1)])["goods"]["takes"][0]                     # everything: 50,00 €
    assert shelf(k) == (0, 0)
    deliver(k, "SL-2", 10 * KG, 9000)                                                    # new goods cost 9 €/kg
    for n in range(3):
        got = back(k, t["entry_id"], [(k["potato"], third)], seen=1 + n)
    assert got["goods"]["takes"][0]["value_cents"] == 0 and got["goods"]["took"]         # a thousandth of a gram is still out
    got = back(k, t["entry_id"], [(k["potato"], 1)], seen=4)
    assert shelf(k) == (20 * KG, 14000)                                                  # to the cent, although thirds do not divide
    assert (got["goods"]["took"], got["goods"]["done_cents"]) == (False, None)           # all back: as if nobody had taken any
    back(k, t["entry_id"], [(k["potato"], 1)], seen=5, code=422, said="more event goods come back than were taken")
    recon(k)


def test_what_cannot_come_back(party, clock):
    k = party
    salt = item(k, "SALT")
    t = take(k, [(k["potato"], 2 * KG)])["goods"]["takes"][0]["entry_id"]
    back(k, t, [(k["potato"], 2 * KG + 1)], code=422, said="more event goods")
    back(k, t, [(salt, 1)], code=422, said="more event goods")
    back(k, t, [(k["potato"], KG), (k["potato"], KG)], code=422, said="two lines")
    back(k, t, [(k["potato"], KG)], happened_at=(clock() - timedelta(hours=1)).isoformat(), code=422, said="before they were taken")
    back(k, "nothing-here", [(k["potato"], KG)], code=404)
    key = str(uuid.uuid4())
    got = back(k, t, [(k["potato"], KG)], key=key)
    assert back(k, t, [(k["potato"], KG)], key=key, code=200) == got and shelf(k) == (9 * KG, 4500)
    back(k, t, [(k["potato"], KG)], code=409, said="changed meanwhile")
    with k["app"].state.session_factory() as s:
        again = s.scalar(select(CateringGoodsEntry).where(CateringGoodsEntry.returns_id.is_not(None)))
        ident = again.id
        again.value_cents = 0
        with pytest.raises(AppendOnlyViolation):
            s.flush()
    back(k, ident, [(k["potato"], KG)], seen=2, code=409, said="only come back from a taking")
    other = ok(k["m"].post(P + "/drafts", request(k, key="draft-other-01", title="Teine")))["draft_id"]
    take(k, [(k["potato"], KG)], key=key, code=409, event=other)                         # a key is of one event and one deed
    assert shelf(k) == (9 * KG, 4500)


def test_a_price_nobody_knows_is_not_nothing_and_a_pinch_is(party):
    k = party
    salt, dill = item(k, "SALT"), item(k, "DILL", "Till")
    deliver(k, "SL-3", KG, 500, extra_lines=[{"item_id": salt, "qty_micro": KG, "net_cents": 60, "vat_rate_bp": 2400}])
    got = take(k, [(salt, 5000), (k["potato"], KG)])                                     # five grams of salt: 0,3 cents
    assert got["goods"]["unpriced"] == [] and got["goods"]["done_cents"] == 500
    got = take(k, [(dill, KG)], seen=1)                                                  # never bought: the shelf goes under nothing
    g = got["goods"]
    assert g["unpriced"] == ["Till"] and g["done_cents"] is None and g["takes"][1]["lines"][0]["negative_stock"]
    assert got["actual"]["result_cents"] is None
    deliver(k, "SL-4", KG, 500, extra_lines=[{"item_id": dill, "qty_micro": 2 * KG, "net_cents": 700, "vat_rate_bp": 2400}])
    assert result(k)["goods"]["unpriced"] == ["Till"]                                    # a price learned later does not rewrite it
    got = back(k, g["takes"][1]["entry_id"], [(dill, KG)], seen=2)
    assert got["goods"]["unpriced"] == [] and got["goods"]["done_cents"] == 500
    recon(k)


def test_goods_come_from_the_events_own_place_of_the_own_company(party, b):
    k = party
    place = ok(k["o"].post("/api/v1/admin/locations", {"code": "SADAM", "name": "Sadam"}))
    far = place["warehouses"][0]["id"]
    assert far not in [w["id"] for w in result(k)["goods"]["warehouses"]]
    lines = [(k["potato"], KG)]
    take(k, lines, warehouse_id=far, code=422, said="event's own place")
    take(k, lines, warehouse_id=999_999, code=404)
    t = take(k, lines)["goods"]["takes"][0]["entry_id"]
    theirs = b.as_role("owner")
    take(k, lines, api=theirs, code=404)
    back(k, t, lines, api=theirs, code=404)
    for bad in ({"seen": -1}, {"happened_at": "homme"}, {"tenant_id": "t-b"}):
        take(k, lines, code=422, **{"seen": 1, **bad})
    for bad in ([], [(k["potato"], 0)], [(k["potato"], 1.5)], [(k["potato"], 10**15 + 1)]):
        take(k, bad, seen=1, code=422)
    take(k, [(999_999, KG)], seen=1, code=404)
    assert shelf(k) == (9 * KG, 4500)


def test_goods_taken_before_a_count_and_written_after_it_leave_the_counted_number(party, clock):
    """The van left in the morning, the shelf was counted at noon, the taking is written in the evening."""
    k = party
    morning = clock()
    clock.at += timedelta(hours=3)
    c = ok(k["m"].post("/api/v1/inventory/counts", {"warehouse_id": k["wh"]}))["id"]
    ok(k["m"].put(f"/api/v1/inventory/counts/{c}/lines", {"lines": [{"item_id": k["potato"], "counted_qty_micro": 6 * KG}]}))
    ok(k["m"].post(f"/api/v1/inventory/counts/{c}/post"))
    clock.at += timedelta(hours=3)
    got = take(k, [(k["potato"], 4 * KG)], happened_at=morning.isoformat())
    assert shelf(k)[0] == 6 * KG and got["goods"]["done_cents"] == 2000                  # what was counted stays; the event pays its part
    take(k, [(k["potato"], KG)], seen=1, happened_at=(clock() + timedelta(minutes=1)).isoformat(), code=422)
    recon(k)


def test_the_place_pays_for_it_once_and_not_as_a_loss(party, people):  # noqa: F811
    from test_people_admin import DAY, P as PEOPLE, expense, term, work
    k = party
    loc = next(r for r in k["a"].get("/api/v1/registers").json() if r["code"] == "R1")["location"]["id"]
    ok(expense(k["o"], "event-day-rent", loc, "rent", 0))
    ok(expense(k["o"], "event-day-other", loc, "other", 300))
    ok(term(k["o"], "event-day-term1", amount=1000))
    ok(work(k["o"], "event-day-work1", loc, "kokk", 1, 9))                               # 100 €

    def place():
        return next(r for r in ok(k["o"].get(f"{PEOPLE}/day-result?business_date={DAY}"))["places"] if r["location_id"] == loc)
    before = place()
    t = take(k, [(k["potato"], 4 * KG)])["goods"]["takes"][0]["entry_id"]
    now = place()
    assert (now["event_goods_cents"], now["stock_loss_cents"], now["cogs_cents"], now["other_cents"]) == (2000, 0, before["cogs_cents"], 300)
    assert now["review_hash"] != before["review_hash"]
    assert (before["operating_result_cents"], now["operating_result_cents"]) == (-10300, -12300)
    back(k, t, [(k["potato"], KG)])
    assert place()["event_goods_cents"] == 1500 == result(k)["goods"]["done_cents"]      # the same sum in both places
    ok(k["m"].post("/api/v1/inventory/write-offs", {"warehouse_id": k["wh"], "reason": "spoiled", "lines": [{"item_id": k["potato"], "qty_micro": KG}]},
                   {"Idempotency-Key": str(uuid.uuid4())}))
    assert (place()["event_goods_cents"], place()["stock_loss_cents"]) == (1500, 500)


def test_goods_work_and_bills_give_the_result_once(app, people):  # noqa: F811
    """880 € of goods were taken and not the planned 900; Anu's eight hours were 100 €, the bills are as planned: 460 €."""
    from test_event_result import estimate, planned
    from test_people_admin import term, work
    from test_people_work_shares import H, divide, event, for_event
    from axar_pos.models import CateringDraft
    m, x, *_ = people
    planned(app, "t-a", event(app, "t-a", "ev-goods"), estimate(), 2)
    with app.state.session_factory() as s:
        wh = s.get(CateringDraft, "ev-goods").warehouse_id
    k = {"m": m, "o": m, "wh": wh, "sup": ok(m.post("/api/v1/inventory/suppliers", {"code": "F", "name": "Talu"}))["id"]}
    k["potato"] = item(k, "FOOD", "Toidukaup")
    deliver(k, "SL-9", 100 * KG, 100000)
    ok(term(m, "term-owner01", amount=1000))
    ok(divide(m, "share-key-01", ok(work(m, "work-share01", x, "kokk", 1, 9)), [for_event("ev-goods", 8 * H)]))
    before = result(k, "ev-goods")
    assert before["actual"]["total_cost_cents"] == 90000 + 10000 + 46000                  # nobody took goods yet: as planned
    got = take(k, [(k["potato"], 90 * KG)], event="ev-goods")
    assert got["actual"]["result_cents"] == before["actual"]["result_cents"]
    got = back(k, got["goods"]["takes"][0]["entry_id"], [(k["potato"], 2 * KG)])
    assert (got["actual"]["total_cost_cents"], got["actual"]["result_cents"]) == (144000, 206000)
    assert got["planned"] == before["planned"] and got["net_cents"] == 350000
    got = back(k, got["goods"]["takes"][0]["entry_id"], [(k["potato"], 88 * KG)], seen=2)
    assert got["actual"] == before["actual"]


def test_a_late_invoice_leaves_the_event_and_stays_open_to_be_seen(party):
    k = party
    note = deliver(k, "SL-5", 10 * KG, 5000)                                             # the note's price: 5 €/kg
    take(k, [(k["potato"], 20 * KG)])
    deliver(k, "ARVE-5", 10 * KG, 6000, doc_type="invoice", matches=note)                # it was 6 €/kg after all
    assert result(k)["goods"]["done_cents"] == 10000
    r = recon(k)
    assert r["price_variance_open_cents"] == 1000                                        # nobody guesses whose it is
    [v] = ok(k["m"].get("/api/v1/inventory/price-variances"))
    assert v["reason"] == "event_use"


def test_reconciliation_sees_a_row_that_does_not_match_its_goods(party, app):
    k = party
    t = take(k, [(k["potato"], KG)])["goods"]["takes"][0]["entry_id"]
    if app.state.session_factory.kw["bind"].dialect.name != "sqlite":
        pytest.skip("the row is falsified in a file database")
    with app.state.session_factory.kw["bind"].begin() as c:
        c.execute(text("UPDATE catering_goods_entries SET value_cents = 499 WHERE id = :t"), {"t": t})
    got = k["m"].get("/api/v1/inventory/reconciliation").json()
    assert not got["ok"] and {"event_goods": t, "value_cents": 499, "movements": [1, 500]} in got["mismatches"]
    with app.state.session_factory.kw["bind"].begin() as c:
        c.execute(text("PRAGMA foreign_keys=OFF"))
        c.execute(text("DELETE FROM catering_goods_entries"))
    got = k["m"].get("/api/v1/inventory/reconciliation").json()
    assert {"event_goods": t, "value_cents": None, "movements": [1, 500]} in got["mismatches"]


def test_six_people_at_once_take_the_plan_once(party, database_urls):
    if not database_urls[1]:
        pytest.skip("two at once need PostgreSQL")
    k = party
    path = f"{A}/drafts/{k['event']}/goods"
    body = {"warehouse_id": k["wh"], "seen": 0, "lines": [{"item_id": k["potato"], "qty_micro": 4 * KG}]}
    for keys, codes in (([str(uuid.uuid4()) for _ in range(6)], [201] + [409] * 5), ([str(uuid.uuid4())] * 6, [200] * 5 + [201])):
        with ThreadPoolExecutor(6) as pool:
            got = [r.status_code for r in pool.map(lambda key: k["o"].post(path, {**body, "request_key": key}), keys)]
        assert sorted(got) == codes, got
        body["lines"], body["seen"] = [{"item_id": k["potato"], "qty_micro": KG}], 1
    assert shelf(k) == (5 * KG, 2500)
    t = result(k)["goods"]["takes"][0]["entry_id"]
    with ThreadPoolExecutor(6) as pool:
        got = [r.status_code for r in pool.map(lambda _n: k["o"].post(f"{A}/goods/{t}/back", {
            "request_key": str(uuid.uuid4()), "seen": 2, "lines": [{"item_id": k["potato"], "qty_micro": 4 * KG}]}), range(6))]
    assert sorted(got) == [201] + [409] * 5 and shelf(k) == (9 * KG, 4500)
    recon(k)


def test_somebody_writing_at_the_place_does_not_stop_an_event(party, app, database_urls):
    """Every row that names a place holds its key a moment. A sale that also holds the goods would wait for us and we for it."""
    if not database_urls[1]:
        pytest.skip("two at once need PostgreSQL")
    from test_postgres import app_conn
    with ThreadPoolExecutor(1) as pool:
        with app_conn(app, "t-a") as conn:
            conn.execute(text("SELECT id FROM locations FOR KEY SHARE"))
            taking = pool.submit(take, party, [(party["potato"], KG)])
            taking.result(timeout=10)
    assert shelf(party)[0] == 9 * KG


def test_an_event_and_the_ordinary_work_of_the_place_do_not_hold_each_other(party, database_urls):
    """Both take the same potatoes and both tell the place's screens about it."""
    if not database_urls[1]:
        pytest.skip("two at once need PostgreSQL")
    k = party
    events = [ok(k["m"].post(P + "/drafts", request(k, key=f"draft-many-0{n}", title=f"Pidu {n}")))["draft_id"] for n in range(4)]
    line = {"item_id": k["potato"], "qty_micro": KG // 10}

    def work(n):
        if n % 2:
            return k["m"].post("/api/v1/inventory/write-offs", {"warehouse_id": k["wh"], "reason": "spoiled", "lines": [line]},
                               {"Idempotency-Key": str(uuid.uuid4())}).status_code
        return k["o"].post(f"{A}/drafts/{events[n // 2 % 4]}/goods", {"request_key": str(uuid.uuid4()), "warehouse_id": k["wh"], "seen": n // 8,
                                                                      "lines": [line]}).status_code
    for part in range(3):
        with ThreadPoolExecutor(8) as pool:
            assert list(pool.map(work, range(8 * part, 8 * part + 8))) == [201] * 8
    assert shelf(k)[0] == 10 * KG - 24 * KG // 10
    recon(k)


def test_storage_keeps_companies_apart_and_what_was_taken(party, app, database_urls):
    if not database_urls[1]:
        pytest.skip("actual PostgreSQL grants/RLS require PostgreSQL")
    from sqlalchemy.exc import ProgrammingError
    from test_offline_authority import _migrate
    from test_postgres import app_conn
    take(party, [(party["potato"], KG)])
    t = "catering_goods_entries"
    for tenant, rows in (("t-a", 1), ("t-b", 0)):
        with app_conn(app, tenant) as conn:
            assert conn.scalar(text(f"SELECT count(*) FROM {t}")) == rows
    for change in (f"UPDATE {t} SET value_cents=1", f"DELETE FROM {t}"):
        with app_conn(app, "t-a") as conn, pytest.raises(ProgrammingError, match="permission denied"):
            conn.execute(text(change))
    with pytest.raises(RuntimeError):
        _migrate(database_urls[1], "0116", down=True)
