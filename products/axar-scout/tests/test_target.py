"""SCOUT refuses targets it is not allowed to analyse (no browser needed)."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from axar_scout.target import TargetError, from_dict, load

TARGETS = Path(__file__).resolve().parents[1] / "targets"
OK = {"id": "vendor-demo", "name": "Vendor demo", "base_url": "https://demo.example.test",
      "authorization": {"basis": "vendor public demo", "granted_by": "owner", "environment": "demo"},
      "entry": ["/"]}


def t(**over):
    d = copy.deepcopy(OK)
    d.update(over)
    return d


def test_a_valid_target_is_read_only_and_limited_to_its_own_origin_by_default():
    x = from_dict(t())
    assert x.mode == "read_only"
    assert x.allowed_origins == ["https://demo.example.test"]
    assert x.origin_allowed("https://demo.example.test/app/x")
    assert not x.origin_allowed("https://evil.example.test/")
    assert not x.origin_allowed("http://demo.example.test/")          # scheme is part of the origin
    assert x.publish == {"screenshots": False, "aria": False}


@pytest.mark.parametrize("auth", [None, {}, {"basis": "x", "granted_by": "", "environment": "demo"},
                                  {"basis": "x", "granted_by": "owner"}])
def test_no_authorisation_no_run(auth):
    d = t()
    if auth is None:
        del d["authorization"]
    else:
        d["authorization"] = auth
    with pytest.raises(TargetError):
        from_dict(d)


@pytest.mark.parametrize("env", ["production", "prod", "live", ""])
def test_production_is_refused(env):
    with pytest.raises(TargetError):
        from_dict(t(authorization={**OK["authorization"], "environment": env}))


def test_writes_are_never_allowed_on_staging():
    with pytest.raises(TargetError):
        from_dict(t(mode="demo_writes", authorization={**OK["authorization"], "environment": "staging"}))


def test_screenshots_of_another_vendor_are_never_published_to_the_public_repository():
    with pytest.raises(TargetError, match="public repository"):
        from_dict(t(publish={"screenshots": True}))
    own = from_dict(t(publish={"screenshots": True}, authorization={**OK["authorization"], "basis": "own"}))
    assert own.publish["screenshots"] is True


def test_credentials_come_only_from_the_environment(monkeypatch):
    monkeypatch.delenv("SCOUT_URL_X", raising=False)
    with pytest.raises(TargetError, match="SCOUT_URL_X"):
        from_dict(t(base_url="${ENV:SCOUT_URL_X}"))
    monkeypatch.setenv("SCOUT_URL_X", "http://127.0.0.1:9")
    assert from_dict(t(base_url="${ENV:SCOUT_URL_X}")).base_url == "http://127.0.0.1:9"


def test_unknown_steps_and_bad_ids_are_refused():
    with pytest.raises(TargetError):
        from_dict(t(flows=[{"id": "f", "steps": [{"do": "eval", "js": "alert(1)"}]}]))
    with pytest.raises(TargetError):
        from_dict(t(id="../etc"))
    with pytest.raises(TargetError):
        from_dict(t(base_url="file:///etc/passwd"))


def test_exploration_never_presses_risky_buttons():
    x = from_dict(t(skip_names=["Arhiveeri"]))
    for name in ("Logi välja", "Kustuta valitud", "Tühista arve", "Maksa", "Salvesta", "Arhiveeri kõik", "Refund"):
        assert x.skips(name), name
    for name in ("Tooted", "Ladu", "Retseptid", "Seaded"):
        assert not x.skips(name), name


@pytest.mark.parametrize("f", sorted(TARGETS.glob("*.json")), ids=lambda p: p.name)
def test_every_committed_target_is_valid(f, monkeypatch):
    monkeypatch.setenv("SCOUT_DEMO_URL", "http://127.0.0.1:1")
    x = load(f)
    assert x.authorization["environment"] in ("local", "demo", "test")
    json.loads(f.read_text(encoding="utf-8"))
