"""Offline sync #81/O2a: real centre auth, immutable device/register binding.

Synthetic wire entries model an untrusted edge. This does not claim signed
offline staff snapshots or authentic edge PIN events (O2b).
"""
import hashlib
import json

from sqlalchemy import select
from test_auth import open_drawer, settings, shop, world  # noqa: F401 - fixtures

from axar_pos import journal
from axar_pos.models import DeviceInbox, Refund, Sale


def _digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _wire(device, clock, payload, *, seq=1, prev=journal.GENESIS, kind="sale"):
    body = {"id": journal.ulid(), "stream": f"device:{device}", "seq": seq, "type": kind,
            "entity": journal.ulid(), "summary": "1" * 64, "at": clock().isoformat()}
    wire = {**body, "prev_hash": prev, "hash": _digest(prev + _canonical(body))}
    data = _canonical(payload)
    return {"entry": wire, "payload": data, "payload_hash": _digest(data)}


def _push(client, device, *items):
    r = client.post("/api/v1/sync/push", {"device_id": device, "entries": list(items)})
    assert r.status_code == 200, r.text
    return r.json()


def _sale_payload(shop, register_code):
    return {"register_code": register_code, "cashier_id": shop["cashier"], "lines": [["KOHV", 1]],
            "tendered_cents": 1000, "expect": {"total_cents": 250}}


def _device_id(client):
    return client.get("/api/v1/auth/me").json()["device_id"]


def _documents(w):
    with w.app.state.session_factory() as s:
        from axar_pos.db import bind_tenant
        bind_tenant(s, "t-a")
        return (list(s.scalars(select(Sale).where(Sale.tenant_id == "t-a"))),
                list(s.scalars(select(Refund).where(Refund.tenant_id == "t-a"))))


def test_real_pin_device_cannot_sync_sale_to_another_register_or_retry_it(shop):
    w, till, adm = shop["w"], shop["till"], shop["adm"]
    d1 = _device_id(till)
    # Both registers have open drawers, and this cashier is granted both.
    # Register binding, not a closed drawer or a missing grant, must stop it.
    other_token = w.device(adm, reg="R2", name="Kassa 2")
    other = w.till(other_token, shop["cashier"], "4829")
    open_drawer(till, shop["reg"])
    open_drawer(other, w.ids[("t-a", "L1", "R2")])
    bad = _wire(d1, w.clock, _sale_payload(shop, "L1R2"))
    out = _push(till, d1, bad)
    assert out["acked_through"] == 1
    assert out["results"][0]["status"] == "quarantined"
    assert out["results"][0]["reason"].startswith("device_binding:")
    assert _documents(w) == ([], [])

    # A legitimate entry in the same stream still moves forward exactly once.
    good = _wire(d1, w.clock, _sale_payload(shop, "L1R1"), seq=2, prev=bad["entry"]["hash"])
    assert _push(till, d1, good)["results"][0]["status"] == "accepted"
    assert _push(till, d1, good)["results"][0]["status"] == "duplicate"
    sales, refunds = _documents(w)
    assert len(sales) == 1 and sales[0].register_id == shop["reg"] and sales[0].total_cents == 250
    assert refunds == []
    q = adm.get("/api/v1/sync/quarantine").json()
    assert len(q) == 1
    retry = adm.post(f"/api/v1/sync/quarantine/{q[0]['id']}/retry")
    assert retry.status_code == 409 and "device_binding" in retry.text
    assert len(_documents(w)[0]) == 1


def test_refund_cannot_reference_another_device_sale_even_on_the_same_register(shop):
    w, till, adm = shop["w"], shop["till"], shop["adm"]
    d1 = _device_id(till)
    open_drawer(till, shop["reg"])
    sale = _wire(d1, w.clock, _sale_payload(shop, "L1R1"))
    assert _push(till, d1, sale)["results"][0]["status"] == "accepted"

    token = w.device(adm, name="Teine seade samas kassas")
    manager = w.till(token, shop["manager"], "7351")
    d2 = _device_id(manager)
    assert d1 != d2
    refund_payload = {"register_code": "L1R1", "cashier_id": shop["manager"], "role": "manager",
                      "reason": "test tagastus", "original_entry_id": sale["entry"]["id"],
                      "sale_lines": [[1, 1]], "expect": {"total_cents": 250}}
    forged = _wire(d2, w.clock, refund_payload, kind="refund")
    out = _push(manager, d2, forged)
    assert out["results"][0]["status"] == "quarantined"
    assert out["results"][0]["reason"].startswith("device_binding:")
    assert _documents(w)[1] == []

    # The original device, with a real manager PIN session, can still sync its own refund.
    original_manager = w.till(shop["dev"], shop["manager"], "7351")
    real = _wire(d1, w.clock, refund_payload, kind="refund", seq=2, prev=sale["entry"]["hash"])
    assert _push(original_manager, d1, real)["results"][0]["status"] == "accepted"
    assert _push(original_manager, d1, real)["results"][0]["status"] == "duplicate"
    sales, refunds = _documents(w)
    assert len(sales) == len(refunds) == 1 and refunds[0].total_cents == 250


def test_altered_payload_cannot_be_acknowledged_as_an_identical_duplicate(shop):
    w, till = shop["w"], shop["till"]
    dev = _device_id(till)
    open_drawer(till, shop["reg"])
    wire = _wire(dev, w.clock, _sale_payload(shop, "L1R1"))
    assert _push(till, dev, wire)["results"][0]["status"] == "accepted"
    changed = json.loads(wire["payload"])
    changed["cashier_id"] = "another-staff"
    changed_payload = _canonical(changed)
    altered = {**wire, "payload": changed_payload, "payload_hash": _digest(changed_payload)}
    assert _push(till, dev, altered)["results"][0]["status"] == "conflict"
    assert _push(till, dev, wire)["results"][0]["status"] == "duplicate"
    assert len(_documents(w)[0]) == 1
    with w.app.state.session_factory() as s:
        from axar_pos.db import bind_tenant
        bind_tenant(s, "t-a")
        row = s.scalar(select(DeviceInbox).where(DeviceInbox.tenant_id == "t-a"))
        assert row.payload == wire["payload"] and row.payload_hash == wire["payload_hash"]


def test_quarantine_retry_cannot_post_from_a_revoked_device(shop):
    w, till, adm = shop["w"], shop["till"], shop["adm"]
    d1 = _device_id(till)
    # First quarantine is legitimate: the central drawer is not yet open.
    entry = _wire(d1, w.clock, _sale_payload(shop, "L1R1"))
    outcome = _push(till, d1, entry)["results"][0]
    assert outcome["status"] == "quarantined" and "no_open_drawer" in outcome["reason"]
    q = adm.get("/api/v1/sync/quarantine").json()[0]
    # The device is revoked while the entry waits. Opening a drawer through a
    # replacement till must not permit retry to bypass the device check.
    revoked = adm.post(f"/api/v1/admin/devices/{d1}/revoke")
    assert revoked.status_code == 200
    replacement = w.device(adm, name="Asenduskassa")
    new_till = w.till(replacement, shop["cashier"], "4829")
    open_drawer(new_till, shop["reg"])
    retry = adm.post(f"/api/v1/sync/quarantine/{q['id']}/retry")
    assert retry.status_code == 409 and "device_binding" in retry.text
    assert _documents(w) == ([], [])
    assert till.post("/api/v1/sync/push", {"device_id": d1, "entries": [entry]}).status_code in (401, 403)
