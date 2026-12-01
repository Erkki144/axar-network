"""First-run setup through the browser API: a fresh installation creates its
company, first outlet, warehouse, tills and owner without any command line.
Only with the one-time setup code, only while no company exists, and never
again afterwards."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_auth import TEST_KEY

from axar_pos import auth
from axar_pos.api import create_app
from axar_pos.config import Settings
from axar_pos.models import Location, Register, Staff, Tenant, Warehouse

CODE = "SETUP-1234"
BODY = {"setup_code": CODE, "company_name": "Mari Kohvik OÜ", "location_name": "Kesklinna kohvik",
        "register_names": ["Kassa 1", "Kassa 2"], "owner_name": "Mari Maasikas", "login": "mari",
        "password": "mari-password-123"}


@pytest.fixture
def fresh(clock, database_urls):
    app_url, admin_url = database_urls
    app = create_app(Settings(database_url=app_url, admin_database_url=admin_url, demo_identity=False,
                              secret_key=TEST_KEY, setup_code=CODE, clock=clock))
    with TestClient(app) as c:
        yield app, c
    app.state.engine.dispose()
    app.state.admin_engine.dispose()


def test_fresh_installation_is_set_up_from_the_browser_and_the_owner_can_sign_in(fresh, clock):
    app, c = fresh
    assert c.get("/api/v1/setup").json() == {"needed": True, "available": True}
    r = c.get("/", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/setup/"
    assert c.get("/setup/").status_code == 200
    r = c.post("/api/v1/setup", json=BODY)
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["tenant_id"] == "mari-kohvik-ou" and out["company_name"] == "Mari Kohvik OÜ"
    assert out["otpauth_uri"].startswith("otpauth://totp/") and out["totp_secret"] in out["otpauth_uri"]
    with app.state.session_factory() as s:
        assert s.scalar(select(func.count()).select_from(Tenant)) == 1
        loc = s.scalar(select(Location))
        assert loc.name == "Kesklinna kohvik"
        assert [r.name for r in s.scalars(select(Register).order_by(Register.code))] == ["Kassa 1", "Kassa 2"]
        assert s.scalar(select(Warehouse)).is_default
        owner = s.scalar(select(Staff))
        assert owner.login == "mari" and {r.role for r in owner.roles} == {"owner"}
        assert "mari-password-123" not in (owner.password_hash or "")
    # The owner signs in to the office with the authenticator code.
    clock.at += timedelta(seconds=31)
    totp = auth.totp_at(out["totp_secret"], int(clock.at.timestamp()) // 30)
    r = c.post("/api/v1/auth/login", json={"tenant_id": out["tenant_id"], "login": "mari",
                                           "password": BODY["password"], "totp": totp})
    assert r.status_code == 200, r.text
    regs = c.get("/api/v1/admin/registers", headers={"Authorization": f"Bearer {r.json()['token']}"}).json()
    assert [x["name"] for x in regs] == ["Kassa 1", "Kassa 2"]
    # Closed for good.
    assert c.get("/api/v1/setup").json()["needed"] is False
    again = c.post("/api/v1/setup", json={**BODY, "company_name": "Võõras OÜ"})
    assert again.status_code == 409 and again.json()["error"] == "setup_closed"
    assert c.get("/", follow_redirects=False).headers["location"] == "/one/"


@pytest.mark.parametrize("change,status,error", [
    ({"setup_code": "WRONG-0000"}, 401, "setup_code_invalid"),
    ({"password": "short-pw-1"}, 422, None),
    ({"login": "Mari Maasikas"}, 422, None),
    ({"register_names": []}, 422, None),
    ({"tenant_id": "x"}, 422, None),
])
def test_bad_setup_changes_nothing(fresh, change, status, error):
    app, c = fresh
    r = c.post("/api/v1/setup", json={**BODY, **change})
    assert r.status_code == status, r.text
    if error:
        assert r.json()["error"] == error
    with app.state.session_factory() as s:
        assert s.scalar(select(func.count()).select_from(Tenant)) == 0
    assert c.get("/api/v1/setup").json()["needed"] is True


def test_two_parallel_setups_create_exactly_one_company(fresh):
    app, c = fresh

    def go(name):
        return c.post("/api/v1/setup", json={**BODY, "company_name": name}).status_code

    with ThreadPoolExecutor(2) as pool:
        codes = sorted(pool.map(go, ["Esimene OÜ", "Teine OÜ"]))
    assert codes == [201, 409], codes
    with app.state.session_factory() as s:
        assert s.scalar(select(func.count()).select_from(Tenant)) == 1


def test_an_installation_with_a_company_never_offers_setup(clock, database_urls):
    app_url, admin_url = database_urls
    first = create_app(Settings(database_url=app_url, admin_database_url=admin_url, secret_key=TEST_KEY,
                                setup_code=CODE, clock=clock))
    with TestClient(first) as c:
        assert c.post("/api/v1/setup", json=BODY).status_code == 201
    first.state.engine.dispose(); first.state.admin_engine.dispose()
    # Restart: a company exists, so no code is generated and setup stays closed.
    again = create_app(Settings(database_url=app_url, admin_database_url=admin_url, secret_key=TEST_KEY,
                                setup_code=CODE, clock=clock))
    with TestClient(again) as c:
        assert c.get("/api/v1/setup").json()["needed"] is False
        assert c.post("/api/v1/setup", json=BODY).status_code == 409
    again.state.engine.dispose(); again.state.admin_engine.dispose()


def test_demo_identity_has_no_setup(client):
    assert client.get("/api/v1/setup").json() == {"needed": False, "available": False}
    assert client.post("/api/v1/setup", json=BODY).status_code == 409


def test_setup_code_file_for_local_installs_is_removed_after_setup(clock, database_urls, tmp_path):
    app_url, admin_url = database_urls
    f = tmp_path / "setup-code.txt"
    app = create_app(Settings(database_url=app_url, admin_database_url=admin_url, secret_key=TEST_KEY,
                              setup_code_file=str(f), clock=clock))
    with TestClient(app) as c:
        code = f.read_text(encoding="utf-8").strip()
        assert len(code) == 8
        assert c.post("/api/v1/setup", json={**BODY, "setup_code": code}).status_code == 201
        assert not f.exists()
    app.state.engine.dispose(); app.state.admin_engine.dispose()
