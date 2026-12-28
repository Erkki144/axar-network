# AXAR BUILD: first real local code proposal worker (Ubuntu)

The existing `worker.py` and dashboard button remain the **simulated** worker.
This separate, explicit opt-in CLI uses the same durable BUILD queue, model
ledger, stop switch and HANDOFF state. It does not create a second task system.

## What the real local path does

1. Owner/operator running on a trusted local machine selects a READY `AXB-*`
   text task, an existing local Git checkout, **full commit SHA**, and one
   existing UTF-8 product source/test file (max 12,000 bytes).
2. The worker claims only that key via the existing lease mechanism, recording
   `aion/axb-*` as its reserved branch. Existing Claude branches are not reused;
   failed local tasks are not picked up by the mock worker.
3. Calls the local Ollama daemon through the existing `Gateway.call` ledger as
   `implement`, cost 0 cents, with no paid fallback and no tool calls. The model
   receives only the selected redaction-checked file at that commit and task.
4. Model returns a JSON file replacement. A fixed-path unified diff is created;
   it is actually applied and byte-compared in a disposable directory containing
   only the pinned source. No generated code is run.
5. After checking the live lease and stop switch again, writes a private patch
   and evidence manifest. Sets task to **HANDOFF**, never DONE. Manifest binds
   task, full base SHA, path, source and patch hashes, model call ID, application
   proof, and explicit false values for tests, push and release approval.

## Owner opt-in and one real local experiment

Use a trusted Ubuntu checkout and an existing BUILD development database (not
POS data). Create a new text command in BUILD and note its READY task key. Select
a small existing file and the exact commit where it will be changed.

Before enabling, configure the **Ollama server itself** with cloud features
disabled (`OLLAMA_NO_CLOUD=1` or `disable_ollama_cloud: true` in its documented
server config); restart it and verify its server log says cloud is disabled.
Confirm the model is installed and local, not a cloud-backed alias. The worker's
ACK flag is the owner's assertion about that daemon; loopback alone cannot prove
that the daemon doesn't relay. Do not send customer/production data. No model is
downloaded or installed by this worker.

From `products/axar-build` with its dependencies installed and the **same**
BUILD database path as the operator's dashboard:

```bash
mkdir -m 700 "$HOME/axar-patch-artifacts"   # dedicated directory outside checkout
export AXAR_BUILD_LOCAL_PATCH_ENABLED=1
export AXAR_BUILD_OLLAMA_LOCAL_ONLY_ACK=1
export AXAR_BUILD_OLLAMA_URL=http://127.0.0.1:11434
export AXAR_BUILD_OLLAMA_MODEL='YOUR_INSTALLED_LOCAL_MODEL'
python -m axar_build.local_worker \
  --task AXB-0001 \
  --repo /path/to/axar-network \
  --commit FULL_40_CHARACTER_COMMIT_SHA \
  --file products/axar-pos/axar_pos/EXISTING_FILE.py \
  --output "$HOME/axar-patch-artifacts"
```

Replace placeholders; scope is one chosen file and one explicit task. The tool
only connects to numeric loopback HTTP; rejects URL credentials, proxies,
redirects, cloud-named models, unrecognized responses and tool calls. The
worker uses no Git credentials, fetch, checkout, push or shell. Source checkout
stays untouched, generated code is untrusted. Redaction is a heuristic; owner
must select nonsensitive source. If truncation, no change, multi-file work or
redaction occurs, the worker refuses/fails through bounded retries.

Review the manifest and patch from the same private directory, check its hash,
apply against the same commit in an isolated branch, run independent tests and
only then create a draft PR (title `[AXB-NNNN] ...` for BUILD's webhook linking).
No agent may treat patch application as product tests or a release. A failure
between artifact creation and committing HANDOFF can leave an orphan private
artifact; never consume it without the matching DB HANDOFF and hash. An expired
lease or stop during inference discards the result; an in-flight local HTTP call
cannot be forcibly cancelled yet. Local server timeout applies per socket
operation; the lease is checked again before artifact publication.

## Test evidence and remaining work

- `python -m unittest discover -s tests -p test_local_patch_unit.py -v` checks
  real disposable Git apply, immutable source, traversal/symlink refusal,
  private output, redaction, real loopback HTTP against a deterministic local
  fixture (not an AI model), no proxy/redirect/cloud or tool calls.
- `python -m pytest tests/test_local_worker.py` runs actual queue/model ledger
  integration, including selected task only, no Claude hijack, opt-in, failed
  model retry, stop and lease expiry. Existing BUILD CI runs both SQLite & PG.
- No real Ollama generation, user's Ubuntu or model quality is proven by these
  fixtures. Multi-file plans, isolated code execution and regression tests,
  persistent autonomous scheduling and draft PR submission are next slices.

Reference: [Ollama local-only configuration](https://docs.ollama.com/faq).
