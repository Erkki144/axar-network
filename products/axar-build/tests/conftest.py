from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from axar_build import adapters
from axar_build.api import create_app
from axar_build.db import make_session_factory


class Clock:
    def __init__(self):
        self.at = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.at

    def tick(self, **kw):
        self.at += timedelta(**kw)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def factory(tmp_path):
    url = os.environ.get("AXAR_BUILD_TEST_PG")
    if url:   # optional: run the suite on PostgreSQL (fresh database per test is the caller's job)
        f = make_session_factory(url)
        from axar_build.models import Base
        Base.metadata.drop_all(f.kw["bind"])
        Base.metadata.create_all(f.kw["bind"])
        from axar_build.db import ensure_control
        ensure_control(f)
    else:
        f = make_session_factory(f"sqlite:///{tmp_path / 'build.db'}")
    yield f
    f.kw["bind"].dispose()      # close pooled connections: PostgreSQL has a connection limit


@pytest.fixture
def github():
    return adapters.DryRunGitHub()


ENV = {"AXAR_BUILD_DEV": "1"}


class Api:
    def __init__(self, client: TestClient, token: str):
        self.c, self.h = client, {"Authorization": f"Bearer {token}"}

    def get(self, path, **kw):
        return self.c.get(path, headers=self.h, **kw)

    def post(self, path, body=None, key=None, **kw):
        h = dict(self.h)
        if key is not None:
            h["Idempotency-Key"] = key
        return self.c.post(path, json=body, headers=h, **kw)

    def put(self, path, body):
        return self.c.put(path, json=body, headers=self.h)

    def command(self, text, key=None, **body):
        return self.post("/api/commands", {"text": text, **body}, key=key or str(uuid.uuid4()))


@pytest.fixture
def app(factory, github, clock):
    return create_app(factory, github, clock, env=ENV)


@pytest.fixture
def client(app):
    return TestClient(app)


@pytest.fixture
def owner(client):
    return Api(client, "dev-owner")


@pytest.fixture
def operator(client):
    return Api(client, "dev-operator")


@pytest.fixture
def viewer(client):
    return Api(client, "dev-viewer")
