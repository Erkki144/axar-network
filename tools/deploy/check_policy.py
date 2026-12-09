"""Production-deploy policy guard (docs/deploy/README.md).

Fails if:
- vercel.json no longer turns off automatic Vercel deploys from main;
- any workflow other than deploy-production.yml deploys to Vercel production
  or uses VERCEL_TOKEN;
- deploy-production.yml stops being manual-only or stops using the
  "production" environment for the job that holds the token.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
PROD_WORKFLOW = "deploy-production.yml"
PROD_PATTERN = re.compile(r"vercel[^\n]*(--prod\b|\bpromote\b)|VERCEL_TOKEN")


def vercel_problems(cfg: dict) -> list[str]:
    enabled = (cfg.get("git") or {}).get("deploymentEnabled")
    if not isinstance(enabled, dict) or enabled.get("main") is not False:
        return ['vercel.json: git.deploymentEnabled.main must be false']
    return []


def workflow_problems(workflows: Path) -> list[str]:
    bad = []
    for wf in sorted(workflows.glob("*.y*ml")):
        if wf.name != PROD_WORKFLOW and PROD_PATTERN.search(wf.read_text(encoding="utf-8")):
            bad.append(f"{wf.name}: only {PROD_WORKFLOW} may deploy to production or use VERCEL_TOKEN")
    prod = workflows / PROD_WORKFLOW
    if not prod.exists():
        return bad + [f"{PROD_WORKFLOW} is missing"]
    doc = yaml.safe_load(prod.read_text(encoding="utf-8"))
    triggers = doc.get("on", doc.get(True))  # PyYAML reads the key `on` as True
    if not isinstance(triggers, dict) or set(triggers) != {"workflow_dispatch"}:
        bad.append(f"{PROD_WORKFLOW}: the only trigger must be workflow_dispatch")
    for name, job in (doc.get("jobs") or {}).items():
        if "VERCEL_TOKEN" in json.dumps(job):
            env = job.get("environment")
            env_name = env.get("name") if isinstance(env, dict) else env
            if env_name != "production":
                bad.append(f"{PROD_WORKFLOW}: job {name} uses VERCEL_TOKEN outside the production environment")
    return bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vercel-json", type=Path, default=ROOT / "vercel.json")
    ap.add_argument("--workflows", type=Path, default=WORKFLOWS)
    a = ap.parse_args(argv)
    bad = vercel_problems(json.loads(a.vercel_json.read_text(encoding="utf-8")))
    bad += workflow_problems(a.workflows)
    for b in bad:
        print(f"::error::{b}")
    if not bad:
        print("deploy policy ok")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
