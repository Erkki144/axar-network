"""The control center shows AXAR SCOUT analyses (read-only, from the knowledge store index)."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from axar_build.api import SCOUT_INDEX, create_app

from conftest import ENV, Api

INDEX = {"schema": 1, "runs": [
    {"target": "vendor-x", "name": "Vendor X", "run_id": "20261208T100000Z", "path": "vendor-x/20261208T100000Z",
     "environment": "demo", "mode": "read_only", "screens": 9, "edges": 8, "menu_items": 30, "buttons": 40,
     "fields": 12, "tables": 3, "flows": 2, "flows_passed": 1, "flows_failed": 1},
    {"target": "vendor-x", "name": "Vendor X", "run_id": "20261201T100000Z", "path": "vendor-x/20261201T100000Z",
     "environment": "demo", "mode": "read_only", "screens": 1, "edges": 0, "menu_items": 0, "buttons": 0,
     "fields": 0, "tables": 0, "flows": 0, "flows_passed": 0, "flows_failed": 0}],
    "comparisons": [{"file": "comparisons/vendor-x--vs--axar-one.json", "target": "vendor-x", "axar": ["axar-one-till"],
                     "summary": {"both": 5, "missing_in_axar": 3, "only_in_axar": 7, "neither": 1, "better_ux_elsewhere": 1}}]}


def api(factory, github, clock, tmp_path, index, token="dev-viewer"):
    env = {**ENV, "AXAR_BUILD_SCOUT_INDEX": str(tmp_path / "index.json")}
    if index is not None:
        (tmp_path / "index.json").write_text(index if isinstance(index, str) else json.dumps(index), encoding="utf-8")
    return Api(TestClient(create_app(factory, github, clock, env=env)), token)


def test_viewer_sees_the_latest_run_per_application_and_the_comparison(factory, github, clock, tmp_path):
    r = api(factory, github, clock, tmp_path, INDEX).get("/api/scout")
    assert r.status_code == 200
    body = r.json()
    assert body["available"] and [x["run_id"] for x in body["runs"]] == ["20261208T100000Z"]
    assert body["comparisons"][0]["summary"]["missing_in_axar"] == 3


def test_no_index_or_a_broken_one_is_shown_as_unavailable(factory, github, clock, tmp_path):
    assert api(factory, github, clock, tmp_path, None).get("/api/scout").json()["available"] is False
    assert api(factory, github, clock, tmp_path, "{not json").get("/api/scout").json()["available"] is False


def test_scout_needs_a_signed_in_viewer(factory, github, clock, tmp_path):
    a = api(factory, github, clock, tmp_path, INDEX, token="wrong")
    assert a.get("/api/scout").status_code == 401


def test_default_index_is_the_committed_knowledge_store():
    assert SCOUT_INDEX.parts[-4:] == ("docs", "discovery", "scout", "index.json")
