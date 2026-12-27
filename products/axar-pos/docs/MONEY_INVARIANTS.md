# Money invariants — decision record, integrated engineering knowledge

Status: tested draft, not production release approval. Decision builds on
#239's independent rational oracle and #240's Product Core/offline workflow.
Do not start a parallel financial engine.

- Monetary arithmetic uses signed Python integer cents, rates in integer basis
  points. Even integral floats, booleans, Decimal/Fraction, strings and null
  are rejected by the arithmetic helpers. No silent casts. Database aggregates
  must be converted only at a validated, exact integer boundary, not rounded
  or guessed.
- VAT is computed from gross using exact half-away-from-zero rounding. Net
  plus VAT equals gross; cumulative partial refund shares finish exactly at
  the original amount. Cash rounding is separate from original gross and
  applies only to the appropriate cash settlement, not to card tenders.
- A logical payment/refund key cannot make a second document after a lost
  response. A cash drawer is reconciled from physical movements; outstanding
  money, confirmed tender, uncertain provider status and authorization are
  different facts. A quarantine is not proof of a refund or valid sale.
- Use the existing failure catalogue (root docs/blueprint/FAILURE_CATALOG.md),
  tests/test_money_properties.py, test_refund_allocation.py, test_payments.py,
  test_offline_sync.py and test_registers_and_concurrency.py. Do not copy
  another system's proprietary source. The rational oracle is independent of
  AXAR's own rounding function and seeded for reproducibility.
- CI must exercise tests and reject three deliberately wrong money mutations
  in an isolated copy. The catalogue validator checks actual pytest collection
  in addition to the existence of function definitions. A green mutation
  gate is evidence for its three specific guards, not universal proof.
- Use [AWS safe retries](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/),
  [Fowler accounting patterns](https://martinfowler.com/eaaDev/AccountingNarrative.html)
  and [Stripe payment lifecycle](https://docs.stripe.com/payments/paymentintents/lifecycle)
  as design references, not implementation dependencies.
- Offline PIN identity, a reviewed cash-quarantine resolution policy, real
  card terminal, printer and accounting provider acceptance remain open. No
  production data or external payment calls. Preserve human approval gates.


### Offline monetary boundary (F28)

The normal API's strict integer schema is not used for the inner JSON of a
journal entry. Validate raw quantities, line references, open price, tender
and expected gross/cash fields without silent coercion. An invalid entry
stays in quarantine with the original payload, does not post a sale/refund,
and cannot become valid merely by retrying. The next valid journal entry
can proceed.

The actual central sale/refund is checked immediately before commit against
the claimed total and, when provided, cash due / cash paid. Equal rounded
cash is not evidence that the underlying total is equal. Older payloads
that do not carry cash due/paid do not gain that additional proof; they
remain compatible with the previous contract. This change does not solve
the larger business policy for physically received money in quarantine.

Independent counterexamples: the prior combined tree accepted five malformed
money/quantity claims in a synthetic enrolled-device stream. The new
regressions also assert drawer running totals, original documents, retry
behavior, and a change of price between initial quote and actual sale.

### Dismissal is not financial reconciliation (F27)

A device inbox entry has two different dimensions: whether the centre can
apply it, and whether money actually moved. Dismissing an invalid sale or
refund only ends the automatic posting attempt. Neither a signed device
claim nor a manager's dismissal note proves physical receipt or payout.
Keep dismissed financial entries in R13 as incomplete and in the existing
location-scoped Office review screen; the legacy pending-only API remains
compatible. Display the reported gross and cash separately; a missing,
invalid or out-of-range amount is unknown, not zero. Do not net unrelated
claims or add any of them to confirmed drawer, revenue, stock or books totals.

The unresolved cases require actual cash count / independent tender evidence
and an approved corrective accounting policy. There is intentionally no
"mark financially resolved" action in this change, no new ledger entry and
no migration. A successful eligible retry remains the sole existing way
to prove the central document, and cannot be performed on a dismissed row.
Historical dismissals receive the same read-only warning without modifying
any original documents. See the catalogue F27 regression and the Office
browser journey in tests_e2e/test_office_admin.py.

### Day closure is not payment reconciliation (F31 / I03 / I08)

The mutable Z preview must not convert an uncounted shift into a confirmed
zero. Until all relevant shifts are counted/closed, its aggregate counted
amount and variance are null. Expected cash remains the posted ledger value.
A real count is separate evidence; even an exact match between a drawer
surplus and an unverified device claim does not prove they are the same money.

The Office closing screen additionally shows **current** unresolved
sale/refund device claims from the location's enrolled devices. A tenant-wide
manager can see the count of unassigned devices, never assigned to a location
from payload text. These are not asserted to belong to the selected business
date, nor are they included in revenue/stock/accounting. Two offsetting drawer
variances still warrant review even when the aggregate is zero.

This is a live read-only overlay. No new condition for legal/fiscal Z creation,
no cash adjustment or accounting posting, and no mutation of the stored Z
canonical JSON or hash. A posted Z and an unresolved exception can coexist.
A separate authorized policy and documentary proof are required to resolve the
money discrepancy, not just close the day or dismiss an entry.
