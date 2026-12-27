"""F147 (PRIME 27.12): a log row was cut at 300 characters, in the middle of its JSON. What was before the
change is often written nowhere else, so the row has to be whole and readable."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from axar_pos import auth
from axar_pos.db import bind_tenant
from axar_pos.models import AuthEvent
from test_auth import settings, shop, world  # noqa: F401  (fixtures)

NOW = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
LONG = 'Õ"' * 100                                                  # 200 characters, as long as a name may be


def rows(app, event):
    with app.state.session_factory() as s:
        return list(s.scalars(select(AuthEvent.detail).where(AuthEvent.event == event).order_by(AuthEvent.id)))


def test_both_names_of_a_renamed_item_stay_in_the_log(shop, world):  # noqa: F811
    adm = shop["adm"]
    r = adm.post("/api/v1/inventory/suppliers", {"code": "PIKK", "name": LONG})
    assert r.status_code == 201, r.text
    after = LONG[:-1] + "X"
    r2 = adm.put(f"/api/v1/inventory/suppliers/{r.json()['id']}", {"code": "PIKK", "name": after,
                                                                   "was": {"code": "PIKK", "name": LONG}})
    assert r2.status_code == 200, r2.text
    said = rows(world.app, "stock.supplier_changed")
    assert len(said) == 1
    text = json.dumps(json.loads(said[0]), ensure_ascii=False)
    assert json.dumps(LONG, ensure_ascii=False)[1:-1] in text and json.dumps(after, ensure_ascii=False)[1:-1] in text


@pytest.mark.parametrize("detail", [
    {"seq": 7, "refund": "r-1", "lines": [[i, 1, "restock"] for i in range(200)]},
    {"document": "d", "note": "\u00f5\"\\" * 80, "was": None},
])
def test_a_long_row_is_kept_word_for_word(shop, world, detail):  # noqa: F811
    with world.app.state.session_factory() as s:
        bind_tenant(s, "t-a")
        auth.audit(s, NOW, "test.long", "ok", tenant_id="t-a", detail=json.dumps(detail))
        s.commit()
    assert json.loads(rows(world.app, "test.long")[-1]) == detail


def test_a_row_past_the_ceiling_still_reads_and_says_what_was_left_out(shop, world):  # noqa: F811
    d = {"seq": 7, "refund": "r-1", "cents": 1250, "lines": [[i, 1, "restock"] for i in range(5000)]}
    kept = json.loads(auth.whole_detail(json.dumps(d)))
    assert (kept["seq"], kept["refund"], kept["cents"], kept["left_out"]) == (7, "r-1", 1250, ["lines"]) and "lines" not in kept
    assert len(auth.whole_detail("x" * 50_000)) == auth.MAX_DETAIL       # plain words: from the start


def test_a_stranger_cannot_fill_the_log(world):  # noqa: F811
    """Before the sign-in there is no company; what is written then stays short."""
    with world.app.state.session_factory() as s:
        auth.audit(s, NOW, "test.stranger", "fail", detail="x" * 5000)
        s.flush()
        assert len(s.scalar(select(AuthEvent.detail).where(AuthEvent.event == "test.stranger")) or "x" * 300) == 300
        s.rollback()
