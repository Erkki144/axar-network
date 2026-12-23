"""Real queue + ledger + local HTTP fixture. No paid or actual AI call."""
from sqlalchemy import select

from axar_build import local_worker, queue
from axar_build.models import Control, ModelCall, Task
from test_local_patch_unit import FILE, OLD, fake_ollama, repo_fixture


def run(factory, clock, tmp_path, key, *, base, enabled=True):
    repo = tmp_path / "repo"
    commit = repo_fixture(repo)
    output = tmp_path / "out"
    output.mkdir(mode=0o700)
    env = {"AXAR_BUILD_LOCAL_PATCH_ENABLED": "1" if enabled else "0", "AXAR_BUILD_OLLAMA_LOCAL_ONLY_ACK": "1",
           "AXAR_BUILD_OLLAMA_URL": base, "AXAR_BUILD_OLLAMA_MODEL": "local:7b"}
    result = local_worker.run_once(factory, task_key=key, repo=repo, commit=commit, path=FILE,
                                   output=output, env=env, now=clock)
    assert (repo / FILE).read_text() == OLD
    return result, output


def read_task(factory, key):
    with factory() as s:
        t = s.scalar(select(Task).where(Task.key == key))
        return t.state, t.branch, t.result, t.attempts


def test_local_real_patch_handoff_uses_task_and_zero_cost_ledger(factory, operator, clock, tmp_path):
    first = operator.command("another task").json()["key"]
    key = operator.command("change amount to 2").json()["key"]
    with fake_ollama() as (base, requests):
        r, out = run(factory, clock, tmp_path, key, base=base)
    assert read_task(factory, first)[0] == "READY"
    state, branch, result, attempts = read_task(factory, key)
    assert state == "HANDOFF" and branch == f"aion/{key.lower()}" and attempts == 1
    assert r["status"] == "handoff" and not result["simulated"] and not result["tests_run"]
    assert result["patch_apply_verified"] and (out / result["artifact"]).is_file()
    assert len(requests) == 1 and "change amount to 2" in requests[0][1]["messages"][-1]["content"]
    with factory() as s:
        row = s.scalars(select(ModelCall)).one()
        assert row.id == result["model_call_id"] and row.task_key == key and row.model == "ollama"
        assert row.status == "ok" and row.purpose == "implement" and row.cost_cents == 0
        assert s.get(Control, 1).spent_cents == 0


def test_disabled_worker_does_not_consume_task_or_call_model(factory, operator, clock, tmp_path):
    key = operator.command("change amount").json()["key"]
    with fake_ollama() as (base, requests):
        r, out = run(factory, clock, tmp_path, key, base=base, enabled=False)
    assert r["status"] == "disabled" and read_task(factory, key)[0] == "READY"
    assert not requests and not list(out.iterdir())


def test_cannot_take_claude_branch(factory, operator, clock, tmp_path):
    key = operator.command("change amount").json()["key"]
    with factory() as s:
        t = queue.lease_next(s, clock(), "claude")
        assert t.key == key
        queue.fail(s, clock(), "claude", key, "retry")
        s.commit()
    with fake_ollama() as (base, requests):
        r, out = run(factory, clock, tmp_path, key, base=base)
    assert r["status"] == "not_ready" and read_task(factory, key)[1].startswith("claude/")
    assert not requests and not list(out.iterdir())


def test_model_failure_retries_without_mock_worker_hijack(factory, operator, clock, tmp_path):
    key = operator.command("change amount").json()["key"]
    with fake_ollama(status=500) as (base, requests):
        r, out = run(factory, clock, tmp_path, key, base=base)
    assert r["status"] == "failed" and read_task(factory, key)[0] == "READY"
    assert len(requests) == 1 and not list(out.iterdir())
    with factory() as s:
        assert queue.lease_next(s, clock(), "mock-default") is None
        assert s.scalars(select(ModelCall)).one().status == "failed"
        assert s.get(Control, 1).spent_cents == 0


def test_kill_switch_during_model_call_no_artifact(factory, operator, clock, tmp_path):
    key = operator.command("change amount").json()["key"]
    def stop():
        with factory() as s:
            queue.set_stop(s, clock(), "owner", True, "stop while inference running")
            s.commit()
    with fake_ollama(before_reply=stop) as (base, requests):
        r, out = run(factory, clock, tmp_path, key, base=base)
    assert r["status"] == "failed" and read_task(factory, key)[0] == "READY"
    assert len(requests) == 1 and not list(out.iterdir())


def test_expired_lease_cannot_create_handoff(factory, operator, clock, tmp_path):
    key = operator.command("change amount").json()["key"]
    with fake_ollama(before_reply=lambda: clock.tick(minutes=11)) as (base, requests):
        r, out = run(factory, clock, tmp_path, key, base=base)
    assert r["status"] == "lease_lost" and read_task(factory, key)[0] == "IMPLEMENTING"
    assert not list(out.iterdir())
