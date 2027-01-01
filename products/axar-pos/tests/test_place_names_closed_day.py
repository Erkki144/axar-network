"""F144: new names do not change old papers, and a closed day (Z) still proves its money after them."""

import json
from datetime import timedelta

import pytest
from sqlalchemy import select
from test_day_closing import DAY, close, location_id, r15

from axar_pos import closing, place_names
from axar_pos.models import AuthEvent, DayClosure, Register


def rename(adm, clock, loc=None, reg=None):
    """(id, new name) of a place, of a till, or of both."""
    clock.at += timedelta(minutes=1)
    for what, new in (("locations", loc), ("registers", reg)):
        if new:
            r = adm.put(f"/api/v1/admin/{what}/{new[0]}", {"name": new[1]})
            assert r.status_code == 200, r.text
    clock.at += timedelta(minutes=1)


def test_a_log_row_cut_at_300_characters_still_gives_the_old_name(app, a):
    """Rows older than F147 end in the middle of their JSON; the old name stands before the cut."""
    with app.state.session_factory() as s:
        reg = s.scalar(select(Register).where(Register.tenant_id == "t-a").order_by(Register.id))
        was, at = 'Vana "kassa" õues ' + "x" * 80, app.state.settings.clock()
        for event, key, row, before in (
                ("register.changed", "register_id", reg, {"id": reg.id, "code": "K" * 16, "name": was, "active": True}),
                ("location.changed", "location_id", reg.location, was)):
            text = json.dumps({key: row.id, "before": before, "after": before, "pad": "x" * 300}, ensure_ascii=False)[:300]
            with pytest.raises(ValueError):
                json.loads(text)
            s.add(AuthEvent(tenant_id="t-a", at=at, event=event, outcome="ok", detail=text))
            s.flush()
            assert place_names.name_at(s, row, at - timedelta(minutes=1)) == was
            assert place_names.name_at(s, row, at + timedelta(minutes=1)) == row.name


def test_another_company_and_another_place_do_not_lend_their_names(app, a, b, clock):
    ra, rb = (next(r for r in x.get("/api/v1/registers").json() if r["code"] == "R1") for x in (a, b))
    a.open_drawer(5000)
    url = f"/api/v1/sales/{a.sell([('KOHV', 1)], 250).json()['id']}/receipt.txt"
    before = a.get(url).text
    rename(b.as_role("owner"), clock, (rb["location"]["id"], "Võõras koht"), (rb["id"], "Võõras kassa"))
    other = next(r for r in a.get("/api/v1/registers").json() if r["code"] == "R2")
    rename(a.as_role("owner"), clock, reg=(other["id"], "Teine kassa"))
    assert a.get(url).text == before


def test_a_closed_day_stays_proven_after_new_names(a, app, clock):
    loc = location_id(a)
    d = a.open_drawer(5000)
    a.sell([("KOHV", 1)], 250)
    close(a, d["id"], 5250)
    m = a.as_role("owner")
    z = m.post("/api/v1/admin/day-closures", {"location_id": loc, "business_date": DAY})
    assert z.status_code == 201, z.text
    assert r15(app)[0]["status"] == "ok"
    reg = next(r["id"] for r in a.get("/api/v1/registers").json() if r["code"] == "R1")
    rename(m, clock, (loc, "Uus koht"), (reg, "Uus kassa"))
    assert r15(app)[0]["status"] == "ok"
    with app.state.session_factory() as s:
        c = s.scalar(select(DayClosure))
        assert json.loads(c.report_json) == z.json()["report"]                 # the signed report is not rewritten


@pytest.mark.parametrize("table, change", [("sales", "total_cents = total_cents + 1"),
                                           ("drawer_sessions", "counted_cents = counted_cents + 1")])
def test_new_names_do_not_hide_changed_money(a, app, clock, table, change):
    """The names come from the signed report, every figure from the documents: a cent still shows."""
    test_a_closed_day_stays_proven_after_new_names(a, app, clock)
    with app.state.admin_engine.begin() as c:
        if c.dialect.name == "sqlite":
            for (name,) in c.exec_driver_sql(
                    f"SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='{table}'").all():
                c.exec_driver_sql(f'DROP TRIGGER "{name}"')
        c.exec_driver_sql(f"UPDATE {table} SET {change}")
    found = r15(app)[0]
    assert found["status"] != "ok" and "documents changed" in json.dumps(found, ensure_ascii=False)


def test_a_changed_name_in_the_signed_report_is_still_found(a, app, clock):
    test_a_closed_day_stays_proven_after_new_names(a, app, clock)
    with app.state.session_factory() as s:
        c = s.scalar(select(DayClosure))
        s.expunge(c)
        c.report_json = c.report_json.replace("Kassa 1", "Kassa 9")
        assert closing.recompute(s, "t-a", c)[0] != c.report_hash
