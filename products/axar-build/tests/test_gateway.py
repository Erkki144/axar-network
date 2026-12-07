"""Model gateway: provider adapters against recorded responses, budget reservation, paid-model approval,
review independence, redaction. No test touches the network: the transport is a recorder."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from axar_build import gateway
from axar_build.api import create_app
from axar_build.models import Control, ModelCall

from conftest import Api

KEY = "fake-" + "k" * 12           # built at runtime; not a credential

RECORDED = {
    "api.anthropic.com": {"model": "m", "content": [{"type": "text", "text": "tehtud"}],
                          "usage": {"input_tokens": 1000, "output_tokens": 2000}},
    "api.openai.com": {"model": "m", "choices": [{"message": {"content": "ülevaade ok"}}],
                       "usage": {"prompt_tokens": 1000, "completion_tokens": 2000}},
    "generativelanguage.googleapis.com": {"candidates": [{"content": {"parts": [{"text": "arhitektuur ok"}]}}],
                                          "usageMetadata": {"promptTokenCount": 1000,
                                                            "candidatesTokenCount": 2000}},
    "127.0.0.1": {"model": "m", "message": {"content": "pos"}, "prompt_eval_count": 10, "eval_count": 3},
}


class Recorder:
    def __init__(self, status=200):
        self.sent, self.status = [], status

    def __call__(self, method, url, headers, body):
        self.sent.append({"url": url, "headers": headers, "body": body})
        host = url.split("/")[2].split(":")[0]
        return self.status, RECORDED[host]


def full_env(**extra):
    env = {"AXAR_BUILD_DEV": "1", "AXAR_BUILD_OLLAMA_URL": "http://127.0.0.1:11434"}
    for name, key_env in (("CLAUDE", "AXAR_BUILD_ANTHROPIC_KEY"), ("GEMINI", "AXAR_BUILD_GEMINI_KEY"),
                          ("OPENAI", "AXAR_BUILD_OPENAI_KEY")):
        env[key_env] = KEY
        env[f"AXAR_BUILD_{name}_MODEL"] = "m"
        env[f"AXAR_BUILD_PRICE_{name}"] = "300,1500"     # test numbers, cents per million tokens
    env["AXAR_BUILD_OLLAMA_MODEL"] = "m"
    env.update(extra)
    return env


@pytest.fixture
def rec():
    return Recorder()


@pytest.fixture
def live(factory, github, clock, rec):
    c = TestClient(create_app(factory, github, clock, env=full_env(), model_transport=rec))
    return Api(c, "dev-owner"), Api(c, "dev-operator")


def budget(owner, cents):
    assert owner.put("/api/control/budget", {"budget_cents": cents}).status_code == 200


def approve_paid(owner, key):
    assert owner.post(f"/api/tasks/{key}/approvals", {"gate": "paid_model", "decision": "approved"}).status_code == 201


@pytest.mark.parametrize("model,host,text", [
    ("claude", "api.anthropic.com", "tehtud"),
    ("openai", "api.openai.com", "ülevaade ok"),
    ("gemini", "generativelanguage.googleapis.com", "arhitektuur ok"),
])
def test_each_paid_provider_formats_and_parses_and_charges_real_cost(live, rec, factory, model, host, text):
    owner, op = live
    key = op.command("Kassa soodustus").json()["key"]
    budget(owner, 100)
    approve_paid(owner, key)
    r = op.post(f"/api/tasks/{key}/model-calls", {"purpose": "review", "prompt": "Vaata üle", "model": model,
                                                  "max_output_tokens": 4000})
    assert r.status_code == 201, r.text
    assert r.json()["text"] == text
    call = r.json()["call"]
    # reserved worst case: ceil((ceil(9/3)+50)*300 + 4000*1500) / 1e6) = 7; actual 1000*300+2000*1500 -> 4
    assert (call["reserved_cents"], call["cost_cents"], call["status"], call["simulated"]) == (7, 4, "ok", False)
    assert owner.get("/api/status").json()["control"]["spent_cents"] == 4
    sent = rec.sent[0]
    assert sent["url"].startswith(f"https://{host}/")
    assert KEY in str(sent["headers"]) and KEY not in str(owner.get(f"/api/tasks/{key}").json())


def test_paid_call_needs_this_tasks_paid_model_approval_and_a_budget(live, rec):
    owner, op = live
    key = op.command("Töö").json()["key"]
    body = {"purpose": "implement", "prompt": "Tee", "model": "claude"}
    r = op.post(f"/api/tasks/{key}/model-calls", body)
    assert r.status_code == 409 and r.json()["error"] == "disabled"              # budget 0
    budget(owner, 100)
    r = op.post(f"/api/tasks/{key}/model-calls", body)
    assert r.json()["error"] == "needs_paid_model_approval"
    other = op.command("Teine").json()["key"]
    approve_paid(owner, other)                                                    # approval elsewhere: no
    assert op.post(f"/api/tasks/{key}/model-calls", body).json()["error"] == "needs_paid_model_approval"
    assert owner.post(f"/api/tasks/{key}/approvals", {"gate": "paid_model", "decision": "rejected"}).status_code == 201
    assert op.post(f"/api/tasks/{key}/model-calls", body).json()["error"] == "needs_paid_model_approval"
    assert rec.sent == []                                                         # nothing ever left
    calls = owner.get(f"/api/tasks/{key}").json()["model_calls"]
    assert [c["status"] for c in calls] == ["refused"] * 4


def test_budget_reservation_refuses_a_call_that_could_overspend(live, rec):
    owner, op = live
    key = op.command("Töö").json()["key"]
    budget(owner, 10)
    approve_paid(owner, key)
    body = {"purpose": "implement", "prompt": "Tee", "model": "claude", "max_output_tokens": 4000}
    assert op.post(f"/api/tasks/{key}/model-calls", body).status_code == 201       # reserve 7, spend 4
    assert op.post(f"/api/tasks/{key}/model-calls", body).json()["error"] == "budget_exceeded"  # 4+7 > 10
    assert len(rec.sent) == 1
    body["max_output_tokens"] = 1000                                               # reserve 2 fits
    assert op.post(f"/api/tasks/{key}/model-calls", body).status_code == 201
    assert owner.get("/api/status").json()["control"]["spent_cents"] == 8


def test_failed_call_keeps_its_reservation_and_is_recorded(factory, github, clock):
    rec = Recorder(status=500)
    c = TestClient(create_app(factory, github, clock, env=full_env(), model_transport=rec))
    owner, op = Api(c, "dev-owner"), Api(c, "dev-operator")
    key = op.command("Töö").json()["key"]
    budget(owner, 100)
    approve_paid(owner, key)
    r = op.post(f"/api/tasks/{key}/model-calls", {"purpose": "implement", "prompt": "Tee", "model": "claude",
                                                  "max_output_tokens": 4000})
    assert r.status_code == 502 and r.json()["error"] == "call_failed"
    assert owner.get("/api/status").json()["control"]["spent_cents"] == 7
    assert owner.get(f"/api/tasks/{key}").json()["model_calls"][0]["status"] == "failed"


def test_prompt_is_redacted_before_sending_and_only_its_hash_is_stored(live, rec, factory):
    owner, op = live
    key = op.command("Töö").json()["key"]
    secret = "ghp_" + "a" * 30
    r = op.post(f"/api/tasks/{key}/model-calls", {"purpose": "classify", "prompt": f"võti {secret}",
                                                  "model": "ollama"})
    assert r.status_code == 201 and r.json()["call"]["redactions"] == 1 and r.json()["call"]["cost_cents"] == 0
    assert secret not in str(rec.sent)
    with factory() as s:
        row = s.scalars(select(ModelCall)).one()
        assert len(row.prompt_sha256) == 64 and secret not in str(row.__dict__)


def test_review_never_goes_to_the_model_that_implemented_the_task(live, rec):
    owner, op = live
    key = op.command("Töö").json()["key"]
    budget(owner, 100)
    approve_paid(owner, key)
    assert op.get(f"/api/models/route?purpose=review&task={key}").json()["model"] == "gemini"
    assert op.post(f"/api/tasks/{key}/model-calls", {"purpose": "implement", "prompt": "Tee",
                                                     "model": "gemini"}).status_code == 201
    route = op.get(f"/api/models/route?purpose=review&task={key}").json()
    assert route["model"] == "openai" and route["tried"][0]["state"] == "excluded"
    r = op.post(f"/api/tasks/{key}/model-calls", {"purpose": "review", "prompt": "Vaata"})   # routed
    assert r.json()["call"]["model"] == "openai"


def test_default_build_has_no_transport_so_routing_falls_back_to_mock(owner, operator):
    st = {m["name"]: m["state"] for m in owner.get("/api/status").json()["models"]}
    assert st["mock-local"] == "ready" and st["claude"] == "not_configured"
    key = operator.command("Kassa").json()["key"]
    r = operator.post(f"/api/tasks/{key}/model-calls", {"purpose": "classify", "prompt": "kassa müük"})
    assert r.status_code == 201 and r.json()["call"]["model"] == "mock-local" and r.json()["call"]["simulated"]
    r = operator.post(f"/api/tasks/{key}/model-calls", {"purpose": "implement", "prompt": "Tee"})
    assert r.status_code == 409 and r.json()["error"] == "no_ready_model"


def test_keys_without_a_transport_are_reported_but_never_called(factory, github, clock):
    c = TestClient(create_app(factory, github, clock, env=full_env()))
    owner, op = Api(c, "dev-owner"), Api(c, "dev-operator")
    budget(owner, 100)
    st = {m["name"]: m["state"] for m in owner.get("/api/status").json()["models"]}
    assert st["claude"] == st["gemini"] == st["openai"] == st["ollama"] == "transport_disabled"
    key = op.command("Töö").json()["key"]
    approve_paid(owner, key)
    r = op.post(f"/api/tasks/{key}/model-calls", {"purpose": "implement", "prompt": "Tee", "model": "claude"})
    assert r.json()["error"] == "transport_disabled"


def test_kill_switch_refuses_every_model_including_mock(live, rec):
    owner, op = live
    key = op.command("Töö").json()["key"]
    owner.put("/api/control/stop", {"stopped": True, "reason": "test"})
    r = op.post(f"/api/tasks/{key}/model-calls", {"purpose": "classify", "prompt": "x", "model": "mock-local"})
    assert r.json()["error"] == "stopped"
    assert rec.sent == []


def test_ollama_must_be_local(factory, github, clock):
    rec = Recorder()
    env = full_env(AXAR_BUILD_OLLAMA_URL="http://example.com:11434")
    c = TestClient(create_app(factory, github, clock, env=env, model_transport=rec))
    op = Api(c, "dev-operator")
    key = op.command("Töö").json()["key"]
    r = op.post(f"/api/tasks/{key}/model-calls", {"purpose": "classify", "prompt": "x", "model": "ollama"})
    assert r.json()["error"] == "ollama_not_local" and rec.sent == []


def test_viewer_cannot_call_models_and_unknown_model_is_refused(live, viewer):
    owner, op = live
    key = op.command("Töö").json()["key"]
    assert viewer.post(f"/api/tasks/{key}/model-calls", {"purpose": "classify", "prompt": "x"}).status_code == 403
    r = op.post(f"/api/tasks/{key}/model-calls", {"purpose": "classify", "prompt": "x", "model": "gpt-x"})
    assert r.json()["error"] == "unknown_model"


def test_price_must_be_set_by_the_owner_never_guessed():
    env = full_env()
    del env["AXAR_BUILD_PRICE_CLAUDE"]
    assert gateway.state_of("claude", env, 100, False, True)[0] == "no_price"
    assert gateway.cost_cents((300, 1500), 1000, 2000) == 4


def test_spend_is_never_lost_under_reservation(live, factory):
    owner, op = live
    key = op.command("Töö").json()["key"]
    budget(owner, 50)
    approve_paid(owner, key)
    for _ in range(3):
        op.post(f"/api/tasks/{key}/model-calls", {"purpose": "implement", "prompt": "Tee", "model": "claude"})
    with factory() as s:
        total = sum(r.cost_cents for r in s.scalars(select(ModelCall)))
        assert s.get(Control, 1).spent_cents == total
