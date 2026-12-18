"""Each mutant re-introduces one bug; the PG suite must fail. Run with AXAR_TEST_PG set:
python mutate_workqueue.py   (uses -B: stale .pyc from a mutant written in the same second lies)"""
import os
import pathlib
import subprocess
import sys

d = pathlib.Path(__file__).parent
src = d / "workqueue.py"
orig = src.read_text()
M = {
    "Q1 idempotent enqueue": ("ON CONFLICT (task_key) DO NOTHING RETURNING id", "RETURNING id"),
    # Q2 (drop SKIP LOCKED) is EQUIVALENT since claims serialize on the control row (AION fix 2).
    "Q3 branch writer index": ("CREATE UNIQUE INDEX IF NOT EXISTS engine_one_writer_per_branch ON engine_jobs (branch) WHERE state = 'running';", ""),
    "Q4 fence on complete": ("WHERE id=%s AND fence=%s \"\n                         \"AND state='running' AND lease_until", "WHERE id=%s AND (fence=%s OR true) \"\n                         \"AND state='running' AND (lease_until"),
    "Q5 poison bound": ("AND lease_until < clock_timestamp() AND attempts >= %s", "AND false AND attempts >= %s"),
    "Q6 stop switch": ("raise Stopped(\"stop switch is on\")", "pass"),
    "Q7 budget cap": ("WHERE id=1 AND paid_spent_cents + %s <= paid_budget_cents", "WHERE id=1 AND %s IS NOT NULL"),
    "Q8 heartbeat expiry": ("AND state='running' \"\n                         \"AND lease_until > clock_timestamp()\",", "AND state='running'\","),
    "Q9 complete expiry": ("AND state='running' AND lease_until > clock_timestamp()\", (result", "AND state='running'\", (result"),
    "Q10 claim serialization": ("SELECT stopped FROM engine_control WHERE id=1 FOR UPDATE", "SELECT stopped FROM engine_control WHERE id=1"),
    "Q11 positive amount": ("cents <= 0:", "cents < -10**9:"),
    "Q12 spent >= 0 check": ("paid_spent_cents bigint NOT NULL DEFAULT 0 CHECK (paid_spent_cents >= 0)", "paid_spent_cents bigint NOT NULL DEFAULT 0"),
    "Q13 reservation retry": ("            return\n        n = conn.execute", "            pass\n        n = conn.execute"),
    "Q14 publish needs live lease": ("AND lease_until > clock_timestamp() FOR SHARE", "FOR SHARE"),
    "Q15 publish stop gate": ("raise Stopped(\"stop switch is on: nothing new is published\")", "pass"),
    "Q16 reconcile conflict": ("if remote_sha == expected else \"conflict\"", "if remote_sha == expected else \"published\""),
    # AION second review 18.12
    "Q17 intent trusts the claim's branch": ("if c.branch != branch or not branch_allowed(branch):", "if False:"),
    "Q18 protected branch enqueue": ("    if not branch_allowed(branch):\n        raise Rejected(f\"branch", "    if False:\n        raise Rejected(f\"branch"),
    "Q19 changed payload ignored": ("        if tuple(have) != (c.job_id", "        if False and tuple(have) != (c.job_id"),
    "Q20 dispatch skips fence check": ("        if not current or not branch_allowed(branch):", "        if False:"),
    "Q21 dispatch skips stop": ("raise Stopped(\"stop switch is on: nothing is pushed\")", "pass"),
    "Q22 no publisher lease": ("        if holder is not None and held and holder != publisher:", "        if False:"),
    "Q23 stale pushed again": ("        if state == \"stale\" and remote_sha != new:", "        if False:"),
}
res = {}
try:
    for k, (a, b) in M.items():
        assert orig.count(a) == 1, (k, orig.count(a))
        src.write_text(orig.replace(a, b))
        r = subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "-o", "addopts=",
                            str(d / "test_workqueue.py")], capture_output=True, text=True, cwd=d,
                           env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        res[k] = "KILLED" if r.returncode == 1 else ("SURVIVED" if r.returncode == 0 else f"ERROR rc={r.returncode}")
        print(k, res[k], flush=True)
finally:
    src.write_text(orig)
print(sum(v == "KILLED" for v in res.values()), "/", len(res))
