"""#81: the number on a refund's paper names its sale and is the same at the centre.

Before: till and centre counted refunds separately (the till's no 1 could be the centre's no 7), and a till
that had lost its database printed "Tagastus nr 1" again."""

import pytest
from sqlalchemy import inspect
from test_auth import settings, shop, world  # noqa: F401 - fixtures
from test_drawer_sync import deliver, retry
from test_edge_setup import central, lose_the_database, make_till, till  # noqa: F401 - fixtures
from test_receipt_number_kept import found, label, r5, sell, start

from axar_pos import db, journal, services, sync
from axar_pos.models import DeviceInbox, Refund, Sale


def begin(shop, till):
    kati = start(shop, till)
    till.unlock("7351")                                      # the till learns the manager's PIN
    return kati


def give_back(kati, till, sale_label, key, qty=1):
    """Refund on the till; returns (the number on the paper, the id)."""
    sale = next(x for x in till.rows(Sale) if x.receipt_label == sale_label)
    body = {"register_id": sale.register_id, "lines": [{"line_no": 1, "quantity": qty}], "reason": "klient tagastas"}
    ap = kati.post("/api/v1/auth/approvals", {"action": "refund", "pin": "7351", "request": {"sale_id": sale.id, **body}})
    assert ap.status_code == 201, ap.text
    r = kati.post(f"/api/v1/sales/{sale.id}/refunds", body,
                  {"Idempotency-Key": f"refund-{key}", "X-Approval-Id": ap.json()["approval_id"]})
    assert r.status_code == 201, r.text
    text = kati.get(f"/api/v1/refunds/{r.json()['id']}/receipt.txt").text
    number = next(x.removeprefix("Tagastus nr ") for x in text.splitlines() if x.startswith("Tagastus nr "))
    assert number == r.json()["refund_label"]
    return number, r.json()["id"]


def labels(shop):
    return sorted((x.refund_label, x.total_cents) for x in central(shop, Refund))


def test_the_paper_names_the_sale_and_the_centre_keeps_the_number(shop, till):
    kati = begin(shop, till)
    one, two = sell(kati, till, 3), sell(kati, till)
    a, _ = give_back(kati, till, two, "a001")
    b, _ = give_back(kati, till, one, "b001", 2)
    c, _ = give_back(kati, till, one, "c001")
    assert (a, b, c) == (f"{two}/T1", f"{one}/T1", f"{one}/T2")
    deliver(till)
    assert labels(shop) == [(b, 500), (c, 250), (a, 250)]
    assert found(shop, c) == [750] and found(shop, a.lower()) == [250]      # the paper finds its sale
    assert r5(shop)["status"] == "ok"
    stream = f"device:{till.settings.edge_device_id}"
    with till.f() as s:
        assert journal.verify(s, "t-a", stream)["ok"]
    with till.app.state.admin_engine.begin() as con:         # the number is part of the evidence
        con.exec_driver_sql("UPDATE refunds SET refund_label = refund_label || '9'")
    with till.f() as s:
        assert not journal.verify(s, "t-a", stream)["ok"]


def test_an_earlier_refund_that_waits_does_not_shift_the_later_one(shop, till, monkeypatch):
    kati = begin(shop, till)
    one = sell(kati, till, 3)
    first, _ = give_back(kati, till, one, "a001")
    second, _ = give_back(kati, till, one, "b001")
    read = sync._printed_refund

    def refuse_the_first(payload):
        if payload["expect"]["refund_label"] == first:
            raise sync._Quarantine("a person must look at it")
        return read(payload)
    monkeypatch.setattr(sync, "_printed_refund", refuse_the_first)
    deliver(till)
    assert labels(shop) == [(second, 250)] == [(f"{one}/T2", 250)]
    monkeypatch.undo()
    assert retry(shop, "refund")["status"] == "resolved"
    assert labels(shop) == [(first, 250), (second, 250)]


def test_a_new_number_goes_past_a_higher_one_that_was_kept(shop, till, monkeypatch):
    kati = begin(shop, till)
    one = sell(kati, till, 3)
    monkeypatch.setattr(services, "_next_refund_label", lambda s, t, sale: f"{sale.receipt_label}/T7")
    give_back(kati, till, one, "a001")
    monkeypatch.undo()
    deliver(till)
    with shop["w"].app.state.session_factory() as s:
        sale = s.query(Sale).filter_by(receipt_label=one).one()
        assert services._next_refund_label(s, "t-a", sale) == f"{one}/T8"


def test_the_number_does_not_start_again_after_a_lost_database(shop, till):
    kati = begin(shop, till)
    first, _ = give_back(kati, till, sell(kati, till), "a001")
    deliver(till)
    lose_the_database(till)
    kati = begin(shop, till)
    again, _ = give_back(kati, till, sell(kati, till), "b001")
    deliver(till)
    assert (first, again) == (f"{label(shop, 1)}/T1", f"{label(shop, 2)}/T1")
    assert labels(shop) == [(first, 250), (again, 250)]


def test_one_number_twice_is_recorded_and_named(shop, till, monkeypatch):
    kati = begin(shop, till)
    one = sell(kati, till, 2)
    monkeypatch.setattr(services, "_next_refund_label", lambda s, t, sale: f"{sale.receipt_label}/T1")
    give_back(kati, till, one, "a001")
    give_back(kati, till, one, "b001")
    deliver(till)
    assert labels(shop) == [(f"{one}/T1", 250)] * 2
    out = r5(shop)
    assert (out["status"], out["pending"][0]["refund_label"], out["pending"][0]["count"]) == ("warning", f"{one}/T1", 2)


@pytest.mark.parametrize("text", ["", 5, True, "K1-000001", "K1-000001/T0", "K1-000001/T01", "K1-000001/T10000",
                                  "K1-000001/T1\n", "K1-000001/t1", "K1-1/T1", "K1-000001/T１", "x" * 41])
def test_a_false_number_is_refused(text):
    with pytest.raises(sync._Quarantine, match="invalid payload"):
        sync._printed_refund({"expect": {"refund_label": text}})


def test_a_false_number_waits_for_a_person(shop, till, monkeypatch):
    kati = begin(shop, till)
    one = sell(kati, till)
    monkeypatch.setattr(services, "_next_refund_label", lambda s, t, sale: "K1-000001/T0")
    give_back(kati, till, one, "a001")
    deliver(till)
    assert central(shop, Refund) == [] and central(shop, DeviceInbox)[-1].status == "quarantined"


def test_a_till_without_the_number_is_still_understood():
    assert sync._printed_refund({"expect": {}}) is None and sync._printed_refund({}) is None
    assert sync._printed_refund({"expect": {"refund_label": "K1-000001/T9999"}}) == "K1-000001/T9999"


@pytest.mark.parametrize("text,sale", [("K1-000001/T2", "K1-000001"), (" k1-000001/t12 ", "k1-000001"),
                                       ("K1-000001", "K1-000001"), ("12", "12"), ("AB/T1X", "AB/T1X"), ("", "")])
def test_what_a_number_looks_up(text, sale):
    assert services.sale_number(text) == sale


def test_an_older_database_gets_the_column(shop, till):
    eng = till.app.state.admin_engine
    if eng.dialect.name != "sqlite":
        pytest.skip("PostgreSQL uses the migration")
    with eng.begin() as c:
        c.exec_driver_sql("ALTER TABLE refunds DROP COLUMN refund_label")
    db.migrate(eng)
    db.migrate(eng)
    assert "refund_label" in {c["name"] for c in inspect(eng).get_columns("refunds")}
