"""#72 / #81: a bill with a discount, settled on a till without the centre, is recorded at the centre.

Before: every such bill waited for review and nobody could accept it. Two real nodes with real identity;
every expected sum is written out here. A coffee is 2,50; two are 5,00."""

import json
from datetime import timedelta

import pytest
from sqlalchemy import select
from test_auth import open_drawer, settings, shop, world  # noqa: F401 - fixtures
from test_drawer_sync import approve, deliver, move, retry, set_price, waiting
from test_edge_catalog import publish
from test_edge_login import KATI, MART
from test_edge_setup import central, code_for, make_till, till  # noqa: F401 - fixtures
from test_till_bills import drawers, failed_checks, reg, start_bill, tender

from axar_pos import authority, edge_catalog, journal, offline, sync
from axar_pos.models import (AuthEvent, DeviceInbox, DrawerSession, Order, OrderLine, Payment, PosSettings, Product, Sale, SaleLine,
                             Staff, SyncOutbox)

URL = "/api/v1/sync/quarantine"


@pytest.fixture
def kati(shop, till):
    assert till.enroll(code_for(shop)).status_code == 201
    till.unlock(MART)
    k = till.unlock(KATI)
    open_drawer(k, reg(till), 1_000)
    return k


def give(cl, till, order, pct, reason="REGULAR", text=None, headers=None):
    o = cl.get(f"/api/v1/orders/{order}").json()
    p = o["lines"][0]["product_id"]
    r = cl.c.put(f"/api/v1/orders/{order}/lines/{p}/discount", json={
        "version": o["version"], "pct": pct, "reason_code": reason, "reason_text": text}, headers={**cl.h, **(headers or {})})
    assert r.status_code == 200, r.text


def approved(cl, till, order, pct, reason="REGULAR"):
    p = cl.get(f"/api/v1/orders/{order}").json()["lines"][0]["product_id"]
    return approve(cl, "discount", {"order_id": order, "product_id": p, "pct": pct, "reason_code": reason})


def drawers_of(till):
    [d] = till.rows(DrawerSession)
    return d.id


def till_limit(till, pct):
    """A till with a higher limit than the centre's: OFFICE lowered it and the till had not heard yet."""
    with till.f() as s:
        offline.set_offline_limit(s, tenant_id="t-a", hours=72, actor="office", now=till.app.state.settings.clock(), discount_free_pct=pct)


def queue(shop):
    [q] = [x for x in shop["w"].admin().get(URL).json() if x["status"] == "quarantined"]
    return q


def accept(shop, q, replaced_at=None):
    return shop["w"].admin().post(f"{URL}/{q['id']}/accept-discounts",
                                  {"proof": q["discounts"]["proof"], "replaced_at": replaced_at})


def centre_limit(shop, pct):
    with shop["w"].app.state.session_factory() as s:
        offline.set_offline_limit(s, tenant_id="t-a", hours=72, actor="office", now=shop["w"].clock(), discount_free_pct=pct)


def swap_roles(shop):
    """OFFICE makes the cashier a manager and the manager a cashier; the till has not heard of it."""
    shop["w"].clock.at += timedelta(minutes=10)
    with shop["w"].app.state.session_factory.begin() as s:
        for who, role in ((shop["cashier"], "manager"), (shop["manager"], "cashier")):
            person = s.get(Staff, who)
            for x in person.roles[1:]:
                s.delete(x)
            person.roles[0].role = role
        s.flush()
        authority.refresh(s, "t-a", shop["w"].clock())
    shop["w"].clock.at += timedelta(minutes=10)


def nothing_recorded(shop):
    return [len(central(shop, m)) for m in (Sale, Order, Payment)] == [0, 0, 0] and [d.cash_sales_cents for d in drawers(shop)] == [0]


def rewrite(till, change):
    [row] = [x for x in till.rows(SyncOutbox) if x.entry_type == "sale"]
    p = json.loads(row.payload)
    change(p)
    with till.f.begin() as s:
        r = s.get(SyncOutbox, row.entry_id)
        r.payload = journal._canonical(p)
        r.payload_hash = journal._sha(r.payload)


def test_a_discounted_bill_made_without_the_centre_is_recorded_there(shop, till, kati):
    """3 coffees at 2,51 = 7,53; 10 % is 0,753, half-up 0,75: the guest owes 6,78 and pays 6,80 in cash."""
    set_price(shop, 251)
    with till.f.begin() as s:
        s.scalar(select(Product).where(Product.sku == "KOHV")).price_cents = 251
    till.up = False
    order = start_bill(kati, till, 3)
    give(kati, till, order, 10, "OTHER", "ootas kaua")
    tender(kati, till, order, "cash", 678, 678, tendered_cents=1_000)
    [there] = till.rows(Sale)
    till.up = True
    deliver(till)
    assert waiting(shop) == []
    [s] = central(shop, Sale)
    assert (s.total_cents, s.cash_rounding_cents, s.cash_due_cents, s.change_cents) == (678, 2, 680, 320)
    assert (s.vat_cents, s.receipt_label) == (there.vat_cents, there.receipt_label)
    [ln] = central(shop, SaleLine)
    assert (ln.unit_price_cents, ln.quantity, ln.discount_pct, ln.discount_cents, ln.discount_reason, ln.gross_cents) == \
        (251, 3, 10, 75, "OTHER", 678)
    [ol] = central(shop, OrderLine)
    assert (ol.discount_pct, ol.discount_text, ol.discount_by, ol.discount_approved_by) == (10, "ootas kaua", shop["cashier"], None)
    assert [(d.cash_sales_cents, d.sale_count) for d in drawers(shop)] == [(680, 1)]
    assert failed_checks(shop) == []
    with till.f.begin() as x:                                   # the till never heard the answer
        for row in x.scalars(select(SyncOutbox)):
            row.status = "pending"
    deliver(till)
    assert [len(central(shop, m)) for m in (Sale, Order, Payment)] == [1, 1, 1]


def test_a_managers_approval_on_the_till_counts_at_the_centre(shop, till, kati):
    order = start_bill(kati, till)
    till.up = False
    give(kati, till, order, 50, headers=approved(kati, till, order, 50))
    tender(kati, till, order, "card", 250, 250)
    till.up = True
    deliver(till)
    assert waiting(shop) == [] and [s.total_cents for s in central(shop, Sale)] == [250]
    [ol] = central(shop, OrderLine)
    assert (ol.discount_by, ol.discount_approved_by) == (shop["cashier"], shop["manager"])
    assert central(shop, AuthEvent, AuthEvent.event == "sync.discount_accepted") == [] and failed_checks(shop) == []


def test_a_refund_of_a_discounted_bill_gives_back_what_was_paid(shop, till, kati):
    order = start_bill(kati, till)
    give(kati, till, order, 10)
    sale = tender(kati, till, order, "cash", 450, 450)["bill"]["sale_id"]
    body = {"register_id": reg(till), "lines": [{"line_no": 1, "quantity": 1, "disposition": "none"}], "reason": "külm kohv"}
    r = kati.post(f"/api/v1/sales/{sale}/refunds", body,
                  {"Idempotency-Key": "refund-disc-1", **approve(kati, "refund", {"sale_id": sale, **body})})
    assert r.status_code == 201, r.text
    deliver(till)
    [d] = drawers(shop)
    assert waiting(shop) == [] and (d.cash_sales_cents, d.cash_refunds_cents) == (450, 225) and failed_checks(shop) == []


def test_above_the_limit_without_a_manager_it_waits_for_one(shop, till, kati):
    till_limit(till, 100)
    order = start_bill(kati, till)
    give(kati, till, order, 40, "STAFF")
    tender(kati, till, order, "cash", 300, 300)
    deliver(till)
    assert waiting(shop) == [("sale", "discount_approval")] and nothing_recorded(shop)
    assert "discount_approval" in retry(shop, "sale", 409)["message"]          # a plain retry approves nothing
    q = queue(shop)
    name = q["discounts"]["lines"][0].pop("given_by")
    assert name and q["discounts"] == {"limit_pct": 10, "proof": q["discounts"]["proof"], "lines": [
        {"line_no": 1, "name": "Kohv", "quantity": 2, "pct": 40, "discount_cents": 200, "reason_code": "STAFF", "reason_text": None}]}
    assert accept(shop, q, "2026-01-01T00:00:00Z").status_code == 409
    assert shop["w"].admin().post(f"{URL}/{q['id']}/accept-discounts", {"replaced_at": None}).status_code == 422
    assert nothing_recorded(shop)
    r = accept(shop, q)
    assert r.status_code == 200, r.text
    [s] = central(shop, Sale)
    [ol] = central(shop, OrderLine)
    [log] = central(shop, AuthEvent, AuthEvent.event == "sync.discount_accepted")
    assert (s.total_cents, ol.discount_by) == (300, shop["cashier"])
    assert ol.discount_approved_by == log.staff_id == r.json()["resolved_by"] != shop["cashier"]
    assert (json.loads(log.detail)["lines"], json.loads(log.detail)["of"]) == ([1], 1) and accept(shop, q).status_code == 409
    assert [(d.cash_sales_cents, d.sale_count) for d in drawers(shop)] == [(300, 1)] and failed_checks(shop) == []


@pytest.mark.parametrize("who", ["cashier", "stranger"])
def test_the_name_of_somebody_who_is_not_a_manager_proves_nothing(shop, till, kati, who):
    till_limit(till, 100)
    order = start_bill(kati, till)
    give(kati, till, order, 40)
    tender(kati, till, order, "cash", 300, 300)
    rewrite(till, lambda p: p["discounts"][0].update(approved_by=shop["cashier"] if who == "cashier" else "stranger"))
    deliver(till)
    assert waiting(shop) == [("sale", "discount_approval")] and nothing_recorded(shop)


def test_a_manager_the_centre_had_already_dismissed_does_not_count(shop, till, kati):
    """The till has not heard of it; the centre knows it from its own permission versions."""
    till.up = False
    shop["w"].clock.at += timedelta(minutes=10)
    r = shop["w"].admin().post(f"/api/v1/admin/staff/{shop['manager']}/deactivate")
    assert r.status_code in (200, 204), r.text
    shop["w"].clock.at += timedelta(minutes=10)
    k = till.unlock(KATI)
    order = start_bill(k, till)
    give(k, till, order, 50, headers=approved(k, till, order, 50))
    tender(k, till, order, "cash", 250, 250)
    till.up = True
    deliver(till)
    assert waiting(shop) == [("sale", "discount_approval")] and nothing_recorded(shop)


def test_a_discount_at_the_price_before_a_change_is_recorded_as_charged(shop, till, kati):
    shop["w"].clock.at += timedelta(minutes=1)
    publish(shop, 300)
    shop["w"].clock.at += timedelta(minutes=1)
    order = start_bill(kati, till)
    give(kati, till, order, 10)
    tender(kati, till, order, "card", 450, 450)                 # the till still sells at 2,50
    deliver(till)
    assert waiting(shop) == [] and failed_checks(shop) == []
    [ln] = central(shop, SaleLine)
    assert (ln.unit_price_cents, ln.discount_cents, ln.gross_cents) == (250, 50, 450)


def test_an_older_price_proves_nothing_when_the_discount_does_not_fit_it(shop, till, kati):
    """5,00 less 0,50 is the paid 4,50, but the till says it took 0,49 off."""
    shop["w"].clock.at += timedelta(minutes=1)
    publish(shop, 300)
    shop["w"].clock.at += timedelta(minutes=1)
    order = start_bill(kati, till)
    give(kati, till, order, 10)
    tender(kati, till, order, "card", 450, 450)
    rewrite(till, lambda p: p["discounts"][0].update(discount_cents=49))
    deliver(till)
    assert waiting(shop) == [("sale", "price_mismatch")] and queue(shop)["older_price"] is None and nothing_recorded(shop)


def test_a_name_nobody_had_to_check_is_not_kept_as_an_approver(shop, till, kati):
    order = start_bill(kati, till)
    give(kati, till, order, 10)
    tender(kati, till, order, "card", 450, 450)
    rewrite(till, lambda p: p["discounts"][0].update(approved_by="stranger"))
    deliver(till)
    assert waiting(shop) == [] and [x.discount_approved_by for x in central(shop, OrderLine)] == [None]


def test_an_old_price_and_an_unapproved_discount_are_accepted_together(shop, till, kati):
    """The price change is older than the offline limit, so a person decides both; the older price alone is not enough."""
    till_limit(till, 100)
    shop["w"].clock.at += timedelta(minutes=1)
    publish(shop, 300)
    with shop["w"].app.state.session_factory() as s:
        offline.set_offline_limit(s, tenant_id="t-a", hours=1, actor="office", now=shop["w"].clock())
    shop["w"].clock.at += timedelta(hours=3)
    k = till.unlock(KATI)
    order = start_bill(k, till)
    give(k, till, order, 40)
    tender(k, till, order, "card", 300, 300)
    deliver(till)
    q = queue(shop)
    assert q["older_price"]["charged_cents"] == 300 and q["older_price"]["central_cents"] == 360 and q["discounts"]
    at = q["older_price"]["replaced_at"]
    r = shop["w"].admin().post(f"{URL}/{q['id']}/accept-older-price", {"replaced_at": at})
    assert r.status_code == 409 and "discount_approval" in r.json()["message"]
    assert accept(shop, q).status_code == 409 and nothing_recorded(shop)       # the price was shown too, so it is named
    assert accept(shop, q, at).status_code == 200
    assert [(x.unit_price_cents, x.gross_cents) for x in central(shop, SaleLine)] == [(250, 300)] and failed_checks(shop) == []


def test_a_wrong_discount_hidden_by_the_same_total_is_not_taken(shop, till, kati):
    """9 % of 5,00 is 0,45. The till says 0,50 off and a total of 4,55: the total fits, the line does not."""
    order = start_bill(kati, till)
    give(kati, till, order, 9)
    tender(kati, till, order, "card", 455, 455)
    rewrite(till, lambda p: p["discounts"][0].update(discount_cents=50))
    deliver(till)
    assert waiting(shop) == [("sale", "price_mismatch")] and nothing_recorded(shop)


@pytest.mark.parametrize("change, reason", [
    (lambda p: p.pop("discounts"), "price_mismatch"),
    (lambda p: p.update(discounts=[[1, 10, "REGULAR"]]), "bill_discount"),
    (lambda p: p.update(discounts={"1": 10}), "invalid payload"),
    (lambda p: p.update(discounts=p["discounts"] * 2), "invalid payload"),
    (lambda p: p.update(lines=[["KOHV", 1], ["KOHV", 1]], discounts=p["discounts"] * 2), "invalid payload"),
    (lambda p: p["discounts"][0].update(line_no=2), "invalid payload"),
    (lambda p: p["discounts"][0].update(pct=10.0), "invalid payload"),
    (lambda p: p["discounts"][0].update(pct=0), "invalid payload"),
    (lambda p: p["discounts"][0].update(pct=101), "invalid payload"),
    (lambda p: p["discounts"][0].update(pct=9), "price_mismatch"),
    (lambda p: p["discounts"][0].update(discount_cents=-50), "invalid payload"),
    (lambda p: p["discounts"][0].update(reason="FRIEND"), "invalid payload"),
    (lambda p: p["discounts"][0].update(reason="OTHER"), "invalid payload"),
    (lambda p: p["discounts"][0].update(text="x" * 141), "invalid payload"),
    (lambda p: p["discounts"][0].update(by=None), "invalid payload"),
    (lambda p: p["discounts"][0].update(by="stranger"), "authority"),
], ids=["removed", "old-till", "not-rows", "twice", "one-line-twice", "line", "float", "zero", "over-100", "other-pct", "negative", "reason",
        "no-text", "long-text", "nobody", "stranger"])
def test_a_discount_that_does_not_add_up_waits_and_leaves_nothing(shop, till, kati, change, reason):
    order = start_bill(kati, till)
    give(kati, till, order, 10)
    tender(kati, till, order, "card", 200, 450)
    tender(kati, till, order, "cash", 250, 450)
    rewrite(till, change)
    deliver(till)
    assert waiting(shop) == [("sale", reason)] and nothing_recorded(shop)
    assert queue(shop)["discounts"] is None                     # nothing a manager could approve


def test_the_waiting_list_survives_any_discount_rows(shop, till, kati):
    """The list is read from what the till sent: whatever it holds, OFFICE must still open."""
    order = start_bill(kati, till)
    give(kati, till, order, 10)
    tender(kati, till, order, "card", 450, 450)
    rewrite(till, lambda p: (p["discounts"][0].update(pct=90, approved_by=None), p.update(lines=["KOHV"])))
    deliver(till)
    assert [x[0] for x in waiting(shop)] == ["sale"] and queue(shop)["discounts"] is None
    with shop["w"].app.state.session_factory() as s:
        assert sync.older_price(s, s.scalar(select(DeviceInbox).where(DeviceInbox.status == "quarantined"))) is None


def long_bill(shop, till, kati, pcts, text=None):
    """A card bill the till sent with one 1,00 line per given percentage. Returns what the guest paid."""
    till_limit(till, 100)
    with shop["w"].app.state.session_factory.begin() as s:
        s.add_all([Product(tenant_id="t-a", sku=f"X{i}", name=f"Kaup {i}", price_cents=100) for i in range(len(pcts))])
    order = start_bill(kati, till)
    give(kati, till, order, 40)
    tender(kati, till, order, "card", 300, 300)
    total = sum(100 - p for p in pcts)

    def change(p):
        [d] = p["discounts"]
        p["lines"] = [[f"X{i}", 1] for i in range(len(pcts))]
        p["discounts"] = [{**d, "line_no": i, "pct": x, "discount_cents": x, "text": text} for i, x in enumerate(pcts, start=1)]
        p["payments"][0]["amount_cents"] = p["expect"]["total_cents"] = total
    rewrite(till, change)
    deliver(till)
    return total


def test_an_approval_holds_only_for_the_lines_and_the_limit_that_were_shown(shop, till, kati):
    """AION #270: shown 40 % under a limit of 10; the limit drops to 0 and the unseen 5 % line needs a word too."""
    long_bill(shop, till, kati, [40, 5])
    q = queue(shop)
    assert [x["pct"] for x in q["discounts"]["lines"]] == [40]
    centre_limit(shop, 0)
    r = accept(shop, q)
    assert (r.status_code, r.json()["error"]) == (409, "discounts_changed") and nothing_recorded(shop)
    centre_limit(shop, 20)                                      # the same line, but not the limit that was shown
    assert accept(shop, q).status_code == 409 and nothing_recorded(shop)
    centre_limit(shop, 0)
    q = queue(shop)
    assert [x["pct"] for x in q["discounts"]["lines"]] == [40, 5]
    assert accept(shop, q).status_code == 200
    assert [s.total_cents for s in central(shop, Sale)] == [155] and failed_checks(shop) == []


def test_a_limit_lowered_while_the_approval_is_being_recorded_approves_nothing_unseen(shop, till, kati, monkeypatch):
    """The limit changes after the shown lines were checked and before the bill is recorded."""
    long_bill(shop, till, kati, [40, 5])
    centre_limit(shop, 10)
    q, real = queue(shop), sync.retry

    def late(s, **kw):
        s.get(PosSettings, "t-a", populate_existing=True).discount_free_pct = 0
        s.flush()
        return real(s, **kw)
    monkeypatch.setattr(sync, "retry", late)
    r = accept(shop, q)
    assert r.status_code == 409 and "discount_approval" in r.json()["message"] and nothing_recorded(shop)


def test_the_longest_bill_arrives_and_the_log_names_every_approved_line(shop, till, kati):
    total = long_bill(shop, till, kati, [11 + i % 50 for i in range(200)], "õ" * 140)
    [sent] = [x for x in till.rows(SyncOutbox) if x.entry_type == "sale"]
    assert len(sent.payload) > 50_000                           # refused as too long, it would block the till's queue for good
    assert accept(shop, queue(shop)).status_code == 200
    logs = [json.loads(x.detail) for x in central(shop, AuthEvent, AuthEvent.event == "sync.discount_accepted")]
    [s] = central(shop, Sale)
    assert sorted(no for x in logs for no in x["lines"]) == list(range(1, 201))
    assert {(x["sale"], x["of"]) for x in logs} == {(s.id, 200)} and s.total_cents == total


def test_two_people_who_are_managers_by_turns_do_not_make_one_approval(shop, till, kati):
    """AION #270: the approver was the manager only in the till's version, the giver only in the centre's."""
    till.up = False
    swap_roles(shop)
    k = till.unlock(KATI)
    order = start_bill(k, till)
    give(k, till, order, 50, headers=approved(k, till, order, 50))
    tender(k, till, order, "cash", 250, 250)
    till.up = True
    deliver(till)
    assert waiting(shop) == [("sale", "discount_approval")] and nothing_recorded(shop)


def test_cash_out_is_not_approved_by_two_managers_by_turns_either(shop, till, kati):
    d = drawers_of(till)
    till.up = False
    swap_roles(shop)
    k = till.unlock(KATI)
    out = {"drawer_id": d, "direction": "out", "amount_cents": 500, "reason_code": "OTHER", "reason_text": "vahetusraha"}
    assert move(k, d, "out", 500, approve(k, "drawer_cash_out", out)).status_code == 201
    till.up = True
    deliver(till)
    assert waiting(shop) == [("cash_move", "authority")] and [x.cash_out_cents for x in drawers(shop)] == [0]


def test_the_approver_kept_is_the_manager_who_is_proven(shop, till, kati):
    """A manager gave the discount; the other name in the entry proves nothing and is not written down."""
    m = till.unlock(MART)
    order = start_bill(m, till)
    give(m, till, order, 50)
    tender(m, till, order, "card", 250, 250)
    rewrite(till, lambda p: p["discounts"][0].update(approved_by=shop["cashier"]))
    deliver(till)
    assert waiting(shop) == []
    assert [(x.discount_by, x.discount_approved_by) for x in central(shop, OrderLine)] == [(shop["manager"], shop["manager"])]


@pytest.mark.parametrize("pct, paid", [(10, 450), (40, 300)])
def test_a_discount_on_a_bill_that_keeps_its_own_price(shop, till, kati, pct, paid):
    """F62 with F49: opened at 2,50, the price goes to 3,00 and the till hears of it before the bill is paid."""
    till_limit(till, 100)
    news = edge_catalog.Refresher(till.app.state.request_factory, till.settings, lambda: 0.0)
    order = start_bill(kati, till)
    shop["w"].clock.at += timedelta(minutes=5)
    publish(shop, 300)
    shop["w"].clock.at += timedelta(minutes=5)
    assert news.round() > 0
    till_limit(till, 100)
    give(kati, till, order, pct)
    tender(kati, till, order, "card", paid, paid)
    deliver(till)
    if pct > 10:
        assert waiting(shop) == [("sale", "discount_approval")] and queue(shop)["older_price"] is None
        assert accept(shop, queue(shop)).status_code == 200
    assert waiting(shop) == [] and failed_checks(shop) == []
    [ol] = central(shop, OrderLine)
    [ln] = central(shop, SaleLine)
    assert (ol.held_price_cents, ol.discount_pct, ln.unit_price_cents, ln.discount_cents, ln.gross_cents) == \
        (250, pct, 250, 500 - paid, paid)


@pytest.mark.parametrize("which", [0, 1])
def test_one_product_on_two_lines_keeps_the_discount_on_its_own_line(shop, till, kati, which):
    """ROADMAP_ONE 1.4 with F64: one coffee plain and two without sugar; only one of the lines has 10 % off."""
    till.up = False
    order = start_bill(kati, till, 1)
    o = kati.get(f"/api/v1/orders/{order}").json()
    [plain] = o["lines"]
    r = kati.put(f"/api/v1/orders/{order}/lines", {"version": o["version"], "lines": [
        {"line_id": plain["line_id"], "product_id": plain["product_id"], "quantity": 1},
        {"product_id": plain["product_id"], "quantity": 2, "note": "suhkruta"}]})
    assert r.status_code == 200, r.text
    o = r.json()
    lines = sorted(o["lines"], key=lambda x: x["quantity"])
    assert [(x["quantity"], x["note"]) for x in lines] == [(1, None), (2, "suhkruta")]
    r = kati.c.put(f"/api/v1/orders/{order}/lines/{plain['product_id']}/discount", json={
        "version": o["version"], "line_id": lines[which]["line_id"], "pct": 10, "reason_code": "REGULAR"}, headers=kati.h)
    assert r.status_code == 200, r.text
    off, total = [(25, 725), (50, 700)][which]
    tender(kati, till, order, "cash", total, total)
    till.up = True
    deliver(till)
    assert waiting(shop) == []
    [s] = central(shop, Sale)
    [there] = till.rows(Sale)
    assert (s.total_cents, s.vat_cents, s.cash_due_cents) == (total, there.vat_cents, total)
    want = sorted([(1, 25 if which == 0 else 0), (2, 50 if which == 1 else 0)])
    assert sorted((x.quantity, x.discount_cents) for x in central(shop, SaleLine)) == want
    assert sorted((x.quantity, x.discount_pct or 0) for x in central(shop, OrderLine)) == [(q, 10 if c else 0) for q, c in want]
    assert failed_checks(shop) == []


# ---------------------------------------------------- the company's named discounts (owner 30.12)


def both(shop, till, change):
    """The same change in OFFICE and on the till, as the till has heard it."""
    for app in (shop["w"].app, till.app):
        with app.state.session_factory.begin() as s:
            change(s)


def give_named(cl, order, discount_id, pct):
    o = cl.get(f"/api/v1/orders/{order}").json()
    r = cl.c.put(f"/api/v1/orders/{order}/discount", json={"version": o["version"], "pct": pct, "discount_id": discount_id}, headers=cl.h)
    assert r.status_code == 200, r.text


def test_a_named_discount_above_the_limit_needs_nobody_when_office_says_so(shop, till, kati):
    from axar_pos import discounts
    both(shop, till, lambda s: discounts.save(s, "t-a", now=shop["w"].clock(), name="Töötaja", pct=50, reason_code="STAFF"))
    till.up = False
    order = start_bill(kati, till)
    give_named(kati, order, 1, 50)
    tender(kati, till, order, "cash", 250, 250)
    till.up = True
    deliver(till)
    assert waiting(shop) == [] and failed_checks(shop) == []
    [ln], [ol] = central(shop, SaleLine), central(shop, OrderLine)
    assert (ln.discount_pct, ln.discount_name, ln.gross_cents) == (50, "Töötaja", 250)
    assert (ol.discount_name, ol.discount_by, ol.discount_approved_by) == ("Töötaja", shop["cashier"], None)


@pytest.mark.parametrize("what", ["asks", "gone", "limit"])
def test_office_changed_its_mind_before_the_till_heard(shop, till, kati, what):
    """The guest has paid: the sale is not lost, a manager looks at it."""
    from axar_pos import discounts
    both(shop, till, lambda s: discounts.save(s, "t-a", now=shop["w"].clock(), name="Töötaja", pct=50, reason_code="STAFF"))
    till.up = False
    order = start_bill(kati, till)
    give_named(kati, order, 1, 50)
    tender(kati, till, order, "cash", 250, 250)
    with shop["w"].app.state.session_factory.begin() as s:
        if what == "limit":
            s.scalar(select(Product).where(Product.sku == "KOHV")).discount_max_pct = 0
        else:
            discounts.save(s, "t-a", now=shop["w"].clock(), discount_id=1, name="Töötaja", pct=50, reason_code="STAFF", needs_manager=what == "asks", active=what != "gone")
    till.up = True
    deliver(till)
    assert waiting(shop) == [("sale", "discount_approval")] and nothing_recorded(shop)
    q = queue(shop)
    [row] = q["discounts"]["lines"]
    assert (row["discount_name"], row.get("takes_at_most_pct")) == ("Töötaja", 0 if what == "limit" else None)
    assert accept(shop, q).status_code == 200 and failed_checks(shop) == []
    assert [s.total_cents for s in central(shop, Sale)] == [250]


def test_an_extra_that_takes_no_discount_is_recorded_as_it_was_sold(shop, till, kati):
    from axar_pos.models import ProductExtra

    def with_milk(s):
        coffee = s.scalar(select(Product).where(Product.sku == "KOHV"))
        milk = Product(tenant_id="t-a", sku="PIIM", name="Kaerapiim", price_cents=50, tax_category=coffee.tax_category,
                       category=coffee.category, kind="extra", discount_max_pct=0)
        s.add(milk)
        s.flush()
        s.add(ProductExtra(tenant_id="t-a", extra_id=milk.id, product_id=coffee.id))
    both(shop, till, with_milk)
    till.up = False
    order = start_bill(kati, till)                                                     # 2 coffees, 5,00
    o = kati.get(f"/api/v1/orders/{order}").json()
    [ln] = o["lines"]
    with till.f() as s:
        milk = s.scalar(select(Product.id).where(Product.sku == "PIIM"))
    r = kati.c.put(f"/api/v1/orders/{order}/lines", headers=kati.h, json={"version": o["version"], "lines": [
        {"product_id": ln["product_id"], "quantity": 2, "line_id": ln["line_id"], "extras": [milk]}]})
    assert r.status_code == 200, r.text
    give(kati, till, order, 10)
    tender(kati, till, order, "cash", 550, 550)                                         # 4,50 and the milk 1,00
    till.up = True
    deliver(till)
    assert waiting(shop) == [] and failed_checks(shop) == []
    assert [(x.sku, x.discount_pct, x.gross_cents) for x in central(shop, SaleLine)] == [("KOHV", 10, 450), ("PIIM", None, 100)]
