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
