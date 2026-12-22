"""Fail unless every check run and commit status on a commit is green.

Usage: check_green.py OWNER/REPO SHA   (uses the gh CLI and GH_TOKEN)
Ignores the production workflow's own jobs. Requires at least one check.
"""
from __future__ import annotations

import json
import subprocess  # nosec B404 - fixed gh CLI calls, no shell
import sys

OWN_JOBS = {"production-verify", "production-deploy"}
GREEN = {"success", "skipped", "neutral"}


def gh(path: str) -> dict:
    out = subprocess.run(["gh", "api", path], check=True, capture_output=True, text=True)  # nosec B603 B607
    return json.loads(out.stdout)


def check_runs(repo: str, sha: str) -> list[dict]:
    runs, page = [], 1
    while True:
        data = gh(f"repos/{repo}/commits/{sha}/check-runs?per_page=100&page={page}")
        runs += data["check_runs"]
        if len(data["check_runs"]) < 100:
            return runs
        page += 1


def problems(runs: list[dict], statuses: list[dict]) -> list[str]:
    bad = []
    seen = 0
    for r in runs:
        if r["name"] in OWN_JOBS:
            continue
        seen += 1
        if r["status"] != "completed":
            bad.append(f"{r['name']}: {r['status']}")
        elif r["conclusion"] not in GREEN:
            bad.append(f"{r['name']}: {r['conclusion']}")
    for s in statuses:
        seen += 1
        if s["state"] != "success":
            bad.append(f"{s['context']}: {s['state']}")
    if not seen:
        bad.append("no checks found on this commit")
    return bad


def main(repo: str, sha: str) -> int:
    runs = check_runs(repo, sha)
    statuses = gh(f"repos/{repo}/commits/{sha}/status?per_page=100")["statuses"]
    bad = problems(runs, statuses)
    for b in bad:
        print(f"::error::{b}")
    if not bad:
        print(f"{len(runs)} check runs and {len(statuses)} statuses green on {sha}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
