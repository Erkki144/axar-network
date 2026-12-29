"""#48 owner rule with real sessions: the cashier refunds alone up to the POS limit per sale;
above it a DIFFERENT manager approves. Worked by hand (Kohv 2,50, sale of 3 = 7,50, cash):

  limit 0 (default)          any refund without a manager   → 403 approval_invalid (unchanged)
  limit 5,00                 refund 1 (2,50) alone          → 201, "cashier_limit", 2,50 cash out
                             refund 1 more alone (5,00 sum) → 201
                             refund the 3rd alone (7,50)    → 403 approval_required, nothing moves
                             the 3rd with a manager's PIN   → 201 (manager refunds do not use the limit)
  limit 4,00, refund 2 at once (5,00)                       → 403, drawer and allocations unchanged
  card sale, limit 100,00    without a manager              → 403 (a card refund always needs one)
  X report: refund_free_count / refund_free_cents count only the manager-less refunds
  the limit is set by an owner / tenant-wide manager only, 0..1000,00, and audited
SQLite and PostgreSQL.
"""

import json
import threading
import uuid
from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import select

from axar_pos.models import AuthEvent, Refund, RefundAllocation
from test_auth import Client, open_drawer, settings, shop, world  # noqa: F401  (fixtures)
from test_auth import MGR_PW, approve, refund, refund_body

import pytest
from axar_pos import services
from axar_pos.models import PosSettings
from axar_pos.services import ApprovalRequired


def set_limit(shop, cents, staff_24h=100_000, hours=72):
    r = shop["adm"].put("/api/v1/admin/pos-settings", {"offline_limit_hours": hours, "refund_free_cents": cents,
                                                       "refund_free_staff_cents_24h": staff_24h})
    assert r.status_code == 200, r.text
    assert (r.json()["refund_free_cents"], r.json()["refund_free_staff_cents_24h"]) == (cents, staff_24h)
    return r


def sold3(shop):
    open_drawer(shop["till"], shop["reg"])
    r = shop["till"].sell(shop["reg"], qty=3)
    assert r.status_code == 201, r.text
    assert r.json()["total_cents"] == 750
    return r.json()


def drawer(shop):
    return shop["till"].get(f"/api/v1/registers/{shop['reg']}/drawer").json()["drawer"]


def left(shop, sale_id):
    return shop["till"].get(f"/api/v1/sales/{sale_id}").json()["refund_free_left_cents"]


def test_default_zero_keeps_every_refund_behind_a_manager(shop):
    sale = sold3(shop)
    assert left(shop, sale["id"]) == 0
    r = refund(shop, sale["id"], refund_body(shop, sale))
    assert r.status_code == 403 and r.json()["error"] == "approval_invalid"
    assert drawer(shop)["cash_refunds_cents"] == 0


def test_cashier_refunds_alone_up_to_the_limit_per_sale_then_a_manager(shop, world):
    sale = sold3(shop)
    set_limit(shop, 500)
    assert left(shop, sale["id"]) == 500
    r = refund(shop, sale["id"], refund_body(shop, sale), key="free-refund-0001")
    assert r.status_code == 201, r.text
    out = r.json()
    assert (out["total_cents"], out["cash_paid_cents"], out["approver_role"], out["approved_by"]) == \
        (250, 250, "cashier_limit", shop["cashier"])
    again = refund(shop, sale["id"], refund_body(shop, sale), key="free-refund-0001")   # replay: same refund
    assert again.status_code == 200 and again.json()["id"] == out["id"]
    receipt = shop["till"].get(f"/api/v1/refunds/{out['id']}/receipt.txt").text
    assert "Kinnitus: kassapiir, ilma juhatajata" in receipt
    assert left(shop, sale["id"]) == 250

    assert refund(shop, sale["id"], refund_body(shop, sale)).status_code == 201     # 5,00 in total: still ok
    assert left(shop, sale["id"]) == 0
    r = refund(shop, sale["id"], refund_body(shop, sale))                            # 7,50 > 5,00
    assert r.status_code == 403 and r.json()["error"] == "approval_required", r.text
    d = drawer(shop)
    assert (d["cash_refunds_cents"], d["refund_count"]) == (500, 2)                  # nothing moved
    assert shop["till"].get(f"/api/v1/sales/{sale['id']}").json()["lines"][0]["refunded_quantity"] == 2

    body = refund_body(shop, sale)
    a = approve(shop, sale["id"], body).json()["approval_id"]
    r = refund(shop, sale["id"], body, a)
    assert r.status_code == 201, r.text
    assert (r.json()["approver_role"], r.json()["approved_by"]) == ("manager", shop["manager"])
    assert drawer(shop)["cash_refunds_cents"] == 750

    x = shop["till"].get(f"/api/v1/drawer/{drawer(shop)['id']}/x-report").json()
    assert (x["refund_count"], x["refund_cents"], x["refund_free_count"], x["refund_free_cents"]) == (3, 750, 2, 500)


def test_one_refund_over_the_limit_moves_nothing(shop):
    sale = sold3(shop)
    set_limit(shop, 400)
    r = refund(shop, sale["id"], refund_body(shop, sale, qty=2))                     # 5,00 > 4,00
    assert r.status_code == 403 and r.json()["error"] == "approval_required"
    d = drawer(shop)
    assert (d["cash_refunds_cents"], d["refund_count"], d["expected_cents"]) == (0, 0, 5750)
    with shop["w"].app.state.session_factory() as s:
        assert s.scalar(select(Refund).where(Refund.original_sale_id == sale["id"])) is None
        assert all(a.refunded_quantity == 0 for a in s.scalars(select(RefundAllocation)))
    assert refund(shop, sale["id"], refund_body(shop, sale, qty=1)).status_code == 201   # 2,50 is fine


def test_parallel_refunds_of_one_sale_cannot_pass_the_limit_together(shop):
    sale = sold3(shop)
    set_limit(shop, 250)

    def one(_):
        return refund(shop, sale["id"], refund_body(shop, sale)).status_code

    with ThreadPoolExecutor(4) as ex:
        codes = list(ex.map(one, range(4)))
    assert codes.count(201) == 1, codes
    assert drawer(shop)["cash_refunds_cents"] == 250


def test_a_card_refund_always_needs_a_manager(shop):
    open_drawer(shop["till"], shop["reg"])
    set_limit(shop, 10000)
    till = shop["till"]
    tables = till.get("/api/v1/tables").json()
    o = till.post(f"/api/v1/tables/{tables[0]['id']}/order").json()
    pid = next(p["id"] for p in till.get("/api/v1/products").json())
    o = till.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"],
                                                    "lines": [{"product_id": pid, "quantity": 1}]}).json()
    r = till.post(f"/api/v1/orders/{o['id']}/payments", {"method": "card", "register_id": shop["reg"],
                                                         "expected_total_cents": 250, "amount_cents": 250},
                  {"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text
    sale_id = r.json()["bill"]["sale_id"]
    assert left(shop, sale_id) == 0
    r = refund(shop, sale_id, refund_body(shop, {"id": sale_id}))
    assert r.status_code == 403 and r.json()["error"] == "approval_invalid", r.text


def test_only_an_owner_sets_the_limit_within_bounds_and_it_is_audited(shop):
    body = {"offline_limit_hours": 72, "refund_free_cents": 500}
    assert shop["till"].put("/api/v1/admin/pos-settings", body).status_code in (401, 403)
    for bad in (-1, 100_001, "500", 1.5):
        assert shop["adm"].put("/api/v1/admin/pos-settings", {**body, "refund_free_cents": bad}).status_code == 422
    set_limit(shop, 500)
    assert shop["adm"].get("/api/v1/admin/pos-settings").json()["refund_free_cents"] == 500
    with shop["w"].app.state.session_factory() as s:
        ev = [json.loads(e.detail) for e in s.scalars(select(AuthEvent).where(AuthEvent.event == "pos_settings.changed"))]
    assert {"refund_free_cents": {"before": 0, "after": 500},
            "refund_free_staff_cents_24h": {"before": 0, "after": 100_000}}.items() <= ev[-1].items()
    for bad in (-1, 1_000_001, "500", 2.5):
        r = shop["adm"].put("/api/v1/admin/pos-settings", {**body, "refund_free_staff_cents_24h": bad})
        assert r.status_code == 422


# ------------------------------------------- staff member's rolling 24 h budget (#48, AION 18.12)


def test_a_zero_staff_budget_keeps_every_refund_behind_a_manager(shop):
    sale = sold3(shop)
    set_limit(shop, 500, staff_24h=0)
    assert left(shop, sale["id"]) == 0
    r = refund(shop, sale["id"], refund_body(shop, sale))
    assert r.status_code == 403 and r.json()["error"] == "approval_invalid"
    assert drawer(shop)["cash_refunds_cents"] == 0


def test_the_staff_budget_spans_sales_and_a_new_login_does_not_reset_it(shop, world):
    a = sold3(shop)
    b = shop["till"].sell(shop["reg"], qty=3).json()
    set_limit(shop, 500, staff_24h=600)
    assert refund(shop, a["id"], refund_body(shop, a, qty=2)).status_code == 201         # 5,00 used
    assert (left(shop, a["id"]), left(shop, b["id"])) == (0, 100)
    till2 = world.till(shop["dev"], shop["cashier"], "4829")                              # "new shift" login
    r = refund(shop, b["id"], refund_body(shop, b), client=till2)                         # 2,50 > 1,00 left
    assert r.status_code == 403 and r.json()["error"] == "approval_required", r.text
    assert drawer(shop)["cash_refunds_cents"] == 500
    body = refund_body(shop, b)
    ok = refund(shop, b["id"], body, approval=approve(shop, b["id"], body, client=till2).json()["approval_id"],
                client=till2)
    assert ok.status_code == 201, ok.text                                                 # manager: not counted
    assert left(shop, b["id"]) == 100


def test_the_staff_budget_rolls_after_24_hours(shop, world):
    a = sold3(shop)
    set_limit(shop, 750, staff_24h=250)
    assert refund(shop, a["id"], refund_body(shop, a)).status_code == 201
    assert refund(shop, a["id"], refund_body(shop, a)).json()["error"] == "approval_required"
    world.clock.at += timedelta(hours=23, minutes=59)
    till = world.till(shop["dev"], shop["cashier"], "4829")
    assert left(shop | {"till": till}, a["id"]) == 0
    world.clock.at += timedelta(minutes=2)
    till = world.till(shop["dev"], shop["cashier"], "4829")
    assert left(shop | {"till": till}, a["id"]) == 250
    assert refund(shop, a["id"], refund_body(shop, a), client=till).status_code == 201


def test_two_tills_of_one_person_cannot_pass_the_staff_budget_together(shop, world):
    """Different sales on different registers (no per-sale lock in common): only the staff row lock
    keeps the sum. On PostgreSQL this is a real race; SQLite serialises writers anyway."""
    reg2 = world.ids[("t-a", "L1", "R2")]
    till2 = world.till(world.device(shop["adm"], reg="R2", name="Kassa 2"), shop["cashier"], "4829")
    open_drawer(till2, reg2)
    a = sold3(shop)
    b = till2.sell(reg2, qty=3).json()
    assert b["total_cents"] == 750
    set_limit(shop, 750, staff_24h=250)

    def one(i):
        cl, sale, reg = (shop["till"], a, shop["reg"]) if i % 2 == 0 else (till2, b, reg2)
        return refund(shop, sale["id"], {**refund_body(shop, sale), "register_id": reg}, client=cl).status_code

    barrier = threading.Barrier(6)

    def go(i):
        barrier.wait()
        return one(i)

    with ThreadPoolExecutor(6) as ex:
        codes = list(ex.map(go, range(6)))
    assert codes.count(201) == 1, codes
    with shop["w"].app.state.session_factory() as s:
        assert sum(r.total_cents for r in s.scalars(select(Refund))) == 250


# ------------------------------------------- AION review of a73d2a9 (#188)


def test_a_tenant_wide_manager_cannot_change_the_refund_limits_but_can_save_the_rest(shop, world):
    boss = world.staff(shop["adm"], "Liis", [("manager", None)], "6618")
    secret = shop["adm"].put(f"/api/v1/admin/staff/{boss}/credentials",
                             {"login": "liis", "password": MGR_PW}).json()["totp_secret"]
    mgr = world.admin(login="liis", password=MGR_PW, secret=secret)
    set_limit(shop, 500, staff_24h=1000)
    for change in ({"refund_free_cents": 600}, {"refund_free_staff_cents_24h": 0}):
        r = mgr.put("/api/v1/admin/pos-settings", {"offline_limit_hours": 72, "refund_free_cents": 500,
                                                   "refund_free_staff_cents_24h": 1000, **change})
        assert r.status_code == 403, r.text
    ok = mgr.put("/api/v1/admin/pos-settings", {"offline_limit_hours": 48, "refund_free_cents": 500,
                                                "refund_free_staff_cents_24h": 1000})   # the form sends all
    assert ok.status_code == 200 and ok.json()["offline_limit_hours"] == 48, ok.text
    got = shop["adm"].get("/api/v1/admin/pos-settings").json()
    assert (got["refund_free_cents"], got["refund_free_staff_cents_24h"]) == (500, 1000)


def test_a_limit_lowered_during_the_refund_is_seen_by_the_final_check(shop, monkeypatch):
    """The route read the old limit (cached in the session) before the owner set 0; the final
    check inside the transaction must read the committed value: 403 and nothing moves."""
    factory = shop["w"].app.state.session_factory
    with factory() as s0:
        if s0.get_bind().dialect.name != "postgresql":
            pytest.skip("needs concurrent writers (PostgreSQL); SQLite holds one write lock")
    sale = sold3(shop)
    set_limit(shop, 500, staff_24h=1000)
    orig = services.check_free_refund

    def owner_sets_zero_first(sess, rf):
        held = sess.get(PosSettings, rf.tenant_id)   # read earlier in this tx and still referenced
        assert (held.refund_free_cents, held.refund_free_staff_cents_24h) == (500, 1000)
        with factory() as other:
            row = other.get(PosSettings, rf.tenant_id)
            row.refund_free_cents = 0
            other.commit()
        assert held.refund_free_cents == 500                # the session's copy is stale now
        return orig(sess, rf)

    monkeypatch.setattr(services, "check_free_refund", owner_sets_zero_first)
    r = refund(shop, sale["id"], refund_body(shop, sale))
    assert r.status_code == 403 and r.json()["error"] == "approval_required", r.text
    assert drawer(shop)["cash_refunds_cents"] == 0
    with factory() as s:
        assert s.scalar(select(Refund).where(Refund.original_sale_id == sale["id"])) is None


def test_no_staff_row_fails_closed(shop):
    sale = sold3(shop)
    set_limit(shop, 500, staff_24h=1000)
    with shop["w"].app.state.session_factory() as s:
        ghost = Refund(tenant_id=s.scalars(select(PosSettings)).one().tenant_id,
                       original_sale_id=sale["id"], payment_method="cash", approved_by="no-such-person",
                       approver_role=services.FREE_REFUND_ROLE, total_cents=1, created_at=shop["w"].clock())
        with pytest.raises(ApprovalRequired):
            services.check_free_refund(s, ghost)
        s.rollback()
