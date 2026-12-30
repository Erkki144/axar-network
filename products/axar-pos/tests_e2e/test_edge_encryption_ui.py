"""F204: a real till with an encrypted disk, by hand from the OFFICE code to the sale at the centre and over a restart.
The person at the till notices nothing; whoever takes the disk reads nothing."""

from __future__ import annotations

from playwright.sync_api import expect
from sqlalchemy import func, select

from axar_pos import db, local_key
from axar_pos.models import DeviceInbox, Sale
from conftest import Server
from test_cashier_ui import add, open_drawer, pay
from test_edge_login_ui import rows, until
from test_edge_setup_ui import enter
from test_server_auth import auth_server, login  # noqa: F401 - fixture


def test_a_till_with_an_encrypted_disk_sells_and_starts_again(browser, auth_server, tmp_path):  # noqa: F811
    folder, key_file = tmp_path / "till", tmp_path / "till.key"
    folder.mkdir()
    local_key.create(key_file)
    srv = Server(folder, {"AXAR_POS_DEMO_IDENTITY": None, "AXAR_POS_SEED_DEMO": None, "AXAR_POS_SECRET_KEY": None,
                          "AXAR_POS_CENTRAL_URL": auth_server.base, "AXAR_POS_EDGE_STATE": str(folder / "till.json"),
                          local_key.ENV: str(key_file)})
    ctx = browser.new_context(viewport={"width": 1024, "height": 768})
    page, errors = ctx.new_page(), []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        page.goto(f"{srv.base}/one/")
        enter(page, auth_server.enroll_code())
        login(page, "Kati", "4829")
        open_drawer(page)
        add(page, "Kohv")
        pay(page, "5,00")
        expect(page.locator("#change-due")).to_have_text("Tagasi 2,50 €")
        until(lambda: len(rows(auth_server, DeviceInbox)) == 2)              # the shift, then the sale
        assert rows(auth_server, DeviceInbox)[1].status == "accepted"
        srv.stop()
        disk = b"".join(p.read_bytes() for p in folder.iterdir() if p.is_file() and p.suffix in (".db", ".json"))
        assert len(disk) > 100_000
        assert not [w for w in (b"Kohv", b"Kati", b"argon2id", b"CREATE TABLE", b"device_token") if w in disk]
        srv.start()
        page.goto(f"{srv.base}/one/")
        expect(page.locator("#cashier-name, #auth-title").first).to_be_visible()
        engine = db.make_engine(srv.env["AXAR_POS_DATABASE_URL"], local_key=local_key.read(str(key_file)))
        with engine.connect() as c:
            assert c.scalar(select(func.count()).select_from(Sale)) == 1
        engine.dispose()
        assert errors == []
    finally:
        ctx.close()
        srv.stop()
