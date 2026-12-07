"""Database setup. PostgreSQL for runtime state (AXAR_BUILD_DATABASE_URL); SQLite for tests and local use.

The control plane has its OWN database: it never connects to the POS database.
"""

from __future__ import annotations

import os

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from .models import Base, Control

DEFAULT_URL = "sqlite:///./axar_build.db"


def make_session_factory(url: str | None = None):
    url = url or os.environ.get("AXAR_BUILD_DATABASE_URL", DEFAULT_URL)
    if "axar_pos" in url or "axar-pos" in url:
        raise RuntimeError("AXAR BUILD must not share the POS database")
    kw = {"connect_args": {"check_same_thread": False}} if url.startswith("sqlite") else {"pool_pre_ping": True}
    engine = create_engine(url, **kw)
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    ensure_control(factory)
    return factory


def ensure_control(factory) -> None:
    """Create the single control row up front, so two workers never race to insert it."""
    with factory() as s:
        if s.get(Control, 1) is None:
            s.add(Control(id=1, stopped=False, stop_reason="", budget_cents=0, spent_cents=0))
            s.commit()
