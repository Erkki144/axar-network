"""Authenticated local synthetic device stream must not silently coerce numeric claims."""
from test_offline_authority import forge, shop, world, settings, inbox  # noqa: F401
from test_offline_device_binding import _documents
import pytest
from sqlalchemy import select
from axar_pos.db import bind_tenant
from axar_pos.models import DrawerSession


def drawer(shop):
    with shop["w"].app.state.request_factory() as session:
        bind_tenant(session, "t-a")
        row = session.scalar(select(DrawerSession).where(DrawerSession.tenant_id == "t-a",
                    DrawerSession.register_id == shop["reg"], DrawerSession.status == "open"))
        return row.cash_sales_cents, row.cash_refunds_cents, row.sale_count, row.refund_count


@pytest.mark.parametrize("change", [
    {"tendered_cents": 1000.9},
    {"tendered_cents": "1000"},
    {"lines": [["KOHV", 1.9]]},
    {"lines": [["KOHV", True]]},
    {"lines": [["KOHV", 1, 250.0]]},
    {"expect": {"total_cents": 250.0}},
    {"expect": {"total_cents": 250, "cash_due_cents": 250.0}},
])
def test_non_integer_offline_claims_quarantine_without_posting(forge, shop, change):
    status, reason = forge(change)
    assert status == "quarantined"
    assert "integer" in reason
    assert _documents(shop["w"]) == ([], [])
    assert drawer(shop) == (0, 0, 0, 0)
    [row] = inbox(shop)
    retried = shop["adm"].post(f"/api/v1/sync/quarantine/{row.id}/retry")
    assert retried.status_code == 409 and "integer" in retried.text
    assert _documents(shop["w"]) == ([], [])
    assert forge()[0] == "accepted"
    assert len(_documents(shop["w"])[0]) == 1
    assert drawer(shop) == (250, 0, 1, 0)


def test_sale_cash_mismatch_is_quarantined_without_posting(forge, shop):
    status, reason = forge({"expect": {"total_cents": 250, "cash_due_cents": 249}})
    assert status == "quarantined" and "cash_mismatch" in reason
    assert _documents(shop["w"]) == ([], [])
    assert drawer(shop) == (0, 0, 0, 0)
    assert forge({"expect": {"total_cents": 250, "cash_due_cents": 250}})[0] == "accepted"
    assert drawer(shop) == (250, 0, 1, 0)


@pytest.mark.parametrize("change", [
    {"sale_lines": [[1.0, 1]]}, {"sale_lines": [[1, True]]},
    {"expect": {"total_cents": 250.0}}, {"expect": {"total_cents": 250, "cash_paid_cents": 250.0}},
    {"expect": {"total_cents": 250, "cash_paid_cents": 249}},
])
def test_refund_numeric_or_cash_mismatch_does_not_change_original(forge, shop, change):
    assert forge()[0] == "accepted"
    base = {"register_code": "L1R1", "cashier_id": shop["cashier"],
            "approved_by": shop["manager"], "role": "manager", "reason": "test refund",
            "original_entry_id": forge.state["id"], "sale_lines": [[1, 1]],
            "expect": {"total_cents": 250, "cash_paid_cents": 250}}
    status, reason = forge(change, kind="refund", base=base)
    assert status == "quarantined" and ("integer" in reason or "cash payout" in reason)
    assert [len(x) for x in _documents(shop["w"])] == [1, 0]
    assert drawer(shop) == (250, 0, 1, 0)
    assert forge(kind="refund", base=base)[0] == "accepted"
    assert [len(x) for x in _documents(shop["w"])] == [1, 1]
    assert drawer(shop) == (250, 250, 1, 1)


def test_price_change_between_quote_and_sale_cannot_hide_behind_same_cash_rounding(forge, shop, monkeypatch):
    from axar_pos import catalog

    calls = []
    original = catalog.price_for

    def changed(*args, **kwargs):
        calls.append(True)
        return 250 if len(calls) == 1 else 251

    with monkeypatch.context() as patch:
        patch.setattr(catalog, "price_for", changed)
        status, reason = forge({"expect": {"total_cents": 250, "cash_due_cents": 250}})
    assert len(calls) >= 2
    assert status == "quarantined" and "price_mismatch" in reason
    assert _documents(shop["w"]) == ([], [])
    assert drawer(shop) == (0, 0, 0, 0)
    # Once the correct price is available a distinct valid entry is processed.
    assert catalog.price_for is original
    assert forge()[0] == "accepted"
    assert drawer(shop) == (250, 0, 1, 0)
