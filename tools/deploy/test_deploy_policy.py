import json
import shutil
from pathlib import Path

import check_green
import check_policy

ROOT = Path(__file__).resolve().parents[2]


def test_repository_satisfies_policy():
    assert check_policy.main([]) == 0


def test_automatic_main_deploys_must_stay_off():
    assert check_policy.vercel_problems({}) != []
    assert check_policy.vercel_problems({"git": {"deploymentEnabled": {"main": True}}}) != []
    assert check_policy.vercel_problems({"git": {"deploymentEnabled": {"main": False}}}) == []


def test_ignore_command_skips_non_website_changes():
    cmd = json.loads((ROOT / "vercel.json").read_text())["ignoreCommand"]
    paths = cmd.split(" -- ", 1)[1].split()
    assert "src" in paths and "package.json" in paths
    assert not {"products", "docs", "tools", ".github"} & set(paths)


def _copy(tmp_path):
    dst = tmp_path / "wf"
    shutil.copytree(ROOT / ".github" / "workflows", dst)
    return dst


def test_other_workflow_may_not_deploy_to_production(tmp_path):
    wf = _copy(tmp_path)
    (wf / "sneaky.yml").write_text("on: push\njobs:\n  x:\n    steps:\n      - run: npx vercel deploy --prod\n")
    assert any("sneaky.yml" in p for p in check_policy.workflow_problems(wf))


def test_production_workflow_must_be_manual_and_gated(tmp_path):
    wf = _copy(tmp_path)
    prod = wf / check_policy.PROD_WORKFLOW
    text = prod.read_text()
    prod.write_text(text.replace("  workflow_dispatch:\n", "  push:\n    branches: [main]\n  workflow_dispatch:\n"))
    assert any("workflow_dispatch" in p for p in check_policy.workflow_problems(wf))
    prod.write_text(text.replace("    environment:\n      name: production\n", ""))
    assert any("outside the production environment" in p for p in check_policy.workflow_problems(wf))


def run(name, status="completed", conclusion="success"):
    return {"name": name, "status": status, "conclusion": conclusion}


def test_green_requires_every_check_completed_and_green():
    assert check_green.problems([run("test"), run("build", conclusion="skipped")], []) == []
    assert check_green.problems([run("test", conclusion="failure")], []) == ["test: failure"]
    assert check_green.problems([run("test", status="in_progress", conclusion=None)], []) == ["test: in_progress"]
    assert check_green.problems([], [{"context": "ci", "state": "pending"}]) == ["ci: pending"]


def test_green_ignores_own_jobs_but_needs_some_check():
    assert check_green.problems([run("production-verify", status="in_progress")], []) == [
        "no checks found on this commit"]
