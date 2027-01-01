from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class Settings:
    database_url: str = "sqlite:///./axar_pos.db"
    # Owner connection for migrations and seeding. On PostgreSQL the app's own
    # ``database_url`` should be the non-owner role ``axar_app`` (RLS applies).
    admin_database_url: str | None = None
    business_timezone: str = "Europe/Tallinn"
    # Hour (local time) at which a business day starts. 0 = midnight. A bar
    # closing at 04:00 would use 5 so late sales count for the previous day.
    business_day_cutoff_hour: int = 0
    cash_rounding_step_cents: int = 5
    # Demo identity: tenant/cashier taken from request headers with NO
    # authentication. Must be switched on explicitly; when off, every
    # tenant-scoped endpoint refuses to serve (issue #2: no implicit demo
    # identity in production).
    demo_identity: bool = False
    seed_demo_data: bool = False
    # Server auth (RFC-0002). 32 bytes, urlsafe base64; encrypts TOTP seeds.
    # Never commit it; set via the environment / secret store.
    secret_key: str | None = None
    # First-run setup code for /setup/ (only while the database has no
    # company). Unset = the server generates one and prints it at start-up.
    setup_code: str | None = None
    # "dev" (default) or "pilot". The pilot profile refuses to start with
    # anything that is only acceptable on a developer machine (G-SEC-2).
    profile: str = "dev"
    # Run the event consumers inside the API process (single-process setups
    # and demos). Several processes are safe: consumers are lease-based.
    inprocess_worker: bool = False
    # Offline-first edge node (ADR-0012 O1b): when set, this process is a till's
    # local node - money operations journal to stream ``device:<id>`` and also
    # write a sync outbox row (same transaction) that the sync agent pushes.
    edge_device_id: str | None = None
    # Edge node: the central server's public key (`python -m axar_pos.cli
    # authority-public-key` on the centre). Staff permissions not signed with
    # it are refused (#81 O2b).
    central_public_key: str | None = None
    # Edge node: asks the centre to check a PIN (``edge_login.over_http`` of
    # AXAR_POS_CENTRAL_URL). None = the centre is never reachable from here.
    central_pin_login: Callable[[str, str], tuple[int, dict | None]] | None = None
    # Edge node: pushes this till's journal to the centre (``edge_sync.over_http``
    # of AXAR_POS_CENTRAL_URL and AXAR_POS_EDGE_DEVICE_TOKEN) from a background
    # thread. None = nothing is sent from this process.
    central_sync: Callable[[dict], tuple[int, dict | None]] | None = None
    # Till's node that is set up at the till with a code from OFFICE (AXAR_POS_EDGE_STATE,
    # ``edge_setup``): its own file, and how it asks the centre. The four edge/central
    # settings above are then filled in from that file and from the centre's answer.
    edge_state: Any = None
    # The key of the till's own SQLite file and identity file (AXAR_POS_LOCAL_KEY_FILE, ``local_key``).
    local_key: bytes | None = field(default=None, repr=False)
    central_enroll: Callable[[str, str], tuple[int, dict | None]] | None = None
    central_sync_for: Callable[[str], Callable[[dict], tuple[int, dict | None]]] | None = None
    # ... and how it asks whether products and prices have changed since (``edge_catalog``).
    central_catalog: Callable[[str, str | None], tuple[int, dict | None]] | None = None
    central_menu_ack: Callable[[str, dict], tuple[int, dict | None]] | None = None
    central_group_proof: Callable[[str, dict], tuple[int, dict | None]] | None = None
    till_idle_minutes: int = 15
    session_absolute_hours: int = 12
    admin_idle_minutes: int = 15
    admin_absolute_hours: int = 8
    # How long a request waits for a free database connection (PostgreSQL pool)
    # before the server answers 503 "server_busy". Below the till's 8 s request
    # timeout, so the till gets a clear answer instead of giving up blind.
    db_pool_timeout_s: float = 5.0
    # Realtime feed: DB poll interval per open stream and session re-check.
    stream_poll_s: float = 0.5
    stream_auth_recheck_s: float = 15.0
    # AXAR Intelligence: explicit opt-in, credentials secret-store/environment only.
    ai_external_enabled: bool = False
    ai_model: str | None = None
    ai_api_key: str | None = field(default=None,repr=False)
    ai_daily_attempt_limit: int = 0
    clock: Callable[[], datetime] = field(default=utc_now)

    def pilot_problems(self) -> list[str]:
        """Reasons this configuration must not run as a pilot (empty = ok)."""
        problems = []
        if self.demo_identity:
            problems.append("demo identity (unauthenticated headers) is enabled")
        if self.seed_demo_data:
            problems.append("demo data seeding is enabled")
        if not self.database_url.startswith("postgresql"):
            problems.append("database is not PostgreSQL")
        if not self.admin_database_url or self.admin_database_url == self.database_url:
            problems.append("app and owner database connections are the same (RLS would not apply)")
        if not self.secret_key:
            problems.append("AXAR_POS_SECRET_KEY is not set")
        return problems

    @classmethod
    def from_env(cls) -> "Settings":
        from . import edge_login, edge_sync, local_key

        central_url = os.environ.get("AXAR_POS_CENTRAL_URL")
        edge_device_id = os.environ.get("AXAR_POS_EDGE_DEVICE_ID") or None
        device_token = os.environ.get("AXAR_POS_EDGE_DEVICE_TOKEN")
        state, own = None, {}
        database_url = os.environ.get("AXAR_POS_DATABASE_URL", cls.database_url)
        key = None
        if os.environ.get(local_key.ENV):
            db_file, state_file = local_key.database_file(database_url), os.environ.get("AXAR_POS_EDGE_STATE")
            if db_file is None or os.environ.get("AXAR_POS_ADMIN_DATABASE_URL"):
                raise ValueError(f"{local_key.ENV} is for a till with its own SQLite file; a PostgreSQL server needs an "
                                 "encrypted disk")
            key = local_key.read(os.environ[local_key.ENV], db_file, Path(state_file) if state_file else None)
        if os.environ.get("AXAR_POS_EDGE_STATE"):
            from . import edge_catalog, edge_setup, group_proof

            clash = [v for v in ("AXAR_POS_SECRET_KEY", "AXAR_POS_EDGE_DEVICE_ID", "AXAR_POS_EDGE_DEVICE_TOKEN",
                                 "AXAR_POS_CENTRAL_PUBLIC_KEY", "AXAR_POS_DEMO_IDENTITY", "AXAR_POS_SEED_DEMO")
                     if os.environ.get(v)]
            if clash:
                raise ValueError(f"AXAR_POS_EDGE_STATE holds this till's identity; remove {', '.join(clash)}")
            if not central_url:
                raise ValueError("a till with AXAR_POS_EDGE_STATE needs AXAR_POS_CENTRAL_URL")
            own = {"central_enroll": edge_setup.over_http(central_url),
                   "central_catalog": edge_catalog.over_http(central_url),
                   "central_menu_ack": edge_catalog.ack_over_http(central_url),
                   "central_group_proof": group_proof.send_over_http(central_url),
                   "central_sync_for": lambda token: edge_sync.over_http(central_url, token)}
            state = edge_setup.load(os.environ["AXAR_POS_EDGE_STATE"], key)
            device_token = state.device_token
        if central_url and edge_device_id and not device_token:
            # PIN logins would keep renewing the offline limit while no sale ever leaves the till
            raise ValueError("a till with AXAR_POS_CENTRAL_URL needs AXAR_POS_EDGE_DEVICE_TOKEN to send its sales")
        return cls(
            edge_state=state, local_key=key, **own,
            central_pin_login=edge_login.over_http(central_url) if central_url else None,
            central_sync=edge_sync.over_http(central_url, device_token) if central_url and (edge_device_id or state) else None,
            database_url=database_url,
            admin_database_url=os.environ.get("AXAR_POS_ADMIN_DATABASE_URL") or None,
            business_timezone=os.environ.get("AXAR_POS_TIMEZONE", cls.business_timezone),
            business_day_cutoff_hour=int(os.environ.get("AXAR_POS_DAY_CUTOFF_HOUR", "0")),
            cash_rounding_step_cents=int(os.environ.get("AXAR_POS_CASH_ROUNDING", "5")),
            demo_identity=os.environ.get("AXAR_POS_DEMO_IDENTITY") == "1",
            seed_demo_data=os.environ.get("AXAR_POS_SEED_DEMO") == "1",
            secret_key=state.secret_key if state else os.environ.get("AXAR_POS_SECRET_KEY") or None,
            setup_code=os.environ.get("AXAR_POS_SETUP_CODE") or None,
            profile=os.environ.get("AXAR_POS_PROFILE", "dev"),
            inprocess_worker=os.environ.get("AXAR_POS_INPROCESS_WORKER") == "1",
            edge_device_id=edge_device_id,
            central_public_key=os.environ.get("AXAR_POS_CENTRAL_PUBLIC_KEY") or None,
            till_idle_minutes=int(os.environ.get("AXAR_POS_TILL_IDLE_MINUTES", "15")),
            db_pool_timeout_s=float(os.environ.get("AXAR_POS_DB_POOL_TIMEOUT", "5")),
            ai_external_enabled=os.environ.get("AXAR_AI_EXTERNAL_ENABLED") == "1",
            ai_model=os.environ.get("AXAR_AI_MODEL") or None,
            ai_api_key=os.environ.get("AXAR_AI_API_KEY") or None,
            ai_daily_attempt_limit=int(os.environ.get("AXAR_AI_DAILY_ATTEMPT_LIMIT", "0")),

        )
