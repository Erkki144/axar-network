# SAFE corrective and recheck evidence (0099 / F169)

A failed original reading is never overwritten or considered passed. It gives a
derived open deviation. Open queue includes previous days and versions. Worker
sees only their current assigned site/field; owner sees tenant scope. An old
publication's frozen rule, not latest draft or new limit, evaluates its recheck.

## Transition contract
- action_required → recorded actual corrective action/containment, with
  explanation → recheck_required.
- recheck_required → actual typed temperature/check under original frozen
  limit → verify_required if in range, or action_required again if still
  failed. Preserve every action and recheck.
- verify_required → independent owner (not actor of latest action or recheck)
  explains review and identifies those exact event IDs → reviewed_closed.
  No self-verification, no closure of unreviewed failure, no automatic
  release of food/stock/equipment. Original remains outcome=deviation.
- Current actor identity, actual server timestamp, immutable observation
  reference, tenant FK/RLS, ordered revision, previous sequence and explicit
  request key guard. Duplicate same key replays; changed/stale sequence refused.
  SQLite upgrade creates exact composite index on original observation.
- Closed items remain reachable from the original day's register and history.
  Bounded active queue flags truncation. Actual inventory holds/disposal must
  remain linked to existing authorized stock flow in later slice (current
  action records human report only; no ledger update). A failed recheck
  cannot be cleared with a checkbox; discard/no-recheck disposition requires
  a separate reviewed workflow and is not simulated here.

Owner Office SAFE queue and employee's own mobile view support actual
corrective entry and recheck; owner independently verifies. Dedicated
restaurant/location-manager permissions still pending; no real permissions
or data changed. Multiple schedule, equipment, physical hold/lot linkage,
offline and inspection packet remain. Validate real food safety processes
with qualified responsible person, no regulatory certification claim.
