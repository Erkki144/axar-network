"""Read-only full-candidate CI evidence for PRIME / AXAR BUILD.

A successful workflow is not proof that its jobs ran. Require each named job,
for one PR, head AND base SHA, in the latest matching workflow run/attempt.
This tool never dispatches, approves, merges, executes PR code or calls AI.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from urllib.parse import urlencode

WORKFLOWS = {
    "axar-pos": ("changes", "numbering", "test", "test-postgres", "browser-e2e", "dependency-audit"),
    "axar-build": ("changes", "build-test", "build-e2e"),
    "axar-scout": ("changes", "scout-test (ubuntu-24.04)", "scout-test (windows-2025)", "self-scan"),
    "security": ("secret-scan", "sast-python", "deploy-policy"),
}
SHA = re.compile(r"[0-9a-f]{40}\Z")
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
BAD = {"failure", "cancelled", "timed_out", "action_required", "startup_failure", "stale"}


class EvidenceError(RuntimeError):
    pass


def identity(pr, repo, number):
    head, base = pr["head"], pr["base"]
    if (pr["number"] != number or pr["state"] != "open"
            or head["repo"]["full_name"].lower() != repo.lower()
            or base["repo"]["full_name"].lower() != repo.lower()
            or not SHA.fullmatch(head["sha"]) or not SHA.fullmatch(base["sha"])):
        raise EvidenceError("expected an open same-repository PR with full head/base SHAs")
    return {"repo": repo, "pr": number, "head_sha": head["sha"], "base_sha": base["sha"],
            "head_ref": head["ref"], "base_ref": base["ref"]}


def run_context(run, target):
    """Return match, other, or unknown. Unknown evidence cannot pass."""
    if run.get("head_sha") != target["head_sha"] or run.get("event") != "pull_request":
        return "other"
    refs = run.get("pull_requests") or []
    if not refs:
        return "unknown"
    for pr in refs:
        if pr.get("number") != target["pr"]:
            continue
        head, base = pr.get("head") or {}, pr.get("base") or {}
        if not all((head.get("sha"), base.get("sha"), head.get("ref"), base.get("ref"))):
            return "unknown"
        if (head["sha"], base["sha"], head["ref"], base["ref"]) == (
                target["head_sha"], target["base_sha"], target["head_ref"], target["base_ref"]):
            return "match"
    return "other"


def job_state(job):
    if job is None:
        return "missing"
    if job.get("status") != "completed":
        return "pending"
    result = job.get("conclusion")
    if result == "success":
        return "passed"
    if result in BAD:
        return "failed"
    if result in ("skipped", "neutral"):
        return "not_run"
    return "unknown"


def lane_report(name, required, target, runs, get_jobs):
    path = f".github/workflows/{name}.yml"
    candidates = [r for r in runs if r.get("path") == path and run_context(r, target) != "other"]
    report = {"workflow": name, "run_id": None, "attempt": None,
              "jobs": {n: "missing" for n in required}, "state": "missing"}
    if not candidates:
        return report
    # run_number grows within one workflow; a retry shares the run id/number.
    run = max(candidates, key=lambda r: (r["run_number"], r["id"]))
    report.update(run_id=run["id"], attempt=run.get("run_attempt"))
    if run_context(run, target) != "match" or not isinstance(run.get("run_attempt"), int) or run["run_attempt"] < 1:
        report["state"] = "unverified_context"
        return report
    jobs = get_jobs(run["id"], run["run_attempt"])
    selected = {}
    for j in jobs:
        n = j.get("name")
        if j.get("run_id") != run["id"] or j.get("run_attempt") != run["run_attempt"]:
            report["state"] = "unverified_attempt"
            return report
        if n in selected:
            report["state"] = "ambiguous_jobs"
            return report
        selected[n] = j
    report["jobs"] = {n: job_state(selected.get(n)) for n in required}
    states = set(report["jobs"].values())
    if "failed" in states or run.get("conclusion") in BAD:
        report["state"] = "failed"
    elif run.get("status") != "completed" or "pending" in states:
        report["state"] = "pending"
    elif states == {"passed"} and run.get("conclusion") == "success":
        report["state"] = "passed"
    elif "not_run" in states:
        report["state"] = "not_run"
    else:
        report["state"] = "incomplete"
    return report


def assess(target, runs, get_jobs):
    lanes = [lane_report(name, jobs, target, runs, get_jobs) for name, jobs in WORKFLOWS.items()]
    failed = [r["workflow"] for r in lanes if r["state"] == "failed"]
    waiting = [r["workflow"] for r in lanes if r["state"] != "passed"]
    if failed:
        action = "INVESTIGATE_FAILED_LANES"
    elif waiting:
        action = "WAIT_FOR_FULL_EVIDENCE"
    else:
        action = "READY_FOR_INDEPENDENT_REVIEW"
    return {**target, "action": action, "failed_lanes": failed, "outstanding_lanes": waiting,
            "lanes": lanes, "release_approved": False}


def gh_get(endpoint):
    # Fixed hostname, explicit GET and argument vector, never a shell or a token in argv.
    try:
        p = subprocess.run(["gh", "api", "--hostname", "github.com", "--method", "GET", endpoint],
                           check=True, capture_output=True, text=True, timeout=30)
        return json.loads(p.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        # Do not echo gh stderr or env: may contain credentials, private URLs or data.
        raise EvidenceError("GitHub read failed; evidence unavailable") from exc


def pages(get, endpoint, key, **params):
    result = []
    for page in range(1, 11):
        data = get(endpoint + "?" + urlencode({**params, "per_page": 100, "page": page}))
        batch = data[key]
        if not isinstance(batch, list) or not isinstance(data.get("total_count"), int):
            raise EvidenceError("unexpected GitHub list response")
        result.extend(batch)
        if len(result) >= data["total_count"] and len(batch) < 100:
            if len(result) != data["total_count"]:
                raise EvidenceError("GitHub list changed during pagination")
            return result
        if len(result) == data["total_count"]:
            return result
        if not batch:
            break
    raise EvidenceError("incomplete GitHub pagination; evidence withheld")


def inspect(repo, number, get=gh_get):
    if not REPO.fullmatch(repo) or number < 1:
        raise EvidenceError("invalid repository or PR")
    root = f"repos/{repo}"
    pr_path = f"{root}/pulls/{number}"
    target = identity(get(pr_path), repo, number)
    run_path = f"{root}/actions/runs"
    query = {"head_sha": target["head_sha"], "event": "pull_request"}
    runs = pages(get, run_path, "workflow_runs", **query)

    def get_jobs(run_id, attempt):
        return pages(get, f"{root}/actions/runs/{int(run_id)}/attempts/{int(attempt)}/jobs", "jobs")

    report = assess(target, runs, get_jobs)
    # Do not issue a green verdict on a moved base/head or a newly started rerun.
    if identity(get(pr_path), repo, number) != target:
        raise EvidenceError("PR head or base changed while checking; repeat")
    def fingerprint(items):
        return sorted((r["id"], r.get("run_attempt"), r.get("status"), r.get("conclusion") or "") for r in items)
    if fingerprint(pages(get, run_path, "workflow_runs", **query)) != fingerprint(runs):
        raise EvidenceError("workflow runs changed while checking; repeat")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", required=True)
    parser.add_argument("--pr", required=True, type=int)
    args = parser.parse_args(argv)
    try:
        report = inspect(args.repo, args.pr)
    except (EvidenceError, KeyError, TypeError, ValueError) as exc:
        print(json.dumps({"action": "EVIDENCE_UNAVAILABLE", "release_approved": False,
                          "error": str(exc) if isinstance(exc, EvidenceError) else "invalid response"}))
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["action"] == "READY_FOR_INDEPENDENT_REVIEW" else 1


if __name__ == "__main__":
    sys.exit(main())
