"""A sale made on a till with its own database is refunded only there. Before: the centre refunded it too, neither
knew of the other, and the customer got the cash twice (5,00 sold, 10,00 paid out) also with the network up."""

import uuid

import pytest
from sqlalchemy import select
from test_auth import open_drawer, settings, shop, world  # noqa: F401 - fixtures
from test_drawer_sync import approve, deliver, waiting
from test_edge_login import KATI
from test_edge_setup import central, make_till, refused, till  # noqa: F401 - fixtures
from test_till_bills import by_card, failed_checks, kati, reg, start_bill, tender  # noqa: F401 - fixture
from test_till_card_refund import give_back, refunds

from axar_pos.models import AuthEvent, CardRefundAttempt, DeviceInbox, Refund, Sale


@pytest.fixture
def other(shop):
    """A till next to it that works directly at the centre."""
    w = shop["w"]
    cl = w.till(w.device(shop["adm"], reg="R2", name="Teine"), None, KATI)
    cl.reg = w.ids[("t-a", "L1", "R2")]
    open_drawer(cl, cl.reg, 1_000)
    return cl


def sold(shop, till, kati, method="cash"):
    open_drawer(kati, reg(till), 1_000)
    if method == "card":
        by_card(kati, till)
    else:
        tender(kati, till, start_bill(kati, till), "cash", 500, 500)
    deliver(till)
    assert waiting(shop) == []
    return central(shop, Sale)[0]


def request(other, sale, qty=2):
    return {"register_id": other.reg, "lines": [{"line_no": 1, "quantity": qty, "disposition": "none"}], "reason": "külm kohv"}


def refund(other, sale, headers=None, key=None, **kw):
    return other.post(f"/api/v1/sales/{sale.id}/refunds", request(other, sale, **kw),
                      {"Idempotency-Key": key or f"refund-{uuid.uuid4()}", **(headers or {})})


def allow(other, sale, **kw):
    return approve(other, "refund", {"sale_id": sale.id, **request(other, sale, **kw)})


def revoke(shop, sale):
    r = shop["w"].admin().post(f"/api/v1/admin/devices/{sale.device_id}/revoke")
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("method", ["cash", "card"])
def test_the_centre_does_not_refund_a_tills_sale(shop, till, kati, other, method):
    sale = sold(shop, till, kati, method)
    assert other.get(f"/api/v1/sales/{sale.id}").json()["refund_at"] == "Kassa L1R1"
    refused(refund(other, sale), 409, "refund_at_its_till")
    r = other.post("/api/v1/auth/approvals", {"action": "refund", "pin": "7351", "request": {"sale_id": sale.id, **request(other, sale)}})
    refused(r, 409, "refund_at_its_till")                       # no manager types a PIN for nothing
    assert central(shop, Refund) == [] and central(shop, CardRefundAttempt) == []
    give_back(kati, till, 2)
    deliver(till)
    assert waiting(shop) == [] and [x[1] for x in refunds(shop)] == [500] and failed_checks(shop) == []


def test_the_till_itself_and_the_centres_own_sales_are_not_affected(shop, till, kati, other):
    sold(shop, till, kati)
    assert kati.get(f"/api/v1/sales/{till.rows(Sale)[0].id}").json()["refund_at"] is None
    assert other.sell(other.reg).status_code == 201
    [own] = central(shop, Sale, Sale.register_id == other.reg)
    assert other.get(f"/api/v1/sales/{own.id}").json()["refund_at"] is None
    assert refund(other, own, allow(other, own, qty=1), qty=1).status_code == 201


def test_a_sale_accepted_after_waiting_is_refunded_at_its_till_too(shop, till, kati, other):
    sale = sold(shop, till, kati)
    with shop["w"].app.state.session_factory.begin() as s:
        s.scalar(select(DeviceInbox).where(DeviceInbox.sale_id == sale.id)).status = "resolved"
    refused(refund(other, sale), 409, "refund_at_its_till")


def test_when_the_till_is_gone_the_centre_refunds_once(shop, till, kati, other):
    sale = sold(shop, till, kati)
    give_back(kati, till, 1)
    deliver(till)
    revoke(shop, sale)
    assert other.get(f"/api/v1/sales/{sale.id}").json()["refund_at"] is None
    refused(refund(other, sale, allow(other, sale)), 409, "over_refund")            # one of two is already back
    assert refund(other, sale, allow(other, sale, qty=1), qty=1).status_code == 201
    assert [x[1] for x in refunds(shop)] == [250, 250] and failed_checks(shop) == []
    assert central(shop, AuthEvent, AuthEvent.event == "device.revoke") != []


def test_revoking_another_device_changes_nothing(shop, till, kati, other):
    sale = sold(shop, till, kati)
    adm = shop["w"].admin()
    [dev] = [d for d in adm.get("/api/v1/admin/devices").json() if d["name"] == "Teine"]
    assert adm.post(f"/api/v1/admin/devices/{dev['id']}/revoke").status_code == 200
    from axar_pos import services
    with shop["w"].app.state.session_factory() as s:
        assert services.refund_till(s, "t-a", s.get(Sale, sale.id)) == "Kassa L1R1"


def test_a_repeated_request_still_gets_its_answer(shop, till, kati, other):
    """Refunded before this rule, the answer got lost: the same request says what happened, not that it is forbidden."""
    sale = sold(shop, till, kati)
    revoke(shop, sale)
    first = refund(other, sale, allow(other, sale), key="refund-lost-answer")
    from axar_pos.models import Device
    with shop["w"].app.state.session_factory.begin() as s:
        s.get(Device, sale.device_id).revoked_at = None
    again = refund(other, sale, key="refund-lost-answer")
    assert (first.status_code, again.status_code) == (201, 200) and again.json()["id"] == first.json()["id"]
