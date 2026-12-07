"""Command -> durable queue -> GitHub issue mapping -> worker -> status, with RBAC,
redaction, kill switch, budget guard and audit. Zero paid AI, no network."""

from __future__ import annotations

import base64
import hashlib

import pytest
from sqlalchemy import select

from axar_build import adapters, auth, gateway, queue, worker
from axar_build.models import AppendOnlyViolation, AuditEvent, Task


def actions(factory, key=None):
    with factory() as s:
        q = select(AuditEvent.action).order_by(AuditEvent.id)
        if key:
            q = q.where(AuditEvent.task_key == key)
        return list(s.scalars(q))


def test_command_becomes_a_durable_task_mapped_to_a_dry_run_issue(operator, github, factory):
    r = operator.command("Lisa kassasse lisandid ja köögimärkused", project="axar-pos")
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["key"] == "AXB-0001" and t["state"] == "READY"
    assert t["github"] == {"mode": "dry_run", "issue": -1}
    assert github.sent[0]["title"].startswith("[AXB-0001] Lisa kassasse") and github.sent[0]["labels"] == ["axar-build"]
    assert operator.command("Teine").json()["key"] == "AXB-0002"
    assert actions(factory, "AXB-0001") == ["command.received", "github.mapped"]


def test_same_idempotency_key_returns_the_same_task_and_a_changed_body_conflicts(operator, github):
    a = operator.command("Tee X/Z", key="k-0000001")
    b = operator.command("Tee X/Z", key="k-0000001")
    assert a.status_code == 201 and b.status_code == 200 and a.json()["key"] == b.json()["key"]
    assert len(github.sent) == 1                                    # no second issue
    c = operator.command("Tee midagi muud", key="k-0000001")
    assert c.status_code == 409 and c.json()["error"] == "idempotency_conflict"


def test_secrets_are_redacted_before_storage_github_and_display(operator, github, factory):
    fake_gh = "ghp" + "_" + "Q" * 36                  # built at runtime: no token-shaped literal in the repo
    fake_ant = "sk" + "-ant-" + "z" * 20
    text = f"Ühenda repo, token {fake_gh} ja password=hunter2 ning {fake_ant}"
    t = operator.command(text).json()
    stored = t["command"]["text"]
    assert "ghp_" not in stored and "hunter2" not in stored and "sk-ant" not in stored
    assert stored.count("[REDACTED]") == 3 and t["command"]["redactions"] == 3
    assert "ghp_" not in github.sent[0]["body"] and "hunter2" not in github.sent[0]["body"]
    assert "secret.redacted" in actions(factory, t["key"])


def test_attachments_are_stored_with_hash_and_size_limits_hold(operator):
    data = b"menu.csv\nKOHV;2.50\n"
    t = operator.command("Impordi menüü", attachments=[
        {"name": "menu.csv", "content_type": "text/csv", "data_base64": base64.b64encode(data).decode()}]).json()
    a = t["command"]["attachments"][0]
    assert a["size"] == len(data) and a["sha256"] == hashlib.sha256(data).hexdigest()
    big = base64.b64encode(b"x" * 1_000_001).decode()
    r = operator.command("liiga suur", attachments=[{"name": "big.bin", "data_base64": big}])
    assert r.status_code == 400 and r.json()["error"] == "attachment_too_large"
    r = operator.command("vigane", attachments=[{"name": "x", "data_base64": "@@@"}])
    assert r.status_code == 400 and r.json()["error"] == "bad_attachment"


def test_dependencies_block_leasing_until_done_and_cycles_are_refused(operator, factory, clock):
    a = operator.command("Lisandid").json()["key"]
    b = operator.command("Soodustused", depends_on=[a]).json()["key"]
    assert operator.get(f"/api/tasks/{b}").json()["blocked_by"] == [a]
    r = operator.post(f"/api/tasks/{a}/dependencies", {"depends_on": b})
    assert r.status_code == 400 and r.json()["error"] == "dependency_cycle"
    with factory() as s:
        first = queue.lease_next(s, clock(), "w1")
        assert first.key == a
        assert queue.lease_next(s, clock(), "w2") is None              # b waits for a
        queue.complete(s, clock(), "w1", a, {"simulated": True})
        assert queue.lease_next(s, clock(), "w2").key == b
        s.commit()


def test_lease_expiry_retries_and_stops_after_max_attempts(operator, factory, clock):
    key = operator.command("Katkine töö").json()["key"]
    with factory() as s:
        for attempt in (1, 2, 3):
            t = queue.lease_next(s, clock(), f"w{attempt}")
            assert t.key == key and t.attempts == attempt
            clock.tick(minutes=11)                                     # worker vanished: lease expires
        assert queue.lease_next(s, clock(), "w4") is None
        assert queue.task_by_key(s, key).state == "FAILED"
        s.commit()
    assert actions(factory, key).count("lease.expired") == 3


def test_a_worker_without_the_lease_cannot_complete_and_fail_is_bounded(operator, factory, clock):
    key = operator.command("Töö").json()["key"]
    with factory() as s:
        queue.lease_next(s, clock(), "w1")
        with pytest.raises(queue.Conflict):
            queue.complete(s, clock(), "intruder", key, {})
        queue.fail(s, clock(), "w1", key, "pytest punane, token=abc123")
        assert queue.task_by_key(s, key).state == "READY"
        s.commit()
    with factory() as s:
        ev = s.scalars(select(AuditEvent).where(AuditEvent.action == "task.failed_attempt")).one()
        assert "abc123" not in ev.detail["error"]


def test_kill_switch_stops_leasing_and_the_worker_and_needs_a_reason(owner, operator, factory, clock):
    operator.command("Töö")
    r = owner.put("/api/control/stop", {"stopped": True, "reason": ""})
    assert r.status_code == 400 and r.json()["error"] == "reason_required"
    assert owner.put("/api/control/stop", {"stopped": True, "reason": "ülevaatus"}).json()["stopped"] is True
    assert worker.run_once(factory, "w1", clock)["status"] == "stopped"
    st = owner.get("/api/status").json()
    assert all(m["state"] == "stopped" for m in st["models"])
    assert operator.post("/api/worker/run-once").json()["status"] == "stopped"
    owner.put("/api/control/stop", {"stopped": False})
    assert worker.run_once(factory, "w1", clock)["status"] == "done"


def test_end_to_end_command_queue_worker_status_is_labelled_simulated(operator, viewer, factory, clock):
    key = operator.command("Raamatupidamise eksport ja kaardi tagastus; ära deploy").json()["key"]
    r = worker.run_once(factory, "mock@ci", clock)
    assert r == {"status": "done", "task": key}
    t = viewer.get(f"/api/tasks/{key}").json()
    assert t["state"] == "HANDOFF" and t["simulated"] is True and t["branch"] == "claude/axb-0001"
    assert t["result"]["adapter"] == "mock-local" and set(t["result"]["areas"]) >= {"books", "payments"}
    assert t["result"]["risk"] == "high" and t["result"]["needs_owner_gate"] == ["deploy"]
    st = viewer.get("/api/status").json()
    assert st["counts"] == {"HANDOFF": 1}
    assert st["workers"][0]["worker_id"] == "mock@ci" and st["workers"][0]["alive"] is True
    clock.tick(minutes=5)
    assert viewer.get("/api/status").json()["workers"][0]["alive"] is False
    assert worker.run_once(factory, "mock@ci", clock) == {"status": "idle"}
    assert actions(factory, key) == ["command.received", "github.mapped", "task.leased", "model.call",
                                   "task.handoff"]
    calls = viewer.get(f"/api/tasks/{key}").json()["model_calls"]
    assert [(c["model"], c["purpose"], c["cost_cents"], c["simulated"]) for c in calls] == [
        ("mock-local", "classify", 0, True)]


def test_model_connections_report_actual_state_and_paid_calls_need_budget():
    states = {m["name"]: m["state"] for m in gateway.connection_states(0, False, env={})}
    assert states == {"mock-local": "ready", "ollama": "not_configured", "claude": "not_configured",
                      "gemini": "not_configured", "openai": "not_configured"}
    env = {"AXAR_BUILD_ANTHROPIC_KEY": "x", "AXAR_BUILD_OLLAMA_URL": "http://127.0.0.1:11434",
           "AXAR_BUILD_OLLAMA_MODEL": "m", "AXAR_BUILD_CLAUDE_MODEL": "m"}
    states = {m["name"]: m["state"] for m in gateway.connection_states(500, False, env=env)}
    assert states["claude"] == "no_price"                         # never guesses a price
    env["AXAR_BUILD_PRICE_CLAUDE"] = "300,1500"
    states = {m["name"]: m["state"] for m in gateway.connection_states(0, False, env=env)}
    assert states["claude"] == "disabled"                         # key present but budget 0
    assert states["ollama"] == "transport_disabled"               # never claimed as connected
    states = {m["name"]: m["state"] for m in gateway.connection_states(500, False, env=env)}
    assert states["claude"] == "transport_disabled"               # this build makes no external calls
    # the API never returns a credential value
    assert "x" not in str([m["reason"] for m in gateway.connection_states(0, False, env=env)]).split()


def test_rbac_viewer_reads_operator_acts_owner_controls_and_refusals_are_audited(owner, operator, viewer, client,
                                                                                  factory):
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/status", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert viewer.get("/api/status").status_code == 200
    assert viewer.command("ei tohi").status_code == 403
    assert operator.put("/api/control/budget", {"budget_cents": 100}).status_code == 403
    assert operator.put("/api/control/stop", {"stopped": True, "reason": "x"}).status_code == 403
    key = operator.command("Töö").json()["key"]
    assert operator.post(f"/api/tasks/{key}/approvals", {"gate": "merge", "decision": "approved"}).status_code == 403
    assert owner.put("/api/control/budget", {"budget_cents": 2500}).json()["budget_cents"] == 2500
    assert actions(factory).count("access.refused") == 4


def test_approval_is_recorded_once_and_does_nothing_else(owner, operator, factory):
    key = operator.command("Ühenda PR").json()["key"]
    r = owner.post(f"/api/tasks/{key}/approvals", {"gate": "deploy", "decision": "approved", "note": "ok"})
    assert r.status_code == 201 and r.json()["approvals"] == [
        {"gate": "deploy", "decision": "approved", "by": "owner", "note": "ok"}]
    assert r.json()["state"] == "READY"                                # approval does not move or merge anything
    again = owner.post(f"/api/tasks/{key}/approvals", {"gate": "deploy", "decision": "rejected"})
    assert again.status_code == 409
    with factory() as s:
        ev = s.scalars(select(AuditEvent).where(AuditEvent.action == "approval.approved")).one()
        assert "nothing is merged" in ev.detail["effect"]


def test_cancel_and_audit_log_and_append_only(operator, viewer, factory):
    key = operator.command("Tühista mind").json()["key"]
    assert operator.post(f"/api/tasks/{key}/cancel", {"reason": "vale"}).json()["state"] == "CANCELLED"
    assert operator.post(f"/api/tasks/{key}/cancel", {"reason": "uuesti"}).status_code == 409
    assert viewer.get("/api/audit").json()[0]["action"] == "task.cancelled"
    with factory() as s:
        ev = s.scalars(select(AuditEvent)).first()
        ev.action = "tampered"
        with pytest.raises(AppendOnlyViolation):
            s.flush()


def test_live_github_mapper_posts_redacted_issue_and_a_failure_keeps_the_task(factory, clock):
    calls = []

    def transport(method, url, headers, body):
        calls.append((method, url, body))
        return 201, {"number": 321}

    m = adapters.RestGitHub("Erkki144/axar-network", "t0ken", transport)
    with factory() as s:
        t, _ = queue.submit_command(s, m, now=clock(), author="owner", project="axar-pos",
                                    text="Tee see, password=hunter2", idempotency_key="live-0001")
        assert (t.github_mode, t.github_issue) == ("live", 321)
        assert calls[0][1] == "https://api.github.com/repos/Erkki144/axar-network/issues"
        assert "hunter2" not in calls[0][2]["body"]

        def broken(*_a):
            return 403, {}
        t2, _ = queue.submit_command(s, adapters.RestGitHub("Erkki144/axar-network", "t", broken), now=clock(),
                                     author="owner", project="axar-pos", text="Teine", idempotency_key="live-0002")
        assert t2.github_issue is None and t2.state == "READY"
        s.commit()
    assert "github.failed" in actions(factory, t2.key)
    with pytest.raises(ValueError):
        adapters.RestGitHub("not a repo", "t")


def test_github_live_mode_needs_flag_token_and_repo():
    assert adapters.github_from_env({}).mode == "dry_run"
    assert adapters.github_from_env({"AXAR_BUILD_GITHUB_TOKEN": "t", "AXAR_BUILD_GITHUB_REPO": "a/b"}).mode == "dry_run"
    assert adapters.github_from_env({"AXAR_BUILD_GITHUB_LIVE": "1", "AXAR_BUILD_GITHUB_TOKEN": "t",
                                     "AXAR_BUILD_GITHUB_REPO": "a/b"}).mode == "live"


def test_configured_tokens_are_hashes_and_dev_tokens_need_dev_mode():
    digest = hashlib.sha256(b"s3cret-owner").hexdigest()
    env = {"AXAR_BUILD_TOKENS": f"erkki:owner:{digest}"}
    assert auth.resolve("s3cret-owner", env) == auth.Who("erkki", "owner")
    assert auth.resolve("dev-owner", env) is None
    assert auth.resolve("dev-owner", {"AXAR_BUILD_DEV": "1"}).role == "owner"


def test_the_control_plane_refuses_the_pos_database():
    from axar_build.db import make_session_factory
    with pytest.raises(RuntimeError):
        make_session_factory("sqlite:///./axar_pos.db")


def test_page_and_assets_are_served(client):
    assert "AXAR CONTROL CENTER" in client.get("/").text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/health").json() == {"ok": True}


def test_two_workers_cannot_hold_the_same_task(operator, factory, clock):
    operator.command("Üks töö")
    with factory() as s1, factory() as s2:
        a = queue.lease_next(s1, clock(), "w1")
        s1.commit()
        assert a is not None
        assert queue.lease_next(s2, clock(), "w2") is None
    with factory() as s:
        assert s.scalar(select(Task.lease_owner)) == "w1"


@pytest.mark.skipif(not __import__("os").environ.get("AXAR_BUILD_TEST_PG"), reason="needs PostgreSQL row locks")
def test_postgres_concurrent_lease_skips_the_locked_row(operator, factory, clock):
    operator.command("A")
    operator.command("B")
    with factory() as s1, factory() as s2:
        a = queue.lease_next(s1, clock(), "w1")           # holds a row lock until commit
        b = queue.lease_next(s2, clock(), "w2")           # must not block, must not take the same task
        assert a.key == "AXB-0001" and b.key == "AXB-0002"
        s1.commit()
        s2.commit()
