# Product Core: executable invariant evidence

The existing BLUEPRINT and failure catalogue remain the architecture and incident
history. INVARIANTS.json is a deliberately bounded index of the most critical
cross-register rules and existing executable regressions. Every rule has backend
and browser evidence. Each backend selector runs on SQLite and PostgreSQL;
browser selectors run in the actual POS/Office suite, not in an API substitute.

CI already runs these suites. It now writes a fresh JUnit report per lane and
requires every designated selector to have at least its specified distinct case
count with no failure, error, skip or xfail. A similarly named test in another
file cannot satisfy the gate, nor can duplicate testcase records. A successful
pytest exit with selected tests deselected is insufficient. Other known skips
remain visible in the full suite results. No paid service or new dependency. The numbering job also compares selectors and case floors against the exact PR base (initial adoption validates its own shape). Removing a rule, moving a selector or lowering its minimum fails the gate; semantic changes still need review.

To add a feature: identify impacted Ixx/Fxx IDs, specify the invariant and
source/target events, prove one failing counterexample, implement, add regression
and test normal/boundary/concurrent/offline/historical cases as appropriate. For
a new high-risk invariant, add the backend and browser selectors to this index.
An independent reviewer checks the actual assertions and API/ledger/UI chain.
The existing deliberate money mutants prove only their three counterexamples;
gate fault tests prove evidence rejection, not business assertion correctness.

Manual command after a full suite:
```sh
python -m pytest --junitxml=/tmp/axar-sqlite.xml
python scripts/check_invariant_evidence.py --lane sqlite --report /tmp/axar-sqlite.xml
```

Open gaps (not implied complete): actual offline cash count and authorised
disposition, live accounting acknowledgement, physical print/payment devices,
local PIN identity, and a complete acceptance audit of all Product Core paths.
A green gate is not human approval or production release authorisation.
