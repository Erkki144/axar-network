"""Independent counterexamples for the full-candidate evidence gate (stdlib)."""
import copy
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml
from urllib.parse import urlsplit

import ci_evidence as gate

REPO = "Erkki144/axar-network"
HEAD, BASE = "a" * 40, "b" * 40
PR = {"number": 248, "state": "open",
      "head": {"sha": HEAD, "ref": "prime/integration", "repo": {"full_name": REPO}},
      "base": {"sha": BASE, "ref": "test/base", "repo": {"full_name": REPO}}}
TARGET = gate.identity(PR, REPO, 248)


def run(n, name, **overrides):
    return {"id": n, "run_number": n, "run_attempt": 1,
            "path": f".github/workflows/{name}.yml", "event": "pull_request",
            "head_sha": HEAD, "pull_requests": [copy.deepcopy(PR)],
            "status": "completed", "conclusion": "success", **overrides}


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.runs = [run(i, name) for i, name in enumerate(gate.WORKFLOWS, 1)]
        self.jobs = {r["id"]: [{"name": job, "status": "completed", "conclusion": "success",
                                "run_id": r["id"], "run_attempt": 1}
                               for job in required]
                     for r, required in zip(self.runs, gate.WORKFLOWS.values())}

    def report(self):
        return gate.assess(TARGET, self.runs, lambda rid, attempt: self.jobs[rid])

    def lane(self, name):
        return next(r for r in self.report()["lanes"] if r["workflow"] == name)

    def test_all_sixteen_jobs_are_required_and_never_approve_release(self):
        report = self.report()
        self.assertEqual(sum(len(x["jobs"]) for x in report["lanes"]), 16)
        self.assertEqual(report["action"], "READY_FOR_INDEPENDENT_REVIEW")
        self.assertFalse(report["release_approved"])

    def test_green_workflow_with_skipped_build_tests_is_not_ready(self):
        self.jobs[2][1]["conclusion"] = "skipped"
        self.jobs[2][2]["conclusion"] = "skipped"
        self.assertEqual(self.lane("axar-build")["state"], "not_run")
        self.assertEqual(self.report()["action"], "WAIT_FOR_FULL_EVIDENCE")

    def test_failed_matrix_member_routes_to_scout(self):
        self.jobs[3][2]["conclusion"] = "failure"
        self.assertEqual(self.report()["failed_lanes"], ["axar-scout"])
        self.assertEqual(self.report()["action"], "INVESTIGATE_FAILED_LANES")

    def test_missing_postgres_cannot_pass(self):
        self.jobs[1] = [j for j in self.jobs[1] if j["name"] != "test-postgres"]
        self.assertEqual(self.lane("axar-pos")["jobs"]["test-postgres"], "missing")
        self.assertEqual(self.lane("axar-pos")["state"], "incomplete")

    def test_pending_security_job_cannot_pass(self):
        self.jobs[4][1].update(status="in_progress", conclusion=None)
        self.assertEqual(self.lane("security")["state"], "pending")

    def test_cancelled_workflow_is_failure_even_if_jobs_were_green(self):
        self.runs[0]["conclusion"] = "cancelled"
        self.assertEqual(self.report()["failed_lanes"], ["axar-pos"])

    def test_old_sha_ignored(self):
        self.runs[0]["head_sha"] = "c" * 40
        self.assertEqual(self.lane("axar-pos")["state"], "missing")

    def test_same_head_different_base_cannot_count(self):
        self.runs[0]["pull_requests"][0]["base"]["sha"] = "c" * 40
        self.assertEqual(self.lane("axar-pos")["state"], "missing")

    def test_same_head_another_pr_cannot_count(self):
        self.runs[0]["pull_requests"][0]["number"] = 249
        self.assertEqual(self.lane("axar-pos")["state"], "missing")

    def test_empty_pr_context_is_not_proof(self):
        self.runs[0]["pull_requests"] = []
        self.assertEqual(self.lane("axar-pos")["state"], "unverified_context")

    def test_new_unknown_run_blocks_old_green(self):
        self.runs.append(run(8, "axar-pos", pull_requests=[]))
        self.assertEqual(self.lane("axar-pos")["state"], "unverified_context")

    def test_new_run_on_different_pr_does_not_replace_valid_run(self):
        self.runs.append(run(8, "axar-pos", pull_requests=[{**PR, "number": 999}]))
        self.assertEqual(self.lane("axar-pos")["run_id"], 1)

    def test_new_attempt_never_reuses_old_green_jobs(self):
        self.runs[0].update(run_attempt=2, status="in_progress", conclusion=None)
        self.assertEqual(self.lane("axar-pos")["state"], "unverified_attempt")
        for job in self.jobs[1]:
            job["run_attempt"] = 2
        self.assertEqual(self.lane("axar-pos")["state"], "pending")

    def test_same_name_in_another_workflow_cannot_satisfy_security(self):
        self.jobs[4] = [j for j in self.jobs[4] if j["name"] != "secret-scan"]
        self.jobs[2].append({"name": "secret-scan", "run_id": 2, "run_attempt": 1,
                             "status": "completed", "conclusion": "success"})
        self.assertEqual(self.lane("security")["state"], "incomplete")

    def test_duplicate_job_name_is_ambiguous(self):
        self.jobs[1].append(copy.deepcopy(self.jobs[1][1]))
        self.assertEqual(self.lane("axar-pos")["state"], "ambiguous_jobs")

    def test_fork_pr_is_not_a_candidate(self):
        fork = copy.deepcopy(PR)
        fork["head"]["repo"]["full_name"] = "elsewhere/axar-network"
        with self.assertRaises(gate.EvidenceError):
            gate.identity(fork, REPO, 248)

    def fake_api(self, mutate_pr=False, mutate_run=False):
        pr_calls = run_calls = 0
        def get(endpoint):
            nonlocal pr_calls, run_calls
            path = urlsplit(endpoint).path
            if path.endswith("/pulls/248"):
                pr_calls += 1
                pr = copy.deepcopy(PR)
                if mutate_pr and pr_calls > 1:
                    pr["base"]["sha"] = "c" * 40
                return pr
            if path.endswith("/actions/runs"):
                run_calls += 1
                runs = copy.deepcopy(self.runs)
                if mutate_run and run_calls > 1:
                    runs[0]["run_attempt"] = 2
                return {"total_count": len(runs), "workflow_runs": runs}
            if path.endswith("/jobs"):
                parts = path.split("/")
                rid, attempt = int(parts[-4]), int(parts[-2])
                assert attempt == 1
                return {"total_count": len(self.jobs[rid]), "jobs": self.jobs[rid]}
            raise AssertionError(endpoint)
        return get

    def test_full_read_only_inspection(self):
        report = gate.inspect(REPO, 248, self.fake_api())
        self.assertEqual(report["action"], "READY_FOR_INDEPENDENT_REVIEW")

    def test_base_changed_during_read(self):
        with self.assertRaisesRegex(gate.EvidenceError, "PR head or base changed"):
            gate.inspect(REPO, 248, self.fake_api(mutate_pr=True))

    def test_rerun_during_read(self):
        with self.assertRaisesRegex(gate.EvidenceError, "workflow runs changed"):
            gate.inspect(REPO, 248, self.fake_api(mutate_run=True))

    def test_incomplete_pagination_never_claims_green(self):
        with self.assertRaisesRegex(gate.EvidenceError, "incomplete"):
            gate.pages(lambda _: {"total_count": 9999, "jobs": []}, "test", "jobs")


class FullCandidateWorkflowTests(unittest.TestCase):
    def test_path_filters_keep_normal_prs_fast_but_force_full_candidate(self):
        root = Path(__file__).resolve().parents[2]
        for name in ("axar-pos", "axar-build", "axar-scout"):
            with self.subTest(workflow=name), tempfile.TemporaryDirectory() as d:
                workflow = yaml.safe_load((root / ".github/workflows" / f"{name}.yml").read_text())
                detect = next(s for s in workflow["jobs"]["changes"]["steps"] if s.get("id") == "detect")
                self.assertIn("prime/full-ci-", detect["env"]["FULL_CI"])
                subprocess.run(["git", "init", "-q", d], check=True)
                subprocess.run(["git", "-C", d, "-c", "user.name=ci", "-c", "user.email=ci@example.invalid",
                                "commit", "--allow-empty", "-qm", "base"], check=True)
                base = subprocess.check_output(["git", "-C", d, "rev-parse", "HEAD"], text=True).strip()
                output = Path(d) / "output"
                for full, ref, expected in (("true", base, "true"), ("false", base, "false"),
                                            ("false", "missing-ref", "true")):
                    output.write_text("")
                    subprocess.run(["bash", "-e", "-c", detect["run"]], cwd=d, check=True,
                                   stdout=subprocess.DEVNULL, env={**os.environ, "FULL_CI": full,
                                   "BASE": ref, "GITHUB_OUTPUT": str(output)})
                    self.assertEqual(output.read_text().strip(), f"{name.split('-')[1]}={expected}")


if __name__ == "__main__":
    unittest.main()
