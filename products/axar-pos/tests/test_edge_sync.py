"""#81 O2b, third slice: the till's own node delivers its journal over a real socket.

``edge`` (test_edge_login) runs both nodes with real identity; here the centre
also listens on 127.0.0.1 and the till's background thread does the sending."""

import datetime as dt
import ipaddress
import json
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import uvicorn
from sqlalchemy import select, update
from test_auth import open_drawer, settings, shop, world  # noqa: F401 - fixtures
from test_edge_login import KATI, TILL_KEY, edge, office  # noqa: F401 - fixture
from test_offline_device_binding import _documents

from conftest import open_shift_without_entry

from axar_pos import authority, edge_sync
from axar_pos.config import Settings
from axar_pos.models import Device, EdgeSyncState, OutboxEvent, PermissionSnapshot, SyncOutbox


def wait(check, seconds=15):
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end, "did not happen in time"
        time.sleep(0.05)


class Listening:
    """The centre's app on a real port; ``stop`` closes it."""

    def __init__(self, app, **tls):
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error",
                                                    lifespan="off", **tls))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        wait(lambda: self.server.started)
        self.port = self.server.servers[0].sockets[0].getsockname()[1]

    def stop(self):
        self.server.should_exit = True
        self.thread.join(5)


@pytest.fixture
def centre(edge):
    srv = Listening(edge.w.app)
    yield srv
    srv.stop()


def runner(edge, send):
    edge.settings.central_sync = send
    return edge_sync.Runner(edge.app.state.request_factory, edge.settings)


def statuses(edge):
    return [r.status for r in edge.rows(SyncOutbox)]


def sell_offline(edge, shop, n=2):
    kati = edge.unlock(KATI)
    open_shift_without_entry(edge.app, 10_000, "L1R1", shop["cashier"])
    open_drawer(shop["till"], shop["reg"], 10_000)
    for _ in range(n):
        assert kati.sell(edge.reg).status_code == 201
    return kati


# ------------------------------------------------------------------- the whole way


def test_the_thread_delivers_sales_once_with_nobody_signed_in(edge, shop, centre):
    kati = sell_offline(edge, shop)
    assert kati.post("/api/v1/auth/logout").status_code == 204
    r = runner(edge, edge_sync.over_http(f"http://127.0.0.1:{centre.port}", shop["dev"]))
    r.start()
    try:
        wait(lambda: statuses(edge) == ["acked", "acked"])
    finally:
        r.stop()
    assert not r._thread.is_alive()
    sales, _ = _documents(edge.w)
    assert [(s.cashier_id, s.total_cents) for s in sales] == [(shop["cashier"], 250)] * 2
    with edge.w.app.state.session_factory() as s:
        actors = [json.loads(e.actor) for e in s.scalars(select(OutboxEvent).where(
            OutboxEvent.aggregate_id.in_([x.id for x in sales])))]
        seen = s.get(Device, edge.device).last_seen_at
    assert actors and all(a["kind"] == "system" and a["device_id"] == edge.device for a in actors)
    assert seen == edge.clock()


def test_an_answer_lost_on_the_way_is_sent_again_and_recorded_once(edge, shop, centre):
    sell_offline(edge, shop)
    real, lost = edge_sync.over_http(f"http://127.0.0.1:{centre.port}", shop["dev"]), []

    def send(body):
        out = real(body)
        if not lost:
            lost.append(out)
            raise TimeoutError("the answer never came")
        return out
    r = runner(edge, send)
    assert r.round().state == "retry" and statuses(edge) == ["pending", "pending"]
    assert r.round().state == "waiting"
    edge.clock.at += dt.timedelta(minutes=6)
    assert r.round().state == "idle" and statuses(edge) == ["acked", "acked"]
    assert len(_documents(edge.w)[0]) == 2


def test_a_closed_centre_loses_nothing_and_does_not_renew_the_limit(edge, shop, centre):
    sell_offline(edge, shop)
    send = edge_sync.over_http(f"http://127.0.0.1:{centre.port}", shop["dev"])
    centre.stop()
    [before] = edge.rows(EdgeSyncState)
    edge.clock.at += dt.timedelta(hours=1)
    assert runner(edge, send).round().state == "retry"
    [after] = edge.rows(EdgeSyncState)
    assert after.last_contact_at == before.last_contact_at and statuses(edge) == ["pending", "pending"]


# --------------------------------------------------------- what the device token may do


def push(edge, token, device=None, entries=(), **headers):
    return edge.w.c.post("/api/v1/sync/push", json={"device_id": device or edge.device, "entries": list(entries)},
                         headers={**({"X-Device-Token": token} if token else {}), **headers})


def test_the_device_token_opens_only_its_own_journal(edge, shop):
    assert push(edge, shop["dev"]).status_code == 200
    assert push(edge, shop["dev"], device="another-till").status_code == 403
    assert push(edge, None).status_code == 401
    assert push(edge, "x" * 43).status_code == 401
    assert push(edge, shop["dev"], Authorization="Bearer nonsense").status_code == 401     # no way around a bad session
    for path in ("/api/v1/products", "/api/v1/sync/status", "/api/v1/sync/quarantine", "/api/v1/registers"):
        assert edge.w.c.get(path, headers={"X-Device-Token": shop["dev"]}).status_code == 401


@pytest.mark.parametrize("change,status", [("revoked", 401), ("unbound", 403)])
def test_a_revoked_or_unbound_till_delivers_nothing_and_keeps_its_sales(edge, shop, centre, change, status):
    sell_offline(edge, shop)
    if change == "revoked":
        assert office(edge).post(f"/api/v1/admin/devices/{edge.device}/revoke").status_code == 200
    else:
        with edge.w.app.state.session_factory.begin() as s:
            s.execute(update(Device).where(Device.id == edge.device).values(register_id=None))
    res = runner(edge, edge_sync.over_http(f"http://127.0.0.1:{centre.port}", shop["dev"])).round()
    assert (res.state, res.detail) == (("blocked", "a manager revoked this till at the centre") if change == "revoked"
                                       else ("retry", f"HTTP {status}"))
    assert statuses(edge) == ["pending", "pending"] and _documents(edge.w)[0] == []


def test_an_entry_by_a_person_the_centre_did_not_allow_waits_for_review(edge, shop):
    """No session vouches for the cashier any more, so the signed permissions must."""
    kati = sell_offline(edge, shop, n=1)
    assert office(edge).post(f"/api/v1/admin/staff/{shop['cashier']}/deactivate").status_code == 200
    edge.clock.at += dt.timedelta(minutes=10)
    assert kati.sell(edge.reg).status_code == 201           # the till has not heard of it

    def send(body):
        r = push(edge, shop["dev"], entries=body["entries"])
        return r.status_code, r.json()
    runner(edge, send).round()
    assert statuses(edge) == ["acked", "quarantined"]
    assert len(_documents(edge.w)[0]) == 1


# ------------------------------------------------------------- something else answers


def answering(status, raw, location=None):
    hits = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            hits.append(self.path)
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(status)
            if location:
                self.send_header("Location", location)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *_):
            pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, hits


GOOD = {"device_id": "DEV", "acked_through": 2, "results": [], "authority": {"body": "{}", "signature": "x"}}


@pytest.mark.parametrize("status,answer", [
    (200, "<html>Logi WiFi-sse</html>"), (200, "{}"), (200, "[]"),
    (200, json.dumps({**GOOD, "authority": None})), (200, json.dumps({**GOOD, "device_id": "someone-else"})),
    (200, json.dumps({**GOOD, "acked_through": "2"})), (200, json.dumps({**GOOD, "results": [1]})),
    (200, json.dumps(GOOD)),                                          # the right shape, but not signed by our centre
    (302, "{}"), (502, "{}")])
@pytest.mark.parametrize("pending", [2, 0])
def test_a_wifi_login_page_or_a_stranger_acks_nothing_and_renews_nothing(edge, shop, status, answer, pending):
    if pending:
        sell_offline(edge, shop, pending)
    else:
        edge.unlock(KATI)
    srv, hits = answering(status, answer.replace("DEV", edge.device).encode(), location="/elsewhere")
    try:
        [before] = edge.rows(EdgeSyncState)
        edge.clock.at += dt.timedelta(minutes=30)
        res = runner(edge, edge_sync.over_http(f"http://127.0.0.1:{srv.server_port}/base/", shop["dev"])).round()
    finally:
        srv.shutdown()
        srv.server_close()
    assert res.state == ("retry" if pending else "offline")
    assert hits == ["/base/api/v1/sync/push"]                          # a redirect is not followed with the token
    assert statuses(edge) == ["pending"] * pending
    assert edge.rows(EdgeSyncState)[0].last_contact_at == before.last_contact_at
    assert len(edge.rows(PermissionSnapshot)) == 1


@pytest.mark.parametrize("change", [{}, {"device_id": "someone-else"}, {"authority": None}, {"acked_through": True},
                                    {"acked_through": None}, {"results": None}, {"results": [{"seq": "1", "status": "x"}]},
                                    {"results": [{"seq": 1}]}])
def test_the_wire_itself_refuses_an_incomplete_answer(change):
    srv, _ = answering(200, json.dumps({**GOOD, **change}).encode())
    send = edge_sync.over_http(f"http://127.0.0.1:{srv.server_port}", "token")
    try:
        if change:
            with pytest.raises(edge_sync.NotTheCentre):
                send({"device_id": "DEV", "entries": []})
        else:
            assert send({"device_id": "DEV", "entries": []}) == (200, GOOD)
    finally:
        srv.shutdown()
        srv.server_close()


# -------------------------------------------------------------------------- TLS


@pytest.fixture
def certificate(tmp_path):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test centre")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), True).sign(key, hashes.SHA256()))
    c, k = tmp_path / "cert.pem", tmp_path / "key.pem"
    c.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    k.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()))
    return str(c), str(k)


def test_over_tls_only_a_trusted_certificate_gets_the_token(edge, shop, certificate, monkeypatch):
    cert, key = certificate
    srv = Listening(edge.w.app, ssl_certfile=cert, ssl_keyfile=key)
    heartbeat = {"device_id": edge.device, "entries": []}
    try:
        send = edge_sync.over_http(f"https://127.0.0.1:{srv.port}", shop["dev"])
        with pytest.raises(ssl.SSLCertVerificationError):
            send(heartbeat)
        monkeypatch.setenv("SSL_CERT_FILE", cert)
        assert send(heartbeat)[0] == 200
    finally:
        srv.stop()


# --------------------------------------------------------------- setting up, and staying up


def test_a_till_that_could_never_deliver_does_not_start(monkeypatch):
    monkeypatch.setenv("AXAR_POS_CENTRAL_URL", "https://keskus.example")
    assert Settings.from_env().central_sync is None                    # not a till's node: nothing to send
    monkeypatch.setenv("AXAR_POS_EDGE_DEVICE_ID", "d")
    with pytest.raises(ValueError, match="needs AXAR_POS_EDGE_DEVICE_TOKEN"):
        Settings.from_env()
    monkeypatch.setenv("AXAR_POS_EDGE_DEVICE_TOKEN", "two\nlines")
    with pytest.raises(ValueError) as e:
        Settings.from_env()
    assert "lines" not in str(e.value)
    monkeypatch.setenv("AXAR_POS_EDGE_DEVICE_TOKEN", "tkn-secret")
    s = Settings.from_env()
    assert callable(s.central_sync) and "tkn-secret" not in repr(s)
    with pytest.raises(ValueError, match="https"):
        edge_sync.over_http("http://keskus.example", "t")


def test_a_node_without_its_device_row_waits_for_it(tmp_path):
    from axar_pos.db import init_db, make_engine

    st = Settings(database_url=f"sqlite:///{tmp_path / 'n.db'}", secret_key=TILL_KEY, edge_device_id="d",
                  central_public_key=authority.public_key(TILL_KEY), central_sync=lambda b: (500, None))
    assert edge_sync.Runner(init_db(make_engine(st.database_url)), st).round().state == "offline"


def test_a_crash_in_a_round_does_not_end_the_thread(edge, monkeypatch):
    monkeypatch.setattr(edge_sync, "IDLE_S", 0.01)
    r, seen = runner(edge, None), []

    def broken():
        seen.append(1)
        raise RuntimeError("disk is busy")
    monkeypatch.setattr(r, "round", broken)
    r.start()
    wait(lambda: len(seen) >= 3)
    r.stop()
    assert not r._thread.is_alive()


def test_a_silent_centre_is_asked_less_and_less_often():
    p = [edge_sync.pause_after("offline", n) for n in range(1, 9)]
    assert p == sorted(p) and p[0] <= 5 and p[-1] == edge_sync.MAX_PAUSE_S
    assert edge_sync.pause_after("idle", 0) == edge_sync.pause_after("waiting", 0) == edge_sync.IDLE_S


def test_the_till_reports_what_has_not_reached_the_centre(edge, shop):
    kati = sell_offline(edge, shop)
    q = kati.get("/api/v1/sync/status").json()["queue"]
    assert (q["pending"], q["stopped"]) == (2, False) and q["oldest_pending_at"]
    edge.contact()
    kati = edge.unlock(KATI)
    assert kati.get("/api/v1/sync/status").json()["queue"] == {"pending": 0, "oldest_pending_at": None, "stopped": False,
                                                                  "overdue": False}
    with edge.f.begin() as s:
        s.scalars(select(SyncOutbox)).first().status = "rejected"
    assert kati.get("/api/v1/sync/status").json()["queue"]["stopped"] is True


@pytest.mark.parametrize("answer", [422, 500])
def test_sales_that_never_get_through_are_reported_although_signing_in_works(edge, shop, answer):
    """Each PIN login renews the offline limit, so the limit alone would stay quiet for ever."""
    sell_offline(edge, shop, 1)
    r = runner(edge, lambda body: (answer, None))

    def state():
        return edge.unlock(KATI).get("/api/v1/sync/status").json()
    assert r.round().state == "retry"
    edge.clock.at += dt.timedelta(hours=1)
    assert state()["queue"]["overdue"] is False                    # exactly an hour: not yet
    edge.clock.at += dt.timedelta(seconds=1)
    assert state()["queue"]["overdue"] is True
    for _ in range(5):
        edge.clock.at += dt.timedelta(days=1)
        now = state()
        assert r.round().state == "retry"
        assert (now["blocked"], now["remaining_s"], now["queue"]["stopped"]) == (False, 72 * 3600, False)
        assert (now["queue"]["pending"], now["queue"]["overdue"]) == (1, True)
    edge.clock.at += dt.timedelta(minutes=6)
    edge.contact()                                                 # the centre takes them again: the warning goes
    assert state()["queue"] == {"pending": 0, "oldest_pending_at": None, "stopped": False, "overdue": False}
