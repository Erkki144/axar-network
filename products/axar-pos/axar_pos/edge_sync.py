"""#81 O2b (third slice), EDGE: the till's own node really sends its journal to the centre.

``SyncAgent`` decides what to send and when; this module is the wire and the
background thread that keeps it going, also when nobody is signed in (sales
made just before closing time must not wait for the next morning's PIN).

The till identifies itself with its device token only. The centre accepts that
for this device's own journal and nothing else, and still checks every entry
against the staff permissions it signed for this till.

An answer counts only when it is clearly the centre's answer to THIS device: a
captive portal or proxy page is "no answer", so it can neither acknowledge a
sale nor renew the offline limit.
"""

from __future__ import annotations

import http.client
import json
import logging
import threading
from typing import Callable
from urllib.parse import urlsplit

from .db import bind_tenant
from .models import Device
from .sync_agent import RoundResult, Send, SyncAgent

log = logging.getLogger("axar.edge_sync")

TIMEOUT_S = 30.0                  # nobody waits for it; a full batch is 50 separate transactions centrally
MAX_ANSWER = 5_000_000
IDLE_S = 2.0                      # a new sale leaves the till within about this time
MAX_PAUSE_S = 60.0


class NotTheCentre(Exception):
    """Something answered, but not the way the centre answers this till."""


def connector(url: str, timeout: float) -> tuple[Callable[[], http.client.HTTPConnection], str]:
    """AXAR_POS_CENTRAL_URL as (new connection, path prefix). HTTPS only (PINs, the
    device token and sales travel in it), except to this machine itself."""
    u = urlsplit(url)
    local = u.hostname in ("127.0.0.1", "localhost", "::1")
    if not u.hostname or not (u.scheme == "https" or (u.scheme == "http" and local)):
        raise ValueError("AXAR_POS_CENTRAL_URL must be an https:// address")
    kind = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    return lambda: kind(u.hostname, u.port, timeout=timeout), u.path.rstrip("/")


def over_http(url: str, device_token: str, timeout: float = TIMEOUT_S) -> Send:
    connect, prefix = connector(url, timeout)
    if not device_token or not device_token.isascii() or not device_token.isprintable():
        raise ValueError("AXAR_POS_EDGE_DEVICE_TOKEN is not a device token")

    def send(body: dict) -> tuple[int, dict | None]:
        conn = connect()
        try:
            conn.request("POST", prefix + "/api/v1/sync/push", json.dumps(body),
                         {"Content-Type": "application/json", "X-Device-Token": device_token})
            r = conn.getresponse()
            raw = r.read(MAX_ANSWER)
        finally:
            conn.close()
        if r.status == 401:
            try:
                said = json.loads(raw)
            except ValueError:
                return 401, None
            return 401, said if isinstance(said, dict) else None
        if r.status != 200:
            return r.status, None
        try:
            data = json.loads(raw)
        except ValueError:
            raise NotTheCentre("the answer is not JSON") from None
        _check(data, body)
        return 200, data
    return send


def _check(data, body: dict) -> None:
    ok = (isinstance(data, dict) and data.get("device_id") == body["device_id"]
          and type(data.get("acked_through")) is int and isinstance(data.get("authority"), dict)
          and isinstance(data.get("results"), list)
          and all(isinstance(r, dict) and type(r.get("seq")) is int and isinstance(r.get("status"), str)
                  for r in data["results"]))
    if not ok:
        raise NotTheCentre("the answer is not the centre's answer to this till")


def pause_after(state: str, failures: int) -> float:
    """Seconds until the next round. Pending rows keep their own backoff
    (``next_attempt_at``); this one is for a till with nothing to send."""
    if state == "blocked":
        return MAX_PAUSE_S
    if state in ("offline", "crashed"):
        return min(IDLE_S * 2 ** min(failures, 10), MAX_PAUSE_S)
    return IDLE_S


class Runner:
    """The background thread of a till's node."""

    def __init__(self, factory, settings):
        self.factory, self.settings = factory, settings
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="axar-edge-sync")
        self._proof_thread = threading.Thread(target=self._proof_loop, daemon=True, name="axar-group-proof")
        self._agent: SyncAgent | None = None
        from .edge_catalog import Refresher
        self.catalog = Refresher(factory, settings)

    def agent(self) -> SyncAgent | None:
        """None until this node has been set up (``edge_setup``)."""
        if self._agent is None and self.settings.edge_device_id is not None:
            with self.factory() as s:
                device = s.get(Device, self.settings.edge_device_id)
                tenant_id = device.tenant_id if device else None
            if tenant_id is None:
                return None

            def bound():
                s = self.factory()
                bind_tenant(s, tenant_id)
                return s
            self._agent = SyncAgent(bound, tenant_id, self.settings.edge_device_id, self.settings.central_sync,
                                    self.settings.clock, central_public_key=self.settings.central_public_key)
        return self._agent

    def round(self) -> RoundResult:
        agent = self.agent()
        if agent:
            return agent.run_until_idle()[-1]
        if self.settings.edge_device_id is None:
            return RoundResult("not_set_up", detail="enter the code from OFFICE")
        return RoundResult("offline", detail="this node has no device yet")

    def proof_round(self) -> bool:
        # Separate from the monetary sender: a large/slow proof cannot hold
        # up a new payment's transmission. No connection held across HTTP.
        sender = self.settings.central_group_proof
        state = self.settings.edge_state
        device_id = self.settings.edge_device_id
        if not device_id or not sender or not state or not state.device_token:
            return False
        with self.factory() as s:
            device = s.get(Device, device_id)
            tenant_id = device.tenant_id if device else None
        if tenant_id is None:
            return False

        def bound():
            s = self.factory()
            bind_tenant(s, tenant_id)
            return s
        from . import group_proof
        return group_proof.deliver_one(bound, tenant_id, device_id,
                                       state.device_token, sender, self.settings.clock())

    def _proof_loop(self) -> None:
        while not self._stop.wait(5):
            try:
                self.proof_round()
            except Exception:
                log.exception("group proof round failed")

    def _loop(self) -> None:
        failures, before, pause = 0, None, 0.0
        while not self._stop.wait(pause):
            try:
                res = self.round()
            except Exception as e:  # never kill the till; the rows stay pending
                log.exception("edge sync round failed")
                res = RoundResult("crashed", detail=type(e).__name__)
            failures = failures + 1 if res.state in ("offline", "crashed") else 0
            if res.state != before and res.state != "waiting":        # a change, not a line every two seconds
                (log.info if res.state in ("idle", "sent") else log.warning)("edge sync: %s %s", res.state, res.detail)
                before = res.state
            if res.state != "offline" and self.catalog.due():        # after the sales; it never raises
                self.catalog.round()
            pause = pause_after(res.state, failures)

    def start(self) -> None:
        self._thread.start()
        self._proof_thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)
        self._proof_thread.join(timeout=5)
