# PRIME full-candidate evidence: POS + BUILD + SCOUT + SECURITY

The four workflow summaries are not four AI workers, and success does not imply
that a path-filtered test actually ran. For example, on integration candidate
#248 head `8c268b89c695316cef39d9131a56f9b6cfa7e50d`, workflow run
51404546372 reported BUILD success while its `build-test` and `build-e2e` jobs
were skipped. That is valid for an incremental POS change, not proof of full
integration.

## Use the existing GitHub coordination channel

- Keep ordinary small PRs and their path filters intact.
- When PRIME deliberately prepares a **full integration candidate**, create a
  new isolated branch named `prime/full-ci-<unique-id>` at the agreed candidate
  commit. Open a draft PR against the agreed integration base, not main unless
  the owner explicitly requests a main candidate. Do not reuse a peer branch.
  The candidate must include the updated CI workflow files in this change.
  This prefix makes the three path-filtered workflows run every job (SECURITY
  already does). No extra permissions/secrets/AI calls are introduced.
- After GitHub Actions starts, run from a trusted checkout of the evidence tool
  (do not execute unreviewed PR code with credentials):

  ```bash
  python tools/agents/ci_evidence.py --repo Erkki144/axar-network --pr 248
  ```

  Replace 248 with the full candidate PR number. This command uses authenticated
  `gh api` GET calls only. On Ubuntu, use an existing GitHub CLI login with the
  minimum read permissions (Actions and pull requests). No PAT belongs in code,
  terminal command arguments, issue comments, screenshots or a prompt.

## Machine-readable handoff

The JSON is an observation, **not an authorization or dispatch**. It binds the
PR number, base and head SHA/ref, exact workflow IDs and attempts to all 16
named job outcomes. It refuses to pass ambiguous PR context, missing or skipped
jobs, outdated attempts, incomplete pages, and changed PR/run state during read.

| Action | PRIME next step |
| --- | --- |
| `WAIT_FOR_FULL_EVIDENCE` | Wait for CI, or prepare a deliberate full candidate if checks were skipped. Do not report readiness. |
| `INVESTIGATE_FAILED_LANES` | Route named failed lanes to the relevant owner: POS = domain tests; BUILD = control plane; SCOUT = UI/UX tests; SECURITY = GUARD. Inspect logs, claim a non-overlapping task, fix and test. |
| `READY_FOR_INDEPENDENT_REVIEW` | Request independent review of the exact PR/head/base and evidence. Still no merge or deploy. |
| `EVIDENCE_UNAVAILABLE` | Retry/reconcile; no assumption of success. |

Exit code 0 = full CI evidence ready for independent review, 1 = incomplete or
failed evidence, 2 = cannot collect a trustworthy snapshot. Even 0 does not
establish product correctness, physical tills, external accounting acceptance,
owner approval, or release readiness. If GitHub omits PR/attempt metadata, the
tool fails closed; inspect the run directly, do not bypass the gate. Rerunning
only failed jobs can yield incomplete single-attempt evidence; a full rerun is
needed to assert all jobs ran in the same attempt. This read-only CLI is not yet
wired to BUILD's persisted state, PRIME's scheduler, or a local autonomous coder.

## Repeatable tests

`python -m unittest discover -s tools/agents -p test_ci_evidence.py -v`
(from a clone with PyYAML installed); existing `agents / relay-tests` also
runs these via pytest. The tests use fake GitHub API responses, not network or
paid models, plus temporary Git trees for the path filters.
