"""Every screen shows the time of the business (``AXAR_POS_TIMEZONE``), whatever the computer in front of it is set to."""
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from axar_pos.api import create_app
from axar_pos.config import Settings
from axar_pos.models import StockMovement, Warehouse
from test_inventory import deliver, inv  # noqa: F401

STATIC = Path(__file__).resolve().parents[1] / "axar_pos" / "static"


@pytest.fixture(scope="module")
def js(tmp_path_factory):
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    root = tmp_path_factory.mktemp("js")
    shutil.copytree(STATIC, root / "static")
    shutil.copytree(STATIC / "shared", root / "static" / "ui-shared")            # as the server mounts it

    def run(code, computer="America/New_York"):
        f = root / "static" / "t.mjs"
        f.write_text("import * as d from './ui-shared/dates.mjs';\nimport * as kit from './office/office-people-kit.mjs';\n" + code)
        r = subprocess.run(["node", str(f)], capture_output=True, text=True, timeout=30, env={**os.environ, "TZ": computer})
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout)
    return run


SAY = "const say = (x) => { try { return x(); } catch (e) { return 'refused'; } };\n"


def test_the_server_says_its_zone_to_every_app(tmp_path):
    for zone in ("Europe/Tallinn", "Asia/Tokyo"):
        app = create_app(Settings(database_url=f"sqlite:///{tmp_path / 'z.db'}", demo_identity=True, business_timezone=zone))
        with TestClient(app) as c:
            assert c.get("/api/v1/auth/config").json()["timezone"] == zone


def test_midnight_and_another_zone(js):
    """22:30 in London time is already tomorrow in Estonia and in Tokyo, and still the same day in New York."""
    out = js("""const at = '2026-01-31T22:30:00Z'; const all = {};
      for (const z of ['Europe/Tallinn', 'Asia/Tokyo', 'America/New_York', 'Asia/Kathmandu']) {
        d.setZone(z); all[z] = [d.when(at), d.today(new Date(at)), kit.instant('2026-02-01T09:00'), d.typedMoment('2026-02-01T09:00')]; }
      d.setZone(undefined); all.kept = d.when(at); console.log(JSON.stringify(all));""")
    assert out == {
        "Europe/Tallinn": ["01.02.2026 00:30", "2026-02-01", "2026-02-01T07:00:00.000Z", "2026-02-01T07:00:00.000Z"],
        "Asia/Tokyo": ["01.02.2026 07:30", "2026-02-01", "2026-02-01T00:00:00.000Z", "2026-02-01T00:00:00.000Z"],
        "America/New_York": ["31.01.2026 17:30", "2026-01-31", "2026-02-01T14:00:00.000Z", "2026-02-01T14:00:00.000Z"],
        "Asia/Kathmandu": ["01.02.2026 04:15", "2026-02-01", "2026-02-01T03:15:00.000Z", "2026-02-01T03:15:00.000Z"],
        "kept": "01.02.2026 04:15"}


def test_the_hour_that_is_missing_or_comes_twice_is_never_guessed(js):
    out = js(SAY + """const all = {};
      for (const [z, missing, twice] of [['Europe/Tallinn', '2026-03-29T03:30', '2026-10-25T03:30'], ['America/New_York', '2026-03-08T02:30', '2026-11-01T01:30']]) {
        d.setZone(z); all[z] = [say(() => kit.instant(missing)), say(() => kit.instant(twice)), say(() => d.typedMoment(missing)), say(() => d.typedMoment(twice))]; }
      d.setZone('Europe/Tallinn'); all.night = (Date.parse(kit.instant('2026-10-25T06:00')) - Date.parse(kit.instant('2026-10-24T22:00'))) / 3600000;
      all.bad = say(() => d.setZone('Mars/Olympus')); all.after = d.clock('2026-01-01T10:00:00Z'); console.log(JSON.stringify(all));""")
    assert out == {"Europe/Tallinn": ["refused"] * 4, "America/New_York": ["refused"] * 4,
                   "night": 9, "bad": "refused", "after": "12:00"}                # the night the clocks go back is an hour longer


def test_nobody_writes_a_zone_into_the_code_again():
    home = {"config.py", "dates.mjs"}
    wrong = [f"{f.name}:{n}" for ext in ("*.py", "*.mjs", "*.html") for f in STATIC.parent.rglob(ext) if f.name not in home and "migrations" not in f.parts
             for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1) if re.search(r"""['"]Europe/[A-Z]""", line)]
    assert wrong == []


def test_goods_moved_after_midnight_belong_to_the_new_day_like_every_other_movement(inv, app, clock):  # noqa: F811
    """00:30 in Tallinn is still yesterday in UTC. The write-off was right, the transfer beside it was a day behind."""
    deliver(inv)
    clock.at = datetime(2026, 3, 10, 22, 30, tzinfo=timezone.utc)
    with app.state.session_factory() as s:
        home = s.get(Warehouse, inv["wh"])
        s.add(Warehouse(tenant_id="t-a", location_id=home.location_id, code="KELDER", name="Kelder"))
        s.commit()
        other = s.scalar(select(Warehouse.id).where(Warehouse.code == "KELDER"))
    r = inv["m"].post("/api/v1/inventory/transfers", {"from_warehouse_id": inv["wh"], "to_warehouse_id": other,
                      "lines": [{"item_id": inv["potato"], "qty_micro": 1_000_000}]}, headers={"Idempotency-Key": "night-move"})
    assert r.status_code in (200, 201), r.text
    r = inv["m"].post("/api/v1/inventory/write-offs", {"warehouse_id": inv["wh"], "reason": "spoiled",
                      "lines": [{"item_id": inv["potato"], "qty_micro": 1_000_000}]}, headers={"Idempotency-Key": "night-waste"})
    assert r.status_code in (200, 201), r.text
    with app.state.session_factory() as s:
        days = {m.kind: m.business_date.isoformat() for m in s.scalars(select(StockMovement)) if m.kind != "receipt"}
    assert set(days.values()) == {"2026-03-11"} and {"transfer_in", "transfer_out"} < set(days), days


def test_the_rate_shown_before_approving_is_the_one_the_till_will_use(a, clock):
    """24 % from 1 July 2025: a price that starts half an hour after midnight is sold with the new rate."""
    clock.at = datetime(2025, 6, 30, 21, 30, tzinfo=timezone.utc)
    m = a.as_role("manager")
    kohv = next(p["id"] for p in m.get("/api/v1/products").json() if p["sku"] == "KOHV")
    v = m.post("/api/v1/pricing/prices", {"product_id": kohv, "price_cents": 260}).json()
    seen = m.get(f"/api/v1/pricing/prices/{v['id']}/preview").json()
    assert seen["vat_rate_bp"] == 2400
