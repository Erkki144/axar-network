"""A rejected device claim is not proof of receipt or proof that no cash moved."""
import pytest
from test_offline_authority import till, forge, shop, world, settings, inbox, ready  # noqa: F401
from test_offline_device_binding import _documents
from test_offline_money_strict import drawer


def report(shop):
    data = shop["adm"].get("/api/v1/admin/reconciliation").json()
    return data, next(x for x in data["checks"] if x["check"] == "R13.offline_sync")


def test_dismissed_offline_cash_remains_unreconciled(till, shop):
    kati = ready(till)
    till.up = False
    assert shop["adm"].post(f"/api/v1/admin/staff/{shop['cashier']}/deactivate").status_code == 200
    assert kati.sell([("KOHV", 1)], 1000, register="L1R1").status_code == 201
    till.up = True
    till.session = shop["w"].till(shop["dev"], shop["manager"], "7351")
    till.contact()
    [row] = inbox(shop)
    assert row.status == "quarantined"
    adm = shop["adm"]
    note = {"note": "Recorded for investigation, not a cash count"}
    assert adm.post(f"/api/v1/sync/quarantine/{row.id}/dismiss", note).status_code == 200
    # The money is a device claim, not a confirmed central transaction.
    data, finding = report(shop)
    assert finding["status"] == "warning" and not data["complete"]
    [pending] = finding["pending"]
    assert pending["status"] == "dismissed"
    assert pending["claimed_cash_cents"] == 250
    assert pending["claimed_total_cents"] == 250
    [review] = adm.get("/api/v1/sync/quarantine?include_dismissed=true").json()
    assert review["id"] == row.id and review["resolution_note"] == note["note"]
    assert review["money_claim"] == {"claimed_total_cents": 250, "claimed_cash_cents": 250}
    assert adm.get("/api/v1/sync/quarantine").json() == []
    assert adm.post(f"/api/v1/sync/quarantine/{row.id}/retry").status_code == 409
    assert adm.post(f"/api/v1/sync/quarantine/{row.id}/dismiss", note).status_code == 409
    till.contact()
    assert _documents(shop["w"]) == ([], [])
    assert drawer(shop) == (0, 0, 0, 0)
    assert report(shop)[1]["pending_count"] == 1


@pytest.mark.parametrize("expect,cash,total", [
    ({"total_cents": 250}, None, 250),
    ({"total_cents": 250.0, "cash_due_cents": True}, None, None),
    ({"total_cents": 250, "cash_due_cents": 0}, 0, 250),
    ({"total_cents": 250, "cash_due_cents": 10**20}, None, 250),
    (None, None, None),
])
def test_untrusted_or_missing_money_claim_is_not_a_confirmed_zero(forge, shop, expect, cash, total):
    assert forge({"expect": expect, "lines": [["UNKNOWN", 1]]})[0] == "quarantined"
    [row] = inbox(shop)
    adm = shop["adm"]
    assert adm.post(f"/api/v1/sync/quarantine/{row.id}/dismiss", {"note": "Investigate"}).status_code == 200
    [review] = adm.get("/api/v1/sync/quarantine?include_dismissed=true").json()
    assert review["money_claim"] == {"claimed_total_cents": total, "claimed_cash_cents": cash}
    assert report(shop)[1]["status"] == "warning"
    assert _documents(shop["w"]) == ([], [])
    assert drawer(shop) == (0, 0, 0, 0)


def test_dismissed_refund_claim_does_not_cancel_accepted_sale(forge, shop):
    assert forge()[0] == "accepted"
    base = {"register_code": "L1R1", "cashier_id": shop["cashier"],
            "approved_by": shop["manager"], "role": "manager", "reason": "test refund",
            "original_entry_id": forge.state["id"], "sale_lines": [[1, 1]],
            "expect": {"total_cents": 250, "cash_paid_cents": 249}}
    assert forge(kind="refund", base=base)[0] == "quarantined"
    row = inbox(shop)[-1]
    adm = shop["adm"]
    assert adm.post(f"/api/v1/sync/quarantine/{row.id}/dismiss", {"note": "Investigate payout"}).status_code == 200
    [review] = adm.get("/api/v1/sync/quarantine?include_dismissed=true").json()
    assert review["entry_type"] == "refund"
    assert review["money_claim"] == {"claimed_total_cents": 250, "claimed_cash_cents": 249}
    assert report(shop)[1]["pending_count"] == 1
    assert drawer(shop) == (250, 0, 1, 0)


@pytest.mark.parametrize("raw", [
    "not-json", "[]", '{"expect":{"total_cents":Infinity}}',
    '{"expect":{"total_cents":1e309}}', '{"register_code":"\\ud800"}',
])
def test_unrenderable_payload_does_not_hide_unresolved_entry(raw):
    from axar_pos.models import DeviceInbox
    from axar_pos import sync
    row = DeviceInbox(payload=raw, entry_type="sale", status="dismissed")
    assert sync.review_payload(row) == {}
    assert sync.money_claim(row) == {"claimed_total_cents": None, "claimed_cash_cents": None}
    assert row.payload == raw and sync.dismissed_money(row)
